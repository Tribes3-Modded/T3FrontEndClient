"""Exercise desktop controls with a fake lobby and game, without network or game launch."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import gc
import sys
from threading import Event
from types import SimpleNamespace
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
import unittest
from test_tk_cleanup import cleanup_tk_root
from unittest.mock import Mock, patch

from desktop_launcher import (Desktop, GAME_DEFAULT_READOUT, LOBBY_LOCK_RULES_ENABLED,
                              UNSAVED_PROJECTILE_STATUS)
from community_transport import CommunityConnectionError, CommunityError, RESULT_STATS
from community_maps import BY_ID, MapDefinition, options


class FakeLobby:
    def __init__(self):
        self.room = {'code':'ABC234','map':'Katabatic','phase':'setup','playerId':'one',
                     'players':[{'id':'one','name':'One','team':None,'leader':True},
                                {'id':'two','name':'Two','team':None,'leader':False}]}
        self.calls = []
    def capabilities(self): return {'matchStartEnabled':True,'gameClientReady':True}
    def create(self,name): self.calls.append(('create',name));return self.room
    def join(self,code,name): self.calls.append(('join',code,name));return self.room
    def action(self,operation,**data):
        self.calls.append((operation,data))
        if operation=='team':
            ident=data.get('playerId','one')
            next(p for p in self.room['players'] if p['id']==ident)['team']=data['team']
        elif operation=='map': self.room['map']=data['map']
        elif operation == 'rules' and 'locked' in data:
            self.room['locked'] = data['locked']
        elif operation == 'rules' and 'teamBalanceLimit' in data:
            self.room['teamBalanceLimit'] = data['teamBalanceLimit']
        elif operation == 'rules' and 'waitForAllPlayers' in data:
            self.room['waitForAllPlayers'] = data['waitForAllPlayers']
        elif operation=='start': self.room['phase']='ready'
        elif operation=='stop': self.room['phase']='stopped'
        elif operation=='leave': return None
        return self.room


class MutatorLobby(FakeLobby):
    def __init__(self, *, capacity=24, flag_default=True, **caps):
        super().__init__()
        self.capacity = capacity
        self.flag_default = flag_default  # False: a host from before flag indicators defaulted to on
        self.caps = {'matchStartEnabled': True, 'matchRulesEnabled': True, 'matchLimitsEnabled': True,
                     'fallDamageEnabled': True, 'privateLobbyAdmission': True,
                     LOBBY_LOCK_RULES_ENABLED: True, 'waitForAllPlayersEnabled': True,
                     'spectateEnabled': True, **caps}

    def capabilities(self):
        return self.caps

    def create(self, name, *, locked=False, **_options):
        self.calls.append(('create', name, locked))
        self.room = {'code': 'ABC234', 'map': 'Drydock', 'phase': 'setup', 'playerId': 'one',
                     'players': [{'id': 'one', 'name': name, 'team': None, 'leader': True}],
                     'availableMaps': options(('Drydock',)),
                     'locked': locked, 'allowSpectators': True, 'weather': None, 'weatherDefault': True,
                     'boundary': None, 'boundaryDefault': None, 'waitForAllPlayers': False,
                     'matchLimits': {'scoreLimit': None, 'matchMinutes': None},
                     'rules': {'botCount': 0, 'retailCapturePoint': True, 'flagIndicators': self.flag_default,
                               'fallDamage': False}}
        if self.caps.get('speedCapsEnabled'):
            self.room['speedCaps'] = dict(light=0, medium=0, heavy=0)
        return self.room

    def action(self, operation, **data):
        if operation == 'rules':
            self.calls.append((operation, data))
            settings = data.get('preset', data)
            old = self.room['rules']
            rules = settings.get('rules', {key: settings[key] for key in settings.keys() & old.keys()})
            if rules.get('botCount', old['botCount']) + len(self.room['players']) > self.capacity:
                raise CommunityError(f'Players and bots must fit within the {self.capacity} match slots.')
            rules_update = {**old, **rules}
            fields = ('weather', 'boundary', 'matchLimits', 'waitForAllPlayers', 'locked', 'speedCaps',
                      'stationVehicles')
            self.room = {**self.room, 'rules': rules_update,
                         **{key: settings[key] for key in fields if key in settings}}
            return self.room
        if operation == 'spectators':
            self.calls.append((operation, data))
            self.room = {**self.room, 'allowSpectators': data['allow']}
            return self.room
        return super().action(operation, **data)

class FakeGame:
    def __init__(self): self.started=False;self.stopped=False
    def start(self, *, expected_map=None, expected_match_id=None): self.started=True;return 'starting'
    def snapshot(self): return {'status':'playing' if self.started else 'idle','error':None,'run':None}
    def stop(self): self.stopped=True


class DesktopTest(unittest.TestCase):
    def setUp(self):
        # A Desktop built without a settings folder must not write the developer's own saved window (#248).
        profile = TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        local = patch('desktop_launcher.local_directory', return_value=Path(profile.name))
        local.start()
        self.addCleanup(local.stop)

    def tearDown(self):
        gc.collect()  # Tcl variables retain thread affinity after root.destroy().

    def test_fullscreen_cancel_creation_switches_servers_before_stale_reply(self):
        direct_src = Path(__file__).resolve().parent / 'experimental/direct-hosting/src'
        with patch.object(sys, 'path', [str(direct_src), *sys.path]):
            from direct_client import RegionalServerPicker
        endpoint = {'hostname': 'target.example.com', 'https_port': 18443}
        coordinator = SimpleNamespace(hostname=endpoint['hostname'], port=endpoint['https_port'],
                                      connection=endpoint, context=None)
        lobby = FakeLobby()
        lobby.capabilities = lambda: {'lobbyStartCancellation': True}
        lobby.accept_lobby_creation = Mock(return_value=lobby.room)
        lobby.cancel_lobby_start = Mock()
        requested, allow_reply = Event(), Event()

        def create(_name, _request_id, **_options):
            requested.set()
            if not allow_reply.wait(5):
                raise RuntimeError('Test did not release the creation reply')
            return {'room': lobby.room}

        lobby.request_lobby_creation = create
        root = tk.Tk()
        root.withdraw()
        root._phoenix_embedded = True
        app = Desktop(root, lobby, lambda _: FakeGame())

        def wait_for(condition):
            deadline = time.monotonic() + 3
            while not condition() and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertTrue(condition())

        try:
            wait_for(lambda: not app.busy)
            app.name.set('One')
            switched = Mock()
            with patch.object(RegionalServerPicker, 'refresh'):
                picker = RegionalServerPicker(app, coordinator, ('local', 'Local'), switched)
            picker.connected_id = 'local'
            picker.open_lobby_channel = 'test'
            picker.choices = [('local', 'Local', None), ('target', 'Target', endpoint)]
            picker.menu['values'] = ('Local', 'Target')
            app.lobby_create_button.invoke()
            self.assertTrue(requested.wait(3))
            request_id = app.lobby_start.request_id
            self.assertFalse(picker.available())
            self.assertEqual(app.lobby_create_button.cget('text'), 'Cancel')
            app.lobby_create_button.invoke()
            wait_for(lambda: app.lobby_start is None)
            lobby.cancel_lobby_start.assert_called_once_with(request_id, None)
            self.assertTrue(picker.available())
            self.assertIsNone(app.room)
            self.assertFalse(allow_reply.is_set())
            with patch('direct_client.DirectClient') as candidate:
                candidate.return_value.capabilities.return_value = {}
                picker.connect_choice('target', 'Target', endpoint)
                wait_for(lambda: switched.called)
            switched.assert_called_once_with(endpoint, ('target', 'Target'))
            allow_reply.set()
            wait_for(lambda: not app.lobby_start_messages.empty())
            app.poll_lobby_start()
            lobby.accept_lobby_creation.assert_not_called()
            self.assertIsNone(app.room)
        finally:
            allow_reply.set()
            app.close()
            app.close_worker.join(timeout=2)

    def test_fullscreen_start_tracks_send_and_reply_before_host_progress(self):
        from community_transport import CommunityClient
        root = tk.Tk()
        root.withdraw()
        root._phoenix_embedded = True
        lobby = FakeLobby()
        lobby.capabilities = lambda: {'lobbyStartCancellation': True, 'matchStartEnabled': True}
        lobby.code, lobby.token, lobby.player_id = 'ABC234', 'private-token', 'one'
        client = CommunityClient('community.test', 18443, '100.101.0.1', {})
        lobby.request_match_start = client.request_match_start
        app = Desktop(root, lobby, lambda _: FakeGame())
        send, reply = Event(), Event()

        def wait_for(condition):
            deadline = time.monotonic() + 3
            while not condition() and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertTrue(condition(), app.phase.get())

        try:
            wait_for(lambda: not app.busy)
            app.render(lobby.room)
            with patch('community_transport.PinnedHTTPSConnection') as connection, patch('desktop_launcher.print') as log:
                conn = connection.return_value
                conn.request.side_effect = lambda *a, **kw: send.wait(4)
                response = Mock(status=200)
                response.getheader.return_value = 'application/json'
                room = dict(lobby.room, phase='starting', match={'id': 'm', 'status': 'starting',
                                                                 'progress': 'Checking server files (2s elapsed)'})
                response.read.return_value = json.dumps({'room': room}).encode()
                conn.getresponse.side_effect = lambda: reply.wait(4) and response
                app.start_button.invoke()
                self.assertIn('Sending start request', app.phase.get())
                send.set()
                wait_for(lambda: 'Server is checking the map and players' in app.phase.get())
                app.lobby_start.started_at = time.monotonic() - 7
                app.poll_lobby_start()
                self.assertIn('7s elapsed', app.phase.get())
                app.render(lobby.room)
                self.assertIn('Server is checking the map and players', app.phase.get())
                reply.set()
                # #934: the host's own elapsed ending is replaced by the Starter's single clock.
                wait_for(lambda: 'Starting — server: Checking server files (' in app.phase.get())
                self.assertNotIn('elapsed', app.phase.get())
                self.assertEqual(conn.request.call_count, 1)
                log.assert_not_called()
        finally:
            send.set()
            reply.set()
            app.close()
            app.close_worker.join(timeout=2)

    def test_fullscreen_cancel_match_remains_available_until_host_confirms_cleanup(self):
        root = tk.Tk()
        root.withdraw()
        root._phoenix_embedded = True
        lobby = FakeLobby()
        lobby.capabilities = lambda: {'lobbyStartCancellation': True, 'matchStartEnabled': True}
        lobby.code, lobby.token, lobby.player_id = 'ABC234', 'token', 'one'
        seat = (lobby.code, lobby.token, lobby.player_id)
        lobby.request_match_start = Mock(return_value=dict(lobby.room, phase='starting',
                                                          match={'id': 'm', 'status': 'starting'}))
        lobby.cancel_lobby_start = Mock(side_effect=[CommunityConnectionError('Connection interrupted'), None])
        app = Desktop(root, lobby, lambda _: FakeGame())

        def wait_for(condition):
            deadline = time.monotonic() + 3
            while not condition() and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertTrue(condition())

        try:
            wait_for(lambda: not app.busy)
            app.render(lobby.room)
            app.start_button.invoke()
            request_id = app.lobby_start.request_id
            wait_for(lambda: app.room['phase'] == 'starting')
            lobby.request_match_start.assert_called_once()
            self.assertEqual(lobby.request_match_start.call_args.args, (request_id, seat))
            self.assertEqual(app.leave_button.cget('text'), 'Cancel')
            app.leave_button.invoke()
            wait_for(lambda: 'Cancellation is unconfirmed' in app.status.get())
            self.assertIn('Select Cancel to clear', app.phase.get())
            self.assertEqual(app.leave_button.cget('state'), 'normal')
            self.assertEqual(lobby.code, seat[0])
            app.leave_button.invoke()
            wait_for(lambda: app.lobby_start is None)
            self.assertEqual(lobby.cancel_lobby_start.call_count, 2)
            lobby.cancel_lobby_start.assert_called_with(request_id, seat)
            self.assertIsNone(lobby.code)
            self.assertIsNone(app.room)
        finally:
            app.close()
            app.close_worker.join(timeout=2)

    def test_fullscreen_lobby_report_keeps_the_panel_and_roster_still(self):
        root = tk.Tk()
        root.geometry('960x700')
        root._phoenix_embedded = True
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            app.build_fullscreen_status()
            app.set_fullscreen_status_width(960)
            app.show_fullscreen_scene()
            app.show_panel('lobbies')
            app.render(lobby.room)

            def geometry():
                app.refresh_fullscreen_status()
                root.update_idletasks()
                return (app.fullscreen_status.winfo_reqheight(), app.fullscreen_status.winfo_reqwidth(),
                        app.room_card.winfo_geometry(), app.rosters['blue'].winfo_geometry(),
                        app.room_actions.winfo_geometry())

            geometry()
            quiet = geometry()
            app.phase.set('Waiting for the match server')
            app.status.set('Connection interrupted')
            app.preparation.set('Preparing game files')
            app.visible_map_progress = (2, 9)
            app.show_release_progress('Updating client ' * 45)
            self.assertEqual(geometry(), quiet)
            report = app.lobby_report
            self.assertTrue(report.winfo_ismapped())
            self.assertFalse(app.fullscreen_activity.winfo_manager())
            self.assertFalse(app.fullscreen_server.winfo_manager())
            self.assertFalse(app.room_status.winfo_manager())
            self.assertEqual(app.lobby_banner.detail, '')
            text = report.get('1.0', 'end-1c')
            for message in (app.phase.get(), app.status.get(), app.preparation.get(),
                            '2 / 9 files', 'Updating client', app.server_connection_text.get()):
                self.assertIn(message, text)
            self.assertLess(report.yview()[1], 1)
            report.yview_moveto(1)
            root.update_idletasks()
            self.assertGreater(report.yview()[0], 0)
            app.visible_map_progress = (3, 9)
            self.assertEqual(geometry(), quiet)
            self.assertGreater(report.yview()[0], 0)
            app.status.set('')
            app.preparation.set('')
            app.visible_map_progress = None
            app.show_release_progress('')
            self.assertEqual(geometry(), quiet)
            self.assertNotIn('Preparing game files', report.get('1.0', 'end-1c'))
            app.show_fullscreen_scene()
            geometry()
            self.assertFalse(report.winfo_ismapped())
            self.assertTrue(app.fullscreen_server.winfo_ismapped())
        finally:
            app.close()
            app.close_worker.join(timeout=2)

    def test_fullscreen_status_follows_connection_and_preparation_across_pages(self):
        root = tk.Tk()
        root.withdraw()
        root._phoenix_embedded = True
        lobby = FakeLobby()
        lobby.announced_server_label = 'Palo Alto Dev (US West)'
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            app.build_fullscreen_status()
            app.set_fullscreen_status_width(330)
            app.show_fullscreen_scene()
            app.refresh_fullscreen_status()
            self.assertIn('Palo Alto Dev (US West)', app.fullscreen_server.cget('text'))
            app.set_live_server('GameServer01 (test)')
            app.set_live_ping(42)
            app.visible_map_progress = (2, 7)
            app.preparation.set('Preparing game files…')
            app.show_release_progress('Updating client…')
            app.refresh_fullscreen_status()
            self.assertEqual(root.pack_slaves(), [app.fullscreen_status])
            self.assertIn('42 ms lobby ping', app.fullscreen_server.cget('text'))
            for message in ('2 / 7 files', 'Preparing game files…', 'Updating client…'):
                self.assertIn(message, app.fullscreen_activity.cget('text'))
            self.assertEqual(float(app.fullscreen_progress.cget('value')), 2)
            app.info_panel('connection_window', 'About')
            self.assertIn(app.fullscreen_status, root.pack_slaves())
            app.update_server_indicator(connected=False)
            app.visible_map_progress = None
            app.preparation.set('')
            app.show_release_progress('')
            app.status.set('Free up space on the game workspace.')
            app.refresh_fullscreen_status()
            self.assertIn('Connection interrupted', app.fullscreen_server.cget('text'))
            self.assertEqual(app.fullscreen_activity.cget('text'), 'Free up space on the game workspace.')
            self.assertFalse(app.fullscreen_progress.winfo_manager())
        finally:
            app.close()
            app.close_worker.join(timeout=2)

    def test_fullscreen_start_waits_for_previous_preparation_to_close(self):
        root = tk.Tk()
        root.withdraw()
        root._phoenix_embedded = True
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())

        def wait_idle():
            deadline = time.monotonic() + 2
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertFalse(app.busy)

        try:
            wait_idle()
            lobby.room['preparation'] = {'status': 'stopping', 'progress': 'Loading the prior map…'}
            app.render(lobby.room)
            self.assertEqual(app.start_button.cget('state'), 'disabled')
            self.assertIn('previous server preparation', app.phase.get())
            self.assertNotIn('Loading the prior map', app.phase.get())
            app.start_button.invoke()
            app.call_action('start')
            self.assertFalse(app.busy)
            self.assertNotIn(('start', {}), lobby.calls)

            lobby.room['preparation'] = {'status': 'ready', 'progress': 'Map loaded.'}
            app.render(lobby.room)
            app.busy = app.background_busy = True
            app.start_button.invoke()
            queued_start, _ = app.queued_action
            app.render(dict(lobby.room, preparation={'status': 'stopping'}))
            with self.assertRaisesRegex(CommunityError, 'previous server preparation'):
                queued_start()
            self.assertNotIn(('start', {}), lobby.calls)
            app.queued_action = None
            app.busy = app.background_busy = False

            app.render(lobby.room)
            self.assertEqual(app.start_button.cget('state'), 'normal')
            app.start_button.invoke()
            self.assertEqual(app.start_button.cget('state'), 'disabled')
            app.start_button.invoke()
            wait_idle()
            self.assertEqual(lobby.calls.count(('start', {})), 1)
            self.assertEqual(app.room['phase'], 'ready')
        finally:
            app.close()
            app.close_worker.join(timeout=2)

    def test_play_shows_live_match_server_ping_and_roster_next_to_lobby_form(self):
        with TemporaryDirectory() as profile, patch('desktop_launcher.maximize_window'):
            root = tk.Tk()
            root.withdraw()
            lobby = FakeLobby()
            match_id = '9'*32
            match = dict(id=match_id, map='Katabatic', label='Katabatic',
                         playerCount=2, playerCapacity=24, spectatorCount=1, spectatorCapacity=25,
                         canSpectate=True, canJoin=True,
                         roster=[dict(name='One', team='blue'), dict(name='Two', team='red')])
            lobby.live_matches = Mock(return_value=[match])
            lobby.lobby_ping_ms = Mock(return_value=67)
            app = Desktop(root, lobby, lambda _: FakeGame(), name_settings_dir=profile)
            root.geometry('1430x900+24000+24000')
            try:
                root.deiconify()
                deadline = time.monotonic() + 5
                while app.busy and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.01)
                self.assertFalse(app.busy, 'The initial connection must complete before testing match refresh.')
                app.set_live_server('Atlanta (US East)')
                app.caps.update(spectateEnabled=True, privateLobbyAdmission=True)
                app.capabilities_loaded = True

                app.refresh_live_matches()
                while app.live_request_busy and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.01)
                app.live_list.selection_set(match_id)
                app.live_selection = match_id
                app.select_live_match(None)
                root.update_idletasks()
                lobby.live_matches.assert_called_once()
                self.assertEqual(app.live_list.set(match_id, 'server'), 'Atlanta (US East)')
                lobby.lobby_ping_ms.assert_called_once_with()
                self.assertEqual(app.live_list.set(match_id, 'ping'), '67 ms')
                self.assertEqual(app.server_connection_text.get(), 'Connected · 67 ms lobby ping')
                app.set_server_selection_status('Current host is no longer enrolled. Select another server.')
                app.set_live_ping(23)
                self.assertEqual(app.server_connection_text.get(),
                                 'Current host is no longer enrolled. Select another server.')
                app.set_server_selection_status('')
                self.assertEqual(app.server_connection_text.get(), 'Connected · 23 ms lobby ping')
                self.assertEqual(app.live_roster_table.item(app.live_roster_table.get_children()[0], 'values'),
                                 ('One', 'Two'))
                self.assertTrue(app.lobby_create_button.winfo_ismapped())
                self.assertTrue(app.join_button.winfo_ismapped())
                for viewport, expected in (('11i', (1, 1)), ('7i', (2, 0))):
                    app.layout_dashboard(SimpleNamespace(width=root.winfo_pixels(viewport)))
                    position = app.entry_panel.grid_info()
                    self.assertEqual((position['row'], position['column']), expected)
                self.assertNotIn('Server Browser', [str(widget.cget('text')) for widget in app.sidebar.winfo_children()
                                                    if isinstance(widget, tk.Button)])
                app.set_live_ping(None)
                self.assertEqual(app.live_list.set(match_id, 'ping'), '—')
            finally:
                app.close()
                app.close_worker.join(timeout=1)

    def test_team_deathmatch_appears_in_create_lobby_on_supported_servers(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        maps = options(('Drydock', 'Katabatic')) + [{'id': 'CommunityMap', 'label': 'Community Map'}]
        map_ids = [row['id'] for row in maps]
        lobby.capabilities = lambda: {
            **FakeLobby.capabilities(lobby), 'mapFileSync': 2, 'maps': maps,
            'lobbyModes': {'ctf': map_ids, 'tdm': map_ids},
        }
        lobby.create = Mock(return_value={**lobby.room, 'map': 'CommunityMap',
                                          'availableMaps': maps, 'matchMode': 'tdm'})
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 5
            while not app.capabilities_loaded and time.monotonic() < deadline:
                root.update()
                time.sleep(.02)
            app.render(None)
            self.assertEqual(tuple(app.mode_combo['values']), ('Capture the Flag', 'Team Deathmatch'))
            self.assertEqual(app.mode_row.winfo_manager(), 'grid')
            self.assertEqual(set(app.entry_map['values']), {'Drydock : T3 : Retail', 'Katabatic : T3 : Retail', 'Community Map : — : —'})
            app.create_mode.set('Team Deathmatch')
            app.render(None)
            self.assertEqual(set(app.entry_map['values']), {'Drydock : T3 : Retail', 'Katabatic : T3 : Retail', 'Community Map : — : —'})
            app.create_map_name.set(app.map_picker_labels['CommunityMap'])
            app.name.set('Player')
            app.create()
            deadline = time.monotonic() + 5
            while app.room is None and time.monotonic() < deadline:
                root.update()
                time.sleep(.02)
            lobby.create.assert_called_once_with('Player', mode='tdm', map_id='CommunityMap')
            self.assertIn('Team Deathmatch', app.room_heading.get())
        finally:
            app.close()
            app.close_worker.join(timeout=2)

    def test_lobby_dropdowns_stay_aligned_with_wrapped_map_credits(self):
        root = tk.Tk()
        root.withdraw()
        root._phoenix_embedded = True
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())
        root.geometry('1300x780+24000+24000')
        try:
            root.deiconify()
            app.render(dict(lobby.room, blueSide='A'))
            app.show_panel('lobbies')
            app.lobby_map_credit.set('Original map credit\nCommunity contributor credit')
            root.update_idletasks()
            self.assertTrue(app.map_combo.winfo_ismapped())
            self.assertTrue(app.side_combo.winfo_ismapped())
            self.assertEqual(app.map_combo.winfo_rooty(), app.side_combo.winfo_rooty())
        finally:
            app.close()
            app.close_worker.join(timeout=2)

    def test_play_dropdown_leaves_lobby_then_connects_from_the_selection_event(self):
        direct_src = Path(__file__).resolve().parent / 'experimental/direct-hosting/src'
        with patch.object(sys, 'path', [str(direct_src), *sys.path]):
            from direct_client import RegionalServerPicker

        endpoint = {'hostname': 'clanwars.example.com', 'https_port': 18443}
        coordinator = SimpleNamespace(hostname=endpoint['hostname'], port=endpoint['https_port'],
                                      connection=endpoint, context=None)

        with TemporaryDirectory() as profile, patch.object(RegionalServerPicker, 'refresh'):
            root = tk.Tk()
            root.withdraw()
            root._phoenix_embedded = True
            root.geometry('1200x740+24000+24000')
            lobby = FakeLobby()
            app = Desktop(root, lobby, lambda _: FakeGame(), name_settings_dir=profile)
            on_switch = Mock()
            picker = RegionalServerPicker(app, coordinator, ('local', 'Local'), on_switch)
            root.deiconify()

            def wait_idle():
                deadline = time.monotonic() + 4
                while app.busy and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.01)
                self.assertFalse(app.busy)

            def pick(index):
                picker.menu.current(index)
                picker.menu.event_generate('<<ComboboxSelected>>')
                root.update()
                wait_idle()

            try:
                root.update()
                wait_idle()
                app.render(lobby.room)
                picker.connected_id = 'local'
                picker.open_lobby_channel = 'test'
                picker.choices = [('local', 'Local', dict(endpoint, hostname='local.example.com')),
                                  ('target', 'Target', endpoint)]
                picker.menu['values'] = ('Local', 'Target')
                with patch.object(lobby, 'action', side_effect=CommunityError('Leave refused')) as leave, \
                        patch('direct_client.DirectClient') as candidate:
                    pick(0)
                    leave.assert_not_called()
                    app.game_status = 'playing'
                    picker.menu.current(1)
                    picker.menu.event_generate('<<ComboboxSelected>>')
                    leave.assert_not_called()
                    candidate.assert_not_called()
                    self.assertEqual(picker.menu.current(), 0)
                    app.game_status = 'idle'
                    pick(1)
                    leave.assert_called_once_with('leave')
                    candidate.assert_not_called()
                    self.assertEqual(picker.menu.current(), 0)
                    self.assertIs(app.room, lobby.room)
                    self.assertIn('Leave refused', picker.status.cget('text'))

                    order = []
                    leave.side_effect = lambda *_: order.append('leave')
                    candidate.return_value.capabilities.side_effect = CommunityError('Connection refused')
                    pick(1)
                    self.assertEqual(order, ['leave'])
                    self.assertIsNone(app.room)
                    self.assertEqual(picker.menu.current(), 0)
                    self.assertIn('Connection refused', picker.status.cget('text'))
                    on_switch.assert_not_called()

                    candidate.return_value.capabilities.side_effect = lambda: order.append('probe') or {}
                    pick(1)
                    self.assertEqual(order, ['leave', 'probe'])
                    self.assertIsNone(app.room)
                    on_switch.assert_called_once_with(endpoint, ('target', 'Target'))
            finally:
                app.close()
                app.close_worker.join(timeout=2)

    def test_regional_handoff_reuses_visible_tk_window_and_preserves_player_input(self):
        with TemporaryDirectory() as profile, patch('desktop_launcher.maximize_window'):
            root = tk.Tk()
            root.withdraw()
            first = Desktop(root, FakeLobby(), lambda _: FakeGame(), name_settings_dir=profile)
            root.geometry('1200x740+24000+24000')
            root.deiconify()
            root.update()
            handle = root.winfo_id()
            size = root.geometry()
            first.name.set('Player One')
            first.code.set('ABC234')
            first.close(keep_window=True)
            first.close_worker.join(timeout=1)
            self.assertTrue(root.winfo_viewable())
            second = Desktop(root, FakeLobby(), lambda _: FakeGame(), name_settings_dir=profile)
            try:
                root.update()
                self.assertEqual(root.winfo_id(), handle)
                self.assertEqual(root.geometry(), size)
                self.assertTrue(root.winfo_viewable())
                self.assertFalse(first.lobby_panel.winfo_exists())
                self.assertEqual(second.name.get(), 'Player One')
                self.assertEqual(second.code.get(), 'ABC234')
            finally:
                second.close()
                second.close_worker.join(timeout=1)

    def test_replacing_window_cancels_owned_timers_and_keeps_new_window_responsive(self):
        calls = []
        with TemporaryDirectory() as profile, patch('desktop_launcher.maximize_window'):
            root = tk.Tk()
            root.withdraw()
            app = Desktop(root, FakeLobby(), lambda _: FakeGame(), name_settings_dir=profile)
            try:
                app.schedule_ui(None, calls.append, 'first idle')
                root.update_idletasks()
                self.assertEqual(calls, ['first idle'])
                self.assertFalse(app.ui_timers)

                app.schedule_ui(0, calls.append, 'stale timer')
                app.schedule_ui(None, calls.append, 'stale idle')
                handles = set(app.ui_timers)
                self.assertEqual(len(handles), 2)
            finally:
                app.close()
                app.close_worker.join()

            self.assertFalse(handles.intersection(root.tk.splitlist(root.tk.call('after', 'info'))))
            replacement = tk.Tk()
            replacement.withdraw()
            new_app = Desktop(replacement, FakeLobby(), lambda _: FakeGame(), name_settings_dir=profile)
            try:
                new_app.schedule_ui(0, calls.append, 'replacement timer')
                replacement.update()
                self.assertEqual(calls, ['first idle', 'replacement timer'])
                self.assertFalse(new_app.ui_timers)
            finally:
                new_app.close()
                new_app.close_worker.join()

    def test_release_switch_shows_download_failure_and_restart_on_server_browser(self):
        root = tk.Tk()
        root.withdraw()
        with TemporaryDirectory() as profile, patch('desktop_launcher.maximize_window'):
            app = Desktop(root, FakeLobby(), lambda _: FakeGame(), name_settings_dir=profile)
            root.geometry('850x570+24000+24000')
            root.deiconify()
            finish = Event()
            worker_left = Event()
            errors = []
            root.report_callback_exception = lambda _type, error, _tb: errors.append(error)

            def switch(_root, _tag, *, progress):
                try:
                    progress(1, 3)
                    if not finish.wait(5):
                        raise TimeoutError('Test did not release the download.')
                    raise OSError('Store unavailable.')
                finally:
                    worker_left.set()

            def shown(message):
                widgets = [root]
                while widgets:
                    widget = widgets.pop()
                    if not widget.winfo_ismapped():
                        continue
                    if isinstance(widget, tk.Label) and message in widget.cget('text'):
                        return True
                    widgets.extend(widget.winfo_children())
                return False

            def wait(predicate, failure):
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    root.update()
                    if predicate():
                        return
                    time.sleep(.01)
                self.fail(failure)

            try:
                wait(lambda: not app.busy, 'Starter did not connect.')
                app.show_panel('live')
                app.release_needed = 'test-v2026.12.01.002'
                app.release_server_id = 'b' * 64
                with patch('desktop_launcher.ask_yes_no', return_value=True), \
                        patch('release_installs.switch_release', side_effect=switch):
                    app.offer_release_switch('The server is running a newer release.')
                    wait(lambda: shown('1 of 3 files'), 'Release progress is hidden in Server Browser.')
                    finish.set()
                    wait(lambda: shown('Store unavailable.'), 'Release error is hidden in Server Browser.')
                self.assertEqual(app.current_panel, 'lobbies')
                self.assertFalse(app.closing)

                def launch(_folder, *, reconnect_server):
                    self.assertTrue(shown('Starting test 2026.12.01.002'))

                with (patch('desktop_launcher.ask_yes_no', return_value=True),
                      patch('release_installs.switch_release', return_value=Path(profile)),
                      patch('release_installs.launch_install', side_effect=launch) as start):
                    app.offer_release_switch('The server is running a newer release.')
                    wait(lambda: app.closing, 'Starter did not restart after a successful download.')
                    start.assert_called_once_with(Path(profile), reconnect_server=app.release_server_id)
                self.assertEqual(errors, [])
            finally:
                finish.set()
                if app.release_offered:
                    worker_left.wait(2)
                if not app.closing:
                    app.close()

    def test_only_the_current_server_release_can_trigger_a_switch(self):
        running = {'channel': 'test', 'version': '2026.11.30.012', 'client': 'test-v2026.11.30.012'}
        first = {'channel': 'test', 'version': '2026.12.01.001', 'client': 'test-v2026.12.01.001'}
        second = {'channel': 'test', 'version': '2026.12.01.002', 'client': 'test-v2026.12.01.002'}
        app = Mock(map_sync=None, room=None, current_panel='lobbies')
        with patch('code_sets.running_release', return_value=running):
            Desktop.set_capabilities(app, {'release': running})
            self.assertIsNone(app.release_needed)
            app.schedule_ui.assert_not_called()

            Desktop.set_capabilities(app, {'release': first})
            Desktop.set_capabilities(app, {'release': second})
            self.assertEqual(app.release_needed, second['client'])

        self.assertEqual(app.schedule_ui.call_count, 2)
        for scheduled in app.schedule_ui.call_args_list:
            scheduled.args[1]()
        app.offer_release_switch.assert_called_once()
        self.assertIn(second['version'], app.offer_release_switch.call_args.args[0])

    def test_confirming_an_outdated_release_offer_never_starts_its_download(self):
        original = 'test-v2026.12.01.001'
        latest = 'test-v2026.12.01.002'
        app = Mock(closing=False, release_needed=original, release_offered=None)

        def confirm(*args, **kwargs):
            app.release_needed = latest
            return True

        with patch('desktop_launcher.ask_yes_no', side_effect=confirm):
            Desktop.offer_release_switch(app, 'Server release changed.')

        app.run_async.assert_not_called()
        app.root.after.assert_not_called()

    def test_version_label_wraps_inside_narrow_sidebar_at_high_dpi(self):
        for version in ('Dev build 2026.12.01.002', 'Release 2026.11.30.011'):
            with self.subTest(version=version), TemporaryDirectory() as profile:
                root = tk.Tk()
                app = None
                try:
                    root.withdraw()
                    root.tk.call('tk', 'scaling', 2.0)
                    with patch('desktop_launcher.starter_version', return_value=version):
                        app = Desktop(root, FakeLobby(), lambda _: FakeGame(), name_settings_dir=profile)
                    root.geometry('850x570')
                    root.deiconify()
                    root.update()
                    label, = [widget for widget in app.sidebar.winfo_children()
                              if isinstance(widget, tk.Label) and widget.cget('text') == version]
                    font = tkfont.Font(root=root, font=label.cget('font'))
                    self.assertGreater(font.measure(version), label.winfo_width())
                    self.assertLessEqual(font.measure(version.split()[-1]), label.winfo_width())
                    self.assertEqual(int(label.cget('wraplength')), label.winfo_width())
                    self.assertGreaterEqual(label.winfo_height(), 2 * font.metrics('linespace'))
                finally:
                    if app is None:
                        root.destroy()
                    else:
                        app.close()
                        app.close_worker.join(timeout=1)

    def test_maps_table_shows_friendly_columns_sorts_and_searches(self):
        sync = Mock(session_enabled=True, cancelled=Event(), status='', progress=None, local_version=0)
        sync.refresh_map_index.side_effect = lambda: []
        sync.local_maps.side_effect = lambda index, *, on_row: []
        def row(ident, tag):
            return {'id': ident, 'label': ident, 'gameTag': tag, 'bytes': 1048576, 'contentHash': 'a' * 64,
                    'manifestHash': 'b' * 64, 'state': 'Not downloaded', 'removable': False}
        rows = [row('DMW_TWLKatabatic_T2', 'T2'), row('DMW_DangerousCrossing_TA', 'TA'), row('Raindance', 'T1')]
        listing = {'DMW_TWLKatabatic_T2': {'name': 'Katabatic', 'game': 'T2', 'source_version': 'TWL',
                                           'version': '2026.12.06.003'},
                   'DMW_DangerousCrossing_TA': {'name': 'Dangerous Crossing', 'game': 'TA',
                                                'source_version': 'Parting Gifts 2016', 'version': '2026.12.05.001'}}
        root = tk.Tk(); root.withdraw()
        lobby = FakeLobby()
        lobby.capabilities = lambda: {'mapFileSync': 2, 'mapSessionSync': 3, 'matchStartEnabled': True,
                                      'mapListing': listing, 'mapListingVersion': 1}
        app = Desktop(root, lobby, lambda _: FakeGame(), map_sync=sync)
        try:
            deadline = time.monotonic() + 3
            while app.busy and time.monotonic() < deadline:
                root.update(); time.sleep(.01)
            app.show_panel('maps')
            app.render_map_rows(rows)
            table = app.maps_table
            self.assertEqual(table.item('DMW_TWLKatabatic_T2', 'values')[:4],
                             ('Katabatic', 'T2', 'TWL', '2026.12.06.003'))
            self.assertEqual(table.item('Raindance', 'values')[:4], ('Raindance', 'T1', '', 'bbbbbbbb'))
            self.assertEqual(table.get_children(), ('DMW_DangerousCrossing_TA', 'DMW_TWLKatabatic_T2', 'Raindance'))
            app.sort_maps('version'); app.sort_maps('version')  # newest listing first
            self.assertEqual(table.get_children()[:2], ('DMW_TWLKatabatic_T2', 'DMW_DangerousCrossing_TA'))
            app.map_search.set('kata')
            self.assertEqual(table.get_children(), ('DMW_TWLKatabatic_T2',))
            app.map_search.set('dmw_dangerous')  # the raw id still finds it
            self.assertEqual(table.get_children(), ('DMW_DangerousCrossing_TA',))
            app.map_search.set('')
            self.assertEqual(len(table.get_children()), 3)
        finally:
            app.close()
            app.close_worker.join(timeout=1)

    def test_maps_store_entries_display_without_becoming_lobby_or_download_options(self):
        from map_sync_contract import map_store_catalog

        sync = Mock(session_enabled=True, cancelled=Event(), status='', progress=None, local_version=0)
        installed = {'id': 'CommunityArena', 'label': 'Community Arena', 'bytes': 1,
                     'manifestHash': 'a' * 64, 'contentHash': 'b' * 64}
        local = dict(installed, id='OtherMap', label='Other Map')
        sync.refresh_map_index.return_value = [installed, local]
        sync.local_maps.side_effect = lambda rows, *, on_row: [
            dict(row, state='Downloaded' if row is local else 'Not downloaded', removable=row is local)
            for row in rows
        ]
        older, newer = '2026.12.06.001', '2026.12.06.002'
        sync.map_store_catalog.return_value = map_store_catalog({
            'format': 1, 'channel': 'test', 'stale': False, 'items': [
                {'id': 'communityarena', 'version': newer, 'status': 'refused', 'reason': 'invalid'},
                {'id': 'FutureMap', 'version': newer, 'status': 'pending'},
                {'id': 'ListedMap', 'version': newer, 'status': 'unreleased'},
            ],
        })
        lobby = FakeLobby()
        lobby.capabilities = lambda: {'mapFileSync': 2, 'mapSessionSync': 3, 'mapStoreCatalog': 1,
                                      'maps': [{'id': 'CommunityArena', 'label': 'Community Arena'}],
                                      'mapListingVersion': 1, 'mapListing': {'CommunityArena': {'name': 'Community Arena',
                                          'game': 'T2', 'source_version': None, 'version': older}}}
        root = tk.Tk()
        root.withdraw()
        app = Desktop(root, lobby, lambda _: FakeGame(), map_sync=sync)
        try:
            app.show_panel('maps')
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                root.update()
                if (app.map_store_catalog is not None and app.map_rows.get('OtherMap', {}).get('state') == 'Downloaded'):
                    break
                time.sleep(.01)
            table = app.maps_table
            self.assertEqual(table.heading('store', 'text'), 'Store (test)')
            self.assertEqual(table.set('CommunityArena', 'version'), older)
            self.assertEqual(table.set('CommunityArena', 'store'), f'{newer} · released')
            self.assertEqual(table.set('CommunityArena', 'server'), 'Refused · invalid release')
            self.assertEqual(table.set('OtherMap', 'store'), 'Local only')
            self.assertEqual(table.set('OtherMap', 'status'), 'Downloaded')
            self.assertEqual(table.set('FutureMap', 'server'), 'Awaiting sync')
            self.assertEqual(table.set('ListedMap', 'store'), f'{newer} · listed only')
            self.assertEqual(app.map_index_rows, [installed, local])
            table.selection_set('FutureMap')
            root.update()
            self.assertEqual(str(app.map_download.cget('state')), 'disabled')
            app.queue_selected_maps()
            sync.sync_map.assert_not_called()
            self.assertNotIn('FutureMap', repr(app.caps['maps']))
        finally:
            app.close()
            app.close_worker.join(2)

    def test_map_selection_help_opens_once_and_can_be_reopened(self):
        profile = Path(self.enterContext(TemporaryDirectory()))

        def new_desktop():
            root = tk.Tk()
            root.withdraw()
            sync = Mock(session_enabled=False, cancelled=Event(), status='', progress=None)
            return Desktop(root, FakeLobby(), lambda _: FakeGame(), name_settings_dir=profile, map_sync=sync)

        app = new_desktop()
        try:
            app.show_panel('maps')
            help_window = app.map_selection_help_window
            self.assertIsNotNone(help_window)
            label, dismiss = help_window.winfo_children()
            self.assertIn('Ctrl-click', label.cget('text'))
            self.assertIn('Shift-click', label.cget('text'))
            self.assertIn('Download selected', label.cget('text'))
            dismiss.invoke()
            self.assertIsNone(app.map_selection_help_window)
            self.assertEqual(json.loads(app.map_selection_help_path.read_text()), {'dismissed': True})
            app.show_panel('lobbies')
            app.show_panel('maps')
            self.assertIsNone(app.map_selection_help_window)
        finally:
            app.close()
            app.close_worker.join(2)

        app = new_desktop()
        try:
            app.show_panel('maps')
            self.assertIsNone(app.map_selection_help_window)
            app.map_selection_help.invoke()
            self.assertIsNotNone(app.map_selection_help_window)
        finally:
            app.close()
            app.close_worker.join(2)

    def test_maps_list_supports_control_and_shift_click(self):
        root = tk.Tk()
        root.attributes('-alpha', 0)
        sync = Mock(session_enabled=False, cancelled=Event(), status='', progress=None)
        app = Desktop(root, FakeLobby(), lambda _: FakeGame(), map_sync=sync)
        try:
            app.show_panel('maps')
            app.map_selection_help_window.winfo_children()[-1].invoke()
            app.render_map_rows([
                {'id': identifier, 'label': label, 'gameTag': 'T2', 'bytes': 1,
                 'contentHash': 'a' * 64, 'manifestHash': 'b' * 64,
                 'state': 'Not downloaded', 'removable': False}
                for identifier, label in (('AlphaMap', 'A map'), ('BravoMap', 'B map'), ('CharlieMap', 'C map'))
            ])
            root.update()

            def click(identity, state=0):
                x, y, width, height = app.maps_table.bbox(identity)
                for sequence in ('<ButtonPress-1>', '<ButtonRelease-1>'):
                    app.maps_table.event_generate(sequence, x=x + min(8, width // 2),
                                                  y=y + height // 2, state=state)
                root.update()

            click('AlphaMap')
            click('CharlieMap', state=0x0004)
            self.assertEqual(set(app.maps_table.selection()), {'AlphaMap', 'CharlieMap'})
            click('AlphaMap')
            click('CharlieMap', state=0x0001)
            self.assertEqual(set(app.maps_table.selection()), {'AlphaMap', 'BravoMap', 'CharlieMap'})
        finally:
            app.close()
            app.close_worker.join(2)

    def test_maps_browser_manages_downloads_and_lobby_changes_prefetch_only_the_selection(self):
        sync = Mock(session_enabled=True, cancelled=Event(), status='', progress=None, local_version=0)
        metadata = {'id':'CommunityArena', 'label':'Community Arena', 'gameTag':'Community', 'bytes':1048576,
                    'contentHash':'a'*64, 'manifestHash':'b'*64}
        download = dict(metadata, state='Update available', removable=True)
        another = dict(metadata, id='OtherMap', label='Other Map')
        cached = dict(another, state='Downloaded', removable=False)
        sync.refresh_map_index.return_value = [another, metadata]
        scan_finished = Event()

        def scan(_, *, on_row):
            on_row(cached)
            if not scan_finished.wait(5):
                raise TimeoutError('The test did not release the map status scan.')
            checked = dict(download)
            on_row(checked)
            return [cached, checked]

        sync.local_maps.side_effect = scan
        sync.sync_map.side_effect = lambda *_, **__: download.update(state='Downloaded')
        sync.remove_map.side_effect = lambda *_: download.update(state='Not downloaded', removable=False)
        root = tk.Tk(); root.withdraw()
        lobby = FakeLobby()
        lobby.capabilities = lambda: {'mapFileSync':2, 'mapSessionSync':3, 'matchStartEnabled':True}
        app = Desktop(root, lobby, lambda _: FakeGame(), map_sync=sync)

        def wait(predicate):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                root.update()
                if predicate():
                    return
                time.sleep(.01)
            self.fail('Map browser did not complete its action.')

        try:
            wait(lambda: not app.busy)
            sync.start.assert_called_once_with(2, session_version=3, content_store=None)
            sync.map_index.assert_not_called()
            sync.prefetch.assert_not_called()
            opened = time.monotonic()
            app.show_panel('maps')
            wait(lambda: app.map_rows.get('OtherMap', {}).get('state') == 'Downloaded')
            self.assertEqual(app.maps_table.set('OtherMap', 'status'), 'Downloaded')
            if time.monotonic() - opened < 0.9:  # map-list-no-rehash (#1118): no progress line within a second
                self.assertNotIn('1/2', app.maps_notice.get())
            wait(lambda: '1/2' in app.maps_notice.get())  # a check still running after a second shows its count
            self.assertEqual(app.map_rows['CommunityArena']['state'], 'Checking…')
            app.maps_table.selection_set('CommunityArena')
            root.update()
            self.assertEqual(str(app.map_download.cget('state')), 'normal')
            app.map_download.invoke()
            wait(lambda: sync.sync_map.called)
            scan_finished.set()
            wait(lambda: not app.busy and app.map_rows['CommunityArena']['state'] == 'Downloaded')
            self.assertEqual(sync.sync_map.call_args.args, ('CommunityArena', 'a'*64, 'b'*64))
            self.assertEqual(sync.sync_map.call_args.kwargs['notice_target'], 'CommunityArena')
            app.map_remove.invoke()
            wait(lambda: not app.busy and app.map_rows['CommunityArena']['state'] == 'Not downloaded')
            sync.remove_map.assert_called_once_with('CommunityArena')
            original = dict(lobby.room, contentHash='a'*64, manifestHash='b'*64)
            app.render(original)
            app.render(original)
            changed = dict(original, map='Drydock', contentHash='c'*64, manifestHash='d'*64)
            app.render(changed)
            self.assertEqual([call.args[0] for call in sync.prefetch.call_args_list], [
                ('Katabatic', 'a'*64, 'b'*64), ('Drydock', 'c'*64, 'd'*64)])
        finally:
            scan_finished.set()
            app.close()
            app.close_worker.join(2)


    def test_maps_retries_a_failed_local_scan_with_the_same_verified_catalog(self):
        row = {'id': 'CommunityArena', 'label': 'Community Arena', 'gameTag': 'Community', 'bytes': 1,
               'contentHash': 'a'*64, 'manifestHash': 'b'*64}
        for retry in ('refresh', 'automatic'):
            with self.subTest(retry=retry), TemporaryDirectory() as profile:
                sync = Mock(session_enabled=True, cancelled=Event(), status='', progress=None, local_version=0)
                index = [row]
                sync.refresh_map_index.return_value = index
                sync.local_maps.side_effect = [
                    PermissionError('Local files are busy'),
                    [dict(row, state='Not downloaded', removable=False)],
                ]
                lobby = FakeLobby()
                lobby.capabilities = lambda: {'mapFileSync': 2, 'mapSessionSync': 3,
                                              'matchStartEnabled': True}
                root = tk.Tk()
                root.withdraw()
                clock = [0]

                def wait(predicate):
                    deadline = time.monotonic() + 2
                    while time.monotonic() < deadline:
                        root.update()
                        if predicate():
                            return
                        time.sleep(.01)
                    self.fail('The local map scan did not settle.')

                with patch('desktop_launcher.time', Mock(wraps=time, monotonic=lambda: clock[0])):
                    app = Desktop(root, lobby, lambda _: FakeGame(), map_sync=sync, name_settings_dir=profile)
                    try:
                        wait(lambda: app.capabilities_loaded)
                        app.show_panel('maps')
                        wait(lambda: 'Local files are busy' in app.maps_notice.get())
                        self.assertFalse(app.map_state_busy)
                        self.assertEqual(app.maps_table.set('CommunityArena', 'status'), 'Checking…')
                        app.maps_table.selection_set('CommunityArena')
                        root.update()
                        self.assertEqual(str(app.map_download.cget('state')), 'normal')
                        app.refresh_map_states()
                        self.assertEqual(sync.local_maps.call_count, 1)
                        if retry == 'refresh':
                            app.map_refresh.invoke()
                        else:
                            clock[0] = 30
                            app.refresh_map_states()
                        wait(lambda: app.maps_table.set('CommunityArena', 'status') == 'Not downloaded')
                        self.assertIs(app.map_index_rows, index)
                        self.assertEqual(sync.local_maps.call_count, 2)
                        self.assertEqual(app.maps_table.selection(), ('CommunityArena',))
                        self.assertEqual(app.maps_notice.get(), '')
                    finally:
                        app.close()
                        app.close_worker.join(2)

    def test_maps_refresh_updates_the_connected_host_picker_without_restarting(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        offered = options(('Katabatic', 'DangerousCrossing'))
        added = {'id': 'DraftT2028', 'label': 'Katabatic T2 v002'}
        store_only = {'id': 'StoreOnly', 'label': 'Store-only map'}
        version = {'gameTag': 'T2', 'bytes': 1, 'contentHash': 'a'*64, 'manifestHash': 'b'*64}
        rows = [dict(row, **version) for row in (added, store_only)]
        sync = Mock(session_enabled=True, cancelled=Event(), status='', progress=None, local_version=0)
        sync.refresh_map_index.return_value = rows
        sync.local_maps.side_effect = lambda index, **_: [
            dict(row, state='Not downloaded', removable=False) for row in index
        ]
        def capabilities():
            return {'mapFileSync': 2, 'mapSessionSync': 3, 'maps': list(offered),
                    'matchStartEnabled': True, 'gameClientReady': True}

        lobby.capabilities = Mock(side_effect=capabilities)
        with TemporaryDirectory() as profile:
            app = Desktop(root, lobby, lambda _: FakeGame(), map_sync=sync, name_settings_dir=profile)

            def wait(predicate):
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    root.update()
                    if predicate():
                        return
                    time.sleep(.01)
                self.fail('Map catalog did not settle.')

            try:
                wait(lambda: app.capabilities_loaded)
                app.show_panel('maps')
                wait(lambda: (not app.map_index_busy and not app.map_state_busy
                              and not app.lobby_map_catalog_busy and added['id'] in app.map_rows))
                selection = app.map_picker_labels[offered[1]['id']]
                app.create_map_name.set(selection)
                self.assertNotIn(added['id'], app.map_picker_labels)

                offered.append(added)
                lobby.capabilities.side_effect = CommunityError('Host unavailable for refresh.')
                app.map_refresh.invoke()
                wait(lambda: not app.map_index_busy and not app.lobby_map_catalog_busy)
                self.assertIn('Could not refresh lobby maps', app.lobby_map_catalog_notice.get())
                self.assertNotIn(added['id'], app.map_picker_labels)
                self.assertIn(added['id'], app.map_rows)

                lobby.capabilities.side_effect = capabilities
                app.map_refresh.invoke()
                wait(lambda: not app.map_index_busy and added['id'] in app.map_picker_labels)
                self.assertEqual(app.lobby_map_catalog_notice.get(), '')
                app.maps_table.selection_set(added['id'])
                root.update()
                app.map_download.invoke()
                wait(lambda: sync.sync_map.called and app.map_active is None)
                sync.sync_map.assert_called_once()
                app.show_panel('lobbies')
                for picker in (app.entry_map, app.map_combo):
                    self.assertIn(app.map_picker_labels[added['id']], picker['values'])
                    self.assertNotIn(store_only['id'], app.map_picker_labels)
                self.assertEqual(app.create_map_name.get(), selection)
            finally:
                app.close()
                app.close_worker.join(2)

    def test_create_picker_selects_arena_and_disables_create_when_no_mode_has_maps(self):
        from community_transport import MATCH_MODE_LABELS

        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        lobby.capabilities = lambda: {
            'mapFileSync': 2, 'mapSessionSync': 3,
            'maps': [{'id': 'TrialArena', 'label': 'Trial Arena'}],
            'lobbyModes': {'ctf': [], 'ta_arena': ['TrialArena']},
            'matchStartEnabled': True,
        }
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 3
            while not app.capabilities_loaded and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertTrue(app.capabilities_loaded)
            self.assertEqual(app.mode_combo['values'], (MATCH_MODE_LABELS['ta_arena'],))
            self.assertEqual(app.create_mode.get(), MATCH_MODE_LABELS['ta_arena'])
            self.assertEqual([item['id'] for item in app.map_options], ['TrialArena'])
            self.assertEqual(app.lobby_create_button.cget('state'), 'normal')

            app.caps['lobbyModes'] = {'ctf': []}
            app.render(None)
            self.assertEqual(app.create_mode.get(), '')
            self.assertEqual(app.create_map_name.get(), '')
            self.assertEqual(app.lobby_create_button.cget('state'), 'disabled')
            self.assertEqual(app.join_button.cget('state'), 'normal')
        finally:
            app.close()
            app.close_worker.join(2)

    def test_maps_refresh_updates_tdm_eligibility_without_changing_the_catalog(self):
        from community_transport import MATCH_MODE_LABELS, TEAM_DEATHMATCH

        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        offered = options(('Katabatic', 'DangerousCrossing'))
        katabatic, crossing = 'Katabatic : T3 : Retail', 'Dangerous Crossing : T3 : Retail'
        eligible = ['Katabatic']
        lobby.capabilities = lambda: {
            'mapFileSync': 2, 'mapSessionSync': 3, 'maps': list(offered),
            'lobbyModes': {TEAM_DEATHMATCH: list(eligible)},
            'matchStartEnabled': True, 'gameClientReady': True,
        }
        sync = Mock(session_enabled=True, cancelled=Event(), status='', progress=None, local_version=0)
        sync.refresh_map_index.return_value = []
        sync.local_maps.return_value = []
        app = Desktop(root, lobby, lambda _: FakeGame(), map_sync=sync)

        def wait_for_refresh():
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                root.update()
                if app.capabilities_loaded and not app.map_index_busy and not app.lobby_map_catalog_busy:
                    return
                time.sleep(.01)
            self.fail('Map picker did not settle.')

        try:
            wait_for_refresh()
            app.create_mode.set(MATCH_MODE_LABELS[TEAM_DEATHMATCH])
            app.render(None)
            self.assertEqual(app.entry_map['values'], (katabatic,))
            app.show_panel('maps')
            wait_for_refresh()

            eligible[:] = ['DangerousCrossing']  # The map inventory itself did not change.
            app.map_refresh.invoke()
            wait_for_refresh()
            self.assertEqual(app.entry_map['values'], (crossing,))
            self.assertEqual(app.map_combo['values'], (crossing,))
            self.assertEqual(app.create_map_name.get(), crossing)

            eligible.clear()
            app.map_refresh.invoke()
            wait_for_refresh()
            self.assertFalse(app.tdm_available)
            self.assertCountEqual(app.entry_map['values'], (katabatic, crossing))
        finally:
            app.close()
            app.close_worker.join(2)


    def test_map_picker_refresh_keeps_the_selected_identity_and_sends_it_to_the_host(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        offered = [{'id': 'DraftT2026', 'label': 'ArxNovena TA v014'},
                   {'id': 'DraftT2027', 'label': 'Arx Novena (TA)'}]
        lobby.room.update(map='DraftT2026', availableMaps=offered)
        entries = {'DraftT2026': {'name': 'Arx Novena', 'game': 'TA', 'source_version': '2016'},
                   'DraftT2027': {'name': 'Arx Novena', 'game': 'TA', 'source_version': '2018'}}
        lobby.capabilities = lambda: {
            'mapFileSync': 2, 'mapSessionSync': 3, 'maps': offered, 'matchStartEnabled': True,
            'mapListingVersion': 1, 'mapListing': {k: v.copy() for k, v in entries.items()},
        }

        def create(name, **options):
            lobby.calls.append(('create', name, options))
            lobby.room['map'] = options['map_id']
            return lobby.room

        lobby.create = create
        root._starter_play_draft = {'name': 'One', 'map': 'Arx Novena (TA)'}
        sync = Mock(session_enabled=True, cancelled=Event(), status='', progress=None, local_version=0)
        sync.refresh_map_index.return_value = []
        sync.local_maps.return_value = []
        app = Desktop(root, lobby, lambda _: FakeGame(), map_sync=sync)

        def wait_until(condition):
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                root.update()
                if condition():
                    return
                time.sleep(.01)
            self.fail('Map picker did not settle.')

        try:
            wait_until(lambda: app.capabilities_loaded and not app.busy)
            self.assertEqual(app.create_map_name.get(), 'Arx Novena : TA : 2018')
            self.assertCountEqual(app.entry_map['values'], ('Arx Novena : TA : 2016', 'Arx Novena : TA : 2018'))

            app.show_panel('maps')
            wait_until(lambda: not app.lobby_map_catalog_busy and not app.map_index_busy)
            entries['DraftT2027']['name'] = 'Arx Novena Remaster'
            app.map_refresh.invoke()
            wait_until(lambda: app.create_map_name.get() == 'Arx Novena Remaster : TA : 2018')
            app.create()
            wait_until(lambda: app.room is lobby.room and not app.busy)
            self.assertIn(('create', 'One', {'map_id': 'DraftT2027'}), lobby.calls)
            self.assertEqual(app.map_name.get(), 'Arx Novena Remaster : TA : 2018')

            app.map_name.set('Arx Novena : TA : 2016')
            app.choose_map()
            wait_until(lambda: ('map', {'map': 'DraftT2026'}) in lobby.calls and not app.busy)
            self.assertEqual(app.map_name.get(), 'Arx Novena : TA : 2016')
        finally:
            app.close()
            app.close_worker.join(2)

    def test_map_download_refreshes_lobby_after_an_older_catalog_reply(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        offered = options(('Katabatic',))
        added = {'id': 'DraftT2028', 'label': 'Katabatic T2 v002'}
        store_only = {'id': 'StoreOnly', 'label': 'Store-only map'}
        versions = {'gameTag': 'T2', 'bytes': 1, 'contentHash': 'a'*64, 'manifestHash': 'b'*64}
        rows = [dict(row, **versions) for row in (added, store_only)]
        request_started, release_reply = Event(), Event()
        hold_next_request = False

        def capabilities():
            nonlocal hold_next_request
            catalog = list(offered)
            if hold_next_request:
                hold_next_request = False
                request_started.set()
                if not release_reply.wait(5):
                    raise OSError('Test catalog reply was not released.')
            return {'mapFileSync': 2, 'mapSessionSync': 3, 'maps': catalog,
                    'matchStartEnabled': True, 'gameClientReady': True}

        def download(map_id, *_args, **_kwargs):
            if map_id == added['id']:
                offered.append(added)

        lobby.capabilities = Mock(side_effect=capabilities)
        sync = Mock(session_enabled=True, cancelled=Event(), status='', progress=None, local_version=0)
        sync.refresh_map_index.return_value = rows
        sync.local_maps.side_effect = lambda index, **_: [
            dict(row, state='Not downloaded', removable=False) for row in index
        ]
        sync.sync_map.side_effect = download

        def wait(predicate):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                root.update()
                if predicate():
                    return
                time.sleep(.01)
            self.fail('Map picker did not settle.')

        with TemporaryDirectory() as profile:
            app = Desktop(root, lobby, lambda _: FakeGame(), map_sync=sync, name_settings_dir=profile)
            try:
                wait(lambda: app.capabilities_loaded)
                app.show_panel('maps')
                wait(lambda: not app.map_index_busy and not app.lobby_map_catalog_busy and bool(app.map_rows))
                baseline_calls = lobby.capabilities.call_count
                hold_next_request = True
                app.map_refresh.invoke()
                wait(request_started.is_set)

                app.maps_table.selection_set(added['id'])
                root.update()
                app.map_download.invoke()
                wait(lambda: sync.sync_map.called and app.map_active is None)
                self.assertNotIn(added['id'], app.map_picker_labels)

                release_reply.set()
                wait(lambda: not app.lobby_map_catalog_busy and added['id'] in app.map_picker_labels)
                self.assertEqual(lobby.capabilities.call_count, baseline_calls + 2)
                for picker in (app.entry_map, app.map_combo):
                    self.assertIn(app.map_picker_labels[added['id']], picker['values'])
                    self.assertNotIn(store_only['id'], app.map_picker_labels)
            finally:
                release_reply.set()
                app.close()
                app.close_worker.join(2)

    def test_released_lobby_code_paste_and_skin_selection(self):
        profile = self.enterContext(TemporaryDirectory())
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame(), name_settings_dir=profile)
        try:
            deadline = time.monotonic() + 3
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertFalse(app.busy)
            with patch.object(root, 'clipboard_get', return_value='t3://join/abc234'):
                self.assertEqual(app.paste_lobby_code(), 'break')
            self.assertEqual(app.code.get(), 'ABC234')
            original = app.backdrop.source
            app.change_skin('diamond-sword')
            root.update_idletasks()
            self.assertEqual(app.skin, 'diamond-sword')
            self.assertTrue(app.skin_path.is_file())
            self.assertNotEqual(app.backdrop.source, original)
        finally:
            app.close()
            app.close_worker.join(2)

    def test_match_results_show_final_scores_and_remain_available_in_setup(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        lobby.map_label = lambda _: 'Katabatic'
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            stats = dict.fromkeys(RESULT_STATS, 0)
            stats.update(kills=4, deaths=2, assists=1, captures=3,
                         returns=5, flagGrabs=7, flagHeldSeconds=65.9)
            match_id = '1' * 32
            result = {'matchId': match_id, 'map': 'Katabatic', 'scores': {'blue': 3, 'red': 2},
                      'players': [{'name': 'One', 'team': 'blue', 'stats': stats}]}
            app.render(dict(lobby.room, phase='ended', match={'id': match_id}, lastResult=result))
            self.assertIn('Phoenix 3 – 2 Diamond Sword', app.phase.get())
            app.result_button.invoke()
            panel = app.result_window.winfo_children()[0]
            board = next(w for w in panel.winfo_children()[2].winfo_children() if w.winfo_class() == 'Treeview')
            self.assertEqual(board.item(board.get_children()[0], 'values'),
                             ('One', 'Phoenix', '4', '2', '1', '3', '5', '7', '1:05'))
            app.render(dict(lobby.room, lastResult=result))
            self.assertEqual(app.result_button.winfo_manager(), 'grid')
            app.render(dict(lobby.room, lastResult=dict(result, players=None)))
            self.assertFalse(app.result_button.winfo_manager())
        finally:
            app.close()
            app.close_worker.join(2)

    def test_private_restart_displays_countdown_and_hands_off_owned_client(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        game = FakeGame()
        app = Desktop(root, lobby, lambda _: game)
        try:
            deadline = time.monotonic() + 2
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            app.caps.update(matchRestartEnabled=True, gameClientReady=True)
            original = 'a' * 32
            room = lobby.room
            room.update(phase='ready', match={'id': original, 'status': 'ready'})
            room['players'][0]['team'] = 'blue'
            app.render(room)
            self.assertEqual(app.restart_button.cget('state'), 'normal')
            with patch('desktop_launcher.ask_text', return_value='Connection lost'), patch.object(app, 'call_action') as action:
                app.restart_button.invoke()
                action.assert_called_once_with('restart', matchId=original, reason='Connection lost')
            restart = {'stage': 'countdown', 'matchId': original, 'reason': 'Connection lost', 'seconds': 8}
            room['restart'] = restart
            own_game = {'status': 'playing', 'role': 'player', 'matchId': original, 'error': None}
            with patch.object(game, 'snapshot', return_value=own_game), patch.object(game, 'stop_replaced_match', return_value=True, create=True) as stop:
                for stage in ('countdown', 'draining'):
                    restart['stage'] = stage
                    app.render(room)
                    root.after_cancel(app.poll_handle)
                    app.poll()
                    self.assertEqual(app.game_button.cget('state'), 'disabled')
                    if stage == 'countdown':
                        self.assertIn('8s · Connection lost', app.phase.get())
                        stop.assert_not_called()
                stop.assert_called_once_with(original)
            restart.update(stage='complete', replacementMatchId='b' * 32)
            room['match'] = {'id': 'b' * 32, 'status': 'ready'}
            app.join_attempted_match = original
            app.render(room)
            with patch.object(app, 'join_game') as join:
                root.after_cancel(app.poll_handle)
                app.poll()
                join.assert_called_once()
        finally:
            app.close()
            app.close_worker.join(2)

    # Guards FIX(rematch-without-reason) T3BackEndServer#933.
    def test_restart_after_the_match_is_over_asks_no_reason(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 2
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            app.caps.update(matchRestartEnabled=True, gameClientReady=True)
            match_id = 'a' * 32
            room = lobby.room
            room['players'][0]['team'] = 'blue'
            for phase in ('stopped', 'ended', 'failed'):
                with self.subTest(phase=phase):
                    room.update(phase=phase, match={'id': match_id, 'status': phase})
                    app.render(room)
                    self.assertEqual(app.restart_button.cget('state'), 'normal')
                    with patch('desktop_launcher.ask_text') as ask, \
                            patch.object(app, 'call_action') as action:
                        app.restart_button.invoke()
                        ask.assert_not_called()
                        # An older host that still requires a reason accepts this one.
                        action.assert_called_once_with('restart', matchId=match_id, reason='Rematch')
        finally:
            app.close()
            app.close_worker.join(2)

    # Guards FIX(rematch-without-reason) T3BackEndServer#933.
    def test_restart_mid_match_still_asks_for_a_reason(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 2
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            app.caps.update(matchRestartEnabled=True, gameClientReady=True)
            match_id = 'a' * 32
            room = lobby.room
            room['players'][0]['team'] = 'blue'
            for phase in ('starting', 'ready'):
                with self.subTest(phase=phase):
                    room.update(phase=phase, match={'id': match_id, 'status': phase})
                    app.render(room)
                    with patch('desktop_launcher.ask_text', return_value=None) as ask, \
                            patch.object(app, 'call_action') as action:
                        app.restart_button.invoke()
                        ask.assert_called_once()
                        action.assert_not_called()
                    with patch('desktop_launcher.ask_text', return_value=' Lag '), \
                            patch.object(app, 'call_action') as action:
                        app.restart_button.invoke()
                        action.assert_called_once_with('restart', matchId=match_id, reason='Lag')
        finally:
            app.close()
            app.close_worker.join(2)

    def test_private_match_browser_displays_lock_and_rejoin(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 2
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            app.caps.update(privateLobbyAdmission=True, gameClientReady=True)
            app.render(None)
            self.assertEqual(app.lobby_lock.winfo_manager(), 'grid')
            app.lock_lobby.set(True)
            app.name.set('Player')
            with patch.object(app, 'run_async') as enter, patch.object(lobby, 'create') as create:
                app.create()
                enter.call_args.args[0]()
                create.assert_called_once_with('Player', locked=True)
            match_id = 'a'*32
            locked = {'id':match_id, 'label':'Katabatic', 'playerCount':2, 'playerCapacity':24,
                      'spectatorCount':0, 'spectatorCapacity':0, 'canSpectate':False,
                      'locked':True, 'rejoin':False, 'canJoin':False,
                      'joinReason':'Match in progress, lobby locked.', 'teamCounts':{'blue':1,'red':1}}
            app.render_live_matches([locked])
            app.live_list.selection_set(match_id)
            app.render_live_controls()
            self.assertEqual(app.live_join_button.cget('state'), 'disabled')
            self.assertEqual(app.live_join_reason.get(), 'Match in progress, lobby locked.')
            self.assertIn('Locked', app.live_list.item(match_id, 'values')[1])
            app.render_live_matches([dict(locked, roster=[
                {'name': 'Blue pilot', 'team': 'blue'}, {'name': 'Red pilot', 'team': 'red'},
            ])])
            self.assertIsNone(app.room)
            rows = app.live_roster_table.get_children()
            self.assertEqual(app.live_roster_table.item(rows[0], 'values'), ('Blue pilot', 'Red pilot'))
            app.render_live_matches([dict(locked, rejoin=True, canJoin=True, joinReason='')])
            self.assertEqual(app.live_join_button.cget('text'), 'Rejoin')
            self.assertEqual(app.live_join_button.cget('state'), 'normal')
            self.assertEqual(str(app.live_team.cget('state')), 'disabled')
            app.render_live_matches([dict(locked, locked=False, canJoin=True, joinReason='')])
            self.assertEqual(str(app.live_team.cget('state')), 'readonly')
            self.assertEqual(app.live_team['values'], ('Auto Balance', 'Phoenix (1)', 'Diamond Sword (1)'))
            blocked = dict(locked, locked=False, canJoin=True, joinReason='', teamBlocks={'red': 'Wait 10s'})
            app.render_live_matches([blocked])
            app.live_team.current(2)
            app.live_team.event_generate('<<ComboboxSelected>>')
            self.assertEqual(app.live_join_button.cget('state'), 'disabled')
            self.assertEqual(app.live_join_reason.get(), 'Wait 10s')
            self.assertEqual(str(app.live_team.cget('state')), 'readonly')
            app.live_team.current(1)
            app.live_team.event_generate('<<ComboboxSelected>>')
            self.assertEqual(app.live_join_button.cget('state'), 'normal')
            self.assertEqual(app.live_join_reason.get(), '')
            app.render_live_matches([dict(locked, locked=False, canJoin=True, joinReason='')])
            for choice, team in (('Auto Balance', 'auto'), ('Phoenix (1)', 'blue'), ('Diamond Sword (1)', 'red')):
                app.live_team.current(app.live_team['values'].index(choice))
                with patch.object(app, 'run_async') as enter, patch.object(lobby, 'join_match', create=True) as join:
                    app.join_live_selected()
                    enter.call_args.args[0]()
                    join.assert_called_once_with(match_id, 'Player', team=team)
        finally:
            app.close()
            app.close_worker.join(2)

    def test_setup_room_join_does_not_require_the_native_game_or_a_lobby_code(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 2
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            app.caps.update(setupLobbyDiscovery=True, gameClientReady=False)
            app.name.set('Player')
            lobby_id = 'd' * 32
            app.render_live_matches([{
                'id': lobby_id, 'label': 'Katabatic', 'playerCount': 1, 'playerCapacity': 24,
                'setup': True, 'canJoin': True, 'canSpectate': False, 'joinReason': '',
            }], ping=32)
            app.live_list.selection_set(lobby_id)
            app.render_live_controls()
            self.assertEqual(app.live_join_button.cget('text'), 'Join lobby')
            self.assertEqual(app.live_join_button.cget('state'), 'normal')
            self.assertEqual(str(app.live_team.cget('state')), 'disabled')
            self.assertEqual(app.spectate_button.cget('state'), 'disabled')
            self.assertEqual(app.live_list.item(lobby_id, 'values')[-1], 'In setup')
            with patch.object(app, 'run_async') as enter, patch.object(lobby, 'join_setup_lobby', create=True) as join:
                app.join_live_selected()
                enter.call_args.args[0]()
                join.assert_called_once_with(lobby_id, 'Player')
        finally:
            app.close()
            app.close_worker.join(2)

    def test_advanced_rules_lock_checkbox_uses_lobby_state_and_leader_permissions(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())

        def wait_idle():
            deadline = time.monotonic() + 2
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertFalse(app.busy)

        try:
            wait_idle()
            app.caps['privateLobbyAdmission'] = True
            lobby.room['locked'] = True
            app.render(lobby.room)
            self.assertFalse(app.room_lock_toggle.winfo_manager())
            app.caps[LOBBY_LOCK_RULES_ENABLED] = True
            app.render(lobby.room)
            app.mutators_button.invoke()
            self.assertIs(app.room_lock_toggle.winfo_toplevel(), app.mutators_window)
            self.assertEqual(app.room_lock_toggle.cget('state'), 'normal')
            self.assertTrue(app.room_locked.get())
            self.assertNotIn('Locked', app.room_heading.get())

            app.room_lock_toggle.invoke()
            self.assertEqual(app.start_button.cget('state'), 'disabled')
            wait_idle()
            self.assertIn(('rules', {'locked': False}), lobby.calls)
            self.assertFalse(app.room_locked.get())

            app.render(dict(lobby.room, playerId='two', locked=True))
            self.assertTrue(app.room_locked.get())
            self.assertEqual(app.room_lock_toggle.cget('state'), 'disabled')
            app.render(dict(lobby.room, phase='starting', locked=True))
            self.assertIn('Locked', app.room_heading.get())
            self.assertEqual(app.room_lock_toggle.cget('state'), 'disabled')
        finally:
            app.close()
            app.close_worker.join(2)

    def test_team_balance_limit_is_a_capability_gated_leader_preset(self):
        from desktop_launcher import lobby_rule_snapshot
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())

        def wait_idle():
            deadline = time.monotonic() + 2
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertFalse(app.busy)

        try:
            wait_idle()
            lobby.room['teamBalanceLimit'] = 1
            app.render(lobby.room)
            self.assertFalse(app.balance_row.winfo_manager())
            self.assertNotIn('teamBalanceLimit', lobby_rule_snapshot(lobby.room, app.caps))
            app.caps['teamBalanceLimitEnabled'] = True
            app.render(lobby.room)
            self.assertEqual(str(app.balance_limit.cget('state')), 'readonly')
            app.balance_limit.current(1)
            app.balance_limit.event_generate('<<ComboboxSelected>>')
            wait_idle()
            self.assertIn(('rules', {'teamBalanceLimit': 2}), lobby.calls)
            self.assertEqual(lobby_rule_snapshot(lobby.room, app.caps)['teamBalanceLimit'], 2)
            self.assertEqual(lobby_rule_snapshot(lobby.room, app.caps, defaults=True)['teamBalanceLimit'], 1)
            self.assertEqual(app.bot_units.cget('text'), 'Total bots')
            app.caps.update(lobbyBotFill=True, matchRulesEnabled=True)
            from community_transport import DEFAULT_LOBBY_RULES
            filled = dict(lobby.room, locked=False, rules=dict(DEFAULT_LOBBY_RULES, botCount=5))
            app.render(filled)
            self.assertEqual(app.bot_units.cget('text'), 'Fill to (per team)')
            self.assertEqual(app.bot_count.get(), '5')
            self.assertFalse(app.balance_row.winfo_manager())
            self.assertEqual(lobby_rule_snapshot(filled, app.caps)['rules']['botCount'], 5)
            app.render(dict(filled, locked=True))
            self.assertTrue(app.balance_row.winfo_manager())
            for room in (dict(lobby.room, playerId='two'), dict(lobby.room, phase='starting')):
                app.render(room)
                self.assertEqual(str(app.balance_limit.cget('state')), 'disabled')
        finally:
            app.close()
            app.close_worker.join(2)

    def test_wait_for_all_players_requires_capability_and_setup_leader(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())

        def wait_idle():
            deadline = time.monotonic() + 2
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertFalse(app.busy)

        try:
            wait_idle()
            app.render(lobby.room)
            self.assertFalse(app.wait_for_all_toggle.winfo_manager())
            app.caps.update(matchRulesEnabled=True, waitForAllPlayersEnabled=True)
            lobby.room['waitForAllPlayers'] = False
            app.render(lobby.room)
            self.assertEqual(app.wait_for_all_toggle.cget('state'), 'normal')
            self.assertFalse(app.wait_for_all_players.get())
            app.wait_for_all_toggle.invoke()
            wait_idle()
            self.assertIn(('rules', {'waitForAllPlayers': True}), lobby.calls)
            self.assertTrue(app.wait_for_all_players.get())
            for room in (dict(lobby.room, playerId='two'), dict(lobby.room, phase='starting')):
                app.render(dict(room, waitForAllPlayers=True))
                self.assertTrue(app.wait_for_all_players.get())
                self.assertEqual(app.wait_for_all_toggle.cget('state'), 'disabled')
        finally:
            app.close()
            app.close_worker.join(2)

    def test_fullscreen_settings_import_map_zip_updates_map_status(self):
        root = tk.Tk()
        root.withdraw()
        root._phoenix_embedded = True
        sync = Mock(session_enabled=True, cancelled=Event(), cleanup_requested=Event(), status='', progress=None)
        app = Desktop(root, FakeLobby(), lambda _: FakeGame(), map_sync=sync)
        try:
            app.show_settings()
            panel = app.settings_window._phoenix_game_settings
            button = next(widget for widget in panel.winfo_children()
                          if isinstance(widget, tk.Button) and
                          widget.cget('text') == 'Install maps and sound packs from ZIP')
            with (patch('desktop_launcher.filedialog.askopenfilename', return_value='Download.zip'),
                  patch.object(app, 'fetch_map_rows') as fetch,
                  patch.object(app, 'refresh_map_states') as refresh):
                button.invoke()
                self.assertEqual(button.cget('state'), 'disabled')
                work, complete = fetch.call_args.args
                sync.import_map_archive.return_value = {'installed': ['CommunityArena'], 'skipped': [], 'rejected': [],
                                                        'preloaded': ['Air Arena 2026.12.11.002'],
                                                        'restored': ['Confusco']}
                complete(work(), None)
                sync.import_map_archive.assert_called_once_with('Download.zip', app.map_import)
                refresh.assert_called_once_with()
                self.assertIsNone(app.map_state_version)
                self.assertEqual(button.cget('state'), 'normal')
                self.assertTrue(any(
                    'Installed (1)' in root.getvar(widget.cget('textvariable'))
                    and 'Restored cached map files (1) — Confusco' in root.getvar(widget.cget('textvariable'))
                    and 'Cached until the server updates (1) — Air Arena' in root.getvar(widget.cget('textvariable'))
                    for widget in panel.winfo_children()
                    if isinstance(widget, tk.Label) and widget.cget('textvariable')))
        finally:
            app.close()
            app.close_worker.join(2)

    def test_map_zip_import_shows_map_step_bar_and_cancel_and_marks_maps(self):
        """Guard for map-import-progress (T3FrontEndClient#1106): the import's line, bar, Cancel and Maps page."""
        root = tk.Tk()
        root.withdraw()
        root._phoenix_embedded = True
        sync = Mock(session_enabled=True, cancelled=Event(), cleanup_requested=Event(), status='', progress=None)
        app = Desktop(root, FakeLobby(), lambda _: FakeGame(), map_sync=sync)
        try:
            outpost = {'id': 'Outpost', 'label': 'Outpost', 'state': 'Not downloaded', 'removable': False}
            app.map_rows = {'Outpost': outpost}
            app.show_settings()
            panel = app.settings_window._phoenix_game_settings
            button = next(widget for widget in panel.winfo_children()
                          if isinstance(widget, tk.Button) and
                          widget.cget('text') == 'Install maps and sound packs from ZIP')
            with (patch('desktop_launcher.filedialog.askopenfilename', return_value='Download.zip'),
                  patch.object(app, 'fetch_map_rows') as fetch,
                  patch.object(app, 'refresh_map_states'),
                  patch.object(app, 'update_map_local_status') as marked,
                  patch.object(app, 'render_map_rows') as rendered):
                button.invoke()
                _, complete = fetch.call_args.args  # the import's; poll() below also asks for the Maps catalog
                progress = app.map_import
                progress.plan(['Outpost', 'Other'], {'Outpost': 100, 'Other': 100})
                progress.begin_map('Outpost', 'Outpost')
                sync.progress = (1, 4)
                root.update()
                app.poll()
                marked.assert_called_with('Outpost')
                self.assertEqual(app.map_local_status(outpost), 'Importing…')
                self.assertEqual(app.map_status.get(), 'Outpost, map 1 of 2: checking files (1 of 4)')
                self.assertEqual(app.visible_map_progress, (125, 1000))
                box = next(widget for widget in panel.winfo_children()
                           if isinstance(widget, tk.Frame) and any(isinstance(child, ttk.Progressbar)
                                                                   for child in widget.winfo_children()))
                self.assertTrue(box.winfo_manager())
                cancel = next(child for child in box.winfo_children()
                              if isinstance(child, tk.Button) and child.cget('text') == 'Cancel import')
                progress.end_map(installed=True)
                sync.progress = None
                app.poll()
                self.assertEqual(rendered.call_args.args[0],
                                 [dict(outpost, state='Downloaded', removable=True)])
                self.assertEqual(app.map_local_status(outpost), 'Not downloaded')
                cancel.invoke()
                self.assertTrue(progress.cancel.is_set())
                self.assertEqual(cancel.cget('state'), 'disabled')
                complete({'installed': ['Outpost'], 'skipped': [], 'rejected': ['Other: cancelled'],
                          'cancelled': ['1 of 2 maps']}, None)
                self.assertFalse(box.winfo_manager())
                self.assertEqual(button.cget('state'), 'normal')
                self.assertIn('Import cancelled: 1 of 2 maps not imported.', app.map_import_summary)
                self.assertIn('  Other: cancelled', app.map_import_summary)
        finally:
            app.close()
            app.close_worker.join(2)

    def test_flag_marker_size_is_saved_per_profile(self):
        from player_profile import load_flag_marker_percent

        root = tk.Tk()
        root.withdraw()
        app = Desktop(root, FakeLobby(), lambda _: FakeGame())
        try:
            with TemporaryDirectory() as directory:
                first = Path(directory) / 'first'
                second = Path(directory) / 'second'
                with patch('player_profile.user_profile_root', return_value=first):
                    app.show_settings()
                    panel = app.settings_window
                    slider = next(widget for widget in panel.winfo_children() if isinstance(widget, tk.Scale))
                    self.assertEqual((slider.get(), float(slider.cget('to'))), (100, 100))
                    # The slider holds the real percent (#491): any whole number, snapping near a notch.
                    for moved, percent in ((25, 25), (37, 37), (48, 50), (61, 61), (73, 75)):
                        slider.set(moved)
                        root.update()
                        root.update()  # the snap writes the notch back, and the slider redraws
                        self.assertEqual(slider.get(), percent)
                        self.assertEqual(load_flag_marker_percent(), percent)
                        self.assertEqual(json.loads((first / 'flag-marker-size.json').read_text()),
                                         {'sizePercent': percent})
                        shown = [panel.getvar(str(widget.cget('textvariable'))) for widget in panel.winfo_children()
                                 if isinstance(widget, tk.Label) and str(widget.cget('textvariable'))]
                        self.assertIn(f'In-world flag marker size · {percent}%', shown)
                    panel.destroy()
                    app.show_settings()
                    reopened = next(widget for widget in app.settings_window.winfo_children()
                                    if isinstance(widget, tk.Scale))
                    self.assertEqual(reopened.get(), 75)
                with patch('player_profile.user_profile_root', return_value=second):
                    self.assertEqual(load_flag_marker_percent(), 100)
        finally:
            app.close()
            app.close_worker.join(2)

    @unittest.skipUnless(sys.platform == 'win32', 'Retail profile import is a Windows Starter control.')
    def test_settings_import_button_uses_saved_profile_only_after_game_exits(self):
        root = tk.Tk()
        root.withdraw()
        app = Desktop(root, FakeLobby(), lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 2
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            settings = next(widget for widget in app.sidebar.winfo_children()
                            if isinstance(widget, tk.Button) and widget.cget('text') == 'Settings')
            with patch('player_profile.import_retail_settings', return_value=('Input.ini',)) as importer:
                settings.invoke()
                panel = app.settings_window
                button = next(widget for widget in panel.winfo_children() if isinstance(widget, tk.Button))
                status = next(widget for widget in panel.winfo_children()
                              if isinstance(widget, tk.Label) and widget.cget('textvariable'))
                self.assertEqual(button.cget('text'), 'Import settings from retail')
                app.game_status = 'playing'
                button.invoke()
                importer.assert_not_called()
                self.assertIn('Close TRIBES 3', status.cget('text'))
                app.game_status = 'finished'
                button.invoke()
                importer.assert_called_once()
                self.assertIn('Retail settings imported.', status.cget('text'))
        finally:
            app.close()
            app.close_worker.join(2)

    def test_projectile_sliders_save_each_weapon_and_restore_game_defaults(self):
        from tkinter import ttk
        from player_profile import load_projectile_settings, update_projectile_settings

        root = tk.Tk()
        root.attributes('-alpha', 0)
        cleanup_tk_root(self, root)
        app = object.__new__(Desktop)
        with TemporaryDirectory() as directory, patch('player_profile.user_profile_root',
                                                       return_value=Path(directory)):
            update_projectile_settings('assaultrifle', [37, 84])
            update_projectile_settings('boltlauncher', [12, 98])
            app.show_projectile_settings(root)
            root.update()
            window, = root.winfo_children()
            children = window.winfo_children()
            select = next(widget for widget in children if isinstance(widget, ttk.Combobox))
            defaults = next(widget for widget in children if isinstance(widget, tk.Checkbutton))
            save = next(widget for widget in children if isinstance(widget, tk.Button))
            forward, lateral = (widget for widget in children if isinstance(widget, tk.Scale))
            readouts = [label for header in children if isinstance(header, tk.Frame)
                        for label in header.winfo_children() if label.cget('textvariable')]
            status = next(widget for widget in children if isinstance(widget, tk.Label)
                          and widget.cget('textvariable') and widget.cget('wraplength'))

            def status_text():
                root.update()
                return status.cget('text')

            self.assertEqual(select.get(), 'Assault Rifle')
            self.assertEqual((forward.get(), lateral.get()), (37, 84))
            for slider in (forward, lateral):
                self.assertEqual((slider.cget('from'), slider.cget('to'), slider.cget('resolution')),
                                 (0.0, 100.0, 1.0))

            self.assertEqual(status_text(), '')
            forward.set(0)
            lateral.set(100)
            self.assertEqual([label.cget('text') for label in readouts], ['0%', '100%'])
            self.assertEqual(status_text(), UNSAVED_PROJECTILE_STATUS)
            self.assertEqual(load_projectile_settings()['assaultrifle'], [37, 84])
            save.invoke()
            self.assertEqual(status_text(), 'Saved Assault Rifle.')
            lateral.set(99)
            self.assertEqual(status_text(), UNSAVED_PROJECTILE_STATUS)
            lateral.set(100)
            self.assertEqual(status_text(), '')

            select.set('Bolt Launcher')
            select.event_generate('<<ComboboxSelected>>')
            self.assertEqual((forward.get(), lateral.get()), (12, 98))
            defaults.invoke()
            self.assertEqual([slider.cget('state') for slider in (forward, lateral)],
                             ['disabled', 'disabled'])
            # Parked sliders must never read as a saved 0% (#541).
            self.assertEqual([label.cget('text') for label in readouts],
                             [GAME_DEFAULT_READOUT, GAME_DEFAULT_READOUT])
            self.assertEqual(status_text(), UNSAVED_PROJECTILE_STATUS)
            save.invoke()
            self.assertEqual(load_projectile_settings(), {'assaultrifle': [0, 100]})

            # A weapon that was never saved shows the game default, not 0%, until it is saved.
            select.set('Bolt Launcher')
            select.event_generate('<<ComboboxSelected>>')
            self.assertEqual([label.cget('text') for label in readouts],
                             [GAME_DEFAULT_READOUT, GAME_DEFAULT_READOUT])
            self.assertEqual(status_text(), '')
            defaults.invoke()
            self.assertEqual([label.cget('text') for label in readouts], ['0%', '0%'])
            self.assertEqual(status_text(), UNSAVED_PROJECTILE_STATUS)
            save.invoke()
            self.assertEqual(load_projectile_settings()['boltlauncher'], [0, 0])
            self.assertEqual(status_text(), 'Saved Bolt Launcher.')

    def test_match_rules_controls_respect_map_and_leader(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 2
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertFalse(app.busy)
            self.assertEqual(app.mutators_window.state(), 'withdrawn')
            app.caps['matchRulesEnabled'] = True
            app.caps['mapFileSync'] = 2  # a store map (DMW_Example_T2) lists only from a host that syncs map files
            lobby.room.update(map='Katabatic', blueSide='A',
                              availableMaps=options(('Katabatic', 'DMW_Example_T2'), {**BY_ID, 'DMW_Example_T2': MapDefinition(
                                  'DMW_Example_T2', 'Example (T2)', 'DMW_Example_T2', 'Arena_DMW_Example_T2_P')}), rules={
                'flagIndicators':True, 'botCount':4, 'retailCapturePoint':False,
            })
            app.render(lobby.room)
            self.assertEqual(app.mutators_window.state(), 'withdrawn')
            app.mutators_button.invoke()
            self.assertIs(app.flag_toggle.winfo_toplevel(), app.mutators_window)
            self.assertFalse(app.fall_toggle.winfo_manager())
            self.assertFalse(app.limits_row.winfo_manager())
            self.assertFalse(app.weather_row.winfo_manager())
            lobby.room.update(weatherDefault=False, weather=None)
            app.render(lobby.room)
            self.assertEqual(app.weather_choice.get(), 'Map default (Off)')
            self.assertEqual(str(app.weather_choice.cget('state')), 'readonly')
            for index, override in enumerate((None, True, False)):
                app.weather_choice.current(index)
                with patch.object(app, 'call_action') as call:
                    app.change_weather()
                    call.assert_called_once_with('rules', weather=override)
            app.caps['matchLimitsEnabled'] = True
            app.render(lobby.room)
            self.assertEqual(app.limits_row.winfo_manager(), 'grid')
            self.assertEqual(app.score_limit.get(), 'Map default')
            self.assertEqual(str(app.score_limit.cget('state')), 'readonly')
            app.score_limit.set('Unlimited')
            app.match_minutes.set('21')
            limits = {'scoreLimit': 0, 'matchMinutes': 21}
            with patch.object(app, 'call_action') as call:
                app.change_match_limits()
                call.assert_called_once_with('rules', matchLimits=limits)
            lobby.room['matchLimits'] = limits
            app.render_live_matches([{'id': '1'*32, 'label': 'Katabatic', 'playerCount': 1,
                                      'playerCapacity': 24, 'spectatorCount': 0,
                                      'spectatorCapacity': 25, 'matchLimits': limits}])
            self.assertEqual(app.live_list.item('1'*32, 'values')[-1], 'Unlimited / 21 min')
            app.caps['fallDamageEnabled'] = True
            lobby.room['rules']['fallDamage'] = True
            app.render(lobby.room)
            self.assertEqual(app.fall_toggle.winfo_manager(), 'grid')
            self.assertEqual(app.fall_toggle.cget('state'), 'normal')
            self.assertTrue(app.fall_damage.get())
            calls = []
            original_action = app.call_action
            app.call_action = lambda op, **changes: calls.append((op, changes))
            app.fall_toggle.invoke()
            self.assertEqual(calls, [('rules', {'fallDamage': False})])
            app.call_action = original_action
            self.assertTrue(app.flag_indicators.get())
            self.assertEqual(app.bot_count.get(), '4')
            self.assertEqual(str(app.bot_spinner.cget('state')), 'readonly')
            self.assertEqual(app.capture_toggle.cget('state'), 'normal')
            self.assertEqual((app.capture_toggle.cget('text'), app.capture_toggle.winfo_manager()), ('Outposts', 'grid'))
            # A mode this Starter doesn't know: the room's own fields decide what shows.
            for told, shown in (({'boundaryDefault': None, 'outposts': 'on'}, ('grid', 'grid')), ({}, ('', ''))):
                app.render({**lobby.room, 'matchMode': 'future_mode', **told})
                self.assertEqual((app.flag_toggle.winfo_manager(), app.capture_toggle.winfo_manager()), shown)
            app.render(lobby.room)
            self.assertFalse(app.retail_capture_point.get())
            self.assertEqual(str(app.side_combo.cget('state')), 'readonly')
            app.blue_side.set('Side B')
            with patch.object(app, 'call_action') as call:
                app.choose_side()
                call.assert_called_once_with('rules', blueSide='B')
            # In-lobby mode switch: only on hosts that accept the 'mode' action and offer another mode.
            from community_transport import MATCH_MODE_LABELS as MODE_LABELS
            app.caps['lobbyModes'] = {'ctf': ['Katabatic', 'DMW_Example_T2'], 'tdm': ['Katabatic']}
            app.render(lobby.room)
            self.assertFalse(app.room_mode_row.winfo_manager())
            app.caps['roomModeChange'] = 1
            app.render(lobby.room)
            self.assertEqual(app.room_mode_row.winfo_manager(), 'grid')
            self.assertEqual(app.room_mode.get(), MODE_LABELS['ctf'])
            self.assertEqual(str(app.room_mode_combo.cget('state')), 'readonly')
            self.assertEqual(tuple(app.room_mode_combo.cget('values')), (MODE_LABELS['ctf'], MODE_LABELS['tdm']))
            with patch.object(app, 'call_action') as call:
                app.choose_room_mode()
                call.assert_not_called()
                app.room_mode.set(MODE_LABELS['tdm'])
                app.choose_room_mode()
                call.assert_called_once_with('mode', matchMode='tdm')
            del app.caps['lobbyModes'], app.caps['roomModeChange']
            app.render(lobby.room)
            self.assertFalse(app.room_mode_row.winfo_manager())
            lobby.room['map'] = 'DMW_Example_T2'
            lobby.room['blueSide'] = 'B'
            app.render(lobby.room)
            self.assertFalse(app.capture_toggle.winfo_manager())  # no outpost on this map
            self.assertEqual(app.blue_side.get(), 'Side B')
            lobby.room['playerId'] = 'two'
            app.render(lobby.room)
            self.assertEqual(app.flag_toggle.cget('state'), 'disabled')
            self.assertEqual(app.fall_toggle.cget('state'), 'disabled')
            self.assertEqual(app.bot_toggle.cget('state'), 'disabled')
            self.assertEqual(str(app.side_combo.cget('state')), 'disabled')
            self.assertEqual(str(app.score_limit.cget('state')), 'disabled')
            self.assertEqual(str(app.weather_choice.cget('state')), 'disabled')
            self.assertEqual(app.score_limit.get(), 'Unlimited')
            self.assertEqual(app.match_minutes.get(), '21')
        finally:
            app.close()
            app.close_worker.join(2)

    def test_weather_rule_set_round_trips_and_blocks_malformed_files(self):
        root = tk.Tk()
        root.withdraw()
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())
        lobby.room.update(weatherDefault=True, weather=False)
        try:
            deadline = time.monotonic() + 2
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.01)
            self.assertFalse(app.busy)
            app.render(lobby.room)
            with TemporaryDirectory() as folder:
                path = Path(folder) / 'Clear practice.json'
                with patch('desktop_launcher.filedialog.asksaveasfilename', return_value=str(path)):
                    app.save_rule_preset()
                self.assertEqual(json.loads(path.read_bytes()), {'version': 1, 'weather': False})
                with patch('desktop_launcher.filedialog.askopenfilename', return_value=str(path)), \
                        patch.object(app, 'call_action') as call:
                    app.load_rule_preset()
                    call.assert_called_once_with('rules', preset={'version': 1, 'weather': False})
                    call.reset_mock()
                    path.write_bytes(b'{"version":1,"weather":false,"weather":true}')
                    app.load_rule_preset()
                    call.assert_not_called()
                    self.assertIn('duplicate settings', app.status.get())
                    path.write_bytes(b'x' * 16385)
                    app.load_rule_preset()
                    call.assert_not_called()
                    self.assertIn('too large', app.status.get())
        finally:
            app.close()
            app.close_worker.join(2)

    def wait_for_mutator_response(self, app, predicate):
        deadline = time.monotonic() + 15
        while app.controls_busy or not predicate():
            if time.monotonic() >= deadline:
                self.fail(f'Mutator response timed out with controls_busy={app.controls_busy}. '
                          f'Status={app.status.get()!r}, feedback={app.mutator_feedback.get()!r}, '
                          f'recent calls={app.lobby.calls[-5:]!r}')
            app.root.update()
            time.sleep(.01)

    def test_mutator_wait_handles_a_slow_response(self):
        app = SimpleNamespace(controls_busy=True, root=Mock())
        elapsed = 0

        def update():
            nonlocal elapsed
            elapsed += 1
            if elapsed == 6:
                app.controls_busy = False

        app.root.update.side_effect = update
        clock = SimpleNamespace(monotonic=lambda: elapsed, sleep=lambda _: None)
        with patch(f'{__name__}.time', clock):
            self.wait_for_mutator_response(app, lambda: elapsed >= 7)
        self.assertEqual(elapsed, 7)

    def test_mutator_wait_times_out_if_either_condition_is_missing(self):
        for busy in (True, False):
            with self.subTest(controls_busy=busy):
                elapsed = 0

                def update():
                    nonlocal elapsed
                    elapsed += 1
                    self.assertLessEqual(elapsed, 20, 'wait escaped its deadline')

                app = SimpleNamespace(controls_busy=busy, root=Mock(update=update),
                                      status=Mock(), mutator_feedback=Mock(),
                                      lobby=SimpleNamespace(calls=['load']))
                app.status.get.return_value = 'Waiting for lobby'
                app.mutator_feedback.get.return_value = 'Loading settings'
                clock = SimpleNamespace(monotonic=lambda: elapsed, sleep=lambda _: None)
                with patch(f'{__name__}.time', clock), self.assertRaisesRegex(
                    AssertionError, f'controls_busy={busy}.*Waiting for lobby.*Loading settings.*load'
                ):
                    self.wait_for_mutator_response(app, lambda: busy)

    def new_mutator_starter(self, lobby):
        root = tk.Tk()
        root.withdraw()
        root._phoenix_embedded = True
        app = Desktop(root, lobby, lambda _: FakeGame())
        def close():
            if not app.closing:
                app.close()
                app.close_worker.join(2)
        self.addCleanup(close)
        self.wait_for_mutator_response(app, lambda: app.capabilities_loaded)
        app.name.set('One')
        return app

    def test_public_ballot_wraps_long_selected_labels_with_vote_counts(self):
        direct_src = Path(__file__).resolve().parent / 'experimental/direct-hosting/src'
        with patch.object(sys, 'path', [str(direct_src), *sys.path]):
            from direct_client import PublicCTFPanel
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        panel = PublicCTFPanel.__new__(PublicCTFPanel)
        panel.desktop = SimpleNamespace(embedded=None)
        panel.tk, panel.root, panel.center_ballot = tk, root, Mock()
        panel.ballot = panel.ballot_key = None
        long_label = 'Death Birds Fly (Team Deathmatch) ' * 3
        panel.refresh_ballot(dict(phase='voting', team='blue', round=2, seconds=20, selected='long',
                                  options=[dict(id='short', label='Drydock', votes=1),
                                           dict(id='long', label=long_label.strip(), votes=23)]), True)
        root.update_idletasks()
        short, long = (panel.ballot_buttons[choice] for choice in ('short', 'long'))
        self.assertTrue(long.cget('text').endswith('(23)'))
        self.assertEqual(long.cget('justify'), 'center')
        self.assertGreater(long.winfo_reqheight(), short.winfo_reqheight())
        self.assertLess(panel.ballot.winfo_reqwidth(), root.winfo_screenwidth())

    def test_fullscreen_public_ballot_follows_game_focus(self):
        direct_src = Path(__file__).resolve().parent / 'experimental/direct-hosting/src'
        with patch.object(sys, 'path', [str(direct_src), *sys.path]):
            from direct_client import PublicCTFPanel
        from phoenix_menu_panels import PanelWindow

        panels = PanelWindow.__new__(PanelWindow)
        panels.hwnd, panels.parent, panels.retail_session, panels.user = 7, 42, Mock(), Mock()
        panels.user.GetAncestor.side_effect = lambda hwnd, _: hwnd
        panels.user.GetWindowThreadProcessId.side_effect = lambda hwnd, _: 5 if hwnd in (7, 8) else 6
        panel = PublicCTFPanel.__new__(PublicCTFPanel)
        panel.desktop = SimpleNamespace(embedded=panels)
        panel.tk, panel.root, panel.center_ballot = Mock(), Mock(), Mock()
        panel.tk.Toplevel.return_value.winfo_screenwidth.return_value = 1280
        panel.ballot = panel.ballot_key = None
        state = dict(phase='voting', team='blue', round=2, seconds=20, selected=None,
                     options=[dict(id='map', label='Map', votes=1)])

        def vote(foreground):
            panels.user.GetForegroundWindow.return_value = foreground
            panel.refresh_ballot(state, True)

        vote(99)  # first voting update while tabbed out
        panel.tk.Toplevel.assert_not_called()
        vote(42)  # game
        first = panel.ballot
        first.state.return_value = 'normal'
        vote(8)  # ballot has keyboard focus on the Starter's Tk thread
        panel.center_ballot.assert_called_once_with(first)
        first.destroy.assert_not_called()
        vote(99)
        first.destroy.assert_called_once()
        self.assertIsNone(panel.ballot)
        state['seconds'] = 12
        vote(7)  # back at the Starter between rounds
        self.assertEqual(panel.center_ballot.call_count, 2)
        panel.ballot_message.set.assert_called_with('12 seconds left')
        panel.ballot.state.return_value = 'withdrawn'  # player dismissed it
        vote(99)
        vote(42)
        self.assertEqual(panel.center_ballot.call_count, 2)
        panel.refresh_ballot(state, False)
        self.assertIsNone(panel.ballot)
        panels.retail_session = None  # unrelated launch workflows retain their vote behavior
        vote(99)
        self.assertEqual(panel.center_ballot.call_count, 3)

    def test_fullscreen_play_now_reuses_public_admission_and_team_limits(self):
        sys.path.insert(0, str(Path(__file__).parent/'experimental/direct-hosting/src'))
        self.addCleanup(sys.path.pop, 0)
        from direct_client import PublicCTFPanel
        lobby = MutatorLobby()
        lobby.public_only = False
        app = self.new_mutator_starter(lobby)
        app.show_panel = Mock()
        panel = PublicCTFPanel(tk, app, lobby)
        self.assertIs(panel.play_now.master.master.master, app.server_toolbar)
        self.assertFalse(any(child.cget('text') == 'Public CTF' for child in app.sidebar.winfo_children()
                             if isinstance(child, tk.Button)))
        panel.submit = Mock()
        panel.render_teams({'joinChoices': {'auto': 'Full'}}, True)
        panel.play_now.invoke()
        panel.submit.assert_not_called()
        panel.render_teams({'joinChoices': {'auto': None}, 'rejoin': True}, True)
        self.assertEqual(panel.play_now['text'], 'REJOIN')
        app.game = Mock()
        panel.play_now.invoke()
        app.show_panel.assert_called_once_with('public')
        self.assertEqual(panel.submit.call_args.args[0], 'start')
        panel.submit.call_args.args[1]()
        app.game.start_public.assert_called_once_with('One', team='auto')
        panel.pending.add('start')
        panel.play_now.invoke()
        self.assertEqual(panel.submit.call_count, 1)
        app.game = None

    def test_fullscreen_tribes_audio_preserves_unavailable_and_rejects_stale_reply(self):
        app = self.new_mutator_starter(MutatorLobby())
        with TemporaryDirectory() as temp:
            base = Path(temp)
            exchange = base/'exchange'
            exchange.mkdir()
            app.embedded = SimpleNamespace(request=base/'panel-page.txt')
            with patch('release_installs.starter_profile', return_value=base):
                app.show_settings()
            window = app.settings_window
            buttons = {b['text']: b for row in window.winfo_children() for b in row.winfo_children()
                       if isinstance(b, tk.Button)}
            buttons['Tribes Audio'].invoke()
            audio = window._phoenix_tribes_audio
            self.assertTrue(audio.winfo_manager())
            command, reply = exchange/'audio-request.txt', exchange/'audio-reply.txt'
            self.assertEqual(command.read_text(), audio.pending + '|read')
            before = '037000023xxxxxxxxxxxx1000'
            reply.write_text(audio.pending + '|' + before)
            self.wait_for_mutator_response(app, lambda: audio.pending is None)
            self.assertEqual([field.get() for field in audio.fields[:3]], ['37%', '0%', '23%'])
            self.assertTrue(audio.fields[3].instate(['disabled']))
            self.assertEqual(audio.fields[7].get(), '100%')
            apply = next(b for row in audio.winfo_children() for b in row.winfo_children()
                         if isinstance(b, tk.Button) and b['text'] == 'Apply audio')
            audio.fields[0].set('101')
            apply.invoke()
            self.assertIsNone(audio.pending)
            audio.fields[0].set('45%')
            audio.fields[8].current(1)
            apply.invoke()
            after = '045000023xxxxxxxxxxxx1001'
            self.assertEqual(command.read_text(), audio.pending + '|' + before + after)
            reply.write_text(audio.pending + '|' + before)
            self.wait_for_mutator_response(app, lambda: audio.pending is None)
            self.assertEqual(apply['state'], 'disabled')
            self.assertIn('Reload', audio.status.get())
            buttons['Phoenix Settings'].invoke()
            self.assertFalse(audio.winfo_manager())

    def test_tribes_settings_categories_validate_steps_and_load_saved_choices(self):
        app = self.new_mutator_starter(MutatorLobby())
        with TemporaryDirectory() as temp, patch('player_profile.user_profile_root', return_value=Path(temp)):
            base = Path(temp)
            exchange = base/'exchange'
            exchange.mkdir()
            app.embedded = SimpleNamespace(request=base/'panel-page.txt')
            with patch('release_installs.starter_profile', return_value=base):
                app.show_settings()
            window = app.settings_window
            buttons = {b['text']: b for row in window.winfo_children() for b in row.winfo_children()
                       if isinstance(b, tk.Button)}
            buttons['Tribes Settings'].invoke()
            graphics = window._phoenix_tribes_settings
            (exchange/'graphics-reply.txt').write_text(graphics.pending + '|321123')
            self.wait_for_mutator_response(app, lambda: graphics.pending is None)
            for label, section, before, index, value, expected in (
                    ('Interface', 'hud', 'xxx'*3 + '006' + 'xxx'*10 + '000050', 3, 'Red', '001'),
                    ('Camera', 'camera', '120xxxxxxxxx022xxx001', 4, '2.4', '024'),
                    ('Controls', 'controls', 'xxx000091' + 'xxx'*5 + '000001000', 2, '50.5', '101')):
                buttons[label].invoke()
                page = window._phoenix_tribes_sections[section]
                self.assertTrue(page.winfo_manager())
                self.assertFalse(graphics.winfo_manager())
                command = exchange/f'{section}-request.txt'
                reply = exchange/f'{section}-reply.txt'
                self.assertEqual(command.read_text(), page.pending + '|read')
                reply.write_text(page.pending + '|' + before)
                self.wait_for_mutator_response(app, lambda: page.pending is None)
                apply = next(b for row in page.winfo_children() for b in row.winfo_children()
                             if isinstance(b, tk.Button) and b['text'] == 'Apply ' + section)
                if section == 'hud':
                    import player_profile
                    picker = page.minimap_center
                    self.assertEqual(picker.get(), 'Center on player')
                    self.assertEqual(picker.master.grid_info()['row'], page.fields[0].master.grid_info()['row'])
                    picker.current(1)
                    picker.event_generate('<<ComboboxSelected>>')
                    self.assertEqual(picker.get(), 'Center on center of playfield')
                    self.assertEqual(player_profile.load_minimap_center(), 'playfield')
                    self.assertIsNone(page.pending)
                    with patch('player_profile.save_minimap_center', side_effect=OSError):
                        picker.current(0)
                        picker.event_generate('<<ComboboxSelected>>')
                        self.assertEqual(picker.current(), 1)
                    picker.current(0)
                    picker.event_generate('<<ComboboxSelected>>')
                    self.assertEqual(player_profile.load_minimap_center(), 'player')
                    self.assertEqual(page.fields[index].get(), 'Purple')
                else:
                    page.fields[index].set('2.35')
                    apply.invoke()
                    self.assertIsNone(page.pending)
                    self.assertIn('steps', page.status.get())
                page.fields[index].set(value)
                after = before[:index*3] + expected + before[index*3+3:]
                if section == 'hud':
                    self.assertEqual([x.get() for x in page.fields[-2:]], ['Off', '50%'])
                    page.fields[-2].set('On')
                    page.fields[-1].set('0%')
                    after = after[:-6] + '001000'
                if section == 'camera':
                    self.assertEqual(page.fields[-1].get(), 'On')
                    page.fields[-1].set('Off')
                    after = after[:-3] + '000'
                if section == 'controls':
                    self.assertEqual([x.get() for x in page.fields[-3:]], ['Off', 'On', 'Off'])
                    for field, choice in zip(page.fields[-3:], ('On', 'Off', 'On')):
                        field.set(choice)
                    after = after[:-9] + '001000001'
                apply.invoke()
                self.assertEqual(command.read_text(), page.pending + '|' + before + after)
                reply.write_text(page.pending + '|' + after)
                self.wait_for_mutator_response(app, lambda: page.pending is None)
                self.assertEqual(page.fields[index].get(), value)
            # The controls page is selected last. Its shortcut opens a game profile,
            # never the standalone Starter's separate per-weapon JSON dialog.
            shortcut = next(b for b in page.winfo_children()
                            if isinstance(b, tk.Button) and b['text'] == 'Projectile inheritance')
            shortcut.invoke()
            axes = window._phoenix_tribes_sections['inheritance']
            self.assertTrue(axes.winfo_manager())
            self.assertFalse(page.winfo_manager())
            before = '050000' + 'xxx'*10
            reply = exchange/'inheritance-reply.txt'
            reply.write_text(axes.pending + '|' + before)
            self.wait_for_mutator_response(app, lambda: axes.pending is None)
            self.assertEqual([f.get() for f in axes.fields[:3]], ['50%', '0%', 'Unavailable'])
            axes.fields[1].set('30%')
            next(b for row in axes.winfo_children() for b in row.winfo_children()
                 if isinstance(b, tk.Button) and b['text'] == 'Apply inheritance').invoke()
            after = '050030' + 'xxx'*10
            self.assertEqual((exchange/'inheritance-request.txt').read_text(), axes.pending + '|' + before + after)
            reply.write_text(axes.pending + '|' + after)
            self.wait_for_mutator_response(app, lambda: axes.pending is None)
            buttons['Tribes Audio'].invoke()
            buttons['Voice chat'].invoke()
            self.assertFalse(window._phoenix_tribes_audio.winfo_manager())
            request = exchange/'voice-request.txt'
            nonce, operation = request.read_text().split('|')
            self.assertEqual(operation, 'read')
            (exchange/'voice-reply.txt').write_text(nonce + '|000001')
            voice = next(p for p in window.winfo_children() if p.winfo_manager() and hasattr(p, 'fields'))
            self.wait_for_mutator_response(app, lambda: voice.pending is None)
            self.assertEqual([field.get() for field in voice.fields], ['Off', 'On'])
            voice.fields[0].set('On')
            next(b for row in voice.winfo_children() for b in row.winfo_children()
                 if isinstance(b, tk.Button) and b['text'] == 'Apply voice').invoke()
            self.assertEqual(request.read_text(), voice.pending + '|000001001001')
            buttons['Phoenix Settings'].invoke()
            self.assertFalse(voice.winfo_manager())
            self.assertFalse(page.winfo_manager())

    def test_display_preview_is_bound_to_the_request_and_reverts_on_tab_change(self):
        app = self.new_mutator_starter(MutatorLobby())
        with TemporaryDirectory() as temp:
            base = Path(temp)
            exchange = base/'exchange'
            exchange.mkdir()
            app.embedded = SimpleNamespace(request=base/'panel-page.txt')
            with patch('release_installs.starter_profile', return_value=base):
                app.show_settings()
            window = app.settings_window
            page = window._phoenix_tribes_sections['display']
            buttons = {b['text']: b for parent in (window, page) for row in parent.winfo_children()
                       for b in row.winfo_children() if isinstance(b, tk.Button)}
            command, reply = exchange/'display-request.txt', exchange/'display-reply.txt'

            def answer(value):
                reply.write_text(page.pending + '|' + value)
                self.wait_for_mutator_response(app, lambda: page.pending is None)

            buttons['Tribes Settings'].invoke()
            graphics = window._phoenix_tribes_settings
            (exchange/'graphics-reply.txt').write_text(graphics.pending + '|321123')
            self.wait_for_mutator_response(app, lambda: graphics.pending is None)
            buttons['Display'].invoke()
            answer('0x1920x1080')
            self.assertEqual(page.mode.get(), 'Fullscreen')
            page.mode.current(2)
            page.resolution.set('800x600')
            buttons['Preview'].invoke()
            self.assertIsNone(page.pending)
            page.resolution.set('1280x720')
            buttons['Preview'].invoke()
            token = page.pending
            self.assertTrue(command.read_text().endswith('a0x1920x1080a2x1280x720'))
            app.embedded.placement = (0, 0, 1280, 720)
            answer('preview2x1280x720')
            self.assertIsNone(app.embedded.placement)
            self.assertEqual(page.trial, token)
            buttons['Tribes Audio'].invoke()
            self.assertEqual(command.read_text(), page.pending + '|undo' + token)
            answer('0x1920x1080')
            self.assertEqual(page.mode.get(), 'Fullscreen')
            self.assertIsNone(page.trial)

    def test_display_fullscreen_keeps_the_match_resolution_editable(self):
        app = self.new_mutator_starter(MutatorLobby())
        with TemporaryDirectory() as temp:
            base = Path(temp)
            exchange = base/'exchange'
            exchange.mkdir()
            app.embedded = SimpleNamespace(request=base/'panel-page.txt')
            with patch('release_installs.starter_profile', return_value=base):
                app.show_settings()
            window = app.settings_window
            page = window._phoenix_tribes_sections['display']
            buttons = {b['text']: b for parent in (window, page) for row in parent.winfo_children()
                       for b in row.winfo_children() if isinstance(b, tk.Button)}
            command, reply = exchange/'display-request.txt', exchange/'display-reply.txt'

            def answer(value):
                reply.write_text(page.pending + '|' + value)
                self.wait_for_mutator_response(app, lambda: page.pending is None)

            buttons['Tribes Settings'].invoke()
            graphics = window._phoenix_tribes_settings
            (exchange/'graphics-reply.txt').write_text(graphics.pending + '|321123')
            self.wait_for_mutator_response(app, lambda: graphics.pending is None)
            buttons['Display'].invoke()
            answer('2x1280x720')
            self.assertEqual(str(page.resolution.cget('state')), 'normal')
            page.mode.current(1)
            page.mode.event_generate('<<ComboboxSelected>>')
            page.update()
            self.assertEqual(str(page.resolution.cget('state')), 'disabled')
            page.mode.current(0)
            page.mode.event_generate('<<ComboboxSelected>>')
            page.update()
            self.assertEqual(str(page.resolution.cget('state')), 'normal')
            page.resolution.set('1600x900')
            buttons['Preview'].invoke()
            token = page.pending
            self.assertTrue(command.read_text().endswith('a2x1280x720a0x1600x900'))
            answer('preview0x1600x900')
            self.assertEqual(page.trial, token)
            self.assertEqual(page.resolution.get(), '1600x900')
            buttons['Revert'].invoke()
            answer('2x1280x720')
            self.assertIsNone(page.trial)

    def test_fullscreen_import_is_deferred_and_cancellable(self):
        import player_profile as profiles
        app = self.new_mutator_starter(MutatorLobby())
        with TemporaryDirectory() as temp, patch.object(profiles, 'user_profile_root', return_value=Path(temp)), \
                patch.object(profiles, 'import_retail_settings') as importer:
            app.embedded = SimpleNamespace(request=Path(temp)/'panel-page.txt')
            app.game_status = 'running'
            app.show_settings()
            panel = app.settings_window._phoenix_game_settings
            button = next(b for b in panel.winfo_children() if isinstance(b, tk.Button)
                          and b['text'] == 'Import on next launch')
            button.invoke()
            self.assertTrue(profiles.retail_import_queued())
            self.assertEqual(button['text'], 'Cancel queued import')
            button.invoke()
            self.assertFalse(profiles.retail_import_queued())
            importer.assert_not_called()

    def test_settings_wheel_routes_windows_and_x11_without_changing_choices(self):
        canvas = Mock()
        for delta, num, direction in ((120, '??', -1), (-30, '??', 1), (0, 4, -1), (0, 5, 1)):
            event = SimpleNamespace(delta=delta, num=num)
            self.assertEqual(Desktop.scroll_info(canvas, event), 'break')
            canvas.yview_scroll.assert_called_once_with(direction, 'units')
            canvas.reset_mock()
        Desktop.scroll_info(canvas, SimpleNamespace(delta=0, num='??'))
        canvas.yview_scroll.assert_not_called()

    def test_fullscreen_tribes_settings_keep_phoenix_controls(self):
        app = self.new_mutator_starter(MutatorLobby())
        with TemporaryDirectory() as temp:
            base = Path(temp)
            (base/'exchange').mkdir()
            app.embedded = SimpleNamespace(request=base/'panel-page.txt')
            with patch('release_installs.starter_profile', return_value=base):
                app.show_settings()
            window = app.settings_window
            profile = window._phoenix_game_settings.master.winfo_children()[0]
            field = window._phoenix_tribes_sections['controls'].fields[0]
            self.assertTrue(field.bind('<MouseWheel>'))
            if field.tk.call('tk', 'windowingsystem') == 'x11':
                self.assertTrue(field.bind('<Button-4>'))
                self.assertTrue(field.bind('<Button-5>'))
            key = next(b for b in profile.winfo_children() if isinstance(b, tk.Button) and b['text'] == 'Player key')
            key.invoke()
            self.assertEqual((base/'manage-player-key.next').read_bytes(), b'')
            self.assertFalse((base/'player-identity.json').exists())
            buttons = {b['text']: b for row in window.winfo_children() for b in row.winfo_children()
                       if isinstance(b, tk.Button)}
            buttons['Tribes Settings'].invoke()
            game = window._phoenix_tribes_settings
            self.assertTrue(game.winfo_manager())
            request = base/'exchange/graphics-request.txt'
            self.assertEqual(request.read_text(), game.pending + '|read4')
            previous = game.pending
            (base/'exchange/graphics-reply.txt').write_text(previous + '|error')
            self.wait_for_mutator_response(app, lambda: game.pending != previous)
            self.assertEqual(request.read_text(), game.pending + '|read3')
            previous = game.pending
            (base/'exchange/graphics-reply.txt').write_text(previous + '|error')
            self.wait_for_mutator_response(app, lambda: game.pending != previous)
            self.assertEqual(request.read_text(), game.pending + '|read2')
            previous = game.pending
            (base/'exchange/graphics-reply.txt').write_text(previous + '|error')
            self.wait_for_mutator_response(app, lambda: game.pending != previous)
            self.assertEqual(request.read_text(), game.pending + '|read')
            (base/'exchange/graphics-reply.txt').write_text(game.pending + '|321123')
            self.wait_for_mutator_response(app, lambda: game.pending is None)
            self.assertEqual([x.current() for x in game.fields[:6]], [3, 2, 1, 1, 2, 3])
            preset = game.quality_preset
            self.assertEqual(preset.get(), 'Custom')
            preset.set('High')
            preset.event_generate('<<ComboboxSelected>>')
            self.assertEqual([x.current() for x in game.fields[:6]], [2] * 6)
            self.assertTrue(all(x.instate(['disabled']) for x in game.fields[6:]))
            game.load_settings()
            (base/'exchange/graphics-reply.txt').write_text(game.pending + '|321123432x10')
            self.wait_for_mutator_response(app, lambda: game.pending is None)
            self.assertEqual([x.get() for x in game.fields[6:]],
                             ['Cinematic', 'Epic', 'High', 'Unavailable', 'On', 'Off'])
            game.fields[10].current(0)
            apply = next(b for row in game.winfo_children() for b in row.winfo_children()
                         if isinstance(b, tk.Button) and b['text'] == 'Apply graphics')
            apply.invoke()
            self.assertEqual(request.read_text(), game.pending + '|321123432x00')
            (base/'exchange/graphics-reply.txt').write_text(game.pending + '|321123432x00')
            self.wait_for_mutator_response(app, lambda: game.pending is None)
            self.assertEqual(game.status.get(), 'Graphics applied.')
            self.assertTrue(game.game_fps.instate(['disabled']))
            game.load_settings()
            reply = base/'exchange/graphics-reply.txt'
            reply.write_text(game.pending + '|321123432x00137')
            self.wait_for_mutator_response(app, lambda: game.pending is None)
            self.assertEqual(game.game_fps.get(), '137')
            self.assertIn('137', game.game_fps['values'])
            for name, code in [('120', '120'), ('60', '060'), ('Unlimited', '000')]:
                game.game_fps.set(name)
                apply.invoke()
                expected = game.pending + '|321123432x00' + code
                self.assertEqual(request.read_text(), expected)
                reply.write_text(expected)
                self.wait_for_mutator_response(app, lambda: game.pending is None)
                self.assertEqual(game.game_fps.get(), name)
            game.load_settings()
            reply.write_text(game.pending + '|321123432x00xxx')
            self.wait_for_mutator_response(app, lambda: game.pending is None)
            self.assertTrue(game.game_fps.instate(['disabled']))
            self.assertEqual(game.game_fps.get(), 'Unavailable')
            self.assertTrue(game.game_scale.instate(['disabled']))
            game.load_settings()
            reply.write_text(game.pending + '|321123432x0006006667')
            self.wait_for_mutator_response(app, lambda: game.pending is None)
            self.assertEqual(game.game_scale.get(), '66.67%')
            self.assertEqual(game.game_fps.get(), '60')
            game.game_scale.set('75%')
            apply.invoke()
            expected = game.pending + '|321123432x0006007500'
            self.assertEqual(request.read_text(), expected)
            reply.write_text(expected)
            self.wait_for_mutator_response(app, lambda: game.pending is None)
            self.assertEqual(game.game_scale.get(), '75%')
            self.assertTrue(game.game_fps.instate(['!readonly', '!disabled']))
            self.assertTrue(game.game_scale.instate(['!readonly', '!disabled']))
            previous = request.read_bytes()
            for field, invalid, message in (
                    (game.game_fps, ('', '-1', '1000', 'xxx', '1.5'), 'FPS'),
                    (game.game_scale, ('', '49.99%', '100.01', '77.555', 'nan', 'xxxxx'), 'scale')):
                original = field.get()
                for value in invalid:
                    field.set(value)
                    apply.invoke()
                    self.assertIsNone(game.pending)
                    self.assertIn(message, game.status.get())
                    self.assertEqual(request.read_bytes(), previous)
                field.set(original)
            for fps, scale, suffix in [('141', '83.25', '14108325'), ('0', 'Default', '00000000'),
                                       ('60', '75%', '06007500')]:
                game.game_fps.set(fps)
                game.game_scale.set(scale)
                apply.invoke()
                expected = game.pending + '|321123432x00' + suffix
                self.assertEqual(request.read_text(), expected)
                reply.write_text(expected)
                self.wait_for_mutator_response(app, lambda: game.pending is None)
            self.assertEqual(preset.get(), 'Custom')
            before = request.read_bytes()
            preset.set('Epic')
            preset.event_generate('<<ComboboxSelected>>')
            self.assertEqual(game.fields[9].get(), 'Unavailable')
            self.assertEqual(request.read_bytes(), before)
            apply.invoke()
            self.assertTrue(preset.instate(['disabled']))
            expected = game.pending + '|333333333x0006007500'
            self.assertEqual(request.read_text(), expected)
            reply.write_text(expected)
            self.wait_for_mutator_response(app, lambda: game.pending is None)
            self.assertEqual(preset.get(), 'Epic')
            game.fields[0].current(1)
            game.fields[0].event_generate('<<ComboboxSelected>>')
            self.assertEqual(preset.get(), 'Custom')
            game.load_settings()
            reply.write_text(game.pending + '|321123432x0012004200')
            self.wait_for_mutator_response(app, lambda: game.pending is None)
            self.assertEqual(game.game_scale.get(), '42%')
            game.game_fps.set('90')
            apply.invoke()
            expected = game.pending + '|321123432x0009004200'
            self.assertEqual(request.read_text(), expected)
            reply.write_text(expected)
            self.wait_for_mutator_response(app, lambda: game.pending is None)
            game.load_settings()
            reply.write_text(game.pending + '|321123432x00120xxxxx')
            self.wait_for_mutator_response(app, lambda: game.pending is None)
            self.assertTrue(game.game_scale.instate(['disabled']))
            self.assertEqual(game.game_fps.get(), '120')
            buttons['Phoenix Settings'].invoke()
            self.assertFalse(game.winfo_manager())
            self.assertTrue(window._phoenix_game_settings.master.winfo_manager())

    def test_fullscreen_team_states_keep_selection_and_scroll_when_needed(self):
        lobby = MutatorLobby(gameClientReady=True)
        app = self.new_mutator_starter(lobby)
        room = lobby.create('One')
        room['players'][0]['team'] = 'blue'
        room['players'].append(dict(name='Undecided', id='undecided', team=None, leader=False))
        app.root.geometry('960x650')
        app.root.deiconify()
        app.render(room)
        app.root.update_idletasks()
        self.assertEqual(app.roster_empty['red'].winfo_manager(), 'place')
        self.assertFalse(app.roster_empty['blue'].title)
        self.assertEqual(app.match_fields.columnconfigure(1)['weight'], 0)
        self.assertEqual(int(app.rosters[None]['height']), 3)
        self.assertGreater(app.rosters[None].winfo_height(), 50)
        self.assertGreater(app.rosters['red'].winfo_height(), app.rosters[None].winfo_height())
        self.assertTrue(app.start_button.winfo_ismapped())
        self.assertNotEqual(app.start_button['background'], app.stop_button['background'])
        red = app.rosters['red']
        bar = next(w for w in red.master.winfo_children() if w.winfo_class() == 'TScrollbar')
        self.assertFalse(bar.winfo_manager())
        room['players'].extend(dict(name=f'P{i}', id=str(i), team='red', leader=False) for i in range(20))
        app.render_rosters(room)
        app.root.update_idletasks()
        self.assertFalse(app.roster_empty['red'].winfo_manager())
        self.assertTrue(bar.winfo_manager())
        red.selection_set(2)
        app.render_rosters(room)
        self.assertEqual(app.selected_player(), '2')
        del room['players'][1:]
        app.render_rosters(room)
        app.root.update_idletasks()
        self.assertFalse(bar.winfo_manager())
        self.assertEqual(app.roster_empty['red'].winfo_manager(), 'place')

    # FIX(lobby-unassigned-when-used) guard (#1086).
    def test_guard_unassigned_shows_only_while_somebody_has_no_team(self):
        lobby = MutatorLobby(gameClientReady=True)
        app = self.new_mutator_starter(lobby)
        shown = lambda: bool(app.rosters[None].master.winfo_manager())
        self.assertFalse(shown())
        room = lobby.create('One')
        player = room['players'][0]
        for team, expected in (('blue', False), (None, True), ('red', False), (None, True)):
            player['team'] = team
            app.render(room)
            self.assertEqual(shown(), expected, team)
            self.assertIn('One', app.rosters[team].get(0))
        self.assertEqual(app.roster_labels[None].cget('text'), 'Unassigned (1)')
        self.assertTrue(app.rosters['blue'].master.winfo_manager())

    def test_arena_limits_reset_and_restore_by_mode(self):
        from desktop_launcher import lobby_rule_snapshot

        lobby = MutatorLobby()
        app = self.new_mutator_starter(lobby)
        ctf = {'scoreLimit': 5, 'matchMinutes': 12}
        tdm = {'scoreLimit': 40, 'matchMinutes': 15}
        arena = {'scoreLimit': None, 'matchMinutes': 60}
        saved = {'version': 1, 'matchLimits': ctf, 'weather': False}
        app.lobby_rules_path.write_text(json.dumps(saved), encoding='utf-8')
        original = lobby.create

        def create(*args, **kwargs):
            room = original(*args, **kwargs)
            room.update(matchMode='ta_arena', matchLimits=arena.copy())
            return room

        lobby.create = create
        app.create()
        self.wait_for_mutator_response(app, lambda: app.room is not None)
        self.assertEqual(lobby_rule_snapshot(app.room, app.caps, defaults=True)['matchLimits'], arena)
        self.assertFalse(app.room['weather'])
        self.assertEqual(app.room['matchLimits'], arena)
        self.assertTrue(app.score_limit.instate(['disabled']))
        self.assertTrue(app.match_minutes.instate(['readonly']))
        app.match_minutes.set('30')
        app.change_match_limits()
        shorter = {'scoreLimit': None, 'matchMinutes': 30}
        self.wait_for_mutator_response(app, lambda: app.room['matchLimits'] == shorter)
        deathmatch = dict(app.room, matchMode='tdm', matchLimits=tdm)
        app.remember_lobby_edit(deathmatch, 'rules', {'matchLimits': tdm})
        for mode, limits in [('ctf', ctf), ('tdm', tdm), ('ta_arena', shorter)]:
            self.assertEqual(app.chosen_for(dict(app.room, matchMode=mode))['matchLimits'], limits)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'limits.json'
            with patch('desktop_launcher.filedialog.askopenfilename', return_value=str(path)), \
                    patch.object(app, 'call_action') as action:
                path.write_text(json.dumps({'version': 1, 'matchLimits': tdm}), encoding='utf-8')
                app.load_rule_preset()
                action.assert_not_called()
                self.assertIn('Arena uses rounds', app.mutator_feedback.get())
                path.write_text(json.dumps({'version': 1, 'matchLimits': arena}), encoding='utf-8')
                app.load_rule_preset()
                action.assert_called_once_with('rules', preset={'version': 1, 'matchLimits': arena})
        app.reset_lobby_mutators()
        self.wait_for_mutator_response(app, lambda: app.room['matchLimits'] == arena)
        self.assertIsNone(app.room['weather'])
        for mode, limits in [('ctf', ctf), ('tdm', tdm), ('ta_arena', None)]:
            self.assertEqual(app.chosen_for(dict(app.room, matchMode=mode)).get('matchLimits'), limits)

    def test_vehicle_station_toggle_is_per_map_and_resets_outside_presets(self):
        from desktop_launcher import lobby_rule_snapshot

        lobby = MutatorLobby(speedCapsEnabled=True)
        app = self.new_mutator_starter(lobby)
        room = lobby.create('One')
        app.render(room)
        toggle = app.stations.widget
        self.assertFalse(toggle.winfo_manager())
        room['stationVehicles'] = False
        app.render(room)
        self.assertEqual(toggle.winfo_manager(), 'grid')
        self.assertEqual(toggle.cget('state'), 'normal')
        self.assertFalse(app.stations.enabled.get())
        self.assertLess(app.weather_row.grid_info()['row'], toggle.grid_info()['row'])
        self.assertLess(toggle.grid_info()['row'], app.boundary_row.grid_info()['row'])
        self.assertTrue(app.speed_caps_row.winfo_manager())
        toggle.invoke()
        self.wait_for_mutator_response(app, lambda: app.room.get('stationVehicles') is True)
        self.assertIn(('rules', {'stationVehicles': True}), lobby.calls)
        self.assertNotIn('stationVehicles', lobby_rule_snapshot(app.room, app.caps))  # not in a rule set file
        self.assertIs(json.loads(app.lobby_rules_path.read_bytes())['stationVehicles'], True)  # but remembered (#826)
        toggle.invoke()
        self.wait_for_mutator_response(app, lambda: app.room.get('stationVehicles') is False)
        # Guards FIX(vehicle-stations-reset-on): reset restores the host's default, on (T3BackEndServer#918).
        app.reset_lobby_mutators()
        self.wait_for_mutator_response(app, lambda: app.room.get('stationVehicles') is True)
        self.assertTrue(app.stations.enabled.get())
        self.assertEqual([call[1] for call in lobby.calls if call[0] == 'rules'],
                         [{'stationVehicles': True}, {'stationVehicles': False}, {'stationVehicles': True}])
        app.reset_lobby_mutators()  # already on: nothing to send
        self.assertEqual(sum(call[0] == 'rules' and 'stationVehicles' in call[1] for call in lobby.calls), 3)

    def test_vehicle_station_toggle_handles_stale_nonleader_and_unsupported_rooms(self):
        lobby = MutatorLobby()
        app = self.new_mutator_starter(lobby)
        room = dict(lobby.create('One'), stationVehicles=True)
        toggle = app.stations.widget
        with patch.object(app, 'call_action') as call:
            for locked in (dict(room, playerId='guest'), dict(room, phase='ready')):
                app.render(locked)
                self.assertTrue(app.stations.enabled.get())
                self.assertEqual(toggle.cget('state'), 'disabled')
                app.stations.change()
            for unavailable in (lobby.room, dict(room, stationVehicles=1), dict(room, matchMode='tdm')):
                app.render(unavailable)
                self.assertFalse(toggle.winfo_manager())
                self.assertFalse(app.stations.enabled.get())
                app.stations.change()
            call.assert_not_called()

        app.render(room)
        with patch.object(app, 'run_async') as queue:
            toggle.invoke()
            work, _done = queue.call_args.args
            app.room = dict(room, map='Other')
            with self.assertRaisesRegex(CommunityError, 'selected map'):
                work()
        self.assertFalse(any(op[0] == 'rules' for op in lobby.calls))

    def test_speed_caps_apply_only_valid_edits_from_the_setup_leader(self):
        from desktop_launcher import lobby_rule_snapshot

        lobby = MutatorLobby(speedCapsEnabled=True)
        app = self.new_mutator_starter(lobby)
        app.render(lobby.create('One'))
        self.assertEqual(app.speed_caps_row.winfo_manager(), 'grid')
        light, medium, heavy = app.speed_inputs.values()
        self.assertEqual([field.get() for field in (light, medium, heavy)], ['T3'] * 3)
        light.set('337')
        medium.set('250')
        app.render(dict(lobby.room))  # unchanged poll while a custom value is being entered
        self.assertEqual((light.get(), medium.get()), ('337', '250'))
        for bad in ('', '-1', '3.5', '1001', '20 km/h'):
            heavy.set(bad)
            app.speed_apply.invoke()
            self.assertIn('Heavy', app.mutator_feedback.get())
            self.assertFalse(any(op[0] == 'rules' for op in lobby.calls))
        heavy.set('0')
        app.speed_apply.invoke()
        self.wait_for_mutator_response(app, lambda: app.room['speedCaps']['light'] == 337)
        expected = dict(light=337, medium=250, heavy=0)
        self.assertIn(('rules', {'speedCaps': expected}), lobby.calls)
        self.assertEqual(heavy.get(), 'T3')
        self.assertEqual(json.loads(app.lobby_rules_path.read_bytes())['speedCaps'], expected)
        light.set('1000')
        guest = dict(lobby.room, playerId='another')
        for room in (guest, dict(lobby.room, phase='ready')):
            app.render(room)
            self.assertEqual(light.get(), '337')
            for widget in (light, medium, heavy, app.speed_apply):
                self.assertTrue(widget.instate(['disabled']))
            with patch.object(app, 'call_action') as call:
                app.change_speed_caps()
                call.assert_not_called()
        for room in (dict(lobby.room, speedCaps={'medium': 200}), dict(lobby.room, speedCaps=None)):
            app.render(room)
            self.assertFalse(app.speed_caps_row.winfo_manager())
            self.assertNotIn('speedCaps', lobby_rule_snapshot(room, app.caps))

    def test_speed_caps_rule_sets_and_older_servers(self):
        from desktop_launcher import lobby_rule_snapshot

        lobby = MutatorLobby(speedCapsEnabled=True)
        app = self.new_mutator_starter(lobby)
        room = lobby.create('One')
        room['speedCaps'] = dict(light=1000, medium=275, heavy=1)
        app.render(room)
        path = app.lobby_rules_path.with_name('speed-preset.json')
        with patch('desktop_launcher.filedialog.asksaveasfilename', return_value=str(path)):
            app.save_rule_preset()
        exported = json.loads(path.read_bytes())
        self.assertEqual(exported['speedCaps'], room['speedCaps'])
        with (patch('desktop_launcher.filedialog.askopenfilename', return_value=str(path)),
              patch.object(app, 'call_action') as call):
            app.load_rule_preset()
            call.assert_called_once_with('rules', preset=exported)
            call.reset_mock()
            app.caps.pop('speedCapsEnabled')
            app.render(room)
            self.assertFalse(app.speed_caps_row.winfo_manager())
            self.assertNotIn('speedCaps', lobby_rule_snapshot(room, app.caps))
            app.load_rule_preset()
            self.assertIn('does not support', app.mutator_feedback.get())
            call.assert_not_called()

    def test_fullscreen_remembers_applies_and_resets_mutators_after_restart(self):
        lobby = MutatorLobby(speedCapsEnabled=True)
        first = self.new_mutator_starter(lobby)
        first.create()
        self.wait_for_mutator_response(first, lambda: first.room is not None)
        preset = {'version': 1, 'rules': {'fallDamage': True, 'botCount': 2},
                  'weather': False, 'matchLimits': {'scoreLimit': 8, 'matchMinutes': 20},
                  'waitForAllPlayers': True, 'speedCaps': dict(light=380, medium=300, heavy=0)}
        first.call_action('rules', preset=preset)
        self.wait_for_mutator_response(first, lambda: first.room.get('weather') is False)
        first.call_action('rules', locked=True)
        self.wait_for_mutator_response(first, lambda: first.room.get('locked') is True)
        first.call_action('spectators', allow=False)
        self.wait_for_mutator_response(first, lambda: first.room.get('allowSpectators') is False)
        self.assertEqual(json.loads(first.lobby_rules_path.read_bytes()), preset)
        first.close()
        first.close_worker.join(2)

        next_lobby = MutatorLobby(speedCapsEnabled=True)
        restarted = self.new_mutator_starter(next_lobby)
        self.assertTrue(restarted.lock_lobby.get())
        restarted.create()
        self.wait_for_mutator_response(restarted, lambda: restarted.room is not None)
        self.assertEqual(restarted.room['rules']['botCount'], 2)
        self.assertTrue(restarted.room['rules']['fallDamage'])
        self.assertTrue(restarted.room['waitForAllPlayers'])
        self.assertEqual(restarted.room['speedCaps'], preset['speedCaps'])
        self.assertFalse(restarted.room['allowSpectators'])
        self.assertFalse(restarted.room['weather'])
        self.assertEqual(restarted.room['matchLimits'], {'scoreLimit': 8, 'matchMinutes': 20})

        guest_room = {**restarted.room, 'code': 'XYZ234',
                      'players': [{'id': 'one', 'name': 'One', 'team': None, 'leader': False}]}
        restarted.render(guest_room)
        self.assertEqual(json.loads(restarted.lobby_rules_path.read_bytes()), preset)
        self.assertEqual(restarted.reset_mutators_button.cget('state'), 'disabled')

        restarted.render(next_lobby.room)
        restarted.reset_mutators_button.invoke()
        self.confirm_reset(restarted, 'Reset')
        self.wait_for_mutator_response(restarted, lambda: not restarted.lobby_rules_path.exists())
        self.assertFalse(restarted.lobby_access_path.exists())
        self.assertFalse(restarted.lock_lobby.get())
        self.assertFalse(restarted.room['locked'])
        self.assertTrue(restarted.room['allowSpectators'])
        self.assertFalse(restarted.room['waitForAllPlayers'])
        self.assertEqual(restarted.room['speedCaps'], dict(light=0, medium=0, heavy=0))
        self.assertIsNone(restarted.room['weather'])
        self.assertEqual(restarted.room['rules']['botCount'], 0)
        self.assertFalse(restarted.room['rules']['fallDamage'])
        self.assertEqual(restarted.room['matchLimits'], {'scoreLimit': None, 'matchMinutes': None})

    def test_restore_names_invalid_unsupported_and_over_capacity_rules(self):
        lobby = MutatorLobby(capacity=2, fallDamageEnabled=False, matchLimitsEnabled=False,
                             waitForAllPlayersEnabled=False, flag_default=False)
        app = self.new_mutator_starter(lobby)
        saved = {'version': 1, 'unknown': True, 'matchLimits': {'scoreLimit': 8, 'matchMinutes': 20},
                 'rules': {'futureRule': True, 'fallDamage': True, 'botCount': 6,
                           'flagIndicators': True, 'retailCapturePoint': 'bad'},
                 'weather': False, 'waitForAllPlayers': True}
        app.lobby_rules_path.write_text(json.dumps(saved), encoding='utf-8')
        app.create()
        self.wait_for_mutator_response(app, lambda: app.room is not None)
        self.assertFalse(app.room['weather'])
        self.assertTrue(app.room['rules']['flagIndicators'])
        self.assertEqual(app.room['rules']['botCount'], 0)
        self.assertEqual(json.loads(app.lobby_rules_path.read_bytes()), saved)
        calls = [data['preset'] for operation, data, *_ in lobby.calls
                 if operation == 'rules' and 'preset' in data]
        self.assertEqual(calls[0], {'version': 1, 'weather': False, 'rules': {'botCount': 6, 'flagIndicators': True}})
        self.assertEqual({entry[0] for entry in app.choices_notice.entries},
                         {'unknown', 'futureRule', 'Outposts', 'Fall damage', 'Bots', 'Score and time limit',
                          'Wait for all players to load'})

    def confirm_reset(self, app, choice):
        window = app.reset_confirm_window
        self.assertIsNotNone(window)
        texts = {child.cget('text'): child for frame in window.winfo_children()
                 for child in frame.winfo_children() if isinstance(child, tk.Button)}
        self.assertIn('Reset', texts)
        self.assertIn('Cancel', texts)
        texts[choice].invoke()
        self.assertIsNone(app.reset_confirm_window)

    def test_reset_to_defaults_asks_first_and_cancel_changes_nothing(self):
        lobby = MutatorLobby()
        app = self.new_mutator_starter(lobby)
        app.create()
        self.wait_for_mutator_response(app, lambda: app.room is not None)
        self.assertTrue(app.room['rules']['flagIndicators'])
        preset = {'version': 1, 'rules': {'fallDamage': True, 'botCount': 2, 'flagIndicators': False}}
        app.call_action('rules', preset=preset)
        self.wait_for_mutator_response(app, lambda: app.room['rules']['fallDamage'] is True)
        saved = app.lobby_rules_path.read_bytes()
        room, calls = app.room, list(lobby.calls)

        app.reset_mutators_button.invoke()
        self.confirm_reset(app, 'Cancel')
        app.root.update()
        self.assertEqual(lobby.calls, calls)
        self.assertIs(app.room, room)
        self.assertEqual(app.lobby_rules_path.read_bytes(), saved)

        app.reset_mutators_button.invoke()
        app.reset_mutators_button.invoke()  # a second click reuses the open question
        self.confirm_reset(app, 'Reset')
        self.wait_for_mutator_response(app, lambda: not app.lobby_rules_path.exists())
        self.assertEqual(app.room['rules'], {'botCount': 0, 'retailCapturePoint': True,
                                             'flagIndicators': True, 'fallDamage': False})

    def test_flag_indicators_turn_on_in_rooms_from_older_hosts(self):
        lobby = MutatorLobby(flag_default=False)
        app = self.new_mutator_starter(lobby)
        app.create()
        self.wait_for_mutator_response(app, lambda: app.room is not None and app.room['rules']['flagIndicators'])
        self.assertEqual([data for operation, data, *_ in lobby.calls if operation == 'rules'],
                         [{'preset': {'version': 1, 'rules': {'flagIndicators': True}}}])
        self.assertFalse(app.lobby_rules_path.exists())

        # A player who turned them off keeps that choice.
        lobby = MutatorLobby(flag_default=False)
        app = self.new_mutator_starter(lobby)
        app.lobby_rules_path.write_text('{"version": 1, "rules": {"flagIndicators": false}}', encoding='utf-8')
        app.create()
        self.wait_for_mutator_response(app, lambda: app.room is not None)
        self.assertFalse(app.room['rules']['flagIndicators'])
        self.assertFalse(any(call[0] == 'rules' for call in lobby.calls))

    def test_recovered_lobby_keeps_existing_rules_the_player_never_chose(self):
        lobby = MutatorLobby()
        existing = lobby.create('One')
        existing['weather'] = True
        existing['waitForAllPlayers'] = True
        app = self.new_mutator_starter(lobby)
        app.lobby_rules_path.write_text('{"version": 1, "weather": false}', encoding='utf-8')
        with patch.object(lobby, 'create', return_value=existing):
            app.create()
            self.wait_for_mutator_response(app, lambda: app.room is not None)
        self.assertTrue(app.room['waitForAllPlayers'])
        self.assertFalse(app.room['weather'])  # the player's own last choice holds in every lobby (#826)
        self.assertEqual([call[1] for call in lobby.calls if call[0] == 'rules'],
                         [{'preset': {'version': 1, 'weather': False}}])

    def test_quitting_starter_leaves_active_network_lobby(self):
        root = tk.Tk()
        root.withdraw()
        lobby, game = FakeLobby(), FakeGame()
        app = Desktop(root, lobby, lambda _: game)
        app.game = game
        lobby.room.update(phase='ready', match={'id': 'a'*32, 'status': 'ready'})
        app.render(lobby.room)
        game.start()
        app.close()
        app.close_worker.join(2)
        self.assertFalse(app.close_worker.is_alive())
        self.assertTrue(game.stopped)
        self.assertEqual(lobby.calls.count(('leave', {})), 1)

    def test_auto_join_waits_for_a_ready_assigned_match_and_attempts_once(self):
        root = tk.Tk()
        root.withdraw()
        lobby, game = FakeLobby(), FakeGame()
        attempts = []

        def start(*, expected_map, expected_match_id):
            attempts.append((expected_map, expected_match_id))
            raise CommunityError('Manual retry is available.')

        game.start = start
        app = Desktop(root, lobby, lambda _: game)
        try:
            deadline = time.monotonic() + 4

            def wait_until(predicate):
                while not predicate() and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.01)
                self.assertTrue(predicate())

            wait_until(lambda: app.capabilities_loaded and not app.busy)
            match = {'id': 'a'*32, 'status': 'ready'}
            lobby.room.update(phase='ready', match=match)
            app.render(lobby.room)
            app.maybe_auto_join()
            self.assertEqual(attempts, [])

            lobby.room['players'][0]['team'] = 'blue'
            app.watch_id = 'watch'
            app.maybe_auto_join()
            self.assertEqual(attempts, [])
            app.watch_id = None
            wait_until(lambda: len(attempts) == 1 and not app.busy)
            app.maybe_auto_join()
            self.assertEqual(attempts, [('Katabatic', match['id'])])

            self.assertEqual(app.game_button.cget('state'), 'normal')
            app.game_button.invoke()
            wait_until(lambda: len(attempts) == 2 and not app.busy)
            self.assertEqual(attempts[1], attempts[0])
            lobby.room['match'] = {'id': 'b'*32, 'status': 'ready'}
            app.render(lobby.room)
            wait_until(lambda: len(attempts) == 3 and not app.busy)
            self.assertEqual(attempts[2], ('Katabatic', 'b'*32))
        finally:
            app.close()
            root.update()

    def test_prepares_before_lobby_entry_only_after_service_confirms_support(self):
        class UnreadyLobby(FakeLobby):
            def capabilities(self):
                return {'matchStartEnabled': True, 'gameClientReady': False}

        class PreparingGame(FakeGame):
            def __init__(self):
                super().__init__()
                self.prepared = False
            def prepare(self):
                self.prepared = True
                return True

        root = tk.Tk(); root.withdraw()
        lobby, game = UnreadyLobby(), PreparingGame()
        app = Desktop(root, lobby, lambda _: game)
        try:
            end = time.monotonic() + 5
            while time.monotonic() < end and app.busy:
                root.update(); time.sleep(.02)
            self.assertFalse(app.busy)
            self.assertIsNone(app.room)
            self.assertIsNone(app.game)
            self.assertFalse(game.prepared)
            app.set_capabilities({'matchStartEnabled': True, 'gameClientReady': True})
            self.assertIsNone(app.room)
            self.assertIs(app.game, game)
            self.assertTrue(game.prepared)
            self.assertFalse(game.started)
            self.assertEqual(lobby.calls, [])
        finally:
            app.close()
        self.assertTrue(game.stopped)

    def test_lobby_entry_prepares_client_and_displays_server_and_client_progress(self):
        class PreparingGame(FakeGame):
            def __init__(self):super().__init__();self.prepared=False
            def prepare(self):self.prepared=True;return True
            def snapshot(self):
                state=super().snapshot()
                state['preparation']={'status':'ready','error':None,'progress':'Game files ready.'}
                return state
        root=tk.Tk();root.withdraw();lobby,game=FakeLobby(),PreparingGame()
        lobby.room['preparation']={'status':'ready','map':'Katabatic','contentHash':'a'*64,'progress':None}
        app=Desktop(root,lobby,lambda _:game)
        try:
            end=time.monotonic()+5
            while time.monotonic()<end and app.busy:root.update();time.sleep(.02)
            app.render(lobby.room);root.update()
            self.assertTrue(game.prepared);self.assertFalse(game.started)
            self.assertIn('Server ready',app.phase.get())
            end=time.monotonic()+2
            while time.monotonic()<end and app.preparation.get()!='Game files ready.':root.update();time.sleep(.02)
            self.assertEqual(app.preparation.get(),'Game files ready.')
            self.assertEqual(str(app.blue_button['state']),'normal')
            self.assertEqual(str(app.map_combo['state']),'readonly')
        finally:app.close()

    def test_packaged_map_label_selection_sends_identity_and_excludes_unavailable_weather(self):
        root=tk.Tk();root.attributes('-alpha',0);lobby,game=FakeLobby(),FakeGame()
        lobby.room['availableMaps']=options(('Katabatic','Drydock','Torment','Hollow','DangerousCrossing','Raindance'))
        app=Desktop(root,lobby,lambda _:game)
        try:
            end=time.monotonic()+5
            while time.monotonic()<end and app.busy:
                root.update();time.sleep(.02)
            self.assertFalse(app.busy)
            app.render(lobby.room)
            root.update_idletasks();root.update()
            self.assertIn('Dangerous Crossing : T3 : Retail', app.map_combo['values'])
            self.assertNotIn('Moonrise', app.map_picker_labels)
            app.map_name.set('Dangerous Crossing : T3 : Retail')
            app.map_combo.event_generate('<<ComboboxSelected>>')
            end=time.monotonic()+5
            while time.monotonic()<end and ('map',{'map':'DangerousCrossing'}) not in lobby.calls:
                root.update();time.sleep(.02)
            self.assertIn(('map',{'map':'DangerousCrossing'}),lobby.calls)
        finally: app.close()

    def test_host_catalog_adds_an_unknown_map_to_the_picker(self):
        root = tk.Tk(); root.withdraw()
        lobby = FakeLobby()
        maps = options(('Katabatic',)) + [{'id': 'NewMap', 'label': 'New Map'}]
        lobby.capabilities = lambda: {'mapFileSync': 2, 'maps': maps, 'matchStartEnabled': True, 'gameClientReady': True}
        lobby.room['availableMaps'] = maps
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 5
            while app.busy and time.monotonic() < deadline:
                root.update(); time.sleep(.02)
            app.render(lobby.room)
            self.assertIn('New Map : — : —', app.map_combo['values'])
            app.map_name.set('New Map : — : —')
            app.choose_map()
            while app.busy and time.monotonic() < deadline:
                root.update(); time.sleep(.02)
            self.assertIn(('map', {'map': 'NewMap'}), lobby.calls)
            self.assertEqual(app.map_name.get(), 'New Map : — : —')
        finally:
            app.close()

    def test_lobby_waits_when_its_last_compatible_map_is_removed(self):
        root = tk.Tk(); root.withdraw()
        lobby = MutatorLobby(mapFileSync=2, gameClientReady=True)
        original = lobby.create('Player')
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 5
            while app.busy and time.monotonic() < deadline:
                root.update(); time.sleep(.02)
            app.render(dict(original, map=None, availableMaps=[], weatherDefault=None))
            self.assertIn('Waiting for a map that supports this match mode', app.phase.get())
            self.assertEqual(app.map_name.get(), '')
            self.assertEqual(str(app.map_combo['state']), 'disabled')
            self.assertEqual(str(app.start_button['state']), 'disabled')
            self.assertEqual(str(app.leave_button['state']), 'normal')
            self.assertNotIn('Unsupported server map catalog', app.status.get())

            from community_transport import MATCH_MODE_LABELS
            app.caps.update(roomModeChange=1, lobbyModes={'ctf': ['Drydock'], 'tdm': []})
            app.render(dict(original, matchMode='tdm', map=None, availableMaps=[], weatherDefault=None))
            self.assertEqual(app.room_mode_row.winfo_manager(), 'grid')
            self.assertEqual(str(app.room_mode_combo['state']), 'readonly')
            self.assertEqual(tuple(app.room_mode_combo['values']), (MATCH_MODE_LABELS['ctf'],))
            self.assertEqual(app.room_mode.get(), MATCH_MODE_LABELS['tdm'])
            self.assertEqual(str(app.start_button['state']), 'disabled')
            with patch.object(app, 'call_action') as call:
                app.room_mode_combo.current(0)
                app.choose_room_mode()
                call.assert_called_once_with('mode', matchMode='ctf')

            app.render(original)
            self.assertFalse(app.room_mode_row.winfo_manager())
            self.assertIn('Drydock', app.map_name.get())
            self.assertEqual(str(app.start_button['state']), 'normal')
            self.assertNotIn('Waiting for a map', app.phase.get())

            app.render(dict(original, map='Hollow', availableMaps=[]))
            self.assertIn('Unsupported server map catalog', app.status.get())
            self.assertEqual(str(app.start_button['state']), 'disabled')
        finally:
            app.close()

    def test_steam_name_is_readonly_and_refreshed_before_lobby_entry(self):
        root=tk.Tk();root.withdraw()
        lobby,game=FakeLobby(),FakeGame()
        names=iter(('Initial Steam','Current Steam','Newest Steam'))
        profile = self.enterContext(TemporaryDirectory())
        app=Desktop(root,lobby,lambda _:game,steam_name_loader=lambda:next(names), name_settings_dir=profile)
        def wait(predicate):
            end=time.monotonic()+5
            while time.monotonic()<end:
                root.update()
                if predicate(): return
                time.sleep(.02)
            self.fail('Steam name UI operation did not complete')
        try:
            wait(lambda:not app.busy and app.name.get()=='Initial Steam')
            self.assertEqual(str(app.name_entry['state']),'readonly')
            app.lobby_create_button.invoke()
            wait(lambda:not app.busy and app.room is not None)
            self.assertIn(('create','Current Steam'),lobby.calls)
            app.render(None);app.code.set('abc234');app.join_button.invoke()
            wait(lambda:not app.busy and app.name.get()=='Newest Steam')
            self.assertIn(('join','ABC234','Newest Steam'),lobby.calls)
        finally: app.close()

    def test_removed_player_returns_to_play_with_owner_notice(self):
        from community_transport import LOBBY_REMOVED
        root = tk.Tk()
        root.attributes('-alpha', 0)
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 5
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.02)
            app.render(dict(lobby.room, playerId='two'))
            with patch.object(app, 'refresh_live_matches'):
                app.messages.put((None, None, CommunityError(LOBBY_REMOVED, 'session_invalid')))
                root.after_cancel(app.poll_handle)
                app.poll()
                self.assertIsNone(app.room)
                self.assertTrue(app.entry_open)
                self.assertEqual(app.status.get(), LOBBY_REMOVED)
        finally:
            app.close()

    def test_guard_a_join_says_why_it_ended_while_files_were_prepared(self):
        # join-keeps-place-while-preparing (T3BackEndServer#1618)
        from community_game import PLACE_LOST, MatchOver
        for error, stays in ((CommunityError(PLACE_LOST, 'session_invalid'), False),
                             (MatchOver("This match ended. You're still in the lobby."), True)):
            with self.subTest(stays=stays):
                root = tk.Tk()
                root.attributes('-alpha', 0)
                lobby = FakeLobby()
                game = FakeGame()
                app = Desktop(root, lobby, lambda _: game)
                try:
                    deadline = time.monotonic() + 5
                    while app.busy and time.monotonic() < deadline:
                        root.update()
                        time.sleep(.02)
                    root.after_cancel(app.poll_handle)
                    app.caps.update(spectateEnabled=True, privateLobbyAdmission=True)
                    room = dict(lobby.room, phase='ready', match={'id': 'm' * 32, 'status': 'ready'})
                    app.render(room)
                    with patch.object(app, 'refresh_live_matches'), patch.object(game, 'start', side_effect=error):
                        app.join_game()
                        app.current_panel = 'armor'  # the player looks at another page meanwhile
                        while app.messages.empty() and time.monotonic() < deadline:
                            time.sleep(.02)
                        app.poll()
                    self.assertEqual(app.room is not None, stays)
                    self.assertEqual(app.status.get(), str(error))
                    self.assertEqual(app.join_failure is None, stays)
                    if not stays:
                        self.assertTrue(app.browsing_live_matches())
                        self.assertEqual(app.live_status.get(), PLACE_LOST)
                finally:
                    app.close()

    def test_owner_kick_requires_another_player_and_confirmation(self):
        root = tk.Tk()
        root.attributes('-alpha', 0)
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 5
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.02)
            room = lobby.room
            app.render(room)
            self.assertFalse(app.kick_button.winfo_manager())
            room['kickEnabled'] = True
            app.render(room)
            self.assertEqual(app.kick_button.winfo_manager(), 'grid')
            with patch.object(app, 'call_action') as send, patch('desktop_launcher.ask_yes_no') as confirm:
                app.rosters[None].selection_set(0)
                app.kick_selected()
                confirm.assert_not_called()
                app.rosters[None].selection_clear(0, 'end')
                app.rosters[None].selection_set(1)
                confirm.return_value = False
                app.kick_selected()
                send.assert_not_called()
                confirm.return_value = True
                app.kick_selected()
                send.assert_called_once_with('kick', playerId='two', matchId=None)
            app.render(dict(room, playerId='two'))
            self.assertFalse(app.kick_button.winfo_manager())
        finally:
            app.close()

    # FIX(switch-team-in-match) guards (#1184).
    def switch_app(self, embedded=False):
        root = tk.Tk()
        root.attributes('-alpha', 0)
        root._phoenix_embedded = embedded
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())
        self.addCleanup(app.close)
        deadline = time.monotonic() + 5
        while app.busy and time.monotonic() < deadline:
            root.update()
            time.sleep(.02)
        room = lobby.room
        room['players'][0]['team'], room['players'][1]['team'] = 'red', 'blue'
        return app, dict(room, phase='ready', match={'id': 'm1', 'status': 'running'})

    def test_guard_switch_team_shows_only_when_the_match_offers_it(self):
        app, room = self.switch_app()
        ready = {'enabled': True, 'pending': False, 'reason': None}
        for offered in (room, dict(room, teamSwitch=True), dict(room, teamSwitch=ready, match=None),
                        dict(room, teamSwitch=ready, playerId='nobody')):
            app.render(offered)
            self.assertFalse(app.switch_row.winfo_manager())
            with patch.object(app, 'call_action') as send:
                app.switch_team()
                send.assert_not_called()
        app.render(dict(room, teamSwitch=ready))
        self.assertTrue(app.switch_row.winfo_manager())
        app.render(room)
        self.assertFalse(app.switch_row.winfo_manager())

    def test_guard_switch_team_sends_the_other_side_and_this_match(self):
        app, room = self.switch_app()
        ready = {'enabled': True, 'pending': False, 'reason': None}
        for player, side, label in (('one', 'blue', 'Switch to Phoenix'), ('two', 'red', 'Switch to Diamond Sword')):
            app.render(dict(room, teamSwitch=ready, playerId=player))
            self.assertEqual((app.switch_button['text'], app.switch_button['state']), (label, 'normal'))
            with patch.object(app, 'call_action') as send:
                app.switch_button.invoke()
                send.assert_called_once_with('team', team=side, matchId='m1')

    def test_guard_a_switch_that_must_wait_says_why_and_sends_nothing(self):
        app, room = self.switch_app()
        for offer in ({'enabled': False, 'pending': False, 'reason': 'Wait 12s before switching teams again.'},
                      {'enabled': False, 'pending': True, 'reason': 'Switching teams…'},
                      {'enabled': 'yes', 'pending': False, 'reason': 'Unknown.'}):
            app.render(dict(room, teamSwitch=offer))
            self.assertEqual((app.switch_button['state'], app.switch_note['text']), ('disabled', offer['reason']))
            with patch.object(app, 'call_action') as send:
                app.switch_team()
                send.assert_not_called()

    def test_guard_the_pause_page_follows_the_same_offer(self):
        app, room = self.switch_app(embedded=True)
        ready = {'enabled': True, 'pending': False, 'reason': None}
        app.render(dict(room, teamSwitch=ready))
        app.show_team_switch()
        button, note = app.switch_panel
        self.assertTrue(app.switch_window._phoenix_panel.winfo_manager())
        self.assertEqual(button['text'], 'Switch to Phoenix')
        with patch.object(app, 'call_action') as send:
            button.invoke()
            send.assert_called_once_with('team', team='blue', matchId='m1')
        app.render(dict(room, teamSwitch=dict(ready, enabled=False, reason='The other team is full.')))
        self.assertEqual((button['state'], note['text']), ('disabled', 'The other team is full.'))
        app.show_team_switch()
        self.assertIs(app.switch_panel[0], button)
        app.hide_inline_panels()
        self.assertFalse(app.switch_window._phoenix_panel.winfo_manager())
        app.game_status, app.last_game_state = 'playing', {'role': 'player'}
        self.assertTrue(app.offers_team_switch())
        app.last_game_state = {'role': 'spectator'}
        self.assertFalse(app.offers_team_switch())
        app.last_game_state, app.game_status = {'role': 'player'}, 'idle'
        self.assertFalse(app.offers_team_switch())
        app.game_status = 'playing'
        app.render(room)
        self.assertFalse(app.offers_team_switch())

    def test_guard_the_leader_passes_the_lead_after_choosing_a_player(self):
        root = tk.Tk()
        root.attributes('-alpha', 0)
        lobby = FakeLobby()
        app = Desktop(root, lobby, lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 5
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.02)
            room = lobby.room
            app.render(room)
            self.assertFalse(app.pass_lead_button.winfo_manager())
            offered = dict(room, passLeadEnabled=True)
            app.choices_code = room['code']
            for phase in ('setup', 'starting', 'ready', 'ended'):
                app.render(dict(offered, phase=phase))
                self.assertEqual(app.pass_lead_button.winfo_manager(), 'grid', phase)
            self.assertEqual(app.choices_code, room['code'])
            with patch.object(app, 'call_action') as send, patch('desktop_launcher.ask_yes_no') as confirm:
                app.rosters[None].selection_set(0)
                app.pass_lead_selected()
                confirm.assert_not_called()
                app.rosters[None].selection_clear(0, 'end')
                app.rosters[None].selection_set(1)
                confirm.return_value = False
                app.pass_lead_selected()
                confirm.return_value = True
                confirm.side_effect = lambda *_, **__: setattr(app, 'room', dict(offered, players=room['players'][:1])) or True
                app.pass_lead_selected()
                send.assert_not_called()
                confirm.side_effect = None
                app.render(offered)
                app.rosters[None].selection_set(1)
                app.pass_lead_selected()
                send.assert_called_once_with('leader', playerId='two')
            followers = [dict(player, leader=player['id'] == 'two') for player in room['players']]
            app.render(dict(room, players=followers))
            self.assertFalse(app.pass_lead_button.winfo_manager())
            self.assertIsNone(app.choices_code)  # the lobby's settings are no longer this player's own
            app.status.set('')
            app.render(offered)
            self.assertEqual(app.status.get(), 'You are the lobby leader now.')
            self.assertIsNone(app.choices_code)
        finally:
            app.close()

    def test_private_grace_labels_and_owner_controls_follow_the_current_match(self):
        root = tk.Tk()
        root.attributes('-alpha', 0)
        lobby, game = FakeLobby(), FakeGame()
        app = Desktop(root, lobby, lambda _: game)
        try:
            # The startup capabilities request holds the controls busy until poll() delivers it; acting before
            # then depended on how long the first update took (failed on a fast CI runner, PR #431).
            end = time.monotonic() + 5
            while app.busy and time.monotonic() < end:
                root.update()
                time.sleep(.02)
            self.assertFalse(app.busy, 'The startup capabilities request did not complete.')
            room = lobby.room
            room.update(phase='ready', match={'id': 'a'*32, 'map': room['map'], 'status': 'ready',
                        'connectGrace': {'elapsedSeconds': 52, 'limitSeconds': 90,
                                         'players': {'one': 'inGame', 'two': 'waiting'}}})
            app.render(room)
            # Exercise this snapshot before the scheduled fake launcher poll
            # can replace it with a different room or start background work.
            self.assertFalse(app.controls_busy)
            self.assertIn('38 s left', app.grace_label.cget('text'))
            self.assertIn('Not connected yet', app.rosters[None].get(1))
            self.assertIn('In game', app.rosters[None].get(0))
            with patch.object(app, 'call_action') as send:
                app.grace_choice.current(3)
                app.change_grace()
                send.assert_called_once_with('connect-grace', matchId='a'*32, seconds=180)
                app.start_without.invoke()
                send.assert_called_with('connect-grace', matchId='a'*32, seconds=0)
            room['playerId'] = 'two'
            room['match']['connectGrace']['players']['two'] = 'loading'
            app.render(room)
            self.assertFalse(app.grace_controls.winfo_manager())
            self.assertIn('Loading', app.rosters[None].get(1))
            del room['match']['connectGrace']
            app.render(room)
            self.assertFalse(app.grace_row.winfo_manager())
            self.assertNotIn('Loading', app.rosters[None].get(1))
        finally:
            app.close()

    def test_roster_refresh_preserves_selected_player_and_scroll(self):
        root=tk.Tk();root.attributes('-alpha',0);root.geometry('850x650')
        lobby,game=FakeLobby(),FakeGame()
        lobby.room['players']=[{'id':str(i),'name':'Pilot '+str(i),'team':'blue' if i%2 else 'red','leader':i==0} for i in range(24)]
        lobby.room['playerId']='0'
        app=Desktop(root,lobby,lambda _:game)
        try:
            app.render(lobby.room);root.update()
            red = app.rosters['red']
            red.selection_set(10);red.see(10);root.update()
            before=red.yview()[0]
            updated=dict(lobby.room,players=list(reversed([dict(p) for p in lobby.room['players']])))
            app.render(updated);root.update()
            selected=red.curselection()
            self.assertEqual(len(selected),1)
            self.assertEqual(app.selected_player(),'20')
            self.assertAlmostEqual(red.yview()[0],before,delta=0.05)
            self.assertTrue(red.cget('yscrollcommand'))
            self.assertLess(app.rosters['blue'].winfo_rootx(), red.winfo_rootx())
        finally:
            app.close()

    def test_controls_fit_at_declared_minimum_window_size(self):
        root=tk.Tk();root.attributes('-alpha',0)
        lobby,game=FakeLobby(),FakeGame()
        caps = dict(matchRulesEnabled=True, matchLimitsEnabled=True, fallDamageEnabled=True, spectateEnabled=True,
                    matchRestartEnabled=True, waitForAllPlayersEnabled=True, speedCapsEnabled=True,
                    **{LOBBY_LOCK_RULES_ENABLED: True})
        lobby.capabilities = lambda: caps
        app=Desktop(root,lobby,lambda _:game)
        try:
            root.geometry('%dx%d' % root.minsize())
            lobby.room.update(blueSide='B', waitForAllPlayers=True, locked=True,
                              speedCaps=dict(light=0, medium=265, heavy=300),
                              weatherDefault=True, weather=None, boundaryDefault=None)
            app.caps = caps
            app.render(lobby.room)
            app.status.set('Community service connected.')
            root.update_idletasks();root.update()
            roster_bounds = app.rosters['blue'].winfo_geometry()
            status = app.room_status
            self.assertFalse(app.name_entry.winfo_ismapped())
            self.assertFalse(app.flag_toggle.winfo_ismapped())
            app.mutators_button.invoke()
            app.render(lobby.room)
            root.update()
            self.assertEqual(app.mutators_window.title(), 'Lobby mutators')
            self.assertEqual(app.rosters['blue'].winfo_geometry(), roster_bounds)
            app.mutators_button.invoke()
            self.assertEqual([widget for widget in root.winfo_children() if isinstance(widget, tk.Toplevel)],
                             [app.mutators_window])
            widgets=(app.entry_toggle, app.map_combo, app.side_combo,
                     *app.rosters.values(),app.blue_button,app.red_button,app.move_blue,app.move_red,
                     app.start_button,app.game_button,app.stop_button,app.reset_button,app.leave_button,status,
                     app.score_limit, app.match_minutes, app.flag_toggle, app.fall_toggle, app.bot_spinner,
                     *app.speed_inputs.values(), app.speed_apply,
                     app.capture_toggle, app.spectator_toggle, app.room_lock_toggle, app.wait_for_all_toggle,
                     app.weather_choice, app.boundary_choice, app.boundary_settings, app.rule_presets)
            self.assertGreaterEqual(status.winfo_height(),status.winfo_reqheight())
            for widget in widgets:
                self.assertTrue(widget.winfo_ismapped(), str(widget))
                window = widget.winfo_toplevel()
                parent=widget.master
                while True:
                    right_in_parent=widget.winfo_rootx()-parent.winfo_rootx()+widget.winfo_width()
                    bottom_in_parent=widget.winfo_rooty()-parent.winfo_rooty()+widget.winfo_height()
                    self.assertLessEqual(right_in_parent,parent.winfo_width(), str(widget))
                    self.assertLessEqual(bottom_in_parent,parent.winfo_height(), str(widget))
                    if parent is window:
                        break
                    parent=parent.master
            app.close_mutators()
            self.assertEqual(app.mutators_window.state(), 'withdrawn')
            app.mutators_button.invoke()
            self.assertTrue(app.wait_for_all_players.get())
            lobby.room['phase'] = 'ready'
            app.caps['matchRestartEnabled'] = True
            app.render(lobby.room)
            root.update()
            self.assertTrue(app.restart_button.winfo_ismapped())
            app.entry_toggle.invoke()
            root.update()
            self.assertTrue(app.name_entry.winfo_ismapped())
            app.entry_toggle.invoke()
            root.update()
            self.assertTrue(app.leave_button.winfo_ismapped())
            app.render(None)
            root.update()
            self.assertTrue(app.join_button.winfo_ismapped())
            self.assertFalse(app.mutators_button.winfo_ismapped())
            self.assertEqual(app.mutators_window.state(), 'withdrawn')
        finally:
            app.close()

    def test_expired_session_returns_to_lobby_entry(self):
        root=tk.Tk();root.withdraw()
        lobby,game=FakeLobby(),FakeGame()
        app=Desktop(root,lobby,lambda _:game)
        def wait(predicate):
            end=time.monotonic()+5
            while time.monotonic()<end:
                root.update()
                if predicate(): return
                time.sleep(.02)
            self.fail('Desktop operation did not complete')
        try:
            wait(lambda:not app.busy)
            app.name.set('One');app.lobby_create_button.invoke()
            wait(lambda:not app.busy and app.room is not None)
            def expired(*args,**kwargs): raise CommunityError('Lobby expired',code='lobby_missing')
            lobby.action=expired
            app.call_action('state')
            wait(lambda:not app.busy and app.room is None)
            self.assertEqual(str(app.lobby_create_button['state']),'normal')
            self.assertEqual(app.status.get(),'Lobby expired')
        finally:
            app.close()

    def test_lobby_controls_and_join_game(self):
        root=tk.Tk();root.withdraw()
        lobby,game=FakeLobby(),FakeGame()
        app=Desktop(root,lobby,lambda _:game)
        def wait(predicate):
            end=time.monotonic()+5
            while time.monotonic()<end:
                root.update()
                if predicate(): return
                time.sleep(.02)
            self.fail('Desktop operation did not complete')
        try:
            wait(lambda:not app.busy)
            app.name.set('One')
            app.lobby_create_button.invoke()
            wait(lambda:not app.busy and app.room is not None)
            self.assertEqual(lobby.calls[0],('create','One'))
            app.red_button.invoke()
            wait(lambda:not app.busy and app.players[0]['team']=='red')
            app.rosters[None].selection_set(0)
            app.move_blue.invoke()
            wait(lambda:not app.busy and app.players[1]['team']=='blue')
            app.call_action('map',map='Drydock')
            wait(lambda: not app.busy and app.map_choice_id(app.map_name.get()) == 'Drydock')
            app.start_button.invoke()
            wait(lambda:not app.busy and app.room['phase']=='ready')
            self.assertEqual(str(app.game_button['state']),'normal')
            app.game_button.invoke()
            wait(lambda:not app.busy and game.started)
        finally:
            app.close()
        self.assertTrue(game.stopped)


