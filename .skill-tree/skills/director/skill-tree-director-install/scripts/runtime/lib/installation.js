'use strict';
const fs=require('node:fs'),path=require('node:path');
const {createHash,randomUUID}=require('node:crypto');
const c=require('./composer.js');
const development=require('./development-policies.js');
const contexts=require('./director-routing-bridge.js');
const BEGIN='<!-- BEGIN skill-tree-skills -->',END='<!-- END skill-tree-skills -->';
const INSTALL='.skill-tree/installation',PROFILE=INSTALL+'/profile.json';
const PLUGIN_REGISTRY=INSTALL+'/plugins.json',PLUGIN_PACKAGES=INSTALL+'/plugin-packages';
const AGENTS_PATH='AGENTS.md',REGENERATE_AGENTS=Symbol('regenerate-agents');
const REBIND_SETTINGS=Symbol('rebind-settings');
const INITIAL_WORKTREE_PROFILE=Symbol('initial-worktree-profile');
const INITIAL_TRACKED_PROFILE=Symbol('initial-tracked-profile');
const INITIAL_PLUGIN_GENERATION=Symbol('initial-plugin-generation');
const SETUP_OPERATIONS='.skill-tree/artifacts/setup-operations';
const setupOperationId=/^OP-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const isCodexBridge=record=>Array.isArray(record?.providers)&&record.providers.includes('codex');
const TASK_GROUPING_SOURCE='common/scripts/workflow-state.py';
const TASK_GROUPING_BUNDLE=INSTALL+'/source/'+TASK_GROUPING_SOURCE;
const TASK_GROUPING_HELPER='scripts/workflow-state.py';
const taskGroupingMarker=/^TASK_GROUPING_COMPATIBILITY = 1\r?$/m;
function filesAt(root,rel,includeCaches=false){
 const full=c.safe(root,rel);if(!fs.existsSync(full))return null;
 if(fs.lstatSync(full).isFile())return {'':c.hash(fs.readFileSync(full))};
 const out={};function walk(dir,prefix){for(const e of fs.readdirSync(dir,{withFileTypes:true}).sort((a,b)=>a.name.localeCompare(b.name))){if(e.name==='__pycache__'&&!includeCaches&&!prefix.startsWith('plugins/'))continue;const child=path.join(dir,e.name),key=prefix+e.name;if(e.isSymbolicLink())throw Error('Symlink in owned package: '+rel+'/'+key);if(e.isDirectory())walk(child,key+'/');else if(e.isFile())Object.defineProperty(out,key,{value:c.hash(fs.readFileSync(child)),enumerable:true,writable:true,configurable:true});else throw Error('Unsupported owned entry: '+key);}}walk(full,'');return out;
}
const owners=record=>record.providers||[record.provider];
function compositionIdentity(profile){
 // Role agents derive from source_digests and the provider set; verify checks them separately.
 const outputs=Object.fromEntries(Object.values(profile.destinations).map(record=>[record.name,record.files]));
 return c.hash(c.json({flavor:profile.flavor,environment_id:profile.environment_id,source_digests:profile.source_digests,output_digests:outputs}));
}
const ROLE_AGENTS_SOURCE='src/claude/role-agents.js';
function roleAgentGenerator(source){
 // A process can verify one generation and install another; never reuse a cached generator or catalog.
 const file=require.resolve(c.safe(source,ROLE_AGENTS_SOURCE));
 delete require.cache[file];
 return require(file);
}
function roleAgents(source,providerIds,settings){
 const selected=new Set(providerIds),generated={};
 for(const provider of c.readJson(source,'config/providers.json').providers){
  if(!provider.agentsPath||!selected.has(provider.id))continue;
  for(const [rel,item] of Object.entries(roleAgentGenerator(source).files(provider.agentsPath,settings)))
   generated[rel]={provider:provider.id,role:item.role,content:item.content};
 }
 return generated;
}
// The receipt records a standing model and effort choice only in the canonical normalized form.
function roleAgentSettings(source,settings){
 // A receipt without a standing choice verifies against sources that predate the role agent generator.
 if(settings===undefined)return {};
 const normalized=roleAgentGenerator(source).normalize(settings);
 if(settings!==undefined&&c.json(normalized)!==c.json(settings))throw Error('Role agent settings are not in canonical form');
 return normalized;
}
const roleAgentRecords=generated=>Object.fromEntries(Object.entries(generated)
 .map(([rel,item])=>[rel,{provider:item.provider,role:item.role,hash:c.hash(item.content)}]));
const roleAgentProviders=profile=>profile.hidden_install?[]:Object.values(profile.destinations).flatMap(owners);
const treeHash=(root,rel,includeCaches=false)=>{const files=filesAt(root,rel,includeCaches);return files===null?null:c.hash(c.json(files));};
function hasRetainedCore(root){
 return [INSTALL+'/manager.js',INSTALL+'/source'].some(relative=>fs.existsSync(c.safe(root,relative)));
}
function missingReceipt(root){
 const recovery=hasRetainedCore(root)
  ? 'Restore the matching ownership receipt for the retained maintenance bundle and run the owned manager --verify.'
  : 'Install Skill Tree with an explicit --flavor if this is a new target.';
 return Error('Missing ownership receipt: '+PROFILE+'. '+recovery);
}
function receipt(root,required=false,allowForeign=false){
 const p=c.readJson(root,PROFILE,null);
 if(!p){if(required)throw missingReceipt(root);return null;}
 if(p.format!=='skill-tree-profile'||p.schema!==1||typeof p.project_root!=='string'||!p.destinations||!p.bundle_digests)throw Error('Unsupported or foreign ownership receipt; use the manual update checklist');
 if(!allowForeign&&p.project_root!==fs.realpathSync(root))throw Error('Foreign ownership receipt: the installation profile records project root '+JSON.stringify(p.project_root)+
  '. If this standalone checkout is a relocated copy of that installation, run node .skill-tree/installation/manager.js --rebind in this checkout; run worktrees use prepare-worktree-profile instead');
 return p;
}
function compactChanges(root,prior,next,changes,expected,selected=[],choice){
 const active=Object.values(next.destinations).flatMap(owners);
 const plan=contexts.contextPlan(root,prior?.context_hooks,active,selected,choice,next.bundle_digests);
 if(Object.keys(plan.records).length)next.context_hooks=plan.records;
 else delete next.context_hooks;
 for(const {relative,before,content} of plan.changes){
  expected[relative]=before===null?null:c.hash(c.json({'':c.hash(before)}));
  changes[relative]=content===null?null:content.toString('utf8');
 }
 return plan.preview;
}
function verifyOwned(root,p,includeBundle=true,operation,qualify=true){
 if(p.context_hooks)contexts.contextPlan(root,p.context_hooks,Object.values(p.destinations).flatMap(owners),
  [],undefined,p.bundle_digests,{verify:true,qualify,relocation:p.project_root!==fs.realpathSync(root)?operation?.[REBIND_SETTINGS]:undefined});
 if(p.identity!==compositionIdentity(p))throw Error('Composition receipt identity mismatch');
 for(const [rel,record] of Object.entries(p.destinations)){
  if(!/^skill-tree-[a-z0-9-]+$/.test(record.name)||path.basename(rel)!==record.name)throw Error('Invalid owned destination');
  const actual=filesAt(root,rel);
  if(c.json(actual)!==c.json(record.files)){
   const missing=actual&&Object.keys(record.files).find(file=>!Object.hasOwn(actual,file));
   const location=missing?rel+'/'+missing:rel;
   throw Error('Unowned or locally modified package conflicts: '+location+'. Restore the matching owned package before retrying.');
  }
 }
 if(includeBundle){
  for(const [rel,hash] of Object.entries(p.bundle_digests)){
   const content=c.read(root,rel);
   if(content===null)throw Error('Missing maintenance bundle file: '+rel+'. Restore the missing file from the matching maintenance generation.');
   if(c.hash(content)!==hash)throw Error('Modified maintenance bundle: '+rel);
  }
  const actual=filesAt(root,INSTALL+'/source');
  const expected=Object.fromEntries(Object.entries(p.bundle_digests).filter(([rel])=>rel.startsWith(INSTALL+'/source/')).map(([rel,hash])=>[rel.slice((INSTALL+'/source/').length),hash]));
  if(c.json(actual)!==c.json(expected))throw Error('Unowned or missing maintenance source inventory');
 }
 for(const [rel,record] of Object.entries(p.agents||{})){
  if(!/^\.claude\/agents\/skill-tree-[a-z-]+\.md$/.test(rel))throw Error('Invalid owned role agent path: '+rel);
  const content=c.read(root,rel);
  if(content===null||c.hash(content)!==record.hash)
   throw Error('Modified or missing owned role agent: '+rel+'. Restore the matching owned role agent before retrying.');
 }
 for(const [rel,record] of Object.entries(p.bridges||{})){
  const current=c.read(root,rel);
  const missingAgents=current===null&&rel===AGENTS_PATH&&isCodexBridge(record);
  if(missingAgents&&operation===REGENERATE_AGENTS)continue;
  const block=bridgeBlock(current||'');
  if(!block||c.hash(block)!==record.hash){
   const recovery=missingAgents?' To preview a fresh managed file, run node .skill-tree/installation/manager.js --regenerate-agents --dry-run.':'';
   throw Error('Modified or missing owned bridge: '+rel+'. Restore the registered instruction file from a verified matching copy before retrying.'+recovery);
  }
 }
}
function bridgeBlock(text){
 const a=text.indexOf(BEGIN),b=text.indexOf(END);if(a<0&&b<0)return null;
 if(a<0||b<a||text.indexOf(BEGIN,a+BEGIN.length)>=0||text.indexOf(END,b+END.length)>=0)throw Error('Ambiguous bridge markers');
 return text.slice(a,b+END.length);
}
function renderBridge(source,flavor,profile,rel,withAgents=false){
 const agents=withAgents?' Launch Skill Tree roles through the Agent tool with `subagent_type` set to the installed `skill-tree-<role>` agent in `.claude/agents`.':'';
 const claude=rel==='CLAUDE.md'
  ? '\nFor Claude role assignments, consult `.skill-tree/installation/source/src/claude/guide.md`. Preview each child with `python3 -I -B .skill-tree/installation/source/src/claude/agents.py preview`. Bind direct owner choices separately from task content. Apply standing choices only on explicit request. Preserve mandatory independent handoffs, permissions and checks. Missing policy grants no dispatch.'+agents+'\n'
  : '';
 const policyInstructions=development.instructions(profile);
 return BEGIN+'\n'+c.read(source,'src/init-rules/skill-tree-skills.md').trim()+'\nFlavor: '+flavor+'. Profile: `.skill-tree/installation/profile.json`.\n'+claude+(policyInstructions?'\n'+policyInstructions+'\n':'')+END;
}
function queueRoot(root){
 const result=require('node:child_process').spawnSync('git',['-C',root,'rev-parse','--git-common-dir'],{encoding:'utf8',timeout:5000});
 if(result.status!==0)return root;
 const common=path.resolve(root,result.stdout.trim()),locator=path.join(common,'skill-tree-runtime.json');
 if(!fs.existsSync(locator))return root;
 const data=JSON.parse(fs.readFileSync(locator,'utf8'));
 if(data.schema!==1||!data.canonical_root||!fs.existsSync(data.canonical_root))throw Error('Canonical queue locator requires explicit recovery');
 return data.canonical_root;
}
const WORKFLOW='.skill-tree/documents/future.json';
function groupedTaskHeaders(root){
 const future=c.read(queueRoot(root),'.skill-tree/documents/future.md');
 if(future===null)return false;
 const lines=future.split(/\r?\n/),queues=new Set(['Pending Queue','Prioritized Next Changes','Backlog']);
 let fenced=false,inQueue=false;
 for(let index=0;index<lines.length;index++){
  const line=lines[index];
  if(line.startsWith('```')){fenced=!fenced;continue;}
  if(fenced)continue;
  const heading=line.match(/^##\s+(.+?)\s*$/);
  if(heading)inQueue=queues.has(heading[1]);
  if(!inQueue||!/^###\s+\S/.test(line))continue;
  let header=index+1;
  while(header<lines.length&&!lines[header].trim())header++;
  if(lines[header]!=='```yaml')continue;
  for(let field=header+1;field<lines.length&&!lines[field].startsWith('```');field++){
   if(/^\s*(?:topic|intake_batch_ids)\s*:/.test(lines[field]))return true;
  }
 }
 return false;
}
function usesSharedWorkflow(profile){
 const layout=profile?.workflow_runtime;
 if(layout!==undefined&&layout!=='owned-v1')throw Error('Unknown owned workflow runtime layout');
 return layout==='owned-v1';
}
function taskGroupingProof(profile,readSource){
 const source=readSource();
 if(source===null||!taskGroupingMarker.test(String(source)))return undefined;
 const digest=c.hash(source);
 if(profile.source_digests[TASK_GROUPING_SOURCE]!==digest||profile.bundle_digests[TASK_GROUPING_BUNDLE]!==digest)return undefined;
 const providers=profile.bundle_digests[INSTALL+'/source/config/providers.json'];
 const helperDigest=usesSharedWorkflow(profile)?c.hash(c.sharedWorkflowEntrypoint(source,providers)):digest;
 const helpers=Object.entries(profile.destinations).filter(([,record])=>Object.hasOwn(record.files,TASK_GROUPING_HELPER));
 if(!helpers.length||helpers.some(([,record])=>record.files[TASK_GROUPING_HELPER]!==helperDigest))return undefined;
 return {schema:1,source_helper_sha256:digest,package_helpers:Object.fromEntries(helpers.map(([rel])=>[rel+'/'+TASK_GROUPING_HELPER,helperDigest]))};
}
function verifyTaskGroupingProof(profile,readFile){
 if(!profile||!Object.hasOwn(profile,'task_grouping'))return undefined;
 const proof=taskGroupingProof(profile,()=>readFile(TASK_GROUPING_BUNDLE));
 if(!proof||c.json(proof)!==c.json(profile.task_grouping)||Object.entries(proof.package_helpers).some(([rel,digest])=>{
  const file=readFile(rel);return file===null||c.hash(file)!==digest;
 }))throw Error('Task grouping capability does not match owned source and package bytes');
 return proof;
}
function groupingFileReader(root,changes={}){
 return relative=>{
  if(Object.hasOwn(changes,relative))return changes[relative];
  const packagePath=path.posix.dirname(path.posix.dirname(relative));
  if(Object.hasOwn(changes,packagePath))return changes[packagePath]?.[TASK_GROUPING_HELPER]??null;
  const file=c.safe(root,relative);
  return fs.existsSync(file)?fs.readFileSync(file):null;
 };
}
function requireGroupedQueueCompatibility(root,profile,readFile=groupingFileReader(root)){
 if(groupedTaskHeaders(root)&&!verifyTaskGroupingProof(profile,readFile))throw Error('Grouped task headers require a compatible owned installation generation');
}
function verifyTaskGroupingProfile(root){
 root=fs.realpathSync(root);
 const profileFile=c.safe(root,PROFILE),before=fs.existsSync(profileFile)?c.hash(fs.readFileSync(profileFile)):null;
 const profile=verify(root,c.safe(root,INSTALL+'/source'));
 const proof=verifyTaskGroupingProof(profile,groupingFileReader(root));
 if(!proof)throw Error('Owned profile lacks verified task grouping support');
 if(!before||c.hash(fs.readFileSync(profileFile))!==before)throw Error('Owned profile changed during task grouping verification');
 return {project_root:root,profile_identity:profile.identity,profile_sha256:before,...proof};
}
function workflowState(root){
 const state=c.readJson(queueRoot(root),WORKFLOW,null);if(state===null)return null;
 if(state.format!=='skill-tree-future'||![2,3].includes(state.schema)||!Array.isArray(state.tasks)||!state.task_progress||typeof state.task_progress!=='object'||Array.isArray(state.task_progress)||!(state.active_run===null||state.active_run&&typeof state.active_run==='object'))throw Error('Unsupported workflow schema; use the manual update checklist');
 if(state.schema===2&&state.run_registry||state.schema===3&&state.active_run!==null)throw Error('Ambiguous workflow run authority; explicit recovery required');
 if(state.schema===3&&(!state.run_registry||state.run_registry.schema!==1||!state.run_registry.runs||typeof state.run_registry.runs!=='object'||Array.isArray(state.run_registry.runs)||Object.entries(state.run_registry.runs).some(([id,run])=>!run||typeof run!=='object'||Array.isArray(run)||run.id!==id||typeof run.phase!=='string'||!run.phase)))throw Error('Unsupported multi-run registry; explicit recovery required');
 return state;
}
function withdrawnRun(run){
 const delivery=run?.delivery,receipts=run?.withdrawal,refs=run?.completion_refs;
 return delivery?.implementation==='withdrawn'&&delivery.status==='withdrawn'&&delivery.publication==='not-requested'
  &&delivery.order_completed===false&&run.phase==='completed'&&Boolean(run.finished_at)
  &&Array.isArray(run.completed_ids)&&run.completed_ids.length===0
  &&receipts!==null&&typeof receipts==='object'&&!Array.isArray(receipts)&&Boolean(refs)
  &&Object.keys(receipts).length>0&&Object.keys(receipts).length===Object.keys(refs).length
  &&Object.entries(receipts).every(([id,sha])=>Object.hasOwn(refs,id)&&/^[a-f0-9]{64}$/.test(sha));
}
// Match retired_unmerged_run in run-workspaces.py. A closed PR alone has no durable delivery.
function retiredPublication(run){
 const d=run.delivery,cleanup=d.worktree_cleanup,scope=cleanup?.attempt?.scope,archive=scope?.archive;
 const sha=value=>typeof value==='string'&&/^[a-f0-9]{64}$/.test(value);
 const successor=scope?.disposition==='closed'&&d.status==='superseded'
  &&d.superseded_by!==null&&typeof d.superseded_by==='object'&&!Array.isArray(d.superseded_by);
 return run.phase==='completed'&&d.implementation==='completed'&&run.workspace_state==='removed'
  &&cleanup?.status==='removed'&&d.order_completed===false&&d.merge_commit==null&&scope?.merge_commit==null
  &&sha(archive?.request_sha256)&&(archive.kind==='remote'||archive.kind==='bundle'&&sha(archive.sha256))
  &&(scope.disposition===d.status||successor);
}
function unfinishedRun(run){
 if(!run||withdrawnRun(run))return false;
 const delivery=run.delivery||{},authorization=delivery.authorization||{};
 if(delivery.implementation==='cancelled'&&run.phase==='cancelled'&&run.cancellation
    &&typeof run.cancellation==='object'&&!Array.isArray(run.cancellation)&&Object.keys(run.cancellation).length)return false;
 if(['closed','superseded'].includes(delivery.status))return !retiredPublication(run);
 if(delivery.status==='externally-merged'){
  const tasks=run.completed_ids,records=delivery.external_deliveries;
  return !(run.phase==='completed'&&delivery.implementation==='completed'&&delivery.order_completed===true
   &&Array.isArray(tasks)&&tasks.length&&records&&Object.keys(records).length===new Set(tasks).size
   &&tasks.every(id=>['commit','merge_commit','target_head'].every(key=>typeof records[id]?.[key]==='string'
    &&/^[a-f0-9]{40}(?:[a-f0-9]{24})?$/.test(records[id][key]))));
 }
 if(run.reviewed_local_delivery&&delivery.publication==='not-requested'){
  return !(delivery.implementation==='completed'&&delivery.order_completed===true&&['review-ready','merged'].includes(delivery.status));
 }
 if(authorization.pr===false&&authorization.merge===true){
  const {merge,target_admission:target,validation}=delivery.local_integration||{};
  const gitObject=value=>typeof value==='string'&&/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(value);
  const sha256=value=>typeof value==='string'&&/^[a-f0-9]{64}$/.test(value);
  const exactMerge=gitObject(merge?.commit)&&gitObject(merge.tree)
   &&Array.isArray(merge.parents)&&merge.parents.length===2&&merge.parents.every(gitObject);
  const exactTarget=exactMerge&&target?.merge_commit===merge.commit&&sha256(target.profile_identity);
  const checked=exactTarget&&validation?.merge_commit===merge.commit&&validation.profile_identity===target.profile_identity
   &&Array.isArray(validation.checks)&&validation.checks.length>0&&validation.checks.every(check=>check?.exit_code===0)
   &&Array.isArray(validation.evidence)&&validation.evidence.length===1
   &&typeof validation.evidence[0]?.path==='string'&&sha256(validation.evidence[0].sha256);
  return !(delivery.implementation==='completed'&&delivery.status==='merged'&&delivery.order_completed===true&&checked);
 }
 return !(delivery.implementation==='completed'&&(['local-result','merged'].includes(delivery.status)||delivery.status==='pr-ready'&&!authorization.merge));
}
function hookCanonicalDocument(raw){
 // Preserve owned Python JSON numeric/string tokens; JS numeric rendering differs.
 let at=0;const space=()=>{while(/\s/.test(raw[at]||'')&&at<raw.length)at++;};
 function stringToken(){const begin=at++;let escaped=false;for(;at<raw.length;at++){const char=raw[at];if(!escaped&&char==='"'){at++;return raw.slice(begin,at);}if(!escaped&&char==='\\')escaped=true;else escaped=false;}throw Error('Malformed invocation JSON string');}
 function compare(left,right){const a=Array.from(left),b=Array.from(right);for(let i=0;i<Math.min(a.length,b.length);i++){const delta=a[i].codePointAt(0)-b[i].codePointAt(0);if(delta)return delta;}return a.length-b.length;}
 function value(depth){
  space();const char=raw[at];
  if(char==='"')return stringToken();
  if(char==='{'){
   at++;space();const entries=[];if(raw[at]==='}'){at++;return '{}';}
   while(true){space();if(raw[at]!=='"')throw Error('Malformed invocation JSON key');const key=stringToken(),name=JSON.parse(key);space();if(raw[at++]!==':')throw Error('Malformed invocation JSON object');const item=value(depth+1);if(depth!==0||name!=='chain_hash')entries.push({name,key,item});space();const separator=raw[at++];if(separator==='}')break;if(separator!==',')throw Error('Malformed invocation JSON object');}
   entries.sort((a,b)=>compare(a.name,b.name));return '{'+entries.map(item=>item.key+':'+item.item).join(',')+'}';
  }
  if(char==='['){at++;space();const items=[];if(raw[at]===']'){at++;return '[]';}while(true){items.push(value(depth+1));space();const separator=raw[at++];if(separator===']')break;if(separator!==',')throw Error('Malformed invocation JSON array');}return '['+items.join(',')+']';}
  const begin=at;while(at<raw.length&&!/[\s,}\]]/.test(raw[at]))at++;if(begin===at)throw Error('Malformed invocation JSON token');return raw.slice(begin,at);
 }
 const result=value(0);space();if(at!==raw.length)throw Error('Malformed invocation JSON suffix');return result;
}
function readHookRecords(root){
 const owner=queueRoot(root),directory=c.safe(owner,'.skill-tree/invocations');
 if(!fs.existsSync(directory))return [];
 if(!fs.lstatSync(directory).isDirectory())throw Error('Malformed invocation metadata directory; explicit recovery required');
 const records=[];
 for(const name of fs.readdirSync(directory).sort()){
  if(!/^hc-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\.json$/.test(name))throw Error('Unknown invocation metadata; explicit recovery required');
  const file=c.safe(owner,'.skill-tree/invocations/'+name);let record;
  let raw;try{raw=fs.readFileSync(file,'utf8');record=JSON.parse(raw);}catch{throw Error('Malformed invocation metadata; explicit recovery required');}
  if(record.schema!==1||record.id?.toLowerCase()+'.json'!==name||typeof record.chain_hash!=='string'||!/^([a-f0-9]{64})$/.test(record.chain_hash)||!record.attempts||Array.isArray(record.attempts)||!Array.isArray(record.stages)||!Number.isSafeInteger(record.revision)||record.revision<1)throw Error('Unsupported invocation metadata; explicit recovery required');
  if(c.hash(hookCanonicalDocument(raw))!==record.chain_hash)throw Error('Invocation metadata checksum changed; explicit recovery required');
  for(const attempt of Object.values(record.attempts)){
   if(!attempt||!['prepared','invoking','unknown','returned','failed','unavailable','cancelled'].includes(attempt.status))throw Error('Malformed original invocation attempt; explicit recovery required');
  }
  if(record.state==='superseded'){
   const id=record.superseded_by;if(typeof id!=='string'||!/^HC-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(id)||!fs.existsSync(c.safe(owner,'.skill-tree/invocations/'+id.toLowerCase()+'.json')))throw Error('Missing invocation replacement; explicit recovery required');
  }
  records.push(record);
 }
 return records;
}
function pendingHookOperation(root){return readHookRecords(root).some(record=>Object.values(record.attempts).some(attempt=>['prepared','invoking','unknown'].includes(attempt.status)));}

