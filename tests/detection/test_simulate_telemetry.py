"""Unit tests for tools/simulate_telemetry.py developer CLI tool."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest
from tests.harness.game_session import GameSessionSimulator
from tools.simulate_telemetry import SCENARIOS, main, play_scenario, write_telemetry


@pytest.mark.slow_integration
def test_write_telemetry_atomic_and_schema(tmp_path: Path) -> None:
    target_file = tmp_path / "expedition33_status.json"
    payload = write_telemetry(
        file_path=target_file,
        zone="Level_Main_OldLumiere",
        in_combat=True,
        enemy_name="Duollistes",
        floor=12,
        checkpoint="Gate",
    )

    assert target_file.is_file()
    read_data = json.loads(target_file.read_text(encoding="utf-8"))
    assert read_data["zone"] == "Level_Main_OldLumiere"
    assert read_data["in_combat"] is True
    assert read_data["enemy_name"] == "Duollistes"
    assert read_data["floor"] == 12
    assert read_data["checkpoint"] == "Gate"
    assert read_data["timestamp"] == payload["timestamp"]

    # Non-combat clears enemy_name and enemies
    non_combat = write_telemetry(
        file_path=target_file,
        zone="Level_Sirene_Main_V2",
        in_combat=False,
        enemy_name="Duollistes",
    )
    assert non_combat["in_combat"] is False
    assert non_combat["enemy_name"] == ""
    assert non_combat["enemies"] == []

    # Explicit enemies list
    enemies = ["Alpha Francois", "Duollistes"]
    multi = write_telemetry(
        file_path=target_file,
        zone="Level_EndlessTower",
        in_combat=True,
        enemy_name="Alpha Francois, Duollistes",
        floor=5,
        enemies=enemies,
    )
    assert multi["enemies"] == enemies
    assert json.loads(target_file.read_text(encoding="utf-8"))["enemies"] == enemies


@pytest.mark.slow_integration
def test_simulate_telemetry_cli_main_write_and_non_combat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target_file = tmp_path / "expedition33_status.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "simulate_telemetry.py",
            "--zone",
            "Level_Custom_Abyss",
            "--combat",
            "--enemy",
            "AbyssWatcher",
            "--enemies",
            "AbyssWatcher",
            "Phantom",
            "--floor",
            "99",
            "--checkpoint",
            "Sanctum",
            "--path",
            str(target_file),
        ],
    )
    main()

    data = json.loads(target_file.read_text(encoding="utf-8"))
    assert data["zone"] == "Level_Custom_Abyss"
    assert data["in_combat"] is True
    assert data["enemy_name"] == "AbyssWatcher"
    assert data["enemies"] == ["AbyssWatcher", "Phantom"]
    assert data["floor"] == 99
    assert data["checkpoint"] == "Sanctum"

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "simulate_telemetry.py",
            "--zone",
            "Level_Sirene_Hub",
            "--enemy",
            "IgnoreMe",
            "--checkpoint",
            "Camp",
            "--path",
            str(target_file),
        ],
    )
    main()

    data_nc = json.loads(target_file.read_text(encoding="utf-8"))
    assert data_nc["zone"] == "Level_Sirene_Hub"
    assert data_nc["in_combat"] is False
    assert data_nc["enemy_name"] == ""
    assert data_nc["enemies"] == []
    assert data_nc["checkpoint"] == "Camp"


@pytest.mark.slow_integration
def test_simulate_telemetry_cli_main_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    target_file = tmp_path / "expedition33_status.json"
    target_file.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(
        sys, "argv", ["simulate_telemetry.py", "--clean", "--path", str(target_file)]
    )
    main()
    assert not target_file.exists()
    assert "Removed telemetry file" in capsys.readouterr().out

    main()
    assert "does not exist" in capsys.readouterr().out


@pytest.mark.slow_integration
def test_simulate_telemetry_cli_loop_and_list_scenarios(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    target_file = tmp_path / "expedition33_status.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "simulate_telemetry.py",
            "--zone",
            "Level_Loop_Test",
            "--loop",
            "--interval",
            "0.1",
            "--path",
            str(target_file),
        ],
    )

    def _interrupt(_seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(time, "sleep", _interrupt)
    main()

    assert json.loads(target_file.read_text(encoding="utf-8"))["zone"] == "Level_Loop_Test"
    out = capsys.readouterr().out
    assert "Refreshing telemetry every 0.1s" in out
    assert "Simulation stopped." in out

    monkeypatch.setattr(sys, "argv", ["simulate_telemetry.py", "--list-scenarios"])
    main()
    list_out = capsys.readouterr().out
    for name in ("boss_fight", "tower_climb", "rare_boss", "multi_enemy"):
        assert name in list_out


@pytest.mark.slow_integration
def test_simulate_telemetry_scenario_definitions() -> None:
    assert "boss_fight" in SCENARIOS and "tower_climb" in SCENARIOS

    boss_steps = SCENARIOS["boss_fight"]
    assert len(boss_steps) == 3
    assert (boss_steps[0].duration, boss_steps[0].zone, boss_steps[0].in_combat) == (
        5.0,
        "Level_Main_OldLumiere",
        False,
    )
    assert (boss_steps[1].duration, boss_steps[1].in_combat, boss_steps[1].enemy_name) == (
        10.0,
        True,
        "Duollistes",
    )
    assert (boss_steps[2].in_combat, boss_steps[2].checkpoint) == (False, "Manor Gardens")

    tower_steps = SCENARIOS["tower_climb"]
    assert len(tower_steps) == 3
    assert tower_steps[0].tower_trial in ((1, 1), [1, 1], "Stage 1, Trial 1")
    assert tower_steps[1].tower_trial in ((1, 2), [1, 2], "Stage 1, Trial 2")
    assert tower_steps[2].tower_trial in ((1, 3), [1, 3], "Stage 1, Trial 3")


@pytest.mark.slow_integration
@pytest.mark.parametrize(
    ("scenario_name", "expected_zone", "expected_combat", "expected_tokens"),
    [
        (
            "boss_fight",
            "Level_Main_OldLumiere",
            False,
            ("Starting scenario 'boss_fight'", "Boss encounter with Duollistes", "Manor Gardens"),
        ),
        (
            "tower_climb",
            "Level_EndlessTower",
            True,
            ("Starting scenario 'tower_climb'", "Stage 1, Trial 1", "Stage 1, Trial 3"),
        ),
    ],
)
def test_simulate_telemetry_play_scenario_di(
    tmp_path: Path,
    scenario_name: str,
    expected_zone: str,
    expected_combat: bool,
    expected_tokens: tuple[str, ...],
) -> None:
    target_file = tmp_path / "expedition33_status.json"
    logs: list[str] = []

    play_scenario(
        scenario_name,
        target_file,
        interval=5.0,
        speed=100.0,
        sleep_fn=lambda _s: None,
        print_fn=logs.append,
    )

    data = json.loads(target_file.read_text(encoding="utf-8"))
    assert data["zone"] == expected_zone
    assert data["in_combat"] is expected_combat
    joined = "\n".join(logs)
    for token in expected_tokens:
        assert token in joined
    assert f"Scenario '{scenario_name}' completed." in joined


@pytest.mark.slow_integration
def test_simulate_telemetry_play_scenario_loop_interrupt_and_invalid(tmp_path: Path) -> None:
    target_file = tmp_path / "expedition33_status.json"
    logs: list[str] = []

    def _interrupt(_s: float) -> None:
        raise KeyboardInterrupt

    play_scenario(
        "boss_fight",
        target_file,
        loop=True,
        sleep_fn=_interrupt,
        print_fn=logs.append,
    )
    assert "Scenario playback stopped." in "\n".join(logs)

    with pytest.raises(ValueError, match="Unknown scenario 'non_existent'"):
        play_scenario("non_existent", tmp_path / "telemetry.json")


@pytest.mark.slow_integration
def test_game_session_simulator_storyboard_playback() -> None:
    with GameSessionSimulator() as session:
        session.start_game()
        session.play_storyboard_scenario("rare_boss")
        state = session.get_game_state()
        assert state.raw_zone == "Level_Main_OldLumiere"
        assert state.in_combat is False
        assert state.raw_checkpoint == "Sanctuary"

        session.play_storyboard_scenario("rare_boss", step_index=1)
        state_boss = session.get_game_state()
        assert state_boss.in_combat is True
        assert "Simon" in state_boss.enemy_name

        with pytest.raises(ValueError, match="Unknown scenario"):
            session.play_storyboard_scenario("non_existent")

        with pytest.raises(IndexError, match="out of range"):
            session.play_storyboard_scenario("rare_boss", step_index=99)
