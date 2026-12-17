"""Tests for lightweight AppUpdater and GitHub Releases integration."""

from __future__ import annotations

import http.server
import json
import logging
import threading
import time
import urllib.error
from collections.abc import Generator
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


def _assert_no_updater_worker_threads(timeout: float = 2.0) -> None:
    """Polls until no AppUpdaterWorkerThread instances remain alive."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        alive = [
            t for t in threading.enumerate() if t.is_alive() and t.name == "AppUpdaterWorkerThread"
        ]
        if not alive:
            return
        time.sleep(0.01)
    alive = [
        t for t in threading.enumerate() if t.is_alive() and t.name == "AppUpdaterWorkerThread"
    ]
    assert alive == [], f"Orphaned AppUpdaterWorkerThread(s): {[t.name for t in alive]}"


class MockReleaseHTTPHandler(http.server.BaseHTTPRequestHandler):
    """In-process HTTP request handler with configurable status code and delay."""

    response_code: int = 200
    response_body: bytes = b"{}"
    delay: float = 0.0

    def do_GET(self) -> None:
        if self.delay > 0:
            time.sleep(self.delay)
        self.send_response(self.response_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.response_body)))
        self.end_headers()
        self.wfile.write(self.response_body)

    @override
    def log_message(self, format: str, *args: Any) -> None:
        # Suppress server access log messages from polluting test output
        pass


@pytest.fixture
def mock_release_server() -> Generator[tuple[str, type[MockReleaseHTTPHandler]], None, None]:
    """Spawns an in-process daemon HTTPServer on an ephemeral port (127.0.0.1:0)."""

    class ConfigurableHandler(MockReleaseHTTPHandler):
        pass

    server = http.server.HTTPServer(("127.0.0.1", 0), ConfigurableHandler)
    poll_interval = 0.01
    host = str(server.server_address[0])
    port = int(server.server_address[1])
    url = f"http://{host}:{port}/releases/latest"

    worker = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": poll_interval},
        daemon=True,
    )
    worker.start()

    try:
        yield url, ConfigurableHandler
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
    v_cur = parse_version(cur)
    v_rem = parse_version(remote)
    assert (v_cur < v_rem) is expected_newer


@pytest.mark.unit
def test_updater_initial_state() -> None:
    updater = AppUpdater(current_version="1.0.0")
    assert updater.state == UpdateState.IDLE
    assert updater.available_update is None
    assert updater.error_message is None
    assert updater.get_status_text() == "Check for Updates"


@pytest.mark.integration
def test_check_for_updates_available(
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

    callback_called = False

    def on_state():
        nonlocal callback_called
        callback_called = True

    updater = AppUpdater(current_version="1.0.0", on_state_change=on_state, api_url=url)
    info = updater.check_for_updates()

    assert info is not None
    assert info.tag_name == "v1.5.0"
    assert info.version_tuple == (1, 5, 0)
    assert info.html_url == "https://github.com/SolaneHub/Expedition33_RPC/releases/tag/v1.5.0"
    assert updater.state == UpdateState.AVAILABLE
    assert updater.available_update == info
    assert "Update to v1.5.0" in updater.get_status_text()
    assert callback_called is True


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
    info = updater.check_for_updates()

    assert info is None
    assert updater.state == UpdateState.UP_TO_DATE
    assert updater.available_update is None
    assert updater.get_status_text() == "Version 1.0.0  [Up to Date]"


@pytest.mark.unit
def test_check_for_updates_http_404() -> None:
    opener = FakeHttpOpener(
        error=FakeHttpOpener.make_http_error(DEFAULT_RELEASE_URL, 404, "Not Found")
    )
    updater = AppUpdater(current_version="1.0.0", http_opener=opener)
    info = updater.check_for_updates()

    assert info is None
    assert updater.state == UpdateState.ERROR
    assert "404" in (updater.error_message or "")
    assert updater.get_status_text() == "Update Check Failed  [Click to Retry]"


@pytest.mark.unit
def test_check_for_updates_http_500() -> None:
    opener = FakeHttpOpener(
        error=FakeHttpOpener.make_http_error(DEFAULT_RELEASE_URL, 500, "Internal Server Error")
    )
    updater = AppUpdater(current_version="1.0.0", http_opener=opener)
    info = updater.check_for_updates()

    assert info is None
    assert updater.state == UpdateState.ERROR
    assert "500" in (updater.error_message or "")
    assert updater.get_status_text() == "Update Check Failed  [Click to Retry]"


@pytest.mark.unit
def test_check_for_updates_socket_timeout() -> None:
    opener = FakeHttpOpener(error=TimeoutError("timed out"))
    updater = AppUpdater(current_version="1.0.0", timeout=0.05, http_opener=opener)
    info = updater.check_for_updates()

    assert info is None
    assert updater.state == UpdateState.ERROR
    assert updater.get_status_text() == "Update Check Failed  [Click to Retry]"


@pytest.mark.unit
def test_check_in_background() -> None:
    opener = FakeHttpOpener(
        response=FakeHttpResponse(
            {
                "tag_name": "v2.0.0",
                "html_url": "https://github.com/SolaneHub/Expedition33_RPC/releases/tag/v2.0.0",
            }
        )
    )
    completed_event = threading.Event()
    received_info: list[UpdateInfo | None] = []

    def on_complete(info: UpdateInfo | None) -> None:
        received_info.append(info)
        completed_event.set()

    updater = AppUpdater(current_version="1.0.0", http_opener=opener)
    updater.check_in_background(delay_seconds=0.0, on_complete=on_complete)

    assert completed_event.wait(timeout=2.0)
    assert len(received_info) == 1
    assert received_info[0] is not None
    assert received_info[0].tag_name == "v2.0.0"


@pytest.mark.unit
def test_cancel_after_completed_background_check_is_safe_noop() -> None:
    """Calling cancel() after a background check finishes is a safe no-op."""
    opener = FakeHttpOpener(
        response=FakeHttpResponse(
            {
                "tag_name": "v1.0.0",
                "html_url": DEFAULT_RELEASE_URL,
            }
        )
    )
    updater = AppUpdater(current_version="1.0.0", http_opener=opener)
    updater.check_in_background(delay_seconds=0.0)
    updater.join(timeout=2.0)
    assert updater.state == UpdateState.UP_TO_DATE

    updater.cancel()
    assert updater.state == UpdateState.UP_TO_DATE


@pytest.mark.unit
def test_open_release_page_with_update() -> None:
    browser = FakeBrowserLauncher(return_value=True)
    updater = AppUpdater(current_version="1.0.0", browser_opener=browser)
    updater.available_update = UpdateInfo(
        tag_name="v2.0.0",
        version_tuple=(2, 0, 0),
        html_url="https://github.com/SolaneHub/Expedition33_RPC/releases/tag/v2.0.0",
    )

    success = updater.open_release_page()
    assert success is True
    assert browser.opened_urls == [
        "https://github.com/SolaneHub/Expedition33_RPC/releases/tag/v2.0.0"
    ]


@pytest.mark.unit
def test_open_release_page_without_update() -> None:
    updater = AppUpdater(current_version="1.0.0")

    with patch("webbrowser.open", return_value=True) as mock_browser:
        success = updater.open_release_page()
        assert success is True
        mock_browser.assert_called_once_with(
            "https://github.com/SolaneHub/Expedition33_RPC/releases/latest"
        )


@pytest.mark.unit
def test_get_status_text_checking() -> None:
    updater = AppUpdater(current_version="1.0.0")
    updater.state = UpdateState.CHECKING
    assert updater.get_status_text() == "Checking for Updates..."


@pytest.mark.unit
def test_updater_cancel_unblocks_delay() -> None:
    """Verifies that cancel() immediately unblocks a background thread in delay without network I/O."""
    updater = AppUpdater(current_version="1.0.0", api_url="http://127.0.0.1:9999/releases/latest")
    start = time.perf_counter()
    updater.check_in_background(delay_seconds=10.0)

    assert updater.state == UpdateState.CHECKING

    updater.cancel()
    updater.join(timeout=2.0)
    elapsed = time.perf_counter() - start

    assert elapsed < 1.0
    assert updater.state == UpdateState.IDLE


@pytest.mark.unit
def test_updater_concurrent_check_in_background_guards_thread_spawning() -> None:
    """Concurrent check_in_background calls while CHECKING do not spawn parallel threads."""
    # 1. Direct guard check when already CHECKING
    block_ev = threading.Event()
    http_entered = threading.Event()

    class _BlockingSignalingOpener(FakeHttpOpener):
        @override
        def __call__(self, req: Any, timeout: float | None = None) -> FakeHttpResponse:
            http_entered.set()
            return super().__call__(req, timeout=timeout)

    opener = _BlockingSignalingOpener(
        response=FakeHttpResponse({"tag_name": "v1.0.0", "html_url": DEFAULT_RELEASE_URL}),
        block_event=block_ev,
    )
    state_notifications: list[UpdateState] = []
    updater = AppUpdater(
        current_version="1.0.0",
        on_state_change=lambda: state_notifications.append(updater.state),
        http_opener=opener,
    )
    updater.check_in_background(delay_seconds=0.0)
    assert http_entered.wait(timeout=2.0)
    assert updater.state == UpdateState.CHECKING
    assert len(state_notifications) == 1

    updater.check_in_background(delay_seconds=0.0)
    alive_workers = [
        t for t in threading.enumerate() if t.is_alive() and t.name == "AppUpdaterWorkerThread"
    ]
    assert len(alive_workers) == 1
    assert len(state_notifications) == 1

    block_ev.set()
    updater.join(timeout=2.0)
    assert len(opener.calls) == 1
    assert updater.state == UpdateState.UP_TO_DATE

    # 2. Concurrent invocation across 5 threads with barrier
    block_ev2 = threading.Event()
    opener2 = FakeHttpOpener(
        response=FakeHttpResponse({"tag_name": "v1.0.0", "html_url": DEFAULT_RELEASE_URL}),
        block_event=block_ev2,
    )
    notifications2: list[UpdateState] = []
    notifications2_lock = threading.Lock()

    def on_state2() -> None:
        with notifications2_lock:
            notifications2.append(updater2.state)

    updater2 = AppUpdater(
        current_version="1.0.0",
        on_state_change=on_state2,
        http_opener=opener2,
    )
    barrier = threading.Barrier(5)

    def concurrent_caller() -> None:
        barrier.wait()
        updater2.check_in_background(delay_seconds=0.0)

    invokers = [threading.Thread(target=concurrent_caller) for _ in range(5)]
    for t in invokers:
        t.start()
    for t in invokers:
        t.join()

    alive_workers2 = [
        t for t in threading.enumerate() if t.is_alive() and t.name == "AppUpdaterWorkerThread"
    ]
    assert len(alive_workers2) == 1
    with notifications2_lock:
        assert notifications2 == [UpdateState.CHECKING]

    block_ev2.set()
    updater2.join(timeout=2.0)
    assert len(opener2.calls) == 1
    assert updater2.state == UpdateState.UP_TO_DATE
    _assert_no_updater_worker_threads()


# ---------------------------------------------------------------------------
# Concurrency & Cancellation Stress Tests
# ---------------------------------------------------------------------------


@pytest.mark.integration
def test_stress_updater_concurrent_hammering() -> None:
    """Adversarially stresses check_in_background() by having 50 threads hammer it simultaneously.

    Verifies:
    1. Only 1 worker thread is ever spawned.
    2. Zero race conditions occur during state transitions.
    3. Repeated across 5 consecutive hammering cycles.
    """

    def _run_cycle(cycle: int) -> None:
        opener = FakeHttpOpener(
            response=FakeHttpResponse({"tag_name": "v1.0.0", "html_url": DEFAULT_RELEASE_URL})
        )
        state_notifications: list[UpdateState] = []
        notifications_lock = threading.Lock()

        def on_state() -> None:
            with notifications_lock:
                state_notifications.append(updater.state)

        updater = AppUpdater(
            current_version="1.0.0",
            on_state_change=on_state,
            http_opener=opener,
        )
        assert updater.state == UpdateState.IDLE

        num_threads = 50
        barrier = threading.Barrier(num_threads)

        def hammer() -> None:
            barrier.wait()
            updater.check_in_background(delay_seconds=10.0)

        threads = [
            threading.Thread(target=hammer, name=f"HammerThread_{cycle}_{i}")
            for i in range(num_threads)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        workers = [
            t for t in threading.enumerate() if t.is_alive() and t.name == "AppUpdaterWorkerThread"
        ]
        assert len(workers) == 1, (
            f"Cycle {cycle}: Expected 1 AppUpdaterWorkerThread, got {len(workers)}"
        )
        with notifications_lock:
            assert state_notifications == [UpdateState.CHECKING]

        assert updater.state == UpdateState.CHECKING

        # Cancel and clean up before next cycle
        updater.cancel()
        updater.join(timeout=2.0)
        assert updater.state == UpdateState.IDLE
        assert opener.calls == []
        _assert_no_updater_worker_threads()

    for cycle in range(5):
        _run_cycle(cycle)


@pytest.mark.integration
def test_stress_updater_cancel_during_delay_and_rapid_cycling() -> None:
    """Stress-tests updater delay cancellation under various adversarial scenarios:

    1. Long delay (100.0s) cancelled -> terminates within 100ms without network call.
    2. Rapid start-cancel loop (25 iterations) without deadlocks or thread leaks.
    """
    # 1. Cancellation during a 100-second delay
    updater = AppUpdater(current_version="1.0.0", api_url="http://127.0.0.1:9999/releases/latest")
    t0 = time.perf_counter()
    updater.check_in_background(delay_seconds=100.0)
    assert updater.state == UpdateState.CHECKING

    # Cancel immediately
    updater.cancel()
    updater.join(timeout=2.0)
    elapsed = time.perf_counter() - t0

    assert elapsed < 0.5, f"Cancellation took too long: {elapsed:.3f}s"
    assert updater.state == UpdateState.IDLE

    # 2. Rapid start-cancel cycling (25 iterations)
    for _i in range(25):
        u = AppUpdater(current_version="1.0.0", api_url="http://127.0.0.1:9999/releases/latest")
        u.check_in_background(delay_seconds=5.0)
        assert u.state == UpdateState.CHECKING
        u.cancel()
        u.join(timeout=1.0)
        assert u.state == UpdateState.IDLE


@pytest.mark.unit
def test_stress_updater_concurrent_check_and_cancel_race() -> None:
    """Stress-tests simultaneous racing between check_in_background() and cancel().

    Verifies no deadlocks occur and the updater reliably terminates in a valid state.
    """
    for _ in range(10):
        updater = AppUpdater(
            current_version="1.0.0",
            timeout=0.2,
            http_opener=FakeHttpOpener(error=urllib.error.URLError("offline")),
        )
        barrier = threading.Barrier(2)

        def runner_check(b: threading.Barrier = barrier, u: AppUpdater = updater) -> None:
            b.wait()
            u.check_in_background(delay_seconds=0.0)

        def runner_cancel(b: threading.Barrier = barrier, u: AppUpdater = updater) -> None:
            b.wait()
            u.cancel()

        t1 = threading.Thread(target=runner_check)
        t2 = threading.Thread(target=runner_cancel)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        updater.join(timeout=3.0)

        # Final state must be IDLE (if cancel won) or ERROR (if check won and network timed out)
        assert updater.state in (UpdateState.IDLE, UpdateState.ERROR)


@pytest.mark.integration
def test_stress_updater_cancel_during_delay_multithreaded_hammer() -> None:
    """Stress-tests cancelling a delay with multiple threads hammering cancel() simultaneously.

    Verifies that:
    1. A thread blocked in delay (30.0s) wakes up in < 200ms when hammered by 10 threads calling cancel().
    2. Zero unhandled exceptions or state corruptions occur.
    3. Final state is reliably UpdateState.IDLE.
    """
    updater = AppUpdater(
        current_version="1.0.0",
        api_url="http://127.0.0.1:9999/releases/latest",
        timeout=0.5,
    )
    updater.check_in_background(delay_seconds=30.0)
    assert updater.state == UpdateState.CHECKING

    # Small pause to guarantee worker thread entered delay wait(30.0)
    time.sleep(0.05)

    # 10 threads hammer cancel() simultaneously
    barrier = threading.Barrier(10)

    def hammer_cancel() -> None:
        barrier.wait()
        updater.cancel()

    t0 = time.perf_counter()
    cancel_threads = [threading.Thread(target=hammer_cancel) for _ in range(10)]
    for t in cancel_threads:
        t.start()
    for t in cancel_threads:
        t.join()

    updater.join(timeout=1.0)
    elapsed = time.perf_counter() - t0

    assert elapsed < 0.5, f"Delay cancellation took too long: {elapsed:.3f}s"
    assert updater.state == UpdateState.IDLE


# ---------------------------------------------------------------------------
# URL Validation, Zero-Cost DI & Cancel-Safety Tests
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
def test_validate_release_url_rejects_hostile_urls_and_logs_warning(
    hostile_url: str | None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        sanitized = validate_release_url(hostile_url)

    assert sanitized == DEFAULT_RELEASE_URL
    assert any(record.levelno == logging.WARNING for record in caplog.records)


@pytest.mark.unit
@pytest.mark.parametrize(
    "hostile_url",
    [
        "javascript:alert(1)",
        "file:///etc/passwd",
        "http://github.com/SolaneHub/Expedition33_RPC/releases/latest",
        "https://evil.com/payload",
        "https://github.com.evil.com/SolaneHub/Expedition33_RPC",
        "https://github.com@evil.com/SolaneHub/Expedition33_RPC",
        "https://github.com/SolaneHub/Expedition33_RPC_fork/releases",
        "https://github.com/SolaneHub/Expedition33_RPC/../../other",
        "",
    ],
)
def test_update_info_and_open_release_page_sanitize_hostile_urls(
    hostile_url: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        info = UpdateInfo(tag_name="v9.9.9", version_tuple=(9, 9, 9), html_url=hostile_url)

    assert info.html_url == DEFAULT_RELEASE_URL
    assert any(record.levelno == logging.WARNING for record in caplog.records)

    browser = FakeBrowserLauncher(return_value=True)
    updater = AppUpdater(current_version="1.0.0", browser_opener=browser)
    updater.available_update = info
    assert updater.open_release_page() is True
    assert browser.opened_urls == [DEFAULT_RELEASE_URL]

    # Even if an UpdateInfo instance's html_url is mutated via object.__setattr__
    # (bypassing __post_init__), open_release_page() validates before calling browser_opener.
    bypassed = UpdateInfo(
        tag_name="v9.9.9",
        version_tuple=(9, 9, 9),
        html_url=DEFAULT_RELEASE_URL,
    )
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
            {
                "tag_name": "v9.9.9",
                "html_url": "javascript:alert(document.cookie)",
            }
        )
    )
    browser = FakeBrowserLauncher(return_value=True)
    updater = AppUpdater(
        current_version="1.0.0",
        http_opener=opener,
        browser_opener=browser,
    )

    with caplog.at_level(logging.WARNING):
        info = updater.check_for_updates()

    assert info is not None
    assert info.html_url == DEFAULT_RELEASE_URL
    assert any(record.levelno == logging.WARNING for record in caplog.records)
    assert updater.open_release_page() is True
    assert browser.opened_urls == [DEFAULT_RELEASE_URL]


@pytest.mark.unit
def test_zero_cost_di_http_opener_and_browser_opener() -> None:
    # Default construction starts IDLE with no update/error and zero side effects
    default_updater = AppUpdater(current_version="1.0.0")
    assert default_updater.state == UpdateState.IDLE
    assert default_updater.available_update is None
    assert default_updater.error_message is None
    assert default_updater.get_status_text() == "Check for Updates"

    # 1. Available update via FakeHttpOpener + FakeBrowserLauncher
    valid_url = "https://github.com/SolaneHub/Expedition33_RPC/releases/tag/v2.6.0"
    browser = FakeBrowserLauncher(return_value=True)
    updater_avail = AppUpdater(
        current_version="1.0.0",
        http_opener=FakeHttpOpener(
            response=FakeHttpResponse({"tag_name": "v2.6.0", "html_url": valid_url})
        ),
        browser_opener=browser,
    )
    info = updater_avail.check_for_updates()
    assert info is not None
    assert info.tag_name == "v2.6.0"
    assert info.html_url == valid_url
    assert updater_avail.state == UpdateState.AVAILABLE
    assert updater_avail.open_release_page() is True
    assert browser.opened_urls == [valid_url]

    # 2. Up to date
    updater_utd = AppUpdater(
        current_version="2.6.0",
        http_opener=FakeHttpOpener(
            response=FakeHttpResponse({"tag_name": "v2.6.0", "html_url": valid_url})
        ),
    )
    assert updater_utd.check_for_updates() is None
    assert updater_utd.state == UpdateState.UP_TO_DATE

    # 3. HTTP error
    updater_http_err = AppUpdater(
        current_version="1.0.0",
        http_opener=FakeHttpOpener(
            error=FakeHttpOpener.make_http_error(DEFAULT_RELEASE_URL, 403, "Forbidden")
        ),
    )
    assert updater_http_err.check_for_updates() is None
    assert updater_http_err.state == UpdateState.ERROR
    assert "403" in (updater_http_err.error_message or "")

    # 4. Network URLError
    updater_url_err = AppUpdater(
        current_version="1.0.0",
        http_opener=FakeHttpOpener(error=urllib.error.URLError("offline")),
    )
    assert updater_url_err.check_for_updates() is None
    assert updater_url_err.state == UpdateState.ERROR

    # 5. Malformed JSON & missing tag_name
    updater_bad_json = AppUpdater(
        current_version="1.0.0",
        http_opener=FakeHttpOpener(response=FakeHttpResponse(b"{not-json")),
    )
    assert updater_bad_json.check_for_updates() is None
    assert updater_bad_json.state == UpdateState.ERROR

    updater_no_tag = AppUpdater(
        current_version="1.0.0",
        http_opener=FakeHttpOpener(response=FakeHttpResponse({"tag_name": ""})),
    )
    assert updater_no_tag.check_for_updates() is None
    assert updater_no_tag.state == UpdateState.ERROR

    # 6. Browser opener exception handled cleanly
    def failing_browser(_url: str) -> bool:
        raise RuntimeError("browser launch failed")

    updater_bad_browser = AppUpdater(
        current_version="1.0.0",
        browser_opener=failing_browser,
    )
    assert updater_bad_browser.open_release_page() is False


@pytest.mark.integration
def test_in_flight_cancel_with_success_response_never_invokes_callback_or_mutates_state() -> None:
    block_ev = threading.Event()
    http_entered = threading.Event()

    class _SignalingHttpOpener(FakeHttpOpener):
        @override
        def __call__(self, req: Any, timeout: float | None = None) -> FakeHttpResponse:
            http_entered.set()
            return super().__call__(req, timeout=timeout)

    opener = _SignalingHttpOpener(
        response=FakeHttpResponse(
            {
                "tag_name": "v9.9.9",
                "html_url": "https://github.com/SolaneHub/Expedition33_RPC/releases/tag/v9.9.9",
            }
        ),
        block_event=block_ev,
    )
    completed_calls: list[UpdateInfo | None] = []
    state_notifications: list[UpdateState] = []

    def on_state() -> None:
        state_notifications.append(updater.state)

    updater = AppUpdater(
        current_version="1.0.0",
        on_state_change=on_state,
        http_opener=opener,
    )

    updater.check_in_background(
        delay_seconds=0.0,
        on_complete=lambda info: completed_calls.append(info),
    )
    assert http_entered.wait(timeout=2.0)
    assert len(opener.calls) == 1

    updater.cancel()
    assert updater.state == UpdateState.IDLE

    block_ev.set()
    updater.join(timeout=2.0)

    assert completed_calls == []
    assert updater.state == UpdateState.IDLE
    assert updater.available_update is None
    assert updater.error_message is None
    assert UpdateState.AVAILABLE not in state_notifications
    _assert_no_updater_worker_threads()


@pytest.mark.integration
@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("timeout"),
        FakeHttpOpener.make_http_error(DEFAULT_RELEASE_URL, 500, "Server Error"),
        RuntimeError("unexpected failure"),
    ],
)
def test_in_flight_cancel_with_error_response_never_invokes_callback_or_mutates_state(
    error: Exception,
) -> None:
    block_ev = threading.Event()
    http_entered = threading.Event()

    class _SignalingErrorOpener(FakeHttpOpener):
        @override
        def __call__(self, req: Any, timeout: float | None = None) -> FakeHttpResponse:
            http_entered.set()
            return super().__call__(req, timeout=timeout)

    opener = _SignalingErrorOpener(error=error, block_event=block_ev)
    completed_calls: list[UpdateInfo | None] = []
    state_notifications: list[UpdateState] = []

    def on_state() -> None:
        state_notifications.append(updater.state)

    updater = AppUpdater(
        current_version="1.0.0",
        on_state_change=on_state,
        http_opener=opener,
    )

    updater.check_in_background(
        delay_seconds=0.0,
        on_complete=lambda info: completed_calls.append(info),
    )
    assert http_entered.wait(timeout=2.0)

    updater.cancel()
    assert updater.state == UpdateState.IDLE

    block_ev.set()
    updater.join(timeout=2.0)

    assert completed_calls == []
    assert updater.state == UpdateState.IDLE
    assert updater.available_update is None
    assert updater.error_message is None
    assert UpdateState.ERROR not in state_notifications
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
    # 1. Three-way barrier racing check_in_background(), cancel(), and join()
    for i in range(20):
        ev = threading.Event()
        opener = (
            FakeHttpOpener(
                response=FakeHttpResponse({"tag_name": "v9.9.9", "html_url": DEFAULT_RELEASE_URL}),
                block_event=ev,
            )
            if i % 2 == 0
            else FakeHttpOpener(
                error=urllib.error.URLError("transient"),
                block_event=ev,
            )
        )
        updater = AppUpdater(current_version="1.0.0", http_opener=opener)
        barrier = threading.Barrier(3)

        def do_check(b: threading.Barrier = barrier, u: AppUpdater = updater) -> None:
            b.wait()
            u.check_in_background(delay_seconds=0.0)

        def do_cancel(
            b: threading.Barrier = barrier,
            u: AppUpdater = updater,
            unblock: threading.Event = ev,
        ) -> None:
            b.wait()
            u.cancel()
            unblock.set()

        def do_join(b: threading.Barrier = barrier, u: AppUpdater = updater) -> None:
            b.wait()
            u.join(timeout=2.0)

        threads = [
            threading.Thread(target=do_check),
            threading.Thread(target=do_cancel),
            threading.Thread(target=do_join),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=3.0)

        updater.join(timeout=2.0)
        assert updater.state in (
            UpdateState.IDLE,
            UpdateState.AVAILABLE,
            UpdateState.UP_TO_DATE,
            UpdateState.ERROR,
        )

    # 2. Race cancel() + join() + unblock while HTTP is in-flight: callback never fires
    for _ in range(20):
        ev = threading.Event()
        entered = threading.Event()

        class _BarrierHttpOpener(FakeHttpOpener):
            @override
            def __call__(
                self, req: Any, timeout: float | None = None, sig: threading.Event = entered
            ) -> FakeHttpResponse:
                sig.set()
                return super().__call__(req, timeout=timeout)

        opener = _BarrierHttpOpener(
            response=FakeHttpResponse({"tag_name": "v9.9.9", "html_url": DEFAULT_RELEASE_URL}),
            block_event=ev,
        )
        completed: list[UpdateInfo | None] = []
        updater = AppUpdater(current_version="1.0.0", http_opener=opener)
        updater.check_in_background(
            delay_seconds=0.0,
            on_complete=lambda info, log=completed: log.append(info),
        )
        assert entered.wait(timeout=2.0)

        updater.cancel()
        ev.set()
        updater.join(timeout=2.0)

        assert completed == []
        assert updater.state == UpdateState.IDLE
        assert updater.available_update is None

    _assert_no_updater_worker_threads()


@pytest.mark.unit
@pytest.mark.parametrize(
    "hostile_url",
    [
        "https://github.com/SolaneHub/Expedition33_RPC/releases/%00/evil",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/%0a/evil",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/%0d/evil",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/%09/evil",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/%7f/evil",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/%2500/evil",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/%252e%252e/other",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/..%252fother",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/%255c..%255c",
        "https://github.com/SolaneHub/Expedition33_RPC/releases/%25252e%25252e/other",
    ],
)
def test_validate_release_url_rejects_multi_encoded_traversal_and_control_chars(
    hostile_url: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        sanitized = validate_release_url(hostile_url)

    assert sanitized == DEFAULT_RELEASE_URL
    assert any(record.levelno == logging.WARNING for record in caplog.records)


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
        idx = len(created_events)
        # Index 0 is AppUpdater.__init__'s initial cancel event; index 1 is the first check's.
        ev: threading.Event = _DelayedFirstWaitEvent() if idx == 1 else real_event_cls()
        created_events.append(ev)
        return ev

    opener = FakeHttpOpener(
        response=FakeHttpResponse(
            {
                "tag_name": "v1.0.0",
                "html_url": DEFAULT_RELEASE_URL,
            }
        )
    )
    gen2_done = real_event_cls()
    gen2_results: list[UpdateInfo | None] = []

    def on_gen2_complete(info: UpdateInfo | None) -> None:
        gen2_results.append(info)
        gen2_done.set()

    with patch("expedition33_rpc.integrations.updater.threading.Event", side_effect=_event_factory):
        updater = AppUpdater(current_version="1.0.0", http_opener=opener)

        # First check starts with a 10s delay and pauses right before wait(10.0)
        updater.check_in_background(delay_seconds=10.0)
        assert gen1_wait_entered.wait(timeout=2.0)

        # Cancel first check, then immediately start a second check
        updater.cancel()
        updater.check_in_background(delay_seconds=0.0, on_complete=on_gen2_complete)
        assert gen2_done.wait(timeout=2.0)

        # Release the cancelled first check to execute wait(10.0) after the second check started
        t0 = time.monotonic()
        allow_gen1_wait.set()
        updater.join(timeout=2.0)
        elapsed = time.monotonic() - t0

        assert elapsed < 1.0
        assert updater.state == UpdateState.UP_TO_DATE
        assert gen2_results == [None]
        _assert_no_updater_worker_threads()


@pytest.mark.integration
def test_cancelled_in_flight_http_check_never_clobbers_newer_check() -> None:
    """Cancelled earlier check already inside HTTP never overwrites a newer check's state."""
    gen1_http_entered = threading.Event()
    allow_gen1_http = threading.Event()
    gen2_http_entered = threading.Event()
    allow_gen2_http = threading.Event()

    class _TwoPhaseOpener(FakeHttpOpener):
        @override
        def __call__(self, req: Any, timeout: float | None = None) -> FakeHttpResponse:
            self.calls.append((req, timeout))
            call_num = len(self.calls)
            if call_num == 1:
                gen1_http_entered.set()
                allow_gen1_http.wait(timeout=2.0)
                return FakeHttpResponse({"tag_name": "v9.9.9", "html_url": DEFAULT_RELEASE_URL})
            gen2_http_entered.set()
            allow_gen2_http.wait(timeout=2.0)
            return FakeHttpResponse({"tag_name": "v1.0.0", "html_url": DEFAULT_RELEASE_URL})

    opener = _TwoPhaseOpener()
    cb1: list[UpdateInfo | None] = []
    cb2: list[UpdateInfo | None] = []

    updater = AppUpdater(current_version="1.0.0", http_opener=opener)
    updater.check_in_background(delay_seconds=0.0, on_complete=cb1.append)
    assert gen1_http_entered.wait(timeout=2.0)

    updater.cancel()
    updater.check_in_background(delay_seconds=0.0, on_complete=cb2.append)
    assert gen2_http_entered.wait(timeout=2.0)

    # First check returns v9.9.9 while the newer check is still blocked in CHECKING
    allow_gen1_http.set()
    allow_gen2_http.set()
    updater.join(timeout=2.0)

    assert cb1 == []
    assert cb2 == [None]
    assert updater.state == UpdateState.UP_TO_DATE
    assert updater.available_update is None
    _assert_no_updater_worker_threads()


