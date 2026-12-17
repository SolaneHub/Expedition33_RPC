"""Tests for presentation formatting, Discord payload limits, and TrayApp."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Generator
from pathlib import Path
from typing import override

import pytest
from tests.harness import (
    DiscordPipeSimulator,
    DualClockHarness,
    FakeBridgeInstaller,
    FakeProcess,
    FakeStartupService,
    FakeTrayIcon,
    FakeUpdater,
    GameSessionSimulator,
    HeadlessTrayHarness,
)

from expedition33_rpc.core.orchestrator import AppOrchestrator
from expedition33_rpc.core.presence import (
    DISCORD_MAX_FIELD_LENGTH,
    build_presence_payload,
    format_location_name,
    format_presence,
    truncate_presence_field,
)
from expedition33_rpc.core.settings import SettingsService
from expedition33_rpc.detection.detector import GameDetector, GameState
from expedition33_rpc.integrations.discord_rpc import (
    OP_FRAME,
    OP_HANDSHAKE,
    DiscordIPCClient,
    DiscordRPCManager,
)
from expedition33_rpc.integrations.updater import UpdateInfo, UpdateState
from expedition33_rpc.ui.presentation import (
    WIN32_MAX_TRAY_TITLE_LENGTH,
    format_tray_combat_status,
    format_tray_title,
    format_tray_zone_status,
)
from expedition33_rpc.ui.tray_app import ExpeditionTrayApp

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Presentation & Normalization Formatting
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("zone", "trial", "checkpoint", "lang", "expected"),
    [
        ("Endless Tower", (11, 2), "", "en", "Endless Tower (Stage 11, Trial 2)"),
        ("Torre Infinita", (11, 2), "", "it", "Torre Infinita (Fase 11, Prova 2)"),
        ("Endless Tower", "Floor 10", "", "en", "Endless Tower (Floor 10)"),
        ("Old Lumiere", None, "Manor Gardens", "en", "Old Lumiere (Manor Gardens)"),
    ],
)
def test_format_location_name(
    zone: str, trial: tuple[int, int] | str | None, checkpoint: str, lang: str, expected: str
) -> None:
    state = GameState.create(
        zone_name=zone, tower_stage_trial=trial, checkpoint_name=checkpoint, game_language=lang
    )
    assert format_location_name(state) == expected


def test_format_tray_title() -> None:
    gs = GameState.create
    cases = [
        (gs(is_running=False), False, "Expedition 33 RPC (Waiting for game...)"),
        (
            gs(is_running=True, raw_zone="Level_MainMenu", game_language="en"),
            False,
            "Expedition 33: In Main Menu (Title Screen)",
        ),
        (
            gs(is_running=True, raw_zone="Level_MainMenu", game_language="it"),
            False,
            "Expedition 33: Nel menu principale (Schermata dei titoli)",
        ),
        (
            gs(is_running=True, raw_zone="WBP_MM_MainMenu", game_language="en"),
            False,
            "Expedition 33: In Main Menu",
        ),
        (
            gs(is_running=True, in_combat=True, zone_name="Secret Area"),
            True,
            "Expedition 33: [Protected] (In Combat)",
        ),
        (
            gs(is_running=True, in_combat=False, zone_name="Secret Area"),
            True,
            "Expedition 33: [Protected] (Exploring)",
        ),
        (
            gs(is_running=True, in_combat=True, enemy_name="Boss", zone_name="Area"),
            False,
            "Expedition 33: Area (Fighting: Boss)",
        ),
        (
            gs(is_running=True, in_combat=False, zone_name="Area"),
            False,
            "Expedition 33: Area (Exploring)",
        ),
    ]
    for state, anti_spoiler, expected in cases:
        assert format_tray_title(state, anti_spoiler=anti_spoiler) == expected
    assert format_tray_title(None) == "Expedition 33 RPC (Waiting for game...)"
    for zone, enemy in [("", ""), ("   ", "   ")]:
        title = format_tray_title(gs(is_running=True, zone_name=zone, enemy_name=enemy))
        assert len(title) <= 127
        assert "Expedition 33:" in title


@pytest.mark.parametrize(
    ("in_combat", "zone_name", "enemy_name", "expected_prefix"),
    [
        (
            True,
            "Ancient Sanctuary",
            "ColossalEnemyBossName_" * 15,
            f"Expedition 33: Ancient Sanctuary (Fighting: {'ColossalEnemyBossName_' * 15})"[:124],
        ),
        (
            False,
            "ExtremelyLongForgottenAbyssalRuinsRegionName_" * 10,
            "",
            f"Expedition 33: {'ExtremelyLongForgottenAbyssalRuinsRegionName_' * 10} (Exploring)"[
                :124
            ],
        ),
        (
            True,
            "ExtremelyLongForgottenAbyssalRuinsRegionName_" * 10,
            "ColossalEnemyBossName_" * 15,
            None,
        ),
    ],
)
def test_format_tray_title_clamping_with_long_strings(
    in_combat: bool, zone_name: str, enemy_name: str, expected_prefix: str | None
) -> None:
    state = GameState.create(
        is_running=True, in_combat=in_combat, zone_name=zone_name, enemy_name=enemy_name
    )
    title = format_tray_title(state)
    assert len(title) <= WIN32_MAX_TRAY_TITLE_LENGTH
    assert len(title) == 127
    assert title.endswith("...")
    if expected_prefix is not None:
        assert title == f"{expected_prefix}..."


def test_format_tray_zone_and_combat_status() -> None:
    gs = GameState.create
    cases: list[tuple[GameState, bool, str | None, str]] = [
        (gs(is_running=False), False, "Location: --", "Status: --"),
        (
            gs(is_running=True, zone_name="Area", in_combat=True, enemy_name="Boss"),
            True,
            "Location: [Hidden - Anti-Spoiler]",
            "Status: In Combat",
        ),
        (
            gs(is_running=True, zone_name="Area", in_combat=True, enemy_name="Boss"),
            False,
            None,
            "Combat: Fighting Boss",
        ),
        (
            gs(is_running=True, raw_zone="Level_MainMenu", game_language="en"),
            False,
            "Location: In Main Menu",
            "Status: Title Screen",
        ),
        (
            gs(is_running=True, raw_zone="Level_MainMenu", game_language="en"),
            True,
            "Location: In Main Menu",
            "Status: Title Screen",
        ),
        (
            gs(is_running=True, raw_zone="Level_MainMenu", game_language="it"),
            True,
            "Location: Nel menu principale",
            "Status: Schermata dei titoli",
        ),
        (
            gs(is_running=True, raw_zone="WBP_MM_MainMenu", game_language="en"),
            False,
            None,
            "Status: Main Menu",
        ),
        (
            gs(is_running=True, raw_zone="WBP_MM_MainMenu", game_language="it"),
            False,
            None,
            "Status: Menu principale",
        ),
        (
            gs(is_running=True, is_starting=True, game_language="it"),
            False,
            "Location: Avvio in corso...",
            "Status: Caricamento...",
        ),
    ]
    for state, anti_spoiler, exp_zone, exp_combat in cases:
        if exp_zone is not None:
            assert format_tray_zone_status(state, anti_spoiler=anti_spoiler) == exp_zone
        assert format_tray_combat_status(state, anti_spoiler=anti_spoiler) == exp_combat


# ---------------------------------------------------------------------------
# Discord Field Limits & Localization
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "max_bytes", "expected_exact", "expected_byte_len"),
    [
        ("Hello, Expedition 33!", DISCORD_MAX_FIELD_LENGTH, "Hello, Expedition 33!", None),
        ("A" * DISCORD_MAX_FIELD_LENGTH, DISCORD_MAX_FIELD_LENGTH, "A" * 128, 128),
        ("B" * 300, DISCORD_MAX_FIELD_LENGTH, "B" * 128, 128),
        ("你好世界，远征33号正在激战中！" * 3, DISCORD_MAX_FIELD_LENGTH, None, None),
        (
            "Привет мир! Экспедиция 33 исследует неизведанное пространство." * 2,
            DISCORD_MAX_FIELD_LENGTH,
            None,
            None,
        ),
        ("⚔️🛡️✨🔥" * 10, DISCORD_MAX_FIELD_LENGTH, None, None),
        ("Combat: 战斗 [Level 45] Привет мир! ⚔️ " * 5, DISCORD_MAX_FIELD_LENGTH, None, None),
        ("你" * 43, 128, "你" * 42, 126),
        ("你好", 4, "你", 3),
    ],
)
def test_truncate_presence_field_utf8_bytes(
    text: str, max_bytes: int, expected_exact: str | None, expected_byte_len: int | None
) -> None:
    result = truncate_presence_field(text, max_bytes=max_bytes)
    encoded = result.encode("utf-8")
    assert len(encoded) <= max_bytes
    assert encoded == text.encode("utf-8")[: len(encoded)]
    if expected_exact is not None:
        assert result == expected_exact
    if expected_byte_len is not None:
        assert len(encoded) == expected_byte_len


def test_format_presence_boundary_limits() -> None:
    over_state = GameState.create(
        is_running=True,
        in_combat=True,
        enemy_name="HugeBossName_" * 20,
        zone_name="VeryLongCheckpointNameInsideDeepZone_" * 10,
    )
    det_over, st_over = format_presence(over_state)
    assert len(det_over) <= 128
    assert len(st_over) <= 128


@pytest.mark.parametrize(
    ("zone", "raw_zone", "combat", "enemy", "trial", "floor", "lang", "anti", "expected"),
    [
        (
            "Vieille Lumière",
            "",
            False,
            "",
            None,
            None,
            "fr-FR",
            False,
            ("En exploration", "Vieille Lumière"),
        ),
        (
            "Alt-Lumière",
            "",
            True,
            "Goblu",
            None,
            None,
            "de",
            False,
            ("Kämpft gegen: Goblu", "Alt-Lumière"),
        ),
        (
            "",
            "Level_MainMenu",
            False,
            "",
            None,
            None,
            "ja",
            False,
            ("メインメニュー", "タイトル画面"),
        ),
        ("Скрытая локация", "", True, "", None, None, "ru", True, ("В бою", "Скрытая локация")),
        (
            "克莱尔之塔",
            "",
            False,
            "",
            (1, 2),
            None,
            "zh-Hans",
            False,
            ("探索中", "克莱尔之塔 (第1层，试炼2)"),
        ),
        ("无尽之塔", "", False, "", None, 7, "zh-Hans", False, ("探索中", "无尽之塔 (第7层)")),
    ],
)
def test_format_presence_across_languages(
    zone: str,
    raw_zone: str,
    combat: bool,
    enemy: str,
    trial: tuple[int, int] | None,
    floor: int | None,
    lang: str,
    anti: bool,
    expected: tuple[str, str],
) -> None:
    st = GameState.create(
        is_running=True,
        zone_name=zone,
        raw_zone=raw_zone,
        in_combat=combat,
        enemy_name=enemy,
        tower_stage_trial=trial,
        tower_floor=floor,
        game_language=lang,
    )
    assert format_presence(st, anti_spoiler=anti) == expected


@pytest.mark.parametrize(
    ("raw_zone", "lang", "p_det", "p_st", "paren_title", "check_zone"),
    [
        (None, "en", "Starting...", "Loading...", False, True),
        (None, "it", "Avvio in corso...", "Caricamento...", False, True),
        ("Map_GameBootstrap", "en", "In Main Menu", "Initial Screen", True, True),
        ("Map_GameBootstrap", "it", "Nel menu principale", "Schermata iniziale", True, True),
        ("WBP_MM_TitleScreen", "en", "In Main Menu", "Title Screen", True, False),
        ("WBP_MM_TitleScreen", "it", "Nel menu principale", "Schermata dei titoli", True, False),
        ("WBP_MM_MainMenu", "en", "In Main Menu", "Main Menu", False, False),
        ("WBP_MM_MainMenu", "it", "Nel menu principale", "Menu principale", False, False),
        ("WBP_MM_LoadScreen", "en", "In Main Menu", "Loading Save", True, False),
        ("WBP_MM_LoadScreen", "it", "Nel menu principale", "Caricamento salvataggio", True, False),
        ("WBP_MM_Settings", "en", "In Main Menu", "In Settings", True, False),
        ("WBP_MM_Settings", "it", "Nel menu principale", "Nelle impostazioni", True, False),
        ("WBP_MM_NewGame", "en", "In Main Menu", "New Game", True, False),
        ("WBP_MM_NewGame", "it", "Nel menu principale", "Nuova partita", True, False),
    ],
)
def test_menu_lifecycle_substates_presentation_en_and_it(
    raw_zone: str | None, lang: str, p_det: str, p_st: str, paren_title: bool, check_zone: bool
) -> None:
    state = (
        GameState.create(is_running=True, is_starting=True, game_language=lang)
        if raw_zone is None
        else GameState.create(is_running=True, raw_zone=raw_zone, game_language=lang)
    )
    assert format_presence(state) == (p_det, p_st)
    exp_title = f"Expedition 33: {p_det} ({p_st})" if paren_title else f"Expedition 33: {p_det}"
    assert format_tray_title(state) == exp_title
    if check_zone:
        assert format_tray_zone_status(state) == f"Location: {p_det}"
    assert format_tray_combat_status(state) == f"Status: {p_st}"


# ---------------------------------------------------------------------------
# Tray App Lifecycle and Step Update
# ---------------------------------------------------------------------------


type TrayTestAppFixture = tuple[
    ExpeditionTrayApp, GameSessionSimulator, DiscordPipeSimulator, FakeTrayIcon
]


class _GatedStartupService(FakeStartupService):
    def __init__(self, enabled: bool = False, *, gate_immediately: bool = False) -> None:
        super().__init__(enabled=enabled)
        self.gate_active = gate_immediately
        self.gated_once = False
        self.probe_entered = threading.Event()
        self.release_probe = threading.Event()

    @override
    def is_startup_enabled(self) -> bool:
        if self.gate_active and not self.gated_once:
            self.gated_once = True
            self.probe_entered.set()
            assert self.release_probe.wait(timeout=2.0)
        return super().is_startup_enabled()


def _build_tray_app(
    tmp_path: Path,
    *,
    detector: GameDetector | None = None,
    bridge: FakeBridgeInstaller | None = None,
    startup: FakeStartupService | None = None,
    updater: FakeUpdater | None = None,
    auto_install_bridge: bool = False,
    title_error: Exception | None = None,
    update_menu_error: Exception | None = None,
    clock: DualClockHarness | None = None,
    pipe: DiscordPipeSimulator | None = None,
    on_state_change: Callable[[GameState, bool], None] | None = None,
    on_update_available: Callable[[UpdateInfo], None] | None = None,
) -> tuple[ExpeditionTrayApp, AppOrchestrator, FakeTrayIcon]:
    mono = clock.monotonic_clock if clock is not None else time.monotonic
    epoch = clock.epoch_clock if clock is not None else time.time
    rpc_manager = DiscordRPCManager(
        client=DiscordIPCClient(
            client_id="1552405358503272468",
            transport=pipe or DiscordPipeSimulator(auto_respond_set_activity=True),
        ),
        monotonic_provider=mono,
        epoch_provider=epoch,
    )
    orchestrator = AppOrchestrator(
        detector=detector or GameDetector(bridge_provider=None, process_scanner=list),
        rpc_manager=rpc_manager,
        bridge_installer=bridge or FakeBridgeInstaller(),
        startup_service=startup or FakeStartupService(),
        updater=updater or FakeUpdater(),
        auto_install_bridge=auto_install_bridge,
        sync_startup=False,
        settings_service=SettingsService(tmp_path / "settings.json"),
        on_state_change=on_state_change,
        on_update_available=on_update_available,
        monotonic_provider=mono,
        epoch_provider=epoch,
    )
    app = ExpeditionTrayApp(orchestrator=orchestrator)
    fake_icon = FakeTrayIcon(title_error=title_error, update_menu_error=update_menu_error)
    app.icon = fake_icon
    return app, orchestrator, fake_icon


@pytest.fixture
def tray_test_app(tmp_path: Path) -> Generator[TrayTestAppFixture]:
    clock = DualClockHarness()
    session = GameSessionSimulator(base_dir=tmp_path, clock=clock)
    pipe = DiscordPipeSimulator(auto_respond_set_activity=True)
    app, _orch, fake_icon = _build_tray_app(
        tmp_path, detector=session.detector, clock=clock, pipe=pipe
    )
    try:
        yield app, session, pipe, fake_icon
    finally:
        session.cleanup()


def test_step_update_reads_state_and_calls_rpc(tray_test_app: TrayTestAppFixture) -> None:
    app, session, pipe, fake_icon = tray_test_app
    session.start_game(pid=9999).enter_zone("Level_Main_OldLumiere")

    result = app.orchestrator.step_update()
    assert result is not None
    assert result.is_running is True
    assert result.process_pid == 9999
    assert app.orchestrator.current_state == result
    frames = pipe.drain_all_frames()
    assert len(frames) == 2
    assert frames[0][0] == OP_HANDSHAKE
    assert frames[1][0] == OP_FRAME
    assert frames[1][1]["cmd"] == "SET_ACTIVITY"
    assert frames[1][1]["args"]["pid"] == 9999
    expected_payload = build_presence_payload(result, anti_spoiler=False)
    assert frames[1][1]["args"]["activity"]["details"] == expected_payload.details
    assert frames[1][1]["args"]["activity"]["state"] == expected_payload.state
    assert fake_icon.update_menu_calls == 1
    assert result.zone_name in fake_icon.title


def test_step_update_state_changes_and_menu_caching(tray_test_app: TrayTestAppFixture) -> None:
    app, session, _pipe, fake_icon = tray_test_app

    session.start_game(pid=1234).enter_zone("Level_Main_OldLumiere")
    app.orchestrator.step_update()
    assert "Old Lumière" in fake_icon.title
    assert fake_icon.update_menu_calls == 1

    app.orchestrator.step_update()
    assert fake_icon.update_menu_calls == 1

    session.trigger_combat("Duollistes")
    app.orchestrator.step_update()
    assert "Duollistes" in fake_icon.title
    assert fake_icon.update_menu_calls == 2


def test_tray_app_chains_injected_orchestrator_callbacks(tmp_path: Path) -> None:
    clock = DualClockHarness()
    external_state_calls: list[tuple[GameState, bool]] = []
    external_update_calls: list[UpdateInfo] = []

    with GameSessionSimulator(base_dir=tmp_path, clock=clock) as session:
        session.start_game(pid=4321).enter_zone("Level_Main_OldLumiere")
        _app, orchestrator, fake_icon = _build_tray_app(
            tmp_path,
            detector=session.detector,
            clock=clock,
            on_state_change=lambda st, anti: external_state_calls.append((st, anti)),
            on_update_available=external_update_calls.append,
        )
        state = orchestrator.step_update()
        assert state is not None
        assert len(external_state_calls) == 1
        assert external_state_calls[0][0] == state
        assert fake_icon.update_menu_calls == 1

        info = UpdateInfo(tag_name="v2.0.0", version_tuple=(2, 0, 0), html_url="http://example.com")
        orchestrator.on_update_check_complete(info)
        assert external_update_calls == [info]
        assert len(fake_icon.notifications) == 1
        assert fake_icon.update_menu_calls == 2


# ---------------------------------------------------------------------------
# Stress & Boundary Tests for Win32 Tooltip Clamping & Tray App Protection
# ---------------------------------------------------------------------------


class CustomTrayException(Exception):
    """Custom exception simulating an unhandled tray UI subsystem error."""


@pytest.mark.parametrize(
    ("target_length", "should_truncate"),
    [(124, False), (126, False), (127, False), (128, True), (129, True), (200, True), (1000, True)],
)
def test_format_tray_title_exact_boundaries(target_length: int, should_truncate: bool) -> None:
    zone_name = "X" * (target_length - 27)
    result = format_tray_title(
        GameState.create(is_running=True, in_combat=False, zone_name=zone_name)
    )
    assert len(result) <= WIN32_MAX_TRAY_TITLE_LENGTH
    if should_truncate:
        assert len(result) == 127
        assert result == f"Expedition 33: {zone_name} (Exploring)"[:124] + "..."
    else:
        assert len(result) == target_length
        assert result == f"Expedition 33: {zone_name} (Exploring)"


@pytest.mark.parametrize(
    "unicode_sample",
    [
        "ルミエール・漆黒の深淵・第9999階層",
        "遠征隊33：光之城與古老神殿的終極對決",
        "⚔️🛡️🔥🐲💥👑💀🏰🌟🚀✨",
        "מבוך חשוך של לומייר - קרב בוס אפי",
        "رحلة استكشافية 33: قلعة الظلال المفقودة",
        "Z\u0332\u032a\u0324a\u0300\u0316\u0327l\u0321\u0328\u0334g\u0345\u0360o\u032f\u033d",
        "\U00010000\U0001f600\U0001f47e\U0001f984\U0001fa84",
        "\U0001f468\u200d\U0001f469\u200d\U0001f467\u200d\U0001f466",
        "Zone\tWith\nNewlines\x00And\rNulls",
    ],
)
def test_format_tray_title_unicode_stress(unicode_sample: str) -> None:
    for multiplier in (1, 5, 20, 100):
        stretched_zone = unicode_sample * multiplier
        stretched_enemy = ("Boss_" + unicode_sample) * multiplier

        title_exploring = format_tray_title(
            GameState.create(is_running=True, in_combat=False, zone_name=stretched_zone)
        )
        assert len(title_exploring) <= 127
        if len(stretched_zone) > 100:
            assert len(title_exploring) == 127
            assert title_exploring.endswith("...")

        title_combat = format_tray_title(
            GameState.create(
                is_running=True,
                in_combat=True,
                zone_name=stretched_zone,
                enemy_name=stretched_enemy,
            )
        )
        assert len(title_combat) <= 127
        if len(stretched_zone) + len(stretched_enemy) > 100:
            assert len(title_combat) == 127
            assert title_combat.endswith("...")


@pytest.mark.parametrize(
    "exception_to_raise",
    [
        OSError("Win32 UI thread disconnected / INVALID_HANDLE"),
        RuntimeError("pystray icon thread has terminated"),
        ValueError("Invalid title parameter"),
        KeyError("Missing internal tray key"),
        TypeError("Title must be a str"),
        CustomTrayException("Simulated custom platform crash"),
    ],
)
def test_tray_app_on_orchestrator_state_change_suppresses_various_exceptions(
    tmp_path: Path, exception_to_raise: Exception
) -> None:
    app, _orchestrator, faulty_icon = _build_tray_app(
        tmp_path, title_error=exception_to_raise, update_menu_error=exception_to_raise
    )
    state = GameState.create(
        is_running=True,
        process_pid=5555,
        zone_name="Monolith Subterrane",
        in_combat=True,
        enemy_name="Titan",
    )
    app.on_orchestrator_state_change(state, anti_spoiler=False)
    assert faulty_icon.update_menu_calls == 1


def test_tray_app_handles_none_icon_gracefully(tmp_path: Path) -> None:
    app, _orchestrator, _icon = _build_tray_app(tmp_path)
    app.icon = None
    app.on_orchestrator_state_change(
        GameState.create(is_running=True, zone_name="Lumiere"), anti_spoiler=False
    )


def test_tray_menu_state_refreshes_on_subsystem_changes_outside_menu_lock(tmp_path: Path) -> None:
    """Menu state refreshes on subsystem changes under identical GameState without holding _menu_lock."""
    startup = _GatedStartupService(enabled=False)
    updater = FakeUpdater(state=UpdateState.IDLE)
    app, orchestrator, fake_icon = _build_tray_app(tmp_path, startup=startup, updater=updater)

    same_state = GameState.create(is_running=True, process_pid=1111, zone_name="Lumiere")
    app.on_orchestrator_state_change(same_state, anti_spoiler=False)
    assert fake_icon.update_menu_calls == 1

    app.on_orchestrator_state_change(same_state, anti_spoiler=False)
    assert fake_icon.update_menu_calls == 1

    orchestrator.toggle_bridge()
    app.on_orchestrator_state_change(same_state, anti_spoiler=False)
    assert fake_icon.update_menu_calls == 2

    orchestrator.toggle_startup()
    app.on_orchestrator_state_change(same_state, anti_spoiler=False)
    assert fake_icon.update_menu_calls == 3

    updater.state = UpdateState.AVAILABLE
    app.on_orchestrator_state_change(same_state, anti_spoiler=False)
    assert fake_icon.update_menu_calls == 4

    startup.gate_active = True
    thread_a_errors: list[BaseException] = []
    other_state = GameState.create(is_running=True, process_pid=1111, zone_name="Flying Waters")

    def _paused_change() -> None:
        try:
            app.on_orchestrator_state_change(same_state, anti_spoiler=False)
        except BaseException as exc:  # pragma: no cover
            thread_a_errors.append(exc)

    thread_a = threading.Thread(target=_paused_change, daemon=True)
    try:
        thread_a.start()
        assert startup.probe_entered.wait(timeout=2.0)

        app.action_toggle_anti_spoiler()
        assert fake_icon.update_menu_calls == 5

        app.on_orchestrator_state_change(other_state, anti_spoiler=True)
        assert fake_icon.update_menu_calls == 6
        assert fake_icon.title == format_tray_title(other_state, anti_spoiler=True)
    finally:
        startup.release_probe.set()
        thread_a.join(timeout=2.0)

    assert not thread_a_errors
    assert fake_icon.update_menu_calls == 6
    assert fake_icon.title == format_tray_title(other_state, anti_spoiler=True)


def test_tray_menu_updates_to_installed_on_async_auto_install_completion(tmp_path: Path) -> None:
    """End-to-end async auto-install completion refreshes tray menu label to [Installed]."""
    install_started, allow_install, install_done = (
        threading.Event(),
        threading.Event(),
        threading.Event(),
    )
    procs = [
        FakeProcess(
            pid=4321,
            name="sandfall-win64-shipping.exe",
            is_running=True,
            exe_path="/mock/game/win64/Sandfall-Win64-Shipping.exe",
        )
    ]
    detector = GameDetector(bridge_provider=None, process_scanner=lambda: procs)
    bridge = FakeBridgeInstaller(
        installed=False,
        install_started_event=install_started,
        release_install_event=allow_install,
        install_done_event=install_done,
    )
    app, orchestrator, fake_icon = _build_tray_app(
        tmp_path, detector=detector, bridge=bridge, auto_install_bridge=True
    )
    harness = HeadlessTrayHarness(menu=app.create_menu(), mock_icon=fake_icon)
    assert "Combat Bridge  [Install Now]" in harness.get_labels()

    try:
        orchestrator.step_update()
        assert install_started.wait(timeout=2.0)
        assert fake_icon.update_menu_calls == 1
        assert "Combat Bridge  [Install Now]" in harness.get_labels()

        allow_install.set()
        assert install_done.wait(timeout=2.0)
        assert orchestrator.join_bridge_install(timeout=2.0) is True
        assert orchestrator.is_bridge_installed() is True
        assert fake_icon.update_menu_calls >= 2
        assert "Combat Bridge  [Installed]" in harness.get_labels()
    finally:
        allow_install.set()
        orchestrator.stop()


def test_tray_menu_state_seq_prevents_stale_overwrite_on_concurrent_callbacks(
    tmp_path: Path,
) -> None:
    """Out-of-order concurrent on_orchestrator_state_change calls must not overwrite newer state."""
    startup = _GatedStartupService(enabled=False, gate_immediately=True)
    app, orchestrator, fake_icon = _build_tray_app(tmp_path, startup=startup)
    old_state = GameState.create(is_running=True, process_pid=1001, zone_name="Lumiere")
    new_state = GameState.create(is_running=True, process_pid=1001, zone_name="Flying Waters")
    expected_title = format_tray_title(new_state, anti_spoiler=False)
    thread_a_errors: list[BaseException] = []

    def _run_stale_callback() -> None:
        try:
            app.on_orchestrator_state_change(old_state, anti_spoiler=False)
        except BaseException as exc:  # pragma: no cover
            thread_a_errors.append(exc)

    thread_a = threading.Thread(target=_run_stale_callback, daemon=True)
    try:
        thread_a.start()
        assert startup.probe_entered.wait(timeout=2.0)

        orchestrator.toggle_startup()
        orchestrator.toggle_bridge()
        orchestrator.current_state = new_state
        app.on_orchestrator_state_change(new_state, anti_spoiler=False)

        assert fake_icon.title == expected_title
        assert fake_icon.title_history == [expected_title]
        assert fake_icon.update_menu_calls == 1
    finally:
        startup.release_probe.set()
        thread_a.join(timeout=2.0)

    assert not thread_a_errors
    assert fake_icon.title == expected_title
    assert fake_icon.title_history == [expected_title]
    assert fake_icon.update_menu_calls == 1

    app.on_orchestrator_state_change(new_state, anti_spoiler=False)
    assert fake_icon.update_menu_calls == 1

    labels = HeadlessTrayHarness(menu=app.create_menu()).get_labels()
    assert "Combat Bridge  [Installed]" in labels
    assert "Start with Windows  [X]" in labels
    assert "Location: Flying Waters" in labels
