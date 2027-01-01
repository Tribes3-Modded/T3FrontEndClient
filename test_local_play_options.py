"""Local Play start options and the one Local Play path (#1085)."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'experimental/direct-hosting/src'))
from community_transport import CommunityConnectionError, CommunityError  # noqa: E402
import direct_client  # noqa: E402
from direct_client import (LocalPlayStartOptions, check_local_play_request, local_play_steps,  # noqa: E402
                           take_local_play_request)
from release_channel import LOCAL_PLAY_ENV, channel_argument, local_play_argument  # noqa: E402

SOURCE = (HERE / 'experimental/direct-hosting/src/direct_client.py').read_text(encoding='utf-8')
MAPS = {'DMW_Katabatic_TA': 'Katabatic', 'DMW_Arena1_TA': 'Arena One', 'Drydock': 'Drydock'}
CAPS = {'lobbyModes': {'ctf': ['DMW_Katabatic_TA', 'Drydock'], 'ta_arena': ['DMW_Arena1_TA'], 'tdm': []},
        'matchRulesEnabled': True, 'matchLimitsEnabled': True, 'mapSessionSync': None}


def request(**changes):
    return {'map': None, 'mode': 'ctf', 'bots': None, 'score': None, 'start': False, **changes}


class OptionsTest(unittest.TestCase):
    def test_all_options(self):
        """Guard for local-play-options: the options become one request; other arguments pass through."""
        found, rest = local_play_argument(['--channel', 'test', '--local-play', '--map', 'Katabatic',
                                           '--mode=Arena', '--bots', '6', '--start', '--classic'])
        self.assertEqual(found, request(map='Katabatic', mode='ta_arena', bots=6, start=True))
        self.assertEqual(rest, ['--channel', 'test', '--classic'])
        self.assertEqual(channel_argument(rest)[0], 'test')

    def test_score_limit(self):
        self.assertEqual(local_play_argument(['--local-play', '--score', '3'])[0], request(score=3))
        self.assertEqual(local_play_argument(['--local-play', '--score=0'])[0], request(score=0))

    def test_no_local_play(self):
        self.assertEqual(local_play_argument(['--classic']), (None, ['--classic']))

    def test_defaults(self):
        self.assertEqual(local_play_argument(['--local-play'])[0], request())

    def test_wrong_values_say_what_is_wrong(self):
        """Guard for local-play-options: every wrong value stops with a message for the player."""
        cases = {('--map', 'X'): '--map works only with --local-play',
                 ('--start',): '--start works only with --local-play',
                 ('--local-play', '--mode', 'duel'): 'not a match mode. Use ctf, tdm or arena',
                 ('--local-play', '--bots', '13'): 'from 0 to 12',
                 ('--local-play', '--bots', 'many'): 'from 0 to 12',
                 ('--local-play', '--map'): '--map needs a value',
                 ('--local-play', '--map', '--start'): '--map needs a value',
                 ('--local-play', '--bots', '1', '--bots=2'): 'given twice',
                 ('--local-play', '--score', '51'): 'from 1 to 50, or 0 for no limit',
                 ('--local-play', '--mode', 'arena', '--score', '3'): 'does not apply to Arena',
                 ('--score', '3'): '--score works only with --local-play'}
        for args, text in cases.items():
            with self.subTest(args=args), self.assertRaises(ValueError) as caught:
                local_play_argument(list(args))
            self.assertIn(text, str(caught.exception))

    def test_the_request_is_taken_once(self):
        environ = {LOCAL_PLAY_ENV: json.dumps(request(map='Drydock'))}
        self.assertEqual(take_local_play_request(environ), request(map='Drydock'))
        self.assertIsNone(take_local_play_request(environ))  # a restart of the window does not repeat it
        self.assertIsNone(take_local_play_request({LOCAL_PLAY_ENV: '{"map": 1}'}))
        old = {'map': None, 'mode': 'ctf', 'bots': 2, 'start': True}  # written before --score
        self.assertEqual(take_local_play_request({LOCAL_PLAY_ENV: json.dumps(old)}), request(bots=2, start=True))


class LaunchWiringTest(unittest.TestCase):
    def test_the_bat_passes_its_options_on(self):
        """Guard for local-play-options: the bat hands its arguments to the Starter."""
        bat = (HERE / 'branding/Start Phoenix Rising.bat').read_text(encoding='utf-8')
        self.assertIn('clan_wars_windows.pyw" %*', bat)

    def test_the_launcher_carries_the_request_to_the_classic_starter(self):
        pyw = (HERE / 'branding/clan_wars_windows.pyw').read_text(encoding='utf-8')
        carrier = pyw[pyw.index('def local_play_request():'):pyw.index('def launch(on_ready):')]
        self.assertIn('local_play_argument(sys.argv[1:])', carrier)
        self.assertIn('os.environ[LOCAL_PLAY_ENV] = json.dumps(request)', carrier)
        self.assertIn("os.environ['PHOENIX_STARTER_CLASSIC'] = '1'", carrier)
        self.assertIn('local_play_request()', pyw[pyw.index('def launch(on_ready):') - 200:])

    def test_local_play_skips_the_server_sign_in(self):
        self.assertIn("'local_play': None if embedded else take_local_play_request()", SOURCE)
        self.assertIn('connection = None if local_request is not None else', SOURCE)
        self.assertIn('gui.hold_start_options(local_request)', SOURCE)  # played after the first job (#1101)


class CheckRequestTest(unittest.TestCase):
    def test_map_by_id_or_name(self):
        self.assertEqual(check_local_play_request(request(map='drydock'), MAPS, CAPS), ('Drydock', 'ctf'))
        self.assertEqual(check_local_play_request(request(map='katabatic'), MAPS, CAPS), ('DMW_Katabatic_TA', 'ctf'))
        self.assertEqual(check_local_play_request(request(), MAPS, CAPS), (None, 'ctf'))

    def test_wrong_map_or_mode_lists_what_is_allowed(self):
        """Guard for local-play-options: a map or mode the host does not offer stops before any lobby."""
        with self.assertRaises(CommunityError) as caught:
            check_local_play_request(request(map='Nowhere'), MAPS, CAPS)
        self.assertIn('not installed for Local Play. Maps: Arena One, Drydock, Katabatic', str(caught.exception))
        with self.assertRaises(CommunityError) as caught:
            check_local_play_request(request(map='Drydock', mode='ta_arena'), MAPS, CAPS)
        self.assertIn('cannot be played as Arena (Tribes: Ascend). Maps for it: Arena One', str(caught.exception))
        with self.assertRaises(CommunityError) as caught:
            check_local_play_request(request(mode='tdm'), MAPS, CAPS)  # a mode with no maps
        self.assertIn('Modes: Arena (Tribes: Ascend), Capture the Flag', str(caught.exception))

    def test_two_maps_with_one_name_need_the_id(self):
        maps = {'A_Crossfire_T2': 'Crossfire', 'B_Crossfire_TA': 'Crossfire'}
        with self.assertRaises(CommunityError) as caught:
            check_local_play_request(request(map='Crossfire'), maps, {})
        self.assertIn('Use its id: A_Crossfire_T2, B_Crossfire_TA', str(caught.exception))


class FakeLocalClient:
    team_slots = 7  # a host with 14 match slots
    close_polls = 0  # state reads while a changed native rule closes the prepared match (lobby_controller)

    def __init__(self, *, team=None, caps=CAPS):
        self.caps, self.calls, self.server_maps, self.team = caps, [], MAPS, team
        self.closing = 0

    def capabilities(self):
        self.calls.append(('capabilities',))
        return dict(self.caps)

    def room(self, **changes):
        room = {'code': 'ABC234', 'playerId': 'p1', 'map': 'DMW_Katabatic_TA',
                'players': [{'id': 'p1', 'team': self.team}],
                'matchLimits': getattr(self, 'room_limits', {'scoreLimit': None, 'matchMinutes': None}),
                'rules': {'botCount': getattr(self, 'bots', 0)},
                'preparation': {'status': 'stopping' if self.closing else 'ready'}}
        room.update(changes)
        return room

    def create(self, name, **options):
        self.calls.append(('create', name, options))
        return self.room(map=options.get('map_id', 'DMW_Katabatic_TA'))

    def action(self, operation, **data):
        self.calls.append((operation, data))
        if operation == 'rules' and data.get('botCount', 0) > self.team_slots:  # lobby_controller's own check
            raise CommunityError(f'Players and bots must fit within the {2 * self.team_slots} match slots.')
        if operation == 'rules':
            self.bots = data.get('botCount', getattr(self, 'bots', 0))
            self.closing = self.close_polls  # a changed native rule closes the prepared match
        if operation == 'state' and self.closing:
            self.closing -= 1
        if operation == 'start' and self.closing:
            raise CommunityError('The previous preparation is still closing. Please try again shortly.', 409)
        if operation == 'team':
            self.team = data['team']
        if operation == 'start':
            return self.room(match={'id': '0' * 32, 'status': 'starting'})
        return self.room(map=data.get('map', 'Drydock'))


class StepsTest(unittest.TestCase):
    def test_the_one_path_in_order(self):
        """Guard for local-play-options: lobby with map and mode, bots, team, start, in that order."""
        client = FakeLocalClient()
        room = local_play_steps(client, 'Tester', request(map='Arena One', mode='ta_arena', bots=4, start=True))
        self.assertEqual(client.calls, [('capabilities',),
                                        ('create', 'Tester', {'mode': 'ta_arena', 'map_id': 'DMW_Arena1_TA'}),
                                        ('rules', {'botCount': 4}), ('team', {'team': 'blue'}), ('start', {})])
        self.assertEqual(room['match']['status'], 'starting')

    def test_a_map_the_create_did_not_take_is_set_after(self):
        client = FakeLocalClient()  # CTF on a host without map session sync: the create takes no map
        local_play_steps(client, 'Tester', request(map='Drydock'))
        self.assertEqual(client.calls[1:3], [('create', 'Tester', {}), ('map', {'map': 'Drydock'})])

    def test_score_limit_keeps_the_time_limit(self):
        client = FakeLocalClient(team='blue')
        client.room_limits = {'scoreLimit': None, 'matchMinutes': 20}
        local_play_steps(client, 'Tester', request(score=3))
        self.assertEqual(client.calls[-1], ('rules', {'matchLimits': {'scoreLimit': 3, 'matchMinutes': 20}}))

    def test_a_placed_player_keeps_the_team_and_no_start_waits(self):
        client = FakeLocalClient(team='red')  # T3BackEndServer#1592: the host placed the player
        local_play_steps(client, 'Tester', request())
        self.assertEqual([call[0] for call in client.calls], ['capabilities', 'create'])

    def test_a_wrong_map_makes_no_lobby(self):
        client = FakeLocalClient()
        with self.assertRaises(CommunityError):
            local_play_steps(client, 'Tester', request(map='Nowhere', start=True))
        self.assertEqual(client.calls, [('capabilities',)])

    def test_bots_need_the_hosts_bot_setting(self):
        client = FakeLocalClient(caps={**CAPS, 'matchRulesEnabled': False})
        with self.assertRaises(CommunityError) as caught:
            local_play_steps(client, 'Tester', request(bots=2))
        self.assertIn('no bot setting', str(caught.exception))


class KitRunTest(unittest.TestCase):
    """The first kit run (Dec 31): --bots 12 on a host whose teams take 7 was refused without a word."""

    def test_bots_above_the_team_size_stop_with_the_reason_and_a_log_line(self):
        """Guard for local-play-options: a refused step is named, logged, and nothing after it is sent."""
        lines = []
        client = FakeLocalClient(caps={**CAPS, 'lobbyBotFill': True})
        with self.assertRaises(CommunityError) as caught:
            local_play_steps(client, 'Tester', request(map='Drydock', bots=12, score=3,
                                     start=True), log=lambda line, **_: lines.append(line))
        text = str(caught.exception)
        self.assertIn('the host refused --bots 12 (Players and bots must fit within the 14 match slots.)', text)
        self.assertIn('set the bots there and select Start match', text)
        self.assertLess(len(text), 160)  # one status line
        self.assertEqual(lines, ['LOCAL_PLAY|failed|step=bots|Players and bots must fit within the 14 match slots.'])
        self.assertEqual([call[0] for call in client.calls][-1], 'rules')  # no score, team or start after it

    def test_a_finished_path_logs_what_it_set(self):
        lines = []
        local_play_steps(FakeLocalClient(), 'Tester', request(bots=7, start=True),
                         log=lambda line, **_: lines.append(line))
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith('LOCAL_PLAY|ready|'), lines[0])
        self.assertIn('|start=True', lines[0])

    def test_a_lost_connection_keeps_its_class_and_code(self):
        """Guard for local-play-options: the window's own handling of a lost host or an invalid session still runs."""
        class Dropping(FakeLocalClient):
            def action(self, operation, **data):
                if operation == 'start':
                    raise CommunityConnectionError('The local host stopped answering.', 'gone')
                return super().action(operation, **data)
        with self.assertRaises(CommunityConnectionError) as caught:
            local_play_steps(Dropping(team='blue'), 'Tester', request(start=True), log=lambda *a, **k: None)
        self.assertEqual(caught.exception.code, 'gone')
        self.assertIn('starting the match', str(caught.exception))

    def test_an_invalid_session_keeps_its_code(self):
        class Invalid(FakeLocalClient):
            def capabilities(self):
                raise CommunityError('Sign in again.', 'session_invalid')
        with self.assertRaises(CommunityError) as caught:
            local_play_steps(Invalid(), 'Tester', request(), log=lambda *a, **k: None)
        self.assertEqual(caught.exception.code, 'session_invalid')

    def test_any_step_failure_is_logged(self):
        lines = []
        with self.assertRaises(CommunityError):
            local_play_steps(FakeLocalClient(), 'Tester', request(map='Nowhere'),
                             log=lambda line, **_: lines.append(line))
        self.assertTrue(lines and lines[0].startswith('LOCAL_PLAY|failed|step=check|'), lines)


