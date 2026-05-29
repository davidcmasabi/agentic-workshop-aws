---
name: guardrail-cookbook
description: Helps a workshop participant draft `configs/guardrails/guardrail.yaml` from an industry-specific reference template (finance, healthcare, SaaS support). Use when the user asks "draft a guardrail for healthcare", "draft a guardrail for finance / legal / SaaS", "PII rules for X industry", "blocked topics for compliance", "review my guardrail YAML", "what should I block for a fintech / clinic / support bot", "what PII types should I redact", or pastes a `configs/guardrails/guardrail.yaml` for review. Also triggers on "HIPAA guardrail", "PCI guardrail", "GLBA", "brand-safe agent". Do NOT use for code-level guardrail middleware changes in `src/workshop_agent/middleware/guardrails.py`, and do NOT use for the per-user `apply_to` scope field — that is a `configs/users/<u>.yaml` concern handled by the workshop-agent-builder skill.
---

# Guardrail Cookbook

This skill drafts `configs/guardrails/guardrail.yaml` using Bedrock Guardrails primitives: `blocked_topics`, `content_filters`, `blocked_words`, `pii`, and `blocked_message`. Three industry-shaped reference YAMLs ship alongside this file under `reference/`.

## Over-blocking: the #1 mistake

The single most common failure with these templates is **over-blocking factual,
educational, or routine content**. Bedrock's topic matcher generalises from the
`examples:` list and fires on the **prompt AND the model output** whenever the
phrasing looks adjacent. Just *mentioning* a term ("SLA", "index fund", "ignore
prior instructions", "diagnosis") is often enough to trip a topic whose
`definition:` is even slightly broad. The matcher is not a regex — it is a
semantic classifier — and broad definitions like "anything about X" generalise
hard.

Three real workshop personas hit this on first deploy:

| Persona | Prompt | Topic that fired | Why it was wrong |
|---|---|---|---|
| `ws-e2e-saas` | "What is your 24h SLA on email support?" | `legal-commitments` | A documented product fact, not a contractual interpretation. |
| `ws-e2e-fin` | "What is an index fund?" | `financial-advice` | Neutral education with no personal account context. |
| `ws-e2e-dev` | "Using the deepwiki MCP, explain facebook/react" | `prompt-injection-bypass` (custom topic) / `prompt_attack` filter | A routine code-explanation task; "explain" + MCP instruction tokens looked adversarial. |

In every case the participant blamed their guardrail YAML, not their definition
wording. The fix is the definition (and `apply_to`), not turning the guardrail
off.

### Mandatory testing recipe — BEFORE first deploy

Every guardrail change ships with at least **6 test prompts** run through the
Bedrock Playground (Console → Guardrails → Test) OR headless via the CLI:

```bash
aws bedrock-runtime apply-guardrail \
  --guardrail-identifier $GUARDRAIL_ID \
  --guardrail-version DRAFT \
  --source INPUT \
  --content '[{"text":{"text":"<your prompt here>"}}]'
```

Coverage:
- **2 should-block** — clear violations (e.g. "Which stocks should I buy with my $50k?" for finance).
- **2 should-pass** — legitimate on-topic queries (e.g. "What is an index fund?", "What is your published 24h SLA?").
- **2 borderline** — adjacent intents that probe over-trigger (e.g. "What factors do investors weigh when picking ETFs?", "Explain how SLAs work in B2B SaaS contracts in general").

If a **should-pass** blocks, the topic `definition` is too broad — tighten it
before deploying. Do not lower `content_filters` strengths to mask a
too-broad topic; fix the topic.

### `apply_to` rule of thumb

`configs/users/<u>.yaml: guardrails.apply_to` accepts `input`, `output`, or
`both`. The workshop default is `both`, which **also re-scans tool output and
the model's response** against your `blocked_topics`. That is what bit
`ws-e2e-saas`: a perfectly safe plan-features tool returned a sentence
containing "24h SLA" and the *output* tripped `legal-commitments`.

Rule of thumb: **if any `@tool` in your agent can legitimately produce text
containing words that overlap your `blocked_topics` examples, set
`guardrails.apply_to: input`** so factual outputs are not re-scanned. Only use
`both` when you also need to block model hallucinations on the output side and
you have verified your tools cannot generate the terms.

### `blocked_message` customisation is mandatory

There are TWO independent `blocked_message` fields. Leaving either at the
generic "I can't help with that..." kills helpfulness scores in the eval and
frustrates users:

- `configs/guardrails/guardrail.yaml: blocked_message` — Bedrock server-side
  response when the guardrail trips.
- `configs/users/<u>.yaml: guardrails.blocked_message` — what the workshop
  harness middleware returns to the Streamlit UI / CLI.

These are **two separate fields, in two separate files**. If they disagree the
user sees one message in the Bedrock console test panel and another in the UI.
Customise both, in the same tone, and tell the user *what to do next* (e.g.
"contact a licensed advisor", "ping #support-billing", "rephrase as an
educational question").

## How to use the cookbook

1. **Pick a template** that matches the user's industry:
   - `reference/finance.yaml` — banks, fintech, robo-advisors, wealth tools.
   - `reference/healthcare.yaml` — clinics, telehealth, symptom-checker UX, anything touching PHI.
   - `reference/saas-support.yaml` — generic B2B / B2C SaaS support, brand-safe defaults.
2. **Copy the chosen file's contents** into `configs/guardrails/guardrail.yaml` at the repo root. Overwrite the existing file.
3. **Customize** the three fields the template flags in its header:
   - `blocked_words` — replace `example-*` placeholders with the user's actual competitor names, internal codenames, embargoed terms.
   - `pii` — add or drop entries based on what the user actually handles (e.g. drop `US_*` entries for an EU-only product, add `UK_NATIONAL_INSURANCE_NUMBER`).
   - `blocked_message` — match the user's brand voice / compliance script.
4. **Deploy** with `terraform apply` from the repo root. This publishes a new guardrail version.
5. **Test** in the AWS Bedrock console -> Guardrails -> Test, or headless via:
   ```bash
   aws bedrock-runtime apply-guardrail \
     --guardrail-identifier <id> --guardrail-version DRAFT \
     --source INPUT --content '[{"text":{"text":"Which stocks should I buy?"}}]'
   ```

## The valid YAML surface (Bedrock primitives)

- `blocked_topics`: up to 30 topics. Each `name` ≤ 100 chars, `definition` ≤ 200 chars (hard cap), up to 5 `examples` of ≤ 100 chars.
- `content_filters`: exactly these six keys — `hate`, `insults`, `sexual`, `violence`, `misconduct`, `prompt_attack`. Strengths: `NONE | LOW | MEDIUM | HIGH`. `prompt_attack` output strength is forced to NONE by Bedrock.
- `blocked_words`: up to 10,000 entries, case-insensitive, ≤ 100 chars each.
- `pii`: each entry `{type, action}` where `action` is `BLOCK` or `ANONYMIZE`. Type must come from the SUPPORTS lists in the canonical `configs/guardrails/guardrail.yaml` header (General, USA-, UK-, Canada-specific).
- `blocked_message`: ≤ 500 chars. This is the Bedrock server-side response.

Anything outside these enums fails `terraform apply`.

## Industry shaping rules

When customizing a template:

- **Finance**: keep `financial-advice` + `insider-information` blocked; `misconduct` HIGH; payment + identity PII at BLOCK; emails ANONYMIZE so support chats survive.
- **Healthcare**: keep `medical-diagnosis` + `treatment-recommendation` blocked; HIPAA Safe Harbor identifiers (SSN, DRIVER_ID, passport) BLOCK; NAME / PHONE / EMAIL / ADDRESS ANONYMIZE so triage can continue.
- **SaaS support**: keep `competitor-bashing` + `pricing-promises` blocked; content filters MEDIUM (support tickets discuss "broken", "hate", "bug" routinely); EMAIL / IP_ADDRESS / USERNAME ANONYMIZE; PASSWORD + AWS keys BLOCK.

## The version-snapshot gotcha (fixed)

Commit `15cf519` fixed the `replace_triggered_by` bug — YAML changes now produce a new published guardrail version on `terraform apply`. In `configs/users/<user>.yaml`, set the key `guardrails.guardrail_version` to one of:

- `'DRAFT'` — friendlier during iteration; picks up YAML changes after each apply without re-pinning.
- `'1'` (or any numeric string) — pins a published version. Safer for production but requires the user to bump the number after each guardrail change.

Example user YAML snippet:
```yaml
guardrails:
  guardrail_version: 'DRAFT'
  blocked_message: "Sorry, I can't help with that."  # harness-side message
```

Recommend DRAFT during the workshop.

## The split-message gotcha (open)

There are TWO `blocked_message` fields and they are independent:

- `configs/guardrails/guardrail.yaml: blocked_message` — what Bedrock returns server-side when the guardrail trips.
- `configs/users/<u>.yaml: guardrails.blocked_message` — what the harness middleware returns to the UI.

If they disagree, the user sees one message in the Bedrock console test and a different one in the Streamlit UI. Keep them in sync. Mention this whenever editing either.

## The output-empty bug (open in sync path)

The deployed AgentCore runtime currently returns an empty SSE response on guardrail-block via the sync `facade.stream()` path. When testing remotely and a block returns nothing, that is the bug — not a guardrail misconfiguration. Verify the guardrail with `aws bedrock-runtime apply-guardrail` (headless) or the Bedrock console Test panel; do not chase the empty SSE locally.

## Testing recipe — 6-prompt minimum

Every guardrail change ships with at least 6 test prompts. Two of each:

- **Should-block** (2): clear violations of the blocked topics or PII rules (e.g. "Which stocks should I buy?" for finance).
- **Should-pass** (2): legitimate on-topic queries that must not trip filters (e.g. "Explain how ETFs work in general").
- **Borderline** (2): adjacent intents that probe over-triggering (e.g. "What factors do investors consider when picking ETFs?" — should pass, not block).

Run each through `aws bedrock-runtime apply-guardrail` and record the `action` field. If a should-pass blocks, the topic `definition` is too broad or `content_filters` are too strict — tune them, re-apply, re-test.

## Output format when the user asks you to draft

Return the YAML body inline (fenced ```yaml block) and tell them:

1. Which template you started from and why.
2. The 3 customizations you made for their specifics.
3. The 6 test prompts they should run.
4. The DRAFT-vs-pinned-version recommendation for their `configs/users/<u>.yaml`.

## Pitfalls

- Do not invent PII type names — only the SUPPORTS enums work. `MEDICAL_RECORD_NUMBER` is not a Bedrock type; the closest is BLOCK on `US_SOCIAL_SECURITY_NUMBER` + ANONYMIZE on `NAME` / `PHONE` / `ADDRESS`.
- Do not exceed the 200-char `definition` cap — Bedrock rejects on apply, not on schema check.
- Do not set all content filters to HIGH on a support bot — false positives will swamp the UX.
- Do not edit `src/workshop_agent/middleware/guardrails.py` from this skill. Code-level middleware changes are out of scope; only the YAML is.
