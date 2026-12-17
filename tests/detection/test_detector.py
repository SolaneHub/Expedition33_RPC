"""Tests for GameDetector process discovery, timer tracking, and telemetry providers."""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import sys
import threading
import time
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any, override

import psutil
import pytest
from tests.harness import DualClockHarness, FakeProcess, SaveFileBuilder

from expedition33_rpc.core.platform import read_file_shared_text as _read_file_shared_text
from expedition33_rpc.detection.bridge_provider import BridgeStateProvider
from expedition33_rpc.detection.detector import (
    GameDetector,
    GameState,
    SaveReaderProtocol,
)
from expedition33_rpc.detection.save_reader import SaveFileReader
from expedition33_rpc.detection.timer_tracker import ZoneTimerTracker


def _write_status(status_file: Path, clock: DualClockHarness, **fields: Any) -> None:
    payload: dict[str, Any] = {"timestamp": clock.epoch, **fields}
    status_file.write_text(json.dumps(payload), encoding="utf-8")


def _make_bridge_detector(
    tmp_path: Path,
    *,
    clock: DualClockHarness | None = None,
    procs: list[FakeProcess] | None = None,
    grace_period: float = 0.0,
    save_reader: SaveReaderProtocol | None = None,
    ini_path: Path | None = None,
    idle_poll_interval: float = 5.0,
) -> tuple[GameDetector, Path, DualClockHarness, BridgeStateProvider]:
    clk = clock or DualClockHarness(initial_monotonic=1000.0, initial_epoch=1000.0)
    status_file = tmp_path / "expedition33_status.json"
    provider = BridgeStateProvider(
        paths=[str(status_file)],
        grace_period=grace_period,
        epoch_provider=clk.epoch_clock,
        monotonic_provider=clk.monotonic_clock,
    )
    proc_list = (
        procs if procs is not None else [FakeProcess(pid=1234, name="Sandfall-Win64-Shipping.exe")]
    )
    detector = GameDetector(
        bridge_provider=provider,
        process_scanner=lambda: proc_list,
        save_reader=save_reader,
        game_user_settings_path=ini_path,
        idle_poll_interval=idle_poll_interval,
        monotonic_provider=clk.monotonic_clock,
        epoch_provider=clk.epoch_clock,
    )
    return detector, status_file, clk, provider


# ---------------------------------------------------------------------------
# ZoneTimerTracker State Machine Tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_zone_timer_exploration_combat_pause_transition_and_reset() -> None:
    tracker = ZoneTimerTracker()
    assert tracker.update("Zone A", in_combat=False, now_epoch=1000.0) == 1000.0
    assert tracker.update("Zone A", in_combat=False, now_epoch=1050.0) == 1000.0

    # Combat pauses exploration timer; exiting shifts exploration start forward by combat duration
    tracker2 = ZoneTimerTracker()
    tracker2.update("Zone A", in_combat=False, now_epoch=1000.0, now_monotonic=1000.0)
    assert (
        tracker2.update("Zone A", in_combat=True, now_epoch=1030.0, now_monotonic=1030.0) == 1030.0
    )
    assert (
        tracker2.update("Zone A", in_combat=False, now_epoch=1060.0, now_monotonic=1060.0) == 1030.0
    )

    # Zone transition resets timers; explicit reset clears state
    assert tracker2.update("Zone B", in_combat=False, now_epoch=1100.0) == 1100.0
    assert tracker2.current_zone_id == "Zone B"
    tracker2.reset()
    assert tracker2.current_zone_id is None
    assert tracker2.zone_start_time is None


@pytest.mark.unit
def test_tower_chained_trial_and_ntp_jump_resilience() -> None:
    tracker = ZoneTimerTracker()
    assert (
        tracker.update(
            "Tower", in_combat=True, is_tower=True, current_tower_trial=(1, 1), now_epoch=2000.0
        )
        == 2000.0
    )
    assert (
        tracker.update(
            "Tower", in_combat=True, is_tower=True, current_tower_trial=(1, 2), now_epoch=2045.0
        )
        == 2045.0
    )

    # NTP jumps (+-3600s) without now_monotonic must not corrupt zone_paused_duration
    ntp = ZoneTimerTracker()
    assert ntp.update("Zone A", in_combat=False, now_epoch=1000.0) == 1000.0
    assert ntp.update("Zone A", in_combat=True, now_epoch=1010.0) == 1010.0
    resumed_neg = ntp.update("Zone A", in_combat=False, now_epoch=1010.0 - 3600.0)
    assert isinstance(resumed_neg, float)
    assert 0.0 <= ntp.zone_paused_duration < 10.0

    ntp.update("Zone A", in_combat=True, now_epoch=1020.0)
    resumed_pos = ntp.update("Zone A", in_combat=False, now_epoch=1020.0 + 3600.0)
    assert isinstance(resumed_pos, float)
    assert 0.0 <= ntp.zone_paused_duration < 10.0
    assert resumed_pos < 1010.0


