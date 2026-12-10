''' Moving and placing: pins snap onto pins and wire ends, alignment guides, Alt for a quarter
    grid, Shift+drag on a wire
'''
import math
import unittest

from PySide6.QtCore import QEvent, QPointF, Qt

from .support import WindowTest, app


class WireDrag(WindowTest):
    def test_shift_drag_moves_the_whole_selected_wire(self):
        self.ed.add_wire([[0, 0], [3, 0]])
        wid = self.ed.doc.wires[0].id
        self.ed.set_selection([wid])
        self.drag(1.5, 0, 1.5, 2, mods=Qt.ShiftModifier)
        self.assertEqual(self.ed.doc.wires[0].points, [[0.0, 2.0], [3.0, 2.0]])
        self.assertEqual(self.ed.selection, [wid])

    def test_shift_click_without_dragging_deselects(self):
        self.ed.add_wire([[0, 0], [3, 0]])
        self.ed.set_selection([self.ed.doc.wires[0].id])
        self.mouse(QEvent.MouseButtonPress, 1.5, 0, Qt.ShiftModifier)
        self.mouse(QEvent.MouseButtonRelease, 1.5, 0, Qt.ShiftModifier)
        app.processEvents()
        self.assertEqual(self.ed.selection, [])


class MovingParts(WindowTest):
    def test_a_moved_pin_snaps_onto_a_nearby_pin(self):
        op = self.add('elm.Opamp', 0, 0)
        fet = self.add('elm.NFet', 6, 3)
        out, pf = self.pins(op)['out'], self.pins(fet)
        self.ed.set_selection([fet.id])
        # drop the gate a little off the opamp output (off grid in x: 2.1651)
        dx = out[0] + 0.05 - pf['gate'][0]
        dy = out[1] + 0.04 - pf['gate'][1]
        sx, sy = pf['source']                       # grab the part on a pin
        self.drag(sx, sy, sx + dx, sy + dy)
        self.assertAlmostEqual(math.dist(self.pins(fet)['gate'], out), 0.0, places=9)

    def test_a_moved_part_lines_up_with_an_off_grid_pin(self):
        op = self.add('elm.Opamp', 0, 0)            # output at y = -0.625, between grid lines
        r = self.add('elm.Resistor', 6, 2)
        out_y = self.pins(op)['out'][1]
        sx, sy = self.pins(r)['start']
        self.ed.set_selection([r.id])
        self.mouse(QEvent.MouseButtonPress, sx + 1.5, sy)
        self.mouse(QEvent.MouseMove, sx + 1.5, sy - 1)
        self.mouse(QEvent.MouseMove, sx + 1.5, out_y + 0.06)    # 2.4 px from the line
        guides = list(self.view._guides)
        self.mouse(QEvent.MouseButtonRelease, sx + 1.5, out_y + 0.06)
        self.assertAlmostEqual(self.pins(self.part(r.id))['start'][1], out_y, places=9)
        self.assertEqual(len(guides), 1, 'a guide is shown while dragging')

    def test_away_from_other_pins_a_move_is_whole_grid_steps(self):
        r = self.add('elm.Resistor', 0, 0)
        self.ed.set_selection([r.id])
        self.drag(1.5, 0, 1.5, 1.1)
        self.assertAlmostEqual(self.part(r.id).y, 1.0)

    def test_alt_moves_in_quarter_grid_steps(self):
        r = self.add('elm.Resistor', 0, 0)
        self.ed.set_selection([r.id])
        self.drag(1.5, 0, 1.5, 0.13, mods=Qt.AltModifier)
        self.assertAlmostEqual(self.part(r.id).y, 0.125)
        self.drag(1.5, 0.125, 1.5, 0.29)
        self.assertAlmostEqual(self.part(r.id).y, 0.125, msg='without Alt: whole 0.5 steps')
        self.ed.set_selection([r.id])
        self.key(Qt.Key_Up, Qt.AltModifier)
        self.assertAlmostEqual(self.part(r.id).y, 0.25)


class Placing(WindowTest):
    def test_placing_snaps_onto_an_off_grid_wire_end(self):
        self.ed.add_wire([[0.01525, -2.01525], [0.01525, -2.5]])
        self.view.start_element('elm.Ground')
        x, y = self.view._place_position(QPointF(0.01525 + 0.05, 2.5))
        self.assertAlmostEqual(x, 0.01525, places=9)
        self.assertAlmostEqual(y, -2.5, places=9)

    def test_a_wire_point_lines_up_with_an_off_grid_pin(self):
        op = self.add('elm.Opamp', 0, 0)
        out_y = self.pins(op)['out'][1]
        self.view.set_mode('wire')
        target = self.view.snap_target(QPointF(5.0, -(out_y + 0.05)))
        self.assertAlmostEqual(target[1], out_y, places=9)
        self.assertTrue(self.view._guides)
        self.view.set_mode('select')
        self.assertEqual(self.view._guides, [], 'guides go away with the tool')


if __name__ == '__main__':
    unittest.main()
