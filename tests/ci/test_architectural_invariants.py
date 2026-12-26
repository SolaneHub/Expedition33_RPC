"""CI tests validating architectural invariants and temporal decoupling across the codebase."""

from __future__ import annotations

import ast
import struct
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.ci

SRC_DIR = Path(__file__).resolve().parents[2] / "src" / "expedition33_rpc"
REPO_ROOT = SRC_DIR.parents[1]

_FORBIDDEN_TIMESTAMP_TARGETS = frozenset({"start_timestamp", "timestamps", "start", "start_time"})
_LOW_LEVEL_OS_MODULES = frozenset({"ctypes", "winreg", "fcntl", "msvcrt"})
_PRUNED_PRESENCE_FIELDS = frozenset({"party_id", "party_size", "small_image", "small_text"})

MODULE_TIERS: dict[str, int] = {
    # Tier 0: Pure primitives, platform, resources, settings, timer_tracker
    "_version": 0,
    "core.platform": 0,
    "core.resources": 0,
    "core.settings": 0,
    "detection.timer_tracker": 0,
    # Tier 1: Static data, startup, updater
    "detection.game_data": 1,
    "core.startup": 1,
    "integrations.updater": 1,
    # Tier 2: Normalization, steam resolver, language reader
    "detection.normalization": 2,
    "detection.steam_resolver": 2,
    "detection.language_reader": 2,
    # Tier 3: Presence, bridge_provider, detector, save_reader
    "core.presence": 3,
    "detection.bridge_provider": 3,
    "detection.detector": 3,
    "detection.save_reader": 3,
    # Tier 4: Presentation, discord_rpc, bridge_installer
    "ui.presentation": 4,
    "integrations.discord_rpc": 4,
    "integrations.bridge_installer": 4,
    # Tier 5: Orchestration, tray, smoke, app, entrypoints, package __init__s
    "core.orchestrator": 5,
    "ui.tray_app": 5,
    "core.smoke": 5,
    "core.app": 5,
    "__main__": 5,
    "__init__": 5,
    "core.__init__": 5,
    "detection.__init__": 5,
    "integrations.__init__": 5,
    "ui.__init__": 5,
}


def _parse_file(py_file: Path) -> ast.Module:
    """Parse a Python source file into an AST module."""
    return ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))


def _iter_src_files() -> list[Path]:
    """Return sorted list of all Python files under src/expedition33_rpc/."""
    py_files = sorted(SRC_DIR.rglob("*.py"))
    assert py_files, "No python files found in src/expedition33_rpc"
    return py_files


def _module_name_from_path(py_file: Path) -> str:
    """Convert a path under src/expedition33_rpc/ to its dotted module name."""
    rel = py_file.relative_to(SRC_DIR).with_suffix("")
    return ".".join(rel.parts)


def _is_time_monotonic(node: ast.AST) -> bool:
    """Check if AST node represents time.monotonic / monotonic call or reference."""
    if isinstance(node, ast.Attribute) and node.attr == "monotonic":
        return True
    return isinstance(node, ast.Name) and node.id == "monotonic"


def _is_time_time(node: ast.AST) -> bool:
    """Check if AST node represents time.time / time call or reference."""
    if isinstance(node, ast.Attribute) and node.attr == "time":
        return True
    return isinstance(node, ast.Name) and node.id == "time"


def _is_type_checking_guard(node: ast.If) -> bool:
    """Return True if an ast.If test is `TYPE_CHECKING` or `typing.TYPE_CHECKING`."""
    test = node.test
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    return (
        isinstance(test, ast.Attribute)
        and test.attr == "TYPE_CHECKING"
        and isinstance(test.value, ast.Name)
        and test.value.id == "typing"
    )


def _iter_runtime_nodes(node: ast.AST) -> list[ast.AST]:
    """Collect AST nodes excluding `if TYPE_CHECKING:` bodies."""
    collected: list[ast.AST] = []
    stack: list[ast.AST] = [node]
    while stack:
        current = stack.pop()
        collected.append(current)
        if isinstance(current, ast.If) and _is_type_checking_guard(current):
            stack.extend(current.orelse)
            continue
        stack.extend(ast.iter_child_nodes(current))
    return collected


