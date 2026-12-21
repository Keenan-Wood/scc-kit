// @ts-check
'use strict';
/**
 * View model of the SCC job record (.scc/jobs.json, written by scc_kit/jobs.py).
 * Pure functions with no vscode import, so the tests run under plain Node.
 * The rules mirror scc_kit/jobs.py (status, next_due, HEARTBEAT_MAX).
 */

/**
 * @typedef {{state?: string, host?: string, queue?: string, start?: number, end?: number,
 *   exit?: number, wall?: number, maxvmem?: string, cpu?: number, slots?: number, why?: string}} Task
 * @typedef {{id: string, name: string, script: string, submitted: number,
 *   expected_s: number, start: number|null, expected_end: number, state: string,
 *   ntasks: number, tasks_running: number, tasks_queued: number, last_seen?: number|null,
 *   finished_at: number|null, fetched_at: number|null, hrt?: string, slots?: number,
 *   gpus?: number, buyin?: boolean, summary?: string, description?: string, tasks?: Record<string, Task>,
 *   acct?: {ok: number, failed: number, stopped?: number, at: number}, acct_error?: string,
 *   acct_pending?: boolean, acct_tries?: number,
 *   usage?: Record<string, number|string|null>, advice?: string[], cancelled_at?: number}} Job
 * @typedef {{jobs: Record<string, Job>, last_auto_poll?: number,
 *   last_checked?: number|null, session_closed?: number|null,
 *   fetch_failed_at?: number, fetch_error?: string}} JobRecord
 * @typedef {{queueSec: number, longMin: number, sharedGpus: number}} Polling  QUEUE_POLL_SEC, LONG_POLL_MIN, SHARED_GPUS
 * @typedef {'queue'|'end'|'long'|'cancel'|'acct'} PollReason
 *
 * @typedef {'error'|'running'|'queued'|'cancelling'|'fetching'|'done'|'cancelled'} Phase
 *   cancelling: qdel sent, still in the queue; cancelled: finished after a qdel, fetched.
 * @typedef {{job: Job, phase: Phase, total: number, done: number, running: number,
 *   queued: number, ok: number|null, failed: number, stopped: number, left: number, frac: number,
 *   timeBased: boolean}} JobView
 *   left: seconds to the expected end (negative = overdue); frac: progress 0..1,
 *   by tasks for arrays, by elapsed/expected time for single jobs (timeBased).
 *   stopped: tasks that saved their work and exited RESUME_EXIT before h_rt (resubmit).
 * @typedef {'unreadable'|'error'|'session'|'cancelling'|'running'|'queued'|'stopped'|'fetching'|'done'|'idle'} Kind
 * @typedef {{kind: Kind, subject: JobView[], active: JobView[], recent: JobView[],
 *   watcher: boolean, sessionClosed: number|null, lastChecked: number|null,
 *   nextDue: number|null, pollReason: PollReason|null, now: number, empty: boolean,
 *   pending: JobView[], needsWatcher: boolean, fetchFailing: boolean, unreadable: string|null}} Model
 *   unreadable: why .scc/jobs.json couldn't be read (the last good state is shown with it);
 *   fetchFailing: the watcher's fetches of finished jobs are failing (it retries).
 *   kind: what the status bar leads with; subject: the jobs it is about;
 *   sessionClosed: when the watcher found the SCC session closed (null = not known closed).
 */

// s: older heartbeat = watcher gone. jobs.py uses max(120, 4 x its 30 s tick); the extra minute
// covers WSL's clock drifting from Windows' after sleep (the heartbeat is a WSL timestamp).
const HEARTBEAT_MAX = 180;
const LEAD = 240;           // s: 5-minute polling starts this long before an expected end
const MIN_INTERVAL = 300;   // s: polling interval near an expected end
const QUEUE_FAST = 600;     // s: a waiting job is checked every queueSec this long after submit
const POLLING = { queueSec: 60, longMin: 15, sharedGpus: 2 };   // defaults, as in scc_jobs.py
const RECENT = 86400;       // s: finished jobs stay listed this long once fetched
const RESTART_GAP = 600;    // s: at most one automatic watcher start per 10 minutes

