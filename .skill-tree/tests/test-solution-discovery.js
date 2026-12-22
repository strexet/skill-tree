const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const source = path.resolve(__dirname, '..');
const composer = require('../lib/composer.js');
const bridge = require('../lib/director-routing-bridge.js');

function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'solution-discovery-'));
  t.after(() => fs.rmSync(root, {recursive:true, force:true}));
  return root;
}

for (const name of ['App.sln', 'Some App.slnx']) {
  test('discovers a bounded solution recipe for ' + name, t => {
    const root = fixture(t);
    fs.mkdirSync(path.join(root, 'npm'));
    fs.writeFileSync(path.join(root, 'npm/package.json'), '{"scripts":{"test":"exit 1"}}');
    fs.writeFileSync(path.join(root, 'global.json'), '{"sdk":{"version":"9.0.100"}}');
    fs.writeFileSync(path.join(root, name), 'first');
    const profile = () => composer.resolveProfile(source, root, 'general');
    const a = profile();
    assert.equal(a.facts.package_manager, 'dotnet');
    assert.deepEqual(a.recipes['dotnet-test'].argv, ['dotnet','test','./'+name,'--no-restore']);
    assert.equal(a.recipes['dotnet-test'].lane, 'unit');
    assert.deepEqual(a.recipes['dotnet-test'].input_paths, ['global.json', name]);
    assert.ok(!a.gaps.some(g => g.key === 'test-foundation'));
    fs.writeFileSync(path.join(root, name), 'second');
    assert.notEqual(a.environment_id, profile().environment_id);
    fs.writeFileSync(path.join(root, 'Other.sln'), 'ambiguous');
    const b = profile();
    assert.ok(!b.recipes['dotnet-test']);
    assert.ok(b.gaps.some(g => g.key === 'test-foundation'));
    fs.writeFileSync(path.join(root,'package.json'), '{"scripts":{"test":"node --test"}}');
    assert.equal(profile().facts.package_manager,'npm');
    assert.ok(profile().recipes['script-test']);
  });
}

test('discovery rejects symlinked solution evidence', t => {
  const root = fixture(t);
  fs.writeFileSync(path.join(root, 'global.json'), '{}');
  fs.symlinkSync('global.json',path.join(root, 'App.slnx'));
  assert.throws(() => composer.resolveProfile(source, root, 'general'), /[Ss]ymlink/);
});

test('generated bridges resolve setup under the Director service root', t => {
  const root = fixture(t);
  const matrix = composer.readJson(source, 'config/providers.json').providers;
  const hosts = ['codex', 'claude-code'].map(id => matrix.find(host => host.id === id));
  const plans = bridge.plan(root, [], hosts);
  assert.equal(plans.length, hosts.length);
  // Before the message rule both hosts used the same Codex example.
  const prior = plans.find(plan => path.basename(plan.file) === 'AGENTS.md').content.toString('utf8');
  const old = prior.split('\n').filter(line => !line.startsWith('In every update and reply,')).join('\n');
  assert.notEqual(old, prior);
  for (const change of plans) {
    const content = change.content.toString('utf8');
    assert.match(content, /Resolve .*setup_entry.*relative to .*\.skill-tree\/\.director/);
    const host = hosts.find(item => item.bridgePath === path.basename(change.file));
    const entry = '.skill-tree/.director/' + host.projectPath + '/skill-tree-director-setup/scripts/director-entry.py';
    assert.ok(content.includes(entry + ' project-menu'));
    assert.ok(content.includes(entry + ' project-route'));
    fs.writeFileSync(change.file, 'Owner text\n\n'+old);
  }
  const upgraded = bridge.plan(root, hosts, hosts);
  assert.equal(upgraded.length, 2);
  for (const change of upgraded) {
    const current = plans.find(plan => plan.file === change.file);
    assert.equal(change.content.toString(), 'Owner text\n\n' + current.content.toString());
  }
});
