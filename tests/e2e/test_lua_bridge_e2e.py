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
from types import TracebackType
from typing import Self, cast

import pytest
from tests.harness import (
    DiscordPipeSimulator,
    DualClockHarness,
    FakeBridgeInstaller,
    FakeProcess,
    FakeSaveReader,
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


class _LuaBridgeSession:
    """Context manager encapsulating the Lua bridge subprocess and Python pipeline."""

    def __init__(
        self,
        tmp_path: Path,
        *,
        pid: int = 4333,
        base_epoch: int = 1_700_000_000,
        save_reader: FakeSaveReader | None = None,
    ) -> None:
        self._tmp_path = tmp_path
        self._base_epoch = base_epoch
        self._lua_bin = _require_lua_binary()
        self.status_file = tmp_path / "expedition33_status.json"

        self.clock = DualClockHarness(initial_monotonic=100.0, initial_epoch=float(base_epoch))
        fake_proc = FakeProcess(
            pid=pid,
            name="Sandfall-Win64-Shipping.exe",
            is_running=True,
            create_time=float(base_epoch - 10),
            exe_path=str(tmp_path / "Sandfall-Win64-Shipping.exe"),
        )
        self.bridge_provider = BridgeStateProvider(
            paths=[str(self.status_file)],
            epoch_provider=self.clock.epoch_clock,
            monotonic_provider=self.clock.monotonic_clock,
        )
        self.detector = GameDetector(
            bridge_provider=self.bridge_provider,
            save_reader=save_reader,
            process_scanner=lambda: [fake_proc],
            epoch_provider=self.clock.epoch_clock,
            monotonic_provider=self.clock.monotonic_clock,
        )
        self.pipe = DiscordPipeSimulator(auto_respond_set_activity=True)
        ipc_client = DiscordIPCClient(client_id="123456789", transport=self.pipe)
        self.rpc_manager = DiscordRPCManager(
            client=ipc_client,
            monotonic_provider=self.clock.monotonic_clock,
            epoch_provider=self.clock.epoch_clock,
        )
        assert self.rpc_manager.connect() is True
        self.pipe.clear_outgoing()

        self.orchestrator = AppOrchestrator(
            detector=self.detector,
            rpc_manager=self.rpc_manager,
            updater=FakeUpdater(),
            settings_service=SettingsService(path=tmp_path / "settings.json"),
            bridge_installer=FakeBridgeInstaller(installed=True, game_win64_dir=None),
            startup_service=FakeStartupService(),
            auto_install_bridge=False,
            sync_startup=False,
            monotonic_provider=self.clock.monotonic_clock,
            epoch_provider=self.clock.epoch_clock,
        )
        self._proc: subprocess.Popen[str] | None = None

    def __enter__(self) -> Self:
        self._proc = subprocess.Popen(
            [
                self._lua_bin,
                str(UE4SS_DRIVER_PATH),
                str(MAIN_LUA_PATH),
                str(self._tmp_path),
                str(self._base_epoch),
                os.sep,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert self._proc.stdin is not None
            assert self._proc.stdout is not None
            self.wait_for_token("READY")
        except BaseException:
            self._terminate_proc()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        _ = (exc_type, exc, tb)
        self._terminate_proc()

    def _terminate_proc(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.kill()
            self._proc.wait(timeout=5.0)

    def wait_for_token(self, expected: str) -> None:
        assert self._proc is not None
        assert self._proc.stdout is not None
        while True:
            line = self._proc.stdout.readline()
            if not line:
                stderr_out = self._proc.stderr.read() if self._proc.stderr is not None else ""
                pytest.fail(
                    f"Lua driver exited before emitting {expected!r}; stderr={stderr_out!r}"
                )
            if line.strip() == expected:
                return

    def send_cmd(self, cmd: str) -> None:
        assert self._proc is not None
        assert self._proc.stdin is not None
        self._proc.stdin.write(f"{cmd}\n")
        self._proc.stdin.flush()
        self.clock.advance(1.0)
        self.wait_for_token("OK")

    def drain_activities(self) -> list[dict[str, object]]:
        return _drain_set_activity_frames(self.pipe)

    def quit(self) -> None:
        assert self._proc is not None
        assert self._proc.stdin is not None
        self._proc.stdin.write("quit\n")
        self._proc.stdin.flush()
        rc = self._proc.wait(timeout=5.0)
        stderr_out = self._proc.stderr.read() if self._proc.stderr is not None else ""
        assert rc == 0, f"Lua driver exited with rc={rc}: {stderr_out}"


@pytest.mark.ci
def test_lua_bridge_end_to_end_pipeline(tmp_path: Path) -> None:
    """Execute real main.lua via subprocess and verify SET_ACTIVITY frames through the full pipeline."""
    with _LuaBridgeSession(tmp_path, pid=4333) as session:
        assert session.status_file.is_file(), (
            "main.lua did not write expedition33_status.json on startup"
        )

        # 1. Initial exploration emitted by main.lua startup ExecuteInGameThread
        state1 = session.orchestrator.step_update()
        assert state1 is not None
        assert state1.is_running is True
        assert state1.is_starting is False
        assert state1.in_combat is False
        assert "Old Lum" in state1.zone_name
        activities1 = session.drain_activities()
        assert len(activities1) == 1
        assert activities1[0]["details"] == "Exploring"
        assert "Old Lum" in str(activities1[0]["state"])

        # 2. Combat entry with enemy emitted by real LoopAsync + inspect_active_enemies()
        session.send_cmd("combat_duollistes")
        state2 = session.orchestrator.step_update()
        assert state2 is not None
        assert state2.is_starting is False
        assert state2.in_combat is True
        assert state2.enemy_name == "Duollistes"
        activities2 = session.drain_activities()
        assert len(activities2) == 1
        assert activities2[0]["details"] == "Fighting: Duollistes"
        assert "Old Lum" in str(activities2[0]["state"])

        # 3. Transient unreadable/missing status file must NOT regress to is_starting
        session.status_file.unlink()
        state_glitch = session.orchestrator.step_update()
        assert state_glitch is not None
        assert state_glitch.is_starting is False

        # 4. Combat exit emitted by LoopAsync
        session.send_cmd("leave_combat")
        state3 = session.orchestrator.step_update()
        assert state3 is not None
        assert state3.is_starting is False
        assert state3.in_combat is False
        assert state3.enemy_name == ""
        activities3 = session.drain_activities()
        assert len(activities3) == 1
        assert activities3[0]["details"] == "Exploring"

        # 5. Map transition to Main Menu via RegisterLoadMapPostHook
        session.send_cmd("change_map_menu")
        state4 = session.orchestrator.step_update()
        assert state4 is not None
        assert state4.is_starting is False
        assert "Main Menu" in state4.zone_name
        activities4 = session.drain_activities()
        assert len(activities4) == 1
        assert activities4[0]["state"] == "Title Screen"

        # 6. Map transition to another zone via RegisterLoadMapPostHook
        session.send_cmd("change_map_zone")
        state5 = session.orchestrator.step_update()
        assert state5 is not None
        assert state5.is_starting is False
        assert state5.in_combat is False
        assert "Sir" in state5.zone_name
        activities5 = session.drain_activities()
        assert len(activities5) == 1
        assert activities5[0]["details"] == "Exploring"

        session.quit()


@pytest.mark.ci
def test_lua_bridge_checkpoint_multi_enemy_tower_and_recovery(tmp_path: Path) -> None:
    """Verify checkpoints, multi-enemy combat, Endless Tower trials, and corrupt JSON recovery."""
    save_reader = FakeSaveReader()
    with _LuaBridgeSession(tmp_path, pid=4444, save_reader=save_reader) as session:
        assert session.status_file.is_file()

        # 1. Initial exploration without checkpoint
        state_init = session.orchestrator.step_update()
        assert state_init is not None
        assert state_init.is_starting is False
        assert state_init.in_combat is False
        assert state_init.checkpoint_name == ""
        activities_init = session.drain_activities()
        assert len(activities_init) == 1
        assert activities_init[0]["details"] == "Exploring"
        assert "Old Lum" in str(activities_init[0]["state"])

        # 2. Checkpoint update in exploration zone reflected in GameState and Discord payload
        #    (main.lua does not populate checkpoint itself; SaveReader supplies the flag tag)
        save_reader.checkpoints["Level_Main_OldLumiere"] = "Level.SpawnPoint.Generic.Entry"
        session.send_cmd("checkpoint_update")
        raw_after_cp = cast(
            "dict[str, object]", json.loads(session.status_file.read_text(encoding="utf-8"))
        )
        assert raw_after_cp["checkpoint"] == ""
        state_cp = session.orchestrator.step_update()
        assert state_cp is not None
        assert state_cp.is_starting is False
        assert state_cp.checkpoint_name == "Entrance"
        activities_cp = session.drain_activities()
        assert len(activities_cp) == 1
        assert activities_cp[0]["details"] == "Exploring"
        assert "Entrance" in str(activities_cp[0]["state"])

        # 3. Multi-enemy combat emitted by main.lua (grouping + Chromatic->Alpha normalization)
        session.send_cmd("combat_multi_enemy")
        raw_multi = cast(
            "dict[str, object]", json.loads(session.status_file.read_text(encoding="utf-8"))
        )
        assert raw_multi["in_combat"] is True
        assert raw_multi["enemies"] == ["Lancer", "Lancer", "Alpha Boucheclier"]
        assert raw_multi["enemy_name"] == "Lancer x2, Alpha Boucheclier"
        state_multi = session.orchestrator.step_update()
        assert state_multi is not None
        assert state_multi.is_starting is False
        assert state_multi.in_combat is True
        assert state_multi.enemy_name == "Lancer x2, Alpha Boucheclier"
        activities_multi = session.drain_activities()
        assert len(activities_multi) == 1
        assert activities_multi[0]["details"] == "Fighting: Lancer x2, Alpha Boucheclier"

        # 4. Combat exit clears in_combat and enemy_name cleanly
        session.send_cmd("leave_combat")
        state_exit = session.orchestrator.step_update()
        assert state_exit is not None
        assert state_exit.is_starting is False
        assert state_exit.in_combat is False
        assert state_exit.enemy_name == ""
        activities_exit = session.drain_activities()
        assert len(activities_exit) == 1
        assert activities_exit[0]["details"] == "Exploring"

        # 5. Enter Endless Tower trial (Stage 11, Trial 2): main.lua emits null floor/trial,
        #    and GameDetector resolves tower_stage_trial=(11, 2) from the real enemies array
        session.send_cmd("enter_endless_tower_trial")
        raw_tower = cast(
            "dict[str, object]", json.loads(session.status_file.read_text(encoding="utf-8"))
        )
        assert raw_tower["raw_zone"] == "Level_EndlessTower"
        assert raw_tower["in_combat"] is True
        assert raw_tower["floor"] is None
        assert raw_tower["tower_floor"] is None
        assert raw_tower["tower_trial"] is None
        assert raw_tower["enemies"] == ["Lampmaster", "Creation", "Alpha Clair Obscur"]
        state_tower = session.orchestrator.step_update()
        assert state_tower is not None
        assert state_tower.is_starting is False
        assert state_tower.in_combat is True
        assert state_tower.tower_stage_trial == (11, 2)
        assert state_tower.tower_floor is None
        assert "Endless Tower" in state_tower.zone_name
        activities_tower = session.drain_activities()
        assert len(activities_tower) == 1
        assert "Stage 11, Trial 2" in str(activities_tower[0]["state"])
        assert "Endless Tower" in str(activities_tower[0]["state"])

        # 6. Temporarily corrupted/truncated status JSON must not regress to is_starting=True
        #    (even past the 2.5s grace period), then recover cleanly on the next Lua tick
        session.status_file.write_text('{"in_combat": true, "zone": "Level_End', encoding="utf-8")
        session.clock.advance(2.6)
        state_corrupt = session.orchestrator.step_update()
        assert state_corrupt is not None
        assert state_corrupt.is_starting is False
        session.drain_activities()

        session.send_cmd("explore_tick")
        state_recovered = session.orchestrator.step_update()
        assert state_recovered is not None
        assert state_recovered.is_starting is False
        assert state_recovered.in_combat is True
        assert state_recovered.tower_stage_trial == (11, 2)
        activities_recovered = session.drain_activities()
        assert len(activities_recovered) == 1
        assert "Stage 11, Trial 2" in str(activities_recovered[0]["state"])

        # 7. Return to Main Menu via RegisterLoadMapPostHook forces in_combat=False
        #    and clears checkpoint in GameDetector; main.lua's load_map_hook retains
        #    current_enemy_name until the next LoopAsync tick sees empty Enemies.
        session.send_cmd("change_map_menu")
        state_menu = session.orchestrator.step_update()
        assert state_menu is not None
        assert state_menu.is_starting is False
        assert state_menu.in_combat is False
        assert state_menu.checkpoint_name == ""
        activities_menu = session.drain_activities()
        assert len(activities_menu) == 1
        assert activities_menu[0]["state"] == "Title Screen"

        # Next LoopAsync tick observes sim.enemies == {} and clears enemy_name in main.lua
        session.send_cmd("leave_combat")
        state_menu_cleared = session.orchestrator.step_update()
        assert state_menu_cleared is not None
        assert state_menu_cleared.in_combat is False
        assert state_menu_cleared.enemy_name == ""
        assert state_menu_cleared.checkpoint_name == ""

        session.quit()
