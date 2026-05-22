"""Core sub-package: agent assembly, runtime, models, and prompts."""

from workshop_agent.core.agent import create_agent
from workshop_agent.core.models import (
    MODEL_ID_MAP,
    build_fallback_model,
    build_model,
    get_boto3_session,
    resolve_fallback_id,
    resolve_model_id,
)
from workshop_agent.core.prompts import SYSTEM_PROMPT
from workshop_agent.core.runtime import handler, invoke_agent, sanitize_id

__all__ = [
    "MODEL_ID_MAP",
    "SYSTEM_PROMPT",
    "build_fallback_model",
    "build_model",
    "create_agent",
    "get_boto3_session",
    "handler",
    "invoke_agent",
    "resolve_fallback_id",
    "resolve_model_id",
    "sanitize_id",
]
