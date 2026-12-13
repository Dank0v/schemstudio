''' Editing operations on the document (shared by canvas, inspector and menus). '''
from __future__ import annotations

import copy
import json
import math
import os
import re
import warnings
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

from PySide6.QtCore import QObject, Signal

from . import build, catalog, connect, fileio, geom
from .build import junction_id, junction_point, pkey, split_junctions
from .catalog import ATTACH, ATTACH_LIST, NORMAL, RECT, TWOPOINT
from .model import DEFAULT_GRID, Component, Document, History, Settings, Wire
from .render import Built, Renderer, make_component


def quiet_disconnect(signal, slot) -> None:
    ''' Disconnect a slot that may not be connected (PySide only warns about that) '''
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)
        try:
            signal.disconnect(slot)
        except (RuntimeError, TypeError):
            pass


@dataclass
class SaveReport:
    ''' What Editor.save did besides writing the drawing '''
    figure: Optional[str] = None      # linked figure that was exported again
    error: Optional[str] = None       # why the linked figure could not be exported
    unlinked: Optional[str] = None    # figure that a "save as" copy is no longer linked to
    warnings: list = field(default_factory=list)   # texts in the figure drawn as plain text


class Editor(QObject):
    changed = Signal()            # document content changed
    selectionChanged = Signal()
    stateChanged = Signal()       # file name / dirty / undo availability
    gridChanged = Signal(float)   # the snap grid changed (not part of the content / undo)
    message = Signal(str)

    def __init__(self, default_grid: float = DEFAULT_GRID) -> None:
        super().__init__()
        self.default_grid = default_grid if default_grid > 0 else DEFAULT_GRID
        self.doc = Document()
        self.doc.grid = self.default_grid
        self.history = History()
        self.renderer = Renderer()
        self.selection: list[str] = []
        self.path: Optional[str] = None
        self.built: dict[str, Built] = {}
        self.junction_points: list = []      # automatic junction dots that are drawn
        self.removed_junctions: list = []    # junctions whose dot the user removed
        self.issues: list = []               # connection problems (connect.find_issues)
        self.version = 0                     # bumped on every rebuild
        self._conn: Optional[connect.Connectivity] = None
        self._saved = ''
        self._saved_grid = self.doc.grid
        self._saved_export: Optional[dict] = None
        self.disk_text: Optional[str] = None   # what was last read from / written to self.path
        self._reset_history()

    # ------------------------------------------------------------------ core
    def _reset_history(self) -> None:
        self._normalize()
        self._rebuild()
        snap = self.doc.snapshot()
        self.history.reset(snap)
        self._saved = snap
        self._saved_grid = self.doc.grid
        self._saved_export = copy.deepcopy(self.doc.export)

    @property
    def dirty(self) -> bool:
        return (self.history.current != self._saved or abs(self.doc.grid - self._saved_grid) > 1e-12
                or self.doc.export != self._saved_export)

    def _rebuild(self) -> None:
        self.built = self.renderer.build_all(self.doc)
        pin_sets = [{pkey(p) for _, p in b.pins} for b in self.built.values() if b.pins]
        self.junction_points, self.removed_junctions = split_junctions(self.doc, pin_sets)
        jids = {junction_id(p) for p in self.junction_points + self.removed_junctions}
        self.selection = [s for s in self.selection if not s.startswith('j:') or s in jids]
        self.version += 1
        try:
            self._conn = connect.Connectivity(self.doc, self.built)
            self.issues = connect.find_issues(self.doc, self.built, self._conn)
        except Exception:            # never let the checker break editing
            import traceback
            traceback.print_exc()
            self._conn, self.issues = None, []

    def net_of_wire(self, wid: str) -> Optional[connect.Net]:
        ''' The net a wire belongs to: its wires and the part pins it reaches '''
        if self._conn is None or wid not in self._conn.wires:
            return None
        return self._conn.net(('w', wid))

    def _normalize(self) -> None:
        wires = []
        for w in self.doc.wires:
            w.points = geom.simplify(w.points)
            if len(w.points) >= 2 and geom.length(w.points) > geom.EPS:
                wires.append(w)
        self.doc.wires = wires
        ids = {c.id for c in self.doc.components}
        keep = []
        for c in self.doc.components:
            spec = catalog.CATALOG.get(c.type)
            if spec is not None and spec.kind in (ATTACH, ATTACH_LIST):
                c.targets = [t for t in c.targets if t in ids]
                if not c.targets or (spec.key == 'elm.LoopCurrent' and len(c.targets) != 4):
                    continue
            keep.append(c)
        self.doc.components = keep
        valid = {c.id for c in self.doc.components} | {w.id for w in self.doc.wires}
        self.selection = [s for s in self.selection if s in valid or s.startswith('j:')]

    def commit(self, label: str) -> None:
        self._normalize()
        self._rebuild()
        if self.doc.settings.auto_dots:
            # forget removed dots whose junction no longer exists
            live = {pkey(p) for p in self.removed_junctions}
            self.doc.hidden_dots = [p for p in self.doc.hidden_dots if pkey(p) in live]
        self.history.push(label, self.doc.snapshot())
        self.changed.emit()
        self.selectionChanged.emit()
        self.stateChanged.emit()

    def refresh(self) -> None:
        ''' Rebuild and redraw without creating an undo step '''
        self._rebuild()
        self.changed.emit()

    # ------------------------------------------------------------------ selection
    def set_selection(self, ids: Iterable[str]) -> None:
        ids = list(dict.fromkeys(ids))
        if ids != self.selection:
            self.selection = ids
            self.selectionChanged.emit()

    def selected_components(self) -> list[Component]:
        return [c for c in (self.doc.component(i) for i in self.selection) if c is not None]

    def selected_wires(self) -> list[Wire]:
        return [w for w in (self.doc.wire(i) for i in self.selection) if w is not None]

    def select_all(self) -> None:
        self.set_selection([c.id for c in self.doc.components] + [w.id for w in self.doc.wires])

    # ------------------------------------------------------------------ files
    def new(self) -> None:
        self.doc = Document()
        self.doc.grid = self.default_grid
        self.path = None
        self.disk_text = None
        self.selection = []
        self.renderer = Renderer()
        self._reset_history()
        self.changed.emit()
        self.selectionChanged.emit()
        self.stateChanged.emit()

    def open(self, path: str) -> None:
        with open(path, 'r', encoding='utf-8') as f:
            text = f.read()
        doc = Document.from_json(text)
        unknown = sorted({c.type for c in doc.components if c.type not in catalog.CATALOG})
        doc.components = [c for c in doc.components if c.type in catalog.CATALOG]
        self.doc = doc
        self.path = path
        self.disk_text = text
        self.selection = []
        self.renderer = Renderer()
        self._reset_history()
        self.changed.emit()
        self.selectionChanged.emit()
        self.stateChanged.emit()
        if unknown:
            self.message.emit('Skipped unknown element types: ' + ', '.join(unknown))

    def recover(self, text: str, path: Optional[str] = None) -> None:
        ''' Load a drawing kept by autosave. It counts as unsaved; saving writes it to path. '''
        doc = Document.from_json(text)
        doc.components = [c for c in doc.components if c.type in catalog.CATALOG]
        self.doc = doc
        self.path = path
        self.disk_text = None
        if path:
            try:
                with open(path, encoding='utf-8') as f:
                    self.disk_text = f.read()   # changes made after this still count as outside
            except OSError:
                pass
        self.selection = []
        self.renderer = Renderer()
        self._reset_history()
        self._saved = ''
        self.changed.emit()
        self.selectionChanged.emit()
        self.stateChanged.emit()

    def open_example(self, path: str) -> None:
        self.open(path)
        self.path = None
        self.disk_text = None
        self._saved = ''
        self.stateChanged.emit()

    def save(self, path: Optional[str] = None) -> SaveReport:
        ''' Write the drawing, then export its linked figure (if it has one).
            Saving under another name drops the link, so a variant never overwrites the
            figure of the original. The file is replaced in one step (fileio.write_text):
            a failed save leaves the previous version on disk as it was.
        '''
        path = path or self.path
        if not path:
            raise ValueError('No file name')
        report = SaveReport()
        if self.doc.export and self.path and os.path.abspath(path) != os.path.abspath(self.path):
            report.unlinked = build.linked_path(self.doc.export, self.path)
            self.doc.export = None
        text = self.doc.to_json()
        fileio.write_text(path, text)
        self.path = path
        self.disk_text = text
        self._saved = self.history.current or ''
        self._saved_grid = self.doc.grid
        self._saved_export = copy.deepcopy(self.doc.export)
        self.stateChanged.emit()
        if self.doc.export:
            ok, info, report.warnings = self.update_linked_figure()
            if ok:
                report.figure = info
            else:
                report.error = info
        return report

    def set_export_link(self, link: Optional[dict]) -> None:
        ''' Link a figure file that is exported again on every save (None: no link).
            Like the grid, the link is saved with the drawing but is not part of undo.
        '''
        link = copy.deepcopy(link) if link else None
        if link == self.doc.export:
            return
        self.doc.export = link
        self.stateChanged.emit()

    def update_linked_figure(self) -> tuple[bool, str, list]:
        ''' Export the linked figure now: (True, file, warnings) or (False, reason, []) '''
        try:
            path, report = build.export_linked(self.doc, self.path)
        except Exception as ex:
            return False, f'{type(ex).__name__}: {ex}' if not isinstance(ex, OSError) else str(ex), []
        return True, path, report.warnings

    # ------------------------------------------------------------------ undo
    def undo(self) -> None:
        r = self.history.undo()
        if r:
            self.doc.restore(r[1])
            self._after_restore(f'Undo {r[0]}')

    def redo(self) -> None:
        r = self.history.redo()
        if r:
            self.doc.restore(r[1])
            self._after_restore(f'Redo {r[0]}')

    def _after_restore(self, msg: str) -> None:
        valid = {c.id for c in self.doc.components} | {w.id for w in self.doc.wires}
        self.selection = [s for s in self.selection if s in valid or s.startswith('j:')]
        self._rebuild()
        self.changed.emit()
        self.selectionChanged.emit()
        self.stateChanged.emit()
        self.message.emit(msg)

    # ------------------------------------------------------------------ pins
    def pins(self) -> list[tuple[str, str, tuple]]:
        ''' All connection points: (component id, anchor name, (x, y)) '''
        out = []
        for cid, b in self.built.items():
            for name, p in b.pins:
                out.append((cid, name, p))
        return out

    def _pin_map(self, cids: Iterable[str]) -> dict[str, dict[str, tuple]]:
        return {cid: dict(self.built[cid].anchors) for cid in cids if cid in self.built}

    def _follow(self, old: dict[str, dict[str, tuple]], skip_wires: set) -> None:
        ''' After components changed, drag the ends of connected wires along '''
        if not old:
            return
        new_built = self.renderer.build_all(self.doc)
        # pins of parts that did not change keep their wires
        static = {pkey(p) for cid, b in self.built.items() if cid not in old for _, p in b.pins}
        moves: dict[tuple, tuple] = {}
        for cid, anchors in old.items():
            b = new_built.get(cid)
            if b is None or b.error:
                continue
            pins = {name for name, _ in self.built[cid].pins} if cid in self.built else set(anchors)
            for name, p in anchors.items():
                if name in pins and name in b.anchors:
                    q = b.anchors[name]
                    if pkey(p) != pkey(q) and pkey(p) not in static:
                        moves.setdefault(pkey(p), q)
        if not moves:
            return
        for w in self.doc.wires:
            if w.id in skip_wires or len(w.points) < 2:
                continue
            m = {}
            for end in (0, -1):
                k = pkey(w.points[end])
                if k in moves:
                    m[end] = list(moves[k])
            if m:
                w.points = geom.stretch(w.points, m)

    # ------------------------------------------------------------------ creation
    def new_component(self, key: str, x: float = 0, y: float = 0) -> Component:
        return make_component(self.doc, key, x, y, renderer=self.renderer)

    def add_component(self, comp: Component, select: bool = True) -> None:
        if self.doc.component(comp.id) is not None or comp.id in {w.id for w in self.doc.wires}:
            comp.id = self.doc.new_id('c')
        if comp.name and comp.name in self.doc.used_names():
            spec = catalog.get(comp.type)
            if spec.refdes:
                self._rename(comp, self.doc.next_name(spec.refdes))
        self.doc.components.append(comp)
        if select:
            self.selection = [comp.id]
        self.commit(f'add {comp.name or catalog.get(comp.type).name}')

    def add_wire(self, points: list, **style) -> Optional[Wire]:
        pts = geom.simplify(points)
        if len(pts) < 2 or geom.length(pts) < geom.EPS:
            return None
        w = Wire(self.doc.new_id('w'), pts, **style)
        self.doc.wires.append(w)
        self.commit('add wire')
        return w

    def attach(self, key: str, targets: list[str]) -> Optional[Component]:
        ''' Create an annotation attached to existing components '''
        spec = catalog.get(key)
        targets = [t for t in targets if self.doc.component(t) is not None
                   and catalog.get(self.doc.component(t).type).kind not in (ATTACH, ATTACH_LIST)]
        if spec.key == 'elm.LoopCurrent':
            if len(targets) != 4:
                self.message.emit('Loop current needs exactly 4 elements around the loop.')
                return None
            targets = self._loop_order(targets)
        elif spec.kind == ATTACH:
            targets = targets[:1]
        if not targets:
            self.message.emit(f'Select the element(s) for {spec.name} first.')
            return None
        comp = self.new_component(key)
        comp.targets = targets
        self.doc.components.append(comp)
        self.selection = [comp.id]
        self.commit(f'add {spec.name}')
        return comp

    def _loop_order(self, ids: list[str]) -> list[str]:
        ''' Order 4 elements as (top, right, bottom, left) for LoopCurrent '''
        def center(i):
            r = self.built[i].bounds if i in self.built else None
            return (r.center().x(), -r.center().y()) if r is not None else (0, 0)
        pts = {i: center(i) for i in ids}
        rest = list(ids)
        top = max(rest, key=lambda i: pts[i][1]); rest.remove(top)
        bot = min(rest, key=lambda i: pts[i][1]); rest.remove(bot)
        right = max(rest, key=lambda i: pts[i][0]); rest.remove(right)
        return [top, right, bot, rest[0]]

    # ------------------------------------------------------------------ edits
    def delete(self, ids: Optional[Iterable[str]] = None) -> None:
        ids = set(ids if ids is not None else self.selection)
        dots = {i for i in ids if i.startswith('j:')}
        ids -= dots
        if dots and not ids:
            self.remove_dots(dots)
            return
        if not ids:
            return
        self._hide_dots(dots)
        self.doc.components = [c for c in self.doc.components if c.id not in ids]
        self.doc.wires = [w for w in self.doc.wires if w.id not in ids]
        self.selection = [s for s in self.selection if s not in ids]
        self.commit('delete')

    # ------------------------------------------------------------------ junction dots
    def is_removed_dot(self, jid: str) -> bool:
        return jid in {junction_id(p) for p in self.removed_junctions}

    def _hide_dots(self, jids: Iterable[str]) -> int:
        shown = {junction_id(p): p for p in self.junction_points}
        n = 0
        for j in jids:
            if j in shown:
                self.doc.hidden_dots.append([shown[j][0], shown[j][1]])
                n += 1
        return n

    def remove_dots(self, jids: Iterable[str]) -> None:
        ''' Remove automatic junction dots (they stay removed until restored) '''
        if self._hide_dots(jids):
            self.commit('remove junction dot')

    def restore_dots(self, jids: Optional[Iterable[str]] = None) -> None:
        ''' Bring removed junction dots back (all of them if jids is None) '''
        if jids is None:
            keys = None
        else:
            keys = {pkey(p) for p in (junction_point(j) for j in jids) if p is not None}
        before = len(self.doc.hidden_dots)
        self.doc.hidden_dots = [] if keys is None else             [p for p in self.doc.hidden_dots if pkey(p) not in keys]
        if len(self.doc.hidden_dots) != before:
            self.commit('restore junction dot')

    def move(self, ids: Iterable[str], dx: float, dy: float, follow: bool = True) -> None:
        ids = set(ids)
        if abs(dx) < geom.EPS and abs(dy) < geom.EPS:
            return
        comps = [c for c in self.doc.components if c.id in ids]
        old = self._pin_map(c.id for c in comps) if follow else {}
        for c in comps:
            c.x += dx
            c.y += dy
            if c.x2 is not None:
                c.x2 += dx
                c.y2 += dy
        moved_pts = set()
        for w in self.doc.wires:
            if w.id in ids:
                moved_pts |= {pkey(p) for p in w.points}
                w.points = [[p[0] + dx, p[1] + dy] for p in w.points]
        # a removed dot stays removed when its wires are moved together with it
        self.doc.hidden_dots = [[p[0] + dx, p[1] + dy] if pkey(p) in moved_pts else p
                                for p in self.doc.hidden_dots]
        self._follow(old, ids)
        self.commit('move')

    def set_wire_points(self, wid: str, points: list) -> None:
        w = self.doc.wire(wid)
        if w is not None:
            w.points = geom.simplify(points)
            self.commit('edit wire')

    def _selection_center(self, comps: list[Component], wires: list[Wire]) -> tuple[float, float]:
        xs, ys = [], []
        for c in comps:
            b = self.built.get(c.id)
            if b is not None and not b.body.isNull():
                r = b.body
                xs += [r.left(), r.right()]
                ys += [-r.top(), -r.bottom()]
            else:
                xs.append(c.x)
                ys.append(c.y)
        for w in wires:
            xs += [p[0] for p in w.points]
            ys += [p[1] for p in w.points]
        if not xs:
            return (0.0, 0.0)
        g = self.doc.grid or 0.5
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        return (round(cx / g) * g, round(cy / g) * g)

    def transform(self, kind: str, ids: Optional[Iterable[str]] = None) -> None:
        ''' kind: 'rot' (90 CCW), 'rotcw', 'mirror' (left-right), 'flip' (up-down) '''
        ids = set(ids if ids is not None else self.selection)
        comps = [c for c in self.doc.components if c.id in ids
                 and catalog.get(c.type).kind not in (ATTACH, ATTACH_LIST)]
        wires = [w for w in self.doc.wires if w.id in ids]
        if not comps and not wires:
            return
        cx, cy = self._selection_center(comps, wires)
        old = self._pin_map(c.id for c in comps)

        def tp(p):
            if kind == 'rot':
                return geom.rot90(p, (cx, cy), 1)
            if kind == 'rotcw':
                return geom.rot90(p, (cx, cy), 3)
            if kind == 'mirror':
                return [2 * cx - p[0], p[1]]
            return [p[0], 2 * cy - p[1]]

        for c in comps:
            spec = catalog.get(c.type)
            c.x, c.y = (round(v, 6) + 0.0 for v in tp((c.x, c.y)))
            if c.x2 is not None:
                c.x2, c.y2 = (round(v, 6) + 0.0 for v in tp((c.x2, c.y2)))
            if spec.kind == NORMAL:
                if kind == 'rot':
                    c.rot = (c.rot + 90) % 360
                elif kind == 'rotcw':
                    c.rot = (c.rot - 90) % 360
                elif kind == 'mirror':
                    c.rot = (180 - c.rot) % 360
                    c.flip = not c.flip
                else:
                    c.rot = (-c.rot) % 360
                    c.flip = not c.flip
        for w in wires:
            w.points = [[round(v, 6) + 0.0 for v in tp(p)] for p in w.points]
        self._follow(old, ids)
        self.commit({'rot': 'rotate', 'rotcw': 'rotate', 'mirror': 'mirror', 'flip': 'flip'}[kind])

    def update_components(self, ids: Iterable[str], fn: Callable[[Component], None], label: str,
                          follow: bool = True) -> None:
        comps = [c for c in (self.doc.component(i) for i in ids) if c is not None]
        if not comps:
            return
        old = self._pin_map(c.id for c in comps) if follow else {}
        for c in comps:
            fn(c)
        self._follow(old, set())
        self.commit(label)

    def update_wires(self, ids: Iterable[str], fn: Callable[[Wire], None], label: str) -> None:
        ws = [w for w in (self.doc.wire(i) for i in ids) if w is not None]
        for w in ws:
            fn(w)
        if ws:
            self.commit(label)

    def update_settings(self, fn: Callable[[Settings], None], label: str = 'drawing settings') -> None:
        fn(self.doc.settings)
        self.commit(label)

    def set_grid(self, g) -> None:
        ''' Change the snap grid.  It is saved with the drawing but is a view setting:
            undo leaves it alone, and new drawings start with the last grid used.
        '''
        try:
            g = round(float(g), 6)
        except (TypeError, ValueError):
            return
        if not (0 < g <= 100) or abs(g - self.doc.grid) < 1e-12:
            return
        self.doc.grid = g
        self.default_grid = g
        self.gridChanged.emit(g)
        self.stateChanged.emit()

    # ------------------------------------------------------------------ connection check
    def fix_connections(self) -> int:
        ''' Close the near-miss gaps found by the connection check, as one undo step.
            Returns how many were closed.
        '''
        done, tried = 0, set()
        for _ in range(500):
            issue = next((i for i in self.issues if i.fix and i.fix not in tried), None)
            if issue is None:
                break
            tried.add(issue.fix)
            if self._apply_fix(issue.fix):
                done += 1
                self._normalize()
                self._rebuild()
        if done:
            self.commit('close gaps')
        return done

    def _apply_fix(self, fix: tuple) -> bool:
        if fix[0] == 'part':           # move a part that hangs on the gap alone
            _, cid, dx, dy = fix
            c = self.doc.component(cid)
            if c is None:
                return False
            c.x, c.y = round(c.x + dx, 9) + 0.0, round(c.y + dy, 9) + 0.0
            if c.x2 is not None:
                c.x2, c.y2 = round(c.x2 + dx, 9) + 0.0, round(c.y2 + dy, 9) + 0.0
            return True
        if fix[0] == 'end':            # move a wire end onto the pin / wire it misses
            _, wid, end, x, y = fix
            w = self.doc.wire(wid)
            if w is None:
                return False
            w.points = geom.stretch(w.points, {end: [x, y]})
            return True
        return False

    def reorder(self, ids: Iterable[str], front: bool) -> None:
        ''' Bring to front / send to back (drawing order) '''
        ids = set(ids)
        sel = [c for c in self.doc.components if c.id in ids]
        rest = [c for c in self.doc.components if c.id not in ids]
        self.doc.components = rest + sel if front else sel + rest
        self.commit('reorder')

    # ------------------------------------------------------------------ two-terminal leads
    def lead_geometry(self, cid: str) -> Optional[tuple[float, float, float]]:
        ''' (body length, start lead, end lead) of a placed two-terminal element.
            schemdraw's .length() sets body + both leads, .shift() moves the body between them.
        '''
        b = self.built.get(cid)
        if b is None or b.error:
            return None
        A = b.anchors
        if not all(k in A for k in ('start', 'end', 'istart', 'iend')):
            return None
        return (math.dist(A['istart'], A['iend']), math.dist(A['start'], A['istart']),
                math.dist(A['iend'], A['end']))

    @staticmethod
    def apply_leads(comp: Component, body: float, start: float, end: float, unit: float) -> None:
        ''' Store lead lengths as schemdraw length/shift (start point stays in place) '''
        start, end = max(0.0, start), max(0.0, end)
        total = body + start + end
        s = (start - end) / (start + end) if start + end > 1e-9 else 0.0
        comp.shift = round(s, 6) if abs(s) > 1e-9 else 0.0
        comp.length = None if (abs(total - unit) < 1e-6 and comp.shift == 0) else round(total, 6)

    def set_leads(self, cid: str, start: Optional[float] = None, end: Optional[float] = None,
                  total: Optional[float] = None) -> None:
        geo = self.lead_geometry(cid)
        if geo is None:
            return
        body, a, b = geo
        if total is not None:        # keep the ratio between the two leads
            lt = max(0.0, total - body)
            a, b = (lt * a / (a + b), lt * b / (a + b)) if a + b > 1e-9 else (lt / 2, lt / 2)
        if start is not None:
            a = start
        if end is not None:
            b = end
        unit = self.doc.settings.unit
        self.update_components([cid], lambda c: self.apply_leads(c, body, a, b, unit), 'lead length')

    # ------------------------------------------------------------------ clipboard
    def copy_data(self, ids: Optional[Iterable[str]] = None) -> Optional[dict]:
        ids = set(ids if ids is not None else self.selection)
        comps = []
        for c in self.doc.components:
            if c.id not in ids:
                continue
            spec = catalog.get(c.type)
            if spec.kind in (ATTACH, ATTACH_LIST) and not all(t in ids for t in c.targets):
                continue
            comps.append(c.to_dict())
        # attached annotations of copied parts come along
        for c in self.doc.components:
            spec = catalog.get(c.type)
            if c.id not in ids and spec.kind in (ATTACH, ATTACH_LIST) and c.targets \
                    and all(t in ids for t in c.targets):
                comps.append(c.to_dict())
        wires = [w.to_dict() for w in self.doc.wires if w.id in ids]
        if not comps and not wires:
            return None
        return {'schemstudio-clip': 1, 'components': comps, 'wires': wires}

    def paste_data(self, data: dict, dx: float = 1.0, dy: float = -1.0) -> None:
        idmap: dict[str, str] = {}
        new_ids = []
        comps = [Component.from_dict(d) for d in data.get('components', [])]
        for c in comps:
            idmap[c.id] = self.doc.new_id('c')
        for c in comps:
            c.id = idmap[c.id]
            c.targets = [idmap.get(t, t) for t in c.targets]
            c.x += dx
            c.y += dy
            if c.x2 is not None:
                c.x2 += dx
                c.y2 += dy
            spec = catalog.CATALOG.get(c.type)
            if spec is None:
                continue
            if spec.refdes and c.name:
                self._rename(c, self.doc.next_name(spec.refdes))
            elif c.name and c.name in self.doc.used_names():
                c.name = ''
            self.doc.components.append(c)
            new_ids.append(c.id)
        for d in data.get('wires', []):
            w = Wire.from_dict(d)
            w.id = self.doc.new_id('w')
            w.points = [[p[0] + dx, p[1] + dy] for p in w.points]
            self.doc.wires.append(w)
            new_ids.append(w.id)
        self.selection = new_ids
        self.commit('paste')

    def _rename(self, comp: Component, new: str) -> None:
        ''' Rename a component and update labels that show its old name '''
        old = comp.name
        comp.name = new
        m_old = re.match(r'^([A-Za-z]+)(\d+)$', old or '')
        m_new = re.match(r'^([A-Za-z]+)(\d+)$', new)
        forms = {}
        if old:
            forms[old] = new
        if m_old and m_new:
            p, n = m_old.groups()
            q, k = m_new.groups()
            sub = lambda s: s if len(s) == 1 else '{' + s + '}'
            forms[f'${p}_{sub(n)}$'] = f'${q}_{sub(k)}$'
        for lbl in comp.labels:
            if lbl.get('text') in forms:
                lbl['text'] = forms[lbl['text']]
