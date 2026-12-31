"""End-to-end test executing the real bridge/scripts/main.lua inside a Lua subprocess.

Validates the complete telemetry pipeline:
    main.lua (UE4SS stub) -> expedition33_status.json -> BridgeStateProvider
    -> GameDetector -> AppOrchestrator.step_update() -> DiscordRPCManager
    -> DiscordPipeSimulator (binary SET_ACTIVITY frames).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import cast

import pytest
from tests.harness import (
    DiscordPipeSimulator,
    DualClockHarness,
    FakeBridgeInstaller,
    FakeProcess,
    FakeStartupService,
    FakeUpdater,
)

from expedition33_rpc.core.orchestrator import AppOrchestrator
from expedition33_rpc.core.settings import SettingsService
from expedition33_rpc.detection.bridge_provider import BridgeStateProvider
from expedition33_rpc.detection.detector import GameDetector
from expedition33_rpc.integrations.discord_rpc import (
    OP_FRAME,
    DiscordIPCClient,
    DiscordRPCManager,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MAIN_LUA_PATH = REPO_ROOT / "bridge" / "scripts" / "main.lua"


def _build_ue4ss_driver_lua(
    main_lua_path: Path,
    temp_dir: Path,
    base_epoch: int,
) -> str:
    """Build a minimal inline UE4SS stub driver that executes main.lua and steps on stdin commands."""
    main_lit = json.dumps(str(main_lua_path))
    temp_lit = json.dumps(str(temp_dir))
    sep_lit = json.dumps(os.sep)

    return f"""
local target_temp = {temp_lit}
local win_status_path = target_temp .. "\\\\expedition33_status.json"
local real_status_path = target_temp .. {sep_lit} .. "expedition33_status.json"
local win_tmp_path = win_status_path .. ".tmp"
local real_tmp_path = real_status_path .. ".tmp"

local function remap_path(p)
    if p == win_status_path then return real_status_path end
    if p == win_tmp_path then return real_tmp_path end
    return p
end

local real_getenv = os.getenv
local real_io_open = io.open
local real_os_rename = os.rename
local real_os_remove = os.remove

local fake_time = {base_epoch}
os.time = function() return fake_time end
os.getenv = function(name)
    if name == "TEMP" then return target_temp end
    return real_getenv(name)
end
io.open = function(path, mode)
    return real_io_open(remap_path(path), mode)
end
os.rename = function(src, dst)
    return real_os_rename(remap_path(src), remap_path(dst))
end
os.remove = function(path)
    return real_os_remove(remap_path(path))
end

-- Mutable simulated game state driven via stdin
local sim = {{
    level_name = "Level_Main_OldLumiere",
    enemies = {{}},
}}

local function make_enemy(bp_class_name, char_name)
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
    return actor
end

local battle_manager = {{
    IsValid = function() return true end,
    Enemies = setmetatable({{
        IsValid = function() return true end,
        GetArrayNum = function() return #sim.enemies end,
    }}, {{
        __index = function(_, k)
            if type(k) == "number" then return sim.enemies[k] end
            return nil
        end,
    }}),
}}

local world_obj = {{ IsValid = function() return true end }}
local game_instance = {{
    IsValid = function() return true end,
    GetWorld = function() return world_obj end,
}}
local gameplay_statics = {{
    IsValid = function() return true end,
    GetCurrentLevelName = function(_, _world, _stripped)
        return {{ ToString = function() return sim.level_name end }}
    end,
}}

local loop_callback = nil
local load_map_hook = nil
local registered_hooks = {{}}

function LoopAsync(_interval_ms, fn)
    loop_callback = fn
end

function ExecuteInGameThread(fn)
    if type(fn) == "function" then fn() end
end

function RegisterHook(name, fn)
    registered_hooks[name] = fn
end

function RegisterLoadMapPostHook(fn)
    load_map_hook = fn
end

function NotifyOnNewObject() end

function FindAllOf()
    return {{}}
end

function FindFirstOf(class_name)
    if class_name == "GameInstance" then return game_instance end
    if class_name == "AC_jRPG_BattleManager_C" then return battle_manager end
    return nil
