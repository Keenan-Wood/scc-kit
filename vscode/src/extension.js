// @ts-check
'use strict';
/**
 * SCC Jobs: the VS Code side of scc-kit. It shows the job record (.scc/jobs.json) in the
 * status bar and runs the `scc` command (installed in WSL on Windows) for everything else: its tasks
 * (type "scc") and commands need no .vscode/tasks.json. It never writes the record itself.
 */
const vscode = require('vscode');
const model = require('./model');
const ui = require('./ui');
const cli = require('./cli');

const POLL_MS = 30_000;         // re-render relative times; re-check files in case events were missed
const CONFIG_MS = 600_000;      // re-read the settings (polling rates) at least this often
const DEBOUNCE_MS = 250;
const REPO = 'git+https://github.com/Keenan-Wood/scc-kit';   // a source checkout installs the default branch
// a release installs its own wheel: the attested file, and no git needed
const wheelUrl = (/** @type {string} */ v) =>
  `https://github.com/Keenan-Wood/scc-kit/releases/download/v${v}/scc_kit-${v}-py3-none-any.whl`;
const decoder = new TextDecoder();

/**
 * The SCC tasks: [scc subcommand args, presentation]. "wrap" runs it through `scc task`
 * (logged to .scc/tasks.log; on failure the terminal waits for Enter); "keepalive" also
 * keeps WSL running in Windows windows.
 * @type {Record<string, {label: string, args: (d: any) => string[], wrap?: string[], keepalive?: boolean,
 *   reveal?: 'always'|'silent'|'never', keep?: boolean, dedicated?: boolean, focus?: boolean, detail: string}>}
 */
const TASKS = {
  'submit-check': { label: 'submit: check this job script', args: d => ['submit', '--precheck', d.file],
    wrap: ['submit-check'], detail: 'check, then confirm in a picker (Ctrl+Alt+S)' },
  submit: { label: 'submit (confirmed)', args: d => ['submit', '--yes', d.file], wrap: ['submit'],
    keepalive: true, dedicated: true, focus: true, detail: 'copy the project to the SCC and qsub' },
  session: { label: 'open session (password + Duo)', args: () => ['session'], wrap: ['session'],
    keepalive: true, dedicated: true, focus: true, detail: 'log in once; later commands reuse it' },
  queue: { label: 'my queue', args: () => ['queue'], wrap: ['queue'], keepalive: true, focus: true,
    detail: 'check the queue now; record and fetch finished jobs' },
  fetch: { label: 'fetch results', args: () => ['fetch'], wrap: ['fetch'], keepalive: true,
    detail: 'copy results/ and logs/ back' },
  cancel: { label: 'cancel job', args: d => ['cancel', d.id, '--yes'], wrap: ['cancel'], keepalive: true,
    focus: true, detail: 'qdel a job of this project' },
  status: { label: 'job status', args: () => ['status'], wrap: ['--pause', '--nolog', 'status'],
    detail: 'the local job record' },
  dashboard: { label: 'dashboard', args: () => ['dashboard', '--open'], reveal: 'silent', detail: 'open .scc/dashboard.html' },
  watch: { label: 'watch jobs', args: () => ['watch'], wrap: ['--nolog', 'watch'], keepalive: true, dedicated: true,
    keep: true, detail: 'the polling loop, in a terminal' },
  config: { label: 'show settings', args: () => ['config'], keep: true, detail: 'every setting and where it comes from' },
  doctor: { label: 'check setup', args: () => ['doctor'], keep: true, detail: 'SSH, settings, extension' },
  init: { label: 'set up project', args: () => ['init'], keep: true, focus: true, detail: 'scc init: settings and project files' },
  new: { label: 'new job', args: () => ['new'], keep: true, focus: true, detail: 'the job wizard (scc new)' },
};

/** @param {vscode.Task|undefined} t @returns {t is vscode.Task} */
const isTask = t => t !== undefined;

/** A task by name: only the table's own entries, never Object.prototype's ("toString"; X2-18).
 * @param {unknown} name */
function taskSpec(name) {
  return typeof name === 'string' && Object.prototype.hasOwnProperty.call(TASKS, name) ? TASKS[name] : undefined;
}

