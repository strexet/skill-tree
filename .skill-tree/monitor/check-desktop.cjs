'use strict';

const assert = require('node:assert/strict');
const {observe, inspect} = require('./desktop.js');

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {randomUUID} = require('node:crypto');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {performance} = require('node:perf_hooks');
const {setTimeout: delay} = require('node:timers/promises');

function selection() {
  const sample = n => ({
    status: 'current',
    runs: Array.from({length: n}, (_, i) => ({id: 'same-prefix-' + i})),
    tasks: Array.from({length: n}, (_, i) => ({owner: 'same-prefix-' + i, title: 'work ' + i}))
  });
  let state = observe({}, sample(0));
  for (const n of [1, 2, 4, 6, 2, 1, 0]) {
    state = observe(state, sample(n));
    assert.equal(state.multiple, n > 1);
    if (!state.pin) state.pin = inspect(state.frame, 'same-prefix-0');
    assert.equal(state.pin.run.id, 'same-prefix-0');
    assert.equal(state.pin.tasks.length, 1);
    assert.equal(state.pin.retired, n === 0);
  }
  state = observe({}, sample(4));
  state.pin = inspect(state.frame, 'same-prefix-3');
  assert.equal(observe(state, {...sample(0), status: 'stale'}).pin.retired, false);
  assert.equal(inspect({...sample(4), status: 'stale'}, 'same-prefix-3'), null);
  const next = observe(state, sample(1));
  assert.equal(next.pin.retired, true);
  assert.equal(next.pin.tasks[0].title, 'work 3');
  assert.equal(observe(next, sample(4)).pin.retired, false);
  assert.equal(observe({}, sample(1)).pin, undefined);
}

function fixture(folder, name, ids) {
  const root = path.join(folder, name);
  const documents = path.join(root, '.skill-tree', 'documents');
  const qid = 'Q-' + randomUUID();
  fs.mkdirSync(documents, {recursive:true});
  fs.mkdirSync(path.join(root, '.git'));
  const save = (file, data) => fs.writeFileSync(file, JSON.stringify(data));
  save(path.join(root, '.git', 'skill-tree-runtime.json'), {
    schema:1, queue_id:qid, canonical_root:root, worktrees:{}
  });
  fs.writeFileSync(path.join(documents, 'future.md'), '');
  const titles = [
    'Проверить сборку приложения', 'Добавить поиск по проектам', 'Обновить экран статистики',
    'Подготовить набор иконок', 'Проверить подключение', 'Собрать отчёт по тестам',
    'Согласовать сценарии для импорта', 'Обновить справку о командах'
  ];
  const tasks = Array.from({length:100}, (_, i) => ({
    id: (i < 38 ? 'T-' : 'P-') + randomUUID(), line:i + 1,
    title:titles[i] || 'Задача ' + i, status:i < 38 ? 'Ready' : 'Pending',
    priority:i < 38 ? 100 - i : null
  }));
  let revision = 0;
  function publish(count, title = titles[0]) {
    const runs = {}, claims = {}, event_sequences = {}, task_progress = {};
    tasks[0].title = title;
    revision++;
    ids.forEach((id, i) => {
      const current = i < count;
      const task = tasks[i].id;
      runs[id] = {id, phase:current ? i === 2 ? 'paused' : 'implement' : 'completed',
        admitted_task_ids:[task], current_task_id:current ? task : null};
      event_sequences[id] = revision;
      if (current) {
        claims[task] = id;
        task_progress[task] = {stage:'implementing', run_id:id};
      }
    });
    const next = path.join(documents, 'next.json');
    save(next, {format:'skill-tree-future', schema:3, active_run:null, task_progress, tasks,
      source_hash:'0'.repeat(64), run_registry:{schema:1, queue_id:qid, runs, claims, event_sequences}});
    const t = performance.now();
    fs.renameSync(next, path.join(documents, 'future.json'));
    return t;
  }
  return {root, qid, publish, marker:path.join(root, '.skill-tree', '.transaction.json')};
}

