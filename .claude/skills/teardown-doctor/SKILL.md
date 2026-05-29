---
name: teardown-doctor
description: Helps a workshop participant finish cleaning up after `scripts/teardown.sh` — typically a single CodeBuild CloudWatch log group that Terraform does not own. Triggers on "teardown didn't fully clean", "scripts/teardown.sh leftover", "awsworkshop-<user>-build log group", "/aws/codebuild/awsworkshop", "CloudWatch log group left behind", "my AWS bill has leftover from workshop", "agentcore log group still there", "delivery destination still exists". Also triggers when the user ran `scripts/teardown.sh --yes`, Terraform reported success, but they want to verify nothing is still costing money. Do NOT use for diagnosing a failed `terraform destroy` (use `deploy-doctor` patterns for state/lock issues) or for first-time deploy failures.
---

# Teardown Doctor

This skill drives the **AWS CLI** (`aws logs`, `aws ecr`, `aws s3`, `aws iam`)
to find and delete the per-user CloudWatch resources that `scripts/teardown.sh`
does not remove. On current `main`, the typical leak is **one** CodeBuild log
group. Rare environments can leak up to **five** resources in the CloudWatch
Logs delivery chain — handled in the secondary section below.

## Typical case — 1 CodeBuild log group

After a normal `scripts/teardown.sh --yes`, Terraform cleans the AgentCore
runtime, the runtime log group, and the log-delivery chain (Delivery,
Delivery Source, Delivery Destination). The one resource it does **not**
own is the CodeBuild project's CloudWatch log group, because CodeBuild
auto-creates it on first build outside Terraform's view.

### Name pattern

```
/aws/codebuild/awsworkshop-<user>-build
```

Where `<user>` is the workshop participant id (the same one in
`configs/users/<user>.yaml`).

### Cleanup

```bash
USER=<user>             # e.g. myname
REGION=us-east-1        # whatever region you deployed to

aws logs delete-log-group \
  --log-group-name "/aws/codebuild/awsworkshop-${USER}-build" \
  --region "${REGION}"
```

### Verify

```bash
aws logs describe-log-groups \
  --region "${REGION}" \
  --log-group-name-prefix "/aws/codebuild/awsworkshop-${USER}" \
  --query "logGroups[].logGroupName"
```

Must return `[]`. If it does, you are done — cost stops accruing for this
participant.

### Cost note

A single empty log group is essentially $0 — CloudWatch Logs bills on
ingest and storage, both of which are zero once the source CodeBuild
project is gone. Removing it is hygiene, not urgent cost control.

## If you also see delivery-chain leftovers (rare)

Three end-to-end personas on current `main` (ws-e2e-saas, ws-e2e-fin,
ws-e2e-dev) each leaked only the single CodeBuild log group above. Earlier
runs (ws-hitl2, ws-mcp3) leaked the full five-resource delivery chain.
If your environment leaks more than the CodeBuild log group — please note
which resources in your friction log; Terraform version, AWS region, and
partial/interrupted deploys may affect the leak set.

The full possible leak set, for a participant with id `<user>` and a
runtime whose AgentCore name suffix is `<runtime-suffix>`:

1. **Delivery** — opaque AWS-generated id (e.g. `KzJwjuYBEYS7PAvg`).
2. **Delivery Source** — `awsworkshop_<user>-<runtime-suffix>-source`.
3. **Delivery Destination** — `awsworkshop_<user>-<runtime-suffix>-dest`.
4. **Runtime log group** — `/aws/bedrock-agentcore/runtimes/awsworkshop_<user>-<runtime-suffix>-DEFAULT`.
5. **CodeBuild log group** — already handled above.

### Discover what's actually there

```bash
USER=<user>
REGION=us-east-1

aws logs describe-deliveries --region "${REGION}" \
  --query "deliveries[?contains(deliverySourceName,'awsworkshop_${USER}')].{id:id,source:deliverySourceName}" \
  --output table
aws logs describe-delivery-sources --region "${REGION}" \
  --query "deliverySources[?contains(name,'awsworkshop_${USER}')].name"
aws logs describe-delivery-destinations --region "${REGION}" \
  --query "deliveryDestinations[?contains(name,'awsworkshop_${USER}')].name"
aws logs describe-log-groups --region "${REGION}" \
  --log-group-name-prefix "/aws/bedrock-agentcore/runtimes/awsworkshop_${USER}" \
  --query "logGroups[].logGroupName"
```

