"""Tests for VirusTotal report fetching, polling, hashing, and CLI report contracts."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sys
import urllib.error
from collections.abc import Generator, Sequence
from dataclasses import dataclass, field
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
from tests.harness import DualClockHarness
from tests.harness.fake_services import FakeHttpOpener, FakeHttpResponse, SequencedHttpOpener
from virustotal_scan import (
    RateLimiter,
    check_file_report,
    compute_sha256,
    main,
    poll_analysis,
)

pytestmark = pytest.mark.ci


def _empty_float_list() -> list[float]:
    return []


@dataclass
class _VTSession:
    """Captured HTTP calls and simulated sleeps for a single VirusTotal test run."""

    opener: SequencedHttpOpener | FakeHttpOpener
    clock: DualClockHarness
    sleeps: list[float] = field(default_factory=_empty_float_list)


@contextlib.contextmanager
def _vt_transport(
    outcomes: Sequence[FakeHttpResponse | Exception] | None = None,
    *,
    opener: SequencedHttpOpener | FakeHttpOpener | None = None,
    repeat_last: bool = False,
    initial_epoch: float = 100.0,
) -> Generator[_VTSession]:
    """Single OS-boundary patch wiring in-memory HTTP responses and a fake clock."""
    active_opener: SequencedHttpOpener | FakeHttpOpener = (
        opener
        if opener is not None
        else SequencedHttpOpener(outcomes or (), repeat_last=repeat_last)
    )
    clock = DualClockHarness(initial_epoch=initial_epoch)
    session = _VTSession(opener=active_opener, clock=clock)

    def _fake_sleep(secs: float) -> None:
        session.sleeps.append(secs)
        clock.advance(secs)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("urllib.request.urlopen", active_opener)
        mp.setattr("time.time", clock.epoch_clock)
        mp.setattr("time.sleep", _fake_sleep)
        yield session


def _make_vt_http_error(url: str, code: int, msg: str, body: bytes = b"") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, msg, Message(), io.BytesIO(body))


def _file_report_response(
    *,
    harmless: int = 0,
    undetected: int = 0,
    malicious: int = 0,
    suspicious: int = 0,
) -> FakeHttpResponse:
    return FakeHttpResponse(
        {
            "data": {
                "attributes": {
                    "last_analysis_stats": {
                        "harmless": harmless,
                        "malicious": malicious,
                        "suspicious": suspicious,
                        "undetected": undetected,
                        "timeout": 0,
                    }
                }
            }
        }
    )


def _analysis_response(
    status: str,
    *,
    harmless: int = 0,
    undetected: int = 0,
    malicious: int = 0,
    suspicious: int = 0,
) -> FakeHttpResponse:
    attributes: dict[str, Any] = {"status": status}
    if status == "completed":
        attributes["stats"] = {
            "harmless": harmless,
            "undetected": undetected,
            "malicious": malicious,
            "suspicious": suspicious,
        }
    return FakeHttpResponse({"data": {"attributes": attributes}})


def _upload_response(analysis_id: str) -> FakeHttpResponse:
    return FakeHttpResponse({"data": {"id": analysis_id}}, status=200)


@contextlib.contextmanager
def _cli_env(
    tmp_path: Path,
    argv: list[str],
    *,
    api_key: str | None = None,
) -> Generator[tuple[Path, Path]]:
    output_file = tmp_path / "github_output.txt"
    summary_file = tmp_path / "github_summary.md"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("GITHUB_OUTPUT", str(output_file))
        mp.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
        if api_key is None:
            mp.delenv("VT_API_KEY", raising=False)
        else:
            mp.setenv("VT_API_KEY", api_key)
        mp.setattr(sys, "argv", argv)
        yield output_file, summary_file


@pytest.fixture
def test_artifact(tmp_path: Path) -> tuple[Path, str]:
    test_file = tmp_path / "test_artifact.bin"
    payload = b"test binary content for virustotal scan"
    test_file.write_bytes(payload)
    expected_hash = hashlib.sha256(payload).hexdigest()
    return test_file, expected_hash


def test_compute_sha256(test_artifact: tuple[Path, str]) -> None:
    test_file, expected_hash = test_artifact
    assert compute_sha256(test_file) == expected_hash


def test_check_file_report_cache_hit(test_artifact: tuple[Path, str]) -> None:
    _, expected_hash = test_artifact
    limiter = RateLimiter(requests_per_minute=0)
    with _vt_transport([_file_report_response(malicious=1, undetected=67)]) as vt:
        found, stats, ratio = check_file_report(expected_hash, "fake_key", limiter)
        assert found is True
        assert stats is not None
        assert ratio == "67/68 Clean"
        assert len(vt.opener.calls) == 1


def test_check_file_report_cache_miss(test_artifact: tuple[Path, str]) -> None:
    _, expected_hash = test_artifact
    limiter = RateLimiter(requests_per_minute=0)
    not_found = _make_vt_http_error(
        url="https://www.virustotal.com",
        code=404,
        msg="Not Found",
        body=b'{"error": {"code": "NotFoundError"}}',
    )
    with _vt_transport(opener=FakeHttpOpener(error=not_found)) as vt:
        found, stats, ratio = check_file_report(expected_hash, "fake_key", limiter)
        assert found is False
        assert stats is None
        assert ratio is None
        assert len(vt.opener.calls) == 1


@pytest.mark.parametrize(
    ("report_resp", "expected_positives", "expected_total", "expected_ratio"),
    [
        (_file_report_response(malicious=1, undetected=71), 1, 72, "71/72 Clean"),
        (_file_report_response(harmless=72), 0, 72, "72/72 Clean"),
    ],
)
def test_main_report_generation_cached_ratios(
    tmp_path: Path,
    test_artifact: tuple[Path, str],
    report_resp: FakeHttpResponse,
    expected_positives: int,
    expected_total: int,
    expected_ratio: str,
) -> None:
    test_file, expected_hash = test_artifact
    report_file = tmp_path / "report.json"
    argv = [
        "virustotal_scan.py",
        str(test_file),
        "--api-key",
        "dummy_key",
        "--output-report",
        str(report_file),
    ]
    with _vt_transport([report_resp]), _cli_env(tmp_path, argv) as (output_file, summary_file):
        ret = main()

    assert ret == 0
    assert report_file.exists()
    data = json.loads(report_file.read_text(encoding="utf-8"))
    file_info = data["files"][test_file.name]
    assert file_info["sha256"] == expected_hash
    assert file_info["positives"] == expected_positives
    assert file_info["total"] == expected_total
    assert file_info["status"] == "CACHED"
    assert expected_ratio in output_file.read_text(encoding="utf-8")
    assert expected_ratio in summary_file.read_text(encoding="utf-8")


def test_main_cache_miss_uploads_and_polls_to_completion(
    tmp_path: Path,
    test_artifact: tuple[Path, str],
) -> None:
    test_file, expected_hash = test_artifact
    report_file = tmp_path / "report_uploaded.json"
    not_found = _make_vt_http_error("https://www.virustotal.com", 404, "Not Found")
    argv = [
        "virustotal_scan.py",
        str(test_file),
        "--api-key",
        "dummy_key",
        "--timeout",
        "30",
        "--request-rate",
        "0",
        "--output-report",
        str(report_file),
    ]
    outcomes: list[FakeHttpResponse | Exception] = [
        not_found,
        _upload_response("analysis_42"),
        _analysis_response("completed", harmless=69, malicious=1),
    ]
    with _vt_transport(outcomes) as vt, _cli_env(tmp_path, argv) as (output_file, summary_file):
        ret = main()

    assert ret == 0
    assert len(vt.opener.calls) == 3
    data = json.loads(report_file.read_text(encoding="utf-8"))
    file_info = data["files"][test_file.name]
    assert file_info["sha256"] == expected_hash
    assert file_info["status"] == "COMPLETED"
    assert file_info["positives"] == 1
    assert file_info["total"] == 70
    assert "69/70 Clean" in output_file.read_text(encoding="utf-8")
    assert "69/70 Clean" in summary_file.read_text(encoding="utf-8")


def test_main_report_generation_no_api_key(
    tmp_path: Path,
    test_artifact: tuple[Path, str],
) -> None:
    test_file, expected_hash = test_artifact
    report_file = tmp_path / "report_no_key.json"
    argv = [
        "virustotal_scan.py",
        str(test_file),
        "--output-report",
        str(report_file),
    ]
    with _cli_env(tmp_path, argv, api_key=None) as (output_file, summary_file):
        ret = main()

    assert ret == 0
    assert report_file.exists()
    data = json.loads(report_file.read_text(encoding="utf-8"))
    file_info = data["files"][test_file.name]
    assert file_info["sha256"] == expected_hash
    assert file_info["positives"] == 0
    assert file_info["total"] == 0
    assert "NO API KEY" in file_info["status"]
    assert expected_hash in output_file.read_text(encoding="utf-8")
    assert test_file.name in summary_file.read_text(encoding="utf-8")


def test_rate_limiter_min_interval_property() -> None:
    limiter = RateLimiter(requests_per_minute=4.0)
    assert limiter.min_interval == 15.0

    limiter_disabled = RateLimiter(requests_per_minute=0.0)
    assert limiter_disabled.min_interval == 0.0

    limiter.min_interval = 20.0
    assert limiter.interval == 20.0
    assert limiter.min_interval == 20.0


def test_poll_analysis_completed_immediately() -> None:
    limiter = RateLimiter(requests_per_minute=4.0)
    with _vt_transport([_analysis_response("completed", harmless=65, undetected=5)]) as vt:
        found, stats, ratio = poll_analysis("id_123", "fake_key", timeout=30, rate_limiter=limiter)
        assert found is True
        assert stats is not None
        assert ratio == "70/70 Clean"
        assert len(vt.opener.calls) == 1
        assert vt.sleeps == []


def test_poll_analysis_respects_minimum_wait_on_queued() -> None:
    limiter = RateLimiter(requests_per_minute=0.0)
    with _vt_transport(
        [_analysis_response("queued"), _analysis_response("completed", harmless=50)]
    ) as vt:
        found, stats, ratio = poll_analysis("id_123", "fake_key", timeout=30, rate_limiter=limiter)
        assert found is True
        assert stats is not None
        assert ratio == "50/50 Clean"
        assert len(vt.opener.calls) == 2
        assert vt.sleeps == [5.0]


def test_poll_analysis_respects_rate_limiter_min_interval() -> None:
    limiter = RateLimiter(requests_per_minute=2.0)  # min_interval = 30.0s > 5.0s
    with _vt_transport(
        [_analysis_response("in-progress"), _analysis_response("completed", harmless=10)]
    ) as vt:
        found, stats, ratio = poll_analysis("id_123", "fake_key", timeout=60, rate_limiter=limiter)
        assert found is True
        assert stats is not None
        assert ratio == "10/10 Clean"
        assert len(vt.opener.calls) == 2
        assert vt.sleeps == [30.0]


def test_poll_analysis_terminates_on_timeout() -> None:
    limiter = RateLimiter(requests_per_minute=0.0)
    with _vt_transport([_analysis_response("queued")], repeat_last=True) as vt:
        found, stats, ratio = poll_analysis("id_123", "fake_key", timeout=12, rate_limiter=limiter)
        assert found is False
        assert stats is None
        assert ratio is None
        assert len(vt.opener.calls) >= 2
        assert len(vt.sleeps) >= 2
        assert all(s >= 5.0 for s in vt.sleeps)


def test_poll_analysis_zero_or_negative_timeout() -> None:
    limiter = RateLimiter(requests_per_minute=4.0)
    with _vt_transport([]) as vt:
        found_zero, stats_zero, ratio_zero = poll_analysis(
            "id_123", "fake_key", timeout=0, rate_limiter=limiter
        )
        assert found_zero is False
        assert stats_zero is None
        assert ratio_zero is None

        found_neg, stats_neg, ratio_neg = poll_analysis(
            "id_123", "fake_key", timeout=-10, rate_limiter=limiter
        )
        assert found_neg is False
        assert stats_neg is None
        assert ratio_neg is None
        assert vt.opener.calls == []
