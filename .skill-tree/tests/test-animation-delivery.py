"""Rehearse file delivery in an isolated receiver and submit through ArtWorkshop."""
from hashlib import sha256
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

helpers = runpy.run_path(str(Path(__file__).with_name('test-3d-stages.py')))
stages = helpers['stages']
SCENE = 'Assets/Visitor.unity'
LOCAL = 'Assets/Local.prefab'
OTHER = 'notes.txt'


class Receiver:
    def __init__(self, path):
        self.path = path
        (path/'Assets').mkdir(parents=True)
        for key, value in [(LOCAL, b'override'), (OTHER, b'user file'), (SCENE, b'old scene')]:
            (path/key).write_bytes(value)
        self.original = (path/SCENE).read_bytes()

    def inventory(self):
        return {p.relative_to(self.path).as_posix(): sha256(p.read_bytes()).hexdigest()
                for p in self.path.rglob('*') if p.is_file()}

    def apply(self, payload, expected, interrupt=False):
        if self.inventory()[SCENE] != expected:
            return 'conflict'
        dest = self.path/SCENE
        if interrupt:
            dest.write_bytes(payload[:4])
            raise InterruptedError
        dest.write_bytes(payload)
        return 'imported'

    def rehearse(self, payload):
        before = self.inventory()
        events = {}
        previous = before

        def observe(name):
            nonlocal previous
            current = self.inventory()
            changed = sorted(k for k in current.keys() | previous.keys() if current.get(k) != previous.get(k))
            events[name] = dict(files=current, changed=changed)
            previous = current

        self.apply(payload, before[SCENE])
        observe('import')
        after = self.inventory()
        self.apply(payload, after[SCENE])
        observe('repeat')
        (self.path/SCENE).write_bytes(b'uncommitted edit')
        observe('edit')
        result = self.apply(payload, after[SCENE])
        observe('conflict')
        (self.path/SCENE).write_bytes(payload)  # Remove only the injected edit.
        observe('reset')
        (self.path/SCENE).write_bytes(self.original)
        observe('rollback')
        try:
            self.apply(payload, before[SCENE], interrupt=True)
        except InterruptedError:
            observe('partial')
            (self.path/SCENE).write_bytes(self.original)
            observe('recovery')
        return events, result


class Delivery(unittest.TestCase):
    def setUp(self):
        c = self.case = helpers['ArtStages']()
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.receiver = Receiver(c.root/'receiver')
        self.baseline = c.artifact(dict(target='target.test', files=self.receiver.inventory(),
                                         overrides=[LOCAL], destinations={SCENE: 'scene'}))
        original = c.call

        def plan(command, **request):
            if command == 'init':
                request['stages']['delivery']['inputs']['receiver-baseline'] = self.baseline
            return original(command, **request)

        with patch.object(c, 'call', plan):
            c.init('delivery')
        detail = c.through_detail()
        def lock(asset):
            return c.artifact(dict(source=asset, status='passed', blender_build='fixture',
                                   fingerprints=dict.fromkeys(stages.stage_checks.LOCK_SECTIONS, '0'*64)))
        assets = {k: c.artifact(k.encode()) for k in ('blend', *c.plan['texture']['shots'])}
        texture = c.submit(c.begin('texture'), {'baseline-lock': lock(detail['candidate']['artifacts']['blend']),
                                                'candidate-lock': lock(assets['blend'])}, artifacts=assets)
        c.review(texture)
        c.approve(texture)
        exported = c.control_import(c.begin('export'))
        artifacts = {key: c.artifact(key.encode()) for key in c.plan['unity']['shots']}
        artifacts['scene'] = c.artifact(b'fixture scene', 'unity')
        receipt = c.artifact(dict(scene=artifacts['scene'], export=exported['candidate']['artifacts']['export'],
                                  target='target.test', opened=True, preview=artifacts['front'], controls=[],
                                  open_instructions='Open scene', unresolved=[]))
        unity = c.submit(c.begin('unity'), {'scene-receipt': receipt}, artifacts=artifacts)
        c.review(unity)
        c.approve(unity)

    def exercise(self, fault=None, revision='r1'):
        c = self.case
        a = c.begin('delivery')
        packet = a['packet']
        scene = packet['supplied']['unity']['scene']
        events, outcome = self.receiver.rehearse((c.root/scene['path']).read_bytes())
        self.assertEqual(outcome, 'conflict')
        record = dict(target=packet['target'], packet=stages.digest(packet), attempt=a['id'],
                      revision=revision, events=events, outcome=outcome)
        if fault:
            fault(record)
        pin = c.artifact(record)
        observations = dict(rollback=True, repeat_import=True, local_edits_preserved=True, conflict_detected=True)
        return c.submit(a, observations, revision, {'delivery': pin})

    def test_inventory_and_stale_baseline(self):
        self.assertEqual(self.exercise()['status'], 'accepted')
        self.assertEqual(self.case.call('inspect')['stages']['delivery'], 'accepted')
        (self.case.root/self.baseline['path']).write_bytes(b'stale')
        self.assertEqual(self.case.call('inspect')['stages']['delivery'], 'stale')

    def test_missing_receipt_and_tampered_output(self):
        c = self.case
        flags = dict(rollback=True, repeat_import=True, local_edits_preserved=True, conflict_detected=True)
        invalid = c.submit(c.begin('delivery'), flags)
        self.assertEqual(invalid['status'], 'repair')
        c.repair(invalid, 'capture', c.artifact(dict(control='recapture')))
        valid = self.exercise(revision='new')
        self.assertEqual(valid['status'], 'accepted')
        (c.root/valid['candidate']['artifacts']['delivery']['path']).write_bytes(b'swapped')
        self.assertEqual(c.call('inspect')['stages']['delivery'], 'stale')

    def test_missing_or_mismatched_evidence(self):
        def replace(step, path):
            return lambda r: r['events'][step]['files'].update({path: 'c'*64})
        faults = [lambda r: r.clear(), lambda r: r.update(target='other'), lambda r: r.update(packet='0'*64),
                  lambda r: r.update(attempt='stale'), lambda r: r.update(revision='foreign'),
                  lambda r: r.update(outcome='imported'), lambda r: r['events'].pop('recovery'),
                  lambda r: r['events']['import'].update(changed=[]), replace('import', SCENE),
                  replace('repeat', LOCAL), replace('repeat', SCENE), replace('edit', OTHER),
                  replace('conflict', SCENE), replace('reset', LOCAL), replace('rollback', OTHER),
                  replace('partial', LOCAL), replace('recovery', SCENE),
                  lambda r: r['events']['repeat']['files'].pop(OTHER),
                  lambda r: r['events'].update(partial=r['events']['rollback'])]
        for i, fault in enumerate(faults):
            result = self.exercise(fault, 'bad'+str(i))
            self.assertEqual(result['status'], 'repair', i)
            self.assertIn('technical-preserved-overrides', result['failures'])
            self.case.repair(result, 'rehearse-'+str(i), self.case.artifact(dict(index=i)))
        self.assertEqual(self.exercise(revision='fixed')['status'], 'accepted')


if __name__ == '__main__':
    unittest.main()
