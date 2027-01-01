"""The Play list keeps itself up to date in both Starter windows (#1131, T3BackEndServer#1534)."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import gc
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import desktop_launcher
from desktop_launcher import LOADING_MATCHES, Desktop
from community_transport import CommunityConnectionError
from test_desktop_launcher import FakeGame, FakeLobby

sys.path.insert(0, str(Path(__file__).resolve().parent / 'experimental/direct-hosting/src'))
from direct_client import ClusterLobbyBrowser, OpenLobbySnapshot, RegionalServerPicker  # noqa: E402

EMPTY = 'No matches are live right now.'


def lobby_row(letter='a'):
    return dict(id=letter * 32, map='Katabatic', label='Katabatic', matchMode='ctf', playerCount=1,
                playerCapacity=24, canJoin=True, joinReason='', setup=True, canSpectate=False)


class ListLobby(FakeLobby):
    """A server whose list can be held back; it notices two requests at the same time."""

    def __init__(self):
        super().__init__()
        self.rows, self.requests, self.running, self.most = [], 0, 0, 0
        self.gate = threading.Event()
        self.gate.set()
        self.count = threading.Lock()

    def capabilities(self):
        return {'matchStartEnabled': True, 'gameClientReady': True, 'spectateEnabled': True,
                'privateLobbyAdmission': True}

    def live_matches(self):
        with self.count:
            self.requests += 1
            self.running += 1
            self.most = max(self.most, self.running)
        try:
            self.gate.wait(5)
            if isinstance(self.rows, Exception):
                raise self.rows
            return list(self.rows)
        finally:
            with self.count:
                self.running -= 1


class PlayListTest(unittest.TestCase):
    def open(self, embedded, *, interval=40):
        gc.collect()
        timer = patch.object(desktop_launcher, 'LIST_REFRESH_MS', interval)
        timer.start()
        self.addCleanup(timer.stop)
        profile = TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        self.root = tk.Tk()
        self.root.withdraw()
        if embedded:
            self.root._phoenix_embedded = True
        self.lobby = ListLobby()
        self.app = Desktop(self.root, self.lobby, lambda _: FakeGame(), name_settings_dir=profile.name)
        self.addCleanup(self.close)
        self.wait(lambda: self.app.capabilities_loaded and not self.app.busy)

    def close(self):
        self.lobby.gate.set()
        if not self.app.closing:
            self.app.close()
            self.app.close_worker.join(3)

    def wait(self, ready, seconds=5):
        deadline = time.monotonic() + seconds
        while not ready() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.005)
        self.assertTrue(ready())

    def both_windows(self, **options):
        for embedded in (False, True):
            with self.subTest(embedded=embedded):
                self.open(embedded, **options)
                yield embedded
                self.close()

    def test_guard_a_new_lobby_appears_while_another_background_job_runs(self):
        for _ in self.both_windows():
            release = threading.Event()
            self.addCleanup(release.set)
            self.wait(lambda: self.app.live_answered)
            self.assertTrue(self.app.run_async(lambda: release.wait(10), lambda _: None, background=True))
            self.lobby.rows = [lobby_row()]
            self.wait(lambda: 'a' * 32 in self.app.live_targets)
            self.assertTrue(self.app.busy)  # the other job is still running
            release.set()
            self.wait(lambda: not self.app.busy)

    def test_guard_leaving_a_lobby_and_opening_play_ask_at_once(self):
        for _ in self.both_windows(interval=60000):
            self.wait(lambda: not self.app.live_request_busy)
            self.app.render(dict(self.lobby.room))
            self.assertFalse(self.app.browsing_live_matches())
            self.lobby.rows = [lobby_row('b')]
            self.app.render(None)
            self.wait(lambda: 'b' * 32 in self.app.live_targets)
            self.app.current_panel = 'home'
            self.lobby.rows = [lobby_row('c')]
            self.app.show_panel('lobbies')
            self.wait(lambda: 'c' * 32 in self.app.live_targets)

    def test_guard_opening_play_starts_the_short_timer_again(self):
        self.open(True)
        self.app.current_panel = 'home'
        self.root.after_cancel(self.app.live_refresh_handle)
        self.app.live_tick()  # away from the list: the long wait
        self.wait(lambda: not self.app.live_request_busy)
        before = self.lobby.requests
        self.app.show_panel('lobbies')
        self.wait(lambda: self.lobby.requests >= before + 3, seconds=3)

    def test_guard_one_request_at_a_time_and_a_click_is_not_lost(self):
        for _ in self.both_windows(interval=60000):
            self.wait(lambda: not self.app.live_request_busy)
            self.lobby.gate.clear()
            before = self.lobby.requests
            self.app.refresh_live_matches()
            self.wait(lambda: self.lobby.requests == before + 1)
            for _click in range(3):
                self.app.refresh_live_matches()
                self.app.refresh_live_matches(background=True)
            self.lobby.rows = [lobby_row()]
            self.lobby.gate.set()
            self.wait(lambda: self.lobby.requests == before + 2 and not self.app.live_request_busy)
            self.assertEqual(self.lobby.most, 1)
            self.assertIn('a' * 32, self.app.live_targets)

    def test_guard_the_list_says_loading_until_the_server_answers(self):
        for _ in self.both_windows(interval=60000):
            self.wait(lambda: not self.app.live_request_busy)
            self.lobby.gate.clear()
            self.app.current_panel = 'home'
            self.app.show_panel('lobbies')
            self.assertEqual(self.app.live_status.get(), LOADING_MATCHES)
            self.app.render_live_matches([])  # a redraw for another server isn't this server's answer
            self.assertEqual(self.app.live_status.get(), LOADING_MATCHES)
            self.lobby.gate.set()
            self.wait(lambda: self.app.live_status.get() == EMPTY)

    def test_guard_an_error_keeps_the_rows_and_the_next_turn_recovers(self):
        for _ in self.both_windows():
            self.lobby.rows = [lobby_row()]
            self.wait(lambda: 'a' * 32 in self.app.live_targets)
            self.lobby.rows = CommunityConnectionError('The server did not answer.')
            self.wait(lambda: self.app.live_status.get() == 'The server did not answer.')
            self.assertIn('a' * 32, self.app.live_targets)
            self.lobby.rows = [lobby_row('b')]
            self.wait(lambda: list(self.app.live_targets) == ['b' * 32])
            self.assertTrue(self.app.server_online)

    def test_guard_a_failed_turn_does_not_end_the_timer(self):
        self.open(False, interval=60000)
        self.root.after_cancel(self.app.live_refresh_handle)
        self.app.live_refresh_handle = None
        with patch.object(self.app, 'refresh_live_matches', side_effect=RuntimeError('once')):
            with self.assertRaises(RuntimeError):
                self.app.live_tick()
        self.assertIsNotNone(self.app.live_refresh_handle)


class OtherServersTest(unittest.TestCase):
    def setUp(self):
        picker = self.picker = RegionalServerPicker.__new__(RegionalServerPicker)
        picker.desktop = SimpleNamespace(closing=False, lobby=SimpleNamespace(hostname='here.example', port=443))
        picker.open_lobby_channel, picker.connected_id = 'test', 'here'
        self.endpoint = {'hostname': 'there.example', 'https_port': 443}
        picker.choices = [('here', 'Here', None), ('there', 'There', self.endpoint)]
        picker.open_lobby_cache, picker.open_lobby_queries = {}, set()
        picker.fetch_open_lobbies = Mock()

    def answered(self):
        self.picker.open_lobby_queries.clear()
        self.picker.open_lobby_cache['there'] = OpenLobbySnapshot(
            self.endpoint, 'test', time.monotonic() + 12, None, [], 20, time.monotonic() + 36)

    def refresh(self, **options):
        started = []
        with patch('direct_client.threading.Thread', side_effect=lambda **thread: Mock(
                start=lambda: started.append(thread['args'][0]))):
            self.picker.refresh_open_lobbies(**options)
        return started

    def test_guard_other_servers_keep_their_timer_except_on_open_and_refresh(self):
        self.assertTrue(self.picker.awaiting_servers())
        self.assertEqual(self.refresh(), ['there'])
        self.assertEqual(self.refresh(now=True), [])  # its request is still running
        self.answered()
        self.assertFalse(self.picker.awaiting_servers())
        self.assertEqual(self.refresh(), [])
        self.assertEqual(self.refresh(now=True), ['there'])

    def test_guard_open_and_refresh_reach_the_other_servers(self):
        class Base:
            closing = False
            browsing_live_matches = staticmethod(lambda: True)
            refresh_live_matches = open_live_list = lambda self, **_: None

        class Browser(ClusterLobbyBrowser, Base):
            pass

        browser = Browser()
        browser.cluster_picker = Mock()
        for call, now in ((browser.open_live_list, True), (browser.refresh_live_matches, True),
                          (lambda: browser.refresh_live_matches(background=True), False)):
            browser.cluster_picker.reset_mock()
            call()
            browser.cluster_picker.refresh_open_lobbies.assert_called_once_with(now=now)


if __name__ == '__main__':
    unittest.main()
