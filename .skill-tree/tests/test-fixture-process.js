'use strict';

const assert = require('node:assert/strict');
const path = require('node:path');
const test = require('node:test');
const {runFixture} = require('./fixture-process.js');

test('fixture processes preserve normal output and expected refusal results', () => {
  for (const status of [0, 2]) {
    const result = runFixture(process.execPath, ['-e',
      'process.stdin.pipe(process.stdout); process.stderr.write("diagnostic"); process.exitCode=' + status],
    {input: 'request', encoding: 'utf8', timeout: 10000});
    assert.equal(result.status, status);
    assert.equal(result.stdout, 'request');
    assert.equal(result.stderr, 'diagnostic');
  }
});

test('fixture deadline reports process metadata without arguments or captured output', () => {
  const script = 'console.error("private-output"); setInterval(() => {}, 1000)';
  assert.throws(() => runFixture(process.execPath, ['-e', script, '--', 'private-argument'],
    {timeout: 250}), error => {
    assert.match(error.message, /interrupted \(node(?:\.exe)?\) elapsed=\d+ms deadline=250ms/);
    assert.match(error.message, /code=ETIMEDOUT/);
    assert.doesNotMatch(error.message, /private|setInterval/);
    return true;
  });
});

test('a missing fixture executable exposes only known operation labels', () => {
  const missing = path.join(__dirname, 'private-executable');
  const cli = path.join('private-root', 'install.js');
  assert.throws(() => runFixture(missing, [cli, '--target', 'private-target', '--verify']), error => {
    assert.match(error.message, /\(child install\.js --verify\).*deadline=none.*code=ENOENT/);
    assert.doesNotMatch(error.message, /private|--target/);
    return true;
  });
});

test('a terminated fixture reports the signal even without a spawn error', {skip: process.platform === 'win32'}, () => {
  assert.throws(() => runFixture(process.execPath, ['-e', 'process.kill(process.pid, "SIGTERM")'],
    {timeout: 10000}), /status=null signal=SIGTERM code=none/);
});

test('installation fixtures bound broad planning and allow profile recovery', () => {
  const {installationTimeouts} = require('./fixture-process.js');
  assert.ok(installationTimeouts);
  assert.equal(installationTimeouts.cli, 120000);
  assert.equal(installationTimeouts.providerMatrix, 240000);
  // A lost install response can require two 40 s verification calls.
  assert.ok(installationTimeouts.profileHandoff > 120000 + 2 * 40000);
  assert.ok(installationTimeouts.profileHandoff <= 240000);
});

test('a failed profile handoff exposes its operation without paths or run IDs', () => {
  const missing = path.join(__dirname, 'private-executable');
  const args = ['-B', 'private/workflow-state.py', 'prepare-worktree-profile', '/private', '--run-id', 'private'];
  assert.throws(() => runFixture(missing, args, {timeout: 1000}), error => {
    assert.match(error.message, /workflow-state\.py prepare-worktree-profile.*deadline=1000ms.*ENOENT/);
    assert.doesNotMatch(error.message, /private|--run-id/);
    return true;
  });
});
