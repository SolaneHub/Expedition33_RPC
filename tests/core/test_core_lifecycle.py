"""Tests for core lifecycle, settings persistence, startup, and smoke test."""

from __future__ import annotations

import builtins
import contextlib
import ctypes
import errno
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from collections.abc import Generator
from pathlib import Path
from typing import Any, cast, override

import pytest
from tests.harness import (
    DiscordPipeSimulator,
    FakeBridgeInstaller,
    FakeStartupService,
    FakeUpdater,
    FakeWinreg,
)

import expedition33_rpc.core.platform as core_platform
from expedition33_rpc.core import startup
from expedition33_rpc.core.app import main
from expedition33_rpc.core.orchestrator import AppOrchestrator
from expedition33_rpc.core.platform import (
    SingleInstanceLock,
    peek_named_pipe_ready,
    read_file_shared_text,
    winreg_delete_value,
)
from expedition33_rpc.core.resources import get_resource_path
from expedition33_rpc.core.settings import SettingsService
from expedition33_rpc.core.smoke import run_smoke_test
from expedition33_rpc.detection.detector import GameDetector
from expedition33_rpc.integrations.discord_rpc import DiscordIPCClient, DiscordRPCManager

# ---------------------------------------------------------------------------
# Settings Persistence Tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_settings_save_atomic_failure_preserves_ram_and_disk_consistency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Disk I/O errors during atomic save prevent RAM-disk desynchronization."""
    custom_json = tmp_path / "locked_settings.json"
    service = SettingsService(path=custom_json)
    assert service.set_anti_spoiler_enabled(False) is True
    assert service.is_anti_spoiler_enabled() is False

    rpc = DiscordRPCManager(
        client=DiscordIPCClient(client_id="test", transport=DiscordPipeSimulator())
    )
    rpc.last_update_state = (
        "Exploring",
        "Spring Meadows",
        1700000000,
        "logo",
        "Clair Obscur: Expedition 33",
        1234,
    )
    orchestrator = AppOrchestrator(
        settings_service=service,
        rpc_manager=rpc,
        auto_install_bridge=False,
        sync_startup=False,
    )

    replace_errors = iter([PermissionError("File locked"), OSError("Lock failure")])

    def _failing_replace(_self: Path, _target: Path) -> Path:
        raise next(replace_errors)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "replace", _failing_replace)
        assert service.set_anti_spoiler_enabled(True) is False
        assert service.is_anti_spoiler_enabled() is False
        assert service.load() is False
        assert json.loads(custom_json.read_text(encoding="utf-8"))["anti_spoiler"] is False
        assert orchestrator.toggle_anti_spoiler() is False
        assert service.is_anti_spoiler_enabled() is False

    assert orchestrator.get_status_snapshot().anti_spoiler is False
    assert not orchestrator.settings_service.is_anti_spoiler_enabled()


