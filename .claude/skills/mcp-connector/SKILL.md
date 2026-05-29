---
name: mcp-connector
description: Walks a workshop participant through connecting an existing external MCP server to their WorkshopAgent — pick a name, pick a transport (`streamable_http` vs `stdio`), add an entry to `mcp/mcp_servers.json`, list the name under `mcp_servers:` in their user YAML, and verify. Use when the user says "add an MCP server", "connect MCP", "add deepwiki / aws-knowledge / fetch / context7", "hook up an MCP", "streamable_http vs stdio", "my MCP isn't loading", "MCP tools not showing up", or "why doesn't my stdio MCP work after deploy". Do NOT use for authoring a brand-new MCP server from scratch (out of scope), and do NOT use for editing files under `tools/` (that is a separate drop-in tool flow, not MCP).
---

# MCP Connector

This skill drives two files: `mcp/mcp_servers.json` (the catalog of servers the agent knows about) and `configs/users/<your-name>.yaml` (the `mcp_servers:` list that selects which catalog entries your agent actually connects to). The agent reads the JSON at startup and connects only to the names listed in your YAML.

## Quick orientation

Two transports are supported. Pick before you write anything.

- **`streamable_http`** — a public URL, no local install, works locally AND after `scripts/deploy.sh`. Always prefer this when the server vendor offers it. Already shipped: `deepwiki`, `aws-knowledge`.
- **`stdio`** — launches a local subprocess via `uvx` (Python pkgs) or `npx` (Node pkgs) or any executable on PATH. Works locally; works in the Remote AgentCore image because the `Dockerfile` installs `nodejs`, `npm`, and `uv`. Already shipped: `fetch` (uvx), `memory`, `filesystem-stdio-example` (npx).

**Decision rule:** if the server is reachable via a public HTTPS URL, use `streamable_http`. Only fall back to `stdio` when the server is distributed as a CLI package (npm/pypi) with no hosted endpoint.

## Procedure

1. **Pick a short kebab-case name** (e.g. `context7`, `github-search`). This name is the join key between the JSON catalog and the user YAML — they must match exactly.

2. **Add the catalog entry** to `mcp/mcp_servers.json` under `mcpServers`.

   For `streamable_http`:
   ```json
   "context7": {
     "transport": "streamable_http",
     "url": "https://mcp.context7.com/mcp",
     "description": "One-line summary of what this server gives the agent."
   }
   ```

   For `stdio` (Python via uvx):
   ```json
   "my-py-server": {
     "transport": "stdio",
     "command": "uvx",
     "args": ["mcp-server-something"],
     "env": {},
     "description": "What it does. Python pkg launched via uvx."
   }
   ```

   For `stdio` (Node via npx):
   ```json
   "my-node-server": {
     "transport": "stdio",
     "command": "npx",
     "args": ["-y", "@scope/server-name"],
     "env": {},
     "description": "What it does. Node pkg launched via npx."
   }
   ```

3. **Activate it** in your user YAML at `configs/users/<your-name>.yaml`. Add the name to the `mcp_servers:` list:
   ```yaml
   mcp_servers:
     - deepwiki
     - context7
   ```
   The name must be identical to the JSON key. A typo here is the #1 reason "my MCP isn't loading".

4. **Verify locally** before chatting:
   ```bash
   uv run python app/cli.py list
   ```
   The server's tools should appear under the MCP section. If they don't, jump to *Common pitfalls* below.

5. **Exercise it** via chat (Streamlit or CLI) with a prompt that should call one of the new tools.

## Verification recipe per transport

Run these BEFORE step 4 to isolate whether the problem is the server itself vs. your wiring.

- **`streamable_http`:**
  ```bash
  curl -i <URL>
  ```
  Anything in the 2xx–4xx range means the host is up and routing the path; MCP endpoints commonly return 200, 400, 405, or 406 to a plain GET because they expect POST or an `Accept: text/event-stream` header. What you are ruling out: DNS failure, connection refused, or a 404 — those indicate a wrong URL or a dead server, and no amount of YAML editing will fix that.