/** @param {Job} j @param {number} now @returns {JobView} */
function jobView(j, now) {
  const total = Math.max(1, j.ntasks || 1);
  const finished = j.state === 'finished';
  const running = finished ? 0 : j.tasks_running || 0;
  const queued = finished ? 0 : j.tasks_queued || 0;
  const tasks = Object.values(j.tasks || {});
  const cancelled = Boolean(j.cancelled_at);
  // tasks killed by a qdel exit nonzero, but they didn't fail: don't count them
  const failed = cancelled ? 0 : j.acct ? j.acct.failed : tasks.filter(t => t.state === 'failed').length;
  const stopped = cancelled ? 0 : j.acct ? j.acct.stopped || 0 : tasks.filter(t => t.state === 'stopped').length;

  /** @type {Phase} */
  let phase;
  if (finished) phase = !j.fetched_at ? 'fetching' : cancelled ? 'cancelled' : 'done';
  else if (cancelled) phase = 'cancelling';
  else if (j.state.includes('E')) phase = 'error';
  else if (running > 0) phase = 'running';
  else phase = 'queued';

  const timeBased = total === 1;
  const done = finished ? total : Math.max(0, total - running - queued);
  let frac = 0;
  if (finished) frac = 1;
  else if (!timeBased) frac = done / total;
  else if (j.start) frac = clamp((now - j.start) / Math.max(1, j.expected_s), 0, 0.99);

  return {
    job: j, phase, total, done, running, queued, failed, stopped, frac, timeBased,
    ok: j.acct ? j.acct.ok : null,
    left: (j.expected_end || now) - now,
  };
}

/**
 * @param {JobRecord|null} rec
 * @param {{now: number, heartbeat: number|null, seen: Set<string>, polling?: Polling,
 *   unreadable?: string|null}} o
 *   seen: ids of finished jobs already looked at (their results no longer lead);
 *   unreadable: the record couldn't be read (rec is then the last good one, or null).
 * @returns {Model}
 */
function summarize(rec, o) {
  const now = o.now;
  const jobs = jobsOf(rec).sort((a, b) => (a.submitted || 0) - (b.submitted || 0));
  const active = jobs.filter(j => j.state !== 'finished').map(j => jobView(j, now));
  const recent = jobs
    .filter(j => j.state === 'finished' && (!j.fetched_at || now - (j.finished_at || 0) < RECENT))
    .sort((a, b) => (b.finished_at || 0) - (a.finished_at || 0))
    .map(j => jobView(j, now));
  const unseen = recent.filter(v => !o.seen.has(v.job.id));
  // finished, but not fetched yet (or its accounting record not written yet): the watcher is
  // still needed for these, as watch_loop in jobs.py keeps running for them (review X-M1)
  const pending = jobs.filter(j => j.state === 'finished' && (!j.fetched_at || j.acct_pending)).map(j => jobView(j, now));
  const sessionClosed = (rec && rec.session_closed) || null;

  /** @type {[Kind, JobView[]][]} first non-empty case wins */
  const cases = [
    ['error', [...active.filter(v => v.phase === 'error'), ...unseen.filter(v => v.failed > 0)]],
    ['session', sessionClosed ? [...active, ...pending] : []],   // finished, unfetched jobs wait too (X2-8)
    ['cancelling', active.length && active.every(v => v.phase === 'cancelling') ? active : []],
    ['running', active.some(v => v.phase === 'running') ? active : []],
    ['queued', active],
    ['stopped', unseen.filter(v => v.phase === 'done' && v.stopped > 0)],   // resubmit to continue
    ['fetching', recent.filter(v => v.phase === 'fetching')],
    ['done', unseen],                 // includes cancelled jobs (shown as cancelled)
  ];
  const [kind, subject] = o.unreadable ? ['unreadable', []] : cases.find(([, s]) => s.length) || ['idle', []];

  return {
    kind: /** @type {Kind} */ (kind), subject, active, recent, sessionClosed, now, pending,
    unreadable: o.unreadable || null,
    fetchFailing: Boolean(rec && rec.fetch_failed_at) && pending.length > 0,
    needsWatcher: active.length > 0 || pending.length > 0,
    watcher: o.heartbeat != null && now - o.heartbeat < HEARTBEAT_MAX,
    lastChecked: (rec && rec.last_checked) || null,
    ...nextPoll(rec, o.polling || POLLING, now),
    empty: jobs.length === 0,
  };
}

/**
 * Start the watcher automatically? Jobs are active but no heartbeat is fresh: after a
 * restart, or when sleep or hibernation shut WSL down. At most once per RESTART_GAP.
 * @param {Model} m @param {number|null} lastTry when we last tried (s) @param {boolean} enabled
 */
function shouldStartWatcher(m, lastTry, enabled) {
  return enabled && m.needsWatcher && !m.watcher
    && (lastTry == null || m.now - lastTry >= RESTART_GAP);
}

/** In the queue and able to start (not started, held, in error or being cancelled),
 *  as waiting() in scc_jobs.py. @param {Job} j */
function waiting(j) {
  return j.state !== 'finished' && !j.tasks_running && !j.cancelled_at
    && !j.state.includes('E') && !j.state.includes('h');
}

const RUNNING = ['r', 't', 'Rr', 'Rt'];      // as RUNNING_STATES in jobs.py
/** The shared GPU queues, as scc_info.SHARED_GPU_QUEUES (tests/test_contract.py keeps them equal) */
const SHARED_GPU_QUEUES = ['a40', 'a100', 'h200', 'k40', 'l40s', 'p100', 'rp6k', 'v100'];
const HELD_POLL = 900;                        // as HELD_POLL in jobs.py

