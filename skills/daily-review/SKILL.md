---
name: daily-review
description: >
  Nightly unattended Zotero library-maintenance routine. Walks the entire
  library in recently-modified order, marks each entry `metadata-reviewed`, and
  records a dated report — skipping already-reviewed items so it never revisits
  them. Designed to run via Claude Desktop Cowork while you sleep. This is the
  skeleton pass (issue #3): metadata correction (#4), PDF gap-fill (#5), and
  nightly scheduling (#6) layer on top. Voice triggers: "run daily review",
  "review my zotero library".
---

# daily-review (nightly skeleton pass)

Marks Zotero items reviewed in `dateModified` DESC order and writes a dated
report. Read `~/.claude/CLAUDE.md` → "Zotero + academic-PDF workflow" first —
**all rules there are binding**: stored copies only, never the cloud MCP, DB
writes need Zotero closed + `VACUUM INTO` backup + dry-run, deletions via the
UI only. This pass only *adds a tag*, so it is the safest possible write, but it
follows the same path so the later write-heavy slices inherit it.

State lives under `~/.paperproof/daily-review/` (kept under `~/.paperproof/`
for now; rename tracked in TODOS.md):

```
~/.paperproof/daily-review/
├── review-ledger.json       # itemKey -> {reviewed_date, dateModified_snapshot}
├── reports/<YYYY-MM-DD>.md   # processed, auto-applied corrections, PDFs, errors
├── pending-corrections.md    # corrections queued for /review-corrections (#7)
├── needs-login.md            # paywalled/missing PDFs to grab interactively
├── lessons.md                # read at start, appended on every surprise
└── backups/zotero-<YYYY-MM-DD>.sqlite
```

## Metadata correction (issue #4)

For each item with a DOI, the run fetches CrossRef + OpenAlex and compares them
against the Zotero record:

- **Auto-applied (Tier A):** scalar fields (title, year, venue, volume, issue,
  pages) where CrossRef and OpenAlex agree with each other and both disagree
  with Zotero. Logged old→new in the report.
- **Queued for review:** single-source disagreements, author-name edits (never
  auto-applied), and anything on a DOI-less but PDF-backed item. Written to
  `pending-corrections.md` (deduped per item+field) for the `/review-corrections`
  day-session (#7).

Intentional boundaries: items with **neither a DOI nor a PDF** are never
touched; **case-only / whitespace-only** differences are not treated as
corrections (avoids library-wide churn); **DOI-less title-search matching** is a
deferred follow-up, so DOI-less items are currently tagged but not corrected.

## Preview the worklist (read-only, anytime)

Zotero can stay open only if it is not holding the exclusive lock; if this
errors with "database is locked", quit Zotero first.

```bash
PYTHONPATH=<repo>/src python3 -m daily_review.cli \
  --db ~/Zotero/zotero.sqlite \
  --ledger ~/.paperproof/daily-review/review-ledger.json \
  --limit 50
```

## Run the nightly pass

The Python core (`daily_review.nightly`) does **backup → dry-run on a copy →
live run in one atomic transaction**. Quitting and relaunching Zotero is the
wrapper's job (you have standing permission for it). Do exactly this:

1. Determine today's date once and pass it in (`--date`) — never derive dates
   inside the run.
2. **Quit Zotero**: `osascript -e 'quit app "Zotero"'`, then poll
   `pgrep -x zotero` until it returns nothing.
3. **Run** (this backs up, dry-runs against a copy, then writes live):
   ```bash
   PYTHONPATH=<repo>/src python3 -m daily_review.nightly \
     --db ~/Zotero/zotero.sqlite \
     --state-dir ~/.paperproof/daily-review \
     --date <YYYY-MM-DD> \
     --limit 200        # bound the batch until scheduling/self-limit lands (#6)
   ```
4. **Relaunch Zotero**: `open -a Zotero`.
5. Read the report at `~/.paperproof/daily-review/reports/<YYYY-MM-DD>.md`.

## Resumability & atomicity

- The whole batch is one transaction. If the run is interrupted before commit,
  nothing is written and the ledger is untouched — the next run redoes that
  batch cleanly.
- The ledger snapshot is the item's `dateModified` *after* the tag write, so if
  you later annotate or edit a reviewed item (bumping `dateModified`), it
  re-appears in the worklist for another pass.
- Re-running with no new/edited items processes nothing.

## PDF gap-fill (issue #5)

Missing PDFs are fetched with the existing `/fetch-pdfs` runner (OA + paywalled
via the KAIST session) and attached as **stored copies** (linkMode=0, real bytes
in `~/Zotero/storage/<KEY>/`, storageHash + storageModTime). The fetch transport
is the runner; daily-review emits its worklist and attaches its results. Full
nightly procedure with PDF fetch:

1. **Quit Zotero** (`osascript -e 'quit app "Zotero"'`, poll `pgrep -x zotero`).
2. **Emit the gap worklist** (read-only — PDF-less items, in review order, that
   have a DOI):
   ```bash
   PYTHONPATH=<repo>/src python3 -m daily_review.nightly \
     --db ~/Zotero/zotero.sqlite --state-dir ~/.paperproof/daily-review \
     --date <YYYY-MM-DD> --limit 200 --emit-gaps /tmp/dr-gaps.json
   ```
3. **Run the fetch-pdfs runner** over that worklist, reusing the KAIST session
   (the user logged in at ~22:30; this only reuses cookies, never credentials):
   ```bash
   node <repo>/src/runner.mjs --work /tmp/dr-gaps.json --out /tmp/dr-pdfs \
     --recipes <repo>/src/recipes --session ~/.paperproof/sessions/kaist \
     # writes ~/.paperproof/runs/<ts>/results.json
   ```
4. **Run the pass, attaching from the results** (backup → dry-run → live):
   ```bash
   PYTHONPATH=<repo>/src python3 -m daily_review.nightly \
     --db ~/Zotero/zotero.sqlite --state-dir ~/.paperproof/daily-review \
     --date <YYYY-MM-DD> --limit 200 --fetch-results ~/.paperproof/runs/<ts>/results.json
   ```
5. **Relaunch Zotero** (`open -a Zotero`).

Behavior: each fetch attempt's outcome is recorded in the report; **scanned PDFs**
(<500 non-whitespace chars from `pdftotext`) are attached but flagged
`scanned_unverifiable` and **not counted as fetched**; items the runner couldn't
get (paywalled/not-found) are appended to `needs-login.md` for an interactive
session. No session-keepalive — attempts are logged and `lessons.md` accumulates
the pattern over time (per the PRD decision).

Without `--fetch-results`, the run does metadata + tagging only (no PDF fetch).

## Nightly scheduling (issue #6)

Runs **locally via `launchd`**, not Cowork — Cowork is a cloud sandbox and can't
reach the local Zotero DB / app / KAIST session. Hybrid design: a shell wrapper
runs the deterministic atomic pipeline; `claude -p` (subscription-billed via a
`setup-token` OAuth token) only summarises afterward, read-only. Two agents
(22:30 KAIST login, 23:00 run) with full setup steps in
[`launchd/README.md`](launchd/README.md). Each run is bounded by `--limit` until
a hard 06:00 self-limit lands in code.
