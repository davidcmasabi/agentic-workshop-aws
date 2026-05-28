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

        setup_tracing(env_config, user_config, harness_config)

        tools = build_tool_list(user_config, harness_config)
        compiled = create_agent(
            env_config, user_config, harness_config, tools, model_override
        )

        logger.info(
            "WorkshopAgent ready: user=%s model=%s",
            user_config.user_name,
            model_override or user_config.model,
        )
        return cls(env_config, compiled, user_config, harness_config)

    def invoke(self, message: str, thread_id: str = "default") -> str:
        """Invoke the agent and return the final answer string.

        actor_id is derived from the WORKSHOP_USER env var.
        Both configurable and metadata receive actor_id (dual-write rule).

        Args:
            message: User message.
            thread_id: Session / conversation identifier.

        Returns:
            Final assistant response string.
        """
        from workshop_agent.core.runtime import invoke_agent

        actor_id = sanitize_id(self._user.user_name)
        recursion_limit = self._harness.agent.recursion_limit
        return invoke_agent(
            self._agent,
            message,
            thread_id=thread_id,
            actor_id=actor_id,
            recursion_limit=recursion_limit,
        )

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

        config = _build_config(clean_thread_id, actor_id, recursion_limit)
        event_queue: queue.Queue[dict | None] = queue.Queue()
        token_parts: list[str] = []

        def _producer() -> None:
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(
                    _drain_astream_events(
                        self._agent, message, config, clean_thread_id,
                        event_queue, token_parts,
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

        if not final_answer_sent and token_parts:
            yield {"type": "final_answer", "content": "".join(token_parts)}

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
        config = _build_config(clean_thread_id, actor_id, recursion_limit)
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
        elif token_parts:
            yield {"type": "final_answer", "content": "".join(token_parts)}

    def resume_after_hitl(
        self,
        thread_id: str,
        decision: str = "approve",
        edited_args: dict | None = None,
    ) -> str:
        """Resume an agent interrupted by a HITL approval request.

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

        payload: dict = {"type": decision}
        if edited_args is not None:
            payload["args"] = edited_args

        config = {
            "configurable": {
                "thread_id": clean_thread_id,
                "actor_id": actor_id,
            },
            "metadata": {"actor_id": actor_id, "thread_id": clean_thread_id},
            "recursion_limit": self._harness.agent.recursion_limit,
        }
        resume_command = Command(resume={"decisions": [payload]})
        _dedupe_orphan_tool_results(self._agent, config)
        result = _invoke_agent_sync_or_async(self._agent, resume_command, config)
        messages = result.get("messages", [])
        if not messages:
            return "No response after resume."
        return _content_to_text(messages[-1].content) or "No response after resume."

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
) -> dict:
    """Build a LangGraph run config dict.

    Args:
        thread_id: Sanitized thread identifier.
        actor_id: Sanitized actor identifier.
        recursion_limit: Max recursion steps.

    Returns:
        Config dict with configurable, metadata, and recursion_limit keys.
    """
    return {
        "configurable": {
            "thread_id": thread_id,
            "actor_id": actor_id,
        },
        "metadata": {"actor_id": actor_id, "thread_id": thread_id},
        "recursion_limit": recursion_limit,
    }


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


def _dedupe_orphan_tool_results(agent: Any, config: dict) -> None:
    """Strip the AgentCore checkpointer's placeholder ToolMessages before resume.

    Why: ``langgraph_checkpoint_aws.agentcore.helpers.patch_orphan_tool_calls``
    injects a ``ToolMessage(status="error", content="Tool call '...' was
    interrupted before completion.")`` for every gated ``tool_use`` block that
    HumanInTheLoopMiddleware paused. When the user approves and the middleware
    actually runs the tool, it appends a *second* ToolMessage with the same
    ``tool_call_id``. Bedrock Converse then rejects the message list with
    ``ValidationException: ... duplicate Ids``.

    Fix: identify the placeholders by status + marker text and remove them via
    ``RemoveMessage`` (the only reducer-supported way to delete messages from
    LangGraph state). After the remove, the middleware's fresh ToolMessage is
    the sole result for that ``tool_call_id`` and Bedrock accepts the history.
    """
    try:
        state = agent.get_state(config)
    except Exception as exc:
        logger.debug("dedupe: get_state failed, skipping: %s", exc)
        return

    messages = list(getattr(state, "values", {}).get("messages", []) or [])
    if not messages:
        return

    placeholder_ids = _placeholder_message_ids(messages)
    if not placeholder_ids:
        return

    try:
        from langchain_core.messages import RemoveMessage
    except ImportError:
        logger.warning("dedupe: RemoveMessage unavailable; cannot strip placeholders")
        return

    removals = [RemoveMessage(id=msg_id) for msg_id in placeholder_ids]
    logger.info(
        "Removing %d AgentCore placeholder ToolMessage(s) before HITL resume: %s",
        len(removals),
        placeholder_ids,
    )
    try:
        agent.update_state(config, {"messages": removals})
    except Exception as exc:
        logger.warning("dedupe: update_state failed: %s", exc)


def _placeholder_message_ids(messages: list[Any]) -> list[str]:
    """Return ids of ToolMessages injected by the AgentCore checkpointer.

    Matches on the combination of ``status="error"`` and the fixed marker
    substring the patch helper writes — both signals together so we never
    delete a legitimate failed tool result.
    """
    marker = "was interrupted before completion"
    ids: list[str] = []
    for msg in messages:
        if getattr(msg, "tool_call_id", None) is None:
            continue
        if getattr(msg, "status", None) != "error":
            continue
        content = getattr(msg, "content", "")
        if isinstance(content, str) and marker in content:
            msg_id = getattr(msg, "id", None)
            if msg_id:
                ids.append(msg_id)
    return ids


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

    return {
        "type": "hitl_approval",
        "tool_name": tool_name,
        "tool_args": tool_args,
        "thread_id": thread_id,
    }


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
