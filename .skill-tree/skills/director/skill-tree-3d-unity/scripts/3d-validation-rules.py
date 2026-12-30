"""Resolve declarative ArtWorkshop validation rules and protected motion scope."""

import ast
from functools import lru_cache
import hashlib
from copy import deepcopy
from math import isfinite
from pathlib import Path


CONFIG = "validation-rules.json"
FAMILIES = ("unclassified", "quadruped", "humanoid", "other-biological", "static-prop", "mechanical")
BIOLOGICAL = ("quadruped", "humanoid", "other-biological")
TASK_TYPES = ("creation", "revision")
PRECEDENCE = ("default", "stage", "task-type", "asset-family", "project", "asset")
LENGTH_RULE = "biological-segment-lengths"
LENGTH_ERROR_M = 0.000001

CATALOG = {
    "consistent-views": {
        "revision": 2, "lifecycle": "active", "stages": ("references",),
        "severity": "required", "evidence": {"observations": ["views"]},
        "parameters": {"minimum-anchors": 1},
    },
    "protected-form": {
        "revision": 1, "lifecycle": "active", "stages": ("blockout", "detail"),
        "severity": "required", "evidence": {"observations": ["protected"]},
        "parameters": {"minimum-features": 0},
        "family-parameters": {"static-prop": {"minimum-features": 1}},
    },
    LENGTH_RULE: {
        "revision": 1, "lifecycle": "active", "stages": ("motion",), "families": BIOLOGICAL,
        "severity": "required", "protected": True,
        "evidence": {"artifacts": ["blend", "clip"], "observation-pins": ["bone-bind-lengths", "bone-lengths"]},
        "parameters": {"numerical-error-m": LENGTH_ERROR_M},
    },
}


def context(request, motion, workshop):
    pose = (request.get("neutral-symmetry") or {}).get("pose")
    inferred = {"quadruped-square": "quadruped", "humanoid-t": "humanoid",
                "humanoid-arms-down": "humanoid", "species-neutral": "other-biological"}.get(pose)
    family = request.get("asset-family", inferred or "unclassified")
    task_type = request.get("task-type", "creation")
    workshop.require(family in FAMILIES and task_type in TASK_TYPES, "Unknown validation rule selector")
    workshop.require(inferred is None or family == inferred,
                     "Asset family conflicts with the resolved neutral pose")
    if motion:
        workshop.require(family != "static-prop", "A static prop cannot declare a motion stage")
        workshop.require(family != "unclassified" or request.get("fixture", False),
                         "Classify the moving asset before planning a live motion stage")
    return {"asset": request["asset"], "asset-family": family, "task-type": task_type}


def is_parameter(key, value):
    if key == "minimum-anchors":
        return type(value) is int and value > 0
    if key == "minimum-features":
        return type(value) is int and value >= 0
    return False


