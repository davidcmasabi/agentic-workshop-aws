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

# AgentCore Runtime communicates with the container on port 8080.
EXPOSE 8080

# opentelemetry-instrument is the ADOT CLI that sets up the OTEL pipeline
# before the Python process starts. The module path must match the
# `app = BedrockAgentCoreApp()` entrypoint in core/runtime.py.
CMD ["opentelemetry-instrument", "python", "-m", "workshop_agent.core.runtime"]
