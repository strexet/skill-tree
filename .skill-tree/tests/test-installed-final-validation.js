const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),os=require('node:os'),path=require('node:path'),{spawnSync}=require('node:child_process');
const core=path.resolve(__dirname,'..'),cli=path.join(core,'bin/install.js');
function run(command,args,options={}){const r=spawnSync(command,args,{encoding:'utf8',timeout:30000,...options});assert.equal(r.status,0,r.stdout+r.stderr);return r.stdout;}
function write(root,rel,value){const p=path.join(root,rel);fs.mkdirSync(path.dirname(p),{recursive:true});fs.writeFileSync(p,typeof value==='string'?value:JSON.stringify(value));}

test('installed Full Cycle hands off focused commands and admits the linked suite only in PR final validation',t=>{
 const base=fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(),'skill-tree-worker-brief-')));
 t.after(()=>fs.rmSync(base,{recursive:true,force:true}));
 const root=path.join(base,'product'),remote=path.join(base,'remote.git');
 fs.mkdirSync(root);
 const git=(checkout,...args)=>run('git',['-C',checkout,...args]);
 git(root,'init','-b','develop');
 git(root,'config','user.name','Fixture');
 git(root,'config','user.email','fixture@example.invalid');
 write(root,'.gitignore','.agents/\n.skill-tree/*\n!.skill-tree/validation-recipes.json\n');
 write(root,'source.py','value = 1\n');
 write(root,'package.json',{name:'focused-worker-fixture'});
 const link={path:'final-suite.json',check_id:'all'};
 const suite={checks:[{id:'all',argv:['python3','-V']}]};
 const recipes={schema:1,recipes:{
  'focused':{lane:'unit',argv:['python3','{file}']},
  'all-checks':{lane:'unit',argv:suite.checks[0].argv,delivery_validation:link},
 }};
 write(root,link.path,suite);
 write(root,'.skill-tree/validation-recipes.json',recipes);
 git(root,'add','.');
 git(root,'commit','-m','Commit the fixture validation declarations');
 run('git',['init','--bare',remote]);
 git(root,'remote','add','origin',remote);
 git(root,'push','origin','develop');

 const install=[cli,'--target',root,'--only','codex','--flavor','general','--skills','skill-tree-full-cycle','skill-tree-pr-review-cycle'];
 write(root,link.path,{checks:[{id:'all',argv:['python3','-VV']}]});
 const mismatch=spawnSync(process.execPath,[...install,'--dry-run'],{encoding:'utf8',timeout:30000});
 assert.notEqual(mismatch.status,0);
 assert.match(mismatch.stdout+mismatch.stderr,/differs from the declared final check/);
 write(root,link.path,suite);
 run(process.execPath,install);
 const profile=JSON.parse(fs.readFileSync(path.join(root,'.skill-tree/installation/profile.json')));
 assert.match(profile.inputs[link.path],/^[a-f0-9]{64}$/);
 assert.ok(profile.recipes['all-checks'].input_paths.includes(link.path));

 const future='.skill-tree/documents/future.md';
 const checkpoint='.skill-tree/documents/future.json';
 write(root,future,'# Future Work\n\n## Pending Task Format\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n');
 const helper=path.join(root,'.agents/skills/skill-tree-full-cycle/scripts/workflow-state.py');
 const prHelper=path.join(root,'.agents/skills/skill-tree-pr-review-cycle/scripts/pr-review-state.py');
 let step=0;
 function command(script,action,target,request,extra=[]){
  const args=['-B',script,action,target,...extra];
  if(request!==undefined){
   const input=path.join(base,`request-${step++}.json`);
   write(base,path.basename(input),request);
   args.push('--input',input);
  }
  return JSON.parse(run('python3',args));
 }
 function wf(action,target=root,request,extra=[]){return command(helper,action,target,request,extra);}
 const title='Scoped worker fixture',goal='Preserve the observable fixture.';
 const pending=wf('intake',root,{title,description:'Verify the managed handoff.',expected_behavior:goal});
 const check={id:'point',recipe_id:'focused',criteria:[goal],sources:['source.py'],
              parameters:{file:'source.py'},assertion:goal,timing:'immediate'};
 const body='Goal:\n- '+goal+'\n\nTouch:\n- source.py\n\nValidation:\n```json\n'
  +JSON.stringify({checks:[check,{...check,id:'early-suite',recipe_id:'all-checks',parameters:{}}]})
  +'\n```\n\nAcceptance:\n- '+goal+'\n';
 const task=wf('process',root,{selectors:[pending.id],
  dispositions:{[pending.id]:{status:'promoted',reason:'The fixture covers the exact handoff.'}},
  tasks:[{title,body,parent_pending_ids:[pending.id]}]}).created_ids[0];
 wf('workspace-setup',root,{});
 const worktree=path.join(base,'worktree');
 const started=wf('start',root,{worktree,delivery_authorization:{pr:true,target_branch:'develop'}},
                  ['--standalone','--mode','next','--id',task]);
 run(started.profile_handoff.argv[0],started.profile_handoff.argv.slice(1));
 const scope=['--run-id',started.id];
 const before=fs.readFileSync(path.join(root,checkpoint));
 const handoff=wf('next',worktree,undefined,scope).worker_brief;
 assert.deepEqual(fs.readFileSync(path.join(root,checkpoint)),before);
 assert.equal(handoff.task_id,task);
 assert.equal(handoff.checkout,worktree);
 assert.deepEqual(handoff.checks[0].argv,['python3','source.py']);
 assert.deepEqual(handoff.checks[1].delivery_validation,link);
 assert.equal(handoff.checks[1].status,'delivery-validation-only');
 assert.equal(handoff.checks[1].argv,undefined);
 assert.deepEqual(wf('advance',worktree,undefined,scope).worker_brief,handoff);
 const checkpointPath=path.join(root,checkpoint);
 const legacy=JSON.parse(fs.readFileSync(checkpointPath));
 delete legacy.run_registry.runs[started.id].initial_profile;
 fs.writeFileSync(checkpointPath,JSON.stringify(legacy));
 const oldHandoff=wf('next',worktree,undefined,scope);
 assert.equal(oldHandoff.task_id,task);
 assert.equal(oldHandoff.phase,'implement');
 assert.deepEqual(oldHandoff.worker_brief.checks,[]);
 assert.match(oldHandoff.worker_brief.prerequisite,/re-admit the selected worktree profile before requesting worker commands/);
 wf('admit',root,{},scope);
 assert.deepEqual(wf('next',worktree,undefined,scope).worker_brief,handoff);
 wf('begin',worktree,{task_id:task},scope);
 const checkpointed=fs.readFileSync(path.join(root,checkpoint));
 const reject=path.join(base,'rejected-check.json');
 write(base,path.basename(reject),{task_id:task,check_id:'early-suite'});
 const denied=spawnSync('python3',[helper,'prepare-check',worktree,...scope,'--input',reject],{encoding:'utf8',timeout:30000});
 assert.equal(denied.status,2,denied.stdout+denied.stderr);
 assert.match(denied.stdout,/requires the declared PR final validation phase/);
 assert.deepEqual(fs.readFileSync(path.join(root,checkpoint)),checkpointed);

 const linkedProfile=path.join(worktree,'.skill-tree/installation/profile.json');
 const ownerManager=path.join(worktree,'.skill-tree/installation/manager.js');
 const ownedBytes=fs.readFileSync(linkedProfile),managerBytes=fs.readFileSync(ownerManager);
 const invalid=JSON.parse(ownedBytes);
 delete invalid.recipes['all-checks'].delivery_validation;
 delete invalid.format;
 fs.writeFileSync(linkedProfile,JSON.stringify(invalid));
 const sentinel=path.join(base,'unexpected-manager-execution');
 fs.writeFileSync(ownerManager,'require("node:fs").writeFileSync('+JSON.stringify(sentinel)+',"invoked");');
 for(const args of [
  [helper,'next',worktree,...scope],
  [helper,'prepare-check',worktree,...scope,'--input',reject],
 ]){
  const forged=spawnSync('python3',args,{encoding:'utf8',timeout:30000});
  assert.equal(forged.status,2,forged.stdout+forged.stderr);
  assert.match(forged.stdout,/differs from the admitted recipe profile/);
 }
 assert.deepEqual(fs.readFileSync(path.join(root,checkpoint)),checkpointed);
 assert.equal(fs.existsSync(sentinel),false);
 fs.writeFileSync(ownerManager,managerBytes);
 fs.writeFileSync(linkedProfile,ownedBytes);
 const allowed=wf('prepare-check',worktree,{task_id:task,check_id:'point'},scope);
 assert.deepEqual(allowed.recipe.argv,handoff.checks[0].argv);

 const publication=path.join(base,'publication-source');
 run('git',['clone','--branch','develop',remote,publication]);
 git(publication,'config','user.name','Fixture');
 git(publication,'config','user.email','fixture@example.invalid');
 git(publication,'switch','-c','review-source');
 write(publication,'source.py','value = 2\n');
 git(publication,'add','source.py');
 git(publication,'commit','-m','Review the fixture candidate');
 const authority={instruction:'Review and then merge into develop',instruction_origin:'owner',target_branch:'develop'};
 const preflight=command(prHelper,'preflight',publication,authority);
 const snapshot={...preflight,state:'OPEN',pr:{id:'fixture-pr',number:1,url:'https://example.invalid/fixture/pull/1'},
                 threads:[],reviews:[],comments:[],checks:[]};
 command(prHelper,'init',publication,{...authority,snapshot,final_validation:{path:link.path}});
 const coverage={[link.check_id]:['source.py']};
 const review={snapshot,review:{
  head:snapshot.head,base_oid:snapshot.base_oid,target_branch:'develop',files:snapshot.changed_files,
  context_inspected:true,discussions_inspected:true,checks_inspected:true,findings:[],
  final_validation_coverage:coverage,
 }};
 assert.throws(()=>command(prHelper,'review',publication,review),
               /Could not verify the published PR source refs\/heads\/review-source/);
 git(publication,'push','origin','refs/heads/review-source:refs/heads/review-source');
 command(prHelper,'review',publication,review);
 const ready=command(prHelper,'final-validation',publication,{snapshot,final_validation:{action:'prepare',attempt_id:'final'}});
 assert.deepEqual(ready.final_validation.checks,suite.checks);
 assert.deepEqual(ready.final_validation.coverage,coverage);
 assert.equal(ready.final_validation.attempts.final.status,'prepared');
});
