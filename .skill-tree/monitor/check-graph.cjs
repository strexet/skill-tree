'use strict';

const assert = require('node:assert/strict');
const {sessionMap,hostTeam} = require('./desktop.js');
const {browserFixture} = require('./check-sessionmap.cjs');

function contract() {
  const agent = {name:'<Agent>', key:'aa', status:'picked', parent:null, role:'worker'};
  const work = {area:'App', tasks:['T-1'], target:'T-1', child:'WR-1', waits:[], agents:[agent]};
  const run = {id:'DR-1', provider:'codex', objective:'<script>', work:[work]};
  const options = {current:true, live:true, inspected:agent.key, overview:true};
  const render = () => sessionMap(run, [{id:'T-1', title:'A & B'}], options);
  assert.match(render(), /&lt;script&gt;/);
  assert.match(render(), /&lt;Agent&gt;/);
  assert.match(render(), /A &amp; B/);
  assert.match(render(), /Провайдер неизвестен/);
  assert.doesNotMatch(render(), /class="spin"|<progress|<script>/);
  for (const [status, kind] of Object.entries({running:'working', waiting:'waiting', idle:'idle',
    completed:'done', picked:'quiet', assigned:'quiet', stopped:'quiet', unverified:'unknown', stale:'quiet'})) {
    agent.status = status;
    const html = render();
    assert.ok(html.includes('lane agent ' + kind + ' chosen'));
    assert.equal(html.includes('class="spin"'), status === 'running');
    assert.equal(html.includes('class="sleep"'), status === 'idle');
    assert.match(html, /data-log-task="T-1"/);
  }
  agent.status = 'running';
  options.live = false;
  assert.doesNotMatch(render(), /class="spin"|data-log-agent|data-log-task|lane agent working/);
  work.agents = [];
  assert.match(render(), /Назначений пока нет/);
  assert.doesNotMatch(render(), /data-agent=/);
  const a = {name:'Same', state:'working', children:[]};
  const b = {name:'Same', state:'finished', children:[a]};
  const chat = {key:'one', provider:'claude-code', name:'Chat', agents:[b], count:2};
  options.inspected = 'host.one.0.0';
  const group = hostTeam(chat, options);
  assert.match(group, /working child chosen/);
  assert.match(group, /↳ от Same/);
  assert.doesNotMatch(group, /data-log-|data-run=|Director|<progress/);
  assert.doesNotMatch(hostTeam({...chat,key:'two'}, options), /chosen|host.one/);
}

async function aligned(page, selector) {
  // Check actual screen coordinates, including scrolled and zoomed panels.
  await page.waitForFunction(sel => {
    const canvas = document.querySelector(sel);
    if (!canvas) return false;
    const ports = [...canvas.querySelectorAll('.lane:not(.child) .port')];
    const wires = [...canvas.querySelectorAll('.wires path:not(.flow)')];
    function matches(line, t, port) {
      const point = line.getPointAtLength(t).matrixTransform(line.getScreenCTM());
      const rect = port.getBoundingClientRect();
      return Math.hypot(point.x - rect.left - rect.width / 2, point.y - rect.top - rect.height / 2) < 1;
    }
    return ports.length && ports.length === wires.length && wires.every((line, i) =>
      matches(line, 0, canvas.querySelector('.director .port')) && matches(line, line.getTotalLength(), ports[i]));
  }, selector);
}

async function moving(page, selector, name, duration) {
  await page.waitForFunction(([sel,key,ms]) => {
    const node = document.querySelector(sel);
    const el = node?.matches('.composite') ? node.closest('.mapCanvas').querySelector('.highlight') : node;
    const a = el?.getAnimations().find(a => (a.animationName || a.id) === key);
    return a?.playState === 'running' && a.effect.getTiming().duration === ms &&
      a.effect.getTiming().iterations === Infinity && a.currentTime > 0;
  }, [selector,name,duration]);
}

async function director({page, loc, change, update, url, shot, snapshots}) {
  await page.goto(url.href);
  await loc('.run').first().click();
  const map = '#cards .mapCanvas';
  await aligned(page, map);
  assert.equal(await loc('.branch .lane').count(),2);
  assert.equal(await loc('.lane.waiting').count(),1);
  assert.match(await loc('.mapLegend').innerText(),/В работе · 1/);
  await moving(page, '.flow', 'travel', 4000);
  await moving(page, '.working .avatar svg', 'work', 2000);
  await moving(page, '.working .spin', 'turn', 1200);
  await moving(page, '#table .spin', 'turn', 1200);
  await shot('director');
  await loc('.lane.working').focus();
  await page.keyboard.press('Enter');
  assert.match(await loc('.inspection').innerText(),/Claude Code/);
  assert.equal(await loc('.lane.chosen:focus').count(),1);
  const selected = await loc('.lane.chosen').elementHandle();
  await update();
  assert.ok(await selected.evaluate(node => node.isConnected && node.matches('.chosen')));
  await selected.dispose();
  await moving(page, '.flow', 'travel', 4000);
  await loc('#runs .expand').click();
  await aligned(page, map);
  await loc('#runs .expand').click();
  await loc('.split.wide').focus();
  await page.keyboard.press('Home');
  await aligned(page, map);
  await loc('#reset').click();
  await page.setViewportSize({width:390,height:844});
  await aligned(page, map);
  assert.equal(await loc('.mapCanvas').evaluate(el => el.scrollWidth <= el.clientWidth), true);
  await shot('director-narrow');
  assert.equal(snapshots(),2);
  await change('busy');
  await update('stale');
  assert.equal(await loc('.spin,.flow,.sleep').count(),0);
  await change('free');
  await update();
  await aligned(page,map);
  await change('age');
  await update();
  assert.equal(await loc('#cards .spin,#cards .flow').count(),0);
}