/** @param {vscode.ExtensionContext} context */
async function activate(context) {
  // Remote-SSH, Dev Containers, Codespaces: the folder isn't on this machine or in WSL, where
  // the scc command runs; stay quiet there (review X-M4). WSL windows are supported.
  const remote = vscode.env.remoteName && vscode.env.remoteName !== 'wsl' ? vscode.env.remoteName : '';
  const folders = () => (remote ? [] : vscode.workspace.workspaceFolders || []);
  /** @type {vscode.WorkspaceFolder|undefined} */
  let folder = await kitFolder(folders());
  // where tasks run without a project: the kit's folder, else the first one; it follows
  // folders added or removed later (review X2-7)
  let home = folder || folders()[0];
  /** @type {ReturnType<typeof startProject>|undefined} */
  let project;
  const log = vscode.window.createOutputChannel('SCC Jobs', { log: true });
  context.subscriptions.push(log);
  /** Note a failed scc call in the SCC Jobs output channel (review L15). @param {string} what @param {{code: number, stdout: string, stderr: string}} r */
  const logRun = (what, r) => { if (r.code !== 0) log.warn(`${what}: exit ${r.code}: ${(r.stderr || r.stdout).trim()}`); };

  // ---------------------------------------------------------------- tasks
  /** @param {string} name @param {any} [d] @param {vscode.WorkspaceFolder} [f] */
  function makeTask(name, d = {}, f = folder || home) {
    const spec = taskSpec(name);
    if (!spec || !f) return undefined;
    // a tasks.json entry without its file or job ID would run with an 'undefined' argument (L10)
    if ((name === 'submit' || name === 'submit-check') && !d.file) return undefined;
    if (name === 'cancel' && !/^[0-9]+$/.test(String(d.id))) return undefined;
    const args = spec.wrap ? ['task', ...spec.wrap, '--', ...spec.args(d)] : spec.args(d);
    const task = new vscode.Task({ type: 'scc', task: name, ...d }, f, spec.label, 'scc',
      cli.taskExecution(args, f), []);
    task.detail = spec.detail;
    task.presentationOptions = {
      reveal: spec.reveal === 'silent' ? vscode.TaskRevealKind.Silent : vscode.TaskRevealKind.Always,
      panel: spec.dedicated ? vscode.TaskPanelKind.Dedicated : vscode.TaskPanelKind.Shared,
      clear: true, focus: Boolean(spec.focus), close: !spec.keep,
    };
    return task;
  }

  /** @param {string} name @param {any} [d] */
  async function runTask(name, d = {}) {
    const f = folder || home;
    if (!f) {
      void vscode.window.showWarningMessage(remote
        ? `SCC Jobs works in local and WSL windows, not in this ${remote} window: open the project locally or in WSL.`
        : 'SCC: open a project folder first.');
      return undefined;
    }
    const task = makeTask(name, d, f);
    return task ? vscode.tasks.executeTask(task) : undefined;
  }

  const provider = vscode.tasks.registerTaskProvider('scc', {
    provideTasks: async () => {
      if (folder) {
        const f = folder;
        return Object.keys(TASKS).filter(n => !['submit', 'cancel'].includes(n))
          .map(n => makeTask(n, n === 'submit-check' ? { file: '${relativeFile}' } : {}, f)).filter(isTask);
      }
      // "set up project" only where it can apply: a Python project (review X2-16)
      return home && await readText(home, 'pyproject.toml') != null ? [makeTask('init', {}, home)].filter(isTask) : [];
    },
    resolveTask: t => (taskSpec(t.definition.task) ? makeTask(t.definition.task, t.definition,
      typeof t.scope === 'object' ? t.scope : folder || home) : undefined),
  });

  // ---------------------------------------------------------------- submitting
  /** @type {boolean|undefined} for test/integration.js: answer the next picker without UI */
  let testAnswer;

  /** scc.submit: check the job script (open, or chosen in the explorer); then the picker. @param {vscode.Uri} [uri] */
  async function submit(uri) {
    if (!folder) return needProject();
    const target = uri instanceof vscode.Uri ? uri : vscode.window.activeTextEditor?.document.uri;
    if (!target) return void vscode.window.showInformationMessage('SCC: open a job script (jobs/NAME.sh or a spec jobs/NAME.py) to submit it.');
    const doc = vscode.workspace.textDocuments.find(d => d.uri.toString() === target.toString());
    if (doc && doc.isDirty) await doc.save();
    const rel = vscode.workspace.asRelativePath(target, false).replace(/\\/g, '/');
    const owner = vscode.workspace.getWorkspaceFolder(target);
    // in this project's folder (not another root of the workspace, not outside it) and in jobs/
    if (!owner || owner.uri.toString() !== folder.uri.toString() || !model.isJobPath(rel)) {
      return void vscode.window.showWarningMessage(
        `SCC: ${rel} is not a job script or spec of this project: jobs/NAME.sh, or jobs/NAME.py (a spec, which the kit runs).`);
    }
    checkBefore = await mtimeOf(folder, '.scc/submit-check.json');
    await runTask('submit-check', { file: rel });
  }

  /** submit-check.json's timestamp before the check ran: the check must leave a new one. */
  let checkBefore = -1;

  /** The check of SCRIPT passed: show its key points; on Submit, run the submit task for it.
   * The result must be the one this check wrote (a newer file, judged by file times rather
   * than by comparing WSL's clock with Windows'), and for the same script (review L2, L3).
   * @param {string} script */
  async function offerSubmit(script) {
    const f = folder;
    if (!f) return;
    const text = await readText(f, '.scc/submit-check.json');
    /** @type {{script: string, at: number, points: string[], warnings: string[]}|null} */
    let check = null;
    try { check = text ? JSON.parse(text) : null; } catch { /* treated as missing */ }
    const fresh = (await mtimeOf(f, '.scc/submit-check.json')) !== checkBefore;
    const same = (/** @type {string} */ a) => a.replace(/\\/g, '/');
    // a task from Run Task carries ${relativeFile} unresolved: any script it checked will do
    const matches = check && (script.includes('${') || same(String(check.script)) === same(script));
    if (!check || !fresh || !matches) {
      log.warn(`submit-check of ${script}: no matching result (${!check ? 'none' : !fresh ? 'not new' : `it is for ${check.script}`})`);
      void vscode.window.showWarningMessage('SCC: the check left no result to confirm. Run SCC: Submit Job Script again.');
      return;
    }
    checkBefore = await mtimeOf(f, '.scc/submit-check.json');      // a result is offered once
    const ok = testAnswer ?? await confirmSubmit(check);
    testAnswer = undefined;
    if (ok) await runTask('submit', { file: check.script });
  }

  /** @type {vscode.QuickPick<any>|undefined} the open submit picker (test/integration.js inspects it) */
  let submitPicker;

  /** @param {{script: string, to?: string, points: string[], warnings: string[]}} check */
  function confirmSubmit(check) {
    const qp = vscode.window.createQuickPick();
    submitPicker = qp;
    qp.title = `Submit ${check.script} to the SCC${check.to ? ` (${check.to})` : ''}?`;
    qp.placeholder = check.warnings.length
      ? `Checks passed with ${check.warnings.length} warning(s), listed below`
      : 'Checks passed: review the request below';
    qp.ignoreFocusOut = true;
    // Typing filters the list, and VS Code then moves the focus to the first match: Submit,
    // for "s", "qsub" or the host. Keep the focus on Don't submit, and accept only an
    // unfiltered pick, so keys pressed as the picker appears can't submit (review X2-4).
    qp.matchOnDescription = qp.matchOnDetail = false;
    const { yes, no } = model.submitChoices(check);
    const sep = (/** @type {string} */ label) => ({ label, kind: vscode.QuickPickItemKind.Separator });
    qp.items = [
      yes, no,
      ...(check.warnings.length ? [sep('Warnings'), ...check.warnings.map(w => ({ label: `$(warning) ${w}` }))] : []),
      sep('Check'), ...check.points.map(pt => ({ label: `$(info) ${pt}` })),
    ];
    qp.activeItems = [no];             // Enter on a picker that appeared while typing doesn't submit
    return new Promise(resolve => {
      qp.onDidChangeValue(() => { qp.activeItems = [no]; });
      qp.onDidAccept(() => {
        if (qp.value !== '') {         // typed into the filter: clear it, don't act on it
          qp.value = '';
          qp.activeItems = [no];
          return;
        }
        const pick = qp.selectedItems[0];
        if (pick === yes || pick === no) { resolve(pick === yes); qp.hide(); }
      });
      qp.onDidHide(() => { resolve(false); qp.dispose(); submitPicker = undefined; });
      qp.show();
    });
  }

  /** @param {vscode.TaskProcessEndEvent} e */
  async function afterTask(e) {
    const def = e.execution.task.definition;
    if (def.type !== 'scc') return;
    if (e.exitCode) log.warn(`task ${def.task}${def.file ? ` ${def.file}` : ''}: exit ${e.exitCode}`);   // X2-12
    if (def.task === 'submit-check' && e.exitCode === 0) void offerSubmit(String(def.file || ''));
    if (def.task === 'init' && e.exitCode === 0 && !project) void foldersChanged();   // a project now
  }

  // ---------------------------------------------------------------- cancelling
  /** @param {unknown} [id] */
  async function cancelJob(id) {
    if (!project) return needProject();
    const chosen = await project.chooseCancel(typeof id === 'string' ? id : undefined);
    if (chosen) await runTask('cancel', { id: chosen });
  }

  // ---------------------------------------------------------------- settings
  async function openSettings() {
    try { await openSettingsFile(); } catch (e) {        // review X2-13
      log.error(`open settings: ${e instanceof Error ? e.message : e}`);
      const c = await vscode.window.showWarningMessage(`SCC: couldn't open the settings file (${e instanceof Error ? e.message : e}).`,
        'Show Settings', 'Show Log');
      if (c === 'Show Settings') void runTask('config');
      else if (c) log.show();
    }
  }

  async function openSettingsFile() {
    const f = folder || home;
    if (!f) return needProject();
    const r = await cli.run(['config', 'path', '--json'], f);
    logRun('scc config path', r);
    if (r.code !== 0) return cliMissing(r);
    /** @type {{user: string, project: string|null, project_table: string|null, user_win?: string|null, project_win?: string|null}|null} */
    const paths = model.lastJson(r.stdout);
    if (!paths || typeof paths.user !== 'string') {
      return void vscode.window.showWarningMessage('SCC: couldn\'t read the settings paths from `scc config path --json` '
        + '(does your shell profile print something?). Run SCC: Show Settings instead.');
    }
    const items = [
      ...(paths.project ? [{ label: '$(folder) This project', description: paths.project, which: 'project' }] : []),
      { label: '$(account) Your defaults (all projects)', description: paths.user, which: 'user' },
      { label: '$(list-flat) Show every setting and where it comes from', which: 'show' },
    ];
    const pick = await vscode.window.showQuickPick(items, { title: 'SCC settings' });
    if (!pick) return;
    if (pick.which === 'show') return void runTask('config');
    const linux = pick.which === 'user' ? paths.user : /** @type {string} */ (paths.project);
    // the CLI gives the Windows path too (wslpath -w), so the distro needn't be guessed (X2-13)
    const win = pick.which === 'user' ? paths.user_win : paths.project_win;
    const uri = win && process.platform === 'win32' && !cli.isRemoteWsl(f) ? vscode.Uri.file(win) : await localUri(linux, f);
    if (pick.which === 'user') {
      try { await vscode.workspace.fs.stat(uri); } catch {
        await vscode.workspace.fs.writeFile(uri, Buffer.from('# SCC kit: your defaults (run `scc init` in a project to fill them in)\n'));
      }
    }
    const doc = await vscode.workspace.openTextDocument(uri);
    const editor = await vscode.window.showTextDocument(doc);
    if (paths.project_table && pick.which === 'project') {
      const line = doc.getText().split('\n').findIndex(l => l.trim() === `[${paths.project_table}]`);
      if (line >= 0) editor.revealRange(new vscode.Range(line, 0, line, 0), vscode.TextEditorRevealType.AtTop);
    }
  }

  /** A Linux path reported by the CLI as a URI this window can open. @param {string} p @param {vscode.WorkspaceFolder} f */
  async function localUri(p, f) {
    if (cli.isRemoteWsl(f)) return f.uri.with({ path: p });
    if (process.platform !== 'win32') return vscode.Uri.file(p);
    const m = /^\/mnt\/([a-z])\/(.*)$/.exec(p);
    if (m) return vscode.Uri.file(`${m[1].toUpperCase()}:/${m[2]}`);
    return vscode.Uri.file(`\\\\wsl.localhost\\${await defaultDistro()}${p.replace(/\//g, '\\')}`);
  }

  async function defaultDistro() {
    const { execFile } = require('child_process');
    return new Promise(resolve => execFile(cli.wslExe(), ['-e', 'bash', '-c', 'echo -n "$WSL_DISTRO_NAME"'],
      { windowsHide: true, timeout: 10_000 }, (_e, out) => resolve(String(out || 'Ubuntu').trim() || 'Ubuntu')));
  }

  // ---------------------------------------------------------------- CLI presence
  /** @param {{code: number, stdout: string, stderr: string}} [r] */
  async function cliMissing(r) {
    const last = r ? (r.stderr || r.stdout).trim().split('\n').slice(-1)[0] : '';
    const where = process.platform === 'win32' ? ' in WSL' : '';
    const reason = !r || r.code === 127 ? 'missing' : r.code === -1 ? (/no answer within/.test(last) ? 'timeout' : 'start') : 'failed';
    const msg = reason === 'missing' ? `SCC: the scc command isn't installed (or isn't on PATH)${where}`
      : reason === 'timeout' ? `SCC: the scc command didn't answer: ${last}`
        : reason === 'start' ? `SCC: couldn't run the scc command: ${last}`
          : `SCC: the scc command failed: ${last}`;
    log.warn(msg);
    // one "Don't Show Again" per reason: hiding "not installed" mustn't hide a later failure (X2-19)
    if (context.globalState.get(`hide.cliMissing.${reason}`)) return undefined;
    const actions = reason === 'missing' ? ['Install…', 'Settings'] : reason === 'timeout' ? ['Retry'] : ['Settings'];
    const choice = await vscode.window.showWarningMessage(msg, ...actions, 'Show Log', "Don't Show Again");
    if (choice === "Don't Show Again") void context.globalState.update(`hide.cliMissing.${reason}`, true);
    else if (choice === 'Install…') installCli();
    else if (choice === 'Retry') void checkCli();
    else if (choice === 'Show Log') log.show();
    else if (choice === 'Settings') void vscode.commands.executeCommand('workbench.action.openSettings', 'scc.cliPath');
    return undefined;
  }

  function installCli() {
    const mine = String(context.extension.packageJSON.version);
    const source = String(vscode.workspace.getConfiguration('scc').get('installSource', '')
      || (mine.endsWith('-dev') ? REPO : wheelUrl(mine)));            // a source checkout: no release
    if (!/^(git\+(https|ssh|file):\/\/|https:\/\/)[A-Za-z0-9._~:/@%+=-]+$|^[A-Za-z0-9._-]+(==[A-Za-z0-9.]+)?$/.test(source)) {
      return void vscode.window.showErrorMessage(`SCC: scc.installSource '${source}' isn't an https:// or git+https:// URL, or a package name.`);
    }
    const term = process.platform === 'win32' && !(home && cli.isRemoteWsl(home))
      ? vscode.window.createTerminal({ name: 'Install scc (WSL)', shellPath: cli.wslExe() })
      : vscode.window.createTerminal({ name: 'Install scc' });
    term.show();
    // macOS: Homebrew's rsync first (Apple's can't do what the kit needs); typed, never run for you
    const mac = process.platform === 'darwin';
    // (echo, not a # comment: zsh, macOS's shell, doesn't take comments at its prompt)
    term.sendText(mac ? "echo '1) rsync from Homebrew, 2) uv (once), 3) the scc command, 4) the extension: press Enter to run the line below'"
      : "echo '1) uv (once), 2) the scc command, 3) the extension: press Enter to run the line below'", true);
    const install = `command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh; "$(command -v uv || echo ~/.local/bin/uv)" tool install --force '${source}' && "$(command -v scc || echo ~/.local/bin/scc)" extension install`;
    term.sendText(mac ? `{ command -v brew >/dev/null || { echo "First install Homebrew (https://brew.sh), then run this again."; false; }; } && brew install rsync && { ${install}; }`
      : install, false);
  }

  async function checkCli() {
    if (!home) return;
    const r = await cli.run(['--version'], home, 20_000);
    logRun('scc --version', r);
    if (r.code !== 0) return void cliMissing(r);
    const ver = (r.stdout.match(/scc-kit (\S+)/) || [])[1];
    const mine = String(context.extension.packageJSON.version);
    if (mine.endsWith('-dev') || !ver || !model.newerVersion(ver, mine)) return;   // never a downgrade
    if (context.globalState.get(`hide.update.${ver}`)) return;
    const choice = await vscode.window.showInformationMessage(
      `SCC: the scc command is ${ver} but this extension is ${mine}.`, 'Update extension', "Not for This Version");
    if (choice === 'Not for This Version') return void context.globalState.update(`hide.update.${ver}`, true);
    if (!choice || !home) return;
    const f = home;
    const res = await vscode.window.withProgress({ location: vscode.ProgressLocation.Notification,
      title: 'SCC: installing the extension from the scc command…' }, () => cli.run(['extension', 'install'], f, 120_000));
    logRun('scc extension install', res);
    void vscode.window.showInformationMessage(res.code === 0 ? 'SCC: extension updated; reload the window.' : `SCC: ${res.stderr || res.stdout}`);
  }

  function needProject() {
    if (remote) return void runTask('init');           // explains why nothing works in this window
    void vscode.window.showInformationMessage('SCC: this folder isn\'t set up for the SCC yet.', 'Set Up Project')
      .then(c => { if (c) void runTask('init'); });
  }

  // ---------------------------------------------------------------- wiring
  const commands = {
    'scc.submit': submit,
    [ui.CMD.session]: () => runTask('session'),
    [ui.CMD.refresh]: () => runTask('queue'),
    'scc.fetch': () => runTask('fetch'),
    [ui.CMD.dashboard]: () => runTask('dashboard'),
    [ui.CMD.status]: () => runTask('status'),
    [ui.CMD.watch]: () => runTask('watch'),
    [ui.CMD.cancel]: cancelJob,
    [ui.CMD.jobs]: () => (project ? project.showJobs() : needProject()),
    'scc.init': () => runTask('init'),
    'scc.openSettings': openSettings,
    'scc.showSettings': () => runTask('config'),
    'scc.doctor': () => runTask('doctor'),
    'scc.newJob': () => (folder ? runTask('new') : needProject()),
    'scc.installCli': installCli,
  };
  context.subscriptions.push(
    provider,
    ...Object.entries(commands).map(([id, fn]) => vscode.commands.registerCommand(id, fn)),
    vscode.tasks.onDidEndTaskProcess(e => void afterTask(e)),
    // keep WSL running for SCC tasks however they start (command, Run Task, tasks.json)
    vscode.tasks.onDidStartTask(e => {
      const def = e.execution.task.definition;
      const scope = e.execution.task.scope;
      const f = typeof scope === 'object' ? scope : folder || home;
      const spec = def.type === 'scc' ? taskSpec(def.task) : undefined;
      if (spec && spec.keepalive && f && cli.needsKeepalive(f)) {
        cli.spawnDetached(['keepalive'], f, m => log.warn(m));
      }
    }),
  );

  if (folder) project = startProject(folder);
  if (folder) void checkCli();          // a plain Python project: no wsl.exe, no prompts
  // A project folder added later starts the status bar; removing it stops it. One change at a
  // time: two events close together would otherwise start two status bars (review X2-7).
  /** @type {Promise<void>} */ let changing = Promise.resolve();
  function foldersChanged() {
    changing = changing.then(async () => {
      if (remote) return;
      const now = await kitFolder(folders());
      home = now || folders()[0];
      if (now && folder && now.uri.toString() === folder.uri.toString() && project) return;
      if (project) { project.dispose(); project = undefined; }
      folder = now;
      void vscode.commands.executeCommand('setContext', 'scc.active', Boolean(folder));
      if (folder) { project = startProject(folder); void checkCli(); }
    }).catch(e => log.error(`workspace folders: ${e}`));
    return changing;
  }
  context.subscriptions.push(vscode.workspace.onDidChangeWorkspaceFolders(() => void foldersChanged()));
  if (folder && !(await isNewStyle(folder)) && !context.workspaceState.get('hide.migrate')) {
    void vscode.window.showInformationMessage(
      'SCC: this project uses the old kit layout (tools/scc.conf). Migrate it with scc init.', 'Set Up Project',
      "Don't Show Again")
      .then(c => {
        if (c === 'Set Up Project') void runTask('init');
        else if (c) void context.workspaceState.update('hide.migrate', true);
      });
  }

  // ---------------------------------------------------------------- the status bar (a set-up project)
  /** @param {vscode.WorkspaceFolder} f */
  function startProject(f) {
    void vscode.commands.executeCommand('setContext', 'scc.active', true);
    const file = (/** @type {string} */ p) => vscode.Uri.joinPath(f.uri, p);
    const store = context.workspaceState;
    /** @type {model.JobRecord|null} */ let rec = null;
    /** @type {number|null} */ let heartbeat = null;
    let polling = model.parsePolling('');
    let recMtime = -1;
    let configAt = 0;
    const seen = new Set(/** @type {string[]} */ (store.get('seen', [])));
    const notified = new Set(/** @type {string[]} */ (store.get('notified', [])));
    /** @type {model.Model} */
    let current = model.summarize(null, { now: Date.now() / 1000, heartbeat: null, seen });
    const item = vscode.window.createStatusBarItem('scc.jobs', vscode.StatusBarAlignment.Left, 0);
    item.name = 'SCC Jobs';
    item.command = ui.CMD.jobs;

    async function readConfig() {
      configAt = Date.now();
      const r = await cli.run(['config', 'show', '--json'], f);
      logRun('scc config show', r);
      const out = r.code === 0 ? model.lastJson(r.stdout) : null;
      if (out) polling = model.pollingFrom(out.values);
    }

    /** @type {Promise<void>|null} */ let loading = null;
    let dirty = false;
    function reload() {                 // one at a time: ticks, file events and config reads overlap (L5)
      if (loading) { dirty = true; return loading; }    // a change during a load: load once more (X2-6)
      loading = load().finally(() => {
        loading = null;
        if (dirty) { dirty = false; void reload(); }
      });
      return loading;
    }
    /** @type {string|null} why the record can't be read (the last good one stays shown; X2-5) */
    let unreadable = null;
    let hbMtime = -1;
    /** @type {number|null} when (this machine's clock, s) the heartbeat was seen to advance */
    let hbSeenAt = null;

    async function load() {
      // the polling rates matter only while jobs need watching: don't wake WSL all day (X-M3)
      if (Date.now() - configAt > CONFIG_MS && current.needsWatcher) void readConfig().then(render);
      try {
        const st = await vscode.workspace.fs.stat(file('.scc/jobs.json'));
        if (st.mtime !== recMtime) {
          const text = await readText(f, '.scc/jobs.json');
          if (text != null) {
            try {
              rec = JSON.parse(text);
              unreadable = null;
            } catch (e) {               // kept aside by jobs.py until fixed: say so (X2-5)
              const why = e instanceof Error ? e.message : String(e);
              if (unreadable !== why) log.warn(`.scc/jobs.json can't be read: ${why}`);
              unreadable = why;
            }
            recMtime = st.mtime;
          }
        }
      } catch (e) {
        // deleted (or never there): nothing to show
        if (recMtime === -1 || (e instanceof vscode.FileSystemError && e.code === 'FileNotFound')) {
          rec = null; recMtime = -1; unreadable = null;
        }
      }
      // The heartbeat holds WSL's clock; this window runs on Windows' clock. Once the file is
      // seen to change, "fresh" is judged by when that happened here: one clock (review L3).
      const mt = await mtimeOf(f, '.scc/watch.heartbeat');
      if (mt === -1) { heartbeat = null; hbSeenAt = null; } else {
        if (hbMtime !== -1 && mt !== hbMtime) hbSeenAt = Date.now() / 1000;
        hbMtime = mt;
        const hb = await readText(f, '.scc/watch.heartbeat');
        heartbeat = hbSeenAt ?? (hb == null ? null : model.parseHeartbeat(hb));
      }
      render();
    }

    function render() {
      current = model.summarize(rec, { now: Date.now() / 1000, heartbeat, seen, polling, unreadable });
      const s = ui.statusBar(current);
      item.text = s.text;
      item.backgroundColor = s.tone ? new vscode.ThemeColor(`statusBarItem.${s.tone}Background`) : undefined;
      item.accessibilityInformation = { label: s.a11y, role: 'button' };
      const md = new vscode.MarkdownString(ui.tooltip(current, f.name), true);
      md.isTrusted = { enabledCommands: Object.values(ui.CMD) };
      item.tooltip = md;
      item.show();
      notify();
      restartWatcher();
    }

    /** @type {number|null} */ let lastStart = null;
    function restartWatcher() {
      const enabled = vscode.workspace.getConfiguration('scc').get('autoStartWatcher', true);
      if (!model.shouldStartWatcher(current, lastStart, enabled)) return;
      lastStart = current.now;
      if (cli.needsKeepalive(f)) cli.spawnDetached(['keepalive'], f, m => log.warn(m));
      cli.spawnDetached(['watch', '--start'], f, m => log.warn(m));
    }

    function notify() {
      if (!rec && !unreadable) return;
      const level = String(vscode.workspace.getConfiguration('scc').get('notifications', 'all'));
      const fresh = ui.notices(current).filter(n => !notified.has(n.key));
      const firstRun = !store.get('seeded');
      for (const n of fresh) {
        notified.add(n.key);
        if (firstRun || level === 'off' || (level === 'failures' && n.severity !== 'warning')) continue;
        const shown = n.severity === 'warning'
          ? vscode.window.showWarningMessage(n.text, ...n.actions)
          : vscode.window.showInformationMessage(n.text, ...n.actions);
        void shown.then(choice => {
          if (choice === 'Open log' && n.job) void openJob(n.job);
          else if (choice === 'Dashboard') void runTask('dashboard');
          else if (choice === 'Open session') void runTask('session');
          else if (choice === 'Open record') void vscode.window.showTextDocument(file('.scc/jobs.json'));
        });
      }
      if (fresh.length || firstRun) {
        const ids = Object.keys((rec && rec.jobs) || {});
        const keep = [...notified].filter(k => k.startsWith('session:') || k.startsWith('unreadable:')
          || ids.includes(k.split(':')[1]));
        void store.update('notified', keep.slice(-500));
        void store.update('seeded', true);
      }
    }

    async function showJobs() {
      for (const v of current.recent) seen.add(v.job.id);
      void store.update('seen', [...seen].filter(id => rec && rec.jobs && id in rec.jobs));
      render();
      const cancelButton = { iconPath: new vscode.ThemeIcon('circle-slash'), tooltip: 'Cancel job (qdel)' };
      const qp = vscode.window.createQuickPick();
      qp.title = `SCC jobs · ${f.name}`;
      qp.placeholder = current.empty ? 'No tracked jobs yet' : 'Select a job to open its log, or an action';
      qp.matchOnDescription = qp.matchOnDetail = true;
      qp.items = ui.pickEntries(current).map(e => ('separator' in e
        ? { label: e.separator, kind: vscode.QuickPickItemKind.Separator }
        : { ...e, alwaysShow: Boolean(e.command), buttons: e.cancellable ? [cancelButton] : [] }));
      /** @type {{item: any, cancel: boolean}|undefined} */
      const choice = await new Promise(resolve => {
        qp.onDidAccept(() => resolve({ item: qp.selectedItems[0], cancel: false }));
        qp.onDidTriggerItemButton(e => resolve({ item: e.item, cancel: true }));
        qp.onDidHide(() => resolve(undefined));
        qp.show();
      });
      qp.dispose();
      const pick = choice && choice.item;
      if (!pick) return;
      if (choice.cancel && pick.job) await cancelJob(pick.job);
      else if (pick.command) await vscode.commands.executeCommand(pick.command);
      else if (pick.job) await openJob(pick.job);
    }

    /** Pick an active job (unless given) and confirm in a modal; the job id or undefined. @param {string} [id] */
    async function chooseCancel(id) {
      const active = current.active.filter(v => v.phase !== 'cancelling');
      if (!id) {
        if (!active.length) {
          void vscode.window.showInformationMessage('SCC: no active jobs to cancel.');
          return undefined;
        }
        const pick = await vscode.window.showQuickPick(active.map(v => ({
          label: `$(circle-slash) ${v.job.name}`, id: v.job.id,
          description: `${v.job.id} · ${v.running} running · ${v.queued} queued`,
        })), { title: 'Cancel which SCC job?', placeHolder: 'The job is deleted with qdel after you confirm' });
        if (!pick) return undefined;
        id = pick.id;
      }
      const v = active.find(x => x.job.id === id);
      if (!v) {
        void vscode.window.showWarningMessage(`SCC: job ${id} is not active, so there is nothing to cancel.`);
        return undefined;
      }
      const what = v.total > 1
        ? `stops its ${v.running} running task(s) and removes ${v.queued} queued one(s)`
        : v.running ? 'stops it' : 'removes it from the queue';
      const del = { title: 'Delete job (qdel)' };
      const keep = { title: 'Keep job', isCloseAffordance: true };
      const ok = testCancel ?? (await vscode.window.showWarningMessage(`Delete SCC job ${v.job.name} (${id}) with qdel?`, {
        modal: true,
        detail: `qdel ${what}. Logs and results written so far are fetched afterwards. This can't be undone.`,
      }, del, keep)) === del;
      testCancel = undefined;
      return ok && /^[0-9]+$/.test(id) ? id : undefined;
    }

    /** @param {string} id */
    async function openJob(id) {
      const job = rec && rec.jobs && rec.jobs[id];
      if (!job) return;
      const logs = await jobLogs(job);
      if (!logs.length) {
        const choice = await vscode.window.showInformationMessage(
          `No log for ${job.name} (${id}) in logs/ yet. Logs arrive with the results.`, 'Open script');
        if (choice) await vscode.window.showTextDocument(file(job.script));
        return;
      }
      let target = logs[0];
      if (logs.length > 1) {
        const picked = await vscode.window.showQuickPick(logs.map(l => ({ ...l.item, log: l })), {
          title: `${job.name} (${id}) · task logs`, placeHolder: 'Select a task log', matchOnDescription: true,
        });
        if (!picked) return;
        target = picked.log;
      }
      await vscode.window.showTextDocument(target.uri, { preview: true });
    }

    /** @param {model.Job} job */
    async function jobLogs(job) {
      let names;
      try { names = await vscode.workspace.fs.readDirectory(file('logs')); } catch { return []; }
      const tasks = job.tasks || {};
      const files = names.filter(([n, type]) => type === vscode.FileType.File && n.endsWith('.log')).map(([n]) => n);
      const own = `${job.name}.${job.id}.`;
      const picked = files.filter(n => n.startsWith(own)).map(n => ({ n, tid: n.slice(own.length, -4) }));
      // Older scripts log as NAME.TASK.log, without the job ID (L9). That form is taken only for
      // an array's own task IDs, from files written since it was submitted: a resubmitted job
      // must never open an older run's NAME.OTHERID.log (review X2-1).
      if (!picked.length && (job.ntasks || 1) > 1) {
        for (const n of files.filter(x => x.startsWith(`${job.name}.`))) {
          const tid = n.slice(job.name.length + 1, -4);
          if (!/^\d+$/.test(tid) || !Object.prototype.hasOwnProperty.call(tasks, tid)) continue;
          try {
            const st = await vscode.workspace.fs.stat(file(`logs/${n}`));
            if (st.mtime / 1000 >= (job.submitted || 0) - 60) picked.push({ n, tid });
          } catch { /* gone meanwhile */ }
        }
      }
      return picked
        .map(({ n, tid }) => {                               // tid: '' for the job's single log
          const t = tasks[tid] || {};
          const failed = t.state === 'failed';
          const rank = failed ? 2 : t.state === 'stopped' ? 1 : 0;
          const desc = [t.state, t.host, t.exit != null ? `exit ${t.exit}` : ''].filter(Boolean).join(' · ');
          return {
            uri: file(`logs/${n}`), rank, order: Number(tid) || 0,
            item: { label: `${failed ? '$(error)' : rank ? '$(debug-pause)' : t.state === 'ok' ? '$(pass)' : '$(file)'} ${tid ? `task ${tid}` : n}`,
              description: desc },
          };
        })
        .sort((a, b) => b.rank - a.rank || a.order - b.order);
    }

    /** @type {boolean|undefined} */ let testCancel;
    let timer = /** @type {NodeJS.Timeout|undefined} */ (undefined);
    const soon = () => { clearTimeout(timer); timer = setTimeout(() => void reload(), DEBOUNCE_MS); };
    const watcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(f, '.scc/{jobs.json,watch.heartbeat}'));
    const confWatcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(f, '{scc.toml,pyproject.toml}'));
    const interval = setInterval(() => void reload(), POLL_MS);
    const own = vscode.Disposable.from(
      item, watcher, confWatcher,
      watcher.onDidChange(soon), watcher.onDidCreate(soon), watcher.onDidDelete(soon),
      confWatcher.onDidChange(() => void readConfig().then(render)),
      vscode.workspace.onDidChangeConfiguration(e => { if (e.affectsConfiguration('scc')) render(); }),
      { dispose: () => { clearInterval(interval); clearTimeout(timer); } },
    );
    context.subscriptions.push(own);
    void readConfig().then(reload);
    void reload();
    return { showJobs, chooseCancel, dispose: () => own.dispose(),     // the folder left the workspace (X2-7)
      _testCancel: (/** @type {boolean} */ v) => { testCancel = v; } };
  }

  // for test/integration.js only: another extension must not be able to answer the pickers
  if (context.extensionMode !== vscode.ExtensionMode.Test) return {};
  return {
    _testAnswerSubmit: (/** @type {boolean} */ ok) => { testAnswer = ok; },
    _testAnswerCancel: (/** @type {boolean} */ ok) => project && project._testCancel(ok),
    _folder: () => folder,
    _makeTask: makeTask,
    /** The real submit picker: its focus at first and after typing "s", and whether Enter then
     * submits (review X2-10). */
    _testSubmitPicker: async () => {
      const answer = confirmSubmit({ script: 'jobs/x.sh', to: 'scc:/projectnb/x', points: ['array 4 tasks'], warnings: [] });
      const qp = /** @type {vscode.QuickPick<any>} */ (submitPicker);
      const wait = (/** @type {number} */ ms) => new Promise(r => setTimeout(r, ms));
      await wait(300);
      const first = qp.activeItems.map(i => i.label);
      qp.value = 's';
      await wait(300);
      const typed = qp.activeItems.map(i => i.label);
      await vscode.commands.executeCommand('workbench.action.acceptSelectedQuickOpenItem');
      await wait(300);
      const stillOpen = submitPicker === qp;
      const cleared = qp.value === '';
      qp.hide();
      return { first, typed, stillOpen, cleared, submitted: await answer };
    },
  };
}

