'use strict';

const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const { join, resolve } = require('node:path');
const source = resolve(__dirname, '../../..');
const profiles = {
  general: {},
  web: {'package.json': {scripts: {test: 'node --test'}}},
  unity: {
    'ProjectSettings/ProjectVersion.txt': 'm_EditorVersion: 6000.3.27f2\n',
    'Packages/manifest.json': {dependencies: {'com.unity.test-framework': '1.6.0'}},
    'Packages/packages-lock.json': {dependencies: {'com.unity.test-framework': {version:'1.6.0', source:'builtin'}}},
  },
  director: {},
};
const operations = ['create', 'stylize', 'edit', 'review'];
const names = ['2d', ...operations.map(x => '2d-'+x), '3d', '3d-references'].map(x => 'skill-tree-'+x);
const read = file => JSON.parse(fs.readFileSync(file, 'utf8'));
function write(file, value) {
  fs.mkdirSync(require('node:path').dirname(file), {recursive: true});
  fs.writeFileSync(file, typeof value === 'string' ? value : JSON.stringify(value));
}
function command(cwd, binary, args, fails = false) {
  const result = spawnSync(binary, args, {cwd, encoding:'utf8', timeout:600000, maxBuffer:16*1024*1024,
    env:{...process.env, PYTHONPATH:'', PYTHONDONTWRITEBYTECODE:'1'}});
  assert.ifError(result.error);
  assert.equal(result.status, fails ? 2 : 0, [args[0], args[1], result.stderr, result.stdout.slice(-600)].join('\n'));
  return fails ? result.stderr + result.stdout : result.stdout;
}

async function matrix(t, selected, legacy, prepare, checker) {
  const root = fs.mkdtempSync(join(os.tmpdir(), 'handoff-install-'));
  t.after(() => fs.rmSync(root, {recursive:true, force:true}));
  const src = join(root, 'source');
  for (const dir of ['bin','common','config','domains','lib','skills/general','src','templates','tests/fixtures/director']) {
    fs.cpSync(join(source, dir), join(src, dir), {recursive:true});
  }
  const projects = [];
  for (const [flavor, files] of Object.entries(profiles)) {
    for (const mode of ['clean','upgrade']) {
      const project = join(root, flavor+'-'+mode);
      fs.mkdirSync(project);
      for (const [name,value] of Object.entries(files)) write(join(project,name),value);
      const install = () => command(project, process.execPath, [join(src,'bin/install.js'), '--source', src,
        '--project', '--target', project, '--flavor',flavor,'--only','codex','--skills',...selected,'--non-interactive']);
      if (mode === 'upgrade') {
        const restore = legacy(src);
        install();
        restore(project);
      }
      install();
      projects.push({flavor, mode, project});
    }
  }
  const samples = join(root, 'samples');
  prepare(samples);
  fs.rmSync(src, {recursive:true});
  // The verifier and CLI calls are synchronous. Keep four independent receivers
  // busy at most and let siblings finish before cleanup on a worker failure.
  const {Worker} = require('node:worker_threads');
  const results = [];
  for (let i = 0; i < projects.length; i += 4) {
    const group = await Promise.allSettled(projects.slice(i,i+4).map(row => new Promise((resolve,reject) => {
      const worker = new Worker(__filename, {workerData:{...row, root, samples, selected, checker}});
      let result;
      worker.once('message', data => { result = data; });
      worker.once('error', reject);
      worker.once('exit', code => code || !result ? reject(new Error(row.flavor+' worker exit '+code)) : resolve(result));
    })));
    for (const item of group) {
      if (item.status === 'rejected') throw item.reason;
      results.push(item.value);
    }
  }
  return results;
}

function exercise({flavor,mode,project,root,samples,selected,checker}) {
  const {check} = require(checker);
  const skills = join(project,'.agents/skills');
  assert.deepEqual(fs.readdirSync(skills).sort(), [...selected].sort());
  command(root, process.execPath, [join(project,'.skill-tree/installation/manager.js'),'--verify']);
  const standalone = name => {
    const folder = fs.mkdtempSync(join(root, 'one-'));
    fs.cpSync(join(skills,'skill-tree-'+name), folder, {recursive:true});
    return join(folder, 'scripts', name.startsWith('2d') ? '2d-workflow.py' : '3d-stages.py');
  };
  return {flavor, mode, verified:true, ...check({root, project, samples, standalone, skills, flavor, mode})};
}

function receivers(t) {
  return matrix(t, names, src => {
    const file = join(src, 'config/resource-map.json');
    const before = fs.readFileSync(file, 'utf8');
    const prior = JSON.parse(before);
    for (const name of names) delete prior[name].scripts['2d-reference-pack.py'];
    write(file,prior);
    return project => {
      assert.ok(!fs.existsSync(join(project,'.agents/skills/skill-tree-2d/scripts/2d-reference-pack.py')));
      write(file,before);
    };
  }, samples => command(os.tmpdir(), 'python3', ['-B',join(__dirname,'prepare.py'), samples]), __filename);
}

