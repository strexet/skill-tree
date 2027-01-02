'use strict';

const assert = require('node:assert/strict');
const {createHash, randomUUID} = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const {pathToFileURL} = require('node:url');
const test = require('node:test');

function compareReadPreview(invoke, project_id) {
  const request = {operation:'project-read',project_id};
  const menu = invoke('project-menu');
  const route = invoke('project-route', request);
  assert.deepEqual(invoke('project-route', {...request,include_menu:true}), {menu,route});
}

function projectFixture(t) {
  const base = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(),'director-project-choice-')));
  t.after(() => fs.rmSync(base,{recursive:true,force:true}));
  const root = path.join(base,'workspace'), seed = path.join(base,'seed'), home = path.join(root,'.skill-tree/.director');
  const env = {...process.env, GIT_TERMINAL_PROMPT:'0'};
  function run(command,args,cwd=base) {
    const result = spawnSync(command,args,{cwd,env,encoding:'utf8',timeout:180000});
    assert.equal(result.status,0,result.stdout+result.stderr);
    return result.stdout.trim();
  }
  const git = (dir, ...args) => run('git',['-C',dir,...args]);
  const data = (dir,name) => JSON.parse(fs.readFileSync(path.join(dir,name)));
  const init = (dir,branch) => {fs.mkdirSync(dir);git(dir,'init','-q','-b',branch);};
  const commit = dir => {git(dir,'add','.');git(dir,'-c','user.name=Fixture','-c','user.email=fixture@invalid.test','commit','-qm','Initial');};
  init(seed,'develop');
  fs.mkdirSync(path.join(seed,'.skill-tree/config'),{recursive:true});
  fs.mkdirSync(path.join(seed,'.skill-tree/documents'));
  fs.writeFileSync(path.join(seed,'.skill-tree/config/repository.json'),'{"role":"source"}');
  fs.writeFileSync(path.join(seed,'.skill-tree/documents/future.md'),'# Future Work\n\n## Pending Task Format\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n');
  commit(seed);
  // Compose the test installation from a private package source pinned to the
  // fixture. Production verifies the effective upstream URL before acquisition.
  const composed = path.join(base, 'fixture-source', '.skill-tree');
  fs.mkdirSync(composed, {recursive:true});
  for (const name of ['common','config','domains','lib','src','templates','tests/fixtures/director']) {
    fs.cpSync(path.join(__dirname, '..', name), path.join(composed, name), {recursive:true});
  }
  const maintenance = path.join(composed, 'common/scripts/director-maintenance.py');
  const original = fs.readFileSync(maintenance, 'utf8');
  const fixture = original.replace("UPSTREAM = 'https://github.com/strexet/skill-tree.git'",
    "UPSTREAM = '" + pathToFileURL(seed).href + "'");
  assert.notEqual(fixture, original);
  fs.writeFileSync(maintenance, fixture);
  return {base,root,seed,home,env,run,git,data,init,commit,composed};
}

function installedWorkspace(t, customize = () => {}, host = 'codex') {
  const fixture = projectFixture(t);
  const {root, home, composed, run, base, data} = fixture;
  customize(composed);
  fs.mkdirSync(root);
  run(process.execPath,[path.join(__dirname,'../bin/install.js'),'--only',host,'--target',root,'--source',composed]);
  const app = path.join(home, data(home,'workspace.json').setup_entry);
  const input = path.join(base, 'request.json');
  function invoke(command, request) {
    fs.writeFileSync(input, JSON.stringify(request));
    return JSON.parse(run('python3',['-B',app,command,home,'--input',input]));
  }
  return {...fixture, invoke};
}

test('destination identity holds unregistered work until approved setup or an exact direct exception', t => {
  const {root, home, git, init, commit, invoke} = installedWorkspace(t);
  const target = path.join(root,'example-copy');
  init(target,'develop');
  fs.writeFileSync(path.join(target,'source.txt'),'First change');
  commit(target);
  const request = {operation:'intake',destination:'example-copy'};
  const hold = invoke('project-route',request);
  assert.equal(hold.status,'prerequisite');
  assert.equal(hold.command,'project-preview');
  assert.equal(hold.registration.path,target);
  const choice = {...hold.registration,name:'example-copy'};
  assert.equal(invoke('project-preview',choice).checkout,target);
  assert.equal(fs.existsSync(path.join(target,'.skill-tree')),false);
  const owner_exception = {actor:'petr',kind:'owner-message',reference:'fixture-owner-choice',scope:hold.exception_scope};
  const direct = {...request,route:'direct',owner_exception};
  assert.equal(invoke('project-route',direct).execution,'direct-handoff');
  assert.throws(()=>invoke('project-route',{...direct,operation:'process'}),/exact direct/);
  assert.throws(()=>invoke('project-route',{...direct,route:'director'}),/exact direct/);
  assert.equal(invoke('project-menu',{}).projects.length,0);
  fs.writeFileSync(path.join(target,'source.txt'),'New revision');
  commit(target);
  assert.throws(()=>invoke('project-route',direct),/exact direct/);
  const setup = invoke('project-setup',choice);
  const route = invoke('project-route',request);
  assert.equal(route.project.queue_id,setup.queue_id);
  assert.equal(route.project.scope,'.');
  assert.match(route.project.repo_id,/^[0-9a-f]{64}$/);
  assert.deepEqual(invoke('project-route',{operation:'package-update',destination:target}),
                   invoke('project-route',{operation:'package-update',project_id:choice.name}));
  assert.equal(route.route,'director');
  assert.equal(invoke('project-route',{...request,route:'direct'}).route,'direct');
  assert.throws(()=>invoke('project-route',direct),/registered destination/);
  const clone = path.join(root,'example');
  git(root,'clone','--local',target,clone);
  const before = fs.readFileSync(path.join(home,'.skill-tree/director/registry.json'));
  assert.equal(invoke('project-route',{...request,destination:clone}).status,'prerequisite');
  assert.equal(invoke('project-route',{...request,destination:'missing'}).status,'prerequisite');
  assert.deepEqual(fs.readFileSync(path.join(home,'.skill-tree/director/registry.json')),before);
});

test('Unity root validation precedes preparation and leaves a UPM name available', t => {
  const {base,home,init,commit,invoke} = installedWorkspace(t);
  const target = path.join(base, 'build-pipeline');
  init(target,'develop');
  for (const dir of ['Editor','Runtime']) fs.mkdirSync(path.join(target,dir));
  fs.writeFileSync(path.join(target,'package.json'),'{"name":"com.azur.build-pipeline","version":"1.0.0"}');
  fs.writeFileSync(path.join(target,'build.cake'),'// package');
  commit(target);
  const choice = {kind:'existing',name:'build-pipeline',path:target};
  const unity = {...choice,flavor:'unity'};
  function unchanged(command,request,reason) {
    const snapshot = () => [request.path, path.join(home,'.skill-tree/artifacts'), path.join(home,'.skill-tree/director'),
      path.join(home,'sources')].map(dir => fs.existsSync(dir) ? fs.readdirSync(dir,{recursive:true}).sort().map(rel => {
        const file = path.join(dir,rel);
        return [rel,fs.lstatSync(file).isFile() ? createHash('sha256').update(fs.readFileSync(file)).digest('hex') : null];
      }) : null);
    const before = snapshot();
    assert.throws(() => invoke(command,request),reason);
    assert.deepEqual(snapshot(),before);
  }
  for (const op of ['project-preview','project-setup']) unchanged(op,unity,/ProjectSettings\/ProjectVersion\.txt.*general/);
  assert.equal(invoke('project-preview',choice).flavor,'general');
  const project = path.join(base,'game');
  init(project,'develop');
  fs.mkdirSync(path.join(project,'ProjectSettings'));
  fs.mkdirSync(path.join(project,'Packages'));
  fs.writeFileSync(path.join(project,'Packages/manifest.json'),'{"dependencies":{}}');
  const version = path.join(project,'ProjectSettings/ProjectVersion.txt');
  const game = {...unity,name:'game',path:project};
  fs.writeFileSync(version,'m_EditorVersion: invalid\n');
  commit(project);
  unchanged('project-preview',game,/Unsupported Unity version/);
  const valid = 'm_EditorVersion: 6000.0.45f1\n';
  fs.writeFileSync(version,valid);
  assert.equal(invoke('project-preview',game).flavor,'unity');
  fs.unlinkSync(version);
  unchanged('project-setup',game,/ProjectVersion\.txt/);
  fs.writeFileSync(version,valid);
  for (const request of [{...choice,flavor:'general'},game]) {
    const installed = invoke('project-setup',request);
    assert.equal(installed.flavor,request.flavor);
    const replay = invoke('project-setup',{...request,operation_id:installed.operation_id});
    assert.equal(replay.queue_id,installed.queue_id);
    assert.equal(replay.replayed,true);
  }
});

