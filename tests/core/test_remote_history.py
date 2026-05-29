"""Tests for remote.py get_history + _parse_history_sse — no AWS credentials needed."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.remote import _parse_history_sse


def _make_sse_body(events: list[dict]) -> bytes:
    """Encode a list of event dicts as an SSE byte stream."""
    lines = [f"data: {json.dumps(ev)}\n\n" for ev in events]
    return "".join(lines).encode("utf-8")


class TestParseHistorySse:
    def test_extracts_messages_from_history_frame(self) -> None:
        msgs = [{"role": "user", "content": "hello"}]
        body = _make_sse_body([{"type": "history", "messages": msgs}])
        result = _parse_history_sse(body)
        assert result == msgs

    def test_returns_empty_list_when_no_history_frame(self) -> None:
        body = _make_sse_body([{"type": "token", "content": "hi"}])
        result = _parse_history_sse(body)
        assert result == []

    def test_returns_empty_list_on_none_body(self) -> None:
        result = _parse_history_sse(None)
        assert result == []

    def test_returns_empty_list_on_empty_body(self) -> None:
        result = _parse_history_sse(b"")
        assert result == []

    def test_ignores_non_history_frames_before_history(self) -> None:
        msgs = [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}]
        body = _make_sse_body(
            [
                {"type": "token", "content": "partial"},
                {"type": "history", "messages": msgs},
            ]
        )
        result = _parse_history_sse(body)
        assert result == msgs

    def test_handles_history_frame_with_empty_messages(self) -> None:
        body = _make_sse_body([{"type": "history", "messages": []}])
        result = _parse_history_sse(body)
        assert result == []

    def test_handles_history_frame_missing_messages_key(self) -> None:
        body = _make_sse_body([{"type": "history"}])
        result = _parse_history_sse(body)
        assert result == []

    def test_first_history_frame_wins(self) -> None:
        first = [{"role": "user", "content": "first"}]
        second = [{"role": "user", "content": "second"}]
        body = _make_sse_body(
            [
                {"type": "history", "messages": first},
                {"type": "history", "messages": second},
            ]
        )
        result = _parse_history_sse(body)
        assert result == first

    def test_malformed_lines_are_skipped(self) -> None:
        raw = b'data: not-json\n\ndata: {"type":"history","messages":[{"role":"user","content":"x"}]}\n\n'
        result = _parse_history_sse(raw)
        assert result == [{"role": "user", "content": "x"}]


class TestRemoteGetHistory:
    """Unit tests for RemoteWorkshopAgent.get_history using a mocked boto3 client."""

    def _make_remote_agent(self, sse_body: bytes) -> MagicMock:
        from workshop_agent.remote import RemoteWorkshopAgent

        user_config = MagicMock()
        user_config.user_name = "test-user"
        user_config.aws.runtime_arn = "arn:aws:bedrock-agentcore:us-east-1:123:runtime/abc"

        harness_config = MagicMock()
        harness_config.aws.region = "us-east-1"

        agent = RemoteWorkshopAgent(user_config, harness_config)

        mock_client = MagicMock()
        mock_client.invoke_agent_runtime.return_value = {"response": sse_body}
        agent._client = mock_client
        return agent

    def test_get_history_returns_messages(self) -> None:
        msgs = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
        body = _make_sse_body([{"type": "history", "messages": msgs}])
        agent = self._make_remote_agent(body)
        result = agent.get_history("my-thread")
        assert result == msgs

    def test_get_history_sends_correct_action(self) -> None:
        body = _make_sse_body([{"type": "history", "messages": []}])
        agent = self._make_remote_agent(body)
        agent.get_history("my-thread")

        call_kwargs = agent._client.invoke_agent_runtime.call_args[1]
        payload = json.loads(call_kwargs["payload"].decode("utf-8"))
        assert payload["action"] == "get_history"
        assert "thread_id" in payload
        assert "actor_id" in payload

    def test_get_history_returns_empty_on_client_error(self) -> None:
        from workshop_agent.remote import RemoteWorkshopAgent

        user_config = MagicMock()
        user_config.user_name = "test-user"
        user_config.aws.runtime_arn = "arn:aws:bedrock-agentcore:us-east-1:123:runtime/abc"
        harness_config = MagicMock()
        harness_config.aws.region = "us-east-1"

        agent = RemoteWorkshopAgent(user_config, harness_config)
        mock_client = MagicMock()
        mock_client.invoke_agent_runtime.side_effect = RuntimeError("connection refused")
        agent._client = mock_client

        result = agent.get_history("some-thread")
        assert result == []

    def test_get_history_uses_sse_accept_header(self) -> None:
        body = _make_sse_body([{"type": "history", "messages": []}])
        agent = self._make_remote_agent(body)
        agent.get_history("t1")

        call_kwargs = agent._client.invoke_agent_runtime.call_args[1]
        assert call_kwargs["accept"] == "text/event-stream"

    def test_get_history_sanitizes_thread_id(self) -> None:
        body = _make_sse_body([{"type": "history", "messages": []}])
        agent = self._make_remote_agent(body)
        agent.get_history("thread:with:colons")

        call_kwargs = agent._client.invoke_agent_runtime.call_args[1]
        payload = json.loads(call_kwargs["payload"].decode("utf-8"))
        assert ":" not in payload["thread_id"]

    def test_get_history_returns_empty_for_no_history_frame(self) -> None:
        body = _make_sse_body([{"type": "token", "content": "oops"}])
        agent = self._make_remote_agent(body)
        result = agent.get_history("t1")
        assert result == []


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
