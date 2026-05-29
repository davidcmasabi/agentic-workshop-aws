"""WorkshopAgent public façade — the API the UI and eval agents build against.

All public methods are documented in claude_docs/architecture/harness_api.md.

Interrupt mechanism (installed langgraph):
    When interrupt() is called inside a node, GraphInterrupt is raised but
    suppressed internally by the Pregel loop. The astream/astream_events
    generator finishes NORMALLY (on_chain_end fires, not on_chain_error).
    Pending interrupts are accessible via get_state(config).interrupts —
    a tuple[Interrupt, ...] where each Interrupt.value is the dict passed to
    interrupt() in the HITL middleware: {"tool": <name>, "args": <dict>}.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import threading
from collections.abc import AsyncGenerator, Generator
from typing import Any

from workshop_agent.config.loader import (
    load_active_user_config,
    load_harness_config,
)
from workshop_agent.config.schemas import RegistryInfo
from workshop_agent.config.settings import AgentConfig
from workshop_agent.core.runtime import sanitize_id


def _content_to_text(content: Any) -> str:
    """Flatten LangChain message content into plain text.

    Bedrock/Anthropic chat streams yield chunks whose `.content` may be:
      - a plain string, or
      - a list of content-block dicts: [{"type":"text","text":"..."}, ...]

    Args:
        content: Raw chunk content (str | list[dict] | None).

    Returns:
        Concatenated text. Non-text blocks (e.g. tool_use) are dropped — they
        surface as separate streaming events.
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text" and isinstance(block.get("text"), str):
                    parts.append(block["text"])
            elif isinstance(block, str):
                parts.append(block)
        return "".join(parts)
    return str(content)


logger = logging.getLogger(__name__)


