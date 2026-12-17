'use strict';
const assert = require('node:assert/strict');
const {browserFixture} = require('./check-sessionmap.cjs');
const {destination, groups} = require('./desktop.js');

function model() {
  const agent = {key:'full-1', role:'worker', status:'picked'};
  const task = {id:'T-a', session:'DR-1', owner:'WR-1', worker:agent.key, batches:['a','b'], topic:'X'};
  const other = {id:'T-b', owner:'WR-2', session:'DR-2', batches:['b']};
  const frame = {status:'current', tasks:[task,other], runs:[
    {id:'DR-1',work:[{child:'WR-1',target:'T-a',agents:[agent]}]}, {id:'DR-2'}]};
  const nav = prev => destination({...task,...prev}, frame);
  assert.equal(nav().agent, agent.key);
  assert.equal(destination(task, frame, 'unrelated').pin, undefined);
  assert.deepEqual(nav().pin.tasks,[task]);
  assert.equal(nav({worker:'full-2'}).agent,null);
  assert.equal(nav({worker:'full-2'}).pin.run.id, 'DR-1');
  assert.equal(nav({owner:'WR-2'}).pin, undefined);
  assert.equal(nav({session:'DR-2'}).pin, undefined);
  assert.equal(destination(task,{...frame,status:'stale'}).pin, undefined);
  assert.equal(destination(other,frame).agent, null);
  const promoted = {...frame,tasks:[task,other].map(t => ({...t,parents:['P-1']}))};
  assert.equal(destination({id:'P-1'},promoted).next.length,2);
  assert.deepEqual(groups([task,other],'batch'),[['a',[task]],['b',[task,other]]]);
  assert.deepEqual(groups([task,other],'topic'),[['X',[task]],[null,[other]]]);
  assert.equal(groups([task,other],'none').length,1);
}

async function check({page, loc, update, change, url, shot, snapshots}) {
  await page.addInitScript(() => {
    window.written = [];
    Object.defineProperty(navigator,'clipboard',{value:{writeText: async value => {
      if (window.deny) throw new Error('test permission');
      window.written.push(value);
    }}});
  });
  const id = (kind, n) => kind + '-00000000-0000-0000-0000-' + n.toString(16).padStart(12, '0');
  const tid = id('T', 1), pending = id('P', 1);
  const open = key => loc('[data-follow="' + key + '"]').click();
  const back = () => loc('#returnQueue').click();
  const copy = key => loc('[data-copy="' + key + '"]').click();
  const latest = () => page.evaluate(() => window.written.at(-1));
  const box = key => loc('[data-choose="' + key + '"]');
  await page.goto(url.href);
  await loc('.run').first().waitFor();
  await loc('[data-view="queue"]').click();
  await loc('#scope').selectOption(id('DR', 2));
  assert.equal(await loc('[data-follow]').count(),1);
  await loc('#scope').selectOption('');
  await loc('[data-filter="Ready"]').click();
  await loc('#query').fill('Проверка');
  await loc('#group').selectOption('batch');
  await loc('[data-key]').click();
  assert.equal(await latest(),id('IB', 1));
  await loc('.group').first().locator('button').last().click();
  const members = (await latest()).split('\n');
  assert.equal(members.length,53);
  assert.ok(members.includes(tid) && !members.includes(id('T',3)));
  await loc('#group').selectOption('topic');
  await loc('[data-key]').click();
  assert.equal(await latest(),'monitor');
  await box(id('T', 2)).check();
  await shot('grouped');
  await box(tid).check();
  await copy(tid);
  assert.equal(await latest(),tid);
  await loc('#copySelected').click();
  assert.equal(await latest(),id('T',2) + '\n' + tid);
  await page.evaluate(() => {window.deny = true;});
  await copy(tid);
  await loc('#manualCopy[open]').waitFor();
  assert.equal(await loc('#manual').inputValue(),tid);
  await loc('#manualCopy button').click();
  assert.equal(snapshots(),1);
  const scroll = () => loc('#table').evaluate(t => t.scrollTop);
  const y = await scroll();
  assert.ok(y > 0);
  const start = performance.now();
  await open(tid);
  await loc('#cards .agent[aria-pressed=true]').waitFor();
  const navigationMs = [Math.round(performance.now()-start)];
  assert.equal(await loc('#session').inputValue(),id('DR',1));
  assert.equal(await loc('#cards .agent').count(),3);
  assert.equal(snapshots(),2);
  await shot('destination');
  await back();
  assert.equal(await scroll(),y);
  assert.equal(await loc('#query').inputValue(),'Проверка');
  assert.equal(await loc('#group').inputValue(),'topic');
  assert.equal(await loc('[data-filter=Ready]').getAttribute('aria-pressed'),'true');
  assert.ok(await box(tid).isChecked());
  await shot('queue');
  for (let i = 0; i < 4; i++) {
    const started = performance.now();
    await open(tid);
    await loc('#cards .agent[aria-pressed=true]').waitFor();
    navigationMs.push(Math.round(performance.now()-started));
    await back();
    assert.equal(await scroll(),y);
  }
  assert.equal(snapshots(),6);
  console.log(JSON.stringify({navigationMs,rows:304}));
  await change('unchanged');
  await change('rotate');
  await open(tid);
  await loc('#returnQueue').waitFor();
  assert.equal(await loc('#cards [data-agent][aria-pressed=true]').count(),0);
  await back();
  await change('release');
  await open(tid);
  await loc('#details[open]').waitFor();
  assert.match(await loc('#detailText').innerText(),/освободила/);
  await loc('#details .action').click();
  await change('busy');
  await open(id('T',2));
  await loc('#details[open]').waitFor();
  assert.match(await loc('#detailText').innerText(),/устарел/);
  await loc('#details .action').click();
  await change('free');
  await update();
  await loc('#query').fill(pending);
  await loc('[data-filter=Pending]').click();
  await change('promote');
  await open(pending);
  await loc('#promotions button').waitFor();
  assert.equal(await loc('#promotions button').count(),1);
  await loc('#details .action').click();
  await loc('#project').selectOption('p2');
  await loc('body[data-status=current]').waitFor();
  assert.equal(await loc('#query').inputValue(),'');
  assert.equal(await loc('[data-choose]:checked').count(),0);
  await open(tid);
  await loc('#returnQueue').waitFor();
  assert.match(await loc('#cards').innerText(), /Второй проект/);
  assert.equal(await loc('#cards .agent').count(),0);
  await back();
  await page.setViewportSize({width:390,height:844});
  await box(tid).check();
  await copy(tid);
  await loc('#manualCopy[open]').waitFor();
  await loc('#manualCopy button').click();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),true);
}

model();
if (!process.argv.includes('--model')) {
  browserFixture('navigation', check).catch(e => { console.error(e); process.exitCode = 1; });
}
