"""Diagnostic: check whether asyncio.run() with anyio stdio_client leaves daemon threads.

When load_mcp_tools_sync uses ThreadPoolExecutor + asyncio.run(), anyio's
task group internally may start threads that survive the asyncio.run() return.
Non-daemon threads block process exit.

Run with:
    AWS_PROFILE=sb AWS_REGION=us-east-1 uv run python tests/extensions/repro_thread_leak.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "src"))

os.environ.setdefault("AWS_PROFILE", "sb")
os.environ.setdefault("AWS_REGION", "us-east-1")


def _thread_snapshot() -> dict[str, int]:
    """Snapshot current live threads grouped by daemon status.

    Returns:
        Dict with 'daemon' and 'non_daemon' counts.
    """
    all_threads = threading.enumerate()
    return {
        "total": len(all_threads),
        "daemon": sum(1 for t in all_threads if t.daemon),
        "non_daemon": sum(1 for t in all_threads if not t.daemon),
        "names": [t.name for t in all_threads if not t.daemon],
    }


def _simulate_streamlit_sync_load() -> None:
    """Simulate what happens in load_mcp_tools_sync when called from Streamlit.

    Streamlit runs scripts in its own thread that already has a running event
    loop managed by the framework. So load_mcp_tools_sync falls through to
    the ThreadPoolExecutor + asyncio.run() branch.
    """
    import concurrent.futures

    from workshop_agent.config.loader import load_harness_config, load_mcp_servers
    from workshop_agent.extensions.mcp import load_mcp_tools

    harness = load_harness_config(_REPO_ROOT / "config.yaml")
    all_servers = load_mcp_servers(harness.paths.mcp_config_path)

    def _run_in_thread() -> list:
        """Run load_mcp_tools in a new event loop (mirrors ThreadPoolExecutor branch)."""
        return asyncio.run(load_mcp_tools(["memory"], all_servers))

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(_run_in_thread)
        result = future.result(timeout=30)

    return result


def main() -> None:
    """Run the thread-leak diagnostic."""
    before = _thread_snapshot()
    print(f"Before: {before}")

    tools = _simulate_streamlit_sync_load()
    print(f"Loaded {len(tools)} tools")

    time.sleep(0.5)
    after = _thread_snapshot()
    print(f"After: {after}")

    new_non_daemon = after["non_daemon"] - before["non_daemon"]
    new_total = after["total"] - before["total"]

    print(f"\nNew threads total: {new_total}")
    print(f"New non-daemon threads (BLOCKS EXIT): {new_non_daemon}")
    print(f"Non-daemon thread names after: {after['names']}")

    if new_non_daemon > 0:
        print(f"FAIL: {new_non_daemon} non-daemon thread(s) leaked — these will block process exit")
        print("This is the source of the Ctrl-C hang!")
    else:
        print("PASS: No non-daemon thread leaks from ThreadPoolExecutor + asyncio.run()")


if __name__ == "__main__":
    main()
