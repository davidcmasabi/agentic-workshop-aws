"""Tests for facade.py and its helpers — no AWS needed."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.facade import (
    WorkshopAgent,
    _build_config,
    _count_pending_tool_calls,
    _detect_pending_interrupt,
    _pending_interrupt_message,
    _process_event,
)


class TestProcessEvent:
    def test_token_event(self) -> None:
        chunk = MagicMock()
        chunk.content = "hello world"
        event = {
            "event": "on_chat_model_stream",
            "data": {"chunk": chunk},
        }
        result = _process_event(event, "t1")
        assert result is not None
        assert result["type"] == "token"
        assert result["content"] == "hello world"

    def test_token_event_empty_content_returns_none(self) -> None:
        chunk = MagicMock()
        chunk.content = ""
        event = {"event": "on_chat_model_stream", "data": {"chunk": chunk}}
        result = _process_event(event, "t1")
        assert result is None

    def test_tool_start_event(self) -> None:
        event = {
            "event": "on_tool_start",
            "name": "search_web",
            "data": {"input": {"query": "what is AWS"}},
        }
        result = _process_event(event, "t1")
        assert result is not None
        assert result["type"] == "tool_call"
        assert result["tool_name"] == "search_web"
        assert result["tool_input"] == {"query": "what is AWS"}

    def test_tool_end_event(self) -> None:
        event = {
            "event": "on_tool_end",
            "name": "search_web",
            "data": {"output": "Some search results"},
        }
        result = _process_event(event, "t1")
        assert result is not None
        assert result["type"] == "tool_result"
        assert result["tool_name"] == "search_web"
        assert "Some search results" in result["result"]

    def test_hitl_interrupt_event(self) -> None:
        event = {
            "event": "on_custom_event",
            "name": "hitl_interrupt",
            "data": {"tool": "deploy", "args": {"env": "prod"}},
        }
        result = _process_event(event, "session-123")
        assert result is not None
        assert result["type"] == "hitl_approval"
        assert result["tool_name"] == "deploy"
        assert result["tool_args"] == {"env": "prod"}
        assert result["thread_id"] == "session-123"

    def test_unknown_event_returns_none(self) -> None:
        event = {"event": "on_unknown_thing", "data": {}}
        result = _process_event(event, "t1")
        assert result is None

    def test_custom_event_other_name_returns_none(self) -> None:
        event = {
            "event": "on_custom_event",
            "name": "some_other_event",
            "data": {},
        }
        result = _process_event(event, "t1")
        assert result is None

    def test_token_event_no_chunk_returns_none(self) -> None:
        event = {"event": "on_chat_model_stream", "data": {}}
        result = _process_event(event, "t1")
        assert result is None


class TestWorkshopAgentInit:
    def test_instantiation(self) -> None:
        mock_env = MagicMock()
        mock_agent = MagicMock()
        mock_user = MagicMock()
        mock_harness = MagicMock()
        wa = WorkshopAgent(mock_env, mock_agent, mock_user, mock_harness)
        assert wa._env is mock_env
        assert wa._agent is mock_agent


def _make_agent_with_no_interrupt(content: str) -> MagicMock:
    """Build a mock agent that returns a message and no pending interrupt."""
    mock_message = MagicMock()
    mock_message.content = content
    mock_agent = MagicMock()
    mock_agent.invoke.return_value = {"messages": [mock_message]}
    mock_agent.get_state.return_value = MagicMock(interrupts=())
    return mock_agent


def _make_agent_with_interrupt(interrupt_value: dict) -> MagicMock:
    """Build a mock agent whose get_state returns a pending interrupt."""
    mock_interrupt = MagicMock()
    mock_interrupt.value = interrupt_value
    mock_agent = MagicMock()
    mock_agent.invoke.return_value = {"messages": []}
    mock_agent.get_state.return_value = MagicMock(interrupts=(mock_interrupt,))
    return mock_agent


def _make_wa(mock_agent: MagicMock, user_name: str = "test-user") -> WorkshopAgent:
    """Build a WorkshopAgent around a mock agent."""
    mock_user = MagicMock()
    mock_user.user_name = user_name
    mock_harness = MagicMock()
    mock_harness.agent.recursion_limit = 1000
    return WorkshopAgent(MagicMock(), mock_agent, mock_user, mock_harness)


class TestWorkshopAgentInvoke:
    def test_invoke_returns_string(self) -> None:
        mock_agent = _make_agent_with_no_interrupt("The answer is 42.")
        wa = _make_wa(mock_agent)
        result = wa.invoke("What is 42?", thread_id="t1")
        assert result == "The answer is 42."

    def test_invoke_passes_thread_id(self) -> None:
        mock_agent = _make_agent_with_no_interrupt("ok")
        wa = _make_wa(mock_agent, user_name="alice")
        wa.invoke("hello", thread_id="my-session")
        call_config = mock_agent.invoke.call_args[1]["config"]
        assert "my-session" in call_config["configurable"]["thread_id"]

    def test_invoke_surfaces_pending_interrupt_message(self) -> None:
        """Bug 1: invoke() must return a descriptive message, not 'No response generated.'"""
        interrupt_value = {
            "action_requests": [{"name": "delete_file", "args": {"path": "/tmp/x.txt"}}],
            "review_configs": [
                {"action_name": "delete_file", "allowed_decisions": ["approve", "reject"]}
            ],
        }
        mock_agent = _make_agent_with_interrupt(interrupt_value)
        wa = _make_wa(mock_agent)
        result = wa.invoke("Delete /tmp/x.txt", thread_id="t-hitl")
        assert result != "No response generated."
        assert "delete_file" in result
        assert "approval" in result.lower() or "awaiting" in result.lower()

    def test_invoke_normal_path_unaffected(self) -> None:
        """Normal (non-HITL) invoke must still return assistant text."""
        mock_agent = _make_agent_with_no_interrupt("Hello there!")
        wa = _make_wa(mock_agent)
        result = wa.invoke("Hi", thread_id="t-normal")
        assert result == "Hello there!"


class TestWorkshopAgentResume:
    def test_resume_returns_string(self) -> None:
        interrupt_value = {
            "action_requests": [{"name": "delete_file", "args": {}}],
            "review_configs": [],
        }
        mock_agent = _make_agent_with_interrupt(interrupt_value)
        mock_message = MagicMock()
        mock_message.content = "Resumed successfully."
        mock_agent.invoke.return_value = {"messages": [mock_message]}
        wa = _make_wa(mock_agent)
        result = wa.resume_after_hitl("t1", decision="approve")
        assert result == "Resumed successfully."

    def test_resume_reject_passes_reject_decision(self) -> None:
        interrupt_value = {
            "action_requests": [{"name": "delete_file", "args": {}}],
            "review_configs": [],
        }
        mock_agent = _make_agent_with_interrupt(interrupt_value)
        mock_agent.invoke.return_value = {"messages": []}
        wa = _make_wa(mock_agent)
        from langgraph.types import Command

        wa.resume_after_hitl("t1", decision="reject")
        call_args = mock_agent.invoke.call_args[0][0]
        assert isinstance(call_args, Command)

    def test_resume_single_tool_sends_one_decision(self) -> None:
        """Bug 2: single pending call must send exactly 1 decision."""
        interrupt_value = {
            "action_requests": [{"name": "delete_file", "args": {"path": "/tmp/x"}}],
            "review_configs": [
                {"action_name": "delete_file", "allowed_decisions": ["approve", "reject"]}
            ],
        }
        mock_agent = _make_agent_with_interrupt(interrupt_value)
        mock_message = MagicMock()
        mock_message.content = "done"
        mock_agent.invoke.return_value = {"messages": [mock_message]}
        wa = _make_wa(mock_agent)
        wa.resume_after_hitl("t1", decision="approve")

        from langgraph.types import Command

        call_args = mock_agent.invoke.call_args[0][0]
        assert isinstance(call_args, Command)
        decisions = call_args.resume["decisions"]
        assert len(decisions) == 1
        assert decisions[0]["type"] == "approve"

    def test_resume_two_tools_sends_two_decisions(self) -> None:
        """Bug 2: two parallel hanging tool calls must send exactly 2 decisions."""
        interrupt_value = {
            "action_requests": [
                {"name": "delete_file", "args": {"path": "/tmp/a.txt"}},
                {"name": "fetch", "args": {"url": "https://example.com"}},
            ],
            "review_configs": [
                {"action_name": "delete_file", "allowed_decisions": ["approve", "reject"]},
                {"action_name": "fetch", "allowed_decisions": ["approve", "reject"]},
            ],
        }
        mock_agent = _make_agent_with_interrupt(interrupt_value)
        mock_message = MagicMock()
        mock_message.content = "done"
        mock_agent.invoke.return_value = {"messages": [mock_message]}
        wa = _make_wa(mock_agent)
        wa.resume_after_hitl("t1", decision="approve")

        from langgraph.types import Command

        call_args = mock_agent.invoke.call_args[0][0]
        assert isinstance(call_args, Command)
        decisions = call_args.resume["decisions"]
        assert len(decisions) == 2
        assert all(d["type"] == "approve" for d in decisions)

    def test_resume_three_tools_sends_three_decisions(self) -> None:
        """Bug 2: N parallel hanging tool calls must send exactly N decisions."""
        interrupt_value = {
            "action_requests": [
                {"name": "delete_file", "args": {}},
                {"name": "fetch", "args": {}},
                {"name": "send_email", "args": {}},
            ],
            "review_configs": [],
        }
        mock_agent = _make_agent_with_interrupt(interrupt_value)
        mock_message = MagicMock()
        mock_message.content = "ok"
        mock_agent.invoke.return_value = {"messages": [mock_message]}
        wa = _make_wa(mock_agent)
        wa.resume_after_hitl("t1", decision="reject")

        call_args = mock_agent.invoke.call_args[0][0]
        decisions = call_args.resume["decisions"]
        assert len(decisions) == 3
        assert all(d["type"] == "reject" for d in decisions)

    def test_resume_fallback_one_decision_when_no_interrupt(self) -> None:
        """Fallback: if get_state returns no interrupts, still send 1 decision."""
        mock_agent = _make_agent_with_no_interrupt("ok")
        wa = _make_wa(mock_agent)
        wa.resume_after_hitl("t1", decision="approve")

        from langgraph.types import Command

        call_args = mock_agent.invoke.call_args[0][0]
        assert isinstance(call_args, Command)
        decisions = call_args.resume["decisions"]
        assert len(decisions) == 1


class TestCountPendingToolCalls:
    def test_action_requests_list_returns_count(self) -> None:
        value = {
            "action_requests": [
                {"name": "a", "args": {}},
                {"name": "b", "args": {}},
            ]
        }
        assert _count_pending_tool_calls(value) == 2

    def test_single_action_request_returns_one(self) -> None:
        value = {"action_requests": [{"name": "delete_file", "args": {}}]}
        assert _count_pending_tool_calls(value) == 1

    def test_empty_action_requests_returns_one(self) -> None:
        assert _count_pending_tool_calls({"action_requests": []}) == 1

    def test_no_action_requests_key_returns_one(self) -> None:
        assert _count_pending_tool_calls({"tool": "delete_file"}) == 1

    def test_non_dict_returns_one(self) -> None:
        assert _count_pending_tool_calls("not a dict") == 1

    def test_none_returns_one(self) -> None:
        assert _count_pending_tool_calls(None) == 1


class TestPendingInterruptMessage:
    def test_includes_tool_name(self) -> None:
        event = {
            "type": "hitl_approval",
            "tool_name": "delete_file",
            "tool_args": {"path": "/tmp/x"},
            "thread_id": "t1",
        }
        msg = _pending_interrupt_message(event)
        assert "delete_file" in msg

    def test_includes_awaiting_or_approval(self) -> None:
        event = {
            "type": "hitl_approval",
            "tool_name": "fetch",
            "tool_args": {},
            "thread_id": "t1",
        }
        msg = _pending_interrupt_message(event)
        lower = msg.lower()
        assert "awaiting" in lower or "approval" in lower

    def test_unknown_tool_name_handled(self) -> None:
        event = {"type": "hitl_approval", "thread_id": "t1"}
        msg = _pending_interrupt_message(event)
        assert isinstance(msg, str)
        assert len(msg) > 0


class TestWorkshopAgentRegistry:
    def test_registry_returns_dict_with_keys(self) -> None:
        mock_user = MagicMock()
        mock_user.user_name = "test"
        mock_user.mcp_servers = []
        mock_user.skills_enabled = False
        mock_user.capabilities.browser = False
        mock_user.capabilities.code_interpreter = False
        from workshop_agent.config.schemas import resolve_repo_path

        mock_harness = MagicMock()
        mock_harness.agent.recursion_limit = 1000
        mock_harness.paths.tools_dir = "tools"
        mock_harness.paths.skills_dir = "skills"
        mock_harness.paths.mcp_config = "mcp/mcp_servers.json"
        mock_harness.paths.tools_path = resolve_repo_path("tools")
        mock_harness.paths.skills_path = resolve_repo_path("skills")
        mock_harness.paths.mcp_config_path = resolve_repo_path("mcp/mcp_servers.json")
        wa = WorkshopAgent(MagicMock(), MagicMock(), mock_user, mock_harness)
        registry = wa.registry()
        assert isinstance(registry, dict)
        assert "tools" in registry
        assert "mcps" in registry
        assert "skills" in registry


class TestWorkshopAgentSessions:
    def test_list_sessions_no_memory_returns_empty(self) -> None:
        mock_env = MagicMock()
        mock_user = MagicMock()
        mock_user.user_name = "test"
        mock_user.aws.agentcore_memory_id = ""
        mock_harness = MagicMock()
        mock_harness.agent.recursion_limit = 1000
        mock_harness.aws.region = "us-east-1"
        wa = WorkshopAgent(mock_env, MagicMock(), mock_user, mock_harness)
        result = wa.list_sessions()
        assert result == []

    def test_get_history_no_memory_returns_empty(self) -> None:
        mock_env = MagicMock()
        mock_user = MagicMock()
        mock_user.user_name = "test"
        mock_user.aws.agentcore_memory_id = ""
        mock_harness = MagicMock()
        mock_harness.agent.recursion_limit = 1000
        mock_harness.aws.region = "us-east-1"
        wa = WorkshopAgent(mock_env, MagicMock(), mock_user, mock_harness)
        result = wa.get_history("t1")
        assert result == []


class TestBuildConfig:
    def test_dual_writes_thread_and_actor_id(self) -> None:
        config = _build_config("thread-1", "actor-1", 1000)
        assert config["configurable"]["thread_id"] == "thread-1"
        assert config["configurable"]["actor_id"] == "actor-1"
        assert config["metadata"]["thread_id"] == "thread-1"
        assert config["metadata"]["actor_id"] == "actor-1"

    def test_sets_recursion_limit(self) -> None:
        config = _build_config("t", "a", 500)
        assert config["recursion_limit"] == 500

    def test_langfuse_session_id_equals_thread_id(self) -> None:
        config = _build_config("lf-session-demo", "alice", 1000)
        assert config["metadata"]["langfuse_session_id"] == "lf-session-demo"

    def test_langfuse_user_id_equals_actor_id(self) -> None:
        config = _build_config("lf-session-demo", "alice", 1000)
        assert config["metadata"]["langfuse_user_id"] == "alice"

    def test_langfuse_metadata_present_without_callbacks(self) -> None:
        config = _build_config("t1", "u1", 100)
        assert "langfuse_session_id" in config["metadata"]
        assert "langfuse_user_id" in config["metadata"]

    def test_langfuse_metadata_present_with_callbacks(self) -> None:
        mock_cb = MagicMock()
        config = _build_config("t2", "u2", 100, callbacks=[mock_cb])
        assert config["metadata"]["langfuse_session_id"] == "t2"
        assert config["metadata"]["langfuse_user_id"] == "u2"
        assert config["callbacks"] == [mock_cb]


class TestDetectPendingInterrupt:
    def test_no_interrupt_returns_none(self) -> None:
        agent = MagicMock()
        agent.get_state.return_value = MagicMock(interrupts=())
        assert _detect_pending_interrupt(agent, {}, "t1") is None

    def test_pending_interrupt_returns_hitl_event(self) -> None:
        agent = MagicMock()
        interrupt = MagicMock(value={"tool": "delete_file", "args": {"path": "x"}})
        agent.get_state.return_value = MagicMock(interrupts=(interrupt,))
        event = _detect_pending_interrupt(agent, {}, "t1")
        assert event is not None
        assert event["type"] == "hitl_approval"
        assert event["tool_name"] == "delete_file"
        assert event["tool_args"] == {"path": "x"}
        assert event["thread_id"] == "t1"
        assert "pending_count" in event

    def test_pending_interrupt_includes_pending_count(self) -> None:
        agent = MagicMock()
        interrupt = MagicMock(
            value={
                "action_requests": [
                    {"name": "delete_file", "args": {"path": "x"}},
                    {"name": "fetch", "args": {"url": "https://example.com"}},
                ]
            }
        )
        agent.get_state.return_value = MagicMock(interrupts=(interrupt,))
        event = _detect_pending_interrupt(agent, {}, "t1")
        assert event is not None
        assert event["pending_count"] == 2

    def test_get_state_failure_returns_none(self) -> None:
        agent = MagicMock()
        agent.get_state.side_effect = RuntimeError("no checkpointer")
        assert _detect_pending_interrupt(agent, {}, "t1") is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
