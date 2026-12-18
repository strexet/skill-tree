'use strict';

const assert = require('node:assert/strict');
const {setTimeout: delay} = require('node:timers/promises');
const {browserFixture} = require('./check-sessionmap.cjs');

async function check({page, loc, change, url, shot}) {
  const calls = [];
  page.on('request', r => {
    if (new URL(r.url()).pathname.startsWith('/history/')) calls.push(JSON.parse(r.headers()['x-monitor-view']));
  });
  const click = async s => loc(s).first().click();
  const shown = async s => loc(s).first().waitFor({state:'visible'});
  const ranks = loc('.rankRow');
  const coverage = async (all, known) => {
    assert.equal(await ranks.count(), known);
    assert.deepEqual((await loc('.coverage strong').allTextContents()).map(Number), [all, known, all-known]);
  };
  await page.goto(url.href);
  await shown('nav [data-view="history"]');
  await click('nav [data-view="history"]');
  await click('[data-read]');
  await shown('.past');
  assert.equal(calls.length, 1);
  await click('[data-metric="tokens"]');
  await coverage(4, 3);
  assert.match(await ranks.first().innerText(), /сборку интерфейса/);
  assert.deepEqual(await ranks.locator('progress').evaluateAll(nodes => nodes.map(n => [n.value,n.max])),
    [[2000,2000],[1000,2000],[0,2000]]);
  await shot('ranking');
  await loc('#rankProvider').selectOption('codex');
  await coverage(2, 2);
  assert.equal(calls.length, 1);
  await loc('#rankProvider').selectOption('');
  await ranks.first().click();
  await shown('.logItem');
  assert.match(await loc('.resultHead').innerText(), /Claude Code/);
  assert.match(await loc('.breakdown').innerText(), /1\s?200/);
  await shot('counters');
  await click('[data-back-comparison]');
  await click('[data-metric="seconds"]');
  await coverage(4, 1);
  await click('[data-compare]');
  await ranks.nth(2).waitFor();
  await coverage(4, 3);
  assert.match(await ranks.first().innerText(), /8 мин 3 с/);
  assert.match(await ranks.last().innerText(), /0 мс/);
  assert.ok(calls.length <= 6);
  assert.equal(await loc('[data-compare]').count(), 0);
  await shot('elapsed');
  const idle = calls.length;
  await delay(700);
  assert.equal(idle, calls.length);
  const switched = page.waitForResponse(r => new URL(r.url()).pathname === '/snapshot/p2');
  await loc('#project').selectOption('p2');
  await switched;
  await click('[data-read]');
  await shown('.past');
  assert.equal(await loc('[data-metric="tokens"],#rankProvider').count(), 0);
  await coverage(4, 0);
  await change('replace');
  await click('[data-compare]');
  await shown('[role="alert"]');
  assert.equal(await loc('.past').count(), 0);
  await click('[data-read]');
  await shown('[data-compare]');
  await click('[data-compare]');
  await ranks.nth(2).waitFor();
  await coverage(4, 3);
  await shot('duration-only');
  await page.setViewportSize({width:390,height:815});
  await ranks.first().scrollIntoViewIfNeeded();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await shot('narrow');
  await ranks.first().click();
  await shown('#duration');
  await click('[data-back-comparison]');
  await coverage(4, 3);
  await change('empty');
  await click('#refresh');
  await shown('.archiveList .placeholder');
  assert.equal(await loc('.rankRow,[data-compare],#rankProvider').count(), 0);
  console.log(JSON.stringify({comparisonRequests:calls.length, known:3, missing:1, idleRequests:0}));
}
browserFixture('comparison', check).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
