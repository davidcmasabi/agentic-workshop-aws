"""Context compaction middleware for multi-turn Streamlit sessions.

Uses the framework-native SummarizationMiddleware (@before_model hook) so that
long conversations are automatically compacted before each LLM call.

Configuration keys read from config.yaml (agent section):
    compaction_trigger_messages: int  — summarise when this many non-system
        messages accumulate (default 50). Set to 0 to disable compaction.
    compaction_keep_messages: int     — messages to retain after compaction
        (default 20).

The summariser runs on a dedicated haiku instance so it never triggers the
middleware chain recursively.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_DEFAULT_TRIGGER_MESSAGES = 50
_DEFAULT_KEEP_MESSAGES = 20
_SUMMARIZER_MODEL_ID = "us.anthropic.claude-haiku-4-5-20251001-v1:0"


def _build_summarizer(region: str) -> Any:
    """Build a dedicated haiku model instance for summarisation.

    A separate model avoids recursive middleware execution — the summariser
    must NOT be the same object as the agent's primary model.

    Args:
        region: AWS region for the Bedrock client.

    Returns:
        A ChatBedrockConverse instance for summarisation.
    """
    from botocore.config import Config
    from langchain.chat_models import init_chat_model

    boto_config = Config(
        retries={"max_attempts": 3, "mode": "standard"}, max_pool_connections=50
    )
    return init_chat_model(
        _SUMMARIZER_MODEL_ID,
        model_provider="bedrock_converse",
        temperature=0.0,
        region_name=region,
        config=boto_config,
    )


def build_compaction_middleware(
    trigger_messages: int = _DEFAULT_TRIGGER_MESSAGES,
    keep_messages: int = _DEFAULT_KEEP_MESSAGES,
    region: str = "us-east-1",
) -> Any | None:
    """Build the SummarizationMiddleware or None when compaction is disabled.

    Args:
        trigger_messages: Number of messages that triggers compaction.
            Pass 0 to disable compaction entirely.
        keep_messages: Number of most-recent messages to keep after compaction.
        region: AWS region for the summariser model client.

    Returns:
        SummarizationMiddleware instance, or None when disabled.
    """
    if trigger_messages <= 0:
        logger.info("Context compaction disabled (trigger_messages=0).")
        return None

    try:
        from langchain.agents.middleware import SummarizationMiddleware

        summarizer = _build_summarizer(region)
        middleware = SummarizationMiddleware(
            model=summarizer,
            trigger=("messages", trigger_messages),
            keep=("messages", keep_messages),
        )
        logger.info(
            "Compaction middleware enabled: trigger=%d keep=%d",
            trigger_messages,
            keep_messages,
        )
        return middleware
    except Exception as exc:
        logger.warning("Could not build compaction middleware: %s", exc)
        return None
