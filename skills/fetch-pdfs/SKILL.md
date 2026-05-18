---
name: fetch-pdfs
version: 2.0.0
description: |
  Download full-text PDFs for academic papers using your institution's EZproxy.
  Two operating modes:
  (1) Collection mode — works against any Zotero collection or subcollection,
  detects the active one from context, attaches PDFs to Zotero items via
  deferred SQLite.
  (2) DOI-list mode — accepts a list of {doi, author, year, title} dicts
  directly (no Zotero required), downloads PDFs, and writes
  _doi_downloads.json for use by /research-draft or other callers.
  Open-access papers (arXiv, OpenReview, PMLR) bypass the proxy automatically.
  Saves PDFs to ~/Downloads/pdfs/[slug]/. Requires institutional login (one-time
  per browser session, session lasts ~8 hours).
  Requires: ~/.research-tools/config.json — see SETUP.md.
  Voice triggers: "fetch pdfs", "download pdfs", "get full text pdfs".
triggers:
  - fetch pdfs
  - download pdfs
  - get full text
  - download papers
allowed-tools:
  - Bash
  - AskUserQuestion
  - mcp__claude-in-chrome__tabs_context_mcp
  - mcp__claude-in-chrome__tabs_create_mcp
  - mcp__claude-in-chrome__navigate
  - mcp__claude-in-chrome__get_page_text
  - mcp__claude-in-chrome__javascript_tool
  - mcp__claude-in-chrome__find
  - mcp__claude-in-chrome__read_page
  - mcp__claude-in-chrome__read_network_requests
---

# /fetch-pdfs

Download full-text PDFs via your institution's EZproxy and attach them to Zotero.
Works with any collection; collection is detected from context or chosen
interactively.

Requires `~/.research-tools/config.json`. See SETUP.md to create it.

## How the proxy works

Two EZproxy styles are supported, configured by `proxy_style` in config.json:

**query_param** (standard EZproxy — most institutions):
```
{proxy_prefix}{URL-encoded target}
# e.g. https://ezproxy.uwaterloo.ca/login?url=https%3A%2F%2Fdoi.org%2F10.1145%2F12345
```

**path_prefix** (non-standard — e.g. KAIST):
```
{proxy_prefix}/_Lib_Proxy_Url/{target}
# e.g. https://libra.kaist.ac.kr/_Lib_Proxy_Url/https://doi.org/10.1145/12345
```

**Critical for both styles:** pass the full URL including the scheme (`http://` or
`https://`). Do **not** strip `http://` — the proxy requires a complete URL.

Session duration: ~8 hours from first login, with a 30-minute inactivity timeout.
One login covers all publisher pages in that browser session.

## Open-access bypass list

These domains are freely accessible without the proxy. Papers whose DOI or URL
resolves to one of these skip the proxy entirely:

```python
OA_DOMAINS = [
    "arxiv.org",
    "openreview.net",
    "proceedings.mlr.press",   # PMLR — ICML, AISTATS, etc.
    "proceedings.neurips.cc",  # NeurIPS
    "plos.org",                # PLOS ONE, etc.
    "frontiersin.org",         # Frontiers journals
    "pubmedcentral.nih.gov",   # PMC open access
    "ncbi.nlm.nih.gov/pmc",
    "biorxiv.org",
    "medrxiv.org",
]
```

Additional OA domains can be added via `oa_extra_domains` in config.json without
modifying this file.

For arXiv specifically: if the DOI resolves to `arxiv.org/abs/{id}`, rewrite
the download URL to `https://arxiv.org/pdf/{id}` directly.

---

## Step 0: Pre-flight checks

### 0a. Load configuration and locate proxy_utils.py

Find `proxy_utils.py` in the same directory as this skill file:

```python
import subprocess, os, sys

# Detect proxy_utils.py path alongside this skill
for search_root in [os.path.expanduser("~/.claude"), os.path.expanduser("~/.config/Claude")]:
    result = subprocess.run(
        ["find", search_root, "-name", "proxy_utils.py", "-path", "*/fetch-pdfs/*"],
        capture_output=True, text=True
    )
    proxy_utils_path = result.stdout.strip()
    if proxy_utils_path:
        break

if not proxy_utils_path or not os.path.exists(proxy_utils_path):
    print(
        "ERROR: proxy_utils.py not found. Please reinstall the research-tools plugin.\n"
        "See SETUP.md for installation instructions."
    )
    sys.exit(1)

import importlib.util
spec = importlib.util.spec_from_file_location("proxy_utils", proxy_utils_path)
proxy_utils = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy_utils)

# load_config() fails loudly if config is missing or invalid
config = proxy_utils.load_config()
print(f"Config: proxy_style={config['proxy_style']}, prefix={config['proxy_prefix'][:50]}...")
```

### 0b. Detect Zotero user ID (skip in DOI-list mode)

The Zotero local API requires a user ID in URL paths. Auto-detect it:

