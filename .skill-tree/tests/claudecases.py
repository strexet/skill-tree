"""Use the public JSON command and a fresh interpreter for every case."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'adapters/claude-code/cost.py'


class Case(unittest.TestCase):
    def call(self, data, *, error=False, command=None, version=1):
        command = command or self.command
        proc = subprocess.run([sys.executable, '-B', str(CLI), command],
                              input=json.dumps(dict(version=version, data=data)),
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.stderr, '')
        self.assertEqual(proc.returncode, 2 if error else 0, proc.stdout[:250])
        value = json.loads(proc.stdout)
        self.assertEqual(value['version'], 1)
        if error:
            self.assertEqual(value['error'], 'invalid or unavailable input')
            return
        self.assertEqual(value['command'], command)
        return value['result']
