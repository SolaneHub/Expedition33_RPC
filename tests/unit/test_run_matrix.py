"""Unit tests for tools/run_matrix.py."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from tools.run_matrix import (
    TIER_SLAS,
    MatrixStep,
    get_steps_for_tier,
    parse_args,
    resolve_tool_command,
    run_tier,
)


@pytest.mark.unit
def test_parse_args_valid_tiers() -> None:
    for tier in ("fast", "pr", "release", "soak"):
        ns = parse_args(["--tier", tier])
        assert ns.tier == tier
        assert ns.strict_sla is False

    ns_strict = parse_args(["--tier", "fast", "--strict-sla"])
    assert ns_strict.strict_sla is True


@pytest.mark.unit
def test_parse_args_invalid_tier_exits() -> None:
    with pytest.raises(SystemExit):
        parse_args(["--tier", "unknown"])


@pytest.mark.unit
def test_tier_step_hierarchy_and_commands() -> None:
    fast_steps = get_steps_for_tier("fast")
    pr_steps = get_steps_for_tier("pr")
    release_steps = get_steps_for_tier("release")
    soak_steps = get_steps_for_tier("soak")

    assert len(fast_steps) == 4
    assert pr_steps[: len(fast_steps)] == fast_steps
    assert release_steps[: len(pr_steps)] == pr_steps

    # Verify PYSTRAY_BACKEND=dummy on pytest and smoke-test steps
    for step in release_steps:
        if Path(step.command[0]).stem == "pytest" or "--smoke-test" in step.command:
            assert step.env_overrides == {"PYSTRAY_BACKEND": "dummy"}
        assert "npx" not in step.command
        assert "prettier" not in step.command

    assert any("soak" in step.command for step in soak_steps)


@pytest.mark.unit
def test_tier_slas_defined() -> None:
    assert TIER_SLAS["fast"] == 5.0
    assert TIER_SLAS["pr"] == 8.0
    assert TIER_SLAS["release"] == 15.0
    assert TIER_SLAS["soak"] is None


@pytest.mark.unit
def test_resolve_tool_command_venv_posix(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_python = bin_dir / "python"
    fake_python.write_text("", encoding="utf-8")
    fake_ruff = bin_dir / "ruff"
    fake_ruff.write_text("", encoding="utf-8")

    with (
        patch("tools.run_matrix.sys.executable", str(fake_python)),
        patch("tools.run_matrix.sys.platform", "darwin"),
    ):
        assert resolve_tool_command("python", "-m", "pytest") == [str(fake_python), "-m", "pytest"]
        assert resolve_tool_command("ruff", "check") == [str(fake_ruff), "check"]


@pytest.mark.unit
def test_resolve_tool_command_venv_windows(tmp_path: Path) -> None:
    scripts_dir = tmp_path / "Scripts"
    scripts_dir.mkdir()
    fake_python = scripts_dir / "python.exe"
    fake_python.write_text("", encoding="utf-8")
    fake_pytest = scripts_dir / "pytest.exe"
    fake_pytest.write_text("", encoding="utf-8")

    with (
        patch("tools.run_matrix.sys.executable", str(fake_python)),
        patch("tools.run_matrix.sys.platform", "win32"),
    ):
        assert resolve_tool_command("pytest", "-m", "unit") == [str(fake_pytest), "-m", "unit"]


@pytest.mark.unit
def test_resolve_tool_command_fallbacks(tmp_path: Path) -> None:
    fake_python = tmp_path / "bin" / "python"
    fake_python.parent.mkdir()
    fake_python.write_text("", encoding="utf-8")

    with (
        patch("tools.run_matrix.sys.executable", str(fake_python)),
        patch("tools.run_matrix.shutil.which", return_value="/usr/local/bin/pyright"),
    ):
        assert resolve_tool_command("pyright") == ["/usr/local/bin/pyright"]

    with (
        patch("tools.run_matrix.sys.executable", str(fake_python)),
        patch("tools.run_matrix.shutil.which", return_value=None),
    ):
        assert resolve_tool_command("pyright", "--strict") == ["uv", "run", "pyright", "--strict"]


@pytest.mark.unit
def test_run_tier_strict_sla_enforced() -> None:
    step = MatrixStep("Dummy Step", ["python", "--version"])
    completed = MagicMock(returncode=0)

    with (
        patch("tools.run_matrix.get_steps_for_tier", return_value=[step]),
        patch("tools.run_matrix.subprocess.run", return_value=completed),
        patch("tools.run_matrix.time.monotonic", side_effect=[0.0, 1.0, 1.5, 6.0]),
    ):
        assert run_tier("fast", strict_sla=True) == 1

    with (
        patch("tools.run_matrix.get_steps_for_tier", return_value=[step]),
        patch("tools.run_matrix.subprocess.run", return_value=completed),
        patch("tools.run_matrix.time.monotonic", side_effect=[0.0, 1.0, 1.5, 2.0]),
    ):
        assert run_tier("fast", strict_sla=True) == 0
