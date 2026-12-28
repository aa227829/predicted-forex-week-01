"""Sandbox entrypoint for predicted-forex-week-01 (Python 3.13, stdlib only).

The grader runs this file twice, offline, in a network-isolated container and
checks that both runs write byte-identical /output/PREDICTED.json. All it does
is copy the bind receipt from the repository root into /output. The live
trading bot (bot.py) runs outside the sandbox on the entrant's own machine and
is not executed here; it never runs in the grader.
"""

from __future__ import annotations

import shutil
from pathlib import Path

BOT_DIR = Path("/bot")
OUT_DIR = Path("/output")


def main() -> int:
    src = BOT_DIR / "PREDICTED.json"
    dst = OUT_DIR / "PREDICTED.json"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
