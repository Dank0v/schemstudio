''' Shared test setup: one offscreen QApplication, settings in a temporary folder, and a
    main-window test case with helpers to place parts and drive the mouse.
'''
from __future__ import annotations

import atexit
import os
import shutil
import tempfile
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QSettings, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

TMP = tempfile.mkdtemp(prefix='schemstudio-tests-')
atexit.register(shutil.rmtree, TMP, True)
# keep the tests away from the real settings (~/.config/schemstudio, or the registry on Windows)
QSettings.setDefaultFormat(QSettings.IniFormat)
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, os.path.join(TMP, 'settings'))
QCoreApplication.setOrganizationName('schemstudio-tests')
QCoreApplication.setApplicationName('SchemStudio-tests')
app = QApplication.instance() or QApplication([])

from schemstudio import autosave  # noqa: E402
from schemstudio.app import MainWindow  # noqa: E402
from schemstudio.render import make_component  # noqa: E402

# autosave copies go to the temporary folder too, and a window never stops to ask about
# drawings left by an earlier crash (tests that want that question answer it themselves)
autosave.ROOT = os.path.join(TMP, 'autosave')
MainWindow._ask_recover = lambda self, items: 'keep'

EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'schemstudio', 'examples')


def example(name: str) -> str:
    return os.path.join(EXAMPLES, name)


def tmp_path(name: str) -> str:
    ''' A file name in a fresh temporary folder '''
    return os.path.join(tempfile.mkdtemp(dir=TMP), name)


def wait_until(cond, timeout: float = 3.0) -> bool:
    ''' Run the event loop until cond() is true (file watcher, timers) '''
    waited = 0.0
    while not cond() and waited < timeout:
        QTest.qWait(20)
        waited += 0.02
    return bool(cond())


class WindowTest(unittest.TestCase):
    ''' A fresh main window with an empty drawing on a 0.5 grid, 40 px per unit '''

    def setUp(self) -> None:
        QSettings().clear()
        self.win = MainWindow()
        self.win.resize(1400, 900)
        self.win.show()
        app.processEvents()
        self.ed, self.view = self.win.editor, self.win.view
        self.ed.new()
        self.ed.set_grid(0.5)
        self.messages: list[str] = []
        self.ed.message.connect(self.messages.append)
        self.look(0, 0, 40)

    def tearDown(self) -> None:
        self.win._end_session()
        self.win.hide()             # not close(): that would ask to save
        self.win.deleteLater()
        app.processEvents()

    # ------------------------------------------------------------------ helpers
    def look(self, x: float, y: float, ppu: float) -> None:
        ''' Zoom to ppu pixels per drawing unit, centred on drawing point (x, y) '''
        self.view.resetTransform()
        self.view.scale(ppu, ppu)
        self.view.centerOn(x, -y)
        app.processEvents()

    def add(self, key: str, x: float, y: float):
        c = make_component(self.ed.doc, key, x, y, renderer=self.ed.renderer)
        self.ed.add_component(c, select=False)
        return self.ed.doc.component(c.id)

    def part(self, cid: str):
        return self.ed.doc.component(cid)

    def pins(self, c) -> dict:
        return dict(self.ed.built[c.id].pins)

    def mouse(self, kind, x: float, y: float, mods=Qt.NoModifier) -> None:
        ''' Mouse event at drawing point (x, y): scene y is minus drawing y '''
        vp = self.view.mapFromScene(QPointF(x, -y))
        button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
        buttons = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
        ev = QMouseEvent(kind, QPointF(vp), QPointF(self.view.viewport().mapToGlobal(vp)),
                         button, buttons, mods)
        {QEvent.MouseButtonPress: self.view.mousePressEvent,
         QEvent.MouseMove: self.view.mouseMoveEvent,
         QEvent.MouseButtonRelease: self.view.mouseReleaseEvent}[kind](ev)

    def drag(self, x0: float, y0: float, x1: float, y1: float, mods=Qt.NoModifier,
             steps: int = 4) -> None:
        self.mouse(QEvent.MouseButtonPress, x0, y0, mods)
        for i in range(1, steps + 1):
            f = i / steps
            self.mouse(QEvent.MouseMove, x0 + (x1 - x0) * f, y0 + (y1 - y0) * f, mods)
        self.mouse(QEvent.MouseButtonRelease, x1, y1, mods)
        app.processEvents()

    def key(self, key, mods=Qt.NoModifier) -> None:
        self.view.setFocus()
        QTest.keyClick(self.view, key, mods)
        app.processEvents()
