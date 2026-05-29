"""Tests for mode-switching (local vs remote) in evals/run_eval.py.

No real AWS or LLM calls are made — all agent and judge interactions are mocked.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from evals.run_eval import _build_agent


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def tmp_dataset(tmp_path: Path) -> Path:
    """Write a minimal single-case YAML dataset and return its path.

    Args:
        tmp_path: Pytest tmp_path fixture.

    Returns:
        Path to the YAML file.
    """
    import yaml as _yaml

    data = [{"id": "m1", "input": "What is the capital of France?", "expected": "Paris"}]
    p = tmp_path / "mode_dataset.yaml"
    p.write_text(_yaml.safe_dump(data), encoding="utf-8")
    return p


@pytest.fixture()
def minimal_judge_config(tmp_dataset: Path):
    """Return a minimal JudgeConfig pointing at tmp_dataset.

    Args:
        tmp_dataset: Fixture providing dataset path.

    Returns:
        JudgeConfig instance.
    """
    from workshop_agent.config.schemas import EvalCriterion, JudgeConfig

    return JudgeConfig(
        dataset=str(tmp_dataset),
        judge_model="haiku",
        criteria=[EvalCriterion(name="accuracy", description="Is it accurate?")],
        pass_threshold=3.0,
    )


@pytest.fixture()
def mock_judge_result() -> MagicMock:
    """Return a mock judge result for a single case.

    Returns:
        MagicMock mimicking a judge result object.
    """
    mock_score = MagicMock()
    mock_score.model_dump.return_value = {"criterion": "accuracy", "score": 4, "rationale": "good"}
    result = MagicMock()
    result.case_id = "m1"
    result.scores = [mock_score]
    result.overall_score = 4.0
    return result


# ---------------------------------------------------------------------------
# _build_agent mode dispatch
# ---------------------------------------------------------------------------


class TestBuildAgentMode:
    def test_local_mode_returns_workshop_agent(self) -> None:
        """_build_agent(mode='local') constructs a WorkshopAgent via from_env."""
        mock_wa_instance = MagicMock()
        with patch("workshop_agent.WorkshopAgent") as mock_cls:
            mock_cls.from_env.return_value = mock_wa_instance
            agent = _build_agent(model_override=None, mode="local")
            mock_cls.from_env.assert_called_once_with(model_override=None)
        assert agent is mock_wa_instance

    def test_remote_mode_returns_remote_agent(self) -> None:
        """_build_agent(mode='remote') constructs a RemoteWorkshopAgent."""
        mock_remote_instance = MagicMock(name="remote_instance")
        mock_remote_cls = MagicMock()
        mock_remote_cls.from_env.return_value = mock_remote_instance

        with patch("workshop_agent.remote.RemoteWorkshopAgent", mock_remote_cls):
            agent = _build_agent(model_override=None, mode="remote")
            mock_remote_cls.from_env.assert_called_once()
        assert agent is mock_remote_instance

    def test_remote_mode_ignores_model_override(self, caplog: pytest.LogCaptureFixture) -> None:
        """_build_agent(mode='remote') logs a warning when model_override is set."""
        mock_remote_cls = MagicMock()
        mock_remote_cls.from_env.return_value = MagicMock()

        with (
            patch("workshop_agent.remote.RemoteWorkshopAgent", mock_remote_cls),
            caplog.at_level(logging.INFO, logger="evals.run_eval"),
        ):
            _build_agent(model_override="haiku", mode="remote")

        assert any("ignored" in record.message for record in caplog.records)

    def test_local_mode_passes_model_override(self) -> None:
        """_build_agent(mode='local') forwards model_override to WorkshopAgent.from_env."""
        mock_instance = MagicMock()
        with patch("workshop_agent.WorkshopAgent") as mock_cls:
            mock_cls.from_env.return_value = mock_instance
            _build_agent(model_override="sonnet-4.6", mode="local")
            mock_cls.from_env.assert_called_once_with(model_override="sonnet-4.6")


# ---------------------------------------------------------------------------
# run_evaluation summary["mode"] field
# ---------------------------------------------------------------------------


class TestRunEvaluationMode:
    def _run_with_mocks(
        self,
        tmp_path: Path,
        minimal_judge_config,
        mock_judge_result: MagicMock,
        mode: str,
    ) -> dict:
        """Helper to run run_evaluation with all external calls mocked.

        Args:
            tmp_path: Pytest tmp_path for report directory.
            minimal_judge_config: Fixture providing the JudgeConfig.
            mock_judge_result: Fixture providing judge result mock.
            mode: Mode string to pass to run_evaluation.

        Returns:
            Summary dict from run_evaluation.
        """
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = "Paris"

        with (
            patch("evals.run_eval.load_judge_config", return_value=minimal_judge_config),
            patch("evals.run_eval._build_agent", return_value=mock_agent),
            patch("evals.run_eval.judge_case", return_value=mock_judge_result),
            patch("evals.run_eval._REPO_ROOT", tmp_path),
        ):
            from evals.run_eval import run_evaluation

            return run_evaluation(mode=mode)

    def test_local_mode_recorded_in_summary(
        self,
        tmp_path: Path,
        tmp_dataset: Path,
        minimal_judge_config,
        mock_judge_result: MagicMock,
    ) -> None:
        """summary['mode'] equals 'local' when mode='local' is passed."""
        summary = self._run_with_mocks(tmp_path, minimal_judge_config, mock_judge_result, "local")
        assert summary["mode"] == "local"

    def test_remote_mode_recorded_in_summary(
        self,
        tmp_path: Path,
        tmp_dataset: Path,
        minimal_judge_config,
        mock_judge_result: MagicMock,
    ) -> None:
        """summary['mode'] equals 'remote' when mode='remote' is passed."""
        summary = self._run_with_mocks(tmp_path, minimal_judge_config, mock_judge_result, "remote")
        assert summary["mode"] == "remote"

    def test_build_agent_called_with_correct_mode(
        self,
        tmp_path: Path,
        minimal_judge_config,
        mock_judge_result: MagicMock,
    ) -> None:
        """_build_agent is called with the mode argument that run_evaluation received."""
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = "answer"

        with (
            patch("evals.run_eval.load_judge_config", return_value=minimal_judge_config),
            patch("evals.run_eval._build_agent", return_value=mock_agent) as mock_build,
            patch("evals.run_eval.judge_case", return_value=mock_judge_result),
            patch("evals.run_eval._REPO_ROOT", tmp_path),
        ):
            from evals.run_eval import run_evaluation

            run_evaluation(mode="remote")

        mock_build.assert_called_once_with(model_override=None, mode="remote")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