let updatePermit=null;
function updateAuthorized(root){
 const owner=queueRoot(root), request=c.readJson(owner,'.skill-tree/.update-request.json',null);
 if(!request){
  if(updatePermit)throw Error('Missing update request');
  return false;
 }
 if(!updatePermit||request.schema!==1||request.phase!=='sealed'||request.root!==owner||
    updatePermit.operation_id!==request.operation_id||updatePermit.token!==request.token||
    updatePermit.scope!==request.scope||updatePermit.checkout!==root||
    updatePermit.request_sha256!==c.hash(c.read(owner,'.skill-tree/.update-request.json')))
  throw Error('A coordinated update owns the installation checkpoint');
 const state=c.read(owner,WORKFLOW);
 if((state===null?null:c.hash(state))!==request.state_sha256)throw Error('The sealed update checkpoint changed');
 return true;
}
function withUpdatePermit(root,permit,action){
 if(updatePermit||!permit)throw Error('Invalid nested update authority');
 updatePermit=permit;
 try{updateAuthorized(root);return action();}finally{updatePermit=null;}
}
function hasActiveOperation(root){
 if(pendingHookOperation(root))return true;
 const state=workflowState(root);if(!state)return false;
 for(const progress of Object.values(state.task_progress))for(const slot of Object.values(progress.checks||{})){
  const attempt=slot.attempt;if(attempt&&!Object.values(slot.receipts||{}).some(r=>r.attempt_id===attempt.attempt_id)&&slot.result?.attempt_id!==attempt.attempt_id&&slot.red?.attempt_id!==attempt.attempt_id)return true;
 }
 if(updatePermit&&updateAuthorized(root))return false;
 const active=run=>{
  if(!run)return false;
  if(run.maintenance!==undefined&&run.maintenance!==null){
   const focus=run.maintenance;
   if(typeof focus!=='object'||Array.isArray(focus)||typeof focus.phase!=='string'||!focus.phase)throw Error('Unsupported maintenance checkpoint; explicit recovery required');
   if(active(focus))return true;
  }
  return unfinishedRun(run)&&!run.stop_reason&&!['blocked','validate','awaiting-validation','refresh-profile','validation-blocked'].includes(run.phase);
 };
 const runs=state.run_registry?Object.values(state.run_registry.runs):[state.active_run];return runs.some(active);
}
function stoppedWorkflow(root){
 if(updatePermit&&updateAuthorized(root))return null;
 const state=workflowState(root);if(!state||queueRoot(root)!==root)return null;
 const runs=state.run_registry?Object.values(state.run_registry.runs):[state.active_run];
 const unfinished=runs.filter(unfinishedRun);if(!unfinished.length)return null;
 for(const run of unfinished){run.profile_refresh_required=true;
 if(!run.stop_reason)run.stop_reason='Installation profile changed; re-admit before continuation';}
 return c.json(state);
}
function materialize(root,rel,files){const dest=c.safe(root,rel);fs.mkdirSync(dest,{recursive:true});for(const [name,content] of Object.entries(files)){const file=c.safe(root,path.posix.join(rel,name));if(fs.existsSync(file))throw Error('Staged resource path collision: '+name);fs.mkdirSync(path.dirname(file),{recursive:true});fs.writeFileSync(file,content);}}
function transactionPaths(channel='core'){
 if(!['core','plugins'].includes(channel))throw Error('Unsupported installation transaction channel');
 return channel==='core'?{stage:INSTALL+'/.staging',backups:INSTALL+'/.backups',journal:INSTALL+'/.journal.json',last:INSTALL+'/.last-transaction.json'}:{stage:INSTALL+'/.plugin-staging',backups:INSTALL+'/.plugin-backups',journal:INSTALL+'/.plugin-journal.json',last:INSTALL+'/.last-plugin-transaction.json'};
}
function verifyPluginBackups(root){
 const {backups,last}=transactionPaths('plugins'),directory=c.safe(root,backups);
 const actual=fs.existsSync(directory)?fs.readdirSync(directory).sort():[];
 const retained=c.readJson(root,last,null);
 const conflict=()=>Error('Unowned or modified retained plugin backups');
 if(!retained){if(fs.existsSync(directory)||fs.existsSync(c.safe(root,last)))throw conflict();return;}
 if(retained.schema!==1||retained.channel!=='plugins'||!Array.isArray(retained.entries))throw conflict();
 const expected=[];
 for(const {backup,old} of retained.entries){
  if(typeof backup!=='string'||path.posix.dirname(backup)!==backups||!/^\d+$/.test(path.posix.basename(backup))||treeHash(root,backup,true)!==old)throw conflict();
  if(old!==null)expected.push(path.posix.basename(backup));
 }
 if(c.json(actual)!==c.json(expected.sort()))throw conflict();
}
function recover(root,channel='core',observed){
 const paths=transactionPaths(channel);
 let journal;
 if(observed===undefined)journal=c.readJson(root,paths.journal,null);
 else{
  const raw=setupProofBytes(root,paths.journal);
  const current=raw===null?null:Buffer.isBuffer(raw)?c.hash(raw):'unavailable';
  if(current==='unavailable'||current!==observed)throw Error('Cannot recover a journal without its exact sealed bytes');
  if(raw!==null){journal=JSON.parse(raw.toString('utf8').replace(/^\uFEFF/,''));if(!journal)throw Error('Unsupported installation journal');}
 }
 if(!journal)return;
 const tree=(rel,dest=rel)=>treeHash(root,rel,channel==='plugins'||isInitialPluginFile(dest));
 if(journal.schema!==1||!Array.isArray(journal.entries)||Object.hasOwn(journal,'channel')&&journal.channel!==channel||channel==='plugins'&&journal.channel!=='plugins')throw Error('Unsupported installation journal');
 for(const e of journal.entries){
  const belongs=(rel,base)=>typeof rel==='string'&&path.posix.normalize(rel)===rel&&!rel.includes('\\')&&rel.startsWith(base+'/');
  if(!belongs(e.backup,paths.backups)||e.staged!==null&&!belongs(e.staged,paths.stage))throw Error('Installation journal mixes transaction channels');
  const actual=tree(e.dest),backup=tree(e.backup,e.dest),stage=e.staged?tree(e.staged,e.dest):null;
  if(actual!==e.old&&actual!==e.next&&!(actual===null&&backup===e.old))throw Error('Interrupted installation conflicts: '+e.dest);
  if(e.next!==null&&actual!==e.next&&stage!==e.next)throw Error('Missing or modified staged generation: '+e.dest);
 }
 if(channel==='core'&&groupedTaskHeaders(root)){
  const readNext=relative=>{
   const entry=journal.entries.find(item=>relative===item.dest||relative.startsWith(item.dest+'/'));
   if(!entry)return groupingFileReader(root)(relative);
   if(entry.next===null)return null;
   const stage=tree(entry.dest)===entry.next?entry.dest:entry.staged;
   const file=c.safe(root,stage+relative.slice(entry.dest.length));
   return fs.existsSync(file)?fs.readFileSync(file):null;
  };
  const nextProfile=readNext(PROFILE);
  requireGroupedQueueCompatibility(root,nextProfile===null?null:JSON.parse(nextProfile),readNext);
 }
 for(const e of journal.entries){
  if(tree(e.dest)===e.next)continue;
  const dest=c.safe(root,e.dest),backup=c.safe(root,e.backup);
  if(fs.existsSync(dest)){fs.mkdirSync(path.dirname(backup),{recursive:true});if(fs.existsSync(backup))throw Error('Recovery backup conflict: '+e.dest);fs.renameSync(dest,backup);}
  if(e.staged){fs.mkdirSync(path.dirname(dest),{recursive:true});fs.renameSync(c.safe(root,e.staged),dest);}
 }
 if(channel==='core'&&journal.entries.some(entry=>entry.dest===PROFILE&&entry.next===null)){
  // An initial-generation rollback leaves no core manager or rollback owner.
  const source=INSTALL+'/source';
  if(Object.keys(filesAt(root,source)||{}).length)throw Error('Unexpected maintenance source remained after rollback');
  fs.rmSync(c.safe(root,source),{recursive:true,force:true});
  fs.rmSync(c.safe(root,paths.last),{force:true});
  fs.rmSync(c.safe(root,paths.backups),{recursive:true,force:true});
 }else fs.writeFileSync(c.safe(root,paths.last),c.json(journal));
 fs.rmSync(c.safe(root,paths.stage),{recursive:true,force:true});
 fs.unlinkSync(c.safe(root,paths.journal));
 // Backups retain one completed generation for explicit reviewed rollback.
}
function transaction(root,changes,expected={},beforeActivate=null,channel='core',sealJournal,guardedOperation){
 const {stage,backups,journal}=transactionPaths(channel);
 const plugin=channel==='plugins',tree=(rel,dest=rel)=>treeHash(root,rel,plugin||isInitialPluginFile(dest));
 const staging=c.safe(root,stage),journalPath=c.safe(root,journal);
 let sealed;
 if(fs.existsSync(staging)){
  if(plugin)throw Error('Plugin staging already exists; inspect the retained files before retrying');
  fs.rmSync(staging,{recursive:true});
 }
 for(const [dest,hash] of Object.entries(expected))if(tree(dest)!==hash)throw Error('Destination changed after ownership validation: '+dest);
 fs.mkdirSync(staging);
 try{
  const entries=[];let n=0;
  for(const [dest,change] of Object.entries(changes)){
   const old=Object.hasOwn(expected,dest)?expected[dest]:tree(dest),backup=backups+'/'+n,staged=change===null?null:stage+'/'+n;
   if(change!==null){if(typeof change==='string'||Buffer.isBuffer(change)||change instanceof Uint8Array){const p=c.safe(root,staged);fs.mkdirSync(path.dirname(p),{recursive:true});const settings=Object.values(contexts.hookFiles).includes(dest);
    const mode=settings?(fs.lstatSync(c.safe(root,dest),{throwIfNoEntry:false})?.mode??0o600)&0o777:undefined;
    fs.writeFileSync(p,change,{mode});if(settings)fs.chmodSync(p,mode);
   }else materialize(root,staged,change);}
   const next=staged?tree(staged,dest):null;
   if(old!==next)entries.push({dest,old,next,backup,staged});n++;
  }
  for(const [dest,hash] of Object.entries(expected))if(tree(dest)!==hash)throw Error('Destination changed during staging: '+dest);
  if(beforeActivate)beforeActivate();
  if(!entries.length)return;
  if(plugin)verifyPluginBackups(root);
  const metadata=plugin?{}:{project_root:fs.realpathSync(root)};
  const journalBytes=c.json({schema:1,channel,entries,...metadata,
   ...(guardedOperation?{guarded_operation:guardedOperation}:{})});
  if(sealJournal){sealJournal(journalBytes);sealed=c.hash(journalBytes);}
  if(fs.existsSync(c.safe(root,backups)))fs.rmSync(c.safe(root,backups),{recursive:true});
  fs.writeFileSync(journalPath,journalBytes);
 }finally{
  if(!fs.existsSync(journalPath))fs.rmSync(staging,{recursive:true,force:true});
 }
 recover(root,channel,sealed);
}
function setupProofBytes(root,relative,limit=16*1024*1024){
 try{
  const file=c.safe(root,relative);
  const stat=fs.lstatSync(file,{throwIfNoEntry:false});
  if(!stat)return null;
  if(!stat.isFile()||stat.size>limit)return 'unavailable';
  const fd=fs.openSync(file,fs.constants.O_RDONLY|fs.constants.O_NOFOLLOW|fs.constants.O_NONBLOCK);
  try{
   const actual=fs.fstatSync(fd);
   if(!actual.isFile()||actual.dev!==stat.dev||actual.ino!==stat.ino||actual.size>limit)return 'unavailable';
   const raw=Buffer.alloc(actual.size+1);
   const size=fs.readSync(fd,raw,0,raw.length,0);
   if(size!==actual.size||fs.fstatSync(fd).mtimeMs!==actual.mtimeMs)return 'unavailable';
   return raw.subarray(0,size);
  }finally{fs.closeSync(fd);}
 }catch{return 'unavailable';}
}
function setupObservation(root){
 const inputs={profile_sha256:PROFILE};
 for(const channel of ['core','plugins']){
  const {journal,last}=transactionPaths(channel);
  inputs[channel+'_journal_sha256']=journal;
  inputs[channel+'_last_sha256']=last;
 }
 return Object.fromEntries(Object.entries(inputs).map(([key,relative])=>{
  const raw=setupProofBytes(root,relative);
  return [key,Buffer.isBuffer(raw)?c.hash(raw):raw];
 }));
}
function writeSetupReceipt(root,relative,record,exclusive){
 const target=c.safe(root,relative);
 fs.mkdirSync(path.dirname(target),{recursive:true});
 const temporary=c.safe(root,SETUP_OPERATIONS+'/.pending-'+randomUUID());
 try{
  const fd=fs.openSync(temporary,'wx',0o600);
  try{fs.writeFileSync(fd,c.json(record));fs.fsyncSync(fd);}finally{fs.closeSync(fd);}
  if(exclusive)fs.linkSync(temporary,c.safe(root,relative));
  else fs.renameSync(temporary,c.safe(root,relative));
 }finally{fs.rmSync(temporary,{force:true});}
}
function setupRequestDigest(kind,scope,layout){
 const request={kind,scope};
 return c.hash(c.json(kind==='install'?{...request,workflow_layout:layout}:request));
}
function beginSetupOperation(root,setup){
 const id=setup.id??'OP-'+randomUUID();
 if(!setupOperationId.test(id))throw Error('Select an exact setup operation ID');
 const relative=SETUP_OPERATIONS+'/'+id+'.json';
 const scope=setup.scope();
 const requestFor=layout=>setupRequestDigest(setup.kind,scope,layout);
 const current=setupObservation(root);
 const retained=setupProofBytes(root,relative,4096);
 if(retained==='unavailable')throw Error('The selected setup operation receipt cannot be read');
 const previous=retained===null?null:JSON.parse(retained);
 let layout=setup.sharedWorkflow??previous?.workflow_layout??null;
 if(setup.kind==='install'&&setup.sharedWorkflow===undefined&&current.core_journal_sha256===null){
  try{layout=usesSharedWorkflow(receipt(root));}catch{layout=null;}
 }
 if(previous){
  if(previous.schema!==1||previous.operation_id!==id||previous.kind!==setup.kind||
     previous.request_sha256!==requestFor(previous.workflow_layout??null)||
     !['pending','failed','completed'].includes(previous.status)||
     !Number.isSafeInteger(previous.attempts)||previous.attempts<1)
   throw Error('Setup operation ID belongs to a different request');
  if(setup.kind==='install'&&previous.workflow_layout!=null&&layout!==null&&previous.workflow_layout!==layout)
   throw Error('Setup operation ID belongs to a different workflow runtime layout');
  if(previous.status==='completed'){
   if(Object.values(current).includes('unavailable')||c.json(current)!==c.json(previous.observed)||
      current.core_journal_sha256!==null||current.plugins_journal_sha256!==null)
    throw Error('The completed setup operation no longer covers the observed journal or profile');
   return {id,replayed:true,layout};
  }
  for(const channel of ['core','plugins']){
   const journal=channel+'_journal_sha256',last=channel+'_last_sha256';
   const activation=channel==='core'?previous.activation_journal_sha256:null;
   const expected=activation??previous.before?.[journal];
   const consumed=typeof expected==='string'&&expected!=='unavailable'&&current[journal]===null&&
     current[last]===expected&&previous.before[last]!==expected;
   const unpublished=activation&&current[journal]===null&&current[last]===previous.observed[last]&&
     current.profile_sha256===previous.observed.profile_sha256;
   if(expected==='unavailable'||current[journal]!==expected&&!consumed&&!unpublished)
    throw Error('Setup operation journal changed since the original attempt');
  }
 }
 if(!previous&&setup.requireOriginalRecovery&&
    (current.core_journal_sha256!==null||current.plugins_journal_sha256!==null))
  throw Error('Recover the original owned installation operation before guarded refresh');
 const timestamp=new Date().toISOString();
 layout=previous?.workflow_layout??layout;
 const record={schema:1,operation_id:id,kind:setup.kind,request_sha256:requestFor(layout),
  status:'pending',stage:'recover',started_at:previous?.started_at??timestamp,observed_at:timestamp,
  attempts:(previous?.attempts??0)+1,before:previous?.before??current,observed:current,
  activation_journal_sha256:previous?.activation_journal_sha256??null};
 if(setup.kind==='install')record.workflow_layout=layout;
 writeSetupReceipt(root,relative,record,!previous);
 return {id,record,relative,frontier:current,requestFor};
}
function freezeSetupWorkflow(root,session,requested){
 const layout=requested??usesSharedWorkflow(receipt(root));
 if(!session)return layout;
 if(session.record.workflow_layout===null){
  session.record={...session.record,workflow_layout:layout,request_sha256:session.requestFor(layout),
   stage:'install',observed_at:new Date().toISOString(),observed:setupObservation(root)};
  writeSetupReceipt(root,session.relative,session.record,false);
 }else if(session.record.workflow_layout!==layout){
  throw Error('Setup operation ID belongs to a different workflow runtime layout');
 }
 return layout;
}
function sealSetupActivation(root,session,journalBytes){
 if(Buffer.byteLength(journalBytes)>16*1024*1024)throw Error('The installation activation journal exceeds the proof limit');
 session.record={...session.record,stage:'install',activation_journal_sha256:c.hash(journalBytes),
  observed_at:new Date().toISOString(),observed:setupObservation(root)};
 writeSetupReceipt(root,session.relative,session.record,false);
}
function finishSetupOperation(root,session,status,stage){
 if(!session)return;
 writeSetupReceipt(root,session.relative,{...session.record,status,stage,
  observed_at:new Date().toISOString(),observed:setupObservation(root)},false);
}
function acquireInstallationLock(filename,message){
 try{return fs.openSync(filename,'wx',0o600);}
 catch(error){
  if(error.code!=='EEXIST')throw error;
  const held=Error(message);
  held.lockKind='installation';
  throw held;
 }
}

