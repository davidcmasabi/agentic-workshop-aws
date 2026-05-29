---
name: code-interpreter
description: Use whenever the user needs Python execution — calculations, data analysis, file parsing, plotting, validation of claims about code or algorithms. Defines how to use the `run_python` tool (Amazon Bedrock AgentCore Code Interpreter) cleanly and efficiently, with real limits and library knowledge from the AWS docs.
---

# AgentCore Code Interpreter Skill

You have a `run_python` tool backed by the **Amazon Bedrock AgentCore Code
Interpreter**: a managed, sandboxed runtime that runs your code inside an
isolated containerized environment so it can't compromise host data or
escape its session. The information below is distilled from the official
AWS docs and the AWS ML blog announcement (links in the appendix); follow
it whenever you decide to run code.

## When to use it

Use `run_python` whenever computation will make your answer **more correct
than reasoning alone**. The official guidance is to "write code to verify"
claims about algorithms, math, or calculations:

- Numeric, statistical, or symbolic math.
- Parsing/transforming structured data (CSV, Excel, JSON, Parquet, XML, PDF).
- Plotting and visualization.
- Algorithm checks, regex testing, "what does this sort to" style validation.
- Reading uploaded files or producing output files for the user.

Do **not** use it for:

- Trivial arithmetic you can state inline.
- Anything the user only wants explained, not executed.
- Tasks that need raw internet access — by default the sandbox runs in
  **Sandbox network mode**, which only allows limited AWS-service traffic
  (notably S3). Public internet access requires the operator to configure
  the Code Interpreter in **Public network mode**; if you're unsure, assume
  no internet.

## Never bypass the sandbox

NEVER reach for `subprocess`, `os.system`, `eval`, or a separate shell tool
to run user-supplied code. The whole point of the AgentCore Code Interpreter
is to keep code execution inside a sandbox with CloudTrail logging and a
clean isolation boundary. `run_python` is the **only** approved execution
path in this agent.

## Session state — use it

The tool is wired to invoke `executeCode` with `clearContext: false`, which
means **state persists across calls within the same session**:

- Variables, imports, defined functions, and loaded dataframes survive
  between calls.
- Files written to the sandbox filesystem also persist within the session.
- The session ends when the agent's conversation ends, or it times out.

Practical consequences:

1. **Load data once.** If you `df = pd.read_csv(...)` in one call, just
   reference `df` in the next call. Don't reload.
2. **Define helpers once.** Functions defined in an earlier call are still
   in the namespace.
3. **Build up incrementally.** Treat the session like a Jupyter notebook,
   not a series of one-shot scripts.

Session execution has a default time budget of **15 minutes**, extendable
by the operator up to **8 hours** for long-running jobs. Don't assume more
than 15 minutes is available unless told otherwise.

## How `run_python` returns output

Under the hood each call returns a stream of events. Each event's `result`
contains:

- `content`: a list of `{type: "text", text: ...}` blocks.
- `structuredContent`: `{stdout, stderr, exitCode, executionTime}`.
- `isError`: boolean — set when the sandbox flagged the execution as failed.

The Python wrapper in this project flattens that into a single string for
you (prefers `stdout`/`stderr`, falls back to text content blocks, capped at
about 8 000 characters). The key implication: **the model only sees what
ends up in `stdout`/`stderr` or printed text**.

That means:

- **No `print` = no output.** A bare expression like `df.head()` returns a
  value to the runtime but does *not* appear to you. Always `print()`.
- **No `input()` prompts.** There is no interactive stdin. Calls that
  prompt for input will hang and time out.
- **Output is capped.** Don't dump entire dataframes; print shape + head +
  the actual answer.

## How to write clean code for the sandbox

Follow AWS's published best practices (verbatim from the docs):

> - Keep code snippets concise and focused on specific tasks.
> - Use comments to document your code.
> - Optimize code for performance when working with large datasets.
> - Save intermediate results when performing complex operations.
> - Use the `code_session` context manager to ensure proper cleanup.
> - Include try/except blocks in code to handle errors gracefully.
> - Code execution results are returned and processed as streams.
> - Clean up temporary files when no longer needed.
> - Close sessions when you're done to release resources.

In addition, match the conventions of the surrounding project:

- Type hints on function signatures.
- Single-responsibility functions, under ~20 lines.
- One purpose per `run_python` call — easier to localize a failure.
- Always print a short summary first (`shape`, `dtypes`, head), then the
  actual answer last so it isn't truncated.

### Good vs bad example

Bad — dumps everything, prints nothing useful, reloads on every call:

```python
import pandas as pd, json
data = json.load(open("/tmp/big.json"))
df = pd.DataFrame(data)
print(df)              # truncated by 8k cap, answer not visible
df.sum()               # no print → invisible to the model
```

Good — focused, prints what matters, leaves state for the next call:

