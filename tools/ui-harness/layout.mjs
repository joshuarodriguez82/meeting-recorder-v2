#!/usr/bin/env node
// Does everything fit, on every page, with data that does not help?
//
// Opens each page, tab and panel of the built app on the awkward library
// of app_backend.py, with scrollbars that take their room, and looks for
// what a person would call broken: a table wider than its page, a row as
// tall as a paragraph, words cut in the middle or cut off, boxes that
// touch, controls that lie on each other.
//
//   npm run build
//   UI_HARNESS_LONG=1 python tools/ui-harness/app_backend.py &
//   node tools/ui-harness/layout.mjs               # everything
//   node tools/ui-harness/layout.mjs Sessions      # those whose name matches
//   SHOTS=/some/folder node tools/ui-harness/layout.mjs   # a picture of each

import { join } from 'node:path';
import { browse, changeReply, goTo, open, serveApp } from './served.mjs';

const SIZES = { wide: [1512, 900], usual: [1280, 920], small: [960, 640] };
const main = (page) => page.getByRole('main');
const inMinutes = (n) => new Date(Date.now() + n * 60_000).toISOString();

const on = (view, more) => async (page) => {
  await open(page);
  await goTo(page, view);
  await page.waitForTimeout(700);
  await more?.(page);
};
const tab = (name) => (page) => page.getByRole('tab', { name }).filter({ visible: true }).first().click();
const setting = (name) => on('Settings', tab(name));
/** The first meeting, which has every warning a saved one can have. */
const meeting = (name) => on('Sessions', async (page) => {
  await main(page).locator('tbody a').first().click();
  await page.waitForTimeout(500);
  if (name) await page.getByRole('tab', { name }).filter({ visible: true }).last().click();
});
const client = (name) => on('Clients', async (page) => {
  await main(page).locator('tbody a').filter({ hasText: 'Umbrella' }).first().click();
  if (name) await tab(name)(page);
});
const firstRow = (view) => on(view, (page) => main(page).locator('tbody a').first().click());
const button = (name) => (page) => main(page).getByRole('button', { name }).first().click();

const calendar = (page) => changeReply(page, '/calendar/upcoming*', () => [1, 2, 3, 4].map((n) => ({
  subject: n % 2 ? 'RE: Umbrella / Acme: contact center migration steering committee and budget review (monthly, hybrid)' : 'Weekly status',
  start: inMinutes(60 * n), end: inMinutes(60 * n + 30), location: 'Microsoft Teams Meeting; Building 4, Room 2.017 (Northwest)',
  organizer: 'Doe, Jane [NORTH AMERICA]', attendees: ['jane.doe@example.com', 'a.very.long.address.of.someone@example.org'],
  duration: 30, source: n % 2 ? 'outlook' : 'extension', body: 'https://example.com/join/'.padEnd(160, 'x'),
})));
const live = async (page) => {
  await changeReply(page, '/recording/status', (s) => ({
    ...s, is_recording: true, session_id: 'live0001', started_at: inMinutes(-61),
  }));
  await on('Record')(page);
};

const pickClient = async (page) => {
  await main(page).getByRole('button', { name: /Pick a client|^Client/ }).first().click();
  await page.getByRole('option', { name: /^Umbrella/ }).click();
};
const inMenu = (button, item) => async (page) => {
  await main(page).getByRole('button', { name: button }).first().click();
  await page.getByRole('menuitem', { name: item }).first().click();
};

