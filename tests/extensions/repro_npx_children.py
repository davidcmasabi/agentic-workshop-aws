"""Diagnostic: check whether npx leaves child node processes after MCP session closes.

The `stdio_client` uses `start_new_session=True` and `_terminate_process_tree`
(via `os.killpg`). But `npx` spawns `node` as a child. If `npx` exits but
the node subprocess is in a different process group, `killpg` won't reach it.

Run with:
    AWS_PROFILE=sb AWS_REGION=us-east-1 uv run python tests/extensions/repro_npx_children.py
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "src"))

os.environ.setdefault("AWS_PROFILE", "sb")
os.environ.setdefault("AWS_REGION", "us-east-1")


def _count_node_procs() -> int:
    """Count node/npx/uvx processes currently running.

    Returns:
        Total count of matching processes.
    """
    result = subprocess.run(["ps", "aux"], capture_output=True, text=True)
    return sum(
        1
        for line in result.stdout.splitlines()
        if any(p in line for p in ["server-memory", "npx", "uvx", "mcp-server-fetch"])
        and "repro" not in line
        and "grep" not in line
    )


async def _run_single_session() -> None:
    """Open a stdio MCP session for memory server and close it cleanly."""
    from langchain_mcp_adapters.sessions import create_session
    from mcp import ClientSession

    cfg = {
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-memory"],
    }

    print(f"[session] Before open: {_count_node_procs()} matching procs")
    async with create_session(cfg) as session:
        await session.initialize()
        result = await session.list_tools()
        print(f"[session] Tools listed: {len(result.tools)}")
        print(f"[session] During session: {_count_node_procs()} matching procs")

    await asyncio.sleep(0.5)
    after = _count_node_procs()
    print(f"[session] After close: {after} matching procs")
    if after > 0:
        print(f"[session] FAIL: {after} orphaned node/npx process(es) remain after session close")
    else:
        print("[session] PASS: No orphaned processes after session close")


def main() -> None:
    """Entry point."""
    baseline = _count_node_procs()
    print(f"Baseline before test: {baseline} matching procs")
    asyncio.run(_run_single_session())
    final = _count_node_procs()
    print(f"\nFinal after test: {final} matching procs (baseline was {baseline})")
    if final > baseline:
        print(f"FAIL: net {final - baseline} orphaned process(es) remaining")
    else:
        print("PASS: clean exit confirmed")


if __name__ == "__main__":
    main()
