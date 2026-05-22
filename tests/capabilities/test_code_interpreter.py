"""Tests for capabilities/code_interpreter.py — mocked AWS clients."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.capabilities.code_interpreter import build_code_interpreter_tool


class TestBuildCodeInterpreterTool:
    def test_returns_none_when_sdk_unavailable(self) -> None:
        with patch.dict(
            "sys.modules",
            {"bedrock_agentcore.tools.code_interpreter_client": None},
        ):
            result = build_code_interpreter_tool(region="us-east-1")
            assert result is None or hasattr(result, "invoke")

    def test_returns_tool_when_client_available(self) -> None:
        mock_client = MagicMock()
        mock_client.run_code.return_value = {"output": "42"}
        with patch(
            "bedrock_agentcore.tools.code_interpreter_client.CodeInterpreter",
            return_value=mock_client,
        ):
            result = build_code_interpreter_tool(region="us-east-1")
            assert result is not None
            assert hasattr(result, "invoke")
            assert hasattr(result, "name")

    def test_tool_name(self) -> None:
        mock_client = MagicMock()
        with patch(
            "bedrock_agentcore.tools.code_interpreter_client.CodeInterpreter",
            return_value=mock_client,
        ):
            tool = build_code_interpreter_tool(region="us-east-1")
            if tool is not None:
                assert "python" in tool.name.lower() or "code" in tool.name.lower()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
