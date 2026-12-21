"""One set of proof mutations through the installer and the Director update reader."""
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]
cases = runpy.run_path(str(CORE/'tests/test-director-package-update.py'))
update = cases['U']


class InstallerParity(unittest.TestCase):
    def record(self, **kw):
        return cases['RetiredPublicationIdleTests']().run_record(**kw)

    def verify(self, rows):
        states = []
        for record, allow in rows:
            state = cases['RetiredPublicationIdleTests']().state(record)
            state.update(format='skill-tree-future', schema=3, tasks=[])
            state['run_registry']['schema'] = 1
            if allow:
                update.assert_idle(state)
            else:
                with self.assertRaises(update.UpdateHold):
                    update.assert_idle(state)
            states.append(state)
        script = """
        const fs = require('fs'), manager = require(process.argv[1]);
        const root = process.cwd(), file = root + '/.skill-tree/documents/future.json';
        fs.mkdirSync('.skill-tree/documents', {recursive:true});
        const data = JSON.parse(fs.readFileSync(0,'utf8'));
        console.log(JSON.stringify(data.map(state => {
          const raw = JSON.stringify(state);
          fs.writeFileSync(file, raw);
          const active = manager.hasActiveOperation(root);
          const refresh = manager.stoppedWorkflow(root);
          if(fs.readFileSync(file,'utf8') !== raw) throw Error('Mutated during inspection');
          return !active && refresh===null;
        })));
        """
        with tempfile.TemporaryDirectory() as root:
            result = subprocess.run(['node', '-e', script, str(CORE/'lib/installation.js')],
                                    cwd=root, input=json.dumps(states), text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout), [allowed for _, allowed in rows])

    def test_retired_publications_and_preserved_terminal_states(self):
        successor = self.record(status='superseded', superseded_by={'publication': 'next.json'})
        direct = self.record(status='superseded')
        direct['delivery']['worktree_cleanup']['attempt']['scope'].update(
            disposition='superseded', archive={'kind': 'remote', 'request_sha256': 'c'*64})
        cancelled = self.record(retired=False, status='cancelled', implementation='cancelled')
        cancelled.update(phase='cancelled', cancellation={'reason': 'stopped'})
        self.verify([(r, True) for r in (self.record(), successor, direct, cancelled,
                                         self.record(retired=False, status='merged', order_completed=True))])

    def test_partial_or_contradictory_evidence_stays_blocked(self):
        rows = [self.record(retired=False), self.record(status='superseded'), self.record(order_completed=True),
                self.record(merge_commit='a'*40), self.record(status='implementation-in-progress')]
        for depth, name, value in [(0,'phase','implement'), (0,'workspace_state','ready'),
                                   (1,'implementation','in-progress'), (2,'status','prepared'),
                                   (3,'merge_commit','a'*40), (3,'disposition','merged'), (3,'archive',None),
                                   (4,'kind','unknown'), (4,'request_sha256','a'*63), (4,'sha256',None)]:
            run = self.record()
            delivery = run['delivery']
            cleanup = delivery['worktree_cleanup']
            scope = cleanup['attempt']['scope']
            [run, delivery, cleanup, scope, scope['archive']][depth][name] = value
            rows.append(run)
        self.verify([(r, False) for r in rows])


if __name__ == '__main__':
    unittest.main()