/**
 * GPUs your running tasks hold in your share of the shared GPU queues: tasks on those queues (or
 * whose queue isn't known); not a job asking for more than the share or a buy-in job (as
 * share_held() in jobs.py). @param {Job[]} active @param {number} shared
 */
function shareHeld(active, shared) {
  let held = 0;
  for (const k of active) {
    const g = k.gpus || 0;
    if (g <= 0 || g > shared || k.buyin) continue;
    const running = Object.values(k.tasks || {}).filter(r => RUNNING.includes(r.state || ''));
    const n = running.length ? running.filter(r => r.queue == null || SHARED_GPU_QUEUES.includes(r.queue)).length
      : (k.tasks_running || 0);
    held += g * n;
  }
  return held;
}

/**
 * A waiting GPU job unlikely to start before one of your running jobs ends: its GPUs and those
 * your running tasks hold exceed your share. Only once seen in the queue, and only when every GPU
 * record has buyin (1.3.1 on) (as held_back() in jobs.py).
 * @param {Job} j @param {Job[]} active @param {number} shared
 */
function heldBack(j, active, shared) {
  const need = j.gpus || 0;
  if (need <= 0 || need > shared || j.buyin || !j.last_seen) return false;
  if (active.some(k => k.gpus && !('buyin' in k))) return false;   // recorded before 1.3.1
  const held = shareHeld(active, shared);
  return held > 0 && held + need > shared;
}

/**
 * Next automatic poll and why, as next_poll() in jobs.py: the earliest of every
 * queueSec while a job waits and isn't held back (for QUEUE_FAST after its submit, then every 5 min or queueSec if longer), every
 * 5 min from LEAD before the earliest expected end, and
 * every longMin; all from the last automatic poll. A closed session slows it to 5 min.
 * @param {JobRecord|null} rec @param {Polling} p @param {number} now
 * @returns {{nextDue: number|null, pollReason: PollReason|null}}
 */
function nextPoll(rec, p, now) {
  const active = jobsOf(rec).filter(j => j.state !== 'finished');
  if (!rec) return { nextDue: null, pollReason: null };
  const last = rec.last_auto_poll || 0;
  if (!active.length) {
    return jobsOf(rec).some(j => j.acct_pending)
      ? { nextDue: Math.max(last + MIN_INTERVAL, now), pollReason: 'acct' } : { nextDue: null, pollReason: null };
  }
  const queueS = Math.max(30, p.queueSec);
  const end = Math.min(...active.map(j => j.expected_end)) - LEAD;
  /** @type {[number, PollReason][]} */
  const options = [[Math.max(end, last + MIN_INTERVAL), 'end']];
  if (p.longMin > 0) options.push([last + p.longMin * 60, 'long']);
  const shared = p.sharedGpus == null ? POLLING.sharedGpus : p.sharedGpus;
  const waits = active.filter(j => waiting(j) && !heldBack(j, active, shared));
  if (p.longMin <= 0 && active.some(j => waiting(j) && heldBack(j, active, shared))) options.push([last + HELD_POLL, 'long']);
  if (waits.length) {
    const fresh = waits.some(j => now - (j.submitted || 0) < QUEUE_FAST);
    options.push([last + (fresh ? queueS : Math.max(queueS, MIN_INTERVAL)), 'queue']);
  }
  const cancelled = active.filter(j => j.cancelled_at).map(j => /** @type {number} */ (j.cancelled_at));
  if (cancelled.length) options.push([Math.max(Math.min(...cancelled) + 120, last + queueS), 'cancel']);
  let [due, why] = options.reduce((a, b) => (b[0] < a[0] ? b : a));
  if (rec.session_closed) due = Math.max(due, last + MIN_INTERVAL);
  return { nextDue: Math.max(due, now), pollReason: why };   // overdue (never polled) = now
}

// ---------------------------------------------------------------- formatting
/** @param {number} x @param {number} lo @param {number} hi */
function clamp(x, lo, hi) { return Math.min(hi, Math.max(lo, x)); }

