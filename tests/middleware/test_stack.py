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
    UserAwsConfig,
    UserConfig,
)
from workshop_agent.middleware.stack import build_middleware_stack


def _make_configs(
    *,
    guardrail_id: str = "",
    hitl_enabled: bool = False,
    hitl_tools: list[str] | None = None,
) -> tuple[UserConfig, HarnessConfig]:
    """Build minimal config objects for stack tests."""
    user = UserConfig(
        user_name="test-user",
        aws=UserAwsConfig(guardrail_id=guardrail_id),
        human_in_the_loop=HITLConfig(
            enabled=hitl_enabled,
            approval_required_tools=hitl_tools or [],
        ),
    )
    harness = HarnessConfig()
    return user, harness


class TestBuildMiddlewareStack:
    def test_returns_list(self) -> None:
        user, harness = _make_configs()
        result = build_middleware_stack(user, harness)
        assert isinstance(result, list)

    def test_no_guardrail_no_hitl(self) -> None:
        user, harness = _make_configs()
        result = build_middleware_stack(user, harness)
        assert isinstance(result, list)
        names = [type(m).__name__ for m in result]
        assert "_GuardrailMiddleware" not in names

    def test_caching_always_included(self) -> None:
        user, harness = _make_configs()
        mock_caching = MagicMock()
        with patch(
            "workshop_agent.middleware.caching.build_caching_middleware",
            return_value=mock_caching,
        ):
            result = build_middleware_stack(user, harness)
            assert mock_caching in result

    def test_fallback_included_when_provided(self) -> None:
        user, harness = _make_configs()
        fake_fallback_model = MagicMock()
        mock_fallback_mw = MagicMock()
        with patch(
            "workshop_agent.middleware.fallback.build_fallback_middleware",
            return_value=mock_fallback_mw,
        ):
            result = build_middleware_stack(user, harness, fallback_model=fake_fallback_model)
            assert mock_fallback_mw in result

    def test_hitl_included_when_enabled_with_tools(self) -> None:
        user, harness = _make_configs(
            hitl_enabled=True,
            hitl_tools=["dangerous_tool"],
        )
        mock_hitl = MagicMock()
        with patch(
            "workshop_agent.middleware.hitl.build_hitl_middleware",
            return_value=mock_hitl,
        ):
            result = build_middleware_stack(user, harness)
            assert mock_hitl in result

    def test_order_caching_before_token_tracking(self) -> None:
        user, harness = _make_configs()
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
            result = build_middleware_stack(user, harness)
            if mock_caching in result and mock_tracking in result:
                assert result.index(mock_caching) < result.index(mock_tracking)

    def test_compaction_between_guardrail_and_caching(self) -> None:
        user, harness = _make_configs()
        mock_compaction = MagicMock(name="compaction")
        mock_caching = MagicMock(name="caching")
        with (
            patch(
                "workshop_agent.middleware.compaction.build_compaction_middleware",
                return_value=mock_compaction,
            ),
            patch(
                "workshop_agent.middleware.caching.build_caching_middleware",
                return_value=mock_caching,
            ),
        ):
            result = build_middleware_stack(user, harness)
            assert mock_compaction in result
            assert mock_caching in result
            assert result.index(mock_compaction) < result.index(mock_caching)

    def test_compaction_disabled_when_trigger_zero(self) -> None:
        user, harness = _make_configs()
        harness.agent.compaction_trigger_messages = 0
        with patch(
            "workshop_agent.middleware.compaction.build_compaction_middleware",
            return_value=None,
        ) as mock_build:
            result = build_middleware_stack(user, harness)
            mock_build.assert_called_once()
            assert all(
                getattr(m, "name", None) != "compaction" for m in result
            )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
