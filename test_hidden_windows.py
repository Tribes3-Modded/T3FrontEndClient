"""FIX(test-windows-hidden) #825: no unit test opens a window on the screen."""
import hidden_windows
import ast
import os
from pathlib import Path
from threading import Thread
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent


def imported(source, top_only=False):
    """The module names a Python source imports, anywhere or only at its top level."""
    tree = ast.parse(source)
    names = set()
    for node in tree.body if top_only else ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split('.')[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split('.')[0])
    return names


def opens_windows(source):
    """Whether a module of the Starter uses tkinter or makes a Windows window or message box itself."""
    return 'tkinter' in imported(source) or 'CreateWindowEx' in source or 'MessageBox' in source


def unguarded(sources):
    """The test modules of {file name: source} that can build a window but don't import hidden_windows at the top."""
    windows = {'tkinter'} | {name[:-3] for name, source in sources.items()
                             if not name.startswith('test_') and opens_windows(source)} - {'hidden_windows'}
    return sorted(name for name, source in sources.items() if name.startswith('test_')
                  and imported(source) & windows and 'hidden_windows' not in imported(source, top_only=True))


class EveryModuleTests(unittest.TestCase):
    def test_guard_every_module_that_can_build_a_window_hides_it(self):
        sources = {path.name: path.read_text(encoding='utf-8-sig') for path in ROOT.glob('*.py')}
        self.assertEqual(unguarded(sources), [], 'add "import hidden_windows" at the top of these files')

    def test_the_guard_finds_a_window_module_and_a_late_import(self):
        sources = {'app.py': 'def run():\n import tkinter', 'plain.py': 'import os', 'box.py': 'user.MessageBoxW(None)',
                   'test_a.py': 'import app', 'test_b.py': 'def f():\n import hidden_windows, tkinter',
                   'test_c.py': 'import hidden_windows\nfrom app import run', 'test_d.py': 'import plain', 'test_e.py': 'import box'}
        self.assertEqual(unguarded(sources), ['test_a.py', 'test_b.py', 'test_e.py'])


@unittest.skipUnless(os.name == 'nt', 'A hidden desktop exists only on Windows')
class HiddenDesktopTests(unittest.TestCase):
    def test_guard_an_open_window_and_its_dialog_never_reach_the_screen(self):
        import tkinter as tk
        # Before any window exists, so that this test can never show one itself.
        self.assertEqual(hidden_windows.thread_desktop(), hidden_windows.NAME)
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.title('Hidden test window')
        dialog = tk.Toplevel(root)
        dialog.title('Hidden test dialog')
        root.update()
        self.assertTrue(root.winfo_viewable() and dialog.winfo_viewable())
        self.assertLessEqual({'Hidden test window', 'Hidden test dialog'},
                             set(hidden_windows.shown_windows(hidden_windows.NAME)))
        self.assertEqual(hidden_windows.shown_windows(), [])

    def test_guard_a_window_of_another_thread_is_hidden_too(self):
        import tkinter as tk
        seen = []

        def build():
            with patch.object(hidden_windows, 'make_window', lambda *_: seen.append(hidden_windows.thread_desktop())):
                tk.Tk.__init__(object())

        thread = Thread(target=build)
        thread.start()
        thread.join()
        self.assertEqual(seen, [hidden_windows.NAME])

    def test_guard_a_window_that_cannot_be_hidden_is_refused(self):
        import tkinter as tk
        with patch.object(hidden_windows, 'thread_desktop', return_value='Default'), \
                patch.object(hidden_windows, 'DESKTOP', None), \
                patch.object(hidden_windows, 'make_window') as made, self.assertRaisesRegex(RuntimeError, '#825'):
            tk.Tk()
        made.assert_not_called()


if __name__ == '__main__':
    unittest.main()
