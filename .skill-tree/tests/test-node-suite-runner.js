'use strict';

const assert = require('node:assert/strict');
const {spawn, spawnSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {setTimeout: delay} = require('node:timers/promises');
const test = require('node:test');

function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'skill-tree-node-runner-'));
  t.after(() => fs.rmSync(root, {recursive: true, force: true}));
  const tests = path.join(root, 'tests');
  const scripts = path.join(root, 'scripts');
  fs.mkdirSync(tests);
  fs.mkdirSync(scripts);
  const runner = path.join(scripts, 'run-node-tests.js');
  fs.copyFileSync(path.resolve(__dirname, '../scripts/run-node-tests.js'), runner);
  return {
    root, tests, runner,
    add(name, source) { fs.writeFileSync(path.join(tests, name), source); },
    run(concurrency = '1') {
      const env = {...process.env, SKILL_TREE_NODE_TEST_CONCURRENCY: concurrency};
      delete env.NODE_TEST_CONTEXT;
      return spawnSync(process.execPath, [runner], {env, cwd: root, encoding: 'utf8', timeout: 15_000});
    },
  };
}

test('the node suite discovers all test files, starts observed long files early and emits one TAP verdict', t => {
  const setup = fixture(t);
  setup.add('test-a.js', "require('node:test')('alphabetical remainder', () => {});");
  setup.add('test-director-project-setup.js', "require('node:test')('long integration', () => {});");
  setup.add('helper.js', "throw Error('helper was executed');");
  const result = setup.run();
  assert.ifError(result.error);
  assert.equal(result.status, 0, result.stdout + result.stderr);
  assert.match(result.stdout, /^TAP version 13$/m);
  assert.match(result.stdout, /^# tests 2$/m);
  assert.match(result.stdout, /^# pass 2$/m);
  assert.match(result.stdout, /^# fail 0$/m);
  assert.equal(result.stdout.match(/^1\.\.2$/gm).length, 1);
  assert.match(result.stdout, /# Subtest: alphabetical remainder/);
  assert.match(result.stdout, /# Subtest: long integration/);
  const major = Number(process.versions.node.split('.')[0]);
  if (major >= 22) {
    assert.ok(result.stdout.indexOf('# Subtest: long integration') <
      result.stdout.indexOf('# Subtest: alphabetical remainder'));
  }
});

test('the node suite fails for failed tests, empty discovery and invalid worker overrides', t => {
  const setup = fixture(t);
  const empty = setup.run();
  assert.ifError(empty.error);
  assert.notEqual(empty.status, 0);
  assert.match(empty.stderr, /No Node test files were discovered/);
  setup.add('test-broken.js', "require('node:test')('fixture assertion', () => { throw Error('broken'); });");
  const invalidWorkers = setup.run('0');
  assert.ifError(invalidWorkers.error);
  assert.notEqual(invalidWorkers.status, 0);
  assert.match(invalidWorkers.stderr, /must be a positive integer/);
  const failed = setup.run();
  assert.ifError(failed.error);
  assert.notEqual(failed.status, 0);
  assert.match(failed.stdout, /^# tests 1$/m);
  assert.match(failed.stdout, /^# fail 1$/m);
});

test('the node suite preserves the native verdict for an expected todo failure', t => {
  const setup = fixture(t);
  setup.add('test-todo.js', [
    "const test = require('node:test');",
    "test('ordinary pass', () => {});",
    "test('expected failure', {todo: 'fixture'}, () => { throw Error('todo'); });",
  ].join('\n'));
  const result = setup.run();
  assert.ifError(result.error);
  const env = {...process.env};
  delete env.NODE_TEST_CONTEXT;
  const native = spawnSync(process.execPath, ['--test', path.join(setup.tests, 'test-todo.js')], {
    env, cwd: setup.root, encoding: 'utf8', timeout: 15_000,
  });
  assert.ifError(native.error);
  assert.equal(result.status, native.status, result.stdout + result.stderr);
  assert.match(result.stdout, /^# tests 2$/m);
  assert.match(result.stdout, /^# pass 1$/m);
  assert.match(result.stdout, /^# fail 0$/m);
  assert.match(result.stdout, /^# todo 1$/m);
});

test('the node suite discovers a test symlink and cleans up the child on coordinator cancellation',
  {skip: process.platform === 'win32'}, async t => {
    const setup = fixture(t);
    const marker = path.join(setup.root, 'worker-pid');
    setup.add('control.cjs', [
      "const fs = require('node:fs');",
      "const test = require('node:test');",
      `test('pending worker', () => { fs.writeFileSync(${JSON.stringify(marker)}, String(process.pid)); return new Promise(resolve => setTimeout(resolve, 30000)); });`,
    ].join('\n'));
    fs.symlinkSync('control.cjs', path.join(setup.tests, 'test-control.js'));
    const env = {...process.env, SKILL_TREE_NODE_TEST_CONCURRENCY: '1'};
    delete env.NODE_TEST_CONTEXT;
    const child = spawn(process.execPath, [setup.runner], {cwd: setup.root, env, stdio: 'ignore'});
    const closed = new Promise((resolve, reject) => {
      child.once('error', reject);
      child.once('close', resolve);
    });
    let worker;
    try {
      const started = Date.now();
      while (!fs.existsSync(marker) && Date.now() - started < 5000 && child.exitCode === null) {
        await delay(20);
      }
      assert.ok(fs.existsSync(marker), 'the symlinked test worker started');
      worker = Number(fs.readFileSync(marker, 'utf8'));
      assert.ok(child.kill('SIGTERM'));
      const timeout = new AbortController();
      try {
        const status = await Promise.race([
          closed,
          delay(5000, undefined, {signal: timeout.signal}).then(() => assert.fail('coordinator did not exit')),
        ]);
        assert.notEqual(status, 0);
      } finally {
        timeout.abort();
      }
      assert.throws(() => process.kill(worker, 0), {code: 'ESRCH'});
    } finally {
      if (child.exitCode === null && child.signalCode === null) child.kill('SIGKILL');
      if (worker) {
        try {
          process.kill(worker, 'SIGKILL');
        } catch (error) {
          if (error.code !== 'ESRCH') throw error;
        }
      }
    }
  });
