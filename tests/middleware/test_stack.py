"""Tests for middleware/stack.py — no AWS credentials needed."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.config.schemas import (
    HITLConfig,
    HarnessConfig,
    UserConfig,
)
from workshop_agent.config.settings import AgentConfig
from workshop_agent.middleware.stack import build_middleware_stack


def _make_configs(
    *,
    guardrail_id: str = "",
    hitl_enabled: bool = False,
    hitl_tools: list[str] | None = None,
) -> tuple[AgentConfig, UserConfig, HarnessConfig]:
    """Build minimal config objects for stack tests."""
    env = AgentConfig(
        _env_file=None,  # type: ignore[call-arg]
        bedrock_guardrail_id=guardrail_id,
        aws_region="us-east-1",
    )
    user = UserConfig(
        user_name="test-user",
        human_in_the_loop=HITLConfig(
            enabled=hitl_enabled,
            approval_required_tools=hitl_tools or [],
        ),
    )
    harness = HarnessConfig()
    return env, user, harness


class TestBuildMiddlewareStack:
    def test_returns_list(self) -> None:
        env, user, harness = _make_configs()
        result = build_middleware_stack(env, user, harness)
        assert isinstance(result, list)

    def test_no_guardrail_no_hitl(self) -> None:
        env, user, harness = _make_configs()
        result = build_middleware_stack(env, user, harness)
        assert isinstance(result, list)
        names = [type(m).__name__ for m in result]
        assert "_GuardrailMiddleware" not in names

    def test_caching_always_included(self) -> None:
        env, user, harness = _make_configs()
        mock_caching = MagicMock()
        with patch(
            "workshop_agent.middleware.caching.build_caching_middleware",
            return_value=mock_caching,
        ):
            result = build_middleware_stack(env, user, harness)
            assert mock_caching in result

    def test_fallback_included_when_provided(self) -> None:
        env, user, harness = _make_configs()
        fake_fallback_model = MagicMock()
        mock_fallback_mw = MagicMock()
        with patch(
            "workshop_agent.middleware.fallback.build_fallback_middleware",
            return_value=mock_fallback_mw,
        ):
            result = build_middleware_stack(
                env, user, harness, fallback_model=fake_fallback_model
            )
            assert mock_fallback_mw in result

    def test_hitl_included_when_enabled_with_tools(self) -> None:
        env, user, harness = _make_configs(
            hitl_enabled=True,
            hitl_tools=["dangerous_tool"],
        )
        mock_hitl = MagicMock()
        with patch(
            "workshop_agent.middleware.hitl.build_hitl_middleware",
            return_value=mock_hitl,
        ):
            result = build_middleware_stack(env, user, harness)
            assert mock_hitl in result

    def test_order_caching_before_token_tracking(self) -> None:
        env, user, harness = _make_configs()
        mock_caching = MagicMock(name="caching")
        mock_tracking = MagicMock(name="token_tracking")
        with (
            patch(
                "workshop_agent.middleware.caching.build_caching_middleware",
                return_value=mock_caching,
            ),
            patch(
                "workshop_agent.middleware.token_tracking.build_token_tracking_middleware",
                return_value=mock_tracking,
            ),
        ):
            result = build_middleware_stack(env, user, harness)
            if mock_caching in result and mock_tracking in result:
                assert result.index(mock_caching) < result.index(mock_tracking)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
