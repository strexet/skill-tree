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