def read_configuration(root, workshop, stages):
    path = workshop.rooted(root, CONFIG)
    if not path.exists():
        return []
    config = workshop.read_record(path, "validation rule configuration")
    require = workshop.require
    require(set(config) == {"schema", "overrides"} and isinstance(config["overrides"], list),
            "Validation rule configuration requires an overrides list")
    choices = {"stage": tuple(stages), "task-type": TASK_TYPES, "asset-family": FAMILIES}
    seen = set()
    for row in config["overrides"]:
        require(isinstance(row, dict) and row.get("scope") in PRECEDENCE
                and isinstance(row.get("rule"), str) and row["rule"] in CATALOG,
                "Unknown validation rule or override scope")
        scope, name = row["scope"], row["rule"]
        definition = CATALOG[name]
        selector = row.get("selector")
        keys = {"scope", "rule"} | ({"selector"} if scope in choices or scope == "asset" else set())
        require(keys <= row.keys() and bool(row.keys() - keys)
                and row.keys() - keys <= {"enabled", "severity", "parameters"},
                "Validation rule override requires selector and supported settings")
        if scope in choices:
            require(selector in choices[scope], "Unknown validation rule selector")
            if scope == "stage":
                require(selector in definition["stages"], "Validation rule does not apply to the selected stage")
            if scope == "asset-family" and "families" in definition:
                require(selector in definition["families"], "Validation rule does not apply to the selected asset family")
        if scope == "asset":
            require(workshop.matches(workshop.ID, selector), "Invalid validation asset selector")
        key = (scope, selector, name)
        require(key not in seen, "Duplicate validation rule override")
        seen.add(key)
        require(not definition.get("protected"), "A protected validation rule cannot be overridden")
        require(definition["lifecycle"] != "retired" or row.get("enabled") is not True,
                "A retired validation rule cannot be enabled")
        require("enabled" not in row or type(row["enabled"]) is bool, "Rule enabled must be a boolean")
        require("severity" not in row or row["severity"] in ("required", "advisory"),
                "Unknown validation rule severity")
        parameters = row.get("parameters", {})
        require(isinstance(parameters, dict) and all(key in definition["parameters"] and is_parameter(key, value)
                                                    for key, value in parameters.items()),
                "Unknown or invalid validation rule parameter")
    return sorted(config["overrides"], key=lambda row: (PRECEDENCE.index(row["scope"]),
                                                       row.get("selector", ""), row["rule"]))


class _StageBranches(ast.NodeTransformer):
    """Prune only unconditional stage dispatch. Unknown conditions stay dependencies."""

    def __init__(self, stage, rules):
        self.stage = stage
        self.rules = rules

    def visit_If(self, node):
        test = node.test
        if self.rules is not None and isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
            # A managed rule has a literal dispatch name and a side-effect-free readiness check.
            if (len(test.values) == 2 and isinstance(test.values[0], ast.Name)
                    and test.values[0].id == "ready"):
                branch = test.values[1]
                if (isinstance(branch, ast.Compare) and isinstance(branch.left, ast.Name)
                        and branch.left.id == "name" and len(branch.ops) == 1
                        and isinstance(branch.ops[0], ast.Eq) and isinstance(branch.comparators[0], ast.Constant)
                        and branch.comparators[0].value not in self.rules):
                    self.generic_visit(node)
                    return node.orelse
        if (isinstance(test, ast.Compare) and len(test.ops) == 1
                and isinstance(test.left, ast.Name) and test.left.id == "stage"
                and isinstance(test.ops[0], (ast.Eq, ast.In))):
            try:
                value = ast.literal_eval(test.comparators[0])
            except (TypeError, ValueError):
                return self.generic_visit(node)
            if isinstance(test.ops[0], ast.In) and isinstance(value, (tuple, set, list)):
                match = self.stage in value
            elif isinstance(test.ops[0], ast.Eq) and isinstance(value, str):
                match = self.stage == value
            else:
                return self.generic_visit(node)
            self.generic_visit(node)
            return node.body if match else node.orelse
        return self.generic_visit(node)


@lru_cache(maxsize=32)
def _closure(raw, stage, roots, managed):
    # Cache only identical source bytes. Never import or execute the inspected module.
    try:
        tree = ast.parse(raw)
    except SyntaxError as exc:
        raise ValueError("Invalid stage evaluator source") from exc
    functions = {}
    common = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            if node.name in functions:
                raise ValueError("Ambiguous validation helper")
            functions[node.name] = node
        else:
            # The effective snapshot already seals each applicable catalog row and its overrides.
            if (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name) and node.targets[0].id in {"CATALOG", "LENGTH_ERROR_M"}
                    and "effective" in roots):
                if node.targets[0].id == "CATALOG" or "biological-segment-lengths" not in managed:
                    continue
            common.append(ast.dump(node))
    used = {}
    pending = set(roots)
    while pending:
        name = pending.pop()
        if name in used:
            continue
        if name not in functions:
            raise ValueError("Missing validation dependency: " + name)
        node = functions[name]
        if name in ("evaluate", "evaluate_managed"):
            node = _StageBranches(stage, managed if name == "evaluate_managed" else None).visit(node)
        used[name] = ast.dump(node)
        for ref in ast.walk(node):
            if isinstance(ref, ast.Name) and isinstance(ref.ctx, ast.Load):
                if ref.id in {"globals", "locals", "eval", "exec", "getattr", "__import__"}:
                    return hashlib.sha256(raw).hexdigest()
                if ref.id in functions:
                    pending.add(ref.id)
    return hashlib.sha256(repr((common, sorted(used.items()))).encode()).hexdigest()


