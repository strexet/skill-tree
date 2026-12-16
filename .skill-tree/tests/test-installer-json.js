'use strict';

const assert = require('node:assert/strict');
const {spawnSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

for (const action of ['dry-run', 'installed']) {
  test('project installer writes one JSON result for ' + action, t => {
    const project = fs.mkdtempSync(path.join(os.tmpdir(), 'installer-json-'));
    t.after(() => fs.rmSync(project, {recursive: true, force: true}));
    const args = [path.resolve(__dirname, '../bin/install.js'), '--project', '--target', project,
      '--only', 'codex', '--flavor', 'general', '--skills', 'skill-tree-full-cycle'];
    if (action === 'dry-run') args.push('--dry-run');
    const run = spawnSync(process.execPath, args, {encoding: 'utf8'});
    assert.equal(run.status, 0, run.stderr);
    const rows = JSON.parse(run.stdout);
    assert.ok(Array.isArray(rows));
    assert.deepEqual(rows.map(({ok, provider, action}) => ({ok, provider, action})),
      [{ok: true, provider: 'codex', action}]);
    assert.match(run.stderr, /Documentation setup remains separate/);
    assert.equal(fs.existsSync(path.join(project, '.skill-tree/installation/profile.json')), action === 'installed');
  });
}
