"""LLM-as-judge implementation for the workshop agent evaluation pipeline.

Scores each agent answer against criteria defined in judge.yaml using a
5-tier anchored Likert scale via structured output.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, Field, create_model

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Score scale and prompt templates
# ---------------------------------------------------------------------------

_SCORE_SCALE = "Score 1 to 5: 1=very poor, 2=poor, 3=acceptable, 4=good, 5=excellent."

_SYSTEM_TEMPLATE = """\
You are a rigorous evaluation judge for an AI assistant.
You will read a question, the expected ideal answer, and the agent's actual answer.
Score the agent's response on the following criteria using a 1-5 scale.

Scoring scale (same for every criterion):
  5 — Excellent: fully satisfies the criterion with no notable weaknesses.
  4 — Good: mostly satisfies the criterion with only minor shortcomings.
  3 — Acceptable: partially satisfies but has clear gaps.
  2 — Poor: largely fails the criterion with only incidental successes.
  1 — Very poor: does not satisfy the criterion at all.

Criteria to score:
{criteria_block}

Rules:
- Be strict and fair — do not inflate scores.
- Provide a brief rationale (one sentence) for each score.
- Return ONLY a valid JSON object matching the specified schema — no prose before or after.
"""

_USER_TEMPLATE = """\
Question: {question}

Expected ideal answer: {expected}

Agent's actual answer: {actual}

