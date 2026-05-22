locals {
  # Primary naming prefix for all resources.
  # Example: user_name = "alice" -> name_prefix = "awsworkshop-alice"
  name_prefix = "awsworkshop-${var.user_name}"

  # AgentCore Memory and Runtime names must match [a-zA-Z][a-zA-Z0-9_]{0,47} — NO hyphens.
  # Convert hyphens to underscores for those two resources only.
  agentcore_name = replace(local.name_prefix, "-", "_")

  # ECR repository name — kebab-case is fine for ECR.
  ecr_repo_name = local.name_prefix

  # CloudWatch log group for runtime application logs.
  # Note: AgentCore creates its OWN vended log group at:
  #   /aws/bedrock-agentcore/runtimes/{runtime-name}-{random-id}-DEFAULT
  # The group below is a SUPPLEMENTAL group created by Terraform for application-level
  # logs and is referenced in the deploy.sh CloudWatch log delivery setup.
  log_group_name = "/aws/bedrock-agentcore/${local.name_prefix}"

  # 5 required tags applied to every resource.
  common_tags = {
    Owner       = var.owner
    Project     = local.name_prefix
    Environment = var.environment
    Agent       = "${local.name_prefix}-v1"
    ManagedBy   = "terraform"
  }

  # Flag: only create DNS record when the caller provides a hosted_zone_id.
  create_dns = var.hosted_zone_id != ""

  # Flag: only create the runtime when image_tag is set AND create_runtime=true.
  create_agentcore_runtime = var.create_runtime && var.image_tag != "PLACEHOLDER"
}
