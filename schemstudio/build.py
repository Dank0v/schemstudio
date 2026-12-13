''' Model -> schemdraw.

Every component and wire is turned into a *recipe*: a constructor call plus a
chain of method calls (``elm.Resistor().right().at((0, 0)).label('R1')``).
A recipe can be executed to create the real schemdraw element (canvas and
export) or printed as Python code, so the generated script always produces
exactly the exported image.
'''
from __future__ import annotations

import functools
import importlib
import json
import keyword
import math
import os
import re
import warnings
from dataclasses import dataclass, field
from typing import Any, Optional

import schemdraw
import schemdraw.elements as elm
from schemdraw.elements import Element

from . import catalog, fileio
from .catalog import ATTACH, ATTACH_LIST, NORMAL, RECT, TWOPOINT, ElementSpec
from .model import THEMES, Component, Document, Settings, Wire

EPS = 1e-6
DIRECTIONS = {0: 'right', 90: 'up', 180: 'left', 270: 'down'}
DEFAULT_SETTINGS = Settings()


def pkey(pt) -> tuple[float, float]:
    ''' Hashable key for a point '''
    return (round(float(pt[0]), 5) + 0.0, round(float(pt[1]), 5) + 0.0)


# ---------------------------------------------------------------------------
# Values that print as code but resolve to live objects
# ---------------------------------------------------------------------------

class Ref:
    ''' Anchor of an already placed element, e.g. ``R1.end`` '''

    def __init__(self, cid: str, var: str, anchor: str, pos: tuple[float, float]):
        self.cid, self.var, self.anchor, self.pos = cid, var, anchor, pos

    def code(self) -> str:
        a = self.anchor
        if a.isidentifier() and not keyword.iskeyword(a) and not hasattr(Element, a) \
                and a not in ('anchors', 'absanchors', 'segments', 'params', 'transform', 'bbox'):
            return f'{self.var}.{a}'
        return f'{self.var}[{a!r}]'

    def value(self, ctx: 'Context'):
        e = ctx.elements.get(self.cid)
        if e is not None and self.anchor in e.absanchors:
            return e.absanchors[self.anchor]
        return self.pos


class ElemRef:
    ''' Another element object, e.g. ``.at(R1)`` for current labels '''

    def __init__(self, cid: str, var: str):
        self.cid, self.var = cid, var

    def code(self) -> str:
        return self.var

    def value(self, ctx: 'Context'):
        return ctx.elements[self.cid]


class PinVal:
    ''' An elm.IcPin(...) '''

    def __init__(self, d: dict):
        self.d = {k: v for k, v in d.items() if v is not None}

    def code(self) -> str:
        return 'elm.IcPin(' + ', '.join(f'{k}={fmt(v)}' for k, v in self.d.items()) + ')'

    def value(self, ctx: 'Context'):
        return elm.IcPin(**{k: resolve(v, ctx) for k, v in self.d.items()})


def fmt_num(v) -> str:
    if isinstance(v, bool):
        return repr(v)
    if isinstance(v, int):
        return str(v)
    v = round(float(v), 6) + 0.0
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    return repr(v)


def fmt_str(s: str) -> str:
    if '\\' in s and not s.endswith('\\') and "'" not in s and '\n' not in s:
        return "r'" + s + "'"
    return repr(s)


def fmt(v) -> str:
    ''' Python source for a value '''
    if hasattr(v, 'code'):
        return v.code()
    if v is None or isinstance(v, bool):
        return repr(v)
    if isinstance(v, (int, float)):
        return fmt_num(v)
    if isinstance(v, str):
        return fmt_str(v)
    if isinstance(v, tuple):
        inner = ', '.join(fmt(x) for x in v)
        return f'({inner},)' if len(v) == 1 else f'({inner})'
    if isinstance(v, list):
        return '[' + ', '.join(fmt(x) for x in v) + ']'
    if isinstance(v, dict):
        return '{' + ', '.join(f'{fmt(k)}: {fmt(x)}' for k, x in v.items()) + '}'
    return repr(v)


def resolve(v, ctx: 'Context'):
    ''' Runtime value of a (possibly nested) recipe value '''
    if hasattr(v, 'value'):
        return v.value(ctx)
    if isinstance(v, tuple):
        return tuple(resolve(x, ctx) for x in v)
    if isinstance(v, list):
        return [resolve(x, ctx) for x in v]
    if isinstance(v, dict):
        return {k: resolve(x, ctx) for k, x in v.items()}
    return v


def to_runtime(v, pname: str = ''):
    ''' JSON value -> recipe value (lists of 2-3 numbers become XY tuples) '''
    if isinstance(v, list):
        if pname == 'pins' and all(isinstance(x, dict) for x in v):
            return [PinVal(x) for x in v]
        if 2 <= len(v) <= 3 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v):
            return tuple(v)
        return [to_runtime(x) for x in v]
    if isinstance(v, dict):
        return {k: to_runtime(x) for k, x in v.items()}
    return v


# ---------------------------------------------------------------------------
# Recipes
# ---------------------------------------------------------------------------

@dataclass
class Call:
    name: str
    args: tuple = ()
    kwargs: dict = field(default_factory=dict)

    def code(self) -> str:
        parts = [fmt(a) for a in self.args] + [f'{k}={fmt(v)}' for k, v in self.kwargs.items()]
        return f'.{self.name}({", ".join(parts)})'


