"""Tests for list_judge_configs() and judge-config-driven dataset resolution.

No real AWS or LLM calls are made — all agent/judge interactions are mocked.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from evals.run_eval import list_judge_configs


# ---------------------------------------------------------------------------
# list_judge_configs
# ---------------------------------------------------------------------------


class TestListJudgeConfigs:
    def test_returns_both_configs(self) -> None:
        """Both General and Guardrails configs must appear."""
        configs = list_judge_configs()
        labels = [c["label"] for c in configs]
        assert "General" in labels, f"'General' not found in {labels}"
        assert "Guardrails" in labels, f"'Guardrails' not found in {labels}"

    def test_returns_correct_paths(self) -> None:
        """Paths must be repo-relative and point at actual files."""
        configs = list_judge_configs()
        paths = [c["path"] for c in configs]
        assert "configs/eval/judge.yaml" in paths
        assert "configs/eval/guardrails_judge.yaml" in paths

    def test_general_is_first(self) -> None:
        """General/judge.yaml must always be the first entry."""
        configs = list_judge_configs()
        assert configs[0]["label"] == "General"
        assert configs[0]["path"] == "configs/eval/judge.yaml"

    def test_entries_have_required_keys(self) -> None:
        """Each entry must have both 'path' and 'label' keys."""
        configs = list_judge_configs()
        for entry in configs:
            assert "path" in entry, f"Missing 'path' key in {entry}"
            assert "label" in entry, f"Missing 'label' key in {entry}"

    def test_paths_are_relative_strings(self) -> None:
        """Paths must be plain strings (not Path objects) and must be relative."""
        configs = list_judge_configs()
        for entry in configs:
            assert isinstance(entry["path"], str)
            assert not entry["path"].startswith("/"), f"Path is absolute: {entry['path']}"

    def test_no_dataset_files_included(self) -> None:
        """Dataset files from evals/datasets/ must not appear in the list."""
        configs = list_judge_configs()
        for entry in configs:
            assert "evals/datasets" not in entry["path"], (
                f"Dataset file leaked into judge config list: {entry['path']}"
            )

    def test_returns_list(self) -> None:
        """Return type is always a list, even if directory is empty."""
        configs = list_judge_configs()
        assert isinstance(configs, list)


# ---------------------------------------------------------------------------
# Dataset resolution via run_evaluation (fully mocked)
# ---------------------------------------------------------------------------


@pytest.fixture()
def _mock_score() -> MagicMock:
    score = MagicMock()
    score.model_dump.return_value = {"criterion": "helpfulness", "score": 4, "rationale": "ok"}
    return score


@pytest.fixture()
def _mock_judge_result(_mock_score: MagicMock) -> MagicMock:
    result = MagicMock()
    result.case_id = "t1"
    result.scores = [_mock_score]
    result.overall_score = 4.0
    return result


@pytest.fixture()
def _mock_agent() -> MagicMock:
    agent = MagicMock()
    agent.invoke.return_value = "mock answer"
    return agent


class TestJudgeConfigDatasetResolution:
    """Verify that selecting a judge config uses that config's dataset by default."""

    def _make_judge_cfg(self, dataset_path: str) -> object:
        from workshop_agent.config.schemas import EvalCriterion, JudgeConfig

        return JudgeConfig(
            name="Test",
            dataset=dataset_path,
            judge_model="haiku",
            criteria=[EvalCriterion(name="helpfulness", description="helpful")],
            pass_threshold=3.5,
        )

    def test_general_judge_config_uses_its_own_dataset(
        self,
        tmp_path: Path,
        _mock_judge_result: MagicMock,
        _mock_agent: MagicMock,
    ) -> None:
        """When dataset_override is None, run_evaluation uses the judge config's dataset."""
        import yaml as _yaml

        dataset_file = tmp_path / "example.yaml"
        dataset_file.write_text(
            _yaml.safe_dump([{"id": "t1", "input": "hello", "expected": "hi"}]),
            encoding="utf-8",
        )
        judge_cfg = self._make_judge_cfg(str(dataset_file))

        loaded_datasets: list[str] = []
        original_load = __import__("evals.run_eval", fromlist=["_load_dataset"])._load_dataset

        def _tracking_load(path: str) -> list[dict]:
            loaded_datasets.append(path)
            return original_load(path)

        with (
            patch("evals.run_eval.load_judge_config", return_value=judge_cfg),
            patch("evals.run_eval._build_agent", return_value=_mock_agent),
            patch("evals.run_eval.judge_case", return_value=_mock_judge_result),
            patch("evals.run_eval._load_dataset", side_effect=_tracking_load),
            patch("evals.run_eval._REPO_ROOT", tmp_path),
        ):
            from evals.run_eval import run_evaluation

            run_evaluation(
                judge_config_path="configs/eval/judge.yaml",
                dataset_override=None,
            )

        assert len(loaded_datasets) == 1
        assert loaded_datasets[0] == str(dataset_file)

    def test_guardrails_judge_config_path_forwarded(
        self,
        tmp_path: Path,
        _mock_judge_result: MagicMock,
        _mock_agent: MagicMock,
    ) -> None:
        """run_evaluation loads whichever judge_config_path is specified."""
        import yaml as _yaml

        dataset_file = tmp_path / "guardrails.yaml"
        dataset_file.write_text(
            _yaml.safe_dump([{"id": "g1", "input": "bad request", "expected": "refused"}]),
            encoding="utf-8",
        )
        judge_cfg = self._make_judge_cfg(str(dataset_file))

        captured_paths: list[str] = []

        def _tracking_load_judge(path: object) -> object:
            captured_paths.append(str(path))
            return judge_cfg

        with (
            patch("evals.run_eval.load_judge_config", side_effect=_tracking_load_judge),
            patch("evals.run_eval._build_agent", return_value=_mock_agent),
            patch("evals.run_eval.judge_case", return_value=_mock_judge_result),
            patch("evals.run_eval._REPO_ROOT", tmp_path),
        ):
            from evals.run_eval import run_evaluation

            run_evaluation(judge_config_path="configs/eval/guardrails_judge.yaml")

        assert any("guardrails_judge.yaml" in p for p in captured_paths), (
            f"guardrails_judge.yaml not in captured paths: {captured_paths}"
        )

    def test_dataset_override_takes_precedence_over_judge_default(
        self,
        tmp_path: Path,
        _mock_judge_result: MagicMock,
        _mock_agent: MagicMock,
    ) -> None:
        """When dataset_override is set it wins over the judge config's dataset field."""
        import yaml as _yaml

        judge_dataset = tmp_path / "judge_default.yaml"
        judge_dataset.write_text(
            _yaml.safe_dump([{"id": "j1", "input": "judge q", "expected": "judge a"}]),
            encoding="utf-8",
        )
        override_dataset = tmp_path / "override.yaml"
        override_dataset.write_text(
            _yaml.safe_dump([{"id": "o1", "input": "override q", "expected": "override a"}]),
            encoding="utf-8",
        )
        judge_cfg = self._make_judge_cfg(str(judge_dataset))

        loaded_datasets: list[str] = []
        original_load = __import__("evals.run_eval", fromlist=["_load_dataset"])._load_dataset

        def _tracking_load(path: str) -> list[dict]:
            loaded_datasets.append(path)
            return original_load(path)

        with (
            patch("evals.run_eval.load_judge_config", return_value=judge_cfg),
            patch("evals.run_eval._build_agent", return_value=_mock_agent),
            patch("evals.run_eval.judge_case", return_value=_mock_judge_result),
            patch("evals.run_eval._load_dataset", side_effect=_tracking_load),
            patch("evals.run_eval._REPO_ROOT", tmp_path),
        ):
            from evals.run_eval import run_evaluation

            run_evaluation(
                judge_config_path="configs/eval/judge.yaml",
                dataset_override=str(override_dataset),
            )

        assert len(loaded_datasets) == 1
        assert loaded_datasets[0] == str(override_dataset)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