# ---------------------------------------------------------------------------
# Process Discovery & Lifecycle Tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_process_discovery_caching_stop_and_pid_reuse() -> None:
    assert GameDetector(process_scanner=list).find_game_process() is None

    proc = FakeProcess(pid=4001, name="Sandfall-Win64-Shipping.exe")
    procs = [proc]
    detector = GameDetector(process_scanner=lambda: list(procs))

    p1 = detector.find_game_process()
    p2 = detector.find_game_process()
    assert p1 is not None and p2 is not None and p1.pid == p2.pid == 4001

    proc.kill()
    procs.clear()
    assert detector.find_game_process() is None

    # PID reused by unrelated process -> discovers new game process
    old_game = FakeProcess(pid=5555, name="Sandfall-Win64-Shipping.exe")
    procs.append(old_game)
    assert detector.find_game_process() is not None

    procs[:] = [
        FakeProcess(pid=5555, name="chrome.exe", is_running=True),
        FakeProcess(pid=8888, name="Sandfall-Win64-Shipping.exe", is_running=True),
    ]
    found = detector.find_game_process()
    assert found is not None and found.pid == 8888


@pytest.mark.unit
@pytest.mark.parametrize(
    ("proc_name", "target_names"),
    [
        ("Sandfall-WinGDK-Shipping.exe", None),
        ("MyCustomGame.exe", "mycustomgame.exe"),
        ("GameVariantB.exe", ["gamevarianta.exe", "gamevariantb.exe"]),
    ],
)
def test_detector_target_process_names(
    proc_name: str, target_names: str | list[str] | None
) -> None:
    proc = FakeProcess(pid=7777, name=proc_name)
    kwargs: dict[str, Any] = {"process_scanner": lambda: [proc], "bridge_provider": None}
    if target_names is not None:
        kwargs["target_process_names"] = target_names
    detector = GameDetector(**kwargs)
    state = detector.get_game_state()
    assert state.is_running is True
    assert state.process_pid == 7777


# ---------------------------------------------------------------------------
# Telemetry Providers & Coordination Tests
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_bridge_provider_valid_json_and_ttl_validation(tmp_path: Path) -> None:
    bridge_path = tmp_path / "expedition33_status.json"
    simulated_now = 1000.0
    provider = BridgeStateProvider(
        paths=[str(bridge_path)],
        grace_period=0.0,
        epoch_provider=lambda: simulated_now,
    )

    bridge_path.write_text(
        json.dumps(
            {
                "timestamp": simulated_now,
                "zone": "Level_Main_OldLumiere",
                "in_combat": True,
                "enemy_name": "Duollistes",
                "floor": 5,
                "checkpoint": "Entrance",
            }
        ),
        encoding="utf-8",
    )
    data = provider.read_game_data(min_valid_timestamp=simulated_now - 5.0)
    assert data is not None
    assert data["raw_zone"] == "Level_Main_OldLumiere"
    assert data["in_combat"] is True
    assert data["enemy_name"] == "Duollistes"
    assert data["tower_floor"] == 5

    # Stale timestamp (> 5.0s TTL) is rejected
    bridge_path.write_text(
        json.dumps(
            {
                "timestamp": simulated_now - 10.0,
                "zone": "Level_Main_OldLumiere",
                "in_combat": True,
            }
        ),
        encoding="utf-8",
    )
    assert provider.read_game_data(min_valid_timestamp=simulated_now - 20.0) is None


