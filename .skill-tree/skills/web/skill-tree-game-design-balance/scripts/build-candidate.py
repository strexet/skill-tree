"""Verify and bind an exact Git test-build candidate to owned workflow evidence."""

import json
from pathlib import Path
import re
import stat


OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
ABBREVIATION = re.compile(r"[0-9a-f]{7,64}")
SHA = re.compile(r"[0-9a-f]{64}")


def require(value, message):
    if not value:
        raise ValueError(message)


def git(root, *args):
    return wf.local_git(root, *args).stdout


def identity(root):
    top_level = git(root, "rev-parse", "--show-toplevel").decode().strip()
    require(Path(top_level).resolve() == root.resolve(), "Build candidate requires the exact Git checkout")
    commit = git(root, "rev-parse", "HEAD").decode().strip()
    tree = git(root, "rev-parse", commit + "^{tree}").decode().strip()
    require(OID.fullmatch(commit) and OID.fullmatch(tree), "Build candidate requires exact Git object identities")
    return {"commit": commit, "tree": tree}


def under(path, scopes):
    return any(path == scope or path.startswith(scope + "/") for scope in scopes)


def configured_paths(root, recipe):
    config = recipe.get("build_candidate")
    require(recipe["lane"] == "player" and isinstance(config, dict)
            and set(config) == {"source_paths", "temporary_paths"},
            "A declared player build requires protected source and temporary paths")
    sources, temporary = (config[key] for key in ("source_paths", "temporary_paths"))
    for paths in (sources, temporary):
        require(isinstance(paths, list) and all(isinstance(path, str) for path in paths)
                and len(paths) == len(set(paths)), "Build scope paths must be unique")
        for path in paths:
            wf.binding_path(root, path)
    require(sources and all(under(path, sources) and wf.binding_path(root, path).is_file() for path in temporary),
            "Temporary build paths must be regular files within the protected source")
    return sources, temporary


def source_status(root, scopes):
    tracked = git(root, "ls-files", "-v", "-z", "--", *scopes).split(b"\0")
    require(not any(row and (row[:1].islower() or row[:1] == b"S") for row in tracked),
            "Build source requires visible, checked-out Git files")
    rows = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all",
               "--no-renames", "--ignored=matching", "--ignore-submodules=none", "--", *scopes).split(b"\0")
    return {row[3:].decode(): row[:2].decode() for row in rows if row}


def file_pin(store, pin):
    require(isinstance(pin, dict) and set(pin) == {"path", "sha256"} and isinstance(pin["sha256"], str)
            and SHA.fullmatch(pin["sha256"]), "An exact build evidence pin is required")
    evidence = wf.evidence_pointer(store, pin, required=True)
    path = wf.binding_path(store.source_root, evidence["path"])
    require(path.is_file(), "Build evidence requires a regular file")
    return path, evidence


def pin_record(store, pin, kind, candidate):
    path, evidence = file_pin(store, pin)
    raw = path.read_bytes()
    require(wf.digest(raw) == evidence["sha256"], "Build evidence changed during read")
    record = json.loads(raw)
    require(isinstance(record, dict) and type(record.get("schema")) is int and record["schema"] == 1
            and record.get("kind") == kind and record.get("origin") == "skill-tree-host"
            and isinstance(record.get("reference"), str) and record["reference"].strip()
            and record.get("candidate") == candidate, "Observed build evidence must name the exact candidate")
    return record, evidence


def tree_entries(root, revision, paths):
    entries = {}
    for item in git(root, "ls-tree", "-r", "-z", revision, "--", *paths).split(b"\0"):
        if item:
            entry, path = item.split(b"\t", 1)
            entries[path.decode()] = entry
    return entries


def resolve_fix_commit(root, value):
    require(isinstance(value, str) and ABBREVIATION.fullmatch(value), "Recorded fix requires a known Git commit")
    return git(root, "rev-parse", "--verify", value + "^{commit}").decode().strip()


