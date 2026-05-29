"""Diagnostic: measure time to exit after SIGINT with agent loaded.

Launches a subprocess that builds the agent, then sends SIGINT and measures
how long until the process exits. >5s = hang.

Run with:
    AWS_PROFILE=sb AWS_REGION=us-east-1 uv run python tests/extensions/repro_sigint_hang.py
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]

_CHILD_SCRIPT = """\
import sys
sys.path.insert(0, "{src}")
import os, signal, time, asyncio
os.environ["AWS_PROFILE"] = "sb"
os.environ["AWS_REGION"] = "us-east-1"

from workshop_agent import WorkshopAgent
agent = WorkshopAgent.from_env()
print("[child] agent ready, signalling parent", flush=True)

# Keep running so parent can send SIGINT
try:
    time.sleep(60)
except KeyboardInterrupt:
    print("[child] caught SIGINT, exiting", flush=True)
""".format(
    src=str(_REPO_ROOT / "src"),
)


def main() -> None:
    """Test how long after SIGINT the child takes to exit."""
    python = sys.executable
    env = os.environ.copy()
    env["AWS_PROFILE"] = "sb"
    env["AWS_REGION"] = "us-east-1"

    proc = subprocess.Popen(
        [python, "-c", _CHILD_SCRIPT],
        env=env,
        cwd=str(_REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    print("[parent] Waiting for child to signal ready...")
    ready = False
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if not line:
            break
        print(f"[child-stdout] {line.strip()}")
        if "agent ready" in line:
            ready = True
            break

    if not ready:
        print("[parent] FAIL: child did not signal ready in time")
        proc.kill()
        return

    print("[parent] Sending SIGINT to child...")
    t_signal = time.monotonic()
    proc.send_signal(signal.SIGINT)

    try:
        proc.wait(timeout=15)
        elapsed = time.monotonic() - t_signal
        print(f"[parent] Child exited in {elapsed:.2f}s (returncode={proc.returncode})")
        if elapsed > 5.0:
            print(f"[parent] FAIL: exit took {elapsed:.1f}s — Ctrl-C hang confirmed")
        elif elapsed > 2.0:
            print(f"[parent] WARN: exit took {elapsed:.1f}s — slow but not hung")
        else:
            print(f"[parent] PASS: clean exit in {elapsed:.2f}s")
    except subprocess.TimeoutExpired:
        elapsed = time.monotonic() - t_signal
        print(f"[parent] FAIL: child HUNG after {elapsed:.0f}s — sending SIGKILL")
        proc.kill()
        proc.wait()


if __name__ == "__main__":
    main()
