from __future__ import annotations

import functools
import json
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, cast

from expedition33_rpc.core.resources import get_resource_path

logger = logging.getLogger(__name__)

type TowerTrial = tuple[int, int] | str
type TrialDefinition = tuple[TowerTrial, str | None, list[list[str]]]


def _load_game_data() -> dict[str, Any]:
    path = get_resource_path("game_data.json")
    if not os.path.isfile(path):
        candidate = os.path.normpath(
            os.path.join(os.path.dirname(__file__), "..", "assets", "game_data.json")
        )
        if os.path.isfile(candidate):
            path = candidate
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:
        logger.error("Failed to load game_data.json from %s: %s", path, exc)
        return {}


def get_game_data() -> dict[str, Any]:
    """Loads and returns the raw game data catalog on demand without retaining a duplicate cache."""
    return _load_game_data()


DEFAULT_MAIN_MENU_TOKENS: list[str] = [
    "bootstrap",
    "gamebootstrap",
    "level_mainmenu",
    "map_game_bootstrap",
    "map_gamebootstrap",
    "wbp_gm_mainmenucontainer",
    "wbp_gm_mainmenucontainer_c",
    "wbp_loadingscreen",
    "wbp_loadingscreen_c",
    "wbp_loadingscreen_expedition33",
    "wbp_loadingscreen_expedition33_c",
    "wbp_mm_backupsaveentry",
    "wbp_mm_backupsaveentry_c",
    "wbp_mm_backupsavesbox",
    "wbp_mm_backupsavesbox_c",
    "wbp_mm_loadscreen",
    "wbp_mm_loadscreen_c",
    "wbp_mm_mainmenu",
    "wbp_mm_mainmenu_c",
    "wbp_mm_newgame",
    "wbp_mm_newgame_c",
    "wbp_mm_saveslot",
    "wbp_mm_saveslot_c",
    "wbp_mm_settings",
    "wbp_mm_settings_c",
    "wbp_mm_titlescreen",
    "wbp_mm_titlescreen_c",
    "wbp_newgame",
    "wbp_newgame_c",
    "wbp_settings",
    "wbp_settings_c",
    "wbp_settings_options",
    "wbp_settings_options_c",
    "wbp_splashscreen_epilepsy",
    "wbp_splashscreen_epilepsy_c",
    "wbp_splashscreen_savewarning",
    "wbp_splashscreen_savewarning_c",
    "wbp_splashscreens_logos",
    "wbp_splashscreens_logos_c",
]

DEFAULT_TARGET_PROCESS_NAMES: tuple[str, ...] = (
    "sandfall-win64-shipping.exe",
    "sandfall-wingdk-shipping.exe",
)


def _parse_target_process_names(data: dict[str, Any]) -> tuple[str, ...]:
    custom = data.get("target_process_names")
    if isinstance(custom, list) and custom:
        custom_list = cast("list[object]", custom)
        names = tuple(str(p).strip().lower() for p in custom_list if str(p).strip())
        if names:
            return names
    return DEFAULT_TARGET_PROCESS_NAMES


def _parse_main_menu_tokens(data: dict[str, Any]) -> frozenset[str]:
    custom = data.get("main_menu_tokens")
    if isinstance(custom, list) and custom:
        custom_list = cast("list[object]", custom)
        tokens = frozenset(str(tok).strip().lower() for tok in custom_list if str(tok).strip())
        if tokens:
            return tokens
    return frozenset(DEFAULT_MAIN_MENU_TOKENS)


def get_target_process_names() -> tuple[str, ...]:
    """Returns the tuple of target game process names from game_data.json or defaults."""
    return _get_core_data().target_process_names


def get_main_menu_tokens() -> frozenset[str]:
    """Returns the set of main menu tokens from game_data.json or defaults."""
    return _get_core_data().main_menu_tokens


def get_main_menu_displays() -> frozenset[str]:
    """Returns lowercase main menu display names across all supported languages."""
    return _get_core_data().main_menu_displays


ALL_SUPPORTED_LANGUAGES: tuple[str, ...] = (
    "ar",
    "cs",
    "de",
    "en-US",
    "es-419",
    "es",
    "fr-FR",
    "id",
    "it",
    "ja",
    "ko",
    "pl",
    "pt-BR",
    "ru",
    "th",
    "tr",
    "uk",
    "vi",
    "zh-Hans",
    "zh-Hant",
)


def _build_endless_tower_trials(raw_trials: list[Any]) -> list[TrialDefinition]:
    return [
        (
            (int(item[0][0]), int(item[0][1])) if isinstance(item[0], list) else str(item[0]),
            item[1],
            item[2],
        )
        for item in raw_trials
    ]


def _freeze_str_map(raw: object) -> Mapping[str, str]:
    if not isinstance(raw, dict):
        return MappingProxyType({})
    raw_dict = cast("dict[object, object]", raw)
    return MappingProxyType({str(k): str(v) for k, v in raw_dict.items()})


