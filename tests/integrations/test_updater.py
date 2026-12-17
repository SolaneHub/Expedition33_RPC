"""Tests for lightweight AppUpdater and GitHub Releases integration."""

from __future__ import annotations

import http.server
import json
import logging
import threading
import time
import urllib.error
from collections.abc import Callable, Generator
from typing import Any, override
from unittest.mock import patch

import pytest
from tests.harness.fake_services import (
    FakeBrowserLauncher,
    FakeHttpOpener,
    FakeHttpResponse,
)

from expedition33_rpc.integrations.updater import (
    DEFAULT_RELEASE_URL,
    AppUpdater,
    UpdateInfo,
    UpdateState,
    parse_version,
    validate_release_url,
)

_VALID_V2_URL = "https://github.com/SolaneHub/Expedition33_RPC/releases/tag/v2.0.0"


def _active_worker_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.is_alive() and t.name == "AppUpdaterWorkerThread"]


def _assert_no_updater_worker_threads(timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _active_worker_threads():
            return
        time.sleep(0.01)
    alive = _active_worker_threads()
    assert alive == [], f"Orphaned AppUpdaterWorkerThread(s): {[t.name for t in alive]}"


def _run_threads(targets: list[Callable[[], object]], timeout: float = 3.0) -> None:
    threads = [threading.Thread(target=fn) for fn in targets]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=timeout)


def _run_barrier(targets: list[Callable[[], object]], timeout: float = 3.0) -> None:
    barrier = threading.Barrier(len(targets))

    def _wrap(fn: Callable[[], object]) -> Callable[[], None]:
        def _run() -> None:
            barrier.wait()
            fn()

        return _run

    _run_threads([_wrap(fn) for fn in targets], timeout=timeout)


class _SignalingOpener(FakeHttpOpener):
    """FakeHttpOpener that signals an Event when HTTP execution begins."""

    def __init__(
        self,
        response: FakeHttpResponse | None = None,
        error: Exception | None = None,
        block_event: threading.Event | None = None,
        on_call: Callable[[int], FakeHttpResponse] | None = None,
    ) -> None:
        super().__init__(response=response, error=error, block_event=block_event)
        self.entered = threading.Event()
        self._on_call = on_call

    @override
    def __call__(self, req: Any, timeout: float | None = None) -> FakeHttpResponse:
        self.entered.set()
        if self._on_call is not None:
            self.calls.append((req, timeout))
            return self._on_call(len(self.calls))
        return super().__call__(req, timeout=timeout)


class MockReleaseHTTPHandler(http.server.BaseHTTPRequestHandler):
    """In-process HTTP request handler with configurable status code and body."""

    response_code: int = 200
    response_body: bytes = b"{}"

    def do_GET(self) -> None:
        self.send_response(self.response_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.response_body)))
        self.end_headers()
        self.wfile.write(self.response_body)

    @override
    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.fixture
def mock_release_server() -> Generator[tuple[str, type[MockReleaseHTTPHandler]]]:
    class ConfigurableHandler(MockReleaseHTTPHandler):
        pass

    server = http.server.HTTPServer(("127.0.0.1", 0), ConfigurableHandler)
    host, port = str(server.server_address[0]), int(server.server_address[1])
    worker = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    worker.start()
    try:
        yield f"http://{host}:{port}/releases/latest", ConfigurableHandler
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.unit
@pytest.mark.parametrize(
    ("cur", "remote", "expected_newer"),
    [
        ("1.0.0", "1.0.1", True),
        ("v1.5.0", "1.5.0", False),
        ("1.2.3", "1.2.0", False),
        ("1.0.0", "2.0.0", True),
        ("invalid", "1.0.0", True),
        ("v2.1.0-beta", "v2.1.0", False),
    ],
)
def test_version_parsing_and_comparison(cur: str, remote: str, expected_newer: bool) -> None:
    assert (parse_version(cur) < parse_version(remote)) is expected_newer


@pytest.mark.unit
def test_updater_initial_and_checking_status_text() -> None:
    updater = AppUpdater(current_version="1.0.0")
    assert updater.state == UpdateState.IDLE
    assert updater.available_update is None
    assert updater.error_message is None
    assert updater.get_status_text() == "Check for Updates"

    updater.state = UpdateState.CHECKING
    assert updater.get_status_text() == "Checking for Updates..."


