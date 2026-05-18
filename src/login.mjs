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
  const loginUrl = cfg.login_url || cfg.proxy_prefix;
  console.log(`Opening ${loginUrl} — please log in.`);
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
    console.log(`When you've finished logging in, close the browser window (or press Ctrl+C here).`);
    console.log(`Cookies will be saved to: ${sessionDir}`);
    // Wait for the page to be closed by the user
    await new Promise(r => browser.on('close', r));
  }

  await browser.close();
  console.log(`✓ Session saved to ${sessionDir}`);
}

main().catch(e => { console.error(e); process.exit(1); });
