"""Bridge mod contract inspector and schema verifier.

Extracts the embedded Lua mod (main.lua) from bridge.zip and parses its tokens
to ensure perfect bidirectional schema alignment with BridgeStateProvider.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any, cast, override

from expedition33_rpc.core.resources import get_resource_path
from expedition33_rpc.detection.bridge_provider import BridgeStateProvider


class BridgeContractInspector:
    """Inspects and validates the contracts between the UE4SS bridge mod and BridgeStateProvider."""

    DEFAULT_SCRIPT_PATH: str = "ue4ss/Mods/Expedition33RPC/scripts/main.lua"

    def __init__(self, bridge_zip_path: str | Path | None = None) -> None:
        if bridge_zip_path is None:
            self.bridge_zip_path = Path(get_resource_path("bridge.zip"))
        else:
            self.bridge_zip_path = Path(bridge_zip_path)

    def read_mod_script(self, script_path: str = DEFAULT_SCRIPT_PATH) -> str:
        """Extracts and decodes the Lua script directly from the bridge.zip asset."""
        if not self.bridge_zip_path.is_file():
            raise FileNotFoundError(f"bridge.zip not found at {self.bridge_zip_path}")
        with zipfile.ZipFile(self.bridge_zip_path, "r") as z:
            return z.read(script_path).decode("utf-8")

    def extract_write_status_format_template(self, lua_content: str | None = None) -> str:
        """Extracts the JSON format string template used inside write_status in main.lua."""
        content = lua_content if lua_content is not None else self.read_mod_script()
        match = re.search(r"local payload = string\.format\(\s*\'([^\']+)\'", content)
        if not match:
            raise ValueError(
                "Failed to locate 'local payload = string.format(' pattern in main.lua"
            )
        return match.group(1).strip()

    def extract_write_status_json_keys(self, lua_content: str | None = None) -> list[str]:
        """Extracts all JSON field keys emitted by write_status in main.lua."""
        template = self.extract_write_status_format_template(lua_content)
        return re.findall(r'"([a-zA-Z0-9_]+)"\s*:', template)

    def extract_write_status_parameters(self, lua_content: str | None = None) -> list[str]:
        """Extracts the formal argument list of write_status function definition in main.lua."""
        content = lua_content if lua_content is not None else self.read_mod_script()
        match = re.search(r"local function write_status\(([^)]*)\)", content)
        if not match:
            raise ValueError("Failed to find 'local function write_status(...)' in main.lua")
        raw_params = match.group(1)
        return [p.strip() for p in raw_params.split(",") if p.strip()]

    def verify_contract_with_provider(
        self,
        sample_payload: dict[str, Any] | None = None,
        now: float = 1_700_000_000.0,
    ) -> tuple[bool, list[str]]:
        """Verifies that all keys emitted by the Lua mod write_status format string are compatible

        with BridgeStateProvider, and tests round-trip parsing.
        Returns (is_valid, list_of_errors).
        """
        errors: list[str] = []
        lua_keys = set(self.extract_write_status_json_keys())

        # Essential keys expected from the Lua bridge telemetry payload
        expected_keys = {
            "in_combat",
            "enemy_name",
            "enemies",
            "zone",
            "raw_zone",
            "raw_level",
            "world_path",
            "checkpoint",
            "floor",
            "tower_floor",
            "tower_trial",
            "timestamp",
        }

        missing = expected_keys - lua_keys
        if missing:
            errors.append(
                f"Lua mod write_status is missing expected telemetry keys: {sorted(missing)}"
            )

        payload = sample_payload or {
            "in_combat": True,
            "enemy_name": "Duollistes",
            "enemies": ["Duollistes", "Alpha Gold Chevaliere"],
            "zone": "Level_Main_OldLumiere",
            "raw_zone": "Level_Main_OldLumiere",
            "raw_level": "Level_Main_OldLumiere_P",
            "world_path": "/Game/Maps/OldLumiere",
            "checkpoint": "Entrance",
            "floor": 4,
            "tower_floor": 4,
            "tower_trial": [2, 1],
            "timestamp": now,
        }

        # Verify that sample payload provides all emitted keys
        for k in lua_keys:
            if k not in payload:
                errors.append(f"Sample payload missing key '{k}' emitted by Lua write_status")

        # Test ingestion with BridgeStateProvider test double / provider
        class InlineBridgeProvider(BridgeStateProvider):
            @override
            def read_bridge_status(self) -> dict[str, Any] | None:
                return payload

        provider = InlineBridgeProvider(epoch_provider=lambda: now)
        data = provider.read_game_data(min_valid_timestamp=now - 5.0)
        if data is None:
            errors.append("BridgeStateProvider failed to process sample payload (returned None)")
        else:
            if data.get("in_combat") != payload.get("in_combat"):
                errors.append("Mismatch in 'in_combat' parsed value")
            if data.get("raw_zone") != (payload.get("raw_zone") or payload.get("zone")):
                errors.append("Mismatch in 'raw_zone' parsed value")
            if data.get("enemy_name") != payload.get("enemy_name"):
                errors.append("Mismatch in 'enemy_name' parsed value")
            if data.get("checkpoint") != payload.get("checkpoint"):
                errors.append("Mismatch in 'checkpoint' parsed value")

        return len(errors) == 0, errors

    def verify_lua_structure(self, lua_content: str | None = None) -> tuple[bool, list[str]]:
        """Performs structural safety checks on main.lua."""
        content = lua_content if lua_content is not None else self.read_mod_script()
        errors: list[str] = []

        # 1. Check json_escape handles required characters
        escape_match = re.search(r"local function json_escape\(s\)(.*?)\nend", content, re.DOTALL)
        if not escape_match:
            errors.append("Missing 'local function json_escape(s)' in main.lua")
        else:
            escape_body = escape_match.group(1)
            for token in (r'"\\"', """'"'""", r'"\n"', r'"\r"', r'"\t"', r"[%z\1-\31]"):
                if token not in escape_body:
                    errors.append(f"json_escape is missing handling for {token}")

        # 2. Check write_status cleans up tmp_path
        write_match = re.search(r"local function write_status\((.*?)\nend", content, re.DOTALL)
        if not write_match:
            errors.append("Missing 'local function write_status(...)' in main.lua")
        else:
            write_body = write_match.group(1)
            if "tmp_path" in write_body and "os.remove(tmp_path)" not in write_body:
                errors.append("write_status uses tmp_path without os.remove(tmp_path) cleanup")

        # 3. Check continuous heartbeat LoopAsync(1000, ...)
        if not re.search(r"LoopAsync\(\s*1000\s*,", content):
            errors.append("Missing continuous heartbeat LoopAsync(1000, ...) in main.lua")

        # 4. Check no direct UObject queries inside LoopAsync outside ExecuteInGameThread
        loop_match = re.search(r"LoopAsync\(\s*1000\s*,(.*)\Z", content, re.DOTALL)
        if loop_match:
            loop_body = loop_match.group(1)
            stripped_exec = re.sub(
                r"ExecuteInGameThread\(function\(\).*?\n\s*end\)",
                "",
                loop_body,
                flags=re.DOTALL,
            )
            for unsafe_call in ("FindAllOf(", "StaticFindObject("):
                if unsafe_call in stripped_exec:
                    errors.append(
                        f"Direct UObject call {unsafe_call!r} found in LoopAsync outside ExecuteInGameThread"
                    )

        # 5. Check balanced block openers vs 'end' (excluding comments and strings)
        cleaned = re.sub(r"--[^\n]*", "", content)
        cleaned = re.sub(r"'[^'\n]*'", "''", cleaned)
        cleaned = re.sub(r'"[^"\n]*"', '""', cleaned)
        openers = len(re.findall(r"\b(?:function|if|for|while)\b", cleaned))
        closers = len(re.findall(r"\bend\b", cleaned))
        if openers != closers:
            errors.append(
                f"Unbalanced Lua blocks: {openers} openers (function/if/for/while) vs {closers} 'end'"
            )

        return len(errors) == 0, errors

    @staticmethod
    def _find_lua_interpreter() -> str | None:
        return (
            shutil.which("lua")
            or shutil.which("lua5.4")
            or shutil.which("lua54")
            or shutil.which("luajit")
        )

    def verify_lua_runtime_contract(
        self,
        lua_content: str | None = None,
        now: float = 1_700_000_000.0,
    ) -> tuple[bool, list[str]]:
        """Verifies main.lua serialization and helper functions at runtime.

        If 'lua' or 'luajit' is available on PATH, executes a stubbed Lua harness
        invoking json_escape, clean_enemy_bp_name, clean_level_name,
        format_enemy_summary, and write_status, then validates the emitted JSON
        through BridgeStateProvider.read_game_data().
        Otherwise, validates template-generated fixtures with escaped strings,
        nulls, and empty arrays without failing in CI.
        """
        content = lua_content if lua_content is not None else self.read_mod_script()
        ok_tpl, tpl_errors = self._verify_with_template_fixtures(content, now)
        lua_bin = self._find_lua_interpreter()
        if lua_bin:
            ok_lua, lua_errors = self._verify_with_lua_interpreter(lua_bin, content, now)
            return ok_tpl and ok_lua, [*tpl_errors, *lua_errors]
        if os.environ.get("REQUIRE_LUA_RUNTIME") == "1":
            return False, [
                "REQUIRE_LUA_RUNTIME=1 is set, but none of 'lua', 'lua5.4', 'lua54', or 'luajit' was found on PATH"
            ]
        return ok_tpl, tpl_errors

    def verify_lua_tick_lifecycle(
        self,
        lua_content: str | None = None,
        now: float = 1_700_000_000.0,
    ) -> tuple[bool, list[str]]:
        """Executes the main.lua LoopAsync polling callback across a realistic tick lifecycle.

        Captures the LoopAsync callback with stateful in-memory UE4SS stubs and runs:
        - Tick 1: exploration in Level_Main_OldLumiere (in_combat=false, zone/raw_zone set)
        - Tick 2: combat entry with boss/enemy actors (in_combat=true, enemy_name & enemies set)
        - Tick 3: active heartbeat with advancing os.time() (timestamp updated)
        - Tick 4: combat exit (in_combat=false, enemy_name='', enemies=[])
        - Fallback: simulated direct io.open failure exercising tmp_path + os.rename

        Each emitted JSON snapshot is validated via BridgeStateProvider.read_game_data().
        """
        content = lua_content if lua_content is not None else self.read_mod_script()
        lua_bin = self._find_lua_interpreter()
        if not lua_bin:
            if os.environ.get("REQUIRE_LUA_RUNTIME") == "1":
                return False, [
                    "REQUIRE_LUA_RUNTIME=1 is set, but none of 'lua', 'lua5.4', 'lua54', or 'luajit' was found on PATH"
                ]
            return True, []
        return self._verify_tick_lifecycle_with_lua(lua_bin, content, now)

    @staticmethod
    def _patch_status_path(content: str, status_file: Path) -> str:
        status_path_literal = json.dumps(str(status_file))
        return re.sub(
            r"local\s+status_path\s*=\s*[^\n]+",
            lambda _m: f"local status_path = {status_path_literal}",
            content,
            count=1,
        )

    def _verify_with_lua_interpreter(
        self,
        lua_bin: str,
        content: str,
        now: float,
    ) -> tuple[bool, list[str]]:
        errors: list[str] = []
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            status_file = tmp_path / "expedition33_status.json"
            harness_file = tmp_path / "harness.lua"

            # Expose local helper functions and redirect STATUS_PATH for isolated execution
            patched = re.sub(
                r"\blocal function (clean_enemy_bp_name|clean_level_name|format_enemy_summary|json_escape|write_status)\b",
                r"function \1",
                content,
            )
            patched = self._patch_status_path(patched, status_file)

            harness_lua = f"""
