"""Evaluation runner for the workshop agent.

Loads judge.yaml, runs every dataset row through WorkshopAgent, scores
each answer with the LLM judge, writes timestamped JSON + Markdown reports,
and returns the summary dict for the Streamlit UI.

Usage (CLI):
    uv run python evals/run_eval.py
    uv run python evals/run_eval.py --config configs/eval/judge.yaml

Usage (Python):
    from evals.run_eval import run_evaluation
    summary = run_evaluation()
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

# Ensure both src/ and repo root are importable when run as a script.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# These imports must follow the sys.path setup above.
from evals.judges.judge import judge_case  # noqa: E402
from workshop_agent.config.loader import (  # noqa: E402
    load_judge_config,
)

# ---------------------------------------------------------------------------
# Judge config discovery
# ---------------------------------------------------------------------------


def list_judge_configs() -> list[dict]:
    """Discover all judge config YAMLs under configs/eval/ and return metadata.

    Each entry has ``path`` (repo-relative string) and ``label`` (the config's
    friendly ``name`` field, falling back to the stem).  ``judge.yaml`` /
    "General" is always sorted first; the rest are sorted by label.

    Returns:
        List of dicts with keys ``path`` and ``label``.
    """
    configs_dir = _REPO_ROOT / "configs" / "eval"
    entries: list[dict] = []
    for yaml_path in sorted(configs_dir.glob("*.yaml")):
        try:
            cfg = load_judge_config(yaml_path)
            label = cfg.name or yaml_path.stem
        except Exception:
            label = yaml_path.stem
        entries.append({"path": str(yaml_path.relative_to(_REPO_ROOT)), "label": label})

    def _sort_key(entry: dict) -> tuple[int, str]:
        is_general = entry["path"].endswith("judge.yaml")
        return (0 if is_general else 1, entry["label"])

    return sorted(entries, key=_sort_key)


# ---------------------------------------------------------------------------
# Dataset helpers
# ---------------------------------------------------------------------------


def _load_dataset(dataset_path: str) -> list[dict]:
    """Load a YAML dataset file into a list of case dicts.

    Args:
        dataset_path: Path relative to the repo root or absolute.

    Returns:
        List of dicts with at minimum 'id', 'input', 'expected' keys.

    Raises:
        FileNotFoundError: When the dataset file does not exist.
        ValueError: When the YAML does not parse to a list.
    """
    path = Path(dataset_path)
    if not path.is_absolute():
        path = _REPO_ROOT / path
    if not path.exists():
        raise FileNotFoundError(f"Dataset not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if not isinstance(data, list):
        raise ValueError(f"Dataset must be a YAML list of cases: {path}")
    logger.info("Loaded %d cases from %s", len(data), path)
    return data


def _run_agent_on_case(case: dict, thread_id: str, agent: Any) -> str:
    """Invoke the WorkshopAgent for one dataset case.

    Args:
        case: Dataset row dict with 'input' key.
        thread_id: Unique thread ID for this eval run.
        agent: Pre-built WorkshopAgent instance (shared across cases).

    Returns:
        Agent's response string.
    """
    return agent.invoke(case["input"], thread_id=thread_id)


# ---------------------------------------------------------------------------
# Per-criterion aggregation
# ---------------------------------------------------------------------------


def _aggregate_criterion_scores(
    results: list[dict],
    criterion_names: list[str],
) -> dict[str, float]:
    """Compute per-criterion average scores across all cases.

    Args:
        results: List of per-case result dicts containing 'scores' list.
        criterion_names: Ordered list of criterion names from judge.yaml.

    Returns:
        Dict mapping criterion name to its average score.
    """
    totals: dict[str, list[float]] = {name: [] for name in criterion_names}
    for result in results:
        for score_entry in result.get("scores", []):
            name = score_entry.get("criterion", "")
            if name in totals:
                totals[name].append(float(score_entry.get("score", 0)))
    return {name: round(sum(vals) / len(vals), 2) if vals else 0.0 for name, vals in totals.items()}


def _build_summary(
    results: list[dict],
    criterion_averages: dict[str, float],
    pass_threshold: float,
    elapsed_seconds: float,
) -> dict:
    """Build the top-level summary dict returned to the caller and saved to report.

    Args:
        results: Per-case result dicts.
        criterion_averages: Per-criterion average scores.
        pass_threshold: Minimum average score to pass.
        elapsed_seconds: Total run time in seconds.

    Returns:
        Summary dict with overall stats and pass/fail verdict.
    """
    overall_avg = round(
        sum(criterion_averages.values()) / len(criterion_averages) if criterion_averages else 0.0,
        2,
    )
    passed = overall_avg >= pass_threshold
    return {
        "total_cases": len(results),
        "passed_cases": sum(1 for r in results if r.get("passed", False)),
        "overall_average": overall_avg,
        "criterion_averages": criterion_averages,
        "pass_threshold": pass_threshold,
        "passed": passed,
        "elapsed_seconds": round(elapsed_seconds, 1),
    }


# ---------------------------------------------------------------------------
# Report writers
# ---------------------------------------------------------------------------


def _write_json_report(
    report_dir: Path,
    timestamp: str,
    summary: dict,
    results: list[dict],
) -> Path:
    """Atomically write a JSON evaluation report.

    Args:
        report_dir: Directory to write the report in.
        timestamp: ISO-format timestamp string used in filename.
        summary: Summary dict to include.
        results: Per-case result dicts.

    Returns:
        Path to the written JSON report.
    """
    report_path = report_dir / f"eval_{timestamp}.json"
    payload = {"summary": summary, "results": results}
    tmp_fd, tmp_name = tempfile.mkstemp(suffix=".json", dir=report_dir)
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
        os.replace(tmp_name, report_path)
    except Exception:
        os.unlink(tmp_name)
        raise
    logger.info("JSON report written: %s", report_path)
    return report_path


def _criterion_row(name: str, avg: float, threshold: float) -> str:
    """Format one criterion row for the Markdown report table.

    Args:
        name: Criterion name.
        avg: Average score.
        threshold: Pass threshold.

    Returns:
        Markdown table row string.
    """
    status = "Pass" if avg >= threshold else "Fail"
    return f"| {name} | {avg:.2f} | {status} |"


def _build_case_lines(r: dict) -> list[str]:
    """Build Markdown lines for one case result.

    Args:
        r: Per-case result dict.

    Returns:
        List of Markdown line strings.
    """
    case_id = r.get("case_id", "?")
    question = r.get("question", "")
    actual = r.get("actual", "")
    overall = r.get("overall_score", 0.0)
    truncated = actual[:300] + ("..." if len(actual) > 300 else "")
    lines = [
        f"### Case: {case_id} (score: {overall:.2f})",
        f"**Question:** {question}  ",
        f"**Answer:** {truncated}  ",
    ]
    for s in r.get("scores", []):
        lines.append(f"- {s['criterion']}: {s['score']}/5 — {s.get('rationale', '')}")
    lines.append("")
    return lines


def _write_markdown_report(
    report_dir: Path,
    timestamp: str,
    summary: dict,
    results: list[dict],
    criteria_names: list[str],
) -> Path:
    """Write a human-readable Markdown evaluation report.

    Args:
        report_dir: Directory to write the report in.
        timestamp: ISO-format timestamp string.
        summary: Summary dict.
        results: Per-case result dicts.
        criteria_names: Ordered list of criterion names.

    Returns:
        Path to the written Markdown report.
    """
    report_path = report_dir / f"eval_{timestamp}.md"
    verdict = "PASSED" if summary["passed"] else "FAILED"
    threshold = summary["pass_threshold"]

    lines = [
        f"# Evaluation Report — {timestamp}",
        "",
        f"**Result: {verdict}**  ",
        f"Overall average score: **{summary['overall_average']:.2f}** (threshold: {threshold})",
        f"Cases evaluated: {summary['total_cases']}  ",
        f"Time taken: {summary['elapsed_seconds']}s",
        "",
        "## Scores by Criterion",
        "",
        "| Criterion | Average Score (out of 5) | Pass / Fail |",
        "|-----------|--------------------------|-------------|",
    ]
    for name in criteria_names:
        avg = summary["criterion_averages"].get(name, 0.0)
        lines.append(_criterion_row(name, avg, threshold))

    lines += ["", "## Individual Case Results", ""]
    for r in results:
        lines.extend(_build_case_lines(r))

    tmp_fd, tmp_name = tempfile.mkstemp(suffix=".md", dir=report_dir)
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        os.replace(tmp_name, report_path)
    except Exception:
        os.unlink(tmp_name)
        raise
    logger.info("Markdown report written: %s", report_path)
    return report_path


# ---------------------------------------------------------------------------
# Core evaluation loop
# ---------------------------------------------------------------------------


def _judge_single_case(
    case: dict,
    agent_answer: str,
    criteria: list[dict],
    judge_model_id: str,
) -> dict:
    """Run the judge on a single case and return a flat result dict.

    Args:
        case: Dataset row with 'id', 'input', 'expected' keys.
        agent_answer: The agent's response for this case.
        criteria: Criteria list from judge.yaml.
        judge_model_id: Model alias or Bedrock ID for the judge.

    Returns:
        Result dict suitable for report writing and aggregation.
    """
    judge_result = judge_case(
        case_id=str(case.get("id", "unknown")),
        question=case["input"],
        expected=case.get("expected", ""),
        actual=agent_answer,
        criteria=criteria,
        judge_model_id=judge_model_id,
    )
    scores_list = [s.model_dump() for s in judge_result.scores]
    return {
        "case_id": judge_result.case_id,
        "question": case["input"],
        "expected": case.get("expected", ""),
        "actual": agent_answer,
        "scores": scores_list,
        "overall_score": judge_result.overall_score,
        "passed": judge_result.overall_score >= 3.5,
    }


def _build_agent(model_override: str | None = None, mode: str = "local") -> Any:
    """Build and return an agent instance for evaluation.

    Args:
        model_override: Optional model alias (haiku | nova-lite | sonnet-4.6)
            that overrides the configured ``model_alias`` in user yaml. ``None``
            falls back to the configured model. Ignored when mode is "remote".
        mode: "local" for in-process WorkshopAgent; "remote" for deployed
            AgentCore Runtime via RemoteWorkshopAgent.

    Returns:
        Ready-to-use agent instance.
    """
    if mode == "remote":
        if model_override:
            logger.info(
                "model_override=%r is ignored in remote mode (deployed model is fixed)",
                model_override,
            )
        from workshop_agent.remote import RemoteWorkshopAgent

        return RemoteWorkshopAgent.from_env()

    from workshop_agent import WorkshopAgent

    return WorkshopAgent.from_env(model_override=model_override or None)


def _run_case_with_error_handling(
    case: dict,
    case_id: str,
    thread_id: str,
    agent: Any,
    criteria: list[dict],
    judge_model_id: str,
) -> dict:
    """Run agent and judge for a single case, handling errors gracefully.

    Args:
        case: Dataset row dict.
        case_id: Resolved case identifier.
        thread_id: Unique thread ID for this run.
        agent: Pre-built WorkshopAgent instance.
        criteria: Criteria list from judge.yaml.
        judge_model_id: Model alias or Bedrock ID for the judge.

    Returns:
        Per-case result dict.
    """
    try:
        agent_answer = _run_agent_on_case(case, thread_id=thread_id, agent=agent)
    except Exception as exc:
        logger.error("Agent failed for case %s: %s", case_id, exc)
        agent_answer = f"[Agent error: {exc}]"

    try:
        return _judge_single_case(case, agent_answer, criteria, judge_model_id)
    except Exception as exc:
        logger.error("Judge failed for case %s: %s", case_id, exc)
        return {
            "case_id": case_id,
            "question": case["input"],
            "expected": case.get("expected", ""),
            "actual": agent_answer,
            "scores": [],
            "overall_score": 0.0,
            "passed": False,
            "error": str(exc),
        }


async def _process_all_cases_async(
    dataset: list[dict],
    criteria: list[dict],
    judge_model_id: str,
    agent_model_override: str | None = None,
    mode: str = "local",
) -> list[dict]:
    """Async core: run cases concurrently using asyncio + semaphore.

    Both the agent ``invoke`` and the sync judge call are wrapped via
    ``asyncio.to_thread`` inside ``_run_case_with_error_handling``, so we
    schedule them as coroutines and cap concurrency with a semaphore.

    Args:
        dataset: List of case dicts from the dataset file.
        criteria: Criteria list from judge.yaml.
        judge_model_id: Model alias or Bedrock ID for the judge.
        agent_model_override: Optional agent model alias override.
        mode: "local" or "remote" — passed to _build_agent.

    Returns:
        List of per-case result dicts in dataset order.
    """
    agent = _build_agent(model_override=agent_model_override, mode=mode)
    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")

    max_workers = int(os.environ.get("EVAL_MAX_WORKERS", "10"))
    max_workers = max(1, min(max_workers, len(dataset))) if dataset else 1
    semaphore = asyncio.Semaphore(max_workers)

    async def _run_one(i: int, case: dict) -> dict:
        case_id = str(case.get("id", f"case-{i}"))
        thread_id = f"eval-{run_ts}-{case_id}"
        async with semaphore:
            logger.info("Running case %d/%d: %s", i + 1, len(dataset), case_id)
            return await asyncio.to_thread(
                _run_case_with_error_handling,
                case,
                case_id,
                thread_id,
                agent,
                criteria,
                judge_model_id,
            )

    tasks = [_run_one(i, case) for i, case in enumerate(dataset)]
    return await asyncio.gather(*tasks)


def _process_all_cases(
    dataset: list[dict],
    criteria: list[dict],
    judge_model_id: str,
    agent_model_override: str | None = None,
    mode: str = "local",
) -> list[dict]:
    """Run every dataset case through the agent and then the judge.

    Sync wrapper around the asyncio-based implementation. Concurrency is
    controlled by the ``EVAL_MAX_WORKERS`` env var (default: 10) and enforced
    via an ``asyncio.Semaphore``. The per-case worker (sync agent + sync judge)
    is dispatched onto a thread via ``asyncio.to_thread``.

    Args:
        dataset: List of case dicts from the dataset file.
        criteria: Criteria list from judge.yaml.
        judge_model_id: Model alias or Bedrock ID for the judge.
        agent_model_override: Optional agent model alias override.
        mode: "local" or "remote" — controls which agent backend is used.

    Returns:
        List of per-case result dicts in dataset order.
    """
    return asyncio.run(
        _process_all_cases_async(dataset, criteria, judge_model_id, agent_model_override, mode=mode)
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def run_evaluation(
    judge_config_path: str = "configs/eval/judge.yaml",
    agent_model_override: str | None = None,
    judge_model_override: str | None = None,
    dataset_override: str | None = None,
    mode: str = "local",
) -> dict:
    """Run the full LLM-as-judge evaluation pipeline.

    Loads the judge config, runs all dataset rows through the agent and judge,
    writes timestamped JSON + Markdown reports to evals/reports/, and returns
    a summary dict suitable for display in the Streamlit UI.

    Args:
        judge_config_path: Path to judge.yaml relative to the repo root.
        agent_model_override: Optional model alias override for the agent.
        judge_model_override: Optional model alias override for the judge.
        dataset_override: Optional path to a dataset YAML file.
        mode: "local" to run against the in-process WorkshopAgent, or "remote"
            to invoke the deployed AgentCore Runtime via RemoteWorkshopAgent.

    Returns:
        Summary dict with keys: total_cases, passed_cases, overall_average,
        criterion_averages, pass_threshold, passed, elapsed_seconds,
        json_report_path, markdown_report_path, mode.
    """
    import time

    config_full_path = _REPO_ROOT / judge_config_path
    judge_config = load_judge_config(config_full_path)
    logger.info(
        "Loaded judge config: model=%s threshold=%s",
        judge_config.judge_model,
        judge_config.pass_threshold,
    )

    criteria = [c.model_dump() for c in judge_config.criteria]
    effective_dataset_path = dataset_override or judge_config.dataset
    dataset = _load_dataset(effective_dataset_path)

    report_dir = _REPO_ROOT / "evals" / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    criterion_names = [c["name"] for c in criteria]

    effective_judge_model = judge_model_override or judge_config.judge_model
    logger.info(
        "Eval models: agent=%s judge=%s",
        agent_model_override or "(from user config)",
        effective_judge_model,
    )

    start = time.monotonic()
    results = _process_all_cases(
        dataset,
        criteria,
        effective_judge_model,
        agent_model_override=agent_model_override,
        mode=mode,
    )
    elapsed = time.monotonic() - start

    criterion_averages = _aggregate_criterion_scores(results, criterion_names)
    summary = _build_summary(results, criterion_averages, judge_config.pass_threshold, elapsed)

    json_path = _write_json_report(report_dir, timestamp, summary, results)
    md_path = _write_markdown_report(report_dir, timestamp, summary, results, criterion_names)

    summary["json_report_path"] = str(json_path)
    summary["markdown_report_path"] = str(md_path)
    summary["agent_model"] = agent_model_override or "(user config default)"
    summary["judge_model"] = effective_judge_model
    summary["dataset"] = effective_dataset_path
    summary["mode"] = mode

    verdict = "PASSED" if summary["passed"] else "FAILED"
    logger.info(
        "Evaluation %s: overall=%.2f threshold=%.2f cases=%d",
        verdict,
        summary["overall_average"],
        judge_config.pass_threshold,
        len(results),
    )
    return summary


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def _parse_args() -> argparse.Namespace:
    """Build and parse CLI arguments.

    Returns:
        Parsed namespace.
    """
    parser = argparse.ArgumentParser(
        description="Run LLM-as-judge evaluation for the workshop agent."
    )
    parser.add_argument(
        "--config",
        default="configs/eval/judge.yaml",
        help="Path to judge.yaml (relative to repo root). Default: configs/eval/judge.yaml",
    )
    parser.add_argument(
        "--mode",
        default="local",
        choices=["local", "remote"],
        help=(
            "Which agent backend to evaluate: 'local' runs the in-process "
            "WorkshopAgent; 'remote' invokes the deployed AgentCore runtime "
            "(requires `aws.runtime_arn` to be populated in the active user's "
            "YAML). Default: local."
        ),
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity.",
    )
    return parser.parse_args()


def _print_summary(summary: dict) -> None:
    """Print evaluation summary to stdout in a human-readable format.

    Args:
        summary: Summary dict returned by run_evaluation().
    """
    verdict = "PASSED" if summary["passed"] else "FAILED"
    print(f"\n{'=' * 50}")
    print(f"Evaluation result: {verdict}")
    print(f"Overall average score: {summary['overall_average']:.2f} / 5.0")
    print(f"Pass threshold: {summary['pass_threshold']}")
    print(f"Cases evaluated: {summary['total_cases']}")
    print(f"Time taken: {summary['elapsed_seconds']}s")
    print("\nScores by criterion:")
    for name, avg in summary["criterion_averages"].items():
        status = "Pass" if avg >= summary["pass_threshold"] else "Fail"
        print(f"  {name}: {avg:.2f}/5 ({status})")
    print(f"\nJSON report: {summary.get('json_report_path', 'N/A')}")
    print(f"Markdown report: {summary.get('markdown_report_path', 'N/A')}")
    print("=" * 50)


def main() -> None:
    """CLI entry point for the evaluation runner."""
    args = _parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    summary = run_evaluation(judge_config_path=args.config, mode=args.mode)
    _print_summary(summary)
    sys.exit(0 if summary["passed"] else 1)


if __name__ == "__main__":
    main()
