#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# deploy.sh — build the agent container, push to ECR, refresh the runtime
# ---------------------------------------------------------------------------
# Usage:
#   cd <repo-root>
#   AWS_PROFILE=<profile> scripts/deploy.sh
#
# Environment variables (all optional — sane defaults via `terraform output`):
#   AWS_REGION           — defaults to us-east-1
#   ECR_REPO_URL         — auto-resolved from terraform output
#   RUNTIME_ID           — auto-resolved from terraform output
#   IMAGE_TAG            — defaults to git short SHA; set explicitly to override
#   TF_DIR               — path to infra/terraform (default: infra/terraform)
#
# Workflow:
#   1. Read terraform outputs (ECR URL, runtime ID, log group)
#   2. Validate IMAGE_TAG is not "latest" or empty
#   3. Authenticate to ECR
#   4. Build and push the Docker image (Dockerfile at repo root)
#   5. Update the AgentCore Runtime to use the new image tag
#   6. Wait for the runtime to reach READY state
#   7. Wire CloudWatch log delivery (idempotent)
# ---------------------------------------------------------------------------

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
TF_DIR="${TF_DIR:-${REPO_ROOT}/infra/terraform}"

AWS_REGION="${AWS_REGION:-us-east-1}"

# ---------------------------------------------------------------------------
# Resolve terraform outputs
# ---------------------------------------------------------------------------
resolve_tf_output() {
  local key="$1"
  terraform -chdir="${TF_DIR}" output -raw "${key}" 2>/dev/null || echo ""
}

echo "=== Workshop Agent Deploy ==="
echo "Resolving Terraform outputs from ${TF_DIR} ..."

ECR_REPO_URL="${ECR_REPO_URL:-$(resolve_tf_output ecr_repository_url)}"
RUNTIME_ID="${RUNTIME_ID:-$(resolve_tf_output runtime_id)}"
LOG_GROUP_NAME="${LOG_GROUP_NAME:-$(resolve_tf_output log_group_name)}"
RUNTIME_ROLE_ARN="${RUNTIME_ROLE_ARN:-$(resolve_tf_output runtime_role_arn)}"

if [[ -z "${ECR_REPO_URL}" ]]; then
  echo "ERROR: ECR_REPO_URL is empty. Run 'terraform apply' in ${TF_DIR} first." >&2
  exit 1
fi

echo "  ECR_REPO_URL  : ${ECR_REPO_URL}"
echo "  RUNTIME_ID    : ${RUNTIME_ID:-<not yet created>}"
echo "  LOG_GROUP_NAME: ${LOG_GROUP_NAME}"

# ---------------------------------------------------------------------------
# Determine image tag
# ---------------------------------------------------------------------------
if [[ -z "${IMAGE_TAG:-}" ]]; then
  if git -C "${REPO_ROOT}" rev-parse --short HEAD >/dev/null 2>&1; then
    IMAGE_TAG="$(git -C "${REPO_ROOT}" rev-parse --short HEAD)"
    git -C "${REPO_ROOT}" diff --quiet HEAD 2>/dev/null || IMAGE_TAG="${IMAGE_TAG}-dirty"
  else
    IMAGE_TAG="$(date -u +%Y%m%d-%H%M%S)"
  fi
fi

if [[ "${IMAGE_TAG}" == "latest" ]]; then
  echo "ERROR: IMAGE_TAG=latest is not allowed. Use a deterministic tag (git SHA or semver)." >&2
  exit 1
fi

echo "  IMAGE_TAG     : ${IMAGE_TAG}"

# ---------------------------------------------------------------------------
# Authenticate to ECR
# ---------------------------------------------------------------------------
AWS_ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
ECR_REGISTRY="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"

echo ""
echo "[1/5] Authenticating to ECR ..."
aws ecr get-login-password --region "${AWS_REGION}" \
  | docker login --username AWS --password-stdin "${ECR_REGISTRY}"

# ---------------------------------------------------------------------------
# Build and push image
# ---------------------------------------------------------------------------
FULL_IMAGE="${ECR_REPO_URL}:${IMAGE_TAG}"

echo ""
echo "[2/5] Building Docker image: ${FULL_IMAGE} ..."
docker build \
  --provenance=false \
  --platform linux/arm64 \
  -t "${FULL_IMAGE}" \
  "${REPO_ROOT}"

echo ""
echo "[3/5] Pushing image to ECR ..."
docker push "${FULL_IMAGE}"
echo "  Pushed: ${FULL_IMAGE}"

# ---------------------------------------------------------------------------
# Update or create the AgentCore Runtime
# ---------------------------------------------------------------------------
echo ""
echo "[4/5] Updating AgentCore Runtime ..."

if [[ -z "${RUNTIME_ID}" || "${RUNTIME_ID}" == "PLACEHOLDER" ]]; then
  echo "  No runtime ID found. Creating via Terraform ..."
  terraform -chdir="${TF_DIR}" apply \
    -var "image_tag=${IMAGE_TAG}" \
    -var "create_runtime=true" \
    -auto-approve
  RUNTIME_ID="$(resolve_tf_output runtime_id)"
  echo "  Created runtime: ${RUNTIME_ID}"
