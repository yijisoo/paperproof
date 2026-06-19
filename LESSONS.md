# Lessons learned — paperproof

Operational and architectural lessons accumulated from real-world testing. Pair this with the per-publisher `lessons` arrays in `src/recipes/*.json`.

Last updated: 2026-05-19, after first end-to-end test against the whytree.io collection (14 items, 7 successful PDF fetches, 2 correctly detected as no_subscription, 2 correctly skipped as proxy_bypass, 3 fail modes documented).

---

## 1. Session management (the hardest part)

### 1.1 Many EZproxies use session cookies that don't survive process boundaries

KAIST's SSO + libra proxy emits its core auth cookies (`JSESSIONID`, `ASPSESSIONIDSCTTSDDS`, `LIB3PRX_SESSID`, `authTk`) with no `Expires` field — they're **session cookies** that live only in browser memory.

Playwright's persistent context directory (`launchPersistentContext(dir)`) writes Chromium's on-disk cookie store. Session cookies are NOT written to that store; they're cleared when the browser process exits. So if `login.mjs` ends and `runner.mjs` starts fresh, the persistent context is loaded but the session cookies are gone — the runner gets a fresh-browser experience and is bounced back to SSO.

**Fix in code**: `login.mjs` saves `context.storageState({ path: 'storageState.json' })` on every `framenavigated` event. `storageState.json` is a JSON snapshot that includes session cookies. `runner.mjs` loads from `storageState.json` via `browser.newContext({ storageState })`. Session cookies come back to life that way.

**Generalizable**: any tool that uses Playwright for institutional access should use `storageState` JSON, not persistent context, for cross-process session handoff.

### 1.2 Login must navigate THROUGH a real proxied article, not just the proxy root

KAIST's libra proxy issues per-publisher session cookies. Logging in at `https://libra.kaist.ac.kr` alone gets you only the SSO + libra cookies. To get e.g. `.dl-acm-org.libra.kaist.ac.kr` cookies (which authorize ACM access), the browser must complete a request through that publisher's proxied subdomain.

**Fix in code**: `login.mjs` navigates to a known-good DOI through the proxy (`https://libra.kaist.ac.kr/_Lib_Proxy_Url/https://doi.org/10.1145/3290605.3300436` — an ACM CHI paper). The user has to actually see the article page load before closing the window. The post-login cookie inspection verifies `libra.kaist.ac.kr` cookies exist; if absent, warn and abort.

**Generalizable**: pick a "canary" DOI from your home institution's subscription list, route login through it, verify post-login cookies cover both the proxy host AND at least one publisher's proxied subdomain.

### 1.3 Sessions are publisher-scoped, not collection-scoped

The KAIST libra cookies that get set are publisher-by-publisher. After logging in via ACM, the runner could fetch other ACM papers without re-auth, but the first SAGE / Wiley / etc. fetch in a session still triggers a per-publisher cookie issuance. That's normal and works automatically — the SSO cookie carries through.

**Mitigation**: if a long batch run starts hitting auth pages mid-stream, re-run `login.mjs` to refresh cookies. The script doesn't currently detect mid-batch auth failures (TODO).

---

## 2. Headless mode and Chrome's PDF viewer

### 2.1 `chromium-headless-shell` has no PDF viewer

Playwright's default headless mode uses `chromium-headless-shell` — a stripped-down build with no PDF viewer extension. When a server returns a direct PDF response (Content-Type: application/pdf), the shell shows `chrome-error://chromewebdata` instead of rendering it. The runner's hostname detection then sees `chromewebdata` and fails recipe matching.

**Fix in code**: `runner.mjs` uses `headless: false` with `--window-position=10000,10000` (off-screen) instead. This is the full chromium binary, which does have a PDF viewer. The user can keep working — the window exists but isn't visible.

**Generalizable**: for any Playwright workflow that touches PDFs, default to full chromium (offscreen) rather than headless shell.

### 2.2 chromewebdata is still a possibility for some publishers

Even with full chromium, some publishers (Springer, T&F for older content) sometimes return content that Chrome can't render under proxied headless-ish conditions. Cause unclear — likely a Content-Type or Disposition quirk that interacts with how the proxy wraps responses.

**Fix in code**: `runner.mjs` has a DOI-prefix fallback. If the hostname is `chromewebdata` or no recipe matches by hostname, the runner tries matching by DOI prefix (`doi_prefixes` field in each recipe). When matched, it constructs a synthetic proxied hostname from the recipe's canonical hostname pattern (`link.springer.com` → `link-springer-com.libra.kaist.ac.kr`) and runs URL-pattern strategies against that host. Validation by `%PDF-` magic byte ensures we don't write garbage.

This rescued Lind 2003 (Springer) and Zimmerman 2002 (T&F) which both landed at chromewebdata initially.

