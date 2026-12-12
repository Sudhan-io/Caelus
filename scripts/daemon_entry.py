"""Dedicated entry point for the packaged caelus-daemon.exe sidecar."""

from __future__ import annotations

import asyncio
import sys


def main() -> int:
    from caelus.cli import handle_daemon_command

    subargs = ["start", *sys.argv[1:]]
    return asyncio.run(handle_daemon_command(subargs))


if __name__ == "__main__":
    raise SystemExit(main())