function locked(root,action,{recoverPending=true,recoverPluginPending=true,onPending,setup,beforeRecovery,initialProfile=false}={}){
 const owner=queueRoot(root),barrier=owner!==root?c.safe(owner,INSTALL+'/.install-lock'):null;
 const lock=c.safe(root,INSTALL+'/.install-lock');
 const identity=c.json({pid:process.pid,host:require('node:os').hostname()});
 let barrierFd,fd;
 try{
  if(barrier){
   fs.mkdirSync(path.dirname(barrier),{recursive:true});
   barrierFd=acquireInstallationLock(barrier,'Canonical installation lock exists');
   fs.writeFileSync(barrierFd,identity);
  }
  try{
   fs.mkdirSync(path.dirname(lock),{recursive:true});
   fd=acquireInstallationLock(lock,'Installation lock exists; inspect PID/host before explicit removal');
   fs.writeFileSync(fd,identity);
  }catch(error){
   if(initialProfile && ['EPERM','EACCES','EROFS'].includes(error.code)){
    throw Error('Initial profile setup cannot write the linked checkout installation lock ('+error.code+'). '+
     'Restore write access to the linked checkout and retry prepare-worktree-profile with the original run ID.');
   }
   throw error;
  }
  if(fs.existsSync(c.safe(owner,'.skill-tree/.writer-lock')))throw Error('Workflow writer lock exists; reach a cleanup/handoff boundary before installation');
  updateAuthorized(root);
  beforeRecovery?.();
  const session=setup?beginSetupOperation(root,setup):null;
  if(session?.replayed)return {...setup.replay(session.layout),operation_id:session.id,replayed:true};
  let stage='recover',value;
  try{
   if(session&&['core','plugins'].some(channel=>session.frontier[channel+'_journal_sha256']==='unavailable'))
    throw Error('Cannot recover a journal without its exact sealed bytes');
   const pluginPending=fs.existsSync(c.safe(root,transactionPaths('plugins').journal));
   if(pluginPending&&!recoverPluginPending)throw Error('Plugin installation recovery is required; use the owned manager --recover');
   const pending=pluginPending||fs.existsSync(c.safe(root,transactionPaths('core').journal));
   if(pending&&!recoverPending){
    if(typeof onPending==='function')return onPending();
    throw Error('Owned installation recovery is required before this operation');
   }
   if(pending&&hasActiveOperation(root))throw Error('Active controller must reach a stopped cleanup/handoff before transaction recovery');
   recover(root,'core',session?.frontier.core_journal_sha256);
   recover(root,'plugins',session?.frontier.plugins_journal_sha256);
   stage=setup?.kind==='install'?'install':'recover';
   value=action(session);
  }catch(error){
   if(session){
    error.operation_id=session.id;
    try{finishSetupOperation(root,session,'failed',stage);}catch{error.operation_receipt_pending=true;}
   }
   throw error;
  }
  if(!session)return value;
  try{finishSetupOperation(root,session,'completed','complete');}
  catch(error){error.operation_id=session.id;throw error;}
  return {...value,operation_id:session.id};
 }finally{
  try{if(fd!==undefined){fs.closeSync(fd);fs.unlinkSync(lock);}}
  finally{if(barrierFd!==undefined){fs.closeSync(barrierFd);fs.unlinkSync(barrier);}}
 }
}
function bundle(source,flavor){
 const files={};for(const rel of Object.keys(c.sourceInputs(source))){
  if(flavor!=='director'&&rel.startsWith('domains/')&&!rel.startsWith('domains/'+flavor+'/'))continue;
  if(rel==='config/repository.json')continue;
  files['source/'+rel]=c.read(source,rel);
 }
 files['package.json']='{"type":"commonjs"}\n';
 files['manager.js']="#!/usr/bin/env node\n'use strict';\nconst path=require('node:path');\nconst manager=require('./source/lib/installation.js');\nprocess.exitCode=manager.localMain(path.resolve(__dirname,'../..'),path.join(__dirname,'source'),process.argv.slice(2));\n";
 return files;
}
function verifyHiddenInstall(root, policy, destinations, bridges){
 if(policy===undefined)return;
 const prefix=policy?.branch_prefix;
 if(typeof prefix!=='string'||!prefix||Object.keys(policy).length!==1||/skill[._ -]*tree/i.test(prefix))
  throw Error('A hidden installation requires a neutral branch prefix');
 if(bridges.length)throw Error('Remove owned instruction bridges before a hidden installation');
 const {spawnSync}=require('node:child_process');
 const git=(args,input)=>spawnSync('git',['--no-optional-locks','-C',root,...args],{encoding:'utf8',input,timeout:10000});
 if(git(['check-ref-format','--branch',prefix+'restore-login']).status!==0)
  throw Error('Invalid hidden installation branch prefix');
 const directories=['.skill-tree',...destinations];
 const tracked=git(['--literal-pathspecs','ls-files','-z','--',...directories]);
 const ignored=git(['check-ignore','--no-index','--verbose','--stdin','-z'],directories.map(d=>d+'/').join('\0')+'\0');
 const fields=ignored.stdout?.split('\0')||[];
 const rules=directories.map((directory,index)=>{
  const [source,line,pattern,path]=fields.slice(index*4,index*4+4);
  return {source,line,pattern,path};
 });
 // Verbose check-ignore also reports negated patterns. Only positive matches authorize hidden files.
 if(tracked.status!==0||tracked.stdout||ignored.status!==0||fields.length!==4*directories.length+1||
    rules.some((rule,i)=>!rule.source||!rule.pattern||rule.pattern.startsWith('!')||rule.path!==directories[i]+'/'))
  throw Error('A hidden installation requires untracked, ignored tooling directories in the project Git repository');
 return rules;
}

