"""Unit tests for SteamCompatResolver and centralized Steam/Proton/Wine path discovery."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from tests.harness.fake_process import FakeProcess

from expedition33_rpc.detection.steam_resolver import (
    DEFAULT_STEAM_APP_ID,
    STEAM_REGISTRY_SUBKEYS,
    SteamCompatResolver,
)
from expedition33_rpc.integrations.bridge_installer import find_game_win64_directory

pytestmark = pytest.mark.unit


def test_steam_resolver_defaults() -> None:
    assert DEFAULT_STEAM_APP_ID == "1903340"
    assert SteamCompatResolver.DEFAULT_STEAM_APP_ID == "1903340"
    assert len(STEAM_REGISTRY_SUBKEYS) == 3


def test_steam_resolver_windows_registry(tmp_path: Path) -> None:
    mock_root = tmp_path / "ProgramFiles" / "Steam"
    mock_winreg = MagicMock()
    mock_winreg.HKEY_CURRENT_USER = 1
    mock_winreg.HKEY_LOCAL_MACHINE = 2
    mock_key = MagicMock()
    mock_winreg.OpenKey.return_value.__enter__.return_value = mock_key
    mock_winreg.QueryValueEx.return_value = (str(mock_root), 1)

    resolver = SteamCompatResolver(is_windows=True, winreg_module=mock_winreg)
    roots = resolver.get_steam_roots(existing_only=False)
    assert len(roots) >= 1
    assert roots[0] == mock_root


def test_steam_resolver_linux_standard_roots(tmp_path: Path) -> None:
    fake_home = tmp_path / "home" / "user"
    resolver = SteamCompatResolver(
        is_windows=False,
        home_dir=fake_home,
        winreg_module=None,
    )
    roots = resolver.get_steam_roots(existing_only=False)
    assert roots == []


def test_steam_resolver_vdf_parsing(tmp_path: Path) -> None:
    vdf_file = tmp_path / "libraryfolders.vdf"
    lib1 = tmp_path / "SteamLibrary1"
    lib2 = tmp_path / "SteamLibrary2"
    vdf_content = f'''"libraryfolders"
{{
\t"0"
\t{{
\t\t"path"\t\t"{lib1}"
\t}}
\t"1"
\t{{
\t\t"path"\t\t"{lib2}"
\t}}
}}'''
    vdf_file.write_text(vdf_content, encoding="utf-8")

    libs = SteamCompatResolver.parse_libraryfolders_vdf(vdf_file)
    assert len(libs) == 2
    assert libs[0] == lib1
    assert libs[1] == lib2


def test_steam_resolver_candidates(tmp_path: Path) -> None:
    fake_home = tmp_path / "home" / "user"
    resolver = SteamCompatResolver(is_windows=False, home_dir=fake_home, winreg_module=None)

    telemetry = resolver.resolve_telemetry_candidates()
    assert any("expedition33_status.json" in p for p in telemetry)

    configs = resolver.resolve_config_candidates()
    assert any("GameUserSettings.ini" in p for p in configs)

    saves = resolver.resolve_save_games_candidates()
    assert any("SaveGames" in p for p in saves)


def test_steam_resolver_instance_methods() -> None:
    resolver = SteamCompatResolver(app_id="1903340")
    candidates = resolver.resolve_telemetry_candidates()
    assert isinstance(candidates, list)
    assert len(candidates) > 0


def test_find_game_win64_directory_with_process_scanner(tmp_path: Path) -> None:
    win64_dir = tmp_path / "Expedition33" / "Sandfall" / "Binaries" / "Win64"
    win64_dir.mkdir(parents=True)
    exe_file = win64_dir / "Sandfall-Win64-Shipping.exe"
    exe_file.touch()

    fake_proc = FakeProcess(
        pid=1234,
        name="Sandfall-Win64-Shipping.exe",
        exe_path=str(exe_file),
    )

    result = find_game_win64_directory(
        process_scanner=lambda: [fake_proc],
    )
    assert result is not None
    assert os.path.normpath(result) == os.path.normpath(str(win64_dir))


def test_steam_resolver_vdf_parsing_robustness(tmp_path: Path) -> None:
    vdf_file = tmp_path / "libraryfolders.vdf"
    valid_lib = tmp_path / "valid_lib"
    inline_lib = tmp_path / "inline_lib"
    commented_lib = tmp_path / "commented_lib"
    hash_commented_lib = tmp_path / "hash_commented_lib"

    vdf_content = f'''"libraryfolders"
{{
    "0"
    {{
        "path"    "{valid_lib}"
        "label"   "fast nvme path"
    }}
    "1" {{ "path" "{inline_lib}" }}
    // "path" "{commented_lib}"
    # "path" "{hash_commented_lib}"
}}'''
    vdf_file.write_text(vdf_content, encoding="utf-8")

    libs = SteamCompatResolver.parse_libraryfolders_vdf(vdf_file)
    assert valid_lib in libs
    assert inline_lib in libs
    assert Path("fast nvme path") not in libs
    assert Path("path") not in libs
    assert commented_lib not in libs
    assert hash_commented_lib not in libs


def test_steam_resolver_permission_error_handling(tmp_path: Path) -> None:
    locked_dir = tmp_path / "locked_home"
    locked_dir.mkdir()

    # 1. Test unreadable directory handling on POSIX when chmod is supported
    try:
        os.chmod(locked_dir, 0o400)
        chmod_supported = True
    except OSError:
        chmod_supported = False

    try:
        if chmod_supported:
            resolver = SteamCompatResolver(
                is_windows=False,
                home_dir=locked_dir,
                winreg_module=None,
            )
            # Must safely return without raising PermissionError
            roots = resolver.get_steam_roots(existing_only=True)
            assert isinstance(roots, list)

            # Unreadable VDF file or candidate directory must safely return empty list
            locked_vdf = locked_dir / "libraryfolders.vdf"
            libs = SteamCompatResolver.parse_libraryfolders_vdf(locked_vdf)
            assert libs == []

            dirs = resolver.get_steam_libraries()
            assert dirs == []
    finally:
        if chmod_supported:
            os.chmod(locked_dir, 0o700)

    # 2. Test deterministic OSError/PermissionError handling via mocking
    existing_file = tmp_path / "existing.vdf"
    existing_file.write_text('"libraryfolders" { "0" { "path" "/test" } }', encoding="utf-8")
    with patch("builtins.open", side_effect=PermissionError("Permission denied")):
        libs = SteamCompatResolver.parse_libraryfolders_vdf(existing_file)
        assert libs == []


def test_steam_resolver_windows_environ_purity(tmp_path: Path) -> None:
    """Verifies injected environ isolation on simulated Windows without reading os.environ."""
    local_app_data = str(tmp_path / "LocalAppData")
    resolver = SteamCompatResolver(
        is_windows=True,
        environ={"LOCALAPPDATA": local_app_data},
        winreg_module=None,
    )
    candidates = resolver.resolve_telemetry_candidates()
    assert candidates == [
        r"%TEMP%\expedition33_status.json",
        rf"{local_app_data}\Sandfall\rpc_status.json",
    ]


def test_steam_resolver_windows_env_expansion() -> None:
    """Windows telemetry candidate resolution expands injected TEMP and LOCALAPPDATA."""
    resolver_win = SteamCompatResolver(
        is_windows=True,
        environ={"TEMP": r"C:\CustomTemp", "LOCALAPPDATA": r"C:\CustomLocal"},
        winreg_module=None,
    )
    candidates = resolver_win.resolve_telemetry_candidates()
    assert r"C:\CustomTemp\expedition33_status.json" in candidates
    assert r"C:\CustomLocal\Sandfall\rpc_status.json" in candidates
