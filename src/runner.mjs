#!/usr/bin/env node
/**
 * paperproof runner — headless Playwright PDF fetcher using recipe registry.
 *
 * Usage:
 *   node runner.mjs --work worklist.json --out ./pdfs/ --recipes ./recipes/ --session ~/.paperproof/sessions/kaist
 *
 *   --headed         run with visible browser (use for first-time KAIST login)
 *   --dry-run        list what would be done; no network calls
 *   --concurrency N  parallel downloads (default 1; rate limits still apply per publisher)
 *   --proxy-style    'path_prefix' (default) or 'query_param'
 *   --proxy-prefix   e.g. 'https://libra.kaist.ac.kr'
 *
 * The session dir is a Playwright persistent context — first run with --headed
 * lets you log in to your library; cookies persist and subsequent --headless
 * runs reuse the session.
 *
 * Reads recipes from ./recipes/*.json; matches each work item by hostname after
 * proxy redirect. Falls back to {publisher_id: "unknown"} which fails the
 * item with reason "no_recipe_match".
 */

import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { fileURLToPath } from 'node:url';
import { execFile } from 'node:child_process';
import { chromium } from 'playwright';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

// -------------------- args --------------------
function parseArgs(argv) {
  const args = { work: null, out: null, recipes: null, session: null,
                 proxyStyle: 'path_prefix', proxyPrefix: null,
                 headed: false, dryRun: false, concurrency: 1, slow: 0 };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i], next = argv[i+1];
    switch (a) {
      case '--work': args.work = next; i++; break;
      case '--out': args.out = next; i++; break;
      case '--recipes': args.recipes = next; i++; break;
      case '--session': args.session = next; i++; break;
      case '--proxy-style': args.proxyStyle = next; i++; break;
      case '--proxy-prefix': args.proxyPrefix = next; i++; break;
      case '--headed': args.headed = true; break;
      case '--dry-run': args.dryRun = true; break;
      case '--concurrency': args.concurrency = parseInt(next, 10) || 1; i++; break;
      case '--slow': args.slow = parseInt(next, 10) || 0; i++; break;
      case '--help':
        console.log(fs.readFileSync(import.meta.url.replace('file://',''), 'utf-8').split('\n').slice(2, 22).join('\n'));
        process.exit(0);
    }
  }
  return args;
}

// -------------------- config --------------------
function loadConfig(configPath = path.join(os.homedir(), '.paperproof', 'config.json')) {
  if (!fs.existsSync(configPath)) {
    return { proxy_style: 'path_prefix', proxy_prefix: null, proxy_encode_target: false };
  }
  return JSON.parse(fs.readFileSync(configPath, 'utf-8'));
}

// -------------------- proxy URL builder --------------------
const OA_DOMAINS = [
  'arxiv.org', 'openreview.net', 'proceedings.mlr.press', 'proceedings.neurips.cc',
  'plos.org', 'frontiersin.org', 'pubmedcentral.nih.gov', 'ncbi.nlm.nih.gov/pmc',
  'biorxiv.org', 'medrxiv.org',
];

function needsProxy(url, extraOa = []) {
  if (!url) return false;
  const allOa = [...OA_DOMAINS, ...extraOa];
  return !allOa.some(d => url.includes(d));
}

function buildProxyUrl(targetUrl, cfg) {
  if (!needsProxy(targetUrl, cfg.oa_extra_domains || [])) {
    return [targetUrl, false];
  }
  const style = cfg.proxy_style || 'path_prefix';
  const prefix = (cfg.proxy_prefix || '').replace(/\/$/, '');
  if (!prefix) return [targetUrl, false]; // no proxy configured

  if (style === 'path_prefix') {
    const encode = cfg.proxy_encode_target ?? false;
    const target = encode ? encodeURIComponent(targetUrl) : targetUrl;
    return [`${prefix}/_Lib_Proxy_Url/${target}`, true];
  } else { // query_param
    const encode = cfg.proxy_encode_target ?? true;
    const target = encode ? encodeURIComponent(targetUrl) : targetUrl;
    return [`${prefix}${target}`, true];
  }
}

