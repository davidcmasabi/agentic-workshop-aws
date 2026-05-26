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
    _detect_pending_interrupt,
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


class TestWorkshopAgentInvoke:
    def test_invoke_returns_string(self) -> None:
        mock_message = MagicMock()
        mock_message.content = "The answer is 42."
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = {"messages": [mock_message]}
        mock_user = MagicMock()
        mock_user.user_name = "test-user"
        mock_harness = MagicMock()
        mock_harness.agent.recursion_limit = 1000
        wa = WorkshopAgent(MagicMock(), mock_agent, mock_user, mock_harness)
        result = wa.invoke("What is 42?", thread_id="t1")
        assert result == "The answer is 42."

    def test_invoke_passes_thread_id(self) -> None:
        mock_message = MagicMock()
        mock_message.content = "ok"
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = {"messages": [mock_message]}
        mock_user = MagicMock()
        mock_user.user_name = "alice"
        mock_harness = MagicMock()
        mock_harness.agent.recursion_limit = 1000
        wa = WorkshopAgent(MagicMock(), mock_agent, mock_user, mock_harness)
        wa.invoke("hello", thread_id="my-session")
        call_config = mock_agent.invoke.call_args[1]["config"]
        assert "my-session" in call_config["configurable"]["thread_id"]


class TestWorkshopAgentResume:
    def test_resume_returns_string(self) -> None:
        mock_message = MagicMock()
        mock_message.content = "Resumed successfully."
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = {"messages": [mock_message]}
        mock_user = MagicMock()
        mock_user.user_name = "test-user"
        mock_harness = MagicMock()
        mock_harness.agent.recursion_limit = 1000
        wa = WorkshopAgent(MagicMock(), mock_agent, mock_user, mock_harness)
        result = wa.resume_after_hitl("t1", decision="approve")
        assert result == "Resumed successfully."

    def test_resume_reject_passes_reject_decision(self) -> None:
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = {"messages": []}
        mock_user = MagicMock()
        mock_user.user_name = "test"
        mock_harness = MagicMock()
        mock_harness.agent.recursion_limit = 1000
        wa = WorkshopAgent(MagicMock(), mock_agent, mock_user, mock_harness)
        from langgraph.types import Command

        wa.resume_after_hitl("t1", decision="reject")
        call_args = mock_agent.invoke.call_args[0][0]
        assert isinstance(call_args, Command)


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
        assert event == {
            "type": "hitl_approval",
            "tool_name": "delete_file",
            "tool_args": {"path": "x"},
            "thread_id": "t1",
        }

    def test_get_state_failure_returns_none(self) -> None:
        agent = MagicMock()
        agent.get_state.side_effect = RuntimeError("no checkpointer")
        assert _detect_pending_interrupt(agent, {}, "t1") is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
