import gc
import os
import sys
import json
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent / 'src'))
from direct_client import CommunityError, DirectClient, DirectGame, PublicCTFPanel
from steam_identity import SteamIdentityError


class PublicHoverTest(unittest.TestCase):
    def test_open_team_and_play_tips_follow_host_polls(self):
        panel = PublicCTFPanel.__new__(PublicCTFPanel)
        panel.tk = Mock()
        panel.team_lists = {}
        panel.empty_roster = Mock()
        panel.team_buttons = {'auto': Mock(), 'blue': Mock()}
        panel.team_reasons = {}
        panel.tooltip = None
        panel.play_now = Mock()
        panel.play_now.winfo_rootx.return_value = 10
        panel.play_now.winfo_width.return_value = 100
        panel.tk.Toplevel.return_value.winfo_reqwidth.return_value = 80

        def refresh(reason):
            panel.render_teams({'joinChoices': dict.fromkeys(panel.team_buttons, reason)}, True)

        refresh('Wait 10s')
        button = panel.team_buttons['blue']
        for widget in (button, panel.play_now):
            widget.winfo_rooty.return_value = 10
            widget.winfo_height.return_value = 30
        button.cget.return_value = 'disabled'
        panel.show_team_reason(button, 'blue')
        refresh('Wait 8s')
        panel.tk.Label.return_value.configure.assert_called_with(text='Wait 8s')
        refresh(None)
        self.assertIsNone(panel.tooltip)
        refresh('Wait 5s')
        panel.show_play_help(SimpleNamespace(widget=panel.play_now))
        refresh('Wait 3s')
        label = panel.tk.Label.return_value
        self.assertTrue(label.configure.call_args.kwargs['text'].endswith('Wait 3s'))
        refresh(True)
        self.assertIn('unavailable', label.configure.call_args.kwargs['text'])
        refresh(None)
        self.assertNotIn('Wait', label.configure.call_args.kwargs['text'])
        self.assertIn('automatic team balance', label.configure.call_args.kwargs['text'])
        self.assertEqual(panel.tk.Toplevel.call_count, 2)


class PublicTargetWaitTest(unittest.TestCase):
    def test_cold_public_round_gets_a_seat_after_old_deadline(self):
        now = 0

        def advance(seconds):
            nonlocal now
            now += seconds

        def state():
            return {'team': 'blue', 'id': 'public', 'round': 1,
                    'map': 'Katabatic', 'target': {'grant': True} if now >= 60 else None}

        lobby = SimpleNamespace(public_state=state, lock=threading.Lock(),
                                _validated_target=Mock(return_value={'endpoint': 'loopback'}))
        with patch('direct_client.time.monotonic', side_effect=lambda: now), \
                patch('direct_client.time.sleep', side_effect=advance):
            result = DirectClient.public_target(lobby)
        self.assertEqual(result['publicRound'], ('public', 1))
        self.assertEqual(now, 60)

    def test_cancelled_wait_does_not_allocate_a_grant_returned_in_flight(self):
        cancelled = threading.Event()

        def state():
            cancelled.set()
            return {'team': 'blue', 'target': {'grant': True}}

        lobby = SimpleNamespace(public_state=state, _validated_target=Mock())
        with self.assertRaisesRegex(CommunityError, 'join cancelled'):
            DirectClient.public_target(lobby, cancelled=cancelled.is_set)
        lobby._validated_target.assert_not_called()


