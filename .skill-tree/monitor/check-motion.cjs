'use strict';

const assert = require('node:assert/strict');
const {flowBounds} = require('./desktop.js');
const {browserFixture} = require('./check-sessionmap.cjs');

function bounds() {
  // Even a perfectly horizontal stroke needs height. Leave space for round caps.
  assert.deepEqual(flowBounds(20, 50, 80, 50, 50), {x:17, y:47, width:66, height:6});
  assert.deepEqual(flowBounds(20, 95, 80, 5, 50), {x:17, y:2, width:66, height:96});
  // Stacked cards use an elbow outside both ports.
  assert.deepEqual(flowBounds(20, 5, 20, 105, 5), {x:2, y:2, width:21, height:106});
}

async function exercise({page, loc, update, change, url, snapshots, shot}) {
  const cards = loc('#cards');
  const hide = hidden => page.evaluate(value => {
    if (value) Object.defineProperty(document, 'hidden', {value:true, configurable:true});
    else delete document.hidden;
    document.dispatchEvent(new Event('visibilitychange'));
  }, hidden);
  const scroll = ratio => cards.evaluate((el, n) => {
    el.scrollTop = n * el.querySelector('.mapCanvas').offsetHeight;
  }, ratio);
  const travel = (moving, short) => page.waitForFunction(([expected, composite]) => {
    const map = document.querySelector('#cards .mapCanvas.onScreen');
    const path = map?.querySelector('path.flow');
    if (!path || path.classList.contains('composite') !== composite) return false;
    const motions = map.getAnimations({subtree:true}).filter(a => (a.animationName || a.id) === 'travel');
    return motions.length && motions.every(a => a.effect.getTiming().duration === 4000 &&
      a.playState === (expected ? 'running' : 'paused'));
  }, [moving, short]);
  // The unmodified four-run fixture has a short link with composited marks.
  await page.goto(url.href);
  await travel(true, true);
  await loc('[data-filter=Pending]').click();
  await scroll(.9);
  await travel(false, true);
  await hide(true);
  assert.equal(await loc('.highlight').count(), 0);
  await hide(false);
  await travel(false, true);
  await scroll(0);
  await travel(true, true);
  assert.equal(snapshots(), 1);
  // Stretch just the Codex team. The director sits half way down the map.
  await page.route('**/snapshot/*', async route => {
    const response = await route.fetch();
    const frame = await response.json();
    const chat = frame.chats?.find(c => c.provider === 'codex');
    if (chat) {
      chat.agents = Array.from({length:26}, (_, i) =>
        ({name:'Agent ' + (i + 1), state:i ? 'finished' : 'working', children:[]}));
      chat.count = chat.agents.length;
    }
    await route.fulfill({response, json:frame});
  });
  await update();
  await travel(true, false);
  // Only a sliver of the card remains. The link still crosses the panel.
  await cards.evaluate(el => {
    const bottom = el.querySelector('.working').getBoundingClientRect().bottom;
    el.scrollTop += bottom - el.getBoundingClientRect().top - 4;
  });
  await page.waitForFunction(() => {
    const card = document.querySelector('#cards .working.onScreen');
    const motions = card?.getAnimations({subtree:true});
    return motions?.length === 2 && motions.every(a => a.playState === 'paused');
  });
  await travel(true, false);
  await scroll(.22);
  const crossing = () => page.waitForFunction(() => {
    const panel = document.querySelector('#cards').getBoundingClientRect();
    const path = document.querySelector('#cards .flow').getBoundingClientRect();
    return path.top < panel.top && path.bottom > panel.bottom;
  });
  await crossing();
  await travel(true, false);
  await shot('crossing');
  const clock = () => loc('#cards .flow').first().evaluate(path =>
    document.timeline.currentTime - path.getAnimations()[0].currentTime);
  const phase = await clock();
  await scroll(.68);
  await travel(false, false);
  await page.waitForFunction(() => !document.getAnimations().some(a => a.playState === 'running'));
  await shot('clipped');
  await page.waitForTimeout(350);
  await scroll(.22);
  await crossing();
  await travel(true, false);
  assert.ok(Math.abs((await clock()) - phase) < 100, 'Resume on the original timeline');
  await scroll(.68);
  await travel(false, false);
  await hide(true);
  await hide(false);
  await travel(false, false);
  await page.setViewportSize({width:1520, height:990});
  await travel(false, false);
  await page.emulateMedia({reducedMotion:'reduce'});
  await page.waitForFunction(() => !document.getAnimations().length);
  await page.emulateMedia({reducedMotion:'no-preference'});
  await travel(false, false);
  await scroll(0);
  await travel(true, false);
  await loc('[data-mode=list]').click();
  const listMoves = () => page.waitForFunction(() => {
    const motions = document.querySelector('#cards .flat .working')?.getAnimations({subtree:true});
    return motions?.length === 2 && motions.every(a => a.playState === 'running');
  });
  await listMoves();
  assert.equal(await loc('.wires,.highlight').count(), 0);
  await scroll(.68);
  await page.waitForFunction(() => !document.getAnimations().some(a => a.playState === 'running'));
  await scroll(0);
  await listMoves();
  await loc('[data-mode=cards]').click();
  await travel(true, false);
  assert.equal(snapshots(), 2);
  await change('partial');
  await update('stale');
  assert.equal(await loc('.flow,.highlight,.spin').count(), 0);
  await change('4');
  await update();
  await travel(true, false);
}

bounds();
if (!process.argv.includes('--unit')) {
  browserFixture('cpu', exercise).catch(error => { console.error(error); process.exitCode = 1; });
}
