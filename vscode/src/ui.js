// @ts-check
'use strict';
/**
 * What the extension shows, built from the view model (model.js): status bar text,
 * tooltip markdown, quick pick entries and notifications. Plain data, no vscode import.
 */
const { dur, rel, clock } = require('./model');

/** @typedef {import('./model').Model} Model @typedef {import('./model').JobView} JobView */

/** Commands the tooltip may link to (also the MarkdownString's trusted list). */
const CMD = {
  jobs: 'scc.showJobs', session: 'scc.openSession', refresh: 'scc.refresh',
  dashboard: 'scc.openDashboard', status: 'scc.status', watch: 'scc.watch', cancel: 'scc.cancelJob',
  newJob: 'scc.newJob', settings: 'scc.openSettings', fetch: 'scc.fetch',
};

const ICON = {
  error: '$(error)', session: '$(lock)', running: '$(server-process)', queued: '$(clock)',
  fetching: '$(cloud-download)', done: '$(pass)', idle: '$(server)', failed: '$(warning)',
  cancelling: '$(circle-slash)', cancelled: '$(circle-slash)', stopped: '$(debug-pause)',
};
const NO_WATCHER = '$(debug-disconnect)';
/** Why the watcher polls when it does (model.nextPoll; as POLL_REASONS in jobs.py). */
const POLL_REASON = {
  queue: 'often while a job waits to start', end: 'every 5 min near an expected end',
  long: 'routine check', cancel: 'a cancelled job is leaving',
  acct: "a finished job's accounting record isn't written yet",
};
const BAR = 10;

// ---------------------------------------------------------------- helpers
/** @param {JobView[]} vs */
const label = vs => (vs.length === 1 ? plain(vs[0].job.name) : `${vs.length} jobs`);

/** Text from the record for the status bar and pickers, where $(name) would render an icon
 *  (review L14): a zero-width space keeps it literal. @param {unknown} s */
