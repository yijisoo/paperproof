---
name: fetch-pdfs
version: 3.0.0
description: |
  Download full-text PDFs for academic papers using your institution's EZproxy
  via headless Playwright + per-publisher recipes. Two operating modes:
  (1) Collection mode — queries Zotero for items missing PDFs in the named
  collection, fetches headlessly in the background, attaches via deferred SQLite.
  (2) DOI-list mode — accepts a list of {doi, author, year, title} directly;
  writes _doi_downloads.json for use by /research-draft or other callers.
  The runner uses ~/.paperproof/recipes/*.json (per-publisher behavior) and a
  persistent Playwright profile at ~/.paperproof/sessions/<name>/ so the user
  logs in once and subsequent runs reuse the session.
  Voice triggers: "fetch pdfs", "download pdfs", "get full text pdfs".
triggers:
  - fetch pdfs
  - download pdfs
  - get full text
  - download papers
allowed-tools:
  - Bash
  - AskUserQuestion
---

# /fetch-pdfs (v3 — headless runner)

This skill downloads PDFs in a background headless Playwright process driven by
a recipe registry, rather than via the user's foreground Chrome. The user logs
in to their library once; subsequent runs are headless and the user can keep
working.

## Architecture

```
~/.paperproof/
├── config.json              # proxy config (existing)
├── recipes/*.json           # per-publisher recipes (DOI URL patterns,
│                            #   subscription markers, special flows)
├── sessions/<name>/         # Playwright persistent context — login cookies
└── runs/<timestamp>/        # results.json + log.txt per run

~/devel/paperproof/src/
├── runner.mjs               # the headless runner
├── login.mjs                # one-time headed login
├── recipe_builder.mjs       # interactive recipe learning for new publishers
└── recipes/                 # bundled recipes (shipped with plugin)
```

## Prerequisites

- `~/.paperproof/config.json` exists (see `paperproof/SETUP.md`).
- Node.js + Playwright installed in `~/devel/paperproof/` (`npm install` once,
  `npx playwright install chromium` once).
- Bundled recipes available at `~/devel/paperproof/src/recipes/` OR copied to
  `~/.paperproof/recipes/`. The runner checks both; `~/.paperproof/recipes/`
  overrides bundled ones with the same `publisher_id`.

## Step 0: Pre-flight

### 0a. Check for paperproof install

```bash
PAPERPROOF=/Users/yij/devel/paperproof  # or wherever the plugin lives
if [ ! -f "$PAPERPROOF/src/runner.mjs" ]; then
  echo "ERROR: paperproof runner not found. Please run from the paperproof repo."
  exit 1
fi

# Verify Node + Playwright
node --version || { echo "Node.js required"; exit 1; }
[ -d "$PAPERPROOF/node_modules/playwright" ] || (cd "$PAPERPROOF" && npm install playwright)
```

### 0b. Check session cookies exist

```bash
SESSION_NAME=kaist  # or read from config / ask user
SESSION_DIR=~/.paperproof/sessions/$SESSION_NAME
if [ ! -d "$SESSION_DIR/Default" ]; then
  echo "No session found. Run: node $PAPERPROOF/src/login.mjs --session $SESSION_NAME"
  echo "Then re-invoke this skill."
  exit 1
fi
```

If no session: ask the user to run `node $PAPERPROOF/src/login.mjs --session <name>`. A headed Playwright window opens; they log in once.

### 0c. Detect mode

- **Collection mode**: user mentioned a Zotero collection (e.g. "whytree.io"). Continue to Step 1.
- **DOI-list mode**: caller passed `DOI_LIST` and `DEST_SLUG` directly. Skip Steps 1–2; build worklist from `DOI_LIST` and jump to Step 3.

## Step 1: Resolve target collection (collection mode only)

Find the collection in the user's Zotero. Zotero must be running for this step (local HTTP API on port 23119).

```bash
curl -s --max-time 5 "http://localhost:23119/api/users/0/items?limit=1" -H "Zotero-API-Version: 3" > /dev/null \
  || { echo "Zotero not running. Please open Zotero, then retry."; exit 1; }
```

Look up collections by name (paginated, since libraries can have 200+):

```bash
python3 - << 'PY'
import urllib.request, json
def fetch(url):
  req = urllib.request.Request(url); req.add_header("Zotero-API-Version", "3")
  return json.loads(urllib.request.urlopen(req, timeout=10).read())
cols=[]; start=0
while True:
  batch = fetch(f"http://localhost:23119/api/users/0/collections?limit=100&start={start}")
  cols.extend(batch)
  if len(batch) < 100: break
  start += 100
for c in cols:
  if "TARGET_NAME".lower() in c['data']['name'].lower():
    print(f"{c['data']['key']}\t{c['data']['name']}")
PY
```

Match the user's named collection. If ambiguous (multiple matches), use AskUserQuestion to disambiguate.

## Step 2: Build the work list

Query the collection for items without PDF attachments:

```python
# Pseudocode — full version in inline Python below
items = fetch_collection_items(COLLECTION_KEY)
work = []
for item in items:
  d = item['data']
  if d['itemType'] in ('note', 'attachment', 'book'): continue  # skip books and inline notes
  doi = d.get('DOI', '').strip()
  if not doi: continue
  if has_pdf_attachment(d['key']): continue
  work.append({
    'slug': make_slug(d),     # e.g. 'hill-2014-mortality'
    'zotero_key': d['key'],
    'doi': doi,
    'author': d.get('creators', [{}])[0].get('lastName', '?'),
    'year': (d.get('date', '') or '')[:4],
    'title': d.get('title', ''),
  })
```

Save to `~/Downloads/pdfs/<collection-slug>/_worklist.json`. Show the count and confirm with AskUserQuestion if > 5 items.

## Step 3: Run the headless runner

```bash
node $PAPERPROOF/src/runner.mjs \
  --work ~/Downloads/pdfs/<collection-slug>/_worklist.json \
  --out  ~/Downloads/pdfs/<collection-slug>/ \
  --recipes $PAPERPROOF/src/recipes \
  --session ~/.paperproof/sessions/<session-name> \
  > ~/Downloads/pdfs/<collection-slug>/runner.log 2>&1 &
RUNNER_PID=$!
disown $RUNNER_PID
echo "Runner started in background (PID $RUNNER_PID). Tail with:"
echo "  tail -f ~/Downloads/pdfs/<collection-slug>/runner.log"
```

Tell the user:
> "Runner is fetching N PDFs in the background. You can keep working. I'll attach successful downloads to Zotero when it finishes."

The runner produces:
- PDFs in `~/Downloads/pdfs/<collection-slug>/<slug>.pdf`
- Results JSON in `~/.paperproof/runs/<timestamp>/results.json`
- Log in `~/.paperproof/runs/<timestamp>/log.txt`

## Step 4: Attach to Zotero (collection mode)

When the runner completes, generate the Zotero attach script from the template:

```bash
TEMPLATE=$PAPERPROOF/skills/fetch-pdfs/zotero_attach_template.py
RESULTS=~/.paperproof/runs/<timestamp>/results.json
ATTACH_PY=~/Downloads/pdfs/<collection-slug>/_attach.py

# Generate _attach.py with successful (filename, zotero_key) pairs from results
python3 - << PY
import json, os
results = json.load(open("$RESULTS"))
attachments = [(os.path.basename(r['pdf']), r['zotero_key'])
               for r in results if r.get('status') == 'ok' and r.get('pdf') and r.get('zotero_key')]
tpl = open("$TEMPLATE").read()
attach_lines = "".join(f"    {t!r},\n" for t in attachments)
out = tpl.replace('DEST_DIR = "REPLACE_WITH_DEST_DIR"', f'DEST_DIR = "$(realpath ~/Downloads/pdfs/<collection-slug>)"') \
         .replace("ATTACHMENTS = []  # REPLACE_WITH_ATTACHMENTS", f"ATTACHMENTS = [\n{attach_lines}]") \
         .replace('DB_PATH = "REPLACE_WITH_DB_PATH"', 'DB_PATH = "/Users/yij/Zotero/zotero.sqlite"')
open("$ATTACH_PY", "w").write(out)
print(f"Generated {ATTACH_PY} with {len(attachments)} attachments")
PY

# Launch a wait-and-attach monitor (runs when Zotero closes)
cat > ~/Downloads/pdfs/<collection-slug>/_wait_and_attach.sh << SHEOF
#!/bin/bash
while pgrep -x zotero > /dev/null; do sleep 5; done
sleep 3
python3 "$ATTACH_PY"
SHEOF
chmod +x ~/Downloads/pdfs/<collection-slug>/_wait_and_attach.sh
nohup bash ~/Downloads/pdfs/<collection-slug>/_wait_and_attach.sh > ~/Downloads/pdfs/<collection-slug>/_attach.log 2>&1 &
disown $!
```

Tell the user:
> "Run done. N PDFs attached automatically when you close Zotero. Items that failed are listed in the run summary."

## Step 5: Surface unknown publishers and anti-bot walls

### 5a. Unknown publishers (no recipe match)

If the run log contains `no_recipe_match` errors, surface them and offer to invoke recipe_builder for each one:

```bash
grep "no_recipe_match" ~/.paperproof/runs/*/log.txt | sort -u
```

For each unmatched hostname, suggest:
```
node $PAPERPROOF/src/recipe_builder.mjs --doi <example-doi> --save <publisher-id>
```

### 5b. Anti-bot walls (Elsevier CFTS, similar)

Some publishers (notably Elsevier ScienceDirect with Cloudflare Turnstile) detect Playwright as automation and silently refuse PDF delivery — the runner reports `anti_bot_detection` or sees the pdfft URL bounce to `/article/pii/<PII>?ref=cra_js_challenge`.

Headless Playwright (even with stealth plugins) cannot reliably defeat sophisticated anti-bot. The reliable fallback is to drive the user's REAL browser via Claude-in-Chrome MCP for these specific items:

```
For each item that failed with anti_bot_detection:
  1. Open the proxied DOI in the user's Chrome via mcp__claude-in-chrome__navigate
  2. Use mcp__claude-in-chrome__javascript_tool to extract pdfft href + fetch with credentials
  3. Save the blob to ~/Downloads/pdfs/<slug>/
  4. Continue with normal Zotero attachment in Step 4