test('installed Setup registers existing, default and custom projects with selected hosts and preserves existing Git', t => {
  const {base,root,seed,home,env,run,git,data,init,commit,composed} = projectFixture(t);
  init(root,'main');
  fs.writeFileSync(path.join(root,'index.html'),'<!DOCTYPE html>');
  const overlapping = path.join(root,'nested-with-canonical-file');
  fs.mkdirSync(overlapping);
  fs.writeFileSync(path.join(overlapping,'canonical.txt'),'canonical fixture');
  commit(root);
  const instructions = path.join(root, 'AGENTS.md');
  const customInstructions = Buffer.from('Project rules\r\nUse its own checked fixtures.');
  fs.writeFileSync(instructions, customInstructions);
  fs.mkdirSync(path.join(root,'.skill-tree/documents'),{recursive:true});
  fs.writeFileSync(path.join(root,'.skill-tree/integration.json'),JSON.stringify({integration_branch:'main'}));
  fs.copyFileSync(path.join(seed,'.skill-tree/documents/future.md'),path.join(root,'.skill-tree/documents/future.md'));
  const head=git(root,'rev-parse','HEAD');
  const install = host => run(process.execPath,[path.join(__dirname,'../bin/install.js'),'--only',host,
    '--target',root,'--source',composed]);
  const coreSetup = path.join(__dirname,'../common/scripts/workflow-state.py');
  // Register the existing project from a minimal prior installation. Setup
  // installs the full catalog, which the routing assertions below exercise.
  run(process.execPath,[path.join(__dirname,'../bin/install.js'),'--only','codex','--target',root,
    '--source',composed,'--project','--flavor','web','--skills','skill-tree-add-pending-task']);
  install('codex');
  const ownerSettings = path.join(root,'.claude/settings.json');
  fs.mkdirSync(path.dirname(ownerSettings),{recursive:true});
  const ownerBytes = Buffer.from('{"hooks":{"PreToolUse":[{"matcher":"Write","hooks":[{"type":"command","command":"true"}]}]}}\n');
  fs.writeFileSync(ownerSettings,ownerBytes);
  assert.ok(fs.readFileSync(instructions).subarray(0, customInstructions.length).equals(customInstructions));
  assert.match(fs.readFileSync(instructions, 'utf8'), /project-route.*project-menu/);
  const app=path.join(home,data(home,'workspace.json').setup_entry),input=path.join(base,'request.json');
  const invoke=(cmd,payload)=>{
    const args=['-B',app,cmd,home];
    if(payload){fs.writeFileSync(input,JSON.stringify(payload));args.push('--input',input);}
    return JSON.parse(run('python3',args));
  };
  assert.deepEqual(invoke('project-menu').choices,['existing','new','later']);
  const combined = {operation:'project-read',project_id:'site',include_menu:true};
  assert.throws(() => invoke('project-route',combined), /exact available project/);
  const unregistered = invoke('project-route',{operation:'intake',route:'direct'});
  assert.equal(unregistered.project.registered,false);
  assert.equal(unregistered.project.checkout,root);
  assert.equal(unregistered.execution,'direct-project');
  assert.equal(unregistered.project.queue_id,null);
  run('python3',['-B',coreSetup,'workspace-setup',root]);
  const queueLocator = path.join(root,'.git/skill-tree-runtime.json');
  const savedLocator = fs.readFileSync(queueLocator);
  try {
    fs.unlinkSync(queueLocator);
    assert.throws(() => invoke('project-route',{operation:'intake',route:'direct'}), /Restore the canonical Core queue locator/);
  } finally {
    fs.writeFileSync(queueLocator,savedLocator);
  }
  const descriptorPath = path.join(home,'workspace.json');
  const descriptorBytes = fs.readFileSync(descriptorPath);
  try {
    fs.writeFileSync(descriptorPath, JSON.stringify({...JSON.parse(descriptorBytes),setup_entry:'other/setup/bin/director-entry.py'}));
    assert.throws(() => invoke('project-route',{operation:'discovery'}), /differs from the owned host destination/);
  } finally {
    fs.writeFileSync(descriptorPath,descriptorBytes);
  }
  const unborn = path.join(base, 'existing-without-commit');
  init(unborn, 'develop');
  const existingChoice = {kind: 'existing', name: 'empty-project', path: unborn};
  for (const command of ['project-preview', 'project-setup']) {
    assert.throws(() => invoke(command, existingChoice), /Create the first commit/);
    assert.deepEqual(fs.readdirSync(unborn), ['.git']);
  }
  fs.writeFileSync(path.join(unborn, 'source.txt'), 'Initial project.\n');
  commit(unborn);
  assert.equal(invoke('project-preview', existingChoice).checkout, unborn);
  const custom=path.join(base,'custom-location');
  let guardPreTool;
  for (const [choice,target,flavor] of [
    [{kind:'existing',name:'site',path:root},root,'web'],
    [{kind:'new',name:'example'},path.join(root,'example'),'general'],
    [{kind:'new',name:'external',path:custom,flavor:'web'},custom,'web']]) {
    assert.equal(invoke('project-preview',choice).checkout,target);
    const result=invoke('project-setup',choice);
    assert.equal(result.status,'registered');assert.equal(result.checkout,target);assert.equal(result.flavor,flavor);
    assert.match(result.operation_id,/^OP-[a-f0-9-]+$/);
    const registration = path.join(home, '.skill-tree/artifacts/director/projects', choice.name + '.json');
    const installedReceipt = path.join(home, '.skill-tree/artifacts/setup-operations', result.operation_id + '.json');
    const registrationInode = fs.statSync(registration).ino;
    const setupReceiptBytes = fs.readFileSync(installedReceipt);
    const replay = invoke('project-setup', {...choice,operation_id:result.operation_id});
    assert.equal(replay.queue_id,result.queue_id);
    assert.equal(replay.replayed,true);
    assert.equal(fs.statSync(registration).ino,registrationInode);
    assert.deepEqual(fs.readFileSync(installedReceipt),setupReceiptBytes);
    if (choice.name === 'site') {
      const replayRegistryPath = path.join(home,'.skill-tree/director/registry.json');
      const registryBefore = fs.readFileSync(replayRegistryPath);
      const changed = JSON.parse(registryBefore);
      delete changed.areas.site;
      const changedRegistry = JSON.stringify(changed);
      fs.writeFileSync(replayRegistryPath,changedRegistry);
      try {
        assert.throws(() => invoke('project-setup',{...choice,operation_id:result.operation_id}),
                      /Registered Director area or local binding changed/);
        assert.equal(fs.readFileSync(replayRegistryPath,'utf8'),changedRegistry);
        assert.deepEqual(fs.readFileSync(installedReceipt),setupReceiptBytes);
      } finally {
        fs.writeFileSync(replayRegistryPath,registryBefore);
      }
      compareReadPreview(invoke, 'site');
      for (const invalid of [{operation:'project-read',include_menu:true}, {...combined,include_menu:1},
                             {...combined,operation:'intake'}, {...combined,operation:'unknown'},
                             {...combined,route:'direct'}]) {
        assert.throws(() => invoke('project-route',invalid), /Director input|combined menu/);
      }
      const menu=invoke('project-menu');
      assert.deepEqual(menu.choices,['intake','status','audit','setup','package-update']);
      assert.equal(menu.package_update.operation,'package-update');
      assert.deepEqual(menu.projects.map(project=>project.id),['site']);
      assert.equal(menu.projects[0].queue_id,result.queue_id);
      assert.equal(menu.projects[0].core_routing,'guarded');
      const route=invoke('project-route',{operation:'implement-all'});
      assert.deepEqual(route.project,menu.projects[0]);
      assert.equal(route.route,'director');
      assert.deepEqual(route.task_ids,[]);
      assert.equal(invoke('project-route',{operation:'implement-all',route:'direct'}).route,'direct');
      const expected = data(composed, 'config/flavors.json');
      const inventory = invoke('project-route', {operation:'discovery'});
      assert.deepEqual(inventory.operations.map(row => row.operation),
        [...expected.core_operations, ...expected.flavors.director.operations]);
      const packageRoot = path.join(home, '.agents/skills');
      for (const entry of inventory.operations) {
        const routed = invoke('project-route', {operation:entry.operation, project_id:'site'});
        assert.equal(routed.route, 'director', entry.operation);
        assert.equal(routed.execution, entry.route, entry.operation);
        assert.ok(['preview', 'prerequisite'].includes(routed.status), entry.operation);
        if (entry.route === 'project-skill') {
          if (routed.status === 'preview') {
            assert.ok(routed.child_skill.startsWith(root + path.sep), entry.operation);
            assert.ok(fs.existsSync(routed.child_skill), entry.operation);
          } else {
            assert.deepEqual(routed.limitations, ['project-skill-unavailable'], entry.operation);
          }
        } else {
          assert.ok(routed.entry.startsWith(packageRoot + path.sep), entry.operation);
          assert.ok(fs.existsSync(routed.entry), entry.operation);
          assert.equal(typeof routed.command, 'string', entry.operation);
        }
      }
      assert.equal(invoke('project-route',{operation:'unregistered-operation'}).status, 'unsupported');
      const beforeFullCycle = fs.readFileSync(path.join(root,'.skill-tree/documents/future.md'));
      const fullCycle = invoke('project-route',{operation:'skill-tree-full-cycle',project_id:'site'});
      assert.equal(fullCycle.status, 'preview');
      assert.equal(fullCycle.execution, 'project-skill');
      assert.equal(fullCycle.child_skill, path.join(root,'.agents/skills/skill-tree-full-cycle/SKILL.md'));
      assert.deepEqual(fs.readFileSync(path.join(root,'.skill-tree/documents/future.md')), beforeFullCycle);
      assert.throws(() => invoke('project-route',{operation:'skill-tree-full-cycle',project_id:'site',
        task_ids:['T-00000000-0000-4000-8000-000000000000']}), /Snapshot IDs must identify exact prioritized tasks/);
      const next = invoke('project-route',{operation:'implement-next',project_id:'site'});
      assert.equal(next.commit_model,'core-scoped-commit');
      assert.equal(next.delivery_requires,'frozen-assignment-grant');
      assert.equal(invoke('project-route',{operation:'implement-next',project_id:'site',route:'direct'}).delivery_requires,undefined);
      assert.equal(git(root,'rev-parse','HEAD'),head);
      assert.equal(invoke('project-route',{operation:'intake',project_id:'site'}).project.id, 'site');
      assert.equal(invoke('project-route',{operation:'project-read'}).project.id, 'site');
      assert.equal(invoke('project-route',{operation:'registration'}).command, 'project-preview');
      const skillReceipt = path.join(root,'.skill-tree/installation/profile.json');
      const childOperation = 'skill-tree-create-documents-snapshot';
      const originalProfile = fs.readFileSync(skillReceipt);
      const childRoute = invoke('project-route',{operation:childOperation});
      const originalSkill = fs.readFileSync(childRoute.child_skill);
      try {
        const edited = Buffer.concat([originalSkill,Buffer.from('\nUnreviewed instruction.\n')]);
        const receipt = JSON.parse(originalProfile);
        receipt.destinations[path.relative(root,path.dirname(childRoute.child_skill))].files['SKILL.md'] =
          require('node:crypto').createHash('sha256').update(edited).digest('hex');
        fs.writeFileSync(childRoute.child_skill,edited);
        fs.writeFileSync(skillReceipt,JSON.stringify(receipt));
        assert.equal(invoke('project-route',{operation:childOperation}).status,'prerequisite');
        const recommendation = invoke('project-route', {project_id:'site', request_text:'Implement the settings page'});
        assert.equal(recommendation.candidate_operation, 'skill-tree-full-cycle');
        assert.deepEqual(recommendation.limitations, ['project-skill-unavailable']);
      } finally {
        fs.writeFileSync(childRoute.child_skill,originalSkill);
        fs.writeFileSync(skillReceipt,originalProfile);
      }
      const future='.skill-tree/documents/future.md';
      const childBefore=fs.readFileSync(path.join(root,future),'utf8');
      const directorBefore=fs.readFileSync(path.join(home,future),'utf8');
      const skill=path.join(root,'.agents/skills/skill-tree-add-pending-task/scripts/workflow-state.py');
      const intake={title:'Check the site',description:'Check the site.',expected_behavior:'Show the site.'};
      const intakeInput = path.join(base, 'intake.json');
      fs.writeFileSync(intakeInput,JSON.stringify(intake));
      const args=['-B',skill,'intake',root,'--standalone','--input',intakeInput];
      const guarded=spawnSync('python3',args,{cwd:root,env,encoding:'utf8'});
      assert.notEqual(guarded.status,0);
      assert.match(guarded.stdout+guarded.stderr,/project-route/);
      const directorProfile = path.join(home,'.skill-tree/installation/profile.json');
      const retainedProfile = fs.readFileSync(directorProfile);
      try {
        fs.unlinkSync(directorProfile);
        assert.throws(() => invoke('project-route',combined), /installation is unavailable/);
        const missing = spawnSync('python3',args,{cwd:root,env,encoding:'utf8'});
        assert.notEqual(missing.status,0);
        assert.match(missing.stdout+missing.stderr,/Repair the registered shared Director profile/);
      } finally {
        fs.writeFileSync(directorProfile,retainedProfile);
      }
      const currentDescriptor = fs.readFileSync(descriptorPath);
      fs.unlinkSync(descriptorPath);
      try {
        const missing = spawnSync('python3',args,{cwd:root,env,encoding:'utf8'});
        assert.notEqual(missing.status,0);
        assert.match(missing.stdout+missing.stderr,/Repair the registered shared Director descriptor/);
      } finally {
        fs.writeFileSync(descriptorPath,currentDescriptor);
      }
      assert.equal(fs.readFileSync(path.join(root,future),'utf8'),childBefore);
      assert.equal(fs.readFileSync(path.join(home,future),'utf8'),directorBefore);
      const added=JSON.parse(run('python3',[...args,'--direct-project'],root));
      const statusEntry = path.join(packageRoot,'skill-tree-director-status/scripts/director-entry.py');
      fs.writeFileSync(input, JSON.stringify({project_work:{area_id:'site'}}));
      const projectStatus = JSON.parse(run('python3',['-B',statusEntry,'status',home,'--input',input]));
      assert.equal(projectStatus.project_work[0].tasks[0].id, added.id);
      assert.equal(projectStatus.project_work[0].total_tasks, 1);
      const pending=invoke('project-route',{operation:'process',task_ids:[added.id]});
      assert.deepEqual(pending.task_ids,[added.id]);
      assert.equal(pending.project.queue_id,result.queue_id);
      const registryPath=path.join(home,'.skill-tree/director/registry.json');
      const current=fs.readFileSync(registryPath);
      const ready = 'T-12a45678-cdef-4aef-acda-0123456789ab';
      const blocked = 'T-22a45678-cdef-4aef-acda-0123456789ab';
      const missingTask = 'T-32a45678-cdef-4aef-acda-0123456789ab';
      const checks = {checks:[{id:'fixture',recipe_id:'quality-node',parameters:{},sources:['index.html'],
        criteria:['The site renders.'], assertion:'Open the site.', timing:'immediate'}]};
      function task(id, state) {
        return [
          '### Fixture task ' + id, '', '```yaml', 'id: ' + id, 'priority: 100', 'status: ' + state,
          'parent_pending_ids: ' + JSON.stringify([added.id]), 'processing_run_id: null', 'root_task_id: ' + id,
          'related_task_id: null', 'relation: main', 'depends_on: []', '```', '', 'Goal:', 'Render the site.', '',
          'Touch:', '- index.html', '', 'Validation:', '```json', JSON.stringify(checks), '```', '',
          'Acceptance:', '- The site renders.', '',
          ...(state === 'Ready' ? [] : ['[Unresolved - blocks implementation]', '']), '',
        ].join('\n');
      }
      const futurePath = path.join(root,future);
      const retained = fs.readFileSync(futurePath,'utf8');
      fs.writeFileSync(futurePath,retained.replace('## Backlog',task(ready,'Ready') +
        task(blocked,'Blocked pending answers') + '## Backlog'));
      try {
        const ownedState = [futurePath, path.join(root,'.skill-tree/documents/future.json'), queueLocator,
          skillReceipt, registryPath, path.join(home,'.skill-tree/documents/future.json'),
          path.join(home,'.skill-tree/artifacts/director/local-bindings.json'),
          path.join(root,'.skill-tree/history/task-outcomes.jsonl')];
        const bytes = file => fs.existsSync(file) ? fs.readFileSync(file) : null;
        const before = ownedState.map(bytes);
        function recommendation(request_text, project_id = 'site') {
          const preview = invoke('project-route',{project_id,request_text});
          for (const unavailable of ['command','entry','input','grant','authority','argv']) {
            assert.equal(preview[unavailable],undefined,unavailable);
          }
          return preview;
        }
        const fresh = recommendation('Implement a new settings page');
        assert.equal(fresh.status,'preview');
        assert.equal(fresh.candidate_operation,'skill-tree-full-cycle');
        assert.deepEqual(fresh.matched_intents,['fresh-implementation']);
        assert.equal(fresh.confidence,'bounded-explicit-wording');
        const existing = recommendation('Implement ready task ' + ready);
        assert.equal(existing.status,'preview');
        assert.equal(existing.candidate_operation,'skill-tree-work-through-next');
        assert.deepEqual(existing.task_ids,[ready]);
        assert.deepEqual(existing.limitations,[]);
        const cycle = recommendation('Full Cycle ' + ready);
        assert.equal(cycle.candidate_operation,'skill-tree-full-cycle');
        assert.deepEqual(cycle.matched_intents,['ready-full-cycle']);
        assert.deepEqual(cycle.task_ids,[ready]);
        const selected = invoke('project-route',{operation:'skill-tree-full-cycle',project_id:'site',task_ids:[ready]});
        assert.equal(selected.full_cycle.selector,ready);
        assert.equal(selected.full_cycle.target_branch,'main');
        assert.equal(selected.full_cycle.start.delivery_authorization,undefined);
        assert.equal(recommendation('Full Cycle ' + ready + ' and ' + blocked).status,'prerequisite');
        const intakeOnly = recommendation('Add to Pending to check the settings page, no implementation');
        assert.equal(intakeOnly.candidate_operation,'skill-tree-add-pending-task');
        assert.equal(intakeOnly.status,'preview');
        const pr = recommendation('Проверь PR #12');
        assert.equal(pr.candidate_operation,'skill-tree-pr-review-cycle');
        assert.equal(pr.status,'preview');
        assert.equal(invoke('project-route',{operation:'review',project_id:'site'}).command,'review-preview');
        const mixed = recommendation('Implement the settings page and add a Pending follow-up');
        assert.equal(mixed.candidate_operation,null);
        assert.deepEqual(mixed.limitations,['mixed-request-intent']);
        assert.deepEqual(mixed.unresolved_choices.map(choice=>choice.operation),
                         ['skill-tree-full-cycle','skill-tree-add-pending-task']);
        const tentative = recommendation('Maybe implement the settings page?');
        assert.equal(tentative.confidence,'unresolved');
        assert.deepEqual(tentative.limitations,['uncertain-request-intent']);
        assert.deepEqual(recommendation('Explain the queue').limitations,['unsupported-request-intent']);
        assert.deepEqual(recommendation('Explain how to build the project.').limitations,['unsupported-request-intent']);
        assert.deepEqual(recommendation('The previous agent tried to implement the page.').limitations,['unsupported-request-intent']);
        assert.deepEqual(recommendation('Add to Pending and process it.').limitations,['mixed-request-intent']);
        assert.deepEqual(recommendation('Add to Pending and implement all tasks.').limitations,['mixed-request-intent']);
        assert.deepEqual(recommendation('Add to Pending and start implementation.').limitations,['mixed-request-intent']);
        assert.deepEqual(recommendation('Implement the settings page, merge it.').limitations,['mixed-request-intent']);
        assert.deepEqual(recommendation('Implement the page and fix the login screen.').limitations,['mixed-request-intent']);
        assert.deepEqual(recommendation('Implement task ABC.').limitations,['select-one-exact-task']);
        assert.deepEqual(recommendation('Implement T-zzzz.').limitations,['exact-task-id-required']);
        assert.equal(recommendation('Please implement a release notes page.').candidate_operation,'skill-tree-full-cycle');
        assert.equal(recommendation('Could you review the PR?').candidate_operation,'skill-tree-pr-review-cycle');
        assert.deepEqual(recommendation('Implement all ready tasks.').limitations,['unsupported-request-intent']);
        assert.deepEqual(recommendation('Review PR #12 and merge it').limitations,['mixed-request-intent']);
        assert.deepEqual(recommendation('Implement ' + added.id).limitations,['prioritized-task-required']);
        assert.deepEqual(recommendation('Implement ' + blocked).limitations,['task-clarification-required']);
        assert.deepEqual(recommendation('Implement ' + missingTask).limitations,['task-outside-project-queue']);
        assert.deepEqual(recommendation('Implement ' + ready + ' and ' + blocked).limitations,['select-one-exact-task']);
        assert.deepEqual(recommendation('Implement the Ready task').limitations,['select-one-exact-task']);
        assert.deepEqual(recommendation('Implement T-0123').limitations,['exact-task-id-required']);
        assert.deepEqual(invoke('project-route',{request_text:'Implement the page'}).unresolved_choices,[{project_id:'site'}]);
        assert.deepEqual(recommendation('Implement the page','different').limitations,['exact-registered-project-required']);
        assert.throws(() => invoke('project-route',{operation:'intake',request_text:'Add to Pending'}),/Unexpected Director input/);
        assert.deepEqual(ownedState.map(bytes),before);
        assert.equal(git(root,'rev-parse','HEAD'),head);
      } finally {
        fs.writeFileSync(futurePath,retained);
      }
      const restricted=JSON.parse(current);
      restricted.areas.site.allowed_effects=['status'];
      fs.writeFileSync(registryPath, JSON.stringify(restricted));
      const restrictedRead = invoke('project-route',combined);
      assert.deepEqual(restrictedRead.route.project.allowed_effects,['status']);
      assert.deepEqual(restrictedRead.menu.projects,[restrictedRead.route.project]);
      const unavailable=invoke('project-route',{operation:'process'});
      assert.equal(unavailable.status,'prerequisite');
      assert.deepEqual(unavailable.task_ids,[]);
      assert.equal(unavailable.queue_sha256,undefined);
      const denied = invoke('project-route',{project_id:'site',request_text:'Implement the page'});
      assert.deepEqual(denied.limitations,['project-preview-not-authorized']);
      assert.equal(denied.candidate_operation,null);
      fs.writeFileSync(registryPath,current);
      assert.notEqual(fs.readFileSync(path.join(root,future),'utf8'),childBefore);
      assert.equal(fs.readFileSync(path.join(home,future),'utf8'),directorBefore);
      const sourceHash = () => createHash('sha256').update(fs.readFileSync(path.join(root, future))).digest('hex');
      const errorReport = {
        expected_source_hash: sourceHash(), occurrence_id: 'ER-' + randomUUID(),
        component: 'director-project', signature: 'bounded-fixture-error',
        title: 'Record the Director fixture error', phase: 'validation', revision: head,
        environment: 'Local disposable Director fixture', error: 'Fixture check failed',
        inputs: 'Registered site project', steps: ['Run the fixture check.'], reproduction: 'confirmed',
        expected_behavior: 'The fixture check passes.', observed_behavior: 'The fixture check reports an error.',
        impact: 'Validation needs a retry.', recovery_status: 'recovered', evidence: ['Fixture observation']
      };
      const scopedError = {project_id: 'site', queue_id: result.queue_id, report: errorReport};
      assert.throws(() => invoke('project-capture-error', {...scopedError, queue_id: 'wrong'}),
        new RegExp('queue wrong does not belong to site, which owns ' + result.queue_id + '\\. Select the project that owns the queue'));
      fs.writeFileSync(registryPath, JSON.stringify(restricted));
      try {
        assert.throws(() => invoke('project-capture-error', scopedError), /does not allow Pending intake/);
      } finally {
        fs.writeFileSync(registryPath, current);
      }
      fs.writeFileSync(input, JSON.stringify({...scopedError, queue_id: 'changed-queue'}));
      const failedCapture = spawnSync('python3', ['-B', app, 'project-capture-error', home, '--input', input], {encoding: 'utf8'});
      assert.equal(failedCapture.status, 2);
      const failure = JSON.parse(failedCapture.stdout);
      assert.ok(failure.producer_observation.code_sha256);
      scopedError.report = {...errorReport, error: failure.error, producer_observation: failure.producer_observation};
      const beforeFeedback = sourceHash();
      const incomplete = invoke('project-capture-error', {
        project_id: scopedError.project_id, queue_id: result.queue_id,
        feedback: {action:'preview', review:{}, proof_sha256:'a'.repeat(64)}
      });
      assert.deepEqual(incomplete, {status:'hold', reason:'verify-current-investigation'});
      assert.equal(sourceHash(), beforeFeedback);
      const capture = invoke('project-capture-error', scopedError);
      const occurrence = JSON.parse(fs.readFileSync(path.join(root, capture.evidence_path), 'utf8'));
      assert.deepEqual(occurrence.provenance.producer, failure.producer_observation);
      assert.equal(occurrence.provenance.recorder.route, 'director-project-capture-error');
      assert.equal(occurrence.provenance.receiver.queue_id, result.queue_id);
      assert.match(capture.pending_id, /^P-[a-f0-9-]+$/);
      assert.equal(capture.queue_id, result.queue_id);
      assert.deepEqual(invoke('project-capture-error', scopedError), capture);
      const scopedRegistry = JSON.parse(current);
      scopedRegistry.areas.site.scope = 'nested-with-canonical-file';
      fs.writeFileSync(registryPath, JSON.stringify(scopedRegistry));
      try {
        assert.equal(invoke('project-menu').projects.length, 0);
        const scopedReport = {...errorReport, expected_source_hash: sourceHash(),
          occurrence_id: 'ER-' + randomUUID()};
        const scopedCapture = invoke('project-capture-error', {...scopedError, report: scopedReport});
        assert.equal(scopedCapture.pending_id, capture.pending_id);
        assert.equal(scopedCapture.queue_id, result.queue_id);
      } finally {
        fs.writeFileSync(registryPath, current);
      }
      assert.ok(fs.readFileSync(path.join(root, future), 'utf8').includes(failure.error));
      assert.equal(fs.readFileSync(path.join(home, future), 'utf8'), directorBefore);
      const linkedCapture = path.join(base, 'linked-error-capture');
      git(root, 'worktree', 'add', '--detach', linkedCapture, head);
      const installedCapture = path.join(root, '.agents/skills/skill-tree-add-pending-task/scripts/workflow-state.py');
      fs.writeFileSync(input, JSON.stringify({
        ...errorReport, expected_source_hash: sourceHash(), occurrence_id: 'ER-' + randomUUID()
      }));
      const afterCapture = fs.readFileSync(path.join(root, future));
      assert.throws(() => run('python3', ['-B', installedCapture, 'capture-error', linkedCapture,
        '--standalone', '--input', input]), /Director owns the default route/);
      assert.deepEqual(fs.readFileSync(path.join(root, future)), afterCapture);
      const existingProfile = data(target,'.skill-tree/installation/profile.json');
      assert.equal(existingProfile.destinations['.claude/skills/skill-tree-add-pending-task'],undefined);
      install('claude-code');
      assert.deepEqual(invoke('project-preview',choice).providers,['codex','claude-code']);
      const extended = invoke('project-setup',choice);
      assert.equal(extended.queue_id,result.queue_id);
      assert.deepEqual(extended.providers,['codex','claude-code']);
      const versionBin = path.join(base,'controlled-version-bin');
      fs.mkdirSync(versionBin);
      const version = path.join(versionBin,'claude');
      fs.writeFileSync(version,"#!/bin/sh\nprintf '%s\\n' '2.1.109 (Claude Code)'\n",{mode:0o755});
      const installHosts = {...env,PATH:versionBin+path.delimiter+env.PATH};
      const guardArgs = ['-B',path.relative(root,app),'claude-guard-settings',path.relative(root,home),'--project-id','site'];
      const qualified = spawnSync('python3',guardArgs,{cwd:root,env:installHosts,encoding:'utf8'});
      assert.equal(qualified.status,0,'Installed Setup must return a qualified Claude Code guard overlay: '+qualified.stdout+qualified.stderr);
      const overlay = JSON.parse(qualified.stdout);
      assert.ok(path.isAbsolute(overlay.entry));
      const hook = overlay.settings.hooks.PreToolUse[0];
      assert.equal(hook.matcher,'Write|Edit|Bash');
      const preTool = (tool,tool_input,cwd=root,hookEnvironment=env) => {
        const result = spawnSync('/bin/sh',['-c',hook.hooks[0].command],{cwd,env:hookEnvironment,encoding:'utf8',timeout:20000,
          input:JSON.stringify({hook_event_name:'PreToolUse',tool_name:tool,cwd,tool_input})});
        assert.equal(result.status,0,result.stdout+result.stderr);
        return JSON.parse(result.stdout);
      };
      guardPreTool = preTool;
      const verifyDeny = output => assert.equal(output.hookSpecificOutput.permissionDecision,'deny');
      const canonicalSource = path.join(root,'index.html');
      const slowGit = path.join(versionBin,'git');
      fs.writeFileSync(slowGit,'#!/bin/sh\nexec /bin/sleep 60\n',{mode:0o755});
      try {
        const stalled = preTool('Write',{file_path:canonicalSource},root,installHosts);
        verifyDeny(stalled);
        assert.match(stalled.hookSpecificOutput.permissionDecisionReason,/timed out before effects/);
      } finally {
        fs.unlinkSync(slowGit);
      }
      const directorReceipt = path.join(home,'.skill-tree/installation/profile.json');
      const receiptBytes = fs.readFileSync(directorReceipt);
      try {
        fs.unlinkSync(directorReceipt);
        verifyDeny(preTool('Edit',{file_path:canonicalSource}));
      } finally {
        fs.writeFileSync(directorReceipt,receiptBytes);
      }
      verifyDeny(preTool('Write',{file_path:canonicalSource}));
      const differentlySpelledRoot = path.join(path.dirname(root),path.basename(root).toUpperCase());
      const differentSpelling = fs.statSync(differentlySpelledRoot,{throwIfNoEntry:false});
      if (differentSpelling?.ino === fs.statSync(root).ino && differentSpelling.dev === fs.statSync(root).dev) {
        verifyDeny(preTool('Write',{file_path:path.join(differentlySpelledRoot,'protected-case-alias.txt')},base));
        verifyDeny(preTool('Bash',{command:'git -C '+JSON.stringify(differentlySpelledRoot)+' branch guarded-case-alias'},base));
      }
      verifyDeny(preTool('Edit',{file_path:canonicalSource}));
      verifyDeny(preTool('Write',{}));
      verifyDeny(preTool('Bash',{command:'git branch unadmitted'}));
      verifyDeny(preTool('Bash',{command:'git -C '+JSON.stringify(root)+' switch -c unadmitted'},base));
      verifyDeny(preTool('Bash',{command:'git --git-dir=.git update-ref refs/heads/unadmitted HEAD'}));
      verifyDeny(preTool('Bash',{command:'git diff --output=index.html'}));
      assert.deepEqual(preTool('Bash',{command:'git branch --show-current'}),{});
      assert.deepEqual(preTool('Bash',{command:'git status --short'}),{});
      assert.deepEqual(preTool('Write',{file_path:path.join(base,'unregistered.txt')}),{});
      verifyDeny(preTool('Bash',{command:'git -C '+JSON.stringify(seed)+' diff --output='+JSON.stringify(canonicalSource)},base));
      const nested = path.join(root,'independent-checkout');
      init(nested,'main');
      verifyDeny(preTool('Write',{file_path:path.join(nested,'unregistered.txt')}));
      fs.rmSync(nested,{recursive:true});
      git(overlapping,'init','-q','-b','main');
      verifyDeny(preTool('Edit',{file_path:path.join(overlapping,'canonical.txt')}));
      fs.rmSync(path.join(overlapping,'.git'),{recursive:true});
      const outsideLinked = path.join(base,'retained-external-worktree');
      fs.mkdirSync(outsideLinked);
      const retainedLocator = JSON.parse(savedLocator);
      retainedLocator.worktrees['WR-12345678-1234-1234-1234-1234567890ab'] = outsideLinked;
      fs.writeFileSync(queueLocator,JSON.stringify(retainedLocator));
      try {
        verifyDeny(preTool('Write',{file_path:path.join(outsideLinked,'guarded.txt')},base));
        fs.symlinkSync(path.join(base,'unregistered.txt'),path.join(outsideLinked,'outside-alias'));
        verifyDeny(preTool('Edit',{file_path:path.join(outsideLinked,'outside-alias')},base));
      } finally {
        fs.writeFileSync(queueLocator,savedLocator);
      }
      const alias = path.join(base,'canonical-alias');
      fs.symlinkSync(canonicalSource,alias);
      verifyDeny(preTool('Edit',{file_path:alias}));
      try {
        fs.unlinkSync(queueLocator);
        verifyDeny(preTool('Write',{file_path:canonicalSource}));
        assert.deepEqual(preTool('Bash',{command:'git branch --show-current'}),{});
      } finally {
        fs.writeFileSync(queueLocator,savedLocator);
      }
      fs.writeFileSync(version,"#!/bin/sh\nprintf '%s\\n' '9.9.9 (Claude Code)'\n",{mode:0o755});
      const unqualified = spawnSync('python3',guardArgs,{cwd:root,env:installHosts,encoding:'utf8'});
      assert.notEqual(unqualified.status,0);
      assert.match(unqualified.stdout+unqualified.stderr,/qualified Claude Code 2\.1\.109/i);
      assert.equal(fs.readFileSync(canonicalSource,'utf8'),'<!DOCTYPE html>');
      assert.equal(git(root,'branch','--list','unadmitted'),'');
      assert.equal(git(root,'rev-parse','HEAD'),head);
      assert.deepEqual(fs.readFileSync(ownerSettings),ownerBytes);
      assert.deepEqual(data(root,'.skill-tree/installation/profile.json').bridges,{});
    }
    if (choice.name === 'example') {
      assert.deepEqual(guardPreTool('Write',{file_path:path.join(target,'unrelated-to-site.txt')}),{});
    }
    const installed=data(target,'.skill-tree/installation/profile.json');
    for(const [dest,host] of [['.agents/skills','codex'],['.claude/skills','claude-code']]) {
      assert.ok(installed.destinations[dest+'/skill-tree-add-pending-task'].providers.includes(host));
    }
    const registry=data(home,'.skill-tree/director/registry.json');
    assert.equal(registry.areas[choice.name].queue_id,result.queue_id);
    assert.equal(invoke('project-setup',choice).queue_id,result.queue_id);
  }
  assert.equal(git(root,'rev-parse','HEAD'),head);
  const workspaceStatus = invoke('project-route', {operation:'workspace-status'});
  assert.deepEqual(workspaceStatus.projects.map(project=>project.id),['example','external','site']);
  assert.deepEqual(workspaceStatus.input,{workspace_discovery:true,area_ids:['example','external','site']});
  const focusedStatus = invoke('project-route',{operation:'status',project_id:'site'});
  assert.deepEqual(focusedStatus.input,{area_ids:['site'],project_work:{area_id:'site'}});
  fs.writeFileSync(input, JSON.stringify(focusedStatus.input));
  const siteOnly = JSON.parse(run('python3',['-B',focusedStatus.entry,focusedStatus.command,home,'--input',input]));
  assert.deepEqual(siteOnly.areas.map(area=>area.id),['site']);
  assert.equal(siteOnly.project_work.length,1);
  const focusedAudit = invoke('project-route',{operation:'audit',project_id:'site'});
  assert.deepEqual(focusedAudit.input,{project_ids:['site']});
  fs.writeFileSync(input, JSON.stringify(focusedAudit.input));
  const auditResult = JSON.parse(run('python3',['-B',focusedAudit.entry,focusedAudit.command,home,'--input',input]));
  assert.deepEqual(auditResult.projects.map(project=>project.project_id),['site']);
  const linked = path.join(base, 'linked-workspace');
  git(root, 'worktree', 'add', '-qb', 'linked-routing', linked);
  run(process.execPath,[path.join(__dirname,'../bin/install.js'),'--only','codex','--target',linked,'--source',composed]);
  const linkedHome = path.join(linked, '.skill-tree/.director');
  const linkedEntry = path.join(linkedHome, data(linkedHome, 'workspace.json').setup_entry);
  const linkedCall = (command, payload) => {
    fs.writeFileSync(input, JSON.stringify(payload));
    return JSON.parse(run('python3',['-B',linkedEntry,command,linkedHome,'--input',input],linked));
  };
  const areas = [
    {id:'site', role:'web', checkout:linked},
    {id:'skill-tree-source', role:'source-maintenance', checkout:seed},
  ].map(area => ({...area, scope:'.', allowed_effects:['status','preview','intake'],
    capabilities:['core-task'], interface:{kind:'skill-tree',version:1}}));
  run('python3',['-B',path.join(__dirname,'../common/scripts/workflow-state.py'),'workspace-setup',seed]);
  const declaration = {director_id:'linked-workspace-director',areas};
  const approved = linkedCall('setup-preview', declaration);
  const registerLinked = {...declaration,expected_preview_sha256:approved.preview_sha256};
  const localBinding = '.skill-tree/artifacts/director/local-bindings.json';
  const linkedIgnore = path.join(linkedHome, '.gitignore');
  const linkedExclude = path.join(linkedHome, '.git/info/exclude');
  const savedRules = fs.readFileSync(linkedExclude);
  fs.writeFileSync(linkedIgnore, '!/'+localBinding+'\n', {flag:'wx'});
  try {
    fs.writeFileSync(input, JSON.stringify(registerLinked));
    const rejected = spawnSync('python3',['-B',linkedEntry,'setup-apply',linkedHome,'--input',input],
      {cwd:linked,env,encoding:'utf8',timeout:120000});
    assert.equal(rejected.status,2,rejected.stdout+rejected.stderr);
    assert.match(rejected.stdout+rejected.stderr,/needs a local Git exclusion/);
    assert.equal(fs.existsSync(path.join(linkedHome,localBinding)),false);
    assert.equal(fs.existsSync(path.join(linkedHome,'.skill-tree/director/registry.json')),false);
    assert.deepEqual(fs.readFileSync(linkedExclude),savedRules);
    const descriptorPath = path.join(linkedHome, 'workspace.json');
    const savedDescriptor = fs.readFileSync(descriptorPath);
    fs.unlinkSync(descriptorPath);
    try {
      const missing = spawnSync('python3',['-B',linkedEntry,'setup-apply',linkedHome,'--input',input],
        {cwd:linked,env,encoding:'utf8',timeout:120000});
      assert.equal(missing.status,2,missing.stdout+missing.stderr);
      assert.match(missing.stdout+missing.stderr,/Director workspace installation is unavailable/);
      assert.equal(fs.existsSync(path.join(linkedHome,localBinding)),false);
      assert.equal(fs.existsSync(path.join(linkedHome,'.skill-tree/director/registry.json')),false);
    } finally {
      fs.writeFileSync(descriptorPath,savedDescriptor);
    }
  } finally {
    fs.unlinkSync(linkedIgnore);
  }
  linkedCall('setup-apply',registerLinked);
  const linkedRoute = linkedCall('project-route',{operation:'intake'});
  assert.equal(linkedRoute.project.workspace_checkout, linked);
  assert.equal(linkedRoute.project.checkout, root);
  assert.equal(linkedRoute.project.queue_id, invoke('project-menu').projects.find(project => project.id === 'site').queue_id);
  const futureBefore = data(root,'.skill-tree/documents/future.json');
  fs.writeFileSync(input, JSON.stringify({title:'Linked input',description:'Preview scoped intake.',expected_behavior:'Retain the product queue.'}));
  const installedCore = path.join(root,'.agents/skills/skill-tree-add-pending-task/scripts/workflow-state.py');
  const linkedGuard = spawnSync('python3',['-B',installedCore,'intake',linked,'--standalone','--input',input], {cwd:linked,env,encoding:'utf8'});
  assert.notEqual(linkedGuard.status,0);
  assert.match(linkedGuard.stdout+linkedGuard.stderr,/Director owns the default route/);
  assert.deepEqual(data(root,'.skill-tree/documents/future.json'), futureBefore);
});

