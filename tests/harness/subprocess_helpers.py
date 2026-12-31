"""Standalone subprocess helper CLI for lifecycle and OS-level locking tests."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from expedition33_rpc.core.platform import SingleInstanceLock
from expedition33_rpc.core.smoke import run_smoke_test


def _cmd_acquire_once(args: argparse.Namespace) -> int:
    with SingleInstanceLock() as lock:
        if not lock.acquire():
            return 1
    _ = args
    return 0


def _cmd_hold_lock(args: argparse.Namespace) -> int:
    lock_path: Path | None = Path(args.lock_path) if args.lock_path else None
    lock = (
        SingleInstanceLock(lock_path=lock_path) if lock_path is not None else SingleInstanceLock()
    )
    if not lock.acquire():
        return 1
    print(args.token, flush=True)
    time.sleep(float(args.sleep))
    return 0


def _cmd_expect_lock_busy(args: argparse.Namespace) -> int:
    locked = SingleInstanceLock(lock_path=Path(args.lock_path)).acquire()
    return 0 if not locked else 1


def _cmd_smoke_isolation(args: argparse.Namespace) -> int:
    custom_settings = Path(args.custom_settings)
    for target in (None, custom_settings):
        try:
            run_smoke_test(settings_path=target)
        except SystemExit as exc:
            if exc.code != 0:
                print(f"Unexpected exit code: {exc.code}", file=sys.stderr)
                return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Subprocess helper for lifecycle tests.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_once = subparsers.add_parser("acquire-once")
    p_once.set_defaults(func=_cmd_acquire_once)

    p_hold = subparsers.add_parser("hold-lock")
    p_hold.add_argument("--lock-path", default=None)
    p_hold.add_argument("--token", default="ACQUIRED")
    p_hold.add_argument("--sleep", type=float, default=10.0)
    p_hold.set_defaults(func=_cmd_hold_lock)

    p_busy = subparsers.add_parser("expect-lock-busy")
    p_busy.add_argument("--lock-path", required=True)
    p_busy.set_defaults(func=_cmd_expect_lock_busy)

    p_smoke = subparsers.add_parser("smoke-isolation")
    p_smoke.add_argument("--custom-settings", required=True)
    p_smoke.set_defaults(func=_cmd_smoke_isolation)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
