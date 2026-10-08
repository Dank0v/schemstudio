''' Canvas-side building of components (cached per component). '''
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Optional

from PySide6.QtCore import QRectF, Qt, QPointF
from PySide6.QtGui import (QBrush, QColor, QImage, QPainter, QPainterPath,
                           QPainterPathStroker, QPen, QPixmap)

from . import catalog
from .build import (Context, component_recipe, element_pins, fix_clips, make_drawing, pkey,
                    settings_signature)
from .catalog import ATTACH, ATTACH_LIST, NORMAL, ElementSpec
from .model import Component, Document, Settings
from .qtfigure import P, Prim, QtFigure, paint_prims, prims_bounds


@dataclass
class Built:
    ''' A component built with schemdraw and recorded as Qt primitives '''
    cid: str
    sig: str
    element: object = None
    prims: list = field(default_factory=list)
    bounds: QRectF = field(default_factory=QRectF)
    anchors: dict = field(default_factory=dict)     # name -> (x, y) drawing coords
    pins: list = field(default_factory=list)        # [(name, (x, y))]
    error: Optional[str] = None
    body: QRectF = field(default_factory=QRectF)    # bounds without text
    _shape: Optional[QPainterPath] = None

    def shape(self) -> QPainterPath:
        if self._shape is None:
            sh = QPainterPath()
            sh.setFillRule(Qt.WindingFill)
            stroker = QPainterPathStroker()
            stroker.setCapStyle(Qt.RoundCap)
            stroker.setJoinStyle(Qt.RoundJoin)
            for pr in self.prims:
                if pr.kind == 'text':
                    sh.addRect(pr.path.boundingRect())
                    continue
                if pr.brush is not None:
                    sh.addPath(pr.path)
                if pr.pen is not None:
                    stroker.setWidth(max(pr.pen.widthF(), 0.2))
                    sh.addPath(stroker.createStroke(pr.path))
            if sh.isEmpty():
                sh.addRect(self.bounds)
            self._shape = sh
        return self._shape


def render_element(e, settings: Settings) -> list[Prim]:
    fig = QtFigure(bgcolor=settings.bgcolor or 'white', inches_per_unit=settings.inches_per_unit)
    if e.segments:
        e._draw(fig)
    return fig.prims


def error_prims(x: float, y: float, settings: Settings) -> list[Prim]:
    fig = QtFigure(inches_per_unit=settings.inches_per_unit)
    fig.poly([(x - .5, y - .5), (x + .5, y - .5), (x + .5, y + .5), (x - .5, y + .5)],
             color='red', lw=1.5, ls='--', fill='#ffdddd')
    fig.text('!', x, y, color='red', fontsize=16)
    return fig.prims


