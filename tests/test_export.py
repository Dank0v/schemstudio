''' Print size (SVG), linked figures re-exported on save, export dialog, command line '''
import contextlib
import io
import json
import os
import re
import shutil
import unittest

from schemstudio import build
from schemstudio.__main__ import cli
from schemstudio.dialogs import ExportDialog
from schemstudio.model import Document

from .support import WindowTest, app, example, tmp_path


def svg_size(path: str) -> tuple[float, float]:
    with open(path, encoding='utf-8') as f:
        tag = build._SVG_ROOT.search(f.read()).group(0)
    w = re.search(r'\swidth="([0-9.]+)pt"', tag).group(1)
    h = re.search(r'\sheight="([0-9.]+)pt"', tag).group(1)
    return float(w), float(h)


def load(name: str) -> Document:
    with open(example(name), encoding='utf-8') as f:
        return Document.from_json(f.read())


class PrintSize(unittest.TestCase):
    def test_scaling_changes_only_the_printed_size(self):
        text = ('<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg" width="300pt" '
                'height="100.5pt" viewBox="0 0 300 100.5"><path stroke-width="2"/></svg>')
        out = build.scale_svg(text, 0.5)
        self.assertIn('width="150pt"', out)
        self.assertIn('height="50.25pt"', out)
        self.assertIn('viewBox="0 0 300 100.5"', out)
        self.assertEqual(out.split('>', 2)[2], text.split('>', 2)[2], 'drawing untouched')

    def test_a_viewbox_is_added_when_missing(self):
        out = build.scale_svg('<svg width="100" height="50"><rect/></svg>', 2)
        self.assertIn('viewBox="0 0 100 50"', out)
        self.assertIn('width="200"', out)

    def test_print_pt_sets_the_font_size_on_paper(self):
        doc = load('1_Inverting_amplifier.schem')
        k = 7.0 / doc.settings.fontsize
        for backend in ('matplotlib', 'svg'):
            with self.subTest(backend=backend):
                natural, printed = tmp_path('natural.svg'), tmp_path('printed.svg')
                build.export_file(doc, natural, svg_backend=backend)
                build.export_file(doc, printed, svg_backend=backend, print_pt=7.0)
                (w0, h0), (w1, h1) = svg_size(natural), svg_size(printed)
                self.assertAlmostEqual(w1, w0 * k, delta=0.01)
                self.assertAlmostEqual(h1, h0 * k, delta=0.01)

    def test_print_pt_is_ignored_for_raster_images(self):
        from PIL import Image
        doc = load('1_Inverting_amplifier.schem')
        a, b = tmp_path('a.png'), tmp_path('b.png')
        build.export_file(doc, a, dpi=50)
        build.export_file(doc, b, dpi=50, print_pt=7.0)
        with Image.open(a) as ia, Image.open(b) as ib:
            self.assertEqual(ia.size, ib.size)


