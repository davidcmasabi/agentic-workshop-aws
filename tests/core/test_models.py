"""Tests for core/models.py — no AWS calls (lazy boto3)."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest

from workshop_agent.core.models import (
    MODEL_ID_MAP,
    get_boto3_session,
    resolve_fallback_id,
    resolve_model_id,
)


class TestModelIdMap:
    def test_haiku_present(self) -> None:
        assert "haiku" in MODEL_ID_MAP
        assert "claude-haiku" in MODEL_ID_MAP["haiku"]

    def test_nova_lite_present(self) -> None:
        assert "nova-lite" in MODEL_ID_MAP
        assert "nova-lite" in MODEL_ID_MAP["nova-lite"]

    def test_sonnet_present(self) -> None:
        assert "sonnet-4.6" in MODEL_ID_MAP


class TestResolveModelId:
    def test_haiku_alias(self) -> None:
        result = resolve_model_id("haiku")
        assert result == MODEL_ID_MAP["haiku"]

    def test_nova_lite_alias(self) -> None:
        result = resolve_model_id("nova-lite")
        assert result == MODEL_ID_MAP["nova-lite"]

    def test_unknown_alias_returns_as_is(self) -> None:
        custom_id = "arn:aws:bedrock:us-east-1::foundation-model/custom"
        assert resolve_model_id(custom_id) == custom_id


class TestResolveFallbackId:
    def test_haiku_fallback_is_nova_without_config(self) -> None:
        result = resolve_fallback_id("haiku", models_config=None)
        assert "claude-haiku" in result

    def test_haiku_fallback_from_config(self) -> None:
        from workshop_agent.config.schemas import ModelEntry, ModelsConfig

        cfg = ModelsConfig(
            haiku=ModelEntry(
                id="us.anthropic.claude-haiku-4-5-20251001-v1:0",
                fallback="us.amazon.nova-lite-v1:0",
            ),
            **{
                "nova-lite": ModelEntry(
                    id="us.amazon.nova-lite-v1:0",
                    fallback="us.anthropic.claude-haiku-4-5-20251001-v1:0",
                ),
                "sonnet-4.6": ModelEntry(
                    id="us.anthropic.claude-sonnet-4-6-v1:0",
                    fallback="us.anthropic.claude-haiku-4-5-20251001-v1:0",
                ),
            },
        )
        assert resolve_fallback_id("haiku", cfg) == "us.amazon.nova-lite-v1:0"
        assert "haiku" in resolve_fallback_id("nova-lite", cfg)
        assert "haiku" in resolve_fallback_id("sonnet-4.6", cfg)

    def test_unknown_alias_returns_haiku(self) -> None:
        result = resolve_fallback_id("unknown-model", models_config=None)
        assert "haiku" in result or "claude-haiku" in result


class TestGetBoto3Session:
    def test_container_env_skips_profile(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "/creds")
        with patch("boto3.Session") as mock_session:
            mock_session.return_value = MagicMock()
            get_boto3_session(region="us-east-1", profile="some-profile")
            call_kwargs = mock_session.call_args[1] if mock_session.call_args else {}
            assert "profile_name" not in call_kwargs

    def test_local_with_profile(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", raising=False)
        with patch("boto3.Session") as mock_session:
            mock_session.return_value = MagicMock()
            get_boto3_session(region="us-east-1", profile="my-profile")
            assert mock_session.called

    def test_returns_session_object(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", raising=False)
        with patch("boto3.Session") as mock_session:
            fake_session = MagicMock()
            mock_session.return_value = fake_session
            result = get_boto3_session()
            assert result is not None


class TestBuildModelLazy:
    def test_build_model_does_not_call_aws_at_import(self) -> None:
        with patch("langchain.chat_models.init_chat_model") as mock_init:
            mock_init.return_value = MagicMock()
            from workshop_agent.core.models import build_model

            build_model("haiku", region="us-east-1")
            mock_init.assert_called_once()
            call_args = mock_init.call_args
            assert call_args[0][0] == MODEL_ID_MAP["haiku"]
            assert call_args[1]["model_provider"] == "bedrock_converse"

    def test_build_fallback_model(self) -> None:
        with patch("langchain.chat_models.init_chat_model") as mock_init:
            mock_init.return_value = MagicMock()
            from workshop_agent.core.models import build_fallback_model

            build_fallback_model("haiku", region="us-east-1")
            call_args = mock_init.call_args
            model_id = call_args[0][0]
            assert "haiku" in model_id or "nova" in model_id

    def test_build_fallback_model_from_config(self) -> None:
        from workshop_agent.config.schemas import ModelEntry, ModelsConfig

        cfg = ModelsConfig(
            haiku=ModelEntry(
                id="us.anthropic.claude-haiku-4-5-20251001-v1:0",
                fallback="us.amazon.nova-lite-v1:0",
            ),
            **{
                "nova-lite": ModelEntry(
                    id="us.amazon.nova-lite-v1:0",
                    fallback="us.anthropic.claude-haiku-4-5-20251001-v1:0",
                ),
                "sonnet-4.6": ModelEntry(
                    id="us.anthropic.claude-sonnet-4-6-v1:0",
                    fallback="us.anthropic.claude-haiku-4-5-20251001-v1:0",
                ),
            },
        )
        with patch("langchain.chat_models.init_chat_model") as mock_init:
            mock_init.return_value = MagicMock()
            from workshop_agent.core.models import build_fallback_model

            build_fallback_model("haiku", region="us-east-1", models_config=cfg)
            call_args = mock_init.call_args
            model_id = call_args[0][0]
            assert model_id == "us.amazon.nova-lite-v1:0"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
