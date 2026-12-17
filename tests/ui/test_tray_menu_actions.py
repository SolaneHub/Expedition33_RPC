"""Unit tests for ExpeditionTrayApp menu creation and interactive action dispatch."""

from __future__ import annotations

import logging
import sys
import threading
import time
from pathlib import Path
from typing import Any, override
from unittest.mock import patch

import pytest
from tests.harness.clock_harness import DualClockHarness
from tests.harness.discord_pipe import DiscordPipeSimulator
from tests.harness.fake_services import (
    FakeBridgeInstaller,
    FakeStartupService,
    FakeUpdater,
)
from tests.harness.game_session import GameSessionSimulator
from tests.harness.tray_harness import FakeTrayIcon, HeadlessTrayHarness

from expedition33_rpc.core.orchestrator import (
    AppOrchestrator,
)
from expedition33_rpc.core.settings import SettingsService
from expedition33_rpc.detection.detector import GameDetector, GameState
from expedition33_rpc.integrations.discord_rpc import DiscordIPCClient, DiscordRPCManager
from expedition33_rpc.integrations.updater import UpdateState
from expedition33_rpc.ui.tray_app import ExpeditionTrayApp

type TrayFixture = tuple[
    ExpeditionTrayApp,
    AppOrchestrator,
    HeadlessTrayHarness,
    FakeTrayIcon,
    list[str | None],
]


@pytest.fixture
def tray_fixture(tmp_path: Path) -> TrayFixture:
    settings_service = SettingsService(tmp_path / "settings.json")
    fake_updater = FakeUpdater(state=UpdateState.IDLE)
    fake_bridge = FakeBridgeInstaller(installed=False)
    fake_startup = FakeStartupService(enabled=False)
    pipe_sim = DiscordPipeSimulator()
    ipc_client = DiscordIPCClient(client_id="1234567890")
    ipc_client.transport = pipe_sim
    rpc_manager = DiscordRPCManager(client=ipc_client)

    orchestrator = AppOrchestrator(
        settings_service=settings_service,
        detector=GameDetector(bridge_provider=None),
        rpc_manager=rpc_manager,
        updater=fake_updater,
        bridge_installer=fake_bridge,
        startup_service=fake_startup,
        auto_install_bridge=False,
        sync_startup=False,
    )
    orchestrator.current_state = GameState(
        is_running=True,
        process_pid=4242,
        zone_name="Ancient Sanctuary",
        in_combat=False,
    )

    selected_folder: list[str | None] = ["C:/CustomGame/Win64"]
    app = ExpeditionTrayApp(
        orchestrator=orchestrator,
        folder_picker=lambda: selected_folder[0],
    )
    fake_icon = FakeTrayIcon()
    app.icon = fake_icon

    menu = app.create_menu()
    harness = HeadlessTrayHarness(menu=menu, mock_icon=fake_icon)
    return app, orchestrator, harness, fake_icon, selected_folder


@pytest.mark.unit
def test_tray_menu_structure_inspection(tray_fixture: TrayFixture) -> None:
    _app, orchestrator, harness, _icon, _selected_folder = tray_fixture

    labels = harness.get_labels()
    assert any("Clair Obscur: Expedition 33 RPC" in lbl for lbl in labels)
    assert any("Game: Running (PID: 4242)" in lbl for lbl in labels)
    assert any("Location: Ancient Sanctuary" in lbl for lbl in labels)
    assert any("Status: Exploring" in lbl for lbl in labels)
    assert any("Discord:" in lbl for lbl in labels)
    assert any("Anti-Spoiler Mode" in lbl for lbl in labels)
    assert any("Combat Bridge" in lbl for lbl in labels)
    assert any("Start with Windows" in lbl for lbl in labels)
    assert any(orchestrator.updater.get_status_text() in lbl for lbl in labels)
    assert any("Exit" in lbl for lbl in labels)


