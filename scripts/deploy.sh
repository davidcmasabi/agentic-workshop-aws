#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# deploy.sh — build the agent container via CodeBuild, push to ECR, refresh runtime
# ---------------------------------------------------------------------------
# Usage:
#   cd <repo-root>
#   AWS_PROFILE=<profile> scripts/deploy.sh
#
# Prerequisites: aws-cli, terraform, uv — NO local Docker daemon required.
# The container image is built on AWS CodeBuild (native ARM64) and pushed
# directly to ECR from the CodeBuild environment.
#
# Environment variables (all optional — sane defaults via `terraform output`):
#   AWS_REGION           — defaults to us-east-1
#   ECR_REPO_URL         — auto-resolved from terraform output
#   RUNTIME_ID           — auto-resolved from terraform output
#   IMAGE_TAG            — defaults to git short SHA; set explicitly to override
#   TF_DIR               — path to infra/terraform (default: infra/terraform)
#
# New CodeBuild workflow (replaces local `docker build` + `docker push`):
#   1. Resolve terraform outputs (ECR URL, runtime ID, CodeBuild project, S3 bucket)
#   2. Validate IMAGE_TAG — must not be "latest" or empty
#   3. Zip the repo root (honouring .dockerignore-style excludes)
#   4. Upload source.zip to the S3 source bucket as "source.zip"
#   5. Start a CodeBuild build with IMAGE_REPO_NAME + IMAGE_TAG env-var overrides
#   6. Poll build status every 15 s; tail logs and exit 1 on failure
#   7. Update AgentCore Runtime to use the new image tag (or create it)
#   8. Wait for the runtime to reach READY state
#   9. Wire CloudWatch log delivery (idempotent)
# ---------------------------------------------------------------------------

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
TF_DIR="${TF_DIR:-${REPO_ROOT}/infra/terraform}"

AWS_REGION="${AWS_REGION:-us-east-1}"

# Make every external command (aws-cli v2, terraform) non-interactive — no
# pager, no colour, no "do you mean...?" tips. Workshop participants should
# never have to press Enter to page through output.
export AWS_PAGER=""
export NO_COLOR="${NO_COLOR:-1}"
export TF_IN_AUTOMATION="1"

# ---------------------------------------------------------------------------
# Helper: read a single terraform output value
# ---------------------------------------------------------------------------
resolve_tf_output() {
  local key="$1"
  terraform -chdir="${TF_DIR}" output -raw "${key}" 2>/dev/null || echo ""
}

echo "=== Workshop Agent Deploy (CodeBuild path — no local Docker required) ==="
echo "Resolving Terraform outputs from ${TF_DIR} ..."

ECR_REPO_URL="${ECR_REPO_URL:-$(resolve_tf_output ecr_repository_url)}"
RUNTIME_ID="${RUNTIME_ID:-$(resolve_tf_output runtime_id)}"
LOG_GROUP_NAME="${LOG_GROUP_NAME:-$(resolve_tf_output log_group_name)}"
RUNTIME_ROLE_ARN="${RUNTIME_ROLE_ARN:-$(resolve_tf_output runtime_role_arn)}"
CODEBUILD_PROJECT="${CODEBUILD_PROJECT:-$(resolve_tf_output codebuild_project_name)}"
SOURCE_BUCKET="${SOURCE_BUCKET:-$(resolve_tf_output codebuild_source_bucket)}"

if [[ -z "${ECR_REPO_URL}" ]]; then
  echo "ERROR: ECR_REPO_URL is empty. Run 'terraform apply' in ${TF_DIR} first." >&2
  exit 1
fi

if [[ -z "${CODEBUILD_PROJECT}" ]]; then
  echo "ERROR: CODEBUILD_PROJECT is empty. Run 'terraform apply' in ${TF_DIR} first." >&2
  exit 1
fi

if [[ -z "${SOURCE_BUCKET}" ]]; then
  echo "ERROR: SOURCE_BUCKET is empty. Run 'terraform apply' in ${TF_DIR} first." >&2
  exit 1
fi

echo "  ECR_REPO_URL      : ${ECR_REPO_URL}"
echo "  RUNTIME_ID        : ${RUNTIME_ID:-<not yet created>}"
echo "  LOG_GROUP_NAME    : ${LOG_GROUP_NAME}"
echo "  CODEBUILD_PROJECT : ${CODEBUILD_PROJECT}"
echo "  SOURCE_BUCKET     : ${SOURCE_BUCKET}"

