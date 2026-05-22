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
from workshop_agent.config.settings import AgentConfig

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[4]


def build_tool_list(
    user_config: UserConfig,
    harness_config: HarnessConfig,
    env_config: AgentConfig,
) -> list[Any]:
    """Assemble the complete tool list for the agent.

    Args:
        user_config: Per-user config (MCP servers, skills flag, capabilities).
        harness_config: Harness defaults (paths).
        env_config: Environment config (region for capability clients).

    Returns:
        Combined list of LangChain tool objects.
    """
    tools: list[Any] = []

    tools.extend(_load_builtin_tools(harness_config))

    if user_config.skills_enabled:
        tools.extend(_load_skill_tools(harness_config))

    tools.extend(_load_mcp_tools(user_config, harness_config))

    tools.extend(_load_capability_tools(user_config, env_config))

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

    tools_dir = _REPO_ROOT / harness_config.paths.tools_dir
    return load_all_tools(tools_dir)


def _load_skill_tools(harness_config: HarnessConfig) -> list[Any]:
    """Build the read_skill_file tool when skills are enabled.

    Args:
        harness_config: Provides skills_dir path.

    Returns:
        List containing the read_skill_file tool.
    """
    from workshop_agent.extensions.skills import build_read_skill_tool

    skills_dir = _REPO_ROOT / harness_config.paths.skills_dir
    tool = build_read_skill_tool(skills_dir)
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

    mcp_config_path = _REPO_ROOT / harness_config.paths.mcp_config
    all_servers = load_mcp_servers(mcp_config_path)
    return load_mcp_tools_sync(user_config.mcp_servers, all_servers)


def _load_capability_tools(
    user_config: UserConfig,
    env_config: AgentConfig,
) -> list[Any]:
    """Load optional AgentCore capability tools when flags are set.

    Args:
        user_config: Provides capability flags.
        env_config: Provides AWS region.

    Returns:
        List of capability tool objects.
    """
    tools: list[Any] = []

    if user_config.capabilities.browser:
        from workshop_agent.capabilities.browser import build_browser_tool

        browser_tool = build_browser_tool(env_config.aws_region)
        if browser_tool is not None:
            tools.append(browser_tool)

    if user_config.capabilities.code_interpreter:
        from workshop_agent.capabilities.code_interpreter import build_code_interpreter_tool

        ci_tool = build_code_interpreter_tool(env_config.aws_region)
        if ci_tool is not None:
            tools.append(ci_tool)

    return tools


def get_registry_info(
    user_config: UserConfig,
    harness_config: HarnessConfig,
    env_config: AgentConfig,
) -> RegistryInfo:
    """Return a RegistryInfo snapshot of what is registered.

    Args:
        user_config: Per-user config.
        harness_config: Harness defaults.
        env_config: Environment config.

    Returns:
        RegistryInfo with tools, mcps, and skills lists.
    """
    from workshop_agent.config.loader import load_mcp_servers
    from workshop_agent.extensions.skills import discover_skills
    from workshop_agent.extensions.tools import load_all_tools

    tools_dir = _REPO_ROOT / harness_config.paths.tools_dir
    skills_dir = _REPO_ROOT / harness_config.paths.skills_dir
    mcp_path = _REPO_ROOT / harness_config.paths.mcp_config

    all_tools = load_all_tools(tools_dir)
    tool_names = [t.name for t in all_tools if hasattr(t, "name")]

    all_servers = load_mcp_servers(mcp_path)
    mcp_names = [
        name for name in user_config.mcp_servers if name in all_servers
    ]

    skills = discover_skills(skills_dir) if user_config.skills_enabled else []

    return RegistryInfo(tools=tool_names, mcps=mcp_names, skills=skills)
