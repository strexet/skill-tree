"""Export reviewed animation exposures and verify reconstructed drawings."""
from fractions import Fraction
from pathlib import Path
import tempfile


def reviewed(root, request, session, router, load, sources):
    timeline = session["animation"]
    spec = session["session"]["timeline"]
    require = sources.require
    require(timeline["frames"] and not request.get("samples"), "Use a complete 2D exposure sequence")
    sources.file_path(root, request.get("packet"), "existing playback packet")
    report = load("2d-tracks").inspect(root, dict(request, action="review"), router, load, sources)
    require(report["presentation"], "Independent playback review required")
    images, playback = load("2d-images"), load("2d-playback")
    frames = request["sequence"]["frames"]
    revisions = {Fraction(k["time"]): k["revision"] for k in spec["keys"] if "image" in k}
    slots, pixels, profile = [], [], None
    size = None
    for i, index in enumerate(timeline["frames"]):
        if index < len(slots):
            continue
        pin = frames[i]["image"]
        facts, image = images.image(root, pin, "reviewed drawing", sources)
        require(image["native_png"], "Supply lossless native PNG drawings")
        if size is None:
            size, profile = facts["size"], image["color_chunks"]
        require(size == facts["size"] and profile == image["color_chunks"], "Inconsistent canvas or PNG color")
        require(size[0]*size[1]*(index+1) <= images.MAX_PIXELS, "Split a large drawing set")
        pixels.append(playback.rgba(image))
        slot = timeline["slots"][index]
        slots.append(dict(slot, source=pin, source_revision=revisions.get(Fraction(slot["time"]), pin["sha256"]),
                          file=f"drawing-{index:05d}.png"))
    require(len(slots) == len(timeline["slots"]), "Incomplete drawing coverage")
    return dict(revision=timeline["revision"], review=report["revision"], visual=request["visual"],
                order=request["order"], canvas=size, drawings=slots, frames=timeline["frames"],
                duration=spec["duration"], rate=spec["playback_rate"], loop=spec["loop"],
                events=spec["events"], frame_duration=str(1/Fraction(spec["playback_rate"]))), pixels, profile


def trim(data, w, h):
    left, top, right, bottom = w, h, 0, 0
    for y in range(h):
        line = data[4*y*w+3:4*(y+1)*w:4]
        if line.strip(b"\0"):
            left = min(left, w - len(line.lstrip(b"\0")))
            right = max(right, len(line.rstrip(b"\0")))
            top = min(top, y)
            bottom = y + 1
    return (left, top, right-left, bottom-top) if right else (0, 0, 1, 1)


def layout(manifest, samples, pivot, images, sources):
    w, h = manifest["canvas"]
    sources.require(isinstance(pivot, list) and len(pivot) == 2 and
                    all(type(x) in (float, int) and 0 <= x <= end for x, end in zip(pivot, (w, h))),
                    "Provide the common pivot in canvas pixels")
    columns = max(1, int(len(samples)**0.5))
    boxes = [trim(data, w, h) for data in samples]
    cell_w, cell_h = max(b[2] for b in boxes), max(b[3] for b in boxes)
    width, height = columns*cell_w, ((len(samples)+columns-1)//columns)*cell_h
    sources.require(width*height <= images.MAX_PIXELS, "Atlas exceeds the decoder limit")
    atlas = bytearray(width*height*4)
    for i, (drawing, data, box) in enumerate(zip(manifest["drawings"], samples, boxes)):
        x, y, cw, ch = box
        u, v = i % columns * cell_w, i // columns * cell_h
        drawing.update(rect=[u, v, cw, ch], offset=[x, y], pivot=[pivot[0]-x, pivot[1]-y])
        for j in range(ch):
            src, dst = 4*((j+y)*w+x), 4*((j+v)*width+u)
            atlas[dst:dst+4*cw] = data[src:src+4*cw]
    manifest.update(pivot=pivot, atlas_size=[width, height], atlas="atlas.png")
    manifest["atlas_pixels"] = sources.digest(atlas)
    return atlas


def verify_sprites(folder, expected, samples, profile, images, sources):
    require = sources.require
    record = (folder/"manifest.json").read_bytes()
    require(record == sources.record_content(expected), "Stale atlas mapping, pivot or timing")
    manifest = sources.object_record(record, "atlas manifest")
    atlas = images.decode(images.bounded_bytes(folder/manifest["atlas"], "atlas"), "atlas")
    require(atlas["size"] == manifest["atlas_size"] and atlas["pixel_format"] == "rgba"
            and atlas["color_chunks"] == profile, "Atlas representation changed")
    require(sources.digest(atlas["pixels"]) == manifest["atlas_pixels"], "Changed atlas pixels or padding")
    w, h = manifest["canvas"]
    width = atlas["size"][0]
    for drawing, original in zip(manifest["drawings"], samples):
        file = folder/drawing["file"]
        require(sources.image_digest(file) == drawing["source"]["sha256"], "Changed PNG drawing")
        x, y = drawing["offset"]
        u, v, cw, ch = drawing["rect"]
        require(drawing["pivot"] == [manifest["pivot"][0]-x, manifest["pivot"][1]-y], "Unregistered pivot")
        rebuilt = bytearray(w*h*4)
        for j in range(ch):
            src, dst = 4*((j+v)*width+u), 4*((j+y)*w+x)
            rebuilt[dst:dst+4*cw] = atlas["pixels"][src:src+4*cw]
        require(rebuilt[3::4] == original[3::4] and all(rebuilt[i-3:i] == original[i-3:i]
                for i in range(3, len(original), 4) if original[i]), "Changed atlas color or alpha")


def export(root, request, session, router, load, sources):
    images = load("2d-images")
    folder = sources.local_path(root, request.get("output"), "new export directory")
    verify = request.get("verify", False)
    sources.require(type(verify) is bool and (folder.is_dir() if verify else not folder.exists()),
                    "Verify an existing export or choose a new directory")
    manifest, samples, profile = reviewed(root, request, session, router, load, sources)
    atlas = layout(manifest, samples, request.get("pivot"), images, sources)
    if verify:
        verify_sprites(folder, manifest, samples, profile, images, sources)
    else:
        folder.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
            stage = Path(tmp)/"sprites"
            stage.mkdir()
            for item in manifest["drawings"]:
                raw, _ = images.pinned_bytes(root, item["source"], "drawing", sources)
                (stage/item["file"]).write_bytes(raw)
            data = load("2d-pixels").encode_png(dict(pixel_format="rgba", color_chunks=profile),
                                                 manifest["atlas_size"], atlas, 4, images)
            (stage/manifest["atlas"]).write_bytes(data)
            sources.publish_record(stage/"manifest.json", manifest)
            verify_sprites(stage, manifest, samples, profile, images, sources)
            sources.require(not folder.exists(), "Export destination changed")
            stage.rename(folder)
    return dict(manifest=sources.file_pin(root, (folder/"manifest.json").relative_to(root).as_posix(), "export"),
                exposures=len(manifest["frames"]), drawings=len(samples), verified=True)
