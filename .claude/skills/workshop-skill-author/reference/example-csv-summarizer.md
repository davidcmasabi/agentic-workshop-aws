---
name: csv-summarizer
description: Summarize a CSV blob the user has pasted: schema (column names + inferred types), row count, per-column numeric stats (min / max / mean / stddev), null counts, and 3 sample rows. Triggers on "summarize this CSV", "describe these rows", "what's in this dataset", "stats on this CSV", or any prompt containing CSV-like text (commas + newlines + a header row). Do NOT use for JSON, TSV, or Excel files — those have their own skills if present. Do NOT use for CSVs over ~1 MB — recommend `run_python` directly with pandas instead.
---

# CSV Summarizer

This skill drives `run_python` (Code Interpreter) to produce a structured
summary of a CSV the user has pasted into chat. The agent's job is to
build the right Python script, run it, and return a clean Markdown report.

## Procedure

1. **Confirm you have a CSV blob in chat.** If the user said "summarize
   this CSV" but pasted plain prose, ask for the CSV first. Do not guess.

2. **Call `run_python`** with a script of this shape (substitute the
   variable `CSV_DATA` with the actual pasted text inside a Python
   triple-quoted string):

   ```python
   import csv, io, statistics
   from collections import defaultdict

   CSV_DATA = """<paste the CSV here>"""

   reader = csv.reader(io.StringIO(CSV_DATA))
   rows = list(reader)
   header, data = rows[0], rows[1:]

   cols = defaultdict(list)
   for row in data:
       for h, v in zip(header, row):
           cols[h].append(v)

   def infer_type(values):
       try:
           [float(v) for v in values if v != ""]
           return "numeric"
       except ValueError:
           return "string"

   print(f"Rows: {len(data)}")
   print(f"Columns: {len(header)}")
   for h in header:
       vals = cols[h]
       nulls = sum(1 for v in vals if v == "")
       t = infer_type(vals)
       if t == "numeric":
           nums = [float(v) for v in vals if v != ""]
           print(f"- {h} ({t}): min={min(nums):.2f} max={max(nums):.2f} "
                 f"mean={statistics.mean(nums):.2f} nulls={nulls}")
       else:
           uniq = len(set(vals))
           print(f"- {h} ({t}): unique={uniq} nulls={nulls}")

   print("\nFirst 3 rows:")
   for r in data[:3]:
       print(r)
   ```

3. **Format the response** as a Markdown report with these sections:
   - `## Shape` — row count + column count
   - `## Columns` — bullet list of (name, type, key stats, null count)
   - `## Sample` — 3 rows in a fenced code block

4. **Always cite** that the numbers came from `run_python`. Do not blend
   memorized facts into the response.

## Pitfalls

- Pasting > ~1 MB of CSV into `run_python` will time out. If the user
  says "huge file" or pastes > 10k rows, refuse and suggest they upload
  the file separately and tell the agent the path.
- Don't infer types from the column name alone (`age` is sometimes a
  string). Always infer from the values via the script above.
- If the CSV has no header row, the first row will be treated as one —
  warn the user and offer to retry with `header=None`.
