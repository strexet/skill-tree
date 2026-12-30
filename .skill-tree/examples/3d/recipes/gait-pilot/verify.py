"""Reopen the measured gait on disk. A portable receipt does not authorize or qualify a host."""
from datetime import datetime
from fractions import Fraction
import re
from hashlib import sha256
import json
from math import dist, isfinite
from pathlib import Path
import runpy
import subprocess
import sys
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[3] / "common/scripts"
VIEWS = ("side", "front-three-quarter")
FEET = ("LF", "RF", "LH", "RH")
LANES = ("ink", "blender/authored", "blender/baked", "unity", "unity/catalog", "tail")
PHASES = "35d9e7cc78fe740d44f886829388e076ad6be58de613489087796bc2e9f39270"


def require(condition, label):
    if not condition:
        raise ValueError(label)


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open("rb") as stream:
        return sha256(stream.read()).hexdigest()


def validate_alignment(report):
    for view in (*VIEWS, "underside"):
        check = report[view]
        require(check["seam"] < 500 and len(check["neighbors"]) == 24 and min(check["neighbors"]) > 500,
                f"Frozen frame or discontinuous seam in {view}")
        if view in VIEWS:
            keys = check["keys"]
            require(len(keys) == 8 and all(x["key"] == x["nearest"] == 3*i
                    and x["best"] == x["difference"] < 500 for i, x in enumerate(keys)), f"Delayed capture in {view}")


def measure(rows, count, phases, support):
    require(len(rows) == count + 1 and count in (24, 96), "Exposure count and diagnostic endpoint")
    points = []
    for i, row in enumerate(rows):
        require(row["frame"] == i * 24/count, "Sample order")
        xyz = row["markers"]
        for name in FEET:
            require(len(xyz[name]) == 3 and all(type(x) in (float, int) and isfinite(x) for x in xyz[name]),
                    "Nonfinite or missing pad")
        points.append(xyz)
    seam = max(dist(points[-1][k], points[0][k]) for k in FEET)
    require(seam <= .002, "Loop seam")
    require(support["steps"] == 128 and support["distance"] == .183, "Unbound trajectory")
    slip = height = pose = 0
    for name in FEET:
        interval, = support["intervals"][name]
        indices = [i for i in range(2*count)
                   if interval["start"] <= Fraction(i*128, count) <= interval["start"]+interval["length"]-1]
        require(len(indices) >= 3, "Incomplete support interval")
        ground = []
        for i in indices:
            x, y, z = points[i % count][name]
            ground.append((x - .183*i/count, z))
            height = max(height, abs(y))
        slip = max(slip, max(dist(ground[0], p) for p in ground))
        for i, phase in enumerate(phases):
            j = i*count//8
            require((name in phase["contacts"]) == (j in indices or j+count in indices), "Support order")
            pose = max(pose, dist(points[j][name], phase["pose"]["markers"][name]))
    require(height <= .002 and slip <= .0035 and pose <= .002, "Ground, slide or phase")
    return dict(samples=count+1, slide_mm=slip*1000, height_mm=height*1000, pose_mm=pose*1000, seam_mm=seam*1000)


def inspect_receipt(record):
    """Check portable observations only. No local execution claim."""
    require(record["manifest"] == PHASES and record["fps"] == 24 and record["seconds"] == 1, "Clock or revision")
    require(set(record["lanes"]) == set(LANES), "Missing target")
    for lane, data in record["lanes"].items():
        require(data["samples"] == (97 if lane.startswith("blender/") else 25), "Wrong sample count")
        for field, limit in (("slide_mm", 3.5), ("height_mm", 2), ("seam_mm", 2), ("pose_mm", 2)):
            require(0 <= data[field] <= limit, lane + " " + field)
        for view in VIEWS:
            hashes = data["frames"][view]
            require(len(hashes) == len(set(hashes)) == 24, "Missing or duplicate frame")
    for view in VIEWS:
        require(record["lanes"]["ink"]["frames"][view][::3] == record["keys"][view], "Approved keys")
        require(record["sprites"][view] == record["lanes"]["ink"]["frames"][view], "Sprite reconstruction")
        require(record["lanes"]["tail"]["frames"][view] != record["sprites"][view], "Missing variant")
        for stage in ("unity", "baked"):
            ranking = record["silhouettes"][view][stage]
            require(len(ranking) == 24 and all(
                best[0] == i and best[1] < min(500, other[1])
                for i, (best, other) in enumerate(ranking)), "Silhouette timing or ambiguous match")
    require(0 <= record["max_transfer_mm"] <= 2, "Native transfer")
    validate_alignment(record["alignment"])