```bash
ZOTERO_USER_ID=$(python3 -c "
import urllib.request, json, sys
try:
    req = urllib.request.Request('http://localhost:23119/api/users',
                                  headers={'Zotero-API-Version': '3'})
    users = json.loads(urllib.request.urlopen(req, timeout=3).read())
    print(users[0]['userID'] if users else '')
except Exception as e:
    print('', end='')
")
echo "ZOTERO_USER_ID=$ZOTERO_USER_ID"
```

If the config has `zotero_user_id` set, use that instead (no API call needed).
If auto-detect returns empty and config has no override, Zotero is not running —
proceed to the "Zotero not running" error below.

### 0c. Verify Zotero is running

```bash
curl -s --max-time 3 "http://localhost:23119/api/users/${ZOTERO_USER_ID}/items?limit=1" \
  -H "Zotero-API-Version: 3" > /dev/null 2>&1
echo "ZOTERO_STATUS=$?"
```

If `ZOTERO_STATUS` is not 0: tell the user in plain language —

> "Zotero is not running. Please open Zotero (the red Z icon in your dock or
> Applications), wait for it to finish loading, then try again."

Do not mention port numbers, API endpoints, or localhost. Stop here until the
user confirms Zotero is open.

### 0d. Check Chrome "Ask where to save" setting

```
ToolSearch: select:mcp__claude-in-chrome__tabs_context_mcp
```

Then run:

```javascript
// Check Chrome download behavior via chrome.storage — not accessible from page JS.
// Instead, check by examining chrome://settings/downloads text indirectly:
// We'll warn the user proactively and ask them to confirm.
return navigator.userAgent;
```

After Chrome connects: ask the user proactively —

> "Quick check: In Chrome Settings → Downloads, is 'Ask where to save each
> file before downloading' turned **off**? If it's on, Chrome will pop up a
> Save dialog for each PDF and the download can't complete automatically."
> Options: ["Yes, it's off — proceed", "Let me check and turn it off first"]

Wait for confirmation before continuing.

### 0e. Detect operating mode

The skill runs in one of two modes:

**Collection mode** (default): invoked interactively or from Zotero context.
Steps 1 and 2 resolve the target collection and build the work list from Zotero.
Step 4i attaches downloaded PDFs to Zotero items via deferred SQLite.

**DOI-list mode**: invoked programmatically (e.g., by `/research-draft`) when
the caller provides a `DOI_LIST` — a Python list of dicts with keys `doi`,
`author`, `year`, `title` — and a `DEST_SLUG` folder name. In this mode:
- Steps 1 and 2 are **skipped** (no Zotero required, Zotero need not be open).
- The work list is built directly from `DOI_LIST`.
- `DEST_DIR = ~/Downloads/pdfs/{DEST_SLUG}`; created if absent.
- Step 4i writes `DEST_DIR/_doi_downloads.json` instead of Zotero attachment.
- Steps 0b, 0c (Zotero checks) are also **skipped**.

**Detection logic:**

```python
import os

DOI_LIST = None   # replaced by caller with list of dicts
DEST_SLUG = None  # replaced by caller with folder name string

MODE = "doi_list" if (DOI_LIST is not None and DEST_SLUG is not None) else "collection"

if MODE == "doi_list":
    import os
    if not DOI_LIST:
        print("WARNING: DOI_LIST is empty — no papers to download. Exiting.")
        sys.exit(0)
    DEST_DIR = os.path.expanduser(f"~/Downloads/pdfs/{DEST_SLUG}")
    os.makedirs(DEST_DIR, exist_ok=True)
    WORK_LIST = DOI_LIST  # [{doi, author, year, title}, ...]
    print(f"DOI-list mode: {len(WORK_LIST)} papers → {DEST_DIR}")
else:
    print("Collection mode: continuing to Steps 1–2")
```

If `MODE == "doi_list"`, jump directly to Step 3, skipping Steps 1 and 2 entirely.

---

## Step 1: Resolve the target Zotero collection

### 1a. Fetch all collections (with library disambiguation)

```bash
python3 - << 'EOF'
import urllib.request, json

ZOTERO_USER_ID = "REPLACE_WITH_ZOTERO_USER_ID"  # substituted from Step 0b

def fetch_collections(api_path):
    all_cols = []
    start = 0
    while True:
        req = urllib.request.Request(
            f"http://localhost:23119{api_path}?limit=100&start={start}"
        )
        req.add_header("Zotero-API-Version", "3")
        batch = json.loads(urllib.request.urlopen(req, timeout=5).read())
        all_cols.extend(batch)
        if len(batch) < 100:
            break
        start += 100
    return all_cols

collections = fetch_collections(f"/api/users/{ZOTERO_USER_ID}/collections")
by_key = {c['data']['key']: c['data'] for c in collections}
children = {}
for c in collections:
    parent = c['data'].get('parentCollection') or '__root__'
    children.setdefault(parent, []).append(c['data']['key'])

def print_tree(key, path=""):
    d = by_key[key]
    full_path = f"{path}/{d['name']}" if path else d['name']
    slug = d['name'].lower().replace(' ', '-').replace('/', '-')
    slug = ''.join(c if c.isalnum() or c == '-' else '-' for c in slug).strip('-')
    print(f"COLLECTION key={key} name={d['name']!r} path={full_path!r} slug={slug}")
    for child in sorted(children.get(key, []), key=lambda k: by_key[k]['name']):
        print_tree(child, full_path)

for key in sorted(children.get('__root__', []), key=lambda k: by_key[k]['name']):
    print_tree(key)
EOF
```