test('dedicated coordinator protects machine-local paths and preserves portable Git inputs', t => {
  const base = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'director-coordinator-ignore-')));
  t.after(() => fs.rmSync(base, {recursive:true, force:true}));
  const workspace = path.join(base, 'workspace');
  fs.mkdirSync(workspace);
  const env = {...Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('GIT_'))),
    GIT_TERMINAL_PROMPT:'0', GIT_CONFIG_NOSYSTEM:'1', GIT_CONFIG_GLOBAL:os.devNull};
  function run(command, args, cwd=base, expected=0) {
    const result = spawnSync(command, args, {cwd, env, encoding:'utf8', timeout:120000});
    assert.equal(result.status, expected, result.stdout + result.stderr);
    return result.stdout;
  }
  const git = (cwd, ...args) => run('git', args, cwd);
  git(workspace, 'init', '-q', '-b', 'develop');
  run(process.execPath, [path.join(__dirname, '../bin/install.js'), '--only', 'codex', '--target', workspace]);
  const root = path.join(workspace, '.skill-tree/.director');
  const setup = path.join(root, JSON.parse(fs.readFileSync(path.join(root, 'workspace.json'))).setup_entry);
  const contents = [
    'sources/skill-tree/fixture-source.txt',
    'sources/projects/fixture-project/fixture-source.txt',
    '.skill-tree/artifacts/director/local-bindings.json',
  ];
  function write(relative, value) {
    const absolute = path.join(root, relative);
    fs.mkdirSync(path.dirname(absolute), {recursive:true});
    fs.writeFileSync(absolute, value);
    return absolute;
  }
  for (const relative of contents) write(relative, 'Local fixture\n');
  const portable = '.skill-tree/director/registry.json';
  const sibling = 'sources/portable-note.txt';
  write(portable, '{}\n');
  write(sibling, 'Portable source note\n');
  const staging = git(root, 'add', '--all', '--dry-run');
  for (const relative of contents) {
    assert.equal(staging.includes(relative), false, 'Coordinator Git staging exposes a machine-local path: ' + relative);
  }
  assert.ok(staging.includes(portable));
  assert.ok(staging.includes(sibling));

  const exclude = path.join(root, '.git/info/exclude');
  fs.chmodSync(exclude, 0o640);
  const excludeMode = fs.statSync(exclude).mode;
  fs.appendFileSync(exclude, '# Fixture rule\n*.fixture-local\n');
  const original = fs.readFileSync(exclude);
  const command = ['-B', setup, 'project-init', root];
  run('python3', command);
  assert.deepEqual(fs.readFileSync(exclude), original);

  git(root, 'add', '-f', '--', contents[0]);
  const index = git(root, 'ls-files', '--stage', '--', contents[0]);
  const blocked = spawnSync('python3', command, {cwd:base, env, encoding:'utf8', timeout:120000});
  assert.equal(blocked.status, 2, blocked.stdout + blocked.stderr);
  assert.match(blocked.stdout + blocked.stderr, /tracked.*(Git|coordinator)/i);
  assert.deepEqual(fs.readFileSync(exclude), original);
  assert.equal(git(root, 'ls-files', '--stage', '--', contents[0]), index);

  git(root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
    'commit', '-qm', 'Record fixture tracked local conflict');
  git(root, 'rm', '--cached', '--', contents[0]);
  const stagedRemoval = git(root, 'diff', '--cached', '--name-status');
  const retained = spawnSync('python3', command, {cwd:base, env, encoding:'utf8', timeout:120000});
  assert.equal(retained.status, 2, retained.stdout + retained.stderr);
  assert.match(retained.stdout + retained.stderr, /tracked.*(Git|coordinator)/i);
  assert.equal(git(root, 'diff', '--cached', '--name-status'), stagedRemoval);
  assert.deepEqual(fs.readFileSync(exclude), original);
  git(root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
    'commit', '-qm', 'Remove fixture tracked local conflict');
  const broadRules = fs.readFileSync(exclude, 'utf8').split('\n')
    .filter(line => line !== '/sources/skill-tree/').join('\n');
  fs.writeFileSync(exclude, broadRules);
  write('.gitignore', '!/sources/skill-tree/\n');
  const refused = spawnSync('python3', command, {cwd:base, env, encoding:'utf8', timeout:120000});
  assert.equal(refused.status, 2, refused.stdout + refused.stderr);
  assert.match(refused.stdout + refused.stderr, /ignore rules.*expose/i);
  assert.equal(fs.readFileSync(exclude, 'utf8'), broadRules);
  assert.equal(fs.statSync(exclude).mode, excludeMode);
});

