"""Master test runner — executes all test suites and reports a summary.

Each test file can also be run independently:
    uv run python tests/config/test_schemas.py
    uv run python tests/core/test_runtime.py
    ...
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


_TESTS_ROOT = Path(__file__).resolve().parent


_TEST_MODULES = [
    "tests/config/test_schemas.py",
    "tests/config/test_settings.py",
    "tests/config/test_loader.py",
    "tests/core/test_runtime.py",
    "tests/core/test_models.py",
    "tests/middleware/test_guardrails.py",
    "tests/middleware/test_hitl.py",
    "tests/middleware/test_caching.py",
    "tests/middleware/test_compaction.py",
    "tests/middleware/test_stack.py",
    "tests/memory/test_agentcore_memory.py",
    "tests/extensions/test_tools.py",
    "tests/extensions/test_skills.py",
    "tests/capabilities/test_browser.py",
    "tests/capabilities/test_code_interpreter.py",
    "tests/observability/test_tracing.py",
    "tests/facade/test_facade.py",
    "tests/evals/test_judge.py",
    "tests/evals/test_run_eval.py",
]


def _repo_root() -> Path:
    """Return the repository root (parent of tests/).

    Returns:
        Absolute path to repo root.
    """
    return _TESTS_ROOT.parent


def main() -> int:
    """Run all test modules via pytest and return aggregate exit code.

    Returns:
        0 if all pass, non-zero otherwise.
    """
    repo_root = _repo_root()
    test_paths = [str(repo_root / m) for m in _TEST_MODULES]

    cmd = [
        sys.executable,
        "-m",
        "pytest",
        *test_paths,
        "-v",
        "--tb=short",
    ]

    print("=" * 70)
    print("Workshop Agent — full test suite")
    print("=" * 70)
    print(f"Running {len(_TEST_MODULES)} test modules from: {repo_root}")
    print()

    result = subprocess.run(cmd, cwd=str(repo_root))
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
