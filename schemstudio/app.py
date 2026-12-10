''' SchemStudio main window. '''
from __future__ import annotations

import json
import os
import sys
import webbrowser
from typing import Optional

from PySide6.QtCore import QByteArray, QFileSystemWatcher, QMimeData, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import (QAction, QActionGroup, QColor, QIcon, QImage, QKeySequence, QPainter,
                           QPalette, QPixmap)
from PySide6.QtWidgets import (QApplication, QDockWidget, QFileDialog, QInputDialog, QLabel,
                               QMainWindow, QMenu, QMessageBox, QToolBar, QToolButton)

from . import __version__, build, catalog
from .canvas import PICK, PLACE, SELECT, TWOPT, WIRE, SchematicView
from .dialogs import ConnectionsDialog, ExportDialog, HelpDialog
from .editor import Editor
from .model import DEFAULT_GRID, FILE_SUFFIX, GRID_PRESETS, THEMES
from .panels import CodeView, GridCombo, Inspector, Palette
from .render import thumbnail

EXAMPLES_DIR = os.path.join(os.path.dirname(__file__), 'examples')
CLIP_MIME = 'application/x-schemstudio'
FILE_FILTER = f'SchemStudio schematic (*{FILE_SUFFIX});;All files (*)'

# single-key shortcuts that place parts (active while the canvas has focus)
QUICK_PARTS = [
    ('R', 'elm.Resistor', 'Resistor'),
    ('C', 'elm.Capacitor', 'Capacitor'),
    ('L', 'elm.Inductor2', 'Inductor'),
    ('D', 'elm.Diode', 'Diode'),
    ('V', 'elm.SourceV', 'Voltage source'),
    ('I', 'elm.SourceI', 'Current source'),
    ('G', 'elm.Ground', 'Ground'),
    ('O', 'elm.Opamp', 'Opamp'),
    ('Q', 'elm.BjtNpn', 'NPN transistor'),
    ('M', 'elm.NMos', 'NMOS transistor'),
    ('T', 'elm.Label', 'Text label'),
    ('.', 'elm.Dot', 'Dot'),
]


def app_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(30, 110, 200))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(2, 2, 60, 60, 12, 12)
    p.setBrush(QColor('white'))
    p.drawRoundedRect(7, 14, 50, 36, 6, 6)
    try:
        th = thumbnail('elm.Resistor', (46, 30))
        p.drawPixmap(9, 17, th)
    except Exception:
        pass
    p.end()
    return QIcon(pm)


