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
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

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


# ---------------------------------------------------------------------------
# _wrap_tool_resilient / _make_error_response
#
# All tests below use REAL StructuredTool instances (Pydantic v2 models) to
# guard against the regression: "StructuredTool object has no field 'ainvoke'"
# which occurs when code tries to assign to bound methods rather than the
# declared `func`/`coroutine` Pydantic fields.
# ---------------------------------------------------------------------------


def _make_async_structured_tool(name: str, coroutine_fn: Any) -> Any:
    """Build a StructuredTool with an async coroutine and no sync func.

    This mirrors what langchain-mcp-adapters returns in practice — async-only
    tools where ``func`` is None and ``coroutine`` is set.

    Args:
        name: Tool name.
        coroutine_fn: The async callable to use as the coroutine.

    Returns:
        A real StructuredTool instance.
    """
    from langchain_core.tools import StructuredTool

    return StructuredTool.from_function(
        coroutine=coroutine_fn,
        func=None,
        name=name,
        description=f"{name} tool",
    )


def _make_sync_structured_tool(name: str, func_fn: Any) -> Any:
    """Build a StructuredTool with a sync func and no async coroutine.

    Args:
        name: Tool name.
        func_fn: The sync callable to use as the func.

    Returns:
        A real StructuredTool instance.
    """
    from langchain_core.tools import StructuredTool

    return StructuredTool.from_function(
        func=func_fn,
        name=name,
        description=f"{name} tool",
    )


def test_wrap_tool_resilient_does_not_raise_on_structured_tool() -> None:
    """_wrap_tool_resilient must NOT raise ValueError on a real StructuredTool.

    This is the primary regression guard: the old code did ``tool.ainvoke = ...``
    which raises ``ValueError: "StructuredTool" object has no field 'ainvoke'``
    because StructuredTool is a Pydantic v2 model and ainvoke is a method.
    """

    async def _coro(**kwargs: Any) -> str:
        return "result"

    tool = _make_async_structured_tool("memory", _coro)
    try:
        wrapped = mcp_mod._wrap_tool_resilient(tool)
    except Exception as exc:
        pytest.fail(f"_wrap_tool_resilient raised on StructuredTool: {exc}")

    assert wrapped is tool, "Must return the same tool object"


def test_wrap_tool_resilient_coroutine_error_returns_string() -> None:
    """Wrapped async StructuredTool returns error string instead of raising.

    Validates the core resilience contract: a tool whose underlying coroutine
    raises must return ``"<name> failed: <reason>"`` via ainvoke, not propagate.
    """

    async def _failing_coro(**kwargs: Any) -> str:
        raise RuntimeError("subprocess crashed")

    tool = _make_async_structured_tool("fetch", _failing_coro)
    mcp_mod._wrap_tool_resilient(tool)

    result = asyncio.run(tool.ainvoke({}))

    assert isinstance(result, str), "Expected error string, not an exception"
    assert "fetch" in result
    assert "subprocess crashed" in result


def test_wrap_tool_resilient_coroutine_success_passes_through() -> None:
    """Wrapped async StructuredTool returns the normal result unchanged on success."""

    async def _ok_coro(**kwargs: Any) -> str:
        return "real content"

    tool = _make_async_structured_tool("fetch", _ok_coro)
    mcp_mod._wrap_tool_resilient(tool)

    result = asyncio.run(tool.ainvoke({}))

    assert result == "real content"


def test_wrap_tool_resilient_func_error_returns_string() -> None:
    """Wrapped sync StructuredTool returns error string instead of raising.

    Validates that the sync ``func`` path also catches exceptions and returns
    an error string via invoke, not a raised exception.
    """

    def _failing_func(**kwargs: Any) -> str:
        raise ConnectionError("transport broken")

    tool = _make_sync_structured_tool("searcher", _failing_func)
    mcp_mod._wrap_tool_resilient(tool)

    result = tool.invoke({})

    assert isinstance(result, str), "Expected error string, not an exception"
    assert "searcher" in result
    assert "transport broken" in result