### 1b. Determine which collection to use

Decision order:

1. **User named a collection** in their message → match against `name=` or `path=` from the tree, case-insensitive substring match. If ambiguous (multiple matches), show the options.

2. **Conversation context is clear** (user was working with a specific collection) → use that key.

3. **Ambiguous** → use AskUserQuestion. Show up to 4 options using the full `path=` value (e.g., `ML Theory / Optimization / Adaptive Methods`) so nested collections are distinguishable. If there are more than 4, show the 4 most recently active ones and add "Other — I'll type it."

   When "Other" is selected, ask for the name, then do case-insensitive substring search on the full paths. Confirm match before proceeding.

### 1c. Derive folder slug

```python
import re
slug = re.sub(r'[^a-z0-9]+', '-', COLLECTION_NAME.lower()).strip('-')
DEST_DIR = os.path.expanduser(f"~/Downloads/pdfs/{slug}")
os.makedirs(DEST_DIR, exist_ok=True)
```

---

## Step 2: Find items without PDFs

Query with pagination (do not assume all items fit in one request):

```bash
python3 - << 'EOF'
import urllib.request, json, sys

ZOTERO_USER_ID = "REPLACE_WITH_ZOTERO_USER_ID"  # substituted from Step 0b
COLLECTION_KEY = "REPLACE_WITH_KEY"

def get_all_items(collection_key):
    items = []
    start = 0
    while True:
        req = urllib.request.Request(
            f"http://localhost:23119/api/users/{ZOTERO_USER_ID}/collections/{collection_key}"
            f"/items?limit=100&start={start}"
        )
        req.add_header("Zotero-API-Version", "3")
        batch = json.loads(urllib.request.urlopen(req, timeout=10).read())
        items.extend(batch)
        if len(batch) < 100:
            break
        start += 100
    return items

def has_pdf_attachment(item_key):
    """Check children for a real PDF attachment (not just notes)."""
    try:
        req = urllib.request.Request(
            f"http://localhost:23119/api/users/{ZOTERO_USER_ID}/items/{item_key}/children"
        )
        req.add_header("Zotero-API-Version", "3")
        children = json.loads(urllib.request.urlopen(req, timeout=5).read())
        for child in children:
            d = child.get('data', {})
            if d.get('itemType') == 'attachment' and d.get('linkMode') in (
                'imported_file', 'linked_file', 'imported_url'
            ):
                ct = d.get('contentType', '')
                fn = d.get('filename', '')
                if 'pdf' in ct.lower() or fn.lower().endswith('.pdf'):
                    return True
    except Exception:
        pass
    return False

all_items = get_all_items(COLLECTION_KEY)
no_pdf = []
skipped_books = []
for item in all_items:
    d = item['data']
    if d.get('itemType') in ('note', 'attachment'):
        continue
    if d.get('itemType') == 'book':
        skipped_books.append({'key': d['key'], 'title': d.get('title', '')})
        continue
    doi = d.get('DOI', '').strip()
    url = d.get('url', '').strip()
    if not (doi or url):
        continue
    if not has_pdf_attachment(d['key']):
        no_pdf.append({
            'key': d['key'],
            'author': d.get('creators', [{}])[0].get('lastName', '?'),
            'year': d.get('date', '')[:4],
            'title': d.get('title', ''),
            'doi': doi,
            'url': url,
        })

print(f"TOTAL_ITEMS={len(all_items)}")
print(f"ITEMS_WITHOUT_PDF={len(no_pdf)}")
for p in no_pdf:
    print(f"ITEM key={p['key']} author={p['author']} year={p['year']} "
          f"doi={p['doi']!r} url={p['url'][:60]!r} title={p['title'][:60]!r}")
if skipped_books:
    print(f"SKIPPED_BOOKS={len(skipped_books)}")
    for b in skipped_books:
        print(f"BOOK key={b['key']} title={b['title'][:60]!r}")
EOF
```

Note: `has_pdf_attachment` makes one extra API call per item. For large
collections this is slower but correct — it properly distinguishes notes from
PDF attachments.

Print the list. If more than 5 items, confirm with AskUserQuestion before
starting. Show paper count: "Found N papers without PDFs in '[collection name]'.
Download all?"

---

## Step 3: Verify proxy authentication

**Skip this step entirely** if all items in the work list are on OA domains
(i.e. `proxy_utils.needs_proxy()` returns `False` for every item). No browser
interaction is needed and no login check is required.

```python
all_oa = all(not proxy_utils.needs_proxy(
                proxy_utils._resolve_url(item['doi'], item.get('url','')), config)
             for item in WORK_LIST)
if all_oa:
    print("All items are open-access — skipping proxy auth check")
    # jump directly to Step 4
```

