from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from expedition33_rpc.detection.steam_resolver import SteamCompatResolver


class GameLanguageReader:
    """Reads configured UI language from GameUserSettings.ini with mtime caching and interval throttling."""

    def __init__(
        self,
        steam_resolver: SteamCompatResolver,
        monotonic_provider: Callable[[], float],
        game_user_settings_path: Path | str | None = None,
    ) -> None:
        self._steam_resolver = steam_resolver
        self._monotonic_provider = monotonic_provider
        self._game_user_settings_path: Path | None = (
            Path(game_user_settings_path) if game_user_settings_path else None
        )
        self._cached_language: str = "en"
        self._last_ini_mtime: float | None = None
        self._last_ini_path: Path | None = None
        self._last_check_time: float = -float("inf")

    @property
    def cached_language(self) -> str:
        return self._cached_language

    def get_language(
        self,
        ini_path: Path | str | None = None,
        force: bool = False,
        now_monotonic: float | None = None,
    ) -> str:
        current_time = self._monotonic_provider() if now_monotonic is None else now_monotonic
        if not force and ini_path is None and (current_time - self._last_check_time < 5.0):
            return self._cached_language

        self._last_check_time = current_time
        target_ini = (
            ini_path
            or self._game_user_settings_path
            or self._steam_resolver.resolve_game_user_settings_path()
        )
        if target_ini is None:
            target_ini = os.path.expandvars(
                r"%LOCALAPPDATA%\Sandfall\Saved\Config\Windows\GameUserSettings.ini"
            )
        ini_file = Path(target_ini)
        with contextlib.suppress(OSError, ValueError):
            if ini_file.is_file():
                current_mtime = ini_file.stat().st_mtime
                if self._last_ini_path == ini_file and self._last_ini_mtime == current_mtime:
                    return self._cached_language

                lang = "en"
                with open(ini_file, encoding="utf-8", errors="ignore") as f:
                    for raw_line in f:
                        line = raw_line.strip()
                        if line.startswith("Language="):
                            val = line.split("=", 1)[1].strip().strip('"').strip("'").lower()
                            if val:
                                lang = val
                                break
                self._cached_language = lang
                self._last_ini_mtime = current_mtime
                self._last_ini_path = ini_file
                return lang
        return self._cached_language
