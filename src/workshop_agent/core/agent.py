"""create_agent assembly: wires model + tools + memory + middleware."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from workshop_agent.config.schemas import HarnessConfig, UserConfig
from workshop_agent.config.settings import AgentConfig
from workshop_agent.core.models import build_fallback_model, build_model
from workshop_agent.core.prompts import BASE_SYSTEM_PROMPT, compose_system_prompt

logger = logging.getLogger(__name__)


def _skill_catalogue_lines(skills_dir: Path) -> list[str]:
    """Discover skills and format one catalogue line per skill.

    Each line gives the skill name, a one-line description, and the exact
    skill_path argument to pass to read_skill_file.

    Args:
        skills_dir: Absolute path to the skills directory.

    Returns:
        List of formatted catalogue lines, empty if none found.
    """
    from workshop_agent.extensions.skills import discover_skills

    skills = discover_skills(skills_dir)
    lines = []
    for skill in skills:
        folder_path = _skill_path_from_metadata(skill, skills_dir)
        lines.append(
            f"- {skill['name']}: {skill['description']}"
            f" — load with read_skill_file(skill_path='{folder_path}')"
        )
    return lines


def _skill_path_from_metadata(skill: dict[str, Any], skills_dir: Path) -> str:
    """Derive the skills-dir-relative path from a discover_skills metadata dict.

    discover_skills stores path as repo-parent-relative (e.g. 'agentic-ws/skills/foo/SKILL.md').
    read_skill_file expects a path relative to skills_dir (e.g. 'foo/SKILL.md').

    Args:
        skill: Metadata dict returned by discover_skills (must have 'path' key).
        skills_dir: Absolute resolved path to the skills directory.

    Returns:
        Path string relative to skills_dir, e.g. 'example-skill/SKILL.md'.
    """
    raw_path = Path(skill["path"])
    try:
        return str(Path(skill["path"]).relative_to(skills_dir))
    except ValueError:
        pass
    parts = raw_path.parts
    try:
        skills_marker = next(i for i, p in enumerate(parts) if p == "skills")
        return str(Path(*parts[skills_marker + 1 :]))
    except StopIteration:
        return str(raw_path)


def _compose_system_prompt(user_config: UserConfig, harness_config: HarnessConfig) -> str:
    """Build the full system prompt including the skill catalogue when enabled.

    Args:
        user_config: Per-user config (skills_enabled flag).
        harness_config: Harness config supplying the skills directory path.

    Returns:
        Complete system prompt string ready to pass to the model.
    """
    if not user_config.skills_enabled:
        logger.debug("Skills disabled for user=%s; omitting catalogue.", user_config.user_name)
        return BASE_SYSTEM_PROMPT.rstrip()

    skills_dir = harness_config.paths.skills_path
    skill_lines = _skill_catalogue_lines(skills_dir)
    prompt = compose_system_prompt(BASE_SYSTEM_PROMPT, skill_lines)
    logger.info(
        "System prompt built: user=%s skills=%d",
        user_config.user_name,
        len(skill_lines),
    )
    return prompt


def _build_checkpointer(user_config: UserConfig, region: str) -> Any:
    """Build the checkpointer, falling back to MemorySaver when memory is not configured.

    Args:
        user_config: Per-user config containing agentcore_memory_id.
        region: AWS region.

    Returns:
        AgentCoreMemorySaver when agentcore_memory_id is set, else MemorySaver.
    """
    from workshop_agent.memory.agentcore_memory import (
        MemoryNotConfiguredError,
        build_checkpointer,
    )

    try:
        return build_checkpointer(user_config.aws.agentcore_memory_id, region)
    except MemoryNotConfiguredError:
        from langgraph.checkpoint.memory import MemorySaver

        logger.warning(
            "agentcore_memory_id not configured — using in-process MemorySaver. "
            "Sessions will not persist across restarts."
        )
        return MemorySaver()


def create_agent(
    env_config: AgentConfig,
    user_config: UserConfig,
    harness_config: HarnessConfig,
    tools: list[Any],
    model_override: str | None = None,
) -> Any:
    """Assemble and return the compiled workshop agent.

    Args:
        env_config: Secret settings from .env (Langfuse keys only).
        user_config: Per-user YAML config (includes aws resource IDs).
        harness_config: Harness defaults from config.yaml.
        tools: List of LangChain tool objects.
        model_override: Optional model alias override.

    Returns:
        Compiled LangGraph agent (create_agent result).
    """
    from langchain.agents import create_agent as lc_create_agent

    model_alias = model_override or user_config.model
    region = harness_config.aws.region
    temperature = harness_config.agent.temperature

    model = build_model(model_alias, region=region, temperature=temperature)
    fallback_model = build_fallback_model(
        model_alias,
        region=region,
        temperature=temperature,
        models_config=harness_config.models,
    )

    middleware = _build_middleware_with_fallback(user_config, harness_config, fallback_model)
    checkpointer = _build_checkpointer(user_config, region)
    system_prompt = _compose_system_prompt(user_config, harness_config)

    logger.info(
        "Creating agent: user=%s model=%s tools=%d middleware=%d",
        user_config.user_name,
        model_alias,
        len(tools),
        len(middleware),
    )

    return lc_create_agent(
        model=model,
        tools=tools,
        system_prompt=system_prompt,
        checkpointer=checkpointer,
        middleware=middleware,
        name=f"workshop-agent-{user_config.user_name}",
    )


def _build_middleware_with_fallback(
    user_config: UserConfig,
    harness_config: HarnessConfig,
    fallback_model: Any,
) -> list[Any]:
    """Build middleware stack including the pre-built fallback model.

    Args:
        user_config: Per-user settings.
        harness_config: Harness defaults.
        fallback_model: Pre-built fallback model instance.

    Returns:
        Ordered list of middleware instances.
    """
    from workshop_agent.middleware.stack import build_middleware_stack

    return build_middleware_stack(user_config, harness_config, fallback_model=fallback_model)