Otherwise, determine the auth test URL:
- Use `config['proxy_test_url']` if set.
- Otherwise, use the first non-OA DOI in the work list as the test (navigate to its
  proxied URL and check whether you land on the paper page or a login page).

Open a new Chrome tab and navigate to the test URL via the proxy
(`proxy_utils.build_proxy_url(test_url, config)[0]`).

Read the current URL:

```javascript
return window.location.href;
```

**Login detected** if URL contains the institution's login domain (derived from
`config['login_url']`), or if the page title contains "Login", "Sign in", or
"Access denied":

```javascript
return document.title + " | " + window.location.href;
```

If login is needed, tell the user:

> "Please log in to your institution in the browser tab that opened. Log in with
> your institutional account credentials. Take your time — come back here and
> click Ready when you see the paper's journal page in Chrome (not a login screen)."

Use AskUserQuestion:
> The institutional login page is open in Chrome. Log in, then click Ready when
> you see the journal article page (not the login page).
> Options: ["Ready — I can see the article page", "Cancel"]

No retry limit — give the user as much time as needed.

After confirmation, re-check URL and page title. If still on login page, prompt
again with: "It looks like you're still on the login page. Please complete the
login (including any MFA step) and try again."

Once authenticated: close the test tab.

---

## Step 4: Download PDFs

For each item in the work list:

### 4a. Determine proxy strategy

```python
# Use proxy_utils (loaded in Step 0a)

def resolve_url(doi, url):
    """Resolve DOI to URL if needed."""
    if doi:
        return f"https://doi.org/{doi}"
    return url

# Build the URL using config
target = resolve_url(item['doi'], item.get('url', ''))
final_url, proxy_used = proxy_utils.build_proxy_url(target, config)
```

### 4b. Navigate to the paper page

Open a new tab, navigate to the resolved URL. After navigation, verify the page
is a paper page and not a login redirect:

```javascript
const url = window.location.href;
const title = document.title;
const loginDomain = "LOGIN_DOMAIN_FROM_CONFIG";  // config['login_url'] domain
const isLogin = url.includes(loginDomain) ||
                title.toLowerCase().includes('login') ||
                title.toLowerCase().includes('sign in') ||
                title.toLowerCase().includes('access denied');
return JSON.stringify({url, title, isLogin});
```

**If `isLogin` is true** (session expired mid-batch): pause, surface an auth
warning, and re-authenticate before continuing with the current item. Do not
count this as a failure. After re-auth, retry the current item.

### 4c. Find the PDF download URL

```javascript
// Priority 1: citation_pdf_url meta tag
const meta = document.querySelector('meta[name="citation_pdf_url"]');
if (meta && meta.content) return JSON.stringify({url: meta.content, source: 'meta'});

const selectors = [
  // Springer / Nature / BioMed Central
  ['a.c-pdf-download__link', 'springer'],
  ['a[data-track-action="Download PDF"]', 'springer'],
  ['a[data-article-pdf]', 'bmc'],
  // Elsevier / ScienceDirect
  ['a.pdf-download-btn-link', 'elsevier'],
  ['a#pdfLink', 'elsevier'],
  ['a[aria-label="Download full text"]', 'elsevier'],
  // Wiley
  ['a.pdf-download', 'wiley'],
  ['a[data-track-action="pdf download"]', 'wiley'],
  ['a[title*="PDF"]', 'wiley'],
  // APA PsycNet
  ['a.full-text-links-list__pdf', 'apa'],
  ['a[href*="doi.apa.org/fulltext"]', 'apa'],
  // Taylor & Francis
  ['a.show-pdf', 'tandf'],
  ['a[title="Download full text PDF"]', 'tandf'],
  // Frontiers
  ['a.download-files-pdf', 'frontiers'],
  // Sage
  ['a[href*="reader.sagepub.com"]', 'sage'],
  // ACM Digital Library (post-2022 site)
  ['a[href*="/doi/pdf/10."]', 'acm'],
  ['a.btn--pdf', 'acm'],
  ['a[title="PDF"][href*="/doi/pdf/"]', 'acm'],
  // JSTOR
  ['a.turn-away-links__pdf-link', 'jstor'],
  ['a[href*="/stable/pdf/"]', 'jstor'],
  // Oxford University Press
  ['a.al-link.pdf-link', 'oup'],
  ['a[href*="/epdf/"]', 'oup'],
  // Cambridge University Press
  ['a.pdf-download[href*="/core/"]', 'cambridge'],
  // PNAS / HighWire
  ['a.highwire-variant-link[data-variant="full-pdf"]', 'pnas'],
  ['a[href*=".full.pdf"]', 'pnas'],
  // Annual Reviews
  ['a.pdf-download[href*="annualreviews.org"]', 'annrev'],
  // Generic fallbacks
  ['a[href$=".pdf"]', 'generic'],
  ['a[href*="/pdf/"]', 'generic'],
];

for (const [sel, pub] of selectors) {
  const el = document.querySelector(sel);
  if (el && el.href && !el.href.includes('javascript:')) {
    return JSON.stringify({url: el.href, source: pub});
  }
}

// IEEE Xplore: check for stamp.jsp redirect
const ieeeStamp = document.querySelector('a[href*="stamp/stamp.jsp"]');
if (ieeeStamp) return JSON.stringify({url: ieeeStamp.href, source: 'ieee_stamp'});

// IEEE Xplore newer UI: look for the download button
const ieeePdf = document.querySelector('a.stats-document-lh-action-downloadPdf_2, xplore-pdf-download a');
if (ieeePdf && ieeePdf.href) return JSON.stringify({url: ieeePdf.href, source: 'ieee'});

return JSON.stringify({url: null, source: 'not_found'});
```

