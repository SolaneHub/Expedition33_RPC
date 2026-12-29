from __future__ import annotations

import logging
import os
import sys
from typing import Any

from expedition33_rpc.core.platform import (
    winreg,
    winreg_delete_value,
    winreg_read_value,
    winreg_set_value,
)

logger = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "Expedition33_DiscordRPC"


def get_current_executable_command() -> str:
    """Returns the formatted command to execute this application on startup."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    # On non-frozen Windows, prefer pythonw.exe if available to avoid opening a console window
    py_exe = sys.executable
    pyw_candidate = os.path.join(os.path.dirname(py_exe), "pythonw.exe")
    target_py = pyw_candidate if os.path.exists(pyw_candidate) else py_exe
    return f'"{target_py}" -m expedition33_rpc'


def is_startup_enabled(registry: Any = winreg) -> bool:
    """Checks if the application is registered to run on Windows startup and the target binary exists."""
    if registry is None:
        return False
    val = winreg_read_value(
        getattr(registry, "HKEY_CURRENT_USER", None), RUN_KEY, APP_NAME, winreg_module=registry
    )
    if not val:
        return False
    raw = val.strip()
    if raw.startswith('"'):
        parts = raw.split('"')
        clean_path = parts[1] if len(parts) > 1 else raw.strip('"')
    else:
        clean_path = raw.split()[0] if " " in raw else raw
    return os.path.exists(clean_path)


def set_startup_enabled(enable: bool, registry: Any = winreg) -> bool:
    """Enables or disables automatic startup with Windows."""
    if registry is None:
        return False
    hkey = getattr(registry, "HKEY_CURRENT_USER", None)
    if enable:
        cmd = get_current_executable_command()
        return winreg_set_value(hkey, RUN_KEY, APP_NAME, cmd, winreg_module=registry)
    return winreg_delete_value(hkey, RUN_KEY, APP_NAME, winreg_module=registry)


def sync_startup_path(registry: Any = winreg) -> None:
    """If startup is enabled, ensures the registered path matches the current location of the executable."""
    if registry is None:
        return
    val = winreg_read_value(
        getattr(registry, "HKEY_CURRENT_USER", None), RUN_KEY, APP_NAME, winreg_module=registry
    )

    if val:
        current_cmd = get_current_executable_command()
        if val.strip() != current_cmd.strip():
            set_startup_enabled(True, registry=registry)
            logger.info("[Startup] Synced startup path to: %s", current_cmd)


def toggle_startup(registry: Any = winreg) -> bool:
    """Toggles the current Windows startup state and returns the resulting state."""
    new_state = not is_startup_enabled(registry=registry)
    if not set_startup_enabled(new_state, registry=registry):
        return is_startup_enabled(registry=registry)
    return new_state


__all__ = [
    "APP_NAME",
    "RUN_KEY",
    "get_current_executable_command",
    "is_startup_enabled",
    "set_startup_enabled",
    "sync_startup_path",
    "toggle_startup",
]
