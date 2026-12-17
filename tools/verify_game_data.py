#!/usr/bin/env python3
"""Static SSOT game_data integrity validator for Clair Obscur: Expedition 33 RPC.

Validates that:
a) All 20 supported languages in ALL_SUPPORTED_LANGUAGES are present in localized_presentation
   with all required presentation keys (in_menu, title_screen, exploring, in_combat,
   fighting, hidden_location, traveling, floor, stage_trial).
b) All language dictionaries in zone_name_overrides_by_lang and checkpoint_names_by_lang
   are present, non-empty, and contain non-empty key/value mappings.
c) All 33 stage trials in endless_tower_trials adhere strictly to the schema:
   [[stage, trial], boss_name, [[variants]]].
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, cast

from expedition33_rpc.detection.game_data import ALL_SUPPORTED_LANGUAGES

REQUIRED_PRESENTATION_KEYS: frozenset[str] = frozenset(
    {
        "in_menu",
        "title_screen",
        "exploring",
        "in_combat",
        "fighting",
        "hidden_location",
        "traveling",
        "floor",
        "stage_trial",
        "starting",
        "loading",
        "initial_screen",
        "main_menu",
        "loading_save",
        "in_settings",
        "new_game",
    }
)

EXPECTED_STAGE_TRIALS_COUNT: int = 33


def resolve_game_data_path() -> Path:
    """Finds the absolute path to game_data.json in assets."""
    script_dir = Path(__file__).resolve().parent
    repo_root = script_dir.parent
    candidate = repo_root / "src" / "expedition33_rpc" / "assets" / "game_data.json"
    if candidate.is_file():
        return candidate

    # Fallback to resources module resolution if available
    try:
        from expedition33_rpc.core.resources import get_resource_path

        resolved = Path(get_resource_path("game_data.json"))
        if resolved.is_file():
            return resolved
    except Exception:
        pass

    raise FileNotFoundError(f"Cannot locate game_data.json at candidate: {candidate}")


def validate_localized_presentation(data: dict[str, Any], errors: list[str]) -> None:
    """Validates that all supported languages have complete presentation strings."""
    presentation_raw = data.get("localized_presentation")
    if not isinstance(presentation_raw, dict):
        errors.append("Missing or invalid 'localized_presentation' dictionary")
        return
    presentation = cast("dict[str, Any]", presentation_raw)

    for lang in ALL_SUPPORTED_LANGUAGES:
        if lang not in presentation:
            errors.append(f"Language '{lang}' is missing from 'localized_presentation'")
            continue

        lang_dict_raw = presentation[lang]
        if not isinstance(lang_dict_raw, dict):
            errors.append(f"Presentation mapping for language '{lang}' is not a dict")
            continue
        lang_dict = cast("dict[str, Any]", lang_dict_raw)

        missing_keys = REQUIRED_PRESENTATION_KEYS - set(lang_dict.keys())
        if missing_keys:
            errors.append(
                f"Language '{lang}' in 'localized_presentation' is missing required keys: {sorted(missing_keys)}"
            )

        for key in REQUIRED_PRESENTATION_KEYS:
            if key in lang_dict:
                val = lang_dict[key]
                if not isinstance(val, str) or not val.strip():
                    errors.append(
                        f"Language '{lang}' has empty or non-string presentation value for key '{key}'"
                    )


def validate_overrides_by_lang(data: dict[str, Any], field_name: str, errors: list[str]) -> None:
    """Validates that language override dictionaries are present and contain valid mappings."""
    mapping_raw = data.get(field_name)
    if not isinstance(mapping_raw, dict):
        errors.append(f"Missing or invalid '{field_name}' dictionary")
        return
    mapping = cast("dict[str, Any]", mapping_raw)

    if not mapping:
        errors.append(f"'{field_name}' dictionary is empty")
        return

    for lang, submap_raw in mapping.items():
        if not isinstance(submap_raw, dict):
            errors.append(f"'{field_name}' entry for language '{lang}' is not a dict")
            continue
        submap = cast("dict[object, object]", submap_raw)

        if not submap:
            errors.append(f"'{field_name}' entry for language '{lang}' is empty")
            continue

        for k, v in submap.items():
            if not isinstance(k, str) or not k.strip():
                errors.append(f"'{field_name}' has empty key in language '{lang}'")
            if not isinstance(v, str) or not v.strip():
                errors.append(f"'{field_name}' has empty value for key '{k}' in language '{lang}'")


def validate_endless_tower_trials(data: dict[str, Any], errors: list[str]) -> None:
    """Validates that Endless Tower stage trials conform to [[stage, trial], boss, [[variants]]]."""
    trials_raw = data.get("endless_tower_trials")
    if not isinstance(trials_raw, list):
        errors.append("Missing or invalid 'endless_tower_trials' list")
        return
    trials = cast("list[Any]", trials_raw)

    stage_trials: list[list[Any]] = []
    super_boss_trials: list[list[Any]] = []

    for idx, item_raw in enumerate(trials):
        if not isinstance(item_raw, list) or len(cast("list[Any]", item_raw)) != 3:
            errors.append(f"Trial at index {idx} does not have length 3: {item_raw!r}")
            continue
        item = cast("list[Any]", item_raw)

        target_raw, boss_name, variants_raw = item[0], item[1], item[2]

        if isinstance(target_raw, list):
            target = cast("list[Any]", target_raw)
            stage_trials.append(item)
            if len(target) != 2 or not all(isinstance(coord, int) for coord in target):
                errors.append(
                    f"Trial at index {idx} has invalid [stage, trial] coordinates: {target!r}"
                )
        elif isinstance(target_raw, str):
            super_boss_trials.append(item)
        else:
            errors.append(
                f"Trial at index {idx} has invalid target type: {type(target_raw)!r} ({target_raw!r})"
            )

        if boss_name is not None and not isinstance(boss_name, str):
            errors.append(f"Trial at index {idx} has invalid boss_name type: {type(boss_name)!r}")

        if not isinstance(variants_raw, list) or not variants_raw:
            errors.append(
                f"Trial at index {idx} must have non-empty variants list: {variants_raw!r}"
            )
        else:
            variants = cast("list[Any]", variants_raw)
            for v_idx, var_group_raw in enumerate(variants):
                if not isinstance(var_group_raw, list) or not var_group_raw:
                    errors.append(
                        f"Trial at index {idx} variants[{v_idx}] must be a non-empty list of strings"
                    )
                else:
                    var_group = cast("list[Any]", var_group_raw)
                    for s in var_group:
                        if not isinstance(s, str) or not s.strip():
                            errors.append(
                                f"Trial at index {idx} variants[{v_idx}] contains empty string: {s!r}"
                            )

    if len(stage_trials) != EXPECTED_STAGE_TRIALS_COUNT:
        errors.append(
            f"Expected exactly {EXPECTED_STAGE_TRIALS_COUNT} stage trials, found {len(stage_trials)}"
        )


def validate_target_process_names(data: dict[str, Any], errors: list[str]) -> None:
    """Validates target_process_names is a non-empty list of lowercase .exe strings."""
    procs_raw = data.get("target_process_names")
    if not isinstance(procs_raw, list) or not procs_raw:
        errors.append("Missing or empty 'target_process_names' list")
        return
    for idx, p in enumerate(cast("list[Any]", procs_raw)):
        if not isinstance(p, str) or not p.strip() or p != p.lower() or not p.endswith(".exe"):
            errors.append(
                f"target_process_names[{idx}] must be a non-empty lowercase .exe string, got {p!r}"
            )


def validate_main_menu_tokens(data: dict[str, Any], errors: list[str]) -> None:
    """Validates main_menu_tokens is a non-empty list of lowercase strings."""
    tokens_raw = data.get("main_menu_tokens")
    if not isinstance(tokens_raw, list) or not tokens_raw:
        errors.append("Missing or empty 'main_menu_tokens' list")
        return
    for idx, t in enumerate(cast("list[Any]", tokens_raw)):
        if not isinstance(t, str) or not t.strip() or t != t.lower():
            errors.append(
                f"main_menu_tokens[{idx}] must be a non-empty lowercase string, got {t!r}"
            )


def validate_contextual_checkpoints(data: dict[str, Any], errors: list[str]) -> None:
    """Validates contextual_checkpoints is a non-empty list with required keys and matchers."""
    entries_raw = data.get("contextual_checkpoints")
    if not isinstance(entries_raw, list) or not entries_raw:
        errors.append("Missing or empty 'contextual_checkpoints' list")
        return
    for idx, entry_raw in enumerate(cast("list[Any]", entries_raw)):
        if not isinstance(entry_raw, dict):
            errors.append(f"contextual_checkpoints[{idx}] must be a dict")
            continue
        entry = cast("dict[str, Any]", entry_raw)
        for req_key in ("zone_keywords", "en", "it"):
            if req_key not in entry:
                errors.append(f"contextual_checkpoints[{idx}] missing required key '{req_key}'")
        has_matcher = any(
            isinstance(val := entry.get(k), list) and len(cast("list[Any]", val)) > 0
            for k in ("suffixes", "contains", "checkpoint_keywords", "checkpoint_exact")
        )
        if not has_matcher:
            errors.append(
                f"contextual_checkpoints[{idx}] must have non-empty 'suffixes', 'contains', 'checkpoint_keywords', or 'checkpoint_exact'"
            )


def verify_game_data(file_path: Path | None = None) -> tuple[bool, list[str]]:
    """Runs all integrity checks on game_data.json and returns (is_valid, errors)."""
    target_path = file_path if file_path is not None else resolve_game_data_path()
    if not target_path.is_file():
        return False, [f"File not found: {target_path}"]

    try:
        content = target_path.read_text(encoding="utf-8")
        raw_data: object = json.loads(content)
    except Exception as e:
        return False, [f"Failed to read or parse JSON from {target_path}: {e}"]

    if not isinstance(raw_data, dict):
        return False, ["Root JSON object must be a dictionary"]
    data = cast("dict[str, Any]", raw_data)

    errors: list[str] = []

    # a) Localized presentation check
    validate_localized_presentation(data, errors)

    # b) Overrides and tower stages dictionary checks
    validate_overrides_by_lang(data, "zone_name_overrides_by_lang", errors)
    validate_overrides_by_lang(data, "checkpoint_names_by_lang", errors)
    validate_overrides_by_lang(data, "tower_stages_by_lang", errors)

    # c) Endless tower trials check
    validate_endless_tower_trials(data, errors)

    # d) Process names, menu tokens, and contextual checkpoints
    validate_target_process_names(data, errors)
    validate_main_menu_tokens(data, errors)
    validate_contextual_checkpoints(data, errors)

    # e) Canonical UTF-8 / LF / 2-space indentation formatting check
    if "\r\n" in content:
        errors.append("game_data.json must use LF line endings, not CRLF")
    if not content.endswith("\n") or content.endswith("\n\n"):
        errors.append("game_data.json must end with exactly one trailing newline")
    for lineno, line in enumerate(content.splitlines(), start=1):
        if line.startswith("\t"):
            errors.append(f"game_data.json line {lineno} uses tab indentation instead of spaces")
            break
        if line.endswith((" ", "\t")):
            errors.append(f"game_data.json line {lineno} has trailing whitespace")
            break

    return len(errors) == 0, errors


def main() -> int:
    """CLI entrypoint returning 0 on success or 1 with error report."""
    target_path: Path | None = None
    if len(sys.argv) > 1:
        target_path = Path(sys.argv[1])

    try:
        path = target_path if target_path is not None else resolve_game_data_path()
    except Exception as exc:
        print(f"[ERROR] Failed to resolve game_data.json: {exc}", file=sys.stderr)
        return 1

    print(f"[INFO] Verifying game_data integrity for: {path}")
    is_valid, errors = verify_game_data(path)

    if is_valid:
        print(
            f"[SUCCESS] All game data integrity checks passed for {len(ALL_SUPPORTED_LANGUAGES)} languages."
        )
        return 0

    print(f"[FAIL] Found {len(errors)} game data integrity errors:", file=sys.stderr)
    for err in errors:
        print(f"  - {err}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
