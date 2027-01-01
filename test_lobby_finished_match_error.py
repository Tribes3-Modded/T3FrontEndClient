"""FIX(lobby-finished-match-error) T3BackEndServer#1181: the lobby line says why a finished match stopped."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import unittest
from types import SimpleNamespace

from desktop_launcher import Desktop, FINISHED_MATCH_PHASES, match_phase_text

MESSAGE = "The server couldn't start this match. Please try again or pick another map."


def room(phase, **fields):
    return {'code': 'ABCD', 'map': 'Katabatic', 'phase': phase, 'playerId': 'p1', 'players': [], **fields}


class FinishedMatchErrorTests(unittest.TestCase):
    def test_a_finished_match_shows_the_servers_reason(self):
        for phase in FINISHED_MATCH_PHASES:
            with self.subTest(phase=phase):
                self.assertEqual(match_phase_text(room(phase, error=MESSAGE)), f'Match: {phase} — {MESSAGE}')

    def test_without_an_error_the_text_is_unchanged(self):
        # An older server sends no error, or null, or blank: the line is the phase alone, as before.
        for phase in FINISHED_MATCH_PHASES:
            for fields in ({}, {'error': None}, {'error': '  '}, {'error': 42}):
                with self.subTest(phase=phase, fields=fields):
                    self.assertEqual(match_phase_text(room(phase, **fields)), f'Match: {phase}')

    def test_guard_setup_keeps_the_previous_match_reason_and_preparation(self):
        # T3BackEndServer#1600 returns the lobby to setup once the failed host is gone.
        app = SimpleNamespace(last_game_state=None, join_failure=None, start_refusal=None)
        stopped = 'The match stopped on the server because of an error.'
        for reason, code in ((stopped, 'match_stopped'), (MESSAGE, 'script_failed'),
                             ('The match host reported a problem.', None)):
            for status in (None, 'waiting', 'ready', 'stopping'):
                with self.subTest(reason=reason, status=status):
                    state = room('setup', match=None, error=reason, preparation={'status': status})
                    if code:
                        state['errorCode'] = code
                    clean = Desktop.lobby_bar_text(app, dict(state, error=None))
                    line = Desktop.lobby_bar_text(app, state)
                    self.assertEqual(line, clean.replace('Match: setup', 'Match: setup — ' + reason))
                    self.assertEqual(line.count(reason), 1)

    def test_guard_setup_shows_the_last_score_only_until_the_next_match(self):
        result = {'matchId': '1' * 32, 'map': 'Katabatic', 'scores': {'blue': 5, 'red': 2}, 'players': []}
        state = room('setup', match=None, lastResult=result, preparation={'status': 'waiting'})
        app = SimpleNamespace(last_game_state=None, join_failure=None, start_refusal=None)
        expected = 'Match: setup — Last score   Phoenix 5 – 2 Diamond Sword — Waiting for a server slot…'
        self.assertEqual(Desktop.lobby_bar_text(app, state), expected)
        self.assertEqual(match_phase_text(state), expected)
        self.assertNotIn('Last score', match_phase_text(dict(state, lastResult=dict(result, players=None))))
        self.assertNotIn('Last score', match_phase_text(dict(state, phase='starting', match={'id': '2' * 32})))
        self.assertNotIn('Last score', match_phase_text(dict(state, match={'id': '2' * 32})))
        failed = Desktop.lobby_bar_text(app, dict(state, error=MESSAGE))
        self.assertIn(MESSAGE, failed)
        self.assertNotIn('Last score', failed)

    def test_guard_ordinary_setup_and_subsequent_start_keep_their_own_text(self):
        for error in (None, '  ', 42):
            self.assertEqual(match_phase_text(room('setup', error=error)), 'Match: setup')
        waiting = room('setup', map=None, availableMaps=[])
        self.assertEqual(match_phase_text(dict(waiting, error='No maps are currently available for this match mode.')),
                         match_phase_text(waiting))
        self.assertEqual(match_phase_text(room('starting', error=MESSAGE)), 'Match: starting')

    def test_a_running_match_keeps_its_progress_line(self):
        state = room('starting', error='ignored while starting', match={'progress': 'Loading the match'})
        self.assertEqual(match_phase_text(state), 'Match: starting — Loading the match')


if __name__ == '__main__':
    unittest.main()