const SCENES = {
  Today: async (page) => {
    await changeReply(page, '/settings', (s) => ({ ...s, today_view_enabled: true }));
    await on('Today')(page);
  },
  Record: async (page) => { await calendar(page); await on('Record')(page); },
  'Record, an invite': async (page) => {
    await calendar(page);
    await on('Record', (p) => main(p).locator('tbody a').first().click())(page);
  },
  'Record, in a call': live,
  Sessions: on('Sessions'),
  'Sessions, import': on('Sessions', button('Import')),
  'Sessions, rename': on('Sessions', inMenu(/^Actions for/, 'Rename')),
  'Sessions, folders': on('Sessions', (page) => main(page).getByText(/folders/).last().click()),
  'Prep Brief': on('Prep Brief'),
  'Follow-Ups': on('Follow-Ups'),
  'Follow-Ups, owners': on('Follow-Ups', button('Manage owners')),
  'Follow-Ups, one': firstRow('Follow-Ups'),
  Commitments: on('Commitments'),
  'Commitments, one': firstRow('Commitments'),
  Decisions: on('Decisions'),
  'Decisions, one': firstRow('Decisions'),
  Clients: on('Clients'),
  'Clients, new': on('Clients', button('New client')),
  'Client, tag meetings': async (page) => {
    await SCENES['Client, Meetings'](page);
    await page.getByRole('button', { name: /^Tag meetings$/ }).first().click();
  },
  'Client, delete': async (page) => {
    await SCENES['Client, Meetings'](page);
    await page.getByRole('button', { name: 'Actions', exact: true }).click();
    await page.getByRole('menuitem', { name: 'Delete' }).click();
  },
  Engagements: on('Engagements'),
  'Engagements, details': on('Engagements', async (page) => {
    await pickClient(page);
    await main(page).getByRole('button', { name: 'Add details' }).click();
  }),
  Insights: on('Insights'),
  'Knowledge Base': on('Knowledge Base'),
  'Knowledge Base, found': on('Knowledge Base', async (page) => {
    await main(page).getByRole('searchbox').or(main(page).locator('input')).first().fill('migration');
    await page.keyboard.press('Enter');
  }),
  'Usage Guide': on('Usage Guide'),
  'Usage Guide, a table': on('Usage Guide', (page) => page.getByRole('link', { name: 'Choose an AI service' }).first().click()),
  Settings: on('Settings'),
};
for (const t of ['Templates & Integrations', 'Recording & Co-Pilot', 'Data & Diagnostics', 'Appearance']) {
  SCENES[`Settings, ${t}`] = setting(t);
}
for (const t of ['', 'Summary', /^Transcript/, /^Speakers/, 'Actions', 'Decisions', 'Requirements', 'Notes']) {
  SCENES[`Meeting, ${String(t || 'Overview').replace(/\W/g, '')}`] = meeting(t);
}
for (const t of ['', /^Actions|^Open actions/, /^Decisions/, /^Projects/, 'Folders']) {
  SCENES[`Client, ${String(t || 'Meetings').replace(/\W+/g, ' ').trim()}`] = client(t);
}
for (const t of ['Decisions', 'Action items', 'Open questions', 'Defects']) {
  SCENES[`Engagements, ${t}`] = on('Engagements', async (page) => {
    await pickClient(page);
    await tab(new RegExp(`^${t}`))(page);
  });
}