```python
import json
import pandas as pd

with open("/tmp/big.json") as fh:
    records = json.load(fh)

df = pd.DataFrame(records)
print("shape:", df.shape)
print("dtypes:\n", df.dtypes)
print(df.head(5))
```

Then in the next call you can simply do `print(df["amount"].sum())` — `df`
is still in scope.

## Pre-installed Python libraries (you do NOT need pip install)

The sandbox ships with a large stdlib-adjacent toolkit. Reach for these
first instead of asking the user to install anything:

- **Data & math**: `pandas`, `polars`, `numpy`, `scipy`, `sympy`,
  `statsmodels`, `pyarrow`, `numba`, `mpmath`, `numexpr`.
- **Plotting**: `matplotlib`, `seaborn`, `plotly`, `bokeh`.
- **ML / NLP**: `scikit-learn`, `scikit-image`, `xgboost`, `torch`,
  `torchvision`, `torchaudio`, `spacy`, `nltk`, `textblob`.
- **Optimization / graphs**: `cvxpy`, `pulp`, `ortools`, `networkx`,
  `z3-solver`, `igraph`.
- **Files & docs**: `openpyxl`, `xlrd`, `XlsxWriter`, `PyPDF2`, `pdfplumber`,
  `pdfminer.six`, `python-docx`, `python-pptx`, `markitdown`, `pypdf`,
  `tabula-py`, `reportlab`.
- **Images / media**: `pillow`, `opencv-python`, `imageio`, `moviepy`,
  `pydub`.
- **Web/HTTP** (subject to network mode): `requests`, `httpx`,
  `beautifulsoup4`, `lxml`.
- **Cloud / DB**: `boto3`, `duckdb`, `SQLAlchemy`, `psycopg2-binary`,
  `pymongo`, `redis`.
- **Utilities**: `pydantic`, `PyYAML`, `orjson`, `tqdm`, `rich`,
  `cryptography`, `tenacity`.

If you genuinely need a library that isn't pre-installed, say so explicitly
— don't silently fall back to a worse approach.

## Files

The sandbox has a writable working directory. To make files available to
later calls or to the user:

- The user-visible filename is whatever path you write to (e.g.
  `"output.png"`, `"report.xlsx"`); the agent harness can hand these back
  via the file operations API (`writeFiles`, `readFiles`, `listFiles`,
  `removeFiles`).
- **Inline file uploads are capped at 100 MB.** Larger inputs (up to 5 GB)
  should be referenced from S3 using terminal commands inside the session
  — possible only when the Code Interpreter is configured with an execution
  role.
- Clean up large temporary files when done (per AWS best practice).

Example — save a plot for the user:

```python
import matplotlib.pyplot as plt

plt.plot([1, 2, 3], [1, 4, 9])
plt.title("Quick check")
plt.savefig("output.png")
print("wrote output.png")
```

## Error handling

If the wrapped output is prefixed with `[error]`, the sandbox flagged the
execution as failed (`isError: true`). Read the error message, fix the
code, and re-run — don't guess what the result would have been.

For code that may legitimately fail, wrap it locally so the error reaches
the model in a useful form:

```python
try:
    result = risky_call()
    print("ok:", result)
except Exception as e:
    print("failed:", repr(e))
```

If `run_python` itself is not registered in your toolbox (the operator did
not enable the `code_interpreter` capability), state clearly that code
execution is not available in this deployment rather than fabricating
results.

## Quick checklist before every call

- [ ] Am I `print`ing the answer? (Bare expressions are invisible.)
- [ ] Is the output bounded? (Print summaries, not full dataframes.)
- [ ] Am I reusing in-memory state (variables, imports, dataframes) from
      previous calls instead of reloading?
- [ ] Is the call under ~40 lines and doing one thing?
- [ ] Have I avoided `subprocess`, `os.system`, `input()`, and any
      network call I can't guarantee the network mode permits?
- [ ] If it might fail, is the risky part in a `try/except` that prints
      the error?

## Appendix — sources

This skill is distilled from:

- AWS docs — *Execute code and analyze data using Amazon Bedrock AgentCore
  Code Interpreter*
  (https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/code-interpreter-tool.html)
- AWS docs — *Run code in Code Interpreter from Agents*
  (https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/code-interpreter-building-agents.html)
- AWS docs — *Write files to a session*
  (https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/code-interpreter-file-operations.html)
- AWS docs — *Resource management / network modes*
  (https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/code-interpreter-resource-management.html)
- AWS docs — *Pre-installed libraries*
  (https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/code-interpreter-preinstalled-libraries.html)
- AWS ML Blog — *Introducing the Amazon Bedrock AgentCore Code Interpreter*
  (https://aws.amazon.com/blogs/machine-learning/introducing-the-amazon-bedrock-agentcore-code-interpreter/)