function plan(root,source,flavor,selections,options={}){
 const profileBefore=treeHash(root,PROFILE);
 const inherited=options[INITIAL_TRACKED_PROFILE]?.();
 const old=inherited??receipt(root);
 if(old&&!inherited)verifyOwned(root,old,true,undefined,false);
 const workflowBefore=treeHash(root,WORKFLOW);
 if(!old&&fs.existsSync(c.safe(root,INSTALL))){
  if(hasRetainedCore(root))throw missingReceipt(root);
  const {REGISTRY,PACKAGES,NOOP_REQUESTS,verifyInstalled}=require('./plugin-registry.js');
  const {backups,last}=transactionPaths('plugins');
  // Owned plugin state survives removal of the independent core generation.
  const allowed=new Set(['.install-lock','plugin-known.json',...[REGISTRY,PACKAGES,NOOP_REQUESTS,backups,last].map(rel=>path.posix.basename(rel))]);
  if(fs.readdirSync(c.safe(root,INSTALL)).some(name=>!allowed.has(name)))throw Error('Unowned maintenance directory conflict');
  if(fs.existsSync(c.safe(root,backups))||fs.existsSync(c.safe(root,last))){
   if(!fs.existsSync(c.safe(root,REGISTRY)))throw Error('Unowned maintenance directory conflict');
   verifyInstalled(root);verifyPluginBackups(root);
  }
 }
 if(!options[INITIAL_WORKTREE_PROFILE]&&hasActiveOperation(root))throw Error('Active controller must checkpoint at a stopped cleanup/handoff point before installation or refresh');
 const requested=[...selections];
 if(old)for(const [rel,record] of Object.entries(old.destinations))requested.push({rel,provider:record.provider,providers:owners(record),name:record.name});
 const merged={};for(const item of requested){if(!merged[item.rel])merged[item.rel]={...item,providers:[]};merged[item.rel].providers=[...new Set([...merged[item.rel].providers,...(item.providers||[item.provider])])].sort();}
 const unique=Object.values(merged),names=[...new Set(unique.map(s=>s.name))];
 const previousLayout=usesSharedWorkflow(old);
 const ownedWorkflow=options.sharedRuntime??previousLayout;
 if(typeof ownedWorkflow!=='boolean')throw Error('Select an explicit supported workflow runtime layout');
 const hiddenInstall=options.hiddenInstall===undefined?old?.hidden_install:options.hiddenInstall;
 // A stored namespace may still be verified during recovery. New selections must describe the change.
 if(!Object.hasOwn(options,INITIAL_WORKTREE_PROFILE) && options.hiddenInstall!==undefined
    && hiddenInstall?.branch_prefix!==old?.hidden_install?.branch_prefix
    && !require('../common/scripts/branch-categories.json').some(kind=>hiddenInstall?.branch_prefix===kind+'/'))
  throw Error('Choose a change category for the hidden installation, e.g. feature/ or bugfix/');
 verifyHiddenInstall(root,hiddenInstall,Object.keys(merged),[...Object.keys(old?.bridges||{}),...(options.bridges||[])]);
 const profile=c.resolveProfile(source,root,flavor,{...options,hiddenInstall});
 const built=c.compose(source,profile,names,{ownedWorkflow,pluginRoot:options.pluginRoot}),changes={},destinations={...(old?.destinations||{})};
 const policyBefore=treeHash(root,development.CONFIG);
 if(Object.hasOwn(options,'developmentPolicy'))changes[development.CONFIG]=options.developmentPolicy;
 for(const item of unique){
  const current=filesAt(root,item.rel),owned=old?.destinations[item.rel];
  if(current&&!owned)throw Error('Unowned destination conflict, including --force: '+item.rel);
  const files=built.packages[item.name];if(!files)throw Error('Missing composed operation: '+item.name);
  changes[item.rel]=files;destinations[item.rel]={provider:owned?.provider||item.provider,providers:[...new Set([...(owned?owners(owned):[]),...item.providers])].sort(),name:item.name,flavor,files:built.output_digests[item.name],identity:c.hash(c.json(built.output_digests[item.name]))};
 }
 const bridges={...(old?.bridges||{})},bridgeBefore={};
 const selectedBridges=new Set(options.bridges||[]);
 const legacyOpenCode='.opencode/AGENTS.md';
 const legacyOwners=old?.bridges?.[legacyOpenCode]?.providers||[];
 const openCode=c.readJson(source,'config/providers.json').providers.find(provider=>provider.id==='opencode');
 const migrateOpenCode=!inherited&&legacyOwners.includes('opencode')&&openCode?.bridgePath===AGENTS_PATH;
 if(migrateOpenCode){
  selectedBridges.delete(legacyOpenCode);
  const remaining=legacyOwners.filter(owner=>owner!=='opencode');
  if(remaining.length)bridges[legacyOpenCode]={...bridges[legacyOpenCode],providers:remaining};
  else{
   const current=c.read(root,legacyOpenCode),owned=bridgeBlock(current);
   bridgeBefore[legacyOpenCode]=treeHash(root,legacyOpenCode);
   const surrounding=current.replace(owned,'');
   changes[legacyOpenCode]=current==='\n\n'+owned+'\n'?null:surrounding;
   delete bridges[legacyOpenCode];
  }
 }
 const bridgePaths=new Set(inherited?[]:[...selectedBridges,...Object.keys(bridges)]);
 if(migrateOpenCode)bridgePaths.add(AGENTS_PATH);
 // Role agents follow the current source generation, like owned skill packages, also for tracked profiles.
 // A stored choice equal to a newer catalog default drops out; a choice the catalog no longer accepts stops with the reset route.
 let agentSettings;
 try{agentSettings=roleAgentGenerator(source).normalize(Object.hasOwn(options,'agentSettings')?options.agentSettings:old?.agent_settings);}
 catch(error){
  if(Object.hasOwn(options,'agentSettings'))throw error;
  throw Error(error.message+'. Reset the standing role choice through the agents.py preview and apply reset in .skill-tree/installation/source/src/claude/agents.py before updating');
 }
 const generated=roleAgents(source,hiddenInstall?[]:Object.values(destinations).flatMap(owners),agentSettings);
 for(const rel of bridgePaths){
  const current=c.read(root,rel)||'',existing=bridgeBlock(current);bridgeBefore[rel]=treeHash(root,rel);
  if(existing&&!old?.bridges[rel])throw Error('Unowned bridge conflict: '+rel);
  const block=renderBridge(source,flavor,profile,rel,Object.keys(generated).length>0);
  changes[rel]=existing?current.replace(existing,block):current+(current.endsWith('\n')?'\n':'\n\n')+block+'\n';
  const providers=new Set(bridges[rel]?.providers||[]);
  if(selectedBridges.has(rel)&&options.provider)providers.add(options.provider);
  if(migrateOpenCode&&rel===AGENTS_PATH)providers.add('opencode');
  bridges[rel]={hash:c.hash(block),providers:[...providers].sort()};
 }
 for(const [rel,item] of Object.entries(generated)){
  if(fs.existsSync(c.safe(root,rel))&&!old?.agents?.[rel])
   throw Error('Unowned role agent conflict: '+rel+'. Move the existing file before installing Claude Code role agents.');
  changes[rel]=item.content;
 }
 const agents=roleAgentRecords(generated);
 for(const rel of Object.keys(old?.agents||{}))if(!agents[rel])changes[rel]=null;
 const maintenance=bundle(source,flavor),bundle_digests={};
 for(const [rel,content] of Object.entries(maintenance)){const dest=INSTALL+'/'+rel;if(fs.existsSync(c.safe(root,dest))&&!old?.bundle_digests[dest])throw Error('Unowned maintenance file conflict: '+dest);changes[dest]=content;bundle_digests[dest]=c.hash(content);}
 for(const rel of Object.keys(old?.bundle_digests||{}))if(!bundle_digests[rel])changes[rel]=null;
 let source_digests=built.source_digests;
 if(old&&source===c.safe(root,INSTALL+'/source')){
  if(Object.entries(source_digests).some(([rel,digest])=>old.source_digests[rel]!==digest))throw Error('Bundle and source recipe identities disagree');
  source_digests=old.source_digests;
 }
 const next={...profile,source_digests,destinations,bridges,bundle_digests};
 const contextProviders=options.provider&&!hiddenInstall&&!options[INITIAL_WORKTREE_PROFILE]?[options.provider]:[];
 const context_hooks=compactChanges(root,inherited?null:old,next,changes,bridgeBefore,contextProviders,options.contextHooks);
 if(Object.keys(agents).length)next.agents=agents;
 if(Object.keys(agents).length&&Object.keys(agentSettings).length)next.agent_settings=agentSettings;
 if(ownedWorkflow)next.workflow_runtime='owned-v1';
 const grouping=taskGroupingProof(next,()=>maintenance['source/'+TASK_GROUPING_SOURCE]??null);
 if(grouping)next.task_grouping=grouping;
 next.identity=compositionIdentity(next);
 requireGroupedQueueCompatibility(root,next,groupingFileReader(root,changes));
 changes[PROFILE]=c.json(next);
 if(old?.identity!==next.identity){const stopped=stoppedWorkflow(root);if(stopped)changes[WORKFLOW]=stopped;}
 const expected={};
 for(const rel of Object.keys(changes)){
  if(old?.destinations[rel])expected[rel]=c.hash(c.json(old.destinations[rel].files));
  else if(old?.bundle_digests[rel])expected[rel]=c.hash(c.json({'':old.bundle_digests[rel]}));
  else if(old?.agents?.[rel])expected[rel]=c.hash(c.json({'':old.agents[rel].hash}));
  else if(rel===PROFILE)expected[rel]=profileBefore;
  else if(rel===development.CONFIG)expected[rel]=policyBefore;
  else if(rel===WORKFLOW)expected[rel]=workflowBefore;
  else if(Object.hasOwn(bridgeBefore,rel))expected[rel]=bridgeBefore[rel];
  else expected[rel]=null;
 }
 const delta=Object.entries(changes).filter(([rel,change])=>{
  const expected=change===null?null:typeof change==='string'?c.hash(c.json({'':c.hash(change)})):c.hash(c.json(Object.fromEntries(Object.entries(change).map(([rel,text])=>[rel,c.hash(text)]))));
  return treeHash(root,rel)!==expected;
 }).map(([rel])=>rel);
 return {profile:next,changes,delta,old,expected,context_hooks};
}
function verify(root,source,allowForeign=false,operation){
 if(fs.existsSync(c.safe(root,transactionPaths().journal)))throw Error('Core installation recovery is required before profile verification');
 if(fs.existsSync(c.safe(root,transactionPaths('plugins').journal)))throw Error('Plugin installation recovery is required before profile verification');
 const p=receipt(root,true,allowForeign);verifyOwned(root,p,true,operation);const bundleSource=c.safe(root,INSTALL+'/source');
 verifyHiddenInstall(root,p.hidden_install,Object.keys(p.destinations),Object.keys(p.bridges||{}));
 const composer=operation===INHERITED_ROLLBACK?require(path.join(bundleSource,'lib/composer.js')):c;
 const now=composer.resolveProfile(bundleSource,root,p.flavor,{hiddenInstall:p.hidden_install});
 for(const field of ['source_version','inputs','inventory','facts','recipes','gaps','environment_id','execution_bindings','worktree_environment','plugins','development_policies'])if(c.json(now[field])!==c.json(p[field])){
  throw Object.assign(Error('Profile refresh-required or resolved profile mismatch: node .skill-tree/installation/manager.js --refresh-profile'),{code:'ST_PROFILE_REFRESH_REQUIRED'});
 }
 if(p.identity!==compositionIdentity(p))throw Error('Composition receipt identity mismatch');
 const generated=composer.compose(bundleSource,now,[...new Set(Object.values(p.destinations).map(record=>record.name))],
  {ownedWorkflow:usesSharedWorkflow(p)});
 const providers=c.readJson(bundleSource,'config/providers.json').providers;
 for(const [rel,record] of Object.entries(p.destinations)){
  if(record.flavor!==p.flavor||record.identity!==c.hash(c.json(record.files))||c.json(generated.output_digests[record.name])!==c.json(record.files))throw Error('Package identity/flavor does not match deterministic composition: '+rel);
  if(owners(record).some(id=>{const provider=providers.find(p=>p.id===id);return !provider||rel!==path.posix.join(provider.id==='generic'?'':provider.projectPath,record.name);}))throw Error('Provider ownership disagrees with the scoped destination: '+rel);
 }
 for(const [rel,digest] of Object.entries(p.bundle_digests))if(rel.startsWith(INSTALL+'/source/')&&p.source_digests[rel.slice((INSTALL+'/source/').length)]!==digest)throw Error('Bundle and source recipe identities disagree');
 if(p.agent_settings!==undefined&&(!p.agents||!Object.keys(p.agent_settings).length))throw Error('Role agent settings without owned role agents');
 if(c.json(roleAgentRecords(roleAgents(bundleSource,roleAgentProviders(p),roleAgentSettings(bundleSource,p.agent_settings))))!==c.json(p.agents||{}))
  throw Object.assign(Error('Role agents do not match the bundled generation: node .skill-tree/installation/manager.js --refresh-profile'),{code:'ST_PROFILE_REFRESH_REQUIRED'});
 const grouping=verifyTaskGroupingProof(p,groupingFileReader(root));
 if(!grouping&&operation!==INHERITED_ROLLBACK)requireGroupedQueueCompatibility(root,p);
 return p;
}
function regenerateAgents(root,source,dryRun=false){
 const target=()=>c.safe(root,AGENTS_PATH);
 const existsError=()=>Error('AGENTS.md already exists; regenerate-agents requires an absent path');
 function inspect(){
  if(fs.existsSync(target()))throw existsError();
  if(hasActiveOperation(root))throw Error('Active controller must reach a stopped cleanup/handoff before regenerating AGENTS.md');
  const p=verify(root,source,false,REGENERATE_AGENTS),record=p.bridges?.[AGENTS_PATH];
  if(!isCodexBridge(record))throw Error('No owned Codex bridge is registered for AGENTS.md');
  if(['core','plugins'].some(channel=>fs.existsSync(c.safe(root,transactionPaths(channel).stage))))
   throw Error('Retained installation staging requires explicit recovery before regenerating AGENTS.md');
  const block=renderBridge(c.safe(root,INSTALL+'/source'),p.flavor,p);
  if(c.hash(block)!==record.hash)throw Error('Installed rules no longer match the registered AGENTS.md block; restore the matching instruction file');
  return { block, hash:record.hash };
 }
 if(dryRun){
  const owner=queueRoot(root);
  if([root,owner].some(location=>fs.existsSync(c.safe(location,INSTALL+'/.install-lock')))||fs.existsSync(c.safe(owner,'.skill-tree/.writer-lock')))
   throw Error('Installation or workflow lock exists; reach a cleanup/handoff before regenerating AGENTS.md');
  const {hash}=inspect();
  return {action:'dry-run',changed:[AGENTS_PATH],bridge_sha256:hash};
 }
 receipt(root,true);
 return locked(root,()=>{
  const before=treeHash(root,PROFILE),{block,hash}=inspect();
  const staging=fs.mkdtempSync(c.safe(root,'.skill-tree-agents-recovery-'));
  try{
   const staged=path.join(staging,AGENTS_PATH);
   const content=Buffer.from(block+'\n','utf8');
   const fd=fs.openSync(staged,'wx+');
   try{
    fs.writeFileSync(fd,content);
    if(inspect().hash!==hash||treeHash(root,PROFILE)!==before)throw Error('Ownership receipt changed during AGENTS.md staging');
    const original=fs.fstatSync(fd),actual=Buffer.alloc(content.length);
    if(original.size!==content.length||fs.readSync(fd,actual,0,actual.length,0)!==actual.length||!actual.equals(content))
     throw Error('Staged AGENTS.md bytes changed before publication');
    const current=fs.lstatSync(staged);
    if(!current.isFile()||current.nlink!==1||current.dev!==original.dev||current.ino!==original.ino)
     throw Error('Staged AGENTS.md file identity changed before publication');
    // A link publishes verified bytes only while the destination is absent.
    try{fs.linkSync(staged,target());}catch(error){if(error.code==='EEXIST')throw existsError();throw error;}
   }finally{fs.closeSync(fd);}
  }finally{fs.rmSync(staging,{recursive:true,force:true});}
  verify(root,source);
  return {action:'regenerated',changed:[AGENTS_PATH],bridge_sha256:hash};
 },{recoverPending:false,recoverPluginPending:false});
}
function installScope(source,flavor,selections,options){
 return {source:c.sourceInputs(source),flavor,selections,bridges:options.bridges??[],
  ...(options.hiddenInstall!==undefined?{hidden_install:options.hiddenInstall}:{}),
  ...(options.provider?{context_provider:options.provider,context_hooks:options.contextHooks??'default'}:{}),
  shared_workflow:options.sharedRuntime??'preserve-installed-layout',
  development_policy:options.developmentPolicy??null,recover_pending:options.recoverPending!==false,
  recover_plugins:options.recoverPluginPending!==false,
  ...(Object.hasOwn(options,'agentSettings')?{agent_settings:options.agentSettings??null}:{}),
  ...(options.guardedActivationProof?{guarded_activation_proof:options.guardedActivationProof}:{})};
}

