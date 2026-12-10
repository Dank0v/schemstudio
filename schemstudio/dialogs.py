''' Export and help dialogs. '''
from __future__ import annotations

import os

from PySide6.QtCore import QPointF, QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QRadioButton,
                               QSpinBox, QTextBrowser, QVBoxLayout, QWidget)

from . import build
from .editor import Editor

FORMATS = [('PNG image', 'png'), ('SVG vector', 'svg'), ('PDF document', 'pdf'),
           ('EPS (LaTeX)', 'eps'), ('JPEG image', 'jpg'), ('TIFF image', 'tif')]


class ExportDialog(QDialog):
    def __init__(self, editor: Editor, parent=None):
        super().__init__(parent)
        self.editor = editor
        self.setWindowTitle('Export image')
        self.settings = QSettings()
        lay = QVBoxLayout(self)
        form = QFormLayout()
        lay.addLayout(form)

        self.fmt = QComboBox()
        for text, ext in FORMATS:
            self.fmt.addItem(f'{text}  (.{ext})', ext)
        form.addRow('Format', self.fmt)

        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        self.path = QLineEdit()
        browse = QPushButton('Browse…')
        h.addWidget(self.path)
        h.addWidget(browse)
        form.addRow('File', row)

        self.dpi = QSpinBox()
        self.dpi.setRange(36, 2400)
        self.dpi.setSingleStep(50)
        self.dpi.setSuffix(' dpi')
        form.addRow('Resolution', self.dpi)
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        self.limit = QCheckBox('Fit within')
        self.limit.setToolTip('Lower the resolution so the image is at most this many pixels '
                              'on its longest side (for Google Sheets, web pages, e-mail...)')
        self.maxpx = QSpinBox()
        self.maxpx.setRange(100, 20000)
        self.maxpx.setSingleStep(100)
        self.maxpx.setSuffix(' px')
        h.addWidget(self.limit)
        h.addWidget(self.maxpx)
        h.addWidget(QLabel('longest side'))
        h.addStretch(1)
        self.limit_row = row
        form.addRow('Size limit', row)
        self.out_size = QLabel()
        form.addRow('Output', self.out_size)
        self.transparent = QCheckBox('Transparent background')
        form.addRow('', self.transparent)

        self.svg_box = QWidget()
        v = QVBoxLayout(self.svg_box)
        v.setContentsMargins(0, 0, 0, 0)
        self.svg_mpl = QRadioButton('Matplotlib - identical to the canvas and PNG/PDF')
        self.svg_native = QRadioButton('schemdraw SVG backend - compact file')
        grp = QButtonGroup(self)
        grp.addButton(self.svg_mpl)
        grp.addButton(self.svg_native)
        v.addWidget(self.svg_mpl)
        v.addWidget(self.svg_native)
        self.svg_text = QComboBox()
        self.svg_text.addItem('text as paths (math rendered, looks the same everywhere)', 'path')
        self.svg_text.addItem('text as <text> (searchable/editable, font dependent)', 'text')
        v.addWidget(self.svg_text)
        form.addRow('SVG renderer', self.svg_box)

        self.preview = QLabel()
        self.preview.setMinimumSize(520, 300)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet('background: #f4f4f4; border: 1px solid #ccc')
        lay.addWidget(self.preview)
        self.info = QLabel()
        self.info.setStyleSheet('color: gray')
        lay.addWidget(self.info)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText('Export')
        lay.addWidget(bb)
        bb.accepted.connect(self._export)
        bb.rejected.connect(self.reject)
        browse.clicked.connect(self._browse)
        self.fmt.currentIndexChanged.connect(self._fmt_changed)
        self._px110 = None      # preview size in pixels at 110 dpi
        self.dpi.valueChanged.connect(self._update_size)
        self.limit.toggled.connect(self._update_size)
        self.maxpx.valueChanged.connect(self._update_size)

        # restore last choices
        s = self.settings
        ext = s.value('export/format', 'png')
        self.fmt.setCurrentIndex(max(0, [e for _, e in FORMATS].index(ext) if ext in [e for _, e in FORMATS] else 0))
        self.dpi.setValue(int(s.value('export/dpi', 300)))
        self.limit.setChecked(s.value('export/limit', 'false') == 'true')
        self.maxpx.setValue(int(s.value('export/maxpx', 2000)))
        self.transparent.setChecked(s.value('export/transparent', 'false') == 'true')
        (self.svg_native if s.value('export/svgbackend', 'matplotlib') == 'svg' else self.svg_mpl).setChecked(True)
        self.svg_text.setCurrentIndex(0 if s.value('export/svgtext', 'path') == 'path' else 1)
        base = os.path.splitext(editor.path)[0] if editor.path else os.path.join(
            s.value('export/dir', os.path.expanduser('~')), 'schematic')
        self.path.setText(f'{base}.{self.fmt.currentData()}')
        self._fmt_changed()
        QTimer.singleShot(0, self._render_preview)

    def _fmt_changed(self) -> None:
        ext = self.fmt.currentData()
        p = self.path.text().strip()
        if p:
            self.path.setText(os.path.splitext(p)[0] + '.' + ext)
        raster = ext in ('png', 'jpg', 'tif')
        self.dpi.setEnabled(raster)
        self.limit_row.setEnabled(raster)
        self._update_size()
        self.transparent.setEnabled(ext in ('png', 'svg', 'pdf', 'tif'))
        self.svg_box.setEnabled(ext == 'svg')

    def _browse(self) -> None:
        ext = self.fmt.currentData()
        name, _ = QFileDialog.getSaveFileName(self, 'Export image', self.path.text(),
                                              f'{ext.upper()} (*.{ext});;All files (*)')
        if name:
            if not os.path.splitext(name)[1]:
                name += '.' + ext
            self.path.setText(name)
            e = os.path.splitext(name)[1][1:].lower()
            for i in range(self.fmt.count()):
                if self.fmt.itemData(i) == e:
                    self.fmt.setCurrentIndex(i)

    def _render_preview(self) -> None:
        try:
            data = build.image_bytes(self.editor.doc, 'png', dpi=110)
        except Exception as ex:
            self.info.setText(f'Preview failed: {ex}')
            return
        if not data:
            self.info.setText('The drawing is empty.')
            return
        pm = QPixmap()
        pm.loadFromData(data)
        self.preview.setPixmap(pm.scaled(self.preview.size() * 0.95, Qt.KeepAspectRatio,
                                         Qt.SmoothTransformation))
        self._px110 = (pm.width(), pm.height())
        self._update_size()
        w_in = pm.width() / 110
        h_in = pm.height() / 110
        self.info.setText(f'Size about {w_in:.2f} × {h_in:.2f} in '
                          f'({w_in * 2.54:.1f} × {h_in * 2.54:.1f} cm).  '
                          'Change "Inches / unit" in the drawing settings to scale it.')

    def _effective_dpi(self) -> float:
        dpi = float(self.dpi.value())
        if self.limit.isChecked() and self._px110:
            longest = max(self._px110) * dpi / 110
            if longest > self.maxpx.value():
                dpi = dpi * self.maxpx.value() / longest * 0.995   # same margin as the export
        return dpi

    def _update_size(self) -> None:
        if not hasattr(self, 'out_size'):
            return
        if self.fmt.currentData() not in ('png', 'jpg', 'tif'):
            self.out_size.setText('<span style="color:gray">vector format - no pixel size</span>')
            return
        if not self._px110:
            self.out_size.setText('')
            return
        dpi = self._effective_dpi()
        w, h = (round(v * dpi / 110) for v in self._px110)
        note = f' (resolution lowered to {dpi:.0f} dpi)' if dpi < self.dpi.value() - 0.5 else ''
        self.out_size.setText(f'about <b>{w} × {h} px</b>{note}')

    def _export(self) -> None:
        path = self.path.text().strip()
        if not path:
            return
        ext = self.fmt.currentData()
        if not os.path.splitext(path)[1]:
            path += '.' + ext
        backend = 'svg' if self.svg_native.isChecked() else 'matplotlib'
        try:
            max_px = self.maxpx.value() if self.limit.isChecked() else None
            errors = build.export_file(self.editor.doc, path, dpi=self.dpi.value(),
                                       transparent=self.transparent.isChecked(),
                                       svg_backend=backend, svg_text=self.svg_text.currentData(),
                                       max_px=max_px)
        except Exception as ex:
            QMessageBox.critical(self, 'Export failed', f'{type(ex).__name__}: {ex}')
            return
        s = self.settings
        s.setValue('export/format', ext)
        s.setValue('export/dpi', self.dpi.value())
        s.setValue('export/limit', 'true' if self.limit.isChecked() else 'false')
        s.setValue('export/maxpx', self.maxpx.value())
        s.setValue('export/transparent', 'true' if self.transparent.isChecked() else 'false')
        s.setValue('export/svgbackend', backend)
        s.setValue('export/svgtext', self.svg_text.currentData())
        s.setValue('export/dir', os.path.dirname(os.path.abspath(path)))
        self.exported = path
        msg = f'Exported {path}'
        if ext in ('png', 'jpg', 'tif'):
            try:
                from PIL import Image
                with Image.open(path) as im:
                    msg += f'  ({im.size[0]} × {im.size[1]} px)'
            except Exception:
                pass
        if errors:
            msg += f'  ({len(errors)} element(s) skipped - see the code panel)'
        self.editor.message.emit(msg)
        self.accept()


