"""Existing host owns the write and existing validation owns the receipt."""
from copy import deepcopy
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

here = Path(__file__).parent
focus = runpy.run_path(str(here.parents[0] / 'common/scripts/workflow-focus.py'))
wf = runpy.run_path(str(here / 'test-workflow-state.py'))['wf']
digest = focus['digest']


class Changes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.p = self.root / 'file.py'
        self.data = b'def x():\r\n    return 1\r\n\r\ndef y():\r\n    return 1\r\n'
        self.p.write_bytes(self.data)
        self.request = dict(root=str(self.root), path='file.py', sha256=digest(self.data),
                            mode=self.p.stat().st_mode, declaration='x', span=[1, 2],
                            edits=[dict(lines=[2,2], original='    return 1\r\n', replacement='    return 2\r\n')])

    def preview(self, **kw):
        spec = {**deepcopy(self.request), **kw}
        return focus['edit_scope'](dict(spec=spec, expected=digest(spec)))

    def test_host_applies_one_exact_match(self):
        result = self.preview()
        self.assertEqual(self.p.read_bytes(), self.data)
        updated = self.data.replace(b'return 1', b'return 2', 1)
        self.p.write_bytes(updated)
        self.assertEqual(result['predicted'], digest(self.p.read_bytes()))
        self.assertEqual(result['mode'], self.p.stat().st_mode)
        self.assertEqual(updated[updated.index(b'def y'):], self.data[self.data.index(b'def y'):])
        with self.assertRaises(ValueError):
            self.preview()

    def test_scope_and_identity_failures(self):
        (self.root / 'link.py').symlink_to(self.p)
        for kw in [dict(path='../file.py'), dict(path='link.py'), dict(span=[1,5]), dict(mode=0),
                   dict(span=[True,2]), dict(edits=self.request['edits']*2), dict(declaration='y')]:
            with self.assertRaises(ValueError):
                self.preview(**kw)
        for extra in [b'def x():\r\n    pass\r\n', b'def wrap():\r\n    def x(): pass\r\n']:
            self.p.write_bytes(self.data+extra)
            with self.assertRaises(ValueError):
                self.preview(sha256=digest(self.p.read_bytes()))
        for extra in [b'    return 1\r\n', b'    def inner(): return 1\r\n']:
            self.p.write_bytes(self.data[:self.data.index(b'\r\n\r\n')+2]+extra)
            with self.assertRaises(ValueError):
                self.preview(sha256=digest(self.p.read_bytes()), span=[1,3])

    def inputs(self, arg='file.py', declared=None):
        recipe = {'runtime_inputs':{'paths':declared or [],'git':'unused'}}
        return wf.effective_check_inputs(self.root, recipe, [sys.executable, arg])

    def test_mode_platform_option_and_untracked(self):
        baseline = self.inputs()
        self.assertEqual(baseline, self.inputs(str(self.p)))
        self.assertEqual(baseline, self.inputs('--source=file.py'))
        self.p.chmod(0o755)
        self.assertNotEqual(baseline, self.inputs())
        current = self.inputs()
        with patch.object(wf.sys, 'platform', 'other'):
            self.assertNotEqual(current, self.inputs())
        folder = self.root / 'dir'
        folder.mkdir()
        old = self.inputs(declared=['dir'])
        new = folder/'untracked.py'
        new.write_bytes(self.data)
        added = self.inputs(declared=['dir'])
        self.assertNotEqual(old, added)
        new.chmod(0o755)
        self.assertNotEqual(added, self.inputs(declared=['dir']))
        new.unlink()
        self.assertEqual(old, self.inputs(declared=['dir']))

    def test_unverified_paths(self):
        (self.root/'dir').mkdir()
        for target in ('file.py', 'absent'):
            link = self.root/'link'
            link.symlink_to(target)
            with self.assertRaises(wf.WorkflowError):
                self.inputs('link')
            with self.assertRaises(wf.WorkflowError):
                wf.fingerprints(wf.Store(self.root), ['link'])
            link.unlink()
        for path in ('dir/../file.py','dir/../absent'):
            with self.assertRaises(wf.WorkflowError):
                self.inputs(path)
        with self.assertRaises(wf.WorkflowError):
            self.inputs(declared=['absent'])


if __name__ == '__main__':
    unittest.main()
