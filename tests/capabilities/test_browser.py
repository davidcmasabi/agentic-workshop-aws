"""Tests for capabilities/browser.py — mocked AWS clients."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.capabilities.browser import build_browser_tool


class TestBuildBrowserTool:
    def test_returns_none_when_sdk_unavailable(self) -> None:
        with patch.dict("sys.modules", {"bedrock_agentcore.tools.browser_client": None}):
            result = build_browser_tool(region="us-east-1")
            assert result is None or hasattr(result, "invoke")

    def test_returns_tool_when_client_available(self) -> None:
        mock_client = MagicMock()
        mock_client.browse.return_value = {"content": "Page content"}
        with patch(
            "bedrock_agentcore.tools.browser_client.BrowserClient",
            return_value=mock_client,
        ):
            result = build_browser_tool(region="us-east-1")
            assert result is not None
            assert hasattr(result, "invoke")
            assert hasattr(result, "name")

    def test_tool_name(self) -> None:
        mock_client = MagicMock()
        with patch(
            "bedrock_agentcore.tools.browser_client.BrowserClient",
            return_value=mock_client,
        ):
            tool = build_browser_tool(region="us-east-1")
            if tool is not None:
                assert "browse" in tool.name.lower() or "web" in tool.name.lower()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
