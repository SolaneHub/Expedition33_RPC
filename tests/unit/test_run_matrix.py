"""Behavioral unit tests for tools/run_matrix.py."""

from __future__ import annotations

import subprocess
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


def _tool_name(command: list[str]) -> str:
    """Return the invoked tool stem, handling direct executables and `uv run <tool>`."""
    if len(command) >= 3 and command[0] == "uv" and command[1] == "run":
        return Path(command[2]).stem
    return Path(command[0]).stem


def _extract_pytest_markers(command: list[str]) -> set[str]:
    """Extract marker names referenced by a pytest `-m` expression."""
    if "-m" not in command:
        return set()
    expr = command[command.index("-m") + 1]
    return {token for token in expr.replace("(", " ").replace(")", " ").split() if token != "or"}


def _has_step(steps: list[MatrixStep], *, tool: str, contains: str) -> bool:
    return any(
        _tool_name(step.command) == tool and any(contains in arg for arg in step.command)
        for step in steps
    )


@pytest.mark.unit
def test_tier_step_hierarchy_commands_and_slas() -> None:
    assert set(TIER_SLAS) == {"fast", "pr", "release", "soak"}
    fast_sla = TIER_SLAS["fast"]
    pr_sla = TIER_SLAS["pr"]
    release_sla = TIER_SLAS["release"]
    assert fast_sla is not None and pr_sla is not None and release_sla is not None
    assert 0.0 < fast_sla < pr_sla < release_sla
    assert TIER_SLAS["soak"] is None

    fast_steps = get_steps_for_tier("fast")
    pr_steps = get_steps_for_tier("pr")
    release_steps = get_steps_for_tier("release")
    soak_steps = get_steps_for_tier("soak")

    assert len(fast_steps) < len(pr_steps) < len(release_steps)
    assert len(soak_steps) >= 1

    # Core quality gates (fast ⊂ pr ⊂ release)
    for tier_steps in (fast_steps, pr_steps, release_steps):
        assert _has_step(tier_steps, tool="ruff", contains="check")
        assert _has_step(tier_steps, tool="ruff", contains="--check")
        pyright_steps = [s for s in tier_steps if _tool_name(s.command) == "pyright"]
        assert len(pyright_steps) == 1
        pytest_steps = [s for s in tier_steps if _tool_name(s.command) == "pytest"]
        assert len(pytest_steps) == 1

    # fast scopes pyright to src; pr and release run full workspace pyright
    fast_pyright = next(s for s in fast_steps if _tool_name(s.command) == "pyright")
    pr_pyright = next(s for s in pr_steps if _tool_name(s.command) == "pyright")
    release_pyright = next(s for s in release_steps if _tool_name(s.command) == "pyright")
    assert "src" in fast_pyright.command
    assert "src" not in pr_pyright.command
    assert "src" not in release_pyright.command

    # Higher tiers strictly add checks while preserving lower-tier checks
    assert not _has_step(fast_steps, tool="python", contains="build_bridge_zip.py")
    assert _has_step(pr_steps, tool="python", contains="build_bridge_zip.py")
    assert _has_step(release_steps, tool="python", contains="build_bridge_zip.py")
    assert not _has_step(pr_steps, tool="python", contains="verify_game_data.py")
    assert _has_step(release_steps, tool="python", contains="verify_game_data.py")
    assert not _has_step(pr_steps, tool="python", contains="--smoke-test")
    assert _has_step(release_steps, tool="python", contains="--smoke-test")

    # Pytest marker sets monotonically widen: fast ⊂ pr ⊂ release
    marker_sets = {
        name: _extract_pytest_markers(
            next(s for s in steps if _tool_name(s.command) == "pytest").command
        )
        for name, steps in (
            ("fast", fast_steps),
            ("pr", pr_steps),
            ("release", release_steps),
            ("soak", soak_steps),
        )
    }
    assert {"unit", "integration"} <= marker_sets["fast"]
    assert marker_sets["fast"] < marker_sets["pr"] < marker_sets["release"]
    assert "slow_integration" in marker_sets["pr"]
    assert "ci" in marker_sets["release"]
    assert marker_sets["soak"] == {"soak"}

    # Headless backend enforced on every pytest and smoke-test step across all tiers
    for tier_steps in (fast_steps, pr_steps, release_steps, soak_steps):
        for step in tier_steps:
            if _tool_name(step.command) == "pytest" or "--smoke-test" in step.command:
                assert step.env_overrides == {"PYSTRAY_BACKEND": "dummy"}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("strict_sla", "ticks", "expected_rc"),
    [
        (True, [0.0, 1.0, 1.5, 6.0], 1),
        (True, [0.0, 1.0, 1.5, 2.0], 0),
        (False, [0.0, 1.0, 1.5, 6.0], 0),
    ],
)
def test_run_tier_strict_sla_enforced(
    monkeypatch: pytest.MonkeyPatch,
    strict_sla: bool,
    ticks: list[float],
    expected_rc: int,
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
    assert run_tier("fast", strict_sla=strict_sla) == expected_rc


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
