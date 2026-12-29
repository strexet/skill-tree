"""Generate disposable controls with the source commands before disconnecting receivers."""
from pathlib import Path
import json
import runpy
import shutil
import sys
import unittest

dest = Path(sys.argv[1])
tests = Path(__file__).resolve().parents[2]
cleanup = unittest.TestCase()


def setup(name, cls):
    module = runpy.run_path(str(tests / ("test-"+name+".py")))
    case = module[cls]()
    cleanup.addCleanup(case.doCleanups)
    case.setUp()
    return case, module


def save(name, root, **jobs):
    for key, data in jobs.items():
        (root/(key+".json")).write_text(json.dumps(data, sort_keys=True))
    shutil.copytree(root, dest/name)


def prepare():
    bake, module = setup("art-handoff-bake", "Bake")
    stages = module["stages"]
    runner = bake.runner
    path = runner.root / stages.workshop.LOCAL / "stages/test-workflow.json"
    initial = path.read_bytes()
    result = bake.submit()
    runner.review(result)
    current = runner.call("inspect")["state"]["stages"]["motion"]["current"]
    assert current["status"] == "accepted"
    common = dict(schema=1, stage="motion", attempt=result["id"])
    path.write_bytes(initial)
    save("motion", runner.root, begin=dict(schema=1, stage="motion", actor="author"),
         submit=dict(common, actor="author", candidate=result["candidate"]),
         review=dict(common, review=current["review"]), expected=bake.schedule)

    series, _ = setup("2d-series", "SeriesTests")
    save("series", series.root, job=series.request, expected=series.call("series", series.request))

    footage, _ = setup("animation-playback", "Playback")
    clip = footage.movie("known.mov", [0, 1, 2])
    verdict = footage.note(footage.review(clip=clip))
    expected = footage.review(clip=clip, visual=verdict)
    save("footage", footage.root, job=dict(footage.options, action="review", sequence=footage.seq,
                                         clip=clip, visual=verdict), expected=expected)

    repair, _ = setup("animation-repair", "Repair")
    repair.setup_repair((3,), count=8)
    save("repair", repair.root, job=repair.repair)
    reference = repair.call_repair()
    assert reference["status"] == "review"
    (dest/"repair/expected.json").write_text(json.dumps(reference["intervals"]))

    for name in ("sprites", "video"):
        case, _ = setup("animation-"+name, "Export" if name == "sprites" else "Media")
        if name == "sprites":
            case.prepare()
        else:
            case.take(12, 3, 2)
        save(name, case.root, job=case.job, verify=dict(case.job, verify=True))
        expected = case.invoke()
        assert expected["verified"] and expected["exposures"] == 6

    three, scope = setup("animation-intent-three", "Character")
    plan = three.cmd()
    captures = three.captures(plan)
    expected = three.cmd(captures=captures)
    save("state", three.root, checked=dict(three.request, captures=captures), expected=expected)

    two, _ = setup("animation-keys", "Drawings")
    two.spec["movement"] = [dict(start=0, end=1, brief=scope["two"]["brief"](two, "cued", "hurt", "limp-right"))]
    two.freeze()
    save("story", two.root, job=two.request, expected=two.session)


try:
    prepare()
finally:
    cleanup.doCleanups()