function check({project,samples,standalone,skills,flavor}) {
  for (const name of names) {
    const guide = fs.readFileSync(join(skills,name,'SKILL.md'),'utf8');
    assert.ok(guide.includes('Flavor: '+flavor+'.'));
  }
  for (const [family,example] of [['2d','--reference-pack'],['3d','reference-pack --input']]) {
    const guide = join(skills,'skill-tree-'+family,'references',family==='2d'?'2d-workflow.md':'3d-stages.md');
    assert.ok(fs.readFileSync(guide,'utf8').includes(example));
  }
  const two = standalone('2d'), three = standalone('3d'), focused = standalone('3d-references');
  const result = {operations:[],assemblies:[]};
  for (const kind of ['location','character']) {
    const cwd = join(project,kind);
    fs.cpSync(join(samples,kind),cwd,{recursive:true});
    const run = (script,...args) => JSON.parse(command(cwd,'python3',['-I','-B',script,...args]));
    const stage = (script, action, file) => run(script,'--root',cwd,'--run','test-workflow',action,
      ...(file ? ['--input',file+'.json'] : []));
    const request = read(join(cwd,'panels.json'));
    const original = read(join(cwd,read(join(cwd,'selection.json')).packet.path));
    assert.deepEqual(run(two,cwd,'--reference-pack','--input','panels.json'),original);
    assert.deepEqual(stage(focused,'reference-pack','selection'), original);
    assert.equal(stage(three,'compare-references','compare').status,'matched');
    const reuse = stage(focused,'route-references','reuse');
    result.reuse = Object.values(reuse)[0].status;
    assert.equal(result.reuse,'reuse');
    assert.equal(stage(three,'submit','submit').status,'review');
    assert.equal(stage(three,'review','review').status,'owner-review');
    assert.equal(stage(three,'approve','approve').status,'accepted');
    assert.equal(stage(three,'inspect').stages.blockout,'accepted');
    result.assemblies.push(kind);
    const component = read(join(cwd,'component.json'));
    const saved = fs.readFileSync(join(cwd,component.path));
    fs.rmSync(join(cwd,component.path));
    result.stale = stage(three,'inspect').stages.blockout;
    assert.equal(result.stale,'stale');
    fs.writeFileSync(join(cwd,component.path),saved);
    assert.equal(stage(three,'inspect').stages.blockout,'accepted');
    const image = request.panels[0].panel.image.path;
    if (kind === 'location') {
      for (const op of operations) {
        const spec = {asset:'pilot', target_use:'model', source_image:image};
        write(join(cwd,'intent.json'),spec);
        const got = run(standalone('2d-'+op),cwd,'--operation',op,'--input','intent.json');
        assert.equal(got.session.operation,op);
        assert.equal(got.source_sha256,request.panels[0].panel.image.sha256);
        result.operations.push(op);
      }
      const plan = {schema:1, asset:'prop',target:'fixture',goal:'references',fixture:true,
        stages:{references:{shots:['front'],inputs:{},allowed:['shape'],protected:[],
          requirements:{'shot-states':{front:'neutral'}}}}};
      write(join(cwd,'init.json'),plan);
      write(join(cwd,'begin.json'),{schema:1,stage:'references',actor:'local'});
      const prop = action => ['--root',cwd,'--run','prop',action,'--input',action+'.json'];
      run(three,...prop('init'));
      result.simpleProp = run(three,...prop('begin')).status;
      const broken = standalone('3d');
      fs.rmSync(join(require('node:path').dirname(broken),'2d-workflow.py'));
      write(join(cwd,'new.json'),{schema:1,asset:'prop',target_use:'model',style:{mode:'realistic'},
        views:{top:{state:'neutral',role:'color'}}});
      const error = command(cwd,'python3',['-I','-B',broken,'--root',cwd,'--run','test-workflow',
        'route-references','--input','new.json'],true);
      assert.match(error,/Restore the shared 2D/);
      assert.equal(Object.values(stage(broken,'route-references','reuse'))[0].status,'reuse');
      result.unavailable = 'blocked';
    }
    fs.rmSync(join(cwd,image));
    const blocked = run(two,cwd,'--reference-pack','--input','panels.json');
    assert.ok(blocked.issues.some(r => r.id === request.panels[0].panel.id));
    result.missing = blocked.status;
    assert.equal(result.missing,'correction');
  }
  return result;
}
module.exports = {receivers,matrix,write,read,command,check};
const {workerData,parentPort} = require('node:worker_threads');
if (require.main === module && parentPort) parentPort.postMessage(exercise(workerData));
