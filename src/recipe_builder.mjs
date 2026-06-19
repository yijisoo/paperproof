#!/usr/bin/env node
/**
 * paperproof recipe builder — opens a DOI in headed Playwright and emits a
 * starter recipe JSON based on what it observes (hostname, PDF-related links,
 * body text). Use when runner.mjs reports `no_recipe_match` or a recipe is
 * failing for new content.
 *
 * Usage:
 *   node recipe_builder.mjs --doi 10.xxxx/yyy [--session NAME] [--save NAME]
 *
 * Flow:
 *   1. Navigates to the proxied DOI in a headed Playwright window
 *   2. Captures hostname + all `<a>` elements that look PDF-related
 *   3. Detects subscription markers (common "no access" / "has access" texts)
 *   4. Emits a starter recipe JSON to stdout
 *   5. If --save NAME, writes to ./recipes/NAME.json
 *
 * The output is a starting point — review and refine before merging into the
 * recipe registry. After saving, run: node runner.mjs --work testlist.json
 * with a one-item work list to verify the recipe before committing.
 */

import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

function parseArgs(argv) {
  const args = { doi: null, session: 'kaist', save: null };
  for (let i = 2; i < argv.length; i++) {
    if (argv[i] === '--doi') args.doi = argv[++i];
    else if (argv[i] === '--session') args.session = argv[++i];
    else if (argv[i] === '--save') args.save = argv[++i];
  }
  return args;
}

const COMMON_NO_ACCESS_TEXTS = [
  'does not subscribe', 'Access through your institution', 'Get access',
  'Purchase access', 'Buy article', 'Subscribe to read', 'Restricted access',
  'Buy this article', 'Get full access', 'Purchase PDF', 'Sign in to read',
];
const COMMON_HAS_ACCESS_TEXTS = [
  'Download PDF', 'View PDF', 'PDF/EPUB', 'Full text PDF', 'Open Access',
  'Free article', 'Download to PDF',
];

async function main() {
  const args = parseArgs(process.argv);
  if (!args.doi) {
    console.error('Usage: node recipe_builder.mjs --doi 10.xxxx/yyy [--session NAME] [--save NAME]');
    process.exit(2);
  }
  const cfg = JSON.parse(fs.readFileSync(path.join(os.homedir(), '.paperproof', 'config.json'), 'utf-8'));
  const sessionDir = path.join(os.homedir(), '.paperproof', 'sessions', args.session);

  const prefix = (cfg.proxy_prefix || '').replace(/\/$/, '');
  const target = `https://doi.org/${args.doi}`;
  const url = cfg.proxy_style === 'path_prefix'
    ? `${prefix}/_Lib_Proxy_Url/${target}`
    : `${prefix}${encodeURIComponent(target)}`;

  const browser = await chromium.launchPersistentContext(sessionDir, { headless: false, acceptDownloads: true });
  const page = browser.pages()[0] || await browser.newPage();
  console.log(`Opening: ${url}`);
  await page.goto(url, { timeout: 60_000 });
  await page.waitForTimeout(4000);

  const hostname = new URL(page.url()).hostname;
  const observations = await page.evaluate((noAccessTexts, hasAccessTexts) => {
    const body = document.body && document.body.innerText || '';
    const lcBody = body.toLowerCase();
    const found_no_access = noAccessTexts.filter(t => lcBody.includes(t.toLowerCase()));
    const found_has_access = hasAccessTexts.filter(t => lcBody.includes(t.toLowerCase()));

    const pdfLinks = Array.from(document.querySelectorAll('a, button')).filter(e => {
      const t = (e.textContent || '').toLowerCase();
      const h = (e.href || '').toLowerCase();
      const a = (e.getAttribute('aria-label') || '').toLowerCase();
      return /pdf|download|full text/i.test(t + ' ' + h + ' ' + a);
    }).slice(0, 15).map(e => ({
      tag: e.tagName,
      text: (e.textContent || '').trim().substring(0, 50),
      href: (e.href || '').substring(0, 200),
      class: (e.className || '').substring(0, 80),
      aria: e.getAttribute('aria-label') || null,
    }));

    return {
      title: document.title.substring(0, 120),
      hostname: location.hostname,
      url: location.href.substring(0, 200),
      body_start: body.substring(0, 300),
      found_no_access,
      found_has_access,
      pdfLinks,
      hasPdfMeta: !!document.querySelector('meta[name="citation_pdf_url"]'),
      pdfMetaContent: (document.querySelector('meta[name="citation_pdf_url"]') || {}).content || null,
    };
  }, COMMON_NO_ACCESS_TEXTS, COMMON_HAS_ACCESS_TEXTS);

  // Derive a publisher_id from hostname (strip 'www', 'libra...' proxy suffix, etc.)
  const baseHost = hostname
    .replace(/\.libra\.kaist\.ac\.kr$/, '')
    .replace(/-com\.libra\.kaist\.ac\.kr$/, '')
    .replace(/\./g, '-')
    .replace(/^www-/, '')
    .replace(/^www\./, '');
  const publisherId = baseHost.replace(/-com$/, '').toLowerCase();

  // Derive likely PDF URL patterns from observed links
  const urlPatterns = [];
  for (const link of observations.pdfLinks) {
    if (!link.href) continue;
    // Try to abstract: replace the DOI with {doi}, replace host with {host}
    let pattern = link.href;
    if (args.doi && pattern.includes(args.doi)) {
      pattern = pattern.replace(args.doi, '{doi}');
    }
    if (hostname && pattern.includes(hostname)) {
      pattern = pattern.replace(hostname, '{host}');
    }
    if (!urlPatterns.some(u => u.template === pattern)) {
      urlPatterns.push({ method: 'url_pattern', template: pattern, observed_at: link.text });
    }
  }

  const recipe = {
    publisher_id: publisherId,
    name: `(EDIT) ${publisherId}`,
    hostname_patterns: [hostname, hostname.replace(/\./g, '-') + '.*'],
    subscription_check: {
      has_access_markers: observations.found_has_access.map(t => `text:${t}`),
      no_access_markers: observations.found_no_access.map(t => `text:${t}`),
    },
    pdf_strategies: urlPatterns.slice(0, 4),
    rate_limit_seconds: 3,
    known_issues: [],
    verified_at: new Date().toISOString().slice(0, 10),
    verified_examples: [{ doi: args.doi, result: 'unknown', note: 'observed during recipe_builder run' }],
    _builder_observations: observations,
  };

  console.log('\n=== Starter recipe (review and edit before saving) ===');
  console.log(JSON.stringify(recipe, null, 2));

  if (args.save) {
    const outPath = path.join(__dirname, 'recipes', `${args.save}.json`);
    fs.writeFileSync(outPath, JSON.stringify(recipe, null, 2));
    console.log(`\nSaved to: ${outPath}`);
    console.log('Edit it (especially pdf_strategies templates) and re-run with runner.mjs to verify.');
  }

  console.log('\nClose the browser window when ready.');
  await new Promise(r => browser.on('close', r));
  await browser.close();
}

main().catch(e => { console.error(e); process.exit(1); });
