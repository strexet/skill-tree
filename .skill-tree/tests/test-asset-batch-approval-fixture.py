"""Offline batch decision controls. The recipe and every stage stay read only."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RECIPE = ROOT/'examples/3d/recipes/approval-batch'
SCRIPT = ROOT/'common/scripts/3d-stages.py'


def digest(packet):
    return sha256(json.dumps(packet, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def exercise():
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for path in RECIPE.iterdir():
            if path.name != 'report.json':
                shutil.copyfile(path, work/path.name)
        state = work/'.skill-tree/stages/unrelated.json'
        state.parent.mkdir(parents=True)
        state.write_bytes(b'{"schema":1,"stage":"unchanged"}')
        request = json.loads((work/'request.json').read_text())
        def snapshot():
            return {str(p.relative_to(work)): sha256(p.read_bytes()).hexdigest()
                    for p in work.rglob('*') if p.is_file()}
        outcomes = {}
        def invoke(label, expected, **options):
            (work/'test.json').write_text(json.dumps(dict(request, **options)))
            before = snapshot()
            run = subprocess.run([sys.executable, '-B', SCRIPT, '--root', work, '--run', 'lantern',
                                  'batch-preview', '--input', 'test.json'], capture_output=True, text=True)
            assert snapshot() == before, 'Stage or receiver mutation'
            assert run.returncode in (0, 2), run.stderr
            result = json.loads(run.stdout) if not run.returncode else {}
            actual = result.get('status', 'rejected')
            assert actual == expected, (label, run.stderr, result)
            if result:
                assert not result['authorized'] and not result['advanced']
                assert digest(result['packet']) == result['digest']
            outcomes[label] = dict(expected=expected, actual=actual, unchanged=True)
            return result
        batch = invoke('enumerate', 'pending')
        names = [m['variant'] for m in batch['packet']['members']]
        assert names == ['amber', 'jade']
        answer = dict(digest=batch['digest'], answer='accept')
        invoke('all', 'matched', decision=answer)
        invoke('decline', 'declined', decision=dict(answer, answer='decline'))
        invoke('replay', 'rejected', decision=answer, consumed=[batch['digest']])
        invoke('order', 'rejected', decision=answer, variants=names[::-1])
        invoke('membership', 'rejected', decision=answer, variants=names[:1])
        invoke('duplicate', 'rejected', variants=names*2)
        invoke('foreign', 'rejected', variants=['other'])
        invoke('stage', 'rejected', stage='clay')
        invoke('receiver', 'rejected', receiver='production')
        invoke('permission', 'rejected', authorized=True)
        singles = []
        for name in names:
            single = invoke(name, 'pending', variants=[name])
            assert single['digest'] != batch['digest']
            invoke(name+'-decision', 'matched', variants=[name], decision=dict(answer, digest=single['digest']))
            singles.append(single['digest'])
        catalog = json.loads((work/'catalog.json').read_text())
        catalog['members'][0]['revision'] = 'r3'
        changed = work/'revision.json'
        changed.write_text(json.dumps(catalog))
        invoke('stale-revision', 'rejected', catalog=dict(path=changed.name,
               sha256=sha256(changed.read_bytes()).hexdigest()), decision=answer)
        invoke('single-as-batch', 'rejected', decision=dict(answer, digest=single['digest']))
        file = work/'amber.svg'
        file.write_bytes(b'changed')
        invoke('stale-preview', 'rejected', decision=answer)
        shutil.copyfile(RECIPE/'amber.svg', file)
        (work/'jade.json').unlink()
        invoke('missing-review', 'rejected', decision=answer)
        return dict(batch=batch, individual=singles, outcomes=outcomes)


class Packet(unittest.TestCase):
    def test_decisions(self):
        report = json.loads((RECIPE/'report.json').read_text())
        self.assertEqual(exercise(), report['experiment'])
        for name, fingerprint in report['sources'].items():
            self.assertEqual(sha256((ROOT/name).read_bytes()).hexdigest(), fingerprint, name)


if __name__ == '__main__':
    unittest.main()
