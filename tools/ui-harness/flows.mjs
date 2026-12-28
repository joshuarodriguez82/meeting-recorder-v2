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
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { API, APP, ROOT, browse, changeReply, goTo, navigation, open, serveApp } from './served.mjs';

const VIEWS = [
  'Record', 'Sessions', 'Follow-Ups', 'Commitments', 'Decisions',
  'Knowledge Base', 'Clients', 'Engagements', 'Insights', 'Prep Brief',
  'Settings', 'Usage Guide',
];

// Where the title differs from the menu's word for it.
const TITLES = { 'Follow-Ups': 'follow[- ]ups', 'Usage Guide': 'usage guide|help' };

const seen = (scope, text) => scope.getByText(text).filter({ visible: true }).first();
const visible = (scope, text, timeout = 8000) =>
  seen(scope, text).waitFor({ state: 'visible', timeout });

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

async function openMeeting(page, name) {
  await open(page);
  await goTo(page, 'Sessions');
  await page.getByRole('link', { name }).click();
  await page.getByRole('tab', { name: 'Overview' }).waitFor({ state: 'visible' });
}

const fixture = (name) =>
  JSON.parse(readFileSync(join(ROOT, 'src/lib/__fixtures__', name), 'utf8'));
const inMinutes = (n) => new Date(Date.now() + n * 60_000).toISOString();

// What the calendar endpoints reply, by the shape of _serialize_meetings.
const invite = (over) => ({
  subject: 'Acme design review', start: inMinutes(60), end: inMinutes(90),
  location: 'Online', organizer: 'Roe, Jane [EMEA]',
  attendees: ['jane.roe@example.com', 'sam.poe@example.org'], duration: 30,
  source: 'outlook', ...over,
});

// A connected hub, by the shape of HubPushService's connection().
const hub = (over) => ({
  connected: true, hub_url: 'https://hub.example.com', workspace_id: 'ws1', workspace_name: 'My workspace',
  token_present: true, enabled: true, broken: false, last_push_at: '2026-10-01T09:00:00',
  last_push_result: 'ok', pushed_count: 12, clients: [], legacy_bindings: 0, ...over,
});

// Settings: a box, list or switch by the words beside it.
const after = (page, label, what) => page.locator('main, [role=main]').first()
  .getByText(label, { exact: true }).filter({ visible: true }).first().locator(`xpath=following::${what}[1]`);
const box = (page, label) => after(page, label, '*[self::input or self::textarea]');
const picker = (page, label) => after(page, label, '*[self::button or @role="combobox"]');
const flip = (page, label) => page.getByText(label, { exact: true }).filter({ visible: true }).first()
  .locator('xpath=preceding::*[@role="switch"][1]').click({ force: true });

const settingsTab = (page, tab) =>
  page.getByRole('main').getByText(tab, { exact: true }).filter({ visible: true }).first().click();

/** Settings, on one of its tabs, with some of them changed. */
async function openSettings(page, tab, over = {}) {
  await changeReply(page, '/settings', (s) => ({ ...s, ...over }));
  const saves = await catchCalls(page, 'POST', '/settings', { ok: true });
  // Or the backend asks the provider itself for its models.
  await page.route(`${API}/providers/available-models*`, (route) => route.fulfill({
    status: 200, json: { models: [], source: 'empty', provider: '', error: null },
    headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
  }));
  await open(page);
  await goTo(page, 'Settings');
  await visible(page, 'HuggingFace token');
  if (tab) await settingsTab(page, tab);
  return saves;
}
async function saveSettings(page, saves) {
  const before = saves.length;
  await page.getByRole('button', { name: /save settings/i }).click();
  for (let i = 0; i < 50 && saves.length === before; i++) await page.waitForTimeout(100);
  assert(saves.length === before + 1, `settings were sent ${saves.length - before} times`);
  return saves.at(-1);
}
async function choose(page, label, option) {
  await picker(page, label).click();
  await page.getByRole('option', { name: option }).first().click();
}
/** Say yes when it asks, and keep what it asked. */
function sayYes(page) {
  const asked = [];
  page.on('dialog', (d) => { asked.push(d.message()); return d.accept(); });
  return asked;
}
const same = (got, want, what) => assert(
  JSON.stringify(got) === JSON.stringify(want), `${what}: ${JSON.stringify(got)}`);

/** Clients, with what is set up for them. */
async function openClients(page, configs = {}) {
  await changeReply(page, '/clients/config', () => configs);
  await open(page);
  await goTo(page, 'Clients');
}
const client = (over = {}) => ({ export_folder: '', knowledge_folder: '', display_name: '', ...over });
const mainPart = (page) => page.getByRole('main');
async function openClient(page, name, configs) {
  await openClients(page, configs);
  await seen(mainPart(page), new RegExp(`^${name}$`)).click();
  await page.getByRole('heading', { name, exact: true }).first().waitFor({ state: 'visible' });
}
const part = (page, name) => page.getByRole('tab', { name }).click();
/** The rows of a list of meetings to pick from. */
const pick = (page, name) =>
  page.getByRole('dialog').last().getByRole('checkbox', { name }).first().click();
const inDialog = (page, name) => page.getByRole('dialog').last().getByRole('button', { name }).click();

// The way to each part of a client.
async function clientForm(page, what) {
  await page.getByRole('button', { name: 'Actions', exact: true }).click();
  await page.getByRole('menuitem', { name: what === 'delete' ? 'Delete' : 'Rename or merge' }).click();
  return page.getByRole('dialog').getByRole('textbox');
}
const projects = (page) => part(page, /^Projects/);
const folders = (page) => part(page, 'Folders');
const onlyProject = async (page, name) => {
  await picker(page, 'Project').click();
  await page.getByRole('option', { name }).click();
};
const showItems = (page, name) => part(page, name);
async function projectForm(page, name, what) {
  await projects(page);
  await page.getByRole('button', { name: `Actions for ${name}` }).click();
  await page.getByRole('menuitem', { name: what === 'delete' ? 'Delete' : 'Rename' }).click();
  return page.getByRole('dialog').getByRole('textbox');
}
const folderBox = (page, title) => page.getByRole('textbox', { name: /Designated/i.test(title) ? 'Copy to' : 'Read from' });
const saveFolder = (page, title) => page.getByRole('button', { name: /Designated/i.test(title) ? 'Save the designated folder' : 'Save the knowledge folder' }).click();

// A promise somebody made, by the shape of Commitment.to_dict and what
// list_all adds to it.
const promise = (over = {}) => ({
  commitment_id: 'c1', session_id: 'demo0000', owner: 'Jane Roe', side: 'customer',
  description: 'Send the call volumes', quote: 'We will get you the call volumes.', timestamp_seconds: 61,
  due_date_iso: '2026-10-05', created_at: '2026-10-01T09:00:00', status: 'awaiting', resolved_at: '',
  resolved_note: '', is_overdue: true, session_display_name: 'Acme design workshop',
  session_started_at: '2026-10-01T09:00:00', session_client: 'Acme', session_project: 'Pilot', ...over,
});
/** Commitments, answered as the backend would: narrowed by what is asked. */
async function openCommitments(page, all) {
  const list = all.map((c) => ({ ...c }));
  const sent = [];
  const reply = (route, json) => route.fulfill({
    status: 200, json,
    headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
  });
  await page.route(`${API}/commitments**`, (route) => {
    const q = new URL(route.request().url()).searchParams;
    return reply(route, { commitments: list.filter((c) =>
      (!q.get('client') || c.session_client === q.get('client'))
      && (!q.get('side') || c.side === q.get('side'))
      && (!q.get('status') || (q.get('status') === 'active' ? 'awaiting' : q.get('status')) === c.status)) });
  });
  await page.route(`${API}/commitments/*`, (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback();
    const id = new URL(route.request().url()).pathname.split('/').at(-1);
    const c = list.find((x) => x.commitment_id === id);
    sent.push([id, route.request().postDataJSON().status]);
    Object.assign(c, { status: sent.at(-1)[1], is_overdue: false });
    return reply(route, c);
  });
  await open(page);
  await goTo(page, 'Commitments');
  return sent;
}
/** Every change sent to `path` is refused. */
const failCalls = (page, path) => page.route(`${API}${path}`, (route) => (
  route.request().method() === 'GET' ? route.fallback() : route.fulfill({
    status: 500, json: { detail: 'the folder is not there' },
    headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
  })));
const PROMISES = [
  promise(),
  promise({ commitment_id: 'c2', owner: 'Sam Doe', side: 'internal', description: 'Send the revised diagram', quote: '', due_date_iso: '2027-03-01', is_overdue: false, session_client: 'Globex', session_display_name: 'Globex weekly status', session_id: 'demo0001' }),
  promise({ commitment_id: 'c3', owner: 'John Roe', description: 'Share the holiday calendar', status: 'delivered', resolved_at: '2026-10-02T09:00:00', is_overdue: false }),
];

/** Follow-Ups, on a few meetings only. */
async function openFollowUps(page, notes = {}, speakers) {
  await changeReply(page, '/sessions', (all) => all.slice(0, 2).map((m) => ({
    ...m, action_items: notes[m.session_id] ?? m.action_items, speakers: speakers ?? m.speakers,
  })));
  const sent = await catchCalls(page, 'PATCH', '/sessions/*/item-status', { follow_ups: {}, decisions: {} });
  await open(page);
  await goTo(page, 'Follow-Ups');
  return sent;
}

// The way to each part of the lists of things to do.
const narrow = async (page, label, option) => {
  await mainPart(page).locator('button[aria-haspopup=listbox]').and(page.getByRole('button', { name: new RegExp(`^${label}`) })).click();
  await page.getByRole('option', { name: option }).first().click();
};
const showStatus = (page, name) => narrow(page, 'Status', name);
const showOwner = (page, name) => narrow(page, 'Owner', name);
const inPanel = (page) => page.locator('.panel-body');
const panelStatus = async (page, name) => {
  await inPanel(page).getByRole('button', { name: /^Status/ }).click();
  await page.getByRole('option', { name }).first().click();
};
async function tick(page, name) {
  await mainPart(page).getByRole('link', { name }).or(mainPart(page).getByRole('button', { name, exact: true })).first().click();
  await panelStatus(page, 'Done');
}
async function toMeeting(page, name) {
  await mainPart(page).getByText(name, { exact: true }).first().click();
  await page.getByRole('button', { name: 'Open meeting' }).click();
}

// Engagements, on the records of one client.
async function openEngagement(page, name = 'Acme') {
  await open(page);
  await goTo(page, 'Engagements');
  await narrow(page, 'Client', name);
  await visible(mainPart(page), /11 (sessions|meetings)|^11$/);
}
const pickProject = (page, name) => narrow(page, 'Project', name);
const engagementPart = part;

// Insights, on the demo meetings and with a promise that is late.
async function openInsights(page) {
  const asked = [];
  page.on('request', (r) => { if (/insights\/summary/.test(r.url())) asked.push(new URL(r.url()).searchParams); });
  await changeReply(page, '/insights/summary**', (r) => ({ ...r, open_loops: { ...r.open_loops,
    stale_commitments: [{
      commitment_id: 'c1', session_id: 'demo0000', owner: 'Jane Roe', side: 'customer', description: 'Send the call volumes',
      due_date_iso: '2026-10-05', is_overdue: true, session_display_name: 'Acme design workshop', session_client: 'Acme', session_started_at: '2026-10-01T09:00:00' }],
    counts: { ...r.open_loops.counts, stale_commitments: 1 } } }));
  await open(page);
  await goTo(page, 'Insights');
  await visible(mainPart(page), 'Umbrella');
  return asked;
}
const pickPeriod = (page, name) => narrow(page, 'Period', name);
const pickInsightsClient = (page, name) => narrow(page, 'Client', name);
const loops = part;
const openLoop = (page, name) => mainPart(page).getByText(name).filter({ visible: true }).first().click();

// Knowledge Base, with what a search by meaning finds and what is answered.
const FOUND = [
  { source: 'session', session_id: 'demo0000', display_name: 'Acme design workshop', started_at: '2026-10-01T09:00:00', client: 'Acme', project: 'Pilot', start_s: 61, end_s: 92, text: 'We can measure containment in the first two weeks.', similarity: 0.83 },
  { source: 'document', doc_name: 'Acme SOW.docx', doc_path: '/Users/you/Drive/Acme/Documents/Acme SOW.docx', client: 'Acme', text: 'Billing is the first queue in scope.', similarity: 0.52 },
];
const searchBox = (page) => mainPart(page).getByPlaceholder(/^Search/);
async function openKnowledge(page, query) {
  await open(page);
  await goTo(page, 'Knowledge Base');
  await searchBox(page).fill(query);
}
/** The answer as the backend streams it. Gives back what was asked. */
async function answers(page, events) {
  const asked = [];
  await page.route(`${API}/qa/stream`, (route) => {
    if (route.request().method() === 'POST') asked.push(route.request().postDataJSON());
    return route.fulfill({
      status: 200, contentType: 'text/event-stream',
      headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true', 'access-control-allow-headers': 'content-type,authorization' },
      body: events.map(([name, data]) => `${name ? `event: ${name}\n` : ''}data: ${JSON.stringify(data)}\n\n`).join(''),
    });
  });
  return asked;
}
const pickScope = (page, name) => narrow(page, 'Client', name);
const byMeaning = (page) => mainPart(page).getByRole('button', { name: /^(Semantic|Meaning)$/ }).click();
const inTranscripts = (page) => mainPart(page).getByRole('button', { name: 'Search inside transcripts' }).click();

/** What a brief comes back as. */
const BRIEF = {
  brief: '## Where we are\nBilling goes **first** [DOC: Acme SOW.docx].\n\n- Ask who approves the change window.',
  related_count: 8, document_count: 1,
  referenced_documents: [{ doc_name: 'Acme SOW.docx', doc_path: '/Users/you/Drive/Acme/Acme SOW.docx', chunk_count: 2 }],
};
async function openPrep(page, meetings = []) {
  await changeReply(page, '/calendar/upcoming*', () => meetings);
  await open(page);
  await goTo(page, 'Prep Brief');
}
const pickForBrief = (page, label, name) => narrow(page, label, name);
const subject = (page) => mainPart(page).getByRole('textbox', { name: 'Meeting' });
const writeBrief = (page) => mainPart(page).getByRole('button', { name: 'Write brief' }).click();

/** Today, which is only there when Settings says so. */
async function openToday(page) {
  await changeReply(page, '/settings', (s) => ({ ...s, today_view_enabled: true }));
  await open(page);
  await goTo(page, 'Today');
}
const tickToday = (page, title) => mainPart(page).getByRole('checkbox', { name: title }).click();

/** A machine with sound devices and a calendar, which this one is not. */
async function setUpRecord(page, { meetings = [invite()], probe = { ok: true } } = {}) {
  await changeReply(page, '/audio/devices*', () => ({
    input: [
      { index: 3, name: 'Desk microphone', default_samplerate: 48000 },
      { index: 5, name: 'Headset', default_samplerate: 16000 },
    ],
    output: [{ index: 7, name: 'Speakers', default_samplerate: 48000 }],
  }));
  await catchCalls(page, 'POST', '/audio/probe-mic*', {
    message: 'Opens as asked.', detail: null, device: 3, channels: 1, samplerate: 48000, ...probe,
  });
  await changeReply(page, '/calendar/upcoming*', () => meetings);
  await changeReply(page, '/calendar/meeting-detail*', () => ({
    attendees: meetings[0]?.attendees ?? [], body: 'Bring the export plan.',
    join_url: 'https://meet.example.com/abc',
  }));
}