# ---------------------------------------------------------------------------
# Startup Autostart Tests
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def _startup_winreg(reg: Any) -> Generator[Any]:
    """Single OS-boundary patch for Windows registry access in startup tests."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(startup, "winreg", reg)
        yield reg


def _set_run_key(reg: FakeWinreg, cmd: str) -> None:
    with reg.OpenKey(
        FakeWinreg.HKEY_CURRENT_USER, startup.RUN_KEY, 0, FakeWinreg.KEY_SET_VALUE
    ) as key:
        reg.SetValueEx(key, startup.APP_NAME, 0, FakeWinreg.REG_SZ, cmd)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("frozen", "fake_exe", "expected_substr"),
    [
        (False, None, "-m expedition33_rpc"),
        (
            True,
            r"C:\Games\Expedition33_RPC\Expedition33_RPC.exe",
            r'"C:\Games\Expedition33_RPC\Expedition33_RPC.exe"',
        ),
    ],
)
def test_get_current_executable_command(
    monkeypatch: pytest.MonkeyPatch,
    frozen: bool,
    fake_exe: str | None,
    expected_substr: str,
) -> None:
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    if fake_exe is not None:
        monkeypatch.setattr(sys, "executable", fake_exe)
    cmd = startup.get_current_executable_command()
    assert cmd.startswith('"')
    assert expected_substr in cmd


@pytest.mark.unit
def test_is_startup_enabled_command_validation(tmp_path: Path) -> None:
    """is_startup_enabled extracts the binary path from both frozen and module commands."""
    run_key = (FakeWinreg.HKEY_CURRENT_USER, startup.RUN_KEY)
    fake_py = tmp_path / "python.exe"
    fake_py.touch()
    fake_exe = tmp_path / "Expedition33_RPC.exe"
    fake_exe.touch()

    reg = FakeWinreg(
        initial={
            run_key: {startup.APP_NAME: (f'"{fake_py}" -m expedition33_rpc', FakeWinreg.REG_SZ)}
        }
    )
    with _startup_winreg(reg):
        assert startup.is_startup_enabled() is True
        _set_run_key(reg, f'"{fake_exe}"')
        assert startup.is_startup_enabled() is True
        _set_run_key(reg, f'"{tmp_path / "nonexistent.exe"}"')
        assert startup.is_startup_enabled() is False


@pytest.mark.unit
def test_startup_frozen_constants_contract() -> None:
    assert startup.RUN_KEY == r"Software\Microsoft\Windows\CurrentVersion\Run"
    assert startup.APP_NAME == "Expedition33_DiscordRPC"


@pytest.mark.unit
def test_startup_enable_disable_and_toggle() -> None:
    run_key = (FakeWinreg.HKEY_CURRENT_USER, startup.RUN_KEY)
    fake = FakeWinreg(initial={run_key: {}})
    with _startup_winreg(fake):
        assert startup.set_startup_enabled(True) is True
        with fake.OpenKey(FakeWinreg.HKEY_CURRENT_USER, startup.RUN_KEY) as key:
            val, reg_type = fake.QueryValueEx(key, startup.APP_NAME)
            assert isinstance(val, str) and val != ""
            assert reg_type == FakeWinreg.REG_SZ
        assert startup.is_startup_enabled() is True

        assert startup.set_startup_enabled(False) is True
        with (
            fake.OpenKey(FakeWinreg.HKEY_CURRENT_USER, startup.RUN_KEY) as key,
            pytest.raises(FileNotFoundError),
        ):
            fake.QueryValueEx(key, startup.APP_NAME)
        assert startup.is_startup_enabled() is False


@pytest.mark.unit
def test_startup_disabled_when_winreg_none() -> None:
    with _startup_winreg(None):
        assert startup.is_startup_enabled() is False
        assert startup.set_startup_enabled(True) is False
        assert startup.toggle_startup() is False
        startup.sync_startup_path()


@pytest.mark.unit
def test_startup_toggle_failure_returns_real_unchanged_state(tmp_path: Path) -> None:
    """toggle_startup returns real is_startup_enabled() state when registry mutation fails."""

    class ConfigurableWinreg(FakeWinreg):
        deny_write_open: bool = False

        @override
        def OpenKey(
            self,
            key: int,
            sub_key: str,
            reserved: int = 0,
            access: int = FakeWinreg.KEY_READ,
        ) -> Any:
            if self.deny_write_open and access == self.KEY_SET_VALUE:
                raise PermissionError("Access is denied")
            return super().OpenKey(key, sub_key, reserved=reserved, access=access)

    fake_exe = tmp_path / "Expedition33_RPC.exe"
    fake_exe.touch()
    reg = ConfigurableWinreg(initial={(FakeWinreg.HKEY_CURRENT_USER, startup.RUN_KEY): {}})

    with _startup_winreg(reg):
        reg.open_error = PermissionError("Access denied")
        assert startup.toggle_startup() is False
        reg.open_error = None

        reg.set_error = PermissionError("Access is denied")
        assert startup.toggle_startup() is False
        assert startup.is_startup_enabled() is False
        reg.set_error = None

        _set_run_key(reg, f'"{fake_exe}"')
        reg.deny_write_open = True
        assert startup.is_startup_enabled() is True
        assert startup.toggle_startup() is True
        assert startup.is_startup_enabled() is True


@pytest.mark.unit
def test_startup_toggle_delete_value_permission_error_preserves_enabled_state(
    tmp_path: Path,
) -> None:
    """winreg_delete_value must not swallow PermissionError / non-ENOENT OSErrors."""
    fake_exe = tmp_path / "Expedition33_RPC.exe"
    fake_exe.touch()
    reg = FakeWinreg(
        initial={
            (FakeWinreg.HKEY_CURRENT_USER, startup.RUN_KEY): {
                startup.APP_NAME: (f'"{fake_exe}"', FakeWinreg.REG_SZ),
            }
        }
    )
    reg.delete_error = PermissionError("Access is denied")
    with _startup_winreg(reg):
        assert startup.is_startup_enabled() is True
        assert startup.toggle_startup() is True
        assert startup.is_startup_enabled() is True

    reg.delete_error = OSError(errno.EACCES, "Permission denied")
    assert (
        winreg_delete_value(FakeWinreg.HKEY_CURRENT_USER, startup.RUN_KEY, startup.APP_NAME, reg)
        is False
    )
    reg.delete_error = OSError(errno.ENOENT, "Value not found")
    assert (
        winreg_delete_value(FakeWinreg.HKEY_CURRENT_USER, startup.RUN_KEY, startup.APP_NAME, reg)
        is True
    )
    reg.delete_error = None
    assert (
        winreg_delete_value(FakeWinreg.HKEY_CURRENT_USER, startup.RUN_KEY, "MissingValue", reg)
        is True
    )


# ---------------------------------------------------------------------------
# Resources & Single Instance Tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_get_resource_path_bundled_assets() -> None:
    assert Path(get_resource_path("icon.png")).is_file()
    assert Path(get_resource_path("bridge.zip")).is_file()


@pytest.mark.unit
def test_get_resource_path_frozen_meipass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    test_file = tmp_path / "custom_asset.dat"
    test_file.write_text("dummy", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert os.path.normpath(get_resource_path("custom_asset.dat")) == os.path.normpath(
        str(test_file)
    )


@pytest.mark.unit
def test_single_instance_cross_platform_guards(tmp_path: Path) -> None:
    """Verifies environment lock overrides and real OS contention for SingleInstanceLock."""
    repo_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo_root / "src")

    if sys.platform == "win32":
        test_mutex = f"Local\\TestGuardMutex_{os.getpid()}_{time.monotonic_ns()}"
        env["EXPEDITION33_MUTEX_NAME"] = test_mutex
        lock_kwargs: dict[str, Any] = {"mutex_name": test_mutex}
    else:
        env_lock_file = tmp_path / "env_guard.lock"
        env["EXPEDITION33_LOCK_FILE"] = str(env_lock_file)
        lock_kwargs = {"lock_path": tmp_path / "contention_guard.lock"}

    script = (
        "from expedition33_rpc.core.platform import SingleInstanceLock\n"
        "with SingleInstanceLock() as lock:\n"
        "    assert lock.acquire() is True\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=5.0,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    if sys.platform != "win32":
        assert (tmp_path / "env_guard.lock").is_file()

    holder = SingleInstanceLock(**lock_kwargs)
    contender = SingleInstanceLock(**lock_kwargs)
    assert holder.acquire() is True
    try:
        assert contender.acquire() is False
    finally:
        contender.release()
        holder.release()


@pytest.mark.unit
def test_single_instance_lock_contention_and_atomic_removal(tmp_path: Path) -> None:
    """Verifies SingleInstanceLock contention, idempotency, context manager, and cleanup."""
    is_win = sys.platform == "win32"
    lock_file = tmp_path / "app_instance.lock"
    lock_kwargs: dict[str, Any] = (
        {"mutex_name": f"Local\\TestInstanceMutex_{os.getpid()}_{time.monotonic_ns()}"}
        if is_win
        else {"lock_path": lock_file}
    )

    lock1 = SingleInstanceLock(**lock_kwargs)
    assert lock1.acquire() is True
    assert lock1.acquire() is True  # Idempotent re-acquisition
    if not is_win:
        assert lock_file.is_file()

    lock2 = SingleInstanceLock(**lock_kwargs)
    assert lock2.acquire() is False

    with SingleInstanceLock(**lock_kwargs) as ctx_lock:
        assert ctx_lock.acquire() is False

    if not is_win:
        lock_file.unlink()
        assert not lock_file.exists()

    lock1.release()
    assert lock2.acquire() is True
    if not is_win:
        assert lock_file.is_file()
    lock2.release()

    with pytest.raises(RuntimeError, match="boom"), SingleInstanceLock(**lock_kwargs):
        assert lock2.acquire() is False
        raise RuntimeError("boom")
    assert lock2.acquire() is True
    lock2.release()


@pytest.mark.unit
def test_win32_kernel32_typing_and_last_error_flag() -> None:
    """Verifies that Win32 kernel32 function bindings are strictly typed with use_last_error=True."""
    if sys.platform != "win32":
        pytest.skip("Win32 ctypes bindings are only initialized on Windows")

    kernel32: Any = vars(core_platform)["_kernel32"]
    assert kernel32 is not None
    for fn_name in ("CreateMutexW", "PeekNamedPipe", "CreateFileW", "CloseHandle"):
        assert hasattr(kernel32, fn_name)

    from ctypes import wintypes

    expected_sec_attr = getattr(wintypes, "LPSECURITY_ATTRIBUTES", wintypes.LPVOID)
    assert kernel32.CreateMutexW.restype == wintypes.HANDLE
    assert list(kernel32.CreateMutexW.argtypes) == [
        expected_sec_attr,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    ]
    assert kernel32.CloseHandle.restype == wintypes.BOOL
    assert list(kernel32.CloseHandle.argtypes) == [wintypes.HANDLE]
    assert kernel32.PeekNamedPipe.restype == wintypes.BOOL
    expected_peek = [
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    assert [getattr(t, "_type_", t) for t in kernel32.PeekNamedPipe.argtypes] == [
        getattr(t, "_type_", t) for t in expected_peek
    ]

    ctypes.set_last_error(0)
    assert kernel32.PeekNamedPipe(0, None, 0, None, None, None) == 0
    assert ctypes.get_last_error() != 0


@pytest.mark.unit
def test_single_instance_win32_idempotency_simulated(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulates Win32 CreateMutexW ERROR_ALREADY_EXISTS to verify idempotent re-acquisition."""
    owned: dict[str, int] = {}
    handles: dict[int, str] = {}
    next_handle = 100
    last_error_box = [0]
    create_calls: list[str] = []
    closed_handles: list[int] = []

    class _FakeKernel32:
        def CreateMutexW(self, _sec: object, _initial: bool, name: str) -> int:
            nonlocal next_handle
            create_calls.append(name)
            next_handle += 1
            handle = next_handle
            if name in owned:
                last_error_box[0] = 183  # ERROR_ALREADY_EXISTS
                return handle
            owned[name] = handle
            handles[handle] = name
            last_error_box[0] = 0
            return handle

        def CloseHandle(self, handle: int) -> int:
            closed_handles.append(handle)
            name = handles.pop(handle, None)
            if name is not None and owned.get(name) == handle:
                owned.pop(name, None)
            return 1

    def _set_last_error(code: int) -> None:
        last_error_box[0] = code

    def _get_last_error() -> int:
        return last_error_box[0]

    monkeypatch.setattr(core_platform.sys, "platform", "win32")
    monkeypatch.setattr(core_platform, "_kernel32", _FakeKernel32())
    monkeypatch.setattr(core_platform.ctypes, "set_last_error", _set_last_error, raising=False)
    monkeypatch.setattr(core_platform.ctypes, "get_last_error", _get_last_error, raising=False)

    with SingleInstanceLock(mutex_name="Local\\SimA") as lock:
        assert lock.acquire() is True  # Idempotent re-acquisition via context manager
        assert create_calls == ["Local\\SimA"]

        contender = SingleInstanceLock(mutex_name="Local\\SimA")
        assert contender.acquire() is False

        # Changing target mutex name closes previous handle and acquires the new mutex
        lock.mutex_name = "Local\\SimB"
        assert lock.acquire() is True
        assert create_calls[-1] == "Local\\SimB"
        assert "Local\\SimA" not in owned
        assert "Local\\SimB" in owned

    assert not owned