def test_wrap_tool_resilient_func_success_passes_through() -> None:
    """Wrapped sync StructuredTool returns the normal result unchanged on success."""

    def _ok_func(**kwargs: Any) -> str:
        return "sync result"

    tool = _make_sync_structured_tool("searcher", _ok_func)
    mcp_mod._wrap_tool_resilient(tool)

    result = tool.invoke({})

    assert result == "sync result"


def test_wrap_tool_resilient_preserves_name_and_schema() -> None:
    """Wrapping must not change tool.name or tool.args_schema on StructuredTool."""

    async def _coro(**kwargs: Any) -> str:
        return "x"

    tool = _make_async_structured_tool("my_tool", _coro)
    original_schema = tool.args_schema

    mcp_mod._wrap_tool_resilient(tool)

    assert tool.name == "my_tool"
    assert tool.args_schema is original_schema


def test_wrap_tool_resilient_async_only_tool_skips_func() -> None:
    """Wrapping an async-only tool (func=None) does not raise on func wrapping."""

    async def _coro(**kwargs: Any) -> str:
        return "ok"

    tool = _make_async_structured_tool("async_only", _coro)
    assert tool.func is None

    mcp_mod._wrap_tool_resilient(tool)

    assert tool.func is None, "func should remain None for async-only tools"
    assert tool.coroutine is not None, "coroutine must be set"


def test_make_error_response_plain_content() -> None:
    """_make_error_response returns a '<tool> failed: <reason>' string by default."""
    tool = _make_sync_structured_tool("fetch", lambda **k: "x")
    result = mcp_mod._make_error_response(tool, "fetch", ValueError("bad input"))
    assert result == "fetch failed: bad input"


def test_make_error_response_content_and_artifact_returns_tuple() -> None:
    """content_and_artifact tools must get a two-tuple, not a bare string.

    Regression: langchain-mcp-adapters tools declare
    response_format='content_and_artifact', so returning a str raises
    'a two-tuple ... is expected. Instead, generated response is of type str'.
    """
    tool = _make_sync_structured_tool("fetch", lambda **k: "x")
    tool.response_format = "content_and_artifact"
    result = mcp_mod._make_error_response(tool, "fetch", ValueError("boom"))
    assert isinstance(result, tuple) and len(result) == 2
    message, artifact = result
    assert message == "fetch failed: boom"
    assert artifact is None


def test_wrap_content_and_artifact_error_returns_tuple() -> None:
    """A wrapped content_and_artifact tool returns a tuple when its call fails."""

    async def _boom(**kwargs: Any) -> str:
        raise RuntimeError("fetch-kaboom")

    tool = _make_async_structured_tool("fetch", _boom)
    tool.response_format = "content_and_artifact"
    mcp_mod._wrap_tool_resilient(tool)

    content, artifact = asyncio.run(tool.coroutine())
    assert "fetch-kaboom" in content and artifact is None


def test_build_stdio_env_hide_node_points_path_at_shim(monkeypatch: pytest.MonkeyPatch) -> None:
    """hide_node entries get PATH overridden with the shim dir (no node)."""
    monkeypatch.setattr(mcp_mod, "_node_hidden_path", lambda: "/tmp/shim-xyz")
    entry = _make_entry(transport="stdio", url="", command="uvx", args=["mcp-server-fetch"])
    entry.hide_node = True
    env = mcp_mod._build_stdio_env(entry)
    assert env["PATH"] == "/tmp/shim-xyz"


def test_build_stdio_env_without_hide_node_keeps_env() -> None:
    """Non-hide_node entries pass their env through unchanged (no PATH injected)."""
    entry = _make_entry(transport="stdio", url="", command="npx", args=["x"], env={"FOO": "bar"})
    env = mcp_mod._build_stdio_env(entry)
    assert env == {"FOO": "bar"}


