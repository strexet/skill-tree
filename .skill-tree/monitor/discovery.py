"""One startup selection from explicitly trusted local Director installations."""
from pathlib import Path
import sys

from snapshot import INDEX, TEXT, Window, area_label, director_tables, owner, require, root_path, valid


INVALID = (OSError, ValueError, TypeError, KeyError, RuntimeError, OverflowError)


def physical(value):
    require(isinstance(value, str) and Path(value).is_absolute())
    return root_path(value)


def director_queue(root):
    # A registry-only installation has no Core queue. Never follow a worktree
    # or consult a child binding to locate a coordinator's own checkout.
    window = Window({})
    docs = root / '.skill-tree/documents'
    if window.watch(docs) is None:
        return None
    window.directory(docs)
    if window.watch(root / INDEX) is None:
        return None
    window.file(root / INDEX)
    window.file(root / TEXT)
    window.directory(root / '.git')
    canonical, qid, common = owner(window, root)
    require(canonical == root and common == root / '.git' and valid(qid, 'Q'))
    window.verify()
    return qid


def director_name(root):
    if root.name == '.director' and root.parent.name == '.skill-tree':
        root = root.parent.parent
    return 'Director · ' + root.name


def registered_projects(director):
    registry = Window({})
    director = physical(director)
    areas, bindings = director_tables(registry, director)
    projects = {}
    skipped = 0
    for name, area in areas.items():
        try:
            effects = area['allowed_effects']
            require(isinstance(effects, list))
            if 'status' not in effects:
                continue
            qid = area['queue_id']
            require(valid(qid, 'Q'))
            binding = bindings[qid]
            window = Window({})
            root = physical(binding['root'])
            common = root / '.git'
            area_label(window, name, area, binding, root, common)
            require(owner(window, root) == (root, qid, common))
            window.directory(root / '.skill-tree')
            window.directory(root / '.skill-tree/documents')
            window.file(root / INDEX)
            window.verify()
            projects[qid] = root
        except INVALID:
            skipped += 1
    try:
        qid = director_queue(director)
        # A declared area still needs its own status grant and valid binding.
        if qid and not any(isinstance(a, dict) and a.get('queue_id') == qid for a in areas.values()):
            projects[qid] = director
    except INVALID:
        skipped += 1
    registry.verify()
    return projects, skipped


def discover():
    """Map trusted canonical roots to catalog names in configuration order."""
    config = Path.home() / '.config/skill-tree/directors.json'
    try:
        window = Window({})
        directors = window.read(config)
        require(isinstance(directors, list) and directors)
        window.verify()
    except INVALID:
        raise ValueError('Set ~/.config/skill-tree/directors.json to a list of trusted Director roots.') from None

    selected = {}
    for index, director in enumerate(directors, start=1):
        try:
            projects, gaps = registered_projects(director)
        except INVALID:
            print(f'Director {index} unavailable. Check the registry and local bindings.', file=sys.stderr)
            continue
        if gaps:
            print(f'Director {index} skipped {gaps} invalid or stale queue(s). '
                  'Check bindings and locators.', file=sys.stderr)
        for qid, root in projects.items():
            name = director_name(root) if root == Path(director) else root.name
            selected.setdefault(qid, (root, name))
    if not selected:
        raise ValueError('No verified queues in the configured Directors.')
    return dict(selected.values())
