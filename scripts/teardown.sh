#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# teardown.sh — destroy all per-user workshop infrastructure
# ---------------------------------------------------------------------------
# Usage:
#   cd <repo-root>
#   AWS_PROFILE=<profile> scripts/teardown.sh [--yes]
#
# Environment variables:
#   AWS_REGION  — defaults to us-east-1
#   TF_DIR      — path to infra/terraform (default: infra/terraform)
#
# Without --yes the script prompts for confirmation before destroying.
# ---------------------------------------------------------------------------

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
TF_DIR="${TF_DIR:-${REPO_ROOT}/infra/terraform}"
AWS_REGION="${AWS_REGION:-us-east-1}"
AUTO_APPROVE="${1:-}"

echo "=== Workshop Agent Teardown ==="
echo "This will DESTROY all resources in: ${TF_DIR}"
echo ""

if [[ "${AUTO_APPROVE}" != "--yes" ]]; then
  read -r -p "Type 'yes' to confirm teardown: " CONFIRM
  if [[ "${CONFIRM}" != "yes" ]]; then
    echo "Aborted."
    exit 0
  fi
fi

# ---------------------------------------------------------------------------
# Resolve runtime ID before destroy (needed for log delivery cleanup).
# ---------------------------------------------------------------------------
resolve_tf_output() {
  local key="$1"
  terraform -chdir="${TF_DIR}" output -raw "${key}" 2>/dev/null || echo ""
}

RUNTIME_ID="$(resolve_tf_output runtime_id)"

# ---------------------------------------------------------------------------
# Clean up CloudWatch log delivery resources (not managed by Terraform).
# These were created by deploy.sh and must be removed manually before
# the log group can be deleted.
# ---------------------------------------------------------------------------
if [[ -n "${RUNTIME_ID}" ]]; then
  echo "[pre-destroy] Removing CloudWatch log delivery for runtime ${RUNTIME_ID} ..."
  AWS_ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text 2>/dev/null || echo "")"

  aws logs delete-delivery \
    --id "${RUNTIME_ID}-source" \
    --region "${AWS_REGION}" 2>/dev/null || true

  aws logs delete-delivery-source \
    --name "${RUNTIME_ID}-source" \
    --region "${AWS_REGION}" 2>/dev/null || true

  aws logs delete-delivery-destination \
    --name "${RUNTIME_ID}-dest" \
    --region "${AWS_REGION}" 2>/dev/null || true

  VENDED_LOG_GROUP="/aws/vendedlogs/bedrock-agentcore/runtime/APPLICATION_LOGS/${RUNTIME_ID}"
  aws logs delete-log-group \
    --log-group-name "${VENDED_LOG_GROUP}" \
    --region "${AWS_REGION}" 2>/dev/null || true

  echo "  Log delivery resources removed."
fi

# ---------------------------------------------------------------------------
# Terraform destroy
# ---------------------------------------------------------------------------
echo ""
echo "[terraform destroy] Destroying all Terraform-managed resources ..."
terraform -chdir="${TF_DIR}" destroy -auto-approve

echo ""
echo "=== Teardown complete ==="
echo "All resources for this workshop participant have been destroyed."
