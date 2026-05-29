# ---------------------------------------------------------------------------
# Workshop Agent Container Image
# ---------------------------------------------------------------------------
# Base image: ECR Public mirror of python:3.13.2-slim (exact patch pin).
# Using ECR Public avoids Docker Hub rate limits in CodeBuild environments.
#
# CMD: opentelemetry-instrument wraps the process so the AWS Distro for
# OpenTelemetry (ADOT) pipeline starts BEFORE any Python code loads.
# This is required for AgentCore Observability (X-Ray traces + CW logs).
#
# Entrypoint module: workshop_agent.core.runtime
# The module must export a BedrockAgentCoreApp instance as `app` and call
# app.run() in its __main__ block (see src/workshop_agent/core/runtime.py).
# ---------------------------------------------------------------------------

FROM public.ecr.aws/docker/library/python:3.13.2-slim

WORKDIR /app

# System dependencies for stdio MCP servers:
#   - Node.js + npm provide `npx` (e.g. @modelcontextprotocol/server-memory,
#     @modelcontextprotocol/server-filesystem).
#   - uv provides `uvx` (e.g. mcp-server-fetch).
# Without these, stdio MCP servers fail at startup with
# "[Errno 2] No such file or directory: 'npx'/'uvx'" and only HTTP MCP servers load.
RUN apt-get update \
    && apt-get install -y --no-install-recommends nodejs npm ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv

# Copy dependency manifest first for layer caching.
# README.md is required because pyproject.toml declares it as the package readme.
COPY pyproject.toml README.md ./

# Copy application source and required config files.
COPY src/ src/
COPY config.yaml .
COPY configs/ configs/
COPY tools/ tools/
COPY skills/ skills/
COPY mcp/ mcp/

# Install the project and all dependencies.
# Do NOT use `|| true` — pip failures must be caught at build time.
RUN pip install --no-cache-dir .

# Install OTEL auto-instrumentation libraries detected from the installed packages.
# This step is required; without it, opentelemetry-instrument has nothing to wrap.
RUN opentelemetry-bootstrap -a install

# PYTHONPATH ensures `from workshop_agent...` imports resolve correctly.
ENV PYTHONPATH=/app/src
ENV PYTHONUNBUFFERED=1

# --- OTEL / ADOT configuration -------------------------------------------------
# AgentCore Observability looks for these env vars to decide whether ADOT auto
# instrumentation is "fully wired". Without them, runtime logs show
# `OTEL service detected: False` and model-call spans (Bedrock Converse) are
# never exported, so the Observability tab shows latency but zero token counts
# and no model spans.
#
# - DISTRO / CONFIGURATOR: tell OTEL to use the AWS distro shipped via
#   aws-opentelemetry-distro (already pinned in pyproject.toml).
# - SERVICE_NAME / RESOURCE_ATTRIBUTES: required so spans are tagged.
# - TRACES_EXPORTER + OTLP_PROTOCOL: AgentCore's collector accepts OTLP HTTP.
# - GENAI_CAPTURE_MESSAGE_CONTENT: surface prompts/responses on model spans.
# - AGENT_OBSERVABILITY_ENABLED: AgentCore-side feature flag.
ENV OTEL_PYTHON_DISTRO=aws_distro
ENV OTEL_PYTHON_CONFIGURATOR=aws_configurator
ENV OTEL_SERVICE_NAME=workshop-agent
ENV OTEL_RESOURCE_ATTRIBUTES=service.name=workshop-agent,service.namespace=workshop
ENV OTEL_TRACES_EXPORTER=otlp
ENV OTEL_METRICS_EXPORTER=otlp
ENV OTEL_LOGS_EXPORTER=otlp
ENV OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
ENV OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true
ENV AGENT_OBSERVABILITY_ENABLED=true

# AgentCore Runtime communicates with the container on port 8080.
EXPOSE 8080

# opentelemetry-instrument is the ADOT CLI that sets up the OTEL pipeline
# before the Python process starts. The module path must match the
# `app = BedrockAgentCoreApp()` entrypoint in core/runtime.py.
CMD ["opentelemetry-instrument", "python", "-m", "workshop_agent.core.runtime"]
