''' Properties panel precision and remembered view toggles '''
import unittest

from PySide6.QtCore import QSettings

from schemstudio.panels import NumBox

from .support import MainWindow, WindowTest, app


class PositionFields(WindowTest):
    def test_positions_keep_five_decimals(self):
        gnd = self.add('elm.Ground', 0.015, -2.5)
        self.ed.set_selection([gnd.id])
        self.win.inspector.update_view(immediate=True)
        app.processEvents()
        x_box = self.win.inspector.widget().findChildren(NumBox)[0]
        self.assertEqual(x_box.text(), '0.015')
        self.assertEqual(x_box.decimals(), 5)
        x_box.lineEdit().setText('0.01525')
        x_box.interpretText()
        x_box.editingFinished.emit()
        app.processEvents()
        self.assertAlmostEqual(self.part(gnd.id).x, 0.01525, places=12)


class ViewToggles(WindowTest):
    def test_toggles_are_remembered(self):
        self.win.a_snap.trigger()
        self.assertFalse(self.view.snap_on)
        self.assertEqual(QSettings().value('view/snap'), 'false')
        other = MainWindow()
        try:
            self.assertFalse(other.a_snap.isChecked())
            self.assertFalse(other.view.snap_on)
        finally:
            other.deleteLater()

    def test_snap_shortcut(self):
        self.assertEqual(self.win.a_snap.shortcut().toString(), 'Ctrl+Shift+G')


if __name__ == '__main__':
    unittest.main()
