#!/usr/bin/env node
/**
 * paperproof login helper — opens a headed Playwright window to your library
 * proxy login page so you can authenticate once. Cookies persist in the
 * session dir; future runner.mjs runs in headless mode reuse the session.
 *
 * Usage:
 *   node login.mjs                        # uses default session 'kaist'
 *   node login.mjs --session NAME         # named session
 *   node login.mjs --probe DOI            # navigate to a proxied DOI to test access after login
 */

import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import readline from 'node:readline';
import { chromium } from 'playwright';

function parseArgs(argv) {
  const args = { session: 'kaist', probe: null };
  for (let i = 2; i < argv.length; i++) {
    if (argv[i] === '--session') args.session = argv[++i];
    else if (argv[i] === '--probe') args.probe = argv[++i];
  }
  return args;
}

async function main() {
  const args = parseArgs(process.argv);
  const cfg = JSON.parse(fs.readFileSync(path.join(os.homedir(), '.paperproof', 'config.json'), 'utf-8'));
  const sessionDir = path.join(os.homedir(), '.paperproof', 'sessions', args.session);
  fs.mkdirSync(sessionDir, { recursive: true });

  const browser = await chromium.launchPersistentContext(sessionDir, {
    headless: false,
    acceptDownloads: true,
  });

  const page = browser.pages()[0] || await browser.newPage();

  // Save storageState incrementally on every navigation, so it persists even
  // if the user closes the browser before we get a chance to save at the end.
  const stateFile = path.join(sessionDir, 'storageState.json');
  page.on('framenavigated', async (frame) => {
    if (frame !== page.mainFrame()) return;
    try { await browser.storageState({ path: stateFile }); } catch {}
  });
  // CRITICAL: navigate via a proxied journal URL, not just the proxy root.
  // KAIST SSO only issues cookies for sso.kaist.ac.kr — libra's session
  // cookie is only set after a successful proxied request completes. So we
  // open a known-good DOI through the proxy, which forces the full
  // SSO → libra cookie chain after the user authenticates.
  const probeDoi = args.probe || cfg.proxy_test_url || 'https://doi.org/10.1145/3290605.3300436';
  const probeTarget = probeDoi.startsWith('http') ? probeDoi : `https://doi.org/${probeDoi}`;
  const proxyPrefix = (cfg.proxy_prefix || '').replace(/\/$/, '');
  const loginUrl = cfg.proxy_style === 'path_prefix'
    ? `${proxyPrefix}/_Lib_Proxy_Url/${probeTarget}`
    : `${proxyPrefix}${encodeURIComponent(probeTarget)}`;
  console.log(`Opening ${loginUrl}`);
  console.log(`This is a known-good journal article URL through your proxy.`);
  console.log(`You will be redirected to SSO. After logging in, the page should`);
  console.log(`show the article (publisher's site through proxy) — that confirms`);
  console.log(`libra has set its session cookie.`);
  await page.goto(loginUrl);

  if (args.probe) {
    console.log(`After login, the page will navigate to a test paper to verify access.`);
    console.log(`Press Enter when you've finished logging in...`);
    const rl = readline.createInterface({ input: process.stdin });
    await new Promise(r => rl.once('line', () => { rl.close(); r(); }));

    const testUrl = `${cfg.proxy_prefix}/_Lib_Proxy_Url/https://doi.org/${args.probe}`;
    console.log(`Navigating to: ${testUrl}`);
    await page.goto(testUrl);
    await page.waitForTimeout(3000);
    console.log(`Current URL: ${page.url()}`);
    console.log(`Title: ${await page.title()}`);
    console.log(`(Inspect the page to verify access. Press Enter to close.)`);
    const rl2 = readline.createInterface({ input: process.stdin });
    await new Promise(r => rl2.once('line', () => { rl2.close(); r(); }));
  } else {
    console.log('');
    console.log(`When you've finished logging in AND you can see the article page`);
    console.log(`(not SSO, not 'no access' page — the actual journal article), `);
    console.log(`close the browser window (or press Ctrl+C here).`);
    console.log(`Cookies will be saved to: ${sessionDir}`);
    // Wait for the page to be closed by the user
    await new Promise(r => browser.on('close', r));
  }

  // Read back the storageState that was saved incrementally during navigation.
  try {
    if (!fs.existsSync(stateFile)) {
      console.log(`\n⚠  storageState file was not created. You may have closed the`);
      console.log(`   browser before any navigation completed. Re-run login.mjs.`);
    } else {
      const state = JSON.parse(fs.readFileSync(stateFile, 'utf-8'));
      const proxyHostname = (cfg.proxy_prefix && new URL(cfg.proxy_prefix).hostname) || '';
      const libraCookies = state.cookies.filter(c => c.domain.includes(proxyHostname.replace(/^www\./, '')));
      const ssoCookies = state.cookies.filter(c => /sso/i.test(c.domain));
      console.log(`\nSession check:`);
      console.log(`  proxy-host cookies (${proxyHostname}): ${libraCookies.length}`);
      console.log(`  SSO cookies: ${ssoCookies.length}`);
      console.log(`  Total cookies in storageState: ${state.cookies.length}`);
      console.log(`  storageState file: ${stateFile}`);
      if (libraCookies.length === 0) {
        console.log(`  ⚠  WARNING: no cookies for proxy hostname. The runner will likely fail.`);
        console.log(`     Re-run login.mjs and make sure you reach a journal article page`);
        console.log(`     (not just SSO) before closing the window.`);
      } else {
        console.log(`  ✓ proxy session looks good`);
      }
    }
  } catch (e) {
    console.log(`Could not inspect storageState: ${e.message}`);
  }

  await browser.close();
  console.log(`✓ Session saved to ${sessionDir}`);
}

main().catch(e => { console.error(e); process.exit(1); });
