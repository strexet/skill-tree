#!/usr/bin/env python3
"""Validate retained live records of the isolated Claude launcher before and after the checkout read grant.

Every `.skill-tree/run-evidence/<run-id>/launcher-live.json` file records authenticated launches of one
read-only role asked to read a file of the selected checkout. Missing evidence fails: an authenticated
live launch is a prerequisite, never a pass. The after record names the digest of the launcher files it ran,
so a later change to any of those files fails until a new live after record exists.
"""
import hashlib
import json
import pathlib
import unittest

SOURCE = pathlib.Path(__file__).resolve().parents[1]
REPOSITORY = SOURCE.parent
EVIDENCE = 'launcher-live.json'


LAUNCHER = ('profiles.py', 'preferences.py', 'launch.py', 'agents.py')


def launcher_digest():
    """One digest of the launcher files the review digest also binds."""
    return hashlib.sha256(''.join(
        name + ' ' + hashlib.sha256((SOURCE / 'src/claude' / name).read_bytes()).hexdigest() + '\n'
        for name in LAUNCHER).encode()).hexdigest()


def evidence_files():
    return sorted((REPOSITORY / '.skill-tree/run-evidence').glob('*/' + EVIDENCE))


def phases(path):
    record = json.loads(path.read_text(encoding='utf-8'))
    return record, {item.get('phase'): item for item in record.get('records', [])}


class LiveLauncherCheckoutAccess(unittest.TestCase):
    def test_live_evidence_exists(self):
        self.assertTrue(evidence_files(), 'Record authenticated live launches before and after the checkout read '
                        'grant in .skill-tree/run-evidence/<run-id>/' + EVIDENCE)

    def test_before_record_reproduces_the_denied_checkout_read(self):
        for path in evidence_files():
            with self.subTest(evidence=str(path.relative_to(REPOSITORY))):
                record, found = phases(path)
                self.assertEqual(record.get('schema'), 1)
                before = found.get('before')
                self.assertIsNotNone(before, 'The original launcher behavior was not recorded')
                self.assertEqual(before['permission_mode'], 'dontAsk')
                self.assertFalse(before['read_dir_granted'])
                self.assertEqual(before['outcome'], 'refused')
                denied = [d for d in before['permission_denials'] if d['tool_name'] == 'Read']
                self.assertTrue(denied, 'The original launch shows no denied checkout read')
                self.assertTrue(all(d['path'] == before['target'] for d in denied))

    def test_after_record_reads_the_checkout_without_denial(self):
        for path in evidence_files():
            with self.subTest(evidence=str(path.relative_to(REPOSITORY))):
                _, found = phases(path)
                after = found.get('after')
                self.assertIsNotNone(after, 'The changed launcher behavior was not recorded')
                self.assertTrue(after['claude_code_version'])
                self.assertEqual(after['permission_mode'], 'dontAsk')
                self.assertTrue(after['read_dir_granted'])
                self.assertEqual(after['outcome'], 'verified')
                self.assertEqual(after['permission_denials'], [])
                self.assertTrue(after['answer_matches'])
                self.assertIn('Read', after['used'])
                self.assertEqual(after['target'], found['before']['target'])
                current = launcher_digest()
                self.assertEqual(after['launcher_sha256'], current, 'Repeat the live after launch on the current launcher')

    def test_records_hold_no_machine_paths_or_values(self):
        for path in evidence_files():
            with self.subTest(evidence=str(path.relative_to(REPOSITORY))):
                text = path.read_text(encoding='utf-8')
                self.assertNotIn(str(pathlib.Path.home()), text)
                for marker in ('Bearer ', 'sk-', 'apiKeyHelper":'):
                    self.assertNotIn(marker, text)


if __name__ == '__main__':
    unittest.main()
