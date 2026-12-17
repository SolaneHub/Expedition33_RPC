"""Verifies binary framing, handshake, activity payloads, and loopback transport for Discord IPC."""

from __future__ import annotations

import json
import logging
import os
import struct
import sys
import threading
import time
import uuid
from typing import Any, override

import pytest
from tests.harness import (
    DiscordFaultInjector,
    DiscordPipeSimulator,
    DualClockHarness,
    MockDiscordServer,
)

from expedition33_rpc.core import platform
from expedition33_rpc.core.orchestrator import AppOrchestrator
from expedition33_rpc.core.presence import PresencePayload
from expedition33_rpc.detection.detector import GameDetector
from expedition33_rpc.integrations.discord_rpc import (
    IDLE_PRESENCE_STATE,
    OP_CLOSE,
    OP_FRAME,
    OP_HANDSHAKE,
    OP_PING,
    OP_PONG,
    DiscordIPCClient,
    DiscordRPCManager,
)


def _make_sim_mgr(
    *, auto_respond: bool = True, **mgr_kwargs: Any
) -> tuple[DiscordRPCManager, DiscordIPCClient, DiscordPipeSimulator]:
    pipe = DiscordPipeSimulator(auto_respond_set_activity=auto_respond)
    client = DiscordIPCClient(client_id="test_client", transport=pipe)
    manager = DiscordRPCManager(client=client, **mgr_kwargs)
    return manager, client, pipe


def _bogus_pipe_path() -> str:
    unique = uuid.uuid4().hex[:12]
    if sys.platform == "win32":
        return rf"\\.\pipe\nonexistent-discord-ipc-{unique}"
    return f"/tmp/nonexistent-discord-ipc-{unique}"


# ---------------------------------------------------------------------------
# Unit Tests (Mock Pipe Simulator)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_wire_protocol_framing_handshake_and_set_activity() -> None:
    pipe = DiscordPipeSimulator()
    pipe.queue_response({"cmd": "DISPATCH", "evt": "READY", "data": {}})
    pipe.queue_response({"cmd": "SET_ACTIVITY", "data": {}})

    client = DiscordIPCClient(client_id="123456789", transport=pipe)
    assert client.connect() is True
    assert client.is_connected is True

    written = bytes(pipe.written_data)
    out_op, out_len = struct.unpack("<II", written[:8])
    assert out_op == OP_HANDSHAKE
    out_body = json.loads(written[8 : 8 + out_len].decode("utf-8"))
    assert out_body == {"v": 1, "client_id": "123456789"}

    assert (
        client.set_activity(
            pid=9999,
            state="Exploring Old Lumiere",
            details="In Combat with Duollistes",
            start_timestamp=1700000000,
            large_image="logo",
            large_text="Expedition 33",
        )
        is True
    )

    frames = pipe.drain_all_frames()
    assert len(frames) == 2
    op, body = frames[1]
    assert op == OP_FRAME
    assert body["cmd"] == "SET_ACTIVITY"
    assert body["args"]["pid"] == 9999
    assert body["args"]["activity"]["state"] == "Exploring Old Lumiere"
    assert body["args"]["activity"]["details"] == "In Combat with Duollistes"
    assert body["args"]["activity"]["timestamps"]["start"] == 1700000000


