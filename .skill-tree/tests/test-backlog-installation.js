const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

const core = path.resolve(__dirname, '..');
const operation = 'skill-tree-add-pending-task';
const backlogId = 'B-b9ed578d-a48f-46bf-b9df-ef35b87ccd5c';
const batchId = 'IB-584236de-4b49-4a07-b75a-1a56283de051';

function run(command, args, cwd) {
  const result = spawnSync(command, args, { cwd, timeout: 45000, encoding: 'utf8' });
  assert.equal(result.status, 0, result.stderr + result.stdout);
  return result.stdout;
}

test('every composed flavor includes the workflow and intake contract', () => {
  const workflow = fs.readFileSync(path.join(core, 'common/scripts/workflow-state.py'), 'utf8');
  for (const flavor of ['general', 'web', 'unity', 'director']) {
    const packaged = path.join(core, 'skills', flavor, operation);
    assert.equal(fs.readFileSync(path.join(packaged, 'scripts/workflow-state.py'), 'utf8'), workflow);
    assert.match(fs.readFileSync(path.join(packaged, 'SKILL.md'), 'utf8'), /Backlog transfer contract/);
    assert.match(fs.readFileSync(path.join(packaged, 'references/pending-task-intake.md'), 'utf8'), /backlog-transfer-preview/);
  }
});

test('installed, standalone entry point previews and moves an exact Backlog finding', t => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'skill-tree-backlog-install-'));
  t.after(() => fs.rmSync(scratch, { recursive: true, force: true }));
  const project = path.join(scratch, 'project');
  const future = path.join(project, '.skill-tree/documents/future.md');
  fs.mkdirSync(path.dirname(future), { recursive: true });
  fs.writeFileSync(path.join(project, 'package.json'), '{"scripts":{"test":"node --test"}}');
  fs.writeFileSync(future, [
    '# Future Work', '', '## Pending Task Format', '', '## Pending Queue', '',
    '## Prioritized Next Changes', '', '## Backlog', '', '### Installed fixture', '',
    '```yaml', 'id: ' + backlogId, 'priority: 62', 'status: Backlog', 'parent_pending_ids: []',
    'processing_run_id: null', 'root_task_id: null', 'related_task_id: null',
    'relation: main', 'depends_on: []', '```', '', 'Evidence:', '- Keep the installed fixture.', '',
  ].join('\n'));
  run(process.execPath, [path.join(core, 'bin/install.js'), '--target', project, '--project',
    '--only', 'codex', '--flavor', 'general', '--skills', operation], scratch);
  const isolated = path.join(scratch, 'standalone');
  fs.cpSync(path.join(project, '.agents/skills', operation), isolated, { recursive: true });
  const helper = path.join(isolated, 'scripts/workflow-state.py');
  const request = path.join(scratch, 'request.json');
  run('python3', ['-B', helper, 'refresh', project], scratch);

  const before = fs.readFileSync(future, 'utf8');
  fs.writeFileSync(request, JSON.stringify({ backlog_ids: [backlogId] }));
  const preview = JSON.parse(run('python3', ['-B', helper, 'backlog-transfer-preview',
    project, '--input', request], scratch));
  assert.equal(preview.entries[0].id, backlogId);
  assert.equal(fs.readFileSync(future, 'utf8'), before);
  fs.writeFileSync(request, JSON.stringify({
    backlog_ids: [backlogId], intake_batch_id: batchId, expected_source_hash: preview.source_hash,
  }));
  const args = ['-B', helper, 'backlog-transfer', project, '--input', request];
  const receipt = JSON.parse(run('python3', args, scratch));
  assert.deepEqual(JSON.parse(run('python3', args, scratch)), receipt);
  assert.equal(receipt.backlog_origins[0].metadata.id, backlogId);
  const state = JSON.parse(fs.readFileSync(path.join(path.dirname(future), 'future.json')));
  assert.deepEqual(state.tasks.map(task => [task.id, task.status, task.priority]),
    [[receipt.items[0].id, 'Pending', 62]]);
  const text = fs.readFileSync(future, 'utf8');
  assert.match(text, /Keep the installed fixture/);
  assert.doesNotMatch(text, new RegExp('id: ' + backlogId));
});
