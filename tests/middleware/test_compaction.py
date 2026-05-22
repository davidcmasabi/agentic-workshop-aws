"""Tests for middleware/compaction.py — no real AWS calls."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.middleware.compaction import build_compaction_middleware


class TestBuildCompactionMiddleware:
    def test_disabled_when_trigger_zero(self) -> None:
        result = build_compaction_middleware(trigger_messages=0)
        assert result is None

    def test_returns_middleware_when_enabled(self) -> None:
        mock_model = MagicMock()
        with patch(
            "workshop_agent.middleware.compaction._build_summarizer",
            return_value=mock_model,
        ):
            result = build_compaction_middleware(
                trigger_messages=50,
                keep_messages=20,
                region="us-east-1",
            )
        assert result is not None

    def test_summarization_middleware_type(self) -> None:
        mock_model = MagicMock()
        with patch(
            "workshop_agent.middleware.compaction._build_summarizer",
            return_value=mock_model,
        ):
            result = build_compaction_middleware(
                trigger_messages=50,
                keep_messages=20,
                region="us-east-1",
            )
        from langchain.agents.middleware import SummarizationMiddleware

        assert isinstance(result, SummarizationMiddleware)

    def test_returns_none_on_import_error(self) -> None:
        with patch(
            "langchain.agents.middleware.SummarizationMiddleware",
            side_effect=ImportError("not available"),
        ):
            result = build_compaction_middleware(trigger_messages=50)
        assert result is None

    def test_negative_trigger_treated_as_disabled(self) -> None:
        result = build_compaction_middleware(trigger_messages=-1)
        assert result is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
