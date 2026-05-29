"""Observability setup — split by where the agent is running.

Strategy (intentional, simple):

- **Inside AgentCore Runtime (the deployed container):** AgentCore Observability
  is the single source of truth. ADOT auto-instrumentation runs via the
  ``opentelemetry-instrument`` CMD prefix in the Dockerfile, and AgentCore's
  own collector ingests it. We do NOT also start Langfuse in the container —
  running both observability stacks in one process causes OTEL exporter
  contention and is not worth the complexity for a workshop.

- **Local (Streamlit / CLI dev loop):** Langfuse is the dev-friendly tracer.
  We auto-enable it whenever ``LANGFUSE_PUBLIC_KEY`` AND
  ``LANGFUSE_SECRET_KEY`` are present in the environment. No yaml flag, no
  ceremony — keys in ``.env`` is the toggle.

The ``observability.langfuse.enabled`` field has been removed from user yaml;
presence of keys is the contract. If you see a 401 from the OTLP exporter,
your keys belong to a different Langfuse region than the configured host —
set LANGFUSE_HOST to match: US=https://cloud.langfuse.com,
EU=https://cloud.eu.langfuse.com.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from workshop_agent.config.schemas import HarnessConfig, UserConfig
from workshop_agent.config.settings import AgentConfig

logger = logging.getLogger(__name__)


def setup_tracing(
    env_config: AgentConfig,
    user_config: UserConfig,
    harness_config: HarnessConfig,
) -> Any | None:
    """Initialise the right tracing backend and return its LangChain handler.

    Returns the Langfuse ``CallbackHandler`` when running locally with keys, or
    ``None`` otherwise. Callers (facade) attach the handler to every
    ``invoke``/``stream`` config — LangChain v1 dropped the global callback
    manager, so per-call injection is the only supported path.

    Args:
        env_config: Secret config (Langfuse keys and optional host from .env).
        user_config: Per-user config (kept for signature parity; not used for tracing).
        harness_config: Harness config (Langfuse host default from config.yaml).
    """
    del user_config  # kept for signature parity; presence of keys is the toggle now

    if _running_in_agentcore_runtime():
        _log_agentcore_tracing_status()
        return None

    return _setup_langfuse_if_keys_present(env_config, harness_config)


def _running_in_agentcore_runtime() -> bool:
    """True when this process is running inside the deployed AgentCore container.

    AgentCore Runtime sets ``AWS_CONTAINER_CREDENTIALS_RELATIVE_URI`` (ECS-style
    task-role credential delivery) AND our Dockerfile sets
    ``AGENT_OBSERVABILITY_ENABLED=true``. Either signal is enough.
    """
    return bool(
        os.environ.get("AGENT_OBSERVABILITY_ENABLED")
        or os.environ.get("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI")
    )


def _log_agentcore_tracing_status() -> None:
    """Log whether AgentCore OTEL auto-instrumentation is active."""
    otel_active = bool(os.environ.get("OTEL_SERVICE_NAME"))
    logger.info(
        "Tracing backend: AgentCore Observability (ADOT). "
        "OTEL service detected: %s. Langfuse skipped in remote runtime.",
        otel_active,
    )


def _setup_langfuse_if_keys_present(
    env_config: AgentConfig,
    harness_config: HarnessConfig,
) -> Any | None:
    """Return a Langfuse v3 CallbackHandler when local AND keys are configured.

    LangChain 1.x removed ``get_callback_manager``; there is no global
    registry to mutate. The handler must be passed in per-call via
    ``config={"callbacks": [handler]}`` — the facade does that.
    """
    if not env_config.langfuse_public_key or not env_config.langfuse_secret_key:
        logger.info(
            "Langfuse keys not found in .env; skipping local Langfuse setup. "
            "Set LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY to enable."
        )
        return None

    langfuse_host = _resolve_langfuse_host(env_config, harness_config)
    return _init_langfuse_handler(env_config, langfuse_host, env_config.langfuse_export_timeout)


def _resolve_langfuse_host(
    env_config: AgentConfig,
    harness_config: HarnessConfig,
) -> str:
    """Resolve Langfuse host with precedence: .env > config.yaml default.

    Args:
        env_config: Settings with optional LANGFUSE_HOST from .env.
        harness_config: Harness config with the default host.

    Returns:
        The resolved Langfuse host URL.
    """
    host = env_config.langfuse_host or harness_config.observability.langfuse.host
    logger.info(
        "Langfuse host resolved to: %s  "
        "(US keys: https://cloud.langfuse.com, EU keys: https://cloud.eu.langfuse.com). "
        "A subsequent 401 from the OTLP exporter means your LANGFUSE_PUBLIC_KEY / "
        "LANGFUSE_SECRET_KEY do not match this host's region — set LANGFUSE_HOST in "
        ".env to the correct region endpoint.",
        host,
    )
    return host


def _init_langfuse_handler(
    env_config: AgentConfig,
    langfuse_host: str,
    export_timeout: int,
) -> Any | None:
    """Import and initialise the Langfuse v3 CallbackHandler.

    The ``timeout`` parameter on the ``Langfuse`` client controls the HTTP read
    timeout for OTLP span-batch exports (SDK default: 5 s). Raising it to 20 s
    (or the configured ``LANGFUSE_EXPORT_TIMEOUT``) eliminates spurious
    ``Read timed out`` errors on slow batches while traces still appear in
    Langfuse.

    Args:
        env_config: Secrets config carrying public/secret keys.
        langfuse_host: Resolved Langfuse host URL.
        export_timeout: HTTP read timeout in seconds passed to ``Langfuse(timeout=...)``.

    Returns:
        A ``CallbackHandler`` instance, or ``None`` on import/init failure.
    """
    try:
        from langfuse import Langfuse
        from langfuse.langchain import CallbackHandler

        Langfuse(
            public_key=env_config.langfuse_public_key,
            secret_key=env_config.langfuse_secret_key,
            host=langfuse_host,
            timeout=export_timeout,
        )
        handler = CallbackHandler()
        logger.info(
            "Langfuse tracing enabled (host=%s, export_timeout=%ds)",
            langfuse_host,
            export_timeout,
        )
        return handler
    except ImportError as exc:
        logger.warning("Langfuse v3 SDK not installed (%s); run `uv sync` to enable.", exc)
        return None
    except Exception as exc:
        logger.error("Langfuse setup failed: %s", exc)
        return None
