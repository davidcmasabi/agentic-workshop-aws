"""Tests for evals/run_eval.py — no AWS credentials required.

All WorkshopAgent and LLM calls are mocked.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Generator
from unittest.mock import MagicMock, patch

import pytest

# Ensure both src/ and repo root are importable
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from evals.run_eval import (
    _aggregate_criterion_scores,
    _build_summary,
    _judge_single_case,
    _load_dataset,
)


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------


@pytest.fixture()
def tmp_jsonl(tmp_path: Path) -> Path:
    """Write a minimal two-case JSONL file and return its path.

    Args:
        tmp_path: Pytest tmp_path fixture.

    Returns:
        Path to the JSONL file.
    """
    data = [
        {"id": "t1", "input": "What is 2+2?", "expected": "4"},
        {"id": "t2", "input": "Say hello", "expected": "Hello!"},
    ]
    p = tmp_path / "dataset.jsonl"
    p.write_text("\n".join(json.dumps(d) for d in data), encoding="utf-8")
    return p


@pytest.fixture()
def sample_criteria() -> list[dict]:
    """Return a minimal criteria list.

    Returns:
        List with helpfulness and accuracy criteria.
    """
    return [
        {"name": "helpfulness", "description": "Is it helpful?"},
        {"name": "accuracy", "description": "Is it accurate?"},
    ]


@pytest.fixture()
def sample_results(sample_criteria: list[dict]) -> list[dict]:
    """Return sample per-case result dicts.

    Args:
        sample_criteria: Criteria fixture.

    Returns:
        Two result dicts.
    """
    return [
        {
            "case_id": "t1",
            "scores": [
                {"criterion": "helpfulness", "score": 4, "rationale": "Good"},
                {"criterion": "accuracy", "score": 5, "rationale": "Perfect"},
            ],
            "overall_score": 4.5,
            "passed": True,
        },
        {
            "case_id": "t2",
            "scores": [
                {"criterion": "helpfulness", "score": 3, "rationale": "OK"},
                {"criterion": "accuracy", "score": 2, "rationale": "Off"},
            ],
            "overall_score": 2.5,
            "passed": False,
        },
    ]


# ---------------------------------------------------------------------------
# _load_dataset
# ---------------------------------------------------------------------------


class TestLoadDataset:
    def test_loads_valid_jsonl(self, tmp_jsonl: Path) -> None:
        cases = _load_dataset(str(tmp_jsonl))
        assert len(cases) == 2
        assert cases[0]["id"] == "t1"
        assert cases[1]["input"] == "Say hello"

    def test_raises_on_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            _load_dataset(str(tmp_path / "nonexistent.jsonl"))

    def test_skips_blank_lines(self, tmp_path: Path) -> None:
        p = tmp_path / "d.jsonl"
        p.write_text('{"id":"a","input":"q","expected":"e"}\n\n\n', encoding="utf-8")
        cases = _load_dataset(str(p))
        assert len(cases) == 1


# ---------------------------------------------------------------------------
# _aggregate_criterion_scores
# ---------------------------------------------------------------------------


class TestAggregateCriterionScores:
    def test_averages_correctly(
        self, sample_results: list[dict], sample_criteria: list[dict]
    ) -> None:
        names = [c["name"] for c in sample_criteria]
        avgs = _aggregate_criterion_scores(sample_results, names)
        assert avgs["helpfulness"] == pytest.approx(3.5)
        assert avgs["accuracy"] == pytest.approx(3.5)

    def test_missing_criterion_gives_zero(self, sample_results: list[dict]) -> None:
        avgs = _aggregate_criterion_scores(sample_results, ["unknown"])
        assert avgs["unknown"] == 0.0

    def test_empty_results_gives_zero(self, sample_criteria: list[dict]) -> None:
        names = [c["name"] for c in sample_criteria]
        avgs = _aggregate_criterion_scores([], names)
        assert all(v == 0.0 for v in avgs.values())


# ---------------------------------------------------------------------------
# _build_summary
# ---------------------------------------------------------------------------


class TestBuildSummary:
    def test_passed_when_above_threshold(
        self, sample_results: list[dict], sample_criteria: list[dict]
    ) -> None:
        names = [c["name"] for c in sample_criteria]
        avgs = _aggregate_criterion_scores(sample_results, names)
        summary = _build_summary(sample_results, avgs, pass_threshold=3.0, elapsed_seconds=5.0)
        assert summary["passed"] is True

    def test_failed_when_below_threshold(
        self, sample_results: list[dict], sample_criteria: list[dict]
    ) -> None:
        names = [c["name"] for c in sample_criteria]
        avgs = _aggregate_criterion_scores(sample_results, names)
        summary = _build_summary(sample_results, avgs, pass_threshold=4.0, elapsed_seconds=5.0)
        assert summary["passed"] is False

    def test_summary_contains_required_keys(
        self, sample_results: list[dict], sample_criteria: list[dict]
    ) -> None:
        names = [c["name"] for c in sample_criteria]
        avgs = _aggregate_criterion_scores(sample_results, names)
        summary = _build_summary(sample_results, avgs, 3.5, 12.0)
        for key in ("total_cases", "overall_average", "criterion_averages", "passed", "elapsed_seconds"):
            assert key in summary

    def test_total_cases_matches_results_count(
        self, sample_results: list[dict], sample_criteria: list[dict]
    ) -> None:
        names = [c["name"] for c in sample_criteria]
        avgs = _aggregate_criterion_scores(sample_results, names)
        summary = _build_summary(sample_results, avgs, 3.5, 1.0)
        assert summary["total_cases"] == 2


# ---------------------------------------------------------------------------
# _judge_single_case
# ---------------------------------------------------------------------------


class TestJudgeSingleCase:
    def test_returns_result_dict(self, sample_criteria: list[dict]) -> None:
        case = {"id": "x1", "input": "hello", "expected": "hi"}
        agent_answer = "hello there"

        mock_score = MagicMock()
        mock_score.model_dump.return_value = {
            "criterion": "helpfulness",
            "score": 4,
            "rationale": "Good",
        }
        mock_judge_result = MagicMock()
        mock_judge_result.case_id = "x1"
        mock_judge_result.scores = [mock_score]
        mock_judge_result.overall_score = 4.0

        with patch("evals.run_eval.judge_case", return_value=mock_judge_result):
            result = _judge_single_case(case, agent_answer, sample_criteria, "haiku")

        assert result["case_id"] == "x1"
        assert result["question"] == "hello"
        assert result["actual"] == "hello there"
        assert isinstance(result["scores"], list)
        assert result["overall_score"] == 4.0

    def test_passes_correct_args_to_judge(self, sample_criteria: list[dict]) -> None:
        case = {"id": "y1", "input": "test q", "expected": "test e"}

        mock_score = MagicMock()
        mock_score.model_dump.return_value = {"criterion": "helpfulness", "score": 3, "rationale": "ok"}
        mock_judge_result = MagicMock()
        mock_judge_result.case_id = "y1"
        mock_judge_result.scores = [mock_score]
        mock_judge_result.overall_score = 3.0

        with patch("evals.run_eval.judge_case", return_value=mock_judge_result) as mock_jc:
            _judge_single_case(case, "answer text", sample_criteria, "sonnet-4.6")
            mock_jc.assert_called_once_with(
                case_id="y1",
                question="test q",
                expected="test e",
                actual="answer text",
                criteria=sample_criteria,
                judge_model_id="sonnet-4.6",
            )


# ---------------------------------------------------------------------------
# run_evaluation (integration-level, fully mocked)
# ---------------------------------------------------------------------------


class TestRunEvaluation:
    def test_returns_summary_dict(self, tmp_jsonl: Path, tmp_path: Path) -> None:
        """run_evaluation() returns a dict with required keys when everything is mocked."""
        from workshop_agent.config.schemas import EvalCriterion, JudgeConfig

        judge_cfg = JudgeConfig(
            dataset=str(tmp_jsonl),
            judge_model="haiku",
            criteria=[
                EvalCriterion(name="helpfulness", description="helpful"),
                EvalCriterion(name="accuracy", description="accurate"),
            ],
            pass_threshold=3.5,
        )

        mock_score = MagicMock()
        mock_score.model_dump.return_value = {"criterion": "helpfulness", "score": 4, "rationale": "ok"}
        mock_judge_result = MagicMock()
        mock_judge_result.case_id = "t1"
        mock_judge_result.scores = [mock_score]
        mock_judge_result.overall_score = 4.0

        mock_agent = MagicMock()
        mock_agent.invoke.return_value = "mock agent answer"

        with (
            patch("evals.run_eval.load_judge_config", return_value=judge_cfg),
            patch("evals.run_eval._build_agent", return_value=mock_agent),
            patch("evals.run_eval.judge_case", return_value=mock_judge_result),
            patch("evals.run_eval._REPO_ROOT", tmp_path),
        ):
            from evals.run_eval import run_evaluation

            summary = run_evaluation()

        assert "total_cases" in summary
        assert "overall_average" in summary
        assert "passed" in summary
        assert "json_report_path" in summary
        assert "markdown_report_path" in summary

    def test_json_report_written(self, tmp_jsonl: Path, tmp_path: Path) -> None:
        """Verifies the JSON report file is created."""
        from workshop_agent.config.schemas import EvalCriterion, JudgeConfig

        judge_cfg = JudgeConfig(
            dataset=str(tmp_jsonl),
            judge_model="haiku",
            criteria=[EvalCriterion(name="helpfulness", description="helpful")],
            pass_threshold=3.0,
        )

        mock_score = MagicMock()
        mock_score.model_dump.return_value = {"criterion": "helpfulness", "score": 5, "rationale": "great"}
        mock_judge_result = MagicMock()
        mock_judge_result.case_id = "t1"
        mock_judge_result.scores = [mock_score]
        mock_judge_result.overall_score = 5.0

        mock_agent = MagicMock()
        mock_agent.invoke.return_value = "good answer"

        with (
            patch("evals.run_eval.load_judge_config", return_value=judge_cfg),
            patch("evals.run_eval._build_agent", return_value=mock_agent),
            patch("evals.run_eval.judge_case", return_value=mock_judge_result),
            patch("evals.run_eval._REPO_ROOT", tmp_path),
        ):
            from evals.run_eval import run_evaluation

            summary = run_evaluation()

        json_path = Path(summary["json_report_path"])
        assert json_path.exists()
        content = json.loads(json_path.read_text())
        assert "summary" in content
        assert "results" in content

    def test_markdown_report_written(self, tmp_jsonl: Path, tmp_path: Path) -> None:
        """Verifies the Markdown report file is created."""
        from workshop_agent.config.schemas import EvalCriterion, JudgeConfig

        judge_cfg = JudgeConfig(
            dataset=str(tmp_jsonl),
            judge_model="haiku",
            criteria=[EvalCriterion(name="accuracy", description="accurate")],
            pass_threshold=3.0,
        )

        mock_score = MagicMock()
        mock_score.model_dump.return_value = {"criterion": "accuracy", "score": 4, "rationale": "good"}
        mock_judge_result = MagicMock()
        mock_judge_result.case_id = "t1"
        mock_judge_result.scores = [mock_score]
        mock_judge_result.overall_score = 4.0

        mock_agent = MagicMock()
        mock_agent.invoke.return_value = "accurate answer"

        with (
            patch("evals.run_eval.load_judge_config", return_value=judge_cfg),
            patch("evals.run_eval._build_agent", return_value=mock_agent),
            patch("evals.run_eval.judge_case", return_value=mock_judge_result),
            patch("evals.run_eval._REPO_ROOT", tmp_path),
        ):
            from evals.run_eval import run_evaluation

            summary = run_evaluation()

        md_path = Path(summary["markdown_report_path"])
        assert md_path.exists()
        text = md_path.read_text()
        assert "Evaluation Report" in text


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
