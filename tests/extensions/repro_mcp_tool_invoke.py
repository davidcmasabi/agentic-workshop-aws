"""Diagnostic: measure orphaned processes after invoking a stdio MCP tool.

Each tool invocation via convert_mcp_tool_to_langchain_tool (session=None, connection=cfg)
spawns a NEW stdio subprocess via `async with create_session(connection)`. Verify it
is properly reaped after the call.

Run with:
    AWS_PROFILE=sb AWS_REGION=us-east-1 uv run python tests/extensions/repro_mcp_tool_invoke.py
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


def _count_procs(patterns: list[str]) -> dict[str, int]:
    """Count live processes matching each pattern.

    Args:
        patterns: List of string patterns to search for in `ps aux` output.

    Returns:
        Dict mapping pattern to count.
    """
    result = subprocess.run(["ps", "aux"], capture_output=True, text=True)
    return {p: sum(1 for line in result.stdout.splitlines() if p in line) for p in patterns}


PATTERNS = ["server-memory", "mcp-server-fetch", "npx", "uvx"]


def _print_counts(label: str, counts: dict[str, int]) -> None:
    """Print labelled process counts.

    Args:
        label: Description.
        counts: Pattern -> count dict.
    """
    print(f"\n--- {label} ---")
    for p, c in counts.items():
        print(f"  {p}: {c}")


async def _run_tool_invocation() -> None:
    """Load stdio MCP tools and call one tool, then measure process leaks."""
    from workshop_agent.config.loader import load_harness_config, load_mcp_servers
    from workshop_agent.extensions.mcp import load_mcp_tools

    harness = load_harness_config(_REPO_ROOT / "config.yaml")
    all_servers = load_mcp_servers(harness.paths.mcp_config_path)

    before = _count_procs(PATTERNS)
    _print_counts("BEFORE tool load", before)

    tools = await load_mcp_tools(["memory"], all_servers)
    after_load = _count_procs(PATTERNS)
    _print_counts("AFTER tool load (before invoke)", after_load)
    print(f"[repro] Loaded {len(tools)} memory tools")

    memory_tool = next((t for t in tools if "create" in t.name.lower() or "store" in t.name.lower()), None)
    if memory_tool is None:
        memory_tool = tools[0] if tools else None

    if memory_tool is None:
        print("[repro] No memory tool found; skipping invoke test")
        return

    print(f"[repro] Invoking tool: {memory_tool.name}")
    before_invoke = _count_procs(PATTERNS)

    try:
        await memory_tool.ainvoke({"name": "test_entity", "entityType": "test"})
    except Exception as exc:
        print(f"[repro] Tool invocation result (exception acceptable): {exc}")

    time.sleep(0.5)
    after_invoke = _count_procs(PATTERNS)
    _print_counts("AFTER tool invocation", after_invoke)

    leaked_invoke = {k: after_invoke[k] - before_invoke[k] for k in PATTERNS}
    print(f"\n[repro] Net new procs from tool invocation: {leaked_invoke}")
    total = sum(max(0, v) for v in leaked_invoke.values())
    if total > 0:
        print(f"[repro] FAIL: {total} orphaned process(es) from tool invocation")
    else:
        print("[repro] PASS: Tool invocation left no orphaned processes")


def main() -> None:
    """Entry point."""
    asyncio.run(_run_tool_invocation())


if __name__ == "__main__":
    main()
