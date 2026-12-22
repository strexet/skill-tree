"""Plan changes to an immutable inventory shared by image and scene workflows."""
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def text(value):
    return isinstance(value, str) and bool(value.strip())


def pinned(root, pin, label='source'):
    require(isinstance(pin, dict) and text(pin.get('path')), f'Select a pinned {label}')
    relative = Path(pin['path'])
    path = root / relative
    require(not relative.is_absolute() and '..' not in relative.parts and path.resolve() == path
            and path.is_file() and sha256(path.read_bytes()).hexdigest() == pin.get('sha256'),
            f'Refresh missing or changed {label}')
    return path


def vector(values, dimension, label, integer=False):
    require(isinstance(values, list) and len(values) == dimension
            and all(type(v) in (float, int) and abs(v) < 2**53 and isfinite(v) for v in values),
            f'Supply {dimension} finite coordinates for {label}')
    if integer:
        require(all(int(v) == v for v in values), f'Choose an integer pixel {label}')
        return list(map(int, values))
    return values


def inventory(rows, n):
    require(isinstance(rows, list) and rows, 'Supply object bounds and anchors')
    result = {}
    for item in rows:
        require(isinstance(item, dict) and text(item.get('id')) and item['id'] not in result,
                'Each occurrence requires a unique id')
        anchor = vector(item.get('anchor'), n, 'anchor', n == 2)
        size = vector(item.get('size'), n, 'size', n == 2)
        require(min(size) > 0, 'Object bounds require positive extents')
        if 'center' in item:
            vector(item['center'], n, 'bounds center')
        result[item['id']] = dict(item, anchor=anchor, size=size)
    return result


def select(items, selector, n):
    require(isinstance(selector, dict) and len(selector) == 1, 'Select one occurrence')
    key, value = next(iter(selector.items()))
    if key in ('id', 'label'):
        require(text(value), 'Provide a stable id or exact description')
        found = [o for o in items.values() if o.get(key) == value]
    else:
        require(key in ('point', 'mark'), 'Select by id, label, point or mark')
        bounds = vector(value, n if key == 'point' else 2*n, key)
        extent = bounds[n:] or [0]*n
        require(key == 'point' or min(extent) > 0, 'Use a nonempty mark')
        found = []
        for obj in items.values():
            center = obj.get('center', obj['anchor'])
            if all(p < c+w/2 and (p+h > c-w/2 if h else p >= c-w/2)
                   for p, h, c, w in zip(bounds, extent, center, obj['size'])):
                found.append(obj)
    require(found, 'No match. Supply another selection or occurrence id')
    require(len(found) == 1, 'Selection is ambiguous. Choose an occurrence id')
    return found[0]


def names(values):
    require(isinstance(values, list) and all(map(text, values)) and len(set(values)) == len(values),
            'Provide distinct property names')
    return set(values)


def normalize(items, edit, n):
    require(isinstance(edit, dict), 'Provide an object edit')
    action = edit.get('action')
    require(action in ('move', 'copy', 'delete', 'replace', 'rearrange'), 'Choose a supported action')
    require(set(edit) <= {'action', 'select', 'target', 'offset', 'relative', 'with', 'lock', 'effects',
                          'regions', 'redraw', 'consent', 'change'}, 'Undeclared edit option')
    obj = select(items, edit.get('select'), n)
    lock = names(edit.get('lock', []))
    effects = names(edit.get('effects', []))
    changes = names(edit.get('change', []))
    require(effects <= {'lighting', 'shadow', 'reflection', 'background', 'contact', 'seam'},
            'Name permitted surrounding effects')
    redraw = edit.get('redraw', False)
    require(type(redraw) is bool and (not redraw or text(edit.get('consent'))), 'Redraw requires explicit consent')
    require(not lock.intersection(effects | changes | ({'appearance'} if redraw else set()) |
                                  ({'position'} if action in ('move', 'rearrange') else set())), 'Resolve conflicting lock')
    require(not changes or redraw, 'Property changes require redraw consent')
    result = dict(id=obj['id'], action=action, origin=obj['anchor'], exact=not redraw,
                  effects=sorted(effects), lock=sorted(lock), change=sorted(changes))
    regions = edit.get('regions', {})
    require(isinstance(regions, dict) and regions.keys() <= effects, 'Bind regions to permitted effects')
    for region in regions.values():
        require(min(vector(region, 2*n, 'effect region', n == 2)[n:]) > 0, 'Choose positive region extents')
    result['regions'] = regions
    if redraw:
        result['consent'] = edit['consent']
    coords = {'target', 'offset', 'relative'}.intersection(edit)
    require(len(coords) == int(action in ('move', 'copy')), 'Choose one destination for a move or copy only')
    require(('with' in edit) == (action in ('replace', 'rearrange')), 'Choose a donor or destination occurrence')
    if 'with' in edit:
        peer = select(items, {'id': edit['with']}, n)
        require(peer != obj, 'Choose a different occurrence')
        result['with'] = peer['id']
        result['target'] = peer['anchor'] if action == 'rearrange' else obj['anchor']
    if coords:
        mode = coords.pop()
        v = vector(edit[mode], n, mode)
        if mode == 'relative':
            v = [value * size for value, size in zip(v, obj['size'])]
        if mode != 'target':
            v = [value + anchor for value, anchor in zip(v, obj['anchor'])]
        result['target'] = vector(v, n, 'destination', n == 2)
    return result


