"""Aggregate completed controllers and replay eight isolated, deterministic edits."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
from time import perf_counter


def history(root):
    accepted = {}
    for line in (root / 'task-outcomes.jsonl').read_text().splitlines():
        row = json.loads(line)
        if row.get('disposition') == 'completed':
            accepted[row['id']] = (row.get('run_id'), row['task_id'])
    rates = []
    for path in sorted((root / 'runs').glob('run-wr-*.json')):
        run = json.loads(path.read_bytes())
        tasks = set(run.get('snapshot', []))
        if (len(tasks) < 2 or run.get('mode') != 'all' or run.get('full_cycle_wave')
                or run.get('phase') != 'completed' or tasks != set(run['completed_ids'])
                or any(accepted.get(run.get('completion_refs', {}).get(t)) != (run['id'], t)
                       for t in tasks)):
            continue
        elapsed = (datetime.fromisoformat(run['finished_at']) -
                   datetime.fromisoformat(run['started_at'])).total_seconds()
        if elapsed > 0:
            rates.append((len(tasks), elapsed / len(tasks)))
    return {'groups': len(rates), 'tasks': sum(n for n, _ in rates),
            'seconds_per_task': summary([rate for _, rate in rates]) if rates else None,
            'paired_usage_and_findings': None}


def summary(values):
    return {'min': min(values), 'median': median(values), 'max': max(values)}


def git(root, *args):
    return subprocess.check_output(['git', '-C', root, '-c', 'commit.gpgSign=false',
                                    '-c', 'user.name=Replay', '-c', 'user.email=replay@example.invalid',
                                    '-c', 'core.hooksPath=/dev/null', *args], stderr=subprocess.PIPE).strip()


def replay(folder, base, width, count=8):
    start = perf_counter()
    coordinator = folder / 'coordinator'
    git(folder, 'worktree', 'add', '--detach', coordinator, base)

    def perform(i):
        worker = folder / str(i)
        git(folder, 'worktree', 'add', '--detach', worker, base)
        name = f'value{i}.py'
        (worker / name).write_text(f'value = sum(range({i + 1}00000))\n')
        subprocess.run([sys.executable, '-B', 'check.py', str(i)], cwd=worker, check=True)
        git(worker, 'commit', '-m', 'Calculate value', '--', name)
        return git(worker, 'rev-parse', 'HEAD')

    with ThreadPoolExecutor(max_workers=width) as pool:
        heads = list(pool.map(perform, range(count)))
    integrate = perf_counter()
    for head in heads:
        git(coordinator, 'cherry-pick', head)
    review = perf_counter()
    subprocess.run([sys.executable, '-B', 'check.py', *map(str, range(count))], cwd=coordinator, check=True)
    tree = git(coordinator, 'rev-parse', 'HEAD^{tree}').decode()
    end = perf_counter()
    for path in [coordinator, *(folder / str(i) for i in range(count))]:
        git(folder, 'worktree', 'remove', path)
    return dict(width=width, seconds=perf_counter() - start, tree=tree, base=base,
                integration_seconds=review-integrate, verification_seconds=end-review,
                conflicts=0, review_seconds=None, tokens=None, findings=None, postmerge=None)


def trials(rounds):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        git(root, 'init')
        for i in range(8):
            (root / f'value{i}.py').write_text('value = 0\n')
        (root / 'check.py').write_text(
            'import importlib, sys\nfor i in sys.argv[1:]:\n'
            '    n = (int(i)+1)*100000\n'
            '    if importlib.import_module("value"+i).value != n*(n-1)//2: raise ValueError(i)\n')
        git(root, 'add', '.')
        git(root, 'commit', '-m', 'Fixture')
        base = git(root, 'rev-parse', 'HEAD').decode()
        widths = [1, 2, 4, 8]
        rows = []
        for iteration in range(rounds):
            rows.extend(dict(replay(root, base, width), iteration=iteration) for width in widths)
            widths = widths[1:] + widths[:1]
        if len({r['tree'] for r in rows}) != 1:
            raise ValueError('Replay output mismatch')
        return dict(kind='fixture', rows=rows, seconds={
            width: summary([r['seconds'] for r in rows if r['width'] == width]) for width in widths})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', type=Path)
    parser.add_argument('--rounds', type=int, default=4)
    args = parser.parse_args()
    print(json.dumps({'history': history(args.history) if args.history else None,
                      'replay': trials(args.rounds)}, indent=2))