# ---------------------------------------------------------------------------
# Determine image tag (git SHA or timestamp fallback)
# ---------------------------------------------------------------------------
determine_image_tag() {
  if git -C "${REPO_ROOT}" rev-parse --short HEAD >/dev/null 2>&1; then
    local sha
    sha="$(git -C "${REPO_ROOT}" rev-parse --short HEAD)"
    git -C "${REPO_ROOT}" diff --quiet HEAD 2>/dev/null || sha="${sha}-dirty"
    echo "${sha}"
  else
    date -u +%Y%m%d-%H%M%S
  fi
}

if [[ -z "${IMAGE_TAG:-}" ]]; then
  IMAGE_TAG="$(determine_image_tag)"
fi

if [[ "${IMAGE_TAG}" == "latest" ]]; then
  echo "ERROR: IMAGE_TAG=latest is not allowed. Use a deterministic tag (git SHA or timestamp)." >&2
  exit 1
fi

echo "  IMAGE_TAG         : ${IMAGE_TAG}"

# ---------------------------------------------------------------------------
# Resolve AWS account ID (needed for ECR registry root)
# ---------------------------------------------------------------------------
AWS_ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"

# ---------------------------------------------------------------------------
# [1/5] Package build context and upload to S3
# ---------------------------------------------------------------------------
# Exclude patterns mirror .dockerignore plus build/dev artefacts that must
# not be shipped to CodeBuild. Using Python's zipfile avoids any dependency
# on the `zip` binary (not available on all macOS/Linux setups).
# ---------------------------------------------------------------------------
echo ""
echo "[1/5] Packaging build context ..."

WORK_DIR="$(mktemp -d)"
SOURCE_ZIP="${WORK_DIR}/source.zip"

package_source() {
  local zip_path="$1"
  local repo_root="$2"

  python3 - <<PYEOF
import zipfile, pathlib, sys

EXCLUDE_DIRS = {
    ".git", ".venv", ".terraform", "__pycache__",
    ".ruff_cache", ".mypy_cache", ".pytest_cache", "node_modules",
}
EXCLUDE_TOP_DIRS = {
    "tests", "claude_docs", "evals",
}
EXCLUDE_SUFFIXES = {".pyc", ".pyo"}
EXCLUDE_FILES = {".env"}

added = 0
repo = pathlib.Path("${repo_root}")
zip_path = "${zip_path}"

with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
    for p in sorted(repo.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(repo)
        parts = rel.parts
        # Skip excluded directory names at any level
        if any(part in EXCLUDE_DIRS for part in parts[:-1]):
            continue
        # Skip excluded top-level directories
        if parts[0] in EXCLUDE_TOP_DIRS:
            continue
        # Skip excluded file names and suffixes
        if p.name in EXCLUDE_FILES or p.suffix in EXCLUDE_SUFFIXES:
            continue
        # Skip the zip file itself if it somehow lands in the repo root
        if str(rel) == "source.zip":
            continue
        zf.write(p, rel)
        added += 1

print(f"Packaged {added} files into ${zip_path}")
PYEOF
}

package_source "${SOURCE_ZIP}" "${REPO_ROOT}"

echo "  Uploading source.zip to s3://${SOURCE_BUCKET}/source.zip ..."
aws s3 cp "${SOURCE_ZIP}" "s3://${SOURCE_BUCKET}/source.zip" \
  --region "${AWS_REGION}"

rm -rf "${WORK_DIR}"
echo "  Upload complete."

# ---------------------------------------------------------------------------
# [2/5] Trigger CodeBuild and wait for completion
# ---------------------------------------------------------------------------
# Pass IMAGE_REPO_NAME and IMAGE_TAG as environment-variable overrides so each
# deploy run can carry its own deterministic tag without modifying the project.
# ---------------------------------------------------------------------------
echo ""
echo "[2/5] Starting CodeBuild project: ${CODEBUILD_PROJECT} ..."

BUILD_ID="$(aws codebuild start-build \
  --project-name "${CODEBUILD_PROJECT}" \
  --environment-variables-override \
    "[{\"name\":\"IMAGE_REPO_NAME\",\"value\":\"${ECR_REPO_URL}\",\"type\":\"PLAINTEXT\"},{\"name\":\"IMAGE_TAG\",\"value\":\"${IMAGE_TAG}\",\"type\":\"PLAINTEXT\"}]" \
  --region "${AWS_REGION}" \
  --query 'build.id' --output text)"

echo "  Build ID: ${BUILD_ID}"
echo "  Polling every 15 s for build completion ..."

wait_for_codebuild() {
  local build_id="$1"
  local max_polls=80  # 80 * 15 s = 20 min max

  i=1; while [ "$i" -le "${max_polls}" ]; do
    local status
    status="$(aws codebuild batch-get-builds \
      --ids "${build_id}" \
      --region "${AWS_REGION}" \
      --query 'builds[0].buildStatus' --output text)"

    echo "  [${i}/${max_polls}] Build status: ${status}"

    case "${status}" in
      SUCCEEDED)
        echo "  Build SUCCEEDED."
        return 0
        ;;
      FAILED|FAULT|STOPPED|TIMED_OUT)
        echo "ERROR: CodeBuild build ${build_id} ended with status ${status}." >&2
        tail_codebuild_logs "${build_id}"
        return 1
        ;;
    esac

    sleep 15
    i=$((i + 1))
  done

  echo "ERROR: CodeBuild build ${build_id} did not complete within the polling window." >&2
  return 1
}

