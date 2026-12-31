"""The Starter can be left from its own menu (#1084): an Exit entry in the classic window, the Exit in the game menu."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import gc
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import desktop_launcher
from desktop_launcher import Desktop
import test_desktop_launcher as base

HERE = Path(__file__).resolve().parent


class StarterExitTest(unittest.TestCase):
    def setUp(self):
        profile = TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        local = patch('desktop_launcher.local_directory', return_value=Path(profile.name))
        local.start()
        self.addCleanup(local.stop)

    def desktop(self, *, embedded=False):
        root = tk.Tk()
        root.withdraw()
        if embedded:
            root._phoenix_embedded = True
        app = Desktop(root, base.FakeLobby(), lambda _: base.FakeGame())
        self.addCleanup(gc.collect)
        self.addCleanup(self.end, app)
        return app

    @staticmethod
    def end(app):
        """Close like the existing Desktop tests: Desktop.close destroys the root itself."""
        if not app.closing:
            app.game = app.local_host = None  # the test's stand-ins have no stop()
            app.close()
        if getattr(app, 'close_worker', None) is not None:
            app.close_worker.join(timeout=2)

    def test_the_classic_window_ends_its_menu_with_exit(self):
        """Guard for starter-exit-entry: Exit stays the lowest entry, also after Armor and Settings are added."""
        app = self.desktop()
        self.assertEqual(app.exit_nav.cget('text'), 'Exit Starter')
        tk.Button(app.sidebar, text='Armor').pack(fill='x')  # as the Direct client adds it later
        bottom = [widget for widget in app.sidebar.pack_slaves() if widget.pack_info()['side'] == 'bottom']
        self.assertIs(bottom[0], app.exit_nav, 'the first widget packed to the bottom edge is the lowest')
        self.assertNotIn('lobby', app.exit_nav.cget('text').lower())  # never confused with "Exit lobby"

    def test_the_game_menu_view_gets_no_second_exit(self):
        self.assertIsNone(self.desktop(embedded=True).exit_nav)

    def test_exit_with_nothing_running_closes_like_the_window_x(self):
        app = self.desktop()
        app.room, app.game = None, None
        with patch.object(app, 'close') as close, patch.object(desktop_launcher, 'ask_yes_no') as ask:
            app.exit_nav.invoke()
        close.assert_called_once_with()
        ask.assert_not_called()

    def test_exit_asks_once_while_a_match_runs(self):
        """Guard for starter-exit-entry: a running match, lobby or local host is named and asked about once."""
        app = self.desktop()
        app.room = {'code': 'ABC234'}
        app.game = SimpleNamespace(status='playing')
        app.local_host = SimpleNamespace(thread=SimpleNamespace(is_alive=lambda: True))
        for answer, closes in ((False, 0), (True, 1)):
            with (patch.object(app, 'close') as close,
                  patch.object(desktop_launcher, 'ask_yes_no', return_value=answer) as ask):
                app.exit_nav.invoke()
            self.assertEqual(ask.call_count, 1)
            self.assertIn('your match, your lobby and the local host', ask.call_args.args[1])
            self.assertEqual(ask.call_args.kwargs['default'], 'no')
            self.assertEqual(close.call_count, closes)

    def test_local_play_keeps_the_lobby_place_while_its_match_starts(self):
        """Guard for starter-exit-entry: the question names only what closing really ends."""
        app = self.desktop()
        app.lobby.local_host = True  # a Local Play window: closing it keeps the place while the match starts
        app.room = {'code': 'ABC234', 'match': {'status': 'starting'}}
        app.game = SimpleNamespace(status='starting')
        self.assertTrue(app.keeps_membership())
        self.assertEqual(app.running_activities(), ['your match'])
        app.room = {'code': 'ABC234', 'match': {'status': 'finished'}}
        self.assertFalse(app.keeps_membership())
        self.assertEqual(app.running_activities(), ['your match', 'your lobby'])

    def test_a_finished_match_is_not_asked_about(self):
        app = self.desktop()
        app.room, app.game = None, SimpleNamespace(status='idle')
        app.lobby.local_host = True  # a Local Play window's connection: closing it leaves the host running
        app.local_host = SimpleNamespace(thread=SimpleNamespace(is_alive=lambda: False))  # a stopped host
        self.assertEqual(app.running_activities(), [])

    def test_the_local_play_window_says_it_goes_back(self):
        source = (HERE / 'experimental/direct-hosting/src/direct_client.py').read_text(encoding='utf-8')
        self.assertIn("exit_label = 'Back to the Starter'", source[source.index('class LocalDesktop(Desktop):'):][:600])


class GameMenuExitTest(unittest.TestCase):
    """The in-game Phoenix menu keeps its own Exit in the left menu on every page (#1084)."""
    SOURCE = (HERE / 'lua/phoenix_retail_menu.lua').read_text(encoding='utf-8')

    def test_exit_is_a_navigation_entry(self):
        navigation = re.search(r'local navigation = \{(.*?)\}', self.SOURCE, re.S).group(1)
        self.assertIn('exit="ExitPage"', navigation)

    def test_no_page_hides_exit(self):
        styling = self.SOURCE[self.SOURCE.index('local function style_navigation'):]
        styling = styling[:styling.index('\nend\n')]
        hidden = re.findall(r'if id == "(\w+)" then button:SetVisibility', styling)
        self.assertEqual(hidden, ['public'], 'only the old separate Public link is collapsed')


if __name__ == '__main__':
    unittest.main()
