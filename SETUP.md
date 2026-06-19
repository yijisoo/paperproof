# Setup Guide — paperproof

This plugin adds two Claude Code skills:

- **`/fetch-pdfs`** — Download academic PDFs through your institution's EZproxy and attach them to Zotero.
- **`/research-draft`** — End-to-end pipeline from a research question to a verified white paper with PDF-backed citations.

## Prerequisites

### 1. Chrome with the Claude-in-Chrome extension

Install the Claude-in-Chrome MCP extension and make sure it is configured in Claude Code.

**Critical Chrome setting:** Open Chrome → Settings → Downloads → turn **"Ask where to save each file before downloading" OFF**. The skill expects downloads to land silently in your default Downloads folder. If Chrome asks for a location on every download, the automation will stall.

### 2. Zotero

Install [Zotero](https://www.zotero.org/download/) desktop application.

The skill reads your Zotero library to find items without PDFs and writes attachment records directly to the Zotero SQLite database. The Zotero local API (port 23119) must be reachable — Zotero must be running for collection discovery, but **must be closed** during the attachment step (the database is exclusively locked while Zotero is open).

Enable the local API: Zotero → Edit → Preferences → Advanced → Allow other applications on this computer to communicate with Zotero.

### 3. pdftotext

Used to extract text from downloaded PDFs for verification.

```bash
# macOS
brew install poppler

# Debian / Ubuntu
sudo apt install poppler-utils

# Windows (WSL)
sudo apt install poppler-utils
```

### 4. Python 3

`python3` must be available in your PATH. Used for config loading and Zotero attachment. No third-party packages are required.

---

## Configuration

Create the file `~/.paperproof/config.json`:

```json
{
  "proxy_prefix": "https://ezproxy.yourinstitution.edu/login?url=",
  "proxy_style": "query_param",
  "proxy_test_url": "https://doi.org/10.1145/3290605.3300436",
  "zotero_db_path": ""
}
```

### Fields

#### `proxy_prefix` (required)

The base URL of your institution's EZproxy login endpoint. Strip any trailing slash — the skill adds the separator automatically.

How to find it: log into any journal through your library portal and look at the URL bar. The part before the target URL is your proxy prefix.

Examples:
- University of Waterloo: `https://proxy.lib.uwaterloo.ca/login?url=`
- MIT: `https://libproxy.mit.edu/login?url=`
- Stanford: `https://stanford.idm.oclc.org/login?url=`

#### `proxy_style` (required)

How your EZproxy appends the target URL:

| Value | URL shape | When to use |
|---|---|---|
| `"query_param"` | `{prefix}{encoded_target}` | Most institutions — OCLC-standard EZproxy |
| `"path_prefix"` | `{prefix}/_Lib_Proxy_Url/{target}` | Some Asian institutions (e.g., KAIST, NTU) |

If unsure, try `"query_param"` first. If proxy login succeeds but the target page fails to load, try `"path_prefix"`.

#### `proxy_encode_target` (optional, default: `true` for query_param / `false` for path_prefix)

Whether to percent-encode the target URL before appending it to the proxy prefix. Most query_param institutions expect encoding; most path_prefix institutions do not.

Override only if you know your institution deviates from the default:

```json
{
  "proxy_encode_target": false
}
```

#### `proxy_test_url` (optional)

A DOI your institution subscribes to, used during the authentication check step. If omitted, the skill uses a default DOI from CHI 2019 (`10.1145/3290605.3300436`). Set this to a DOI you know your institution has access to:

```json
{
  "proxy_test_url": "https://doi.org/10.1038/s41586-021-03819-2"
}
```

#### `zotero_db_path` (optional)

Absolute path to `zotero.sqlite`. If omitted, the skill auto-detects:
- macOS: `~/Zotero/zotero.sqlite`
- Linux (snap): `~/snap/zotero/*/Zotero/zotero.sqlite`

Set this only if your Zotero data directory is in a non-standard location:

```json
{
  "zotero_db_path": "/data/research/Zotero/zotero.sqlite"
}
```

#### `oa_extra_domains` (optional)

Additional open-access domains that do not need proxying. The skill has built-in entries for arXiv, PubMed Central, SSRN, OpenReview, and common preprint servers. Add institution-specific or field-specific open-access repositories here:

```json
{
  "oa_extra_domains": ["ojs.aaai.org", "proceedings.mlr.press"]
}
```

#### `login_url` (optional)

Override the URL the skill navigates to when checking proxy authentication. Defaults to `proxy_prefix` with a trailing `?` stripped. Set this if your institution's login page has a different structure:

```json
{
  "login_url": "https://ezproxy.yourinstitution.edu/login"
}
```

---

## Example configs

### Standard OCLC EZproxy (most North American universities)

```json
{
  "proxy_prefix": "https://proxy.lib.uwaterloo.ca/login?url=",
  "proxy_style": "query_param",
  "proxy_test_url": "https://doi.org/10.1145/3290605.3300436"
}
```

### Path-prefix style (some Asian institutions)

```json
{
  "proxy_prefix": "https://proxy.kaist.ac.kr",
  "proxy_style": "path_prefix",
  "proxy_encode_target": false,
  "proxy_test_url": "https://doi.org/10.1145/3290605.3300436"
}
```

---

## Failure modes

| Symptom | Likely cause | Fix |
|---|---|---|
| `~/.paperproof/config.json not found` | Config file missing | Create it per instructions above |
| Runner redirects every item to SSO | `storageState.json` missing or session cookies expired | Re-run `node src/login.mjs --session <name>`. Make sure you reach the actual journal article page (not SSO) before closing — see LESSONS.md §1.2. |
| `storageState.json` save fails | login.mjs ran but browser closed before any navigation completed | Reopen with login.mjs; navigate to the proxied article URL it opens; wait for full article load before closing. |
| `chromewebdata` hostname in run log | Chrome can't render the publisher's response | Recipe's `doi_prefixes` should rescue. If not, add the DOI prefix to the relevant recipe. |
| Runner returns `proxy_bypass_unknown_publisher` | Hostname leaves the proxy + no recipe matches the public host | If publisher is APA: known limitation, see APA recipe `skip_reason`. Otherwise, run `recipe_builder.mjs --doi <doi>` to record the page state. |
| Subscription correctly detected but for the wrong reason | has_access marker fired before no_access was checked | Already fixed in runner — no_access markers ALWAYS check first. If you see this, file a bug. |
| Old SICI-style DOI fails (contains `<`, `>`, `;`) | URL not encoded | Recipe should use `{doi_url_safe}` placeholder. If you see a recipe using `{doi}` with old DOIs failing, update the recipe. |
| Auth check fails / redirects to login | Wrong `proxy_prefix` or `login_url` | Confirm proxy URL by logging in manually |
| PDF downloads but renders as login page | Wrong `proxy_style` | Switch between `query_param` and `path_prefix` |
| PDF downloads but renders as login page (query_param) | Encoding mismatch | Set `"proxy_encode_target": false` |
| Attachment script fails: "Zotero is running" | Zotero was open | Close Zotero, then re-run the attachment step |
| `pdftotext: command not found` | poppler not installed | Install poppler (see Prerequisites) |
| Zotero DB not found | Non-standard Zotero location | Set `zotero_db_path` in config |
| `proxy_test_url` page not accessible | Institution doesn't subscribe | Set `proxy_test_url` to a DOI you have access to |
| Runner runs but Chrome window visible on screen | `--headed` was passed, or no `--window-position` arg | Default behavior is off-screen (`--window-position=10000,10000`). Don't pass `--headed` for normal runs. |

---

## Operational lessons

See `LESSONS.md` for the full record. Quick reference:

1. **Session cookies (the #1 gotcha)**: KAIST and similar SSO setups use cookies with no `Expires` field. Persistent context directories on disk don't preserve them; you must export `storageState.json` while the browser is still open. Both `login.mjs` and `runner.mjs` handle this — but if you write a new tool, remember to use `context.storageState({ path })`.
2. **Login canary navigation**: log in by navigating through a real proxied article URL, not just the proxy root. The libra-style per-publisher cookies are only issued after a successful proxied request completes.
3. **Recipe iteration**: when a publisher changes its markup or URL patterns, update the recipe JSON — don't change the runner code. `recipe_builder.mjs` is the recommended way to observe and update.
4. **DOI prefix is NOT publisher**: don't add registrant prefixes (e.g., 10.1037 = APA) as `doi_prefixes` unless you've verified that prefix's articles are actually hosted on the recipe's host. Many APA-registered DOIs are SAGE-published.
