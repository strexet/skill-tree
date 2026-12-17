'use strict';

// Independent loopback server and disposable browser context. Never attach to a user profile.
const assert = require('node:assert/strict');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {createInterface} = require('node:readline');
const {once} = require('node:events');
const {setTimeout: delay} = require('node:timers/promises');

async function browserFixture(name, exercise) {
  const pw = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
  const engine = process.env.BROWSER_ENGINE || 'webkit';
  const child = spawn('python3', ['-B', path.join(__dirname, '../tests/test-monitor-' + name + '.py'), '--fixture'],
    {stdio:['pipe','pipe','inherit']});
  const lines = createInterface({input:child.stdout})[Symbol.asyncIterator]();
  const exit = once(child, 'exit');
  let browser;
  try {
    const url = new URL((await lines.next()).value);
    const change = async cmd => {
      child.stdin.write(cmd + '\n');
      assert.equal((await lines.next()).value, 'ok');
    };
    browser = await pw[engine].launch({headless:true, executablePath:process.env.BROWSER_EXECUTABLE || undefined});
    const page = await browser.newPage({viewport:{width:1440, height:940}});
    page.setDefaultTimeout(5000);
    const errors = [], requests = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', r => requests.push(new URL(r.url())));
    const shot = async title => {
      if (process.env.MONITOR_OUTPUT) {
        await page.screenshot({path:path.join(process.env.MONITOR_OUTPUT, title + '.png')});
      }
    };
    const snapshots = () => requests.filter(url => url.pathname.startsWith('/snapshot/')).length;
    const loc = s => page.locator(s);
    const update = async (status = 'current') => {
      const response = page.waitForResponse(r => new URL(r.url()).pathname.startsWith('/snapshot/'));
      await loc('#refresh').click();
      await response;
      await loc('body[data-status="' + status + '"]').waitFor();
    };
    await exercise({page, loc, update, change, url, shot, snapshots});
    const last = snapshots();
    await delay(700);
    assert.equal(snapshots(), last);
    assert.deepEqual(errors, []);
    assert.ok(requests.every(r => r.origin === url.origin && !r.search));
    await loc('#stop').click();
    await loc('#confirmStop').click();
    await loc('body[data-status="stopped"]').waitFor();
    console.log(JSON.stringify({engine, snapshots:last, errors, idleRequests:0}));
  } finally {
    await browser?.close();
    child.stdin.end();
    if (child.exitCode === null) child.kill();
    await exit;
  }
}

async function check({page, loc, update, change, url, shot, snapshots}) {
  const start = performance.now();
  await page.goto(url.href);
  await loc('.run').first().waitFor();
  const opened = performance.now();
  assert.equal(await loc('.run').count(), 6);
  assert.match(await loc('.run').first().innerText(), /Нужен ответ/);
  assert.equal(await loc('.run[data-provider="claude-code"]').count(), 1);
  await shot('combined');
  await loc('.run').first().click();
  assert.equal(await loc('#cards .branch .agent').count(), 2);
  assert.equal(await loc('#cards .agent .spin').count(), 1);
  const worker = loc('#cards .agent').filter({hasText:'worker'});
  await worker.click();
  assert.match(await loc('.inspection').innerText(), /Claude Code/);
  await loc('[data-mode="list"]').click();
  assert.equal(await loc('.flat .agent').count(), 3);
  assert.equal(await loc('.agent[aria-pressed=true]').count(), 1);
  await loc('[data-mode="cards"]').click();
  await shot('map');
  await loc('[data-view="agents"]').click();
  assert.equal(await loc('#other article').count(), 6);
  assert.equal(await loc('#other .agent').count(), 8);
  await loc('#other [data-target]').first().click();
  assert.equal(snapshots(), 1);
  await page.emulateMedia({reducedMotion:'reduce'});
  assert.equal(await loc('.agent .spin').evaluate(el => el.getAnimations().length), 0);
  await change('busy');
  await update('stale');
  assert.equal(await loc('.spin').count(), 0);
  await change('free');
  await update();
  await change('age');
  await update();
  assert.equal(await loc('#cards .spin').count(), 0);
  assert.match(await loc('#cards').innerText(), /Нет сигнала/);
  await change('finish');
  await update();
  assert.match(await loc('#runTitle').innerText(), /Последний снимок/);
  await loc('#back').click();
  assert.equal(await loc('.run').count(), 5);
  await page.setViewportSize({width:390, height:844});
  await loc('.run').first().click();
  await shot('narrow');
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  console.log(JSON.stringify({firstDesktopMs:Math.round(opened-start), tasks:256, sessions:6, workersAndSupervisors:8}));
}

module.exports = {browserFixture};
if (require.main === module) browserFixture('sessionmap', check).catch(e => { console.error(e); process.exitCode = 1; });