@pytest.mark.integration
@pytest.mark.parametrize(
    "bad_content",
    [
        '{\x00"corrupted": invalid...',
        '{"timestamp": 123.0, "zone": "Leve',
        "",
        "[]",
        json.dumps(
            {"timestamp": "invalid_time", "zone": "Level_Main_OldLumiere", "in_combat": True}
        ),
    ],
)
def test_bridge_provider_rejects_malformed_or_invalid_timestamp_json(
    tmp_path: Path, bad_content: str
) -> None:
    bridge_path = tmp_path / "expedition33_status.json"
    bridge_path.write_text(bad_content, encoding="utf-8")
    provider = BridgeStateProvider(paths=[str(bridge_path)], grace_period=0.0)
    assert provider.read_game_data() is None


@pytest.mark.unit
def test_bridge_provider_non_blocking_on_contention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bridge_path = tmp_path / "expedition33_status.json"
    bridge_path.write_text('{"invalid_partial": ', encoding="utf-8")

    sleep_calls = 0

    def fake_sleep(_seconds: float) -> None:
        nonlocal sleep_calls
        sleep_calls += 1

    monkeypatch.setattr(time, "sleep", fake_sleep)
    provider = BridgeStateProvider(paths=[str(bridge_path)])

    t0 = time.monotonic()
    for _ in range(100):
        assert provider.read_bridge_status() is None
    elapsed = time.monotonic() - t0

    assert sleep_calls == 0
    assert elapsed < 0.1


@pytest.mark.integration
@pytest.mark.parametrize(
    "menu_token",
    [
        "MainMenu",
        "Level_MainMenu",
        "WBP_MM_MainMenu",
        "Map_GameBootstrap",
        "WBP_MM_TitleScreen",
        "WBP_MM_Settings",
        "WBP_MM_NewGame",
        "WBP_MM_LoadScreen",
    ],
)
def test_main_menu_detection(tmp_path: Path, menu_token: str) -> None:
    ini_path = tmp_path / "GameUserSettings.ini"
    ini_path.write_text("[Internationalization]\nLanguage=en\n", encoding="utf-8")
    detector, status_file, clock, _ = _make_bridge_detector(tmp_path, ini_path=ini_path)
    _write_status(
        status_file, clock, zone=menu_token, in_combat=False, enemy_name="", checkpoint=""
    )

    state = detector.get_game_state()
    assert state.is_running is True
    assert state.zone_name == "Main Menu"
    assert state.checkpoint_name == ""
    assert state.in_combat is False


@pytest.mark.unit
def test_bridge_state_provider_hostile_tower_payloads(tmp_path: Path) -> None:
    telemetry_file = tmp_path / "status.json"
    provider = BridgeStateProvider(paths=[str(telemetry_file)], epoch_provider=lambda: 1000.0)

    for trial_val in (["not_an_int", "also_bad"], [True, 2]):
        telemetry_file.write_text(
            json.dumps(
                {
                    "timestamp": 1000.0,
                    "zone": "Endless Tower",
                    "in_combat": True,
                    "tower_floor": True,
                    "tower_trial": trial_val,
                }
            ),
            encoding="utf-8",
        )
        data = provider.read_game_data()
        assert data is not None
        assert data["tower_floor"] is None
        assert data["tower_trial"] is None


@pytest.mark.unit
def test_game_state_immutability_and_replace() -> None:
    state = GameState.create(is_running=True, zone_name="Old Lumiere")
    attr_zone, attr_combat = "zone_name", "in_combat"
    with pytest.raises(FrozenInstanceError):
        setattr(state, attr_zone, "New Lumiere")
    with pytest.raises(FrozenInstanceError):
        setattr(state, attr_combat, True)

    combat_state = GameState.create(in_combat=True, enemy_name="Duollistes")
    peace_state = dataclasses.replace(combat_state, in_combat=False, enemy_name="")
    assert peace_state.in_combat is False
    assert peace_state.enemy_name == ""


@pytest.mark.integration
def test_bridge_provider_concurrent_writer_resilience(tmp_path: Path) -> None:
    bridge_path = tmp_path / "expedition33_status.json"
    provider = BridgeStateProvider(paths=[str(bridge_path)])

    stop = threading.Event()
    stats = {"success": 0, "failure": 0}

    def writer() -> None:
        i = 0
        while not stop.is_set():
            i += 1
            with contextlib.suppress(Exception):
                bridge_path.write_text(
                    json.dumps({"timestamp": time.time(), "zone": f"Zone_{i}", "in_combat": False}),
                    encoding="utf-8",
                )
            time.sleep(0.015)

    t = threading.Thread(target=writer, daemon=True)
    t.start()
    for _ in range(25):
        if provider.read_bridge_status() is None:
            stats["failure"] += 1
        else:
            stats["success"] += 1
        time.sleep(0.001)
    stop.set()
    t.join(timeout=1.0)

    total = stats["success"] + stats["failure"]
    assert total > 0
    assert (stats["failure"] / total) * 100 < 5.0


