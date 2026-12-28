#!/usr/bin/env node
// What the app must still do, whatever it looks like.
//
// Drives the built app (`npm run build` → out/) in headless Chromium
// against the real backend on made-up meetings (app_backend.py). Each
// check says what a person can do or see and finds it by its words, not
// by markup, so the same checks hold across a redesign.
//
// The pages are served as the desktop shell serves them: from its own
// origin and under the Content Security Policy in tauri.conf.json, so a
// style, font or script the policy blocks fails here and not on a Mac.
//
//   npm run build
//   python tools/ui-harness/app_backend.py &
//   node tools/ui-harness/flows.mjs            # every check
//   node tools/ui-harness/flows.mjs recording  # those whose name matches

import { createHash } from 'node:crypto';
import { existsSync, readFileSync, statSync } from 'node:fs';
import { dirname, extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const OUT = join(ROOT, 'out');
const APP = 'http://tauri.localhost';
const API = 'http://127.0.0.1:17645';
const CSP = JSON.parse(readFileSync(join(ROOT, 'src-tauri/tauri.conf.json'), 'utf8'))
  .app.security.csp;
const TYPES = {
  '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css',
  '.woff2': 'font/woff2', '.woff': 'font/woff', '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon', '.png': 'image/png', '.json': 'application/json',
  '.txt': 'text/plain',
};

export const VIEWS = [
  'Record', 'Sessions', 'Follow-Ups', 'Commitments', 'Decisions',
  'Knowledge Base', 'Clients', 'Engagements', 'Insights', 'Prep Brief',
  'Settings', 'Usage Guide',
];

// Where the title differs from the menu's word for it.
const TITLES = { 'Follow-Ups': 'follow[- ]ups', 'Usage Guide': 'usage guide|help' };

async function serveApp(context) {
  await context.route(`${APP}/**`, (route) => {
    const path = decodeURIComponent(new URL(route.request().url()).pathname);
    let file = normalize(join(OUT, path));
    if (!file.startsWith(OUT)) return route.fulfill({ status: 403 });
    if (existsSync(file) && statSync(file).isDirectory()) file = join(file, 'index.html');
    if (!existsSync(file)) return route.fulfill({ status: 404 });
    const body = readFileSync(file);
    const headers = { 'content-type': TYPES[extname(file)] ?? 'application/octet-stream' };
    if (extname(file) === '.html') {
      // Tauri adds a hash for each inline script it finds at build time.
      const hashes = [...body.toString().matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/g)]
        .map((m) => `'sha256-${createHash('sha256').update(m[1]).digest('base64')}'`);
      headers['content-security-policy'] =
        CSP.replace("script-src 'self'", `script-src 'self' ${hashes.join(' ')}`);
    }
    return route.fulfill({ status: 200, headers, body });
  });
}

/** The real reply to `path`, with some fields changed. */
async function changeReply(page, path, change) {
  await page.route(`${API}${path}`, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const reply = await route.fetch();
    const json = await reply.json();
    return route.fulfill({ response: reply, json: change(json) });
  });
}

/** Answer `path` without reaching the backend, and count the calls. */
async function catchCalls(page, method, path, json = {}) {
  const calls = [];
  await page.route(`${API}${path}`, (route) => {
    if (route.request().method() !== method) return route.fallback();
    calls.push(route.request().postDataJSON?.() ?? null);
    return route.fulfill({
      status: 200, json,
      headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
    });
  });
  return calls;
}

const recording = (over = {}) => (status) => ({
  ...status, is_recording: true, session_id: 'live0001',
  started_at: new Date(Date.now() - 65_000).toISOString(), ...over,
});

const seen = (scope, text) => scope.getByText(text).filter({ visible: true }).first();
const visible = (scope, text, timeout = 8000) =>
  seen(scope, text).waitFor({ state: 'visible', timeout });

const navigation = (page) => page.locator('nav, aside').filter({ hasText: 'Usage Guide' }).first();

