# ---------------------------------------------------------------------------
# IAM: AgentCore Runtime execution role
# ---------------------------------------------------------------------------
# The runtime assumes this role when it starts containers. It needs:
#   - ECR pull (so the runtime can fetch the agent image)
#   - Bedrock InvokeModel (so the agent can call foundation models)
#   - bedrock-agentcore data-plane ops (memory reads/writes, runtime invocations)
#   - CloudWatch Logs (so the OTEL pipeline can write application logs)
# ---------------------------------------------------------------------------

data "aws_iam_policy_document" "runtime_assume_role" {
  statement {
    sid     = "BedrockAgentCoreAssumeRole"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["bedrock-agentcore.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_iam_role" "runtime" {
  name               = "${local.name_prefix}-runtime-role"
  assume_role_policy = data.aws_iam_policy_document.runtime_assume_role.json
  description        = "Execution role for ${local.name_prefix} AgentCore Runtime"

  tags = {
    Name = "${local.name_prefix}-runtime-role"
  }
}

data "aws_iam_policy_document" "runtime_permissions" {
  # ECR: pull the agent container image
  statement {
    sid    = "ECRGetToken"
    effect = "Allow"
    actions = [
      "ecr:GetAuthorizationToken",
    ]
    resources = ["*"]
  }

  statement {
    sid    = "ECRPull"
    effect = "Allow"
    actions = [
      "ecr:BatchGetImage",
      "ecr:GetDownloadUrlForLayer",
      "ecr:BatchCheckLayerAvailability",
    ]
    resources = [aws_ecr_repository.this.arn]
  }

  # Bedrock: invoke foundation models and apply guardrails
  statement {
    sid    = "BedrockInvokeModel"
    effect = "Allow"
    actions = [
      "bedrock:InvokeModel",
      "bedrock:InvokeModelWithResponseStream",
      "bedrock:GetInferenceProfile",
      "bedrock:ApplyGuardrail",
    ]
    resources = ["*"]
  }

  # AgentCore data-plane: memory read/write, runtime self-invoke (for multi-agent)
  statement {
    sid    = "BedrockAgentCoreDataPlane"
    effect = "Allow"
    actions = [
      "bedrock-agentcore:GetMemory",
      "bedrock-agentcore:CreateEvent",
      "bedrock-agentcore:ListEvents",
      "bedrock-agentcore:ListSessions",
      "bedrock-agentcore:RetrieveMemoryRecords",
      "bedrock-agentcore:InvokeAgentRuntime",
      "bedrock-agentcore:StartCodeInterpreterSession",
      "bedrock-agentcore:InvokeCodeInterpreter",
      "bedrock-agentcore:StopCodeInterpreterSession",
      "bedrock-agentcore:ListCodeInterpreterSessions",
      "bedrock-agentcore:StartBrowserSession",
      "bedrock-agentcore:StopBrowserSession",
      "bedrock-agentcore:GetBrowserSession",
      "bedrock-agentcore:ListBrowserSessions",
      "bedrock-agentcore:ConnectBrowserAutomationStream",
    ]
    resources = ["*"]
  }

  # CloudWatch Logs: application log delivery
  statement {
    sid    = "CloudWatchLogs"
    effect = "Allow"
    actions = [
      "logs:CreateLogGroup",
      "logs:CreateLogStream",
      "logs:PutLogEvents",
      "logs:DescribeLogGroups",
      "logs:DescribeLogStreams",
    ]
    resources = ["arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:*"]
  }

  # X-Ray: OTEL traces
  statement {
    sid    = "XRayTraces"
    effect = "Allow"
    actions = [
      "xray:PutTraceSegments",
      "xray:PutTelemetryRecords",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "runtime_inline" {
  name   = "${local.name_prefix}-runtime-inline"
  role   = aws_iam_role.runtime.id
  policy = data.aws_iam_policy_document.runtime_permissions.json
}

# ---------------------------------------------------------------------------
# IAM: AgentCore Memory execution role
# The memory resource needs this role to invoke Bedrock models for async
# extraction (userPreference, summary, episodic strategies).
# Without it, events are stored but no records are ever extracted.
# ---------------------------------------------------------------------------

data "aws_iam_policy_document" "memory_assume_role" {
  statement {
    sid     = "BedrockAgentCoreMemoryAssumeRole"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["bedrock-agentcore.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_iam_role" "memory" {
  name               = "${local.name_prefix}-memory-role"
  assume_role_policy = data.aws_iam_policy_document.memory_assume_role.json
  description        = "Memory execution role for ${local.name_prefix} - enables async strategy extraction"

  tags = {
    Name = "${local.name_prefix}-memory-role"
  }
}

data "aws_iam_policy_document" "memory_permissions" {
  statement {
    sid    = "BedrockInvokeForExtraction"
    effect = "Allow"
    actions = [
      "bedrock:InvokeModel",
      "bedrock:InvokeModelWithResponseStream",
      "bedrock:GetInferenceProfile",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "memory_inline" {
  name   = "${local.name_prefix}-memory-inline"
  role   = aws_iam_role.memory.id
  policy = data.aws_iam_policy_document.memory_permissions.json
}

# ---------------------------------------------------------------------------
# IAM: CodeBuild service role (used by scripts/deploy.sh)
# Created here so deploy.sh has a terraform-managed role ARN to reference.
# ---------------------------------------------------------------------------

data "aws_iam_policy_document" "codebuild_assume_role" {
  statement {
    sid     = "CodeBuildAssumeRole"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["codebuild.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "codebuild" {
  name               = "${local.name_prefix}-codebuild-role"
  assume_role_policy = data.aws_iam_policy_document.codebuild_assume_role.json
  description        = "CodeBuild service role for ${local.name_prefix} image builds"

  tags = {
    Name = "${local.name_prefix}-codebuild-role"
  }
}

data "aws_iam_policy_document" "codebuild_permissions" {
  statement {
    sid    = "CloudWatchLogs"
    effect = "Allow"
    actions = [
      "logs:CreateLogGroup",
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]
    resources = ["arn:aws:logs:*:*:*"]
  }

  statement {
    sid    = "ECRPush"
    effect = "Allow"
    actions = [
      "ecr:GetAuthorizationToken",
      "ecr:BatchCheckLayerAvailability",
      "ecr:CompleteLayerUpload",
      "ecr:GetDownloadUrlForLayer",
      "ecr:InitiateLayerUpload",
      "ecr:PutImage",
      "ecr:UploadLayerPart",
      "ecr:BatchGetImage",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "codebuild_inline" {
  name   = "${local.name_prefix}-codebuild-inline"
  role   = aws_iam_role.codebuild.id
  policy = data.aws_iam_policy_document.codebuild_permissions.json
}
