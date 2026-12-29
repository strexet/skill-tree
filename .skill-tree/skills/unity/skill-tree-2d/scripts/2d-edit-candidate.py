"""Plan, compose and review exact edits of an indexed 2D asset."""

import json
from pathlib import Path
import tempfile


def identity(value, sources):
    return sources.digest(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())


def pin(record):
    return {key: record[key] for key in ("path", "sha256")}


def image_file(root, directory, name, data, sources):
    output = directory / (name + "-" + sources.digest(data) + ".png")
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        staged = Path(tmp) / "image.png"
        staged.write_bytes(data)
        sources.publish_file(output, staged)
    return sources.file_pin(root, output.relative_to(root).as_posix(), name)


def indexed(root, selection, statuses, sources):
    sources.require(isinstance(selection, dict) and set(selection) == {"asset", "revision"},
                    "Select an exact indexed asset and revision")
    opened = sources.reopen(root, selection)
    record = opened["record"]
    sources.require(opened["reproducible"] and record["status"] in statuses,
                    "Ineligible indexed revision: " + "; ".join(opened["issues"] or [record["status"]]))
    return {"selection": selection, "record_sha256": opened["record_sha256"], "image": pin(record["image"]),
            "target_use": record["target_use"], "status": record["status"]}


def edit_plan(root, request, directory, images, pixels, findings, sources, outpaint):
    names = {"view", "brief", "revision", "change_request"}
    common = names | {"mode", "base"}
    mode = request.get("mode")
    extra = {"insert": {"destination", "donor", "placement"}, "repair": {"destination"}, "broad": {"change"},
             "outpaint": {"sides"}}
    sources.require(isinstance(mode, str) and mode in extra and common | extra[mode] <= request.keys()
                    <= common | extra[mode] | {"base_approval"} | ({"repair_crop", "coverage"} if mode == "repair" else set())
                    and all(sources.identifier(request[name]) for name in names), "Supply the exact edit plan for one operation")
    base = indexed(root, request["base"], {"working", "accepted"}, sources)
    if base["status"] == "accepted":
        record, fingerprint = sources.read_revision(root, base["selection"]["asset"], base["selection"]["revision"])
        sources.require(fingerprint == base["record_sha256"], "Indexed base changed while preparing the edit")
        base["approval"] = sources.verified_whole_approval(root, record, request.get("base_approval"))
    else:
        sources.require("base_approval" not in request, "Base approval applies to an accepted revision")
    sources.require(request["revision"] != base["selection"]["revision"], "The candidate requires a separate revision")
    facts, image = images.image(root, base["image"], "edit base", sources)
    result = request | {"base": base}
    if mode == "broad":
        change = request["change"]
        sources.require(isinstance(change, dict) and set(change) == {"previous_brief", "properties", "reason"}
                        and sources.identifier(change["previous_brief"]) and change["previous_brief"] != request["brief"]
                        and sources.identifier(change["reason"]) and isinstance(change["properties"], list)
                        and change["properties"] and all(sources.identifier(p) for p in change["properties"])
                        and len(set(change["properties"])) == len(change["properties"]), "Broad edit requires a revised brief, properties and a reason")
        return result

    if mode == "outpaint":
        sources.require(image["native_png"], "Expansion requires a native 8-bit PNG base")
        return result | {"protection": outpaint.protection(root, request["sides"], facts, images, pixels, sources)}

    destination = request["destination"]
    canvas = facts["size"]
    sources.require(isinstance(destination, dict) and (set(destination) in ({"mask"}, {"description", "rectangle"})
                    or mode == "repair" and set(destination) == {"description", "proposal"}),
                    "Select a destination mask or a described rectangle proposal")
    if "mask" in destination:
        mask = destination["mask"]
        findings.pinned(root, mask, "destination mask", sources)
    else:
        sources.require(sources.identifier(destination["description"]), "Describe the intended destination")
        if "proposal" in destination:
            proposal = destination["proposal"]
            scope = dict(base=base["selection"], image=base["image"], view=request["view"], brief=request["brief"],
                         canvas=canvas, frame="top-left source pixels", change=request["change_request"])
            finding, grant = findings.repair_records(root, proposal, scope, sources)
            samples, counts = pixels.repair_geometry(finding, grant, proposal, canvas, sources)
            overlay = image_file(root, directory, "overlay", pixels.mask_overlay(samples, canvas, images), sources)
            result["repair"] = dict(overlay=overlay, counts=counts, scope=scope, id=finding["id"],
                                    side=finding["side"], criterion=finding["criterion"], constraints=grant["constraints"])
        else:
            support = pixels.raster_regions([{"rectangle": destination["rectangle"]}], canvas, sources)
            samples = support.to_bytes(canvas[0]*canvas[1], "little")
        mask = image_file(root, directory, "proposed-mask",
                          pixels.encode_png({"pixel_format": "gray", "color_chunks": {}}, canvas, samples, 1, images), sources)
    protection = {"mode": "masked", "canvas": canvas, "mask": mask}
    if "coverage" in request:
        findings.pinned(root, request["coverage"], "coverage", sources)
        protection["coverage"] = request["coverage"]
    sources.require(image["native_png"], "Strict edits require a native 8-bit PNG base")
    _, support, _, scope_sha = pixels.geometry(root, protection, facts, images, sources)
    result["protection"] = protection | {"scope_sha256": scope_sha}
    if mode == "repair":
        result["repair_bounds"] = images.mask_bounds(support, canvas)
        if "repair_crop" in request:
            mapping = request["repair_crop"]
            sources.require(isinstance(mapping, dict) and set(mapping) == {"crop", "fragment"}
                            and isinstance(mapping["fragment"], dict), "Provide an explicit crop transform")
            crop = sources.crop_record(mapping["crop"])
            sources.require(crop["frame"] == "top-left source pixels" and
                            all(x + w <= limit for x, w, limit in zip(crop["origin"], crop["size"], canvas)),
                            "Repair crop is outside the native source")
            images.repair_placement(result, crop, mapping["fragment"], crop["size"])
    if mode == "insert":
        donor = request["donor"]
        sources.require(isinstance(donor, dict) and set(donor) in ({"revision", "mask"}, {"revision", "mask", "approval"}),
                        "Select an exact donor revision and a whole-object mask or its PNG transparency")
        donor_info = indexed(root, donor["revision"], {"working", "accepted", "proposed", "rejected"}, sources)
        donor_facts, donor_image = pixels.exact_input(root, donor_info["image"], "donor", images, sources)
        sources.require(facts["pixel_format"] in {"rgb24", "rgba"} and donor_facts["pixel_format"] in {"rgb24", "rgba"}
                        and facts["color_sha256"] == donor_facts["color_sha256"], "Donor requires RGB/RGBA and matching color metadata")
        if donor["mask"] is not None:
            findings.pinned(root, donor["mask"], "whole-object mask", sources)
            _, samples = pixels.read_mask(root, donor["mask"], "whole-object mask", donor_image["size"], images, sources)
            sources.require(255 in samples and set(samples) <= {0, 255}, "Donor mask requires a nonempty binary selection")
        else:
            sources.require(donor_image["pixel_format"] == "rgba", "A donor without a mask requires an RGBA object")
        if donor_info["status"] == "rejected" or "approval" in donor:
            decision = findings.json_record(root, donor.get("approval"), "donor region approval", sources)
            expected = donor_info["selection"] | {"kind": "owner-approval", "target_use": donor_info["target_use"],
                       "image_sha256": donor_info["image"]["sha256"], "region_mask_sha256": donor["mask"]["sha256"] if donor["mask"] else None}
            scope = decision.get("scope")
            sources.require(all(decision.get(k) == v for k, v in expected.items()) and donor["mask"] is not None
                            and isinstance(scope, dict) and set(scope) == {"region"} and sources.identifier(scope["region"]),
                            "Donor approval must bind the exact revision and its named region mask")
        placement = request["placement"]
        sources.require(isinstance(placement, dict) and {"origin", "size", "rotation"} <= placement.keys()
                        <= {"origin", "size", "rotation", "occlusion"} and images.pair(placement["origin"])
                        and images.pair(placement["size"], 1) and type(placement["rotation"]) is int
                        and placement["rotation"] in (0, 90, 180, 270), "Provide placement, output scale and clockwise right-angle rotation")
        x, y = placement["origin"]
        width, height = placement["size"]
        sources.require(x + width <= canvas[0] and y + height <= canvas[1], "The whole donor placement must fit the base")
        if "occlusion" in placement:
            findings.pinned(root, placement["occlusion"], "occlusion mask", sources)
            _, samples = pixels.read_mask(root, placement["occlusion"], "occlusion mask", canvas, images, sources)
            sources.require(set(samples) <= {0, 255}, "Occlusion mask requires binary samples")
        result["donor"] = donor | {"indexed": donor_info}
    return result