```

This is slower (1 paper at a time, interactive) but uses a real Chrome session that the publisher trusts. Worked for Naikar 2017 in the May 2026 whytree.io run.

Don't try to engineer around anti-bot detection in the runner itself — the cost/benefit is poor for the volume of papers a research-tools workflow handles.

## Step 6: Final report (similar to v2)

```
PDF Download Report
Collection: <name>  (Zotero key: <coll-key>)
Save folder: ~/Downloads/pdfs/<collection-slug>/
==============================================================
✅ Downloaded ([N]):
   - hill-2014-mortality        → SAGE Psychological Science  (127 KB)
   - pennebaker-2018-expressive → SAGE Perspectives           (141 KB)
   ...

❌ Could not retrieve ([M]):
   - kruglanski-2002-goalsystems  → Elsevier (KAIST no subscription)
   - emmons-1988-conflict         → APA PsycNet (proxy bypass; workarounds listed)
   ...

🆕 Unknown publishers needing recipe (K):
   - psycnet.elsevier.com  → run: recipe_builder.mjs --doi <example>
   ...
```

## Notes

- **No more per-item Claude-in-Chrome calls**: this skill no longer drives the user's foreground browser. All downloads happen via Playwright + the persistent session captured in `storageState.json`.
- **Recipe registry is authoritative**: don't hardcode per-publisher CSS selectors here. Add to `src/recipes/*.json` instead. Recipes can be improved over time without changing skill code.
- **`LESSONS.md` is the cross-cutting memory**: when you encounter a new failure mode that doesn't fit one publisher, capture it in `paperproof/LESSONS.md` (and link the relevant recipe). When recipes need updating, capture the lesson in the recipe's `lessons` array so it's right there with the data.
- **Per-publisher rate limiting**: each recipe carries `rate_limit_seconds` (default 2). The runner respects it.
- **Subscription detection precedence**: no_access markers trump has_access markers (catches the publisher saying "you don't have access" even if a "Download PDF" button is visible). See LESSONS.md §4.1.
- **Session cookie gotcha**: KAIST (and most EZproxies) use session cookies that don't persist across Playwright processes via persistent context alone. The login flow writes `storageState.json` incrementally; runner loads from it. See LESSONS.md §1.1.
- **Login MUST navigate through a real proxied article**, not just the proxy root, otherwise libra's per-publisher cookies don't get issued. See LESSONS.md §1.2.
- **Chrome's headless-shell has no PDF viewer**: use full chromium with off-screen window (`--window-position=10000,10000`) instead. See LESSONS.md §2.1.
- **chromewebdata is recoverable**: when Chrome lands at `chrome-error://chromewebdata`, the recipe still matches via `doi_prefixes` and constructs a synthetic proxied hostname. See LESSONS.md §2.2.
- **Books still skipped**: `itemType: book` items are filtered out in Step 2 — books are not accessible via institutional journal subscriptions.
- **APA PsycNet proxy bypass**: APA forcibly redirects out of EZproxy domains. The bundled APA recipe has `known_issues: ["proxy_bypass"]` and `skip_with_reason`; the runner short-circuits without trying network calls. Workarounds (Google Scholar author archives, ILL, ResearchGate) are documented in the recipe.
- **DOI prefix ≠ publisher**: do not assume DOI registrant prefix maps cleanly to a publisher recipe. 10.1037 is APA's registrant but covers SAGE-published journals too. See LESSONS.md §6.1.
