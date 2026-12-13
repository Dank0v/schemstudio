''' A typo in a $math$ label no longer stops an export: the label is drawn as plain text
    (as the sheet shows it), the export names the part, and the label field turns red.
    An & in a text (S&H, R&D) exports as typed.
'''
import contextlib
import io
import json
import os
import unittest

from PySide6.QtWidgets import QCheckBox

from schemstudio import build
from schemstudio.__main__ import cli
from schemstudio.dialogs import ExportDialog
from schemstudio.model import Document
from schemstudio.render import make_component

from .support import WindowTest, app, example, tmp_path

WARNING = 'U1: math error in label "$R_{1$" (missing }), drawn as plain text'


def amplifier(label: str) -> Document:
    ''' The inverting amplifier example with the opamp's label replaced '''
    with open(example('1_Inverting_amplifier.schem'), encoding='utf-8') as f:
        doc = Document.from_json(f.read())
    op = next(c for c in doc.components if c.name == 'U1')
    op.labels[0]['text'] = label
    return doc


def saved(doc: Document, name: str = 'drawing.schem') -> str:
    path = tmp_path(name)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(doc.to_json())
    return path


class MathErrors(unittest.TestCase):
    def test_the_message_says_what_is_wrong(self):
        cases = {r'$R_{1$': 'missing }', r'$\alph$': r'Unknown symbol: \alph',
                 r'$\left( x$': r'\left without \right', r'$x^2^3$': 'Double superscript',
                 r'$V_{out$ and $\Omega$': 'missing }'}
        for text, msg in cases.items():
            with self.subTest(text=text):
                self.assertEqual(build.math_error(text), msg)

    def test_good_math_and_plain_text_pass(self):
        for text in (r'$R_1$', r'10k$\Omega$', r'$V_{\mathrm{out}}$', 'R1', r'\$5', 'a $ b',
                     'S&H', ''):
            with self.subTest(text=text):
                self.assertIsNone(build.math_error(text))

    def test_lines_and_spread_parts_are_checked_one_by_one(self):
        self.assertEqual(build.math_error('$R_1$\n$R_{2$'), 'missing }')
        self.assertEqual(build.plain_text('$R_1$\n$R_{2$'), '$R_1$\nR_{2', 'the good line stays math')
        self.assertIsNone(build.label_error('+;$v_o$;-', split=True))
        self.assertEqual(build.label_error('+;$v_{o$;-', split=True), 'missing }')
        self.assertEqual(build.label_error('$a;^$', split=False), 'something is missing at the end')
        self.assertIsNone(build.label_error('$a;^$', split=True), 'two plain parts')


class Export(unittest.TestCase):
    def test_a_broken_label_is_drawn_as_plain_text_and_named(self):
        doc = amplifier(r'$R_{1$')
        for name in ('fig.svg', 'fig.png', 'fig.pdf'):
            with self.subTest(name=name):
                out = tmp_path(name)
                report = build.export_file(doc, out, dpi=50)
                self.assertGreater(os.path.getsize(out), 0)
                self.assertEqual(report.errors, {})
                self.assertEqual(report.warnings, [WARNING])

    def test_schemdraws_own_svg_too(self):
        for mode in ('path', 'text'):
            with self.subTest(mode=mode):
                report = build.export_file(amplifier(r'$\frac{a}$'), tmp_path('f.svg'),
                                           svg_backend='svg', svg_text=mode)
                self.assertEqual(len(report.warnings), 1)
                self.assertTrue(report.warnings[0].startswith('U1: math error in label'))

    def test_an_ampersand_exports_as_typed(self):
        ''' schemdraw measures every text with ziamath, which failed on any & '''
        for backend, mode in (('matplotlib', 'path'), ('svg', 'path'), ('svg', 'text')):
            with self.subTest(backend=backend, mode=mode):
                out = tmp_path('f.svg')
                report = build.export_file(amplifier('S&H $C_{in}$'), out, svg_backend=backend,
                                           svg_text=mode)
                self.assertEqual(report.warnings, [])
        with open(out, encoding='utf-8') as f:            # SVG text mode: real, escaped text
            self.assertIn('S&amp;H', f.read())

    def test_other_texts_of_a_part_are_covered(self):
        ''' IC pin names are not labels; the check of every placed element catches them '''
        doc = Document()
        ic = make_component(doc, 'elm.Ic', 0, 0)
        ic.params['pins'][0]['name'] = r'$\frac{a}$'      # both renderers reject it
        ic.params['pins'][1]['name'] = 'R&W'
        doc.components.append(ic)
        for backend in ('matplotlib', 'svg'):
            with self.subTest(backend=backend):
                report = build.export_file(doc, tmp_path('ic.svg'), svg_backend=backend)
                self.assertEqual(len(report.warnings), 1)
                self.assertIn(r'"$\frac{a}$"', report.warnings[0])
                self.assertTrue(report.warnings[0].startswith(f'{ic.name}: math error in text'))

    def test_the_python_code_has_the_plain_text_and_says_what_to_fix(self):
        code = build.generate_code(amplifier(r'$R_{1$'))
        self.assertIn(".label('R_{1')", code)
        self.assertIn(f'#   {WARNING}', code)

    def test_the_command_line_warns(self):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            self.assertEqual(cli(['export', saved(amplifier(r'$R_{1$')), tmp_path('f.svg')]), 0)
        self.assertIn(f'warning: {WARNING}', err.getvalue())


