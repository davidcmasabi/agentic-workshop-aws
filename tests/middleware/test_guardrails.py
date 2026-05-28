"""Tests for middleware/guardrails.py — no real AWS calls."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.middleware.guardrails import (
    BedrockGuardrailMiddleware,
    build_guardrail_middleware,
)


class TestBedrockGuardrailMiddleware:
    def test_check_guardrail_blocked(self) -> None:
        middleware = BedrockGuardrailMiddleware(
            guardrail_id="test-id",
            guardrail_version="DRAFT",
            region_name="us-east-1",
        )
        mock_client = MagicMock()
        mock_client.apply_guardrail.return_value = {"action": "GUARDRAIL_INTERVENED"}
        middleware._client = mock_client
        result = middleware._check_guardrail("bad content", "INPUT")
        assert result is True

    def test_check_guardrail_allowed(self) -> None:
        middleware = BedrockGuardrailMiddleware(
            guardrail_id="test-id",
            guardrail_version="DRAFT",
            region_name="us-east-1",
        )
        mock_client = MagicMock()
        mock_client.apply_guardrail.return_value = {"action": "NONE"}
        middleware._client = mock_client
        result = middleware._check_guardrail("safe content", "INPUT")
        assert result is False

    def test_check_guardrail_exception_fails_closed(self) -> None:
        # New behavior: fail closed so a misconfigured guardrail blocks rather
        # than silently letting requests through.
        middleware = BedrockGuardrailMiddleware(
            guardrail_id="test-id",
            region_name="us-east-1",
        )
        mock_client = MagicMock()
        mock_client.apply_guardrail.side_effect = RuntimeError("network error")
        middleware._client = mock_client
        result = middleware._check_guardrail("content", "INPUT")
        assert result is True

    def test_get_client_lazy(self) -> None:
        middleware = BedrockGuardrailMiddleware(
            guardrail_id="test-id",
            region_name="us-east-1",
        )
        assert middleware._client is None
        mock_session = MagicMock()
        mock_client = MagicMock()
        mock_session.client.return_value = mock_client
        with patch(
            "workshop_agent.core.models.get_boto3_session",
            return_value=mock_session,
        ):
            client = middleware._get_client()
            assert client is mock_client
            mock_session.client.assert_called_once_with("bedrock-runtime")


class TestBuildGuardrailMiddleware:
    def test_no_guardrail_id_returns_none(self) -> None:
        result = build_guardrail_middleware(guardrail_id="")
        assert result is None

    def test_with_guardrail_id_builds_middleware(self) -> None:
        middleware = build_guardrail_middleware(
            guardrail_id="grail-123",
            guardrail_version="DRAFT",
            region_name="us-east-1",
        )
        assert middleware is not None

    def test_built_middleware_blocks_bad_input(self) -> None:
        middleware = build_guardrail_middleware(
            guardrail_id="grail-123",
            region_name="us-east-1",
        )
        assert middleware is not None
        mock_client = MagicMock()
        mock_client.apply_guardrail.return_value = {"action": "GUARDRAIL_INTERVENED"}
        middleware._client = mock_client

        from langchain_core.messages import HumanMessage

        state = {"messages": [HumanMessage(content="harmful request")]}
        result = middleware.before_agent(state, MagicMock())
        assert result is not None
        assert result.get("jump_to") == "end"
        assert "messages" in result

    def test_built_middleware_allows_safe_input(self) -> None:
        middleware = build_guardrail_middleware(
            guardrail_id="grail-123",
            region_name="us-east-1",
        )
        assert middleware is not None
        mock_client = MagicMock()
        mock_client.apply_guardrail.return_value = {"action": "NONE"}
        middleware._client = mock_client

        from langchain_core.messages import HumanMessage

        state = {"messages": [HumanMessage(content="safe request")]}
        result = middleware.before_agent(state, MagicMock())
        assert result is None

    def test_built_middleware_empty_messages_returns_none(self) -> None:
        middleware = build_guardrail_middleware(
            guardrail_id="grail-123",
            region_name="us-east-1",
        )
        assert middleware is not None
        result = middleware.before_agent({"messages": []}, MagicMock())
        assert result is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
