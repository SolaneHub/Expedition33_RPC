"""Soak tests verifying SaveFileReader dormancy in GameDetector."""

from __future__ import annotations

from pathlib import Path
from typing import override

import pytest
from tests.harness import FakeBridgeProvider, FakeProcess
from tests.harness.fs_audit import FilesystemActivityAudit
from tests.harness.save_builder import SaveFileBuilder

from expedition33_rpc.detection.bridge_provider import BridgeStateProvider
from expedition33_rpc.detection.detector import (
    GameDetector,
    GameState,
)
from expedition33_rpc.detection.save_reader import SaveFileReader

pytestmark = pytest.mark.soak


class _TrackingSaveFileReader(SaveFileReader):
    """SaveFileReader subclass recording resolve_checkpoint_for_zone invocations."""

    def __init__(self, base_save_dir: Path) -> None:
        super().__init__(base_save_dir=base_save_dir)
        self.resolve_calls: list[str] = []

    @override
    def resolve_checkpoint_for_zone(self, raw_zone: str, zone_display: str = "") -> str:
        self.resolve_calls.append(raw_zone)
        return super().resolve_checkpoint_for_zone(raw_zone, zone_display)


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
    real_save_reader = _TrackingSaveFileReader(base_save_dir=tmp_path)

    fake_proc = FakeProcess(pid=4321, name="Sandfall-Win64-Shipping.exe")
    fake_bridge = FakeBridgeProvider(
        payload={
            "raw_zone": "Level_Side_VersosDraft",
            "in_combat": False,
            "enemy_name": "",
            "checkpoint": "Level.SpawnPoint.VersosDraft.CandyLand",
            "timestamp": 1000.0,
        }
    )

    detector = GameDetector(
        bridge_provider=fake_bridge,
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

        assert len(real_save_reader.resolve_calls) == 0
        assert len(audit.save_reader_fs_calls) == 0


def test_fallback_when_bridge_stale_or_absent(tmp_path: Path) -> None:
    """Verify clean fallback to SaveFileReader when Bridge telemetry is stale or absent."""
    save_dir = tmp_path / "saves"
    _create_test_save_structure(save_dir)
    real_save_reader = SaveFileReader(base_save_dir=save_dir)

    fake_proc = FakeProcess(pid=4321, name="Sandfall-Win64-Shipping.exe")
    fake_bridge = FakeBridgeProvider()

    detector = GameDetector(
        bridge_provider=fake_bridge,
        process_scanner=lambda: [fake_proc],
        save_reader=real_save_reader,
    )
    detector.has_received_telemetry = True

    with FilesystemActivityAudit() as audit:
        # Scenario A: Stale/None telemetry with known zone
        detector.last_raw_zone = "Level_Side_VersosDraft"
        fake_bridge.clear()
        audit.clear()
        state = detector.get_game_state(now_monotonic=2000.0, now_epoch=2000.0)
        assert state.is_running is True
        assert state.raw_checkpoint == "Level.SpawnPoint.VersosDraft.CandyLand"
        assert len(audit.save_reader_fs_calls) > 0

        # Scenario B: Stale/None telemetry with empty zone
        detector.last_raw_zone = ""
        fake_bridge.clear()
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
    fake_bridge = FakeBridgeProvider()

    detector = GameDetector(
        bridge_provider=fake_bridge,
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
                fake_bridge.set_payload(
                    {
                        "raw_zone": "Level_Side_VersosDraft",
                        "checkpoint": "Level.SpawnPoint.VersosDraft.CandyLand",
                        "in_combat": False,
                        "timestamp": 1000.0 + tick,
                    }
                )
                is_active = True
            elif mode == 2:
                fake_bridge.set_payload(
                    {
                        "raw_zone": "EndlessTower_Main",
                        "checkpoint": "",
                        "in_combat": True,
                        "enemy_name": "Duollistes",
                        "tower_trial": (1, 1),
                        "timestamp": 1000.0 + tick,
                    }
                )
                is_active = True
            elif mode == 3:
                fake_bridge.set_payload(
                    {
                        "raw_zone": "Level_MainMenu",
                        "checkpoint": "",
                        "in_combat": False,
                        "timestamp": 1000.0 + tick,
                    }
                )
                is_active = True
            elif mode == 4:
                fake_bridge.clear()
                is_active = False
            elif mode == 5:
                procs_container.clear()
                fake_bridge.clear()
                is_active = False
            else:
                running_proc = FakeProcess(
                    pid=8000 + (tick % 1000), name="Sandfall-Win64-Shipping.exe"
                )
                procs_container = [running_proc]
                fake_bridge.set_payload(
                    {
                        "raw_zone": "Level_Side_VersosDraft",
                        "checkpoint": "Level.SpawnPoint.VersosDraft.CandyLand",
                        "in_combat": False,
                        "timestamp": 1000.0 + tick,
                    }
                )
                is_active = True

            audit.clear()
            state = detector.get_game_state(now_monotonic=1000.0 + tick, now_epoch=1000.0 + tick)
            assert isinstance(state, GameState)
            assert isinstance(state.is_running, bool)

            if is_active and len(audit.save_reader_fs_calls) > 0:
                fs_calls_during_active += len(audit.save_reader_fs_calls)

    assert fs_calls_during_active == 0
