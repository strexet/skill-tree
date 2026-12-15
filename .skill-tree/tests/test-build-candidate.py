"""Exercise the owned test-build recipe through actual workflow check entrypoints."""

from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "common/scripts/workflow-state.py"
SPEC = importlib.util.spec_from_file_location("workflow_build_candidate_fixture", SOURCE)
wf = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wf)
FIX = "T-50c03d22-1e91-491f-95c9-16a48574ff23"
OUTCOME = "O-e765de54-dcd4-4371-898a-8333560cc302"
GUARD = "Assets/Rules.cs"
SIGNING = "ProjectSettings/Player.asset"
ARTIFACT = "Build/test.apk"
ASSERTION = "Inspect the exact test build artifact from the selected source."


class BuildCandidateTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.store = wf.Store(self.root)
        self.git("init", "-q")
        self.put(GUARD, "The old tutorial shows the hand.")
        self.put("Assets/Legacy.cs", "The legacy tutorial fallback.")
        self.put(SIGNING, "temporarySigning: false")
        self.git("add", "Assets", "ProjectSettings")
        self.git("commit", "-qm", "original")
        self.original = self.git("rev-parse", "HEAD")
        self.put(GUARD, "The Large Straight guard suppresses the hand.")
        self.git("add", GUARD)
        self.git("commit", "-qm", "agreed fix guard")
        self.fix = self.git("rev-parse", "HEAD")
        self.put(".skill-tree/documents/future.md",
                 "# Future Work\n\n## Pending Task Format\n\n## Pending Queue\n\n## Prioritized Next Changes\n\n## Backlog\n")
        self.put(".skill-tree/config/repository.json", {"role":"source", "schema":1, "recipes":{"fixture-build":{
            "lane":"player", "argv":["fixture-unity-build"], "input_paths":[SIGNING],
            "build_candidate":{"source_paths":["Assets","ProjectSettings"],"temporary_paths":[SIGNING]},
        }}})
        pending = wf.intake(self.store, {"title":"Verify test build", "description":"Use the reviewed candidate.",
                                         "expected_behavior":"Inspect the test artifact."})
        check = {"id":"build", "recipe_id":"fixture-build", "criteria":["Verify the exact test build."],
                 "sources":[GUARD,SIGNING], "parameters":{}, "assertion":ASSERTION, "timing":"immediate"}
        body = ("Goal:\n- Verify the exact test build.\n\nTouch:\n- Candidate source and output.\n\n"
                "Validation:\n```json\n"+json.dumps({"checks":[check]})+
                "\n```\n\nAcceptance:\n- Verify the exact test build.\n")
        self.task = wf.process(self.store, {"selectors":[pending["id"]],
           "dispositions":{pending["id"]:{"status":"promoted","reason":"The fixture declares exact source obligations."}},
           "tasks":[{"title":"Verify test build","body":body,"parent_pending_ids":[pending["id"]]}]})["created_ids"][0]
        wf.begin_task(self.store, {"task_id":self.task})
        wf.mark_implemented(self.store, {"task_id":self.task,"changed_files":[GUARD]})
        self.selector = {"task_id":self.task, "check_id":"build"}
        self.put(".skill-tree/history/task-outcomes.jsonl", json.dumps({"task_id":FIX, "id":OUTCOME,
                 "disposition":"completed", "commits":[self.fix[:11]]}) + "\n")

    def put(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(content) if isinstance(content, dict) else content)
        return {"path":relative,"sha256":wf.file_hash(path)}

    def git(self, *argv):
        return subprocess.check_output(["git","-c","user.name=Fixture","-c","user.email=fixture@example.invalid",
                                        "-C",str(self.root),*argv], text=True, timeout=10).strip()

    def candidate(self):
        return {"commit":self.git("rev-parse","HEAD"), "tree":self.git("rev-parse","HEAD^{tree}")}

    def observed(self, filename, **fields):
        return self.put(filename, {"schema":1, "origin":"skill-tree-host", "reference":"Observed fixture instruction.",
                                   "candidate":self.candidate(), **fields})

    def request(self, proof=None, purpose="test", **agreement_details):
        pins = {} if purpose != "test" else {FIX:proof or {"kind":"recorded-fix","outcome_id":OUTCOME,"commit":self.fix}}
        approval = self.observed("Evidence/agreement.json", kind="test-build-agreement", purpose=purpose,
                                 fixes=sorted(pins), artifact=ARTIFACT, **agreement_details)
        identity = self.put("Evidence/runner.txt", "Controlled execution session.")
        deadline = (datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat()
        return {**self.selector, "build_candidate":{"agreement":approval,"fixes":pins},
            "execution":{"project_root":str(self.root),"authorization":"Isolated fixture.",
                         "profile_id":"fixture","deadline_utc":deadline,"cleanup_seconds":5,
                         "tool_identity":"fixture","session_identity":"session","fixture_identity":"controlled",
                         "build_identity":"exact-git-candidate","identity_evidence":[identity]}}

    def prepare(self, **kwargs):
        return wf.prepare_check(self.store, self.request(**kwargs))

    def launch(self, attempt, changes):
        return wf.verify_build_launch(self.store, {**self.selector,"attempt_id":attempt["attempt_id"],
                                                   "temporary_changes":changes})

    def result(self, attempt, launch, artifact, **extras):
        proof = self.observed("Evidence/result.json", kind="test-build-result", attempt=attempt["attempt_id"],
                              launch=launch["digest"], artifact=artifact, observed_changes=launch["changes"],
                              restored=True, **extras)
        return {**self.selector,"attempt_id":attempt["attempt_id"],"result":"pass",
                "classification":"executed-control","actual_lane":"player",
                "environment_identity":attempt["environment_identity"],
                "assertions":[{"assertion":ASSERTION,"result":"pass"}],"evidence":[proof],
                "cleanup":"The controlled source was restored.","build_result":proof}

    def test_completed_fix_absent_or_reverted_blocks_preflight(self):
        self.git("checkout", "--detach", self.original)
        with self.assertRaisesRegex(wf.WorkflowError, "candidate.*fix|Recorded fix"):
            self.prepare()
        self.git("checkout", "--detach", self.fix)
        self.git("revert", "--no-edit", self.fix)
        with self.assertRaisesRegex(wf.WorkflowError, "candidate.*fix|Recorded fix"):
            self.prepare()

    def test_equivalent_review_matches_current_candidate_bytes(self):
        self.put(GUARD, "The alternate guard preserves verified behavior.")
        self.git("commit", "-qam", "equivalent")
        sources = {GUARD:wf.file_hash(self.root/GUARD)}
        bad = self.observed("Evidence/equivalent-test.json", kind="equivalent-fix-check", fix=FIX,
                            sources=sources, status="failed")
        proposal = self.observed("Evidence/equivalent.json", kind="equivalent-fix", fix=FIX,
                                 sources=sources, evidence=bad)
        with self.assertRaisesRegex(wf.WorkflowError, "passing check"):
            self.prepare(proof={"kind":"equivalent","receipt":proposal})
        control = self.observed("Evidence/equivalent-test.json", kind="equivalent-fix-check", fix=FIX,
                                sources=sources, status="passed")
        proof = self.observed("Evidence/equivalent.json", kind="equivalent-fix", fix=FIX,
                              sources=sources, evidence=control)
        attempt = self.prepare(proof={"kind":"equivalent","receipt":proof})
        self.assertEqual(attempt["build_preflight"]["candidate"], self.candidate())

    def test_exact_fix_bytes_admit_equivalent_git_commit(self):
        self.git("commit", "--amend", "-qm", "independent application of the fix")
        self.assertNotEqual(self.candidate()["commit"],self.fix)
        attempt = self.prepare()
        self.assertEqual(attempt["build_preflight"]["fixes"][FIX]["commit"],self.fix)

    def test_all_recorded_production_changes_and_deletions_must_be_present(self):
        self.put(GUARD, "The final agreed guard suppresses both hand variants.")
        self.git("rm","-q","Assets/Legacy.cs")
        self.git("commit","-qam","finish guard and remove fallback")
        complete = self.git("rev-parse","HEAD")
        self.put(".skill-tree/history/task-outcomes.jsonl",json.dumps({"task_id":FIX,"id":OUTCOME,
                 "disposition":"completed","commits":[self.fix[:11],complete[:11]]})+"\n")
        self.git("checkout","--detach",self.fix)
        with self.assertRaisesRegex(wf.WorkflowError,"candidate tree"):
            self.prepare()
        sources={GUARD:wf.file_hash(self.root/GUARD)}
        report=self.observed("Evidence/equivalent-check.json",kind="equivalent-fix-check",fix=FIX,
                             sources=sources,status="passed")
        equivalent=self.observed("Evidence/equivalent.json",kind="equivalent-fix",fix=FIX,
                                 sources=sources,evidence=report)
        with self.assertRaisesRegex(wf.WorkflowError,"complete recorded fix footprint"):
            self.prepare(proof={"kind":"equivalent","receipt":equivalent})
        self.git("checkout","--detach",complete)
        attempt=self.prepare()
        proof=attempt["build_preflight"]["fixes"][FIX]
        self.assertEqual(set(proof["covered_commits"]),{self.fix,complete})
        self.assertEqual(proof["removed"],["Assets/Legacy.cs"])

    def test_scoped_postponement_and_stale_owner_choice(self):
        self.git("checkout", "--detach", self.original)
        postponed = self.observed("Evidence/postpone.json", kind="postponed-fix", fix=FIX,
                                  reason="The scoped baseline case needs the original guard behavior.")
        self.git("checkout", "--detach", self.fix)
        with self.assertRaisesRegex(wf.WorkflowError, "candidate"):
            self.prepare(proof={"kind":"postponed","receipt":postponed})
        self.git("checkout", "--detach", self.original)
        attempt = self.prepare(proof={"kind":"postponed","receipt":postponed})
        self.assertEqual(attempt["build_preflight"]["fixes"][FIX]["kind"], "postponed")

    def test_signing_restore_and_artifact_binding(self):
        local = json.loads((self.root/'.skill-tree/config/repository.json').read_text())
        self.put('.skill-tree/installation/profile.json', {
            'identity': 'repository-local', 'recipes': local['recipes'],
            'inputs': wf.fingerprints(self.store,[SIGNING]),
        })
        signing_bytes = "temporarySigning: true"
        attempt = self.prepare(temporary_changes={SIGNING:wf.digest(signing_bytes.encode())})
        original = (self.root/SIGNING).read_text()
        unapproved = self.put(SIGNING,signing_bytes+"\nDisableTutorialFix: true")
        with self.assertRaisesRegex(wf.WorkflowError,"candidate agreement"):
            self.launch(attempt,{SIGNING:unapproved["sha256"]})
        temporary = self.put(SIGNING,signing_bytes)
        launch = self.launch(attempt,{SIGNING:temporary["sha256"]})
        artifact = self.put(ARTIFACT,"Controlled built APK bytes.")
        receipt = self.result(attempt, launch, artifact)
        with self.assertRaises(wf.WorkflowError):
            wf.record_check(self.store,receipt)
        self.put(SIGNING,original)
        self.put(ARTIFACT,"Mismatched artifact bytes.")
        with self.assertRaisesRegex(wf.WorkflowError,"evidence|artifact"):
            wf.record_check(self.store,receipt)
        self.put(ARTIFACT,"Controlled built APK bytes.")
        checked = wf.record_check(self.store,receipt)
        self.assertEqual(checked["build_receipt"]["artifact"]["sha256"],artifact["sha256"])
        wf.validate_task_checks(self.store,self.task)
        self.git("commit","--allow-empty","-qm","different candidate with the same tree")
        with self.assertRaisesRegex(wf.WorkflowError,"exact candidate"):
            wf.validate_task_checks(self.store,self.task)

    def test_rejects_dirty_source_unknown_changes_and_unlaunched_build(self):
        before = (self.root/GUARD).read_text()
        self.put(GUARD,"Changed before preflight.")
        with self.assertRaisesRegex(wf.WorkflowError,"clean|dirty"):
            self.prepare()
        self.put(GUARD,before)
        attempt = self.prepare()
        self.put(GUARD,"Unauthorized mutation.")
        with self.assertRaisesRegex(wf.WorkflowError,"temporary|source"):
            self.launch(attempt,{})
        self.put(GUARD,before)
        artifact = self.put(ARTIFACT,"Unlaunched build fixture.")
        receipt = self.result(attempt,{"digest":"0"*64,"changes":{}},artifact)
        with self.assertRaisesRegex(wf.WorkflowError,"launch"):
            wf.record_check(self.store,receipt)

    def test_existing_artifact_needs_scoped_replacement_and_fresh_bytes(self):
        old = self.put(ARTIFACT,"Earlier candidate output.")
        with self.assertRaisesRegex(wf.WorkflowError,"fresh build output"):
            self.prepare()
        attempt = self.prepare(replace_artifact=old)
        launch = self.launch(attempt,{})
        with self.assertRaisesRegex(wf.WorkflowError,"previous artifact bytes"):
            wf.record_check(self.store,self.result(attempt,launch,old))
        updated = self.put(ARTIFACT,"Current observed candidate output.")
        self.assertEqual(self.launch(attempt,{})["status"],"existing")
        self.assertEqual(wf.record_check(self.store,self.result(attempt,launch,updated))["result"],"pass")

    def test_ignored_source_blocks_preflight(self):
        self.put('.git/info/exclude', 'Assets/Local.cs\n')
        self.put('Assets/Local.cs', 'Untracked and ignored source.')
        with self.assertRaisesRegex(wf.WorkflowError, 'protected source is clean'):
            self.prepare()

    def test_candidate_rejects_an_inherited_alternate_git_index(self):
        with patch.dict('os.environ', {'GIT_INDEX_FILE':str(self.root/'foreign.index')}):
            with self.assertRaisesRegex(wf.WorkflowError, 'inherited setting GIT_INDEX_FILE'):
                self.prepare()

    def test_recipe_change_blocks_original_launch_and_allows_clean_retry(self):
        attempt = self.prepare()
        path = '.skill-tree/config/repository.json'
        recipes = json.loads((self.root/path).read_text())
        recipes['recipes']['fixture-build']['argv'] = ['different-build-tool']
        self.put(path, recipes)
        with self.assertRaisesRegex(wf.WorkflowError, 'identity changed before launch|execution session'):
            self.launch(attempt, {})
        identity = {**self.selector, 'attempt_id':attempt['attempt_id']}
        observation = wf.reconcile_check(self.store, {**identity, 'action':'inspect'})
        self.assertTrue(observation['unlaunched'])
        request = {**identity, 'action':'cancel', 'expected_key':observation['expected_key'],
                   'expected_definition':observation['expected_definition'], 'observed':observation['observed'],
                   'cleanup':'No process launched. Original settings were restored.'}
        original = (self.root/SIGNING).read_text()
        self.put(SIGNING, 'Temporary signing bytes.')
        drift = wf.reconcile_check(self.store,{**identity, 'action':'inspect'})
        with self.assertRaisesRegex(wf.WorkflowError, 'build files and permissions must be restored'):
            wf.reconcile_check(self.store, {**request, 'observed':drift['observed']})
        self.put(SIGNING, original)
        cancelled = wf.reconcile_check(self.store, request)
        self.assertEqual(cancelled['status'], 'cancelled-no-result')
        self.assertEqual(wf.reconcile_check(self.store, request), cancelled)
        next_attempt = self.prepare()
        self.assertNotEqual(next_attempt['attempt_id'], attempt['attempt_id'])
        launch = self.launch(next_attempt, {})
        self.assertEqual(launch['status'], 'verified')
        launched = {**self.selector, 'attempt_id':next_attempt['attempt_id']}
        current = wf.reconcile_check(self.store, {**launched, 'action':'inspect'})
        self.assertNotIn('unlaunched', current)
        with self.assertRaisesRegex(wf.WorkflowError, 'requires cleanup evidence'):
            wf.reconcile_check(self.store, {**request, **launched, 'observed':current['observed'],
                                           'expected_key':current['expected_key'],
                                           'expected_definition':current['expected_definition']})

    def test_unlaunched_profile_input_drift_can_be_reconciled(self):
        declaration = '.skill-tree/validation-recipes.json'
        recipes = json.loads((self.root/'.skill-tree/config/repository.json').read_text())['recipes']
        self.put(declaration, {'schema':1, 'recipes':recipes})
        recipe = recipes['fixture-build']
        recipe['input_paths'] = [declaration, SIGNING]
        self.put('.skill-tree/installation/profile.json', {
            'identity':'repository-local', 'recipes':recipes,
            'inputs':wf.fingerprints(self.store, recipe['input_paths']),
        })
        attempt = self.prepare()
        recipe['argv'] = ['updated-build']
        self.put(declaration, {'schema':1, 'recipes':recipes})
        identity = {**self.selector, 'attempt_id':attempt['attempt_id']}
        observation = wf.reconcile_check(self.store, {**identity, 'action':'inspect'})
        self.assertTrue(observation['stale'])
        self.assertTrue(observation['unlaunched'])
        self.assertEqual(observation['observed']['recipe_inputs'][declaration], wf.file_hash(self.root/declaration))
        cancelled = wf.reconcile_check(self.store, {**identity, 'action':'cancel',
            'expected_key':observation['expected_key'], 'expected_definition':observation['expected_definition'],
            'observed':observation['observed'], 'cleanup':'No process launched after recipe declaration changed.'})
        self.assertEqual(cancelled['status'], 'cancelled-no-result')

    def test_changed_agreement_cannot_record_a_passing_build(self):
        attempt = self.prepare()
        launch = self.launch(attempt, {})
        result = self.result(attempt, launch, self.put(ARTIFACT, 'Controlled current output.'))
        self.put('Evidence/agreement.json', 'Changed approved intent after launch.')
        with self.assertRaises(wf.WorkflowError):
            wf.record_check(self.store, result)

    def test_current_receipts_fail_closed_when_guarded_evidence_disappears(self):
        attempt = self.prepare()
        launch = self.launch(attempt, {})
        artifact = self.put(ARTIFACT, 'Controlled current output.')
        record = wf.record_check(self.store, self.result(attempt, launch, artifact))
        stored = {**record}
        stored.pop('build_receipt')
        with self.assertRaisesRegex(wf.WorkflowError, 'original candidate receipt'):
            wf.verify_current_build_receipt(self.store, attempt['recipe'], stored)
        with self.assertRaisesRegex(wf.WorkflowError, 'original candidate receipt'):
            wf.verify_current_build_receipt(self.store, {'lane': 'player'}, record)
        task = wf.validation_task(self.store, self.task)
        check, = wf.check_specs(task)
        state = self.store.load()
        self.assertIsNotNone(wf.retained_revalidation_check(self.store, state, task, check,
                                                           {'result':record}, historical=True))
        self.assertIsNone(wf.retained_revalidation_check(self.store, state, task, check,
                                                        {'result':stored}, historical=True))

    def test_shorter_launch_deadline_is_rechecked(self):
        request=self.request()
        trigger=datetime.now(timezone.utc)+timedelta(seconds=60)
        request["launch"]={"assertion":ASSERTION,"cheaper_evidence_insufficient":"The exact candidate must be built.",
                           "authorization":"Isolated fixture.","deadline_utc":trigger.isoformat(),"cleanup_seconds":5,
                           "project_root":str(self.root),"execution_profile":"fixture"}
        attempt=wf.prepare_check(self.store,request)
        class AdvancedClock(datetime):
            @classmethod
            def now(cls,tz=None):
                return trigger+timedelta(seconds=10)
        with patch.object(wf,"datetime",AdvancedClock), self.assertRaisesRegex(wf.WorkflowError,"original build launch deadline"):
            self.launch(attempt,{})


if __name__ == "__main__":
    unittest.main()
