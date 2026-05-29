"""Tests for memory/agentcore_memory.py — all AWS calls mocked."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest
from botocore.exceptions import ClientError

from workshop_agent.memory.agentcore_memory import (
    MemoryNotConfiguredError,
    _is_actor_not_found,
    build_checkpointer,
    get_session_history,
    list_sessions,
)


def _make_client_error(code: str, message: str) -> ClientError:
    """Build a realistic botocore ClientError for testing.

    Args:
        code: The AWS error code, e.g. "ResourceNotFoundException".
        message: The human-readable error message.

    Returns:
        A ClientError instance with the given code and message.
    """
    return ClientError(
        {"Error": {"Code": code, "Message": message}},
        "SomeOperation",
    )


class TestIsActorNotFound:
    def test_resource_not_found_actor_message(self) -> None:
        exc = _make_client_error("ResourceNotFoundException", "Actor roi-test-2 not found")
        assert _is_actor_not_found(exc) is True

    def test_resource_not_found_generic_not_found_message(self) -> None:
        exc = _make_client_error("ResourceNotFoundException", "some resource not found")
        assert _is_actor_not_found(exc) is True

    def test_access_denied_returns_false(self) -> None:
        exc = _make_client_error("AccessDeniedException", "User is not authorized")
        assert _is_actor_not_found(exc) is False

    def test_other_resource_not_found_no_actor_keyword(self) -> None:
        exc = _make_client_error("ResourceNotFoundException", "Memory mem-999 not found")
        assert _is_actor_not_found(exc) is True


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
            mock_cls.assert_called_once_with(memory_id="mem-123", region_name="us-east-1")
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
                memory_id="mem-123",
                region="us-east-1",
                actor_id="alice",
            )
        assert len(result) == 2
        mock_client.list_sessions.assert_called_once_with(
            memory_id="mem-123",
            actor_id="alice",
        )

    def test_exception_returns_empty(self) -> None:
        with patch(
            "bedrock_agentcore.memory.MemoryClient",
            side_effect=RuntimeError("no access"),
        ):
            result = list_sessions(
                memory_id="mem-123",
                region="us-east-1",
                actor_id="alice",
            )
        assert result == []

    def test_actor_not_found_returns_empty_no_error_log(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        mock_client = MagicMock()
        mock_client.list_sessions.side_effect = _make_client_error(
            "ResourceNotFoundException", "Actor alice not found"
        )
        with (
            patch("bedrock_agentcore.memory.MemoryClient", return_value=mock_client),
            caplog.at_level(logging.DEBUG, logger="workshop_agent.memory.agentcore_memory"),
        ):
            result = list_sessions(memory_id="mem-123", region="us-east-1", actor_id="alice")
        assert result == []
        error_records = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert not error_records, "Expected no ERROR logs for fresh-actor ResourceNotFoundException"
        debug_records = [r for r in caplog.records if r.levelno == logging.DEBUG]
        assert any("No sessions yet" in r.message for r in debug_records)

    def test_access_denied_returns_empty_logs_error(self, caplog: pytest.LogCaptureFixture) -> None:
        mock_client = MagicMock()
        mock_client.list_sessions.side_effect = _make_client_error(
            "AccessDeniedException", "User is not authorized"
        )
        with (
            patch("bedrock_agentcore.memory.MemoryClient", return_value=mock_client),
            caplog.at_level(logging.DEBUG, logger="workshop_agent.memory.agentcore_memory"),
        ):
            result = list_sessions(memory_id="mem-123", region="us-east-1", actor_id="alice")
        assert result == []
        error_records = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert error_records, "Expected ERROR log for non-actor ClientError"


class TestGetSessionHistory:
    def test_no_memory_id_returns_empty(self) -> None:
        result = get_session_history(
            memory_id="",
            thread_id="t1",
            region="us-east-1",
            actor_id="alice",
        )
        assert result == []

    def test_no_actor_id_returns_empty(self) -> None:
        result = get_session_history(
            memory_id="mem-1",
            thread_id="t1",
            region="us-east-1",
            actor_id="",
        )
        assert result == []

    def test_returns_events_from_client(self) -> None:
        mock_client = MagicMock()
        mock_client.list_events.return_value = [{"event": "msg1"}, {"event": "msg2"}]
        with patch("bedrock_agentcore.memory.MemoryClient", return_value=mock_client):
            result = get_session_history(
                memory_id="mem-123",
                thread_id="t1",
                region="us-east-1",
                actor_id="alice",
            )
        assert len(result) == 2

    def test_exception_returns_empty(self) -> None:
        with patch(
            "bedrock_agentcore.memory.MemoryClient",
            side_effect=Exception("auth error"),
        ):
            result = get_session_history(
                memory_id="mem-123",
                thread_id="t1",
                region="us-east-1",
                actor_id="alice",
            )
        assert result == []

    def test_actor_not_found_returns_empty_no_error_log(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        mock_client = MagicMock()
        mock_client.list_events.side_effect = _make_client_error(
            "ResourceNotFoundException", "Actor alice not found"
        )
        with (
            patch("bedrock_agentcore.memory.MemoryClient", return_value=mock_client),
            caplog.at_level(logging.DEBUG, logger="workshop_agent.memory.agentcore_memory"),
        ):
            result = get_session_history(
                memory_id="mem-123", thread_id="t1", region="us-east-1", actor_id="alice"
            )
        assert result == []
        error_records = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert not error_records, "Expected no ERROR logs for fresh-actor ResourceNotFoundException"
        debug_records = [r for r in caplog.records if r.levelno == logging.DEBUG]
        assert any("No sessions yet" in r.message for r in debug_records)

    def test_access_denied_returns_empty_logs_error(self, caplog: pytest.LogCaptureFixture) -> None:
        mock_client = MagicMock()
        mock_client.list_events.side_effect = _make_client_error(
            "AccessDeniedException", "User is not authorized"
        )
        with (
            patch("bedrock_agentcore.memory.MemoryClient", return_value=mock_client),
            caplog.at_level(logging.DEBUG, logger="workshop_agent.memory.agentcore_memory"),
        ):
            result = get_session_history(
                memory_id="mem-123", thread_id="t1", region="us-east-1", actor_id="alice"
            )
        assert result == []
        error_records = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert error_records, "Expected ERROR log for non-actor ClientError"

    def test_passes_correct_session_id(self) -> None:
        mock_client = MagicMock()
        mock_client.list_events.return_value = []
        with patch("bedrock_agentcore.memory.MemoryClient", return_value=mock_client):
            get_session_history(
                memory_id="mem-abc",
                thread_id="my-thread",
                region="us-east-1",
                actor_id="alice",
            )
        mock_client.list_events.assert_called_once_with(
            memory_id="mem-abc",
            session_id="my-thread",
            actor_id="alice",
        )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
