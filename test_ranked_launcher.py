import sys
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent/'experimental/direct-hosting/src'))
from direct_client import DirectClient, RankedPugPanel
from desktop_launcher import Desktop


class RankedLauncherTests(unittest.TestCase):
    def test_board_identity_is_read_only(self):
        from tempfile import TemporaryDirectory
        from direct_client import local_board_id
        from player_identity import IDENTITY_FILE, load_or_create, player_id, public_key

        with TemporaryDirectory() as folder:
            profile = Path(folder)
            self.assertIsNone(local_board_id(profile))
            self.assertFalse((profile / IDENTITY_FILE).exists())
            seed = load_or_create(profile)
            self.assertEqual(local_board_id(profile), 'k_' + player_id(public_key(seed)))
            (profile / IDENTITY_FILE).write_bytes(b'broken')
            self.assertIsNone(local_board_id(profile))
            self.assertEqual((profile / IDENTITY_FILE).read_bytes(), b'broken')

    def test_all_time_boards_keep_tabs_and_sorting_separate(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        requests = []
        desktop = SimpleNamespace(root=root, embedded=False, closing=False, current_panel='stats',
                                  game_status='idle', controls_busy=False, play_actions=tk.Frame(root),
                                  sidebar=tk.Frame(root), show_panel=lambda _: None, schedule_ui=root.after)
        desktop.label = lambda *args, **kw: Desktop.label(desktop, *args, **kw)
        desktop.panel_heading = lambda *args, **kw: Desktop.panel_heading(desktop, *args, **kw)
        desktop.button = lambda *args, **kw: Desktop.button(desktop, *args, **kw)
        lobby = SimpleNamespace(pug_supported=False, career_supported=True, career_boards=True,
                                career_bests=True, career_speed=True, career_life=True, career_distance=True, career_midairs=True, career_base_stats=True, career_bots=True, career_seasons=True,
                                map_label=lambda key: key,
                                career=lambda **data: requests.append(data))
        panel = RankedPugPanel(tk, desktop, lobby)
        panel.submit = lambda kind, work: work()
        panel.open_stats_view('board-pubs')
        self.assertEqual(requests[-1], dict(pool='pubs', sort='overall', offset=0))
        view = panel.stats_views['board-pubs']
        panel.open_stats_view('bots-pubs')
        self.assertEqual(requests[-1], dict(pool='pubs', sort='bots', offset=0))
        bots = panel.stats_views['bots-pubs']
        bot = dict(name='Alice', region='East', map='Arena', team='red', kills=3, deaths=2,
                   assists=1, captures=0, returns=0)
        scores = dict(pool='pubs', sort='bots', bots=[bot] * 5)
        panel.render_bots('pubs', scores)
        self.assertEqual(len(bots.table.get_children()), 5)
        self.assertEqual(bots.table.set(bots.table.get_children()[0], 'kills'), '3')
        self.assertFalse(view.table.get_children())
        for bad in ({'pool': 'ranked'}, {'players': []}, {'bots': [bot]*6}, {'bots': [bot | {'kills': True}]}):
            panel.render_bots('pubs', scores | bad)
            self.assertIn('Invalid', bots.message.get())
            self.assertFalse(bots.table.get_children())
        panel.open_stats_view('bots-ranked')
        self.assertEqual(requests[-1]['pool'], 'ranked')
        panel.render_bots('ranked', dict(pool='ranked', sort='bots', bots=[]))
        self.assertIn('No bot scores', panel.stats_views['bots-ranked'].message.get())
        panel.open_stats_view('board-pubs')
        row = dict.fromkeys(view.titles, 1)
        row.update(name='Alice', playerId='k_' + 'f'*32, ranks=dict.fromkeys(view.titles, 12), qualified=True)
        response = dict(players=[row], pool='pubs', sort='overall', more=True, minimumMatches=10)
        row.update(baseRepair=0, baseRepairMatches=12, baseDestruction=7, baseDestructionMatches=2,
                   midairMatches=12, midairKills=1, longestKillM=405.75, distanceMatches=12, topSpeedKmh=193.25, speedMatches=12, lifeMatches=10, avgLifeMs=35000,
                   lives=2, aliveMs=70000, longestLifeMs=62000)
        prior = len(requests)
        panel.open_stats_view('bests-pubs')
        self.assertEqual(len(requests), prior)
        panel.board_id = row['playerId']
        panel.open_stats_view('bests-pubs')
        self.assertEqual(requests[-1], {'pool': 'pubs', 'profile': row['playerId']})
        personal = panel.stats_views['bests-pubs']
        game = dict(kind='private', mode='ta_arena', map='Arena', region='East', blue=3, red=2, stats=row)
        bests = dict(matches=1, recent=[game], best=row, pool='pubs', playerId=row['playerId'])
        panel.open_stats_view('bests-ranked')
        panel.render_bests('pubs', bests)
        self.assertFalse(panel.stats_views['bests-ranked'].table.get_children())
        self.assertIn('K/D 1.00', personal.records.get())
        item, = personal.table.get_children()
        self.assertEqual(personal.table.set(item, 'kind'), 'Private')
        self.assertEqual(personal.table.set(item, 'topSpeedKmh'), '193.2')
        self.assertIn('Peak km/h 193.2', personal.records.get())
        self.assertEqual(personal.table.set(item, 'longestKillM'), '405.8')
        self.assertEqual(personal.table.set(item, 'midairKills'), '1')
        self.assertEqual(personal.table.set(item, 'baseRepair'), '0')
        self.assertEqual(personal.table.set(item, 'baseDestruction'), '7')
        self.assertIn('Base destruction 7', personal.records.get())
        self.assertEqual(panel.base_value({}, 'baseRepair'), '—')
        for invalid in (False, '2', -1, 0.5):
            with self.assertRaises(ValueError):
                panel.base_value({'baseRepair': invalid}, 'baseRepair')
        self.assertEqual(panel.midair_kills({}), '—')
        self.assertEqual(panel.midair_kills({'midairKills': 0, 'kills': 0}), '0')
        for bad in (-1, True, 1.2, 2):
            with self.assertRaises(ValueError):
                panel.midair_kills({'midairKills': bad, 'kills': 1})
        self.assertIn('Longest kill (m) 405.8', personal.records.get())
        self.assertEqual(panel.kill_distance({}), '—')
        for bad in (-1, True, '1', float('inf')):
            with self.assertRaises(ValueError):
                panel.kill_distance({'longestKillM': bad})
        self.assertIn('Longest life 1:02.0', personal.records.get())
        self.assertEqual(personal.table.set(item, 'avgLifeMs'), '0:35.0')
        self.assertEqual(personal.table.set(item, 'longestLifeMs'), '1:02.0')
        self.assertEqual(panel.match_life_times({}), ('—', '—'))
        for invalid in (0, True, None):
            with self.assertRaises(ValueError):
                panel.match_life_times(row | {'lives': invalid})
        for bad in [{'pool': 'ranked'}, {'playerId': 'k_' + '0'*32}, {'recent': [game | {'kind': 'ranked'}]}]:
            panel.render_bests('pubs', bests | bad)
            self.assertIn('Invalid', personal.message.get())
            self.assertFalse(personal.table.get_children())
            self.assertFalse(personal.records.get())
        panel.render_bests('pubs', bests | {'matches': 0, 'recent': [], 'best': None})
        self.assertIn('No completed', personal.message.get())
        panel.open_stats_view('board-ranked')
        panel.render_board('pubs', 0, 'overall', response)
        self.assertFalse(panel.stats_views['board-ranked'].table.get_children())
        item, = view.table.get_children()
        self.assertEqual(view.table.set(item, 'kd'), '1.00 Rh')
        self.assertEqual(view.table.set(item, '#6'), '1.00 Rh')
        self.assertEqual(view.table.set(item, 'name'), 'Alice (you)')
        self.assertEqual(view.table.set(item, 'topSpeedKmh'), '193.2 Rh')
        self.assertEqual(view.table.column('#12', 'id'), 'topSpeedKmh')
        self.assertEqual(view.table.set(item, 'avgLifeMs'), '0:35.0 Rh')
        self.assertEqual(view.table.set(item, 'longestLifeMs'), '1:02.0 Rh')
        self.assertEqual(view.table.set(item, 'longestKillM'), '405.8 Rh')
        self.assertEqual(view.table.set(item, 'midairKills'), '1 Rh')
        self.assertEqual(view.table.set(item, 'baseRepair'), '0 Rh')
        self.assertEqual(view.table.set(item, 'baseDestruction'), '7 Fe *')
        for key in ('baseRepair', 'baseDestruction'):
            panel.load_board('pubs', sort=key)
            self.assertEqual(requests[-1]['sort'], key)
        panel.load_board('pubs', sort='midairKills')
        self.assertEqual(requests[-1]['sort'], 'midairKills')
        panel.load_board('pubs', sort='longestKillM')
        self.assertEqual(requests[-1]['sort'], 'longestKillM')
        panel.load_board('pubs', sort='avgLifeMs')
        self.assertEqual(requests[-1]['sort'], 'avgLifeMs')
        panel.load_board('pubs', sort='topSpeedKmh')
        self.assertEqual(requests[-1]['sort'], 'topSpeedKmh')
        self.assertTrue(view.table.tag_has('self', item))
        panel.render_board('pubs', 0, 'overall', response | {'players': [row | {'playerId': 'k_' + 'a'*32}]})
        other, = view.table.get_children()
        self.assertEqual(view.table.set(other, 'name'), 'Alice')
        self.assertFalse(view.table.tag_has('self', other))
        for peak, display in [(None, '—'), (0, '0.0 Fe *')]:
            sample = row | {'topSpeedKmh': peak, 'speedMatches': 1, 'lifeMatches': 1, 'avgLifeMs': peak}
            panel.render_board('pubs', 0, 'overall', response | {'players': [sample]})
            item, = view.table.get_children()
            self.assertEqual(view.table.set(item, 'topSpeedKmh'), display)
            self.assertEqual(view.table.set(item, 'avgLifeMs'), '—' if peak is None else '0:00.0 Fe *')
        view.next.invoke()
        self.assertEqual(requests[-1]['offset'], 25)
        panel.load_board('pubs', sort='kills')
        self.assertEqual(requests[-1], dict(pool='pubs', sort='kills', offset=0))
        panel.render_board('ranked', 0, 'overall', response)
        self.assertIn('Invalid', panel.stats_views['board-ranked'].message.get())
        panel.render_board('pubs', 25, 'kills', response | {'sort': 'kills', 'seasons': ['Fall', 'Spring']})
        self.assertIn('Fall', view.period['values'])
        lobby.career_seasons = False
        other_board = panel.stats_views['board-ranked']
        panel.render_board('ranked', 0, 'overall', response | {'pool': 'ranked', 'seasons': ['Fall']})
        self.assertTrue(other_board.period.instate(['disabled']))
        lobby.career_seasons = True
        view.period.current(1)
        panel.change_season('pubs')
        self.assertFalse(view.table.get_children())
        self.assertEqual(requests[-1], dict(pool='pubs', offset=0, season='Fall', sort='kills'))
        panel.render_board('pubs', 0, 'kills', response | {'sort': 'kills'})
        self.assertIn('Invalid', view.message.get())
        panel.render_board('pubs', 0, 'kills', response | {'sort': 'kills', 'season': 'Fall', 'seasons': ['Fall']})
        view.next.invoke()
        self.assertEqual(requests[-1]['season'], 'Fall')
        self.assertEqual(requests[-1]['offset'], 25)
        panel.open_stats_view('bots-pubs')
        self.assertEqual(requests[-1]['season'], 'Fall')
        panel.render_bots('pubs', scores | {'season': 'Fall'})
        self.assertIn('Fall', bots.message.get())
        panel.open_stats_view('bests-pubs')
        self.assertEqual(requests[-1]['season'], 'Fall')
        panel.render_bests('pubs', bests | {'season': 'Fall'})
        self.assertIn('Fall', personal.message.get())
        panel.open_stats_view('board-ranked')
        self.assertNotIn('season', requests[-1])
        panel.pending.add('board-pubs')
        view.period.current(0)
        panel.change_season('pubs')
        self.assertEqual(view.period.get(), 'Fall')
        panel.pending.clear()
        view.period.current(0)
        panel.change_season('pubs')
        self.assertNotIn('season', requests[-1])
        row['ranks']['kills'] = 0
        panel.render_board('pubs', 0, 'overall', response)
        self.assertIn('Invalid', view.message.get())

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
        self.assertNotIn('shared-ranked', panel.stats_views)
        self.assertNotIn('board-ranked', panel.stats_views)
        self.assertNotIn('board-pubs', panel.stats_views)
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

    def test_shared_ranking_is_an_additive_stats_view_available_to_public_guests(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        requests = []
        desktop = SimpleNamespace(root=root, embedded=False, closing=False, current_panel='stats',
                                  game_status='idle', controls_busy=False, play_actions=tk.Frame(root),
                                  sidebar=tk.Frame(root), show_panel=lambda _: None, schedule_ui=root.after)
        desktop.label = lambda *args, **kw: Desktop.label(desktop, *args, **kw)
        desktop.panel_heading = lambda *args, **kw: Desktop.panel_heading(desktop, *args, **kw)
        desktop.button = lambda *args, **kw: Desktop.button(desktop, *args, **kw)
        lobby = SimpleNamespace(pug_supported=False, career_supported=True, shared_ranked_supported=True,
                                shared_ranked=lambda **data: requests.append(data))
        panel = RankedPugPanel(tk, desktop, lobby)
        panel.submit = lambda kind, request: request()
        self.assertFalse(desktop.play_actions.winfo_children())
        self.assertEqual(set(panel.stats_views), {'career', 'shared-ranked'})
        panel.open_stats_view('shared-ranked')
        self.assertEqual(requests.pop(), {'offset': 0, 'sort': 'rank'})
        panel.render_shared_ranked(0, 'rank', {'environment': 'test', 'more': True, 'players': [
            dict(name='Pilot', rank=1, mu=32.4, sigma=4.3, wins=2, losses=1, draws=0,
                 serverName='GameServer01', region='Dev East'),
            dict(name='Rookie', rank=None, mu=25, sigma=8.1, wins=0, losses=0, draws=1,
                 serverName=None, region='Dev West'),
        ]})
        tree = panel.shared_ranked_table
        first, second = tree.get_children()
        self.assertEqual(tree.set(first, 'server'), 'GameServer01 (Dev East)')
        self.assertEqual(tree.set(first, 'mu'), '32.40')
        self.assertEqual(tree.set(second, 'rank'), 'Provisional')
        self.assertEqual(tree.set(second, 'server'), 'Dev West')
        self.assertEqual(panel.shared_ranked_message.get(), 'Dev ladder')
        panel.shared_ranked_next.invoke()
        self.assertEqual(requests.pop(), {'offset': 25, 'sort': 'rank'})
        panel.load_shared_ranked(sort='wins')
        self.assertEqual(requests.pop(), {'offset': 0, 'sort': 'wins'})
        panel.render_shared_ranked(0, 'rank', {'environment': 'invalid', 'players': []})
        self.assertEqual(tree.get_children(), (first, second))
        self.assertIn('invalid', panel.shared_ranked_message.get())

    def test_shared_ranked_capability_is_versioned_and_requests_need_no_lobby_token(self):
        client = DirectClient.__new__(DirectClient)
        client.unlisted = False
        for version in (True, 2, None, 1):
            client.apply_direct_capabilities({'careerStats': 1, 'careerBoards': 1, 'careerSpeed': version,
                                              'careerLife': version, 'careerDistance': version, 'careerMidairs': version, 'careerBaseStats': version, 'careerBots': version,
                                              'careerSeasons': version})
            self.assertEqual(client.career_seasons, type(version) is int and version == 1)
            self.assertEqual(client.career_bots, type(version) is int and version == 1)
            self.assertEqual(client.career_life, type(version) is int and version == 1)
            self.assertEqual(client.career_base_stats, type(version) is int and version == 1)
            self.assertEqual(client.career_midairs, type(version) is int and version == 1)
            self.assertEqual(client.career_distance, type(version) is int and version == 1)
            self.assertEqual(client.career_speed, type(version) is int and version == 1)
        client.apply_direct_capabilities({'careerStats': 1})
        self.assertFalse(client.career_speed)
        self.assertFalse(client.career_life)
        self.assertFalse(client.career_distance)
        self.assertFalse(client.career_bots)
        self.assertFalse(client.career_seasons)
        self.assertFalse(client.shared_ranked_supported)
        client.apply_direct_capabilities({'careerStats': 1, 'careerRankedStats': True})
        self.assertFalse(client.shared_ranked_supported)
        client.apply_direct_capabilities({'careerStats': 1, 'careerRankedStats': 1, 'rankedPug': 1,
                                          'publicCTF': True, 'publicOnly': True})
        self.assertTrue(client.shared_ranked_supported)
        self.assertFalse(client.pug_supported)
        with patch.object(client, '_request', return_value={'players': []}) as request:
            self.assertEqual(client.shared_ranked(offset=0), {'players': []})
        request.assert_called_once_with('ranked-career-stats', {'offset': 0}, use_lobby_token=False)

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
        panel.state = {'roleOptions': ['HoF', 'Capper'], 'muBalanced': True}
        panel.render()
        self.assertIn('balanced by μ', panel.status.get())
        panel.selected_role.set('Capper')
        panel.join.invoke()
        self.assertEqual(requests.pop(), ('join', {'name': 'Test Player', 'role': 'Capper'}))
        panel.state.update(queued=True, queuedRole='Capper')
        panel.render()
        self.assertIn('Queued as Capper', panel.status.get())
        panel.selected_role.set('Flex')
        panel.change_role.invoke()
        self.assertEqual(requests.pop(), ('join', {'name': 'Test Player', 'role': 'Flex'}))
        room = dict(id='pug', phase='voting', seconds=20, team='red', blue=['Blue']*7, red=['Red']*7,
                    options=[dict(id=m, label=m, votes=0) for m in ('Katabatic', 'Torment', 'Hollow')])
        panel.state = {'room': room}
        panel.render()
        self.assertEqual(panel.teams['red'].cget('text').splitlines(), ['Red']*7)
        panel.votes[1].invoke()
        self.assertEqual(requests.pop(), ('vote', {'room': 'pug', 'map': 'Torment'}))
        self.assertEqual(panel.launch.cget('state'), 'disabled')
        room['options'].pop()
        room['redRoles'] = ['Capper'] * 7
        panel.render()
        self.assertFalse(panel.votes[2].grid_info())
        self.assertIn('Capper · Red', panel.teams['red'].cget('text'))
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
