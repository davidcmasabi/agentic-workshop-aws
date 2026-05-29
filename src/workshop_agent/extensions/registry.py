"""Registry: assembles the full tool list and provides introspection.

The registry enumerates:
  - Drop-in tools from tools/*.py
  - MCP tools from enabled servers
  - Skill catalogue from skills/*/SKILL.md
  - Optional capability tools (Browser, Code Interpreter)
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from workshop_agent.config.schemas import HarnessConfig, RegistryInfo, UserConfig

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[4]


def build_tool_list(
    user_config: UserConfig,
    harness_config: HarnessConfig,
) -> list[Any]:
    """Assemble the complete tool list for the agent.

    Args:
        user_config: Per-user config (MCP servers, skills flag, capabilities).
        harness_config: Harness defaults (paths, region for capability clients).

    Returns:
        Combined list of LangChain tool objects.
    """
    tools: list[Any] = []

    tools.extend(_load_builtin_tools(harness_config))

    if user_config.skills_enabled:
        tools.extend(_load_skill_tools(harness_config))

    tools.extend(_load_mcp_tools(user_config, harness_config))

    tools.extend(_load_capability_tools(user_config, harness_config))

    logger.info("Total tools registered: %d", len(tools))
    return tools


def _load_builtin_tools(harness_config: HarnessConfig) -> list[Any]:
    """Load drop-in tools from the tools/ directory.

    Args:
        harness_config: Provides tools_dir path.

    Returns:
        List of tool objects.
    """
    from workshop_agent.extensions.tools import load_all_tools

    return load_all_tools(harness_config.paths.tools_path)


def _load_skill_tools(harness_config: HarnessConfig) -> list[Any]:
    """Build the read_skill_file tool when skills are enabled.

    Args:
        harness_config: Provides skills_dir path.

    Returns:
        List containing the read_skill_file tool.
    """
    from workshop_agent.extensions.skills import build_read_skill_tool

    tool = build_read_skill_tool(harness_config.paths.skills_path)
    return [tool]


def _load_mcp_tools(
    user_config: UserConfig,
    harness_config: HarnessConfig,
) -> list[Any]:
    """Load MCP tools from the servers listed in user_config.mcp_servers.

    Args:
        user_config: Per-user config with mcp_servers list.
        harness_config: Provides mcp_config path.

    Returns:
        List of MCP tool objects (may be empty if no servers configured).
    """
    if not user_config.mcp_servers:
        return []

    from workshop_agent.config.loader import load_mcp_servers
    from workshop_agent.extensions.mcp import load_mcp_tools_sync

    all_servers = load_mcp_servers(harness_config.paths.mcp_config_path)
    return load_mcp_tools_sync(user_config.mcp_servers, all_servers)


def _load_capability_tools(
    user_config: UserConfig,
    harness_config: HarnessConfig,
) -> list[Any]:
    """Load optional AgentCore capability tools when flags are set.

    Args:
        user_config: Provides capability flags.
        harness_config: Provides AWS region.

    Returns:
        List of capability tool objects.
    """
    tools: list[Any] = []
    region = harness_config.aws.region

    if user_config.capabilities.browser:
        from workshop_agent.capabilities.browser import build_browser_tool

        browser_tool = build_browser_tool(region)
        if browser_tool is not None:
            tools.append(browser_tool)

    if user_config.capabilities.code_interpreter:
        from workshop_agent.capabilities.code_interpreter import build_code_interpreter_tool

        ci_tool = build_code_interpreter_tool(region)
        if ci_tool is not None:
            tools.append(ci_tool)

    return tools


def get_registry_info(
    user_config: UserConfig,
    harness_config: HarnessConfig,
) -> RegistryInfo:
    """Return a RegistryInfo snapshot of what is registered.

    Args:
        user_config: Per-user config.
        harness_config: Harness defaults.

    Returns:
        RegistryInfo with tools, mcps, and skills lists.
    """
    from workshop_agent.config.loader import load_mcp_servers
    from workshop_agent.extensions.skills import discover_skills
    from workshop_agent.extensions.tools import load_all_tools

    tools_dir = harness_config.paths.tools_path
    skills_dir = harness_config.paths.skills_path
    mcp_path = harness_config.paths.mcp_config_path

    all_tools = load_all_tools(tools_dir)
    tool_names = [t.name for t in all_tools if hasattr(t, "name")]

    # Capability tools are loaded by name from user_config flags — the actual
    # tool objects (build_browser_tool / build_code_interpreter_tool) can only
    # be constructed against AWS, but the *names* are deterministic so we surface
    # them here for HITL approval lists, the sidebar registry view, and so users
    # can disable them by flipping the capability flag in their user yaml.
    if user_config.capabilities.browser:
        tool_names.append("browse_web")
    if user_config.capabilities.code_interpreter:
        tool_names.append("run_python")

    all_servers = load_mcp_servers(mcp_path)
    mcp_names = [
        name for name in user_config.mcp_servers if name in all_servers
    ]

    skills = discover_skills(skills_dir) if user_config.skills_enabled else []

    return RegistryInfo(tools=tool_names, mcps=mcp_names, skills=skills)
