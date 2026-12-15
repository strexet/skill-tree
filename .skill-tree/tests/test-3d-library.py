"""Run the ArtWorkshop library through its portable command line."""

from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unicodedata
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "common/scripts/3d-library/library.py"
WORKSHOP = Path(__file__).resolve().parents[1] / "common/scripts/3d-workshop.py"


class LibrarySearch(unittest.TestCase):
    def test_empty_capability_recommends_creation(self):
        with tempfile.TemporaryDirectory(prefix="art-workshop-library-") as directory:
            root = Path(directory)
            (root / "library.json").write_text(json.dumps({"schema": 1, "aliases": {}, "sources": [], "entries": []}))
            query = {"schema": 1, "library": "library.json", "query": {
                "profile": "profile.pc@r001", "kind": "prop", "capabilities": ["wall-light"], "rights": ["game_use"]}}
            (root / "input.json").write_text(json.dumps(query))
            result = subprocess.run([sys.executable, "-B", str(SCRIPT), "--root", str(root), "search", "--input",
                                     "input.json", "--fixture"], check=False, text=True, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            decision = json.loads(result.stdout)
            self.assertEqual(decision["action"], "create")
            self.assertEqual(decision["candidates"], [])


PROFILE = "profile.pc@r001"
MOBILE = "profile.mobile@r001"


def canonical_digest(record):
    payload = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(payload.encode("utf-8")).hexdigest()


def ref(record):
    return f"{record['id']}@{record['revision']}"


class LibraryFixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="skill-tree-3d-library-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.catalog = {"schema": 1, "aliases": {}, "sources": [], "entries": []}
        self.entry_digests = {}

    def write(self, relative, payload):
        if isinstance(payload, dict):
            payload = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        file = self.root / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(payload)
        return {"path": relative, "sha256": sha256(payload).hexdigest()}

    def run_library(self, action, document, *, fixture=True, expected=0):
        input_pin = self.write("input.json", {"schema": 1, **document})
        command = [sys.executable, "-B", str(SCRIPT), "--root", str(self.root),
                   action, "--input", input_pin["path"]]
        if fixture:
            command.append("--fixture")
        process = subprocess.run(command, text=True, capture_output=True, timeout=15, check=False)
        self.assertIn(process.returncode, (expected,) if isinstance(expected, int) else expected,
                      process.stdout + process.stderr)
        self.assertEqual(sha256((self.root / input_pin["path"]).read_bytes()).hexdigest(), input_pin["sha256"])
        if process.returncode == 2:
            self.assertIn("ArtWorkshop library:", process.stderr)
            self.assertEqual(process.stdout, "")
            return process.stderr
        self.assertEqual(process.stderr, "")
        return json.loads(process.stdout)

    def source(self, name, *, revision="r001", tier="starter", restrictions=None, terms_known=True):
        prefix = f"sources/{name}/{revision}"
        source = {
            "id": name, "revision": revision, "edition": "2026.1", "tier": tier,
            "terms": self.write(f"{prefix}/terms.txt", f"Synthetic terms for {name} {tier}".encode()) if terms_known else None,
            "files": [self.write(f"{prefix}/inventory.txt", f"Inventoried {name} {tier}".encode())],
            "permissions": {
                "game_use": {"status": "allowed", "conditions": ["credit fixture author"]},
                "modify": {"status": "allowed", "conditions": []},
                "team_transfer": {"status": "allowed", "conditions": []},
                "raw_distribution": {"status": "allowed", "conditions": []},
            },
        }
        for permission, status in (restrictions or {}).items():
            source["permissions"][permission] = {"status": status, "conditions": []}
        self.review_source(source)
        self.catalog["sources"].append(source)
        return source

    def review_source(self, source):
        recorded_source = {key: value for key, value in source.items() if key != "rights_evidence"}
        source["rights_evidence"] = self.write(f"sources/{source['id']}/{source['revision']}/rights.json", {
            "schema": 1, "source": ref(source), "source_digest": canonical_digest(recorded_source), "origin": "fixture",
        }) if source["terms"] is not None else None

    def entry(self, name, source, *, kind="prop", capabilities=("wall-light",), dependencies=(),
              technical="pass", resource=None, workshop_digest=None, content=None, **extra):
        entry = {
            "id": name, "revision": "r001", "resource_id": resource or name,
            "kind": kind, "source": ref(source), "status": "accepted",
            "artifacts": [self.write(f"inventory/{name}.txt", content or f"Measured fixture {name}".encode())],
            "capabilities": list(capabilities), "dependencies": list(dependencies), **extra,
        }
        projection = {key: entry[key] for key in (
            "id", "revision", "resource_id", "kind", "source", "artifacts", "dependencies",
            "capabilities", "morphology", "rig", "input_classes", "workshop_ref",
        ) if key in entry}
        scope = {
            "entry": projection,
            "dependencies": {key: self.entry_digests[key] for key in dependencies},
        }
        if workshop_digest is not None:
            scope["workshop_digest"] = workshop_digest
        entry_digest = canonical_digest(scope)
        self.entry_digests[ref(entry)] = entry_digest
        source["files"].extend(deepcopy(entry["artifacts"]))
        self.review_source(source)
        entry["validations"] = []
        if technical is not None:
            evidence = self.write(f"evidence/{name}.json", {
                "schema": 1, "entry": ref(entry), "entry_digest": entry_digest,
                "profile": PROFILE, "status": technical, "origin": "fixture",
            })
            entry["validations"].append({
                "profile": PROFILE, "status": technical, "evidence": evidence, "origin": "fixture",
            })
        self.catalog["entries"].append(entry)
        return entry

    @staticmethod
    def query(*capabilities, kind="prop", profile=PROFILE, **extra):
        return {"kind": kind, "profile": profile, "capabilities": list(capabilities),
                "rights": ["game_use"], **extra}

    def search(self, query, **options):
        library = self.write("library.json", self.catalog)
        return self.run_library("search", {"library": library["path"], "query": query}, **options)

    def coverage(self, scenarios):
        library = self.write("library.json", self.catalog)
        return self.run_library("coverage", {"library": library["path"], "scenarios": scenarios})


class InventoryBehavior(LibraryFixture):
    def test_scoped_ranking_prefers_eligible_measured_matches_and_stable_ties(self):
        allowed = self.source("source.local")
        denied = self.source("source.no-game", restrictions={"game_use": "denied"})
        self.catalog["aliases"]["Lumière"] = "wall-light"
        common = {"tags": ["stylized"], "morphology": "wall-bracket", "rig": "static"}
        self.entry("prop.z-cheap", allowed, cost_seconds={PROFILE: 4}, **common)
        self.entry("prop.expensive", allowed, cost_seconds={PROFILE: 12}, **common)
        self.entry("prop.a-cheap", allowed, cost_seconds={PROFILE: 4}, **common)
        self.entry("prop.denied", denied, cost_seconds={PROFILE: 0}, **common)
        self.entry("prop.cost-other-profile", allowed, cost_seconds={MOBILE: 0}, **common)
        self.entry("prop.untagged", allowed, cost_seconds={PROFILE: 0}, **{**common, "tags": []})
        self.entry("prop.wrong-morphology", allowed, cost_seconds={PROFILE: 0},
                   **{**common, "morphology": "ceiling-mount"})
        self.entry("prop.wrong-rig", allowed, cost_seconds={PROFILE: 0}, **{**common, "rig": "generic"})
        query = self.query(unicodedata.normalize("NFD", "LUMIÈRE"), preferences=["stylized"],
                           morphology="wall-bracket", rig="static", limit=3)
        selected = self.search(query)
        self.assertEqual(selected["action"], "use")
        self.assertEqual([item["ref"] for item in selected["candidates"]],
                         ["prop.a-cheap@r001", "prop.z-cheap@r001", "prop.expensive@r001"])
        self.assertEqual([item["action"] for item in selected["candidates"]], ["use"] * 3)
        self.assertEqual(selected["candidates"][0]["technical"]["profile"], PROFILE)
        self.assertIn("credit fixture author", selected["candidates"][0]["rights"]["conditions"])
        self.assertEqual(selected["candidates"][0]["provenance"]["source"], ref(allowed))
        self.catalog["entries"].reverse()
        self.assertEqual(self.search(query), selected)

        wrong_target = self.search({**query, "profile": MOBILE})
        self.assertEqual(wrong_target["action"], "search")
        self.assertTrue(wrong_target["candidates"])
        self.assertTrue(all(item["action"] != "use" for item in wrong_target["candidates"]))
        actual = self.search(query, fixture=False)
        self.assertEqual(actual["action"], "search")
        self.assertTrue(all(item["action"] != "use" for item in actual["candidates"]))

    def test_adaptation_requires_compatible_base_and_modification_rights(self):
        allowed = self.source("source.adapt")
        denied = self.source("source.locked", restrictions={"modify": "denied"})
        conversion = {"capabilities": ["hanging-chain"], "checks": ["check.mount", "check.swivel"], "effort": 2}
        self.entry("prop.adaptable", allowed, adaptation=conversion, morphology="wall-bracket")
        self.entry("prop.locked", denied, adaptation={**conversion, "effort": 0}, morphology="wall-bracket")
        query = self.query("wall-light", "hanging-chain", morphology="wall-bracket")
        selected = self.search(query)
        self.assertEqual(selected["action"], "adapt")
        best = selected["candidates"][0]
        self.assertEqual((best["ref"], best["action"]), ("prop.adaptable@r001", "adapt"))
        self.assertEqual(set(best["required_checks"]), {"check.mount", "check.swivel"})
        self.assertNotIn("prop.locked@r001", {item["ref"] for item in selected["candidates"]
                                            if item["action"] == "adapt"})
        self.catalog["entries"].remove(self.catalog["entries"][0])
        self.assertNotEqual(self.search(query)["action"], "adapt")

    def test_exact_rights_are_independent_and_close_over_transitive_dependencies(self):
        starter = self.source("source.light", restrictions={"raw_distribution": "denied"})
        full = self.source("source.light", revision="r002", tier="full")
        unknown = self.source("source.unknown", terms_known=False)
        leaf = self.entry("material.leaf", starter, kind="material", capabilities=("metal",))
        middle = self.entry("material.coated", full, kind="material", capabilities=("coated-metal",),
                            dependencies=(ref(leaf),))
        self.entry("prop.light", full, dependencies=(ref(middle),))
        self.entry("prop.failed", full, capabilities=("failed-mount",), technical="fail")
        self.entry("prop.unknown", unknown, capabilities=("unknown-terms",))
        self.entry("prop.full", full, capabilities=("full-edition",))
        self.assertEqual(self.search(self.query("wall-light"))["action"], "use")
        raw = self.search(self.query("wall-light", rights=["game_use", "raw_distribution", "team_transfer"]))
        self.assertNotEqual(raw["action"], "use")
        raw_rights = raw["candidates"][0]["rights"]
        self.assertEqual(raw_rights["status"], "denied")
        self.assertEqual({key: row["status"] for key, row in raw_rights["permissions"].items()},
                         {"game_use": "allowed", "raw_distribution": "denied", "team_transfer": "allowed"})
        self.assertEqual(raw_rights["permissions"]["raw_distribution"]["blockers"],
                         [{"ref": ref(leaf), "source": ref(starter), "status": "denied"}])
        self.assertEqual(raw["candidates"][0]["technical"]["status"], "pass")
        self.assertEqual(self.search(self.query("full-edition", rights=["raw_distribution"]))["action"], "use")

        technical_failure = self.search(self.query("failed-mount"))
        failed = technical_failure["candidates"][0]
        self.assertNotEqual(technical_failure["action"], "use")
        self.assertEqual(failed["rights"]["status"], "allowed")
        self.assertEqual(failed["technical"]["status"], "fail")
        no_terms = self.search(self.query("unknown-terms", rights=["raw_distribution"]))
        self.assertEqual(no_terms["candidates"][0]["rights"]["status"], "unknown")
        self.assertNotEqual(no_terms["action"], "use")
        self.write(full["terms"]["path"], b"Altered terms after review")
        stale = self.search(self.query("full-edition", rights=["raw_distribution"]))
        self.assertEqual(stale["candidates"][0]["rights"]["status"], "unknown")
        self.assertNotEqual(stale["action"], "use")

    def test_workshop_dependency_must_appear_in_exact_portable_rights_closure(self):
        workshop_fixture = Path(__file__).parent / "fixtures/3d-library/workshop.json"
        self.write("contracts/workshop.json", workshop_fixture.read_bytes())
        spec = importlib.util.spec_from_file_location("workshop_for_library_fixture", WORKSHOP)
        workshop = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(workshop)
        canonical = workshop.Catalog(self.root)
        source = self.source("source.model")
        restricted = self.source("source.recipe", restrictions={"raw_distribution": "denied"})
        canonical_recipe = "recipe.r17@r001"
        recipe = self.entry("recipe.portable-r17", restricted, kind="recipe", capabilities=("export",),
                            workshop_ref=canonical_recipe,
                            workshop_digest=canonical_digest({canonical_recipe: canonical.recipes[canonical_recipe]}))
        asset_pin = "prop.metric-wedge@r001"
        asset_digest = canonical_digest({"asset": canonical.assets[asset_pin], "resolved": canonical.resolve(asset_pin)})
        omitted = self.entry("prop.omitted", source, capabilities=("omitted-closure",), workshop_ref=asset_pin,
                             workshop_digest=asset_digest)
        linked = self.entry("prop.linked", source, capabilities=("linked-closure",), workshop_ref=asset_pin,
                            workshop_digest=asset_digest, dependencies=(ref(recipe),))
        missing = self.search(self.query("omitted-closure", rights=["raw_distribution"]))
        self.assertEqual(missing["action"], "search")
        self.assertEqual(missing["candidates"][0]["technical"]["status"], "pass")
        self.assertEqual(missing["candidates"][0]["rights"]["status"], "unknown")
        self.assertIn({"ref": ref(omitted), "workshop_ref": canonical_recipe, "status": "unknown",
                       "reason": "missing-workshop-dependency"},
                      missing["candidates"][0]["rights"]["permissions"]["raw_distribution"]["blockers"])
        result = self.search(self.query("linked-closure", rights=["raw_distribution"]))
        self.assertEqual(result["action"], "search")
        self.assertEqual(result["candidates"][0]["technical"]["status"], "pass")
        self.assertEqual(result["candidates"][0]["rights"]["status"], "denied")
        self.assertIn({"ref": ref(recipe), "source": ref(restricted), "status": "denied"},
                      result["candidates"][0]["rights"]["permissions"]["raw_distribution"]["blockers"])
        allowed = self.search(self.query("linked-closure"))
        self.assertEqual((allowed["action"], allowed["candidates"][0]["ref"]), ("use", ref(linked)))

    def test_invalid_paths_revisions_cycles_and_normalized_alias_collisions_are_refused(self):
        source = self.source("source.local")
        first = self.entry("prop.first", source)
        second = self.entry("prop.second", source, dependencies=(ref(first),))
        query = self.query("wall-light")
        original = deepcopy(self.catalog)
        invalid = (
            ("missing revision", lambda: first["dependencies"].append("prop.second@r099")),
            ("dependency cycle", lambda: first["dependencies"].append(ref(second))),
            ("relative traversal", lambda: first["artifacts"][0].update(path="../outside.txt")),
            ("case alias", lambda: first["artifacts"][0].update(path="inventory/PROP.FIRST.txt")),
            ("Unicode alias", lambda: self.catalog["aliases"].update({"Café": "wall-light", "Cafe\u0301": "other"})),
        )
        for case, mutate in invalid:
            with self.subTest(case=case):
                self.catalog = deepcopy(original)
                first, second = self.catalog["entries"]
                mutate()
                self.search(query, expected=2)

    def test_coverage_counts_resource_identity_and_reports_actual_gaps(self):
        source = self.source("source.medium")
        for number in range(72):
            self.entry(f"prop.medium-{number:03d}", source, capabilities=("wall-light",),
                       cost_seconds={PROFILE: number})
        self.entry("motion.step-fbx", source, kind="motion", capabilities=("step",), resource="motion.step")
        self.entry("motion.step-mirrored", source, kind="motion", capabilities=("step",), resource="motion.step")
        self.entry("material.iron", source, kind="material", capabilities=("dark-metal",))
        self.entry("environment.corridor", source, kind="environment", capabilities=("neutral-stage",))
        self.entry("recipe.normalize", source, kind="recipe", capabilities=("normalize",))
        scenarios = [
            {"id": "wall", "query": self.query("wall-light", limit=3)},
            {"id": "step", "query": self.query("step", kind="motion")},
            {"id": "mobile-step", "query": self.query("step", kind="motion", profile=MOBILE)},
            {"id": "iron", "query": self.query("dark-metal", kind="material")},
            {"id": "corridor", "query": self.query("neutral-stage", kind="environment")},
            {"id": "cookbook", "query": self.query("normalize", kind="recipe")},
            {"id": "rope", "query": self.query("rope-climb", kind="motion")},
        ]
        report = self.coverage(scenarios)
        self.assertEqual(self.coverage(scenarios), report)
        rows = {row["id"]: row for row in report["scenarios"]}
        self.assertEqual(set(rows), {scenario["id"] for scenario in scenarios})
        self.assertEqual([item["ref"] for item in rows["wall"]["candidates"]],
                         [f"prop.medium-{number:03d}@r001" for number in range(3)])
        self.assertEqual(rows["step"]["state"], "covered")
        self.assertEqual({item["resource_id"] for item in rows["step"]["candidates"]}, {"motion.step"})
        self.assertEqual(self.coverage([scenarios[1]])["unique_resource_count"], 1)
        self.assertEqual(report["unique_resource_count"], 76)
        self.assertEqual((rows["mobile-step"]["state"], rows["mobile-step"]["action"]), ("gap", "search"))
        self.assertEqual((rows["rope"]["state"], rows["rope"]["action"]), ("gap", "create"))
        self.assertEqual(rows["rope"]["candidates"], [])
        self.assertTrue(all(rows[name]["state"] == "covered" for name in ("wall", "iron", "corridor", "cookbook")))

    def test_fixture_rights_never_supply_live_evidence(self):
        source = self.source("source.local")
        self.entry("prop.lantern", source)
        query = self.query("wall-light")
        result = self.search(query, fixture=False)
        self.assertEqual(result["action"], "search")
        self.assertEqual(result["candidates"][0]["rights"]["status"], "unknown")
        self.assertEqual(result["candidates"][0]["technical"]["status"], "not_run")
        coverage = self.run_library("coverage", {
            "library": "library.json", "scenarios": [{"id": "live", "query": query}],
        }, fixture=False)
        self.assertEqual(coverage["scenarios"][0]["state"], "gap")
        self.assertEqual(coverage["unique_resource_count"], 0)


if __name__ == "__main__":
    unittest.main()
