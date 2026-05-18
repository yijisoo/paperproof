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
  return template
    .replace(/\{host\}/g, host)
    .replace(/\{doi_encoded\}/g, encodeURIComponent(doi))
    .replace(/\{doi\}/g, doi);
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

// Special flow: Elsevier ScienceDirect S3 pdfft (path_prefix proxy)
async function tryElsevierS3Pdfft(context, page, outPath) {
  log(`    special_flow: elsevier_s3_pdfft`);
  // 1. Extract pii from URL
  const pii = await page.evaluate(() => {
    const m = location.href.match(/pii\/([A-Z0-9]+)/i);
    return m ? m[1] : null;
  });
  if (!pii) return { ok: false, reason: 'no_pii_in_url' };

  // 2. Build pdfft URL on same host
  const host = new URL(page.url()).hostname;
  const pdfftUrl = `https://${host}/science/article/pii/${pii}/pdfft?_cb=${Date.now()}`;

  // 3. Open in second page, wait for navigation chain
  const newPage = await context.newPage();
  await newPage.goto(pdfftUrl, { waitUntil: 'load', timeout: 60_000 }).catch(() => {});
  await newPage.waitForTimeout(8000); // CFTS + 302
  const finalUrl = newPage.url();
  log(`    pdfft final URL: ${finalUrl.substring(0, 100)}`);
  // 4. If S3, fetch with the new page's context (cookies)
  if (finalUrl.includes('pdf.sciencedirectassets.com') || finalUrl.includes('amazonaws.com')) {
    try {
      const resp = await context.request.get(finalUrl, { timeout: 60_000 });
      const buf = await resp.body();
      await newPage.close();
      if (buf.slice(0,4).toString() === '%PDF' && buf.length > 1000) {
        fs.writeFileSync(outPath, buf);
        return { ok: true, size: buf.length, source: 's3_redirect' };
      }
      return { ok: false, reason: 's3_response_not_pdf', size: buf.length };
    } catch (e) {
      await newPage.close();
      return { ok: false, reason: `s3_fetch_error: ${e.message}` };
    }
  }
  // 5. Maybe bounced back to abstract → no subscription
  await newPage.close();
  if (finalUrl.includes('/abs/pii/') || finalUrl.includes('/article/pii/' + pii)) {
    return { ok: false, reason: 'no_subscription_detected_via_bounce' };
  }
  return { ok: false, reason: 'unexpected_final_url', finalUrl };
}

async function runStrategies(context, page, recipe, host, doi, outPath) {
  for (const s of recipe.pdf_strategies || []) {
    let result;
    if (s.method === 'url_pattern') {
      result = await tryUrlPattern(context, page, s, host, doi, outPath);
    } else if (s.method === 'click_selector') {
      result = await tryClickSelector(context, page, s, outPath);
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
  }
  return { strategy: null, result: { ok: false, reason: 'all_strategies_failed' } };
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

  // Launch persistent context (preserves cookies for KAIST login)
  const browser = await chromium.launchPersistentContext(sessionDir, {
    headless: !args.headed,
    acceptDownloads: true,
    slowMo: args.slow,
  });

  const results = [];
  for (let i = 0; i < workList.length; i++) {
    const item = workList[i];
    log(`\n[${i+1}/${workList.length}] ${item.slug || item.zotero_key}  doi=${item.doi}`);

    if (!item.doi) {
      results.push({ ...item, status: 'no_doi', reason: 'no DOI to resolve' });
      continue;
    }

    const target = `https://doi.org/${item.doi}`;
    const [proxiedUrl, used] = buildProxyUrl(target, config);
    log(`  Target: ${proxiedUrl}`);

    const page = await browser.newPage();
    let result = null;
    try {
      await page.goto(proxiedUrl, { waitUntil: 'load', timeout: 60_000 });
      await page.waitForTimeout(3000); // let JS finish rendering

      const hostname = new URL(page.url()).hostname;
      log(`  Landed on: ${hostname}`);

      const recipe = findRecipe(hostname, recipes);
      if (!recipe) {
        log(`  ✗ no recipe match for ${hostname}`);
        result = { status: 'failed', reason: 'no_recipe_match', hostname };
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
            const tryResult = await runStrategies(browser, page, recipe, hostname, item.doi, outPath);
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
  }

  await browser.close();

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