def implementation(stage, managed):
    folder = Path(__file__).resolve().parent
    rules = ("context", "read_configuration", "effective", "implementation", "_closure")
    if LENGTH_RULE in managed:
        rules += ("motion_exceptions",)
    checks = ("evaluate", "evaluate_managed") if managed else ("evaluate",)
    # These entry points run during planning, submission or review outside evaluate().
    checks += {
        "references": ("garment_plan",),
        "blockout": ("verify_assembly",),
        "motion": ("temporal_scope_valid", "temporal_review", "phase_plan_valid"),
        "unity": ("unity_motion_scope", "cloth_study", "temporal_review"),
    }.get(stage, ())
    return {name: _closure((folder / name).read_bytes(), stage, roots, tuple(sorted(managed)))
            for name, roots in (("3d-validation-rules.py", rules), ("3d-stage-checks.py", checks))}


def effective(stage, selectors, overrides, workshop):
    family = selectors["asset-family"]
    lookup = {**selectors, "stage": stage}
    rows = {}
    applied = []
    for name, definition in CATALOG.items():
        if stage not in definition["stages"] or family not in definition.get("families", FAMILIES):
            continue
        parameters = deepcopy(definition["parameters"])
        origins = {"enabled": "catalog", "severity": "catalog",
                   "parameters": dict.fromkeys(parameters, "catalog")}
        for parameter, value in definition.get("family-parameters", {}).get(family, {}).items():
            parameters[parameter] = value
            origins["parameters"][parameter] = f"catalog:asset-family:{family}"
        row = {"definition-revision": definition["revision"], "lifecycle": definition["lifecycle"],
               "enabled": True, "severity": definition["severity"], "parameters": parameters,
               "evidence": deepcopy(definition["evidence"]), "origins": origins}
        for override in overrides:
            scope, selector = override["scope"], override.get("selector")
            target = lookup[scope] if scope in ("stage", "task-type", "asset-family", "asset") else None
            if override["rule"] != name or selector != target:
                continue
            applied.append(override)
            origin = scope if selector is None else f"{scope}:{selector}"
            for key in ("enabled", "severity"):
                if key in override:
                    row[key] = override[key]
                    origins[key] = origin
            for key, value in override.get("parameters", {}).items():
                parameters[key] = value
                origins["parameters"][key] = origin
        if definition["lifecycle"] == "retired":
            workshop.require(not definition.get("protected"), "A protected rule cannot be retired")
            row["enabled"] = False
            origins["enabled"] = "retirement"
        rows[name] = row
    snapshot = {"schema": 1, "stage": stage, "context": selectors, "rules": rows,
                "configuration-revision": workshop.digest(applied)}
    snapshot["implementation"] = implementation(stage, rows)
    snapshot["implementation-scope"] = "stage-v1"
    return {**snapshot, "revision": workshop.digest(snapshot)}


def positive_length(value):
    try:
        return type(value) in (int, float) and value > 0 and isfinite(value)
    except OverflowError:
        return False