class InTheApp(WindowTest):
    def label_field(self, cid: str):
        self.ed.set_selection([cid])
        self.win.inspector.update_view(immediate=True)
        app.processEvents()
        return self.win.inspector._first_label

    def test_the_label_field_is_red_while_the_math_is_wrong(self):
        r = self.add('elm.Resistor', 0, 0)
        field = self.label_field(r.id)
        self.assertEqual(field.text(), '$R_1$')
        self.assertFalse(field.property('mathError'))
        field.setText('$R_{1$')                              # while typing, before Enter
        self.assertTrue(field.property('mathError'))
        self.assertIn('Math error: missing }', field.toolTip())
        field.setText('$R_{1}$')
        self.assertFalse(field.property('mathError'))
        self.assertFalse(field.toolTip().startswith('Math error'))

    def test_spreading_the_parts_is_taken_into_account(self):
        r = self.add('elm.Resistor', 0, 0)
        field = self.label_field(r.id)
        field.setText('$a;^$')
        field.editingFinished.emit()
        app.processEvents()
        self.assertTrue(field.property('mathError'))
        spread = next(b for b in self.win.inspector.widget().findChildren(QCheckBox)
                      if b.text() == 'spread ; items')
        spread.click()                                       # "$a" and "^$": plain text
        app.processEvents()
        self.assertFalse(field.property('mathError'))

    def test_the_export_dialog_names_the_part(self):
        self.ed.open(saved(amplifier(r'$R_{1$')))
        dlg = ExportDialog(self.ed, self.win)
        shown = []
        dlg._show_warnings = lambda path, warnings: shown.append(warnings)
        dlg.fmt.setCurrentIndex([dlg.fmt.itemData(i) for i in range(dlg.fmt.count())].index('svg'))
        out = tmp_path('fig.svg')
        dlg.path.setText(out)
        dlg._export()
        self.assertTrue(os.path.exists(out))
        self.assertEqual(shown, [[WARNING]])

    def test_saving_a_linked_drawing_reports_it(self):
        path = saved(amplifier(r'$R_{1$'))
        self.win.open_file(path)
        self.ed.set_export_link({'path': os.path.join(os.path.dirname(path), 'fig.svg')})
        self.assertTrue(self.win.save())
        msg = self.win.statusBar().currentMessage()
        self.assertIn('updated fig.svg', msg)
        self.assertIn(WARNING, msg)

    def test_saving_takes_text_typed_without_enter(self):
        r = self.add('elm.Resistor', 0, 0)
        path = tmp_path('drawing.schem')
        self.ed.save(path)
        self.win.activateWindow()
        field = self.label_field(r.id)
        field.setFocus()
        app.processEvents()
        field.setText('typed')                               # no Enter, focus stays
        self.assertTrue(self.win.save())
        with open(path, encoding='utf-8') as f:
            self.assertEqual(json.load(f)['components'][0]['labels'][0]['text'], 'typed')
        self.assertFalse(self.ed.dirty)


if __name__ == '__main__':
    unittest.main()