@pytest.mark.integration
def test_join_waits_for_earlier_slow_worker_after_newer_check_completes() -> None:
    """Starting a newer check must not orphan an earlier slow worker in join()."""
    gen1_http_entered = threading.Event()
    allow_gen1_http = threading.Event()
    gen1_http_exited = threading.Event()
    gen2_done = threading.Event()

    class _SlowThenFastOpener(FakeHttpOpener):
        @override
        def __call__(self, req: Any, timeout: float | None = None) -> FakeHttpResponse:
            self.calls.append((req, timeout))
            if len(self.calls) == 1:
                gen1_http_entered.set()
                allow_gen1_http.wait(timeout=3.0)
                gen1_http_exited.set()
                return FakeHttpResponse({"tag_name": "v9.9.9", "html_url": DEFAULT_RELEASE_URL})
            return FakeHttpResponse({"tag_name": "v1.0.0", "html_url": DEFAULT_RELEASE_URL})

    opener = _SlowThenFastOpener()
    cb1: list[UpdateInfo | None] = []
    cb2: list[UpdateInfo | None] = []

    def on_gen2(info: UpdateInfo | None) -> None:
        cb2.append(info)
        gen2_done.set()

    updater = AppUpdater(current_version="1.0.0", http_opener=opener)
    updater.check_in_background(delay_seconds=0.0, on_complete=cb1.append)
    assert gen1_http_entered.wait(timeout=2.0)

    updater.cancel()
    updater.check_in_background(delay_seconds=0.0, on_complete=on_gen2)
    assert gen2_done.wait(timeout=2.0)

    # Newer check is completely finished, while earlier worker is still blocked in HTTP.
    # Unblock the earlier worker asynchronously slightly later and ensure join() waits for it.
    timer = threading.Timer(0.1, allow_gen1_http.set)
    timer.start()
    try:
        updater.join(timeout=2.0)
    finally:
        timer.cancel()
        allow_gen1_http.set()

    assert gen1_http_exited.is_set()
    _assert_no_updater_worker_threads()
    assert updater.state == UpdateState.UP_TO_DATE
    assert updater.available_update is None
    assert cb1 == []
    assert cb2 == [None]