/** A recording in progress, with what its panels ask for. */
async function setUpCall(page, { settings = {}, session = {} } = {}) {
  await changeReply(page, '/settings', (s) => ({
    ...s, live_transcription_enabled: true, live_copilot_enabled: true, ...settings,
  }));
  await changeReply(page, '/recording/status', recording({
    duration_s: 65, mic_level: 0.4, mic_state: 'flowing', system_level: 0, system_state: 'silent',
  }));
  const reply = (json) => (route) => (route.request().method() === 'GET'
    ? route.fulfill({
      status: 200, json,
      headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
    }) : route.fallback());
  await page.route(`${API}/recording/transcript/history`, reply({
    segments: [
      { id: 1, start: 2, end: 5, text: 'Can we go live in June?', speaker: 'them', speaker_label: 'Jane Roe' },
      { id: 2, start: 6, end: 9, text: 'Yes, after the pilot.', speaker: 'you' },
    ],
  }));
  await page.route(`${API}/recording/copilot/state`, reply(fixture('copilot-state.json')));
  await page.route(`${API}/recording/recap`, reply({}));
  await page.route(`${API}/recording/notes`, reply({ notes: '' }));
  await page.route(`${API}/recording/screenshot/dir`, reply({ dir: '/tmp/shots' }));
  await page.route(`${API}/sessions/live0001`, reply({
    session_id: 'live0001', display_name: 'Acme design review', client: 'Acme',
    project: 'Pilot', template: 'General', segments: [], speakers: {}, ...session,
  }));
}

function assert(ok, message) { if (!ok) throw new Error(message); }

