"""Tests for memory/long_term.py — all AWS calls mocked."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.memory.long_term import (
    build_long_term_tools,
    ensure_strategies,
)


class TestEnsureStrategies:
    def test_skips_unknown_strategies(self) -> None:
        mock_client = MagicMock()
        mock_client.get_memory_strategies.return_value = []
        with patch(
            "bedrock_agentcore.memory.MemoryClient",
            return_value=mock_client,
        ):
            ensure_strategies("mem-1", "us-east-1", ["bogus"], "ws-memory")
        mock_client.add_user_preference_strategy_and_wait.assert_not_called()

    def test_attaches_each_requested_strategy(self) -> None:
        mock_client = MagicMock()
        mock_client.get_memory_strategies.return_value = []
        with patch(
            "bedrock_agentcore.memory.MemoryClient",
            return_value=mock_client,
        ):
            ensure_strategies(
                "mem-1",
                "us-east-1",
                ["user_preference", "semantic", "summary"],
                "ws-memory",
            )
        mock_client.add_user_preference_strategy_and_wait.assert_called_once()
        mock_client.add_semantic_strategy_and_wait.assert_called_once()
        mock_client.add_summary_strategy_and_wait.assert_called_once()

    def test_idempotent_when_strategy_already_present(self) -> None:
        mock_client = MagicMock()
        mock_client.get_memory_strategies.return_value = [
            {"type": "USER_PREFERENCE"},
        ]
        with patch(
            "bedrock_agentcore.memory.MemoryClient",
            return_value=mock_client,
        ):
            ensure_strategies(
                "mem-1", "us-east-1", ["user_preference"], "ws-memory",
            )
        mock_client.add_user_preference_strategy_and_wait.assert_not_called()


class TestRecallAndRemember:
    def test_recall_returns_no_match_message(self) -> None:
        mock_client = MagicMock()
        mock_client.retrieve_memories.return_value = []
        with patch(
            "bedrock_agentcore.memory.MemoryClient",
            return_value=mock_client,
        ):
            tools = build_long_term_tools(
                memory_id="mem-1",
                region="us-east-1",
                actor_id="ws-memory",
                namespace_prefix="ws-memory",
                top_k=3,
            )
            recall = next(t for t in tools if t.name == "recall_memory")
            result = recall.invoke({"query": "favorite color"})
        assert "No long-term memories" in result

    def test_recall_formats_records(self) -> None:
        mock_client = MagicMock()
        mock_client.retrieve_memories.return_value = [
            {"content": {"text": "user likes teal"}},
        ]
        with patch(
            "bedrock_agentcore.memory.MemoryClient",
            return_value=mock_client,
        ):
            tools = build_long_term_tools(
                memory_id="mem-1",
                region="us-east-1",
                actor_id="ws-memory",
                namespace_prefix="ws-memory",
                top_k=3,
            )
            recall = next(t for t in tools if t.name == "recall_memory")
            result = recall.invoke({"query": "color"})
        assert "teal" in result

    def test_remember_creates_event(self) -> None:
        mock_client = MagicMock()
        with patch(
            "bedrock_agentcore.memory.MemoryClient",
            return_value=mock_client,
        ):
            tools = build_long_term_tools(
                memory_id="mem-1",
                region="us-east-1",
                actor_id="ws-memory",
                namespace_prefix="ws-memory",
                top_k=3,
            )
            remember = next(t for t in tools if t.name == "remember")
            result = remember.invoke({"fact": "user is vegetarian"})
        assert "Saved" in result
        mock_client.create_event.assert_called_once()
        kwargs = mock_client.create_event.call_args.kwargs
        assert kwargs["memory_id"] == "mem-1"
        assert kwargs["actor_id"] == "ws-memory"
        assert kwargs["messages"] == [("user is vegetarian", "USER")]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