@pytest.mark.integration
def test_check_for_updates_available_real_http(
    mock_release_server: tuple[str, type[MockReleaseHTTPHandler]],
) -> None:
    url, handler = mock_release_server
    handler.response_code = 200
    handler.response_body = json.dumps(
        {
            "tag_name": "v1.5.0",
            "html_url": "https://github.com/SolaneHub/Expedition33_RPC/releases/tag/v1.5.0",
        }
    ).encode("utf-8")

    state_calls: list[UpdateState] = []
    updater = AppUpdater(
        current_version="1.0.0",
        on_state_change=lambda: state_calls.append(updater.state),
        api_url=url,
    )
    info = updater.check_for_updates()

    assert info is not None
    assert info.tag_name == "v1.5.0"
    assert info.version_tuple == (1, 5, 0)
    assert info.html_url == "https://github.com/SolaneHub/Expedition33_RPC/releases/tag/v1.5.0"
    assert updater.state == UpdateState.AVAILABLE
    assert updater.available_update == info
    assert "Update to v1.5.0" in updater.get_status_text()
    assert state_calls == [UpdateState.CHECKING, UpdateState.AVAILABLE]


@pytest.mark.unit
def test_check_for_updates_up_to_date() -> None:
    opener = FakeHttpOpener(
        response=FakeHttpResponse(
            {
                "tag_name": "v1.0.0",
                "html_url": "https://github.com/SolaneHub/Expedition33_RPC/releases/tag/v1.0.0",
            }
        )
    )
    updater = AppUpdater(current_version="1.0.0", http_opener=opener)
    assert updater.check_for_updates() is None
    assert updater.state == UpdateState.UP_TO_DATE
    assert updater.available_update is None
    assert updater.get_status_text() == "Version 1.0.0  [Up to Date]"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("opener", "expected_err_substr"),
    [
        (
            FakeHttpOpener(
                error=FakeHttpOpener.make_http_error(DEFAULT_RELEASE_URL, 403, "Forbidden")
            ),
            "403",
        ),
        (
            FakeHttpOpener(
                error=FakeHttpOpener.make_http_error(DEFAULT_RELEASE_URL, 404, "Not Found")
            ),
            "404",
        ),
        (
            FakeHttpOpener(
                error=FakeHttpOpener.make_http_error(DEFAULT_RELEASE_URL, 500, "Server Error")
            ),
            "500",
        ),
        (FakeHttpOpener(error=TimeoutError("timed out")), None),
        (FakeHttpOpener(error=urllib.error.URLError("offline")), None),
        (FakeHttpOpener(response=FakeHttpResponse(b"{not-json")), None),
        (FakeHttpOpener(response=FakeHttpResponse({"tag_name": ""})), None),
    ],
)
def test_check_for_updates_error_states(
    opener: FakeHttpOpener, expected_err_substr: str | None
) -> None:
    updater = AppUpdater(current_version="1.0.0", timeout=0.05, http_opener=opener)
    assert updater.check_for_updates() is None
    assert updater.state == UpdateState.ERROR
    assert updater.get_status_text() == "Update Check Failed  [Click to Retry]"
    if expected_err_substr is not None:
        assert expected_err_substr in (updater.error_message or "")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("available_update", "expected_urls"),
    [
        (
            UpdateInfo(tag_name="v2.0.0", version_tuple=(2, 0, 0), html_url=_VALID_V2_URL),
            [_VALID_V2_URL],
        ),
        (None, [DEFAULT_RELEASE_URL]),
    ],
)
def test_open_release_page(available_update: UpdateInfo | None, expected_urls: list[str]) -> None:
    browser = FakeBrowserLauncher(return_value=True)
    updater = AppUpdater(current_version="1.0.0", browser_opener=browser)
    updater.available_update = available_update
    assert updater.open_release_page() is True
    assert browser.opened_urls == expected_urls


@pytest.mark.unit
def test_open_release_page_handles_browser_exception() -> None:
    def failing_browser(_url: str) -> bool:
        raise RuntimeError("browser launch failed")

    updater = AppUpdater(current_version="1.0.0", browser_opener=failing_browser)
    assert updater.open_release_page() is False


