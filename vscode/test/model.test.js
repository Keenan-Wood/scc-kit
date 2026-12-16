// Tests for model.js and ui.js (pure; no VS Code needed). Run with VS Code's bundled Node:
//   ELECTRON_RUN_AS_NODE=1 "<VS Code>/Code.exe" scc-status/test/model.test.js
// or plain `node scc-status/test/model.test.js`.
'use strict';
const assert = require('node:assert/strict');
const model = require('../src/model');
const ui = require('../src/ui');

const NOW = 1_800_000_000;
let failures = 0;
function test(name, fn) {
  try { fn(); console.log(`  ok   ${name}`); } catch (e) { failures++; console.log(`  FAIL ${name}\n       ${e.message}`); }
}

/** A job record as tools/scc_jobs.py writes it. */
function job(id, over = {}) {
  return {
    id, name: `job${id}`, script: `jobs/job${id}.sh`, submitted: NOW - 3600, expected_s: 3600,
    expected_end: NOW + 600, start: null, state: 'qw', ntasks: 1, tasks_running: 0, tasks_queued: 1,
    last_seen: NOW - 60, finished_at: null, fetched_at: null, tasks: {}, ...over,
  };
}
const rec = (...jobs) => ({ jobs: Object.fromEntries(jobs.map(j => [j.id, j])), last_checked: NOW - 120 });
const summarize = (r, o = {}) => model.summarize(r, { now: NOW, heartbeat: NOW - 10, seen: new Set(), ...o });
const bar = (r, o) => ui.statusBar(summarize(r, o));

console.log('model / ui');

test('no record: icon only, idle', () => {
  const m = summarize(null);
  assert.equal(m.kind, 'idle');
  assert.equal(ui.statusBar(m).text, '$(server)');
  assert.match(ui.tooltip(m, 'P'), /No tracked jobs yet/);
});

test('queued single job', () => {
  assert.deepEqual(bar(rec(job('1'))).text, '$(clock) job1 queued');
});

