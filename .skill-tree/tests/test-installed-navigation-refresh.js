'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const test = require('node:test');

const source = path.resolve(__dirname, '..');
const installer = path.join(source, 'bin/install.js');
const manifestPath = '.skill-tree/skill-tree.json';
const queuePath = '.skill-tree/documents/future.md';
const managerPath = '.skill-tree/installation/manager.js';

function run(command, args, cwd) {
  const result = spawnSync(command, args, {cwd, encoding: 'utf8', timeout: 60000});
  assert.ifError(result.error);
  assert.equal(result.status, 0, result.stdout + result.stderr);
  return result.stdout;
}

function providerRow(stdout) {
  const first = stdout.indexOf('[\n');
  const last = stdout.indexOf('\n]', first);
  return JSON.parse(stdout.slice(first, last + 2))[0];
}

test('verified package update offers the exact catalog refresh and preserves other metadata', t => {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'skill-tree-navigation-')));
  t.after(() => fs.rmSync(root, {recursive: true, force: true}));
  const manifest = path.join(root, manifestPath);
  const queue = path.join(root, queuePath);
  const install = skill => providerRow(run(process.execPath, [
    installer, '--target', root, '--only', 'codex', '--flavor', 'general',
    '--non-interactive', '--skills', skill,
  ], root));

  assert.equal(install('skill-tree-work-through-next').navigation_refresh, undefined);
  fs.mkdirSync(path.dirname(queue), {recursive: true});
  fs.writeFileSync(queue, '# Fixture\n\n## Pending Task Format\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n');
  const unrelatedPackage = path.join(root, '.custom/skills/skill-tree-local/SKILL.md');
  fs.mkdirSync(path.dirname(unrelatedPackage), {recursive: true});
  fs.writeFileSync(unrelatedPackage, '# Unrelated local package\n');
  run('python3', ['-B', path.join(source, 'common/scripts/workflow-state.py'), 'manifest', root, '--apply'], root);
  const initial = JSON.parse(fs.readFileSync(manifest, 'utf8'));
  initial.retention.runs = 27;
  initial.product_note = {label: 'Preserve this field'};
  initial.catalog.find(row => row.name === 'skill-tree-local').product_note = {label: 'Preserve the local catalog annotation'};
  fs.writeFileSync(manifest, JSON.stringify(initial));
  const before = fs.readFileSync(manifest);
  const queueBefore = fs.readFileSync(queue);

  const update = install('skill-tree-whats-next');
  const refresh = update.navigation_refresh;
  assert.equal(update.ok, true);
  assert.deepEqual(refresh, {
    status: 'refresh-required',
    manifest: manifestPath,
    cwd: root,
    argv: ['python3', '-B', '.skill-tree/installation/source/common/scripts/workflow-state.py',
      'manifest', '.', '--catalog-only', '--apply'],
  });
  assert.deepEqual(fs.readFileSync(manifest), before);
  assert.deepEqual(fs.readFileSync(queue), queueBefore);
  const refreshProfile = () => JSON.parse(run(process.execPath, [managerPath, '--refresh-profile'], root));
  assert.deepEqual(refreshProfile().navigation_refresh, refresh);
  run(refresh.argv[0], refresh.argv.slice(1), refresh.cwd);
  const {catalog, ...remaining} = JSON.parse(fs.readFileSync(manifest, 'utf8'));
  const {catalog: initialCatalog, ...originalSettings} = initial;
  assert.deepEqual(remaining, originalSettings);
  for (const original of initialCatalog) {
    assert.deepEqual(catalog.find(row => row.entrypoint === original.entrypoint), original);
  }
  assert.ok(catalog.some(row => row.name === 'skill-tree-whats-next'));
  assert.deepEqual(fs.readFileSync(queue), queueBefore);
  assert.equal(refreshProfile().navigation_refresh, undefined);

  const repository = path.join(root, '.skill-tree/config/repository.json');
  fs.mkdirSync(path.dirname(repository), {recursive: true});
  fs.writeFileSync(repository, JSON.stringify({schema: 1, role: 'source'}));
  fs.writeFileSync(manifest, before);
  const refused = spawnSync(refresh.argv[0], refresh.argv.slice(1), {cwd: root, encoding: 'utf8'});
  assert.equal(refused.status, 2, refused.stdout + refused.stderr);
  assert.match(refused.stdout, /cannot replace a source repository catalog/);
  assert.deepEqual(fs.readFileSync(manifest), before);
  assert.equal(refreshProfile().navigation_refresh, undefined);

  fs.writeFileSync(repository, '[]');
  assert.equal(refreshProfile().navigation_refresh, undefined);
  const invalid = spawnSync(refresh.argv[0], refresh.argv.slice(1), {cwd: root, encoding: 'utf8'});
  assert.equal(invalid.status, 2, invalid.stdout + invalid.stderr);
  assert.match(invalid.stdout, /requires an object in/);
  assert.deepEqual(fs.readFileSync(manifest), before);

  fs.unlinkSync(repository);
  const specialFiles = process.platform === 'win32' ? [] : [repository, manifest];
  for (const special of specialFiles) {
    const saved = fs.existsSync(special) ? fs.readFileSync(special) : null;
    if (saved) fs.unlinkSync(special);
    run('mkfifo', [special], root);
    const held = spawnSync(refresh.argv[0], refresh.argv.slice(1), {
      cwd: root, encoding: 'utf8', timeout: 5000,
    });
    assert.ifError(held.error);
    assert.equal(held.status, 2, held.stdout + held.stderr);
    assert.match(held.stdout, /requires a regular readable file/);
    assert.equal(fs.existsSync(path.join(root, '.skill-tree/.writer-lock')), false);
    assert.equal(fs.statSync(special).isFIFO(), true);
    fs.unlinkSync(special);
    if (saved) fs.writeFileSync(special, saved);
  }
  assert.deepEqual(fs.readFileSync(manifest), before);
  assert.deepEqual(fs.readFileSync(queue), queueBefore);
});