- **`stdio`:**
  ```bash
  uvx <pkg> --help    # for uvx-launched servers
  npx -y <pkg> --help # for npx-launched servers
  ```
  If the binary doesn't launch locally, it won't launch under the agent either. Check that `uv` and Node.js are installed and on PATH.

## Remote deploy notes

`stdio` MCPs can run in Remote (AgentCore Runtime) — the `Dockerfile` provisions `nodejs`, `npm`, and `uv` so `npx` and `uvx` resolve inside the deploy image — but the path has historically been flaky (subprocess lifecycle, `PATH` quirks, missing system libs the package assumes). **Prefer `streamable_http` for anything you intend to deploy.** Only use `stdio` in Remote when the server has no hosted URL and you have time to debug runtime failures.

The `fetch` server intentionally scopes its `PATH` env to `/usr/local/bin:/bin` to hide `node` from the subprocess (forces the pure-Python extractor path) — copy that pattern only if you understand why; for new stdio entries, leave `env: {}`.

## Where to find MCP servers

When the user asks for a server that does X but doesn't have a URL or package name in mind, point them at:

- **Official catalog**: [github.com/modelcontextprotocol/servers](https://github.com/modelcontextprotocol/servers) — Anthropic-maintained reference servers (fetch, filesystem, memory, time, git, sqlite, postgres, etc.). Most are `stdio` via `npx` or `uvx`.
- **Official docs**: [modelcontextprotocol.io](https://modelcontextprotocol.io) — protocol spec, SDKs, and an "Examples" section linking to verified servers.
- **Community catalog**: [github.com/punkpeye/awesome-mcp-servers](https://github.com/punkpeye/awesome-mcp-servers) — large curated list grouped by category (browser automation, databases, search, cloud platforms). Verify maturity before adopting.
- **AWS-specific**: the workshop ships [`aws-knowledge`](https://knowledge-mcp.global.api.aws/mcp) (`streamable_http`) which covers official AWS docs across all services — that is usually the right answer for AWS lookups.
- **Vendor pages**: many SaaS vendors host their own MCP endpoints. Search `"<vendor> mcp"` or check the vendor's developer docs — e.g. Context7, DeepWiki, GitHub, Linear, Notion all publish either a hosted URL or an official npm/pypi package.

Pick a server whose maintenance signal is strong (recent commits, an organization owner, documented release tags). Pin the package version in the stdio `args:` once you confirm it works — MCP servers iterate fast and yesterday's working entry can break tomorrow.

## Resilience: one bad entry no longer kills the others

Per-server isolation is in place. If your new entry has a bad URL or a missing binary, only that server is dropped — the rest of your `mcp_servers:` list still loads. Watch the agent startup log for a single warning line naming the failed server; the other tools will still appear in `uv run python app/cli.py list`.

## Common pitfalls

- **Name mismatch between JSON key and YAML list entry.** They are matched literally — `context-7` in JSON and `context7` in YAML will silently no-op.
- **Forgetting to list the name in the user YAML.** A catalog entry alone does nothing; the YAML's `mcp_servers:` is the actual activation switch.
- **`stdio` entry whose `command` is not on PATH.** `uvx`, `npx`, or a custom binary must resolve locally — confirm with `which <cmd>` before adding the entry.
- **Editing the wrong user YAML.** Edits must land in the file named by `active_user:` in `config.yaml`. Check that first if changes don't take effect.
- **Trailing comma or comment inside JSON.** `mcp/mcp_servers.json` is strict JSON; a stray comma breaks the whole catalog. Run it through `python -m json.tool` if in doubt.
- **Choosing `stdio` when `streamable_http` is offered.** Adds an install dependency for no gain. Always prefer the URL form when the vendor publishes one.

## Output format

When walking the user through, present the work as exactly two diffs:

1. A diff for `mcp/mcp_servers.json` showing the new key under `mcpServers`.
2. A diff for `configs/users/<their-name>.yaml` showing the new line under `mcp_servers:`.

Then the verification command: `uv run python app/cli.py list`, and the specific tool name(s) the user should look for in its output.
