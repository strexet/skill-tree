'use strict';

// Disposable browser and Python fixture only. Never print the temporary capability URL.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {join} = require('node:path');
const assert = require('node:assert/strict');
const {setTimeout: delay} = require('node:timers/promises');

async function trial(kind, n, arm, block, smoke) {
  const started = performance.now();
  const child = spawn('python3', ['-B', join(__dirname, 'measure-impact.py'), kind, n, arm],
    {stdio:['pipe','pipe','inherit']});
  const exit = once(child, 'exit');
  const lines = createInterface({input:child.stdout})[Symbol.asyncIterator]();
  async function ask(command) {
    if (command) child.stdin.write(command + '\n');
    const line = await lines.next();
    assert.ok(!line.done, 'Trial exited early');
    return JSON.parse(line.value);
  }
  let browser, page, session, origin;
  const row = {kind,n,arm,block,reads:[],windows:[]};
  const requests = [], errors = [];
  const painted = () => page.evaluate(() => new Promise(resolve =>
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  const refresh = async (label='refresh') => {
    const start = performance.now();
    const res = page.waitForResponse(r => r.url() === origin + '/snapshot/p1');
    await page.evaluate(() => document.getElementById('refresh').click());
    const frame = await (await res).json();
    await page.waitForFunction(([s,v]) => document.body.dataset.status === s &&
      document.body.dataset.version === (v || ''), [frame.status, frame.version]);
    await painted();
    row.reads.push({label,ms:performance.now()-start,status:frame.status,runs:frame.runs.length});
    return frame;
  };
  async function sample() {
    const {processInfo} = await session.send('SystemInfo.getProcessInfo');
    const info = await ask('pids ' + processInfo.map(p => p.id).join(' '));
    return {reader:await ask('sample'), processes:processInfo.map((p,i) =>
      ({id:p.id, type:p.type, cpu:p.cpuTime, io:info[i]})), requests:requests.length};
  }
  async function window(label, action) {
    const before = await sample();
    await action();
    const after = await sample();
    row.windows.push({label,before,after});
    if (label === 'idle' || label === 'hidden') {
      assert.equal(after.requests, before.requests);
      for (const key of ['index','payload','ledger','events']) assert.equal(after.reader[key], before.reader[key]);
    }
  }
  async function history() {
    await page.locator('nav [data-view="history"]').click();
    for (const selector of ['[data-read]', '[data-earlier="history"]']) {
      const start = performance.now();
      const response = page.waitForResponse(r => r.url() === origin + '/history/p1');
      await page.locator(selector).click();
      const result = await (await response).json();
      assert.equal(result.status,'current');
      assert.ok(result.rows.length);
      await painted();
      row.reads.push({label:'history',ms:performance.now()-start,rows:result.rows.length});
    }
    await page.locator('nav [data-view="events"]').click();
    const start = performance.now();
    await page.locator('[data-read]').click();
    await page.locator('.logItem').first().waitFor();
    await painted();
    row.reads.push({label:'events',ms:performance.now()-start});
  }

  try {
    const {url} = await ask();
    row.bootMs = performance.now()-started;
    if (url) {
      origin = new URL(url).origin;
      browser = await chromium.launch({headless:true});
      row.version = browser.version();
      session = await browser.newBrowserCDPSession();
      page = await browser.newPage({viewport:{width:1440,height:940}});
      page.setDefaultTimeout(12000);
      page.on('pageerror', e => errors.push(e.name));
      page.on('request', r => requests.push(new URL(r.url()).origin));
      const opening = kind !== 'window' && await sample();
      const start = performance.now();
      await page.goto(url);
      await page.locator('body[data-status=current]').waitFor();
      await painted();
      row.openMs = performance.now()-start;
      if (opening) row.windows.push({label:'open',before:opening,after:await sample()});
      row.initial = await ask('sample');
      assert.equal(row.initial.index, 1);
      assert.equal(row.initial.ledger + row.initial.events, 0);
      if (arm === 'batch') assert.equal((await ask('connect')).watches,1);
      else assert.equal(row.initial.watches,0);
    }
    if (kind === 'window') {
      await delay(1200);
      await window('idle', () => delay(smoke ? 150 : 300000));
      for (const count of [1,2,4,2,1,0]) {
        await ask('runs ' + count);
        const before = await ask('sample');
        const frame = await refresh('transition');
        const after = await ask('sample');
        assert.equal(after.index-before.index,1);
        assert.equal(after.watches,arm === 'batch' ? 1 : 0);
        assert.deepEqual(frame.runs.map(r => r.provider),['codex','claude-code','gemini-cli','local-host'].slice(0,count));
        assert.equal(await page.locator('#cards .run').count(),count);
        if (count === 4) {
          // A republished queue has a fresh revision but identical panel content.
          const panels = await page.evaluateHandle(() => ['#cards .run','#counts .key',
            '#table tbody tr','#session option','#scope option'].map(s => document.querySelector(s)));
          await window('active', async () => {
            for (let i=0; i<5; i++) {
              await delay(smoke ? 80 : 12000);
              await ask('runs 4');
              await refresh('active');
            }
          });
          assert.ok(await panels.evaluate(nodes => nodes.every(node => node?.isConnected)));
          await panels.dispose();
          const {before:start, after:end} = row.windows.at(-1);
          assert.equal(end.reader.index - start.reader.index, 5);
          assert.equal(end.requests - start.requests, 5);
          await delay(1100);
          row.foreground = await page.evaluate(() => {
            const visible = document.querySelectorAll('#table .spin.onScreen').length;
            const moving = document.getAnimations().filter(a => a.playState === 'running');
            return {visible, names:moving.map(a => a.animationName),
              confirmed:moving.every(a => a.effect.target.matches('#table .spin.onScreen') &&
                a.effect.target.closest('tr')?.querySelector('.tag.live') &&
                a.animationName === 'turn' && a.effect.getTiming().duration === 1200)};
          });
          assert.ok(row.foreground.confirmed && row.foreground.visible > 0);
          assert.equal(row.foreground.names.length, row.foreground.visible);
          // Synthetic visibility event exercises the desktop handler in a headless tab.
          await page.evaluate(() => {
            Object.defineProperty(document,'hidden',{value:true,configurable:true});
            document.dispatchEvent(new Event('visibilitychange'));
          });
          assert.equal((await ask('hide')).watches,0);
          await window('hidden', () => delay(smoke ? 150 : 5000));
          row.moving = await page.evaluate(() => document.getAnimations().filter(a => a.playState === 'running').length);
          assert.equal(row.moving,0);
          await page.evaluate(() => {
            delete document.hidden;
            document.dispatchEvent(new Event('visibilitychange'));
          });
          await ask('show');
          if (arm === 'batch') await ask('connect');
        }
      }
      assert.equal(await page.evaluate(() => document.getAnimations().length),0);
      const start = performance.now();
      await page.reload();
      await page.locator('body[data-status=current]').waitFor();
      await painted();
      row.reloadMs = performance.now()-start;
    } else if (kind === 'idle') {
      if (page) await window('idle', () => delay(1000));
      else await delay(1000);
    } else if (kind === 'outcome') {
      const before = page && await sample();
      await ask('finish');
      if (page) await refresh();
      row.outcome = await ask('result');
      if (page) {
        assert.equal((await refresh('final')).runs.length,0);
        row.windows.push({label:'operation',before,after:await sample()});
      }
    } else {
      const before = page && await sample();
      await ask('write');
      const frame = page && await refresh();
      const result = await ask('drain');
      row.writers = result.writers;
      if (page) {
        const current = f => f.status === 'current' && f.tasks[0].title === result.last;
        row.recovery = !current(frame);
        let last = frame;
        if (row.recovery) last = await refresh('recovery');
        row.oldestMs = row.recovery ? await ask('paint') : result.elapsed;
        assert.ok(current(last));
        assert.equal(last.runs.length,n);
        assert.equal(new Set(last.tasks.map(t => t.id)).size,100);
        assert.equal(await page.locator('#cards .run').count(),n);
        assert.ok(await page.locator('body').innerText().then(t => t.includes(result.last)));
        const after = await sample();
        row.windows.push({label:'write',before,after});
        assert.ok(after.reader.index-before.reader.index <= row.reads.length);
        assert.equal(after.reader.ledger+after.reader.events,0);
        if (kind.startsWith('long')) await window('paging',history);
      }
    }
    if (page) {
      assert.ok(requests.every(host => host === origin));
      assert.deepEqual(errors,[]);
      row.final = await ask('sample');
      const stop = performance.now();
      await page.locator('#stop').click();
      await page.locator('#confirmStop').click();
      await page.locator('body[data-status=stopped]').waitFor();
      assert.equal((await ask('close')).watches,0);
      row.shutdownMs = performance.now()-stop;
    } else await ask('close');
    assert.equal((await exit)[0],0);
    return row;
  } finally {
    child.stdin.end();
    await browser?.close();
    if (child.exitCode === null) child.kill();
    await exit;
  }
}

async function main(mode) {
  if (mode === '--smoke') {
    const row = await trial('window',4,'manual',0,true);
    assert.equal(row.moving,0);
    await trial('long',2,'manual',0,true);
    console.log(JSON.stringify({mode:'smoke',version:row.version,foreground:row.foreground,transitions:row.reads.length}));
    return;
  }
  if (mode === '--windows') {
    console.log(JSON.stringify(await trial('window',4,'manual',0,false)));
    return;
  }
  assert.equal(mode,'--trials');
  const arms = ['off_a','manual','batch','off_b'];
  for (const [kind,n] of [['idle',1],['normal',1],['normal',2],['normal',4],['burst',4],
      ['contended',2],['slow',4],['long',1],['long-repeat',1],['outcome',1]]) {
    for (let b=0;b<(kind==='long-repeat' ? 16 : 8);b++) {
      console.error(kind,n,b);
      for (const offset of [0,1,3,2]) {
        console.log(JSON.stringify(await trial(kind,n,arms[(b+offset)%4],b,false)));
      }
    }
  }
}

main(process.argv[2]).catch(e => {
  console.error(String(e.stack).replace(/#[^\s'"]+/g,'#…'));
  process.exitCode = 1;
});
