"""Game detection, timer state machine, and domain data."""

from expedition33_rpc.detection.bridge_provider import BridgeStateProvider
from expedition33_rpc.detection.detector import (
    GameDetector,
    GameState,
)
from expedition33_rpc.detection.game_data import (
    get_endless_tower_trials,
    get_target_process_names,
)
from expedition33_rpc.detection.normalization import (
    format_checkpoint_tag,
    format_enemy_name,
    format_zone_name,
    resolve_tower_trial,
    strip_accents,
)
from expedition33_rpc.detection.steam_resolver import SteamCompatResolver
from expedition33_rpc.detection.timer_tracker import ZoneTimerTracker

__all__ = [
    "BridgeStateProvider",
    "GameDetector",
    "GameState",
    "SteamCompatResolver",
    "ZoneTimerTracker",
    "format_checkpoint_tag",
    "format_enemy_name",
    "format_zone_name",
    "get_endless_tower_trials",
    "get_target_process_names",
    "resolve_tower_trial",
    "strip_accents",
]
