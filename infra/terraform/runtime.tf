# ---------------------------------------------------------------------------
# ECR Repository — container image registry for the agent
# ---------------------------------------------------------------------------

resource "aws_ecr_repository" "this" {
  name                 = local.ecr_repo_name
  image_tag_mutability = "MUTABLE"

  # force_delete lets `terraform destroy` remove the repo even when it still
  # contains images. Without this, teardown fails on workshop accounts because
  # iterative builds leave images in the repo.
  force_delete = true

  image_scanning_configuration {
    scan_on_push = true
  }

  tags = {
    Name = local.ecr_repo_name
  }
}

# ECR lifecycle policy: keep the 10 most recent tagged images.
# Prevents unbounded storage growth during iterative workshop builds.
resource "aws_ecr_lifecycle_policy" "this" {
  repository = aws_ecr_repository.this.name

  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Keep last 10 tagged images"
        selection = {
          tagStatus   = "any"
          countType   = "imageCountMoreThan"
          countNumber = 10
        }
        action = {
          type = "expire"
        }
      }
    ]
  })
}

# ---------------------------------------------------------------------------
# AgentCore Runtime
# ---------------------------------------------------------------------------
# NAMING CONSTRAINT: agentRuntimeName must match [a-zA-Z][a-zA-Z0-9_]{0,47}.
# Hyphens are NOT allowed. local.agentcore_name converts hyphens to underscores.
#
# CREATION ORDER:
#   Phase 1 (create_runtime=false, default):
#     terraform apply -> creates ECR + IAM + Memory + Guardrail + Log Group
#   Phase 2:
#     scripts/deploy.sh -> builds and pushes image to ECR
#   Phase 3 (create_runtime=true or image_tag set):
#     terraform apply -var image_tag=<sha> -> creates the Runtime
#
# The runtime is guarded by local.create_agentcore_runtime, which is false
# when image_tag="PLACEHOLDER" (default) or create_runtime=false.
#
# ENVIRONMENT VARIABLES injected into the container at runtime:
#   AGENTCORE_MEMORY_ID  — memory store for the checkpointer
#   BEDROCK_GUARDRAIL_ID — guardrail to attach to model calls
#   BEDROCK_GUARDRAIL_VERSION — published guardrail version
#   BEDROCK_MODEL_ID     — foundation model the agent uses
#   AWS_REGION           — required; containers have no default region
# ---------------------------------------------------------------------------

resource "aws_bedrockagentcore_agent_runtime" "this" {
  count = local.create_agentcore_runtime ? 1 : 0

  agent_runtime_name = local.agentcore_name

  role_arn = aws_iam_role.runtime.arn

  agent_runtime_artifact {
    container_configuration {
      container_uri = "${aws_ecr_repository.this.repository_url}:${var.image_tag}"
    }
  }

  network_configuration {
    network_mode = "PUBLIC"
  }

  environment_variables = {
    AGENTCORE_MEMORY_ID       = aws_bedrockagentcore_memory.this.id
    BEDROCK_GUARDRAIL_ID      = aws_bedrock_guardrail.this.guardrail_id
    BEDROCK_GUARDRAIL_VERSION = aws_bedrock_guardrail_version.this.version
    BEDROCK_MODEL_ID          = var.model_id
    AWS_REGION                = var.aws_region
    AWS_DEFAULT_REGION        = var.aws_region
    LOG_GROUP_NAME            = local.log_group_name
  }

  tags = {
    Name     = local.agentcore_name
    ImageTag = var.image_tag
  }

  depends_on = [
    aws_iam_role_policy.runtime_inline,
    aws_ecr_repository.this,
    aws_bedrockagentcore_memory.this,
    aws_cloudwatch_log_group.runtime,
  ]
}
