"""Headless test harness for pystray Menu inspection and action invocation."""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Callable
from typing import Any, cast

if (
    sys.platform not in ("win32", "darwin")
    and not os.environ.get("DISPLAY")
    and not os.environ.get("WAYLAND_DISPLAY")
):
    os.environ.setdefault("PYSTRAY_BACKEND", "dummy")

from pystray import Menu, MenuItem


class FakeTrayIcon:
    """Thread-safe test double for pystray.Icon recording menu updates, titles, and notifications."""

    def __init__(
        self,
        name: str = "Expedition33RPC",
        icon: Any = None,
        title: str = "",
        menu: Any = None,
        *,
        on_update_menu: Callable[[FakeTrayIcon], None] | None = None,
        on_run: Callable[[FakeTrayIcon], None] | None = None,
        update_menu_error: Exception | None = None,
        title_error: Exception | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.name = name
        self.icon = icon
        self._title = title
        self.title_history: list[str] = []
        self.menu = menu
        self.update_menu_calls: int = 0
        self.notifications: list[tuple[str, str | None]] = []
        self.visible: bool = False
        self.run_called: bool = False
        self.stop_called: bool = False
        self.on_update_menu = on_update_menu
        self.on_run = on_run
        self.update_menu_error = update_menu_error
        self.title_error = title_error

    @property
    def title(self) -> str:
        with self._lock:
            return self._title

    @title.setter
    def title(self, value: str) -> None:
        with self._lock:
            if self.title_error is not None:
                raise self.title_error
            self._title = value
            self.title_history.append(value)

    def update_menu(self) -> None:
        with self._lock:
            self.update_menu_calls += 1
            if self.update_menu_error is not None:
                raise self.update_menu_error
            cb = self.on_update_menu
        if cb is not None:
            cb(self)

    def notify(self, message: str, title: str | None = None) -> None:
        with self._lock:
            self.notifications.append((message, title))

    def run(self) -> None:
        with self._lock:
            self.run_called = True
            self.visible = True
            cb = self.on_run
        if cb is not None:
            cb(self)

    def stop(self) -> None:
        with self._lock:
            self.stop_called = True
            self.visible = False

    @classmethod
    def factory(
        cls,
        *,
        on_create: Callable[[FakeTrayIcon], None] | None = None,
        on_update_menu: Callable[[FakeTrayIcon], None] | None = None,
        on_run: Callable[[FakeTrayIcon], None] | None = None,
        update_menu_error: Exception | None = None,
        title_error: Exception | None = None,
        created: list[FakeTrayIcon] | None = None,
    ) -> Callable[..., FakeTrayIcon]:
        def _make_icon(
            name: str = "Expedition33RPC",
            icon: Any = None,
            title: str = "",
            menu: Any = None,
        ) -> FakeTrayIcon:
            fake_icon = cls(
                name=name,
                icon=icon,
                title=title,
                menu=menu,
                on_update_menu=on_update_menu,
                on_run=on_run,
                update_menu_error=update_menu_error,
                title_error=title_error,
            )
            if created is not None:
                created.append(fake_icon)
            if on_create is not None:
                on_create(fake_icon)
            return fake_icon

        return _make_icon


class HeadlessTrayHarness:
    """Headless driver for inspecting and activating pystray menus without an OS display loop."""

    def __init__(self, menu: Menu, mock_icon: Any = None) -> None:
        self.menu = menu
        self.icon = mock_icon

    @property
    def items(self) -> list[MenuItem]:
        """Returns flat list of top-level MenuItems."""
        raw_items: Any = getattr(self.menu, "items", ())
        if isinstance(raw_items, (list, tuple)):
            return [
                it
                for it in cast("list[Any] | tuple[Any, ...]", raw_items)
                if isinstance(it, MenuItem)
            ]
        return []

    def get_labels(self) -> list[str]:
        """Returns the current rendered string labels of all menu items."""
        return [str(getattr(item, "text", "")) for item in self.items]

    def find_item_by_label(self, label_substring: str) -> MenuItem | None:
        """Finds the first MenuItem whose resolved text contains the substring."""
        for item in self.items:
            if label_substring in str(getattr(item, "text", "")):
                return item
        return None

    def find_item_by_action(self, action_func: Any) -> MenuItem | None:
        """Finds the first MenuItem whose action matches the function."""
        for item in self.items:
            action = getattr(item, "_action", None)
            if action == action_func or getattr(action, "__wrapped__", None) == action_func:
                return item
        return None

    def invoke(self, item_or_label: MenuItem | str) -> None:
        """Simulates a user clicking a menu item."""
        if isinstance(item_or_label, str):
            item = self.find_item_by_label(item_or_label)
            if item is None:
                raise ValueError(f"Menu item matching '{item_or_label}' not found")
        else:
            item = item_or_label

        item(self.icon)


__all__ = ["FakeTrayIcon", "HeadlessTrayHarness"]
