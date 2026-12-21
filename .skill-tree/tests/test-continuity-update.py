"""Successive real releases must not strand a registered Director assignment."""
import json
from pathlib import Path
import runpy
import unittest

helpers = runpy.run_path(str(Path(__file__).with_name('test-automatic-update.py')))
fixture, U, wf, ws = (helpers[k] for k in ('fixture', 'U', 'wf', 'ws'))


class RepeatedUpdates(fixture.UpdateTransactionFixture):
    request = helpers['AutomaticUpdate'].request

    def next_release(self, name, version):
        pin, _ = fixture.qualification.build_candidate(self.shared, self.shared/name, fixture.CORE, version)
        original = self.shared/'candidate-remote.git'
        replaced = self.shared/(name+'-previous.git')
        incoming = self.shared/(name+'-remote.git')
        original.rename(replaced)
        self.addCleanup(replaced.rename, original)
        incoming.rename(original)
        self.addCleanup(original.rename, incoming)
        self.inputs = {**pin, 'projects': ['child']}

    def test_idle_and_paused_plans_cross_releases_with_exact_receipts(self):
        runner = fixture.load(Path(U.__file__).with_name('director-run.py'))
        runner.D = U.D
        owner = self.registry._load()[0]['areas']['child']
        frozen = U.fingerprint(self.child/U.PROFILE)
        spec = dict(role=owner['role'], capability='core-task', area={**owner, 'qualification': {'profile_sha256': frozen}})
        engine = runner.DirectorRun(self.registry, None, lambda assignment, **kwargs: self.child)
        runs = self.service/'.skill-tree/director/runs'
        runs.mkdir(parents=True, exist_ok=True)
        idle, paused = wf.identity('DR'), wf.identity('DR')
        states = {}
        for run, phase, digest in [(idle, 'running', 'b'*64), (paused, 'paused', 'd'*64)]:
            states[run] = dict(schema=1, director_run_id=run, assignments={'a': dict(dispatches={}, questions={})},
                               plan_sha256=digest, phase=phase)
            ws.atomic(runs/(run.lower()+'.json'), states[run])
        original = {p: p.read_bytes() for p in (*runs.glob('*.json'), self.child/U.STATE, self.child/U.FUTURE)}
        view = self.run_update('activity', {})
        proof = {'director': dict(checkpoint=view['checkpoint'], participants=[idle],
                                  evidence='Isolated fixture with zero dispatch, no workers and stable records')}
        chain = []
        for i in range(3):
            if i:
                self.next_release('patch'+str(i), '0.'+str(16+i)+'.0')
            result = self.request(static=proof, complete=['child'])
            self.assertEqual(result['status'], 'completed', str(result.get('error'))[:250])
            self.assertIn(paused, result['paused_before'])
            self.assertEqual(result['resumed'], [])
            self.assertEqual({p: p.read_bytes() for p in original}, original)
            operation = result['operation_id']
            chain.append(operation)
            for state in states.values():
                self.assertEqual(engine._automatic_operation(state, spec), operation)
                self.assertEqual(engine._area_for_run(state, spec), self.child)
            if not i:
                # The single-hop contract also handles earlier approvals without a chain.
                self.assertEqual(engine._profile_transition(spec, self.child, operation)['before'], frozen)

        # A caller with separate authority to continue still uses the original plan.
        continued = dict(states[paused], phase='running')
        self.assertEqual(engine._area_for_run(continued, spec), self.child)
        validate = lambda: engine._profile_transition(spec, self.child, operation, state=continued)
        transition = validate()
        self.assertEqual((transition['before'], transition['after']), (frozen, U.fingerprint(self.child/U.PROFILE)))
        for foreign in [dict(continued, plan_sha256='e'*64), dict(continued, director_run_id=wf.identity('DR'))]:
            with self.assertRaises(U.D.DirectorError):
                engine._profile_transition(spec, self.child, operation, state=foreign)
        with self.assertRaises(U.D.DirectorError):
            engine._profile_transition(spec, self.child, operation)
        for link in chain[:-1]:
            folder = U.job_dir(self.service, link)
            native = U.native_id(link, 'child')
            receipt = self.child/'.skill-tree/artifacts/setup-operations'/(native+'.json')
            control = U.load_control(self.service, link)
            job = U.journal(self.service, link)
            self.assertEqual(job['plan']['director_runs'][paused], continued['plan_sha256'])
            def unauthorized():
                U.retain(self.service, dict(control, outcome='cancelled'), 'cancelled')
            def replaced_owner():
                U.persist(self.service, dict(job, owner={**job['owner'], 'device': -1}))
            for path, mutate in [(receipt, receipt.unlink), (receipt, lambda: receipt.write_bytes(receipt.read_bytes()+b' ')),
                                 (folder/'journal.json', replaced_owner), (folder/'request.json', unauthorized),
                                 (folder/'journal.json', (folder/'journal.json').unlink),
                                 (folder/'request.json', (folder/'request.json').unlink)]:
                raw = path.read_bytes()
                try:
                    mutate()
                    with self.assertRaises(U.D.DirectorError, msg=str(path)):
                        validate()
                finally:
                    path.write_bytes(raw)
            self.assertEqual(validate(), transition)
        latest = self.child/U.PROFILE
        latest.write_bytes(latest.read_bytes()+b' ')
        with self.assertRaises(U.D.DirectorError):
            validate()
        self.assertEqual({p: p.read_bytes() for p in original}, original)


if __name__ == '__main__':
    unittest.main()
