import importlib.util
from datetime import datetime, timedelta, timezone
import json
import runpy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


CORE = Path(__file__).resolve().parents[1]
HELPER = CORE / 'common/scripts/parallel-preview.py'
SPEC = importlib.util.spec_from_file_location('parallel_preview', HELPER)
preview = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preview)
workflow = preview.workflow
CRITERION = 'Preserve the fixture behavior.'


class ParallelReadyPreviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.store = workflow.Store(self.root, allow_unselected=True, neutral=True)
        self.store.future.parent.mkdir(parents=True)
        self.store.future.write_text(
            '# Future Work\n\n## Pending Task Format\n\nFixed headers.\n\n'
            '## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n'
        )

    def write_json(self, relative, value):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))
        return path

    def task(self, title, priority, touch, *, reads=(), dependencies=(), recipe='static-inspection'):
        pending = workflow.intake(self.store, {
            'title': title, 'description': CRITERION, 'expected_behavior': CRITERION, 'priority': priority,
        })['id']
        check = {
            'id': 'scoped-fixture', 'recipe_id': recipe, 'criteria': [CRITERION],
            'sources': list(reads or ['shared-read.py']), 'parameters': {},
            'assertion': CRITERION, 'timing': 'immediate',
        }
        body = (
            'Goal:\n- ' + CRITERION + '\n\nTouch:\n'
            + ''.join('- ' + path + '\n' for path in touch)
            + '\nValidation:\n```json\n' + json.dumps({'checks': [check]})
            + '\n```\n\nAcceptance:\n- ' + CRITERION + '\n'
        )
        return workflow.process(self.store, {
            'selectors': [pending],
            'dispositions': {pending: {'status': 'promoted', 'reason': CRITERION}},
            'tasks': [{'title': title, 'body': body, 'depends_on': list(dependencies),
                       'parent_pending_ids': [pending]}],
        })['created_ids'][0]

    def state_bytes(self):
        return {path.relative_to(self.root): path.read_bytes()
                for path in self.root.rglob('*') if path.is_file()}

    def command(self, *args, check=True, script=HELPER):
        return subprocess.run([sys.executable, '-B', str(script), str(self.root), *args],
                              text=True, capture_output=True, timeout=25, check=check)

    def test_priority_ties_conflicts_and_read_only(self):
        high = self.task('First path', 234, ['src/first.py'])
        held = self.task('Overlapping check', 233, ['src/other.py'], reads=['src'])
        tied = self.task('Another separate path', 232, ['third.py'])
        low = self.task('Separate path', 232, ['src/second.py'])
        before = self.state_bytes()

        output = json.loads(self.command().stdout)
        self.assertEqual(output['selected_ids'], [high, low])
        deferred = {item['id']: item for item in output['deferred']}
        self.assertEqual(deferred[held]['reasons'][0], {
            'kind': 'input-write-overlap', 'task_id': high, 'paths': ['src', 'src/first.py'],
        })
        self.assertEqual(deferred[held]['reasons'][1], {
            'kind': 'input-write-overlap', 'task_id': low, 'paths': ['src', 'src/second.py'],
        })
        self.assertEqual(deferred[tied]['reasons'], [{'kind': 'worker-limit', 'workers': 2}])
        self.assertEqual([item['task_id'] for item in output['after_merge']['checks']], [high, low])
        self.assertEqual(output['snapshot']['queue_sha256'], workflow.file_hash(self.store.future))
        self.assertEqual(json.loads(self.command('--id', tied, '--id', low).stdout)['selected_ids'], [low, tied])
        rejected = self.command('--id', 'Separate path', check=False)
        self.assertEqual(rejected.returncode, 2)
        self.assertEqual(self.state_bytes(), before)

    def test_generated_destination_and_unstructured_touch(self):
        source = '.skill-tree/common/scripts/sample.py'
        target = '.skill-tree/skills/general/sample/scripts/sample.py'
        (self.root / target).parent.mkdir(parents=True)
        self.write_json(preview.RESOURCE_MAP, {'sample': {'scripts': {'sample.py': 'common/scripts/sample.py'}}})
        author = self.task('Edit shared resource', 300, [source])
        consumer = self.task('Edit packaged resource', 299, [target])
        unknown = self.task('Broad request', 298, ['src/*.py'])
        result = preview.preview(self.store, 2)

        self.assertEqual(result['selected_ids'], [author])
        self.assertEqual(result['selected'][0]['generated_consumers'], {source: [target]})
        self.assertEqual(result['after_merge']['regenerate_packages_for'], [author])
        deferred = {item['id']: item['reasons'] for item in result['deferred']}
        self.assertEqual(deferred[consumer], [{'kind': 'write-overlap', 'task_id': author, 'paths': [target, target]}])
        self.assertEqual(deferred[unknown][0]['kind'], 'unknown-touch')

    def test_dependencies_and_named_resources(self):
        self.write_json('.skill-tree/config/repository.json', {'recipes': {
            'fixture-browser': {'lane': 'browser', 'input_paths': ['browser.config']},
        }})
        self.write_json('.skill-tree/worktree-profile.json', {'schema': 1, 'exclusive_resources': ['browser:fixture']})
        prerequisite = self.task('Prerequisite', 100, ['prerequisite.py'])
        dependent = self.task('Depends on prerequisite', 400, ['dependent.py'], dependencies=[prerequisite])
        runtime = self.task('Uses browser', 390, ['app.py'], recipe='fixture-browser')
        other_runtime = self.task('Uses same browser', 380, ['other-app.py'], recipe='fixture-browser')
        state = self.store.load()
        with patch.object(self.store, 'load', return_value=state):
            result = preview.preview(self.store, 3)
            self.assertEqual(result['deferred'][0]['reasons'][0]['kind'], 'dependency-incomplete')
            self.assertEqual(result['deferred'][1]['reasons'][0], {
                'kind': 'exclusive-resource', 'task_id': runtime, 'resource': 'browser:fixture',
            })
            self.assertIn('browser.config', result['selected'][0]['check_inputs'])
            state['run_registry'] = {
                'claims': {prerequisite: 'WR-fixture'},
                'resources': {'browser:fixture': {'run_id': 'WR-fixture'}},
            }
            record = {'task_id': prerequisite, 'disposition': 'completed', 'source_fingerprints': {
                'prerequisite.py': 'old',
            }}
            with patch.object(self.store, 'outcomes', return_value=[record]):
                result = preview.preview(self.store, 3)
                reasons = {item['id']: [reason['kind'] for reason in item['reasons']]
                           for item in result['deferred']}
                self.assertEqual(reasons[dependent], ['dependency-revalidating'])
                self.assertIn('active-task-claim', reasons[prerequisite])
                self.assertIn('active-resource-claim', reasons[other_runtime])
                del state['run_registry']['claims'][prerequisite]
                stale = preview.preview(self.store, 3)
                self.assertEqual(stale['deferred'][0]['reasons'][0]['kind'], 'dependency-source-unverified')
                (self.root / 'prerequisite.py').write_text('accepted source')
                record['source_fingerprints']['prerequisite.py'] = workflow.file_hash(self.root / 'prerequisite.py')
                fresh = preview.preview(self.store, 3)
                self.assertEqual(fresh['selected'][0]['id'], dependent)
                self.assertEqual(fresh['selected'][0]['prerequisite_inputs'], ['prerequisite.py'])
                self.assertEqual(fresh['deferred'][-1]['reasons'][0], {
                    'kind': 'write-input-overlap', 'task_id': dependent,
                    'paths': ['prerequisite.py', 'prerequisite.py'],
                })

    def test_recovers_exact_review_scope_after_completion_and_claim_refresh(self):
        scope = '.skill-tree/common/scripts/sample.py'
        generated = '.skill-tree/skills/general/sample/scripts/sample.py'
        self.write_json(preview.RESOURCE_MAP, {'sample': {'scripts': {'sample.py': 'common/scripts/sample.py'}}})
        self.write_json('.skill-tree/config/repository.json', {'schema': 1, 'role': 'source', 'recipes': {
            'runtime-reader': {'lane': 'static', 'argv': ['read', '--file=source-proof.json'],
                               'runtime_inputs': {'paths': [scope], 'git': 'unused'}, 'input_paths': []},
            'fixture-browser': {'lane': 'browser', 'argv': ['fixture-browser', '--file=runtime.txt'],
                                'runtime_inputs': {'paths': [], 'git': 'unused'}, 'input_paths': ['prior.config']},
        }})
        self.write_json('.skill-tree/worktree-profile.json', {'schema': 1, 'exclusive_resources': ['browser:fixture']})
        for relative in (scope, generated, 'shared-read.py', 'source-proof.json', 'session.json', 'runtime.txt', 'prior.config', 'later.config'):
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('Fixture source baseline.\n')
        def git(root, *args):
            return subprocess.run(['git', '-C', str(root), *args], text=True, check=True, capture_output=True).stdout.strip()
        git(self.root, 'init', '-b', 'main')
        git(self.root, 'config', 'user.name', 'Review scope fixture')
        git(self.root, 'config', 'user.email', 'fixture@example.invalid')
        git(self.root, 'config', '--local', 'commit.gpgSign', 'false')
        git(self.root, 'add', '.')
        git(self.root, 'commit', '-m', 'Isolated review scope baseline')
        self.store = workflow.Store(self.root, allow_unselected=True)
        workflow.workspaces.setup(self.store, {})
        finished = self.task('Accepted source', 200, [scope, 'only-declared.py'], reads=['shared-read.py'],
                             recipe='fixture-browser')
        independent = self.task('Independent Ready work', 190, ['independent.py'], reads=['unrelated-read.py'])
        reader = self.task('Reads reviewed files at runtime', 185, ['reader.py'],
                           reads=['unrelated-read.py'], recipe='runtime-reader')
        writing = self.task('Writes completed source', 180, [scope], reads=['unrelated-read.py'])
        reading = self.task('Writes accepted check input', 170, ['shared-read.py'], reads=['unrelated-read.py'])
        generated_write = self.task('Writes reviewed package output', 160, [generated], reads=['unrelated-read.py'])
        recorded_write = self.task('Writes committed evidence', 150, ['source-proof.json'], reads=['unrelated-read.py'])
        runtime_write = self.task('Writes runner input', 147, ['runtime.txt'], reads=['unrelated-read.py'])
        identity_write = self.task('Writes session identity', 145, ['session.json'], reads=['unrelated-read.py'])
        declared_write = self.task('Writes declared scope', 140, ['only-declared.py'], reads=['unrelated-read.py'])
        recipe_write = self.task('Writes accepted recipe input', 135, ['prior.config'], reads=['unrelated-read.py'])
        dependent = self.task('Needs completed source integration', 130, ['dependency.py'], reads=['unrelated-read.py'],
                              dependencies=[finished])
        runtime = self.task('Uses reserved browser', 120, ['runtime.py'], recipe='fixture-browser')
        neutral_start = workflow.Store(self.root, allow_unselected=True, neutral=True)
        run = workflow.start(neutral_start, 'all', workspace={'snapshot_ids': [finished],
                    'base_branch': 'main', 'local_base': True,
                    'local_base_authorization': 'The disposable test uses its local source baseline.',
                    'implementation_operation': 'implement-all'})
        worktree = Path(workflow.workspaces.runtime(self.root)['worktrees'][run['id']])
        run_store = workflow.Store(worktree, run['id'])
        workflow.begin_task(run_store, {'task_id': finished})
        (worktree / scope).write_text('Verified scoped file.\n')
        (worktree / 'source-proof.json').write_text('{"scope":"review window"}\n')
        resource = workflow.workspaces.resource(run_store, {'resource': 'browser:fixture'})
        session = {'project_root': str(worktree), 'authorization': 'A controlled disposable fixture.',
                   'profile_id': 'fixture-browser', 'deadline_utc': (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
                   'cleanup_seconds': 30, 'tool_identity': {'fixture': 'browser'}, 'session_identity': 'test-session',
                   'fixture_identity': 'preview-fixture', 'build_identity': 'preview-build',
                   'identity_evidence': ['session.json']}
        attempt = workflow.prepare_check(run_store, {'task_id': finished, 'check_id': 'scoped-fixture', 'execution': session})
        workflow.record_check(run_store, {'task_id': finished, 'check_id': 'scoped-fixture',
            'attempt_id': attempt['attempt_id'], 'result': 'pass', 'classification': 'executed-control',
            'actual_lane': 'browser', 'environment_identity': attempt['environment_identity'],
            'counts': {'expected': 1, 'discovered': 1, 'passed': 1, 'failed': 0, 'skipped': 0},
            'cleanup': 'The synthetic browser receipt exercises preview with a real resource claim.',
            'evidence': ['source-proof.json']})
        workflow.mark_implemented(run_store, {'task_id': finished, 'changed_files': [scope, 'source-proof.json']})
        with patch.object(workflow, 'verified_implementation_review', return_value={'orchestration_hash': 'a'*64}):
            outcome = workflow.complete(run_store, {'task_id': finished, 'review_id': workflow.identity('DO'),
                'outcome': 'The verified fixture updated the scoped source.',
                'acceptance': [{'criterion': CRITERION, 'result': 'pass', 'evidence': ['source-proof.json']}],
                'source_fingerprints': workflow.fingerprints(run_store, [scope])})
        self.assertEqual(outcome['task_git_commit']['commit'], git(worktree, 'rev-parse', 'HEAD'))

        neutral = workflow.Store(self.root, allow_unselected=True, neutral=True)
        def selection():
            before = (neutral.future.read_bytes(), neutral.state.read_bytes(),
                      neutral.owned(workflow.OUTCOME_LEDGER).read_bytes(), git(worktree, 'status', '--short'))
            result = preview.preview(neutral, 12)
            self.assertEqual(before, (neutral.future.read_bytes(), neutral.state.read_bytes(),
                                     neutral.owned(workflow.OUTCOME_LEDGER).read_bytes(), git(worktree, 'status', '--short')))
            return result

        def expected_review_window(result):
            self.assertIn(independent, result['selected_ids'],
                          'Independent Ready work must survive the completed claim during review')
            reasons = {item['id']: item['reasons'] for item in result['deferred']}
            for candidate, relevant in ((writing, scope), (reading, 'shared-read.py'), (generated_write, generated),
                                        (recorded_write, 'source-proof.json'), (declared_write, 'only-declared.py'),
                                        (recipe_write, 'prior.config'), (identity_write, 'session.json'),
                                        (runtime_write, 'runtime.txt')):
                self.assertTrue(any(relevant in row.get('paths', []) and row.get('task_id')==finished
                                    for row in reasons[candidate]), reasons[candidate])
            self.assertTrue(any(row['kind']=='active-resource-claim' and row['resource']=='browser:fixture'
                                for row in reasons[runtime]), reasons[runtime])
            self.assertIn('dependency-source-unverified', {row['kind'] for row in reasons[dependent]})

        # Completion releases the task. Review still reserves the exact paths
        # through the completed outcome, before and after refreshing claims.
        self.assertNotIn(finished, neutral.load()['run_registry']['claims'])
        self.assertTrue(any(row['task_id'] == finished and row['run_id'] == run['id']
                            for row in neutral.outcomes()))
        expected_review_window(selection())
        workflow.checkpoint(run_store, {'phase':'resume-parent'})
        self.assertNotIn(finished, neutral.load()['run_registry']['claims'])
        expected_review_window(selection())
        workflow.workspaces.resource(run_store, {'resource': 'browser:fixture', 'release': True, 'token': resource['token']})
        released = selection()
        self.assertIn(runtime, released['selected_ids'])
        self.assertNotIn(writing, released['selected_ids'])
        self.assertNotIn(recipe_write, released['selected_ids'])
        # A stale browser check keeps its provenance and still protects runtime-only readers.
        reviewed = worktree / scope
        saved = reviewed.read_bytes()
        try:
            reviewed.write_bytes(saved + b'changed')
            stale = selection()
            self.assertIn(independent, stale['selected_ids'])
            with self.subTest(provenance='browser'):
                self.assertEqual([r['basis'] for row in stale['deferred'] if row['id'] == writing
                                  for r in row['reasons'] if r['kind'] == 'review-validation-stale'], ['completion'])
            with self.subTest(reader='runtime'):
                self.assertNotIn(reader, stale['selected_ids'])
                reasons = next(row['reasons'] for row in stale['deferred'] if row['id'] == reader)
                self.assertEqual({r['paths'][0] for r in reasons if r['kind'] == 'input-write-overlap'
                                  and r['task_id'] == finished}, {scope, 'source-proof.json'})
        finally:
            reviewed.write_bytes(saved)
        policies = [root / '.skill-tree/worktree-profile.json' for root in (self.root, worktree)]
        policy_bytes = [path.read_bytes() for path in policies]
        try:
            for path in policies:
                path.unlink()
            without_policy = selection()
            self.assertIn(independent, without_policy['selected_ids'])
            self.assertNotIn(writing, without_policy['selected_ids'])
        finally:
            for path, saved in zip(policies, policy_bytes):
                path.write_bytes(saved)

        config = worktree / '.skill-tree/config/repository.json'
        config_bytes = config.read_bytes()
        changed_recipe = json.loads(config_bytes)
        changed_recipe['recipes']['fixture-browser']['input_paths'] = ['later.config']
        queue_config = self.root / '.skill-tree/config/repository.json'
        saved_queue = queue_config.read_bytes()
        config.write_text(json.dumps(changed_recipe))
        queue_config.write_bytes(config.read_bytes())
        try:
            changed_scope = selection()
            self.assertNotIn(recipe_write, changed_scope['selected_ids'])
            self.assertNotIn(independent, changed_scope['selected_ids'])
            self.assertTrue(any(row['kind']=='review-scope-unverified' and row['run_id']==run['id']
                                and row['clear']==preview.REVIEW_HOLD_CLEAR
                                for item in changed_scope['deferred'] if item['id']==recipe_write
                                for row in item['reasons']))
        finally:
            config.write_bytes(config_bytes)
            queue_config.write_bytes(saved_queue)

        events = neutral.owned('.skill-tree/history/run-events/' + run['id'].lower())
        event = next(path for path in events.glob('e-*.json')
                     if any(row['id'] == outcome['id'] for row in json.loads(workflow.event_bytes(neutral,path))['outcomes']))
        event_bytes = event.read_bytes()
        ref = outcome['task_git_commit']['ref']
        commit = outcome['task_git_commit']['commit']
        base = outcome['task_git_commit']['parent']
        recipe_input = worktree / 'prior.config'
        identity_artifact = worktree / 'session.json'
        input_bytes = recipe_input.read_bytes()
        artifact_bytes = identity_artifact.read_bytes()
        original_compare = preview.conflicts
        for label, update, restore in (
            ('applied event',
             lambda: event.write_bytes(event_bytes + b'\n'),
             lambda: event.write_bytes(event_bytes)),
            ('peer branch',
             lambda: git(self.root, 'update-ref', ref, base, commit),
             lambda: git(self.root, 'update-ref', ref, commit, base)),
            ('recipe input',
             lambda: recipe_input.write_bytes(input_bytes + b'changed'),
             lambda: recipe_input.write_bytes(input_bytes)),
            ('validation identity artifact',
             lambda: identity_artifact.write_bytes(artifact_bytes + b'changed'),
             lambda: identity_artifact.write_bytes(artifact_bytes)),
        ):
            with self.subTest(proof=label):
                changed = False
                def mutate_after_projection(*args):
                    nonlocal changed
                    if not changed:
                        update()
                        changed = True
                    return original_compare(*args)
                try:
                    with patch.object(preview, 'conflicts', side_effect=mutate_after_projection):
                        with self.assertRaisesRegex(ValueError, '(?i)review.*changed|planning inputs changed'):
                            preview.preview(neutral, 12)
                finally:
                    if changed:
                        restore()

        ledger = neutral.owned(workflow.OUTCOME_LEDGER)
        original = ledger.read_bytes()
        corrupted = {**outcome, 'task_git_commit': {**outcome['task_git_commit'], 'tree': 'a'*40}}
        ledger.write_text(json.dumps(corrupted, sort_keys=True) + '\n')
        try:
            invalid = selection()
            self.assertNotIn(independent, invalid['selected_ids'])
            self.assertTrue(any(row['task_id']==finished and row['kind']=='review-scope-unverified'
                                and row['run_id']==run['id'] and row['clear']==preview.REVIEW_HOLD_CLEAR
                                for row in next(item for item in invalid['deferred']
                                                if item['id']==independent)['reasons']))
        finally:
            ledger.write_bytes(original)

        workflow.workspaces.resource(run_store, {'resource': 'browser:fixture'})
        workflow.advance(run_store)
        with patch.object(workflow, 'verified_implementation_review', return_value={'orchestration_hash': 'b'*64}):
            workflow.freeze_reviewed_controller(run_store, {'review_id': workflow.identity('DO')})
        self.assertNotIn(writing, preview.preview(neutral, 1, [writing])['selected_ids'])
        historical_merge = runpy.run_path(str(Path(__file__).with_name('test-local-delivery.py')))
        merged = historical_merge['apply_historical_reviewed_merge'](run_store)
        self.assertEqual(merged['delivery']['status'], 'merged')
        retired = preview.preview(neutral, 1, [writing])
        self.assertEqual(retired['selected_ids'], [writing])

    def test_review_prerequisites_preserve_transitive_inputs_despite_queue_drift(self):
        first, second = workflow.identity('T'), workflow.identity('T')
        completed = {first: {'task_id': first, 'source_fingerprints': {'missing.py': 'a'*64}},
                     second: {'task_id': second, 'depends_on': [first],
                              'source_fingerprints': {'changed.py': 'b'*64}}}
        (self.root / 'changed.py').write_text('different')
        self.assertEqual(preview.review_prerequisites(self.store, {}, completed, [second]),
                         ['changed.py', 'missing.py'])
        self.assertTrue(preview.depends_on([second], first, completed))
        del completed[first]['source_fingerprints']
        with self.assertRaisesRegex(ValueError, 'prerequisite fingerprints'):
            preview.review_prerequisites(self.store, {}, completed, [second])

    def test_stale_review_protects_local_executable_and_runner_result(self):
        recipe = {'lane': 'static', 'argv': ['./tools/check'], 'input_paths': []}
        self.write_json('.skill-tree/config/repository.json', {'schema': 1, 'role': 'source',
                                                               'recipes': {'local': recipe}})
        tid = self.task('Check local source', 1, ['output'], reads=['source.py'], recipe='local')
        task, = workflow.parse(self.store.text())
        source = self.root / 'source.py'
        source.write_text('before')
        executable = self.root / 'tools/check'
        executable.parent.mkdir()
        executable.write_text('#!/bin/sh\nexit 0\n')
        executable.chmod(0o755)
        check, = workflow.check_specs(task)
        state = {'task_progress': {}}
        snapshot = workflow.check_snapshot(self.store, task, check, state)
        attempt = workflow.identity('C')
        launch = workflow.local_check_receipt_observation(
            self.root, workflow.local_check_executable_inputs(self.store, recipe['argv']))
        relative = '.skill-tree/history/check-runner-results/' + attempt.lower() + '.json'
        receipt = self.write_json(relative, {'schema': 1, 'kind': 'local-check-runner-result',
                                             'receipt_launch': launch})
        self.write_json('evidence.json', {})
        result = {**snapshot, 'result': 'pass', 'attempt_id': attempt,
                  'evidence': [workflow.evidence_pointer(self.store, 'evidence.json', required=True)],
                  'runner_result': {'path': relative, 'sha256': workflow.file_hash(receipt)},
                  'runner_launch_sha256': workflow.local_check_receipt_stamp(launch)}
        outcome = {'task_id': tid, 'validation_plan': [check], 'source_fingerprints': snapshot['sources'],
                   'check_results': [{'check': check, 'result': result}]}
        source.write_text('after')
        proof = preview.review_validation(self.store, state, {}, task, outcome)
        self.assertTrue(proof['stale'])
        self.assertTrue({'tools/check', relative} <= proof['inputs'])
        executable.write_text('#!/bin/sh\nexit 1\n')
        with self.assertRaises(workflow.LocalCheckRunnerDrift):
            preview.review_validation(self.store, state, {}, task, outcome)

    def test_empty_revalidation_cannot_fall_back_to_completion(self):
        tid = workflow.identity('T')
        outcome = {'check_results': [{'check': {'id': 'test'}}], 'validation_plan': [{'id': 'test'}]}
        with self.assertRaisesRegex(ValueError, 'exact validation results'):
            preview.review_validation(None, {'task_progress': {}}, {'revalidated_checks': {tid: []}},
                                      {'id': tid}, outcome)

    def test_owner_revalidation_requires_current_checks_and_uncovered_source_review(self):
        delivery = runpy.run_path(str(CORE / 'tests/test-local-delivery.py'))
        case = delivery['LocalDeliveryTests']()
        self.addCleanup(case.doCleanups)
        case.setUp()
        wf = delivery['wf']
        run = case.start_reviewed_controller('next')
        config = case.source / '.skill-tree/config/repository.json'
        data = json.loads(config.read_text())
        data['recipes'] = {'static-inspection': {'lane': 'static', 'input_paths': [],
                                                 'runtime_inputs': {'paths': [], 'git': 'unused'}}}
        config.write_text(json.dumps(data))
        case.accept_scoped_source(case.tid, relative='output.txt')
        independent = case.task('Separate work', touch='other.py')
        shared = case.task('Changes check source', touch='source.py')
        output = case.task('Changes reviewed output', touch='output.txt')
        proof = case.task('Changes the source review', touch='source-review.json')
        evidence = case.task('Changes the check report', touch='report.json')
        neutral = workflow.Store(case.root, allow_unselected=True, neutral=True)
        ledger = neutral.owned(workflow.OUTCOME_LEDGER)
        original = ledger.read_bytes()

        def held():
            result = preview.preview(neutral, 3)
            self.assertEqual(result['selected_ids'], [])
            self.assertTrue(all(any(reason['kind'] == 'review-scope-unverified'
                                    and reason['run_id'] == run['id'] for reason in row['reasons'])
                                for row in result['deferred']))

        source = case.source / 'source.py'
        original_source = source.read_bytes()
        source.write_text('value = 2\n')
        case.git(case.source, 'commit', '-am', 'Fix the source during review')
        # Pure source drift still has a proven recipe and a bounded scope.
        self.assertEqual(set(preview.preview(neutral, 6)['selected_ids']), {independent, proof})
        self.assertTrue(wf.advance(case.selected)['completed_contract'])
        request = {'task_id': case.tid, 'check_id': 'behavior'}
        attempt = wf.prepare_check(case.selected, request)
        wf.record_check(case.selected, {**request, 'attempt_id': attempt['attempt_id'], 'result': 'pass',
            'classification': 'executed-control', 'actual_lane': 'static',
            'environment_identity': attempt['environment_identity'], 'evidence': ['report.json'],
            'assertions': [{'assertion': 'Preserve scoped source behavior.', 'result': 'pass'}],
            'cleanup': 'This fixture has no running processes.'})
        held()  # A passing attempt alone is not an accepted revalidation.
        claims = wf.accept_revalidation(case.selected, {'task_id': case.tid})['source_review']
        held()
        report = case.source / 'source-review.json'
        report.write_text(wf.dump(claims))
        wf.accept_revalidation(case.selected, {'task_id': case.tid, 'source_review': {
            'sources': claims['sources'], 'evidence': {'path': report.name, 'sha256': wf.file_hash(report)}}})
        state = neutral.state.read_bytes()
        result = preview.preview(neutral, 3)
        self.assertEqual(result['selected_ids'], [independent])
        self.assertEqual(neutral.state.read_bytes(), state)
        self.assertEqual(ledger.read_bytes(), original)
        for task_id in (shared, output):
            reasons = next(row['reasons'] for row in result['deferred'] if row['id'] == task_id)
            self.assertTrue(any(r['kind'] == 'write-overlap' and r['run_id'] == run['id'] for r in reasons))
        for task_id in (proof, evidence):
            reasons = next(row['reasons'] for row in result['deferred'] if row['id'] == task_id)
            self.assertTrue(any(r['kind'] == 'write-input-overlap' and r['run_id'] == run['id'] for r in reasons))
        for path in (source, case.source / 'output.txt', report, case.source / 'report.json'):
            with self.subTest(stale=path.name):
                saved = path.read_bytes()
                path.write_bytes(saved + b'changed')
                try:
                    if path in (source, case.source / 'output.txt'):
                        stale = preview.preview(neutral, 6)
                        self.assertEqual(stale['selected_ids'], [independent])
                        self.assertIn('review-validation-stale', stale['parallel']['holds'])
                    else:
                        held()
                finally:
                    path.write_bytes(saved)

        # Reverting to the completion bytes must not revive the superseded receipt.
        accepted_source = source.read_bytes()
        source.write_bytes(original_source)
        try:
            reverted = preview.preview(neutral, 6)
            self.assertEqual(reverted['selected_ids'], [independent])
            self.assertTrue(any(r.get('basis') == 'revalidation' for row in reverted['deferred']
                                for r in row['reasons'] if r['kind'] == 'review-validation-stale'))
        finally:
            source.write_bytes(accepted_source)

        compare = preview.conflicts

        def drift(*args):
            report.write_text('{}')
            return compare(*args)
        with patch.object(preview, 'conflicts', side_effect=drift):
            with self.assertRaisesRegex(ValueError, 'review validation inputs changed'):
                preview.preview(neutral, 3)

    def test_review_commits_after_completion_use_accepted_revalidation(self):
        delivery = runpy.run_path(str(Path(__file__).with_name('test-local-delivery.py')))
        fixture = delivery['LocalDeliveryTests']()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        wf = delivery['wf']
        run = fixture.start_reviewed_controller('next')
        fixture.accept_scoped_source(fixture.tid)
        independent = fixture.task('Independent Ready work', touch='independent.py')
        overlapping = fixture.task('Writes reviewed source', touch='source.py')
        fixed = fixture.task('Writes a review-fix file', touch='fix.py')
        upstream = fixture.task('Writes a base-branch file', touch='upstream.py')
        neutral = workflow.Store(fixture.root, allow_unselected=True, neutral=True)

        def reasons(result, task_id):
            return next(item['reasons'] for item in result['deferred'] if item['id'] == task_id)

        def stale_holds(result):
            return [row for item in result['deferred'] for row in item['reasons']
                    if row['kind'].startswith('review-')]

        current = preview.preview(neutral, 12)
        self.assertEqual(stale_holds(current), [])
        self.assertEqual(set(current['selected_ids']), {independent, fixed, upstream})
        self.assertTrue(any(row['kind'] == 'write-overlap' and row['run_id'] == run['id']
                            for row in reasons(current, overlapping)))

        # A base merge and a review fix land on the PR after completion.
        (fixture.launch / 'upstream.py').write_text('base = 1\n')
        fixture.git(fixture.launch, 'add', 'upstream.py')
        fixture.git(fixture.launch, 'commit', '-m', 'Advance the base branch')
        fixture.git(fixture.source, 'merge', '--no-edit', 'release/example')
        (fixture.source / 'source.py').write_text('value = 2\n')
        (fixture.source / 'fix.py').write_text('fixed = True\n')
        fixture.git(fixture.source, 'add', 'source.py', 'fix.py')
        fixture.git(fixture.source, 'commit', '-m', 'Address review findings')

        # A non-base merge and an uncommitted edit also reserve their own paths.
        merged = fixture.task('Writes side change', touch='side.py')
        dirty = fixture.task('Writes pending edit', touch='pending.py')
        fixture.git(fixture.source, 'switch', '-c', 'side')
        (fixture.source / 'side.py').write_text('side = 1\n')
        fixture.git(fixture.source, 'add', 'side.py')
        fixture.git(fixture.source, 'commit', '-m', 'Side change')
        fixture.git(fixture.source, 'switch', '-')
        fixture.git(fixture.source, 'merge', '--no-ff', '--no-edit', 'side')
        (fixture.source / 'pending.py').write_text('pending = 1\n')
        held = preview.preview(neutral, 12)
        for task_id in (merged, dirty):
            self.assertIn('write-overlap', {r['kind'] for r in reasons(held, task_id)})
        self.assertEqual(set(held['selected_ids']), {independent, upstream},
                         'Stale validation holds only tasks that overlap the run scope')
        for task_id in (overlapping, fixed):
            stale = [row for row in reasons(held, task_id) if row['kind'] == 'review-validation-stale']
            self.assertEqual(len(stale), 1, reasons(held, task_id))
            self.assertEqual({key: stale[0][key] for key in ('task_id', 'run_id', 'basis', 'clear')},
                             {'task_id': fixture.tid, 'run_id': run['id'], 'basis': 'completion',
                              'clear': preview.REVIEW_HOLD_CLEAR})
            self.assertIn('Changed validation inputs', stale[0]['detail'])
        self.assertNotIn('review-scope-unverified', {row['kind'] for row in stale_holds(held)})
        self.assertIn('review-validation-stale', held['parallel']['holds'])
        self.assertIn(run['id'], held['parallel']['holds']['review-validation-stale']['blocker_ids'])

        # In-run revalidation of the new head becomes the validation baseline.
        handoff = wf.advance(fixture.selected)
        self.assertEqual(handoff['task_id'], fixture.tid)
        self.assertTrue(handoff['completed_contract'])
        request = {'task_id': fixture.tid, 'check_id': 'behavior'}
        attempt = wf.prepare_check(fixture.selected, request)
        wf.record_check(fixture.selected, {**request, 'attempt_id': attempt['attempt_id'], 'result': 'pass',
            'classification': 'executed-control', 'actual_lane': 'static',
            'environment_identity': attempt['environment_identity'], 'evidence': ['report.json'],
            'assertions': [{'assertion': 'Preserve scoped source behavior.', 'result': 'pass'}],
            'cleanup': 'The fixture starts no product process.'})
        self.assertEqual(wf.accept_revalidation(fixture.selected, {'task_id': fixture.tid})['phase'], 'revalidated')

        revalidated = preview.preview(neutral, 12)
        self.assertEqual(stale_holds(revalidated), [])
        self.assertEqual(set(revalidated['selected_ids']), {independent, upstream})
        for task_id, path in ((overlapping, 'source.py'), (fixed, 'fix.py')):
            self.assertTrue(any(row['kind'] == 'write-overlap' and row['run_id'] == run['id']
                                and row['paths'] == [path, path] for row in reasons(revalidated, task_id)),
                            reasons(revalidated, task_id))

        # A later review commit makes the accepted revalidation stale again.
        (fixture.source / 'fix.py').write_text('fixed = False\n')
        (fixture.source / 'source.py').write_text('value = 3\n')
        fixture.git(fixture.source, 'commit', '-am', 'Address another review finding')
        again = preview.preview(neutral, 12)
        self.assertEqual(set(again['selected_ids']), {independent, upstream})
        self.assertEqual({row['basis'] for row in stale_holds(again)}, {'revalidation'})

        compare = preview.conflicts

        def drift(*args):
            (fixture.source / 'source.py').write_text('value = 4\n')
            return compare(*args)
        with patch.object(preview, 'conflicts', side_effect=drift):
            with self.assertRaisesRegex(ValueError, 'review validation inputs changed'):
                preview.preview(neutral, 12)

    def test_director_declared_resources_bound_batch_without_losing_other_candidates(self):
        first = self.task('Resource owner', 300, ['first.py'])
        second = self.task('Resource peer', 250, ['second.py'])
        third = self.task('Separate resource', 100, ['third.py'])
        module = runpy.run_path(str(HELPER))
        store = module['workflow'].Store(self.root, allow_unselected=True, neutral=True)
        before = self.state_bytes()
        result = module['preview'](store, 2, [first, second, third],
                                   declared_resources={first: ['one-editor'], second: ['one-editor']})
        self.assertEqual(result['selected_ids'], [first, third])
        self.assertEqual(result['deferred'][0]['reasons'],
                         [{'kind': 'exclusive-resource', 'task_id': first, 'resource': 'one-editor'}])
        self.assertEqual(self.state_bytes(), before)

    def test_required_pending_child_holds_ready_root(self):
        root = self.task('Main task', 100, ['fixture.py'])
        pending = workflow.intake(self.store, {
            'title': 'Required pending child', 'description': CRITERION, 'expected_behavior': CRITERION,
            'priority': 101, 'root_task_id': root, 'related_task_id': root, 'relation': 'subtask',
        })['id']
        result = preview.preview(self.store, 2)
        self.assertEqual(result['selected_ids'], [])
        self.assertEqual(result['deferred'][0]['reasons'], [
            {'kind': 'required-pending-work', 'pending_ids': [pending]},
        ])

    def test_shared_generated_manifest_regenerates_after_merge(self):
        package = '.skill-tree/skills/web/sample'
        manifest = package + '/references/plugin-bindings.json'
        self.write_json(manifest, {})
        (self.root / package / 'references/web-development.md').touch()
        self.write_json(preview.RESOURCE_MAP, {'sample': {'scripts': {'a.py': 'common/scripts/a.py'}}})
        self.write_json(preview.FLAVORS, {'flavors': {'web': {
            'resources': {'references/web-development.md': 'domains/web/development.md'},
        }}})
        a = self.task('Edit shared resource', 300, ['.skill-tree/common/scripts/a.py'])
        b = self.task('Edit Web resource', 299, ['.skill-tree/domains/web/development.md'])

        result = preview.preview(self.store, 2)
        self.assertEqual(result['selected_ids'], [a, b])
        self.assertEqual(result['after_merge']['shared_generated_outputs'], {manifest: [a, b]})
        self.assertEqual(result['after_merge']['regenerate_packages_for'], [a, b])

    def test_refuses_missing_checkpoint_after_initialization(self):
        self.task('Needs the retained state', 100, ['fixture.py'])
        self.store.state.unlink()
        before = self.state_bytes()
        result = self.command(check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn('restore the matching checkpoint', result.stderr)
        self.assertEqual(self.state_bytes(), before)

    def test_refuses_an_in_progress_transaction(self):
        self.write_json('.skill-tree/.transaction.json', {})
        before = self.state_bytes()
        result = self.command(check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn('recovery in progress', result.stderr)
        self.assertEqual(self.state_bytes(), before)

    def test_installed_package_runs_without_selectors(self):
        task = self.task('Package fixture', 100, ['fixture.py'])
        subprocess.run([
            'node', str(CORE / 'bin/install.js'), '--target', str(self.root), '--flavor', 'general',
            '--only', 'codex', '--skills', 'skill-tree-implement-all', '--non-interactive',
        ], text=True, capture_output=True, check=True, timeout=50)
        skill = self.root / '.agents/skills/skill-tree-implement-all'
        operation = (skill / 'SKILL.md').read_text()
        self.assertIn('An ordinary Implement All invocation starts execution for the full initial prioritized queue.', operation)
        self.assertIn('An explicit Ready preview request runs the read-only preview.', operation)
        self.assertIn('For a Director-managed operation', operation)
        self.assertIn('Use `run-advance-all` to launch eligible assignments', operation)
        self.assertIn('For a standalone operation or an explicitly selected direct project route', operation)
        self.assertIn('references/parallel-preview.md', operation)
        self.assertIn('workflow-state.py group-selection', operation)
        before = self.state_bytes()
        result = self.command(script=skill / 'scripts/parallel-preview.py')
        self.assertEqual(json.loads(result.stdout)['selected_ids'], [task])
        self.assertEqual(self.state_bytes(), before)


if __name__ == '__main__':
    unittest.main()
