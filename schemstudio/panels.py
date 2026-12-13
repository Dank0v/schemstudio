''' Dock panels: parts palette, property inspector and generated code. '''
from __future__ import annotations

import ast
import json
import re
from typing import Any, Callable, Optional

from PySide6.QtCore import QLocale, QMimeData, QRegularExpression, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QDrag, QFont, QFontDatabase, QIcon, QPixmap,
                           QRegularExpressionValidator, QSyntaxHighlighter, QTextCharFormat)
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                               QScrollArea, QSizePolicy, QSpinBox, QToolButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget, QApplication)

from . import catalog
from .build import generate_code, junction_point, label_error
from .canvas import MIME
from .catalog import ATTACH, ATTACH_LIST, NORMAL, RECT, TWOPOINT, ParamSpec
from .editor import Editor, quiet_disconnect
from .model import GRID_PRESETS, THEMES, Component, new_label
from .render import Renderer, thumbnail

LS_CHOICES = [('(default)', None), ('solid  -', '-'), ('dashed  --', '--'),
              ('dotted  :', ':'), ('dash-dot  -.', '-.')]
ARROWS = ['', '->', '<-', '<->', '-o', 'o-', 'o-o', '|->', '<-|', '|-|', '-|', '|-']
FONTS = ['sans-serif', 'serif', 'monospace', 'DejaVu Sans', 'DejaVu Serif', 'Arial',
         'Times New Roman', 'Calibri', 'Cambria', 'Consolas', 'Courier New']
MATHFONTS = ['', 'dejavusans', 'dejavuserif', 'cm', 'stix', 'stixsans']


# ---------------------------------------------------------------------------
# Palette
# ---------------------------------------------------------------------------

class PaletteTree(QTreeWidget):
    def startDrag(self, actions) -> None:
        it = self.currentItem()
        key = it.data(0, Qt.UserRole) if it else None
        if not key or catalog.get(key).kind != NORMAL:
            return
        mime = QMimeData()
        mime.setData(MIME, key.encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        icon = it.icon(0)
        if not icon.isNull():
            drag.setPixmap(icon.pixmap(QSize(64, 40)))
        drag.exec(Qt.CopyAction)


class Palette(QWidget):
    elementChosen = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        self.search = QLineEdit()
        self.search.setPlaceholderText(f'Search {len(catalog.CATALOG)} elements…')
        self.search.setClearButtonEnabled(True)
        lay.addWidget(self.search)
        self.tree = PaletteTree()
        self.tree.setHeaderHidden(True)
        self.tree.setIconSize(QSize(56, 34))
        self.tree.setIndentation(10)
        self.tree.setDragEnabled(True)
        self.tree.setDragDropMode(QAbstractItemView.DragOnly)
        self.tree.setUniformRowHeights(True)
        lay.addWidget(self.tree)
        tip = QLabel('Click a part, then click on the sheet.\nOr drag it onto the sheet.')
        tip.setStyleSheet('color: gray; font-size: 11px')
        lay.addWidget(tip)
        self._renderer = Renderer()
        self._pending: list[QTreeWidgetItem] = []
        self._icons: dict[str, QIcon] = {}
        for cat, specs in catalog.categories():
            top = QTreeWidgetItem([f'{cat}  ({len(specs)})'])
            f = top.font(0)
            f.setBold(True)
            top.setFont(0, f)
            top.setFlags(Qt.ItemIsEnabled)
            self.tree.addTopLevelItem(top)
            for spec in specs:
                ch = QTreeWidgetItem([spec.name])
                ch.setData(0, Qt.UserRole, spec.key)
                tipt = f'<b>{spec.code_ctor}</b><br>{spec.doc}'
                if spec.kind == ATTACH:
                    tipt += '<br><i>Select the element first, or click it after choosing this.</i>'
                elif spec.kind == ATTACH_LIST:
                    tipt += '<br><i>Select the elements first (or click them), then choose this.</i>'
                elif spec.kind in (TWOPOINT, RECT):
                    tipt += '<br><i>Placed with two clicks: start and end.</i>'
                ch.setToolTip(0, tipt)
                top.addChild(ch)
                self._pending.append(ch)
            if cat == 'Common':
                top.setExpanded(True)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.itemActivated.connect(self._clicked)
        self.tree.itemExpanded.connect(self._expanded)
        self.search.textChanged.connect(self._filter)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._render_some)
        self._timer.start(15)

    def _expanded(self, top: QTreeWidgetItem) -> None:
        kids = [top.child(i) for i in range(top.childCount())]
        self._pending = [k for k in kids if k in self._pending] + \
                        [p for p in self._pending if p not in kids]
        if not self._timer.isActive() and self._pending:
            self._timer.start(15)

    def _render_some(self) -> None:
        for _ in range(4):
            if not self._pending:
                self._timer.stop()
                return
            it = self._pending.pop(0)
            key = it.data(0, Qt.UserRole)
            try:
                icon = self._icons.get(key)
                if icon is None:
                    icon = QIcon(thumbnail(key, (56, 34), renderer=self._renderer))
                    self._icons[key] = icon
                it.setIcon(0, icon)
            except Exception:
                pass

    def _clicked(self, it: QTreeWidgetItem, col: int = 0) -> None:
        key = it.data(0, Qt.UserRole)
        if key:
            self.elementChosen.emit(key)
        else:
            it.setExpanded(not it.isExpanded())

    def _filter(self, text: str) -> None:
        words = text.lower().split()
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            anyv = False
            for j in range(top.childCount()):
                ch = top.child(j)
                key = ch.data(0, Qt.UserRole)
                spec = catalog.get(key)
                hay = f'{spec.key} {spec.category} {spec.doc}'.lower()
                ok = all(w in hay for w in words)
                ch.setHidden(not ok)
                anyv |= ok
            top.setHidden(not anyv)
            if words:
                top.setExpanded(anyv and top.text(0).split('  ')[0] != 'Common')
        if not words:
            self.tree.topLevelItem(0).setExpanded(True)


# ---------------------------------------------------------------------------
# Small editor widgets
# ---------------------------------------------------------------------------

class NumBox(QDoubleSpinBox):
    ''' Number field that shows 2.5 rather than 2.500 and always uses a decimal point '''

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setLocale(QLocale.c())

    def textFromValue(self, v: float) -> str:
        s = f'{v:.{self.decimals()}f}'
        if '.' in s:
            s = s.rstrip('0').rstrip('.')
        return '0' if s in ('', '-0') else s


