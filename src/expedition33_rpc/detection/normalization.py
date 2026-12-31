"""Domain-level string normalization and game state value formatting.

Pure domain functions independent of Discord IPC and UI presentation layers.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, cast

import expedition33_rpc.detection.game_data as game_data

if TYPE_CHECKING:
    from expedition33_rpc.detection.game_data import TowerTrial

type MenuSubstate = Literal[
    "starting",
    "initial_screen",
    "title_screen",
    "main_menu",
    "loading_save",
    "in_settings",
    "new_game",
]


def _normalize_alphanumeric_key(text: str) -> str:
    """Strips all non-alphanumeric characters and converts to lowercase for O(1) key indexing."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


_LANGUAGE_CODE_MAP: dict[str, str] = {
    "en": "en-US",
    "en-us": "en-US",
    "en-gb": "en-US",
    "it": "it",
    "it-it": "it",
    "fr": "fr-FR",
    "fr-fr": "fr-FR",
    "fr-ca": "fr-FR",
    "de": "de",
    "de-de": "de",
    "de-at": "de",
    "de-ch": "de",
    "es-419": "es-419",
    "es-mx": "es-419",
    "es-ar": "es-419",
    "es-co": "es-419",
    "es-cl": "es-419",
    "es-latam": "es-419",
    "es": "es",
    "es-es": "es",
    "pt-br": "pt-BR",
    "pt": "pt-BR",
    "ja": "ja",
    "ja-jp": "ja",
    "ko": "ko",
    "ko-kr": "ko",
    "zh-hans": "zh-Hans",
    "zh-cn": "zh-Hans",
    "zh-sg": "zh-Hans",
    "zh": "zh-Hans",
    "zh-hant": "zh-Hant",
    "zh-tw": "zh-Hant",
    "zh-hk": "zh-Hant",
    "ru": "ru",
    "ru-ru": "ru",
    "pl": "pl",
    "pl-pl": "pl",
    "ar": "ar",
    "ar-sa": "ar",
    "ar-ae": "ar",
    "ar-eg": "ar",
    "cs": "cs",
    "cs-cz": "cs",
    "tr": "tr",
    "tr-tr": "tr",
    "uk": "uk",
    "uk-ua": "uk",
    "th": "th",
    "th-th": "th",
    "vi": "vi",
    "vi-vn": "vi",
    "id": "id",
    "id-id": "id",
}


def normalize_language_code(lang: str | None) -> str:
    """Normalizes raw language codes (e.g. 'it-IT', 'fr_FR', 'zh-CN') to canonical game language codes."""
    if not lang:
        return "en-US"
    c = lang.strip().lower().replace("_", "-")
    mapped = _LANGUAGE_CODE_MAP.get(c)
    if mapped is not None:
        return mapped
    prefix = c.split("-")[0]
    for canon in game_data.ALL_SUPPORTED_LANGUAGES:
        if canon.lower().startswith(prefix):
            return canon
    return "en-US"


@functools.lru_cache(maxsize=32)
def get_checkpoint_hash_map(lang: str) -> dict[str, str]:
    """Computes normalized checkpoint hash maps on demand with caching."""
    table = game_data.get_checkpoint_names(lang)
    if not table:
        return {}
    return {_normalize_alphanumeric_key(k): v for k, v in table.items()}


def strip_accents(text: str) -> str:
    """Removes diacritics/accents from text for consistent cross-matching (e.g. 'Sirene' -> 'Sirene')."""
    if not text:
        return ""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


@functools.lru_cache(maxsize=1)
def get_main_menu_displays() -> frozenset[str]:
    return game_data.get_main_menu_displays()


def is_main_menu(raw_zone: str | None = None, zone_display: str | None = None) -> bool:
    """Returns True if the zone identifier or display string indicates a main menu or title screen."""
    if not raw_zone and not zone_display:
        return False
    raw_lower = (raw_zone or "").lower().strip()
    display_lower = (zone_display or "").lower().strip()
    if raw_lower in game_data.get_main_menu_tokens():
        return True
    norm_display = strip_accents(display_lower)
    if "menu" in raw_lower or "menu" in norm_display:
        return True
    if "bootstrap" in raw_lower:
        return True
    return display_lower in get_main_menu_displays()


