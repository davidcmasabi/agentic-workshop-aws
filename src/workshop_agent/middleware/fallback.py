"""Model fallback middleware factory.

Uses ModelFallbackMiddleware — NOT primary.with_fallbacks([fallback]).
The .with_fallbacks() wrapper silently collapses BedrockPromptCachingMiddleware
to zero cache hits; ModelFallbackMiddleware keeps the raw model type intact.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def build_fallback_middleware(fallback_model: Any) -> Any:
    """Build ModelFallbackMiddleware with the given fallback model.

    Args:
        fallback_model: Pre-built fallback ChatBedrockConverse instance.

    Returns:
        ModelFallbackMiddleware instance.
    """
    from langchain.agents.middleware.model_fallback import ModelFallbackMiddleware

    logger.info("Model fallback middleware enabled")
    return ModelFallbackMiddleware(fallback_model)
