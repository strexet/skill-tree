"""Plan changes to an immutable inventory shared by image and scene workflows."""
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path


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
        vector(item.get('anchor'), n, 'anchor', n == 2)
        size = vector(item.get('size'), n, 'size', n == 2)
        require(min(size) > 0, 'Object bounds require positive extents')
        if 'center' in item:
            vector(item['center'], n, 'bounds center')
        result[item['id']] = item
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
    require(request.get('step', 'plan') == 'plan', 'Unknown object editing step')
    require(set(request) <= {'schema', 'step', 'source', 'revision', 'frame', 'objects', 'edits'}, 'Unknown request field')
    return plan(root, request, scene)