test('missing Director profile routes the menu to the single proven package-update recovery without writes', t => {
  const base = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'director-update-recovery-')));
  t.after(() => fs.rmSync(base, {recursive:true, force:true}));
  const workspace = path.join(base, 'workspace');
  fs.mkdirSync(workspace);
  const env = {...Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('GIT_'))),
    GIT_TERMINAL_PROMPT:'0', GIT_CONFIG_NOSYSTEM:'1', GIT_CONFIG_GLOBAL:os.devNull, PYTHONDONTWRITEBYTECODE:'1'};
  function spawn(command, args) {
    return spawnSync(command, args, {cwd:base, env, encoding:'utf8', timeout:120000});
  }
  function run(command, args) {
    const result = spawn(command, args);
    assert.equal(result.status, 0, result.stdout + result.stderr);
    return result.stdout;
  }
  run('git', ['-C', workspace, 'init', '-q', '-b', 'develop']);
  run(process.execPath, [path.join(__dirname, '../bin/install.js'), '--only', 'codex', '--target', workspace]);
  const root = path.join(workspace, '.skill-tree/.director');
  const setup = path.join(root, JSON.parse(fs.readFileSync(path.join(root, 'workspace.json'))).setup_entry);
  const input = path.join(base, 'request.json');
  function invoke(command, payload) {
    const args = ['-B', setup, command, root];
    if (payload !== undefined) {
      fs.writeFileSync(input, JSON.stringify(payload));
      args.push('--input', input);
    }
    const result = spawn('python3', args);
    return {status: result.status, value: JSON.parse(result.stdout || result.stderr), output: result.stdout + result.stderr};
  }
  function snapshot() {
    const files = {};
    const visit = directory => {
      for (const entry of fs.readdirSync(directory, {withFileTypes:true}).sort((a, b) => a.name.localeCompare(b.name))) {
        const full = path.join(directory, entry.name);
        if (entry.isDirectory()) {
          files[path.relative(root, full) + '/'] = null;
          visit(full);
        } else {
          files[path.relative(root, full)] = createHash('sha256').update(fs.readFileSync(full)).digest('hex');
        }
      }
    };
    visit(root);
    return files;
  }
  const profile = path.join(root, '.skill-tree/installation/profile.json');
  const savedProfile = fs.readFileSync(profile);
  fs.unlinkSync(profile);
  const updates = path.join(root, '.skill-tree/artifacts/director/package-updates');
  let before = snapshot();
  const none = invoke('project-menu');
  assert.equal(none.status, 2, none.output);
  assert.match(none.value.error, /Director workspace installation is unavailable/);
  assert.deepEqual(snapshot(), before);
  assert.equal(fs.existsSync(updates), false);

  // Record one sealed interrupted activation exactly as the update script proves the missing profile.
  const fixture = `
import importlib.util, json, sys, uuid
from pathlib import Path
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('update', sys.argv[1])
U = importlib.util.module_from_spec(spec); spec.loader.exec_module(U)
root, operation, directory_root = Path(sys.argv[2]), sys.argv[3], sys.argv[4]
owner = U.anchors(root)
native = U.native_id(operation, 'director')
request = '1' * 64
plan = {'operation_id': operation, 'owner': owner,
        'recipients': [{'id': 'director', 'kind': 'director', 'root': directory_root}],
        'native': {'director': {'flavor': 'director', 'from_version': '0.15.0', 'version': '0.16.0',
                                'before': '2' * 64, 'after': '3' * 64, 'delta': ['.skill-tree/installation/profile.json']}},
        'protected': {'director': {'files': {}}}, 'sha256': '4' * 64, 'version': '0.16.0'}
job = {'schema': 1, 'operation_id': operation, 'owner': owner, 'status': 'applying', 'revision': '5' * 40,
       'steps': {'director': {'status': 'applying'}}, 'plan': plan, 'seal': U.seal(plan)}
directory = root / U.CACHE / operation
directory.mkdir(parents=True)
(directory / 'journal.json').write_text(json.dumps(job))
journal = json.dumps({'schema': 1, 'guarded_operation': {'id': native, 'request_sha256': request}}).encode()
(root / '.skill-tree/installation/.journal.json').write_bytes(journal)
receipts = root / '.skill-tree/artifacts/setup-operations'
receipts.mkdir(parents=True, exist_ok=True)
(receipts / (native + '.json')).write_text(json.dumps({'schema': 1, 'kind': 'install', 'operation_id': native,
    'request_sha256': request, 'activation_journal_sha256': U.digest(journal)}))
print(native)
`;
  const updateScript = path.join(__dirname, '../common/scripts/director-package-update.py');
  const operation = 'DU-' + randomUUID();
  const native = run('python3', ['-B', '-c', fixture, updateScript, root, operation, root]).trim();
  const receipt = path.join(root, '.skill-tree/artifacts/setup-operations', native + '.json');
  const sealedReceipt = fs.readFileSync(receipt);
  const seal = JSON.parse(fs.readFileSync(path.join(updates, operation, 'journal.json'))).seal;
  before = snapshot();
  for (const [command, payload] of [['project-menu', undefined], ['project-route', {operation:'intake'}]]) {
    const held = invoke(command, payload);
    assert.equal(held.status, 2, held.output);
    assert.match(held.value.error, /interrupted Director package update owns the missing installation profile/);
    const prerequisite = held.value.prerequisite;
    assert.equal(prerequisite.kind, 'director-package-update-recovery');
    assert.equal(prerequisite.root, root);
    assert.equal(prerequisite.operation_id, operation);
    assert.equal(prerequisite.status, 'applying');
    assert.deepEqual(Object.keys(prerequisite.commands).sort(), ['apply', 'rollback', 'status']);
    for (const [name, action] of [['status', 'update-status'], ['apply', 'update-apply'], ['rollback', 'update-rollback']]) {
      assert.deepEqual(prerequisite.commands[name].argv.slice(1), ['-B', setup, action, root]);
    }
    assert.deepEqual(prerequisite.commands.status.input, {operation_id: operation});
    assert.deepEqual(prerequisite.commands.apply.input, {operation_id: operation, seal});
    assert.deepEqual(prerequisite.commands.rollback.input, {operation_id: operation, seal});
    assert.deepEqual(snapshot(), before, command);
  }
  const status = held => {
    fs.writeFileSync(input, JSON.stringify(held.commands.status.input));
    return JSON.parse(run(held.commands.status.argv[0], [...held.commands.status.argv.slice(1), '--input', input]));
  };
  const recovery = invoke('project-menu').value.prerequisite;
  const sealed = status(recovery);
  assert.equal(sealed.operation_id, operation);
  assert.equal(sealed.status, 'applying');
  assert.equal(sealed.seal, seal);

  const forged = {...JSON.parse(sealedReceipt), activation_journal_sha256: '0'.repeat(64)};
  fs.writeFileSync(receipt, JSON.stringify(forged));
  before = snapshot();
  const unproven = invoke('project-menu');
  assert.equal(unproven.status, 2, unproven.output);
  assert.equal(unproven.value.prerequisite, undefined);
  assert.match(unproven.value.error, new RegExp('Unproven package-update journal ' + operation + '.*different guarded activation'));
  assert.deepEqual(snapshot(), before);
  fs.writeFileSync(receipt, sealedReceipt);

  const second = 'DU-' + randomUUID();
  fs.mkdirSync(path.join(updates, second));
  const copied = JSON.parse(fs.readFileSync(path.join(updates, operation, 'journal.json')));
  fs.writeFileSync(path.join(updates, second, 'journal.json'), JSON.stringify({...copied, operation_id: second}));
  before = snapshot();
  for (const [command, payload] of [['project-menu', undefined], ['project-route', {operation:'intake'}]]) {
    const ambiguous = invoke(command, payload);
    assert.equal(ambiguous.status, 2, ambiguous.output);
    assert.match(ambiguous.value.error, /Ambiguous package-update recovery/);
    for (const id of [operation, second]) assert.ok(ambiguous.value.error.includes(id), id);
    assert.deepEqual(snapshot(), before, command);
  }

  // Journals of another Director root or a settled operation do not claim this workspace.
  const elsewhere = {...copied, operation_id: second};
  elsewhere.plan = {...copied.plan, recipients: [{...copied.plan.recipients[0], root: path.join(base, 'other-director')}]};
  fs.writeFileSync(path.join(updates, second, 'journal.json'), JSON.stringify(elsewhere));
  fs.writeFileSync(path.join(updates, operation, 'journal.json'), JSON.stringify({...copied, status: 'applied'}));
  before = snapshot();
  const unclaimed = invoke('project-menu');
  assert.equal(unclaimed.status, 2, unclaimed.output);
  assert.match(unclaimed.value.error, /Director workspace installation is unavailable/);
  assert.deepEqual(snapshot(), before);

  // An unreadable journal without a proven candidate names the journal instead of the generic unavailable error.
  const corrupt = 'DU-' + randomUUID();
  fs.mkdirSync(path.join(updates, corrupt));
  fs.writeFileSync(path.join(updates, corrupt, 'journal.json'), '{"schema": 1, "plan":');
  before = snapshot();
  for (const [command, payload] of [['project-menu', undefined], ['project-route', {operation:'intake'}]]) {
    const unreadable = invoke(command, payload);
    assert.equal(unreadable.status, 2, unreadable.output);
    assert.equal(unreadable.value.prerequisite, undefined);
    assert.match(unreadable.value.error, new RegExp(
      'Unreadable package-update journal for the missing Director profile: ' + corrupt + '\\.'));
    for (const id of [operation, second]) assert.ok(!unreadable.value.error.includes(id), id);
    assert.deepEqual(snapshot(), before, command);
  }
  fs.writeFileSync(profile, savedProfile);
});

