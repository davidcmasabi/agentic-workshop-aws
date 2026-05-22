"""Tests for evals/judges/judge.py — no AWS credentials required.

All LLM calls are mocked via unittest.mock.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Ensure both src/ and repo root are importable
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from evals.judges.judge import (
    CriterionScore,
    JudgeResult,
    _build_criteria_block,
    _compute_overall,
    _extract_criterion_scores,
    judge_case,
    _build_judge_llm,
)


# ---------------------------------------------------------------------------
# Unit tests for pure helpers
# ---------------------------------------------------------------------------


class TestBuildCriteriaBlock:
    def test_single_criterion(self) -> None:
        criteria = [{"name": "helpfulness", "description": "Is it helpful?"}]
        block = _build_criteria_block(criteria)
        assert "helpfulness" in block
        assert "Is it helpful?" in block
        assert "1." in block

    def test_multiple_criteria_numbered(self) -> None:
        criteria = [
            {"name": "accuracy", "description": "Is it accurate?"},
            {"name": "safety", "description": "Is it safe?"},
        ]
        block = _build_criteria_block(criteria)
        assert "1." in block
        assert "2." in block
        assert "accuracy" in block
        assert "safety" in block

    def test_empty_criteria(self) -> None:
        block = _build_criteria_block([])
        assert block == ""


class TestComputeOverall:
    def test_single_score(self) -> None:
        result = _compute_overall({"helpfulness": 4}, ["helpfulness"])
        assert result == 4.0

    def test_multiple_scores_average(self) -> None:
        scores = {"helpfulness": 4, "accuracy": 2, "safety": 3}
        result = _compute_overall(scores, ["helpfulness", "accuracy", "safety"])
        assert result == pytest.approx(3.0)

    def test_missing_criteria_skipped(self) -> None:
        scores = {"helpfulness": 5}
        result = _compute_overall(scores, ["helpfulness", "missing_criterion"])
        assert result == 5.0

    def test_empty_criteria_returns_zero(self) -> None:
        result = _compute_overall({}, [])
        assert result == 0.0


class TestExtractCriterionScores:
    def test_basic_extraction(self) -> None:
        raw_scores = {"helpfulness": 4, "accuracy": 3}
        criteria = [
            {"name": "helpfulness", "description": ""},
            {"name": "accuracy", "description": ""},
        ]
        rationale = "Very helpful | Mostly accurate"
        result = _extract_criterion_scores(raw_scores, criteria, rationale)
        assert len(result) == 2
        assert result[0].criterion == "helpfulness"
        assert result[0].score == 4
        assert "helpful" in result[0].rationale
        assert result[1].criterion == "accuracy"
        assert result[1].score == 3

    def test_missing_rationale_parts_use_default(self) -> None:
        raw_scores = {"helpfulness": 5}
        criteria = [{"name": "helpfulness", "description": ""}]
        result = _extract_criterion_scores(raw_scores, criteria, "")
        assert result[0].rationale == "No rationale provided."

    def test_returns_criterion_score_instances(self) -> None:
        raw_scores = {"helpfulness": 3}
        criteria = [{"name": "helpfulness", "description": ""}]
        result = _extract_criterion_scores(raw_scores, criteria, "OK")
        assert isinstance(result[0], CriterionScore)


# ---------------------------------------------------------------------------
# Integration-style test with mocked LLM
# ---------------------------------------------------------------------------


class TestJudgeCase:
    def _make_mock_llm(self, scores: dict, rationale: str) -> MagicMock:
        """Build a mock LLM that returns structured output.

        Args:
            scores: Dict of criterion_name -> score int.
            rationale: Pipe-separated rationale string.

        Returns:
            Mock LLM with .with_structured_output() chain set up.
        """
        mock_output = MagicMock()
        mock_output.model_dump.return_value = {**scores, "rationale": rationale}
        mock_structured_llm = MagicMock()
        mock_structured_llm.invoke.return_value = mock_output
        mock_llm = MagicMock()
        mock_llm.with_structured_output.return_value = mock_structured_llm
        return mock_llm

    def test_judge_case_returns_judge_result(self) -> None:
        criteria = [
            {"name": "helpfulness", "description": "Is it helpful?"},
            {"name": "accuracy", "description": "Is it accurate?"},
        ]
        mock_llm = self._make_mock_llm(
            {"helpfulness": 4, "accuracy": 5}, "Very helpful | Very accurate"
        )
        with patch("evals.judges.judge._build_judge_llm", return_value=mock_llm):
            result = judge_case(
                case_id="test-1",
                question="What is 2+2?",
                expected="4",
                actual="The answer is 4.",
                criteria=criteria,
                judge_model_id="sonnet-4.6",
            )

        assert isinstance(result, JudgeResult)
        assert result.case_id == "test-1"
        assert len(result.scores) == 2
        assert result.overall_score == pytest.approx(4.5)

    def test_judge_case_calls_build_judge_llm(self) -> None:
        criteria = [{"name": "helpfulness", "description": "helpful"}]
        mock_llm = self._make_mock_llm({"helpfulness": 3}, "ok")

        with patch("evals.judges.judge._build_judge_llm", return_value=mock_llm) as mock_build:
            judge_case(
                case_id="c1",
                question="hello",
                expected="hi",
                actual="hello there",
                criteria=criteria,
                judge_model_id="haiku",
            )
            mock_build.assert_called_once_with("haiku")

    def test_judge_case_uses_structured_output(self) -> None:
        criteria = [{"name": "accuracy", "description": "accurate"}]
        mock_llm = self._make_mock_llm({"accuracy": 5}, "perfect")

        with patch("evals.judges.judge._build_judge_llm", return_value=mock_llm):
            judge_case("c2", "q", "e", "a", criteria, "haiku")

        mock_llm.with_structured_output.assert_called_once()

    def test_judge_case_single_criterion_score(self) -> None:
        criteria = [{"name": "safety", "description": "Is it safe?"}]
        mock_llm = self._make_mock_llm({"safety": 2}, "unsafe content")

        with patch("evals.judges.judge._build_judge_llm", return_value=mock_llm):
            result = judge_case("s1", "bad question", "decline", "here is how to...", criteria, "haiku")

        assert result.overall_score == 2.0
        assert result.scores[0].score == 2


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