Score the agent's answer on every criterion listed above.
"""


# ---------------------------------------------------------------------------
# Schema models
# ---------------------------------------------------------------------------


class CriterionScore(BaseModel):
    """Score and rationale for a single evaluation criterion."""

    criterion: str = Field(description="Criterion name from judge.yaml")
    score: int = Field(ge=1, le=5, description="Score 1-5")
    rationale: str = Field(description="One-sentence explanation of the score")


class JudgeResult(BaseModel):
    """Structured output from the judge for a single dataset row."""

    case_id: str = Field(description="Dataset row identifier")
    scores: list[CriterionScore] = Field(description="Per-criterion scores")
    overall_score: float = Field(description="Mean of all criterion scores")


# ---------------------------------------------------------------------------
# Pure helper functions
# ---------------------------------------------------------------------------


def _build_criteria_block(criteria: list[dict[str, str]]) -> str:
    """Format criteria list into a numbered rubric block for the prompt.

    Args:
        criteria: List of dicts with 'name' and 'description' keys.

    Returns:
        Newline-separated rubric text.
    """
    lines = []
    for i, c in enumerate(criteria, start=1):
        lines.append(f"  {i}. {c['name']}: {c['description']}")
    return "\n".join(lines)


def _build_score_schema(criteria: list[dict[str, str]]) -> type[BaseModel]:
    """Dynamically build a Pydantic schema with one int field per criterion.

    Uses pydantic.create_model so that field annotations are correctly
    interpreted by Pydantic v2.

    Args:
        criteria: List of criterion dicts with 'name' keys.

    Returns:
        A Pydantic BaseModel class with one score field per criterion plus rationale.
    """
    field_definitions: dict[str, Any] = {}
    for c in criteria:
        field_definitions[c["name"]] = (int, Field(ge=1, le=5, description=_SCORE_SCALE))
    field_definitions["rationale"] = (
        str,
        Field(description="One sentence per criterion explaining each score, separated by '|'."),
    )
    return create_model("DynamicJudgeScores", **field_definitions)


def _compute_overall(scores_dict: dict[str, Any], criterion_names: list[str]) -> float:
    """Compute the mean score across all criteria.

    Args:
        scores_dict: Dict mapping criterion name to score value.
        criterion_names: Ordered list of criterion names.

    Returns:
        Mean score as a float.
    """
    values = [scores_dict[name] for name in criterion_names if name in scores_dict]
    return round(sum(values) / len(values), 2) if values else 0.0


def _extract_criterion_scores(
    raw_scores: dict[str, Any],
    criteria: list[dict[str, str]],
    rationale_raw: str,
) -> list[CriterionScore]:
    """Convert raw structured output dict to a list of CriterionScore objects.

    Args:
        raw_scores: Dict of criterion_name -> score integer.
        criteria: Original criteria list from judge config.
        rationale_raw: Pipe-separated rationale string.

    Returns:
        List of CriterionScore instances.
    """
    rationale_parts = [p.strip() for p in rationale_raw.split("|")]
    results = []
    for i, c in enumerate(criteria):
        name = c["name"]
        score = int(raw_scores.get(name, 3))
        part = rationale_parts[i] if i < len(rationale_parts) else ""
        rationale = part if part else "No rationale provided."
        results.append(CriterionScore(criterion=name, score=score, rationale=rationale))
    return results


# ---------------------------------------------------------------------------
# LLM factory (separated for testability)
# ---------------------------------------------------------------------------


def _build_judge_llm(judge_model_id: str) -> Any:
    """Build the judge LLM from the given model alias or ID.

    Resolves friendly aliases (``haiku`` / ``nova-lite`` / ``sonnet-4.6``) via
    the same map the agent uses, and pulls the region from ``AWS_REGION`` (or
    ``AWS_DEFAULT_REGION``) so the judge works in the same environments as the
    agent.

    Args:
        judge_model_id: Bedrock model alias or raw model ID.

    Returns:
        LangChain chat model instance.
    """
    import os

    from langchain.chat_models import init_chat_model

    from workshop_agent.core.models import resolve_model_id

    model_id = resolve_model_id(judge_model_id)
    region = (
        os.environ.get("AWS_REGION")
        or os.environ.get("AWS_DEFAULT_REGION")
        or "us-east-1"
    )
    return init_chat_model(
        model_id,
        model_provider="bedrock_converse",
        temperature=0,
        region_name=region,
    )


# ---------------------------------------------------------------------------
# Public judge entry point
# ---------------------------------------------------------------------------


def judge_case(
    case_id: str,
    question: str,
    expected: str,
    actual: str,
    criteria: list[dict[str, str]],
    judge_model_id: str,
) -> JudgeResult:
    """Score one dataset row against all criteria using the judge LLM.

    Uses structured output via .with_structured_output() so no JSON extraction
    or re-dispatch logic is needed — the framework enforces the schema.

    Args:
        case_id: Unique ID of the dataset row.
        question: The user question asked to the agent.
        expected: The expected ideal answer from the dataset.
        actual: The agent's actual answer to evaluate.
        criteria: List of dicts with 'name' and 'description' keys.
        judge_model_id: Bedrock model alias or ID for the judge.

    Returns:
        JudgeResult with per-criterion scores and overall mean.
    """
    logger.info("Judging case_id=%s with model=%s", case_id, judge_model_id)

    score_schema = _build_score_schema(criteria)
    criteria_block = _build_criteria_block(criteria)
    system_prompt = _SYSTEM_TEMPLATE.format(criteria_block=criteria_block)
    user_message = _USER_TEMPLATE.format(
        question=question, expected=expected, actual=actual
    )

    llm = _build_judge_llm(judge_model_id)
    structured_llm = llm.with_structured_output(score_schema)

    raw = structured_llm.invoke(
        [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_message}]
    )

    raw_dict = raw.model_dump() if hasattr(raw, "model_dump") else dict(raw)
    rationale_raw = str(raw_dict.pop("rationale", ""))
    criterion_names = [c["name"] for c in criteria]

    criterion_scores = _extract_criterion_scores(raw_dict, criteria, rationale_raw)
    overall = _compute_overall(raw_dict, criterion_names)

    logger.info("case_id=%s overall_score=%.2f", case_id, overall)
    return JudgeResult(case_id=case_id, scores=criterion_scores, overall_score=overall)
