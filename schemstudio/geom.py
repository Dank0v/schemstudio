''' Small geometry helpers for wires (drawing coordinates, y up). '''
from __future__ import annotations

import bisect
import math

EPS = 1e-6


def on_grid(v: float, g: float) -> bool:
    return g > 0 and abs(v / g - round(v / g)) < 1e-6


class SnapIndex:
    ''' Points to snap onto, and reference points to line up with.

        points: [(x, y, tag)] that a dragged point snaps onto (pins, wire ends)
        refs:   [(x, y, tag)] for alignment guides (pins)
        tag is the owner (component or wire id), so a query can skip what is being moved.
    '''

    def __init__(self, points=(), refs=()) -> None:
        self._pts = sorted(((float(x), float(y), t) for x, y, t in points), key=lambda p: p[0])
        self._px = [p[0] for p in self._pts]
        refs = [(float(x), float(y), t) for x, y, t in refs]
        self._refs = (sorted(refs, key=lambda r: r[0]), sorted(refs, key=lambda r: r[1]))
        self._keys = ([r[0] for r in self._refs[0]], [r[1] for r in self._refs[1]])

    def nearest(self, x: float, y: float, tol: float, skip=frozenset()):
        ''' (distance, (x, y)) of the closest point within tol, or None '''
        best = None
        i = bisect.bisect_left(self._px, x - tol)
        while i < len(self._pts) and self._px[i] <= x + tol:
            px, py, tag = self._pts[i]
            i += 1
            if tag in skip:
                continue
            d = math.hypot(px - x, py - y)
            if d <= tol and (best is None or d < best[0]):
                best = (d, (px, py))
        return best

    def line_up(self, axis: int, v: float, tol: float, near=None, skip=frozenset()):
        ''' Reference point whose x (axis 0) or y (axis 1) is closest to v, within tol:
            (distance, (x, y)) or None.  Among equally close ones, the one nearest to
            `near` on the other axis, which keeps the guide line short.
        '''
        items, keys = self._refs[axis], self._keys[axis]
        best = None
        i = bisect.bisect_left(keys, v - tol)
        while i < len(items) and keys[i] <= v + tol:
            r = items[i]
            i += 1
            if r[2] in skip:
                continue
            k = (round(abs(r[axis] - v), 9), abs(r[1 - axis] - near) if near is not None else 0.0)
            if best is None or k < best[0]:
                best = (k, r)
        return None if best is None else (best[0][0], (best[1][0], best[1][1]))


def same(a, b) -> bool:
    return abs(a[0] - b[0]) < EPS and abs(a[1] - b[1]) < EPS


def simplify(points: list) -> list:
    ''' Drop repeated points and middle points of straight runs '''
    pts: list = []
    for p in points:
        p = [float(p[0]), float(p[1])]
        if not pts or not same(pts[-1], p):
            pts.append(p)
    changed = True
    while changed and len(pts) > 2:
        changed = False
        for i in range(1, len(pts) - 1):
            a, b, c = pts[i - 1], pts[i], pts[i + 1]
            cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
            dot = (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1])
            if abs(cross) < EPS and dot >= 0:
                del pts[i]
                changed = True
                break
    return pts


def length(points: list) -> float:
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def _stretch_one(pts: list, end: int, new) -> list:
    ''' Move one end of the polyline, keeping the attached segment's direction '''
    new = [float(new[0]), float(new[1])]
    i = 0 if end == 0 else len(pts) - 1
    j = 1 if end == 0 else len(pts) - 2
    old = pts[i]
    nb = pts[j]
    horiz = abs(old[1] - nb[1]) < EPS and abs(old[0] - nb[0]) > EPS
    vert = abs(old[0] - nb[0]) < EPS and abs(old[1] - nb[1]) > EPS
    if len(pts) == 2:
        if horiz and abs(new[1] - nb[1]) > EPS:
            corner = [new[0], nb[1]]
        elif vert and abs(new[0] - nb[0]) > EPS:
            corner = [nb[0], new[1]]
        else:
            corner = None
        if corner is not None:
            return [new, corner, nb] if end == 0 else [nb, corner, new]
        pts[i] = new
        return pts
    if horiz:
        nb[1] = new[1]
    elif vert:
        nb[0] = new[0]
    pts[i] = new
    return pts


