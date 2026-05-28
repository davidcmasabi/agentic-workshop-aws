"""Tool-call dedupe middleware.

Workaround for the well-documented LangGraph HITL double-execution bug
(see langchain-ai/langgraph#4397 and langchain-ai/langchain#33787). When
``HumanInTheLoopMiddleware`` resumes after an Approve decision the persisted
message history can end up with:

  * an ``AIMessage`` whose ``tool_calls`` list contains the same ``id`` twice,
  * or two ``ToolMessage`` objects sharing the same ``tool_call_id``.

Bedrock Converse rejects either case with
``ValidationException: ... duplicate Ids: tooluse_X``.

There is no AgentCore-side flag to suppress this, and ``RemoveMessage`` via
``update_state`` does NOT persist for snapshot-based checkpointers like
``AgentCoreMemorySaver`` (it re-serialises the full ``messages`` channel each
turn). The clean fix is to rewrite the request the model sees — keep the last
occurrence of every ``tool_call_id`` — without touching state or the
checkpoint.

This sits in ``wrap_model_call`` because that is the only hook where we can
mutate the actual list sent to Bedrock without it being merged back through
``add_messages``.
"""

from __future__ import annotations

import logging
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, ToolMessage

logger = logging.getLogger(__name__)


class ToolCallDedupeMiddleware(AgentMiddleware):
    """Strip duplicate tool_use / tool_result blocks from the model request."""

    def wrap_model_call(self, request: Any, handler: Any) -> Any:
        """Dedupe before delegating to the model handler."""
        original = list(request.messages or [])
        deduped, removed = _dedupe_messages(original)
        if removed:
            logger.info(
                "Tool-call dedupe: dropped %d duplicate block(s) before model call",
                removed,
            )
            request.messages = deduped
        return handler(request)

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        """Async variant — same dedupe before awaiting the handler."""
        original = list(request.messages or [])
        deduped, removed = _dedupe_messages(original)
        if removed:
            logger.info(
                "Tool-call dedupe: dropped %d duplicate block(s) before model call",
                removed,
            )
            request.messages = deduped
        return await handler(request)


def _dedupe_messages(messages: list[Any]) -> tuple[list[Any], int]:
    """Return (cleaned messages, count of dropped blocks).

    Walks messages in reverse so the *last* occurrence of every tool_call_id
    wins — that matches Bedrock-correct semantics where the most recent tool
    result is the source of truth.
    """
    kept_tool_call_ids: set[str] = set()
    kept_messages: list[Any] = []
    dropped = 0

    for msg in reversed(messages):
        if isinstance(msg, ToolMessage):
            tcid = getattr(msg, "tool_call_id", None)
            if tcid and tcid in kept_tool_call_ids:
                dropped += 1
                continue
            if tcid:
                kept_tool_call_ids.add(tcid)
            kept_messages.append(msg)
            continue

        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            unique_tool_calls = _dedupe_tool_calls(msg.tool_calls)
            dropped += len(msg.tool_calls) - len(unique_tool_calls)
            if unique_tool_calls != list(msg.tool_calls):
                msg = msg.model_copy(update={"tool_calls": unique_tool_calls})
            kept_messages.append(msg)
            continue

        kept_messages.append(msg)

    kept_messages.reverse()
    return kept_messages, dropped


def _dedupe_tool_calls(tool_calls: list[dict]) -> list[dict]:
    """Keep the last occurrence of each tool_call id, preserving order."""
    seen: set[str] = set()
    out: list[dict] = []
    for tc in reversed(tool_calls):
        tcid = tc.get("id") if isinstance(tc, dict) else getattr(tc, "id", None)
        if tcid and tcid in seen:
            continue
        if tcid:
            seen.add(tcid)
        out.append(tc)
    out.reverse()
    return out


def build_tool_call_dedupe_middleware() -> ToolCallDedupeMiddleware:
    """Factory used by the middleware stack assembler."""
    return ToolCallDedupeMiddleware()
