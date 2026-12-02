"""Cross-platform fast-track pre-commit runner for Expedition33_RPC.

Delegates directly to tools/run_matrix.py --tier fast.
"""

from __future__ import annotations

import sys

from tools.run_matrix import run_tier


def main() -> int:
    """Run fast-tier pre-commit gate checks."""
    return run_tier("fast")


if __name__ == "__main__":
    sys.exit(main())