@dataclass
class Recipe:
    ctor: str
    cls: type
    args: list = field(default_factory=list)
    kwargs: dict = field(default_factory=dict)
    chain: list = field(default_factory=list)
    var: Optional[str] = None
    cid: Optional[str] = None
    wid: Optional[str] = None
    notes: list = field(default_factory=list)   # labels written as plain text, and why

    def code(self) -> str:
        parts = [fmt(a) for a in self.args] + [f'{k}={fmt(v)}' for k, v in self.kwargs.items()]
        s = f'{self.ctor}({", ".join(parts)})' + ''.join(c.code() for c in self.chain)
        return f'{self.var} = {s}' if self.var else s

    def instantiate(self, ctx: 'Context') -> Element:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            e = self.cls(*resolve(self.args, ctx), **resolve(self.kwargs, ctx))
            for c in self.chain:
                getattr(e, c.name)(*resolve(c.args, ctx), **resolve(c.kwargs, ctx))
        return e


class Context:
    ''' Placed elements by component id (for Ref / ElemRef resolution) '''

    def __init__(self) -> None:
        self.elements: dict[str, Element] = {}


def resolve_class(spec: ElementSpec, settings: Settings) -> type:
    if spec.prefix == 'elm' and settings.style in ('IEEE', 'IEC'):
        table = elm.STYLE_IEC if settings.style == 'IEC' else elm.STYLE_IEEE
        if spec.name in table:
            return table[spec.name]
    return spec.cls


def style_calls(style: dict) -> list[Call]:
    calls = []
    if style.get('color'):
        calls.append(Call('color', (style['color'],)))
    grad = style.get('gradient')
    if grad and len(grad) >= 2:
        calls.append(Call('gradient_fill', (grad[0], grad[1]) + ((bool(grad[2]),) if len(grad) > 2 and not grad[2] else ())))
    elif style.get('fill') is not None and style.get('fill') is not False and style.get('fill') != '':
        calls.append(Call('fill', () if style['fill'] is True else (style['fill'],)))
    if style.get('lw') is not None:
        calls.append(Call('linewidth', (style['lw'],)))
    if style.get('ls'):
        calls.append(Call('linestyle', (style['ls'],)))
    if style.get('zorder') is not None:
        calls.append(Call('zorder', (style['zorder'],)))
    return calls


# ---------------------------------------------------------------------------
# Text whose $math$ cannot be drawn
# ---------------------------------------------------------------------------

_MATH_PARSER = None


def _short_math_error(ex: Exception) -> str:
    ''' The useful part of a matplotlib mathtext error '''
    msg = str(ex).strip().split('\n')[-1]
    msg = re.sub(r'^\w*(Exception|Error): ', '', msg)
    msg = re.sub(r'\s*\(at char \d+\).*$', '', msg)
    m = re.match(r'Expected (.*), found (.*)$', msg)
    if not m:
        return re.sub(r', found .*$', '', msg) or 'cannot read the math'
    expected, found = m.groups()
    if expected in ('end_group', "'}'"):
        return 'missing }'
    if expected == "'\\\\right'":
        return r'\left without \right'
    if expected == 'end of text':
        return 'cannot read the math: check the { } and characters such as # % &'
    if len(expected) > 40:            # pyparsing lists every alternative
        return 'something is missing at the end' if found == 'end of text' else f'unexpected {found}'
    return f'expected {expected}, found {found}'


@functools.lru_cache(maxsize=4096)
def math_error(text: str) -> Optional[str]:
    ''' Why the $math$ in a text cannot be drawn (None when it can, or has no math).
        Every line is checked on its own, as matplotlib draws it; a line with an odd number
        of $ is plain text.
    '''
    global _MATH_PARSER
    if not isinstance(text, str) or '$' not in text:
        return None
    from matplotlib import cbook
    from matplotlib.mathtext import MathTextParser
    if _MATH_PARSER is None:
        _MATH_PARSER = MathTextParser('path')
    for line in text.split('\n'):
        if cbook.is_math_text(line):
            try:
                _MATH_PARSER.parse(line)
            except Exception as ex:   # ValueError with pyparsing's explanation
                return _short_math_error(ex)
    return None


def plain_text(text: str) -> str:
    ''' The text with each line whose math cannot be drawn turned into plain text (its $
        removed), the way the canvas shows it
    '''
    return '\n'.join(line.replace('$', '') if math_error(line) else line
                     for line in text.split('\n'))


def label_error(text: str, split: bool = False) -> Optional[str]:
    ''' math_error of a label; a label spread at ";" is checked part by part '''
    if not isinstance(text, str) or '$' not in text:
        return None
    parts = [t.strip() for t in text.split(';')] if split and ';' in text else [text]
    for part in parts:
        err = math_error(part)
        if err:
            return err
    return None


def _math_note(what: str, text: str, err: str) -> str:
    return f'math error in {what} "{text}" ({err}), drawn as plain text'


def _drawable(text, notes: Optional[list]):
    ''' A label text that can be drawn: plain text in place of math with an error '''
    err = math_error(text) if isinstance(text, str) else None
    if not err:
        return text
    if notes is not None:
        notes.append(_math_note('label', text, err))
    return plain_text(text)