class StarterWindowPlacementTest(unittest.TestCase):
    """The Starter window comes back where the player left it, and always on a screen (#248, #142)."""
    PRIMARY = ((0, 0, 1920, 1040), True)  # a 1080p screen without its taskbar

    def tearDown(self):
        gc.collect()  # Tcl variables retain thread affinity after root.destroy().

    def saved(self, x, y, width=1100, height=700, maximized=False):
        return {'width': width, 'height': height, 'x': x, 'y': y, 'maximized': maximized}

    def test_geometry_strings_from_tk(self):
        from desktop_launcher import parse_geometry
        self.assertEqual(parse_geometry('1030x800+12+40'), (1030, 800, 12, 40))
        self.assertEqual(parse_geometry('1030x800+-1910+-8'), (1030, 800, -1910, -8))  # a monitor on the left
        for text in ('1030x800', '1030x800-10-20', 'wide', '', '1x1+0'):
            self.assertIsNone(parse_geometry(text), text)

    def test_saved_settings_are_validated(self):
        from desktop_launcher import parse_window_settings
        good = dict(format=1, width=1100, height=700, x=-1900, y=20, maximized=True)
        self.assertEqual(parse_window_settings(good), self.saved(-1900, 20, maximized=True))
        for bad in (None, [], dict(good, format=2), dict(good, width='1100'), dict(good, height=True),
                    dict(good, maximized=1), dict(good, width=0), dict(good, x=99999), {'format': 1}):
            self.assertIsNone(parse_window_settings(bad), bad)

    def test_first_launch_keeps_the_default(self):
        from desktop_launcher import window_placement
        self.assertIsNone(window_placement(None, [self.PRIMARY]))

    def test_window_on_screen_comes_back_unchanged(self):
        from desktop_launcher import window_placement
        self.assertEqual(window_placement(self.saved(200, 100), [self.PRIMARY]), (1100, 700, 200, 100))

    def test_wslg_restore_corrects_only_the_reported_shadow_offset(self):
        from desktop_launcher import finish_wslg_window_placement
        expected = (1090, 680, 90, 100)
        schedule = Mock()
        for observed in ('1090x680+90+100', '1090x680+12+18', '1100x680+58+68'):
            with self.subTest(observed=observed):
                root = Mock()
                root.geometry.return_value = observed
                finish_wslg_window_placement(root, expected, False, schedule)
                root.geometry.assert_called_once_with()
        root = Mock()
        root.geometry.return_value = '1090x680+58+68'
        finish_wslg_window_placement(root, expected, False, schedule)
        self.assertEqual(root.geometry.call_args_list, [unittest.mock.call(), unittest.mock.call('+122+132')])
        schedule.assert_not_called()

    def test_wslg_maximize_waits_for_a_corrected_move(self):
        from desktop_launcher import finish_wslg_window_placement
        root = Mock()
        root.geometry.return_value = '1090x680+58+68'
        schedule = Mock()
        with patch('desktop_launcher.maximize_window') as maximize:
            finish_wslg_window_placement(root, (1090, 680, 90, 100), True, schedule)
            schedule.assert_called_once_with(250, maximize, root)
            maximize.assert_not_called()
        self.assertEqual(root.geometry.call_args_list, [unittest.mock.call(), unittest.mock.call('+122+132')])

    def test_wslg_maximizes_immediately_when_no_move_is_needed(self):
        from desktop_launcher import finish_wslg_window_placement
        root = Mock()
        root.geometry.return_value = '1090x680+90+100'
        schedule = Mock()
        with patch('desktop_launcher.maximize_window') as maximize:
            finish_wslg_window_placement(root, (1090, 680, 90, 100), True, schedule)
            maximize.assert_called_once_with(root)
        schedule.assert_not_called()

    def test_backdrop_contains_the_logo_while_its_container_is_smaller(self):
        from desktop_launcher import PhoenixBackdrop
        root = tk.Tk()
        root.withdraw()
        try:
            label = tk.Label(root)
            logo = tk.PhotoImage(master=root, width=16, height=16)
            logo.put('#ff0000', to=(0, 0, 16, 16))
            backdrop = PhoenixBackdrop.__new__(PhoenixBackdrop)
            backdrop.root = root
            backdrop.layers = {label: (label, 0, logo)}
            backdrop.size = (10, 10)
            backdrop.rows = [b'\0' * 30 for _ in range(10)]
            backdrop.regions = {}
            with (patch.object(root, 'winfo_viewable', return_value=True),
                  patch.object(root, 'winfo_width', return_value=10),
                  patch.object(root, 'winfo_height', return_value=10),
                  patch.object(label, 'winfo_viewable', return_value=True),
                  patch.object(label, 'winfo_width', return_value=10),
                  patch.object(label, 'winfo_height', return_value=10),
                  patch.object(label, 'winfo_rootx', return_value=root.winfo_rootx()),
                  patch.object(label, 'winfo_rooty', return_value=root.winfo_rooty())):
                backdrop.paint()
            self.assertEqual(label._phoenix_photo.width(), 10)
            self.assertEqual(label._phoenix_photo.get(0, 0), (255, 0, 0))
        finally:
            root.destroy()

    def test_partly_visible_window_is_moved_fully_on_screen(self):
        from desktop_launcher import window_placement
        self.assertEqual(window_placement(self.saved(1500, 900), [self.PRIMARY]), (1100, 700, 820, 340))
        self.assertEqual(window_placement(self.saved(-300, -50), [self.PRIMARY]), (1100, 700, 0, 0))

    def test_window_on_an_unplugged_monitor_opens_centered_on_the_primary_screen(self):
        from desktop_launcher import window_placement
        second = ((1920, 0, 2560, 1400), False)
        on_second = self.saved(2400, 200, width=1600, height=1000)
        self.assertEqual(window_placement(on_second, [self.PRIMARY, second]), (1600, 1000, 2400, 200))
        self.assertEqual(window_placement(on_second, [self.PRIMARY]), (1030, 800, 445, 120))
        # The primary screen need not be listed first, and may sit right of a monitor at negative x.
        left = ((-1920, 0, 1920, 1040), False)
        self.assertEqual(window_placement(on_second, [left, ((0, 0, 1280, 984), True)]), (1030, 800, 125, 92))

    def test_size_fits_the_screen_but_not_below_the_minimum(self):
        from desktop_launcher import window_placement
        self.assertEqual(window_placement(self.saved(0, 0, width=3000, height=2000), [self.PRIMARY]),
                         (1920, 1040, 0, 0))
        self.assertEqual(window_placement(self.saved(10, 10, width=400, height=300), [self.PRIMARY]),
                         (850, 570, 10, 10))
        small = ((0, 0, 800, 560), True)  # smaller than the declared minimum: keep the minimum, top left
        self.assertEqual(window_placement(self.saved(10, 10), [small]), (850, 570, 0, 0))

    def test_settings_file_round_trip_and_corrupt_file(self):
        from desktop_launcher import read_window_settings, write_window_settings
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'nested' / 'starter-window.json'
            self.assertIsNone(read_window_settings(path))
            write_window_settings(path, (1100, 700, -1900, 20), True)
            self.assertEqual(read_window_settings(path), self.saved(-1900, 20, maximized=True))
            write_window_settings(path, None, False)  # nothing known yet: keep the last file
            self.assertEqual(read_window_settings(path)['x'], -1900)
            path.write_text('{not json', encoding='utf-8')
            self.assertIsNone(read_window_settings(path))

    def test_close_saves_the_normal_geometry_even_when_maximized(self):
        from desktop_launcher import read_window_settings, save_starter_window
        root = Mock(_starter_window_initialized=True, _starter_normal_geometry=(1100, 700, 40, 50))
        root.tk.call.return_value = 'win32'
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'starter-window.json'
            root.state.return_value = 'zoomed'
            save_starter_window(root, path)
            self.assertEqual(read_window_settings(path), self.saved(40, 50, maximized=True))
            root.state.return_value = 'normal'
            root.geometry.return_value = '900x600+5+6'
            save_starter_window(root, path)
            self.assertEqual(read_window_settings(path), self.saved(5, 6, width=900, height=600))

    def test_desktop_restores_the_saved_window_and_saves_it_on_close(self):
        from desktop_launcher import WINDOW_SETTINGS_FILE, read_window_settings, write_window_settings
        for maximized in (False, True):
            with (self.subTest(maximized=maximized), TemporaryDirectory() as profile,
                  patch('desktop_launcher.monitor_work_areas', return_value=[self.PRIMARY]),
                  patch('desktop_launcher.maximize_window') as maximize):
                path = Path(profile) / WINDOW_SETTINGS_FILE
                write_window_settings(path, (1100, 700, 40, 50), maximized)
                root = tk.Tk()
                root.withdraw()
                requested = patch.object(root, 'geometry', wraps=root.geometry).start()
                app = Desktop(root, FakeLobby(), lambda _: FakeGame(), name_settings_dir=profile)
                requested.assert_called_once_with('1100x700+40+50')  # a withdrawn window reports 1x1
                self.assertEqual(root.minsize(), (850, 570))
                self.assertEqual(maximize.called, maximized)
                app.close(keep_window=True)
                again = Desktop(root, FakeLobby(), lambda _: FakeGame(), name_settings_dir=profile)
                self.assertEqual(maximize.call_count, int(maximized))  # an in-process reuse does not move it
                self.assertEqual([c for c in requested.call_args_list if c.args], [unittest.mock.call('1100x700+40+50')])
                again.close()
                patch.stopall()
                self.assertEqual(read_window_settings(path), self.saved(40, 50))
                app.close_worker.join(5)
                again.close_worker.join(5)

    def test_desktop_first_launch_keeps_the_default_size_then_maximizes(self):
        with TemporaryDirectory() as profile, patch('desktop_launcher.maximize_window') as maximize:
            root = tk.Tk()
            root.withdraw()
            with patch.object(root, 'geometry', wraps=root.geometry) as requested:
                app = Desktop(root, FakeLobby(), lambda _: FakeGame(), name_settings_dir=profile)
            try:
                requested.assert_called_once_with('1030x800')
                maximize.assert_called_once_with(root)
            finally:
                app.close()
                app.close_worker.join(5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
