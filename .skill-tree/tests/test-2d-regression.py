#!/usr/bin/env python3
"""Exercise the generated 2D fixture corpus through the public entry point."""

import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib


ROUTER = Path(__file__).resolve().parents[1] / "common/scripts/2d-workflow.py"


def read_fixture(path):
    data = path.read_bytes()
    width, height = struct.unpack_from(">II", data, 16)
    cursor = 8
    compressed = bytearray()
    while cursor < len(data):
        size, chunk = struct.unpack_from(">I4s", data, cursor)
        if chunk == b"IDAT":
            compressed.extend(data[cursor + 8:cursor + 8 + size])
        cursor += size + 12
    raw = zlib.decompress(compressed)
    stride = 4 * width + 1
    pixels = [
        [raw[y * stride + 1 + x * 4:y * stride + 1 + (x + 1) * 4] for x in range(width)]
        for y in range(height)
    ]
    return pixels


class CorpusTests(unittest.TestCase):
    def generate(self, root, output):
        request = root / "request.json"
        request.write_text(json.dumps({"output": output}))
        result = subprocess.run([sys.executable, str(ROUTER), str(root), "--regression", "--input", str(request)],
                                text=True, capture_output=True, check=True)
        return json.loads(result.stdout)

    def test_portable_and_deterministic(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = self.generate(root, "first")
            self.assertEqual(self.generate(root, "first"), manifest)
            self.assertEqual(self.generate(root, "second"), manifest)
            for name, info in manifest["fixtures"].items():
                a = (root / "first" / name).read_bytes()
                self.assertEqual(a, (root / "second" / name).read_bytes())
                self.assertEqual(hashlib.sha256(a).hexdigest(), info["sha256"])
            self.assertEqual(json.loads((root / "first/manifest.json").read_text()), manifest)
            self.assertEqual(manifest["historical_sources"]["Recovery"]["size"], [1072, 1467])

    def test_independent_pixels_and_failure_inputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = self.generate(root, "fixtures")
            fixtures = root / "fixtures"
            cases = {case["id"]: case for case in manifest["cases"]}
            for name, drift in [("v7-v8-collar", True), ("v8-v9-face", True), ("localized-pass", False)]:
                case = cases[name]
                before = read_fixture(fixtures / case["base"])
                after = read_fixture(fixtures / case["candidate"])
                left, top, right, bottom = case["allowed_rect"]
                changed = {(x, y) for y in range(len(before)) for x in range(len(before[y]))
                           if before[y][x] != after[y][x]}
                permitted = {(x, y) for y in range(top, bottom) for x in range(left, right)}
                self.assertTrue(changed & permitted)
                self.assertEqual(bool(changed - permitted), drift)
            self.assertEqual(struct.unpack_from(">II", (fixtures / "recovery.png").read_bytes(), 16), (1072, 1467))
            self.assertEqual(cases["recovery-size"]["expected_size"], [1122, 1402])
            self.assertFalse((fixtures / cases["missing-intermediate"]["base"]).exists())
            self.assertEqual((fixtures / cases["unreadable-working"]["base"]).stat().st_size, 0)
            self.assertNotEqual(cases["inherited-defect"]["prior"]["state"], cases["reopened-fix"]["prior"]["state"])
            inherited = cases["inherited-defect"]
            self.assertEqual(read_fixture(fixtures / inherited["base"])[2][1],
                             read_fixture(fixtures / inherited["candidate"])[2][1])
            reopened = cases["reopened-fix"]
            before = read_fixture(fixtures / reopened["base"])
            after = read_fixture(fixtures / reopened["candidate"])
            self.assertNotEqual(before[2][1], after[2][1])
            self.assertEqual(before[3][4], after[3][4])
            brief = cases["revised-brief"]["brief"]
            self.assertNotEqual(brief["previous_regions"], brief["current_regions"])
            self.assertEqual(manifest["pilot"]["paired_cases"], list(cases))
            self.assertEqual(manifest["pilot"]["max_attempts_per_case_per_arm"], 3)
            self.assertTrue(manifest["pilot"]["unavailable_historical_denominators"])


    def test_blind_reference_controls(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            baseline = self.generate(root, "original")
            def call(status=0, **kw):
                request = root / "request.json"
                request.write_text(json.dumps(dict(kind="reference-v1", **kw)))
                result = subprocess.run([sys.executable, str(ROUTER), str(root), "--regression",
                                         "--input", str(request)], text=True, capture_output=True)
                self.assertEqual(result.returncode, status, result.stdout + result.stderr)
                return json.loads(result.stdout)
            a = call(output="test")
            self.assertEqual(a["cohort"], "synthetic")
            self.assertEqual(a, call(manifest=a["manifest"]))
            self.assertEqual(a["manifest"]["sha256"], call(output="other")["manifest"]["sha256"])
            self.assertEqual(self.generate(root, "original"), baseline)
            self.assertEqual(len(baseline["pilot"]["paired_cases"]), 9)
            folder = root / "test/blind"
            private = root / "test/private"
            packet = json.loads((folder/"choices.json").read_bytes())
            key = private / "labels.json"
            labels = json.loads(key.read_bytes())
            self.assertEqual(set(packet), set(labels))
            self.assertEqual({v["edit"] for v in labels.values()}, {"stylization", "mirrored", "hidden",
                             "small", "wrong-mask", "undersized", "translucent", "interacting", "omission"})
            self.assertGreater(len({v["correct"] for v in labels.values()}), 1)
            for name, row in packet.items():
                self.assertEqual(set(row), {"choices","candidate","target"})
                label = labels[name]
                self.assertEqual(label["source"], label["order"][label["correct"]-1])
                self.assertEqual(len(row["choices"]), 3)
                for pin in row["choices"]+[row["candidate"]]:
                    self.assertTrue(pin["path"].startswith(name))
                    self.assertEqual(hashlib.sha256((folder/pin["path"]).read_bytes()).hexdigest(), pin["sha256"])
                source = read_fixture(folder/row["choices"][label["correct"]-1]["path"])
                candidate = read_fixture(folder/row["candidate"]["path"])
                delta = {(x,y) for y,line in enumerate(source) for x,pixel in enumerate(line) if candidate[y][x] != pixel}
                def support(key):
                    return {(x,y) for left,top,w,h in label[key] for x in range(left,left+w) for y in range(top,top+h)}
                self.assertEqual(delta, support("expected"))
                self.assertEqual(delta <= support("proposed"), label["edit"] not in ("wrong-mask", "undersized"))
            call(2, output="leak", correct=1)
            def tamper(path):
                old = path.read_bytes() if path.exists() else None
                path.write_bytes(b"answer")
                call(2, manifest=a["manifest"])
                if old is not None:
                    path.write_bytes(old)
                else:
                    path.unlink()
            for item in (key, folder/"correct.txt", folder/"choices.json", folder/row["candidate"]["path"]):
                tamper(item)

            # Offline contract for a local cohort. Fixture permission has no authority outside this directory.
            def pin(path):
                return dict(path=str(path.relative_to(root)), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            name = next(k for k in labels if labels[k]["edit"] == "stylization")
            row, label = packet[name], labels[name]
            choices = {k:pin(folder/v["path"]) for k,v in zip(label["order"], row["choices"])}
            truth = {k:v for k,v in label.items() if k not in ("order","identity","correct")}
            group = dict(choices=choices, truth=truth, candidate=pin(folder/row["candidate"]["path"]))
            permit = root / "permission.json"
            def authorize(excluded):
                permit.write_text(json.dumps(dict(kind="local-evaluation", authority="offline fixture",
                                                  excluded=excluded, groups=[group])))
                return pin(permit)
            call(2, output="development", authorization=authorize([label["source"]]))
            grant = authorize(["unused"])
            result = call(output="private-local", authorization=grant)
            self.assertEqual(result, call(manifest=result["manifest"]))
            self.assertNotIn("group-", (root/result["blind"]["path"]).read_text())
            self.assertNotEqual(result["cohort"], a["cohort"])
            original = folder/row["choices"][0]["path"]
            data = original.read_bytes()
            original.write_bytes(b"changed")
            call(2, manifest=result["manifest"])
            original.write_bytes(data)
            truth["source"] = label["order"][label["correct"] % 3]
            authorize(["unused"])
            call(2, manifest=result["manifest"])


    def test_judgment_denominators(self):
        import runpy
        count = runpy.run_path(str(ROUTER.with_name("2d-regression.py")))["judgment_counts"]
        truth = dict(traits=dict(ear="preserved", fang="missing", eye="hidden"), prior=["collar"],
                     critical=["ear","fang"], order=["u","v","w"], correct=2)
        human = dict(choice=2, traits=dict(ear="preserved", fang="lost"), visible="yes", prior=dict(collar="preserved"))
        reviews = dict(full=False, adaptive=True)
        a = count(truth, human, reviews)
        self.assertEqual((a["correct"],a["critical_omitted"],a["full_false_pass"],a["fixes_preserved"]),(1,1,1,1))
        human["traits"]["fang"] = "preserved"
        self.assertEqual(count(truth, human, reviews)["adaptive_needless"], 1)
        human["traits"]["fang"] = "uncertain"
        b = count(truth, dict(human, choice=0), reviews)
        self.assertEqual((b["repair_needed"],b["repair_unneeded"],b["uncertain"],b["critical_known"]),(0,0,1,1))
        with self.assertRaises(ValueError):
            count(truth, dict(human, traits={}), reviews)

    def test_matched_review(self):
        def run(root, request, status=0):
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp)/"input.json"
                path.write_text(json.dumps(request))
                output = subprocess.run([sys.executable, str(ROUTER), str(root), "--regression", "--input", str(path)],
                                        text=True, capture_output=True)
            self.assertEqual(output.returncode, status, output.stdout[:300]+output.stderr[:300])
            return json.loads(output.stdout)

        def read(root, name):
            return json.loads((root/name).read_bytes())

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = run(root, dict(kind="reference-v1", output="offline"))["manifest"]
            bad = dict(manifest=manifest, cases={}, limitations="missing attempts")
            data = json.dumps(bad).encode()
            (root/"missing.json").write_bytes(data)
            request = dict(kind="recognition-v1",study=dict(path="missing.json",sha256=hashlib.sha256(data).hexdigest()))
            self.assertIn("every frozen case",run(root,request,2)["error"])

        # Optional private evidence is available only in the study checkout.
        folder = ROUTER.parents[2]/"artifacts/recognition-study"
        if folder.is_dir():
            for kind in ("controls","visual"):
                request = read(folder,kind+"-check.json")
                report = run(folder,request)
                self.assertEqual(report,read(folder,request["report"]["path"]))
                self.assertEqual(sum(r["cases"] for r in report["by_category"].values()),len(report["cases"]))
                if kind=="controls":
                    self.assertEqual(report["attempts"],0)
                    self.assertEqual(len(report["cases"]),9)
                else:
                    self.assertEqual(report["cohort"],"local-visual")
                    self.assertGreaterEqual(report["attempts"],len(report["cases"]))
                    self.assertTrue(report["cases"])
                with tempfile.TemporaryDirectory(dir=folder) as temp:
                    def modified(name, obj):
                        path = Path(temp)/name
                        raw = json.dumps(obj).encode()
                        path.write_bytes(raw)
                        return dict(path=path.relative_to(folder).as_posix(),sha256=hashlib.sha256(raw).hexdigest())
                    if kind=="visual":
                        study = read(folder, request["study"]["path"])
                        cases = list(study["cases"].values())
                        if len(cases) > 1:
                            case = cases[0]
                            other = read(folder, cases[1]["human"]["path"])["target"]
                            observation = read(folder, case["full"]["path"])
                            inspection = read(folder, observation["inspection"]["path"])
                            inspection["target"] = other
                            swapped = modified("swapped.json", inspection)
                            for arm in ("full", "adaptive"):
                                result = read(folder, case[arm]["path"])
                                case[arm] = modified(arm+".json", dict(result, inspection=swapped))
                            human = read(folder, case["human"]["path"])
                            case["human"] = modified("human.json", dict(human, target=other))
                            bad = dict(request, study=modified("wrong-source.json", study))
                            self.assertIn("Study view differs", run(folder,bad,2)["error"])
                            study = read(folder, request["study"]["path"])
                        next(iter(study["cases"].values()))["attempts"] = []
                        bad = dict(request, study=modified("incomplete.json",study))
                        self.assertIn("Missing generation attempts", run(folder,bad,2)["error"])
                    next(iter(report["by_category"].values()))["cases"] += 1
                    bad = dict(request, report=modified("invalid.json",report))
                    self.assertIn("denominators",run(folder,bad,2)["error"])


# The frozen pilot has one available proposal per eligible case. Preserve the
# ceiling in the protocol, but never count replaying identical bytes as a retry.
ARCHIVE = {
    "v7-v8-collar": [[435, 405, 458, 432]],
    "v8-v9-face": [[384, 218, 528, 272], [339, 244, 419, 299], [500, 244, 583, 299]],
    "recovery-size": [],
}
RUBRIC = {
    "target": "Complete the missing gold diamond on the short trim, or align almond eyes with single "
              "vertical pupils, muted amber irises and shorter paired cheek locks.",
    "concept": "Retain the merchant silhouette, action, pose, scale balance, composition and focal hierarchy.",
    "style": "Retain soft modeling, linen, brass and dark wood treatment without visible joins.",
    "consistency": "Preserve identity, grip, book, chest and previous fixes outside the request.",
    "seam": "No visible splice along the correction.",
}


def document(path):
    return json.loads(path.read_bytes())


def store_record(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, indent=2, sort_keys=True)
        file.write("\n")


def file_pin(root, name):
    return dict(path=name, sha256=hashlib.sha256((root/name).read_bytes()).hexdigest())


def invoke(root, flag, request, status=0):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)/"input.json"
        store_record(path, request)
        result = subprocess.run([sys.executable, "-B", str(ROUTER), str(root), flag, "--input", str(path)],
                                capture_output=True, text=True, timeout=90)
        if flag == "--pixels" and result.returncode == 2 and json.loads(result.stdout).get("preserved") is False:
            return json.loads(result.stdout)
        if result.returncode != status:
            raise ValueError(result.stderr[:300] + result.stdout[:300])
        return json.loads(result.stdout)


def binary_mask(size, regions):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    width, height = size
    rows = bytearray((width+1)*height)
    for left, top, right, bottom in regions:
        for y in range(top, bottom):
            start = y*(width+1)+left+1
            rows[start:start+right-left] = bytes([255])*(right-left)
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def freeze(root, archive=False):
    manifest = invoke(root, "--regression", {"output": "controls"})
    sources = manifest["historical_sources"]
    cases = []
    for cohort in (["portable", "archive"] if archive else ["portable"]):
        for case in manifest["cases"]:
            key = case["id"]
            if cohort == "archive":
                if key not in ARCHIVE:
                    continue
                names = [sources[k] for k in case["historical_inputs"]]
                pins = [file_pin(root, x["path"]) for x in names]
                if [x["sha256"] for x in pins] != [x["sha256"] for x in names]:
                    raise ValueError("Wrong historical revision")
                base, proposal = pins
                canvas, regions = names[0]["size"], ARCHIVE[key]
            else:
                base = dict(path="controls/"+case["base"])
                if case["base"] in manifest["fixtures"]:
                    base = file_pin(root, base["path"])
                proposal = file_pin(root, "controls/"+case["candidate"]) if "candidate" in case else None
                canvas = case.get("expected_size", [5, 4] if proposal else None)
                regions = case["brief"]["current_regions"] if "brief" in case else (
                    [case["allowed_rect"]] if "allowed_rect" in case else [])
            stem = cohort+"-"+key
            mask = None
            if regions:
                (root/(stem+".png")).write_bytes(binary_mask(canvas, regions))
                mask = file_pin(root, stem+".png")
            cases.append(dict(cohort=cohort, id=key, base=base, candidate=proposal, canvas=canvas,
                              mask=mask, permitted=regions, brief=case.get("brief", case.get("target", key)),
                              prior=case.get("prior"), stem=stem))
    return dict(manifest=file_pin(root, "controls/manifest.json"), protocol=manifest["pilot"],
                provider=None, settings=None, baseline="current-workflow replay of the unmodified full frame",
                comparison="protected-edit-workflow strict composition of the same proposal",
                rubric=RUBRIC, protected="every pixel outside the union", cases=cases)


def run_arm(root, case, strict):
    key, base, candidate = case["id"], case["base"], case["candidate"]
    if not candidate:
        failure = invoke(root, "--validate-images", dict(images=dict(base=base)), 2)
        return dict(blocked=key, evidence=failure)
    if not case["mask"]:
        proof = invoke(root, "--validate-images", dict(images=dict(base=base, candidate=candidate)))
        if proof["images"]["candidate"]["size"] == case["canvas"]:
            raise ValueError("Expected mismatched canvas")
        return dict(blocked="dimension-mismatch", evidence=proof)
    common = dict(mode="masked", base=base, canvas=case["canvas"], mask=case["mask"])
    if strict:
        request = dict(common, action="compose", candidate=candidate, output=case["stem"]+"-strict.png")
    else:
        request = dict(common, action="verify", export=candidate)
    proof = invoke(root, "--pixels", request)
    frame = file_pin(root, proof["review"]["frame"]["path"])
    if frame["sha256"] != proof["review"]["frame"]["sha256"]:
        raise ValueError("Output changed during verification")
    return dict(frame=frame, request=request, evidence=proof)


def replay(root, frozen):
    import time
    rows = []
    for index, case in enumerate(frozen["cases"]):
        for slot in (index % 2, 1-index % 2):
            start = time.monotonic_ns()
            result = run_arm(root, case, slot == 1)
            end = time.monotonic_ns()
            rows.append(dict(case=case["stem"], arm=frozen["protocol"]["arms"][slot],
                             attempt=0 if "blocked" in result else 1, start_ns=start, end_ns=end,
                             result=result, cost=None))
    return dict(frozen=file_pin(root, "inputs.json"), rows=rows)


def ensure(condition, reason):
    if not condition:
        raise ValueError(reason)


def check_order(rows, inputs):
    expected = [(case["stem"], inputs["protocol"]["arms"][slot])
                for i, case in enumerate(inputs["cases"]) for slot in (i % 2, 1-i % 2)]
    ensure([(row["case"], row["arm"]) for row in rows] == expected, "Missing or reordered arm")
    previous = 0
    for row in rows:
        start, end = row["start_ns"], row["end_ns"]
        ensure(type(start) is int and type(end) is int and previous <= start < end, "Invalid attempt clock")
        previous = end


def check_replay(root, inputs, ledger, archive):
    import shutil
    ensure(ledger["frozen"] == file_pin(root, "inputs.json"), "Stale inputs")
    check_order(ledger["rows"], inputs)
    with tempfile.TemporaryDirectory() as temporary:
        temp = Path(temporary)
        if archive:
            (temp/"Working").mkdir()
            for revision in ("v7", "v8", "v9", "Recovery"):
                name = "Working/BOAT_Maskless_Merchant_"+revision+"_Draft.png"
                shutil.copyfile(root/name, temp/name)
        actual = freeze(temp, archive)
        ensure(inputs == actual, "Unmatched revisions, rubric, settings or budget")
        store_record(temp/"inputs.json", actual)
        replica = replay(temp, actual)
        for ref, row in zip(replica["rows"], ledger["rows"], strict=True):
            for key in ("start_ns", "end_ns"):
                ref[key] = row[key]
            ensure(json.dumps(row, sort_keys=True) == json.dumps(ref, sort_keys=True), "Attempt differs from replay")
        for path in temp.rglob("*"):
            if path.is_file():
                relative = path.relative_to(temp)
                ensure((root/relative).read_bytes() == path.read_bytes(), "Evidence bytes differ")
        ensure(not (root/"controls/missing-intermediate.png").exists(), "Missing input now exists")


def interval(events, trials):
    """Descriptive 95% Wilson bounds for a binary endpoint, not a population forecast."""
    if not trials or events is None:
        return None
    z = 1.959963984540054
    p = events/trials
    radius = z*(trials*p*(1-p)+z*z/4)**0.5
    mid = events+z*z/2
    return [round(max(0, (mid-radius)/(trials+z*z)), 6),
            round(min(1, (mid+radius)/(trials+z*z)), 6)]


def assess(root, case, row, visual):
    result = row["result"]
    duration = row["end_ns"]-row["start_ns"]
    if "blocked" in result:
        return dict(case=case["id"], attempts=0, preflight_ns=duration, unresolved=result["blocked"])
    evidence = result["evidence"]
    reopened = None
    inherited = False
    disagreements = []
    unknown = []
    visual_failures = None
    if case["cohort"] == "archive":
        reviews = visual[(row["case"], row["arm"])]
        for field in RUBRIC:
            votes = [r[field] for r in reviews]
            if None in votes:
                unknown.append(field)
            if votes[0] != votes[1]:
                disagreements.append(field)
        visual_failures = [k for k in RUBRIC if any(r[k] is False for r in reviews)]
        target = all(r["target"] is True for r in reviews)
        blocked = any(r[k] is not True for r in reviews for k in RUBRIC)
    else:
        samples = read_fixture(root/result["frame"]["path"])
        target = all(samples[y][x] == bytes([4, 5, 240, 255])
                     for left, top, right, bottom in case["permitted"]
                     for y in range(top, bottom) for x in range(left, right))
        prior = case["prior"]
        if prior:
            missing = samples[2][1] != bytes([4, 5, 240, 255])
            if prior["state"] == "verified-fixed":
                reopened = missing
            else:
                inherited = missing
        blocked = inherited or reopened is True
    accepted = target and evidence["preserved"] and not blocked
    return dict(case=case["id"], attempts=1, elapsed_ns=duration, target=target, accepted=accepted,
                time_to_accept_ns=duration if accepted else None,
                unresolved=None if accepted else "available proposal exhausted before limit",
                visual_failures=visual_failures, disagreements=disagreements, uncertain=unknown, inherited=inherited, reopened=reopened,
                changed_outside=evidence["mismatched_pixels"], protected=evidence["protected_pixels"])


def summarize(rows):
    observed = [r for r in rows if r["attempts"]]
    inspected = [r for r in observed if r["reopened"] is not None]
    accepted = sum(r["accepted"] for r in observed)
    events = sum(r["reopened"] for r in inspected) if inspected else None
    return dict(cases=len(rows), attempts=len(observed), accepted=accepted, first_pass=accepted,
                first_pass_wilson95=interval(accepted, len(observed)),
                targets=sum(r["target"] for r in observed), verified_prior_checks=len(inspected),
                new_blocking_regressions=events,
                regressions_per_attempt=events/len(observed) if inspected else None,
                regression_wilson95=interval(events, len(observed)),
                prior_failure_wilson95=interval(events, len(inspected)),
                outside_failures=sum(bool(r["changed_outside"]) for r in observed),
                unresolved=[r["case"] for r in rows if r["unresolved"]],
                attempts_ns=sum(r["elapsed_ns"] for r in observed),
                provider_calls=0, cost_observations=0, cost=None, observations=rows)


def visual_reviews(root, cases, ledger):
    aliases = document(root/"aliases.json")
    judges = [document(root/name) for name in ("resolver.json", "critic.json")]
    ensure(all(j.keys() == aliases.keys() for j in judges), "Missing blinded observation")
    expected = {(r["case"], r["arm"]): r["result"]["frame"] for r in ledger["rows"]
                if r["case"].startswith("archive-") and r["attempt"]}
    by_key = {}
    for alias, item in aliases.items():
        key = item["case"], item["arm"]
        ensure(len(alias) == 6 and all(c in "0123456789abcdef" for c in alias)
               and key not in by_key and expected.get(key) == item["frame"], "Wrong blinded assignment")
        for suffix, pin in (("after", item["frame"]), ("base", cases[key[0]]["base"])):
            ensure(file_pin(root, "blind/"+alias+"-"+suffix+".png")["sha256"] == pin["sha256"],
                   "Wrong blinded image")
        votes = [j[alias] for j in judges]
        for vote in votes:
            ensure(vote.keys() == RUBRIC.keys() | {"note"} and isinstance(vote["note"], str)
                   and vote["note"].strip() and all(vote[k] is None or type(vote[k]) is bool for k in RUBRIC),
                   "Missing reviewer evidence")
        by_key[key] = votes
    ensure(expected.keys() == by_key.keys(), "Incomplete blinded coverage")
    return by_key


def pilot_report(root, inputs, ledger, archive):
    cases = {case["stem"]: case for case in inputs["cases"]}
    visual = visual_reviews(root, cases, ledger) if archive else {}
    names = ["inputs.json", "attempts.json"]
    if archive:
        names += ["aliases.json", "resolver.json", "critic.json", "diagnostic.json"]
    strata = {}
    for cohort in (["portable", "archive"] if archive else ["portable"]):
        arms = {}
        for arm in inputs["protocol"]["arms"]:
            rows = [assess(root, cases[r["case"]], r, visual) for r in ledger["rows"]
                    if r["arm"] == arm and cases[r["case"]]["cohort"] == cohort]
            arms[arm] = summarize(rows)
        strata[cohort] = dict(arms=arms, unmatched=[r["case"] for r in rows if not r["attempts"]])
    return dict(pins=[file_pin(root, name) for name in names], strata=strata,
                baseline=inputs["baseline"], comparison=inputs["comparison"], target_camera=None,
                limitations=[
                    "Raster replay only. One retained proposal per eligible case. No retry or limit timing.",
                    "Local elapsed time covers command startup, composition where applicable and verification. "
                    "Generation, visual review time and total time to human acceptance are unknown.",
                    "No new concept generation or style transfer. Compare concept, style and consistency visually.",
                    "Two agent observers see randomized labels in opposite orders. Authors know assignments. "
                    "Repeated poses or a visible splice can suggest the arm. Portable checks are mechanical.",
                    "Any dissent or uncertainty blocks acceptance. Only verified prior fixes count as regressions.",
                    "Wilson bounds describe binary samples only. Tiny paired, related inputs preclude speedup claims."],
                unavailable=inputs["protocol"]["unavailable_historical_denominators"])


def verify_report(root, report, archive):
    inputs, ledger = document(root/"inputs.json"), document(root/"attempts.json")
    check_replay(root, inputs, ledger, archive)
    check_totals(report, pilot_report(root, inputs, ledger, archive))


def check_totals(report, recomputed):
    ensure(json.dumps(report, sort_keys=True) == json.dumps(recomputed, sort_keys=True), "Pilot totals or pins differ")


class PairedPilotTests(unittest.TestCase):
    def test_paired_replay(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            inputs = freeze(root)
            store_record(root/"inputs.json", inputs)
            ledger = replay(root, inputs)
            store_record(root/"attempts.json", ledger)
            report = pilot_report(root, inputs, ledger, False)
            verify_report(root, report, False)
            portable = report["strata"]["portable"]
            full, strict = (portable["arms"][arm] for arm in inputs["protocol"]["arms"])
            self.assertEqual(len(portable["unmatched"]), 3)
            for summary in (full, strict):
                self.assertEqual((summary["cases"], summary["attempts"], summary["targets"]), (9, 6, 6))
                self.assertEqual(summary["verified_prior_checks"], 1)
                self.assertEqual(sum(r.get("inherited", False) for r in summary["observations"]), 1)
            self.assertEqual([full["first_pass"], strict["first_pass"]], [2, 5])
            self.assertEqual([full["new_blocking_regressions"], strict["new_blocking_regressions"]], [1, 0])
            self.assertEqual([full["outside_failures"], strict["outside_failures"]], [3, 0])
            self.assertIsNone(interval(None, 2))
            self.assertIsNone(interval(0, 0))
            self.assertEqual(interval(1, 2), [0.094531, 0.905469])
            rows = ledger["rows"]
            for altered in (rows[:-1], rows[::-1], [dict(rows[0], end_ns=0), *rows[1:]]):
                with self.assertRaises(ValueError):
                    check_order(altered, inputs)
            strict["first_pass"] += 1
            with self.assertRaisesRegex(ValueError, "Pilot totals"):
                check_totals(report, pilot_report(root, inputs, ledger, False))

        private = ROUTER.parents[2]/"artifacts/paired-study"
        if private.is_dir():
            report = document(private/"report.json")
            verify_report(private, report, True)
            archive = report["strata"]["archive"]
            self.assertEqual(archive["unmatched"], ["recovery-size"])
            for arm in archive["arms"].values():
                self.assertEqual(arm["attempts"], 2)
                self.assertIsNone(arm["new_blocking_regressions"])


if __name__ == "__main__":
    unittest.main()
