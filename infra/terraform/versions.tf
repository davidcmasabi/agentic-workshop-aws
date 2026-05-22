terraform {
  required_version = "~> 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.32"
    }
    awscc = {
      # Fallback provider for any AgentCore resources not yet in hashicorp/aws.
      # Currently used for: none (all resources found in aws ~> 6.32).
      # Kept pinned here so CI validation stays reproducible if a future phase
      # adds awscc resources without touching versions.tf.
      source  = "hashicorp/awscc"
      version = "~> 1.58"
    }
  }
}