-- UE4SS stubs
function LoopAsync() end
function ExecuteInGameThread(fn) end
function RegisterHook() end
function RegisterLoadMapPostHook() end
function NotifyOnNewObject() end
function FindAllOf() return {{}} end
function StaticFindObject() return nil end
os.time = function() return {int(now)} end

{patched}

-- 1. json_escape checks
local esc = json_escape('a"b\\\\c\\nd\\re\\tf\\001')
assert(esc == 'a\\\\"b\\\\\\\\c\\\\nd\\\\re\\\\tf\\\\u0001', 'json_escape mismatch: ' .. tostring(esc))
assert(json_escape('') == '')

-- 2. clean_enemy_bp_name checks
local bp1 = clean_enemy_bp_name('BP_Enemy_Duollistes_C')
assert(type(bp1) == 'string' and bp1 ~= '', 'clean_enemy_bp_name failed for BP_Enemy_Duollistes_C')
local bp2 = clean_enemy_bp_name('BP_Boss_Renoir_C_2147482647')
assert(type(bp2) == 'string' and bp2 ~= '', 'clean_enemy_bp_name failed for BP_Boss_Renoir_C_2147482647')
assert(clean_enemy_bp_name('') == '')

-- 3. clean_level_name checks
local lvl1 = clean_level_name('/Game/Maps/Level_Main_OldLumiere_P')
assert(type(lvl1) == 'string' and lvl1 ~= '', 'clean_level_name failed for OldLumiere')
local lvl2 = clean_level_name('/Game/Maps/Level_MainMenu')
assert(type(lvl2) == 'string' and lvl2 ~= '', 'clean_level_name failed for MainMenu')

