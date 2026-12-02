"""Headless application orchestrator coordinating telemetry, presence, updates, and settings."""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

import expedition33_rpc.core.startup as startup
import expedition33_rpc.integrations.bridge_installer as bridge_installer_module
from expedition33_rpc.core.presence import build_presence_payload
from expedition33_rpc.core.settings import SettingsService
from expedition33_rpc.detection.bridge_provider import BridgeStateProvider
from expedition33_rpc.detection.detector import GameDetector, GameState
from expedition33_rpc.detection.save_reader import SaveFileReader
from expedition33_rpc.integrations.discord_rpc import DiscordRPCManager
from expedition33_rpc.integrations.updater import AppUpdater, UpdateInfo, UpdateState

logger = logging.getLogger(__name__)


@runtime_checkable
class BridgeInstallerProtocol(Protocol):
    """Protocol defining the bridge installer operations."""

    def find_game_win64_directory(
        self,
        target_process_names: Iterable[str] | str | None = None,
        known_win64_dir: Path | str | None = None,
        known_exe_path: Path | str | None = None,
    ) -> str | None: ...

    def is_bridge_installed(self, win64_dir: Path | str | None = None) -> bool: ...

    def install_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]: ...

    def uninstall_bridge(self, win64_dir: Path | str | None = None) -> tuple[bool, str]: ...


