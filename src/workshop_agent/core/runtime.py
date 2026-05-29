"""AgentCore Runtime entrypoint + main() for local runs.

This module is the container entrypoint. It also exposes main() for CLI use.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Generator
from typing import Any

from workshop_agent.config.loader import (
    load_active_user_config,
    load_harness_config,
)
from workshop_agent.config.settings import AgentConfig

logger = logging.getLogger(__name__)

_agent_singleton: Any = None
_facade_singleton: Any = None


def sanitize_id(raw: str, default: str = "default") -> str:
    """Coerce an external identifier to AgentCore thread_id / actor_id format.

    AgentCore rejects values containing colons, slashes, or dots.
    Valid pattern: [a-zA-Z0-9][a-zA-Z0-9-_]*

    Args:
        raw: Input identifier.
        default: Value to return if raw is empty after sanitization.

    Returns:
        Sanitized identifier string.
    """
    if not raw:
        return default
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", raw)
    if not cleaned or not cleaned[0].isalnum():
        cleaned = "t_" + cleaned.lstrip("_-")
    return cleaned or default


def _get_agent(model_override: str | None = None) -> Any:
    """Warm-startup singleton: build once per process lifetime.

    Args:
        model_override: Optional model alias to override user config.

    Returns:
        Compiled LangGraph agent.
    """
    global _agent_singleton
    if _agent_singleton is not None:
        return _agent_singleton

    from workshop_agent.core.agent import create_agent
    from workshop_agent.extensions.registry import build_tool_list
    from workshop_agent.observability.tracing import setup_tracing

    env_config = AgentConfig()
    harness_config = load_harness_config()
    user_config = load_active_user_config(harness_config)

    setup_tracing(env_config, user_config, harness_config)

    tools = build_tool_list(user_config, harness_config)
    _agent_singleton = create_agent(env_config, user_config, harness_config, tools, model_override)
    return _agent_singleton


def invoke_agent(
    agent: Any,
    query: str,
    thread_id: str = "default",
    actor_id: str = "default_user",
    recursion_limit: int = 1000,
    callbacks: list[Any] | None = None,
) -> str:
    """Invoke the agent with proper configurable and metadata dual-write.

    actor_id is written to BOTH configurable (runtime context visible to tools)
    AND metadata (persisted in checkpointer JSONB — required for session ownership).

    Args:
        agent: Compiled LangGraph agent.
        query: User message string.
        thread_id: Session identifier.
        actor_id: User / actor identifier.
        recursion_limit: LangGraph recursion cap.
        callbacks: Optional LangChain callbacks (Langfuse handler, etc.).

    Returns:
        Final assistant response string.
    """
    thread_id = sanitize_id(thread_id)
    actor_id = sanitize_id(actor_id)

    from workshop_agent.facade import (
        _content_to_text,
        _detect_pending_interrupt,
        _invoke_agent_sync_or_async,
        _pending_interrupt_message,
    )

    payload = {"messages": [{"role": "user", "content": query}]}
    config: dict = {
        "configurable": {"thread_id": thread_id, "actor_id": actor_id},
        "metadata": {"actor_id": actor_id, "thread_id": thread_id},
        "recursion_limit": recursion_limit,
    }
    if callbacks:
        config["callbacks"] = callbacks
    result = _invoke_agent_sync_or_async(agent, payload, config)

    hitl = _detect_pending_interrupt(agent, config, thread_id)
    if hitl:
        return _pending_interrupt_message(hitl)

    messages = result.get("messages", [])
    if not messages:
        return "No response generated."
    return _content_to_text(messages[-1].content) or "No response generated."


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """AgentCore Runtime handler — works locally and in the managed container.

    Args:
        event: Invocation payload with keys: prompt, thread_id, actor_id.
        context: AgentCore runtime context (optional).

    Returns:
        Dict with statusCode, response, and thread_id.
    """
    query = event.get("prompt", "")
    thread_id = (
        event.get("thread_id")
        or event.get("session_id")
        or getattr(context, "session_id", None)
        or "default"
    )
    actor_id = event.get("actor_id", "default_user")

    try:
        agent = _get_agent()
        response = invoke_agent(agent, query, thread_id=thread_id, actor_id=actor_id)
        return {"statusCode": 200, "response": response, "thread_id": thread_id}
    except Exception as exc:
        logger.exception("Agent handler error: %s", exc)
        return {"statusCode": 500, "response": f"Agent error: {exc}", "thread_id": thread_id}


def _get_facade() -> Any:
    """Return a cached WorkshopAgent facade sharing the compiled agent singleton.

    Returns:
        WorkshopAgent instance.
    """
    global _facade_singleton
    if _facade_singleton is not None:
        return _facade_singleton

    from workshop_agent.facade import WorkshopAgent

    env_config = AgentConfig()
    harness_config = load_harness_config()
    user_config = load_active_user_config(harness_config)
    compiled = _get_agent()
    _facade_singleton = WorkshopAgent(env_config, compiled, user_config, harness_config)
    return _facade_singleton


def _sse_generator(facade: Any, query: str, thread_id: str) -> Generator[str, None, None]:
    """Sync SSE generator that bridges WorkshopAgent.stream() into text/event-stream frames.

    Args:
        facade: WorkshopAgent instance.
        query: User message.
        thread_id: Session identifier.

    Yields:
        SSE-formatted data frames (data: {...}\\n\\n).
    """
    final = ""
    for ev in facade.stream(query, thread_id=thread_id):
        yield f"data: {json.dumps(ev)}\n\n"
        if ev.get("type") == "final_answer":
            final = ev.get("content", "")
    yield f"data: {json.dumps({'statusCode': 200, 'response': final, 'thread_id': thread_id})}\n\n"


def _sse_history_generator(facade: Any, thread_id: str) -> Generator[str, None, None]:
    """SSE generator that yields ONE frame containing the chat history for a thread.

    Calls facade.get_history() which deserialises checkpointer blobs into
    ``{role, content}`` dicts via ``agent.get_state``. Datetimes and other
    non-serialisable objects are coerced to strings via ``default=str``.

    Args:
        facade: WorkshopAgent instance with a compiled agent + checkpointer.
        thread_id: Sanitized session/thread identifier.

    Yields:
        One SSE data frame: ``data: {"type":"history","messages":[...]}\n\n``.
    """
    try:
        messages = facade.get_history(thread_id)
    except Exception as exc:
        logger.error("_sse_history_generator: get_history failed: %s", exc)
        messages = []
    payload = json.dumps({"type": "history", "messages": messages}, default=str)
    yield f"data: {payload}\n\n"


def _sse_resume_generator(
    facade: Any,
    thread_id: str,
    decision: str,
    edited_args: dict | None,
) -> Generator[str, None, None]:
    """SSE generator that bridges WorkshopAgent.resume_after_hitl() into SSE frames.

    Args:
        facade: WorkshopAgent instance.
        thread_id: Session identifier of the interrupted thread.
        decision: "approve" | "reject".
        edited_args: Optional edited tool args.

    Yields:
        SSE-formatted data frames matching the normal-turn event shape.
    """
    try:
        final = facade.resume_after_hitl(thread_id, decision=decision, edited_args=edited_args)
    except Exception as exc:
        yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"
        return
    yield f"data: {json.dumps({'type': 'final_answer', 'content': final})}\n\n"
    yield f"data: {json.dumps({'statusCode': 200, 'response': final, 'thread_id': thread_id})}\n\n"


def _register_agentcore_app() -> Any | None:
    """Register the BedrockAgentCoreApp entrypoint if the SDK is installed.

    Yields streaming events so BedrockAgentCoreApp emits SSE when the client
    sends Accept: text/event-stream. Non-streaming callers receive the last
    yielded event (the final_answer envelope) as a JSON response.

    Returns:
        App instance or None if SDK not available.
    """
    try:
        from bedrock_agentcore.runtime import BedrockAgentCoreApp

        app = BedrockAgentCoreApp()

        @app.entrypoint
        def agentcore_handler(event: dict, context: Any = None) -> Any:
            # Return StreamingResponse directly — bypasses SDK generator detection
            # (async generator path is unreliable in Python 3.13 + OTEL wrapping).
            # SDK's isinstance(result, Response) check passes it straight through.
            from starlette.responses import StreamingResponse

            thread_id = sanitize_id(
                event.get("thread_id")
                or event.get("session_id")
                or getattr(context, "session_id", None)
                or "default"
            )
            facade = _get_facade()
            action = event.get("action")
            if action == "resume":
                gen = _sse_resume_generator(
                    facade,
                    thread_id,
                    decision=event.get("decision", "approve"),
                    edited_args=event.get("edited_args"),
                )
            elif action == "get_history":
                gen = _sse_history_generator(facade, thread_id)
            else:
                gen = _sse_generator(facade, event.get("prompt", ""), thread_id)
            return StreamingResponse(
                gen,
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        return app
    except ImportError:
        logger.debug("bedrock-agentcore SDK not available; skipping app registration.")
        return None


app = _register_agentcore_app()


def main() -> None:
    """Run the agent: cloud path via AgentCore app, local fallback otherwise."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    if app is not None:
        app.run()
    else:
        result = handler({"prompt": "Hello, what can you help me with?"})
        logger.info("Local test response: %s", result.get("response", ""))


if __name__ == "__main__":
    main()
