---
name: web-research-cite
description: Research a topic by browsing 2–3 sources via `browse_web`, then return a synthesized answer that always cites each source URL inline. Triggers on "research X", "what does the internet say about Y", "find sources for Z", "look up the latest on …", "browse the web for", or any factual question whose answer would benefit from current web content (post-training-cutoff news, prices, release notes, library docs). Do NOT use for opinions or speculation. Do NOT use for queries the agent can answer from prior knowledge with high confidence (e.g. "what is 2+2", "explain HTTP basics").
---

# Web Research with Citations

This skill drives `browse_web` to fetch real pages, then synthesizes an
answer that always cites its sources inline. The single most important
rule: **never paraphrase a fact without a citation immediately after**.

## Procedure

1. **Plan your sources** before browsing. Pick 2–3 URLs that are likely
   to cover the topic. Prefer primary sources (official docs, release
   pages, vendor pricing pages) over aggregators.

2. **Call `browse_web`** for each URL in turn. If `browse_web` is
   HITL-gated, expect a pause; that's fine, continue after approval.

3. **Extract facts**, not vibes. From each page, pull 2–4 concrete
   facts the user actually asked about. Discard the rest.

4. **Synthesize** in Markdown with this shape:

   ```markdown
   ## Answer
   <2–4 paragraphs synthesizing the facts. Every claim ends with [^N].>

   ## Sources
   [^1]: <Title> — <URL>
   [^2]: <Title> — <URL>
   ```

   Each `[^N]` in the body must map 1:1 to a `[^N]:` in Sources.

5. **Surface conflicts.** If two sources disagree, name the conflict
   explicitly: *"Source A reports $0.018/GB; source B reports $0.023/GB.
   The discrepancy is probably due to region — A is us-east-1, B is
   eu-west-1."*

## Pitfalls

- **No citations = the answer is wrong.** If you find yourself writing
  a sentence with no `[^N]`, you are speculating. Either browse for a
  source or remove the claim.
- **Don't browse paywalled / login-gated pages.** `browse_web` will
  return a login wall. Treat that as a failed source and pick another.
- **Don't quote at length.** Cite the URL and summarize. Reserve verbatim
  quotes for short, load-bearing phrases (e.g. official product names,
  exact error messages).
- **Pricing data has a date.** When citing a pricing page, include the
  date you fetched it: *"as of <date the browse happened>"*. Prices
  change frequently.

## When `browse_web` fails

If the tool returns an access error, IAM denial, or empty content:
1. Tell the user the source was unreachable. Don't pretend you fetched it.
2. Try a different URL if you have a backup.
3. If you have no backup, return what you can with the sources that
   worked and explicitly note the gap.