class ReadyTextTest(unittest.TestCase):
    def test_a_start_without_bots_says_so(self):
        """Guard for local-play-options: nothing set the bots, so the status says the match has none."""
        starting = {'match': {'status': 'starting'}, 'rules': {'botCount': 0}}
        text = direct_client.local_play_ready_text(starting, request(start=True))
        self.assertIn('Starting the match', text)
        self.assertIn('No bots: none were set. Add --bots N', text)
        self.assertIn('No bots (--bots 0)', direct_client.local_play_ready_text(starting, request(bots=0)))
        with_bots = {'match': {'status': 'starting'}, 'rules': {'botCount': 4}}
        self.assertNotIn('No bots', direct_client.local_play_ready_text(with_bots, request(bots=4)))
        self.assertIn('Select Start match', direct_client.local_play_ready_text({'rules': {'botCount': 2}}, request()))


class OneOwnerTest(unittest.TestCase):
    def test_leaving_local_play_stops_the_host_it_started(self):
        """Guard for local-play-options: the host Local Play started stops when Local Play closes."""
        start = SOURCE[SOURCE.index('        def start_local_host('):]
        self.assertIn('self.local_play_owned = server if open_when_ready else None', start[:600])
        close = SOURCE[SOURCE.index('class LocalDesktop(Desktop):'):]
        close = close[close.index('                def close(self):'):][:900]
        self.assertIn('if owner.local_play_owned is server:', close)
        self.assertIn('if owner.stop_local_host(server):', close)
        refused = close[close.index('if owner.stop_local_host(server):'):]
        self.assertIn('the local host is still running', refused[:500])  # a refused stop is said, host kept owned
        stop = SOURCE[SOURCE.index('        def stop_local_host('):][:600]
        self.assertIn('return self.run_async(server.stop, stopped)', stop)

    def test_the_entry_and_the_options_share_the_path(self):
        self.assertIn('self.start_local_host(open_when_ready=True, request=request)', SOURCE)
        self.assertIn('self.open_local_host(request)', SOURCE)
        runner = SOURCE[SOURCE.index('                def run_local_play(self, request):'):]
        runner = runner[:runner.index('\n                def ', 1)]  # the whole method
        self.assertIn('local_play_steps(self.lobby, name, request, learn=learn)', runner)

    def test_the_exit_question_names_the_owned_host(self):
        local = SOURCE[SOURCE.index('class LocalDesktop(Desktop):'):][:1200]
        self.assertIn('return server if owner.local_play_owned is server else None', local)


