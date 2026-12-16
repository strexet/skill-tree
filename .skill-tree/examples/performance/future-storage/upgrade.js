'use strict';
// An offline rehearsal. No project path, locator or package is accepted from a CLI.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const {execFileSync} = require('node:child_process');
const core = path.resolve(__dirname, '../../..');
const manager = require(path.join(core, 'lib/installation.js'));
const release = require(path.join(core, 'config/flavors.json')).release_version;
const name = 'skill-tree-add-pending-task';
const selection = [{rel: '.agents/skills/'+name, name, provider: 'codex'}];
const state = '.skill-tree/documents/future.json';
const sha = value => crypto.createHash('sha256').update(value).digest('hex');
const read = file => JSON.parse(fs.readFileSync(file));
function requireSafe(value, message) { if (!value) throw Error(message); }

function sandbox() {
  const parent = fs.realpathSync(os.tmpdir());
  const lab = fs.mkdtempSync(path.join(parent, 'future-upgrade-'));
  fs.mkdirSync(path.join(lab, 'queue'));
  fs.writeFileSync(path.join(lab, 'generation'), crypto.randomUUID(), {flag:'wx'});
  return lab;
}
function checked(lab) {
  const root = path.join(lab, 'queue');
  requireSafe(path.dirname(lab)===fs.realpathSync(os.tmpdir()) &&
    /^future-upgrade-[a-zA-Z0-9]{6}$/.test(path.basename(lab)) &&
    fs.realpathSync(root)===root && manager.queueRoot(root)===root, 'Disposable canonical queue required');
  for (const file of ['generation','store','journal','backup','baseline','restoring']) {
    requireSafe(!fs.lstatSync(path.join(lab,file),{throwIfNoEntry:false})?.isSymbolicLink(),'Linked pilot file');
  }
  return root;
}
function atomic(file, bytes) {
  const tmp = file+'.'+crypto.randomUUID();
  fs.writeFileSync(tmp, bytes, {flag:'wx',flush:true});
  fs.renameSync(tmp,file);
}
function inventory(root) {
  const result = {};
  function visit(dir) {
    for (const item of fs.readdirSync(dir).sort()) {
      if (['.writer-lock','.install-lock'].includes(item)) continue;
      const file = path.join(dir,item);
      const stat = fs.lstatSync(file);
      if (stat.isDirectory()) visit(file);
      else {
        requireSafe(stat.isFile(), 'Unexpected backup entry');
        result[path.relative(root,file)] = sha(fs.readFileSync(file));
      }
    }
  }
  visit(root);
  return sha(JSON.stringify(result));
}
function locator(root) {
  const file = path.join(root,'.git/skill-tree-runtime.json');
  if (!fs.existsSync(file)) return null;
  const data = read(file);
  requireSafe(data.schema===1 && data.canonical_root===root && data.worktrees &&
    !Object.keys(data.pending_worktrees||{}).length && !data.unverified_worktrees?.length,
    'Unresolved worktree handoff');
  for (const checkout of Object.values(data.worktrees)) {
    requireSafe(fs.realpathSync(checkout)===checkout && checkout.startsWith(root+path.sep) &&
      manager.queueRoot(checkout)===root,'Foreign worktree');
  }
  return sha(fs.readFileSync(file));
}
function stopped(root) {
  const current = manager.workflowState(root);
  requireSafe(current && !manager.hasActiveOperation(root), 'Active or prepared workflow');
  const runs = current.run_registry ? Object.values(current.run_registry.runs) : [current.active_run];
  requireSafe(runs.every(run=>!run || run.stop_reason || run.delivery?.order_completed),'Active handoff');
  if (current.schema===3) {
    const reg = current.run_registry;
    const data = read(path.join(root,'.git/skill-tree-runtime.json'));
    requireSafe(reg.queue_id===data.queue_id &&
      Object.keys(reg.runs).every(id=>data.worktrees[id]),'Missing queue mapping');
  }
  requireSafe(!fs.existsSync(path.join(root,'.skill-tree/.transaction.json')), 'Unrecovered writer');
  return current;
}
function locked(root, action) {
  return manager.locked(root,()=>{
    const file = path.join(root,'.skill-tree/.writer-lock');
    const fd = fs.openSync(file,'wx');
    try { return action(); }
    finally { fs.closeSync(fd); fs.unlinkSync(file); }
  },{recoverPending:false,recoverPluginPending:false});
}

