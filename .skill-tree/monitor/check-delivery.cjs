'use strict';

const assert = require('node:assert/strict');
const {browserFixture} = require('./check-sessionmap.cjs');

async function check({page, loc, update, change, url, shot, snapshots}) {
  const tab = name => loc('nav [data-view="' + name + '"]').click();
  const select = async id => {
    const received = page.waitForResponse(r => new URL(r.url()).pathname === '/snapshot/' + id);
    await loc('#project').selectOption(id);
    await received;
  };

  await page.goto(url.href);
  await loc('[data-chat]').first().waitFor();
  assert.equal(await loc('[data-chat]').count(), 2);
  assert.equal(await loc('#cards .run').count(), 1);
  assert.match(await loc('#cards').innerText(), /Провайдер неизвестен/);
  const initial = snapshots();
  for (const [provider, child] of [['codex', /Reviewer/], ['claude-code', /Audit/]]) {
    await loc('[data-chat][data-host="' + provider + '"]').click();
    assert.match(await loc('[data-chat-team]:focus li li').innerText(), child);
    await tab('overview');
  }
  assert.equal(snapshots(), initial);

  await change('more');
  await update();
  assert.equal(await loc('[data-chat]').count(), 4);
  await shot('portable');
  await change('stale');
  await update('stale');
  assert.equal(await loc('[data-chat]').count(), 0);
  await change('restore');
  await update();
  assert.equal(await loc('[data-chat]').count(), 4);

  await tab('history');
  await loc('[data-read]').click();
  await loc('.past').first().click();
  await loc('.logItem').first().waitFor();
  assert.doesNotMatch(await loc('#other').innerText(), /DO_NOT_FORWARD/);
  await tab('overview');
  await select('p2');
  await loc('[data-chat]').filter({hasText:'Separate project'}).waitFor();
  assert.equal(await loc('[data-chat]').count(), 1);
  assert.doesNotMatch(await loc('#chatPanel').innerText(), /Research|Design/);
  await select('p1');
  await loc('[data-chat]').nth(3).waitFor();
  assert.doesNotMatch(await loc('#chatPanel').innerText(), /Separate project/);
}

browserFixture('delivery', check).catch(error => {
  console.error(error.name, error.stack.split('\n').filter(line => line.includes('check-delivery.cjs:')));
  process.exitCode = 1;
});