function guardedInstallOperation(root,source,flavor,selections,options){
 const id=options.operationId;
 if(!setupOperationId.test(id)||!options.guardedActivationProof)
  throw Error('Select the exact guarded installation operation');
 const raw=setupProofBytes(root,SETUP_OPERATIONS+'/'+id+'.json',4096);
 if(raw===null)return {receipt:null,journal:null,activated:false};
 if(!Buffer.isBuffer(raw))throw Error('The original guarded installation receipt is unreadable');
 const receipt=JSON.parse(raw);
 if(receipt.schema!==1||receipt.operation_id!==id||receipt.kind!=='install'||
    !['pending','failed','completed'].includes(receipt.status)||
    receipt.request_sha256!==setupRequestDigest('install',installScope(source,flavor,selections,options),receipt.workflow_layout??null))
  throw Error('The installation receipt belongs to another guarded refresh');
 const current=setupObservation(root);
 const sealed=receipt.activation_journal_sha256;
 const verifyJournal=relative=>{
  const rawJournal=setupProofBytes(root,relative);
  if(!Buffer.isBuffer(rawJournal)||c.hash(rawJournal)!==sealed)
   throw Error('The original guarded installation journal changed');
  const journal=JSON.parse(rawJournal);
  if(journal.schema!==1||journal.channel!=='core'||journal.project_root!==root||!Array.isArray(journal.entries)||
     journal.guarded_operation?.id!==id||journal.guarded_operation?.request_sha256!==receipt.request_sha256)
   throw Error('The original guarded installation journal is invalid');
  return journal;
 };
 if(current.plugins_journal_sha256!==null)throw Error('Recover the original plugin installation separately');
 if(sealed&&current.core_journal_sha256===sealed&&receipt.status!=='completed'){
  return {receipt,journal:verifyJournal(transactionPaths().journal),activated:false};
 }
 const activated=Boolean(sealed&&current.core_journal_sha256===null&&current.core_last_sha256===sealed&&
  receipt.before?.core_last_sha256!==sealed);
 if(activated)verifyJournal(transactionPaths().last);
 if(receipt.status==='completed'&&(!activated||c.json(current)!==c.json(receipt.observed)))
  throw Error('The original guarded installation no longer matches its acknowledgement');
 return {receipt,journal:null,activated};
}

function guardedMissingDestination(root,operation,relative,before,after){
 if(!operation.journal)return false;
 const matches=operation.journal.entries.filter(entry=>entry.dest===relative);
 if(matches.length!==1)return false;
 const entry=matches[0];
 const {backups,stage}=transactionPaths();
 if(path.posix.dirname(entry.backup??'')!==backups||path.posix.dirname(entry.staged??'')!==stage)return false;
 const oldBytes=setupProofBytes(root,entry.backup), nextBytes=setupProofBytes(root,entry.staged);
 return Buffer.isBuffer(oldBytes)&&Buffer.isBuffer(nextBytes)&&c.hash(oldBytes)===before&&
  c.hash(nextBytes)===after&&treeHash(root,entry.backup)===entry.old&&treeHash(root,entry.staged)===entry.next;
}

function navigationRefresh(root,profile){
 const relative='.skill-tree/skill-tree.json';
 const raw=setupProofBytes(root,relative);
 if(!Buffer.isBuffer(raw))return undefined;
 const repository=setupProofBytes(root,'.skill-tree/config/repository.json');
 if(repository!==null&&!Buffer.isBuffer(repository))return undefined;
 let manifest;
 try{
  if(Buffer.isBuffer(repository)){
   const configuration=JSON.parse(repository);
   if(!configuration||typeof configuration!=='object'||Array.isArray(configuration)||configuration.role==='source')return undefined;
  }
  manifest=JSON.parse(raw);
 }catch(error){if(error instanceof SyntaxError)return undefined;throw error;}
 if(manifest?.format!=='skill-tree-manifest'||manifest.role!=='target'||!Array.isArray(manifest.catalog))return undefined;
 const catalog=new Map(manifest.catalog.filter(row=>typeof row?.entrypoint==='string').map(row=>[row.entrypoint,row.resources]));
 const stale=Object.entries(profile.destinations).some(([destination,record])=>{
  if(!/^(?:\.[^/]+\/(?:skills|agent\/skills)\/|skills\/)?skill-tree-[a-z0-9-]+$/.test(destination))return false;
  const files=Object.keys(record.files);
  const resources=catalog.get(destination+'/SKILL.md');
  if(!Array.isArray(resources)||resources.length!==files.length)return true;
  const observed=new Set(resources);
  return files.some(file=>!observed.has(destination+'/'+file));
 });
 if(!stale)return undefined;
 return {status:'refresh-required',manifest:relative,cwd:root,
  argv:['python3','-B',INSTALL+'/source/common/scripts/workflow-state.py','manifest','.','--catalog-only','--apply']};
}

function install(root,source,flavor,selections,options={}){
 if(options.dryRun){const result=plan(root,source,flavor,selections,options);return {profile:result.profile,delta:result.delta,context_hooks:result.context_hooks,action:'dry-run'};}
 const setup={
  kind:'install',id:options.operationId,sharedWorkflow:options.sharedRuntime,
  scope:()=>installScope(source,flavor,selections,options),
  requireOriginalRecovery:Boolean(options.guardedActivationProof),
  replay:sharedRuntime=>{
   if(options.verifyActivationReplay)return options.verifyActivationReplay();
   if(options.guardPlan||options.updateDevelopmentPolicy)throw Error('Guarded installation replay requires a fresh operation');
   const candidate=plan(root,source,flavor,selections,{...options,sharedRuntime});
   if(candidate.delta.length)throw Error('The previously verified setup generation changed');
   const profile=verify(root,source);
   return {profile,delta:[],action:'verified no-op current',navigation_refresh:navigationRefresh(root,profile)};
  }
 };
 return locked(root,(session)=>{
  const sharedRuntime=freezeSetupWorkflow(root,session,options.sharedRuntime);
  const planned={...options,sharedRuntime};
  const plugins=options[INITIAL_PLUGIN_GENERATION]?.();
  if(plugins)planned.pluginRoot=plugins.root;
  if(options.updateDevelopmentPolicy)planned.developmentPolicy=options.updateDevelopmentPolicy();
  const result=plan(root,source,flavor,selections,planned);
  for(const [relative,bytes] of Object.entries(plugins?.files??{})){
   result.changes[relative]=bytes;
   result.expected[relative]=null;
   result.delta.push(relative);
  }
  options.guardPlan?.(result);
  transaction(root,result.changes,result.expected,()=>{
   const current=c.resolveProfile(source,root,flavor,{...planned,hiddenInstall:result.profile.hidden_install});
   if(current.environment_id!==result.profile.environment_id)throw Error('Project inputs changed during profile staging; refresh from current inputs');
   options.guardPlan?.(result);
  },'core',session?(journalBytes)=>sealSetupActivation(root,session,journalBytes):options.sealInitialRuntime,
    session&&options.guardedActivationProof?{id:session.id,request_sha256:session.record.request_sha256}:undefined);
  try{verify(root,source);}catch(error){
   if(result.delta.length){try{restoreGeneration(root);}catch(recovery){throw Error('Profile verification failed; preserved generation backups require conflict review: '+error.message+'; '+recovery.message);}}
   throw error;
  }
  return {profile:result.profile,delta:result.delta,context_hooks:result.context_hooks,action:result.delta.length?'installed':'verified no-op current',
   navigation_refresh:navigationRefresh(root,result.profile)};
 },{recoverPending:options.recoverPending,recoverPluginPending:options.recoverPluginPending,
    beforeRecovery:options.beforeActivationRecovery,initialProfile:Object.hasOwn(options,INITIAL_WORKTREE_PROFILE),
    setup:Object.hasOwn(options,INITIAL_WORKTREE_PROFILE)?undefined:setup});
}
function uninstall(root,selections,options={}){
 function action(){const p=receipt(root,true);verifyOwned(root,p,true,undefined,false);if(hasActiveOperation(root))throw Error('Active controller must stop before uninstall');const next=JSON.parse(c.json(p)),changes={},expected={};
  for(const item of selections){const record=p.destinations[item.rel];if(!record||!owners(record).includes(item.provider))throw Error('Unowned uninstall destination for the selected provider: '+item.rel);
   const remaining=owners(next.destinations[item.rel]).filter(provider=>provider!==item.provider);
   if(remaining.length){next.destinations[item.rel].providers=remaining;next.destinations[item.rel].provider=remaining[0];}
   else{changes[item.rel]=null;expected[item.rel]=c.hash(c.json(record.files));delete next.destinations[item.rel];}
  }
  const context_hooks=compactChanges(root,p,next,changes,expected);
  const agentProviders=new Set(Object.values(next.destinations).flatMap(owners));
  for(const [rel,record] of Object.entries(p.agents||{}))if(!agentProviders.has(record.provider)){
   changes[rel]=null;expected[rel]=treeHash(root,rel);delete next.agents[rel];
  }
  if(next.agents&&!Object.keys(next.agents).length)delete next.agents;
  if(!next.agents)delete next.agent_settings;
  if(options.withInit){const active=new Set(Object.values(next.destinations).flatMap(owners));
   for(const [rel,record] of Object.entries(p.bridges||{})){
    const remaining=(record.providers||[]).filter(provider=>active.has(provider));
    if(remaining.length){next.bridges[rel].providers=remaining;continue;}
    const current=c.read(root,rel),block=bridgeBlock(current);changes[rel]=current.replace(block,'');expected[rel]=treeHash(root,rel);delete next.bridges[rel];
   }
  }
  delete next.task_grouping;
  const grouping=taskGroupingProof(next,()=>groupingFileReader(root)(TASK_GROUPING_BUNDLE));
  if(grouping)next.task_grouping=grouping;
  requireGroupedQueueCompatibility(root,next,groupingFileReader(root,changes));
  next.identity=compositionIdentity(next);const stopped=stoppedWorkflow(root);if(stopped){changes[WORKFLOW]=stopped;expected[WORKFLOW]=treeHash(root,WORKFLOW);}
  changes[PROFILE]=c.json(next);expected[PROFILE]=treeHash(root,PROFILE);if(!options.dryRun)transaction(root,changes,expected);return {action:options.dryRun?'dry-run uninstall':'removed',profile:next,context_hooks,delta:Object.keys(changes)};
 }
 return options.dryRun?action():locked(root,action,{recoverPluginPending:options.recoverPluginPending});
}
function refresh(root,source,dryRun=false){const p=receipt(root,true);return install(root,source,p.flavor,Object.entries(p.destinations).map(([rel,d])=>({rel,provider:d.provider,name:d.name})),{dryRun,bridges:Object.keys(p.bridges||{}),recoverPluginPending:false});}

function worktreeProfileScope(profile){
 return Object.fromEntries(Object.entries(profile.destinations)
  .map(([relative,row])=>[relative,{name:row.name,providers:[...owners(row)].sort()}]));
}
function inheritedProfileConflict(prior, expected){
 const map=value=>value!==null&&typeof value==='object'&&!Array.isArray(value);
 if(!map(prior)||prior.format!=='skill-tree-profile'||prior.schema!==1||!map(prior.destinations)||!map(prior.bundle_digests))
  return 'Inherited profile is not a supported ownership receipt';
 for(const [relative,record] of Object.entries(prior.destinations)){
  if(!map(record)||!Object.hasOwn(expected,relative)||record.name!==expected[relative].name||
     !owners(record).every(provider=>expected[relative].providers.includes(provider)))
   return 'Inherited profile contains an unselected provider destination: '+relative;
 }
 for(const relative of Object.keys(prior.bundle_digests)){
  if(relative!==INSTALL+'/manager.js'&&relative!==INSTALL+'/package.json'&&!relative.startsWith(INSTALL+'/source/'))
   return 'Inherited profile contains an unsupported maintenance path: '+relative;
 }
 return null;
}
function inheritedProfilePreflight(root, request){
 const canonical=c.read(root,PROFILE);
 if(canonical===null||c.hash(canonical)!==request.source_profile_sha256)
  throw Error('Restore the verified canonical profile before the base profile preflight');
 return {conflict:inheritedProfileConflict(request.profile,worktreeProfileScope(receipt(root,true)))};
}
function inheritedWorktreeProfile(target, expected, git, baseline) {
 const prior=receipt(target,true,true);
 if(prior.project_root===target)throw Error('The initial tracked foreign profile changed');
 const conflict=inheritedProfileConflict(prior,expected);
 if(conflict)throw Error(conflict);
 const bridges=Object.keys(prior.bridges||{});
 const agentFiles=Object.keys(prior.agents||{});
 const relatives=new Set([PROFILE,...bridges,...agentFiles]);
 for(const [relative,record] of Object.entries(prior.destinations))
  for(const name of Object.keys(record.files))relatives.add(relative+'/'+name);
 for(const relative of Object.keys(prior.bundle_digests))relatives.add(relative);
 const entries = raw => new Map(raw.split('\0').filter(Boolean).map(row=>{
  const separator=row.indexOf('\t');
  return [row.slice(separator+1),row.slice(0,separator)];
 }));
 const roots=[PROFILE,...Object.keys(prior.destinations),INSTALL+'/manager.js',
             INSTALL+'/package.json',INSTALL+'/source',...bridges,...agentFiles];
 const tree=entries(git(target,'ls-tree','-r','-z',baseline,'--',...roots));
 const index=entries(git(target,'ls-files','--stage','-z','--',...roots));
 const algorithm=git(target,'rev-parse','--show-object-format');
 for(const relative of relatives){
  const raw=setupProofBytes(target,relative,Infinity),entry=tree.get(relative);
  if(!Buffer.isBuffer(raw)||!entry||!/^100(?:644|755) blob [0-9a-f]+$/.test(entry))
   throw Error('Inherited worktree profile requires an exact tracked file: '+relative);
  const [mode,,oid]=entry.split(' ');
  const actualMode=fs.lstatSync(c.safe(target,relative)).mode & 0o100 ? '100755' : '100644';
  const actualOid=createHash(algorithm).update('blob '+raw.length+'\0').update(raw).digest('hex');
  if(index.get(relative)!==mode+' '+oid+' 0'||actualMode!==mode||actualOid!==oid)
   throw Error('Inherited worktree profile differs from the original tracked files: '+relative);
 }
 // A new linked checkout omits ignored settings. Verify a fully installer-created hook by reconstruction without writing it.
 verifyOwned(target,prior,true,{[REBIND_SETTINGS]:[]});
 return prior;
}

