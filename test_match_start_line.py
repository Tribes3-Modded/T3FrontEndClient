"""Guards for the lobby bar while a match starts (#934, T3BackEndServer#1324 review).

DeadManWalking waited more than a minute after Start with "Match: ready — Waiting for players — 0/1 players loaded;
match clock held" on the bar while his own game was still preparing, and an old error stayed under "Preparing map
files (51s elapsed)". The line now names the running step, from the current state alone, with one clock."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import unittest

from match_start_line import HOST_ELAPSED, host_step, players_text, start_line
from startup_progress import PHASES

ROOM = 'ABC123'
MAP = 'DMW_Katabatic_TA'


def room(phase, **match):
    value = {'code': ROOM, 'map': MAP, 'phase': phase}
    if phase != 'setup':
        value['match'] = dict({'id': 'm1', 'map': MAP, 'status': phase}, **match)
    return value


def game(status, progress=None, *, match='m1', role='player', error=None):
    return {'status': status, 'progress': progress, 'matchId': match, 'role': role, 'error': error}


LOADING = {'state': 'loading', 'ready': 0, 'expected': 1, 'required': 1, 'countdownSeconds': None}
COUNTDOWN = {'state': 'countdown', 'ready': 2, 'expected': 2, 'required': 1, 'countdownSeconds': 10}


class StartLineTests(unittest.TestCase):
    def test_guard_every_stage_of_a_start_has_its_own_text_with_one_clock(self):
        stages = [
            (room('starting', progress='Preparing map files (31s elapsed)'), None, 'Starting — server: Preparing map files (12s)'),
            (room('ready', loading=LOADING), game('starting', PHASES['staging_content']),
             'Starting — preparing your game: ' + PHASES['staging_content'] + ' (12s)'),
            (room('ready', loading=LOADING), game('starting', PHASES['loading_match']),
             'Starting — joining: ' + PHASES['loading_match'] + ' (12s)'),
            (room('ready', loading=COUNTDOWN), game('playing'), 'Match starts in 10 seconds — 2/2 loaded'),
        ]
        for value, local, expected in stages:
            with self.subTest(expected=expected):
                self.assertEqual(start_line(value, local, origin=100.0, now=112.9), expected)

    def test_guard_your_own_game_is_named_instead_of_zero_players_loaded(self):
        line = start_line(room('ready', loading=LOADING), game('starting', PHASES['staging_game']), origin=0, now=40)
        self.assertNotIn('0/1', line)
        self.assertIn('preparing your game', line)

    def test_guard_preparing_your_game_needs_this_starters_game_for_this_match_as_a_player(self):
        value = room('ready', loading=LOADING)
        for local in (None, game('starting', match='other'), game('starting', role='spectator'),
                      game('stopped'), game('idle')):
            with self.subTest(local=local):
                line = start_line(value, local, origin=0, now=500)
                self.assertNotIn('preparing your game', line)
                self.assertTrue(line.startswith('Match is running. Select Join game.'))
                self.assertNotIn('(500s)', line)

    def test_guard_no_flash_of_select_join_game_before_the_automatic_join(self):
        # Lobby mutators' review: between ready and the automatic join the own game is idle for a moment.
        for local in (None, game('idle')):
            with self.subTest(local=local):
                line = start_line(room('ready', loading=LOADING), local, origin=0, now=9, join_pending=True)
                self.assertEqual(line, 'Starting — joining: Opening game… (9s)')

    def test_guard_a_failed_own_join_takes_the_main_line(self):
        # Test .001: the join was refused and the bar still said "Waiting for players — 0/1 players loaded".
        line = start_line(room('ready', loading=LOADING), game('idle', match=None), origin=0, now=60,
                          join_error='The prepared game files were refused.')
        self.assertEqual(line, 'Match is running — your game could not join: The prepared game files were refused. '
                               'Select Join game to retry.')
        self.assertNotIn('0/1', line)

    def test_guard_no_team_chosen_says_choose_a_team(self):
        line = start_line(room('ready', loading=LOADING), None, has_team=False, join_pending=False)
        self.assertTrue(line.startswith('Match is running. Choose a team to join.'))
        self.assertNotIn('Select Join game', line)

    def test_left_the_game_during_a_running_match(self):
        line = start_line(room('ready', loading={'state': 'playing'}), game('stopped'), origin=0, now=900)
        self.assertEqual(line, 'Match is running. Select Join game. (Match in progress)')

    def test_your_game_failed_says_so_and_how_to_retry(self):
        line = start_line(room('ready', loading=LOADING), game('failed', error='Steam is not running.'))
        self.assertEqual(line, 'Match is running — your game stopped: Steam is not running. Select Join game to retry.')

    def test_a_teammate_or_restarted_starter_counts_from_its_own_origin(self):
        # The caller passes when this Starter first saw the match; no clock jumps back or comes from the host.
        line = start_line(room('starting', progress='Loading the match (95s elapsed)'), origin=50, now=53)
        self.assertEqual(line, 'Starting — server: Loading the match (3s)')

    def test_guard_the_hosts_own_elapsed_ending_is_removed_exactly(self):
        # The host's format (T3BackEndServer match_allocator): f"{progress} ({elapsed}s elapsed)".
        self.assertEqual(host_step('Preparing map files (51s elapsed)'), 'Preparing map files')
        self.assertEqual(host_step('Checking original game files (3/10) (7s elapsed)'),
                         'Checking original game files (3/10)')
        self.assertEqual(host_step('Registering your place in this match.'), 'Registering your place in this match.')
        self.assertIsNone(HOST_ELAPSED.search('Preparing map files'))

    def test_a_match_prepared_in_advance_shows_no_host_clock(self):
        line = start_line(room('starting', progress='Starting the game server (640s elapsed)'), origin=10, now=14)
        self.assertNotIn('640', line)

    def test_no_clock_once_you_play(self):
        line = start_line(room('ready', loading=COUNTDOWN), game('playing'), origin=0, now=999)
        self.assertNotIn('999', line)

    def test_guard_could_not_start_only_before_the_match_began(self):
        failed = dict(room('failed'), error='This map changed on the server.', errorCode='map_changed')
        self.assertEqual(start_line(failed), 'Match could not start — This map changed on the server.')
        stopped = dict(room('failed'), error='The match stopped on the server because of an error.',
                       errorCode='match_stopped')
        self.assertEqual(start_line(stopped), 'The match stopped on the server because of an error.')
        lost = dict(room('failed'), error='Connection to the game server was lost.', errorCode='match_stopped')
        self.assertEqual(start_line(lost), 'Match stopped — Connection to the game server was lost.')

    def test_an_older_host_without_a_code_keeps_match_phase_text(self):
        self.assertIsNone(start_line(dict(room('failed'), error='The match host reported a problem.')))

    def test_an_unknown_code_still_shows_the_hosts_sentence(self):
        value = dict(room('failed'), error='Something new.', errorCode='brand_new_code')
        self.assertEqual(start_line(value), 'Match could not start — Something new.')

    def test_guard_a_refused_start_shows_until_the_map_changes(self):
        refusal = {'text': 'The server is still checking the map files.', 'room': ROOM, 'map': MAP}
        self.assertEqual(start_line(room('setup'), refusal=refusal),
                         'Match could not start — The server is still checking the map files.')
        moved = dict(room('setup'), map='Other')
        self.assertIsNone(start_line(moved, refusal=refusal))
        self.assertIsNone(start_line(dict(room('setup'), code='ZZZ999'), refusal=refusal))

    def test_guard_no_text_from_an_earlier_stage_stands_in_a_later_one(self):
        refusal = {'text': 'Refused for a reason.', 'room': ROOM, 'map': MAP}
        later = [(room('starting', progress='Preparing map files (1s elapsed)'), None),
                 (room('ready', loading=LOADING), game('starting', PHASES['staging_content'])),
                 (room('ready', loading=LOADING), game('starting', PHASES['loading_match'])),
                 (room('ready', loading=COUNTDOWN), game('playing'))]
        seen = []
        for value, local in later:
            line = start_line(value, local, refusal=refusal, origin=0, now=5)
            self.assertNotIn('Refused for a reason.', line)
            self.assertTrue(line)
            seen.append(line)
        self.assertEqual(len(set(seen)), len(seen))

    def test_restart_final_score_and_setup_stay_with_match_phase_text(self):
        self.assertIsNone(start_line(dict(room('ready'), restart={'stage': 'countdown'})))
        self.assertIsNone(start_line(dict(room('ready'), lastResult={'matchId': 'm1'})))
        self.assertIsNone(start_line(room('setup')))
        self.assertIsNone(start_line(None))

    def test_guard_an_earlier_matchs_result_and_a_finished_restart_do_not_hide_the_line(self):
        # Review: the host keeps lastResult and a 'complete' restart in the room for the whole next match.
        old = {'lastResult': {'matchId': 'm0'}, 'restart': {'stage': 'complete'}}
        line = start_line(dict(room('ready', loading=LOADING), **old), game('starting', PHASES['staging_game']),
                          origin=0, now=4)
        self.assertTrue(line.startswith('Starting — preparing your game'))
        refusal = {'text': 'The server is still checking the map files.', 'room': ROOM, 'map': MAP}
        self.assertEqual(start_line(dict(room('setup'), **old), refusal=refusal),
                         'Match could not start — The server is still checking the map files.')
        for stage in ('countdown', 'draining', 'starting', 'failed'):
            with self.subTest(stage=stage):
                self.assertIsNone(start_line(dict(room('ready'), restart={'stage': stage})))

    def test_a_sentence_that_already_says_it_is_not_repeated(self):
        could_not = dict(room('failed'), error='The server could not start this match. The server operator can '
                         'find the reason in the server log.', errorCode='unknown')
        self.assertTrue(start_line(could_not).startswith('The server could not start this match.'))
        stopped = dict(room('failed'), error='The match stopped on the server because of an error.',
                       errorCode='match_stopped')
        self.assertEqual(start_line(stopped), 'The match stopped on the server because of an error.')

    def test_players_text_covers_every_host_loading_state(self):
        self.assertEqual(players_text(LOADING), 'Waiting for other players — 0/1 loaded')
        self.assertEqual(players_text(COUNTDOWN), 'Match starts in 10 seconds — 2/2 loaded')
        self.assertEqual(players_text({'state': 'transitioning', 'ready': 2, 'expected': 2}),
                         'Starting the match — 2/2 loaded')
        self.assertEqual(players_text({'state': 'playing'}), 'Match in progress')
        self.assertIsNone(players_text(None))


class JoinClockTests(unittest.TestCase):
    """Review of #934: the automatic join keeps the clock from Start; a second Join game restarts it."""

    def desktop(self):
        from types import SimpleNamespace
        import desktop_launcher
        fake = SimpleNamespace(
            controls_busy=False, closing=False, room={'map': MAP, 'match': {'id': 'm1'}}, pending_map=None,
            watch_id=None, clear_match_messages=lambda: None, status=SimpleNamespace(set=lambda _text: None),
            join_failure=None, game=None, game_factory=None, lobby=None, joining_match=None,
            ignore_departed_game_notices=True, join_attempted_match=None, match_origins={'m1': 100.0},
            run_async=lambda work, success: True)
        return fake, desktop_launcher

    def test_guard_the_automatic_join_keeps_the_clock_and_a_second_join_restarts_it(self):
        from unittest.mock import patch
        fake, launcher = self.desktop()
        with patch.object(launcher.time, 'monotonic', return_value=170.0):
            launcher.Desktop.join_game(fake)  # the automatic join after Start
        self.assertEqual((fake.match_origins['m1'], fake.join_attempted_match), (100.0, 'm1'))
        with patch.object(launcher.time, 'monotonic', return_value=900.0):
            launcher.Desktop.join_game(fake)  # Join game again later in the same match
        self.assertEqual(fake.match_origins['m1'], 900.0)

    def test_a_join_that_did_not_start_clears_joining(self):
        fake, launcher = self.desktop()
        fake.run_async = lambda work, success: False
        launcher.Desktop.join_game(fake)
        self.assertIsNone(fake.joining_match)