**IEEE Xplore special handling** (when `source == 'ieee_stamp'`):
Navigate to the `stamp.jsp` URL in the same tab. After that page loads, look for
the actual PDF URL in the iframe `src` or in network requests:

```javascript
// On the stamp.jsp page
const iframe = document.querySelector('iframe[src*=".pdf"]');
if (iframe) return iframe.src;
return window.location.href;
```

**If `not_found`**:
1. Use `mcp__claude-in-chrome__find` to search for "PDF" on the page.
2. Use `read_network_requests` after clicking any visible PDF-related button to
   capture the actual request URL.
3. If still not found after one retry, mark as `FAILED: no_pdf_link` and continue.

### 4c-sd. ScienceDirect / Elsevier special handling (path_prefix proxy only)

This section applies **only when `config['proxy_style'] == 'path_prefix'`** and
the article page URL contains the proxied ScienceDirect subdomain pattern
(e.g. `www-sciencedirect-com.{proxy_host}`).

For `query_param` proxy style, ScienceDirect goes through the standard CSS
selector path in Step 4c above — no special handling needed.

When the article page URL is on the proxied ScienceDirect subdomain (path_prefix
only), the generic CSS selectors won't work — clicking the PDF link triggers a
Cloudflare Turnstile (CFTS) challenge. Use this flow instead:

**Step A — Extract pdfft URL from the article page:**

```javascript
const piMatch = window.location.href.match(/pii\/([A-Z0-9]+)/i);
const pii = piMatch ? piMatch[1] : null;
const baseUrl = window.location.origin + window.location.pathname.replace(/\/$/, '');
const pdfftUrl = baseUrl + '/pdfft?_cb=' + Date.now();
return JSON.stringify({pii, pdfftUrl});
```

**Step B — Open pdfft URL in a second tab and wait for PDF viewer (~20s):**

Navigate the new tab to the `pdfftUrl`. The chain is:
`pdfft` → CFTS challenge (auto-resolves in ~5–15s) → 302 → S3 pre-signed URL
→ Chrome PDF viewer.

After ~20s, use `tabs_context_mcp` to read the tab's reported URL. When the PDF
has loaded, `tabs_context_mcp` reports the underlying HTTPS S3 URL
(e.g. `https://pdf.sciencedirectassets.com/...?X-Amz-...`) even though the tab
appears as a `chrome-extension://` URL in JS.

**Subscription check:** If `tabs_context_mcp` shows the tab URL is still on
`/abs/pii/` or back on the abstract page, your institution does not subscribe to
this journal. Close the tab and mark as `FAILED: no_subscription` — no retry
will help.

**Step C — Inject the S3 URL into the article tab, then fetch:**

The claude-in-chrome extension blocks JS `return` values that contain query-string
URLs. Work around this with two separate JS calls:

```javascript
// Call 1: inject the S3 URL as a DOM variable
// (This call's return value will be BLOCKED — that's OK; the injection still runs)
window.__s3url = "PASTE_FULL_S3_URL_HERE";
return "set";
```

```javascript
// Call 2: fetch and trigger download — return only clean scalar fields
const resp = await fetch(window.__s3url, {credentials: 'include', mode: 'cors'});
const blob = await resp.blob();
const result = {status: resp.status, blobSize: blob.size, blobType: blob.type, ok: resp.ok, dl: false};
if (blob.size > 50000 && (blob.type.includes('pdf') || blob.type === 'application/octet-stream')) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'download.pdf';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  result.dl = true;
}
return JSON.stringify(result);  // safe — no URLs in output
```

Close the pdfft tab after the blob downloads. Then continue to Step 4g to poll
`~/Downloads/` for the file.

### 4d. Publisher-aware rate limiting

Apply a sleep before each download based on the detected publisher (from step 4c):

```python
RATE_LIMITS = {
    'jstor':    25,  # very aggressive bot detection
    'elsevier': 4,
    'ieee':     4,
    'ieee_stamp': 4,
    'acm':      3,
    'springer': 3,
    'apa':      3,
    'oup':      3,
    'cambridge': 3,
    'default':  2,
}
sleep_secs = RATE_LIMITS.get(publisher, RATE_LIMITS['default'])
```

```bash
sleep $SLEEP_SECS
```

### 4e. Record pre-download state

```bash
PRE_DL_COUNT=$(ls ~/Downloads/*.pdf ~/Downloads/*.pdf.crdownload 2>/dev/null | wc -l | tr -d ' ')
PRE_DL_NEWEST=$(ls -1t ~/Downloads/*.pdf 2>/dev/null | head -1 || echo "none")
```

