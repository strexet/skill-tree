'use strict';

const assert = require('node:assert/strict');
const {samePanels} = require('./desktop.js');
const {browserFixture} = require('./check-sessionmap.cjs');

function contract() {
  const frame = {
    version:'one', status:'current', runs:[{id:'one', key:'key', phase:'running'}],
    tasks:[{id:'task', owner:'one', active:true}],
    chats:[{key:'a', agents:[{name:'Agent', children:[{state:'working'}]}]}],
    chatSources:{codex:'available', 'claude-code':'partial'}
  };
  const clone = () => JSON.parse(JSON.stringify(frame));
  assert.equal(samePanels(frame, {...clone(), version:'two'}), true);
  for (const change of [
    f => { f.runs[0].key = 'new'; },
    f => { f.runs[0].phase = 'paused'; },
    f => { f.tasks[0].active = false; },
    f => { f.tasks[0].owner = null; },
    f => { f.chats[0].agents[0].children[0].state = 'idle'; },
    f => { f.chatSources['claude-code'] = 'available'; },
    f => { delete f.chats; }
  ]) {
    const next = clone();
    change(next);
    assert.equal(samePanels(frame, next), false);
  }
  for (const status of ['stale','unavailable']) {
    const failed = {...frame, status};
    assert.equal(samePanels(frame, failed), false);
    assert.equal(samePanels(failed, frame), false);
    assert.equal(samePanels(failed, failed), false);
  }
}

async function mixed({page, loc, change, update, url, snapshots}) {
  await page.goto(url.href);
  await loc('body[data-status=current]').waitFor();
  assert.equal(await loc('#table tbody tr').count(),1006);
  assert.equal(await loc('#cards .run').count(),4);
  assert.equal(await loc('#cards .hostTeam .lane').count(),4);
  const version = () => loc('body').getAttribute('data-version');
  const first = await version();
  const start = snapshots();
  await change('4');
  await page.evaluate(() => {
    const table = document.querySelector('#table');
    table.scrollTop = 850;
    const button = document.querySelector('[data-chat]');
    button.focus({preventScroll:true});
    window.checkRefresh = {button, y:table.scrollTop, writes:0};
    new MutationObserver(rows => { window.checkRefresh.writes += rows.length; })
      .observe(document.querySelector('#desk'), {childList:true, subtree:true});
  });
  const reply = page.waitForResponse(r => new URL(r.url()).pathname === '/snapshot/p1');
  const spinner = () => loc('#refresh svg').evaluate(svg => svg.getAnimations().length);
  assert.ok(await loc('#refresh').evaluate(el => {
    el.click();
    return el.querySelector('svg').getAnimations().some(a => a.animationName === 'spin' &&
      a.playState === 'running' && a.effect.getTiming().duration === 1150);
  }));
  const frame = await (await reply).json();
  assert.notEqual(frame.version,first);
  await page.waitForFunction(v => document.body.dataset.version === v, frame.version);
  assert.ok(await page.evaluate(() => {
    const {button, y, writes} = window.checkRefresh;
    return writes === 0 && y > 0 && document.querySelector('#table').scrollTop === y &&
      button === document.activeElement;
  }));
  assert.equal(snapshots(),start+1);
  assert.equal(await spinner(),0);
  await change('host');
  await update();
  assert.equal(await version(),frame.version);
  assert.match(await loc('#chatPanel').innerText(),/Updated/);
  assert.match(await loc('#cards .hostTeam').last().innerText(),/Updated/);
  await change('task');
  await update();
  assert.match(await loc('#table tr').last().innerText(),/Changed task/);
  await change('partial');
  await update('stale');
  assert.equal(await loc('.spin,.workMap').count(),0);
  await change('4');
  await update();
  assert.equal(await loc('#cards .hostTeam .lane').count(),4);
  await loc('nav [data-view=queue]').click();
  await loc('[data-choose]').first().check();
  await update();
  assert.ok(await loc('[data-choose]').first().isChecked());
  await change('1');
  await update();
  await loc('nav [data-view=overview]').click();
  assert.equal(await loc('#cards .run').count(),1);
}

// Isolate refresh work from continuous motion. This short Chromium probe
// measures main-thread work, not the combined one-core lifecycle budget.
async function profile({page, loc, change, url, snapshots}) {
  await page.emulateMedia({reducedMotion:'reduce'});
  await page.goto(url.href);
  await loc('#table tbody tr').first().waitFor();
  assert.equal(await loc('#table tbody tr').count(),1006);
  assert.equal(await loc('#cards .run').count(),4);
  assert.equal(await loc('#cards .hostTeam .lane').count(),4);
  const session = await page.context().newCDPSession(page);
  await session.send('Performance.enable');
  const sample = async () => Object.fromEntries((await session.send('Performance.getMetrics'))
    .metrics.map(m => [m.name,m.value]));
  const refresh = async () => {
    await change('4');
    await page.evaluate(async () => {
      document.querySelector('#refresh').click();
      while (document.body.dataset.status === 'loading') {
        await new Promise(resolve => requestAnimationFrame(resolve));
      }
      if (document.body.dataset.status !== 'current') throw Error('Snapshot failed');
      await new Promise(resolve => requestAnimationFrame(resolve));
    });
  };
  await refresh();
  await page.evaluate(() => {
    window.panelWrites = 0;
    new MutationObserver(rows => { window.panelWrites += rows.length; })
      .observe(document.querySelector('#desk'), {childList:true, subtree:true});
  });
  const count = 20;
  const start = snapshots();
  const before = await sample();
  for (let i=0; i<count; i++) await refresh();
  const after = await sample();
  assert.equal(snapshots()-start,count);
  const ms = name => 1000*(after[name]-before[name])/count;
  console.log(JSON.stringify({count, panelWrites:await page.evaluate(() => window.panelWrites),
    taskMs:ms('TaskDuration'), layoutMs:ms('LayoutDuration'), styleMs:ms('RecalcStyleDuration')}));
}

if (process.argv.includes('--unit')) contract();
else {
  const check = process.argv.includes('--profile') ? profile : mixed;
  browserFixture('cpu',check).catch(e => { console.error(e); process.exitCode = 1; });
}