else
  # Runtime exists — update it to the new image tag.
  # Note: update-agent-runtime requires --role-arn and --network-configuration.
  echo "  Updating runtime ${RUNTIME_ID} to image tag ${IMAGE_TAG} ..."
  aws bedrock-agentcore-control update-agent-runtime \
    --agent-runtime-id "${RUNTIME_ID}" \
    --role-arn "${RUNTIME_ROLE_ARN}" \
    --network-configuration '{"networkMode":"PUBLIC"}' \
    --agent-runtime-artifact \
      "{\"containerConfiguration\":{\"containerUri\":\"${FULL_IMAGE}\"}}" \
    --region "${AWS_REGION}"

  # Also update the Terraform state so plan is clean on next run.
  terraform -chdir="${TF_DIR}" apply \
    -var "image_tag=${IMAGE_TAG}" \
    -var "create_runtime=true" \
    -target=aws_bedrockagentcore_agent_runtime.this \
    -auto-approve
fi

# ---------------------------------------------------------------------------
# Wait for READY
# ---------------------------------------------------------------------------
echo ""
echo "  Waiting for runtime to reach READY ..."
for i in $(seq 1 30); do
  STATUS="$(aws bedrock-agentcore-control get-agent-runtime \
    --agent-runtime-id "${RUNTIME_ID}" \
    --region "${AWS_REGION}" \
    --query 'status' --output text)"
  echo "  [${i}/30] Status: ${STATUS}"
  if [[ "${STATUS}" == "READY" ]]; then
    echo "  Runtime is READY."
    break
  fi
  if [[ "${STATUS}" == "CREATE_FAILED" || "${STATUS}" == "UPDATE_FAILED" ]]; then
    REASON="$(aws bedrock-agentcore-control get-agent-runtime \
      --agent-runtime-id "${RUNTIME_ID}" --region "${AWS_REGION}" \
      --query 'failureReason' --output text 2>/dev/null || echo "unknown")"
    echo "ERROR: Runtime failed — ${REASON}" >&2
    exit 1
  fi
  sleep 15
done

# ---------------------------------------------------------------------------
# Wire CloudWatch log delivery (idempotent)
# ---------------------------------------------------------------------------
echo ""
echo "[5/5] Configuring CloudWatch log delivery ..."

# Resolve RUNTIME_ARN from Terraform state first (authoritative source);
# fall back to describing the runtime via AWS CLI when the Terraform output
# is empty (e.g. runtime was created outside of Terraform).
RUNTIME_ARN="$(resolve_tf_output runtime_arn)"
if [[ -z "${RUNTIME_ARN}" || "${RUNTIME_ARN}" == "None" ]]; then
  echo "  Terraform runtime_arn empty — querying AWS API ..."
  RUNTIME_ARN="$(aws bedrock-agentcore-control get-agent-runtime \
    --agent-runtime-id "${RUNTIME_ID}" \
    --query agentRuntimeArn \
    --output text \
    --region "${AWS_REGION}" 2>/dev/null || echo "")"
fi
if [[ -z "${RUNTIME_ARN}" || "${RUNTIME_ARN}" == "None" ]]; then
  echo "ERROR: Could not resolve RUNTIME_ARN for runtime ID '${RUNTIME_ID}'." >&2
  echo "       Ensure 'terraform apply' has completed or the runtime exists in AWS." >&2
  exit 1
fi
VENDED_LOG_GROUP="/aws/vendedlogs/bedrock-agentcore/runtime/APPLICATION_LOGS/${RUNTIME_ID}"

aws logs create-log-group \
  --log-group-name "${VENDED_LOG_GROUP}" \
  --region "${AWS_REGION}" 2>/dev/null || true

aws logs put-delivery-source \
  --name "${RUNTIME_ID}-source" \
  --resource-arn "${RUNTIME_ARN}" \
  --log-type APPLICATION_LOGS \
  --region "${AWS_REGION}" 2>/dev/null || true

DEST_ARN="$(aws logs put-delivery-destination \
  --name "${RUNTIME_ID}-dest" \
  --delivery-destination-configuration \
    "destinationResourceArn=arn:aws:logs:${AWS_REGION}:${AWS_ACCOUNT_ID}:log-group:${VENDED_LOG_GROUP}" \
  --region "${AWS_REGION}" \
  --query 'deliveryDestination.arn' --output text 2>/dev/null || echo "")"

if [[ -n "${DEST_ARN}" ]]; then
  aws logs create-delivery \
    --delivery-source-name "${RUNTIME_ID}-source" \
    --delivery-destination-arn "${DEST_ARN}" \
    --region "${AWS_REGION}" 2>/dev/null || true
fi

echo "  Log delivery wired. Logs will appear in: ${VENDED_LOG_GROUP}"

echo ""
echo "=== Deploy complete ==="
echo "  Runtime ARN : ${RUNTIME_ARN}"
echo "  Image       : ${FULL_IMAGE}"
echo ""
echo "Next steps:"
echo "  1. Run scripts/smoke_test.sh to verify the deployment"
echo "  2. Fill your user config: terraform -chdir=${TF_DIR} output -raw user_config_yaml"
