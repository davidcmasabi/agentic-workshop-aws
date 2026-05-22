"""All Pydantic models for the workshop agent harness.

Every schema used by tools, middleware, config, and state lives here.
"""

from __future__ import annotations

from typing import Annotated, Any

from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field
from typing_extensions import TypedDict

# ---------------------------------------------------------------------------
# Agent state
# ---------------------------------------------------------------------------


class AgentState(TypedDict):
    """LangGraph state schema for the workshop agent."""

    messages: Annotated[list, add_messages]


# ---------------------------------------------------------------------------
# Config models (mirrors YAML structures)
# ---------------------------------------------------------------------------


class ModelEntry(BaseModel):
    """A single model configuration entry from config.yaml."""

    id: str = Field(description="Bedrock model identifier")
    fallback: str = Field(description="Fallback model identifier")


class ModelsConfig(BaseModel):
    """All model entries from config.yaml."""

    haiku: ModelEntry
    nova_lite: ModelEntry = Field(alias="nova-lite")
    sonnet_4_6: ModelEntry = Field(alias="sonnet-4.6")

    model_config = {"populate_by_name": True}


class AwsConfig(BaseModel):
    """AWS section of config.yaml (harness-wide, non-secret)."""

    region: str = Field(default="us-east-1")
    profile: str = Field(default="", description="AWS profile; empty = default credential chain")


class AgentSection(BaseModel):
    """Agent runtime parameters from config.yaml."""

    temperature: float = Field(default=0.0)
    recursion_limit: int = Field(default=1000, ge=10, le=5000)
    prompt_cache_ttl: str = Field(default="5m")
    max_tokens: int = Field(default=4096)
    compaction_trigger_messages: int = Field(
        default=50,
        description="Summarise when this many messages accumulate. 0 = disabled.",
    )
    compaction_keep_messages: int = Field(
        default=20,
        description="Messages to retain after compaction.",
    )


class PathsConfig(BaseModel):
    """Directory paths from config.yaml."""

    tools_dir: str = Field(default="tools")
    skills_dir: str = Field(default="skills")
    mcp_config: str = Field(default="mcp/mcp_servers.json")


class LangfuseHarnessConfig(BaseModel):
    """Non-secret Langfuse settings in config.yaml."""

    host: str = Field(default="https://cloud.langfuse.com")


class HarnessObservabilityConfig(BaseModel):
    """Observability defaults in config.yaml."""

    langfuse: LangfuseHarnessConfig = Field(default_factory=LangfuseHarnessConfig)


class HarnessConfig(BaseModel):
    """Top-level structure of config.yaml."""

    active_user: str = Field(
        default="example-user",
        description="Which configs/users/<name>.yaml to load by default.",
    )
    aws: AwsConfig = Field(default_factory=AwsConfig)
    models: ModelsConfig | None = None
    agent: AgentSection = Field(default_factory=AgentSection)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    observability: HarnessObservabilityConfig = Field(
        default_factory=HarnessObservabilityConfig
    )


# ---------------------------------------------------------------------------
# Per-user config models
# ---------------------------------------------------------------------------


class UserAwsConfig(BaseModel):
    """AWS resource IDs in configs/users/<user>.yaml (from terraform output)."""

    agentcore_memory_id: str = Field(default="")
    guardrail_id: str = Field(default="")
    guardrail_version: str = Field(default="DRAFT")
    runtime_arn: str = Field(default="")


class CapabilitiesConfig(BaseModel):
    """Optional AgentCore capability flags."""

    browser: bool = Field(default=False)
    code_interpreter: bool = Field(default=False)


class HITLConfig(BaseModel):
    """Human-in-the-loop approval settings."""

    enabled: bool = Field(default=True)
    approval_required_tools: list[str] = Field(default_factory=list)


class LangfuseConfig(BaseModel):
    """Langfuse observability settings."""

    enabled: bool = Field(default=False)


class ObservabilityConfig(BaseModel):
    """Observability settings block."""

    langfuse: LangfuseConfig = Field(default_factory=LangfuseConfig)


class UserConfig(BaseModel):
    """Loaded from configs/users/<user>.yaml."""

    user_name: str = Field(description="Unique user name, kebab-case")
    model: str = Field(default="haiku", description="haiku | nova-lite | sonnet-4.6")
    aws: UserAwsConfig = Field(default_factory=UserAwsConfig)
    capabilities: CapabilitiesConfig = Field(default_factory=CapabilitiesConfig)
    human_in_the_loop: HITLConfig = Field(default_factory=HITLConfig)
    mcp_servers: list[str] = Field(default_factory=list)
    skills_enabled: bool = Field(default=True)
    observability: ObservabilityConfig = Field(default_factory=ObservabilityConfig)