def resolve_menu_substate(
    raw_zone: str | None = None,
    zone_name: str | None = None,
    *,
    is_starting: bool = False,
) -> MenuSubstate:
    """Resolves fine-grained menu substate for Discord RPC and system tray presentation."""
    if is_starting:
        return "starting"

    rz = raw_zone or ""
    zn = zone_name or ""
    raw_lower = rz.lower().strip()

    if not raw_lower and not zn.strip():
        return "starting"

    if "bootstrap" in raw_lower or "splashscreen" in raw_lower or "loadingscreen" in raw_lower:
        return "initial_screen"

    if "setting" in raw_lower or "option" in raw_lower:
        return "in_settings"

    if "newgame" in raw_lower or "new_game" in raw_lower:
        return "new_game"

    if "save" in raw_lower or "loadscreen" in raw_lower or "backupsave" in raw_lower:
        return "loading_save"

    if "wbp_mm_mainmenu" in raw_lower:
        return "main_menu"

    if (
        "titlescreen" in raw_lower
        or "title_screen" in raw_lower
        or "level_mainmenu" in raw_lower
        or raw_lower == "mainmenu"
    ):
        return "title_screen"

    return "main_menu"


def is_continent_zone(
    raw_zone: str | None = None,
    zone_name: str | None = None,
) -> bool:
    """Detects if current location strings represent the world map / continent."""
    raw = (raw_zone or "").lower()
    zone = (zone_name or "").lower()
    return "continent" in zone or "continente" in zone or "worldmap" in raw


def format_enemy_name(enemy_name: str) -> str:
    """Formats and normalizes enemy names, converting 'Chromatic' to in-game official 'Alpha' and tier formatting."""
    if not enemy_name:
        return ""
    if "UObject:" in enemy_name or "0x" in enemy_name:
        return ""

    formatted = enemy_name
    # Format T1 / T2 / T3 suffix as (Tier 1) / (Tier 2) / (Tier 3)
    formatted = re.sub(r"\bT(\d+)\b", r"(Tier \1)", formatted)

    # In-game chromatic variants are officially called 'Alpha'
    formatted = re.sub(r"\bChromatic\b", "Alpha", formatted, flags=re.IGNORECASE)
    formatted = re.sub(r"\bCromatic[oaie]\b", "Alpha", formatted, flags=re.IGNORECASE)

    return formatted.strip()


@functools.cache
def _get_pre_normalized_tower_trials() -> list[tuple[TowerTrial, str | None, list[list[str]]]]:
    """Pre-normalizes trial variant tokens once at module runtime to avoid regex work in the hot-path."""
    pre_normalized: list[tuple[TowerTrial, str | None, list[list[str]]]] = []
    for stage_info, boss_name, enemy_groups in game_data.get_endless_tower_trials():
        norm_groups: list[list[str]] = []
        for group in enemy_groups:
            norm_group = [re.sub(r"[^a-z0-9]", "", variant.lower()) for variant in group]
            norm_groups.append([v for v in norm_group if v])
        pre_normalized.append((stage_info, boss_name, norm_groups))
    return pre_normalized


def _build_tower_token_sets(structured: list[str], normalized_single: str) -> list[set[str]]:
    candidate_token_sets: list[set[str]] = []

    if structured:
        structured_tokens = {
            re.sub(
                r"[^a-z0-9]",
                "",
                re.sub(r"\(Tier \d+\)", "", format_enemy_name(e), flags=re.IGNORECASE).lower(),
            )
            for e in structured
            if e
        }
        structured_tokens.discard("")
        if structured_tokens:
            candidate_token_sets.append(structured_tokens)

    if normalized_single:
        cleaned_single = re.sub(r"\(Tier \d+\)", "", normalized_single, flags=re.IGNORECASE)
        cleaned_single = re.sub(r"\bT\d+\b", "", cleaned_single, flags=re.IGNORECASE)
        tokens_from_single = {
            re.sub(r"[^a-z0-9]", "", part.lower())
            for part in cleaned_single.split(",")
            if part.strip()
        }
        tokens_from_single.add(re.sub(r"[^a-z0-9]", "", cleaned_single.lower()))
        tokens_from_single.discard("")
        if tokens_from_single:
            candidate_token_sets.append(tokens_from_single)

    return candidate_token_sets


def _match_tower_trial(
    candidate_token_sets: list[set[str]], normalized_single: str
) -> tuple[TowerTrial | None, str]:
    trials = _get_pre_normalized_tower_trials()
    for tokens in candidate_token_sets:
        for stage_info, boss_name, norm_groups in trials:
            if norm_groups and all(
                any(variant in tokens for variant in group) for group in norm_groups
            ):
                return stage_info, boss_name or normalized_single
    return None, normalized_single


