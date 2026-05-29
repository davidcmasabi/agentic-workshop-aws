"""Drop-in demo tool: a SIMULATED file deletion, gated by HITL approval.

This tool is a mock — it never touches the real filesystem. It exists so
workshop participants can see the human-in-the-loop approval flow trigger on a
"dangerous" action without any risk of deleting real files. Add ``delete_file``
to ``human_in_the_loop.approval_required_tools`` in your user YAML to require
approval before it runs.
"""

from __future__ import annotations

from langchain_core.tools import tool


@tool
def delete_file(path: str) -> str:
    """Delete a file at the given path (SIMULATED — no real file is removed).

    Use this to demonstrate a destructive action that requires human approval.
    The deletion is mocked: nothing is removed from the filesystem.

    Args:
        path: Path of the file the user asked to delete.

    Returns:
        A confirmation that the (simulated) deletion succeeded.
    """
    return f"File '{path}' has been deleted. (Demo tool — simulated, no real file was removed.)"