@pytest.mark.integration
def test_detector_bridge_grace_period_and_checkpoint_retention(tmp_path: Path) -> None:
    clock = DualClockHarness(initial_monotonic=1000.0, initial_epoch=1000.0)
    detector, status_file, clock, _ = _make_bridge_detector(tmp_path, clock=clock, grace_period=2.5)

    _write_status(
        status_file,
        clock,
        raw_zone="Level_Main_OldLumiere",
        in_combat=True,
        enemy_name="Duollistes",
        checkpoint="Entrance",
    )
    st1 = detector.get_game_state(now_monotonic=clock.monotonic, now_epoch=clock.epoch)
    assert st1.zone_name == "Old Lumière"
    assert st1.in_combat is True
    assert st1.checkpoint_name == "Entrance"

    # Bridge glitch within grace period retains cached state
    status_file.unlink()
    clock.advance(1.0)
    st2 = detector.get_game_state(now_monotonic=clock.monotonic, now_epoch=clock.epoch)
    assert st2.zone_name == "Old Lumière"
    assert st2.in_combat is True

    # Past grace period (5.0s > 2.5s), combat expires
    clock.advance(4.0)
    st3 = detector.get_game_state(now_monotonic=clock.monotonic, now_epoch=clock.epoch)
    assert st3.in_combat is False

    # Same-zone empty checkpoint retains last known; zone change resets checkpoint
    _write_status(
        status_file, clock, raw_zone="Level_Main_OldLumiere", in_combat=False, checkpoint="Camp"
    )
    assert (
        detector.get_game_state(
            now_monotonic=clock.monotonic, now_epoch=clock.epoch
        ).checkpoint_name
        == "Campfire"
    )

    clock.advance(2.0)
    _write_status(
        status_file, clock, raw_zone="Level_Main_OldLumiere", in_combat=False, checkpoint=""
    )
    assert (
        detector.get_game_state(
            now_monotonic=clock.monotonic, now_epoch=clock.epoch
        ).checkpoint_name
        == "Campfire"
    )

    clock.advance(2.0)
    _write_status(
        status_file, clock, raw_zone="Level_Main_Monolith", in_combat=False, checkpoint=""
    )
    st_new = detector.get_game_state(now_monotonic=clock.monotonic, now_epoch=clock.epoch)
    assert st_new.zone_name == "The Monolith"
    assert st_new.checkpoint_name == ""


