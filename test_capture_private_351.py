"""Exercise the capture view against Starter controls without a game or a network."""
import hidden_windows  # noqa: F401
import gc
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from test_desktop_launcher import Desktop, FakeGame, FakeLobby
import phoenix_menu_panels as panels


class PrivateCaptureTests(unittest.TestCase):
    def setUp(self):
        profile = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('desktop_launcher.local_directory', return_value=profile))
        root = tk.Tk()
        root.withdraw()
        root._phoenix_embedded = True
        self.lobby, self.game = FakeLobby(), FakeGame()
        self.lobby.lock = RLock()
        self.lobby.code = self.lobby.room['code']
        self.app = Desktop(root, self.lobby, lambda _: self.game)
        self.addCleanup(gc.collect)
        self.addCleanup(self.close)
        self.wait()
        self.app.name.set('Player')
        self.lobby.room['players'][0]['name'] = 'Private Name'

    def close(self):
        self.app.close()
        self.app.close_worker.join(2)

    def wait(self):
        deadline = time.monotonic() + 5
        while self.app.busy and time.monotonic() < deadline:
            self.app.root.update()
            time.sleep(.01)
        self.assertFalse(self.app.busy)

    def actions(self):
        rows = panels.capture_private(self.app)
        self.assertLessEqual(len(rows), 8)
        self.assertNotIn('Private Name', str(rows))
        self.assertNotIn(self.lobby.room['code'], str(rows))
        for label, _ in rows:
            self.assertRegex(label, r'^[A-Za-z0-9 /-]{1,48}$')
        return dict(rows)

    def test_masked_join_teams_start_and_return(self):
        join = self.actions()['Join by code']
        for value in ('ABC234\n', 'ABC230', 'too long', None):
            join(value)
        self.assertEqual(self.lobby.calls, [])
        join('abc234')
        self.wait()
        self.assertEqual(self.lobby.calls, [('join', 'ABC234', 'Player')])
        self.assertEqual(self.app.code.get(), '')
        self.actions()['Join Phoenix']()
        self.wait()
        self.assertIn('Your team - Phoenix', self.actions())
        self.assertIn('Phoenix 1 / Diamond Sword 0 / Waiting 1', self.actions())
        self.actions()['Start match']()
        self.wait()
        self.actions()['Join game']()
        self.wait()
        self.assertTrue(self.game.started)
        self.game.started = False
        self.app.game_status = 'finished'
        self.actions()['Exit lobby']()
        self.wait()
        self.assertIsNone(self.app.room)
        self.assertIn('Create lobby', self.actions())

    # FIX(lobby-unassigned-when-used) guard (#1086).
    def test_guard_waiting_is_named_only_while_somebody_has_no_team(self):
        self.app.room = self.lobby.room
        first, second = self.lobby.room['players']
        first['team'], second['team'] = 'blue', 'red'
        self.assertIn('Phoenix 1 / Diamond Sword 1', self.actions())
        second['team'] = None
        self.assertIn('Phoenix 1 / Diamond Sword 0 / Waiting 1', self.actions())

    def test_create_and_guest_controls(self):
        self.actions()['Create lobby']()
        self.wait()
        self.assertEqual(self.lobby.calls[0], ('create', 'Player'))
        self.app.render(dict(self.lobby.room, playerId='two'))
        self.assertNotIn('Start match', self.actions())
        self.assertIn('Join Diamond Sword', self.actions())
        self.app.render(dict(self.lobby.room, playerId='two', phase='ready'))
        self.assertIn('Join game', self.actions())
        self.assertNotIn('Stop match', self.actions())

    def test_mode_lock_and_copy_stay_on_the_starter(self):
        from community_maps import options
        maps = options(('Drydock', 'Katabatic'))
        self.app.caps.update(mapFileSync=2, privateLobbyAdmission=True, maps=maps,
                             lobbyModes={'ctf': ['Drydock'], 'tdm': ['Katabatic']})
        self.lobby.create = Mock(return_value=dict(self.lobby.room, availableMaps=maps, matchMode='tdm', locked=True))
        self.app.render(None)
        self.actions()['Mode - CTF']()
        self.assertIn('Mode - TDM', self.actions())
        self.actions()['Lock after start - Off']()
        self.assertIn('Lock after start - On', self.actions())
        self.actions()['Create lobby']()
        self.wait()
        self.lobby.create.assert_called_once_with('Player', mode='tdm', map_id='Katabatic', locked=True)
        with patch.object(self.app.root, 'clipboard_clear'), patch.object(self.app.root, 'clipboard_append') as copy:
            self.actions()['Copy lobby code']()
            copy.assert_called_once_with('ABC234')
            self.assertIn('Code copied', self.actions())

    def test_numbered_pages_dispatch_only_current_matches(self):
        self.app.caps.update(setupLobbyDiscovery=True)
        self.lobby.join_setup_lobby = Mock(return_value=self.lobby.room)
        records = [dict(id=f'{i:032d}', label='Private Name', playerCount=1, playerCapacity=24,
                        setup=True, canJoin=True, canSpectate=False, joinReason='') for i in range(8)]
        records[0].update(canJoin=False, joinReason='Private Name')
        self.app.render_live_matches(records)
        previous = panels.capture_match_identity(self.app)
        first = dict(panels.capture_matches(self.app))
        self.assertNotIn('Private Name', str(first))
        self.assertIsNone(first['Closed 1 - CTF - 1 / 24'])
        self.assertIn('Next matches', first)
        second = dict(panels.capture_matches(self.app, 1))
        self.assertIn('Previous matches', second)
        self.assertNotIn('Next matches', second)
        click = second['Join lobby 7 - CTF - 1 / 24']
        records[6] = dict(records[6], id='f'*32)
        self.app.render_live_matches(records)
        self.assertNotEqual(previous, panels.capture_match_identity(self.app))
        click()
        self.lobby.join_setup_lobby.assert_not_called()
        dict(panels.capture_matches(self.app, 1))['Join lobby 7 - CTF - 1 / 24']()
        self.wait()
        self.lobby.join_setup_lobby.assert_called_once_with('f'*32, 'Player')
        self.assertIs(self.app.room, self.lobby.room)
