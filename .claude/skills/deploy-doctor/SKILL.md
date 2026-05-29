---
name: deploy-doctor
description: Diagnose a failed `scripts/deploy.sh` run for the workshop agent by walking the participant stage-by-stage through tfvars, CodeBuild, ECR, and AgentCore Runtime. Triggers on "my deploy failed", "scripts/deploy.sh broke", "CodeBuild error", "CodeBuild failed", "runtime not ready", "runtime stuck in CREATING", "ECR push denied", "denied: User is not authorized", "deploy stuck at", "image_tag", "PassRole", "botocore[crt]", or any pasted CodeBuild/AgentCore error output. Also triggers when the user pastes a `CLIENT_ERROR` build phase or an AccessDenied / AuthorizationToken error from the deploy log. Do NOT use for Streamlit/CLI local-run issues (use workshop-agent-builder), Terraform state corruption, or teardown failures (use teardown-doctor if present).
---

# Deploy Doctor

This skill drives shell commands (`aws codebuild`, `aws logs`,
`aws ecr`, `aws bedrock-agentcore-control`, `terraform output`) plus
the `aws-knowledge` MCP (`aws___search_documentation`,
`aws___read_documentation`) to diagnose a failed `scripts/deploy.sh`
run and tell the participant the next command to type. The skill
walks the deploy pipeline stage-by-stage; never skip stages.

## The deploy pipeline (stages, in order)

`scripts/deploy.sh` runs nine stages. A failure at stage N means
stages 1..N-1 succeeded. Always identify the failing stage first.

1. Terraform outputs resolved (`ECR_REPO_URL`, `RUNTIME_ID`,
   `CODEBUILD_PROJECT`, `SOURCE_BUCKET`).
2. `IMAGE_TAG` validated (not empty, not `latest`, no `-dirty` suffix
   surprise).
3. Repo zipped and uploaded to the CodeBuild S3 source bucket.
4. CodeBuild build started (`aws codebuild start-build`).
5. CodeBuild build succeeds (build status `SUCCEEDED`).
6. ECR push succeeded (image tag visible in `aws ecr list-images`).
7. AgentCore Runtime updated or created with the new image URI.
8. Runtime reaches `READY` (polled via
   `aws bedrock-agentcore-control get-agent-runtime`).
9. CloudWatch log delivery wired.

## Stage-by-stage diagnosis procedure

Run these in order. Stop at the first failure and emit the fix.

### Stage 1 — Terraform outputs

```bash
terraform -chdir=infra/terraform output
```

If `ECR_REPO_URL`, `CODEBUILD_PROJECT`, or `SOURCE_BUCKET` is empty:
run `terraform apply` in `infra/terraform` first. The participant
likely skipped infra provisioning.

### Stage 2 — IMAGE_TAG sanity

The script computes `IMAGE_TAG` from `git describe --always --dirty`.
A working tree with uncommitted changes produces a `-dirty` suffix.
This is *not* an error, but it confuses participants who can't find
the image later. Ask:

```bash
echo "${IMAGE_TAG:-$(git describe --always --dirty)}"
```

If the tag ends in `-dirty`, tell them: that's expected with
uncommitted changes; either commit or pass `IMAGE_TAG=<value>`
explicitly.

### Stage 3 — Source upload to S3

```bash
aws s3 ls "s3://${SOURCE_BUCKET}/source.zip"
```

If missing: the upload step failed. Likely cause is the participant's
AWS profile lacks `s3:PutObject` on the source bucket, or
`AWS_PROFILE` is unset. Confirm with:

```bash
aws sts get-caller-identity
```

### Stage 4–5 — CodeBuild

Get the most recent build for the project:

```bash
BUILD_ID=$(aws codebuild list-builds-for-project \
  --project-name "${CODEBUILD_PROJECT}" --max-items 1 \
  --query 'ids[0]' --output text)
aws codebuild batch-get-builds --ids "${BUILD_ID}" \
  --query 'builds[0].{status:buildStatus,phase:currentPhase,phases:phases[*].{name:phaseType,status:phaseStatus,context:contexts[*].message}}'
```

Then tail the CloudWatch logs for that build:

```bash
LOG_GROUP=$(aws codebuild batch-get-builds --ids "${BUILD_ID}" \
  --query 'builds[0].logs.groupName' --output text)
LOG_STREAM=$(aws codebuild batch-get-builds --ids "${BUILD_ID}" \
  --query 'builds[0].logs.streamName' --output text)
aws logs filter-log-events --log-group-name "${LOG_GROUP}" \
  --log-stream-names "${LOG_STREAM}" --limit 200 \
  --query 'events[*].message' --output text
```

