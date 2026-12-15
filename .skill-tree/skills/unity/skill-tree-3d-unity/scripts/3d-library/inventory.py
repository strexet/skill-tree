"""Validate and search a revisioned ArtWorkshop asset and recipe inventory."""

from math import isfinite
from unicodedata import normalize

from contracts import artifact, identity, pin, read_artifact, require, text, workshop


KINDS = {"base", "rig", "motion", "prop", "vegetation", "material", "shader", "vfx", "environment", "recipe"}
PERMISSIONS = {"game_use", "modify", "team_transfer", "raw_distribution"}
RIGHTS = {"allowed", "denied", "unknown"}
STATUSES = {"discovered", "quarantined", "candidate", "accepted", "rejected"}
CHECK_STATUSES = {"pass", "fail", "blocked", "not_run"}
ORIGINS = {"fixture", "actual"}
ENTRY_SCOPE_FIELDS = (
    "id", "revision", "resource_id", "kind", "source", "artifacts", "dependencies",
    "capabilities", "morphology", "rig", "input_classes", "workshop_ref",
)
ENTRY_REQUIRED = {
    "id", "revision", "resource_id", "kind", "source", "artifacts", "dependencies",
    "capabilities", "status", "validations",
}
ENTRY_OPTIONAL = {"morphology", "rig", "input_classes", "tags", "adaptation", "cost_seconds", "thumbnail", "workshop_ref"}
ACTION_ORDER = {"use": 0, "adapt": 1, "search": 2}


def fields(value, required, label, optional=()):
    require(isinstance(value, dict) and required <= value.keys() <= required | set(optional),
            f"Invalid {label} fields")
    return value


def enum(value, choices, label):
    require(isinstance(value, str) and value in choices, f"Invalid {label}")
    return value


def number(value, label):
    numeric = type(value) is int or (type(value) is float and isfinite(value))
    require(numeric and value >= 0, f"Invalid {label}")
    return value


def objects(value, label):
    require(isinstance(value, list) and all(isinstance(row, dict) for row in value), f"Invalid {label} records")
    return value


def names(value, label):
    return [identity(item, label) for item in workshop.text_list(value, label)]


def token(value):
    return normalize("NFC", text(value, "capability query").casefold())


def source_digest(source):
    return workshop.digest({key: value for key, value in source.items() if key != "rights_evidence"})


def entry_digest(entry, dependencies, workshop_digest=None):
    """Bind structural and source identities separately from mutable ranking metadata."""
    scope = {"entry": {key: entry[key] for key in ENTRY_SCOPE_FIELDS if key in entry}, "dependencies": dependencies}
    if workshop_digest is not None:
        scope["workshop_digest"] = workshop_digest
    return workshop.digest(scope)


