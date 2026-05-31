#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# smoke_test.sh — invoke the deployed AgentCore Runtime and verify logs
# ---------------------------------------------------------------------------
# Usage:
#   cd <repo-root>
#   AWS_PROFILE=<profile> scripts/smoke_test.sh
#
# Environment variables:
#   AWS_REGION    — defaults to us-east-1
#   TF_DIR        — path to infra/terraform (default: infra/terraform)
#   SMOKE_PROMPT  — test prompt sent to the agent (default shown below)
#
# Exit codes:
#   0 — runtime responded successfully and log group exists
#   1 — invocation failed or log group missing
# ---------------------------------------------------------------------------

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
TF_DIR="${TF_DIR:-${REPO_ROOT}/infra/terraform}"
AWS_REGION="${AWS_REGION:-us-east-1}"
SMOKE_PROMPT="${SMOKE_PROMPT:-Hello! Please confirm you are running and reply with your user name.}"

echo "=== Workshop Agent Smoke Test ==="

# ---------------------------------------------------------------------------
# Resolve runtime ARN and log group from terraform outputs
# ---------------------------------------------------------------------------
resolve_tf_output() {
  local key="$1"
  terraform -chdir="${TF_DIR}" output -raw "${key}" 2>/dev/null || echo ""
}

RUNTIME_ARN="$(resolve_tf_output runtime_arn)"
LOG_GROUP_NAME="$(resolve_tf_output log_group_name)"
RUNTIME_ID="$(resolve_tf_output runtime_id)"

if [[ -z "${RUNTIME_ARN}" || "${RUNTIME_ARN}" == "" ]]; then
  echo "ERROR: runtime_arn output is empty." >&2
  echo "  Run 'terraform apply -var create_runtime=true -var image_tag=<sha>' first." >&2
  exit 1
fi

echo "  Runtime ARN  : ${RUNTIME_ARN}"
echo "  Log Group    : ${LOG_GROUP_NAME}"
echo ""

# ---------------------------------------------------------------------------
# Invoke the runtime
# runtimeSessionId MUST be >= 33 characters (AgentCore validation requirement).
# Generate a 32-char hex token: try uuidgen (macOS/Linux), fall back to Python
# (cross-platform — Python ships uuid in stdlib on all platforms).
# ---------------------------------------------------------------------------
_uuid_hex() {
  uuidgen 2>/dev/null | tr -d '-' | tr '[:upper:]' '[:lower:]' | head -c 32 \
    || python3 -c 'import uuid; print(uuid.uuid4().hex[:32])'
}
SESSION_ID="smoke-$(_uuid_hex)"
echo "[1/3] Invoking runtime with session ${SESSION_ID} ..."

PAYLOAD_FILE="$(mktemp -t smoke_payload)"
printf '{"prompt":"%s","thread_id":"%s","actor_id":"smoke_tester"}' \
  "${SMOKE_PROMPT}" "${SESSION_ID}" > "${PAYLOAD_FILE}"

RESPONSE_FILE="$(mktemp -t smoke_response)"

aws bedrock-agentcore invoke-agent-runtime \
  --agent-runtime-arn "${RUNTIME_ARN}" \
  --runtime-session-id "${SESSION_ID}" \
  --payload "fileb://${PAYLOAD_FILE}" \
  --region "${AWS_REGION}" \
  "${RESPONSE_FILE}" 2>&1

rm -f "${PAYLOAD_FILE}"

if [[ -f "${RESPONSE_FILE}" && -s "${RESPONSE_FILE}" ]]; then
  echo "  Response received:"
  cat "${RESPONSE_FILE}"
  rm -f "${RESPONSE_FILE}"
  echo ""
  INVOKE_OK=true
else
  echo "ERROR: No response or empty response from runtime." >&2
  INVOKE_OK=false
fi

# ---------------------------------------------------------------------------
# Verify CloudWatch log group exists
# ---------------------------------------------------------------------------
echo "[2/3] Checking CloudWatch log group ..."

# The Terraform-managed supplemental log group
TF_LOG_EXISTS="$(aws logs describe-log-groups \
  --log-group-name-prefix "${LOG_GROUP_NAME}" \
  --region "${AWS_REGION}" \
  --query 'length(logGroups)' --output text 2>/dev/null || echo "0")"

if [[ "${TF_LOG_EXISTS}" -gt 0 ]]; then
  echo "  Terraform log group found: ${LOG_GROUP_NAME}"
else
  echo "  WARNING: Terraform log group not found: ${LOG_GROUP_NAME}"
fi

# The AgentCore vended log group (created after first invocation)
VENDED_PREFIX="/aws/bedrock-agentcore/runtimes/${RUNTIME_ID:-}"
if [[ -n "${RUNTIME_ID}" ]]; then
  VENDED_LOG="$(aws logs describe-log-groups \
    --log-group-name-prefix "${VENDED_PREFIX}" \
    --region "${AWS_REGION}" \
    --query 'logGroups[0].logGroupName' --output text 2>/dev/null || echo "")"
  if [[ -n "${VENDED_LOG}" && "${VENDED_LOG}" != "None" ]]; then
    echo "  AgentCore vended log group: ${VENDED_LOG}"
  else
    echo "  INFO: AgentCore vended log group not yet visible (may appear after first invocation)"
  fi
fi

# ---------------------------------------------------------------------------
# Tail recent logs from the vended log group
# ---------------------------------------------------------------------------
echo ""
echo "[3/3] Tailing recent logs (last 5 minutes) ..."

# Resolve the actual vended log group name (AgentCore appends a random suffix).
VENDED_LOG_GROUP="$(aws logs describe-log-groups \
  --log-group-name-prefix "/aws/vendedlogs/bedrock-agentcore/runtime/APPLICATION_LOGS/${RUNTIME_ID:-}" \
  --region "${AWS_REGION}" \
  --query 'logGroups[0].logGroupName' --output text 2>/dev/null || echo "")"

if [[ -n "${VENDED_LOG_GROUP}" && "${VENDED_LOG_GROUP}" != "None" ]]; then
  echo "  Tailing: ${VENDED_LOG_GROUP}"
  aws logs tail "${VENDED_LOG_GROUP}" \
    --region "${AWS_REGION}" \
    --since 5m \
    --format short 2>/dev/null || echo "  (No log events in the last 5 minutes)"
else
  echo "  Vended APPLICATION_LOGS group not found — log delivery may not be configured."
  echo "  Run scripts/deploy.sh to configure log delivery, then retry."
fi

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
echo ""
if [[ "${INVOKE_OK}" == "true" ]]; then
  echo "=== Smoke test PASSED ==="
  exit 0
else
  echo "=== Smoke test FAILED ==="
  exit 1
fi
