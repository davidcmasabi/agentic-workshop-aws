"""Diagnostic: how many stdio subprocess spawns happen for N agent builds.

Simulates what happens when _get_agent is called multiple times (e.g. Streamlit
multi-run on startup, model switch, mode switch).

Run with:
    AWS_PROFILE=sb AWS_REGION=us-east-1 uv run python tests/extensions/repro_multi_build.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "src"))

os.environ.setdefault("AWS_PROFILE", "sb")
os.environ.setdefault("AWS_REGION", "us-east-1")


def _count_procs(patterns: list[str]) -> dict[str, int]:
    """Count live processes matching each pattern in ps aux output.

    Args:
        patterns: Patterns to match.

    Returns:
        Dict of pattern -> count.
    """
    result = subprocess.run(["ps", "aux"], capture_output=True, text=True)
    return {p: sum(1 for line in result.stdout.splitlines() if p in line) for p in patterns}


PATTERNS = ["server-memory", "mcp-server-fetch", "npx", "uvx"]
SPAWN_MSGS: list[str] = []


def _mock_print(msg: str) -> None:
    """Capture and record stdout messages for counting server announcements.

    Args:
        msg: The message being printed.
    """
    if "running on stdio" in msg.lower() or "knowledge graph" in msg.lower():
        SPAWN_MSGS.append(msg)
    print(msg)


def _build_agent_once() -> object:
    """Build a WorkshopAgent from env, mimicking what Streamlit _get_agent does.

    Returns:
        WorkshopAgent instance.
    """
    from workshop_agent import WorkshopAgent

    return WorkshopAgent.from_env(model_override=None)


def main() -> None:
    """Run N simulated agent builds and count server spawns and process leaks."""
    n_builds = 2
    before = _count_procs(PATTERNS)
    print(f"Before any builds: {before}")

    spawns_per_build: list[int] = []
    for i in range(n_builds):
        msgs_before = len(SPAWN_MSGS)
        t0 = time.monotonic()
        _build_agent_once()
        elapsed = time.monotonic() - t0
        spawns = len(SPAWN_MSGS) - msgs_before
        spawns_per_build.append(spawns)
        after = _count_procs(PATTERNS)
        print(f"\nBuild {i + 1}/{n_builds}: took {elapsed:.1f}s, stdio spawns logged (from stdout): {spawns}")
        print(f"  Orphaned procs after build: {after}")

    print(f"\nSpawns per build (from stdout messages): {spawns_per_build}")
    final = _count_procs(PATTERNS)
    total_leaked = sum(final[p] - before[p] for p in PATTERNS if final[p] > before[p])
    print(f"\nTotal orphaned processes after {n_builds} builds: {total_leaked}")
    if total_leaked == 0:
        print("PASS: No process leaks from multiple agent builds")
    else:
        print(f"FAIL: {total_leaked} orphaned processes remain")


if __name__ == "__main__":
    main()
