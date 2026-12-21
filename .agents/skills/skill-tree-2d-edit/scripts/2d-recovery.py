"""Plan bounded recovery from rejected provider outputs without resubmitting work."""


from datetime import datetime


def operate(root, request, provider, images, findings, sources):
    required = {"base", "brief", "attempts", "budget"}
    sources.require(required <= request.keys() <= required | {"approval", "alternative"}
                    and isinstance(request["base"], dict) and set(request["base"]) == {"asset", "revision"},
                    "Select an accepted base, a pinned brief, rejection evidence and a budget")
    opened = sources.reopen(root, request["base"])
    record = opened["record"]
    sources.require(opened["reproducible"] and record["status"] == "accepted", "Restore an accepted revision")
    approval = sources.verified_whole_approval(root, record, request.get("approval"))
    findings.pinned(root, request["brief"], "recovery brief", sources)
    budget = request["budget"]
    sources.require(isinstance(budget, dict) and set(budget) == {"attempts", "stop_after"}
                    and all(type(n) is int and n > 0 for n in budget.values()) and budget["stop_after"] >= 2,
                    "Supply a total attempt budget and a repeat limit of at least two")
    attempts = request["attempts"]
    sources.require(isinstance(attempts, list) and attempts, "List the rejected attempts in order")
    seen, methods, rejected = set(), set(), []
    feature = None
    previous = None
    repeats = 0
    for pin in attempts:
        row = findings.json_record(root, pin, "rejection evidence", sources)
        sources.require(set(row) == {"kind", "brief", "feature", "method", "reason", "useful", "output"}
                        and row["kind"] == "visual-rejection" and row["brief"] == request["brief"]
                        and all(sources.identifier(row[k]) for k in ("feature", "method", "reason"))
                        and isinstance(row["useful"], list) and all(map(sources.identifier, row["useful"])),
                        "Record one rejection, unresolved feature, method and useful regions for the current brief")
        output = row["output"]
        spec, facts = provider.selected_output(root, output, images, findings, sources)
        sources.require(sources.identifier(facts["dispatched_at"]), "Missing provider dispatch time")
        timestamp = datetime.fromisoformat(facts["dispatched_at"])
        sources.require(timestamp.tzinfo is not None and (previous is None or timestamp > previous),
                        "Use unique attempts in chronological dispatch order")
        previous = timestamp
        bases = [item.get("source", item["file"]) for item in spec["images"]
                 if item["role"] == "base" and ("crop" not in item or "source" in item)]
        sources.require(output["attempt"] not in seen and spec["brief"] == request["brief"]
                        and len(bases) == 1 and bases[0]["sha256"] == record["image"]["sha256"],
                        "Count distinct attempts against the same brief and accepted base")
        seen.add(output["attempt"])
        current = row["feature"].strip().casefold()
        repeats = repeats + 1 if current == feature else 1
        feature = current
        methods.add(row["method"].strip().casefold())
        rejected.append(row)

    remaining = max(0, budget["attempts"] - len(seen))
    report = {"kind": "2d-recovery", "request": request, "next_base": request["base"],
              "base_sha256": record["image"]["sha256"], "approval": approval, "rejections": rejected,
              "feature": feature, "consecutive": repeats, "remaining": remaining, "comparison_limit": 0}
    alternative = request.get("alternative")
    if alternative is not None:
        sources.require(isinstance(alternative, dict) and set(alternative) == {"method", "minutes", "effort"}
                        and all(sources.identifier(alternative[key]) for key in ("method", "effort"))
                        and type(alternative["minutes"]) is int and alternative["minutes"] > 0,
                        "Describe a different method and estimate the required effort and minutes")
    if remaining and repeats < budget["stop_after"]:
        return report | {"action": "inspect"}
    if remaining and alternative and alternative["method"].strip().casefold() not in methods:
        return report | {"action": "compare", "comparison_limit": 1, "alternative": alternative}
    return report | {"action": "ask-owner", "question": (
        f"Keep the accepted revision or authorize a new method and budget for {feature} "
        f"after {len(seen)} rejected attempts?")}


def save(root, path, value, sources):
    sources.publish_record(path, value)
    return sources.file_pin(root, path.relative_to(root).as_posix(), "sequence record")


def sequence(root, request, router, load, sources):
    try:
        if request["action"] in ("select", "rollback"):
            return select_revision(root, request, router, load, sources)
        sources.require(request["action"] in ("repair", "plan-repair"), "Unknown sequence recovery action")
        return repair(root, request, router, load, sources)
    except (TypeError, KeyError, AttributeError, IndexError, OverflowError) as error:
        raise ValueError(f"Malformed sequence recovery request: {error}") from error


