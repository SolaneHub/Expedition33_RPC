"""Native Discord IPC client and Rich Presence manager for Expedition 33.

Implements the Discord RPC IPC wire protocol directly over local named pipes (Windows)
and Unix domain sockets without third-party dependencies or asynchronous event loops.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import random
import struct
import sys
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any, BinaryIO, Final, Protocol, cast

import expedition33_rpc.core.platform as platform
from expedition33_rpc.core.presence import PresencePayload, truncate_presence_field

logger = logging.getLogger(__name__)

EMBEDDED_CLIENT_ID = "1552405358503272468"

OP_HANDSHAKE = 0
OP_FRAME = 1
OP_CLOSE = 2
OP_PING = 3
OP_PONG = 4
VALID_OPCODES: frozenset[int] = frozenset({OP_HANDSHAKE, OP_FRAME, OP_CLOSE, OP_PING, OP_PONG})

type PresenceFingerprint = tuple[str | None, str | None, int | None, str, str, int]


class _IdleSentinel:
    """Explicit sentinel marking a cleared/idle Discord presence state."""

    def __repr__(self) -> str:
        return "IDLE_PRESENCE_STATE"


IDLE_PRESENCE_STATE: Final[_IdleSentinel] = _IdleSentinel()
type PresenceState = PresenceFingerprint | _IdleSentinel | None


class DiscordFrameCodec:
    """Centralized wire codec for Discord IPC binary frame serialization."""

    HEADER_SIZE: int = 8
    HEADER_FORMAT: str = "<II"
    MAX_FRAME_LENGTH: int = 1_048_576

    @classmethod
    def encode(cls, op: int, payload: dict[str, Any]) -> bytes:
        """Packs opcode and JSON payload into Discord wire frame bytes."""
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        if len(data) > cls.MAX_FRAME_LENGTH:
            raise ValueError(
                f"Discord IPC frame length {len(data)} exceeds maximum allowed {cls.MAX_FRAME_LENGTH}"
            )
        header = struct.pack(cls.HEADER_FORMAT, op, len(data))
        return header + data

    @classmethod
    def decode(cls, data: bytes | bytearray) -> tuple[int, dict[str, Any]]:
        """Unpacks full Discord wire frame bytes into (opcode, payload)."""
        if len(data) < cls.HEADER_SIZE:
            raise ValueError(f"Insufficient data for frame header: {len(data)} < {cls.HEADER_SIZE}")
        op, length = struct.unpack(cls.HEADER_FORMAT, data[: cls.HEADER_SIZE])
        if length > cls.MAX_FRAME_LENGTH:
            raise ValueError(
                f"Discord IPC frame length {length} exceeds maximum allowed {cls.MAX_FRAME_LENGTH}"
            )
        if len(data) < cls.HEADER_SIZE + length:
            raise ValueError(
                f"Truncated frame payload: expected {length} bytes, got {len(data) - cls.HEADER_SIZE}"
            )
        body = data[cls.HEADER_SIZE : cls.HEADER_SIZE + length]
        if not body:
            return op, {}
        decoded: Any = json.loads(body.decode("utf-8"))
        if not isinstance(decoded, dict):
            raise ValueError(
                f"Expected JSON object payload in Discord IPC frame, got {type(decoded).__name__}"
            )
        return op, cast(dict[str, Any], decoded)

    @classmethod
    def decode_header(cls, header_bytes: bytes | bytearray) -> tuple[int, int]:
        """Decodes the 8-byte header into (opcode, payload_length)."""
        if len(header_bytes) < cls.HEADER_SIZE:
            raise ValueError(
                f"Insufficient data for header: {len(header_bytes)} < {cls.HEADER_SIZE}"
            )
        return struct.unpack(cls.HEADER_FORMAT, header_bytes[: cls.HEADER_SIZE])


class IPCTransport(Protocol):
    """Type-safe bidirectional transport protocol for Discord IPC communication."""

    def read(self, n: int) -> bytes: ...

    def write(self, data: bytes) -> int: ...

    def close(self) -> None: ...


class DiscordIPCClient:
    """Lightweight, synchronous Discord IPC client speaking the native binary RPC wire protocol."""

    def __init__(
        self,
        client_id: str = EMBEDDED_CLIENT_ID,
        custom_pipe_path: str | None = None,
        transport: IPCTransport | None = None,
        timeout: float = 2.0,
        monotonic_provider: Callable[[], float] | None = None,
        sleeper: Callable[[float], None] | None = None,
        is_stopping: Callable[[], bool] | None = None,
    ):
        self.client_id = client_id
        self.custom_pipe_path = custom_pipe_path
        self._transport: IPCTransport | None = transport
        self.timeout = timeout
        self.monotonic_provider: Callable[[], float] = (
            monotonic_provider if monotonic_provider is not None else time.monotonic
        )
        self._sleeper: Callable[[float], None] = sleeper if sleeper is not None else time.sleep
        self._is_stopping: Callable[[], bool] | None = is_stopping
        self._pipe: IPCTransport | BinaryIO | None = None
        self._sock: Any = None
        self.is_connected: bool = False
        self._lock = threading.RLock()

    @property
    def transport(self) -> IPCTransport | None:
        return self._transport

    @transport.setter
    def transport(self, transport: IPCTransport | None) -> None:
        self._transport = transport

    def _candidate_pipe_paths(self) -> list[str]:
        if self.custom_pipe_path:
            return [self.custom_pipe_path]
        if sys.platform == "win32":
            return [rf"\\.\pipe\discord-ipc-{i}" for i in range(10)]

        env_keys = ["XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP"]
        dirs = [os.environ[k] for k in env_keys if k in os.environ] + ["/tmp"]
        candidates: list[str] = []
        for d in dirs:
            for i in range(10):
                candidate = os.path.join(d, f"discord-ipc-{i}")
                if candidate not in candidates:
                    candidates.append(candidate)
        return candidates

    def _send_on_pipe(
        self, pipe: IPCTransport | BinaryIO, opcode: int, payload: dict[str, Any]
    ) -> None:
        pipe.write(DiscordFrameCodec.encode(opcode, payload))

    def _send(self, opcode: int, payload: dict[str, Any]) -> None:
        with self._lock:
            if not self._pipe:
                raise ConnectionError("Not connected to Discord IPC pipe")
            self._send_on_pipe(self._pipe, opcode, payload)

    def _read_exact_from_pipe(self, pipe: IPCTransport | BinaryIO, n: int) -> bytes:
        """Reads exactly n bytes from the given pipe/socket stream, handling chunked delivery and timeouts."""
        buf = bytearray()
        deadline = self.monotonic_provider() + self.timeout
        while len(buf) < n:
            now = self.monotonic_provider()
            if len(buf) > 0 and now >= deadline:
                raise TimeoutError(f"Discord IPC read timed out after {self.timeout}s")
            remaining = n - len(buf)
            remaining_time = max(0.0, deadline - now)
            if not platform.peek_named_pipe_ready(
                pipe,
                timeout=remaining_time,
                monotonic_provider=self.monotonic_provider,
            ):
                raise TimeoutError(f"Discord IPC read timed out after {self.timeout}s")

            chunk = pipe.read(remaining)
            if not chunk:
                raise ConnectionError("Incomplete IPC stream received from Discord")
            buf.extend(chunk)
        return bytes(buf)

    def _read_exact(self, n: int) -> bytes:
        """Reads exactly n bytes from the underlying pipe/socket stream, handling chunked delivery and timeouts."""
        if not self._pipe:
            raise ConnectionError("Not connected to Discord IPC pipe")
        return self._read_exact_from_pipe(self._pipe, n)

    def _recv_from_pipe(self, pipe: IPCTransport | BinaryIO) -> tuple[int, dict[str, Any]]:
        while True:
            header = self._read_exact_from_pipe(pipe, DiscordFrameCodec.HEADER_SIZE)
            _op, length = DiscordFrameCodec.decode_header(header)
            if length > DiscordFrameCodec.MAX_FRAME_LENGTH:
                raise ValueError(
                    f"Discord IPC frame length {length} exceeds maximum allowed "
                    f"{DiscordFrameCodec.MAX_FRAME_LENGTH}"
                )
            body = self._read_exact_from_pipe(pipe, length)
            op, payload = DiscordFrameCodec.decode(header + body)

            if op == OP_PING:
                self._send_on_pipe(pipe, OP_PONG, payload)
                continue

            if op == OP_CLOSE:
                raise ConnectionError("Discord closed IPC connection")

            return op, payload

    def _recv(self) -> tuple[int, dict[str, Any]]:
        with self._lock:
            if not self._pipe:
                raise ConnectionError("Not connected to Discord IPC pipe")
            try:
                return self._recv_from_pipe(self._pipe)
            except ConnectionError:
                self.close()
                raise

    @staticmethod
    def _close_handles(pipe: IPCTransport | BinaryIO | None, sock: Any) -> None:
        if pipe is not None:
            with contextlib.suppress(Exception):
                pipe.close()
        if sock is not None:
            with contextlib.suppress(Exception):
                sock.close()

    def connect(self, attempts: int | None = None) -> bool:
        """Attempts connection and protocol handshake with Discord IPC without holding locks during I/O."""
        with self._lock:
            if self.is_connected:
                return True
            transport = self._transport
            stale_pipe = self._pipe
            stale_sock = self._sock
            self._pipe = None
            self._sock = None

        self._close_handles(stale_pipe, stale_sock)

        if transport is not None:
            try:
                self._send_on_pipe(transport, OP_HANDSHAKE, {"v": 1, "client_id": self.client_id})
                op, resp = self._recv_from_pipe(transport)
                if op == OP_FRAME and (resp.get("evt") == "READY" or resp.get("cmd") == "DISPATCH"):
                    with self._lock:
                        if self.is_connected:
                            return True
                        self._pipe = transport
                        self.is_connected = True
                        return True
            except Exception:
                pass
            self._close_handles(transport, None)
            return False

        num_attempts = attempts if attempts is not None else (5 if self.custom_pipe_path else 1)
        candidate_paths = self._candidate_pipe_paths()

        for path in candidate_paths:
            for attempt in range(num_attempts):
                if self._is_stopping is not None and self._is_stopping():
                    return False
                should_sleep = False
                sock: Any = None
                pipe: IPCTransport | BinaryIO | None = None
                try:
                    opened: Any = platform.open_discord_pipe(path, timeout=self.timeout)
                    if hasattr(opened, "makefile"):
                        sock = opened
                        pipe = opened.makefile("rwb", buffering=0)
                    else:
                        pipe = opened
                    if pipe is None:
                        raise ConnectionError("Failed to open Discord IPC pipe")

                    self._send_on_pipe(pipe, OP_HANDSHAKE, {"v": 1, "client_id": self.client_id})
                    op, resp = self._recv_from_pipe(pipe)
                    if op == OP_FRAME and (
                        resp.get("evt") == "READY" or resp.get("cmd") == "DISPATCH"
                    ):
                        with self._lock:
                            if self._is_stopping is not None and self._is_stopping():
                                connect_result = False
                            elif self.is_connected:
                                connect_result = True
                            else:
                                self._pipe = pipe
                                self._sock = sock
                                self.is_connected = True
                                return True
                        self._close_handles(pipe, sock)
                        return connect_result
                    self._close_handles(pipe, sock)
                except (OSError, ValueError, ConnectionError):
                    self._close_handles(pipe, sock)
                    should_sleep = attempt < num_attempts - 1
                except Exception:
                    self._close_handles(pipe, sock)
                    raise
                if should_sleep:
                    if self._is_stopping is not None and self._is_stopping():
                        return False
                    self._sleeper(0.025)

        return False

    def close(self) -> None:
        """Closes the active IPC pipe and resets state."""
        with self._lock:
            if self._pipe:
                with contextlib.suppress(Exception):
                    self._pipe.close()
            if self._sock:
                with contextlib.suppress(Exception):
                    self._sock.close()
            self._sock = None
            self._pipe = None
            self.is_connected = False

    def read_frame(self) -> tuple[int, dict[str, Any]]:
        """Receives and decodes the next Discord IPC frame."""
        return self._recv()

    def set_activity(
        self,
        pid: int,
        state: str | None = None,
        details: str | None = None,
        start_timestamp: int | None = None,
        large_image: str | None = "logo",
        large_text: str | None = "Clair Obscur: Expedition 33",
    ) -> bool:
        """Sends a SET_ACTIVITY frame to Discord atomically."""
        assets: dict[str, Any] = {}
        if large_image:
            assets["large_image"] = large_image
        if large_text:
            assets["large_text"] = large_text

        activity: dict[str, Any] = {
            "state": state,
            "details": details,
            "assets": assets,
        }
        if start_timestamp:
            activity["timestamps"] = {"start": start_timestamp}

        payload: dict[str, Any] = {
            "cmd": "SET_ACTIVITY",
            "args": {
                "pid": pid,
                "activity": activity,
            },
            "nonce": str(uuid.uuid4()),
        }
        with self._lock:
            try:
                self._send(OP_FRAME, payload)
                _op, resp = self._recv()
                if isinstance(resp, dict) and resp.get("evt") == "ERROR":
                    logger.error("Discord IPC SET_ACTIVITY error: %s", resp.get("data", resp))
                    self.close()
                    return False
                return True
            except Exception:
                self.close()
                return False

    def clear_activity(self, pid: int) -> bool:
        """Clears the currently displayed Rich Presence activity atomically."""
        payload: dict[str, Any] = {
            "cmd": "SET_ACTIVITY",
            "args": {
                "pid": pid,
                "activity": None,
            },
            "nonce": str(uuid.uuid4()),
        }
        with self._lock:
            try:
                self._send(OP_FRAME, payload)
                _op, resp = self._recv()
                if isinstance(resp, dict) and resp.get("evt") == "ERROR":
                    logger.error("Discord IPC clear_activity error: %s", resp.get("data", resp))
                    self.close()
                    return False
                return True
            except Exception:
                self.close()
                return False


class DiscordRPCManager:
    """Coordinates presence formatting, rate-limiting, and lifecycle management with Discord."""

    is_stopping: Callable[[], bool] | None = None

    def __init__(
        self,
        client: DiscordIPCClient | None = None,
        is_stopping: Callable[[], bool] | None = None,
        monotonic_provider: Callable[[], float] | None = None,
        epoch_provider: Callable[[], float] | None = None,
        jitter_provider: Callable[[float, float], float] | None = None,
    ) -> None:
        self.client_id: str = EMBEDDED_CLIENT_ID
        self.monotonic_provider: Callable[[], float] = (
            monotonic_provider if monotonic_provider is not None else time.monotonic
        )
        self.epoch_provider: Callable[[], float] = (
            epoch_provider if epoch_provider is not None else time.time
        )
        self.jitter_provider: Callable[[float, float], float] = (
            jitter_provider if jitter_provider is not None else random.uniform
        )
        self.is_stopping: Callable[[], bool] | None = is_stopping
        self._is_injected_client: bool = client is not None
        self._client: DiscordIPCClient = (
            client if client is not None else self._create_default_client()
        )
        self._io_lock = threading.RLock()
        self._state_lock = threading.Lock()
        self.last_update_state: PresenceState = None
        self.last_retry_time: float = 0.0
        self._retry_failures: int = 0
        self.base_retry_interval: float = 5.0
        self._last_target_pid: int | None = None

    def _check_stopping(self) -> bool:
        return self.is_stopping is not None and self.is_stopping()

    def _create_default_client(self) -> DiscordIPCClient:
        return DiscordIPCClient(
            self.client_id,
            monotonic_provider=self.monotonic_provider,
            is_stopping=self._check_stopping,
        )

    @property
    def is_injected_client(self) -> bool:
        with self._state_lock:
            return self._is_injected_client

    @property
    def retry_failures(self) -> int:
        with self._state_lock:
            return self._retry_failures

    @retry_failures.setter
    def retry_failures(self, value: int) -> None:
        with self._state_lock:
            self._retry_failures = value

    @property
    def last_target_pid(self) -> int | None:
        with self._state_lock:
            return self._last_target_pid

    @property
    def client(self) -> DiscordIPCClient:
        with self._state_lock:
            return self._client

    @client.setter
    def client(self, client: DiscordIPCClient | None) -> None:
        with self._state_lock:
            if client is not None:
                self._is_injected_client = True
                self._client = client
            else:
                self._is_injected_client = False
                self._client = self._create_default_client()

    @property
    def is_connected(self) -> bool:
        with self._state_lock:
            return self._client.is_connected

    def connect(self) -> bool:
        if self.is_stopping is not None and self.is_stopping():
            return False

        with self._io_lock:
            if self.is_stopping is not None and self.is_stopping():
                return False

            with self._state_lock:
                if self._client.is_connected:
                    return True

                now = self.monotonic_provider()
                if self._retry_failures > 0 and self.last_retry_time != 0.0:
                    delay = min(
                        30.0, self.base_retry_interval * (2 ** max(0, self._retry_failures - 1))
                    )
                    if self._retry_failures > 1:
                        delay += self.jitter_provider(0.0, 0.5)
                    if now - self.last_retry_time < delay:
                        return False

                client = self._client
                is_injected = self._is_injected_client

            try:
                if not is_injected and not client.is_connected:
                    with contextlib.suppress(Exception):
                        client.close()
                res = client.connect()
                connected = bool(getattr(client, "is_connected", True) if res is None else res)
                if not connected and not is_injected:
                    with contextlib.suppress(Exception):
                        client.close()
                with self._state_lock:
                    if connected:
                        self._retry_failures = 0
                        self.last_retry_time = 0.0
                        logger.info("Connected to Discord IPC (Client ID: %s)", self.client_id)
                    else:
                        self._retry_failures += 1
                        self.last_retry_time = now
                return connected
            except Exception:
                if not is_injected:
                    with contextlib.suppress(Exception):
                        client.close()
                with self._state_lock:
                    self._retry_failures += 1
                    self.last_retry_time = now
                return False

    def disconnect(self) -> None:
        with self._io_lock:
            with self._state_lock:
                self._retry_failures = 0
                self.last_retry_time = 0.0
                self.last_update_state = None
                client = self._client
                target_pid = self._last_target_pid or os.getpid()

            try:
                with contextlib.suppress(Exception):
                    client.clear_activity(pid=target_pid)
            finally:
                with contextlib.suppress(Exception):
                    client.close()

            with self._state_lock:
                self.last_update_state = None

    def reconnect(self) -> None:
        with self._io_lock:
            self.disconnect()
            with self._state_lock:
                self.last_retry_time = 0.0
            self.connect()

    def invalidate(self) -> None:
        """Clears the cached presence fingerprint, forcing re-transmission on the next update."""
        with self._state_lock:
            self.last_update_state = None

    def update_presence(
        self,
        payload: PresencePayload | None,
        pid: int | None = None,
        force: bool = False,
    ) -> bool:
        """Transmits the latest presence data to Discord."""

        if self.is_stopping is not None and self.is_stopping():
            return False

        with self._io_lock:
            if self.is_stopping is not None and self.is_stopping():
                return False

            if force:
                with self._state_lock:
                    self.last_update_state = None

            if payload is None:
                with self._state_lock:
                    if not self._client.is_connected:
                        self.last_update_state = IDLE_PRESENCE_STATE
                        return True
                    already_idle = self.last_update_state is IDLE_PRESENCE_STATE
                    client = self._client
                if not already_idle:
                    target_pid = pid if (pid and pid > 0) else os.getpid()
                    try:
                        success = client.clear_activity(pid=target_pid)
                        if not success and client.transport is None:
                            with contextlib.suppress(Exception):
                                client.close()
                        with self._state_lock:
                            if success:
                                self.last_update_state = IDLE_PRESENCE_STATE
                                self._last_target_pid = target_pid
                                return True
                            else:
                                self._client.is_connected = False
                                return False
                    except Exception:
                        if client.transport is None:
                            with contextlib.suppress(Exception):
                                client.close()
                        with self._state_lock:
                            self._client.is_connected = False
                        return False
                return True

            if not self.is_connected:
                if self.is_stopping is not None and self.is_stopping():
                    return False
                if not self.connect():
                    return False

            target_pid = pid if (pid and pid > 0) else os.getpid()

            details_text = truncate_presence_field(payload.details) if payload.details else None
            state_text = truncate_presence_field(payload.state) if payload.state else None
            start_timestamp = payload.start_timestamp
            large_image = payload.large_image or "logo"
            large_text = payload.large_text or "Clair Obscur: Expedition 33"

            # Structured state fingerprint to avoid redundant IPC writes and delimiter collisions
            fingerprint: PresenceFingerprint = (
                details_text,
                state_text,
                start_timestamp,
                large_image,
                large_text,
                target_pid,
            )
            with self._state_lock:
                if fingerprint == self.last_update_state:
                    self._last_target_pid = target_pid
                    return True
                client = self._client

            try:
                success = client.set_activity(
                    pid=target_pid,
                    state=state_text,
                    details=details_text,
                    start_timestamp=start_timestamp,
                    large_image=large_image,
                    large_text=large_text,
                )
                if not success and client.transport is None:
                    with contextlib.suppress(Exception):
                        client.close()
                with self._state_lock:
                    if success:
                        self.last_update_state = fingerprint
                        self._last_target_pid = target_pid
                        logger.info("Status updated: %s - %s", details_text, state_text)
                        return True
                    else:
                        self._client.is_connected = False
                        return False
            except Exception as e:
                logger.error("RPC update error: %s", e)
                if client.transport is None:
                    with contextlib.suppress(Exception):
                        client.close()
                with self._state_lock:
                    self._client.is_connected = False
                return False


__all__ = [
    "EMBEDDED_CLIENT_ID",
    "IDLE_PRESENCE_STATE",
    "OP_CLOSE",
    "OP_FRAME",
    "OP_HANDSHAKE",
    "OP_PING",
    "OP_PONG",
    "PresenceFingerprint",
    "PresenceState",
    "DiscordFrameCodec",
    "IPCTransport",
    "DiscordIPCClient",
    "DiscordRPCManager",
]
