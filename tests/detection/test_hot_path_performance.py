"""Hot-path latency and O(1) process-detection guard tests.

Verifies architectural performance invariants without modifying production code:
- BridgeStateProvider.read_bridge_status() median latency stays well under budget.
- GameDetector uses the O(1) cached_pid path in active state (zero psutil.process_iter re-scans).
- GameDetector enforces idle_poll_interval backoff when idle (zero busy-spin).
"""

from __future__ import annotations

import json
import statistics
import time
from pathlib import Path
from unittest.mock import patch

import psutil
import pytest
from tests.harness import DualClockHarness, FakeProcess

from expedition33_rpc.detection.bridge_provider import BridgeStateProvider
from expedition33_rpc.detection.detector import GameDetector

# Sample realistic telemetry payload matching bridge/scripts/main.lua schema
_SAMPLE_STATUS_PAYLOAD = {
    "in_combat": True,
    "enemy_name": "Duollistes",
    "enemies": ["Duollistes"],
    "zone": "Old Lumiere",
    "raw_zone": "Level_Main_OldLumiere",
    "raw_level": "Level_Main_OldLumiere",
    "world_path": "",
    "checkpoint": "Entrance",
    "floor": None,
    "tower_floor": None,
    "tower_trial": None,
    "timestamp": 1_700_000_000,
}


def _measure_read_bridge_status_median_ms(
    status_file: Path,
    iterations: int,
    warmup: int = 10,
) -> float:
    """Measure median single-call latency (ms) of BridgeStateProvider.read_bridge_status()."""
    provider = BridgeStateProvider(paths=[str(status_file)])
    for _ in range(warmup):
        result = provider.read_bridge_status()
        assert result is not None

    samples_ms: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        result = provider.read_bridge_status()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert result is not None
        samples_ms.append(elapsed_ms)

    return statistics.median(samples_ms)


@pytest.mark.ci
def test_bridge_read_status_latency_ci_guard(tmp_path: Path) -> None:
    """CI-safe latency guard: median read_bridge_status() over 50 iterations stays under 5.0 ms.

    Local architectural target is < 1.0 ms median (enforced in the soak benchmark).
    CI runners use a conservative 5.0 ms ceiling to prevent scheduling flakiness.
    """
    status_file = tmp_path / "expedition33_status.json"
    status_file.write_text(json.dumps(_SAMPLE_STATUS_PAYLOAD), encoding="utf-8")

    median_ms = _measure_read_bridge_status_median_ms(status_file, iterations=50)
    assert median_ms < 5.0, (
        f"BridgeStateProvider.read_bridge_status() CI median latency {median_ms:.3f} ms >= 5.0 ms"
    )


@pytest.mark.soak
def test_bridge_read_status_latency_soak_under_1ms(tmp_path: Path) -> None:
    """Architectural benchmark: median read_bridge_status() over 200 iterations is < 1.0 ms."""
    status_file = tmp_path / "expedition33_status.json"
    status_file.write_text(json.dumps(_SAMPLE_STATUS_PAYLOAD), encoding="utf-8")

    median_ms = _measure_read_bridge_status_median_ms(status_file, iterations=200, warmup=20)
    assert median_ms < 1.0, (
        f"BridgeStateProvider.read_bridge_status() median latency {median_ms:.3f} ms >= 1.0 ms"
    )


@pytest.mark.integration
def test_detector_active_cached_pid_skips_process_iter(tmp_path: Path) -> None:
    """In active state, GameDetector.find_game_process()/get_game_state() uses O(1) cached_pid path.

    psutil.process_iter must be called exactly once for initial discovery and 0 times
    on subsequent active polls.
    """
    status_file = tmp_path / "expedition33_status.json"
    base_epoch = 1_700_000_000.0
    status_file.write_text(
        json.dumps({**_SAMPLE_STATUS_PAYLOAD, "timestamp": int(base_epoch)}),
        encoding="utf-8",
    )

    clock = DualClockHarness(initial_monotonic=10.0, initial_epoch=base_epoch)
    fake_proc = FakeProcess(
        pid=4333,
        name="Sandfall-Win64-Shipping.exe",
        is_running=True,
        create_time=base_epoch - 5.0,
        exe_path=str(tmp_path / "Sandfall-Win64-Shipping.exe"),
    )

    iter_calls = 0
    pid_lookup_calls: list[int] = []

    def fake_process_iter(attrs: list[str] | None = None) -> list[FakeProcess]:
        nonlocal iter_calls
        _ = attrs
        iter_calls += 1
        return [fake_proc]

    def fake_process_cls(pid: int) -> FakeProcess:
        pid_lookup_calls.append(pid)
        if pid == fake_proc.pid:
            return fake_proc
        raise psutil.NoSuchProcess(pid)

    provider = BridgeStateProvider(
        paths=[str(status_file)],
        epoch_provider=clock.epoch_clock,
        monotonic_provider=clock.monotonic_clock,
    )
    detector = GameDetector(
        bridge_provider=provider,
        process_scanner=None,
        idle_poll_interval=5.0,
        monotonic_provider=clock.monotonic_clock,
        epoch_provider=clock.epoch_clock,
    )

    with (
        patch.object(psutil, "process_iter", side_effect=fake_process_iter),
        patch.object(psutil, "Process", side_effect=fake_process_cls),
    ):
        # First poll discovers game via process_iter and caches PID
        state1 = detector.get_game_state()
        assert state1.is_running is True
        assert state1.process_pid == 4333
        assert detector.cached_pid == 4333
        assert iter_calls == 1
        assert pid_lookup_calls == []

        # Next 25 active polls must strictly use O(1) psutil.Process(cached_pid)
        for _ in range(25):
            clock.advance(2.0)
            st = detector.get_game_state()
            assert st.is_running is True
            assert st.process_pid == 4333

        assert iter_calls == 1, f"Expected 1 process_iter call total, got {iter_calls}"
        assert len(pid_lookup_calls) == 25
        assert all(pid == 4333 for pid in pid_lookup_calls)


@pytest.mark.integration
def test_detector_idle_respects_backoff_without_busy_spin() -> None:
    """In idle state, GameDetector.find_game_process()/get_game_state() respects idle_poll_interval."""
    clock = DualClockHarness(initial_monotonic=100.0, initial_epoch=1_700_000_000.0)
    iter_calls = 0

    def fake_process_iter(attrs: list[str] | None = None) -> list[FakeProcess]:
        nonlocal iter_calls
        _ = attrs
        iter_calls += 1
        return []

    detector = GameDetector(
        process_scanner=None,
        idle_poll_interval=5.0,
        monotonic_provider=clock.monotonic_clock,
        epoch_provider=clock.epoch_clock,
    )

    with patch.object(psutil, "process_iter", side_effect=fake_process_iter):
        # t = 100.0 -> initial scan runs
        assert detector.get_game_state().is_running is False
        assert iter_calls == 1

        # Rapid polls inside [100.0, 104.9] must NOT re-scan
        for _ in range(10):
            clock.advance(0.49)  # advances to 104.9
            assert detector.get_game_state().is_running is False
        assert iter_calls == 1, f"Idle backoff violated: expected 1 scan, got {iter_calls}"

        # t = 105.1 -> backoff elapsed, exactly 1 new scan runs (avoid float-sum boundary)
        clock.advance(0.2)
        assert detector.get_game_state().is_running is False
        assert iter_calls == 2

        # Another burst inside [105.0, 109.0] must NOT re-scan
        for _ in range(4):
            clock.advance(1.0)
            assert detector.get_game_state().is_running is False
        assert iter_calls == 2
