"""Loop r1. Reproduce the raw table without a model, encoder or network."""
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import runpy
import time
import unittest

base = runpy.run_path(str(Path(__file__).with_name("test-animation-timeline.py")))
REPORT = Path(__file__).parents[1] / "documents/research/animation-interpolation.md"
W, H = 64, 48
RATES = (12, 24, 30, 60)
ARMS = ("draw", "hold", "blend", "repair")
INK, BODY, RED = (17, 33, 54, 255), (40, 189, 181, 255), (244, 60, 42, 255)


def draw(t):
    # Two rests, two jumps, two changes of facing. Premultiplied RGBA.
    k = int(t*6) % 6
    u = t*6 - int(t*6)
    xs = [13, 13, 32, 51, 51, 32, 13]
    x = round(xs[k]*(1-u) + xs[k+1]*u)
    y = 31 - round(13*(u if k in (1, 4) else 1-u if k in (2, 5) else 0))
    sign = 1 if Fraction(1, 4) <= t < Fraction(3, 4) else -1
    image = [(0, 0, 0, 0)] * (W*H)

    def box(a, b, w, h, color):
        for row in range(b, b+h):
            image[row*W+a:row*W+a+w] = [color]*w

    box(x-6, y-10, 13, 18, INK)
    box(x-5, y-9, 11, 16, BODY)
    box(x-4, y+8, 3, 5, INK)
    box(x+2, y+8, 3, 5, INK)
    box(x+sign*3-1, y-7, 3, 3, RED)
    box(x+sign*4, y-13, 1, 3, INK)
    box(x-7, y-8, 1, 14, (20, 95, 91, 128))
    box(28, 4, 9, 40, (113, 127, 151, 255))
    return image


def blend(a, b, u):
    n, d = u.numerator, u.denominator
    return [l if l == r else tuple((x*(d-n)+y*n+d//2)//d for x, y in zip(l, r))
            for l, r in zip(a, b)]


def render(rate, arm, keys):
    result = []
    for i in range(rate):
        k, offset = divmod(i, rate//6)
        if not offset or arm == "hold":
            image = keys[k]
        elif arm == "draw" or (arm == "repair" and k in (1, 2, 4, 5)):
            image = draw(Fraction(i, rate))
        else:
            image = blend(keys[k], keys[(k+1) % 6], Fraction(6*offset, rate))
        result.append(image)
    return result


def measure(rate, arm, output, truth):
    def positions(frame, color):
        return {i for i, pixel in enumerate(frame) if pixel == color}

    def center(frame):
        xs = [i % W for i, pixel in enumerate(frame) if pixel[1] > 12 and pixel[1] > pixel[2] and pixel[0] < pixel[1]]
        return Fraction(sum(xs), len(xs)) if xs else None

    misses = ghosts = edges = contacts = lines = unresolved = 0
    drift = [0]
    for image, ref in zip(output, truth):
        misses += positions(image, RED) != positions(ref, RED)
        ghosts += any(24 <= p[3] < 255 and p != (20, 95, 91, 128) and not q[3] for p, q in zip(image, ref))
        edges += any(p[3] != q[3] for p, q in zip(image, ref))
        lines += positions(image, INK) != positions(ref, INK)
        contacts += (INK in image[43*W:]) != (INK in ref[43*W:])
        a, b = center(image), center(ref)
        if a is None or b is None:
            unresolved += 1
        else:
            drift.append(abs(a-b))
    fresh = {"draw": rate-6, "repair": 4*(rate//6-1)}.get(arm, 0)
    mixed = rate-6-fresh if arm in ("blend", "repair") else 0
    return [rate, arm, fresh, mixed, misses, ghosts, edges, lines, contacts,
            int(output[-1] != truth[-1]), round(float(max(drift)), 2), unresolved]


KEYS = [draw(Fraction(k, 6)) for k in range(6)]
REV = sha256(bytes(c for key in KEYS for pixel in key for c in pixel)).hexdigest()


def rows():
    for rate in RATES:
        truth = [draw(Fraction(i, rate)) for i in range(rate)]
        for arm in ARMS:
            start = time.perf_counter_ns()
            frames = render(rate, arm, KEYS)
            elapsed = time.perf_counter_ns() - start
            yield measure(rate, arm, frames, truth), elapsed


class Dense(base["Project"]):
    def test_schedule(self):
        for rate in RATES:
            for drawing in (6, rate):
                self.spec.update(generation_rate=drawing, playback_rate=rate,
                                 keys=[dict(time=str(Fraction(i, 6))) for i in range(6)])
                plan = self.plan()
                self.assertEqual(plan["frames"], [i*drawing//rate for i in range(rate)])
                self.assertEqual([Fraction(s["time"]) for s in plan["slots"]],
                                 [Fraction(i, drawing) for i in range(drawing)])

    def test_bounds_and_turns(self):
        self.assertEqual(draw(Fraction(1)), KEYS[0])
        for rate in RATES:
            full, held, mixed, fixed = [render(rate, arm, KEYS) for arm in ARMS]
            for frames in (full, held, mixed, fixed):
                self.assertEqual(frames[::rate//6], KEYS)
            self.assertEqual(full, fixed)
            self.assertEqual(mixed[1], full[1])
            self.assertNotEqual(mixed[-1], full[-1])
            self.assertNotEqual(held[-1], full[-1])

    def test_record(self):
        report = REPORT.read_text()
        self.assertIn(REV, report)
        for values, elapsed in rows():
            self.assertGreater(elapsed, 0)
            self.assertIn("| " + " | ".join(map(str, values)) + " |", report)
        self.assertIn("No implementation change", report)


if __name__ == "__main__":
    unittest.main()