class ConnectionsDialog(QDialog):
    ''' Lists loose wire ends, near misses and unconnected parts, and closes the gaps.
        Not modal: it follows the drawing while you edit.
    '''
    KINDS = {'gap': ('Gap', QColor(230, 110, 0)), 'loose': ('Loose end', QColor(200, 20, 20)),
             'open': ('Not connected', QColor(200, 20, 20))}

    def __init__(self, editor: Editor, view, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Check connections')
        self.resize(560, 360)
        self.editor, self.view = editor, view
        self.issues: list = []
        lay = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        self.list = QListWidget()
        lay.addWidget(self.list)
        note = QLabel('<span style="color:gray">Click a line to select and show it. Gaps are points '
                      'closer than 0.1 that do not touch; closing one moves the wire end, or the part '
                      'when nothing else is connected to it (one undo step). Problems are also marked '
                      'on the sheet (View → Mark Connection Problems).</span>')
        note.setWordWrap(True)
        lay.addWidget(note)
        row = QHBoxLayout()
        self.fix_btn = QPushButton()
        close = QPushButton('Close')
        row.addWidget(self.fix_btn)
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)
        self.list.currentRowChanged.connect(self._show)
        self.fix_btn.clicked.connect(self._fix)
        close.clicked.connect(self.close)
        editor.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        self.issues = list(self.editor.issues)
        self.list.blockSignals(True)
        self.list.clear()
        for it in self.issues:
            kind, color = self.KINDS.get(it.kind, (it.kind, QColor('black')))
            item = QListWidgetItem(f'{kind}:  {it.text}')
            item.setForeground(color)
            self.list.addItem(item)
        self.list.blockSignals(False)
        n_fix = sum(1 for i in self.issues if i.fix)
        self.fix_btn.setText(f'Close {n_fix} gap{"s" if n_fix != 1 else ""}' if n_fix else 'Close gaps')
        self.fix_btn.setEnabled(n_fix > 0)
        if not self.issues:
            self.summary.setText('<b>No problems found.</b> Every wire end is connected, nothing almost '
                                 'touches, and no part is left unconnected.')
        else:
            counts = {}
            for i in self.issues:
                counts[i.kind] = counts.get(i.kind, 0) + 1
            words = {'gap': ('gap', 'gaps'), 'loose': ('loose wire end', 'loose wire ends'),
                     'open': ('unconnected', 'unconnected')}
            parts = [f'{counts[k]} {words[k][counts[k] != 1]}' for k in words if k in counts]
            self.summary.setText('<b>' + ', '.join(parts) + '</b>')

    def _show(self, row: int) -> None:
        if 0 <= row < len(self.issues):
            it = self.issues[row]
            self.editor.set_selection(it.ids)
            self.view.centerOn(QPointF(it.pos[0], -it.pos[1]))

    def _fix(self) -> None:
        n = self.editor.fix_connections()
        self.editor.message.emit(f'Closed {n} gap{"s" if n != 1 else ""}' if n else 'Nothing to close')


