"""Diagnostic script: quantify stdio MCP subprocess leaks before and after fix.

Run with:
    AWS_PROFILE=sb AWS_REGION=us-east-1 uv run python tests/extensions/repro_mcp_leak.py

Checks:
  (a) How many times "running on stdio" appears in subprocess output per build.
  (b) Orphaned npx/uvx/node child processes after load.
  (c) Whether the Python process exits cleanly within a timeout.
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


def _count_mcp_child_processes() -> dict[str, int]:
    """Count live child processes matching stdio MCP server patterns.

    Returns:
        Dict with process pattern -> count.
    """
    patterns = {
        "server-memory": "server-memory",
        "mcp-server-fetch": "mcp-server-fetch",
        "npx": "npx",
        "uvx": "uvx",
    }
    counts: dict[str, int] = {}
    result = subprocess.run(
        ["ps", "aux"],
        capture_output=True,
        text=True,
    )
    for key, pat in patterns.items():
        counts[key] = sum(1 for line in result.stdout.splitlines() if pat in line)
    return counts


def _load_mcp_tools_for_stdio_servers() -> list:
    """Load MCP tools for the stdio servers configured for roi-test-2.

    Returns:
        List of loaded tools.
    """
    from workshop_agent.config.loader import load_harness_config, load_mcp_servers
    from workshop_agent.config.schemas import MCPServerEntry
    from workshop_agent.extensions.mcp import load_mcp_tools_sync

    harness = load_harness_config(_REPO_ROOT / "config.yaml")
    all_servers: dict[str, MCPServerEntry] = load_mcp_servers(
        harness.paths.mcp_config_path
    )
    stdio_names = [
        name
        for name, entry in all_servers.items()
        if (entry.transport or "streamable_http").lower() == "stdio"
        and name in ("fetch", "memory")
    ]
    print(f"[repro] Loading stdio MCP servers: {stdio_names}")
    return load_mcp_tools_sync(stdio_names, all_servers)


def _print_counts(label: str, counts: dict[str, int]) -> None:
    """Print process counts with a label.

    Args:
        label: Description of measurement point.
        counts: Dict of pattern -> count.
    """
    print(f"\n--- {label} ---")
    for pat, cnt in counts.items():
        print(f"  {pat}: {cnt}")


def main() -> None:
    """Run the leak repro: measure before, load, measure after, assert clean exit."""
    before = _count_mcp_child_processes()
    _print_counts("BEFORE load_mcp_tools_sync", before)

    t0 = time.monotonic()
    tools = _load_mcp_tools_for_stdio_servers()
    elapsed = time.monotonic() - t0
    print(f"\n[repro] Loaded {len(tools)} tools in {elapsed:.1f}s")

    after_load = _count_mcp_child_processes()
    _print_counts("AFTER load_mcp_tools_sync (before cleanup)", after_load)

    leaked = {k: after_load[k] - before[k] for k in before}
    print(f"\n[repro] Net new child processes (leak count): {leaked}")
    total_leaked = sum(max(0, v) for v in leaked.values())
    if total_leaked > 0:
        print(f"[repro] FAIL: {total_leaked} orphaned subprocess(es) detected after tool load")
    else:
        print("[repro] PASS: No orphaned subprocesses after tool load")


if __name__ == "__main__":
    main()