def commit_changes(root, outcome, sources, *, allow_merge=False):
    changes = {}
    for value in outcome.get("commits", []):
        commit = resolve_fix_commit(root, value)
        parents = git(root, "rev-list", "--parents", "-n", "1", commit).split()
        require(allow_merge or len(parents) <= 2, "A merge commit needs observed equivalent fix verification")
        touched = {part.decode() for part in git(root, "diff-tree", "--root", "-m", "--no-commit-id",
                   "--name-only", "-r", "-z", commit, "--", *sources).split(b"\0") if part}
        if touched:
            changes[commit] = touched
    return changes


def integrated_tip(root, commits):
    if len(commits) == 1:
        return next(iter(commits))
    def includes(older, newer):
        return wf.local_git(root, "merge-base", "--is-ancestor", older, newer,
                            accepted=(0, 1)).returncode == 0
    tips = [candidate for candidate in commits if all(includes(older, candidate) for older in commits)]
    require(len(tips) == 1, "Recorded production commits require observed equivalent integration")
    return tips[0]


def original_fix(store, task_id, request, candidate, sources):
    root = store.source_root
    require(set(request) == {"kind", "outcome_id", "commit"}, "Recorded fix proof is incomplete")
    candidate_fix = resolve_fix_commit(root, request["commit"])
    outcomes = [row for row in store.outcomes() if row.get("id") == request["outcome_id"]
                and row.get("task_id") == task_id and row.get("disposition") == "completed"]
    require(len(outcomes) == 1, "Recorded fix needs the exact completed outcome")
    wf.verify_build_fix_outcome(store, outcomes[0])
    changes = commit_changes(root, outcomes[0], sources)
    require(candidate_fix in changes, "Recorded fix commit supplies no candidate source proof in the completed outcome")
    touched = sorted(set().union(*changes.values()))
    tip = integrated_tip(root, changes)
    expected = tree_entries(root, tip, touched)
    actual = tree_entries(root, candidate["commit"], touched)
    require(actual == expected, "The candidate tree omits or reverts the recorded fix " + task_id)
    present = sorted(expected)
    removed = sorted(set(touched) - expected.keys())
    return {"kind": request["kind"], "outcome_id": request["outcome_id"], "commit": candidate_fix,
            "covered_commits": sorted(changes), "tip": tip, "present": present, "removed": removed}, []


def scoped_fix(store, task_id, request, candidate, sources):
    kind = request["kind"]
    require(set(request) == {"kind", "receipt"}, "Fix disposition needs a separate observed receipt")
    document, pin = pin_record(store, request["receipt"],
                               "equivalent-fix" if kind == "equivalent" else "postponed-fix", candidate)
    require(document.get("fix") == task_id, "Fix evidence belongs to another obligation")
    if kind == "postponed":
        reason = document.get("reason")
        require(isinstance(reason, str) and reason.strip(), "A candidate-scoped owner postponement needs a reason")
        return {"kind": kind, "reason": reason, "receipt": pin}, [pin]
    declared = document.get("sources")
    root = store.source_root
    require(isinstance(declared, dict) and declared and all(under(path, sources) for path in declared),
            "Equivalent proof must name relevant candidate source")
    present = tree_entries(root, candidate["commit"], list(declared))
    for path, expected in declared.items():
        local = wf.binding_path(root, path)
        require((expected is None and path not in present and not local.exists()) or
                (path in present and local.is_file() and isinstance(expected, str) and SHA.fullmatch(expected)
                 and wf.file_hash(local) == expected), "Equivalent fix evidence differs from candidate source")
    outcomes = [row for row in store.outcomes() if row.get("task_id") == task_id
                and row.get("disposition") == "completed"]
    for outcome in outcomes:
        wf.verify_build_fix_outcome(store, outcome)
        changes = commit_changes(root, outcome, sources, allow_merge=True)
        affected = set().union(*changes.values())
        require(affected <= declared.keys(), "Equivalent proof must cover the complete recorded fix footprint")
    control, check = pin_record(store, document["evidence"], "equivalent-fix-check", candidate)
    require(control.get("fix") == task_id and control.get("sources") == declared and control.get("status") == "passed",
            "Equivalent integration needs a passing check for the exact fix and candidate source")
    require(not wf.binding_path(root, check["path"]).samefile(wf.binding_path(root, pin["path"])),
            "Equivalent integration requires independent check evidence")
    return {"kind": kind, "sources": declared, "receipt": pin, "check": check}, [pin, check]