-- 4. format_enemy_summary checks
local empty_sum = format_enemy_summary({{}})
assert(type(empty_sum) == 'string' or empty_sum == nil)
local single_sum = format_enemy_summary({{'Duollistes'}})
assert(type(single_sum) == 'string' and single_sum ~= '', 'format_enemy_summary failed for single enemy')
local multi_sum = format_enemy_summary({{'Duollistes', 'Alpha Gold Chevaliere'}})
assert(type(multi_sum) == 'string' and multi_sum ~= '', 'format_enemy_summary failed for multiple enemies')

-- 5. write_status real JSON output with tower_trial variants (array, string, nil)
local function read_all(p)
    local fh = assert(io.open(p, 'rb'))
    local data = fh:read('*a')
    fh:close()
    return data
end

write_status(true, 'Duollistes', 'Old Lumiere', 'Entrance', {{'Duollistes'}}, 4, {{2, 1}}, 'Level_Main_OldLumiere', 'Level_Main_OldLumiere_P', '/Game/Maps/OldLumiere')
local json_array_trial = read_all({json.dumps(str(status_file))})
assert(string.find(json_array_trial, '"tower_trial": %[2, 1%]'), 'Expected array tower_trial in: ' .. json_array_trial)

write_status(true, 'Duollistes', 'Old Lumiere', 'Entrance', {{'Duollistes'}}, 4, 'Stage 1', 'Level_Main_OldLumiere', 'Level_Main_OldLumiere_P', '/Game/Maps/OldLumiere')
local json_str_trial = read_all({json.dumps(str(status_file))})
assert(string.find(json_str_trial, '"tower_trial": "Stage 1"'), 'Expected string tower_trial in: ' .. json_str_trial)