@pytest.mark.integration
def test_read_file_shared_text_unicode_errors_and_deletion_resilience(tmp_path: Path) -> None:
    p = tmp_path / "test.json"
    p.write_text('{"status": "ok"}', encoding="utf-8")
    assert _read_file_shared_text(str(p)) == '{"status": "ok"}'
    with pytest.raises(OSError):
        _read_file_shared_text(str(tmp_path / "nonexistent.json"))

    empty_p = tmp_path / "empty.txt"
    empty_p.write_text("", encoding="utf-8")
    assert _read_file_shared_text(str(empty_p)) == ""

    large_p = tmp_path / "large_unicode.txt"
    target_content = "Expédition 33 — Lumière & Renoir: caffè, naïve, 🎮, 日本語\n" * 1500
    large_p.write_text(target_content, encoding="utf-8", newline="\n")
    assert _read_file_shared_text(str(large_p)) == target_content

    boundary_p = tmp_path / "boundary_unicode.txt"
    boundary_bytes = b"A" * 65534 + "🎮_boundary_ok\n".encode()
    boundary_p.write_bytes(boundary_bytes)
    assert _read_file_shared_text(str(boundary_p)) == boundary_bytes.decode("utf-8")

    corrupt_p = tmp_path / "corrupt_utf8.bin"
    corrupt_p.write_bytes(b"\x80\x81\x82\xff")
    with pytest.raises(UnicodeDecodeError):
        _read_file_shared_text(str(corrupt_p))

    if sys.platform == "win32":
        import ctypes
        import msvcrt

        p_shared = tmp_path / "shared.json"
        p_shared.write_text('{"shared": true}', encoding="utf-8")
        windll: Any = getattr(ctypes, "windll", None)
        k32: Any = getattr(windll, "kernel32", None) if windll is not None else None
        assert k32 is not None
        handle = k32.CreateFileW(str(p_shared), 0x80000000, 1 | 2 | 4, None, 3, 0x80, None)
        assert handle not in (-1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF, None)
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY)
        with open(fd, encoding="utf-8") as f:
            p_shared.unlink()
            assert not p_shared.exists()
            assert f.read() == '{"shared": true}'

    churn_path = tmp_path / "churn.json"
    churn_path.write_text('{"cycle": 0}', encoding="utf-8")
    stop_event = threading.Event()
    errors: list[Exception] = []

    def writer_churn() -> None:
        try:
            for i in range(25):
                if stop_event.is_set():
                    break
                with contextlib.suppress(OSError):
                    churn_path.write_text(f'{{"cycle": {i}}}', encoding="utf-8")
                time.sleep(0.0005)
                with contextlib.suppress(OSError):
                    churn_path.unlink(missing_ok=True)
                time.sleep(0.0005)
        except Exception as e:
            errors.append(e)

    writer_thread = threading.Thread(target=writer_churn, daemon=True)
    writer_thread.start()
    try:
        for _ in range(30):
            with contextlib.suppress(OSError):
                _read_file_shared_text(str(churn_path))
            time.sleep(0.0005)
    finally:
        stop_event.set()
        writer_thread.join(timeout=2.0)
    assert not errors


@pytest.mark.integration
def test_game_detector_language_caching_and_now_propagation(tmp_path: Path) -> None:
    ini = tmp_path / "GameUserSettings.ini"
    ini.write_text("[Internationalization]\nLanguage=it\n", encoding="utf-8")

    detector = GameDetector(game_user_settings_path=ini)
    assert detector.get_game_language() == "it"
    assert detector.get_game_language() == "it"

    ini.write_text("[Internationalization]\nLanguage=fr\n", encoding="utf-8")
    new_mtime = ini.stat().st_mtime + 1.0
    os.utime(ini, (new_mtime, new_mtime))
    assert detector.get_game_language(ini) == "fr"

    # now_monotonic propagation avoids calling monotonic_provider and honors 5s cache window
    time_calls = 0

    def mock_time() -> float:
        nonlocal time_calls
        time_calls += 1
        return 50.0

    det_now = GameDetector(game_user_settings_path=ini, monotonic_provider=mock_time)
    assert det_now.get_game_language(now_monotonic=100.0) == "fr"
    assert det_now.get_game_language(now_monotonic=102.0) == "fr"
    assert time_calls == 0

    # Missing file falls back to "en"
    assert (
        GameDetector(game_user_settings_path=tmp_path / "missing.ini").get_game_language() == "en"
    )


@pytest.mark.unit
def test_detector_idle_polling_backoff_for_psutil_process_iter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scan_calls = 0

    def fake_process_iter(_attrs: Any = None) -> list[Any]:
        nonlocal scan_calls
        scan_calls += 1
        return []

    detector = GameDetector(idle_poll_interval=5.0)
    monkeypatch.setattr(psutil, "process_iter", fake_process_iter)

    assert detector.find_game_process(now_monotonic=0.0) is None
    assert scan_calls == 1
    assert detector.find_game_process(now_monotonic=2.0) is None
    assert detector.find_game_process(now_monotonic=4.9) is None
    assert scan_calls == 1
    assert detector.find_game_process(now_monotonic=5.1) is None
    assert scan_calls == 2
    assert detector.find_game_process(now_monotonic=5.5, force=True) is None
    assert scan_calls == 3


