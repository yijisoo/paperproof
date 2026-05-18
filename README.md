# research-tools

[![CI](https://github.com/yijisoo/research-tools/actions/workflows/test.yml/badge.svg)](https://github.com/yijisoo/research-tools/actions/workflows/test.yml)

A Claude Code plugin that downloads institutional PDFs through your university's EZproxy and verifies research claims against the actual text of the papers — not summaries, not paraphrases, the actual text.

## Is this for you?

**Required:**
- macOS or Linux (Windows not supported)
- [Zotero](https://www.zotero.org/download/) desktop app installed
- Institutional EZproxy access — a university library subscription (most universities worldwide use EZproxy)
- Chrome with the [Claude-in-Chrome](https://github.com/nicepkg/claude-in-chrome) browser extension

If you don't have institutional EZproxy access, `/fetch-pdfs` won't work — but `/research-draft` will still run on open-access papers (arXiv, PubMed Central, PMLR, OpenReview, etc.).

## What makes this different

Other Claude Code research tools verify that DOIs exist. This one verifies that your claims are supported by verbatim text in the actual PDF.

The "whoa" moment: a research draft where every empirical claim is backed by a verbatim extract from the paper that supports it — or flagged as unverified if the PDF doesn't contain it. No hallucinated statistics. No paraphrased misattributions.

The full pipeline (`/research-draft`):
1. Web search → draft with `[@slug]` citations
2. CrossRef resolution → real DOIs → Zotero collection
3. PDF download through your institution's EZproxy → attached to Zotero
4. Zotero metadata corrected from PDF text and CrossRef
5. Claim-by-claim verification: each claim extracted against the verbatim PDF passage that supports or contradicts it
6. Expert review → triage report: ACTION REQUIRED / REVIEW RECOMMENDED / NO ACTION NEEDED

## Quick start

1. **Chrome:** Settings → Downloads → turn "Ask where to save each file before downloading" **OFF** (required — without this, PDF downloads stall waiting for a save dialog)
2. **Create** `~/.research-tools/config.json` with your institution's EZproxy URL (see [Configuration](#configuration) below)
3. **Install** Zotero and enable the local API: Edit → Preferences → Advanced → "Allow other applications on this computer to communicate with Zotero"
4. **Install** pdftotext: `brew install poppler` (macOS) or `sudo apt install poppler-utils` (Linux)
5. Full setup walkthrough: [SETUP.md](SETUP.md)

## Configuration

Create `~/.research-tools/config.json`.

How to find your `proxy_prefix`: log into any journal through your library portal and look at the URL bar. The part before the target article URL is your prefix.

### Standard EZproxy (most North American and European universities)

```json
{
  "proxy_prefix": "https://proxy.lib.uwaterloo.ca/login?url=",
  "proxy_style": "query_param",
  "proxy_test_url": "https://doi.org/10.1145/3290605.3300436"
}
```

### Path-prefix style (some Asian institutions, e.g. KAIST, NTU)

```json
{
  "proxy_prefix": "https://proxy.kaist.ac.kr",
  "proxy_style": "path_prefix",
  "proxy_encode_target": false,
  "proxy_test_url": "https://doi.org/10.1145/3290605.3300436"
}
```

Full config reference with all optional fields: [SETUP.md](SETUP.md).

## Skills

**`/fetch-pdfs`** — Download PDFs for your Zotero collection (or a list of DOIs) through your institution's EZproxy. Two modes: collection mode (finds items without PDFs) and DOI-list mode (used by `/research-draft`).

**`/research-draft`** — End-to-end pipeline: research question → verified white paper with PDF-backed citations. Takes 30–90 minutes depending on the number of citations and how many are paywalled.

## License

MIT