write_status(true, 'Duollistes "Alpha" \\\\ Test\\nLine2', 'Old Lumiere', 'Entrance', {{}}, nil, nil, 'Level_Main_OldLumiere', 'Level_Main_OldLumiere_P', '/Game/Maps/OldLumiere')
local json_nil_trial = read_all({json.dumps(str(status_file))})
assert(string.find(json_nil_trial, '"tower_trial": null'), 'Expected null tower_trial in: ' .. json_nil_trial)
"""
            harness_file.write_text(harness_lua, encoding="utf-8")
            proc = subprocess.run(
                [lua_bin, str(harness_file)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode != 0:
                errors.append(f"Lua harness failed (rc={proc.returncode}): {proc.stderr.strip()}")
                return False, errors

            if not status_file.is_file():
                errors.append("Lua harness did not produce expedition33_status.json")
                return False, errors

            try:
                parsed = json.loads(status_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                errors.append(f"Lua write_status produced invalid JSON: {exc}")
                return False, errors

            errors.extend(self._validate_parsed_payload(parsed, now))
        return len(errors) == 0, errors

    def _verify_with_template_fixtures(
        self,
        content: str,
        now: float,
    ) -> tuple[bool, list[str]]:
        errors: list[str] = []
        template = self.extract_write_status_format_template(content).removesuffix("\\n")
        # Render template with JSON-escaped inner strings (template already wraps "%s" in quotes)
        rendered = template % (
            "true",
            json.dumps('Duollistes "Alpha" \\ Test\nLine2')[1:-1],
            "[]",
            json.dumps("Old Lumiere")[1:-1],
            json.dumps("Level_Main_OldLumiere")[1:-1],
            json.dumps("Level_Main_OldLumiere_P")[1:-1],
            json.dumps("/Game/Maps/OldLumiere")[1:-1],
            json.dumps("Entrance")[1:-1],
            "null",
            "null",
            "null",
            int(now),
        )
        try:
            parsed = json.loads(rendered)
        except json.JSONDecodeError as exc:
            errors.append(f"Template fixture produced invalid JSON: {exc}")
            return False, errors

        errors.extend(self._validate_parsed_payload(parsed, now))
        return len(errors) == 0, errors

    def _validate_parsed_payload(self, parsed: dict[str, Any], now: float) -> list[str]:
        errors: list[str] = []

        class InlineBridgeProvider(BridgeStateProvider):
            @override
            def read_bridge_status(self) -> dict[str, Any] | None:
                return parsed

        provider = InlineBridgeProvider(epoch_provider=lambda: now)
        data = provider.read_game_data(min_valid_timestamp=now - 5.0)
        if data is None:
            errors.append("BridgeStateProvider.read_game_data() returned None for runtime payload")
        elif data.get("in_combat") is not True:
            errors.append(f"Expected in_combat=True, got {data.get('in_combat')!r}")
        return errors

    def _verify_tick_lifecycle_with_lua(
        self,
        lua_bin: str,
        content: str,
        now: float,
    ) -> tuple[bool, list[str]]:
        errors: list[str] = []
        base_ts = int(now)
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            status_file = tmp_path / "expedition33_status.json"
            tmp_status_file = tmp_path / "expedition33_status.json.tmp"
            harness_file = tmp_path / "lifecycle_harness.lua"

            tick_files = {
                "tick1": tmp_path / "tick1_explore.json",
                "tick2": tmp_path / "tick2_combat.json",
                "tick3": tmp_path / "tick3_heartbeat.json",
                "tick4": tmp_path / "tick4_combat_end.json",
                "tick5": tmp_path / "tick5_fallback.json",
            }

            patched = self._patch_status_path(content, status_file)
            status_lit = json.dumps(str(status_file))
            tmp_status_lit = json.dumps(str(tmp_status_file))

            harness_lua = f"""
