"""Tests for domain string normalization and tower trial resolution."""

from __future__ import annotations

import pytest

from expedition33_rpc.detection.game_data import get_endless_tower_trials
from expedition33_rpc.detection.normalization import (
    format_checkpoint_tag,
    format_enemy_name,
    format_zone_name,
    is_continent_zone,
    is_main_menu,
    normalize_language_code,
    resolve_menu_substate,
    resolve_tower_trial,
)


@pytest.mark.unit
def test_resolve_tower_trial_empty_and_unresolved() -> None:
    assert resolve_tower_trial("") == (None, "")
    assert resolve_tower_trial([]) == (None, "")
    assert resolve_tower_trial(enemies=[]) == (None, "")

    trial, enemy = resolve_tower_trial("Unknown Foe (+3)")
    assert trial is None
    assert enemy == "Unknown Foe (+3)"

    trial_list, enemy_list = resolve_tower_trial(enemies=["Unknown Foe (+3)"])
    assert trial_list is None
    assert enemy_list == "Unknown Foe (+3)"


@pytest.mark.unit
def test_resolve_tower_trial_substring_collision() -> None:
    # A fake or non-existent enemy with a name that embeds a trial boss substring (e.g. "Cleopatra")
    # should NOT match a trial whose variant is "Clea" if exact token equality is required,
    # or ensure "SimonSays" doesn't falsely collide.
    trial, _ = resolve_tower_trial(enemies=["Cleopatra", "SimonSays"])
    assert trial is None


@pytest.mark.unit
def test_resolve_tower_trial_all_trials() -> None:
    for stage, boss, groups in get_endless_tower_trials():
        names = [min(group, key=len) for group in groups]
        # Structured list in any permutation
        for shift in range(len(names)):
            permuted = names[shift:] + names[:shift]
            t_stage, t_enemy = resolve_tower_trial(enemies=permuted)
            assert t_stage == stage
            assert len(t_enemy) > 0
            if boss:
                assert t_enemy == boss

        # Exact joined string fallback
        summary = ", ".join(names)
        t_stage_s, t_enemy_s = resolve_tower_trial(summary)
        assert t_stage_s == stage
        assert len(t_enemy_s) > 0


@pytest.mark.unit
def test_normalization_basic_helpers() -> None:
    assert normalize_language_code("en_US") == "en-US"
    assert normalize_language_code(None) == "en-US"
    assert format_enemy_name("Duollistes T1") == "Duollistes (Tier 1)"
    assert format_zone_name("") == "Exploring"
    assert format_checkpoint_tag("UnknownCheckpoint") == "Unknown Checkpoint"


@pytest.mark.unit
def test_menu_zone_and_substate_string_signatures() -> None:
    """Verifies that is_main_menu, is_continent_zone, and resolve_menu_substate handle pure string inputs."""
    # is_main_menu with pure string kwargs / positional
    assert is_main_menu("Level_MainMenu") is True
    assert is_main_menu("WBP_MM_MainMenu") is True
    assert is_main_menu("WBP_MM_TitleScreen") is True
    assert is_main_menu(zone_display="Main Menu") is True
    assert is_main_menu(zone_display="Nel menu principale") is True
    assert is_main_menu("Level_Forest", zone_display="Forest") is False
    assert is_main_menu("", "") is False
    assert is_main_menu(None, None) is False

    # is_continent_zone with pure string kwargs / positional
    assert is_continent_zone(zone_name="The Continent") is True
    assert is_continent_zone(zone_name="Il Continente") is True
    assert is_continent_zone(raw_zone="WorldMap_Main") is True
    assert is_continent_zone(zone_name="Old Lumiere") is False
    assert is_continent_zone(None, None) is False

    # resolve_menu_substate with pure string kwargs / positional
    assert resolve_menu_substate("WBP_MM_Bootstrap") == "initial_screen"
    assert resolve_menu_substate("WBP_MM_Settings") == "in_settings"
    assert resolve_menu_substate("WBP_MM_NewGame") == "new_game"
    assert resolve_menu_substate("WBP_MM_SaveScreen") == "loading_save"
    assert resolve_menu_substate("WBP_MM_MainMenu") == "main_menu"
    assert resolve_menu_substate("", "") == "starting"
