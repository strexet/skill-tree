const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

const source = path.resolve(__dirname, '..');
const names = ['2d', '2d-edit', '2d-review', '3d', '3d-blender', '3d-motion', '3d-unity'];
const guide = 'references/object-editing.md';
const read = file => fs.readFileSync(file, 'utf8');

function run(cwd, command, args, env = process.env) {
  const result = spawnSync(command, args, {cwd, encoding: 'utf8', env, timeout: 60000});
  assert.ifError(result.error);
  assert.equal(result.status, 0, result.stdout + result.stderr);
  return result.stdout;
}

test('standalone object editing survives installation and upgrade', t => {
  const expected = path.join(source, 'common', guide);
  assert.ok(fs.existsSync(expected), 'Bundle the executable object editing guide');
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'object-routes-'));
  t.after(() => fs.rmSync(scratch, {recursive: true, force: true}));
  const fixture = path.join(scratch, 'source');
  for (const dir of ['bin','common','config','domains','lib','skills/general','src','templates','tests/fixtures/director']) {
    fs.cpSync(path.join(source, dir), path.join(fixture, dir), {recursive: true});
  }
  const projects = [];
  const install = ({target, flavor}) => run(target, process.execPath, [path.join(fixture, 'bin/install.js'),
    '--source', fixture, '--project', '--target', target, '--flavor', flavor, '--only', 'codex',
    '--skills', ...names.map(k => 'skill-tree-' + k), '--non-interactive']);
  const ref = path.join(fixture, 'common', guide);
  const original = read(ref);
  for (const flavor of ['general', 'web', 'unity', 'director']) {
    for (const upgrade of [false, true]) {
      const target = fs.mkdtempSync(path.join(scratch, flavor));
      if (flavor === 'web') fs.writeFileSync(path.join(target, 'package.json'), '{"scripts":{"test":"node --test"}}');
      if (flavor === 'unity') {
        for (const folder of ['Packages','ProjectSettings']) fs.mkdirSync(path.join(target, folder));
        fs.writeFileSync(path.join(target, 'ProjectSettings/ProjectVersion.txt'), 'm_EditorVersion: 6000.3.27f2\n');
        fs.writeFileSync(path.join(target, 'Packages/manifest.json'), '{"dependencies":{"com.unity.test-framework":"1.6.0"}}');
        fs.writeFileSync(path.join(target, 'Packages/packages-lock.json'),
          '{"dependencies":{"com.unity.test-framework":{"version":"1.6.0","source":"builtin"}}}');
      }
      const project = {target, flavor};
      if (upgrade) {
        fs.writeFileSync(ref, '# Earlier object editing guide\n');
        install(project);
        assert.match(read(path.join(target, '.agents/skills/skill-tree-2d', guide)), /Earlier/);
        fs.writeFileSync(ref, original);
      }
      install(project);
      projects.push(project);
    }
  }
  fs.rmSync(fixture, {recursive: true});
  for (const {target, flavor} of projects) {
    run(target, process.execPath, [path.join(target, '.skill-tree/installation/manager.js'), '--verify']);
    for (const name of names) {
      const isolated = fs.mkdtempSync(path.join(scratch, name));
      fs.cpSync(path.join(target, '.agents/skills/skill-tree-' + name), isolated, {recursive:true});
      const skill = read(path.join(isolated, 'SKILL.md'));
      assert.ok(skill.includes('Flavor: ' + flavor + '.') && skill.includes(guide), name);
      const manual = read(path.join(isolated, guide));
      assert.equal(manual, original);
      const example = manual.split('```python\n')[1].split('\n```')[0];
      const scene = name.startsWith('3d');
      const mode = scene ? '3d' : '2d';
      // Full example for each coordinator. Focused packages also exercise the same entry point.
      const args = ['-B', '-c', example, mode];
      if (name !== mode) args.push('move');
      const log = run(isolated, 'python3', args, {...process.env, PYTHONPATH: '', OBJECT_HOST: 'absent-host-for-test'});
      assert.match(log, /move restored/);
      if (name === mode) for (const verb of ['copy','delete','replace','rearrange']) assert.ok(log.includes(verb+' restored'));
      assert.ok(log.includes(scene ? 'Missing editor' : 'Recover layers'));
    }
  }
});