class WorkshopAgent:
    """High-level façade over the workshop agent harness.

    Usage:
        agent = WorkshopAgent.from_env()
        answer = agent.invoke("Hello", thread_id="my-session")
        for event in agent.stream("Hello", thread_id="my-session"):
            ...
    """

    def __init__(
        self,
        env_config: AgentConfig,
        compiled_agent: Any,
        user_config: Any,
        harness_config: Any,
    ) -> None:
        """Initialise with pre-built components.

        Prefer WorkshopAgent.from_env() over direct construction.

        Args:
            env_config: Environment settings.
            compiled_agent: Compiled LangGraph agent.
            user_config: Loaded UserConfig.
            harness_config: Loaded HarnessConfig.
        """
        self._env = env_config
        self._agent = compiled_agent
        self._user = user_config
        self._harness = harness_config
        # Set by from_env() when Langfuse keys are present (local only).
        self._langfuse_handler: Any | None = None

    def _callbacks(self) -> list[Any]:
        """Return the per-call LangChain callback list (Langfuse handler only)."""
        return [self._langfuse_handler] if self._langfuse_handler else []

    @classmethod
    def from_env(cls, model_override: str | None = None) -> WorkshopAgent:
        """Build a WorkshopAgent from YAML configs and .env secrets.

        Reads active_user from config.yaml, loads configs/users/<user>.yaml,
        then assembles the agent with all configured middleware, memory, tools,
        MCPs, and skills.

        Args:
            model_override: Optional model alias (haiku | nova-lite | sonnet-4.6)
                            that overrides the per-user config value.

        Returns:
            Ready-to-use WorkshopAgent instance.
        """
        from workshop_agent.core.agent import create_agent
        from workshop_agent.extensions.registry import build_tool_list
        from workshop_agent.observability.tracing import setup_tracing

        env_config = AgentConfig()
        harness_config = load_harness_config()
        user_config = load_active_user_config(harness_config)

        langfuse_handler = setup_tracing(env_config, user_config, harness_config)

        tools = build_tool_list(user_config, harness_config)
        compiled = create_agent(env_config, user_config, harness_config, tools, model_override)

        logger.info(
            "WorkshopAgent ready: user=%s model=%s",
            user_config.user_name,
            model_override or user_config.model,
        )
        instance = cls(env_config, compiled, user_config, harness_config)
        instance._langfuse_handler = langfuse_handler
        return instance

    def invoke(self, message: str, thread_id: str = "default") -> str:
        """Invoke the agent and return the final answer string.

        actor_id is derived from the WORKSHOP_USER env var.
        Both configurable and metadata receive actor_id (dual-write rule).
        When the graph pauses for HITL, returns a descriptive pending message
        instead of "No response generated."

        Args:
            message: User message.
            thread_id: Session / conversation identifier.

        Returns:
            Final assistant response string, or a pending-approval message.
        """
        actor_id = sanitize_id(self._user.user_name)
        clean_thread_id = sanitize_id(thread_id)
        recursion_limit = self._harness.agent.recursion_limit
        config = _build_config(
            clean_thread_id, actor_id, recursion_limit, callbacks=self._callbacks()
        )
        payload = {"messages": [{"role": "user", "content": message}]}
        result = _invoke_agent_sync_or_async(self._agent, payload, config)

        hitl = _detect_pending_interrupt(self._agent, config, clean_thread_id)
        if hitl:
            return _pending_interrupt_message(hitl)

        text = _extract_ai_text_from_result(result)
        if text:
            return text

        recovered = _recover_final_text_from_state(self._agent, config)
        if recovered:
            return recovered

        return "No response generated."

    def stream(
        self,
        message: str,
        thread_id: str = "default",
    ) -> Generator[dict, None, None]:
        """Stream typed events for a user message as a true incremental generator.

        Events are yielded live via a thread+queue bridge so token events
        reach the caller immediately rather than after full collection.
        After the astream_events generator finishes, get_state() is called to
        detect pending HITL interrupts — the correct mechanism for interrupt()
        in the installed langgraph version.

        Yields dicts with a 'type' key. Event types:
          - token          — assistant token chunk
          - tool_call      — tool invocation starting
          - tool_result    — tool result returned
          - hitl_approval  — human approval needed (contains thread_id for resume)
          - final_answer   — complete response text
          - error          — an error occurred

        Args:
            message: User message.
            thread_id: Session identifier.

        Yields:
            Event dicts with 'type' and event-specific fields.
        """
        actor_id = sanitize_id(self._user.user_name)
        recursion_limit = self._harness.agent.recursion_limit
        clean_thread_id = sanitize_id(thread_id)

        config = _build_config(
            clean_thread_id, actor_id, recursion_limit, callbacks=self._callbacks()
        )
        event_queue: queue.Queue[dict | None] = queue.Queue()
        token_parts: list[str] = []

        def _producer() -> None:
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(
                    _drain_astream_events(
                        self._agent,
                        message,
                        config,
                        clean_thread_id,
                        event_queue,
                        token_parts,
                    )
                )
                hitl = _detect_pending_interrupt(self._agent, config, clean_thread_id)
                if hitl:
                    event_queue.put(hitl)
            except Exception as exc:
                logger.error("stream producer error: %s", exc)
                event_queue.put({"type": "error", "message": str(exc)})
            finally:
                loop.close()
                event_queue.put(None)

        thread = threading.Thread(target=_producer, daemon=True)
        thread.start()

        final_answer_sent = False
        try:
            while True:
                item = event_queue.get()
                if item is None:
                    break
                yield item
                if item.get("type") == "hitl_approval":
                    final_answer_sent = True
                    break
        except Exception as exc:
            logger.error("stream consumer error: %s", exc)
            yield {"type": "error", "message": str(exc)}
        finally:
            thread.join(timeout=30)

        if not final_answer_sent:
            if token_parts:
                yield {"type": "final_answer", "content": "".join(token_parts)}
            else:
                # No tokens streamed AND no HITL: typically the guardrail
                # short-circuit (jump_to="end" injects a fallback AIMessage that
                # never goes through the model so no token events fire). Recover
                # the message from state so the UI shows the actual refusal
                # instead of a generic "no response" fallback. Mirrors astream().
                recovered = _recover_final_text_from_state(self._agent, config)
                if recovered:
                    yield {"type": "final_answer", "content": recovered}

    async def astream(
        self,
        message: str,
        thread_id: str = "default",
    ) -> AsyncGenerator[dict, None]:
        """Async generator variant of stream() for use with BedrockAgentCoreApp.

        BedrockAgentCoreApp requires an async generator (async def + yield) to
        enable SSE streaming. This method consumes LangGraph's astream_events
        directly on the event loop without a thread/queue bridge.

        Yields dicts with the same 'type' key contract as stream().

        Args:
            message: User message.
            thread_id: Session identifier.

        Yields:
            Event dicts with 'type' and event-specific fields.
        """
        actor_id = sanitize_id(self._user.user_name)
        recursion_limit = self._harness.agent.recursion_limit
        clean_thread_id = sanitize_id(thread_id)
        config = _build_config(
            clean_thread_id, actor_id, recursion_limit, callbacks=self._callbacks()
        )
        token_parts: list[str] = []

        async for raw_event in self._agent.astream_events(
            {"messages": [{"role": "user", "content": message}]},
            config=config,
            version="v2",
        ):
            processed = _process_event(raw_event, clean_thread_id)
            if processed:
                if processed["type"] == "token":
                    token_parts.append(processed["content"])
                yield processed

        hitl = _detect_pending_interrupt(self._agent, config, clean_thread_id)
        if hitl:
            yield hitl
            return

        if token_parts:
            yield {"type": "final_answer", "content": "".join(token_parts)}
            return

        # No tokens streamed AND no HITL: that's the guardrail short-circuit
        # path (jump_to="end" returns a fallback AIMessage) or the agent
        # finishing with a non-streamed message. Pull the final assistant text
        # from state so the UI shows the actual response instead of "no text".
        recovered = _recover_final_text_from_state(self._agent, config)
        if recovered:
            yield {"type": "final_answer", "content": recovered}

    def resume_after_hitl(
        self,
        thread_id: str,
        decision: str = "approve",
        edited_args: dict | None = None,
    ) -> str:
        """Resume an agent interrupted by a HITL approval request.

        Reads the current interrupt state to determine how many hanging tool
        calls are pending and builds a matching number of decision entries.
        This prevents the ValueError that occurs when the model emitted parallel
        gated tool calls and LangGraph expects N decisions but receives 1.

        After invoking, walks result messages for the last real AIMessage text.
        If nothing found there, falls back to persisted state via get_state().
        If the resume triggered a second interrupt, returns the pending-approval
        message instead of the empty fallback.

        Args:
            thread_id: The thread that was interrupted.
            decision: "approve" | "reject".
            edited_args: Modified tool args for "edit" decisions.

        Returns:
            Final answer string after resuming.
        """
        from langgraph.types import Command

        actor_id = sanitize_id(self._user.user_name)
        clean_thread_id = sanitize_id(thread_id)
        config = _build_config(
            clean_thread_id,
            actor_id,
            self._harness.agent.recursion_limit,
            callbacks=self._callbacks(),
        )

        pending_count = _get_pending_decision_count(self._agent, config)
        single_decision: dict = {"type": decision}
        if edited_args is not None:
            single_decision["args"] = edited_args
        decisions = [single_decision] * pending_count

        resume_command = Command(resume={"decisions": decisions})
        result = _invoke_agent_sync_or_async(self._agent, resume_command, config)

        text = _extract_ai_text_from_result(result)
        if text:
            return text

        second_interrupt = _detect_pending_interrupt(self._agent, config, clean_thread_id)
        if second_interrupt:
            return _pending_interrupt_message(second_interrupt)

        recovered = _recover_final_text_from_state(self._agent, config)
        if recovered:
            return recovered

        return "No response after resume."

    def list_sessions(self) -> list[dict]:
        """Return all sessions from AgentCore Memory for the current user.

        Returns:
            List of session dicts. Empty list when memory is not configured.
        """
        from workshop_agent.memory.agentcore_memory import list_sessions

        return list_sessions(
            self._user.aws.agentcore_memory_id,
            self._harness.aws.region,
            actor_id=sanitize_id(self._user.user_name),
        )

    def get_history(self, thread_id: str) -> list[dict]:
        """Return the chat history for a session as ``{role, content}`` dicts.

        Why this isn't ``list_events``: AgentCoreMemorySaver checkpoints state
        as opaque ``blob`` payloads in AgentCore Memory, *not* as
        ``conversational`` events. ``list_events`` therefore returns binary
        blobs with no readable text. The correct path is ``agent.get_state``,
        which goes through the checkpointer and deserialises the blob back
        into LangChain message objects.
        """
        clean_thread_id = sanitize_id(thread_id)
        actor_id = sanitize_id(self._user.user_name)
        config = {
            "configurable": {"thread_id": clean_thread_id, "actor_id": actor_id},
            "metadata": {"actor_id": actor_id, "thread_id": clean_thread_id},
        }
        try:
            state = self._agent.get_state(config)
        except Exception as exc:
            logger.error("get_history: get_state failed: %s", exc)
            return []

        messages = list(getattr(state, "values", {}).get("messages", []) or [])
        history: list[dict] = []
        for msg in messages:
            text = _content_to_text(getattr(msg, "content", ""))
            if not text or not text.strip():
                continue
            msg_type = getattr(msg, "type", "")
            if msg_type in {"human", "user"}:
                history.append({"role": "user", "content": text})
            elif msg_type in {"ai", "assistant"}:
                history.append({"role": "assistant", "content": text})
            # tool / system messages intentionally skipped — chat-only history.
        return history

    def registry(self) -> dict:
        """Return a dict with tools, mcps, and skills lists.

        Returns:
            Dict with keys: tools (list[str]), mcps (list[str]), skills (list[dict]).
        """
        from workshop_agent.extensions.registry import get_registry_info

        info: RegistryInfo = get_registry_info(self._user, self._harness)
        return info.model_dump()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _build_config(
    thread_id: str,
    actor_id: str,
    recursion_limit: int,
    callbacks: list[Any] | None = None,
) -> dict:
    """Build a LangGraph run config dict.

    Args:
        thread_id: Sanitized thread identifier.
        actor_id: Sanitized actor identifier.
        recursion_limit: Max recursion steps.
        callbacks: Optional LangChain callbacks (e.g. Langfuse handler) to
            attach to this invocation. LangChain v1 removed the global
            callback manager, so handlers must be passed per-call.

    Returns:
        Config dict with configurable, metadata, recursion_limit, callbacks.
    """
    config: dict = {
        "configurable": {
            "thread_id": thread_id,
            "actor_id": actor_id,
        },
        "metadata": {
            "actor_id": actor_id,
            "thread_id": thread_id,
            "langfuse_session_id": thread_id,
            "langfuse_user_id": actor_id,
        },
        "recursion_limit": recursion_limit,
    }
    if callbacks:
        config["callbacks"] = callbacks
    return config


