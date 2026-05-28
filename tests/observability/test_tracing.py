"""Tests for observability/tracing.py — no AWS credentials needed."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.config.schemas import HarnessConfig, LangfuseConfig, ObservabilityConfig, UserConfig
from workshop_agent.config.settings import AgentConfig
from workshop_agent.observability.tracing import setup_tracing


def _make_user_config(langfuse_enabled: bool = False) -> UserConfig:
    return UserConfig(
        user_name="test-user",
        observability=ObservabilityConfig(langfuse=LangfuseConfig(enabled=langfuse_enabled)),
    )


def _make_env_config(
    langfuse_public_key: str = "",
    langfuse_secret_key: str = "",
) -> AgentConfig:
    # pydantic-settings reads process env even when _env_file=None; clear the
    # Langfuse keys for the duration of construction so tests are deterministic
    # regardless of the developer's local .env.
    saved = {
        k: os.environ.pop(k, None)
        for k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")
    }
    try:
        return AgentConfig(
            _env_file=None,  # type: ignore[call-arg]
            langfuse_public_key=langfuse_public_key,
            langfuse_secret_key=langfuse_secret_key,
        )
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v


def _make_harness_config(langfuse_host: str = "https://cloud.langfuse.com") -> HarnessConfig:
    from workshop_agent.config.schemas import HarnessObservabilityConfig, LangfuseHarnessConfig

    return HarnessConfig(
        observability=HarnessObservabilityConfig(
            langfuse=LangfuseHarnessConfig(host=langfuse_host)
        )
    )


class TestSetupTracing:
    def test_no_langfuse_when_disabled(self, caplog: pytest.LogCaptureFixture) -> None:
        env = _make_env_config()
        user = _make_user_config(langfuse_enabled=False)
        harness = _make_harness_config()
        setup_tracing(env, user, harness)

    def test_langfuse_skipped_when_keys_missing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        import logging

        env = _make_env_config(langfuse_public_key="", langfuse_secret_key="")
        user = _make_user_config(langfuse_enabled=True)
        harness = _make_harness_config()
        # No keys -> info-level "skipping local Langfuse setup" message.
        with caplog.at_level(logging.INFO):
            setup_tracing(env, user, harness)
        assert "LANGFUSE_PUBLIC_KEY" in caplog.text or "skipping" in caplog.text.lower()

    def test_langfuse_setup_with_keys(self) -> None:
        env = _make_env_config(
            langfuse_public_key="pk-test-123",
            langfuse_secret_key="sk-test-456",
        )
        user = _make_user_config(langfuse_enabled=True)
        harness = _make_harness_config()
        mock_handler = MagicMock()
        mock_langfuse_module = MagicMock()
        mock_langchain_module = MagicMock()
        mock_langchain_module.CallbackHandler = MagicMock(return_value=mock_handler)
        mock_langfuse_module.Langfuse = MagicMock()
        with patch.dict(
            "sys.modules",
            {
                "langfuse": mock_langfuse_module,
                "langfuse.langchain": mock_langchain_module,
            },
        ):
            setup_tracing(env, user, harness)

    def test_langfuse_uses_host_from_harness_config(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Clear env override so harness config is the source of truth.
        monkeypatch.delenv("LANGFUSE_HOST", raising=False)
        env = _make_env_config(
            langfuse_public_key="pk-test",
            langfuse_secret_key="sk-test",
        )
        user = _make_user_config(langfuse_enabled=True)
        harness = _make_harness_config(langfuse_host="https://custom.langfuse.io")
        mock_handler = MagicMock()
        mock_langfuse_module = MagicMock()
        mock_langchain_module = MagicMock()
        mock_langchain_module.CallbackHandler = MagicMock(return_value=mock_handler)
        mock_langfuse_module.Langfuse = MagicMock()
        with patch.dict(
            "sys.modules",
            {
                "langfuse": mock_langfuse_module,
                "langfuse.langchain": mock_langchain_module,
            },
        ):
            setup_tracing(env, user, harness)
        # v3 SDK: keys+host go on the client init, not on the handler.
        mock_langfuse_module.Langfuse.assert_called_once_with(
            public_key="pk-test",
            secret_key="sk-test",
            host="https://custom.langfuse.io",
        )

    def test_langfuse_import_error_handled_gracefully(self) -> None:
        env = _make_env_config(
            langfuse_public_key="pk-test",
            langfuse_secret_key="sk-test",
        )
        user = _make_user_config(langfuse_enabled=True)
        harness = _make_harness_config()
        with patch.dict(
            "sys.modules",
            {"langfuse": None, "langfuse.langchain": None},
        ):
            setup_tracing(env, user, harness)

    def test_agentcore_tracing_status_logged_inside_runtime(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When AGENT_OBSERVABILITY_ENABLED is set we are in the AgentCore
        container; the AgentCore-status log fires and Langfuse is skipped.
        """
        import logging

        monkeypatch.setenv("AGENT_OBSERVABILITY_ENABLED", "true")
        env = _make_env_config()
        user = _make_user_config()
        harness = _make_harness_config()
        with caplog.at_level(logging.INFO):
            setup_tracing(env, user, harness)
        assert "AgentCore" in caplog.text or "ADOT" in caplog.text


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
