"""Tracked legacy worktrees need a narrower proof than a standalone profile relocation."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

cases = runpy.run_path(str(Path(__file__).with_name('test-director-package-update.py')))
U = cases['U']
WS = U.D.WS
WF = U.D.WF
CORE = cases['CORE']


class Legacy(unittest.TestCase):
    def test_exact_legacy_authority_proof_and_reversal(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', cases['qualification'].HOST.env, clear=True):
            base = Path(tmp).resolve()
            owner, previous, peer = (base/name for name in ['canonical', 'previous', 'retained'])
            fixture = cases['fixture'].DirectorAreaBindingTests()
            git = fixture.git
            qid = fixture.init_repo(owner)
            branch, rid = 'feature/remaining-work', WF.identity('WR')
            git(owner, 'worktree', 'add', '-b', branch, str(previous))
            for root in (owner, previous):
                cases['native_install'](CORE, root, 'general', [('codex', 'skill-tree-add-pending-task')])
            tid = WF.identity('T')
            state = json.loads((owner/U.STATE).read_bytes())
            run = dict(id=rid, phase='blocked', stop_reason='Owner answer required', current_task_id=None,
                       admitted_task_ids=[tid], workspace_state='ready', workspace={
                           'branch': branch, 'worktree_id': rid, 'repo_id': WS.repo_id(owner)})
            state['run_registry'].update(runs={rid: run}, claims={tid: rid})
            for root in (owner, previous):
                (root/U.STATE).write_text(WF.dump(state))
            git(previous, 'add', '-f', U.PROFILE, U.STATE, '.skill-tree/installation/source',
                '.skill-tree/installation/manager.js', '.skill-tree/installation/package.json', '.agents')
            git(previous, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null', 'commit', '-m', 'Inherited install')
            git(owner, 'worktree', 'move', str(previous), str(peer))
            locator = WS.runtime(owner)
            locator['worktrees'][rid] = str(peer)
            WS.atomic(WS.runtime_file(owner), locator)
            original = (peer/U.PROFILE).read_bytes()
            proof = dict(run_id=rid, queue_id=qid, root=str(owner), head=WS.local_git_text(peer, 'rev-parse', 'HEAD'),
                         state_sha256=U.fingerprint(owner/U.STATE), profile_sha256=U.digest(original))
            rec = dict(root=str(peer), kind='worktree', id='retained', legacy=proof)
            seen = dict(coordinator=str(owner), git=[], files={}, directories=[])
            before = {path: path.read_bytes() for path in (WS.runtime_file(owner), owner/U.STATE, peer/U.STATE, owner/U.PROFILE)}
            extra = peer/'unrelated.txt'
            extra.write_text('keep')
            for invalid in [None, dict(proof, head='1'*40), dict(proof, run_id=WF.identity('WR')),
                            dict(proof, state_sha256='0'*64), dict(proof, root=str(previous))]:
                with self.assertRaises((U.UpdateHold, ValueError)):
                    U.native(CORE, 'preview', dict(rec, legacy=invalid), seen)
            git(peer, 'branch', '-m', 'feature/changed')
            with self.assertRaises((U.UpdateHold, ValueError)):
                U.native(CORE, 'preview', rec, seen)
            git(peer, 'branch', '-m', branch)
            previous.mkdir()
            with self.assertRaises((U.UpdateHold, ValueError)):
                U.native(CORE, 'preview', rec, seen)
            previous.rmdir()
            managed = peer/'.agents/skills/skill-tree-add-pending-task/SKILL.md'
            raw = managed.read_bytes()
            managed.write_bytes(raw + b'edit')
            with self.assertRaises((U.UpdateHold, ValueError)):
                U.native(CORE, 'preview', rec, seen)
            managed.write_bytes(raw)
            plan = U.native(CORE, 'preview', rec, seen)
            self.assertEqual((peer/U.PROFILE).read_bytes(), original)
            op = WF.identity('DU')
            U.job_dir(owner, op).mkdir(parents=True)
            args = (rec, seen, plan, op, U.seal(plan))
            result = U.native(CORE, 'apply', *args)
            U.native(CORE, 'new', *args)
            self.assertEqual(json.loads((peer/U.PROFILE).read_bytes())['project_root'], str(peer))
            U.native(CORE, 'rollback', *args, result['last_sha256'])
            U.native(CORE, 'old', *args)
            self.assertEqual((peer/U.PROFILE).read_bytes(), original)
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            self.assertEqual(extra.read_text(), 'keep')


if __name__ == '__main__':
    unittest.main()