local expected_status_path = {status_lit}
local expected_tmp_path = {tmp_status_lit}
local current_time = {base_ts}
os.time = function() return current_time end

local real_io_open = io.open
local real_os_rename = os.rename
local fail_direct_status_open = false
local tmp_open_count = 0
local rename_count = 0

io.open = function(path, mode)
    if fail_direct_status_open and path == expected_status_path and mode == "wb" then
        return nil, "simulated sharing violation"
    end
    if fail_direct_status_open and path == expected_tmp_path and mode == "wb" then
        tmp_open_count = tmp_open_count + 1
    end
    return real_io_open(path, mode)
end

os.rename = function(src, dst)
    if fail_direct_status_open and src == expected_tmp_path and dst == expected_status_path then
        rename_count = rename_count + 1
    end
    return real_os_rename(src, dst)
end

local state = {{
    level_name = "Level_Main_OldLumiere",
    enemies = {{}},
}}

local function make_enemy(bp_class_name, char_name, wrapped)
    local actor = {{
        IsValid = function() return true end,
        GetClass = function()
            return {{
                IsValid = function() return true end,
                GetFName = function()
                    return {{ ToString = function() return bp_class_name end }}
                end,
            }}
        end,
        GetFName = function()
            return {{ ToString = function() return bp_class_name .. "_0" end }}
        end,
    }}
    if char_name ~= nil then
        actor.CharacterName = {{
            ToString = function() return char_name end,
        }}
    end
    if wrapped then
        return {{ get = function() return actor end }}
    end
    return actor
