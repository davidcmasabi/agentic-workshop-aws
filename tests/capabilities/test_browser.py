"""Tests for capabilities/browser.py — mocked at the SDK + Playwright boundary.

These exercise the real navigate/extract flow without AWS or a real browser by
patching ``BrowserClient`` and ``playwright.sync_api.sync_playwright``.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.capabilities.browser import build_browser_tool


def _fake_playwright(title: str = "Example Domain", body: str = "Example body text"):
    """Build a Playwright context-manager mock returning a page with given content."""
    page = MagicMock()
    page.title.return_value = title
    page.inner_text.return_value = body
    context = MagicMock()
    context.pages = [page]
    browser = MagicMock()
    browser.contexts = [context]
    pw = MagicMock()
    pw.chromium.connect_over_cdp.return_value = browser
    cm = MagicMock()
    cm.__enter__.return_value = pw
    cm.__exit__.return_value = False
    return cm, browser, page


@contextmanager
def _build_with_mocks(cm: object, client: MagicMock) -> Iterator[object]:
    """Yield the browser tool with mocked SDK client and Playwright; cleans up.

    ``BrowserClient`` must be patched during build (captured into the closure)
    and ``sync_playwright`` during invoke, so both patches stay active for the
    whole ``with`` block.
    """
    with (
        patch("bedrock_agentcore.tools.browser_client.BrowserClient", return_value=client),
        patch("playwright.sync_api.sync_playwright", return_value=cm),
    ):
        yield build_browser_tool(region="us-east-1")


class TestBuildBrowserTool:
    def test_returns_none_when_sdk_unavailable(self) -> None:
        with patch.dict("sys.modules", {"bedrock_agentcore.tools.browser_client": None}):
            assert build_browser_tool(region="us-east-1") is None

    def test_returns_none_when_playwright_unavailable(self) -> None:
        with patch.dict("sys.modules", {"playwright.sync_api": None}):
            assert build_browser_tool(region="us-east-1") is None

    def test_navigates_and_extracts_text(self) -> None:
        cm, browser, _ = _fake_playwright()
        client = MagicMock()
        client.generate_ws_headers.return_value = ("wss://remote", {"Authorization": "x"})
        with _build_with_mocks(cm, client) as tool:
            result = tool.invoke({"url": "https://example.com", "task": "find heading"})
        assert "Example Domain" in result and "Example body text" in result
        client.start.assert_called_once()
        client.stop.assert_called_once()
        browser.close.assert_called_once()

    def test_stops_session_on_error(self) -> None:
        cm, _, page = _fake_playwright()
        page.goto.side_effect = RuntimeError("nav timeout")
        client = MagicMock()
        client.generate_ws_headers.return_value = ("wss://remote", {})
        with _build_with_mocks(cm, client) as tool:
            result = tool.invoke({"url": "https://bad.example", "task": "x"})
        assert "browse_web failed" in result
        client.stop.assert_called_once()

    def test_tool_name(self) -> None:
        cm, _, _ = _fake_playwright()
        client = MagicMock()
        client.generate_ws_headers.return_value = ("wss://remote", {})
        with _build_with_mocks(cm, client) as tool:
            assert tool is not None and tool.name == "browse_web"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