tail_codebuild_logs() {
  local build_id="$1"
  echo ""
  echo "--- CodeBuild log tail (last 50 lines) ---"

  local log_group log_stream
  log_group="$(aws codebuild batch-get-builds \
    --ids "${build_id}" \
    --region "${AWS_REGION}" \
    --query 'builds[0].logs.groupName' --output text 2>/dev/null || echo "")"
  log_stream="$(aws codebuild batch-get-builds \
    --ids "${build_id}" \
    --region "${AWS_REGION}" \
    --query 'builds[0].logs.streamName' --output text 2>/dev/null || echo "")"

  if [[ -n "${log_group}" && "${log_group}" != "None" && \
        -n "${log_stream}" && "${log_stream}" != "None" ]]; then
    aws logs get-log-events \
      --log-group-name "${log_group}" \
      --log-stream-name "${log_stream}" \
      --region "${AWS_REGION}" \
      --limit 50 \
      --query 'events[*].message' --output text 2>/dev/null || true
  else
    echo "  (Could not resolve log group/stream for build ${build_id})"
  fi

  echo "--- end of CodeBuild log tail ---"
  echo ""
}

wait_for_codebuild "${BUILD_ID}"

FULL_IMAGE="${ECR_REPO_URL}:${IMAGE_TAG}"
echo "  Image available: ${FULL_IMAGE}"

# ---------------------------------------------------------------------------
# [3/5] Update or create the AgentCore Runtime
# ---------------------------------------------------------------------------
echo ""
echo "[3/5] Updating AgentCore Runtime ..."

if [[ -z "${RUNTIME_ID}" || "${RUNTIME_ID}" == "PLACEHOLDER" ]]; then
  echo "  No runtime ID found. Creating via Terraform ..."
  terraform -chdir="${TF_DIR}" apply \
    -input=false -auto-approve -no-color \
    -var "image_tag=${IMAGE_TAG}" \
    -var "create_runtime=true"
  RUNTIME_ID="$(resolve_tf_output runtime_id)"
  echo "  Created runtime: ${RUNTIME_ID}"
else
  echo "  Updating runtime ${RUNTIME_ID} to image tag ${IMAGE_TAG} ..."
  aws bedrock-agentcore-control update-agent-runtime \
    --agent-runtime-id "${RUNTIME_ID}" \
    --role-arn "${RUNTIME_ROLE_ARN}" \
    --network-configuration '{"networkMode":"PUBLIC"}' \
    --agent-runtime-artifact \
      "{\"containerConfiguration\":{\"containerUri\":\"${FULL_IMAGE}\"}}" \
    --region "${AWS_REGION}"

  # Reconcile Terraform state so the next `terraform plan` is clean.
  terraform -chdir="${TF_DIR}" apply \
    -input=false -auto-approve -no-color \
    -var "image_tag=${IMAGE_TAG}" \
    -var "create_runtime=true" \
    -target=aws_bedrockagentcore_agent_runtime.this
fi

# ---------------------------------------------------------------------------
# [4/5] Wait for READY
# ---------------------------------------------------------------------------
echo ""
echo "  Waiting for runtime to reach READY ..."
i=1; while [ "$i" -le 30 ]; do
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
  i=$((i + 1))
done

# ---------------------------------------------------------------------------
# [5/5] Wire CloudWatch log delivery (idempotent)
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
echo "  2. Refresh your user config with the new runtime_arn:"
echo "     uv run python scripts/bootstrap_user.py <your-name> --skip-apply"
