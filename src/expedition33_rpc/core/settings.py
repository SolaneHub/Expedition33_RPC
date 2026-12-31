"""Settings management for Expedition 33 RPC."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, cast

SETTINGS_SCHEMA_VERSION: int = 1


def get_default_settings_dir() -> Path:
    """Returns the platform-appropriate configuration directory."""
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    else:
        xdg_config = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg_config) if xdg_config else Path.home() / ".config"
    return base / "Expedition33_RPC"


class SettingsService:
    """Manages persistent JSON configuration for application settings."""

    def __init__(
        self,
        path: str | Path | None = None,
    ) -> None:
        self.path = Path(path) if path is not None else get_default_settings_dir() / "settings.json"
        self._anti_spoiler: bool = False
        self._raw_data: dict[str, Any] = {}
        self._lock = threading.RLock()
        with contextlib.suppress(Exception):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.load()

    def load(self) -> bool:
        """Loads settings from the JSON configuration file, falling back to defaults."""
        with self._lock:
            if self.path.is_file():
                with contextlib.suppress(OSError, json.JSONDecodeError, ValueError):
                    raw_loaded: object = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw_loaded, dict):
                        typed_loaded = {
                            str(k): v for k, v in cast("dict[object, object]", raw_loaded).items()
                        }
                        self._raw_data = typed_loaded
                        self._anti_spoiler = bool(typed_loaded.get("anti_spoiler", False))
                        return self._anti_spoiler
            self._raw_data = {}
            self._anti_spoiler = False
            return self._anti_spoiler

    def _save(self) -> bool:
        """Saves current settings atomically to the JSON configuration file."""
        with self._lock:
            tmp_path: Path | None = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self.path.is_file():
                    with contextlib.suppress(Exception):
                        loaded: object = json.loads(self.path.read_text(encoding="utf-8"))
                        if isinstance(loaded, dict):
                            merged = {
                                str(k): v for k, v in cast("dict[object, object]", loaded).items()
                            }
                            merged.update(self._raw_data)
                            self._raw_data = merged

                payload = dict(self._raw_data)
                payload["schema_version"] = SETTINGS_SCHEMA_VERSION
                payload["anti_spoiler"] = self._anti_spoiler
                data_str = json.dumps(payload, indent=2)

                tmp_path = self.path.with_suffix(f".tmp_{os.getpid()}_{threading.get_ident()}")
                tmp_path.write_text(data_str, encoding="utf-8")
                tmp_path.replace(self.path)
            except OSError:
                if tmp_path is not None:
                    with contextlib.suppress(OSError):
                        if tmp_path.exists():
                            tmp_path.unlink()
                return False
            else:
                return True

    def is_anti_spoiler_enabled(self) -> bool:
        """Checks if anti-spoiler mode is enabled."""
        with self._lock:
            return self._anti_spoiler

    def set_anti_spoiler_enabled(self, enabled: bool) -> bool:
        """Persists anti-spoiler setting to the configuration file."""
        with self._lock:
            old_val = self._anti_spoiler
            self._anti_spoiler = bool(enabled)
            if not self._save():
                self._anti_spoiler = old_val
                return False
            return True

    def toggle_anti_spoiler(self) -> bool:
        """Toggles anti-spoiler mode and persists the new state."""
        with self._lock:
            target = not self._anti_spoiler
            if self.set_anti_spoiler_enabled(target):
                return target
            return self._anti_spoiler


__all__ = ["SETTINGS_SCHEMA_VERSION", "SettingsService", "get_default_settings_dir"]