@runtime_checkable
class StartupProtocol(Protocol):
    """Protocol defining Windows autostart management operations."""

    def is_startup_enabled(self) -> bool: ...

    def set_startup_enabled(self, enable: bool) -> bool: ...

    def sync_startup_path(self) -> None: ...

    def toggle_startup(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class OrchestratorStatus:
    running: bool
    game_state: GameState
    rpc_connected: bool
    anti_spoiler: bool
    bridge_installed: bool
    startup_enabled: bool
    update_available: bool
    updater_status: str


@runtime_checkable
class UpdaterProtocol(Protocol):
    """Protocol defining update checker lifecycle and status operations."""

    state: UpdateState
    available_update: UpdateInfo | None
    error_message: str | None

    def cancel(self) -> None: ...

    def join(self, timeout: float | None = None) -> None: ...

    def check_in_background(
        self,
        delay_seconds: float = ...,
        on_complete: Callable[[UpdateInfo | None], None] | None = ...,
    ) -> None: ...

    def open_release_page(self) -> bool: ...

    def get_status_text(self) -> str: ...


@dataclass(frozen=True, slots=True)
class OrchestratorConfig:
    """Lightweight runtime configuration bundle for AppOrchestrator."""

    auto_install_bridge: bool = False
    sync_startup: bool = False
    polling_interval: float = 2.0
    idle_polling_interval: float | None = None
    on_state_change: Callable[[GameState, bool], None] | None = None
    on_update_available: Callable[[UpdateInfo], None] | None = None


@dataclass(frozen=True, slots=True)
class OrchestratorDeps:
    """Lightweight dependency bundle for AppOrchestrator."""

    detector: GameDetector | None = None
    rpc_manager: DiscordRPCManager | None = None
    updater: UpdaterProtocol | None = None
    settings_service: SettingsService | None = None
    bridge_installer: BridgeInstallerProtocol | None = None
    startup_service: StartupProtocol | None = None
    monotonic_provider: Callable[[], float] | None = None
    epoch_provider: Callable[[], float] | None = None


class AppOrchestrator:
    """Headless controller coordinating telemetry detection, Discord RPC, auto-updates, and settings."""

    settings_service: SettingsService
    detector: GameDetector
    updater: UpdaterProtocol
    bridge_installer: BridgeInstallerProtocol
    startup_service: StartupProtocol
    rpc_manager: DiscordRPCManager

    def __init__(
        self,
        detector: GameDetector | None = None,
        rpc_manager: DiscordRPCManager | None = None,
        updater: UpdaterProtocol | None = None,
        settings_service: SettingsService | None = None,
        bridge_installer: BridgeInstallerProtocol | None = None,
        startup_service: StartupProtocol | None = None,
        auto_install_bridge: bool = False,
        sync_startup: bool = False,
        on_state_change: Callable[[GameState, bool], None] | None = None,
        on_update_available: Callable[[UpdateInfo], None] | None = None,
        polling_interval: float = 2.0,
        idle_polling_interval: float | None = None,
        monotonic_provider: Callable[[], float] | None = None,
        epoch_provider: Callable[[], float] | None = None,
        *,
        config: OrchestratorConfig | None = None,
        deps: OrchestratorDeps | None = None,
    ):
        if config is not None:
            auto_install_bridge = config.auto_install_bridge
            sync_startup = config.sync_startup
            polling_interval = config.polling_interval
            idle_polling_interval = config.idle_polling_interval
            on_state_change = config.on_state_change
            on_update_available = config.on_update_available
        if deps is not None:
            detector = deps.detector
            rpc_manager = deps.rpc_manager
            updater = deps.updater
            settings_service = deps.settings_service
            bridge_installer = deps.bridge_installer
            startup_service = deps.startup_service
            monotonic_provider = deps.monotonic_provider
            epoch_provider = deps.epoch_provider
        self.settings_service = (
            settings_service if settings_service is not None else SettingsService()
        )
        self.monotonic_provider = (
            monotonic_provider if monotonic_provider is not None else time.monotonic
        )
        self.epoch_provider = epoch_provider if epoch_provider is not None else time.time
        self.detector = (
            detector
            if detector is not None
            else GameDetector(
                bridge_provider=BridgeStateProvider(
                    epoch_provider=self.epoch_provider,
                    monotonic_provider=self.monotonic_provider,
                ),
                save_reader=SaveFileReader(),
                monotonic_provider=self.monotonic_provider,
                epoch_provider=self.epoch_provider,
            )
        )
        self.updater: UpdaterProtocol = updater if updater is not None else AppUpdater()
        self.bridge_installer: BridgeInstallerProtocol = (
            bridge_installer if bridge_installer is not None else bridge_installer_module
        )
        self.startup_service: StartupProtocol = (
            startup_service if startup_service is not None else startup
        )

        self.auto_install_bridge = auto_install_bridge
        self.sync_startup = sync_startup
        self.polling_interval = polling_interval
        self.idle_polling_interval: float = (
            idle_polling_interval
            if idle_polling_interval is not None
            else (max(polling_interval, 5.0) if polling_interval >= 1.0 else polling_interval)
        )

        # Threading and deterministic shutdown
        self._stop_event = threading.Event()
        self.running = False
        self.worker_thread: threading.Thread | None = None

        # RPC manager with stop predicate injection
        if rpc_manager is not None:
            self.rpc_manager = rpc_manager
            if self.rpc_manager.is_stopping is None:
                self.rpc_manager.is_stopping = self._is_stopping
        else:
            self.rpc_manager = DiscordRPCManager(
                is_stopping=self._is_stopping,
                monotonic_provider=self.monotonic_provider,
                epoch_provider=self.epoch_provider,
            )

        self._subscribers_lock = threading.Lock()
        self._bridge_lock = threading.Lock()
        self._bridge_io_lock = threading.Lock()
        self._state_subscribers: list[Callable[[GameState, bool], None]] = []
        self._update_available_subscribers: list[Callable[[UpdateInfo], None]] = []

        if on_state_change is not None:
            self.subscribe_state_change(on_state_change)
        if on_update_available is not None:
            self.subscribe_update_available(on_update_available)

        # Current state - immutable GameState DTO, assignment is atomic
        self.current_state = GameState()

        self.bridge_install_cooldown: float = 30.0
        self.last_bridge_install_attempt: float = -float("inf")
        self._bridge_install_thread: threading.Thread | None = None

        self._bridge_installed: bool = False
        self._bridge_state_seq: int = 0

        if self.sync_startup:
            self.startup_service.sync_startup_path()

    def subscribe_state_change(
        self, callback: Callable[[GameState, bool], None]
    ) -> Callable[[], None]:
        """Subscribes a listener to game presence state changes and returns an unsubscribe callable."""
        with self._subscribers_lock:
            if callback not in self._state_subscribers:
                self._state_subscribers.append(callback)

        def unsubscribe() -> None:
            with self._subscribers_lock:
                if callback in self._state_subscribers:
                    self._state_subscribers.remove(callback)

        return unsubscribe

    def subscribe_update_available(
        self, callback: Callable[[UpdateInfo], None]
    ) -> Callable[[], None]:
        """Subscribes a listener to update available notifications and returns an unsubscribe callable."""
        with self._subscribers_lock:
            if callback not in self._update_available_subscribers:
                self._update_available_subscribers.append(callback)

        def unsubscribe() -> None:
            with self._subscribers_lock:
                if callback in self._update_available_subscribers:
                    self._update_available_subscribers.remove(callback)

        return unsubscribe

    def _is_stopping(self) -> bool:
        return self._stop_event.is_set()

    def on_update_check_complete(self, update_info: UpdateInfo | None) -> None:
        if update_info is None:
            return

        with self._subscribers_lock:
            subs = list(self._update_available_subscribers)

        for subscriber in subs:
            try:
                subscriber(update_info)
            except Exception as e:
                logger.error("Update subscriber error: %s", e)

    def install_bridge_to(self, folder: str | Path) -> tuple[bool, str]:
        """Atomically installs the bridge to the specified folder and updates internal state."""
        try:
            target_path = Path(folder) if isinstance(folder, str) else folder
            with self._bridge_io_lock:
                success, msg = self.bridge_installer.install_bridge(target_path)
                if success:
                    with self._bridge_lock:
                        self._bridge_installed = True
                        self._bridge_state_seq += 1
                return success, msg
        except Exception as e:
            return False, f"Bridge installation error: {e}"

    def _notify_state_change(self, state: GameState, anti_spoiler: bool) -> None:
        """Snapshots state subscribers under lock and invokes callbacks outside lock."""
        with self._subscribers_lock:
            subs = list(self._state_subscribers)

        for sub in subs:
            try:
                sub(state, anti_spoiler)
            except Exception as e:
                logger.error("State subscriber error: %s", e)

    def check_and_auto_install_bridge(
        self,
        now_monotonic: float | None = None,
        known_win64_dir: str | None = None,
        known_exe_path: str | None = None,
    ) -> bool:
        """Checks game installation directory and automatically deploys the bridge mod with deterministic cooldown."""
        current_time = self.monotonic_provider() if now_monotonic is None else now_monotonic
        with self._bridge_io_lock:
            with self._bridge_lock:
                if current_time - self.last_bridge_install_attempt < self.bridge_install_cooldown:
                    return False
                self.last_bridge_install_attempt = current_time

            try:
                target_dir = known_win64_dir or (
                    str(self.current_state.win64_dir) if self.current_state.win64_dir else None
                )
                target_exe = known_exe_path or self.current_state.exe_path
                game_dir = self.bridge_installer.find_game_win64_directory(
                    known_win64_dir=target_dir, known_exe_path=target_exe
                )
                if game_dir:
                    if self.bridge_installer.is_bridge_installed(game_dir):
                        with self._bridge_lock:
                            self._bridge_installed = True
                            self._bridge_state_seq += 1
                        return True

                    success, msg = self.bridge_installer.install_bridge(game_dir)
                    if success:
                        with self._bridge_lock:
                            self._bridge_installed = True
                            self._bridge_state_seq += 1
                        logger.info("Automatically deployed Combat Bridge to: %s", game_dir)
                        return True
                    else:
                        logger.error("Combat Bridge auto-install failed: %s", msg)
            except Exception as e:
                logger.error("Bridge auto-install check failed: %s", e)
            return False

    def step_update(self) -> GameState | None:
        """Executes a single synchronous telemetry polling and presence update tick."""
        if self._is_stopping():
            return None
        try:
            anti_spoiler = self.settings_service.is_anti_spoiler_enabled()
            prev_state = self.current_state
            state = self.detector.get_game_state()
            self.current_state = state

            if self._is_stopping():
                return None

            if state.is_running:
                payload = build_presence_payload(state, anti_spoiler=anti_spoiler)
                self.rpc_manager.update_presence(payload, pid=state.process_pid)
            else:
                self.rpc_manager.update_presence(None, pid=state.process_pid)

            # Event-driven bridge check on game process detection
            is_new_process = state.is_running and (
                not prev_state.is_running
                or state.process_pid != prev_state.process_pid
                or (
                    state.process_create_time is not None
                    and prev_state.process_create_time is not None
                    and state.process_create_time != prev_state.process_create_time
                )
            )

            if is_new_process and self.auto_install_bridge:
                self._notify_state_change(state, anti_spoiler)
                target_dir = state.win64_dir
                now_val = self.monotonic_provider()
                win64_dir_str = str(target_dir) if target_dir else None
                exe_path_val = state.exe_path

                def _async_install() -> None:
                    try:
                        installed = self.check_and_auto_install_bridge(
                            now_monotonic=now_val,
                            known_win64_dir=win64_dir_str,
                            known_exe_path=exe_path_val,
                        )
                        if installed and not self._is_stopping():
                            self._notify_state_change(
                                self.current_state,
                                self.settings_service.is_anti_spoiler_enabled(),
                            )
                    except Exception as e:
                        logger.error("Combat Bridge async auto-install failed: %s", e)

                with self._bridge_lock:
                    is_installing = bool(
                        self._bridge_install_thread and self._bridge_install_thread.is_alive()
                    )
                    if not is_installing and not self._is_stopping():
                        install_thread = threading.Thread(
                            target=_async_install,
                            name="BridgeAutoInstallerThread",
                            daemon=True,
                        )
                        self._bridge_install_thread = install_thread
                        install_thread.start()
            else:
                if is_new_process:
                    target_dir = state.win64_dir
                    with contextlib.suppress(Exception):
                        with self._bridge_lock:
                            seq_before = self._bridge_state_seq
                        installed = self.bridge_installer.is_bridge_installed(target_dir)
                        with self._bridge_lock:
                            if self._bridge_state_seq == seq_before:
                                self._bridge_installed = installed

                self._notify_state_change(state, anti_spoiler)

            return state
        except Exception as e:
            logger.error("Worker step error: %s", e)
            return None

    @property
    def current_polling_interval(self) -> float:
        """Adaptive polling interval: returns idle_polling_interval when idle, else polling_interval."""
        return (
            self.polling_interval if self.current_state.is_running else self.idle_polling_interval
        )

    def run_loop(self) -> None:
        """Background worker loop executing periodic step_update calls with adaptive idle backoff."""
        while self.running and not self._stop_event.is_set():
            self.step_update()
            if self._stop_event.wait(timeout=self.current_polling_interval):
                break

    @classmethod
    def from_config(
        cls,
        config: OrchestratorConfig | None = None,
        deps: OrchestratorDeps | None = None,
    ) -> AppOrchestrator:
        """Constructs an AppOrchestrator from OrchestratorConfig and OrchestratorDeps bundles."""
        return cls(config=config, deps=deps)

    def start(self) -> None:
        """Starts the background worker thread and checks for updates."""
        if self.running:
            return
        self._stop_event.clear()
        self.running = True
        self.worker_thread = threading.Thread(
            target=self.run_loop, name="OrchestratorWorkerThread", daemon=True
        )
        self.worker_thread.start()

        # Background update check (delayed 3s to prioritize initial game detection)
        self.updater.check_in_background(
            delay_seconds=3.0,
            on_complete=self.on_update_check_complete,
        )

    def stop(self) -> None:
        """Stops the orchestrator and disconnects RPC."""
        self.running = False
        self._stop_event.set()
        current = threading.current_thread()
        deadline = self.monotonic_provider() + 3.0

        if self.worker_thread is not None:
            if self.worker_thread is not current:
                self.worker_thread.join(timeout=max(0.0, deadline - self.monotonic_provider()))
            self.worker_thread = None

        with self._bridge_lock:
            install_thread = self._bridge_install_thread
            self._bridge_install_thread = None
        if install_thread is not None and install_thread is not current:
            install_thread.join(timeout=max(0.0, deadline - self.monotonic_provider()))

        with contextlib.suppress(Exception):
            self.updater.cancel()
        with contextlib.suppress(Exception):
            self.updater.join(timeout=max(0.0, deadline - self.monotonic_provider()))

        self.rpc_manager.disconnect()

    def join_bridge_install(self, timeout: float | None = None) -> bool:
        """Waits for any active background bridge install thread without stopping the orchestrator."""
        with self._bridge_lock:
            install_thread = self._bridge_install_thread
        if install_thread is None:
            return True
        if install_thread is threading.current_thread():
            return not install_thread.is_alive()
        join_timeout = max(0.0, timeout) if timeout is not None else None
        install_thread.join(timeout=join_timeout)
        return not install_thread.is_alive()

    def toggle_anti_spoiler(self) -> bool:
        """Toggles anti-spoiler configuration and flushes presence."""
        new_val = self.settings_service.toggle_anti_spoiler()
        self.rpc_manager.invalidate()
        return new_val

    def is_bridge_installed(self, force_probe: bool = False) -> bool:
        """Checks if the UE4SS Lua bridge mod is installed from in-memory cache in O(1)."""
        if force_probe:
            with contextlib.suppress(Exception):
                with self._bridge_lock:
                    seq_before = self._bridge_state_seq
                installed = self.bridge_installer.is_bridge_installed(self.current_state.win64_dir)
                with self._bridge_lock:
                    if self._bridge_state_seq == seq_before:
                        self._bridge_installed = installed
        with self._bridge_lock:
            return self._bridge_installed

    def is_startup_enabled(self) -> bool:
        """Checks if Windows autostart is enabled."""
        return self.startup_service.is_startup_enabled()

    def toggle_bridge(self) -> bool:
        """Installs or uninstalls the UE4SS Lua bridge mod."""
        with self._bridge_io_lock:
            with self._bridge_lock:
                self.last_bridge_install_attempt = -float("inf")
                currently_installed = self._bridge_installed
            target_dir = self.current_state.win64_dir
            if currently_installed:
                success, _msg = self.bridge_installer.uninstall_bridge(target_dir)
                with self._bridge_lock:
                    if success:
                        self._bridge_installed = False
                        self._bridge_state_seq += 1
                    return self._bridge_installed
            else:
                success, _msg = self.bridge_installer.install_bridge(target_dir)
                with self._bridge_lock:
                    if success:
                        self._bridge_installed = True
                        self._bridge_state_seq += 1
                    return self._bridge_installed

    def toggle_startup(self) -> bool:
        """Toggles Windows autostart configuration."""
        return self.startup_service.toggle_startup()

    def trigger_update_action(self) -> None:
        """Opens GitHub releases if an update is available, or requests immediate background check."""
        if self.updater.state == UpdateState.AVAILABLE:
            self.updater.open_release_page()
        elif self.updater.state in (
            UpdateState.IDLE,
            UpdateState.UP_TO_DATE,
            UpdateState.ERROR,
        ):
            self.updater.check_in_background(
                delay_seconds=0.0, on_complete=self.on_update_check_complete
            )

    def get_status_snapshot(self) -> OrchestratorStatus:
        """Returns an exposed status snapshot across all orchestrator subsystems."""
        return OrchestratorStatus(
            running=self.running,
            game_state=self.current_state,
            rpc_connected=self.rpc_manager.is_connected,
            anti_spoiler=self.settings_service.is_anti_spoiler_enabled(),
            bridge_installed=self.is_bridge_installed(),
            startup_enabled=self.is_startup_enabled(),
            update_available=self.updater.state == UpdateState.AVAILABLE,
            updater_status=self.updater.get_status_text(),
        )


__all__ = [
    "AppOrchestrator",
    "BridgeInstallerProtocol",
    "OrchestratorStatus",
    "StartupProtocol",
    "UpdaterProtocol",
]
