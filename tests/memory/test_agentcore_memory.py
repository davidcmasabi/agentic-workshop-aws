"""Tests for memory/agentcore_memory.py — all AWS calls mocked."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.memory.agentcore_memory import (
    MemoryNotConfiguredError,
    build_checkpointer,
    get_session_history,
    list_sessions,
)


class TestBuildCheckpointer:
    def test_no_memory_id_raises(self) -> None:
        with pytest.raises(MemoryNotConfiguredError):
            build_checkpointer(memory_id="", region="us-east-1")

    def test_with_memory_id_builds_agentcore_saver(self) -> None:
        mock_saver = MagicMock()
        with patch(
            "langgraph_checkpoint_aws.AgentCoreMemorySaver",
            return_value=mock_saver,
        ) as mock_cls:
            result = build_checkpointer(memory_id="mem-123", region="us-east-1")
            mock_cls.assert_called_once_with(
                memory_id="mem-123", region_name="us-east-1"
            )
            assert result is mock_saver

    def test_no_memory_id_error_is_actionable(self) -> None:
        with pytest.raises(MemoryNotConfiguredError, match="agentcore_memory_id"):
            build_checkpointer(memory_id="", region="us-east-1")


class TestListSessions:
    def test_no_memory_id_returns_empty(self) -> None:
        result = list_sessions(memory_id="", region="us-east-1", actor_id="alice")
        assert result == []

    def test_no_actor_id_returns_empty(self) -> None:
        # AgentCore requires actor_id; without it we cannot scope the query.
        result = list_sessions(memory_id="mem-123", region="us-east-1", actor_id="")
        assert result == []

    def test_returns_sessions_from_client(self) -> None:
        mock_client = MagicMock()
        mock_client.list_sessions.return_value = [
            {"session_id": "s1"},
            {"session_id": "s2"},
        ]
        with patch("bedrock_agentcore.memory.MemoryClient", return_value=mock_client):
            result = list_sessions(
                memory_id="mem-123", region="us-east-1", actor_id="alice",
            )
        assert len(result) == 2
        mock_client.list_sessions.assert_called_once_with(
            memory_id="mem-123", actor_id="alice",
        )

    def test_exception_returns_empty(self) -> None:
        with patch(
            "bedrock_agentcore.memory.MemoryClient",
            side_effect=RuntimeError("no access"),
        ):
            result = list_sessions(
                memory_id="mem-123", region="us-east-1", actor_id="alice",
            )
        assert result == []


class TestGetSessionHistory:
    def test_no_memory_id_returns_empty(self) -> None:
        result = get_session_history(
            memory_id="", thread_id="t1", region="us-east-1", actor_id="alice",
        )
        assert result == []

    def test_no_actor_id_returns_empty(self) -> None:
        result = get_session_history(
            memory_id="mem-1", thread_id="t1", region="us-east-1", actor_id="",
        )
        assert result == []

    def test_returns_events_from_client(self) -> None:
        mock_client = MagicMock()
        mock_client.list_events.return_value = [{"event": "msg1"}, {"event": "msg2"}]
        with patch("bedrock_agentcore.memory.MemoryClient", return_value=mock_client):
            result = get_session_history(
                memory_id="mem-123", thread_id="t1", region="us-east-1",
                actor_id="alice",
            )
        assert len(result) == 2

    def test_exception_returns_empty(self) -> None:
        with patch(
            "bedrock_agentcore.memory.MemoryClient",
            side_effect=Exception("auth error"),
        ):
            result = get_session_history(
                memory_id="mem-123", thread_id="t1", region="us-east-1",
                actor_id="alice",
            )
        assert result == []

    def test_passes_correct_session_id(self) -> None:
        mock_client = MagicMock()
        mock_client.list_events.return_value = []
        with patch("bedrock_agentcore.memory.MemoryClient", return_value=mock_client):
            get_session_history(
                memory_id="mem-abc", thread_id="my-thread", region="us-east-1",
                actor_id="alice",
            )
        mock_client.list_events.assert_called_once_with(
            memory_id="mem-abc", session_id="my-thread", actor_id="alice",
        )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
