"""Diagnostic: does the Python process hang on exit after building an agent?

Spawns a subprocess that builds the agent and measures exit time.
Anything >3s is a hang.

Run with:
    AWS_PROFILE=sb AWS_REGION=us-east-1 uv run python tests/extensions/repro_exit_hang.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]


_CHILD_SCRIPT = """\
import sys
sys.path.insert(0, "{src}")
import os
os.environ["AWS_PROFILE"] = "sb"
os.environ["AWS_REGION"] = "us-east-1"
from workshop_agent import WorkshopAgent
agent = WorkshopAgent.from_env()
print("[child] agent built OK")
print("[child] exiting cleanly")
""".format(
    src=str(_REPO_ROOT / "src"),
)


def main() -> None:
    """Run a child process that builds the agent and measure exit time."""
    python = sys.executable
    env = os.environ.copy()
    env["AWS_PROFILE"] = "sb"
    env["AWS_REGION"] = "us-east-1"

    print("[parent] Launching child process to build agent...")
    t0 = time.monotonic()
    result = subprocess.run(
        [python, "-c", _CHILD_SCRIPT],
        capture_output=False,
        timeout=60,
        env=env,
        cwd=str(_REPO_ROOT),
    )
    elapsed = time.monotonic() - t0
    print(f"[parent] Child exited in {elapsed:.2f}s with code {result.returncode}")

    if elapsed > 5.0:
        print(f"[parent] FAIL: process took {elapsed:.1f}s to exit — likely hung")
    elif elapsed > 3.0:
        print(f"[parent] WARN: process took {elapsed:.1f}s — slower than expected but not hung")
    else:
        print(f"[parent] PASS: clean exit in {elapsed:.2f}s")


if __name__ == "__main__":
    main()
