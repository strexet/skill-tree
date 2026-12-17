"""Exact project routes and stable guarded Processing identities."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

here = Path(__file__).parent
fixture = runpy.run_path(str(here/'test-processing-plan-preflight.py'))
wf = fixture['WF']
D = wf.owned_module('routing_state', here.parent/'common/scripts/director-state.py')
route = wf.owned_module('routing_project', here.parent/'common/scripts/director-project-routing.py')


class ProcessingScope(unittest.TestCase):
    base = fixture['ProcessingPlanTests']
    setUp, cli = base.setUp, base.cli

    def test_scoped_preview_and_intentional_topic_change(self):
        item = self.case.pending('Change old topic', topic='old', intake_batch_id=wf.identity('IB'), expected_source_hash=wf.file_hash(self.store.future))
        batch = item['intake_batch_ids'][0]
        before = wf.read_intake_receipt(self.store, batch)
        project = dict(id='sample', checkout=str(self.case.root), state='available', allowed_effects=['preview'])
        request = dict(project_id='sample', operation='pending-revise', task_ids=[item['id']], topic='recovery')
        def preview(**edits):
            with patch.object(route, 'installed_operations', return_value=(['skill-tree-add-pending-task'], [])), \
                    patch.object(route, 'child_skill', return_value='/fixture/SKILL.md'):
                return route.preview(D, self.case.root, self.case.root, {}, {}, [project], {**request, **edits})
        text = self.store.text()
        result = preview()
        self.assertEqual(self.store.text(), text)
        self.assertEqual(result['input'], dict(pending_id=item['id'], topic='recovery', expected_source_hash=wf.file_hash(self.store.future)))
        for invalid in [dict(task_ids=[]), dict(task_ids=[self.pid, item['id']]), dict(task_ids=[wf.identity('P')]),
                        dict(topic='bad topic'), dict(operation='intake')]:
            with self.assertRaises((D.DirectorError, D.WF.WorkflowError)):
                preview(**invalid)
        self.cli('pending-revise', result['input'])
        self.assertEqual(wf.read_intake_receipt(self.store, batch), before)
        self.assertEqual(wf.resolve(wf.parse(self.store.text()), [item['id']])[0]['topic'], 'recovery')
        self.cli('pending-revise', result['input'], status=2)

    def test_reviewed_creation_has_the_previewed_identity(self):
        pre = self.cli('process', self.proposal, '--preflight')
        contract, = pre['contracts']
        result = self.cli('process', self.proposal, '--proposal-sha256', pre['proposal_sha256'])
        self.assertEqual(result['created_ids'], [contract['metadata']['id']])
        task = wf.resolve(wf.parse(self.store.text()), result['created_ids'])[0]
        self.assertEqual(wf.force_process_contract(task), contract)
        self.cli('process', self.proposal, '--proposal-sha256', pre['proposal_sha256'], status=2)

    def test_preview_selects_no_controller(self):
        git = runpy.run_path(str(here/'test-run-workspaces.py'))['RunWorkspaceTests']()
        git.setUp()
        self.addCleanup(git.doCleanups)
        a, b = git.task('Add fixture widget'), git.task('Repair fixture panel')
        pid = wf.intake(git.store, dict(title='Third fixture', description='Select the project.',
                        expected_behavior='Keep both active controllers.'))['id']
        git.start(a)
        git.start(b)
        state = git.store.state.read_bytes()
        self.case = git
        proposal = dict(selectors=[pid], expected_source_hash=wf.file_hash(git.store.future),
                        dispositions={pid:dict(status='resolved', reason='No further change required.')}, tasks=[])
        preview = self.cli('process', proposal, '--preflight')
        self.assertEqual(preview['status'], 'ready')
        self.assertEqual(state, git.store.state.read_bytes())
        self.cli('process', proposal, '--proposal-sha256', preview['proposal_sha256'])
        self.assertEqual(json.loads(state)['run_registry'], json.loads(git.store.state.read_text())['run_registry'])


if __name__ == '__main__':
    unittest.main()
