''' Interactive schematic canvas. '''
from __future__ import annotations

import json
import math
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal, QTimer
from PySide6.QtGui import (QBrush, QColor, QCursor, QKeySequence, QPainter, QPainterPath,
                           QPainterPathStroker, QPen, QPolygonF)
from PySide6.QtWidgets import (QGraphicsItem, QGraphicsRectItem, QGraphicsScene,
                               QGraphicsView, QMenu)

from . import catalog, geom
from .build import junction_id, pkey, wire_recipes, Context
from .catalog import ATTACH, ATTACH_LIST, NORMAL, RECT, TWOPOINT
from .editor import Editor
from .model import Component, Wire
from .qtfigure import P, paint_prims, prims_bounds, qcolor
from .render import Built, render_element

SEL = QColor(30, 144, 255)
MIME = 'application/x-schemstudio-element'

SELECT, PLACE, WIRE, TWOPT, PICK = 'select', 'place', 'wire', 'twopoint', 'pick'


def to_dwg(p: QPointF) -> tuple[float, float]:
    return (p.x(), -p.y())


# ---------------------------------------------------------------------------
# Graphics items
# ---------------------------------------------------------------------------

class ComponentItem(QGraphicsItem):
    def __init__(self, cid: str, built: Built):
        super().__init__()
        self.cid = cid
        self.built = built
        self.hover = False
        self.picked = False
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self._update_z()

    def set_built(self, built: Built) -> None:
        self.prepareGeometryChange()
        self.built = built
        self.setPos(0, 0)
        self._update_z()
        self.update()

    def _update_z(self) -> None:
        self.setZValue(min((p.z for p in self.built.prims), default=1.0))

    def boundingRect(self) -> QRectF:
        return self.built.bounds.adjusted(-0.25, -0.25, 0.25, 0.25)

    def shape(self) -> QPainterPath:
        return self.built.shape()

    def hoverEnterEvent(self, ev):
        self.hover = True
        self.update()

    def hoverLeaveEvent(self, ev):
        self.hover = False
        self.update()

    def paint(self, painter: QPainter, option, widget=None) -> None:
        lod = max(option.levelOfDetailFromTransform(painter.worldTransform()), 1e-6)
        if self.isSelected() or self.picked:
            glow = QColor(SEL if self.isSelected() else QColor(255, 140, 0))
            glow.setAlpha(80)
            paint_prims(painter, self.built.prims, override=glow, extra_width=7 / lod)
        elif self.hover:
            glow = QColor(SEL)
            glow.setAlpha(35)
            paint_prims(painter, self.built.prims, override=glow, extra_width=5 / lod)
        paint_prims(painter, self.built.prims)
        if self.built.error:
            pen = QPen(QColor('red'), 1.5 / lod, Qt.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(self.built.bounds)


class WireItem(QGraphicsItem):
    def __init__(self, wire: Wire, editor: Editor):
        super().__init__()
        self.wid = wire.id
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.hover = False
        self.sig = ''
        self.points: list = []
        self.prims: list = []
        self.path = QPainterPath()
        self._bounds = QRectF()
        self._shape = QPainterPath()
        self.setZValue(2)
        self.set_wire(wire, editor)

    def set_wire(self, wire: Wire, editor: Editor, points: Optional[list] = None) -> None:
        pts = points if points is not None else wire.points
        sig = json.dumps([pts, wire.color, wire.lw, wire.ls, wire.arrow,
                          editor.doc.settings.to_dict()], sort_keys=True)
        self.setPos(0, 0)
        if sig == self.sig:
            return
        self.prepareGeometryChange()
        self.sig = sig
        self.points = [list(p) for p in pts]
        tmp = Wire(wire.id, self.points, wire.color, wire.lw, wire.ls, wire.arrow)
        prims = []
        dwg = editor.renderer.dwgparams(editor.doc.settings)
        for rec in wire_recipes(tmp):
            try:
                e = rec.instantiate(Context())
                e._place((0, 0), 0, **dwg)
                prims += render_element(e, editor.doc.settings)
            except Exception:
                pass
        self.prims = prims
        self.path = QPainterPath()
        if self.points:
            self.path.moveTo(P(*self.points[0]))
            for p in self.points[1:]:
                self.path.lineTo(P(*p))
        stroker = QPainterPathStroker()
        stroker.setWidth(0.3)
        self._shape = stroker.createStroke(self.path)
        self._bounds = prims_bounds(prims).united(self.path.boundingRect())
        self.update()

    def boundingRect(self) -> QRectF:
        return self._bounds.adjusted(-0.3, -0.3, 0.3, 0.3)

    def shape(self) -> QPainterPath:
        return self._shape

    def hoverEnterEvent(self, ev):
        self.hover = True
        self.update()

    def hoverLeaveEvent(self, ev):
        self.hover = False
        self.update()

    def vertex_at(self, p: QPointF, tol: float) -> int:
        for i, q in enumerate(self.points):
            if math.hypot(q[0] - p.x(), -q[1] - p.y()) <= tol:
                return i
        return -1

    def segment_at(self, p: QPointF, tol: float) -> int:
        best, bi = tol, -1
        d = to_dwg(p)
        for i, (a, b) in enumerate(zip(self.points, self.points[1:])):
            dist, _ = geom.seg_distance(d, a, b)
            if dist <= best:
                best, bi = dist, i
        return bi

    def paint(self, painter: QPainter, option, widget=None) -> None:
        lod = max(option.levelOfDetailFromTransform(painter.worldTransform()), 1e-6)
        if self.isSelected() or self.hover:
            glow = QColor(SEL)
            glow.setAlpha(80 if self.isSelected() else 35)
            paint_prims(painter, self.prims, override=glow, extra_width=7 / lod)
        paint_prims(painter, self.prims)
        if self.isSelected():
            s = 3.5 / lod
            painter.setPen(QPen(SEL, 1.2 / lod))
            painter.setBrush(QColor(255, 255, 255))
            for q in self.points:
                painter.drawRect(QRectF(q[0] - s, -q[1] - s, 2 * s, 2 * s))


class JunctionItem(QGraphicsItem):
    ''' An automatic junction dot, or the marker of one the user removed.
        Click to select, Del to remove, double-click to toggle.
    '''
    RADIUS = 0.15   # clickable / marker radius in drawing units

    def __init__(self, p, removed: bool, editor: Editor):
        super().__init__()
        self.p = (float(p[0]), float(p[1]))
        self.jid = junction_id(p)
        self.removed = removed
        self.hover = False
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(3.5)
        self.prims: list = []
        if not removed:
            import schemdraw.elements as elm
            e = elm.Dot().at(self.p)
            e._place((0, 0), 0, **editor.renderer.dwgparams(editor.doc.settings))
            self.prims = render_element(e, editor.doc.settings)
        r = self.RADIUS + 0.1
        self._bounds = QRectF(self.p[0] - r, -self.p[1] - r, 2 * r, 2 * r)

    def boundingRect(self) -> QRectF:
        return self._bounds

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addEllipse(QPointF(self.p[0], -self.p[1]), self.RADIUS, self.RADIUS)
        return path

    def hoverEnterEvent(self, ev):
        self.hover = True
        self.update()

    def hoverLeaveEvent(self, ev):
        self.hover = False
        self.update()

    def paint(self, painter, option, widget=None) -> None:
        lod = max(option.levelOfDetailFromTransform(painter.worldTransform()), 1e-6)
        c = QPointF(self.p[0], -self.p[1])
        if self.removed:
            # marker only (never exported): dashed ring
            pen = QPen(SEL if (self.isSelected() or self.hover) else QColor(150, 150, 150),
                       1.6 if self.isSelected() else 1.0)
            pen.setCosmetic(True)
            pen.setStyle(Qt.SolidLine if self.isSelected() else Qt.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(c, self.RADIUS * 0.8, self.RADIUS * 0.8)
            return
        if self.isSelected() or self.hover:
            glow = QColor(SEL)
            glow.setAlpha(110 if self.isSelected() else 45)
            paint_prims(painter, self.prims, override=glow, extra_width=8 / lod)
        paint_prims(painter, self.prims)


# ---------------------------------------------------------------------------
# View
# ---------------------------------------------------------------------------

class SchematicView(QGraphicsView):
    cursorMoved = Signal(float, float)
    hint = Signal(str)
    modeChanged = Signal(str)
    editRequested = Signal(str)
    zoomChanged = Signal(float)

    def __init__(self, editor: Editor, parent=None):
        super().__init__(parent)
        self.editor = editor
        self.scene_ = QGraphicsScene(-5000, -5000, 10000, 10000, self)
        self.setScene(self.scene_)
        self.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing |
                            QPainter.SmoothPixmapTransform)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAcceptDrops(True)
        self.setDragMode(QGraphicsView.NoDrag)
        self.setCacheMode(QGraphicsView.CacheBackground)
        self.scale(40, 40)
        self.centerOn(0, 0)

        self.comp_items: dict[str, ComponentItem] = {}
        self.wire_items: dict[str, WireItem] = {}
        self.junction_items: dict[str, JunctionItem] = {}

        self.show_grid = True
        self.snap_on = True
        self.show_pins = True
        self.show_anchor_names = False

        self.mode = SELECT
        self._syncing = False
        self._pan: Optional[QPointF] = None
        self._press: Optional[QPointF] = None
        self._drag = None           # current drag operation dict
        self._rubber: Optional[QGraphicsRectItem] = None
        self._cursor_dwg = (0.0, 0.0)
        self._snap_target = None    # (x, y, kind)
        # place mode
        self._template: Optional[Component] = None
        self._ghost: Optional[ComponentItem] = None
        self._ghost_built: Optional[Built] = None
        self._place_pos = (0.0, 0.0)
        self._dnd = False
        # wire mode
        self._wpts: list = []
        self._posture_flip = False
        self._wire_preview: Optional[QGraphicsItem] = None
        # two-point mode
        self._tp_start = None
        # pick mode
        self._pick_key: Optional[str] = None
        self._picks: list[str] = []

        self.scene_.selectionChanged.connect(self._scene_selection_changed)
        editor.changed.connect(self.sync)
        editor.selectionChanged.connect(self._apply_selection)
        self.sync()

    # ------------------------------------------------------------------ helpers
    @property
    def ppu(self) -> float:
        ''' pixels per drawing unit '''
        return self.transform().m11()

    def grid(self) -> float:
        return self.editor.doc.grid or 0.5

    def snap(self, x: float, y: float) -> tuple[float, float]:
        if not self.snap_on:
            return (round(x, 3), round(y, 3))
        g = self.grid()
        return (round(round(x / g) * g, 6), round(round(y / g) * g, 6))

    def tol(self, px: float = 10) -> float:
        return px / max(self.ppu, 1e-6)

    def scene_pos(self, ev) -> QPointF:
        return self.mapToScene(ev.position().toPoint())

    def nearest_pin(self, x: float, y: float, tol: float, exclude: set = frozenset()):
        best = None
        for cid, name, p in self.editor.pins():
            if cid in exclude:
                continue
            d = math.hypot(p[0] - x, p[1] - y)
            if d <= tol and (best is None or d < best[0]):
                best = (d, cid, name, p)
        return best

    def snap_target(self, sp: QPointF, exclude_wire: Optional[str] = None):
        ''' Best connection point near the cursor: pin > wire vertex > on wire > grid '''
        x, y = to_dwg(sp)
        tol = self.tol(10)
        pin = self.nearest_pin(x, y, tol)
        if pin:
            return (pin[3][0], pin[3][1], 'pin')
        best = None
        for w in self.editor.doc.wires:
            if w.id == exclude_wire:
                continue
            for q in w.points:
                d = math.hypot(q[0] - x, q[1] - y)
                if d <= tol and (best is None or d < best[0]):
                    best = (d, q[0], q[1], 'vertex')
        if best:
            return (best[1], best[2], best[3])
        for w in self.editor.doc.wires:
            if w.id == exclude_wire:
                continue
            for a, b in zip(w.points, w.points[1:]):
                d, c = geom.seg_distance((x, y), a, b)
                if d <= tol:
                    gx, gy = self.snap(*c)
                    # stay on the wire: snap along its direction only
                    if abs(a[1] - b[1]) < geom.EPS:
                        return (gx, a[1], 'wire')
                    if abs(a[0] - b[0]) < geom.EPS:
                        return (a[0], gy, 'wire')
                    return (c[0], c[1], 'wire')
        gx, gy = self.snap(x, y)
        # keep wires straight when leaving an off-grid pin: lock to the previous point's x / y
        last = self._wpts[-1] if (self.mode == WIRE and self._wpts) else (
            self._tp_start if self.mode == TWOPT else None)
        if last is not None:
            lt = self.tol(8)
            if abs(x - last[0]) <= lt:
                gx = last[0]
            if abs(y - last[1]) <= lt:
                gy = last[1]
        return (gx, gy, 'grid')

    def hit_item(self, sp: QPointF):
        tol = self.tol(4)
        rect = QRectF(sp.x() - tol, sp.y() - tol, 2 * tol, 2 * tol)
        # junction dots are small: they win when the cursor is right on them
        x, y = to_dwg(sp)
        best = None
        for it in self.junction_items.values():
            if it.isVisible():
                d = math.hypot(it.p[0] - x, it.p[1] - y)
                if d <= max(self.tol(6), 0.08) and (best is None or d < best[0]):
                    best = (d, it)
        if best:
            return best[1]
        items = [it for it in self.scene_.items(rect, Qt.IntersectsItemShape, Qt.DescendingOrder)
                 if isinstance(it, (ComponentItem, WireItem)) and it is not self._ghost]
        if not items:
            return None
        # prefer the smallest item under the cursor (labels/annotations over big boxes)
        items.sort(key=lambda it: (-it.zValue(), it.boundingRect().width() * it.boundingRect().height()))
        wires = [it for it in items if isinstance(it, WireItem)]
        comps = [it for it in items if isinstance(it, ComponentItem)]
        if comps:
            comps.sort(key=lambda it: it.boundingRect().width() * it.boundingRect().height())
            # a wire exactly under the cursor wins over a large component body
            if wires and wires[0].segment_at(sp, self.tol(3)) >= 0 and \
                    comps[0].boundingRect().width() * comps[0].boundingRect().height() > 4:
                return wires[0]
            return comps[0]
        return wires[0]

    # ------------------------------------------------------------------ sync
    def sync(self) -> None:
        ed = self.editor
        self._syncing = True
        for cid, b in ed.built.items():
            it = self.comp_items.get(cid)
            if it is None:
                it = ComponentItem(cid, b)
                self.scene_.addItem(it)
                self.comp_items[cid] = it
            elif it.built is not b:
                it.set_built(b)
            else:
                it.setPos(0, 0)
        for cid in list(self.comp_items):
            if cid not in ed.built:
                self.scene_.removeItem(self.comp_items.pop(cid))
        order = {c.id: i for i, c in enumerate(ed.doc.components)}
        for cid, it in self.comp_items.items():
            base = min((p.z for p in it.built.prims), default=1.0)
            it.setZValue(base + order.get(cid, 0) * 1e-4)
        live = set()
        for w in ed.doc.wires:
            live.add(w.id)
            it = self.wire_items.get(w.id)
            if it is None:
                it = WireItem(w, ed)
                self.scene_.addItem(it)
                self.wire_items[w.id] = it
            else:
                it.set_wire(w, ed)
        for wid in list(self.wire_items):
            if wid not in live:
                self.scene_.removeItem(self.wire_items.pop(wid))
        for it in self.junction_items.values():
            self.scene_.removeItem(it)
        self.junction_items = {}
        for pts, removed in ((ed.junction_points, False), (ed.removed_junctions, True)):
            for p in pts:
                it = JunctionItem(p, removed, ed)
                self.scene_.addItem(it)
                self.junction_items[it.jid] = it
        self.resetCachedContent()
        self._syncing = False
        self._apply_selection()
        if self.mode == PLACE and self._template is not None and not self._dnd:
            self._rebuild_ghost()
        self.viewport().update()

    def _apply_selection(self) -> None:
        self._syncing = True
        sel = set(self.editor.selection)
        for cid, it in self.comp_items.items():
            it.setSelected(cid in sel)
        for wid, it in self.wire_items.items():
            it.setSelected(wid in sel)
        for jid, it in self.junction_items.items():
            it.setSelected(jid in sel)
        self._syncing = False
        self.viewport().update()

    def _scene_selection_changed(self) -> None:
        if self._syncing:
            return
        ids = []
        for it in self.scene_.selectedItems():
            if isinstance(it, ComponentItem):
                ids.append(it.cid)
            elif isinstance(it, WireItem):
                ids.append(it.wid)
            elif isinstance(it, JunctionItem):
                ids.append(it.jid)
        # keep the editor's order for items that stay selected
        old = [i for i in self.editor.selection if i in ids]
        self.editor.set_selection(old + [i for i in ids if i not in old])

    # ------------------------------------------------------------------ modes
    def set_mode(self, mode: str) -> None:
        self._cancel_operation()
        self.mode = mode
        if mode != PLACE:
            self._template = None
            self._drop_ghost()
        if mode != PICK:
            self._clear_picks()
        self.setCursor(Qt.CrossCursor if mode in (WIRE, TWOPT, PLACE, PICK) else Qt.ArrowCursor)
        self.modeChanged.emit(mode)
        self._emit_hint()
        self.viewport().update()

    def _emit_hint(self) -> None:
        h = {
            SELECT: 'Click to select, drag to move, drag on empty space to box-select.  '
                    'Double-click a part to edit.  Wheel zooms, middle-drag pans.',
            WIRE: 'Wire: click to start / add corners, click a pin or wire to finish.  '
                  'Space: flip corner  Backspace: undo point  Right-click/Esc: finish',
            PLACE: 'Click to place.  Ctrl+R rotate, Ctrl+E mirror, Ctrl+F flip.  '
                   'Pins snap onto nearby pins.  Right-click/Esc: done',
            TWOPT: 'Click the start point, then the end point.  Right-click/Esc: done',
            PICK: 'Click the element(s) to annotate.',
        }[self.mode]
        if self.mode == PICK and self._pick_key:
            spec = catalog.get(self._pick_key)
            if spec.key == 'elm.LoopCurrent':
                h = f'Loop current: click the 4 elements around the loop ({len(self._picks)}/4).  Esc: cancel'
            elif spec.kind == ATTACH_LIST:
                h = f'{spec.name}: click the elements to enclose, then press Enter.  Esc: cancel'
            else:
                h = f'{spec.name}: click the element to attach it to.  Esc: cancel'
        self.hint.emit(h)

    def start_element(self, key: str) -> None:
        ''' Palette / shortcut picked an element '''
        spec = catalog.get(key)
        self._clear_picks()
        if spec.kind in (ATTACH, ATTACH_LIST):
            sel = [c.id for c in self.editor.selected_components()
                   if catalog.get(c.type).kind not in (ATTACH, ATTACH_LIST)]
            need = spec.nattach if spec.key == 'elm.LoopCurrent' else 1
            if len(sel) >= need and (spec.key != 'elm.LoopCurrent' or len(sel) == 4):
                self.set_mode(SELECT)
                self.editor.attach(key, sel)
                return
            self.set_mode(PICK)
            self._pick_key = key
            self._emit_hint()
            return
        if spec.kind in (TWOPOINT, RECT):
            self.set_mode(TWOPT)
            self._template = self.editor.new_component(key)
            self._tp_start = None
            return
        self.set_mode(PLACE)
        self._template = self.editor.new_component(key)
        self._rebuild_ghost()
        self.setFocus()

    # ------------------------------------------------------------------ ghost
    def _drop_ghost(self) -> None:
        if self._ghost is not None:
            self.scene_.removeItem(self._ghost)
            self._ghost = None
            self._ghost_built = None

    def _rebuild_ghost(self, comp: Optional[Component] = None) -> None:
        comp = comp or self._template
        if comp is None:
            return
        probe = Component.from_dict(comp.to_dict())
        if self.mode == PLACE:
            probe.x = probe.y = 0.0
        b = self.editor.renderer.build(probe, self.editor.doc.settings)
        self._ghost_built = b
        if self._ghost is None:
            self._ghost = ComponentItem('ghost', b)
            self._ghost.setFlag(QGraphicsItem.ItemIsSelectable, False)
            self._ghost.setAcceptHoverEvents(False)
            self._ghost.setOpacity(0.55)
            self._ghost.setZValue(1000)
            self.scene_.addItem(self._ghost)
        else:
            self._ghost.set_built(b)
        if self.mode == PLACE:
            self._ghost.setPos(self._place_pos[0], -self._place_pos[1])

    def _place_position(self, sp: QPointF) -> tuple[float, float]:
        ''' Snap the ghost so one of its pins lands on an existing pin, else on the grid '''
        x, y = to_dwg(sp)
        tol = self.tol(10)
        best = None
        if self._ghost_built is not None:
            for _name, (px, py) in self._ghost_built.pins:
                hit = self.nearest_pin(x + px, y + py, tol)
                if hit and (best is None or hit[0] < best[0]):
                    best = (hit[0], hit[3][0] - px, hit[3][1] - py, hit[3])
        if best:
            self._snap_target = (best[3][0], best[3][1], 'pin')
            return (best[1], best[2])
        self._snap_target = None
        return self.snap(x, y)

    def modify_template(self, kind: str) -> bool:
        ''' Rotate/mirror the part being placed. Returns False if not placing. '''
        t = self._template
        if t is None or self.mode not in (PLACE,):
            return False
        if catalog.get(t.type).kind != NORMAL:
            return True
        if kind == 'rot':
            t.rot = (t.rot + 90) % 360
        elif kind == 'rotcw':
            t.rot = (t.rot - 90) % 360
        elif kind == 'mirror':
            t.rot = (180 - t.rot) % 360
            t.flip = not t.flip
        elif kind == 'flip':
            t.rot = (-t.rot) % 360
            t.flip = not t.flip
        self._rebuild_ghost()
        return True

    def _place_now(self) -> None:
        t = self._template
        if t is None:
            return
        comp = Component.from_dict(t.to_dict())
        comp.x, comp.y = self._place_pos
        self.editor.add_component(comp, select=False)
        # next part: fresh name / label, same orientation and settings
        nxt = self.editor.new_component(t.type)
        nxt.rot, nxt.flip, nxt.reverse = t.rot, t.flip, t.reverse
        nxt.params, nxt.style, nxt.length = t.params, t.style, t.length
        nxt.anchor = t.anchor
        self._template = nxt
        self._rebuild_ghost()

    # ------------------------------------------------------------------ wire
    def _wire_route(self, a, b) -> list:
        dx, dy = b[0] - a[0], b[1] - a[1]
        if abs(dx) < geom.EPS or abs(dy) < geom.EPS:
            return [list(b)]
        hfirst = (abs(dx) >= abs(dy)) ^ self._posture_flip
        corner = [b[0], a[1]] if hfirst else [a[0], b[1]]
        return [corner, list(b)]

    def _update_wire_preview(self) -> None:
        if self._wire_preview is not None:
            self.scene_.removeItem(self._wire_preview)
            self._wire_preview = None
        if not self._wpts:
            return
        tgt = self._snap_target or (*self._cursor_dwg, 'grid')
        pts = self._wpts + self._wire_route(self._wpts[-1], tgt[:2])
        path = QPainterPath()
        path.moveTo(P(*pts[0]))
        for p in pts[1:]:
            path.lineTo(P(*p))
        s = self.editor.doc.settings
        color = qcolor(s.color) or QColor('black')
        pen = QPen(color, s.lw / 72 / s.inches_per_unit, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        item = self.scene_.addPath(path, pen)
        item.setOpacity(0.6)
        item.setZValue(999)
        self._wire_preview = item

    def _wire_click(self, double: bool = False) -> None:
        tgt = self._snap_target or (*self._cursor_dwg, 'grid')
        p = [tgt[0], tgt[1]]
        if not self._wpts:
            self._wpts = [p]
            self._update_wire_preview()
            return
        self._wpts += self._wire_route(self._wpts[-1], p)
        self._wpts = geom.simplify(self._wpts)
        if (tgt[2] in ('pin', 'vertex', 'wire') or double) and len(self._wpts) >= 2:
            self._finish_wire()
        else:
            self._update_wire_preview()

    def _finish_wire(self) -> None:
        pts = self._wpts
        self._wpts = []
        self._update_wire_preview()
        if len(pts) >= 2:
            self.editor.add_wire(pts)

    # ------------------------------------------------------------------ picks
    def _clear_picks(self) -> None:
        for cid in self._picks:
            it = self.comp_items.get(cid)
            if it is not None:
                it.picked = False
                it.update()
        self._picks = []
        self._pick_key = None if self.mode != PICK else self._pick_key

    def _pick(self, it: ComponentItem) -> None:
        spec = catalog.get(self._pick_key)
        if catalog.get(self.editor.doc.component(it.cid).type).kind in (ATTACH, ATTACH_LIST):
            return
        if it.cid in self._picks:
            return
        self._picks.append(it.cid)
        it.picked = True
        it.update()
        need = 4 if spec.key == 'elm.LoopCurrent' else (1 if spec.kind == ATTACH else None)
        if need is not None and len(self._picks) >= need:
            self._finish_pick()
        else:
            self._emit_hint()

    def _finish_pick(self) -> None:
        key, picks = self._pick_key, list(self._picks)
        self._clear_picks()
        if key and picks:
            self.editor.attach(key, picks)
        self._pick_key = key   # stay in pick mode for the next one
        self._emit_hint()

    # ------------------------------------------------------------------ cancel
    def _cancel_operation(self) -> None:
        self._wpts = []
        self._update_wire_preview()
        self._tp_start = None
        if self._rubber is not None:
            self.scene_.removeItem(self._rubber)
            self._rubber = None
        if self._drag is not None:
            self._drag = None
            self.sync()

    # ------------------------------------------------------------------ zoom
    def zoom_by(self, f: float, anchor_mouse: bool = True) -> None:
        new = self.ppu * f
        if new < 3 or new > 2000:
            return
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse if anchor_mouse
                                     else QGraphicsView.AnchorViewCenter)
        self.scale(f, f)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.zoomChanged.emit(self.ppu)

    def fit_all(self) -> None:
        r = QRectF()
        for it in list(self.comp_items.values()) + list(self.wire_items.values()):
            br = it.sceneBoundingRect()
            r = br if r.isNull() else r.united(br)
        if r.isNull():
            self.resetTransform()
            self.scale(40, 40)
            self.centerOn(0, 0)
        else:
            m = max(r.width(), r.height()) * 0.08 + 1
            self.fitInView(r.adjusted(-m, -m, m, m), Qt.KeepAspectRatio)
            if self.ppu > 150:
                f = 150 / self.ppu
                self.scale(f, f)
        self.zoomChanged.emit(self.ppu)

    def wheelEvent(self, ev) -> None:
        mods = ev.modifiers()
        delta = ev.angleDelta()
        if mods & Qt.ShiftModifier:
            d = delta.y() or delta.x()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - d)
            return
        if mods & Qt.AltModifier:
            d = delta.y() or delta.x()
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - d)
            return
        steps = delta.y() / 120.0
        if steps:
            self.zoom_by(1.2 ** steps)

    # ------------------------------------------------------------------ mouse
    def mousePressEvent(self, ev) -> None:
        self.setFocus()
        sp = self.scene_pos(ev)
        if ev.button() == Qt.MiddleButton:
            self._pan = ev.position()
            self.setCursor(Qt.ClosedHandCursor)
            return
        if ev.button() == Qt.RightButton:
            if self.mode == WIRE and self._wpts:
                self._finish_wire()
                return
            if self.mode == PICK and self._picks and self._pick_key and \
                    catalog.get(self._pick_key).kind == ATTACH_LIST and self._pick_key != 'elm.LoopCurrent':
                self._finish_pick()
                return
            if self.mode != SELECT:
                self.set_mode(SELECT)
                return
            self._context_menu(ev, sp)
            return
        if ev.button() != Qt.LeftButton:
            return
        self._press = sp
        if self.mode == PLACE:
            self._place_now()
            return
        if self.mode == WIRE:
            self._wire_click()
            return
        if self.mode == TWOPT:
            tgt = self.snap_target(sp)
            if self._tp_start is None:
                self._tp_start = tgt[:2]
            else:
                t = self._template
                comp = Component.from_dict(t.to_dict())
                comp.x, comp.y = self._tp_start
                comp.x2, comp.y2 = tgt[:2]
                self._tp_start = None
                self._drop_ghost()
                if (comp.x, comp.y) != (comp.x2, comp.y2):
                    self.editor.add_component(comp, select=False)
                    self._template = self.editor.new_component(t.type)
                    self._template.params, self._template.style = t.params, t.style
                    self._template.labels = t.labels
            return
        if self.mode == PICK:
            it = self.hit_item(sp)
            if isinstance(it, ComponentItem):
                self._pick(it)
            return
        # SELECT
        ctrl = bool(ev.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier))
        which = self._handle_at(sp)
        if which and not ctrl:
            self._begin_stretch(which)
            return
        it = self.hit_item(sp)
        if isinstance(it, WireItem) and it.isSelected() and len(self.editor.selection) == 1 \
                and not (ev.modifiers() & Qt.ShiftModifier):
            vi = it.vertex_at(sp, self.tol(6))
            if vi >= 0:
                self._drag = {'kind': 'vertex', 'wid': it.wid, 'index': vi, 'started': False,
                              'orig': [list(p) for p in it.points]}
                return
            si = it.segment_at(sp, self.tol(6))
            if si >= 0:
                self._drag = {'kind': 'segment', 'wid': it.wid, 'index': si, 'started': False,
                              'orig': [list(p) for p in it.points],
                              'start': self.snap(*to_dwg(sp))}
                return
        if isinstance(it, JunctionItem):       # select only; dots are not dragged
            if ctrl:
                it.setSelected(not it.isSelected())
            else:
                self.editor.set_selection([it.jid])
            return
        if it is not None:
            if ctrl:
                it.setSelected(not it.isSelected())
                return
            if not it.isSelected():
                self._syncing = True
                self.scene_.clearSelection()
                self._syncing = False
                it.setSelected(True)
            self._begin_move(sp)
            return
        if not ctrl:
            self.scene_.clearSelection()
        self._drag = {'kind': 'rubber', 'origin': sp, 'add': ctrl,
                      'before': list(self.editor.selection)}
        self._rubber = QGraphicsRectItem()
        pen = QPen(SEL, 0)
        pen.setCosmetic(True)
        pen.setStyle(Qt.DashLine)
        self._rubber.setPen(pen)
        self._rubber.setBrush(QColor(30, 144, 255, 30))
        self._rubber.setZValue(2000)
        self.scene_.addItem(self._rubber)

    # ------------------------------------------------------------------ stretch handles
    def _handles(self) -> dict:
        ''' End handles of the single selected two-terminal / two-point element '''
        ed = self.editor
        if self.mode != SELECT or len(ed.selection) != 1:
            return {}
        c = ed.doc.component(ed.selection[0])
        if c is None:
            return {}
        spec = catalog.get(c.type)
        if spec.kind in (TWOPOINT, RECT):
            dx, dy = (3.0, -2.0) if spec.kind == RECT else (3.0, 0.0)
            return {'start': (c.x, c.y),
                    'end': (c.x2 if c.x2 is not None else c.x + dx, c.y2 if c.y2 is not None else c.y + dy)}
        b = ed.built.get(c.id)
        if spec.twoterm and b is not None and ed.lead_geometry(c.id) is not None:
            return {'start': b.anchors['start'], 'end': b.anchors['end']}
        return {}

    def _handle_at(self, sp: QPointF) -> Optional[str]:
        x, y = to_dwg(sp)
        best = None
        for k, p in self._handles().items():
            d = math.hypot(p[0] - x, p[1] - y)
            if d <= self.tol(7) and (best is None or d < best[0]):
                best = (d, k)
        return best[1] if best else None

    def _begin_stretch(self, which: str) -> None:
        ed = self.editor
        cid = ed.selection[0]
        pos = self._handles()[which]
        static = {pkey(p) for oid, b in ed.built.items() if oid != cid for _n, p in b.pins}
        ends = []
        if pkey(pos) not in static:          # a node shared with another part keeps its wires
            for w in ed.doc.wires:
                m = [e for e in (0, -1) if pkey(w.points[e]) == pkey(pos)]
                if m:
                    ends.append((w, m))
        self._drag = {'kind': 'stretch', 'cid': cid, 'which': which, 'started': False,
                      'orig': Component.from_dict(ed.doc.component(cid).to_dict()),
                      'geo': ed.lead_geometry(cid), 'ends': ends, 'handle': pos}

    def _stretched(self, d: dict, tgt) -> Component:
        ''' The component with its end (or start) moved towards tgt '''
        c = Component.from_dict(d['orig'].to_dict())
        spec = catalog.get(c.type)
        tx, ty = tgt
        if spec.kind in (TWOPOINT, RECT):
            if d['which'] == 'start':
                c.x, c.y = tx, ty
            else:
                c.x2, c.y2 = tx, ty
            return c
        # two-terminal: the body keeps its size and place, only the dragged lead changes
        body, a, b = d['geo']
        ux, uy = math.cos(math.radians(c.rot)), math.sin(math.radians(c.rot))
        sx, sy = c.x, c.y
        total = body + a + b
        ex, ey = sx + total * ux, sy + total * uy
        unit = self.editor.doc.settings.unit
        if d['which'] == 'end':
            lead = (tx - sx) * ux + (ty - sy) * uy - body - a
            na, nb = (a, lead) if lead >= 0 else (max(0.0, a + lead), 0.0)
            Editor.apply_leads(c, body, na, nb, unit)
        else:
            lead = (ex - tx) * ux + (ey - ty) * uy - body - b
            na, nb = (lead, b) if lead >= 0 else (0.0, max(0.0, b + lead))
            Editor.apply_leads(c, body, na, nb, unit)
            total = body + na + nb
            c.x, c.y = round(ex - total * ux, 6) + 0.0, round(ey - total * uy, 6) + 0.0
        return c

    def _begin_move(self, sp: QPointF) -> None:
        ed = self.editor
        sel = set(ed.selection)
        comps = [c for c in ed.doc.components if c.id in sel]
        # annotations attached to moving parts move along
        moving = set(sel)
        for c in ed.doc.components:
            if c.targets and all(t in sel for t in c.targets):
                moving.add(c.id)
        pins = {}
        for c in comps:
            b = ed.built.get(c.id)
            if b is not None:
                for _n, p in b.pins:
                    pins[pkey(p)] = p
        for cid, b in ed.built.items():      # nodes shared with parts that stay put
            if cid not in moving:
                for _n, p in b.pins:
                    pins.pop(pkey(p), None)
        ends = []
        for w in ed.doc.wires:
            if w.id in sel:
                continue
            m = [e for e in (0, -1) if pkey(w.points[e]) in pins]
            if m:
                ends.append((w, m))
        self._drag = {'kind': 'move', 'start': self.snap(*to_dwg(sp)), 'started': False,
                      'moving': moving, 'ends': ends, 'delta': (0.0, 0.0), 'origin': sp}

    def mouseMoveEvent(self, ev) -> None:
        sp = self.scene_pos(ev)
        x, y = to_dwg(sp)
        self._cursor_dwg = (x, y)
        if self._drag is None and self._pan is None:
            super().mouseMoveEvent(ev)      # hover highlighting
        if self._pan is not None:
            d = ev.position() - self._pan
            self._pan = ev.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(d.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(d.y()))
            return
        if self.mode == PLACE:
            if self._template is not None:
                self._place_pos = self._place_position(sp)
                if self._ghost is not None:
                    self._ghost.setPos(self._place_pos[0], -self._place_pos[1])
            self.cursorMoved.emit(*self._place_pos)
            self.viewport().update()
            return
        if self.mode in (WIRE, TWOPT):
            self._snap_target = self.snap_target(sp)
            self.cursorMoved.emit(self._snap_target[0], self._snap_target[1])
            if self.mode == WIRE:
                self._update_wire_preview()
            elif self._tp_start is not None and self._template is not None:
                t = Component.from_dict(self._template.to_dict())
                t.x, t.y = self._tp_start
                t.x2, t.y2 = self._snap_target[:2]
                if (t.x, t.y) != (t.x2, t.y2):
                    self._rebuild_ghost(t)
            self.viewport().update()
            return
        gx, gy = self.snap(x, y)
        self.cursorMoved.emit(gx, gy)
        d = self._drag
        if d is None:
            if self.mode == SELECT:
                self.setCursor(Qt.SizeAllCursor if self._handle_at(sp) else Qt.ArrowCursor)
                if self.show_pins:
                    self.viewport().update()
            return
        if d['kind'] == 'rubber':
            r = QRectF(d['origin'], sp).normalized()
            self._rubber.setRect(r)
            return
        if not d.get('started'):
            if self._press is None or (self.mapFromScene(sp) - self.mapFromScene(self._press)).manhattanLength() < 4:
                return
            d['started'] = True
            for it in self.junction_items.values():
                it.hide()
        if d['kind'] == 'move':
            sx, sy = d['start']
            dx, dy = round(gx - sx, 6), round(gy - sy, 6)
            if (dx, dy) == d['delta']:
                return
            d['delta'] = (dx, dy)
            for cid in d['moving']:
                it = self.comp_items.get(cid) or self.wire_items.get(cid)
                if it is not None:
                    it.setPos(dx, -dy)
            for w, ends in d['ends']:
                moves = {e: [w.points[e][0] + dx, w.points[e][1] + dy] for e in ends}
                self.wire_items[w.id].set_wire(w, self.editor, geom.stretch(w.points, moves))
        elif d['kind'] == 'stretch':
            tgt = self.snap_target(sp)
            self._snap_target = tgt
            c = self._stretched(d, tgt[:2])
            b = self.editor.renderer.build(c, self.editor.doc.settings)
            if b.error is None:
                d['result'] = c
                self.comp_items[d['cid']].set_built(b)
                spec = catalog.get(c.type)
                if spec.kind in (TWOPOINT, RECT):
                    new = (c.x, c.y) if d['which'] == 'start' else (c.x2, c.y2)
                else:
                    new = b.anchors[d['which']]
                d['handle'] = new
                for w, ends in d['ends']:
                    moves = {e: [new[0], new[1]] for e in ends}
                    self.wire_items[w.id].set_wire(w, self.editor, geom.stretch(w.points, moves))
        elif d['kind'] == 'segment':
            sx, sy = d['start']
            w = self.editor.doc.wire(d['wid'])
            pts = geom.move_segment(d['orig'], d['index'], gx - sx, gy - sy)
            d['result'] = pts
            self.wire_items[w.id].set_wire(w, self.editor, pts)
        elif d['kind'] == 'vertex':
            w = self.editor.doc.wire(d['wid'])
            i = d['index']
            if i in (0, len(d['orig']) - 1):
                tgt = self.snap_target(sp, exclude_wire=w.id)
                self._snap_target = tgt
                p = tgt[:2]
            else:
                p = (gx, gy)
            pts = geom.move_vertex(d['orig'], i, p)
            d['result'] = pts
            self.wire_items[w.id].set_wire(w, self.editor, pts)
        self.viewport().update()

    def mouseReleaseEvent(self, ev) -> None:
        if ev.button() == Qt.MiddleButton and self._pan is not None:
            self._pan = None
            self.setCursor(Qt.CrossCursor if self.mode != SELECT else Qt.ArrowCursor)
            return
        d = self._drag
        self._drag = None
        self._press = None
        if d is None:
            return
        if d['kind'] == 'rubber':
            r = self._rubber.rect()
            self.scene_.removeItem(self._rubber)
            self._rubber = None
            sp = self.scene_pos(ev)
            contained = sp.x() >= d['origin'].x()   # left-to-right: fully inside
            mode = Qt.ContainsItemShape if contained else Qt.IntersectsItemShape
            ids = list(d['before']) if d['add'] else []
            if r.width() > 0 or r.height() > 0:
                for it in self.scene_.items(r, mode):
                    if isinstance(it, ComponentItem) and it is not self._ghost:
                        ids.append(it.cid)
                    elif isinstance(it, WireItem):
                        ids.append(it.wid)
            self.editor.set_selection(ids)
            return
        if not d.get('started'):
            if d['kind'] in ('segment', 'vertex'):
                return
            return
        if d['kind'] == 'move':
            dx, dy = d['delta']
            if dx or dy:
                self.editor.move(self.editor.selection, dx, dy)
            else:
                self.sync()
        elif d['kind'] in ('segment', 'vertex') and 'result' in d:
            self.editor.set_wire_points(d['wid'], d['result'])
        elif d['kind'] == 'stretch' and 'result' in d:
            r = d['result']

            def apply(c):
                c.x, c.y, c.x2, c.y2, c.length, c.shift = r.x, r.y, r.x2, r.y2, r.length, r.shift
            self.editor.update_components([d['cid']], apply, 'stretch')
        else:
            self.sync()
        self._snap_target = None

    def mouseDoubleClickEvent(self, ev) -> None:
        sp = self.scene_pos(ev)
        if self.mode == WIRE and ev.button() == Qt.LeftButton:
            if self._wpts:
                self._finish_wire()
            return
        if self.mode == SELECT and ev.button() == Qt.LeftButton:
            it = self.hit_item(sp)
            if isinstance(it, JunctionItem):       # double-click toggles the dot
                if it.removed:
                    self.editor.restore_dots([it.jid])
                else:
                    self.editor.remove_dots([it.jid])
                self.editor.set_selection([it.jid])
                return
            if isinstance(it, ComponentItem):
                self.editRequested.emit(it.cid)
            elif isinstance(it, WireItem):
                self.editRequested.emit(it.wid)
            return
        super().mouseDoubleClickEvent(ev)

    def leaveEvent(self, ev) -> None:
        if self.mode == PLACE and self._ghost is not None and not self._dnd:
            self._ghost.hide()
        super().leaveEvent(ev)

    def enterEvent(self, ev) -> None:
        if self._ghost is not None:
            self._ghost.show()
        super().enterEvent(ev)

    # ------------------------------------------------------------------ keys
    def keyPressEvent(self, ev) -> None:
        k = ev.key()
        if k == Qt.Key_Escape:
            if self.mode == WIRE and self._wpts:
                self._finish_wire()
            elif self._drag is not None:
                self._cancel_operation()
            elif self.mode != SELECT:
                self.set_mode(SELECT)
            else:
                self.editor.set_selection([])
            return
        if self.mode == WIRE and k == Qt.Key_Space:
            self._posture_flip = not self._posture_flip
            self._update_wire_preview()
            return
        if self.mode == WIRE and k == Qt.Key_Backspace and self._wpts:
            self._wpts.pop()
            self._update_wire_preview()
            return
        if self.mode == PICK and k in (Qt.Key_Return, Qt.Key_Enter):
            self._finish_pick()
            return
        if k in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            g = self.grid() * (4 if ev.modifiers() & Qt.ShiftModifier else 1)
            dx = {Qt.Key_Left: -g, Qt.Key_Right: g}.get(k, 0)
            dy = {Qt.Key_Down: -g, Qt.Key_Up: g}.get(k, 0)
            if self.editor.selection and self.mode == SELECT:
                self.editor.move(self.editor.selection, dx, dy)
            else:
                self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + int(dx * self.ppu))
                self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(dy * self.ppu))
            return
        super().keyPressEvent(ev)

    # ------------------------------------------------------------------ context menu
    def _context_menu(self, ev, sp: QPointF) -> None:
        it = self.hit_item(sp)
        if it is not None and not it.isSelected():
            self.scene_.clearSelection()
            it.setSelected(True)
        win = self.window()
        menu = QMenu(self)
        acts = getattr(win, 'context_actions', None)
        if acts:
            for a in acts(bool(self.editor.selection)):
                if a is None:
                    menu.addSeparator()
                elif isinstance(a, QMenu):
                    menu.addMenu(a)
                else:
                    menu.addAction(a)
        menu.exec(ev.globalPosition().toPoint())

    # ------------------------------------------------------------------ drag & drop
    def dragEnterEvent(self, ev) -> None:
        if ev.mimeData().hasFormat(MIME):
            key = bytes(ev.mimeData().data(MIME)).decode()
            spec = catalog.CATALOG.get(key)
            if spec is not None and spec.kind == NORMAL:
                self._dnd = True
                self.start_element(key)
                ev.acceptProposedAction()
                return
        ev.ignore()

    def dragMoveEvent(self, ev) -> None:
        if self._dnd:
            sp = self.mapToScene(ev.position().toPoint())
            self._place_pos = self._place_position(sp)
            if self._ghost is not None:
                self._ghost.show()
                self._ghost.setPos(self._place_pos[0], -self._place_pos[1])
            self.viewport().update()
            ev.acceptProposedAction()

    def dragLeaveEvent(self, ev) -> None:
        if self._dnd:
            self._dnd = False
            self.set_mode(SELECT)

    def dropEvent(self, ev) -> None:
        if self._dnd:
            self._dnd = False
            self._place_now()
            self.set_mode(SELECT)
            ev.acceptProposedAction()

    # ------------------------------------------------------------------ painting
    def _colors(self):
        bg = qcolor(self.editor.doc.settings.bgcolor) or QColor('white')
        dark = bg.lightnessF() < 0.5
        minor = QColor(255, 255, 255, 60) if dark else QColor(0, 0, 0, 55)
        major = QColor(255, 255, 255, 30) if dark else QColor(0, 0, 0, 22)
        return bg, minor, major, dark

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        bg, minor, major, dark = self._colors()
        painter.fillRect(rect, bg)
        if not self.show_grid:
            return
        ppu = self.ppu
        g = self.grid()
        step = g
        while step * ppu < 9:
            step *= 2
        left = math.floor(rect.left() / step) * step
        top = math.floor(rect.top() / step) * step
        # major lines every schemdraw unit length (a default two-terminal element)
        unit = self.editor.doc.settings.unit or 3.0
        if unit * ppu >= 30:
            pen = QPen(major, 0)
            pen.setCosmetic(True)
            painter.setPen(pen)
            x = math.floor(rect.left() / unit) * unit
            while x <= rect.right():
                painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
                x += unit
            y = math.floor(rect.top() / unit) * unit
            while y <= rect.bottom():
                painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
                y += unit
        pts = QPolygonF()
        x = left
        while x <= rect.right():
            y = top
            while y <= rect.bottom():
                pts.append(QPointF(x, y))
                y += step
            x += step
        pen = QPen(minor, 2.2 if step * ppu >= 18 else 1.6)
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.drawPoints(pts)
        # origin marker
        pen = QPen(QColor(220, 60, 60, 120), 1)
        pen.setCosmetic(True)
        painter.setPen(pen)
        s = 6 / ppu
        painter.drawLine(QPointF(-s, 0), QPointF(s, 0))
        painter.drawLine(QPointF(0, -s), QPointF(0, s))

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        ppu = max(self.ppu, 1e-6)
        ed = self.editor
        if self.show_pins and self._drag is None:
            show_all = self.mode in (WIRE, PLACE, TWOPT)
            hover_ids = {cid for cid, it in self.comp_items.items() if it.hover or it.isSelected()}
            connected = set()
            for w in ed.doc.wires:
                if len(w.points) >= 2:
                    connected.add(pkey(w.points[0]))
                    connected.add(pkey(w.points[-1]))
            counts: dict = {}
            for cid, b in ed.built.items():
                for _n, p in b.pins:
                    counts[pkey(p)] = counts.get(pkey(p), 0) + 1
            s = 3.2 / ppu
            pen = QPen(QColor(200, 30, 30), 1.2)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            for cid, b in ed.built.items():
                if not (show_all or cid in hover_ids):
                    continue
                for _n, p in b.pins:
                    k = pkey(p)
                    if k in connected or counts.get(k, 0) > 1:
                        continue
                    painter.drawRect(QRectF(p[0] - s, -p[1] - s, 2 * s, 2 * s))
        if self.show_anchor_names:
            f = painter.font()
            f.setPointSizeF(7.5)
            painter.setFont(f)
            for cid in ed.selection:
                b = ed.built.get(cid)
                if b is None:
                    continue
                for name, p in b.anchors.items():
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QColor(0, 150, 0))
                    r = 2.2 / ppu
                    painter.drawEllipse(QPointF(p[0], -p[1]), r, r)
                    painter.save()
                    painter.translate(p[0], -p[1])
                    painter.scale(1 / ppu, 1 / ppu)
                    painter.setPen(QColor(0, 120, 0))
                    painter.drawText(QPointF(4, -3), name)
                    painter.restore()
        # end handles of a selected two-terminal part (drag to change the lead length)
        d = self._drag
        if d is not None and d.get('kind') == 'stretch':
            other = 'end' if d['which'] == 'start' else 'start'
            handles = {d['which']: d['handle']}
            base = self._handles()
            if other in base and 'result' not in d:
                handles[other] = base[other]
            elif 'result' in d:
                b = self.comp_items[d['cid']].built
                r = d['result']
                if catalog.get(r.type).kind in (TWOPOINT, RECT):
                    handles[other] = (r.x, r.y) if other == 'start' else (r.x2, r.y2)
                elif other in b.anchors:
                    handles[other] = b.anchors[other]
        else:
            handles = self._handles() if d is None else {}
        if handles:
            s = 4 / ppu
            pen = QPen(SEL, 1.5)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(QColor(255, 255, 255))
            for p in handles.values():
                painter.drawRect(QRectF(p[0] - s, -p[1] - s, 2 * s, 2 * s))
        tgt = self._snap_target
        if tgt is not None and self.mode in (WIRE, TWOPT, PLACE) or (
                self._drag and self._drag.get('kind') in ('vertex', 'stretch') and tgt is not None):
            if tgt[2] != 'grid':
                pen = QPen(QColor(0, 170, 0), 2)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                r = 7 / ppu
                painter.drawEllipse(QPointF(tgt[0], -tgt[1]), r, r)
        if self.mode in (WIRE, TWOPT):
            c = self._snap_target or (*self.snap(*self._cursor_dwg), 'grid')
            pen = QPen(QColor(120, 120, 120), 1)
            pen.setCosmetic(True)
            painter.setPen(pen)
            s = 10 / ppu
            painter.drawLine(QPointF(c[0] - s, -c[1]), QPointF(c[0] + s, -c[1]))
            painter.drawLine(QPointF(c[0], -c[1] - s), QPointF(c[0], -c[1] + s))
