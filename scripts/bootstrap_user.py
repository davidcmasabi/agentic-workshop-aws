"""scripts/bootstrap_user.py — one-shot setup of a workshop user.

This script removes the manual copy/paste flow from the README. It:
  1. Writes infra/terraform/terraform.tfvars (if not already present or --force).
  2. Runs `terraform init` + `terraform apply` non-interactively.
  3. Reads the AWS resource IDs from `terraform output -json`.
  4. Creates `configs/users/<user>.yaml` from example-user.yaml and patches
     in the `aws:` block (preserving any other fields you already set).
  5. Sets `active_user: <user>` in `config.yaml`.

Usage:
    uv run python scripts/bootstrap_user.py <user_name>
    uv run python scripts/bootstrap_user.py <user_name> --skip-apply
    uv run python scripts/bootstrap_user.py <user_name> --force
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
TF_DIR = REPO_ROOT / "infra" / "terraform"
TFVARS_EXAMPLE = TF_DIR / "terraform.tfvars.example"
TFVARS = TF_DIR / "terraform.tfvars"
EXAMPLE_USER_YAML = REPO_ROOT / "configs" / "users" / "example-user.yaml"
USERS_DIR = REPO_ROOT / "configs" / "users"
CONFIG_YAML = REPO_ROOT / "config.yaml"

USER_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,19}$")


def _validate_user_name(name: str) -> None:
    if not USER_NAME_RE.match(name):
        sys.exit(
            f"ERROR: user_name '{name}' is invalid. "
            "Use lowercase letters, digits, and hyphens, starting with a letter, max 20 chars."
        )


def _write_tfvars(user_name: str, force: bool) -> None:
    if TFVARS.exists() and not force:
        existing = TFVARS.read_text(encoding="utf-8")
        if f'user_name = "{user_name}"' in existing:
            print(f"[1/5] terraform.tfvars already pinned to user_name={user_name} — keeping it.")
            return
        print(
            f"[1/5] terraform.tfvars exists for a DIFFERENT user. "
            f"Re-run with --force to overwrite, or edit it manually.\n  {TFVARS}"
        )
        sys.exit(1)

    template = TFVARS_EXAMPLE.read_text(encoding="utf-8")
    rewritten = re.sub(
        r'user_name\s*=\s*"[^"]*"',
        f'user_name = "{user_name}"',
        template,
        count=1,
    )
    TFVARS.write_text(rewritten, encoding="utf-8")
    print(f"[1/5] Wrote {TFVARS} (user_name={user_name}).")


def _run(cmd: list[str], cwd: Path) -> None:
    env = os.environ.copy()
    env.setdefault("TF_IN_AUTOMATION", "1")
    env.setdefault("NO_COLOR", "1")
    print("  $ " + " ".join(cmd))
    subprocess.run(cmd, cwd=str(cwd), env=env, check=True)


def _terraform_apply() -> None:
    print("[2/5] terraform init ...")
    _run(["terraform", "init", "-input=false", "-no-color"], TF_DIR)
    print("[3/5] terraform apply (-auto-approve) ...")
    print("      ↳ This provisions your AWS infrastructure (~3-5 minutes total).")
    print("      ↳ AgentCore Memory creation alone takes 2-3 minutes —")
    print("        Terraform will print 'Still creating...' progress lines")
    print("        every ~10s. DON'T Ctrl-C unless you see an actual error.")
    start = time.monotonic()
    _run(["terraform", "apply", "-input=false", "-auto-approve", "-no-color"], TF_DIR)
    elapsed = time.monotonic() - start
    mins, secs = divmod(int(elapsed), 60)
    print(f"      ↳ terraform apply finished in {mins}m {secs}s.")


def _terraform_outputs() -> dict[str, dict]:
    print("[4/5] Reading terraform outputs ...")
    proc = subprocess.run(
        ["terraform", "output", "-json"],
        cwd=str(TF_DIR),
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(proc.stdout)


def _write_user_config(user_name: str, outputs: dict[str, dict]) -> None:
    USERS_DIR.mkdir(parents=True, exist_ok=True)
    user_file = USERS_DIR / f"{user_name}.yaml"

    if user_file.exists():
        data = yaml.safe_load(user_file.read_text(encoding="utf-8")) or {}
        print(f"  Patching existing {user_file.name} (preserving your other fields).")
    else:
        data = yaml.safe_load(EXAMPLE_USER_YAML.read_text(encoding="utf-8")) or {}
        print(f"  Creating {user_file.name} from example-user template.")

    data["user_name"] = user_name
    aws_block = data.setdefault("aws", {})
    aws_block["agentcore_memory_id"] = outputs.get("memory_id", {}).get("value", "")
    aws_block["guardrail_id"] = outputs.get("guardrail_id", {}).get("value", "")
    aws_block["guardrail_version"] = str(
        outputs.get("guardrail_version", {}).get("value", "DRAFT")
    )
    aws_block["runtime_arn"] = outputs.get("runtime_arn", {}).get("value", "") or ""

    user_file.write_text(
        yaml.safe_dump(data, sort_keys=False, default_flow_style=False),
        encoding="utf-8",
    )
    print(f"  Wrote {user_file}")


def _set_active_user(user_name: str) -> None:
    text = CONFIG_YAML.read_text(encoding="utf-8")
    new_text = re.sub(
        r"^active_user:\s*.*$",
        f"active_user: {user_name}",
        text,
        count=1,
        flags=re.MULTILINE,
    )
    if new_text == text and "active_user:" not in text:
        new_text = f"active_user: {user_name}\n" + text
    CONFIG_YAML.write_text(new_text, encoding="utf-8")
    print(f"[5/5] Set active_user: {user_name} in {CONFIG_YAML.name}.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Bootstrap a workshop user end-to-end.")
    parser.add_argument("user_name", help="Lowercase letters, digits, hyphens; 1-20 chars.")
    parser.add_argument(
        "--skip-apply", action="store_true",
        help="Skip terraform init/apply (assumes you already applied).",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Overwrite terraform.tfvars even if it pins a different user.",
    )
    args = parser.parse_args()

    _validate_user_name(args.user_name)
    _write_tfvars(args.user_name, args.force)
    if not args.skip_apply:
        _terraform_apply()
    outputs = _terraform_outputs()
    _write_user_config(args.user_name, outputs)
    _set_active_user(args.user_name)
    print(
        "\nDone. Next:\n"
        "  uv run streamlit run app/streamlit.py\n"
        "or, for the CLI:\n"
        "  uv run python app/cli.py chat --stream\n"
        "To build & deploy the container later:\n"
        "  scripts/deploy.sh\n"
    )


if __name__ == "__main__":
    main()
