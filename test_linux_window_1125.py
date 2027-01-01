"""FIX(linux-window-keeps-answering) #1125: the Classic Linux Starter's window never waits for the lobby or the network.

The window asks for the game's state several times a second and may stop a game. Each test holds the lobby, as a slow
answer does, while a background thread starts, watches or stops a match, and then asks as the window does."""
import hidden_windows  # noqa: F401
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

WATCH, TOKEN = 'w' * 16, 't' * 43
PATIENCE = 5  # seconds for something that should happen; the window itself gets one


class LinuxWindowTest(unittest.TestCase):
    def setUp(self):
        # Load the real handoff on Windows too, without importing Linux terminal or lock modules.
        with patch.object(sys, 'path', sys.path.copy()), patch.dict(sys.modules, {
                'linux_launcher': MagicMock(APP_ID='123'), 'ubuntu_startup': MagicMock()}):
            import ubuntu_starter
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(ubuntu_starter, 'join_state', return_value=self.state))
        self.enterContext(patch.object(ubuntu_starter.shutil, 'which', return_value='steam'))
        self.enterContext(patch('player_profile.load_flag_marker_percent', return_value=75))
        self.enterContext(patch('player_profile.load_vehicle_key', return_value='G'))
        self.asked, self.answer = threading.Event(), threading.Event()
        self.addCleanup(self.answer.set)
        self.lobby = SimpleNamespace(lock=threading.RLock(), connection={}, code='ABC', token='x', player_id='p',
                                     direct_session='a' * 32, _watch_tokens={WATCH: TOKEN}, public_leave=Mock(),
                                     begin_game_attempt=Mock(), release_spectator=Mock(side_effect=self.slow))
        self.launch = Mock()
        self.game = ubuntu_starter.GameHandoff(self.lobby, self.state, launch=self.launch)
        self.results = []

    def slow(self, *_):
        """A request: it holds the lobby's lock until the server answers."""
        with self.lobby.lock:
            self.asked.set()
            self.assertTrue(self.answer.wait(PATIENCE))

    def background(self, work):
        def run():
            try:
                self.results.append(work())
            except Exception as exc:
                self.results.append(exc)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (self.answer.set(), thread.join(PATIENCE)))
        return thread

    def window(self, work, message):
        """What the window's thread does: it must return at once, whatever the lobby waits for."""
        answers = []
        thread = threading.Thread(target=lambda: answers.append(work()), daemon=True)
        thread.start()
        thread.join(1)
        waited = thread.is_alive()
        if waited:
            self.answer.set()
        self.assertFalse(waited, message)
        return answers[0]

    def start_during_a_slow_refresh(self, start):
        """The lobby is being refreshed; the start gets as far as needing it."""
        self.background(self.slow)
        self.assertTrue(self.asked.wait(PATIENCE))
        reached = threading.Event()
        lock = self.lobby.lock

        class Seen:
            def __enter__(self):
                reached.set()
                return lock.__enter__()

            def __exit__(self, *args):
                return lock.__exit__(*args)
        self.lobby.lock = Seen()
        starting = self.background(start)
        self.assertTrue(reached.wait(PATIENCE))
        return starting

    def finish(self, thread):
        self.answer.set()
        thread.join(PATIENCE)
        self.assertFalse(thread.is_alive())

    def test_guard_the_window_answers_while_a_start_waits_for_the_lobby(self):
        starts = {'join': lambda: self.game.start(expected_match_id='m'),
                  'watch': lambda: self.game.start_spectating(WATCH)}
        for name, start in starts.items():
            with self.subTest(name):
                self.setUp()
                starting = self.start_during_a_slow_refresh(start)
                state = self.window(self.game.snapshot, 'the window waited for the lobby')
                self.assertEqual(state['status'], 'idle')
                self.finish(starting)
                self.assertIn('starting', self.results)
                self.assertEqual(self.game.snapshot()['status'], 'starting')
                self.launch.assert_called_once()

    def test_guard_a_stop_during_that_wait_ends_the_start(self):
        for name, start in (('join', lambda: self.game.start(expected_match_id='m')),
                            ('watch', lambda: self.game.start_spectating(WATCH))):
            with self.subTest(name):
                self.setUp()
                starting = self.start_during_a_slow_refresh(start)
                self.window(self.game.stop, 'Stop waited for the lobby')
                self.finish(starting)
                self.assertIn('stopped', self.results)
                self.launch.assert_not_called()
                self.assertIsNone(self.game.directory)
                self.assertEqual(list((self.state / 'joins').iterdir()), [])
                # A watching place that no game uses goes back to the server.
                self.assertEqual(self.lobby.release_spectator.call_count, int(name == 'watch'))

    def test_guard_the_window_answers_after_a_watched_match_ended(self):
        self.answer.set()
        self.assertEqual(self.game.start_spectating(WATCH), 'starting')
        self.answer.clear()
        (self.game.directory / 'status.json').write_text(json.dumps(
            {'status': 'finished', 'error': None, 'watch_released': True}))
        self.background(self.slow)
        self.assertTrue(self.asked.wait(PATIENCE))
        state = self.window(self.game.snapshot, 'the window waited for the lobby after the match')
        self.assertEqual(state['status'], 'finished')
        self.assertEqual(self.lobby._watch_tokens, {})

    def test_guard_the_window_answers_while_a_watching_place_is_given_back(self):
        self.assertEqual(self.game.start_spectating(WATCH), 'starting')
        stopping = self.background(self.game.stop_spectating)
        self.assertTrue(self.asked.wait(PATIENCE))
        self.assertEqual(self.window(self.game.snapshot, 'the window waited for the release')['status'], 'stopped')
        self.finish(stopping)
        self.assertIsNone(self.game.watch_id)
        self.lobby.release_spectator.assert_called_once_with(WATCH)

    def test_guard_the_window_answers_while_a_failed_view_gives_its_place_back(self):
        self.launch.side_effect = OSError('no Steam')
        starting = self.background(lambda: self.game.start_spectating(WATCH))
        self.assertTrue(self.asked.wait(PATIENCE))
        self.assertEqual(self.window(self.game.snapshot, 'the window waited for the release')['status'], 'idle')
        self.finish(starting)
        self.assertIsInstance(self.results[-1], OSError)

    def test_guard_a_new_view_waits_until_the_last_one_is_given_back(self):
        """Without the turn, the release's end would forget the new view's place."""
        self.assertEqual(self.game.start_spectating(WATCH), 'starting')
        self.lobby._watch_tokens['n' * 16] = TOKEN
        stopping = self.background(self.game.stop_spectating)
        self.assertTrue(self.asked.wait(PATIENCE))
        self.lobby.lock = threading.RLock()  # only the turn can hold the new view back now
        starting = self.background(lambda: self.game.start_spectating('n' * 16))
        starting.join(.3)
        self.assertTrue(starting.is_alive(), 'the new view did not wait for its turn')
        self.finish(stopping)
        starting.join(PATIENCE)
        self.assertEqual(self.game.watch_id, 'n' * 16)


if __name__ == '__main__':
    unittest.main()