// -------------------- recipe loading + matching --------------------
function loadRecipes(recipesDir) {
  const files = fs.readdirSync(recipesDir).filter(f => f.endsWith('.json') && !f.startsWith('_'));
  return files.map(f => {
    const r = JSON.parse(fs.readFileSync(path.join(recipesDir, f), 'utf-8'));
    r._file = f;
    // Pre-compile hostname patterns to regex
    r._hostRegexes = (r.hostname_patterns || []).map(p =>
      new RegExp('^' + p.replace(/\./g, '\\.').replace(/\*/g, '.*') + '$', 'i')
    );
    return r;
  });
}

function findRecipe(hostname, recipes) {
  return recipes.find(r => r._hostRegexes.some(re => re.test(hostname))) || null;
}

function findRecipeByDoiPrefix(doi, recipes) {
  if (!doi) return null;
  return recipes.find(r => (r.doi_prefixes || []).some(p => doi.toLowerCase().startsWith(p.toLowerCase()))) || null;
}

// -------------------- subscription detection --------------------
async function checkSubscription(page, recipe) {
  const markers = recipe.subscription_check || {};
  const noAccess = markers.no_access_markers || [];
  const hasAccess = markers.has_access_markers || [];

  // Get page body text once
  const bodyText = await page.evaluate(() => {
    return (document.body && document.body.innerText || '').substring(0, 5000);
  });

  for (const m of noAccess) {
    if (m.startsWith('text:')) {
      const t = m.slice(5);
      if (bodyText.toLowerCase().includes(t.toLowerCase())) return { access: 'no_subscription', match: m };
    } else if (m.startsWith('selector:')) {
      const sel = m.slice(9);
      const exists = await page.evaluate(s => !!document.querySelector(s), sel).catch(() => false);
      if (exists) return { access: 'no_subscription', match: m };
    }
  }

  if (hasAccess.length === 0) return { access: 'unknown', match: null };

  for (const m of hasAccess) {
    if (m.startsWith('text:')) {
      const t = m.slice(5);
      if (bodyText.toLowerCase().includes(t.toLowerCase())) return { access: 'has_access', match: m };
    } else if (m.startsWith('selector:')) {
      const sel = m.slice(9);
      const exists = await page.evaluate(s => !!document.querySelector(s), sel).catch(() => false);
      if (exists) return { access: 'has_access', match: m };
    }
  }

  return { access: 'unknown', match: null };
}

