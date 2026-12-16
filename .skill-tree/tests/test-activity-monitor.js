'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '../examples/monitor/index.html'), 'utf8');
const uuid = '[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}';
const typical = prefix => new RegExp('^' + prefix + '-' + uuid + '$');

function model() {
  const script = html.match(/<script id="scenario">([\s\S]*?)<\/script>/);
  assert.ok(script, 'The offline scenario must be present in the file');
  return vm.runInNewContext(script[1] + '\nscenario', {}, { timeout: 1000 });
}

test('the preview works from a single file with no live sources or storage', () => {
  assert.match(html, /default-src 'none'/);
  assert.match(html, /connect-src 'none'/);
  assert.doesNotMatch(html, /<(?:script|img|iframe|source)\b[^>]*\bsrc=|@import|https?:\/\/|file:\/\//i);
  assert.doesNotMatch(html, /\b(?:fetch|WebSocket|EventSource|XMLHttpRequest|sendBeacon|localStorage|indexedDB|showOpenFilePicker)\b/);
  assert.doesNotMatch(html, /\/Users\/|future\.json|\.skill-tree\/history/);
  for (const tab of ['overview', 'queue', 'agents', 'events']) {
    assert.ok(html.includes('data-tab="' + tab + '"'));
  }
  assert.match(html, /<dialog\b/);
  assert.match(html, /<meta name="viewport"/);
  assert.match(html, /Демо/);
});

test('each step reveals only its own history and references existing sample records', () => {
  const { view, last, run } = model();
  assert.match(run, typical('DR'));
  assert.ok(last >= 4);
  for (let step = 0; step <= last; step++) {
    const { tasks, events, agents } = view(step);
    assert.ok(events.every(e => e.step <= step));
    assert.equal(events.at(-1).step, step);
    assert.equal(new Set(tasks.map(t => t.id)).size, tasks.length);
    for (const task of tasks) {
      assert.match(task.id, typical(task.status === 'Pending' ? 'P' : 'T'));
      assert.match(task.batch, typical('IB'));
      if (task.parent) assert.match(task.parent, typical('P'));
    }
    for (const item of [...events, ...agents]) {
      if (item.key) assert.ok(tasks.some(t => t.key === item.key), item.key);
    }
  }
  const { tasks, agents } = view(last);
  assert.ok(tasks.some(t => t.status === 'Ready' && t.agent));
  assert.ok(tasks.some(t => t.status === 'Ready' && !t.agent));
  assert.ok(agents.some(a => a.wait));
  assert.ok(new Set(agents.map(a => a.project)).size >= 3);
});

test('providers have the same selection behavior and missing metadata stays unknown', () => {
  const { view, last, filter } = model();
  const { agents } = view(last);
  const known = require('../config/providers.json').providers.map(p => p.id);
  for (const agent of agents) assert.ok(!agent.provider || known.includes(agent.provider));
  for (const provider of ['codex', 'claude-code', 'gemini-cli', 'unknown']) {
    const rows = filter(agents, { provider });
    assert.ok(rows.length, provider);
    assert.ok(rows.every(row => (row.provider || 'unknown') === provider));
  }
});

test('queue filters intersect, accept full IDs and preserve the original order', () => {
  const { view, last, filter, ids } = model();
  const { tasks } = view(last);
  for (const status of ['Pending', 'Ready']) {
    const subset = filter(tasks, { status });
    assert.ok(subset.length > 1);
    assert.ok(subset.every(task => task.status === status));
    const { project, topic, batch, id } = subset[0];
    const group = filter(tasks, { status, project, topic, batch });
    assert.deepEqual(group, subset.filter(t => t.project === project && t.topic === topic && t.batch === batch));
    assert.equal(filter(tasks, { query: id.toLowerCase() })[0].id, id);
    assert.equal(ids(group), group.map(t => t.id).join('\n'));
    assert.equal(ids([group[0], group[0]]), id);
  }
  assert.equal(filter(tasks, { query: 'missing-demo-label' }).length, 0);
  assert.equal(ids([]), '');
});

test('a topic can span batches and a batch can be copied without including other tasks', () => {
  const { view, last, filter, ids } = model();
  const { tasks } = view(last);
  const group = filter(tasks, { topic: tasks[0].topic });
  assert.ok(new Set(group.map(t => t.batch)).size > 1);
  const batch = filter(group, { batch: group[0].batch });
  assert.ok(batch.length > 1 && batch.length < group.length);
  assert.equal(ids(batch), tasks.filter(t => t.topic === group[0].topic && t.batch === group[0].batch)
    .map(t => t.id).join('\n'));
});

test('the replay preserves intake lineage and leaves unrelated projects outside the run', () => {
  const { view, last, filter } = model();
  const before = view(1).tasks.filter(t => t.current);
  const after = view(last).tasks;
  assert.ok(before.every(t => t.status === 'Pending'));
  assert.ok(after.some(t => !t.current));
  for (const original of before) {
    const next = after.find(t => t.key === original.key);
    assert.equal(next.batch, original.batch);
    assert.equal(next.parent || next.id, original.id);
  }
  assert.ok(filter(after, { provider: 'unknown' }).every(t => t.agent && !t.provider));
  assert.equal(view(0).agents.length, 0);
  assert.equal(view(last).agents.filter(t => t.wait).length, 1);
});