class MainWindow(QMainWindow):
    def __init__(self, path: Optional[str] = None):
        super().__init__()
        self.settings = QSettings()
        self.editor = Editor(default_grid=self._float_setting('grid/default', DEFAULT_GRID))
        self.view = SchematicView(self.editor)
        self._conn_dialog: Optional[ConnectionsDialog] = None
        self.setCentralWidget(self.view)
        self.setWindowIcon(app_icon())
        self.resize(1400, 900)

        # docks
        self.palette = Palette()
        self.palette_dock = self._dock('Parts', self.palette, Qt.LeftDockWidgetArea, 'palette')
        self.inspector = Inspector(self.editor)
        self.inspector_dock = self._dock('Properties', self.inspector, Qt.RightDockWidgetArea, 'inspector')
        self.code = CodeView(self.editor)
        self.code_dock = self._dock('Python code', self.code, Qt.BottomDockWidgetArea, 'code')
        self.resizeDocks([self.palette_dock, self.inspector_dock], [250, 330], Qt.Horizontal)
        self.resizeDocks([self.code_dock], [190], Qt.Vertical)

        # status bar
        self.hint_label = QLabel()
        self.coord_label = QLabel()
        self.zoom_label = QLabel()
        self.coord_label.setMinimumWidth(150)

        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self._build_statusbar()
        self._restore_view_prefs()

        # signals
        ed = self.editor
        ed.message.connect(lambda m: self.statusBar().showMessage(m, 6000))
        ed.gridChanged.connect(self._grid_changed)
        ed.stateChanged.connect(self._update_state)
        ed.selectionChanged.connect(self._update_state)
        self.view.hint.connect(self.hint_label.setText)
        self.view.cursorMoved.connect(lambda x, y: self.coord_label.setText(f'x = {x:g}   y = {y:g}'))
        self.view.zoomChanged.connect(lambda z: self.zoom_label.setText(f'{z / 40 * 100:.0f} %'))
        self.view.modeChanged.connect(self._mode_changed)
        self.view.editRequested.connect(self._edit_requested)
        self.palette.elementChosen.connect(self._element_chosen)

        # notice when another program changes the open file
        self._disk_timer = QTimer(self)
        self._disk_timer.setSingleShot(True)
        self._disk_timer.setInterval(300)          # writers may save in several steps
        self._disk_timer.timeout.connect(self._check_disk)
        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(lambda _path: self._disk_timer.start())
        ed.stateChanged.connect(self._watch_file)

        geo = self.settings.value('window/geometry')
        if geo is not None:
            self.restoreGeometry(geo)
        state = self.settings.value('window/state')
        if state is not None:
            self.restoreState(state)
        self.view.set_mode(SELECT)
        self._update_state()
        if path:
            self.open_file(path)
        QTimer.singleShot(0, self.view.fit_all)
        self.view.setFocus()

    # ------------------------------------------------------------------ setup
    def _float_setting(self, key: str, default: float) -> float:
        try:
            v = float(self.settings.value(key, default))
        except (TypeError, ValueError):
            return default
        return v if v > 0 else default

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        sb.addWidget(self.hint_label, 1)
        sb.addPermanentWidget(QLabel('Grid'))
        self.grid_box = GridCombo(self.editor)
        self.grid_box.lineEdit().returnPressed.connect(self.view.setFocus)
        self.grid_box.activated.connect(lambda _i: self.view.setFocus())
        sb.addPermanentWidget(self.grid_box)
        snap = QToolButton()
        snap.setDefaultAction(self.a_snap)
        snap.setAutoRaise(True)
        sb.addPermanentWidget(snap)
        sb.addPermanentWidget(self.coord_label)
        sb.addPermanentWidget(self.zoom_label)

    def _restore_view_prefs(self) -> None:
        ''' View toggles are remembered between sessions '''
        for key, action in self._view_prefs():
            v = self.settings.value(key)
            if v is not None:
                action.setChecked(str(v).lower() in ('true', '1'))
        self.view.show_grid = self.a_grid.isChecked()
        self.view.snap_on = self.a_snap.isChecked()
        self.view.show_pins = self.a_pins.isChecked()
        self.view.show_problems = self.a_problems.isChecked()
        self.view.highlight_nets = self.a_nets.isChecked()
        self.view.resetCachedContent()

    def _view_prefs(self) -> list:
        return [('view/grid', self.a_grid), ('view/snap', self.a_snap), ('view/pins', self.a_pins),
                ('view/problems', self.a_problems), ('view/nets', self.a_nets)]

    def _save_view_pref(self, action: QAction) -> None:
        for key, a in self._view_prefs():
            if a is action:
                self.settings.setValue(key, 'true' if a.isChecked() else 'false')

    def _dock(self, title, widget, area, name) -> QDockWidget:
        d = QDockWidget(title, self)
        d.setObjectName(name)
        d.setWidget(widget)
        d.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetClosable |
                      QDockWidget.DockWidgetFloatable)
        self.addDockWidget(area, d)
        return d

    def _act(self, text, slot, shortcut=None, tip=None, checkable=False, canvas_only=False) -> QAction:
        a = QAction(text, self)
        if shortcut:
            if isinstance(shortcut, (list, tuple)):
                a.setShortcuts([QKeySequence(s) for s in shortcut])
            else:
                a.setShortcut(QKeySequence(shortcut))
        if tip:
            a.setStatusTip(tip)
            a.setToolTip(f'{text.replace("&", "")}  ({a.shortcut().toString()})' if shortcut else tip)
        a.setCheckable(checkable)
        a.triggered.connect(slot)
        if canvas_only:
            a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
            self.view.addAction(a)
        return a

    def _build_actions(self) -> None:
        ed = self.editor
        A = self._act
        self.a_new = A('&New', self.new_file, QKeySequence.New)
        self.a_open = A('&Open…', self.open_dialog, QKeySequence.Open)
        self.a_save = A('&Save', self.save, QKeySequence.Save)
        self.a_saveas = A('Save &As…', self.save_as, 'Ctrl+Shift+S')
        self.a_export = A('&Export Image…', self.export_image, 'Ctrl+Shift+E',
                          tip='Export PNG, SVG, PDF, EPS, JPG or TIFF')
        self.a_export_py = A('Export &Python Script…', self.export_python, 'Ctrl+Shift+P')
        self.a_copy_img = A('Copy Image to Clipboard', self.copy_image, 'Ctrl+Shift+C',
                            tip='Copy the drawing as an image (paste into Word, PowerPoint...)')
        self.a_quit = A('&Quit', self.close, QKeySequence.Quit)

        self.a_undo = A('&Undo', ed.undo, QKeySequence.Undo)
        self.a_redo = A('&Redo', ed.redo, ['Ctrl+Y', 'Ctrl+Shift+Z'])
        self.a_cut = A('Cu&t', self.cut, QKeySequence.Cut)
        self.a_copy = A('&Copy', self.copy, QKeySequence.Copy)
        self.a_paste = A('&Paste', self.paste, QKeySequence.Paste)
        self.a_dup = A('&Duplicate', self.duplicate, 'Ctrl+D')
        self.a_delete = A('De&lete', lambda: ed.delete(), QKeySequence.Delete, canvas_only=True)
        self.a_selall = A('Select &All', ed.select_all, QKeySequence.SelectAll, canvas_only=True)
        self.a_rot = A('&Rotate 90° CCW', lambda: self.transform('rot'), 'Ctrl+R', tip='Rotate')
        self.a_rotcw = A('Rotate 90° CW', lambda: self.transform('rotcw'), 'Ctrl+Shift+R')
        self.a_mirror = A('&Mirror (left-right)', lambda: self.transform('mirror'), 'Ctrl+E', tip='Mirror')
        self.a_flip = A('&Flip (up-down)', lambda: self.transform('flip'), 'Ctrl+F', tip='Flip')
        self.a_front = A('Bring to Front', lambda: ed.reorder(ed.selection, True), 'Ctrl+]')
        self.a_back = A('Send to Back', lambda: ed.reorder(ed.selection, False), 'Ctrl+[')

        self.a_select = A('&Select', lambda: self.view.set_mode(SELECT), None,
                          tip='Select / move tool', checkable=True)
        self.a_wire = A('&Wire', lambda: self._start_wire(), ['W', 'F3'], tip='Draw wires',
                        checkable=True, canvas_only=True)
        self.a_search = A('Find Part…', self._focus_search, 'F2', tip='Search the parts palette')
        self.quick = []
        for key, elm_key, name in QUICK_PARTS:
            a = A(name, lambda _=False, k=elm_key: self._element_chosen(k), key,
                  tip=f'Place {name}', canvas_only=True)
            try:
                a.setIcon(QIcon(thumbnail(elm_key, (40, 26))))
            except Exception:
                pass
            self.quick.append(a)

        self.a_zin = A('Zoom &In', lambda: self.view.zoom_by(1.25, False), ['Ctrl+=', 'Ctrl++'])
        self.a_zout = A('Zoom &Out', lambda: self.view.zoom_by(0.8, False), ['Ctrl+-'])
        A('Zoom In', lambda: self.view.zoom_by(1.25, False), ['+', '='], canvas_only=True)
        A('Zoom Out', lambda: self.view.zoom_by(0.8, False), '-', canvas_only=True)
        self.a_fit = A('Zoom to &Fit', self.view.fit_all, ['F', 'Home'], canvas_only=True)
        self.a_grid = A('Show &Grid', self._toggle_grid, 'Ctrl+G', checkable=True)
        self.a_grid.setChecked(True)
        self.a_snap = A('&Snap to Grid', self._toggle_snap, 'Ctrl+Shift+G', checkable=True,
                        tip='Snap to the grid (pins still snap onto pins)')
        self.a_snap.setIconText('Snap')
        self.a_snap.setChecked(True)
        self.a_pins = A('Show Unconnected &Pins', self._toggle_pins, None, checkable=True,
                        tip='Red squares on free pins of the part under the cursor, and of all parts '
                            'while placing or drawing wires')
        self.a_pins.setChecked(True)
        self.a_problems = A('&Mark Connection Problems', self._toggle_problems, None, checkable=True,
                            tip='Always mark loose wire ends, near misses and unconnected parts')
        self.a_problems.setChecked(True)
        self.a_nets = A('&Highlight Net of Selected Wire', self._toggle_nets, None, checkable=True,
                        tip='Selecting a wire highlights every wire and pin connected to it')
        self.a_nets.setChecked(True)
        self.a_grid_finer = A('&Finer Grid', lambda: self._step_grid(-1), '[', canvas_only=True,
                              tip='Next smaller grid')
        self.a_grid_coarser = A('&Coarser Grid', lambda: self._step_grid(1), ']', canvas_only=True,
                                tip='Next larger grid')
        self.a_grid_custom = A('C&ustom…', self._custom_grid, None, tip='Type any grid size')
        self.a_check = A('&Check Connections…', self._check_connections, None,
                         tip='List loose wire ends, near misses and unconnected parts')
        self.a_anchors = A('Show &Anchor Names (selection)', self._toggle_anchors, 'Ctrl+Shift+A',
                           checkable=True, tip='Show schemdraw anchor names of the selected parts')
        self.a_settings = A('Drawing &Settings', self._show_settings, None,
                            tip='Theme, fonts, line width, symbol style...')
        self.a_help = A('&Quick Guide && Shortcuts', lambda: HelpDialog(self).exec(), 'F1')
        self.a_docs = A('schemdraw &Documentation', lambda: webbrowser.open(
            'https://schemdraw.readthedocs.io/en/stable/'))
        self.a_about = A('&About', self._about)

        self.mode_group = QActionGroup(self)
        for a in (self.a_select, self.a_wire):
            self.mode_group.addAction(a)
        self.a_select.setChecked(True)

    def _build_menus(self) -> None:
        mb = self.menuBar()
        m = mb.addMenu('&File')
        m.addActions([self.a_new, self.a_open])
        self.recent_menu = m.addMenu('Open &Recent')
        self.examples_menu = m.addMenu('Open E&xample')
        m.addSeparator()
        m.addActions([self.a_save, self.a_saveas])
        m.addSeparator()
        m.addActions([self.a_export, self.a_copy_img, self.a_export_py])
        m.addSeparator()
        m.addAction(self.a_quit)
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        self._fill_examples()

        m = mb.addMenu('&Edit')
        m.addActions([self.a_undo, self.a_redo])
        m.addSeparator()
        m.addActions([self.a_cut, self.a_copy, self.a_paste, self.a_dup, self.a_delete])
        m.addSeparator()
        m.addActions([self.a_selall])
        m.addSeparator()
        m.addActions([self.a_rot, self.a_rotcw, self.a_mirror, self.a_flip])
        m.addSeparator()
        m.addActions([self.a_front, self.a_back])

        m = mb.addMenu('&Place')
        m.addActions([self.a_select, self.a_wire, self.a_search])
        m.addSeparator()
        m.addActions(self.quick)
        m.addSeparator()
        m.addMenu(self._annotate_menu(m))

        m = mb.addMenu('&View')
        m.addActions([self.a_zin, self.a_zout, self.a_fit])
        m.addSeparator()
        m.addActions([self.a_grid, self.a_snap, self.a_pins, self.a_problems, self.a_nets,
                      self.a_anchors])
        gm = m.addMenu('Grid Si&ze')
        self.grid_group = QActionGroup(self)
        for g in GRID_PRESETS:
            a = QAction(f'{g:g}', self, checkable=True)
            a.setData(g)
            a.triggered.connect(lambda _=False, v=g: self._set_grid(v))
            self.grid_group.addAction(a)
            gm.addAction(a)
        gm.addSeparator()
        gm.addActions([self.a_grid_finer, self.a_grid_coarser, self.a_grid_custom])
        gm.aboutToShow.connect(lambda: [a.setChecked(abs(a.data() - self.editor.doc.grid) < 1e-9)
                                        for a in self.grid_group.actions()])
        m.addSeparator()
        for d in (self.palette_dock, self.inspector_dock, self.code_dock):
            m.addAction(d.toggleViewAction())

        m = mb.addMenu('&Drawing')
        m.addAction(self.a_settings)
        tm = m.addMenu('&Theme')
        for name in THEMES:
            a = QAction(name, self)
            a.triggered.connect(lambda _=False, n=name: self._set_theme(n))
            tm.addAction(a)
        sm = m.addMenu('&Symbol Style')
        for text, val in (('default', 'default'), ('IEEE / US', 'IEEE'), ('IEC / European', 'IEC')):
            a = QAction(text, self)
            a.triggered.connect(lambda _=False, v=val: self.editor.update_settings(
                lambda s: setattr(s, 'style', v), 'symbol style'))
            sm.addAction(a)
        m.addSeparator()
        m.addAction(self.a_check)

        m = mb.addMenu('&Help')
        m.addActions([self.a_help, self.a_docs, self.a_about])

    def _annotate_menu(self, parent) -> QMenu:
        am = QMenu('Annotate Selection', parent)
        for key, text in (('elm.CurrentLabel', 'Current arrow (CurrentLabel)'),
                          ('elm.CurrentLabelInline', 'Inline current arrow (CurrentLabelInline)'),
                          ('elm.VoltageLabelArc', 'Voltage arc (VoltageLabelArc)'),
                          ('elm.ZLabel', 'Impedance arrow (ZLabel)'),
                          ('elm.Encircle', 'Encircle'),
                          ('elm.EncircleBox', 'Encircle box'),
                          ('elm.LoopCurrent', 'Loop current (4 parts)')):
            a = QAction(text, am)
            a.triggered.connect(lambda _=False, k=key: self._element_chosen(k))
            am.addAction(a)
        return am

    def _build_toolbar(self) -> None:
        tb = QToolBar('Main')
        tb.setObjectName('maintoolbar')
        tb.setIconSize(QSize(34, 22))
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)
        for a in (self.a_new, self.a_open, self.a_save):
            tb.addAction(a)
        tb.addSeparator()
        tb.addActions([self.a_undo, self.a_redo])
        tb.addSeparator()
        tb.addActions([self.a_select, self.a_wire])
        tb.addSeparator()
        tb2 = QToolBar('Parts')
        tb2.setObjectName('partstoolbar')
        tb2.setIconSize(QSize(34, 22))
        tb2.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.addToolBar(tb2)
        for a in self.quick:
            tb2.addAction(a)
        tb3 = QToolBar('Arrange')
        tb3.setObjectName('arrangetoolbar')
        self.addToolBar(tb3)
        tb3.addActions([self.a_rot, self.a_mirror, self.a_flip])
        tb3.addSeparator()
        tb3.addActions([self.a_fit, self.a_export])

    # ------------------------------------------------------------------ state
    def _update_state(self) -> None:
        ed = self.editor
        name = os.path.basename(ed.path) if ed.path else 'untitled'
        self.setWindowTitle(f'{name}{" •" if ed.dirty else ""} - SchemStudio')
        self.a_undo.setEnabled(ed.history.can_undo())
        self.a_redo.setEnabled(ed.history.can_redo())
        self.a_undo.setText(f'&Undo {ed.history.undo_label()}'.strip())
        self.a_redo.setText(f'&Redo {ed.history.redo_label()}'.strip())
        has = bool(ed.selection)
        for a in (self.a_cut, self.a_copy, self.a_dup, self.a_front, self.a_back):
            a.setEnabled(has)

    def _mode_changed(self, mode: str) -> None:
        if mode == WIRE:
            self.a_wire.setChecked(True)
        elif mode == SELECT:
            self.a_select.setChecked(True)
        else:
            self.a_select.setChecked(False)
            self.a_wire.setChecked(False)

    # ------------------------------------------------------------------ tools
    def _start_wire(self) -> None:
        self.view.set_mode(WIRE)
        self.view.setFocus()

    def _element_chosen(self, key: str) -> None:
        self.view.start_element(key)
        self.view.setFocus()
        spec = catalog.get(key)
        self.statusBar().showMessage(f'{spec.code_ctor}: {spec.doc}', 5000)

    def _focus_search(self) -> None:
        self.palette_dock.show()
        self.palette.search.setFocus()
        self.palette.search.selectAll()

    def transform(self, kind: str) -> None:
        if self.view.modify_template(kind):
            return
        self.editor.transform(kind)

    def _edit_requested(self, iid: str) -> None:
        self.inspector_dock.show()
        self.inspector_dock.raise_()
        self.inspector.update_view(immediate=True)
        self.inspector.focus_label()

    def _show_settings(self) -> None:
        self.view.set_mode(SELECT)
        self.editor.set_selection([])
        self.inspector_dock.show()
        self.inspector_dock.raise_()

    def _set_theme(self, name: str) -> None:
        def f(s):
            s.theme = name
            s.color, bg = THEMES[name]
            s.bgcolor = None if name == 'default' else bg
        self.editor.update_settings(f, 'theme')

    def _set_grid(self, g: float) -> None:
        self.editor.set_grid(g)

    def _grid_changed(self, g: float) -> None:
        self.settings.setValue('grid/default', g)      # new drawings start with this grid
        self.statusBar().showMessage(f'Grid {g:g}', 3000)

    def _step_grid(self, direction: int) -> None:
        ''' [ / ]: next smaller / larger preset '''
        g = self.editor.doc.grid
        ladder = sorted(GRID_PRESETS)
        if direction < 0:
            cand = [p for p in ladder if p < g - 1e-9]
            new = cand[-1] if cand else None
        else:
            cand = [p for p in ladder if p > g + 1e-9]
            new = cand[0] if cand else None
        if new is None:
            self.statusBar().showMessage(
                f'Grid {g:g} is the {"finest" if direction < 0 else "coarsest"} preset; '
                'type another value in the Grid box', 4000)
            return
        self.editor.set_grid(new)

    def _custom_grid(self) -> None:
        g, ok = QInputDialog.getDouble(self, 'Grid size', 'Snap grid (drawing units):',
                                       self.editor.doc.grid, 0.001, 100.0, 4)
        if ok:
            self.editor.set_grid(g)

    def _check_connections(self) -> None:
        if self._conn_dialog is None:
            self._conn_dialog = ConnectionsDialog(self.editor, self.view, self)
        self._conn_dialog.refresh()
        self._conn_dialog.show()
        self._conn_dialog.raise_()
        self._conn_dialog.activateWindow()

    def _toggle_grid(self, on: bool) -> None:
        self.view.show_grid = on
        self._save_view_pref(self.a_grid)
        self.view.resetCachedContent()
        self.view.viewport().update()

    def _toggle_snap(self, on: bool) -> None:
        self.view.snap_on = on
        self._save_view_pref(self.a_snap)
        self.statusBar().showMessage('Snap to grid on' if on else 'Snap to grid off', 2500)

    def _toggle_pins(self, on: bool) -> None:
        self.view.show_pins = on
        self._save_view_pref(self.a_pins)
        self.view.viewport().update()

    def _toggle_problems(self, on: bool) -> None:
        self.view.show_problems = on
        self._save_view_pref(self.a_problems)
        self.view.viewport().update()

    def _toggle_nets(self, on: bool) -> None:
        self.view.highlight_nets = on
        self._save_view_pref(self.a_nets)
        self.view._apply_selection()

    def _toggle_anchors(self, on: bool) -> None:
        self.view.show_anchor_names = on
        self.view.viewport().update()

    def context_actions(self, has_selection: bool) -> list:
        if not has_selection:
            return [self.a_paste, None, self.a_wire, self.a_selall, self.a_fit, None, self.a_settings]
        ed = self.editor
        dots = [s for s in ed.selection if s.startswith('j:')]
        if dots and len(dots) == len(ed.selection):
            removed = [j for j in dots if ed.is_removed_dot(j)]
            shown = [j for j in dots if j not in removed]
            acts = []
            if shown:
                a = QAction('Remove Junction Dot', self)
                a.triggered.connect(lambda: ed.remove_dots(shown))
                acts.append(a)
            if removed:
                a = QAction('Restore Junction Dot', self)
                a.triggered.connect(lambda: ed.restore_dots(removed))
                acts.append(a)
            return acts
        return [self.a_cut, self.a_copy, self.a_paste, self.a_dup, self.a_delete, None,
                self.a_rot, self.a_rotcw, self.a_mirror, self.a_flip, None,
                self.a_front, self.a_back, None, self._annotate_menu(self)]

    # ------------------------------------------------------------------ files
    def _maybe_save(self) -> bool:
        if not self.editor.dirty or not (self.editor.doc.components or self.editor.doc.wires):
            return True
        r = QMessageBox.question(self, 'Unsaved changes', 'Save changes to the schematic?',
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    def new_file(self) -> None:
        if self._maybe_save():
            self.view.set_mode(SELECT)
            self.editor.new()
            self.view.fit_all()

    def open_dialog(self) -> None:
        if not self._maybe_save():
            return
        start = self.settings.value('file/dir', os.path.expanduser('~'))
        path, _ = QFileDialog.getOpenFileName(self, 'Open schematic', start, FILE_FILTER)
        if path:
            self.open_file(path)

    def open_file(self, path: str) -> None:
        try:
            self.view.set_mode(SELECT)
            self.editor.open(path)
        except Exception as ex:
            QMessageBox.critical(self, 'Open failed', f'{path}\n\n{type(ex).__name__}: {ex}')
            return
        self._add_recent(path)
        self.settings.setValue('file/dir', os.path.dirname(os.path.abspath(path)))
        self.view.fit_all()

    def save(self) -> bool:
        if not self.editor.path:
            return self.save_as()
        try:
            report = self.editor.save()
        except Exception as ex:
            QMessageBox.critical(self, 'Save failed', f'{type(ex).__name__}: {ex}')
            return False
        self._report_save(self.editor.path, report)
        return True

    def _report_save(self, path: str, report) -> None:
        msg = f'Saved {path}'
        if report.figure:
            msg += f'  ·  updated {os.path.basename(report.figure)}'
        if report.unlinked:
            msg += (f'  ·  this copy is not linked to {os.path.basename(report.unlinked)} '
                    '(the original drawing still is)')
        self.statusBar().showMessage(msg, 8000)
        if report.error:
            QMessageBox.warning(self, 'Linked figure not updated',
                                'The drawing was saved, but its linked figure could not be '
                                f'exported:\n\n{report.error}\n\n'
                                'File → Export Image… lets you pick another file or turn the link off.')

    def save_as(self) -> bool:
        start = self.editor.path or os.path.join(self.settings.value('file/dir', os.path.expanduser('~')),
                                                 'schematic' + FILE_SUFFIX)
        path, _ = QFileDialog.getSaveFileName(self, 'Save schematic', start, FILE_FILTER)
        if not path:
            return False
        if not os.path.splitext(path)[1]:
            path += FILE_SUFFIX
        try:
            report = self.editor.save(path)
        except Exception as ex:
            QMessageBox.critical(self, 'Save failed', f'{type(ex).__name__}: {ex}')
            return False
        self._add_recent(path)
        self.settings.setValue('file/dir', os.path.dirname(os.path.abspath(path)))
        self._report_save(path, report)
        return True

    # ------------------------------------------------------------------ changes made elsewhere
    def _watch_file(self) -> None:
        ''' Watch the open file (and only that one) '''
        path = self.editor.path
        want = [os.path.abspath(path)] if path and os.path.exists(path) else []
        have = self._watcher.files()
        if sorted(have) != want:
            if have:
                self._watcher.removePaths(have)
            if want:
                self._watcher.addPaths(want)

    def _check_disk(self) -> None:
        ''' The open file changed on disk: reload it, or ask first if there are unsaved edits '''
        path = self.editor.path
        if not path:
            return
        self._watch_file()                 # a file that was replaced has to be watched again
        name = os.path.basename(path)
        try:
            with open(path, encoding='utf-8') as f:
                text = f.read()
        except OSError:
            self.statusBar().showMessage(f'{name} was moved or deleted by another program; '
                                         'saving writes it again', 10000)
            return
        if text == self.editor.disk_text:
            return                         # our own save, or nothing really changed
        if self.editor.dirty and not self._ask_reload(name):
            self.editor.disk_text = text   # keep my version; ask again only after the next change
            return
        if self._reload(path):
            self.statusBar().showMessage(f'Reloaded {name}: it was changed by another program', 8000)

    def _ask_reload(self, name: str) -> bool:
        box = QMessageBox(QMessageBox.Warning, 'File changed on disk',
                          f'{name} was changed by another program.\n\nReload it and lose the '
                          'unsaved changes made here, or keep your version (saving it will '
                          'overwrite the other changes)?', parent=self)
        reload_btn = box.addButton('Reload', QMessageBox.DestructiveRole)
        box.addButton('Keep my version', QMessageBox.RejectRole)
        box.exec()
        return box.clickedButton() is reload_btn

    def _reload(self, path: str) -> bool:
        ''' Open the file again at the same zoom and position '''
        center = self.view.mapToScene(self.view.viewport().rect().center())
        transform = self.view.transform()
        self.view.set_mode(SELECT)
        try:
            self.editor.open(path)
        except Exception as ex:
            self.statusBar().showMessage(f'Could not reload {os.path.basename(path)}: '
                                         f'{type(ex).__name__}: {ex}', 10000)
            return False
        self.view.setTransform(transform)
        self.view.centerOn(center)
        return True

    def _add_recent(self, path: str) -> None:
        path = os.path.abspath(path)
        rec = self.settings.value('file/recent', []) or []
        if isinstance(rec, str):
            rec = [rec]
        rec = [p for p in rec if p != path]
        self.settings.setValue('file/recent', ([path] + rec)[:10])

    def _fill_recent(self) -> None:
        self.recent_menu.clear()
        rec = self.settings.value('file/recent', []) or []
        if isinstance(rec, str):
            rec = [rec]
        rec = [p for p in rec if os.path.exists(p)]
        for p in rec:
            a = self.recent_menu.addAction(p)
            a.triggered.connect(lambda _=False, q=p: self._maybe_save() and self.open_file(q))
        if not rec:
            self.recent_menu.addAction('(none)').setEnabled(False)

    def _fill_examples(self) -> None:
        self.examples_menu.clear()
        if not os.path.isdir(EXAMPLES_DIR):
            return
        for fn in sorted(os.listdir(EXAMPLES_DIR)):
            if fn.endswith(FILE_SUFFIX):
                title = os.path.splitext(fn)[0].split('_', 1)[-1].replace('_', ' ')
                a = self.examples_menu.addAction(title)
                p = os.path.join(EXAMPLES_DIR, fn)
                a.triggered.connect(lambda _=False, q=p: self._open_example(q))

    def _open_example(self, path: str) -> None:
        if self._maybe_save():
            self.view.set_mode(SELECT)
            self.editor.open_example(path)
            self.view.fit_all()

    def export_image(self) -> None:
        if not (self.editor.doc.components or self.editor.doc.wires):
            QMessageBox.information(self, 'Export', 'The drawing is empty.')
            return
        ExportDialog(self.editor, self).exec()

    def export_python(self) -> None:
        base = os.path.splitext(self.editor.path)[0] if self.editor.path else os.path.join(
            self.settings.value('file/dir', os.path.expanduser('~')), 'schematic')
        path, _ = QFileDialog.getSaveFileName(self, 'Export Python script', base + '.py',
                                              'Python (*.py);;All files (*)')
        if not path:
            return
        img = os.path.splitext(os.path.basename(path))[0] + '.svg'
        try:
            code = build.generate_code(self.editor.doc, file=img)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(code)
        except Exception as ex:
            QMessageBox.critical(self, 'Export failed', f'{type(ex).__name__}: {ex}')
            return
        self.statusBar().showMessage(f'Wrote {path}', 5000)

    # ------------------------------------------------------------------ clipboard
    def copy(self) -> bool:
        data = self.editor.copy_data()
        if not data:
            return False
        mime = QMimeData()
        text = json.dumps(data)
        mime.setData(CLIP_MIME, QByteArray(text.encode()))
        mime.setText(text)
        QApplication.clipboard().setMimeData(mime)
        self.statusBar().showMessage('Copied', 2000)
        return True

    def cut(self) -> None:
        if self.copy():
            self.editor.delete()

    def paste(self) -> None:
        mime = QApplication.clipboard().mimeData()
        text = None
        if mime.hasFormat(CLIP_MIME):
            text = bytes(mime.data(CLIP_MIME)).decode()
        elif mime.hasText():
            text = mime.text()
        if not text:
            return
        try:
            data = json.loads(text)
        except Exception:
            return
        if not isinstance(data, dict) or 'schemstudio-clip' not in data:
            return
        d = self._paste_offset()
        self.view.set_mode(SELECT)
        self.editor.paste_data(data, d, -d)

    def _paste_offset(self) -> float:
        ''' Pasted copies are shifted by about one unit, in whole grid steps '''
        g = self.editor.doc.grid or 0.5
        return max(1, round(1.0 / g)) * g

    def duplicate(self) -> None:
        data = self.editor.copy_data()
        if data:
            d = self._paste_offset()
            self.editor.paste_data(data, d, -d)

    def copy_image(self) -> None:
        try:
            png = build.image_bytes(self.editor.doc, 'png', dpi=300)
            svg = build.image_bytes(self.editor.doc, 'svg')
        except Exception as ex:
            QMessageBox.critical(self, 'Copy failed', f'{type(ex).__name__}: {ex}')
            return
        if not png:
            return
        mime = QMimeData()
        img = QImage.fromData(png)
        mime.setImageData(img)
        mime.setData('image/png', QByteArray(png))
        if svg:
            mime.setData('image/svg+xml', QByteArray(svg))
        QApplication.clipboard().setMimeData(mime)
        self.statusBar().showMessage('Image copied (300 dpi PNG + SVG)', 4000)

    # ------------------------------------------------------------------ misc
    def _about(self) -> None:
        import schemdraw
        QMessageBox.about(self, 'About SchemStudio',
                          f'<b>SchemStudio {__version__}</b><br>'
                          f'Interactive schematic editor for schemdraw {schemdraw.__version__}.<br>'
                          f'{len(catalog.CATALOG)} elements available.<br><br>'
                          'Drawings are exported by schemdraw itself, and every schematic can be '
                          'exported as a schemdraw Python script.')

    def closeEvent(self, ev) -> None:
        if not self._maybe_save():
            ev.ignore()
            return
        self.settings.setValue('window/geometry', self.saveGeometry())
        self.settings.setValue('window/state', self.saveState())
        super().closeEvent(ev)


def use_light_mode(app: QApplication) -> None:
    ''' Always light, whatever the Windows setting: part icons and schematics are
        drawn black on white and are hard to see on a dark theme.
    '''
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)   # Qt >= 6.8
    except AttributeError:
        pass
    app.setStyle('Fusion')
    pal = QPalette()
    colors = {
        QPalette.Window: '#f0f0f0', QPalette.WindowText: '#000000',
        QPalette.Base: '#ffffff', QPalette.AlternateBase: '#f5f5f5',
        QPalette.ToolTipBase: '#ffffdc', QPalette.ToolTipText: '#000000',
        QPalette.Text: '#000000', QPalette.Button: '#f0f0f0', QPalette.ButtonText: '#000000',
        QPalette.BrightText: '#ff0000', QPalette.Link: '#0066cc',
        QPalette.Highlight: '#308cc6', QPalette.HighlightedText: '#ffffff',
        QPalette.PlaceholderText: '#808080', QPalette.Light: '#ffffff',
        QPalette.Midlight: '#e3e3e3', QPalette.Mid: '#a0a0a0', QPalette.Dark: '#a0a0a0',
        QPalette.Shadow: '#696969',
    }
    for role, c in colors.items():
        pal.setColor(role, QColor(c))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor('#9a9a9a'))
    app.setPalette(pal)