function plain(s) {
  return String(s ?? '').replace(/\$\(/g, '$\u200b(');
}

/** Text from the record inside a markdown code span: no backslash escapes (they'd show), no
 *  backticks. @param {unknown} s */
function code(s) {
  return '`' + String(s ?? '').replace(/`/g, "'") + '`';
}
/** @param {JobView[]} vs @param {(v: JobView) => number} f */
const sum = (vs, f) => vs.reduce((n, v) => n + f(v), 0);
/** @param {number} n @param {string} word */
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** "12/40" for arrays, "" for single jobs. @param {JobView[]} vs */
function taskCount(vs) {
  const total = sum(vs, v => v.total);
  return total > 1 ? `${sum(vs, v => v.done)}/${total}` : '';
}

/** "~18m" / "overdue 6m" until the last of these jobs should end. @param {JobView[]} vs */
function timeLeft(vs) {
  const left = Math.max(...vs.map(v => v.left));
  return left >= 0 ? `~${dur(left)}` : `overdue ${dur(-left)}`;
}

/** @param {number} frac */
const bar = frac => {
  const n = Math.round(Math.min(1, Math.max(0, frac)) * BAR);
  return '▰'.repeat(n) + '▱'.repeat(BAR - n);
};

/** Escape text from the record for markdown (no links, icons or HTML from job text). @param {unknown} s */
function esc(s) {
  return String(s ?? '').replace(/[\\`*_{}[\]()#+\-.!|<>~$&]/g, ch => '\\' + ch);
}

/** Icon for one job. @param {JobView} v */
function jobIcon(v) {
  if (v.phase === 'done' && v.failed > 0) return ICON.failed;
  if (v.phase === 'done' && v.stopped > 0) return ICON.stopped;
  return ICON[v.phase];
}

/** Short state words, e.g. "12/40 · ~18m", "finished 3h ago · 40 ok, 2 failed". @param {JobView} v @param {number} now */
function jobBrief(v, now) {
  const j = v.job;
  switch (v.phase) {
    case 'error': return `error state ${j.state}`;
    case 'queued': return j.state === 'hqw' ? 'held' : 'queued';
    case 'running': return [taskCount([v]), timeLeft([v])].filter(Boolean).join(' · ');
    case 'cancelling': return 'cancelling';
    default: {
      const cancelled = Boolean(j.cancelled_at);
      const res = j.acct && cancelled ? `${j.acct.ok} ok before cancel`
        : j.acct ? [`${j.acct.ok} ok`, j.acct.stopped ? `${j.acct.stopped} stopped` : '',
          j.acct.failed ? `${j.acct.failed} failed` : ''].filter(Boolean).join(', ')
          : j.acct_error ? 'no accounting record yet' : '';
      const verb = cancelled ? 'cancelled' : 'finished';
      const when = j.finished_at ? `${verb} ${rel(j.finished_at, now)}` : verb;
      return [when, v.phase === 'fetching' ? 'fetching' : res].filter(Boolean).join(' · ');
    }
  }
}

// ---------------------------------------------------------------- status bar
/**
 * @param {Model} m
 * @returns {{text: string, tone: 'error'|'warning'|null, a11y: string}}
 */
function statusBar(m) {
  const s = m.subject;
  const name = label(s);
  /** @type {[string, string, 'error'|'warning'|null, string]} icon, words, tone, spoken */
  let out;
  switch (m.kind) {
    case 'unreadable':
      out = ['$(warning)', 'job record unreadable', 'warning',
        'the job record .scc/jobs.json can\'t be read; scc status says why'];
      break;
    case 'error': {
      const failed = sum(s, v => v.failed);
      // an error state in the queue (Eqw) needs the user too: say it alongside failures (L6)
      const states = s.filter(v => v.phase === 'error').map(v => plain(v.job.state));
      const words = [failed ? `${failed} failed` : '', ...states].filter(Boolean).join(' · ');
      out = [ICON.error, `${name} ${words}`, 'error',
        [failed ? `${name}: ${plural(failed, 'task')} failed` : '', states.length ? `${states.length} job(s) in error state ${states.join(' ')}` : '']
          .filter(Boolean).join('; ')];
      break;
    }
    case 'session': {
      out = [ICON.session, [name, taskCount(s), '· log in'].filter(Boolean).join(' '), 'warning',
        `${name} active but the SCC session is closed: open a session so polling can continue`];
      break;
    }
    case 'running': {
      const tc = taskCount(s);
      const tl = timeLeft(s);
      out = [ICON.running, [name, tc, '·', tl].filter(Boolean).join(' '), null,
        `${name} running${tc ? `, ${tc.replace('/', ' of ')} tasks done` : ''}, ` +
        (tl.startsWith('~') ? `about ${tl.slice(1)} left` : tl)];
      break;
    }
    case 'queued':
      out = [ICON.queued, `${name} queued`, null, `${name} waiting in the queue`];
      break;
    case 'cancelling':
      out = [ICON.cancelling, `${name} cancelling`, null, `${name} being cancelled`];
      break;
    case 'stopped': {
      const n = sum(s, v => v.stopped);
      out = [ICON.stopped, `${name} ${n} stopped · resubmit`, 'warning',
        `${name}: ${plural(n, 'task')} saved and stopped before the time limit; resubmit to continue`];
      break;
    }
    case 'fetching':
      out = m.watcher && m.fetchFailing
        ? [ICON.fetching, `${name} done · not fetched · retrying`, 'warning',
          `${name} finished; fetching its results failed and the watcher retries`]
        : m.watcher
          ? [ICON.fetching, `${name} done · fetching`, null, `${name} finished, fetching results`]
          : [ICON.fetching, `${name} done · not fetched`, 'warning',
            `${name} finished; its results aren't fetched because the watcher isn't running`];
      break;
    case 'done': {
      if (s.every(v => v.phase === 'cancelled')) {
        out = [ICON.cancelled, `${name} cancelled`, null, `${name} cancelled`];
        break;
      }
      const ok = s.every(v => v.ok != null) ? sum(s, v => v.ok || 0) : null;
      const words = ok != null ? `${ok} ok` : 'done';
      out = [ICON.done, `${name} ${words}`, null, `${name} finished${ok != null ? `, ${ok} tasks ok` : ''}`];
      break;
    }
    default:
      out = [ICON.idle, '', null, m.empty ? 'no tracked jobs' : 'no active jobs'];
  }
  const [icon, words, tone, spoken] = out;
  const stale = m.needsWatcher && !m.watcher;
  return {
    text: [icon, words, stale ? NO_WATCHER : ''].filter(Boolean).join(' '),
    tone,
    a11y: `SCC: ${spoken}${stale ? '; the watcher is not running' : ''}`,
  };
}

// ---------------------------------------------------------------- tooltip
/** Markdown lines for one active job. @param {JobView} v @param {number} now */
function activeBlock(v, now) {
  const j = v.job;
  const state = v.phase === 'error' ? `**error state ${esc(j.state)}**` : jobBrief(v, now).split(' · ')[0];
  const cancel = v.phase === 'cancelling' ? ''
    : ` · [$(circle-slash) Cancel](command:${CMD.cancel}?${encodeURIComponent(JSON.stringify([j.id]))})`;
  const lines = [`${jobIcon(v)} **${esc(j.name)}** · ${code(j.id)} · ${v.phase === 'running' ? 'running' : state}${cancel}`];

  let counts;
  if (v.total > 1) counts = `${v.done}/${v.total} tasks · ${v.running} running · ${v.queued} queued`;
  else if (j.start) counts = `${Math.round(v.frac * 100)}% of expected time (est.)`;
  else counts = 'waiting to start';
  lines.push(`\`${bar(v.frac)}\` ${counts}`);

  const when = j.start ? `started ${clock(j.start, now)}` : `submitted ${clock(j.submitted, now)}`;
  const end = v.left >= 0 ? `ends ~${clock(j.expected_end, now)} (${rel(j.expected_end, now)})`
    : `**overdue by ${dur(-v.left)}**`;
  const res = [j.slots ? plural(j.slots, 'core') : '', j.gpus ? plural(j.gpus, 'GPU') : ''];
  lines.push([when, end, ...res].filter(Boolean).join(' · '));
  if (j.summary) lines.push(`*${esc(j.summary)}*`);
  return lines.join('  \n');
}

/** @param {Model} m @param {string} project @returns {string} markdown */
function tooltip(m, project) {
  const now = m.now;
  const checked = m.lastChecked ? `checked ${rel(m.lastChecked, now)}` : 'not checked yet';
  const parts = [`**SCC · ${esc(project)}** · ${checked}`];

  if (m.unreadable) {
    parts.push(`$(warning) **The job record \`.scc/jobs.json\` can't be read** (${esc(m.unreadable)}). `
      + 'Shown: the last state read. `scc status` says what to do.');
  }
  if (m.empty) parts.push('No tracked jobs yet. Make one with *SCC: New Job*, then submit it with *SCC: Submit Job Script* (Ctrl+Alt+S).');
  else if (!m.active.length && !m.recent.length) parts.push('No active or recent jobs.');

  const MAX_ACTIVE = 4, MAX_RECENT = 5;
  for (const v of m.active.slice(0, MAX_ACTIVE)) parts.push(activeBlock(v, now));
  if (m.active.length > MAX_ACTIVE) parts.push(`+${m.active.length - MAX_ACTIVE} more active, see [Jobs](command:${CMD.jobs})`);
  if (m.recent.length) {
    parts.push(m.recent.slice(0, MAX_RECENT)
      .map(v => `${jobIcon(v)} **${esc(v.job.name)}** · ${code(v.job.id)} · ${jobBrief(v, now)}`)
      .join('  \n'));
  }

  const status = [];
  if (m.sessionClosed && (m.active.length || m.pending.length)) {
    status.push(`$(lock) **SCC session closed**, polling and fetching paused · [Open session](command:${CMD.session})`);
  }
  if (m.watcher) {
    const why = m.pollReason ? ` · ${POLL_REASON[m.pollReason]}` : '';
    status.push(`$(eye) watcher running${m.nextDue ? ` · next poll ${clock(m.nextDue, now)} (${rel(m.nextDue, now)})${why}` : ''}`);
  } else if (m.needsWatcher) {
    status.push(`${NO_WATCHER} watcher not running · [Start watching](command:${CMD.watch})`);
  }
  if (status.length) parts.push(status.join('  \n'));

  parts.push([
    `[$(list-unordered) Jobs](command:${CMD.jobs})`,
    `[$(key) Open session](command:${CMD.session})`,
    `[$(refresh) Refresh](command:${CMD.refresh})`,
    `[$(globe) Dashboard](command:${CMD.dashboard})`,
  ].join(' &nbsp; '));
  return parts.join('\n\n---\n\n');
}

// ---------------------------------------------------------------- quick pick
/**
 * @typedef {{separator: string} |
 *   {label: string, description?: string, detail?: string, job?: string, command?: string,
 *    cancellable?: boolean}} PickEntry
 *   cancellable: an active job the picker offers a Cancel button for.
 */

/** @param {Model} m @returns {PickEntry[]} */
function pickEntries(m) {
  const now = m.now;
  /** @param {JobView} v @returns {PickEntry} */
  const jobEntry = v => {
    const detail = v.job.summary || (v.job.description || '').split('\n')[0];
    return {
      label: `${jobIcon(v)} ${plain(v.job.name)}`,
      description: `${plain(v.job.id)} · ${jobBrief(v, now)}`,
      ...(detail ? { detail: plain(detail) } : {}),
      job: v.job.id,
      ...(v.job.state !== 'finished' && v.phase !== 'cancelling' ? { cancellable: true } : {}),
    };
  };
  const session = { label: '$(key) Open session (password + Duo)', command: CMD.session };
  const watch = { label: '$(eye) Start watching jobs', description: 'polls and fetches automatically', command: CMD.watch };

  /** @type {PickEntry[]} */
  const out = [];
  const waiting = m.sessionClosed && (m.active.length || m.pending.length);
  if (waiting) out.push(session);
  if (m.active.length) out.push({ separator: 'Active' }, ...m.active.map(jobEntry));
  if (m.recent.length) out.push({ separator: 'Recent' }, ...m.recent.map(jobEntry));
  out.push({ separator: 'Actions' });
  if (m.needsWatcher && !m.watcher) out.push(watch);
  if (!waiting) out.push(session);
  out.push(
    { label: '$(add) New job…', description: 'the job wizard (scc new)', command: CMD.newJob },
    { label: '$(refresh) Refresh queue', description: 'contacts the SCC', command: CMD.refresh },
    { label: '$(globe) Open dashboard', command: CMD.dashboard },
    { label: '$(output) Job status', description: 'text summary in the terminal', command: CMD.status },
    { label: '$(settings-gear) Settings…', description: 'this project or your defaults', command: CMD.settings },
  );
  if (m.active.some(v => v.phase !== 'cancelling')) {
    out.push({ label: '$(circle-slash) Cancel a job…', description: 'qdel; asks which and confirms', command: CMD.cancel });
  }
  return out;
}

// ---------------------------------------------------------------- notifications
/**
 * Events worth a toast, each with a stable key (shown once per key).
 * @typedef {{key: string, severity: 'info'|'warning', text: string, actions: string[], job?: string}} Notice
 * @param {Model} m @returns {Notice[]}
 */
function notices(m) {
  /** @type {Notice[]} */
  const out = [];
  for (const v of m.active) {
    if (v.phase === 'error') {
      out.push({ key: `err:${v.job.id}`, severity: 'warning', job: v.job.id, actions: ['Open log', 'Dashboard'],
        text: `SCC job ${v.job.name} (${v.job.id}) is in error state ${v.job.state}. It will not run until fixed or deleted.` });
    }
  }
  for (const v of m.recent) {
    const j = v.job;
    if (v.phase === 'cancelled') {
      const before = j.acct ? ` · ${plural(j.acct.ok, 'task')} finished before` : '';
      out.push({ key: `done:${j.id}`, severity: 'info', job: j.id, actions: ['Open log', 'Dashboard'],
        text: `SCC job ${j.name} cancelled${before} · results fetched` });
      continue;
    }
    if (v.phase !== 'done') continue;
    const res = j.acct ? `: ${j.acct.ok} ok${v.stopped ? `, ${v.stopped} stopped` : ''}${j.acct.failed ? `, ${j.acct.failed} failed` : ''}` : '';
    const resume = v.stopped ? ' · stopped tasks saved their work: resubmit the job to continue' : '';
    const tips = (j.advice || []).length;
    const advice = tips ? ` · ${tips === 1 ? 'a suggestion' : `${tips} suggestions`} on the dashboard (h_rt, cores, memory)` : '';
    out.push({ key: `done:${j.id}`, severity: v.failed || v.stopped ? 'warning' : 'info', job: j.id,
      actions: ['Open log', 'Dashboard'],
      text: `SCC job ${j.name} finished${res} · results fetched${j.acct_error ? ' (no accounting record yet)' : ''}${resume}${advice}` });
  }
  if (m.sessionClosed && (m.active.length || m.pending.length)) {
    out.push({ key: `session:${m.sessionClosed}`, severity: 'warning', actions: ['Open session'],
      text: m.active.length ? 'The SCC session is closed, so job polling and fetching are paused.'
        : 'The SCC session is closed: finished jobs are fetched once you open it.' });
  }
  if (m.unreadable) {
    out.push({ key: `unreadable:${m.unreadable}`, severity: 'warning', actions: ['Open record'],
      text: `SCC: the job record .scc/jobs.json can't be read (${m.unreadable}). scc status says what to do.` });
  }
  return out;
}

module.exports = { CMD, statusBar, tooltip, pickEntries, notices, esc, bar };
