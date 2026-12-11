"""Verify the observe, transport, capture and replay boundaries of error provenance."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('capture_fixtures', Path(__file__).with_name('test-workflow-error-capture.py'))
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)
wf = fixtures.wf


class ProducerEvidenceTests(unittest.TestCase):
    setUp = fixtures.WorkflowErrorCaptureTests.setUp
    report = fixtures.WorkflowErrorCaptureTests.report
    capture = fixtures.WorkflowErrorCaptureTests.capture

    def observe_failure(self):
        request = self.root / 'bad-report.json'
        request.write_text('{}')
        result = subprocess.run([sys.executable, '-B', wf.__file__, 'capture-error', self.root,
                                 '--standalone', '--input', request], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        failure = json.loads(result.stdout)
        observed = failure['producer_observation']
        self.assertEqual(observed['function'], 'workflow_error_request')
        self.assertEqual(observed['module'], 'workflow-state.py')
        self.assertEqual(observed['error_sha256'], hashlib.sha256(failure['error'].encode()).hexdigest())
        return failure

    def test_cli_witness_survives_transfer_and_recorder_upgrade(self):
        failure = self.observe_failure()
        request = self.report(error=failure['error'], producer_observation=failure['producer_observation'])
        saved = self.capture(request)
        evidence = self.store.owned(saved['evidence_path'])
        before = evidence.read_bytes()
        provenance = json.loads(before)['provenance']
        self.assertEqual(provenance['producer'], failure['producer_observation'])
        self.assertEqual(provenance['recorder']['function'], 'capture_error')
        self.assertEqual(provenance['recorder']['route'], 'direct-core')
        self.assertNotEqual(provenance['recorder']['code_sha256'], provenance['producer']['code_sha256'])
        with patch.object(wf, 'workflow_error_site', side_effect=AssertionError('replay resampled the recorder')):
            self.assertEqual(self.capture(request), saved)
        self.assertEqual(evidence.read_bytes(), before)

    def test_unknown_producer_and_witness_mutation(self):
        request = self.report()
        saved = self.capture(request)
        stored = json.loads(self.store.owned(saved['evidence_path']).read_bytes())
        self.assertEqual(stored['provenance']['producer'], {'kind': 'unknown'})
        failure = self.observe_failure()
        for bad in [dict(failure['producer_observation'], code_sha256='0'*64), failure['producer_observation']]:
            with self.assertRaises(wf.WorkflowError):
                wf.workflow_error_request(self.report(error='Different error text', producer_observation=bad))

    def test_legacy_bytes_replay_without_added_fields(self):
        request = self.report()
        saved = self.capture(request)
        evidence = self.store.owned(saved['evidence_path'])
        original = json.loads(evidence.read_bytes())
        original.pop('provenance')
        before = wf.dump(original).encode()
        evidence.write_bytes(before)
        index = self.store.owned(wf.WORKFLOW_ERRORS + saved['fingerprint'] + '.json')
        group = json.loads(index.read_bytes())
        group['occurrences'][0]['sha256'] = hashlib.sha256(before).hexdigest()
        index.write_text(wf.dump(group))
        self.assertEqual(self.capture(request), saved)
        self.assertEqual(evidence.read_bytes(), before)
        read = subprocess.run([sys.executable, '-B', wf.__file__, 'workflow-error-provenance', self.root,
                               '--id', request['occurrence_id']], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(read.stdout)['producer'], {'kind': 'unknown'})
        self.assertEqual(evidence.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
