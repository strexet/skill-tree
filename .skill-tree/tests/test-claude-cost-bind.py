from pathlib import Path
import runpy
import unittest
ROOT = Path(__file__).resolve().parents[1]
Case = runpy.run_path(str(ROOT / 'tests/claudecases.py'))['Case']

def job(i='1'):
    check = dict(check=dict(id='ok'), result=dict(result='pass', evidence=['local']))
    scope = dict(operation_id='op'+i, orchestration_hash='hash', phase='ready', task_ids=[i],
                 run_id='run', required_checks=['ok'], actors=[dict(context_id='parent', role='coordinator'),
                 dict(context_id='child', historical=True, role='resolver')])
    completion = dict(id='done'+i, task_id=i, disposition='completed', run_id='run', check_results=[check])
    return dict(project='project', queue='queue', scope=scope, accepted_frame_sha256='hash',
                host_contexts=['parent', 'child'], task_receipts=[completion],
                run_receipt=dict(id='run', phase='completed', completed_ids=[i], completion_refs={i:'done'+i}))


def charge(k='a', **kw):
    d = dict(response=k, task='1', operation='op1', run='run', actor='child', attempt=k,
             stage='repair', project='project', queue='queue', usd='0.1')
    return dict(d, **kw)


class Bind(Case):
    command = 'bind'

    def inputs(self):
        return dict(project='project', queue='queue', episodes=[job()], project_usd='0.3',
                    ledger=[charge(), charge(), charge('b', actor='parent', stage='plan'),
                            charge('c', stage='fallback')])

    def test_exact(self):
        a = self.call(self.inputs())
        self.assertEqual(a.get('assigned'), {'1':'0.3'})
        self.assertTrue(a['comparable'])
        self.assertEqual(a['attempts'], 3)
        self.assertEqual(a['stage_usd']['fallback'], '0.1')

    def test_missing(self):
        for case in range(5):
            d = self.inputs()
            ep = d['episodes'][0]
            if case == 0:
                ep['run_receipt']['completion_refs']['1'] = 'wrong'
            if case == 1:
                ep['task_receipts'][0]['check_results'] = []
            if case == 2:
                ep['host_contexts'].pop()
            if case == 3:
                ep['accepted_frame_sha256'] = 'other'
            if case == 4:
                ep['queue'] = 'another'
            result = self.call(d)
            self.assertFalse(result['comparable'])
            self.assertEqual(result['unassigned'], '0.3')

    def test_shared_and_unknown(self):
        d = self.inputs()
        d['episodes'].append(job('2'))
        d['ledger'][-1].update(task=None, shared=['1','2'], actor='parent')
        self.assertFalse(self.call(d)['comparable'])
        d['ledger'][-1].update(boundary='frozen', operations=['op1','op2'])
        d['cohort'] = 'frozen'
        self.assertEqual(self.call(d)['shared'], '0.1')
        d['ledger'].append(charge(usd='0.2'))
        self.assertFalse(self.call(d)['comparable'])


if __name__ == '__main__':
    unittest.main()
