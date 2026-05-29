"""Tests for config/settings.py — no AWS credentials needed."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.config.settings import AgentConfig


class TestAgentConfig:
    def test_defaults_without_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
        monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
        config = AgentConfig(_env_file=None)  # type: ignore[call-arg]
        assert config.langfuse_public_key == ""
        assert config.langfuse_secret_key == ""

    def test_reads_langfuse_keys_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test-123")
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test-456")
        config = AgentConfig(_env_file=None)  # type: ignore[call-arg]
        assert config.langfuse_public_key == "pk-test-123"
        assert config.langfuse_secret_key == "sk-test-456"

    def test_extra_keys_ignored(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("SOME_UNKNOWN_VAR", "abc")
        config = AgentConfig(_env_file=None)  # type: ignore[call-arg]
        assert not hasattr(config, "some_unknown_var")

    def test_populate_by_name_works(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
        monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
        config = AgentConfig(
            langfuse_public_key="pk-direct",
            _env_file=None,  # type: ignore[call-arg]
        )
        assert config.langfuse_public_key == "pk-direct"

    def test_no_non_secret_fields(self) -> None:
        config = AgentConfig(_env_file=None)  # type: ignore[call-arg]
        assert not hasattr(config, "workshop_user")
        assert not hasattr(config, "aws_region")
        assert not hasattr(config, "aws_profile")
        assert not hasattr(config, "agentcore_memory_id")
        assert not hasattr(config, "bedrock_guardrail_id")
        assert not hasattr(config, "agentcore_runtime_arn")

    def test_langfuse_host_defaults_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("LANGFUSE_HOST", raising=False)
        config = AgentConfig(_env_file=None)  # type: ignore[call-arg]
        assert config.langfuse_host == ""

    def test_langfuse_host_reads_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LANGFUSE_HOST", "https://cloud.eu.langfuse.com")
        config = AgentConfig(_env_file=None)  # type: ignore[call-arg]
        assert config.langfuse_host == "https://cloud.eu.langfuse.com"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