# ---------------------------------------------------------------------------
# Guardrail config model
# ---------------------------------------------------------------------------


class BlockedTopic(BaseModel):
    """A topic the guardrail blocks."""

    name: str
    definition: str
    examples: list[str] = Field(default_factory=list)


class ContentFilters(BaseModel):
    """Content filter strength settings."""

    hate: str = Field(default="HIGH")
    insults: str = Field(default="HIGH")
    sexual: str = Field(default="HIGH")
    violence: str = Field(default="MEDIUM")
    misconduct: str = Field(default="HIGH")
    prompt_attack: str = Field(default="HIGH")


class PIIEntity(BaseModel):
    """PII entity configuration."""

    type: str
    action: str = Field(description="BLOCK | ANONYMIZE")


class GuardrailConfig(BaseModel):
    """Loaded from configs/guardrails/guardrail.yaml."""

    name: str = Field(default="workshop-guardrail")
    description: str = Field(default="Workshop agent guardrail")
    blocked_topics: list[BlockedTopic] = Field(default_factory=list)
    content_filters: ContentFilters = Field(default_factory=ContentFilters)
    blocked_words: list[str] = Field(default_factory=list)
    pii: list[PIIEntity] = Field(default_factory=list)
    blocked_message: str = Field(
        default="I can't help with that request. Please try something else."
    )


# ---------------------------------------------------------------------------
# Judge / eval config model
# ---------------------------------------------------------------------------


class EvalCriterion(BaseModel):
    """One scoring criterion for LLM-as-judge."""

    name: str
    description: str


class JudgeConfig(BaseModel):
    """Loaded from configs/eval/judge.yaml."""

    dataset: str = Field(default="evals/datasets/example.jsonl")
    judge_model: str = Field(default="sonnet-4.6")
    criteria: list[EvalCriterion] = Field(default_factory=list)
    pass_threshold: float = Field(default=3.5)


# ---------------------------------------------------------------------------
# MCP server config model
# ---------------------------------------------------------------------------


class MCPServerEntry(BaseModel):
    """One entry from mcp/mcp_servers.json."""

    url: str
    transport: str = Field(default="streamable_http")
    description: str = Field(default="")
    headers: dict[str, str] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Registry response
# ---------------------------------------------------------------------------


class RegistryInfo(BaseModel):
    """Structured output for WorkshopAgent.registry()."""

    tools: list[str] = Field(default_factory=list)
    mcps: list[str] = Field(default_factory=list)
    skills: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Tool input schemas (canonical location per CLAUDE.md)
# ---------------------------------------------------------------------------


class ReadSkillInput(BaseModel):
    """Input schema for the read_skill_file tool."""

    skill_path: str = Field(
        description=(
            "Relative path to the skill file inside the skills directory, "
            "e.g. 'example-skill/SKILL.md'. Do not include directory traversal sequences."
        )
    )


class BrowseInput(BaseModel):
    """Input schema for browser navigation."""

    url: str = Field(description="The URL to navigate to and retrieve content from.")
    task: str = Field(
        description="Plain-language description of what to extract or do on the page."
    )


class RunCodeInput(BaseModel):
    """Input schema for code execution."""

    code: str = Field(description="Python code to execute in the sandbox.")
    description: str = Field(
        default="",
        description="Short description of what this code does (for logging).",
    )


# ---------------------------------------------------------------------------
# Streaming event shapes
# ---------------------------------------------------------------------------


class TokenEvent(BaseModel):
    """Streaming event: assistant token chunk."""

    type: str = Field(default="token")
    content: str


class ToolCallEvent(BaseModel):
    """Streaming event: tool call starting."""

    type: str = Field(default="tool_call")
    tool_name: str
    tool_input: dict[str, Any] = Field(default_factory=dict)


class ToolResultEvent(BaseModel):
    """Streaming event: tool result returned."""

    type: str = Field(default="tool_result")
    tool_name: str
    result: str


class HITLApprovalEvent(BaseModel):
    """Streaming event: HITL approval request."""

    type: str = Field(default="hitl_approval")
    tool_name: str
    tool_args: dict[str, Any] = Field(default_factory=dict)
    thread_id: str


class FinalAnswerEvent(BaseModel):
    """Streaming event: final answer ready."""

    type: str = Field(default="final_answer")
    content: str


class ErrorEvent(BaseModel):
    """Streaming event: an error occurred."""

    type: str = Field(default="error")
    message: str
