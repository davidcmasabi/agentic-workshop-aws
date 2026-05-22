# ---------------------------------------------------------------------------
# AgentCore Memory — short-term (checkpointer) memory store
# ---------------------------------------------------------------------------
# IMPORTANT NAMING CONSTRAINT:
#   Memory names must match [a-zA-Z][a-zA-Z0-9_]{0,47} — NO hyphens.
#   local.agentcore_name converts hyphens to underscores automatically.
#   Example: awsworkshop-alice -> awsworkshop_alice
#
# The memory_execution_role_arn is REQUIRED for async extraction strategies
# (userPreference, summary, episodic) to actually extract records from
# conversation events. Without it, events are stored but the extractors never
# run and no memory records appear. See §3.1 of agentcore-deployment.md.
#
# IAM propagation lag: the memory role is created in iam.tf; AgentCore may
# reject the ARN if created in the same apply run before IAM propagates (~15s).
# A depends_on on the role policy ensures the policy is attached before the
# memory resource is created.
#
# event_expiry_duration schema:
#   The provider attribute is schema.Int32Attribute (an integer number of days,
#   valid range 7-365). var.event_expiry_days is type = number, which maps
#   correctly to Int32Attribute. No conversion or string formatting is needed.
# ---------------------------------------------------------------------------

resource "aws_bedrockagentcore_memory" "this" {
  name                      = local.agentcore_name
  event_expiry_duration     = var.event_expiry_days
  description               = "Short-term memory for ${local.name_prefix} workshop agent"
  memory_execution_role_arn = aws_iam_role.memory.arn

  tags = {
    Name = local.agentcore_name
  }

  depends_on = [aws_iam_role_policy.memory_inline]
}