def stretch(points: list, moves: dict) -> list:
    ''' Move wire ends (moves: {0: new_start, -1: new_end}) keeping the wire
        orthogonal. If both ends move by the same offset the wire is translated.
    '''
    pts = [list(map(float, p)) for p in points]
    if len(pts) < 2 or not moves:
        return pts
    if 0 in moves and -1 in moves:
        d0 = (moves[0][0] - pts[0][0], moves[0][1] - pts[0][1])
        d1 = (moves[-1][0] - pts[-1][0], moves[-1][1] - pts[-1][1])
        if abs(d0[0] - d1[0]) < EPS and abs(d0[1] - d1[1]) < EPS:
            return [[p[0] + d0[0], p[1] + d0[1]] for p in pts]
    for end in (0, -1):
        if end in moves:
            pts = _stretch_one(pts, end, moves[end])
    return simplify(pts)


def move_segment(points: list, i: int, dx: float, dy: float) -> list:
    ''' Drag segment i (points i..i+1) sideways, keeping the wire ends in place '''
    pts = [list(map(float, p)) for p in points]
    a, b = pts[i], pts[i + 1]
    if abs(a[1] - b[1]) < EPS:        # horizontal: only vertical motion
        dx = 0.0
    elif abs(a[0] - b[0]) < EPS:      # vertical: only horizontal motion
        dy = 0.0
    na = [a[0] + dx, a[1] + dy]
    nb = [b[0] + dx, b[1] + dy]
    out = pts[:i]
    out += [a, na] if i == 0 else [na]
    out += [nb, b] if i + 1 == len(pts) - 1 else [nb]
    out += pts[i + 2:]
    return simplify(out)


def move_vertex(points: list, i: int, new) -> list:
    ''' Drag vertex i. Wire ends are moved directly. For a corner, the adjacent
        segments keep their direction: interior neighbours slide along, and next
        to a wire end a short jog is inserted so the end stays where it is.
    '''
    pts = [list(map(float, p)) for p in points]
    new = [float(new[0]), float(new[1])]
    last = len(pts) - 1
    if i in (0, last):
        pts[i] = new
        return simplify(pts)
    old = pts[i]
    before, after = pts[:i], pts[i + 1:]

    def adjust(nb, is_end):
        horiz = abs(old[1] - nb[1]) < EPS and abs(old[0] - nb[0]) > EPS
        vert = abs(old[0] - nb[0]) < EPS and abs(old[1] - nb[1]) > EPS
        if not (horiz or vert):
            return None
        if is_end:   # keep the end fixed, add a jog
            return [nb[0], new[1]] if horiz else [new[0], nb[1]]
        if horiz:
            nb[1] = new[1]
        else:
            nb[0] = new[0]
        return None
    jog_b = adjust(before[-1], i - 1 == 0)
    jog_a = adjust(after[0], i + 1 == last)
    out = before + ([jog_b] if jog_b else []) + [new] + ([jog_a] if jog_a else []) + after
    return simplify(out)


def seg_distance(p, a, b) -> tuple[float, tuple[float, float]]:
    ''' Distance from p to segment a-b and the closest point '''
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 < EPS else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    c = (ax + t * dx, ay + t * dy)
    return math.dist(p, c), c


def rot90(p, c, k: int = 1):
    ''' Rotate p about c by k*90 degrees (counter-clockwise, y up) '''
    x, y = p[0] - c[0], p[1] - c[1]
    for _ in range(k % 4):
        x, y = -y, x
    return [round(c[0] + x, 6) + 0.0, round(c[1] + y, 6) + 0.0]
