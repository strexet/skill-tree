"""Generate disposable inputs. Installed operation invocations run separately."""
from pathlib import Path
import runpy
import shutil
import sys
import unittest

dest = Path(sys.argv[1])
tests = Path(__file__).resolve().parents[2]
assembly = runpy.run_path(str(tests / "test-art-handoff-assembly.py"))
dispatch = assembly["dispatch"]
stages = dispatch["stages"]
sources = dispatch["controls"]["sources"]
for kind in ("location", "character"):
    suite = unittest.TestCase()
    try:
        art, case, comparison = dispatch["Components"].workshop(suite, kind == "character", False)
        start = art.begin("blockout")
        report, artifacts = assembly["submission"](art, start, "r1")
        technical = art.artifact(dict(attempt=start["id"], stage="blockout", artifacts=stages.digest(artifacts),
                                      checks=dict.fromkeys(stages.CHECKS["blockout"], True),
                                      observations=dict(protected={}, assembly=art.artifact(report))))
        payload = dict(schema=1, stage="blockout", attempt=start["id"], actor="author",
                       candidate=dict(revision="r1", artifacts=artifacts, technical=technical))
        review = art.artifact(dict(attempt=start["id"], reviewer="critic", candidate=stages.digest(payload["candidate"]),
                                  shots={shot: dict(result="pass", observation="Checked fixture mount "+shot,
                                                    artifact=artifacts[shot]) for shot in ("front", "side", "top")}))
        entry = case.request["panels"][0]["panel"]
        route = dict(schema=1, asset="pilot", target_use="model", style=dict(mode=entry["style"]),
                     views={entry["shot"]: dict(state=entry["pose"], role=entry["role"], reuse=comparison["selection"],
                                                 panel=entry["id"])})
        for name, value in dict(panels=case.request, compare=comparison, selection=comparison["selection"],
                                submit=payload, review=dict(schema=1, stage="blockout", attempt=start["id"], review=review),
                                approve=dict(schema=1, stage="blockout", attempt=start["id"],
                                             decision=dict(origin="fixture", answer="accept",
                                                           candidate=stages.digest(payload["candidate"]))),
                                reuse=route, component=next(iter(report["results"].values()))).items():
            (case.root/(name+".json")).write_bytes(sources.record_content(value))
        shutil.copytree(case.root, dest/kind)
    finally:
        suite.doCleanups()