async def _drain_astream_events(
    agent: Any,
    message: str,
    config: dict,
    thread_id: str,
    event_queue: queue.Queue[dict | None],
    token_parts: list[str],
) -> None:
    """Consume astream_events and put processed events onto the queue.

    Args:
        agent: Compiled LangGraph agent.
        message: User message string.
        config: LangGraph run config.
        thread_id: Current thread ID for HITL events.
        event_queue: Queue to push typed event dicts onto.
        token_parts: Mutable list accumulating token content strings.
    """
    async for raw_event in agent.astream_events(
        {"messages": [{"role": "user", "content": message}]},
        config=config,
        version="v2",
    ):
        processed = _process_event(raw_event, thread_id)
        if processed:
            if processed["type"] == "token":
                token_parts.append(processed["content"])
            event_queue.put(processed)


def _extract_ai_text_from_result(result: dict) -> str:
    """Walk result messages backward to find the last AIMessage with text.

    After a resume invoke, the result dict may contain ToolMessages at the
    tail (tool ran) or no messages at all. We walk backward and return the
    first real AI text we find, skipping non-AI message types.

    Args:
        result: The dict returned by agent.invoke / ainvoke.

    Returns:
        Last AI assistant text, or empty string if none found.
    """
    messages = result.get("messages", []) or []
    for msg in reversed(messages):
        if getattr(msg, "type", "") not in {"ai", "assistant"}:
            continue
        text = _content_to_text(getattr(msg, "content", ""))
        if text and text.strip():
            return text
    return ""


