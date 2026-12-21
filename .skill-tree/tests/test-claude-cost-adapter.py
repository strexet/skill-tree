"""Discover Claude adapter tests in both the project runner and unittest."""
import importlib.util
from pathlib import Path
import unittest


def load_tests(loader, tests, pattern):
    directory = Path(__file__).resolve().parents[1] / 'adapters/claude-code/tests'
    paths = sorted(directory.glob('test-*.py'))
    if not paths:
        raise RuntimeError('Claude adapter tests missing')
    for path in paths:
        spec = importlib.util.spec_from_file_location('claude_cases_' + path.stem[5:], path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        suite = loader.loadTestsFromModule(module)
        if not suite.countTestCases():
            raise RuntimeError(path.name)
        tests.addTests(suite)
    return tests


if __name__ == '__main__':
    unittest.main()
