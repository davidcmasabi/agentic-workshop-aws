"""Tests for capabilities/code_interpreter.py — mocked at the SDK boundary.

These exercise the real tool body and stream parser without touching AWS by
patching ``CodeInterpreter`` so ``execute_code`` returns MCP-style responses.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.capabilities.code_interpreter import (
    _format_response,
    build_code_interpreter_tool,
)


def _stream(stdout: str = "", stderr: str = "", is_error: bool = False) -> dict:
    """Build a realistic Code Interpreter streaming response."""
    return {
        "stream": [
            {
                "result": {
                    "content": [{"type": "text", "text": stdout or stderr}],
                    "structuredContent": {"stdout": stdout, "stderr": stderr, "exitCode": 0},
                    "isError": is_error,
                }
            }
        ]
    }


@contextmanager
def _patched_tool(client: MagicMock) -> Iterator[object]:
    """Yield the tool built with a mocked SDK client; cleans up the patch."""
    with patch(
        "bedrock_agentcore.tools.code_interpreter_client.CodeInterpreter",
        return_value=client,
    ):
        yield build_code_interpreter_tool(region="us-east-1")


class TestFormatResponse:
    def test_extracts_stdout(self) -> None:
        assert _format_response(_stream(stdout="42\n")) == "42"

    def test_flags_errors(self) -> None:
        out = _format_response(_stream(stderr="NameError: x", is_error=True))
        assert out.startswith("[error]") and "NameError" in out

    def test_empty_output_placeholder(self) -> None:
        assert _format_response(_stream()) == "Code executed with no output."

    def test_malformed_response(self) -> None:
        assert _format_response("nonsense") == "Code executed with no output."


class TestBuildCodeInterpreterTool:
    def test_returns_none_when_sdk_unavailable(self) -> None:
        with patch.dict(
            "sys.modules",
            {"bedrock_agentcore.tools.code_interpreter_client": None},
        ):
            assert build_code_interpreter_tool(region="us-east-1") is None

    def test_tool_executes_and_parses(self) -> None:
        client = MagicMock()
        client.execute_code.return_value = _stream(stdout="42\n")
        with _patched_tool(client) as tool:
            assert tool is not None
            assert tool.invoke({"code": "print(6*7)"}) == "42"

    def test_tool_surfaces_execution_exception(self) -> None:
        client = MagicMock()
        client.execute_code.side_effect = RuntimeError("sandbox down")
        with _patched_tool(client) as tool:
            assert "run_python failed" in tool.invoke({"code": "x"})

    def test_tool_name(self) -> None:
        client = MagicMock()
        client.execute_code.return_value = _stream(stdout="1")
        with _patched_tool(client) as tool:
            assert tool is not None and tool.name == "run_python"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