def segments_for(requirements, workshop):
    segments = requirements.get("bone-segments")
    workshop.require(isinstance(segments, dict) and bool(segments)
                     and all(workshop.matches(workshop.ID, segment) and isinstance(spec, dict)
                             and set(spec) == {"bone", "head", "tail", "bind-length-m"}
                             and all(isinstance(spec[k], str) and spec[k].strip() for k in ("bone", "head", "tail"))
                             and spec["head"] != spec["tail"] and positive_length(spec["bind-length-m"])
                             for segment, spec in segments.items()),
                     "Protected motion requires named bones, anatomical endpoints and fixed bind lengths")
    workshop.require(len({spec["bone"] for spec in segments.values()}) == len(segments),
                     "Protected segments require distinct anatomical bones")
    return segments


def motion_exceptions(root, requirements, asset, workshop, load_pins):
    segments = segments_for(requirements, workshop)
    clips = requirements.get("clips", {})
    pins = requirements.get("bone-length-exceptions", [])
    workshop.require(isinstance(pins, list), "Bone length exceptions require a list of owner evidence pins")
    allowed = set()
    for pin in pins:
        load_pins(root, {"bone-length-exception": pin})
        evidence = workshop.read_record(workshop.rooted(root, pin["path"]), "bone length exception")
        selected_segments, selected_clips = evidence.get("segments"), evidence.get("clips")
        workshop.require(evidence.get("kind") == "bone-length-exception" and evidence.get("origin") == "owner"
                         and evidence.get("asset") == asset
                         and isinstance(selected_segments, list) and bool(selected_segments)
                         and all(isinstance(name, str) and name in segments for name in selected_segments)
                         and isinstance(selected_clips, list) and bool(selected_clips)
                         and all(isinstance(name, str) and name in clips for name in selected_clips)
                         and all(isinstance(evidence.get(k), str) and evidence[k].strip()
                                 for k in ("instruction", "reference")), "A bone length exception requires exact observed owner scope")
        pairs = {(clip, segment) for clip in selected_clips for segment in selected_segments}
        workshop.require(len(pairs) == len(selected_segments) * len(selected_clips) and not pairs & allowed,
                         "Overlapping bone length exception scope")
        allowed.update(pairs)
    return sorted(allowed)


def trajectory(root, request, objects, workshop):
    require = workshop.require
    objects.pinned(root, request.get('source'))
    frames, keys = request.get('frames'), request.get('keys')
    require(all(isinstance(group, list) and all(type(i) == int for i in group)
                and sorted(set(group)) == group for group in (frames, keys))
            and len(keys) >= 2 and set(keys) <= set(frames)
            and all(b-a == 1 or any(a < i < b for i in frames) for a,b in zip(keys, keys[1:])),
            'Include key and intermediate frames')
    moved = objects.names(request.get('moved'))
    contacts = objects.names(request.get('contacts'))
    require(moved and contacts <= moved, 'Declare moving parts and contact markers')
    delta = objects.vector(request.get('offset'), 3, 'world offset')
    if request.get('step') == 'motion':
        require(set(request) == {'schema', 'step', 'source', 'roots', 'frames', 'keys', 'offset', 'moved', 'contacts'}
                and objects.names(request['roots']) <= moved and request['roots'], 'Select complete motion roots')
        return dict(review=workshop.digest(request), request=request, promoted=False)
    objects.pinned(root, request.get('candidate'), 'saved motion')
    before, after = request['before'], request['after']
    require(before['clips'] and before['clips'] == after['clips'], 'Shared clip or timing changed')
    expected = {str(f) for f in frames}
    require(expected == before['frames'].keys() == after['frames'].keys(), 'Missing playback samples')
    tolerance = 0.00001
    errors = {}
    identities = before['frames'][str(frames[0])].keys()
    for f in sorted(expected):
        left, right = before['frames'][f], after['frames'][f]
        require(moved <= left.keys() == right.keys() == identities, 'Missing pose or limb identity')
        for key in left:
            a, b = left[key], right[key]
            if key in contacts:
                require(type(a.get('contact')) is bool and a['contact'] is b.get('contact'),
                        'Unverified contact: '+key)
            displacement = delta if key in moved else (0, 0, 0)
            for field, n, offset in [('position', 3, displacement), ('basis', 9, [0]*9)]:
                x, y = (objects.vector(sample.get(field), n, key) for sample in (a, b))
                drift = max(abs(q-p-d) for p,q,d in zip(x,y,offset))
                require(drift <= tolerance, f'Playback mismatch at {f}: {key} {field}')
                errors[key] = max(drift, errors.get(key, 0))
    return dict(verified=True, max_errors=errors, tolerance=tolerance, frames=frames, promoted=False)


