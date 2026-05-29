---
name: teardown-doctor
description: Diagnoses and manually cleans up AWS resources that `scripts/teardown.sh` leaves behind after a workshop participant tears down their environment. Triggers on "teardown didn't fully clean", "orphan AWS resources", "awsworkshop_*-source delivery", "CloudWatch log group left behind", "my AWS bill has leftover from workshop", "leftover delivery destination", "agentcore log group still there". Also triggers when the user ran `scripts/teardown.sh --yes`, Terraform reported success, but they suspect cost is still accruing or want to verify nothing is orphaned. Do NOT use for diagnosing a failed `terraform destroy` (use `deploy-doctor` patterns for state/lock issues) or for first-time deploy failures.
---

# Teardown Doctor

This skill drives the **AWS CLI** (`aws logs`, `aws ecr`, `aws s3`, `aws iam`)
to find and delete CloudWatch Logs delivery-chain resources and other
per-user leftovers that `scripts/teardown.sh` fails to clean up.

## Root cause

`scripts/teardown.sh:44` reads:

```bash
RUNTIME_ID="$(resolve_tf_output runtime_id)"
```

The Terraform module never wires a `runtime_id` output, so this returns
the empty string. The guarded block at `scripts/teardown.sh:51-73` then
sees `RUNTIME_ID=""` and skips the entire CloudWatch Logs cleanup
(`delete-delivery`, `delete-delivery-source`, `delete-delivery-destination`,
`delete-log-group`). Terraform destroy then succeeds for everything it
*does* own, and the user is told teardown is complete — but five AWS
resources remain.

A second bug at `scripts/teardown.sh:55-57` would bite even if the ID
*were* populated: it calls `delete-delivery --id "${RUNTIME_ID}-source"`,
but a Delivery `id` is an AWS-generated opaque string (e.g.
`KzJwjuYBEYS7PAvg`), not `<runtime-id>-source`. The `-source` suffix
belongs to the Delivery *Source* name, not the Delivery id. You must
look up the real id via `describe-deliveries` first.

## The 5 leftover resources per leak

For a participant with `USER=<user>` and a runtime whose AgentCore name
suffix is `<runtime-suffix>` (the random tail AWS appends, e.g.
`a1b2c3d4`):

1. **Delivery** — opaque AWS-generated id (e.g. `KzJwjuYBEYS7PAvg`).
2. **Delivery Source** — `awsworkshop_<user>-<runtime-suffix>-source`.
3. **Delivery Destination** — `awsworkshop_<user>-<runtime-suffix>-dest`.
4. **Runtime log group** — `/aws/bedrock-agentcore/runtimes/awsworkshop_<user>-<runtime-suffix>-DEFAULT`.
5. **CodeBuild log group** — `/aws/codebuild/awsworkshop-<user>-build`.

## Cleanup procedure

Set these once. `USER` is the workshop participant id; `REGION` is the
deploy region (default `us-east-1`).

```bash
USER=<user>
REGION=us-east-1
```

### Step 1 — Find the Delivery id

