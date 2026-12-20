"""Compare declared art observations and report unsupported measurements."""

import math


TRAITS = {"face", "landmarks", "silhouette", "clothing", "materials", "asymmetry"}
CONDITIONS = ("camera", "light", "scale", "pose")


def traits(value, sources):
    return (isinstance(value, dict) and TRAITS <= value.keys()
            and all(sources.identifier(key) and sources.identifier(text) for key, text in value.items()))


def operate(root, request, provider, images, findings, sources):
    identities, panels = request.get("identities"), request.get("panels")
    target = request.get("target_camera")
    sources.require(request.keys() <= {"identities", "panels", "target_camera"}
                    and ("target_camera" not in request or sources.identifier(target))
                    and isinstance(identities, dict) and identities and isinstance(panels, list) and len(panels) >= 2,
                    "Supply a series of images, expected identities and an optional target camera")
    faces = set()
    for name, expected in identities.items():
        sources.require(sources.identifier(name) and traits(expected, sources) and expected["face"] not in faces,
                        "Each identity requires complete traits and a distinct facial cue")
        faces.add(expected["face"])

    reference = None
    states = {}
    reviewed, covered, samples = [], set(), set()
    for panel in panels:
        fields = {"identity", "state", "image", "observed", "changes", *CONDITIONS}
        sources.require(isinstance(panel, dict) and set(panel) == fields
                        and all(sources.identifier(panel[k]) for k in ("identity", "state", "camera", "pose", "light"))
                        and panel["identity"] in identities and type(panel["scale"]) in (int, float)
                        and panel["scale"] > 0 and (type(panel["scale"]) is int or math.isfinite(panel["scale"])),
                        "Declare the identity, state and comparison conditions for each panel")
        name, changes, observed = panel["identity"], panel["changes"], panel["observed"]
        original = identities[name]
        sources.require(isinstance(changes, dict) and changes.keys() <= original.keys() - {"face", "landmarks"}
                        and all(sources.identifier(value) and original[key] != value for key, value in changes.items())
                        and traits(observed, sources) and observed.keys() == original.keys(),
                        "State changes must preserve identity. Observe each declared property")
        state = (name, panel["state"])
        sources.require(states.setdefault(state, changes) == changes,
                        "Use the same intended properties across views of one state")
        findings.pinned(root, panel["image"], "series panel", sources)
        facts, image = images.image(root, panel["image"], "series panel", sources)
        key = (tuple(facts["size"]), facts["pixel_format"], sources.digest(image["pixels"]))
        sources.require(key not in samples, "Provide separate views instead of repeating an image")
        samples.add(key)
        covered.add(name)
        conditions = {k: panel[k] for k in CONDITIONS} | {"size": facts["size"]}
        if reference is None:
            reference = conditions
        unmatched = [k for k in reference if conditions[k] != reference[k]]
        if "pose" not in unmatched and panel["pose"] != "neutral":
            unmatched.append("pose")
        expected = original | changes
        drift = sorted(k for k in expected if observed[k] != expected[k] and (k != "landmarks" or not unmatched))
        reviewed.append({"identity": name, "state": panel["state"], "drift": drift, "unmatched": unmatched,
                         "measurable": not unmatched, "target_matched": target is None or panel["camera"] == target})
    sources.require(covered == identities.keys(), "Provide a panel for every declared identity")
    unresolved = any(row["unmatched"] or not row["target_matched"] for row in reviewed)
    status = "drift" if any(row["drift"] for row in reviewed) else "unresolved" if unresolved else "consistent"
    return {"kind": "2d-series", "status": status, "panels": reviewed, "observations": request}
