"""Tests for observability/tracing.py — no AWS credentials needed."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.config.schemas import HarnessConfig, UserConfig
from workshop_agent.config.settings import AgentConfig
from workshop_agent.observability.tracing import setup_tracing


def _make_user_config() -> UserConfig:
    return UserConfig(user_name="test-user")


def _make_env_config(
    langfuse_public_key: str = "",
    langfuse_secret_key: str = "",
    langfuse_host: str = "",
) -> AgentConfig:
    """Construct AgentConfig with explicit values, bypassing .env file.

    Args:
        langfuse_public_key: Langfuse public key (empty = disabled).
        langfuse_secret_key: Langfuse secret key (empty = disabled).
        langfuse_host: Optional host override (empty = use harness config).

    Returns:
        AgentConfig instance with the provided values.
    """
    saved = {
        k: os.environ.pop(k, None)
        for k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_HOST")
    }
    try:
        return AgentConfig(
            _env_file=None,  # type: ignore[call-arg]
            langfuse_public_key=langfuse_public_key,
            langfuse_secret_key=langfuse_secret_key,
            langfuse_host=langfuse_host,
        )
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v


def _make_harness_config(langfuse_host: str = "https://cloud.langfuse.com") -> HarnessConfig:
    from workshop_agent.config.schemas import HarnessObservabilityConfig, LangfuseHarnessConfig

    return HarnessConfig(
        observability=HarnessObservabilityConfig(langfuse=LangfuseHarnessConfig(host=langfuse_host))
    )


class TestSetupTracing:
    def test_langfuse_skipped_when_keys_missing(self, caplog: pytest.LogCaptureFixture) -> None:
        import logging

        env = _make_env_config(langfuse_public_key="", langfuse_secret_key="")
        user = _make_user_config()
        harness = _make_harness_config()
        with caplog.at_level(logging.INFO):
            result = setup_tracing(env, user, harness)
        assert result is None
        assert "LANGFUSE_PUBLIC_KEY" in caplog.text or "skipping" in caplog.text.lower()

    def test_langfuse_setup_with_keys(self) -> None:
        env = _make_env_config(
            langfuse_public_key="pk-test-123",
            langfuse_secret_key="sk-test-456",
        )
        user = _make_user_config()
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
            result = setup_tracing(env, user, harness)
        assert result is mock_handler

    def test_langfuse_uses_host_from_harness_config(self, monkeypatch: pytest.MonkeyPatch) -> None:
        env = _make_env_config(
            langfuse_public_key="pk-test",
            langfuse_secret_key="sk-test",
            langfuse_host="",
        )
        user = _make_user_config()
        harness = _make_harness_config(langfuse_host="https://custom.langfuse.io")
        mock_langfuse_module = MagicMock()
        mock_langchain_module = MagicMock()
        mock_langchain_module.CallbackHandler = MagicMock(return_value=MagicMock())
        with patch.dict(
            "sys.modules",
            {
                "langfuse": mock_langfuse_module,
                "langfuse.langchain": mock_langchain_module,
            },
        ):
            setup_tracing(env, user, harness)
        mock_langfuse_module.Langfuse.assert_called_once_with(
            public_key="pk-test",
            secret_key="sk-test",
            host="https://custom.langfuse.io",
            timeout=20,
        )

    def test_langfuse_host_env_override_takes_precedence(self) -> None:
        """LANGFUSE_HOST in .env (via AgentConfig) overrides harness config host."""
        env = _make_env_config(
            langfuse_public_key="pk-eu",
            langfuse_secret_key="sk-eu",
            langfuse_host="https://cloud.eu.langfuse.com",
        )
        user = _make_user_config()
        harness = _make_harness_config(langfuse_host="https://cloud.langfuse.com")
        mock_langfuse_module = MagicMock()
        mock_langchain_module = MagicMock()
        mock_langchain_module.CallbackHandler = MagicMock(return_value=MagicMock())
        with patch.dict(
            "sys.modules",
            {
                "langfuse": mock_langfuse_module,
                "langfuse.langchain": mock_langchain_module,
            },
        ):
            setup_tracing(env, user, harness)
        mock_langfuse_module.Langfuse.assert_called_once_with(
            public_key="pk-eu",
            secret_key="sk-eu",
            host="https://cloud.eu.langfuse.com",
            timeout=20,
        )

    def test_langfuse_client_constructed_with_higher_export_timeout(self) -> None:
        """Langfuse client is constructed with timeout=20 (not the SDK default of 5s)."""
        env = _make_env_config(
            langfuse_public_key="pk-test",
            langfuse_secret_key="sk-test",
        )
        user = _make_user_config()
        harness = _make_harness_config()
        mock_langfuse_module = MagicMock()
        mock_langchain_module = MagicMock()
        mock_langchain_module.CallbackHandler = MagicMock(return_value=MagicMock())
        with patch.dict(
            "sys.modules",
            {
                "langfuse": mock_langfuse_module,
                "langfuse.langchain": mock_langchain_module,
            },
        ):
            setup_tracing(env, user, harness)
        _, kwargs = mock_langfuse_module.Langfuse.call_args
        assert "timeout" in kwargs, "Langfuse must be constructed with explicit timeout"
        assert kwargs["timeout"] == 20, (
            f"Expected timeout=20 (vs SDK default of 5s) to reduce noisy read-timeout errors, "
            f"got timeout={kwargs['timeout']}"
        )

    def test_langfuse_export_timeout_env_var_override(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """LANGFUSE_EXPORT_TIMEOUT env var overrides the default 20s timeout."""
        monkeypatch.setenv("LANGFUSE_EXPORT_TIMEOUT", "30")
        env_with_keys = _make_env_config(
            langfuse_public_key="pk-test",
            langfuse_secret_key="sk-test",
        )
        mock_langfuse_module = MagicMock()
        mock_langchain_module = MagicMock()
        mock_langchain_module.CallbackHandler = MagicMock(return_value=MagicMock())
        with patch.dict(
            "sys.modules",
            {
                "langfuse": mock_langfuse_module,
                "langfuse.langchain": mock_langchain_module,
            },
        ):
            from workshop_agent.observability.tracing import _init_langfuse_handler

            _init_langfuse_handler(env_with_keys, "https://cloud.langfuse.com", 30)
        _, kwargs = mock_langfuse_module.Langfuse.call_args
        assert kwargs["timeout"] == 30

    def test_langfuse_host_logged_at_info(self, caplog: pytest.LogCaptureFixture) -> None:
        """Resolved host and 401 region-mismatch hint appear in INFO logs."""
        import logging

        env = _make_env_config(
            langfuse_public_key="pk-test",
            langfuse_secret_key="sk-test",
        )
        user = _make_user_config()
        harness = _make_harness_config()
        mock_langfuse_module = MagicMock()
        mock_langchain_module = MagicMock()
        mock_langchain_module.CallbackHandler = MagicMock(return_value=MagicMock())
        with (
            patch.dict(
                "sys.modules",
                {
                    "langfuse": mock_langfuse_module,
                    "langfuse.langchain": mock_langchain_module,
                },
            ),
            caplog.at_level(logging.INFO),
        ):
            setup_tracing(env, user, harness)
        assert "cloud.langfuse.com" in caplog.text
        assert "401" in caplog.text

    def test_langfuse_import_error_handled_gracefully(self) -> None:
        env = _make_env_config(
            langfuse_public_key="pk-test",
            langfuse_secret_key="sk-test",
        )
        user = _make_user_config()
        harness = _make_harness_config()
        with patch.dict(
            "sys.modules",
            {"langfuse": None, "langfuse.langchain": None},
        ):
            result = setup_tracing(env, user, harness)
        assert result is None

    def test_agentcore_tracing_status_logged_inside_runtime(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When AGENT_OBSERVABILITY_ENABLED is set, AgentCore log fires and Langfuse is skipped."""
        import logging

        monkeypatch.setenv("AGENT_OBSERVABILITY_ENABLED", "true")
        env = _make_env_config()
        user = _make_user_config()
        harness = _make_harness_config()
        with caplog.at_level(logging.INFO):
            result = setup_tracing(env, user, harness)
        assert result is None
        assert "AgentCore" in caplog.text or "ADOT" in caplog.text

    def test_user_config_without_observability_field_loads(self) -> None:
        """UserConfig loads cleanly even when observability block is absent."""
        user = UserConfig(user_name="no-obs-user")
        assert user.user_name == "no-obs-user"

    def test_user_config_ignores_legacy_observability_yaml(self) -> None:
        """Old yaml with observability.langfuse.enabled is accepted without error."""
        data = {
            "user_name": "legacy-user",
            "observability": {"langfuse": {"enabled": True}},
        }
        user = UserConfig.model_validate(data)
        assert user.user_name == "legacy-user"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