class StartOptionsTest(unittest.TestCase):
    """T3FrontEndClient#1101: start options wait for the Starter's first job, and a dropped start says why in the log."""

    class Var:
        def __init__(self):
            self.value = ''

        def get(self):
            return self.value

        def set(self, value):
            self.value = value

    def starter(self):
        test = self

        class Base:
            def __init__(self):
                self.calls, self.status = [], test.Var()
                self.closing, self.controls_busy, self.capabilities_loaded = False, True, False

            def poll(self):
                self.calls.append('poll')

            def play_local(self, request=None):
                self.calls.append(('play', request))

        class Starter(LocalPlayStartOptions, Base):
            pass
        return Starter()

    @staticmethod
    def logged(starter, *steps):
        lines = []
        with mock.patch('builtins.print', lambda *a, **k: lines.append(' '.join(map(str, a)))):
            for step in steps:
                step(starter)
        return lines

    def test_held_options_wait_while_busy_then_play_once_after_success(self):
        """Guard for local-play-start-options: nothing plays while the first job runs; then exactly once."""
        starter = self.starter()
        starter.hold_start_options({'bots': 12})

        def job_succeeds(s):
            s.controls_busy, s.capabilities_loaded = False, True
        lines = self.logged(starter, lambda s: s.poll(), job_succeeds, lambda s: s.poll(), lambda s: s.poll())
        self.assertEqual(starter.calls, ['poll', 'poll', ('play', {'bots': 12}), 'poll'])
        self.assertEqual(lines, ['LOCAL_PLAY|start options|running after the first job|caps=ok'])

    def test_a_failed_first_job_still_plays_them(self):
        """Guard for local-play-start-options: a Local Play start uses OfflineLobby, whose first job always fails."""
        starter = self.starter()
        starter.hold_start_options({'bots': 12})

        def job_fails(s):
            s.controls_busy = False  # poll reads the error reply and clears busy; set_capabilities never runs
        lines = self.logged(starter, job_fails, lambda s: s.poll())
        self.assertEqual(starter.calls, ['poll', ('play', {'bots': 12})])
        self.assertEqual(lines, ['LOCAL_PLAY|start options|running after the first job|caps=failed'])

    def test_options_held_after_the_first_job_play_at_the_next_poll(self):
        """Guard for local-play-start-options: a first job that had already finished doesn't strand the request."""
        starter = self.starter()
        starter.controls_busy, starter.capabilities_loaded = False, True
        starter.hold_start_options({'bots': 12})
        lines = self.logged(starter, lambda s: s.poll())
        self.assertEqual(starter.calls, ['poll', ('play', {'bots': 12})])
        self.assertEqual(lines, ['LOCAL_PLAY|start options|running after the first job|caps=ok'])

    def test_closing_first_is_logged(self):
        """Guard for local-play-start-options: a Starter closed before it was free says so and plays nothing."""
        starter = self.starter()
        starter.hold_start_options({'bots': 12})

        def close(s):
            s.closing = True
        lines = self.logged(starter, close, lambda s: s.poll(), lambda s: s.poll())
        self.assertEqual(starter.calls, ['poll', 'poll'])
        self.assertEqual(lines, ['LOCAL_PLAY|not started|the Starter closed first'])

    def test_a_starter_that_stays_busy_drops_it_with_a_line(self):
        """Guard for local-play-start-options: a Starter busy past the wait drops the request and says so, once."""
        starter, now = self.starter(), [1000.0]
        starter.start_options_clock = lambda: now[0]
        starter.hold_start_options({'bots': 12})

        def later(seconds):
            def step(_s):
                now[0] += seconds
            return step
        lines = self.logged(starter, later(direct_client.LOCAL_PLAY_START_WAIT - 1), lambda s: s.poll(),
                            later(1), lambda s: s.poll(), lambda s: s.poll())
        self.assertEqual(starter.calls, ['poll', 'poll', 'poll'])
        self.assertEqual(lines, ['LOCAL_PLAY|not started|The Starter stayed busy, so Local Play did not start. '
                                 'Select Local Play to try again.'])
        self.assertIn('stayed busy', starter.status.get())

    def test_a_dropped_request_is_logged(self):
        """Guard for local-play-start-options: a request that doesn't go ahead names why in the log."""
        starter = self.starter()
        lines = self.logged(
            starter,
            lambda s: s.local_play_not_started({'bots': 12}, 'Local Play opens when you are not in a lobby or match.'),
            lambda s: s.local_play_not_started(None, 'The Starter is busy. Try Local Play again in a moment.'))
        self.assertEqual(lines, ['LOCAL_PLAY|not started|Local Play opens when you are not in a lobby or match.'])
        self.assertEqual(starter.status.get(), 'The Starter is busy. Try Local Play again in a moment.')

    def test_the_trigger_is_the_poll_not_the_capabilities_reply(self):
        """Guard for local-play-start-options, and its dependency: a Local Play start gets OfflineLobby, whose
        capabilities request always fails, so waiting for set_capabilities (the Dec 31 kit patch) never plays."""
        mixin = SOURCE[SOURCE.index('class LocalPlayStartOptions:'):]
        mixin = mixin[:mixin.index('\n\n\n')]
        self.assertIn('    def poll(self):\n        super().poll()\n        self.play_held_start_options()', mixin)
        self.assertNotIn('def set_capabilities', mixin)
        self.assertIn("caps = 'ok' if getattr(self, 'capabilities_loaded', False) else 'failed'", mixin)
        self.assertIn('connection = None if local_request is not None else', SOURCE)
        with self.assertRaises(direct_client.CommunityConnectionError):
            direct_client.OfflineLobby().capabilities()

    def test_the_starter_holds_its_options_and_every_stop_is_logged(self):
        """Guard for local-play-start-options: the wiring in show_direct_starter and its Local Play window."""
        self.assertIn('class DirectDesktop(LocalPlayStartOptions, ClusterLobbyBrowser, Desktop):', SOURCE)
        self.assertIn('gui.hold_start_options(local_request)', SOURCE)
        self.assertNotIn('after_idle(gui.play_local', SOURCE)
        play = SOURCE[SOURCE.index('        def play_local(self, request=None):'):]
        play = play[:play.index('        def start_local_host(')]
        self.assertEqual(play.count('self.local_play_not_started(request, '), 2)
        self.assertNotIn('self.status.set(\'Local Play opens', play)
        self.assertIn("self.local_play_not_started(request, 'The Starter is busy. Try Local Play again in a moment.')",
                      SOURCE)
        runner = SOURCE[SOURCE.index('                def run_local_play(self, request):'):]
        runner = runner[:runner.index('\n                def ', 1)]  # the whole method
        self.assertIn("owner.local_play_not_started(request, 'Leave this lobby first", runner)
        self.assertIn("owner.local_play_not_started(request, f'No player name for Local Play: {exc}')", runner)
        self.assertIn('LocalDesktop(window, client, factory, map_sync=local_sync,\n'
                      '                                              steam_name_loader=(lambda: self.steam_name or '
                      'loader()) if loader else None)', SOURCE)


if __name__ == '__main__':
    unittest.main()
