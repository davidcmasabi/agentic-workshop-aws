"""create_agent assembly: wires model + tools + memory + middleware."""

from __future__ import annotations

import logging
from typing import Any

from workshop_agent.config.schemas import HarnessConfig, UserConfig
from workshop_agent.config.settings import AgentConfig
from workshop_agent.core.models import build_fallback_model, build_model
from workshop_agent.core.prompts import SYSTEM_PROMPT

logger = logging.getLogger(__name__)


def _build_middleware(
    env_config: AgentConfig,
    user_config: UserConfig,
    harness_config: HarnessConfig,
) -> list[Any]:
    """Assemble the ordered middleware stack.

    Order:
      input guardrail -> prompt caching -> model fallback ->
      token tracking -> HITL -> output guardrail

    Args:
        env_config: Environment-level settings.
        user_config: Per-user settings (HITL list, guardrail flag).
        harness_config: Harness defaults.

    Returns:
        Ordered list of middleware instances.
    """
    from workshop_agent.middleware.stack import build_middleware_stack

    return build_middleware_stack(env_config, user_config, harness_config)


def _build_checkpointer(env_config: AgentConfig, region: str) -> Any:
    """Build the AgentCore Memory checkpointer.

    AgentCore short-term Memory is the only checkpointer — there is no
    MemorySaver fallback. AGENTCORE_MEMORY_ID must be set.

    Args:
        env_config: Settings containing agentcore_memory_id.
        region: AWS region.

    Returns:
        An AgentCoreMemorySaver instance.

    Raises:
        MemoryNotConfiguredError: If AGENTCORE_MEMORY_ID is not set.
    """
    from workshop_agent.memory.agentcore_memory import build_checkpointer

    return build_checkpointer(env_config.agentcore_memory_id, region)


def create_agent(
    env_config: AgentConfig,
    user_config: UserConfig,
    harness_config: HarnessConfig,
    tools: list[Any],
    model_override: str | None = None,
) -> Any:
    """Assemble and return the compiled workshop agent.

    Args:
        env_config: Environment settings (.env + defaults).
        user_config: Per-user YAML config.
        harness_config: Harness defaults from config.yaml.
        tools: List of LangChain tool objects.
        model_override: Optional model alias override.

    Returns:
        Compiled LangGraph agent (create_agent result).
    """
    from langchain.agents import create_agent as lc_create_agent

    model_alias = model_override or user_config.model
    region = env_config.aws_region or harness_config.aws.region
    temperature = harness_config.agent.temperature

    model = build_model(model_alias, region=region, temperature=temperature)
    fallback_model = build_fallback_model(model_alias, region=region, temperature=temperature)

    middleware = _build_middleware_with_fallback(
        env_config, user_config, harness_config, fallback_model
    )
    checkpointer = _build_checkpointer(env_config, region)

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
    env_config: AgentConfig,
    user_config: UserConfig,
    harness_config: HarnessConfig,
    fallback_model: Any,
) -> list[Any]:
    """Build middleware stack including the pre-built fallback model.

    Args:
        env_config: Environment settings.
        user_config: Per-user settings.
        harness_config: Harness defaults.
        fallback_model: Pre-built fallback model instance.

    Returns:
        Ordered list of middleware instances.
    """
    from workshop_agent.middleware.stack import build_middleware_stack

    return build_middleware_stack(
        env_config, user_config, harness_config, fallback_model=fallback_model
    )
