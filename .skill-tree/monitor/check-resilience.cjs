'use strict';

const assert = require('node:assert/strict');
const {setTimeout: delay} = require('node:timers/promises');
const {browserFixture} = require('./check-sessionmap.cjs');

async function check({page, loc, change, update, shot, snapshots, url}) {
  const events = [];
  page.on('request', request => {
    if (new URL(request.url()).pathname === '/history/p1') {
      events.push(JSON.parse(request.headers()['x-monitor-view']));
    }
  });
  const runs = loc('#cards .run');
  const ids = () => runs.evaluateAll(els => els.map(el => el.dataset.run));
  const refresh = async (command, status) => {
    const before = snapshots();
    await change(command);
    await update(status);
    assert.equal(snapshots(), before + 1);
  };
  const enter = async button => {
    await button.focus();
    await page.keyboard.press('Enter');
  };
  await page.goto(url.href);
  await loc('body[data-status="current"]').waitFor();
  assert.match(await loc('#cards').innerText(), /Нет открытых сессий/);
  assert.equal(snapshots(), 1);
  await refresh('request');
  assert.match(await runs.innerText(), /Session 1/);
  assert.equal(await loc('#cards .agent').count(), 0);
  await refresh('1');
  assert.equal(await loc('.sessions').isVisible(), false);
  assert.equal(await loc('#cards .agent').count(), 3);
  assert.equal(await loc('#cards .branch .agent').count(), 2);
  assert.equal(await loc('#cards .agent .spin').count(), 1);
  await refresh('2');
  const first = await ids();
  assert.equal(first.length, 2);
  assert.equal(await loc('.sessions').isVisible(), true);
  await enter(runs.first());
  assert.equal(await loc('#session').inputValue(), first[0]);
  await refresh('4');
  assert.equal(await loc('#session').inputValue(), first[0]);
  await loc('#back').click();
  const all = await ids();
  assert.equal(new Set(all).size, 4);
  assert.deepEqual(all.slice(0, 2), first);
  assert.match(await runs.first().innerText(), /Нужен ответ/);
  assert.deepEqual(await runs.evaluateAll(els => els.map(el => el.dataset.provider)),
    ['codex', 'claude-code', 'gemini-cli', 'branch']);
  await shot('four');
  await refresh('partial', 'stale');
  assert.equal(await loc('#session').isDisabled(), true);
  assert.equal(await loc('#cards .spin').count(), 0);
  await refresh('timeout');
  assert.deepEqual(await ids(), all);
  await enter(runs.last());
  assert.equal(await loc('#cards .agent .spin').count(), 0);
  await refresh('recover');
  assert.equal(await loc('#cards .agent .spin').count(), 1);
  assert.equal(await loc('#session').inputValue(), all[3]);
  assert.equal(events.length, 0);
  await loc('#sessionLog').click();
  await loc('.logItem').first().waitFor();
  assert.deepEqual(events, [{view:'events', run:all[3]}]);
  await loc('nav [data-view="overview"]').click();
  await refresh('2');
  assert.deepEqual(await ids(), [all[3]]);
  assert.match(await loc('#runTitle').innerText(), /Последний снимок/);
  assert.equal(await loc('#cards .spin').count(), 0);
  assert.equal(await loc('#sessionLog').isVisible(), false);
  await shot('retired');
  await enter(loc('#back'));
  assert.deepEqual(await ids(), first);
  await loc('nav [data-view="events"]').click();
  const open = loc('[data-kind="all"]');
  assert.equal(await open.getAttribute('aria-pressed'), 'true');
  assert.match(await open.innerText(), /Открытые сессии/);
  await enter(loc('[data-read]'));
  await loc('.logItem').first().waitFor();
  assert.deepEqual(events[1], {view:'events'});
  const refs = await loc('.logItem [data-idcopy]').evaluateAll(els => els.map(el => el.dataset.idcopy));
  assert.deepEqual(new Set(refs.filter(id => id.startsWith('DR-'))), new Set(first));
  assert.doesNotMatch(await loc('.timeline').innerText(), /DO_NOT_FORWARD|Gemini CLI|local-host/);
  await page.setViewportSize({width:390, height:844});
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await shot('narrow');
  await page.setViewportSize({width:1440, height:940});
  await loc('nav [data-view="overview"]').click();
  await refresh('1');
  assert.deepEqual(await ids(), first.slice(0, 1));
  assert.equal(await loc('.sessions').isVisible(), false);
  await refresh('0');
  assert.equal(await runs.count(), 0);
  await loc('nav [data-view="events"]').click();
  await loc('[data-read]').click();
  await page.getByText('Нет событий на этой странице').waitFor();
  assert.equal(await loc('.logItem').count(), 0);
  const last = snapshots();
  await delay(700);
  assert.equal(snapshots(), last);
  assert.equal(events.length, 3);
}

browserFixture('resilience', check).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
