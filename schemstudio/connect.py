''' Connectivity of a drawing: nets, loose wire ends, near misses and unconnected parts.

Pure data (no Qt): works on the document and the pin positions of the built parts.
Two things touch when they share a point (to schemdraw's 5 decimals, see build.pkey),
or when a wire end, wire corner or pin lies inside a wire segment (a T-junction).
Wires that merely cross are not connected.
'''
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from . import catalog
from .build import pkey, split_arrow
from .model import Document

NEAR = 0.1     # points closer than this (drawing units) that do not touch are reported as a gap
EPS = 1e-6
# two-point elements that are plain conductors (other two-point elements are drawing aids)
CONDUCTORS = {'elm.Line', 'elm.Wire', 'elm.BusLine', 'elm.DataBusLine'}
# anchors of these are cells and corners, not connection points
NOT_ELECTRICAL = {'Logic: Kmap, Tables & Timing'}
# block diagrams are often joined with arrows, which do not count as connections: never
# report these parts as unconnected
NO_OPEN_CHECK = {'Flowchart', 'Signal Processing', 'Pictorial'}
NO_OPEN_TYPES = {'elm.Arrowhead'}


def electrical(ctype: str) -> bool:
    ''' Does this element connect to wires (as opposed to arrows, arcs, boxes, annotations)? '''
    spec = catalog.CATALOG.get(ctype)
    if spec is None or spec.category in NOT_ELECTRICAL:
        return False
    if spec.kind == catalog.NORMAL:
        return True
    return ctype in CONDUCTORS


def _inside(p, a, b) -> bool:
    ''' p strictly inside segment a-b (not at its ends) '''
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    if L2 < EPS:
        return False
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2
    if t <= EPS or t >= 1 - EPS:
        return False
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy) < 1e-4


def _closest(p, a, b):
    ''' Closest point to p on segment a-b, and whether it lies strictly inside '''
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 < EPS else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
    return (a[0] + t * dx, a[1] + t * dy), EPS < t < 1 - EPS


def fmt_pt(p) -> str:
    return f'({round(p[0], 4):g}, {round(p[1], 4):g})'


@dataclass
class Net:
    wires: list      # wire ids
    pins: list       # [(component id, pin name, (x, y))]


@dataclass
class Issue:
    ''' A connection problem.  kind: 'gap' (almost touching), 'loose' (wire end connected
        to nothing) or 'open' (part pin not connected).
    '''
    kind: str
    text: str
    pos: tuple                                   # where to look (drawing coordinates)
    ids: list                                    # components / wires involved
    marks: list = field(default_factory=list)    # points to mark on the sheet
    fix: Optional[tuple] = None                  # ('part', cid, dx, dy) or ('end', wid, end, x, y)
    outline: Optional[str] = None                # part to outline: connected to nothing at all


