"""Unit tests for tools/simulate_telemetry.py developer CLI tool."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from tools.simulate_telemetry import SCENARIOS, main, play_scenario, write_telemetry


@pytest.mark.unit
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
    assert "timestamp" in read_data
    assert read_data["timestamp"] == payload["timestamp"]


@pytest.mark.unit
def test_write_telemetry_non_combat_clears_enemy(tmp_path: Path) -> None:
    target_file = tmp_path / "expedition33_status.json"
    payload = write_telemetry(
        file_path=target_file,
        zone="Level_Sirene_Main_V2",
        in_combat=False,
        enemy_name="Duollistes",
    )

    assert target_file.is_file()
    assert payload["in_combat"] is False
    assert payload["enemy_name"] == ""
    assert payload["enemies"] == []


@pytest.mark.unit
def test_write_telemetry_with_explicit_enemies(tmp_path: Path) -> None:
    target_file = tmp_path / "expedition33_status.json"
    enemies = ["Alpha Francois", "Duollistes"]
    payload = write_telemetry(
        file_path=target_file,
        zone="Level_EndlessTower",
        in_combat=True,
        enemy_name="Alpha Francois, Duollistes",
        floor=5,
        enemies=enemies,
    )

    assert target_file.is_file()
    read_data = json.loads(target_file.read_text(encoding="utf-8"))
    assert read_data["enemies"] == enemies
    assert read_data["enemies"] == payload["enemies"]
    assert read_data["floor"] == 5
    assert read_data["in_combat"] is True


@pytest.mark.unit
def test_simulate_telemetry_cli_main_write(tmp_path: Path) -> None:
    target_file = tmp_path / "expedition33_status.json"
    cli_args = [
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
    ]

    with patch("sys.argv", cli_args):
        main()

    assert target_file.is_file()
    data = json.loads(target_file.read_text(encoding="utf-8"))
    assert data["zone"] == "Level_Custom_Abyss"
    assert data["in_combat"] is True
    assert data["enemy_name"] == "AbyssWatcher"
    assert data["enemies"] == ["AbyssWatcher", "Phantom"]
    assert data["floor"] == 99
    assert data["checkpoint"] == "Sanctum"


@pytest.mark.unit
def test_simulate_telemetry_cli_main_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target_file = tmp_path / "expedition33_status.json"
    target_file.write_text("{}", encoding="utf-8")
    assert target_file.exists()

    cli_args = ["simulate_telemetry.py", "--clean", "--path", str(target_file)]
    with patch("sys.argv", cli_args):
        main()

    assert not target_file.exists()
    out = capsys.readouterr().out
    assert "Removed telemetry file" in out

    # Test clean on non-existent file
    with patch("sys.argv", cli_args):
        main()
    out_missing = capsys.readouterr().out
    assert "does not exist" in out_missing


@pytest.mark.unit
def test_simulate_telemetry_cli_non_combat(tmp_path: Path) -> None:
    target_file = tmp_path / "expedition33_status.json"
    cli_args = [
        "simulate_telemetry.py",
        "--zone",
        "Level_Sirene_Hub",
        "--enemy",
        "IgnoreMe",
        "--checkpoint",
        "Camp",
        "--path",
        str(target_file),
    ]

    with patch("sys.argv", cli_args):
        main()

    assert target_file.is_file()
    data = json.loads(target_file.read_text(encoding="utf-8"))
    assert data["zone"] == "Level_Sirene_Hub"
    assert data["in_combat"] is False
    assert data["enemy_name"] == ""
    assert data["enemies"] == []
    assert data["checkpoint"] == "Camp"


@pytest.mark.unit
def test_simulate_telemetry_cli_loop(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target_file = tmp_path / "expedition33_status.json"
    cli_args = [
        "simulate_telemetry.py",
        "--zone",
        "Level_Loop_Test",
        "--loop",
        "--interval",
        "0.1",
        "--path",
        str(target_file),
    ]

    with (
        patch("sys.argv", cli_args),
        patch("time.sleep", side_effect=KeyboardInterrupt),
    ):
        main()

    assert target_file.is_file()
    data = json.loads(target_file.read_text(encoding="utf-8"))
    assert data["zone"] == "Level_Loop_Test"
    out = capsys.readouterr().out
    assert "Refreshing telemetry every 0.1s" in out
    assert "Simulation stopped." in out


@pytest.mark.unit
def test_simulate_telemetry_scenario_definitions() -> None:
    """Verifies that predefined scenarios match specification requirements."""
    assert "boss_fight" in SCENARIOS
    assert "tower_climb" in SCENARIOS

    boss_steps = SCENARIOS["boss_fight"]
    assert len(boss_steps) == 3
    # Step 1: 5s exploration in Level_Main_OldLumiere
    assert boss_steps[0].duration == 5.0
    assert boss_steps[0].zone == "Level_Main_OldLumiere"
    assert boss_steps[0].in_combat is False
    # Step 2: 10s combat encounter with Duollistes
    assert boss_steps[1].duration == 10.0
    assert boss_steps[1].zone == "Level_Main_OldLumiere"
    assert boss_steps[1].in_combat is True
    assert boss_steps[1].enemy_name == "Duollistes"
    # Step 3: victory and exploration at Manor Gardens
    assert boss_steps[2].zone == "Level_Main_OldLumiere"
    assert boss_steps[2].in_combat is False
    assert boss_steps[2].checkpoint == "Manor Gardens"

    tower_steps = SCENARIOS["tower_climb"]
    assert len(tower_steps) == 3
    # Transition through 3 consecutive trials of the Endless Tower
    assert tower_steps[0].tower_trial in ((1, 1), [1, 1], "Stage 1, Trial 1")
    assert tower_steps[1].tower_trial in ((1, 2), [1, 2], "Stage 1, Trial 2")
    assert tower_steps[2].tower_trial in ((1, 3), [1, 3], "Stage 1, Trial 3")


@pytest.mark.unit
def test_simulate_telemetry_cli_scenario_boss_fight(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verifies CLI execution of the 'boss_fight' storyboard scenario."""
    target_file = tmp_path / "expedition33_status.json"
    cli_args = [
        "simulate_telemetry.py",
        "--scenario",
        "boss_fight",
        "--speed",
        "100.0",
        "--interval",
        "5.0",
        "--path",
        str(target_file),
    ]

    with patch("sys.argv", cli_args), patch("time.sleep", return_value=None):
        main()

    assert target_file.is_file()
    data = json.loads(target_file.read_text(encoding="utf-8"))
    assert data["zone"] == "Level_Main_OldLumiere"
    assert data["in_combat"] is False
    assert data["checkpoint"] == "Manor Gardens"

    out = capsys.readouterr().out
    assert "Starting scenario 'boss_fight'" in out
    assert "Exploration in Level_Main_OldLumiere" in out
    assert "Boss encounter with Duollistes" in out
    assert "Manor Gardens" in out
    assert "Scenario 'boss_fight' completed." in out


