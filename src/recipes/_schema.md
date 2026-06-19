# Recipe schema

A recipe describes how to download PDFs from a publisher's site. One JSON file per publisher in this directory; the runner loads all of them and matches by hostname.

```json
{
  "publisher_id": "string (kebab-case, file basename)",
  "name": "Human-readable publisher name",
  "hostname_patterns": [
    "exact hostnames or simple-glob patterns (* allowed)",
    "e.g. 'journals.sagepub.com', 'journals-sagepub-com.*'"
  ],
  "subscription_check": {
    "has_access_markers": [
      "selector:CSS_SELECTOR  (passes if element exists)",
      "text:STRING            (passes if substring in body innerText)"
    ],
    "no_access_markers": [
      "text:does not subscribe",
      "selector:.subscription-required"
    ]
  },
  "pdf_strategies": [
    {
      "method": "url_pattern",
      "template": "https://{host}/doi/pdf/{doi}",
      "description": "navigate or fetch+blob from this URL"
    },
    {
      "method": "url_pattern",
      "template": "https://{host}/doi/epdf/{doi}",
      "description": "fallback if first fails"
    },
    {
      "method": "click_selector",
      "selector": "a.pdf-download-btn-link",
      "description": "click the page's own PDF button"
    },
    {
      "method": "special_flow",
      "flow_id": "elsevier_s3_pdfft",
      "description": "use the hardcoded ScienceDirect S3 PDF fetch flow"
    }
  ],
  "rate_limit_seconds": 3,
  "known_issues": [
    "proxy_bypass",
    "scan_only_common",
    "captcha_present"
  ],
  "strategy_when_known_issue": {
    "proxy_bypass": "skip_with_reason",
    "captcha_present": "fall_through_to_recipe_builder"
  },
  "verified_at": "YYYY-MM-DD",
  "verified_examples": [
    {"doi": "10.xxx/yyy", "result": "ok|no_subscription|failed", "size_kb": 127}
  ]
}
```

## `{host}` and `{doi}` substitution

- `{host}` — replaced with `location.hostname` of the page we landed on after navigating to the proxied DOI.
- `{doi}` — the raw DOI without `https://doi.org/` prefix.
- `{doi_encoded}` — URL-encoded DOI (use when the publisher embeds the slash differently).

## Strategy ordering

Strategies are tried in order. First one to produce a valid PDF (`%PDF-` magic byte + non-empty pdftotext) wins. If all fail, the runner records `failed: {all_strategies_failed}` for that item and continues.

## Subscription detection

Both `has_access_markers` and `no_access_markers` are checked. Precedence:
1. If any `no_access_markers` matches → `no_subscription` (don't try strategies).
2. If `has_access_markers` is non-empty and none match → `unknown_access` (try strategies but flag the result).
3. Otherwise → proceed with strategies.

## Known issues

- `proxy_bypass`: publisher's pages redirect out of the EZproxy. Strategies will fail; recipe should set `strategy_when_known_issue.proxy_bypass: "skip_with_reason"`.
- `scan_only_common`: PDFs are often image-only with no text layer. The runner will still save them but flag `scan_only: true`.
- `captcha_present`: CAPTCHAs interrupt automated flows. Default: fall through to recipe_builder which surfaces in foreground for human resolution.