@pytest.mark.unit
def test_tray_menu_action_toggle_anti_spoiler(
    tray_fixture: TrayFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    _app, orchestrator, harness, icon, _selected_folder = tray_fixture
    assert orchestrator.settings_service.is_anti_spoiler_enabled() is False

    harness.invoke("Anti-Spoiler Mode")
    assert orchestrator.settings_service.is_anti_spoiler_enabled() is True
    assert icon.update_menu_calls >= 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


@pytest.mark.unit
def test_tray_menu_action_toggle_bridge(tray_fixture: TrayFixture) -> None:
    app, orchestrator, harness, icon, _selected_folder = tray_fixture
    assert orchestrator.is_bridge_installed() is False

    harness.invoke("Combat Bridge")
    app.action_exit()
    assert orchestrator.is_bridge_installed() is True
    assert icon.update_menu_calls >= 1


@pytest.mark.unit
def test_tray_menu_action_toggle_startup(tray_fixture: TrayFixture) -> None:
    _app, orchestrator, harness, icon, _selected_folder = tray_fixture
    assert orchestrator.is_startup_enabled() is False

    harness.invoke("Start with Windows")
    assert orchestrator.is_startup_enabled() is True
    assert icon.update_menu_calls >= 1


@pytest.mark.unit
def test_tray_menu_action_update_click(tray_fixture: TrayFixture) -> None:
    _app, orchestrator, harness, _icon, _selected_folder = tray_fixture
    fake_updater = orchestrator.updater
    assert isinstance(fake_updater, FakeUpdater)

    harness.invoke(fake_updater.get_status_text())
    assert fake_updater.state in (UpdateState.IDLE, UpdateState.CHECKING, UpdateState.UP_TO_DATE)


@pytest.mark.unit
def test_tray_menu_action_exit(tray_fixture: TrayFixture) -> None:
    _app, orchestrator, harness, icon, _selected_folder = tray_fixture

    harness.invoke("Exit")
    assert orchestrator.running is False
    assert icon.stop_called is True


@pytest.mark.unit
@pytest.mark.skipif(
    sys.platform != "win32",
    reason="Win32 native folder dialog requires Windows ctypes.windll",
)
def test_prompt_folder_selection_cancelled_or_closed_x(tmp_path: Path) -> None:
    orchestrator = AppOrchestrator(
        settings_service=SettingsService(tmp_path / "settings.json"),
        detector=GameDetector(bridge_provider=None),
        bridge_installer=FakeBridgeInstaller(),
        startup_service=FakeStartupService(),
        updater=FakeUpdater(),
        auto_install_bridge=False,
        sync_startup=False,
    )
    app = ExpeditionTrayApp(orchestrator=orchestrator, exit_join_timeout=0.08)

    # Test ctypes Shell32 cancelled selection returns None
    with patch("ctypes.windll.shell32.SHBrowseForFolderW", return_value=0):
        selected = app.prompt_folder_selection()
        assert selected is None

    def _fake_sh_get_path(_pidl: Any, buf: Any) -> bool:
        buf.value = "C:\\Games\\Expedition33"
        return True

    # Test ctypes Shell32 successful selection
    with (
        patch("ctypes.windll.shell32.SHBrowseForFolderW", return_value=1234),
        patch(
            "ctypes.windll.shell32.SHGetPathFromIDListW",
            side_effect=_fake_sh_get_path,
        ),
        patch("ctypes.windll.ole32.CoTaskMemFree"),
    ):
        selected = app.prompt_folder_selection()
        assert selected == "C:\\Games\\Expedition33"


@pytest.mark.unit
@pytest.mark.skipif(sys.platform == "win32", reason="Tests non-Windows fallback")
def test_prompt_folder_selection_non_windows(tmp_path: Path) -> None:
    orchestrator = AppOrchestrator(
        settings_service=SettingsService(tmp_path / "settings.json"),
        detector=GameDetector(bridge_provider=None),
        bridge_installer=FakeBridgeInstaller(),
        startup_service=FakeStartupService(),
        updater=FakeUpdater(),
        auto_install_bridge=False,
        sync_startup=False,
    )
    app = ExpeditionTrayApp(orchestrator=orchestrator, exit_join_timeout=0.08)
    assert app.prompt_folder_selection() is None


@pytest.mark.unit
def test_tray_menu_actions_responsiveness_benchmark(tmp_path: Path) -> None:
    """Verifies O(1) structural invariants: 0 disk I/O during get_labels() and non-blocking toggle_bridge."""
    settings_path = tmp_path / "settings.json"
    settings_service = SettingsService(settings_path)

    class CountingBridgeInstaller(FakeBridgeInstaller):
        def __init__(self) -> None:
            super().__init__(installed=False)
            self.is_installed_calls = 0

        @override
        def is_bridge_installed(self, win64_dir: Path | str | None = None) -> bool:
            self.is_installed_calls += 1
            return super().is_bridge_installed(win64_dir)

    bridge_installer = CountingBridgeInstaller()
    startup_service = FakeStartupService(enabled=False)

    real_orchestrator = AppOrchestrator(
        settings_service=settings_service,
        detector=GameDetector(bridge_provider=None),
        bridge_installer=bridge_installer,
        startup_service=startup_service,
        updater=FakeUpdater(),
        auto_install_bridge=False,
        sync_startup=False,
    )

    app = ExpeditionTrayApp(orchestrator=real_orchestrator)
    fake_icon = FakeTrayIcon()
    app.icon = fake_icon

    menu = app.create_menu()
    harness = HeadlessTrayHarness(menu=menu, mock_icon=fake_icon)
    bridge_installer.is_installed_calls = 0

    # 1. Menu dynamic label evaluation must be O(1) in-memory without disk scans
    labels = harness.get_labels()
    assert len(labels) > 0
    assert bridge_installer.is_installed_calls == 0

    # 2. Anti-Spoiler toggle action
    harness.invoke("Anti-Spoiler Mode")
    assert real_orchestrator.settings_service.is_anti_spoiler_enabled() is True

    # 3. Combat Bridge toggle action starts non-blocking async worker
    harness.invoke("Combat Bridge")
    # 4. Exit action joins the background toggle worker and stops orchestrator
    harness.invoke("Exit")
    assert bridge_installer.install_call_count == 1
    assert real_orchestrator.running is False


@pytest.mark.unit
def test_tray_app_folder_picker_di_selected_and_cancelled(tmp_path: Path) -> None:
    """Verifies zero-cost folder_picker DI for both valid selection and None cancel without mocks."""
    picked_dir = tmp_path / "Expedition33" / "Win64"
    picked_dir.mkdir(parents=True)

    # 1. Valid folder selection
    installer = FakeBridgeInstaller(installed=False)
    orchestrator = AppOrchestrator(
        settings_service=SettingsService(tmp_path / "settings_select.json"),
        detector=GameDetector(bridge_provider=None),
        bridge_installer=installer,
        startup_service=FakeStartupService(),
        updater=FakeUpdater(),
        auto_install_bridge=False,
        sync_startup=False,
    )
    fake_icon = FakeTrayIcon()
    app = ExpeditionTrayApp(orchestrator=orchestrator, folder_picker=lambda: str(picked_dir))
    app.icon = fake_icon
    harness = HeadlessTrayHarness(menu=app.create_menu(), mock_icon=fake_icon)

    harness.invoke("Select Game Folder...")
    # Wait deterministically for TrayInstallBridgeWorker via action_exit()
    app.action_exit()

    assert installer.install_call_count == 1
    assert orchestrator.is_bridge_installed() is True
    assert fake_icon.update_menu_calls >= 1
    assert len(fake_icon.notifications) == 1
    assert "installed successfully" in fake_icon.notifications[0][0]

    # 2. Cancelled selection (returns None)
    installer_cancel = FakeBridgeInstaller(installed=False)
    orchestrator_cancel = AppOrchestrator(
        settings_service=SettingsService(tmp_path / "settings_cancel.json"),
        detector=GameDetector(bridge_provider=None),
        bridge_installer=installer_cancel,
        startup_service=FakeStartupService(),
        updater=FakeUpdater(),
        auto_install_bridge=False,
        sync_startup=False,
    )
    fake_icon_cancel = FakeTrayIcon()
    app_cancel = ExpeditionTrayApp(orchestrator=orchestrator_cancel, folder_picker=lambda: None)
    app_cancel.icon = fake_icon_cancel
    harness_cancel = HeadlessTrayHarness(menu=app_cancel.create_menu(), mock_icon=fake_icon_cancel)

    harness_cancel.invoke("Select Game Folder...")
    app_cancel.action_exit()

    assert installer_cancel.install_call_count == 0
    assert orchestrator_cancel.is_bridge_installed() is False


@pytest.mark.unit
def test_tray_app_action_exit_cumulative_monotonic_deadline_deterministic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifies action_exit() uses orchestrator.monotonic_provider() and clamps remaining timeout to 0.0."""
    clock = DualClockHarness(initial_monotonic=500.0)
    worker1_started = threading.Event()
    release_worker1 = threading.Event()
    release_worker2 = threading.Event()
    worker2_done = threading.Event()
    monotonic_calls = 0
    recorded_timeouts: list[float | None] = []
    orig_join = threading.Thread.join

    def _recording_join(self: threading.Thread, timeout: float | None = None) -> None:
        if self.name in {"TrayToggleBridgeWorker", "TrayInstallBridgeWorker"}:
            recorded_timeouts.append(timeout)
        orig_join(self, timeout=timeout)

    monkeypatch.setattr(threading.Thread, "join", _recording_join)

    class _TwoWorkerInstaller(FakeBridgeInstaller):
        @override
        def install_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            self.install_call_count += 1
            if self.install_call_count == 1:
                worker1_started.set()
                release_worker1.wait(timeout=3.0)
                clock.advance(1.5)
                self.installed = True
                return True, "Installed"
            release_worker2.wait(timeout=3.0)
            self.installed = True
            worker2_done.set()
            return True, "Installed"

    def _tracked_monotonic() -> float:
        nonlocal monotonic_calls
        monotonic_calls += 1
        if monotonic_calls == 2:
            release_worker1.set()
        return clock.monotonic_clock()

    installer = _TwoWorkerInstaller(installed=False)
    orchestrator = AppOrchestrator(
        settings_service=SettingsService(tmp_path / "settings.json"),
        detector=GameDetector(bridge_provider=None),
        bridge_installer=installer,
        startup_service=FakeStartupService(),
        updater=FakeUpdater(),
        auto_install_bridge=False,
        sync_startup=False,
        monotonic_provider=_tracked_monotonic,
        epoch_provider=clock.epoch_clock,
    )
    app = ExpeditionTrayApp(
        orchestrator=orchestrator,
        folder_picker=lambda: str(tmp_path / "Game" / "Win64"),
        exit_join_timeout=1.0,
    )
    fake_icon = FakeTrayIcon()
    app.icon = fake_icon
    harness = HeadlessTrayHarness(menu=app.create_menu(), mock_icon=fake_icon)

    try:
        harness.invoke("Combat Bridge")
        assert worker1_started.wait(timeout=2.0)

        # Spawn second real worker serialized behind _bridge_io_lock
        harness.invoke("Select Game Folder...")

        t0 = time.monotonic()
        app.action_exit()
        wall_elapsed = time.monotonic() - t0

        assert monotonic_calls >= 3
        assert len(recorded_timeouts) == 2
        assert recorded_timeouts[0] == pytest.approx(1.0)
        assert recorded_timeouts[1] is not None
        assert recorded_timeouts[1] >= 0.0
        assert recorded_timeouts[1] == pytest.approx(0.0)
        assert wall_elapsed < 0.25, (
            f"Expected clamped 0.0 join for worker 2, took {wall_elapsed:.3f}s"
        )
        assert worker2_done.is_set() is False
    finally:
        release_worker1.set()
        release_worker2.set()
        worker2_done.wait(timeout=2.0)


@pytest.mark.integration
def test_tray_app_action_exit_cumulative_deadline_real_threads(tmp_path: Path) -> None:
    """Verifies action_exit() bounds total join wait across 2 blocked workers to ~0.20s (not 2*0.20s)."""
    worker1_started = threading.Event()
    release_all = threading.Event()
    done_count = 0
    done_cond = threading.Condition()

    class _BlockedTwoWorkerInstaller(FakeBridgeInstaller):
        @override
        def install_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            nonlocal done_count
            del win64_dir
            self.install_call_count += 1
            if self.install_call_count == 1:
                worker1_started.set()
            release_all.wait(timeout=5.0)
            self.installed = True
            with done_cond:
                done_count += 1
                done_cond.notify_all()
            return True, "Installed"

    orchestrator = AppOrchestrator(
        settings_service=SettingsService(tmp_path / "settings.json"),
        detector=GameDetector(bridge_provider=None),
        bridge_installer=_BlockedTwoWorkerInstaller(installed=False),
        startup_service=FakeStartupService(),
        updater=FakeUpdater(),
        auto_install_bridge=False,
        sync_startup=False,
    )
    app = ExpeditionTrayApp(
        orchestrator=orchestrator,
        folder_picker=lambda: str(tmp_path / "Game" / "Win64"),
        exit_join_timeout=0.20,
    )
    fake_icon = FakeTrayIcon()
    app.icon = fake_icon
    harness = HeadlessTrayHarness(menu=app.create_menu(), mock_icon=fake_icon)

    try:
        harness.invoke("Combat Bridge")
        assert worker1_started.wait(timeout=2.0)
        harness.invoke("Select Game Folder...")

        t0 = time.monotonic()
        app.action_exit()
        elapsed = time.monotonic() - t0

        assert 0.16 <= elapsed < 0.36, f"Expected cumulative ~0.20s deadline, got {elapsed:.3f}s"
    finally:
        release_all.set()
        with done_cond:
            done_cond.wait_for(lambda: done_count == 2, timeout=2.0)


@pytest.mark.unit
def test_tray_app_folder_picker_exception_returns_none_and_skips_install(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Raising folder_picker must log a warning, return None, and skip bridge installation."""
    installer = FakeBridgeInstaller(installed=False)
    orchestrator = AppOrchestrator(
        settings_service=SettingsService(tmp_path / "settings.json"),
        detector=GameDetector(bridge_provider=None),
        bridge_installer=installer,
        startup_service=FakeStartupService(),
        updater=FakeUpdater(),
        auto_install_bridge=False,
        sync_startup=False,
    )

    def _exploding_picker() -> str | None:
        raise RuntimeError("Tkinter/Shell32 dialog crashed")

    fake_icon = FakeTrayIcon()
    app = ExpeditionTrayApp(orchestrator=orchestrator, folder_picker=_exploding_picker)
    app.icon = fake_icon
    harness = HeadlessTrayHarness(menu=app.create_menu(), mock_icon=fake_icon)

    with caplog.at_level(logging.WARNING, logger="expedition33_rpc.ui.tray_app"):
        assert app.prompt_folder_selection() is None
        assert "Folder picker failed" in caplog.text

        harness.invoke("Select Game Folder...")
        app.action_exit()

    assert installer.install_call_count == 0
    assert orchestrator.is_bridge_installed() is False
    assert len(fake_icon.notifications) == 0


@pytest.mark.unit
def test_tray_app_toggle_bridge_worker_exception_still_refreshes_menu(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Worker exception in toggle_bridge must still log error and trigger icon.update_menu()."""

    class ExplodingBridgeInstaller(FakeBridgeInstaller):
        @override
        def install_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]:
            del win64_dir
            raise RuntimeError("Unexpected installer failure")

    installer = ExplodingBridgeInstaller(installed=False)
    orchestrator = AppOrchestrator(
        settings_service=SettingsService(tmp_path / "settings.json"),
        detector=GameDetector(bridge_provider=None),
        bridge_installer=installer,
        startup_service=FakeStartupService(),
        updater=FakeUpdater(),
        auto_install_bridge=False,
        sync_startup=False,
    )
    fake_icon = FakeTrayIcon()
    app = ExpeditionTrayApp(orchestrator=orchestrator, exit_join_timeout=0.08)
    app.icon = fake_icon
    harness = HeadlessTrayHarness(menu=app.create_menu(), mock_icon=fake_icon)

    with caplog.at_level(logging.ERROR, logger="expedition33_rpc.ui.tray_app"):
        harness.invoke("Combat Bridge")
        app.action_exit()

    assert "Bridge toggle failed" in caplog.text
    assert fake_icon.update_menu_calls >= 1


@pytest.mark.unit
def test_tray_app_run_initializes_icon_before_orchestrator_start(tmp_path: Path) -> None:
    """Verifies run() constructs self.icon before orchestrator.start() so early events are not lost."""
    clock = DualClockHarness()
    rpc_manager = DiscordRPCManager(
        client=DiscordIPCClient(
            client_id="1552405358503272468",
            transport=DiscordPipeSimulator(auto_respond_set_activity=True),
        ),
        monotonic_provider=clock.monotonic_clock,
        epoch_provider=clock.epoch_clock,
    )
    icon_seen_at_start: list[Any] = []
    app_ref: list[ExpeditionTrayApp] = []
    menu_updated = threading.Event()
    created_icons: list[FakeTrayIcon] = []

    class _StartObservingUpdater(FakeUpdater):
        @override
        def check_in_background(
            self,
            delay_seconds: float = 0.0,
            on_complete: Any = None,
        ) -> None:
            if app_ref:
                icon_seen_at_start.append(app_ref[0].icon)
            super().check_in_background(delay_seconds=delay_seconds, on_complete=on_complete)

    with GameSessionSimulator(base_dir=tmp_path, pid=777, clock=clock) as session:
        session.start_game(pid=777).enter_zone("Level_Main_OldLumiere")
        orchestrator = AppOrchestrator(
            detector=session.detector,
            rpc_manager=rpc_manager,
            bridge_installer=FakeBridgeInstaller(),
            startup_service=FakeStartupService(),
            updater=_StartObservingUpdater(),
            auto_install_bridge=False,
            sync_startup=False,
            settings_service=SettingsService(tmp_path / "settings.json"),
            polling_interval=0.05,
            idle_polling_interval=0.05,
            monotonic_provider=clock.monotonic_clock,
            epoch_provider=clock.epoch_clock,
        )

        def _on_run(_icon: FakeTrayIcon) -> None:
            try:
                assert menu_updated.wait(timeout=2.0)
            finally:
                app.action_exit()

        app = ExpeditionTrayApp(
            orchestrator=orchestrator,
            icon_factory=FakeTrayIcon.factory(
                created=created_icons,
                on_update_menu=lambda _ic: menu_updated.set(),
                on_run=_on_run,
            ),
        )
        app_ref.append(app)
        try:
            app.run()
        finally:
            orchestrator.stop()

    assert len(created_icons) == 1
    assert len(icon_seen_at_start) == 1
    assert icon_seen_at_start[0] is created_icons[0]
    assert created_icons[0].run_called is True
    assert created_icons[0].stop_called is True
    assert created_icons[0].update_menu_calls >= 1
    assert "Old Lumière" in created_icons[0].title
    assert created_icons[0].title_history


@pytest.mark.unit
def test_tray_app_run_default_icon_factory_uses_pystray(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifies run() uses pystray.Icon when icon_factory is None."""
    created: list[FakeTrayIcon] = []
    orchestrator = AppOrchestrator(
        settings_service=SettingsService(tmp_path / "settings.json"),
        detector=GameDetector(bridge_provider=None),
        bridge_installer=FakeBridgeInstaller(),
        startup_service=FakeStartupService(),
        updater=FakeUpdater(),
        auto_install_bridge=False,
        sync_startup=False,
        polling_interval=0.05,
        idle_polling_interval=0.05,
    )
    app = ExpeditionTrayApp(orchestrator=orchestrator, exit_join_timeout=0.08)
    icon_ready_at_run = False

    def _on_run(ic: FakeTrayIcon) -> None:
        nonlocal icon_ready_at_run
        icon_ready_at_run = app.icon is ic and orchestrator.running is True
        app.action_exit()

    monkeypatch.setattr(
        "expedition33_rpc.ui.tray_app.pystray.Icon",
        FakeTrayIcon.factory(created=created, on_run=_on_run),
    )
    try:
        app.run()
    finally:
        orchestrator.stop()

    assert len(created) == 1
    assert icon_ready_at_run is True
    assert created[0].run_called is True
    assert created[0].stop_called is True