def resolve_tower_trial(
    enemy_name: str | list[str] = "",
    *,
    enemies: list[str] | None = None,
) -> tuple[TowerTrial | None, str]:
    """Determines the (stage, trial) in Endless Tower and the clean boss/enemy name.

    Operates deterministically on structured enemy lists or exact names, with
    transparent fallback to single enemy string when structured data is absent.
    """
    structured: list[str] = []
    single_name = ""

    if isinstance(enemy_name, list):
        structured = [str(x) for x in enemy_name if x]
        single_name = ", ".join(structured)
    else:
        single_name = enemy_name
        if enemies:
            structured = [str(x) for x in enemies if x]
        if not single_name and structured:
            single_name = ", ".join(structured)

    if not single_name and not structured:
        return None, ""

    normalized_single = format_enemy_name(single_name) if single_name else ""
    candidate_token_sets = _build_tower_token_sets(structured, normalized_single)
    return _match_tower_trial(candidate_token_sets, normalized_single)


_ZONE_PREFIXES = (
    "Level_Side_",
    "Level_Small_",
    "Level_Main_",
    "Level_WorldMap_",
    "Level_",
    "SideLevel_",
    "SmallLevel_",
    "MainLevel_",
    "SubLevel_",
    "Map_",
)

_CONTINENT_ZONE_NAMES = frozenset(
    {
        "main",
        "worldmap",
        "world_map",
        "worldmap_main",
        "level_worldmap",
        "level_worldmap_main",
        "level_worldmap_main_v2",
    }
)


def _strip_zone_affixes(raw_name: str) -> tuple[str, str]:
    cleaned = raw_name
    for prefix in _ZONE_PREFIXES:
        if cleaned.startswith(prefix):
            cleaned = cleaned.removeprefix(prefix)
            break

    cleaned = re.sub(r"_V\d+$", "", cleaned)
    cleaned = re.sub(r"_C$", "", cleaned)
    cleaned = re.sub(r"_\d+$", "", cleaned)
    cleaned = re.sub(r"_Main$", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.replace("_", " ")

    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", cleaned)
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced)
    return cleaned, spaced.strip()


def _format_main_menu_name(canon_lang: str) -> str:
    lang_overrides = game_data.get_zone_name_overrides(canon_lang)
    if lang_overrides.get("mainmenu"):
        return lang_overrides["mainmenu"]
    fallback_overrides = game_data.get_zone_name_overrides("en-US")
    if fallback_overrides.get("mainmenu"):
        return fallback_overrides["mainmenu"]
    strings = game_data.get_localized_presentation_for_lang(
        canon_lang
    ) or game_data.get_localized_presentation_for_lang("en-US")
    return strings.get("in_menu", "Main Menu")


def format_zone_name(raw_name: str, lang: str = "en") -> str:
    """Converts internal Unreal Engine map names (e.g. Level_Sirene_Main_V2) to player-friendly titles."""
    canon_lang = normalize_language_code(lang)

    if not raw_name:
        strings = game_data.get_localized_presentation_for_lang(
            canon_lang
        ) or game_data.get_localized_presentation_for_lang("en-US")
        return strings.get("exploring", "Exploring")

    raw_lower = raw_name.lower().strip()
    if raw_lower == "starting":
        strings = game_data.get_localized_presentation_for_lang(
            canon_lang
        ) or game_data.get_localized_presentation_for_lang("en-US")
        return strings.get("starting", "Starting...")

    if is_main_menu(raw_name):
        return _format_main_menu_name(canon_lang)

    lang_overrides = game_data.get_zone_name_overrides(
        canon_lang
    ) or game_data.get_zone_name_overrides("en-US")
    if raw_lower in _CONTINENT_ZONE_NAMES or "worldmap" in raw_lower:
        return lang_overrides.get("worldmap", "The Continent")

    cleaned, spaced = _strip_zone_affixes(raw_name)
    normalized = spaced.lower()

    if normalized in ("main", "world map", "worldmap"):
        return lang_overrides.get("worldmap", "The Continent")

    cleaned_lower = cleaned.lower().strip()
    override = lang_overrides.get(normalized) or lang_overrides.get(cleaned_lower)
    if override:
        return override

    if canon_lang != "en-US":
        en_overrides = game_data.get_zone_name_overrides("en-US")
        en_override = en_overrides.get(normalized) or en_overrides.get(cleaned_lower)
        if en_override:
            return en_override

    return spaced


