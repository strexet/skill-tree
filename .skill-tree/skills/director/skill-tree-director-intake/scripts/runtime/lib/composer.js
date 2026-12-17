'use strict';
const fs=require('node:fs');
const path=require('node:path');
const crypto=require('node:crypto');
const {spawnSync}=require('node:child_process');
const bindings=require('./execution-bindings.js');
const plugins=require('./plugin-composition.js');
const development=require('./development-policies.js');
const hash=value=>crypto.createHash('sha256').update(value).digest('hex');
function stable(value) {
 if(Buffer.isBuffer(value))return value;
 if(Array.isArray(value)) return value.map(stable);
 if(value && typeof value==='object') return Object.fromEntries(Object.keys(value).sort().map(k=>[k,stable(value[k])]));
 return value;
}
const json=value=>JSON.stringify(stable(value),null,2)+'\n';
function safe(root,rel) {
 if(typeof rel!=='string'||path.isAbsolute(rel)||path.win32.isAbsolute(rel)||rel.split(/[\\/]/).includes('..'))throw Error('Expected repository-relative path: '+rel);
 const full=path.resolve(root,rel),base=fs.realpathSync(root);
 let ancestor=path.resolve(root);for(const part of rel.split(/[\\/]/).filter(Boolean)){ancestor=path.join(ancestor,part);try{if(fs.lstatSync(ancestor).isSymbolicLink())throw Error('Symlink input is unsupported: '+rel);}catch(error){if(error.code!=='ENOENT')throw error;}}
 let current=full;
 while(!fs.existsSync(current)&&current!==path.dirname(current))current=path.dirname(current);
 if(fs.existsSync(current)){const real=fs.realpathSync(current);if(real!==base&&!real.startsWith(base+path.sep))throw Error('Path escapes root: '+rel);}
 if(fs.existsSync(full)&&fs.lstatSync(full).isSymbolicLink())throw Error('Symlink input is unsupported: '+rel);
 return full;
}
function read(root,rel) { const p=safe(root,rel);return fs.existsSync(p)?fs.readFileSync(p,'utf8'):null; }
const inputDigest=(root,rel)=>{const file=safe(root,rel);return fs.existsSync(file)?hash(fs.readFileSync(file)):null;};
const readJson=(root,rel,fallback={})=>{const data=read(root,rel);return data===null?fallback:JSON.parse(data.replace(/^\uFEFF/,''));};
const requiredJson=(source,relative)=>JSON.parse(readResource(source,relative,relative).replace(/^\uFEFF/,''));
function directoryEntries() {
 const directories=new Map();
 return directory=>{
  if(!directories.has(directory)){
   const entries=fs.readdirSync(directory,{withFileTypes:true});
   directories.set(directory,new Map(entries.map(entry=>[entry.name,entry])));
  }
  return directories.get(directory);
 };
}
function exactEntry(root,relative,entries,{skipLinkedParents=false,precomposed=false}={}) {
 const parts=relative.split('/');
 let directory=root;
 for(const [index,name] of parts.entries()){
  const children=entries(directory);
  let entry=children.get(name);
  if(!entry&&precomposed&&/[^\x00-\x7f]/.test(name)&&fs.lstatSync(path.join(directory,name),{throwIfNoEntry:false})){
   // Git may precompose Unicode names on macOS. Match one actual spelling.
   const equivalent=[...children.values()].filter(child=>child.name.normalize()===name.normalize());
   if(equivalent.length===1)entry=equivalent[0];
  }
  if(!entry)return null;
  const full=path.join(directory,entry.name);
  if(index===parts.length-1)return {full,entry};
  if(entry.isSymbolicLink()){
   if(skipLinkedParents)return null;
   throw Error('Symlink input is unsupported: '+relative);
  }
  if(!entry.isDirectory())return null;
  directory=full;
 }
 return null;
}
function gitInventoryCandidates(root,rules) {
 const env={...process.env,LC_ALL:'C'};
 for(const name of ['GIT_DIR','GIT_WORK_TREE','GIT_COMMON_DIR','GIT_INDEX_FILE','GIT_PREFIX'])delete env[name];
 function list(options) {
  const args=['ls-files',...options,'-z','--',...rules.roots,...rules.names];
  const result=spawnSync('git',args,{cwd:root,env,encoding:'utf8',maxBuffer:32*1024*1024});
  if(result.error?.code==='ENOENT'||(result.status===128&&result.stderr.startsWith('fatal: not a git repository')))return null;
  if(result.error)throw result.error;
  if(result.status!==0)throw Error('Could not inspect Git capability inputs: '+result.stderr.trim());
  return result.stdout.split('\0').filter(Boolean);
 }
 const tracked=list(['--cached','--recurse-submodules']);
 return tracked===null?null:new Set([...tracked,...(list(['--others','--exclude-standard'])??[])]);
}
function inventory(root,rules,entries=directoryEntries()) {
 const out=new Set();
 const ignored=new Set(['node_modules','.git','Library','Temp','artifacts','installation']);
 const isCandidate=name=>rules.extensions.includes(path.posix.extname(name))||rules.names.includes(name);
 function add(relative,entry) {
  if(entry?.isSymbolicLink())throw Error('Symlink in capability inventory: '+relative);
  if(entry?.isFile())out.add(relative);
 }
 const candidates=gitInventoryCandidates(root,rules);
 if(candidates){
  for(const relative of candidates){
   const parts=relative.split('/'),name=parts.at(-1);
   if(parts.some(part=>ignored.has(part)))continue;
   const matches=parts.length===1&&rules.names.includes(name)||
    rules.roots.some(dir=>relative.startsWith(dir+'/'))&&isCandidate(name);
   if(matches){
    const found=exactEntry(root,relative,entries,{skipLinkedParents:true,precomposed:true});
    if(found)add(path.relative(root,found.full).split(path.sep).join('/'),found.entry);
   }
  }
 }else{
  function walk(directory,relative) {
   for(const [name,entry] of entries(directory)){
    if(ignored.has(name))continue;
    const child=relative+'/'+name;
    if(entry.isDirectory())walk(path.join(directory,name),child);
    else if(isCandidate(name))add(child,entry);
   }
  }
  for(const relative of rules.roots){
   const found=exactEntry(root,relative,entries,{skipLinkedParents:true});
   if(found?.entry.isDirectory())walk(found.full,relative);
  }
  for(const name of rules.names)add(name,entries(root).get(name));
 }
 return [...out].sort();
}
function flavorNames(source) {
 return Object.keys(requiredJson(source,'config/flavors.json').flavors||{});
}
function operationNames(source,flavor) {
 const registry=requiredJson(source,'config/flavors.json'),operations=requiredJson(source,'templates/operations.json');
 if(!Object.hasOwn(registry.flavors,flavor))throw Error('Unknown flavor: '+flavor);
 const recipe=registry.flavors[flavor];
 if(registry.core_operations===undefined&&!Object.hasOwn(registry.flavors,'director'))return Object.keys(operations).sort();
 const core=registry.core_operations,extra=recipe.operations||[];
 if(!Array.isArray(core)||!Array.isArray(extra))throw Error('Invalid operation membership: '+flavor);
 const names=[...core,...extra];
 if(new Set(names).size!==names.length||names.some(name=>typeof name!=='string'||!Object.hasOwn(operations,name)))throw Error('Invalid operation membership: '+flavor);
 return names.sort();
}
function deliveryRecipeInput(root,id,recipe) {
 const link=recipe.delivery_validation,pattern=/^[a-z][a-z0-9-]{0,63}$/;
 if(!link||typeof link!=='object'||Array.isArray(link)||Object.keys(link).length!==2||
    !Object.hasOwn(link,'path')||!Object.hasOwn(link,'check_id')||
    typeof link.path!=='string'||!link.path||/[\\\0]/.test(link.path)||
    link.path.split('/').some(part=>['','.','..','.git'].includes(part))||
    typeof link.check_id!=='string'||!pattern.test(link.check_id)||recipe.execution_binding||
    recipe.argv.some(arg=>/\{[a-z][a-z0-9_]*\}|\0/.test(arg)))
  throw Error('Delivery-only recipe requires a final suite path, exact check ID and literal argv: '+id);
 const file=safe(root,link.path),entry=fs.existsSync(file)?fs.lstatSync(file):null;
 if(!entry?.isFile()||entry.size>65536)throw Error('Delivery-only recipe requires a bounded regular final suite file: '+id);
 const raw=fs.readFileSync(file),suite=JSON.parse(raw.toString('utf8'));
 if(!suite||Object.keys(suite).length!==1||!Array.isArray(suite.checks)||!suite.checks.length||
    suite.checks.some(check=>!check||Object.keys(check).length!==2||typeof check.id!=='string'||!pattern.test(check.id)||
      !Array.isArray(check.argv)||!check.argv[0]||check.argv.some(arg=>typeof arg!=='string'||arg.includes('\0')))||
    new Set(suite.checks.map(check=>check.id)).size!==suite.checks.length)
  throw Error('Delivery-only recipe requires a valid final suite definition: '+id);
 const selected=suite.checks.find(check=>check.id===link.check_id);
 if(!selected||json(selected.argv)!==json(recipe.argv))throw Error('Delivery-only recipe differs from the declared final check: '+id);
 return {path:link.path,digest:hash(raw)};
}
function resolveProfile(source,root,flavor,options={}) {
 root=fs.realpathSync(root);
 const registry=requiredJson(source,'config/flavors.json'),rules=requiredJson(source,'config/capabilities.json');
 if(!Object.hasOwn(registry.flavors,flavor))throw Error('Unknown flavor: '+flavor);
 const pluginRegistry=fs.existsSync(safe(source,'lib/plugin-registry.js'));
 const pluginComposition=read(source,'lib/plugin-composition.js');
 const fixed=['package.json','package-lock.json','npm-shrinkwrap.json','yarn.lock','pnpm-lock.yaml','bun.lock','bun.lockb','.nvmrc','.node-version','pyproject.toml','pytest.ini','Cargo.toml','ProjectSettings/ProjectVersion.txt','ProjectSettings/EditorSettings.asset','ProjectSettings/ProjectSettings.asset','Packages/manifest.json','Packages/packages-lock.json','.skill-tree/validation-recipes.json','.skill-tree/worktree-profile.json'];
 if(pluginRegistry)fixed.push('.skill-tree/config/repository.json','.skill-tree/installation/plugins.json');
 const entries=directoryEntries(),discovered=inventory(root,rules.inventory,entries),inputs={};
 const solutions=flavor==='general'?[...entries(root)].filter(([name,item])=>
  /\.slnx?$/i.test(name)&&(item.isFile()||item.isSymbolicLink())).map(([name])=>name).sort():[];
 if(solutions.length) {
  fixed.push('global.json');
  discovered.push(...solutions);
  discovered.sort();
 }
 function readInput(relative,encoding) {
  const found=exactEntry(root,relative,entries);
  if(!found)return null;
  if(found.entry.isSymbolicLink())throw Error('Symlink input is unsupported: '+relative);
  return fs.readFileSync(safe(root,relative),encoding);
 }
 function readInputJson(relative,fallback={}) {
  const data=readInput(relative,'utf8');
  return data===null?fallback:JSON.parse(data.replace(/^\uFEFF/,''));
 }
 for(const relative of [...new Set([...fixed,...discovered])].sort()){
  const data=readInput(relative);
  inputs[relative]=data===null?null:hash(data);
 }
 const facts={test_assemblies:[],ui:[]},recipes={},gaps=[];
 const pkg=readInputJson('package.json'),locks=['package-lock.json','npm-shrinkwrap.json','yarn.lock','pnpm-lock.yaml','bun.lock','bun.lockb'].filter(rel=>inputs[rel]!==null);
 if(locks.length>1)throw Error('Conflicting dependency locks: '+locks.join(', '));
 const manager=pkg.packageManager?.split('@')[0]||(locks[0]?.startsWith('pnpm')?'pnpm':locks[0]?.startsWith('yarn')?'yarn':'npm');
 if(!['npm','pnpm','yarn','bun'].includes(manager))throw Error('Unsupported package manager: '+manager);
 facts.package_manager=manager;facts.node=readInput('.nvmrc','utf8')?.trim()||readInput('.node-version','utf8')?.trim()||pkg.engines?.node||null;
 const lock=locks.some(l=>['package-lock.json','npm-shrinkwrap.json'].includes(l))?readInputJson(locks[0]):null;
 if(lock&&!rules.web.lock_versions.includes(lock.lockfileVersion))throw Error('Unsupported dependency lock format');
 const dependencies={...pkg.dependencies,...pkg.devDependencies};facts.packages={};
 for(const [name,declared] of Object.entries(dependencies).sort()) {
  const exact=lock?.packages?.['node_modules/'+name]?.version||null;
  if(exact&&/^\d+\.\d+\.\d+$/.test(declared)&&exact!==declared)throw Error('Conflicting declared and locked package versions: '+name);
  facts.packages[name]={state:exact?'known':'ambiguous',version:exact,declared_version:/^\d+\.\d+\.\d+(?:-[\w.-]+)?$/.test(declared)?declared:null,resolution_source:exact?locks[0]:null,declaration_digest:hash(declared)};
 }
 for(const [name,command] of Object.entries(pkg.scripts||{}).sort()){
  if(!/^(test(?::[\w-]+)?|lint|typecheck|check|build|dev|start|preview)$/.test(name))continue;
  if(/echo\s+["']?Error: no test specified/.test(command))continue;
  const lane=/playwright|cypress|--browser\b/.test(command)||/browser|e2e/.test(name)?'browser':/test:(api|integration)/.test(name)?'integration':/^(dev|start|preview)$/.test(name)?'server':name==='build'?'build':/lint|typecheck|check/.test(name)?'static':'unit';
  recipes['script-'+name.replace(/:/g,'-')]={lane,argv:[manager,'run',name],command_digest:hash(command),input_paths:['package.json',...locks,...discovered.filter(p=>/config|policy/.test(p))],qualification:'static-recipe; runner unqualified'};
 }
 if(solutions.length && inputs['global.json']!==null) {
  facts.dotnet_solutions=solutions;
  if(inputs['package.json']===null && !locks.length)facts.package_manager='dotnet';
  if(solutions.length===1)recipes['dotnet-test']={
   lane:'unit',argv:['dotnet','test','./'+solutions[0],'--no-restore'],
   input_paths:['global.json',solutions[0]],qualification:'static-recipe; runner unqualified'
  };
 }
 const unityLayout=flavor==='unity'||(flavor==='director'&&inputs['ProjectSettings/ProjectVersion.txt']!==null);
 if(unityLayout){
  const version=readInput('ProjectSettings/ProjectVersion.txt','utf8')?.match(/m_EditorVersion:\s*(\S+)/)?.[1];
  if(!version)throw Error('Unity root requires ProjectSettings/ProjectVersion.txt');
  if(!rules.unity.editor_patterns.some(p=>new RegExp(p).test(version)))throw Error('Unsupported Unity version: '+version);
  facts.editor=version;
  const editorSettings=readInput('ProjectSettings/EditorSettings.asset','utf8');facts.reload={state:editorSettings===null?'absent':'known',enabled:editorSettings?.match(/m_EnterPlayModeOptionsEnabled:\s*(\d+)/)?.[1]||null,options:editorSettings?.match(/m_EnterPlayModeOptions:\s*(\d+)/)?.[1]||null};
  const manifest=readInputJson('Packages/manifest.json').dependencies||{},locked=readInputJson('Packages/packages-lock.json').dependencies||{};
  facts.packages={};
  for(const [name,declared] of Object.entries(manifest).sort()){
   const version=locked[name]?.version||null;
   facts.packages[name]={state:version?'known':'ambiguous',version,declared_version:/^\d+\.\d+\.\d+(?:-[\w.-]+)?$/.test(declared)?declared:null,resolution_source:version?'Packages/packages-lock.json':null,declaration_digest:hash(declared)};
  }
  const utf=facts.packages['com.unity.test-framework'];
  if(utf&&(!utf.version||!rules.unity.utf_patterns.some(p=>new RegExp(p).test(utf.version))))throw Error('Unsupported or ambiguous resolved UTF version; provide the project package lock or update the bundled compatibility rules');
  for(const rel of discovered.filter(p=>p.endsWith('.asmdef'))){const asm=readInputJson(rel);if(asm.optionalUnityReferences?.includes('TestAssemblies')||asm.references?.some(r=>/TestRunner/.test(r)))facts.test_assemblies.push(rel);}
  if(facts.packages['com.unity.ugui'])facts.ui.push('ugui');
  if(discovered.some(p=>/\.(uxml|uss)$/.test(p)))facts.ui.push('uitk');
  if(utf)for(const lane of ['EditMode','PlayMode'])recipes['unity-'+lane.toLowerCase()]={lane:'unity-'+lane.toLowerCase(),argv:['Unity','-batchmode','-projectPath','{project_root}','-runTests','-testPlatform',lane,'-testFilter','{test_filter}','-testResults','{result_path}','-logFile','{log_path}'],editor_version:version,utf_version:utf.version,input_paths:['ProjectSettings/ProjectVersion.txt','ProjectSettings/EditorSettings.asset','ProjectSettings/ProjectSettings.asset','Packages/manifest.json','Packages/packages-lock.json',...discovered],qualification:'static-recipe; authorized matching Editor and isolated fixture required'};
  if(!utf)gaps.push({key:'test-foundation',reason:'The project lacks the foundational Unity Test Framework.',recommendation:'Research the pinned Editor, configure compatible UTF and a meaningful EditMode smoke test, document focused commands and refresh the profile.'});
  else if(!facts.test_assemblies.length)gaps.push({key:'test-foundation',reason:'UTF exists without a discovered test assembly.',recommendation:'Configure the existing UTF framework and one meaningful EditMode test assembly; preserve package pins.'});
 } else if(!Object.values(recipes).some(r=>['unit','integration','browser'].includes(r.lane)))gaps.push({key:'test-foundation',reason:'No usable foundational test command is declared.',recommendation:'Research existing tools, select or configure a compatible foundational test framework, add one meaningful smoke test, document focused commands and refresh the profile.'});
 const explicit=readInputJson('.skill-tree/validation-recipes.json',null);
 const sourceRegistry=pluginRegistry?readInputJson('.skill-tree/config/repository.json',null):null;
 const sourceRecipes=sourceRegistry?.role==='source'?{schema:sourceRegistry.schema,recipes:sourceRegistry.recipes||{}}:null;
 const execution_bindings=explicit?bindings.resolveBindings(root,explicit):{};
 for(const binding of Object.values(execution_bindings))for(const rel of [binding.locator,binding.review_path])inputs[rel]=inputDigest(root,rel);
 for(const [declarationPath,declaration] of [['.skill-tree/config/repository.json',sourceRecipes],['.skill-tree/validation-recipes.json',explicit]]){
 if(declaration){if(declaration.schema!==1||!declaration.recipes)throw Error('Unsupported static validation recipe format');for(const [id,recipe] of Object.entries(declaration.recipes)){
  if(!/^[a-z][a-z0-9-]*$/.test(id)||!Array.isArray(recipe.argv)||!recipe.argv.length||recipe.argv.some(v=>typeof v!=='string')||!rules.lanes.includes(recipe.lane))throw Error('Invalid or unsupported static recipe lane: '+id);
  if(recipes[id])throw Error('Recipe collision: '+id);
  if(Object.hasOwn(recipe,'build_candidate')){
   const policy=recipe.build_candidate;
   const validPaths=paths=>Array.isArray(paths)&&new Set(paths).size===paths.length&&paths.every(rel=>
    typeof rel==='string'&&rel.split('/').every(part=>part&&part!=='.'&&part!=='..')&&!rel.includes('\\'));
   if(recipe.lane!=='player'||!policy||Object.keys(policy).sort().join(',')!=='source_paths,temporary_paths'||
      !validPaths(policy.source_paths)||!policy.source_paths.length||!validPaths(policy.temporary_paths)||
      policy.temporary_paths.some(rel=>!policy.source_paths.some(scope=>rel===scope||rel.startsWith(scope+'/')))){
    throw Error('Invalid test-build recipe scope: '+id);
   }
  }
  if(recipe.execution_binding&&(!execution_bindings[recipe.execution_binding]||!['unity-editmode','unity-playmode'].includes(recipe.lane)||recipe.editor_version!==execution_bindings[recipe.execution_binding].pins.editor_version))throw Error('Recipe requires a matching reviewed Unity execution binding: '+id);
  const input_paths=[declarationPath,...(recipe.input_paths||[])];
  for(const rel of recipe.input_paths||[]){inputs[rel]=inputDigest(root,rel);}
  if(Object.hasOwn(recipe,'delivery_validation')){
   const delivery=deliveryRecipeInput(root,id,recipe);
   if(!input_paths.includes(delivery.path))input_paths.push(delivery.path);
   inputs[delivery.path]=delivery.digest;
  }
  recipes[id]={...recipe,input_paths,qualification:'owner-declared static recipe; runner unqualified'};
 }
 if(Object.values(recipes).some(r=>!Object.hasOwn(r,'delivery_validation')&&['unit','integration','browser','unity-editmode'].includes(r.lane)))gaps.splice(0,gaps.length,...gaps.filter(g=>g.key!=='test-foundation'));}
 }
 const staticInspection=rules.built_in_recipes?.['static-inspection'];
 if(staticInspection&&!Object.hasOwn(recipes,'static-inspection'))recipes['static-inspection']=staticInspection;
 const unresolved=Object.entries(facts.packages).filter(([,value])=>value.state==='ambiguous').map(([name])=>name);
 if(unresolved.length)gaps.push({key:'unresolved-package-versions',packages:unresolved,reason:'Dependency declarations lack resolved version evidence; version-specific resources are unavailable until supported lock evidence is supplied.'});
 if(flavor==='director'){
  const director=requiredJson(source,'domains/director/capabilities.json');
  const narrative=director.narrative;
  if(director.schema!==1||!narrative||inputDigest(source,narrative.source)!==narrative.sha256)throw Error('Director Narrative source pin changed');
  facts.director={narrative:{status:narrative.status,sha256:narrative.sha256},
   artworkshop:director.artworkshop,logs:director.logs,
   unity:{status:unityLayout&&recipes['unity-editmode']?'recipe-discovered':'unavailable'}};
 }
 facts.capabilities={};
 for(const [id,rule] of Object.entries(registry.flavors[flavor].capabilities||{})){
  const pkg=facts.packages[rule.package],state=!pkg?'absent':pkg.state!=='known'?'ambiguous':new RegExp(rule.version_pattern).test(pkg.version)?'known':'unsupported';
  facts.capabilities[id]={state,package:rule.package,version:pkg?.version||null};
  if(['ambiguous','unsupported'].includes(state))gaps.push({key:'unavailable-specialization',capability:id,reason:'The bundled version-specific fixture contract is unavailable; declared commands require owned qualification.'});
 }
 const worktree_environment=readInputJson('.skill-tree/worktree-profile.json',{schema:1,required_files:[],isolated_directories:[],exclusive_resources:[]});
 if(worktree_environment.schema!==1)throw Error('Unsupported worktree environment declaration');
 for(const key of ['required_files','isolated_directories'])for(const rel of worktree_environment[key]||[])safe(root,rel);
 if((worktree_environment.exclusive_resources||[]).some(key=>typeof key!=='string'||!key))throw Error('Explicit runtime resource identities required');
 const policy=Object.hasOwn(options,'developmentPolicy')?options.developmentPolicy:readInput(development.CONFIG,'utf8');
 const development_policies=development.effective(policy);
 inputs[development.CONFIG]=development_policies.input_digest;
 const environment={flavor,inputs,facts,recipes,execution_bindings,worktree_environment,development_policies};
 if(options.hiddenInstall!==undefined)environment.hidden_install=options.hiddenInstall;
 if(pluginComposition){
  const pluginRoot=options.pluginRoot??root;
  const pluginInputs=plugins.resolveInputs(pluginRoot,requiredJson(source,'templates/operations.json'),hash(pluginComposition));
  inputs['.skill-tree/installation/plugins.json']=inputDigest(pluginRoot,'.skill-tree/installation/plugins.json');
  for(const record of Object.values(pluginInputs.packages))for(const relative of Object.keys(record.files))inputs[record.destination+'/'+relative]=inputDigest(pluginRoot,record.destination+'/'+relative);
  environment.plugins=pluginInputs;
 }
 // Verify earlier receipts using the format of the owned source bundle.
 const source_version=registry.release_version||(pluginRegistry?null:undefined);
 return {format:'skill-tree-profile',schema:1,composer_version:registry.composer_version,source_version,...environment,project_root:root,inventory:discovered,gaps,environment_id:hash(json(environment)),qualification:'static compatibility only; product execution unqualified'};
}
function mergeSections(common,additions,replaceable=[]) {
 const result=common.map(s=>({...s}));
 for(const section of additions){const index=result.findIndex(s=>s.id===section.id);if(index<0)result.push({...section});else{
  if(result[index].locked||!replaceable.includes(section.id))throw Error('Non-replaceable section: '+section.id);
  result[index]={...section};
 }}return result;
}
function mergeResources(common,additions,replacements={}) {
 const result={...common};for(const [dest,content] of Object.entries(additions)){
  if(dest in result&&result[dest]!==content){const rule=replacements[dest];if(!rule||rule.from!==hash(result[dest])||rule.to!==hash(content))throw Error('Resource conflict: '+dest);}
  result[dest]=content;
 }return result;
}
function sourceInputs(source) {
 const result={};
 for(const dir of ['common','domains','templates','config','lib','src']) {
  function walk(rel){for(const e of fs.readdirSync(safe(source,rel),{withFileTypes:true}).sort((a,b)=>a.name.localeCompare(b.name))){if(e.name==='__pycache__')continue;const p=path.posix.join(rel,e.name);if(e.isDirectory())walk(p);else result[p]=hash(fs.readFileSync(safe(source,p)));}}
  walk(dir);
 }
 const resourceMap=requiredJson(source,'config/resource-map.json');
 for(const resources of Object.values(resourceMap))for(const group of Object.values(resources))for(const rel of Object.values(group)){
  if(rel.startsWith('tests/fixtures/director/'))result[rel]=hash(fs.readFileSync(safe(source,rel)));
 }
 return result;
}
function matches(profile,predicate){
 if(predicate.all)return predicate.all.every(p=>matches(profile,p));
 if(predicate.any)return predicate.any.some(p=>matches(profile,p));
 if(!Array.isArray(predicate.field))throw Error('Capability predicate requires a field path');
 const value=predicate.field.reduce((current,key)=>current?.[key],profile);
 if('contains' in predicate)return Array.isArray(value)&&value.includes(predicate.contains);
 if('matches' in predicate)return typeof value==='string'&&new RegExp(predicate.matches).test(value);
 if('equals' in predicate)return value===predicate.equals;
 throw Error('Unsupported capability predicate');
}
function readResource(source,input,destination) {
 const content=read(source,input);
 if(content===null){
  if(input===destination)throw Error('Missing composition input: '+input+'. Restore the matching source file before composing.');
  throw Error('Missing composition resource: '+destination+'. Restore the referenced source file: '+input);
 }
 return content;
}
function sharedWorkflowEntrypoint(source,providerDigest) {
 const markers=['TASK_GROUPING_COMPATIBILITY = 1','SHARED_WORKSPACE_ROUTING = 2']
  .filter(marker=>String(source).split(/\r?\n/).includes(marker)).join('\n');
 return `#!/usr/bin/env python3
"""Execute the workflow implementation verified by this project's installation."""
${markers}
OWNED_WORKFLOW_SOURCE_SHA256 = '${hash(source)}'


def _owned_workflow_source():
    import hashlib
    import json
    import os
    from pathlib import Path, PurePosixPath
    import stat

    entry = Path(__file__).absolute()
    if any(part.is_symlink() for part in (entry, *entry.parents)):
        raise RuntimeError('Owned workflow paths require ordinary files without symlinks')
    package = entry.parent.parent
    body_relative = '.skill-tree/installation/source/common/scripts/workflow-state.py'
    providers_relative = '.skill-tree/installation/source/config/providers.json'
    providers_digest = '${providerDigest}'

    def read(root, relative):
        file = root
        for part in Path(relative).parts:
            file = file / part
            if file.is_symlink():
                raise RuntimeError('Owned workflow paths require ordinary files without symlinks')
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
        with os.fdopen(os.open(file, flags), 'rb') as stream:
            limit = 16 * 1024 * 1024
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise RuntimeError('Owned workflow paths require ordinary files')
            data = stream.read(limit + 1)
            if len(data) > limit:
                raise RuntimeError('Owned workflow file exceeds the verification limit')
            return data

    for root in package.parents:
        try:
            profile = json.loads(read(root, '.skill-tree/installation/profile.json'))
        except FileNotFoundError:
            continue
        relative = package.relative_to(root).as_posix()
        destination = profile.get('destinations', {}).get(relative)
        if not destination:
            continue
        entry_hash = hashlib.sha256(read(root, entry.relative_to(root).as_posix())).hexdigest()
        digest = OWNED_WORKFLOW_SOURCE_SHA256
        if (profile.get('format') != 'skill-tree-profile' or profile.get('schema') != 1
                or profile.get('project_root') != str(root) or profile.get('workflow_runtime') != 'owned-v1'
                or profile.get('bundle_digests', {}).get(body_relative) != digest
                or profile.get('source_digests', {}).get('common/scripts/workflow-state.py') != digest
                or destination.get('files', {}).get('scripts/workflow-state.py') != entry_hash):
            raise RuntimeError('The workflow entrypoint differs from its owned installation')
        providers = read(root, providers_relative)
        if hashlib.sha256(providers).hexdigest() != providers_digest:
            raise RuntimeError('The workflow provider inventory differs from its verified generation')
        paths = {item['id']: '' if item['id'] == 'generic' else item['projectPath']
                 for item in json.loads(providers)['providers']}
        owners = destination.get('providers', [destination.get('provider')])
        if (destination.get('name') != package.name or not isinstance(owners, list)
                or destination.get('provider') not in owners
                or any(not isinstance(owner, str) or owner not in paths
                       or PurePosixPath(paths[owner], package.name).as_posix() != relative for owner in owners)):
            raise RuntimeError('The workflow entrypoint has a different provider owner')
        try:
            body = read(root, body_relative)
        except FileNotFoundError:
            break
        if hashlib.sha256(body).hexdigest() == digest:
            return body, root / body_relative
        break
    raise RuntimeError('The verified shared workflow implementation is unavailable or changed')


_workflow_source, OWNED_WORKFLOW_SOURCE_PATH = _owned_workflow_source()
exec(compile(_workflow_source, __file__, 'exec'))
`;
}
// Keep examples out of the mandatory entrypoint. Readers never grant access to another queue.
const observationStages = {
 'skill-tree-full-cycle':'Use exact task and run identities across processing, implementation and publication.',
 'skill-tree-process-future-pending':'Inspect the selected Pending IDs, outside dependencies and proposed scope before the guarded writer.',
 'skill-tree-work-through-next':'Inspect the required dependencies of one admitted root.',
 'skill-tree-implement-all':'Keep the original frozen snapshot including shared dependencies.',
 'skill-tree-implement-next-future-task':'Pin the current selection, approved plan and complete check inputs.',
 'skill-tree-pr-review-cycle':'Refresh the current publication and account for every changed path after each fix.',
 'skill-tree-director-run':'Bind every observation to the Director assignment, owner, project and generation.'
};

function observationGuide(name) {
 const detail = name === 'skill-tree-director-run' ? [
  'Keep the Director entrypoint and registered receiving project. Obtain assignment and queue observations only through the owning operation. Use workers on the complete verified child inventory. Preserve holds, hooks, write boundaries, resources, events, failures and owner updates.'
 ] : [
  'For a selected live task use python3 scripts/workflow-state.py task-status ROOT --id ID. Expand the authoritative task and decision-trace for intent, provenance, dependencies, blockers or stale results.',
  'For group-work ROOT --input FILE supply {"run_id":"WR-…"} or {"group":{"queue":"prioritized","topic":"TOPIC"}}. Compare expected_snapshot on reuse. A layer has no write slots. The existing controller still selects each task.',
  'For large reads use python3 scripts/workflow-state.py runs ROOT --compact-receipts DIR. Save the returned JSON as FILE. Expand with receipt-read ROOT --compact-receipts DIR --input FILE. The same read option applies to index and history. Use a resolved private owned directory outside the repository. Preserve files until evidence retention and recovery obligations end. Never repeat a writer just to recreate output.'
 ];
 return [
  '# Optional workflow observations', observationStages[name],
  'Use only with exact host evidence for the selected operation. Existing detailed commands remain the default. No automatic route change. A missing capability, uncertain scope, modified receipt or invalid input requires original evidence and the configured route. Reconcile an unknown effect before any retry.',
  ...detail,
  '## Role and source inputs',
  'Call python3 scripts/workflow-focus.py COMMAND --input FILE. Pin expected digests independently using SHA-256 of UTF-8 JSON with sorted keys, compact separators and literal Unicode. File digests cover original bytes. Retain the authoritative files locally. A digest supplied alongside untrusted data cannot establish authority.',
  'For instructions supply the ordered manifest, expected manifest digest and variable request. A version 1 manifest binds root, owner, profile, domain, operation, phase, files and order. Each file has kind and sha256. Include all applicable rules and plugins. For source use roots instead of order, with entries such as logic.py:total. Supply the entire producer, test and consumer inventory. Expand on uncertain or dynamic links.',
  'For handoff pass directory, state, expected state digest and acknowledged checkpoint or null. Preserve all authority, constraints, evidence, role inputs, earlier answers, findings and blockers. Retain the original sealed question. Confirm actual receipt before advancing the cursor. A missing notification requires reconciliation.',
  'Use response only with the original raw answer, raw_sha256, a closed contract and the expected contract digest. Validate the resulting value again in the owning schema. Use edit-scope only as a proposal. Recheck the file and apply through the existing writer. For workers keep the full event stream locally. History estimates for warm, delta and restart require verified boundaries and known rates. No host reset follows.',
  '## Review and measurements',
  'Use python3 scripts/workflow-review.py inventory --input FILE with root and exact target and head commits. Review both generator inputs, dependencies and runtimes before authorizing any local execution. A temporary folder provides no execution isolation. Omit --trusted-inputs for full direct coverage. Never execute an untrusted generator.',
  'For packet or compact pin the request digest in expected. Include revisions, current references, stage, requirements, consumers, checks with evidence and findings. An approved --trusted-inputs PIN allows duplicate clean builds and exact comparison. Expand divergent, ambiguous and original evidence. Use repair to carry open findings, then repeat complete independent review at the current revision.',
  'Use python3 scripts/workflow-usage.py ledger FILE for unique request deltas, pairs FILE for fixed cohorts, assess FILE and profile FILE for local evidence, and route FILE only for shadow comparisons. An empty object for route returns the configured fallback. Keep precommitted design hashes, controls, versioned clients, qualified rates and held-out records private. Count every retry and escalation. Keep planning, independent final review and explicit pins. Never dispatch or spend based on an observation.'
 ].join('\n\n')+'\n';
}

function compose(source,profile,selected=null,{ownedWorkflow=false,pluginRoot=profile.project_root}={}) {
 const registry=requiredJson(source,'config/flavors.json'),recipe=registry.flavors[profile.flavor];if(!recipe)throw Error('Unknown flavor');
 const operations=requiredJson(source,'templates/operations.json'),mapping=requiredJson(source,'config/resource-map.json'),mandatory=requiredJson(source,'templates/invariants.json'),domain=requiredJson(source,recipe.sections),packages={};
 const available=operationNames(source,profile.flavor),names=selected||available;
 // Initial worktree setup reads verified plugin bytes from their canonical checkout until activation.
 const pluginProfile=pluginRoot===profile.project_root?profile:{...profile,project_root:pluginRoot};
 const workflowBody=ownedWorkflow?read(source,'common/scripts/workflow-state.py'):null;
 const workflowEntrypoint=workflowBody===null?null:
  sharedWorkflowEntrypoint(workflowBody,hash(readResource(source,'config/providers.json','config/providers.json')));
 for(const name of names){const op=operations[name];if(!available.includes(name))throw Error('Operation unavailable for flavor '+profile.flavor+': '+name);
  let sections=mergeSections(mergeSections(mandatory,op.sections),domain,recipe.replaceable_slots||[]);
  const active=(recipe.conditional_resources||[]).filter(item=>matches(profile,item.when));
  sections=mergeSections(sections,active.map((item,index)=>({id:'capability-'+index,text:item.instruction})));
  let files={};for(const [group,resources] of Object.entries(mapping[name]))for(const [dest,src] of Object.entries(resources))files[group+'/'+dest]=readResource(source,src,group+'/'+dest);
  const domainFiles={};for(const [dest,src] of Object.entries(recipe.resources))domainFiles[dest]=readResource(source,src,dest);
  files=mergeResources(files,domainFiles,recipe.replacements||{});
  for(const item of active){const extra={};for(const [dest,src] of Object.entries(item.resources))extra[dest]=readResource(source,src,dest);files=mergeResources(files,extra,item.replacements||{});}
  files['references/project-profile.md']='# Concrete Project Profile\n\nFlavor: '+profile.flavor+'. Static compatibility only; execution remains unqualified.\n\n```json\n'+json({source_version:profile.source_version,instruction_profile_id:hash(json({flavor:profile.flavor,facts:profile.facts,recipes:profile.recipes,gaps:profile.gaps})),facts:profile.facts,recipes:profile.recipes,gaps:profile.gaps,worktree_environment:profile.worktree_environment})+'```\n';
  const policyInstructions=development.instructions(profile,name);
  files['SKILL.md']='---\nname: '+name+'\ndescription: '+JSON.stringify('['+profile.flavor+'] '+op.description)+'\nlicense: MIT\n---\n\n# '+op.title+'\n\nFlavor: '+profile.flavor+'. Read the [concrete project profile](references/project-profile.md).\n\n'+sections.map(s=>s.text).join('\n\n')+'\n'+(policyInstructions?'\n'+policyInstructions:'');
  files['agents/openai.yaml']='interface:\n  display_name: '+JSON.stringify(op.title+' ('+profile.flavor+')')+'\n  short_description: '+JSON.stringify(profile.flavor+' Skill Tree workflow')+'\n';
  if(Object.hasOwn(observationStages,name)){
   for(const helper of ['workflow-focus','workflow-usage','workflow-review'])
    if(!files['scripts/'+helper+'.py'])throw Error('Missing workflow reader in '+name+': '+helper);
   files['references/workflow-observations.md']=observationGuide(name);
   files['SKILL.md']+='\nOptional [local observations](references/workflow-observations.md) preserve the configured workflow. '+observationStages[name]+'\n';
  }
  if(workflowEntrypoint&&files['scripts/workflow-state.py']===workflowBody)
   files['scripts/workflow-state.py']=workflowEntrypoint;
  if(profile.plugins){const contribution=plugins.composeOperation(source,pluginProfile,name,files);files=mergeResources(files,contribution.files);}
  for(const [rel,content] of Object.entries(files)){if(typeof content!=='string'&&!Buffer.isBuffer(content))throw Error('Missing composition resource: '+rel);safe(source,rel);}
  for(const [rel,content] of Object.entries(files).filter(([rel])=>rel.endsWith('.md')&&!rel.startsWith('plugins/'))){
   for(const match of content.matchAll(/\]\(([^)]+)\)/g)){
    const target=match[1].split('#')[0];if(!target||/^https?:/.test(target))continue;
    const resolved=path.posix.normalize(path.posix.join(path.posix.dirname(rel),target));
    if(!files[resolved])throw Error('Missing composed link: '+rel+' -> '+target);
   }
  }
  packages[name]=stable(files);
 }
 const source_digests=sourceInputs(source),output_digests={};
 for(const [name,files] of Object.entries(packages))output_digests[name]=Object.fromEntries(Object.entries(files).map(([rel,content])=>[rel,hash(content)]));
 return {packages,source_digests,output_digests,identity:hash(json({flavor:profile.flavor,environment_id:profile.environment_id,source_digests,output_digests}))};
}
module.exports={hash,json,safe,read,readJson,inventory,resolveProfile,mergeSections,mergeResources,sourceInputs,matches,compose,flavorNames,operationNames,sharedWorkflowEntrypoint};