Match the failure to **Top 5 failure modes** below.

### Stage 6 — ECR image present

```bash
aws ecr list-images --repository-name "$(basename "${ECR_REPO_URL}")" \
  --query 'imageIds[?imageTag==`'"${IMAGE_TAG}"'`]'
```

Empty result = build "succeeded" but push didn't land. Re-check
CodeBuild logs for an `ecr:PutImage` or `ecr:GetAuthorizationToken`
AccessDenied near the end of the build — that's **failure mode #6**,
not the deploying-user's IAM. The denied principal in those messages
is the **CodeBuild service role**, not the participant.

### Stage 7–8 — AgentCore Runtime

```bash
aws bedrock-agentcore-control get-agent-runtime \
  --agent-runtime-id "${RUNTIME_ID}" \
  --query '{status:status,reason:statusReason,image:agentRuntimeArtifact.containerConfiguration.containerUri}'
```

Status meanings:
- `READY` — stage 8 succeeded.
- `CREATING` or `UPDATING` for < 5 min — keep polling, this is normal.
- `CREATING` for > 10 min — see **failure mode #5** below.
- `CREATE_FAILED` / `UPDATE_FAILED` — read `statusReason`. Most
  common cause is the runtime IAM role can't pull the image; see
  **failure mode #1**.

### Stage 9 — Log delivery

```bash
aws logs describe-delivery-sources \
  --query "deliverySources[?contains(resourceArns[0], \`${RUNTIME_ID}\`)]"
```

If empty, the delivery wiring didn't run. Usually harmless — re-run
`scripts/deploy.sh`; the wiring step is idempotent.

## Top failure modes

### 1. IAM `PassRole` missing on the deploying principal

Symptom: CodeBuild succeeded, ECR has the image, but AgentCore
runtime update fails with
`User: arn:aws:iam::...:user/<name> is not authorized to perform: iam:PassRole on resource: <runtime_role_arn>`.

Diagnostic:
```bash
aws iam simulate-principal-policy \
  --policy-source-arn "$(aws sts get-caller-identity --query Arn --output text)" \
  --action-names iam:PassRole \
  --resource-arns "${RUNTIME_ROLE_ARN}"
```

Fix: the participant's per-user IAM policy in
`infra/terraform/users/<user>.tf` needs `iam:PassRole` on the
runtime role ARN. Patch via Terraform — never edit the IAM policy
in the console.

### 2. ECR repository doesn't exist yet

Symptom: deploy log shows
`denied: requested access to the resource is denied` or
`name unknown: The repository with name 'workshop-agent-<user>' does not exist`.

Diagnostic:
```bash
aws ecr describe-repositories --repository-names "$(basename "${ECR_REPO_URL}")"
```

Fix: run `terraform apply` in `infra/terraform`. ECR repo is
provisioned by Terraform, not by `deploy.sh`.

### 3. BuildSpec syntax error

Symptom: CodeBuild fails in the `SUBMITTED` or `PROVISIONING` phase
with `YAML_FILE_ERROR` or `Phase context: Decoded buildspec ... failed`.

Diagnostic: read `buildspec.yml` at the repo root. The participant
may have hand-edited it.

