''' The open file changed by another program: reload, or ask first when there are unsaved edits '''
import json
import unittest

from PySide6.QtTest import QTest

from .support import WindowTest, tmp_path, wait_until


class ReloadFromDisk(WindowTest):
    def setUp(self):
        super().setUp()
        self.r = self.add('elm.Resistor', 0, 0)
        self.path = tmp_path('drawing.schem')
        self.ed.save(self.path)
        self.win.open_file(self.path)
        self.reloads = 0
        reload = self.win._reload

        def counting(path):
            self.reloads += 1
            return reload(path)
        self.win._reload = counting

    def change_outside(self, x: float) -> None:
        ''' Another program moves the resistor '''
        with open(self.path, encoding='utf-8') as f:
            d = json.load(f)
        d['components'][0]['x'] = x
        with open(self.path, 'w', encoding='utf-8') as f:
            json.dump(d, f, indent=1)

    def test_a_drawing_without_edits_is_reloaded(self):
        self.change_outside(5.0)
        self.assertTrue(wait_until(lambda: self.part(self.r.id).x == 5.0))
        self.assertIn('Reloaded', self.win.statusBar().currentMessage())
        self.assertFalse(self.ed.dirty)

    def test_unsaved_edits_are_kept_unless_you_choose_reload(self):
        self.ed.add_wire([[3, 0], [4, 0]])
        answers = []
        self.win._ask_reload = lambda name: answers.append(name) or False     # keep my version
        self.change_outside(5.0)
        self.assertTrue(wait_until(lambda: answers))
        self.assertEqual(answers, ['drawing.schem'])
        self.assertEqual(self.part(self.r.id).x, 0.0)
        self.assertEqual(len(self.ed.doc.wires), 1)
        self.win._ask_reload = lambda name: True                                # reload
        self.change_outside(6.0)
        self.assertTrue(wait_until(lambda: self.part(self.r.id).x == 6.0))
        self.assertEqual(self.ed.doc.wires, [])

    def test_saving_here_does_not_trigger_a_reload(self):
        self.ed.add_wire([[3, 0], [4, 0]])
        self.assertTrue(self.win.save())
        QTest.qWait(700)
        self.assertEqual(self.reloads, 0)

    def test_zoom_and_position_are_kept(self):
        self.look(3, 1, 55)
        before = self.view.mapToScene(self.view.viewport().rect().center())
        self.change_outside(5.0)
        self.assertTrue(wait_until(lambda: self.reloads == 1))
        after = self.view.mapToScene(self.view.viewport().rect().center())
        self.assertAlmostEqual(self.view.transform().m11(), 55.0)
        self.assertLess((after - before).manhattanLength(), 0.1)

    def test_a_deleted_file_is_reported(self):
        import os
        os.remove(self.path)
        self.assertTrue(wait_until(lambda: 'deleted' in self.win.statusBar().currentMessage()))
        self.assertEqual(self.reloads, 0)
        self.assertEqual(len(self.ed.doc.components), 1)


if __name__ == '__main__':
    unittest.main()