@functools.lru_cache(maxsize=4096)
def _svg_text_error(text: str, mode: str) -> Optional[str]:
    ''' Why schemdraw's own SVG canvas cannot draw a text. In 'path' mode it draws with
        ziamath, which rejects some math that matplotlib accepts; in 'text' mode it writes
        SVG text itself. Both build XML from the text without escaping &.
    '''
    from schemdraw.backends import svg
    if text == '':
        return None
    try:
        if mode == 'path' and svg.ziamath is not None:
            svg.ziamath.Text(text, size=12).getsize()
        else:
            svg.svgtext.text_tosvg(text, 0, 0)
    except Exception as ex:
        name = type(ex).__name__
        words = re.sub(r'(?<!^)(?=[A-Z])', ' ', name.removesuffix('Error')).lower()
        return 'cannot read the text' if words in ('parse', '') else words
    return None


def _amp(text: str) -> str:
    ''' The & outside $math$ written as "&amp;": schemdraw's SVG text and ziamath put the
        text into XML without escaping it, and "&amp;" then draws an &
    '''
    pieces = re.split(r'(?<!\\)\$', text)
    return '$'.join(p.replace('&', '&amp;') if i % 2 == 0 else p for i, p in enumerate(pieces))


def _guard_text_size() -> None:
    ''' schemdraw measures every text with ziamath when it is installed, whatever the canvas
        draws it with. ziamath fails on an & outside $math$ (S&H, R&D) and on some math that
        matplotlib draws fine, and a single such text stopped the whole export. Measure those
        texts with "&amp;" (what ziamath needs to draw an &) or, failing that, approximately.
    '''
    from schemdraw.backends import svg
    original = getattr(svg.text_size, '__wrapped__', svg.text_size)

    @functools.wraps(original)
    def text_size(text, font='sans', mathfont=None, size=14):
        try:
            return original(text, font=font, mathfont=mathfont, size=size)
        except Exception:
            if not isinstance(text, str):
                raise
        try:
            return original(_amp(text), font=font, mathfont=mathfont, size=size)
        except Exception:
            return svg.svgtext.text_approx_size(text.replace('&', '&amp;'), font=font or 'sans',
                                                size=size)

    svg.text_size = text_size
    for name in ('schemdraw.elements.intcircuits', 'schemdraw.logic.timing'):
        importlib.import_module(name).text_size = text_size    # these import it by name


_guard_text_size()


def _fix_texts(e: Element, canvas: str) -> list[str]:
    ''' Last line of defence, run on every placed element: any text it draws (a pin name,
        a value, a label) that would stop the export is drawn as plain text instead
    '''
    from schemdraw.segments import SegmentText
    notes: list[str] = []
    for seg in e.segments:
        if not isinstance(seg, SegmentText) or not isinstance(seg.text, str):
            continue
        text = seg.text
        if canvas == 'svg':
            mode = schemdraw.svgconfig.text
            err = _svg_text_error(text, mode)
            if err is None:
                continue
            fixed = next((c for c in (_amp(text), text.replace('&', '&amp;'))
                          if _svg_text_error(c, mode) is None), None)
            if fixed is not None:
                seg.text = fixed                  # only the & problem: draws the same
                continue
            plain = text.replace('$', '').replace('&', '&amp;')
            if _svg_text_error(plain, mode) is None:
                seg.text = plain
                notes.append(_math_note('text', text, err))
        else:
            err = math_error(text)
            if err:
                seg.text = plain_text(text)
                notes.append(_math_note('text', text, err))
    return notes


def label_calls(labels: list, notes: Optional[list] = None) -> list[Call]:
    ''' .label() calls. A label whose math cannot be drawn is written as plain text and
        explained in notes, so one typo cannot stop the whole drawing from exporting.
    '''
    calls = []
    for lbl in labels:
        text = lbl.get('text', '')
        if text is None or text == '':
            continue
        if lbl.get('split') and ';' in text:
            text = [_drawable(t.strip(), notes) for t in text.split(';')]
        else:
            text = _drawable(text, notes)
        kw = {}
        for k in ('loc', 'ofst', 'halign', 'valign', 'rotate', 'fontsize', 'font', 'color'):
            v = lbl.get(k)
            if v is None or v == '' or (k == 'rotate' and v is False):
                continue
            kw[k] = to_runtime(v)
        calls.append(Call('label', (text,), kw))
    return calls


def ctor_arguments(comp: Component, spec: ElementSpec) -> tuple[list, dict]:
    ''' Constructor arguments; everything is passed by keyword except Wire's shape '''
    kwargs: dict = {}
    params = dict(comp.params)
    for ps in spec.params:
        if ps.name in params:
            kwargs[ps.name] = to_runtime(params.pop(ps.name), ps.name)
        elif ps.positional:
            # required argument without a value: use the default so the element builds
            kwargs[ps.name] = to_runtime(ps.default, ps.name)
    for k, v in params.items():   # advanced / unknown parameters
        kwargs[k] = to_runtime(v, k)
    args: list = []
    if spec.key == 'elm.Wire' and 'shape' in kwargs:
        args.append(kwargs.pop('shape'))
    return args, kwargs


