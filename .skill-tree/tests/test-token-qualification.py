"""Portable controls. The full historical run additionally requires the pinned Git objects."""
from pathlib import Path
import runpy
import tempfile
import unittest

api = runpy.run_path(str(Path(__file__).parents[1]/'examples/performance/speedup/token-comparison.py'))


class Qualification(unittest.TestCase):
    def test_interventions_and_fixed_cohort(self):
        self.assertEqual(len(set(api['CASES'])),6)
        self.assertEqual(len(api['BASE']),40)
        self.assertEqual(len(set(api['ARMS'])),4)
        self.assertFalse(any(api['DEFAULTS'].values()))

    def test_candidate_check_detects_tamper_and_missing_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = b'valid'
            expected = {'source': ['100644','blob',api['blob_id'](data,40)]}
            self.assertEqual(api['verify'](root,expected), ['source'])
            (root/'source').write_bytes(b'changed')
            self.assertEqual(api['verify'](root,expected), ['source'])
            (root/'source').write_bytes(data)
            self.assertEqual(api['verify'](root,expected), [])
            (root/'surprise').write_bytes(data)
            self.assertEqual(api['verify'](root,expected), ['surprise'])

    def test_every_arm_reaches_local_readiness(self):
        w = api['module'](api['SCRIPTS']/'workflow-state.py')
        old, new = (api['blob_id'](b,40) for b in (b'old',b'new'))
        item = dict(case='a'*40, parent='b'*40, title='Repair one local field',
                    implementation='source.py',main=['source.py'],before={'source.py':['100644','blob',old]},
                    after={'source.py':['100644','blob',new]}, objects={old:b'old',new:b'new'},
                    context='old',edit='new',first='',inventory='fixed',patch='old to new')
        for arm in api['ARMS']:
            row = api['trial'](item,arm,'cold',w,w,len)
            self.assertTrue(row['ready'] and row['negative'])
            self.assertEqual(row['corrections'],1)
            self.assertEqual(set(row['units']),set('discovery plan execution correction checks final readiness'.split()))

    def test_unequal_endpoints_and_lost_attempts(self):
        rows = [dict(arm=arm,case=case,regime=regime,ready=True,seconds=1,units={'work':80},
                     corrections=1,identity='same',negative=True)
                for case in api['CASES'] for arm in api['ARMS'] for regime in ('cold','repeat')]
        stats = api['summarize'](rows)
        self.assertEqual(stats['joint']['accepted'],12)
        self.assertEqual(stats['joint']['factor'],1)
        self.assertIsNone(stats['joint']['provider_gross'])
        self.assertIsNone(stats['joint']['blind'])
        row = rows[-1]
        for field,value in [('identity','another'),('negative',False),('corrections',0)]:
            old = row[field]
            row[field] = value
            with self.assertRaises(ValueError):
                api['summarize'](rows)
            row[field] = old
        row['ready'] = False
        result = api['summarize'](rows)
        self.assertEqual(result['joint']['accepted'],11)
        self.assertEqual(result['joint']['total'],960)
        self.assertLess(result['joint']['factor'],1)
        self.assertFalse(result['joint']['qualified'])
        with self.assertRaises(ValueError):
            api['summarize'](rows[:-1])


if __name__ == '__main__':
    unittest.main()
