"""Token tracking middleware via @after_model.

Logs usage_metadata (input, output, cache_read tokens) plus reasoning block
detection after every LLM call. Returns None — observer only, not a mutator.

Critical: @after_model signature is (state, runtime). Extract the latest
message from state["messages"] — do NOT expect the bare response object.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def _extract_usage(state: Any) -> dict | None:
    """Extract usage_metadata from the latest AI message in state.

    Args:
        state: Agent state dict or object.

    Returns:
        usage_metadata dict or None.
    """
    messages = (
        state.get("messages") if isinstance(state, dict) else getattr(state, "messages", None)
    )
    if not messages:
        return None
    last = messages[-1]
    return getattr(last, "usage_metadata", None)


def _count_reasoning_blocks(state: Any) -> int:
    """Count reasoning_content blocks in the last message.

    Reasoning tokens are included in output_tokens (not tracked separately).
    This counter lets us detect when extended thinking fired.

    Args:
        state: Agent state dict or object.

    Returns:
        Number of reasoning_content blocks found.
    """
    messages = (
        state.get("messages") if isinstance(state, dict) else getattr(state, "messages", None)
    )
    if not messages:
        return 0
    content = getattr(messages[-1], "content", None)
    if not isinstance(content, list):
        return 0
    return sum(
        1 for block in content
        if isinstance(block, dict) and block.get("type") == "reasoning_content"
    )


def build_token_tracking_middleware() -> Any:
    """Build the @after_model token tracking decorator.

    Returns:
        after_model-decorated function.
    """
    from langchain.agents.middleware import after_model

    @after_model
    def token_tracking_middleware(state: Any, runtime: Any) -> None:
        """Log token usage from latest AI message including reasoning detection."""
        usage = _extract_usage(state)
        if not usage:
            return None
        reasoning_blocks = _count_reasoning_blocks(state)
        logger.info(
            "Token usage: input=%d output=%d cache_read=%d total=%d reasoning_blocks=%d",
            usage.get("input_tokens", 0),
            usage.get("output_tokens", 0),
            usage.get("input_token_details", {}).get("cache_read", 0),
            usage.get("total_tokens", 0),
            reasoning_blocks,
        )
        return None

    return token_tracking_middleware