HELP = '''
<h3>SchemStudio - quick guide</h3>
<p>Pick a part in the <b>palette</b> (left) and click on the sheet to place it. Parts snap to the
grid, and a part's pins snap onto nearby pins and wire ends (when placing and when moving), so
parts can be joined directly. Dashed purple guides show when a pin lines up with another pin
horizontally or vertically; the part snaps to that line.
Press <b>W</b> to draw wires: click to start, click to add corners, click a pin or another wire to
finish. Wires ending on wires or on pins with 3+ connections get junction dots automatically.</p>
<p>Everything you draw is a real schemdraw element: the <b>Properties</b> panel (right) shows
every option of the element (constructor arguments, element defaults, labels, style), and the
<b>Python code</b> panel shows the schemdraw script that produces the drawing.
Use <b>File → Export image</b> for PNG, SVG, PDF, EPS, JPG or TIFF.</p>
<table cellspacing="4">
<tr><td colspan="2"><b>Placing</b></td></tr>
<tr><td>W / F3</td><td>Wire tool (Space flips the corner, Backspace removes a point)</td></tr>
<tr><td>R C L D</td><td>Resistor, capacitor, inductor, diode</td></tr>
<tr><td>V I G</td><td>Voltage source, current source, ground</td></tr>
<tr><td>O Q M</td><td>Opamp, NPN transistor, NMOS</td></tr>
<tr><td>T</td><td>Text label</td></tr>
<tr><td>F2</td><td>Search the palette</td></tr>
<tr><td>Ctrl+R / Ctrl+Shift+R</td><td>Rotate 90° CCW / CW (while placing, or the selection)</td></tr>
<tr><td>Ctrl+E / Ctrl+F</td><td>Mirror left-right / flip up-down</td></tr>
<tr><td>Esc / right-click</td><td>Stop placing / finish wire</td></tr>
<tr><td colspan="2"><b>Editing</b></td></tr>
<tr><td>Click, Ctrl+click</td><td>Select, add to selection</td></tr>
<tr><td>Drag on empty space</td><td>Box select (left→right: inside only, right→left: touching)</td></tr>
<tr><td>Drag a part</td><td>Move - connected wires follow</td></tr>
<tr><td>Drag a selected wire</td><td>Move that segment sideways; drag a corner handle to move it; Shift+drag moves the whole wire</td></tr>
<tr><td>Drag an end handle</td><td>On a selected resistor, diode, capacitor... (the small squares): change the
length of that lead - the body stays put. Also in Properties → Length / Start lead / End lead.</td></tr>
<tr><td>Click a junction dot, Del</td><td>Remove that automatic dot (double-click toggles it). A removed dot
leaves a faint dashed ring on screen only; double-click it, or use Drawing settings → Restore all, to bring it back.</td></tr>
<tr><td>Arrow keys</td><td>Nudge selection by one grid step (Shift: 4 steps, Alt: a quarter step)</td></tr>
<tr><td>Select a wire</td><td>Its whole net is highlighted in orange, and the status bar lists the part pins it reaches</td></tr>
<tr><td>Double-click</td><td>Edit the part's label</td></tr>
<tr><td>Del</td><td>Delete</td></tr>
<tr><td>Ctrl+C / X / V / D</td><td>Copy / cut / paste / duplicate</td></tr>
<tr><td>Ctrl+Z / Ctrl+Y</td><td>Undo / redo</td></tr>
<tr><td colspan="2"><b>View</b></td></tr>
<tr><td>Wheel</td><td>Zoom (Shift+wheel / Alt+wheel scroll)</td></tr>
<tr><td>Middle-drag</td><td>Pan</td></tr>
<tr><td>F / Home</td><td>Zoom to fit</td></tr>
<tr><td colspan="2"><b>Grid and snapping</b></td></tr>
<tr><td>Grid box (status bar)</td><td>Snap grid: 1.5, 1, 0.5, 0.25, 0.125 or any typed value. 0.25 and
0.125 fit schemdraw's sizes (opamp inputs sit 0.625 from the output, FET gates 0.75 from source and
drain); 0.1 does not. The grid is saved with the drawing, undo leaves it alone, and new drawings
start with the last grid you used.</td></tr>
<tr><td>[ / ]</td><td>Finer / coarser grid</td></tr>
<tr><td>Hold Alt</td><td>Snap to a quarter of the grid while dragging, placing or drawing wires</td></tr>
<tr><td>Ctrl+Shift+G</td><td>Snap to grid on / off (pins still snap onto pins)</td></tr>
<tr><td colspan="2"><b>Checking</b></td></tr>
<tr><td colspan="2">Loose wire ends (red ×), near misses (orange rings), unconnected pins (red squares)
and parts connected to nothing (dashed red box) are marked on the sheet (View → Mark Connection Problems).
<i>Drawing → Check Connections</i> lists them and closes the gaps.</td></tr>
<tr><td colspan="2"><b>Annotations</b></td></tr>
<tr><td colspan="2">Select a part and pick <i>CurrentLabel</i>, <i>CurrentLabelInline</i>,
<i>VoltageLabelArc</i> or <i>ZLabel</i> from the palette (or the right-click menu).
Select several parts for <i>Encircle</i> / <i>EncircleBox</i>, or the 4 parts around a mesh
for <i>LoopCurrent</i>.</td></tr>
</table>
<p>Labels accept matplotlib math: <code>$R_1$</code>, <code>$V_{out}$</code>,
<code>10k$\\Omega$</code>, <code>$\\mu$A</code>. Tick "spread ; items" and write
<code>+;$v_o$;-</code> to spread a voltage label along an element.</p>
'''


class HelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('SchemStudio help')
        self.resize(640, 720)
        lay = QVBoxLayout(self)
        tb = QTextBrowser()
        tb.setOpenExternalLinks(True)
        tb.setHtml(HELP)
        lay.addWidget(tb)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