def prepare(store, recipe, request):
    require(isinstance(request, dict) and set(request) == {"agreement", "fixes"},
            "Player build preflight needs the observed candidate agreement and fix proofs")
    root = store.source_root
    sources, temporary = configured_paths(root, recipe)
    candidate = identity(root)
    approval, approval_pin = pin_record(store, request["agreement"], "test-build-agreement", candidate)
    require(not source_status(root, sources), "Prepare the candidate while protected source is clean")
    fixes, purpose = request["fixes"], approval.get("purpose")
    agreed = approval.get("fixes")
    require(isinstance(fixes, dict) and isinstance(agreed, list) and all(wf.valid_id(tid, "T") for tid in fixes)
            and agreed == sorted(fixes) and purpose in {"test", "baseline", "reproduction"}
            and (purpose != "test" or fixes), "The exact agreed fixes and build purpose are required")
    output = approval.get("artifact")
    artifact = wf.binding_path(root, output)
    require(not under(output, sources), "The build artifact belongs outside protected production source")
    require(not git(root, "ls-files", "-z", "--", output), "The build artifact cannot replace a tracked file")
    previous_artifact = approval.get("replace_artifact")
    if artifact.exists():
        require(previous_artifact is not None, "Use a fresh build output or review the exact prior artifact")
        path, prior = file_pin(store, previous_artifact)
        require(path == artifact, "Replacement requires the exact prior build artifact")
        artifact_before = prior["sha256"]
    else:
        require(previous_artifact is None, "The reviewed prior build artifact is unavailable")
        artifact_before = None
    approved_changes = approval.get("temporary_changes", {})
    require(isinstance(approved_changes, dict) and approved_changes.keys() <= set(temporary)
            and all(isinstance(value, str) and SHA.fullmatch(value) for value in approved_changes.values()),
            "The candidate agreement requires exact approved temporary build bytes")
    dispositions, evidence = {}, [approval_pin]
    for task_id, proof in sorted(fixes.items()):
        require(isinstance(proof, dict) and proof.get("kind") in {"recorded-fix", "equivalent", "postponed"},
                "Unverified agreed build fix " + task_id)
        operation = original_fix if proof["kind"] == "recorded-fix" else scoped_fix
        dispositions[task_id], refs = operation(store, task_id, proof, candidate, sources)
        evidence.extend(refs)
    baseline = {"candidate": candidate, "purpose": purpose, "artifact": output, "artifact_before": artifact_before,
                "approved_changes": approved_changes, "fixes": dispositions,
                "sources": sources, "temporary": {path: wf.file_hash(wf.binding_path(root, path)) for path in temporary},
                "temporary_modes": {path: stat.S_IMODE(wf.binding_path(root, path).stat().st_mode)
                                    for path in temporary},
                "protected_digest": wf.binding_snapshot(root, sources, excluded=temporary),
                "source_digest": wf.binding_snapshot(root, sources), "evidence": evidence}
    require(identity(root) == candidate and not source_status(root, sources), "Candidate source changed during preflight")
    return {**baseline, "digest": wf.digest(wf.dump(baseline).encode())}