def _recover_final_text_from_state(agent: Any, config: dict) -> str:
    """Pull the last assistant text from state when streaming yielded nothing.

    Covers two cases that legitimately produce zero stream events:
    1. Guardrail middleware short-circuits with ``jump_to="end"`` and a
       fallback ``AIMessage`` — never reaches the model so no token events.
    2. Agent finishes with an already-materialised message (e.g. compaction
       summary, cached response) that wasn't emitted as a stream chunk.
    """
    try:
        state = agent.get_state(config)
    except Exception as exc:
        logger.debug("recover: get_state failed: %s", exc)
        return ""

    messages = list(getattr(state, "values", {}).get("messages", []) or [])
    for msg in reversed(messages):
        if getattr(msg, "type", "") not in {"ai", "assistant"}:
            continue
        text = _content_to_text(getattr(msg, "content", ""))
        if text and text.strip():
            return text
    return ""


def _invoke_agent_sync_or_async(agent: Any, payload: Any, config: dict) -> dict:
    """Invoke a LangGraph agent, falling back to ``ainvoke`` when needed.

    Why: MCP tools and other async-only ``StructuredTool``s raise
    ``StructuredTool does not support sync invocation`` when reached via the
    sync code path. We try sync first (fast, no event loop), and fall back to
    running ``ainvoke`` in a fresh event loop on a worker thread when sync
    fails for that reason — Streamlit's script thread does not own a loop, so
    ``asyncio.run`` is safe there.
    """
    import asyncio
    import concurrent.futures

    try:
        return agent.invoke(payload, config=config)
    except NotImplementedError as exc:
        if "sync invocation" not in str(exc):
            raise
    except RuntimeError as exc:
        if "sync invocation" not in str(exc).lower():
            raise

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(agent.ainvoke(payload, config=config))

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(lambda: asyncio.run(agent.ainvoke(payload, config=config)))
        return future.result()