class Connectivity:
    ''' Which pins and wires touch each other, and the nets they form '''

    def __init__(self, doc: Document, built: dict) -> None:
        self.doc = doc
        self.parent: dict = {}
        self.at: dict = defaultdict(list)          # point key -> nodes that have a point there
        self.pins: dict = {}                       # ('p', cid, name) -> (x, y)
        self.part_pins: dict = {}                  # cid -> [pin nodes]
        self.hseg: dict = defaultdict(list)        # y key -> [(xmin, xmax, wire id)]
        self.vseg: dict = defaultdict(list)        # x key -> [(ymin, ymax, wire id)]
        self.oseg: list = []                       # other segments: (a, b, wire id)
        self.wires = {w.id: w for w in doc.wires if len(w.points) >= 2}
        for w in self.wires.values():
            node = ('w', w.id)
            self._add(node)
            for p in w.points:
                self.at[pkey(p)].append(node)
            for a, b in zip(w.points, w.points[1:]):
                if abs(a[1] - b[1]) < EPS:
                    self.hseg[pkey(a)[1]].append((min(a[0], b[0]), max(a[0], b[0]), w.id))
                elif abs(a[0] - b[0]) < EPS:
                    self.vseg[pkey(a)[0]].append((min(a[1], b[1]), max(a[1], b[1]), w.id))
                else:
                    self.oseg.append((a, b, w.id))
        for c in doc.components:
            b = built.get(c.id)
            if b is None or b.error or not electrical(c.type):
                continue
            nodes = []
            for name, p in b.pins:
                node = ('p', c.id, name)
                self._add(node)
                self.pins[node] = (float(p[0]), float(p[1]))
                self.at[pkey(p)].append(node)
                nodes.append(node)
            self.part_pins[c.id] = nodes
            if c.type in CONDUCTORS:            # a line part joins its two ends
                for n in nodes[1:]:
                    self._union(nodes[0], n)
        for nodes in self.at.values():          # everything at one point is connected
            for n in nodes[1:]:
                self._union(nodes[0], n)
        self.through: dict = {}                 # point key -> wires passing through it
        for k, nodes in self.at.items():
            ws = self.passing(k)
            if ws:
                self.through[k] = ws
                for wid in ws:
                    self._union(nodes[0], ('w', wid))
        # pins and wire corners in NEAR-sized cells, for the near-miss search
        self._cells: dict = defaultdict(list)
        for n, q in self.pins.items():
            self._cells[self._cell(q)].append((q, ('pin', n)))
        for wid, w in self.wires.items():
            for i, q in enumerate(w.points):
                self._cells[self._cell(q)].append(((float(q[0]), float(q[1])), ('vertex', wid, i)))

    @staticmethod
    def _cell(q) -> tuple[int, int]:
        return (math.floor(q[0] / NEAR), math.floor(q[1] / NEAR))

    # ------------------------------------------------------------------ union-find
    def _add(self, n) -> None:
        self.parent.setdefault(n, n)

    def _find(self, n):
        root = n
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[n] != root:
            self.parent[n], n = root, self.parent[n]
        return root

    def _union(self, a, b) -> None:
        ra, rb = self._find(a), self._find(b)
        if ra != rb:
            self.parent[ra] = rb

    # ------------------------------------------------------------------ queries
    def passing(self, k) -> list:
        ''' Wires with a segment that passes through point k (not ending there) '''
        x, y = k
        out = []
        for x0, x1, wid in self.hseg.get(y, ()):
            if x0 + EPS < x < x1 - EPS:
                out.append(wid)
        for y0, y1, wid in self.vseg.get(x, ()):
            if y0 + EPS < y < y1 - EPS:
                out.append(wid)
        for a, b, wid in self.oseg:
            if _inside(k, a, b):
                out.append(wid)
        return out

    def touching(self, node, p) -> bool:
        ''' Does the pin or wire end at p touch anything besides its own part / wire? '''
        k = pkey(p)
        own = node[1]
        for n in self.at.get(k, ()):
            if n != node and n[1] != own:
                return True
        return any(w != own for w in self.through.get(k, ()))

    def others_free(self, cid: str, node) -> bool:
        ''' Is no other pin of this part connected?  Then moving the part is a safe fix. '''
        return all(not self.touching(n, self.pins[n]) for n in self.part_pins.get(cid, ()) if n != node)

    def net(self, node) -> Optional[Net]:
        if node not in self.parent:
            return None
        root = self._find(node)
        wires = [wid for wid in self.wires if self._find(('w', wid)) == root]
        pins = [(n[1], n[2], p) for n, p in self.pins.items() if self._find(n) == root]
        return Net(wires, pins)

    def nearest(self, p, tol: float, skip_wire: Optional[str] = None, skip_part: Optional[str] = None):
        ''' Closest pin, wire corner or point on a wire within tol of p:
            (distance, (x, y), what) with what = ('pin', node), ('vertex', wid, index) or
            ('segment', wid, index).  Pins win ties.
        '''
        best = None

        def consider(d, q, what):
            nonlocal best
            if 1e-9 < d <= tol and (best is None or d < best[0] - 1e-12 or
                                    (abs(d - best[0]) <= 1e-12 and what[0] == 'pin' != best[2][0])):
                best = (d, (float(q[0]), float(q[1])), what)
        r = max(1, math.ceil(tol / NEAR))
        ci, cj = self._cell(p)
        for i in range(ci - r, ci + r + 1):
            for j in range(cj - r, cj + r + 1):
                for q, what in self._cells.get((i, j), ()):
                    if what[0] == 'pin' and what[1][1] == skip_part:
                        continue
                    if what[0] == 'vertex' and what[1] == skip_wire:
                        continue
                    consider(math.dist(p, q), q, what)
        for wid, w in self.wires.items():
            if wid == skip_wire:
                continue
            for i, (a, b) in enumerate(zip(w.points, w.points[1:])):
                q, inside = _closest(p, a, b)
                if inside:
                    consider(math.dist(p, q), q, ('segment', wid, i))
        return best


