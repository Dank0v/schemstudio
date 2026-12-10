''' Snap grid: file setting outside undo, default for new drawings, Grid box, [ and ] keys '''
import json
import unittest

from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from .support import MainWindow, WindowTest, app, tmp_path


class GridSetting(WindowTest):
    def test_grid_change_is_an_unsaved_change(self):
        self.ed.set_grid(0.25)
        self.assertTrue(self.ed.dirty)
        self.assertIn('•', self.win.windowTitle())

    def test_undo_never_changes_the_grid(self):
        self.ed.set_grid(0.25)
        self.ed.add_wire([[0, 0], [3, 0]])
        self.ed.undo()
        self.assertEqual(self.ed.doc.grid, 0.25)
        self.assertNotIn('grid', json.loads(self.ed.history.current))

    def test_going_back_to_the_saved_grid_is_not_a_change(self):
        self.ed.add_wire([[0, 0], [3, 0]])
        self.ed.save(tmp_path('grid.schem'))
        self.assertFalse(self.ed.dirty)
        self.ed.set_grid(0.125)
        self.assertTrue(self.ed.dirty)
        self.ed.set_grid(0.5)
        self.assertFalse(self.ed.dirty)

    def test_grid_is_saved_with_the_drawing(self):
        path = tmp_path('grid.schem')
        self.ed.set_grid(0.125)
        self.ed.save(path)
        self.ed.new()
        self.ed.open(path)
        self.assertEqual(self.ed.doc.grid, 0.125)

    def test_invalid_values_are_ignored(self):
        for bad in (-1, 0, 'abc', None, 1000):
            self.ed.set_grid(bad)
        self.assertEqual(self.ed.doc.grid, 0.5)

    def test_last_grid_is_the_default_for_new_drawings(self):
        self.ed.set_grid(0.25)
        self.assertAlmostEqual(float(QSettings().value('grid/default')), 0.25)
        self.ed.new()
        self.assertEqual(self.ed.doc.grid, 0.25)
        other = MainWindow()
        try:
            self.assertEqual(other.editor.doc.grid, 0.25)
        finally:
            other.deleteLater()

    def test_opening_a_file_does_not_change_the_default(self):
        path = tmp_path('fine.schem')
        self.ed.set_grid(0.125)
        self.ed.save(path)
        self.ed.set_grid(1.0)
        self.ed.open(path)
        self.assertAlmostEqual(float(QSettings().value('grid/default')), 1.0)


class GridControls(WindowTest):
    def test_brackets_step_through_the_presets(self):
        self.key(Qt.Key_BracketLeft)
        self.assertEqual(self.ed.doc.grid, 0.25)
        self.key(Qt.Key_BracketLeft)
        self.key(Qt.Key_BracketLeft)
        self.assertEqual(self.ed.doc.grid, 0.125, 'stops at the finest preset')
        self.key(Qt.Key_BracketRight)
        self.assertEqual(self.ed.doc.grid, 0.25)

    def test_bracket_from_a_custom_value_goes_to_the_next_preset(self):
        self.ed.set_grid(0.2)
        self.key(Qt.Key_BracketLeft)
        self.assertEqual(self.ed.doc.grid, 0.125)

    def type_grid(self, text: str) -> None:
        le = self.win.grid_box.lineEdit()
        le.setFocus()
        le.selectAll()
        if text:
            QTest.keyClicks(le, text)
        else:
            le.clear()
        QTest.keyClick(le, Qt.Key_Return)
        app.processEvents()

    def test_typed_values(self):
        # (typed, grid afterwards): no autocompletion (0.2 must not become 0.25, 1 not 1.5),
        # and values out of range snap back to the grid in use
        for typed, want in (('0.2', 0.2), ('1', 1.0), ('0', 1.0), ('500', 1.0), ('', 1.0),
                            ('0,25', 0.25), ('0.0625', 0.0625)):
            with self.subTest(typed=typed):
                self.type_grid(typed)
                self.assertAlmostEqual(self.ed.doc.grid, want)
                self.assertEqual(self.win.grid_box.currentText(), f'{want:g}')

    def test_grid_box_follows_the_drawing(self):
        self.ed.set_grid(0.125)
        self.assertEqual(self.win.grid_box.currentText(), '0.125')

    def test_paste_offset_is_a_whole_number_of_grid_steps(self):
        self.ed.set_grid(0.125)
        self.assertAlmostEqual(self.win._paste_offset(), 1.0)
        self.ed.set_grid(1.5)
        self.assertAlmostEqual(self.win._paste_offset(), 1.5)

    def test_grid_dots_agree_with_the_major_lines(self):
        step = self.view._dot_step
        self.assertAlmostEqual(step(0.5, 5, 3.0), 3.0)
        self.assertAlmostEqual(step(0.2, 40, 3.0), 0.6)
        self.assertAlmostEqual(step(0.125, 40, 3.0), 0.25)


if __name__ == '__main__':
    unittest.main()