end

function StaticFindObject(object_path)
    if object_path == "/Script/Engine.Default__GameplayStatics" then
        return gameplay_statics
    end
    return nil
end

-- Load and execute the real bridge/scripts/main.lua
dofile({main_lit})
assert(type(loop_callback) == "function", "LoopAsync callback not registered")
assert(type(load_map_hook) == "function", "RegisterLoadMapPostHook callback not registered")

-- Signal initial state written
io.write("READY\\n")
io.flush()

for line in io.lines() do
    fake_time = fake_time + 1
    if line == "quit" then
        break
    elseif line == "explore_tick" then
        loop_callback()
    elseif line == "combat_duollistes" then
        sim.enemies = {{ make_enemy("BP_Boss_Duollistes_C_2147482647", "Duollistes") }}
        loop_callback()
    elseif line == "leave_combat" then
        sim.enemies = {{}}
        loop_callback()
    elseif line == "change_map_menu" then
        sim.enemies = {{}}
        sim.level_name = "Level_MainMenu"
        load_map_hook(nil, world_obj)
    elseif line == "change_map_zone" then
        sim.enemies = {{}}
        sim.level_name = "Level_Sirene_Main_V2"
        load_map_hook(nil, world_obj)
    else
        error("Unknown driver command: " .. tostring(line))
    end
    io.write("OK\\n")
    io.flush()