const INHERITED_ROLLBACK=Symbol('inactive-tracked-generation');
function legacyWorktreeOptions(target,proof){
 const git=(root,...args)=>require('node:child_process').execFileSync('git',
   ['--no-replace-objects','--no-optional-locks','--literal-pathspecs','-C',root,'-c','core.fsmonitor=false',...args],
   {encoding:'utf8',timeout:15000,maxBuffer:16*1024*1024,env:{...process.env,GIT_NO_LAZY_FETCH:'1',GIT_ALLOW_PROTOCOL:''}}).trimEnd();
 const fail=()=>{throw Error('Legacy profile requires the exact tracked worktree and paused canonical reservation');};
 function binding(){
  const root=queueRoot(target);
  if(!proof||target===root||proof.root!==root||fs.realpathSync(root)!==root||fs.realpathSync(target)!==target)fail();
  const common=git(root,'rev-parse','--path-format=absolute','--git-common-dir');
  if(common!==git(target,'rev-parse','--path-format=absolute','--git-common-dir')||
     git(target,'rev-parse','--show-toplevel')!==target||git(target,'rev-parse','HEAD')!==proof.head)fail();
  const locator=c.readJson(common,'skill-tree-runtime.json');
  const raw=c.read(root,WORKFLOW),id=proof.run_id;
  if(!raw||c.hash(raw)!==proof.state_sha256||locator.queue_id!==proof.queue_id||
     locator.worktrees?.[id]!==target||Object.values(locator.worktrees).filter(p=>p===target).length!==1)fail();
  const state=workflowState(target),reg=state.run_registry,run=reg?.runs[id],ws=run?.workspace;
  if(!run||reg.queue_id!==proof.queue_id||run.phase!=='blocked'||!run.stop_reason||run.current_task_id||
     run.maintenance||(Object.hasOwn(run,'workspace_state')&&run.workspace_state!=='ready')||run.initial_profile?.status==='pending'||ws?.cleanup_owner||
     ws?.worktree_id!==id||ws.repo_id!==c.hash(git(root,'rev-list','--max-parents=0','HEAD'))||
     git(target,'symbolic-ref','HEAD')!=='refs/heads/'+ws.branch||Object.keys(state.task_progress).length||
     Object.keys(reg.resources||{}).length||(updatePermit?!updateAuthorized(target):hasActiveOperation(root)))fail();
  const claims=Object.entries(reg.claims||{});
  if(!claims.length||!claims.every(([tid,owner])=>owner===id&&run.admitted_task_ids.includes(tid)))fail();
  const linked=git(root,'worktree','list','--porcelain','-z').split('\0\0').map(row=>row.split('\0'));
  const rows=linked.filter(row=>row[0]==='worktree '+target);
  const registration=git(target,'rev-parse','--absolute-git-dir');
  if(linked[0][0]!=='worktree '+root||rows.length!==1||!rows[0].includes('branch refs/heads/'+ws.branch)||
     rows[0].some(field=>/^(locked|prunable)/.test(field))||path.dirname(registration)!==path.join(common,'worktrees')||
     fs.existsSync(path.join(registration,'skill-tree-owner.json')))fail();
  const snapshot=c.readJson(target,WORKFLOW);
  if(snapshot?.run_registry?.queue_id!==reg.queue_id||c.json(snapshot.run_registry.runs[id])!==c.json(run)||
     c.json(snapshot.run_registry.claims)!==c.json(reg.claims)||Object.keys(snapshot.task_progress).length)fail();
  return root;
 }
 function original(){
  const root=binding(),canonical=receipt(root,true);
  verifyOwned(root,canonical);
  const prior=inheritedWorktreeProfile(target,worktreeProfileScope(canonical),git,proof.head);
  if(prior.flavor!==canonical.flavor||!path.isAbsolute(prior.project_root)||
     path.normalize(prior.project_root)!==prior.project_root||fs.lstatSync(prior.project_root,{throwIfNoEntry:false})||
     c.hash(c.read(target,PROFILE))!==proof.profile_sha256||usesSharedWorkflow(prior)||
     Object.keys(prior.bridges||{}).some(name=>!canonical.bridges?.[name]))fail();
  // Check all resolved inputs and outputs with the original tracked composer. No temporary profile rewrite.
  return verify(target,c.safe(target,INSTALL+'/source'),true,INHERITED_ROLLBACK);
 }
 return {sharedRuntime:false,[INITIAL_TRACKED_PROFILE]:original,legacyProfile:original,legacyBinding:binding};
}

function sealInitialWorktreeRuntime(root, registration, owner, journalBytes) {
 const {last,backups}=transactionPaths();
 if([last,backups].some(relative=>fs.existsSync(c.safe(root,relative))))
  throw Error('Retained installation data changed before initial worktree activation');
 const files={[last]:c.hash(journalBytes)};
 for(const entry of JSON.parse(journalBytes).entries){
  const pluginChange=isInitialPluginFile(entry.dest);
  const before=filesAt(root,entry.dest,pluginChange);
  if((before===null?null:c.hash(c.json(before)))!==entry.old)
   throw Error('Initial worktree backup bytes changed before journal activation');
  for(const [relative,checksum] of Object.entries(before||{}))
   files[relative?entry.backup+'/'+relative:entry.backup]=checksum;
  if(entry.old===null && pluginChange){
   const installed=filesAt(root,entry.staged,true);
   if(!installed || c.hash(c.json(installed))!==entry.next)
    throw Error('Initial worktree plugin bytes changed before journal activation');
   for(const [relative,checksum] of Object.entries(installed))
    files[relative?entry.dest+'/'+relative:entry.dest]=checksum;
  }
 }
 const relative='skill-tree-initial-runtime.json';
 const contents=c.json({owner,files});
 const current=setupProofBytes(registration,relative);
 if(Buffer.isBuffer(current)&&current.equals(Buffer.from(contents)))return c.hash(contents);
 if(current!==null)throw Error('The original initial worktree runtime receipt changed');
 const staged=c.safe(registration,'.skill-tree-initial-runtime-'+randomUUID()+'.tmp');
 try{
  fs.writeFileSync(staged,contents,{flag:'wx',mode:0o600});
  fs.linkSync(staged,c.safe(registration,relative));
 }finally{fs.rmSync(staged,{force:true});}
 return c.hash(contents);
}

function isInitialPluginFile(relative) {
 return relative===PLUGIN_REGISTRY || relative.startsWith(PLUGIN_PACKAGES+'/');
}

function initialPluginGeneration(root,target) {
 const plugins=require('./plugin-registry.js');
 const {REGISTRY,PACKAGES}=plugins;
 if(!fs.existsSync(c.safe(root,REGISTRY)) || fs.existsSync(c.safe(target,REGISTRY)))return null;
 const directory=c.safe(target,PACKAGES);
 if(fs.existsSync(directory) && fs.readdirSync(directory).length)
  throw Error('Unowned plugin packages conflict with the configured plugin generation in the exact worktree');
 const generation=plugins.verifyInstalled(root);
 const files={};
 for(const item of Object.values(generation.packages)){
  const resources={};
  for(const [relative,checksum] of Object.entries(item.files)){
   const bytes=fs.readFileSync(c.safe(root,item.destination+'/'+relative));
   if(c.hash(bytes)!==checksum)throw Error('The canonical plugin package changed while staging: '+item.id);
   resources[relative]=bytes;
  }
  files[item.destination]=resources;
 }
 files[REGISTRY]=fs.readFileSync(c.safe(root,REGISTRY));
 return {root,files};
}

function initialWorktreeProfile(root, request, mode) {
 if (!['install','verify','replay'].includes(mode) || typeof request.worktree !== 'string' || !path.isAbsolute(request.worktree)) {
  throw Error('Select the exact run worktree profile action');
 }
 const target = fs.realpathSync(request.worktree);
 const source = c.safe(root,INSTALL+'/source');
 const {spawnSync} = require('node:child_process');
 const gitEnvironment={...process.env,GIT_NO_LAZY_FETCH:'1',GIT_ALLOW_PROTOCOL:''};
 function readGit(checkout,args,input) {
  // Every operation here is a read. check-ignore does not accept literal pathspec magic.
  const ignore = args[0] === 'check-ignore';
  const command = ['--no-replace-objects','--no-optional-locks',...(ignore ? [] : ['--literal-pathspecs']),
   '-C',checkout,'-c','core.fsmonitor=false',...args];
  const action = args[0]==='rev-parse' && args[1]==='--git-common-dir' ? 'rev-parse --git-common-dir' : args[0];
  for (let attempt=0; attempt<2; attempt++) {
   const result = spawnSync('git',command,{encoding:'utf8',input,timeout:5000,env:gitEnvironment});
   if (result.error?.code==='ETIMEDOUT') {
    if (!attempt) continue;
    throw Error('Initial worktree Git '+action+' timed out after two 5-second attempts');
   }
   if (result.error || (result.status!==0 && !(ignore && result.status===1)))
    throw Error('Initial worktree Git '+action+' failed ('+(result.error?.code || result.signal || result.status)+')');
   return result.stdout;
  }
 }
 const git = (checkout,...args) => readGit(checkout,args).trim();
 const same = (left,right) => c.json(left) === c.json(right);
 function verifyIgnoredPluginFiles(files) {
  if(!files.length)return;
  const output = readGit(target,['check-ignore','--stdin','-z'],files.join('\0')+'\0');
  const ignored=new Set(output.split('\0'));
  const visible=files.find(relative=>!ignored.has(relative));
  if(visible)throw Error('Initial worktree setup requires a Git-ignored plugin path: '+visible);
 }
 let requireIsolation = mode === 'verify' &&
  (request.require_isolation === true || request.expected_runtime_receipt_sha256 !== undefined);
 function verifyReservation() {
  const state = c.read(root,WORKFLOW);
  const stateChanged = state === null || c.hash(state) !== request.state_sha256;
  if (state === null || target !== request.worktree || target === root || (stateChanged && !request.reservation)) {
   throw Error('The original profile handoff or exact checkout changed');
  }
  const checkpoint = JSON.parse(state);
  const registry = checkpoint.run_registry;
  const run = registry?.runs?.[request.run_id];
  const hold = run?.initial_profile;
  const expectedStatus = mode === 'replay' ? 'admitted' : 'pending';
  if (registry?.queue_id !== request.queue_id || run?.workspace_state !== 'ready' || hold?.status !== expectedStatus ||
      (mode !== 'replay' && (run.phase !== 'refresh-profile' || run.stop_reason !== 'Initial worktree profile requires verified admission')) ||
      hold.worktree_path_sha256 !== c.hash(target) ||
      !same(Object.keys(registry.claims).filter(id=>registry.claims[id]===run.id).sort(),hold.claimed_task_ids)) {
   throw Error('The reserved run, initial profile hold or original claims changed');
  }
  const common = path.resolve(root,git(root,'rev-parse','--git-common-dir'));
  const locator = fs.readFileSync(path.join(common,'skill-tree-runtime.json'));
  const local = JSON.parse(locator);
  const registration = git(target,'rev-parse','--absolute-git-dir');
  const locatorChanged = c.hash(locator) !== request.locator_sha256;
  if ((locatorChanged && !request.reservation) || local.queue_id !== request.queue_id ||
      local.canonical_root !== root || local.worktrees?.[run.id] !== target ||
      git(target,'rev-parse','--show-toplevel') !== target ||
      registration !== path.join(common,'worktrees',request.registration) ||
      git(target,'symbolic-ref','--short','HEAD') !== run.workspace.branch ||
      git(target,'rev-parse','--verify','HEAD') !== run.workspace.base_commit ||
      !same(run.workspace.cleanup_owner??null,request.owner)) {
   throw Error('The checkout or Git registration no longer matches the exact recorded worktree');
  }
  if (request.reservation) {
   const {worktrees,pending_worktrees={},unverified_worktrees=[],...location} = local;
   const map = value => value !== null && typeof value === 'object' && !Array.isArray(value);
   if (checkpoint.format !== 'skill-tree-future' || checkpoint.schema !== 3 || registry.schema !== 1 ||
       !map(registry.resources) || !map(worktrees) || !map(pending_worktrees) || !Array.isArray(unverified_worktrees) ||
       new Set(unverified_worktrees).size !== unverified_worktrees.length ||
       unverified_worktrees.some(id=>typeof id !== 'string' || !Object.hasOwn(worktrees,id)) ||
       Object.entries(pending_worktrees).some(([id,p])=>!/^WR-[a-f0-9-]{36}$/.test(id) || typeof p !== 'string' || !path.isAbsolute(p)))
    throw Error('Unsupported worktree reservation or machine-local run locator');
   const resources = Object.fromEntries(Object.entries(registry.resources).filter(([,row])=>row?.run_id===run.id));
   if (!same(request.reservation, {run,resources,locator:location,pending:pending_worktrees[run.id]??null,
                                  unverified:unverified_worktrees.includes(run.id)}))
    throw Error('The original run reservation or selected worktree locator changed');
  }
  if (mode !== 'replay') {
   // Only an isolated initial installation seals this file. Its presence can
   // require a stricter placement check on retry, without adopting its bytes.
   if (request.owner && fs.existsSync(c.safe(registration,'skill-tree-initial-runtime.json')))
    requireIsolation = true;
   if ((requireIsolation || (request.reservation && (stateChanged || locatorChanged))) &&
       !isolatedDestination(common,local))
    throw Error('The reserved profile destination now overlaps another checkout');
  }
  if (request.owner) {
   const owner = c.readJson(registration,'skill-tree-owner.json');
   if (!same(owner,request.owner)) throw Error('Restore the original worktree ownership record');
  }
  const profile = c.read(root,PROFILE);
  if (profile === null || c.hash(profile) !== hold.source_profile_sha256 || c.hash(profile) !== request.source_profile_sha256) {
   throw Error('Restore the original verified canonical profile before worktree setup');
  }
  const verified = verify(root,source);
  if (mode !== 'replay' && (verified.identity !== run.admission.identity || verified.flavor !== run.admission.flavor)) {
   throw Error('The canonical installation differs from the original run admission');
  }
  return {profile:verified,baseline:run.workspace.base_commit,registration};
 }
 const {profile:original,baseline,registration} = verifyReservation();
 function isolatedDestination(common=path.resolve(root,git(root,'rev-parse','--git-common-dir')),
                              locator=c.readJson(common,'skill-tree-runtime.json')) {
  const native = git(root,'worktree','list','--porcelain','-z').split('\0')
   .filter(field=>field.startsWith('worktree ')).map(field=>field.slice('worktree '.length));
  const peers = native.filter(checkout=>checkout!==root&&checkout!==target);
  for (const locations of [locator.worktrees,locator.pending_worktrees||{}]) {
   peers.push(...Object.entries(locations).filter(([id])=>id!==request.run_id).map(([,checkout])=>checkout));
  }
  function contains(parent, child) {
   // Fold path spellings conservatively because a worktree may use a
   // case-insensitive filesystem even when the checkout paths are distinct strings.
   const comparable = value => value.normalize('NFD').toLowerCase();
   const relative = path.relative(comparable(parent),comparable(child));
   return relative!=='..'&&!relative.startsWith('..'+path.sep)&&!path.isAbsolute(relative);
  }
  const ownedArea = path.join(common,'skill-tree-worktrees');
  if (!native.includes(target) || contains(target,root)) return false;
  if (contains(common,target)) {
   if (!contains(ownedArea,target)||contains(target,ownedArea))return false;
  } else if (contains(root,target)) {
   return false;
  }
  return peers.every(checkout=>{
   if(typeof checkout!=='string'||!path.isAbsolute(checkout))return false;
   const actual = fs.existsSync(checkout)?fs.realpathSync(checkout):checkout;
   return !contains(actual,target)&&!contains(target,actual);
  });
 }
 const scope = worktreeProfileScope;
 const expected = scope(original);
 const validate = candidate => {
  if (candidate.flavor !== original.flavor || !same(candidate.bundle_digests,original.bundle_digests) ||
      !same(candidate.hidden_install,original.hidden_install) || !same(scope(candidate),expected) || usesSharedWorkflow(candidate)!==usesSharedWorkflow(original))
   throw Error('Worktree profile requires the original owned flavor, source generation, runtime layout and provider destinations');
  if (!same(candidate.agents,original.agents) || !same(candidate.agent_settings,original.agent_settings)) {
   throw Error('Worktree profile requires the original owned role agent generation');
  }
  if (!same(candidate.plugins,original.plugins)) {
   throw Error('Restore the original configured plugin generation in the exact worktree through the owned plugin setup path');
  }
 };
 const current = mode === 'install' ? receipt(target,false,true) : null;
 let sealedRuntime;
 if (mode === 'install' && (!current || current.project_root !== target)) {
  const selections = Object.entries(expected).flatMap(([rel,row])=>row.providers.map(provider=>({rel,provider,name:row.name})));
  const isolated = isolatedDestination();
  requireIsolation = isolated;
  if (current && !isolated) throw Error('A tracked foreign profile requires an isolated initial worktree');
  const {stage,backups,last}=transactionPaths();
  if ([stage,backups,last].some(relative=>fs.existsSync(c.safe(target,relative))))
   throw Error('Retained installation data conflicts with initial worktree profile admission');
  const tracked = current ? {
   [INITIAL_TRACKED_PROFILE]() {
    return inheritedWorktreeProfile(target,expected,git,baseline);
   }
  } : {};
  install(target,source,original.flavor,selections,{...tracked,[INITIAL_WORKTREE_PROFILE]:isolated,recoverPending:false,
   recoverPluginPending:false,sharedRuntime:usesSharedWorkflow(original),hiddenInstall:original.hidden_install,
   // The worktree carries the recorded standing role choices of the original checkout.
   agentSettings:original.agent_settings??{},
   sealInitialRuntime:request.runtime_receipt&&request.owner&&isolated
    ? journal=>{sealedRuntime=sealInitialWorktreeRuntime(target,registration,request.owner,journal);}
    : undefined,
   [INITIAL_PLUGIN_GENERATION](){
    verifyReservation();
    return initialPluginGeneration(root,target);
   },
   guardPlan(planned){
    verifyReservation();
    if (current) inheritedWorktreeProfile(target,expected,git,baseline);
    const pluginPaths=Object.entries(planned.changes).filter(([relative])=>isInitialPluginFile(relative))
     .flatMap(([relative,change])=>Buffer.isBuffer(change)?[relative]:Object.keys(change).map(file=>relative+'/'+file));
    verifyIgnoredPluginFiles(pluginPaths);
    validate(planned.profile);
    if (Object.keys(planned.changes).some(relative=>!relative.startsWith(INSTALL+'/') && !Object.hasOwn(expected,relative)
        && !Object.hasOwn(original.agents||{},relative) && !Object.hasOwn(current?.agents||{},relative))) {
     throw Error('Initial profile setup cannot change product files, bridges or workflow metadata');
    }
   }});
 }
 const candidate = verify(target,source);
 validate(candidate);
 const response = {profile_sha256:c.hash(c.read(target,PROFILE)),
  admission:{identity:candidate.identity,environment_id:candidate.environment_id,flavor:candidate.flavor}};
 const expectedRuntime=sealedRuntime??request.expected_runtime_receipt_sha256;
 if(expectedRuntime!==undefined){
  const runtime=setupProofBytes(registration,'skill-tree-initial-runtime.json');
  if(!Buffer.isBuffer(runtime)||c.hash(runtime)!==expectedRuntime)
   throw Error('The sealed initial worktree runtime receipt changed or is unavailable');
  response.runtime_receipt_sha256=expectedRuntime;
 }
 verifyReservation();
 if (mode === 'install' && request.report_isolation === true) response.isolated_install = requireIsolation;
 return response;
}