def _resolve_relative_import(importer_mod: str, level: int, target: str | None) -> str:
    """Resolve a relative import to a dotted module name under expedition33_rpc."""
    pkg_parts = importer_mod.split(".")[:-1]
    if level > 1:
        pkg_parts = pkg_parts[: len(pkg_parts) - (level - 1)]
    if target:
        return ".".join([*pkg_parts, target])
    return ".".join(pkg_parts)


def _target_names(targets: list[ast.expr]) -> set[str]:
    """Extract simple Name or Attribute names from assignment targets."""
    names: set[str] = set()
    for target in targets:
        if isinstance(target, ast.Name):
            names.add(target.id)
        elif isinstance(target, ast.Attribute):
            names.add(target.attr)
    return names


def _extract_tier_markers(node: ast.expr) -> set[str]:
    tier_names = {"unit", "integration", "slow_integration", "ci", "soak"}
    return {
        child.attr
        for child in ast.walk(node)
        if isinstance(child, ast.Attribute) and child.attr in tier_names
    }


@pytest.mark.ci
def test_all_src_files_ast_parseable() -> None:
    """Verifies that every python file in src/expedition33_rpc can be parsed via ast.parse."""
    for py_file in _iter_src_files():
        tree = _parse_file(py_file)
        assert isinstance(tree, ast.Module)


@pytest.mark.ci
def test_no_monotonic_on_wire_or_start_timestamps() -> None:
    """Verifies time.monotonic is never assigned or passed to outbound/start timestamp fields."""
    rel_paths = (
        "integrations/discord_rpc.py",
        "ui/presentation.py",
        "core/presence.py",
        "detection/detector.py",
        "detection/timer_tracker.py",
    )
    violations: list[str] = []

    for rel_path in rel_paths:
        py_file = SRC_DIR / rel_path
        assert py_file.exists(), f"File missing: {py_file}"
        tree = _parse_file(py_file)

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg in _FORBIDDEN_TIMESTAMP_TARGETS and any(
                        _is_time_monotonic(child) for child in ast.walk(kw.value)
                    ):
                        violations.append(
                            f"{rel_path}:{node.lineno} passes monotonic to '{kw.arg}'"
                        )
            elif isinstance(node, ast.Assign):
                matched = _target_names(node.targets) & _FORBIDDEN_TIMESTAMP_TARGETS
                if matched and any(_is_time_monotonic(child) for child in ast.walk(node.value)):
                    violations.append(
                        f"{rel_path}:{node.lineno} assigns monotonic to {sorted(matched)}"
                    )
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                matched = _target_names([node.target]) & _FORBIDDEN_TIMESTAMP_TARGETS
                if matched and any(_is_time_monotonic(child) for child in ast.walk(node.value)):
                    violations.append(
                        f"{rel_path}:{node.lineno} assigns monotonic to {sorted(matched)}"
                    )

    assert not violations, "Monotonic clock leaked to wire/start timestamp(s):\n" + "\n".join(
        violations
    )


@pytest.mark.ci
def test_orchestrator_wait_and_deadline_no_time_time() -> None:
    """Verifies orchestrator.py never invokes time.time() in _stop_event.wait or deadline calculations."""
    orch_file = SRC_DIR / "core" / "orchestrator.py"
    assert orch_file.exists()
    tree = _parse_file(orch_file)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr == "wait"
                and isinstance(func.value, ast.Attribute)
                and func.value.attr == "_stop_event"
            ):
                for child in ast.walk(node):
                    if isinstance(child, ast.Call) and _is_time_time(child.func):
                        pytest.fail(
                            f"time.time() invoked in _stop_event.wait call at line {node.lineno}"
                        )

        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and "deadline" in target.id.lower():
                    for child in ast.walk(node.value):
                        if isinstance(child, ast.Call) and _is_time_time(child.func):
                            pytest.fail(
                                f"time.time() invoked in deadline calculation at line {node.lineno}"
                            )


