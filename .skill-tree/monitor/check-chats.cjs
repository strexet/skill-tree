'use strict';

const assert = require('node:assert/strict');
const {browserFixture} = require('./check-sessionmap.cjs');

async function check({page, loc, change, update, url, shot, snapshots}) {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', {value:{writeText:async text => { window.copied = text; }}});
  });
  const click = selector => loc(selector).first().click();
  const tab = name => click('nav [data-view="' + name + '"]');
  const advance = async (command, expected, status) => {
    await change(command);
    await update(status);
    assert.equal(await loc('[data-chat]').count(), expected);
  };
  await page.goto(url.href);
  await loc('[data-chat]').waitFor();
  assert.equal(await loc('[data-chat]').count(), 1);
  assert.match(await loc('#chatPanel').innerText(), /Codex/);
  assert.equal(await loc('[data-follow]').count(), 1001);
  await page.evaluate(() => { window.taskTable = document.querySelector('#table table'); });
  await advance('two', 2);
  assert.ok(await page.evaluate(() => window.taskTable === document.querySelector('#table table')));
  assert.equal(await loc('#cards .run').count(), 1);
  assert.match(await loc('#cards').innerText(), /Провайдер неизвестен/);
  await shot('overview');
  const before = snapshots();
  for (const [host, worker, nested] of [['codex', /Worker/, /Reviewer/], ['claude-code', /Explore/, /Audit/]]) {
    const button = loc('[data-chat][data-host="' + host + '"]');
    const key = await button.getAttribute('data-chat');
    await button.focus();
    await page.keyboard.press('Enter');
    assert.equal(await loc('[data-chat-team]').count(), 2);
    assert.equal(await loc('[data-chat-team]:focus').getAttribute('data-chat-team'), key);
    assert.match(await loc('[data-chat-team]:focus').innerText(), worker);
    assert.match(await loc('[data-chat-team]:focus li li').innerText(), nested);
    assert.doesNotMatch(await loc('#other').innerText(), /DO_NOT_FORWARD/);
    if (host === 'claude-code') await shot('agents');
    await tab('overview');
  }
  assert.equal(snapshots(), before);
  await advance('four', 4);
  await advance('edit', 4);
  assert.ok(!await page.evaluate(() => window.taskTable === document.querySelector('#table table')));
  assert.match(await loc('[data-follow]').first().innerText(), /Проверка обновления/);
  await advance('fault', 3);
  assert.match(await loc('#chatPanel').innerText(), /Claude Code · часть данных недоступна/);
  await advance('stale', 0, 'stale');
  await tab('agents');
  assert.equal(await loc('[data-chat-team]').count(), 0);
  await tab('overview');
  await advance('restore', 4);
  assert.match(await loc('#chatPanel').innerText(), /Ожидает/);
  await tab('queue');
  const box = loc('[data-choose]').first();
  const id = await box.getAttribute('data-choose');
  await box.check();
  await update();
  assert.ok(await box.isChecked());
  await click('#copySelected');
  await page.waitForFunction(value => window.copied === value, id);
  await click('[data-follow]');
  await loc('#back').waitFor();
  assert.ok(await loc('#chatPanel').isHidden());
  await click('#back');
  for (const view of ['events', 'history']) {
    await tab(view);
    assert.ok(await loc('[data-read]').isVisible());
    assert.doesNotMatch(await loc('#other').innerText(), /Research|Design/);
  }
  await tab('overview');
  await advance('empty', 0);
  await tab('agents');
  assert.match(await loc('#other').innerText(), /Нет данных об агентах/);
}

if (require.main === module) browserFixture('chats', check).catch(error => {
  console.error(error.name, error.stack.split('\n').filter(line => line.includes('check-chats.cjs:')));
  process.exitCode = 1;
});
