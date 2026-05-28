# ---------------------------------------------------------------------------
# DynamoDB ledger — per-user audit table for agent actions and events.
# ---------------------------------------------------------------------------
# Schema:
#   pk (HASH)  = "USER#<user_name>"
#   sk (RANGE) = "SESSION#<session_id>#TS#<iso_ts>#<rand>"
#   expires_at = epoch seconds, used as DynamoDB TTL attribute
#
# Billing mode is PAY_PER_REQUEST so an idle workshop user costs $0.
# The table is created only when var.enable_ledger = true, keeping this
# feature strictly opt-in per the workshop "ease of use" principle.
# ---------------------------------------------------------------------------

variable "enable_ledger" {
  description = "Provision the per-user DynamoDB ledger table and grant the runtime role access to it. Defaults to false so existing users are unaffected."
  type        = bool
  default     = false
}

locals {
  ledger_table_name = "${local.name_prefix}-ledger"
}

resource "aws_dynamodb_table" "ledger" {
  count        = var.enable_ledger ? 1 : 0
  name         = local.ledger_table_name
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = false
  }

  tags = merge(local.common_tags, {
    Name = local.ledger_table_name
  })
}

# Inline policy attached to the runtime role granting least-privilege
# read/write access to this user's ledger table only.
data "aws_iam_policy_document" "ledger_access" {
  count = var.enable_ledger ? 1 : 0

  statement {
    sid    = "LedgerReadWrite"
    effect = "Allow"
    actions = [
      "dynamodb:PutItem",
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:UpdateItem",
      "dynamodb:DescribeTable",
    ]
    resources = [aws_dynamodb_table.ledger[0].arn]
  }
}

resource "aws_iam_role_policy" "ledger_access" {
  count  = var.enable_ledger ? 1 : 0
  name   = "${local.name_prefix}-ledger-access"
  role   = aws_iam_role.runtime.id
  policy = data.aws_iam_policy_document.ledger_access[0].json
}

output "ledger_table_name" {
  description = "DynamoDB ledger table name. Goes into ledger.table_name in your user YAML. Empty when enable_ledger=false."
  value       = var.enable_ledger ? aws_dynamodb_table.ledger[0].name : ""
}

output "ledger_table_arn" {
  description = "ARN of the per-user DynamoDB ledger table. Empty when enable_ledger=false."
  value       = var.enable_ledger ? aws_dynamodb_table.ledger[0].arn : ""
}
