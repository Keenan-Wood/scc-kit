// The dashboard's own logic (src/scc_kit/data/engine/scc-dashboard.html), run in Node: the page
// is rewritten only every few minutes, so its watcher status must not go stale between rewrites.
//   node vscode/test/dashboard.test.js
'use strict';
const fs = require('fs');
const path = require('path');
const assert = require('assert');

const page = fs.readFileSync(path.join(__dirname, '..', '..', 'src', 'scc_kit', 'data', 'engine', 'scc-dashboard.html'), 'utf8');
/** @param {string} name */
function source(name) {          // a top-level function of the page's script, by name
  const m = page.match(new RegExp(`\\nfunction ${name}\\([^)]*\\) \\{[^\\n]*\\}[^\\n]*\\n`))   // on one line
    || page.match(new RegExp(`\\nfunction ${name}\\([^)]*\\) \\{[\\s\\S]*?\\n\\}\\n`));
  assert(m, `${name} not found in the dashboard template`);
  return m[0];
}
/** @param {string} name */
function fn(name) { return new Function(`${source(name)}; return ${name};`)(); }

let failed = 0;
/** @param {string} name @param {() => void} f */
function test(name, f) {
  try { f(); console.log(`ok   ${name}`); } catch (e) { failed++; console.log(`FAIL ${name}\n  ${e}`); }
}

const watcherAlive = fn('watcherAlive');
const T = 1_800_000_000;          // the browser's "now"
// as jobs.py writes them: HEARTBEAT_MAX = 120, PAGE_MAX = DERIVED_EVERY (300) + TICK (30) + 180
const page_at = (written, heartbeatAge) => ({ generated: T - written, heartbeat: T - written - heartbeatAge,
  heartbeat_max: 120, page_max: 510 });

test('a page written 200 s ago, with a heartbeat fresh then: running', () => {
  assert.strictEqual(watcherAlive(page_at(200, 5), T), true);     // (the old check said "not running")
});
test('a page written 200 s ago, with a heartbeat 150 s old then: not running', () => {
  assert.strictEqual(watcherAlive(page_at(200, 150), T), false);
});
test('a page written 600 s ago: not running (a live watcher rewrites it within 330 s)', () => {
  assert.strictEqual(watcherAlive(page_at(600, 5), T), false);
});
test("a page written 330 s ago, with WSL's clock 150 s behind the browser's: running", () => {
  assert.strictEqual(watcherAlive(page_at(480, 5), T), true);
});
test('a page just written by a live watcher: running', () => {
  assert.strictEqual(watcherAlive(page_at(0, 30), T), true);
});
test('no heartbeat at all: not running', () => {
  assert.strictEqual(watcherAlive({ ...page_at(10, 0), heartbeat: null }, T), false);
});

// The footer's polling text (waitPolls), from the page's own helpers
const helpers = ['dur', 'every', 'waitPolls'].map(source).join('');
const pad = (page.match(/\nconst pad = [^\n]*\n/) || [''])[0];
const waitPolls = (/** @type {object} */ P, gpu = true) => new Function('P', 'gpu', `${pad}${helpers}; return waitPolls(gpu);`)(P, gpu);
test('the footer follows polling.queue_sec', () => {
  assert.strictEqual(waitPolls({ queue_s: 1800, min_s: 300, fast_s: 600 }, false), '30 min while a job waits to start');   // no GPU jobs
  assert.strictEqual(waitPolls({ queue_s: 60, min_s: 300, fast_s: 600 }),
    'minute while a job waits to start (every 5 min after 10 min), less often if your running jobs hold the GPUs it needs');
  assert.strictEqual(waitPolls({ queue_s: 1800, min_s: 300, fast_s: 600 }), '30 min while a job waits to start, less often if your running jobs hold the GPUs it needs');
  assert.strictEqual(waitPolls({ queue_s: 90, min_s: 300, fast_s: 600 }),
    '1m 30s while a job waits to start (every 5 min after 10 min), less often if your running jobs hold the GPUs it needs');
});

// Peak memory, as jobs.py picks it: GPU jobs their largest process's resident memory, since their
// virtual size counts the address space CUDA reserves; others, and usage kept from before, vmem_max
const memFns = new Function(`${pad}${['dur', 'bytes', 'usageLine', 'rssMem', 'taskMem'].map(source).join('')}; return { usageLine, taskMem };`)();
const GB = 1024 ** 3;
test('usage: a GPU job shows its largest process, others their virtual peak', () => {
  const base = { wall_max: 600, hrt: 3600, cores_used: null, wait: null, vmem_max: 60 * GB, rss_max: 2 * GB };
  assert.strictEqual(memFns.usageLine({ ...base, mem_peak: 2 * GB, mem_kind: 'rss' }),
    'longest 10m 00s of h_rt 1h 00m · peak mem 2.0 GB (largest process)');
  assert.strictEqual(memFns.usageLine({ ...base, mem_peak: 60 * GB, mem_kind: 'vmem' }), 'longest 10m 00s of h_rt 1h 00m · peak mem 60.0 GB');
  assert.strictEqual(memFns.usageLine(base), 'longest 10m 00s of h_rt 1h 00m · peak mem 60.0 GB');        // kept by 1.3.3
  assert.strictEqual(memFns.usageLine({ ...base, mem_peak: null, mem_kind: 'rss' }), 'longest 10m 00s of h_rt 1h 00m');
});
test('task memory: the largest process for GPU jobs, maxvmem for others', () => {
  const t = { maxvmem: '60.000G', rss: 2 * GB };
  assert.strictEqual(memFns.taskMem({ gpus: 1 }, t), '2.0 GB');
  assert.strictEqual(memFns.taskMem({ gpus: 0 }, t), '60.000G');
  assert.strictEqual(memFns.taskMem({ gpus: 1 }, { maxvmem: '60.000G' }), '');                      // never vmem instead
  assert.strictEqual(memFns.taskMem({ gpus: 1, usage: { mem_peak: 2 * GB, mem_kind: 'rss' } }, t), '2.0 GB');
  // usage recorded by 1.3.3 (no mem_peak): its line shows the virtual peak, and so do its tasks
  assert.strictEqual(memFns.taskMem({ gpus: 1, usage: { vmem_max: 60 * GB } }, t), '60.000G');
});

console.log(failed ? `${failed} failed` : 'all passed');
process.exit(failed ? 1 : 0);