class LinkedFigure(WindowTest):
    def setUp(self):
        super().setUp()
        self.add('elm.Resistor', 0, 0)
        self.path = tmp_path('drawing.schem')
        self.fig = os.path.join(os.path.dirname(self.path), 'fig.svg')
        self.ed.save(self.path)

    def test_the_link_is_saved_with_the_drawing_but_not_part_of_undo(self):
        self.ed.set_export_link({'path': self.fig, 'print_pt': 7.0})
        self.assertTrue(self.ed.dirty)
        self.assertNotIn('export', json.loads(self.ed.history.current))
        self.ed.add_wire([[3, 0], [4, 0]])
        self.ed.undo()
        self.assertEqual(self.ed.doc.export, {'path': self.fig, 'print_pt': 7.0})
        self.ed.save()
        self.assertFalse(self.ed.dirty)
        with open(self.path, encoding='utf-8') as f:
            self.assertEqual(json.load(f)['export'], {'path': self.fig, 'print_pt': 7.0})
        self.ed.new()
        self.ed.open(self.path)
        self.assertEqual(self.ed.doc.export['path'], self.fig)
        self.assertFalse(self.ed.dirty)

    def test_every_save_exports_the_figure_again(self):
        self.ed.set_export_link({'path': self.fig, 'print_pt': 7.0})
        report = self.ed.save()
        self.assertEqual(report.figure, self.fig)
        w1, _ = svg_size(self.fig)
        self.ed.add_wire([[3, 0], [9, 0]])
        self.ed.save()
        w2, _ = svg_size(self.fig)
        self.assertGreater(w2, w1)

    def test_the_app_reports_the_updated_figure(self):
        self.ed.set_export_link({'path': self.fig})
        self.assertTrue(self.win.save())
        self.assertIn('updated fig.svg', self.win.statusBar().currentMessage())

    def test_save_as_makes_an_unlinked_copy(self):
        self.ed.set_export_link({'path': self.fig})
        self.ed.save()
        copy_path = os.path.join(os.path.dirname(self.path), 'variant.schem')
        report = self.ed.save(copy_path)
        self.assertEqual(report.unlinked, self.fig)
        self.assertIsNone(report.figure)
        self.assertIsNone(self.ed.doc.export)
        with open(self.path, encoding='utf-8') as f:
            self.assertIn('export', json.load(f), 'the original keeps its link')
        with open(copy_path, encoding='utf-8') as f:
            self.assertNotIn('export', json.load(f))

    def test_a_missing_folder_is_reported_but_the_drawing_is_saved(self):
        self.ed.set_export_link({'path': os.path.join(os.path.dirname(self.path), 'gone', 'f.svg')})
        report = self.ed.save()
        self.assertIn('folder not found', report.error)
        self.assertFalse(self.ed.dirty)

    def test_export_dialog_links_and_remembers(self):
        dlg = ExportDialog(self.ed, self.win)
        dlg.fmt.setCurrentIndex([dlg.fmt.itemData(i) for i in range(dlg.fmt.count())].index('svg'))
        dlg.path.setText(self.fig)
        dlg.print_on.setChecked(True)
        dlg.print_pt.setValue(7.0)
        dlg.link.setChecked(True)
        dlg._export()
        self.assertEqual(self.ed.doc.export['path'], os.path.abspath(self.fig))
        self.assertEqual(self.ed.doc.export['print_pt'], 7.0)
        self.assertTrue(os.path.exists(self.fig))

        again = ExportDialog(self.ed, self.win)          # opens on the linked figure
        app.processEvents()
        self.assertEqual(again.path.text(), os.path.abspath(self.fig))
        self.assertTrue(again.link.isChecked())
        self.assertTrue(again.print_on.isChecked())
        self.assertEqual(again.print_pt.value(), 7.0)
        self.assertIn('scale 0.50', again.print_info.text())
        again.link.setChecked(False)
        again._export()
        self.assertIsNone(self.ed.doc.export, 'unticking unlinks')


class CommandLine(unittest.TestCase):
    def run_cli(self, *args) -> int:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return cli(['export', *args])

    def linked_copy(self, link: dict) -> str:
        path = tmp_path('drawing.schem')
        shutil.copy(example('1_Inverting_amplifier.schem'), path)
        with open(path, encoding='utf-8') as f:
            d = json.load(f)
        d['export'] = link
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(d, f)
        return path

    def test_export_without_an_output_updates_the_linked_figure(self):
        natural = tmp_path('natural.svg')
        self.assertEqual(self.run_cli(example('1_Inverting_amplifier.schem'), natural), 0)
        path = self.linked_copy({'path': 'fig/linked.svg', 'print_pt': 7.0})   # relative path
        os.mkdir(os.path.join(os.path.dirname(path), 'fig'))
        self.assertEqual(self.run_cli(path), 0)
        fig = os.path.join(os.path.dirname(path), 'fig', 'linked.svg')
        k = 7.0 / load('1_Inverting_amplifier.schem').settings.fontsize
        self.assertAlmostEqual(svg_size(fig)[0], svg_size(natural)[0] * k, delta=0.01)

    def test_print_pt_option(self):
        natural, printed = tmp_path('n.svg'), tmp_path('p.svg')
        drawing = example('1_Inverting_amplifier.schem')
        self.run_cli(drawing, natural)
        self.assertEqual(self.run_cli(drawing, printed, '--print-pt', '7'), 0)
        k = 7.0 / load('1_Inverting_amplifier.schem').settings.fontsize
        self.assertAlmostEqual(svg_size(printed)[0], svg_size(natural)[0] * k, delta=0.01)

    def test_no_output_and_no_link_is_an_error(self):
        self.assertEqual(self.run_cli(example('1_Inverting_amplifier.schem')), 2)


if __name__ == '__main__':
    unittest.main()
