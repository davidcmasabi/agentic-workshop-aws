# ---------------------------------------------------------------------------
# CodeBuild — cloud-native ARM64 image builder for workshop participants
# ---------------------------------------------------------------------------
# This file provisions the CodeBuild project and S3 source bucket that
# replace local Docker for workshop participants. The build runs on a native
# ARM64 host (amazonlinux2-aarch64-standard:3.0), which avoids the QEMU
# emulation penalty and matches the target AgentCore runtime architecture.
#
# Participants require ONLY: aws-cli, terraform, uv — no Docker daemon.
#
# Resource naming follows the project convention:
#   name_prefix  = "awsworkshop-<user>"
#   CodeBuild    = "awsworkshop-<user>-build"
#   S3 bucket    = "awsworkshop-<user>-source-<account>-<region>"
#
# Build flow triggered from scripts/deploy.sh:
#   1. deploy.sh zips repo root (honouring .dockerignore-style excludes)
#   2. deploy.sh uploads source.zip to the S3 source bucket
#   3. deploy.sh calls `aws codebuild start-build` with IMAGE_REPO_NAME +
#      IMAGE_TAG env-var overrides
#   4. CodeBuild fetches source.zip, runs buildspec.yml: ECR login → build →
#      push (ARM64 natively, privileged_mode = true for Docker-in-Docker)
#   5. deploy.sh polls build status every 15 s; tails logs on failure
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# S3 source bucket — holds the zipped repo sent by deploy.sh
# ---------------------------------------------------------------------------

resource "aws_s3_bucket" "codebuild_source" {
  bucket        = "${local.name_prefix}-source-${data.aws_caller_identity.current.account_id}-${var.aws_region}"
  force_destroy = true

  tags = {
    Name = "${local.name_prefix}-source"
  }
}

resource "aws_s3_bucket_versioning" "codebuild_source" {
  bucket = aws_s3_bucket.codebuild_source.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_public_access_block" "codebuild_source" {
  bucket = aws_s3_bucket.codebuild_source.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "codebuild_source" {
  bucket = aws_s3_bucket.codebuild_source.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# ---------------------------------------------------------------------------
# Extend the existing CodeBuild inline policy with S3 read on the source bucket.
# The existing aws_iam_role_policy.codebuild_inline covers CloudWatch Logs +
# ECR push. We add a second inline policy here rather than modifying iam.tf so
# the S3 resource ARN (known only after the bucket is created) can be referenced
# without a forward-reference problem.
# ---------------------------------------------------------------------------

data "aws_iam_policy_document" "codebuild_s3_source" {
  statement {
    sid    = "S3SourceRead"
    effect = "Allow"
    actions = [
      "s3:GetObject",
      "s3:GetObjectVersion",
      "s3:ListBucket",
    ]
    resources = [
      aws_s3_bucket.codebuild_source.arn,
      "${aws_s3_bucket.codebuild_source.arn}/*",
    ]
  }
}

resource "aws_iam_role_policy" "codebuild_s3_source" {
  name   = "${local.name_prefix}-codebuild-s3-source"
  role   = aws_iam_role.codebuild.id
  policy = data.aws_iam_policy_document.codebuild_s3_source.json
}

# ---------------------------------------------------------------------------
# CodeBuild project — ARM64 native, Docker-in-Docker enabled
# ---------------------------------------------------------------------------

resource "aws_codebuild_project" "this" {
  name          = "${local.name_prefix}-build"
  description   = "ARM64 Docker image builder for ${local.name_prefix} workshop agent"
  build_timeout = 30
  service_role  = aws_iam_role.codebuild.arn

  # Source: the S3 bucket + stable object key uploaded by deploy.sh.
  # The buildspec is committed to the repo root (buildspec.yml) so it is
  # always in sync with the Dockerfile.
  source {
    type     = "S3"
    location = "${aws_s3_bucket.codebuild_source.bucket}/source.zip"

    # Prefer the committed buildspec.yml inside the zip over an inline spec.
    buildspec = "buildspec.yml"
  }

  artifacts {
    type = "NO_ARTIFACTS"
  }

  # ARM64 native build — no QEMU emulation.
  # aws/codebuild/amazonlinux2-aarch64-standard:3.0 is the current
  # Amazon Linux 2 ARM64 curated image from CodeBuild.
  # privileged_mode = true is required for Docker-in-Docker (docker build).
  environment {
    type         = "ARM_CONTAINER"
    compute_type = "BUILD_GENERAL1_SMALL"
    image        = "aws/codebuild/amazonlinux2-aarch64-standard:3.0"

    privileged_mode = true

    # Static env vars baked into the project definition.
    # IMAGE_REPO_NAME and IMAGE_TAG are overridden at start-build time by
    # deploy.sh so that each run can carry a different git-SHA tag.
    environment_variable {
      name  = "IMAGE_REPO_NAME"
      value = aws_ecr_repository.this.repository_url
    }

    environment_variable {
      name  = "AWS_DEFAULT_REGION"
      value = var.aws_region
    }
  }

  # CloudWatch Logs for build output — tailed by deploy.sh on failure.
  logs_config {
    cloudwatch_logs {
      status      = "ENABLED"
      group_name  = "/aws/codebuild/${local.name_prefix}-build"
      stream_name = "build"
    }
  }

  tags = {
    Name = "${local.name_prefix}-build"
  }

  depends_on = [
    aws_iam_role_policy.codebuild_inline,
    aws_iam_role_policy.codebuild_s3_source,
  ]
}