end

local battle_manager = {{
    IsValid = function() return true end,
    Enemies = setmetatable({{
        IsValid = function() return true end,
        GetArrayNum = function() return #state.enemies end,
    }}, {{
        __index = function(_, k)
            if type(k) == "number" then
                return state.enemies[k]
            end
            return nil
        end,
    }}),
}}

local world_obj = {{
    IsValid = function() return true end,
}}

local game_instance = {{
    IsValid = function() return true end,
    GetWorld = function() return world_obj end,
}}

local gameplay_statics = {{
    IsValid = function() return true end,
    GetCurrentLevelName = function(_, _world, _stripped)
        return {{ ToString = function() return state.level_name end }}
    end,
}}

local loop_callback = nil
local loop_interval = nil
local load_map_hook = nil

function LoopAsync(interval_ms, fn)
    loop_interval = interval_ms
    loop_callback = fn
end

function ExecuteInGameThread(fn)
    if type(fn) == "function" then
        fn()
    end
end

function RegisterHook() end

function RegisterLoadMapPostHook(fn)
    load_map_hook = fn
end

function NotifyOnNewObject() end

function FindAllOf()
    return {{}}
end

function FindFirstOf(class_name)
    if class_name == "GameInstance" then
        return game_instance
    end
    if class_name == "AC_jRPG_BattleManager_C" then
        return battle_manager
    end
    return nil
end

function StaticFindObject(object_path)
    if object_path == "/Script/Engine.Default__GameplayStatics" then
        return gameplay_statics
    end
    return nil
end

{patched}

assert(loop_interval == 1000, "Expected LoopAsync interval 1000, got " .. tostring(loop_interval))
assert(type(loop_callback) == "function", "LoopAsync callback was not captured")
assert(type(load_map_hook) == "function", "RegisterLoadMapPostHook callback was not captured")

local function snapshot_status(dest_path)
    local src = assert(real_io_open(expected_status_path, "rb"))
    local data = src:read("*a")
    src:close()
    local dst = assert(real_io_open(dest_path, "wb"))
    dst:write(data)
    dst:close()
end

-- Tick 1: exploration in Level_Main_OldLumiere
loop_callback()
snapshot_status({json.dumps(str(tick_files["tick1"]))})

-- Tick 2: enter combat with boss/enemy actors
state.enemies = {{
    make_enemy("BP_Boss_Duollistes_C_2147482647", "Duollistes", true),
    make_enemy("BP_Enemy_Chromatic_Chevaliere_C", nil, false),
}}
loop_callback()
snapshot_status({json.dumps(str(tick_files["tick2"]))})

-- Tick 3: active combat heartbeat with advancing os.time()
current_time = current_time + 2
loop_callback()
snapshot_status({json.dumps(str(tick_files["tick3"]))})

-- Tick 4: exit combat cleanly
state.enemies = {{}}
current_time = current_time + 1
loop_callback()
snapshot_status({json.dumps(str(tick_files["tick4"]))})