// The Python bridge shares the exact codec and writer used by the contention tests.
const bridge = String.raw`
import json, os, runpy, sys, tempfile
from pathlib import Path
p = runpy.run_path(sys.argv[1])
io, transaction = p['io'],p['transaction']
lab, action, arg = Path(sys.argv[2]),sys.argv[3],json.load(sys.stdin)
root, db = lab/'queue', lab/'store'
gen = (lab/'generation').read_text()
sentinel = io.encode(dict(schema=999,offline_generation=gen))
def atomic(file, data):
    file.parent.mkdir(parents=True,exist_ok=True)
    io.require(file.resolve()==file, 'Linked destination')
    fd, temp = tempfile.mkstemp(dir=file.parent)
    with os.fdopen(fd,'wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp,file)
def store_image(name,image):
    target = lab/name
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=lab) as temp:
            stage = Path(temp)/'image'
            io.materialize(stage,image)
            os.rename(stage,target)
    io.require(io.capture(target)==image,'Staged bytes differ')
def confirm(image):
    state = json.loads(image[io.STATE])
    reg = state.get('run_registry',{})
    for run in list(reg.get('runs',{}).values())+[state.get('active_run')]:
        if run and run.get('delivery',{}).get('implementation')!='completed':
            io.require(run.get('stop_reason') and run.get('profile_refresh_required'),'Admission hold missing')
def change(old,new):
    with transaction(db,write=True) as c:
        io.export(c)
        io.require(c.execute('SELECT * FROM lifecycle').fetchall() in
                   ([(gen,old)],[(gen,new)]),'Wrong generation')
        c.execute('UPDATE lifecycle SET mode=?',(new,))
def execute():
    if action=='backup':
        original = io.capture(root)
        io.validate(original)
        return io.fingerprint(original)
    if action=='import':
        image = io.capture(root)
        original = io.capture(lab/'backup')
        io.require(io.fingerprint(original)==arg['original'],'Invalid original')
        old, fresh = json.loads(original[io.STATE]),json.loads(image[io.STATE])
        for doc in (old,fresh):
            for run in list(doc.get('run_registry',{}).get('runs',{}).values())+[doc.get('active_run')]:
                if run:
                    run.pop('profile_refresh_required',None)
        receipt = '.skill-tree/artifacts/setup-operations/OP-'+gen+'.json'
        io.require(receipt not in original and json.loads(image[receipt])['status']=='completed'
                   and old==fresh and {**original,io.STATE:image[io.STATE],receipt:image[receipt]}==image,
                   'Queue moved during installation')
        confirm(image)
        store_image('baseline',image)
        if not db.exists():
            with tempfile.TemporaryDirectory(dir=lab) as temp:
                staged = Path(temp)/'store'
                io.initialize(staged,image)
                with transaction(staged,write=True) as c:
                    c.execute('CREATE TABLE lifecycle (generation TEXT PRIMARY KEY, mode TEXT)')
                    c.execute("INSERT INTO lifecycle VALUES (?, 'staged')",(gen,))
                with io.open_db(staged) as c:
                    io.require(c.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]==0,'Busy import')
                os.rename(staged,db)
        q,rev,digest,copy = p['snapshot'](db)
        io.require(rev==0 and copy==image,'Import mismatch')
        return dict(queue=q,baseline=digest)
    image = io.capture(lab/'baseline')
    io.require(io.fingerprint(image)==arg['baseline'],'Corrupt baseline')
    fenced = {**image,io.STATE:sentinel}
    current = io.capture(root)
    if action=='verify':
        io.require(current==image==io.capture(p['recover'](db)),'Verification mismatch')
    elif action=='fence':
        io.require(current in (image,fenced),'Queue changed')
        atomic(root/io.STATE,sentinel)
    elif action in ('active','write','close'):
        io.require(current==fenced,'Legacy projection changed')
        if action=='active':
            change('staged','active')
        elif action=='write':
            io.require(arg['request']['kind']=='intake','Explicit profile admission required')
            return p['apply'](db,arg['queue'],arg['rev'],arg['operation'],arg['request'],
                              generation=arg['generation'])
        else:
            change('active','closed')
            return dict(latest=p['snapshot'](db)[2])
    elif action in ('reverse','restore','done'):
        with transaction(db) as c:
            io.require(c.execute('SELECT * FROM lifecycle').fetchall()==[(gen,'closed')],'Writer active')
        q,rev,digest,latest = p['snapshot'](db)
        io.require(q==arg['queue'] and digest==arg['latest'] and image.keys()<=latest.keys(),
                   'Unrepresentable rollback')
        confirm(latest)
        if action=='reverse':
            io.require(current==fenced,'File authority changed')
            store_image('restoring',latest)
        elif action=='restore':
            io.require(io.capture(lab/'restoring')==latest,'Mismatched reverse export')
            io.require(current==latest or current.get(io.STATE)==sentinel and
                       fenced.keys()<=current.keys()<=latest.keys() and
                       all(data in (fenced.get(k),latest[k]) for k,data in current.items()),'Divergent target')
            if current!=latest:
                for key in sorted(latest,key=lambda k:k==io.STATE):
                    if current.get(key)!=latest[key]:
                        atomic(root/io.safe(key),latest[key])
            io.require(io.capture(root)==latest,'Restored image differs')
        else:
            io.require(current==latest,'Restoration drift')
    else:
        raise ValueError('Unknown transition')
    return {}
print(json.dumps(execute()))
`;
function invoke(lab, action, args) {
  checked(lab);
  return JSON.parse(execFileSync('python3',['-B','-c',bridge,path.join(__dirname,'state-store.py'),lab,action],
    {input:JSON.stringify(args),encoding:'utf8',timeout:30000,stdio:['pipe','pipe','pipe']}));
}