@pytest.mark.unit
def test_update_presence_dirty_checking_invalidate_force_and_assets() -> None:
    assert not hasattr(PresencePayload, "small_image")
    assert not hasattr(PresencePayload, "small_text")

    manager, _, pipe = _make_sim_mgr()
    assert manager.connect() is True
    pipe.drain_all_frames()

    p_none_text = PresencePayload(
        details="Exploring Old Lumiere",
        state="In Combat",
        start_timestamp=1700000000,
        large_image="logo",
        large_text=None,
    )
    assert manager.update_presence(p_none_text, pid=9999) is True
    frames = pipe.drain_all_frames()
    assert len(frames) == 1
    assert frames[0][1]["args"]["activity"]["assets"]["large_text"] == "Clair Obscur: Expedition 33"
    assert isinstance(manager.last_update_state, tuple)
    assert manager.last_update_state[4] == "Clair Obscur: Expedition 33"

    # Explicit default or empty large_text normalizes to same fingerprint -> suppressed
    for alt_text in ("Clair Obscur: Expedition 33", ""):
        p_same = PresencePayload(
            details="Exploring Old Lumiere",
            state="In Combat",
            start_timestamp=1700000000,
            large_image="logo",
            large_text=alt_text,
        )
        assert manager.update_presence(p_same, pid=9999) is True
        assert pipe.drain_all_frames() == []

    # invalidate() and force=True bypass dirty check
    manager.invalidate()
    assert manager.update_presence(p_none_text, pid=9999) is True
    assert len(pipe.drain_all_frames()) == 1
    assert manager.update_presence(p_none_text, pid=9999, force=True) is True
    assert len(pipe.drain_all_frames()) == 1

    # Changing large_image/large_text emits update
    p_custom = PresencePayload(
        details="Exploring Old Lumiere",
        state="In Combat",
        start_timestamp=1700000000,
        large_image="lumiere",
        large_text="Custom Mission Title",
    )
    assert manager.update_presence(p_custom, pid=9999) is True
    assets = pipe.drain_all_frames()[0][1]["args"]["activity"]["assets"]
    assert assets["large_image"] == "lumiere"
    assert assets["large_text"] == "Custom Mission Title"


# ---------------------------------------------------------------------------
# Integration Tests (Real Loopback IPC Transport)
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_discord_ipc_loopback_handshake_activity_clear_and_recovery() -> None:
    with MockDiscordServer() as server:
        client1 = DiscordIPCClient(client_id="test_client_123", custom_pipe_path=server.pipe_path)
        assert client1.connect() is True
        assert client1.set_activity(
            pid=4321,
            state="Exploring Old Lumiere",
            details="In Combat with Duollistes",
            start_timestamp=1700000000,
        )
        assert client1.clear_activity(pid=4321) is True
        client1.close()
        assert client1.is_connected is False

        client2 = DiscordIPCClient(client_id="client_2", custom_pipe_path=server.pipe_path)
        assert client2.connect() is True
        assert client2.set_activity(pid=222, state="Zone B", details="Combat") is True
        client2.close()

        frames = server.get_frames()
        assert frames[0][0] == OP_HANDSHAKE
        assert frames[1][1]["cmd"] == "SET_ACTIVITY"
        assert frames[1][1]["args"]["pid"] == 4321
        assert frames[2][1]["args"]["activity"] is None
        assert server.connection_count >= 2
        client_ids = [f[1].get("client_id") for f in frames if f[0] == OP_HANDSHAKE]
        assert "test_client_123" in client_ids and "client_2" in client_ids


@pytest.mark.integration
def test_discord_rpc_manager_loopback_lifecycle_rapid_reconnect_and_failure() -> None:
    with MockDiscordServer() as server:
        client = DiscordIPCClient(client_id="manager_test", custom_pipe_path=server.pipe_path)
        manager = DiscordRPCManager(client=client)

        payload = PresencePayload(
            details="Flying Manor",
            state="Exploring",
            start_timestamp=1700000000,
            large_image="logo",
            large_text="Clair Obscur: Expedition 33",
        )
        assert manager.update_presence(payload, pid=5432) is True
        assert manager.is_connected is True

        frames_count = len(server.get_frames())
        manager.update_presence(payload, pid=5432)
        assert len(server.get_frames()) == frames_count

        # Rapid reconnect and disconnect->connect do not hit auto-throttling
        manager.reconnect()
        assert manager.is_connected is True
        manager.disconnect()
        assert manager.is_connected is False
        assert manager.last_retry_time == 0.0
        assert manager.connect() is True
        manager.disconnect()

    fail_client = DiscordIPCClient(client_id="fail_manager", custom_pipe_path=_bogus_pipe_path())
    assert fail_client.connect(attempts=1) is False
    mgr_fail = DiscordRPCManager(client=fail_client)
    assert mgr_fail.connect() is False
    assert mgr_fail.retry_failures == 1
    assert mgr_fail.connect() is False  # throttled


