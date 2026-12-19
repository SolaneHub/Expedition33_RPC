"""Tests for VirusTotal report fetching, polling, hashing, and CLI report contracts."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import urllib.error
from collections.abc import Sequence
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
from tests.harness import DualClockHarness, FakeHttpOpener, FakeHttpResponse
from virustotal_scan import (
    RateLimiter,
    check_file_report,
    compute_sha256,
    main,
    poll_analysis,
)

pytestmark = pytest.mark.ci


class _VTResponse(FakeHttpResponse):
    """FakeHttpResponse carrying the .headers mapping expected by vt_api_request."""

    def __init__(
        self,
        body: bytes | str | dict[str, Any] | list[Any],
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(body=body, status=status)
        self.headers: dict[str, str] = headers if headers is not None else {}


class _SequencedHttpOpener:
    """In-memory urllib.request.urlopen replacement serving queued responses/errors."""

    def __init__(
        self,
        outcomes: Sequence[_VTResponse | Exception],
        *,
        repeat_last: bool = False,
    ) -> None:
        self._outcomes = list(outcomes)
        self._repeat_last = repeat_last
        self._index = 0
        self.calls: list[tuple[Any, float | None]] = []

    def __call__(self, req: Any, timeout: float | None = None) -> _VTResponse:
        self.calls.append((req, timeout))
        if not self._outcomes:
            raise urllib.error.URLError("No HTTP outcomes configured")
        if self._index < len(self._outcomes):
            outcome = self._outcomes[self._index]
            self._index += 1
        elif self._repeat_last:
            outcome = self._outcomes[-1]
        else:
            raise AssertionError(
                f"Unexpected extra HTTP request #{self._index + 1} (configured {len(self._outcomes)})"
            )
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _make_vt_http_error(url: str, code: int, msg: str, body: bytes = b"") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, msg, Message(), io.BytesIO(body))


def _file_report_response(
    *,
    harmless: int = 0,
    undetected: int = 0,
    malicious: int = 0,
    suspicious: int = 0,
) -> _VTResponse:
    return _VTResponse(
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
) -> _VTResponse:
    attributes: dict[str, Any] = {"status": status}
    if status == "completed":
        attributes["stats"] = {
            "harmless": harmless,
            "undetected": undetected,
            "malicious": malicious,
            "suspicious": suspicious,
        }
    return _VTResponse({"data": {"attributes": attributes}})


def _configure_github_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path]:
    output_file = tmp_path / "github_output.txt"
    summary_file = tmp_path / "github_summary.md"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output_file))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
    return output_file, summary_file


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


def test_check_file_report_cache_hit(
    monkeypatch: pytest.MonkeyPatch, test_artifact: tuple[Path, str]
) -> None:
    _, expected_hash = test_artifact
    limiter = RateLimiter(requests_per_minute=0)
    opener = _SequencedHttpOpener([_file_report_response(malicious=1, undetected=67)])
    monkeypatch.setattr("urllib.request.urlopen", opener)

    found, stats, ratio = check_file_report(expected_hash, "fake_key", limiter)
    assert found is True
    assert stats is not None
    assert ratio == "67/68 Clean"
    assert len(opener.calls) == 1


def test_check_file_report_cache_miss(
    monkeypatch: pytest.MonkeyPatch, test_artifact: tuple[Path, str]
) -> None:
    _, expected_hash = test_artifact
    limiter = RateLimiter(requests_per_minute=0)
    not_found = _make_vt_http_error(
        url="https://www.virustotal.com",
        code=404,
        msg="Not Found",
        body=b'{"error": {"code": "NotFoundError"}}',
    )
    opener = FakeHttpOpener(error=not_found)
    monkeypatch.setattr("urllib.request.urlopen", opener)

    found, stats, ratio = check_file_report(expected_hash, "fake_key", limiter)
    assert found is False
    assert stats is None
    assert ratio is None
    assert len(opener.calls) == 1


@pytest.mark.parametrize(
    ("report_resp", "expected_positives", "expected_total", "expected_ratio"),
    [
        (_file_report_response(malicious=1, undetected=71), 1, 72, "71/72 Clean"),
        (_file_report_response(harmless=72), 0, 72, "72/72 Clean"),
    ],
)
def test_main_report_generation_cached_ratios(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    test_artifact: tuple[Path, str],
    report_resp: _VTResponse,
    expected_positives: int,
    expected_total: int,
    expected_ratio: str,
) -> None:
    test_file, expected_hash = test_artifact
    report_file = tmp_path / "report.json"
    output_file, summary_file = _configure_github_env(monkeypatch, tmp_path)
    opener = _SequencedHttpOpener([report_resp])
    monkeypatch.setattr("urllib.request.urlopen", opener)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "virustotal_scan.py",
            str(test_file),
            "--api-key",
            "dummy_key",
            "--output-report",
            str(report_file),
        ],
    )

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


def test_main_report_generation_malformed_ratio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, test_artifact: tuple[Path, str]
) -> None:
    test_file, _ = test_artifact
    report_file = tmp_path / "report_malformed.json"
    _configure_github_env(monkeypatch, tmp_path)

    def _malformed_report(
        _sha: str, _key: str, _limiter: RateLimiter
    ) -> tuple[bool, dict[str, Any] | None, str | None]:
        return True, {}, "invalid/ratio"

    monkeypatch.setattr("virustotal_scan.check_file_report", _malformed_report)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "virustotal_scan.py",
            str(test_file),
            "--api-key",
            "dummy_key",
            "--output-report",
            str(report_file),
        ],
    )

    ret = main()
    assert ret == 0
    assert report_file.exists()
    data = json.loads(report_file.read_text(encoding="utf-8"))
    file_info = data["files"][test_file.name]
    assert file_info["positives"] == 0
    assert file_info["total"] == 0


def test_main_report_generation_no_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, test_artifact: tuple[Path, str]
) -> None:
    monkeypatch.delenv("VT_API_KEY", raising=False)
    test_file, expected_hash = test_artifact
    report_file = tmp_path / "report_no_key.json"
    output_file, summary_file = _configure_github_env(monkeypatch, tmp_path)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "virustotal_scan.py",
            str(test_file),
            "--output-report",
            str(report_file),
        ],
    )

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


def test_poll_analysis_completed_immediately(monkeypatch: pytest.MonkeyPatch) -> None:
    limiter = RateLimiter(requests_per_minute=4.0)
    opener = _SequencedHttpOpener([_analysis_response("completed", harmless=65, undetected=5)])
    sleeps: list[float] = []
    monkeypatch.setattr("urllib.request.urlopen", opener)
    monkeypatch.setattr("time.sleep", sleeps.append)

    found, stats, ratio = poll_analysis("id_123", "fake_key", timeout=30, rate_limiter=limiter)
    assert found is True
    assert stats is not None
    assert ratio == "70/70 Clean"
    assert len(opener.calls) == 1
    assert sleeps == []


def test_poll_analysis_respects_minimum_wait_on_queued(monkeypatch: pytest.MonkeyPatch) -> None:
    limiter = RateLimiter(requests_per_minute=0.0)
    opener = _SequencedHttpOpener(
        [
            _analysis_response("queued"),
            _analysis_response("completed", harmless=50),
        ]
    )
    sleeps: list[float] = []
    monkeypatch.setattr("urllib.request.urlopen", opener)
    monkeypatch.setattr("time.sleep", sleeps.append)

    found, stats, ratio = poll_analysis("id_123", "fake_key", timeout=30, rate_limiter=limiter)
    assert found is True
    assert stats is not None
    assert ratio == "50/50 Clean"
    assert len(opener.calls) == 2
    assert sleeps == [5.0]


def test_poll_analysis_respects_rate_limiter_min_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    limiter = RateLimiter(requests_per_minute=2.0)  # min_interval = 30.0s > 5.0s
    clock = DualClockHarness(initial_epoch=100.0)
    sleeps: list[float] = []

    def _fake_sleep(secs: float) -> None:
        sleeps.append(secs)
        clock.advance(secs)

    opener = _SequencedHttpOpener(
        [
            _analysis_response("in-progress"),
            _analysis_response("completed", harmless=10),
        ]
    )
    monkeypatch.setattr("urllib.request.urlopen", opener)
    monkeypatch.setattr("time.time", clock.epoch_clock)
    monkeypatch.setattr("time.sleep", _fake_sleep)

    found, stats, ratio = poll_analysis("id_123", "fake_key", timeout=60, rate_limiter=limiter)
    assert found is True
    assert stats is not None
    assert ratio == "10/10 Clean"
    assert len(opener.calls) == 2
    assert sleeps == [30.0]


def test_poll_analysis_terminates_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    limiter = RateLimiter(requests_per_minute=0.0)
    clock = DualClockHarness(initial_epoch=100.0)
    sleeps: list[float] = []

    def _fake_sleep(secs: float) -> None:
        sleeps.append(secs)
        clock.advance(secs)

    opener = _SequencedHttpOpener([_analysis_response("queued")], repeat_last=True)
    monkeypatch.setattr("urllib.request.urlopen", opener)
    monkeypatch.setattr("time.time", clock.epoch_clock)
    monkeypatch.setattr("time.sleep", _fake_sleep)

    found, stats, ratio = poll_analysis("id_123", "fake_key", timeout=12, rate_limiter=limiter)
    assert found is False
    assert stats is None
    assert ratio is None
    assert len(opener.calls) >= 2
    assert len(sleeps) >= 2
    assert all(s >= 5.0 for s in sleeps)


def test_poll_analysis_zero_or_negative_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    limiter = RateLimiter(requests_per_minute=4.0)
    opener = _SequencedHttpOpener([])
    monkeypatch.setattr("urllib.request.urlopen", opener)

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
    assert opener.calls == []