/** A file's modification time (ms), or -1. @param {vscode.WorkspaceFolder} f @param {string} p */
async function mtimeOf(f, p) {
  try { return (await vscode.workspace.fs.stat(vscode.Uri.joinPath(f.uri, p))).mtime; } catch { return -1; }
}

/** @param {vscode.WorkspaceFolder} f @param {string} p @returns {Promise<string|null>} */
async function readText(f, p) {
  try { return decoder.decode(await vscode.workspace.fs.readFile(vscode.Uri.joinPath(f.uri, p))); } catch { return null; }
}

/** @param {vscode.WorkspaceFolder} f */
async function isNewStyle(f) {
  if (await readText(f, 'scc.toml') != null) return true;
  const py = await readText(f, 'pyproject.toml');
  return py != null && /^\s*\[tool\.scc(\]|\.)/m.test(py);
}

/** The first folder set up for the kit: settings (new) or an old-style install or job record. @param {readonly vscode.WorkspaceFolder[]} folders */
async function kitFolder(folders) {
  for (const f of folders) {
    if (await isNewStyle(f)) return f;
  }
  for (const f of folders) {
    for (const p of ['tools/scc_jobs.py', '.scc/jobs.json']) {
      if (await readText(f, p) != null) return f;
    }
  }
  return undefined;
}

function deactivate() {}

module.exports = { activate, deactivate };
