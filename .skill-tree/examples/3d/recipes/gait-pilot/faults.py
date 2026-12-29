"""Recompute the first fault from the observations, then open the predeclared labels."""
import csv
from fractions import Fraction
from math import dist, isfinite
from pathlib import Path
import json
import runpy
import subprocess
import sys
import time
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
base = runpy.run_path(str(HERE/"verify.py"))
read, digest, require = (base[k] for k in ("read", "digest", "require"))
VIEWS, FEET, SCRIPTS = (base[k] for k in ("VIEWS", "FEET", "SCRIPTS"))
FROZEN = "2467cd40cdacef0a50336e7091df9ca2192aa285904111ffba342f2afd2d71dd"


def track_fault(result):
    issues = result["findings"]
    require(result["technical"] == ("blocked" if issues else "pass"), "Inconsistent review")
    if issues:
        issue = min(issues, key=lambda x: x["pair"][1])
        return ["tracks", issue["view"], issue["track"], issue["pair"][1], issue["kind"]]


def phase_fault(issue, fps):
    if issue is not None:
        frame = Fraction(issue["interval"][1])*fps
        return [issue["stage"], issue["view"], issue["marker"], float(frame), issue["reason"]]


def runtime_fault(rows, reference):
    require(len(rows) == 100 and len(reference) == 25, "Incomplete runtime")
    first = None
    for i, row in enumerate(rows):
        frame, foot = divmod(i, 4)
        paw = FEET[foot]
        require(int(row["frame"]) == frame and row["paw"] == paw and int(row["points"]) == 65, "Pad order")
        t, root, world, *xyz = [float(row[k]) for k in ("normalized", "rootX", "worldX", "x", "y", "z")]
        target = reference[frame]["markers"][paw]
        require(all(isfinite(v) for v in (t, root, world, *xyz, *target)), "Invalid runtime sample")
        require(abs(root+.183*frame/24) < .00001 and abs(root+xyz[0]-world) < .00001, "Unmatched travel")
        if first is None and (abs(t-frame/24) > .00001 or dist(target, xyz) > .002):
            first = ["unity", "all", paw, frame, "playback"]
    return first


def score(report):
    require(digest(HERE/"expected.json") == report["labels"] == FROZEN, "Changed labels")
    expected = read(HERE/"expected.json")
    cases = report["cases"]
    require(cases.keys() == expected.keys(), "Incomplete experiment")
    counts = dict(detected=0, clean=0, false_alarms=0, missed=0)
    for name, result in cases.items():
        seconds = result["seconds"]
        require(result["verified"] is True and type(seconds) in (float, int) and isfinite(seconds)
                and seconds > 0 and result["after"] is None, "Unverified or unrepaired " + name)
        first = result["first"]
        if first == expected[name]:
            counts["clean" if first is None else "detected"] += 1
        else:
            counts["missed"] += int(expected[name] is not None)
            counts["false_alarms"] += int(first is not None)
    require(not counts["missed"] and not counts["false_alarms"], str(counts))
    return counts


def tracks(master, folder, case):
    issues = []
    for view in VIEWS:
        d = folder/view
        request = read(d/"pads-input.json")
        frames = request["sequence"]["frames"]
        lane = "tail" if case == "tail" else "ink"
        require(len(frames) == 24 and request["sequence"]["view"] == view, "Wrong sequence")
        original = read(master/"sprites"/view/"pads-input.json")["sequence"]["frames"]
        captures = read(d/"capture.json")["records"]
        require(len(captures) == 24, "Missing independent observations")
        for i, frame in enumerate(frames):
            require(frame["image"]["sha256"] == digest(master/lane/view/f"{i:02}.png")
                    and Fraction(frame["time"]) == Fraction(i, 24), "Stale exposure")
            obs = {o["id"]: o for o in frame["observations"]}
            require(set(obs) == set(FEET) and len(frame["observations"]) == 4, "Missing paw")
            if view == "front-three-quarter" and 1 <= i <= 7:
                require(obs["RF"]["visible"] == (i in (1, 7)), "Hidden return")
            captured = captures[i]["observations"]
            require(captures[i]["image"] == frame["image"] and
                    (lane == "tail" or captured == original[i]["observations"]), "Capture mismatch")
            expected = list(captured)
            if folder.name == "before":
                if (case, view, i) == ("swap", "side", 14):
                    expected[:2] = [dict(captured[1], id="LF"), dict(captured[0], id="RF")]
                if (case, view, i) == ("return", "front-three-quarter", 7):
                    expected[1] = dict(captured[1], attachment="LF-pad")
            require(frame["observations"] == expected, "Wrong injection or unrelated change")
        run = subprocess.run([sys.executable, "-B", str(SCRIPTS/"2d-workflow.py"), str(d),
                              "--review-sequence", "--input", str(d/"pads-input.json")],
                             capture_output=True, check=True)
        result = json.loads(run.stdout)
        require(result == read(d/"pads-output.json") and result["observed"] == 24, "Different track evidence")
        issue = track_fault(result)
        if issue:
            require(all(x["kind"] == issue[4] and x["pair"][1] == issue[3] and x["track"] in ("LF", "RF")
                        for x in result["findings"]), "Additional alarm")
            issues.append(issue)
    require(len(issues) <= 1, "Second camera alarm")
    return min(issues, key=lambda i: i[3], default=None)


