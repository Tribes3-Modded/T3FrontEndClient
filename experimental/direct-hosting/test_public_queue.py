"""#982: the Starter side of the public lobby's waiting line."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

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


if __name__ == '__main__':
    unittest.main()
