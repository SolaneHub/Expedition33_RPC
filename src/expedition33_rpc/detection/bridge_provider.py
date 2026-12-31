from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol, cast

from expedition33_rpc.core.platform import read_file_shared_text as _read_file_shared_text
from expedition33_rpc.detection.steam_resolver import SteamCompatResolver

if TYPE_CHECKING:
    from expedition33_rpc.detection.game_data import TowerTrial

type RawGameData = dict[str, Any]


class BridgeProviderProtocol(Protocol):
    """Protocol for bridge telemetry providers."""

    def read_bridge_status(self) -> RawGameData | None: ...

    def read_game_data(self, min_valid_timestamp: float | None = None) -> RawGameData | None: ...

    def reset(self) -> None: ...


class BridgeStateProvider:
    """Reads real-time in-game telemetry provided by the UE4SS Lua bridge mod via IPC JSON."""

    def __init__(
        self,
        paths: list[str] | None = None,
        grace_period: float = 2.5,
        epoch_provider: Callable[[], float] | None = None,
        monotonic_provider: Callable[[], float] | None = None,
    ) -> None:
        if paths is not None:
            self.paths = list(paths)
        else:
            self.paths = SteamCompatResolver().resolve_telemetry_candidates()
        self.grace_period = grace_period
        self.epoch_provider = epoch_provider if epoch_provider is not None else time.time
        self.monotonic_provider = (
            monotonic_provider if monotonic_provider is not None else time.monotonic
        )
        self._last_valid_data: RawGameData | None = None
        self._last_valid_monotonic: float = 0.0

    def reset(self) -> None:
        self._last_valid_data = None
        self._last_valid_monotonic = 0.0

    def read_bridge_status(self) -> dict[str, Any] | None:
        for p in self.paths:
            if not os.path.exists(p):
                continue
            for _attempt in range(6):
                try:
                    content = _read_file_shared_text(p).strip()
                    if content:
                        data: object = json.loads(content)
                        if isinstance(data, dict):
                            return cast("dict[str, Any]", data)
                except FileNotFoundError:
                    break
                except PermissionError, json.JSONDecodeError, UnicodeDecodeError, OSError:
                    continue
                except Exception:
                    break
        return None

    def _is_bridge_fresh(self, bridge: dict[str, Any], min_valid_timestamp: float | None) -> bool:
        bridge_ts = bridge.get("timestamp")
        if bridge_ts is None:
            return True
        now_epoch = self.epoch_provider()
        try:
            ts_val = float(bridge_ts)
        except Exception:
            return False
        if abs(now_epoch - ts_val) > 5.0:
            return False
        return not (min_valid_timestamp is not None and ts_val < (min_valid_timestamp - 10))

    @staticmethod
    def _parse_tower_trial(raw_trial: object) -> TowerTrial | None:
        if isinstance(raw_trial, list):
            trial_items = cast("list[Any]", raw_trial)
            if len(trial_items) == 2 and not any(isinstance(x, bool) for x in trial_items):
                try:
                    return (int(trial_items[0]), int(trial_items[1]))
                except ValueError, TypeError:
                    return None
            return None
        if isinstance(raw_trial, str) and raw_trial:
            return raw_trial
        return None

    @classmethod
    def _parse_bridge_payload(cls, bridge: dict[str, Any]) -> RawGameData:
        raw_zone = (
            bridge.get("raw_zone") if bridge.get("raw_zone") is not None else bridge.get("zone")
        )
        raw_enemy = bridge.get("enemy_name")
        raw_checkpoint = bridge.get("checkpoint")
        raw_floor = (
            bridge.get("floor") if bridge.get("floor") is not None else bridge.get("tower_floor")
        )
        raw_enemies = bridge.get("enemies")

        return {
            "raw_zone": str(raw_zone) if raw_zone is not None else "",
            "in_combat": bool(bridge.get("in_combat", False)),
            "enemy_name": str(raw_enemy) if (isinstance(raw_enemy, str) and raw_enemy) else "",
            "enemies": (
                [str(e) for e in cast("list[object]", raw_enemies) if e]
                if isinstance(raw_enemies, list)
                else []
            ),
            "tower_floor": (
                raw_floor
                if isinstance(raw_floor, int) and not isinstance(raw_floor, bool)
                else None
            ),
            "tower_trial": cls._parse_tower_trial(bridge.get("tower_trial")),
            "checkpoint": str(raw_checkpoint) if raw_checkpoint is not None else "",
        }

    def read_game_data(self, min_valid_timestamp: float | None = None) -> RawGameData | None:
        bridge = self.read_bridge_status()
        if bridge:
            if self._is_bridge_fresh(bridge, min_valid_timestamp):
                data = self._parse_bridge_payload(bridge)
                self._last_valid_data = data
                self._last_valid_monotonic = self.monotonic_provider()
                return data
            self._last_valid_data = None
            return None

        # Transient glitch grace period: use monotonic time for duration measurement
        monotonic_now = self.monotonic_provider()
        if (
            self._last_valid_data is not None
            and (monotonic_now - self._last_valid_monotonic) < self.grace_period
        ):
            return self._last_valid_data

        return None


__all__ = [
    "BridgeProviderProtocol",
    "BridgeStateProvider",
    "RawGameData",
]
