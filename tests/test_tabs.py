''' Several drawings open at once, one tab each '''
import json
import shutil
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from schemstudio.render import make_component

from .support import MainWindow, WindowTest, app, example, tmp_path, wait_until

AMP, CE = '1_Inverting_amplifier.schem', '2_Common_emitter_amplifier.schem'


def copy_of(name: str) -> str:
    path = tmp_path(name)
    shutil.copy(example(name), path)
    return path


class Tabs(WindowTest):
    def add_to_current(self, key: str = 'elm.Resistor'):
        ed = self.win.editor
        c = make_component(ed.doc, key, 0, 0, renderer=ed.renderer)
        ed.add_component(c, select=False)
        return ed.doc.component(c.id)

    def titles(self) -> list:
        return [self.win.tabs.tabText(i) for i in range(self.win.tabs.count())]

    def test_new_opens_a_tab_and_the_tab_bar_appears(self):
        self.assertFalse(self.win.tabs.tabBar().isVisible(), 'one drawing: no tab bar')
        self.win.a_new.trigger()
        app.processEvents()
        self.assertTrue(self.win.tabs.tabBar().isVisible())
        self.assertEqual(self.titles(), ['untitled', 'untitled 2'])
        self.assertIsNot(self.win.editor, self.ed)
        self.assertEqual(self.win.windowTitle(), 'untitled 2 - SchemStudio')

    def test_a_file_opens_once_in_a_tab_of_its_own(self):
        amp, ce = copy_of(AMP), copy_of(CE)
        self.win.open_file(amp)
        self.assertEqual(self.win.tabs.count(), 1, 'the empty first tab is used')
        self.assertIs(self.win.editor, self.ed)
        self.win.open_file(ce)
        self.assertEqual(self.titles(), [AMP, CE])
        self.win.open_file(amp)                    # already open: it is shown
        self.assertEqual(self.win.tabs.count(), 2)
        self.assertIs(self.win.editor, self.ed)
        self.assertEqual(self.win.tabs.tabToolTip(0), amp)

    def test_open_failure_closes_the_tab_made_for_it(self):
        self.add_to_current()
        bad = tmp_path('broken.schem')
        with open(bad, 'w', encoding='utf-8') as f:
            f.write('{not json')
        with mock.patch('schemstudio.app.QMessageBox.critical') as critical:
            self.assertFalse(self.win.open_file(bad))
        critical.assert_called_once()
        self.assertEqual(self.win.tabs.count(), 1)
        self.assertIs(self.win.editor, self.ed)

    def test_each_drawing_has_its_own_undo_panels_and_grid(self):
        self.add_to_current()
        self.win.a_new.trigger()
        ed2 = self.win.editor
        ed2.set_grid(0.25)
        self.assertEqual(self.win.grid_box.currentText(), '0.25')
        self.assertIs(self.win.inspector_stack.currentWidget(), self.win.inspector)
        self.assertIs(self.win.code_stack.currentWidget(), self.win.code)
        self.assertFalse(self.win.a_undo.isEnabled())
        self.win.tabs.setCurrentIndex(0)
        self.assertIs(self.win.editor, self.ed)
        self.assertIs(self.win.inspector.editor, self.ed)
        self.assertEqual(self.win.grid_box.currentText(), '0.5')
        self.assertTrue(self.win.a_undo.isEnabled())
        self.win.a_undo.trigger()
        self.assertEqual(self.ed.doc.components, [])
        self.assertEqual(ed2.doc.grid, 0.25)

    def test_sheet_shortcuts_work_in_every_tab(self):
        self.win.a_new.trigger()
        view2 = self.win.view
        for a in (self.win.a_delete, self.win.a_fit, self.win.quick[0]):
            self.assertIn(a, view2.actions())
        r = self.add_to_current()
        self.win.editor.set_selection([r.id])
        self.win.a_delete.trigger()
        self.assertEqual(self.win.editor.doc.components, [])

    def test_unsaved_drawings_ask_before_closing(self):
        self.win.a_new.trigger()
        self.add_to_current()
        with mock.patch('schemstudio.app.QMessageBox.question',
                        return_value=QMessageBox.Cancel) as question:
            self.assertFalse(self.win.close_tab())
        self.assertIn('untitled 2', question.call_args[0][2])
        self.assertEqual(self.win.tabs.count(), 2)
        with mock.patch('schemstudio.app.QMessageBox.question', return_value=QMessageBox.Discard):
            self.assertTrue(self.win.close_tab())
        self.assertEqual(self.win.tabs.count(), 1)
        self.assertIs(self.win.editor, self.ed)
        with mock.patch('schemstudio.app.QMessageBox.question') as question:
            self.assertTrue(self.win.close_tab())   # nothing to save: no question
        question.assert_not_called()
        self.assertEqual(self.win.tabs.count(), 1, 'an empty drawing takes the last one\'s place')
        self.assertIsNot(self.win.editor, self.ed)

    def test_the_tab_shows_unsaved_changes(self):
        path = tmp_path('a.schem')
        self.ed.save(path)
        self.assertEqual(self.titles(), ['a.schem'])
        self.add_to_current()
        self.assertEqual(self.titles(), ['a.schem •'])
        self.assertEqual(self.win.windowTitle(), 'a.schem • - SchemStudio')

    def test_view_toggles_apply_to_every_tab(self):
        self.win.a_new.trigger()
        self.win.a_snap.trigger()
        self.assertEqual([t.view.snap_on for t in self.win._tabs()], [False, False])
        self.win.a_new.trigger()
        self.assertFalse(self.win.view.snap_on, 'a new tab follows the toggles')
        self.win.a_snap.trigger()

    def test_a_file_changed_elsewhere_reloads_its_own_tab(self):
        amp, ce = copy_of(AMP), copy_of(CE)
        self.win.open_file(amp)
        self.win.open_file(ce)
        ce_ed = self.win.editor
        with open(amp, encoding='utf-8') as f:
            d = json.load(f)
        d['components'][0]['x'] += 5
        with open(amp, 'w', encoding='utf-8') as f:
            json.dump(d, f)
        self.assertTrue(wait_until(lambda: self.ed.doc.components[0].x == d['components'][0]['x']))
        self.assertIs(self.win.editor, ce_ed, 'the tab in front stays in front')
        self.assertFalse(ce_ed.dirty)

    def test_middle_click_closes_a_tab(self):
        self.win.a_new.trigger()
        app.processEvents()
        bar = self.win.tabs.tabBar()
        pos = bar.tabRect(1).center()
        ev = QMouseEvent(QEvent.MouseButtonRelease, QPointF(pos), QPointF(bar.mapToGlobal(pos)),
                         Qt.MiddleButton, Qt.NoButton, Qt.NoModifier)
        QApplication.sendEvent(bar, ev)
        self.assertEqual(self.titles(), ['untitled'])

    def test_next_and_previous(self):
        self.assertEqual(self.win.a_close_tab.shortcut().toString(), 'Ctrl+W')
        self.assertEqual(self.win.a_next_tab.shortcut().toString(), 'Ctrl+Tab')
        self.assertEqual(self.win.a_prev_tab.shortcut().toString(), 'Ctrl+Shift+Tab')
        self.win.a_new.trigger()
        self.win.a_new.trigger()
        self.win.a_next_tab.trigger()
        self.assertEqual(self.win.tabs.currentIndex(), 0, 'wraps around')
        self.win.a_prev_tab.trigger()
        self.assertEqual(self.win.tabs.currentIndex(), 2)

    def test_save_as_onto_a_drawing_open_in_another_tab_is_refused(self):
        amp = copy_of(AMP)
        self.win.open_file(amp)
        self.win.a_new.trigger()
        self.add_to_current()
        with mock.patch('schemstudio.app.QFileDialog.getSaveFileName', return_value=(amp, '')), \
                mock.patch('schemstudio.app.QMessageBox.warning') as warning:
            self.assertFalse(self.win.save_as())
        warning.assert_called_once()
        with open(example(AMP), encoding='utf-8') as f:
            n = len(json.load(f)['components'])
        self.assertEqual(len(self.ed.doc.components), n, 'the other drawing is untouched')
        with open(amp, encoding='utf-8') as f:
            self.assertEqual(len(json.load(f)['components']), n)

    def test_check_connections_follows_the_current_tab(self):
        self.win._check_connections()
        dlg = self.win._conn_dialog
        self.win.a_new.trigger()
        self.add_to_current('elm.Opamp')
        self.assertIs(dlg.editor, self.win.editor)
        self.assertEqual(dlg.list.count(), 1)
        self.win.tabs.setCurrentIndex(0)
        self.assertEqual(dlg.list.count(), 0)
        dlg.close()

    def test_several_files_from_the_command_line(self):
        win = MainWindow([example(AMP), example(CE)])
        try:
            self.assertEqual([t.title() for t in win._tabs()], [AMP, CE])
            self.assertIs(win.tab, win._tabs()[1])
        finally:
            win._end_session()
            win.hide()
            win.deleteLater()


if __name__ == '__main__':
    unittest.main()