class GridCombo(QComboBox):
    ''' Snap grid chooser: presets or any typed value, kept in step with the document '''

    def __init__(self, editor: Optional[Editor] = None, parent=None):
        super().__init__(parent)
        self.editor: Optional[Editor] = None
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.setCompleter(None)     # inline completion would turn a typed 0.2 into 0.25, 1 into 1.5
        for g in GRID_PRESETS:
            self.addItem(f'{g:g}', g)
        # digits only; the range is checked on Enter, so 0 or 500 snap back instead of sticking
        self.lineEdit().setValidator(
            QRegularExpressionValidator(QRegularExpression(r'\d{0,3}([.,]\d{0,6})?'), self))
        self.setMinimumContentsLength(5)
        self.setToolTip('Snap grid in drawing units: pick one or type a value.\n'
                        '[ / ] on the sheet: finer / coarser.  Hold Alt while dragging for a quarter step.')
        self.activated.connect(self._chosen)
        self.lineEdit().editingFinished.connect(self._typed)
        if editor is not None:
            self.set_editor(editor)

    def set_editor(self, editor: Editor) -> None:
        ''' Follow another drawing (the current tab) '''
        if editor is self.editor:
            return
        if self.editor is not None:
            quiet_disconnect(self.editor.gridChanged, self.sync)
            quiet_disconnect(self.editor.changed, self.sync)
        self.editor = editor
        editor.gridChanged.connect(self.sync)
        editor.changed.connect(self.sync)
        self.sync(force=True)

    def sync(self, *_args, force: bool = False) -> None:
        if self.editor is None or (self.lineEdit().hasFocus() and not force):
            return
        g = self.editor.doc.grid
        self.blockSignals(True)
        i = next((i for i in range(self.count()) if abs(self.itemData(i) - g) < 1e-9), -1)
        if i >= 0:
            self.setCurrentIndex(i)
        self.setEditText(f'{g:g}')
        self.blockSignals(False)

    def _chosen(self, i: int) -> None:
        if self.editor is not None:
            self.editor.set_grid(self.itemData(i))
        self.sync()

    def _typed(self) -> None:
        try:
            g = float(self.currentText().strip().replace(',', '.'))
        except ValueError:
            g = 0.0
        if g > 0 and self.editor is not None:
            self.editor.set_grid(g)
        self.sync(force=True)       # shows the grid in use (also after an invalid entry)


