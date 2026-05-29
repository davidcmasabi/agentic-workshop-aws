"""AgentCore Code Interpreter capability — flag-gated.

Returns None when the capability flag is disabled or the SDK is unavailable.
NEVER use subprocess for code execution in production — this is the managed,
sandboxed alternative.

The AgentCore Code Interpreter returns MCP-style streaming results: a ``stream``
of events, each carrying a ``result`` with a ``content`` list of ``{type, text}``
blocks plus optional ``structuredContent`` (stdout/stderr/exitCode) and an
``isError`` flag. We flatten that into a single readable string for the model.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_MAX_OUTPUT_CHARS = 8000


def build_code_interpreter_tool(region: str = "us-east-1") -> Any | None:
    """Build an AgentCore Code Interpreter tool if the SDK is available.

    A single sandbox session is created lazily and reused across calls, so
    variables and imports persist within a conversation (the SDK auto-starts
    the session on first ``execute_code``).

    Args:
        region: AWS region for the Code Interpreter client.

    Returns:
        LangChain tool object for code execution, or None if the SDK is missing.
    """
    try:
        from bedrock_agentcore.tools.code_interpreter_client import CodeInterpreter
        from langchain_core.tools import tool

        from workshop_agent.config.schemas import RunCodeInput
    except ImportError:
        logger.info(
            "AgentCore Code Interpreter SDK not available. "
            "Install bedrock-agentcore and set capabilities.code_interpreter: true."
        )
        return None

    client = CodeInterpreter(region)

    @tool(args_schema=RunCodeInput)
    def run_python(code: str, description: str = "") -> str:
        """Execute Python code in the AgentCore sandbox.

        Use when the user needs calculations, data processing, file analysis,
        or any computation that requires running actual Python code safely.
        Do NOT use subprocess or os.system — this tool is the only approved
        code execution path. Variables persist across calls in the same session.

        Args:
            code: Python code to execute.
            description: Optional description of the code (for logging).

        Returns:
            Combined stdout/stderr output as a string, or an error message.
        """
        if description:
            logger.info("run_python: %s", description)
        try:
            response = client.execute_code(code=code, language="python")
        except Exception as exc:  # noqa: BLE001
            logger.exception("run_python execution failed")
            return f"run_python failed: {exc}"
        return _format_response(response)

    logger.info("AgentCore Code Interpreter tool enabled (region=%s)", region)
    return run_python


def _format_response(response: Any) -> str:
    """Flatten a Code Interpreter streaming response into readable text.

    Args:
        response: Raw ``invoke_code_interpreter`` response (``{"stream": [...]}``).

    Returns:
        Combined output text, prefixed with ``[error]`` when the sandbox flagged
        the execution as failed, or a no-output placeholder.
    """
    texts: list[str] = []
    had_error = False
    for result in _iter_results(response):
        had_error = had_error or bool(result.get("isError"))
        text = _result_text(result)
        if text:
            texts.append(text)
    output = "\n".join(texts).strip()
    if not output:
        return "Code executed with no output."
    output = output[:_MAX_OUTPUT_CHARS]
    return f"[error] {output}" if had_error else output


def _iter_results(response: Any) -> list[dict]:
    """Yield each ``result`` dict from a Code Interpreter stream response.

    Args:
        response: Raw response that may contain a ``stream`` of events.

    Returns:
        List of ``result`` dicts (empty when the shape is unexpected).
    """
    if not isinstance(response, dict):
        return []
    results: list[dict] = []
    for event in response.get("stream", []):
        result = event.get("result") if isinstance(event, dict) else None
        if isinstance(result, dict):
            results.append(result)
    return results


def _result_text(result: dict) -> str:
    """Extract readable text from a single tool ``result`` block.

    Prefers structured stdout/stderr; falls back to joining text content blocks.

    Args:
        result: One ``result`` dict from the stream.

    Returns:
        Readable text for this result (may be empty).
    """
    structured = result.get("structuredContent") or {}
    stdout = (structured.get("stdout") or "").strip()
    stderr = (structured.get("stderr") or "").strip()
    if stdout or stderr:
        return "\n".join(part for part in (stdout, stderr) if part)
    blocks = result.get("content") or []
    parts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
    return "\n".join(p for p in parts if p)