def source_coordinate(x, y, width, height, rotation):
    if rotation == 90:
        return y, height - 1 - x
    if rotation == 180:
        return width - 1 - x, height - 1 - y
    if rotation == 270:
        return width - 1 - y, x
    return x, y


def insert_object(root, plan, directory, images, pixels, sources):
    donor = plan["donor"]
    _, source = pixels.exact_input(root, donor["indexed"]["image"], "donor", images, sources)
    _, base = pixels.exact_input(root, plan["base"]["image"], "base", images, sources)
    canvas = base["size"]
    permitted = pixels.read_mask(root, plan["protection"]["mask"], "destination mask", canvas, images, sources)[1]
    placement = plan["placement"]
    occlusion = None
    if "occlusion" in placement:
        occlusion = pixels.read_mask(root, placement["occlusion"], "occlusion", canvas, images, sources)[1]
    source_w, source_h = source["size"]
    channels = images.PIXEL_CHANNELS[source["pixel_format"]]
    alpha = source["pixels"][3::4] if channels == 4 else bytes([255]) * (source_w * source_h)
    if donor["mask"] is not None:
        mask = pixels.read_mask(root, donor["mask"], "whole-object mask", source["size"], images, sources)[1]
        alpha = bytes(value if allowed else 0 for value, allowed in zip(alpha, mask))
    rows = [y for y in range(source_h) if any(alpha[y * source_w:(y + 1) * source_w])]
    sources.require(rows, "The selected donor has no visible pixels")
    left, right = source_w, 0
    for y in rows:
        row = alpha[y * source_w:(y + 1) * source_w]
        left, right = min(left, len(row) - len(row.lstrip(b"\x00"))), max(right, len(row.rstrip(b"\x00")))
    top = rows[0]
    width, height = right - left, rows[-1] - top + 1
    base_channels = images.PIXEL_CHANNELS[base["pixel_format"]]
    result = bytearray(base["pixels"])
    stamp(result, base_channels, canvas, source, channels, alpha, (left, top, width, height),
          placement, permitted, occlusion, sources)
    return image_file(root, directory, "donor-composite", pixels.encode_png(base, canvas, result, base_channels, images), sources)


