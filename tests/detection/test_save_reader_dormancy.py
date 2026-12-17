"""Soak tests verifying SaveFileReader dormancy in GameDetector."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from tests.harness import FakeProcess, fs_audit
from tests.harness.fs_audit import FilesystemActivityAudit
from tests.harness.save_builder import SaveFileBuilder

from expedition33_rpc.detection.bridge_provider import BridgeProviderProtocol, BridgeStateProvider
from expedition33_rpc.detection.detector import (
    GameDetector,
    GameState,
)
from expedition33_rpc.detection.save_reader import SaveFileReader

pytestmark = pytest.mark.soak


def _create_test_save_structure(base_dir: Path) -> tuple[Path, str]:
    """Create a realistic UE5 .sav save file structure on disk."""
    profile_dir = base_dir / "76561198097793146"
    profile_dir.mkdir(parents=True, exist_ok=True)
    sav_file = profile_dir / "EXPEDITION_0.sav"
    (
        SaveFileBuilder()
        .with_header(128)
        .with_level("Level_Side_VersosDraft")
        .with_savepoint("Level.SpawnPoint.VersosDraft.CandyLand")
        .with_trailer(128)
        .write_to(sav_file)
    )
    return profile_dir, "Level.SpawnPoint.VersosDraft.CandyLand"


def test_dormancy_active_bridge_zero_disk_io(tmp_path: Path) -> None:
    """Verify zero disk I/O and zero resolve calls when Bridge telemetry is active."""
    _create_test_save_structure(tmp_path)
    real_save_reader = SaveFileReader(base_save_dir=tmp_path)

    original_resolve = real_save_reader.resolve_checkpoint_for_zone
    resolve_calls: list[str] = []

    def tracked_resolve(raw_zone: str, zone_display: str = "") -> str:
        resolve_calls.append(raw_zone)
        return original_resolve(raw_zone, zone_display)

    vars(fs_audit)["_apply_patch"](real_save_reader, "resolve_checkpoint_for_zone", tracked_resolve)

    fake_proc = FakeProcess(pid=4321, name="Sandfall-Win64-Shipping.exe")
    mock_bridge = MagicMock(spec=BridgeProviderProtocol)
    mock_bridge.read_game_data.return_value = {
        "raw_zone": "Level_Side_VersosDraft",
        "in_combat": False,
        "enemy_name": "",
        "checkpoint": "Level.SpawnPoint.VersosDraft.CandyLand",
        "timestamp": 1000.0,
    }

    detector = GameDetector(
        bridge_provider=mock_bridge,
        process_scanner=lambda: [fake_proc],
        save_reader=real_save_reader,
    )

    with FilesystemActivityAudit() as audit:
        for tick in range(500):
            state: GameState = detector.get_game_state(
                now_monotonic=1000.0 + tick, now_epoch=1000.0 + tick
            )
            assert state.is_running is True
            assert state.raw_checkpoint == "Level.SpawnPoint.VersosDraft.CandyLand"

        assert len(resolve_calls) == 0
        assert len(audit.save_reader_fs_calls) == 0


def test_fallback_when_bridge_stale_or_absent(tmp_path: Path) -> None:
    """Verify clean fallback to SaveFileReader when Bridge telemetry is stale or absent."""
    save_dir = tmp_path / "saves"
    _create_test_save_structure(save_dir)
    real_save_reader = SaveFileReader(base_save_dir=save_dir)

    fake_proc = FakeProcess(pid=4321, name="Sandfall-Win64-Shipping.exe")
    mock_bridge = MagicMock(spec=BridgeProviderProtocol)

    detector = GameDetector(
        bridge_provider=mock_bridge,
        process_scanner=lambda: [fake_proc],
        save_reader=real_save_reader,
    )
    detector.has_received_telemetry = True

    with FilesystemActivityAudit() as audit:
        # Scenario A: Stale/None telemetry with known zone
        detector.last_raw_zone = "Level_Side_VersosDraft"
        mock_bridge.read_game_data.return_value = None
        audit.clear()
        state = detector.get_game_state(now_monotonic=2000.0, now_epoch=2000.0)
        assert state.is_running is True
        assert state.raw_checkpoint == "Level.SpawnPoint.VersosDraft.CandyLand"
        assert len(audit.save_reader_fs_calls) > 0

        # Scenario B: Stale/None telemetry with empty zone
        detector.last_raw_zone = ""
        mock_bridge.read_game_data.return_value = None
        audit.clear()
        state_empty = detector.get_game_state(now_monotonic=2001.0, now_epoch=2001.0)
        assert state_empty.raw_checkpoint == ""
        assert len(audit.save_reader_fs_calls) == 0

        # Scenario C: Real BridgeStateProvider with >5.0s elapsed freshness
        telemetry_dir = tmp_path / "telemetry_test"
        telemetry_dir.mkdir(parents=True, exist_ok=True)
        status_file = telemetry_dir / "status.json"
        status_file.write_text('{"timestamp": 1000.0, "raw_zone": "Level_Side_VersosDraft"}')

        current_time = 1010.0
        real_bridge = BridgeStateProvider(
            paths=[str(status_file)],
            epoch_provider=lambda: current_time,
        )
        detector_with_real_bridge = GameDetector(
            bridge_provider=real_bridge,
            process_scanner=lambda: [fake_proc],
            save_reader=real_save_reader,
        )
        detector_with_real_bridge.has_received_telemetry = True
        detector_with_real_bridge.last_raw_zone = "Level_Side_VersosDraft"

        audit.clear()
        state_stale = detector_with_real_bridge.get_game_state(
            now_monotonic=current_time, now_epoch=current_time
        )
        assert state_stale.raw_checkpoint == "Level.SpawnPoint.VersosDraft.CandyLand"


def test_rapid_toggling_stress_10000_cycles(tmp_path: Path) -> None:
    """Verify resilience and zero active-mode FS calls across 10,000 rapid toggling cycles."""
    _create_test_save_structure(tmp_path)
    real_save_reader = SaveFileReader(base_save_dir=tmp_path)

    running_proc = FakeProcess(pid=7777, name="Sandfall-Win64-Shipping.exe")
    procs_container = [running_proc]
    current_data: dict[str, Any] | None = None

    class DynamicBridge:
        def read_bridge_status(self) -> dict[str, Any] | None:
            return None

        def read_game_data(self, min_valid_timestamp: float | None = None) -> dict[str, Any] | None:
            del min_valid_timestamp
            return current_data

        def reset(self) -> None:
            pass

    detector = GameDetector(
        bridge_provider=DynamicBridge(),
        process_scanner=lambda: list(procs_container),
        save_reader=real_save_reader,
    )

    fs_calls_during_active = 0
    state_val = 42

    with FilesystemActivityAudit() as audit:
        for tick in range(10_000):
            state_val = (state_val * 1103515245 + 12345) & 0x7FFFFFFF
            mode = state_val % 7

            if mode in (0, 1):
                current_data = {
                    "raw_zone": "Level_Side_VersosDraft",
                    "checkpoint": "Level.SpawnPoint.VersosDraft.CandyLand",
                    "in_combat": False,
                    "timestamp": 1000.0 + tick,
                }
                is_active = True
            elif mode == 2:
                current_data = {
                    "raw_zone": "EndlessTower_Main",
                    "checkpoint": "",
                    "in_combat": True,
                    "enemy_name": "Duollistes",
                    "tower_trial": (1, 1),
                    "timestamp": 1000.0 + tick,
                }
                is_active = True
            elif mode == 3:
                current_data = {
                    "raw_zone": "Level_MainMenu",
                    "checkpoint": "",
                    "in_combat": False,
                    "timestamp": 1000.0 + tick,
                }
                is_active = True
            elif mode == 4:
                current_data = None
                is_active = False
            elif mode == 5:
                procs_container.clear()
                current_data = None
                is_active = False
            else:
                running_proc = FakeProcess(
                    pid=8000 + (tick % 1000), name="Sandfall-Win64-Shipping.exe"
                )
                procs_container = [running_proc]
                current_data = {
                    "raw_zone": "Level_Side_VersosDraft",
                    "checkpoint": "Level.SpawnPoint.VersosDraft.CandyLand",
                    "in_combat": False,
                    "timestamp": 1000.0 + tick,
                }
                is_active = True

            audit.clear()
            state = detector.get_game_state(now_monotonic=1000.0 + tick, now_epoch=1000.0 + tick)
            assert isinstance(state, GameState)
            assert isinstance(state.is_running, bool)

            if is_active and len(audit.save_reader_fs_calls) > 0:
                fs_calls_during_active += len(audit.save_reader_fs_calls)

    assert fs_calls_during_active == 0