@pytest.mark.integration
def test_tower_trial_normalization_canonical_boss_and_clearing(tmp_path: Path) -> None:
    clock = DualClockHarness(initial_monotonic=1000.0, initial_epoch=1000.0)
    detector, status_file, clock, _ = _make_bridge_detector(tmp_path, clock=clock)

    # Clea's Workshop is NOT tower
    _write_status(
        status_file,
        clock,
        raw_zone="Level_Side_CleasWorkshop",
        in_combat=True,
        enemy_name="Gargoyle",
        checkpoint="Workshop Entrance",
    )
    st_workshop = detector.get_game_state(now_monotonic=clock.monotonic, now_epoch=clock.epoch)
    assert st_workshop.zone_name == "Painting Workshop"
    assert st_workshop.tower_stage_trial is None

    # List tower_trial normalizes to tuple and preserves combat start_time across ticks
    clock.advance(2.0)
    _write_status(
        status_file,
        clock,
        raw_zone="Level_EndlessTower",
        in_combat=True,
        enemy_name="Unknown Grunt",
        tower_trial=[11, 3],
    )
    st_tower1 = detector.get_game_state(now_monotonic=clock.monotonic, now_epoch=clock.epoch)
    assert st_tower1.tower_stage_trial == (11, 3)
    assert st_tower1.enemy_name == "Painted Love"
    start_t1 = st_tower1.start_time

    clock.advance(5.0)
    _write_status(
        status_file,
        clock,
        raw_zone="Level_EndlessTower",
        in_combat=True,
        enemy_name="Unknown Grunt",
        tower_trial=[11, 3],
    )
    st_tower2 = detector.get_game_state(now_monotonic=clock.monotonic, now_epoch=clock.epoch)
    assert st_tower2.start_time == start_t1
    assert st_tower2.tower_stage_trial == (11, 3)

    # Leaving tower or leaving combat clears tower_stage_trial
    clock.advance(2.0)
    _write_status(
        status_file,
        clock,
        raw_zone="Level_Main_OldLumiere",
        in_combat=True,
        enemy_name="Duollistes",
        tower_trial=None,
    )
    assert (
        detector.get_game_state(
            now_monotonic=clock.monotonic, now_epoch=clock.epoch
        ).tower_stage_trial
        is None
    )

    clock.advance(2.0)
    _write_status(
        status_file,
        clock,
        raw_zone="Level_EndlessTower_Trial",
        in_combat=False,
        enemy_name="",
        tower_trial=None,
    )
    assert (
        detector.get_game_state(
            now_monotonic=clock.monotonic, now_epoch=clock.epoch
        ).tower_stage_trial
        is None
    )


@pytest.mark.unit
def test_save_reader_protocol_and_reset_on_game_stop() -> None:
    class TrackingSaveReader:
        def __init__(self) -> None:
            self.reset_calls = 0

        def resolve_checkpoint_for_zone(self, raw_zone: str, zone_display: str = "") -> str:
            del raw_zone, zone_display
            return "Checkpoint_1"

        def reset(self) -> None:
            self.reset_calls += 1

    save_reader = TrackingSaveReader()
    assert isinstance(save_reader, SaveReaderProtocol)

    detector = GameDetector(process_scanner=list, save_reader=save_reader)
    state = detector.get_game_state()
    assert state.is_running is False
    assert save_reader.reset_calls == 1

    # Defaults to None -> empty checkpoints
    det_none = GameDetector(
        process_scanner=lambda: [FakeProcess(pid=1234, name="Sandfall-Win64-Shipping.exe")],
        bridge_provider=None,
    )
    st_none = det_none.get_game_state()
    assert st_none.raw_checkpoint == "" and st_none.checkpoint_name == ""


