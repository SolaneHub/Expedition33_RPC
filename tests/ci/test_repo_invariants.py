"""CI invariants validating version parity, frozen dependencies, and architecture SVG diagrams."""

from __future__ import annotations

import os
import re
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from tools.generate_diagrams import (
    PIPELINE_SVG_CONTENT,
    STATE_MACHINE_SVG_CONTENT,
    THREADING_SVG_CONTENT,
)

pytestmark = pytest.mark.ci

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = PROJECT_ROOT / "docs"
PIPELINE_SVG = DOCS_DIR / "architecture_pipeline.svg"
THREADING_SVG = DOCS_DIR / "architecture_threading.svg"
STATE_MACHINE_SVG = DOCS_DIR / "architecture_state_machine.svg"

EXPECTED_PROJECT_DEPENDENCIES = [
    "pystray>=0.19.5",
    "pillow>=10.0.0",
    "psutil>=5.9.0",
]

EXPECTED_DEV_DEPENDENCIES = [
    "pyinstaller>=6.0.0",
    "ruff>=0.9.0",
    "pyright>=1.1.0",
    "pytest>=8.0.0",
]


def test_version_parity_across_project_files() -> None:
    """Asserts that pyproject.toml, _version.py, README.md, CHANGELOG.md, and release scripts agree."""
    pyproject_data = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pyproject_version: str = pyproject_data["project"]["version"]

    version_py = (PROJECT_ROOT / "src" / "expedition33_rpc" / "_version.py").read_text(
        encoding="utf-8"
    )
    ver_match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', version_py, re.MULTILINE)
    assert ver_match is not None, "Could not find __version__ in _version.py"
    code_version = ver_match.group(1)
    assert code_version == pyproject_version

    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    readme_match = re.search(r"release-v([0-9]+\.[0-9]+\.[0-9]+)", readme)
    assert readme_match is not None, "Could not find release-vX.Y.Z badge in README.md"
    assert readme_match.group(1) == pyproject_version

    changelog = (PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    changelog_match = re.search(r"^##\s+\[v?([0-9]+\.[0-9]+\.[0-9]+)\]", changelog, re.MULTILINE)
    assert changelog_match is not None, "Could not find ## [X.Y.Z] header in CHANGELOG.md"
    assert changelog_match.group(1) == pyproject_version

    release_artifacts = (PROJECT_ROOT / ".github" / "scripts" / "release_artifacts.py").read_text(
        encoding="utf-8"
    )
    assert "src/expedition33_rpc/_version.py" in release_artifacts
    assert "src/expedition33_rpc/__init__.py" not in release_artifacts


def test_frozen_dependencies() -> None:
    """Verifies that project.dependencies and dependency-groups.dev are strictly immutable."""
    pyproject_path = PROJECT_ROOT / "pyproject.toml"
    assert pyproject_path.exists(), f"pyproject.toml missing at {pyproject_path}"

    with open(pyproject_path, "rb") as f:
        data = tomllib.load(f)

    project_deps = data.get("project", {}).get("dependencies", [])
    dev_deps = data.get("dependency-groups", {}).get("dev", [])

    assert project_deps == EXPECTED_PROJECT_DEPENDENCIES, (
        f"project.dependencies mutated: expected {EXPECTED_PROJECT_DEPENDENCIES}, got {project_deps}"
    )
    assert dev_deps == EXPECTED_DEV_DEPENDENCIES, (
        f"dependency-groups.dev mutated: expected {EXPECTED_DEV_DEPENDENCIES}, got {dev_deps}"
    )


@pytest.mark.parametrize(
    "svg_path,expected_tag",
    [
        (PIPELINE_SVG, "TELEMETRY &amp; PRESENCE PIPELINE"),
        (THREADING_SVG, "THREADING &amp; PLATFORM ABSTRACTION"),
        (STATE_MACHINE_SVG, "STATE MACHINE &amp; INVARIANT GUARANTEES"),
    ],
)
def test_architecture_svg_validity_and_compactness(svg_path: Path, expected_tag: str) -> None:
    """Verifies that architecture SVGs exist, are well-formed XML, compact (<15KB) and valid."""
    assert svg_path.exists(), f"SVG diagram missing: {svg_path}"

    size_bytes = os.path.getsize(svg_path)
    assert 2000 < size_bytes < 15000, f"SVG diagram {svg_path.name} unexpected size: {size_bytes}B"

    content = svg_path.read_text(encoding="utf-8")
    assert expected_tag in content
    assert "@keyframes e33flow" in content
    assert "ui-sans-serif" in content

    tree = ET.parse(svg_path)
    root = tree.getroot()
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    assert root.attrib.get("viewBox") == "0 0 880 470"


def test_architecture_svg_content_matches_generator() -> None:
    """Verifies that docs/ architecture SVG files match constants in tools/generate_diagrams.py."""
    assert PIPELINE_SVG.read_text(encoding="utf-8") == PIPELINE_SVG_CONTENT.strip() + "\n"
    assert THREADING_SVG.read_text(encoding="utf-8") == THREADING_SVG_CONTENT.strip() + "\n"
    assert STATE_MACHINE_SVG.read_text(encoding="utf-8") == STATE_MACHINE_SVG_CONTENT.strip() + "\n"
