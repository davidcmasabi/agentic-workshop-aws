"""AgentCore Browser capability — flag-gated.

Returns None when the capability flag is disabled or a dependency is missing.

The AgentCore Browser is a managed, remote headless Chrome. You drive it over
the Chrome DevTools Protocol (CDP): start a session, fetch a signed WebSocket
URL + auth headers, then connect Playwright to that *remote* browser. Because
we connect over CDP, only the ``playwright`` Python package is required — no
local Chromium download (``playwright install``) is needed.

A fresh browser session is started and stopped per call to avoid leaking remote
sessions or reusing a stale CDP connection.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_MAX_CHARS = 8000
_NAV_TIMEOUT_MS = 30000


def build_browser_tool(region: str = "us-east-1") -> Any | None:
    """Build an AgentCore Browser tool if the SDK and Playwright are available.

    Args:
        region: AWS region for the Browser client.

    Returns:
        LangChain tool object for web browsing, or None if a dependency is missing.
    """
    deps = _import_browser_deps()
    if deps is None:
        return None
    browser_client_cls, tool, browse_input = deps

    @tool(args_schema=browse_input)
    def browse_web(url: str, task: str) -> str:
        """Navigate to a URL and extract its readable text via AgentCore Browser.

        Use when the user needs information from a specific web page. Returns the
        page title and visible text; reason over that text to complete the task.

        Args:
            url: The URL to navigate to.
            task: Plain-language description of what to find on the page.

        Returns:
            Page title and visible text, or an error message.
        """
        client = browser_client_cls(region)
        try:
            client.start()
            return _browse(client, url, task)
        except Exception as exc:  # noqa: BLE001
            logger.exception("browse_web failed for %s", url)
            return f"browse_web failed for {url}: {exc}"
        finally:
            _safe_stop(client)

    logger.info("AgentCore Browser tool enabled (region=%s)", region)
    return browse_web


def _import_browser_deps() -> tuple[Any, Any, Any] | None:
    """Import the SDK, Playwright, and tool decorator, logging what is missing.

    Returns:
        Tuple of (BrowserClient, tool decorator, BrowseInput), or None.
    """
    try:
        from bedrock_agentcore.tools.browser_client import BrowserClient
        from langchain_core.tools import tool

        from workshop_agent.config.schemas import BrowseInput
    except ImportError:
        logger.info(
            "AgentCore Browser SDK not available. "
            "Install bedrock-agentcore and set capabilities.browser: true."
        )
        return None
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        logger.info("Playwright not installed; browse_web disabled. Run `uv add playwright`.")
        return None
    return BrowserClient, tool, BrowseInput


def _browse(client: Any, url: str, task: str) -> str:
    """Connect Playwright to the remote browser over CDP and extract the page.

    Args:
        client: A started ``BrowserClient``.
        url: URL to navigate to.
        task: Advisory description of what to find (echoed in the result header).

    Returns:
        Extracted page content as a string.
    """
    from playwright.sync_api import sync_playwright

    ws_url, headers = client.generate_ws_headers()
    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(ws_url, headers=headers)
        try:
            page = _active_page(browser)
            page.goto(url, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
            return _extract_page(page, url, task)
        finally:
            browser.close()


def _active_page(browser: Any) -> Any:
    """Return a usable page from the remote browser, creating one if needed.

    Args:
        browser: Connected Playwright browser.

    Returns:
        A Playwright page object.
    """
    context = browser.contexts[0] if browser.contexts else browser.new_context()
    return context.pages[0] if context.pages else context.new_page()


def _extract_page(page: Any, url: str, task: str) -> str:
    """Build a readable summary of the loaded page.

    Args:
        page: Playwright page after navigation.
        url: The navigated URL (for the header).
        task: Advisory task description (for the header).

    Returns:
        Header plus normalized visible text, truncated to a safe length.
    """
    title = page.title()
    try:
        body = page.inner_text("body")
    except Exception:  # noqa: BLE001
        body = page.content()
    body = " ".join((body or "").split())[:_MAX_CHARS]
    header = f"URL: {url}\nTitle: {title}\nTask: {task}\n\n"
    return header + (body or "No readable text content found.")


def _safe_stop(client: Any) -> None:
    """Stop the browser session, swallowing teardown errors.

    Args:
        client: The ``BrowserClient`` to stop.
    """
    try:
        client.stop()
    except Exception as exc:  # noqa: BLE001
        logger.debug("browser session stop failed: %s", exc)