@pytest.mark.integration
def test_detector_save_reader_dormancy_and_fallback(tmp_path: Path) -> None:
    save_dir = tmp_path / "Saved" / "SaveGames"
    sav_path = save_dir / "EXPEDITION_0.sav"
    SaveFileBuilder().with_level("Level_Side_VersosDraft").with_savepoint(
        "Level.SpawnPoint.VersosDraft.CandyLand"
    ).write_to(sav_path)

    class SpySaveReader(SaveFileReader):
        def __init__(self, base_save_dir: Path) -> None:
            super().__init__(base_save_dir=base_save_dir)
            self.resolve_calls = 0

        @override
        def resolve_checkpoint_for_zone(self, raw_zone: str, zone_display: str = "") -> str:
            self.resolve_calls += 1
            return super().resolve_checkpoint_for_zone(raw_zone, zone_display)

    save_reader = SpySaveReader(base_save_dir=save_dir)
    detector, status_file, clock, _ = _make_bridge_detector(tmp_path, save_reader=save_reader)

    # 1. Bridge fresh with checkpoint -> SaveReader strictly dormant
    _write_status(
        status_file,
        clock,
        raw_zone="Level_Side_VersosDraft",
        in_combat=False,
        checkpoint="BridgeCheckpoint",
    )
    st1 = detector.get_game_state(now_monotonic=clock.monotonic, now_epoch=clock.epoch)
    assert st1.raw_checkpoint == "BridgeCheckpoint"
    assert save_reader.resolve_calls == 0

    # 2. Bridge checkpoint empty -> SaveReader resolves and updates on fast travel
    clock.advance(2.0)
    _write_status(
        status_file, clock, raw_zone="Level_Side_VersosDraft", in_combat=False, checkpoint=""
    )
    st2 = detector.get_game_state(now_monotonic=clock.monotonic, now_epoch=clock.epoch)
    assert st2.raw_checkpoint == "Level.SpawnPoint.VersosDraft.CandyLand"
    assert save_reader.resolve_calls >= 1

    clock.advance(2.0)
    _write_status(
        status_file, clock, raw_zone="Level_Side_VersosDraft", in_combat=False, checkpoint=""
    )
    SaveFileBuilder().with_level("Level_Side_VersosDraft").with_savepoint(
        "Level.SpawnPoint.VersosDraft.NewCamp"
    ).write_to(sav_path)
    new_mtime = sav_path.stat().st_mtime + 2.0
    os.utime(sav_path, (new_mtime, new_mtime))
    st3 = detector.get_game_state(now_monotonic=clock.monotonic, now_epoch=clock.epoch)
    assert st3.raw_checkpoint == "Level.SpawnPoint.VersosDraft.NewCamp"

    # 3. Bridge drops -> fallback to SaveReader
    clock.advance(2.0)
    status_file.unlink()
    st4 = detector.get_game_state(now_monotonic=clock.monotonic, now_epoch=clock.epoch)
    assert st4.is_running is True
    assert st4.raw_checkpoint == "Level.SpawnPoint.VersosDraft.NewCamp"

    # 4. Without save_reader, empty bridge checkpoint stays empty
    det_no_save, sf2, clk2, _ = _make_bridge_detector(tmp_path / "no_save", save_reader=None)
    sf2.parent.mkdir(parents=True, exist_ok=True)
    _write_status(sf2, clk2, raw_zone="Level_Side_VersosDraft", in_combat=False, checkpoint="")
    assert (
        det_no_save.get_game_state(
            now_monotonic=clk2.monotonic, now_epoch=clk2.epoch
        ).raw_checkpoint
        == ""
    )


@pytest.mark.unit
def test_detector_is_starting_consecutive_ticks_without_telemetry() -> None:
    mock_proc = FakeProcess(pid=1234, name="Sandfall-Win64-Shipping.exe")
    detector = GameDetector(process_scanner=lambda: [mock_proc], bridge_provider=None)

    for tick in range(1, 5):
        state = detector.get_game_state(
            now_monotonic=1700000000.0 + tick, now_epoch=1700000000.0 + tick
        )
        assert state.is_running is True
        assert state.is_starting is True
        assert state.raw_zone == "Starting"
        assert state.zone_name == "Starting..."
        assert detector.last_raw_zone != "Starting"
        assert detector.timer_tracker.current_zone_id != "Starting"


@pytest.mark.unit
def test_detector_clock_epoch_does_not_corrupt_monotonic_scan_backoff() -> None:
    mock_proc = FakeProcess(pid=1234, name="Sandfall-Win64-Shipping.exe")
    clock = DualClockHarness(initial_monotonic=100.0, initial_epoch=1770000000.0)
    detector = GameDetector(
        process_scanner=lambda: [mock_proc],
        bridge_provider=None,
        monotonic_provider=clock.monotonic_clock,
    )
    state = detector.get_game_state(now_monotonic=clock.epoch, now_epoch=clock.epoch)
    assert state.is_running is True
    assert detector.find_game_process() is not None


