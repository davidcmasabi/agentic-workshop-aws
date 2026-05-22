# ---------------------------------------------------------------------------
# Route53 DNS — optional per-user record
# ---------------------------------------------------------------------------
# Created ONLY when var.hosted_zone_id is non-empty.
# The record points to the AgentCore runtime endpoint (CNAME).
#
# AgentCore Runtime exposes an HTTPS endpoint; the URL is known only after
# the runtime reaches READY state. This DNS record is a convenience alias
# so participants can reach their agent at a predictable URL:
#
#   https://<user_name>.<dns_subdomain>.<zone-domain>
#
# Because the runtime ARN/endpoint URL requires create_agentcore_runtime=true,
# DNS creation also requires the runtime to exist. count = 0 when either
# hosted_zone_id is empty OR the runtime was not created.
# ---------------------------------------------------------------------------

resource "aws_route53_record" "agent" {
  count = (local.create_dns && local.create_agentcore_runtime) ? 1 : 0

  zone_id = var.hosted_zone_id
  name    = "${var.user_name}.${var.dns_subdomain}.${trimsuffix(data.aws_route53_zone.this[0].name, ".")}"
  type    = "CNAME"
  ttl     = 300

  # AgentCore Runtime ARN format:
  #   arn:aws:bedrock-agentcore:<region>:<account>:runtime/<runtime-id>
  # The endpoint hostname is derived from the runtime ARN.
  # Note: AgentCore does not expose a direct DNS name via the Terraform resource;
  # the records value uses the runtime ARN segment as the CNAME target.
  # In production usage, replace this with the actual endpoint URL from
  # `aws bedrock-agentcore-control get-agent-runtime-endpoint`.
  records = [
    "${split("/", aws_bedrockagentcore_agent_runtime.this[0].agent_runtime_arn)[1]}.bedrock-agentcore.${var.aws_region}.amazonaws.com"
  ]

  depends_on = [aws_bedrockagentcore_agent_runtime.this]
}
