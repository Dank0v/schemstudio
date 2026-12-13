''' Export and help dialogs. '''
from __future__ import annotations

import os
from typing import Optional

from PySide6.QtCore import QLocale, QPointF, QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QRadioButton,
                               QSpinBox, QTextBrowser, QVBoxLayout, QWidget)

from . import build
from .editor import Editor, quiet_disconnect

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

        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        self.print_on = QCheckBox('Scale so the font is')
        self.print_pt = QDoubleSpinBox()
        self.print_pt.setLocale(QLocale.c())
        self.print_pt.setRange(3.0, 48.0)
        self.print_pt.setDecimals(1)
        self.print_pt.setSingleStep(0.5)
        self.print_pt.setSuffix(' pt')
        h.addWidget(self.print_on)
        h.addWidget(self.print_pt)
        h.addWidget(QLabel('on paper'))
        h.addStretch(1)
        row.setToolTip('SVG only.  Sets the printed size of the figure so the drawing\'s font comes '
                       'out at this size.\nExport every figure with the same value and insert them '
                       'without a width (Typst: image("fig.svg")):\nfonts, lines and symbols then '
                       'match from figure to figure.')
        self.print_row = row
        form.addRow('Print size', row)
        self.print_info = QLabel()
        self.print_info.setStyleSheet('color: gray')
        form.addRow('', self.print_info)

        self.link = QCheckBox('Export this file again every time the drawing is saved')
        self.link.setToolTip('Keeps a figure in a document up to date.  The file name and these '
                             'options are saved in the drawing;\n"Save As" makes an unlinked copy.')
        form.addRow('Linked figure', self.link)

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
        self.print_on.toggled.connect(self._update_size)
        self.print_pt.valueChanged.connect(self._update_size)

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
        self.print_on.setChecked(s.value('export/print_on', 'false') == 'true')
        self.print_pt.setValue(float(s.value('export/print_pt', 7.0)))
        base = os.path.splitext(editor.path)[0] if editor.path else os.path.join(
            s.value('export/dir', os.path.expanduser('~')), 'schematic')
        self.path.setText(f'{base}.{self.fmt.currentData()}')
        if editor.doc.export:
            self._load_link(editor.doc.export)
        self._fmt_changed()
        QTimer.singleShot(0, self._render_preview)

    def _load_link(self, link: dict) -> None:
        ''' Start from the drawing's linked figure: its file and options '''
        path = build.linked_path(link, self.editor.path)
        ext = os.path.splitext(path)[1][1:].lower()
        exts = [e for _, e in FORMATS]
        if ext in exts:
            self.fmt.setCurrentIndex(exts.index(ext))
        if link.get('dpi'):
            self.dpi.setValue(int(link['dpi']))
        self.limit.setChecked(bool(link.get('max_px')))
        if link.get('max_px'):
            self.maxpx.setValue(int(link['max_px']))
        self.transparent.setChecked(bool(link.get('transparent')))
        (self.svg_native if link.get('svg_backend') == 'svg' else self.svg_mpl).setChecked(True)
        self.svg_text.setCurrentIndex(1 if link.get('svg_text') == 'text' else 0)
        self.print_on.setChecked(bool(link.get('print_pt')))
        if link.get('print_pt'):
            self.print_pt.setValue(float(link['print_pt']))
        self.path.setText(path)
        self.link.setChecked(True)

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
        self.print_row.setEnabled(ext == 'svg')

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
        self.info.setText(f'Natural size about {w_in * 2.54:.1f} × {h_in * 2.54:.1f} cm '
                          f'({w_in:.2f} × {h_in:.2f} in), font {self.editor.doc.settings.fontsize:g} pt.  '
                          '"Inches / unit" in the drawing settings changes the size of the symbols only.')

    def _effective_dpi(self) -> float:
        dpi = float(self.dpi.value())
        if self.limit.isChecked() and self._px110:
            longest = max(self._px110) * dpi / 110
            if longest > self.maxpx.value():
                dpi = dpi * self.maxpx.value() / longest * 0.995   # same margin as the export
        return dpi

    def _print_pt(self) -> Optional[float]:
        if self.fmt.currentData() == 'svg' and self.print_on.isChecked():
            return self.print_pt.value()
        return None

    def _update_print_info(self) -> None:
        if self.fmt.currentData() != 'svg':
            self.print_info.setText('SVG only')
        elif not self._px110:
            self.print_info.setText('')
        elif self._print_pt() is None:
            self.print_info.setText(f'natural size: font {self.editor.doc.settings.fontsize:g} pt')
        else:
            k = build.print_scale(self.editor.doc, self._print_pt())
            w, h = (v / 110 * 2.54 * k for v in self._px110)
            self.print_info.setText(f'about {w:.1f} × {h:.1f} cm (scale {k:.2f}); '
                                    'insert it without a width')

    def _update_size(self) -> None:
        if not hasattr(self, 'out_size'):
            return
        if hasattr(self, 'print_info'):
            self._update_print_info()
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
            report = build.export_file(self.editor.doc, path, dpi=self.dpi.value(),
                                       transparent=self.transparent.isChecked(),
                                       svg_backend=backend, svg_text=self.svg_text.currentData(),
                                       max_px=max_px, print_pt=self._print_pt())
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
        s.setValue('export/print_on', 'true' if self.print_on.isChecked() else 'false')
        s.setValue('export/print_pt', self.print_pt.value())
        s.setValue('export/dir', os.path.dirname(os.path.abspath(path)))
        self.exported = path
        msg = f'Exported {path}'
        self._update_link(path, ext, backend, max_px)
        if self.link.isChecked():
            msg += '  (linked: exported again on every save)'
        if ext in ('png', 'jpg', 'tif'):
            try:
                from PIL import Image
                with Image.open(path) as im:
                    msg += f'  ({im.size[0]} × {im.size[1]} px)'
            except Exception:
                pass
        if report.errors:
            msg += f'  ({len(report.errors)} element(s) skipped - see the code panel)'
        self.editor.message.emit(msg)
        if report.warnings:
            self._show_warnings(path, report.warnings)
        self.accept()

    def _show_warnings(self, path: str, warnings: list) -> None:
        ''' The figure was written, but some texts in it are plain text instead of math '''
        shown = warnings[:12] + ([f'... and {len(warnings) - 12} more'] if len(warnings) > 12 else [])
        QMessageBox.warning(self, 'Exported with text problems',
                            f'{os.path.basename(path)} was exported, but not every text could '
                            'be drawn as written:\n\n' + '\n'.join(shown) +
                            '\n\nFix them and export again: a label with a math error has a '
                            'red field in Properties.')

    def _update_link(self, path: str, ext: str, backend: str, max_px: Optional[int]) -> None:
        ''' Link the drawing to this file (or drop its link to it) '''
        path = os.path.abspath(path)
        if self.link.isChecked():
            link = {'path': path}
            if ext == 'svg':
                link.update(svg_backend=backend, svg_text=self.svg_text.currentData(),
                            print_pt=self._print_pt())
            if ext in ('png', 'jpg', 'tif'):
                link.update(dpi=self.dpi.value(), max_px=max_px)
            if ext in ('png', 'svg', 'pdf', 'tif'):
                link['transparent'] = self.transparent.isChecked()
            self.editor.set_export_link({k: v for k, v in link.items() if v is not None})
        elif self.editor.doc.export and os.path.abspath(
                build.linked_path(self.editor.doc.export, self.editor.path)) == path:
            self.editor.set_export_link(None)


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

    def set_target(self, editor: Editor, view) -> None:
        ''' Follow another drawing (the current tab) '''
        if editor is self.editor:
            return
        quiet_disconnect(self.editor.changed, self.refresh)
        self.editor, self.view = editor, view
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
<tr><td colspan="2"><b>Drawings and files</b></td></tr>
<tr><td>Ctrl+N / Ctrl+O</td><td>New drawing / open drawings, each in its own tab (the tab bar
appears once two are open; a file that is open already is just shown)</td></tr>
<tr><td>Ctrl+W</td><td>Close the drawing (middle-click a tab, or its ✕)</td></tr>
<tr><td>Ctrl+Tab / Ctrl+Shift+Tab</td><td>Next / previous drawing (also Ctrl+PgDown / Ctrl+PgUp)</td></tr>
<tr><td colspan="2">A • after the name means unsaved changes. Drawings with unsaved changes are
autosaved every minute; if SchemStudio crashes or the power goes, the next start offers them back.
Saving writes the new version beside the old file and then swaps it in, so a failed save never
leaves a broken file. If another program changes an open file, SchemStudio reloads it, or asks
first when you have unsaved changes.</td></tr>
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
<tr><td colspan="2"><b>Figures for documents</b></td></tr>
<tr><td colspan="2"><i>File → Export Image</i>, SVG: <i>Print size</i> scales the figure so the
drawing's font comes out at the size you choose. Use the same value for every figure and insert
them without a width (Typst: <code>image("fig.svg")</code>), and fonts, lines and symbols match
from figure to figure. <i>Linked figure</i> exports the file again on every save; the link is
kept in the drawing (<i>Save As</i> makes an unlinked copy).</td></tr>
<tr><td colspan="2"><b>Annotations</b></td></tr>
<tr><td colspan="2">Select a part and pick <i>CurrentLabel</i>, <i>CurrentLabelInline</i>,
<i>VoltageLabelArc</i> or <i>ZLabel</i> from the palette (or the right-click menu).
Select several parts for <i>Encircle</i> / <i>EncircleBox</i>, or the 4 parts around a mesh
for <i>LoopCurrent</i>.</td></tr>
</table>
<p>Labels accept matplotlib math: <code>$R_1$</code>, <code>$V_{out}$</code>,
<code>10k$\\Omega$</code>, <code>$\\mu$A</code>. Tick "spread ; items" and write
<code>+;$v_o$;-</code> to spread a voltage label along an element. While the math has an error
(a missing <code>}</code>, an unknown <code>\\command</code>) the label field is red and its
tooltip says why; the sheet and the exports show such a label as plain text, and the export
tells you which part it is.</p>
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
