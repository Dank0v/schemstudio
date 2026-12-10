''' Connection check: near misses, loose wire ends, unconnected parts, nets '''
import os
import unittest

from .support import EXAMPLES, WindowTest, app, example


class NearMisses(WindowTest):
    def gap_drawing(self):
        ''' Vdd - wire - Ground, the Ground 0.00025 left of the wire end (as in a real drawing) '''
        self.add('elm.Vdd', 0.01525, -2.01525)
        self.ed.add_wire([[0.01525, -2.01525], [0.01525, -2.5]])
        return self.add('elm.Ground', 0.015, -2.5)

    def test_a_near_miss_is_found(self):
        self.gap_drawing()
        self.assertEqual([i.kind for i in self.ed.issues], ['gap'])
        self.assertIn('Ground', self.ed.issues[0].text)

    def test_closing_the_gap_moves_the_part_in_one_undo_step(self):
        gnd = self.gap_drawing()
        self.assertEqual(self.ed.fix_connections(), 1)
        self.assertEqual(self.ed.issues, [])
        self.assertAlmostEqual(self.part(gnd.id).x, 0.01525, places=12)
        self.ed.undo()
        self.assertEqual([i.kind for i in self.ed.issues], ['gap'])

    def test_check_connections_dialog(self):
        gnd = self.gap_drawing()
        self.win._check_connections()
        app.processEvents()
        dlg = self.win._conn_dialog
        self.assertEqual(dlg.list.count(), 1)
        self.assertTrue(dlg.fix_btn.isEnabled())
        dlg.list.setCurrentRow(0)
        app.processEvents()
        self.assertIn(gnd.id, self.ed.selection, 'clicking a problem selects what is involved')
        dlg.fix_btn.click()
        app.processEvents()
        self.assertEqual(dlg.list.count(), 0)
        self.assertFalse(dlg.fix_btn.isEnabled())
        dlg.close()


class Unconnected(WindowTest):
    def test_loose_ends_and_open_pins(self):
        self.add('elm.Resistor', 0, 0)
        self.ed.add_wire([[3, 0], [5, 0]])                # joined at R1.end, loose at (5, 0)
        self.ed.add_wire([[0, 2], [2, 2]], arrow='->')    # the arrow end is meant to be free
        found = sorted((i.kind, i.text) for i in self.ed.issues)
        self.assertEqual(found, [('loose', 'Loose wire end at (0, 2)'),
                                 ('loose', 'Loose wire end at (5, 0)'),
                                 ('open', 'R1.start is not connected')])

    def test_a_part_connected_to_nothing_is_outlined_once(self):
        op = self.add('elm.Opamp', 0, 0)                  # 9 anchors: one outline, not 9 squares
        self.assertEqual(len(self.ed.issues), 1)
        issue = self.ed.issues[0]
        self.assertEqual((issue.kind, issue.outline, issue.marks), ('open', op.id, []))

    def test_a_partly_wired_part_is_fine(self):
        op = self.add('elm.Opamp', 0, 0)
        out = self.pins(op)['out']
        self.ed.add_wire([list(out), [out[0] + 1, out[1]]])
        self.assertEqual([i.kind for i in self.ed.issues], ['loose'])

    def test_the_examples_have_no_problems(self):
        for name in sorted(os.listdir(EXAMPLES)):
            with self.subTest(example=name):
                self.ed.open(example(name))
                self.assertEqual([i.text for i in self.ed.issues], [])


class NetHighlight(WindowTest):
    def test_selecting_a_wire_highlights_its_net(self):
        self.ed.open(example('1_Inverting_amplifier.schem'))
        wid = next(w.id for w in self.ed.doc.wires if self.ed.net_of_wire(w.id).pins)
        net = self.ed.net_of_wire(wid)
        self.ed.set_selection([wid])
        app.processEvents()
        lit = {w for w, item in self.view.wire_items.items() if item.net_hl}
        self.assertEqual(lit, set(net.wires))
        self.assertTrue(any(m.startswith('Net:') for m in self.messages), self.messages)
        self.ed.set_selection([])
        app.processEvents()
        self.assertFalse(any(item.net_hl for item in self.view.wire_items.values()))
        self.assertEqual(self.view._net_pins, [])


if __name__ == '__main__':
    unittest.main()
