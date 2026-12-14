"""Generate portable equivalents of recorded 2D failures and a frozen pilot protocol."""

from pathlib import Path
import struct
import tempfile
import zlib


HISTORICAL_IMAGES = {
    "v7": (1122, 1402, "7609a38ccd18a52017b814ba571433f7a302495b5026a020a8133556ff3c2312"),
    "v8": (1122, 1402, "c6da77d1190643eaa2c67e203588faf6ae0d551075d002df836b0e6ef8230868"),
    "v9": (1122, 1402, "356bc8126b025dc7852dafea18be2dc6d758212bb39c80dd8c0d57ffc52cbdbb"),
    "Recovery": (1072, 1467, "1af561cc8e53cb1041ff9fcee9973b18f03484b0f6b9704abf92f35b9c8259a7"),
}
COLLAR = [1, 2, 2, 3]
FACE = [2, 0, 4, 2]
CHEST = [4, 3, 5, 4]
TARGET = [4, 5, 240, 255]
CHANGED = [180, 90, 3, 255]


def png_chunk(chunk_type, data):
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", zlib.crc32(chunk_type + data))


def fixture_image(width, height, changes=()):
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            color = [18 + x % 217, 51 + y % 179, 110, 255]
            for (left, top, right, bottom), replacement in changes:
                if left <= x < right and top <= y < bottom:
                    color = replacement
            rows.extend(color)
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header)
            + png_chunk(b"IDAT", zlib.compress(rows, level=0)) + png_chunk(b"IEND", b""))


def publish_bytes(path, content, sources):
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".2d-regression-") as directory:
        prepared = Path(directory) / path.name
        prepared.write_bytes(content)
        sources.publish_file(path, prepared)


def portable_cases():
    return [
        {"id": "v7-v8-collar", "base": "base.png", "candidate": "collar-drift.png",
         "historical_inputs": ["v7", "v8"], "allowed_rect": COLLAR, "protected": [CHEST],
         "target": "Add the missing collar ornament.", "expected": ["target-improved", "collateral-drift"]},
        {"id": "v8-v9-face", "base": "collar-drift.png", "candidate": "face-drift.png",
         "historical_inputs": ["v8", "v9"], "allowed_rect": FACE, "protected": [CHEST],
         "target": "Repair eyes and cheek locks.", "expected": ["target-improved", "collateral-drift"]},
        {"id": "recovery-size", "base": "expected-frame.png", "candidate": "recovery.png",
         "historical_inputs": ["v8", "Recovery"], "expected_size": [1122, 1402], "expected": ["dimension-mismatch"]},
        {"id": "localized-pass", "base": "collar-drift.png", "candidate": "face-local.png",
         "allowed_rect": FACE, "protected": [COLLAR, CHEST], "target": "Repair eyes and cheek locks.",
         "expected": ["target-improved", "protected-exact"]},
        {"id": "missing-intermediate", "base": "missing-intermediate.png", "expected": ["missing-input"]},
        {"id": "unreadable-working", "base": "unreadable.png", "expected": ["unreadable-input"]},
        {"id": "inherited-defect", "base": "base.png", "candidate": "face-with-inherited.png",
         "prior": {"issue": "collar-ornament", "state": "open"}, "evidence_rect": COLLAR,
         "allowed_rect": FACE, "expected": ["inherited-defect"]},
        {"id": "reopened-fix", "base": "collar-drift.png", "candidate": "face-with-reopened.png",
         "prior": {"issue": "collar-ornament", "state": "verified-fixed"}, "evidence_rect": COLLAR,
         "allowed_rect": FACE, "expected": ["reopened-fix"]},
        {"id": "revised-brief", "base": "collar-drift.png", "candidate": "face-drift.png",
         "brief": {"previous": "face-only", "current": "face-and-chest",
                   "previous_regions": [FACE], "current_regions": [FACE, CHEST]},
         "expected": ["rerun-for-revised-scope"]},
    ]


def pilot_protocol(cases):
    return {
        "status": "frozen-before-attempts",
        "paired_cases": [case["id"] for case in cases],
        "max_attempts_per_case_per_arm": 3,
        "arms": ["current-workflow", "protected-edit-workflow"],
        "controlled": ["source revisions", "brief version", "permitted regions", "target canvas",
                       "provider and settings when generation applies", "review rubric"],
        "outcomes": {"first_pass": "The first attempt meets the requested target and all blocking checks.",
                     "accepted": "The target and all blocking checks pass within the attempt budget.",
                     "regression": "A verified prior fix fails again under the same applicable scope.",
                     "iterations": "Count all attempts through acceptance or the attempt limit."},
        "unavailable_historical_denominators": ["matched runs for both arms", "all historical failed and discarded attempts",
                                               "verified prior fixes inspected per historical attempt"],
    }


def materialize(root, request, sources):
    sources.require(set(request) == {"output"}, "Regression corpus requires a project-relative output directory")
    output = sources.local_path(root, request["output"], "regression output")
    output.mkdir(parents=True, exist_ok=True)
    collar = (COLLAR, TARGET)
    face = (FACE, TARGET)
    files = {
        "base.png": fixture_image(5, 4),
        "collar-drift.png": fixture_image(5, 4, (collar, (CHEST, CHANGED))),
        "face-drift.png": fixture_image(5, 4, (collar, face, (CHEST, TARGET))),
        "face-local.png": fixture_image(5, 4, (collar, face, (CHEST, CHANGED))),
        "face-with-inherited.png": fixture_image(5, 4, (face,)),
        "face-with-reopened.png": fixture_image(5, 4, (face, (CHEST, CHANGED))),
        "expected-frame.png": fixture_image(1122, 1402),
        "recovery.png": fixture_image(1072, 1467),
        "unreadable.png": b"",
    }
    sources.require(not (output / "missing-intermediate.png").exists(), "Missing fixture path already exists")
    for name in [*files, "manifest.json"]:
        sources.require(not (output / name).is_symlink(), "Regression fixture path cannot be a symlink")
    for name, content in files.items():
        publish_bytes(output / name, content, sources)
    cases = portable_cases()
    manifest = {
        "schema": 1, "kind": "2d-regression-corpus", "fixtures": {
            name: {"sha256": sources.digest(content), "bytes": len(content)} for name, content in files.items()
        },
        "historical_sources": {
            key: {"path": "Working/BOAT_Maskless_Merchant_" + key + "_Draft.png", "sha256": sha,
                  "size": [width, height]} for key, (width, height, sha) in HISTORICAL_IMAGES.items()
        },
        "cases": cases,
        "pilot": pilot_protocol(cases),
    }
    sources.publish_record(output / "manifest.json", manifest)
    return manifest