@pytest.mark.unit
def test_check_in_background_and_noop_cancel_after_completion() -> None:
    opener = FakeHttpOpener(
        response=FakeHttpResponse({"tag_name": "v2.0.0", "html_url": _VALID_V2_URL})
    )
    completed_event = threading.Event()
    received_info: list[UpdateInfo | None] = []

    def on_complete(info: UpdateInfo | None) -> None:
        received_info.append(info)
        completed_event.set()

    updater = AppUpdater(current_version="1.0.0", http_opener=opener)
    updater.check_in_background(delay_seconds=0.0, on_complete=on_complete)

    assert completed_event.wait(timeout=2.0)
    updater.join(timeout=2.0)
    assert len(received_info) == 1
    assert received_info[0] is not None
    assert received_info[0].tag_name == "v2.0.0"
    assert updater.state == UpdateState.AVAILABLE

    updater.cancel()
    assert updater.state == UpdateState.AVAILABLE


@pytest.mark.unit
def test_updater_cancel_unblocks_long_delay_immediately() -> None:
    updater = AppUpdater(current_version="1.0.0", api_url="http://127.0.0.1:9999/releases/latest")
    start = time.perf_counter()
    updater.check_in_background(delay_seconds=100.0)
    assert updater.state == UpdateState.CHECKING

    updater.cancel()
    updater.join(timeout=2.0)
    assert time.perf_counter() - start < 0.5
    assert updater.state == UpdateState.IDLE


@pytest.mark.unit
def test_updater_concurrent_check_in_background_guards_thread_spawning() -> None:
    """Concurrent check_in_background calls while CHECKING do not spawn parallel threads."""
    block_ev = threading.Event()
    opener = _SignalingOpener(
        response=FakeHttpResponse({"tag_name": "v1.0.0", "html_url": DEFAULT_RELEASE_URL}),
        block_event=block_ev,
    )
    notifications: list[UpdateState] = []
    lock = threading.Lock()

    def on_state() -> None:
        with lock:
            notifications.append(updater.state)

    updater = AppUpdater(current_version="1.0.0", on_state_change=on_state, http_opener=opener)
    _run_barrier([lambda: updater.check_in_background(delay_seconds=0.0)] * 5)

    assert opener.entered.wait(timeout=2.0)
    assert len(_active_worker_threads()) == 1
    with lock:
        assert notifications == [UpdateState.CHECKING]

    updater.check_in_background(delay_seconds=0.0)
    assert len(_active_worker_threads()) == 1

    block_ev.set()
    updater.join(timeout=2.0)
    assert len(opener.calls) == 1
    assert updater.state == UpdateState.UP_TO_DATE
    _assert_no_updater_worker_threads()


# ---------------------------------------------------------------------------
# Concurrency & Cancellation Stress Tests
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_stress_updater_concurrent_hammering() -> None:
    """50 threads hammering check_in_background() across 5 cycles spawn only 1 worker per cycle."""
    for _cycle in range(5):
        opener = FakeHttpOpener(
            response=FakeHttpResponse({"tag_name": "v1.0.0", "html_url": DEFAULT_RELEASE_URL})
        )
        notifications: list[UpdateState] = []
        lock = threading.Lock()
        updater_ref: list[AppUpdater] = []

        def on_state(
            _n: list[UpdateState] = notifications,
            _l: threading.Lock = lock,
            _ref: list[AppUpdater] = updater_ref,
        ) -> None:
            with _l:
                _n.append(_ref[0].state)

        updater = AppUpdater(current_version="1.0.0", on_state_change=on_state, http_opener=opener)
        updater_ref.append(updater)
        _run_barrier([lambda u=updater: u.check_in_background(delay_seconds=10.0)] * 50)
        assert len(_active_worker_threads()) == 1
        with lock:
            assert notifications == [UpdateState.CHECKING]

        updater.cancel()
        updater.join(timeout=2.0)
        assert updater.state == UpdateState.IDLE
        assert opener.calls == []
        _assert_no_updater_worker_threads()