test('running array: done/total and time left', () => {
  const r = rec(job('2', { state: 'r', ntasks: 40, tasks_running: 3, tasks_queued: 25, start: NOW - 900, expected_end: NOW + 18 * 60 }));
  const s = bar(r);
  assert.equal(s.text, '$(server-process) job2 12/40 · ~18m');
  assert.equal(s.tone, null);
  assert.match(s.a11y, /12 of 40 tasks done, about 18m left/);
  const tip = ui.tooltip(summarize(r), 'P');
  assert.match(tip, /▰▰▰▱▱▱▱▱▱▱` 12\/40 tasks · 3 running · 25 queued/);
});

test('running single job: time based', () => {
  const r = rec(job('3', { state: 'r', tasks_running: 1, tasks_queued: 0, start: NOW - 1800, expected_s: 3600, expected_end: NOW + 1800 }));
  assert.equal(bar(r).text, '$(server-process) job3 · ~30m');
  assert.match(ui.tooltip(summarize(r), 'P'), /50% of expected time \(est\.\)/);
});

test('overdue', () => {
  const r = rec(job('4', { state: 'r', tasks_running: 1, tasks_queued: 0, start: NOW - 4000, expected_end: NOW - 400 }));
  assert.equal(bar(r).text, '$(server-process) job4 · overdue 7m');
  assert.match(ui.tooltip(summarize(r), 'P'), /overdue by 7m/);
});

test('Eqw: error, red, notice once per job', () => {
  const r = rec(job('5', { state: 'Eqw' }));
  const s = bar(r);
  assert.equal(s.text, '$(error) job5 Eqw');
  assert.equal(s.tone, 'error');
  assert.deepEqual(ui.notices(summarize(r)).map(n => n.key), ['err:5']);
});

test('finished, not fetched: fetching', () => {
  const r = rec(job('6', { state: 'finished', finished_at: NOW - 30, tasks_queued: 0 }));
  assert.equal(bar(r).text, '$(cloud-download) job6 done · fetching');
  assert.deepEqual(ui.notices(summarize(r)), []);
});

test('fetched with acct: ok until seen, then idle; info notice', () => {
  const j = job('7', { state: 'finished', finished_at: NOW - 300, fetched_at: NOW - 290, ntasks: 40, acct: { ok: 40, failed: 0, at: NOW } });
  assert.equal(bar(rec(j)).text, '$(pass) job7 40 ok');
  assert.equal(bar(rec(j), { seen: new Set(['7']) }).text, '$(server)');
  const [n] = ui.notices(summarize(rec(j)));
  assert.equal(n.key, 'done:7');
  assert.equal(n.severity, 'info');
  assert.equal(n.text, 'SCC job job7 finished: 40 ok · results fetched');
  const [n2] = ui.notices(summarize(rec({ ...j, advice: ['h_rt 1:00:00 would do', '-pe omp 2 would do'] })));
  assert.match(n2.text, /results fetched · 2 suggestions on the dashboard \(h_rt, cores, memory\)$/);
});

test('acct failures: red until seen, warning notice', () => {
  const j = job('8', { state: 'finished', finished_at: NOW - 300, fetched_at: NOW - 290, ntasks: 3,
    acct: { ok: 1, failed: 2, at: NOW }, tasks: { 1: { state: 'ok' }, 2: { state: 'failed' }, 3: { state: 'failed' } } });
  const s = bar(rec(j));
  assert.equal(s.text, '$(error) job8 2 failed');
  assert.equal(s.tone, 'error');
  assert.equal(bar(rec(j), { seen: new Set(['8']) }).text, '$(server)');
  assert.equal(ui.notices(summarize(rec(j)))[0].severity, 'warning');
});

test('stopped tasks (RESUME_EXIT): amber "stopped · resubmit", warning notice, not failed', () => {
  const j = job('12', { state: 'finished', finished_at: NOW - 300, fetched_at: NOW - 290, ntasks: 4,
    acct: { ok: 2, failed: 0, stopped: 2, at: NOW },
    tasks: { 1: { state: 'ok' }, 2: { state: 'stopped', exit: 3 }, 3: { state: 'ok' }, 4: { state: 'stopped', exit: 3 } } });
  const m = summarize(rec(j));
  assert.equal(m.kind, 'stopped');
  assert.equal(m.subject[0].failed, 0);
  const s = ui.statusBar(m);
  assert.equal(s.text, '$(debug-pause) job12 2 stopped · resubmit');
  assert.equal(s.tone, 'warning');
  assert.equal(bar(rec(j), { seen: new Set(['12']) }).text, '$(server)');
  const [n] = ui.notices(m);
  assert.equal(n.severity, 'warning');
  assert.match(n.text, /finished: 2 ok, 2 stopped · results fetched · stopped tasks saved their work: resubmit/);
  assert.match(ui.tooltip(m, 'P'), /2 ok, 2 stopped/);
  // a running job leads over an old stopped notice; failures lead over both
  const running = job('13', { state: 'r', start: NOW - 60, tasks_running: 1, tasks_queued: 0 });
  assert.equal(summarize(rec(j, running)).kind, 'running');
  const bad = { ...j, acct: { ok: 1, failed: 1, stopped: 2, at: NOW } };
  assert.equal(summarize(rec(bad)).kind, 'error');
  // without acct yet: counted from the task states
  const noAcct = { ...j, acct: undefined };
  assert.equal(summarize(rec(noAcct)).subject[0].stopped, 2);
});

test('stale heartbeat with active jobs: disconnect icon and start link', () => {
  const r = rec(job('9'));
  const m = summarize(r, { heartbeat: NOW - 500 });
  assert.equal(ui.statusBar(m).text, '$(clock) job9 queued $(debug-disconnect)');
  assert.match(ui.tooltip(m, 'P'), /watcher not running · \[Start watching\]\(command:scc\.watch\)/);
  assert.equal(ui.pickEntries(m).find(e => e.command === 'scc.watch').label, '$(eye) Start watching jobs');
  // no heartbeat but nothing active: no warning
  assert.equal(bar(rec(), { heartbeat: null }).text, '$(server)');
});

test('session closed: amber lock, session first in picker, notice keyed by time', () => {
  const r = { ...rec(job('10', { state: 'r', ntasks: 4, tasks_running: 2, tasks_queued: 1, start: NOW - 60 })), session_closed: NOW - 30 };
  const m = summarize(r);
  const s = ui.statusBar(m);
  assert.equal(s.text, '$(lock) job10 1/4 · log in');
  assert.equal(s.tone, 'warning');
  assert.equal(ui.pickEntries(m)[0].command, 'scc.openSession');
  assert.deepEqual(ui.notices(m).map(n => n.key), [`session:${NOW - 30}`]);
  assert.match(ui.tooltip(m, 'P'), /SCC session closed/);
});

test('several active jobs: summed counts, latest end', () => {
  const r = rec(
    job('11', { state: 'r', ntasks: 10, tasks_running: 2, tasks_queued: 3, start: NOW - 60, expected_end: NOW + 600 }),
    job('12', { state: 'r', ntasks: 1, tasks_running: 1, tasks_queued: 0, start: NOW - 60, expected_end: NOW + 7500 }),
    job('13'));
  assert.equal(bar(r).text, '$(server-process) 3 jobs 5/12 · ~2h 05m');
});

test('tooltip lists at most 4 active jobs', () => {
  const r = rec(...[1, 2, 3, 4, 5, 6].map(i => job(String(100 + i))));
  assert.match(ui.tooltip(summarize(r), 'P'), /\+2 more active/);
});

test('markdown from the record is escaped', () => {
  const r = rec(job('14', { name: 'x', summary: '[click](command:evil) $(bug) <b>' }));
  const tip = ui.tooltip(summarize(r), 'P');
  assert.ok(!tip.includes('[click](command:evil)'));
  assert.ok(!tip.includes('$(bug)'));
  assert.ok(!tip.includes('<b>'));
});

test('recent: fetched jobs older than 24 h drop out, unfetched stay', () => {
  const old = job('15', { state: 'finished', finished_at: NOW - 90000, fetched_at: NOW - 89000 });
  const unf = job('16', { state: 'finished', finished_at: NOW - 90000 });
  assert.deepEqual(summarize(rec(old, unf)).recent.map(v => v.job.id), ['16']);
});

test('polling: every minute while a job starts waiting, 5 min after 10 min or near an end, else 15 min', () => {
  const at = (r, o) => { const m = summarize(r, o); return [m.nextDue - NOW, m.pollReason]; };
  const queued = job('40', { submitted: NOW - 100, expected_end: NOW + 3 * 3600 });
  const running = job('41', { state: 'r', tasks_running: 1, tasks_queued: 0, start: NOW - 600, expected_end: NOW + 3 * 3600 });
  const ending = job('42', { state: 'r', tasks_running: 1, tasks_queued: 0, start: NOW - 3000, expected_end: NOW + 100 });
  const polled = (ago, ...jobs) => ({ ...rec(...jobs), last_auto_poll: NOW - ago });
  assert.deepEqual(at(polled(30, queued)), [30, 'queue']);                   // 60 s after the last poll
  assert.deepEqual(at(polled(100, running)), [800, 'long']);                 // 15 min after it
  assert.deepEqual(at(polled(100, ending)), [200, 'end']);                   // 5 min after it
  assert.deepEqual(at(polled(30, running, queued)), [30, 'queue']);          // a second job waiting wins
  const longWait = job('46', { submitted: NOW - 3600, expected_end: NOW + 3 * 3600 });
  assert.deepEqual(at(polled(30, longWait)), [270, 'queue']);               // waiting > 10 min: 5 min
  assert.deepEqual(at(polled(30, longWait, queued)), [30, 'queue']);        // a fresh one keeps 1 min
  assert.deepEqual(at(polled(100, job('43', { state: 'hqw', expected_end: NOW + 3 * 3600 }))), [800, 'long']);   // held: not waiting
  assert.deepEqual(at(polled(100, job('44', { state: 'Eqw', expected_end: NOW + 3 * 3600 }))), [800, 'long']);   // error: not waiting
  assert.deepEqual(at({ ...polled(30, queued), session_closed: NOW - 60 }), [270, 'queue']);  // 5 min
  assert.deepEqual(at(polled(100, running), { polling: { queueSec: 60, longMin: 0 } }), [3 * 3600 - 240, 'end']);
  assert.ok(summarize(rec(queued)).nextDue <= NOW);                          // never polled: right away
  assert.deepEqual(at(polled(30, { ...running, cancelled_at: NOW - 10 })), [110, 'cancel']);
  assert.equal(summarize(rec(job('45', { state: 'finished', finished_at: NOW }))).nextDue, null);
  const tip = ui.tooltip(summarize(polled(30, queued), { heartbeat: NOW - 5 }), 'P');
  assert.match(tip, /watcher running · next poll .* · often while a job waits to start/);
});

test('parsePolling reads QUEUE_POLL_SEC, LONG_POLL_MIN and SHARED_GPUS, with defaults', () => {
  assert.deepEqual(model.parsePolling('QUEUE_POLL_SEC=90\nLONG_POLL_MIN=0  # off\nSHARED_GPUS=4\n'),
    { queueSec: 90, longMin: 0, sharedGpus: 4 });
  assert.deepEqual(model.parsePolling('# nothing\nMIDRUN_POLL_MIN=30\n'), { queueSec: 60, longMin: 15, sharedGpus: 2 });
});

test('a waiting GPU job held back by your running ones: the long rate, and their ends', () => {
  const p = { queueSec: 60, longMin: 15, sharedGpus: 2 };
  const running = job('1', { state: 'r', gpus: 2, buyin: false, tasks_running: 1, start: NOW - 600, expected_end: NOW + 7200 });
  const waits = job('2', { state: 'qw', gpus: 1, buyin: false, submitted: NOW - 3600, expected_end: NOW + 10800 });
  const rec = (/** @type {any[]} */ ...jobs) => ({ jobs: Object.fromEntries(jobs.map(j => [j.id, j])), last_auto_poll: NOW });
  assert.equal(model.nextPoll(rec(running, waits), p, NOW).pollReason, 'long');          // 2 held + 1 > 2
  const off = model.nextPoll(rec(running, waits), { ...p, longMin: 0 }, NOW);              // long poll off: every 15 min
  assert.equal(off.pollReason, 'long'); assert.equal(off.nextDue, NOW + 900);
  assert.equal(model.nextPoll(rec({ ...running, gpus: 1 }, waits), p, NOW).pollReason, 'queue');   // 1 + 1 fits
  assert.equal(model.nextPoll(rec(running, { ...waits, buyin: true }), p, NOW).pollReason, 'queue');   // buy-in
  assert.equal(model.nextPoll(rec(running, { ...waits, gpus: 0 }), p, NOW).pollReason, 'queue');       // no GPU
  assert.equal(model.nextPoll(rec(running, waits), { ...p, sharedGpus: 4 }, NOW).pollReason, 'queue');
  assert.equal(model.nextPoll(rec(running, { ...waits, last_seen: null }), p, NOW).pollReason, 'queue');   // unseen
  assert.equal(model.nextPoll(rec({ ...running, gpus: 4 }, waits), p, NOW).pollReason, 'queue');   // beyond the share
  const pub = { 1: { state: 'r', queue: 'a40-pub' } };
  assert.equal(model.nextPoll(rec({ ...running, tasks: pub }, waits), p, NOW).pollReason, 'queue');
  assert.equal(model.nextPoll(rec({ ...running, tasks: { 1: { state: 'r', queue: 'a40' } } }, waits), p, NOW).pollReason, 'long');
  const group = { 1: { state: 'r', queue: 'mylab-gpu' } };                                         // a group's own queue
  assert.equal(model.nextPoll(rec({ ...running, tasks: group }, waits), p, NOW).pollReason, 'queue');
  const { buyin: _b, ...oldRecord } = running;                                                      // from 1.3.0
  assert.equal(model.nextPoll(rec(oldRecord, waits), p, NOW).pollReason, 'queue');
});

test('helpers: dur, parseHeartbeat, bar', () => {
  assert.equal(model.dur(30), '<1m');
  assert.equal(model.dur(125 * 60), '2h 05m');
  assert.equal(model.parseHeartbeat('1796777672.45\n'), 1796777672.45);
  assert.equal(model.parseHeartbeat(''), null);
  assert.equal(ui.bar(0.5), '▰▰▰▰▰▱▱▱▱▱');
});

test('cancel requested, still in the queue: cancelling, not red, no cancel link', () => {
  const r = rec(job('20', { state: 'r', ntasks: 4, tasks_running: 2, tasks_queued: 2, start: NOW - 60, cancelled_at: NOW - 5 }));
  const m = summarize(r);
  assert.equal(m.active[0].phase, 'cancelling');
  const s = ui.statusBar(m);
  assert.equal(s.text, '$(circle-slash) job20 cancelling');
  assert.equal(s.tone, null);
  assert.ok(!ui.tooltip(m, 'P').includes('command:scc.cancelJob'));
  assert.equal(ui.pickEntries(m).find(e => e.job === '20').cancellable, undefined);
});

test('cancelled job: fetching first, then cancelled with ok count, info notice', () => {
  const base = { state: 'finished', ntasks: 28, finished_at: NOW - 60, cancelled_at: NOW - 120,
    acct: { ok: 12, failed: 16, at: NOW }, tasks: { 13: { state: 'failed', exit: 137 } } };
  assert.equal(bar(rec(job('21', base))).text, '$(cloud-download) job21 done · fetching');
  const m = summarize(rec(job('21', { ...base, fetched_at: NOW - 30 })));
  const v = m.recent[0];
  assert.equal(v.phase, 'cancelled');
  assert.equal(v.failed, 0);
  const s = ui.statusBar(m);
  assert.equal(s.text, '$(circle-slash) job21 cancelled');
  assert.equal(s.tone, null);
  const [n] = ui.notices(m);
  assert.equal(n.severity, 'info');
  assert.equal(n.text, 'SCC job job21 cancelled · 12 tasks finished before · results fetched');
  assert.match(ui.pickEntries(m).find(e => e.job === '21').description, /cancelled .* · 12 ok before cancel/);
});

test('active jobs: cancel link (encoded id) and picker button; cancel action listed', () => {
  const r = rec(job('22', { state: 'r', tasks_running: 1, tasks_queued: 0, start: NOW - 60 }),
    job('23', { state: 'finished', finished_at: NOW - 60, fetched_at: NOW - 50 }));
  const m = summarize(r);
  assert.ok(ui.tooltip(m, 'P').includes(`command:scc.cancelJob?${encodeURIComponent('["22"]')}`));
  const entries = ui.pickEntries(m);
  assert.equal(entries.find(e => e.job === '22').cancellable, true);
  assert.equal(entries.find(e => e.job === '23').cancellable, undefined);
  assert.ok(entries.some(e => e.command === 'scc.cancelJob'));
  assert.ok(!ui.pickEntries(summarize(rec())).some(e => e.command === 'scc.cancelJob'));
});

test('automatic watcher restart: only for active jobs with no fresh heartbeat, once per 10 min', () => {
  const active = rec(job('30', { state: 'r', tasks_running: 1, tasks_queued: 0, start: NOW - 60 }));
  const stale = summarize(active, { heartbeat: NOW - 3600 });
  assert.equal(model.shouldStartWatcher(stale, null, true), true);
  assert.equal(model.shouldStartWatcher(summarize(active, { heartbeat: null }), null, true), true);
  assert.equal(model.shouldStartWatcher(stale, NOW - 60, true), false);      // tried a minute ago
  assert.equal(model.shouldStartWatcher(stale, NOW - 601, true), true);      // ten minutes later
  assert.equal(model.shouldStartWatcher(stale, null, false), false);         // setting off
  assert.equal(model.shouldStartWatcher(summarize(active), null, true), false);   // fresh heartbeat
  const done = rec(job('31', { state: 'finished', finished_at: NOW - 60, fetched_at: NOW - 50 }));
  assert.equal(model.shouldStartWatcher(summarize(done, { heartbeat: null }), null, true), false);
});

test('pollingFrom reads scc config show --json values, with defaults', () => {
  assert.deepEqual(model.pollingFrom({ 'polling.queue_sec': 30, 'polling.long_min': 0, 'limits.shared_gpus': 4 }),
    { queueSec: 30, longMin: 0, sharedGpus: 4 });
  assert.deepEqual(model.pollingFrom(undefined), { queueSec: 60, longMin: 15, sharedGpus: 2 });
  assert.deepEqual(model.pollingFrom({ 'polling.queue_sec': '90' }), { queueSec: 60, longMin: 15, sharedGpus: 2 });
});

test('real record from this kit parses', () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const p = path.join(__dirname, '..', '..', '.scc', 'jobs.json');
  if (!fs.existsSync(p)) return;
  const r = JSON.parse(fs.readFileSync(p, 'utf8'));
  const m = model.summarize(r, { now: Date.now() / 1000, heartbeat: null, seen: new Set() });
  ui.statusBar(m); ui.tooltip(m, 'kit'); ui.pickEntries(m); ui.notices(m);
});

test('a malformed record does not stop the status bar (review X-M10)', () => {
  const bad = { jobs: { 1: { id: '1', name: 'x' }, 2: null, 3: { state: 7, submitted: NOW }, 4: job('4') } };
  const m = summarize(/** @type {any} */ (bad));
  ui.statusBar(m); ui.tooltip(m, 'P'); ui.pickEntries(m); ui.notices(m);
  assert.equal(model.jobsOf(/** @type {any} */ (bad)).length, 3);
  assert.ok(model.nextPoll(/** @type {any} */ (bad), model.parsePolling(''), NOW));
  summarize(/** @type {any} */ ({ jobs: 'nonsense' }));
});

test('only jobs/NAME.sh and jobs/NAME.py can be submitted (review S-2)', () => {
  assert.ok(model.isJobPath('jobs/sweep.sh') && model.isJobPath('jobs/sweep.py'));
  for (const p of ['src/train.py', 'jobs/sub/x.py', 'x/jobs/a.sh', 'jobs/a.txt', '/abs/jobs/a.sh', 'jobs\\a.py']) {
    assert.ok(!model.isJobPath(p), p);
  }
});

test('the submit picker defaults to not submitting (review U-3)', () => {
  const c = model.submitChoices({ script: 'jobs/a.sh', to: 'scc:/projectnb/lab/me/p', points: [], warnings: [] });
  assert.equal(c.active, 'no');
  assert.match(c.yes.description, /scc:\/projectnb\/lab\/me\/p/);
});

test('JSON after profile banners is still read (review X-M7)', () => {
  assert.deepEqual(model.lastJson('Welcome!\nmodule loaded\n{"user": "/u", "project": null}\n'), { user: '/u', project: null });
  assert.deepEqual(model.lastJson('{\n  "a": 1\n}'), { a: 1 });
  assert.equal(model.lastJson('no json here'), null);
});

test('only a newer CLI prompts an extension update (no downgrades)', () => {
  assert.ok(model.newerVersion('1.0.1', '1.0.0') && model.newerVersion('1.10.0', '1.9.9'));
  assert.ok(!model.newerVersion('1.0.0', '1.0.1') && !model.newerVersion('1.0.0', '1.0.0'));
});

test('a finished, unfetched job still needs the watcher (review X-M1)', () => {
  const done = job('7', { state: 'finished', finished_at: NOW - 60, fetched_at: null, tasks_running: 0, tasks_queued: 0 });
  const off = summarize(rec(done), { heartbeat: null });
  assert.ok(off.needsWatcher && model.shouldStartWatcher(off, null, true));
  assert.match(ui.statusBar(off).text, /not fetched/);
  const on = summarize(rec(done));
  assert.match(ui.statusBar(on).text, /done · fetching/);
  const fetched = summarize(rec({ ...done, fetched_at: NOW - 30 }), { heartbeat: null });
  assert.ok(!fetched.needsWatcher && !model.shouldStartWatcher(fetched, null, true));
  const acct = summarize(rec({ ...done, fetched_at: NOW - 30, acct_pending: true }), { heartbeat: null });
  assert.ok(acct.needsWatcher && acct.pollReason === 'acct');
});

test('an unreadable record says so, over the last state read (review X2-5)', () => {
  const m = summarize(rec(job('1')), { unreadable: 'Unexpected end of JSON input' });
  assert.equal(m.kind, 'unreadable');
  const s = ui.statusBar(m);
  assert.equal(s.tone, 'warning');
  assert.match(s.text, /record unreadable/);
  assert.match(ui.tooltip(m, 'P'), /can't be read/);
  assert.ok(ui.notices(m).some(n => n.actions.includes('Open record')));
});

test('failing fetches show as retrying, and a closed session asks to log in (review X2-8)', () => {
  const done = job('7', { state: 'finished', finished_at: NOW - 60, fetched_at: null, tasks_running: 0, tasks_queued: 0 });
  const r = { ...rec(done), fetch_failed_at: NOW - 30 };
  assert.match(ui.statusBar(summarize(r)).text, /not fetched · retrying/);
  const closed = summarize({ ...r, session_closed: NOW - 100 });
  assert.equal(closed.kind, 'session');
  assert.ok(ui.notices(closed).some(n => n.key.startsWith('session:') && /fetched once you open it/.test(n.text)));
});

test('hand-edited text fields stay text (review X2-18)', () => {
  const m = summarize(rec(job('1', { description: 42, summary: ['a'] })));
  assert.doesNotThrow(() => ui.pickEntries(m));
  assert.equal(typeof m.active[0].job.description, 'string');
});

console.log(failures ? `${failures} failed` : 'all passed');
process.exitCode = failures ? 1 : 0;