async function open(page) {
  await page.goto(`${APP}/`);
  await navigation(page).getByText('Sessions', { exact: true }).first()
    .waitFor({ state: 'visible', timeout: 15000 });
}
const goTo = (page, view) => navigation(page).getByText(view, { exact: true }).first().click();

function assert(ok, message) { if (!ok) throw new Error(message); }

const CHECKS = {
  async 'tables: pages with numbers, and a page size that is remembered'(page) {
    await open(page);
    await goTo(page, 'Decisions');
    const rows = page.locator('table tbody tr');
    const count = async (n) => {
      await page.waitForFunction((want) =>
        document.querySelectorAll('table tbody tr').length === want, n);
    };
    await count(25);
    const first = await rows.first().innerText();
    await page.getByRole('button', { name: 'Page 2', exact: true }).click();
    await page.waitForFunction((text) =>
      document.querySelector('table tbody tr').innerText !== text, first);
    await page.getByRole('button', { name: 'Preferences' }).click();
    await page.getByRole('radio', { name: /^10 / }).check();
    await page.getByRole('button', { name: 'Confirm' }).click();
    await count(10);
    await page.reload();
    await goTo(page, 'Decisions');
    await count(10);
    await page.getByRole('button', { name: 'Page 3', exact: true }).click();
    await page.getByRole('button', { name: /all clients/i }).click();
    await page.getByRole('option', { name: 'Acme' }).click();
    await page.locator('button[aria-label="Page 1"][aria-current]').waitFor({ state: 'visible' });
    await page.getByRole('button', { name: /acme/i }).first().click();
    await page.getByRole('option', { name: 'All clients' }).click();
    await page.getByPlaceholder('Find a decision').fill('hooli');
    await visible(page, /\(\d+\/\d+\)/);
    assert(!/acme/i.test(await page.locator('table tbody').innerText()), 'the find box did not narrow the rows');
  },

  async 'every view opens without an error'(page) {
    await open(page);
    for (const view of VIEWS) {
      await goTo(page, view);
      await page.getByRole('heading', { name: new RegExp(TITLES[view] ?? view, 'i') }).first()
        .waitFor({ state: 'visible', timeout: 8000 });
      await page.waitForTimeout(250);
      assert(!(await page.getByText('view hit a problem').count()), `${view} crashed`);
    }
  },

  async 'the app opens on Record'(page) {
    await open(page);
    await page.getByRole('button', { name: /start recording/i }).first().waitFor({ state: 'visible' });
  },

  async 'sessions: the list, the waiting count, and the details of a meeting'(page) {
    await open(page);
    await navigation(page).getByText('2', { exact: true }).waitFor({ state: 'visible' });
    await goTo(page, 'Sessions');
    await seen(page, 'Acme design workshop').click();
    await page.getByRole('tab', { name: 'Summary' }).click();
    await visible(page, /The team agreed the pilot scope/);
    await page.getByRole('tab', { name: /transcript/i }).click();
    await visible(page, /Who owns the call flow export/);
  },

  async 'recording: stop is in reach on every view and stops once'(page) {
    await changeReply(page, '/recording/status', recording());
    const stops = await catchCalls(page, 'POST', '/recording/stop', { session_id: 'live0001' });
    await open(page);
    for (const view of VIEWS) {
      await goTo(page, view);
      const stop = page.getByRole('button', { name: /^stop( recording)?$/i }).first();
      await stop.waitFor({ state: 'visible', timeout: 5000 });
      const box = await stop.boundingBox();
      assert(box && box.y >= 0 && box.y + box.height <= page.viewportSize().height,
        `${view}: stop is off the screen`);
    }
    await visible(page, /1:\d\d/);
    await goTo(page, 'Clients');
    await page.getByRole('button', { name: /^stop( recording)?$/i }).first().click();
    await visible(page, 'Recording stopped');
    assert(stops.length === 1, `stop was sent ${stops.length} times`);
  },

  async 'recording: a failed stop says so and keeps the indicator'(page) {
    await changeReply(page, '/recording/status', recording());
    await page.route(`${API}/recording/stop`, (r) => r.abort());
    await open(page);
    await goTo(page, 'Clients');
    await page.getByRole('button', { name: /^stop( recording)?$/i }).first().click();
    await visible(page, /Couldn.t stop/);
    await page.getByRole('button', { name: /^stop( recording)?$/i }).first().waitFor({ state: 'visible' });
  },

  async 'recording: lost system audio is announced away from Record'(page) {
    await changeReply(page, '/recording/status', recording({
      capture_warning: 'System audio is not being captured.',
      capture_warning_code: 'system_audio_unavailable',
    }));
    await open(page);
    await goTo(page, 'Clients');
    await visible(page, 'Only your mic is recording');
    await visible(page, 'System audio is not being captured.');
    await page.getByRole('button', { name: 'Open Record' }).click();
    await page.getByRole('heading', { name: /record/i }).first().waitFor({ state: 'visible' });
  },

  async 'recording: an automatic start and a skipped one are announced'(page) {
    await changeReply(page, '/recording/status', recording({
      auto_record_subject: 'Globex weekly status',
      auto_record_skip_reason: 'No microphone is configured.',
    }));
    await open(page);
    await visible(page, 'Auto-recording started');
    await visible(page, 'No microphone is configured.');
  },

  async 'messages: one that arrives while typing does not take the keyboard, and goes away'(page) {
    let status = (s) => s;
    await changeReply(page, '/recording/status', (s) => status(s));
    await open(page);
    await goTo(page, 'Sessions');
    const box = page.getByPlaceholder(/filter|find/i).first();
    await box.click();
    await page.keyboard.type('glo');
    status = (s) => ({ ...s, auto_record_skip_reason: 'No microphone is configured.' });
    await visible(page, 'No microphone is configured.');
    status = recording({
      capture_warning: 'System audio is not being captured.',
      capture_warning_code: 'system_audio_unavailable',
    });
    await visible(page, 'Only your mic is recording');
    await page.waitForTimeout(600);
    await page.keyboard.type('bex');
    assert(await box.inputValue() === 'globex', `the box holds "${await box.inputValue()}"`);
    await seen(page, 'No microphone is configured.').waitFor({ state: 'hidden', timeout: 14000 });
  },

  async 'messages: dismissing one with the keyboard lets later ones expire'(page) {
    await catchCalls(page, 'POST', '/settings', { ok: true });
    await changeReply(page, '/recording/status', (s) => ({
      ...s, auto_record_skip_reason: 'No microphone is configured.',
    }));
    await open(page);
    await visible(page, 'No microphone is configured.');
    await page.getByRole('button', { name: 'Dismiss' }).focus();
    await page.keyboard.press('Enter');
    await seen(page, 'No microphone is configured.').waitFor({ state: 'hidden' });
    await goTo(page, 'Settings');
    await page.getByRole('button', { name: /save settings/i }).evaluate((b) => b.click());
    await visible(page, /Settings saved/);
    await seen(page, /Settings saved/).waitFor({ state: 'hidden', timeout: 9000 });
  },

  async 'messages: are on top of an open dialog'(page) {
    let status = (s) => s;
    await changeReply(page, '/recording/status', (s) => status(s));
    await open(page);
    await goTo(page, 'Sessions');
    await page.getByRole('button', { name: 'Import Recording' }).click();
    await page.getByRole('dialog').waitFor({ state: 'visible' });
    status = recording({
      capture_warning: 'System audio is not being captured.',
      capture_warning_code: 'system_audio_unavailable',
    });
    const says = 'System audio is not being captured.';
    await visible(page, says);
    await page.waitForTimeout(400);
    const box = await seen(page, says).boundingBox();
    const onTop = await page.evaluate(([x, y]) =>
      document.elementFromPoint(x, y)?.textContent ?? '', [box.x + box.width / 2, box.y + box.height / 2]);
    assert(onTop.includes(says), 'the message is behind the dialog');
  },

  async 'menu: collapsed, it still shows what is waiting and what is running'(page) {
    await page.addInitScript(() => localStorage.setItem('navCollapsed', '1'));
    await changeReply(page, '/recording/status', (s) => ({
      ...s, is_processing: true, current_status: 'Identifying speakers',
      pipeline: { ...s.pipeline, label: 'Identifying speakers', percent: 45 },
    }));
    await page.goto(`${APP}/`);
    await visible(page.locator('nav'), /^2$/);
    await page.getByRole('button', { name: /Identifying speakers/ }).first().click();
    await visible(page, 'Assigning speakers');
  },

  async 'recording: the bar names what is being recorded'(page) {
    await changeReply(page, '/recording/status',
      recording({ auto_record_subject: 'Globex weekly status' }));
    await open(page);
    await goTo(page, 'Clients');
    await visible(page.locator('#top-bar'), /Globex weekly status/);
  },

  async 'recording: call notes leave Stop in reach'(page) {
    await changeReply(page, '/recording/status', recording());
    await open(page);
    await page.getByRole('button', { name: 'Open call notes' }).click();
    await page.getByRole('complementary', { name: 'Call notes' }).waitFor({ state: 'visible' });
    const box = await page.locator('#top-bar').getByRole('button', { name: 'Stop recording' }).boundingBox();
    const hit = await page.evaluate(([x, y]) =>
      !!document.elementFromPoint(x, y)?.closest('#top-bar'), [box.x + box.width / 2, box.y + box.height / 2]);
    assert(hit, 'the notes cover the Stop button');
  },

  async 'settings: a tab opens at its top'(page) {
    await open(page);
    await goTo(page, 'Settings');
    const y = () => page.evaluate(() => window.scrollY);
    await visible(page, 'HuggingFace Token');
    for (const tab of ['Recording & Co-Pilot', 'Setup']) {
      await page.evaluate(() => window.scrollTo(0, 700));
      assert(await y() > 500, `there is not enough to scroll before ${tab}`);
      await seen(page, tab).click();
      await page.waitForTimeout(200);
      assert(await y() < 20, `${tab} opened ${await y()} px down`);
    }
  },

  async 'details: the side panel opens on a row and closes again'(page) {
    await open(page);
    await goTo(page, 'Decisions');
    await page.locator('table tbody a').first().click();
    await visible(page, 'Alternatives considered');
    await page.getByRole('button', { name: /close/i }).last().click();
    await seen(page, 'Alternatives considered').waitFor({ state: 'hidden' });
    await page.locator('table tbody a').first().click();
    await visible(page, 'Alternatives considered');
    await goTo(page, 'Clients');
    await seen(page, 'Alternatives considered').waitFor({ state: 'hidden' });
  },

  async 'processing: the step is visible from another view, with its history'(page) {
    await changeReply(page, '/recording/status', (s) => ({
      ...s, is_processing: true, current_status: 'Identifying speakers',
      pipeline: {
        ...s.pipeline, label: 'Identifying speakers', percent: 45, active: 'diarize',
        stages: s.pipeline.stages.map((x, i) => ({ ...x, state: ['done', 'active', 'pending'][i] })),
      },
    }));
    await open(page);
    await goTo(page, 'Decisions');
    await visible(page, 'Identifying speakers');
    await seen(page, 'Identifying speakers').click();
    await visible(page, 'Assigning speakers');
  },

  async 'settings: save sends the settings and says so'(page) {
    const saves = await catchCalls(page, 'POST', '/settings', { ok: true });
    await open(page);
    await goTo(page, 'Settings');
    await page.getByRole('button', { name: /save settings/i }).click();
    await visible(page, /Settings saved/);
    assert(saves.length === 1, `settings were sent ${saves.length} times`);
    assert(saves[0]?.whisper_model === 'base', 'the settings sent are not the ones loaded');
  },

  async 'appearance: dark mode stays after a restart'(page) {
    await open(page);
    const dark = () => page.evaluate(() => document.documentElement.classList.contains('dark'));
    assert(!(await dark()), 'starts light');
    await page.evaluate(() => localStorage.setItem('mr-theme', '{"mode":"dark","accent":"ocean"}'));
    await page.reload();
    await navigation(page).waitFor({ state: 'visible' });
    assert(await dark(), 'the saved dark mode was not applied');
    const back = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    const [r, g, b] = back.match(/\d+/g).map(Number);
    assert(r + g + b < 200, `the page is not dark: ${back}`);
  },

  async 'decisions: a status change is saved'(page) {
    await open(page);
    await goTo(page, 'Decisions');
    await seen(page, /Start with the Acme billing queue/).click();
    await visible(page, 'It has the clearest call reasons.');
    await visible(page, 'Starting with the smallest queue.');
    const saves = [];
    page.on('request', (q) => {
      if (/\/item-status/.test(q.url()) && q.method() === 'PATCH') saves.push(q.postDataJSON());
    });
    await page.locator('[role=combobox], button[aria-haspopup=listbox]')
      .filter({ hasText: /active/i, visible: true }).last().click();
    await page.getByRole('option', { name: 'Implemented', exact: true }).click();
    await page.waitForTimeout(400);
    assert(saves.length === 1 && saves[0].status === 'implemented',
      `sent ${JSON.stringify(saves)}`);
    await page.reload();
    await goTo(page, 'Decisions');
    await seen(page, /Start with the Acme billing queue/).click();
    await visible(page, /^implemented$/i);
  },

  async 'start-up: waits for the backend and then opens'(page) {
    let up = false;
    await page.route(`${API}/health`, (r) => (up ? r.fallback() : r.abort()));
    await page.goto(`${APP}/`);
    await visible(page, /Starting backend/);
    up = true;
    await navigation(page).waitFor({ state: 'visible', timeout: 8000 });
  },

  async 'first run: the tour opens when nothing is set up'(page) {
    await page.route(`${API}/sessions`, (r) => r.fulfill({
      status: 200, json: [],
      headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
    }));
    await page.goto(`${APP}/`);
    await page.getByRole('dialog').waitFor({ state: 'visible', timeout: 10000 });
  },
};

