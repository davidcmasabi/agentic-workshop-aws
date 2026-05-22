"""AgentConfig — reads all agent settings from .env.

This is the single source of truth for environment-sourced configuration.
All AWS calls are deferred until agent invocation time — importing this
module does NOT touch AWS or start any network connections.
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings


class AgentConfig(BaseSettings):
    """Environment-driven configuration for the workshop agent.

    Layering order (highest wins): env vars > .env > defaults.
    """

    # Workshop user — drives which per-user YAML is loaded
    workshop_user: str = Field(default="example-user", alias="WORKSHOP_USER")

    # AWS
    aws_region: str = Field(default="us-east-1", alias="AWS_REGION")
    aws_profile: str = Field(default="", alias="AWS_PROFILE")

    # AgentCore resource IDs — populated after terraform apply
    agentcore_memory_id: str = Field(default="", alias="AGENTCORE_MEMORY_ID")
    bedrock_guardrail_id: str = Field(default="", alias="BEDROCK_GUARDRAIL_ID")
    bedrock_guardrail_version: str = Field(default="DRAFT", alias="BEDROCK_GUARDRAIL_VERSION")
    agentcore_runtime_arn: str = Field(default="", alias="AGENTCORE_RUNTIME_ARN")

    # Langfuse — optional observability
    langfuse_public_key: str = Field(default="", alias="LANGFUSE_PUBLIC_KEY")
    langfuse_secret_key: str = Field(default="", alias="LANGFUSE_SECRET_KEY")
    langfuse_host: str = Field(
        default="https://cloud.langfuse.com", alias="LANGFUSE_HOST"
    )

    model_config = {
        "env_file": ".env",
        "extra": "ignore",
        "populate_by_name": True,
    }
