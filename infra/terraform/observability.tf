# ---------------------------------------------------------------------------
# CloudWatch Log Group — runtime application logs
# ---------------------------------------------------------------------------
# AgentCore Runtime creates its OWN vended log group at:
#   /aws/bedrock-agentcore/runtimes/{runtime-name}-{random-id}-DEFAULT
# That group is not managed here because its full name is only known after
# the runtime is created and AgentCore appends a random suffix.
#
# This Terraform-managed log group is used by scripts/deploy.sh as the
# DESTINATION for the CloudWatch log delivery pipeline (put-delivery-source /
# put-delivery-destination / create-delivery). Without that delivery setup,
# the runtime produces NO visible logs. See deploy.sh for the wiring steps.
# ---------------------------------------------------------------------------

resource "aws_cloudwatch_log_group" "runtime" {
  name              = local.log_group_name
  retention_in_days = var.log_retention_days

  tags = {
    Name = local.log_group_name
  }
}