Delivery ids are opaque, so you must look them up by the source name
substring (works even if you don't know the `<runtime-suffix>`):

```bash
aws logs describe-deliveries \
  --region "${REGION}" \
  --query "deliveries[?contains(deliverySourceName,'awsworkshop_${USER}')].{id:id,source:deliverySourceName}" \
  --output table
```

Capture the `id` value(s). There is normally exactly one. If multiple,
delete each in turn.

### Step 2 — Delete in dependency order

The chain is **Delivery → Delivery Source → Delivery Destination → Log Groups**.
Deliveries pin their source/destination, so they must go first.

```bash
# 2a. Delete the Delivery (uses the opaque id from Step 1)
DELIVERY_ID=<paste id from step 1>
aws logs delete-delivery \
  --id "${DELIVERY_ID}" \
  --region "${REGION}"

# 2b. Look up exact source/destination names (suffix is unknown)
SOURCE_NAME=$(aws logs describe-delivery-sources \
  --region "${REGION}" \
  --query "deliverySources[?contains(name,'awsworkshop_${USER}')].name | [0]" \
  --output text)
DEST_NAME=$(aws logs describe-delivery-destinations \
  --region "${REGION}" \
  --query "deliveryDestinations[?contains(name,'awsworkshop_${USER}')].name | [0]" \
  --output text)
echo "source=${SOURCE_NAME} dest=${DEST_NAME}"

# 2c. Delete the Delivery Source
aws logs delete-delivery-source \
  --name "${SOURCE_NAME}" \
  --region "${REGION}"

# 2d. Delete the Delivery Destination
aws logs delete-delivery-destination \
  --name "${DEST_NAME}" \
  --region "${REGION}"

# 2e. Delete the two log groups
RUNTIME_LG="/aws/bedrock-agentcore/runtimes/${SOURCE_NAME%-source}-DEFAULT"
CODEBUILD_LG="/aws/codebuild/awsworkshop-${USER}-build"
for lg in "${RUNTIME_LG}" "${CODEBUILD_LG}"; do
  aws logs delete-log-group \
    --log-group-name "${lg}" \
    --region "${REGION}"
done
```

Note: `${SOURCE_NAME%-source}` strips the trailing `-source` to recover
`awsworkshop_<user>-<runtime-suffix>`, which is the prefix of the
runtime log group.

### Step 3 — Verify everything is gone

Re-run the four discovery queries; each must return empty.

```bash
aws logs describe-deliveries --region "${REGION}" \
  --query "deliveries[?contains(deliverySourceName,'awsworkshop_${USER}')]"
aws logs describe-delivery-sources --region "${REGION}" \
  --query "deliverySources[?contains(name,'awsworkshop_${USER}')]"
aws logs describe-delivery-destinations --region "${REGION}" \
  --query "deliveryDestinations[?contains(name,'awsworkshop_${USER}')]"
aws logs describe-log-groups --region "${REGION}" \
  --log-group-name-prefix "/aws/bedrock-agentcore/runtimes/awsworkshop_${USER}"
aws logs describe-log-groups --region "${REGION}" \
  --log-group-name-prefix "/aws/codebuild/awsworkshop-${USER}"
```

All five must return `[]`. If any non-empty result, repeat Step 2 for
the matching item.

## Other potential leftovers (rare)

Pattern-match on `awsworkshop[_-]<user>[_-]` across these services. They
are normally Terraform-managed and destroyed cleanly, but check if the
state file was lost or a prior `destroy` was interrupted:

```bash
# ECR images (the runtime container image)
aws ecr describe-repositories --region "${REGION}" \
  --query "repositories[?contains(repositoryName,'awsworkshop-${USER}') || contains(repositoryName,'awsworkshop_${USER}')].repositoryName"

# S3 source bucket used by CodeBuild
aws s3api list-buckets \
  --query "Buckets[?contains(Name,'awsworkshop-${USER}') || contains(Name,'awsworkshop_${USER}')].Name"

# IAM roles (runtime exec role, CodeBuild role)
aws iam list-roles \
  --query "Roles[?contains(RoleName,'awsworkshop-${USER}') || contains(RoleName,'awsworkshop_${USER}')].RoleName"
```

Delete with `aws ecr delete-repository --force`, `aws s3 rb --force`,
and `aws iam delete-role` (after detaching policies and deleting inline
policies). Always identify the owner before deleting — these queries
match any string containing the user id.

## Common pitfalls

- **Deleting the Delivery Source before the Delivery** — fails with
  `ConflictException`. Always Delivery first.
- **Using `<runtime-suffix>-source` as the Delivery id** — that's the
  Source name, not the Delivery id. Look up the opaque id first.
- **Trusting a `delete-log-group` 200 as proof of cleanup** — log groups
  can be auto-recreated by AgentCore if the runtime still exists. Verify
  the runtime is gone (`aws bedrock-agentcore-control list-agent-runtimes`)
  before deleting log groups.
- **Hard-coding `us-east-1`** — if the participant deployed elsewhere,
  re-export `REGION` first or every command silently no-ops.
