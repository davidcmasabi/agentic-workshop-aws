"""Tests for config/schemas.py — no AWS credentials needed."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import pytest
from pydantic import ValidationError

from workshop_agent.config.schemas import (
    AgentSection,
    AgentState,
    AwsConfig,
    CapabilitiesConfig,
    EvalCriterion,
    ErrorEvent,
    FinalAnswerEvent,
    GuardrailConfig,
    HarnessConfig,
    HITLApprovalEvent,
    HITLConfig,
    JudgeConfig,
    LangfuseConfig,
    MCPServerEntry,
    ModelEntry,
    ModelsConfig,
    ObservabilityConfig,
    PathsConfig,
    RegistryInfo,
    TokenEvent,
    ToolCallEvent,
    ToolResultEvent,
    UserConfig,
)


class TestAgentState:
    def test_is_typed_dict_with_messages(self) -> None:
        state: AgentState = {"messages": []}
        assert isinstance(state, dict)
        assert "messages" in state


class TestModelEntry:
    def test_valid_entry(self) -> None:
        entry = ModelEntry(id="some-model-id", fallback="fallback-id")
        assert entry.id == "some-model-id"
        assert entry.fallback == "fallback-id"

    def test_missing_field_raises(self) -> None:
        with pytest.raises(ValidationError):
            ModelEntry(id="x")  # type: ignore[call-arg]


class TestModelsConfig:
    def test_valid_models_config(self) -> None:
        data = {
            "haiku": {"id": "a", "fallback": "b"},
            "nova-lite": {"id": "c", "fallback": "d"},
            "sonnet-4.6": {"id": "e", "fallback": "f"},
        }
        config = ModelsConfig.model_validate(data)
        assert config.haiku.id == "a"
        assert config.nova_lite.id == "c"
        assert config.sonnet_4_6.id == "e"

    def test_populate_by_name(self) -> None:
        config = ModelsConfig(
            haiku=ModelEntry(id="h", fallback="fb"),
            nova_lite=ModelEntry(id="nl", fallback="fb"),
            sonnet_4_6=ModelEntry(id="s", fallback="fb"),
        )
        assert config.nova_lite.id == "nl"


class TestAwsConfig:
    def test_default_region(self) -> None:
        config = AwsConfig()
        assert config.region == "us-east-1"

    def test_custom_region(self) -> None:
        config = AwsConfig(region="eu-west-1")
        assert config.region == "eu-west-1"


class TestAgentSection:
    def test_defaults(self) -> None:
        section = AgentSection()
        assert section.temperature == 0.0
        assert section.recursion_limit == 1000
        assert section.prompt_cache_ttl == "5m"
        assert section.max_tokens == 4096

    def test_recursion_limit_bounds(self) -> None:
        with pytest.raises(ValidationError):
            AgentSection(recursion_limit=5)
        with pytest.raises(ValidationError):
            AgentSection(recursion_limit=9999)


class TestPathsConfig:
    def test_defaults(self) -> None:
        config = PathsConfig()
        assert config.tools_dir == "tools"
        assert config.skills_dir == "skills"
        assert config.mcp_config == "mcp/mcp_servers.json"


class TestHarnessConfig:
    def test_defaults_applied(self) -> None:
        config = HarnessConfig()
        assert config.aws.region == "us-east-1"
        assert config.agent.recursion_limit == 1000
        assert config.models is None

    def test_full_config(self) -> None:
        data = {
            "aws": {"region": "us-west-2"},
            "agent": {"temperature": 0.5, "recursion_limit": 500},
        }
        config = HarnessConfig.model_validate(data)
        assert config.aws.region == "us-west-2"
        assert config.agent.temperature == 0.5


class TestCapabilitiesConfig:
    def test_defaults_off(self) -> None:
        caps = CapabilitiesConfig()
        assert caps.browser is False
        assert caps.code_interpreter is False


class TestHITLConfig:
    def test_defaults(self) -> None:
        hitl = HITLConfig()
        assert hitl.enabled is True
        assert hitl.approval_required_tools == []

    def test_with_tools(self) -> None:
        hitl = HITLConfig(approval_required_tools=["delete_file", "send_email"])
        assert "delete_file" in hitl.approval_required_tools


class TestObservabilityConfig:
    def test_langfuse_disabled_by_default(self) -> None:
        obs = ObservabilityConfig()
        assert obs.langfuse.enabled is False

    def test_langfuse_enabled(self) -> None:
        obs = ObservabilityConfig(langfuse=LangfuseConfig(enabled=True))
        assert obs.langfuse.enabled is True


class TestUserConfig:
    def test_minimal_valid(self) -> None:
        user = UserConfig(user_name="test-user")
        assert user.user_name == "test-user"
        assert user.model == "haiku"
        assert user.skills_enabled is True

    def test_all_fields(self) -> None:
        data = {
            "user_name": "alice",
            "model": "sonnet-4.6",
            "capabilities": {"browser": True},
            "human_in_the_loop": {"enabled": True, "approval_required_tools": ["deploy"]},
            "mcp_servers": ["deepwiki"],
            "skills_enabled": False,
        }
        user = UserConfig.model_validate(data)
        assert user.model == "sonnet-4.6"
        assert user.capabilities.browser is True
        assert user.human_in_the_loop.approval_required_tools == ["deploy"]


class TestGuardrailConfig:
    def test_defaults(self) -> None:
        config = GuardrailConfig()
        assert config.name == "workshop-guardrail"
        assert "can't help" in config.blocked_message.lower()


class TestJudgeConfig:
    def test_defaults(self) -> None:
        config = JudgeConfig()
        assert config.pass_threshold == 3.5
        assert config.judge_model == "sonnet-4.6"


class TestMCPServerEntry:
    def test_minimal(self) -> None:
        entry = MCPServerEntry(url="https://example.com/mcp")
        assert entry.transport == "streamable_http"
        assert entry.headers == {}


class TestRegistryInfo:
    def test_empty(self) -> None:
        info = RegistryInfo()
        assert info.tools == []
        assert info.mcps == []
        assert info.skills == []

    def test_model_dump(self) -> None:
        info = RegistryInfo(tools=["word_count"], mcps=["deepwiki"])
        dumped = info.model_dump()
        assert dumped["tools"] == ["word_count"]
        assert dumped["mcps"] == ["deepwiki"]


class TestStreamingEvents:
    def test_token_event(self) -> None:
        ev = TokenEvent(content="hello")
        assert ev.type == "token"
        assert ev.content == "hello"

    def test_tool_call_event(self) -> None:
        ev = ToolCallEvent(tool_name="search", tool_input={"query": "test"})
        assert ev.type == "tool_call"

    def test_tool_result_event(self) -> None:
        ev = ToolResultEvent(tool_name="search", result="Found something")
        assert ev.type == "tool_result"

    def test_hitl_approval_event(self) -> None:
        ev = HITLApprovalEvent(tool_name="deploy", tool_args={}, thread_id="t1")
        assert ev.type == "hitl_approval"
        assert ev.thread_id == "t1"

    def test_final_answer_event(self) -> None:
        ev = FinalAnswerEvent(content="The answer is 42.")
        assert ev.type == "final_answer"

    def test_error_event(self) -> None:
        ev = ErrorEvent(message="something broke")
        assert ev.type == "error"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