@pytest.mark.ci
def test_orchestrator_stop_monotonic_decoupling() -> None:
    """Asserts AppOrchestrator.stop uses the injected monotonic_provider rather than time.monotonic()."""
    orch_file = SRC_DIR / "core" / "orchestrator.py"
    assert orch_file.exists()
    tree = _parse_file(orch_file)

    found_stop = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "AppOrchestrator":
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "stop":
                    found_stop = True
                    for sub in ast.walk(item):
                        if isinstance(sub, ast.Call) and _is_time_monotonic(sub.func):
                            pytest.fail(
                                f"Direct time.monotonic() call in AppOrchestrator.stop at {orch_file.name}:{sub.lineno}"
                            )

    assert found_stop, "AppOrchestrator.stop method not found in AST"


@pytest.mark.ci
def test_clock_decoupling_bridge_and_rpc_manager() -> None:
    """Asserts DiscordRPCManager.connect() and BridgeStateProvider never call time.time() directly."""
    discord_file = SRC_DIR / "integrations" / "discord_rpc.py"
    assert discord_file.exists()
    for node in ast.walk(_parse_file(discord_file)):
        if isinstance(node, ast.ClassDef) and node.name == "DiscordRPCManager":
            for item in node.body:
                if (
                    isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and item.name == "connect"
                ):
                    for sub in ast.walk(item):
                        if isinstance(sub, ast.Call) and _is_time_time(sub.func):
                            pytest.fail(
                                f"Direct time.time() call in DiscordRPCManager.connect() at line {sub.lineno}"
                            )

    bridge_file = SRC_DIR / "detection" / "bridge_provider.py"
    assert bridge_file.exists()
    for node in ast.walk(_parse_file(bridge_file)):
        if isinstance(node, ast.ClassDef) and node.name == "BridgeStateProvider":
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for sub in ast.walk(item):
                        if isinstance(sub, ast.Call) and _is_time_time(sub.func):
                            pytest.fail(
                                f"Direct time.time() call in BridgeStateProvider.{item.name} at line {sub.lineno}"
                            )


@pytest.mark.ci
def test_timer_tracker_no_epoch_to_monotonic() -> None:
    """Asserts ZoneTimerTracker.update() never assigns epoch parameters to monotonic targets."""
    tracker_file = SRC_DIR / "detection" / "timer_tracker.py"
    tree = _parse_file(tracker_file)

    monotonic_targets = {"now_monotonic", "_combat_start_monotonic"}
    found_update = False

    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "ZoneTimerTracker":
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "update":
                    found_update = True
                    for sub in ast.walk(item):
                        if isinstance(sub, ast.Assign):
                            matched = _target_names(sub.targets) & monotonic_targets
                            if matched:
                                for val_node in ast.walk(sub.value):
                                    if (
                                        isinstance(val_node, ast.Name)
                                        and "epoch" in val_node.id.lower()
                                    ):
                                        pytest.fail(
                                            f"Epoch value '{val_node.id}' assigned to {sorted(matched)} "
                                            f"at {tracker_file.name}:{sub.lineno}"
                                        )

    assert found_update, "ZoneTimerTracker.update method not found in AST"


@pytest.mark.ci
def test_core_classes_no_ambiguous_clock_params() -> None:
    """Asserts core classes never declare ambiguous 'now' or 'time_provider' parameters."""
    target_classes = {
        "BridgeStateProvider",
        "GameDetector",
        "AppOrchestrator",
        "DiscordRPCManager",
        "ZoneTimerTracker",
    }
    found_classes: set[str] = set()

    for py_file in _iter_src_files():
        for node in ast.walk(_parse_file(py_file)):
            if isinstance(node, ast.ClassDef) and node.name in target_classes:
                found_classes.add(node.name)
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        all_params = [arg.arg for arg in item.args.args + item.args.kwonlyargs]
                        for forbidden in ("now", "time_provider"):
                            assert forbidden not in all_params, (
                                f"Ambiguous parameter '{forbidden}' in {node.name}.{item.name} "
                                f"at {py_file.name}:{item.lineno}"
                            )

    assert found_classes == target_classes, (
        f"Missing classes in AST search: {sorted(target_classes - found_classes)}"
    )


