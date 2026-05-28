"""MCP tool loader — connects to EXTERNAL streamable-HTTP MCP servers.

We do NOT host or write an MCP server. We only connect to external servers
via URLs from mcp/mcp_servers.json.

Free, no-auth examples:
  - DeepWiki:     https://mcp.deepwiki.com/mcp
  - AWS Knowledge: https://knowledge-mcp.global.api.aws
"""

from __future__ import annotations

import logging
from typing import Any

from workshop_agent.config.schemas import MCPServerEntry

logger = logging.getLogger(__name__)


async def load_mcp_tools(
    server_names: list[str],
    all_servers: dict[str, MCPServerEntry],
) -> list[Any]:
    """Connect to the requested MCP servers and return all discovered tools.

    Uses MultiServerMCPClient.get_tools() — creates a fresh session per call
    which is correct for agent startup where tools are loaded once.

    Note: __aenter__ on the client was removed in langchain-mcp-adapters v0.1.0.
    Use get_tools() directly, not `async with client`.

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

    Args:
        server_names: Names of servers to connect.
        all_servers: Full catalogue from mcp_servers.json.

    Returns:
        List of LangChain StructuredTool objects.
    """
    import asyncio

    coro_factory = lambda: load_mcp_tools(server_names, all_servers)

    try:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro_factory())

        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(lambda: asyncio.run(coro_factory()))
            return future.result(timeout=30)
    except Exception as exc:
        logger.error("MCP sync load failed: %s", exc)
        return []