def repair(root, request, router, load, sources):
    require = sources.require
    findings = load("2d-findings")
    fingerprint = load("2d-animation").fingerprint
    views, reports = {}, {}
    constraints = None
    require(isinstance(request["views"], list) and request["views"], "Supply all affected view requests")
    for pin in request["views"]:
        source = findings.json_record(root, pin, "source view", sources)
        seq = source["sequence"]
        view = seq["view"]
        require(source["action"] == "review" and view not in views, "Supply one complete review per view")
        scope = [seq[k] for k in ("shot", "layer", "duration", "rate", "loop")]
        require(constraints is None or constraints == scope, "Views must belong to one timed shot and layer")
        constraints = scope
        views[view] = source
        reports[view] = load("2d-tracks").inspect(root, source, router, load, sources)
        order = findings.json_record(root, source["order"], "drawing order", sources)
        if ("samples" in source or "clip" in source or order.get("origin") == "rendered"
                or any(f.get("origin") == "rendered" for f in seq["frames"])):
            return dict(status="upstream", producer="3d", view=view, order=source["order"])
    cause = request["cause"]
    if cause in ("guide", "3d"):
        return dict(status="upstream", producer="source-key" if cause == "guide" else "3d",
                    target=request["target"], findings={v: r["findings"] for v, r in reports.items()})
    require(cause == "drawing", "Identify the responsible producer")
    count, budget = request["attempt"], request["budget"]
    require(type(count) is int and type(budget) is int and min(count, budget) > 0, "Invalid recovery limits")
    source_ids = {v: r["revision"] for v, r in reports.items()}
    key = fingerprint(source_ids, sources)
    folder = sources.local_path(root, sources.INDEX + "/repairs/" + key, "sequence repair")
    history = []
    for i in range(1, min(count, budget + 1)):
        prior = folder / str(i) / "decision.json"
        require(prior.is_file(), "Finish the prior attempt before retrying")
        previous = sources.object_record(prior.read_bytes(), "prior attempt")
        require(previous["status"] == "rejected" and previous["budget"] == budget, "Retry not authorized")
        history.append(sources.file_pin(root, prior.relative_to(root).as_posix(), "prior attempt"))
    if count > budget:
        return dict(status="exhausted", remaining=0, history=history, reason="Review failures before a new budget")
    directory = folder / str(count)
    edits = request["edits"]
    require(isinstance(edits, list) and edits, "Select a localized repair")
    spec = dict(views=request["views"], edits=edits, attempt=count, history=history, budget=budget)
    revision = fingerprint(spec, sources)
    planning = request["action"] == "plan-repair"
    # Freeze placement before dispatch. The final revision above still includes all returned evidence.
    placements = [{k: v for k, v in row.items() if k not in ("candidate", "provider", "observations")} for row in edits]
    intent = fingerprint(dict(spec, edits=placements), sources)
    changed, intervals = {}, []
    for task in edits:
        view, index, track = task["view"], task["frame"], task["track"]
        seq = views[view]["sequence"]
        frames = seq["frames"]
        require(type(index) is int and 0 <= index < len(frames) and sources.identifier(track)
                and (view, index) not in changed, "Select each affected drawing once")
        fault = next((f for f in reports[view]["findings"] if f["track"] == track
                      and f["kind"] == task["finding"] and f["pair"][1] == index and f["severity"] == "error"), None)
        require(fault is not None, "No current localized failure for the requested drawing")
        if "session" in views[view]:
            session = load("2d-animation").reopen(root, views[view]["session"], router, sources)
            slots = session["animation"]["frames"]
            if any(k.get("origin") == "rendered" for k in session["session"]["timeline"]["keys"]):
                return dict(status="upstream", producer="3d", view=view)
            require(slots.count(slots[index]) == 1, "Repair the source drawing for a held exposure")
        edit_id = "repair-" + fingerprint([intent, view, index], sources)
        result = load("2d-edit-candidate").repair_drawing(root, task, frames[index], view, edit_id, load, sources, planning=planning)
        changed[view, index] = result
        if planning:
            intervals.append(dict(view=view, frame=index, plan=result["file"]))
            continue
        frames[index] = dict(frames[index], image=result["candidate"], origin="edited", revision=edit_id)
        if "observations" in task:
            frames[index]["observations"] = task["observations"]
        neighbors = [j % len(frames) for j in (index-1, index+1) if seq["loop"] or 0 <= j < len(frames)]
        intervals.append(dict(view=view, frame=index, neighbors=neighbors, finding=fault, edit=result))
    if planning:
        return dict(status="planned", plans=intervals, history=history, remaining=budget-count+1)
    save(root, folder / "budget.json", dict(sources=source_ids, budget=budget), sources)
    attempt = save(root, directory / "attempt.json", spec, sources)
    reviewed, candidates = {}, {}
    for view, source in views.items():
        dest = directory / sources.identity_key(view, "view")
        visual = request.get("visual", {}).get(view)
        candidates[view], reviewed[view] = load("2d-playback").review_revision(
            root, dest, source, revision, visual, router, load, sources)
    result = dict(revision=revision, attempt=attempt, remaining=budget-count, history=history,
                  intervals=intervals, reports=reviewed, candidates=candidates)
    decision_path = directory / "decision.json"
    if any(r["technical"] != "pass" or r["visual"]["status"] == "failed" for r in reviewed.values()):
        status = "rejected"
    elif not all(r["presentation"] for r in reviewed.values()):
        require("approval" not in request, "Review every view before approval")
        return result | dict(status="review")
    else:
        identity = dict(kind="sequence-approval", revision=revision, attempt=attempt,
                        reviews={v: r["visual"]["evidence"] for v, r in reviewed.items()})
        if "approval" not in request:
            return result | dict(status="awaiting-owner", approval_identity=identity)
        approval = findings.json_record(root, request["approval"], "creative approval", sources)
        require(approval.get("decision") in ("accept", "reject") and sources.identifier(approval.get("owner"))
                and all(approval.get(k) == v for k, v in identity.items()), "Approval does not match the repair")
        status = "accepted" if approval["decision"] == "accept" else "rejected"
    record = dict(result, status=status, budget=budget, approval=request.get("approval"))
    pin = save(root, decision_path, record, sources)
    return record | dict(decision=pin)


