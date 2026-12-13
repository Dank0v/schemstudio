''' Files are replaced in one step (a failed save or export leaves the old file), drawings
    with unsaved changes are autosaved, and after a crash they are offered back
'''
import os
import stat
import subprocess
import sys
import unittest
from unittest import mock

from schemstudio import autosave, build
from schemstudio.model import Document

from .support import MainWindow, WindowTest, app, example, tmp_path

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(path: str) -> str:
    with open(path, encoding='utf-8') as f:
        return f.read()


class AtomicSave(WindowTest):
    def setUp(self):
        super().setUp()
        self.add('elm.Resistor', 0, 0)
        self.path = tmp_path('drawing.schem')
        self.ed.save(self.path)
        self.before = read(self.path)
        self.ed.add_wire([[3, 0], [5, 0]])

    def folder(self) -> list:
        return sorted(os.listdir(os.path.dirname(self.path)))

    def test_a_failed_save_leaves_the_old_file(self):
        with mock.patch('schemstudio.fileio.os.fsync', side_effect=OSError(28, 'No space left')):
            with self.assertRaises(OSError):
                self.ed.save()
        self.assertEqual(read(self.path), self.before)
        self.assertEqual(self.folder(), ['drawing.schem'], 'no half-written file left behind')
        self.assertTrue(self.ed.dirty)
        self.ed.save()
        self.assertIn('"wires"', read(self.path))
        self.assertEqual(self.folder(), ['drawing.schem'])

    @unittest.skipIf(os.name == 'nt', 'symbolic links and modes are POSIX')
    def test_a_link_stays_a_link(self):
        link = os.path.join(os.path.dirname(self.path), 'link.schem')
        os.symlink(self.path, link)
        self.ed.save(link)
        self.assertTrue(os.path.islink(link))
        self.assertEqual(Document.from_json(read(self.path)).wires[0].points, [[3, 0], [5, 0]])

    @unittest.skipIf(os.name == 'nt', 'symbolic links and modes are POSIX')
    def test_permissions_are_kept(self):
        os.chmod(self.path, 0o640)
        self.ed.save()
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o640)


class AtomicExport(unittest.TestCase):
    def test_a_failed_export_leaves_the_old_figure(self):
        with open(example('1_Inverting_amplifier.schem'), encoding='utf-8') as f:
            doc = Document.from_json(f.read())
        out = tmp_path('fig.svg')
        build.export_file(doc, out)
        before = read(out)

        def half_written(_drawing, fname, **_kw):
            with open(fname, 'w', encoding='utf-8') as f:
                f.write('<svg')
            raise OSError(28, 'No space left')
        with mock.patch('schemdraw.Drawing.save', half_written):
            with self.assertRaises(OSError):
                build.export_file(doc, out)
        self.assertEqual(read(out), before)
        self.assertEqual(os.listdir(os.path.dirname(out)), ['fig.svg'])


class Autosave(WindowTest):
    def copies(self) -> list:
        d = self.win._session.dir
        return sorted(f for f in os.listdir(d) if f != 'lock') if os.path.isdir(d) else []

    def test_unsaved_changes_are_copied_until_saved(self):
        self.win._autosave_now()
        self.assertEqual(self.copies(), [], 'nothing to keep yet')
        self.add('elm.Resistor', 0, 0)
        self.win._autosave_now()
        key = self.win.tab.key
        self.assertEqual(self.copies(), [f'{key}.json', f'{key}.schem'])
        copy = Document.from_json(read(os.path.join(self.win._session.dir, key + '.schem')))
        self.assertEqual([c.type for c in copy.components], ['elm.Resistor'])
        self.ed.path = tmp_path('drawing.schem')
        self.assertTrue(self.win.save())
        self.assertEqual(self.copies(), [], 'saved: the copy goes')

    def test_a_drawing_saved_another_way_loses_its_copy_at_the_next_round(self):
        self.add('elm.Resistor', 0, 0)
        self.win._autosave_now()
        self.ed.save(tmp_path('drawing.schem'))
        self.win._autosave_now()
        self.assertEqual(self.copies(), [])

    def test_a_normal_close_leaves_nothing(self):
        self.add('elm.Resistor', 0, 0)
        self.win._autosave_now()
        self.assertTrue(os.path.isdir(self.win._session.dir))
        self.win._end_session()
        self.assertFalse(os.path.exists(self.win._session.dir))

    def test_a_running_window_is_never_recovered(self):
        self.add('elm.Resistor', 0, 0)
        self.win._autosave_now()
        found = autosave.Orphans()
        self.assertEqual(found.items, [], 'its folder is locked by a running SchemStudio')
        found.keep()


class Recovery(WindowTest):
    def crash(self, path=None, title='amplifier.schem') -> None:
        ''' Another SchemStudio autosaves a drawing and is killed '''
        code = (
            'import os\n'
            'from schemstudio import autosave\n'
            f'text = open({example("1_Inverting_amplifier.schem")!r}, encoding="utf-8").read()\n'
            f'autosave.Session({autosave.ROOT!r}).write("tab1", text, {path!r}, {title!r})\n'
            'os._exit(1)\n')
        subprocess.run([sys.executable, '-c', code], cwd=REPO, timeout=120, check=False,
                       capture_output=True)

    def tearDown(self):
        leftover = autosave.Orphans()
        leftover.discard()
        super().tearDown()

    def test_a_crashed_session_is_offered_at_start(self):
        path = tmp_path('amplifier.schem')
        self.crash(path)
        win = MainWindow()
        asked = []
        win._ask_recover = lambda items: asked.append(items) or 'recover'
        try:
            app.processEvents()                    # the question comes once the window is up
            self.assertEqual([(it.title, it.path) for it in asked[0]], [('amplifier.schem', path)])
            ed = win.editor
            self.assertEqual(ed.path, path, 'saving writes it where it belongs')
            self.assertTrue(ed.dirty)
            original = Document.from_json(read(example('1_Inverting_amplifier.schem')))
            self.assertEqual(len(ed.doc.components), len(original.components))
            self.assertEqual(win.tabs.count(), 1, 'went into the empty first tab')
            self.assertEqual(autosave.Orphans().items, [], 'the old folder is gone')
            self.assertTrue(os.path.exists(os.path.join(win._session.dir, win.tab.key + '.schem')),
                            'and the drawing is safe again in the new session')
        finally:
            win._end_session()
            win.hide()
            win.deleteLater()

    def test_an_unsaved_drawing_comes_back_untitled(self):
        self.add('elm.Resistor', 0, 0)                 # this tab is in use: a new one opens
        self.crash(None, 'untitled 2')
        self.win._ask_recover = lambda items: 'recover'
        self.win._offer_recovery()
        self.assertEqual(self.win.tabs.count(), 2)
        self.assertEqual(self.win.tab.title(), 'untitled 2 (recovered)')
        self.assertIsNone(self.win.editor.path)

    def test_not_now_keeps_them_and_discard_deletes_them(self):
        self.crash()
        self.win._ask_recover = lambda items: 'keep'
        self.win._offer_recovery()
        found = autosave.Orphans()
        self.assertEqual(len(found.items), 1)
        found.keep()
        self.win._ask_recover = lambda items: 'discard'
        self.win._offer_recovery()
        self.assertEqual(autosave.Orphans().items, [])
        self.assertEqual(self.win.tabs.count(), 1)


if __name__ == '__main__':
    unittest.main()
