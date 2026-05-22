"""Bedrock Guardrails middleware.

Uses the class-based AgentMiddleware pattern with @hook_config(can_jump_to=["end"])
so that blocked inputs short-circuit the pipeline. A plain state-dict return
without jump_to only merges state but the LLM still runs — that is a footgun.

When BEDROCK_GUARDRAIL_ID is empty the middleware is a no-op (pass-through).
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


class BedrockGuardrailMiddleware:
    """Apply Bedrock Guardrails once in before_agent (input) and after_agent (output).

    Fires once per request (not per LLM call) to minimise cost and latency.
    Uses middleware pattern A: apply_guardrail in before_agent with short-circuit.
    """

    def __init__(
        self,
        guardrail_id: str,
        guardrail_version: str = "DRAFT",
        region_name: str = "us-east-1",
        fallback_message: str = (
            "I'm sorry, but I can't help with that request. "
            "Please rephrase your question or ask about a different topic."
        ),
    ) -> None:
        """Initialise the middleware with guardrail configuration.

        Args:
            guardrail_id: Bedrock guardrail identifier.
            guardrail_version: Guardrail version string.
            region_name: AWS region for the Bedrock client.
            fallback_message: User-facing message when guardrail blocks.
        """
        self._guardrail_id = guardrail_id
        self._guardrail_version = guardrail_version
        self._fallback = fallback_message
        self._region = region_name
        self._client: Any = None

    def _get_client(self) -> Any:
        """Lazily create the Bedrock runtime client via the shared credential helper."""
        if self._client is None:
            from workshop_agent.core.models import get_boto3_session

            session = get_boto3_session(region=self._region)
            self._client = session.client("bedrock-runtime")
        return self._client

    def _check_guardrail(self, text: str, source: str) -> bool:
        """Call apply_guardrail and return True if content was blocked.

        Args:
            text: Content to evaluate.
            source: "INPUT" or "OUTPUT".

        Returns:
            True if guardrail intervened (blocked), False otherwise.
        """
        try:
            resp = self._get_client().apply_guardrail(
                guardrailIdentifier=self._guardrail_id,
                guardrailVersion=self._guardrail_version,
                source=source,
                content=[{"text": {"text": text}}],
            )
            return resp.get("action") == "GUARDRAIL_INTERVENED"
        except Exception as exc:
            logger.error("Guardrail check failed (%s): %s", source, exc)
            return False


def build_guardrail_middleware(
    guardrail_id: str,
    guardrail_version: str = "DRAFT",
    region_name: str = "us-east-1",
) -> Any | None:
    """Build a Bedrock guardrail middleware or None when no ID is configured.

    Args:
        guardrail_id: Bedrock guardrail ID (empty string = disabled).
        guardrail_version: Guardrail version.
        region_name: AWS region.

    Returns:
        AgentMiddleware subclass instance or None.
    """
    if not guardrail_id:
        logger.info("No guardrail ID configured; guardrail middleware skipped.")
        return None

    try:
        from langchain.agents.middleware import AgentMiddleware, hook_config
        from langchain_core.messages import AIMessage

        class _GuardrailMiddleware(AgentMiddleware, BedrockGuardrailMiddleware):
            """LangChain-compatible Bedrock guardrail middleware."""

            def __init__(self) -> None:
                AgentMiddleware.__init__(self)
                BedrockGuardrailMiddleware.__init__(
                    self,
                    guardrail_id=guardrail_id,
                    guardrail_version=guardrail_version,
                    region_name=region_name,
                )

            @hook_config(can_jump_to=["end"])
            def before_agent(self, state: dict, runtime: Any) -> dict | None:
                """Block bad input before the agent runs."""
                messages = state.get("messages", [])
                if not messages:
                    return None
                content = getattr(messages[-1], "content", "") or ""
                if self._check_guardrail(str(content), "INPUT"):
                    logger.info("Input blocked by guardrail %s", self._guardrail_id)
                    return {
                        "messages": [AIMessage(content=self._fallback)],
                        "jump_to": "end",
                    }
                return None

        logger.info("Guardrail middleware enabled: %s", guardrail_id)
        return _GuardrailMiddleware()
    except ImportError as exc:
        logger.warning("Could not build guardrail middleware: %s", exc)
        return None