OBJECT_OPERATIONS = {'trajectory': trajectory, 'motion': trajectory}


def sample_motion(request, adapter):
    import bpy
    scene = bpy.context.scene
    result = dict(clips={}, frames={})
    for obj in scene.objects:
        action = obj.animation_data.action if obj.animation_data else None
        if action:
            curves = [curve for layer in action.layers for strip in layer.strips
                      for bag in strip.channelbags for curve in bag.fcurves]
            result['clips'][adapter['occurrence'](obj)] = dict(action=action.name, interval=list(action.frame_range),
                curves=[[c.data_path, c.array_index, [[list(p.co), p.interpolation, list(p.handle_left),
                        list(p.handle_right)] for p in c.keyframe_points]] for c in curves])
    for frame in request['frames']:
        scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        observations = {}
        def observe(key, matrix):
            if key in observations:
                raise ValueError('Ambiguous motion identity')
            observations[key] = dict(position=list(matrix.translation),
                basis=[v for row in matrix.to_3x3() for v in row], contact=abs(matrix.translation.z) < 1e-5)
        for obj in scene.objects:
            if obj.get('object_edit_offset'):
                continue
            key = adapter['occurrence'](obj)
            evaluated = obj.evaluated_get(graph)
            observe(key, evaluated.matrix_world)
            if evaluated.pose:
                for bone in evaluated.pose.bones:
                    observe(key+'/'+bone.name, evaluated.matrix_world @ bone.matrix)
        result['frames'][str(frame)] = observations
    return result


def offset_motion(root, job, reviewed, output, receipt):
    import bpy
    import runpy
    import os
    import tempfile
    from types import SimpleNamespace
    adapter = runpy.run_path(str(Path(__file__).with_name('3d-provider-blender.py')))
    workshop = adapter['sibling_workshop']()
    objects = SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name('object-editing.py'))))
    req = workshop.read_record(workshop.rooted(root, job), 'motion request')
    workshop.require(req.get('step') == 'motion' and reviewed == trajectory(root, req, objects, workshop)['review'],
                     'Refresh motion review')
    destination = adapter['output_path'](workshop, root, output, '.blend')
    report = adapter['output_path'](workshop, root, receipt, '.json')
    source = objects.pinned(root, req['source'])
    def reopen(path):
        bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    reopen(source)
    scene = bpy.context.scene
    old_frame = scene.frame_current
    roots = [o for o in scene.objects if adapter['occurrence'](o) in req['roots']]
    workshop.require(len(roots) == len(req['roots']) and all(not o.parent and not o.library for o in roots),
                     'Select the editable top parent and all affected attachments')
    members = {o for parent in roots for o in [parent, *parent.children_recursive]}
    for obj in members:
        constraints = list(obj.constraints)
        if obj.pose:
            constraints.extend(c for bone in obj.pose.bones for c in bone.constraints)
        workshop.require(all(getattr(c, 'target', None) in members for c in constraints),
                         'Resolve world constraints or external targets')
    before = sample_motion(req, adapter)
    scene.frame_set(old_frame)
    control = bpy.data.objects.new('Placement Offset', None)
    scene.collection.objects.link(control)
    control['object_edit_offset'] = True
    for parent in roots:
        parent.parent = control
        parent.matrix_parent_inverse.identity()
    control.location = req['offset']
    checked = dict(req, step='trajectory', before=before, after=sample_motion(req, adapter), candidate=req['source'])
    trajectory(root, checked, objects, workshop)
    scene.frame_set(old_frame)
    destination.parent.mkdir(parents=True, exist_ok=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix='.blend', delete=False) as f:
        draft = Path(f.name)
    try:
        bpy.context.preferences.filepaths.save_version = 0
        workshop.require('FINISHED' in bpy.ops.wm.save_as_mainfile(filepath=str(draft), copy=True), 'Save failed')
        reopen(draft)
        checked.update(after=sample_motion(req, adapter), candidate=adapter['pin'](workshop, root, draft))
        result = trajectory(root, checked, objects, workshop)
        os.link(draft, destination)
        checked['candidate'] = adapter['pin'](workshop, root, destination)
        workshop.atomic_record(report, dict(schema=1, observations=checked, review=result, version=bpy.app.version_string))
    finally:
        draft.unlink(missing_ok=True)


