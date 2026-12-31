"""FIX(starter-window-look) #811: windows opened beside the Starter share the Lobby mutators look."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import sys
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

import test_desktop_launcher
from boundary_controls import BoundaryDialog, GameplayDialog, gameplay_sections
from desktop_launcher import ACCENT, BG, ERROR_COLOR, NOTE_COLOR, PANEL, TEXT, ask_text, ask_yes_no, show_message
from test_gameplay_controls import CAPS, DEEP, EMPTY, SAMPLE, STATIONS, GameplayLobby

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'experimental/direct-hosting/src'))
DARK = {BG, PANEL}


def tree(widget):
    yield widget
    for child in widget.winfo_children():
        yield from tree(child)


class WindowLookTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def check(self, window):
        """Nothing keeps the system's own background, and every plain ttk control has a named style."""
        for widget in tree(window):
            with self.subTest(widget=f'{widget.winfo_class()} {widget}'):
                if isinstance(widget, ttk.Widget):
                    self.assertIn('Mutators.', str(widget.cget('style')))
                elif widget.winfo_class() in ('Toplevel', 'Frame', 'Canvas', 'Label', 'Checkbutton'):
                    self.assertIn(widget.cget('bg'), DARK)
                elif isinstance(widget, tk.Button):
                    self.assertIn(widget.cget('bg'), (ACCENT, '#263e52'))
                if widget.winfo_class() == 'Label':
                    self.assertNotIn(widget.cget('fg'), ('SystemButtonText', 'black', '#000000'))

    def texts(self, window, color):
        return [w.cget('text') for w in tree(window) if w.winfo_class() == 'Label' and w.cget('fg') == color]

    def test_the_settings_windows_are_dark_and_hold_no_empty_line(self):
        gameplay = GameplayDialog(self.root, [STATIONS, SAMPLE, DEEP], {'sample_drag': 1}, lambda _: None, {})
        for dialog, field in ((gameplay, 'vehicle_empty_seconds'), (BoundaryDialog(self.root, None, None, lambda _: None), 'grace_s')):
            with self.subTest(window=dialog.window.title()):
                self.check(dialog.window)
                error = next(w for w in dialog.window.winfo_children() if w.winfo_class() == 'Label' and w.cget('fg') == ERROR_COLOR)
                self.assertFalse(error.winfo_manager())
                dialog.fields[field].set('99999')
                dialog.submit()
                self.assertTrue(error.winfo_manager())
                self.assertTrue(error.cget('text'))
                dialog.error.set('')
                self.assertFalse(error.winfo_manager())
        self.assertIn('Sample', self.texts(gameplay.window, ACCENT))
        self.assertTrue(any('Not used' in text for text in self.texts(gameplay.window, NOTE_COLOR)))

    def answer(self, press, call):
        seen = []

        def act():
            window = next(w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel))
            self.check(window)
            seen.append(window)
            press(window)
            if window.winfo_exists():
                window.destroy()
        self.root.after(50, act)
        result = call()
        self.assertTrue(seen)
        return result

    def button(self, window, text):
        return next(w for w in tree(window) if isinstance(w, tk.Button) and w.cget('text') == text)

    def test_questions_and_messages_share_the_look_and_closing_means_no(self):
        def ask():
            return ask_yes_no('Title', 'Text', parent=self.root)
        self.assertIs(self.answer(lambda w: self.button(w, 'Yes').invoke(), ask), True)
        self.assertIs(self.answer(lambda w: self.button(w, 'No').invoke(), ask), False)
        self.assertIs(self.answer(lambda w: self.root.tk.call(*self.root.tk.splitlist(w.protocol('WM_DELETE_WINDOW'))), ask), False)
        self.assertIs(self.answer(lambda w: w.destroy(), ask), False)  # the Starter closed meanwhile

        with patch.object(tk.Toplevel, 'grab_set', side_effect=tk.TclError('grab failed: another application has grab')):
            self.assertIs(self.answer(lambda w: self.button(w, 'Yes').invoke(), ask), True)

        def write(text, button):
            def press(window):
                next(w for w in tree(window) if isinstance(w, tk.Entry)).insert(0, text)
                self.button(window, button).invoke()
            return lambda: self.answer(press, lambda: ask_text('Title', 'Text', parent=self.root))
        self.assertEqual(write('Lag', 'OK')(), 'Lag')
        self.assertEqual(write('', 'OK')(), '')
        self.assertIsNone(write('Lag', 'Cancel')())
        self.assertIsNone(self.answer(lambda w: self.button(w, 'OK').invoke(),
                                      lambda: show_message('Title', 'Text', parent=self.root)))

    @unittest.skipUnless(sys.platform == 'win32', 'Uses Windows virtual key codes')
    def test_the_push_to_talk_window_is_dark(self):
        from direct_client import choose_proximity_key
        choose_proximity_key(self.root, lambda _: None)
        self.check(next(w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)))

    def test_no_running_window_goes_back_to_the_plain_look(self):
        for name in ('desktop_launcher.py', 'skin_studio.py', 'boundary_controls.py'):
            text = (ROOT / name).read_text(encoding='utf-8')
            for plain in ('messagebox', 'simpledialog', 'ttk.Frame(', 'ttk.Label('):
                self.assertNotIn(plain, text, name)
        linux = (ROOT / 'ubuntu_starter.py').read_text(encoding='utf-8')
        self.assertIn("themed_window(window, 'Steam Setup')", linux)
        self.assertNotIn('messagebox.showinfo', linux)


class SectionTests(unittest.TestCase):
    setUp = test_desktop_launcher.DesktopTest.setUp
    new_mutator_starter = test_desktop_launcher.DesktopTest.new_mutator_starter
    wait_for_mutator_response = test_desktop_launcher.DesktopTest.wait_for_mutator_response

    def test_the_lobby_names_the_hosts_sections(self):
        self.assertEqual(gameplay_sections([]), '')
        self.assertEqual(gameplay_sections([EMPTY, SAMPLE, EMPTY]), 'Settings for: Vehicles, Sample')
        many = [dict(SAMPLE, section=f'Part {n}') for n in range(10)]
        self.assertTrue(gameplay_sections(many).endswith('Part 7, and 2 more'))
        lobby = GameplayLobby(**CAPS)
        app = self.new_mutator_starter(lobby)
        app.render(lobby.create('One'))
        self.assertEqual(app.gameplay_sections.get(), 'Settings for: Vehicles, Sample')
        self.assertIn(str(app.gameplay_sections), [str(w.cget('textvariable')) for w in app.gameplay_row.winfo_children()
                                                   if w.winfo_class() == 'Label'])


if __name__ == '__main__':
    unittest.main()