class Renderer:
    ''' Builds components for the canvas, reusing unchanged ones '''

    def __init__(self) -> None:
        self.cache: dict[str, Built] = {}
        self._settings_sig: Optional[str] = None
        self._dwgparams: dict = {}

    def dwgparams(self, settings: Settings) -> dict:
        sig = settings_signature(settings)
        if sig != self._settings_sig:
            self._settings_sig = sig
            self._dwgparams = dict(make_drawing(settings).dwgparams)
            self.cache.clear()
        return self._dwgparams

    def build(self, comp: Component, settings: Settings, targets: Optional[dict] = None,
              sig: Optional[str] = None) -> Built:
        ''' Build one component (not cached) '''
        dwg = self.dwgparams(settings)
        sig = sig or json.dumps(comp.to_dict(), sort_keys=True)
        try:
            spec = catalog.get(comp.type)
            ctx = Context()
            if targets:
                ctx.elements = {k: v.element for k, v in targets.items() if v.element is not None}
            if spec.kind in (ATTACH, ATTACH_LIST) and (not comp.targets or
                                                      any(t not in ctx.elements for t in comp.targets)):
                raise ValueError('attached element missing')
            rec = component_recipe(comp, settings, var_of=lambda t: t)
            e = rec.instantiate(ctx)
            e._place((0, 0), 0, **dwg)
            fix_clips(e)
            prims = render_element(e, settings)
            anchors = {k: (float(v[0]), float(v[1])) for k, v in e.absanchors.items() if k != 'xy'}
            pins = element_pins(e) if spec.kind not in (ATTACH, ATTACH_LIST) else []
            b = Built(comp.id, sig, e, prims, prims_bounds(prims), anchors, pins)
            b.body = prims_bounds([p for p in prims if p.kind != 'text'])
            if b.bounds.isNull() or b.bounds.isEmpty():
                b.bounds = QRectF(P(comp.x - .25, comp.y + .25), P(comp.x + .25, comp.y - .25))
            if b.body.isNull():
                b.body = b.bounds
            return b
        except Exception as ex:
            prims = error_prims(comp.x, comp.y, settings)
            return Built(comp.id, sig, None, prims, prims_bounds(prims), {}, [],
                         f'{type(ex).__name__}: {ex}')

    def build_all(self, doc: Document) -> dict[str, Built]:
        settings = doc.settings
        self.dwgparams(settings)
        out: dict[str, Built] = {}
        normal = []
        attached = []
        for c in doc.components:
            spec = catalog.CATALOG.get(c.type)
            (attached if spec is not None and spec.kind in (ATTACH, ATTACH_LIST) else normal).append(c)
        for c in normal:
            sig = json.dumps(c.to_dict(), sort_keys=True)
            b = self.cache.get(c.id)
            if b is None or b.sig != sig:
                b = self.build(c, settings, sig=sig)
            out[c.id] = b
        for c in attached:
            tsig = '|'.join(out[t].sig if t in out else '?' for t in c.targets)
            sig = json.dumps(c.to_dict(), sort_keys=True) + tsig
            b = self.cache.get(c.id)
            if b is None or b.sig != sig:
                b = self.build(c, settings, targets={t: out[t] for t in c.targets if t in out}, sig=sig)
            out[c.id] = b
        self.cache = dict(out)
        return out


def make_component(doc: Document, key: str, x: float = 0.0, y: float = 0.0,
                   renderer: Optional[Renderer] = None, auto_label: bool = True) -> Component:
    ''' A new component with sensible defaults (not yet added to the document) '''
    from .model import new_label
    spec = catalog.get(key)
    comp = Component(id=doc.new_id('c'), type=key, x=x, y=y, rot=spec.default_theta)
    comp.params = json.loads(json.dumps(catalog.SAMPLE_PARAMS.get(key, {})))
    if spec.refdes:
        comp.name = doc.next_name(spec.refdes)
        style = doc.settings.label_style
        if auto_label and style != 'none' and spec.kind == NORMAL:
            num = comp.name[len(spec.refdes):]
            if style == 'math':
                text = f'${spec.refdes}_{{{num}}}$' if len(num) > 1 else f'${spec.refdes}_{num}$'
            else:
                text = comp.name
            lbl = new_label(text)
            # parts that label in their middle (Ic, ...) get the reference on top
            probe = (renderer or Renderer()).build(
                Component(id='probe', type=key, params=comp.params), doc.settings)
            if probe.element is not None and probe.element.params.get('lblloc') == 'center':
                lbl['loc'] = 'top'
            comp.labels.append(lbl)
    if key in catalog.SAMPLE_LABELS:
        comp.labels.append(new_label(catalog.SAMPLE_LABELS[key]))
    if spec.kind == NORMAL and not spec.twoterm:
        comp.anchor = choose_ref_anchor(spec, comp, doc, renderer)
    return comp


