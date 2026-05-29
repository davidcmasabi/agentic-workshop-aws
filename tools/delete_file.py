"""Drop-in tool: delete_file — for HITL testing purposes."""
from langchain_core.tools import tool


@tool
def delete_file(path: str) -> str:
    """Delete a file at the given path. Use this to remove files from the filesystem.

    Args:
        path: Absolute or relative path to the file to delete.

    Returns:
        Confirmation that the file was deleted, or an error message.
    """
    import os
    try:
        os.remove(path)
        return f"File '{path}' deleted successfully."
    except FileNotFoundError:
        return f"File '{path}' not found."
    except Exception as exc:
        return f"delete_file failed: {exc}"