@pytest.mark.unit
def test_discord_ipc_client_chunked_stream_and_deterministic_timeout() -> None:
    clock = DualClockHarness(initial_monotonic=500.0)
    stream = DiscordFaultInjector(chunk_size=2, sleeper=clock.advance)
    stream.queue_response(
        {"cmd": "DISPATCH", "evt": "READY", "data": {"user": {"username": "Gamer"}}}
    )
    client = DiscordIPCClient(
        client_id="test_chunked",
        transport=stream,
        timeout=1.0,
        monotonic_provider=clock.monotonic_clock,
    )
    assert client.connect() is True

    stream.queue_response({"cmd": "SET_ACTIVITY", "data": {}})
    stream.chunk_size = 1
    stream.read_latency = 0.4
    with pytest.raises(TimeoutError, match="timed out after 1.0s"):
        client.read_frame()


@pytest.mark.unit
def test_discord_rpc_manager_injected_client_retention() -> None:
    manager, custom_client, _ = _make_sim_mgr()
    assert manager.connect() is True
    manager.disconnect()
    assert manager.is_connected is False
    assert manager.client is custom_client
    assert manager.connect() is True
    assert manager.is_connected is True


@pytest.mark.integration
def test_discord_ipc_client_and_orchestrator_freeze_chaos() -> None:
    with MockDiscordServer(simulate_freeze=True) as server:
        start = time.perf_counter()
        client = DiscordIPCClient(
            client_id="chaos_test", custom_pipe_path=server.pipe_path, timeout=0.02
        )
        assert client.connect(attempts=1) is False
        assert client.is_connected is False
        assert time.perf_counter() - start < 2.0

    with MockDiscordServer(simulate_freeze=False) as server:
        active_client = DiscordIPCClient(
            client_id="chaos_midsession", custom_pipe_path=server.pipe_path, timeout=0.02
        )
        orchestrator = AppOrchestrator(
            rpc_manager=DiscordRPCManager(client=active_client),
            detector=GameDetector(bridge_provider=None),
            auto_install_bridge=False,
            sync_startup=False,
        )
        assert orchestrator.rpc_manager.connect() is True
        orchestrator.rpc_manager.update_presence(
            PresencePayload(details="SafeZone", state="Exploring")
        )
        safe_fp = orchestrator.rpc_manager.last_update_state
        assert safe_fp is not None

        server.simulate_freeze = True
        t0 = time.perf_counter()
        orchestrator.rpc_manager.update_presence(
            PresencePayload(details="DeadlockZone", state="Exploring")
        )
        assert time.perf_counter() - t0 < 1.0
        assert orchestrator.rpc_manager.is_connected is False
        assert orchestrator.rpc_manager.last_update_state == safe_fp


@pytest.mark.unit
def test_is_stopping_prevents_connect_update_and_orchestrator_reconnect() -> None:
    stopping = False
    manager, _, pipe = _make_sim_mgr(is_stopping=lambda: stopping)
    assert manager.connect() is True
    manager.disconnect()
    pipe.clear_outgoing()

    stopping = True
    assert manager.connect() is False
    assert (
        manager.update_presence(PresencePayload(details="Old Lumiere", state="Exploring")) is False
    )
    assert manager.is_connected is False
    assert len(pipe.written_data) == 0

    orch_pipe = DiscordPipeSimulator(auto_respond_set_activity=True)
    orch_mgr = DiscordRPCManager(
        client=DiscordIPCClient(client_id="orch_stop", transport=orch_pipe)
    )
    orch = AppOrchestrator(
        rpc_manager=orch_mgr,
        detector=GameDetector(bridge_provider=None),
        auto_install_bridge=False,
        sync_startup=False,
    )
    orch.start()
    orch.stop()
    assert orch.running is False
    assert orch.worker_thread is None
    orch_pipe.clear_outgoing()
    assert orch.step_update() is None
    assert orch_mgr.is_connected is False
    assert len(orch_pipe.written_data) == 0


