const assert = require('node:assert/strict');
const test = require('node:test');
const { receivers } = require('./fixtures/art-handoff/receivers');

test('standalone reference packets survive clean installs and catalog upgrades', async t => {
  const results = await receivers(t);
  assert.deepEqual(results.map(r => [r.flavor, r.mode]),
    ['general', 'web', 'unity', 'director'].flatMap(flavor => [[flavor, 'clean'], [flavor, 'upgrade']]));
  for (const result of results) {
    assert.equal(result.verified, true);
    assert.deepEqual(result.operations, ['create', 'stylize', 'edit', 'review']);
    assert.deepEqual(result.assemblies, ['location', 'character']);
    assert.equal(result.simpleProp, 'building');
    assert.equal(result.reuse, 'reuse');
    assert.equal(result.stale, 'stale');
    assert.equal(result.missing, 'correction');
    assert.equal(result.unavailable, 'blocked');
  }
});
