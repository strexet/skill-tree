'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');

const dir = path.join(__dirname, '../examples/monitor');
const read = file => fs.readFileSync(path.join(dir, file), 'utf8');
const report = () => JSON.parse(read('baseline.json'));

function verifySamples(data, recorded) {
  for (const name of ['idle', 'normal', 'parallel', 'long_history']) {
    const scenario = data.scenarios[name];
    const { off_a, off_b, watch, batch } = scenario;
    if (recorded) assert.ok(watch && batch);
    for (const arm of [off_a, off_b, watch, batch].filter(Boolean)) {
      const expected = data.blocks * data.steps * scenario.writers;
      assert.equal(arm.commits, expected);
      assert.equal(arm.digest, off_a.digest);
      assert.equal(arm.reader_write_bytes, 0);
      assert.equal(arm.reader_locks, 0);
      assert.equal(arm.reader_read_bytes, arm.refreshes * scenario.state_bytes);
      assert.equal(arm.writer_write_bytes, off_a.writer_write_bytes);
      assert.equal(arm.writer_read_bytes, off_a.writer_read_bytes);
      assert.equal(arm.block_ms.length, data.blocks);
      if (expected) {
        for (const metric of ['wall_ms', 'cpu_ms', 'wait_ms', 'hold_ms']) {
          assert.ok(arm[metric].p95 >= arm[metric].p50 && arm[metric].p50 >= 0);
        }
        assert.ok(arm.writer_write_bytes > 0 && arm.writer_read_bytes > 0);
        if (recorded || process.platform !== 'win32') assert.ok(arm.writer_peak_mib > 0);
      }
      if ((arm !== watch && arm !== batch) || !expected) {
        assert.equal(arm.refreshes, 0);
        assert.equal(arm.lag_ms, null);
      } else {
        assert.ok(arm.refreshes >= data.blocks && arm.refreshes <= expected);
        assert.equal(arm.final_seen, data.blocks);
        assert.ok(arm.lag_ms.p95 >= 0 && arm.oldest_ms.p95 >= arm.lag_ms.p95);
      }
    }
  }
}

test('disposable storage exercises real commits, contention and idle controls', () => {
  const data = JSON.parse(execFileSync('python3', ['-B', path.join(dir, 'baseline.py'), '--smoke'],
    { timeout: 60000, cwd: dir, encoding: 'utf8' }));
  assert.equal(data.coverage, null);
  assert.equal(data.scenarios.parallel.writers, 2);
  assert.ok(data.scenarios.long_history.state_bytes > data.scenarios.normal.state_bytes);
  verifySamples(data, false);
  assert.deepEqual(data.usage, { codex: 1000, claude: 1000, missing: null, conflict: null,
    absent_actor: null, failed_check: null, shared_operation: 1000, shared_task: null });
});

test('recorded evidence includes matched controls with no copied operational identifiers', () => {
  const data = report();
  assert.ok(data.steps * data.blocks >= 30);
  verifySamples(data, true);
  assert.doesNotMatch(JSON.stringify(data), /(?:WR|T|P|DR|E|IB)-[0-9a-f]{8}-|\/Users\/|\/home\/|@/i);
});

test('coverage denominators separate timestamps, checks and task attribution', () => {
  const { queue, outcomes, events, directors, decisions, decode } = report().coverage;
  assert.equal(queue.total, queue.pending + queue.ready);
  assert.ok(queue.claimed_ready >= queue.begun_ready);
  assert.ok(outcomes.total >= outcomes.completed && outcomes.completed >= outcomes.linked);
  assert.ok(outcomes.linked >= outcomes.timed && outcomes.timed > 0);
  assert.ok(outcomes.checked > 0 && outcomes.checked <= outcomes.completed);
  assert.ok(events.total >= events.stamped && events.stamped > 0);
  assert.ok(directors >= 0);
  assert.ok(decisions.delegated_provider <= decisions.attempts);
  assert.equal(decode.ledger.rows, outcomes.total);
  assert.ok(decode.suffix.rows > 0 && decode.suffix.rows < outcomes.total);
  assert.ok(decode.suffix.bytes <= 262144);
  assert.equal(decode.state.rows, queue.total);
});

test('report retains every performance and quality gate and the reproduction commands', () => {
  const content = read('baseline.md');
  for (const marker of ['--project', '--smoke', 'p95', 'CPU', 'RSS', 'lock', 'freshness',
    'model requests', 'prompt tokens', 'equivalent accepted outcomes', 'Director', 'Claude', 'Codex']) {
    assert.ok(content.includes(marker), marker);
  }
  for (const scenario of ['normal', 'parallel', 'long_history']) {
    const { off_a, off_b, watch, batch } = report().scenarios[scenario];
    for (const arm of [off_a, off_b, watch, batch]) assert.ok(content.includes(String(arm.wall_ms.p95)));
  }
});

test('a bounded history page starts at a record boundary even inside a large row', () => {
  const script = [
    'import runpy, json',
    "costs = runpy.run_path('baseline.py')['read_costs']",
    "last = b'{\"n\":1}\\n{\"n\":2}\\n'",
    "ledger = json.dumps({'first': 'x' * 262144}).encode() + b'\\n' + last",
    "page = costs(b'{\"tasks\":[]}', ledger)['suffix']",
    "print(page['rows'], page['bytes'], len(last))",
  ].join('\n');
  const [rows, payload, expected] = execFileSync('python3', ['-B', '-c', script],
    { cwd: dir, encoding: 'utf8' }).trim().split(' ').map(Number);
  assert.equal(rows, 2);
  assert.equal(payload, expected);
});

test('the independent long-history repeat preserves all writes and final snapshots', () => {
  const { repeat } = report();
  assert.ok(repeat.blocks >= 16);
  const { off_a, off_b, watch, batch } = repeat.scenarios.long_history;
  for (const arm of [off_a, off_b, watch, batch]) {
    assert.equal(arm.commits, repeat.blocks * repeat.steps);
    assert.equal(arm.digest, off_a.digest);
    assert.equal(arm.writer_write_bytes, off_a.writer_write_bytes);
    assert.equal(arm.writer_read_bytes, off_a.writer_read_bytes);
    assert.ok(read('baseline.md').includes(String(arm.wall_ms.p95)));
  }
  for (const arm of [watch, batch]) assert.equal(arm.final_seen, repeat.blocks);
});
