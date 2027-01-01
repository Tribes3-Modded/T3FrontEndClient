"""A join that prepares longer than the match waits keeps its place, or says why not (T3BackEndServer#1618)."""
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import community_game
from community_game import MATCH_STARTED, PLACE_LOST, CommunityGame, MatchOver
from community_transport import LOBBY_REMOVED, CommunityConnectionError, CommunityError


class Lobby:
    """One lobby on a host. ``answer`` is what the next check gets: a room, or an error."""
    test_source = None

    def __init__(self):
        self.answer = self.room()
        self.checks = self.targets = 0
        self.refused = None  # an error for every request for the match's target

    @staticmethod
    def room(match_id='fixture', phase='ready', status='ready', state='playing', progress=None, **more):
        return dict({'phase': phase, 'match': match_id and {'id': match_id, 'status': status, 'progress': progress,
                                                            'loading': {'state': state}}}, **more)

    def action(self, operation):
        assert operation == 'state'
        self.checks += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def match_target(self):
        self.targets += 1
        if self.refused:
            raise self.refused
        room = self.answer
        if isinstance(room, Exception):
            raise room
        match = room['match']
        if room['phase'] != 'ready' or not match or match['status'] != 'ready':
            raise CommunityError('The match is not ready yet.')
        return {'map': 'Stonehenge', 'contentHash': 'a' * 64, 'matchId': match['id'],
                'endpoint': '100.80.168.96:18000'}


class JoinPlaceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='tribes-join-place-')
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name).resolve()
        package, source = root / 'package', root / 'source'
        (package / 'lib').mkdir(parents=True)
        source.mkdir()
        (package / 'package-manifest.json').write_text(json.dumps({'startup_contract': 'prepared-client-v1'}))
        (package / 'lib/owned_native_session.py').write_text('def run_owned_job(*a, **k): raise AssertionError\n')
        self.lobby = Lobby()
        self.game = CommunityGame(self.lobby, package, source, root / 'workspace', root / 'control')
        self.game.owner.run_owned_job = self.prepare
        self.game._run = lambda argv, artifacts: self.joined.append(argv)
        self.joined, self.failures = [], []
        self.entered, self.gate, self.cancelled = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(self.gate.set)
        for name, value in (('LOBBY_CHECK_SECONDS', .02), ('MATCH_PLACE_SECONDS', 3)):
            patched = patch.object(community_game, name, value)
            patched.start()
            self.addCleanup(patched.stop)

    def prepare(self, argv, cwd, env, artifacts, *, cancellation_path, **_options):
        self.entered.set()
        until = time.monotonic() + 10
        while not self.gate.wait(.01) and time.monotonic() < until:
            if cancellation_path.is_file():
                self.cancelled.set()
                return {'status': 'cancelled_by_owner_request', 'job_active_processes_after_cleanup': 0}
        run = self.game.workspace / 'client-000000000001'
        (run / 'game').mkdir(parents=True)
        path = run / 'prepared.json'
        path.write_text('{}')
        descriptor = {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        artifacts.mkdir(parents=True)
        (artifacts / 'stdout.log').write_text(f'Session: {run}\nCLIENT_PREPARED|{json.dumps(descriptor)}\n')
        return {'status': 'terminal', 'exit_code': 0, 'job_active_processes_after_cleanup': 0}

    def join(self):
        def work():
            try:
                self.game.start(expected_map='Stonehenge', expected_match_id='fixture')
            except CommunityError as exc:
                self.failures.append(exc)

        self.joiner = threading.Thread(target=work, daemon=True)
        self.joiner.start()
        self.addCleanup(self.joiner.join, 10)
        self.assertTrue(self.entered.wait(5))

    def until(self, ready):
        deadline = time.monotonic() + 5
        while not ready() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(ready())

    def finish(self):
        self.joiner.join(10)
        self.assertFalse(self.joiner.is_alive())
        if self.game.thread:
            self.game.thread.join(5)

    def test_guard_the_lobby_is_checked_while_files_are_prepared(self):
        self.join()
        self.until(lambda: self.lobby.checks >= 3)
        self.until(lambda: (self.game.snapshot()['progress'] or '').startswith(MATCH_STARTED))
        self.gate.set()
        self.finish()
        self.assertEqual((self.failures, len(self.joined)), ([], 1))
        checks = self.lobby.checks
        time.sleep(.1)
        self.assertEqual(self.lobby.checks, checks)  # the check ends with the preparation

    def test_guard_ready_files_wait_for_the_place_in_the_match(self):
        self.join()
        self.lobby.answer = self.lobby.room(status='starting')
        self.gate.set()
        self.until(lambda: self.game.startup_phase == 'waiting_match_place')
        self.assertEqual(self.joined, [])
        self.lobby.answer = self.lobby.room()
        self.finish()
        self.assertEqual((self.failures, len(self.joined)), ([], 1))

    def test_guard_a_place_that_never_comes_ends_with_a_reason(self):
        community_game.MATCH_PLACE_SECONDS = 0
        for progress, shown in (('Registering your place in this match.', 'Registering your place in this match.'),
                                (None, 'The match is not ready yet.')):
            with self.subTest(progress=progress):
                self.failures.clear()
                self.lobby.answer = self.lobby.room()
                self.entered.clear()
                self.gate.clear()
                self.join()
                self.lobby.answer = self.lobby.room(status='starting', progress=progress)
                self.gate.set()
                self.finish()
                self.assertEqual(self.joined, [])
                self.assertIn('did not let you in', str(self.failures[0]))
                self.assertTrue(str(self.failures[0]).endswith('The server says: ' + shown), self.failures[0])

    def running_without_this_player(self):
        """The files are ready while the others already play; the host has not taken this player back yet."""
        self.join()
        self.lobby.answer = self.lobby.room(phase='ready', status='starting', state='playing')
        self.gate.set()
        asked = self.lobby.targets
        self.until(lambda: self.lobby.targets >= asked + 4)  # well past one more try
        self.assertTrue(self.joiner.is_alive(), 'the join gave up while the match was taking the player back')
        self.assertEqual(self.game.snapshot()['progress'],
                         'Your files are ready. Waiting for the match to let you in…')

    def test_guard_a_running_match_is_waited_for_until_it_takes_the_player_back(self):
        community_game.MATCH_PLACE_SECONDS = 60
        self.running_without_this_player()
        self.lobby.answer = self.lobby.room()
        self.finish()
        self.assertEqual((self.failures, len(self.joined)), ([], 1))

    def test_guard_cancel_ends_the_wait_for_a_running_match(self):
        community_game.MATCH_PLACE_SECONDS = 60
        self.running_without_this_player()
        self.game.stop()
        self.joiner.join(3)
        self.assertFalse(self.joiner.is_alive(), 'Cancel did not end the wait')
        self.assertEqual((self.game.status, self.joined, self.failures), ('stopped', [], []))

    def test_guard_a_late_answer_says_nothing_about_the_next_join(self):
        asked, answer = threading.Event(), threading.Event()
        self.addCleanup(answer.set)
        check = self.lobby.action

        def slow(operation):
            asked.set()
            answer.wait(5)
            return check(operation)

        self.lobby.action = slow
        watch = community_game.LobbyWatch(self.game, 'fixture')
        self.assertTrue(asked.wait(5))
        watch.close()
        self.game.join_notice = None  # as the next join does
        answer.set()
        watch.thread.join(5)
        self.assertFalse(watch.thread.is_alive())
        self.assertIsNone(self.game.join_notice)

    def test_guard_an_older_host_that_gave_the_place_away_stops_the_preparation_with_a_reason(self):
        self.join()
        self.lobby.answer = CommunityError('Lobby session does not match the verified device.', 'session_invalid')
        self.finish()
        self.assertTrue(self.cancelled.is_set())
        self.assertFalse(self.gate.is_set())
        self.assertEqual((str(self.failures[0]), self.failures[0].code), (PLACE_LOST, 'session_invalid'))
        self.assertEqual((self.game.status, self.joined), ('failed', []))

    def test_guard_a_removed_player_is_told_so_and_never_joins_again_by_itself(self):
        self.join()
        targets = self.lobby.targets
        self.lobby.answer = CommunityError(LOBBY_REMOVED, 'session_invalid')
        self.finish()
        self.assertEqual(str(self.failures[0]), LOBBY_REMOVED)
        self.assertEqual((self.lobby.targets, self.joined), (targets, []))

    def test_guard_a_match_that_is_over_stops_the_preparation_and_leaves_the_player_in_the_lobby(self):
        for answer, reason in ((self.lobby.room(None, 'setup'), 'This match ended'),
                               (self.lobby.room(phase='stopping'), 'This match ended'),
                               (self.lobby.room('another'), 'This match ended'),
                               (self.lobby.room(None, 'setup', error='The match stopped.'), 'The match stopped. This')):
            with self.subTest(answer=answer):
                self.entered.clear()
                self.cancelled.clear()
                self.failures.clear()
                self.lobby.answer = self.lobby.room()
                self.join()
                self.lobby.answer = answer
                self.finish()
                self.assertTrue(self.cancelled.is_set())
                self.assertIsInstance(self.failures[0], MatchOver)
                self.assertIsNone(self.failures[0].code)
                self.assertTrue(str(self.failures[0]).startswith(reason))
                self.assertIn("still in the lobby", str(self.failures[0]))
                self.assertEqual((self.game.status, self.game.error, self.joined), ('stopped', None, []))

    def test_guard_a_lost_connection_does_not_stop_the_preparation(self):
        self.join()
        self.lobby.answer = CommunityConnectionError('offline')
        checks = self.lobby.checks
        self.until(lambda: self.lobby.checks >= checks + 3)
        self.assertFalse(self.cancelled.is_set())
        self.lobby.answer = self.lobby.room()
        self.gate.set()
        self.finish()
        self.assertEqual((self.failures, len(self.joined)), ([], 1))

    def test_guard_a_real_error_is_not_waited_for(self):
        self.join()
        targets = self.lobby.targets
        self.lobby.refused = CommunityError('The match endpoint is not approved.')
        self.gate.set()
        self.finish()
        self.assertEqual(str(self.failures[0]), 'The match endpoint is not approved.')
        self.assertLessEqual(self.lobby.targets - targets, 2)

    def test_guard_ranked_public_and_spectator_joins_make_no_lobby_check(self):
        target = self.lobby.match_target()
        self.lobby.public_map = lambda: target
        self.lobby.public_join = lambda name: None
        self.lobby.public_target = lambda **_: target
        self.game._prepared_for_join = lambda revision: {'path': 'prepared', 'sha256': 'a' * 64}
        self.game._retire_payload = Mock()
        with patch.object(community_game, 'LobbyWatch') as watch:
            watch.return_value.place.side_effect = lambda loader: loader()
            self.game._start(pug_target=lambda: target, pug_map=target)
            self.game.thread.join(5)
            self.game.status = 'idle'
            self.game._start(public_name='Player')
            self.game.thread.join(5)
            watch.assert_not_called()
            self.game.status = 'idle'
            self.game.start()
            self.game.thread.join(5)
            watch.assert_called_once()


if __name__ == '__main__':
    unittest.main()