@pytest.mark.integration
def test_stress_updater_rapid_cancel_and_multithreaded_cancel_hammer() -> None:
    """Rapid start-cancel cycling (25x) and 10-thread simultaneous cancel() hammer."""
    for _ in range(25):
        u = AppUpdater(current_version="1.0.0", api_url="http://127.0.0.1:9999/releases/latest")
        u.check_in_background(delay_seconds=5.0)
        assert u.state == UpdateState.CHECKING
        u.cancel()
        u.join(timeout=1.0)
        assert u.state == UpdateState.IDLE

    updater = AppUpdater(
        current_version="1.0.0", api_url="http://127.0.0.1:9999/releases/latest", timeout=0.5
    )
    updater.check_in_background(delay_seconds=30.0)
    time.sleep(0.05)

    t0 = time.perf_counter()
    _run_barrier([updater.cancel] * 10)
    updater.join(timeout=1.0)
    assert time.perf_counter() - t0 < 0.5
    assert updater.state == UpdateState.IDLE
    _assert_no_updater_worker_threads()


@pytest.mark.unit
def test_stress_updater_concurrent_check_and_cancel_race() -> None:
    """Simultaneous racing between check_in_background() and cancel() terminates cleanly."""
    for _ in range(10):
        updater = AppUpdater(
            current_version="1.0.0",
            timeout=0.2,
            http_opener=FakeHttpOpener(error=urllib.error.URLError("offline")),
        )
        _run_barrier([lambda u=updater: u.check_in_background(delay_seconds=0.0), updater.cancel])
        updater.join(timeout=3.0)
        assert updater.state in (UpdateState.IDLE, UpdateState.ERROR)


# ---------------------------------------------------------------------------
# URL Validation, Sanitization & Cancel-Safety Tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "valid_url",
    [
        "https://github.com/SolaneHub/Expedition33_RPC",
        "https://github.com/SolaneHub/Expedition33_RPC/",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/latest",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/tag/v2.6.0",
    ],
)
def test_validate_release_url_accepts_official_repo_urls(valid_url: str) -> None:
    assert validate_release_url(valid_url) == valid_url