@pytest.mark.unit
def test_simulate_telemetry_cli_scenario_tower_climb(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verifies CLI execution of the 'tower_climb' storyboard scenario."""
    target_file = tmp_path / "expedition33_status.json"
    cli_args = [
        "simulate_telemetry.py",
        "--scenario",
        "tower_climb",
        "--speed",
        "100.0",
        "--interval",
        "5.0",
        "--path",
        str(target_file),
    ]

    with patch("sys.argv", cli_args), patch("time.sleep", return_value=None):
        main()

    assert target_file.is_file()
    data = json.loads(target_file.read_text(encoding="utf-8"))
    assert data["zone"] == "Level_EndlessTower"
    assert data["in_combat"] is True
    assert data["tower_trial"] == [1, 3]

    out = capsys.readouterr().out
    assert "Starting scenario 'tower_climb'" in out
    assert "Stage 1, Trial 1" in out
    assert "Stage 1, Trial 2" in out
    assert "Stage 1, Trial 3" in out
    assert "Scenario 'tower_climb' completed." in out


@pytest.mark.unit
def test_simulate_telemetry_cli_scenario_loop_interrupt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verifies KeyboardInterrupt terminates scenario playback cleanly."""
    target_file = tmp_path / "expedition33_status.json"
    cli_args = [
        "simulate_telemetry.py",
        "--scenario",
        "boss_fight",
        "--loop",
        "--path",
        str(target_file),
    ]

    with (
        patch("sys.argv", cli_args),
        patch("time.sleep", side_effect=KeyboardInterrupt),
    ):
        main()

    out = capsys.readouterr().out
    assert "Scenario playback stopped." in out


@pytest.mark.unit
def test_simulate_telemetry_play_scenario_invalid(tmp_path: Path) -> None:
    """Verifies play_scenario raises ValueError on unrecognized scenario name."""
    with pytest.raises(ValueError, match="Unknown scenario 'non_existent'"):
        play_scenario("non_existent", tmp_path / "telemetry.json")


@pytest.mark.unit
def test_simulate_telemetry_cli_list_scenarios(capsys: pytest.CaptureFixture[str]) -> None:
    """Verifies CLI execution with --list-scenarios prints all scenario details."""
    cli_args = ["simulate_telemetry.py", "--list-scenarios"]
    with patch("sys.argv", cli_args):
        main()

    out = capsys.readouterr().out
    assert "Available Predefined Storyboard Scenarios:" in out
    assert "boss_fight" in out
    assert "tower_climb" in out
    assert "rare_boss" in out
    assert "multi_enemy" in out


@pytest.mark.unit
def test_game_session_simulator_storyboard_playback() -> None:
    """Verifies GameSessionSimulator fluent storyboard injection and step indexing."""
    from tests.harness.game_session import GameSessionSimulator

    with GameSessionSimulator() as session:
        session.start_game()
        # Inject whole scenario
        session.play_storyboard_scenario("rare_boss")
        state = session.get_game_state()
        assert state.raw_zone == "Level_Main_OldLumiere"
        assert state.in_combat is False
        assert state.raw_checkpoint == "Sanctuary"

        # Inject single step (step 1 is boss encounter)
        session.play_storyboard_scenario("rare_boss", step_index=1)
        state_boss = session.get_game_state()
        assert state_boss.in_combat is True
        assert "Simon" in state_boss.enemy_name

        # Invalid scenario or index raises
        with pytest.raises(ValueError, match="Unknown scenario"):
            session.play_storyboard_scenario("non_existent")

        with pytest.raises(IndexError, match="out of range"):
            session.play_storyboard_scenario("rare_boss", step_index=99)