-- Scenario 5: direct io.open failure -> tmp_path + os.rename fallback
current_time = current_time + 1
fail_direct_status_open = true
loop_callback()
fail_direct_status_open = false
assert(tmp_open_count == 1, "Expected tmp_path fallback open once, got " .. tostring(tmp_open_count))
assert(rename_count == 1, "Expected os.rename fallback once, got " .. tostring(rename_count))
local leftover_tmp = real_io_open(expected_tmp_path, "rb")
assert(leftover_tmp == nil, "Expected tmp_path to be renamed away")
snapshot_status({json.dumps(str(tick_files["tick5"]))})
"""
            harness_file.write_text(harness_lua, encoding="utf-8")
            proc = subprocess.run(
                [lua_bin, str(harness_file)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode != 0:
                errors.append(
                    f"Lua tick lifecycle harness failed (rc={proc.returncode}): {proc.stderr.strip()}"
                )
                return False, errors

            expected_specs: list[tuple[str, float, bool, str, list[str]]] = [
                ("tick1", float(base_ts), False, "", []),
                (
                    "tick2",
                    float(base_ts),
                    True,
                    "Duollistes, Alpha Chevaliere",
                    ["Duollistes", "Alpha Chevaliere"],
                ),
                (
                    "tick3",
                    float(base_ts + 2),
                    True,
                    "Duollistes, Alpha Chevaliere",
                    ["Duollistes", "Alpha Chevaliere"],
                ),
                ("tick4", float(base_ts + 3), False, "", []),
                ("tick5", float(base_ts + 4), False, "", []),
            ]

            timestamps: dict[str, int] = {}
            for label, tick_now, exp_combat, exp_enemy, exp_enemies in expected_specs:
                tick_file = tick_files[label]
                parsed, tick_errors = self._validate_tick_snapshot(
                    label=label,
                    tick_file=tick_file,
                    tick_now=tick_now,
                    expected_in_combat=exp_combat,
                    expected_enemy_name=exp_enemy,
                    expected_enemies=exp_enemies,
                    expected_raw_zone="Level_Main_OldLumiere",
                    expected_zone="Old Lumiere",
                )
                errors.extend(tick_errors)
                if parsed is not None:
                    ts_val = parsed.get("timestamp")
                    if isinstance(ts_val, int):
                        timestamps[label] = ts_val

            if (
                "tick2" in timestamps
                and "tick3" in timestamps
                and timestamps["tick3"] <= timestamps["tick2"]
            ):
                errors.append(
                    f"Expected tick3 timestamp ({timestamps['tick3']}) > tick2 timestamp ({timestamps['tick2']})"
                )

        return len(errors) == 0, errors

    @staticmethod
    def _validate_tick_snapshot(
        label: str,
        tick_file: Path,
        tick_now: float,
        expected_in_combat: bool,
        expected_enemy_name: str,
        expected_enemies: list[str],
        expected_raw_zone: str,
        expected_zone: str,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        errors: list[str] = []
        if not tick_file.is_file():
            return None, [f"[{label}] Snapshot file missing: {tick_file}"]

        try:
            raw_obj: object = json.loads(tick_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return None, [f"[{label}] Invalid JSON emitted: {exc}"]

        if not isinstance(raw_obj, dict):
            return None, [f"[{label}] Expected JSON object, got {type(raw_obj).__name__}"]

        parsed = cast("dict[str, Any]", raw_obj)
        if parsed.get("zone") != expected_zone:
            errors.append(f"[{label}] Expected zone={expected_zone!r}, got {parsed.get('zone')!r}")
        if parsed.get("raw_zone") != expected_raw_zone:
            errors.append(
                f"[{label}] Expected raw_zone={expected_raw_zone!r}, got {parsed.get('raw_zone')!r}"
            )
        if parsed.get("timestamp") != int(tick_now):
            errors.append(
                f"[{label}] Expected timestamp={int(tick_now)}, got {parsed.get('timestamp')!r}"
            )

        provider = BridgeStateProvider(
            paths=[str(tick_file)],
            epoch_provider=lambda: tick_now,
        )
        data = provider.read_game_data(min_valid_timestamp=tick_now - 5.0)
        if data is None:
            errors.append(f"[{label}] BridgeStateProvider.read_game_data() returned None")
            return parsed, errors

        if data.get("in_combat") is not expected_in_combat:
            errors.append(
                f"[{label}] Expected provider in_combat={expected_in_combat!r}, got {data.get('in_combat')!r}"
            )
        if data.get("raw_zone") != expected_raw_zone:
            errors.append(
                f"[{label}] Expected provider raw_zone={expected_raw_zone!r}, got {data.get('raw_zone')!r}"
            )
        if data.get("enemy_name") != expected_enemy_name:
            errors.append(
                f"[{label}] Expected provider enemy_name={expected_enemy_name!r}, got {data.get('enemy_name')!r}"
            )
        if data.get("enemies") != expected_enemies:
            errors.append(
                f"[{label}] Expected provider enemies={expected_enemies!r}, got {data.get('enemies')!r}"
            )
        return parsed, errors
