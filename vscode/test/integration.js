// Integration test: runs inside VS Code's real extension host (no npm needed).
//   node vscode/test/run-local.js [SCRATCH]     (the VS Code installed here: does all of the below)
//   xvfb-run -a node vscode/test/run-ci.js      (CI: a downloaded VS Code)
// By hand:
//   code --extensionDevelopmentPath=<repo>/vscode --extensionTestsPath=<repo>/vscode/test/integration.js \
//        --user-data-dir <scratch>/udd --extensions-dir <scratch>/ext --disable-extensions \
//        --disable-workspace-trust <project>
// <project> and <scratch>/udd are made by `test/make-project.sh <project> <scratch>/udd`: scc.toml,
// jobs/x.sh, src/train.py, a job record with one active job and a stale heartbeat, and in the
// user settings (udd) scc.cliPath pointing at test/stub-scc, a stand-in for the scc command that
// appends its arguments to scc-calls.txt. The test stops at once unless scc.cliPath is that
// stub, so nothing real is ever checked, submitted or cancelled. Results go to
// <project>/scc-status-test.json; the process exits 1 if any check failed.
'use strict';
const vscode = require('vscode');

const COMMANDS = ['scc.submit', 'scc.newJob', 'scc.showJobs', 'scc.openSession', 'scc.refresh', 'scc.fetch',
  'scc.cancelJob', 'scc.status', 'scc.openDashboard', 'scc.watch', 'scc.init', 'scc.openSettings',
  'scc.showSettings', 'scc.doctor', 'scc.installCli'];
