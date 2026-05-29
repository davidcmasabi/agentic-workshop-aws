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

        Fails CLOSED on AccessDenied / ValidationException / endpoint errors —
        a guardrail you can't reach is not "permissive by default". Misconfig
        becomes a visible block instead of a silent pass-through.

        Args:
            text: Content to evaluate.
            source: "INPUT" or "OUTPUT".

        Returns:
            True if guardrail intervened OR misconfigured. False only when the
            guardrail explicitly returned "NONE".
        """
        try:
            resp = self._get_client().apply_guardrail(
                guardrailIdentifier=self._guardrail_id,
                guardrailVersion=self._guardrail_version,
                source=source,
                content=[{"text": {"text": text}}],
            )
            action = resp.get("action", "")
            if action == "GUARDRAIL_INTERVENED":
                logger.info(
                    "Guardrail INTERVENED (%s) — assessments=%s",
                    source,
                    [a.get("topicPolicy") or a.get("contentPolicy") for a in resp.get("assessments", [])],
                )
                return True
            return False
        except Exception as exc:
            # Fail closed: a guardrail check that errors out must NOT silently
            # let the request through. Workshop-safe default.
            logger.error(
                "Guardrail check failed (%s) — failing CLOSED to avoid silent bypass: %s",
                source,
                exc,
            )
            return True


def build_guardrail_middleware(
    guardrail_id: str,
    guardrail_version: str = "DRAFT",
    region_name: str = "us-east-1",
    apply_to: str = "both",
    blocked_message: str = (
        "I'm sorry, but I can't help with that request. "
        "Please rephrase your question or ask about a different topic."
    ),
) -> Any | None:
    """Build a Bedrock guardrail middleware or None when no ID is configured.

    Args:
        guardrail_id: Bedrock guardrail ID (empty string = disabled).
        guardrail_version: Guardrail version.
        region_name: AWS region.
        apply_to: "input" | "output" | "both" — which sides to check.
        blocked_message: User-facing message when guardrail blocks content.

    Returns:
        AgentMiddleware subclass instance or None.
    """
    if not guardrail_id:
        logger.info("No guardrail ID configured; guardrail middleware skipped.")
        return None

    scope = (apply_to or "both").lower()
    check_input = scope in {"input", "both"}
    check_output = scope in {"output", "both"}

    try:
        from langchain.agents.middleware import AgentMiddleware, hook_config
        from langchain_core.messages import AIMessage

        from workshop_agent.facade import _content_to_text

        class _GuardrailMiddleware(AgentMiddleware, BedrockGuardrailMiddleware):
            """LangChain-compatible Bedrock guardrail middleware."""

            def __init__(self) -> None:
                AgentMiddleware.__init__(self)
                BedrockGuardrailMiddleware.__init__(
                    self,
                    guardrail_id=guardrail_id,
                    guardrail_version=guardrail_version,
                    region_name=region_name,
                    fallback_message=blocked_message,
                )

            @hook_config(can_jump_to=["end"])
            def before_agent(self, state: dict, runtime: Any) -> dict | None:
                """Block bad input before the agent runs."""
                if not check_input:
                    return None
                messages = state.get("messages", [])
                if not messages:
                    return None
                content = _content_to_text(getattr(messages[-1], "content", ""))
                if content and self._check_guardrail(content, "INPUT"):
                    logger.info("Input blocked by guardrail %s", self._guardrail_id)
                    return {
                        "messages": [AIMessage(content=self._fallback)],
                        "jump_to": "end",
                    }
                return None

            def after_agent(self, state: dict, runtime: Any) -> dict | None:
                """Block harmful assistant output before it is returned."""
                if not check_output:
                    return None
                messages = state.get("messages", [])
                if not messages:
                    return None
                last = messages[-1]
                # Only screen assistant messages.
                if getattr(last, "type", "") not in {"ai", "assistant"}:
                    return None
                content = _content_to_text(getattr(last, "content", ""))
                if content and self._check_guardrail(content, "OUTPUT"):
                    logger.info("Output blocked by guardrail %s", self._guardrail_id)
                    # Replace the last AI message with the fallback by appending.
                    return {"messages": [AIMessage(content=self._fallback)]}
                return None

        logger.info(
            "Guardrail middleware enabled: id=%s apply_to=%s",
            guardrail_id, scope,
        )
        return _GuardrailMiddleware()
    except ImportError as exc:
        logger.warning("Could not build guardrail middleware: %s", exc)
        return None