if __name__ == '__main__':
    import sys
    folder, *args = sys.argv[sys.argv.index('--')+1:]
    offset_motion(Path(folder).resolve(strict=True), *args)


def object_properties(root, request, objects, workshop):
    require = workshop.require
    intent = request.get('intent')
    require(isinstance(intent, dict) and intent.get('step', 'plan') == 'plan', 'Supply the original intent')
    plan = objects.operate(root, intent, scene=True)
    require(all(edit['exact'] for edit in plan['edits']), 'Review creative changes separately')
    units = request.get('units_per_meter')
    require(type(units) in (float, int) and 0 < units < 1e6, 'Declare host units per meter')
    epsilon = 1e-5*units
    required = {'vertices', 'topology', 'uv', 'materials', 'textures', 'children', 'references', 'rig',
                'clips', 'motion', 'scale', 'basis', 'position', 'colliders', 'attachments'}

    def read(key):
        data = workshop.read_record(objects.pinned(root, request.get(key)), 'saved scene observations')
        objects.pinned(root, data.get('scene'), 'saved scene')
        rows = data.get('instances')
        require(isinstance(rows, dict) and all(objects.text(k) and isinstance(v, dict) and required <= v.keys()
                and all(v[name] is not None for name in required) for k,v in rows.items()), 'Incomplete inventory')
        return data

    before, after = read('before'), read('after')
    require(before['scene'] == plan['source'] and after['scene']['path'] != before['scene']['path'],
            'Match the pinned source and separate result')
    native = request.get('native') is True
    if native:
        signatures = []
        for record in (before, after):
            host = record.get('origin')
            require(host in ('blender', 'unity') and objects.text(record.get('version'))
                    and record['scene']['path'].endswith('.blend' if host == 'blender' else '.unity'),
                    'Require native saved scene evidence')
            capture = objects.pinned(root, record.get('capture'), 'matched view')
            header = capture.read_bytes()[:24]
            require(header.startswith(b'\x89PNG\r\n\x1a\n') and len(header) == 24 and objects.text(record.get('camera')),
                    'Capture the native view')
            signatures.append((host, record['version'], record['camera'], header[16:24]))
        require(signatures[0] == signatures[1], 'Use matched host and camera settings')
    expected = deepcopy(before['instances'])
    created = request.get('created', {})
    need = {e['id'] for e in plan['edits'] if e['action'] in ('copy', 'replace')}
    require(isinstance(created, dict) and created.keys() == need
            and not objects.names(list(created.values())).intersection(expected), 'Identify each new occurrence')
    for edit in plan['edits']:
        key, action = edit['id'], edit['action']
        require(key in expected and before['instances'][key]['position'] == edit['origin'], 'Refresh stale origin')
        if action in ('delete', 'replace'):
            del expected[key]
        if action != 'delete':
            donor = edit['with'] if action == 'replace' else key
            row = deepcopy(before['instances'][donor])
            row['position'] = edit['target']
            expected[created.get(key, key)] = row
    for remap in request.get('remap', []):
        key = remap['consumer']
        require(any(e['action'] in ('replace', 'delete') and e['id'] == remap['from'] for e in plan['edits'])
                and key in expected and remap['from'] in expected[key]['references'], 'Resolve reference scope')
        links = expected[key]['references']
        expected[key]['references'] = [created.get(v) if v == remap['from'] else v for v in links
                                       if v != remap['from'] or v in created]
    differences, rounding = {}, {}
    observed = after['instances']
    for key in expected.keys() | observed.keys():
        if key not in expected or key not in observed:
            differences[key] = ['inventory']
            continue
        left, right = expected[key], observed[key]
        changed = []
        for field in sorted(left.keys() | right.keys()):
            if field in ('position', 'basis'):
                x, y = (objects.vector(r[field], 3 if field == 'position' else 9, field) for r in (left, right))
                error = max(abs(a-b) for a,b in zip(x,y))
                if error > (epsilon if field == 'position' else 1e-5):
                    changed.append(field)
                elif error:
                    rounding.setdefault(key, {})[field] = error
            elif field not in left or field not in right or workshop.digest(left[field]) != workshop.digest(right[field]):
                changed.append(field)
        if changed:
            differences[key] = changed
    visual = False
    if native and 'visual' in request:
        review = workshop.read_record(objects.pinned(root, request['visual']), 'scene review')
        visual = (review.get('before') == request['before'] and review.get('after') == request['after']
                  and all(review.get(k) == 'pass' for k in ('lighting', 'contacts', 'visibility', 'neighbors')))
    return dict(matches=not differences, differences=differences, rounding=rounding, tolerance=epsilon,
                native=native, accepted=not differences and visual, promoted=False)