def utc(value):
    date = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(date.tzinfo is not None, "Missing launch time zone")
    return date.timestamp()


def classify_launch(launch, log, xml, capture_times=()):
    start = launch["started"]
    end = start + launch["elapsed"]
    require(isfinite(start) and isfinite(end) and start < end, "Invalid launch window")
    warnings = re.findall(r"ILPPTrigger: Can't find file [^\s]*ilpp\.sock-[\w-]+", log)
    if xml is None:
        return "startup-interrupted" if len(warnings) >= 2 else "missing-result"
    run = ElementTree.fromstring(xml)
    cases = run.findall(".//test-case")
    require(run.tag == "test-run" and run.get("total") == "1" and len(cases) == 1
            and cases[0].get("fullname") == "R017Walk.Capture", "Wrong Play Mode result")
    case = cases[0]
    require(start-1 <= utc(case.get("start-time")) <= utc(case.get("end-time")) <= end,
            "Stale XML result")
    if run.get("result") != "Passed" or case.get("result") != "Passed" or launch["exit_code"] != 0:
        return "test-failed"
    require(all(start <= stamp <= end for stamp in capture_times), "Stale capture")
    return "passed-with-warning" if warnings else "passed"


def verify_launch(unity, item, receipt=None):
    k = item["attempt"]
    launch = unity/f"launch-{k}.json"
    require(digest(launch) == item["receipt"], "Stale launch")
    data = read(launch)
    folder = unity/f"take-{k}"
    args = data["args"]
    log_file = folder/"unity.log"
    xml = folder/"result.xml"
    require(data["attempt"] == k and data["exit_code"] == item["status"]
            and data["test"] == digest(folder/"source.cs")
            and Path(data["environment"]["GAIT_RECEIVER_OUT"]).name == folder.name
            and Path(args[args.index("-logFile")+1]).parts[-2:] == (folder.name, log_file.name)
            and Path(args[args.index("-testResults")+1]).parts[-2:] == (folder.name, xml.name),
            "Wrong launch or output directory")
    pins = item["evidence"]
    for path in (log_file, xml, folder/"trace.csv"):
        key = f"{folder.name}/{path.name}"
        if path.exists() or key in pins:
            require(pins.get(key) == digest(path), "Changed launch evidence")
    log = log_file.read_text(encoding="utf-8", errors="replace")
    date = re.search(r"^Date:\s+(\S+)", log, re.M)
    require(date and data["started"]-1 <= utc(date[1]) <= data["started"]+data["elapsed"]
            and "COMMAND LINE ARGUMENTS:\n"+"\n".join(args[3:]) in log, "Stale Editor log")
    status = classify_launch(data, log, xml.read_bytes() if xml.exists() else None)
    if status.startswith("passed"):
        require("Saving results to: "+args[args.index("-testResults")+1] in log
                and "Test run completed. Exiting with code 0 " in log, "Missing current test completion")
        frames = [folder/view/f"{i:02}.png" for view in (*VIEWS, "underside") for i in range(25)]
        require((folder/"trace.csv").is_file() and all(path.is_file() for path in frames), "Missing capture")
        if receipt is not None:
            require(receipt["launch"] == data and receipt["attempt"] == k and all(
                digest(path) == receipt["pins"][path.relative_to(folder).as_posix()] for path in frames),
                "Stale capture identity")
        classify_launch(data, log, xml.read_bytes(), [p.stat().st_mtime for p in frames+[folder/"trace.csv"]])
    return status


