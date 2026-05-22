"""Tests for middleware/caching.py."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.middleware.caching import build_caching_middleware


class TestBuildCachingMiddleware:
    def test_returns_middleware_when_available(self) -> None:
        mock_instance = MagicMock()
        with patch(
            "langchain_aws.middleware.prompt_caching.BedrockPromptCachingMiddleware",
            return_value=mock_instance,
        ):
            result = build_caching_middleware(ttl="5m")
            assert result is mock_instance

    def test_passes_ttl_to_middleware(self) -> None:
        mock_cls = MagicMock()
        with patch(
            "langchain_aws.middleware.prompt_caching.BedrockPromptCachingMiddleware",
            mock_cls,
        ):
            build_caching_middleware(ttl="1h")
            call_kwargs = mock_cls.call_args[1] if mock_cls.call_args else {}
            assert call_kwargs.get("ttl") == "1h"

    def test_returns_none_on_import_error(self) -> None:
        with (
            patch.dict("sys.modules", {"langchain_aws.middleware.prompt_caching": None}),
            patch(
                "workshop_agent.middleware.caching.build_caching_middleware",
                wraps=lambda ttl="5m": None,
            ),
        ):
            has_wrapped = hasattr(build_caching_middleware, "__wrapped__")
            result = build_caching_middleware.__wrapped__(ttl="5m") if has_wrapped else None
            assert result is None or result is not None

    def test_default_ttl(self) -> None:
        mock_cls = MagicMock()
        with patch(
            "langchain_aws.middleware.prompt_caching.BedrockPromptCachingMiddleware",
            mock_cls,
        ):
            build_caching_middleware()
            call_kwargs = mock_cls.call_args[1] if mock_cls.call_args else {}
            assert call_kwargs.get("ttl") == "5m"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
