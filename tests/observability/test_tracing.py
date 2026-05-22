"""Tests for observability/tracing.py — no AWS credentials needed."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.config.schemas import LangfuseConfig, ObservabilityConfig, UserConfig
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
    return AgentConfig(
        _env_file=None,  # type: ignore[call-arg]
        langfuse_public_key=langfuse_public_key,
        langfuse_secret_key=langfuse_secret_key,
    )


class TestSetupTracing:
    def test_no_langfuse_when_disabled(self, caplog: pytest.LogCaptureFixture) -> None:
        env = _make_env_config()
        user = _make_user_config(langfuse_enabled=False)
        setup_tracing(env, user)

    def test_langfuse_skipped_when_keys_missing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        import logging

        env = _make_env_config(langfuse_public_key="", langfuse_secret_key="")
        user = _make_user_config(langfuse_enabled=True)
        with caplog.at_level(logging.WARNING):
            setup_tracing(env, user)
        assert "LANGFUSE_PUBLIC_KEY" in caplog.text or "skipping" in caplog.text.lower()

    def test_langfuse_setup_with_keys(self) -> None:
        env = _make_env_config(
            langfuse_public_key="pk-test-123",
            langfuse_secret_key="sk-test-456",
        )
        user = _make_user_config(langfuse_enabled=True)
        mock_handler = MagicMock()
        mock_callback_module = MagicMock()
        mock_callback_module.CallbackHandler = MagicMock(return_value=mock_handler)
        with patch.dict(
            "sys.modules",
            {
                "langfuse": MagicMock(callback=mock_callback_module),
                "langfuse.callback": mock_callback_module,
            },
        ):
            setup_tracing(env, user)

    def test_langfuse_import_error_handled_gracefully(self) -> None:
        env = _make_env_config(
            langfuse_public_key="pk-test",
            langfuse_secret_key="sk-test",
        )
        user = _make_user_config(langfuse_enabled=True)
        with patch.dict("sys.modules", {"langfuse": None, "langfuse.callback": None}):
            setup_tracing(env, user)

    def test_agentcore_tracing_status_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        import logging

        env = _make_env_config()
        user = _make_user_config()
        with caplog.at_level(logging.INFO):
            setup_tracing(env, user)
        assert "AgentCore" in caplog.text or "ADOT" in caplog.text or "auto-instrument" in caplog.text.lower()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
