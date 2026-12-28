// The built app in a browser, as the desktop shell serves it. Used by
// flows.mjs (what it must do) and layout.mjs (how it must fit).

import { createHash } from 'node:crypto';
import { existsSync, readFileSync, statSync } from 'node:fs';
import { dirname, extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

export const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const OUT = join(ROOT, 'out');
export const APP = 'http://tauri.localhost';
export const API = 'http://127.0.0.1:17645';
const CSP = JSON.parse(readFileSync(join(ROOT, 'src-tauri/tauri.conf.json'), 'utf8'))
  .app.security.csp;
const TYPES = {
  '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css',
  '.woff2': 'font/woff2', '.woff': 'font/woff', '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon', '.png': 'image/png', '.json': 'application/json',
  '.txt': 'text/plain',
};

export async function serveApp(context) {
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
export async function changeReply(page, path, change) {
  await page.route(`${API}${path}`, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const reply = await route.fetch();
    const json = await reply.json();
    return route.fulfill({ response: reply, json: change(json) });
  });
}

export const navigation = (page) => page.locator('nav, aside').filter({ hasText: 'Usage Guide' }).first();

export async function open(page) {
  await page.goto(`${APP}/`);
  await navigation(page).getByText('Sessions', { exact: true }).first()
    .waitFor({ state: 'visible', timeout: 15000 });
}
export const goTo = (page, view) => navigation(page).getByText(view, { exact: true }).first().click();

/** The browser. `scrollbars`: always there and taking their room, as
 *  on a Mac with a mouse and on Windows. */
export const browse = ({ scrollbars = false } = {}) => chromium.launch({
  executablePath: process.env.CHROMIUM ?? '/opt/pw-browsers/chromium',
  // Chromium asks before a page may call 127.0.0.1. The page here is the
  // app itself, and the shell's webview does not ask.
  args: ['--disable-features=LocalNetworkAccessChecks,OverlayScrollbar'],
  ignoreDefaultArgs: scrollbars ? ['--hide-scrollbars'] : [],
});