def _parse_main_menu_displays(data: dict[str, Any]) -> frozenset[str]:
    zones_raw = data.get("zone_name_overrides_by_lang", {})
    if not isinstance(zones_raw, dict):
        return frozenset()
    zones_dict = cast("dict[object, object]", zones_raw)
    displays: set[str] = set()
    for table in zones_dict.values():
        if isinstance(table, dict):
            table_dict = cast("dict[object, object]", table)
            mainmenu = table_dict.get("mainmenu")
            if isinstance(mainmenu, str) and mainmenu.strip():
                displays.add(mainmenu.lower().strip())
    return frozenset(displays)


@dataclass(frozen=True, slots=True)
class _CoreGameData:
    target_process_names: tuple[str, ...]
    main_menu_tokens: frozenset[str]
    main_menu_displays: frozenset[str]
    contextual_checkpoints: tuple[Mapping[str, Any], ...]
    endless_tower_trials: tuple[TrialDefinition, ...]
    endless_tower_boss_index: Mapping[TowerTrial, str]


@dataclass(frozen=True, slots=True)
class _LanguageCatalog:
    zone_name_overrides: Mapping[str, str]
    checkpoint_names: Mapping[str, str]
    tower_stages: Mapping[str, str]
    localized_presentation: Mapping[str, str]


@functools.cache
def _get_core_data() -> _CoreGameData:
    data = _load_game_data()
    trials = tuple(_build_endless_tower_trials(data.get("endless_tower_trials", [])))
    boss_index = MappingProxyType({stage: boss for stage, boss, _ in trials if boss})
    return _CoreGameData(
        target_process_names=_parse_target_process_names(data),
        main_menu_tokens=_parse_main_menu_tokens(data),
        main_menu_displays=_parse_main_menu_displays(data),
        contextual_checkpoints=tuple(
            MappingProxyType(dict(item)) for item in data.get("contextual_checkpoints", [])
        ),
        endless_tower_trials=trials,
        endless_tower_boss_index=boss_index,
    )


@functools.lru_cache(maxsize=4)
def _get_language_catalog(lang: str) -> _LanguageCatalog:
    data = _load_game_data()
    zones_raw = data.get("zone_name_overrides_by_lang", {})
    cp_raw = data.get("checkpoint_names_by_lang", {})
    stages_raw = data.get("tower_stages_by_lang", {})
    pres_raw = data.get("localized_presentation", {})
    return _LanguageCatalog(
        zone_name_overrides=_freeze_str_map(
            cast("dict[object, object]", zones_raw).get(lang)
            if isinstance(zones_raw, dict)
            else None
        ),
        checkpoint_names=_freeze_str_map(
            cast("dict[object, object]", cp_raw).get(lang) if isinstance(cp_raw, dict) else None
        ),
        tower_stages=_freeze_str_map(
            cast("dict[object, object]", stages_raw).get(lang)
            if isinstance(stages_raw, dict)
            else None
        ),
        localized_presentation=_freeze_str_map(
            cast("dict[object, object]", pres_raw).get(lang) if isinstance(pres_raw, dict) else None
        ),
    )


def clear_game_data_cache() -> None:
    """Clears both the cached core game data and per-language catalogs."""
    _get_core_data.cache_clear()
    _get_language_catalog.cache_clear()


def get_zone_name_overrides(lang: str) -> Mapping[str, str]:
    """Returns zone name overrides mapping for a single language code, cached and immutable."""
    return _get_language_catalog(lang).zone_name_overrides


def get_checkpoint_names(lang: str) -> Mapping[str, str]:
    """Returns checkpoint names mapping for a single language code, cached and immutable."""
    return _get_language_catalog(lang).checkpoint_names


def get_tower_stages(lang: str) -> Mapping[str, str]:
    """Returns tower stage names mapping for a single language code, cached and immutable."""
    return _get_language_catalog(lang).tower_stages


def get_localized_presentation_for_lang(lang: str) -> Mapping[str, str]:
    """Returns localized presentation strings mapping for a single language code, cached and immutable."""
    return _get_language_catalog(lang).localized_presentation


def get_contextual_checkpoints() -> tuple[Mapping[str, Any], ...]:
    """Returns contextual checkpoint matchers tuple, cached and immutable."""
    return _get_core_data().contextual_checkpoints


def get_endless_tower_trials() -> tuple[TrialDefinition, ...]:
    """Returns parsed endless tower trials definitions tuple, cached and immutable."""
    return _get_core_data().endless_tower_trials


def get_endless_tower_boss_index() -> Mapping[TowerTrial, str]:
    """Returns precomputed O(1) mapping from tower trial key to canonical boss name."""
    return _get_core_data().endless_tower_boss_index


__all__ = [
    "ALL_SUPPORTED_LANGUAGES",
    "DEFAULT_MAIN_MENU_TOKENS",
    "DEFAULT_TARGET_PROCESS_NAMES",
    "TowerTrial",
    "TrialDefinition",
    "clear_game_data_cache",
    "get_checkpoint_names",
    "get_contextual_checkpoints",
    "get_endless_tower_boss_index",
    "get_endless_tower_trials",
    "get_game_data",
    "get_localized_presentation_for_lang",
    "get_main_menu_displays",
    "get_main_menu_tokens",
    "get_target_process_names",
    "get_tower_stages",
    "get_zone_name_overrides",
]