class ReleaseListTests(unittest.TestCase):
    def test_guard_every_module_the_launcher_imports_ships_in_every_build(self):
        # Review of #934: desktop_launcher imports match_start_line at the top; a build without it would not open.
        import ast
        from pathlib import Path
        import starter_update
        from tools import build_client_release as bcr
        from tools import build_player_release as bpr
        root = Path(__file__).resolve().parent
        # Module-level imports only (also inside a top-level try or if): the launcher can't open without them.
        # Imports inside functions belong to optional parts that ship on their own (the embedded menu's panels).
        tree = ast.parse((root / 'desktop_launcher.py').read_text(encoding='utf-8'))
        nodes, top = list(tree.body), []
        while nodes:
            node = nodes.pop()
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                top.append(node)
            elif isinstance(node, (ast.Try, ast.If)):
                nodes += node.body + node.orelse + [n for h in getattr(node, 'handlers', ()) for n in h.body]
        names = {alias.name.split('.')[0] for node in top if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module.split('.')[0] for node in top
                  if isinstance(node, ast.ImportFrom) and node.module and node.level == 0}
        local = sorted(name + '.py' for name in names if (root / (name + '.py')).is_file())
        self.assertIn('match_start_line.py', local)
        desktop = (root / 'build_desktop_client.py').read_text(encoding='utf-8')
        # The release itself must carry each one; the Starter update list alone is not enough.
        release = set(bcr.RELEASE_FILES) | set(bpr.SOURCE_MEMBERS) | set(bpr.NEW_SOURCE_MEMBERS)
        for name in local:
            with self.subTest(module=name):
                self.assertTrue(name in release or 'lib/' + name in release, name)
        for listed in (bcr.RELEASE_FILES, bpr.SOURCE_MEMBERS, starter_update.ALLOWED):
            self.assertIn('match_start_line.py', listed)
        self.assertIn("'match_start_line.py'", desktop)


if __name__ == '__main__':
    unittest.main()