@pytest.mark.unit
def test_read_file_shared_text_nonexistent_raises_immediately_without_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """read_file_shared_text() raises FileNotFoundError on Win32 without calling open()."""
    if sys.platform != "win32":
        pytest.skip("Win32 CreateFileW specific behavior")

    open_called = False

    def _spy_open(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal open_called
        open_called = True
        raise AssertionError("builtins.open must not be called")

    monkeypatch.setattr(builtins, "open", _spy_open)
    with pytest.raises(FileNotFoundError):
        read_file_shared_text(str(tmp_path / "does_not_exist_file.json"))
    assert open_called is False


class _FakeKernel32:
    def __init__(self, ret_val: int = 1, avail_bytes: int = 0) -> None:
        self.ret_val = ret_val
        self.avail_bytes = avail_bytes

    def PeekNamedPipe(
        self, _h: Any, _buf: Any, _sz: Any, _read: Any, avail_ref: Any, _left: Any
    ) -> int:
        if avail_ref is not None:
            ctypes.cast(avail_ref, ctypes.POINTER(ctypes.c_ulong))[0] = self.avail_bytes
        return self.ret_val


@pytest.mark.unit
def test_peek_named_pipe_ready_cross_platform_and_backoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verifies peek_named_pipe_ready across platforms, invalid handles, adaptive backoff, and errors."""
    monkeypatch.setattr(sys, "platform", "linux")
    assert peek_named_pipe_ready(123) is True
    assert peek_named_pipe_ready(None) is True

    class MockStream:
        def fileno(self) -> int:
            raise OSError("Not a real fd")

    fake_kernel32 = _FakeKernel32(ret_val=1, avail_bytes=42)
    now = [100.0]
    sleeps: list[float] = []

    def _fake_sleep(duration: float) -> None:
        sleeps.append(duration)
        now[0] += duration

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(core_platform, "_kernel32", fake_kernel32)
    monkeypatch.setattr(core_platform.time, "sleep", _fake_sleep)

    for invalid in (None, MockStream(), -1):
        assert peek_named_pipe_ready(invalid) is True

    assert peek_named_pipe_ready(999, timeout=0.05, monotonic_provider=lambda: now[0]) is True
    assert sleeps == []

    fake_kernel32.avail_bytes = 0
    assert peek_named_pipe_ready(999, timeout=0.05, monotonic_provider=lambda: now[0]) is False
    assert sleeps == pytest.approx([0.001, 0.002, 0.004, 0.008, 0.015, 0.015, 0.005])
    assert max(sleeps) <= 0.015
    assert now[0] == pytest.approx(100.05)

    fake_kernel32.ret_val = 0
    with pytest.raises(ConnectionError, match="Named pipe broken or closed"):
        peek_named_pipe_ready(999, timeout=0.05, monotonic_provider=lambda: now[0])


# ---------------------------------------------------------------------------
# Smoke Test and Early Exit for main() Entrypoint
# ---------------------------------------------------------------------------


def _copy_assets(tmp_path: Path, *, exclude: str) -> Path:
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir(exist_ok=True)
    for name in ("icon.png", "icon.ico", "bridge.zip", "game_data.json"):
        if name != exclude:
            shutil.copy2(get_resource_path(name), assets_dir / name)
    return assets_dir


@pytest.mark.integration
def test_main_already_running_and_smoke_test_invocations() -> None:
    """main() exits 0 if already running or under --smoke-test."""
    with pytest.raises(SystemExit) as exc1:
        main(argv=[], is_running_check=lambda: True)
    assert exc1.value.code == 0

    with pytest.raises(SystemExit) as exc2:
        main(argv=["expedition33_rpc", "--smoke-test"])
    assert exc2.value.code == 0


@pytest.mark.unit
def test_smoke_test_runs_without_tkinter(monkeypatch: pytest.MonkeyPatch) -> None:
    """run_smoke_test succeeds even if tkinter is uninstalled/unavailable."""
    modules_dict = cast("dict[str, Any]", sys.modules)
    monkeypatch.setitem(modules_dict, "tkinter", None)
    monkeypatch.setitem(modules_dict, "_tkinter", None)
    with pytest.raises(SystemExit) as exc_info:
        run_smoke_test()
    assert exc_info.value.code == 0


@pytest.mark.unit
def test_smoke_test_missing_assets_and_missing_icon_exit_one(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exc_assets:
        run_smoke_test(assets_dir=tmp_path / "missing_assets")
    assert exc_assets.value.code == 1

    class NullIconTrayApp:
        def get_icon_image(self) -> object:
            return None

    with pytest.raises(SystemExit) as exc_icon:
        run_smoke_test(tray_app_factory=lambda _orch: NullIconTrayApp())
    assert exc_icon.value.code == 1


@pytest.mark.unit
def test_smoke_test_default_and_explicit_settings_isolation(tmp_path: Path) -> None:
    """run_smoke_test() isolates default settings in TemporaryDirectory and supports explicit settings_path."""
    repo_root = Path(__file__).resolve().parents[2]
    isolated_config = tmp_path / "user_config"
    custom_settings = tmp_path / "custom" / "settings.json"

    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo_root / "src")
    env["APPDATA"] = str(isolated_config)
    env["XDG_CONFIG_HOME"] = str(isolated_config)
    env["PYSTRAY_BACKEND"] = "dummy"

    script = (
        "from pathlib import Path\n"
        "from expedition33_rpc.core.smoke import run_smoke_test\n"
        "for target in (None, Path(r'" + str(custom_settings) + "')):\n"
        "    try:\n"
        "        run_smoke_test(settings_path=target)\n"
        "    except SystemExit as exc:\n"
        "        assert exc.code == 0, f'Unexpected exit code: {exc.code}'\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=10.0,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert custom_settings.parent.is_dir()
    assert not isolated_config.exists()


@pytest.mark.unit
@pytest.mark.parametrize("bad_content", ["{invalid-json", "[]", "{}"])
def test_smoke_test_invalid_game_data_json_exits_one(tmp_path: Path, bad_content: str) -> None:
    assets_dir = _copy_assets(tmp_path, exclude="game_data.json")
    (assets_dir / "game_data.json").write_text(bad_content, encoding="utf-8")
    with pytest.raises(SystemExit) as exc_info:
        run_smoke_test(settings_path=tmp_path / "settings.json", assets_dir=assets_dir)
    assert exc_info.value.code == 1


@pytest.mark.unit
@pytest.mark.parametrize("zip_mode", ["corrupt", "missing_lua"])
def test_smoke_test_invalid_or_incomplete_bridge_zip_exits_one(
    tmp_path: Path, zip_mode: str
) -> None:
    assets_dir = _copy_assets(tmp_path, exclude="bridge.zip")
    bridge_zip = assets_dir / "bridge.zip"
    if zip_mode == "corrupt":
        bridge_zip.write_bytes(b"not-a-valid-zip-archive")
    else:
        with zipfile.ZipFile(bridge_zip, "w") as zf:
            zf.writestr("dwmapi.dll", b"dummy")
    with pytest.raises(SystemExit) as exc_info:
        run_smoke_test(settings_path=tmp_path / "settings.json", assets_dir=assets_dir)
    assert exc_info.value.code == 1


@pytest.mark.integration
def test_main_runs_and_releases_lock(tmp_path: Path) -> None:
    """Normal main() execution wires orchestrator/app and releases lock upon exit."""
    events: list[str] = []
    seen: list[AppOrchestrator] = []

    class FakeApp:
        def __init__(self, orchestrator: AppOrchestrator) -> None:
            seen.append(orchestrator)

        def run(self) -> None:
            events.append("run")

    orchestrator = AppOrchestrator(
        detector=GameDetector(bridge_provider=None, process_scanner=list),
        rpc_manager=DiscordRPCManager(
            client=DiscordIPCClient(client_id="main_test", transport=DiscordPipeSimulator())
        ),
        updater=FakeUpdater(),
        settings_service=SettingsService(path=tmp_path / "settings.json"),
        bridge_installer=FakeBridgeInstaller(),
        startup_service=FakeStartupService(),
        auto_install_bridge=False,
        sync_startup=False,
    )
    main(
        argv=[],
        is_running_check=lambda: False,
        release_lock=lambda: events.append("release"),
        orchestrator=orchestrator,
        app_factory=FakeApp,
    )
    assert events == ["run", "release"]
    assert seen == [orchestrator]


@pytest.mark.unit
def test_pep562_dir_and_lazy_exports() -> None:
    """Verifies PEP 562 __dir__() and lazy exports across package namespaces."""
    import expedition33_rpc
    import expedition33_rpc.core
    import expedition33_rpc.detection

    bad_name = "non_existent_attribute_xyz"
    for mod in (expedition33_rpc, expedition33_rpc.core, expedition33_rpc.detection):
        for name in mod.__all__:
            assert hasattr(mod, name)
        with pytest.raises(AttributeError):
            _ = getattr(mod, bad_name)

    assert expedition33_rpc.main is not None
    assert expedition33_rpc.core.get_resource_path is not None
    assert expedition33_rpc.detection.GameDetector is not None