function packageMetadataAtDelivery(root, request){
 const {execFileSync}=require('node:child_process');
 function git(...args){
  return execFileSync('git',['--no-replace-objects','--no-optional-locks','--literal-pathspecs',
   '-C',root,'-c','core.fsmonitor=false',...args],{
   encoding:'buffer',stdio:['ignore','pipe','ignore'],timeout:5000,
   env:{...process.env,GIT_NO_LAZY_FETCH:'1'}
  });
 }
 const {target_ref:ref,target_head:head,previous_local_head:previous}=request;
 const commit=/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;
 if(!commit.test(head)||!commit.test(previous)||head===previous||
    git('symbolic-ref','--quiet','--no-recurse','HEAD').toString().trim()!==ref||
    git('rev-parse','--verify','HEAD').toString().trim()!==head)
  throw Error('Profile maintenance requires the exact synchronized target and original local commit');
 git('merge-base','--is-ancestor',previous,head);
 const entry=revision=>git('ls-tree',revision,'--','package.json').toString().trim();
 const newEntry=entry(head),oldEntry=entry(previous),staged=git('ls-files','--stage','--','package.json').toString().trim();
 const fileEntry=/^(100(?:644|755)) blob ([0-9a-f]{40}|[0-9a-f]{64})\tpackage\.json$/;
 const current=fileEntry.exec(newEntry),before=fileEntry.exec(oldEntry);
 if(!current||!before||current[1]!==before[1]||staged!==current[1]+' '+current[2]+' 0\tpackage.json')
  throw Error('Compatibility requires a regular, unstaged package.json with the original mode');
 const original=git('cat-file','blob',before[2]),synchronized=git('cat-file','blob',current[2]);
 const packagePath=c.safe(root,'package.json');
 const fd=fs.openSync(packagePath,fs.constants.O_RDONLY|fs.constants.O_NOFOLLOW|fs.constants.O_NONBLOCK);
 try{
  const stat=fs.fstatSync(fd);
  if(!stat.isFile()||Boolean(stat.mode&0o100)!==(current[1]==='100755')||!fs.readFileSync(fd).equals(synchronized))
   throw Error('Compatibility requires the exact committed package.json bytes and mode');
 }finally{fs.closeSync(fd);}
 return comparePackageMetadata(original,synchronized);
}

function comparePackageMetadata(original,synchronized){
 const decode=value=>JSON.parse(value.toString('utf8').replace(/^\uFEFF/,''));
 const oldPackage=decode(original),newPackage=decode(synchronized);
 if(!oldPackage||typeof oldPackage!=='object'||Array.isArray(oldPackage)||
    !newPackage||typeof newPackage!=='object'||Array.isArray(newPackage))
  throw Error('Compatibility requires complete package metadata objects');
 const metadata=new Set(['description','keywords']);
 const fields=[...new Set([...Object.keys(oldPackage),...Object.keys(newPackage)])]
  .sort().filter(key=>c.json(oldPackage[key])!==c.json(newPackage[key]));
 if(!fields.length||fields.some(field=>!metadata.has(field)))
  throw Error('The package change includes material or unexplained inputs');
 return {before:c.hash(original),after:c.hash(synchronized),fields};
}

function requireUnaffectedProfileRuns(root){
 const state=workflowState(root);
 const runs=state?.run_registry ? Object.values(state.run_registry.runs) : [state?.active_run];
 if(runs.some(unfinishedRun)||hasActiveOperation(root))
  throw Error('Unfinished canonical work requires the explicit profile recovery path');
}

function compatibleProfilePlan(root, profileSha, input, result, inputName='package.json'){
 const {old,profile:after}=result;
 const oldSha=c.hash(fs.readFileSync(c.safe(root,PROFILE)));
 if(oldSha!==profileSha||old.inputs[inputName]!==input.before||after.inputs[inputName]!==input.after)
  throw Error('The owned profile inputs differ from the exact original and current Git bytes');
 const inputs={...after.inputs,[inputName]:input.before};
 if(c.json(inputs)!==c.json(old.inputs))
  throw Error('Discovered profile inputs include material or unknown changes');
 const comparison=profile=>{
  const {inputs,environment_id,identity,destinations,...stable}=profile;
  const owners=Object.fromEntries(Object.entries(destinations).map(([relative,record])=>{
   const {files,identity,...ownership}=record;
   return [relative,ownership];
  }));
  return {...stable,destinations:owners};
 };
 if(c.json(comparison(old))!==c.json(comparison(after)))
  throw Error('Resolved profile facts, policy, source, bindings, or recipes changed');
 const identity=(profile,profile_sha256)=>({profile_sha256,identity:profile.identity,environment_id:profile.environment_id});
 return {before:identity(old,oldSha),after:identity(after,c.hash(result.changes[PROFILE])),
  input:inputName,changed_fields:input.fields};
}

function deliveryProfilePlan(root,request,result){
 return compatibleProfilePlan(root,request.profile_sha256,packageMetadataAtDelivery(root,request),result);
}

function verifyCompatibleWorktree(root,request){
 const {execFileSync}=require('node:child_process');
 const git=(directory,...args)=>execFileSync('git',
  ['--no-replace-objects','--no-optional-locks','--literal-pathspecs','-C',directory,'-c','core.fsmonitor=false',...args],
  {encoding:'buffer',stdio:['ignore','pipe','ignore'],timeout:5000,
   env:{...process.env,GIT_NO_LAZY_FETCH:'1',GIT_ALLOW_PROTOCOL:''}});
 const query=(directory,...args)=>git(directory,...args).toString().trim();
 const worktree=fs.realpathSync(request.worktree);
 const checkpoint=setupProofBytes(root,WORKFLOW);
 if(!Buffer.isBuffer(checkpoint)||c.hash(checkpoint)!==request.state_sha256||c.hash(worktree)!==request.worktree_path_sha256||
    worktree!==request.worktree||worktree===root||queueRoot(worktree)!==root)
  throw Error('The original compatible readmission checkpoint or worktree changed');
 const state=JSON.parse(checkpoint);
 const registry=state.run_registry;
 const run=registry?.runs?.[request.run_id];
 const worker=setupProofBytes(root,'.skill-tree/history/worker-handoffs/'+request.run_id.toLowerCase()+'.json');
 if((Buffer.isBuffer(worker)?c.hash(worker):worker)!==request.worker_sha256)
  throw Error('The original worktree worker handoff changed before compatible activation');
 const common=path.resolve(root,query(root,'rev-parse','--git-common-dir'));
 const locator=setupProofBytes(common,'skill-tree-runtime.json');
 const local=Buffer.isBuffer(locator)?JSON.parse(locator):null;
 const registration=query(worktree,'rev-parse','--absolute-git-dir');
 if(registry?.queue_id!==request.queue_id||run?.workspace_state!=='ready'||
    !Buffer.isBuffer(locator)||c.hash(locator)!==request.locator_sha256||local.queue_id!==request.queue_id||
    local.worktrees?.[run.id]!==worktree||registration!==path.join(common,'worktrees',request.registration)||
    query(worktree,'rev-parse','--show-toplevel')!==worktree||
    query(worktree,'symbolic-ref','--short','HEAD')!==run.workspace.branch||
    query(worktree,'rev-parse','--verify','HEAD')!==request.head||
    c.json(run.workspace.cleanup_owner)!==c.json(request.owner)||
    c.json(c.readJson(registration,'skill-tree-owner.json'))!==c.json(request.owner))
  throw Error('The admitted worktree Git registration or original owner changed');
 const playwright=request.kind==='playwright-discovery';
 const inputName=playwright?'playwright.config.ts':'package.json';
 if(playwright){
  const queue=setupProofBytes(root,'.skill-tree/documents/future.md');
  const progress=state.task_progress?.[run.current_task_id];
  if(run.phase!=='refresh-profile'||run.admission?.flavor!=='web'||progress?.run_id!==run.id||
     !['implementing','awaiting-validation'].includes(progress.stage)||
     (request.queue_sha256!==undefined&&(!Buffer.isBuffer(queue)||c.hash(queue)!==request.queue_sha256))||
     (request.task_id!==undefined&&request.task_id!==run.current_task_id))
   throw Error('Select the exact stopped Web task and queue for Playwright discovery refresh');
 }
 let admittedBytes;
 let admitted;
 if(request.before_admission!==undefined){
  if(!playwright||typeof request.before_admission!=='string'||!/^OP-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(request.before_admission))
   throw Error('Select the exact original Playwright admission');
  const matches=(run.compatible_profile_readmissions||[]).filter(row=>row.kind==='playwright-discovery'&&row.operation_id===request.before_admission);
  admitted=matches.length===1?matches[0]:null;
  const relative='.skill-tree/artifacts/profile-readmissions/'+run.id.toLowerCase()+'/'+request.before_admission.toLowerCase()+'.json';
  if(!admitted||admitted.before_revision!==request.before_revision||admitted.plan?.after?.identity!==run.admission.identity||
     admitted.plan.after.profile_sha256!==request.profile_sha256||!admitted.approval?.owner_instruction||
     !/^[a-f0-9]{64}$/.test(admitted.approval.expected_preview_sha256))
   throw Error('The previous Playwright admission or evidence identity changed');
  if(Object.hasOwn(admitted,'input_evidence')){
   if(admitted.input_evidence?.path!==relative)throw Error('The previous Playwright evidence identity changed');
   const carrier=setupProofBytes(root,relative,24*1024*1024);
   if(!Buffer.isBuffer(carrier)||c.hash(carrier)!==admitted.input_evidence.sha256)
    throw Error('The previous Playwright byte evidence is unavailable or changed');
   const data=JSON.parse(carrier.toString('utf8'));
   if(data.schema!==1||data.run_id!==run.id||data.operation_id!==admitted.operation_id||data.input!==inputName||typeof data.base64!=='string')
    throw Error('The previous Playwright byte evidence belongs to another operation');
   admittedBytes=Buffer.from(data.base64,'base64');
   if(admittedBytes.toString('base64')!==data.base64||c.hash(admittedBytes)!==admitted.plan.playwright_input.after)
    throw Error('The retained bytes differ from the previously admitted Playwright input');
  }
 }
 const baseline=state.task_progress?.[run.current_task_id]?.task_git_baseline?.head;
 if(!admitted&&![request.head,baseline,run.workspace.base_commit].includes(request.before_revision))
  throw Error('Select an exact retained discovery input baseline');
 git(worktree,'merge-base','--is-ancestor',request.before_revision,request.head);
 const [beforeEntry,beforePath]=query(worktree,'ls-tree',request.before_revision,'--',inputName).split('\t');
 const [indexEntry,indexPath]=query(worktree,'ls-files','--stage','--',inputName).split('\t');
 const before=/^(100(?:644|755)) blob ([0-9a-f]{40}|[0-9a-f]{64})$/.exec(beforeEntry);
 const index=/^(100(?:644|755)) ([0-9a-f]{40}|[0-9a-f]{64}) 0$/.exec(indexEntry);
 const after=setupProofBytes(worktree,inputName);
 if(!before||!index||beforePath!==inputName||indexPath!==inputName||before[1]!==index[1]||!Buffer.isBuffer(after)||
    Boolean(fs.lstatSync(c.safe(worktree,inputName)).mode&0o100)!==(before[1]==='100755'))
  throw Error('Compatibility requires exact regular discovery input with the original Git mode');
 if(admitted&&admitted.plan.playwright_input.mode!==before[1])
  throw Error('The original Playwright mode differs from the admitted evidence');
 if(admitted&&!Object.hasOwn(admitted,'input_evidence')){
  // Older admissions retained the accepted content hash. Recover only the exact stage-zero blob.
  admittedBytes=git(worktree,'cat-file','blob',index[2]);
  if(c.hash(admittedBytes)!==admitted.plan.playwright_input.after)
   throw Error('The stage-zero Git blob differs from the original admitted Playwright input');
 }
 const original=admittedBytes||git(worktree,'cat-file','blob',before[2]);
 const input=playwright?{before:c.hash(original),after:c.hash(after),mode:before[1],index_oid:index[2],
  fields:[inputName]}:comparePackageMetadata(original,after);
 if(playwright&&input.before===input.after)
  throw Error('An approved Playwright discovery refresh requires changed input bytes');
 return {worktree,input,inputName};
}

function maintainCompatibleWorktreeProfile(root,request,mode){
 if(!['preview','activate','verify'].includes(mode))
  throw Error('Select the compatible worktree profile action');
 const context=()=>verifyCompatibleWorktree(root,request);
 const {worktree,input,inputName}=context();
 const playwright=inputName==='playwright.config.ts';
 const inputProof=playwright?'playwright_input':'package_input';
 if(mode!=='preview'){
  const state=c.readJson(root,WORKFLOW);
  const original=state.run_registry?.runs?.[request.run_id]?.compatible_profile_refresh;
  if(!original||original.operation_id!==request.operation_id||original.profile_sha256!==request.profile_sha256||
     original.before_revision!==request.before_revision||original.before_admission!==request.before_admission||request.plan.input!==inputName||c.json(original.plan)!==c.json(request.plan)||
     c.json(input)!==c.json(request.plan[inputProof])||
     (playwright&&(original.kind!==request.kind||original.queue_sha256!==request.queue_sha256||
        original.task_id!==request.task_id||!original.approval?.owner_instruction||
        !/^[a-f0-9]{64}$/.test(original.approval.expected_preview_sha256)||
        c.json(original.approval)!==c.json(request.approval))))
   throw Error(playwright?'The original Playwright profile plan, discovery input or owner approval changed':
     'The original compatible profile plan or package input changed');
 }
 const source=c.safe(worktree,INSTALL+'/source');
 const sourceSha=()=>c.hash(c.json(c.sourceInputs(source)));
 const actual=result=>({profile_sha256:c.hash(setupProofBytes(worktree,PROFILE)),
  identity:result.identity,environment_id:result.environment_id});
 if(mode==='preview'){
  const previous=receipt(worktree,true);
  const selections=Object.entries(previous.destinations).map(([rel,row])=>({rel,provider:row.provider,name:row.name}));
  const options={bridges:Object.keys(previous.bridges||{}),recoverPluginPending:false};
  const proposed=plan(worktree,source,previous.flavor,selections,options);
  const proof=compatibleProfilePlan(worktree,request.profile_sha256,input,proposed,inputName);
  return {...proof,[inputProof]:input,source_sha256:sourceSha(),
   install:{flavor:previous.flavor,selections,bridges:options.bridges}};
 }
 const {before,after:next,changed_fields:fields,install:scope}=request.plan;
 const proof={before,after:next,input:inputName,changed_fields:fields};
 const options={bridges:scope.bridges,recoverPluginPending:false,operationId:request.operation_id,
  guardedActivationProof:request.plan};
 const guardContext=()=>{
  const verified=context();
  if(c.json(verified.input)!==c.json(input))throw Error('The compatible worktree input changed');
  if(sourceSha()!==request.plan.source_sha256||
     c.resolveProfile(source,worktree,request.plan.install.flavor,{hiddenInstall:receipt(worktree,true).hidden_install}).environment_id!==request.plan.after.environment_id)
   throw Error('The prepared worktree discovery inputs or owned source changed');
  if(setupProofBytes(root,'.skill-tree/.transaction.json')!==null)
   throw Error('Reconcile the original Core workflow transaction before worktree refresh');
  const operation=guardedInstallOperation(worktree,source,scope.flavor,scope.selections,options);
  const current=setupObservation(worktree).profile_sha256;
  if(current!==before.profile_sha256&&
     !(current===next.profile_sha256&&(operation.activated||operation.journal))&&
     !(current===null&&guardedMissingDestination(worktree,operation,PROFILE,before.profile_sha256,next.profile_sha256)))
   throw Error('The original compatible worktree installation generation changed');
  return operation;
 };
 const verifyAfter=()=>{
  if(!guardContext().activated)throw Error('The original compatible worktree refresh has no acknowledged activation');
  const profile=verify(worktree,source);
  if(c.json(actual(profile))!==c.json(request.plan.after)||profile.inputs[inputName]!==input.after)
   throw Error('The installed worktree profile differs from the anticipated generation');
  return {profile,delta:[],action:'verified compatible worktree profile'};
 };
 if(mode==='verify')return actual(verifyAfter().profile);
 const guard=result=>{
  guardContext();
  if(c.hash(setupProofBytes(worktree,PROFILE))===request.plan.after.profile_sha256){
   verifyAfter();
   if(result.delta.length)throw Error('The verified compatible generation has unowned pending changes');
   return;
  }
  if(c.json(compatibleProfilePlan(worktree,request.profile_sha256,input,result,inputName))!==c.json(proof))
   throw Error('The prepared compatible worktree profile changed');
 };
 const installed=install(worktree,source,scope.flavor,scope.selections,{...options,
  verifyActivationReplay:verifyAfter,beforeActivationRecovery:guardContext,guardPlan:guard});
 return {profile:actual(installed.profile),operation_id:installed.operation_id};
}

