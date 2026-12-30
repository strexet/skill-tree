"""Exercise ArtWorkshop scheduling and known negative review controls."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
from shutil import which
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "common/scripts/3d-stages.py"
SPEC = importlib.util.spec_from_file_location("test_stage_workflow", SCRIPT)
stages = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(stages)


def camera_rig(views, space="blender", mirror=1):
    right = [mirror, 0, 0]
    normal, front = ([0, 0, 1], [0, -1, 0]) if space == "blender" else ([0, 1, 0], [0, 0, 1])
    scale = .01 if space == "blender" else 1
    frame = {"space": space, "pose": "stride", "metres-per-unit": scale, "origin": [0, 0, 0],
             "right": right, "front": front, "floor-normal": normal}
    cameras = {}
    for role, shot in views.items():
        ray = {"left": [-x for x in right], "right": right, "underside": [-x for x in normal],
               "oblique": [.6 * x + .8 * y for x, y in zip(right, front)]}[role]
        cameras[shot] = {"name": shot, "position": [2 * x / scale for x in ray],
                         "z-axis": ray if space == "blender" else [-v for v in ray],
                         "up": front if role == "underside" else normal}
    return {"initial": frame, "cameras": cameras}


def footage(scope, shot, video, ticks):
    return {"video": video, "ticks": ticks,
            "samples": [{"camera": scope["rigs"]["walk"]["cameras"][shot], "visible": scope["regions"]}
                        for _ in ticks]}


class ArtStages(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.sequence = 0

    def artifact(self, data, extension="bin"):
        self.sequence += 1
        name = f"evidence-{self.sequence}." + ("json" if isinstance(data, dict) else extension)
        content = json.dumps({"schema": 1, **data}).encode() if isinstance(data, dict) else data
        (self.root / name).write_bytes(content)
        return {"path": name, "sha256": sha256(content).hexdigest()}

    def call(self, command, **values):
        return stages.execute(self.root, "test-workflow", command, values)

    def init(self, goal="export", motion=False, fixture=True, diagnostic=False, mirrored=False, temporal=False,
             unity_motion=False, bones=None, exceptions=(), **extra):
        selected = list(stages.DEPENDENCIES)
        if goal != "motion" and not motion:
            selected.remove("motion")
        if goal == "motion":
            selected.remove("texture")
        selected = selected[:selected.index(goal) + 1]
        self.plan = {name: {"inputs": {}, "allowed": ["asset"], "protected": ["width"] if name == "detail" else [],
                            "shots": ["front", "side", "top"] if name in stages.VISUAL else []}
                     for name in selected}
        self.plan["references"]["requirements"] = {"shot-states": dict.fromkeys(self.plan["references"]["shots"], "neutral")}
        if "detail" in self.plan:
            self.plan["detail"]["requirements"] = {"protected-values": {"width": {"value": 84.251}}}
        if "motion" in self.plan:
            self.plan["motion"]["requirements"] = {"clips": {"walk": {"minimum-samples": 16, "max-slip-m": 0.002}}}
        if "unity" in self.plan:
            self.plan["unity"]["requirements"] = {"controls": ["Walk"] if motion else []}
        if unity_motion:
            self.plan["unity"]["shots"] += ["other-side", "under", "three-quarter"]
            self.plan["unity"]["requirements"]["unity-motion-review"] = {
                "views": {"left": "side", "right": "other-side", "underside": "under", "oblique": "three-quarter"},
                "ranges": {"walk": {"start": 0, "end": 2, "fps": 30, "loop": True}},
                "cases": {"walk": {"kind": "clip", "sequence": ["walk"],
                                   "contact": {"max-slip-m": .002, "max-penetration-m": .002, "max-hover-m": .002,
                                               "plants": [{"limb": "left", "patch": "pad", "surface": "floor",
                                                           "start": 0, "end": 8}]}}},
                "regions": ["front paw", "tail", "abdomen"],
            }
            playback = self.plan["unity"]["requirements"]["unity-motion-review"]
            playback["rigs"] = {"walk": camera_rig(playback["views"], "unity")}
        if diagnostic:
            for stage in stages.SURFACE_REVIEW.intersection(self.plan):
                shots = ["reverse-axilla", "grazing-underbody"]
                self.plan[stage]["shots"].extend(shots)
                self.plan[stage].setdefault("requirements", {})["diagnostic-shots"] = shots
        if temporal:
            self.plan["motion"]["shots"].append("opposing-profile")
            self.plan["motion"]["requirements"]["temporal-review"] = {
                "views": {"left": "side", "right": "opposing-profile",
                          "underside": "grazing-underbody", "oblique": "reverse-axilla"},
                "ranges": {"walk": {"start": 1, "end": 5, "fps": 30, "loop": True}},
            }
            playback = self.plan["motion"]["requirements"]["temporal-review"]
            playback["regions"] = ["paw", "tail"]
            playback["rigs"] = {"walk": camera_rig(playback["views"])}
        if bones:
            self.plan["motion"]["requirements"]["bone-segments"] = bones
        if exceptions:
            self.plan["motion"]["requirements"]["bone-length-exceptions"] = list(exceptions)
        options = {"neutral-symmetry": self.mirrored_scope()} if mirrored else {}
        self.call("init", asset="asset.test", target="target.test", goal=goal, motion=motion,
                  orthographic=True, fixture=fixture, stages=self.plan, **options, **extra)

    def configure_rules(self, *rows):
        (self.root / "validation-rules.json").write_text(json.dumps({"schema": 1, "overrides": rows}))

    def rule(self, stage, name):
        return self.call("rules", stage=stage)["rules"][stage]["rules"][name]

    def provider_attempt(self, provider="meshy-cli", goal="blockout"):
        self.init(goal, provider=provider)
        approved = self.submit(self.begin("references"), self.references())
        self.review(approved)
        self.approve(approved)
        clay = self.begin("clay")
        approved = self.submit(clay, self.clay(clay))
        self.review(approved)
        self.approve(approved)
        return self.begin("blockout")

    def provider_call(self, command, attempt, **options):
        return self.call(command, stage=attempt["packet"]["stage"], attempt=attempt["id"],
                         actor="author", **options)

    def prepare_provider(self, attempt, account="studio", credits=30):
        options = {"input": "front", "settings": {"model": "meshy-7.1", "texture": True}}
        if attempt["packet"]["provider"] == "tripo-studio-mcp":
            options["settings"]["model"] = "v3.1-20260211"
        return self.provider_call(
            "provider-prepare", attempt, operation="generate", account=account,
            estimate={"credits": credits, "basis": "documented"}, **options)["operation"]

    def provider_approval(self, operation, origin="fixture"):
        return self.artifact({"origin": origin, "decision": "approve",
                              "request_sha256": operation["request_sha256"],
                              "presentation": "presented-approved-estimate", "response": "approve-turn"})

    def claim_provider(self, attempt, action, account="studio", approval=None, available=True):
        options = {"approval": approval} if approval is not None else {}
        return self.provider_call("provider-claim", attempt, action=action,
                                  account=account, available=available, **options)

    def record_provider(self, attempt, claim, **result):
        return self.provider_call("provider-record", attempt, claim=claim["id"], result=result)["operation"]

    def test_project_style_resolves_neutral_reference_for_each_asset_kind(self):
        self.init(goal="references")
        projects = (self.root / "game-one", self.root / "game-two")
        for project in projects:
            (project / "Assets").mkdir(parents=True)
            (project / "ProjectSettings").mkdir()
        styles = []
        assets = (("cat", "quadruped", "quadruped-square"), ("knight", "humanoid", "humanoid-t"),
                  ("lantern", "static-prop", "object-neutral"), ("forest", "unclassified", None))
        for project in projects:
            scoped = []
            for asset, family, pose in assets:
                target = {"id": "unity", "revision": "r1", "checkout_id": "local"}
                basis = project / f"{asset}.json"
                basis.write_text('{"schema":1}')
                pin = {"path": basis.name, "sha256": sha256(basis.read_bytes()).hexdigest()}
                if pose:
                    symmetry = {"kind": "mirrored", "basis": pin, "scene": "Scene", "symmetry_frame": "world",
                                "axes": ["Y"], "subjects": ["body"], "closed_subjects": ["body"],
                                "pose": pose, "state": "neutral"}
                else:
                    symmetry = {"kind": "not-applicable", "asset_class": "location", "basis": pin}
                plan = {"asset": asset, "target": target, "goal": "references", "stages": self.plan,
                        "neutral-symmetry": symmetry, "asset-family": family}
                stages.execute(project, asset, "init", plan)
                packet = stages.execute(project, asset, "begin", {"stage": "references", "actor": "artist"})
                scoped.append(packet["attempt"]["packet"]["reference-style"])
            self.assertTrue(all(style == scoped[0] for style in scoped))
            styles.append(scoped[0])
        for style in styles:
            self.assertEqual(style["effective"], {
                "form": "readable", "surface-detail": "restrained", "lighting": "shape-readable",
            })
        self.assertNotEqual(styles[0]["scope"], styles[1]["scope"])
        self.assertNotEqual(styles[0]["digest"], styles[1]["digest"])

    def style_direction(self, scope, changes, *, predecessor=None, operation="add", origin="owner"):
        value = {"origin": origin, "scope": scope, "changes": changes, "operation": operation,
                 "observation": "Observed owner instruction for this exact scope.",
                 "reference": "Fixture owner turn"}
        if predecessor is not None:
            value["predecessor"] = predecessor
        return self.artifact(value)

    def style_host(self, scope, directive, reference="Fixture owner turn"):
        return self.artifact({"origin": "skill-tree-host", "project": scope,
                              "directive": directive, "receipt_reference": reference})

    def test_live_project_style_rejects_other_project_and_unobserved_directives(self):
        def use(project, **request):
            return stages.execute(project, "reference", "style", {
                "target": {"id": "unity", "revision": "r1", "checkout_id": "local"}, **request})

        original, other = self.root / "original", self.root / "other"
        for project in (original, other):
            (project / "Assets").mkdir(parents=True)
            (project / "ProjectSettings").mkdir()
        baseline = use(original)
        second = use(other)
        direction = self.style_direction({"kind": "project", "project": baseline["scope"]},
                                         {"rendering": "cartoon"}, predecessor=baseline["revision"])
        allowed = self.style_host(baseline["scope"], direction)
        wrong = self.style_host(baseline["scope"], direction, "Other owner turn")
        for pin in (direction, allowed, wrong):
            raw = (self.root / pin["path"]).read_bytes()
            for project in (original, other):
                (project / pin["path"]).write_bytes(raw)
        for extras in ({}, {"trusted-host": direction}, {"trusted-host": wrong}):
            with self.assertRaisesRegex(ValueError, "separate host evidence"):
                use(original, directive=direction, **extras)
            self.assertEqual(use(original), baseline)
        with self.assertRaisesRegex(ValueError, "separate host evidence"):
            use(other, directive=direction, **{"trusted-host": allowed})
        self.assertEqual(use(other), second)
        current = use(original, directive=direction, **{"trusted-host": allowed})
        self.assertEqual(current["effective"]["rendering"], "cartoon")
        relative = Path(stages.workshop.UNITY_STYLE_PATH)
        copied = other / relative
        copied.parent.mkdir(parents=True, exist_ok=True)
        copied.write_bytes((original / relative).read_bytes())
        with self.assertRaisesRegex(ValueError, "history belongs to another scope"):
            use(other)
        copied.unlink()
        moved = self.root / "moved"
        original.rename(moved)
        self.assertEqual(use(moved), current)

    def test_project_style_updates_freeze_resumptions_and_preserve_history(self):
        self.init(goal="references")
        early = self.begin("references")
        initial = early["packet"]["reference-style"]
        target = {"target": "target.test", "fixture": True}
        revision = self.call("style", **target)
        scope = {"kind": "project", "project": revision["scope"]}
        style = self.style_direction(scope, {"rendering": "cartoon"}, predecessor=revision["revision"])
        update = self.call("style", **target, directive=style)
        self.assertEqual(update["predecessor"], revision["revision"])
        self.assertEqual(update["directive"]["evidence"], style)
        self.assertEqual(self.begin("references"), early)
        self.init(goal="references")
        self.assertEqual(self.begin("references")["packet"]["reference-style"], initial)
        self.assertEqual(self.call("style", **target, directive=self.style_direction(
            scope, {"treatments": ["outlines"]}, predecessor=update["revision"]))["effective"]["treatments"],
            ["outlines"])
        current = self.call("style", **target)
        self.assertEqual(current["effective"]["rendering"], "cartoon")
        for invalid in (style,
                        self.style_direction(scope, {"rendering": "ink"}, predecessor=current["revision"]),
                        self.style_direction(scope, {"rendering": "ink"}, predecessor=current["revision"],
                                             origin="assistant"),
                        self.style_direction({"kind": "asset", "id": "asset.test"}, {"rendering": "ink"})):
            with self.assertRaises(ValueError):
                self.call("style", **target, directive=invalid)
            self.assertEqual(self.call("style", **target), current)
        changed = self.call("style", **target, directive=self.style_direction(
            scope, {"rendering": "ink"}, predecessor=current["revision"], operation="replace"))
        self.assertEqual(changed["effective"]["rendering"], "ink")
        self.assertEqual(changed["effective"]["treatments"], ["outlines"])
        review = self.submit(early, self.references())
        self.review(review)
        accepted = self.approve(review)["attempt"]
        self.assertEqual(self.call("inspect")["state"]["stages"]["references"]["current"], accepted)
        self.call("revise", stage="references", attempt=early["id"],
                  resolution={"method": "owner-revision", "reason": "Use current direction for a new concept."})
        revised = self.begin("references")
        self.assertEqual(revised["packet"]["reference-style"]["project-revision"], changed["revision"])
        self.assertEqual(self.call("inspect")["state"]["stages"]["references"]["history"][0]["seal"],
                         accepted["seal"])

    def test_project_style_realistic_and_scoped_overrides_do_not_write_defaults(self):
        self.init(goal="references")
        target = {"target": "target.test", "fixture": True}
        baseline = self.call("style", **target)
        scope = {"kind": "project", "project": baseline["scope"]}
        current = self.call("style", **target, directive=self.style_direction(
            scope, {"palette": "warm"}, predecessor=baseline["revision"]))
        plan = {**target, "asset": "asset.test", "goal": "references", "stages": self.plan}
        for kind, identifier in (("asset", "asset.test"), ("scene", "cave")):
            direction = self.style_direction({"kind": kind, "id": identifier},
                                             {"palette": "cool"}, operation="replace")
            route = {"scene": "cave", "directive": direction}
            stages.execute(self.root, kind, "init", {**plan, "reference-style": route})
            packet = stages.execute(self.root, kind, "begin", {"stage": "references", "actor": "artist"})
            style = packet["attempt"]["packet"]["reference-style"]
            self.assertEqual(style["effective"]["palette"], "cool")
            self.assertEqual(style["project-revision"], current["revision"])
        with self.assertRaises(ValueError):
            stages.execute(self.root, "mismatch", "init", {**plan, "reference-style": {
                "directive": self.style_direction({"kind": "asset", "id": "other"}, {"genre": "fantasy"})}})
        stages.execute(self.root, "study", "init", {**plan, "reference-style": {"mode": "realistic"}})
        packet = stages.execute(self.root, "study", "begin", {"stage": "references", "actor": "artist"})
        self.assertEqual(packet["attempt"]["packet"]["reference-style"]["effective"], {})
        self.assertEqual(self.call("style", **target), current)

    def test_bound_style_scope_survives_target_revision_and_rejects_a_mismatched_checkout(self):
        (self.root / "contracts").mkdir()
        target = {"id": "game", "repository_identity": "game-repo", "roles": ["delivery"],
                  "project_subpath": ".", "allowed_roots": ["Assets"]}
        catalog = {"schema": 1, "project": {"id": "art", "revision": "r1", "defaults": {}},
                   "families": [], "assets": [], "recipes": [], "environments": [],
                   "targets": [{**target, "revision": revision} for revision in ("r1", "r2")]}
        (self.root / "contracts/workshop.json").write_text(json.dumps(catalog))
        original = {"id": "game", "revision": "r1", "checkout_id": "local"}
        unbound = self.call("style", target=original)["scope"]
        self.assertEqual(unbound["kind"], "unbound")
        state = {"target": original, "asset": "lantern", "fixture": False}
        local_directive = self.style_direction({"kind": "asset", "id": "lantern"}, {"genre": "fantasy"})
        local_intent = stages.reference_style_intent({
            "directive": local_directive, "trusted-host": self.style_host(unbound, local_directive),
        })
        frozen = stages.freeze_reference_style(self.root, state, local_intent)
        self.assertEqual(stages.freeze_reference_style(self.root, state, local_intent, frozen), frozen)
        another = self.root / "unbound-workshop"
        another.mkdir()
        self.assertNotEqual(stages.workshop.style_scope(another, original, False), unbound)
        for pin in (local_directive, local_intent["trusted-host"]):
            (another / pin["path"]).write_bytes((self.root / pin["path"]).read_bytes())
        with self.assertRaisesRegex(ValueError, "separate host evidence"):
            stages.freeze_reference_style(another, state, local_intent)
        local = self.root / "workshop-local"
        local.mkdir()
        checkout = self.root / "checkout"
        checkout.mkdir()
        bindings = [{"target": f"game@{revision}", "checkout_id": "local", "checkout_path": str(checkout)}
                    for revision in ("r1", "r2")]
        (local / "bindings.json").write_text(json.dumps({"schema": 1, "bindings": bindings}))
        with self.assertRaisesRegex(ValueError, "renew or remove"):
            stages.freeze_reference_style(self.root, state, local_intent, frozen)
        self.assertEqual(stages.freeze_reference_style(self.root, state, {"mode": "stylized"})["scope"]["kind"],
                         "catalog")
        initial = self.call("style", target=original)
        scope = {"kind": "project", "project": initial["scope"]}
        directive = self.style_direction(scope, {"palette": "warm"}, predecessor=initial["revision"])
        current = self.call("style", target=original, directive=directive,
                            **{"trusted-host": self.style_host(initial["scope"], directive)})
        self.assertEqual(self.call("style", target={**original, "revision": "r2"}), current)
        with self.assertRaisesRegex(ValueError, "differs from the binding"):
            self.call("style", target={**original, "checkout_id": "another-checkout"})

    def test_legacy_stage_resumes_without_resolving_project_style(self):
        self.init(goal="references")
        old = self.call("inspect")["state"]
        old.pop("reference-style")
        old.pop("style-intent")
        record = self.root / "workshop-local" / "stages" / f"{old['run']}.json"
        record.write_text(json.dumps(old))
        self.init(goal="references")
        attempt = self.begin("references")
        self.assertNotIn("reference-style", attempt["packet"])
        review = self.submit(attempt, self.references())
        self.review(review)
        self.approve(review)
        self.call("revise", stage="references", attempt=attempt["id"],
                  resolution={"method": "owner-revision", "reason": "Apply the current style on revision."})
        self.assertIn("reference-style", self.begin("references")["packet"])

    def test_provider_selection_defaults_and_legacy_replay(self):
        self.init("blockout")
        state_path = self.root / "workshop-local/stages/test-workflow.json"
        state = json.loads(state_path.read_text())
        self.assertEqual(state.pop("provider"), "blender")
        state_path.write_text(json.dumps(state))
        self.init("blockout")
        self.assertEqual(self.call("inspect")["state"].get("provider", "blender"), "blender")
        with self.assertRaisesRegex(ValueError, "Unknown model provider"):
            self.init("blockout", provider="unregistered")

    def test_provider_approval_binds_estimate_account_and_attempt(self):
        attempt = self.provider_attempt()
        first = self.prepare_provider(attempt)
        approval = self.provider_approval(first)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            self.claim_provider(attempt, "submit", approval=approval, available=False)
        with self.assertRaisesRegex(ValueError, "account"):
            self.claim_provider(attempt, "submit", account="another", approval=approval)
        changed = self.prepare_provider(attempt, credits=35)
        self.assertNotEqual(first["request_sha256"], changed["request_sha256"])
        with self.assertRaisesRegex(ValueError, "approval"):
            self.claim_provider(attempt, "submit", approval=approval)
        claim = self.claim_provider(attempt, "submit", approval=self.provider_approval(changed))
        self.assertEqual(claim["dispatch"]["provider"], "meshy-cli")
        self.assertEqual(claim["dispatch"]["argv"][:4], ["meshy", "image-to-3d", "create", "--async"])
        self.assertEqual(claim["dispatch"]["input"], attempt["packet"]["supplied"]["clay"]["front"])
        with self.assertRaisesRegex(ValueError, "outstanding"):
            self.claim_provider(attempt, "submit", approval=self.provider_approval(changed))
        result = self.record_provider(attempt, claim, outcome="unknown")
        self.assertEqual(result["state"], "unknown")
        read = self.claim_provider(attempt, "status")
        self.assertEqual(read["dispatch"]["argv"][:3], ["meshy", "image-to-3d", "list"])
        with self.assertRaisesRegex(ValueError, "original task ID"):
            self.record_provider(attempt, read, outcome="failed")
        with self.assertRaisesRegex(ValueError, "original dispatch evidence"):
            self.record_provider(attempt, read, outcome="pending", task_id="unattributed-list-entry")
        self.record_provider(attempt, read, outcome="unknown")
        with self.assertRaisesRegex(ValueError, "already been"):
            self.claim_provider(attempt, "submit", approval=self.provider_approval(changed))
        terminal_check = self.claim_provider(attempt, "status")
        recovered = self.artifact({"origin": "fixture", "receipt_reference": "original-host-response",
                                   "request_sha256": changed["request_sha256"], "task_id": "original-job"})
        terminal = self.record_provider(attempt, terminal_check, outcome="failed",
                                        task_id="original-job", recovery=recovered)
        self.assertEqual((terminal["state"], terminal["task_id"]), ("failed", "original-job"))

    def test_tripo_recovery_uses_original_creating_tool_and_key(self):
        attempt = self.provider_attempt("tripo-studio-mcp")
        operation = self.prepare_provider(attempt)
        submit = self.claim_provider(attempt, "submit", approval=self.provider_approval(operation))
        self.assertEqual(submit["dispatch"]["tool"], "tripo_image_to_model")
        key = submit["dispatch"]["arguments"]["idempotency_key"]
        self.record_provider(attempt, submit, outcome="unknown")
        lookup = self.claim_provider(attempt, "status")
        self.assertEqual(lookup["dispatch"]["tool"], "tripo_get_model_task_by_idempotency_key")
        self.assertEqual(lookup["dispatch"]["arguments"], {"creation_tool": "tripo_image_to_model",
                                                          "idempotency_key": key})
        with self.assertRaisesRegex(ValueError, "original task ID"):
            self.record_provider(attempt, lookup, outcome="failed")
        recovered = self.record_provider(attempt, lookup, outcome="pending", task_id="fixture-task")
        self.assertEqual(recovered["task_id"], "fixture-task")
        read = self.claim_provider(attempt, "status")
        self.assertEqual(read["dispatch"]["arguments"], {"task_id": "fixture-task"})
        with self.assertRaisesRegex(ValueError, "task ID"):
            self.record_provider(attempt, read, outcome="pending", task_id="other-task")
        self.record_provider(attempt, read, outcome="succeeded", task_id="fixture-task", asset_id="fixture-asset")
        retrieval = self.claim_provider(attempt, "retrieve")
        self.assertEqual(retrieval["dispatch"]["tool"], "tripo_get_model_asset")
        self.assertEqual(retrieval["dispatch"]["arguments"], {"model_id": "fixture-asset"})

    def test_concurrent_provider_claim_issues_only_one_dispatch(self):
        attempt = self.provider_attempt()
        approval = self.provider_approval(self.prepare_provider(attempt))

        def try_claim():
            try:
                return self.claim_provider(attempt, "submit", approval=approval)
            except ValueError as error:
                return str(error)

        with ThreadPoolExecutor(max_workers=2) as contenders:
            results = [job.result() for job in [contenders.submit(try_claim) for _ in range(2)]]
        self.assertEqual(sum(isinstance(result, dict) for result in results), 1)
        refused = next(result for result in results if isinstance(result, str))
        self.assertRegex(refused, "outstanding|writer cannot acquire")

    def test_provider_unknown_cannot_be_reset_after_reference_drift(self):
        attempt = self.provider_attempt()
        operation = self.prepare_provider(attempt)
        approval = self.provider_approval(operation)
        with self.assertRaisesRegex(ValueError, "Provider approval"):
            self.claim_provider(attempt, "submit", approval=self.provider_approval(operation, "skill-tree-host"))
        claim = self.claim_provider(attempt, "submit", approval=approval)
        original_input = self.root / attempt["packet"]["supplied"]["clay"]["front"]["path"]
        original_input.write_bytes(b"changed after dispatch")
        with self.assertRaisesRegex(ValueError, "Reconcile the original provider operation"):
            self.provider_call("reconcile", attempt, resolution={
                "method": "restart", "reason": "Fixture tries to reset a paid stage",
                "evidence": self.artifact(b"Fixture producer evidence"),
            })
        self.record_provider(attempt, claim, outcome="pending", task_id="original-meshy-task")
        read = self.claim_provider(attempt, "status")
        self.assertIn("original-meshy-task", read["dispatch"]["argv"])
        self.record_provider(attempt, read, outcome="succeeded")
        with self.assertRaisesRegex(ValueError, "current attempt"):
            self.call("provider-handoff", stage="blockout", attempt=attempt["id"])

    def fixture_provider_result(self, attempt, operation):
        claim = self.claim_provider(attempt, "submit", approval=self.provider_approval(operation))
        task_id = "texture-task" if attempt["packet"]["stage"] == "texture" else "geometry-task"
        self.record_provider(attempt, claim, outcome="succeeded", task_id=task_id)
        retrieve = self.claim_provider(attempt, "retrieve")
        header = b"glTF\x02\x00\x00\x00\x10\x00\x00\x00"
        glb = self.artifact(header + b"test", "glb")
        with self.assertRaisesRegex(ValueError, "binary glTF"):
            self.record_provider(attempt, retrieve, outcome="delivered",
                                 artifacts={"glb": self.artifact(b"wrong content", "glb")})
        self.record_provider(attempt, retrieve, outcome="delivered", artifacts={"glb": glb})
        handoff = self.call("provider-handoff", stage=attempt["packet"]["stage"], attempt=attempt["id"])
        self.assertEqual(handoff["glb"], glb)
        artifacts = {"blend": self.artifact(b"fixture Blender candidate"),
                     "provider-glb": glb, **{shot: self.artifact(shot.encode()) for shot in
                                              self.plan[attempt["packet"]["stage"]]["shots"]}}
        artifacts["provider-import"] = self.artifact({**handoff, "origin": "fixture", "blend": artifacts["blend"]})
        return artifacts

    def test_provider_delivery_restores_only_the_recorded_glb(self):
        attempt = self.provider_attempt()
        original = self.fixture_provider_result(attempt, self.prepare_provider(attempt))
        glb = original["provider-glb"]
        source = self.root / glb["path"]
        raw = source.read_bytes()
        source.unlink()
        with self.assertRaisesRegex(ValueError, "Artifact bytes changed"):
            self.call("provider-handoff", stage="blockout", attempt=attempt["id"])
        retry = self.claim_provider(attempt, "retrieve")
        with self.assertRaisesRegex(ValueError, "recorded artifact pins"):
            self.record_provider(attempt, retry, outcome="delivered",
                                 artifacts={"glb": self.artifact(raw[:-1] + b"x", "glb")})
        source.write_bytes(raw)
        restored = self.record_provider(attempt, retry, outcome="delivered", artifacts={"glb": glb})
        self.assertEqual(restored["artifacts"]["glb"], glb)

    def test_provider_edit_keeps_detail_baseline_and_routes_geometry_drift(self):
        attempt = self.provider_attempt(goal="texture")
        with self.assertRaisesRegex(ValueError, "requires a delivered result"):
            self.submit(attempt, {"protected": {}})
        quote = self.prepare_provider(attempt)
        original = self.fixture_provider_result(attempt, quote)
        with self.assertRaisesRegex(ValueError, "Blender handoff"):
            self.submit(attempt, {"protected": {}}, artifacts={**original, "blend": self.artifact(b"alien")})
        blockout = self.submit(attempt, {"protected": {}}, artifacts=original)
        self.review(blockout)
        self.approve(blockout)
        detail = self.submit(self.begin("detail"), {"protected": {"width": {"baseline": 84.251, "candidate": 84.251}}})
        self.review(detail)
        texture = self.begin("texture")
        edit = self.provider_call("provider-prepare", texture, operation="retexture", account="studio",
                                  settings={"prompt": "dark grey ceramic"},
                                  estimate={"credits": 10, "basis": "documented"})["operation"]
        self.assertEqual(edit["request"]["source"]["task_id"], "geometry-task")
        with self.assertRaisesRegex(ValueError, "Provider approval"):
            self.claim_provider(texture, "submit", approval=self.provider_approval(quote))
        updated = self.fixture_provider_result(texture, edit)
        self.assertNotEqual(updated["provider-glb"], original["provider-glb"])
        fingerprints = dict.fromkeys(stages.stage_checks.LOCK_SECTIONS, "a" * 64)
        baseline = self.artifact({"source": detail["candidate"]["artifacts"]["blend"], "status": "passed",
                                  "blender_build": "fixture", "fingerprints": fingerprints})
        changed = dict(fingerprints)
        changed[next(iter(changed))] = "b" * 64
        candidate = self.artifact({"source": updated["blend"], "status": "passed",
                                   "blender_build": "fixture", "fingerprints": changed})
        self.assertEqual(self.submit(texture, {"baseline-lock": baseline, "candidate-lock": candidate},
                                     artifacts=updated)["status"], "repair")
        snapshot = self.call("inspect")
        self.assertEqual(snapshot["stages"]["detail"], "accepted")
        self.assertIn("detail", [step.get("return-to") for step in snapshot["steps"] if step["stage"] == "texture"])

    def test_external_stage_entry_points(self):
        rules = stages.validation_rules
        from unittest.mock import patch
        raw = (SCRIPT.parent/"3d-stage-checks.py").read_bytes()
        original = Path.read_bytes
        for stage, name in (("blockout", "neutral_fit"), ("motion", "temporal_review"),
                            ("unity", "particle_clearance"), ("unity", "rendered_clock")):
            before = rules.implementation(stage, {})
            unrelated = rules.implementation("texture", {})
            edited = raw.replace(b"def "+name.encode()+b"(", b"def "+name.encode()+b"(mutation, ")
            with patch.object(Path, "read_bytes", lambda p: edited if p.name == "3d-stage-checks.py" else original(p)):
                self.assertNotEqual(before, rules.implementation(stage, {}), name)
                self.assertEqual(unrelated, rules.implementation("texture", {}), name)

    def test_scoped_evaluator_revision(self):
        rules = stages.validation_rules
        with TemporaryDirectory() as td:
            folder = Path(td)
            src = SCRIPT.parent
            for name in ("3d-validation-rules.py", "3d-stage-checks.py"):
                (folder/name).write_bytes((src/name).read_bytes())
            with patch.object(rules, "__file__", str(folder/"3d-validation-rules.py")):
                self.init(goal="references")
                attempt = self.submit(self.begin("references"), self.references())
                self.review(attempt)
                self.approve(attempt)
                def status():
                    return self.call("inspect")["stages"]["references"]
                checks = folder/"3d-stage-checks.py"
                original = checks.read_text()
                checks.write_text(original.replace("def preserved_delivery(", "def renamed_delivery("))
                self.assertEqual(status(), "accepted")
                checks.write_text(original.replace("def biological_lengths(", "def renamed_lengths("))
                self.assertEqual(status(), "accepted")
                for name in ("named_map", "consistent_views"):
                    lines = original.splitlines(True)
                    pos = next(i for i, line in enumerate(lines) if line.startswith("def "+name+"("))
                    lines.insert(pos+1, "    return False\n")
                    checks.write_text("".join(lines))
                    self.assertEqual(status(), "stale")
                checks.write_text(original)
                self.assertEqual(status(), "accepted")

    def test_legacy_rule_snapshot_needs_revalidation(self):
        self.init(goal="references")
        attempt = self.submit(self.begin("references"), self.references())
        self.review(attempt)
        self.approve(attempt)
        state = self.call("inspect")["state"]
        packet = state["stages"]["references"]["current"]["packet"]
        previous = packet["validation-rules"].pop("implementation-scope")
        self.assertEqual(stages.stage_status(self.root, state, "references"), "stale")
        packet["validation-rules"]["implementation-scope"] = previous
        self.assertEqual(stages.stage_status(self.root, state, "references"), "accepted")

    def test_effective_rules_show_order_and_advisory_outcome(self):
        name = "consistent-views"
        self.configure_rules(
            {"scope": "asset", "selector": "asset.test", "rule": name, "severity": "advisory"},
            {"scope": "project", "rule": name, "parameters": {"minimum-anchors": 3}},
            {"scope": "asset-family", "selector": "humanoid", "rule": name, "enabled": True},
            {"scope": "task-type", "selector": "revision", "rule": name, "severity": "required"},
            {"scope": "stage", "selector": "references", "rule": name, "severity": "advisory"},
            {"scope": "default", "rule": name, "enabled": False},
        )
        self.init(goal="references", **{"asset-family": "humanoid", "task-type": "revision"})
        effective = self.rule("references", name)
        self.assertEqual(effective["severity"], "advisory")
        self.assertEqual(effective["origins"]["enabled"], "asset-family:humanoid")
        self.assertEqual(effective["origins"]["severity"], "asset:asset.test")
        self.assertEqual(effective["parameters"]["minimum-anchors"], 3)
        attempt = self.submit(self.begin("references"), self.references())
        self.assertEqual(attempt["status"], "review")
        self.assertEqual(attempt["rule-results"][name]["result"], "fail")

    def test_rule_disable_and_configuration_errors(self):
        name = "consistent-views"
        row = {"scope": "project", "rule": name, "enabled": False}
        self.configure_rules(row)
        self.init(goal="references")
        attempt = self.submit(self.begin("references"), {})
        self.assertEqual(attempt["status"], "review")
        self.assertEqual(attempt["rule-results"][name]["result"], "disabled")
        for bad in ({"scope": "stage", "selector": "unknown", "rule": name, "enabled": True},
                    {"scope": "project", "rule": "unknown", "enabled": True},
                    {"scope": "project", "rule": name, "parameters": {"unknown": 1}}):
            with self.subTest(bad=bad):
                self.configure_rules(bad)
                with self.assertRaises(ValueError):
                    self.call("rules")
        self.configure_rules(row, row)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.call("rules")

    def test_rule_retirement_archives_receipt_and_invalidates_current_attempt(self):
        name = "consistent-views"
        self.init(goal="references")
        attempt = self.submit(self.begin("references"), self.references())
        self.review(attempt)
        self.approve(attempt)
        with patch.dict(stages.validation_rules.CATALOG[name], {"lifecycle": "retired"}):
            self.assertEqual(self.call("inspect")["stages"]["references"], "stale")
            decision = self.artifact({"observation": "Prior attempt has no running side effect."})
            self.call("reconcile", stage="references", attempt=attempt["id"], actor="author",
                      resolution={"method": "rule-retired", "reason": "Archive prior rule check.", "evidence": decision})
            archived = self.call("inspect")["state"]["stages"]["references"]["history"][0]
            self.assertEqual(archived["rule-results"][name]["result"], "pass")
            self.assertEqual(self.rule("references", name)["origins"]["enabled"], "retirement")
            self.configure_rules({"scope": "project", "rule": name, "enabled": True})
            with self.assertRaisesRegex(ValueError, "retired"):
                self.call("rules")

    def test_static_prop_geometry_rejects_infeasible_required_baseline(self):
        with self.assertRaisesRegex(ValueError, "blockout.*requires at least 1"):
            self.init(goal="detail", **{"asset-family": "static-prop"})
        self.assertFalse((self.root / "workshop-local/stages/test-workflow.json").exists())
        self.configure_rules({"scope": "project", "rule": "protected-form", "severity": "advisory"})
        self.init(goal="detail", **{"asset-family": "static-prop"})
        self.assertEqual(self.rule("blockout", "protected-form")["severity"], "advisory")

    def test_changed_geometry_rule_rejects_infeasible_baseline_before_dispatch(self):
        self.init(goal="blockout")
        r = self.submit(self.begin("references"), self.references())
        self.review(r)
        self.approve(r)
        clay = self.begin("clay")
        r = self.submit(clay, self.clay(clay))
        self.review(r)
        self.approve(r)
        self.configure_rules({"scope": "stage", "selector": "blockout",
                              "rule": "protected-form", "parameters": {"minimum-features": 1}})
        with self.assertRaisesRegex(ValueError, "blockout.*requires at least 1"):
            self.begin("blockout")
        self.assertNotIn("blockout", self.call("inspect")["state"]["stages"])

    def test_biological_length_protection_cannot_be_disabled(self):
        self.configure_rules({"scope": "asset-family", "selector": "quadruped",
                              "rule": "biological-segment-lengths", "enabled": False})
        with self.assertRaisesRegex(ValueError, "protected"):
            self.init(goal="motion", motion=True, **{"asset-family": "quadruped"})

    @staticmethod
    def bones():
        return {"left-upper": {"bone": "left_upper", "head": "left_root", "tail": "left_joint",
                               "bind-length-m": 0.5},
                "right-upper": {"bone": "right_upper", "head": "right_root", "tail": "right_joint",
                                "bind-length-m": 0.5}}

    def test_biological_length_scope_and_evaluated_samples(self):
        exception = {"kind": "bone-length-exception", "origin": "owner", "asset": "asset.test",
                     "segments": ["left-upper"], "clips": ["walk"],
                     "instruction": "Allow left upper segment stretch in Walk.",
                     "reference": "Isolated fixture instruction"}
        with self.assertRaisesRegex(ValueError, "observed owner scope"):
            self.init("motion", motion=True, diagnostic=True, temporal=True, bones=self.bones(),
                      exceptions=[self.artifact({**exception, "origin": "agent"})],
                      **{"asset-family": "quadruped"})
        self.init("motion", motion=True, diagnostic=True, temporal=True, bones=self.bones(),
                  exceptions=[self.artifact(exception)], **{"asset-family": "quadruped"})
        self.assertEqual(self.call("rules", stage="motion")["rules"]["motion"]["motion-exceptions"],
                         [["walk", "left-upper"]])
        detail = self.through_detail()["candidate"]["artifacts"]["blend"]
        bind_evidence = {"kind": "biological-bind-lengths", "source": detail,
                         "rest-lengths-m": {"left_upper": 0.5, "right_upper": 0.5}}
        artifacts = {name: self.artifact(name.encode()) for name in ("clip", *self.plan["motion"]["shots"])}
        artifacts["blend"] = self.artifact(b"animated fixture", "blend")
        views = {}
        scope = self.plan["motion"]["requirements"]["temporal-review"]
        for role, shot in scope["views"].items():
            views[role] = {"shot": shot}
            for speed, step in stages.stage_checks.MOTION_SAMPLE_STEP.items():
                key = f"{role}-{speed}"
                artifacts[key] = self.artifact(key.encode(), "mp4")
                views[role][speed] = footage(scope, shot, artifacts[key], list(range(4, 21, step)))
        capture = {"kind": "temporal-motion-capture", "scene": "Scene",
                   "blend": artifacts["blend"], "clip": artifacts["clip"],
                   "clips": {"walk": {"action": "Walk", "fps": 30, "initial": scope["rigs"]["walk"]["initial"], "views": views}}}
        observation = {"clips": {"walk": {"sample_count": 17, "between_keys": True, "loop_ok": True,
                                          "intersections": 0, "penetrations": 0, "max_slip_m": 0}},
                       "temporal-motion-capture": self.artifact(capture),
                       "bone-bind-lengths": self.artifact(bind_evidence)}
        samples = [{"tick": tick, "lengths": {"left-upper": {"joint-m": 0.6, "bone-m": 0.6},
                                             "right-upper": {"joint-m": 0.5, "bone-m": 0.5}}}
                   for tick in range(4, 21)]
        evidence = {"kind": "biological-segment-lengths", "scene": "Scene",
                    "blend": artifacts["blend"], "clip": artifacts["clip"], "segments": self.bones(),
                    "clips": {"walk": {"action": "Walk", "samples": samples}}}
        name = "biological-segment-lengths"
        missing = self.submit(self.begin("motion"), observation, artifacts=artifacts)
        self.assertEqual(missing["failures"], ["technical-" + name])
        self.repair(missing, "collect-length-measurement")
        samples[3]["lengths"]["right-upper"]["bone-m"] = 0.51
        pin = self.artifact(evidence)
        bad = self.submit(self.begin("motion"), {**observation, "bone-lengths": pin}, "r2", artifacts)
        self.assertEqual(bad["failures"], ["technical-" + name])
        self.repair(bad, "repair-right-upper")
        samples[3]["lengths"]["right-upper"]["bone-m"] = 0.5
        pin = self.artifact(evidence)
        for revision, bad_baseline, method in (
            ("r3", {**bind_evidence, "source": artifacts["blend"]}, "measure-admitted-rest-rig"),
            ("r4", {**bind_evidence, "rest-lengths-m": {"left_upper": 0.5, "right_upper": 0.53}},
             "restore-original-bind-lengths"),
            ("r5", {**bind_evidence, "rest-lengths-m": {**bind_evidence["rest-lengths-m"], "third_bone": 0.5}},
             "include-complete-anatomical-inventory"),
        ):
            mismatched = self.submit(self.begin("motion"), {**observation, "bone-lengths": pin,
                                     "bone-bind-lengths": self.artifact(bad_baseline)}, revision, artifacts)
            self.assertEqual(mismatched["failures"], ["technical-" + name])
            self.repair(mismatched, method, self.artifact({"observation": method}))
        good = self.submit(self.begin("motion"), {**observation, "bone-lengths": pin}, "r6", artifacts)
        self.assertEqual(good["status"], "review")
        self.assertEqual(good["rule-results"][name]["evidence"]["bone-lengths"], pin)
        (self.root / pin["path"]).write_bytes(b"changed")
        self.assertEqual(self.call("inspect")["stages"]["motion"], "stale")

    def test_config_drift_changes_only_affected_rule_revision(self):
        self.init("blockout")
        before = self.call("rules")["rules"]
        self.configure_rules({"scope": "stage", "selector": "blockout",
                              "rule": "protected-form", "parameters": {"minimum-features": 2}})
        after = self.call("rules")["rules"]
        self.assertEqual(before["references"]["revision"], after["references"]["revision"])
        self.assertNotEqual(before["blockout"]["revision"], after["blockout"]["revision"])

    def mirrored_scope(self):
        return {"kind": "mirrored", "basis": self.artifact(b"Brief requires a mirror-symmetric animal."),
                "scene": "Scene", "symmetry_frame": "world", "axes": ["Y"], "subjects": ["body"],
                "closed_subjects": ["body"], "pose": "quadruped-square", "state": "neutral"}

    def mirrored_reference(self, attempt, observations, *, wrong=None, revision="r1"):
        stage = attempt["packet"]["stage"]
        primary = stages.ARTIFACTS[stage]
        shots = self.plan[stage]["shots"]
        artifacts = {key: self.artifact(f"{stage} {key} {revision}".encode())
                     for key in (primary, *shots, "reflection-overlay")}
        receipt = {"kind": "neutral-reference-symmetry", "symmetry_frame": "world", "axes": ["Y"],
                   "state": "neutral", "primary": artifacts[primary],
                   "shots": {key: artifacts[key] for key in shots},
                   "checks": {"Y": {"views": ["front", "top"], "comparison": artifacts["reflection-overlay"],
                                    "unmatched_landmarks": [], "unmatched_outline_regions": []}}}
        if wrong == "overlay":
            receipt["checks"]["Y"]["comparison"] = artifacts["front"]
        if wrong == "shape":
            receipt["checks"]["Y"]["unmatched_outline_regions"] = ["ear"]
        if wrong == "primary":
            receipt["primary"] = self.artifact(b"a different sheet")
        proof = self.artifact(receipt)
        return self.submit(attempt, {**observations, "neutral-reference-symmetry": proof}, revision, artifacts)

    def mirrored_mesh(self, attempt, *, wrong=None, revision="r1"):
        stage = attempt["packet"]["stage"]
        artifacts = {key: self.artifact(f"{stage} {key} {revision}".encode())
                     for key in ("blend", *self.plan[stage]["shots"])}

        def phase():
            return {"passed": True, "vertices": 8, "faces": 6, "invalid_vertices": 0,
                    "axes": {"Y": {"passed": True, "unmatched_vertices": 0, "unmatched_faces": 0,
                                    "unmatched_edges": 0}},
                    "integrity": {"body": {"boundary_edges": 0, "nonmanifold_edges": 0, "degenerate_faces": 0,
                                           "duplicate_center_vertices": 0, "passed": True}}}

        receipt = {"kind": "neutral-geometry-symmetry", "asset_sha256": artifacts["blend"]["sha256"],
                   "scene": "Scene", "symmetry_frame": "world", "axes": ["Y"],
                   "subjects": ["body"], "closed_subjects": ["body"],
                   "checks": {"bind": phase(), "evaluated-neutral": phase()}, "passed": True}
        if wrong == "source":
            receipt["asset_sha256"] = "1" * 64
        if wrong == "faces":
            receipt["checks"]["evaluated-neutral"]["axes"]["Y"]["unmatched_faces"] = 1
        if wrong == "seam":
            receipt["checks"]["bind"]["integrity"]["body"]["duplicate_center_vertices"] = 1
        rows = {"width": {"baseline": 84.251, "candidate": 84.251}} if stage == "detail" else {}
        return self.submit(attempt, {"protected": rows, "neutral-geometry-symmetry": self.artifact(receipt)},
                           revision, artifacts)

    def begin(self, stage, actor="author"):
        return self.call("begin", stage=stage, actor=actor)["attempt"]

    def control_import(self, attempt, fault=None, revision='r1'):
        from copy import deepcopy
        packet = attempt['packet']
        animated = 'motion' in packet['supplied']
        inputs = packet['export-inputs']
        artifact = self.artifact(b"export bytes")
        settings = self.artifact(dict(unit='m', compression=False))
        matrix = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
        clip = dict(duration=1., events=[dict(time=.5, name='step')],
                    samples=[dict(time=t, root=[t, 0, 0], pose={'hip': matrix[:]}) for t in (0., .5, 1.)])
        measured = dict(unit=1, scale=[1, 1, 1], pivot=[1, 0, 0], axes=['X', 'Y', 'Z'],
                        dependencies={'albedo': 'a'*64}, skin='d'*64 if animated else None,
                        bones={'hip': dict(path='Root/Hip', bind=matrix[:])} if animated else {},
                        clips={'walk': clip} if animated else {})
        source = self.artifact(dict(inputs=inputs, exporter='fixture 1', measured=measured))
        actual = deepcopy(measured)
        if fault == 'unit':
            actual['unit'] = .01
        if fault == 'pivot':
            actual['pivot'][0] += .01
        if fault == 'mirror':
            actual['axes'][0] = '-X'
        if fault == 'dependency':
            actual['dependencies'].clear()
        if fault == 'clip':
            actual['clips'].clear()
        if fault == 'bind':
            actual['bones']['hip']['bind'][3] = 2.
        if fault == 'skin':
            actual['skin'] = '0'*64
        if fault in ('time', 'event', 'root', 'pose'):
            walk = actual['clips']['walk']
            if fault == 'time':
                walk['duration'] += .1
            if fault == 'event':
                walk['events'].clear()
            if fault == 'root':
                walk['samples'][-1]['root'][0] = 0.
            if fault == 'pose':
                walk['samples'][1]['pose']['hip'][2] = .2
        if fault == 'small':
            actual['pivot'][1] += .000001
        control = self.artifact(dict(export=artifact if fault != 'bytes' else source,
                                     settings=settings, importer='fixture 2', measured=actual))
        receipt = self.artifact(dict(attempt=attempt['id'], inputs=inputs if fault != 'source' else {},
                                     export=artifact, settings=settings, exporter='fixture 1',
                                     importer='fixture 2', source=source, control=control))
        observations = {'round-trip': receipt}
        if fault == 'flags':
            observations = {'round-trip': dict.fromkeys(('scale', 'axes', 'pivot', 'skin', 'animation',
                                                          'dependencies'), True)}
        return self.submit(attempt, observations, revision, {'export': artifact})

    def submit(self, attempt, observations, revision="r1", artifacts=None):
        stage = attempt["packet"]["stage"]
        if artifacts is None:
            artifacts = {key: self.artifact(f"fixture artifact {key}".encode())
                         for key in (stages.ARTIFACTS[stage], *self.plan[stage]["shots"])}
        report = self.artifact({"attempt": attempt["id"], "stage": stage, "artifacts": stages.digest(artifacts),
                                "checks": dict.fromkeys(stages.CHECKS[stage], True), "observations": observations})
        return self.call("submit", stage=stage, attempt=attempt["id"], actor="author",
                         candidate={"revision": revision, "artifacts": artifacts, "technical": report})["attempt"]

    def approve(self, attempt):
        return self.call("approve", stage=attempt["packet"]["stage"], attempt=attempt["id"],
                         decision={"origin": "fixture", "answer": "accept",
                                   "candidate": attempt["candidate_digest"]})

    def review(self, attempt, reviewer="critic", failing=None, incomplete=False):
        stage = attempt["packet"]["stage"]
        shots = self.plan[stage]["shots"]
        rows = {shot: {"result": "pass", "observation": "Compared with fixture reference.",
                       "artifact": attempt["candidate"]["artifacts"][shot]}
                for shot in (shots[:-1] if incomplete else shots)}
        if failing:
            rows[shots[0]].update(result="fail", finding=failing, region="inner cheek",
                                  expected="Smooth round contour", observation="Visible ridge in grazing light")
        receipt = self.artifact({"attempt": attempt["id"], "reviewer": reviewer,
                                 "candidate": attempt["candidate_digest"], "shots": rows})
        return self.call("review", stage=stage, attempt=attempt["id"], review=receipt)

    def references(self, swapped=False):
        return {"views": {shot: {"state": "neutral", "expression": "calm",
                                "anchors": {"paw": {"side": "right" if swapped and shot == "top" else "left",
                                                    "contact": True, "anchor": "front-paw"}}}
                          for shot in self.plan["references"]["shots"]}}

    def clay(self, attempt, mark=False):
        return {"pairs": {shot: {"registered": True, "color": attempt["packet"]["supplied"]["references"][shot],
                                 "texture-like": ["iris"] if mark and shot == "front" else []}
                          for shot in self.plan["clay"]["shots"]}}

    def through_detail(self):
        approved = self.submit(self.begin("references"), self.references())
        self.review(approved)
        self.approve(approved)
        clay = self.begin("clay")
        approved = self.submit(clay, self.clay(clay))
        self.review(approved)
        self.approve(approved)
        geom = self.begin("blockout")
        self.assertNotIn("color", geom["packet"]["supplied"]["clay"])
        self.assertNotIn("review-input", geom["packet"]["supplied"]["clay"])
        approved = self.submit(geom, {"protected": {}})
        self.review(approved)
        self.approve(approved)
        geom = self.begin("detail")
        approved = self.submit(geom, {"protected": {"width": {"baseline": 84.251, "candidate": 84.251}}})
        self.review(approved)
        return approved

    def repair(self, attempt, method="reshape", evidence=None):
        resolution = {"method": method, "reason": "Repair scoped fixture issue"}
        if evidence is not None:
            resolution["evidence"] = evidence
        return self.call("repair", stage=attempt["packet"]["stage"], attempt=attempt["id"],
                         resolution=resolution)

    def test_resume_gate_detects_swapped_limb_and_requires_fresh_artifacts(self):
        self.init("references")
        a = self.begin("references")
        self.assertEqual(self.begin("references")["id"], a["id"])
        with self.assertRaisesRegex(ValueError, "Original producer"):
            self.begin("references", "replacement")
        bad = self.submit(a, self.references(swapped=True))
        self.assertEqual(bad["failures"], ["technical-consistent-views"])
        with self.assertRaisesRegex(ValueError, "reviewed candidate"):
            self.approve(bad)
        self.repair(bad)
        a = self.begin("references")
        self.assertNotEqual(a["id"], bad["id"])
        good = self.submit(a, self.references(), "r2")
        with self.assertRaisesRegex(ValueError, "Independent reviewer"):
            self.review(good, reviewer="author")
        with self.assertRaisesRegex(ValueError, "every planned shot"):
            self.review(good, incomplete=True)
        self.review(good)
        self.approve(good)
        self.assertEqual(self.call("next")["status"], "complete")
        (self.root / good["candidate"]["artifacts"]["top"]["path"]).write_bytes(b"drift")
        self.assertEqual(self.call("next")["steps"], [{"stage": "references", "status": "stale"}])

    def test_predecessors_and_clay_surface_gate(self):
        self.init("blockout")
        with self.assertRaisesRegex(ValueError, "predecessor"):
            self.begin("clay")
        refs = self.submit(self.begin("references"), self.references())
        self.review(refs)
        with self.assertRaisesRegex(ValueError, "predecessor"):
            self.begin("clay")
        self.approve(refs)
        a = self.begin("clay")
        rejected = self.submit(a, self.clay(a, mark=True))
        self.assertEqual(rejected["failures"], ["technical-clay-only"])
        self.repair(rejected)
        a = self.begin("clay")
        replacement = self.submit(a, self.clay(a), "r2")
        self.review(replacement)
        self.approve(replacement)
        self.assertEqual(self.call("next")["steps"], [{"stage": "blockout", "status": "pending"}])
        # A visually approved predecessor cannot mask a changed source image.
        (self.root / refs["candidate"]["artifacts"]["top"]["path"]).write_bytes(b"changed")
        self.assertEqual(self.call("inspect")["stages"]["clay"], "stale")

    def test_repeat_visual_failure_blocks_redundant_repair(self):
        self.init("references")
        for rev in ("r1", "r2"):
            a = self.submit(self.begin("references"), self.references(), rev)
            self.review(a, failing="cheek-ridge")
            if rev == "r1":
                self.repair(a)
        with self.assertRaisesRegex(ValueError, "distinct repair method"):
            self.repair(a)
        self.repair(a, method="replace-local-surface")
        self.assertEqual(self.call("next")["steps"], [{"stage": "references", "status": "pending"}])

    def test_texture_drift_motion_intersection_and_targeted_review(self):
        self.init("export", motion=True)
        base = self.through_detail()
        expected = dict.fromkeys(("geometry", "uv", "weights", "rig", "pose", "animation", "material_assignments"), "0" * 64)
        baseline = self.artifact({"source": base["candidate"]["artifacts"]["blend"], "status": "passed",
                                  "blender_build": "fixture", "fingerprints": expected})
        texture = self.begin("texture")
        arts = {name: self.artifact(b"candidate texture") for name in ("blend", *self.plan["texture"]["shots"])}
        candidate_lock = self.artifact({"source": arts["blend"], "status": "passed", "blender_build": "fixture",
                                        "fingerprints": {**expected, "geometry": "1" * 64}})
        tex = self.submit(texture, {"baseline-lock": baseline, "candidate-lock": candidate_lock}, artifacts=arts)
        self.assertEqual(tex["failures"], ["technical-surface-only"])
        self.repair(tex, "restore-approved-mesh")
        tex = self.begin("texture")
        approved_lock = self.artifact({"source": arts["blend"], "status": "passed", "blender_build": "fixture",
                                       "fingerprints": expected})
        tex = self.submit(tex, {"baseline-lock": baseline, "candidate-lock": approved_lock}, "r2", arts)
        self.review(tex)
        self.approve(tex)
        motion = self.begin("motion")
        samples = {"sample_count": 100, "between_keys": True, "loop_ok": True, "intersections": 5,
                   "penetrations": 0, "max_slip_m": 0.001, "allowed_slip_m": 0.002}
        motion = self.submit(motion, {"clips": {"walk": samples}})
        self.assertEqual(motion["failures"], ["technical-continuous-motion"])
        self.repair(motion, "adjust-stride")
        motion = self.submit(self.begin("motion"), {"clips": {"walk": {**samples, "intersections": 0}}}, "r2")
        self.review(motion)
        export = self.begin("export")
        self.assertEqual(set(export["packet"]["supplied"]), {"texture", "motion"})
        invalid = self.control_import(export, "pivot")
        self.assertEqual(invalid["failures"], ["technical-round-trip"])
        self.repair(invalid, "preserve-body-pivot")
        good = self.control_import(self.begin("export"), revision="r2")
        self.assertEqual(good["status"], "accepted")
        self.call("revise", stage="motion", attempt=motion["id"],
                  resolution={"method": "update-stride", "reason": "Approved movement change"})
        status = self.call("inspect")["stages"]
        self.assertEqual((status["texture"], status["motion"], status["export"]), ("accepted", "pending", "stale"))

    def test_frozen_shot_identity_and_unrelated_files(self):
        self.init("references")
        a = self.begin("references")
        inputs = self.references(swapped=True)
        inputs["views"]["top"]["state"] = "invented-neutral"
        result = self.submit(a, inputs)
        self.assertEqual(result["failures"], ["technical-consistent-views"])
        self.repair(result)
        good = self.submit(self.begin("references"), self.references(), "r2")
        self.review(good)
        self.approve(good)
        for name in ("README.md", ".DS_Store"):
            (self.root / name).write_text("unrelated input")
        self.assertEqual(self.call("next")["status"], "complete")

    def test_new_live_surface_plan_requires_additional_diagnostic_angles(self):
        self.init("blockout")
        request = {"asset": "asset.test", "target": {"id": "target.test", "revision": "r1", "checkout_id": "checkout.test"},
                   "goal": "blockout", "stages": self.plan}
        with self.assertRaisesRegex(ValueError, "diagnostic shots"):
            stages.execute(self.root, "live-surface", "init", request)
        self.assertIn("blockout", stages.plan_for(self.root, request, new_run=False))
        blockout = self.plan["blockout"]
        blockout["requirements"] = {"diagnostic-shots": ["reverse", "grazing"]}
        with self.assertRaisesRegex(ValueError, "additional diagnostic shots"):
            stages.execute(self.root, "live-surface", "init", request)
        blockout["shots"].extend(["reverse", "grazing"])
        with self.assertRaisesRegex(ValueError, "resolved neutral symmetry intent"):
            stages.execute(self.root, "live-surface", "init", request)
        request["neutral-symmetry"] = self.mirrored_scope()
        self.assertEqual(stages.execute(self.root, "live-surface", "init", request)["status"], "created")

    def test_mirrored_plan_rejects_expressive_modeling_and_requires_owner_for_asymmetry(self):
        self.init("clay")
        request = {"asset": "asset.test", "target": "target.test", "goal": "clay", "fixture": True,
                   "stages": self.plan, "neutral-symmetry": self.mirrored_scope()}
        states = self.plan["references"]["requirements"]["shot-states"]
        states["front"] = "gesturing"
        with self.assertRaisesRegex(ValueError, "same neutral state"):
            stages.execute(self.root, "expressive-colors", "init", request)
        states["front"] = "neutral"
        self.plan["clay"]["shots"].remove("top")
        with self.assertRaisesRegex(ValueError, "same neutral modeling shots"):
            stages.execute(self.root, "partial-clay", "init", request)
        asymmetric = {"kind": "asymmetric", "scope": "left shoulder armor",
                      "basis": self.artifact({"origin": "agent", "choice": "asymmetric",
                                              "scope": "left shoulder armor", "observation": "A creative choice."})}
        request["neutral-symmetry"] = asymmetric
        with self.assertRaisesRegex(ValueError, "observed owner instruction"):
            stages.execute(self.root, "agent-asymmetry", "init", request)
        asymmetric["basis"] = self.artifact({"origin": "owner", "choice": "asymmetric",
                                            "scope": "left shoulder armor", "observation": "Keep the large left pauldron."})
        self.assertEqual(stages.execute(self.root, "owner-asymmetry", "init", request)["status"], "created")

    def test_neutral_reference_proof_holds_clay_and_binds_the_current_color_and_clay(self):
        self.init("blockout", mirrored=True)
        for index, failure in enumerate(("overlay", "shape", "primary"), 1):
            attempt = self.mirrored_reference(self.begin("references"), self.references(),
                                              wrong=failure, revision=f"r{index}")
            self.assertEqual(attempt["failures"], ["technical-neutral-reference-symmetry"])
            self.repair(attempt, f"correct-{failure}", attempt["candidate"]["technical"])
        color = self.mirrored_reference(self.begin("references"), self.references(), revision="r4")
        self.review(color)
        self.approve(color)
        attempt = self.begin("clay")
        invalid = self.submit(attempt, self.clay(attempt))
        self.assertEqual(invalid["failures"], ["technical-neutral-reference-symmetry"])
        self.repair(invalid, "compare-neutral-clay")
        attempt = self.begin("clay")
        corrected = self.mirrored_reference(attempt, self.clay(attempt), revision="r2")
        self.review(corrected)
        self.approve(corrected)
        self.assertEqual(self.call("next")["steps"], [{"stage": "blockout", "status": "pending"}])
        record = corrected["observation_pins"]["neutral-reference-symmetry"]
        (self.root / record["path"]).write_bytes(b"stale")
        self.assertEqual(self.call("inspect")["stages"]["clay"], "stale")
        with self.assertRaisesRegex(ValueError, "missing or stale"):
            self.begin("blockout")

    def test_exact_mesh_gate_rejects_unmatched_evaluated_faces_and_unwelded_center(self):
        self.init("detail", mirrored=True)
        valid = self.mirrored_reference(self.begin("references"), self.references())
        self.review(valid)
        self.approve(valid)
        attempt = self.begin("clay")
        valid = self.mirrored_reference(attempt, self.clay(attempt))
        self.review(valid)
        self.approve(valid)
        for index, failure in enumerate(("source", "faces", "seam"), 1):
            invalid = self.mirrored_mesh(self.begin("blockout"), wrong=failure, revision=f"r{index}")
            self.assertEqual(invalid["failures"], ["technical-neutral-geometry-symmetry"])
            self.repair(invalid, f"check-{failure}", invalid["candidate"]["technical"])
        valid = self.mirrored_mesh(self.begin("blockout"), revision="r4")
        self.review(valid)
        self.approve(valid)
        self.assertEqual(self.mirrored_mesh(self.begin("detail"))["status"], "review")

    def test_motion_diagnostics_reject_reused_images_and_hold_visible_folds(self):
        self.init("export", motion=True, diagnostic=True)
        self.through_detail()
        started = self.begin("motion")
        clips = {"walk": {"sample_count": 32, "between_keys": True, "loop_ok": True,
                          "intersections": 0, "penetrations": 0, "max_slip_m": 0.001}}
        artifacts = {name: self.artifact(name.encode()) for name in ("clip", *self.plan["motion"]["shots"])}
        repeated = {**artifacts, "reverse-axilla": self.artifact(b"side")}
        with self.assertRaisesRegex(ValueError, "distinct captured evidence"):
            self.submit(started, {"clips": clips}, artifacts=repeated)
        candidate = self.submit(started, {"clips": clips}, artifacts=artifacts)
        with self.assertRaisesRegex(ValueError, "every planned shot"):
            self.review(candidate, incomplete=True)
        rows = {name: {"artifact": artifacts[name], "result": "pass", "observation": "Surface continuous."}
                for name in self.plan["motion"]["shots"]}
        rows["grazing-underbody"].update(result="fail", observation="Sharp pinch at toe-off.",
                                         region="left axilla", expected="Smooth transition", finding="axilla-pinch")
        receipt = self.artifact({"attempt": started["id"], "candidate": candidate["candidate_digest"],
                                 "reviewer": "critic", "shots": rows})
        held = self.call("review", stage="motion", attempt=started["id"], review=receipt)["attempt"]
        self.assertEqual(held["status"], "repair")
        self.assertEqual(held["failures"], ["axilla-pinch"])

    def test_live_motion_requires_distinct_playback_views_and_full_ranges(self):
        self.init("motion", motion=True, diagnostic=True, mirrored=True, temporal=True, bones=self.bones())
        request = {"asset": "asset.test", "target": {"id": "target.test", "revision": "r1", "checkout_id": "checkout.test"},
                   "goal": "motion", "stages": self.plan, "neutral-symmetry": self.mirrored_scope()}
        requirements = self.plan["motion"]["requirements"]
        temporal = requirements.pop("temporal-review")
        with self.assertRaisesRegex(ValueError, "frozen full clip range"):
            stages.plan_for(self.root, request)
        requirements["temporal-review"] = temporal
        temporal["views"]["right"] = "side"
        with self.assertRaisesRegex(ValueError, "left, right, underside"):
            stages.plan_for(self.root, request)
        temporal["views"]["right"] = "opposing-profile"
        with self.assertRaisesRegex(ValueError, "motion contract"):
            stages.plan_for(self.root, request)
        requirements["motion-contracts"] = {"walk": dict(route="import", subject="fox", state="loaded")}
        clip = dict(source=self.artifact(b"recorded take"), take="Walk", provenance="Recorded test",
                    limitations="No paired artwork")
        self.plan["motion"]["inputs"]["motion-sources"] = self.artifact(dict(clips=dict(walk=clip)))
        self.assertIn("motion", stages.plan_for(self.root, request))

    def test_legacy_motion_approval_remains_readable_and_cannot_start_new_live_export(self):
        self.init("export", motion=True)
        state = {"fixture": False, "plan": self.plan,
                 "stages": {"motion": {"current": {"status": "accepted"}}}}
        with self.assertRaisesRegex(ValueError, "Requalify legacy live motion"):
            stages.patch(self.root, self.root / "state.json", state, "begin", {"stage": "export", "actor": "author"})
        legacy = state["stages"]["motion"]["current"]
        legacy["observation_pins"] = {"temporal-motion-capture": self.artifact({"legacy": True})}
        with self.assertRaisesRegex(ValueError, "Requalify legacy live motion"):
            stages.patch(self.root, self.root / "state.json", state, "begin", {"stage": "export", "actor": "author"})
        self.assertEqual(legacy["status"], "accepted")

    def test_legacy_motion_next_reports_requalification_and_keeps_accepted_receipt(self):
        self.init(goal="export", motion=True)
        state = self.call("inspect")["state"]
        state["fixture"] = False
        state.pop("rule-context")
        # Model previously accepted predecessors using matching stored seals.
        for stage in ("references", "clay", "blockout", "detail", "texture", "motion"):
            packet = {"inputs": {}, "predecessors": {}}
            state["stages"][stage] = {"current": {"status": "accepted", "packet": packet}, "history": []}
        state["stages"]["motion"]["current"]["observation_pins"] = {
            "temporal-motion-capture": self.artifact({"scene": "Legacy accepted scene"})}
        self.assertEqual(stages.stage_status(self.root, state, "motion"), "accepted")
        step, = stages.frontier(self.root, state)
        self.assertEqual(step["stage"], "export")
        self.assertEqual(step["status"], "blocked")
        self.assertIn("Requalify legacy live motion", step["reason"])

    @unittest.skipUnless(which("ffmpeg") and which("ffprobe"), "Local media tools are unavailable")
    def test_decoded_video_count_and_cadence_disagree_with_claimed_grid(self):
        good = self.root / "good.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=32x32:rate=30",
                        "-frames:v", "5", "-c:v", "mpeg4", str(good)], check=True, timeout=10)
        self.assertTrue(stages.stage_checks.video_timing(good, 5, 30))
        self.assertFalse(stages.stage_checks.video_timing(good, 17, 30))
        self.assertFalse(stages.stage_checks.video_timing(good, 5, 24))
        text = self.root / "fake.mp4"
        text.write_bytes(b"not a video")
        self.assertFalse(stages.stage_checks.video_timing(text, 5, 30))

    def test_temporal_capture_rejects_reordered_samples_and_review_blocks_flashing_surface(self):
        self.init("motion", motion=True, diagnostic=True, temporal=True)
        self.through_detail()
        plan = self.plan["motion"]
        clips = {"walk": {"sample_count": 17, "between_keys": True, "loop_ok": True,
                          "intersections": 0, "penetrations": 0, "max_slip_m": 0.001}}
        artifacts = {shot: self.artifact(shot.encode()) for shot in ("clip", *plan["shots"])}
        artifacts["blend"] = self.artifact(b"exact animated source", "blend")
        views, playback = {}, {}
        scope = plan["requirements"]["temporal-review"]
        for role, shot in scope["views"].items():
            views[role] = {"shot": shot}
            playback[role] = {}
            for speed, step in stages.stage_checks.MOTION_SAMPLE_STEP.items():
                key = f"{role}-{speed}"
                artifacts[key] = self.artifact(key.encode(), "mp4")
                views[role][speed] = footage(scope, shot, artifacts[key], list(range(4, 21, step)))
                playback[role][speed] = {"video": artifacts[key], "full_playback": True,
                                         "loop_boundary_reviewed": True, "result": "pass",
                                         "observation": "Compared all consecutive samples on the fixed view."}
        capture = {"kind": "temporal-motion-capture", "scene": "Test Scene",
                   "blend": artifacts["blend"], "clip": artifacts["clip"],
                   "clips": {"walk": {"action": "Walk", "fps": 30, "initial": scope["rigs"]["walk"]["initial"], "views": views}}}
        bad = self.submit(self.begin("motion"), {"clips": clips}, artifacts=artifacts)
        self.assertEqual(bad["failures"], ["technical-temporal-motion-capture"])
        self.repair(bad, "add-playback-captures")
        ticks = views["underside"]["slow"]["ticks"]
        ticks[8], ticks[9] = ticks[9], ticks[8]
        bad = self.submit(self.begin("motion"), {"clips": clips, "temporal-motion-capture": self.artifact(capture)},
                          "r2", artifacts)
        self.assertEqual(bad["failures"], ["technical-temporal-motion-capture"])
        self.repair(bad, "restore-native-frame-order")
        ticks[8], ticks[9] = ticks[9], ticks[8]
        candidate = self.submit(self.begin("motion"), {"clips": clips, "temporal-motion-capture": self.artifact(capture)},
                                "r3", artifacts)
        with self.assertRaisesRegex(ValueError, "every required clip"):
            self.review(candidate)
        shot_results = {shot: {"artifact": artifacts[shot], "result": "pass", "observation": "Still looks smooth."}
                        for shot in plan["shots"]}
        report = {"attempt": candidate["id"], "reviewer": "critic", "candidate": candidate["candidate_digest"],
                  "shots": shot_results, "playback": {"walk": playback}}
        underside = playback["underside"]["slow"]
        underside["loop_boundary_reviewed"] = False
        with self.assertRaisesRegex(ValueError, "complete observation"):
            self.call("review", stage="motion", attempt=candidate["id"], review=self.artifact(report))
        underside.update(loop_boundary_reviewed=True, result="fail", finding="axilla-flash", tick=13,
                         region="front axilla", observation="A flap protrudes briefly at frame 3.25.")
        held = self.call("review", stage="motion", attempt=candidate["id"], review=self.artifact(report))["attempt"]
        self.assertEqual(held["failures"], ["axilla-flash"])
        self.repair(held, "remove-transient-fold")
        with self.assertRaisesRegex(ValueError, "must be recaptured"):
            self.submit(self.begin("motion"), {"clips": clips, "temporal-motion-capture": self.artifact(capture)},
                        "r4", artifacts)
        artifacts["underside-slow"] = self.artifact(b"new underside sequence after repair", "mp4")
        views["underside"]["slow"]["video"] = artifacts["underside-slow"]
        underside["video"] = artifacts["underside-slow"]
        fixed = self.submit(self.begin("motion"), {"clips": clips, "temporal-motion-capture": self.artifact(capture)},
                            "r4", artifacts)
        underside.update(result="pass", observation="Axilla transition stays smooth in the slow sequence.")
        report.update(attempt=fixed["id"], candidate=fixed["candidate_digest"])
        self.assertEqual(self.call("review", stage="motion", attempt=fixed["id"],
                                   review=self.artifact(report))["status"], "accepted")

    def test_scene_requires_the_admitted_export_and_required_controls(self):
        self.init("delivery", motion=True)
        base = self.through_detail()
        sections = dict.fromkeys(("geometry", "uv", "weights", "rig", "pose", "animation", "material_assignments"), "0" * 64)
        def lock(source):
            return self.artifact({"source": source, "status": "passed", "blender_build": "fixture",
                                  "fingerprints": sections})
        texture = self.begin("texture")
        textured = {name: self.artifact(b"texture fixture") for name in ("blend", *self.plan["texture"]["shots"])}
        texture = self.submit(texture, {"baseline-lock": lock(base["candidate"]["artifacts"]["blend"]),
                                        "candidate-lock": lock(textured["blend"])}, artifacts=textured)
        self.review(texture)
        self.approve(texture)
        samples = {"sample_count": 2, "between_keys": True, "loop_ok": True, "intersections": 0,
                   "penetrations": 0, "max_slip_m": 100, "allowed_slip_m": 101}
        motion = self.submit(self.begin("motion"), {"clips": {"walk": samples}})
        self.assertEqual(motion["failures"], ["technical-continuous-motion"])
        self.repair(motion)
        motion = self.submit(self.begin("motion"), {"clips": {"walk": {
            **samples, "sample_count": 80, "max_slip_m": 0.001}}}, "r2")
        self.review(motion)
        exported = self.control_import(self.begin("export"))
        scene_content = b"Unity fixture scene"
        scene_path = self.root / "review.unity"
        scene_path.write_bytes(scene_content)
        scene = {"path": scene_path.name, "sha256": sha256(scene_content).hexdigest()}
        artifacts = {name: self.artifact(b"game view") for name in self.plan["unity"]["shots"]}
        artifacts["scene"] = scene
        receipt = {"scene": scene, "export": exported["candidate"]["artifacts"]["export"],
                   "target": "target.test", "opened": True, "preview": artifacts["front"],
                   "open_instructions": "Open review scene", "unresolved": [], "controls": []}
        rejected = self.submit(self.begin("unity"), {"scene-receipt": self.artifact(receipt)}, artifacts=artifacts)
        self.assertIn("technical-playable-scene", rejected["failures"])
        self.repair(rejected)
        wrong = self.submit(self.begin("unity"), {"scene-receipt": self.artifact({
            **receipt, "export": scene, "controls": [{"name": "Walk", "verified": True}],
        })}, "r2", artifacts)
        self.assertIn("technical-playable-scene", wrong["failures"])
        self.repair(wrong, method="reopen-accepted-export")
        ready = self.submit(self.begin("unity"), {"scene-receipt": self.artifact({
            **receipt, "controls": [{"name": "Walk", "verified": True}],
        })}, "r3", artifacts)
        self.review(ready)
        self.approve(ready)
        delivery = self.submit(self.begin("delivery"), {"rollback": True, "repeat_import": True,
                              "conflict_detected": True, "local_edits_preserved": False})
        self.assertIn("technical-preserved-overrides", delivery["failures"])

    def unity_motion_fixture(self):
        self.init("unity", unity_motion=True)
        detail = self.through_detail()
        fingerprint = dict.fromkeys(stages.stage_checks.LOCK_SECTIONS, "0" * 64)
        texture = self.begin("texture")
        textured = {name: self.artifact(name.encode()) for name in ("blend", *self.plan["texture"]["shots"])}

        def lock(source):
            return self.artifact({"source": source, "status": "passed", "blender_build": "fixture",
                                  "fingerprints": fingerprint})

        texture = self.submit(texture, {"baseline-lock": lock(detail["candidate"]["artifacts"]["blend"]),
                                        "candidate-lock": lock(textured["blend"])}, artifacts=textured)
        self.review(texture)
        self.approve(texture)
        return self.control_import(self.begin("export"))

    def submit_unity_motion(self, exported, revision, *, slide=0.0, missing=False, samples=None):
        scope = self.plan["unity"]["requirements"]["unity-motion-review"]
        artifacts = {shot: self.artifact((shot + revision).encode()) for shot in self.plan["unity"]["shots"]}
        artifacts["scene"] = scene = self.artifact(("native scene " + revision).encode(), "unity")
        export = exported["candidate"]["artifacts"]["export"]
        receipt = self.artifact({"scene": scene, "export": export, "target": "target.test", "opened": True,
                                 "preview": artifacts["front"], "open_instructions": "Open and play",
                                 "unresolved": [], "controls": [], "animated": True})
        videos = {}
        for role, shot in scope["views"].items():
            row = {"shot": shot}
            for speed, stride in stages.stage_checks.MOTION_SAMPLE_STEP.items():
                key = f"{role}-{speed}"
                artifacts[key] = self.artifact((key + revision).encode(), "mp4")
                row[speed] = footage(scope, shot, artifacts[key], list(range(0, 9, stride)))
            videos[role] = row
        frames = samples if samples is not None else [
            {"tick": tick, "support": {"pad": {"limb": "left", "surface": "floor", "uv-m": [slide * tick, 0],
                                                "clearance-m": 0}}, "floor-clearance-m": 0}
            for tick in range(9)]
        artifacts["trace"] = trace = self.artifact({"kind": "unity-motion-trace", "scene": scene, "case": "walk",
                                                    "frames": frames[:-1] if missing else frames})
        capture = self.artifact({"kind": "unity-motion-capture", "scene": scene, "export": export,
                                 "target": "target.test", "play-mode": True,
                                 "checks": {"walk": {"trace": trace, "regions": dict.fromkeys(scope["regions"], "Observed")}},
                                 "clips": {"walk": {"action": "Walk on the floor", "fps": 30,
                                                    "initial": scope["rigs"]["walk"]["initial"], "views": videos}}})
        return self.submit(self.begin("unity"), {"scene-receipt": receipt, "unity-motion-capture": capture},
                           revision, artifacts), videos

    def test_unity_motion_requires_actual_ordered_contact_and_temporal_review(self):
        exported = self.unity_motion_fixture()
        missing, _ = self.submit_unity_motion(exported, "r1", missing=True)
        self.assertIn("technical-unity-motion-capture", missing["failures"])
        self.repair(missing, method="capture-source-samples")
        sliding, _ = self.submit_unity_motion(exported, "r2", slide=.001)
        self.assertEqual(sliding["motion_findings"], ["technical-unity-contact-walk/pad/3/slip"])
        self.assert_unity_motion_routes(sliding)
        ready, videos = self.submit_unity_motion(exported, "r3")
        with self.assertRaisesRegex(ValueError, "Playback review must cover"):
            self.review(ready)
        shots = {shot: {"result": "pass", "observation": "Observed live shape",
                        "artifact": ready["candidate"]["artifacts"][shot]} for shot in self.plan["unity"]["shots"]}
        playback = {"walk": {role: {speed: {"video": row[speed]["video"], "result": "pass", "full_playback": True,
                                             "loop_boundary_reviewed": True, "observation": "Reviewed consecutive movement",
                                             "aspects": dict.fromkeys(("surface", "trajectory", "contact"), "Observed")}
                                    for speed in stages.stage_checks.MOTION_SAMPLE_STEP} for role, row in videos.items()}}
        playback["walk"]["underside"]["slow"].update(result="fail", finding="tail-flick", region="tail", tick=5)
        report = self.artifact({"attempt": ready["id"], "candidate": ready["candidate_digest"], "reviewer": "critic",
                                "shots": shots, "playback": playback})
        held = self.call("review", stage="unity", attempt=ready["id"], review=report)["attempt"]
        self.assertEqual(held["motion_findings"], ["tail-flick"])
        with self.assertRaisesRegex(ValueError, "reviewed candidate"):
            self.approve(held)

    def assert_unity_motion_routes(self, attempt):
        initial = self.call("inspect")["state"]
        source = initial["stages"]
        selected = source["unity"]["current"]["candidate"]["artifacts"]["scene"]
        snapshots = {"unity": selected,
                     "blender": source["detail"]["current"]["candidate"]["artifacts"]["blend"],
                     "references": source["references"]["current"]["candidate"]["artifacts"]["color"]}
        path = self.root / stages.workshop.LOCAL / "stages/test-workflow.json"
        for expected, failed in (("detail", {"unity", "blender"}), ("references", {"unity", "references"}),
                                 ("unity", {"unity"})):
            diagnosis = {"kind": "unity-motion-diagnosis", "attempt": attempt["id"],
                         "candidate": attempt["candidate_digest"], "findings": attempt["motion_findings"],
                         "blender-stage": "detail"}
            for key, pin in snapshots.items():
                diagnosis[key] = {"artifact": pin, "result": "fail" if key in failed else "pass",
                                  "observation": "Compared at the same phase", "comparison": self.artifact(key.encode())}
            stages.workshop.atomic_record(path, initial)
            returned = self.repair(attempt, method="repair-floor-contact", evidence=self.artifact(diagnosis))
            self.assertEqual(returned["return-to"], expected)
            self.assertEqual(returned["steps"], [{"stage": expected, "status": "pending"}])

    def test_continuous_intervals_require_an_independent_midpoint(self):
        self.init("unity", unity_motion=True)
        plan = self.plan["unity"]
        scope = plan["requirements"]["unity-motion-review"]
        cases, ranges = scope["cases"], scope["ranges"]
        cases["trot"] = {**cases["walk"], "sequence": ["trot"]}
        cases["half"] = {**cases["walk"], "kind": "hold", "sequence": ["walk", "trot"]}
        scope["rigs"].update(trot=scope["rigs"]["walk"], half=scope["rigs"]["walk"])
        ranges.update(trot=ranges["walk"], half=ranges["walk"])
        interval = {"basis": "weight", "from": "walk", "to": "trot", "samples": {"0.25": "half"}}
        scope["blend-holds"] = {"walk-trot": interval}
        check = stages.stage_checks.unity_motion_scope
        self.assertFalse(check(scope, {}, plan["shots"]))
        interval["samples"] = {"0.5": "half"}
        self.assertTrue(check(scope, {"trot"}, plan["shots"]))
        ranges["half"] = {**ranges["walk"], "end": 1, "loop": False}
        self.assertFalse(check(scope, {"trot"}, plan["shots"]))
        ranges["half"] = ranges["walk"]
        interval["samples"]["0.75"] = "half"
        self.assertFalse(check(scope, {}, plan["shots"]))

    def test_held_blend_rejects_a_sweep_short_playback_and_phase_drift(self):
        span = {"start": 0, "end": 2, "fps": 30, "loop": True}
        rows = [{"tick": i, "value": .5, "phases": [i / 4, .2 + i / 4]} for i in range(9)]
        check = stages.stage_checks.settled_blend
        self.assertTrue(check({"basis": "weight", "samples": rows}, span, .5, "weight"))
        self.assertFalse(check({"basis": "control", "samples": rows}, span, .5, "weight"))
        for modified in (
            [{**row, "value": row["tick"] / 8} for row in rows],
            [{**row, "phases": [p / 2 for p in row["phases"]]} for row in rows],
            rows[:-1] + [{**rows[-1], "phases": [2.01, 2.25]}],
            [{**row, "phases": [0, .2]} for row in rows[:-1]] + rows[-1:],
            rows[1:],
        ):
            self.assertFalse(check({"basis": "weight", "samples": modified}, span, .5, "weight"))

    def test_held_blend_requires_contact_free_and_finite_evidence_to_match(self):
        checks = stages.stage_checks
        span = {"start": 0, "end": 2, "fps": 30, "loop": True}
        frames = [{"tick": tick, "floor-clearance-m": 0, "support": {}} for tick in range(9)]
        contact = {"no-plant-reason": "Airborne movement"}
        self.assertIsNone(checks.contact_failure(frames, span, contact))
        frames[4]["support"] = {"left": [0, 0]}
        self.assertEqual(checks.contact_failure(frames, span, contact)[1], "unexpected")
        frames[4].update({"support": {}, "floor-clearance-m": -.001})
        self.assertEqual(checks.contact_failure(frames, span, contact)[1], "penetration")
        self.assertIsNone(checks.contact_failure(frames, span, {**contact, "max-penetration-m": .001}))

        rows = [{"tick": i, "value": .5, "phases": [i / 4, None]} for i in range(9)]
        record = {"basis": "weight", "samples": rows}
        self.assertTrue(checks.settled_blend(record, span, .5, "weight", (True, False)))
        self.assertIsNone(checks.settled_blend(record, span, .5, "weight"))
        finite = {**span, "loop": False}
        self.assertIsNone(checks.settled_blend(record, finite, .5, "weight"))
        record["samples"] = [{**row, "phases": None} for row in rows]
        self.assertTrue(checks.settled_blend(record, finite, .5, "weight"))
        self.assertIsNone(checks.settled_blend(None, span, .5, "weight"))

    def test_scene_blend_inventory_must_match_all_planned_intervals(self):
        check = stages.stage_checks.matching_blend_scope
        walk_trot = {"basis": "weight", "from": "walk", "to": "trot"}
        trot_run = {"basis": "control", "from": "trot", "to": "run"}
        scope = {"blend-holds": {"walk-trot": {**walk_trot, "samples": {"0.5": "half"}}}}
        receipt = {"continuous-blends": {"walk-trot": walk_trot}}
        self.assertTrue(check(receipt, scope))
        self.assertTrue(check({"continuous-blends": {}}, {}))
        self.assertFalse(check({}, {}))
        self.assertFalse(check({"continuous-blends": True}, scope))
        receipt["continuous-blends"]["trot-run"] = trot_run
        self.assertFalse(check(receipt, scope))
        scope["blend-holds"]["trot-run"] = {**trot_run, "samples": {"0.5": "run-half"}}
        self.assertTrue(check(receipt, scope))
        receipt["continuous-blends"]["trot-run"] = {**trot_run, "basis": "weight"}
        self.assertFalse(check(receipt, scope))

    def test_reconcile_interrupted_producer_requires_matching_pin(self):
        self.init("references")
        attempt = self.begin("references")
        proof = self.artifact({"observation": "Original tool exited and scratch output was removed"})
        with self.assertRaisesRegex(ValueError, "Original producer"):
            self.call("reconcile", stage="references", attempt=attempt["id"], actor="other",
                      resolution={"method": "cleanup", "reason": "Tool exited", "evidence": proof})
        self.call("reconcile", stage="references", attempt=attempt["id"], actor="author",
                  resolution={"method": "cleanup", "reason": "Tool exited", "evidence": proof})
        self.assertNotEqual(self.begin("references")["id"], attempt["id"])


class StageApprovalHistory(unittest.TestCase):
    def setUp(self):
        import sys
        script = SCRIPT.parent / "3d-review/review.py"
        spec = importlib.util.spec_from_file_location("stage_review", script)
        self.review = importlib.util.module_from_spec(spec)
        with patch.object(sys, "path", [str(script.parent), *sys.path]):
            spec.loader.exec_module(self.review)
        self.candidate = {
            "asset_id": "courier", "revision": "r1", "stage": "G2",
            "target": {"id": "sandbox", "revision": "r1", "checkout_id": "local"},
            "reference_workflow": "orthographic-neutral",
            "components": {"workflow-artifacts": stages.digest("color")},
            "dependencies": {"orthographic-g1": stages.digest("matched views")},
            "stage_inputs": {"G1": ["workflow-artifacts", "orthographic-g1"],
                             "G2": ["workflow-artifacts", "orthographic-g1"]},
        }
        scope = self.review.require_scope(self.candidate)
        fingerprint = self.review.stage_fingerprints(self.candidate, scope, self.review.input_fingerprints(self.candidate))
        self.row = {"asset_id": "courier", "stage": "G1", "status": "accepted", "scope_digest": scope,
                    "stage_fingerprint": fingerprint["G1"], "workflow_artifacts": stages.digest("color"),
                    "packet_digest": stages.digest("approved color packet")}
        self.candidate["components"]["workflow-artifacts"] = stages.digest("clay")

    def route(self, *rows):
        doc = {"operation": "clay-reference", "candidate": self.candidate}
        return self.review.transition(None, doc, {"previous": list(rows)}, False)["status"]

    def test_artifacts_belong_to_the_approved_stage(self):
        before = stages.digest(self.candidate)
        self.assertEqual(self.route(self.row), "eligible")
        self.assertEqual(stages.digest(self.candidate), before)
        self.assertEqual(self.route(), "blocked")
        self.assertEqual(self.route(self.row, self.row), "blocked")
        for key in ("asset_id", "stage", "scope_digest", "stage_fingerprint", "workflow_artifacts"):
            with self.subTest(key=key):
                self.assertEqual(self.route({**self.row, key: stages.digest("changed")}), "blocked")
        self.candidate["dependencies"]["orthographic-g1"] = stages.digest("revised views")
        self.assertEqual(self.route(self.row), "blocked")

    def test_predecessor_substitution_requires_a_bound_current_stage(self):
        self.candidate["stage_inputs"].pop("G2")
        self.assertEqual(self.route(self.row), "blocked")
        self.candidate["stage"] = "G6"
        self.candidate["stage_inputs"]["G6"] = ["workflow-artifacts"]
        self.assertEqual(self.route(self.row), "blocked")

    def test_history_cannot_move_stage_artifacts_to_dependencies(self):
        self.candidate["stage"] = "G6"
        self.candidate["components"].pop("workflow-artifacts")
        self.candidate["dependencies"]["workflow-artifacts"] = self.row.pop("workflow_artifacts")
        self.assertEqual(self.route(self.row), "blocked")

    def test_history_cannot_replace_current_artifacts(self):
        self.candidate["stage"] = "G1"
        self.assertEqual(self.route(self.row), "blocked")
        self.candidate["components"]["workflow-artifacts"] = stages.digest("color")
        self.assertEqual(self.route(self.row), "eligible")
        self.row.pop("workflow_artifacts")
        self.assertEqual(self.route(self.row), "eligible")
        self.candidate["target"]["checkout_id"] = "another"
        self.assertEqual(self.route(self.row), "blocked")


if __name__ == "__main__":
    unittest.main()
