import sys
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent/'experimental/direct-hosting/src'))
from direct_client import RankedPugPanel
from desktop_launcher import Desktop


class RankedLauncherTests(unittest.TestCase):
    def test_public_only_stats_show_cross_server_career_without_a_ranked_queue(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        history_requests = []
        desktop = SimpleNamespace(root=root, embedded=False, closing=False, current_panel='stats',
                                  game_status='idle', controls_busy=False, play_actions=tk.Frame(root),
                                  sidebar=tk.Frame(root), show_panel=lambda _: None, schedule_ui=root.after)
        desktop.label = lambda *args, **kw: Desktop.label(desktop, *args, **kw)
        desktop.panel_heading = lambda *args, **kw: Desktop.panel_heading(desktop, *args, **kw)
        desktop.button = lambda *args, **kw: Desktop.button(desktop, *args, **kw)
        lobby = SimpleNamespace(pug_supported=False, career_supported=True, map_label=lambda key: key,
                                career=lambda **data: history_requests.append(data))
        panel = RankedPugPanel(tk, desktop, lobby)
        panel.submit = lambda kind, request: request()
        self.assertFalse(desktop.play_actions.winfo_children())
        self.assertEqual(panel.stats_view, 'career')
        panel.open('stats')
        self.assertEqual(history_requests.pop(), {'offset': 0})
        player = 'k_' + 'a' * 32
        panel.render_career(0, {'more': True, 'players': [
            dict(playerId=player, name='Pilot', matches=2, kills=10, deaths=4, assists=1,
                 captures=2, returns=0, flagGrabs=3, flagHeldSeconds=65),
        ]})
        self.assertEqual(panel.career_table.set(player, 'flagHeldSeconds'), '1:05')
        self.assertEqual(panel.career_table.set(player, 'kills'), '10')
        panel.career_table.selection_set(player)
        panel.load_career_history()
        self.assertEqual(history_requests.pop(), {'profile': player})
        panel.render_career_history({'playerId': player, 'trackedMatches': 1,
                                      'opponents': [{'kind': 'killedBy', 'name': 'Rival', 'count': 2}], 'modes': [
            dict(kind='public', matches=1), dict(kind='private', matches=1),
        ], 'recent': [
            dict(map='Drydock', region='Atlanta', kind='public', blue=3, red=1, stats={'kills': 6, 'deaths': 2}),
            dict(map='Torment', region='Tokyo', kind='private', blue=1, red=2, stats={'kills': 4, 'deaths': 2}),
        ]})
        self.assertEqual([panel.career_history.set(item, 'region') for item in panel.career_history.get_children()],
                         ['Atlanta', 'Tokyo'])
        self.assertIn('Killed by · Rival ×2', panel.career_opponents.get())
        panel.career_next.invoke()
        self.assertEqual(history_requests.pop(), {'offset': 25})

    def test_play_queue_ballot_loading_and_profile_controls(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        navigated, requests = [], []
        desktop = SimpleNamespace(root=root, embedded=False, closing=False, current_panel='pug', game_status='idle',
                                  controls_busy=False, play_actions=tk.Frame(root), sidebar=tk.Frame(root),
                                  show_panel=navigated.append)
        desktop.schedule_ui = root.after
        desktop.label = lambda *args, **kw: Desktop.label(desktop, *args, **kw)
        desktop.panel_heading = lambda *args, **kw: Desktop.panel_heading(desktop, *args, **kw)
        desktop.button = lambda *args, **kw: Desktop.button(desktop, *args, **kw)
        panel = RankedPugPanel(tk, desktop, SimpleNamespace(map_label=lambda key: key))
        panel.action = lambda action, **params: requests.append((action, params))
        desktop.play_actions.winfo_children()[0].invoke()
        desktop.sidebar.winfo_children()[0].invoke()
        self.assertEqual(navigated, ['pug', 'stats'])
        desktop.player_name_for_action = lambda: 'Test Player'
        panel.join.invoke()
        self.assertEqual(requests.pop(), ('join', {'name': 'Test Player'}))
        room = dict(id='pug', phase='voting', seconds=20, team='red', blue=['Blue']*7, red=['Red']*7,
                    options=[dict(id=m, label=m, votes=0) for m in ('Katabatic', 'Torment', 'Hollow')])
        panel.state = {'room': room}
        panel.render()
        self.assertEqual(panel.teams['red'].cget('text').splitlines(), ['Red']*7)
        panel.votes[1].invoke()
        self.assertEqual(requests.pop(), ('vote', {'room': 'pug', 'map': 'Torment'}))
        self.assertEqual(panel.launch.cget('state'), 'disabled')
        room.update(phase='loading', map='Torment', game={'matchId': 'a'*32},
                    progress='Waiting for players — 13/14 players loaded')
        panel.render()
        self.assertEqual(panel.launch.cget('state'), 'normal')
        self.assertIn('13/14', panel.status.get())
        row = dict(id=(1 << 52) + 45, rank=2, name='Test Player', mu=32.4, sigma=4.3, wins=2, losses=1, draws=0,
                   stats={'flagGrabs': 3, 'flagHeldSeconds': 130, 'native.Stat.Kills': 5})
        panel.render_stats({'players': [row], 'profile': row, 'hasMore': False})
        self.assertIn('32.40', panel.profile.get())
        self.assertEqual(panel.table.set(str(row['id']), 'held'), '2:10')
        self.assertTrue(any(panel.detail.set(item, 'stat') == 'Kills' for item in panel.detail.get_children()))

        self.assertIsNone(panel.discord_link)

    def test_discord_join_uses_an_idle_linked_ranked_panel(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        desktop = SimpleNamespace(root=root, embedded=False, closing=False, current_panel='pug', game_status='idle',
                                  controls_busy=False, play_actions=tk.Frame(root), sidebar=tk.Frame(root),
                                  show_panel=lambda _: None, player_name_for_action=lambda: 'Linked Player')
        desktop.schedule_ui = root.after
        desktop.label = lambda *args, **kw: Desktop.label(desktop, *args, **kw)
        desktop.panel_heading = lambda *args, **kw: Desktop.panel_heading(desktop, *args, **kw)
        desktop.button = lambda *args, **kw: Desktop.button(desktop, *args, **kw)
        requests = []
        lobby = SimpleNamespace(pug_discord_supported=True, map_label=lambda key: key,
                                pug=lambda action, **data: requests.append((action, data)))
        panel = RankedPugPanel(tk, desktop, lobby)
        panel.submit = lambda kind, job: job()
        panel.action = lambda action, **data: requests.append((action, data))
        with patch('tkinter.simpledialog.askstring', return_value=' one-time-code '):
            panel.discord_link.invoke()
        self.assertEqual(requests.pop(), ('discord-link', {'code': 'one-time-code'}))
        panel.poll()
        self.assertEqual(requests.pop(), ('state', {}))
        panel.state = {'discordLinked': True}
        panel.render()
        self.assertIn('!add 1', panel.status.get())
        panel.poll()
        self.assertEqual(requests.pop(), ('state', {'discordReady': 'Linked Player'}))
        desktop.current_panel = 'stats'
        panel.poll()
        self.assertEqual(requests.pop(), ('state', {}))
        desktop.current_panel = 'pug'
        desktop.game_status = 'playing'
        panel.poll()
        self.assertEqual(requests.pop(), ('state', {}))
        panel.discord_link.invoke()
        self.assertEqual(requests.pop(), ('discord-unlink', {}))


if __name__ == '__main__':
    unittest.main()