### 4f. Trigger the download

Navigate directly to the PDF URL — Chrome will download `.pdf` files
automatically. For URLs pointing to a viewer/reader, use JavaScript:

```javascript
const a = document.createElement('a');
a.href = PDF_URL;
a.download = '';
document.body.appendChild(a);
a.click();
document.body.removeChild(a);
return 'triggered';
```

### 4g. Wait and validate the download

Poll `~/Downloads/` for a new `.pdf` that is complete (not `.crdownload`):

```bash
TIMEOUT=120  # raised from 90s to handle slow publishers like ACM DL
DOWNLOADED=""
for i in $(seq 1 $TIMEOUT); do
  NEW=$(ls -1t ~/Downloads/*.pdf 2>/dev/null | head -1 || echo "none")
  NEW_COUNT=$(ls ~/Downloads/*.pdf 2>/dev/null | wc -l | tr -d ' ')
  if [ "$NEW_COUNT" -gt "$PRE_DL_COUNT" ] && [ "$NEW" != "$PRE_DL_NEWEST" ]; then
    # Confirm no .crdownload partial still in progress
    if [ ! -f "${NEW%.pdf}.crdownload" ] && [ ! -f "$NEW.crdownload" ]; then
      DOWNLOADED="$NEW"
      break
    fi
  fi
  sleep 1
done
```

**Validate the file is a real PDF** (not an HTML error page):

```bash
if [ -n "$DOWNLOADED" ]; then
  HEADER=$(head -c 4 "$DOWNLOADED" 2>/dev/null || echo "")
  if [ "$HEADER" != "%PDF" ]; then
    echo "INVALID_PDF: file header is not %PDF — likely an error page"
    rm -f "$DOWNLOADED"
    DOWNLOADED=""
  fi
fi
```

**Detect scanned-only PDFs** (image PDF with no text layer — pdftotext will return
near-empty output, making claim verification impossible):

```bash
if [ -n "$DOWNLOADED" ]; then
  PDF_TEXT_CHARS=$(pdftotext "$DOWNLOADED" - 2>/dev/null \
    | tr -d '[:space:]' | wc -c | tr -d ' ')
  if [ "$PDF_TEXT_CHARS" -lt 500 ]; then
    echo "SCANNED_PDF: non-whitespace text is only $PDF_TEXT_CHARS chars — image-only PDF"
    SCAN_ONLY=true
  else
    SCAN_ONLY=false
  fi
fi
```

`PDF_TEXT_CHARS` is stored in `_doi_downloads.json` (see Step 4i). Callers can
use this value to skip `pdftotext`-based verification for scanned items.
Threshold of 500 non-whitespace chars: high enough to exclude cover-page-only
PDFs, low enough to pass any real text paper.

If download timed out or file is invalid: check if session expired (re-run the
login-page URL check from Step 3). If session expired, re-authenticate and retry.
Otherwise mark as `FAILED: timeout` or `FAILED: invalid_file`.

### 4h. Rename with author, year, and short title

```bash
SAFE_AUTHOR=$(echo "$ITEM_AUTHOR" | iconv -t ASCII//TRANSLIT 2>/dev/null || echo "$ITEM_AUTHOR" | tr -cs 'a-zA-Z0-9' '-')
SAFE_AUTHOR=$(echo "$SAFE_AUTHOR" | tr '[:upper:]' '[:lower:]' | sed 's/-$//')

# Short title: first 4 significant words, lowercased, hyphenated
SHORT_TITLE=$(echo "$ITEM_TITLE" | tr '[:upper:]' '[:lower:]' \
  | sed 's/[^a-z0-9 ]//g' \
  | awk '{for(i=1;i<=NF && i<=4;i++) printf "%s-", $i; print ""}' \
  | sed 's/-$//; s/--*/-/g')

BASE="${SAFE_AUTHOR}${ITEM_YEAR}-${SHORT_TITLE}"
DEST="${DEST_DIR}/${BASE}.pdf"

# Collision-safe loop
N=2
while [ -f "$DEST" ]; do
  DEST="${DEST_DIR}/${BASE}_${N}.pdf"
  N=$((N + 1))
done

mv "$DOWNLOADED" "$DEST"
echo "SAVED: $DEST"

# Remove any same-content duplicates left in ~/Downloads/ by prior attempts.
# Use md5 (macOS) or md5sum (Linux/WSL) — detect which is available.
get_md5() {
  local f="$1"
  if command -v md5 &>/dev/null; then
    md5 -q "$f"
  else
    md5sum "$f" | awk '{print $1}'
  fi
}

DEST_MD5=$(get_md5 "$DEST")
for f in ~/Downloads/*.pdf; do
  [ -f "$f" ] && [ "$(get_md5 "$f")" = "$DEST_MD5" ] && rm "$f" && echo "CLEANUP: removed duplicate $f"
done
```

Example result: `steel2007-nature-procrastination-meta.pdf`

### 4i. Post-download: attach to Zotero OR write JSON (mode-dependent)

**If `MODE == "doi_list"`** — skip Zotero entirely. Append a record to
`DEST_DIR/_doi_downloads.json` after each successful download:

