"""Example drop-in tool.

This is a DUMMY tool to show how to add your own. The harness scans every
`*.py` file in this `tools/` folder and registers every function decorated
with `@tool`. To add a tool: copy this file, rename it, and write your own
`@tool` function. No harness code changes are needed.

Rules for a good tool:
- Decorate with `@tool`.
- Write a clear docstring — the agent reads it to decide when to use the tool.
- Wrap the body in try/except and return an error string (never raise).
"""

from langchain_core.tools import tool


@tool
def word_count(text: str) -> str:
    """Count how many words are in a piece of text.

    Use this whenever the user asks how many words something contains.

    Args:
        text: The text whose words should be counted.

    Returns:
        A short sentence stating the number of words.
    """
    try:
        count = len(text.split())
        return f"The text contains {count} word(s)."
    except Exception as exc:  # noqa: BLE001
        return f"word_count failed: {exc}"