class PublicNameTest(unittest.TestCase):
    def test_public_join_uses_the_selected_name_or_reports_why_it_is_unavailable(self):
        panel = PublicCTFPanel.__new__(PublicCTFPanel)
        calls, status = [], []
        panel.status = SimpleNamespace(set=status.append)
        panel.team_buttons = {'auto': SimpleNamespace(cget=lambda _: 'normal'),
                              'blue': SimpleNamespace(cget=lambda _: 'normal')}
        panel.tooltip = None
        panel.desktop = SimpleNamespace(
            game=SimpleNamespace(start_public=lambda name, *, team: calls.append((name, team))),
            player_name_for_action=lambda: 'Warrior Name')
        panel.submit = lambda _action, work: work()
        panel.start('blue')
        self.assertEqual(calls, [('Warrior Name', 'blue')])

        def unavailable():
            raise SteamIdentityError('Set a Warrior Name in Settings.')

        panel.desktop.player_name_for_action = unavailable
        panel.start()
        self.assertEqual(calls, [('Warrior Name', 'blue')])
        self.assertEqual(status[-1], 'Set a Warrior Name in Settings.')


    def test_roster_counts_balance_reason_and_rejoin_render_in_tk(self):
        root = tk.Tk()
        root.geometry('660x480+0+0')
        root.attributes('-alpha', 0)
        # Collect this test's Tk objects on the main thread once the root is gone. Left to the cyclic collector,
        # they can be freed on a later test's worker thread, and Tcl aborts ("Tcl_AsyncDelete ... wrong thread").
        self.addCleanup(gc.collect)
        self.addCleanup(root.destroy)
        from desktop_launcher import Desktop
        desktop = SimpleNamespace(root=root, sidebar=tk.Frame(root), embedded=False, closing=True,
                                  show_panel=lambda _: None)
        desktop.schedule_ui = root.after
        desktop.label = lambda *args, **kwargs: Desktop.label(desktop, *args, **kwargs)
        desktop.panel_heading = lambda *args, **kwargs: Desktop.panel_heading(desktop, *args, **kwargs)
        desktop.button = lambda *args, **kwargs: Desktop.button(desktop, *args, **kwargs)
        panel = PublicCTFPanel(tk, desktop, SimpleNamespace(public_only=False))
        panel.panel.pack(fill='both', expand=True)
        state = {'teams': {'blue': ['Alice'], 'red': ['Bob', 'Carol']},
                 'joinChoices': {'auto': None, 'blue': None, 'red': 'Joining Team B would unbalance the teams.'}}
        panel.render_teams(state, True)
        root.update()
        self.assertEqual(panel.team_lists['red'][2].get(0, 'end'), ('Bob', 'Carol'))
        self.assertEqual(panel.team_lists['blue'][1].cget('text'), 'Team A (1)')
        button = panel.team_buttons['red']
        self.assertEqual((button.cget('text'), button.cget('state')), ('Join B (2)', 'disabled'))
        self.assertTrue(all(widget.winfo_ismapped() for widget in panel.team_buttons.values()))
        panel.show_team_reason(button, 'red')
        self.assertIn('unbalance', panel.tooltip.winfo_children()[0].cget('text'))
        panel.hide_team_reason()
        panel.render_teams({'teamCounts': {'blue': 0, 'red': 3},
                            'joinChoices': {'auto': None, 'blue': 'Wait 10s before switching teams again.',
                                            'red': None}}, True)
        self.assertEqual(panel.team_lists['red'][2].get(0, 'end'), ())
        self.assertEqual(panel.team_lists['blue'][1].cget('text'), 'Team A (0)')
        self.assertEqual(button.cget('text'), 'Join B (3)')
        self.assertEqual(panel.team_buttons['blue'].cget('state'), 'disabled')
        self.assertEqual(panel.team_buttons['auto'].cget('state'), 'normal')
        panel.render_teams({'teamCounts': {'blue': True, 'red': 3}}, True)
        self.assertEqual(button.cget('text'), 'Join B')
        panel.render_teams(dict(state, rejoin=True, joinChoices={
            'auto': None, 'blue': 'Rejoin your previous team.', 'red': 'Rejoin your previous team.'
        }), True)
        self.assertEqual(panel.team_buttons['auto'].cget('text'), 'Rejoin')
        self.assertEqual(panel.team_buttons['blue'].cget('state'), 'disabled')

    def test_explicit_team_uses_the_new_request_and_auto_uses_the_legacy_shape(self):
        lobby = SimpleNamespace(_public=lambda action, **request: (action, request))
        self.assertEqual(DirectClient.public_join(lobby, 'Player'), ('join', {'name': 'Player'}))
        self.assertEqual(DirectClient.public_join(lobby, 'Player', team='red'),
                         ('join', {'name': 'Player', 'team': 'red'}))


class PublicRoundReconnectTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'lib').mkdir()
        (root / 'source').mkdir()
        (root / 'lib/owned_native_session.py').write_text('')
        (root / 'package-manifest.json').write_text(json.dumps({'startup_contract': 'verified-child-map-v1'}))
        self.current = ('public-server', 1)
        self.map = 'Katabatic'
        self.calls = []
        self.launched = {}
        self.closing = threading.Event()
        self.cleanup_allowed = threading.Event()
        self.successor_started = threading.Event()
        lobby = SimpleNamespace(test_source=None, public_map=self.target, public_target=lambda **_: self.target(),
                                public_join=lambda name: self.calls.append(('join', name)),
                                public_leave=lambda: self.calls.append(('leave', None)))
        self.game = DirectGame(lobby, root, root / 'source', root / 'workspace', root / 'control',
                               catalog_loader=lambda _: {'Katabatic': 'a'*64, 'Drydock': 'a'*64})
        self.game.owner.run_owned_job = self.run_owned_job
        self.addCleanup(self.finish)

    def finish(self):
        self.cleanup_allowed.set()
        self.game.stop()
        self.game.wait(5)

    def target(self):
        return {'map': self.map, 'contentHash': 'a'*64, 'endpoint': '127.0.0.1:18501',
                'publicRound': self.current, 'flagIndicators': True}

    def run_owned_job(self, argv, cwd, env, artifacts, *, budget, cancellation_path):
        self.launched[self.game.public_round] = argv
        self.calls.append(('process', self.game.public_round))
        if self.game.public_round[1] == 2:
            self.successor_started.set()
        deadline = time.monotonic() + 5
        while not cancellation_path.is_file() and time.monotonic() < deadline:
            time.sleep(.01)
        self.closing.set()
        if not self.cleanup_allowed.wait(5):
            raise RuntimeError('Timed out waiting for test cleanup.')
        self.calls.append(('cleaned', self.game.public_round))
        return {'status': 'cancelled_by_owner_request', 'job_active_processes_after_cleanup': 0}

    def begin_rotation(self, **options):
        self.assertEqual(self.game.start_public('Player'), 'starting')
        self.current = ('public-server', 2)
        self.map = 'Drydock'
        results = []
        thread = threading.Thread(target=lambda: results.append(self.game.continue_public(self.current, **options)))
        thread.start()
        self.addCleanup(thread.join, 6)
        self.assertTrue(self.closing.wait(5))
        return thread, results

    def test_join_b_starts_a_sleeping_server_before_waiting_for_the_target(self):
        lobby = self.game.lobby
        lobby.public_map = lambda: dict(self.target(), phase='idle')
        lobby.public_join = lambda name, *, team: self.calls.append(('join', name, team))
        self.assertEqual(self.game.start_public('Player', team='red'), 'starting')
        self.assertEqual(self.calls[0], ('join', 'Player', 'red'))
        self.assertEqual(sum(item[0] == 'join' for item in self.calls), 1)

    def test_successor_waits_for_cleanup_and_keeps_seat(self):
        published = []
        thread, results = self.begin_rotation(on_stopping=published.append)
        notice = self.game.snapshot()
        reason = json.loads((self.game.current_artifacts / 'stop.json').read_text())['reason']
        self.assertEqual(self.calls, [('join', 'Player'), ('process', ('public-server', 1))])
        self.cleanup_allowed.set()
        thread.join(5)
        self.assertEqual(notice['status'], 'stopping')
        self.assertEqual(notice['progress'], 'Round ended. The Starter is closing TRIBES 3 to start the next round.')
        self.assertEqual(reason, notice['progress'])
        self.assertEqual(published, [reason])
        self.assertIn('Restarting TRIBES 3 for the next round.', self.game.snapshot()['progress'])
        self.assertEqual(results, ['starting'])
        self.assertEqual(self.game.public_round, self.current)
        self.assertTrue(self.successor_started.wait(5))
        argv = self.launched[self.current]
        self.assertEqual(argv[argv.index('--expected-map') + 1], 'Drydock')
        self.assertIn('--show-flag-indicators', argv)
        self.assertEqual(self.calls[:4], [('join', 'Player'), ('process', ('public-server', 1)),
                                          ('cleaned', ('public-server', 1)), ('join', 'Player')])
        self.assertNotIn(('leave', None), self.calls)

    def test_leave_while_old_round_closes_cancels_successor(self):
        thread, results = self.begin_rotation()
        self.game.stop()
        self.cleanup_allowed.set()
        thread.join(5)
        self.assertEqual(results, ['stopped'])
        self.assertEqual(self.calls[-2:], [('cleaned', ('public-server', 1)), ('leave', None)])
        self.assertEqual(self.calls.count(('join', 'Player')), 1)
        self.assertIsNone(self.game.snapshot()['progress'])

    def test_leave_during_cleanup_releases_without_starting_a_successor(self):
        cancel = threading.Event()
        thread, results = self.begin_rotation(cancel=cancel)
        with patch.object(self.game, 'start_public', wraps=self.game.start_public) as start:
            cancel.set()
            self.cleanup_allowed.set()
            thread.join(5)
            self.assertEqual(results, ['stopped'])
            start.assert_not_called()
        self.assertEqual(self.calls[-2:], [('cleaned', ('public-server', 1)), ('leave', None)])

    def test_ubuntu_leave_while_closing_does_not_start_the_next_round(self):
        import ubuntu_join_worker as worker

        directory = self.game.workspace / 'handoff'
        directory.mkdir()
        request = directory / 'claimed.json'
        request.write_text(json.dumps(dict(role='public', name='Player', connection={},
                                           code='test', token='test', player='test')))
        stamp = time.time() - 1  # Keep the handoff in the past even with a coarse Windows clock.
        os.utime(request, (stamp, stamp))
        lobby = self.game.lobby
        lobby.capabilities, lobby.close = lambda: {}, Mock()

        def poll(*, renew):
            self.current = ('public-server', 2)
            return dict(id=self.current[0], phase='playing', round=2)

        def play(*args, **kwargs):
            run = self.game.workspace / 'client-000000000001'
            run.mkdir(exist_ok=True)
            (run / 'events.txt').write_text('REMOTE_PAWN_READY|role=client\n')
            self.game.run = run
            return self.run_owned_job(*args, **kwargs)

        publish = worker.status

        def leave(path, phase, **kwargs):
            publish(path, phase, **kwargs)
            if phase == 'stopping':
                self.assertTrue(self.closing.wait(5))
                (path / 'cancel').touch()  # The GUI can still receive Leave while the worker waits.
                self.cleanup_allowed.set()

        lobby.public_state = poll
        self.game.owner.run_owned_job = play
        direct = SimpleNamespace(DirectClient=Mock(return_value=lobby), DirectGame=Mock(return_value=self.game))
        with (patch.dict(sys.modules, direct_client=direct, map_sync=SimpleNamespace(MapSync=Mock())),
              patch.object(worker, 'status', side_effect=leave),
              patch.object(self.game, 'start_public', wraps=self.game.start_public) as start):
            self.assertEqual(worker.serve(directory, directory, directory, directory, None), 0)
        self.assertEqual(self.calls, [('join', 'Player'), ('process', ('public-server', 1)),
                                      ('cleaned', ('public-server', 1)), ('leave', None)])
        start.assert_called_once_with('Player')
        self.assertEqual(json.loads((directory / 'status.json').read_text())['status'], 'stopped')

    def check_leave_during_new_round(self, step, expected):
        cancel = threading.Event()
        thread, results = self.begin_rotation(cancel=cancel)
        calls = []

        def visit(name):
            calls.append(name)
            if name == step:
                cancel.set()

        def lookup():
            visit('map' if calls else 'preview')
            return dict(self.target(), phase='idle' if step == 'preview' else 'playing')

        def target(*, cancelled):
            visit('target')
            if step == 'waiting':
                def state():
                    cancel.set()
                    return dict(team='blue', target={'grant': True}, id=self.current[0], round=self.current[1])

                def grant(*args, **kwargs):
                    visit('grant')
                    return self.target()

                lobby = SimpleNamespace(lock=threading.Lock(), public_state=state, _validated_target=grant)
                return DirectClient.public_target(lobby, cancelled=cancelled)
            return self.target()

        self.game.lobby.public_map = lookup
        self.game.lobby.public_join = lambda _: visit('join')
        self.game.lobby.public_target = target
        self.cleanup_allowed.set()
        thread.join(5)
        self.assertEqual(calls, expected)
        self.assertEqual(results, ['stopped'])
        self.assertEqual(self.calls[-2:], [('cleaned', ('public-server', 1)), ('leave', None)])
        self.assertFalse(self.successor_started.is_set())
        self.assertIsNone(self.game.snapshot()['error'])

    def test_leave_during_idle_preview_skips_starting_another_round(self):
        self.check_leave_during_new_round('preview', ['preview'])

    def test_leave_during_next_round_lookup_skips_another_reservation(self):
        self.check_leave_during_new_round('map', ['preview', 'map'])

    def test_leave_while_reserving_next_round_skips_the_target(self):
        self.check_leave_during_new_round('join', ['preview', 'map', 'join'])

    def test_leave_while_waiting_for_next_target_is_a_normal_stop(self):
        self.check_leave_during_new_round('waiting', ['preview', 'map', 'join', 'target'])

    def test_leave_during_next_target_prevents_launch(self):
        self.check_leave_during_new_round('target', ['preview', 'map', 'join', 'target'])

    def test_public_stop_and_failed_handoff_do_not_claim_a_restart(self):
        self.assertEqual(self.game.start_public('Player'), 'starting')
        self.game.stop()
        self.assertTrue(self.closing.wait(5))
        self.assertIsNone(self.game.snapshot()['progress'])
        reason = json.loads((self.game.current_artifacts / 'stop.json').read_text())['reason']
        self.assertEqual(reason, 'Player stopped the owned game session.')
        self.cleanup_allowed.set()
        self.assertEqual(self.game.wait(5)['status'], 'stopped')

        self.assertEqual(self.game.start_public('Player'), 'starting')
        self.game.lobby.public_map = Mock(side_effect=CommunityError('Next map unavailable'))
        with self.assertRaisesRegex(CommunityError, 'Next map unavailable'):
            self.game.continue_public(('public-server', 2))
        state = self.game.snapshot()
        self.assertEqual((state['status'], state['error'], state['progress']), ('failed', 'Next map unavailable', None))

    def test_unexpected_exit_in_the_successor_has_no_transition_notice(self):
        thread, _ = self.begin_rotation()
        self.game.owner.run_owned_job = Mock(return_value=dict(status='terminal', exit_code=3,
                                                              job_active_processes_after_cleanup=0))
        self.cleanup_allowed.set()
        thread.join(5)
        state = self.game.wait(5)
        self.assertEqual(state['status'], 'failed')
        self.assertIn('did not close normally', state['error'])
        self.assertIsNone(state['progress'])

    def test_public_menu_travel_does_not_announce_process_closure(self):
        game = self.game
        game.role, game.status, game.public_round = 'public', 'playing', self.current
        game.current_artifacts, game.retail_session = game.artifacts, Mock()
        game.thread = Mock()
        game.thread.is_alive.return_value = False
        travel = []
        game.thread.join.side_effect = lambda _: travel.append(game.snapshot()['progress'])
        with patch.object(game, 'start_public'):
            game.continue_public(('public-server', 2))
        self.assertEqual(travel, ['Round ended. Returning to the menu for the next round.'])


