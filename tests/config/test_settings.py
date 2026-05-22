"""Tests for config/settings.py — no AWS credentials needed."""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.config.settings import AgentConfig


class TestAgentConfig:
    def test_defaults_without_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("WORKSHOP_USER", raising=False)
        monkeypatch.delenv("AWS_REGION", raising=False)
        monkeypatch.delenv("AWS_PROFILE", raising=False)
        monkeypatch.delenv("AGENTCORE_MEMORY_ID", raising=False)
        config = AgentConfig(_env_file=None)  # type: ignore[call-arg]
        assert config.workshop_user == "example-user"
        assert config.aws_region == "us-east-1"
        assert config.aws_profile == ""
        assert config.agentcore_memory_id == ""

    def test_reads_env_vars(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WORKSHOP_USER", "test-user")
        monkeypatch.setenv("AWS_REGION", "eu-central-1")
        monkeypatch.setenv("AGENTCORE_MEMORY_ID", "mem-123")
        config = AgentConfig(_env_file=None)  # type: ignore[call-arg]
        assert config.workshop_user == "test-user"
        assert config.aws_region == "eu-central-1"
        assert config.agentcore_memory_id == "mem-123"

    def test_guardrail_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("BEDROCK_GUARDRAIL_ID", raising=False)
        monkeypatch.delenv("BEDROCK_GUARDRAIL_VERSION", raising=False)
        config = AgentConfig(_env_file=None)  # type: ignore[call-arg]
        assert config.bedrock_guardrail_id == ""
        assert config.bedrock_guardrail_version == "DRAFT"

    def test_langfuse_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
        monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
        config = AgentConfig(_env_file=None)  # type: ignore[call-arg]
        assert config.langfuse_public_key == ""
        assert config.langfuse_secret_key == ""
        assert config.langfuse_host == "https://cloud.langfuse.com"

    def test_extra_keys_ignored(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("SOME_UNKNOWN_VAR", "abc")
        config = AgentConfig(_env_file=None)  # type: ignore[call-arg]
        assert not hasattr(config, "some_unknown_var")

    def test_populate_by_name_works(self) -> None:
        config = AgentConfig(workshop_user="bob", _env_file=None)  # type: ignore[call-arg]
        assert config.workshop_user == "bob"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
