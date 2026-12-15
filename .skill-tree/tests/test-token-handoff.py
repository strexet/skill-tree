"""Resumption from an acknowledged local observation never starts an actor."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

focus = runpy.run_path(str(Path(__file__).parents[1] / 'common/scripts/workflow-focus.py'))
digest = focus['digest']


class Handoff(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fields = dict(request='owner scope', constraints=['keep checks'], authority='grant.1',
                      criteria=['pass'], evidence=['file:original'], plan='verified plan', code='return x',
                      prior=[{'answer': 'yes', 'rationale': 'tested'}], findings=[], blockers=[])
        self.state = dict(version=1, operation='op', scope='root', generation=2, role='review', actor='reviewer',
                          executor='implementer', attempt='check-1', receipt='result-1', status='ready',
                          sequence=0, facts=fields, source='full original', sealed=None)
        self.directory = str(Path(tmp.name).resolve())

    def observe(self, ack=None, state=None, expected=None):
        value = state or self.state
        return focus['handoff'](dict(directory=self.directory, state=value, expected=expected or digest(value),
                                     acknowledged=ack))

    def test_exact_pins_required_context_and_actor(self):
        original = self.observe()
        self.assertEqual(original['material'], self.state['facts'])
        self.assertNotIn('material', self.observe(original['checkpoint']))
        self.assertEqual(self.observe()['next'], 'reconcile-notification')
        for field in ('authority','findings','plan','prior','code','criteria'):
            bad = deepcopy(self.state)
            del bad['facts'][field]
            with self.assertRaises(ValueError):
                self.observe(state=bad)
        for key in ('receipt','attempt','actor','scope','generation'):
            with self.assertRaises(ValueError):
                self.observe(state={**self.state, key: 'drift'}, expected=digest(self.state))
        with self.assertRaises(ValueError):
            self.observe(state={**self.state, 'actor': 'implementer'})
        with self.assertRaises(ValueError):
            self.observe(state={**self.state, 'status': ''})

    def test_interruption_concurrent_delivery_and_tamper(self):
        with patch('os.link', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.observe()
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(lambda _: self.observe(), range(4)))
        self.assertEqual(sum(r.get('notify', False) for r in rows), 1)
        file, = Path(self.directory).glob('*.json')
        self.assertNotIn('owner scope', file.read_text())
        file.write_text('{}')
        with self.assertRaises(ValueError):
            self.observe(rows[0]['checkpoint'])

    def test_obligations_and_single_delivery(self):
        old = self.observe()['checkpoint']
        for number, (status, action) in enumerate([('unknown','reconcile-original'), ('waiting','wait-event'),
                ('manual','ask-owner'), ('cancelled','stop')], 1):
            self.state.update(sequence=number, status=status)
            self.state['facts']['findings'] = ['preserve defect']
            result = self.observe(old)
            old = result['checkpoint']
            self.assertEqual(result['next'], action)
            repeat = self.observe(old)
            self.assertFalse(repeat['notify'])
            self.assertEqual(repeat['findings'], ['preserve defect'])
            self.assertEqual(repeat['next'], 'wait-owner' if status == 'manual' else action)

    def test_sealed_input_and_stale_generation(self):
        authority = {'id': 'grant'}
        self.state['facts'].pop('code')
        self.state['facts']['authority'] = digest(authority)
        sealed = {'input': {'role': 'critic', 'orchestration_id': 'op', 'actor': {'id': 'reviewer'},
                            'authority': authority, 'authority_digest': digest(authority),
                            'context': {'plan_digest': self.state['facts']['plan']},
                            'question': 'q', 'prior_role_results': {'resolver': 'answer'}}}
        self.state.update(role='critic', sealed={**sealed, 'input_digest': digest(sealed['input'])})
        result = self.observe()
        self.assertEqual(result['material'], sealed['input'])
        self.state['sealed']['input']['question'] = 'rewrite'
        with self.assertRaises(ValueError):
            self.observe()
        self.state['facts']['code'] = 'return x'
        self.state.update(sealed=None, generation=3, role='review')
        with self.assertRaises(ValueError):
            self.observe(result['checkpoint'])


if __name__ == '__main__':
    unittest.main()
