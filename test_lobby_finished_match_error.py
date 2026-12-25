"""FIX(lobby-finished-match-error) T3BackEndServer#1181: the lobby line says why a finished match stopped."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import unittest

from desktop_launcher import FINISHED_MATCH_PHASES, match_phase_text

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

    def test_a_running_match_keeps_its_progress_line(self):
        state = room('starting', error='ignored while starting', match={'progress': 'Loading the match'})
        self.assertEqual(match_phase_text(state), 'Match: starting — Loading the match')


if __name__ == '__main__':
    unittest.main()