// What a check causes on purpose: a refused request is logged by the
// browser itself.
const EXPECTED = [/net::ERR_FAILED/, /Failed to load resource/];

async function run(browser, name, check) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const errors = [];
  try {
    await serveApp(context);
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    page.on('pageerror', (e) => errors.push(e.message));
    page.on('console', (m) => {
      if (m.type() === 'error' && !EXPECTED.some((r) => r.test(m.text()))) errors.push(m.text());
    });
    try {
      await check(page);
      assert(!errors.length, `errors in the page: ${errors.slice(0, 3).join(' | ').slice(0, 400)}`);
    } catch (e) {
      if (process.env.SHOTS) {
        await page.screenshot({ path: join(process.env.SHOTS, `${name.replace(/\W+/g, '-')}.png`) });
      }
      throw e;
    }
    return null;
  } catch (e) {
    return e.message.split('\n').slice(0, 3).join(' ').slice(0, 400);
  } finally {
    // The status poll may be mid-answer.
    for (const page of context.pages()) await page.unrouteAll({ behavior: 'ignoreErrors' });
    await context.unrouteAll({ behavior: 'ignoreErrors' });
    await context.close();
  }
}

const wanted = process.argv[2] ?? '';
const names = Object.keys(CHECKS).filter((n) => n.includes(wanted));
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM ?? '/opt/pw-browsers/chromium',
  // Chromium asks before a page may call 127.0.0.1. The page here is the
  // app itself, and the shell's webview does not ask.
  args: ['--disable-features=LocalNetworkAccessChecks'],
});
let failed = 0;
const queue = [...names];
await Promise.all(Array.from({ length: 4 }, async () => {
  for (let name = queue.shift(); name; name = queue.shift()) {
    const problem = await run(browser, name, CHECKS[name]);
    if (problem) failed += 1;
    console.log(problem ? `FAIL  ${name}\n      ${problem}` : `ok    ${name}`);
  }
}));
await browser.close();
console.log(`${names.length - failed} of ${names.length} checks passed`);
process.exit(failed ? 1 : 0);
