"""Translate requested edge widths to a native-resolution protected canvas."""


def protection(root, sides, facts, images, pixels, sources):
    sources.require(isinstance(sides, dict) and sides and sides.keys() <= {"left", "right", "top", "bottom"}
                    and all(type(value) is int and value > 0 for value in sides.values()),
                    "Specify a positive integer width for each requested edge")
    left, top = sides.get("left", 0), sides.get("top", 0)
    width, height = facts["size"]
    canvas = [left + width + sides.get("right", 0), top + height + sides.get("bottom", 0)]
    spec = {"mode": "expand", "base_offset": [left, top], "canvas": canvas}
    _, _, _, sha = pixels.geometry(root, spec, facts, images, sources)
    return spec | {"scope_sha256": sha}