def _resolve_contextual_rule_label(rule: Mapping[str, Any], canon_lang: str) -> str:
    by_lang = rule.get("by_lang")
    if isinstance(by_lang, dict):
        by_lang_dict = cast("dict[str, object]", by_lang)
        if canon_lang in by_lang_dict:
            return str(by_lang_dict[canon_lang])
        if "en-US" in by_lang_dict:
            return str(by_lang_dict["en-US"])
    if canon_lang == "it" and "it" in rule:
        return str(rule["it"])
    return str(rule.get("en", ""))


def _rule_matches_context(
    rule: Mapping[str, Any], z_norm: str, clean_tag_lower: str, norm_suffix: str
) -> bool:
    if not any(k in z_norm for k in rule.get("zone_keywords", [])):
        return False
    if "zone_required" in rule and not any(k in z_norm for k in rule["zone_required"]):
        return False
    if "zone_exclude" in rule and any(k in z_norm for k in rule["zone_exclude"]):
        return False
    if "tag_contains" in rule and not any(k in clean_tag_lower for k in rule["tag_contains"]):
        return False
    return ("contains" in rule and any(k in norm_suffix for k in rule["contains"])) or (
        "suffixes" in rule and norm_suffix in rule["suffixes"]
    )


def _match_contextual_checkpoint(
    zone: str, clean_tag_lower: str, norm_suffix: str, canon_lang: str
) -> str | None:
    if not zone:
        return None
    z_norm = strip_accents(zone).lower()
    for rule in game_data.get_contextual_checkpoints():
        if _rule_matches_context(rule, z_norm, clean_tag_lower, norm_suffix):
            return _resolve_contextual_rule_label(rule, canon_lang)
    return None


def format_checkpoint_tag(
    tag: str,
    *,
    zone: str = "",
    lang: str = "en",
) -> str:
    """Returns the official in-game Expedition Flag name for a given SpawnPoint tag."""
    if not tag:
        return ""

    clean_tag = tag.removeprefix("Level.SpawnPoint.")
    suffix = clean_tag.split(".")[-1]
    if suffix in ("WorldMap", "Generic", "Dynamic", "Editor", "todelete", "None", "Default"):
        return ""

    canon_lang = normalize_language_code(lang)
    fallback_dict = game_data.get_checkpoint_names("en-US")
    name_dict = game_data.get_checkpoint_names(canon_lang) or fallback_dict
    fallback_hash_map = get_checkpoint_hash_map("en-US")
    hash_map = get_checkpoint_hash_map(canon_lang) or fallback_hash_map

    clean_tag_lower = clean_tag.lower()
    norm_suffix = _normalize_alphanumeric_key(suffix.lower())
    norm_clean = _normalize_alphanumeric_key(clean_tag_lower)

    # 1. Full dotted tag lookup (e.g. AncientSanctuary.RedForest, EsquieNest.Francois)
    if "." in clean_tag:
        res = (
            name_dict.get(clean_tag)
            or fallback_dict.get(clean_tag)
            or hash_map.get(norm_clean)
            or fallback_hash_map.get(norm_clean)
        )
        if res:
            return res

    # 2. Declarative contextual zone matching from game_data.json
    contextual = _match_contextual_checkpoint(zone, clean_tag_lower, norm_suffix, canon_lang)
    if contextual is not None:
        return contextual

    # 3. Direct dictionary lookup by suffix / clean_tag in O(1)
    res = (
        name_dict.get(suffix)
        or fallback_dict.get(suffix)
        or hash_map.get(norm_suffix)
        or fallback_hash_map.get(norm_suffix)
        or hash_map.get(norm_clean)
        or fallback_hash_map.get(norm_clean)
    )
    if res:
        return res

    # 4. Spacing fallback
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", suffix)
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced).strip()
    if spaced.lower() in ("entry", "entrance"):
        return name_dict.get("entrance") or fallback_dict.get("entrance", "Entrance")
    return spaced


__all__ = [
    "MenuSubstate",
    "format_checkpoint_tag",
    "format_enemy_name",
    "format_zone_name",
    "get_checkpoint_hash_map",
    "get_main_menu_displays",
    "is_continent_zone",
    "is_main_menu",
    "normalize_language_code",
    "resolve_menu_substate",
    "resolve_tower_trial",
    "strip_accents",
]