**Generalizable**: include `doi_prefixes` in every recipe. DOI registrants are stable — `10.1007/` is always Springer, `10.1080/` is always Tandfonline, etc. The synthetic-host construction works as long as the proxy follows a predictable naming pattern (replace `.` with `-` and append proxy host).

---

## 3. Race conditions and timing

### 3.1 Redirect-only hosts cause "Execution context was destroyed"

Some hosts exist solely to redirect (Elsevier's `linkinghub-elsevier-com` JS-redirects to `www-sciencedirect-com`). If the runner's `page.evaluate` runs before the JS redirect fires, the evaluation throws "Execution context was destroyed, most likely because of a navigation".

**Fix in code**: `runner.mjs` has a `REDIRECT_HOSTS` list. After page.goto, if the current hostname matches a redirect-only host, the runner does `waitForLoadState('networkidle', 15s)` + 2s buffer before reading the DOM.

**Generalizable**: maintain a list of known redirect-only hosts. When detected, give them time to settle. The same pattern likely applies to other publishers' linking-only domains (Springer Link sometimes redirects, OUP's link-resolver, etc.).

### 3.2 Navigation timeout should be 30s, not 60s

Long timeouts make failures slow and the user's wait worse. 30s is enough for any real publisher page; if it times out, the page is probably going to fail anyway and continuing with `page.url()` is the right call.

**Fix in code**: page.goto uses `timeout: 30_000` and the runner continues with the current URL on timeout (rather than throwing). This catches half-loaded pages where DNS or render hung but the URL has updated.

---

## 4. Subscription detection

### 4.1 No-access markers MUST trump has-access markers

Many publisher pages show "Download PDF" or "View PDF" UI even when the user is unauthorized — the button just leads to a paywall. Subscription detection that only checks for the presence of access markers gets fooled.

**Fix in code**: `runner.mjs:checkSubscription()` checks `no_access_markers` FIRST. If any matches → `no_subscription`, abort. Only if no no-access markers match does it check has_access markers.

**Verified**: Kruglanski 2002 (Elsevier ScienceDirect) shows "View PDF" button but body text contains "does not subscribe". Order matters: detected correctly as `no_subscription`.

### 4.2 "subscription_check: unknown" is a valid outcome

