"""Middleware stack assembler.

Order (cheapest guards first, as required by the skill):
  1. input guardrail   (before_agent — short-circuits before any LLM spend)
  2. prompt caching    (wrap_model_call — caches stable content)
  3. model fallback    (wrap_model_call — swap model on provider error)
  4. token tracking    (after_model — log usage after each LLM call)
  5. HITL              (wrap_tool_call — gate destructive tool calls)

Output guardrail via model guardrail_config is handled server-side.
"""

from __future__ import annotations

import logging
from typing import Any

from workshop_agent.config.schemas import HarnessConfig, UserConfig
from workshop_agent.config.settings import AgentConfig

logger = logging.getLogger(__name__)


def build_middleware_stack(
    env_config: AgentConfig,
    user_config: UserConfig,
    harness_config: HarnessConfig,
    fallback_model: Any | None = None,
) -> list[Any]:
    """Assemble the ordered middleware list for create_agent.

    Args:
        env_config: Environment settings.
        user_config: Per-user settings (HITL list, etc.).
        harness_config: Harness defaults (TTL, etc.).
        fallback_model: Pre-built fallback model for ModelFallbackMiddleware.

    Returns:
        List of middleware instances (None entries are filtered out).
    """
    stack: list[Any] = []

    guardrail = _add_guardrail(env_config, harness_config)
    if guardrail is not None:
        stack.append(guardrail)

    caching = _add_caching(harness_config)
    if caching is not None:
        stack.append(caching)

    if fallback_model is not None:
        fallback = _add_fallback(fallback_model)
        if fallback is not None:
            stack.append(fallback)

    token_tracking = _add_token_tracking()
    if token_tracking is not None:
        stack.append(token_tracking)

    hitl = _add_hitl(user_config)
    if hitl is not None:
        stack.append(hitl)

    logger.info("Middleware stack assembled: %d components", len(stack))
    return stack


def _add_guardrail(env_config: AgentConfig, harness_config: HarnessConfig) -> Any | None:
    """Build and return the guardrail middleware if configured.

    Args:
        env_config: Environment settings.
        harness_config: Harness defaults.

    Returns:
        Guardrail middleware or None.
    """
    from workshop_agent.middleware.guardrails import build_guardrail_middleware

    return build_guardrail_middleware(
        guardrail_id=env_config.bedrock_guardrail_id,
        guardrail_version=env_config.bedrock_guardrail_version,
        region_name=env_config.aws_region or harness_config.aws.region,
    )


def _add_caching(harness_config: HarnessConfig) -> Any | None:
    """Build and return prompt caching middleware.

    Args:
        harness_config: Harness defaults containing TTL.

    Returns:
        Caching middleware or None.
    """
    from workshop_agent.middleware.caching import build_caching_middleware

    return build_caching_middleware(ttl=harness_config.agent.prompt_cache_ttl)


def _add_fallback(fallback_model: Any) -> Any | None:
    """Build and return model fallback middleware.

    Args:
        fallback_model: Pre-built fallback model instance.

    Returns:
        Fallback middleware or None.
    """
    from workshop_agent.middleware.fallback import build_fallback_middleware

    return build_fallback_middleware(fallback_model)


def _add_token_tracking() -> Any | None:
    """Build and return token tracking middleware.

    Returns:
        Token tracking middleware or None.
    """
    from workshop_agent.middleware.token_tracking import build_token_tracking_middleware

    return build_token_tracking_middleware()


def _add_hitl(user_config: UserConfig) -> Any | None:
    """Build and return HITL middleware from user config.

    Args:
        user_config: Per-user settings containing HITL configuration.

    Returns:
        HITL middleware or None.
    """
    from workshop_agent.middleware.hitl import build_hitl_middleware

    return build_hitl_middleware(
        approval_required_tools=user_config.human_in_the_loop.approval_required_tools,
        enabled=user_config.human_in_the_loop.enabled,
    )
