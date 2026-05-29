"""Unit tests for src/workshop_agent/extensions/mcp.py.

Tests cover:
- _register_stdio_cleanup: registers atexit exactly once.
- _kill_orphaned_stdio_children: only kills matched PIDs.
- load_mcp_tools: delegates to _fetch_tools and registers cleanup.
- load_mcp_tools_sync: uses asyncio.run() when no loop, ThreadPoolExecutor otherwise.
- _run_in_daemon_thread: returns tools from the inner worker.
- _build_server_configs / _entry_to_config: config translation.

Run standalone:
    AWS_PROFILE=sb AWS_REGION=us-east-1 uv run python -m pytest tests/extensions/test_mcp.py -q
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "src"))

import workshop_agent.extensions.mcp as mcp_mod
from workshop_agent.config.schemas import MCPServerEntry


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_entry(
    transport: str = "streamable_http",
    url: str = "https://example.com/mcp",
    command: str = "",
    args: list[str] | None = None,
    env: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> MCPServerEntry:
    """Create a minimal MCPServerEntry for testing.

    Args:
        transport: Transport type string.
        url: Server URL (http transports); empty string for stdio.
        command: Executable (stdio transport); empty string for http.
        args: CLI args (stdio transport).
        env: Environment variables (stdio transport).
        headers: HTTP headers (http transport).

    Returns:
        MCPServerEntry instance.
    """
    return MCPServerEntry(
        transport=transport,
        url=url,
        command=command,
        args=args or [],
        env=env or {},
        headers=headers or {},
    )


# ---------------------------------------------------------------------------
# _register_stdio_cleanup
# ---------------------------------------------------------------------------


def test_register_stdio_cleanup_idempotent() -> None:
    """_register_stdio_cleanup must register the atexit handler exactly once."""
    mcp_mod._CLEANUP_REGISTERED = False
    registered: list[tuple] = []

    with patch("atexit.register", side_effect=lambda *a, **kw: registered.append((a, kw))):
        mcp_mod._register_stdio_cleanup()
        mcp_mod._register_stdio_cleanup()
        mcp_mod._register_stdio_cleanup()

    assert len(registered) == 1, "atexit.register called more than once"
    assert registered[0][0][0] is mcp_mod._kill_orphaned_stdio_children

    mcp_mod._CLEANUP_REGISTERED = False


# ---------------------------------------------------------------------------
# _kill_orphaned_stdio_children
# ---------------------------------------------------------------------------


def test_kill_orphaned_children_sends_sigterm_to_matched(monkeypatch: pytest.MonkeyPatch) -> None:
    """_kill_orphaned_stdio_children sends SIGTERM to matched PIDs, not others."""
    ps_output = (
        "user 1234  0.0 npx @modelcontextprotocol/server-memory --stdio\n"
        "user 5678  0.0 python some_other_process.py\n"
    )
    killed: list[tuple[int, int]] = []

    import os
    import signal

    monkeypatch.setattr(
        "subprocess.run",
        lambda *a, **kw: MagicMock(stdout=ps_output, returncode=0),
    )
    monkeypatch.setattr(os, "getpid", lambda: 9999)
    monkeypatch.setattr(os, "kill", lambda pid, sig: killed.append((pid, sig)))

    mcp_mod._kill_orphaned_stdio_children()

    assert len(killed) == 1
    pid, sig = killed[0]
    assert pid == 1234
    assert sig == signal.SIGTERM


def test_kill_orphaned_children_skips_own_pid(monkeypatch: pytest.MonkeyPatch) -> None:
    """_kill_orphaned_stdio_children must not kill its own process."""
    own_pid = 1234
    ps_output = f"user {own_pid}  0.0 npx @modelcontextprotocol/server-memory --stdio\n"
    killed: list = []

    import os

    monkeypatch.setattr(
        "subprocess.run",
        lambda *a, **kw: MagicMock(stdout=ps_output, returncode=0),
    )
    monkeypatch.setattr(os, "getpid", lambda: own_pid)
    monkeypatch.setattr(os, "kill", lambda pid, sig: killed.append((pid, sig)))

    mcp_mod._kill_orphaned_stdio_children()

    assert killed == [], "Must not kill own PID"


# ---------------------------------------------------------------------------
# _entry_to_config
# ---------------------------------------------------------------------------


def test_entry_to_config_http() -> None:
    """_entry_to_config translates an http entry correctly."""
    entry = _make_entry(transport="streamable_http", url="https://mcp.example.com/mcp")
    cfg = mcp_mod._entry_to_config(entry)
    assert cfg is not None
    assert cfg["transport"] == "streamable_http"
    assert cfg["url"] == "https://mcp.example.com/mcp"


def test_entry_to_config_stdio() -> None:
    """_entry_to_config translates a stdio entry correctly."""
    entry = _make_entry(
        transport="stdio",
        url="",
        command="npx",
        args=["-y", "@modelcontextprotocol/server-memory"],
    )
    cfg = mcp_mod._entry_to_config(entry)
    assert cfg is not None
    assert cfg["transport"] == "stdio"
    assert cfg["command"] == "npx"
    assert cfg["args"] == ["-y", "@modelcontextprotocol/server-memory"]


def test_entry_to_config_stdio_missing_command() -> None:
    """_entry_to_config returns None for stdio with empty command string."""
    entry = _make_entry(transport="stdio", url="", command="")
    assert mcp_mod._entry_to_config(entry) is None


def test_entry_to_config_http_missing_url() -> None:
    """_entry_to_config returns None for http with empty url string."""
    entry = _make_entry(transport="streamable_http", url="", command="")
    assert mcp_mod._entry_to_config(entry) is None


# ---------------------------------------------------------------------------
# _build_server_configs
# ---------------------------------------------------------------------------


def test_build_server_configs_skips_unknown() -> None:
    """_build_server_configs warns and skips servers not in the catalogue."""
    entry = _make_entry(url="https://ok.example.com/mcp")
    configs = mcp_mod._build_server_configs(
        ["known", "unknown"],
        {"known": entry},
    )
    assert "known" in configs
    assert "unknown" not in configs


# ---------------------------------------------------------------------------
# load_mcp_tools (async, run via asyncio.run)
# ---------------------------------------------------------------------------


def test_load_mcp_tools_registers_cleanup() -> None:
    """load_mcp_tools registers the atexit cleanup when servers are present."""
    mcp_mod._CLEANUP_REGISTERED = False

    entry = _make_entry(url="https://mcp.example.com/mcp")
    fake_tools = [MagicMock(name="tool_a")]

    async def _run() -> list:
        with (
            patch.object(mcp_mod, "_fetch_tools", new=AsyncMock(return_value=fake_tools)),
            patch("atexit.register") as mock_reg,
        ):
            result = await mcp_mod.load_mcp_tools(["srv"], {"srv": entry})
            assert mock_reg.call_count == 1
        return result

    result = asyncio.run(_run())
    assert result == fake_tools
    mcp_mod._CLEANUP_REGISTERED = False


def test_load_mcp_tools_empty_names_returns_empty() -> None:
    """load_mcp_tools returns [] when server_names is empty."""
    result = asyncio.run(mcp_mod.load_mcp_tools([], {}))
    assert result == []


# ---------------------------------------------------------------------------
# load_mcp_tools_sync
# ---------------------------------------------------------------------------


def test_load_mcp_tools_sync_no_loop() -> None:
    """load_mcp_tools_sync uses asyncio.run() when no loop is running."""
    fake_tools = [MagicMock()]

    async def _fake_load(*_a: object, **_kw: object) -> list:
        return fake_tools

    with patch.object(mcp_mod, "load_mcp_tools", side_effect=_fake_load):
        result = mcp_mod.load_mcp_tools_sync(["srv"], {"srv": _make_entry()})

    assert result == fake_tools


def test_load_mcp_tools_sync_with_running_loop() -> None:
    """load_mcp_tools_sync uses daemon thread when a loop is already running."""
    fake_tools = [MagicMock()]

    results: list = []

    async def _runner() -> None:
        with patch.object(mcp_mod, "_run_in_daemon_thread", return_value=fake_tools) as mock_t:
            result = mcp_mod.load_mcp_tools_sync(["srv"], {"srv": _make_entry()})
            results.append(result)
            results.append(mock_t.call_count)

    asyncio.run(_runner())
    assert results[0] == fake_tools
    assert results[1] == 1, "_run_in_daemon_thread was not called"


def test_load_mcp_tools_sync_returns_empty_on_error() -> None:
    """load_mcp_tools_sync catches exceptions and returns empty list."""
    async def _bad(*_a: object, **_kw: object) -> list:
        raise RuntimeError("connection refused")

    with patch.object(mcp_mod, "load_mcp_tools", side_effect=_bad):
        result = mcp_mod.load_mcp_tools_sync(["srv"], {"srv": _make_entry()})

    assert result == []


# ---------------------------------------------------------------------------
# _run_in_daemon_thread
# ---------------------------------------------------------------------------


def test_run_in_daemon_thread_returns_tools() -> None:
    """_run_in_daemon_thread returns the list produced by load_mcp_tools."""
    fake_tools = [MagicMock(), MagicMock()]

    async def _fake_load(*_a: object, **_kw: object) -> list:
        return fake_tools

    with patch.object(mcp_mod, "load_mcp_tools", side_effect=_fake_load):
        result = mcp_mod._run_in_daemon_thread(["srv"], {"srv": _make_entry()})

    assert result == fake_tools
