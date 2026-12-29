"""#982: the Starter side of the public lobby's waiting line."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
import queue
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent / 'src'))
from direct_client import CommunityError, DirectClient, PublicCTFPanel, queue_status_text


def panel(state=None, *, supported=True, game=None, room=None):
    item = PublicCTFPanel.__new__(PublicCTFPanel)
    item.pending, item.submitted, item.queued = set(), [], None
    item.state = state or {}
    item.status = SimpleNamespace(set=Mock())
    item.lobby = SimpleNamespace(public_queue_supported=supported, public_queue=Mock(return_value={}),
                                 public_leave=Mock(), map_label=lambda map_id: {'Crossfire': 'Crossfire'}.get(map_id))
    item.team_buttons = {'auto': SimpleNamespace(cget=lambda _: 'normal')}
    item.tooltip = None
    item.desktop = SimpleNamespace(game=game, room=room, lobby_start=None, watch_id=None,
                                   player_name_for_action=lambda: 'Warrior',
                                   game_factory=lambda lobby: SimpleNamespace(start_public=Mock(), role='public',
                                                                              stop=Mock()))

    def submit(action, work):
        item.pending.add(action)
        item.submitted.append((action, work))
    item.submit = submit
    return item


FULL = {'phase': 'playing', 'mode': 'ta_arena', 'teamSize': 5, 'players': 10, 'queueable': True,
        'joinChoices': dict.fromkeys(('auto', 'blue', 'red'), 'Arena (Tribes: Ascend) is 5 v 5: this round is full.')}


class QueueStatusTextTest(unittest.TestCase):
    def test_each_state_reads_plainly(self):
        place = {'position': 2, 'length': 3, 'state': 'waiting', 'grow': True}
        text = queue_status_text(dict(FULL, queue=place))
        self.assertEqual(text, "This round is full. Arena (Tribes: Ascend) 5 v 5, 10 of 10 players. You're 2nd in line."
                               " Stay in the queue: the next map will use a bigger mode and you'll join then.")
        self.assertIn("You'll join when a seat opens, or at the next map.",
                      queue_status_text(dict(FULL, queue=dict(place, grow=False))))
        self.assertEqual(queue_status_text(dict(FULL, phase='voting', seconds=20, queue=dict(place, vote=True))),
                         "Players are choosing the next map (20 s). You're 2nd in line. Every option on the ballot"
                         " has room for you.")
        self.assertEqual(queue_status_text(dict(FULL, queue=dict(place, state='next_map', nextMap='Crossfire',
                                                                 nextMode='ctf')), lambda _: 'Crossfire'),
                         'You have a seat on Crossfire (Capture the Flag). Loading the next map…')
        self.assertEqual(queue_status_text(dict(FULL, queue=dict(place, state='offered'))), 'A seat opened. Joining now…')
        no_seat = queue_status_text(dict(FULL, queue=dict(place, position=5, length=5, state='no_seat')))
        self.assertIn("You're 5th in line.", no_seat)
        self.assertIn("A seat at the next map can't be promised.", no_seat)
        self.assertIsNone(queue_status_text(FULL))


class QueueTransportTest(unittest.TestCase):
    def test_queue_join_sends_queue_and_bad_queue_status_is_refused(self):
        sent = []
        lobby = SimpleNamespace(_request=lambda path, data, **_: sent.append((path, data)) or {
            'public': dict(FULL, queue={'position': 1, 'length': 1, 'state': 'waiting'})})
        lobby._public = lambda action, **data: DirectClient._public(lobby, action, **data)
        self.assertEqual(DirectClient.public_queue(lobby, 'Warrior')['queue']['state'], 'waiting')
        self.assertEqual(sent, [('public-join', {'name': 'Warrior', 'queue': True})])
        lobby._request = lambda *_args, **_kwargs: {'public': dict(FULL, queue={'position': 3, 'length': 1,
                                                                                'state': 'waiting'})}
        with self.assertRaisesRegex(CommunityError, 'invalid public queue'):
            DirectClient._public(lobby, 'state')


class QueuePanelTest(unittest.TestCase):
    def test_a_full_round_offers_the_queue_only_on_hosts_that_advertise_it(self):
        item = panel(FULL)
        item.start('auto')
        self.assertEqual([action for action, _ in item.submitted], ['queue'])
        self.assertEqual(item.queued, {'name': 'Warrior'})
        old_host = panel(FULL, supported=False)
        self.assertFalse(old_host.queue_available(FULL))
        old_host.start('auto')
        self.assertEqual([action for action, _ in old_host.submitted], ['start'])  # today's join and refusal

    def test_a_ready_seat_is_joined_automatically(self):
        for state in ({'phase': 'playing', 'team': 'blue', 'queue': {'position': 1, 'length': 1, 'state': 'offered'}},
                      {'phase': 'playing', 'team': 'red'}):
            item = panel()
            item.queued = {'name': 'Warrior'}
            item.follow_queue(state, None, False, False)
            self.assertEqual([action for action, _ in item.submitted], ['start'])
            self.assertIsNone(item.queued)

    def test_a_lost_place_asks_again(self):
        item = panel()
        item.queued = {'name': 'Warrior'}
        item.follow_queue({'phase': 'playing', 'id': 'restarted'}, None, False, False)
        self.assertEqual([action for action, _ in item.submitted], ['queue'])

    def test_leaving_or_starting_something_else_cancels_a_pending_automatic_join(self):
        offered = {'phase': 'playing', 'team': 'blue', 'queue': {'position': 1, 'length': 1, 'state': 'offered'}}
        for blocked, game, active in ((True, None, False),
                                      (False, SimpleNamespace(role='ranked'), True)):
            with self.subTest(blocked=blocked, active=active):
                item = panel(offered)
                item.queued = {'name': 'Warrior'}
                item.follow_queue(offered, game, active, blocked)
                self.assertEqual([action for action, _ in item.submitted], ['leave'])
                self.assertIsNone(item.queued)
        # The Leave queue button: no automatic join afterwards.
        item = panel(offered)
        item.queued = {'name': 'Warrior'}
        item.stop()
        self.assertEqual([action for action, _ in item.submitted], ['leave'])
        item.pending.clear()
        item.follow_queue(offered, None, False, False)
        self.assertEqual([action for action, _ in item.submitted], ['leave'])
        # A join already starting is stopped.
        game = SimpleNamespace(role='public', stop=Mock())
        item = panel(offered, game=game)
        item.queued = {'name': 'Warrior'}
        item.pending.add('start')
        item.cancel_queue()
        game.stop.assert_called_once()


class QueueHandoffTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        import threading
        from unittest.mock import MagicMock

        # Load the real handoff on Windows too, without importing Linux terminal or lock modules.
        with patch.object(sys, 'path', sys.path.copy()), patch.dict(sys.modules, {
                'linux_launcher': MagicMock(APP_ID='123'), 'ubuntu_startup': MagicMock()}):
            import ubuntu_starter
        state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(ubuntu_starter, 'join_state', return_value=state))
        self.enterContext(patch.object(ubuntu_starter.shutil, 'which', return_value='steam'))
        self.enterContext(patch('player_profile.load_flag_marker_percent', return_value=75))
        self.enterContext(patch('player_profile.load_vehicle_key', return_value='G'))
        self.cancel = threading.Event()
        self.lobby = SimpleNamespace(lock=threading.RLock(), connection={}, code=None, token=None, player_id=None,
                                     direct_session='a'*32, begin_game_attempt=Mock(), public_leave=Mock())
        self.launch = Mock()
        self.game = ubuntu_starter.GameHandoff(self.lobby, state, launch=self.launch)

    def test_steam_offer_cancelled_before_pickup(self):
        self.cancel.set()
        self.assertEqual(self.game.start_public('Pilot', cancel=self.cancel), 'stopped')
        self.launch.assert_not_called()
        self.lobby.begin_game_attempt.assert_not_called()
        self.lobby.public_leave.assert_called_once_with()

    def test_cancel_during_steam_request_preparation(self):
        self.lobby.begin_game_attempt.side_effect = self.cancel.set
        self.assertEqual(self.game.start_public('Pilot', cancel=self.cancel), 'stopped')
        self.launch.assert_not_called()
        self.lobby.public_leave.assert_called_once_with()
        self.assertIsNone(self.game.directory)

    def test_steam_offer_keeps_event_out_of_request_and_stops_only_its_own_session(self):
        import json
        import threading
        released = threading.Event()
        self.lobby.public_leave.side_effect = released.set
        self.assertEqual(self.game.start_public('Pilot', cancel=self.cancel), 'starting')
        self.assertIs(self.game.public_cancel, self.cancel)
        request = self.game.directory/'request.json'
        details = json.loads(request.read_bytes())
        self.assertEqual((details['role'], details['name'], details['team']), ('public', 'Pilot', 'auto'))
        self.assertNotIn('cancel', details)
        self.assertIs(details['queued_offer'], True)
        self.cancel.set()
        self.game.stop()
        self.game.stop()
        self.assertTrue(released.wait(2))
        self.assertFalse(request.exists())
        self.lobby.public_leave.assert_called_once_with()
        self.assertEqual(self.game.start(), 'starting')
        self.assertIsNone(self.game.public_cancel)


class QueueRaceTest(unittest.TestCase):
    """#987 review: answers that arrive out of order. Requests run on threads, so a queue join sent before Leave
    queue can reach the host after the leave, and a poll sent before a claim can be answered after it."""

    PLACE = {'position': 1, 'length': 1, 'state': 'waiting'}

    def setUp(self):
        self.now = 100.0
        clock = patch('direct_client.time.monotonic', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        item = self.item = PublicCTFPanel.__new__(PublicCTFPanel)
        item.results, item.pending, item.sent = queue.Queue(), set(), []
        item.poll_at, item.ballot, item.between, item.queued = 10 ** 9, None, None, None
        item.state = {}
        item.status = item.format_label = SimpleNamespace(set=lambda _text: None)
        item.result_button = SimpleNamespace(pack=lambda **_: None, pack_forget=lambda: None)
        item.render_teams = lambda *_: None
        item.leave = SimpleNamespace(configure=lambda **_: None)
        item.refresh_ballot = lambda *_: None
        item.lobby = SimpleNamespace(public_queue_supported=True, public_queue=lambda name: {},
                                     public_leave=lambda: None, map_label=lambda map_id: map_id)
        item.team_buttons = {'auto': SimpleNamespace(cget=lambda _: 'normal')}
        item.tooltip = None
        item.desktop = SimpleNamespace(
            closing=False, game=None, game_status='idle', current_panel='public', entry_open=False,
            play_entry_mode=None, room=None, lobby_start=None, watch_id=None, status=SimpleNamespace(get=lambda: ''),
            schedule_ui=lambda *_: None, player_name_for_action=lambda: 'Warrior',
            game_factory=lambda lobby: SimpleNamespace(role='public', start_public=lambda name: None,
                                                       stop=lambda: None))

        def submit(action, work):
            if action in item.pending:
                return
            item.pending.add(action)
            item.sent_at = getattr(item, 'sent_at', {})
            item.sent_at[action] = self.now
            item.sent.append(action)
        item.submit = submit

    def answer(self, action, place=None, **state):
        """The host's answer to the request in flight for action, then one panel tick."""
        self.now += 1
        state = {'id': 'server', 'round': 1, 'map': 'Bunker', 'players': 10, 'phase': 'playing', **state}
        if place is not None:
            state['queue'] = place
        self.item.sent.clear()
        self.item.results.put((action, state, None))
        self.item.tick()
        return list(self.item.sent)

    def queue_up(self):
        self.item.state = dict(FULL)
        self.item.start('auto')
        self.assertEqual(self.item.sent, ['queue'])

    def check_dispatch(self, action, busy=False, background=False, *, accepted=True, waiting=False):
        from desktop_launcher import Desktop
        self.queue_up()
        item = self.item
        ui = item.desktop
        ui.busy, ui.background_busy, ui.queued_action = busy, background, None
        ui.steam_name_loader, ui.public_panel, ui.render = None, item, Mock()
        ui.run_async = Desktop.run_async.__get__(ui)
        ui.status = Mock()
        if hasattr(Desktop, 'cancel_public_wait'):
            ui.cancel_public_wait = Desktop.cancel_public_wait.__get__(ui)
        ui.game = SimpleNamespace(role=None, start_public=Mock())
        item.lobby.public_leave = Mock()
        item.submit = Mock(wraps=item.submit)
        place = dict(self.PLACE, state='waiting' if waiting else 'offered')
        self.answer('queue', place, team=None if waiting else 'blue')
        with patch('desktop_launcher.threading.Thread') as worker:
            if action == 'watch':
                Desktop.spectate_live_target(ui, {'id': 'other'})
            elif action == 'create':
                ui.lobby_start_worker = Mock()
                Desktop.begin_lobby_start(ui, SimpleNamespace(seat=None), Mock(), Mock())
                ui.lobby_start_worker.assert_called_once()
            elif action == 'poll':
                ui.run_async(Mock(), Mock(), background=True)
            else:
                Desktop.enter_lobby(ui, Mock())
            if action != 'create':
                self.assertEqual(worker.called or ui.queued_action is not None, accepted)
        if action != 'poll' and accepted:
            self.assertIn('leave', item.sent)
        item.tick()
        for call in item.submit.call_args_list:
            if call.args[0] in ('start', 'leave'):
                call.args[1]()
        leave = accepted and action != 'poll'
        self.assertEqual(item.lobby.public_leave.call_count, int(leave))
        self.assertEqual(ui.game.start_public.call_count, int(not leave and not waiting))

    def test_watch_dispatch_precedes_automatic_pickup(self):
        self.check_dispatch('watch')

    def test_lobby_dispatch_precedes_automatic_pickup(self):
        self.check_dispatch('join')

    def test_lobby_creation_cancels_at_dispatch(self):
        self.check_dispatch('create')

    def test_accepted_action_behind_poll_cancels_immediately(self):
        self.check_dispatch('watch', busy=True, background=True)

    def test_dispatch_also_cancels_a_waiting_place(self):
        self.check_dispatch('join', waiting=True)

    def test_rejected_lobby_dispatch_preserves_pickup(self):
        self.check_dispatch('join', busy=True, accepted=False)

    def test_background_read_preserves_pickup(self):
        self.check_dispatch('poll')

    def check_delayed_offer(self, action):
        from direct_client import DirectGame
        self.queue_up()
        item = self.item
        accepted = []
        item.leave.configure = Mock()

        def claim(*, public_name, public_cancel=None, **_):
            if public_cancel is not None and public_cancel.is_set():
                return 'stopped'
            accepted.append(public_name)
            return 'starting'

        game = DirectGame.__new__(DirectGame)
        game.role, game.lobby, game._start, game.stop = None, item.lobby, claim, Mock()
        item.desktop.game = game
        item.lobby.public_leave = Mock()
        item.submit = Mock(wraps=item.submit)
        self.assertEqual(self.answer('queue', dict(self.PLACE, state='offered'), team='blue'), ['start'])
        button = item.leave.configure.call_args.kwargs
        if action == 'leave':
            item.stop()
            item.stop()  # A repeated click still sends just one leave.
        elif action == 'room':
            item.desktop.room = {'id': 'private'}
        elif action == 'watch':
            item.desktop.watch_id = 'spectator'
        elif action == 'lobby':
            item.desktop.lobby_start = True
        elif action == 'match':
            item.desktop.game_status, game.role = 'playing', 'player'
        elif action == 'replace':
            item.desktop.game = Mock()
        if action not in ('replace', 'watch before tick'):
            item.tick()
        elif action == 'watch before tick':
            item.desktop.watch_id = 'spectator'
        for call in item.submit.call_args_list:
            if call.args[0] in ('start', 'leave'):
                call.args[1]()
        expected = (['Warrior'], 0) if action == 'stay' else ([], 1)
        self.assertEqual((accepted, item.lobby.public_leave.call_count), expected)
        self.assertEqual(button, dict(text='Leave queue', state='normal'))
        game.stop.assert_not_called()

    def test_delayed_offer_still_starts_if_waiting(self):
        self.check_delayed_offer('stay')

    def test_leave_after_offer_cancels_worker(self):
        self.check_delayed_offer('leave')

    def test_room_after_offer_cancels_worker(self):
        self.check_delayed_offer('room')

    def test_watch_after_offer_cancels_worker(self):
        self.check_delayed_offer('watch')

    def test_lobby_start_cancels_delayed_offer(self):
        self.check_delayed_offer('lobby')

    def test_other_match_cancels_delayed_offer(self):
        self.check_delayed_offer('match')

    def test_replaced_game_is_not_used_for_delayed_offer(self):
        self.check_delayed_offer('replace')

    def test_watch_before_next_tick_cancels_delayed_offer(self):
        self.check_delayed_offer('watch before tick')

    def test_cancel_queue_during_final_map_wait_skips_public_join(self):
        self.check_pickup('second map', 2, 0)

    def test_leave_during_idle_lookup_skips_public_join(self):
        self.check_pickup('idle', 1, 0)

    def test_leave_during_public_join_skips_target(self):
        self.check_pickup('join', 2, 1)

    def test_competing_session_before_panel_refresh_is_preserved(self):
        self.check_pickup('spectator', 0, 0)

    def check_pickup(self, action, maps, joins):
        from threading import RLock
        from unittest.mock import MagicMock
        from direct_client import DirectGame

        self.queue_up()
        item = self.item
        game = item.desktop.game = DirectGame.__new__(DirectGame)
        game.lobby, game.lock = item.lobby, RLock()
        game.status, game.preparation_status = 'idle', 'idle'
        game.role = game.round_change = game.watch_id = None
        game.package = MagicMock()
        (game.package / 'package-manifest.json').is_file.return_value = False
        game.catalog_loader = lambda _: {'Bunker': 'a' * 64}
        target = {'map': 'Bunker', 'contentHash': 'a' * 64, 'phase': 'playing'}

        def ready():
            if action == 'idle':
                item.stop()
                return dict(target, phase='idle')
            if action == 'second map' and item.lobby.public_map.call_count == 2:
                item.stop()
            return target

        item.lobby.public_map = Mock(side_effect=ready)
        item.lobby.public_leave = Mock()
        item.lobby.public_join = Mock(side_effect=lambda name: item.stop() if action == 'join' else None)
        item.lobby.public_target = Mock(side_effect=AssertionError('Cancelled offer requested a target'))
        item.submit = Mock(wraps=item.submit)
        self.assertEqual(self.answer('queue', dict(self.PLACE, state='offered'), team='blue'), ['start'])
        if action == 'spectator':
            game.role, game.status, game.watch_id = 'spectator', 'starting', 'watch'
        result = item.submit.call_args_list[0].args[1]()
        if action == 'spectator':
            self.assertEqual((game.role, game.status, game.watch_id), ('spectator', 'starting', 'watch'))
        self.assertEqual((result, item.lobby.public_map.call_count), ('stopped', maps))
        self.assertEqual(item.lobby.public_join.call_count, joins)
        item.lobby.public_target.assert_not_called()
        item.lobby.public_leave.assert_called_once_with()
        self.assertNotIn('leave', item.sent)

    def test_late_direct_seat_while_first_leave_is_pending_is_released(self):
        self.queue_up()
        self.now += 1
        self.item.stop()
        self.assertEqual(self.answer('queue', team='red'), [])
        self.assertEqual(self.answer('leave'), ['leave'])
        self.assertEqual(self.answer('leave'), [])

    def test_a_queue_join_answered_after_the_leave_is_left_again(self):
        self.queue_up()
        self.now += 1
        self.item.stop()  # Leave queue while the join is still in flight
        self.assertEqual(self.item.sent[-1], 'leave')
        self.assertEqual(self.answer('leave'), [])  # the leave reached the host first: nothing to drop yet
        self.assertEqual(self.answer('queue', self.PLACE, **FULL), ['leave'])  # then the join put them back

    def test_a_queue_join_answered_with_a_seat_after_the_leave_releases_it(self):
        # A slot opened before the join landed: the host seated the player instead of queueing them. The answer has
        # a team and no place; the earlier leave found nothing, so this seat would sit reserved for its join time.
        self.queue_up()
        self.now += 1
        self.item.stop()
        self.assertEqual(self.answer('leave'), [])
        self.assertEqual(self.answer('queue', None, **dict(FULL, team='blue')), ['leave'])
        # A seat while still waiting is the normal automatic join, not a ghost.
        self.setUp()
        self.queue_up()
        self.assertEqual(self.answer('queue', None, **dict(FULL, team='blue')), ['start'])

    def test_a_queue_join_answered_before_the_leave_finishes_is_left_again_after_it(self):
        self.queue_up()
        self.now += 1
        self.item.stop()
        self.assertEqual(self.answer('queue', self.PLACE, **FULL), [])  # a leave is still in flight
        self.assertEqual(self.answer('leave'), ['leave'])  # it may have reached the host first: leave again

    def test_a_poll_sent_after_the_wait_ended_that_still_shows_a_place_sends_leave(self):
        self.queue_up()
        self.answer('queue', self.PLACE, **FULL)
        self.now += 1
        self.item.stop()
        self.answer('leave')
        self.item.submit('poll', None)
        self.assertEqual(self.answer('poll', self.PLACE, **FULL), ['leave'])
        self.item.submit('poll', None)
        self.assertEqual(self.answer('poll', None, **FULL), [])  # gone: nothing more to send

    def test_a_poll_sent_before_a_cancel_or_claim_changes_nothing(self):
        # Cancel: a poll in flight from before Leave queue still shows the place.
        self.queue_up()
        self.answer('queue', self.PLACE, **FULL)
        self.item.submit('poll', None)
        self.now += 1
        self.item.stop()
        self.answer('leave')
        self.assertEqual(self.answer('poll', self.PLACE, **FULL), [])
        # Claim: a poll from before the automatic join, answered after it, shows the offered seat again.
        self.setUp()
        self.queue_up()
        offered = dict(self.PLACE, state='offered')
        self.answer('queue', self.PLACE, **FULL)
        self.item.submit('poll', None)  # in flight across the claim
        self.now += 1
        self.item.sent.clear()
        self.item.follow_queue(dict(FULL, team='blue', queue=offered), None, False, False)
        self.assertEqual(self.item.sent, ['start'])  # the claim
        self.assertEqual(self.answer('poll', offered, **dict(FULL, team='blue')), [])  # while joining
        self.item.pending.discard('start')  # the join has gone through; another stale answer arrives
        self.item.submit('poll', None)
        self.item.sent_at['poll'] = self.item.queue_closed_at - 1
        self.assertEqual(self.answer('poll', offered, **dict(FULL, team='blue')), [])  # no second join, queue or leave
        self.assertIsNone(self.item.queued)

    def test_a_poll_older_than_the_queue_answer_does_not_ask_again(self):
        self.item.state = dict(FULL)
        self.item.submit('poll', None)  # a poll leaves first
        self.now += 1
        self.item.start('auto')
        self.answer('queue', self.PLACE, **FULL)
        self.assertEqual(self.answer('poll', None, **FULL), [])  # sent before the place existed: no new queue request
        self.item.submit('poll', None)
        self.assertEqual(self.answer('poll', None, **FULL), ['queue'])  # a current poll without a place asks again


if __name__ == '__main__':
    unittest.main()