def plan(root, request, scene):
    pinned(root, request.get('source'))
    require(text(request.get('revision')), 'Select an exact source revision')
    frame = 'world' if scene else 'pixels'
    n = 3 if scene else 2
    require(request.get('frame') == frame, 'Specify the source frame in world units or native pixels')
    items = inventory(request.get('objects'), n)
    edits = request.get('edits')
    require(isinstance(edits, list) and edits, 'Select at least one action')
    normalized = [normalize(items, edit, n) for edit in edits]
    require(len(set(row['id'] for row in normalized)) == len(edits), 'Resolve multiple actions on one occurrence')
    result = dict(frame=frame, source=request['source'], revision=request['revision'],
                  objects=list(items.values()), edits=normalized)
    result['axes'] = ['right', 'down'] if n == 2 else ['world X', 'world Y', 'world Z']
    result['units'] = 'native pixels' if n == 2 else 'scene units'
    return dict(result, digest=digest(result))


def operate(root, request, scene=False):
    require(isinstance(request, dict), 'Provide an object edit request')
    if request.get("step") in ("preview", "apply", "cancel", "rollback"):
        return revision(root, request, scene)
    require(request.get('step', 'plan') == 'plan', 'Unknown object editing step')
    require(set(request) <= {'schema', 'step', 'source', 'revision', 'frame', 'objects', 'edits'}, 'Unknown request field')
    return plan(root, request, scene)


def preview(root, request, scene):
    intent = request.get('intent')
    require(isinstance(intent, dict) and intent.get('step', 'plan') == 'plan', 'Supply a selection plan')
    record = operate(root, intent, scene)
    order = request.get('order')
    objects = {o['id']: o for o in record['objects']}
    require(names(order) == objects.keys(), 'Review back-to-front order for every occurrence')
    edits = {e['id']: e for e in record['edits']}
    bounds = []
    for key in order:
        obj = objects[key]
        edit = edits.get(key, {})
        donor = objects[edit['with']] if edit.get('action') == 'replace' else obj
        target = edit.get('target', obj['anchor']) if edit.get('action') != 'delete' else None
        bounds.append(dict(id=key, origin=obj['anchor'], target=target, size=donor['size'], scale=1,
                           regions=edit.get('regions', {})))
    uncertain = request.get('uncertain', [])
    names(uncertain)
    links, outputs = request.get('links', []), request.get('outputs')
    require(isinstance(links, list) and isinstance(outputs, list) and outputs, 'Pin the proposed files and references')
    for pin in links + outputs:
        pinned(root, pin, 'reference or candidate')
    names([Path(p['path']).name.casefold() for p in outputs] + ['review.json'])
    report = dict(plan=record, bounds=bounds, order=order, uncertain=uncertain, links=links,
                  outputs=outputs, promoted=False)
    return dict(report, digest=digest(report))


def revision(root, request, scene):
    require(set(request) <= {'step', 'intent', 'order', 'uncertain', 'links', 'outputs', 'reviewed', 'schema'},
            'Unknown review field')
    report = preview(root, request, scene)
    step = request['step']
    if step == 'preview':
        return report
    if step == 'cancel':
        return dict(cancelled=True, promoted=False)
    require(request.get('reviewed') == report['digest'], 'Repeat review for the current plan')
    folder = root / ('revision-' + report['digest'])
    require(not folder.is_symlink(), 'Candidate path changed')
    expected = {Path(p['path']).name: p['sha256'] for p in report['outputs']}
    metadata = json.dumps(report, sort_keys=True).encode()
    expected['review.json'] = sha256(metadata).hexdigest()
    if step == 'rollback':
        if folder.exists():
            require(folder.is_dir() and {p.name for p in folder.iterdir()} == expected.keys(),
                    'Candidate inventory changed')
            for name, fingerprint in expected.items():
                pinned(folder, dict(path=name, sha256=fingerprint), 'candidate')
            # Keep even late concurrent writes recoverable without exposing a partial revision.
            retired = Path(mkdtemp(dir=root, prefix='.retired-'))
            folder.rename(retired / folder.name)
            return dict(restored=report['plan']['source'], archive=retired.name, promoted=False)
        return dict(restored=report['plan']['source'], promoted=False)
    require(not folder.exists(), 'Candidate already exists')
    with TemporaryDirectory(dir=root, prefix='.staging-') as draft:
        stage = Path(draft) / 'complete'
        stage.mkdir()
        for pin in report['outputs']:
            data = pinned(root, pin).read_bytes()
            require(sha256(data).hexdigest() == pin['sha256'], 'Candidate changed while copying')
            (stage / Path(pin['path']).name).write_bytes(data)
        (stage / 'review.json').write_bytes(metadata)
        require(report == preview(root, request, scene), 'Repeat review after a change')
        require(not folder.exists() and not folder.is_symlink(), 'Candidate already exists')
        stage.rename(folder)
    return dict(candidate=folder.name, review=report, promoted=False)