def reopen_decision(root, pin, router, load, sources):
    """Reconstruct approval from the original edit inputs and current playback evidence."""
    findings = load("2d-findings")
    decision = findings.json_record(root, pin, "accepted repair", sources)
    sources.require(decision["status"] == "accepted", "Require an accepted sequence")
    spec = findings.json_record(root, decision["attempt"], "repair attempt", sources)
    visual = {v: report["visual"]["evidence"] for v, report in decision["reports"].items()}
    # An attempt stores the evidence, not the command. Replay never plans a new edit.
    replay = repair(root, dict(spec, action="repair", cause="drawing", visual=visual, approval=decision["approval"]),
                    router, load, sources)
    sources.require(replay.get("decision") == pin and replay["status"] == "accepted",
                    "Repair no longer matches the complete playback and approval")
    return replay


def select_revision(root, request, router, load, sources):
    """Append an immutable selection. Each previous selection has at most one successor."""
    findings, require = load("2d-findings"), sources.require
    name = request["production"]
    directory = sources.local_path(root, sources.INDEX + "/sequences/" +
                                   sources.identity_key(name, "production"), "production")
    current = request.get("current")

    def read(pin):
        entry = findings.json_record(root, pin, "sequence selection", sources)
        require(entry["production"] == name and entry["kind"] == "sequence-selection"
                and path_for(entry["previous"]) == sources.file_path(root, pin["path"], "selection"),
                "Selection does not belong to this production")
        return entry

    def path_for(previous):
        return directory / ((previous["sha256"] if previous else "first") + ".json")

    prior = read(current) if current is not None else None
    if request["action"] == "rollback":
        require(prior is not None and prior["previous"] is not None and "decision" not in request,
                "Rollback requires an earlier selection")
        decision = read(prior["previous"])["decision"]
    else:
        decision = request["decision"]
    replay = reopen_decision(root, decision, router, load, sources)
    scope = {v: [item["sequence"][k] for k in ("shot", "layer")] for v, item in replay["candidates"].items()}
    require(prior is None or scope == prior["scope"], "Mismatched paired views or shot")
    entry = dict(kind="sequence-selection", production=name, decision=decision, revision=replay["revision"],
                 previous=current, scope=scope)
    pin = save(root, path_for(current), entry, sources)
    return dict(selection=pin, active=not path_for(pin).exists(), revision=entry["revision"], decision=decision)