@pytest.mark.ci
def test_discord_ipc_read_exact_no_direct_monotonic() -> None:
    """Asserts DiscordIPCClient._read_exact() does not call time.monotonic() directly."""
    rpc_file = SRC_DIR / "integrations" / "discord_rpc.py"
    tree = _parse_file(rpc_file)

    found_method = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "DiscordIPCClient":
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "_read_exact":
                    found_method = True
                    for sub in ast.walk(item):
                        if isinstance(sub, ast.Call) and _is_time_monotonic(sub.func):
                            pytest.fail(
                                f"Direct time.monotonic() call in DiscordIPCClient._read_exact "
                                f"at {rpc_file.name}:{sub.lineno}"
                            )

    assert found_method, "DiscordIPCClient._read_exact method not found in AST"


@pytest.mark.ci
def test_os_boundary_centralized_in_platform() -> None:
    """Verifies low-level OS modules, AF_UNIX, and raw 'r+b' pipe opens stay inside core/platform.py."""
    platform_file = (SRC_DIR / "core" / "platform.py").resolve()
    violations: list[str] = []

    for py_file in _iter_src_files():
        if py_file.resolve() == platform_file:
            continue
        rel = py_file.relative_to(SRC_DIR)

        for node in ast.walk(_parse_file(py_file)):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in _LOW_LEVEL_OS_MODULES:
                        violations.append(f"{rel}:{node.lineno} imports '{alias.name}'")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.split(".")[0] in _LOW_LEVEL_OS_MODULES:
                    violations.append(f"{rel}:{node.lineno} imports from '{node.module}'")
            elif isinstance(node, ast.Call):
                func = node.func
                if (
                    isinstance(func, ast.Attribute)
                    and isinstance(func.value, ast.Name)
                    and func.value.id in _LOW_LEVEL_OS_MODULES
                ):
                    violations.append(f"{rel}:{node.lineno} calls '{func.value.id}.{func.attr}'")
                if isinstance(func, ast.Name) and func.id == "open":
                    for arg in node.args[1:2]:
                        if isinstance(arg, ast.Constant) and arg.value == "r+b":
                            violations.append(f"{rel}:{node.lineno} calls open(..., 'r+b')")
                    for kw in node.keywords:
                        if (
                            kw.arg == "mode"
                            and isinstance(kw.value, ast.Constant)
                            and kw.value.value == "r+b"
                        ):
                            violations.append(f"{rel}:{node.lineno} calls open(..., mode='r+b')")
            if (isinstance(node, ast.Attribute) and node.attr == "AF_UNIX") or (
                isinstance(node, ast.Name) and node.id == "AF_UNIX"
            ):
                violations.append(f"{rel}:{node.lineno} references AF_UNIX")

    assert not violations, (
        "OS/platform boundary violations found outside core/platform.py:\n" + "\n".join(violations)
    )


@pytest.mark.ci
def test_bridge_state_provider_no_sleep_in_hot_loop() -> None:
    """Verifies BridgeStateProvider does not invoke time.sleep() / sleep()."""
    bridge_file = SRC_DIR / "detection" / "bridge_provider.py"
    assert bridge_file.exists()
    tree = _parse_file(bridge_file)

    bridge_classes = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "BridgeStateProvider"
    ]
    assert bridge_classes, "BridgeStateProvider class definition not found in bridge_provider.py"

    for cls_node in bridge_classes:
        for node in ast.walk(cls_node):
            if isinstance(node, ast.Call):
                func = node.func
                is_sleep = (
                    isinstance(func, ast.Attribute)
                    and func.attr == "sleep"
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "time"
                ) or (isinstance(func, ast.Name) and func.id == "sleep")
                if is_sleep:
                    pytest.fail(
                        f"Anti-jitter violation: sleep() called inside BridgeStateProvider "
                        f"at line {node.lineno}"
                    )