async function exercise() {
  const engine = process.env.BROWSER_ENGINE || 'webkit';
  assert.ok(['webkit', 'chromium', 'firefox'].includes(engine));
  const playwright = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
  const output = process.env.MONITOR_OUTPUT;
  const temp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'monitor-')));
  let server, browser, done;
  try {
    const ids = Array.from({length:6}, () => 'WR-' + randomUUID());
    const a = fixture(temp, 'Orbit', ids), b = fixture(temp, 'Маяк', ids);
    a.publish(0);
    const labels = ['OpenAI Codex', 'Claude Code', 'Gemini CLI', 'Console', null, 'Codex'];
    const hosts = labels.map((p, i) => [a.qid, ids[i], p]);
    server = spawn('python3', ['-B', '-u', '-c', [
      'import sys, json',
      'from serve import create_server',
      'from identity import Run, HostEvidence',
      'hosts = [HostEvidence(Run(q, r), "host", p) for q,r,p in json.loads(sys.argv[3])]',
      'server = create_server(sys.argv[1:3], hosts=hosts)',
      'print(server.origin + "/#" + server.key, flush=True)',
      'server.run()'
    ].join('\n'), a.root, b.root, JSON.stringify(hosts)], {cwd:__dirname, stdio:['ignore','pipe','inherit']});
    done = once(server, 'exit');
    const line = await Promise.race([once(server.stdout, 'data'), done.then(() => null)]);
    assert.ok(line, 'server did not start');
    const url = new URL(String(line[0]).trim());
    browser = await playwright[engine].launch({headless:true,
      executablePath:process.env.BROWSER_EXECUTABLE || undefined});
    const page = await browser.newPage({viewport:{width:1440, height:940}});
    page.setDefaultTimeout(5000);
    const requests = [], errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', req => {
      const location = new URL(req.url());
      if (location.origin !== url.origin) errors.push('non-local request');
      if (location.pathname.startsWith('/snapshot/')) requests.push(location.pathname);
    });
    const loc = s => page.locator(s);
    const click = s => loc(s).click();
    const status = s => loc('body[data-status="' + s + '"]').waitFor({state:'attached'});
    const frame = () => page.evaluate(() => new Promise(resolve =>
      requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    async function refresh(next = 'current') {
      const found = page.waitForRequest(r => new URL(r.url()).pathname.startsWith('/snapshot/'));
      await page.evaluate(() => document.getElementById('refresh').click());
      await found;
      await status(next);
    }
    const screenshot = async name => {
      if (output) await page.screenshot({path:path.join(output, name + '.png'), fullPage:true});
    };
    await page.goto(url.origin);
    await status('unavailable');
    assert.equal(requests.length, 0);
    assert.equal(await loc('#refresh').isEnabled(), false);
    await page.goto('about:blank');
    await page.goto(url.href);
    await status('current');
    assert.equal(new URL(page.url()).hash, '');
    assert.equal(await loc('#session').isVisible(), false);
    assert.match(await loc('#cards').innerText(), /Нет открытых/);
    assert.equal(requests.length, 1);
    a.publish(1);
    await refresh();
    assert.equal(await loc('.run.single').count(), 1);
    assert.equal(await loc('#session').isVisible(), false);
    await screenshot('single');
    await loc('.run').focus();
    for (const n of [2, 4, 6]) {
      a.publish(n);
      await refresh();
      assert.equal(await loc('#session').isVisible(), true);
      assert.equal(await loc('.run').count(), n);
      assert.equal(await loc('.run:focus').getAttribute('data-run'), ids[0]);
      assert.equal(await loc('td .spin').count(), n < 3 ? n : n - 1);
      if (n === 4) {
        await page.evaluate(() => document.activeElement.blur());
        await screenshot('desktop');
        await loc('.run').first().focus();
      }
    }
    for (const label of ['Codex', 'Claude Code', 'Gemini CLI', 'Console', 'Провайдер неизвестен']) {
      assert.ok((await loc('#cards').innerText()).includes(label));
    }
    await loc('#session').selectOption(ids[3]);
    assert.equal(await loc('tbody tr').count(), 1);
    assert.equal(await loc('td code').last().getAttribute('title'), ids[3]);
    for (const n of [2, 1, 0]) {
      a.publish(n);
      await refresh();
      assert.equal(await loc('.run.inactive').getAttribute('data-run'), ids[3]);
      assert.equal(await loc('#session').isVisible(), n > 1);
      assert.equal(await loc('#table .spin').count(), 0);
      assert.match(await loc('#table').innerText(), /набор иконок/);
    }
    await click('#back');
    a.publish(4);
    await refresh();
    const before = requests.length;
    await click('[data-mode="list"]');
    await click('[data-mode="cards"]');
    await click('.run[data-provider="claude-code"]');
    assert.equal(await loc('tbody tr').count(), 1);
    await click('#back');
    await click('[data-open="queue"]');
    await click('[data-filter="Pending"]');
    assert.equal(await loc('tbody tr').count(), 62);
    await loc('#query').fill('Задача');
    assert.equal(await loc('tbody tr').count(), 62);
    await loc('#table').evaluate(t => t.scrollTop = 320);
    assert.equal(before, requests.length);
    a.publish(6);
    await refresh();
    assert.equal(await loc('#table').evaluate(t => t.scrollTop), 320);
    assert.equal(await loc('#query:focus').inputValue(), 'Задача');
    await loc('#query').fill('');
    await click('[data-filter="all"]');
    for (const tab of ['agents', 'events', 'history']) {
      await click('nav [data-view="' + tab + '"]');
      assert.ok(await loc('#other').isVisible());
      assert.equal(await loc('.run:visible').count(), 0);
    }
    await click('nav [data-view="overview"]');
    assert.equal(requests.length, before + 1);
    assert.equal(errors.length, 0, errors.join(' '));

    const drag = async (selector, dx, dy) => {
      const box = await loc(selector).boundingBox();
      const x = box.x + box.width / 2, y = box.y + box.height / 2;
      await page.mouse.move(x, y);
      await page.mouse.down();
      await page.mouse.move(x + dx, y + dy, {steps:7});
      await page.mouse.up();
    };
    await drag('.split.wide', -120, 0);
    assert.ok(Number(await loc('.split.wide').getAttribute('aria-valuenow')) < 62);
    await loc('.split.tall').press('ArrowUp');
    assert.equal(await loc('.split.tall').getAttribute('aria-valuenow'), '58');
    await drag('#runs .grip', 980, 90);
    assert.equal(await loc('#runs').getAttribute('data-slot'), '1');
    await click('#runs .expand');
    assert.equal(await loc('#tasks').isVisible(), false);
    await click('#runs .expand');
    await refresh();
    assert.equal(await loc('#runs').getAttribute('data-slot'), '1');
    await loc('#runs .grip').press('Enter');
    assert.equal(await loc('#runs').getAttribute('data-slot'), '2');
    await click('#reset');
    assert.equal(await loc('#runs').getAttribute('data-slot'), '0');
    assert.equal(await loc('.split.wide').getAttribute('aria-valuenow'), '66');
    assert.equal(await loc('.split.tall').getAttribute('aria-valuenow'), '60');

    fs.writeFileSync(a.marker, '{}');
    await refresh('stale');
    assert.equal(await loc('.spin').count(), 0);
    assert.equal(await loc('.run[data-provider="codex"]').count(), 0);
    fs.unlinkSync(a.marker);
    await refresh();
    await page.route('**/snapshot/p1', r => r.abort(), {times:1});
    await refresh('stale');
    await refresh();
    await loc('#project').selectOption('p2');
    await status('unavailable');
    assert.equal(await loc('.run').count(), 0);
    assert.equal(await loc('table').count(), 0);
    b.publish(1, 'Работа над вторым проектом');
    await refresh();
    assert.match(await loc('#cards').innerText(), /вторым проектом/);
    assert.doesNotMatch(await loc('#cards').innerText(), /Codex/);
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    await page.route('**/snapshot/p1', async r => { await gate; await r.continue(); }, {times:1});
    await loc('#project').selectOption('p1');
    await status('loading');
    assert.equal(await loc('#refresh').isEnabled(), false);
    await loc('#project').selectOption('p2');
    release();
    await status('current');
    assert.match(await loc('#cards').innerText(), /вторым проектом/);
    await loc('#project').selectOption('p1');
    await status('current');
    const idle = requests.length;
    await page.evaluate(() => {
      Object.defineProperty(document, 'hidden', {configurable:true, value:true});
      document.dispatchEvent(new Event('visibilitychange'));
      document.querySelector('#refresh').click();
    });
    assert.equal(await loc('.spin').first().evaluate(s => getComputedStyle(s).animationPlayState), 'paused');
    await delay(550);
    await page.evaluate(() => {
      delete document.hidden;
      document.dispatchEvent(new Event('visibilitychange'));
    });
    assert.equal(requests.length, idle);
    await page.emulateMedia({reducedMotion:'reduce'});
    assert.equal(await loc('.spin').first().evaluate(s => getComputedStyle(s).animationName), 'none');
    await page.setViewportSize({width:390, height:844});
    assert.equal(await loc('.split.wide').isVisible(), false);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.ok(await page.evaluate(() => document.querySelector('.search').getBoundingClientRect().bottom
      <= document.querySelector('#table').getBoundingClientRect().top));
    await screenshot('narrow');
    await page.setViewportSize({width:1440, height:940});
    await page.emulateMedia({reducedMotion:'no-preference'});
    await page.reload();
    await status('current');

    // The test driver models a 500 ms batch. No product watcher is connected.
    const timings = [];
    const p95 = values => +values.sort((x, y) => x - y)[Math.ceil(values.length * .95) - 1].toFixed(2);
    for (const n of [1, 2, 4, 6]) {
      const manual = [], oldest = [], newest = [];
      const start = requests.length;
      for (let j = 0; j < 5; j++) {
        const name = 'Контроль ' + n + '-' + j + '-';
        const first = a.publish(n, name + 0);
        let last;
        for (let i = 1; i < 5; i++) {
          await delay(25);
          last = a.publish(n, name + i);
        }
        await delay(Math.max(0, first + 500 - performance.now()));
        const trigger = performance.now();
        await refresh();
        await frame();
        const end = performance.now();
        assert.equal(await loc('.run').count(), n);
        assert.equal(await loc('.runText > span').first().innerText(), name + 4);
        manual.push(end - trigger);
        oldest.push(end - first);
        newest.push(end - last);
      }
      assert.equal(requests.length - start, 5);
      timings.push({runs:n, manual:p95(manual), oldest:p95(oldest), newest:p95(newest)});
    }
    await click('#stop');
    await click('#shutdown button[autofocus]');
    await click('#stop');
    await click('#confirmStop');
    await status('stopped');
    assert.equal(await loc('.run').count(), 0);
    const exit = await Promise.race([done, delay(5000, null, {ref:false})]);
    assert.ok(exit, 'monitor did not exit');
    assert.equal(exit[0], 0);
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({engine, version:browser.version(), samples:5, p95_ms:timings}));
  } finally {
    if (server?.exitCode === null) server.kill();
    if (browser) await browser.close();
    if (done) await done;
    fs.rmSync(temp, {recursive:true, force:true});
  }
}

selection();
if (!process.argv.includes('--model')) exercise().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
