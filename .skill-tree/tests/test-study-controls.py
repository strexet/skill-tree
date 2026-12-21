"""Public pilot accounting and independent evidence checks without model calls."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]
ADAPTER = CORE / 'adapters/claude-code'
REPORTS = CORE / 'examples/performance/claude-cost'
Case = runpy.run_path(str(CORE / 'tests/claudecases.py'))['Case']


class Grades(Case):
    command = 'pilot'

    def setUp(self):
        self.observed = json.loads((REPORTS / 'pilot.json').read_text())['observations']
        self.data = self.observed['input']

    def test_archived_charges_and_stop(self):
        result = self.call(self.data)
        self.assertEqual(result, self.observed['audit'])
        self.assertEqual((result['state'], result['attempts'], result['observed']), ('rejected', 12, 6))
        self.assertEqual(result['order'][6:], self.observed['unexecuted'])
        self.assertEqual(len(result['order'][6:]), 10)
        self.assertEqual([result['arms'][a]['usd'] for a in ('full', 'focus')], ['0.2158478', '0.1351078'])

    def test_forged_grades_still_cost_money(self):
        row = self.data['rows'][0]
        for marker in (dict(verdict_format=False), dict(verdict_format=1),
                       dict(verdict_format=True, verdict='reason\nPASS'),
                       dict(verdict_format=True, verdict='PASS\n'), dict(verdict='FAIL')):
            row.update(accepted=True, **marker)
            audit = self.call(self.data)
            self.assertEqual(audit['arms']['full'], self.observed['audit']['arms']['full'])
            self.assertEqual(audit['attempts'], 12)
            self.assertEqual(audit['denied_grades'], [dict(index=0, reported_accepted=True)])
            qualified = self.call(dict(pilot=self.data, cohort=audit['cohort'],
                                       followup=[], as_of=self.data['cutoff']), command='qualification')
            self.assertEqual(qualified['arms']['full']['accepted'], 1)
            self.assertEqual(qualified['decision'], 'rejected')

    def test_reject_inconsistent_pass_without_other_hard_failure(self):
        data = self.data
        data['rows'] = data['rows'][:2]
        data['rows'][1]['verdict'] = 'maybe PASS'
        result = self.call(data)
        self.assertEqual(result['state'], 'rejected')
        self.assertEqual(result['attempts'], 4)
        self.assertEqual(result['arms']['focus']['accepted'], 0)
        data['rows'][1].pop('verdict_format')
        data['rows'][1].pop('verdict')
        self.assertEqual(self.call(data)['arms']['focus']['accepted'], 0)
        data['rows'][1]['verdict'] = 'PASS'
        self.assertEqual(self.call(data)['arms']['focus']['accepted'], 1)


class Evidence(unittest.TestCase):
    def test_change_requires_regeneration_or_independent_archived_bytes(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            module = root / '.skill-tree/adapters/claude-code'
            reports = root / '.skill-tree/examples/performance/claude-cost'
            module.mkdir(parents=True)
            reports.mkdir(parents=True)
            cli = module / 'audit.py'
            shutil.copyfile(ADAPTER / 'audit.py', cli)
            source = module / 'control.py'
            source.write_bytes(b'raise RuntimeError("never execute")\n\n')
            raw = dict(schema=1, command='control', activation=False, observations=[1], limits=['test'],
                       module=hashlib.sha256(source.read_bytes()).hexdigest())
            report = reports / 'control.json'
            report.write_text(json.dumps(raw))
            pin = hashlib.sha256(report.read_bytes()).hexdigest()
            env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
            env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)

            def git(*args):
                return subprocess.check_output(['git', '-c', 'user.name=Fixture', '-c',
                    'user.email=fixture@example.invalid', '-c', 'commit.gpgSign=false', *args],
                    cwd=root, env=env, text=True, timeout=15).strip()

            def audit(*args, expected=0, digest=pin):
                proc = subprocess.run([sys.executable, '-I', '-B', cli, 'control', '--report-sha256',
                                       digest, *args], env=env, text=True, capture_output=True, timeout=20)
                self.assertEqual(proc.returncode, expected, proc.stderr)
                result = json.loads(proc.stdout)
                self.assertEqual(result['verified'], expected == 0)
                self.assertFalse(result['activation'])
                return result

            git('init', '-q')
            git('add', '.')
            git('commit', '-qm', 'Freeze local observations')
            rev = git('rev-parse', 'HEAD')
            self.assertTrue(audit()['matches_current'])
            source.write_bytes(source.read_bytes()[:-1])
            audit(expected=2)
            audit('--revision', 'HEAD', expected=2)
            self.assertFalse(audit('--revision', rev)['matches_current'])
            git('commit', '-qam', 'Remove final blank line')
            audit('--revision', git('rev-parse', 'HEAD'), expected=2)
            report.write_text(json.dumps(dict(raw, observations=[2])))
            audit('--revision', rev, expected=2)
            audit('--revision', rev, expected=2, digest=hashlib.sha256(report.read_bytes()).hexdigest())


if __name__ == '__main__':
    unittest.main()
