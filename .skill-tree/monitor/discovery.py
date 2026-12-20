"""One startup selection from explicitly trusted local Director installations."""
from pathlib import Path
import sys

from snapshot import INDEX, Window, area_label, director_tables, owner, require, root_path, valid


INVALID = (OSError, ValueError, TypeError, KeyError, RuntimeError, OverflowError)


def physical(value):
    require(isinstance(value, str) and Path(value).is_absolute())
    return root_path(value)


def registered_projects(director):
    registry = Window({})
    areas, bindings = director_tables(registry, physical(director))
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
    registry.verify()
    return projects, skipped


def discover():
    """Never infer trust from the working directory or a filesystem search."""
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
            print(f'Director {index} skipped {gaps} invalid or stale area(s). Check bindings.', file=sys.stderr)
        for qid, root in projects.items():
            selected.setdefault(qid, root)
    if not selected:
        raise ValueError('No verified projects with status access in the configured Directors.')
    return list(selected.values())