async function teams({page, loc, change, update, url, shot, snapshots}) {
  await page.goto(url.href);
  const map = '#cards .hostTeam .mapCanvas';
  await aligned(page, map);
  const list = loc('#cards .hostTeam');
  assert.equal(await list.count(),2);
  assert.match(await list.first().innerText(),/Reviewer/);
  assert.doesNotMatch(await list.first().innerText(),/Audit/);
  assert.match(await list.last().innerText(),/Audit/);
  assert.doesNotMatch(await list.last().innerText(),/Reviewer/);
  assert.equal(await list.last().locator('.flow,.spin,.sleep').count(),0);
  await moving(page, '.sleep', 'rest', 3000);
  await moving(page, '.flow', 'travel', 4000);
  await page.evaluate(() => { window.firstMap = document.querySelector('.mapCanvas'); });
  await update();
  assert.ok(await page.evaluate(() => window.firstMap === document.querySelector('.mapCanvas')));
  await loc('#cards .lane.idle').click();
  assert.match(await loc('.chosen').innerText(),/Reviewer/);
  await update();
  // Host children have positions, not stable cross-snapshot identities.
  assert.equal(await loc('#cards .chosen,#cards .inspection').count(),0);
  const before = snapshots();
  await loc('#runs .expand').click();
  await aligned(page, map);
  await shot('hosts');
  await loc('#cards .lane.idle').click();
  assert.equal(await loc('[data-log-agent]').count(),0);
  await loc('[data-mode=list]').click();
  assert.equal(await loc('.wires').count(),0);
  assert.match(await loc('.chosen').innerText(),/Reviewer/);
  await shot('list');
  await loc('[data-mode=cards]').click();
  await loc('#cards [data-team]').first().click();
  await aligned(page,'#other .mapCanvas');
  assert.equal(await loc('#other article').count(),2);
  await shot('teams');
  await page.evaluate(() => {
    Object.defineProperty(document,'hidden',{value:true,configurable:true});
    document.dispatchEvent(new Event('visibilitychange'));
  });
  assert.ok(await page.evaluate(() => document.getAnimations().every(a => a.playState === 'paused')));
  await page.evaluate(() => {
    delete document.hidden;
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await moving(page,'.sleep','rest',3000);
  await page.emulateMedia({reducedMotion:'reduce'});
  await page.waitForFunction(() => document.getAnimations().length === 0);
  await loc('#other [data-host-root]').first().click();
  assert.equal(await loc('#cards [data-host-root]:focus').count(),1);
  assert.equal(snapshots(),before);
  await page.emulateMedia({reducedMotion:'no-preference'});
  await loc('#cards .run').click();
  assert.equal(await loc('#chatPanel').isHidden(),true);
  await loc('nav [data-view=agents]').click();
  await loc('#other [data-host-root]').last().click();
  assert.equal(await loc('#chatPanel').isVisible(),true);
  assert.match(await loc('#cards [data-host-root]:focus').innerText(),/Claude Code/);
  await page.setViewportSize({width:390,height:844});
  await loc('#cards .run').scrollIntoViewIfNeeded();
  await page.waitForFunction(() => !document.querySelector('.mapCanvas').classList.contains('onScreen'));
  assert.equal(await loc('.flow').evaluate(el => el.getAnimations().length),0);
  assert.equal(await loc('.highlight').count(),0);
  await loc('.director').first().scrollIntoViewIfNeeded();
  await aligned(page,map);
  await moving(page,'.flow','travel',4000);
  await change('more');
  await update();
  assert.equal(await loc('[data-chat]').count(),4);
  await change('stale');
  await update('stale');
  assert.equal(await loc('.workMap,.spin').count(),0);
  await change('restore');
  await update();
  await aligned(page,map);
  await loc('#project').selectOption('p2');
  await loc('[data-chat]').filter({hasText:'Separate project'}).waitFor();
  assert.equal(await loc('.workMap').count(),0);
}

async function main() {
  contract();
  if (process.argv.includes('--unit')) return;
  await browserFixture('sessionmap',director);
  await browserFixture('delivery',teams);
}
main().catch(e => { console.error(e); process.exitCode = 1; });
