"""Unified Discord IPC test harnesses: in-memory pipe simulation and loopback server."""

from __future__ import annotations

import contextlib
import os
import socket
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from expedition33_rpc.integrations.discord_rpc import (
    OP_FRAME,
    OP_HANDSHAKE,
    VALID_OPCODES,
    DiscordFrameCodec,
)

if sys.platform == "win32":
    import _winapi
    import ctypes
else:
    _winapi: Any = None
    ctypes: Any = None


class DiscordPipeSimulator:
    """Simulates an OS named pipe connection to Discord IPC daemon.

    Supports thread-safe buffering of outgoing frames written by DiscordIPCClient
    and feeding queued or auto-generated incoming response frames.
    """

    def __init__(
        self,
        incoming_data: bytes = b"",
        auto_respond_set_activity: bool = False,
        handler: Callable[[int, dict[str, Any]], tuple[int, dict[str, Any]] | None] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.incoming_bytes = bytearray(incoming_data)
        self.outgoing_bytes = bytearray()
        self.auto_respond_set_activity = auto_respond_set_activity
        self.handler = handler
        self.is_closed = False

    def queue_response(self, data: dict[str, Any], op: int = OP_FRAME) -> None:
        """Pushes an IPC frame into the receive buffer for the client to read."""
        with self._lock:
            self.incoming_bytes.extend(DiscordFrameCodec.encode(op, data))

    def queue_raw(self, raw_bytes: bytes) -> None:
        """Appends raw (including malformed or oversized) bytes into the receive buffer."""
        with self._lock:
            self.incoming_bytes.extend(raw_bytes)

    def clear_outgoing(self) -> None:
        """Clears all buffered outgoing bytes written by the client."""
        with self._lock:
            self.outgoing_bytes.clear()

    def _validate_frame_header(self, header_bytes: bytes) -> tuple[int, int]:
        """Validates the 8-byte little-endian binary header (<II: Opcode, Length).

        Raises ValueError if opcode or length violate the Discord binary protocol specification.
        """
        op, length = DiscordFrameCodec.decode_header(header_bytes)
        if op not in VALID_OPCODES:
            raise ValueError(
                f"Invalid Discord IPC opcode: {op} (expected one of {sorted(VALID_OPCODES)})"
            )
        if length < 0:
            raise ValueError(f"Negative frame payload length: {length}")
        return op, length

    def write(self, data: bytes) -> int:
        """Called by the client when sending bytes into the pipe. Validates binary frame headers."""
        with self._lock:
            # Validate complete frames present in data
            idx = 0
            decoded_frames: list[tuple[int, dict[str, Any]]] = []
            while idx + DiscordFrameCodec.HEADER_SIZE <= len(data):
                _op, length = self._validate_frame_header(
                    data[idx : idx + DiscordFrameCodec.HEADER_SIZE]
                )
                total_len = DiscordFrameCodec.HEADER_SIZE + length
                if idx + total_len <= len(data):
                    if self.handler is not None:
                        decoded_frames.append(DiscordFrameCodec.decode(data[idx : idx + total_len]))
                    idx += total_len
                else:
                    break

            self.outgoing_bytes.extend(data)
            if self.handler is not None:
                for op, payload in decoded_frames:
                    resp = self.handler(op, payload)
                    if resp is not None:
                        resp_op, resp_payload = resp
                        self.incoming_bytes.extend(DiscordFrameCodec.encode(resp_op, resp_payload))
            elif self.auto_respond_set_activity:
                is_handshake = False
                if len(data) >= DiscordFrameCodec.HEADER_SIZE:
                    op, _ = self._validate_frame_header(data[: DiscordFrameCodec.HEADER_SIZE])
                    if op == OP_HANDSHAKE:
                        is_handshake = True
                if is_handshake:
                    resp_payload = {"cmd": "DISPATCH", "evt": "READY", "data": {}}
                else:
                    resp_payload = {"cmd": "SET_ACTIVITY", "data": {}}
                self.incoming_bytes.extend(DiscordFrameCodec.encode(OP_FRAME, resp_payload))
        return len(data)

    def read(self, n: int = -1) -> bytes:
        """Called by the client when receiving bytes from the pipe."""
        with self._lock:
            if n == -1 or n >= len(self.incoming_bytes):
                res = bytes(self.incoming_bytes)
                self.incoming_bytes.clear()
                return res
            res = bytes(self.incoming_bytes[:n])
            del self.incoming_bytes[:n]
            return res

    def close(self) -> None:
        with self._lock:
            self.is_closed = True

    @property
    def written_data(self) -> bytes:
        with self._lock:
            return bytes(self.outgoing_bytes)

    @property
    def sent_opcodes(self) -> list[int]:
        """Returns the list of opcodes for all frames currently in outgoing_bytes without consuming them."""
        with self._lock:
            opcodes: list[int] = []
            idx = 0
            data = bytes(self.outgoing_bytes)
            while idx + DiscordFrameCodec.HEADER_SIZE <= len(data):
                op, length = self._validate_frame_header(
                    data[idx : idx + DiscordFrameCodec.HEADER_SIZE]
                )
                opcodes.append(op)
                idx += DiscordFrameCodec.HEADER_SIZE + length
            return opcodes

    def pop_last_frame_payload(self) -> dict[str, Any] | None:
        """Extracts and decodes the oldest pending frame written by the client."""
        with self._lock:
            if len(self.outgoing_bytes) < DiscordFrameCodec.HEADER_SIZE:
                return None
            _out_op, out_len = self._validate_frame_header(
                bytes(self.outgoing_bytes[: DiscordFrameCodec.HEADER_SIZE])
            )
            total_frame_len = DiscordFrameCodec.HEADER_SIZE + out_len
            if len(self.outgoing_bytes) < total_frame_len:
                return None
            frame_bytes = bytes(self.outgoing_bytes[:total_frame_len])
            del self.outgoing_bytes[:total_frame_len]
            _op, payload = DiscordFrameCodec.decode(frame_bytes)
            return payload

    def drain_all_frames(self) -> list[tuple[int, dict[str, Any]]]:
        """Extracts and decodes all pending frames, verifying binary integrity."""
        frames: list[tuple[int, dict[str, Any]]] = []
        with self._lock:
            idx = 0
            data = bytes(self.outgoing_bytes)
            while idx + DiscordFrameCodec.HEADER_SIZE <= len(data):
                _op, length = self._validate_frame_header(
                    data[idx : idx + DiscordFrameCodec.HEADER_SIZE]
                )
                total_frame_len = DiscordFrameCodec.HEADER_SIZE + length
                if idx + total_frame_len > len(data):
                    raise ValueError(
                        f"Truncated frame payload: expected {length} bytes at offset {idx}"
                    )
                frame_bytes = data[idx : idx + total_frame_len]
                idx += total_frame_len
                frames.append(DiscordFrameCodec.decode(frame_bytes))
            if idx != len(data):
                raise ValueError(
                    f"Incomplete trailing bytes in pipe: {len(data) - idx} bytes remaining"
                )
            self.outgoing_bytes.clear()
        return frames


class DiscordFaultInjector(DiscordPipeSimulator):
    """Simulates faulty, slow, or broken OS named pipes for Discord IPC testing.

    Enables testing of:
    - Artificial latency injection on write() and read().
    - Pre-write synchronization hooks (`write_hook`) for deterministic race tests.
    - Partial/chunked delivery (e.g. byte-by-byte or fixed chunk sizes) of the 8-byte
      header (<II) and payload to verify stream assembly in _read_exact().
    - Pipe breakage or closure with immediate raising of BrokenPipeError or ConnectionError.
    """

    def __init__(
        self,
        incoming_data: bytes = b"",
        auto_respond_set_activity: bool = False,
        handler: Callable[[int, dict[str, Any]], tuple[int, dict[str, Any]] | None] | None = None,
        write_latency: float = 0.0,
        read_latency: float = 0.0,
        chunk_size: int | None = None,
        fail_write_with: type[Exception] | Exception | None = None,
        fail_read_with: type[Exception] | Exception | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        write_hook: Callable[[bytes], None] | None = None,
    ) -> None:
        super().__init__(
            incoming_data=incoming_data,
            auto_respond_set_activity=auto_respond_set_activity,
            handler=handler,
        )
        self.write_latency = write_latency
        self.read_latency = read_latency
        self.chunk_size = chunk_size
        self.fail_write_with = fail_write_with
        self.fail_read_with = fail_read_with
        self.sleeper = sleeper
        self.write_hook = write_hook

    def _raise_fault(self, fault: type[Exception] | Exception) -> None:
        if isinstance(fault, type) and issubclass(fault, BaseException):
            raise fault()
        if isinstance(fault, BaseException):
            raise fault
        raise RuntimeError(str(fault))

    def write(self, data: bytes) -> int:
        if self.fail_write_with is not None:
            self._raise_fault(self.fail_write_with)

        if self.write_latency > 0:
            self.sleeper(self.write_latency)

        if self.write_hook is not None:
            self.write_hook(data)

        return super().write(data)

    def read(self, n: int = -1) -> bytes:
        if self.fail_read_with is not None:
            self._raise_fault(self.fail_read_with)

        if self.read_latency > 0:
            self.sleeper(self.read_latency)

        effective_n = n
        if (
            self.chunk_size is not None
            and self.chunk_size > 0
            and (effective_n == -1 or effective_n > self.chunk_size)
        ):
            effective_n = self.chunk_size

        return super().read(effective_n)


class MockDiscordServer:
    """Cross-platform loopback IPC server mimicking the Discord Rich Presence daemon.

    Runs in a background thread and serves Discord IPC clients using:
    - Named pipes on Windows (`\\\\.\\pipe\\...`)
    - Unix domain sockets on Linux and macOS
    """

    def __init__(
        self,
        pipe_path: str | None = None,
        handler: Callable[[int, dict[str, Any]], tuple[int, dict[str, Any]] | None] | None = None,
        simulate_freeze: bool = False,
    ) -> None:
        self.handler = handler
        self.simulate_freeze = simulate_freeze
        self._lock = threading.Lock()
        self._conn_cond = threading.Condition(self._lock)
        self._ready_event = threading.Event()
        self._running = False
        self._thread: threading.Thread | None = None
        self._temp_dir: tempfile.TemporaryDirectory[str] | None = None
        self.received_frames: list[tuple[int, dict[str, Any]]] = []
        self.connection_count: int = 0
        self.disconnection_count: int = 0

        self._current_handle: int | None = None
        self._server_sock: Any = None

        if pipe_path is not None:
            self.pipe_path = pipe_path
        elif sys.platform == "win32":
            unique_id = uuid.uuid4().hex[:12]
            self.pipe_path = rf"\\.\pipe\test-discord-ipc-{unique_id}"
        else:
            self._temp_dir = tempfile.TemporaryDirectory()
            unique_id = uuid.uuid4().hex[:12]
            self.pipe_path = os.path.join(self._temp_dir.name, f"discord-ipc-{unique_id}")

    def __enter__(self) -> MockDiscordServer:
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.stop()

    def start(self, timeout: float = 5.0) -> None:
        """Starts the mock server thread and waits until it is ready to accept connections."""
        if self._running:
            return
        self._running = True
        self._ready_event.clear()

        target = self._run_windows if sys.platform == "win32" else self._run_unix
        self._thread = threading.Thread(target=target, daemon=True, name="MockDiscordServerThread")
        self._thread.start()

        if not self._ready_event.wait(timeout=timeout):
            self.stop()
            raise TimeoutError("MockDiscordServer failed to initialize within timeout")

    def stop(self) -> None:
        """Stops the mock server, closes transport handles, and cleans up temporary files."""
        if not self._running:
            return
        self._running = False

        if sys.platform == "win32":
            if self._current_handle is not None:
                with contextlib.suppress(Exception), open(self.pipe_path, "r+b", buffering=0):
                    pass
        else:
            if self._server_sock is not None:
                with contextlib.suppress(Exception):
                    self._server_sock.close()

        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._thread = None

        if self._temp_dir is not None:
            with contextlib.suppress(Exception):
                self._temp_dir.cleanup()
            self._temp_dir = None

    def clear_frames(self) -> None:
        """Clears all captured incoming frames."""
        with self._lock:
            self.received_frames.clear()

    def get_frames(self) -> list[tuple[int, dict[str, Any]]]:
        """Returns a snapshot copy of all frames captured by the mock server."""
        with self._lock:
            return list(self.received_frames)

    def wait_for_disconnect(self, expected_count: int = 1, timeout: float = 2.0) -> bool:
        """Waits until at least `expected_count` client connections have disconnected."""
        with self._conn_cond:
            return self._conn_cond.wait_for(
                lambda: self.disconnection_count >= expected_count,
                timeout=timeout,
            )

    def _default_handler(
        self, opcode: int, payload: dict[str, Any]
    ) -> tuple[int, dict[str, Any]] | None:
        if opcode == OP_HANDSHAKE:
            return (
                OP_FRAME,
                {
                    "cmd": "DISPATCH",
                    "evt": "READY",
                    "data": {
                        "v": 1,
                        "config": {
                            "cdn_host": "cdn.discordapp.com",
                            "api_endpoint": "//discord.com/api",
                            "environment": "production",
                        },
                        "user": {
                            "id": payload.get("client_id", "123456789"),
                            "username": "Expeditionist",
                        },
                    },
                },
            )
        elif opcode == OP_FRAME:
            cmd = payload.get("cmd", "")
            if cmd == "SET_ACTIVITY":
                return (
                    OP_FRAME,
                    {
                        "cmd": "SET_ACTIVITY",
                        "data": payload.get("args", {}).get("activity"),
                        "evt": None,
                        "nonce": payload.get("nonce"),
                    },
                )
            return (OP_FRAME, {"cmd": cmd, "data": {}, "nonce": payload.get("nonce")})
        return None

    # ---------------------------------------------------------------------------
    # Windows Transport
    # ---------------------------------------------------------------------------

    def _win_read_exact(self, handle: int, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n and self._running:
            chunk, _err = _winapi.ReadFile(handle, n - len(buf))
            if not chunk:
                raise EOFError("Named pipe closed by remote peer")
            buf.extend(chunk)
        if len(buf) < n:
            raise EOFError("Named pipe closed prematurely")
        return bytes(buf)

    def _run_windows(self) -> None:
        pipe_handle = _winapi.CreateNamedPipe(
            self.pipe_path,
            _winapi.PIPE_ACCESS_DUPLEX,
            0,
            1,
            4096,
            4096,
            0,
            _winapi.NULL,
        )
        self._current_handle = pipe_handle
        self._ready_event.set()

        try:
            while self._running:
                try:
                    _winapi.ConnectNamedPipe(pipe_handle, overlapped=False)
                except OSError as e:
                    if getattr(e, "winerror", None) == _winapi.ERROR_PIPE_CONNECTED:
                        pass
                    else:
                        break

                if not self._running:
                    break

                with self._lock:
                    self.connection_count += 1

                try:
                    while self._running:
                        header = self._win_read_exact(pipe_handle, DiscordFrameCodec.HEADER_SIZE)
                        _op, length = DiscordFrameCodec.decode_header(header)
                        body_bytes = self._win_read_exact(pipe_handle, length)
                        op, payload = DiscordFrameCodec.decode(header + body_bytes)

                        with self._lock:
                            self.received_frames.append((op, payload))

                        if self.simulate_freeze:
                            while self._running:
                                time.sleep(0.05)
                            break

                        resp = (
                            self.handler(op, payload)
                            if self.handler
                            else self._default_handler(op, payload)
                        )

                        if resp is not None:
                            resp_op, resp_payload = resp
                            resp_frame = DiscordFrameCodec.encode(resp_op, resp_payload)
                            _winapi.WriteFile(pipe_handle, resp_frame)
                except (BrokenPipeError, EOFError, OSError):
                    pass
                finally:
                    if self._running:
                        ctypes.windll.kernel32.DisconnectNamedPipe(pipe_handle)
                    with self._conn_cond:
                        self.disconnection_count += 1
                        self._conn_cond.notify_all()
        finally:
            with contextlib.suppress(Exception):
                ctypes.windll.kernel32.DisconnectNamedPipe(pipe_handle)
            with contextlib.suppress(Exception):
                _winapi.CloseHandle(pipe_handle)
            self._current_handle = None

    # ---------------------------------------------------------------------------
    # Unix Transport
    # ---------------------------------------------------------------------------

    def _sock_read_exact(self, conn: Any, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n and self._running:
            try:
                chunk = conn.recv(n - len(buf))
                if not chunk:
                    raise EOFError("Unix socket closed by remote peer")
                buf.extend(chunk)
            except TimeoutError:
                if not self._running:
                    raise EOFError("Server stopped") from None
                continue
        if len(buf) < n:
            raise EOFError("Unix socket closed prematurely")
        return bytes(buf)

    def _run_unix(self) -> None:
        af_unix = getattr(socket, "AF_UNIX", socket.AF_INET)
        server_sock = socket.socket(af_unix, socket.SOCK_STREAM)
        self._server_sock = server_sock
        with contextlib.suppress(Exception):
            if os.path.exists(self.pipe_path):
                os.unlink(self.pipe_path)
        server_sock.bind(self.pipe_path)
        server_sock.listen(5)
        server_sock.settimeout(0.02)
        self._ready_event.set()

        try:
            while self._running:
                try:
                    conn, _ = server_sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break

                if not self._running:
                    break

                with self._lock:
                    self.connection_count += 1

                conn.settimeout(0.5)
                try:
                    while self._running:
                        header = self._sock_read_exact(conn, DiscordFrameCodec.HEADER_SIZE)
                        _op, length = DiscordFrameCodec.decode_header(header)
                        body_bytes = self._sock_read_exact(conn, length)
                        op, payload = DiscordFrameCodec.decode(header + body_bytes)

                        with self._lock:
                            self.received_frames.append((op, payload))

                        if self.simulate_freeze:
                            while self._running:
                                time.sleep(0.05)
                            break

                        resp = (
                            self.handler(op, payload)
                            if self.handler
                            else self._default_handler(op, payload)
                        )

                        if resp is not None:
                            resp_op, resp_payload = resp
                            resp_frame = DiscordFrameCodec.encode(resp_op, resp_payload)
                            conn.sendall(resp_frame)
                except (BrokenPipeError, EOFError, OSError):
                    pass
                finally:
                    with contextlib.suppress(Exception):
                        conn.close()
                    with self._conn_cond:
                        self.disconnection_count += 1
                        self._conn_cond.notify_all()
        finally:
            with contextlib.suppress(Exception):
                server_sock.close()
            with contextlib.suppress(Exception):
                if os.path.exists(self.pipe_path):
                    os.unlink(self.pipe_path)
            self._server_sock = None


__all__ = ["DiscordFaultInjector", "DiscordPipeSimulator", "MockDiscordServer"]
