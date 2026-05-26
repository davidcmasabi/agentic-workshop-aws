"""create_agent assembly: wires model + tools + memory + middleware."""

from __future__ import annotations

import logging
from typing import Any

from workshop_agent.config.schemas import HarnessConfig, UserConfig
from workshop_agent.config.settings import AgentConfig
from workshop_agent.core.models import build_fallback_model, build_model
from workshop_agent.core.prompts import SYSTEM_PROMPT

logger = logging.getLogger(__name__)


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

    middleware = _build_middleware_with_fallback(
        user_config, harness_config, fallback_model
    )
    checkpointer = _build_checkpointer(user_config, region)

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
        system_prompt=SYSTEM_PROMPT,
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

    return build_middleware_stack(
        user_config, harness_config, fallback_model=fallback_model
    )