const forward = ['backup','install','import','verify','fence','active'];
const reverse = ['close','reverse','restore','done'];
function migrate(lab, {rollback=false, point=()=>{}}={}) {
  const root = checked(lab);
  const journal = path.join(lab,'journal');
  const generation = fs.readFileSync(path.join(lab,'generation'),'utf8');
  const checkpoint = fs.existsSync(journal) ? read(journal) : {generation,stage:'start',target:release};
  const order = ['start',...forward,...reverse];
  requireSafe(order.includes(checkpoint.stage) && checkpoint.generation===generation &&
    checkpoint.target===release,'Unknown generation');
  const at = stage => order.indexOf(stage);
  requireSafe(rollback ? at(checkpoint.stage)>=at('active') : at(checkpoint.stage)<=at('active'),
    'Invalid migration direction');
  const backup = path.join(lab,'backup');
  function guard() {
    const profile = manager.receipt(root,true);
    requireSafe(['0.16.6',release].includes(profile.source_version),'Unsupported source version');
    manager.verifyOwned(root,profile);
    const mapping = locator(root);
    if (checkpoint.stage!=='start') {
      requireSafe(mapping===checkpoint.mapping && inventory(backup)===checkpoint.archive,'Invalid backup or locator');
      if (at(checkpoint.stage)>=at('install')) requireSafe(profile.identity===checkpoint.profile,'Profile changed');
    }
    return profile;
  }
  function stage(action, operation) {
    point('before-'+action);
    const delta = operation();
    point('after-'+action);
    const next = {...checkpoint,...delta,stage:action};
    atomic(journal,JSON.stringify(next));
    Object.assign(checkpoint,next);
  }
  if (checkpoint.stage==='start') locked(root,()=>stage('backup',()=>{
    const profile = guard();
    requireSafe(profile.source_version==='0.16.6','Expected the supported prior package');
    stopped(root);
    const original = invoke(lab,'backup',{});
    const mapping = locator(root);
    if (!fs.existsSync(backup)) {
      const temp = fs.mkdtempSync(path.join(lab,'backup-'));
      fs.cpSync(root,temp,{recursive:true,filter:f=>!['.install-lock','.writer-lock'].includes(path.basename(f))});
      requireSafe(inventory(temp)===inventory(root),'Incomplete backup');
      fs.renameSync(temp,backup);
    }
    const archive = inventory(backup);
    requireSafe(archive===inventory(root),'Stale backup');
    return {archive,mapping,original,from:profile.identity};
  }));
  if (checkpoint.stage==='backup') stage('install',()=>{
    const old = locked(root,()=>{ stopped(root); return guard(); });
    if (old.identity===checkpoint.from) {
      manager.install(root,core,'general',selection,{operationId:'OP-'+generation,guardPlan:()=>{
        stopped(root);
        requireSafe(locator(root)===checkpoint.mapping,'Locator changed');
      }});
    }
    const profile = manager.verify(root,core);
    requireSafe(profile.source_version===release,'Incomplete package activation');
    return {profile:profile.identity};
  });
  return locked(root,()=>{
    guard();
    const disk = read(journal);
    requireSafe(JSON.stringify(disk)===JSON.stringify(checkpoint),'Concurrent migration');
    if (at(checkpoint.stage)<at('verify')) stopped(root);
    for (const step of rollback ? reverse : forward.slice(2)) {
      if (at(step)>at(checkpoint.stage)) stage(step,()=>invoke(lab,step,checkpoint));
    }
    if (rollback) stopped(root);
    return checkpoint;
  });
}
function write(lab, generation, rev, operation, request) {
  const context = read(path.join(lab,'journal'));
  requireSafe(context.stage==='active','Inactive journal');
  return invoke(lab,'write',{...context,generation,rev,operation,request});
}
module.exports = {sandbox, migrate, write, selection, forward, reverse};