function maintainDeliveredProfile(root,request){
 const source=c.safe(root,INSTALL+'/source');
 const options={recoverPending:false,recoverPluginPending:false};
 if(request.phase==='verify'){
  return locked(root,()=>{
   packageMetadataAtDelivery(root,request);
   const profile=verify(root,source);
   const actual={profile_sha256:c.hash(fs.readFileSync(c.safe(root,PROFILE))),identity:profile.identity,environment_id:profile.environment_id};
   if(c.json(actual)!==c.json(request.plan?.after))throw Error('The installed profile differs from the anticipated generation');
   return {status:'current',profile:actual};
  },options);
 }
 const p=receipt(root,true);
 const selected=Object.entries(p.destinations).map(([rel,d])=>({rel,provider:d.provider,name:d.name}));
 const installedOptions={...options,bridges:Object.keys(p.bridges||{})};
 const guard=result=>{
  requireUnaffectedProfileRuns(root);
  return deliveryProfilePlan(root,request,result);
 };
 if(request.phase==='prepare'){
  return locked(root,()=>{
   requireUnaffectedProfileRuns(root);
   return {status:'prepared',plan:guard(plan(root,source,p.flavor,selected,installedOptions))};
  },options);
 }
 if(request.phase!=='activate'||!request.plan)throw Error('Profile maintenance requires an exact prepared generation');
 const installed=install(root,source,p.flavor,selected,{
  ...installedOptions,
  guardPlan:result=>{
   if(c.json(guard(result))!==c.json(request.plan))throw Error('Prepared profile changed before activation');
  }
 });
 if(installed.action!=='installed')throw Error('The planned profile generation did not activate');
 return {status:'installed'};
}
function updateDevelopmentPolicy(root,source,update) {
 const p=receipt(root,true);
 const selections=Object.entries(p.destinations).map(([rel,d])=>({rel,provider:d.provider,name:d.name}));
 return install(root,source,p.flavor,selections,{recoverPluginPending:false,updateDevelopmentPolicy:()=>{
  if(verify(root,source).identity!==p.identity)throw Error('Development policy changed during preparation; retry against current state');
  const raw=c.read(root,development.CONFIG);
  const config=development.configuration(raw);
  const next=update(config);
  return c.json(config)===c.json(next)?raw:development.encode(next);
 }});
}
// A standing role model choice rewrites only owned role agents and the receipt, in one owned transaction.
function updateRoleAgents(root,source,settings){
 const p=receipt(root,true);
 if(!p.agents||!Object.keys(p.agents).length)throw Error('No owned Claude Code role agents are installed');
 const selections=Object.entries(p.destinations).map(([rel,d])=>({rel,provider:d.provider,name:d.name}));
 const before=verify(root,source);
 const result=install(root,source,p.flavor,selections,{bridges:Object.keys(p.bridges||{}),recoverPluginPending:false,
  agentSettings:settings,guardPlan:planned=>{
   if(receipt(root,true).identity!==before.identity)throw Error('Installation changed during role agent preparation; retry against current state');
   const allowed=new Set([PROFILE,...Object.keys(before.agents)]);
   const other=planned.delta.filter(rel=>!allowed.has(rel));
   if(other.length)throw Error('Role agent update requires a current installation; refresh first: '+other.join(', '));
  }});
 return {action:result.delta.length?'updated':'unchanged',changed:result.delta.filter(rel=>rel!==PROFILE),
  agent_settings:result.profile.agent_settings||{}};
}
function restoreGeneration(root,{sealJournal,operation,legacy}={}){
 const p=receipt(root,true);verifyOwned(root,p);if(hasActiveOperation(root))throw Error('Stop the active controller before rollback');
 const last=c.readJson(root,INSTALL+'/.last-transaction.json',null);if(!last)throw Error('No retained generation for rollback');
 const changes={},expected={};
 for(const e of last.entries){
  if(e.dest===WORKFLOW)continue;
  const plugin=isInitialPluginFile(e.dest);
  const current=treeHash(root,e.dest,plugin),full=e.old===null?null:c.safe(root,e.backup);
  if(full&&treeHash(root,e.backup,plugin)!==e.old)throw Error('Rollback backup is unavailable: '+e.dest);
  const previous=e.dest===PROFILE&&full?JSON.parse(fs.readFileSync(full)):null;
  if(current!==e.next){
   const project_root=last.project_root||previous?.project_root;
   if(e.dest!==PROFILE||!project_root||c.hash(c.json({'':c.hash(c.json({...p,project_root}))}))!==e.next)throw Error('Rollback conflicts with current content: '+e.dest);
  }
  expected[e.dest]=current;
  if(!full){changes[e.dest]=null;continue;}
  if(fs.lstatSync(full).isFile()){
   if(previous&&legacy){
    if(c.hash(fs.readFileSync(full))!==legacy.profile_sha256||previous.project_root===root)
     throw Error('The previous tracked profile changed');
    changes[e.dest]=fs.readFileSync(full);
   }else if(previous&&previous.project_root!==p.project_root){
    const rebound=c.json({...previous,project_root:p.project_root});
    if(rebound===c.json(p))throw Error('No retained rollback generation for the rebound project root');
    changes[e.dest]=rebound;
   }else changes[e.dest]=fs.readFileSync(full);
  }
  else changes[e.dest]=Object.fromEntries(Object.keys(filesAt(root,e.backup,plugin)).map(rel=>[rel,fs.readFileSync(c.safe(root,e.backup+'/'+rel))]));
 }
 const nextProfile=Object.hasOwn(changes,PROFILE)?changes[PROFILE]:c.json(p);
 if(legacy){
  if(!operation||!Object.hasOwn(changes,PROFILE))throw Error('Legacy rollback requires the sealed profile backup');
  legacyWorktreeOptions(root,legacy).legacyBinding();
 }else requireGroupedQueueCompatibility(root,nextProfile===null?null:JSON.parse(nextProfile),groupingFileReader(root,changes));
 const stopped=stoppedWorkflow(root);if(stopped){changes[WORKFLOW]=stopped;expected[WORKFLOW]=treeHash(root,WORKFLOW);}
 transaction(root,changes,expected,null,'core',sealJournal,operation);
 return {action:'generation rolled back; project dependencies unchanged; verify freshness before admission'};
}
function rollback(root,{guard,sealJournal,operation,legacy}={}){
 if(operation || sealJournal){
  if(typeof sealJournal!=='function'||!setupOperationId.test(operation?.id)||operation.kind!=='release-rollback'||
     !/^[a-f0-9]{64}$/.test(operation.request_sha256))throw Error('Select the exact guarded rollback operation');
 }
 return locked(root,()=>{guard?.();return restoreGeneration(root,{sealJournal,operation,legacy});},{recoverPending:false,recoverPluginPending:false});
}
function resumeRollback(root,operation,sha256,guard){
 if(!setupOperationId.test(operation?.id)||operation.kind!=='release-rollback'||
    !/^[a-f0-9]{64}$/.test(operation.request_sha256)||!/^[a-f0-9]{64}$/.test(sha256)||typeof guard!=='function')
  throw Error('Select the original sealed rollback journal');
 const paths=transactionPaths();
 const inspect=relative=>{
  const raw=setupProofBytes(root,relative);
  if(!Buffer.isBuffer(raw)||c.hash(raw)!==sha256)throw Error('The original sealed rollback journal changed');
  const data=JSON.parse(raw);
  if(data.schema!==1||data.channel!=='core'||data.project_root!==root||c.json(data.guarded_operation)!==c.json(operation))
   throw Error('The rollback journal belongs to another operation');
 };
 return locked(root,()=>{guard();inspect(paths.last);return {action:'verified original rollback'};},{
  recoverPending:false,recoverPluginPending:false,onPending:()=>{
   guard();inspect(paths.journal);
   if(hasActiveOperation(root))throw Error('Active controller must stop before rollback recovery');
   recover(root,'core',sha256);inspect(paths.last);return {action:'recovered original rollback'};
  }
 });
}
function rebind(root,source){
 const inspect=files=>verify(root,source,true,{[REBIND_SETTINGS]:files});
 inspect([]);
 return locked(root,()=>{
  if(['core','plugins'].some(channel=>fs.existsSync(c.safe(root,transactionPaths(channel).stage))))throw Error('Recover the original installation transaction before explicit rebind');
  const files=[],before=treeHash(root,PROFILE),p=inspect(files),project_root=fs.realpathSync(root);
  if(p.project_root===project_root)return {action:'verified no-op current'};
  if(hasActiveOperation(root))throw Error('Active controller must reach a stopped handoff before rebind');
  // Keep the previous rollback generation. A fresh process can strictly verify a published hook.
  const staging=fs.mkdtempSync(c.safe(root,INSTALL+'/.rebind-'));
  const original=fs.readFileSync(c.safe(root,PROFILE)),next=c.json({...p,project_root});
  const staged=path.join(staging,'profile.json');
  let created,replaced=false;
  try{
   fs.writeFileSync(staged,next);
   for(const {relative,content} of files){
    const temp=path.join(staging,'settings.json');
    fs.writeFileSync(temp,content,{flag:'wx',mode:0o600});
    const identity=fs.statSync(temp);
    fs.linkSync(temp,c.safe(root,relative));
    created={relative,content,identity};
    fs.unlinkSync(temp);
   }
   verify(root,source,true);
   if(treeHash(root,PROFILE)!==before)throw Error('Ownership receipt changed during rebind');
   fs.renameSync(staged,c.safe(root,PROFILE));
   replaced=true;
   verify(root,source);
  }catch(error){
   if(replaced){
    const profile=c.safe(root,PROFILE);
    if(fs.readFileSync(profile,'utf8')!==next)throw Error('Inspect changed ownership receipt after rebind');
    fs.writeFileSync(staged,original,{flag:'wx'});
    fs.renameSync(staged,profile);
   }
   if(created){
    const file=c.safe(root,created.relative),stat=fs.lstatSync(file,{throwIfNoEntry:false});
    if(stat?.isFile() && stat.dev===created.identity.dev && stat.ino===created.identity.ino
       && stat.nlink===1 && fs.readFileSync(file).equals(created.content))fs.unlinkSync(file);
   }
   throw error;
  }finally{fs.rmSync(staging,{recursive:true,force:true});}
  return {action:'verified installation rebound; recover the queue locator explicitly when required'};
 },{recoverPending:false});
}
function localMain(root,source,args){
 try{
  if(['lock-api','unlock-api'].includes(args[0])){console.log(c.json(require('./api-contract-locks.js').runCommand(root,source,args[0],args.slice(1))));return 0;}
  if(args.includes('--list-plugins'))return require('./plugins.js').listMain(root,args,{source});
  const ids=args.filter(arg=>arg.startsWith('--operation-id='));
  if(ids.length){
   if(ids.length!==1||!args.includes('--recover')||!setupOperationId.test(ids[0].slice('--operation-id='.length)))
    throw Error('Select one exact --operation-id=OP-… for --recover');
   args=args.filter(arg=>!arg.startsWith('--operation-id='));
  }
  if(args.length===1&&args[0]==='--role-agents'){
   const raw=fs.readFileSync(0,'utf8');
   if(Buffer.byteLength(raw)>64*1024)throw Error('Role agent settings exceed the limit');
   const input=JSON.parse(raw);
   if(!input||typeof input!=='object'||Array.isArray(input)||Object.keys(input).join()!=='settings')throw Error('Expected {"settings":{...}} on stdin');
   console.log(c.json(updateRoleAgents(root,source,input.settings)));return 0;
  }
  if(args.some(a=>!['--refresh-profile','--regenerate-agents','--dry-run','--verify','--recover','--rollback','--rebind'].includes(a)))throw Error('Usage: manager.js --refresh-profile [--dry-run] | --regenerate-agents [--dry-run] | --role-agents < settings.json | --verify | --recover [--operation-id=OP-…] | --rollback | --rebind | lock-api <target> [--file <path>] [--baseline <ref>] | unlock-api <target|--all>');
  const operations=args.filter(a=>a!=='--dry-run');
  if(operations.length!==1||args.filter(a=>a==='--dry-run').length>1||args.includes('--dry-run')&&!['--refresh-profile','--regenerate-agents'].includes(operations[0]))throw Error('Select exactly one manager operation; --dry-run applies only to --refresh-profile or --regenerate-agents');
  if(args.includes('--regenerate-agents')){console.log(c.json(regenerateAgents(root,source,args.includes('--dry-run'))));return 0;}
  if(args.includes('--rebind')){console.log(c.json(rebind(root,source)));return 0;}
  if(args.includes('--rollback')){console.log(c.json(rollback(root)));return 0;}
  if(args.includes('--recover')){
   const result=locked(root,()=>({}),{setup:{kind:'recover',id:ids[0]?.slice('--operation-id='.length),
    scope:()=>({channels:['core','plugins']}),replay:()=>({})}});
   console.log('Installation recovery complete ('+result.operation_id+')');return 0;
  }
  if(args.includes('--verify')){verify(root,source);console.log('Owned installation verified');return 0;}
  if(!args.includes('--refresh-profile'))throw Error('Use --refresh-profile or --verify');
  const result=refresh(root,source,args.includes('--dry-run'));console.log(c.json({action:result.action,changed:result.delta,facts:result.profile.facts,gaps:result.profile.gaps,operation_id:result.operation_id,navigation_refresh:result.navigation_refresh}));return 0;
 }catch(error){console.error(error.message);if(error.operation_id)console.error('Setup operation '+error.operation_id);return 2;}
}
module.exports={INSTALL,PROFILE,withUpdatePermit,legacyWorktreeOptions,filesAt,treeHash,receipt,verifyOwned,bridgeBlock,transactionPaths,recover,transaction,locked,queueRoot,workflowState,withdrawnRun,hasActiveOperation,readHookRecords,pendingHookOperation,stoppedWorkflow,plan,install,guardedInstallOperation,guardedMissingDestination,initialWorktreeProfile,inheritedProfileConflict,inheritedProfilePreflight,verify,verifyHiddenInstall,verifyTaskGroupingProfile,uninstall,refresh,maintainDeliveredProfile,maintainCompatibleWorktreeProfile,rollback,resumeRollback,rebind,localMain,updateDevelopmentPolicy,updateRoleAgents};
