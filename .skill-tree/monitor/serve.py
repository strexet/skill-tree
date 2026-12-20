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


def create_server(roots, *, names=None, hosts=(), director=None, run_ids=(), usage=None, chats=None):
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
    server = Monitor(projects, names=names, assets=assets, observer=Observer)
    server.history = {'/history/' + name: History(project, indexes.get(project.root))
                      for name, project in projects.items()}
    return server


def current_project():
    here = Path.cwd()
    for root in (here, *here.parents):
        if (root / '.skill-tree').exists() or (root / '.git').exists():
            return root
    return here


def main(argv=None, *, opener=None):
    if argv is None:
        argv = sys.argv[1:]
    if argv == ['--guide']:
        print(resource('delivery.md').decode('utf-8'), end='')
        return
    parser = argparse.ArgumentParser(prog='skill-tree monitor' if opener else None,
                                     description=__doc__, epilog='Use --guide alone for offline instructions.')
    if opener:
        parser.add_argument('--all', action='store_true', help='Collect trusted Director queues and registered projects')
        parser.add_argument('--no-open', action='store_true', help='Print the private link without opening Safari')
    parser.add_argument('projects', metavar='PROJECT', type=Path, nargs='*' if opener else '+',
                        help='Canonical project roots' + (' (default: nearest project)' if opener else ''))
    parser.add_argument('--director', type=Path, help='Registered Director workspace for all selected projects')
    parser.add_argument('--run', action='append', default=[], metavar='DR-ID', help='Exact Director run ID, repeatable')
    parser.add_argument('--no-chats', action='store_true', help='Skip local Codex and Claude Code metadata')
    args = parser.parse_args(argv)
    names = None
    if opener and args.all:
        if args.projects or args.director or args.run:
            parser.error('--all cannot be combined with PROJECT, --director or --run')
        from discovery import discover
        try:
            names = discover()
            args.projects = list(names)
        except ValueError as error:
            parser.error(str(error))
    chats = None
    if not args.no_chats:
        from chats import ChatSources
        chats = ChatSources()
    try:
        if opener:
            args.projects = args.projects or [current_project()]
            if any(not (root / '.skill-tree/documents/future.json').is_file() for root in args.projects):
                parser.error('No Skill Tree queue found. Run inside a project or pass the main project root.')
        server = create_server(args.projects, names=names, director=args.director, run_ids=args.run, chats=chats)
    except (OSError, ValueError, RuntimeError):
        parser.error('Cannot open the local monitor. Check the physical project roots and local access.')
    url = server.origin + '/#' + server.key
    if opener and not args.no_open and opener(url):
        print('Monitor opened in Safari. Press Ctrl+C to stop the monitor.', file=sys.stderr)
    else:
        if opener and not args.no_open:
            print('Could not open Safari automatically.', file=sys.stderr)
        print('Open the private local link. Press Ctrl+C to stop the monitor.', file=sys.stderr)
        print(url, flush=True)
    server.run()


if __name__ == '__main__':
    main()
