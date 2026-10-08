''' Qt drawing backend for schemdraw.

Implements the same Figure interface as schemdraw.backends.svg/mpl
(plot, text, poly, circle, arc, arrow, bezier, path, image) but records the
primitives as QPainterPaths in *scene coordinates*.  Scene coordinates are
schemdraw drawing units with the y axis flipped (Qt's y points down):

    scene_x = x,  scene_y = -y

Because every element is drawn from schemdraw's own segments, the canvas shows
exactly the geometry that the exported image will have, and grid, pins and
drawing share one coordinate system.

Text (including $math$) is converted to glyph outlines with matplotlib's
text-to-path engine, laid out the same way matplotlib lays out text, so the
canvas matches PNG/PDF export.
'''
from __future__ import annotations

import io
import logging
import math
import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional, Sequence

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QTransform)

import matplotlib.colors as mcolors
from matplotlib import cbook
from matplotlib.font_manager import FontProperties
from matplotlib.textpath import TextPath, TextToPath

logging.getLogger('matplotlib.font_manager').setLevel(logging.ERROR)
logging.getLogger('matplotlib.mathtext').setLevel(logging.ERROR)

_TTP = TextToPath()

DASHES = {  # dash patterns in points (same as the schemdraw SVG backend)
    '--': (7.4, 3.2), 'dashed': (7.4, 3.2),
    ':': (2, 3.3), 'dotted': (2, 3.3),
    '-.': (12.8, 3.2, 2, 3.2), 'dashdot': (12.8, 3.2, 2, 3.2),
}
CAPS = {'round': Qt.RoundCap, 'butt': Qt.FlatCap, 'square': Qt.SquareCap, 'projecting': Qt.SquareCap}
JOINS = {'round': Qt.RoundJoin, 'miter': Qt.MiterJoin, 'bevel': Qt.BevelJoin}


def P(x: float, y: float) -> QPointF:
    ''' Drawing coordinates -> scene point '''
    return QPointF(float(x), -float(y))


@lru_cache(maxsize=512)
def _qcolor_cached(key) -> Optional[QColor]:
    try:
        r, g, b, a = mcolors.to_rgba(key)
    except (ValueError, TypeError):
        return QColor('black')
    if a == 0:
        return None
    return QColor.fromRgbF(r, g, b, a)


def qcolor(c) -> Optional[QColor]:
    ''' Convert any schemdraw/matplotlib color spec to QColor (None = no color) '''
    if c is None or c is False:
        return None
    if isinstance(c, str):
        if c.lower() == 'none' or c == '':
            return None
        return _qcolor_cached(c)
    if isinstance(c, (tuple, list)):
        return _qcolor_cached(tuple(float(v) for v in c))
    return QColor('black')


@dataclass
class Prim:
    ''' One recorded drawing primitive '''
    path: QPainterPath
    pen: Optional[QPen]
    brush: Optional[QBrush]
    z: float
    clip: Optional[QRectF] = None
    image: Optional[QImage] = None
    image_rect: Optional[QRectF] = None
    image_xform: Optional[QTransform] = None
    kind: str = ''            # 'text' for glyph outlines


# --------------------------------------------------------------------------
# Text engine
# --------------------------------------------------------------------------

def _font_props(family: Optional[str], size: float, mathfont: Optional[str]) -> FontProperties:
    family = family or 'sans-serif'
    if family.lower() in ('sans', 'sans-serif', 'arial'):
        family = 'sans-serif'
    if family.lower().endswith(('.ttf', '.otf')) and os.path.exists(family):
        fp = FontProperties(fname=family, size=size)
    else:
        fp = FontProperties(family=family, size=size)
    if mathfont:
        try:
            fp.set_math_fontfamily(mathfont)
        except ValueError:
            pass
    return fp


def mpl_path_to_qpath(path) -> QPainterPath:
    ''' Convert a matplotlib Path to a QPainterPath (no coordinate change) '''
    qp = QPainterPath()
    qp.setFillRule(Qt.WindingFill)
    for verts, code in path.iter_segments(simplify=False, curves=True):
        if code == 1:
            qp.moveTo(verts[0], verts[1])
        elif code == 2:
            qp.lineTo(verts[0], verts[1])
        elif code == 3:
            qp.quadTo(verts[0], verts[1], verts[2], verts[3])
        elif code == 4:
            qp.cubicTo(verts[0], verts[1], verts[2], verts[3], verts[4], verts[5])
        elif code == 79:
            qp.closeSubpath()
    return qp


