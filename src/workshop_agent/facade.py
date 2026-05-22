"""WorkshopAgent public façade — the API the UI and eval agents build against.

All public methods are documented in claude_docs/architecture/harness_api.md.
"""

from __future__ import annotations

import logging
from collections.abc import Generator
from typing import Any

from workshop_agent.config.loader import (
    load_harness_config,
    load_user_config,
)
from workshop_agent.config.schemas import RegistryInfo
from workshop_agent.config.settings import AgentConfig
from workshop_agent.core.runtime import sanitize_id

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
        """Build a WorkshopAgent from environment variables and YAML configs.

        Loads WORKSHOP_USER from .env, reads configs/users/<user>.yaml and
        config.yaml, then assembles the agent with all configured middleware,
        memory, tools, MCPs, and skills.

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
        user_config = load_user_config(env_config.workshop_user)

        setup_tracing(env_config, user_config)

        tools = build_tool_list(user_config, harness_config, env_config)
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
        """Stream typed events for a user message.

        Yields dicts with a 'type' key. Event types:
          - token          — assistant token chunk
          - tool_call      — tool invocation starting
          - tool_result    — tool result returned
          - hitl_approval  — human approval needed (contains thread_id for resume)
          - final_answer   — complete response text
          - error          — an error occurred

        For HITL approval: when a hitl_approval event arrives, resume with:
            from langgraph.types import Command
            agent.invoke(
                Command(resume={"decisions": [{"type": "approve"}]}),
                config={"configurable": {"thread_id": thread_id}},
            )

        Args:
            message: User message.
            thread_id: Session identifier.

        Yields:
            Event dicts with 'type' and event-specific fields.
        """
        import asyncio

        actor_id = sanitize_id(self._user.user_name)
        recursion_limit = self._harness.agent.recursion_limit
        clean_thread_id = sanitize_id(thread_id)

        config = {
            "configurable": {
                "thread_id": clean_thread_id,
                "actor_id": actor_id,
            },
            "metadata": {"actor_id": actor_id, "thread_id": clean_thread_id},
            "recursion_limit": recursion_limit,
        }

        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

        async_gen = self._agent.astream_events(
            {"messages": [{"role": "user", "content": message}]},
            config=config,
            version="v2",
        )

        async def _collect() -> list[dict]:
            events = []
            async for event in async_gen:
                processed = _process_event(event, clean_thread_id)
                if processed:
                    events.append(processed)
                    if processed.get("type") == "token":
                        final_content_holder.append(processed["content"])
            return events

        final_content_holder: list[str] = []

        try:
            events = loop.run_until_complete(_collect())
            yield from events
            if final_content_holder:
                yield {
                    "type": "final_answer",
                    "content": "".join(final_content_holder),
                }
        except Exception as exc:
            logger.error("stream error: %s", exc)
            yield {"type": "error", "message": str(exc)}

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

        result = self._agent.invoke(
            Command(resume={"decisions": [payload]}),
            config={
                "configurable": {
                    "thread_id": clean_thread_id,
                    "actor_id": actor_id,
                },
                "metadata": {"actor_id": actor_id},
                "recursion_limit": self._harness.agent.recursion_limit,
            },
        )
        messages = result.get("messages", [])
        return str(messages[-1].content) if messages else "No response after resume."

    def list_sessions(self) -> list[dict]:
        """Return all sessions from AgentCore Memory for the current user.

        Returns:
            List of session dicts. Empty list when memory is not configured.
        """
        from workshop_agent.memory.agentcore_memory import list_sessions

        return list_sessions(
            self._env.agentcore_memory_id,
            self._env.aws_region,
        )

    def get_history(self, thread_id: str) -> list[dict]:
        """Return the event history for a specific session.

        Args:
            thread_id: Session identifier.

        Returns:
            List of event dicts for the session.
        """
        from workshop_agent.memory.agentcore_memory import get_session_history

        return get_session_history(
            self._env.agentcore_memory_id,
            thread_id,
            self._env.aws_region,
        )

    def registry(self) -> dict:
        """Return a dict with tools, mcps, and skills lists.

        Returns:
            Dict with keys: tools (list[str]), mcps (list[str]), skills (list[dict]).
        """
        from workshop_agent.extensions.registry import get_registry_info

        info: RegistryInfo = get_registry_info(
            self._user, self._harness, self._env
        )
        return info.model_dump()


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
        content = getattr(chunk, "content", "") if chunk else ""
        if content:
            return {"type": "token", "content": str(content)}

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