// -------------------- pdf strategies --------------------
function fillTemplate(template, host, doi) {
  // {doi_url_safe} — DOI with characters illegal in URL paths encoded,
  // but slashes preserved. Use this when the publisher expects a path
  // segment like /doi/pdf/10.xxx/yyy. Handles DOIs with <, >, ;, etc.
  const urlSafeDoi = doi.replace(/[<>;"#?&%]/g, c => encodeURIComponent(c));
  return template
    .replace(/\{host\}/g, host)
    .replace(/\{doi_url_safe\}/g, urlSafeDoi)
    .replace(/\{doi_encoded\}/g, encodeURIComponent(doi))
    .replace(/\{doi\}/g, doi);
}

// Open-access sources that must NOT be proxied — EZproxy bounces them (this was
// the cause of arXiv's proxy_bypass_unknown_publisher failures). Returns a public
// direct-PDF URL or null. Extend per OA host (PMC, PLOS, bioRxiv, …) as needed.
function openAccessDirectPdf(doi) {
  if (!doi) return null;
  let m;
  // arXiv: 10.48550/arXiv.2301.12345 -> https://arxiv.org/pdf/2301.12345
  if ((m = doi.match(/^10\.48550\/arxiv\.(.+)$/i))) return `https://arxiv.org/pdf/${m[1]}`;
  return null;
}

// A non-PDF response that is actually a Cloudflare Turnstile / "are you human?"
// challenge. We do NOT try to defeat it (that's bot-detection evasion); we
// record it so the provider can be skipped. Detected by the markers Cloudflare
// injects into the challenge HTML.
function looksLikeTurnstile(buf) {
  const s = buf.slice(0, 6000).toString('utf-8').toLowerCase();
  return s.includes('challenges.cloudflare.com')
    || s.includes('cf-turnstile')
    || s.includes('turnstile')
    || s.includes('just a moment')
    || (s.includes('cloudflare') && s.includes('verify you are human'));
}

async function tryUrlPattern(context, page, strategy, host, doi, outPath) {
  const url = fillTemplate(strategy.template, host, doi);
  log(`    url_pattern: ${url}`);
  // Use context.request to share cookies with the browser
  let resp;
  try {
    resp = await context.request.get(url, { timeout: 60_000 });
  } catch (e) {
    return { ok: false, reason: `fetch_error: ${e.message}`, attempted_url: url };
  }
  if (!resp.ok()) {
    return { ok: false, reason: `http_${resp.status()}`, attempted_url: url };
  }
  const buf = await resp.body();
  if (buf.length < 1000) {
    return { ok: false, reason: 'too_small', size: buf.length, attempted_url: url };
  }
  if (buf.slice(0, 4).toString() !== '%PDF') {
    if (looksLikeTurnstile(buf)) {
      return { ok: false, reason: 'cloudflare_turnstile', size: buf.length, attempted_url: url };
    }
    // Could be an HTML landing page — sniff body
    const head = buf.slice(0, 200).toString('utf-8').toLowerCase();
    const looksHtml = head.includes('<html') || head.includes('<!doctype');
    return { ok: false, reason: looksHtml ? 'html_returned' : 'not_pdf_magic', size: buf.length, attempted_url: url };
  }
  fs.writeFileSync(outPath, buf);
  return { ok: true, size: buf.length, attempted_url: url };
}

async function tryClickSelector(context, page, strategy, outPath) {
  const sel = strategy.selector;
  log(`    click_selector: ${sel}`);
  const exists = await page.locator(sel).first().count().catch(() => 0);
  if (!exists) return { ok: false, reason: 'selector_not_found', selector: sel };
  // Set up download listener BEFORE clicking
  const downloadPromise = page.waitForEvent('download', { timeout: 60_000 }).catch(() => null);
  await page.locator(sel).first().click({ noWaitAfter: true });
  const download = await downloadPromise;
  if (!download) {
    return { ok: false, reason: 'no_download_event', selector: sel };
  }
  await download.saveAs(outPath);
  const buf = fs.readFileSync(outPath);
  if (buf.slice(0, 4).toString() !== '%PDF') {
    fs.unlinkSync(outPath);
    return { ok: false, reason: 'not_pdf_after_click', selector: sel };
  }
  return { ok: true, size: buf.length };
}

// page_link: the PDF lives at a URL with internal IDs that aren't derivable from
// the DOI (e.g. Oxford Academic's /chapter-ag-pdf/<pdfId>/...), but the article
// page carries an <a> to it. Read that href and fetch it with credentials.
async function tryPageLink(context, page, strategy, outPath) {
  const sel = strategy.selector;
  log(`    page_link: ${sel}`);
  const href = await page.locator(sel).first().getAttribute('href').catch(() => null);
  if (!href) return { ok: false, reason: 'pdf_link_not_found', selector: sel };
  const url = new URL(href, page.url()).href;
  const resp = await context.request.get(url, { timeout: 60_000 }).catch(() => null);
  if (!resp) return { ok: false, reason: 'pdf_link_fetch_failed', attempted_url: url };
  const buf = await resp.body();
  if (buf.slice(0, 4).toString() === '%PDF' && buf.length > 1000) {
    fs.writeFileSync(outPath, buf);
    return { ok: true, size: buf.length, attempted_url: url };
  }
  if (looksLikeTurnstile(buf)) return { ok: false, reason: 'cloudflare_turnstile', attempted_url: url };
  return { ok: false, reason: 'pdf_link_not_pdf', size: buf.length, attempted_url: url };
}

// click_capture: click a button that yields the PDF via a server-signed URL,
// either as a popup/new tab (e.g. Annual Reviews / Literatum docserver URLs with
// expires+checksum that can't be pre-constructed) or as a download event. We
// click, then take whichever fires and fetch/save the PDF.
async function tryClickCapture(context, page, strategy, outPath) {
  const sel = strategy.selector;
  log(`    click_capture: ${sel}`);
  const exists = await page.locator(sel).first().count().catch(() => 0);
  if (!exists) return { ok: false, reason: 'selector_not_found', selector: sel };
  const popupPromise = context.waitForEvent('page', { timeout: 30_000 }).catch(() => null);
  const downloadPromise = page.waitForEvent('download', { timeout: 30_000 }).catch(() => null);
  await page.locator(sel).first().click({ noWaitAfter: true }).catch(() => {});

  const download = await Promise.race([
    downloadPromise,
    new Promise((r) => setTimeout(() => r(null), 8000)),
  ]);
  if (download) {
    await download.saveAs(outPath);
    const buf = fs.readFileSync(outPath);
    if (buf.slice(0, 4).toString() === '%PDF') return { ok: true, size: buf.length, via: 'download' };
    fs.unlinkSync(outPath);
    return { ok: false, reason: 'not_pdf_after_click', selector: sel };
  }

  const popup = await popupPromise;
  if (!popup) return { ok: false, reason: 'no_popup_or_download', selector: sel };
  await popup.waitForLoadState('domcontentloaded').catch(() => {});
  const purl = popup.url();
  const resp = await context.request.get(purl, { timeout: 60_000 }).catch(() => null);
  await popup.close().catch(() => {});
  if (!resp) return { ok: false, reason: 'popup_fetch_failed' };
  const buf = await resp.body();
  if (buf.slice(0, 4).toString() === '%PDF' && buf.length > 1000) {
    fs.writeFileSync(outPath, buf);
    return { ok: true, size: buf.length, via: 'popup' };
  }
  if (looksLikeTurnstile(buf)) return { ok: false, reason: 'cloudflare_turnstile' };
  return { ok: false, reason: 'popup_not_pdf', size: buf.length };
}

// Special flow: Elsevier ScienceDirect S3 pdfft (path_prefix proxy)
//
// The pdfft URL chain is:
//   /science/article/pii/<PII>/pdfft?_cb=<ts>
//     → Cloudflare Turnstile challenge (~5-15s auto-resolve)
//     → 302 to pdf.sciencedirectassets.com S3 URL (X-Amz-Expires=300)
//     → Chrome viewer renders PDF
//
// Polling page.url() to capture the S3 URL is timing-fragile — sometimes
// the URL is observable as the S3 URL, sometimes Chrome's viewer hides it
// behind chrome-extension://. The reliable approach is a `response`
// listener that captures the S3 URL the moment it appears on the wire.
async function tryElsevierS3Pdfft(context, page, outPath) {
  log(`    special_flow: elsevier_s3_pdfft`);

  const pii = await page.evaluate(() => {
    const m = location.href.match(/pii\/([A-Z0-9]+)/i);
    return m ? m[1] : null;
  });
  if (!pii) return { ok: false, reason: 'no_pii_in_url' };

  const host = new URL(page.url()).hostname;
  // CRITICAL: extract the actual View PDF href from the page, NOT construct
  // /pdfft?_cb=<ts>. The href contains an md5= query parameter that
  // Elsevier requires for the request to succeed; a synthetic _cb URL
  // returns a stub that never redirects to S3.
  const pdfftFromPage = await page.evaluate(() => {
    const link = document.querySelector('a.link-button.accessbar-utility-component[href*="/pdfft"]')
              || document.querySelector('a[href*="/pdfft"]');
    return link ? link.href : null;
  }).catch(() => null);
  const pdfftUrl = pdfftFromPage || `https://${host}/science/article/pii/${pii}/pdfft?_cb=${Date.now()}`;
  log(`    pdfft URL source: ${pdfftFromPage ? 'page-extracted (with md5)' : 'synthetic (_cb only)'}`);

  const newPage = await context.newPage();

  // Network listener — captures S3 URL the moment it appears.
  // Do NOT mix in bounce detection here: the article page itself fires
  // /article/pii/<PII> requests as it loads sub-resources, which produces
  // false-positive "bounced back" signals. Bounce is detected separately
  // after the timeout via newPage.url() inspection.
  let s3Url = null;
  const isS3 = (u) => u && (
    u.includes('pdf.sciencedirectassets.com')
    || (u.includes('amazonaws.com') && u.includes('.pdf'))
  );
  newPage.on('response', (resp) => {
    const u = resp.url();
    if (isS3(u) && !s3Url) {
      s3Url = u;
    }
  });

  try {
    await newPage.goto(pdfftUrl, { waitUntil: 'load', timeout: 60_000 });
  } catch {
    // load may not fire if Chrome renders PDF directly
  }

  // Poll for S3 URL up to 30s
  const POLL_INTERVAL_MS = 500;
  const MAX_WAIT_MS = 30_000;
  let waited = 0;
  while (waited < MAX_WAIT_MS && !s3Url) {
    await newPage.waitForTimeout(POLL_INTERVAL_MS);
    waited += POLL_INTERVAL_MS;
  }

  const finalUrl = newPage.url();
  await newPage.close();

  if (!s3Url) {
    // Bounce detection: if the final tab URL is the abstract/article page
    // (not pdfft, not S3), the request was rejected for subscription reasons.
    if (finalUrl.includes(`/article/pii/${pii}`) && !finalUrl.includes('pdfft')) {
      return { ok: false, reason: 'no_subscription_bounced_to_article_page' };
    }
    return { ok: false, reason: 's3_url_not_captured_within_30s', final_url: finalUrl };
  }

  log(`    captured S3 URL: ${s3Url.substring(0, 120)}...`);
  try {
    const resp = await context.request.get(s3Url, { timeout: 60_000 });
    const buf = await resp.body();
    if (buf.slice(0, 4).toString() === '%PDF' && buf.length > 1000) {
      fs.writeFileSync(outPath, buf);
      return { ok: true, size: buf.length, source: 's3_via_listener' };
    }
    if (looksLikeTurnstile(buf)) return { ok: false, reason: 'cloudflare_turnstile', size: buf.length };
    return { ok: false, reason: 's3_response_not_pdf', size: buf.length };
  } catch (e) {
    return { ok: false, reason: `s3_fetch_error: ${e.message}` };
  }
}

async function runStrategies(context, page, recipe, host, doi, outPath) {
  let sawTurnstile = false;
  for (const s of recipe.pdf_strategies || []) {
    let result;
    if (s.method === 'url_pattern') {
      result = await tryUrlPattern(context, page, s, host, doi, outPath);
    } else if (s.method === 'click_selector') {
      result = await tryClickSelector(context, page, s, outPath);
    } else if (s.method === 'click_capture') {
      result = await tryClickCapture(context, page, s, outPath);
    } else if (s.method === 'page_link') {
      result = await tryPageLink(context, page, s, outPath);
    } else if (s.method === 'special_flow') {
      if (s.flow_id === 'elsevier_s3_pdfft') {
        result = await tryElsevierS3Pdfft(context, page, outPath);
      } else {
        result = { ok: false, reason: `unknown_flow_id: ${s.flow_id}` };
      }
    } else {
      result = { ok: false, reason: `unknown_method: ${s.method}` };
    }
    if (result.ok) return { strategy: s, result };
    if (result.reason === 'cloudflare_turnstile') sawTurnstile = true;
  }
  return { strategy: null, result: { ok: false, reason: sawTurnstile ? 'cloudflare_turnstile' : 'all_strategies_failed' } };
}

// -------------------- logging --------------------
let LOG_FH = null;
function log(msg) {
  const line = `[${new Date().toISOString()}] ${msg}`;
  console.log(line);
  if (LOG_FH) fs.appendFileSync(LOG_FH, line + '\n');
}

// -------------------- main --------------------
async function run() {
  const args = parseArgs(process.argv);
  if (!args.work || !args.out) {
    console.error('Usage: node runner.mjs --work WORKLIST.json --out OUT_DIR [--recipes DIR] [--session DIR] [--headed] [--dry-run]');
    process.exit(2);
  }

  const recipesDir = args.recipes || path.join(__dirname, 'recipes');
  const sessionDir = args.session || path.join(os.homedir(), '.paperproof', 'sessions', 'default');
  const outDir = path.resolve(args.out);
  fs.mkdirSync(outDir, { recursive: true });
  fs.mkdirSync(sessionDir, { recursive: true });

  // run dir for logs/results
  const stamp = new Date().toISOString().replace(/[-:T.]/g, '').slice(0, 14);
  const runDir = path.join(os.homedir(), '.paperproof', 'runs', stamp);
  fs.mkdirSync(runDir, { recursive: true });
  LOG_FH = path.join(runDir, 'log.txt');

  const config = loadConfig();
  if (args.proxyPrefix) config.proxy_prefix = args.proxyPrefix;
  if (args.proxyStyle) config.proxy_style = args.proxyStyle;
  log(`Config: ${JSON.stringify({proxy_style: config.proxy_style, proxy_prefix: config.proxy_prefix})}`);

  const workList = JSON.parse(fs.readFileSync(args.work, 'utf-8'));
  log(`Work list: ${workList.length} items`);

  const recipes = loadRecipes(recipesDir);
  log(`Loaded ${recipes.length} recipes: ${recipes.map(r => r.publisher_id).join(', ')}`);

  if (args.dryRun) {
    log('DRY RUN — listing planned actions:');
    for (const item of workList) {
      const target = `https://doi.org/${item.doi}`;
      const [proxied, used] = buildProxyUrl(target, config);
      log(`  ${item.slug || item.zotero_key} → ${proxied} (proxy=${used})`);
    }
    process.exit(0);
  }

  // Launch with storageState (JSON file with cookies INCLUDING session
  // cookies) — KAIST/EZproxy SSO uses session cookies that don't survive a
  // Playwright persistent-context directory across process boundaries.
  // The storageState file is written by login.mjs at the end of the login
  // flow. If it's missing, the user needs to run login.mjs first.
  //
  // IMPORTANT: use the full chromium binary (headless: false), not the
  // stripped chromium-headless-shell that headless: true would use. The
  // headless shell has no PDF viewer, so any publisher that serves a
  // direct-PDF response ends up at chrome-error://chromewebdata. True headless
  // ALSO fails here for a second reason: the KAIST SSO/EZproxy flow treats a
  // headless browser as unauthenticated and bounces it to the wfrd.kaist.ac.kr
  // gateway (verified 2026-06-19: new-headless via channel:'chromium' got 0/3
  // vs 3/3 headed). So the window is positioned off-screen by default instead.
  const stateFile = path.join(sessionDir, 'storageState.json');
  if (!fs.existsSync(stateFile)) {
    console.error(`ERROR: storageState file not found at ${stateFile}`);
    console.error(`Please run: node ${path.join(__dirname, 'login.mjs')} --session ${path.basename(sessionDir)}`);
    process.exit(1);
  }

  const launchOpts = {
    headless: false,
    slowMo: args.slow,
  };
  if (!args.headed) {
    launchOpts.args = [
      '--window-position=10000,10000',
      '--window-size=1280,800',
    ];
  }
  const browserInstance = await chromium.launch(launchOpts);

  // Keep the browser from stealing focus mid-work. True headless can't be used
  // here (no PDF viewer + KAIST SSO bounces it to the wfrd gateway), so we run
  // the full headed browser off-screen and Cmd-H it via System Events. Hidden
  // macOS apps keep running JS/timers/downloads; we re-hide on an interval
  // because opening a new tab / navigating re-activates the app. Best-effort:
  // if Accessibility isn't granted to the controlling process, this no-ops and
  // the off-screen positioning still applies.
  let hideTimer = null;
  if (!args.headed && process.platform === 'darwin') {
    const hide = () => execFile('osascript', ['-e',
      'tell application "System Events" to set visible of ' +
      '(every process whose name is "Google Chrome for Testing") to false'],
      () => {});
    hide();
    hideTimer = setInterval(hide, 1000);
    if (hideTimer.unref) hideTimer.unref();
  }
  const browser = await browserInstance.newContext({
    storageState: stateFile,
    acceptDownloads: true,
    viewport: { width: 1280, height: 800 },
  });

  const results = [];
  for (let i = 0; i < workList.length; i++) {
    const item = workList[i];
    log(`\n[${i+1}/${workList.length}] ${item.slug || item.zotero_key}  doi=${item.doi}`);

    if (!item.doi) {
      results.push({ ...item, status: 'no_doi', reason: 'no DOI to resolve' });
      continue;
    }

    // Open-access fast path: fetch the public PDF directly, skipping the proxy
    // and the whole browser nav (no session needed).
    const oaUrl = openAccessDirectPdf(item.doi);
    if (oaUrl) {
      log(`  open-access direct: ${oaUrl}`);
      let oaResult;
      try {
        const resp = await browser.request.get(oaUrl, { timeout: 60_000 });
        const buf = await resp.body();
        if (resp.ok() && buf.length > 1000 && buf.slice(0, 4).toString() === '%PDF') {
          const slug = item.slug || item.zotero_key || item.doi.replace(/\//g, '_');
          const outPath = path.join(outDir, `${slug}.pdf`);
          fs.writeFileSync(outPath, buf);
          log(`  ✓ saved ${outPath} (${(buf.length / 1024).toFixed(1)} KB) [oa_direct]`);
          oaResult = { status: 'ok', strategy: 'oa_direct', pdf: outPath, size: buf.length };
        } else {
          oaResult = { status: 'failed', reason: `oa_direct_http_${resp.status()}`, attempted_url: oaUrl };
        }
      } catch (e) {
        oaResult = { status: 'failed', reason: `oa_direct_error: ${e.message}` };
      }
      results.push({ ...item, ...oaResult });
      continue;
    }

    const target = `https://doi.org/${item.doi}`;
    const [proxiedUrl, used] = buildProxyUrl(target, config);
    log(`  Target: ${proxiedUrl}`);

    const page = await browser.newPage();
    let result = null;
    let sessionExpired = false;
    try {
      try {
        await page.goto(proxiedUrl, { waitUntil: 'domcontentloaded', timeout: 30_000 });
      } catch (e) {
        log(`  nav timed out / errored: ${e.message.split('\n')[0]} — continuing with current URL`);
      }
      await page.waitForTimeout(2500); // let JS finish rendering

      // Some hosts are redirect-only (Elsevier's linkinghub bounces to
      // sciencedirect via JS). If we land on one, wait for it to settle.
      const REDIRECT_HOSTS = [
        'linkinghub-elsevier-com',
        'linkinghub.elsevier.com',
        'dx.doi.org',
      ];
      let landedHost = new URL(page.url()).hostname;
      if (REDIRECT_HOSTS.some(rh => landedHost.includes(rh))) {
        log(`  ${landedHost} is a redirect-only host; waiting for navigation to settle`);
        try {
          await page.waitForLoadState('networkidle', { timeout: 15_000 });
        } catch {}
        await page.waitForTimeout(2000);
      }

      const currentUrl = page.url();
      const hostname = new URL(currentUrl).hostname;
      let hostname_override = null;  // used for DOI-prefix-matched recipes
      log(`  Landed on: ${hostname}`);

      // EZproxy bounced us to the SSO login → the KAIST session has expired
      // (it times out after ~30 min idle). Don't let the DOI-prefix fallback
      // mask this as all_strategies_failed: flag it, skip the fallback, and
      // abort the batch below so the caller knows to re-login.
      sessionExpired = /(^|\.)sso\./.test(hostname);
      if (sessionExpired) log(`  ✗ session_expired (SSO login at ${hostname}) — re-login needed`);

      // Detect proxy bypass: hostname doesn't contain proxy prefix's host.
      // Many publishers (e.g. APA) forcibly redirect out of EZproxy domains.
      const proxyHost = config.proxy_prefix ? new URL(config.proxy_prefix).hostname : '';
      const bypassedProxy = used && proxyHost && !hostname.includes(proxyHost.replace(/^www\./, ''));

      let recipe = findRecipe(hostname, recipes);
      let matched_by = recipe ? 'hostname' : null;
      if (!sessionExpired && (!recipe || hostname === 'chromewebdata')) {
        // Fallback: match by DOI prefix (useful for chromewebdata or
        // publishers whose pages refused to render under headless conditions)
        const byDoi = findRecipeByDoiPrefix(item.doi, recipes);
        if (byDoi) {
          recipe = byDoi;
          matched_by = 'doi_prefix';
          // Construct a proxied hostname from the recipe's canonical (first)
          // hostname pattern. e.g. 'link.springer.com' → 'link-springer-com.libra.kaist.ac.kr'
          const canonical = (recipe.hostname_patterns || []).find(p => !p.includes('*')) || '';
          if (canonical && config.proxy_prefix) {
            const proxyHost = new URL(config.proxy_prefix).hostname;
            hostname_override = canonical.replace(/\./g, '-') + '.' + proxyHost;
          }
          log(`  Recipe matched by DOI prefix (hostname was ${hostname}): ${recipe.publisher_id}; using host=${hostname_override}`);
        }
      }
      if (!recipe) {
        const reason = sessionExpired ? 'session_expired'
          : bypassedProxy ? 'proxy_bypass_unknown_publisher' : 'no_recipe_match';
        log(`  ✗ ${reason} for ${hostname}`);
        result = { status: 'failed', reason, hostname, bypassed_proxy: bypassedProxy };
      } else {
        log(`  Recipe: ${recipe.publisher_id}`);

        // Handle known-issue early-exit
        if ((recipe.known_issues || []).length > 0) {
          const handlers = recipe.strategy_when_known_issue || {};
          for (const issue of recipe.known_issues) {
            if (handlers[issue] === 'skip_with_reason') {
              log(`  ✗ skip: known issue '${issue}'`);
              result = { status: 'failed', reason: `known_issue:${issue}`, hostname, recipe: recipe.publisher_id, skip_reason: recipe.skip_reason };
              break;
            }
          }
        }

        if (!result) {
          const subCheck = await checkSubscription(page, recipe);
          log(`  Subscription: ${subCheck.access}${subCheck.match ? ` (${subCheck.match})` : ''}`);

          if (subCheck.access === 'no_subscription') {
            result = { status: 'failed', reason: 'no_subscription', hostname, recipe: recipe.publisher_id, marker: subCheck.match };
          } else {
            const slug = item.slug || item.zotero_key || item.doi.replace(/[\/]/g, '_');
            const outPath = path.join(outDir, `${slug}.pdf`);
            const effectiveHost = hostname_override || hostname;
            const tryResult = await runStrategies(browser, page, recipe, effectiveHost, item.doi, outPath);
            if (tryResult.result.ok) {
              log(`  ✓ saved ${outPath} (${(tryResult.result.size/1024).toFixed(1)} KB)`);
              result = { status: 'ok', hostname, recipe: recipe.publisher_id, strategy: tryResult.strategy.method, pdf: outPath, size: tryResult.result.size };
            } else {
              log(`  ✗ ${tryResult.result.reason}`);
              result = { status: 'failed', reason: tryResult.result.reason, hostname, recipe: recipe.publisher_id };
            }
          }
        }
      }

      // Per-recipe rate limit
      const sleep = (recipe?.rate_limit_seconds ?? 2) * 1000;
      if (sleep > 0 && i < workList.length - 1) await page.waitForTimeout(sleep);
    } catch (e) {
      log(`  ✗ exception: ${e.message}`);
      result = { status: 'failed', reason: 'exception', error: e.message };
    } finally {
      await page.close();
    }
    results.push({ ...item, ...result });
    if (sessionExpired) {
      const remaining = workList.length - i - 1;
      if (remaining > 0) log(`session expired — skipping remaining ${remaining} item(s); re-login and re-run`);
      for (let j = i + 1; j < workList.length; j++)
        results.push({ ...workList[j], status: 'failed', reason: 'session_expired_skipped' });
      break;
    }
  }

  // Persist any updated state back to the storageState file (session cookies
  // may have been refreshed by the server)
  try { await browser.storageState({ path: stateFile }); } catch {}
  if (hideTimer) clearInterval(hideTimer);
  await browser.close();
  await browserInstance.close();

  const resultsPath = path.join(runDir, 'results.json');
  fs.writeFileSync(resultsPath, JSON.stringify(results, null, 2));
  log(`\nResults: ${resultsPath}`);

  const ok = results.filter(r => r.status === 'ok').length;
  const noSub = results.filter(r => r.reason === 'no_subscription').length;
  const knownIssue = results.filter(r => r.reason && r.reason.startsWith('known_issue:')).length;
  const otherFail = results.length - ok - noSub - knownIssue;
  log(`Summary: ${ok} ok, ${noSub} no_subscription, ${knownIssue} known_issue, ${otherFail} other_fail`);
}

run().catch(e => { console.error(e); process.exit(1); });