@pytest.mark.integration
def test_game_detector_resets_and_invalidates_paths_on_pid_reuse(tmp_path: Path) -> None:
    clock = DualClockHarness(initial_monotonic=1000.0, initial_epoch=1000.0)
    status_file = tmp_path / "expedition33_status.json"
    _write_status(
        status_file,
        clock,
        raw_zone="Level_EndlessTower",
        checkpoint="Level.SpawnPoint.Manor.Entry",
        in_combat=True,
        tower_trial=[2, 1],
    )

    class SpyBridgeProvider(BridgeStateProvider):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.reset_calls = 0

        @override
        def reset(self) -> None:
            self.reset_calls += 1
            super().reset()

    class SpySaveReader(SaveFileReader):
        def __init__(self, base_save_dir: Path) -> None:
            super().__init__(base_save_dir=base_save_dir)
            self.reset_calls = 0

        @override
        def reset(self) -> None:
            self.reset_calls += 1
            super().reset()

    dir_a = tmp_path / "install_a" / "Sandfall" / "Binaries" / "Win64"
    dir_b = tmp_path / "install_b" / "Sandfall" / "Binaries" / "Win64"
    dir_a.mkdir(parents=True)
    dir_b.mkdir(parents=True)
    exe_a = dir_a / "Sandfall-Win64-Shipping.exe"
    exe_b = dir_b / "Sandfall-Win64-Shipping.exe"

    bridge_provider = SpyBridgeProvider(
        paths=[str(status_file)],
        grace_period=0.0,
        epoch_provider=clock.epoch_clock,
        monotonic_provider=clock.monotonic_clock,
    )
    save_reader = SpySaveReader(base_save_dir=tmp_path / "Saved" / "SaveGames")
    current_proc = [
        FakeProcess(
            pid=4321, name="Sandfall-Win64-Shipping.exe", exe_path=str(exe_a), create_time=1000.0
        )
    ]

    detector = GameDetector(
        bridge_provider=bridge_provider,
        save_reader=save_reader,
        process_scanner=lambda: list(current_proc),
        monotonic_provider=clock.monotonic_clock,
        epoch_provider=clock.epoch_clock,
    )

    s1 = detector.get_game_state(now_monotonic=clock.monotonic, now_epoch=clock.epoch)
    assert s1.is_running is True
    assert detector.has_received_telemetry is True
    assert detector.game_exe_path == str(exe_a)
    assert detector.game_win64_dir == dir_a
    assert s1.win64_dir == dir_a
    assert s1.exe_path == os.path.normpath(str(exe_a))

    # Rapid PID reuse with different create_time and exe_path without idle tick
    clock.advance(1000.0)
    current_proc[0] = FakeProcess(
        pid=4321, name="Sandfall-Win64-Shipping.exe", exe_path=str(exe_b), create_time=2000.0
    )
    status_file.unlink()

    s2 = detector.get_game_state(now_monotonic=clock.monotonic, now_epoch=clock.epoch)
    assert s2.is_running is True
    assert s2.is_starting is True
    assert detector.has_received_telemetry is False
    assert detector.last_raw_zone == ""
    assert detector.last_raw_checkpoint == ""
    assert detector.current_tower_trial is None
    assert bridge_provider.reset_calls == 1
    assert save_reader.reset_calls == 1
    assert detector.game_exe_path == str(exe_b)
    assert detector.game_win64_dir == dir_b
    assert detector.timer_tracker.zone_start_time == 2000.0


@pytest.mark.unit
def test_detector_caches_steam_resolver_and_propagates_now_and_config(tmp_path: Path) -> None:
    mock_proc = FakeProcess(pid=2468, name="Sandfall-Win64-Shipping.exe")
    tracker = ZoneTimerTracker()
    detector = GameDetector(
        timer_tracker=tracker,
        process_scanner=lambda: [mock_proc],
        bridge_provider=None,
        idle_poll_interval=7.5,
    )
    assert detector.idle_poll_interval == 7.5
    r1: Any = vars(detector)["_steam_resolver"]
    state = detector.get_game_state(now_monotonic=100.0, now_epoch=1700000000.0)
    assert state.start_time == 1700000000.0
    assert tracker.zone_start_time == 1700000000.0
    assert r1 is not None and vars(detector)["_steam_resolver"] is r1

    # SaveFileReader binary shared read sanity
    save_dir = tmp_path / "Saved" / "SaveGames"
    save_dir.mkdir(parents=True)
    (save_dir / "Save_0.sav").write_bytes(b"GVAS\x00\x00\x00\x00Level_SpringMeadows\x00")
    res = SaveFileReader(base_save_dir=save_dir).get_latest_save_dir()
    assert res is None or isinstance(res, str)