end
"""


def _require_lua_binary() -> str:
    lua_bin = shutil.which("lua")
    if lua_bin is not None:
        return lua_bin
    if os.environ.get("REQUIRE_LUA_RUNTIME") == "1":
        pytest.fail("REQUIRE_LUA_RUNTIME=1 is set, but 'lua' is not available in PATH")
    pytest.skip("'lua' interpreter is not available in PATH")


def _drain_set_activity_frames(pipe: DiscordPipeSimulator) -> list[dict[str, object]]:
    frames = pipe.drain_all_frames()
    activities: list[dict[str, object]] = []
    for op, payload in frames:
        assert op == OP_FRAME
        if payload.get("cmd") == "SET_ACTIVITY":
            args_obj: object = payload.get("args")
            if isinstance(args_obj, dict):
                args = cast("dict[str, object]", args_obj)
                activity_obj: object = args.get("activity")
                if isinstance(activity_obj, dict):
                    activities.append(cast("dict[str, object]", activity_obj))
    return activities


@pytest.mark.ci
def test_lua_bridge_end_to_end_pipeline(tmp_path: Path) -> None:
    """Execute real main.lua via subprocess and verify SET_ACTIVITY frames through the full pipeline."""
    lua_bin = _require_lua_binary()
    status_file = tmp_path / "expedition33_status.json"
    driver_file = tmp_path / "ue4ss_driver.lua"
    base_epoch = 1_700_000_000

    driver_file.write_text(
        _build_ue4ss_driver_lua(MAIN_LUA_PATH, tmp_path, base_epoch),
        encoding="utf-8",
    )

    clock = DualClockHarness(initial_monotonic=100.0, initial_epoch=float(base_epoch))
    fake_proc = FakeProcess(
        pid=4333,
        name="Sandfall-Win64-Shipping.exe",
        is_running=True,
        create_time=float(base_epoch - 10),
        exe_path=str(tmp_path / "Sandfall-Win64-Shipping.exe"),
    )

    bridge_provider = BridgeStateProvider(
        paths=[str(status_file)],
        epoch_provider=clock.epoch_clock,
        monotonic_provider=clock.monotonic_clock,
    )
    detector = GameDetector(
        bridge_provider=bridge_provider,
        process_scanner=lambda: [fake_proc],
        epoch_provider=clock.epoch_clock,
        monotonic_provider=clock.monotonic_clock,
    )
    pipe = DiscordPipeSimulator(auto_respond_set_activity=True)
    ipc_client = DiscordIPCClient(client_id="123456789", transport=pipe)
    rpc_manager = DiscordRPCManager(
        client=ipc_client,
        monotonic_provider=clock.monotonic_clock,
        epoch_provider=clock.epoch_clock,
    )
    assert rpc_manager.connect() is True
    pipe.clear_outgoing()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc_manager,
        updater=FakeUpdater(),
        settings_service=SettingsService(path=tmp_path / "settings.json"),
        bridge_installer=FakeBridgeInstaller(installed=True, game_win64_dir=None),
        startup_service=FakeStartupService(),
        auto_install_bridge=False,
        sync_startup=False,
        monotonic_provider=clock.monotonic_clock,
        epoch_provider=clock.epoch_clock,
    )

    proc = subprocess.Popen(
        [lua_bin, str(driver_file)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdin is not None
        assert proc.stdout is not None

        def wait_for_token(expected: str) -> None:
            assert proc.stdout is not None
            while True:
                line = proc.stdout.readline()
                if not line:
                    stderr_out = proc.stderr.read() if proc.stderr is not None else ""
                    pytest.fail(
                        f"Lua driver exited before emitting {expected!r}; stderr={stderr_out!r}"
                    )
                if line.strip() == expected:
                    return

        def send_cmd(cmd: str) -> None:
            assert proc.stdin is not None
            proc.stdin.write(f"{cmd}\n")
            proc.stdin.flush()
            clock.advance(1.0)
            wait_for_token("OK")

        wait_for_token("READY")
        assert status_file.is_file(), "main.lua did not write expedition33_status.json on startup"

        # 1. Initial exploration emitted by main.lua startup ExecuteInGameThread
        state1 = orchestrator.step_update()
        assert state1 is not None
        assert state1.is_running is True
        assert state1.is_starting is False
        assert state1.in_combat is False
        assert "Old Lum" in state1.zone_name
        activities1 = _drain_set_activity_frames(pipe)
        assert len(activities1) == 1
        assert activities1[0]["details"] == "Exploring"
        assert "Old Lum" in str(activities1[0]["state"])

        # 2. Combat entry with enemy emitted by real LoopAsync + inspect_active_enemies()
        send_cmd("combat_duollistes")
        state2 = orchestrator.step_update()
        assert state2 is not None
        assert state2.is_starting is False
        assert state2.in_combat is True
        assert state2.enemy_name == "Duollistes"
        activities2 = _drain_set_activity_frames(pipe)
        assert len(activities2) == 1
        assert activities2[0]["details"] == "Fighting: Duollistes"
        assert "Old Lum" in str(activities2[0]["state"])

        # 3. Transient unreadable/missing status file must NOT regress to is_starting
        status_file.unlink()
        state_glitch = orchestrator.step_update()
        assert state_glitch is not None
        assert state_glitch.is_starting is False

        # 4. Combat exit emitted by LoopAsync
        send_cmd("leave_combat")
        state3 = orchestrator.step_update()
        assert state3 is not None
        assert state3.is_starting is False
        assert state3.in_combat is False
        assert state3.enemy_name == ""
        activities3 = _drain_set_activity_frames(pipe)
        assert len(activities3) == 1
        assert activities3[0]["details"] == "Exploring"

        # 5. Map transition to Main Menu via RegisterLoadMapPostHook
        send_cmd("change_map_menu")
        state4 = orchestrator.step_update()
        assert state4 is not None
        assert state4.is_starting is False
        assert "Main Menu" in state4.zone_name
        activities4 = _drain_set_activity_frames(pipe)
        assert len(activities4) == 1
        assert activities4[0]["state"] == "Title Screen"

        # 6. Map transition to another zone via RegisterLoadMapPostHook
        send_cmd("change_map_zone")
        state5 = orchestrator.step_update()
        assert state5 is not None
        assert state5.is_starting is False
        assert state5.in_combat is False
        assert "Sir" in state5.zone_name
        activities5 = _drain_set_activity_frames(pipe)
        assert len(activities5) == 1
        assert activities5[0]["details"] == "Exploring"

        proc.stdin.write("quit\n")
        proc.stdin.flush()
        rc = proc.wait(timeout=5.0)
        stderr_out = proc.stderr.read() if proc.stderr is not None else ""
        assert rc == 0, f"Lua driver exited with rc={rc}: {stderr_out}"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)
