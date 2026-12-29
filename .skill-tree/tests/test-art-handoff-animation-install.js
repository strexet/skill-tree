const assert = require('node:assert/strict');
const fs = require('node:fs');
const {join} = require('node:path');
const test = require('node:test');

test('standalone animation receivers replay source evidence and upgrades', async t => {
  const file = join(__dirname, 'fixtures/art-handoff/animation.js');
  assert.ok(fs.existsSync(file), 'Require installed animation and playback controls');
  const results = await require(file).receivers(t);
  assert.deepEqual(results.map(x => [x.flavor, x.mode]),
    ['general','web','unity','director'].flatMap(f => [[f,'clean'],[f,'upgrade']]));
  for (const row of results) {
    assert.equal(row.verified, true);
    assert.equal(row.motion, 'accepted');
    assert.equal(row.modified, 'stale');
    assert.equal(row.correction, 'review');
    assert.equal(row.footage, true);
    assert.equal(row.state, 'checked');
    assert.equal(row.sprites, 6);
    assert.equal(row.media, 6);
  }
});