def verify_launch(store, preflight, attempt, changes):
    root = store.source_root
    require(identity(root) == preflight["candidate"], "Build candidate changed before launch")
    for pin in preflight["evidence"]:
        wf.evidence_pointer(store, pin, required=True)
    output = wf.binding_path(root, preflight["artifact"])
    require(not git(root, "ls-files", "-z", "--", preflight["artifact"]),
            "The build artifact cannot replace a tracked file")
    require(wf.file_hash(output) == preflight["artifact_before"], "Build output changed before the verified launch")
    allowed = preflight["temporary"]
    require(isinstance(changes, dict) and changes.keys() <= allowed.keys()
            and all(isinstance(expected, str) and SHA.fullmatch(expected) for expected in changes.values()),
            "Only declared temporary build changes are allowed")
    require(changes == preflight["approved_changes"], "Temporary content differs from the candidate agreement")
    scopes = preflight["sources"]
    status = source_status(root, scopes)
    require(set(status) == changes.keys() and all(flag == " M" for flag in status.values()),
            "Candidate has undeclared temporary source changes before launch")
    require(wf.binding_snapshot(root, scopes, excluded=list(allowed)) == preflight["protected_digest"],
            "Protected candidate source changed before launch")
    for relative, initial in allowed.items():
        path = wf.binding_path(root, relative)
        require(wf.file_hash(path) == changes.get(relative, initial),
                "Temporary build bytes differ from the declared content")
        require(stat.S_IMODE(path.stat().st_mode) == preflight["temporary_modes"][relative],
                "Temporary build file permissions changed")
    launch = {"preflight": preflight["digest"], "candidate": preflight["candidate"], "attempt": attempt,
              "changes": {relative: {"before": allowed[relative], "during": value}
                          for relative, value in sorted(changes.items())}}
    require(identity(root) == preflight["candidate"], "Build candidate changed during launch verification")
    return {**launch, "digest": wf.digest(wf.dump(launch).encode())}


def verify_temporary_restore(root, preflight):
    for relative, initial in preflight["temporary"].items():
        path = wf.binding_path(root, relative)
        require(wf.file_hash(path) == initial and stat.S_IMODE(path.stat().st_mode) == preflight["temporary_modes"][relative],
                "Temporary build files and permissions must be restored")


def verify_unlaunched_cleanup(store, preflight):
    root = store.source_root
    verify_temporary_restore(root, preflight)
    output = wf.binding_path(root, preflight["artifact"])
    require(wf.file_hash(output) == preflight["artifact_before"], "Unlaunched build output changed")


def stable_result(store, preflight):
    root = store.source_root
    require(identity(root) == preflight["candidate"] and not source_status(root, preflight["sources"])
            and wf.binding_snapshot(root, preflight["sources"]) == preflight["source_digest"],
            "The exact candidate and protected source must be restored before accepting the build")
    verify_temporary_restore(root, preflight)


def accept_result(store, preflight, launch, attempt, pin):
    require(isinstance(launch, dict) and isinstance(preflight, dict)
            and launch.get("attempt") == attempt and launch.get("candidate") == preflight.get("candidate")
            and launch.get("preflight") == preflight.get("digest"),
            "The original build launch needs matching guard evidence")
    for record in (preflight, launch):
        content = {key: value for key, value in record.items() if key != "digest"}
        require(record.get("digest") == wf.digest(wf.dump(content).encode()),
                "The original build evidence digest changed")
    stable_result(store, preflight)
    for evidence in preflight["evidence"]:
        wf.evidence_pointer(store, evidence, required=True)
    document, receipt = pin_record(store, pin, "test-build-result", preflight["candidate"])
    require(document.get("launch") == launch["digest"] and document.get("attempt") == attempt
            and document.get("observed_changes") == launch["changes"] and document.get("restored") is True,
            "Build result must match the original launch and exact temporary cleanup")
    require(isinstance(document.get("artifact"), dict)
            and document["artifact"].get("path") == preflight["artifact"],
            "The result must identify the selected build artifact")
    path, artifact = file_pin(store, document["artifact"])
    require(artifact["sha256"] != preflight["artifact_before"], "Build result reuses the previous artifact bytes")
    evidence = [*preflight["evidence"], receipt]
    require(not any(path.samefile(wf.binding_path(store.source_root, ref["path"])) for ref in evidence),
            "Build artifact must be separate from build evidence")
    return {"artifact": artifact, "candidate": preflight["candidate"], "receipt": receipt,
            "preflight": preflight, "launch": launch}
