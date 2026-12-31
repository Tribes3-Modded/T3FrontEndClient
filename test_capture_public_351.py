"""Capture controls for the public Starter lobby (#351)."""
import hidden_windows
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import phoenix_menu_panels as panels

sys.path.insert(0, str(Path(__file__).resolve().parent / 'experimental/direct-hosting/src'))
from direct_client import PublicCTFPanel


class CapturePublicTests(unittest.TestCase):
    def setUp(self):
        p = self.panel = PublicCTFPanel.__new__(PublicCTFPanel)
        p.pending, p.queued, p.between, p.tooltip = set(), None, None, None
        p.status = Mock()
        p.state = dict(id='private-server', round=7, phase='playing', map='private-map', players=3,
                       teamSize=6, teams={'blue': ['private-warrior']}, error='private-detail')
        p.lobby = Mock(public_queue_supported=True)
        p.desktop = self.ui = SimpleNamespace(public_panel=p, closing=False, room=None, watch_id=None,
                                             lobby_start=None, game_status='idle', game=None,
                                             player_name_for_action=lambda: 'private-warrior',
                                             game_factory=lambda _: Mock(role='public'))
        p.team_buttons = {team: Mock() for team in ('auto', 'blue', 'red')}
        p.team_lists = {team: (team, Mock(), Mock()) for team in ('blue', 'red')}
        p.team_reasons, p.play_now = {}, None
        p.empty_roster = Mock()
        p.empty_roster.winfo_manager.return_value = 'pack'
        for button in p.team_buttons.values():
            button.cget.side_effect = lambda name, b=button: b.configure.call_args.kwargs[name]
        self.jobs = {}

        def submit(kind, work):
            p.pending.add(kind)
            self.jobs[kind] = work

        p.submit = submit

    def rows(self):
        self.panel.render_teams(self.panel.state, True)
        rows = panels.capture_public(self.ui)
        self.assertLessEqual(len(rows), 8)
        for label, _ in rows:
            self.assertRegex(label, r'^[a-zA-Z0-9 /-]{1,48}$')
            self.assertNotIn('private', label)
        return dict(rows)

    def test_public_join_obeys_team_buttons_and_reserves_once(self):
        self.panel.state['joinChoices'] = dict(auto=None, blue=None, red='private-reason')
        rows = self.rows()
        self.assertEqual(list(rows), ['Match in progress', 'Players 3 / 12', 'Join public match', 'Join team A'])
        rows['Join team A']()
        self.assertEqual(list(self.rows()), ['Joining public match'])
        self.jobs['start']()
        self.ui.game.start_public.assert_called_once_with('private-warrior', team='blue')
        self.panel.pending.clear()
        self.panel.state['rejoin'] = True
        self.rows()['Rejoin public match']()
        self.jobs['start']()
        self.ui.game.start_public.assert_called_with('private-warrior', team='auto')

    def test_forbids_join_from_another_activity(self):
        for name, value in (('room', {}), ('watch_id', 'private-id'), ('lobby_start', object()),
                            ('closing', True), ('game_status', 'playing'), ('public_panel', None)):
            with self.subTest(name=name):
                old = getattr(self.ui, name)
                setattr(self.ui, name, value)
                self.assertEqual(self.rows(), {'Public lobby unavailable': None})
                setattr(self.ui, name, old)

    def test_queue_leave_and_delayed_pickup_use_the_existing_gate(self):
        p = self.panel
        p.state.update(players=12, queueable=True, joinChoices=dict.fromkeys(('auto', 'blue', 'red'), 'full'))
        self.rows()['Join queue']()
        self.jobs['queue']()
        p.lobby.public_queue.assert_called_once_with('private-warrior')
        p.pending.clear()
        p.state.update(queue=dict(position=2, length=4))
        self.assertIn('Queue position 2 / 4', self.rows())
        self.rows()['Leave queue']()
        self.jobs['leave']()
        p.lobby.public_leave.assert_called_once_with()
        p.pending.clear()
        self.rows()['Join queue']()
        p.pending.clear()
        p.state.update(team='red')
        p.follow_queue(p.state, None, False, False)
        self.rows()['Leave queue']()
        self.assertEqual(self.jobs['start'](), 'stopped')
        self.ui.game.start_public.assert_not_called()

    def test_ballot_keeps_option_ids_and_names_off_screen(self):
        p = self.panel
        choices = [dict(id='private-' + mode, label='private-label', votes=i, mode=mode)
                   for i, mode in enumerate(('ctf', 'tdm', 'ta_arena'))]
        p.state.update(phase='voting', options=choices, selected='private-ctf', team='blue')
        p.between = ('private-server', 7)
        rows = self.rows()
        self.assertIn('Option 1 CTF / 0 votes Selected', rows)
        self.assertIn('Option 2 TDM / 1 vote', rows)
        rows['Option 3 Arena / 2 votes']()
        self.assertIsNone(self.rows()['Option 2 TDM / 1 vote'])
        self.jobs['vote']()
        p.lobby.public_vote.assert_called_once_with(7, 'private-ta_arena')
        self.rows()['Leave public match']()
        self.jobs['leave']()
        p.lobby.public_leave.assert_called_once_with()

    def test_waiting_vote_and_reordered_same_look_options(self):
        p = self.panel
        p.queued = {'name': 'private-warrior'}
        p.state.update(phase='voting', queue=dict(position=1, length=2, vote=False),
                       options=[dict(id=key, mode='private-mode', votes=3) for key in ('one', 'two')])
        self.assertNotIn('Option 1 / 3 votes', self.rows())
        p.state['queue']['vote'] = True
        before = list(self.rows())
        self.assertIn('Option 1 / 3 votes', before)
        key = panels.capture_public_identity(self.ui)
        p.state['options'].reverse()
        self.assertEqual(before, list(self.rows()))
        new_key = panels.capture_public_identity(self.ui)
        self.assertNotEqual(new_key, key)
        p.state['round'] += 1
        self.assertNotEqual(panels.capture_public_identity(self.ui), new_key)
        p.state['options'][0]['votes'] = 'private-votes'
        p.state['players'] = True
        rows = self.rows()
        self.assertNotIn('Option 1 / 3 votes', rows)
        self.assertFalse(any(label.startswith('Players') for label in rows))

    def test_only_current_round_clicks_reach_the_ballot(self):
        import tempfile

        p, ui = self.panel, self.ui
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        play = panels.StreamPlay(root / 'panel-page.txt')
        ui.lobby = p.lobby
        p.lobby.public_only = False
        ui.set_play_entry_mode, ui.show_panel = Mock(), Mock()
        ui.embedded = SimpleNamespace(streaming=True)
        p.between = ('private-server', 7)
        p.state.update(phase='voting', team='blue', selected=None,
                       options=[dict(id=key, mode='ctf', votes=3) for key in ('private-a', 'private-b')])
        p.ballot = Mock()
        p.refresh_ballot(p.state, True)
        self.assertIsNone(p.ballot)
        play.poll(ui, 100)
        ui.show_panel.assert_called_once_with('public')
        lines = play.state.read_text(encoding='ascii').splitlines()
        self.assertNotIn('private-', ' '.join(lines))
        index = lines.index('A|Option 1 CTF / 3 votes')
        old = play.token
        play.click.write_bytes(f'{old}|{index}|\n'.encode('ascii'))
        p.state['options'].reverse()
        play.poll(ui, 101)
        self.assertFalse(self.jobs)
        self.assertNotEqual(play.token, old)
        play.click.write_bytes(f'{play.token}|{index}|\n'.encode('ascii'))
        play.poll(ui, 102)
        self.jobs['vote']()
        p.lobby.public_vote.assert_called_once_with(7, 'private-b')