@lru_cache(maxsize=4096)
def text_layout(s: str, family: Optional[str], size: float, mathfont: Optional[str],
                halign: str, valign: str) -> tuple[QPainterPath, QRectF]:
    ''' Lay out text like matplotlib does (linespacing=1, rotation_mode='anchor').

        Returns the glyph outlines and the layout box, both in points with
        y pointing UP and the alignment anchor at (0, 0).
    '''
    fp = _font_props(family, size, mathfont)
    try:
        _, lp_h, lp_d = _TTP.get_text_width_height_descent('lp', fp, False)
    except Exception:  # pragma: no cover - broken font
        lp_h, lp_d = size, size * 0.2

    lines = s.split('\n')
    min_dy = (lp_h - lp_d)
    thisy = 0.0
    ws: list[float] = []
    ys: list[float] = []
    lpaths: list[QPainterPath] = []
    d = lp_d
    for i, line in enumerate(lines):
        ismath = bool(cbook.is_math_text(line))
        text = line if ismath else line.replace(r'\$', '$')
        w = h = d = 0.0
        qp = QPainterPath()
        if text:
            try:
                w, h, d = _TTP.get_text_width_height_descent(text, fp, ismath)
                qp = mpl_path_to_qpath(TextPath((0, 0), text, size=size, prop=fp))
            except Exception:
                # Invalid mathtext: fall back to literal text
                w, h, d = _TTP.get_text_width_height_descent(text.replace('$', ''), fp, False)
                qp = mpl_path_to_qpath(TextPath((0, 0), text.replace('$', ''), size=size, prop=fp))
        h = max(h, lp_h)
        d = max(d, lp_d)
        if i == 0:
            thisy = -(h - d)
        else:
            thisy -= max(min_dy, (h - d))
        ws.append(float(w))
        ys.append(thisy)
        lpaths.append(qp)
        thisy -= d

    width = max(ws) if ws else 0.0
    ymax = 0.0
    ymin = ys[-1] - d if ys else 0.0

    offx = {'center': width / 2, 'right': width}.get(halign, 0.0)
    if valign == 'center':
        offy = (ymin + ymax) / 2
    elif valign == 'top':
        offy = ymax
    elif valign in ('base', 'baseline'):
        offy = ys[-1] if ys else 0.0
    else:  # bottom
        offy = ymin

    out = QPainterPath()
    out.setFillRule(Qt.WindingFill)
    for w, y, qp in zip(ws, ys, lpaths):
        lx = {'center': (width - w) / 2, 'right': width - w}.get(halign, 0.0)
        out.addPath(qp.translated(lx - offx, y - offy))
    box = QRectF(-offx, ymin - offy, width, ymax - ymin)
    return out, box


# --------------------------------------------------------------------------
# Figure
# --------------------------------------------------------------------------

