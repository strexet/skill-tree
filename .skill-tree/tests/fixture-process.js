'use strict';

const {spawnSync} = require('node:child_process');
const path = require('node:path');
const {performance} = require('node:perf_hooks');

// Per-child limits in milliseconds. The profile handoff includes installation,
// recovery verification after a lost response and final admission verification.
const installationTimeouts = Object.freeze({
  cli: 120000,
  providerMatrix: 240000,
  profileHandoff: 240000,
});

function operation(command, args) {
  // Fixture commands can contain scripts, absolute paths and inline request data.
  const name = path.basename(command);
  const executable = ['node', 'node.exe', 'python3', 'git', 'sh'].includes(name) ? name : 'child';
  const scripts = ['install.js', 'install.sh', 'manager.js', 'workflow-state.py', 'pr-review-state.py',
    'test-pr-review-cycle.py', 'plugin-hooks.js'];
  const script = args.slice(0, 2).map(arg => path.basename(String(arg))).find(arg => scripts.includes(arg));
  const action = ['--verify', '--uninstall', '--refresh-profile', '--rollback', '--recover', '--dry-run',
    '--list', 'prepare-worktree-profile', 'init', 'rev-parse', 'commit', 'select', 'start', 'begin', 'advance'].find(flag => args.includes(flag));
  return [executable, script, action].filter(Boolean).join(' ');
}

function runFixture(command, args, options = {}) {
  const started = performance.now();
  const result = spawnSync(command, args, options);
  // Expected refusals still need their exit code and diagnostic assertions.
  if (!result.error && !result.signal && Number.isInteger(result.status)) return result;
  const elapsed = Math.round(performance.now() - started);
  const deadline = options.timeout ? options.timeout + 'ms' : 'none';
  throw new Error('Fixture process interrupted (' + operation(command, args) + ') ' +
    'elapsed=' + elapsed + 'ms deadline=' + deadline + ' status=' + result.status +
    ' signal=' + result.signal + ' code=' + (result.error?.code || 'none'));
}

module.exports = {installationTimeouts, runFixture};