Fix: restore from git: `git checkout origin/main -- buildspec.yml`
(or whatever the workshop's base branch is). Don't try to patch
YAML in place — too easy to introduce another error.

### 4. Region mismatch

Symptom: `AWS_REGION=us-east-1` in the script but the participant's
terraform state is in another region. Errors like
`Could not connect to the endpoint URL` or
`ResourceNotFoundException` on a resource that clearly exists in
the console.

Diagnostic:
```bash
terraform -chdir=infra/terraform output -raw aws_region
echo "${AWS_REGION:-us-east-1}"
```

Fix: export `AWS_REGION` to match terraform's region before
re-running `scripts/deploy.sh`.

### 5. Runtime stuck in `CREATING` > 10 minutes

Symptom: stage 8 polling never returns `READY`.

Diagnostic:
```bash
aws bedrock-agentcore-control get-agent-runtime \
  --agent-runtime-id "${RUNTIME_ID}" \
  --query '{status:status,reason:statusReason}'
```

Common `statusReason` values:
- `Image pull failed` — image is not in ECR, or the runtime role
  lacks `ecr:BatchGetImage`. Re-check stage 6.
- `Container failed health check` — the container started but the
  agent runtime entrypoint exited. Check the agent's own logs:
  ```bash
  aws logs tail "/aws/bedrock-agentcore/runtimes/${RUNTIME_ID}" --since 15m
  ```

Fix path: if image pull failed, redeploy after fixing IAM. If
health check failed, the bug is in the agent code, not infra —
hand off to `workshop-agent-builder`.

### 6. CodeBuild service role can't auth to ECR

Symptom: CodeBuild build fails fast (typically 30–60 s, in the
`PRE_BUILD` or `BUILD` phase) with `CLIENT_ERROR`. The CloudWatch
log line is:
`denied: User: arn:aws:sts::...:assumed-role/<codebuild-role>/AWSCodeBuild-... is not authorized to perform: ecr:GetAuthorizationToken`
or `ecr:BatchCheckLayerAvailability` / `ecr:PutImage`.

Critical distinction from #1: the denied principal is the
**CodeBuild service role** (`assumed-role/...AWSCodeBuild...`), not
the participant's user. Patching the user's policy will not help.

Diagnostic:
```bash
aws codebuild batch-get-projects --names "${CODEBUILD_PROJECT}" \
  --query 'projects[0].serviceRole'
# then inspect attached policies:
ROLE_NAME=$(aws codebuild batch-get-projects --names "${CODEBUILD_PROJECT}" \
  --query 'projects[0].serviceRole' --output text | awk -F/ '{print $NF}')
aws iam list-attached-role-policies --role-name "${ROLE_NAME}"
aws iam list-role-policies --role-name "${ROLE_NAME}"
```

Fix: the CodeBuild service role needs `ecr:GetAuthorizationToken`
(resource `*`) plus `ecr:BatchCheckLayerAvailability`, `ecr:PutImage`,
`ecr:InitiateLayerUpload`, `ecr:UploadLayerPart`, and
`ecr:CompleteLayerUpload` on the workshop ECR repo ARN. This policy
is defined in `infra/terraform/codebuild.tf` (or equivalent
`codebuild_role` resource). Patch via Terraform and re-apply —
never edit the inline policy in the IAM console.

## Known gotchas (verified in prior workshop runs)

- **`botocore[crt]` missing.** Earlier deploys failed because
  `pyproject.toml` didn't pin the `crt` extra. If you see
  `ImportError: cannot import name 'awscrt'` in CodeBuild logs,
  add `botocore[crt]` to dependencies. (Already fixed on `main`,
  but participant forks may lag.)
- **`aws sso login` corrupts `~/.aws/config`.** Some SSO flows
  append a stray `login_session =` line that breaks subsequent
  `aws` calls with `Unknown config variable`. If `aws sts
  get-caller-identity` fails with that message, open
  `~/.aws/config` and remove the orphan line. Do not run
  `aws configure` to "fix" it — that overwrites the profile.
- **`-dirty` image tag confusion.** `git describe --dirty` adds
  `-dirty` to the tag when the worktree has uncommitted changes.
  The image deploys correctly, but participants who search ECR for
  `1a2b3c4` can't find `1a2b3c4-dirty`. Pre-empt by surfacing the
  computed tag early in the chat.

## What NOT to touch without explicit user OK

- **Terraform state** (`infra/terraform/terraform.tfstate*`) — never
  `mv`, `rm`, or `terraform state rm` without the user typing yes.
- **IAM trust policies** on the runtime role or CodeBuild role —
  patch via Terraform, never `aws iam update-assume-role-policy`.
- **`buildspec.yml`** — only restore from git, never freehand-edit.
- **`~/.aws/credentials`** — read, never write.

If the diagnosis points to one of these, stop and surface the
proposed change to the participant for approval before running it.

## Output shape

Always answer in this shape, even for one-line fixes:

```markdown
**Failing stage:** <1..9, and a one-line name>
**Likely cause:** <one sentence, naming the failure mode if it matches one of the Top 5>
**Next command:**
\`\`\`bash
<the single command the participant should run next>
\`\`\`
**Why:** <one sentence>
```

If the skill body doesn't cover the symptom, say so explicitly:
*"This isn't in the deploy-doctor playbook. Falling back to
`aws-knowledge` MCP search for `<error string>`."* Then call
`aws___search_documentation` with the exact error string.