class PublicVoteFromLobbyTest(unittest.TestCase):
    """#651: the native world closes when a public match ends, so the game exits to the lobby. The host keeps
    the seat; the Starter shows the ballot there and rejoins the next round on its own."""

    def panel(self):
        panel = PublicCTFPanel.__new__(PublicCTFPanel)
        panel.results = __import__('queue').Queue()
        panel.pending, panel.submitted, panel.ballots, panel.leave_states = set(), [], [], []
        panel.poll_at, panel.ballot, panel.between, panel.state = 0, None, None, {}
        panel.status = SimpleNamespace(set=lambda _text: None)
        panel.format_label = SimpleNamespace(set=lambda _text: None)
        panel.result_button = SimpleNamespace(pack=lambda **_: None, pack_forget=lambda: None)
        panel.render_teams = lambda _state, _can_join: None
        panel.leave = SimpleNamespace(configure=lambda **kwargs: panel.leave_states.append(kwargs['state']))
        panel.refresh_ballot = lambda state, active: panel.ballots.append((state['phase'], active))
        panel.submit = lambda action, work: panel.submitted.append((action, work))
        panel.lobby = SimpleNamespace(map_label=lambda map_id: map_id, public_leave=lambda: 'left')
        panel.game = SimpleNamespace(role='public', public_round=('server', 1), public_name='Player',
                                     start_public=lambda name: ('rejoined', name), stop=lambda: None)
        panel.desktop = SimpleNamespace(closing=False, game=panel.game, game_status='playing', current_panel='lobbies',
                                        entry_open=False, play_entry_mode=None, room=None, lobby_start=None, watch_id=None,
                                        status=SimpleNamespace(get=lambda: ''), schedule_ui=lambda *_: None)
        return panel

    def tick(self, panel, **state):
        panel.submitted.clear()
        panel.poll_at = 0
        state = {'id': 'server', 'round': 1, 'map': 'Drydock', 'players': 2, 'team': 'blue', **state}
        panel.results.put(('poll', state, None))
        panel.tick()
        return [action for action, _ in panel.submitted]

    def test_seat_kept_in_the_lobby_votes_and_rejoins_the_next_round(self):
        panel = self.panel()
        self.tick(panel, phase='playing')
        panel.desktop.game_status = 'finished'  # the closed world sent the game back to the lobby
        self.assertEqual(self.tick(panel, phase='voting'), ['poll'])
        self.assertEqual(panel.ballots[-1], ('voting', True))
        self.assertEqual(panel.leave_states[-1], 'normal')
        self.assertEqual(self.tick(panel, phase='traveling'), ['poll'])
        self.assertEqual(self.tick(panel, phase='playing'), ['poll'])  # the next world is not ready yet
        self.assertEqual(self.tick(panel, phase='playing', round=2), ['start'])
        self.assertEqual(panel.submitted[0][1](), ('rejoined', 'Player'))
        self.assertIsNone(panel.between)

    def test_play_polls_while_browsing_and_keeps_a_seat_through_a_poll_error(self):
        panel = self.panel()
        panel.desktop.game_status = 'idle'
        panel.desktop.entry_open = True
        self.assertEqual(self.tick(panel, phase='idle', team=None), ['poll'])
        panel.desktop.play_entry_mode = 'create'
        self.assertEqual(self.tick(panel, phase='idle', team=None), [])
        panel.desktop.game_status = 'playing'
        self.tick(panel, phase='playing')
        panel.desktop.game_status = 'finished'
        self.tick(panel, phase='voting')
        panel.results.put(('poll', None, 'Timed out'))
        panel.tick()
        self.assertEqual(panel.between, ('server', 1))
        self.assertEqual(panel.ballots[-1], ('voting', True))
        panel.desktop.room = {'code': 'OTHER'}
        self.assertNotIn('start', self.tick(panel, phase='playing', round=2))

    def test_no_ballot_or_rejoin_once_the_seat_is_gone(self):
        panel = self.panel()
        self.tick(panel, phase='playing')
        panel.desktop.game_status = 'finished'
        self.tick(panel, phase='voting', team=None)  # an older host released the seat
        self.assertIsNone(panel.between)
        self.assertEqual(panel.ballots[-1], ('voting', False))
        self.assertNotIn('start', self.tick(panel, phase='playing', round=2, team=None))

    def test_leave_from_the_lobby_releases_the_kept_seat(self):
        panel = self.panel()
        self.tick(panel, phase='playing')
        panel.desktop.game_status = 'finished'
        self.tick(panel, phase='voting')
        panel.submitted.clear()
        panel.stop()
        self.assertEqual([(action, work()) for action, work in panel.submitted], [('leave', 'left')])
        self.assertIsNone(panel.between)
        self.assertNotIn('start', self.tick(panel, phase='playing', round=2))
