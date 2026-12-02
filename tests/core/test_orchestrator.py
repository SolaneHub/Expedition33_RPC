"""Unit tests for AppOrchestrator coordination of telemetry, presence, updates, and OS state."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from tests.harness import (
    DiscordPipeSimulator,
    FakeBridgeInstaller,
    FakeProcess,
    FakeStartupService,
    FakeUpdater,
)
from tests.harness.game_session import GameSessionSimulator

from expedition33_rpc.core.orchestrator import (
    AppOrchestrator,
    OrchestratorStatus,
)
from expedition33_rpc.core.settings import SettingsService
from expedition33_rpc.detection.bridge_provider import BridgeStateProvider
from expedition33_rpc.detection.detector import GameDetector, GameState
from expedition33_rpc.integrations.discord_rpc import DiscordIPCClient, DiscordRPCManager
from expedition33_rpc.integrations.updater import UpdateInfo, UpdateState


def _make_connected_rpc(
    pipe: DiscordPipeSimulator | None = None,
) -> tuple[DiscordRPCManager, DiscordPipeSimulator]:
    """Helper to instantiate a real DiscordRPCManager backed by DiscordPipeSimulator."""
    sim_pipe = pipe or DiscordPipeSimulator(auto_respond_set_activity=True)
    client = DiscordIPCClient(client_id="test_client", transport=sim_pipe)
    rpc = DiscordRPCManager(client=client)
    rpc.connect()
    sim_pipe.outgoing_bytes.clear()
    return rpc, sim_pipe


def _make_detector_with_procs(
    procs: list[FakeProcess],
    bridge_provider: BridgeStateProvider | None = None,
) -> GameDetector:
    """Helper to instantiate a real GameDetector scanning specified FakeProcess list."""
    return GameDetector(
        bridge_provider=bridge_provider,
        process_scanner=lambda: procs,
        save_reader=None,
    )


@pytest.mark.unit
def test_orchestrator_initialization_defaults(tmp_path: Path) -> None:
    pipe = DiscordPipeSimulator()
    client = DiscordIPCClient(client_id="test", transport=pipe)
    rpc = DiscordRPCManager(client=client)
    settings = SettingsService(path=tmp_path / "settings.json")
    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        settings_service=settings,
        auto_install_bridge=False,
        sync_startup=False,
    )
    assert orchestrator.running is False
    assert isinstance(orchestrator.current_state, GameState)
    assert orchestrator.current_state.is_running is False


@pytest.mark.unit
def test_orchestrator_sync_startup_on_init() -> None:
    fake_startup = FakeStartupService(enabled=False)
    orchestrator = AppOrchestrator(
        startup_service=fake_startup,
        sync_startup=True,
    )
    assert orchestrator.sync_startup is True
    assert fake_startup.synced is True


@pytest.mark.unit
def test_orchestrator_step_update_coordinates_subsystems(tmp_path: Path) -> None:
    pipe = DiscordPipeSimulator(auto_respond_set_activity=True)
    client = DiscordIPCClient(client_id="123456", transport=pipe)
    rpc = DiscordRPCManager(client=client)
    assert rpc.connect() is True
    pipe.outgoing_bytes.clear()

    settings = SettingsService(path=tmp_path / "settings.json")
    state_changed_events: list[tuple[GameState, bool]] = []

    with GameSessionSimulator(base_dir=tmp_path) as session:
        session.start_game(pid=1234).enter_zone("Level_Main_OldLumiere")
        orchestrator = AppOrchestrator(
            detector=session.detector,
            rpc_manager=rpc,
            settings_service=settings,
            auto_install_bridge=False,
            sync_startup=False,
        )
        orchestrator.subscribe_state_change(lambda st, sp: state_changed_events.append((st, sp)))

        result = orchestrator.step_update()

        assert result is not None
        assert result.is_running is True
        assert result.zone_name == "Old Lumière"

        # Assert frame emitted on mock Discord channel via wire protocol
        assert 1 in pipe.sent_opcodes
        frame = pipe.pop_last_frame_payload()
        assert frame is not None
        assert frame["cmd"] == "SET_ACTIVITY"
        assert frame["args"]["pid"] == 1234
        assert "Old Lumière" in frame["args"]["activity"]["state"]
        assert frame["args"]["activity"]["details"] == "Exploring"

        # Assert external subscriber notification
        assert len(state_changed_events) == 1
        assert state_changed_events[0][0].zone_name == "Old Lumière"
        assert state_changed_events[0][1] is False


@pytest.mark.unit
def test_orchestrator_subscribe_state_change_and_unsubscribe(tmp_path: Path) -> None:
    settings = SettingsService(path=tmp_path / "settings.json")
    rpc, _ = _make_connected_rpc()

    with GameSessionSimulator(base_dir=tmp_path) as session:
        session.start_game(pid=5555).enter_zone("Level_Main_OldLumiere")
        orchestrator = AppOrchestrator(
            detector=session.detector,
            rpc_manager=rpc,
            settings_service=settings,
            auto_install_bridge=False,
            sync_startup=False,
        )

        received_events: list[tuple[GameState, bool]] = []

        def callback(state: GameState, anti_spoiler: bool) -> None:
            received_events.append((state, anti_spoiler))

        unsubscribe = orchestrator.subscribe_state_change(callback)

        # 1. First step: callback receives state
        result = orchestrator.step_update()
        assert result is not None
        assert len(received_events) == 1
        assert received_events[0][0].process_pid == 5555

        # 2. Unsubscribe: callback should not be invoked on subsequent steps
        unsubscribe()
        orchestrator.step_update()
        assert len(received_events) == 1


@pytest.mark.unit
def test_orchestrator_step_update_error_resilience() -> None:
    class FailingProvider(BridgeStateProvider):
        def read_game_data(self, min_valid_timestamp: float | None = None) -> None:
            del min_valid_timestamp
            raise RuntimeError("Telemetry failure")

    detector = GameDetector(
        bridge_provider=FailingProvider(),
        process_scanner=lambda: [
            FakeProcess(
                pid=1111,
                name="sandfall-win64-shipping.exe",
                is_running=True,
                create_time=1000.0,
            )
        ],
    )
    rpc, _ = _make_connected_rpc()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        auto_install_bridge=False,
        sync_startup=False,
    )

    result = orchestrator.step_update()
    assert result is None


@pytest.mark.integration
def test_orchestrator_lifecycle_start_stop() -> None:
    rpc, _ = _make_connected_rpc()
    assert rpc.is_connected is True

    fake_updater = FakeUpdater()
    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        updater=fake_updater,
        auto_install_bridge=False,
        sync_startup=False,
        polling_interval=0.01,
    )

    orchestrator.start()
    assert orchestrator.running is True
    assert orchestrator.worker_thread is not None
    assert len(fake_updater.check_in_background_calls) == 1

    # Starting again is idempotent
    orchestrator.start()

    orchestrator.stop()
    assert orchestrator.running is False
    if orchestrator.worker_thread is not None:
        orchestrator.worker_thread.join(timeout=1.0)
        assert not orchestrator.worker_thread.is_alive()
    assert rpc.is_connected is False


@pytest.mark.unit
def test_orchestrator_auto_install_bridge_on_process_detection() -> None:
    procs = [
        FakeProcess(
            pid=1234,
            name="sandfall-win64-shipping.exe",
            is_running=True,
            exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
        )
    ]
    detector = _make_detector_with_procs(procs)
    rpc, _ = _make_connected_rpc()
    fake_installer = FakeBridgeInstaller(installed=False)

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        bridge_installer=fake_installer,
        auto_install_bridge=True,
        sync_startup=False,
    )
    # Bridge is not installed prior to game detection event
    assert fake_installer.installed is False
    assert orchestrator.is_bridge_installed() is False

    install_done = threading.Event()
    orig_install = fake_installer.install_bridge

    def _install_with_event(win64_dir: Path | str | None = None) -> tuple[bool, str]:
        try:
            return orig_install(win64_dir)
        finally:
            install_done.set()

    fake_installer.install_bridge = _install_with_event

    # Process detection event triggers auto installation
    orchestrator.step_update()
    assert install_done.wait(timeout=2.0)
    assert fake_installer.installed is True
    assert orchestrator.is_bridge_installed() is True
    orchestrator.stop()


@pytest.mark.unit
def test_orchestrator_event_driven_bridge_check_eliminates_parasitic_io() -> None:
    """Verifies that bridge check runs on initial process detection and NOT on subsequent ticks (no parasitic I/O)."""
    procs = [
        FakeProcess(
            pid=4242,
            name="sandfall-win64-shipping.exe",
            is_running=True,
            create_time=1000.0,
            exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
        )
    ]
    detector = _make_detector_with_procs(procs)
    rpc, _ = _make_connected_rpc()
    fake_installer = FakeBridgeInstaller(installed=False)

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        bridge_installer=fake_installer,
        auto_install_bridge=True,
        sync_startup=False,
    )

    install_done = threading.Event()
    orig_install = fake_installer.install_bridge

    def _install_with_event(win64_dir: Path | str | None = None) -> tuple[bool, str]:
        try:
            return orig_install(win64_dir)
        finally:
            install_done.set()

    fake_installer.install_bridge = _install_with_event

    # Tick 1: First time PID 4242 detected -> triggers check and auto installation
    orchestrator.step_update()
    assert install_done.wait(timeout=2.0)
    assert fake_installer.installed is True
    assert orchestrator.is_bridge_installed() is True
    assert fake_installer.install_call_count == 1

    # Ticks 2..10: Same PID 4242 is running -> cached state in-memory without probing
    fake_installer.installed = False
    for _ in range(9):
        st = orchestrator.step_update()
        assert st is not None
        assert st.is_running is True

    assert orchestrator.is_bridge_installed() is True
    assert fake_installer.install_call_count == 1
    orchestrator.stop()


@pytest.mark.unit
def test_orchestrator_event_driven_bridge_check_triggers_on_process_restart() -> None:
    """Verifies that bridge check re-triggers when game process stops and restarts, or when PID/start_time changes."""
    active_procs: list[FakeProcess] = []
    detector = GameDetector(
        bridge_provider=None,
        process_scanner=lambda: active_procs,
        save_reader=None,
    )
    rpc, _ = _make_connected_rpc()
    fake_installer = FakeBridgeInstaller(installed=True)

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        bridge_installer=fake_installer,
        auto_install_bridge=False,
        sync_startup=False,
    )

    # 1. Process 1001 detected
    proc_1001 = FakeProcess(
        pid=1001,
        name="sandfall-win64-shipping.exe",
        is_running=True,
        create_time=500.0,
        exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
    )
    active_procs.append(proc_1001)
    orchestrator.step_update()
    assert orchestrator.is_bridge_installed() is True

    # 2. Same process running -> cached in-memory without disk probe
    fake_installer.installed = False
    orchestrator.step_update()
    assert orchestrator.is_bridge_installed() is True

    # 3. Game closes
    active_procs.clear()
    orchestrator.step_update()

    # 4. Game restarts with new PID 2002 -> re-checks observable status
    proc_2002 = FakeProcess(
        pid=2002,
        name="sandfall-win64-shipping.exe",
        is_running=True,
        create_time=600.0,
        exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
    )
    active_procs.append(proc_2002)
    orchestrator.step_update()
    assert orchestrator.is_bridge_installed() is False

    # 5. Fast restart: PID reused but process_create_time changed without intermediate stopped tick -> re-checks
    fake_installer.installed = True
    proc_2002_restarted = FakeProcess(
        pid=2002,
        name="sandfall-win64-shipping.exe",
        is_running=True,
        create_time=700.0,
        exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
    )
    active_procs[0] = proc_2002_restarted
    orchestrator.step_update()
    assert orchestrator.is_bridge_installed() is True


@pytest.mark.unit
def test_orchestrator_eliminates_parasitic_io_on_gameplay_timer_transitions(tmp_path: Path) -> None:
    """Anti-regression test: verifies that gameplay zone/combat transitions changing state.start_time

    do NOT re-trigger bridge installation or filesystem checks. Bridge check runs exactly once per process.
    """
    rpc, _ = _make_connected_rpc()
    fake_installer = FakeBridgeInstaller(installed=False, install_success=True)

    with GameSessionSimulator(base_dir=tmp_path) as session:
        session.start_game(pid=4242).enter_zone("Ancient Sanctuary")

        orchestrator = AppOrchestrator(
            detector=session.detector,
            rpc_manager=rpc,
            bridge_installer=fake_installer,
            auto_install_bridge=True,
            sync_startup=False,
        )

        install_done = threading.Event()
        orig_install = fake_installer.install_bridge

        def _install_with_event(win64_dir: Path | str | None = None) -> tuple[bool, str]:
            try:
                return orig_install(win64_dir)
            finally:
                install_done.set()

        fake_installer.install_bridge = _install_with_event

        # 1. Game launches: PID=4242 (exploration) -> triggers installation
        orchestrator.step_update()
        assert install_done.wait(timeout=2.0)
        assert fake_installer.install_call_count == 1
        assert orchestrator.is_bridge_installed() is True

        # 2. Zone transition: start_time resets, PID unchanged
        session.enter_zone("Crimson Forest")
        orchestrator.step_update()
        assert fake_installer.install_call_count == 1

        # 3. Enter combat: start_time resets
        session.trigger_combat("Duollistes")
        orchestrator.step_update()
        assert fake_installer.install_call_count == 1

        # 4. Exit combat: start_time adjusted
        session.leave_combat()
        orchestrator.step_update()
        assert fake_installer.install_call_count == 1

        orchestrator.stop()


@pytest.mark.unit
def test_orchestrator_step_update_respects_cooldown_before_bridge_check() -> None:
    """Verifies that bridge check is NOT attempted on every tick when cooldown is active."""
    current_time = 1000.0

    active_procs = [
        FakeProcess(
            pid=1234,
            name="sandfall-win64-shipping.exe",
            is_running=True,
            exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
        )
    ]
    detector = _make_detector_with_procs(active_procs)
    rpc, _ = _make_connected_rpc()

    fake_installer = FakeBridgeInstaller(
        installed=False, install_success=False, install_msg="Failed install"
    )

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        bridge_installer=fake_installer,
        auto_install_bridge=True,
        sync_startup=False,
        monotonic_provider=lambda: current_time,
    )

    install_done = threading.Event()
    orig_install = fake_installer.install_bridge

    def _install_with_event(win64_dir: Path | str | None = None) -> tuple[bool, str]:
        try:
            return orig_install(win64_dir)
        finally:
            install_done.set()

    fake_installer.install_bridge = _install_with_event

    # First attempt fails at t = 1000.0, backoff cooldown activated
    orchestrator.step_update()
    assert install_done.wait(timeout=2.0)
    if orchestrator._bridge_install_thread is not None:
        orchestrator._bridge_install_thread.join(timeout=2.0)
    assert orchestrator.is_bridge_installed() is False
    assert fake_installer.install_call_count == 1

    # Second tick with new process at t = 1010.0 (within cooldown 30.0s)
    install_done.clear()
    current_time = 1010.0
    fake_installer.install_success = True
    fake_installer.install_msg = "Installed"
    active_procs[0] = FakeProcess(
        pid=5678,
        name="sandfall-win64-shipping.exe",
        is_running=True,
        exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
    )
    orchestrator.step_update()
    if orchestrator._bridge_install_thread is not None:
        orchestrator._bridge_install_thread.join(timeout=2.0)
    # Throttled by cooldown - install is NOT re-attempted, call count remains 1
    assert not install_done.is_set()
    assert orchestrator.is_bridge_installed() is False
    assert fake_installer.install_call_count == 1

    # Third tick after cooldown expires at t = 1035.0 (35s > 30s)
    current_time = 1035.0
    active_procs[0] = FakeProcess(
        pid=9999,
        name="sandfall-win64-shipping.exe",
        is_running=True,
        exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
    )
    orchestrator.step_update()
    assert install_done.wait(timeout=2.0)
    # Now allowed - installation succeeds and status reflects True
    assert orchestrator.is_bridge_installed() is True
    assert fake_installer.install_call_count == 2
    orchestrator.stop()


@pytest.mark.unit
def test_orchestrator_bridge_auto_install_deterministic_cooldown() -> None:
    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    fake_installer = FakeBridgeInstaller(
        installed=False,
        install_success=False,
        install_msg="Permission denied: access denied to Program Files",
    )

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        bridge_installer=fake_installer,
        auto_install_bridge=False,
        sync_startup=False,
    )

    # 1. First attempt fails at t = 1000.0
    res1 = orchestrator.check_and_auto_install_bridge(now_monotonic=1000.0)
    assert res1 is False
    assert fake_installer.installed is False
    assert orchestrator.is_bridge_installed() is False
    assert fake_installer.install_call_count == 1

    # 2. Immediate next attempt at t = 1002.0 (2 seconds later)
    # Should be throttled by deterministic cooldown (30s)
    res2 = orchestrator.check_and_auto_install_bridge(now_monotonic=1002.0)
    assert res2 is False
    assert fake_installer.install_call_count == 1

    # 3. Intermediate attempt at t = 1025.0 (still within cooldown window)
    res_mid = orchestrator.check_and_auto_install_bridge(now_monotonic=1025.0)
    assert res_mid is False
    assert fake_installer.install_call_count == 1

    # 4. Attempt after cooldown expires at t = 1035.0
    fake_installer.install_success = True
    fake_installer.install_msg = "Installed successfully"
    res4 = orchestrator.check_and_auto_install_bridge(now_monotonic=1035.0)
    assert res4 is True
    assert fake_installer.installed is True
    assert orchestrator.is_bridge_installed() is True
    assert fake_installer.install_call_count == 2


@pytest.mark.unit
def test_orchestrator_bridge_auto_install_early_boot_and_preinstalled() -> None:
    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    fake_installer = FakeBridgeInstaller(
        installed=True,
        install_success=True,
        install_msg="Installed",
    )

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        bridge_installer=fake_installer,
        auto_install_bridge=False,
        sync_startup=False,
    )

    # 1. Early monotonic boot timestamp (now_monotonic=0.5) must NOT be throttled by initial cooldown
    res = orchestrator.check_and_auto_install_bridge(now_monotonic=0.5)
    assert res is True
    assert fake_installer.installed is True
    assert orchestrator.is_bridge_installed() is True

    # 2. toggle_bridge uninstalls bridge and is immediately re-togglable without throttling
    toggle_res = orchestrator.toggle_bridge()
    assert toggle_res is False
    assert fake_installer.installed is False
    assert orchestrator.is_bridge_installed() is False

    fake_installer.install_success = True
    toggle_res2 = orchestrator.toggle_bridge()
    assert toggle_res2 is True
    assert fake_installer.installed is True
    assert orchestrator.is_bridge_installed() is True


@pytest.mark.unit
def test_orchestrator_os_status_queries_and_toggles(tmp_path: Path) -> None:
    settings = SettingsService(path=tmp_path / "settings.json")
    rpc, _ = _make_connected_rpc()

    fake_installer = FakeBridgeInstaller(installed=False)
    fake_startup = FakeStartupService(enabled=True)

    orchestrator = AppOrchestrator(
        settings_service=settings,
        rpc_manager=rpc,
        bridge_installer=fake_installer,
        startup_service=fake_startup,
        auto_install_bridge=False,
        sync_startup=False,
    )

    # 1. Bridge
    assert orchestrator.is_bridge_installed() is False
    res1 = orchestrator.toggle_bridge()
    assert res1 is True
    assert fake_installer.installed is True
    assert orchestrator.is_bridge_installed() is True

    res2 = orchestrator.toggle_bridge()
    assert res2 is False
    assert fake_installer.installed is False
    assert orchestrator.is_bridge_installed() is False

    # 2. Startup
    assert orchestrator.is_startup_enabled() is True
    res_startup = orchestrator.toggle_startup()
    assert res_startup is False
    assert fake_startup.enabled is False
    assert orchestrator.is_startup_enabled() is False

    # 3. Anti-Spoiler persisted to disk and invalidating presence
    assert orchestrator.settings_service.is_anti_spoiler_enabled() is False
    res_anti_spoiler = orchestrator.toggle_anti_spoiler()
    assert res_anti_spoiler is True
    assert orchestrator.settings_service.is_anti_spoiler_enabled() is True
    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert saved["anti_spoiler"] is True
    assert rpc.last_update_state is None  # Fingerprint invalidated

    res_off = orchestrator.toggle_anti_spoiler()
    assert res_off is False
    assert orchestrator.settings_service.is_anti_spoiler_enabled() is False
    saved_off = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert saved_off["anti_spoiler"] is False


@pytest.mark.integration
def test_orchestrator_session_simulator_telemetry_flow(tmp_path: Path) -> None:
    """Verifies observable telemetry state propagation and wire-level presence frames using GameSessionSimulator."""
    rpc, pipe = _make_connected_rpc()
    settings = SettingsService(path=tmp_path / "settings.json")

    with GameSessionSimulator(base_dir=tmp_path) as session:
        orchestrator = AppOrchestrator(
            detector=session.detector,
            rpc_manager=rpc,
            settings_service=settings,
            auto_install_bridge=False,
            sync_startup=False,
        )

        observed_states: list[GameState] = []
        orchestrator.subscribe_state_change(lambda st, _spoiler: observed_states.append(st))

        # 1. Game not running
        st1 = orchestrator.step_update()
        assert st1 is not None and st1.is_running is False
        assert len(observed_states) == 1
        assert observed_states[-1].is_running is False
        pipe.outgoing_bytes.clear()

        # 2. Launch game and explore Old Lumiere
        session.start_game(pid=8888).enter_zone("Level_Main_OldLumiere", checkpoint="Entrance")
        st2 = orchestrator.step_update()
        assert st2 is not None and st2.is_running is True
        assert st2.zone_name == "Old Lumière"
        assert st2.checkpoint_name == "Entrance"
        assert len(observed_states) == 2

        frame_explore = pipe.pop_last_frame_payload()
        assert frame_explore is not None
        assert frame_explore["cmd"] == "SET_ACTIVITY"
        assert frame_explore["args"]["pid"] == 8888
        assert frame_explore["args"]["activity"]["details"] == "Exploring"
        assert "Old Lumière" in frame_explore["args"]["activity"]["state"]

        # 3. Trigger combat
        session.trigger_combat("Duollistes")
        st3 = orchestrator.step_update()
        assert st3 is not None and st3.in_combat is True
        assert st3.enemy_name == "Duollistes"
        assert len(observed_states) == 3

        frame_combat = pipe.pop_last_frame_payload()
        assert frame_combat is not None
        assert frame_combat["args"]["activity"]["details"] == "Fighting: Duollistes"

        # 4. Leave combat
        session.leave_combat()
        st4 = orchestrator.step_update()
        assert st4 is not None and st4.in_combat is False

        frame_peace = pipe.pop_last_frame_payload()
        assert frame_peace is not None
        assert frame_peace["args"]["activity"]["details"] == "Exploring"

        # 5. Stop game
        session.stop_game()
        st5 = orchestrator.step_update()
        assert st5 is not None and st5.is_running is False

        frame_stopped = pipe.pop_last_frame_payload()
        assert frame_stopped is not None
        assert frame_stopped["args"]["activity"] is None


@pytest.mark.unit
def test_orchestrator_update_notification_callback() -> None:
    update_notifications: list[UpdateInfo] = []

    def on_update(info: UpdateInfo) -> None:
        update_notifications.append(info)

    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        on_update_available=on_update,
        auto_install_bridge=False,
        sync_startup=False,
    )

    sample_info = UpdateInfo(
        tag_name="v1.7.0",
        version_tuple=(1, 7, 0),
        html_url="https://github.com/...",
    )

    orchestrator.on_update_check_complete(sample_info)
    assert len(update_notifications) == 1
    assert update_notifications[0].tag_name == "v1.7.0"

    # None update does not invoke callback
    orchestrator.on_update_check_complete(None)
    assert len(update_notifications) == 1


@pytest.mark.unit
def test_orchestrator_callbacks_dispatch(tmp_path: Path) -> None:
    """Verifies that direct callbacks are invoked upon state change and update events."""
    rpc, pipe = _make_connected_rpc()

    with GameSessionSimulator(base_dir=tmp_path) as session:
        session.start_game().enter_zone("Level_Main_OldLumiere")
        orchestrator = AppOrchestrator(
            detector=session.detector,
            rpc_manager=rpc,
            auto_install_bridge=False,
            sync_startup=False,
        )

        state_calls: list[tuple[GameState, bool]] = []
        update_calls: list[UpdateInfo] = []

        orchestrator.subscribe_state_change(lambda st, sp: state_calls.append((st, sp)))
        orchestrator.subscribe_update_available(lambda info: update_calls.append(info))

        st = orchestrator.step_update()
        assert st is not None
        assert len(state_calls) == 1
        assert state_calls[0][0].zone_name == "Old Lumière"

        sample_info = UpdateInfo(tag_name="v2.0.0", version_tuple=(2, 0, 0), html_url="")
        orchestrator.on_update_check_complete(sample_info)
        assert len(update_calls) == 1
        assert update_calls[0].tag_name == "v2.0.0"


@pytest.mark.unit
def test_orchestrator_facade_methods(tmp_path: Path) -> None:
    """Verifies that AppOrchestrator exposes Demeter-compliant facade queries and actions."""
    rpc, _ = _make_connected_rpc()
    settings = SettingsService(path=tmp_path / "settings.json")
    settings.set_anti_spoiler_enabled(True)

    fake_updater = FakeUpdater(
        state=UpdateState.AVAILABLE,
        status_text="Update: Available (v2.0.0)",
    )

    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        settings_service=settings,
        updater=fake_updater,
        auto_install_bridge=False,
        sync_startup=False,
    )

    # 1. State queries
    assert orchestrator.rpc_manager.is_connected is True
    assert orchestrator.settings_service.is_anti_spoiler_enabled() is True
    assert orchestrator.updater.get_status_text() == "Update: Available (v2.0.0)"
    assert orchestrator.updater.state == UpdateState.AVAILABLE

    # 2. Update action when AVAILABLE
    orchestrator.trigger_update_action()
    assert fake_updater.open_release_page_called is True
    assert len(fake_updater.check_in_background_calls) == 0

    # 3. Update action when UP_TO_DATE
    fake_updater.open_release_page_called = False
    fake_updater.state = UpdateState.UP_TO_DATE
    assert orchestrator.updater.state != UpdateState.AVAILABLE
    orchestrator.trigger_update_action()
    assert fake_updater.open_release_page_called is False
    assert len(fake_updater.check_in_background_calls) == 1
    delay, callback = fake_updater.check_in_background_calls[0]
    assert delay == 0.0
    assert callback == orchestrator.on_update_check_complete


@pytest.mark.unit
def test_orchestrator_install_bridge_to_success(tmp_path: Path) -> None:
    """Verifies that install_bridge_to updates internal state on successful installation."""
    target_folder = tmp_path / "game_win64"
    target_folder.mkdir()

    fake_installer = FakeBridgeInstaller(
        installed=False, install_success=True, install_msg=f"Installed to {target_folder}"
    )
    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        bridge_installer=fake_installer,
        auto_install_bridge=False,
        sync_startup=False,
    )

    # Test with Path
    success, msg = orchestrator.install_bridge_to(target_folder)

    assert success is True
    assert "Installed to" in msg
    assert orchestrator.is_bridge_installed() is True

    # Test with string path as well
    success_str, msg_str = orchestrator.install_bridge_to(str(target_folder))
    assert success_str is True
    assert "Installed to" in msg_str


@pytest.mark.unit
def test_orchestrator_install_bridge_to_failure(tmp_path: Path) -> None:
    """Verifies that install_bridge_to leaves bridge flags False when installation fails."""
    target_folder = tmp_path / "game_win64"

    fake_installer = FakeBridgeInstaller(
        installed=False, install_success=False, install_msg="Permission denied"
    )
    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        bridge_installer=fake_installer,
        auto_install_bridge=False,
        sync_startup=False,
    )

    success, msg = orchestrator.install_bridge_to(target_folder)

    assert success is False
    assert msg == "Permission denied"
    assert orchestrator.is_bridge_installed() is False


@pytest.mark.unit
def test_orchestrator_install_bridge_to_exception(tmp_path: Path) -> None:
    """Verifies that install_bridge_to catches unexpected installer exceptions cleanly without raising."""
    target_folder = tmp_path / "game_win64"

    fake_installer = FakeBridgeInstaller(
        installed=False, raise_on_install=OSError("Access is denied or disk is full")
    )
    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        bridge_installer=fake_installer,
        auto_install_bridge=False,
        sync_startup=False,
    )

    success, msg = orchestrator.install_bridge_to(target_folder)

    assert success is False
    assert "Access is denied or disk is full" in msg
    assert orchestrator.is_bridge_installed() is False


@pytest.mark.unit
def test_orchestrator_update_available_callback() -> None:
    """Verifies that on_update_available callback receives update notifications."""
    received_updates: list[UpdateInfo] = []

    def callback(info: UpdateInfo) -> None:
        received_updates.append(info)

    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        auto_install_bridge=False,
        sync_startup=False,
    )
    unsub = orchestrator.subscribe_update_available(callback)

    # Calling with None should be a safe no-op
    orchestrator.on_update_check_complete(None)
    assert len(received_updates) == 0

    update_v1 = UpdateInfo(tag_name="v1.0.0", version_tuple=(1, 0, 0), html_url="https://...")
    orchestrator.on_update_check_complete(update_v1)

    assert len(received_updates) == 1
    assert received_updates[0].tag_name == "v1.0.0"

    # Unsubscribing stops notifications
    unsub()

    update_v2 = UpdateInfo(tag_name="v2.0.0", version_tuple=(2, 0, 0), html_url="https://...")
    orchestrator.on_update_check_complete(update_v2)

    assert len(received_updates) == 1


@pytest.mark.unit
def test_orchestrator_update_available_error_resilience() -> None:
    """Verifies unhandled exceptions in on_update_available callback are handled safely."""
    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        auto_install_bridge=False,
        sync_startup=False,
    )

    def failing_cb(info: UpdateInfo) -> None:
        del info
        raise RuntimeError("Subscriber explosion")

    orchestrator.subscribe_update_available(failing_cb)

    update_v1 = UpdateInfo(tag_name="v1.0.0", version_tuple=(1, 0, 0), html_url="https://...")
    # Does not raise even if callback fails
    orchestrator.on_update_check_complete(update_v1)


@pytest.mark.unit
def test_orchestrator_subscribe_update_available() -> None:
    """Verifies that subscribe_update_available registers listeners and unsubscribe works."""
    received_updates: list[UpdateInfo] = []
    subscriber_updates: list[UpdateInfo] = []

    def legacy_cb(info: UpdateInfo) -> None:
        received_updates.append(info)

    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        on_update_available=legacy_cb,
        auto_install_bridge=False,
        sync_startup=False,
    )

    def sub_cb(info: UpdateInfo) -> None:
        subscriber_updates.append(info)

    def failing_sub(info: UpdateInfo) -> None:
        del info
        raise RuntimeError("Failing sub")

    unsub = orchestrator.subscribe_update_available(sub_cb)
    orchestrator.subscribe_update_available(failing_sub)

    update_v1 = UpdateInfo(tag_name="v1.0.0", version_tuple=(1, 0, 0), html_url="https://...")
    orchestrator.on_update_check_complete(update_v1)

    assert len(received_updates) == 1
    assert len(subscriber_updates) == 1
    assert subscriber_updates[0] == update_v1

    # Unsubscribe sub_cb
    unsub()
    update_v2 = UpdateInfo(tag_name="v2.0.0", version_tuple=(2, 0, 0), html_url="https://...")
    orchestrator.on_update_check_complete(update_v2)

    assert len(received_updates) == 2
    assert len(subscriber_updates) == 1


@pytest.mark.unit
def test_orchestrator_state_change_callback_error_resilience() -> None:
    """Verifies that an unhandled exception in state change callback does not crash step_update."""
    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    def exploding_callback(state: GameState, anti_spoiler: bool) -> None:
        del state, anti_spoiler
        raise RuntimeError("Callback crashed")

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        auto_install_bridge=False,
        sync_startup=False,
    )
    orchestrator.subscribe_state_change(exploding_callback)

    # step_update must handle the callback exception gracefully and return the valid state
    st = orchestrator.step_update()
    assert st is not None
    assert st.is_running is False


@pytest.mark.unit
def test_orchestrator_status_snapshot() -> None:
    """Verifies get_status_snapshot black-box inspection of subsystem states."""
    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        auto_install_bridge=False,
        sync_startup=False,
    )

    snapshot = orchestrator.get_status_snapshot()
    assert isinstance(snapshot, OrchestratorStatus)
    assert snapshot.running is False
    assert snapshot.rpc_connected is True
    assert snapshot.anti_spoiler is False
    assert isinstance(snapshot.game_state, GameState)
    assert hasattr(snapshot, "bridge_installed")
    assert hasattr(snapshot, "startup_enabled")
    assert hasattr(snapshot, "update_available")
    assert hasattr(snapshot, "updater_status")


@pytest.mark.integration
def test_orchestrator_run_loop_adaptive_idle_backoff() -> None:
    """Verifies that orchestrator uses idle_polling_interval when game is idle and polling_interval when running."""
    active_procs: list[FakeProcess] = []
    detector = GameDetector(
        bridge_provider=None,
        process_scanner=lambda: active_procs,
        save_reader=None,
    )
    rpc, _ = _make_connected_rpc()

    # 1. Idle state: game is not running
    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        polling_interval=2.0,
        idle_polling_interval=7.0,
        auto_install_bridge=False,
        sync_startup=False,
    )

    orchestrator.step_update()
    assert orchestrator.current_polling_interval == 7.0

    # 2. Active state: game is running with PID
    active_procs.append(
        FakeProcess(
            pid=9999,
            name="sandfall-win64-shipping.exe",
            is_running=True,
            exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
        )
    )
    orchestrator.step_update()
    assert orchestrator.current_polling_interval == 2.0


@pytest.mark.unit
def test_orchestrator_async_bridge_install_spawns_daemon_thread_and_prevents_concurrency() -> None:
    """Verifies that auto-install runs asynchronously in a daemon thread and does not spawn concurrent threads."""
    started_event = threading.Event()
    continue_event = threading.Event()

    class BlockingInstaller(FakeBridgeInstaller):
        def install_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            self.install_call_count += 1
            started_event.set()
            continue_event.wait(timeout=2.0)
            self.installed = True
            return True, "Installed asynchronously"

    procs = [
        FakeProcess(
            pid=5555,
            name="sandfall-win64-shipping.exe",
            is_running=True,
            exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
        )
    ]
    detector = _make_detector_with_procs(procs)
    rpc, _ = _make_connected_rpc()
    installer = BlockingInstaller(installed=False)

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        bridge_installer=installer,
        auto_install_bridge=True,
        sync_startup=False,
    )

    # 1. Trigger process detection: must return immediately without blocking
    start_time = time.perf_counter()
    res = orchestrator.step_update()
    step_duration = time.perf_counter() - start_time

    assert res is not None
    assert step_duration < 0.1
    assert started_event.wait(timeout=1.0) is True

    # 2. Re-trigger process detection while installation is still in progress:
    # should NOT spawn an additional thread or invoke install_bridge again
    orchestrator.step_update()
    assert installer.install_call_count == 1

    # 3. Release blocking installer and stop orchestrator cleanly
    continue_event.set()
    orchestrator.stop()

    assert orchestrator.is_bridge_installed() is True
    assert installer.install_call_count == 1


@pytest.mark.unit
def test_orchestrator_async_bridge_install_catches_exception_safely() -> None:
    """Verifies that an unexpected exception in check_and_auto_install_bridge does not crash the process."""
    procs = [
        FakeProcess(
            pid=7777,
            name="sandfall-win64-shipping.exe",
            is_running=True,
            exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
        )
    ]
    detector = _make_detector_with_procs(procs)
    rpc, _ = _make_connected_rpc()
    fake_installer = FakeBridgeInstaller(
        installed=False, raise_on_install=RuntimeError("Simulated disk failure")
    )

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        bridge_installer=fake_installer,
        auto_install_bridge=True,
        sync_startup=False,
    )

    res = orchestrator.step_update()
    assert res is not None
    orchestrator.stop()
    assert orchestrator.is_bridge_installed() is False


@pytest.mark.unit
def test_orchestrator_stop_waits_for_bridge_install_thread() -> None:
    """Verifies that orchestrator.stop() waits for the active bridge install worker thread to finish."""

    class SlowInstaller(FakeBridgeInstaller):
        def __init__(self) -> None:
            super().__init__(installed=False)
            self.started = threading.Event()
            self.finished = False

        def install_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            self.started.set()
            self.finished = True
            return super().install_bridge(win64_dir)

    procs = [
        FakeProcess(
            pid=8888,
            name="sandfall-win64-shipping.exe",
            is_running=True,
            exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
        )
    ]
    detector = _make_detector_with_procs(procs)
    rpc, _ = _make_connected_rpc()
    fake_installer = SlowInstaller()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        bridge_installer=fake_installer,
        auto_install_bridge=True,
        sync_startup=False,
    )

    orchestrator.step_update()
    assert fake_installer.started.wait(timeout=2.0)

    orchestrator.stop()
    assert fake_installer.finished is True


@pytest.mark.integration
def test_orchestrator_step_with_real_detector(tmp_path: Path) -> None:
    """Verifies that orchestrator functions end-to-end with a real GameDetector instance."""
    real_detector = GameDetector(
        bridge_provider=None,
        process_scanner=lambda: [],
        save_reader=None,
    )
    rpc, _ = _make_connected_rpc()
    settings = SettingsService(path=tmp_path / "settings.json")
    fake_installer = FakeBridgeInstaller(installed=False)

    orchestrator = AppOrchestrator(
        detector=real_detector,
        rpc_manager=rpc,
        settings_service=settings,
        bridge_installer=fake_installer,
        auto_install_bridge=False,
        sync_startup=False,
    )

    state = orchestrator.step_update()
    assert state is not None
    assert isinstance(state, GameState)
    assert state.is_running is False
    assert orchestrator.current_state == state


@pytest.mark.unit
def test_orchestrator_subscribe_state_change_lifecycle() -> None:
    """Verifies that state change subscribers receive updates and unsubscription works cleanly."""
    calls: list[GameState] = []

    def callback(state: GameState, _spoiler: bool) -> None:
        calls.append(state)

    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        auto_install_bridge=False,
        sync_startup=False,
    )

    unsub = orchestrator.subscribe_state_change(callback)
    orchestrator.step_update()
    assert len(calls) == 1

    # Unsubscribe stops further dispatches
    unsub()
    orchestrator.step_update()
    assert len(calls) == 1


@pytest.mark.unit
def test_orchestrator_subscribe_state_change_duplicate_prevention() -> None:
    """Verifies that subscribing the same callable multiple times only invokes it once per tick."""
    calls: list[GameState] = []

    def callback(state: GameState, _spoiler: bool) -> None:
        calls.append(state)

    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        auto_install_bridge=False,
        sync_startup=False,
    )

    orchestrator.subscribe_state_change(callback)
    orchestrator.subscribe_state_change(callback)

    orchestrator.step_update()
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# Stress & Lifecycle Callback Decoupling Tests
# ---------------------------------------------------------------------------


def _create_test_orchestrator(
    on_state_change: Callable[[GameState, bool], None] | None = None,
    on_update_available: Callable[[UpdateInfo], None] | None = None,
) -> tuple[AppOrchestrator, GameDetector]:
    procs = [
        FakeProcess(
            pid=1234,
            name="sandfall-win64-shipping.exe",
            is_running=True,
            exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
        )
    ]
    detector = _make_detector_with_procs(procs)
    rpc, _ = _make_connected_rpc()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        on_state_change=on_state_change,
        on_update_available=on_update_available,
        auto_install_bridge=False,
        sync_startup=False,
    )
    return orchestrator, detector


@pytest.mark.unit
def test_orchestrator_subscribe_state_change_multiple_subscribers() -> None:
    """Registers multiple distinct subscribers and verifies independent notification and unsubscription."""
    call_counts: dict[str, int] = {f"cb_{i}": 0 for i in range(5)}
    unsub_fns: dict[str, Callable[[], None]] = {}

    def make_cb(name: str) -> Callable[[GameState, bool], None]:
        def _cb(state: GameState, _spoiler: bool) -> None:
            del state, _spoiler
            call_counts[name] += 1

        return _cb

    orchestrator, _ = _create_test_orchestrator()

    for i in range(5):
        cb_name = f"cb_{i}"
        unsub_fns[cb_name] = orchestrator.subscribe_state_change(make_cb(cb_name))

    orchestrator.step_update()
    for i in range(5):
        assert call_counts[f"cb_{i}"] == 1

    # Unsubscribe cb_0
    unsub_fns["cb_0"]()
    orchestrator.step_update()

    assert call_counts["cb_0"] == 1
    for i in range(1, 5):
        assert call_counts[f"cb_{i}"] == 2


@pytest.mark.unit
def test_orchestrator_update_available_duplicate_and_unsubscription() -> None:
    """Verifies that subscribing the same update listener twice only invokes it once, and unsubscription works."""
    calls: list[str] = []

    def listener(info: UpdateInfo) -> None:
        calls.append(info.tag_name)

    orchestrator, _ = _create_test_orchestrator()
    unsub1 = orchestrator.subscribe_update_available(listener)
    orchestrator.subscribe_update_available(listener)

    sample_info = UpdateInfo(tag_name="v3.1.0", version_tuple=(3, 1, 0), html_url="")
    orchestrator.on_update_check_complete(sample_info)
    assert calls == ["v3.1.0"]

    unsub1()
    orchestrator.on_update_check_complete(sample_info)
    assert calls == ["v3.1.0"]


@pytest.mark.unit
def test_orchestrator_subscriber_exception_does_not_break_other_subscribers_or_direct_slot() -> (
    None
):
    """Verifies that an unhandled exception in one subscriber does NOT prevent

    other subscribers or on_state_change from being notified.
    """
    received: list[str] = []

    def crashing_sub(state: GameState, _spoiler: bool) -> None:
        del state, _spoiler
        raise RuntimeError("Subscriber crashed intentionally")

    def healthy_sub(state: GameState, _spoiler: bool) -> None:
        del state, _spoiler
        received.append("healthy_sub")

    def direct_slot(state: GameState, _spoiler: bool) -> None:
        del state, _spoiler
        received.append("direct_slot")

    orchestrator, _ = _create_test_orchestrator(on_state_change=direct_slot)
    orchestrator.subscribe_state_change(crashing_sub)
    orchestrator.subscribe_state_change(healthy_sub)

    # Tick execution should catch crashing_sub exception and still call healthy_sub and direct_slot
    state = orchestrator.step_update()
    assert state is not None
    assert received == ["direct_slot", "healthy_sub"]


@pytest.mark.unit
def test_orchestrator_stop_cancels_updater_and_joins_worker_thread() -> None:
    """Verifies that orchestrator.stop() deterministically cancels updater and joins worker thread."""
    worker_started = threading.Event()
    release_worker = threading.Event()

    fake_updater = FakeUpdater(
        worker_started_event=worker_started,
        release_worker_event=release_worker,
    )
    fake_updater.check_in_background()
    assert worker_started.wait(timeout=1.0) is True

    detector = GameDetector(bridge_provider=None, process_scanner=lambda: [])
    rpc, _ = _make_connected_rpc()

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        updater=fake_updater,
        auto_install_bridge=False,
        sync_startup=False,
    )
    assert fake_updater.worker_thread is not None
    assert fake_updater.worker_thread.is_alive() is True

    # Call stop() on orchestrator
    orchestrator.stop()

    assert fake_updater.cancel_called is True
    # The worker thread must have been joined cleanly
    assert fake_updater.worker_thread.is_alive() is False


@pytest.mark.unit
def test_orchestrator_clock_propagation_to_default_subsystems(tmp_path: Path) -> None:
    """Verifies monotonic_provider and epoch_provider propagate to default GameDetector and DiscordRPCManager."""
    from tests.harness.clock_harness import DualClockHarness

    clock = DualClockHarness(initial_monotonic=500.0, initial_epoch=1_700_000_000.0)
    mono_fn = clock.monotonic_clock
    epoch_fn = clock.epoch_clock
    settings = SettingsService(path=tmp_path / "settings.json")

    orchestrator = AppOrchestrator(
        settings_service=settings,
        auto_install_bridge=False,
        sync_startup=False,
        monotonic_provider=mono_fn,
        epoch_provider=epoch_fn,
    )

    assert orchestrator.detector.monotonic_provider is mono_fn
    assert orchestrator.detector.epoch_provider is epoch_fn
    assert isinstance(orchestrator.detector.bridge_provider, BridgeStateProvider)
    assert orchestrator.detector.bridge_provider.monotonic_provider is mono_fn
    assert orchestrator.detector.bridge_provider.epoch_provider is epoch_fn
    assert orchestrator.rpc_manager.monotonic_provider is mono_fn
    assert orchestrator.rpc_manager.epoch_provider is epoch_fn


@pytest.mark.unit
def test_orchestrator_zero_io_under_bridge_lock_non_blocking(tmp_path: Path) -> None:
    """Verifies toggle_bridge and step_update never hold _bridge_lock during bridge_installer I/O."""
    install_entered = threading.Event()
    uninstall_entered = threading.Event()
    probe_entered = threading.Event()
    release_io = threading.Event()

    class BlockingInstaller(FakeBridgeInstaller):
        def install_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            install_entered.set()
            release_io.wait(timeout=3.0)
            self.installed = True
            return True, "Installed"

        def uninstall_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            uninstall_entered.set()
            release_io.wait(timeout=3.0)
            self.installed = False
            return True, "Uninstalled"

        def is_bridge_installed(self, win64_dir: Path | str | None = None) -> bool:
            del win64_dir
            probe_entered.set()
            release_io.wait(timeout=3.0)
            return self.installed

    settings = SettingsService(path=tmp_path / "settings.json")
    procs = [
        FakeProcess(
            pid=4321,
            name="sandfall-win64-shipping.exe",
            is_running=True,
            exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
        )
    ]
    detector = _make_detector_with_procs(procs)
    rpc, _ = _make_connected_rpc()
    installer = BlockingInstaller(installed=False)

    orchestrator = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        settings_service=settings,
        bridge_installer=installer,
        auto_install_bridge=False,
        sync_startup=False,
    )

    # 1. toggle_bridge() installing must not block is_bridge_installed() or stop()
    t_install = threading.Thread(target=orchestrator.toggle_bridge, daemon=True)
    t_install.start()
    assert install_entered.wait(timeout=1.0) is True

    t0 = time.perf_counter()
    assert orchestrator.is_bridge_installed() is False
    orchestrator.stop()
    assert time.perf_counter() - t0 < 0.25

    release_io.set()
    t_install.join(timeout=1.0)
    assert orchestrator.is_bridge_installed() is True

    # 2. toggle_bridge() uninstalling must not block is_bridge_installed() or stop()
    release_io.clear()
    t_uninstall = threading.Thread(target=orchestrator.toggle_bridge, daemon=True)
    t_uninstall.start()
    assert uninstall_entered.wait(timeout=1.0) is True

    t1 = time.perf_counter()
    assert orchestrator.is_bridge_installed() is True
    orchestrator.stop()
    assert time.perf_counter() - t1 < 0.25

    release_io.set()
    t_uninstall.join(timeout=1.0)
    assert orchestrator.is_bridge_installed() is False

    # 3. step_update(auto_install_bridge=False) probing must not block _bridge_lock
    release_io.clear()
    installer.installed = True
    orchestrator2 = AppOrchestrator(
        detector=_make_detector_with_procs(procs),
        rpc_manager=_make_connected_rpc()[0],
        settings_service=settings,
        bridge_installer=installer,
        auto_install_bridge=False,
        sync_startup=False,
    )
    t_step = threading.Thread(target=orchestrator2.step_update, daemon=True)
    t_step.start()
    assert probe_entered.wait(timeout=1.0) is True

    t2 = time.perf_counter()
    assert orchestrator2.is_bridge_installed() is False
    orchestrator2.stop()
    assert time.perf_counter() - t2 < 0.25

    release_io.set()
    t_step.join(timeout=1.0)
    assert orchestrator2.is_bridge_installed() is True


@pytest.mark.unit
def test_orchestrator_toggle_bridge_respects_uninstall_failure(tmp_path: Path) -> None:
    """Verifies that toggle_bridge preserves _bridge_installed=True when uninstall_bridge fails."""

    class FailingUninstallBridge(FakeBridgeInstaller):
        def uninstall_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            return False, "Failed to remove dwmapi.dll: file is locked."

    settings = SettingsService(path=tmp_path / "settings.json")
    installer = FailingUninstallBridge(installed=True)
    orchestrator = AppOrchestrator(
        detector=GameDetector(bridge_provider=None, process_scanner=lambda: []),
        rpc_manager=_make_connected_rpc()[0],
        settings_service=settings,
        bridge_installer=installer,
        auto_install_bridge=False,
        sync_startup=False,
    )

    assert orchestrator.toggle_bridge() is True
    assert orchestrator.is_bridge_installed() is True

    # Failed uninstall should keep state True and return True on next attempt too
    assert orchestrator.toggle_bridge() is True
    assert orchestrator.is_bridge_installed() is True


@pytest.mark.unit
def test_orchestrator_async_auto_install_notifies_state_subscribers(tmp_path: Path) -> None:
    """Verifies async auto-install emits a state-change notification upon successful completion."""
    install_started = threading.Event()
    release_install = threading.Event()

    class DelayedInstaller(FakeBridgeInstaller):
        def install_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            self.install_call_count += 1
            install_started.set()
            release_install.wait(timeout=2.0)
            self.installed = True
            return True, "Installed"

    procs = [
        FakeProcess(
            pid=9876,
            name="sandfall-win64-shipping.exe",
            is_running=True,
            exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
        )
    ]
    settings = SettingsService(path=tmp_path / "settings.json")
    installer = DelayedInstaller(installed=False)
    orchestrator = AppOrchestrator(
        detector=_make_detector_with_procs(procs),
        rpc_manager=_make_connected_rpc()[0],
        settings_service=settings,
        bridge_installer=installer,
        auto_install_bridge=True,
        sync_startup=False,
    )

    notifications: list[tuple[GameState, bool, bool]] = []
    done_notified = threading.Event()

    def subscriber(state: GameState, anti_spoiler: bool) -> None:
        installed_now = orchestrator.is_bridge_installed()
        notifications.append((state, anti_spoiler, installed_now))
        if installed_now:
            done_notified.set()

    orchestrator.subscribe_state_change(subscriber)

    # First tick triggers async install and emits initial tick notification (installed=False)
    orchestrator.step_update()
    assert install_started.wait(timeout=1.0) is True
    assert len(notifications) == 1
    assert notifications[0][2] is False

    # Allow async install to complete; subscriber should be notified without another step_update()
    release_install.set()
    assert done_notified.wait(timeout=1.5) is True
    assert len(notifications) == 2
    assert notifications[1][2] is True
    assert orchestrator.is_bridge_installed() is True
    orchestrator.stop()


@pytest.mark.unit
def test_orchestrator_toggle_startup_failure_preserves_real_state() -> None:
    """Verifies toggle_startup preserves actual startup state when set_startup_enabled fails."""
    failing_enable = FakeStartupService(enabled=False, set_result=False)
    orch_disabled = AppOrchestrator(
        detector=GameDetector(bridge_provider=None, process_scanner=lambda: []),
        rpc_manager=_make_connected_rpc()[0],
        startup_service=failing_enable,
        auto_install_bridge=False,
        sync_startup=False,
    )
    assert orch_disabled.toggle_startup() is False
    assert orch_disabled.is_startup_enabled() is False

    failing_disable = FakeStartupService(enabled=True, set_result=False)
    orch_enabled = AppOrchestrator(
        detector=GameDetector(bridge_provider=None, process_scanner=lambda: []),
        rpc_manager=_make_connected_rpc()[0],
        startup_service=failing_disable,
        auto_install_bridge=False,
        sync_startup=False,
    )
    assert orch_enabled.toggle_startup() is True
    assert orch_enabled.is_startup_enabled() is True


@pytest.mark.unit
def test_orchestrator_step_update_probe_discards_stale_result_on_concurrent_toggle(
    tmp_path: Path,
) -> None:
    """Regression test (Probe 2b): unlocked step_update probe must not overwrite concurrent toggle_bridge."""
    probe_entered = threading.Event()
    allow_probe_return = threading.Event()

    class InterleavedProbeInstaller(FakeBridgeInstaller):
        def __init__(self) -> None:
            super().__init__(installed=True)
            self.block_probe = False

        def is_bridge_installed(self, win64_dir: Path | str | None = None) -> bool:
            del win64_dir
            if self.block_probe:
                observed = self.installed
                probe_entered.set()
                allow_probe_return.wait(timeout=3.0)
                return observed
            return self.installed

    procs = [
        FakeProcess(
            pid=1111,
            name="sandfall-win64-shipping.exe",
            is_running=True,
            create_time=100.0,
            exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
        )
    ]
    installer = InterleavedProbeInstaller()
    settings = SettingsService(path=tmp_path / "settings.json")
    orchestrator = AppOrchestrator(
        detector=_make_detector_with_procs(procs),
        rpc_manager=_make_connected_rpc()[0],
        settings_service=settings,
        bridge_installer=installer,
        auto_install_bridge=False,
        sync_startup=False,
    )

    # First tick establishes installed=True
    orchestrator.step_update()
    assert orchestrator.is_bridge_installed() is True

    # Restart process (new PID) so step_update probes again; block right after reading True
    procs[0] = FakeProcess(
        pid=2222,
        name="sandfall-win64-shipping.exe",
        is_running=True,
        create_time=200.0,
        exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
    )
    installer.block_probe = True

    t_step = threading.Thread(target=orchestrator.step_update, daemon=True)
    t_step.start()
    assert probe_entered.wait(timeout=1.0) is True

    # Concurrent toggle_bridge uninstalls while step_update probe is mid-flight
    assert orchestrator.toggle_bridge() is False
    assert installer.installed is False
    assert orchestrator.is_bridge_installed() is False

    # Let stale probe return True -> must be discarded because _bridge_state_seq advanced
    allow_probe_return.set()
    t_step.join(timeout=2.0)
    assert installer.installed is False
    assert orchestrator.is_bridge_installed() is False
    orchestrator.stop()


@pytest.mark.unit
def test_orchestrator_async_install_vs_toggle_bridge_no_stale_overwrite(tmp_path: Path) -> None:
    """Regression test (Probe 2c): _async_install and toggle_bridge serialize via _bridge_io_lock."""
    install_entered = threading.Event()
    release_install = threading.Event()

    class BlockingAutoInstaller(FakeBridgeInstaller):
        def install_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            self.install_call_count += 1
            self.installed = True
            install_entered.set()
            release_install.wait(timeout=3.0)
            return True, "Installed"

    procs = [
        FakeProcess(
            pid=3333,
            name="sandfall-win64-shipping.exe",
            is_running=True,
            exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
        )
    ]
    installer = BlockingAutoInstaller(installed=False)
    settings = SettingsService(path=tmp_path / "settings.json")
    orchestrator = AppOrchestrator(
        detector=_make_detector_with_procs(procs),
        rpc_manager=_make_connected_rpc()[0],
        settings_service=settings,
        bridge_installer=installer,
        auto_install_bridge=True,
        sync_startup=False,
    )

    orchestrator.step_update()
    assert install_entered.wait(timeout=1.0) is True

    # Start concurrent toggle_bridge; must serialize behind _bridge_io_lock and not block stop/reads
    toggle_done = threading.Event()
    toggle_result: list[bool] = []

    def _run_toggle() -> None:
        toggle_result.append(orchestrator.toggle_bridge())
        toggle_done.set()

    t_toggle = threading.Thread(target=_run_toggle, daemon=True)
    t_toggle.start()

    # Non-blocking read while _bridge_io_lock is held
    t0 = time.perf_counter()
    assert orchestrator.is_bridge_installed() is False
    assert time.perf_counter() - t0 < 0.25

    release_install.set()
    assert toggle_done.wait(timeout=2.0) is True
    t_toggle.join(timeout=1.0)

    # toggle_bridge ran after _async_install finished installing, so it uninstalled cleanly
    assert toggle_result == [False]
    assert installer.installed is False
    assert orchestrator.is_bridge_installed() is False
    orchestrator.stop()


@pytest.mark.unit
def test_orchestrator_toggle_bridge_vs_install_bridge_to_serialized(tmp_path: Path) -> None:
    """Regression test (Probe 2d): concurrent toggle_bridge and install_bridge_to never desync."""
    uninstall_entered = threading.Event()
    release_uninstall = threading.Event()

    class BlockingUninstallInstaller(FakeBridgeInstaller):
        def uninstall_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            uninstall_entered.set()
            release_uninstall.wait(timeout=3.0)
            self.installed = False
            return True, "Uninstalled"

    installer = BlockingUninstallInstaller(installed=True)
    settings = SettingsService(path=tmp_path / "settings.json")
    orchestrator = AppOrchestrator(
        detector=GameDetector(bridge_provider=None, process_scanner=lambda: []),
        rpc_manager=_make_connected_rpc()[0],
        settings_service=settings,
        bridge_installer=installer,
        auto_install_bridge=False,
        sync_startup=False,
    )
    # Seed cached state to True via install_bridge_to
    assert orchestrator.install_bridge_to(tmp_path)[0] is True
    assert orchestrator.is_bridge_installed() is True

    t_toggle = threading.Thread(target=orchestrator.toggle_bridge, daemon=True)
    t_toggle.start()
    assert uninstall_entered.wait(timeout=1.0) is True

    # is_bridge_installed() and stop() must remain non-blocking while _bridge_io_lock is held
    t0 = time.perf_counter()
    assert orchestrator.is_bridge_installed() is True
    orchestrator.stop()
    assert time.perf_counter() - t0 < 0.25

    install_to_done = threading.Event()

    def _run_install_to() -> None:
        orchestrator.install_bridge_to(tmp_path)
        install_to_done.set()

    t_install_to = threading.Thread(target=_run_install_to, daemon=True)
    t_install_to.start()

    release_uninstall.set()
    t_toggle.join(timeout=2.0)
    assert install_to_done.wait(timeout=2.0) is True
    t_install_to.join(timeout=1.0)

    assert installer.installed is True
    assert orchestrator.is_bridge_installed() is True
