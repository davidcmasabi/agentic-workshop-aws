"""Diagnostic: simulate Streamlit's actual threading model to find the hang.

Streamlit runs scripts in a non-main thread (ScriptRunner). That thread may
have a running asyncio event loop. load_mcp_tools_sync detects the running loop
and falls to the ThreadPoolExecutor+asyncio.run() branch. The WorkshopAgent
then holds tool objects (closures with connection configs). Each tool call
re-opens a new stdio session. Check for thread or process leaks in this model.

Run with:
    AWS_PROFILE=sb AWS_REGION=us-east-1 uv run python tests/extensions/repro_streamlit_thread_model.py
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "src"))

os.environ.setdefault("AWS_PROFILE", "sb")
os.environ.setdefault("AWS_REGION", "us-east-1")


def _procs() -> int:
    """Count server-memory/npx/uvx/mcp-server-fetch processes.

    Returns:
        Count of matching processes.
    """
    result = subprocess.run(["ps", "aux"], capture_output=True, text=True)
    return sum(
        1
        for line in result.stdout.splitlines()
        if any(p in line for p in ["server-memory", "mcp-server-fetch", "npx", "uvx"])
        and "repro" not in line
    )


def _non_daemon_thread_count() -> int:
    """Count non-daemon threads (these block process exit).

    Returns:
        Count of non-daemon threads.
    """
    return sum(1 for t in threading.enumerate() if not t.daemon)


results: dict = {}


def _simulate_streamlit_script_runner() -> None:
    """Run what Streamlit's ScriptRunner thread does: loop + agent build + tool call."""

    async def _inner_loop() -> None:
        """Inner async loop simulating Streamlit's own event loop."""
        from workshop_agent import WorkshopAgent

        print("[script_runner] Building agent (simulating _get_agent)...")
        agent = await asyncio.get_event_loop().run_in_executor(
            None, lambda: WorkshopAgent.from_env(model_override=None)
        )
        print(f"[script_runner] Agent built. Procs: {_procs()}")
        results["after_build_procs"] = _procs()
        results["after_build_threads"] = _non_daemon_thread_count()

    asyncio.run(_inner_loop())


def main() -> None:
    """Run the full simulation in a background thread (like Streamlit does)."""
    baseline_procs = _procs()
    baseline_threads = _non_daemon_thread_count()
    print(f"Baseline: procs={baseline_procs}, non_daemon_threads={baseline_threads}")

    t = threading.Thread(target=_simulate_streamlit_script_runner, daemon=False)
    t.start()
    t.join(timeout=60)

    if t.is_alive():
        print("FAIL: ScriptRunner thread is still alive — build is hanging!")
        return

    time.sleep(1.0)

    final_procs = _procs()
    final_threads = _non_daemon_thread_count()
    after_build_procs = results.get("after_build_procs", "N/A")
    after_build_threads = results.get("after_build_threads", "N/A")

    print(f"After build (before thread exit): procs={after_build_procs}, threads={after_build_threads}")
    print(f"Final: procs={final_procs}, non_daemon_threads={final_threads}")

    leaked_procs = max(0, final_procs - baseline_procs)
    leaked_threads = max(0, final_threads - baseline_threads)
    print(f"\nLeaked procs: {leaked_procs}")
    print(f"Leaked non-daemon threads: {leaked_threads}")

    if leaked_procs > 0 or leaked_threads > 0:
        print("FAIL: leaks detected — these will cause Ctrl-C hang")
    else:
        print("PASS: no leaks")


if __name__ == "__main__":
    main()
