"""Unit and integration tests for AppOrchestrator coordination, concurrency, and lifecycle."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import override

import pytest
from tests.harness import (
    DiscordPipeSimulator,
    FakeBridgeInstaller,
    FakeProcess,
    FakeStartupService,
    FakeUpdater,
)
from tests.harness.clock_harness import DualClockHarness
from tests.harness.game_session import GameSessionSimulator

from expedition33_rpc.core.orchestrator import AppOrchestrator, OrchestratorStatus
from expedition33_rpc.core.settings import SettingsService
from expedition33_rpc.detection.bridge_provider import BridgeStateProvider
from expedition33_rpc.detection.detector import GameDetector, GameState
from expedition33_rpc.integrations.discord_rpc import DiscordIPCClient, DiscordRPCManager
from expedition33_rpc.integrations.updater import UpdateInfo, UpdateState


def _game_proc(pid: int = 1234, create_time: float = 1000.0) -> FakeProcess:
    return FakeProcess(
        pid=pid,
        name="sandfall-win64-shipping.exe",
        is_running=True,
        create_time=create_time,
        exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
    )


def _make_connected_rpc(
    pipe: DiscordPipeSimulator | None = None,
) -> tuple[DiscordRPCManager, DiscordPipeSimulator]:
    sim_pipe = pipe or DiscordPipeSimulator(auto_respond_set_activity=True)
    client = DiscordIPCClient(client_id="test_client", transport=sim_pipe)
    rpc = DiscordRPCManager(client=client)
    rpc.connect()
    sim_pipe.outgoing_bytes.clear()
    return rpc, sim_pipe


def _make_orch(
    tmp_path: Path | None = None,
    *,
    procs: list[FakeProcess] | None = None,
    detector: GameDetector | None = None,
    rpc: DiscordRPCManager | None = None,
    installer: FakeBridgeInstaller | None = None,
    startup: FakeStartupService | None = None,
    updater: FakeUpdater | None = None,
    auto_install: bool = False,
    sync_startup: bool = False,
    polling_interval: float = 2.0,
    idle_polling_interval: float = 5.0,
    monotonic_provider: Callable[[], float] | None = None,
    on_state_change: Callable[[GameState, bool], None] | None = None,
    on_update_available: Callable[[UpdateInfo], None] | None = None,
) -> AppOrchestrator:
    if detector is None:
        proc_list = procs if procs is not None else []
        detector = GameDetector(bridge_provider=None, process_scanner=lambda: proc_list)
    if rpc is None:
        rpc, _ = _make_connected_rpc()
    settings = SettingsService(path=tmp_path / "settings.json") if tmp_path is not None else None
    return AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        settings_service=settings,
        bridge_installer=installer,
        startup_service=startup,
        updater=updater,
        auto_install_bridge=auto_install,
        sync_startup=sync_startup,
        polling_interval=polling_interval,
        idle_polling_interval=idle_polling_interval,
        monotonic_provider=monotonic_provider,
        on_state_change=on_state_change,
        on_update_available=on_update_available,
    )


@pytest.mark.unit
def test_orchestrator_init_configuration_and_startup_sync(tmp_path: Path) -> None:
    def _custom_stopping() -> bool:
        return False

    rpc = DiscordRPCManager(
        client=DiscordIPCClient(client_id="test_client", transport=DiscordPipeSimulator()),
        is_stopping=_custom_stopping,
    )
    settings = SettingsService(path=tmp_path / "settings.json")
    detector = GameDetector(bridge_provider=None, process_scanner=list)
    fake_startup = FakeStartupService(enabled=False)

    orch = AppOrchestrator(
        detector=detector,
        rpc_manager=rpc,
        settings_service=settings,
        startup_service=fake_startup,
        auto_install_bridge=False,
        sync_startup=True,
        polling_interval=3.5,
        idle_polling_interval=9.0,
    )
    assert orch.running is False
    assert orch.sync_startup is True
    assert fake_startup.synced is True
    assert orch.detector is detector
    assert orch.rpc_manager.is_stopping is _custom_stopping
    assert orch.polling_interval == 3.5
    assert orch.idle_polling_interval == 9.0

    state = orch.step_update()
    assert state is not None
    assert state.is_running is False
    assert orch.current_polling_interval == 9.0


@pytest.mark.unit
def test_orchestrator_step_update_coordinates_subsystems_and_resilience(tmp_path: Path) -> None:
    rpc, pipe = _make_connected_rpc()
    events: list[tuple[GameState, bool]] = []

    with GameSessionSimulator(base_dir=tmp_path) as session:
        session.start_game(pid=1234).enter_zone("Level_Main_OldLumiere")
        orch = _make_orch(tmp_path, detector=session.detector, rpc=rpc)
        orch.subscribe_state_change(lambda st, sp: events.append((st, sp)))

        result = orch.step_update()
        assert result is not None
        assert result.is_running is True
        assert result.zone_name == "Old Lumière"

        assert 1 in pipe.sent_opcodes
        frame = pipe.pop_last_frame_payload()
        assert frame is not None
        assert frame["cmd"] == "SET_ACTIVITY"
        assert frame["args"]["pid"] == 1234
        assert "Old Lumière" in frame["args"]["activity"]["state"]
        assert frame["args"]["activity"]["details"] == "Exploring"
        assert len(events) == 1
        assert events[0][0].zone_name == "Old Lumière"
        assert events[0][1] is False

    class FailingProvider(BridgeStateProvider):
        @override
        def read_game_data(self, min_valid_timestamp: float | None = None) -> None:
            del min_valid_timestamp
            raise RuntimeError("Telemetry failure")

    failing_detector = GameDetector(
        bridge_provider=FailingProvider(),
        process_scanner=lambda: [_game_proc(1111)],
    )
    assert _make_orch(detector=failing_detector).step_update() is None


@pytest.mark.unit
def test_orchestrator_state_change_subscription_lifecycle() -> None:
    counts: dict[str, int] = {f"cb_{i}": 0 for i in range(4)}

    def make_cb(name: str) -> Callable[[GameState, bool], None]:
        def _cb(state: GameState, _spoiler: bool) -> None:
            del state, _spoiler
            counts[name] += 1

        return _cb

    orch = _make_orch(procs=[_game_proc()])
    cb0 = make_cb("cb_0")
    unsub0 = orch.subscribe_state_change(cb0)
    orch.subscribe_state_change(cb0)  # duplicate registration ignored
    for i in range(1, 4):
        orch.subscribe_state_change(make_cb(f"cb_{i}"))

    orch.step_update()
    assert all(counts[f"cb_{i}"] == 1 for i in range(4))

    unsub0()
    orch.step_update()
    assert counts["cb_0"] == 1
    assert all(counts[f"cb_{i}"] == 2 for i in range(1, 4))


@pytest.mark.unit
def test_orchestrator_subscriber_exception_isolation() -> None:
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

    orch = _make_orch(procs=[_game_proc()], on_state_change=direct_slot)
    orch.subscribe_state_change(crashing_sub)
    orch.subscribe_state_change(healthy_sub)

    assert orch.step_update() is not None
    assert received == ["direct_slot", "healthy_sub"]


@pytest.mark.integration
def test_orchestrator_lifecycle_start_stop_and_adaptive_backoff() -> None:
    rpc, _ = _make_connected_rpc()
    fake_updater = FakeUpdater()
    active_procs: list[FakeProcess] = []

    orch = _make_orch(
        procs=active_procs,
        rpc=rpc,
        updater=fake_updater,
        polling_interval=0.01,
        idle_polling_interval=7.0,
    )
    orch.step_update()
    assert orch.current_polling_interval == 7.0

    active_procs.append(_game_proc(9999))
    orch.step_update()
    assert orch.current_polling_interval == 0.01

    orch.start()
    assert orch.running is True
    assert orch.worker_thread is not None
    assert len(fake_updater.check_in_background_calls) == 1
    orch.start()  # idempotent

    worker = orch.worker_thread
    orch.stop()
    assert orch.running is False
    worker.join(timeout=1.0)
    assert not worker.is_alive()
    assert rpc.is_connected is False


@pytest.mark.unit
def test_orchestrator_event_driven_bridge_check_and_restart_no_parasitic_io(
    tmp_path: Path,
) -> None:
    """Bridge probe/auto-install runs once per process lifetime, not on gameplay timer ticks, and re-triggers on PID/create_time change."""
    active_procs: list[FakeProcess] = []
    install_done = threading.Event()
    installer = FakeBridgeInstaller(installed=False, install_done_event=install_done)

    with GameSessionSimulator(base_dir=tmp_path) as session:
        session.start_game(pid=4242).enter_zone("Ancient Sanctuary")
        orch = _make_orch(
            tmp_path,
            detector=session.detector,
            installer=installer,
            auto_install=True,
        )
        assert orch.is_bridge_installed() is False

        orch.step_update()
        assert install_done.wait(timeout=2.0)
        assert installer.install_call_count == 1
        assert orch.is_bridge_installed() is True

        # Gameplay transitions (zone, combat, exit combat) must not re-probe or re-install
        installer.installed = False
        session.enter_zone("Crimson Forest")
        orch.step_update()
        session.trigger_combat("Duollistes")
        orch.step_update()
        session.leave_combat()
        orch.step_update()
        assert installer.install_call_count == 1
        assert orch.is_bridge_installed() is True
        orch.stop()

    # Process stop/restart and fast PID reuse with new create_time must re-probe
    installer2 = FakeBridgeInstaller(installed=True)
    orch2 = _make_orch(procs=active_procs, installer=installer2, auto_install=False)
    active_procs.append(_game_proc(1001, create_time=500.0))
    orch2.step_update()
    assert orch2.is_bridge_installed() is True

    installer2.installed = False
    orch2.step_update()
    assert orch2.is_bridge_installed() is True  # cached

    active_procs.clear()
    orch2.step_update()
    active_procs.append(_game_proc(2002, create_time=600.0))
    orch2.step_update()
    assert orch2.is_bridge_installed() is False

    installer2.installed = True
    active_procs[0] = _game_proc(2002, create_time=700.0)
    orch2.step_update()
    assert orch2.is_bridge_installed() is True


@pytest.mark.unit
def test_orchestrator_bridge_auto_install_cooldown_and_early_boot() -> None:
    current_time = 1000.0
    active_procs = [_game_proc(1234)]
    install_done = threading.Event()
    installer = FakeBridgeInstaller(
        installed=False,
        install_success=False,
        install_msg="Failed install",
        install_done_event=install_done,
    )
    orch = _make_orch(
        procs=active_procs,
        installer=installer,
        auto_install=True,
        monotonic_provider=lambda: current_time,
    )

    orch.step_update()
    assert install_done.wait(timeout=2.0)
    assert orch.join_bridge_install(timeout=2.0) is True
    assert orch.is_bridge_installed() is False
    assert installer.install_call_count == 1

    # Within 30.0s cooldown: throttled even for a new PID
    install_done.clear()
    current_time = 1010.0
    installer.install_success = True
    active_procs[0] = _game_proc(5678)
    orch.step_update()
    assert orch.join_bridge_install(timeout=2.0) is True
    assert not install_done.is_set()
    assert installer.install_call_count == 1

    # After 30.0s cooldown: allowed
    current_time = 1035.0
    active_procs[0] = _game_proc(9999)
    orch.step_update()
    assert install_done.wait(timeout=2.0)
    assert orch.is_bridge_installed() is True
    assert installer.install_call_count == 2
    orch.stop()

    # Early monotonic boot (t=0.5) must not be throttled; manual toggle bypasses cooldown
    orch_early = _make_orch(
        installer=FakeBridgeInstaller(installed=True, install_success=True),
        auto_install=False,
    )
    assert orch_early.check_and_auto_install_bridge(now_monotonic=0.5) is True
    assert orch_early.toggle_bridge() is False
    assert orch_early.toggle_bridge() is True


@pytest.mark.unit
def test_orchestrator_os_toggles_and_failure_preservation(tmp_path: Path) -> None:
    rpc, _ = _make_connected_rpc()
    installer = FakeBridgeInstaller(installed=False)
    startup = FakeStartupService(enabled=True)

    orch = _make_orch(tmp_path, rpc=rpc, installer=installer, startup=startup)

    assert orch.toggle_bridge() is True
    assert orch.is_bridge_installed() is True
    assert orch.toggle_bridge() is False
    assert orch.is_bridge_installed() is False

    assert orch.toggle_startup() is False
    assert orch.is_startup_enabled() is False

    assert orch.toggle_anti_spoiler() is True
    assert (
        json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))["anti_spoiler"] is True
    )
    assert rpc.last_update_state is None
    assert orch.toggle_anti_spoiler() is False

    # Uninstall failure preserves True
    class FailingUninstall(FakeBridgeInstaller):
        @override
        def uninstall_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            return False, "locked"

    orch_fail_bridge = _make_orch(tmp_path, installer=FailingUninstall(installed=True))
    assert orch_fail_bridge.toggle_bridge() is True
    assert orch_fail_bridge.is_bridge_installed() is True

    # Startup toggle failure preserves real state in both directions
    for initial in (False, True):
        orch_fail_startup = _make_orch(
            startup=FakeStartupService(enabled=initial, set_result=False)
        )
        assert orch_fail_startup.toggle_startup() is initial
        assert orch_fail_startup.is_startup_enabled() is initial


@pytest.mark.unit
def test_orchestrator_facade_methods_and_status_snapshot(tmp_path: Path) -> None:
    settings = SettingsService(path=tmp_path / "settings.json")
    settings.set_anti_spoiler_enabled(True)
    updater = FakeUpdater(state=UpdateState.AVAILABLE, status_text="Update: Available (v2.0.0)")
    orch = AppOrchestrator(
        detector=GameDetector(bridge_provider=None, process_scanner=list),
        rpc_manager=_make_connected_rpc()[0],
        settings_service=settings,
        updater=updater,
        auto_install_bridge=False,
        sync_startup=False,
    )

    snapshot = orch.get_status_snapshot()
    assert isinstance(snapshot, OrchestratorStatus)
    assert snapshot.running is False
    assert snapshot.rpc_connected is True
    assert snapshot.anti_spoiler is True
    assert snapshot.updater_status == "Update: Available (v2.0.0)"

    orch.trigger_update_action()
    assert updater.open_release_page_called is True

    updater.open_release_page_called = False
    updater.state = UpdateState.UP_TO_DATE
    orch.trigger_update_action()
    assert updater.open_release_page_called is False
    assert updater.check_in_background_calls == [(0.0, orch.on_update_check_complete)]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("install_success", "install_msg", "raise_exc", "expected_ok", "expected_substr"),
    [
        (True, "Installed to folder", None, True, "Installed to"),
        (False, "Permission denied", None, False, "Permission denied"),
        (False, "", OSError("Access is denied or disk is full"), False, "Access is denied"),
    ],
)
def test_orchestrator_install_bridge_to_outcomes(
    tmp_path: Path,
    install_success: bool,
    install_msg: str,
    raise_exc: Exception | None,
    expected_ok: bool,
    expected_substr: str,
) -> None:
    installer = FakeBridgeInstaller(
        installed=False,
        install_success=install_success,
        install_msg=install_msg,
        raise_on_install=raise_exc,
    )
    orch = _make_orch(installer=installer)
    ok, msg = orch.install_bridge_to(tmp_path)
    assert ok is expected_ok
    assert expected_substr in msg
    assert orch.is_bridge_installed() is expected_ok

    if expected_ok:
        ok_str, _ = orch.install_bridge_to(str(tmp_path))
        assert ok_str is True


@pytest.mark.unit
def test_orchestrator_update_subscription_lifecycle() -> None:
    legacy: list[UpdateInfo] = []
    subs: list[UpdateInfo] = []

    def failing_sub(info: UpdateInfo) -> None:
        del info
        raise RuntimeError("Failing sub")

    orch = _make_orch(on_update_available=legacy.append)
    unsub = orch.subscribe_update_available(subs.append)
    orch.subscribe_update_available(subs.append)  # duplicate ignored
    orch.subscribe_update_available(failing_sub)

    orch.on_update_check_complete(None)
    assert legacy == [] and subs == []

    v1 = UpdateInfo(tag_name="v1.0.0", version_tuple=(1, 0, 0), html_url="https://...")
    orch.on_update_check_complete(v1)
    assert legacy == [v1] and subs == [v1]

    unsub()
    v2 = UpdateInfo(tag_name="v2.0.0", version_tuple=(2, 0, 0), html_url="https://...")
    orch.on_update_check_complete(v2)
    assert legacy == [v1, v2] and subs == [v1]


@pytest.mark.unit
def test_orchestrator_async_bridge_install_concurrency_notification_and_errors(
    tmp_path: Path,
) -> None:
    started = threading.Event()
    release = threading.Event()

    class BlockingInstaller(FakeBridgeInstaller):
        @override
        def install_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            self.install_call_count += 1
            started.set()
            release.wait(timeout=2.0)
            self.installed = True
            return True, "Installed asynchronously"

    installer = BlockingInstaller(installed=False)
    orch = _make_orch(tmp_path, procs=[_game_proc(5555)], installer=installer, auto_install=True)

    notifications: list[bool] = []
    done_notified = threading.Event()

    def subscriber(_st: GameState, _sp: bool) -> None:
        installed_now = orch.is_bridge_installed()
        notifications.append(installed_now)
        if installed_now:
            done_notified.set()

    orch.subscribe_state_change(subscriber)

    t0 = time.perf_counter()
    assert orch.step_update() is not None
    assert time.perf_counter() - t0 < 0.1
    assert started.wait(timeout=1.0) is True
    assert notifications == [False]

    # Concurrent tick must not spawn a second install
    orch.step_update()
    assert installer.install_call_count == 1

    release.set()
    assert done_notified.wait(timeout=1.5) is True
    orch.stop()
    assert notifications == [False, False, True]
    assert orch.is_bridge_installed() is True
    assert installer.install_call_count == 1

    # Unexpected exception inside async install does not crash
    err_installer = FakeBridgeInstaller(installed=False, raise_on_install=RuntimeError("disk fail"))
    orch_err = _make_orch(procs=[_game_proc(7777)], installer=err_installer, auto_install=True)
    assert orch_err.step_update() is not None
    orch_err.stop()
    assert orch_err.is_bridge_installed() is False


@pytest.mark.unit
def test_orchestrator_stop_cancels_updater_and_joins_worker_thread() -> None:
    worker_started = threading.Event()
    release_worker = threading.Event()
    fake_updater = FakeUpdater(
        worker_started_event=worker_started,
        release_worker_event=release_worker,
    )
    fake_updater.check_in_background()
    assert worker_started.wait(timeout=1.0) is True

    orch = _make_orch(updater=fake_updater)
    assert fake_updater.worker_thread is not None
    assert fake_updater.worker_thread.is_alive() is True

    orch.stop()
    assert fake_updater.cancel_called is True
    assert fake_updater.worker_thread.is_alive() is False


@pytest.mark.unit
def test_orchestrator_clock_propagation_to_default_subsystems(tmp_path: Path) -> None:
    clock = DualClockHarness(initial_monotonic=500.0, initial_epoch=1_700_000_000.0)
    mono_fn = clock.monotonic_clock
    epoch_fn = clock.epoch_clock
    settings = SettingsService(path=tmp_path / "settings.json")

    orch = AppOrchestrator(
        settings_service=settings,
        auto_install_bridge=False,
        sync_startup=False,
        monotonic_provider=mono_fn,
        epoch_provider=epoch_fn,
    )

    assert orch.detector.monotonic_provider is mono_fn
    assert orch.detector.epoch_provider is epoch_fn
    assert isinstance(orch.detector.bridge_provider, BridgeStateProvider)
    assert orch.detector.bridge_provider.monotonic_provider is mono_fn
    assert orch.detector.bridge_provider.epoch_provider is epoch_fn
    assert orch.rpc_manager.monotonic_provider is mono_fn
    assert orch.rpc_manager.epoch_provider is epoch_fn


@pytest.mark.unit
def test_orchestrator_zero_io_under_bridge_lock_non_blocking(tmp_path: Path) -> None:
    install_entered = threading.Event()
    uninstall_entered = threading.Event()
    probe_entered = threading.Event()
    release_io = threading.Event()

    class BlockingInstaller(FakeBridgeInstaller):
        @override
        def install_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            install_entered.set()
            release_io.wait(timeout=3.0)
            self.installed = True
            return True, "Installed"

        @override
        def uninstall_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            uninstall_entered.set()
            release_io.wait(timeout=3.0)
            self.installed = False
            return True, "Uninstalled"

        @override
        def is_bridge_installed(self, win64_dir: Path | str | None = None) -> bool:
            del win64_dir
            probe_entered.set()
            release_io.wait(timeout=3.0)
            return self.installed

    installer = BlockingInstaller(installed=False)
    orch = _make_orch(tmp_path, procs=[_game_proc(4321)], installer=installer)

    for entered, expected_cached in ((install_entered, False), (uninstall_entered, True)):
        release_io.clear()
        t = threading.Thread(target=orch.toggle_bridge, daemon=True)
        t.start()
        assert entered.wait(timeout=1.0) is True
        t0 = time.perf_counter()
        assert orch.is_bridge_installed() is expected_cached
        orch.stop()
        assert time.perf_counter() - t0 < 0.25
        release_io.set()
        t.join(timeout=1.0)
        assert orch.is_bridge_installed() is (not expected_cached)

    release_io.clear()
    installer.installed = True
    orch2 = _make_orch(tmp_path, procs=[_game_proc(4321)], installer=installer)
    t_step = threading.Thread(target=orch2.step_update, daemon=True)
    t_step.start()
    assert probe_entered.wait(timeout=1.0) is True
    t2 = time.perf_counter()
    assert orch2.is_bridge_installed() is False
    orch2.stop()
    assert time.perf_counter() - t2 < 0.25
    release_io.set()
    t_step.join(timeout=1.0)
    assert orch2.is_bridge_installed() is True


@pytest.mark.unit
def test_orchestrator_step_update_probe_discards_stale_result_on_concurrent_toggle(
    tmp_path: Path,
) -> None:
    probe_entered = threading.Event()
    allow_probe_return = threading.Event()

    class InterleavedProbeInstaller(FakeBridgeInstaller):
        def __init__(self) -> None:
            super().__init__(installed=True)
            self.block_probe = False

        @override
        def is_bridge_installed(self, win64_dir: Path | str | None = None) -> bool:
            del win64_dir
            if self.block_probe:
                observed = self.installed
                probe_entered.set()
                allow_probe_return.wait(timeout=3.0)
                return observed
            return self.installed

    procs = [_game_proc(1111, create_time=100.0)]
    installer = InterleavedProbeInstaller()
    orch = _make_orch(tmp_path, procs=procs, installer=installer)

    orch.step_update()
    assert orch.is_bridge_installed() is True

    procs[0] = _game_proc(2222, create_time=200.0)
    installer.block_probe = True

    t_step = threading.Thread(target=orch.step_update, daemon=True)
    t_step.start()
    assert probe_entered.wait(timeout=1.0) is True

    assert orch.toggle_bridge() is False
    assert installer.installed is False
    assert orch.is_bridge_installed() is False

    allow_probe_return.set()
    t_step.join(timeout=2.0)
    assert installer.installed is False
    assert orch.is_bridge_installed() is False
    orch.stop()


@pytest.mark.unit
def test_orchestrator_async_install_vs_toggle_bridge_no_stale_overwrite(tmp_path: Path) -> None:
    install_entered = threading.Event()
    release_install = threading.Event()

    class BlockingAutoInstaller(FakeBridgeInstaller):
        @override
        def install_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            self.install_call_count += 1
            self.installed = True
            install_entered.set()
            release_install.wait(timeout=3.0)
            return True, "Installed"

    installer = BlockingAutoInstaller(installed=False)
    orch = _make_orch(tmp_path, procs=[_game_proc(3333)], installer=installer, auto_install=True)

    orch.step_update()
    assert install_entered.wait(timeout=1.0) is True

    toggle_done = threading.Event()
    toggle_result: list[bool] = []

    def _run_toggle() -> None:
        toggle_result.append(orch.toggle_bridge())
        toggle_done.set()

    t_toggle = threading.Thread(target=_run_toggle, daemon=True)
    t_toggle.start()

    t0 = time.perf_counter()
    assert orch.is_bridge_installed() is False
    assert time.perf_counter() - t0 < 0.25

    release_install.set()
    assert toggle_done.wait(timeout=2.0) is True
    t_toggle.join(timeout=1.0)

    assert toggle_result == [False]
    assert installer.installed is False
    assert orch.is_bridge_installed() is False
    orch.stop()


@pytest.mark.unit
def test_orchestrator_toggle_bridge_vs_install_bridge_to_serialized(tmp_path: Path) -> None:
    uninstall_entered = threading.Event()
    release_uninstall = threading.Event()

    class BlockingUninstallInstaller(FakeBridgeInstaller):
        @override
        def uninstall_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            uninstall_entered.set()
            release_uninstall.wait(timeout=3.0)
            self.installed = False
            return True, "Uninstalled"

    installer = BlockingUninstallInstaller(installed=True)
    orch = _make_orch(tmp_path, installer=installer)
    assert orch.install_bridge_to(tmp_path)[0] is True
    assert orch.is_bridge_installed() is True

    t_toggle = threading.Thread(target=orch.toggle_bridge, daemon=True)
    t_toggle.start()
    assert uninstall_entered.wait(timeout=1.0) is True

    t0 = time.perf_counter()
    assert orch.is_bridge_installed() is True
    orch.stop()
    assert time.perf_counter() - t0 < 0.25

    install_to_done = threading.Event()

    def _run_install_to() -> None:
        orch.install_bridge_to(tmp_path)
        install_to_done.set()

    t_install_to = threading.Thread(target=_run_install_to, daemon=True)
    t_install_to.start()

    release_uninstall.set()
    t_toggle.join(timeout=2.0)
    assert install_to_done.wait(timeout=2.0) is True
    t_install_to.join(timeout=1.0)

    assert installer.installed is True
    assert orch.is_bridge_installed() is True


@pytest.mark.unit
def test_orchestrator_join_bridge_install_self_thread_returns_false_without_deadlock(
    tmp_path: Path,
) -> None:
    self_join_results: list[bool] = []
    install_done = threading.Event()
    orch_ref: list[AppOrchestrator] = []

    class SelfJoiningInstaller(FakeBridgeInstaller):
        @override
        def install_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            self_join_results.append(orch_ref[0].join_bridge_install(timeout=1.0))
            self.installed = True
            install_done.set()
            return True, "Installed"

    orch = _make_orch(
        tmp_path,
        procs=[_game_proc(7373)],
        installer=SelfJoiningInstaller(installed=False),
        auto_install=True,
    )
    orch_ref.append(orch)
    try:
        orch.step_update()
        assert install_done.wait(timeout=2.0)
        assert self_join_results == [False]
        assert orch.join_bridge_install(timeout=2.0) is True
    finally:
        orch.stop()