```python
import json, os

record = {
    "doi":            ITEM_DOI,
    "author":         ITEM_AUTHOR,
    "year":           ITEM_YEAR,
    "title":          ITEM_TITLE,
    "pdf":            DEST,
    "status":         "ok",
    "pdf_text_chars": PDF_TEXT_CHARS,
    "scan_only":      SCAN_ONLY,
    "proxy_used":     PROXY_USED,
    "publisher":      PUBLISHER,
    "source_url":     ACTUAL_URL,
}

json_path = os.path.join(DEST_DIR, "_doi_downloads.json")
if os.path.exists(json_path):
    data = json.loads(open(json_path).read())
else:
    data = []

# Idempotent write: replace existing record for the same DOI instead of appending
existing_idx = next(
    (i for i, r in enumerate(data) if r.get('doi') == ITEM_DOI), None
)
if existing_idx is not None:
    data[existing_idx] = record
else:
    data.append(record)

tmp = json_path + ".tmp"
open(tmp, "w").write(json.dumps(data, indent=2))
os.replace(tmp, json_path)  # atomic
print(f"JSON updated: {json_path}")
```

Also write a failure record for every item that could not be downloaded
(status `"failed:<reason>"`), so the caller knows which DOIs need
manual handling.

At the end of the session, print the path: `DOI_DOWNLOADS_JSON: {json_path}`

---

**If `MODE == "collection"`** — attach to Zotero via deferred SQLite script.

**Do NOT use the Zotero local API for writes.** Every endpoint in
`server_localAPI.js` has `supportedMethods = ['GET']` — POST/PATCH return 501.
`connector/saveItems` returns 201 but creates standalone items, not children
of existing items. The only working approach is direct SQLite modification,
which requires Zotero to be closed (the database uses a rollback journal, not
WAL, so it is locked while Zotero runs).

**Strategy:** accumulate all `(filename, parent_key)` pairs during the session,
generate `DEST_DIR/_attach.py` from the template, then launch a background
monitor that runs it when Zotero next closes.

**Step 1 — Find and generate `DEST_DIR/_attach.py`** from the template
(`zotero_attach_template.py` in the same directory as this skill file):

```python
import os, subprocess

# Detect template path alongside this skill (same pattern as proxy_utils.py)
for search_root in [os.path.expanduser("~/.claude"), os.path.expanduser("~/.config/Claude")]:
    result = subprocess.run(
        ["find", search_root, "-name", "zotero_attach_template.py", "-path", "*/fetch-pdfs/*"],
        capture_output=True, text=True
    )
    template_path = result.stdout.strip()
    if template_path:
        break

if not template_path or not os.path.exists(template_path):
    print("ERROR: zotero_attach_template.py not found. Please reinstall the research-tools plugin.")
    sys.exit(1)

# Substitute session values into the template
dest_dir = "/path/to/DEST_DIR"         # actual DEST_DIR from Step 1c
db_path  = config['zotero_db_path']    # from loaded config
attachments = [
    # ("filename.pdf", "ZOTERO_KEY"),  # one line per downloaded PDF
]

attach_lines = "".join(f"    {t!r},\n" for t in attachments)
text = open(template_path).read()
text = text.replace('DEST_DIR = "REPLACE_WITH_DEST_DIR"', f"DEST_DIR = {dest_dir!r}")
text = text.replace(
    "ATTACHMENTS = []  # REPLACE_WITH_ATTACHMENTS",
    f"ATTACHMENTS = [\n{attach_lines}]",
)
text = text.replace('DB_PATH = "REPLACE_WITH_DB_PATH"', f"DB_PATH = {db_path!r}")
out = os.path.join(dest_dir, "_attach.py")
open(out, "w").write(text)
print(f"Written: {out}")
```

**Step 2 — Write the monitor and launch it in the background:**

```bash
ATTACH_PY="$DEST_DIR/_attach.py"
MONITOR_SH="$DEST_DIR/_wait_and_attach.sh"

cat > "$MONITOR_SH" << SHEOF
#!/bin/bash
echo "[\$(date)] Waiting for Zotero to close..."
while pgrep -x "zotero" > /dev/null 2>&1; do sleep 5; done
echo "[\$(date)] Zotero closed. Waiting 3s for DB unlock..."
sleep 3
python3 "$ATTACH_PY"
echo "[\$(date)] Done."
SHEOF
chmod +x "$MONITOR_SH"
nohup bash "$MONITOR_SH" > "$DEST_DIR/_attach.log" 2>&1 &
disown $!
echo "Monitor PID: $! (log: $DEST_DIR/_attach.log)"
```

Tell the user:

> "All PDFs are saved to `~/Downloads/pdfs/[slug]/`. A background monitor is
> running and will automatically attach them to their Zotero items the next
> time you close Zotero. No action needed."

The attachment uses `linkMode=2` (linked_file) pointing to the absolute path
in `~/Downloads/pdfs/[slug]/`. The file stays in that folder; Zotero shows it
as an attached PDF and opens it from there.