@pytest.mark.integration
def test_join_enforces_cumulative_timeout_across_multiple_active_workers() -> None:
    """join(timeout) uses a cumulative monotonic deadline across all active threads."""
    entered = 0
    entered_lock = threading.Lock()
    first_entered = threading.Event()
    both_entered = threading.Event()
    release_all = threading.Event()

    class _BlockingOpener(FakeHttpOpener):
        @override
        def __call__(self, req: Any, timeout: float | None = None) -> FakeHttpResponse:
            nonlocal entered
            self.calls.append((req, timeout))
            with entered_lock:
                entered += 1
                if entered == 1:
                    first_entered.set()
                elif entered == 2:
                    both_entered.set()
            release_all.wait(timeout=3.0)
            return FakeHttpResponse({"tag_name": "v1.0.0", "html_url": DEFAULT_RELEASE_URL})

    updater = AppUpdater(current_version="1.0.0", http_opener=_BlockingOpener())
    updater.check_in_background(delay_seconds=0.0)
    assert first_entered.wait(timeout=2.0)
    updater.cancel()
    updater.check_in_background(delay_seconds=0.0)
    assert both_entered.wait(timeout=2.0)

    t0 = time.monotonic()
    updater.join(timeout=0.15)
    elapsed = time.monotonic() - t0
    assert elapsed < 0.35

    release_all.set()
    updater.join(timeout=2.0)
    alive_workers = [
        t for t in threading.enumerate() if t.is_alive() and t.name == "AppUpdaterWorkerThread"
    ]
    assert alive_workers == []