def seam(master, folder):
    # Pre-export gate. Never bind a broken closing pose to the approved FBX.
    stage = runpy.run_path(str(SCRIPTS/"3d-stages.py"))
    compare = stage["reference_resource"]("2d-playback").compare_phase_takes
    manifest = read(master/"phases.json")
    spec = read(master/"transfer/scope.json")["requirements"]
    take = read(master/"transfer/observed.json")["clips"]["walk"]
    receipt = read(folder/"receipt.json")
    require(receipt["blend"] == digest(folder/"walk.blend") and receipt["samples"] == digest(folder/"samples.json")
            and receipt["action"] == take["takes"]["baked"]["action"], "Unmatched samples")
    rows = read(folder/"samples.json")
    require(len(rows) == 97, "Incomplete quarter frames")
    for i, (new, row) in enumerate(zip(rows, take["takes"]["baked"]["samples"])):
        require(new["frame"] == i/4, "Reordered exposure")
        row.update(markers=new["markers"], visible={view: {k: new["visible"][view][k] for k in points}
                                                   for view, points in row["visible"].items()})
    return phase_fault(compare(manifest, take, spec["clips"]["walk"]["max-slip-m"],
                               spec["temporal-review"]["ranges"]["walk"], stage["digest"],
                               spec["motion-contracts"]["walk"]["travel-m"]), 24)


def runtime(master, folder):
    launch = read(folder.parent/("launch-"+folder.name.split("-")[-1]+".json"))
    cases = ElementTree.parse(folder/"result.xml").findall(".//test-case")
    require(launch["exit_code"] == 0 and launch["test"] == digest(folder/"source.cs")
            and len(cases) == 1 and cases[0].get("fullname") == "R017Walk.Capture"
            and cases[0].get("result") == "Passed"
            and "Direct clip Walk seconds 1 Hz 24" in (folder/"runtime.txt").read_text(), "Missing runtime")
    for view in (*VIEWS, "underside"):
        changed = [i for i in range(25) if digest(folder/view/f"{i:02}.png") !=
                   digest(master/"unity/take-5"/view/f"{i:02}.png")]
        require(changed == ([12] if folder.name == "take-1" else []), "Unmatched runtime images")
    with (folder/"trace.csv").open() as stream:
        return runtime_fault(list(csv.DictReader(stream)), read(master/"blender/baked/samples.json")[::4])


def replay(master, root):
    scans = {}
    for case in ("swap", "return", "occlusion", "tail", "seam", "delay"):
        start = time.monotonic()
        if case == "seam":
            first = seam(master, root/"blender/before")
        elif case == "delay":
            first = runtime(master, root/"unity/take-1")
        else:
            folder = root/"tracks"/case
            first = tracks(master, folder/"before" if case in ("swap", "return") else folder, case)
        elapsed = time.monotonic()-start
        after = None
        if case in ("swap", "return"):
            after = tracks(master, folder/"after", case)
        elif case == "seam":
            after = seam(master, root/"blender/after")
        elif case == "delay":
            after = runtime(master, root/"unity/take-2")
        scans[case] = dict(first=first, after=after, seconds=elapsed, verified=True)
    return scans


def verify_faults(master, root):
    report = read(HERE/"fault-results.json")
    counts = score(report)
    require(digest(root/"expected.json") == FROZEN and digest(root/"captures.json") == report["captures"],
            "Unmatched capture index")
    for name, stamp in read(root/"captures.json").items():
        path = (root/name).resolve(strict=True)
        require(path.is_relative_to(root.resolve()) and digest(path) == stamp, "Stale evidence " + name)
    base["verify"](master)
    require(digest(root/"blender/after/walk.blend") == digest(master/"blender/baked/walk.blend")
            and digest(root/"unity/take-2/source.cs") == digest(master/"unity/take-5/source.cs")
            and read(root/"unity/summary.json")["fbx_sha256"] == digest(master/"blender/baked/walk.fbx"),
            "Incorrect repair or different source")
    summary = read(root/"blender/summary.json")
    for take in ("before", "after"):
        changes = [96] if take == "before" else []
        rows = read(root/"blender"/take/"samples.json")
        original = read(master/"blender/baked/samples.json")
        require([i for i, pair in enumerate(zip(rows, original)) if pair[0] != pair[1]] == changes
                and summary[take]["changed_samples"] == changes, "Unexpected Blender samples")
    require(score(dict(report, cases=replay(master, root))) == counts, "Different results")
    return counts


if __name__ == "__main__":
    print(json.dumps(verify_faults(Path(sys.argv[1]), Path(sys.argv[2]))))
