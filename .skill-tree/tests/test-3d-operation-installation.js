const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

const source = path.resolve(__dirname, '..');
const operation = 'skill-tree-3d';
const family = ['references', 'blender', 'texture', 'motion', 'unity'].map(role => operation + '-' + role);
const selected = [operation, ...family];
const profiles = {
  general: {},
  director: {},
  web: {
    'package.json': { scripts: { test: 'node --test' } },
  },
  unity: {
    'ProjectSettings/ProjectVersion.txt': 'm_EditorVersion: 6000.3.27f2\n',
    'Packages/manifest.json': { dependencies: { 'com.unity.test-framework': '1.6.0' } },
    'Packages/packages-lock.json': {
      dependencies: { 'com.unity.test-framework': { version: '1.6.0', source: 'builtin' } },
    },
  },
};

function runNode(cwd, entrypoint, args, label) {
  const result = spawnSync(process.execPath, [entrypoint, ...args], {
    cwd,
    encoding: 'utf8',
    timeout: 30_000,
  });
  assert.ifError(result.error);
  assert.equal(result.status, 0, [label, result.stdout, result.stderr].join('\n'));
}

test('the scoped 3D operation installs and verifies without its source in every flavor', t => {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), 'skill-tree-3d-install-'));
  t.after(() => fs.rmSync(scratch, { recursive: true, force: true }));
  const fixtureSource = path.join(scratch, 'source');
  for (const relative of ['bin', 'common', 'config', 'domains', 'lib', 'skills/general', 'src', 'templates', 'tests/fixtures/director']) {
    fs.cpSync(path.join(source, relative), path.join(fixtureSource, relative), { recursive: true });
  }

  for (const [flavor, inputs] of Object.entries(profiles)) {
    const target = path.join(scratch, flavor);
    fs.mkdirSync(target);
    for (const [relative, value] of Object.entries(inputs)) {
      const filename = path.join(target, relative);
      fs.mkdirSync(path.dirname(filename), { recursive: true });
      fs.writeFileSync(filename, typeof value === 'string' ? value : JSON.stringify(value));
    }
    runNode(target, path.join(fixtureSource, 'bin/install.js'), [
      '--source', fixtureSource, '--project', '--target', target, '--flavor', flavor,
      '--only', 'codex', '--skills', ...selected, '--non-interactive',
    ], `Install ${operation} for ${flavor}`);
  }

  const catalogRoot = path.join(scratch, 'catalog-example');
  fs.cpSync(path.join(source, 'examples/3d/workshop/library/example'), catalogRoot, {recursive: true});
  fs.rmSync(fixtureSource, { recursive: true });
  for (const flavor of Object.keys(profiles)) {
    const target = path.join(scratch, flavor);
    const skills = path.join(target, '.agents/skills');
    assert.deepEqual(fs.readdirSync(skills).sort(), selected.slice().sort(), flavor);
    const installed = path.join(skills, operation);
    const skill = fs.readFileSync(path.join(installed, 'SKILL.md'), 'utf8');
    assert.match(skill, /^name: skill-tree-3d$/m, flavor);
    assert.ok(skill.includes(`Flavor: ${flavor}.`), flavor);
    assert.match(skill, /\]\(references\/3d-workflow\.md\)/, flavor);
    assert.ok(fs.readFileSync(path.join(installed, 'references/3d-workflow.md'), 'utf8').trim(), flavor);
    for (const name of [operation, 'skill-tree-3d-blender']) {
      const symmetry = path.join(skills, name, 'scripts', '3d-neutral-symmetry.py');
      assert.ok(fs.statSync(symmetry).isFile(), `Native symmetry inspector in ${name}, ${flavor}`);
    }
    for (const name of selected) {
      const command = path.join(skills, name, 'scripts', '3d-stages.py');
      const payload = {
        schema: 1, asset: 'fixture.asset', target: 'fixture.target', goal: 'references',
        fixture: true, 'asset-family': 'humanoid', stages: {
          references: {
            inputs: {}, allowed: ['silhouette'], protected: [], shots: ['side'],
            requirements: {'shot-states': {side: 'neutral'}},
          },
        },
      };
      fs.writeFileSync(path.join(target, 'fixture-plan.json'), JSON.stringify(payload));
      const invoke = spawnSync('python3', [
        '-B', command, '--root', target, '--run', name, 'init', '--input', 'fixture-plan.json',
      ], {cwd: scratch, encoding: 'utf8', timeout: 10_000});
      assert.ifError(invoke.error);
      assert.equal(invoke.status, 0, invoke.stderr);
      assert.deepEqual(JSON.parse(invoke.stdout).steps, [{stage: 'references', status: 'pending'}]);
      fs.writeFileSync(path.join(target, 'fixture-reference.json'), JSON.stringify({
        schema: 1, stage: 'references', actor: 'fixture.artist',
      }));
      const references = spawnSync('python3', [
        '-B', command, '--root', target, '--run', name, 'begin', '--input', 'fixture-reference.json',
      ], {cwd: scratch, encoding: 'utf8', timeout: 10_000});
      assert.ifError(references.error);
      assert.equal(references.status, 0, references.stderr);
      const style = JSON.parse(references.stdout).attempt.packet['reference-style'];
      assert.match(style['project-revision'], /^[a-f0-9]{64}$/);
      assert.deepEqual(style.effective, {
        form: 'readable', 'surface-detail': 'restrained', lighting: 'shape-readable',
      });
      fs.writeFileSync(path.join(target, 'validation-rules.json'), JSON.stringify({
        schema: 1,
        overrides: [{scope: 'asset-family', selector: 'humanoid', rule: 'consistent-views', enabled: false}],
      }));
      const preview = spawnSync('python3', [
        '-B', command, '--root', target, '--run', name, 'rules',
      ], {cwd: scratch, encoding: 'utf8', timeout: 10_000});
      assert.ifError(preview.error);
      assert.equal(preview.status, 0, preview.stderr);
      const rules = JSON.parse(preview.stdout).rules.references;
      assert.match(rules.revision, /^[a-f0-9]{64}$/);
      assert.equal(rules.rules['consistent-views'].enabled, false);
      assert.equal(rules.rules['consistent-views'].origins.enabled, 'asset-family:humanoid');
      const library = path.join(skills, name, 'scripts', '3d-library', 'library.py');
      const catalog = (action, fixture) => {
        const inspected = spawnSync('python3', [
          library, '--root', catalogRoot, action, '--input', `${action}.json`,
          ...(fixture ? ['--fixture'] : []),
        ], {cwd: scratch, encoding: 'utf8', timeout: 10_000});
        assert.ifError(inspected.error);
        assert.equal(inspected.status, 0, inspected.stderr);
        return JSON.parse(inspected.stdout);
      };
      assert.equal(catalog('search', true).action, 'use');
      assert.equal(catalog('search', false).candidates[0].rights.status, 'unknown');
      const coverage = catalog('coverage', true);
      assert.deepEqual(coverage.scenarios.map(row => row.state), ['covered', 'gap', 'gap']);
      assert.equal(coverage.unique_resource_count, 1);
      assert.equal(catalog('coverage', false).unique_resource_count, 0);
      assert.ok(!fs.existsSync(path.join(path.dirname(library), '__pycache__')));
    }
    const installedStages = path.join(installed, 'scripts', '3d-stages.py');
    assert.ok(fs.statSync(path.join(installed, 'scripts', '3d-provider-blender.py')).isFile(), flavor);
    const providerFixture = `
import json
from pathlib import Path
import runpy
import sys

controller = runpy.run_path(sys.argv[1])
root = Path(sys.argv[2])
stages = {name: {"inputs": {}, "allowed": ["shape"], "protected": [], "shots": ["front"]}
          for name in ("references", "clay", "blockout")}
stages["references"]["requirements"] = {"shot-states": {"front": "neutral"}}
request = {"schema": 1, "asset": "model", "target": "fixture-target", "goal": "blockout",
           "provider": "tripo-studio-mcp", "fixture": True, "stages": stages}
assert controller["execute"](root, "provider-smoke", "init", request)["status"] == "created"
snapshot = controller["execute"](root, "provider-smoke", "inspect", {})["state"]
assert snapshot["provider"] == "tripo-studio-mcp"
providers = controller["providers"]
for name in ("meshy-cli", "tripo-studio-mcp"):
    prepared = {"id": "provider-fixture", "request_sha256": "a"*64, "task_id": "bound-task",
                "request": {"provider": name, "account": "fixture", "operation": "generate",
                            "settings": {"texture_quality": "standard"}}}
    call = providers.dispatch(prepared, "status", True)
    assert call["account"] == "fixture" and call["provider"] == name
    if name == "meshy-cli":
        assert call["argv"][:4] == ["meshy", "image-to-3d", "get", "bound-task"]
    else:
        assert call["tool"] == "tripo_get_model_task" and call["arguments"] == {"task_id": "bound-task"}
`;
    const providerSmoke = spawnSync('python3', ['-B', '-c', providerFixture, installedStages, target], {
      cwd: scratch, encoding: 'utf8', timeout: 10_000,
    });
    assert.ifError(providerSmoke.error);
    assert.equal(providerSmoke.status, 0, providerSmoke.stderr);
    runNode(scratch, path.join(target, '.skill-tree/installation/manager.js'), ['--verify'],
      `Verify standalone ${flavor} installation`);
  }
});