class Inventory:
    def __init__(self, root, document, fixture=False):
        fields(document, {"schema", "aliases", "sources", "entries"}, "catalog")
        require(type(document["schema"]) is int and document["schema"] == 1, "Unsupported catalog schema")
        self.root = root
        self.fixture = fixture
        self.origin = "fixture" if fixture else "actual"
        self.paths = {}
        self.sources = workshop.index_records(document["sources"], "source edition")
        self.entries = workshop.index_records(document["entries"], "library entry")
        require(self.sources.keys().isdisjoint(self.entries), "Conflicting source and library entry identity")
        self.aliases = self._aliases(document["aliases"])
        for key, source in self.sources.items():
            self._source(source, key)
        for key, entry in self.entries.items():
            self._entry(entry, key)

        self.workshop_catalog = workshop.Catalog(root) if any("workshop_ref" in row for row in self.entries.values()) else None
        self.scopes = {}
        self.closures = {}
        self.missing_workshop_dependencies = {}
        active = set()
        for key in self.entries:
            self._resolve(key, active)

    @staticmethod
    def _aliases(value):
        require(isinstance(value, dict), "Aliases require an object")
        aliases = {}
        for name, target in value.items():
            alias = token(name)
            target = identity(target, "alias capability")
            require(alias not in aliases, f"Ambiguous capability alias: {name}")
            aliases[alias] = target
        require(all(aliases.get(target, target) == target for target in aliases.values()),
                "Capability aliases cannot redirect another canonical capability")
        return aliases

    def _artifact_ref(self, value, label, nullable=False):
        if nullable and value is None:
            return
        fields(value, {"path", "sha256"}, label)
        parts = workshop.path_parts(value["path"])
        require(workshop.matches(workshop.SHA, value["sha256"]), f"Invalid {label} SHA-256")
        workshop.rooted(self.root, value["path"])
        canonical = workshop.path_key(parts)
        for length in range(1, len(parts) + 1):
            spelling = parts[:length]
            previous = self.paths.setdefault(canonical[:length], spelling)
            require(previous == spelling, f"Ambiguous catalog path spelling: {value['path']}")

    def _artifacts(self, value, label):
        rows = objects(value, label)
        for row in rows:
            self._artifact_ref(row, label)
        workshop.portable_paths([row["path"] for row in rows], label)

    def _source(self, row, key):
        fields(row, {"id", "revision", "edition", "tier", "terms", "files", "permissions"},
               "source edition", {"rights_evidence"})
        text(row["edition"], "source edition")
        identity(row["tier"], "source tier")
        self._artifact_ref(row["terms"], f"{key} terms", nullable=True)
        self._artifact_ref(row.get("rights_evidence"), f"{key} rights evidence", nullable=True)
        self._artifacts(row["files"], f"{key} source files")
        require(isinstance(row["permissions"], dict) and row["permissions"].keys() <= PERMISSIONS,
                f"Invalid permissions for {key}")
        for permission in row["permissions"].values():
            fields(permission, {"status", "conditions"}, "permission")
            enum(permission["status"], RIGHTS, "permission status")
            workshop.text_list(permission["conditions"], "permission conditions")

    def _entry(self, row, key):
        fields(row, ENTRY_REQUIRED, "library entry", ENTRY_OPTIONAL)
        kind = enum(row["kind"], KINDS, "entry kind")
        identity(row["resource_id"], "resource")
        pin(row["source"], "source edition")
        require(row["source"] in self.sources, f"Unknown source edition: {row['source']}")
        self._artifacts(row["artifacts"], f"{key} artifacts")
        require(row["artifacts"], f"{key} requires an artifact inventory")
        for dependency in workshop.text_list(row["dependencies"], "dependencies"):
            pin(dependency, "dependency")
            require(dependency in self.entries, f"Unknown dependency revision: {dependency}")
        capabilities = names(row["capabilities"], "entry capabilities")
        require(capabilities, f"{key} requires at least one capability")
        require(all(self.aliases.get(name, name) == name for name in capabilities),
                f"Entry capabilities must use canonical identities: {key}")
        enum(row["status"], STATUSES, "entry status")
        for name in ("morphology", "rig"):
            if name in row:
                identity(row[name], name)
        if "input_classes" in row:
            require(kind == "recipe" and names(row["input_classes"], "recipe input classes"),
                    "Input classes apply to recipe entries and require at least one exact class")
        names(row.get("tags", []), "entry tags")
        if "adaptation" in row:
            adaptation = fields(row["adaptation"], {"capabilities", "checks", "effort"}, "adaptation")
            extended = names(adaptation["capabilities"], "adaptation capabilities")
            require(extended and all(self.aliases.get(name, name) == name for name in extended),
                    "Adaptation requires canonical capabilities")
            require(names(adaptation["checks"], "adaptation checks"), "Adaptation requires outstanding checks")
            number(adaptation["effort"], "adaptation effort")
        if "thumbnail" in row:
            self._artifact_ref(row["thumbnail"], f"{key} thumbnail")
        if "workshop_ref" in row:
            pin(row["workshop_ref"], f"workshop {kind}")
        costs = row.get("cost_seconds", {})
        require(isinstance(costs, dict), "Observed costs require an exact profile map")
        for profile, cost in costs.items():
            pin(profile, "cost profile")
            number(cost, "observed cost seconds")
        scopes = set()
        for validation in objects(row["validations"], "technical validation"):
            fields(validation, {"profile", "status", "evidence", "origin"}, "technical validation")
            profile = pin(validation["profile"], "validation profile")
            origin = enum(validation["origin"], ORIGINS, "validation origin")
            status = enum(validation["status"], CHECK_STATUSES, "technical status")
            require((profile, origin) not in scopes, f"Duplicate technical validation scope: {key}/{profile}/{origin}")
            scopes.add((profile, origin))
            self._artifact_ref(validation["evidence"], f"{key} technical evidence", nullable=status == "not_run")

    def _workshop_binding(self, row):
        if "workshop_ref" not in row:
            return None, set()
        ref = row["workshop_ref"]
        catalog = self.workshop_catalog
        if row["kind"] == "environment":
            environment = workshop.record_for(catalog.environments, ref, "workshop environment")
            binding = {"environment": environment, "target": catalog.targets[environment["target"]]}
            return workshop.digest(binding), set()
        if row["kind"] == "recipe":
            workshop.record_for(catalog.recipes, ref, "workshop recipe")
            closure = {key: catalog.dependencies[key] for key in catalog.closure([ref])}
            return workshop.digest(closure), set(closure) - {ref}
        asset = workshop.record_for(catalog.assets, ref, "workshop asset")
        resolved = catalog.resolve(ref)
        return workshop.digest({"asset": asset, "resolved": resolved}), set(resolved["dependencies"])

    def _resolve(self, key, active):
        require(key not in active, f"Library dependency cycle at {key}")
        if key in self.scopes:
            return
        active.add(key)
        row = self.entries[key]
        closure = {key}
        dependencies = {}
        for dependency in row["dependencies"]:
            self._resolve(dependency, active)
            dependencies[dependency] = self.scopes[dependency]
            closure.update(self.closures[dependency])
        active.remove(key)
        workshop_digest, workshop_dependencies = self._workshop_binding(row)
        represented = {self.entries[item].get("workshop_ref") for item in closure - {key}}
        self.missing_workshop_dependencies[key] = sorted(workshop_dependencies - represented)
        self.scopes[key] = entry_digest(row, dependencies, workshop_digest)
        self.closures[key] = sorted(closure)

    def _artifact_current(self, reference, label):
        if reference is None:
            return False
        try:
            artifact(self.root, reference, label)
        except (OSError, ValueError):
            return False
        return True

    def _receipt(self, reference, expected, label):
        if reference is None:
            return False
        try:
            receipt = read_artifact(self.root, reference, label)
        except (OSError, ValueError):
            return False
        return all(receipt.get(key) == value for key, value in expected.items())

    def _source_state(self, key, row):
        source = self.sources[row["source"]]
        files = {item["path"]: item["sha256"] for item in source["files"]}
        membership = all(files.get(item["path"]) == item["sha256"] for item in row["artifacts"])
        current = all(self._artifact_current(item, f"{key} inventory") for item in row["artifacts"])
        if not membership or not current:
            return "incomplete"
        if not self._artifact_current(source["terms"], f"{key} terms"):
            return "incomplete"
        binding = {"source": row["source"], "origin": self.origin, "source_digest": source_digest(source)}
        if not self._receipt(source.get("rights_evidence"), binding, "rights review"):
            return "incomplete"
        return "workshop-pinned" if "workshop_ref" in row else "reviewed"

    def _rights(self, key, permissions):
        result = {}
        provenance = {item: self._source_state(item, self.entries[item]) for item in self.closures[key]}
        conditions = set()
        for action in sorted(permissions):
            reasons = [{"ref": ref, "workshop_ref": dependency, "status": "unknown",
                        "reason": "missing-workshop-dependency"} for ref in provenance
                       for dependency in self.missing_workshop_dependencies[ref]]
            status = "unknown" if reasons else "allowed"
            for ref, state in provenance.items():
                row = self.entries[ref]
                source = self.sources[row["source"]]
                permission = source["permissions"].get(action)
                if state == "incomplete" or permission is None:
                    outcome = "unknown"
                else:
                    outcome = permission["status"]
                    if outcome == "allowed":
                        conditions.update(permission["conditions"])
                if outcome != "allowed":
                    reasons.append({"ref": ref, "source": row["source"], "status": outcome})
                if outcome == "denied" or (outcome == "unknown" and status == "allowed"):
                    status = outcome
            result[action] = {"status": status, "blockers": reasons}
        statuses = {row["status"] for row in result.values()}
        status = "denied" if "denied" in statuses else "unknown" if "unknown" in statuses else "allowed"
        return {"status": status, "permissions": result, "conditions": sorted(conditions)}, provenance[key]

    def _technical(self, key, profile):
        row = self.entries[key]
        validation = next((item for item in row["validations"] if
                           item["profile"] == profile and item["origin"] == self.origin), None)
        if validation is None or validation["status"] == "not_run":
            return {"status": "not_run", "profile": profile}
        binding = {"entry": key, "profile": profile, "status": validation["status"],
                   "entry_digest": self.scopes[key], "origin": self.origin}
        if not self._receipt(validation["evidence"], binding, "technical validation"):
            return {"status": "not_run", "profile": profile, "reason": "stale-evidence"}
        if not all(self._artifact_current(item, f"{ref} inventory") for ref in self.closures[key]
                   for item in self.entries[ref]["artifacts"]):
            return {"status": "blocked", "profile": profile, "reason": "stale-artifact"}
        return {"status": validation["status"], "profile": profile, "evidence": validation["evidence"]}

    def _query(self, value):
        required = {"profile", "kind", "capabilities", "rights"}
        optional = {"morphology", "rig", "input_class", "preferences", "limit"}
        query = fields(value, required, "search query", optional).copy()
        query["profile"] = pin(query["profile"], "query profile")
        query["kind"] = enum(query["kind"], KINDS, "query kind")
        tokens = workshop.text_list(query["capabilities"], "query capabilities")
        query["capabilities"] = {identity(self.aliases.get(token(name), token(name)), "query capability") for name in tokens}
        require(query["capabilities"], "Search requires at least one capability")
        requested = workshop.text_list(query["rights"], "query rights")
        require(requested and set(requested) <= PERMISSIONS, "Search requires explicit known rights")
        query["rights"] = set(requested)
        for name in ("morphology", "rig"):
            if name in query:
                identity(query[name], name)
        if "input_class" in query:
            require(query["kind"] == "recipe", "Input class applies to recipe queries")
            identity(query["input_class"], "query input class")
        query["preferences"] = set(names(query.get("preferences", []), "query preferences"))
        query["limit"] = query.get("limit", 5)
        require(type(query["limit"]) is int and 1 <= query["limit"] <= 5, "Candidate limit must be 1 through 5")
        return query

    @staticmethod
    def _shape_match(row, query):
        return all(name not in query or query[name] == row.get(name) for name in ("morphology", "rig"))

    def _candidate(self, key, row, query):
        if row["kind"] != query["kind"] or not self._shape_match(row, query):
            return None
        profile = query["profile"]
        capabilities = set(row["capabilities"])
        adaptation = row.get("adaptation")
        required = query["capabilities"]
        direct = required <= capabilities
        adaptable = adaptation is not None and required <= capabilities | set(adaptation["capabilities"])
        if not direct and not adaptable and required.isdisjoint(capabilities):
            return None
        rights, provenance = self._rights(key, query["rights"])
        technical = self._technical(key, profile)
        matching_input = "input_class" not in query or query["input_class"] in row.get("input_classes", [])
        accepted = row["status"] == "accepted" and technical["status"] == "pass" and matching_input
        action = "search"
        reasons = []
        checks = []
        if not accepted:
            reasons.append("entry-not-accepted-for-profile")
        if not matching_input:
            reasons.append("unverified-recipe-input-class")
        if direct and accepted and rights["status"] == "allowed":
            action = "use"
            reasons.append("exact-capabilities-and-scoped-validation")
        elif adaptable and accepted:
            adapted_rights, _ = self._rights(key, query["rights"] | {"modify"})
            if adapted_rights["status"] == "allowed":
                action = "adapt"
                rights = adapted_rights
                checks = adaptation["checks"]
                reasons.append("eligible-base-with-declared-adaptation")
            elif not direct:
                rights = adapted_rights
        if rights["status"] != "allowed":
            reasons.append("requested-rights-unavailable")
        if not direct and action != "adapt":
            reasons.append("required-capability-gap")
        source = self.sources[row["source"]]
        cost = row.get("cost_seconds", {}).get(profile)
        candidate = {
            "ref": key, "resource_id": row["resource_id"], "action": action, "rights": rights,
            "technical": technical, "reasons": reasons, "required_checks": checks,
            "missing_capabilities": sorted(required - capabilities),
            "provenance": {"status": provenance, "source": row["source"], "edition": source["edition"], "tier": source["tier"]},
            "status": row["status"], "cost_seconds": cost,
            "preference_matches": sorted(query["preferences"] & set(row.get("tags", []))),
        }
        thumbnail = row.get("thumbnail")
        if self._artifact_current(thumbnail, "catalog thumbnail"):
            candidate["thumbnail"] = thumbnail
        effort = adaptation["effort"] if action == "adapt" else 0
        return candidate, self._rank(candidate, effort)

    @staticmethod
    def _rank(candidate, effort):
        provenance = {"workshop-pinned": 2, "reviewed": 1, "incomplete": 0}
        cost = candidate["cost_seconds"]
        return (ACTION_ORDER[candidate["action"]], -provenance[candidate["provenance"]["status"]],
                len(candidate["rights"]["conditions"]), -len(candidate["preference_matches"]),
                effort, cost is None, cost if cost is not None else 0, candidate["ref"])

    def _select(self, query):
        query = self._query(query)
        ranked = [self._candidate(key, row, query) for key, row in self.entries.items()]
        candidates = [candidate for candidate, _ in sorted((item for item in ranked if item), key=lambda item: item[1])]
        shortlist = candidates[:query["limit"]]
        requirements = {key: query[key] for key in ("kind", "morphology", "rig", "input_class") if key in query}
        requirements["capabilities"] = sorted(query["capabilities"])
        requirements["rights"] = sorted(query["rights"])
        result = {
            "action": shortlist[0]["action"] if shortlist else "create",
            "profile": query["profile"], "fixture": self.fixture, "requirements": requirements, "candidates": shortlist,
        }
        return result, {row["resource_id"] for row in candidates if row["action"] == "use"}

    def search(self, query):
        result, _ = self._select(query)
        return result

    def coverage(self, scenarios):
        rows = []
        seen = set()
        resources = set()
        for scenario in objects(scenarios, "coverage scenario"):
            fields(scenario, {"id", "query"}, "coverage scenario")
            key = identity(scenario["id"], "scenario")
            require(key not in seen, f"Duplicate coverage scenario: {key}")
            seen.add(key)
            result, current = self._select(scenario["query"])
            action = result["action"]
            state = "covered" if action == "use" else "adaptation-required" if action == "adapt" else "gap"
            resources.update(current)
            rows.append({"id": key, "state": state, **result})
        return {
            "fixture": self.fixture, "scenarios": rows,
            "unique_resource_count": len(resources), "resource_ids": sorted(resources),
        }
