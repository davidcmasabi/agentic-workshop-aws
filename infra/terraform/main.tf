provider "aws" {
  region = var.aws_region

  default_tags {
    tags = local.common_tags
  }
}

# The awscc provider is pinned in versions.tf as a documented fallback.
# Currently NO resources in this stack use awscc — all AgentCore resources
# (aws_bedrockagentcore_memory, aws_bedrockagentcore_agent_runtime) are available
# in hashicorp/aws ~> 6.32. The provider block is present so `terraform init`
# resolves it without changes if a future phase adds awscc resources.
provider "awscc" {
  region = var.aws_region
}

# Resolve the current AWS account ID — used in IAM policy ARN construction.
data "aws_caller_identity" "current" {}

# Resolve the hosted zone details when DNS creation is requested.
data "aws_route53_zone" "this" {
  count = local.create_dns ? 1 : 0

  zone_id = var.hosted_zone_id
}