@pytest.mark.unit
@pytest.mark.parametrize(
    "hostile_url",
    [
        "javascript:alert(1)",
        "file:///C:/Windows/cmd.exe",
        "http://github.com/SolaneHub/Expedition33_RPC/releases/latest",
        "https://evil.com/SolaneHub/Expedition33_RPC/releases/latest",
        "https://github.com.evil.com/SolaneHub/Expedition33_RPC/releases/latest",
        "https://github.com@evil.com/SolaneHub/Expedition33_RPC/releases/latest",
        "https://user:pass@github.com/SolaneHub/Expedition33_RPC/releases/latest",
        "https://github.com:8443/SolaneHub/Expedition33_RPC/releases/latest",
        "https://github.com/SolaneHub/Expedition33_RPC_fork/releases/latest",
        "https://github.com/SolaneHub/Expedition33_RPC/../../other",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/%2e%2e/other",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/..%2fother",
        "https://github.com/SolaneHub/Expedition33_RPC\\releases",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/latest\n",
        " https://github.com/SolaneHub/Expedition33_RPC/releases/latest",
        "",
        None,
    ],
)
def test_validate_release_url_rejects_hostile_urls(
    hostile_url: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        sanitized = validate_release_url(hostile_url)
    assert sanitized == DEFAULT_RELEASE_URL
    assert any(record.levelno == logging.WARNING for record in caplog.records)


@pytest.mark.unit
def test_validate_release_url_rejects_encoded_traversal_and_control_chars(
    caplog: pytest.LogCaptureFixture,
) -> None:
    suffixes = (
        "%00/evil",
        "%0a/evil",
        "%0d/evil",
        "%09/evil",
        "%7f/evil",
        "%2500/evil",
        "%252e%252e/other",
        "..%252fother",
        "%255c..%255c",
        "%25252e%25252e/other",
    )
    for suffix in suffixes:
        caplog.clear()
        url = f"https://github.com/SolaneHub/Expedition33_RPC/releases/{suffix}"
        with caplog.at_level(logging.WARNING):
            assert validate_release_url(url) == DEFAULT_RELEASE_URL
        assert any(record.levelno == logging.WARNING for record in caplog.records)


@pytest.mark.unit
@pytest.mark.parametrize(
    "hostile_url",
    [
        "javascript:alert(1)",
        "https://evil.com/payload",
        "https://github.com/SolaneHub/Expedition33_RPC/../../other",
        "",
    ],
)
def test_update_info_and_open_release_page_sanitize_hostile_urls(
    hostile_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        info = UpdateInfo(tag_name="v9.9.9", version_tuple=(9, 9, 9), html_url=hostile_url)
    assert info.html_url == DEFAULT_RELEASE_URL
    assert any(record.levelno == logging.WARNING for record in caplog.records)

    browser = FakeBrowserLauncher(return_value=True)
    updater = AppUpdater(current_version="1.0.0", browser_opener=browser)
    updater.available_update = info
    assert updater.open_release_page() is True

    bypassed = UpdateInfo(tag_name="v9.9.9", version_tuple=(9, 9, 9), html_url=DEFAULT_RELEASE_URL)
    object.__setattr__(bypassed, "html_url", hostile_url)
    updater.available_update = bypassed
    assert updater.open_release_page() is True
    assert browser.opened_urls == [DEFAULT_RELEASE_URL, DEFAULT_RELEASE_URL]


@pytest.mark.unit
def test_check_for_updates_sanitizes_malicious_html_url_from_api_json(
    caplog: pytest.LogCaptureFixture,
) -> None:
    opener = FakeHttpOpener(
        response=FakeHttpResponse(
            {"tag_name": "v9.9.9", "html_url": "javascript:alert(document.cookie)"}
        )
    )
    browser = FakeBrowserLauncher(return_value=True)
    updater = AppUpdater(current_version="1.0.0", http_opener=opener, browser_opener=browser)

    with caplog.at_level(logging.WARNING):
        info = updater.check_for_updates()
    assert info is not None
    assert info.html_url == DEFAULT_RELEASE_URL
    assert any(record.levelno == logging.WARNING for record in caplog.records)
    assert updater.open_release_page() is True
    assert browser.opened_urls == [DEFAULT_RELEASE_URL]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("response", "error", "forbidden_state"),
    [
        (
            FakeHttpResponse({"tag_name": "v9.9.9", "html_url": _VALID_V2_URL}),
            None,
            UpdateState.AVAILABLE,
        ),
        (None, urllib.error.URLError("timeout"), UpdateState.ERROR),
        (
            None,
            FakeHttpOpener.make_http_error(DEFAULT_RELEASE_URL, 500, "Server Error"),
            UpdateState.ERROR,
        ),
        (None, RuntimeError("unexpected failure"), UpdateState.ERROR),
    ],
)
def test_in_flight_cancel_never_invokes_callback_or_mutates_state(
    response: FakeHttpResponse | None, error: Exception | None, forbidden_state: UpdateState
) -> None:
    block_ev = threading.Event()
    opener = _SignalingOpener(response=response, error=error, block_event=block_ev)
    completed_calls: list[UpdateInfo | None] = []
    state_notifications: list[UpdateState] = []

    updater = AppUpdater(
        current_version="1.0.0",
        on_state_change=lambda: state_notifications.append(updater.state),
        http_opener=opener,
    )
    updater.check_in_background(delay_seconds=0.0, on_complete=completed_calls.append)
    assert opener.entered.wait(timeout=2.0)

    updater.cancel()
    assert updater.state == UpdateState.IDLE

    block_ev.set()
    updater.join(timeout=2.0)
    assert completed_calls == []
    assert updater.state == UpdateState.IDLE
    assert updater.available_update is None
    assert updater.error_message is None
    assert forbidden_state not in state_notifications
    _assert_no_updater_worker_threads()


@pytest.mark.unit
def test_check_for_updates_respects_cancel_event_before_http() -> None:
    opener = FakeHttpOpener(
        response=FakeHttpResponse({"tag_name": "v9.9.9", "html_url": DEFAULT_RELEASE_URL})
    )
    updater = AppUpdater(current_version="1.0.0", http_opener=opener)
    updater.cancel()

    assert updater.check_for_updates() is None
    assert opener.calls == []
    assert updater.state == UpdateState.IDLE
    assert updater.available_update is None
    assert updater.error_message is None


@pytest.mark.integration
def test_concurrent_check_cancel_join_race_no_thread_leaks() -> None:
    """Three-way barrier race and in-flight cancel+join+unblock never leak threads or fire stale callbacks."""
    v9_resp = FakeHttpResponse({"tag_name": "v9.9.9", "html_url": DEFAULT_RELEASE_URL})
    for i in range(20):
        ev = threading.Event()
        opener = (
            FakeHttpOpener(response=v9_resp, block_event=ev)
            if i % 2 == 0
            else FakeHttpOpener(error=urllib.error.URLError("transient"), block_event=ev)
        )
        updater = AppUpdater(current_version="1.0.0", http_opener=opener)

        def _cancel_and_unblock(u: AppUpdater = updater, unblock: threading.Event = ev) -> None:
            u.cancel()
            unblock.set()

        _run_barrier(
            [
                lambda u=updater: u.check_in_background(delay_seconds=0.0),
                _cancel_and_unblock,
                lambda u=updater: u.join(timeout=2.0),
            ]
        )
        updater.join(timeout=2.0)
        assert updater.state in (
            UpdateState.IDLE,
            UpdateState.AVAILABLE,
            UpdateState.UP_TO_DATE,
            UpdateState.ERROR,
        )

    for _ in range(20):
        ev = threading.Event()
        sig_opener = _SignalingOpener(response=v9_resp, block_event=ev)
        completed: list[UpdateInfo | None] = []
        updater = AppUpdater(current_version="1.0.0", http_opener=sig_opener)
        updater.check_in_background(delay_seconds=0.0, on_complete=completed.append)
        assert sig_opener.entered.wait(timeout=2.0)
        updater.cancel()
        ev.set()
        updater.join(timeout=2.0)
        assert completed == []
        assert updater.state == UpdateState.IDLE
        assert updater.available_update is None

    _assert_no_updater_worker_threads()


@pytest.mark.integration
def test_cancelled_delayed_check_isolated_from_subsequent_background_check() -> None:
    """Starting a second background check must not clear an earlier check's cancel state."""
    real_event_cls = threading.Event
    gen1_wait_entered = real_event_cls()
    allow_gen1_wait = real_event_cls()
    created_events: list[threading.Event] = []

    class _DelayedFirstWaitEvent(real_event_cls):
        @override
        def wait(self, timeout: float | None = None) -> bool:
            if timeout is not None and timeout > 1.0:
                gen1_wait_entered.set()
                allow_gen1_wait.wait(timeout=2.0)
            return super().wait(timeout=timeout)

    def _event_factory() -> threading.Event:
        ev: threading.Event = (
            _DelayedFirstWaitEvent() if len(created_events) == 1 else real_event_cls()
        )
        created_events.append(ev)
        return ev

    opener = FakeHttpOpener(
        response=FakeHttpResponse({"tag_name": "v1.0.0", "html_url": DEFAULT_RELEASE_URL})
    )
    gen2_done = real_event_cls()
    gen2_results: list[UpdateInfo | None] = []

    def on_gen2_complete(info: UpdateInfo | None) -> None:
        gen2_results.append(info)
        gen2_done.set()

    with patch("expedition33_rpc.integrations.updater.threading.Event", side_effect=_event_factory):
        updater = AppUpdater(current_version="1.0.0", http_opener=opener)
        updater.check_in_background(delay_seconds=10.0)
        assert gen1_wait_entered.wait(timeout=2.0)

        updater.cancel()
        updater.check_in_background(delay_seconds=0.0, on_complete=on_gen2_complete)
        assert gen2_done.wait(timeout=2.0)

        t0 = time.monotonic()
        allow_gen1_wait.set()
        updater.join(timeout=2.0)
        assert time.monotonic() - t0 < 1.0

    assert updater.state == UpdateState.UP_TO_DATE
    assert gen2_results == [None]
    _assert_no_updater_worker_threads()


@pytest.mark.integration
def test_cancelled_in_flight_http_check_never_clobbers_newer_check() -> None:
    """Cancelled earlier check already inside HTTP never overwrites a newer check's state."""
    gen1_entered, allow_gen1 = threading.Event(), threading.Event()
    gen2_entered, allow_gen2 = threading.Event(), threading.Event()

    def _on_call(n: int) -> FakeHttpResponse:
        if n == 1:
            gen1_entered.set()
            allow_gen1.wait(timeout=2.0)
            return FakeHttpResponse({"tag_name": "v9.9.9", "html_url": DEFAULT_RELEASE_URL})
        gen2_entered.set()
        allow_gen2.wait(timeout=2.0)
        return FakeHttpResponse({"tag_name": "v1.0.0", "html_url": DEFAULT_RELEASE_URL})

    cb1: list[UpdateInfo | None] = []
    cb2: list[UpdateInfo | None] = []
    updater = AppUpdater(current_version="1.0.0", http_opener=_SignalingOpener(on_call=_on_call))
    updater.check_in_background(delay_seconds=0.0, on_complete=cb1.append)
    assert gen1_entered.wait(timeout=2.0)

    updater.cancel()
    updater.check_in_background(delay_seconds=0.0, on_complete=cb2.append)
    assert gen2_entered.wait(timeout=2.0)

    allow_gen1.set()
    allow_gen2.set()
    updater.join(timeout=2.0)
    assert cb1 == []
    assert cb2 == [None]
    assert updater.state == UpdateState.UP_TO_DATE
    assert updater.available_update is None
    _assert_no_updater_worker_threads()


@pytest.mark.integration
def test_join_waits_for_earlier_slow_worker_after_newer_check_completes() -> None:
    """Starting a newer check must not orphan an earlier slow worker in join()."""
    gen1_entered, allow_gen1, gen1_exited = threading.Event(), threading.Event(), threading.Event()
    gen2_done = threading.Event()

    def _on_call(n: int) -> FakeHttpResponse:
        if n == 1:
            gen1_entered.set()
            allow_gen1.wait(timeout=3.0)
            gen1_exited.set()
            return FakeHttpResponse({"tag_name": "v9.9.9", "html_url": DEFAULT_RELEASE_URL})
        return FakeHttpResponse({"tag_name": "v1.0.0", "html_url": DEFAULT_RELEASE_URL})

    cb1: list[UpdateInfo | None] = []
    cb2: list[UpdateInfo | None] = []

    def on_gen2(info: UpdateInfo | None) -> None:
        cb2.append(info)
        gen2_done.set()

    updater = AppUpdater(current_version="1.0.0", http_opener=_SignalingOpener(on_call=_on_call))
    updater.check_in_background(delay_seconds=0.0, on_complete=cb1.append)
    assert gen1_entered.wait(timeout=2.0)

    updater.cancel()
    updater.check_in_background(delay_seconds=0.0, on_complete=on_gen2)
    assert gen2_done.wait(timeout=2.0)

    timer = threading.Timer(0.1, allow_gen1.set)
    timer.start()
    try:
        updater.join(timeout=2.0)
    finally:
        timer.cancel()
        allow_gen1.set()

    assert gen1_exited.is_set()
    assert updater.state == UpdateState.UP_TO_DATE
    assert updater.available_update is None
    assert cb1 == []
    assert cb2 == [None]
    _assert_no_updater_worker_threads()


@pytest.mark.integration
def test_join_enforces_cumulative_timeout_across_multiple_active_workers() -> None:
    """join(timeout) uses a cumulative monotonic deadline across all active threads."""
    first_entered, both_entered, release_all = (
        threading.Event(),
        threading.Event(),
        threading.Event(),
    )

    def _on_call(n: int) -> FakeHttpResponse:
        if n == 1:
            first_entered.set()
        elif n == 2:
            both_entered.set()
        release_all.wait(timeout=3.0)
        return FakeHttpResponse({"tag_name": "v1.0.0", "html_url": DEFAULT_RELEASE_URL})

    updater = AppUpdater(current_version="1.0.0", http_opener=_SignalingOpener(on_call=_on_call))
    updater.check_in_background(delay_seconds=0.0)
    assert first_entered.wait(timeout=2.0)
    updater.cancel()
    updater.check_in_background(delay_seconds=0.0)
    assert both_entered.wait(timeout=2.0)

    t0 = time.monotonic()
    updater.join(timeout=0.15)
    assert time.monotonic() - t0 < 0.35

    release_all.set()
    updater.join(timeout=2.0)
    _assert_no_updater_worker_threads()
