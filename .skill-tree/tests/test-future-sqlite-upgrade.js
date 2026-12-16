'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync,spawnSync} = require('node:child_process');
const test = require('node:test');
const upgrade = require('../examples/performance/future-storage/upgrade.js');
const manager = require('../lib/installation.js');
const core = path.resolve(__dirname,'..');
const state = '.skill-tree/documents/future.json';
const md = '.skill-tree/documents/future.md';
const helper = '.agents/skills/skill-tree-add-pending-task/scripts/workflow-state.py';
const read = file => JSON.parse(fs.readFileSync(file));
const write = (file,value) => fs.writeFileSync(file,JSON.stringify(value));
function prior(lab) {
  const legacy = path.join(lab,'legacy');
  fs.mkdirSync(legacy);
  const commit = '640c7d48ae2b174529822014c706390bd05ad4e5';
  const git = args=>spawnSync('git',['-C',path.dirname(core),...args],{maxBuffer:64*1024*1024});
  const folders = ['common','config','domains','lib','src','templates','tests/fixtures/director'];
  if (git(['cat-file','-e',commit+'^{commit}']).status===0) {
    const tar = git(['archive',commit+':.skill-tree',...folders]);
    assert.equal(tar.status,0,String(tar.stderr));
    execFileSync('tar',['-xf','-','-C',legacy],{input:tar.stdout});
    console.log('Rehearsing pinned package '+commit);
  } else {
    // Shallow or exported checkout. This only tests the version gate and migration protocol.
    for (const dir of folders) fs.cpSync(path.join(core,dir),path.join(legacy,dir),{recursive:true});
    const config = path.join(legacy,'config/flavors.json');
    write(config,{...read(config),release_version:'0.16.6'});
    console.log('No historical Git object. Using a synthetic prior package.');
  }
  return legacy;
}
function fixture(t, schema) {
  const lab = upgrade.sandbox();
  t.after(()=>fs.rmSync(lab,{recursive:true,force:true}));
  const root = path.join(lab,'queue');
  const legacy = prior(lab);
  const init = String.raw`
import runpy,sys
from pathlib import Path
ns = runpy.run_path(sys.argv[1])
wf = ns['wf']
f = ns['RunWorkspaceTests']()
root = f.root = Path(sys.argv[2])
f.base = root.parent
docs = root/'.skill-tree/documents'
docs.mkdir(parents=True)
(docs/'future.md').write_text('# Future Work\n\n## Pending Task Format\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n')
wf.intake(wf.Store(root),dict(title='Legacy',description='Original.',expected_behavior='Keep original.'))
if sys.argv[3]=='3':
    config = root/'.skill-tree/config/repository.json'
    config.parent.mkdir()
    config.write_text('{"schema":1,"role":"source"}')
    f.call(root,'init','-b','main')
    f.call(root,'config','user.name','Fixture')
    f.call(root,'config','user.email','fixture@example.invalid')
    f.call(root,'config','commit.gpgSign','false')
    (root/'source.py').write_text('value = 1\n')
    f.call(root,'add','.')
    f.call(root,'commit','-m','Initial')
    f.call(root,'branch','develop')
    remote = root.parent/'remote.git'
    f.call(root.parent,'init','--bare',remote)
    f.call(root,'remote','add','origin',remote)
    f.call(root,'push','origin','main','develop')
    f.call(remote,'symbolic-ref','HEAD','refs/heads/main')
    wf.workspaces.setup(wf.Store(root),{})
    run = f.start(f.task())
    config.unlink()
    wf.checkpoint(wf.Store(root,run['id']),dict(stop_reason='Paused for maintenance.',partial_work=['Retain work']))
`;
  execFileSync('python3',['-B','-c',init,path.join(__dirname,'test-run-workspaces.py'),root,String(schema)]);
  const old = require(path.join(legacy,'lib/installation.js'));
  assert.equal(old.install(root,legacy,'general',upgrade.selection).profile.source_version,'0.16.6');
  const client = path.join(lab,'legacy-client');
  fs.cpSync(path.dirname(path.join(root,helper)),client,{recursive:true});
  const payload = path.join(lab,'input.json');
  const request = {kind:'intake',payload:{title:'After cutover',description:'New task.',expected_behavior:'Preserve latest.'}};
  write(payload,{title:'File client probe',description:'Use legacy client.',expected_behavior:'Test access.'});
  const attempt = checkout=>spawnSync('python3',['-B',path.join(client,'workflow-state.py'),
      'intake',checkout,'--standalone','--input',payload],{timeout:15000,encoding:'utf8'});
  return {lab,root,request,attempt,file:path.join(root,state)};
}
function interrupted(lab,rollback) {
  for (const name of rollback ? upgrade.reverse : upgrade.forward) {
    for (const when of ['before','after']) {
      if (name==='restore' && when==='before') {
        const exportFile = path.join(lab,'restoring',md);
        const snapshot = fs.readFileSync(exportFile);
        fs.appendFileSync(exportFile,'changed');
        assert.throws(()=>upgrade.migrate(lab,{rollback}),/Mismatched reverse export/);
        assert.equal(read(path.join(lab,'queue',state)).schema,999);
        fs.writeFileSync(exportFile,snapshot);
      }
      const expected = when+'-'+name;
      assert.throws(()=>upgrade.migrate(lab,{rollback,point:stage=>{
        if (stage===expected) throw Error('Stopped '+stage);
      }}),new RegExp('Stopped '+expected));
    }
  }
  return upgrade.migrate(lab,{rollback});
}
for (const schema of [2,3]) test('Offline migration and rollback schema '+schema,t=>{
  const {root,lab,request,attempt,file} = fixture(t,schema);
  const before = read(file);
  const queues = [root,...Object.values(schema===3 ? read(path.join(root,'.git/skill-tree-runtime.json')).worktrees : {})];
  assert.equal(queues.length,schema===3 ? 2 : 1);
  const lock = path.join(root,'.skill-tree/.writer-lock');
  fs.writeFileSync(lock,'busy');
  assert.throws(()=>upgrade.migrate(lab),/lock/);
  fs.unlinkSync(lock);
  write(file,{...before,schema:77});
  assert.throws(()=>upgrade.migrate(lab),/Unsupported/);
  write(file,{...before,task_progress:{prepared:{checks:{due:{attempt:{attempt_id:'unresolved'}}}}}});
  assert.throws(()=>upgrade.migrate(lab),/prepared/);
  if (schema===3) {
    const live = structuredClone(before);
    const run = Object.values(live.run_registry.runs)[0];
    run.stop_reason=null;
    run.phase='implement';
    write(file,live);
    assert.throws(()=>upgrade.migrate(lab),/Active/);
  }
  write(file,before);
  const context = schema===2 ? interrupted(lab,false) : upgrade.migrate(lab);
  assert.deepEqual(upgrade.migrate(lab),context);
  assert.equal(read(file).schema,999);
  for (const checkout of queues) {
    const old = attempt(checkout);
    assert.notEqual(old.status,0);
    assert.match(old.stdout+old.stderr,/Unsupported checkpoint|Unsupported.*schema/);
  }
  assert.throws(()=>upgrade.write(lab,'stale',0,'write',request),/Inactive generation/);
  if (schema===3) {
    const run_id = Object.keys(before.run_registry.runs)[0];
    assert.throws(()=>upgrade.write(lab,context.generation,0,'resume',
      {run_id,kind:'checkpoint',payload:{partial_work:['Premature']}}),/admission/);
  }
  const one = upgrade.write(lab,context.generation,0,'write',request);
  assert.equal(one.revision,1);
  assert.deepEqual(upgrade.write(lab,context.generation,0,'write',request),one);
  const backup = path.join(lab,'backup',md);
  const bytes = fs.readFileSync(backup);
  fs.appendFileSync(backup,'corrupt');
  assert.throws(()=>upgrade.migrate(lab,{rollback:true}),/backup/);
  fs.writeFileSync(backup,bytes);
  const changed = path.join(root,md);
  const original = fs.readFileSync(changed);
  fs.appendFileSync(changed,'foreign');
  assert.throws(()=>upgrade.migrate(lab,{rollback:true}),/Legacy projection changed/);
  fs.writeFileSync(changed,original);
  const result = schema===2 ? interrupted(lab,true) : upgrade.migrate(lab,{rollback:true});
  assert.equal(result.latest,one.digest);
  assert.throws(()=>upgrade.write(lab,context.generation,1,'late',request),/Inactive/);
  assert.equal(read(file).schema,schema);
  assert.match(fs.readFileSync(changed,'utf8'),/After cutover/);
  assert.equal(read(file).tasks.length,before.tasks.length+1);
  if (schema===3) {
    const reg = read(file).run_registry;
    assert.equal(reg.queue_id,before.run_registry.queue_id);
    const run = Object.values(reg.runs)[0];
    assert.deepEqual(run.partial_work,['Retain work']);
    assert.ok(run.stop_reason && run.profile_refresh_required);
    assert.equal(manager.queueRoot(queues[1]),root);
  }
  const saved = fs.readFileSync(changed);
  manager.verify(root,core);
  manager.rollback(root);
  assert.equal(manager.receipt(root,true).source_version,'0.16.6');
  assert.deepEqual(fs.readFileSync(changed),saved);
  const resumed = attempt(root);
  assert.equal(resumed.status,0,resumed.stdout+resumed.stderr);
});
