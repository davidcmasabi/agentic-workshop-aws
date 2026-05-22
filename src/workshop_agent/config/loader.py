"""YAML config loaders for harness, user, guardrail, and judge configs."""

from __future__ import annotations

import logging
from pathlib import Path

import yaml

from workshop_agent.config.schemas import (
    GuardrailConfig,
    HarnessConfig,
    JudgeConfig,
    MCPServerEntry,
    UserConfig,
)

logger = logging.getLogger(__name__)

# loader.py lives at <root>/src/workshop_agent/config/loader.py — the repo
# root is 3 parents up (config -> workshop_agent -> src -> root).
_REPO_ROOT = Path(__file__).resolve().parents[3]


def load_active_user_config(
    harness_config: HarnessConfig | None = None,
    configs_dir: Path | None = None,
) -> UserConfig:
    """Load the active user's config using active_user from harness config.

    Args:
        harness_config: Loaded HarnessConfig; loaded from default path if None.
        configs_dir: Override path to configs/users/ directory.

    Returns:
        Parsed UserConfig for the active user.
    """
    if harness_config is None:
        harness_config = load_harness_config()
    return load_user_config(harness_config.active_user, configs_dir)


def _read_yaml(path: Path) -> dict:
    """Read a YAML file and return parsed dict.

    Args:
        path: Path to the YAML file.

    Returns:
        Parsed YAML as dict. Empty dict if file not found.
    """
    if not path.exists():
        logger.warning("YAML file not found: %s", path)
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def load_harness_config(config_path: Path | None = None) -> HarnessConfig:
    """Load config.yaml (harness defaults).

    Args:
        config_path: Override path; defaults to repo root config.yaml.

    Returns:
        Parsed HarnessConfig.
    """
    path = config_path or (_REPO_ROOT / "config.yaml")
    raw = _read_yaml(path)
    return HarnessConfig.model_validate(raw)


def load_user_config(user_name: str, configs_dir: Path | None = None) -> UserConfig:
    """Load a per-user YAML from configs/users/<user>.yaml.

    Args:
        user_name: The user name (e.g. "example-user").
        configs_dir: Override path to configs/users/ directory.

    Returns:
        Parsed UserConfig.
    """
    base = configs_dir or (_REPO_ROOT / "configs" / "users")
    path = base / f"{user_name}.yaml"
    raw = _read_yaml(path)
    if not raw:
        logger.warning("User config not found for '%s'; using defaults.", user_name)
        raw = {"user_name": user_name}
    return UserConfig.model_validate(raw)


def load_guardrail_config(config_path: Path | None = None) -> GuardrailConfig:
    """Load configs/guardrails/guardrail.yaml.

    Args:
        config_path: Override path.

    Returns:
        Parsed GuardrailConfig.
    """
    path = config_path or (_REPO_ROOT / "configs" / "guardrails" / "guardrail.yaml")
    raw = _read_yaml(path)
    return GuardrailConfig.model_validate(raw) if raw else GuardrailConfig()


def load_judge_config(config_path: Path | None = None) -> JudgeConfig:
    """Load configs/eval/judge.yaml.

    Args:
        config_path: Override path.

    Returns:
        Parsed JudgeConfig.
    """
    path = config_path or (_REPO_ROOT / "configs" / "eval" / "judge.yaml")
    raw = _read_yaml(path)
    return JudgeConfig.model_validate(raw) if raw else JudgeConfig()


def load_mcp_servers(mcp_path: Path | None = None) -> dict[str, MCPServerEntry]:
    """Load mcp/mcp_servers.json.

    Args:
        mcp_path: Override path.

    Returns:
        Dict mapping server name to MCPServerEntry.
    """
    import json

    path = mcp_path or (_REPO_ROOT / "mcp" / "mcp_servers.json")
    if not path.exists():
        logger.warning("MCP servers config not found: %s", path)
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    servers = raw.get("mcpServers", {})
    return {
        name: MCPServerEntry.model_validate(entry) for name, entry in servers.items()
    }