def stamp(result, base_channels, canvas, source, channels, alpha, crop, placement, permitted, occlusion, sources):
    left, top, width, height = crop
    source_w = source['size'][0]
    rotation = placement["rotation"]
    rw, rh = (height, width) if rotation in (90, 270) else (width, height)
    x0, y0 = placement["origin"]
    out_w, out_h = placement["size"]
    sources.require(0 <= x0 <= canvas[0]-out_w and 0 <= y0 <= canvas[1]-out_h, 'Placement would clip')
    visible = 0
    for y in range(out_h):
        for x in range(out_w):
            sx, sy = source_coordinate(x * rw // out_w, y * rh // out_h, width, height, rotation)
            i = (top + sy) * source_w + left + sx
            weight = alpha[i]
            j = (y0 + y) * canvas[0] + x0 + x
            if not weight or (occlusion is not None and occlusion[j]):
                continue
            sources.require(permitted[j], "Visible donor pixels spill outside the approved destination scope")
            visible += 1
            offset = j * base_channels
            original = result[offset:offset + base_channels]
            target_alpha = original[3] if base_channels == 4 else 255
            denominator = weight * 255 + target_alpha * (255 - weight)
            colors = source["pixels"][i * channels:i * channels + 3]
            for k, color in enumerate(colors):
                numerator = color * weight * 255 + original[k] * target_alpha * (255 - weight)
                result[offset + k] = (numerator + denominator // 2) // denominator
            if base_channels == 4:
                result[offset + 3] = (denominator + 127) // 255
    sources.require(visible, "The placed donor is fully transparent or occluded")



def repair_input(root, path, plan, attempt, provider, sources):
    if plan["mode"] == "repair" and attempt is None:
        managed = sources.local_path(root, provider.ATTEMPTS, "provider storage")
        # On case-insensitive volumes resolve() may preserve a different spelling.
        inside = path.is_relative_to(managed) or (
            managed.is_dir() and any(parent.samefile(managed) for parent in path.parents))
        sources.require("repair_crop" not in plan and not inside,
                        "Managed repair inputs require an exact provider selection")


def provider_output(root, selection, plan, stored, fragment, provider, images, findings, sources):
    fields = {"attempt", "request_sha256", "output"}
    if plan["mode"] == "repair":
        fields.add("image")
    sources.require(isinstance(selection, dict) and set(selection) == fields
                    and type(selection["output"]) is int and selection["output"] >= 0, "Select an exact provider output")
    attempt = selection["attempt"]
    record = provider.reopen(root, provider.attempt_dir(root, attempt, sources), attempt, findings, sources)
    sources.require(record["status"] == "succeeded" and record["request_sha256"] == selection["request_sha256"],
                    "Edit requires a current successful provider attempt")
    spec = record["request"]
    bases = [row for row in spec["images"] if row["role"] == "base"]
    sources.require(len(bases) == 1 and ("crop" not in bases[0] or "source" in bases[0])
                    and bases[0].get("source", bases[0]["file"])["sha256"] == plan["base"]["image"]["sha256"],
                    "Provider attempt used a different base")
    if "repair_plan" in spec or plan["mode"] == "repair":
        sources.require(spec.get("repair_plan") == stored, "Provider repair requires the pinned edit plan")
    if spec["mask"] is not None:
        sources.require(plan.get("protection", {}).get("mask", {}).get("sha256") == spec["mask"]["sha256"],
                        "Provider attempt used a different mask")
    outputs = record["outcome"]["outputs"]
    sources.require(selection["output"] < len(outputs), "Provider output index is outside the recorded attempt")
    output = outputs[selection["output"]]
    if plan["mode"] == "repair":
        sources.require(output == selection["image"], "The selected repair output was substituted")
        facts, _ = images.image(root, output, "repair output", sources)
        try:
            images.repair_placement(plan, bases[0].get("crop"), fragment, facts["size"])
        except ValueError as error:
            raise ValueError(f"review-mask: {error}") from error
    return output, record["evidence"]


def register_promotion(root, plan, candidate, result_path, decision, decision_path, sources):
    base = plan["base"]
    report = decision["findings"]
    findings_path = decision_path.with_name("findings-" + identity(report, sources) + ".json")
    sources.publish_record(findings_path, report)
    inputs = []
    expected = {"image": candidate["candidate"]["sha256"], "parent": base["record_sha256"], "inputs": {}}

    def add(role, artifact, *, retain=False, **provenance):
        inputs.append({"role": role, "path": artifact["path"], "retain": retain, **provenance})
        expected["inputs"][role] = artifact["sha256"]

    def report_pin(path, data):
        return {"path": path.relative_to(root).as_posix(), "sha256": sources.digest(sources.record_content(data))}

    add("accepted-findings", report_pin(findings_path, report))
    if decision.get("subject_review"):
        add("subject-origin", decision["subject_review"]["origin"])
        add("subject-comparison", decision["subject_review"]["comparison"], retain=True)
    add("edit-plan", candidate["plan"])
    add("edit-review", report_pin(decision_path, decision))
    add("edit-candidate-record", report_pin(result_path, candidate))
    add("candidate-input", candidate["input"], retain=True)
    add("owner-approval", decision["approval"]["evidence"], retain=True)
    add("visual-review", decision["visual"]["evidence"], retain=True)
    for index, panel in enumerate(decision["visual"]["panels"], 1):
        add(f"visual-panel-{index}", panel, retain=True)
    if candidate["placement_confirmation"] is not None:
        add("placement-confirmation", candidate["placement_confirmation"], retain=True)
    if "mask" in plan.get("protection", {}):
        add("destination-mask", plan["protection"]["mask"], retain=True)
        if "coverage" in plan["protection"]:
            add("coverage", plan["protection"]["coverage"], retain=True)
        if "repair" in plan:
            for role in ("authority", "finding"):
                add("repair-" + role, plan["destination"]["proposal"][role], retain=True)
    if plan["mode"] == "insert":
        donor = plan["donor"]
        add("donor-source", donor["indexed"]["image"], retain=True, source_revision=donor["revision"])
        expected["donor-source"] = donor["indexed"]["record_sha256"]
        if donor["mask"] is not None:
            add("donor-object-mask", donor["mask"], retain=True)
        if "approval" in donor:
            add("donor-region-approval", donor["approval"], retain=True)
        if "occlusion" in plan["placement"]:
            add("destination-occlusion", plan["placement"]["occlusion"], retain=True)
    for name, evidence in candidate["provider_evidence"].items():
        add("provider-" + name, evidence, retain=True)

    registration = {"asset": base["selection"]["asset"], "revision": plan["revision"], "status": "accepted",
                    "target_use": base["target_use"], "image": candidate["candidate"]["path"],
                    "parent": base["selection"]["revision"], "inputs": inputs}
    return sources.register(root, registration, expected=expected)



def feasibility(root, request, directory, modules, sources):
    """Append one pinned exchange. The original plan owns the entire negotiation."""
    images, pixels, findings, _, _, outpaint = modules
    require = sources.require
    edit, original = request["edit"], request["plan"]
    require(isinstance(original, dict) and original.get("path") == (directory / "plan.json").relative_to(root).as_posix(),
            "Start from the original repair plan")

    def get_plan(pin):
        record = findings.repair_record(root, pin, "repair plan", sources)
        require(record["edit"] == edit and "repair" in record["plan"]
                and record["plan"] == edit_plan(root, record["source"], directory, images, pixels, findings, sources, outpaint),
                "Use the current reviewed repair plan")
        return record

    def save(name, value):
        path = directory / (name + ".json")
        sources.publish_record(path, value)
        return sources.file_pin(root, path.relative_to(root).as_posix(), name)

    initial = get_plan(original)
    previous = request.get("previous")
    history = []
    limit = request.get("limit", 2)
    require(type(limit) is int and 1 <= limit <= 8, "Set a bounded number of artist exchanges")
    state = dict(status="artist", selected=original, round=0, limit=limit, participants={}, evidence=[])
    if previous is not None:
        state = findings.repair_record(root, previous, "previous decision", sources)
        require(state.get("original") == original and "limit" not in request
                and previous["path"] == (directory / f'exchange-{len(state["history"])+1}.json').relative_to(root).as_posix(),
                "Continue the original exchange and limit")
        history = state["history"] + [previous]
        for pin in state["history"] + state["evidence"]:
            findings.pinned(root, pin, "prior repair evidence", sources)
    selected = state["selected"]
    current = get_plan(selected)
    role = state["status"]
    require(role in ("artist", "reviewer", "independent", "placement"), "The exchange has already closed")
    evidence = list(state["evidence"])
    participants = state["participants"].copy()
    number = state["round"]
    delta = state.get("delta")
    artist = state.get("artist")
    if role == "placement":
        require(set(request) == {"action", "edit", "plan", "previous", "placement_confirmation"},
                "Confirm the newly reviewed plan")
        confirmation = request["placement_confirmation"]
        proof = findings.repair_record(root, confirmation, "owner placement confirmation", sources)
        require(proof == dict(kind="owner-placement-confirmation", edit=edit, plan_sha256=selected["sha256"],
                              mask_sha256=current["plan"]["protection"]["mask"]["sha256"]),
                "Placement confirmation differs from the reviewed mask")
        evidence.append(confirmation)
        status = "ready"
        decision = proof
    else:
        decision = request.get("decision")
        require("placement_confirmation" not in request and isinstance(decision, dict)
                and set(decision) in ({"role", "actor", "verdict", "reason"},
                                      {"role", "actor", "verdict", "reason", "proposal"})
                and decision["role"] == role and all(sources.identifier(decision[k]) for k in ("actor", "reason"))
                and (("proposal" in decision) == (role == "artist" and decision["verdict"] == "revise")),
                "Provide the next independent role, actor, verdict and rationale")
        actor = decision["actor"]
        require(actor == actor.strip()
                and actor.casefold() not in {v.casefold() for k, v in participants.items() if k != role}
                and participants.setdefault(role, actor) == actor, "Keep artist, reviewer and independent actors separate")
        verdict = decision["verdict"]
        if role == "artist":
            require(verdict in ("accept", "revise", "contest", "wrong-side", "impossible", "changed-intent"),
                    "Accept or challenge the current proposal")
            number += 1
            require(number <= state["limit"], "Exchange limit requires owner input")
            artist = verdict
            status = "owner" if verdict == "changed-intent" else "reviewer"
            delta = None
            if verdict == "revise":
                proposal = decision["proposal"]
                first = initial["source"]["destination"]["proposal"]
                require(isinstance(proposal, dict) and proposal.get("authority") == first["authority"]
                        and proposal.get("moves") == first["moves"], "Changes to original permission require owner input")
                old, _ = findings.repair_records(root, first, initial["plan"]["repair"]["scope"], sources)
                new, _ = findings.repair_records(root, proposal, initial["plan"]["repair"]["scope"], sources)
                require(old | {"intended": new["intended"]} == new, "Keep the original defect, side and intent")
                data = current["source"]
                revised = dict(data, destination=dict(data["destination"], proposal=proposal))
                plan = edit_plan(root, revised, directory, images, pixels, findings, sources, outpaint)
                canvas = plan["protection"]["canvas"]

                def bits(item):
                    samples = pixels.read_mask(root, item["protection"]["mask"], "review extent", canvas, images, sources)[1]
                    return int.from_bytes(samples, "little")

                a, b = bits(current["plan"]), bits(plan)
                require(a != b, "A repair revision requires a concrete mask change")
                delta = {}
                for key, bits_changed, color in (("added", b & ~a, (40, 220, 80)), ("removed", a & ~b, (255, 40, 50))):
                    overlay = pixels.mask_overlay(bits_changed.to_bytes(canvas[0]*canvas[1], "little"), canvas, images, color)
                    pin = image_file(root, directory, key, overlay, sources)
                    delta[key] = dict(count=bits_changed.bit_count() // 8, overlay=pin)
                    evidence.append(pin)
                current = dict(initial, source=revised, plan=plan)
                selected = save("revision-" + identity(current, sources), current)
        else:
            require(verdict in ("accept", "false-alarm", "revise", "disagree", "owner"), "Resolve the artist challenge")
            if verdict == "false-alarm":
                status = "closed"
            elif verdict == "owner":
                status = "owner"
            elif verdict == "accept" and artist in ("accept", "revise"):
                status = "placement"
            elif verdict == "revise" and number < state["limit"]:
                status = "artist"
            elif role == "reviewer":
                status = "independent"
            else:
                status = "owner"
    for plan_pin, item in ((original, initial), (selected, current)):
        proposal = item["source"]["destination"]["proposal"]
        for pin in (plan_pin, proposal["finding"], proposal["authority"], item["plan"]["repair"]["overlay"],
                    item["plan"]["protection"]["mask"]):
            if pin not in evidence:
                evidence.append(pin)
    result = dict(kind="repair-exchange", original=original, selected=selected, status=status, decision=decision,
                  history=history, evidence=evidence, round=number, limit=state["limit"], participants=participants,
                  artist=artist, delta=delta, generation_attempts=0)
    pin = save(f"exchange-{len(history)+1}", result)
    if status == "ready":
        save("clearance", dict(plan=selected, exchange=pin, confirmation=confirmation))
    return dict(result, file=pin)


def batch(root, request, directory, modules, sources, subject):
    """Schedule prepared repairs only. Reconstruct the assembly from immutable outputs on every review."""
    from concurrent.futures import ThreadPoolExecutor

    images, pixels, findings, review, provider, outpaint = modules
    require = sources.require
    jobs = request.get("jobs")
    dispatch = request["action"] == "dispatch"
    require(isinstance(jobs, dict) and len(jobs) >= 2 and all(map(sources.identifier, jobs)),
            "Name at least two independent repair lanes")
    selected, provenance, edges = {}, {}, {}
    union = locked = 0
    shared = base = permission = None
    for lane, job in sorted(jobs.items()):
        required = {"attempt", "request_sha256", "context", "occlusion", "lighting", "semantic"}
        require(isinstance(job, dict) and required <= job.keys() <= required | {"output", "fragment", "donor"},
                "Specify each exact attempt and all interaction dependencies")
        attempt = job["attempt"]
        path = provider.attempt_dir(root, attempt, sources)
        row = provider.reopen(root, path, attempt, findings, sources)
        spec = row["request"]
        require(row["status"] != "stale" and row["request_sha256"] == job["request_sha256"]
                and spec.get("operation", {}).get("lane") == lane and "repair_plan" in spec,
                "Reopen the current authorized repair attempt")
        grant, _, _ = provider.spending_scope(root, spec, findings, sources)
        stored = spec["repair_plan"]
        record = findings.repair_record(root, stored, "batch plan", sources)
        workspace = sources.local_path(root, ".skill-tree/art-2d/edits/" +
                                       sources.identity_key(record["edit"], "edit"), "edit workspace")
        plan = edit_plan(root, record["source"], workspace, images, pixels, findings, sources, outpaint)
        require(record["plan"] == plan and plan["mode"] == "repair" and plan["base"]["status"] == "accepted",
                "Repair groups require verified plans on an accepted parent")
        current = {k: plan[k] for k in ("base", "view", "brief", "revision")}
        if shared is None:
            shared, base = current, plan["base"]
            permission = spec["operation"]["authorization"]
        require(shared == current and permission == spec["operation"]["authorization"],
                "Use one accepted parent, budget, view, brief and destination revision")
        protection = plan["protection"]
        canvas = protection["canvas"]
        _, mask = pixels.read_mask(root, protection["mask"], "write permission", canvas, images, sources)
        writes = int.from_bytes(mask, "little")
        require(not union & writes, "Overlapping writes require a joint mask")
        proposal = plan["destination"].get("proposal")
        if proposal:
            _, authority = findings.repair_records(root, proposal, plan["repair"]["scope"], sources)
            # Every hole is a validated subset of these unmoved locks.
            for name, regions in authority["locks"].items():
                if name not in proposal["moves"]:
                    locked |= pixels.raster_regions(regions, canvas, sources)
        union |= writes
        require(not union & locked, "Review a joint mask before moving a protected feature")
        context = proposal["context"] if proposal else []
        area = writes | pixels.raster_regions(context, canvas, sources) | pixels.raster_regions(job["context"], canvas, sources)
        tags = {lane.casefold()}
        for name in ("semantic", "lighting", "occlusion"):
            require(isinstance(job[name], list) and all(map(sources.identifier, job[name])), "Name shared effects explicitly")
            tags.update(v.strip().casefold() for v in job[name])
        for other, (region, effects) in edges.items():
            require(not (region & area or tags & effects), f"Review a joint mask for {other} and {lane}")
        edges[lane] = area, tags
        fragment = job.get("fragment")
        image = spec["images"][0]
        images.repair_placement(plan, image.get("crop"), fragment, image["size"])
        selected[lane] = path, row, plan
    require(union.bit_count() < 8 * canvas[0] * canvas[1], "Keep protected pixels outside the repair union")

    if dispatch:
        def execute(item):
            path, row, _ = item
            if row["status"] == "prepared":
                prepared, _ = provider.prepared(root, path, row["attempt"], sources)
                require(prepared["request_sha256"] == row["request_sha256"], "Prepared attempt changed")
                row = provider.execute(root, path, prepared, images, findings, sources)
            return dict(status=row["status"], evidence=row["evidence"])

        with ThreadPoolExecutor(max_workers=min(len(jobs), grant["parallel"], 16)) as pool:
            return dict(attempts=dict(zip(selected, pool.map(execute, selected.values()))))

    facts, image = pixels.exact_input(root, base["image"], "accepted parent", images, sources)
    channels = images.PIXEL_CHANNELS[image["pixel_format"]]
    composed = image
    for i, (lane, (_, row, plan)) in enumerate(selected.items()):
        job = jobs[lane]
        output = job.get("output")
        require(row["status"] in ("succeeded", "rejected") and type(output) is int
                and 0 <= output < len(row["outcome"]["outputs"]), "Reconcile or retry before selecting exact outputs")
        result = row["outcome"]["outputs"][output]
        protection = plan["protection"]
        evidence = row["evidence"] | dict(plan=row["request"]["repair_plan"], image=result, mask=protection["mask"])
        if row["status"] == "rejected":
            approval = findings.repair_record(root, job.get("donor"), "rejected donor approval", sources)
            require(approval == dict(kind="owner-approval", scope={"region": lane}, parent=base["selection"],
                        rejection=row["evidence"]["reject"], image=result, mask=protection["mask"], revision=shared["revision"]),
                    "Approve the exact rejected donor region")
            evidence["donor"] = job["donor"]
        else:
            require("donor" not in job, "Use donor approval only for rejected outputs")
        provenance.update({f"{i}-{key}": pin for key, pin in evidence.items()})
        scope, mask, weights, _ = pixels.geometry(root, protection, facts, images, sources)
        other, patch = pixels.exact_input(root, result, "selected patch", images, sources)
        pixels.check_representation(facts, other, "Patch", sources)
        fragment = job.get("fragment")
        images.repair_placement(plan, row["request"]["images"][0].get("crop"), fragment, patch["size"])
        placement = images.candidate_placement(patch, scope, fragment)
        raw = pixels.composite(composed, patch, scope, mask, weights, placement, channels)
        composed = dict(image, pixels=raw)

    samples = union.to_bytes(canvas[0] * canvas[1], "little")
    mask = image_file(root, directory, "union", pixels.encode_png(
        {"pixel_format": "gray", "color_chunks": {}}, canvas, samples, 1, images), sources)
    protection = dict(mode="masked", canvas=canvas, mask=mask)
    protection["scope_sha256"] = pixels.geometry(root, protection, facts, images, sources)[3]
    export = image_file(root, directory, "assembly", pixels.encode_png(image, canvas, raw, channels, images), sources)
    plan = dict(shared, mode="batch", protection=protection, jobs=jobs, evidence=provenance)
    plan_path = directory / ("batch-" + identity(plan, sources) + ".json")
    sources.publish_record(plan_path, plan)
    stored = sources.file_pin(root, plan_path.relative_to(root).as_posix(), "assembly plan")
    candidate = dict(kind="2d-assembly", plan=stored, candidate=export, input=export,
                     provider_evidence=provenance, placement_confirmation=None)
    path = plan_path.with_suffix(".candidate.json")
    sources.publish_record(path, candidate)
    gate = dict(shared, mode="strict", base=base["image"], base_revision=base["selection"],
                base_approval=base["approval"], candidate=export, asset=base["selection"]["asset"],
                target_use=base["target_use"], plan_sha256=stored["sha256"], protection=protection)
    gate.update({k: request[k] for k in ("visual", "approval", "subject_review", "findings") if k in request})
    decision = review.review(root, gate, images, pixels, findings, sources, subject=subject, assembly=True)
    require(decision["pixel_protection"]["status"] == "passed", "Assembly drift beyond approved union")
    review_path = directory / ("review-" + identity(decision, sources) + ".json")
    sources.publish_record(review_path, decision)
    result = dict(decision, assembly=candidate)
    if decision["promotable"]:
        result["registered"] = register_promotion(root, plan, candidate, path, decision, review_path, sources)
    return result


def operate(root, request, modules, sources, *, subject=None):
    images, pixels, findings, review, provider, outpaint = modules
    action, edit = request.get("action"), request.get("edit")
    fields = {"dispatch": {"jobs"}, "assemble": {"jobs", "visual", "approval", "subject_review", "findings"},
              "feasibility": {"plan", "decision", "previous", "limit", "placement_confirmation"},
              "plan": {"spec"}, "compose": {"plan", "candidate", "provider", "fragment", "placement_confirmation"},
              "review": {"plan", "findings", "visual", "approval", "subject_review"}, "reopen": {"plan"}}
    sources.require(isinstance(action, str) and action in fields and sources.identifier(edit)
                    and request.keys() <= {"action", "edit"} | fields[action], "Select an exact edit operation")
    directory = sources.local_path(root, ".skill-tree/art-2d/edits/" + sources.identity_key(edit, "edit"), "edit workspace")
    if action in ("dispatch", "assemble"):
        return batch(root, request, directory, modules, sources, subject)
    if action == "feasibility":
        sources.require("plan" in request, "Select a repair proposal")
        return feasibility(root, request, directory, modules, sources)
    if action == "plan":
        spec = request.get("spec")
        sources.require(isinstance(spec, dict), "Provide the requested edit specification")
        plan = edit_plan(root, spec, directory, images, pixels, findings, sources, outpaint)
        record = {"kind": "2d-edit-plan", "edit": edit, "source": spec, "plan": plan}
        sources.publish_record(directory / "plan.json", record)
        return record | {"file": sources.file_pin(root, (directory / "plan.json").relative_to(root).as_posix(), "edit plan")}

    stored = request.get("plan")
    sources.require(isinstance(stored, dict) and isinstance(stored.get("path"), str)
                    and (stored["path"] == (directory / "plan.json").relative_to(root).as_posix()
                         or Path(stored["path"]).parent == directory.relative_to(root)
                         and Path(stored["path"]).name.startswith("revision-")),
                    "Select the exact stored edit plan pin")
    record = findings.json_record(root, stored, "edit plan", sources)
    plan = record["plan"]
    sources.require(record.get("kind") == "2d-edit-plan" and record.get("edit") == edit
                    and edit_plan(root, record["source"], directory, images, pixels, findings, sources, outpaint) == plan,
                    "The saved edit plan or its inputs changed")
    if "repair" in plan:
        findings.clearance(root, stored, record, sources, request.get("placement_confirmation"))
    result_path = directory / "candidate.json"
    mode = plan["mode"]
    if action == "compose":
        confirmation = request.get("placement_confirmation")
        if "description" in plan.get("destination", {}):
            decision = findings.json_record(root, confirmation, "owner placement confirmation", sources)
            sources.require(decision == {"kind": "owner-placement-confirmation", "edit": edit, "plan_sha256": stored["sha256"],
                            "mask_sha256": plan["protection"]["mask"]["sha256"]}, "Placement confirmation differs from the proposed mask")
        else:
            sources.require(confirmation is None, "Placement confirmation applies to a described destination")
        candidate = request.get("candidate")
        attempt = request.get("provider")
        fragment = request.get("fragment")
        if mode == "outpaint":
            sources.require(fragment is None, "Use a complete canvas for outpainting")
        provider_evidence = {}
        if mode == "insert":
            sources.require(candidate is None and attempt is None and fragment is None, "Insertion uses the selected whole donor object")
            candidate = insert_object(root, plan, directory, images, pixels, sources)
        else:
            sources.require((candidate is None) != (attempt is None), "Select one exact candidate file or provider output")
            if attempt is not None:
                candidate, provider_evidence = provider_output(
                    root, attempt, plan, stored, fragment, provider, images, findings, sources)
        input_path = findings.pinned(root, candidate, "candidate input", sources)
        repair_input(root, input_path, plan, attempt, provider, sources)
        artifact = {"kind": "2d-edit-candidate", "plan": stored, "input": candidate, "provider": attempt,
                    "provider_evidence": provider_evidence, "placement_confirmation": confirmation, "fragment": fragment}
        if mode == "broad":
            sources.require(fragment is None, "A broad candidate requires a full image")
            images.image(root, candidate, "broad candidate", sources)
            retained = sources.file_pin(root, input_path.relative_to(root).as_posix(), "broad candidate", retain=True)
            sources.require(retained["sha256"] == candidate["sha256"], "Broad candidate bytes changed")
            artifact["candidate"] = pin(retained)
        else:
            output = (directory / ("candidate-" + identity(artifact, sources) + ".png")).relative_to(root).as_posix()
            try:
                proof = pixels.operate(root, plan["protection"] | dict(action="compose", base=plan["base"]["image"],
                                       candidate=candidate, fragment=fragment, output=output), images, sources)
            except ValueError as error:
                if mode == "repair":
                    raise ValueError(f"review-mask: {error}") from error
                raise
            artifact.update(candidate=pin(proof["review"]["frame"]), protection=proof)
        sources.publish_record(result_path, artifact)
        return artifact

    candidate = sources.object_record(result_path.read_bytes(), "edit candidate")
    sources.require(candidate.get("kind") == "2d-edit-candidate" and candidate.get("plan") == stored,
                    "Stored candidate differs from the pinned plan")
    findings.pinned(root, candidate["candidate"], "stored candidate", sources)
    original = findings.pinned(root, candidate["input"], "original candidate", sources)
    repair_input(root, original, plan, candidate["provider"], provider, sources)
    if mode == "repair":
        inputs = {k: v for k, v in candidate.items() if k not in {"candidate", "protection"}}
        expected = directory / ("candidate-" + identity(inputs, sources) + ".png")
        sources.require(candidate["candidate"]["path"] == expected.relative_to(root).as_posix()
                        and candidate["protection"]["fragment"] == candidate["fragment"],
                        "Stored repair placement or inputs changed")
    if candidate["provider"] is not None:
        observed = provider_output(root, candidate["provider"], plan, stored, candidate["fragment"],
                                   provider, images, findings, sources)
        sources.require(observed == (candidate["input"], candidate["provider_evidence"]),
                        "The recorded provider output or execution evidence changed")
    if candidate["placement_confirmation"] is not None:
        findings.pinned(root, candidate["placement_confirmation"], "owner placement confirmation", sources)
    def verify_replay(report):
        # The independent export scan supplies the proof. Rebuild only the expected bytes.
        facts, base_image = pixels.exact_input(root, plan["base"]["image"], "base", images, sources)
        other, patch = pixels.exact_input(root, candidate["input"], "patch", images, sources)
        pixels.check_representation(facts, other, "Patch", sources)
        scope, mask, weights, _ = pixels.geometry(root, plan["protection"], facts, images, sources)
        placement = images.candidate_placement(patch, scope, candidate["fragment"])
        channels = images.PIXEL_CHANNELS[base_image["pixel_format"]]
        samples = pixels.composite(base_image, patch, scope, mask, weights, placement, channels)
        expected = pixels.encode_png(base_image, scope["canvas"], samples, channels, images)
        sources.require(report and report["preserved"] and report["scope"] == scope
                        and dict(report, candidate=pixels.pin(other), fragment=candidate["fragment"]) == candidate["protection"]
                        and pin(report["review"]["frame"]) == candidate["candidate"]
                        and sources.digest(expected) == candidate["candidate"]["sha256"],
                        "Repair export differs from the original composition")

    if action == "reopen" and mode == "repair":
        verify_replay(pixels.operate(root, plan["protection"] | dict(action="verify", base=plan["base"]["image"],
                                    export=candidate["candidate"]), images, sources))
    if action == "reopen":
        return candidate
    base = plan["base"]
    gate_input = {key: plan[key] for key in ("view", "brief", "revision")}
    gate_input.update(mode="broad" if mode == "broad" else "strict", asset=base["selection"]["asset"],
                      target_use=base["target_use"], base=base["image"], base_revision=base["selection"],
                      candidate=candidate["candidate"], plan_sha256=stored["sha256"])
    key = "change" if mode == "broad" else "protection"
    gate_input[key] = plan[key]
    gate_input.update({key: request[key] for key in ("findings", "visual", "approval", "subject_review") if key in request})
    if "approval" in base:
        gate_input["base_approval"] = base["approval"]
    decision = review.review(root, gate_input, images, pixels, findings, sources,
                             subject=subject, original=candidate["input"])
    if mode == "repair":
        verify_replay(decision["pixel_protection"].get("report"))
    if mode == "repair" and ("pixel-protection" in decision["blockers"]
                             or {"seam", "target"} & set(decision["visual"].get("failed", []))):
        decision["next_action"] = "review-mask"
    decision_path = directory / ("review-" + identity(decision, sources) + ".json")
    sources.publish_record(decision_path, decision)
    result = decision | {"review_file": sources.file_pin(root, decision_path.relative_to(root).as_posix(), "edit review")}
    if decision["promotable"]:
        result["registered"] = register_promotion(root, plan, candidate, result_path, decision, decision_path,
                                                  sources)
    return result


def repair_drawing(root, task, frame, view, revision, load, sources, *, planning=False):
    """Narrow an indexed Edit to a measured feature. Never promote a still separately."""
    modules = tuple(load("2d-" + name) for name in
                    ("images", "pixels", "findings", "art-review", "provider", "outpaint"))
    images, pixels, findings = modules[:3]
    require = sources.require
    box = next((o["region"] for o in frame["observations"] if o["id"] == task["track"] and o["visible"]), None)
    require(box is not None, "A repair requires a visible measured region")
    mode = "insert" if "donor" in task else "repair"
    spec = dict(mode=mode, base=task["base"], view=view, revision=revision, brief=revision,
                change_request=task["reason"], destination={"mask": task["mask"]})
    if "coverage" in task:
        require(mode == "repair", "Coverage applies only to drawing repairs")
        spec["coverage"] = task["coverage"]
    if "base_approval" in task:
        spec["base_approval"] = task["base_approval"]
    inputs = {k: task[k] for k in ("candidate", "provider", "fragment") if k in task}
    if mode == "insert":
        donor = task["donor"]
        indexed(root, donor["revision"], {"accepted"}, sources)
        record, _ = sources.read_revision(root, donor["revision"]["asset"], donor["revision"]["revision"])
        sources.verified_whole_approval(root, record, task.get("donor_approval"))
        spec.update(donor=donor, placement=task["placement"])
    planned = operate(root, dict(action="plan", edit=revision, spec=spec), modules, sources)
    plan = planned["plan"]
    require(plan["base"]["image"] == frame["image"], "The edit base differs from the rejected drawing")
    canvas = plan["protection"]["canvas"]
    _, mask = pixels.read_mask(root, task["mask"], "repair mask", canvas, images, sources)
    left, top, right, bottom = box
    require(all(not value or left <= i % canvas[0] < right and top <= i // canvas[0] < bottom
                for i, value in enumerate(mask)), "Mask outside the rejected feature")
    if planning:
        return planned
    result = operate(root, dict(action="compose", edit=revision, plan=planned["file"], **inputs), modules, sources)
    require(result["protection"]["preserved"], "Protected samples changed")
    return result


def object_repair(root, request, load, objects):
    """Assemble a clean site and destination effects without changing the registered revision."""
    sources, pixels, images = (load('2d-'+k) for k in ('sources', 'pixels', 'images'))
    require = sources.require
    require(set(request) <= {'step', 'source', 'old', 'plate', 'reconstruction', 'new', 'effect', 'allow',
                             'foreground', 'lock', 'conflicts', 'shared', 'reviewed', 'reference', 'probes'},
            'Unknown repair option')
    conflicts = request.get('conflicts', [])
    objects.names(conflicts)
    require(not conflicts, 'Resolve placement conflicts before repair: ' + ', '.join(conflicts))
    shared = objects.names(request.get('shared', []))
    require(shared == objects.names(request.get('reviewed', [])), 'Review all shared lighting dependencies')
    objects.pinned(root, request.get('source'))
    facts, base = pixels.exact_input(root, request['source'], 'source', images, sources)
    require(base['pixel_format'] == 'rgba', 'Use native RGBA for a repair')
    size = base['size']
    n = size[0]*size[1]

    def read(key):
        objects.pinned(root, request.get(key), key)
        meta, image = pixels.exact_input(root, request[key], key, images, sources)
        pixels.check_representation(facts, meta, key, sources)
        require(image['size'] == size, 'Match the native frame')
        return image

    def mask(key):
        if key not in request:
            return bytes(n)
        objects.pinned(root, request[key], key)
        return pixels.read_mask(root, request[key], key, size, images, sources)[1]

    old, new, allowed, locked, foreground = map(mask, ('old', 'new', 'allow', 'lock', 'foreground'))
    require(any(old) or any(new), 'Supply repair coverage')
    for i, (a, b) in enumerate(zip(old, new)):
        if a or b:
            require(allowed[i], 'Review and expand the permission mask before repair')
            require(not (locked[i] or foreground[i]), 'Coverage intersects protected pixels')
    scope = dict(canvas=size, base_offset=[0, 0])
    patch = 'plate' if 'plate' in request else 'reconstruction'
    current = base
    for coverage, key in [(old, patch), (new, 'effect')]:
        if any(coverage):
            data = pixels.composite(current, read(key), scope, coverage, None, [0, 0, *size, 0, 0], 4)
            current = dict(base, pixels=data)
    result = current['pixels']

    def differs(data, i):
        return result[4*i:4*i+4] != data[4*i:4*i+4]

    probes = request.get('probes', {})
    require(isinstance(probes, dict) and (not probes or 'reference' in request), 'Pin an expected comparison')
    if 'reference' in request:
        reference = read('reference')['pixels']
        for key, indices in probes.items():
            require(key in ('contact', 'reflection', 'seam', 'lighting') and isinstance(indices, list) and indices
                    and all(type(i) == int and 0 <= i < n for i in indices), 'Select native probe indices')
            require(not any(differs(reference, i) for i in indices), 'Review remaining ' + key + ' mismatch')
        require(result == reference, 'Review residual differences with the expected frame')
    outside = sum(differs(base['pixels'], i) for i in range(n) if not (old[i] or new[i]))
    require(not outside, 'Unexpected changes outside the repair')
    return dict(request=request, outside=outside, promoted=False, method=patch if any(old) else 'effect',
                review='reference matched' if 'reference' in request else 'inspect lighting and seams',
                output=pixels.object_export(root, load, base, result, 'repair'))


OBJECT_OPERATIONS = {'repair': object_repair}


def edit_objects(root, request, load, objects):
    """Assemble from immutable donors before offering an isolated revision for review."""
    sources, pixels, images = (load('2d-'+k) for k in ('sources', 'pixels', 'images'))
    require = sources.require
    require(set(request) <= {'step', 'intent', 'manifest', 'plate', 'donors', 'order', 'approved',
                             'allow', 'lock', 'foreground', 'shared'}, 'Use a separate transform or redraw preview')
    intent = request.get('intent')
    require(isinstance(intent, dict) and intent.get('step', 'plan') == 'plan', 'Supply a placement intent')
    plan = objects.operate(root, intent)
    edits = plan['edits']
    grouped = len(edits) > 1 or edits[0]['action'] == 'rearrange'
    require(not objects.names(request.get('shared', [])), 'Resolve shared shadows in a joint repair')
    if grouped:
        require(all(e['action'] == 'rearrange' for e in edits)
                and {e['id'] for e in edits} == {e['with'] for e in edits},
                'Select a complete swap or cycle of distinct occurrences')
        require(not any(e['effects'] for e in edits), 'Resolve shared effects before the group placement')
    require(all(e['exact'] for e in edits), 'Review resampling or redraw separately')
    inventory = {o['id']: o for o in plan['objects']}
    order = request.get('order')
    require(objects.names(order) == inventory.keys(), 'Review a complete depth order')
    links = []

    def linked(pin):
        objects.pinned(root, pin, 'object input')
        file = {k: pin[k] for k in ('path', 'sha256')}
        if file not in links:
            links.append(file)
        return file

    facts, base = pixels.exact_input(root, plan['source'], 'source', images, sources)
    require(facts['pixel_format'] == 'rgba', 'Use a native RGBA frame')
    width, height = size = base['size']
    n = width*height

    def image(pin, label):
        meta, data = pixels.exact_input(root, linked(pin), label, images, sources)
        pixels.check_representation(facts, meta, label, sources)
        return data

    def mask(pin, canvas=size):
        return pixels.read_mask(root, linked(pin), 'object mask', canvas, images, sources)[1]

    allow = mask(request.get('allow'))
    foreground = mask(request['foreground']) if 'foreground' in request else bytes(n)
    locks = mask(request['lock']) if 'lock' in request else bytes(n)
    require(set(foreground) <= {0, 255}, 'Use an opaque foreground mask')
    permitted = bytes(a if not lock else 0 for a, lock in zip(allow, locks))
    if 'manifest' in request:
        require(not {'donors', 'plate'}.intersection(request), 'Select one source for layers')
        saved = sources.layers(root, dict(step='layers', manifest=linked(request['manifest'])), load, objects)
        require(saved['exact'] and saved['source']['sha256'] == facts['sha256']
                and saved['revision'] == plan['revision'], 'Select the original verified composition')
        rows, plate = saved['layers'], saved['plate']
        require(saved['order'] == order, 'Resolve shared effects or changed layer order before editing')
    else:
        rows, plate = request.get('donors'), request.get('plate')
    require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), 'Select pinned donors')
    require(objects.names([row.get('id') for row in rows]) == inventory.keys(), 'Match donors to occurrences')
    donors = {}
    for row in rows:
        key = row['id']
        asset = image(row.get('image'), 'donor')
        w, h = asset['size']
        x, y = objects.vector(row.get('at'), 2, 'donor origin', True)
        ax, ay = objects.vector(row.get('anchor'), 2, 'donor anchor', True)
        require([x+ax, y+ay] == inventory[key]['anchor'] and [w, h] == inventory[key]['size']
                and 0 <= x <= width-w and 0 <= y <= height-h and 0 <= ax < w and 0 <= ay < h,
                'Match source anchor and donor bounds')
        alpha = asset['pixels'][3::4]
        if 'mask' in row:
            alpha = bytes((a*b+127)//255 for a, b in zip(alpha, mask(row['mask'], [w, h])))
        require(any(alpha), 'Select a visible donor')
        if 'manifest' not in request:
            require(set(alpha) <= {0, 255}, 'Separate mixed edge reconstruction from an exact move')
            for i, a in enumerate(alpha):
                j = (y+i//w)*width+x+i%w
                if a and not foreground[j]:
                    require(asset['pixels'][4*i:4*i+4] == base['pixels'][4*j:4*j+4], 'Donor differs from source')
        donors[key] = (asset, alpha, ax, ay)
    cleanup = bytearray(n)
    placements = []
    for edit in edits:
        key = edit['id']
        original, alpha, ax, ay = donors[key]
        w, h = original['size']
        if edit['action'] != 'copy':
            x, y = edit['origin']
            for i, a in enumerate(alpha):
                j = (y-ay+i//w)*width+x-ax+i%w
                if a and not foreground[j]:
                    require(permitted[j], 'Cleanup outside scope')
                    cleanup[j] = 255
        if edit['action'] == 'delete':
            continue
        donor = key
        if edit['action'] == 'replace':
            donor = edit['with']
            pin = next(r['image'] for r in rows if r['id'] == donor)
            require(pin['sha256'] in objects.names(request.get('approved', [])), 'Replacement needs donor approval')
        asset, alpha, ax, ay = donors[donor]
        x, y = edit['target']
        placements.append((order.index(key), donor, [x-ax, y-ay]))
    if grouped:
        moving = {key for _, key, _ in placements}
        # Restore the union once. Rebuild untouched layers only where the union intersects them.
        for _, key, (x, y) in placements:
            asset, alpha, _, _ = donors[key]
            w, h = asset['size']
            require(0 <= x <= width-w and 0 <= y <= height-h, 'Placement would clip')
            for i, a in enumerate(alpha):
                j = (y+i//w)*width+x+i%w
                if a and not foreground[j]:
                    require(permitted[j], 'Placement outside scope')
                    cleanup[j] = 255
        for key in inventory.keys() - moving:
            asset, alpha, ax, ay = donors[key]
            x, y = inventory[key]['anchor']
            w = asset['size'][0]
            cut = bytes(a if cleanup[(y-ay+i//w)*width+x-ax+i%w] else 0 for i, a in enumerate(alpha))
            if any(cut):
                donors[key] = (asset, cut, ax, ay)
                placements.append((order.index(key), key, [x-ax, y-ay]))
    if any(cleanup):
        background = image(plate, 'clean plate')
        require(background['size'] == size, 'Match the original plate')
        result = pixels.composite(base, background, dict(canvas=size, base_offset=[0, 0]),
                                  cleanup, None, [0, 0, width, height, 0, 0], 4)
    else:
        result = bytearray(base['pixels'])
    for _, key, origin in sorted(placements):
        asset, alpha, _, _ = donors[key]
        stamp(result, 4, size, asset, 4, alpha, (0, 0, *asset['size']),
              dict(origin=origin, size=asset['size'], rotation=0), permitted, foreground, sources)
    output = pixels.object_export(root, load, base, result, 'placement')
    record = sources.local_path(root, sources.INDEX + '/objects/' + objects.digest(request) + '.json', 'provenance')
    sources.publish_record(record, request)
    preview = dict(step='preview', intent=intent, order=order, links=links,
                   outputs=[output, sources.file_pin(root, record.relative_to(root).as_posix(), 'provenance')])
    review = objects.operate(root, preview)
    return dict(preview=preview, digest=review['digest'], output=output, promoted=False, bounds=review['bounds'])


OBJECT_OPERATIONS['edit'] = edit_objects


def reveal(root, job, load, objects):
    """Expose the previously hidden subset of a translated subject on a clean plate."""
    sources, pixels, images = (load('2d-'+k) for k in ('sources', 'pixels', 'images'))
    require = sources.require
    require(set(job) <= {'step', 'intent', 'plate', 'silhouette', 'foreground', 'allow', 'lock',
                         'layer', 'reference', 'approval', 'inference', 'consent'}, 'Unknown reveal input')
    intent = job.get('intent')
    require(isinstance(intent, dict) and intent.get('step', 'plan') == 'plan', 'Supply a placement intent')
    plan = objects.operate(root, intent)
    require(len(plan['edits']) == 1 and len(plan['objects']) == 1, 'Select one subject')
    edit, subject = plan['edits'][0], plan['objects'][0]
    require(edit['action'] == 'move' and edit['exact'] and not edit['effects'], 'Select an exact move')
    facts, base = pixels.exact_input(root, plan['source'], 'source', images, sources)
    require(base['pixel_format'] == 'rgba', 'Use native RGBA plates')
    width, height = base['size']
    w, h = subject['size']
    x, y = edit['origin']
    u, v = edit['target']
    require(0 <= min(x, u) and max(x, u)+w <= width and 0 <= min(y, v) and max(y, v)+h <= height,
            'Keep the top left anchor and whole subject in bounds')
    links = []

    def linked(pin, label):
        objects.pinned(root, pin, label)
        links.append(pin)
        return pin

    def image(pin, label, size):
        meta, decoded = pixels.exact_input(root, linked(pin, label), label, images, sources)
        pixels.check_representation(facts, meta, label, sources)
        require(decoded['size'] == size, 'Align the '+label)
        return decoded['pixels']

    def mask(key, size):
        return pixels.read_mask(root, linked(job.get(key), key), key, size, images, sources)[1]

    plate = image(job.get('plate'), 'plate', base['size'])
    front, allow = (mask(k, base['size']) for k in ('foreground', 'allow'))
    lock = mask('lock', base['size']) if 'lock' in job else bytes(len(front))
    require(set(front) <= {0, 255}, 'Mark opaque foreground coverage')
    shape = mask('silhouette', [w, h])
    require(any(shape), 'Select a subject silhouette')
    methods = set(job) & {'reference', 'layer', 'inference'}
    require(len(methods) <= 1, 'Select one recovery method')
    method = next(iter(methods), None)
    permission = objects.digest({k: val for k, val in job.items() if k not in ('consent', 'approval')})
    donor = None
    require(('consent' not in job or method == 'inference') and ('approval' not in job or method == 'reference'),
            'Bind permission to one method')
    if method:
        selected = job[method]
        require(isinstance(selected, dict) and selected.get('id') == edit['id']
                and selected.get('revision') == plan['revision'], 'Match subject identity and revision')
        donor = image(selected.get('image'), method, [w, h])
        if method == 'reference':
            require(job.get('approval') == permission, 'Bind reference approval to the current reveal digest '+permission)
        if method == 'inference':
            if 'consent' in job:
                require(job['consent'] == permission, 'Refresh inference consent')
            else:
                donor = None
    maps = {k: bytearray(w*h) for k in ('observed', 'recovered', 'inferred', 'unresolved')}
    canvas = bytearray(base['pixels'])
    stamps = []
    matched = 0
    for i, alpha in enumerate(shape):
        if not alpha:
            continue
        a = (y+i//w)*width+x+i%w
        b = (v+i//w)*width+u+i%w
        visible = base['pixels'][4*a:4*a+4]
        sample = donor[4*i:4*i+4] if donor else None
        if not front[a]:
            require(allow[a] == 255 and not lock[a], 'Cleanup outside scope or locked')
            canvas[4*a:4*a+4] = plate[4*a:4*a+4]
            if sample and method != 'inference':
                check = bytearray(plate[4*a:4*a+4])
                sources.over_rgba(check, 0, sample)
                require(sample[3] == alpha and check == visible, 'Visible texture conflicts with donor identity')
                matched += 1
            if alpha == 255:
                sample = visible
            elif method != 'layer':
                sample = None
        if front[b]:
            continue
        require(allow[b] == 255 and not lock[b], 'Destination outside scope or locked')
        if not sample or sample[3] != alpha:
            maps['unresolved'][i] = 255
            continue
        label = 'observed' if not front[a] else 'inferred' if method == 'inference' else 'recovered'
        maps[label][i] = 255
        stamps.append((b, sample))
    counts = {k: raw.count(255) for k, raw in maps.items()}
    require(sum(counts.values()), 'The entire subject remains hidden')
    require(not counts['recovered'] or matched, 'No visible sample confirms donor identity')
    masks = {k: pixels.object_export(root, load, dict(base, size=[w, h]), m, k, True) for k, m in maps.items()}
    result = dict(counts=counts, maps=masks, permission=permission, promoted=False)
    if counts['unresolved']:
        return dict(result, status='review')
    for b, sample in stamps:
        sources.over_rgba(canvas, 4*b, sample)
    output = pixels.object_export(root, load, base, canvas, 'reveal')
    record = sources.local_path(root, sources.INDEX+'/objects/'+objects.digest(job)+'.json', 'reveal')
    sources.publish_record(record, dict(job=job, maps=masks, counts=counts))
    metadata = sources.file_pin(root, record.relative_to(root).as_posix(), 'provenance')
    preview = dict(step='preview', intent=intent, order=[edit['id']], links=links,
                   uncertain=['inferred'] if counts['inferred'] else [], outputs=[output, metadata, *masks.values()])
    review = objects.operate(root, preview)
    return dict(result, preview=preview, digest=review['digest'], output=output, status='preview')


OBJECT_OPERATIONS['reveal'] = reveal