def component_recipe(comp: Component, settings: Settings, var: Optional[str] = None,
                     point_ref=None, var_of=None) -> Recipe:
    ''' Recipe for one component.

        point_ref(xy) -> Ref or tuple: replaces coordinates with anchor references
        var_of(cid) -> variable name of another component (for attachments)
    '''
    spec = catalog.get(comp.type)
    cls = resolve_class(spec, settings)
    args, kwargs = ctor_arguments(comp, spec)
    chain: list[Call] = []
    pt = point_ref or (lambda p: (p[0], p[1]))
    var_of = var_of or (lambda cid: cid)

    if spec.kind == NORMAL:
        r = round(comp.rot % 360, 6) % 360
        if r in DIRECTIONS:
            chain.append(Call(DIRECTIONS[r]))
        else:
            chain.append(Call('theta', (r,)))
        chain.append(Call('at', ((comp.x, comp.y),)))
        if comp.anchor and not spec.twoterm:
            chain.append(Call('anchor', (comp.anchor,)))
        if spec.twoterm:
            if comp.length:
                chain.append(Call('length', (comp.length,)))
            if comp.shift:
                chain.append(Call('shift', (comp.shift,)))
    elif spec.kind == TWOPOINT:
        x2 = comp.x2 if comp.x2 is not None else comp.x + 3
        y2 = comp.y2 if comp.y2 is not None else comp.y
        chain.append(Call('at', (pt((comp.x, comp.y)),)))
        chain.append(Call('to', (pt((x2, y2)),)))
    elif spec.kind == RECT:
        x2 = comp.x2 if comp.x2 is not None else comp.x + 3
        y2 = comp.y2 if comp.y2 is not None else comp.y - 2
        kwargs = {'corner1': (comp.x, comp.y), 'corner2': (x2, y2), **kwargs}
        chain.append(Call('at', ((0, 0),)))
        chain.append(Call('theta', (0,)))
    elif spec.kind == ATTACH:
        if comp.targets:
            chain.append(Call('at', (ElemRef(comp.targets[0], var_of(comp.targets[0])),)))
    elif spec.kind == ATTACH_LIST:
        args = [[ElemRef(t, var_of(t)) for t in comp.targets]] + args

    if spec.kind in (NORMAL, TWOPOINT) and hasattr(cls, 'dot'):
        if comp.idot:
            chain.append(Call('idot', (), {'open': True} if comp.idot == 'open' else {}))
        if comp.dot:
            chain.append(Call('dot', (), {'open': True} if comp.dot == 'open' else {}))
    if comp.flip:
        chain.append(Call('flip'))
    if comp.reverse:
        chain.append(Call('reverse'))
    scale = comp.style.get('scale')
    if scale not in (None, 1, 1.0):
        chain.append(Call('scale', (scale,)))
    chain.extend(style_calls(comp.style))
    notes: list[str] = []
    chain.extend(label_calls(comp.labels, notes))
    return Recipe(spec.code_ctor, cls, args, kwargs, chain, var=var, cid=comp.id, notes=notes)


def split_arrow(arrow: Optional[str]) -> tuple[str, str]:
    if not arrow:
        return '', ''
    start = arrow[0] if arrow[0] in '<o|' else ''
    end = arrow[-1] if arrow[-1] in '>o|' else ''
    return start, end


def wire_recipes(w: Wire, point_ref=None) -> list[Recipe]:
    pts = [tuple(p) for p in w.points]
    pts = [p for i, p in enumerate(pts) if i == 0 or pkey(p) != pkey(pts[i - 1])]
    if len(pts) < 2:
        return []
    pt = point_ref or (lambda p: p)
    style = {'color': w.color, 'lw': w.lw, 'ls': w.ls}
    astart, aend = split_arrow(w.arrow)

    def mk(ctor, cls, args, a, b, arrow):
        kw = {'arrow': arrow} if arrow else {}
        chain = [Call('at', (pt(a),)), Call('to', (pt(b),))] + style_calls(style)
        return Recipe(ctor, cls, list(args), kw, chain, wid=w.id)

    if len(pts) == 3:
        a, c, b = pts
        horiz_first = abs(a[1] - c[1]) < EPS and abs(c[0] - b[0]) < EPS
        vert_first = abs(a[0] - c[0]) < EPS and abs(c[1] - b[1]) < EPS
        if (horiz_first or vert_first) and not (horiz_first and vert_first):
            arrow = (astart + '-' + aend) if (astart or aend) else ''
            return [mk('elm.Wire', elm.Wire, ('-|' if horiz_first else '|-',), a, b, arrow)]
    out = []
    n = len(pts) - 1
    for i in range(n):
        s = astart if i == 0 else ''
        e = aend if i == n - 1 else ''
        arrow = (s + '-' + e) if (s or e) else ''
        out.append(mk('elm.Line', elm.Line, (), pts[i], pts[i + 1], arrow))
    return out


# ---------------------------------------------------------------------------
# Connectivity: pins and junction dots
# ---------------------------------------------------------------------------

def element_pins(e: Element) -> list[tuple[str, tuple[float, float]]]:
    ''' Connection points of a placed element, one name per position '''
    best: dict[tuple, tuple[int, int, str]] = {}
    for i, (name, pos) in enumerate(e.absanchors.items()):
        if name == 'xy':
            continue
        rank = catalog.pin_rank(name)
        if rank >= 4:
            continue
        k = pkey(pos)
        if k not in best or (rank, i) < best[k][:2]:
            best[k] = (rank, i, name)
    return [(v[2], k) for k, v in sorted(best.items(), key=lambda kv: kv[1][1])]


