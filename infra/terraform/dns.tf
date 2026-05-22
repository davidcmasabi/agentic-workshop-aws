# ---------------------------------------------------------------------------
# Route53 DNS — placeholder for future ALB/CloudFront-fronted Streamlit UI
# ---------------------------------------------------------------------------
# IMPORTANT: This file intentionally contains NO active DNS records.
#
# Why the previous CNAME was removed:
#   AgentCore Runtimes do NOT expose a per-runtime public DNS hostname.
#   The data-plane endpoint is a single shared regional hostname:
#     bedrock-agentcore.<region>.amazonaws.com
#   Invocation targets the runtime by passing the runtime ARN as an API
#   parameter — not by resolving a per-runtime subdomain. Constructing a
#   CNAME target like <id>.bedrock-agentcore.<region>.amazonaws.com would
#   point at a non-existent host and break DNS for anyone who relied on it.
#   (The only per-ID subdomain format AWS exposes is for AgentCore *Gateway*:
#     <gatewayId>.gateway.bedrock-agentcore.<region>.amazonaws.com
#   which is a different, unrelated resource.)
#
# Intended future use:
#   When a participant deploys the Streamlit UI (app/streamlit.py) behind an
#   Application Load Balancer or CloudFront distribution, create a CNAME or
#   ALIAS record here pointing at the real ALB/CloudFront DNS name.
#
#   Example (uncomment and fill in when ALB is provisioned):
#
#   resource "aws_route53_record" "agent" {
#     count = local.create_dns ? 1 : 0
#
#     zone_id = var.hosted_zone_id
#     name    = "${var.user_name}.${var.dns_subdomain}.${trimsuffix(data.aws_route53_zone.this[0].name, ".")}"
#     type    = "CNAME"
#     ttl     = 300
#     records = [aws_lb.streamlit[0].dns_name]   # real ALB DNS name
#   }
#
# Until an ALB/CloudFront resource is added to this stack, hosted_zone_id has
# no effect and can be left at its default empty value.
#
# Note: data "aws_route53_zone" "this" is defined in main.tf and is available
# for use once the future ALB record above is uncommented.
# ---------------------------------------------------------------------------
