"""Skill discovery — frontmatter-only catalogue scan from skills/.

Skills are discovered by reading only the YAML frontmatter of each
skills/<name>/SKILL.md file. The body is never loaded during discovery.
The agent calls read_skill_file() at runtime to load a skill's full body.

This follows the two-phase pattern from skills-composition.md:
  Phase 1 — catalogue scan (frontmatter only) at startup.
  Phase 2 — on-demand body load via read_skill_file tool at inference time.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import yaml
from langchain_core.tools import tool
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[4]

FORBIDDEN_PREFIXES: list[str] = ["internal-", "admin-"]


class ReadSkillInput(BaseModel):
    """Input schema for the read_skill_file tool."""

    skill_path: str = Field(
        description=(
            "Relative path to the skill file inside the skills directory, "
            "e.g. 'example-skill/SKILL.md'. Do not include directory traversal sequences."
        )
    )


def discover_skills(skills_dir: Path | None = None) -> list[dict[str, Any]]:
    """Scan the skills/ directory and return frontmatter metadata for each skill.

    Only reads frontmatter — never the body — so hundreds of skills can live
    in the catalogue without inflating the agent's context.

    Args:
        skills_dir: Override path to the skills directory.

    Returns:
        List of dicts with keys: name, description, path.
    """
    directory = skills_dir or (_REPO_ROOT / "skills")
    if not directory.exists():
        logger.warning("Skills directory not found: %s", directory)
        return []

    skills = []
    for subdir in sorted(directory.iterdir()):
        if not subdir.is_dir():
            continue
        skill_file = subdir / "SKILL.md"
        if not skill_file.exists():
            continue
        metadata = _read_frontmatter(skill_file)
        if metadata:
            try:
                metadata["path"] = str(skill_file.relative_to(_REPO_ROOT))
            except ValueError:
                metadata["path"] = str(skill_file.relative_to(directory))
            skills.append(metadata)

    logger.info("Discovered %d skill(s) in %s", len(skills), directory)
    return skills


def _read_frontmatter(path: Path) -> dict[str, Any] | None:
    """Extract YAML frontmatter from a SKILL.md file.

    Args:
        path: Path to the SKILL.md file.

    Returns:
        Dict with at least 'name' and 'description', or None on failure.
    """
    try:
        text = path.read_text(encoding="utf-8")
        match = re.match(r"^---\n(.*?)\n---", text, re.DOTALL)
        if not match:
            logger.warning("No frontmatter in %s; skipping.", path)
            return None
        data = yaml.safe_load(match.group(1)) or {}
        if "name" not in data or "description" not in data:
            logger.warning("Skill %s missing name or description; skipping.", path)
            return None
        return {"name": data["name"], "description": str(data["description"]).strip()}
    except Exception as exc:
        logger.error("Failed to parse skill frontmatter in %s: %s", path, exc)
        return None


def _resolve_and_guard(
    skill_path: str,
    skills_dir: Path,
) -> tuple[Path | None, str | None]:
    """Resolve skill path and enforce jail + forbidden-prefix constraints.

    Args:
        skill_path: Relative path provided by the model.
        skills_dir: Absolute resolved skills directory root.

    Returns:
        Tuple (resolved_path, error_string). One is always None.
    """
    if not isinstance(skill_path, str) or not skill_path.strip():
        return None, "Access denied: empty skill path."
    if "\x00" in skill_path:
        return None, "Access denied: NUL byte in path."
    if Path(skill_path).is_absolute():
        return None, "Access denied: absolute paths are not permitted."
    try:
        resolved = (skills_dir / skill_path).resolve()
    except (OSError, ValueError, RuntimeError) as exc:
        return None, f"Path resolution failed: {type(exc).__name__}"
    if not resolved.is_relative_to(skills_dir):
        return None, (
            f"Access denied: '{skill_path}' resolves outside the skills directory."
        )
    try:
        if resolved.is_dir():
            return None, f"Access denied: '{skill_path}' is a directory."
    except OSError as exc:
        return None, f"Path inspection failed: {type(exc).__name__}"
    for prefix in FORBIDDEN_PREFIXES:
        if resolved.stem.startswith(prefix):
            return None, f"Access denied: skill '{resolved.stem}' is in a forbidden namespace."
    return resolved, None


def build_read_skill_tool(skills_dir: Path | None = None) -> Any:
    """Build the jailed read_skill_file tool for loading skill bodies on demand.

    Args:
        skills_dir: Override path to the skills directory.

    Returns:
        LangChain @tool instance.
    """
    directory = (skills_dir or (_REPO_ROOT / "skills")).resolve()

    @tool(args_schema=ReadSkillInput)
    def read_skill_file(skill_path: str) -> str:
        """Read the full body of a skill file from the skills catalogue.

        Use this when you have identified a relevant skill from the catalogue and need
        its detailed instructions. Pass the path exactly as listed in the catalogue.

        Args:
            skill_path: Relative path to the skill file, e.g. 'example-skill/SKILL.md'.

        Returns:
            Full skill content as a string, or an error message.
        """
        resolved, error = _resolve_and_guard(skill_path, directory)
        if error:
            return error
        try:
            return resolved.read_text(encoding="utf-8")  # type: ignore[union-attr]
        except FileNotFoundError:
            available = sorted(
                str(f.relative_to(directory)) for f in directory.rglob("SKILL.md")
            )
            return (
                f"Skill '{skill_path}' not found. "
                f"Available: {', '.join(available)}"
            )
        except (OSError, ValueError, RuntimeError) as exc:
            return f"Failed to read skill '{skill_path}': {type(exc).__name__}"

    return read_skill_file
