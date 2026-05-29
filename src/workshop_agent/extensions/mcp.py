"""MCP tool loader — connects to EXTERNAL streamable-HTTP MCP servers.

We do NOT host or write an MCP server. We only connect to external servers
via URLs from mcp/mcp_servers.json.

Free, no-auth examples:
  - DeepWiki:     https://mcp.deepwiki.com/mcp
  - AWS Knowledge: https://knowledge-mcp.global.api.aws

Subprocess lifecycle for stdio MCP servers
------------------------------------------
Each call to ``load_mcp_tools`` opens ONE transient subprocess per stdio server
(via ``create_session`` inside ``MultiServerMCPClient.get_tools()``).  The MCP
SDK's ``stdio_client`` context manager owns those subprocesses: it sends EOF to
stdin, waits up to 2 s, then SIGTERM + SIGKILL via ``os.killpg``.  The session
is torn down fully before ``get_tools()`` returns, so **no orphaned subprocesses
remain after tool enumeration**.

For tool *invocations* (after agent construction), each ``tool.ainvoke()``
opens a new session, calls the tool, then closes — same clean lifecycle.

The registered ``atexit`` handler in ``_register_stdio_cleanup`` is a safety
net that force-kills any npx/uvx/node children that somehow survived, ensuring
the Python process can always exit cleanly.
"""

from __future__ import annotations

import atexit
import logging
import subprocess
from typing import Any

from workshop_agent.config.schemas import MCPServerEntry

logger = logging.getLogger(__name__)

# Patterns matching stdio MCP server child processes that must be reaped on exit.
_STDIO_CHILD_PATTERNS = [
    "@modelcontextprotocol/server-memory",
    "mcp-server-fetch",
    "@modelcontextprotocol/server-filesystem",
]
_CLEANUP_REGISTERED = False


def _register_stdio_cleanup() -> None:
    """Register a one-time atexit handler to reap orphaned stdio MCP subprocesses.

    Idempotent — safe to call multiple times; only one handler is registered.
    """
    global _CLEANUP_REGISTERED
    if _CLEANUP_REGISTERED:
        return
    _CLEANUP_REGISTERED = True
    atexit.register(_kill_orphaned_stdio_children)


