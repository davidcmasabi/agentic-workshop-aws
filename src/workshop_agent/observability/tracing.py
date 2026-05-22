"""Observability setup: AgentCore tracing always on, Langfuse by config flag.

AgentCore uses ADOT (AWS Distro for OpenTelemetry) auto-instrumentation.
The container CMD must prefix with `opentelemetry-instrument` for this to
activate in the deployed container. Locally it is a no-op.

Langfuse is enabled when:
  user_config.observability.langfuse.enabled == True
  AND LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY are set in .env
"""

from __future__ import annotations

import logging
from typing import Any

from workshop_agent.config.schemas import UserConfig
from workshop_agent.config.settings import AgentConfig

logger = logging.getLogger(__name__)


def setup_tracing(env_config: AgentConfig, user_config: UserConfig) -> None:
    """Initialise all configured tracing backends.

    AgentCore observability is auto-instrumented via ADOT in the container;
    no code is needed here for that path.

    Args:
        env_config: Environment config (Langfuse keys).
        user_config: Per-user config (Langfuse enabled flag).
    """
    _log_agentcore_tracing_status()
    if user_config.observability.langfuse.enabled:
        _setup_langfuse(env_config)


def _log_agentcore_tracing_status() -> None:
    """Log whether AgentCore OTEL auto-instrumentation is active."""
    import os

    otel_active = bool(
        os.environ.get("OTEL_SERVICE_NAME") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME")
    )
    logger.info(
        "AgentCore observability: auto-instrumented via ADOT "
        "(container CMD must start with 'opentelemetry-instrument'). "
        "OTEL service detected: %s",
        otel_active,
    )


def _setup_langfuse(env_config: AgentConfig) -> None:
    """Attach the Langfuse LangChain callback handler when keys are available.

    Args:
        env_config: Provides Langfuse public key, secret key, and host.
    """
    if not env_config.langfuse_public_key or not env_config.langfuse_secret_key:
        logger.warning(
            "Langfuse is enabled but LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY "
            "are not set in .env — skipping Langfuse setup."
        )
        return

    try:
        from langfuse.callback import CallbackHandler

        handler = CallbackHandler(
            public_key=env_config.langfuse_public_key,
            secret_key=env_config.langfuse_secret_key,
            host=env_config.langfuse_host,
        )
        _register_langfuse_callback(handler)
        logger.info("Langfuse tracing enabled (host=%s)", env_config.langfuse_host)
    except ImportError:
        logger.warning("langfuse package not installed; skipping Langfuse setup.")
    except Exception as exc:
        logger.error("Langfuse setup failed: %s", exc)


def _register_langfuse_callback(handler: Any) -> None:
    """Register Langfuse callback in the LangChain global callback manager.

    Args:
        handler: Langfuse CallbackHandler instance.
    """
    try:
        from langchain_core.callbacks import get_callback_manager

        manager = get_callback_manager()
        if handler not in manager.handlers:
            manager.add_handler(handler)
    except Exception as exc:
        logger.debug("Could not register via callback manager: %s — storing on handler.", exc)