class ColorEdit(QWidget):
    committed = Signal(object)   # str or None

    def __init__(self, allow_true: bool = False, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText('default')
        self.btn = QToolButton()
        self.btn.setFixedWidth(26)
        self.btn.setToolTip('Pick a color')
        lay.addWidget(self.edit)
        lay.addWidget(self.btn)
        self.allow_true = allow_true
        self.edit.editingFinished.connect(self._done)
        self.btn.clicked.connect(self._pick)
        self._swatch('')

    def _swatch(self, text: str) -> None:
        pm = QPixmap(16, 16)
        c = QColor(text) if text and text not in ('True', 'none') else None
        if c is None and text:
            try:
                import matplotlib.colors as mc
                r, g, b, a = mc.to_rgba(text)
                c = QColor.fromRgbF(r, g, b, a)
            except Exception:
                c = None
        pm.fill(c if c is not None and c.isValid() else QColor(0, 0, 0, 0))
        self.btn.setIcon(QIcon(pm))

    def set_value(self, v) -> None:
        text = '' if v is None or v is False else ('True' if v is True else str(v))
        if not self.edit.hasFocus():
            self.edit.setText(text)
        self._swatch(text)

    def value(self):
        t = self.edit.text().strip()
        if not t:
            return None
        if self.allow_true and t.lower() == 'true':
            return True
        return t

    def _done(self) -> None:
        self._swatch(self.edit.text().strip())
        self.committed.emit(self.value())

    def _pick(self) -> None:
        cur = QColor(self.edit.text().strip() or 'black')
        c = QColorDialog.getColor(cur, self, 'Pick color', QColorDialog.ShowAlphaChannel)
        if c.isValid():
            self.edit.setText(c.name() if c.alpha() == 255 else c.name(QColor.HexArgb))
            self._done()


def _debounced(fn: Callable, ms: int = 350, parent=None):
    t = QTimer(parent)
    t.setSingleShot(True)
    t.setInterval(ms)
    t.timeout.connect(fn)
    return t


class Section(QWidget):
    ''' Collapsible titled section with a form layout '''

    def __init__(self, title: str, expanded: bool = True, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(2)
        self.btn = QToolButton()
        self.btn.setText(title)
        self.btn.setCheckable(True)
        self.btn.setChecked(expanded)
        self.btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self.btn.setStyleSheet('QToolButton { border: none; font-weight: bold; }')
        self.btn.toggled.connect(self._toggle)
        lay.addWidget(self.btn)
        self.body = QWidget()
        self.form = QFormLayout(self.body)
        self.form.setContentsMargins(8, 0, 0, 0)
        self.form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        lay.addWidget(self.body)
        self.body.setVisible(expanded)
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        lay.addWidget(line)

    def _toggle(self, on: bool) -> None:
        self.btn.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.body.setVisible(on)


# ---------------------------------------------------------------------------
# Inspector
# ---------------------------------------------------------------------------

class Inspector(QScrollArea):
    ''' Properties of the selection (or drawing settings when nothing is selected) '''

    def __init__(self, editor: Editor, parent=None):
        super().__init__(parent)
        self.editor = editor
        self.setWidgetResizable(True)
        self.setMinimumWidth(290)
        self._key = None
        self._refreshers: list[Callable] = []
        self._timers: list = []
        self._first_label: Optional[QLineEdit] = None
        self._build_pending = False
        self._build_timer = QTimer(self)
        self._build_timer.setSingleShot(True)
        self._build_timer.setInterval(0)
        self._build_timer.timeout.connect(self._do_build)
        editor.selectionChanged.connect(self.update_view)
        editor.changed.connect(self.update_view)
        editor.gridChanged.connect(self._grid_changed)
        self.update_view(immediate=True)

    def _grid_changed(self, _g: float) -> None:
        self.update_view()

    # ---------------------------------------------------------------- structure
    def _structure_key(self):
        ed = self.editor
        sel = ed.selection
        if not sel:
            return ('settings',)
        if len(sel) == 1 and sel[0].startswith('j:'):
            return ('junction', sel[0], ed.is_removed_dot(sel[0]))
        if len(sel) == 1:
            c = ed.doc.component(sel[0])
            if c is not None:
                b = ed.built.get(c.id)
                return ('comp', c.id, c.type, len(c.labels), tuple(sorted(b.anchors)) if b else (),
                        bool(b and b.error))
            w = ed.doc.wire(sel[0])
            if w is not None:
                return ('wire', w.id)
        return ('multi', tuple(sel))

    def update_view(self, immediate: bool = False) -> None:
        ''' Refresh values in place, or rebuild the panel when its layout must change.

            A rebuild is deferred to the next event-loop turn: the change usually comes
            from one of the panel's own widgets (e.g. ticking "bulk" adds an anchor),
            and deleting that widget while Qt is still inside its click handler crashes.
        '''
        key = self._structure_key()
        if key != self._key or self._build_pending:
            if immediate:
                self._do_build()
            else:
                self._build_pending = True
                self._build_timer.start()
        else:
            for r in self._refreshers:
                r()

    def _do_build(self) -> None:
        self._build_timer.stop()
        self._build_pending = False
        self._key = self._structure_key()
        self._build()

    def focus_label(self) -> None:
        if self._first_label is not None:
            self._first_label.setFocus()
            self._first_label.selectAll()

    def _build(self) -> None:
        self._refreshers = []
        self._timers = []
        self._first_label = None
        w = QWidget()
        self.lay = QVBoxLayout(w)
        self.lay.setContentsMargins(6, 6, 6, 6)
        self.lay.setSpacing(2)
        k = self._key
        if k[0] == 'settings':
            self._build_settings()
        elif k[0] == 'comp':
            self._build_component(self.editor.doc.component(k[1]))
        elif k[0] == 'wire':
            self._build_wire(self.editor.doc.wire(k[1]))
        elif k[0] == 'junction':
            self._build_junction(k[1], k[2])
        else:
            self._build_multi()
        self.lay.addStretch(1)
        old = self.takeWidget()
        self.setWidget(w)
        if old is not None:
            old.hide()
            old.deleteLater()   # never delete synchronously: a child may be emitting a signal

    # ---------------------------------------------------------------- field factories
    def _reg(self, fn: Callable) -> None:
        self._refreshers.append(fn)
        fn()

    def f_float(self, get: Callable, put: Callable, step=0.1, decimals=3, lo=-1e5, hi=1e5,
                special: Optional[str] = None, tip: str = '') -> QDoubleSpinBox:
        ''' step: a number, or a function giving it (e.g. the current grid) '''
        sb = NumBox()
        sb.setDecimals(decimals)
        sb.setRange(lo, hi)
        if not callable(step):
            sb.setSingleStep(step)
        sb.setKeyboardTracking(False)
        sb.setToolTip(tip)
        if special:
            sb.setSpecialValueText(special)
        state = {'last': None}

        def refresh():
            if callable(step):
                sb.setSingleStep(step())
            if sb.hasFocus():
                return
            v = get()
            sb.blockSignals(True)
            sb.setValue(lo if (v is None and special) else (v if v is not None else 0.0))
            sb.blockSignals(False)
            state['last'] = sb.value()

        def commit():
            v = sb.value()
            if state['last'] is not None and abs(v - state['last']) < 1e-12:
                return
            state['last'] = v
            put(None if (special and v <= lo) else round(v, 6))
        t = _debounced(commit)
        self._timers.append(t)
        sb.valueChanged.connect(lambda _v: t.start())
        sb.editingFinished.connect(commit)
        self._reg(refresh)
        return sb

    def f_int(self, get, put, lo=-100000, hi=100000, special: Optional[str] = None, tip='') -> QSpinBox:
        sb = QSpinBox()
        sb.setRange(lo, hi)
        sb.setKeyboardTracking(False)
        sb.setToolTip(tip)
        if special:
            sb.setSpecialValueText(special)
        state = {'last': None}

        def refresh():
            if sb.hasFocus():
                return
            v = get()
            sb.blockSignals(True)
            sb.setValue(lo if (v is None and special) else (int(v) if v is not None else 0))
            sb.blockSignals(False)
            state['last'] = sb.value()

        def commit():
            v = sb.value()
            if v == state['last']:
                return
            state['last'] = v
            put(None if (special and v <= lo) else v)
        t = _debounced(commit)
        self._timers.append(t)
        sb.valueChanged.connect(lambda _v: t.start())
        sb.editingFinished.connect(commit)
        self._reg(refresh)
        return sb

    def f_text(self, get, put, placeholder='', tip='') -> QLineEdit:
        le = QLineEdit()
        le.setPlaceholderText(placeholder)
        le.setToolTip(tip)

        def refresh():
            if le.hasFocus():
                return
            v = get()
            le.setText('' if v is None else str(v))
        le.editingFinished.connect(lambda: put(le.text() if le.text() != '' else None))
        self._reg(refresh)
        return le

    def _math_check(self, le: QLineEdit, split: Callable[[], bool], tip: str) -> None:
        ''' The field turns red while its $math$ cannot be drawn, and the tooltip says why
            (checked as you type; the drawing shows such a label as plain text)
        '''
        def check(*_args):
            try:
                err = label_error(le.text(), split())
            except Exception:       # the part is being deleted
                err = None
            want = (f'Math error: {err}.\nUntil it is fixed, the drawing shows this label as '
                    f'plain text.\n\n{tip}') if err else tip
            if le.toolTip() != want:
                le.setToolTip(want)
                le.setStyleSheet('QLineEdit { background: #ffd9d9; color: black; }' if err else '')
                le.setProperty('mathError', bool(err))
        le.textChanged.connect(check)
        self._reg(check)

    def f_bool(self, get, put, text='', tip='') -> QCheckBox:
        cb = QCheckBox(text)
        cb.setToolTip(tip)

        def refresh():
            cb.blockSignals(True)
            cb.setChecked(bool(get()))
            cb.blockSignals(False)
        cb.toggled.connect(lambda v: put(bool(v)))
        self._reg(refresh)
        return cb

    def f_combo(self, items: list[tuple[str, Any]], get, put, editable=False, tip='') -> QComboBox:
        cb = QComboBox()
        cb.setEditable(editable)
        cb.setToolTip(tip)
        for text, val in items:
            cb.addItem(text, val)

        def refresh():
            v = get()
            cb.blockSignals(True)
            idx = next((i for i in range(cb.count()) if cb.itemData(i) == v), -1)
            if idx >= 0:
                cb.setCurrentIndex(idx)
            elif editable:
                cb.setEditText('' if v is None else str(v))
            cb.blockSignals(False)

        def activated(i):
            put(cb.itemData(i))
        cb.activated.connect(activated)
        if editable:
            cb.lineEdit().editingFinished.connect(
                lambda: put(cb.currentData() if cb.currentText() == cb.itemText(cb.currentIndex())
                            else (cb.currentText().strip() or None)))
        self._reg(refresh)
        return cb

    def f_color(self, get, put, allow_true=False, tip='') -> ColorEdit:
        ce = ColorEdit(allow_true)
        ce.setToolTip(tip)
        ce.committed.connect(put)
        self._reg(lambda: ce.set_value(get()))
        return ce

    def f_literal(self, get, put, multiline=False, tip='') -> QWidget:
        ''' Python literal (list, dict, tuple...) '''
        def to_text(v):
            if v is None:
                return ''
            return json.dumps(v, indent=1) if multiline else repr(v)

        def parse(text):
            text = text.strip()
            if not text:
                return None, True
            try:
                v = ast.literal_eval(text)
            except Exception:
                try:
                    v = json.loads(text)
                except Exception:
                    return None, False
            return json.loads(json.dumps(v)), True
        if multiline:
            box = QWidget()
            lay = QVBoxLayout(box)
            lay.setContentsMargins(0, 0, 0, 0)
            te = QPlainTextEdit()
            te.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
            te.setMinimumHeight(110)
            te.setToolTip(tip)
            btn = QPushButton('Apply')
            lay.addWidget(te)
            lay.addWidget(btn)

            def refresh():
                if not te.hasFocus():
                    te.setPlainText(to_text(get()))

            def apply():
                v, ok = parse(te.toPlainText())
                te.setStyleSheet('' if ok else 'border: 1px solid red')
                if ok:
                    put(v)
                else:
                    self.editor.message.emit('Not a valid Python/JSON literal')
            btn.clicked.connect(apply)
            self._reg(refresh)
            return box
        le = QLineEdit()
        le.setToolTip(tip)
        le.setPlaceholderText('default')

        def refresh():
            if not le.hasFocus():
                le.setText(to_text(get()))

        def done():
            v, ok = parse(le.text())
            le.setStyleSheet('' if ok else 'border: 1px solid red')
            if ok:
                put(v)
            else:
                self.editor.message.emit('Not a valid Python literal, e.g. (1, 2) or [\'a\', \'b\']')
        le.editingFinished.connect(done)
        self._reg(refresh)
        return le

    def _param_widget(self, ps: ParamSpec, get, put) -> QWidget:
        tip = ps.doc or ''
        if ps.kind == 'bool':
            return self.f_bool(lambda: (get() if get() is not None else bool(ps.default)), put, tip=tip)
        if ps.kind == 'int':
            if ps.default is None:
                return self.f_int(get, put, lo=-100001, special='default', tip=tip)
            return self.f_int(lambda: get() if get() is not None else ps.default, put, tip=tip)
        if ps.kind == 'float':
            if ps.default is None:
                return self.f_float(get, put, lo=-100001, special='default', tip=tip)
            step = 0.05 if abs(ps.default) < 1 else (0.1 if abs(ps.default) < 5 else 1)
            return self.f_float(lambda: get() if get() is not None else ps.default, put,
                                step=step, tip=tip)
        if ps.kind == 'color':
            return self.f_color(get, put, allow_true=True, tip=tip)
        if ps.kind == 'choice':
            items = [('(default' + (f': {ps.default}' if ps.default else '') + ')', None)]
            items += [(str(c), c) for c in ps.choices if c != '']
            return self.f_combo(items, get, put, tip=tip)
        if ps.kind == 'str':
            return self.f_text(get, put, placeholder=str(ps.default) if ps.default else 'default', tip=tip)
        return self.f_literal(get, put, multiline=ps.multiline, tip=tip)

    # ---------------------------------------------------------------- helpers to edit
    def _upd(self, cid: str, label: str, fn: Callable[[Component], None]) -> None:
        self.editor.update_components([cid], fn, label)

    # ---------------------------------------------------------------- settings
    def _build_settings(self) -> None:
        ed = self.editor
        s = lambda: ed.doc.settings
        hdr = QLabel('<b>Drawing settings</b><br><span style="color:gray">Nothing selected. '
                     'These apply to the whole schematic (schemdraw config / theme / style).</span>')
        hdr.setWordWrap(True)
        self.lay.addWidget(hdr)

        def put(attr, label=None):
            def f(v):
                ed.update_settings(lambda st: setattr(st, attr, v), label or f'set {attr}')
            return f

        sec = Section('Look')
        self.lay.addWidget(sec)

        def set_theme(name):
            def f(st):
                st.theme = name or 'default'
                st.color, bg = THEMES[st.theme]
                st.bgcolor = None if st.theme == 'default' else bg
            ed.update_settings(f, 'theme')
        sec.form.addRow('Theme', self.f_combo([(t, t) for t in THEMES], lambda: s().theme, set_theme,
                                              tip='schemdraw.theme(...)'))
        sec.form.addRow('Symbols', self.f_combo(
            [('default', 'default'), ('IEEE / US', 'IEEE'), ('IEC / European', 'IEC')],
            lambda: s().style, put('style', 'symbol style'),
            tip='elm.style(elm.STYLE_IEC) - changes Resistor, ResistorVar, Potentiometer, '
                'Photoresistor and Fuse'))
        sec.form.addRow('Line color', self.f_color(lambda: s().color, lambda v: put('color')(v or 'black')))
        sec.form.addRow('Background', self.f_color(lambda: s().bgcolor, put('bgcolor'),
                                                   tip='Empty = none (white on screen, transparent option on export)'))
        sec.form.addRow('Fill', self.f_color(lambda: s().fill, put('fill'), tip='Default fill for closed shapes'))
        sec.form.addRow('Line width', self.f_float(lambda: s().lw, put('lw'), step=0.25, lo=0.1, hi=20))
        sec.form.addRow('Line style', self.f_combo(LS_CHOICES[1:], lambda: s().ls, lambda v: put('ls')(v or '-')))

        sec = Section('Text')
        self.lay.addWidget(sec)
        sec.form.addRow('Font size', self.f_float(lambda: s().fontsize, put('fontsize'), step=1, lo=4, hi=72))
        sec.form.addRow('Font', self.f_combo([(f, f) for f in FONTS], lambda: s().font,
                                             lambda v: put('font')(v or 'sans-serif'), editable=True))
        sec.form.addRow('Math font', self.f_combo([(m or '(default)', m or None) for m in MATHFONTS],
                                                  lambda: s().mathfont, put('mathfont'),
                                                  tip='Font for $...$ math text'))
        sec.form.addRow('Label offset', self.f_float(lambda: s().lblofst, put('lblofst'), step=0.05, lo=0, hi=5))
        sec.form.addRow('Auto labels', self.f_combo(
            [('math  $R_1$', 'math'), ('plain  R1', 'plain'), ('none', 'none')],
            lambda: s().label_style, put('label_style', 'auto label style'),
            tip='Label given to newly placed parts'))

        sec = Section('Geometry')
        self.lay.addWidget(sec)
        sec.form.addRow('Unit', self.f_float(lambda: s().unit, put('unit'), step=0.5, lo=0.5, hi=20,
                                             tip='Full length of a two-terminal element (default 3)'))
        sec.form.addRow('Inches / unit', self.f_float(lambda: s().inches_per_unit, put('inches_per_unit'),
                                                      step=0.05, lo=0.05, hi=5,
                                                      tip='Drawing scale in the exported image'))
        sec.form.addRow('Margin', self.f_float(lambda: s().margin, put('margin'), step=0.05, lo=0, hi=10))
        sec.form.addRow('', self.f_bool(lambda: s().auto_dots, put('auto_dots', 'junction dots'),
                                        'Automatic junction dots'))
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        removed_lbl = QLabel()
        restore = QPushButton('Restore all')
        restore.setToolTip('Bring back every junction dot you removed')
        restore.clicked.connect(lambda: ed.restore_dots(None))
        h.addWidget(removed_lbl, 1)
        h.addWidget(restore)

        def refresh_removed():
            n = len(ed.removed_junctions)
            removed_lbl.setText(f'<span style="color:gray">{n} dot{"s" if n != 1 else ""} removed</span>')
            restore.setEnabled(n > 0)
        self._reg(refresh_removed)
        sec.form.addRow('', row)
        sec.form.addRow('Grid', GridCombo(ed))
        n = QLabel(f'<span style="color:gray">{len(ed.doc.components)} parts, '
                   f'{len(ed.doc.wires)} wires</span>')
        self.lay.addWidget(n)
        self._reg(lambda: n.setText(f'<span style="color:gray">{len(ed.doc.components)} parts, '
                                    f'{len(ed.doc.wires)} wires</span>'))

    # ---------------------------------------------------------------- component
    def _build_component(self, comp: Component) -> None:
        ed = self.editor
        cid = comp.id
        spec = catalog.get(comp.type)
        c = lambda: ed.doc.component(cid)
        b = ed.built.get(cid)
        hdr = QLabel(f'<b style="font-size:13px">{spec.name}</b> &nbsp;<span style="color:gray">'
                     f'{spec.code_ctor} · {spec.category}</span><br>'
                     f'<span style="color:#555">{spec.doc}</span>')
        hdr.setWordWrap(True)
        hdr.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lay.addWidget(hdr)
        if b is not None and b.error:
            err = QLabel(f'<span style="color:red">Cannot build: {b.error}</span>')
            err.setWordWrap(True)
            self.lay.addWidget(err)

        top = QFormLayout()
        top.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        def rename(v):
            v = (v or '').strip()
            if v != c().name:
                self._upd(cid, 'rename', lambda cc: ed._rename(cc, v))
        top.addRow('Name', self.f_text(lambda: c().name, rename, placeholder='(auto)',
                                       tip='Reference / variable name used in the generated code'))
        self.lay.addLayout(top)

        # ---- placement
        sec = Section('Placement')
        self.lay.addWidget(sec)
        g = lambda: ed.doc.grid or 0.5      # noqa: E731 - step of the position fields
        g2 = lambda: (ed.doc.grid or 0.5) / 2   # noqa: E731

        def setter(attr, label):
            return lambda v: self._upd(cid, label, lambda cc: setattr(cc, attr, v))
        if spec.kind == NORMAL:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(QLabel('x'))
            h.addWidget(self.f_float(lambda: c().x, setter('x', 'move'), step=g, decimals=5))
            h.addWidget(QLabel('y'))
            h.addWidget(self.f_float(lambda: c().y, setter('y', 'move'), step=g, decimals=5))
            sec.form.addRow('Position', row)
            rot = QWidget()
            h = QHBoxLayout(rot)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(self.f_float(lambda: c().rot, lambda v: setter('rot', 'rotate')((v or 0) % 360),
                                     step=90, lo=-360, hi=720, decimals=1,
                                     tip='theta: element direction in degrees'))
            for text, delta in (('⟲', 90), ('⟳', -90)):
                btn = QToolButton()
                btn.setText(text)
                btn.clicked.connect(lambda _=False, d=delta: setter('rot', 'rotate')((c().rot + d) % 360))
                h.addWidget(btn)
            sec.form.addRow('Rotation', rot)
            fr = QWidget()
            h = QHBoxLayout(fr)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(self.f_bool(lambda: c().flip, setter('flip', 'flip'), 'flip()',
                                    tip='Mirror up/down in the element\'s own frame'))
            h.addWidget(self.f_bool(lambda: c().reverse, setter('reverse', 'reverse'), 'reverse()',
                                    tip='Mirror left/right (swaps direction of diodes, sources...)'))
            sec.form.addRow('', fr)
            if not spec.twoterm and b is not None and b.anchors:
                names = [n for n in (b.element.anchors if b.element is not None else b.anchors)]
                items = [('(origin)', None)] + [(n, n) for n in names]

                def set_anchor(v):
                    # keep the element where it is: move the placement point to the new anchor
                    cur = ed.built.get(cid)
                    def f(cc):
                        if cur is not None and v in cur.anchors:
                            cc.x, cc.y = round(cur.anchors[v][0], 6), round(cur.anchors[v][1], 6)
                        cc.anchor = v
                    self._upd(cid, 'placement anchor', f)
                sec.form.addRow('Anchor', self.f_combo(items, lambda: c().anchor, set_anchor,
                                                       tip='.anchor(name): which anchor sits at the position'))
            sec.form.addRow('Scale', self.f_float(lambda: c().style.get('scale', 1.0),
                                                  lambda v: self._upd(cid, 'scale', lambda cc: cc.style.__setitem__('scale', v)),
                                                  step=0.1, lo=0.05, hi=20))
            if spec.twoterm and ed.lead_geometry(cid) is not None:
                def geo(i):
                    def f():
                        v = ed.lead_geometry(cid)
                        return round(v[i] if i else v[0] + v[1] + v[2], 5) if v else None
                    return f
                body = ed.lead_geometry(cid)[0]
                sec.form.addRow('Length', self.f_float(
                    geo(0), lambda v: ed.set_leads(cid, total=v), step=g, decimals=5,
                    lo=round(body, 5), hi=1000,
                    tip=f'.length(): total length, body ({body:g}) plus both leads. '
                        'Or drag the square handles at the ends of the selected part.'))
                sec.form.addRow('Start lead', self.f_float(
                    geo(1), lambda v: ed.set_leads(cid, start=v), step=g2, decimals=5, lo=0, hi=1000,
                    tip='Wire length sticking out at the start (.length() and .shift())'))
                sec.form.addRow('End lead', self.f_float(
                    geo(2), lambda v: ed.set_leads(cid, end=v), step=g2, decimals=5, lo=0, hi=1000,
                    tip='Wire length sticking out at the end (.length() and .shift())'))
        elif spec.kind in (TWOPOINT, RECT):
            for lbl, ax, ay in (('Start', 'x', 'y'), ('End', 'x2', 'y2')):
                row = QWidget()
                h = QHBoxLayout(row)
                h.setContentsMargins(0, 0, 0, 0)
                h.addWidget(QLabel('x'))
                h.addWidget(self.f_float(lambda a=ax: getattr(c(), a), setter(ax, 'move'), step=g,
                                         decimals=5))
                h.addWidget(QLabel('y'))
                h.addWidget(self.f_float(lambda a=ay: getattr(c(), a), setter(ay, 'move'), step=g,
                                         decimals=5))
                sec.form.addRow(lbl, row)
        else:
            names = ', '.join((ed.doc.component(t).name or ed.doc.component(t).type.split('.')[-1])
                              for t in comp.targets if ed.doc.component(t))
            lab = QLabel(names or '-')
            lab.setWordWrap(True)
            sec.form.addRow('Attached to', lab)
        if spec.kind in (NORMAL, TWOPOINT) and hasattr(spec.cls, 'dot'):
            dots = [('none', None), ('filled', 'filled'), ('open', 'open')]
            sec.form.addRow('Start dot', self.f_combo(dots, lambda: c().idot, setter('idot', 'dot'),
                                                      tip='.idot()'))
            sec.form.addRow('End dot', self.f_combo(dots, lambda: c().dot, setter('dot', 'dot'),
                                                    tip='.dot()'))

        # ---- labels
        sec = Section('Labels')
        self.lay.addWidget(sec)
        anchors = list(b.anchors) if b is not None else []
        for i in range(len(comp.labels)):
            self._label_box(sec, cid, i, anchors)
        add = QPushButton('+ Add label')
        add.clicked.connect(lambda: self._upd(cid, 'add label', lambda cc: cc.labels.append(new_label(''))))
        sec.form.addRow(add)

        # ---- parameters
        def pget(name):
            return lambda: c().params.get(name)

        def pput(ps: ParamSpec):
            def f(v):
                def g_(cc):
                    if v is None or (ps.default is not None and ps.kind != 'literal'
                                     and v == ps.default and type(v) is type(ps.default)):
                        if ps.positional and v is None:
                            return
                        cc.params.pop(ps.name, None)
                    else:
                        cc.params[ps.name] = v
                self._upd(cid, f'set {ps.name}', g_)
            return f
        if spec.params:
            sec = Section('Parameters')
            self.lay.addWidget(sec)
            for ps in spec.params:
                w = self._param_widget(ps, pget(ps.name), pput(ps))
                lab = QLabel(ps.name)
                lab.setToolTip(ps.doc)
                if ps.multiline:
                    sec.form.addRow(lab)
                    sec.form.addRow(w)
                else:
                    sec.form.addRow(lab, w)
        if spec.advanced:
            sec = Section('Advanced (element defaults)', expanded=False)
            self.lay.addWidget(sec)
            for ps in spec.advanced:
                w = self._param_widget(ps, pget(ps.name), pput(ps))
                lab = QLabel(ps.name)
                lab.setToolTip(ps.doc or f'default: {ps.default!r}')
                sec.form.addRow(lab, w)

        # ---- style
        self._style_section(lambda: c().style, [cid], has_fill=True)

    def _label_box(self, sec: Section, cid: str, i: int, anchors: list) -> None:
        ed = self.editor
        c = lambda: ed.doc.component(cid)
        L = lambda: c().labels[i] if i < len(c().labels) else {}

        def put(key, label='edit label'):
            def f(v):
                def g_(cc):
                    if i < len(cc.labels):
                        cc.labels[i][key] = v
                self._upd(cid, label, g_)
            return f
        box = QFrame()
        box.setFrameShape(QFrame.StyledPanel)
        grid = QGridLayout(box)
        grid.setContentsMargins(4, 4, 4, 4)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(2)
        tip = 'Label text. Use $...$ for math: $V_{out}$, $\\Omega$, $\\mu$F'
        text = self.f_text(lambda: L().get('text'), lambda v: put('text')(v or ''),
                           placeholder='text, e.g. $R_1$ or 10k$\\Omega$', tip=tip)
        self._math_check(text, lambda: bool(L().get('split')), tip)
        if self._first_label is None:
            self._first_label = text
        rm = QToolButton()
        rm.setText('✕')
        rm.setToolTip('Remove label')
        rm.clicked.connect(lambda: self._upd(cid, 'remove label', lambda cc: cc.labels.pop(i)))
        grid.addWidget(QLabel(f'#{i + 1}'), 0, 0)
        grid.addWidget(text, 0, 1, 1, 3)
        grid.addWidget(rm, 0, 4)
        locs = [('(default)', None), ('top', 'top'), ('bottom', 'bottom'), ('left', 'left'),
                ('right', 'right'), ('center', 'center')] + [(a, a) for a in anchors]
        grid.addWidget(QLabel('loc'), 1, 0)
        grid.addWidget(self.f_combo(locs, lambda: L().get('loc'), put('loc'), editable=True,
                                    tip='Side of the element, or an anchor name'), 1, 1)
        grid.addWidget(QLabel('ofst'), 1, 2)

        def put_ofst(v):
            if v is None:
                return put('ofst')(None)
            try:
                parts = [float(p) for p in re.split(r'[,\s]+', str(v).strip('()[] ')) if p]
            except ValueError:
                ed.message.emit('Offset: a number, or "dx, dy"')
                return
            put('ofst')(parts[0] if len(parts) == 1 else parts[:2])
        grid.addWidget(self.f_text(lambda: (', '.join(f'{x:g}' for x in L()['ofst'])
                                            if isinstance(L().get('ofst'), list) else L().get('ofst')),
                                   put_ofst, placeholder='default', tip='Offset: number or "dx, dy"'),
                       1, 3, 1, 2)
        grid.addWidget(QLabel('size'), 2, 0)
        grid.addWidget(self.f_float(lambda: L().get('fontsize'), put('fontsize'), step=1, lo=0, hi=96,
                                    decimals=1, special='default'), 2, 1)
        grid.addWidget(QLabel('color'), 2, 2)
        grid.addWidget(self.f_color(lambda: L().get('color'), put('color')), 2, 3, 1, 2)
        grid.addWidget(QLabel('align'), 3, 0)
        grid.addWidget(self.f_combo([('(auto)', None), ('left', 'left'), ('center', 'center'),
                                     ('right', 'right')], lambda: L().get('halign'), put('halign'),
                                    tip='Horizontal alignment'), 3, 1)
        grid.addWidget(self.f_combo([('(auto)', None), ('top', 'top'), ('center', 'center'),
                                     ('bottom', 'bottom'), ('base', 'base')],
                                    lambda: L().get('valign'), put('valign'),
                                    tip='Vertical alignment'), 3, 2, 1, 3)
        opts = QWidget()
        h = QHBoxLayout(opts)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self.f_bool(lambda: L().get('rotate'), put('rotate'), 'rotate',
                                tip='Rotate the label with the element'))
        h.addWidget(self.f_bool(lambda: L().get('split'), put('split'), 'spread ; items',
                                tip='Split the text at ";" and spread the parts along the element, '
                                    'e.g. "+;$v_o$;-"'))
        grid.addWidget(opts, 4, 0, 1, 5)
        sec.form.addRow(box)

    def _style_section(self, getstyle: Callable[[], dict], ids: list[str], has_fill: bool) -> None:
        ed = self.editor
        sec = Section('Style')
        self.lay.addWidget(sec)

        def put(key, label='style'):
            def f(v):
                def g_(cc):
                    if v is None or v == '':
                        cc.style.pop(key, None)
                    else:
                        cc.style[key] = v
                ed.update_components(ids, g_, label, follow=False)
            return f
        sec.form.addRow('Color', self.f_color(lambda: getstyle().get('color'), put('color', 'color')))
        if has_fill:
            sec.form.addRow('Fill', self.f_color(lambda: getstyle().get('fill'), put('fill', 'fill'),
                                                 allow_true=True,
                                                 tip='Fill color for closed shapes; "True" = line color'))
        sec.form.addRow('Line width', self.f_float(lambda: getstyle().get('lw'), put('lw', 'line width'),
                                                   step=0.25, lo=0, hi=20, special='default'))
        sec.form.addRow('Line style', self.f_combo(LS_CHOICES, lambda: getstyle().get('ls'),
                                                   put('ls', 'line style')))
        sec.form.addRow('Z-order', self.f_int(lambda: getstyle().get('zorder'), put('zorder', 'z-order'),
                                              lo=-101, hi=100, special='default',
                                              tip='Higher numbers are drawn on top'))
        if has_fill:
            def grad_get(i):
                return lambda: (getstyle().get('gradient') or [None, None, True])[i]

            def grad_put(i):
                def f(v):
                    def g_(cc):
                        gr = list(cc.style.get('gradient') or [None, None, True])
                        gr[i] = v
                        if gr[0] and gr[1]:
                            cc.style['gradient'] = gr
                        elif not gr[0] and not gr[1]:
                            cc.style.pop('gradient', None)
                        else:
                            cc.style['gradient'] = gr
                    ed.update_components(ids, g_, 'gradient', follow=False)
                return f
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(self.f_color(grad_get(0), grad_put(0)))
            h.addWidget(self.f_color(grad_get(1), grad_put(1)))
            sec.form.addRow('Gradient', row)
            sec.form.addRow('', self.f_bool(grad_get(2), grad_put(2), 'vertical gradient',
                                            tip='gradient_fill() is shown in SVG export only'))

    # ---------------------------------------------------------------- wire
    def _build_wire(self, w) -> None:
        ed = self.editor
        wid = w.id
        W = lambda: ed.doc.wire(wid)
        hdr = QLabel('<b style="font-size:13px">Wire</b> &nbsp;<span style="color:gray">'
                     'elm.Line / elm.Wire</span><br><span style="color:#555">Drag a segment to move it '
                     'sideways, drag a corner handle to move it. Shift+drag moves the whole wire.</span>')
        hdr.setWordWrap(True)
        self.lay.addWidget(hdr)
        sec = Section('Wire')
        self.lay.addWidget(sec)

        def put(attr, label):
            return lambda v: ed.update_wires([wid], lambda ww: setattr(ww, attr, v), label)
        sec.form.addRow('Color', self.f_color(lambda: W().color, put('color', 'wire color')))
        sec.form.addRow('Line width', self.f_float(lambda: W().lw, put('lw', 'wire width'), step=0.25,
                                                   lo=0, hi=20, special='default'))
        sec.form.addRow('Line style', self.f_combo(LS_CHOICES, lambda: W().ls, put('ls', 'wire style')))
        sec.form.addRow('Arrow', self.f_combo([(a or 'none', a or None) for a in ARROWS],
                                              lambda: W().arrow, put('arrow', 'wire arrow'),
                                              tip='Arrowheads at the wire ends'))
        pts = QLabel()
        pts.setWordWrap(True)
        self._reg(lambda: pts.setText('<span style="color:gray">' + ' → '.join(
            f'({p[0]:g}, {p[1]:g})' for p in W().points) + '</span>'))
        sec.form.addRow('Points', pts)

    # ---------------------------------------------------------------- junction dot
    def _build_junction(self, jid: str, removed: bool) -> None:
        ed = self.editor
        p = junction_point(jid) or (0, 0)
        if removed:
            text = ("This junction's dot was removed: it is not drawn, exported or put in the "
                    'Python code. Double-click the dashed ring or press the button to bring it back.')
        else:
            text = ('Added automatically where 3 or more connections meet. Press Del or '
                    'double-click it to remove it; it stays removed until you restore it.')
        hdr = QLabel(f'<b style="font-size:13px">Junction dot</b> &nbsp;<span style="color:gray">'
                     f'elm.Dot at ({p[0]:g}, {p[1]:g})</span><br><span style="color:#555">{text}</span>')
        hdr.setWordWrap(True)
        self.lay.addWidget(hdr)
        btn = QPushButton('Restore dot' if removed else 'Remove dot')
        btn.clicked.connect(lambda: ed.restore_dots([jid]) if removed else ed.remove_dots([jid]))
        self.lay.addWidget(btn)

    # ---------------------------------------------------------------- multi
    def _build_multi(self) -> None:
        ed = self.editor
        ids = list(ed.selection)
        comps = [i for i in ids if ed.doc.component(i)]
        wires = [i for i in ids if ed.doc.wire(i)]
        hdr = QLabel(f'<b>{len(comps)} parts, {len(wires)} wires selected</b>')
        self.lay.addWidget(hdr)
        sec = Section('Common style')
        self.lay.addWidget(sec)

        def put(key, label):
            def f(v):
                def gc(cc):
                    if v is None:
                        cc.style.pop(key, None)
                    else:
                        cc.style[key] = v
                def gw(ww):
                    setattr(ww, key, v)
                if comps:
                    ed.update_components(comps, gc, label, follow=False)
                if wires:
                    ed.update_wires(wires, gw, label)
            return f
        def current(key):
            def f():
                c0 = ed.doc.component(comps[0]) if comps else None
                if c0 is not None:
                    return c0.style.get(key)
                w0 = ed.doc.wire(wires[0]) if wires else None
                return getattr(w0, key, None) if w0 is not None else None
            return f
        sec.form.addRow('Color', self.f_color(current('color'), put('color', 'color')))
        sec.form.addRow('Line width', self.f_float(current('lw'), put('lw', 'line width'), step=0.25,
                                                   lo=0, hi=20, special='default'))
        sec.form.addRow('Line style', self.f_combo(LS_CHOICES, current('ls'), put('ls', 'line style')))
        sec = Section('Arrange')
        self.lay.addWidget(sec)
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        for text, kind in (('Rotate', 'rot'), ('Mirror', 'mirror'), ('Flip', 'flip')):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _=False, k=kind: ed.transform(k))
            h.addWidget(btn)
        sec.form.addRow(row)
        if comps:
            sec = Section('Annotate selection')
            self.lay.addWidget(sec)
            for text, key in (('Encircle', 'elm.Encircle'), ('Encircle box', 'elm.EncircleBox'),
                              ('Loop current (4 parts)', 'elm.LoopCurrent')):
                btn = QPushButton(text)
                btn.clicked.connect(lambda _=False, k=key: ed.attach(k, comps))
                if key == 'elm.LoopCurrent':
                    btn.setEnabled(len(comps) == 4)
                sec.form.addRow(btn)