class QtFigure:
    ''' schemdraw Figure that records Qt primitives '''

    def __init__(self, bgcolor: Optional[str] = None, inches_per_unit: float = 0.5, **kwargs):
        self.prims: list[Prim] = []
        self.inches_per_unit = inches_per_unit or 0.5
        self.pt = 1 / (72 * self.inches_per_unit)   # points -> drawing units
        self._bgcolor = bgcolor or 'white'
        self.gradients: dict[str, tuple] = {}

    # --- schemdraw Figure API that is not drawing related
    def set_bbox(self, bbox) -> None:
        pass

    def bgcolor(self, color: str) -> None:
        self._bgcolor = color

    def add_gradient(self, gradient) -> str:
        gid = f'url(#grad{len(self.gradients)})'
        self.gradients[gid] = tuple(gradient)
        return gid

    def clear(self) -> None:
        self.prims = []

    # --- helpers
    def _pen(self, color, lw, ls='-', capstyle='round', joinstyle='round') -> Optional[QPen]:
        qc = qcolor(color)
        if qc is None or lw is None or lw <= 0:
            return None
        pen = QPen(qc)
        pen.setWidthF(lw * self.pt)
        pen.setCapStyle(CAPS.get(capstyle, Qt.RoundCap))
        pen.setJoinStyle(JOINS.get(joinstyle, Qt.RoundJoin))
        if ls and ls not in ('-', 'solid'):
            dash = DASHES.get(ls)
            if dash is None and isinstance(ls, str):
                try:
                    dash = tuple(float(v) for v in ls.replace(',', ' ').split())
                except ValueError:
                    dash = None
            if dash:
                pen.setDashPattern([max(v / lw, 0.01) for v in dash])
        return pen

    def _brush(self, fill, path: QPainterPath, hatch: bool = False, color=None) -> Optional[QBrush]:
        if fill is None or fill is False:
            if hatch:
                qc = qcolor(color) or QColor('black')
                return QBrush(qc, Qt.BDiagPattern)
            return None
        if fill is True:
            fill = color
        if isinstance(fill, str) and fill == 'bg':
            fill = self._bgcolor
        if isinstance(fill, str) and fill in self.gradients:
            c1, c2, vertical = self.gradients[fill]
            r = path.boundingRect()
            grad = QLinearGradient(r.topLeft(), r.bottomLeft() if vertical else r.topRight())
            grad.setColorAt(0, qcolor(c1) or QColor('white'))
            grad.setColorAt(1, qcolor(c2) or QColor('white'))
            return QBrush(grad)
        qc = qcolor(fill)
        if qc is None:
            return None
        if hatch:
            return QBrush(qc, Qt.BDiagPattern)
        return QBrush(qc)

    @staticmethod
    def _clip(clip) -> Optional[QRectF]:
        if clip is None:
            return None
        return QRectF(P(clip.xmin, clip.ymax), P(clip.xmax, clip.ymin)).normalized()

    def _add(self, path, pen, brush, z, clip=None) -> None:
        if pen is None and brush is None:
            return
        self.prims.append(Prim(path, pen, brush, float(z if z is not None else 1), self._clip(clip)))

    # --- drawing API
    def plot(self, x, y, color='black', ls='-', lw=2, fill=None, capstyle='round',
             joinstyle='round', clip=None, zorder=2) -> None:
        path = QPainterPath()
        start = True
        for xx, yy in zip(x, y):
            if xx is None or yy is None or math.isnan(xx) or math.isnan(yy):
                start = True
                continue
            if start:
                path.moveTo(P(xx, yy))
                start = False
            else:
                path.lineTo(P(xx, yy))
        if fill:
            brush = self._brush(fill, path, color=color)
            if brush is not None:
                self._add(path, None, brush, zorder - 1, clip)
        self._add(path, self._pen(color, lw, ls, capstyle, joinstyle), None, zorder, clip)

    def text(self, s, x, y, color='black', fontsize=14, fontfamily='sans-serif',
             mathfont=None, rotation=0, halign='center', valign='center', bgcolor=None,
             rotation_mode='anchor', clip=None, zorder=3, href=None, decoration=None) -> None:
        if s is None or s == '':
            return
        s = str(s)
        glyphs, box = text_layout(s, fontfamily, float(fontsize), mathfont,
                                  halign or 'center', valign or 'center')
        k = self.pt
        th = math.radians(rotation or 0)
        c, sn = math.cos(th), math.sin(th)
        # (u, v) points, y up  ->  scene
        xf = QTransform(k * c, -k * sn, -k * sn, -k * c, float(x), -float(y))
        qc = qcolor(color) or QColor('black')
        if bgcolor and bgcolor != 'none':
            pad = 2
            bg = QPainterPath()
            bg.addRect(box.adjusted(-pad, -pad, pad, pad))
            bgb = self._brush(bgcolor, bg)
            if bgb is not None:
                self._add(xf.map(bg), None, bgb, zorder - 1, clip)
        path = xf.map(glyphs)
        path.setFillRule(Qt.WindingFill)
        self._add(path, None, QBrush(qc), zorder, clip)
        if self.prims:
            self.prims[-1].kind = 'text'
        if decoration in ('underline', 'overline', 'line-through'):
            yy = {'underline': box.top() - 1,
                  'overline': box.bottom() + 1,
                  'line-through': box.center().y()}[decoration]
            ln = QPainterPath()
            ln.moveTo(box.left(), yy)
            ln.lineTo(box.right(), yy)
            pen = QPen(qc)
            pen.setWidthF(max(fontsize / 14, 0.5) * k)
            self._add(xf.map(ln), pen, None, zorder, clip)

    def poly(self, verts, closed=True, color='black', fill=None, lw=2, ls='-', hatch=False,
             capstyle='round', joinstyle='round', clip=None, zorder=1) -> None:
        verts = list(verts)
        if not verts:
            return
        path = QPainterPath()
        path.moveTo(P(*verts[0]))
        for v in verts[1:]:
            path.lineTo(P(*v))
        if closed:
            path.closeSubpath()
        brush = self._brush(fill, path, hatch=hatch, color=color)
        if brush is not None:
            self._add(path, None, brush, zorder, clip)
        self._add(path, self._pen(color, lw, ls, capstyle, joinstyle), None, zorder, clip)

    def circle(self, center, radius, color='black', fill=None, lw=2, ls='-', clip=None, zorder=1) -> None:
        path = QPainterPath()
        path.addEllipse(P(*center), radius, radius)
        brush = self._brush(fill, path, color=color)
        if brush is not None:
            self._add(path, None, brush, zorder, clip)
        self._add(path, self._pen(color, lw, ls), None, zorder, clip)

    def arrow(self, xy, theta, arrowwidth=.15, arrowlength=.25, color='black', lw=2,
              clip=None, zorder=1) -> None:
        # Same geometry as the matplotlib backend
        dx = arrowlength / 2 * math.cos(math.radians(theta))
        dy = arrowlength / 2 * math.sin(math.radians(theta))
        x, y = xy
        tailx, taily = x - dx, y - dy
        fullen = math.hypot(dx, dy)
        c, s = math.cos(math.radians(theta)), math.sin(math.radians(theta))

        def rot(px, py):
            return (px * c - py * s + tailx, px * s + py * c + taily)
        fin1 = rot(fullen - arrowlength, arrowwidth / 2)
        fin2 = rot(fullen - arrowlength, -arrowwidth / 2)
        path = QPainterPath()
        path.moveTo(P(*fin1))
        path.lineTo(P(x, y))
        path.lineTo(P(*fin2))
        path.closeSubpath()
        qc = qcolor(color)
        if qc is not None:
            self._add(path, None, QBrush(qc), zorder, clip)

    def bezier(self, p, color='black', lw=2, ls='-', capstyle='round', zorder=1,
               arrow=None, arrowlength=.25, arrowwidth=.15, clip=None) -> None:
        p = [tuple(pp) for pp in p]
        lpoints = list(p)
        if arrow is not None:
            if '<' in arrow:
                th1 = math.atan2(p[0][1] - p[1][1], p[0][0] - p[1][0])
                lpoints[0] = (p[0][0] - math.cos(th1) * arrowlength / 2,
                              p[0][1] - math.sin(th1) * arrowlength / 2)
            if '>' in arrow:
                th2 = math.atan2(p[-1][1] - p[-2][1], p[-1][0] - p[-2][0])
                lpoints[-1] = (p[-1][0] - math.cos(th2) * arrowlength / 2,
                               p[-1][1] - math.sin(th2) * arrowlength / 2)
        path = QPainterPath()
        path.moveTo(P(*lpoints[0]))
        if len(lpoints) == 4:
            path.cubicTo(P(*lpoints[1]), P(*lpoints[2]), P(*lpoints[3]))
        else:
            path.quadTo(P(*lpoints[1]), P(*lpoints[2]))
        self._add(path, self._pen(color, lw, ls, capstyle), None, zorder, clip)
        if arrow is not None:
            if '<' in arrow:
                th = math.degrees(math.atan2(p[0][1] - p[1][1], p[0][0] - p[1][0]))
                self.arrow(p[0], th, arrowwidth, arrowlength, color, zorder=zorder, clip=clip)
            elif arrow.startswith('o'):
                self.circle(p[0], arrowwidth / 2, color=color, fill=color, lw=0, zorder=zorder, clip=clip)
            if '>' in arrow:
                th = math.degrees(math.atan2(p[-1][1] - p[-2][1], p[-1][0] - p[-2][0]))
                self.arrow(p[-1], th, arrowwidth, arrowlength, color, zorder=zorder, clip=clip)
            elif arrow.endswith('o'):
                self.circle(p[-1], arrowwidth / 2, color=color, fill=color, lw=0, zorder=zorder, clip=clip)

    def path(self, path, color='black', lw=2, ls='-', fill=None, capstyle='round',
             joinstyle='round', zorder=1, clip=None) -> None:
        ''' SVG-like path: sequence of command strings and points '''
        qp = QPainterPath()
        cmd = 'M'
        pts: list = []

        def flush():
            nonlocal pts
            if cmd == 'M' and pts:
                qp.moveTo(P(*pts[0]))
                for pp in pts[1:]:
                    qp.lineTo(P(*pp))
                pts = []
            elif cmd == 'L':
                for pp in pts:
                    qp.lineTo(P(*pp))
                pts = []
            elif cmd == 'C':
                while len(pts) >= 3:
                    qp.cubicTo(P(*pts[0]), P(*pts[1]), P(*pts[2]))
                    pts = pts[3:]
            elif cmd == 'Q':
                while len(pts) >= 2:
                    qp.quadTo(P(*pts[0]), P(*pts[1]))
                    pts = pts[2:]

        for item in path:
            if isinstance(item, str):
                flush()
                cmd = item.upper()
                pts = []
                if cmd == 'Z':
                    qp.closeSubpath()
            else:
                pts.append((float(item[0]), float(item[1])))
                if cmd in ('M', 'L'):
                    flush()
                    if cmd == 'M':
                        cmd = 'L'   # implicit lineto after moveto
        flush()
        brush = self._brush(fill, qp, color=color)
        if brush is not None:
            self._add(qp, None, brush, zorder, clip)
        self._add(qp, self._pen(color, lw, ls, capstyle, joinstyle), None, zorder, clip)

    def arc(self, center, width, height, theta1=0, theta2=90, angle=0, color='black', lw=2,
            ls='-', fill=None, zorder=1, arrow=None, arrowwidth=.15, arrowlength=.25,
            clip=None) -> None:
        cx, cy = center
        a, b = width / 2, height / 2
        if a <= 0 or b <= 0:
            return
        t1 = math.atan2(width * math.sin(math.radians(theta1)), height * math.cos(math.radians(theta1)))
        t2 = math.atan2(width * math.sin(math.radians(theta2)), height * math.cos(math.radians(theta2)))
        full = abs((theta2 - theta1) % 360) < 1e-9 and theta2 != theta1
        if full:
            t2 = t1 + 2 * math.pi
        else:
            while t2 <= t1:
                t2 += 2 * math.pi
        phi = math.radians(angle)
        cph, sph = math.cos(phi), math.sin(phi)
        n = max(16, int(96 * (t2 - t1) / (2 * math.pi)))
        path = QPainterPath()
        for i in range(n + 1):
            t = t1 + (t2 - t1) * i / n
            ex, ey = a * math.cos(t), b * math.sin(t)
            pt = P(cx + ex * cph - ey * sph, cy + ex * sph + ey * cph)
            if i == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        if full:
            path.closeSubpath()
        brush = self._brush(fill, path, color=color)
        if brush is not None:
            self._add(path, None, brush, zorder, clip)
        self._add(path, self._pen(color, lw, ls), None, zorder, clip)

        if arrow is not None:
            # Same as the SVG backend: arrow tail at the arc end, pointing along the tangent
            x2, y2 = math.cos(math.radians(theta2)), math.sin(math.radians(theta2))
            th2 = math.degrees(math.atan2((width / height) * y2, x2))
            x1, y1 = math.cos(math.radians(theta1)), math.sin(math.radians(theta1))
            th1 = math.degrees(math.atan2((width / height) * y1, x1))

            def rot(px, py, ang, ox=0.0, oy=0.0):
                ca, sa = math.cos(math.radians(ang)), math.sin(math.radians(ang))
                px, py = px - ox, py - oy
                return (px * ca - py * sa + ox, px * sa + py * ca + oy)

            if arrow in ('ccw', 'end', 'both') or '>' in arrow:
                dx = math.cos(math.radians(th2 + 90)) * arrowlength
                dy = math.sin(math.radians(th2 + 90)) * arrowlength
                xy = (cx + a * math.cos(math.radians(th2)), cy + b * math.sin(math.radians(th2)))
                xy = rot(xy[0], xy[1], angle, cx, cy)
                da = rot(dx, dy, angle)
                self.arrow((xy[0] + da[0], xy[1] + da[1]), math.degrees(math.atan2(da[1], da[0])),
                           arrowwidth, arrowlength, color, zorder=zorder, clip=clip)
            if arrow in ('cw', 'start', 'both') or '<' in arrow:
                dx = -math.cos(math.radians(th1 + 90)) * arrowlength
                dy = -math.sin(math.radians(th1 + 90)) * arrowlength
                xy = (cx + a * math.cos(math.radians(th1)), cy + b * math.sin(math.radians(th1)))
                xy = rot(xy[0], xy[1], angle, cx, cy)
                da = rot(dx, dy, angle)
                self.arrow((xy[0] + da[0], xy[1] + da[1]), math.degrees(math.atan2(da[1], da[0])),
                           arrowwidth, arrowlength, color, zorder=zorder, clip=clip)

    def image(self, image, xy, width, height, rotate=0, zorder=1, imgfmt=None) -> None:
        try:
            if isinstance(image, str):
                with open(image, 'rb') as f:
                    data = f.read()
                imgfmt = imgfmt or os.path.splitext(image)[1][1:]
            else:
                image.seek(0)
                data = image.read()
            if (imgfmt or '').lower() == 'svg':
                from PySide6.QtSvg import QSvgRenderer
                rend = QSvgRenderer(data)
                sz = rend.defaultSize()
                w = max(sz.width(), 1) * 4
                h = max(sz.height(), 1) * 4
                qimg = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
                qimg.fill(0)
                p = QPainter(qimg)
                rend.render(p)
                p.end()
            else:
                qimg = QImage()
                qimg.loadFromData(data)
        except Exception:
            return
        if qimg.isNull():
            return
        rect = QRectF(0, -height, width, height)   # lower-left at origin, scene y down
        xf = QTransform()
        xf.translate(float(xy[0]), -float(xy[1]))
        xf.rotate(-float(rotate or 0))
        outline = QPainterPath()
        outline.addRect(rect)
        self.prims.append(Prim(xf.map(outline), None, None, float(zorder or 1),
                               image=qimg, image_rect=rect, image_xform=xf))

    # Unused parts of the Figure API
    def save(self, *args, **kwargs) -> None:
        raise NotImplementedError('QtFigure is for on-screen rendering only')

    def show(self) -> None:
        pass


