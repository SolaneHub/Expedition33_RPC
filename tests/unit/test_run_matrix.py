"""Unit tests for tools/run_matrix.py."""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from tools import run_matrix
from tools.run_matrix import (
    TIER_SLAS,
    MatrixStep,
    get_steps_for_tier,
    parse_args,
    resolve_tool_command,
    run_tier,
)


def _patch_run_tier(
    monkeypatch: pytest.MonkeyPatch,
    steps: list[MatrixStep],
    runner: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    def _fake_steps(_tier: str) -> list[MatrixStep]:
        return steps

    monkeypatch.setattr(run_matrix, "get_steps_for_tier", _fake_steps)
    monkeypatch.setattr(subprocess, "run", runner)


@pytest.mark.unit
def test_parse_args_valid_and_invalid_tiers() -> None:
    for tier in ("fast", "pr", "release", "soak"):
        ns = parse_args(["--tier", tier])
        assert ns.tier == tier
        assert ns.strict_sla is False

    assert parse_args(["--tier", "fast", "--strict-sla"]).strict_sla is True
    with pytest.raises(SystemExit):
        parse_args(["--tier", "unknown"])


@pytest.mark.unit
def test_tier_step_hierarchy_commands_and_slas() -> None:
    assert TIER_SLAS == {"fast": 5.0, "pr": 8.0, "release": 25.0, "soak": None}

    fast_steps = get_steps_for_tier("fast")
    pr_steps = get_steps_for_tier("pr")
    release_steps = get_steps_for_tier("release")
    soak_steps = get_steps_for_tier("soak")

    assert (len(fast_steps), len(pr_steps), len(release_steps)) == (4, 5, 7)

    for tier_steps, expected_expr in [
        (fast_steps, "unit or integration"),
        (pr_steps, "unit or integration"),
        (release_steps, "unit or integration or ci"),
        (soak_steps, "soak"),
    ]:
        pytest_steps = [s for s in tier_steps if Path(s.command[0]).stem == "pytest"]
        assert len(pytest_steps) == 1
        assert pytest_steps[0].command[-2:] == ["-m", expected_expr]

    for step in release_steps:
        if Path(step.command[0]).stem == "pytest" or "--smoke-test" in step.command:
            assert step.env_overrides == {"PYSTRAY_BACKEND": "dummy"}
        assert "npx" not in step.command
        assert "prettier" not in step.command


@pytest.mark.unit
@pytest.mark.parametrize(
    ("platform_name", "bin_folder", "py_name", "tool_name", "extra_args"),
    [
        ("darwin", "bin", "python", "ruff", ("check",)),
        ("win32", "Scripts", "python.exe", "pytest", ("-m", "unit")),
    ],
)
def test_resolve_tool_command_venv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    platform_name: str,
    bin_folder: str,
    py_name: str,
    tool_name: str,
    extra_args: tuple[str, ...],
) -> None:
    tool_dir = tmp_path / bin_folder
    tool_dir.mkdir()
    fake_python = tool_dir / py_name
    fake_python.write_text("", encoding="utf-8")
    ext = ".exe" if platform_name == "win32" else ""
    fake_tool = tool_dir / f"{tool_name}{ext}"
    fake_tool.write_text("", encoding="utf-8")

    monkeypatch.setattr(sys, "executable", str(fake_python))
    monkeypatch.setattr(sys, "platform", platform_name)

    assert resolve_tool_command("python", "-m", "pytest") == [str(fake_python), "-m", "pytest"]
    assert resolve_tool_command(tool_name, *extra_args) == [str(fake_tool), *extra_args]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("which_result", "extra_args", "expected"),
    [
        ("/usr/local/bin/pyright", (), ["/usr/local/bin/pyright"]),
        (None, ("--strict",), ["uv", "run", "pyright", "--strict"]),
    ],
)
def test_resolve_tool_command_fallbacks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    which_result: str | None,
    extra_args: tuple[str, ...],
    expected: list[str],
) -> None:
    fake_python = tmp_path / "bin" / "python"
    fake_python.parent.mkdir()
    fake_python.write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(fake_python))

    def _fake_which(_name: str) -> str | None:
        return which_result

    monkeypatch.setattr(shutil, "which", _fake_which)
    assert resolve_tool_command("pyright", *extra_args) == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    ("ticks", "expected_rc"),
    [
        ([0.0, 1.0, 1.5, 6.0], 1),
        ([0.0, 1.0, 1.5, 2.0], 0),
    ],
)
def test_run_tier_strict_sla_enforced(
    monkeypatch: pytest.MonkeyPatch, ticks: list[float], expected_rc: int
) -> None:
    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    _patch_run_tier(
        monkeypatch,
        [MatrixStep("Dummy Step", ["python", "--version"])],
        _fake_run,
    )
    tick_iter = iter(ticks)
    monkeypatch.setattr(time, "monotonic", lambda: next(tick_iter))
    assert run_tier("fast", strict_sla=True) == expected_rc


@pytest.mark.unit
def test_run_tier_parallel_preserves_order_and_propagates_first_failure(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    steps = [
        MatrixStep("Step A", ["python", "-c", "a"]),
        MatrixStep("Step B", ["python", "-c", "b"]),
        MatrixStep("Step C", ["python", "-c", "c"]),
    ]

    def fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[-1] == "b":
            return subprocess.CompletedProcess(
                args=cmd, returncode=2, stdout="out-b\n", stderr="err-b\n"
            )
        if cmd[-1] == "c":
            return subprocess.CompletedProcess(args=cmd, returncode=3, stdout="out-c\n", stderr="")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="out-a\n", stderr="")

    _patch_run_tier(monkeypatch, steps, fake_run)
    assert run_tier("fast", strict_sla=False) == 2
    captured = capsys.readouterr()
    assert (
        captured.out.index("Step A") < captured.out.index("Step B") < captured.out.index("Step C")
    )
    assert "err-b" in captured.err
