"""CI parity and deterministic repack tests for bridge/scripts/main.lua and bridge.zip."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
from tests.harness.bridge_contract_verifier import BridgeContractInspector
from tools.build_bridge_zip import (
    DEFAULT_LUA_PATH,
    DEFAULT_ZIP_PATH,
    PINNED_PRESERVED_SHA256,
    PRESERVED_ENTRIES,
    check_bridge_zip,
    rebuild_bridge_zip,
)


@pytest.mark.ci
def test_bridge_main_lua_matches_zip_and_structure() -> None:
    """Fast unit check: bridge/scripts/main.lua matches bridge.zip and passes structural checks."""
    assert check_bridge_zip(zip_path=DEFAULT_ZIP_PATH, lua_path=DEFAULT_LUA_PATH) == 0

    inspector = BridgeContractInspector(DEFAULT_ZIP_PATH)
    lua_content = DEFAULT_LUA_PATH.read_text(encoding="utf-8")

    ok_struct, struct_errors = inspector.verify_lua_structure(lua_content)
    assert ok_struct, f"Lua structural errors: {struct_errors}"

    ok_contract, contract_errors = inspector.verify_contract_with_provider()
    assert ok_contract, f"Lua contract errors: {contract_errors}"

    ok_runtime, runtime_errors = inspector.verify_lua_runtime_contract(lua_content)
    assert ok_runtime, f"Lua runtime contract errors: {runtime_errors}"


@pytest.mark.ci
def test_bridge_main_lua_tick_lifecycle() -> None:
    """CI runtime check: main.lua LoopAsync tick lifecycle emits valid BridgeStateProvider payloads."""
    inspector = BridgeContractInspector(DEFAULT_ZIP_PATH)
    lua_content = DEFAULT_LUA_PATH.read_text(encoding="utf-8")

    ok_lifecycle, lifecycle_errors = inspector.verify_lua_tick_lifecycle(lua_content)
    assert ok_lifecycle, f"Lua tick lifecycle errors: {lifecycle_errors}"


@pytest.mark.ci
def test_bridge_zip_pinned_ue4ss_sha256_manifest() -> None:
    """Fast CI check: all preserved UE4SS entries in bridge.zip match the pinned SHA-256 manifest."""
    assert set(PINNED_PRESERVED_SHA256) == set(PRESERVED_ENTRIES)
    with zipfile.ZipFile(DEFAULT_ZIP_PATH, "r") as zf:
        for entry, expected_hash in PINNED_PRESERVED_SHA256.items():
            actual_hash = hashlib.sha256(zf.read(entry)).hexdigest()
            assert actual_hash == expected_hash, f"{entry}: {actual_hash} != {expected_hash}"


@pytest.mark.ci
def test_build_bridge_zip_roundtrip_preserves_binaries(tmp_path: Path) -> None:
    """Integration check: rebuild_bridge_zip repacks deterministically and preserves binaries."""
    tmp_zip = tmp_path / "bridge.zip"
    tmp_lua = tmp_path / "main.lua"
    shutil.copy2(DEFAULT_ZIP_PATH, tmp_zip)
    shutil.copy2(DEFAULT_LUA_PATH, tmp_lua)

    with zipfile.ZipFile(tmp_zip, "r") as zf:
        before_hashes = {
            entry: hashlib.sha256(zf.read(entry)).hexdigest() for entry in PRESERVED_ENTRIES
        }

    # Modify main.lua in tmp_path -> check_bridge_zip must fail
    original_lua = tmp_lua.read_text(encoding="utf-8")
    tmp_lua.write_text(original_lua + "\n-- roundtrip test marker\n", encoding="utf-8")
    assert check_bridge_zip(zip_path=tmp_zip, lua_path=tmp_lua) == 1

    # Rebuild -> check_bridge_zip must pass and preserved binaries must be byte-for-byte identical
    assert rebuild_bridge_zip(zip_path=tmp_zip, lua_path=tmp_lua) == 0
    assert check_bridge_zip(zip_path=tmp_zip, lua_path=tmp_lua) == 0

    with zipfile.ZipFile(tmp_zip, "r") as zf:
        after_hashes = {
            entry: hashlib.sha256(zf.read(entry)).hexdigest() for entry in PRESERVED_ENTRIES
        }
    assert after_hashes == before_hashes


@pytest.mark.ci
def test_bridge_main_lua_syntax_with_lua_runtime() -> None:
    """Verify bridge/scripts/main.lua syntax using luac -p or lua loadfile when available."""
    luac_bin = shutil.which("luac")
    if luac_bin is not None:
        result = subprocess.run(
            [luac_bin, "-p", str(DEFAULT_LUA_PATH)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, (
            f"luac -p failed for {DEFAULT_LUA_PATH}:\n{result.stderr or result.stdout}"
        )
        return

    lua_bin = shutil.which("lua")
    if lua_bin is not None:
        result = subprocess.run(
            [lua_bin, "-e", "assert(loadfile(arg[1]))", str(DEFAULT_LUA_PATH)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, (
            f"lua loadfile failed for {DEFAULT_LUA_PATH}:\n{result.stderr or result.stdout}"
        )
        return

    if os.environ.get("REQUIRE_LUA_RUNTIME") == "1":
        pytest.fail("REQUIRE_LUA_RUNTIME=1 is set, but neither luac nor lua is available in PATH")
    pytest.skip("Neither luac nor lua is available in PATH")