def choose_ref_anchor(spec: ElementSpec, comp: Component, doc: Document,
                      renderer: Optional[Renderer] = None) -> Optional[str]:
    ''' Pick the anchor used as placement point: the pin that puts the most
        other pins on the grid (so wires line up with the grid).
    '''
    renderer = renderer or Renderer()
    probe = Component(id='probe', type=comp.type, params=comp.params, rot=0, anchor=None)
    b = renderer.build(probe, doc.settings)
    if b.element is None:
        return None
    anchors = dict(b.element.anchors)
    names = [n for n in anchors if catalog.is_pin(n)]
    if spec.key in ('elm.Ic', 'elm.Multiplexer') or spec.prefix == 'flow':
        if 'center' in anchors:
            return 'center'
    if not names:
        names = [n for n in anchors if n in catalog.COMPASS]
    if not names:
        return 'center' if 'center' in anchors else None
    g = doc.grid or 0.5

    def on_grid(v: float, g: float) -> bool:
        return abs(v / g - round(v / g)) < 1e-3

    def score(a, g):
        ax, ay = anchors[a]
        return sum(1 for n in names if on_grid(anchors[n][0] - ax, g) and on_grid(anchors[n][1] - ay, g))
    return max(names, key=lambda a: (score(a, g), score(a, g / 2), -names.index(a)))


def thumbnail(key: str, size=(64, 40), settings: Optional[Settings] = None,
              renderer: Optional[Renderer] = None) -> QPixmap:
    ''' Palette icon for an element '''
    settings = settings or Settings()
    spec = catalog.get(key)
    renderer = renderer or Renderer()
    comp = Component(id='thumb', type=key, rot=spec.default_theta)
    comp.params = json.loads(json.dumps(catalog.SAMPLE_PARAMS.get(key, {})))
    if key in catalog.SAMPLE_LABELS and spec.kind not in (ATTACH, ATTACH_LIST):
        from .model import new_label
        comp.labels.append(new_label(catalog.SAMPLE_LABELS[key]))
    prims: list = []
    if spec.kind in (ATTACH, ATTACH_LIST):
        # show the annotation on a resistor (or a box of resistors)
        host = Component(id='host', type='elm.Resistor')
        hb = renderer.build(host, settings)
        targets = {'host': hb}
        comp.targets = ['host'] * max(1, spec.nattach)
        if spec.key == 'elm.LoopCurrent':
            comps = [Component(id='t', type='elm.Resistor', x=0, y=3),
                     Component(id='r', type='elm.Resistor', x=3, y=3, rot=270),
                     Component(id='b', type='elm.Resistor', x=0, y=0),
                     Component(id='l', type='elm.Resistor', x=0, y=3, rot=270)]
            targets = {c.id: renderer.build(c, settings) for c in comps}
            comp.targets = ['t', 'r', 'b', 'l']
        comp.labels = []
        b = renderer.build(comp, settings, targets=targets)
        prims = [p for t in targets.values() for p in t.prims] + b.prims
    elif spec.kind in (catalog.TWOPOINT, catalog.RECT):
        comp.x2, comp.y2 = 3.0, (-1.5 if spec.key in ('elm.Rect', 'elm.Wire', 'elm.RightLines',
                                                     'elm.OrthoLines', 'elm.Arc2', 'elm.ArcN',
                                                     'elm.ArcZ', 'elm.Arc3', 'elm.Annotate') else 0.0)
        if spec.key == 'elm.ArcLoop':
            comp.x2, comp.y2 = 1.0, 0.0
        prims = renderer.build(comp, settings).prims
    else:
        prims = renderer.build(comp, settings).prims
    return paint_thumbnail(prims, size)


def paint_thumbnail(prims, size=(64, 40), pad: int = 3) -> QPixmap:
    w, h = size
    img = QImage(w * 2, h * 2, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    r = prims_bounds(prims)
    if not r.isNull() and (r.width() > 0 or r.height() > 0):
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        s = min((w * 2 - 4 * pad) / max(r.width(), 1e-6), (h * 2 - 4 * pad) / max(r.height(), 1e-6))
        s = min(s, 40.0)
        p.translate(w, h)
        p.scale(s, s)
        p.translate(-r.center())
        paint_prims(p, prims)
        p.end()
    pm = QPixmap.fromImage(img)
    pm.setDevicePixelRatio(2.0)
    return pm
