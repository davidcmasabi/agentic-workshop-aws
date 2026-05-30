"""Remote agent adapter — invokes a deployed AgentCore Runtime.

Mirrors the subset of the WorkshopAgent API that the Streamlit UI uses:
  - stream(message, thread_id) -> generator of typed events
  - invoke(message, thread_id) -> str
  - list_sessions() -> list
  - get_history(thread_id) -> list
  - registry() -> dict
  - resume_after_hitl(...) -> str  (no-op for remote; HITL not bridged)

This lets the UI swap between "local in-process agent" and "deployed runtime"
behind one interface.

SSE streaming contract
----------------------
Every ``invoke_agent_runtime`` call below passes ``accept="text/event-stream"``.
This is REQUIRED for incremental streaming — without it the AgentCore proxy
buffers the entire container response and returns it as a single JSON blob,
defeating ``stream()``. The container side (``core/runtime.py``) returns a
Starlette ``StreamingResponse`` so the SSE frames pass through end-to-end.

``runtimeSessionId`` must be at least 33 characters; ``_pad_runtime_session_id``
handles short ``thread_id``s by appending a deterministic suffix so the same
``thread_id`` always maps to the same ``runtimeSessionId``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Generator
from typing import Any

from workshop_agent.config.loader import (
    load_active_user_config,
    load_harness_config,
)
from workshop_agent.core.runtime import sanitize_id
from workshop_agent.memory.agentcore_memory import list_sessions

logger = logging.getLogger(__name__)


class RemoteWorkshopAgent:
    """Thin adapter that calls a deployed AgentCore Runtime via boto3."""

    def __init__(self, user_config: Any, harness_config: Any) -> None:
        self._user = user_config
        self._harness = harness_config
        self._client: Any = None

    @classmethod
    def from_env(cls) -> RemoteWorkshopAgent:
        harness = load_harness_config()
        user = load_active_user_config(harness)
        if not user.aws.runtime_arn:
            raise RuntimeError(
                "aws.runtime_arn is empty in your user config — deploy first with "
                "scripts/deploy.sh, then refresh with bootstrap_user.py --skip-apply."
            )
        return cls(user, harness)

    def _get_client(self) -> Any:
        if self._client is None:
            import boto3
            from botocore.config import Config

            self._client = boto3.client(
                "bedrock-agentcore",
                region_name=self._harness.aws.region,
                config=Config(max_pool_connections=50),
            )
        return self._client

    def stream(
        self,
        message: str,
        thread_id: str = "default",
    ) -> Generator[dict, None, None]:
        try:
            actor_id = sanitize_id(self._user.user_name)
            clean_thread_id = sanitize_id(thread_id)
            runtime_session_id = _pad_runtime_session_id(clean_thread_id)
            payload = json.dumps(
                {"prompt": message, "thread_id": clean_thread_id, "actor_id": actor_id}
            ).encode("utf-8")

            client = self._get_client()
            resp = client.invoke_agent_runtime(
                agentRuntimeArn=self._user.aws.runtime_arn,
                runtimeSessionId=runtime_session_id,
                payload=payload,
                contentType="application/json",
                accept="text/event-stream",
            )
            body = resp.get("response") or resp.get("body")
            yield from _stream_sse_events(body)
        except Exception as exc:
            yield {"type": "error", "message": str(exc)}

    def invoke(self, message: str, thread_id: str = "default") -> str:
        actor_id = sanitize_id(self._user.user_name)
        clean_thread_id = sanitize_id(thread_id)
        runtime_session_id = _pad_runtime_session_id(clean_thread_id)
        payload = json.dumps(
            {"prompt": message, "thread_id": clean_thread_id, "actor_id": actor_id}
        ).encode("utf-8")

        client = self._get_client()
        resp = client.invoke_agent_runtime(
            agentRuntimeArn=self._user.aws.runtime_arn,
            runtimeSessionId=runtime_session_id,
            payload=payload,
            contentType="application/json",
            accept="text/event-stream",
        )
        body = resp.get("response") or resp.get("body")
        text = _decode_runtime_body(body)
        return _extract_response_text(text)

    def list_sessions(self) -> list[dict]:
        return list_sessions(
            self._user.aws.agentcore_memory_id,
            self._harness.aws.region,
            actor_id=sanitize_id(self._user.user_name),
        )

    def get_history(self, thread_id: str) -> list[dict]:
        """Return chat history for a thread by asking the deployed runtime to decode it.

        The deployed container calls ``facade.get_history(thread_id)`` which
        uses ``agent.get_state`` to deserialise opaque checkpointer blobs into
        ``{role, content}`` dicts. The result arrives as a single SSE frame
        ``{"type":"history","messages":[...]}``.

        Args:
            thread_id: Session/thread identifier (will be sanitized).

        Returns:
            List of ``{role, content}`` dicts, or ``[]`` on any error.
        """
        try:
            return self._invoke_get_history(thread_id)
        except Exception as exc:
            logger.error("get_history remote call failed: %s", exc)
            return []

    def _invoke_get_history(self, thread_id: str) -> list[dict]:
        """Send a get_history action to the deployed runtime and parse the SSE response.

        Args:
            thread_id: Session/thread identifier (will be sanitized).

        Returns:
            List of ``{role, content}`` dicts from the history SSE frame.
        """
        actor_id = sanitize_id(self._user.user_name)
        clean_thread_id = sanitize_id(thread_id)
        runtime_session_id = _pad_runtime_session_id(clean_thread_id)
        payload = json.dumps(
            {"action": "get_history", "thread_id": clean_thread_id, "actor_id": actor_id}
        ).encode("utf-8")

        client = self._get_client()
        resp = client.invoke_agent_runtime(
            agentRuntimeArn=self._user.aws.runtime_arn,
            runtimeSessionId=runtime_session_id,
            payload=payload,
            contentType="application/json",
            accept="text/event-stream",
        )
        body = resp.get("response") or resp.get("body")
        return _parse_history_sse(body)

    def registry(self) -> dict:
        """Return the deployed image's registry, derived from the same config.

        The remote runtime is built from this repo's config/tools/skills, so we
        reuse get_registry_info to surface accurate tool/MCP/skill names rather
        than empty stubs — the deployed sidebar then matches what actually loads.

        Returns:
            Dict with tools, mcps, and skills keys.
        """
        from workshop_agent.extensions.registry import get_registry_info

        info = get_registry_info(self._user, self._harness)
        return {"tools": info.tools, "mcps": info.mcps, "skills": info.skills}

    def resume_after_hitl(
        self,
        thread_id: str,
        decision: str = "approve",
        edited_args: dict | None = None,
    ) -> str:
        """Resume a remotely interrupted agent and return the final answer.

        Streams the SSE response, collecting tokens, final_answer events, and
        any second-interrupt hitl_approval events. Returns the richest answer
        available — never an empty string when the runtime did produce output.

        Args:
            thread_id: The thread that was interrupted.
            decision: "approve" | "reject".
            edited_args: Modified tool args for "edit" decisions.

        Returns:
            Final answer string, second-interrupt pending message, or fallback.
        """
        actor_id = sanitize_id(self._user.user_name)
        clean_thread_id = sanitize_id(thread_id)
        runtime_session_id = _pad_runtime_session_id(clean_thread_id)
        body: dict[str, Any] = {
            "action": "resume",
            "thread_id": clean_thread_id,
            "decision": decision,
            "actor_id": actor_id,
        }
        if edited_args is not None:
            body["edited_args"] = edited_args
        payload = json.dumps(body).encode("utf-8")

        client = self._get_client()
        resp = client.invoke_agent_runtime(
            agentRuntimeArn=self._user.aws.runtime_arn,
            runtimeSessionId=runtime_session_id,
            payload=payload,
            contentType="application/json",
            accept="text/event-stream",
        )
        response_body = resp.get("response") or resp.get("body")
        return _extract_resume_answer_from_sse(response_body)


def _parse_history_sse(body: Any) -> list[dict]:
    """Extract the messages list from a history SSE frame.

    Looks for a ``{"type":"history","messages":[...]}`` event in the SSE
    stream and returns the ``messages`` list. Returns ``[]`` if no such
    frame is found or parsing fails.

    Args:
        body: StreamingBody, bytes, or str from invoke_agent_runtime response.

    Returns:
        List of ``{role, content}`` dicts, or ``[]`` on any error.
    """
    for ev in _stream_sse_events(body):
        if ev.get("type") == "history":
            messages = ev.get("messages")
            if isinstance(messages, list):
                return messages
    return []


def _extract_resume_answer_from_sse(body: Any) -> str:
    """Extract the best available answer from an SSE resume response body.

    Prioritises ``final_answer`` events, then accumulated ``token`` chunks,
    then a second ``hitl_approval`` (second interrupt), then a bare
    ``response`` envelope field. Returns a non-empty fallback only when the
    stream produced no usable content at all.

    Args:
        body: StreamingBody, bytes, or str from invoke_agent_runtime.

    Returns:
        Final answer text, or a pending-approval message, or the fallback
        string "No response after resume."
    """
    final = ""
    tokens: list[str] = []
    second_hitl: dict | None = None

    for ev in _stream_sse_events(body):
        ev_type = ev.get("type")
        if ev_type == "token":
            tokens.append(str(ev.get("content", "")))
        elif ev_type == "final_answer":
            final = str(ev.get("content", ""))
        elif ev_type == "hitl_approval":
            second_hitl = ev
        elif ev.get("response"):
            final = str(ev["response"])

    if final:
        return final
    joined_tokens = "".join(tokens)
    if joined_tokens:
        return joined_tokens
    if second_hitl:
        tool_name = second_hitl.get("tool_name", "unknown")
        tool_args = second_hitl.get("tool_args", {})
        args_str = f"({tool_args})" if tool_args else "()"
        return f"Awaiting approval to run: {tool_name}{args_str}. Approve or reject to continue."
    return "No response after resume."


def _pad_runtime_session_id(thread_id: str, min_len: int = 33) -> str:
    """Pad a short thread id up to AgentCore Runtime's 33-char minimum.

    AgentCore's ``runtimeSessionId`` parameter is rejected when shorter than
    33 characters. We append a stable, sha256-derived suffix so the same
    ``thread_id`` always maps to the same ``runtimeSessionId`` — preserving
    session continuity across reruns.
    """
    if len(thread_id) >= min_len:
        return thread_id
    import hashlib

    digest = hashlib.sha256(thread_id.encode("utf-8")).hexdigest()
    needed = min_len - len(thread_id) - 1
    return f"{thread_id}-{digest[:needed]}"


def _stream_sse_events(body: Any) -> Generator[dict, None, None]:
    """Iterate typed event dicts from a StreamingBody SSE response.

    Streams line-by-line so token events reach the caller immediately.

    Args:
        body: StreamingBody, bytes, or str from invoke_agent_runtime response.

    Yields:
        Typed event dicts parsed from SSE data: lines.
    """
    if body is None:
        return

    if hasattr(body, "iter_lines"):
        raw_lines = body.iter_lines(chunk_size=64)
    elif hasattr(body, "read"):
        data = body.read()
        raw_lines = (
            data.decode("utf-8", errors="replace") if isinstance(data, bytes) else str(data)
        ).splitlines()
    elif isinstance(body, bytes):
        raw_lines = body.decode("utf-8", errors="replace").splitlines()
    else:
        raw_lines = str(body).splitlines()

    for line in raw_lines:
        if isinstance(line, bytes):
            line = line.decode("utf-8", errors="replace")
        line = line.strip()
        if not line.startswith("data: "):
            continue
        try:
            ev = json.loads(line[6:])
            if isinstance(ev, dict):
                yield ev
        except (json.JSONDecodeError, ValueError):
            pass


def _decode_runtime_body(body: Any) -> str:
    """Read the response body returned by InvokeAgentRuntime.

    Args:
        body: A StreamingBody, bytes, or str.

    Returns:
        Body content as text.
    """
    if body is None:
        return ""
    if isinstance(body, bytes):
        return body.decode("utf-8", errors="replace")
    if isinstance(body, str):
        return body
    if hasattr(body, "read"):
        data = body.read()
        if isinstance(data, bytes):
            return data.decode("utf-8", errors="replace")
        return str(data)
    return str(body)


def _extract_response_text(raw: str) -> str:
    """Pull the assistant text out of a JSON envelope or SSE stream."""
    if not raw:
        return ""
    if "data: " in raw:
        return _extract_from_sse(raw)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    if isinstance(parsed, dict):
        return str(parsed.get("response") or parsed.get("output") or parsed)
    return str(parsed)


def _extract_from_sse(raw: str) -> str:
    """Extract the final response text from an SSE stream body.

    Args:
        raw: Raw SSE body (data: {...}\\n\\n lines).

    Returns:
        Final assistant response string.
    """
    last_response = ""
    for line in raw.split("\n"):
        line = line.strip()
        if not line.startswith("data: "):
            continue
        try:
            ev = json.loads(line[6:])
            if not isinstance(ev, dict):
                continue
            if ev.get("response"):
                last_response = str(ev["response"])
            elif ev.get("type") == "final_answer":
                last_response = ev.get("content", "")
        except (json.JSONDecodeError, ValueError):
            pass
    return last_response
