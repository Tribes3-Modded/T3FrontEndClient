"""Match roster on the Play page: each team in its own half (#1134)."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import gc
from tempfile import TemporaryDirectory
import time
import tkinter as tk
from tkinter import ttk
import unittest

from desktop_launcher import Desktop
from test_desktop_launcher import FakeGame, FakeLobby


class PlayRosterTest(unittest.TestCase):
    def test_guard_each_team_has_its_own_half(self):
        for embedded in (False, True):
            for size in ('1000x700', '1700x950'):
                with self.subTest(embedded=embedded, size=size), TemporaryDirectory() as profile:
                    self.check(embedded, size, profile)
                gc.collect()

    def check(self, embedded, size, profile):
        root = tk.Tk()
        root.withdraw()
        if embedded:
            root._phoenix_embedded = True
        app = Desktop(root, FakeLobby(), lambda _: FakeGame(), name_settings_dir=profile)
        try:
            root.geometry(size + '+24000+24000')
            root.deiconify()
            deadline = time.monotonic() + 5
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            match_id = '9' * 32
            app.caps.update(spectateEnabled=True, privateLobbyAdmission=True)
            app.render_live_matches([dict(
                id=match_id, map='Katabatic', label='Katabatic', playerCount=24, playerCapacity=24,
                spectatorCount=0, spectatorCapacity=25, canSpectate=True,
                roster=[dict(name='A very long player name %02d' % n, team=team)
                        for team in ('blue', 'red') for n in range(12)])])
            app.live_list.selection_set(match_id)
            app.render_live_roster()
            for _ in range(5):
                root.update()
            table, divider = app.live_roster_table, app.live_roster_divider
            self.assertEqual(len(table.get_children()), 12)
            for team in ('blue', 'red'):
                self.assertEqual(str(table.heading(team, 'anchor')), str(table.column(team, 'anchor')))
            if embedded:
                # A heading has two one-pixel edges around its padding; a cell's text starts 4 pixels in.
                padding = root.tk.splitlist(ttk.Style(root).lookup('Live.Treeview.Heading', 'padding'))
                self.assertEqual(int(str(padding[0])) + 2, 4)
            self.assertAlmostEqual(table.column('blue', 'width'), table.column('red', 'width'), delta=2)
            line = divider.winfo_rootx() - table.winfo_rootx()
            self.assertAlmostEqual(line, table.column('blue', 'width'), delta=5)
            self.assertEqual(divider.winfo_height(), table.winfo_height())
            blue, red = (app.live_roster_bars[team] for team in ('blue', 'red'))
            self.assertLessEqual(blue.winfo_rootx() + blue.winfo_width(), divider.winfo_rootx() + 2)
            self.assertGreaterEqual(red.winfo_rootx(), divider.winfo_rootx())
        finally:
            app.close()
            app.close_worker.join(3)


if __name__ == '__main__':
    unittest.main()
