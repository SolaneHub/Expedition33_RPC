"""Concurrency stress tests for BridgeStateProvider IPC JSON reading."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from tests.harness.telemetry_contention_simulator import TelemetryContentionSimulator

from expedition33_rpc.detection.bridge_provider import BridgeStateProvider


@pytest.mark.integration
def test_bridge_ipc_concurrent_writes_and_reads(tmp_path: Path) -> None:
    """Verifies that BridgeStateProvider safely handles concurrent truncations and writes

    via its 6-attempt retry loop without throwing uncaught filesystem or parsing exceptions.
    """
    status_file = tmp_path / "expedition33_status.json"
    valid_payload = {
        "timestamp": time.time(),
        "zone": "Level_Main_OldLumiere",
        "in_combat": True,
        "enemy_name": "Duollistes — Lumière & Renoir 🎮",
        "floor": None,
        "checkpoint": "Entrance",
    }
    status_file.write_text(json.dumps(valid_payload), encoding="utf-8")

    provider = BridgeStateProvider(paths=[str(status_file)], grace_period=0.5)

    stop_event = threading.Event()
    writer_errors: list[Exception] = []
    reader_errors: list[Exception] = []
    successful_reads = 0

    def writer_loop() -> None:
        try:
            iteration = 0
            while not stop_event.is_set() and iteration < 20:
                iteration += 1
                payload = dict(valid_payload)
                payload["timestamp"] = time.time()
                # 1. Truncate/write partial data to simulate concurrent atomic collisions
                try:
                    raw_bytes = json.dumps(payload).encode("utf-8")
                    # Slice at byte level to potentially split multibyte UTF-8 codepoints
                    split_idx = min(len(raw_bytes) - 5, 25)
                    with open(status_file, "wb") as f:
                        f.write(raw_bytes[:split_idx])  # Malformed / truncated bytes
                except OSError:
                    pass

                time.sleep(0.0005)

                # 2. Write complete valid JSON
                try:
                    with open(status_file, "w", encoding="utf-8") as f:
                        f.write(json.dumps(payload))
                except OSError:
                    pass

                time.sleep(0.001)
        except Exception as e:
            writer_errors.append(e)

    writer_thread = threading.Thread(target=writer_loop, daemon=True)
    writer_thread.start()

    try:
        for _ in range(15):
            try:
                data = provider.read_game_data()
                if data is not None and data.get("raw_zone") == "Level_Main_OldLumiere":
                    successful_reads += 1
            except Exception as e:
                reader_errors.append(e)
            time.sleep(0.0005)
    finally:
        stop_event.set()
        writer_thread.join(timeout=2.0)

    # 1. No uncaught exceptions in reader thread
    assert not reader_errors, f"Reader thread encountered unhandled exceptions: {reader_errors}"
    assert not writer_errors, f"Writer thread failed unexpectedly: {writer_errors}"

    # 2. Concurrency retry loop managed to yield valid reads despite contention
    assert successful_reads > 0, "Expected at least one successful read during concurrent execution"

    # 3. Final read after writer stops yields fully valid state
    final_payload = dict(valid_payload)
    final_payload["timestamp"] = time.time()
    status_file.write_text(json.dumps(final_payload), encoding="utf-8")
    final_data = provider.read_game_data()
    assert final_data is not None
    assert final_data["raw_zone"] == "Level_Main_OldLumiere"


def _make_sample_status() -> dict[str, Any]:
    return {
        "timestamp": 1700000000.0,
        "zone": "Level_Main_OldLumiere",
        "in_combat": True,
        "enemy_name": "Duollistes",
        "floor": None,
        "checkpoint": "Entrance",
    }


@pytest.mark.integration
@pytest.mark.parametrize("failures", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("error_type", [PermissionError, OSError])
def test_bridge_status_recovers_from_transient_locks(
    tmp_path: Path, failures: int, error_type: type[Exception]
) -> None:
    """Verifies transparent recovery of read_bridge_status() across 1..5 transient lock errors."""
    status_file = tmp_path / "expedition33_status.json"
    valid_payload = _make_sample_status()
    status_file.write_text(json.dumps(valid_payload), encoding="utf-8")

    provider = BridgeStateProvider(paths=[str(status_file)])
    simulator = TelemetryContentionSimulator(status_file)

    result = simulator.verify_bridge_provider_resilience(
        provider,
        expected_valid_data=valid_payload,
        transient_failures=failures,
        error_type=error_type,
    )
    assert result == valid_payload


@pytest.mark.integration
@pytest.mark.parametrize("failures", [6, 7])
@pytest.mark.parametrize("error_type", [PermissionError, OSError])
def test_bridge_status_returns_none_when_retries_exhausted(
    tmp_path: Path, failures: int, error_type: type[Exception]
) -> None:
    """Verifies clean fallback to None without raising when 6+ transient errors occur."""
    status_file = tmp_path / "expedition33_status.json"
    status_file.write_text(json.dumps(_make_sample_status()), encoding="utf-8")

    provider = BridgeStateProvider(paths=[str(status_file)])
    simulator = TelemetryContentionSimulator(status_file)

    with simulator.transient_lock(failures=failures, error_type=error_type):
        result = provider.read_bridge_status()

    assert result is None


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["empty", "truncated_json", "broken_utf8"])
def test_bridge_status_handles_partial_writes_and_recovers(tmp_path: Path, mode: str) -> None:
    """Verifies safe handling of partial/corrupt writes and recovery on subsequent valid write."""
    status_file = tmp_path / "expedition33_status.json"
    provider = BridgeStateProvider(paths=[str(status_file)])
    simulator = TelemetryContentionSimulator(status_file)

    simulator.simulate_partial_write(mode=mode)
    assert provider.read_bridge_status() is None

    valid_payload = _make_sample_status()
    status_file.write_text(json.dumps(valid_payload), encoding="utf-8")

    result = simulator.verify_bridge_provider_resilience(
        provider, expected_valid_data=valid_payload
    )
    assert result == valid_payload