# ---------------------------------------------------------------------------
# Code view
# ---------------------------------------------------------------------------

class PythonHighlighter(QSyntaxHighlighter):
    def __init__(self, doc):
        super().__init__(doc)
        def fmt(color, bold=False, italic=False):
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            if bold:
                f.setFontWeight(QFont.Bold)
            f.setFontItalic(italic)
            return f
        self.rules = [
            (re.compile(r'\b(import|from|as|with|def|return|for|in|if|else|True|False|None|pass)\b'),
             fmt('#0033b3', bold=True)),
            (re.compile(r'\b\d+(\.\d+)?\b'), fmt('#1750eb')),
            (re.compile(r'\.\w+(?=\()'), fmt('#00627a')),
            (re.compile(r"r?'[^'\\]*(\\.[^'\\]*)*'|\"[^\"]*\""), fmt('#067d17')),
            (re.compile(r'#.*$'), fmt('#8c8c8c', italic=True)),
        ]

    def highlightBlock(self, text: str) -> None:
        for rx, f in self.rules:
            for m in rx.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), f)


class CodeView(QWidget):
    def __init__(self, editor: Editor, parent=None):
        super().__init__(parent)
        self.editor = editor
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        bar = QHBoxLayout()
        info = QLabel('Python code that draws this schematic with schemdraw (updates live):')
        info.setStyleSheet('color: gray')
        bar.addWidget(info)
        bar.addStretch(1)
        self.copy_btn = QPushButton('Copy')
        self.save_btn = QPushButton('Save .py…')
        bar.addWidget(self.copy_btn)
        bar.addWidget(self.save_btn)
        lay.addLayout(bar)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        f = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        f.setPointSize(10)
        self.text.setFont(f)
        self.hl = PythonHighlighter(self.text.document())
        lay.addWidget(self.text)
        self._timer = _debounced(self.regenerate, 300, self)
        editor.changed.connect(self._schedule)
        self.copy_btn.clicked.connect(self._copy)
        self.save_btn.clicked.connect(self._save)
        self.regenerate()

    def _schedule(self) -> None:
        if self.isVisible():
            self._timer.start()

    def showEvent(self, ev) -> None:
        self.regenerate()
        super().showEvent(ev)

    def regenerate(self) -> None:
        try:
            code = generate_code(self.editor.doc)
        except Exception as ex:
            code = f'# could not generate code: {type(ex).__name__}: {ex}\n'
        if code != self.text.toPlainText():
            v = self.text.verticalScrollBar().value()
            self.text.setPlainText(code)
            self.text.verticalScrollBar().setValue(v)

    def _copy(self) -> None:
        QApplication.clipboard().setText(generate_code(self.editor.doc))
        self.editor.message.emit('Python code copied to the clipboard')

    def _save(self) -> None:
        win = self.window()
        if hasattr(win, 'export_python'):
            win.export_python()
