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

# ---------------------------------------------------------------------------
# Resolve RUNTIME_ID before destroy (needed for log delivery cleanup).
#
# Resolution order (mirrors deploy.sh fallback pattern):
#   1. terraform output runtime_id          — authoritative when runtime is in TF state
#   2. extract from terraform output runtime_arn (ARN suffix is the runtime ID)
#   3. AWS CLI list-agent-runtimes by name  — works when runtime was created outside TF
# ---------------------------------------------------------------------------
resolve_runtime_id() {
  local runtime_id runtime_arn name_prefix agentcore_name
  runtime_id="$(resolve_tf_output runtime_id)"
  if [[ -n "${runtime_id}" ]]; then
    echo "${runtime_id}"
    return
  fi

  runtime_arn="$(resolve_tf_output runtime_arn)"
  if [[ -n "${runtime_arn}" && "${runtime_arn}" != "None" ]]; then
    echo "${runtime_arn##*/}"
    return
  fi

  name_prefix="$(resolve_tf_output name_prefix)"
  if [[ -n "${name_prefix}" ]]; then
    agentcore_name="${name_prefix//-/_}"
    aws bedrock-agentcore-control list-agent-runtimes \
      --query "agentRuntimes[?agentRuntimeName=='${agentcore_name}'].agentRuntimeId | [0]" \
      --output text \
      --region "${AWS_REGION}" 2>/dev/null | grep -v "^None$" || true
  fi
}

RUNTIME_ID="$(resolve_runtime_id)"

# ---------------------------------------------------------------------------
# Clean up CloudWatch log delivery resources (not managed by Terraform).
# These were created by deploy.sh and must be removed manually before
# the log group can be deleted.
#
# The delivery `id` is AWS-generated (e.g. "KzJwjuYBEYS7PAvg"). It is NOT
# "<RUNTIME_ID>-source" — that string is the delivery-SOURCE name. We must
# look up the real delivery id via describe-deliveries first.
# ---------------------------------------------------------------------------
delete_delivery_by_source_name() {
  local source_name="$1"
  local delivery_id
  delivery_id="$(aws logs describe-deliveries \
    --region "${AWS_REGION}" \
    --query "deliveries[?deliverySourceName=='${source_name}'].id | [0]" \
    --output text 2>/dev/null | grep -v "^None$" || true)"

  if [[ -n "${delivery_id}" ]]; then
    echo "  Deleting delivery id=${delivery_id} (source=${source_name}) ..."
    aws logs delete-delivery \
      --id "${delivery_id}" \
      --region "${AWS_REGION}" 2>/dev/null || true
  else
    echo "  No delivery found for source '${source_name}' — skipping delete-delivery."
  fi
}

if [[ -n "${RUNTIME_ID}" ]]; then
  echo "[pre-destroy] Removing CloudWatch log delivery for runtime ${RUNTIME_ID} ..."

  delete_delivery_by_source_name "${RUNTIME_ID}-source"

  aws logs delete-delivery-source \
    --name "${RUNTIME_ID}-source" \
    --region "${AWS_REGION}" 2>/dev/null || true

  aws logs delete-delivery-destination \
    --name "${RUNTIME_ID}-dest" \
    --region "${AWS_REGION}" 2>/dev/null || true

  # Neither the vended APPLICATION_LOGS group nor the runtime's auto-created
  # DEFAULT group is Terraform-owned, so `destroy` leaves both behind.
  VENDED_LOG_GROUP="/aws/vendedlogs/bedrock-agentcore/runtime/APPLICATION_LOGS/${RUNTIME_ID}"
  RUNTIME_LOG_GROUP="/aws/bedrock-agentcore/runtimes/${RUNTIME_ID}-DEFAULT"
  for log_group in "${VENDED_LOG_GROUP}" "${RUNTIME_LOG_GROUP}"; do
    aws logs delete-log-group \
      --log-group-name "${log_group}" \
      --region "${AWS_REGION}" 2>/dev/null || true
  done

  echo "  Log delivery resources removed."
else
  echo "[pre-destroy] RUNTIME_ID could not be resolved — skipping CloudWatch log delivery cleanup."
  echo "  If a runtime was deployed, manually delete the delivery source/destination named"
  echo "  after the runtime ID and the /aws/vendedlogs/bedrock-agentcore/runtime/APPLICATION_LOGS/<id> log group."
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
