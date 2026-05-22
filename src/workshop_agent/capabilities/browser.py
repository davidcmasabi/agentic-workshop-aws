"""AgentCore Browser capability — flag-gated.

Returns None when the capability flag is disabled or the SDK is unavailable.
All AWS calls are deferred to invocation time.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def build_browser_tool(region: str = "us-east-1") -> Any | None:
    """Build an AgentCore Browser tool if the SDK is available.

    Args:
        region: AWS region for the Browser client.

    Returns:
        LangChain tool object for browser use, or None.
    """
    try:
        from bedrock_agentcore.tools.browser_client import BrowserClient
        from langchain_core.tools import tool
        from pydantic import BaseModel, Field

        class BrowseInput(BaseModel):
            """Input schema for browser navigation."""

            url: str = Field(description="The URL to navigate to and retrieve content from.")
            task: str = Field(
                description="Plain-language description of what to extract or do on the page."
            )

        browser_client = BrowserClient(region_name=region)

        @tool(args_schema=BrowseInput)
        def browse_web(url: str, task: str) -> str:
            """Navigate to a URL and extract content using AgentCore Browser.

            Use when the user needs to retrieve information from a specific web page,
            interact with web forms, or extract structured data from HTML content.

            Args:
                url: The URL to navigate to.
                task: What to extract or do on the page.

            Returns:
                Extracted page content as a string, or an error message.
            """
            try:
                result = browser_client.navigate(url=url, task=task)
                return str(result) if result else f"No content retrieved from {url}."
            except Exception as exc:
                return f"browser_web failed for {url}: {exc}"

        logger.info("AgentCore Browser tool enabled (region=%s)", region)
        return browse_web

    except ImportError:
        logger.info(
            "AgentCore Browser SDK not available. "
            "Install bedrock-agentcore>=1.4 and set capabilities.browser=true."
        )
        return None
    except Exception as exc:
        logger.error("Failed to build Browser tool: %s", exc)
        return None