OBJECT_OPERATIONS['properties'] = object_properties


def box_interval(start, end, extent):
    """Clip relative linear motion by six slabs and maximize the minimum face distance."""
    from itertools import combinations
    lo, hi = 0., 1.
    planes = []
    for a, b, half in zip(start, end, extent):
        for sign in (-1, 1):
            c, m = half+sign*a, sign*(b-a)
            planes.append((c, m))
            if m > 0:
                lo = max(lo, -c/m)
            elif m < 0:
                hi = min(hi, -c/m)
            elif c < 0:
                return None
    if hi < lo:
        return None
    knots = [lo, hi]
    for (a, m), (b, n) in combinations(planes, 2):
        if m != n:
            t = (b-a)/(m-n)
            if lo < t < hi:
                knots.append(t)
    return lo, hi, max(0., max(min(c+m*t for c, m in planes) for t in knots))


def sweep(root, job, objects, workshop):
    from itertools import combinations
    import json
    require = workshop.require
    objects.pinned(root, job.get('scene'), 'evaluated scene')
    capture = json.loads(objects.pinned(root, job.get('capture'), 'capture').read_bytes())
    require(isinstance(capture, dict) and capture.get('scene') == job['scene'], 'Refresh stale scene evaluation')
    begin, end = objects.vector(capture.get('interval'), 2, 'seconds')
    tolerance, = objects.vector([job.get('tolerance')], 1, 'contact tolerance')
    bodies, frames = capture.get('bodies'), capture.get('samples')
    require(end > begin and tolerance >= 0 and isinstance(bodies, dict) and len(bodies) >= 2
            and all(objects.text(k) and isinstance(v, dict) for k, v in bodies.items())
            and isinstance(frames, list) and type(capture.get('loop')) is bool, 'Declare evaluated participants and time')
    support = set()
    require(isinstance(job.get('support', []), list), 'List support pairs')
    for pair in job.get('support', []):
        require(objects.names(pair) <= bodies.keys() and len(pair) == 2, 'Name both support participants')
        support.add(tuple(sorted(pair)))
    gaps, hits, contacts = [], [], []
    sizes = {}
    for key, body in bodies.items():
        if body.get('shape') != 'box':
            gaps.append(dict(interval=[begin, end], body=key, reason='unsupported-shape'))
        else:
            sizes[key] = objects.vector(body.get('half'), 3, 'half extents')
            require(min(sizes[key]) > 0, 'Use positive half extents')
    previous = None
    for frame in frames:
        require(isinstance(frame, dict) and isinstance(frame.get('centers'), dict), 'Supply world centers')
        t, = objects.vector([frame.get('time')], 1, 'sample time')
        require(begin <= t <= end and (previous is None or t > previous), 'Order samples within the interval')
        previous = t
        for key, point in frame['centers'].items():
            require(key in bodies, 'Unknown participant')
            objects.vector(point, 3, 'center')
    if not frames or frames[0]['time'] > begin:
        gaps.append(dict(interval=[begin, frames[0]['time'] if frames else end], reason='start'))
    if frames and frames[-1]['time'] < end:
        gaps.append(dict(interval=[frames[-1]['time'], end], reason='end'))
    if capture['loop'] and frames and frames[0]['centers'] != frames[-1]['centers']:
        gaps.append(dict(interval=[end, end], reason='open-loop'))
    for left, right in zip(frames, frames[1:]):
        t, u = left['time'], right['time']
        if left.get('error') is None or left.get('gap'):
            gaps.append(dict(interval=[t, u], reason='missing-bound'))
            continue
        error, = objects.vector([left['error']], 1, 'chord deviation')
        require(error >= 0, 'Use nonnegative error')
        margin = 2*error
        for pair in combinations(sorted(sizes), 2):
            a, b = pair
            if any(k not in f['centers'] for k in pair for f in (left, right)):
                gaps.append(dict(interval=[t, u], pair=pair, reason='missing-center'))
                continue
            start, finish = [[x-y for x, y in zip(f['centers'][a], f['centers'][b])] for f in (left, right)]
            half = [x+y for x, y in zip(sizes[a], sizes[b])]
            outer = box_interval(start, finish, [h+margin for h in half])
            if not outer:
                continue
            inner = box_interval(start, finish, [h-margin for h in half])
            if margin and (not inner or inner[2] <= tolerance):
                gaps.append(dict(interval=[t, u], pair=pair, reason='refine'))
                continue
            lo, hi, peak = outer
            first, last = t+lo*(u-t), t+hi*(u-t)
            event = dict(pair=pair, first=first, last=last, duration=last-first, depth=peak-margin,
                         depthError=margin, firstUpper=t+inner[0]*(u-t), lastLower=t+inner[1]*(u-t))
            if peak-margin > tolerance:
                hits.append(event)
            else:
                contacts.append(dict(event, permitted=pair in support))
    merged = []
    for hit in sorted(hits, key=lambda event: (event['pair'], event['first'])):
        if (merged and hit['pair'] == merged[-1]['pair'] and hit['first'] == merged[-1]['last']
                and hit['depthError'] == merged[-1]['depthError'] == 0):
            prior = merged[-1]
            prior.update(last=hit['last'], lastLower=hit['last'], duration=hit['last']-prior['first'],
                         depth=max(hit['depth'], prior['depth']))
        else:
            merged.append(hit)
    hits = sorted(merged, key=lambda event: event['first'])
    status = ('collision' if hits else 'unverified' if gaps else
              'contact' if any(not c['permitted'] for c in contacts) else 'clear')
    return dict(status=status, scene=job['scene'], capture=job['capture'], units=['s', 'm'],
                interval=[begin, end], hits=hits, contacts=contacts, gaps=gaps, tolerance=tolerance,
                complete=not gaps, promoted=False)


OBJECT_OPERATIONS['sweep'] = sweep