def _detect_pending_interrupt(
    agent: Any,
    config: dict,
    thread_id: str,
) -> dict | None:
    """Check the checkpointed state for pending HITL interrupts after streaming.

    LangGraph's interrupt() suppresses GraphInterrupt internally — the stream
    ends normally. Pending interrupts are exposed via get_state().interrupts.

    Args:
        agent: Compiled LangGraph agent with a checkpointer.
        config: LangGraph run config (must include thread_id in configurable).
        thread_id: Current thread ID to embed in the returned event.

    Returns:
        hitl_approval event dict if a pending interrupt exists, else None.
    """
    try:
        state = agent.get_state(config)
    except Exception as exc:
        logger.warning("get_state failed (no checkpointer?): %s", exc)
        return None

    interrupts = getattr(state, "interrupts", ()) or ()
    if not interrupts:
        return None

    interrupt_value = interrupts[0].value
    tool_name, tool_args = _extract_interrupt_tool_call(interrupt_value)
    pending_count = _count_pending_tool_calls(interrupt_value)

    return {
        "type": "hitl_approval",
        "tool_name": tool_name,
        "tool_args": tool_args,
        "thread_id": thread_id,
        "pending_count": pending_count,
    }


def _get_pending_decision_count(agent: Any, config: dict) -> int:
    """Return the number of decisions required to resume the interrupted graph.

    Reads the current interrupt state and counts action_requests to determine
    how many parallel gated tool calls are hanging.

    Args:
        agent: Compiled LangGraph agent with a checkpointer.
        config: LangGraph run config with thread_id in configurable.

    Returns:
        Number of decisions needed (minimum 1).
    """
    try:
        state = agent.get_state(config)
    except Exception as exc:
        logger.warning("get_state failed in resume: %s", exc)
        return 1

    interrupts = getattr(state, "interrupts", ()) or ()
    if not interrupts:
        return 1
    return _count_pending_tool_calls(interrupts[0].value)


