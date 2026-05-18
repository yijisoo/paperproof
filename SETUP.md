# Setup Guide — research-tools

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

Create the file `~/.research-tools/config.json`:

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
| `~/.research-tools/config.json not found` | Config file missing | Create it per instructions above |
| Auth check fails / redirects to login | Wrong `proxy_prefix` or `login_url` | Confirm proxy URL by logging in manually |
| PDF downloads but renders as login page | Wrong `proxy_style` | Switch between `query_param` and `path_prefix` |
| PDF downloads but renders as login page (query_param) | Encoding mismatch | Set `"proxy_encode_target": false` |
| Attachment script fails: "Zotero is running" | Zotero was open | Close Zotero, then re-run the attachment step |
| `pdftotext: command not found` | poppler not installed | Install poppler (see Prerequisites) |
| Zotero DB not found | Non-standard Zotero location | Set `zotero_db_path` in config |
| `proxy_test_url` page not accessible | Institution doesn't subscribe | Set `proxy_test_url` to a DOI you have access to |
