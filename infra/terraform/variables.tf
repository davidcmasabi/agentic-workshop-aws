variable "user_name" {
  description = "Workshop participant identifier. Prefixes every resource name. Must be lowercase letters, digits, or hyphens (1-20 chars). Example: alice, bob-smith, user01."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{0,19}$", var.user_name))
    error_message = "user_name must start with a lowercase letter, contain only lowercase letters, digits, and hyphens, and be 1-20 characters long."
  }
}

variable "aws_region" {
  description = "AWS region to deploy all resources into. Must match the region where Bedrock AgentCore and the selected model are available."
  type        = string
  default     = "us-east-1"
}

variable "hosted_zone_id" {
  description = "Route53 Hosted Zone ID for the per-user DNS record. Leave empty (default) to skip DNS creation — the workshop works without it."
  type        = string
  default     = ""
}

variable "model_id" {
  description = "Bedrock foundation model ID passed to the runtime container as BEDROCK_MODEL_ID. Defaults to Claude Haiku 4.5 cross-region inference profile."
  type        = string
  default     = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
}

variable "image_tag" {
  description = "ECR image tag to deploy to the AgentCore Runtime. Must be a deterministic tag (git short SHA or semver). The special value 'PLACEHOLDER' indicates the image has not been built yet — the Runtime resource will not be created when this is set."
  type        = string
  default     = "PLACEHOLDER"

  validation {
    condition     = var.image_tag != "latest"
    error_message = "image_tag must not be 'latest'. Use a git short SHA (e.g., abc1234) or semver tag for traceability and rollback."
  }
}

variable "create_runtime" {
  description = "Set to true to create the AgentCore Runtime resource. Defaults to false because the container image does not exist on the first apply. Workflow: (1) terraform apply (default, create_runtime=false) to provision ECR + IAM + Memory + Guardrail; (2) scripts/deploy.sh to build and push the image; (3) terraform apply -var create_runtime=true -var image_tag=<tag> to create the runtime."
  type        = bool
  default     = false
}

variable "environment" {
  description = "Deployment environment label applied to all resource tags."
  type        = string
  default     = "workshop"

  validation {
    condition     = contains(["workshop", "dev", "staging", "prod"], var.environment)
    error_message = "environment must be one of: workshop, dev, staging, prod."
  }
}

variable "owner" {
  description = "Owner tag value for cost allocation and accountability."
  type        = string
  default     = "opsfleet"
}

variable "event_expiry_days" {
  description = "Number of days after which AgentCore Memory events expire. Valid range: 7-365."
  type        = number
  default     = 30

  validation {
    condition     = var.event_expiry_days >= 7 && var.event_expiry_days <= 365
    error_message = "event_expiry_days must be between 7 and 365."
  }
}

variable "log_retention_days" {
  description = "CloudWatch log group retention period in days for the runtime application logs."
  type        = number
  default     = 14
}

variable "dns_subdomain" {
  description = "DNS subdomain prefix for the per-user Route53 record (e.g., 'agents' yields <user_name>.agents.<hosted-zone-domain>). Only used when hosted_zone_id is non-empty."
  type        = string
  default     = "agents"
}