def _on_segment(p, a, b) -> bool:
    ''' p strictly inside segment a-b (not at the ends) '''
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 < EPS:
        return False
    t = ((px - ax) * dx + (py - ay) * dy) / L2
    if t <= EPS or t >= 1 - EPS:
        return False
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(px - cx, py - cy) < 1e-4


def wire_passes(w: Wire, p) -> bool:
    ''' p lies on the wire but is not one of its two ends '''
    pts = [tuple(q) for q in w.points]
    for q in pts[1:-1]:
        if pkey(q) == pkey(p):
            return True
    return any(_on_segment(p, a, b) for a, b in zip(pts, pts[1:]))


def junctions(wires: list[Wire], pin_sets: list[set]) -> list[tuple[float, float]]:
    ''' Points where three or more connections meet (wire ends, wires passing
        through, and component pins).  pin_sets: one set of pkeys per component.
    '''
    cand: dict[tuple, tuple] = {}
    for w in wires:
        if len(w.points) >= 2:
            for p in (w.points[0], w.points[-1]):
                cand.setdefault(pkey(p), tuple(p))
    out = []
    for k, p in cand.items():
        n = 0
        for w in wires:
            if len(w.points) < 2:
                continue
            ends = sum(1 for q in (w.points[0], w.points[-1]) if pkey(q) == k)
            if ends:
                n += ends
            elif wire_passes(w, p):
                n += 2
        n += sum(1 for s in pin_sets if k in s)
        if n >= 3:
            out.append(p)
    return out


def junction_id(p) -> str:
    ''' Selection id of an automatic junction dot '''
    k = pkey(p)
    return f'j:{k[0]:g},{k[1]:g}'


def junction_point(jid: str) -> Optional[tuple[float, float]]:
    if not jid.startswith('j:'):
        return None
    try:
        x, y = jid[2:].split(',')
        return (float(x), float(y))
    except ValueError:
        return None


def split_junctions(doc: Document, pin_sets: list[set]) -> tuple[list, list]:
    ''' (dots to draw, junctions the user removed) '''
    if not doc.settings.auto_dots:
        return [], []
    hidden = {pkey(p) for p in doc.hidden_dots}
    shown, removed = [], []
    for p in junctions(doc.wires, pin_sets):
        (removed if pkey(p) in hidden else shown).append(p)
    return shown, removed


# ---------------------------------------------------------------------------
# Whole document
# ---------------------------------------------------------------------------

def fix_clips(e: Element) -> None:
    ''' schemdraw applies segment clip boxes (TimingDiagram) in drawing coordinates although
        they are defined in element coordinates, so a diagram not at the origin loses its
        waveforms. Move the clip boxes along with the element.
    '''
    from schemdraw.types import BBox
    t = e.transform
    for s in e.segments:
        c = getattr(s, 'clip', None)
        if c is None:
            continue
        p1 = t.transform((c.xmin, c.ymin))
        p2 = t.transform((c.xmax, c.ymax))
        xs, ys = (p1[0], p2[0]), (p1[1], p2[1])
        # schemdraw's clip convention: BBox(left, top, right, bottom)
        s.clip = BBox(min(xs), max(ys), max(xs), min(ys))


def has_clips(e: Element) -> bool:
    return any(getattr(s, 'clip', None) is not None for s in e.segments)


def make_drawing(settings: Settings, canvas=None) -> schemdraw.Drawing:
    d = schemdraw.Drawing(canvas=canvas, show=False)
    d.config(unit=settings.unit, inches_per_unit=settings.inches_per_unit,
             fontsize=settings.fontsize, font=settings.font, color=settings.color,
             lw=settings.lw, ls=settings.ls, margin=settings.margin)
    if settings.fill:
        d.config(fill=settings.fill)
    else:
        d.dwgparams.pop('fill', None)
    if settings.bgcolor:
        d.config(bgcolor=settings.bgcolor)
    else:
        d.dwgparams.pop('bgcolor', None)
    if settings.mathfont:
        d.config(mathfont=settings.mathfont)
    else:
        d.dwgparams.pop('mathfont', None)
    d.dwgparams['lblofst'] = settings.lblofst
    return d


def dwgparams(settings: Settings) -> dict:
    return dict(make_drawing(settings).dwgparams)


def var_names(doc: Document) -> dict[str, str]:
    ''' Unique Python variable name for every component '''
    used: set[str] = set()
    out: dict[str, str] = {}
    counters: dict[str, int] = {}
    reserved = {'d', 'schemdraw', 'elm', 'logic', 'flow', 'dsp', 'pictorial'}
    for c in doc.components:
        name = c.name.strip()
        name = ''.join(ch if (ch.isalnum() or ch == '_') else '_' for ch in name)
        if name and name[0].isdigit():
            name = '_' + name
        if not name or keyword.iskeyword(name) or name in used or name in reserved:
            base = catalog.get(c.type).name.lower() if c.type in catalog.CATALOG else 'e'
            counters[base] = counters.get(base, 0) + 1
            name = f'{base}{counters[base]}'
            while name in used or name in reserved:
                counters[base] += 1
                name = f'{base}{counters[base]}'
        used.add(name)
        out[c.id] = name
    return out


