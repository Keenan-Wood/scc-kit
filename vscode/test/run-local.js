// Runs integration.js in the VS Code installed on this computer: the local counterpart of
// run-ci.js (which downloads one), with no npm and nothing to install.
//   node vscode/test/run-local.js [SCRATCH]
// SCRATCH, a new or empty folder (default: a new temporary one), gets the scratch project (proj),
// the user-data folder (udd), the extensions folder (ext) and VS Code's output (code.log).
// make-project.sh makes the project and points scc.cliPath at the stub (in WSL on Windows), so
// nothing real is checked, submitted or cancelled: integration.js stops at once otherwise.
// VS Code is SCC_TEST_CODE if set (its executable, not the `code` launcher script), else the
// usual install folders. Prints the results; exits 1 if any check failed or none ran.
'use strict';
const path = require('path');
const fs = require('fs');
const os = require('os');
const cp = require('child_process');

const repo = path.resolve(__dirname, '..', '..');
const win = process.platform === 'win32';

/** @param {string} msg @returns {never} */
function stop(msg) {
  console.error(`run-local: ${msg}`);
  process.exit(2);
}

function scratchDir(arg) {
  if (!arg) return fs.mkdtempSync(path.join(os.tmpdir(), 'scc-it-'));
  const dir = path.resolve(arg);
  if (fs.existsSync(dir) && fs.readdirSync(dir).length) stop(`${dir} isn't empty: give a new folder`);
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

function codeExe() {
  if (process.env.SCC_TEST_CODE) return process.env.SCC_TEST_CODE;
  const home = os.homedir();
  const mac = app => [path.join(app, 'Contents', 'MacOS', 'Electron'), path.join(app, 'Contents', 'MacOS', 'Code')];
  const tries = win
    ? [process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, 'Programs', 'Microsoft VS Code', 'Code.exe'),
      process.env.ProgramFiles && path.join(process.env.ProgramFiles, 'Microsoft VS Code', 'Code.exe')]
    : process.platform === 'darwin'
      ? [...mac('/Applications/Visual Studio Code.app'), ...mac(path.join(home, 'Applications', 'Visual Studio Code.app'))]
      : ['/usr/share/code/code'];
  const found = tries.find(p => p && fs.existsSync(p));
  if (!found) stop("VS Code wasn't found in its usual folders: set SCC_TEST_CODE to its executable");
  return found;
}

// A Windows path as WSL sees it (/mnt/c/...)
const wslPath = p => cp.execFileSync('wsl.exe', ['-e', 'wslpath', '-a', p.replace(/\\/g, '/')],
  { encoding: 'utf8' }).trim();

const scratch = scratchDir(process.argv[2]);
const proj = path.join(scratch, 'proj');
const udd = path.join(scratch, 'udd');
const code = codeExe();
const make = path.join(__dirname, 'make-project.sh');
if (win) cp.execFileSync('wsl.exe', ['-e', 'bash', wslPath(make), wslPath(proj), wslPath(udd)], { stdio: 'inherit' });
else cp.execFileSync('bash', [make, proj, udd], { stdio: 'inherit' });

console.log(`VS Code: ${code}\nscratch: ${scratch}`);
const log = fs.openSync(path.join(scratch, 'code.log'), 'w');
// Inherited from VS Code's own node (or a task it started), this would make Code a plain node
const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
const r = cp.spawnSync(code, [
  `--extensionDevelopmentPath=${path.join(repo, 'vscode')}`,
  `--extensionTestsPath=${path.join(__dirname, 'integration.js')}`,
  '--user-data-dir', udd, '--extensions-dir', path.join(scratch, 'ext'),
  '--disable-extensions', '--disable-workspace-trust', proj,
], { stdio: ['ignore', log, log], timeout: 300000, env });
fs.closeSync(log);
if (r.error) console.error(`VS Code test run: ${r.error.message}`);

let out = { pass: [], fail: ['no results written (the test did not run): see code.log'] };
try { out = JSON.parse(fs.readFileSync(path.join(proj, 'scc-status-test.json'), 'utf8')); } catch { /* reported */ }
console.log(`${out.pass.length} check(s) passed`);
for (const f of out.fail) console.log(`FAIL ${f}`);
process.exit(out.fail.length || !out.pass.length ? 1 : 0);
