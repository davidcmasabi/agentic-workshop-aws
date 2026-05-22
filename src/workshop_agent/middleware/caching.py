"""Bedrock prompt caching middleware factory.

Requires langchain-aws>=1.4.0 which ships BedrockPromptCachingMiddleware.
This caches the system prompt, tool definitions, AND conversation prefix on
every LLM call via wrap_model_call.

Note on minimum token thresholds for cache eligibility:
  ~1024 tokens on Haiku, ~2048 on Sonnet. Below the threshold the marker is
  silently accepted with cache_read staying at 0. Validate on turn 2 with a
  large enough system prompt + tools combo.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def build_caching_middleware(ttl: str = "5m") -> Any:
    """Build BedrockPromptCachingMiddleware.

    Args:
        ttl: Cache time-to-live — "5m" or "1h".

    Returns:
        BedrockPromptCachingMiddleware instance.
    """
    try:
        from langchain_aws.middleware.prompt_caching import BedrockPromptCachingMiddleware

        logger.info("Prompt caching enabled with TTL=%s", ttl)
        return BedrockPromptCachingMiddleware(
            ttl=ttl,
            min_messages_to_cache=0,
            unsupported_model_behavior="warn",
        )
    except ImportError:
        logger.warning(
            "langchain-aws prompt caching not available; skipping. "
            "Upgrade langchain-aws>=1.4.0 to enable."
        )
        return None