def _count_pending_tool_calls(value: Any) -> int:
    """Return the number of hanging tool calls in an interrupt value.

    Args:
        value: The raw interrupt value dict from get_state().interrupts.

    Returns:
        Count of action_requests (minimum 1).
    """
    if not isinstance(value, dict):
        return 1
    action_requests = value.get("action_requests")
    if isinstance(action_requests, list) and action_requests:
        return len(action_requests)
    return 1


def _pending_interrupt_message(interrupt_event: dict) -> str:
    """Format a user-facing message for a pending HITL interrupt.

    Args:
        interrupt_event: The hitl_approval event dict from _detect_pending_interrupt.

    Returns:
        Human-readable string describing the pending approval.
    """
    tool_name = interrupt_event.get("tool_name", "unknown")
    tool_args = interrupt_event.get("tool_args", {})
    args_str = f"({tool_args})" if tool_args else "()"
    return f"Awaiting approval to run: {tool_name}{args_str}. Approve or reject to continue."


def _extract_interrupt_tool_call(value: Any) -> tuple[str, dict]:
    """Pull a tool name + args out of whatever HITL interrupt shape we got.

    ``HumanInTheLoopMiddleware`` (the canonical LangChain path) sends a
    ``HITLRequest`` shaped as
    ``{"action_requests": [{"name": ..., "args": ...}, ...], "review_configs": ...}``.
    The manual ``wrap_tool_call`` fallback sends ``{"tool": ..., "args": ...}``.
    A bare list of action requests is also tolerated.
    """
    if isinstance(value, list) and value:
        value = value[0]

    if not isinstance(value, dict):
        return (str(value), {})

    action_requests = value.get("action_requests")
    if isinstance(action_requests, list) and action_requests:
        first = action_requests[0]
        if isinstance(first, dict):
            return (
                first.get("name") or first.get("action") or first.get("tool") or "",
                first.get("args") or {},
            )

    action_request = value.get("action_request")
    if isinstance(action_request, dict):
        return (
            action_request.get("name")
            or action_request.get("action")
            or action_request.get("tool")
            or "",
            action_request.get("args") or {},
        )

    return (
        value.get("tool") or value.get("name") or value.get("action") or "",
        value.get("args") or value.get("tool_input") or {},
    )


def _process_event(event: dict, thread_id: str) -> dict | None:
    """Convert a LangGraph astream_events v2 event to a typed workshop event.

    Args:
        event: Raw astream_events event dict.
        thread_id: Current thread ID (included in HITL events).

    Returns:
        Typed event dict or None if the event should be skipped.
    """
    kind = event.get("event", "")

    if kind == "on_chat_model_stream":
        chunk = event.get("data", {}).get("chunk")
        raw = getattr(chunk, "content", "") if chunk else ""
        text = _content_to_text(raw)
        if text:
            return {"type": "token", "content": text}

    elif kind == "on_tool_start":
        return {
            "type": "tool_call",
            "tool_name": event.get("name", ""),
            "tool_input": event.get("data", {}).get("input", {}),
        }

    elif kind == "on_tool_end":
        return {
            "type": "tool_result",
            "tool_name": event.get("name", ""),
            "result": str(event.get("data", {}).get("output", "")),
        }

    elif kind == "on_custom_event" and event.get("name") == "hitl_interrupt":
        data = event.get("data", {})
        return {
            "type": "hitl_approval",
            "tool_name": data.get("tool", ""),
            "tool_args": data.get("args", {}),
            "thread_id": thread_id,
        }

    return None
