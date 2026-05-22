"""Human-in-the-loop (HITL) middleware.

Uses HumanInTheLoopMiddleware from LangChain when available, with a
per-user tool approval list from configs/users/<user>.yaml.

The deny path MUST return a ToolMessage (not a bare string) to keep the
message list balanced — Bedrock rejects unpaired tool_use/tool_result blocks.

Resuming an interrupted invocation:
    agent.invoke(
        Command(resume={"decisions": [{"type": "approve"}]}),
        config={"configurable": {"thread_id": thread_id}},
    )
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def build_hitl_middleware(
    approval_required_tools: list[str],
    enabled: bool = True,
) -> Any | None:
    """Build HumanInTheLoopMiddleware with the configured approval tool list.

    Args:
        approval_required_tools: Tool names that require human approval.
        enabled: Whether HITL is active. Returns None when disabled.

    Returns:
        HumanInTheLoopMiddleware instance, or None if disabled / empty list.
    """
    if not enabled or not approval_required_tools:
        logger.info("HITL middleware disabled or no tools configured.")
        return None

    try:
        from langchain.agents.middleware import HumanInTheLoopMiddleware

        interrupt_on = {
            tool_name: {"allowed_decisions": ["approve", "reject"]}
            for tool_name in approval_required_tools
        }
        logger.info("HITL enabled for tools: %s", approval_required_tools)
        return HumanInTheLoopMiddleware(interrupt_on=interrupt_on)
    except ImportError:
        logger.warning(
            "HumanInTheLoopMiddleware not available; building manual HITL gate."
        )
        return _build_manual_hitl(approval_required_tools)


def _build_manual_hitl(approval_required_tools: list[str]) -> Any | None:
    """Fallback manual HITL using @wrap_tool_call + interrupt().

    Args:
        approval_required_tools: Tool names requiring approval.

    Returns:
        wrap_tool_call-decorated function.
    """
    try:
        from langchain.agents.middleware import wrap_tool_call
        from langchain_core.messages import ToolMessage
        from langgraph.types import interrupt

        gated = set(approval_required_tools)

        @wrap_tool_call
        def hitl_gate(request: Any, handler: Any, **_kw: Any) -> Any:
            """Gate destructive tool calls on human approval via interrupt()."""
            tc = request.tool_call
            name = tc.get("name") if isinstance(tc, dict) else getattr(tc, "name", "")
            tool_call_id = tc.get("id") if isinstance(tc, dict) else getattr(tc, "id", "")
            args = tc.get("args", {}) if isinstance(tc, dict) else getattr(tc, "args", {})
            if name not in gated:
                return handler(request)
            decision = interrupt({"tool": name, "args": args})
            if decision == "approve":
                return handler(request)
            return ToolMessage(
                content=f"Tool call '{name}' was denied by the operator.",
                tool_call_id=tool_call_id,
            )

        logger.info("Manual HITL gate enabled for tools: %s", approval_required_tools)
        return hitl_gate
    except ImportError as exc:
        logger.error("Could not build HITL middleware: %s", exc)
        return None
