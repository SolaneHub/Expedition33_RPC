"""CI tests for .github/scripts/release_artifacts.py."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.ci

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = PROJECT_ROOT / ".github" / "scripts" / "release_artifacts.py"


def _load_release_artifacts() -> ModuleType:
    spec = importlib.util.spec_from_file_location("release_artifacts", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["release_artifacts"] = module
    spec.loader.exec_module(module)
    return module


def test_generate_checksums(tmp_path: Path) -> None:
    """generate_checksums hashes existing files and writes SHA256SUMS.txt format."""
    mod = _load_release_artifacts()
    file_a = tmp_path / "Expedition33_RPC.exe"
    file_b = tmp_path / "bridge.zip"
    missing = tmp_path / "missing.bin"
    file_a.write_bytes(b"binary-a")
    file_b.write_bytes(b"zip-b")
    out_file = tmp_path / "dist" / "SHA256SUMS.txt"

    lines = mod.generate_checksums([file_a, missing, file_b], out_file)

    expected_a = f"{hashlib.sha256(b'binary-a').hexdigest()}  Expedition33_RPC.exe"
    expected_b = f"{hashlib.sha256(b'zip-b').hexdigest()}  bridge.zip"
    assert lines == [expected_a, expected_b]
    assert out_file.read_text(encoding="utf-8") == f"{expected_a}\n{expected_b}\n"


def test_resolve_release_tag_precedence(tmp_path: Path) -> None:
    """resolve_release_tag follows input -> tag ref -> pyproject.toml -> _version.py."""
    mod = _load_release_artifacts()
    pyproject = tmp_path / "pyproject.toml"
    version_py = tmp_path / "_version.py"
    pyproject.write_text('[project]\nversion = "2.8.1"\n', encoding="utf-8")
    version_py.write_text('__version__ = "2.8.0"\n', encoding="utf-8")

    assert (
        mod.resolve_release_tag(
            input_tag="v9.9.9",
            ref_name="v1.0.0",
            ref_type="tag",
            pyproject_path=pyproject,
            version_path=version_py,
        )
        == "v9.9.9"
    )
    assert (
        mod.resolve_release_tag(
            ref_name="v1.0.0",
            ref_type="tag",
            pyproject_path=pyproject,
            version_path=version_py,
        )
        == "v1.0.0"
    )
    assert (
        mod.resolve_release_tag(
            ref_name="main",
            ref_type="branch",
            pyproject_path=pyproject,
            version_path=version_py,
        )
        == "v2.8.1"
    )

    pyproject.unlink()
    assert mod.resolve_release_tag(pyproject_path=pyproject, version_path=version_py) == "v2.8.0"

    version_py.unlink()
    with pytest.raises(ValueError, match="Unable to resolve release version"):
        mod.resolve_release_tag(pyproject_path=pyproject, version_path=version_py)


def test_extract_changelog_section_variants() -> None:
    """extract_changelog_section matches v-prefixed, bare, or first section fallback."""
    mod = _load_release_artifacts()
    changelog = (
        "# Changelog\n\n"
        "## [2.8.1] - 2026-01-01\n"
        "- Fixed bug A\n\n"
        "## [v2.8.0] - 2025-12-01\n"
        "- Added feature B\n"
    )

    assert mod.extract_changelog_section(changelog, "v2.8.1") == "- Fixed bug A"
    assert mod.extract_changelog_section(changelog, "v2.8.0") == "- Added feature B"
    assert mod.extract_changelog_section(changelog, "v9.9.9") == "- Fixed bug A"


def test_build_release_notes_with_checksums_and_virustotal(tmp_path: Path) -> None:
    """build_release_notes appends SHA-256 checksums and VirusTotal report links."""
    mod = _load_release_artifacts()
    changelog = "## [2.8.1] - 2026-01-01\n- Release notes body\n"
    checksums = tmp_path / "SHA256SUMS.txt"
    checksums.write_text("abc123  Expedition33_RPC.exe\n", encoding="utf-8")
    vt = "dist/Expedition33_RPC.exe=https://vt.example/1|0/70, bridge.zip=https://vt.example/2"

    notes = mod.build_release_notes(
        changelog_content=changelog,
        tag="v2.8.1",
        checksums_path=checksums,
        vt_analysis=vt,
    )

    assert "- Release notes body" in notes
    assert "## Verification & Security" in notes
    assert "### SHA-256 Checksums\n```text\nabc123  Expedition33_RPC.exe\n```" in notes
    assert "### VirusTotal Analysis Reports" in notes
    assert "- **Expedition33_RPC.exe**: [VirusTotal Report (0/70)](https://vt.example/1)" in notes
    assert "- **bridge.zip**: [VirusTotal Report](https://vt.example/2)" in notes


def test_release_notes_fails_on_version_mismatch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """release-notes exits non-zero when tag version does not match _version.py."""
    mod = _load_release_artifacts()
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("## [2.9.1] - 2026-01-01\n- Notes\n", encoding="utf-8")
    version_py = tmp_path / "_version.py"
    version_py.write_text('__version__ = "2.9.0"\n', encoding="utf-8")
    output = tmp_path / "RELEASE_NOTES.md"

    rc = mod.main(
        [
            "release-notes",
            "--input-tag",
            "v2.9.1",
            "--changelog",
            str(changelog),
            "--version-file",
            str(version_py),
            "--output",
            str(output),
        ]
    )

    assert rc != 0
    assert not output.exists()
    assert "does not match" in capsys.readouterr().err
