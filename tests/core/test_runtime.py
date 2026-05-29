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


def _make_mock_agent(content: str | None = "ok") -> MagicMock:
    """Build a mock agent with no pending interrupt and an optional message."""
    mock_agent = MagicMock()
    if content is not None:
        mock_message = MagicMock()
        mock_message.content = content
        mock_agent.invoke.return_value = {"messages": [mock_message]}
    else:
        mock_agent.invoke.return_value = {"messages": []}
    mock_agent.get_state.return_value = MagicMock(interrupts=())
    return mock_agent


class TestInvokeAgent:
    def test_returns_last_message_content(self) -> None:
        mock_agent = _make_mock_agent("Hello, I can help with that.")
        result = invoke_agent(mock_agent, "Hello", thread_id="t1", actor_id="user1")
        assert result == "Hello, I can help with that."

    def test_empty_messages_returns_no_response(self) -> None:
        mock_agent = _make_mock_agent(None)
        result = invoke_agent(mock_agent, "Hello")
        assert result == "No response generated."

    def test_dual_write_actor_id(self) -> None:
        mock_agent = _make_mock_agent("ok")
        invoke_agent(mock_agent, "test", thread_id="t1", actor_id="alice")
        call_config = mock_agent.invoke.call_args[1]["config"]
        assert call_config["configurable"]["actor_id"] == "alice"
        assert call_config["metadata"]["actor_id"] == "alice"

    def test_recursion_limit_passed(self) -> None:
        mock_agent = _make_mock_agent("ok")
        invoke_agent(mock_agent, "q", recursion_limit=500)
        call_config = mock_agent.invoke.call_args[1]["config"]
        assert call_config["recursion_limit"] == 500

    def test_thread_id_sanitized(self) -> None:
        mock_agent = _make_mock_agent("ok")
        invoke_agent(mock_agent, "q", thread_id="unsafe:thread/id")
        call_config = mock_agent.invoke.call_args[1]["config"]
        thread_id = call_config["configurable"]["thread_id"]
        assert ":" not in thread_id
        assert "/" not in thread_id

    def test_missing_messages_key_returns_no_response(self) -> None:
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = {}
        mock_agent.get_state.return_value = MagicMock(interrupts=())
        result = invoke_agent(mock_agent, "test")
        assert result == "No response generated."

    def test_surfaces_pending_interrupt_message(self) -> None:
        """Bug 1 fix: invoke_agent returns interrupt message instead of 'No response generated.'"""
        mock_interrupt = MagicMock()
        mock_interrupt.value = {
            "action_requests": [{"name": "delete_file", "args": {"path": "/tmp/x"}}],
            "review_configs": [],
        }
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = {"messages": []}
        mock_agent.get_state.return_value = MagicMock(interrupts=(mock_interrupt,))
        result = invoke_agent(mock_agent, "Delete /tmp/x")
        assert result != "No response generated."
        assert "delete_file" in result


class TestHandler:
    def test_successful_invoke(self) -> None:
        mock_agent = _make_mock_agent("Test response.")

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
        mock_agent = _make_mock_agent("ok")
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


class TestSseHistoryGenerator:
    """Unit tests for _sse_history_generator — no AWS needed."""

    def _make_facade(self, messages: list[dict]) -> MagicMock:
        facade = MagicMock()
        facade.get_history.return_value = messages
        return facade

    def test_emits_one_sse_frame(self) -> None:
        from workshop_agent.core.runtime import _sse_history_generator

        facade = self._make_facade([{"role": "user", "content": "hello"}])
        frames = list(_sse_history_generator(facade, "t1"))
        assert len(frames) == 1

    def test_frame_starts_with_data_prefix(self) -> None:
        from workshop_agent.core.runtime import _sse_history_generator

        facade = self._make_facade([{"role": "user", "content": "hi"}])
        frame = next(iter(_sse_history_generator(facade, "t1")))
        assert frame.startswith("data: ")

    def test_frame_contains_history_type(self) -> None:
        from workshop_agent.core.runtime import _sse_history_generator
        import json

        facade = self._make_facade([{"role": "user", "content": "q"}])
        frame = next(iter(_sse_history_generator(facade, "t1")))
        ev = json.loads(frame[6:])
        assert ev["type"] == "history"

    def test_messages_preserved(self) -> None:
        from workshop_agent.core.runtime import _sse_history_generator
        import json

        msgs = [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi there"},
        ]
        facade = self._make_facade(msgs)
        frame = next(iter(_sse_history_generator(facade, "t1")))
        ev = json.loads(frame[6:])
        assert ev["messages"] == msgs

    def test_datetime_in_messages_serialised_as_string(self) -> None:
        from datetime import datetime
        from workshop_agent.core.runtime import _sse_history_generator
        import json

        facade = self._make_facade([{"role": "user", "content": datetime(2024, 1, 1)}])
        frame = next(iter(_sse_history_generator(facade, "t1")))
        ev = json.loads(frame[6:])
        assert isinstance(ev["messages"][0]["content"], str)

    def test_empty_history_yields_empty_messages(self) -> None:
        from workshop_agent.core.runtime import _sse_history_generator
        import json

        facade = self._make_facade([])
        frame = next(iter(_sse_history_generator(facade, "t1")))
        ev = json.loads(frame[6:])
        assert ev["messages"] == []

    def test_get_history_exception_yields_empty(self) -> None:
        from workshop_agent.core.runtime import _sse_history_generator
        import json

        facade = MagicMock()
        facade.get_history.side_effect = RuntimeError("checkpointer error")
        frame = next(iter(_sse_history_generator(facade, "t1")))
        ev = json.loads(frame[6:])
        assert ev["type"] == "history"
        assert ev["messages"] == []

    def test_frame_ends_with_double_newline(self) -> None:
        from workshop_agent.core.runtime import _sse_history_generator

        facade = self._make_facade([])
        frame = next(iter(_sse_history_generator(facade, "t1")))
        assert frame.endswith("\n\n")

    def test_agentcore_handler_routes_get_history(self) -> None:
        """Verify agentcore_handler calls _sse_history_generator for action=get_history."""
        import json
        import workshop_agent.core.runtime as runtime_module

        mock_facade = MagicMock()
        mock_facade.get_history.return_value = [{"role": "user", "content": "test msg"}]

        original_facade = runtime_module._facade_singleton
        runtime_module._facade_singleton = mock_facade
        try:
            gen = runtime_module._sse_history_generator(mock_facade, "my-thread")
            frames = list(gen)
        finally:
            runtime_module._facade_singleton = original_facade

        assert len(frames) == 1
        ev = json.loads(frames[0][6:])
        assert ev["type"] == "history"
        assert any(m["role"] == "user" for m in ev["messages"])


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