If neither has_access nor no_access markers fire (because the page rendered weirdly or the publisher's markup changed), the result is `unknown` — and the runner proceeds to try URL strategies anyway. The validation step (`%PDF-` magic byte + non-empty pdftotext) is the final gate.

This handles publisher-page-render-failures gracefully — even when subscription_check can't conclude, we may still grab the PDF via direct URL.

---

## 5. DOI encoding and URL templates

### 5.1 Old SICI-style DOIs have illegal URL chars

Pre-2000 Wiley DOIs use the Serial Item and Contribution Identifier (SICI) format with characters that aren't valid in URL paths:

```
10.1002/1097-4679(196404)20:2<200::AID-JCLP2270200203>3.0.CO;2-U
                                  ^ ^                ^      ^
                                  < >                ;      <- these are not URL-safe
```

`encodeURIComponent` over-encodes (it encodes `/`); a naive raw substitution leaves the chars unescaped.

**Fix in code**: `{doi_url_safe}` placeholder in the template language. It encodes `<>;"#?&%` but preserves `/` for path-segment DOIs. Wiley recipe now uses `{doi_url_safe}` instead of `{doi}`.

**Generalizable**: use `{doi_url_safe}` everywhere by default; it's a no-op for modern DOIs and only kicks in for legacy ones.

### 5.2 The runner's 3 DOI placeholder variants

- `{doi}` — literal DOI, no encoding. Use only when you know the DOI is URL-safe (rare; mostly for old patterns).
- `{doi_url_safe}` — encode chars illegal in URL paths, preserve slashes. **Default choice**.
- `{doi_encoded}` — full `encodeURIComponent`. Use when the DOI must be a single URL-segment (e.g., a query param value).

---

## 6. Publisher behaviors that surprised me

### 6.1 DOI registrant prefix ≠ publisher

The `10.1037` prefix is registered by APA, but APA assigns DOIs to journals published by other entities (e.g., Review of General Psychology is published by SAGE but has 10.1037 DOIs). So a DOI starting with 10.1037 is NOT a reliable indicator that the article is on PsycNet.

**Implication**: do not use the 10.1037 prefix as a `doi_prefixes` value on the APA recipe. Let hostname matching after DOI redirect do the work.

### 6.2 Some IOS Press journals are syndicated through SAGE

The Journal of Alzheimer's Disease (Sutin 2021) is published by IOS Press but the KAIST proxy routed it through a SAGE-hosted version. The SAGE recipe matched and fetched correctly. The IOS Press recipe is there as a fallback for content that's actually on content.iospress.com.

**Implication**: don't assume "DOI → primary publisher → recipe" is a clean mapping. Always let the post-redirect hostname decide.

### 6.3 Some publishers' "modern" platforms don't have very old PDFs

Wiley's onlinelibrary.wiley.com doesn't have downloadable PDFs for some pre-1990 articles even when the journal is in your subscription. The article page shows abstract + "Request reprint" only.

**Implication**: for old-paper failures, before chasing recipe bugs, check the article landing page manually. The system can't synthesize a PDF that the publisher doesn't host.

---

## 7. APA PsycNet and the proxy_bypass pattern

### 7.1 APA forcibly leaves your proxy

APA PsycNet detects EZproxy URL patterns and redirects the user to the public `psycnet.apa.org` domain. The Chrome tab sees a 302 chain that ends OUT of the proxy host. No amount of cookie wizardry fixes this — APA is intentionally hostile to EZproxy-style access.

**Fix in recipe**: APA recipe has `known_issues: ["proxy_bypass"]` + `strategy_when_known_issue: { proxy_bypass: "skip_with_reason" }`. The runner short-circuits without network calls.

**Generalizable**: the `known_issues` + `skip_with_reason` pattern handles any publisher with hard structural blocks (paywalls that detect proxy, IP-restricted to a different range, etc.). Document workarounds in the recipe's `skip_reason` field so the final report tells the user what to do.

### 7.2 Workarounds that actually work for APA papers

In rough priority order:
1. **ResearchGate** — search by title, click "Request full text" on the author's profile. Most APA classics are there; response time varies (days to weeks).
2. **Google Scholar author-archived PDFs** — search `"<exact title>" filetype:pdf`. .edu domains often surface a self-archived author copy.
3. **Inter-library loan via KAIST library** — free for KAIST affiliates, ~3-5 day turnaround.
4. **Direct email to first author** — works surprisingly often for older work where the author is still active.

---

## 8. What to do when a recipe is wrong

When a recipe fails on a publisher you know should work:

1. **Run `recipe_builder.mjs --doi <example>`** in headed mode. It opens the page, observes selectors and markers, and emits a starter recipe JSON.
2. **Compare with the existing recipe**. Look for changed CSS classes, new subscription-banner text, moved PDF endpoints.
3. **Update the recipe's `verified_examples`** to record the failure (`result: "failed"` with a note about the symptom).
4. **Update the recipe's `lessons`** with what you learned.
5. **Bump `verified_at`** to today.
6. **Run the runner against a single-item worklist** to confirm the fix before committing.

Commit recipe changes separately from runner-code changes. Recipes are data; the runner is structure. Mixing them obscures what changed.

---

## 9. Things the system still doesn't handle well

Open items observed during testing (and what would solve them):

- **Elsevier ScienceDirect anti-bot wall (Naikar 2017)**: investigated 2026-05-19. Even with the network-listener S3 capture, the page-extracted pdfft URL (with required `md5=` param), proper session cookies, and full Chromium (not headless-shell), Elsevier's Turnstile-based anti-bot detects Playwright and silently redirects pdfft → `/article/pii/<PII>?ref=cra_js_challenge&fr=RR-16` instead of S3. **Direct fetch of pdfft via `context.request.get()` returns HTTP 403 + 835KB of Turnstile HTML.** A real Chrome (Claude-in-Chrome MCP) successfully gets the PDF for the same DOI under the same KAIST session — so this is automation detection, not access control. Mitigations: (a) drive Claude-in-Chrome MCP for stubborn Elsevier items; (b) integrate `playwright-extra` + stealth plugin to mask automation signals; (c) accept and surface as `failed:anti_bot` in the report so the user knows to retrieve manually.
- **Mid-batch session expiry**: when a long run hits the 30-min inactivity SSO timeout, the runner doesn't notice and just reports failures. Add a periodic auth-probe (every 10 minutes navigate to the proxy_test_url and check it doesn't bounce to SSO).
- **Older paywalled content**: Crumbaugh 1964 (Wiley) failed all URL patterns. Worth investigating whether Wiley exposes a `/cms/asset/<asset-id>/pdf` URL for ancient content.
- **Reynolds 1988 (T&F)**: also returned empty body for all patterns. T&F may have a legacy URL pattern for the original print articles.

---

## 10. Cross-cutting principles

A few rules that turned out to matter more than I expected:

1. **Encode everything you learn in JSON, not code.** Recipes are data; the runner is one piece of code. New publishers should be a JSON-only PR most of the time.
2. **Trust the `%PDF-` magic byte over any other signal.** Subscription detection, redirect detection, URL inspection — all are heuristics. The magic byte is the ground truth.
3. **Idempotence pays.** Every script (login, runner, attacher) is safe to re-run. State files are written incrementally so failures don't lose progress.
4. **Each backup is cheap.** SQLite + JSON state are small; back up before every mutation. The user has caught wrong-DOI inserts because of these.
5. **Hostname matching > DOI matching > everything else.** Use hostname when navigation succeeds. Fall back to DOI prefix only when hostname is unusable.
