"""Measure cold and repeated strict reviews, each with a fresh operation cache."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import zlib

SCRIPTS = Path(__file__).resolve().parents[1] / "common/scripts"
workflow = runpy.run_path(str(SCRIPTS / "2d-workflow.py"))
load = workflow["load_resource"]


def control(root, width, height):
    chunk = load("2d-regression").png_chunk
    def write(name, mode, row, changed):
        data = b"\x00" + changed + (b"\x00" + row) * (height-1)
        raw = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, mode, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(data)) + chunk(b"IEND", b""))
        (root / name).write_bytes(raw)
        return dict(path=name, sha256=hashlib.sha256(raw).hexdigest())
    row = bytes([20, 50, 180, 255])*width
    base = write("base.png", 6, row, row)
    candidate = write("candidate.png", 6, row, bytes([195, 91, 13, 128])+row[4:])
    mask = write("mask.png", 0, bytes(width), b"\xff"+bytes(width-1))
    sources = workflow["sources"]
    base_id = dict(asset="cat", revision="v1")
    sources.register(root, dict(base_id, status="working", image=base["path"], target_use="model"))
    spec = dict(mode="repair", base=base_id, view="front", brief="b1", revision="v2",
                destination=dict(mask=mask), change_request="Restore one bright detail.")
    edit = load("2d-edit-candidate")
    modules = tuple(load("2d-"+k) for k in ("images", "pixels", "findings", "art-review", "provider", "outpaint"))
    plan = edit.operate(root, dict(action="plan", edit="spot", spec=spec), modules, sources)["file"]
    edit.operate(root, dict(action="compose", edit="spot", plan=plan, candidate=candidate), modules, sources)
    return dict(action="review", edit="spot", plan=plan)


def measure(root, request, budget):
    sources = workflow["sources"]
    pixels, findings, review = [load("2d-"+name) for name in ("pixels", "findings", "art-review")]
    edit, provider, outpaint = [load("2d-"+key) for key in ("edit-candidate", "provider", "outpaint")]
    counts = Counter()

    def track(key, fn):
        def measured(*args, **kwargs):
            counts[args[0][0] if key == "decoder" else key] += 1
            return fn(*args, **kwargs)
        return measured

    with workflow["image_operation"](budget):
        images = load("2d-images")
        with patch.object(images, "bounded_bytes", track("reads", images.bounded_bytes)), \
                patch.object(sources, "image_digest", track("reads", sources.image_digest)), \
                patch.object(images, "run_decoder", track("decoder", images.run_decoder)), \
                patch.object(pixels, "scan_base", track("protected_scans", pixels.scan_base)):
            start = time.perf_counter()
            modules = (load("2d-images"), pixels, findings, review, provider, outpaint)
            result = edit.operate(root, request, modules, sources)
            elapsed = time.perf_counter() - start
        return result, dict(counts, elapsed_ms=round(elapsed*1000, 2),
                            retained_bytes=images.operation_cache.retained)


def bench(width, height, budget):
    import resource
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        request = control(root, width, height)
        cold, first = measure(root, request, budget)
        warm, repeat = measure(root, request, budget)
        assert cold == warm and cold["pixel_protection"]["status"] == "passed"
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return dict(canvas=[width, height], budget=budget, first=first, repeat=repeat,
                    process_peak_bytes=rss if sys.platform == "darwin" else rss*1024,
                    verdict_sha256=hashlib.sha256(json.dumps(cold, sort_keys=True).encode()).hexdigest())


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(json.dumps(bench(*map(int, sys.argv[1:]))))
    else:
        for size in [(5, 4), (1122, 1402)]:
            rows = [json.loads(subprocess.check_output([sys.executable, "-B", __file__, *map(str, size), str(limit)]))
                    for limit in (0, 64*1024*1024)]
            assert rows[0]["verdict_sha256"] == rows[1]["verdict_sha256"]
            print(json.dumps(rows))