/** Runs in the page. What is wrong, each once, in words. */
function faults() {
  const out = new Set();
  const say = (kind, el, extra = '') => out.add(
    `${kind}: "${(el.innerText || el.placeholder || el.getAttribute('aria-label') || el.tagName).trim().replace(/\s+/g, ' ').slice(0, 70)}"${extra}`);
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1 && el.checkVisibility({ visibilityProperty: true, opacityProperty: true });
  };
  const all = (q, root = document) => [...root.querySelectorAll(q)].filter(shown);
  const root = document.documentElement;
  if (root.scrollWidth > root.clientWidth) out.add(`page wider than the window by ${root.scrollWidth - root.clientWidth}`);

  for (const table of all('table')) {
    let box = table.parentElement;
    while (box && !/auto|scroll/.test(getComputedStyle(box).overflowX)) box = box.parentElement;
    if (box && box !== document.body && box.scrollWidth - box.clientWidth > 1) say('table wider than its place', table, ` by ${box.scrollWidth - box.clientWidth}`);
  }
  for (const row of all('tbody tr')) {
    const h = row.getBoundingClientRect().height;
    // A small window may take more lines for a text that is not cut.
    if (h > (innerWidth < 1000 ? 200 : 160)) say('tall row', row, ` ${Math.round(h)}px`);
  }
  // Cut off without a sign of it, and hints that do not fit their field.
  const pen = document.createElement('canvas').getContext('2d');
  for (const field of all('input[placeholder]')) {
    if (field.value) continue;
    const s = getComputedStyle(field);
    pen.font = `${s.fontStyle} ${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
    const room = field.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight);
    if (pen.measureText(field.placeholder).width > room + 1) say('hint cut off', field, ` ${Math.round(room)}px`);
  }
  const texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  for (let node = texts.nextNode(); node; node = texts.nextNode()) {
    const el = node.parentElement;
    if (!node.data.trim() || !el || /SCRIPT|STYLE|NOSCRIPT/.test(el.tagName) || el.closest('.read-only') || !shown(el)) continue;
    // Words split over two lines, though they are short enough not to be.
    for (const m of node.data.matchAll(/[\p{L}\p{N}]{3,18}/gu)) {
      // Part of an address or a file name has to break somewhere.
      const around = node.data.slice(0, m.index).split(/\s/).at(-1) + m[0] + node.data.slice(m.index + m[0].length).split(/\s/)[0];
      if (around.length > 24) continue;
      range.setStart(node, m.index); range.setEnd(node, m.index + m[0].length);
      const tops = new Set([...range.getClientRects()].filter((r) => r.width > 0.5).map((r) => Math.round(r.top / 6)));
      if (tops.size > 1) { say(`word broken (${m[0]})`, el); break; }
    }
    range.selectNodeContents(node);
    const r = range.getBoundingClientRect();
    for (let box = el; box && box !== document.body; box = box.parentElement) {
      const s = getComputedStyle(box);
      if (/auto|scroll/.test(s.overflowX)) break;
      if (s.position === 'fixed') break;
      if (/hidden|clip/.test(s.overflowX)) {
        const b = box.getBoundingClientRect();
        if (b.width > 1 && r.right > b.right + 1.5 && s.webkitLineClamp === 'none') { say('text cut off', el); break; }
      }
    }
  }
  // Framed boxes, and what comes right under them.
  const frames = all('main div, main section, [role=main] div').filter((el) => {
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return r.width > 260 && r.height > 44 && parseFloat(s.borderTopWidth) >= 1 && parseFloat(s.borderBottomWidth) >= 1 && parseFloat(s.borderTopLeftRadius) >= 6;
  });
  const things = all('main :is(h1, h2, h3, button, a, p, input, table, summary, li), [role=main] :is(h1, h2, h3)');
  for (const f of frames) {
    const a = f.getBoundingClientRect();
    for (const t of [...things, ...frames]) {
      if (t === f || f.contains(t) || t.contains(f)) continue;
      if (t.closest('.save-bar') || f.closest('.save-bar') || getComputedStyle(t).position === 'fixed' || t.closest('[role=dialog]') !== f.closest('[role=dialog]')) continue;
      const b = t.getBoundingClientRect();
      if (b.left < a.right && b.right > a.left && b.top > a.bottom - 6 && b.top < a.bottom + 6) say('touches the box above it', t, ` ${Math.round(b.top - a.bottom)}px`);
    }
  }
  // A field's own cross and arrow lie on it.
  const inField = (x, y) => [x, y].some((el) => el.tagName === 'INPUT') && [x, y].some((el) => el.tagName === 'BUTTON');
  const controls = all('main :is(button, input, a), [role=main] button').filter((el) => !el.closest('[aria-hidden=true]'));
  // Without what its scrolling box hides of it.
  const visiblePart = (el) => {
    const r = el.getBoundingClientRect();
    const v = { left: r.left, right: r.right, top: r.top, bottom: r.bottom };
    for (let box = el.parentElement; box; box = box.parentElement) {
      if (!/auto|scroll|hidden/.test(getComputedStyle(box).overflowX)) continue;
      const b = box.getBoundingClientRect();
      v.left = Math.max(v.left, b.left); v.right = Math.min(v.right, b.right);
      v.top = Math.max(v.top, b.top); v.bottom = Math.min(v.bottom, b.bottom);
    }
    return v;
  };
  // A table's head stays while its rows go by under it.
  const stuck = (el) => {
    let box = el;
    while (box && !/sticky|fixed/.test(getComputedStyle(box).position)) box = box.parentElement;
    return box;
  };
  controls.forEach((x, i) => controls.slice(i + 1).forEach((y) => {
    if (x.contains(y) || y.contains(x)) return;
    const a = visiblePart(x); const b = visiblePart(y);
    const w = Math.min(a.right, b.right) - Math.max(a.left, b.left);
    const h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
    if (w > 4 && h > 4 && !x.parentElement.contains(y) && !y.parentElement.contains(x) && !inField(x, y) && stuck(x) === stuck(y)) {
      const at = document.elementFromPoint((Math.max(a.left, b.left) + Math.min(a.right, b.right)) / 2, (Math.max(a.top, b.top) + Math.min(a.bottom, b.bottom)) / 2);
      if (at && (x.contains(at) || y.contains(at))) say('lies on another control', y);
    }
  }));
  return [...out];
}

/** Runs in the page. Whether it settles: a scrollbar that comes and
 *  goes can make a table change its columns for ever. */
async function restless() {
  const heads = () => `${document.querySelectorAll('thead th').length} of ${document.documentElement.scrollHeight}`;
  let was = heads(); let changes = 0;
  for (let end = performance.now() + 600; performance.now() < end;) {
    await new Promise(requestAnimationFrame);
    const is = heads();
    if (is !== was) changes += 1;
    was = is;
  }
  return changes > 1 ? [`does not settle: its columns changed ${changes} times`] : [];
}

const wanted = process.argv[2] ?? '';
const sizes = process.argv[3]?.split(',') ?? Object.keys(SIZES);
const browser = await browse({ scrollbars: true });
const queue = Object.keys(SCENES).filter((n) => n.includes(wanted))
  .flatMap((name) => sizes.map((size) => [name, size]));
const total = queue.length;
let bad = 0;
await Promise.all(Array.from({ length: 5 }, async () => {
  for (let job = queue.shift(); job; job = queue.shift()) {
    const [name, size] = job;
    const [width, height] = SIZES[size];
    const context = await browser.newContext({
      viewport: { width, height }, locale: 'en-US', timezoneId: 'America/Denver',
    });
    let found;
    try {
      await serveApp(context);
      const page = await context.newPage();
      page.setDefaultTimeout(8000);
      await SCENES[name](page);
      await page.waitForTimeout(700);
      found = [...await page.evaluate(restless), ...await page.evaluate(faults)];
      await page.unrouteAll({ behavior: 'ignoreErrors' });
    } catch (e) {
      found = [`could not be opened: ${e.message.split('\n')[0].slice(0, 200)}`];
    }
    const page = context.pages()[0];
    if (process.env.SHOTS && page) await page.screenshot({ path: join(process.env.SHOTS, `${name.replace(/\W+/g, '-')}.${size}.png`) });
    await context.unrouteAll({ behavior: 'ignoreErrors' });
    await context.close();
    if (found.length) bad += 1;
    console.log(found.length ? `FAIL  ${name}, ${size}\n${found.slice(0, 12).map((f) => `      ${f}`).join('\n')}` : `ok    ${name}, ${size}`);
  }
}));
await browser.close();
console.log(`${total - bad} of ${total} fit`);
process.exit(bad ? 1 : 0);