@pytest.mark.ci
def test_yagni_contract_no_pruned_fields() -> None:
    """Forbids pruned presence fields (party_id, party_size, small_image, small_text)."""
    violations: list[str] = []

    for rel_path in ("core/presence.py", "integrations/discord_rpc.py"):
        target = SRC_DIR / rel_path
        assert target.exists(), f"File missing: {target}"
        for node in ast.walk(_parse_file(target)):
            if isinstance(node, ast.Name) and node.id in _PRUNED_PRESENCE_FIELDS:
                violations.append(f"{rel_path}:{node.lineno} references '{node.id}'")
            elif isinstance(node, ast.Attribute) and node.attr in _PRUNED_PRESENCE_FIELDS:
                violations.append(f"{rel_path}:{node.lineno} accesses '.{node.attr}'")
            elif isinstance(node, ast.arg) and node.arg in _PRUNED_PRESENCE_FIELDS:
                violations.append(f"{rel_path}:{node.lineno} declares arg '{node.arg}'")
            elif isinstance(node, ast.keyword) and node.arg in _PRUNED_PRESENCE_FIELDS:
                violations.append(f"{rel_path} passes keyword '{node.arg}'")
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and node.value in _PRUNED_PRESENCE_FIELDS
            ):
                violations.append(f"{rel_path}:{node.lineno} uses literal '{node.value}'")

    assert not violations, "YAGNI violation: pruned presence field(s) detected:\n" + "\n".join(
        violations
    )


@pytest.mark.ci
def test_anti_busy_spin_no_sleep_zero() -> None:
    """Asserts there are no time.sleep(0) / sleep(0) calls anywhere in src/expedition33_rpc/."""
    violations: list[str] = []
    for py_file in _iter_src_files():
        for node in ast.walk(_parse_file(py_file)):
            if isinstance(node, ast.Call):
                func = node.func
                is_sleep = (
                    isinstance(func, ast.Attribute)
                    and func.attr == "sleep"
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "time"
                ) or (isinstance(func, ast.Name) and func.id == "sleep")
                if (
                    is_sleep
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value == 0
                ):
                    rel_path = py_file.relative_to(SRC_DIR)
                    violations.append(
                        f"{rel_path}:{node.lineno} calls sleep(0) which causes busy-spinning"
                    )

    assert not violations, "Anti-busy-spin violation(s) found:\n" + "\n".join(violations)


