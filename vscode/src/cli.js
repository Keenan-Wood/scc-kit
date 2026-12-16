// @ts-check
'use strict';
/**
 * Running the `scc` command (scc-kit; on Windows installed in WSL) from VS Code.
 *
 * The extension host runs on Windows (extensionKind "ui") for both kinds of window:
 * - a folder opened in Windows: commands go through `wsl.exe -e bash -lc`, started in the
 *   folder (wsl.exe translates the Windows working directory);
 * - a folder opened through WSL (vscode-remote://wsl+Distro/...): tasks run in WSL already,
 *   so they call bash directly; background processes started from here use
 *   `wsl.exe -d Distro --cd /linux/path`.
 * On Linux or macOS everything calls bash directly. `bash -lc` loads the login profile, which
 * puts ~/.local/bin (where `uv tool install` puts scc) on PATH. The setting scc.cliPath
 * replaces the command name.
 */
const vscode = require('vscode');
const cp = require('child_process');
const path = require('path');

/** @param {vscode.WorkspaceFolder} folder */
function isRemoteWsl(folder) {
  return folder.uri.scheme === 'vscode-remote' && /^wsl\+/.test(folder.uri.authority);
}

/** wsl.exe by its full path: Windows looks for a bare name in the working folder before PATH,
 * so a wsl.exe committed to a repository would run instead (CWE-427; review X2-3). */
function wslExe() {
  return path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'wsl.exe');
}

function cliName() {
  return vscode.workspace.getConfiguration('scc').get('cliPath', '') || 'scc';
}

/** bash -lc 'exec "$0" "$@"' scc ARGS... : no shell quoting of ARGS anywhere. @param {string[]} args */
function bashArgs(args) {
  return ['-lc', 'exec "$0" "$@"', cliName(), ...args];
}

/**
 * How a task runs `scc ARGS` (tasks of a WSL window run inside WSL).
 * @param {string[]} args @param {vscode.WorkspaceFolder} folder
 */
function taskExecution(args, folder) {
  if (isRemoteWsl(folder) || process.platform !== 'win32') {
    return new vscode.ProcessExecution('bash', bashArgs(args), { cwd: folder.uri.path });
  }
  return new vscode.ProcessExecution(wslExe(), ['-e', 'bash', ...bashArgs(args)], { cwd: folder.uri.fsPath });
}

/**
 * How a background process started by the extension runs `scc ARGS`.
 * @param {string[]} args @param {vscode.WorkspaceFolder} folder
 * @returns {{file: string, args: string[], cwd: string|undefined}}
 */
function processCommand(args, folder) {
  if (process.platform !== 'win32') return { file: 'bash', args: bashArgs(args), cwd: folder.uri.fsPath };
  if (isRemoteWsl(folder)) {
    const distro = folder.uri.authority.replace(/^wsl\+/, '');
    return { file: wslExe(), args: ['-d', distro, '--cd', folder.uri.path, '-e', 'bash', ...bashArgs(args)], cwd: undefined };
  }
  // the folder goes to --cd (a Windows path), not as the working folder (review X2-3)
  return { file: wslExe(), args: ['--cd', folder.uri.fsPath, '-e', 'bash', ...bashArgs(args)], cwd: undefined };
}

/**
 * Run `scc ARGS` and collect its output (for quick read-only queries).
 * @param {string[]} args @param {vscode.WorkspaceFolder} folder @param {number} [timeout]
 * @returns {Promise<{code: number, stdout: string, stderr: string}>}
 */
function run(args, folder, timeout = 30_000) {
  const c = processCommand(args, folder);
  return new Promise(resolve => {
    cp.execFile(c.file, c.args, { cwd: c.cwd, timeout, windowsHide: true, maxBuffer: 4 << 20, env: childEnv() },
      (error, stdout, stderr) => {
        if (error && typeof error.code !== 'number') {       // it didn't run, or didn't finish: say why
          const why = error.killed
            ? `no answer within ${timeout / 1000} s${process.platform === 'win32' ? ' (WSL may still be starting; try again)' : ''}`
            : error.code === 'ENOENT' ? `${c.file} not found`
              : String(error.code || error.message);
          resolve({ code: -1, stdout: String(stdout), stderr: `${String(stderr)}\n${why}` });
          return;
        }
        resolve({ code: error ? Number(error.code) : 0, stdout: String(stdout), stderr: String(stderr) });
      });
  });
}

/** The environment for wsl.exe and bash: WSL_UTF8 makes wsl.exe's own messages readable. */
function childEnv() {
  return { ...process.env, WSL_UTF8: '1' };
}

/** Start `scc ARGS` in the background, detached (keepalive, starting the watcher). Its failures
 * go to `onFail` (the output channel; review X2-12).
 * @param {string[]} args @param {vscode.WorkspaceFolder} folder @param {(msg: string) => void} [onFail] */
function spawnDetached(args, folder, onFail = () => {}) {
  const c = processCommand(args, folder);
  const what = `scc ${args.join(' ')}`;
  try {
    const child = cp.spawn(c.file, c.args, { cwd: c.cwd, detached: true, windowsHide: true, stdio: 'ignore', env: childEnv() });
    child.on('error', e => onFail(`${what}: couldn't start: ${e.message}`));
    child.on('exit', code => { if (code) onFail(`${what}: exit ${code}`); });
    child.unref();
  } catch (e) { onFail(`${what}: couldn't start: ${e instanceof Error ? e.message : e}`); }
}

/** Windows windows need a keepalive so WSL (the SSH session, the watcher) keeps running. */
function needsKeepalive(/** @type {vscode.WorkspaceFolder} */ folder) {
  return process.platform === 'win32' && !isRemoteWsl(folder);
}

module.exports = { taskExecution, processCommand, run, spawnDetached, needsKeepalive, isRemoteWsl, cliName, wslExe };