@dataclass
class Plan:
    recipes: list
    ctx: Context
    drawing: schemdraw.Drawing
    errors: dict                                   # id -> why the element was left out
    warnings: dict = field(default_factory=dict)   # id -> texts drawn as plain text, naming the part

    def warning_lines(self) -> list[str]:
        return [w for notes in self.warnings.values() for w in notes]


def part_title(c: Component) -> str:
    ''' How messages name a part: its name, else its element type '''
    return c.name or (catalog.get(c.type).name if c.type in catalog.CATALOG else c.type)


def plan_document(doc: Document, canvas=None, use_refs: bool = True,
                  text_check: Optional[str] = None) -> Plan:
    ''' Build every element into a Drawing and return the recipe list.
        text_check: whose rules a text must pass to be drawn as math - 'matplotlib' or 'svg'
        (schemdraw's own SVG canvas); by default the canvas's own
    '''
    settings = doc.settings
    d = make_drawing(settings, canvas)
    ctx = Context()
    names = var_names(doc)
    errors: dict[str, str] = {}
    warnings_: dict[str, list[str]] = {}
    recipes: list[Recipe] = []
    check = text_check or ('svg' if canvas == 'svg' else 'matplotlib')

    def note(c: Component, rec: Recipe, e: Element) -> None:
        notes = rec.notes + _fix_texts(e, check)
        if notes:
            warnings_[c.id] = [f'{part_title(c)}: {n}' for n in notes]

    normal = [c for c in doc.components if c.type in catalog.CATALOG
              and catalog.get(c.type).kind not in (ATTACH, ATTACH_LIST)]
    attached = [c for c in doc.components if c.type in catalog.CATALOG
                and catalog.get(c.type).kind in (ATTACH, ATTACH_LIST)]

    anchor_map: dict[tuple, Ref] = {}
    referenced: set[str] = set()
    clipped: list[str] = []

    def point_ref(p):
        if use_refs:
            r = anchor_map.get(pkey(p))
            if r is not None:
                referenced.add(r.cid)
                return r
        return (p[0], p[1])

    pin_sets = []
    for c in normal:
        spec = catalog.get(c.type)
        rec = component_recipe(c, settings, var=names[c.id],
                               point_ref=point_ref if spec.kind == TWOPOINT else None)
        try:
            e = rec.instantiate(ctx)
            d.add(e)
        except Exception as ex:   # keep going; report it
            errors[c.id] = f'{type(ex).__name__}: {ex}'
            continue
        note(c, rec, e)
        if has_clips(e):
            t = e.transform
            fix_clips(e)
            if abs(t.shift[0]) > EPS or abs(t.shift[1]) > EPS or t.theta \
                    or any(abs(v) > EPS for v in t.localshift):
                clipped.append(names[c.id])
        ctx.elements[c.id] = e
        recipes.append(rec)
        pins = element_pins(e)
        pin_sets.append({k for _, k in pins})
        for name, k in pins:
            anchor_map.setdefault(k, Ref(c.id, names[c.id], name, k))

    for w in doc.wires:
        for rec in wire_recipes(w, point_ref):
            try:
                d.add(rec.instantiate(ctx))
                recipes.append(rec)
            except Exception as ex:
                errors[w.id] = f'{type(ex).__name__}: {ex}'

    if settings.auto_dots:
        for p in split_junctions(doc, pin_sets)[0]:
            rec = Recipe('elm.Dot', elm.Dot, chain=[Call('at', ((p[0], p[1]),))])
            d.add(rec.instantiate(ctx))
            recipes.append(rec)

    for c in attached:
        if not all(t in ctx.elements for t in c.targets) or not c.targets:
            errors[c.id] = 'attached element(s) missing'
            continue
        referenced.update(c.targets)
        rec = component_recipe(c, settings, var=names[c.id], var_of=lambda t: names[t])
        try:
            e = rec.instantiate(ctx)
            d.add(e)
        except Exception as ex:
            errors[c.id] = f'{type(ex).__name__}: {ex}'
            continue
        note(c, rec, e)
        ctx.elements[c.id] = e
        recipes.append(rec)

    # Only keep variable assignments that are useful
    comp_by_id = {c.id: c for c in doc.components}
    for rec in recipes:
        if rec.cid and rec.cid not in referenced:
            c = comp_by_id[rec.cid]
            if not c.name:
                rec.var = None
    plan = Plan(recipes, ctx, d, errors, warnings_)
    plan.clipped = clipped
    return plan