/** Auto-record off for the first meeting, by its row. */
async function noAutoRecord(page) {
  await page.getByRole('button', { name: 'More for Acme design review' }).click();
  await page.getByRole('menuitem', { name: /Never auto-record/ }).click();
}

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

  async 'meeting: edits are kept while something else is shown, asked about, and saved alone'(page) {
    const saves = await catchCalls(page, 'PATCH', '/sessions/*', { ok: true });
    await openMeeting(page, 'Acme design workshop');
    await page.getByRole('tab', { name: 'Notes' }).click();
    await page.getByLabel('Your notes').fill('Legal needs it by Friday');
    await page.getByRole('tab', { name: 'Summary' }).click();
    await visible(page, /changes that are not saved/);
    let asked = 0;
    let answer = false;
    page.on('dialog', (d) => { asked += 1; return answer ? d.accept() : d.dismiss(); });
    await page.getByRole('link', { name: 'Globex weekly status' }).click();
    await goTo(page, 'Clients');
    assert(asked === 2, `asked ${asked} times before leaving`);
    await visible(page, /changes that are not saved/);
    await page.getByRole('tab', { name: 'Notes' }).click();
    assert(await page.getByLabel('Your notes').inputValue() === 'Legal needs it by Friday', 'the note was lost');
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await visible(page, 'Saved');
    assert(JSON.stringify(saves) === '[{"notes":"Legal needs it by Friday"}]', `sent ${JSON.stringify(saves)}`);
    await page.getByLabel('Your notes').fill('Something else');
    answer = true;
    await page.getByRole('link', { name: 'Globex weekly status' }).click();
    await page.getByRole('heading', { name: 'Globex weekly status' }).waitFor({ state: 'visible' });
    await page.getByRole('tab', { name: 'Notes' }).click();
    assert(await page.getByLabel('Your notes').inputValue() === '', 'one meeting shows the note of another');
  },

  async 'meeting: processing one that waits shows its transcript, and is not started twice'(page) {
    let finish;
    const runs = [];
    await page.route(`${API}/sessions/*/process`, async (route) => {
      if (route.request().method() !== 'POST') return route.fallback();
      runs.push(route.request().url());
      await new Promise((resolve) => { finish = resolve; });
      return route.fulfill({
        status: 200, json: { ok: true },
        headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
      });
    });
    await openMeeting(page, 'Umbrella migration planning');
    assert(await page.getByRole('tab', { name: 'Summary' }).getAttribute('aria-disabled') === 'true',
      'a summary that is not there can be opened');
    await page.getByRole('button', { name: 'Process', exact: true }).click();
    await page.getByRole('link', { name: 'Acme design workshop' }).click();
    await page.getByRole('heading', { name: 'Acme design workshop' }).waitFor({ state: 'visible' });
    await page.getByRole('link', { name: 'Umbrella migration planning' }).click();
    await page.getByRole('heading', { name: 'Umbrella migration planning' }).waitFor({ state: 'visible' });
    await visible(page, 'Working');
    await page.getByRole('button', { name: 'Process', exact: true }).click({ force: true });
    finish();
    await visible(page, 'Transcript and speakers are ready');
    assert(runs.length === 1, `processing was started ${runs.length} times`);
  },

  async 'meeting: why the audio is not there is said, and nothing can be started'(page) {
    let over = {};
    await page.route(`${API}/sessions/*`, async (route) => {
      if (route.request().method() !== 'GET') return route.fallback();
      const reply = await route.fetch();
      return route.fulfill({ response: reply, json: { ...await reply.json(), ...over } });
    });
    over = {
      finalize_status: 'finalizing', finalize_aec_requested: false,
      finalize_started_at: new Date(Date.now() - 5000).toISOString(),
    };
    await openMeeting(page, 'Acme design workshop');
    await visible(page, /Saving the audio.*few seconds/);
    assert(!await page.locator('audio').count(), 'a player is shown for audio that is not saved yet');
    assert(await page.getByRole('button', { name: 'Process again' }).getAttribute('aria-disabled') === 'true',
      'processing can be started before the audio is saved');
    over = { finalize_status: null, capture_warning: 'Only your microphone was captured.' };
    await visible(page, 'The recording is saved and ready to process', 9000);
    await visible(page, 'Only your microphone was captured.');
    await page.locator('audio').waitFor({ state: 'visible' });
  },

  async 'meeting: a speaker is renamed, and two are merged into one'(page) {
    const names = await catchCalls(page, 'PATCH', '/sessions/*/speakers/*', {
      ok: true, speaker: {}, profile_action: 'skipped', profile_skip_reason: 'Too little speech.',
    });
    const merges = await catchCalls(page, 'POST', '/sessions/*/speakers/merge', {
      ok: true, speaker: {}, speakers: {},
      merge: { into: 'SPEAKER_00', absorbed: ['SPEAKER_01'], segments_moved: 1, display_name: 'Jane Doe' },
    });
    await openMeeting(page, 'Acme design workshop');
    await page.getByText('Name them').click();
    await page.getByRole('button', { name: 'Rename SPEAKER_02' }).click();
    await page.getByLabel('New name for SPEAKER_02').fill('Sam Poe');
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Rename SPEAKER_02' }).click();
    await page.getByLabel('New name for SPEAKER_02').fill('Sam Poe');
    await page.keyboard.press('Enter');
    await visible(page, 'Too little speech.');
    assert(names.length === 1 && names[0].display_name === 'Sam Poe', `sent ${JSON.stringify(names)}`);
    await page.getByLabel('Select Jane Doe for merging').check();
    assert(await page.getByRole('button', { name: 'Merge into one person' }).isDisabled(), 'one can be merged alone');
    await page.getByLabel('Select John Roe for merging').check();
    await page.getByRole('button', { name: 'Merge into one person' }).click();
    await visible(page, 'Merged into Jane Doe');
    await page.getByLabel('Select John Roe for merging').waitFor({ state: 'detached' });
    assert(merges[0].speaker_ids.join() === 'SPEAKER_00,SPEAKER_01', `sent ${JSON.stringify(merges)}`);
  },

  async 'meeting: follow-up emails that are only links stay until opened, and are never called drafts'(page) {
    await catchCalls(page, 'POST', '/sessions/*/follow_up_drafts*', {
      ok: true, drafts_created: 0, state: 'ok', source: 'commitments', message: 'Nothing is in a mailbox yet.',
      owners: 1, addressed: 0, unaddressed: 1, unverified: 0, location: '', account: '', artifact: 'compose_link',
      compose_links: [{
        owner: 'Jane', display_name: 'Jane Doe', address: '', subject: 'Follow-up', body: 'Hello',
        url: 'https://example.com/compose', truncated: false, addressed: false,
      }],
    });
    await openMeeting(page, 'Acme design workshop');
    await page.getByRole('button', { name: 'Draft follow-up emails' }).click();
    await visible(page, '1 follow-up email ready to open, 1 needs a recipient');
    await visible(page, /opens with an empty To/);
    await page.getByRole('tab', { name: 'Summary' }).click();
    await page.getByRole('tab', { name: 'Overview' }).click();
    await visible(page, 'Nothing is in a mailbox yet.');
    await page.getByRole('link', { name: 'Globex weekly status' }).click();
    await page.getByRole('heading', { name: 'Globex weekly status' }).waitFor({ state: 'visible' });
    const emails = page.getByRole('heading', { name: 'Follow-up emails to open' });
    assert(!await emails.count(), 'one meeting shows the emails of another');
    await page.getByRole('link', { name: 'Acme design workshop' }).click();
    await emails.waitFor({ state: 'visible' });
  },

  async 'meeting: opened from a decision it shows that tab, and closing goes back to the decision'(page) {
    await open(page);
    await goTo(page, 'Decisions');
    await page.locator('table tbody a').first().click();
    await page.getByRole('button', { name: 'Open meeting' }).click();
    await page.getByRole('tab', { name: 'Decisions', selected: true }).waitFor({ state: 'visible' });
    await page.getByRole('button', { name: /close/i }).last().click();
    await visible(page, 'Alternatives considered');
  },

  async 'panel: what was asked for last is on top, also when it was open already'(page) {
    await open(page);
    await goTo(page, 'Decisions');
    const links = page.locator('table tbody a');
    await links.nth(0).click();
    await page.getByRole('button', { name: 'Open meeting' }).click();
    await page.getByRole('tab', { name: 'Decisions', selected: true }).waitFor({ state: 'visible' });
    await links.nth(0).click();
    await visible(page, 'Alternatives considered');
    await page.getByRole('button', { name: 'Open meeting' }).click();
    await page.getByRole('tab', { name: 'Decisions', selected: true }).waitFor({ state: 'visible' });
  },

  async 'panel: the keyboard goes in, Escape closes it, and goes back to the row'(page) {
    await open(page);
    await goTo(page, 'Sessions');
    const row = page.getByRole('link', { name: 'Acme design workshop' });
    await row.focus();
    await page.keyboard.press('Enter');
    const overview = page.getByRole('tab', { name: 'Overview' });
    await overview.waitFor({ state: 'visible' });
    await page.waitForTimeout(200);
    await page.keyboard.press('Escape');
    await overview.waitFor({ state: 'detached' });
    await page.waitForTimeout(200);
    assert(await row.evaluate((el) => el === document.activeElement), 'the keyboard is not back on the row');
  },

  async 'panel: Escape in an open list closes only the list'(page) {
    await openMeeting(page, 'Acme design workshop');
    await page.getByRole('combobox', { name: 'Client' }).last().click();
    await page.getByRole('listbox').waitFor({ state: 'visible' });
    await page.keyboard.press('Escape');
    await page.getByRole('listbox').waitFor({ state: 'hidden' });
    await page.getByRole('tab', { name: 'Overview' }).waitFor({ state: 'visible' });
  },

  async 'meeting: a result that comes after it was closed shows when it is opened again'(page) {
    let finish;
    let done = false;
    await page.route(`${API}/sessions/*/process`, async (route) => {
      if (route.request().method() !== 'POST') return route.fallback();
      await new Promise((resolve) => { finish = resolve; });
      done = true;
      return route.fulfill({
        status: 200, json: { ok: true },
        headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
      });
    });
    await page.route(`${API}/sessions/*`, async (route) => {
      if (route.request().method() !== 'GET') return route.fallback();
      const reply = await route.fetch();
      const json = await reply.json();
      if (done && json.display_name === 'Umbrella migration planning') {
        json.segments = [{ speaker_id: 'SPEAKER_00', start: 0, end: 4, text: 'It came through.' }];
      }
      return route.fulfill({ response: reply, json });
    });
    await openMeeting(page, 'Umbrella migration planning');
    await page.getByRole('button', { name: 'Process', exact: true }).click();
    await page.getByRole('link', { name: 'Acme design workshop' }).click();
    await page.getByRole('heading', { name: 'Acme design workshop' }).waitFor({ state: 'visible' });
    await page.getByRole('link', { name: 'Umbrella migration planning' }).click();
    await visible(page, 'Working');
    finish();
    await page.getByRole('tab', { name: 'Transcript (1)' }).click();
    await visible(page, 'It came through.');
  },

  async 'meeting: one that is being recorded is saved and refreshed when it stops'(page) {
    let id = '';
    let live = true;
    await page.route(`${API}/sessions/*`, async (route) => {
      if (route.request().method() !== 'GET') return route.fallback();
      const reply = await route.fetch();
      const json = await reply.json();
      if (json.display_name === 'Acme design workshop') id = json.session_id;
      return route.fulfill({
        response: reply, json: live ? json : { ...json, finalize_status: 'finalizing' },
      });
    });
    await changeReply(page, '/recording/status', (s) =>
      (live && id ? recording({ session_id: id })(s) : { ...s, is_recording: false }));
    await openMeeting(page, 'Acme design workshop');
    await visible(page, /still being recorded/);
    live = false;
    await visible(page, /Saving the audio/, 6000);
  },

  async 'meeting: a new name given in the list shows in its panel'(page) {
    let name = 'Acme design workshop';
    const rename = (m) => (m.display_name === 'Acme design workshop' ? { ...m, display_name: name } : m);
    await changeReply(page, '/sessions', (all) => all.map(rename));
    await changeReply(page, '/sessions/*', rename);
    await page.route(`${API}/sessions/*`, (route) => {
      if (route.request().method() !== 'PATCH') return route.fallback();
      name = route.request().postDataJSON().display_name;
      return route.fulfill({
        status: 200, json: { ok: true },
        headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
      });
    });
    await openMeeting(page, 'Acme design workshop');
    await page.getByRole('button', { name: 'Actions for Acme design workshop' }).click();
    await page.getByRole('menuitem', { name: 'Rename' }).click();
    await page.getByRole('dialog').getByLabel('Meeting name').fill('Acme design review');
    await page.keyboard.press('Enter');
    await page.getByRole('heading', { name: 'Acme design review' }).waitFor({ state: 'visible' });
  },

  async 'sessions: a meeting is renamed and deleted from its row'(page) {
    const names = await catchCalls(page, 'PATCH', '/sessions/*', { ok: true });
    const gone = await catchCalls(page, 'DELETE', '/sessions/*', { ok: true });
    let asked = '';
    page.on('dialog', (d) => { asked = d.message(); return d.accept(); });
    await openMeeting(page, 'Acme design workshop');
    const menu = page.getByRole('button', { name: 'Actions for Acme design workshop' });
    await menu.click();
    await page.getByRole('menuitem', { name: 'Rename' }).click();
    const box = page.getByRole('dialog').getByLabel('Meeting name');
    await box.fill('Acme design review');
    await page.keyboard.press('Enter');
    await visible(page, 'Renamed');
    assert(names[0]?.display_name === 'Acme design review', `sent ${JSON.stringify(names)}`);
    await menu.click();
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    await visible(page, 'Meeting deleted');
    assert(/Acme design workshop/.test(asked) && gone.length === 1, 'deleted without asking');
    await page.getByRole('tab', { name: 'Overview' }).waitFor({ state: 'detached' });
  },

  async 'sessions: a meeting with a problem says so, and can be found'(page) {
    const ONE_SIDED = 'Other participants were not recorded — system audio never started. Only your '
      + 'microphone was captured, so the transcript, summary and action items cover your side of the conversation only.';
    await changeReply(page, '/sessions', (all) => all.map((s) => ({
      ...s,
      ...(s.display_name === 'Hooli executive readout'
        ? { capture_warning: ONE_SIDED } : {}),
      // Measured, and of no consequence.
      ...(s.display_name === 'Acme design workshop'
        ? { sync_warning: 'Sync integrity: mic and system-audio tracks drifted ~2s apart.' } : {}),
      ...(s.display_name === 'Initech discovery call' ? { has_summary: false } : {}),
    })));
    await open(page);
    await goTo(page, 'Sessions');
    await visible(page, 'Other people not recorded');
    await visible(page, 'No summary');
    assert(!await page.getByText(/Only your microphone|drifted/).count(), 'the whole warning is in the list');
    await page.getByRole('button', { name: /every meeting/i }).click();
    await page.getByRole('option', { name: 'With a problem' }).click();
    await visible(page, '(2/64)');
    await changeReply(page, '/sessions/demo*', (m) => ({ ...m, capture_warning: ONE_SIDED }));
    await page.getByRole('link', { name: 'Hooli executive readout' }).first().click();
    await visible(page, ONE_SIDED);
  },

  async 'tables: what there is no room for stands under the name'(page) {
    await page.setViewportSize({ width: 960, height: 640 });
    await open(page);
    await goTo(page, 'Sessions');
    const row = page.locator('tbody tr').filter({ hasText: 'Acme design workshop' }).first();
    await row.getByRole('button', { name: /^Actions for/ }).waitFor({ state: 'visible' });
    assert(!await page.getByRole('columnheader', { name: 'Client' }).count(), 'the client has a column still');
    assert(/Acme/.test((await row.getByRole('rowheader').innerText()).replace('Acme design workshop', '')), 'the client is nowhere');
    // Its arrow is gone, so the order is in the preferences.
    const first = () => page.locator('tbody tr').first().innerText();
    const before = await first();
    await page.getByRole('button', { name: 'Preferences' }).click();
    await page.getByRole('dialog').getByRole('button', { name: /Date, descending/ }).click();
    await page.getByRole('option', { name: 'Date, ascending' }).click();
    await page.getByRole('button', { name: 'Confirm' }).click();
    await page.waitForFunction((was) => document.querySelector('tbody tr').innerText !== was, before);
    await page.locator('th').getByText('Progress', { exact: true }).filter({ visible: true }).first().click();
    await page.locator('th[aria-sort=ascending]').filter({ hasText: 'Progress' }).first().waitFor({ state: 'attached' });
    await page.setViewportSize({ width: 1600, height: 900 });
    await page.getByRole('columnheader', { name: 'Client' }).first().waitFor({ state: 'visible' });
  },

  async 'sessions: a meeting in two folders is no lost one'(page) {
    await changeReply(page, '/sessions/diagnostics', (d) => ({ ...d, total: d.total + 10, copies: 10 }));
    await open(page);
    await goTo(page, 'Sessions');
    await visible(page, /74 files in 1 folder, 64 shown, 10 are copies/);
    assert(!await page.getByRole('button', { name: 'Copy details' }).count(), 'copies raise an alarm');
  },

  async 'sessions: the folders are explained when the list is short'(page) {
    await changeReply(page, '/sessions/diagnostics', (d) => ({ ...d, total: d.total + 10, skipped: 10 }));
    await open(page);
    await goTo(page, 'Sessions');
    await visible(page, /74 files in 1 folder, 64 shown/);
    const box = await seen(page, /74 files in 1 folder, 64 shown/).boundingBox();
    assert(box.y + box.height <= page.viewportSize().height, 'the explanation is off the screen');
  },

  async 'sessions: importing sends each file and keeps what failed'(page) {
    const sent = [];
    await page.route(`${API}/sessions/import`, (route) => {
      if (route.request().method() !== 'POST') return route.fallback();
      const body = route.request().postDataJSON();
      sent.push(body);
      const headers = { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' };
      return body.file_path
        ? route.fulfill({ status: 200, headers, json: { ok: true, session_id: 'new1', notes: [] } })
        : route.fulfill({ status: 400, headers, json: { detail: 'That transcript is empty.' } });
    });
    await catchCalls(page, 'POST', '/clients/**', { ok: true });
    await catchCalls(page, 'PUT', '/clients/**', { ok: true });
    await open(page);
    await goTo(page, 'Sessions');
    await page.getByRole('button', { name: 'Import', exact: true }).click();
    const path = page.getByLabel('File path');
    for (const file of ['/tmp/Weekly sync.mp4', '/tmp/Weekly sync.vtt', '/tmp/Alone.vtt', '/tmp/notes.exe']) {
      await path.fill(file);
      await path.press('Enter');
    }
    await visible(page, "Can't import notes.exe");
    await page.getByRole('dialog').getByLabel('Client').fill('Zorg');
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Import 2 meetings' }).click();
    await visible(page, /That transcript is empty/);
    assert(sent.length === 2 && sent[0].transcript_path === '/tmp/Weekly sync.vtt' && sent[0].client === 'Zorg',
      `sent ${JSON.stringify(sent)}`);
    await page.getByRole('button', { name: 'Import', exact: true }).last().waitFor({ state: 'visible' });
    assert(await page.getByRole('dialog').getByLabel('Meeting name').count() === 1, 'what failed was not kept');
  },

  async 'record: a meeting from the calendar fills the form, and Start sends it all'(page) {
    await setUpRecord(page);
    const starts = await catchCalls(page, 'POST', '/recording/start', { session_id: 'live0001' });
    await open(page);
    await page.getByRole('button', { name: 'Use Acme design review' }).click();
    const name = page.getByLabel('Meeting name');
    await page.waitForFunction((el) => el.value.startsWith('Acme design review - '), await name.elementHandle());
    await page.getByLabel('Client', { exact: true }).fill('Acme');
    await page.getByLabel('Project', { exact: true }).fill('Pilot');
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Start recording' }).click();
    await visible(page, 'Recording started');
    const [sent] = starts;
    assert(sent.meeting_name.startsWith('Acme design review - ')
      && sent.client === 'Acme' && sent.project === 'Pilot' && sent.template === 'General'
      && sent.organizer === 'Roe, Jane [EMEA]' && sent.attendees.length === 2
      && sent.scheduled_end_iso && sent.mic_device_index === 3 && sent.output_device_index === 7
      && sent.conference_room_mode === false, JSON.stringify(sent));
  },

  async 'record: conference room mode records the microphone alone, and is remembered'(page) {
    await setUpRecord(page);
    const starts = await catchCalls(page, 'POST', '/recording/start', { session_id: 'live0001' });
    await open(page);
    await page.getByRole('switch', { name: 'Conference room mode' })
      .or(page.getByLabel('Conference room mode', { exact: true })).first().click({ force: true });
    await page.reload();
    await page.getByRole('button', { name: 'Start recording' }).click();
    await visible(page, 'Recording started');
    assert(starts[0].conference_room_mode === true && starts[0].output_device_index === null,
      JSON.stringify(starts[0]));
  },

  async 'record: a microphone that does not open is said before a meeting is lost'(page) {
    await setUpRecord(page, { probe: { ok: false, message: 'The driver refused the microphone.' } });
    await open(page);
    await visible(page, 'Not ready to record');
    await visible(page, /The driver refused the microphone/);
  },

  async 'record: only a changed field is saved to the recording'(page) {
    await setUpRecord(page);
    await setUpCall(page);
    const saves = await catchCalls(page, 'PATCH', '/sessions/live0001', { ok: true });
    await open(page);
    const name = page.getByLabel('Meeting name').first();
    await page.waitForFunction((el) => el.value === 'Acme design review', await name.elementHandle());
    await page.waitForTimeout(900);
    assert(!saves.length, `nothing was changed, and ${JSON.stringify(saves)} was saved`);
    await name.fill('Acme design review, part 2');
    await page.waitForTimeout(1200);
    assert(saves.length === 1 && JSON.stringify(saves[0]) === '{"display_name":"Acme design review, part 2"}',
      JSON.stringify(saves));
  },

  async 'record: after a recording the form is empty for the next one'(page) {
    await setUpRecord(page);
    await setUpCall(page);
    let live = true;
    await changeReply(page, '/recording/status', (s) =>
      (live ? recording({ duration_s: 65 })(s) : { ...s, is_recording: false }));
    await open(page);
    await page.waitForFunction((el) => el.value === 'Acme design review',
      await page.getByLabel('Meeting name').first().elementHandle());
    live = false;
    await page.getByRole('button', { name: 'Start recording' }).waitFor({ state: 'visible' });
    assert(await page.getByLabel('Meeting name').inputValue() === ''
      && await page.getByLabel('Client', { exact: true }).inputValue() === '',
    'the last meeting is still in the form');
  },

  async 'record: a meeting is taken off auto-record'(page) {
    await setUpRecord(page);
    const added = await catchCalls(page, 'POST', '/auto-record/blocklist',
      { subjects: ['Acme design review'], patterns: [] });
    await open(page);
    await noAutoRecord(page);
    await visible(page, "Won't auto-record this meeting anymore");
    await visible(page, /auto-record off/i);
    assert(added[0].subject === 'Acme design review', JSON.stringify(added));
  },

  async 'record: what the invite says is there to read, with its link'(page) {
    await setUpRecord(page);
    await open(page);
    await page.getByText('Acme design review').first().click();
    await visible(page, 'Bring the export plan.');
    await visible(page, 'Roe, Jane [EMEA]');
    await visible(page, 'sam.poe@example.org');
    await page.getByText('Join meeting').first().waitFor({ state: 'visible' });
  },

  async 'record: during a call the transcript and the Co-Pilot are both in view'(page) {
    await setUpRecord(page);
    await setUpCall(page);
    await open(page);
    await visible(page, 'Can we go live in June?');
    await visible(page, 'Jane Roe');
    await visible(page, 'Questions to ask');
    await visible(page, /silent/i);
  },

  async 'record: a suggestion is ticked off, and a question is answered'(page) {
    await setUpRecord(page);
    await setUpCall(page);
    const marks = await catchCalls(page, 'POST', '/recording/copilot/items/*', { ok: true });
    const asks = await catchCalls(page, 'POST', '/recording/copilot/ask', { question: 'q', answer: 'a', asked_at: '' });
    await open(page);
    await visible(page, 'Questions to ask');
    await page.getByRole('button', { name: /^(asked|done)\b/i }).first().click();
    await page.waitForTimeout(300);
    assert(marks.length === 1 && marks[0].status === 'done', JSON.stringify(marks));
    await page.getByRole('textbox', { name: 'Ask the Co-Pilot about this call' }).fill('When do they go live?');
    await page.keyboard.press('Enter');
    await page.waitForTimeout(300);
    assert(asks.length === 1 && asks[0].question === 'When do they go live?', JSON.stringify(asks));
  },

  async 'record: a recap is made and shown'(page) {
    await setUpRecord(page);
    await setUpCall(page);
    await catchCalls(page, 'POST', '/recording/recap', {
      recap: '## Agreed\n- Go live in June', as_of_s: 65, lines: 2, generated_at: '',
    });
    await open(page);
    await page.getByRole('button', { name: 'Recap', exact: true }).click();
    await visible(page, 'Recap as of 1:05');
    await visible(page, 'Go live in June');
  },

  async 'record: call notes are saved as they are typed'(page) {
    await setUpRecord(page);
    await setUpCall(page);
    const saves = await catchCalls(page, 'PUT', '/recording/notes', { notes: 'Legal signs off' });
    await open(page);
    await page.getByRole('button', { name: /call notes/i }).first().click();
    await page.getByRole('textbox', { name: /call notes/i })
      .or(page.locator('[aria-label="Call notes"] textarea')).first().fill('Legal signs off');
    await page.waitForTimeout(1000);
    assert(saves.length === 1 && saves[0].notes === 'Legal signs off' && saves[0].base === '',
      JSON.stringify(saves));
  },

  async 'record: words from this call are found'(page) {
    await setUpRecord(page);
    await setUpCall(page);
    await page.route(`${API}/recording/transcript/stream*`, (route) => route.fulfill({
      status: 200, contentType: 'text/event-stream',
      headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
      body: 'data: {"id":3,"start":12,"end":15,"text":"The cutover is on a Sunday.","speaker":"them"}\n\n',
    }));
    await open(page);
    await visible(page, 'The cutover is on a Sunday.');
    await page.getByPlaceholder(/phrase/i).fill('cutover');
    await page.keyboard.press('Enter');
    await visible(page, /1 match/);
  },

  async 'record: a brief names its sources, and a meeting in it opens and comes back'(page) {
    await setUpRecord(page);
    const [past] = await (await page.request.get(`${API}/sessions`)).json();
    const asks = await catchCalls(page, 'POST', '/prep-brief/from-meeting', {
      markdown: `## Hot topics\n- Export is open [${past.session_id}], see [DOC: Acme SOW.docx]. [Owner] signs`,
      referenced_sessions: [{ session_id: past.session_id, display_name: 'The kickoff', started_at: past.started_at }],
      referenced_documents: [{ doc_name: 'Acme SOW.docx', doc_path: '/x/Acme SOW.docx', chunk_count: 2, similarity: 0.8 }],
      related_count: 1, identified_client: '', identified_project: '', last_meeting_at: null,
    });
    await open(page);
    await page.getByRole('button', { name: 'More for Acme design review' }).click();
    await page.getByRole('menuitem', { name: 'Write a brief' }).click();
    await visible(page, 'Hot topics');
    await visible(page, /\[Owner\] signs/);
    await visible(page, 'Acme SOW.docx, 2 excerpts');
    assert(asks.length === 1 && asks[0].body === 'Bring the export plan.', JSON.stringify(asks));
    await page.getByRole('link', { name: 'The kickoff' }).click();
    await page.getByRole('tab', { name: 'Overview' }).waitFor({ state: 'visible' });
    await page.keyboard.press('Escape');
    await visible(page, 'Hot topics');
    await page.getByRole('button', { name: 'Use for recording' }).click();
    assert((await page.getByLabel('Meeting name').inputValue()).startsWith('Acme design review - '), 'the form is empty');
  },

  async 'record: what was typed last is saved before a stop, and the meeting can be opened'(page) {
    await setUpRecord(page);
    await setUpCall(page);
    let live = true;
    const order = [];
    await changeReply(page, '/recording/status', (s) =>
      (live ? recording({ duration_s: 65 })(s) : { ...s, is_recording: false }));
    for (const [method, path] of [['PATCH', '/sessions/live0001'], ['POST', '/recording/stop']]) {
      await page.route(`${API}${path}`, (route) => {
        if (route.request().method() !== method) return route.fallback();
        order.push([method, route.request().postData()]);
        if (method === 'POST') live = false;
        return route.fulfill({
          status: 200, json: { session_id: 'live0001' },
          headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
        });
      });
    }
    await open(page);
    const name = page.getByLabel('Meeting name').first();
    await page.waitForFunction((el) => el.value === 'Acme design review', await name.elementHandle());
    await name.fill('Acme sign-off');
    await page.getByRole('main').getByRole('button', { name: 'Stop', exact: true }).click();
    await visible(page, 'Recorded: Acme sign-off');
    assert(order[0]?.[0] === 'PATCH' && order[1]?.[0] === 'POST', JSON.stringify(order));
    await page.getByRole('button', { name: 'Open meeting' }).waitFor({ state: 'visible' });
  },

  async 'record: notes typed as a recording ends go to that meeting and no other'(page) {
    await setUpRecord(page);
    await setUpCall(page);
    let now = 'live0001';
    await changeReply(page, '/recording/status', (s) =>
      (now ? recording({ session_id: now })(s) : { ...s, is_recording: false }));
    const headers = { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' };
    const sent = [];
    let over = false;
    // Over in the backend first. The screen hears of it at its next poll.
    await page.route(`${API}/recording/notes`, (route) => {
      if (route.request().method() !== 'PUT') return route.fallback();
      sent.push(['PUT', route.request().postDataJSON()]);
      return over ? route.fulfill({ status: 409, headers, json: { detail: 'Not recording' } })
        : route.fulfill({ status: 200, headers, json: { notes: route.request().postDataJSON().notes } });
    });
    await page.route(`${API}/sessions/live0001`, (route) => {
      if (route.request().method() !== 'PATCH') return route.fallback();
      sent.push(['PATCH', route.request().postDataJSON()]);
      return route.fulfill({ status: 200, headers, json: { ok: true } });
    });
    await open(page);
    await page.getByRole('button', { name: 'Call notes' }).click();
    over = true;
    // Typed without a click: opening the notes is enough.
    await page.waitForTimeout(400);
    await page.keyboard.type('Legal signs off');
    await page.waitForTimeout(900);
    now = null;
    await page.getByRole('button', { name: 'Start recording' }).waitFor({ state: 'visible' });
    await page.waitForTimeout(500);
    const kept = sent.filter(([m, b]) => m === 'PATCH' && b.notes);
    assert(kept.length === 1 && kept[0][1].notes === 'Legal signs off', JSON.stringify(sent));
    sent.length = 0;
    over = false;
    now = 'live0002';
    await page.getByRole('button', { name: 'Call notes' }).click();
    await page.waitForTimeout(500);
    await page.keyboard.press('Escape');
    await page.waitForTimeout(500);
    assert(!sent.some(([m]) => m === 'PUT'), `the next meeting got ${JSON.stringify(sent)}`);
  },

  async 'record: stopping an answer stops it and asks nothing again'(page) {
    await setUpRecord(page);
    await setUpCall(page);
    let asked = 0;
    await page.route(`${API}/qa/**`, (route) => { asked += 1; /* never answers */ });
    await open(page);
    await page.getByText('Ask about this call', { exact: true }).click();
    await page.getByPlaceholder(/what was said/).fill('Who signs off?');
    await page.keyboard.press('Enter');
    const form = page.locator('form').filter({ has: page.getByPlaceholder(/what was said/) });
    await form.getByRole('button', { name: 'Stop' }).click();
    await form.getByRole('button', { name: 'Ask', exact: true }).waitFor({ state: 'visible' });
    await page.waitForTimeout(300);
    assert(asked === 1, `it was asked ${asked} times`);
  },

  async 'record: a second click on Stop is not a second stop'(page) {
    await setUpRecord(page);
    await setUpCall(page);
    await page.route(`${API}/sessions/live0001`, (route) => {
      if (route.request().method() !== 'PATCH') return route.fallback();
      return undefined; // Slow to save.
    });
    const stops = await catchCalls(page, 'POST', '/recording/stop', { session_id: 'live0001' });
    await open(page);
    const name = page.getByLabel('Meeting name').first();
    await page.waitForFunction((el) => el.value === 'Acme design review', await name.elementHandle());
    await name.fill('Acme sign-off');
    const stop = page.getByRole('main').getByRole('button', { name: /^Stop/ });
    await stop.click();
    await stop.click({ force: true });
    await page.waitForTimeout(3500);
    assert(stops.length === 1, `stop was sent ${stops.length} times`);
  },

  async 'record: a brief that failed can be tried again, and the meeting still used'(page) {
    await setUpRecord(page);
    let tries = 0;
    await page.route(`${API}/prep-brief/from-meeting`, (route) => {
      tries += 1;
      return route.fulfill({
        status: tries === 1 ? 500 : 200,
        headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
        json: tries === 1 ? { detail: 'The model is busy.' } : {
          markdown: '## Hot topics', referenced_sessions: [], related_count: 0,
          identified_client: '', identified_project: '', last_meeting_at: null,
        },
      });
    });
    await open(page);
    await page.getByRole('button', { name: 'More for Acme design review' }).click();
    await page.getByRole('menuitem', { name: 'Write a brief' }).click();
    await visible(page, /The brief was not written/);
    await page.getByRole('button', { name: 'Use for recording' }).waitFor({ state: 'visible', timeout: 3000 });
    await page.getByRole('button', { name: 'Try again' }).click();
    await visible(page, 'Hot topics');
  },

  async 'record: no live transcript shows for those who have it off'(page) {
    await setUpRecord(page);
    await setUpCall(page, { settings: { live_transcription_enabled: false } });
    let go;
    const wait = new Promise((done) => { go = done; });
    await page.route(`${API}/settings`, async (route) => { await wait; return route.fallback(); });
    await open(page);
    await visible(page, 'Look something up');
    await page.waitForTimeout(500);
    const flashed = await page.getByRole('heading', { name: 'Live transcript' }).count();
    go();
    assert(!flashed, 'it was there before Settings answered');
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
    await page.getByRole('button', { name: 'Import', exact: true }).click();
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
    await page.getByRole('button', { name: 'Call notes' }).click();
    await page.getByRole('group', { name: 'Call notes' }).waitFor({ state: 'visible' });
    const box = await page.locator('#top-bar').getByRole('button', { name: 'Stop recording' }).boundingBox();
    const hit = await page.evaluate(([x, y]) =>
      !!document.elementFromPoint(x, y)?.closest('#top-bar'), [box.x + box.width / 2, box.y + box.height / 2]);
    assert(hit, 'the notes cover the Stop button');
  },

  async 'follow-ups: what is open shows, and is ticked off'(page) {
    const sent = await openFollowUps(page, {
      demo0000: '- [ ] **Jane Doe**: Send the export (due: Friday)\n- [x] **John Roe**: Confirm the numbers', demo0001: '',
    });
    await visible(mainPart(page), /^Send the export$/);
    assert(!(await mainPart(page).getByText('Confirm the numbers').filter({ visible: true }).count()), 'what is done shows as open');
    await visible(page, /1 open|\(1\)|\(1\/2\)/);
    await tick(page, 'Send the export');
    await mainPart(page).getByRole('row', { name: /Send the export/ }).waitFor({ state: 'hidden' });
    const hash = createHash('sha1').update('jane doe|send the export').digest('hex');
    same(sent, [{ type: 'follow_up', item_hash: hash, done: true }], 'sent');
    await showStatus(page, 'Done');
    await visible(mainPart(page), /^Confirm the numbers$/);
    await visible(mainPart(page), /^Send the export$/);
  },

  async 'follow-ups: one with two owners is found under each'(page) {
    await openFollowUps(page, { demo0000: '- [ ] **Richard Poe / Jane Doe**: Book the review\n- [ ] **John Roe**: Confirm the numbers', demo0001: '' });
    await showOwner(page, /Jane Doe/);
    await visible(mainPart(page), /^Book the review$/);
    await mainPart(page).getByText('Confirm the numbers').first().waitFor({ state: 'hidden' });
  },

  async 'follow-ups: a speaker given a name later owns what the tag owned'(page) {
    await openFollowUps(page, { demo0000: '- [ ] **SPEAKER_03**: Book the review', demo0001: '' }, { SPEAKER_03: 'Jane Noh' });
    await visible(mainPart(page), 'Jane Noh');
  },

  async 'follow-ups: names of one person are put together'(page) {
    let groups = [{ group_id: 'g1', suggested_canonical: 'Jane Doe', members: [
      { key: 'jane doe', display: 'Jane Doe', count: 5 }, { key: 'jane d', display: 'Jane D', count: 1 }, { key: 'janet doe', display: 'Janet Doe', count: 1 }] }];
    await changeReply(page, '/owners/suggestions', () => ({ groups }));
    await changeReply(page, '/owners/aliases', () => ({ aliases: [{ id: 'a1', canonical: 'Sam', members: ['sam poe', 'samuel'] }] }));
    const merged = await catchCalls(page, 'POST', '/owners/aliases', { id: 'a2', canonical: 'Jane', members: [] });
    const changed = await catchCalls(page, 'PATCH', '/owners/aliases/a1', {});
    const rejected = await catchCalls(page, 'POST', '/owners/suggestions/reject', { ok: true });
    await openFollowUps(page);
    await page.getByRole('button', { name: /Manage owners|Group names/ }).click();
    const dialog = page.getByRole('dialog').last();
    await visible(dialog, /Janet Doe/);
    await dialog.getByText(/^Janet Doe/).first().click();
    await dialog.getByRole('button', { name: /^Merge$/ }).click();
    await visible(page, /Merged into|now one person/);
    same(merged, [{ canonical: 'Jane Doe', members: ['jane doe', 'jane d'] }], 'merged');
    await dialog.getByRole('button', { name: /split .*(out|off)|remove samuel/i }).last().click();
    for (let i = 0; i < 40 && !changed.length; i++) await page.waitForTimeout(100);
    same(changed, [{ remove_members: ['samuel'] }], 'split off');
    await dialog.getByRole('button', { name: /not the same person/i }).click();
    for (let i = 0; i < 40 && rejected.length < 2; i++) await page.waitForTimeout(100);
    same(rejected, [{ a: 'jane doe', b: 'jane d' }, { a: 'jane doe', b: 'janet doe' }], 'turned down');
    groups = [];
  },

  async 'follow-ups: names are put together by hand, and a group renamed'(page) {
    let aliases = [{ id: 'a1', canonical: 'Sam', members: ['sam poe', 'samuel'] }];
    await changeReply(page, '/owners/aliases', () => ({ aliases }));
    await openFollowUps(page, {
      demo0000: '- [ ] **J. Doe**: Book the review\n- [ ] **Jane Doe**: Send the export\n- [ ] **Jane Doe**: Call them\n- [ ] **Samuel**: Wait', demo0001: '',
    });
    const made = await catchCalls(page, 'POST', '/owners/aliases', { id: 'a2' });
    const changed = await catchCalls(page, 'PATCH', '/owners/aliases/a1', {});
    await page.getByRole('button', { name: 'Manage owners' }).click();
    const dialog = page.getByRole('dialog').last();
    await dialog.getByRole('textbox', { name: 'Shown as' }).fill('Samuel Poe');
    await dialog.getByRole('button', { name: 'Rename Sam' }).click();
    for (let i = 0; i < 40 && !changed.length; i++) await page.waitForTimeout(100);
    same(changed, [{ canonical: 'Samuel Poe' }], 'renamed');
    await dialog.getByRole('button', { name: /^Names/ }).click();
    assert(!(await page.getByRole('option', { name: /samuel/i }).count()), 'one of a group is offered');
    await page.getByRole('option', { name: /J\. Doe/ }).click();
    await page.getByRole('option', { name: /Jane Doe/ }).click();
    await page.keyboard.press('Escape');
    aliases = [...aliases, { id: 'a2', canonical: 'Jane Doe', members: ['jane doe', 'j. doe'] }];
    await dialog.getByRole('button', { name: 'Merge these' }).click();
    await visible(page, /Merged into "Jane Doe"/);
    same(made, [{ canonical: 'Jane Doe', members: ['jane doe', 'j. doe'] }], 'made');
    await dialog.getByRole('button', { name: 'Close', exact: true }).last().click();
    await showOwner(page, /Jane Doe/);
    await visible(mainPart(page), 'Book the review');
    await visible(mainPart(page), 'Call them');
    await mainPart(page).getByText('Wait', { exact: true }).waitFor({ state: 'hidden' });
  },

  async 'follow-ups: one that is not saved is open again, and says so'(page) {
    await openFollowUps(page, { demo0000: '- [ ] **Jane Doe**: Send the export', demo0001: '' });
    await failCalls(page, '**/item-status');
    await tick(page, 'Send the export');
    await visible(page, /It was not saved/);
    await mainPart(page).getByRole('row', { name: /Send the export/ }).waitFor({ state: 'visible' });
  },

  async 'follow-ups: one leads to the actions of its meeting'(page) {
    await openFollowUps(page, { demo0000: '- [ ] **Jane Doe**: Send the export', demo0001: '' });
    await toMeeting(page, 'Send the export', /^Acme design workshop$/);
    await page.getByRole('tab', { name: 'Actions', selected: true }).waitFor({ state: 'visible' });
  },

  async 'commitments: a refresh that fails is said'(page) {
    await openCommitments(page, PROMISES);
    await visible(mainPart(page), /Send the revised diagram/);
    await page.route(`${API}/commitments*`, (route) => route.fulfill({ status: 500, json: { detail: 'the folder is not there' }, headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' } }));
    await mainPart(page).getByRole('button', { name: 'Refresh' }).click();
    await visible(mainPart(page), /the folder is not there/);
    await visible(mainPart(page), /Send the revised diagram/);
  },

  async 'commitments: what is still awaited shows, with what was said'(page) {
    await openCommitments(page, PROMISES);
    await visible(mainPart(page), /Send the call volumes/);
    await visible(mainPart(page), /overdue/i);
    assert(!(await mainPart(page).getByText(/holiday calendar/).count()), 'a delivered one shows');
    await mainPart(page).getByText(/Send the call volumes/).first().click();
    await visible(page, /We will get you the call volumes/);
    await page.getByRole('button', { name: 'Open meeting' }).click();
    await page.getByRole('tab', { name: 'Overview' }).waitFor({ state: 'visible' });
  },

  async 'commitments: one is delivered, and can be taken back'(page) {
    const sent = await openCommitments(page, PROMISES);
    await mainPart(page).getByText(/Send the call volumes/).first().click();
    await panelStatus(page, 'Delivered');
    await visible(mainPart(page), /Send the revised diagram/);
    await showStatus(page, 'Delivered');
    await mainPart(page).getByText(/holiday calendar/).first().click();
    await panelStatus(page, 'Awaiting');
    for (let i = 0; i < 40 && sent.length < 2; i++) await page.waitForTimeout(100);
    same(sent, [['c1', 'delivered'], ['c3', 'awaiting']], 'sent');
  },

  async 'commitments: one that is not saved stays as it was, and says so'(page) {
    await openCommitments(page, PROMISES);
    await failCalls(page, '/commitments/c1');
    await mainPart(page).getByText(/Send the call volumes/).first().click();
    await panelStatus(page, 'Delivered');
    await visible(page, /The status was not saved/);
    await mainPart(page).getByRole('row', { name: /Send the call volumes/ }).waitFor({ state: 'visible' });
  },

  async 'commitments: the day it is due is the day that was said'(page) {
    await openCommitments(page, PROMISES);
    await visible(mainPart(page), '10/5/2026');
  },

  async 'commitments: only the customer, only one client'(page) {
    await openCommitments(page, PROMISES);
    await visible(mainPart(page), /Send the revised diagram/);
    await narrow(page, 'Side', /^Customer/);
    await mainPart(page).getByText(/Send the revised diagram/).first().waitFor({ state: 'hidden' });
    await narrow(page, 'Side', /^Internal/);
    await visible(mainPart(page), /Send the revised diagram/);
    await narrow(page, 'Client', 'Globex');
    await visible(mainPart(page), /Send the revised diagram/);
  },

  async 'commitments: with none yet it says where they come from'(page) {
    await openCommitments(page, []);
    await visible(mainPart(page), /No commitments yet/);
  },

  async 'commitments: a list that cannot be read says so'(page) {
    await page.route(`${API}/commitments**`, (route) => route.fulfill({
      status: 500, json: { detail: 'the folder is not there' },
      headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
    }));
    await open(page);
    await goTo(page, 'Commitments');
    await visible(page, /the folder is not there/);
  },

  async 'engagements: what every meeting of a client said is one register'(page) {
    await openEngagement(page);
    await engagementPart(page, /^Requirements/);
    await visible(mainPart(page), 'Single sign-on before go-live.');
    await visible(mainPart(page), /open/i);
    await engagementPart(page, /^Decisions/);
    await visible(mainPart(page), 'Start with the billing queue');
    await engagementPart(page, /^Action items/);
    await visible(mainPart(page), 'Send the call flow export');
    await visible(mainPart(page), /Jane Doe/);
    await engagementPart(page, /^Open questions/);
    await visible(mainPart(page), 'Who approves the change window?');
    await visible(mainPart(page), /from notes|notes/i);
  },

  async 'engagements: a record leads to the meetings it was raised in'(page) {
    await openEngagement(page);
    await engagementPart(page, /^Defects \(1 open\)/);
    await visible(mainPart(page), 'Retest');
    await mainPart(page).getByText('Callers hear silence after the menu').click();
    await visible(inPanel(page), 'In scope');
    await visible(inPanel(page), 'Raised in 11 meetings');
    await inPanel(page).getByText('Acme design workshop').first().click();
    await page.getByRole('tab', { name: 'Overview' }).waitFor({ state: 'visible' });
  },

  async 'engagements: details that are not saved stay in the window'(page) {
    await openEngagement(page);
    await failCalls(page, '/engagements/Acme/overlay');
    await page.getByRole('button', { name: 'Add details' }).click();
    await page.getByLabel('Notes').fill('They want it before summer.');
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await visible(page, /the folder is not there/);
    assert(await page.getByLabel('Notes').inputValue() === 'They want it before summer.', 'what was typed is gone');
  },

  async 'engagements: only one project'(page) {
    const asked = [];
    page.on('request', (r) => { if (/\/register/.test(r.url())) asked.push(new URL(r.url()).search); });
    await openEngagement(page);
    await pickProject(page, 'Pilot');
    for (let i = 0; i < 40 && asked.length < 2; i++) await page.waitForTimeout(100);
    same(asked, ['', '?project=Pilot'], 'asked');
    await engagementPart(page, /^Requirements/);
    await visible(mainPart(page), 'Single sign-on before go-live.');
  },

  async 'engagements: details are written down and kept'(page) {
    await openEngagement(page);
    const kept = { status: 'at-risk', exec_sponsor: 'Jane Doe, CTO', next_milestone: '', notes: 'They want it before summer.', updated_at: '2026-12-01T09:00:00' };
    const sent = await catchCalls(page, 'PUT', '/engagements/Acme/overlay', { ok: true, overlay: kept });
    await page.getByRole('button', { name: /Add details|Edit/ }).first().click();
    await page.getByLabel('Executive sponsor').fill('Jane Doe, CTO');
    await page.getByLabel('Notes').fill('They want it before summer.');
    await page.getByRole('dialog').getByRole('button', { name: /^Status/ }).click();
    await page.getByRole('option', { name: /at.risk/i }).click();
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await visible(mainPart(page), /^at.risk$/i);
    await visible(mainPart(page), 'They want it before summer.');
    same(sent, [{ project: '', status: 'at-risk', exec_sponsor: 'Jane Doe, CTO', next_milestone: '', notes: 'They want it before summer.' }], 'sent');
  },

  async 'engagements: the workbook says where it went, or what was wrong'(page) {
    let reply = { ok: true, path: '/Users/you/Drive/Acme/Acme - Engagement Register.xlsx', warning: null };
    await openEngagement(page);
    await page.route(`${API}/engagements/Acme/export**`, (route) => route.fulfill({
      status: 200, json: reply, headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
    }));
    await page.getByRole('button', { name: 'Export to Excel' }).click();
    await visible(page, /Acme - Engagement Register\.xlsx/);
    reply = { ...reply, warning: 'The workbook is open in Excel, so a copy was written.' };
    // It lies over the button until it is closed or goes.
    await page.getByRole('button', { name: /dismiss|close/i }).filter({ visible: true }).last().click();
    await page.getByRole('button', { name: 'Export to Excel' }).click();
    await visible(page, /open in Excel/);
  },

  async 'engagements: a register that cannot be read says so'(page) {
    await page.route(`${API}/engagements/*/register**`, (route) => route.fulfill({
      status: 500, json: { detail: 'a meeting is damaged' },
      headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
    }));
    await openEngagement(page).catch(() => {});
    await visible(page, /a meeting is damaged/);
  },

  async 'insights: where the time went'(page) {
    const asked = await openInsights(page);
    await visible(mainPart(page), /9h 36m|9 h 36/);
    await part(page, 'By template');
    await visible(mainPart(page), 'General');
    assert(!!asked[0].get('since') && !asked[0].get('client'), `asked ${asked[0]}`);
    await pickInsightsClient(page, 'Acme');
    await visible(mainPart(page), 'Pilot');
    assert(asked.at(-1).get('client') === 'Acme', `asked ${asked.at(-1)}`);
    await pickPeriod(page, 'All time');
    for (let i = 0; i < 40 && asked.length < 3; i++) await page.waitForTimeout(100);
    assert(!asked.at(-1).get('since') && asked.at(-1).get('client') === 'Acme', `asked ${asked.at(-1)}`);
  },

  async 'insights: a topic leads to the meetings that name it'(page) {
    await openInsights(page);
    await mainPart(page).getByText(/^Reporting/).filter({ visible: true }).first().click();
    const list = inPanel(page);
    await list.getByRole('heading', { name: /\(\d+\)/ }).waitFor({ state: 'visible' });
    await list.getByText(/^(Acme|Globex|Hooli|Initech|Northwind|Umbrella) \w+/).first().click();
    await page.getByRole('tab', { name: 'Overview' }).waitFor({ state: 'visible' });
  },

  async 'insights: what waits too long leads to its meeting'(page) {
    await openInsights(page);
    await loops(page, /^Commitments/);
    await visible(mainPart(page), /overdue/i);
    await openLoop(page, 'Send the call volumes');
    await page.getByRole('tab', { name: 'Actions', selected: true }).waitFor({ state: 'visible' });
  },

  async 'insights: an old decision leads to its meeting'(page) {
    await openInsights(page);
    await loops(page, /^Decisions/);
    await openLoop(page, /^Start with the \w+ billing queue$/);
    await inPanel(page).getByRole('tab', { name: 'Decisions', selected: true }).waitFor({ state: 'visible' });
  },

  async 'insights: when they cannot be read it says so'(page) {
    await page.route(`${API}/insights/summary**`, (route) => route.fulfill({
      status: 500, json: { detail: 'a meeting is damaged' },
      headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
    }));
    await open(page);
    await goTo(page, 'Insights');
    await visible(page, /a meeting is damaged/);
  },

  async 'knowledge: words are found while they are typed, and lead to the meeting'(page) {
    const asked = await answers(page, []);
    await openKnowledge(page, 'which queue goes first in the BILLING plan?');
    await visible(mainPart(page), /No matches|Nothing/);
    await searchBox(page).fill('BILLING queue');
    await visible(mainPart(page), /billing queue goes first/);
    await mainPart(page).getByText('Acme design workshop').first().click();
    await page.getByRole('tab', { name: 'Overview' }).waitFor({ state: 'visible' });
    same(asked, [], 'asked without being told to');
  },

  async 'knowledge: transcripts are searched when that is asked for'(page) {
    await openKnowledge(page, 'measure containment');
    await visible(mainPart(page), /No matches|Nothing/);
    await inTranscripts(page);
    await visible(mainPart(page), /we can measure containment/i);
    await visible(mainPart(page), 'Transcript');
  },

  async 'knowledge: only one client'(page) {
    await openKnowledge(page, 'billing queue');
    await visible(mainPart(page), 'Globex weekly status');
    await pickScope(page, 'Acme');
    await mainPart(page).getByText('Globex weekly status').first().waitFor({ state: 'hidden' });
    await visible(mainPart(page), 'Acme design workshop');
  },

  async 'knowledge: by meaning, in meetings and documents'(page) {
    const sent = await catchCalls(page, 'POST', '/search/semantic', { query: '', results: FOUND });
    await openKnowledge(page, 'how long until we know');
    await byMeaning(page);
    await visible(mainPart(page), /83%/);
    await visible(mainPart(page), 'Acme SOW.docx');
    await visible(mainPart(page), /Drive\/Acme\/Documents/);
    same(sent.at(-1).query, 'how long until we know', 'asked');
    await mainPart(page).getByText('Acme design workshop').first().click();
    await page.getByRole('tab', { name: 'Overview' }).waitFor({ state: 'visible' });
  },

  async 'knowledge: a search that fails says so, and can be tried again'(page) {
    await failCalls(page, '/search/semantic');
    await openKnowledge(page, 'how long until we know');
    await byMeaning(page);
    await visible(page, /the folder is not there/);
    await catchCalls(page, 'POST', '/search/semantic', { query: '', results: FOUND });
    await page.getByRole('button', { name: 'Try again' }).click();
    await visible(mainPart(page), 'Acme SOW.docx');
  },

  async 'knowledge: a question is answered, with the meetings it is from'(page) {
    const asked = await answers(page, [
      ['sources', FOUND], ['', { text: 'After **two weeks** ' }], ['', { text: '[demo0000 @ 01:01]. Billing is first [DOC: Acme SOW.docx].' }], ['done', {}],
    ]);
    await openKnowledge(page, 'how long until we know?');
    await mainPart(page).getByRole('button', { name: 'Answer', exact: true }).click();
    await visible(mainPart(page), /two weeks/);
    await visible(mainPart(page), 'Acme SOW.docx, a document');
    same(asked.length, 1, 'asked');
    same(asked[0].query, 'how long until we know?', 'asked');
    await mainPart(page).getByRole('link', { name: 'Acme design workshop, 01:01' }).or(mainPart(page).getByRole('button', { name: 'Acme design workshop, 01:01' })).first().click();
    await page.getByRole('tab', { name: 'Overview' }).waitFor({ state: 'visible' });
  },

  async 'knowledge: the keyboard keeps its place, and a failure is read out'(page) {
    await answers(page, [['sources', []], ['error', { error: 'the service is busy' }]]);
    await openKnowledge(page, 'how long until we know?');
    await mainPart(page).getByRole('button', { name: 'Answer', exact: true }).focus();
    await page.keyboard.press('Enter');
    await page.getByRole('alert').filter({ hasText: 'the service is busy' }).waitFor({ state: 'visible' });
    same(await page.evaluate(() => document.activeElement?.textContent), 'Answer', 'the focus is on');
  },

  async 'knowledge: other words start on the first page'(page) {
    await openKnowledge(page, 'billing');
    await mainPart(page).getByRole('button', { name: /^(Page )?3( of|$)/ }).first().click();
    await visible(mainPart(page), /./);
    await searchBox(page).fill('queue');
    await visible(mainPart(page), 'Acme design workshop');
  },

  async 'knowledge: an answer that fails says why'(page) {
    await answers(page, [['sources', []], ['error', { error: 'the service is busy' }]]);
    await openKnowledge(page, 'how long until we know?');
    await mainPart(page).getByRole('button', { name: 'Answer', exact: true }).click();
    await visible(mainPart(page), /the service is busy/);
  },

  async 'prep: a meeting from the calendar is known from the last time'(page) {
    const sent = await catchCalls(page, 'POST', '/prep-brief', BRIEF);
    await openPrep(page, [invite({ subject: 'Acme design workshop' })]);
    await pickForBrief(page, 'From your calendar', /Acme design workshop/);
    same(await subject(page).inputValue(), 'Acme design workshop', 'the subject');
    await mainPart(page).getByRole('textbox', { name: 'Anything to add?' }).fill('Their CFO joined.');
    await writeBrief(page);
    await visible(mainPart(page), /Billing goes/);
    await visible(mainPart(page), /2 excerpts/);
    same(sent, [{ subject: 'Acme design workshop', client: 'Acme', project: 'Pilot', user_context: 'Their CFO joined.' }], 'sent');
  },

  async 'prep: the client says which meetings are read'(page) {
    const sent = await catchCalls(page, 'POST', '/prep-brief', BRIEF);
    await openPrep(page);
    await pickForBrief(page, 'Client', 'Globex');
    await visible(mainPart(page), 'Globex weekly status');
    assert(!(await mainPart(page).getByText('Acme design workshop').count()), 'a meeting of another client shows');
    await pickForBrief(page, 'Project', 'Phase 1');
    // The other client has no such project.
    await pickForBrief(page, 'Client', 'Acme');
    await visible(mainPart(page), 'Acme design workshop');
    await subject(page).fill('Steering call');
    await writeBrief(page);
    await visible(mainPart(page), /Billing goes/);
    same([sent[0].client, sent[0].project], ['Acme', ''], 'read');
  },

  async 'prep: a project can do without its client'(page) {
    const sent = await catchCalls(page, 'POST', '/prep-brief', BRIEF);
    await openPrep(page);
    await pickForBrief(page, 'Project', 'Phase 1');
    await visible(mainPart(page), 'Globex weekly status');
    await subject(page).fill('Steering call');
    await writeBrief(page);
    await visible(mainPart(page), /Billing goes/);
    same([sent[0].client, sent[0].project], ['', 'Phase 1'], 'read');
  },

  async 'prep: a brief that is not written says why, and nothing typed is lost'(page) {
    await failCalls(page, '/prep-brief');
    await openPrep(page);
    await subject(page).fill('Steering call');
    await writeBrief(page);
    await visible(page, /the folder is not there/);
    same(await subject(page).inputValue(), 'Steering call', 'the subject');
  },

  async 'today: the whole briefing shows'(page) {
    await openToday(page);
    for (const said of ['Send Acme the call flow export', /design workshop is tomorrow/, 'Confirm the test numbers', /Jane Roe/, 'Bring the queue list.', /cancelled/i, 'No break between 1 PM and 4 PM.', 'Initech renewed for a year', 'Signed on Monday.']) {
      await visible(mainPart(page), said);
    }
  },

  async 'today: what is answered is ticked, and stays so'(page) {
    await openToday(page);
    await tickToday(page, 'Approve the change window');
    await visible(mainPart(page), /1 done|Done/);
    await page.reload();
    await goTo(page, 'Today');
    await visible(mainPart(page), /1 done|Done/);
    // As it was, for the checks after this one.
    await tickToday(page, 'Approve the change window');
    await visible(mainPart(page), /^2 open/);
  },

  async 'today: a tick that is not saved comes off again'(page) {
    // Another check ticks one for real at the same time.
    await changeReply(page, '/briefing/today', (b) => ({
      ...b, needs_response: b.needs_response.map((a) => ({ ...a, done_at: null })),
    }));
    await openToday(page);
    await visible(mainPart(page), /2 open/);
    await page.route(`${API}/briefing/*/actions/*`, (route) => (route.request().method() === 'OPTIONS'
      ? route.fallback() : route.fulfill({ status: 500, json: { detail: 'the folder is not there' }, headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' } })));
    await tickToday(page, 'Confirm the test numbers');
    await visible(page, /not saved|Couldn't update/);
    await visible(mainPart(page), /2 open/);
  },

  async 'today: with no briefing yet, one can be pasted'(page) {
    let briefing = null;
    await changeReply(page, '/briefing/today', (b) => { briefing = b; return {}; });
    await openToday(page);
    await mainPart(page).getByRole('button', { name: 'Import briefing' }).click();
    const sent = await catchCalls(page, 'POST', '/briefing/import', briefing);
    await page.getByRole('dialog').getByRole('textbox').fill('My day, as text');
    await page.getByRole('dialog').getByRole('button', { name: /import/i }).click();
    await visible(mainPart(page), 'Send Acme the call flow export');
    same(sent.map((b) => b.text), ['My day, as text'], 'sent');
  },

  async 'today: a press beside the import does not lose the text'(page) {
    await changeReply(page, '/briefing/today', () => ({}));
    await openToday(page);
    await mainPart(page).getByRole('button', { name: 'Import briefing' }).click();
    const box = page.getByRole('dialog').getByRole('textbox');
    await box.fill('My day, as text');
    await page.mouse.click(20, 500);
    await page.waitForTimeout(300);
    same(await box.inputValue(), 'My day, as text', 'the text');
  },

  async 'today: one that cannot be read is not said to be missing'(page) {
    let broken = true;
    await page.route(`${API}/briefing/today`, (route) => (broken
      ? route.fulfill({ status: 503, json: { detail: 'locked' }, headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' } })
      : route.fallback()));
    await openToday(page);
    await visible(mainPart(page), /still saved/);
    assert(!(await page.getByRole('button', { name: 'Import briefing' }).count()), 'an import is offered');
    broken = false;
    await visible(mainPart(page), 'Send Acme the call flow export');
  },

  async 'today: a recording that runs is a click away'(page) {
    await changeReply(page, '/recording/status', recording({ auto_record_subject: 'Acme design workshop' }));
    await openToday(page);
    await visible(mainPart(page), /Recording/);
    await mainPart(page).getByRole('button', { name: /Record/ }).or(mainPart(page).getByRole('link', { name: /Record/ })).first().click();
    await visible(mainPart(page), /Stop/);
  },

  async 'clients: two spellings are one client, and one without meetings is there too'(page) {
    await changeReply(page, '/sessions', (all) => all.map((m, i) =>
      (m.client === 'Acme' ? { ...m, client: i ? 'ACME ' : 'Acme' } : m)));
    await openClients(page, { zorg: client({ display_name: 'Zorg' }) });
    await visible(mainPart(page), /^Zorg$/);
    const names = await mainPart(page).getByText(/^acme ?$/i).filter({ visible: true }).allInnerTexts();
    assert(names.filter((n) => n !== 'Acme').length === 0, `it reads ${names}`);
    await seen(mainPart(page), /^Acme$/).click();
    await visible(mainPart(page), /11 meetings/);
  },

  async 'clients: a list that cannot be read is not shown as no clients'(page) {
    let broken = true;
    await changeReply(page, '/sessions', () => []);
    // Without a meeting the app takes itself for new, and shows the tour.
    await changeReply(page, '/settings', (r) => ({ ...r, is_configured: true }));
    await page.route(`${API}/clients/config`, (route) => (broken
      ? route.fulfill({ status: 503, json: { detail: 'still downloading' }, headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' } })
      : route.fulfill({ status: 200, json: { zorg: client({ display_name: 'Zorg' }) }, headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' } })));
    await open(page);
    await goTo(page, 'Clients');
    await visible(page, /clients (couldn.t|could not) be (read|loaded)|couldn.t (load|read) your clients/i);
    assert(!(await page.getByText(/^No clients yet/).filter({ visible: true }).count()), 'it says there are none');
    broken = false;
    await visible(mainPart(page), /^Zorg$/);
  },

  async 'clients: it says when clients may be missing from the list'(page) {
    await page.route(`${API}/clients/config`, (route) => route.fulfill({
      status: 503, json: { detail: 'still downloading' },
      headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
    }));
    await open(page);
    await goTo(page, 'Clients');
    await visible(mainPart(page), /^Acme$/);
    await visible(page, /may be (incomplete|missing)/i);
  },

  async 'clients: a new client is saved, then given meetings'(page) {
    await openClients(page);
    const saved = await catchCalls(page, 'PUT', '/clients/config/Zorg', { ok: true, export_folder: '', knowledge_folder: '' });
    const tagged = await catchCalls(page, 'POST', '/tags/apply', { updated: 1 });
    await page.getByRole('button', { name: /new client/i }).click();
    await page.getByRole('dialog').getByRole('textbox').fill('Zorg');
    await page.keyboard.press('Enter');
    await page.getByRole('dialog').getByText(/meetings to .*Zorg/i).first().waitFor({ state: 'visible' });
    // Nothing about folders: a client that is there already keeps its own.
    same(saved, [{}], 'saved');
    await pick(page, /Acme design workshop/);
    await inDialog(page, /^(Apply Tag|Tag 1 meeting)$/);
    await visible(page, /Tagged 1 meetings? to Zorg|Moved 1 meeting to Zorg|1 meeting tagged/);
    same(tagged, [{ session_ids: ['demo0000'], client: 'Zorg' }], 'tagged');
  },

  async 'clients: tagging leaves out what the client already has'(page) {
    await openClient(page, 'Acme');
    await page.getByRole('button', { name: /^Tag meetings$/i }).first().click();
    const dialog = page.getByRole('dialog').last();
    await dialog.getByText('Globex weekly status').first().waitFor({ state: 'visible' });
    assert(!(await dialog.getByText(/^Acme /).count()), 'its own meetings are offered');
    await dialog.getByPlaceholder(/meeting/i).fill('hooli');
    await dialog.getByText('Globex weekly status').first().waitFor({ state: 'hidden' });
    await visible(dialog, /^Hooli /);
  },

  async 'clients: suggested meetings come with the sure ones picked'(page) {
    await openClient(page, 'Acme');
    const asked = await catchCalls(page, 'POST', '/clients/suggest-tagging', { suggestions: [
      { session_id: 'demo0001', display_name: 'Globex weekly status', started_at: '2026-10-01T09:00:00', confidence: 0.9, reason: 'Names the Acme pilot' },
      { session_id: 'demo0002', display_name: 'Initech discovery call', started_at: '2026-10-01T09:00:00', confidence: 0.6, reason: 'Same people' },
    ] });
    const tagged = await catchCalls(page, 'POST', '/tags/apply', { updated: 1 });
    await page.getByRole('button', { name: /AI suggest|Suggest (with AI|meetings)/i }).click();
    await visible(page, 'Names the Acme pilot');
    await visible(page, '60%');
    await inDialog(page, /^(Apply to 1|Tag 1 meeting)$/);
    await visible(page, /Tagged 1 meetings? to Acme/);
    same(asked, [{ client: 'Acme', project: '' }], 'asked');
    same(tagged, [{ session_ids: ['demo0001'], client: 'Acme' }], 'tagged');
  },

  async 'clients: renaming says when it is a merge'(page) {
    await openClient(page, 'Acme');
    const calls = await catchCalls(page, 'POST', '/clients/Acme/rename', {
      ok: true, merged: true, sessions_retagged: 11, documents_rekeyed: 2, noop: false,
    });
    const name = await clientForm(page, 'rename');
    await name.fill('acme');
    await visible(page, /^Rename$/);
    assert(!(await page.getByRole('button', { name: 'Merge', exact: true }).count()), 'other letters look like a merge');
    await name.fill('globex');
    await visible(page, /already exists/);
    await page.getByRole('button', { name: 'Merge', exact: true }).click();
    await visible(page, /Merged .*11 meetings.*2 documents/);
    same(calls, [{ new_name: 'Globex' }], 'sent');
  },

  async 'clients: deleting one says that meetings stay, and can take its name off them'(page) {
    await openClient(page, 'Acme');
    const urls = [];
    await page.route(`${API}/clients/Acme?*`, (route) => {
      urls.push([route.request().method(), new URL(route.request().url()).search]);
      return route.fulfill({
        status: 200, json: { ok: true, sessions_untagged: 11, recordings_deleted: 0 },
        headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
      });
    });
    await clientForm(page, 'delete');
    await visible(page, /recordings are never deleted|No recording is deleted/i);
    await page.getByRole('checkbox', { name: /remove this client.s name|take .*name off/i }).click();
    await page.getByRole('button', { name: 'Delete', exact: true }).last().click();
    await visible(page, /Deleted Acme.*11 meetings/);
    same(urls, [['DELETE', '?untag_sessions=true']], 'asked');
  },

  async 'clients: a new project is given meetings of its client'(page) {
    await openClient(page, 'Acme');
    const tagged = await catchCalls(page, 'POST', '/tags/apply', { updated: 1 });
    await projects(page);
    await page.getByRole('button', { name: /new project/i }).click();
    await page.getByRole('dialog').getByRole('textbox').fill('Rollout');
    await page.keyboard.press('Enter');
    const dialog = page.getByRole('dialog').last();
    await visible(dialog, /^Acme design workshop/);
    assert(!(await dialog.getByText(/^Globex /).count()), 'meetings of others are offered');
    await pick(page, /Acme design workshop/);
    await inDialog(page, /^(Apply Tag|Tag 1 meeting)$/);
    await visible(page, /Tagged 1 meetings? to (Acme \/ )?Rollout/);
    same(tagged, [{ session_ids: ['demo0000'], client: 'Acme', project: 'Rollout' }], 'tagged');
  },

  async 'clients: a project is renamed and deleted'(page) {
    await openClient(page, 'Acme');
    const renamed = await catchCalls(page, 'POST', '/clients/Acme/projects/rename', { ok: true, sessions_retagged: 11 });
    const deleted = await catchCalls(page, 'DELETE', '/clients/Acme/projects/*', { ok: true, sessions_retagged: 11, recordings_deleted: 0 });
    const name = await projectForm(page, 'Pilot', 'rename');
    await name.fill('Phase 9');
    await page.keyboard.press('Enter');
    await visible(page, /Renamed .*Phase 9.*11 meetings/);
    same(renamed, [{ old_name: 'Pilot', new_name: 'Phase 9' }], 'renamed');
    await openClient(page, 'Acme');
    await projectForm(page, 'Pilot', 'delete');
    await visible(page, /only a label/);
    await page.getByRole('button', { name: 'Delete', exact: true }).last().click();
    await visible(page, /Deleted .*Pilot.*11 meetings/);
    assert(deleted.length === 1, `deleted ${deleted.length} times`);
  },

  async 'clients: one project at a time'(page) {
    await changeReply(page, '/sessions', (all) => all.map((m) =>
      (m.session_id === 'demo0000' ? { ...m, project: 'Rollout' } : m)));
    await openClient(page, 'Acme');
    await onlyProject(page, 'Rollout');
    await visible(mainPart(page), /^Acme design workshop/);
    await mainPart(page).getByText(/^Acme (security review|weekly status)/).first().waitFor({ state: 'hidden' });
  },

  async 'clients: open actions and decisions lead to their meeting'(page) {
    await openClient(page, 'Acme');
    await showItems(page, /Open actions/i);
    await visible(mainPart(page), /Send the call flow export/);
    await showItems(page, /Decisions/);
    await visible(mainPart(page), /Start with the Acme billing queue/);
    await mainPart(page).getByText(/^Acme design workshop/).filter({ visible: true }).first().click();
    await page.getByRole('tab', { name: 'Overview' }).waitFor({ state: 'visible' });
  },

  async 'clients: an action ticked off in Follow-Ups is no longer open'(page) {
    const done = createHash('sha1').update('jane doe|send the call flow export').digest('hex');
    await changeReply(page, '/item-status', () => ({ sessions: {
      demo0000: { follow_ups: { [done]: { done: true, updated_at: '2026-10-01T09:00:00' } }, decisions: {} },
    } }));
    await openClient(page, 'Acme');
    await page.getByRole('tab', { name: 'Open actions (32)' }).waitFor({ state: 'visible' });
  },

  async 'clients: a meeting opens from its client'(page) {
    await openClient(page, 'Acme');
    await seen(mainPart(page), /^Acme design workshop/).click();
    await page.getByRole('tab', { name: 'Overview' }).waitFor({ state: 'visible' });
  },

  async 'clients: the designated folder is set, and says what is not copied yet'(page) {
    await changeReply(page, '/clients/Acme/export-status', (r) => ({
      ...r, folder: '/shared/acme', folder_present: true, mirrored: 9, exportable: 11,
    }));
    const synced = await catchCalls(page, 'POST', '/clients/Acme/reconcile', { queued: 2 });
    const saved = await catchCalls(page, 'PUT', '/clients/config/Acme', { ok: true, export_folder: '/shared/new', knowledge_folder: '' });
    await openClient(page, 'Acme', { acme: client({ display_name: 'Acme', export_folder: '/shared/acme' }) });
    await folders(page);
    await visible(page, /9 of 11 meetings/);
    await page.getByRole('button', { name: /Sync now|Copy (now|the rest)/ }).click();
    await visible(page, /2 meetings/);
    await folderBox(page, /Designated Folder/i).fill('/shared/new');
    await saveFolder(page, /Designated Folder/i);
    await visible(page, /Designated folder (set|saved)/i);
    same([synced.length, saved], [1, [{ export_folder: '/shared/new' }]], 'sent');
  },

  async 'clients: a folder that is read late is shown, and not taken away by Save'(page) {
    let broken = true;
    await page.route(`${API}/clients/config`, (route) => (broken
      ? route.fulfill({ status: 500, json: { detail: 'locked' }, headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' } })
      : route.fulfill({ status: 200, json: { acme: client({ export_folder: '/Users/you/Acme', knowledge_folder: '/Users/you/Docs' }) }, headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' } })));
    await open(page);
    await goTo(page, 'Clients');
    await seen(mainPart(page), /^Acme$/).click();
    await part(page, 'Folders');
    await visible(mainPart(page), 'Copy to');
    broken = false;
    await page.getByRole('button', { name: 'Sync now' }).waitFor({ state: 'visible' });
    same([await page.getByRole('textbox', { name: 'Copy to' }).inputValue(), await page.getByRole('textbox', { name: 'Read from' }).inputValue()],
      ['/Users/you/Acme', '/Users/you/Docs'], 'the folders');
    assert(await page.getByRole('button', { name: 'Save the designated folder' }).isDisabled(), 'there is something to save');
  },

  async 'clients: a new one that is there already is opened, as it is spelled'(page) {
    await openClients(page);
    const added = await catchCalls(page, 'PUT', '/clients/config/*', { ok: true, export_folder: '', knowledge_folder: '' });
    await page.getByRole('button', { name: /new client/i }).click();
    await page.getByRole('dialog').getByRole('textbox').fill('acme');
    await visible(page.getByRole('dialog'), /Acme already exists/);
    await inDialog(page, 'Open');
    await page.getByRole('heading', { name: 'Acme', exact: true }).first().waitFor({ state: 'visible' });
    same(added, [], 'saved');
  },

  async 'clients: a knowledge folder is indexed once set, and says what it left out'(page) {
    const saved = await catchCalls(page, 'PUT', '/clients/config/Acme', { ok: true, export_folder: '/shared/acme', knowledge_folder: '/shared/acme' });
    const indexed = await catchCalls(page, 'POST', '/clients/Acme/knowledge/reindex', {
      indexed: 3, unchanged: 1, removed_stale: 0, total_chunks: 20, skipped: [
        { file: '/shared/acme/a.docx', reason: 'python-docx not installed', expected: false },
        { file: '/shared/acme/b.docx', reason: 'python-docx not installed', expected: false },
        { file: '/shared/acme/photo.png', reason: 'not a text document', expected: true },
      ],
    });
    await openClient(page, 'Acme', { acme: client({ display_name: 'Acme', export_folder: '/shared/acme' }) });
    await folders(page);
    await page.getByText(/same as (the )?designated folder/i).first().click();
    assert(await folderBox(page, /Knowledge Folder/i).inputValue() === '/shared/acme', 'the folder was not filled in');
    await saveFolder(page, /Knowledge Folder/i);
    await visible(page, /Indexed 3 documents/);
    await visible(page, /3 files (skipped|left out)/);
    await visible(page, /python-docx not installed/);
    assert(!(await page.getByText('/shared/acme/b.docx').filter({ visible: true }).count()), 'every file is listed');
    await page.getByText(/(Show|See) all 3 files/).click();
    await visible(page, '/shared/acme/b.docx');
    same([saved, indexed.length], [[{ knowledge_folder: '/shared/acme' }], 1], 'sent');
  },

  async 'clients: it says when documents are there but not searchable'(page) {
    await changeReply(page, '/clients/Acme/knowledge', (r) => ({
      ...r, knowledge_folder: '/shared/k', folder_present: true, files_indexable: 36, unindexed_documents: 36,
    }));
    await openClient(page, 'Acme', { acme: client({ display_name: 'Acme', knowledge_folder: '/shared/k' }) });
    await folders(page);
    await visible(page, /36 documents.*(none indexed|none of them)/);
  },

  async 'clients: a folder that is not reachable is said'(page) {
    await openClient(page, 'Acme', { acme: client({ display_name: 'Acme', export_folder: '/gone', knowledge_folder: '/gone' }) });
    await folders(page);
    await visible(page, /not reachable/i);
    assert(await page.getByRole('button', { name: /Sync now|Copy (now|the rest)/ }).isDisabled(), 'it can be synced');
  },

  async 'settings: a tab opens at its top'(page) {
    await open(page);
    await goTo(page, 'Settings');
    const y = () => page.evaluate(() => window.scrollY);
    await visible(page, 'HuggingFace token');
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

  async 'settings: what was changed on every tab is saved together'(page) {
    const saves = await openSettings(page, null);
    await page.getByPlaceholder('hf_...').fill('hf_made_up');
    await settingsTab(page, 'Templates & Integrations');
    await box(page, 'Your email address (optional)').fill('user@example.com');
    await choose(page, 'Calendar source', 'Chrome extension only');
    await visible(page, /Never contacts Outlook/);
    await settingsTab(page, 'Recording & Co-Pilot');
    await flip(page, 'Live transcription during recording');
    await box(page, 'Auto-screenshot during recording').fill('3');
    await settingsTab(page, 'Data & Diagnostics');
    await box(page, 'Processed audio (days)').fill('21');
    const sent = await saveSettings(page, saves);
    await visible(page, /Settings saved/);
    same([sent.hf_token, sent.email_to, sent.calendar_source, sent.live_transcription_enabled,
      sent.auto_screenshot_interval_minutes, sent.retention_processed_days],
    ['hf_made_up', 'user@example.com', 'extension', false, 3, 21], 'sent');
    await settingsTab(page, 'Setup');
    assert(await page.getByPlaceholder('hf_...').inputValue() === 'hf_made_up', 'the token was lost');
  },

  async 'settings: picking a provider sets its address and a model, and shows its key'(page) {
    const saves = await openSettings(page, null);
    await page.getByPlaceholder('sk-ant-api03-...').waitFor({ state: 'visible' });
    await choose(page, 'AI provider', /Ollama/);
    assert(await box(page, 'Base URL').inputValue() === 'http://localhost:11434/v1', 'no address');
    await seen(page, 'Anthropic API key').waitFor({ state: 'hidden' });
    let sent = await saveSettings(page, saves);
    same([sent.ai_provider, sent.openai_base_url, sent.claude_model],
      ['openai', 'http://localhost:11434/v1', 'llama3.1'], 'Ollama');
    await choose(page, 'AI provider', /^Groq/);
    await page.getByPlaceholder('gsk_...').fill('gsk_made_up');
    sent = await saveSettings(page, saves);
    same([sent.ai_provider, sent.openai_base_url, sent.claude_model, sent.openai_api_key],
      ['openai', 'https://api.groq.com/openai/v1', 'llama-3.3-70b-versatile', 'gsk_made_up'], 'Groq');
    await choose(page, 'AI provider', /^Anthropic/);
    sent = await saveSettings(page, saves);
    same([sent.ai_provider, sent.openai_base_url, sent.claude_model],
      ['anthropic', '', 'claude-haiku-5-5'], 'Anthropic');
  },

  async 'settings: a model that is not on the list is kept and can be typed'(page) {
    const saves = await openSettings(page, null, { claude_model: 'claude-next-1' });
    const model = page.locator('input').filter({ visible: true });
    const at = async () => {
      for (const i of await model.all()) if (/^claude-next/.test(await i.inputValue())) return i;
      return null;
    };
    const field = await at();
    assert(field, 'the model is not shown');
    await field.fill('claude-next-2');
    const sent = await saveSettings(page, saves);
    same(sent.claude_model, 'claude-next-2', 'sent');
  },

  async 'settings: testing the AI connection says what came back'(page) {
    await openSettings(page, null);
    const tests = await catchCalls(page, 'POST', '/diagnostics/llm-test', {
      ok: false, provider: 'anthropic', model: 'claude-haiku-5-5', scope: 'main', latency_ms: 12,
      error: 'No API key.',
    });
    await page.getByRole('button', { name: 'Test connection' }).click();
    await visible(page, /Could not reach anthropic/);
    await visible(page, 'No API key.');
    same(tests, [{ scope: 'main' }], 'asked');
  },

  async 'settings: a model of its own for the Co-Pilot is set and taken away again'(page) {
    const saves = await openSettings(page, 'Recording & Co-Pilot', { live_copilot_enabled: true });
    await flip(page, 'Use a different model for the Co-Pilot');
    let sent = await saveSettings(page, saves);
    same([sent.live_ai_provider, sent.live_claude_model], ['anthropic', 'claude-haiku-5-5'], 'on');
    await choose(page, 'AI provider', /Ollama/);
    sent = await saveSettings(page, saves);
    same([sent.live_ai_provider, sent.live_openai_base_url, sent.live_claude_model, sent.ai_provider],
      ['openai', 'http://localhost:11434/v1', 'llama3.1', 'anthropic'], 'Ollama');
    await flip(page, 'Use a different model for the Co-Pilot');
    sent = await saveSettings(page, saves);
    same([sent.live_ai_provider, sent.live_openai_base_url, sent.live_claude_model], ['', '', ''], 'off');
  },

  async 'settings: the Co-Pilot cards are there only when it is on, with what it costs'(page) {
    await openSettings(page, 'Recording & Co-Pilot');
    await visible(page, 'Auto-stop');
    assert(!(await page.getByText('Co-Pilot modes').count()), 'they show while it is off');
    await flip(page, 'Live Co-Pilot');
    await visible(page, 'Co-Pilot modes');
    await visible(page, 'Co-Pilot meeting types');
    await visible(page, /per hour of recording/);
    const cost = () => seen(page, /per hour of recording/).innerText();
    const before = await cost();
    const hot = page.getByText(/^Quick look/).first().locator('xpath=following::input[1]');
    await hot.fill('15');
    await page.keyboard.press('Tab');
    assert(await cost() !== before, 'the estimate did not follow');
  },

  async 'settings: a summary template is edited, added and hidden'(page) {
    sayYes(page);
    await openSettings(page, 'Templates & Integrations');
    const calls = [];
    await page.route(`${API}/templates/**`, (route) => {
      const q = route.request();
      calls.push([q.method(), decodeURIComponent(new URL(q.url()).pathname), q.postDataJSON()]);
      return route.fulfill({
        status: 200, json: { ok: true, name: 'x', prompt: 'y', is_default: true, default_prompt: 'y' },
        headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
      });
    });
    await page.getByText('Account Review / QBR', { exact: true }).click();
    let dialog = page.getByRole('dialog').last();
    await dialog.locator('textarea').fill('Only the risks.');
    await dialog.getByRole('button', { name: 'Save', exact: true }).click();
    await visible(page, /Saved "Account Review/);
    await page.getByRole('button', { name: /^New/ }).filter({ visible: true }).first().click();
    dialog = page.getByRole('dialog').last();
    await dialog.getByPlaceholder(/AWS Connect Discovery/).fill('Acme kickoff');
    await dialog.locator('textarea').fill('Who does what.');
    await dialog.getByRole('button', { name: 'Create' }).click();
    await visible(page, 'Saved "Acme kickoff"');
    await page.getByRole('button', { name: /^Hide/ }).filter({ visible: true }).first().click();
    await visible(page, 'Template hidden');
    same(calls.map(([m]) => m), ['PUT', 'PUT', 'DELETE'], 'calls');
    same(calls[0].slice(1), ['/templates/Account Review / QBR', { prompt: 'Only the risks.' }], 'edit');
    same(calls[1].slice(1), ['/templates/Acme kickoff', { prompt: 'Who does what.' }], 'new');
  },

  async 'settings: an edited Co-Pilot mode can be put back'(page) {
    sayYes(page);
    await changeReply(page, '/copilot/modes', (all) =>
      all.map((m, i) => (i ? m : { ...m, prompt: 'Mine' })));
    await openSettings(page, 'Recording & Co-Pilot', { live_copilot_enabled: true });
    const resets = [];
    await page.route(`${API}/copilot/modes/**`, (route) => {
      resets.push([route.request().method(), new URL(route.request().url()).pathname]);
      return route.fulfill({
        status: 200, json: { name: 'Executive', prompt: 'As shipped', is_default: true, default_prompt: 'As shipped' },
        headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
      });
    });
    await visible(page, 'edited');
    await page.getByRole('button', { name: /^Reset .*default/ }).first().click();
    await visible(page, 'Reset to default');
    const text = page.getByRole('dialog').last().locator('textarea');
    assert(await text.inputValue() === 'As shipped', 'it did not open with the text as shipped');
    same(resets, [['POST', '/copilot/modes/Executive/reset']], 'asked');
  },

  async 'settings: a skip pattern is added and removed'(page) {
    await openSettings(page, 'Templates & Integrations');
    const added = await catchCalls(page, 'POST', '/auto-record/blocklist/patterns',
      { ok: true, subjects: [], patterns: ['canceled'] });
    const gone = await catchCalls(page, 'DELETE', '/auto-record/blocklist/patterns',
      { ok: true, subjects: [], patterns: [] });
    await page.getByPlaceholder('e.g. canceled').fill('canceled');
    await page.keyboard.press('Enter');
    await page.getByRole('button', { name: /^Remove .*canceled/ }).click();
    await visible(page, /No patterns yet/);
    same([added, gone], [[{ subject: 'canceled' }], [{ subject: 'canceled' }]], 'asked');
  },

  async 'settings: the hub form keeps what was typed, and Save settings connects it'(page) {
    const saves = await openSettings(page, 'Templates & Integrations');
    const asked = await catchCalls(page, 'POST', '/hub/connection', { ok: true, connection: hub() });
    await box(page, 'Hub address').fill('https://hub.example.com');
    await box(page, 'Personal access token').fill('pat_made_up');
    await settingsTab(page, 'Setup');
    await settingsTab(page, 'Templates & Integrations');
    assert(await box(page, 'Hub address').inputValue() === 'https://hub.example.com', 'it was lost');
    await settingsTab(page, 'Data & Diagnostics');
    await saveSettings(page, saves);
    await visible(page, /Context Hub connected/);
    same(asked, [{ hub_url: 'https://hub.example.com', token: 'pat_made_up', workspace_id: '' }], 'asked');
    await settingsTab(page, 'Templates & Integrations');
    await visible(page, /Connected to My workspace/);
    assert(await box(page, 'Personal access token').inputValue() === '', 'the token still shows');
  },

  async 'settings: a number can be typed freely, and stays within its limits'(page) {
    const saves = await openSettings(page, 'Recording & Co-Pilot', { live_copilot_enabled: true });
    const regular = box(page, 'Regular look (seconds)');
    await regular.fill('');
    await regular.pressSequentially('120');
    assert(await regular.inputValue() === '120', `it reads ${await regular.inputValue()}`);
    const quick = box(page, 'Quick look (seconds)');
    await quick.fill('900');
    await page.keyboard.press('Tab');
    assert(await quick.inputValue() === '60', `it reads ${await quick.inputValue()}`);
    const longest = box(page, 'Longest recording (hours)');
    await longest.fill('');
    await page.keyboard.press('Tab');
    assert(await longest.inputValue() === '4', `emptied, it reads ${await longest.inputValue()}`);
    const sent = await saveSettings(page, saves);
    same([sent.live_copilot_wide_interval_sec, sent.live_copilot_hot_interval_sec, sent.hard_cap_hours],
      [120, 60, 4], 'sent');
  },

  async 'settings: a number deleted key by key comes back as it was'(page) {
    const saves = await openSettings(page, 'Data & Diagnostics');
    const days = box(page, 'Unprocessed audio (days)');
    await days.click();
    await page.keyboard.press('End');
    await page.keyboard.press('Backspace');
    await page.keyboard.press('Backspace');
    await page.keyboard.press('Tab');
    assert(await days.inputValue() === '30', `it reads ${await days.inputValue()}`);
    const sent = await saveSettings(page, saves);
    same(sent.retention_unprocessed_days, 30, 'sent');
  },

  async 'settings: a service of your own is not saved without its address'(page) {
    const saves = await openSettings(page, null, {
      ai_provider: 'openai', openai_base_url: 'http://localhost:11434/v1', claude_model: 'llama3.1',
    });
    await choose(page, 'AI provider', /^Another service/);
    await page.getByRole('button', { name: 'Save settings' }).click();
    await visible(page, /needs its base URL/i);
    assert(saves.length === 0, 'it was saved, and would go to the default service');
    await box(page, 'Base URL').fill('https://ai.example.com/v1');
    const sent = await saveSettings(page, saves);
    same([sent.ai_provider, sent.openai_base_url], ['openai', 'https://ai.example.com/v1'], 'sent');
  },

  async 'settings: it says when there are changes to save'(page) {
    const saves = await openSettings(page, null);
    assert(!(await page.getByText('Unsaved changes').count()), 'it says so before a change');
    await page.getByPlaceholder('hf_...').fill('hf_made_up');
    await visible(page, 'Unsaved changes');
    await saveSettings(page, saves);
    await page.getByText('Unsaved changes').waitFor({ state: 'detached' });
  },

  async 'settings: meetings the hub does not have are given a client from the list'(page) {
    await changeReply(page, '/hub/connection', () => hub());
    await changeReply(page, '/sessions', (all) => all.map((m, i) => (i ? m
      : { ...m, client: '', has_summary: true })));
    await openSettings(page, 'Templates & Integrations');
    const sent = [];
    await page.route(`${API}/sessions/*`, (route) => {
      if (route.request().method() !== 'PATCH') return route.fallback();
      sent.push(route.request().postDataJSON());
      return route.fulfill({
        status: 200, json: { ok: true },
        headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
      });
    });
    await page.getByRole('button', { name: 'Assign clients' }).click();
    const client = page.getByRole('combobox', { name: /^Client for/ }).first();
    await client.fill('Acme');
    await page.keyboard.press('Enter');
    await visible(page, /Filed under Acme/);
    same(sent, [{ client: 'Acme' }], 'sent');
  },

  async 'settings: naming speakers for the hub opens the meeting at its speakers'(page) {
    await changeReply(page, '/hub/connection', () => hub());
    await changeReply(page, '/sessions', (all) => all.map((m) => (m.display_name === 'Acme design workshop'
      ? { ...m, client: 'Acme', has_summary: true, speakers: { SPEAKER_00: { display_name: 'SPEAKER_00' } } } : m)));
    await openSettings(page, 'Templates & Integrations');
    await page.getByRole('button', { name: 'Name speakers' }).click();
    await page.getByRole('link', { name: 'Acme design workshop' }).click();
    const tab = page.getByRole('tab', { name: 'Speakers' });
    await tab.waitFor({ state: 'visible' });
    assert(await tab.getAttribute('aria-selected') === 'true', 'it opened on another tab');
  },

  async 'settings: a hub that refuses says why, and keeps saying it'(page) {
    await openSettings(page, 'Templates & Integrations');
    await page.route(`${API}/hub/connection`, (route) => (route.request().method() === 'POST'
      ? route.fulfill({
        status: 400, json: { type: 'about:blank', title: 'Bad Request', status: 400, detail: 'That token is not valid.' },
        headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
      }) : route.fallback()));
    await box(page, 'Hub address').fill('https://hub.example.com');
    await box(page, 'Personal access token').fill('pat_made_up');
    await page.getByRole('button', { name: 'Connect', exact: true }).click();
    await visible(page, /Not connected: That token is not valid/);
    await page.locator('.settings').getByText(/That token is not valid/).waitFor({ state: 'visible' });
  },

  async 'settings: past meetings are sent, with progress and what failed'(page) {
    sayYes(page);
    await changeReply(page, '/hub/connection', () => hub());
    let progress = (p) => p;
    await changeReply(page, '/hub/progress', (p) => progress(p));
    await openSettings(page, 'Templates & Integrations');
    const sent = await catchCalls(page, 'POST', '/hub/sync-all', { ok: true, queued: 62, skipped_no_client: 2 });
    progress = (p) => ({ ...p, total: 62, sent: 20 });
    await page.getByRole('button', { name: 'Send past meetings' }).click();
    await page.getByRole('progressbar').first().waitFor({ state: 'visible' });
    await visible(page, /20 of 62/);
    progress = (p) => ({
      ...p, total: 62, sent: 61, finished_at: new Date().toISOString(),
      failed: [{ session_id: 'demo0001', reason: 'The record is too large.' }],
    });
    await visible(page, /The record is too large/);
    assert(sent.length === 1, `asked ${sent.length} times`);
  },

  async 'settings: known speakers are renamed, merged and deleted'(page) {
    sayYes(page);
    const person = (id, name) => ({
      profile_id: id, display_name: name, created_at: '2026-10-01T09:00:00',
      updated_at: `2026-10-0${id.slice(-1)}T09:00:00`, confirmation_count: 2, session_count: 3,
      sessions_seen_in: ['demo0001'],
    });
    await changeReply(page, '/speaker-profiles', () => [person('sp1', 'Jane Doe'), person('sp2', 'Jane D.')]);
    await openSettings(page, 'Data & Diagnostics');
    const calls = [];
    await page.route(`${API}/speaker-profiles/**`, (route) => {
      const q = route.request();
      calls.push([q.method(), new URL(q.url()).pathname, q.postDataJSON()]);
      return route.fulfill({
        status: 200, json: { ok: true },
        headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
      });
    });
    await page.getByRole('button', { name: /^(Rename )?Jane D\.$/ }).click();
    await page.locator('input').filter({ visible: true }).and(page.locator(':focus')).fill('Jane Roe');
    await page.keyboard.press('Enter');
    await visible(page, /Renamed/);
    for (const name of ['Jane Doe', 'Jane D.']) {
      await page.getByRole('checkbox', { name: `Select ${name}`, exact: true }).check({ force: true });
    }
    await page.getByPlaceholder('Name for the merged profile').fill('Jane Doe');
    await page.getByRole('button', { name: 'Merge', exact: true }).click();
    await visible(page, /Merged 2 profiles/);
    await page.getByRole('button', { name: /^Delete (this profile|Jane)/ }).first().click();
    await visible(page, /^Deleted "/);
    same(calls[0], ['PATCH', '/speaker-profiles/sp2', { display_name: 'Jane Roe' }], 'rename');
    same(calls[1], ['POST', '/speaker-profiles/merge', { profile_ids: ['sp1', 'sp2'], display_name: 'Jane Doe' }], 'merge');
    assert(calls[2][0] === 'DELETE', JSON.stringify(calls[2]));
  },

  async 'settings: terminology is saved as terms and corrections'(page) {
    await openSettings(page, 'Data & Diagnostics');
    const saved = await catchCalls(page, 'PUT', '/terminology', { terms: ['Zorg'], corrections: { sorg: 'Zorg' } });
    const terms = page.locator('textarea').filter({ visible: true });
    await visible(page, 'Domain terminology');
    await page.getByRole('button', { name: 'Save terminology' }).waitFor({ state: 'visible' });
    await terms.nth(0).fill('Zorg\n\n Globex ');
    await terms.nth(1).fill('Sorg = Zorg\nnot one');
    await page.getByRole('button', { name: 'Save terminology' }).click();
    await visible(page, 'Terminology saved');
    same(saved, [{ terms: ['Zorg', 'Globex'], corrections: { sorg: 'Zorg' } }], 'sent');
  },

  async 'settings: resetting terminology takes back what was typed'(page) {
    sayYes(page);
    await openSettings(page, 'Data & Diagnostics');
    await page.getByRole('button', { name: 'Save terminology' }).waitFor({ state: 'visible' });
    const terms = page.locator('textarea').filter({ visible: true }).first();
    const shipped = await terms.inputValue();
    await terms.fill('Mine');
    await page.getByRole('button', { name: 'Reset to defaults' }).click();
    await visible(page, /reset to defaults/);
    assert(await terms.inputValue() === shipped, `it reads ${(await terms.inputValue()).slice(0, 40)}`);
  },

  async 'settings: old audio stays when you say no'(page) {
    const asked = [];
    page.on('dialog', (d) => { asked.push(d.message()); return d.dismiss(); });
    await openSettings(page, 'Data & Diagnostics');
    const cleaned = await catchCalls(page, 'POST', '/retention/cleanup*');
    await page.getByRole('button', { name: 'Clean up now' }).click();
    await page.waitForTimeout(400);
    assert(asked.length === 1, 'it did not ask');
    assert(/7 days/.test(asked[0]) && /30 days/.test(asked[0]), asked[0]);
    assert(cleaned.length === 0, 'it cleaned up all the same');
  },

  async 'settings: old audio is cleaned up by the days on screen'(page) {
    sayYes(page);
    await openSettings(page, 'Data & Diagnostics');
    const asked = [];
    await page.route(`${API}/retention/cleanup*`, (route) => {
      asked.push(new URL(route.request().url()).search);
      return route.fulfill({
        status: 200, headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
        json: { deleted_count: 2, bytes_freed: 1048576, processed_deleted: 2, unprocessed_deleted: 0, orphans_deleted: 0 },
      });
    });
    await box(page, 'Processed audio (days)').fill('21');
    await page.getByRole('button', { name: 'Clean up now' }).click();
    await visible(page, /Freed .* from 2 files/);
    same(asked, ['?processed_days=21&unprocessed_days=30'], 'asked');
  },

  async 'settings: empty meetings are listed and deleted after asking'(page) {
    await changeReply(page, '/ghost-sessions', (g) => ({ ...g, count: 2 }));
    await openSettings(page, 'Data & Diagnostics');
    const gone = await catchCalls(page, 'DELETE', '/ghost-sessions', { deleted: ['a', 'b'], errors: [] });
    const asked = sayYes(page);
    await page.getByRole('button', { name: /^Delete 2 / }).click();
    await visible(page, /Deleted 2 /);
    same(gone, [{ min_age_days: 0 }], 'sent');
    assert(asked.length === 1, 'it did not ask first');
  },

  async 'settings: diagnostics are exported, and say what is in them'(page) {
    await openSettings(page, 'Data & Diagnostics');
    await visible(page, 'What the zip will contain');
    await visible(page, 'No transcripts or transcript text');
    await catchCalls(page, 'POST', '/diagnostics/export', {
      ok: true, path: '/tmp/example/diagnostics.zip', filename: 'diagnostics.zip', bytes: 2048,
      members: ['manifest.json'], descriptions: {}, excluded: ['No audio or recordings'],
    });
    const opened = await catchCalls(page, 'POST', '/system/open-folder', { ok: true, path: '/tmp/example' });
    await page.getByRole('button', { name: 'Export diagnostics' }).click();
    await visible(page, 'What this zip contains');
    await page.getByRole('button', { name: /^Show( in folder)?$/ }).click();
    await page.waitForTimeout(300);
    same(opened, [{ kind: 'path', path: '/tmp/example' }], 'opened');
  },

  async 'settings: the health list and a recent crash show'(page) {
    await changeReply(page, '/diagnostics', (d) => ({
      ...d, log_tail: 'a line of the log', crash_tail: 'Fatal Python error', crash_is_recent: true,
      last_crash_at: new Date(Date.now() - 86_400_000).toISOString(),
    }));
    await openSettings(page, 'Data & Diagnostics');
    await visible(page, 'No input devices found');
    await visible(page, 'The backend crashed recently');
    await visible(page, /1 day ago/);
    await page.getByRole('button', { name: /recent backend log/i }).click();
    await visible(page, 'a line of the log');
    await page.getByRole('button', { name: /(show )?crash log/i }).first().click();
    await visible(page, 'Fatal Python error');
  },

  async 'settings: AI assistant access is turned on and a tool is set up'(page) {
    let status = (s) => s;
    await changeReply(page, '/integrations/mcp/status', (s) => status(s));
    await openSettings(page, 'Templates & Integrations');
    await visible(page, 'Not turned on yet');
    await page.route(`${API}/integrations/mcp/install`, async (route) => route.fulfill({
      status: 200, headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
      json: {
        ok: true, output: '', status: {
          bundled: true, installed: true, ready: true, mcp_dir: '/app/mcp-server',
          launcher: '/app/mcp-server/run_mcp_server.py', python: '/app/python', last_client_seen_at: null,
        },
      },
    }));
    await page.getByRole('button', { name: 'Turn on', exact: true }).click();
    await visible(page, /^Ready/);
    await visible(page, /No AI assistant has used this/);
    const setUp = await catchCalls(page, 'POST', '/integrations/mcp/clients/claude-desktop', {
      ok: true, client: 'claude-desktop', path: '/app/config.json', created: true,
    });
    await page.getByText('Claude Desktop', { exact: true }).filter({ visible: true }).first().click();
    await page.getByRole('button', { name: 'Set up Claude Desktop' }).click();
    await visible(page, /Written to \/app\/config\.json/);
    assert(setUp.length === 1, `asked ${setUp.length} times`);
    const snippet = page.locator('textarea, pre, code').filter({ hasText: 'run_mcp_server.py' });
    const inBox = await page.locator('textarea').evaluateAll((all) =>
      all.some((t) => t.value.includes('/app/mcp-server/run_mcp_server.py')));
    assert(inBox || await snippet.count(), 'the config to paste is not there');
  },

  async 'settings: the access token is hidden until asked for'(page) {
    await openSettings(page, 'Templates & Integrations');
    await page.getByText('For tools that do not speak MCP').click();
    const hidden = page.locator('input[type=password][readonly]').filter({ visible: true });
    await hidden.first().waitFor({ state: 'visible' });
    await page.waitForTimeout(300);
    const before = await hidden.count();
    assert(before === 2, `${before} are hidden, not both`);
    await page.getByRole('button', { name: /^Show( token)?$/ }).first().click();
    await page.waitForTimeout(200);
    assert(await hidden.count() === before - 1, 'the token did not show');
  },

  async 'settings: an older Chrome extension is told apart, and its files are written'(page) {
    await changeReply(page, '/extension/info', (i) => ({
      ...i, status: 'update_available', last_seen_version: '1.20.0', last_seen_at: '2026-10-01T09:00:00',
    }));
    await openSettings(page, 'Templates & Integrations');
    await visible(page, /older than the version this app ships/);
    await catchCalls(page, 'POST', '/extension/install',
      { ok: true, path: '/tmp/example/chrome-extension', files: ['manifest.json'], file_count: 1 });
    await page.getByRole('button', { name: /Install.*extension files/ }).click();
    await visible(page, /Wrote 1 file to/);
  },

  async 'settings: the archive says how far it is, and syncs'(page) {
    const archive = (a) => ({
      ...a, folder: '/tmp/example/archive', folder_present: true, sessions_in_archive: 60, pending: 4,
    });
    await changeReply(page, '/sessions/archive-status', archive);
    await openSettings(page, null, { session_archive_dir: '/tmp/example/archive' });
    await visible(page, /4\s*(pending|to copy)/);
    const asked = await catchCalls(page, 'POST', '/sessions/archive/sync', {
      folder: '/tmp/example/archive', folder_present: true, sessions_in_archive: 60, sessions_local: 64,
      pending: 4, queued: 4,
    });
    await page.getByRole('button', { name: 'Sync now' }).click();
    await visible(page, /Queued 4 sessions/);
    assert(asked.length === 1, `asked ${asked.length} times`);
  },

  async 'settings: a graphics runtime installs and then asks for a restart'(page) {
    let task = { running: false, phase: 'idle', message: '', progress_lines: [] };
    await changeReply(page, '/gpu/status', (g) => ({
      ...g, current: 'cpu', task,
      detected: { ...g.detected, nvidia: true, gpus: ['Example RTX'], platform: 'windows', recommended: 'cuda' },
    }));
    await openSettings(page, 'Recording & Co-Pilot');
    await visible(page, /Example RTX/);
    const asked = await catchCalls(page, 'POST', '/gpu/install', { ok: true, backend: 'cuda' });
    task = { running: true, phase: 'installing', message: 'Downloading.', progress_lines: ['a line'] };
    await page.getByRole('button', { name: /^Use (This|NVIDIA)/ }).last().click();
    await visible(page, 'Downloading.');
    task = { running: false, phase: 'complete', message: 'Done.', progress_lines: ['a line'] };
    await page.getByRole('button', { name: 'Restart backend now' }).waitFor({ state: 'visible' });
    same(asked, [{ backend: 'cuda' }], 'asked');
  },

  async 'settings: adding meetings to search goes on while you look at another tab'(page) {
    await changeReply(page, '/search/index/status', (s) => ({ ...s, available: true, indexed_sessions: 4 }));
    await openSettings(page, 'Data & Diagnostics');
    let left = 60;
    await page.route(`${API}/search/index/backfill*`, async (route) => {
      await new Promise((done) => setTimeout(done, 300));
      left -= 20;
      return route.fulfill({
        status: 200, headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
        json: { embedded_count: 20, remaining: left, failed_count: 0, total_candidates: 60 },
      });
    });
    await page.getByRole('button', { name: /^Index 60 / }).click();
    await settingsTab(page, 'Setup');
    await visible(page, /Added 60 meetings/);
    assert(left === 0, `${left} were left`);
  },

  async 'settings: meetings missing from search are indexed'(page) {
    let done = 60;
    await changeReply(page, '/search/index/status', (s) => ({ ...s, available: true, indexed_sessions: done }));
    await openSettings(page, 'Data & Diagnostics');
    await page.route(`${API}/search/index/backfill*`, (route) => {
      done = 64;
      return route.fulfill({
        status: 200, headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
        json: { embedded_count: 4, remaining: 0, failed_count: 0, total_candidates: 4 },
      });
    });
    await page.getByRole('button', { name: /^Index 4 / }).click();
    await visible(page, /All (sessions|meetings) indexed/);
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
    const tour = page.getByRole('dialog');
    await tour.waitFor({ state: 'visible', timeout: 10000 });
    // A press beside it leaves it open: it would not come by itself again.
    await page.mouse.click(5, 500);
    await visible(tour, 'Welcome to Meeting Recorder');
    await inDialog(page, 'Skip the tour');
    await tour.waitFor({ state: 'hidden' });
    await page.reload();
    await navigation(page).waitFor({ state: 'visible' });
    await page.waitForTimeout(800);
    assert(!(await tour.count()), 'the tour is back');
  },

  async 'tour: goes through its steps, and to the page where one is done'(page) {
    await open(page);
    await goTo(page, 'Usage Guide');
    await page.getByRole('button', { name: 'Show the setup tour' }).click();
    const tour = page.getByRole('dialog');
    await visible(tour, 'Step 1 of 7');
    for (let i = 0; i < 5; i += 1) await inDialog(page, 'Next');
    await visible(tour, 'Step 6 of 7');
    await inDialog(page, 'Back');
    await visible(tour, 'Step 5 of 7');
    await inDialog(page, 'Next');
    await inDialog(page, 'Set it up');
    await tour.waitFor({ state: 'hidden' });
    await page.getByRole('tab', { name: 'Templates & Integrations', selected: true }).waitFor({ state: 'visible' });
  },

  async 'guide: a topic is found by its words, and links to another and to Settings'(page) {
    await open(page);
    await goTo(page, 'Usage Guide');
    await page.getByPlaceholder('Find in the guide').fill('noisy accents');
    await visible(mainPart(page), '1 topic');
    await mainPart(page).getByRole('link', { name: 'Better or faster transcripts' }).click();
    const topic = page.getByRole('region', { name: 'Better or faster transcripts' });
    await visible(topic, /^Turbo$/);
    await page.getByPlaceholder('Find in the guide').fill('');
    await mainPart(page).getByRole('link', { name: 'Set up the app' }).click();
    await page.getByRole('region', { name: 'Set up the app' }).getByRole('link', { name: 'Choose an AI service' }).click();
    await page.getByRole('region', { name: 'Choose an AI service' }).waitFor({ state: 'visible' });
    same(await page.evaluate(() => document.activeElement?.getAttribute('aria-label')), 'Choose an AI service', 'the focus is on');
    await mainPart(page).getByRole('link', { name: 'Free up space' }).click();
    await page.getByRole('region', { name: 'Free up space' }).getByRole('link', { name: 'Settings' }).click();
    await page.getByRole('tab', { name: 'Data & Diagnostics', selected: true }).waitFor({ state: 'visible' });
    // From the menu it opens on the first tab, not on the last link's.
    await goTo(page, 'Record');
    await goTo(page, 'Settings');
    await page.getByRole('tab', { name: 'Setup', selected: true }).waitFor({ state: 'visible' });
  },

  async 'broken page: only that page is replaced, and it can be tried again'(page) {
    let broken = true;
    await page.route(`${API}/commitments**`, (route) => route.fulfill({
      status: 200, json: { commitments: broken ? [null] : [] },
      headers: { 'access-control-allow-origin': APP, 'access-control-allow-credentials': 'true' },
    }));
    await open(page);
    await goTo(page, 'Commitments');
    await page.getByRole('alert').filter({ hasText: 'Commitments could not be shown' }).waitFor({ state: 'visible' });
    broken = false;
    await page.getByRole('button', { name: 'Try again' }).click();
    await visible(mainPart(page), /No commitments yet/);
    await goTo(page, 'Sessions');
    await visible(mainPart(page), 'Acme design workshop');
  },
};

// What a check causes on purpose: a refused request is logged by the
// browser itself.
const EXPECTED = [/net::ERR_FAILED/, /Failed to load resource/];

async function run(browser, name, check) {
  // Behind London, where a day read as a moment is the day before.
  const context = await browser.newContext({
    viewport: { width: 1280, height: 860 }, locale: 'en-US', timezoneId: 'America/Denver',
  });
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
      // React logs what a broken page threw.
      assert(name.startsWith('broken page:') || !errors.length, `errors in the page: ${errors.slice(0, 3).join(' | ').slice(0, 400)}`);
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
const browser = await browse();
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