def verify(root):
    root = root.resolve(strict=True)
    record = read(HERE / "receipt.json")
    inspect_receipt(record)
    require(digest(root/"bundle.json") == record["bundle"], "Changed capture index")
    bundle = read(root/"bundle.json")
    for item, expected in bundle["files"].items():
        path = (root/item).resolve(strict=True)
        require(path.is_relative_to(root) and digest(path) == expected, f"Changed capture {item}")
    require(digest(root/"phases.json") == PHASES, "Phase revision")
    phases = read(root/"phases.json")
    require([p["time"] for p in phases["phases"]] == [str(Fraction(i, 8)) for i in range(8)], "Phase times")
    support = read(root/"support.json")
    for lane in LANES:
        folder = root/lane
        count = 96 if lane.startswith("blender/") else 24
        stats = measure(read(folder/"samples.json"), count, phases["phases"], support)
        for metric, actual in stats.items():
            require(abs(record["lanes"][lane][metric]-actual) < 1e-8, f"Changed measurement {metric}")
        for view in VIEWS:
            require([digest(folder/view/f"{i:02}.png") for i in range(24)] == record["lanes"][lane]["frames"][view],
                    "Capture order")
    for view in VIEWS:
        registration = read(root/"observer/registration.json")[view]
        for lane in ("baked", "unity"):
            require(registration[lane] == record["silhouettes"][view][lane], "Camera registration")
    baked = read(root/"blender/baked/samples.json")[::4]
    runtime_rows = read(root/"unity/samples.json")
    transfer = max(dist(a["markers"][name], b["markers"][name]) for a, b in zip(baked, runtime_rows)
                   for name in FEET)
    require(abs(transfer*1000 - record["max_transfer_mm"]) < 1e-8, "Changed transfer measurements")
    engine = runpy.run_path(str(SCRIPTS/"3d-stages.py"))
    proof = read(root/"transfer/verified.json")
    scope = read(root/"transfer/scope.json")
    approved = engine["motion_sources"](root, phases["asset"], scope, False)
    attempt = {"id": proof["attempt"], "packet": {"motion-evidence": approved, "requirements": scope["requirements"]}}
    engine["load_pins"](root, proof["artifacts"])
    error = engine["phase_takes"](root, attempt, proof["artifacts"], {"phase-takes": proof["observations"]}, False)
    require(error is None, str(error))
    runtime = read(root/"unity/receipt.json")
    take = root/"unity"/f"take-{runtime['attempt']}"
    require(runtime["execution"] == "Unity Play Mode" and runtime["launch"]["exit_code"] == 0
            and runtime["direct"]["fbx"] == proof["artifacts"]["clip"]["sha256"]
            and runtime["direct"]["export"]["source"] == proof["artifacts"]["baked-blend"]["sha256"],
            "Unmatched native import")
    launches = read(root/"unity/summary.json")["attempts"]
    for native in (runtime, read(root/"unity/catalog/receipt.json")):
        selected, = [item for item in launches if item["attempt"] == native["attempt"]]
        require(verify_launch(root/"unity", selected, native).startswith("passed"), "Missing Play Mode test")
    alignment = read(take/"alignment.json")
    require(record["alignment"] == alignment, "Substituted camera report")
    validate_alignment(alignment)
    for view in VIEWS:
        folder = root/"sprites"/view
        result = subprocess.run([sys.executable, "-B", str(SCRIPTS/"2d-workflow.py"), str(folder),
                                 "--animate", "--input", str(folder/"verify-input.json")],
                                capture_output=True, check=True)
        replay = json.loads(result.stdout)
        require(replay == read(folder/"verify-output.json") and replay["verified"]
                and replay["exposures"] == replay["drawings"] == 24, "Sprite replay")
        atlas = read(folder/"export/manifest.json")
        require(atlas["loop"] and atlas["frames"] == list(range(24)) and atlas["rate"] == 24
                and atlas["duration"] == 1 and [d["source"]["sha256"] for d in atlas["drawings"]]
                == record["sprites"][view], "Wrong sprite timeline")
    approval = root/"decision/final.json"
    decision = read(approval)
    require(digest(approval) == record["owner"]["receipt"] and decision["origin"] == "owner"
            and decision["answer"] == "accept" and decision["bundle"]["sha256"] == record["bundle"]
            and decision["manifest"]["sha256"] == PHASES and decision["playback"]["sha256"] == record["comparison"]
            and decision["asymmetry"]["sha256"] == record["variant"], "Different owner decision")
    return dict(technical=True, visual=read(root/"observer/report.json")["status"], owner=record["owner"])


if __name__ == "__main__":
    print(json.dumps(verify(Path(sys.argv[1])), indent=2))