/** Duration, compact: "<1m", "18m", "2h 05m". @param {number} s */
function dur(s) {
  const m = Math.round(Math.max(0, s) / 60);
  if (s < 60) return '<1m';
  if (m < 60) return `${m}m`;
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`;
}

/** Relative time: "in 18m", "3m ago", "just now". @param {number} t @param {number} now */
function rel(t, now) {
  const d = t - now;
  if (Math.abs(d) < 60) return 'just now';
  return d > 0 ? `in ${dur(d)}` : `${dur(-d)} ago`;
}

/** Clock time "14:02", with the date if not today: "Dec 8 14:02". @param {number} t @param {number} now */
function clock(t, now) {
  const d = new Date(t * 1000);
  const hm = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
  if (d.toDateString() === new Date(now * 1000).toDateString()) return hm;
  return `${d.toLocaleString(undefined, { month: 'short' })} ${d.getDate()} ${hm}`;   // the user's locale
}

/** Parse watch.heartbeat ("1796777672.45") or null. @param {string} text */
function parseHeartbeat(text) {
  const v = parseFloat(text);
  return Number.isFinite(v) ? v : null;
}

/** QUEUE_POLL_SEC and LONG_POLL_MIN from an old tools/scc.conf, with the kit's defaults.
 *  @param {string} text @returns {Polling} */
function parsePolling(text) {
  /** @param {string} key @param {number} dflt */
  const num = (key, dflt) => {
    const m = new RegExp(`^${key}=["']?(\\d+(?:\\.\\d+)?)`, 'm').exec(text);
    return m ? parseFloat(m[1]) : dflt;
  };
  return { queueSec: num('QUEUE_POLL_SEC', POLLING.queueSec), longMin: num('LONG_POLL_MIN', POLLING.longMin),
    sharedGpus: num('SHARED_GPUS', POLLING.sharedGpus) };
}

/** The polling rates from `scc config show --json` values, with the kit's defaults.
 * @param {Record<string, unknown>|undefined} values @returns {Polling} */
function pollingFrom(values) {
  const v = values || {};
  const num = (/** @type {string} */ k, /** @type {number} */ d) => (typeof v[k] === 'number' ? /** @type {number} */ (v[k]) : d);
  return { queueSec: num('polling.queue_sec', POLLING.queueSec), longMin: num('polling.long_min', POLLING.longMin),
    sharedGpus: num('limits.shared_gpus', POLLING.sharedGpus) };
}

/** The record's jobs, each with a string state: a hand-edited or partly written record must not
 *  stop the status bar (an entry without one shows as 'unknown').
 *  @param {JobRecord|null} rec @returns {Job[]} */
function jobsOf(rec) {
  const raw = rec && typeof rec === 'object' && rec.jobs && typeof rec.jobs === 'object' ? rec.jobs : {};
  return Object.entries(raw)
    .filter(([, j]) => j && typeof j === 'object')
    .map(([id, j]) => ({ ...j, id: String(j.id ?? id), name: String(j.name ?? id),
      state: typeof j.state === 'string' ? j.state : 'unknown',
      // hand-edited records: text fields stay text (review X2-18)
      ...(j.summary != null ? { summary: String(j.summary) } : {}),
      ...(j.description != null ? { description: String(j.description) } : {}) }));
}

/** Whether a workspace-relative path is a job script or spec the kit may submit: jobs/NAME.sh or
 *  jobs/NAME.py (a spec is Python the kit runs, so nothing else qualifies). @param {string} rel */
function isJobPath(rel) {
  // plain names only: VS Code would also expand ${...} in a task argument (review L12)
  return /^jobs\/[A-Za-z0-9][A-Za-z0-9._-]*\.(sh|py)$/.test(rel);
}

/** The JSON object a command printed, even after banner lines from a login profile: the last line
 *  that starts with '{' (or the whole text). null if none parses. @param {string} text */
function lastJson(text) {
  const lines = String(text).split(/\r?\n/);
  for (let i = lines.length - 1; i >= 0; i--) {
    if (!lines[i].trimStart().startsWith('{')) continue;
    try { return JSON.parse(lines.slice(i).join('\n')); } catch { /* try an earlier line */ }
  }
  try { return JSON.parse(text); } catch { return null; }
}

/** The submit picker's items, the safe choice active: Enter after an unexpected picker doesn't
 *  submit. @param {{script: string, to?: string, points: string[], warnings: string[]}} check */
function submitChoices(check) {
  return {
    yes: { label: '$(cloud-upload) Submit', description: check.to ? `copy to ${check.to} and qsub` : 'copy the project to the SCC and qsub' },
    no: { label: "$(close) Don't submit", description: 'nothing is uploaded' },
    active: 'no',
  };
}

/** Whether version a (1.2.3) is newer than b. @param {string} a @param {string} b */
function newerVersion(a, b) {
  const n = (/** @type {string} */ v) => v.split(/[.+-]/).slice(0, 3).map(x => parseInt(x, 10) || 0);
  const [x, y] = [n(a), n(b)];
  for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  return false;
}

module.exports = {
  HEARTBEAT_MAX, jobView, summarize, nextPoll, waiting, heldBack, shouldStartWatcher, dur, rel, clock,
  parseHeartbeat, parsePolling, pollingFrom, jobsOf, isJobPath, lastJson, submitChoices, newerVersion,
};
