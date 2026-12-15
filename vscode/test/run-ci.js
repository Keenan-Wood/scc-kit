// Runs integration.js in a downloaded VS Code: in CI, under `xvfb-run -a` on Linux.
//   npm install --no-save --no-package-lock --prefix vscode/test @vscode/test-electron@2
//   xvfb-run -a node vscode/test/run-ci.js
// The scratch project and its user settings come from make-project.sh, so scc.cliPath is the
// stub before the extension starts (integration.js stops at once if it isn't): nothing real is
// checked, submitted or cancelled. Exits 1 if any check failed or none ran.
'use strict';
const path = require('path');
const fs = require('fs');
const os = require('os');
const cp = require('child_process');
const { runTests } = require('@vscode/test-electron');

(async () => {
  const repo = path.resolve(__dirname, '..', '..');
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'scc-it-'));
  const proj = path.join(scratch, 'proj');
  const udd = path.join(scratch, 'udd');
  cp.execFileSync('bash', [path.join(__dirname, 'make-project.sh'), proj, udd], { stdio: 'inherit' });
  try {
    await runTests({
      extensionDevelopmentPath: path.join(repo, 'vscode'),
      extensionTestsPath: path.join(__dirname, 'integration.js'),
      launchArgs: [proj, '--user-data-dir', udd, '--extensions-dir', path.join(scratch, 'ext'),
        '--disable-extensions', '--disable-workspace-trust'],
    });
  } catch (e) {
    console.error(`VS Code test run: ${e}`);
  }
  let out = { pass: [], fail: ['no results written (the test did not run)'] };
  try { out = JSON.parse(fs.readFileSync(path.join(proj, 'scc-status-test.json'), 'utf8')); } catch { /* reported */ }
  console.log(`${out.pass.length} check(s) passed`);
  for (const f of out.fail) console.log(`FAIL ${f}`);
  process.exit(out.fail.length || !out.pass.length ? 1 : 0);
})();