def paint_prims(painter: QPainter, prims: Sequence[Prim], override: Optional[QColor] = None,
                extra_width: float = 0.0) -> None:
    ''' Paint recorded primitives in z order.

        override: draw every stroke/fill in this color (used for selection glow)
        extra_width: widen strokes by this many scene units
    '''
    for pr in sorted(prims, key=lambda q: q.z):
        if pr.image is not None:
            if override is None:
                painter.save()
                painter.setTransform(pr.image_xform, True)
                painter.drawImage(pr.image_rect, pr.image)
                painter.restore()
            continue
        if pr.clip is not None:
            painter.save()
            painter.setClipRect(pr.clip, Qt.IntersectClip)
        if override is not None:
            if pr.pen is not None:
                pen = QPen(pr.pen)
                pen.setColor(override)
                pen.setWidthF(pr.pen.widthF() + extra_width)
                pen.setStyle(Qt.SolidLine)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(pr.path)
            elif pr.brush is not None:
                pen = QPen(override)
                pen.setWidthF(extra_width)
                pen.setJoinStyle(Qt.RoundJoin)
                painter.setPen(pen)
                painter.setBrush(QBrush(override))
                painter.drawPath(pr.path)
        else:
            painter.setPen(pr.pen if pr.pen is not None else Qt.NoPen)
            painter.setBrush(pr.brush if pr.brush is not None else Qt.NoBrush)
            painter.drawPath(pr.path)
        if pr.clip is not None:
            painter.restore()


def prims_bounds(prims: Sequence[Prim]) -> QRectF:
    ''' Bounding rect of primitives, including stroke widths '''
    r = QRectF()
    for pr in prims:
        br = pr.path.boundingRect()
        if pr.pen is not None:
            w = pr.pen.widthF() / 2
            br = br.adjusted(-w, -w, w, w)
        r = r.united(br) if not r.isNull() else br
    return r