const TASK_LABELS = ['submit: check this job script', 'open session (password + Duo)', 'my queue', 'fetch results',
  'job status', 'dashboard', 'watch jobs', 'show settings', 'check setup', 'set up project', 'new job'];
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function run() {
  const folder = vscode.workspace.workspaceFolders[0];
  const uri = p => vscode.Uri.joinPath(folder.uri, p);
  const read = async p => { try { return Buffer.from(await vscode.workspace.fs.readFile(uri(p))).toString('utf8'); } catch { return ''; } };
  const write = (p, s) => vscode.workspace.fs.writeFile(uri(p), Buffer.from(s));
  const calls = async () => (await read('scc-calls.txt')).split(/\r?\n/).filter(Boolean);
  const waitFor = async (pred, ms = 20000) => {
    for (let i = 0; i < ms / 250; i++) { const c = await calls(); if (pred(c)) return c; await sleep(250); }
    return calls();
  };
  const out = { pass: [], fail: [], info: {} };
  const check = (name, ok, detail) => (ok ? out.pass : out.fail).push(detail ? `${name}: ${detail}` : name);

  // safety first: only ever the stub (a missing user setting would run the real scc)
  const cliPath = String(vscode.workspace.getConfiguration('scc').get('cliPath', ''));
  if (!cliPath.endsWith('/stub-scc')) {
    check('scc.cliPath is the stub (set by make-project.sh in the user settings)', false, cliPath || '(empty)');
    await write('scc-status-test.json', JSON.stringify(out, null, 2));
    throw new Error(`scc.cliPath is '${cliPath}', not the stub: stopped before running anything`);
  }

  const ext = vscode.extensions.all.find(e => e.packageJSON.name === 'scc-status');
  const api = await ext.activate();
  check('activated', ext.isActive);
  const cmds = await vscode.commands.getCommands(true);
  for (const c of COMMANDS) check(`command ${c}`, cmds.includes(c));

  // the CLI is checked and the settings read at start
  let c = await waitFor(x => x.includes('--version') && x.includes('config show --json'));
  check('CLI version check and settings read', c.includes('--version') && c.includes('config show --json'), c.join(' | '));

  // the watcher is restarted for the active job with a stale heartbeat (once), with a keepalive
  // (both are started at once, as separate processes: their lines reach the file in either order)
  const win = process.platform === 'win32';
  c = await waitFor(x => x.includes('watch --start') && (!win || x.includes('keepalive')));
  check('watcher auto-start', c.filter(x => x === 'watch --start').length === 1, c.join(' | '));
  if (win) check('keepalive with the watcher (Windows window)', c.includes('keepalive'), c.join(' | '));

  // provided tasks (no tasks.json)
  const tasks = await vscode.tasks.fetchTasks({ type: 'scc' });
  const labels = tasks.map(t => t.name);
  for (const l of TASK_LABELS) check(`task ${l}`, labels.includes(l), labels.join(', '));
  out.info.taskLabels = labels;

  // submit: check, picker answered, then the confirmed task with the same script
  const doc = await vscode.workspace.openTextDocument(uri('jobs/x.sh'));
  await vscode.window.showTextDocument(doc);
  await write('scc-check-exit.txt', '0');
  api._testAnswerSubmit(true);
  await vscode.commands.executeCommand('scc.submit');
  c = await waitFor(x => x.some(l => l.includes('submit --yes jobs/x.sh')));
  check('submit: check ran', c.includes('task submit-check -- submit --precheck jobs/x.sh'), c.join(' | '));
  check('submit: confirmed task ran', c.includes('task submit -- submit --yes jobs/x.sh'), c.join(' | '));

  // declined, and a failed check: no submit
  for (const [label, code, answer] of [['declined', '0', false], ['failed check', '1', true]]) {
    await write('scc-calls.txt', '');
    await write('scc-check-exit.txt', code);
    api._testAnswerSubmit(answer);
    await vscode.commands.executeCommand('scc.submit');
    c = await waitFor(x => x.some(l => l.includes('--precheck')));
    await sleep(3000);
    c = await calls();
    check(`submit ${label}: checked, not submitted`, c.some(l => l.includes('--precheck')) && !c.some(l => l.includes('--yes jobs')), c.join(' | '));
    api._testAnswerSubmit(undefined);
  }

  // the real picker: starts on Don't submit, and typed keys never submit (review X2-4, X2-10)
  const pk = await api._testSubmitPicker();
  out.info.picker = pk;
  check('picker starts on Don\'t submit', pk.first.length === 1 && /Don't submit/.test(pk.first[0]), JSON.stringify(pk.first));
  check('typing doesn\'t move the picker to Submit', !pk.typed.some(l => /^\$\(cloud-upload\)|^Submit/.test(l) && !/Don't/.test(l)),
    JSON.stringify(pk.typed));
  check('Enter after typing doesn\'t submit', pk.stillOpen && pk.cleared && pk.submitted === false, JSON.stringify(pk));

  // a Python file outside jobs/ is never checked or run as a spec (Ctrl+Alt+S in a module)
  await write('scc-calls.txt', '');
  await vscode.window.showTextDocument(await vscode.workspace.openTextDocument(uri('src/train.py')));
  await vscode.commands.executeCommand('scc.submit');
  await sleep(3000);
  check('submit refuses src/train.py', !(await calls()).some(l => l.includes('precheck')), (await calls()).join(' | '));
  await vscode.window.showTextDocument(doc);                     // back to the job script

  // the provided submit-check task resolves ${relativeFile}
  await write('scc-calls.txt', '');
  await write('scc-check-exit.txt', '1');
  const t = (await vscode.tasks.fetchTasks({ type: 'scc' })).find(x => x.definition.task === 'submit-check');
  await vscode.tasks.executeTask(t);
  c = await waitFor(x => x.some(l => l.includes('--precheck')));
  out.info.relativeFile = c.join(' | ');
  // VS Code gives jobs\x.sh on Windows; the scc command accepts either separator
  check('provided submit task resolves ${relativeFile}',
    c.some(l => /^task submit-check -- submit --precheck jobs[\\/]x\.sh$/.test(l)), c.join(' | '));

  // cancel: confirmed in the (test-answered) modal, then the cancel task
  await write('scc-calls.txt', '');
  api._testAnswerCancel(true);
  await vscode.commands.executeCommand('scc.cancelJob', '555');
  c = await waitFor(x => x.some(l => l.includes('cancel 555')));
  check('cancel task with id', c.includes('task cancel -- cancel 555 --yes'), c.join(' | '));
  await write('scc-calls.txt', '');
  api._testAnswerCancel(true);
  await vscode.commands.executeCommand('scc.cancelJob', '999');            // not an active job
  await sleep(3000);
  check('cancel refuses an unknown job', !(await calls()).some(l => l.includes('cancel 999')));

  // plain tasks from commands
  await write('scc-calls.txt', '');
  await vscode.commands.executeCommand('scc.refresh');
  c = await waitFor(x => x.some(l => l.includes('-- queue')));
  check('refresh runs scc queue (logged)', c.includes('task queue -- queue'), c.join(' | '));

  // tasks started from Run Task (not a command) also keep WSL running
  await write('scc-calls.txt', '');
  const fetchTask = (await vscode.tasks.fetchTasks({ type: 'scc' })).find(x => x.definition.task === 'fetch');
  await vscode.tasks.executeTask(fetchTask);
  c = await waitFor(x => x.some(l => l.includes('-- fetch')) && x.includes('keepalive'));
  check('a task from Run Task starts the keepalive', process.platform !== 'win32' || c.includes('keepalive'), c.join(' | '));

  await write('scc-status-test.json', JSON.stringify(out, null, 2));
  if (out.fail.length) throw new Error(`${out.fail.length} check(s) failed: see scc-status-test.json`);
}

module.exports = { run };
