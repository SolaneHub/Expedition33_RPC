from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from typing import Protocol

import expedition33_rpc.core.orchestrator as orchestrator_module
import expedition33_rpc.ui.tray_app as tray_app_module
from expedition33_rpc.core.platform import SingleInstanceLock
from expedition33_rpc.core.settings import SettingsService
from expedition33_rpc.core.smoke import run_smoke_test


class RunnableApp(Protocol):
    """Protocol for an application shell runnable from main()."""

    def run(self) -> None: ...


def main(
    argv: Sequence[str] | None = None,
    *,
    is_running_check: Callable[[], bool] | None = None,
    release_lock: Callable[[], None] | None = None,
    settings_service: SettingsService | None = None,
    orchestrator: orchestrator_module.AppOrchestrator | None = None,
    app_factory: Callable[[orchestrator_module.AppOrchestrator], RunnableApp] | None = None,
) -> None:
    """Application entry point."""
    args = sys.argv if argv is None else argv
    if "--smoke-test" in args:
        run_smoke_test()

    instance_lock = SingleInstanceLock()
    check_running = (
        (lambda: not instance_lock.acquire()) if is_running_check is None else is_running_check
    )
    if check_running():
        sys.exit(0)

    cleanup_lock = instance_lock.release if release_lock is None else release_lock
    try:
        active_settings = SettingsService() if settings_service is None else settings_service
        active_orchestrator = (
            orchestrator_module.AppOrchestrator(
                auto_install_bridge=True,
                sync_startup=True,
                settings_service=active_settings,
            )
            if orchestrator is None
            else orchestrator
        )

        make_app = tray_app_module.ExpeditionTrayApp if app_factory is None else app_factory
        app = make_app(active_orchestrator)
        app.run()
    finally:
        cleanup_lock()
