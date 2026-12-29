'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const {join, resolve} = require('node:path');
const {spawnSync} = require('node:child_process');
const {createHash} = require('node:crypto');
const fingerprint = file => createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const {matrix, command, read, write} = require('./receivers');

const selected = ['2d','2d-animate','2d-review','3d','3d-motion'].map(name => 'skill-tree-'+name);
const scripts = resolve(__dirname, '../../../common/scripts');
const python = (cwd, script, args, fails=false) => command(cwd,'python3',['-I','-B',script,...args],fails);

function legacy(src) {
  const file = join(src,'common/scripts/2d-workflow.py');
  const current = fs.readFileSync(file,'utf8');
  const old = current.replace(/^ +modes.add_argument\("--series".*$/m,'')
    .replace('("style", "series", "recovery")','("style", "recovery")');
  assert.notEqual(current,old);
  write(file,old);
  return project => {
    const installed = join(project,'.agents/skills/skill-tree-2d-animate/scripts/2d-workflow.py');
    assert.doesNotMatch(python(project,installed,['--help']),/--series/);
    const reason = python(project,installed,[project,'--input','request.json','--series'],true);
    assert.match(reason,/unrecognized arguments: --series/);
    write(file,current);
  };
}

function receivers(t) {
  return matrix(t,selected,legacy,samples => {
    command(__dirname,'python3',['-B',join(__dirname,'animation.py'),samples]);
    for (const script of ['2d-workflow.py','3d-stages.py']) {
      write(join(samples,script+'.help'),python(samples,join(scripts,script),['--help']));
    }
    const files = ['2d-workflow.py','2d-animation.py','2d-playback.py','2d-export.py','3d-stages.py'];
    write(join(samples,'inventory.json'),Object.fromEntries(files.map(name => [name,fingerprint(join(scripts,name))])));
  },__filename);
}

function check({project,samples,standalone,skills}) {
  const animate=standalone('2d-animate'), review=standalone('2d-review'), two=standalone('2d');
  const motion=standalone('3d-motion'), three=standalone('3d');
  for (const name of selected) {
    const folder=join(skills,name);
    const script=name.startsWith('skill-tree-2d')?'2d-workflow.py':'3d-stages.py';
    assert.equal(python(project,join(folder,'scripts',script),['--help']),
      fs.readFileSync(join(samples,script+'.help'),'utf8'));
    const files = [script,'2d-animation.py','2d-playback.py'];
    if (script === '2d-workflow.py') files.push('2d-export.py');
    for (const file of files) {
      assert.equal(fingerprint(join(folder,'scripts',file)),read(join(samples,'inventory.json'))[file]);
    }
    const guide=script==='2d-workflow.py'?'2d-workflow.md':'3d-stages.md';
    assert.match(fs.readFileSync(join(folder,'references',guide),'utf8'),/phase-job|phase-takes/);
  }
  for (const kind of ['motion','footage','state','story','sprites','video','repair','series']) {
    fs.cpSync(join(samples,kind),join(project,kind),{recursive:true});
  }
  const op = (kind, script, flag, file='job') => {
    const cwd=join(project,kind);
    return JSON.parse(python(cwd,script,[cwd,...flag.split(' '),'--input',file+'.json']));
  };
  const expected = kind => read(join(project,kind,'expected.json'));
  assert.deepEqual(op('series',two,'--series'),expected('series'));
  assert.deepEqual(op('story',animate,'--operation animate'),expected('story'));
  const footage=op('footage',review,'--review-sequence');
  assert.deepEqual(footage,expected('footage'));
  assert.equal(footage.owner,'unreviewed');
  const correction=op('repair',animate,'--recover-sequence');
  assert.deepEqual(correction.intervals,expected('repair'));
  const stage=(kind,script,action,file) => {
    const cwd=join(project,kind);
    return JSON.parse(python(cwd,script,['--root',cwd,'--run','test-workflow',action,
      ...(file?['--input',file+'.json']:[])]));
  };
  const state=stage('state',motion,'movement','checked');
  assert.deepEqual(state,expected('state'));
  assert.equal(state.native,false);
  const versions=read(join(project,'state','checked.json'));
  const take=join(project,'state',versions.captures.walk.imported.path);
  const old=read(take);
  write(take,{...old,revision:'outdated'});
  versions.captures.walk.imported.sha256=fingerprint(take);
  write(join(project,'state','outdated.json'),versions);
  const cwd=join(project,'state');
  assert.match(python(cwd,motion,['--root',cwd,'--run','test-workflow','movement','--input','outdated.json'],true),
    /Wrong playback revision/);

  const phase=op('motion',animate,'--animate','phase-job');
  assert.deepEqual(phase,expected('motion'));
  const root=join(project,'motion');
  const broken=standalone('3d-motion');
  fs.rmSync(join(require('node:path').dirname(broken),'2d-provider.py'));
  const failure=python(root,broken,['--root',root,'--run','test-workflow','begin','--input','begin.json'],true);
  assert.match(failure,/Restore 2d-provider.py in the installed 3D operation/);
  const begin=stage('motion',motion,'begin','begin');
  assert.equal(begin.status,'existing');
  assert.deepEqual(begin.attempt.packet['motion-evidence'].walk,phase);
  assert.equal(stage('motion',motion,'submit','submit').status,'review');
  assert.equal(stage('motion',three,'review','review').status,'accepted');
  const status=stage('motion',motion,'inspect').stages.motion;
  const job=read(join(root,'phase-job.json'));
  write(join(root,'unsupported.json'),{...job,provider:{routes:[]}});
  assert.match(python(root,animate,[root,'--animate','--input','unsupported.json'],true),/conditioning is unavailable/);
  fs.rmSync(join(root,phase.panels[0].accepted.image.path));
  const modified=stage('motion',three,'inspect').stages.motion;
  assert.equal(stage('motion',three,'inspect').stages.detail,'accepted');

  const video=join(project,'video');
  const binary=python(video,'-c',['import sys; print(sys.executable)']).trim();
  const noTools=spawnSync(binary,['-I','-B',animate,video,'--animate','--input','job.json'],
    {cwd:video,encoding:'utf8',env:{...process.env,PATH:join(project,'empty')},timeout:60000});
  assert.equal(noTools.status,2,noTools.stderr);
  assert.match(noTools.stdout,/ffmpeg unavailable|requires ff(mpeg|probe) on PATH/);
  assert.ok(!fs.existsSync(join(video,'media')));
  const exports = {};
  for (const kind of ['sprites','video']) {
    const result=op(kind,animate,'--animate');
    assert.equal(result.verified,true);
    exports[kind]=result.exposures;
    assert.deepEqual(op(kind,animate,'--animate','verify'),result);
  }
  const sprites=read(join(project,'sprites/export/manifest.json'));
  assert.deepEqual(sprites.frames,[0,0,1,1,2,2]);
  assert.equal(sprites.drawings[0].source_revision,'take-alpha');
  return {state:state.status,footage:footage.presentation,correction:correction.status,
    motion:status,modified,sprites:exports.sprites,media:exports.video};
}

module.exports={receivers,check};