### Delete in dependency order

The chain is **Delivery → Delivery Source → Delivery Destination → Runtime Log Group**.
Deliveries pin their source/destination, so they must go first.

```bash
# 1. Delete the Delivery (uses the opaque id from discovery)
DELIVERY_ID=<paste id>
aws logs delete-delivery --id "${DELIVERY_ID}" --region "${REGION}"

# 2. Resolve source/destination names
SOURCE_NAME=$(aws logs describe-delivery-sources --region "${REGION}" \
  --query "deliverySources[?contains(name,'awsworkshop_${USER}')].name | [0]" \
  --output text)
DEST_NAME=$(aws logs describe-delivery-destinations --region "${REGION}" \
  --query "deliveryDestinations[?contains(name,'awsworkshop_${USER}')].name | [0]" \
  --output text)

# 3. Delete source, destination, then runtime log group
aws logs delete-delivery-source --name "${SOURCE_NAME}" --region "${REGION}"
aws logs delete-delivery-destination --name "${DEST_NAME}" --region "${REGION}"
aws logs delete-log-group \
  --log-group-name "/aws/bedrock-agentcore/runtimes/${SOURCE_NAME%-source}-DEFAULT" \
  --region "${REGION}"
```

Re-run the discovery queries; each must return `[]`.

## Root cause (for the rare delivery-chain leak)

`scripts/teardown.sh:44` reads:

```bash
RUNTIME_ID="$(resolve_tf_output runtime_id)"
```

The Terraform module does not always emit a `runtime_id` output, so this
can return the empty string. The guarded block at `scripts/teardown.sh:51-73`
then sees `RUNTIME_ID=""` and skips the entire CloudWatch Logs cleanup
(`delete-delivery`, `delete-delivery-source`, `delete-delivery-destination`,
`delete-log-group`). On current `main` the AgentCore runtime destroy
cascades the delivery cleanup, so this is usually invisible — but if the
cascade does not fire, the five resources above remain.

A second bug at `scripts/teardown.sh:55-57` would bite even if the ID
*were* populated: it calls `delete-delivery --id "${RUNTIME_ID}-source"`,
but a Delivery `id` is an AWS-generated opaque string (e.g.
`KzJwjuYBEYS7PAvg`), not `<runtime-id>-source`. The `-source` suffix
belongs to the Delivery *Source* name, not the Delivery id. You must
look up the real id via `describe-deliveries` first.

## Other potential leftovers (very rare)

Normally Terraform-managed and destroyed cleanly. Check only if the state
file was lost or a prior `destroy` was interrupted:

```bash
aws ecr describe-repositories --region "${REGION}" \
  --query "repositories[?contains(repositoryName,'awsworkshop-${USER}') || contains(repositoryName,'awsworkshop_${USER}')].repositoryName"

aws s3api list-buckets \
  --query "Buckets[?contains(Name,'awsworkshop-${USER}') || contains(Name,'awsworkshop_${USER}')].Name"

aws iam list-roles \
  --query "Roles[?contains(RoleName,'awsworkshop-${USER}') || contains(RoleName,'awsworkshop_${USER}')].RoleName"
```

Delete with `aws ecr delete-repository --force`, `aws s3 rb --force`, and
`aws iam delete-role` (after detaching policies and deleting inline ones).
Always identify the owner before deleting — these queries match any
string containing the user id.

## Common pitfalls

- **Hard-coding `us-east-1`** — if the participant deployed elsewhere,
  re-export `REGION` first or every command silently no-ops.
- **Deleting the Delivery Source before the Delivery** — fails with
  `ConflictException`. Always Delivery first.
- **Using `<runtime-suffix>-source` as the Delivery id** — that's the
  Source name, not the Delivery id. Look up the opaque id first.
- **Trusting a `delete-log-group` 200 as proof of cleanup** — log groups
  can be auto-recreated by AgentCore if the runtime still exists. Verify
  the runtime is gone (`aws bedrock-agentcore-control list-agent-runtimes`)
  before deleting runtime log groups.
