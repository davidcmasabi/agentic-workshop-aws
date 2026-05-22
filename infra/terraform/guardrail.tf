# ---------------------------------------------------------------------------
# Bedrock Guardrail — driven entirely by configs/guardrails/guardrail.yaml
# ---------------------------------------------------------------------------
# Edit the YAML file, then run `terraform apply` to update the guardrail.
# No Terraform code changes are needed for policy changes.
#
# Path is relative to the terraform working directory (infra/terraform/).
# The repo root is two levels up.
# ---------------------------------------------------------------------------

locals {
  # Decode the guardrail YAML once; reference sub-keys below.
  guardrail_cfg = yamldecode(file("${path.module}/../../configs/guardrails/guardrail.yaml"))

  # Content filter strength mapping: YAML key -> Bedrock filter type + strength.
  # Bedrock uses title-case type names in some fields and ALL_CAPS in others;
  # the filter_type below matches what aws_bedrock_guardrail expects.
  content_filter_map = {
    hate          = "HATE"
    insults       = "INSULTS"
    sexual        = "SEXUAL"
    violence      = "VIOLENCE"
    misconduct    = "MISCONDUCT"
    prompt_attack = "PROMPT_ATTACK"
  }
}

resource "aws_bedrock_guardrail" "this" {
  name                      = "${local.name_prefix}-guardrail"
  description               = try(local.guardrail_cfg.description, "Workshop guardrail for ${local.name_prefix}")
  blocked_input_messaging   = local.guardrail_cfg.blocked_message
  blocked_outputs_messaging = local.guardrail_cfg.blocked_message

  # ----- Denied topics -----
  # topic_policy_config is a SINGLE block; all topics go inside it as
  # repeated topics_config sub-blocks. Only created when blocked_topics
  # is non-empty in the YAML.
  dynamic "topic_policy_config" {
    for_each = length(try(local.guardrail_cfg.blocked_topics, [])) > 0 ? [1] : []

    content {
      dynamic "topics_config" {
        for_each = local.guardrail_cfg.blocked_topics

        content {
          name       = topics_config.value.name
          definition = topics_config.value.definition
          examples   = try(topics_config.value.examples, [])
          type       = "DENY"
        }
      }
    }
  }

  # ----- Content filters -----
  content_policy_config {
    dynamic "filters_config" {
      for_each = local.content_filter_map

      content {
        type           = filters_config.value
        input_strength = upper(try(local.guardrail_cfg.content_filters[filters_config.key], "NONE"))
        # Bedrock requires PROMPT_ATTACK output strength to be NONE — prompt
        # attacks are an input-only concern.
        output_strength = filters_config.value == "PROMPT_ATTACK" ? "NONE" : upper(try(local.guardrail_cfg.content_filters[filters_config.key], "NONE"))
      }
    }
  }

  # ----- Blocked words -----
  dynamic "word_policy_config" {
    for_each = length(try(local.guardrail_cfg.blocked_words, [])) > 0 ? [1] : []

    content {
      dynamic "words_config" {
        for_each = try(local.guardrail_cfg.blocked_words, [])

        content {
          text = words_config.value
        }
      }
    }
  }

  # ----- PII handling -----
  dynamic "sensitive_information_policy_config" {
    for_each = length(try(local.guardrail_cfg.pii, [])) > 0 ? [1] : []

    content {
      dynamic "pii_entities_config" {
        for_each = try(local.guardrail_cfg.pii, [])

        content {
          type   = pii_entities_config.value.type
          action = pii_entities_config.value.action
        }
      }
    }
  }

  tags = {
    Name = "${local.name_prefix}-guardrail"
  }
}

# Publish a DRAFT version so the agent can pin to a numbered version.
# The guardrail starts as DRAFT; this resource promotes it to version 1
# and increments on each apply that changes the guardrail.
resource "aws_bedrock_guardrail_version" "this" {
  guardrail_arn = aws_bedrock_guardrail.this.guardrail_arn
  description   = "Managed by Terraform - ${local.name_prefix}"
}
