"""Start the local Skill Tree workspace for the selected canonical projects."""
import argparse
from pathlib import Path
import sys

from access import Monitor, register
from activity import Activity
from updates import Observer
from history import History


def create_server(roots, *, hosts=(), director=None, run_ids=(), usage=None):
    """Trusted integrations can bind prequalified usage indexes by canonical project path."""
    root = Path(__file__).resolve().parent
    assets = {'/': ('text/html', (root / 'desktop.html').read_bytes()),
              '/desktop.css': ('text/css', (root / 'desktop.css').read_bytes()),
              '/desktop.js': ('text/javascript', (root / 'desktop.js').read_bytes())}
    projects = register(roots)
    records, selected = tuple(hosts), tuple(run_ids)
    for project in projects.values():
        project.hosts = records
        project.presenter = Activity(director, selected)
    indexes = {}
    if usage:
        from usage import UsageIndex
        indexes = {root: value for root, value in usage.items() if isinstance(value, UsageIndex)}
    server = Monitor(projects, assets=assets, observer=Observer)
    server.history = {'/history/' + name: History(project, indexes.get(project.root))
                      for name, project in projects.items()}
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('projects', metavar='PROJECT', type=Path, nargs='+')
    parser.add_argument('--director', type=Path, help='Registered Director workspace for all selected projects')
    parser.add_argument('--run', action='append', default=[], metavar='DR-ID', help='Exact Director run ID, repeatable')
    args = parser.parse_args()
    try:
        server = create_server(args.projects, director=args.director, run_ids=args.run)
    except (OSError, ValueError, RuntimeError):
        parser.error('Cannot open the local monitor. Check the physical project roots and local access.')
    print('Open the private local link. Press Ctrl+C to stop the monitor.', file=sys.stderr)
    print(server.origin + '/#' + server.key, flush=True)
    server.run()


if __name__ == '__main__':
    main()