def generate_code(doc: Document, file: Optional[str] = None) -> str:
    ''' Python source that reproduces the drawing with schemdraw '''
    plan = plan_document(doc, canvas='svg', text_check='matplotlib')
    s = doc.settings
    lines = ['import schemdraw']
    prefixes = {'elm'}
    for c in doc.components:
        if c.type in catalog.CATALOG:
            prefixes.add(catalog.get(c.type).prefix)
    for prefix, (_m, _p, imp) in catalog.MODULES.items():
        if prefix in prefixes:
            lines.append(imp)
    lines.append('')
    pre = []
    if s.lblofst != DEFAULT_SETTINGS.lblofst:
        pre.append(f'schemdraw.config(lblofst={fmt(s.lblofst)})')
    theme_color, theme_bg = THEMES.get(s.theme, THEMES['default'])
    if s.theme != 'default':
        pre.append(f'schemdraw.theme({s.theme!r})')
    if s.style in ('IEEE', 'IEC'):
        pre.append(f'elm.style(elm.STYLE_{s.style})')
    if pre:
        lines.extend(pre + [''])

    dargs = f'file={fmt_str(file)}' if file else ''
    lines.append(f'with schemdraw.Drawing({dargs}) as d:')
    cfg = {}
    for k in ('unit', 'inches_per_unit', 'fontsize', 'font', 'lw', 'ls', 'margin'):
        v = getattr(s, k)
        if v != getattr(DEFAULT_SETTINGS, k):
            cfg[k] = v
    if s.color != (theme_color if s.theme != 'default' else DEFAULT_SETTINGS.color):
        cfg['color'] = s.color
    if s.bgcolor and (s.theme == 'default' or s.bgcolor != theme_bg):
        cfg['bgcolor'] = s.bgcolor
    if s.fill:
        cfg['fill'] = s.fill
    if s.mathfont:
        cfg['mathfont'] = s.mathfont
    if cfg:
        lines.append('    d.config(' + ', '.join(f'{k}={fmt(v)}' for k, v in cfg.items()) + ')')
    section = None
    comp_type = {c.id: c.type for c in doc.components}
    for rec in plan.recipes:
        if rec.wid:
            sec = 'wires'
        elif rec.cid is None:
            sec = 'dots'
        elif catalog.get(comp_type[rec.cid]).kind in (ATTACH, ATTACH_LIST):
            sec = 'notes'
        else:
            sec = 'parts'
        if sec != section:
            lines.append('')
            lines.append({'parts': '    # Components', 'wires': '    # Wires',
                          'dots': '    # Junction dots', 'notes': '    # Annotations'}[sec])
            section = sec
        lines.append('    ' + rec.code())
    if not plan.recipes:
        lines.append('    pass')
    if getattr(plan, 'clipped', None):
        lines.append('')
        lines.append(f'# Note: plain schemdraw clips the waveforms of {", ".join(plan.clipped)} when it is not')
        lines.append('# placed at (0, 0). SchemStudio corrects this in its own exports; when running this')
        lines.append('# script, draw timing diagrams in a separate Drawing at the origin.')
    if plan.warnings:
        lines.append('')
        lines.append('# Fix these texts (each is drawn as plain text until then):')
        for msg in plan.warning_lines():
            lines.append(f'#   {msg}')
    if plan.errors:
        lines.append('')
        lines.append('# Skipped (could not be built):')
        for cid, msg in plan.errors.items():
            lines.append(f'#   {cid}: {msg}')
    return '\n'.join(lines) + '\n'


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

RASTER = ('png', 'jpg', 'jpeg', 'tif', 'tiff')


def _close(d: schemdraw.Drawing) -> None:
    fig = getattr(d, 'fig', None)
    mfig = getattr(fig, 'fig', None)
    if mfig is not None:
        import matplotlib.pyplot as plt
        plt.close(mfig)


def raster_size(doc: Document, dpi: float) -> tuple[int, int]:
    ''' Pixel size of a raster export at this resolution (measured on a quick render;
        the size scales linearly with dpi)
    '''
    import io
    from PIL import Image
    probe = 40.0
    data = image_bytes(doc, 'png', dpi=probe)
    if not data:
        return (0, 0)
    w, h = Image.open(io.BytesIO(data)).size
    return (round(w * dpi / probe), round(h * dpi / probe))


def dpi_for_max_px(doc: Document, dpi: float, max_px: int) -> float:
    ''' Resolution that keeps the longest side of a raster export within max_px '''
    w, h = raster_size(doc, dpi)
    longest = max(w, h)
    if longest <= max_px or longest == 0:
        return dpi
    return dpi * max_px / longest * 0.995


def _shrink_to(path: str, max_px: int) -> None:
    ''' Final guard: resample the saved image if it is still a few pixels too big '''
    from PIL import Image
    with Image.open(path) as im:
        im.load()
        w, h = im.size
        if max(w, h) <= max_px:
            return
        f = max_px / max(w, h)
        small = im.resize((max(1, round(w * f)), max(1, round(h * f))), Image.LANCZOS)
        dpi = im.info.get('dpi')
    kw = {'dpi': dpi} if dpi else {}
    if path.lower().endswith(('.jpg', '.jpeg')):
        kw['quality'] = 95
    small.save(path, **kw)


def print_scale(doc: Document, print_pt: float) -> float:
    ''' Factor that makes the drawing's font size print_pt points on paper '''
    return print_pt / doc.settings.fontsize if doc.settings.fontsize > 0 else 1.0


_SVG_ROOT = re.compile(r'<svg\b[^>]*>')


def _svg_length(tag: str, name: str):
    return re.search(r'\s' + name + r'="([0-9.]+(?:[eE][-+]?\d+)?)([a-z%]*)"', tag)