def test_node_hidden_path_prepends_shim_to_inherited_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """The returned PATH starts with the shim dir, then the inherited PATH.

    Keeping the inherited PATH means uvx-launched shebang scripts can still find
    coreutils (realpath/dirname) and their sibling python interpreter.
    """
    mcp_mod._NODE_HIDDEN_SHIM_DIR = None
    monkeypatch.setenv("PATH", "/usr/local/bin:/usr/bin:/bin")
    try:
        result = mcp_mod._node_hidden_path()
        assert result is not None
        shim_dir, sep, inherited = result.partition(":")
        assert sep == ":"
        assert __import__("os").path.isdir(shim_dir)
        assert inherited == "/usr/local/bin:/usr/bin:/bin"
    finally:
        mcp_mod._remove_node_hidden_shim()


def test_node_hidden_path_fake_node_exits_nonzero(monkeypatch: pytest.MonkeyPatch) -> None:
    """The shim ``node`` exits with code 1 so readabilipy.have_node() returns False."""
    mcp_mod._NODE_HIDDEN_SHIM_DIR = None
    try:
        result = mcp_mod._node_hidden_path()
        assert result is not None
        shim_dir = result.split(":", 1)[0]
        node_path = __import__("os").path.join(shim_dir, "node")
        completed = subprocess.run([node_path, "--version"], capture_output=True)
        assert completed.returncode != 0, "fake node must exit non-zero so readabilipy falls back"
    finally:
        mcp_mod._remove_node_hidden_shim()


def test_node_hidden_path_inherits_when_path_env_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without PATH in env, a sane default fallback is used (no empty PATH)."""
    mcp_mod._NODE_HIDDEN_SHIM_DIR = None
    monkeypatch.delenv("PATH", raising=False)
    try:
        result = mcp_mod._node_hidden_path()
        assert result is not None
        _, _, inherited = result.partition(":")
        assert "/usr/bin" in inherited or "/bin" in inherited
    finally:
        mcp_mod._remove_node_hidden_shim()


def test_fetch_tools_wraps_all_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    """_fetch_tools wraps every returned StructuredTool with _wrap_tool_resilient."""

    async def _coro(**kwargs: Any) -> str:
        return "a"

    from langchain_core.tools import StructuredTool

    tool_a = StructuredTool.from_function(
        coroutine=_coro,
        func=None,
        name="tool_a",
        description="tool_a tool",
    )

    wrapped_names: list[str] = []
    original_wrap = mcp_mod._wrap_tool_resilient

    def _spy_wrap(t: Any) -> Any:
        wrapped_names.append(getattr(t, "name", "?"))
        return original_wrap(t)

    monkeypatch.setattr(mcp_mod, "_wrap_tool_resilient", _spy_wrap)

    async def _run() -> list:
        from unittest.mock import patch

        mock_client = MagicMock()
        mock_client.get_tools = AsyncMock(return_value=[tool_a])

        with patch(
            "langchain_mcp_adapters.client.MultiServerMCPClient",
            return_value=mock_client,
        ):
            return await mcp_mod._fetch_tools({"srv": {"transport": "streamable_http", "url": "x"}})

    tools = asyncio.run(_run())
    assert "tool_a" in wrapped_names
    assert len(tools) == 1


def test_wrap_tool_resilient_no_field_ainvoke_regression() -> None:
    """Assigning to ainvoke on StructuredTool raises ValueError — the fixed code avoids this.

    This test documents the exact error the regression introduced and proves
    our fix does NOT trigger it.
    """
    from langchain_core.tools import StructuredTool

    async def _coro(**kwargs: Any) -> str:
        return "ok"

    tool = StructuredTool.from_function(
        coroutine=_coro,
        func=None,
        name="memory",
        description="memory tool",
    )

    with pytest.raises(ValueError, match='no field "ainvoke"'):
        tool.ainvoke = lambda *a, **kw: None  # type: ignore[method-assign]

    mcp_mod._wrap_tool_resilient(tool)
    result = asyncio.run(tool.ainvoke({}))
    assert result == "ok"