function inject(composed, script, anchor, replacement) {
  const file = path.join(composed, 'common/scripts', script);
  const source = fs.readFileSync(file, 'utf8');
  assert.equal(source.split(anchor).length, 2);
  fs.writeFileSync(file,source.replace(anchor,replacement));
}

test('interrupted Director setup recovers a proven empty legacy attempt only', t => {
  const {base,home,init,commit,invoke,env,data} = installedWorkspace(t, composed => {
    // Reproduce the old entry point and fail at the actual installation boundary.
    inject(composed,'director-project-setup.py','if flavor == \'unity\':\n        B.validate_unity_root',
      "if flavor == 'unity' and not os.getenv('FIXTURE_LEGACY'):\n        B.validate_unity_root");
    const prepare = '        source = maintenance.prepare(root, name, subject=subject)';
    inject(composed,'director-project-setup.py',prepare,
      prepare+"\n        if os.getenv('FIXTURE_MAINTENANCE'):\n            raise ValueError('injected maintenance stop')");
    const apply = '            installation(root, item, source, files, apply=True)';
    inject(composed,'director-bootstrap.py',apply,
      "            if os.getenv('FIXTURE_INTERRUPT'):\n                raise ValueError('injected install stop')\n"+apply);
  });
  const target = path.join(base,'pipeline');
  init(target,'develop');
  fs.writeFileSync(path.join(target,'package.json'),'{}');
  commit(target);
  const request = {name:'pipeline',kind:'existing',path:target,flavor:'general'};
  env.FIXTURE_MAINTENANCE = '1';
  assert.throws(() => invoke('project-setup',request),/injected maintenance stop/);
  delete env.FIXTURE_MAINTENANCE;
  assert.equal(invoke('project-preview',request).recovery.action,'resume-maintenance');
  env.FIXTURE_LEGACY = '1';
  assert.throws(() => invoke('project-setup',{...request,flavor:'unity'}),/ProjectSettings\/ProjectVersion.txt/);
  delete env.FIXTURE_LEGACY;
  const prep = path.join(home,'.skill-tree/artifacts/director/project-preparation/pipeline.json');
  const before = fs.readFileSync(prep);
  const checkout = path.join(home,'sources/projects/pipeline');
  const marker = 'sources/skill-tree/.git/skill-tree-director-maintenance.json';
  const reservation = data(home,marker).projects.pipeline;
  const preview = invoke('project-preview',request);
  assert.equal(preview.recovery.action,'correct-empty-attempt');
  assert.equal(preview.recovery.preparation,prep);
  assert.deepEqual(fs.readFileSync(prep),before);
  fs.renameSync(checkout,checkout+'-away');
  assert.throws(() => invoke('project-preview',request),/skill-tree-director-maintenance.json.*Restore.*pipeline/);
  fs.renameSync(checkout+'-away',checkout);
  for (const dir of [target,checkout]) {
    const file = path.join(dir,'private');
    fs.writeFileSync(file,'keep');
    assert.throws(() => invoke('project-setup',request),/modified|changes/);
    assert.equal(fs.readFileSync(file,'utf8'),'keep');
    fs.unlinkSync(file);
  }
  assert.throws(() => invoke('project-preview',{...request,path:path.join(base,'seed')}),/project-preparation/);
  const partial = path.join(target,'.skill-tree/installation/partial');
  fs.writeFileSync(partial,'keep');
  assert.throws(() => invoke('project-setup',request),/installation/);
  fs.unlinkSync(partial);
  env.FIXTURE_INTERRUPT = '1';
  assert.deepEqual(fs.readFileSync(prep),before);
  assert.throws(() => invoke('project-setup',request),/injected install stop/);
  delete env.FIXTURE_INTERRUPT;
  assert.equal(invoke('project-preview',request).recovery.action,'resume');
  const result = invoke('project-setup',request);
  assert.equal(result.flavor,'general');
  assert.equal(invoke('project-setup',{...request,operation_id:result.operation_id}).replayed,true);
  assert.deepEqual(data(home,marker).projects.pipeline,reservation);
  fs.renameSync(checkout,checkout+'-away');
  assert.throws(() => invoke('project-preview',request),/skill-tree-director-maintenance.json.*Restore.*pipeline/);
  fs.renameSync(checkout+'-away',checkout);
  const state = path.join(target,'.skill-tree/documents/future.json');
  fs.renameSync(state,state+'.saved');
  assert.throws(() => invoke('project-preview',request),/Missing queue.*skill-tree-runtime.json.*future.json/);
  fs.writeFileSync(state,'{"schema":2}');
  assert.throws(() => invoke('project-preview',request),/Unsupported schema.*skill-tree-runtime.json.*future.json/);
  fs.renameSync(state+'.saved',state);
  const locator = '.git/skill-tree-runtime.json';
  const saved = fs.readFileSync(path.join(target,locator));
  fs.writeFileSync(path.join(target,locator),JSON.stringify({...data(target,locator),queue_id:'Q-'+randomUUID()}));
  assert.throws(() => invoke('project-preview',request),/skill-tree-runtime.json.*future.json.*Restore/);
  fs.writeFileSync(path.join(target,locator),saved);
  assert.equal(invoke('project-menu',{}).projects.filter(p => p.id==='pipeline').length,1);
});