@pytest.mark.unit
def test_rpc_manager_truncates_multibyte_utf8_fields_to_128_bytes() -> None:
    manager, _, pipe = _make_sim_mgr()
    assert manager.connect() is True
    pipe.drain_all_frames()

    payload = PresencePayload(details="É" * 100, state="🎮" * 50, start_timestamp=1700000000)
    assert manager.update_presence(payload, pid=1234) is True
    act = pipe.drain_all_frames()[0][1]["args"]["activity"]
    assert len(act["details"].encode("utf-8")) <= 128
    assert len(act["state"].encode("utf-8")) <= 128


@pytest.mark.unit
def test_discord_ipc_client_handles_op_ping_and_op_close() -> None:
    pipe = DiscordPipeSimulator()
    pipe.queue_response({"cmd": "DISPATCH", "evt": "READY", "data": {}})
    client = DiscordIPCClient(client_id="ping_close_client", transport=pipe)
    assert client.connect() is True
    pipe.drain_all_frames()

    ping_payload = {"nonce": "test_ping_nonce_12345"}
    pipe.queue_response(ping_payload, op=OP_PING)
    pipe.queue_response({"cmd": "SET_ACTIVITY", "data": {}}, op=OP_FRAME)
    assert client.set_activity(pid=4321, details="Testing Ping Response") is True
    frames = pipe.drain_all_frames()
    assert len(frames) == 2
    assert frames[1] == (OP_PONG, ping_payload)

    pipe.queue_response({"code": 4000, "message": "Closed"}, op=OP_CLOSE)
    with pytest.raises(ConnectionError, match="Discord closed IPC connection"):
        client.read_frame()
    assert client.is_connected is False
    assert pipe.is_closed is True

    pipe2 = DiscordPipeSimulator()
    pipe2.queue_response({"cmd": "DISPATCH", "evt": "READY", "data": {}})
    client2 = DiscordIPCClient(client_id="close_2", transport=pipe2)
    assert client2.connect() is True
    pipe2.queue_response({"code": 4001, "message": "Closed"}, op=OP_CLOSE)
    assert client2.set_activity(pid=1234, details="Close test") is False
    assert client2.is_connected is False


@pytest.mark.unit
def test_discord_rpc_manager_disconnect_uses_last_target_pid() -> None:
    manager, _, pipe = _make_sim_mgr()
    assert manager.last_target_pid is None
    assert manager.connect() is True
    manager.update_presence(
        PresencePayload(details="Flying Manor", state="Exploring", start_timestamp=1700000000),
        pid=77123,
    )
    assert manager.last_target_pid == 77123
    pipe.drain_all_frames()

    manager.disconnect()
    frames = pipe.drain_all_frames()
    assert len(frames) == 1
    assert frames[0][1]["args"]["pid"] == 77123
    assert frames[0][1]["args"]["activity"] is None

    mgr_fb, _, pipe_fb = _make_sim_mgr()
    assert mgr_fb.connect() is True
    pipe_fb.drain_all_frames()
    mgr_fb.disconnect()
    assert pipe_fb.drain_all_frames()[0][1]["args"]["pid"] == os.getpid()


@pytest.mark.unit
def test_discord_evt_error_unit_closes_and_preserves_cache(
    caplog: pytest.LogCaptureFixture,
) -> None:
    pipe = DiscordPipeSimulator()
    pipe.queue_response({"cmd": "DISPATCH", "evt": "READY", "data": {}})
    pipe.queue_response(
        {"cmd": "SET_ACTIVITY", "evt": "ERROR", "data": {"code": 4000, "message": "Invalid"}}
    )
    pipe.queue_response({"cmd": "DISPATCH", "evt": "READY", "data": {}})
    pipe.queue_response(
        {"cmd": "SET_ACTIVITY", "evt": "ERROR", "data": {"code": 4001, "message": "Denied"}}
    )
    client = DiscordIPCClient(client_id="evt_err", transport=pipe)
    manager = DiscordRPCManager(client=client)
    assert manager.connect() is True

    with caplog.at_level(logging.ERROR):
        assert (
            manager.update_presence(
                PresencePayload(details="Lumière", state="Exploring", start_timestamp=None),
                pid=1234,
            )
            is False
        )
        assert manager.last_update_state is None
        assert client.is_connected is False
        assert client.connect() is True
        assert client.clear_activity(pid=1234) is False
        assert client.is_connected is False

    assert len([r for r in caplog.records if r.levelno == logging.ERROR]) >= 2