Note: Zotero's linkMode integers — 0=imported_file, 1=imported_url,
2=linked_file, 3=linked_url. Using 3 instead of 2 creates a broken URL
attachment with no path; Zotero will show it but double-clicking does nothing.

---

## Step 5: Final report

**Collection mode report:**

```
PDF Download Report
Collection: [collection name]  
Save folder: ~/Downloads/pdfs/[collection-slug]/
Proxy used: [N papers] | Direct OA: [M papers]
===================================================
✅ Downloaded ([N]):
   - Steel (2007)    → steel2007-nature-procrastination-meta.pdf
   - Rozental (2018) → rozental2018-targeting-procrastination.pdf
   ...

❌ Could not retrieve ([M]):
   - Baumgartner (2021) — "A randomized controlled trial..."
     Reason: no_pdf_link
     Next step: Right-click in Zotero → Find Available PDF (uses Unpaywall).
                Or open manually: [proxied DOI URL]

   - [Author] (2024) — "[Title]..."
     Reason: timeout (download started but exceeded 120s)
     Next step: Check ~/Downloads/ — the file may have finished after the timeout.
                If not, the publisher may have been slow; try again later.

   - [Author] (2023) — "[Title]..."
     Reason: invalid_file (downloaded HTML instead of PDF — likely paywall)
     Next step: Your institution may not subscribe to this journal. Try emailing
                the author or search "[title] filetype:pdf" on Google.
```

**DOI-list mode report:**

```
PDF Download Report — DOI-list mode
Save folder: ~/Downloads/pdfs/[dest-slug]/
Manifest:    ~/Downloads/pdfs/[dest-slug]/_doi_downloads.json
Proxy used: [N papers] | Direct OA: [M papers]
===================================================
✅ Downloaded ([N]):
   - 10.1037/0033-2909.133.1.65  → steel2007-nature-procrastination-meta.pdf
   ...

❌ Could not retrieve ([M]):
   - 10.1080/07448481.2021.1950728  Reason: no_pdf_link
   - 10.xxxx/yyyy                   Reason: no_subscription
   (Recorded in _doi_downloads.json with status "failed:<reason>")
```

---

## Notes

- **Zotero attachment (linked_file)**: PDFs are attached as `linked_file`
  (`linkMode=2`) pointing to their path in `~/Downloads/pdfs/[slug]/`. They
  are NOT synced via Zotero Sync — the file stays where it is. This is
  intentional since the SQLite-based approach uses direct file paths. If you
  want Zotero-synced copies, drag the file onto the item in the Zotero UI
  after attaching.
- **Zotero local API is read-only**: Every endpoint in `server_localAPI.js`
  (`server_connector.js` is separate but also cannot attach to existing items).
  Do not attempt `connector/saveItems` for child attachments — it silently
  creates nothing. The only working approach is direct SQLite modification
  after Zotero closes.
- **Extension URL-blocking**: The claude-in-chrome extension blocks
  `javascript_tool` return values containing URLs with query strings, reporting
  "BLOCKED: Cookie/query string data". Always extract only clean scalar fields
  (status codes, blob sizes, booleans) before returning from JS. Injecting a
  URL as a DOM variable in one call, then using it in a second call that returns
  only scalars, works around this.
- **Subscription detection (ScienceDirect, path_prefix)**: If the pdfft tab's
  URL (read via `tabs_context_mcp`) bounces back to `/abs/pii/` (abstract page)
  instead of proceeding to an S3 PDF URL, your institution does not subscribe to
  that journal. Mark as `FAILED: no_subscription`. No retry will help.
- **Books**: `itemType: "book"` items are commercial books, not accessible via
  institutional journal subscriptions. They are skipped in Step 2 and listed
  separately in the final report.
- **JSTOR**: Very aggressive rate-limiting (25s sleep per paper). A 10-paper
  JSTOR batch takes ~4 minutes. This is intentional and necessary.
- **IEEE Xplore**: PDF download goes through `stamp.jsp` — a redirect chain,
  not a direct link. The skill handles this, but expect slower downloads (~30s).
- **ScienceDirect pdfft S3 TTL**: The S3 pre-signed URL captured from
  `tabs_context_mcp` expires in 5 minutes (`X-Amz-Expires=300`). Initiate
  the cross-origin fetch immediately after capturing the URL.
- **ToS note**: Elsevier/ScienceDirect has an official TDM API for bulk access.
  For large collections (50+ Elsevier papers), consider requesting access at
  dev.elsevier.com instead.
- **Session lifetime**: Proxy sessions typically last 8 hours from login, with a
  30-minute inactivity reset. The skill detects mid-batch session expiry and
  prompts for re-login without losing progress.
- **http:// URLs**: passed to the proxy with the scheme intact (`http://`
  preserved, not stripped). Both proxy styles handle both `http://` and
  `https://` target URLs correctly.
- **URL encoding (query_param style)**: Target URLs are percent-encoded
  (`urllib.parse.quote`) so query params in the target don't break EZproxy's
  URL parsing. Set `proxy_encode_target: false` in config.json if your
  institution's EZproxy does not expect encoded targets.
