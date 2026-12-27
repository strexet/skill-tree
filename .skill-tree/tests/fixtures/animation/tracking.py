"""Small original orthographic test scenes. Each endpoint can carry either marker."""
import hashlib
import math
import struct
import zlib

W = 72
RED, BLUE = bytes.fromhex('e33428'), bytes.fromhex('176ce8')
CLASSES = ('animal', 'silhouette', 'crossing', 'occlusion', 'mirror', 'long')


def frame(kind, index, length, fault):
    image = bytearray(bytes.fromhex('edf3f4') * W * W)
    def disk(x, y, radius, color):
        for v in range(y-radius, y+radius+1):
            for u in range(x-radius, x+radius+1):
                if (u-x)**2 + (v-y)**2 <= radius**2 and 0 <= u < W and 0 <= v < W:
                    offset = 3*(v*W+u)
                    image[offset:offset+3] = color
    def line(x, y, u, v, size, color):
        n = max(1, abs(u-x), abs(v-y))
        for i in range(n+1):
            disk(round(x+(u-x)*i/n), round(y+(v-y)*i/n), size, color)
    phase = index/(length-1)
    angle = 2*math.pi*phase
    center = 36+round(4*math.sin(angle))
    shift = 17 + round(4*math.sin(angle))
    if kind == 'crossing':
        shift = round(20*math.cos(angle))
    if kind == 'mirror':
        shift = 16 if phase < .5 else -16
    if kind == 'long':
        shift = round(17*math.cos(angle*3))
    joint = [(center-shift, 50+round(4*math.sin(angle))), (center+shift, 59-round(4*math.sin(angle)))]
    hidden = kind == 'occlusion' and index in [4, 5]
    dark, light = bytes.fromhex('263a48'), bytes.fromhex('658594')
    if kind == 'animal':
        line(center-11, 25, center+9, 25, 9, dark)
        disk(center+11, 16, 8, dark)
        line(center+6, 12, center+5, 6, 2, dark)
        line(center-15, 25, center-24, 16, 4, dark)
        disk(center+14, 15, 1, bytes.fromhex('ffffff'))
    else:
        disk(center, 16, 10, dark)
        line(center, 23, center, 35, 7, dark)
        line(center-4, 15, center+4, 15, 1, bytes.fromhex('ffffff'))
    for i, (x, y) in enumerate(joint):
        line(center+(-6 if not i else 6), 28, x, y, 2, light if i else dark)
        disk(x, y, 3, (RED, BLUE)[i ^ fault])
    if hidden:
        x, y = joint[0]
        line(x-7, y, x+7, y, 6, bytes.fromhex('a4b4bb'))
    return bytes(image), joint, hidden


def series(kind, bad):
    count = 60 if kind == 'long' else 12
    start = count//2
    return [frame(kind, i, count, bad and start <= i < start+3) for i in range(count)]


def sheet(frames):
    def chunk(name, data):
        return struct.pack('>I', len(data))+name+data+struct.pack('>I', zlib.crc32(name+data))
    width = W*6
    height = W*(len(frames)//6)
    rows = bytearray()
    for i in range(0, len(frames), 6):
        for y in range(W):
            rows.append(0)
            for raw, _, _ in frames[i:i+6]:
                rows.extend(raw[3*y*W:3*(y+1)*W])
    header = struct.pack('>2I5B', width, height, 8, 2, 0, 0, 0)
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR', header)+chunk(b'IDAT', zlib.compress(rows))+chunk(b'IEND', b'')


def marker(raw, color):
    # Synthetic colors occur only on a marker, never in the character or background.
    hits = []
    pos = raw.find(color)
    while pos >= 0:
        if pos % 3 == 0:
            hits.append((pos//3 % W, pos//(W*3)))
        pos = raw.find(color, pos+3)
    if hits:
        return tuple(sum(axis)/len(axis) for axis in zip(*hits))


def score(frames, method):
    prior = frames[0][1]
    result = []
    for i, (raw, joints, _) in enumerate(frames):
        a, b = marker(raw, RED), marker(raw, BLUE)
        if not a or not b:
            result.append(None)
            continue
        if method == 'pixels':
            guides = prior
        elif method == 'pose':
            lo, hi = i//5*5, min(i//5*5+5, len(frames)-1)
            t = (i-lo)/max(1, hi-lo)
            guides = [[x+(y-x)*t for x, y in zip(l, h)] for l, h in zip(frames[lo][1], frames[hi][1])]
        else:
            assert method == 'projection'
            guides = joints
        def error(one, two):
            return math.dist(one, guides[0])+math.dist(two, guides[1])
        direct, swapped = error(a, b), error(b, a)
        if abs(direct-swapped) <= 1:
            result.append(None)
            continue
        prior = (a, b) if direct < swapped else (b, a)
        result.append(swapped < direct)
    return result


def trials(labels, annotations):
    import time
    for i, (kind, fault) in enumerate(labels):
        frames = series(kind, fault)
        n = len(frames)
        key = '%02d' % i
        digest = hashlib.sha256(b''.join(raw for raw, _, _ in frames)).hexdigest()
        for method in ('pixels', 'pose', 'projection', 'review'):
            start = time.perf_counter_ns()
            if method == 'review':
                note = annotations['cases'][key]
                assert note['decision'] in ('swap', 'uncertain', 'clean')
                states = [None if note['decision'] == 'uncertain' else
                          note['decision'] == 'swap' and note['first'] <= j <= note['last'] for j in range(n)]
                recovered = note['recovered']
                elapsed = None
            else:
                states = score(frames, method)
                elapsed = time.perf_counter_ns()-start
                recovered = states[-1] is False
            challenge = states[n//2:n//2+3]
            yield dict(shot=key, kind=kind, method=method, fault=fault, frames=n, digest=digest,
                       missed=int(fault and True not in challenge),
                       false_alarm=int(not fault and True in states),
                       recovered=int(fault and recovered), unresolved=states.count(None),
                       review_frames=n if method == 'review' else sum(x is not False for x in states),
                       detected=[i for i, v in enumerate(states) if v], elapsed_ns=elapsed)