LOG_DIR = os.path.join(os.path.expanduser('~'), '.schemstudio')


def install_error_logging() -> None:
    ''' The GUI runs without a console, so keep a record of problems:
        Python errors -> error.log (+ status bar), hard crashes -> crash.log
    '''
    import datetime
    import faulthandler
    import traceback
    os.makedirs(LOG_DIR, exist_ok=True)
    crash = open(os.path.join(LOG_DIR, 'crash.log'), 'a', encoding='utf-8')
    crash.write(f'--- session {datetime.datetime.now():%Y-%m-%d %H:%M:%S}\n')
    crash.flush()
    faulthandler.enable(crash)
    install_error_logging.crash_file = crash   # keep the file open for the whole session

    def hook(etype, value, tb):
        text = ''.join(traceback.format_exception(etype, value, tb))
        try:
            with open(os.path.join(LOG_DIR, 'error.log'), 'a', encoding='utf-8') as f:
                f.write(f'--- {datetime.datetime.now():%Y-%m-%d %H:%M:%S}\n{text}\n')
        except OSError:
            pass
        if sys.__stderr__ is not None:
            sys.__stderr__.write(text)
        for w in QApplication.topLevelWidgets():
            if isinstance(w, QMainWindow):
                w.statusBar().showMessage(
                    f'Internal error: {etype.__name__}: {value}  '
                    f'(details in {os.path.join(LOG_DIR, "error.log")})', 15000)
    sys.excepthook = hook


def main(argv: Optional[list] = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if sys.platform == 'win32':
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('schemstudio.app')
        except Exception:
            pass
    install_error_logging()
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName('SchemStudio')
    app.setOrganizationName('schemstudio')
    use_light_mode(app)
    app.setWindowIcon(app_icon())
    path = next((a for a in argv[1:] if not a.startswith('-')), None)
    win = MainWindow(path)
    win.show()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
