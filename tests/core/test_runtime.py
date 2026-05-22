"""Tests for core/runtime.py — no AWS credentials needed."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.core.runtime import handler, invoke_agent, sanitize_id


class TestSanitizeId:
    def test_clean_id_unchanged(self) -> None:
        assert sanitize_id("my-session") == "my-session"

    def test_underscore_allowed(self) -> None:
        assert sanitize_id("user_123") == "user_123"

    def test_colon_replaced(self) -> None:
        result = sanitize_id("session:with:colons")
        assert ":" not in result

    def test_slash_replaced(self) -> None:
        result = sanitize_id("path/to/session")
        assert "/" not in result

    def test_dot_replaced(self) -> None:
        result = sanitize_id("user.name")
        assert "." not in result

    def test_empty_returns_default(self) -> None:
        assert sanitize_id("") == "default"

    def test_custom_default(self) -> None:
        assert sanitize_id("", default="fallback") == "fallback"

    def test_starts_with_non_alnum_gets_prefix(self) -> None:
        result = sanitize_id("_invalid_start")
        assert result[0].isalnum(), f"Should start with alnum, got: {result}"

    def test_starts_with_hyphen_gets_prefix(self) -> None:
        result = sanitize_id("-invalid")
        assert result[0].isalnum()

    def test_only_valid_chars_in_result(self) -> None:
        result = sanitize_id("abc@def#123")
        assert all(c.isalnum() or c in "_-" for c in result)

    def test_mixed_special_chars(self) -> None:
        result = sanitize_id("thread:123/session.x")
        assert result
        assert result[0].isalnum()


class TestInvokeAgent:
    def test_returns_last_message_content(self) -> None:
        mock_message = MagicMock()
        mock_message.content = "Hello, I can help with that."
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = {"messages": [mock_message]}
        result = invoke_agent(mock_agent, "Hello", thread_id="t1", actor_id="user1")
        assert result == "Hello, I can help with that."

    def test_empty_messages_returns_no_response(self) -> None:
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = {"messages": []}
        result = invoke_agent(mock_agent, "Hello")
        assert result == "No response generated."

    def test_dual_write_actor_id(self) -> None:
        mock_message = MagicMock()
        mock_message.content = "ok"
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = {"messages": [mock_message]}
        invoke_agent(mock_agent, "test", thread_id="t1", actor_id="alice")
        call_config = mock_agent.invoke.call_args[1]["config"]
        assert call_config["configurable"]["actor_id"] == "alice"
        assert call_config["metadata"]["actor_id"] == "alice"

    def test_recursion_limit_passed(self) -> None:
        mock_message = MagicMock()
        mock_message.content = "ok"
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = {"messages": [mock_message]}
        invoke_agent(mock_agent, "q", recursion_limit=500)
        call_config = mock_agent.invoke.call_args[1]["config"]
        assert call_config["recursion_limit"] == 500

    def test_thread_id_sanitized(self) -> None:
        mock_message = MagicMock()
        mock_message.content = "ok"
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = {"messages": [mock_message]}
        invoke_agent(mock_agent, "q", thread_id="unsafe:thread/id")
        call_config = mock_agent.invoke.call_args[1]["config"]
        thread_id = call_config["configurable"]["thread_id"]
        assert ":" not in thread_id
        assert "/" not in thread_id

    def test_missing_messages_key_returns_no_response(self) -> None:
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = {}
        result = invoke_agent(mock_agent, "test")
        assert result == "No response generated."


class TestHandler:
    def test_successful_invoke(self) -> None:
        mock_agent = MagicMock()
        mock_message = MagicMock()
        mock_message.content = "Test response."
        mock_agent.invoke.return_value = {"messages": [mock_message]}

        import workshop_agent.core.runtime as runtime_module

        original = runtime_module._agent_singleton
        runtime_module._agent_singleton = mock_agent
        try:
            result = handler({"prompt": "Hello", "thread_id": "t1"})
            assert result["statusCode"] == 200
            assert result["response"] == "Test response."
        finally:
            runtime_module._agent_singleton = original

    def test_error_returns_500(self) -> None:
        mock_agent = MagicMock()
        mock_agent.invoke.side_effect = RuntimeError("boom")

        import workshop_agent.core.runtime as runtime_module

        original = runtime_module._agent_singleton
        runtime_module._agent_singleton = mock_agent
        try:
            result = handler({"prompt": "Hello"})
            assert result["statusCode"] == 500
            assert "boom" in result["response"]
        finally:
            runtime_module._agent_singleton = original

    def test_thread_id_priority_event_over_context(self) -> None:
        mock_agent = MagicMock()
        mock_message = MagicMock()
        mock_message.content = "ok"
        mock_agent.invoke.return_value = {"messages": [mock_message]}
        mock_context = MagicMock()
        mock_context.session_id = "context-session"

        import workshop_agent.core.runtime as runtime_module

        original = runtime_module._agent_singleton
        runtime_module._agent_singleton = mock_agent
        try:
            result = handler(
                {"prompt": "q", "thread_id": "event-session"},
                context=mock_context,
            )
            assert result["thread_id"] == "event-session"
        finally:
            runtime_module._agent_singleton = original


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
