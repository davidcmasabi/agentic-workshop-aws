"""AgentConfig — reads ONLY secret values from .env.

Non-secret configuration lives in config.yaml (harness-wide) and in
configs/users/<user>.yaml (per-user).  Only the two Langfuse secret keys
belong in .env because they are sensitive credentials.

All AWS calls are deferred until agent invocation time — importing this
module does NOT touch AWS or start any network connections.
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings


class AgentConfig(BaseSettings):
    """Secret-only settings sourced from .env.

    Layering order (highest wins): env vars > .env > defaults.
    Only Langfuse secret keys belong here; everything else lives in YAML.
    """

    # Langfuse secrets — the only values kept in .env
    langfuse_public_key: str = Field(default="", alias="LANGFUSE_PUBLIC_KEY")
    langfuse_secret_key: str = Field(default="", alias="LANGFUSE_SECRET_KEY")
    # Optional host override: US=https://cloud.langfuse.com, EU=https://cloud.eu.langfuse.com.
    # Keys MUST belong to the same region as the host or Langfuse will return 401.
    langfuse_host: str = Field(default="", alias="LANGFUSE_HOST")
    # OTLP export timeout in seconds. Langfuse SDK default is 5s which causes noisy
    # read-timeout errors on slow batches. 20s is more tolerant for occasional latency
    # spikes without risking hung threads (the SDK flushes asynchronously).
    langfuse_export_timeout: int = Field(default=20, alias="LANGFUSE_EXPORT_TIMEOUT")

    model_config = {
        "env_file": ".env",
        "extra": "ignore",
        "populate_by_name": True,
    }