test('Director removal needs the reviewed scope and preserves other owners across retry', t => {
  const {home,base,env,init,commit,git,invoke,data} = installedWorkspace(t, composed => {
    // Interrupt only after durable registry publication.
    const checkpoint = "        retire_maintenance(root, plan, maintenance)";
    inject(composed,'director-project-setup.py',checkpoint,
      "        if os.getenv('FIXTURE_REMOVE_STOP'):\n            raise ValueError('injected removal stop')\n"+checkpoint);
  },'claude-code');
  const target = path.join(base,'pipeline');
  init(target,'develop');
  fs.writeFileSync(path.join(target,'package.json'),'{}');
  commit(target);
  const choice = {name:'pipeline',kind:'existing',path:target,flavor:'general'};
  fs.mkdirSync(path.join(target,'.claude'));
  const config = path.join(target,'.claude/settings.json');
  fs.writeFileSync(config,'{}');
  const setup = invoke('project-setup',choice);
  const other = invoke('project-setup',{name:'neighbor',kind:'new'});
  const relative = '.skill-tree/artifacts/director/projects/';
  const neighbor = path.join(home,relative,'neighbor.json');
  const untouched = fs.readFileSync(neighbor);
  const profile = path.join(target,'.skill-tree/installation/profile.json');
  const runtime = path.join(target,'.git/skill-tree-runtime.json');
  const receipt = path.join(home,relative,'pipeline.json');
  const registry = path.join(home,'.skill-tree/director/registry.json');
  const bindings = path.join(home,'.skill-tree/artifacts/director/local-bindings.json');
  const checkout = setup.maintenance.project_checkout;
  const branch = 'refs/heads/'+setup.maintenance.branch;
  const source = setup.maintenance.checkout;
  const ref = () => git(source,'for-each-ref','--format=%(refname)',branch);
  const remove = options => invoke('project-remove',{name:'pipeline',...options});
  const confirm = p => ({confirm:true,expected_preview_sha256:p.preview_sha256,cleanup_installation:p.cleanup_installation});
  const snapshot = () => [receipt,neighbor,registry,bindings,profile,runtime].map(file => fs.readFileSync(file));
  const agents = Object.keys(data(target,'.skill-tree/installation/profile.json').agents);
  assert.ok(agents.length);
  const before = snapshot();
  const keep = remove({});
  assert.equal(keep.queue_id,setup.queue_id);
  assert.equal(keep.checkout,target);
  assert.equal(keep.cleanup_installation,false);
  assert.equal(keep.maintenance.branch,setup.maintenance.branch);
  const clean = remove({cleanup_installation:true});
  assert.notEqual(keep.preview_sha256,clean.preview_sha256);
  assert.throws(() => remove({expected_preview_sha256:clean.preview_sha256}),/confirm/);
  assert.throws(() => remove({...confirm(keep),cleanup_installation:true}),/preview/);
  const local = path.join(checkout,'local-edit');
  fs.writeFileSync(local,'keep');
  assert.throws(() => remove(confirm(clean)),/modified/);
  fs.unlinkSync(local);
  const baseCommit = git(checkout,'rev-parse','HEAD');
  git(checkout,'-c','user.name=Fixture','-c','user.email=fixture@invalid.test','commit','-qm','Unmerged','--allow-empty');
  assert.throws(() => remove(confirm(clean)),/unmerged/);
  git(checkout,'update-ref',branch,baseCommit,git(checkout,'rev-parse','HEAD'));
  const registered = fs.readFileSync(registry);
  const shared = JSON.parse(registered);
  shared.areas.alias = {...shared.areas.pipeline,id:'alias'};
  fs.writeFileSync(registry,JSON.stringify(shared));
  assert.throws(() => remove(confirm(clean)),/shared ownership/);
  delete shared.areas.alias;
  shared.revision++;
  fs.writeFileSync(registry,JSON.stringify(shared));
  assert.throws(() => remove(confirm(clean)),/changed.*preview/);
  fs.writeFileSync(registry,registered);
  const edited = path.join(target,'.skill-tree/documents/future.md');
  const original = fs.readFileSync(edited);
  fs.appendFileSync(edited,'\nPending work\n');
  assert.throws(() => remove(confirm(clean)),/changed|modified|queue|installation/i);
  fs.writeFileSync(edited,original);
  const run = path.join(home,'.skill-tree/director/runs/dr-'+randomUUID()+'.json');
  fs.mkdirSync(path.dirname(run),{recursive:true});
  fs.writeFileSync(run,JSON.stringify({phase:'running',assignments:[{area_id:'pipeline'}]}));
  assert.throws(() => remove(confirm(clean)),/active/);
  fs.unlinkSync(run);
  assert.deepEqual(snapshot(),before);
  assert.equal(ref(),branch);
  env.FIXTURE_REMOVE_STOP = '1';
  assert.throws(() => remove(confirm(clean)),/injected removal stop/);
  delete env.FIXTURE_REMOVE_STOP;
  assert.throws(() => invoke('project-setup',choice),/removal/);
  assert.throws(() => invoke('project-setup',{...choice,name:'replacement'}),/removal/);
  const newcomer = invoke('project-setup',{name:'newcomer',kind:'new'});
  const newlyRegistered = fs.readFileSync(path.join(home,relative,'newcomer.json'));
  const interruptedRevision = JSON.parse(fs.readFileSync(registry)).revision;
  assert.equal(interruptedRevision,keep.revision+2);
  const extra = path.join(base,'second-checkout');
  git(target,'worktree','add','--detach',extra,'HEAD');
  assert.throws(() => remove(confirm(clean)),/exclusive/);
  assert.equal(data(target,'.git/skill-tree-runtime.json').queue_id,setup.queue_id);
  git(target,'worktree','remove',extra);
  assert.equal(remove(confirm(clean)).status,'removed');
  assert.equal(fs.readFileSync(config,'utf8'),'{}');
  assert.ok(agents.every(file => !fs.existsSync(path.join(target,file))));
  assert.equal(ref(),'');
  for (const file of [checkout,receipt,profile,runtime,path.join(home,'.skill-tree/artifacts/director/project-preparation/pipeline.json')])
    assert.equal(fs.existsSync(file),false,file);
  assert.equal(data(home,'sources/skill-tree/.git/skill-tree-director-maintenance.json').projects.pipeline,undefined);
  assert.equal(JSON.parse(fs.readFileSync(bindings)).queues[setup.queue_id],undefined);
  assert.equal(JSON.parse(fs.readFileSync(registry)).revision,interruptedRevision);
  assert.deepEqual(fs.readFileSync(path.join(home,relative,'newcomer.json')),newlyRegistered);
  assert.equal(data(newcomer.checkout,'.git/skill-tree-runtime.json').queue_id,newcomer.queue_id);
  assert.deepEqual(fs.readFileSync(neighbor),untouched);
  assert.equal(fs.readFileSync(path.join(target,'package.json'),'utf8'),'{}');
  const fresh = invoke('project-setup',choice);
  assert.notEqual(fresh.queue_id,setup.queue_id);
  assert.equal(remove(confirm(clean)).replayed,true);
  assert.equal(data(target,'.git/skill-tree-runtime.json').queue_id,fresh.queue_id);
  const detach = remove({});
  const saved = fs.readFileSync(profile);
  assert.equal(remove(confirm(detach)).status,'removed');
  assert.deepEqual(fs.readFileSync(profile),saved);
  assert.equal(data(target,'.git/skill-tree-runtime.json').queue_id,fresh.queue_id);
  assert.equal(invoke('project-setup',choice).queue_id,fresh.queue_id);
  assert.throws(() => remove({cleanup_installation:true}),/exclusive/);
  assert.deepEqual(fs.readFileSync(neighbor),untouched);
  assert.equal(data(other.checkout,'.git/skill-tree-runtime.json').queue_id,other.queue_id);
});