@pytest.mark.ci
def test_layer_boundary_normalization_purity() -> None:
    """Asserts detection/normalization.py never imports GameState or any ui/core module."""
    norm_file = SRC_DIR / "detection" / "normalization.py"
    assert norm_file.exists(), f"File missing: {norm_file}"
    violations: list[str] = []

    for node in ast.walk(_parse_file(norm_file)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if any(p in ("ui", "core") for p in alias.name.split(".")):
                    violations.append(f"Import of {alias.name} at line {node.lineno}")
                if "GameState" in alias.name:
                    violations.append(f"Import of GameState in {alias.name} at line {node.lineno}")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if any(p in ("ui", "core") for p in mod.split(".")):
                violations.append(f"ImportFrom from '{mod}' at line {node.lineno}")
            for alias in node.names:
                if alias.name == "GameState":
                    violations.append(f"ImportFrom GameState from '{mod}' at line {node.lineno}")

    assert not violations, f"Layer boundary violations in {norm_file.name}:\n" + "\n".join(
        violations
    )


@pytest.mark.ci
def test_orchestrator_imports_no_symbols_from_ui() -> None:
    """Verifies that core/orchestrator.py never imports any symbols from expedition33_rpc.ui."""
    orch_file = SRC_DIR / "core" / "orchestrator.py"
    assert orch_file.exists()
    for node in ast.walk(_parse_file(orch_file)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("expedition33_rpc.ui"), (
                    f"Forbidden UI import in orchestrator: {alias.name}"
                )
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("expedition33_rpc.ui"), (
                f"Forbidden UI import from in orchestrator: {node.module}"
            )


@pytest.mark.ci
def test_strict_acyclic_import_dag() -> None:
    """Verifies the directed module dependency graph in src/expedition33_rpc/ has no cycles."""
    all_py = _iter_src_files()
    mod_to_file: dict[str, Path] = {}
    file_to_mod: dict[Path, str] = {}

    for p in all_py:
        rel = p.relative_to(SRC_DIR).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts.pop()
        mod_name = "expedition33_rpc" + (("." + ".".join(parts)) if parts else "")
        mod_to_file[mod_name] = p
        file_to_mod[p] = mod_name

    graph: dict[str, set[str]] = {m: set() for m in mod_to_file}

    def _longest_match(name: str) -> str | None:
        matched: str | None = None
        for m in mod_to_file:
            if (name == m or name.startswith(m + ".")) and (
                matched is None or len(m) > len(matched)
            ):
                matched = m
        return matched

    for py_file, cur_mod in file_to_mod.items():
        cur_pkg = cur_mod if py_file.name == "__init__.py" else cur_mod.rpartition(".")[0]
        for node in ast.walk(_parse_file(py_file)):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("expedition33_rpc"):
                        matched = _longest_match(alias.name)
                        if matched and matched != cur_mod:
                            graph[cur_mod].add(matched)
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    parts = cur_pkg.split(".")
                    if node.level <= len(parts):
                        base = ".".join(parts[: len(parts) - node.level + 1])
                        full = f"{base}.{node.module}" if node.module else base
                    else:
                        full = ""
                else:
                    full = node.module or ""

                if full.startswith("expedition33_rpc"):
                    matched = _longest_match(full)
                    if matched and matched != cur_mod:
                        graph[cur_mod].add(matched)
                    for alias in node.names:
                        cand = f"{full}.{alias.name}"
                        if cand in mod_to_file and cand != cur_mod:
                            graph[cur_mod].add(cand)

    visited: dict[str, int] = {}
    cycle: list[str] = []

    def dfs(node: str, path: list[str]) -> bool:
        visited[node] = 1
        path.append(node)
        for neighbor in sorted(graph[node]):
            if visited.get(neighbor) == 1:
                cycle.extend(path[path.index(neighbor) :] + [neighbor])
                return True
            if visited.get(neighbor) != 2 and dfs(neighbor, path):
                return True
        path.pop()
        visited[node] = 2
        return False

    for m in sorted(graph):
        if m not in visited and dfs(m, []):
            break

    assert not cycle, f"Cycle detected in import graph: {' -> '.join(cycle)}"


@pytest.mark.ci
def test_strict_6_tier_dag_hierarchy() -> None:
    """Enforces the strict 6-Tier DAG across all modules in src/expedition33_rpc/."""
    py_files = _iter_src_files()
    discovered_modules = {_module_name_from_path(f) for f in py_files}
    unclassified = discovered_modules - set(MODULE_TIERS.keys())
    assert not unclassified, f"Unclassified modules in MODULE_TIERS: {sorted(unclassified)}"

    violations: list[str] = []

    for py_file in py_files:
        importer_mod = _module_name_from_path(py_file)
        importer_tier = MODULE_TIERS[importer_mod]

        for node in _iter_runtime_nodes(_parse_file(py_file)):
            imported_mods: list[str] = []

            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "expedition33_rpc":
                        imported_mods.append("__init__")
                    elif alias.name.startswith("expedition33_rpc."):
                        imported_mods.append(alias.name.removeprefix("expedition33_rpc."))
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    resolved = _resolve_relative_import(importer_mod, node.level, node.module)
                    if resolved in MODULE_TIERS:
                        imported_mods.append(resolved)
                    elif f"{resolved}.__init__" in MODULE_TIERS:
                        imported_mods.append(f"{resolved}.__init__")
                elif node.module == "expedition33_rpc":
                    for alias in node.names:
                        if alias.name in MODULE_TIERS:
                            imported_mods.append(alias.name)
                        elif f"{alias.name}.__init__" in MODULE_TIERS:
                            imported_mods.append(f"{alias.name}.__init__")
                        else:
                            imported_mods.append("__init__")
                elif node.module and node.module.startswith("expedition33_rpc."):
                    mod_name = node.module.removeprefix("expedition33_rpc.")
                    if mod_name in MODULE_TIERS:
                        imported_mods.append(mod_name)
                    elif f"{mod_name}.__init__" in MODULE_TIERS:
                        imported_mods.append(f"{mod_name}.__init__")

            for imported_mod in imported_mods:
                if imported_mod not in MODULE_TIERS:
                    continue
                imported_tier = MODULE_TIERS[imported_mod]
                if (importer_tier < 5 and importer_tier <= imported_tier) or (
                    importer_tier == 5 and importer_tier < imported_tier
                ):
                    violations.append(
                        f"{importer_mod} (Tier {importer_tier}) -> {imported_mod} (Tier {imported_tier}) "
                        f"at line {getattr(node, 'lineno', '?')}"
                    )

    assert not violations, "6-Tier DAG violations found:\n" + "\n".join(violations)


@pytest.mark.ci
def test_no_zombie_shims_or_spec_files() -> None:
    """Asserts compat_paths.py does not exist in src/ and no *.spec file exists in root or git."""
    compat_files = list(SRC_DIR.rglob("compat_paths.py"))
    assert not compat_files, f"Zombie shim compat_paths.py found: {compat_files}"

    root_spec_files = list(REPO_ROOT.glob("*.spec"))
    assert not root_spec_files, f"Spec files found in root: {root_spec_files}"

    try:
        res = subprocess.run(
            ["git", "ls-files", "*.spec"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            tracked = [line.strip() for line in res.stdout.splitlines() if line.strip()]
            assert not tracked, f"Tracked .spec files in git: {tracked}"
    except FileNotFoundError, PermissionError:
        pass


@pytest.mark.ci
def test_all_tests_have_explicit_tier_marker() -> None:
    """Every test function in tests/ must have an explicit unit/integration/slow_integration/ci/soak marker."""
    tests_root = REPO_ROOT / "tests"
    missing: list[str] = []

    for test_file in sorted(tests_root.rglob("test_*.py")):
        tree = _parse_file(test_file)
        module_has_tier = any(
            isinstance(target, ast.Name)
            and target.id == "pytestmark"
            and _extract_tier_markers(stmt.value)
            for stmt in tree.body
            if isinstance(stmt, ast.Assign)
            for target in stmt.targets
        )
        if module_has_tier:
            continue

        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name.startswith("test_")
                and not any(_extract_tier_markers(dec) for dec in node.decorator_list)
            ):
                rel = test_file.relative_to(REPO_ROOT)
                missing.append(f"{rel}:{node.lineno} {node.name}")

    assert not missing, (
        "Tests missing explicit tier marker (unit/integration/slow_integration/ci/soak):\n"
        + "\n".join(missing)
    )


@pytest.mark.ci
def test_no_dunder_class_assignment_in_src() -> None:
    """Verifies that no module in src/expedition33_rpc assigns to .__class__."""
    violations: list[str] = []
    for py_file in _iter_src_files():
        for node in ast.walk(_parse_file(py_file)):
            targets: list[ast.expr] = []
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
                targets = [node.target]

            for target in targets:
                for child in ast.walk(target):
                    if isinstance(child, ast.Attribute) and child.attr == "__class__":
                        rel = py_file.relative_to(SRC_DIR)
                        violations.append(f"{rel}:{child.lineno}")

    assert not violations, "Forbidden assignment to .__class__ found:\n" + "\n".join(violations)


@pytest.mark.ci
def test_discord_frame_codec_encode_rejects_oversized_payload() -> None:
    """Verifies that DiscordFrameCodec.encode rejects payloads exceeding MAX_FRAME_LENGTH like decode."""
    from expedition33_rpc.integrations.discord_rpc import DiscordFrameCodec

    oversized_payload = {"data": "x" * (DiscordFrameCodec.MAX_FRAME_LENGTH + 1)}
    with pytest.raises(ValueError, match="exceeds maximum allowed"):
        DiscordFrameCodec.encode(1, oversized_payload)

    oversized_header = struct.pack(
        DiscordFrameCodec.HEADER_FORMAT, 1, DiscordFrameCodec.MAX_FRAME_LENGTH + 1
    )
    with pytest.raises(ValueError, match="exceeds maximum allowed"):
        DiscordFrameCodec.decode(oversized_header)
