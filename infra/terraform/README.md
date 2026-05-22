# Per-User Workshop Infrastructure

One `terraform apply` command provisions a fully isolated AWS environment for each workshop participant.

## What gets created

| Resource | Name pattern | Purpose |
|---|---|---|
| ECR Repository | `awsworkshop-<you>` | Stores your agent container image |
| AgentCore Memory | `awsworkshop_<you>` | Short-term memory for the agent (underscores — no hyphens) |
| Bedrock Guardrail | `awsworkshop-<you>-guardrail` | Content policy driven by `configs/guardrails/guardrail.yaml` |
| IAM Role (runtime) | `awsworkshop-<you>-runtime-role` | Execution role for the AgentCore Runtime |
| IAM Role (memory) | `awsworkshop-<you>-memory-role` | Allows async memory strategy extraction |
| IAM Role (codebuild) | `awsworkshop-<you>-codebuild-role` | For `scripts/deploy.sh` image builds |
| CloudWatch Log Group | `/aws/bedrock-agentcore/awsworkshop-<you>` | Application logs destination |
| AgentCore Runtime | `awsworkshop_<you>` | Container runtime for your agent (created after image push) |
| Route53 Record | `<you>.agents.<zone>` | Per-user DNS (only when `hosted_zone_id` is set) |

## Prerequisites

1. AWS CLI configured with credentials that have permission to create the resources above.
2. Terraform 1.9 or later (`terraform -version`).
3. Docker (for `scripts/deploy.sh`).
4. Bedrock model access enabled in your AWS region (Console > Bedrock > Model access).

## The one command

```bash
cd infra/terraform
terraform init
terraform apply -var user_name=your-name
```

Replace `your-name` with your workshop username (lowercase letters, digits, hyphens, up to 20 chars).

On the first apply the container image does not exist yet, so the Runtime is skipped automatically (`image_tag` is still `PLACEHOLDER`). The ECR repo, IAM roles, Memory, and Guardrail are created. After `scripts/deploy.sh` pushes an image, re-apply with `-var image_tag=<tag>` to create the Runtime.

## Two-phase deployment

Phase 1 — provision supporting infrastructure:

```bash
terraform apply -var user_name=your-name
```

Phase 2 — build and push the container, then create the Runtime:

```bash
scripts/deploy.sh   # builds image, pushes to ECR, creates/updates runtime
```

Or manually:

```bash
terraform apply -var user_name=your-name -var image_tag=abc1234 -var create_runtime=true
```

## Read outputs into .env

After `terraform apply`:

```bash
terraform output -raw env_export
```

Copy the printed block into your `.env` file at the repo root.

## Teardown

```bash
scripts/teardown.sh --yes
```

Or manually:

```bash
terraform destroy -var user_name=your-name
```

## Changing the guardrail policy

Edit `configs/guardrails/guardrail.yaml`, then re-apply:

```bash
terraform apply -var user_name=your-name
```

Terraform reads the YAML at apply time, so the guardrail in AWS always reflects the file.

## Variables reference

| Variable | Default | Description |
|---|---|---|
| `user_name` | required | Your workshop username |
| `aws_region` | `us-east-1` | AWS region |
| `hosted_zone_id` | `""` | Route53 zone ID for DNS (optional) |
| `model_id` | Claude Haiku 4.5 | Bedrock model injected into the runtime |
| `image_tag` | `PLACEHOLDER` | ECR image tag (set after first build) |
| `create_runtime` | `true` | Set false to skip Runtime creation |
| `event_expiry_days` | `30` | Memory event expiry (7-365) |
| `log_retention_days` | `14` | CloudWatch log retention |
| `environment` | `workshop` | Environment tag |
| `owner` | `opsfleet` | Owner tag |