def _kill_orphaned_stdio_children() -> None:
    """Send SIGTERM to any surviving stdio MCP server child processes.

    Called by atexit.  Reads ``ps`` output and kills processes whose command
    line matches known stdio MCP server patterns.  Failures are silently
    ignored — this is best-effort cleanup, not a critical path.
    """
    try:
        result = subprocess.run(
            ["ps", "aux"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        return

    import os
    import signal

    for line in result.stdout.splitlines():
        if not any(pat in line for pat in _STDIO_CHILD_PATTERNS):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        try:
            pid = int(parts[1])
            if pid == os.getpid():
                continue
            os.kill(pid, signal.SIGTERM)
            logger.debug("atexit: sent SIGTERM to orphaned MCP child pid=%d", pid)
        except (ProcessLookupError, PermissionError, ValueError):
            pass


async def load_mcp_tools(
    server_names: list[str],
    all_servers: dict[str, MCPServerEntry],
) -> list[Any]:
    """Connect to the requested MCP servers and return all discovered tools.

    Uses ``MultiServerMCPClient.get_tools()`` — creates a transient session per
    server which is closed after tool enumeration.  The returned tool objects
    carry the connection config and open a fresh session on each invocation.

    Note: ``__aenter__`` on the client was removed in langchain-mcp-adapters
    v0.1.0.  Use ``get_tools()`` directly, not ``async with client``.

    Args:
        server_names: Names of servers to connect (from user config mcp_servers list).
        all_servers: Full catalogue from mcp/mcp_servers.json.

    Returns:
        List of LangChain StructuredTool objects from all connected servers.
    """
    if not server_names:
        return []

    server_configs = _build_server_configs(server_names, all_servers)
    if not server_configs:
        return []

    _register_stdio_cleanup()
    return await _fetch_tools(server_configs)


def _build_server_configs(
    server_names: list[str],
    all_servers: dict[str, MCPServerEntry],
) -> dict[str, dict]:
    """Build the MultiServerMCPClient config dict for the requested servers.

    Args:
        server_names: Requested server names.
        all_servers: Full server catalogue.

    Returns:
        Dict suitable for MultiServerMCPClient constructor.
    """
    configs: dict[str, dict] = {}
    for name in server_names:
        entry = all_servers.get(name)
        if entry is None:
            logger.warning("MCP server '%s' not found in mcp_servers.json; skipping.", name)
            continue
        cfg = _entry_to_config(entry)
        if cfg is None:
            logger.warning("MCP server '%s' has invalid transport config; skipping.", name)
            continue
        configs[name] = cfg
        logger.info(
            "MCP server queued: %s (%s)",
            name,
            cfg.get("url") or cfg.get("command", ""),
        )
    return configs


def _entry_to_config(entry: MCPServerEntry) -> dict[str, Any] | None:
    """Translate an MCPServerEntry into a MultiServerMCPClient config block.

    Supports two transports: streamable_http (URL-based) and stdio
    (launches a local subprocess). Anything else falls back to streamable_http.

    Args:
        entry: Parsed MCP server entry.

    Returns:
        Config dict or None when required fields are missing.
    """
    transport = (entry.transport or "streamable_http").lower()
    if transport == "stdio":
        if not entry.command:
            return None
        cfg: dict[str, Any] = {
            "transport": "stdio",
            "command": entry.command,
            "args": list(entry.args),
        }
        if entry.env:
            cfg["env"] = dict(entry.env)
        return cfg

    if not entry.url:
        return None
    cfg = {"transport": transport or "streamable_http", "url": entry.url}
    if entry.headers:
        cfg["headers"] = dict(entry.headers)
    return cfg


async def _fetch_tools(server_configs: dict[str, dict]) -> list[Any]:
    """Connect to MCP servers and retrieve their tool lists.

    Args:
        server_configs: MultiServerMCPClient-compatible config dict.

    Returns:
        Combined list of tools from all servers.
    """
    from langchain_mcp_adapters.client import MultiServerMCPClient

    # Per-server isolation: one bad server (bad URL, npm 404) must not hide all the others.
    tools: list[Any] = []
    for name, cfg in server_configs.items():
        try:
            client = MultiServerMCPClient({name: cfg})
            server_tools = await client.get_tools()
            tools.extend(server_tools)
            logger.info("Loaded %d tool(s) from MCP server '%s'", len(server_tools), name)
        except Exception as exc:
            logger.warning("MCP server '%s' failed to load: %s", name, exc)
    logger.info("Loaded %d MCP tool(s) total from %d server(s)", len(tools), len(server_configs))
    return tools


def load_mcp_tools_sync(
    server_names: list[str],
    all_servers: dict[str, MCPServerEntry],
) -> list[Any]:
    """Synchronous wrapper around load_mcp_tools for non-async callers.

    When no event loop is running (plain scripts, pytest), uses
    ``asyncio.run()`` directly.  When a loop IS already running (Streamlit /
    Tornado), offloads to a dedicated daemon ``ThreadPoolExecutor`` thread
    with its own ``asyncio.run()`` so the caller's loop is not blocked and
    the inner loop can be torn down cleanly after MCP enumeration.

    Args:
        server_names: Names of servers to connect.
        all_servers: Full catalogue from mcp_servers.json.

    Returns:
        List of LangChain StructuredTool objects.
    """
    import asyncio

    try:
        asyncio.get_running_loop()
        has_running_loop = True
    except RuntimeError:
        has_running_loop = False

    try:
        if not has_running_loop:
            return asyncio.run(load_mcp_tools(server_names, all_servers))
        return _run_in_daemon_thread(server_names, all_servers)
    except Exception as exc:
        logger.error("MCP sync load failed: %s", exc)
        return []


def _run_in_daemon_thread(
    server_names: list[str],
    all_servers: dict[str, MCPServerEntry],
) -> list[Any]:
    """Run MCP tool loading in a daemon thread with a fresh event loop.

    Used when a running event loop already exists (e.g. Streamlit / Tornado).
    The executor thread is a daemon so it never blocks process exit.

    Args:
        server_names: Names of servers to connect.
        all_servers: Full catalogue from mcp_servers.json.

    Returns:
        List of LangChain StructuredTool objects.

    Raises:
        Exception: Re-raises any exception from the async task.
    """
    import asyncio
    import concurrent.futures

    def _worker() -> list[Any]:
        return asyncio.run(load_mcp_tools(server_names, all_servers))

    with concurrent.futures.ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="mcp-loader"
    ) as executor:
        future = executor.submit(_worker)
        return future.result(timeout=60)