@pytest.mark.integration
def test_discord_evt_error_closes_real_handle_preserves_state_and_retries() -> None:
    call_count = 0

    def handler(opcode: int, payload: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
        nonlocal call_count
        if opcode == OP_HANDSHAKE:
            return (OP_FRAME, {"cmd": "DISPATCH", "evt": "READY", "data": {}})
        if opcode == OP_FRAME and payload.get("cmd") == "SET_ACTIVITY":
            call_count += 1
            if call_count in (1, 3):
                return (
                    OP_FRAME,
                    {
                        "cmd": "SET_ACTIVITY",
                        "evt": "ERROR",
                        "data": {"code": 4000, "message": "Rejected"},
                        "nonce": payload.get("nonce"),
                    },
                )
            return (
                OP_FRAME,
                {
                    "cmd": "SET_ACTIVITY",
                    "data": payload.get("args", {}).get("activity"),
                    "evt": None,
                    "nonce": payload.get("nonce"),
                },
            )
        return None

    with MockDiscordServer(handler=handler) as server:
        client = DiscordIPCClient(client_id="evt_err_real", custom_pipe_path=server.pipe_path)
        manager = DiscordRPCManager(client=client)
        payload = PresencePayload(details="Forgotten Battlefield", state="Exploring")
        try:
            assert manager.update_presence(payload, pid=4321) is False
            assert manager.is_connected is False
            assert manager.last_update_state is None
            assert server.wait_for_disconnect(expected_count=1, timeout=2.0) is True

            assert manager.update_presence(payload, pid=4321) is True
            assert manager.is_connected is True
            saved_fp = manager.last_update_state
            assert saved_fp is not None
            assert server.connection_count == 2

            assert manager.update_presence(None, pid=4321) is False
            assert manager.is_connected is False
            assert manager.last_update_state == saved_fp
            assert server.wait_for_disconnect(expected_count=2, timeout=2.0) is True
        finally:
            manager.disconnect()
            client.close()


@pytest.mark.unit
def test_discord_rpc_manager_start_timestamp_none_dirty_checks_single_frame() -> None:
    clock = DualClockHarness(initial_monotonic=1000.0, initial_epoch=1_700_000_000.0)
    pipe = DiscordPipeSimulator(auto_respond_set_activity=True)
    client = DiscordIPCClient(
        client_id="none_ts", transport=pipe, monotonic_provider=clock.monotonic_clock
    )
    manager = DiscordRPCManager(
        client=client, monotonic_provider=clock.monotonic_clock, epoch_provider=clock.epoch_clock
    )
    assert manager.connect() is True
    pipe.drain_all_frames()

    payload = PresencePayload(details="Old Lumière", state="Exploring", start_timestamp=None)
    for step in range(10):
        assert manager.update_presence(payload, pid=4321) is True
        clock.advance(2.0 if step % 2 == 0 else 10.0)
        if step == 5:
            clock.simulate_ntp_jump(-300.0)

    frames = pipe.drain_all_frames()
    assert len(frames) == 1
    assert "timestamps" not in frames[0][1]["args"]["activity"]

    assert (
        manager.update_presence(
            PresencePayload(details="Old Lumière", state="Exploring", start_timestamp=1700000500),
            pid=4321,
        )
        is True
    )
    assert pipe.drain_all_frames()[0][1]["args"]["activity"]["timestamps"] == {"start": 1700000500}


@pytest.mark.unit
def test_discord_rpc_manager_deterministic_backoff_with_jitter_and_dual_clock() -> None:
    clock = DualClockHarness(initial_monotonic=1000.0, initial_epoch=1_700_000_000.0)
    jitter_calls: list[tuple[float, float]] = []

    def fixed_jitter(low: float, high: float) -> float:
        jitter_calls.append((low, high))
        return 0.25

    class FailingClient(DiscordIPCClient):
        @override
        def connect(self, attempts: int | None = None) -> bool:
            del attempts
            return False

    fail_client = FailingClient(client_id="det_backoff", monotonic_provider=clock.monotonic_clock)
    manager = DiscordRPCManager(
        client=fail_client,
        monotonic_provider=clock.monotonic_clock,
        epoch_provider=clock.epoch_clock,
        jitter_provider=fixed_jitter,
    )

    assert manager.connect() is False
    assert manager.retry_failures == 1
    assert manager.last_retry_time == 1000.0

    clock.simulate_ntp_jump(-10_000.0)

    for expected_failures, wait_s in ((2, 5.0), (3, 10.25), (4, 20.25), (5, 30.25)):
        clock.advance(wait_s - 0.01)
        assert manager.connect() is False
        assert manager.retry_failures == expected_failures - 1
        clock.advance(0.01)
        assert manager.connect() is False
        assert manager.retry_failures == expected_failures

    assert all(bounds == (0.0, 0.5) for bounds in jitter_calls)

    clock.advance(40.0)
    ok_client = DiscordIPCClient(
        client_id="det_ok",
        transport=DiscordPipeSimulator(auto_respond_set_activity=True),
        monotonic_provider=clock.monotonic_clock,
    )
    manager.client = ok_client
    assert manager.connect() is True
    assert manager.retry_failures == 0
    assert manager.last_retry_time == 0.0

    # Unexpected drop allows immediate retry, then backoff applies, disconnect resets
    ok_client.close()
    clock.advance(1.0)
    manager.client = fail_client
    assert manager.connect() is False
    assert manager.retry_failures == 1
    clock.advance(1.0)
    assert manager.connect() is False
    assert manager.retry_failures == 1
    manager.disconnect()
    assert manager.retry_failures == 0
    assert manager.last_retry_time == 0.0


@pytest.mark.unit
def test_discord_rpc_manager_default_client_reuse_clock_and_dynamic_is_stopping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = DualClockHarness()
    mono = clock.monotonic_clock
    open_calls: list[str] = []
    stopping = False

    def spy_open(path: str, timeout: float = 5.0) -> Any:
        del timeout
        nonlocal stopping
        open_calls.append(path)
        stopping = True
        raise FileNotFoundError("no pipe")

    monkeypatch.setattr(platform, "open_discord_pipe", spy_open)

    manager = DiscordRPCManager(monotonic_provider=mono)
    initial_client = manager.client
    assert initial_client.monotonic_provider is mono

    manager.is_stopping = lambda: stopping
    assert manager.connect() is False
    assert len(open_calls) == 1
    assert manager.client is initial_client

    manager.disconnect()
    assert manager.client is initial_client
    assert manager.client.monotonic_provider is mono


@pytest.mark.unit
@pytest.mark.parametrize("mode", ["posix", "win32"])
def test_discord_ipc_client_connect_routes_through_platform_open_discord_pipe(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    opened_calls: list[tuple[str, float]] = []

    class FakeSocket:
        def __init__(self, stream: DiscordPipeSimulator) -> None:
            self.stream = stream
            self.makefile_args: list[tuple[str, int]] = []
            self.closed = False

        def makefile(self, mode_arg: str, buffering: int = -1) -> DiscordPipeSimulator:
            self.makefile_args.append((mode_arg, buffering))
            return self.stream

        def close(self) -> None:
            self.closed = True

    stream = DiscordPipeSimulator(auto_respond_set_activity=True)
    fake_sock = FakeSocket(stream) if mode == "posix" else None
    pipe_path = "/tmp/fake-discord-ipc-0" if mode == "posix" else r"\\.\pipe\fake-discord-ipc-0"
    timeout = 1.5 if mode == "posix" else 2.5

    def fake_open(path: str, timeout: float = 5.0) -> Any:
        opened_calls.append((path, timeout))
        return fake_sock if fake_sock is not None else stream

    monkeypatch.setattr(platform, "open_discord_pipe", fake_open)
    client = DiscordIPCClient(
        client_id=f"{mode}_route", custom_pipe_path=pipe_path, timeout=timeout
    )
    assert client.connect(attempts=1) is True
    assert opened_calls == [(pipe_path, timeout)]
    if fake_sock is not None:
        assert fake_sock.makefile_args == [("rwb", 0)]
    client.close()
    assert stream.is_closed is True


@pytest.mark.integration
def test_discord_ipc_client_connect_precloses_stale_handle_and_manager_closes_on_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with MockDiscordServer() as server:
        client = DiscordIPCClient(client_id="preclose_test", custom_pipe_path=server.pipe_path)
        assert client.connect(attempts=5) is True
        client.is_connected = False
        assert client.connect(attempts=5) is True
        assert server.wait_for_disconnect(expected_count=1, timeout=2.0) is True
        assert server.connection_count == 2
        client.close()
        assert server.wait_for_disconnect(expected_count=2, timeout=2.0) is True

    closed_clients: list[bool] = []

    class ExplodingClient(DiscordIPCClient):
        @override
        def connect(self, attempts: int | None = None) -> bool:
            del attempts
            raise RuntimeError("Unexpected transport explosion")

        @override
        def close(self) -> None:
            closed_clients.append(True)
            super().close()

    monkeypatch.setattr(
        "expedition33_rpc.integrations.discord_rpc.DiscordIPCClient", ExplodingClient
    )
    manager = DiscordRPCManager()
    assert manager.connect() is False
    assert len(closed_clients) >= 2


@pytest.mark.integration
def test_discord_rpc_manager_concurrent_connect_zero_fd_leak() -> None:
    def slow_handshake(opcode: int, payload: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
        if opcode == OP_HANDSHAKE:
            time.sleep(0.02)
            return (OP_FRAME, {"cmd": "DISPATCH", "evt": "READY", "data": {}})
        if opcode == OP_FRAME and payload.get("cmd") == "SET_ACTIVITY":
            return (
                OP_FRAME,
                {"cmd": "SET_ACTIVITY", "data": None, "evt": None, "nonce": payload.get("nonce")},
            )
        return None

    with MockDiscordServer(handler=slow_handshake) as server:
        client = DiscordIPCClient(client_id="conc_fd", custom_pipe_path=server.pipe_path)
        manager = DiscordRPCManager(client=client)
        barrier = threading.Barrier(4)
        results: list[bool] = []
        errors: list[Exception] = []
        lock = threading.Lock()

        def worker() -> None:
            try:
                barrier.wait()
                ok = manager.connect()
                with lock:
                    results.append(ok)
            except Exception as exc:
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        try:
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5.0)
            assert errors == [] and all(results)
            assert server.connection_count == 1
        finally:
            manager.disconnect()
        assert server.wait_for_disconnect(expected_count=1, timeout=2.0) is True


@pytest.mark.unit
def test_discord_rpc_manager_concurrent_update_presence_none_ts_and_disconnect_race() -> None:
    manager, _, pipe = _make_sim_mgr()
    assert manager.connect() is True
    pipe.drain_all_frames()

    payload = PresencePayload(details="Old Lumière", state="Exploring", start_timestamp=None)
    barrier = threading.Barrier(8)
    errors: list[Exception] = []

    def update_worker() -> None:
        try:
            barrier.wait()
            assert manager.update_presence(payload, pid=4321) is True
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=update_worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    assert errors == []
    assert len(pipe.drain_all_frames()) == 1

    write_entered = threading.Event()
    allow_resume = threading.Event()
    pause_next = True
    slow_pipe = DiscordFaultInjector(auto_respond_set_activity=True)
    race_mgr = DiscordRPCManager(
        client=DiscordIPCClient(client_id="conc_disc_race", transport=slow_pipe)
    )
    assert race_mgr.connect() is True
    slow_pipe.drain_all_frames()

    def pause_on_write(_data: bytes) -> None:
        nonlocal pause_next
        if pause_next:
            pause_next = False
            write_entered.set()
            allow_resume.wait(timeout=5.0)

    slow_pipe.write_hook = pause_on_write
    race_payload = PresencePayload(details="Lumière", state="Exploring", start_timestamp=None)
    race_errors: list[Exception] = []

    def run_fn(fn: Any) -> None:
        try:
            fn()
        except Exception as exc:
            race_errors.append(exc)

    t_upd = threading.Thread(
        target=run_fn, args=(lambda: race_mgr.update_presence(race_payload, pid=999),)
    )
    t_upd.start()
    assert write_entered.wait(timeout=2.0)

    t_disc = threading.Thread(target=run_fn, args=(race_mgr.disconnect,))
    t_disc.start()
    allow_resume.set()
    t_upd.join(timeout=5.0)
    t_disc.join(timeout=5.0)

    assert race_errors == []
    assert race_mgr.is_connected is False
    assert race_mgr.last_update_state is None

    assert race_mgr.connect() is True
    slow_pipe.drain_all_frames()
    assert race_mgr.update_presence(race_payload, pid=999) is True
    assert len(slow_pipe.drain_all_frames()) == 1


@pytest.mark.unit
def test_discord_ipc_client_connect_and_close_non_blocking_under_slow_pipe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_entered = threading.Event()
    allow_open_finish = threading.Event()
    stopping = False

    def slow_open(_path: str, timeout: float = 5.0) -> Any:
        del timeout
        open_entered.set()
        allow_open_finish.wait(timeout=2.0)
        raise FileNotFoundError("Simulated slow pipe")

    monkeypatch.setattr(platform, "open_discord_pipe", slow_open)
    client = DiscordIPCClient(
        client_id="slow_pipe_client",
        custom_pipe_path="/tmp/fake-slow-pipe",
        is_stopping=lambda: stopping,
    )
    connect_result: list[bool] = []
    t = threading.Thread(target=lambda: connect_result.append(client.connect(attempts=2)))
    t.start()

    assert open_entered.wait(timeout=1.0) is True
    t0 = time.perf_counter()
    client.close()
    assert time.perf_counter() - t0 < 0.25

    stopping = True
    allow_open_finish.set()
    t.join(timeout=2.0)
    assert connect_result == [False]


@pytest.mark.unit
def test_discord_rpc_manager_idle_standby_disconnected_and_connected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probed_paths: list[str] = []

    def spy_open(path: str, timeout: float = 5.0) -> Any:
        del timeout
        probed_paths.append(path)
        raise FileNotFoundError("should not probe")

    monkeypatch.setattr(platform, "open_discord_pipe", spy_open)
    manager_disc = DiscordRPCManager()
    assert manager_disc.update_presence(None, pid=1234) is True
    assert manager_disc.is_connected is False
    assert manager_disc.last_update_state is IDLE_PRESENCE_STATE
    assert probed_paths == []
    assert manager_disc.update_presence(None, pid=1234) is True
    assert probed_paths == []

    manager_conn, _, pipe = _make_sim_mgr()
    assert manager_conn.connect() is True
    pipe.drain_all_frames()
    assert (
        manager_conn.update_presence(
            PresencePayload(details="Lumière", state="Exploring", start_timestamp=1700000000),
            pid=4321,
        )
        is True
    )
    assert len(pipe.drain_all_frames()) == 1

    assert manager_conn.update_presence(None, pid=4321) is True
    assert manager_conn.last_update_state is IDLE_PRESENCE_STATE
    frames = pipe.drain_all_frames()
    assert len(frames) == 1
    assert frames[0][1]["cmd"] == "SET_ACTIVITY"
    assert frames[0][1]["args"]["pid"] == 4321
    assert frames[0][1]["args"]["activity"] is None

    assert manager_conn.update_presence(None, pid=4321) is True
    assert pipe.drain_all_frames() == []
