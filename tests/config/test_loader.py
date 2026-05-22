"""Tests for config/loader.py — no AWS credentials needed."""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.config.loader import (
    load_active_user_config,
    load_guardrail_config,
    load_harness_config,
    load_judge_config,
    load_mcp_servers,
    load_user_config,
)
from workshop_agent.config.schemas import GuardrailConfig, HarnessConfig, JudgeConfig, UserConfig


@pytest.fixture()
def tmp_config_dir(tmp_path: Path) -> Path:
    """Create a temporary config directory."""
    return tmp_path


class TestLoadHarnessConfig:
    def test_loads_real_config(self) -> None:
        config = load_harness_config()
        assert isinstance(config, HarnessConfig)
        assert config.aws.region == "us-east-1"
        assert config.active_user == "example-user"
        assert config.agent.recursion_limit >= 10

    def test_loads_minimal_yaml(self, tmp_config_dir: Path) -> None:
        yaml_path = tmp_config_dir / "config.yaml"
        yaml_path.write_text(
            "active_user: test-user\naws:\n  region: ap-southeast-1\n"
        )
        config = load_harness_config(yaml_path)
        assert config.aws.region == "ap-southeast-1"
        assert config.active_user == "test-user"

    def test_loads_langfuse_host(self, tmp_config_dir: Path) -> None:
        yaml_path = tmp_config_dir / "config.yaml"
        yaml_path.write_text(
            "observability:\n  langfuse:\n    host: https://custom.langfuse.io\n"
        )
        config = load_harness_config(yaml_path)
        assert config.observability.langfuse.host == "https://custom.langfuse.io"

    def test_missing_file_returns_defaults(self, tmp_config_dir: Path) -> None:
        config = load_harness_config(tmp_config_dir / "nonexistent.yaml")
        assert isinstance(config, HarnessConfig)
        assert config.aws.region == "us-east-1"


class TestLoadUserConfig:
    def test_loads_example_user(self) -> None:
        config = load_user_config("example-user")
        assert isinstance(config, UserConfig)
        assert config.user_name == "example-user"

    def test_unknown_user_uses_defaults(self) -> None:
        config = load_user_config("definitely-not-a-user-xyz")
        assert config.user_name == "definitely-not-a-user-xyz"
        assert config.model == "haiku"

    def test_loads_from_custom_dir(self, tmp_config_dir: Path) -> None:
        users_dir = tmp_config_dir / "users"
        users_dir.mkdir()
        yaml_content = textwrap.dedent("""\
            user_name: custom-user
            model: nova-lite
            skills_enabled: false
        """)
        (users_dir / "custom-user.yaml").write_text(yaml_content)
        config = load_user_config("custom-user", users_dir)
        assert config.model == "nova-lite"
        assert config.skills_enabled is False

    def test_loads_aws_block(self, tmp_config_dir: Path) -> None:
        users_dir = tmp_config_dir / "users"
        users_dir.mkdir()
        yaml_content = textwrap.dedent("""\
            user_name: aws-user
            aws:
              agentcore_memory_id: mem-abc
              guardrail_id: gr-123
              guardrail_version: "2"
              runtime_arn: arn:aws:bedrock:us-east-1::runtime/r1
        """)
        (users_dir / "aws-user.yaml").write_text(yaml_content)
        config = load_user_config("aws-user", users_dir)
        assert config.aws.agentcore_memory_id == "mem-abc"
        assert config.aws.guardrail_id == "gr-123"
        assert config.aws.guardrail_version == "2"
        assert "runtime/r1" in config.aws.runtime_arn


class TestLoadActiveUserConfig:
    def test_loads_active_user_from_harness(self, tmp_config_dir: Path) -> None:
        users_dir = tmp_config_dir / "users"
        users_dir.mkdir()
        yaml_content = textwrap.dedent("""\
            user_name: active-user
            model: nova-lite
        """)
        (users_dir / "active-user.yaml").write_text(yaml_content)

        harness_yaml = tmp_config_dir / "config.yaml"
        harness_yaml.write_text("active_user: active-user\n")
        harness = load_harness_config(harness_yaml)
        config = load_active_user_config(harness, users_dir)
        assert config.user_name == "active-user"
        assert config.model == "nova-lite"

    def test_falls_back_to_load_harness_when_none(self) -> None:
        config = load_active_user_config()
        assert isinstance(config, UserConfig)


class TestLoadGuardrailConfig:
    def test_loads_real_config(self) -> None:
        config = load_guardrail_config()
        assert isinstance(config, GuardrailConfig)

    def test_returns_defaults_on_missing(self, tmp_config_dir: Path) -> None:
        config = load_guardrail_config(tmp_config_dir / "nope.yaml")
        assert config.name == "workshop-guardrail"


class TestLoadJudgeConfig:
    def test_loads_real_config(self) -> None:
        config = load_judge_config()
        assert isinstance(config, JudgeConfig)
        assert config.pass_threshold > 0

    def test_returns_defaults_on_missing(self, tmp_config_dir: Path) -> None:
        config = load_judge_config(tmp_config_dir / "nope.yaml")
        assert config.judge_model == "sonnet-4.6"


class TestLoadMcpServers:
    def test_loads_real_mcp_config(self) -> None:
        servers = load_mcp_servers()
        assert isinstance(servers, dict)

    def test_missing_file_returns_empty(self, tmp_config_dir: Path) -> None:
        servers = load_mcp_servers(tmp_config_dir / "nope.json")
        assert servers == {}

    def test_parses_server_entries(self, tmp_config_dir: Path) -> None:
        data = {
            "mcpServers": {
                "test-server": {
                    "url": "https://example.com/mcp",
                    "transport": "streamable_http",
                }
            }
        }
        json_path = tmp_config_dir / "mcp_servers.json"
        json_path.write_text(json.dumps(data))
        servers = load_mcp_servers(json_path)
        assert "test-server" in servers
        assert servers["test-server"].url == "https://example.com/mcp"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
