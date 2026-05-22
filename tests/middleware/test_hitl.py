"""Tests for middleware/hitl.py — no AWS credentials needed."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.middleware.hitl import build_hitl_middleware


class TestBuildHitlMiddleware:
    def test_disabled_returns_none(self) -> None:
        result = build_hitl_middleware(
            approval_required_tools=["deploy"],
            enabled=False,
        )
        assert result is None

    def test_empty_tools_returns_none(self) -> None:
        result = build_hitl_middleware(
            approval_required_tools=[],
            enabled=True,
        )
        assert result is None

    def test_empty_tools_disabled_returns_none(self) -> None:
        result = build_hitl_middleware(
            approval_required_tools=[],
            enabled=False,
        )
        assert result is None

    def test_with_tools_returns_middleware(self) -> None:
        result = build_hitl_middleware(
            approval_required_tools=["dangerous_tool"],
            enabled=True,
        )
        assert result is not None

    def test_returns_something_callable_or_object(self) -> None:
        result = build_hitl_middleware(
            approval_required_tools=["tool_x"],
            enabled=True,
        )
        assert result is not None

    def test_multiple_tools(self) -> None:
        result = build_hitl_middleware(
            approval_required_tools=["deploy", "delete", "send_email"],
            enabled=True,
        )
        assert result is not None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