def scale_svg(text: str, factor: float) -> str:
    ''' Change the printed size of an SVG (its width and height) without touching the drawing:
        the viewBox keeps the content coordinates, so everything scales together
    '''
    m = _SVG_ROOT.search(text)
    if not m or abs(factor - 1.0) < 1e-12:
        return text
    tag = m.group(0)
    w, h = _svg_length(tag, 'width'), _svg_length(tag, 'height')
    if not (w and h):
        return text
    new = tag
    if 'viewBox=' not in tag:
        new = new.replace('<svg', f'<svg viewBox="0 0 {w.group(1)} {h.group(1)}"', 1)
    for name, mm in (('width', w), ('height', h)):
        v = f'{float(mm.group(1)) * factor:.3f}'.rstrip('0').rstrip('.')
        new = new.replace(mm.group(0), f' {name}="{v}{mm.group(2)}"', 1)
    return text[:m.start()] + new + text[m.end():]


@dataclass
class ExportReport:
    ''' What export_file could not draw exactly as asked '''
    errors: dict = field(default_factory=dict)     # element id -> why it was left out
    warnings: list = field(default_factory=list)   # texts drawn as plain text, naming the part


def export_file(doc: Document, path: str, dpi: float = 300, transparent: bool = False,
                svg_backend: str = 'matplotlib', svg_text: str = 'path',
                max_px: Optional[int] = None, print_pt: Optional[float] = None) -> ExportReport:
    ''' Save the drawing. Format from the file extension.
        svg_backend: 'matplotlib' (exactly like the canvas) or 'svg' (schemdraw's own)
        max_px: for PNG/JPG/TIFF, lower the resolution so the longest side fits in max_px pixels
        print_pt: SVG only - set the printed size so the drawing's font is print_pt points.
            Export every figure with the same value and insert them without a width (Typst,
            LaTeX, Word): fonts, lines and symbols then match from figure to figure.
        The file is written under a temporary name and then takes the place of the old one, so
        a failed export leaves the previous figure intact.
    '''
    ext = path.rsplit('.', 1)[-1].lower()
    if max_px and ext in RASTER:
        dpi = dpi_for_max_px(doc, dpi, max_px)
    canvas = 'svg' if (ext == 'svg' and svg_backend == 'svg') else 'matplotlib'
    if canvas == 'svg':
        try:
            schemdraw.svgconfig.text = svg_text
            schemdraw.svgconfig.svg2 = False   # SVG 1.1 <use xlink:href>: works in Office, Inkscape, Qt
        except ValueError:
            schemdraw.svgconfig.text = 'text'
    plan = plan_document(doc, canvas=canvas)
    if not plan.drawing.elements:
        raise ValueError('The drawing is empty - nothing to export.')
    with fileio.replacing(path) as tmp:
        try:
            plan.drawing.save(tmp, transparent=transparent, dpi=dpi)
        finally:
            _close(plan.drawing)
        if max_px and ext in RASTER:
            _shrink_to(tmp, max_px)
        if print_pt and ext == 'svg':
            with open(tmp, encoding='utf-8') as f:
                text = f.read()
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write(scale_svg(text, print_scale(doc, print_pt)))
    return ExportReport(plan.errors, plan.warning_lines())


# Options of a linked figure (Document.export) that are passed on to export_file
LINK_OPTIONS = ('dpi', 'transparent', 'svg_backend', 'svg_text', 'max_px', 'print_pt')


def linked_path(link: dict, schem_path: Optional[str] = None) -> str:
    ''' File of a linked figure: absolute, or relative to the drawing's folder '''
    p = os.path.expanduser(str(link['path']))
    if not os.path.isabs(p) and schem_path:
        p = os.path.join(os.path.dirname(os.path.abspath(schem_path)), p)
    return p


def export_linked(doc: Document, schem_path: Optional[str] = None) -> tuple[str, ExportReport]:
    ''' Re-export the drawing's linked figure with its saved options: (file, report) '''
    if not doc.export:
        raise ValueError('The drawing has no linked figure.')
    path = linked_path(doc.export, schem_path)
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        raise FileNotFoundError(f'folder not found: {folder}')
    kw = {k: doc.export[k] for k in LINK_OPTIONS if doc.export.get(k) is not None}
    return path, export_file(doc, path, **kw)


def image_bytes(doc: Document, fmt_: str = 'png', dpi: float = 200, transparent: bool = False,
                svg_backend: str = 'matplotlib') -> bytes:
    ''' Rendered drawing as bytes (for clipboard and previews) '''
    import io
    if fmt_ == 'svg' and svg_backend == 'svg':
        plan = plan_document(doc, canvas='svg')
        if not plan.drawing.elements:
            return b''
        return plan.drawing.get_imagedata('svg')
    plan = plan_document(doc, canvas='matplotlib')
    if not plan.drawing.elements:
        return b''
    try:
        plan.drawing.draw(show=False)
        fig = plan.drawing.fig.getfig()
        buf = io.BytesIO()
        fig.savefig(buf, format=fmt_, bbox_inches='tight', transparent=transparent, dpi=dpi,
                    pad_inches=0, bbox_extra_artists=plan.drawing.fig.ax.get_default_bbox_extra_artists())
        return buf.getvalue()
    finally:
        _close(plan.drawing)


def settings_signature(settings: Settings) -> str:
    return json.dumps(settings.to_dict(), sort_keys=True)
