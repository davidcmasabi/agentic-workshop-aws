"""AgentCore Code Interpreter capability — flag-gated.

Returns None when the capability flag is disabled or the SDK is unavailable.
NEVER use subprocess for code execution in production — this is the managed,
sandboxed alternative.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def build_code_interpreter_tool(region: str = "us-east-1") -> Any | None:
    """Build an AgentCore Code Interpreter tool if the SDK is available.

    Args:
        region: AWS region for the Code Interpreter client.

    Returns:
        LangChain tool object for code execution, or None.
    """
    try:
        from bedrock_agentcore.tools.code_interpreter_client import (
            CodeInterpreter as CodeInterpreterClient,
        )
        from langchain_core.tools import tool
        from pydantic import BaseModel, Field

        class RunCodeInput(BaseModel):
            """Input schema for code execution."""

            code: str = Field(description="Python code to execute in the sandbox.")
            description: str = Field(
                default="",
                description="Short description of what this code does (for logging).",
            )

        ci_client = CodeInterpreterClient(region_name=region)

        @tool(args_schema=RunCodeInput)
        def run_python(code: str, description: str = "") -> str:
            """Execute Python code in the AgentCore sandbox.

            Use when the user needs calculations, data processing, file analysis,
            or any computation that requires running actual Python code safely.
            Do NOT use subprocess or os.system — this tool is the only approved
            code execution path.

            Args:
                code: Python code to execute.
                description: Optional description for logging.

            Returns:
                Execution output (stdout/stderr) as a string, or an error message.
            """
            try:
                result = ci_client.execute(code=code)
                output = getattr(result, "output", None) or str(result)
                if description:
                    logger.info("Code executed: %s", description)
                return output if output else "Code executed with no output."
            except Exception as exc:
                return f"run_python failed: {exc}"

        logger.info("AgentCore Code Interpreter tool enabled (region=%s)", region)
        return run_python

    except ImportError:
        logger.info(
            "AgentCore Code Interpreter SDK not available. "
            "Install bedrock-agentcore>=1.4 and set capabilities.code_interpreter=true."
        )
        return None
    except Exception as exc:
        logger.error("Failed to build Code Interpreter tool: %s", exc)
        return None
