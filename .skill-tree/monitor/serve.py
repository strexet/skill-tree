"""Start the local Skill Tree workspace for the selected canonical projects."""
import argparse
from pathlib import Path
from pkgutil import get_data
import sys

from access import Monitor, register
from activity import Activity
from updates import Observer
from history import History


class ProjectActivity(Activity):
    def __init__(self, director, selected, chats):
        super().__init__(director, selected)
        self.chats = chats

    def read(self, project):
        frame = super().read(project)
        if self.chats is not None:
            frame.update(self.chats.snapshot(project.root))
        return frame


def resource(name):
    # The sibling access module has a loader both in the source tree and in a zipapp.
    data = get_data('access', name)
    if data is None:
        raise OSError('Missing monitor resource')
    return data


def create_server(roots, *, hosts=(), director=None, run_ids=(), usage=None, chats=None):
    """Trusted integrations can bind prequalified usage indexes by canonical project path."""
    assets = {'/': ('text/html', resource('desktop.html')),
              '/desktop.css': ('text/css', resource('desktop.css')),
              '/desktop.js': ('text/javascript', resource('desktop.js'))}
    projects = register(roots)
    records, selected = tuple(hosts), tuple(run_ids)
    for project in projects.values():
        project.hosts = records
        project.presenter = ProjectActivity(director, selected, chats)
    indexes = {}
    if usage:
        from usage import UsageIndex
        indexes = {root: value for root, value in usage.items() if isinstance(value, UsageIndex)}
    server = Monitor(projects, assets=assets, observer=Observer)
    server.history = {'/history/' + name: History(project, indexes.get(project.root))
                      for name, project in projects.items()}
    return server


def main():
    if sys.argv[1:] == ['--guide']:
        print(resource('delivery.md').decode('utf-8'), end='')
        return
    parser = argparse.ArgumentParser(description=__doc__, epilog='Use --guide alone for offline instructions.')
    parser.add_argument('projects', metavar='PROJECT', type=Path, nargs='+')
    parser.add_argument('--director', type=Path, help='Registered Director workspace for all selected projects')
    parser.add_argument('--run', action='append', default=[], metavar='DR-ID', help='Exact Director run ID, repeatable')
    parser.add_argument('--no-chats', action='store_true', help='Skip local Codex and Claude Code metadata')
    args = parser.parse_args()
    chats = None
    if not args.no_chats:
        from chats import ChatSources
        chats = ChatSources()
    try:
        server = create_server(args.projects, director=args.director, run_ids=args.run, chats=chats)
    except (OSError, ValueError, RuntimeError):
        parser.error('Cannot open the local monitor. Check the physical project roots and local access.')
    print('Open the private local link. Press Ctrl+C to stop the monitor.', file=sys.stderr)
    print(server.origin + '/#' + server.key, flush=True)
    server.run()


if __name__ == '__main__':
    main()
