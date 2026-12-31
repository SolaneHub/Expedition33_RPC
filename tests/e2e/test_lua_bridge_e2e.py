"""End-to-end test executing the real bridge/scripts/main.lua inside a Lua subprocess.

Validates the complete telemetry pipeline:
    main.lua (UE4SS stub) -> expedition33_status.json -> BridgeStateProvider
    -> GameDetector -> AppOrchestrator.step_update() -> DiscordRPCManager
    -> DiscordPipeSimulator (binary SET_ACTIVITY frames).
"""

from __future__ import annotations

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
UE4SS_DRIVER_PATH = REPO_ROOT / "tests" / "harness" / "lua" / "ue4ss_driver.lua"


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
    base_epoch = 1_700_000_000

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
        [
            lua_bin,
            str(UE4SS_DRIVER_PATH),
            str(MAIN_LUA_PATH),
            str(tmp_path),
            str(base_epoch),
            os.sep,
        ],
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