def part_name(c) -> str:
    return c.name or catalog.get(c.type).name


def find_issues(doc: Document, built: dict, conn: Optional[Connectivity] = None,
                near: float = NEAR) -> list[Issue]:
    ''' Loose wire ends, near misses (with a fix where one is safe) and unconnected parts '''
    g = conn or Connectivity(doc, built)
    comps = {c.id: c for c in doc.components}

    def pin_label(node) -> str:
        c = comps.get(node[1])
        return f'{part_name(c)}.{node[2]}' if c is not None else node[2]

    def partner(what) -> str:
        if what[0] == 'pin':
            return pin_label(what[1])
        w = g.wires.get(what[1])
        if what[0] == 'vertex' and w is not None and what[2] in (0, len(w.points) - 1):
            return 'a wire end'
        return 'a wire'

    out: list[Issue] = []
    covered_pins: set = set()
    covered_ends: set = set()

    # ---- wire ends
    for w in g.wires.values():
        astart, aend = split_arrow(w.arrow)
        last = len(w.points) - 1
        for end, idx in ((0, 0), (-1, last)):
            if (w.id, idx) in covered_ends or (astart if end == 0 else aend):
                continue        # reported already, or ends in an arrowhead / terminal circle on purpose
            p = tuple(w.points[idx])
            if g.touching(('w', w.id), p):
                continue
            hit = g.nearest(p, near, skip_wire=w.id)
            if hit is None:
                out.append(Issue('loose', f'Loose wire end at {fmt_pt(p)}', p, [w.id], [p]))
                continue
            d, q, what = hit
            ids = [w.id]
            fix = ('end', w.id, end, q[0], q[1])
            if what[0] == 'pin':
                node = what[1]
                covered_pins.add(node)
                ids.append(node[1])
                if g.others_free(node[1], node):     # the part hangs on this pin alone: move it
                    fix = ('part', node[1], p[0] - q[0], p[1] - q[1])
            else:
                ids.append(what[1])
                w2 = g.wires.get(what[1])
                if what[0] == 'vertex' and w2 is not None and what[2] in (0, len(w2.points) - 1):
                    covered_ends.add((what[1], what[2]))
            out.append(Issue('gap', f'Wire end misses {partner(what)} by {d:.2g}', p, ids,
                             [p, q], fix))

    # ---- part pins
    for c in doc.components:
        nodes = g.part_pins.get(c.id)
        if not nodes:
            continue
        free = [n for n in nodes if not g.touching(n, g.pins[n])]
        for n in free:
            if n in covered_pins:
                continue
            p = g.pins[n]
            hit = g.nearest(p, near, skip_part=c.id)
            if hit is None:
                continue
            d, q, what = hit
            covered_pins.add(n)
            fix = None
            if g.others_free(c.id, n):
                fix = ('part', c.id, q[0] - p[0], q[1] - p[1])
            elif what[0] == 'pin' and g.others_free(what[1][1], what[1]):
                fix = ('part', what[1][1], p[0] - q[0], p[1] - q[1])
            if what[0] == 'pin':
                covered_pins.add(what[1])
            ids = [c.id, what[1][1] if what[0] == 'pin' else what[1]]
            text = f'{pin_label(n)} misses {partner(what)} by {d:.2g}'
            if fix is None:
                text += ' (move it by hand)'
            out.append(Issue('gap', text, p, ids, [p, q], fix))

        # ---- unconnected parts (only real pins: compass points of boxes and tables do not count)
        spec = catalog.get(c.type)
        if spec.category in NO_OPEN_CHECK or c.type in NO_OPEN_TYPES:
            continue
        real = [n for n in nodes if catalog.pin_rank(n[2]) == 0]
        if not real:
            continue
        open_ = [n for n in real if n in free and n not in covered_pins]
        if len(real) <= 2 or spec.twoterm or c.type in CONDUCTORS:
            for n in open_:
                out.append(Issue('open', f'{pin_label(n)} is not connected', g.pins[n], [c.id],
                                 [g.pins[n]]))
        elif open_ and all(n in free for n in real):
            pts = [g.pins[n] for n in real]
            cx = sum(p[0] for p in pts) / len(pts)
            cy = sum(p[1] for p in pts) / len(pts)
            # one outline instead of a square on every anchor (an opamp has 9, a DB25 25)
            out.append(Issue('open', f'{part_name(c)} is not connected to anything', (cx, cy), [c.id],
                             outline=c.id))
    return out
