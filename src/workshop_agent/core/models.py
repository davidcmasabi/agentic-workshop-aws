"""Model picker: maps friendly model names to Bedrock model IDs and init_chat_model.

All AWS calls are deferred — importing this module is safe without credentials.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from botocore.config import Config

logger = logging.getLogger(__name__)

# Canonical mapping: friendly key -> Bedrock cross-region inference profile ID
MODEL_ID_MAP: dict[str, str] = {
    "haiku": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
    "nova-lite": "us.amazon.nova-lite-v1:0",
    "sonnet-4.6": "us.anthropic.claude-sonnet-4-6-v1:0",
}

FALLBACK_ID_MAP: dict[str, str] = {
    "haiku": "us.amazon.nova-lite-v1:0",
    "nova-lite": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
    "sonnet-4.6": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
}


def resolve_model_id(model_alias: str) -> str:
    """Resolve a friendly model alias to a Bedrock model ID.

    Args:
        model_alias: One of haiku | nova-lite | sonnet-4.6, or a raw Bedrock ID.

    Returns:
        Bedrock model ID string.
    """
    return MODEL_ID_MAP.get(model_alias, model_alias)


def resolve_fallback_id(model_alias: str) -> str:
    """Resolve a fallback model ID for the given primary alias.

    Args:
        model_alias: Primary model alias.

    Returns:
        Fallback Bedrock model ID.
    """
    return FALLBACK_ID_MAP.get(model_alias, MODEL_ID_MAP["haiku"])


def get_boto3_session(region: str = "us-east-1", profile: str = "") -> Any:
    """Create a boto3 session that works locally (SSO) and in containers (IAM role).

    Never hardcode profile_name — always use this helper in tools.

    Args:
        region: AWS region name.
        profile: Optional local SSO profile name (ignored in containers).

    Returns:
        A boto3.Session instance.
    """
    import boto3

    if os.environ.get("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI"):
        return boto3.Session(region_name=region)
    if profile:
        try:
            boto3.Session(profile_name=profile)
            return boto3.Session(profile_name=profile, region_name=region)
        except Exception:
            pass
    return boto3.Session(region_name=region)


def build_model(
    model_alias: str,
    region: str = "us-east-1",
    temperature: float = 0.0,
) -> Any:
    """Build the primary chat model (raw ChatBedrockConverse).

    Returns a raw ChatBedrockConverse — NOT wrapped in .with_fallbacks().
    BedrockPromptCachingMiddleware requires the raw type.

    Args:
        model_alias: Friendly alias (haiku | nova-lite | sonnet-4.6).
        region: AWS region name.
        temperature: Model temperature.

    Returns:
        Raw ChatBedrockConverse instance.
    """
    from langchain.chat_models import init_chat_model

    model_id = resolve_model_id(model_alias)
    boto_config = Config(retries={"max_attempts": 5, "mode": "standard"})
    logger.info("Building primary model: %s -> %s", model_alias, model_id)
    return init_chat_model(
        model_id,
        model_provider="bedrock_converse",
        temperature=temperature,
        region_name=region,
        config=boto_config,
    )


def build_fallback_model(
    model_alias: str,
    region: str = "us-east-1",
    temperature: float = 0.0,
) -> Any:
    """Build the fallback chat model for ModelFallbackMiddleware.

    Args:
        model_alias: Primary model alias — fallback is derived from this.
        region: AWS region name.
        temperature: Model temperature.

    Returns:
        Raw ChatBedrockConverse instance for the fallback model.
    """
    from langchain.chat_models import init_chat_model

    fallback_id = resolve_fallback_id(model_alias)
    boto_config = Config(retries={"max_attempts": 5, "mode": "standard"})
    logger.info("Building fallback model: %s", fallback_id)
    return init_chat_model(
        fallback_id,
        model_provider="bedrock_converse",
        temperature=temperature,
        region_name=region,
        config=boto_config,
    )
