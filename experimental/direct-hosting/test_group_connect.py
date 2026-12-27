"""The Starter finds the server group and logs in by key, with no coordinator (T3BackEndServer#205)."""
import json
import os
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE / 'src'), str(ROOT)]
import group_connect as gc  # noqa: E402
import player_identity as pi  # noqa: E402
import server_group as sg  # noqa: E402

GROUP_RAW = (ROOT / sg.PATH).read_bytes()


class StartupPage(unittest.TestCase):
    def test_handoff_opens_each_existing_panel(self):
        from direct_client import open_startup_page

        for requested, expected in (('play', 'lobbies'), ('maps', 'maps'), ('armor', 'armor'),
                                    ('public', 'public'), ('ranked', 'pug'), ('stats', 'stats')):
            with self.subTest(page=requested):
                desktop = Mock()
                open_startup_page(desktop, requested)
                desktop.show_panel.assert_called_once_with(expected)
                desktop.show_connection_info_once.assert_not_called()

    def test_weapons_selects_the_weapon_tab_before_opening_armor(self):
        from direct_client import open_startup_page

        desktop = Mock()
        open_startup_page(desktop, 'weapons')
        self.assertEqual(desktop.mock_calls, [
            call.armor_panel.sections.select(desktop.armor_panel.weapons.panel),
            call.show_panel('armor'),
        ])

    def test_settings_about_and_default_use_the_existing_entry_points(self):
        from direct_client import open_startup_page

        desktop = Mock()
        open_startup_page(desktop, 'settings')
        open_startup_page(desktop, 'about')
        open_startup_page(desktop, None)
        desktop.show_settings.assert_called_once_with()
        desktop.show_connection_info.assert_called_once_with()
        desktop.show_connection_info_once.assert_called_once_with()

    def test_server_capabilities_control_ranked_and_public_pages(self):
        from direct_client import open_startup_page

        for page in ('public', 'ranked', 'stats'):
            with self.subTest(page=page):
                desktop = Mock(public_panel=None, pug_panel=None)
                open_startup_page(desktop, page)
                desktop.show_panel.assert_not_called()
                desktop.status.set.assert_called_once()


class PublicPlayDefault(unittest.TestCase):
    def setUp(self):
        from direct_client import PublicCTFPanel

        self.panel = PublicCTFPanel.__new__(PublicCTFPanel)
        self.desktop = self.panel.desktop = Mock(game=None, game_status='idle', current_panel='lobbies',
                                                 room=None, lobby_start=None, watch_id=None, play_entry_mode=None)
        self.desktop.public_panel = self.panel
        self.panel.lobby = Mock(public_only=False)
        self.panel.submit = Mock()

    def test_play_waits_for_seat_readback_then_opens_public(self):
        from direct_client import open_startup_page

        open_startup_page(self.desktop, 'play')
        self.desktop.show_panel.assert_called_once_with('lobbies')
        self.panel.submit.assert_called_once_with('poll', self.panel.lobby.public_state)
        self.panel.resolve_default_play({'rejoin': True, 'team': 'blue'})
        self.assertEqual(self.desktop.show_panel.call_args_list, [call('lobbies'), call('public')])
        self.assertFalse(self.panel.play_default_pending)

    def test_play_stays_in_lobbies_without_a_seat_or_with_an_offer(self):
        from direct_client import PUBLIC_QUEUE_FIELD

        for state in ({}, {'team': 'blue'}, {'rejoin': True},
                      {'rejoin': True, 'team': 'blue', PUBLIC_QUEUE_FIELD: {'state': 'offered'}}):
            with self.subTest(state=state):
                self.desktop.show_panel.reset_mock()
                self.panel.open_default_play()
                self.panel.resolve_default_play(state)
                self.desktop.show_panel.assert_called_once_with('lobbies')

    def test_play_respects_private_membership_and_explicit_navigation(self):
        from direct_client import open_startup_page

        self.panel.open_default_play()
        self.desktop.room = {'id': 'private'}
        self.panel.resolve_default_play({'rejoin': True, 'team': 'red'})
        self.desktop.show_panel.assert_called_once_with('lobbies')
        self.desktop.room = None
        self.desktop.show_panel.reset_mock()
        self.panel.open_default_play()
        open_startup_page(self.desktop, 'maps')
        self.panel.resolve_default_play({'rejoin': True, 'team': 'red'})
        self.assertEqual(self.desktop.show_panel.call_args_list, [call('lobbies'), call('maps')])
        self.desktop.show_panel.reset_mock()
        self.panel.submit.reset_mock()
        self.desktop.play_entry_mode = 'code'
        open_startup_page(self.desktop, 'play')
        self.desktop.show_panel.assert_called_once_with('lobbies')
        self.panel.submit.assert_not_called()

    def test_play_with_active_public_game_opens_public_immediately(self):
        self.desktop.game_status = 'playing'
        self.desktop.game = Mock(role='public')
        self.panel.open_default_play()
        self.desktop.show_panel.assert_called_once_with('public')
        self.panel.submit.assert_not_called()


class LobbyPing(unittest.TestCase):
    def test_samples_the_pinned_tcp_endpoint_and_caches_timeouts(self):
        from threading import RLock
        from direct_client import DirectClient

        lobby = DirectClient.__new__(DirectClient)
        lobby.lock = RLock()
        lobby.server_address, lobby.port = '127.0.0.1', 18443
        lobby.test_source = '127.0.0.2'
        lobby._lobby_ping_sample = None

        with (patch('direct_client.socket.create_connection') as connect,
              patch('direct_client.time.monotonic', side_effect=[100, 101, 116, 117]),
              patch('direct_client.time.perf_counter', side_effect=[1, 1.068, 2])):
            self.assertEqual(lobby.lobby_ping_ms(), 68)
            self.assertEqual(lobby.lobby_ping_ms(), 68)
            connect.assert_called_once_with(('127.0.0.1', 18443), timeout=1,
                                            source_address=('127.0.0.2', 0))
            connect.side_effect = TimeoutError
            self.assertIsNone(lobby.lobby_ping_ms())
            self.assertIsNone(lobby.lobby_ping_ms())
            self.assertEqual(connect.call_count, 2)


class LoadGroup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root, self.cache = Path(self.temp.name) / 'package', Path(self.temp.name) / 'profile'
        (self.root / 'servers').mkdir(parents=True)
        (self.root / sg.PATH).write_bytes(GROUP_RAW)

    def tearDown(self):
        self.temp.cleanup()

    def test_refreshed_copy_is_used_and_kept(self):
        fresh = json.loads(GROUP_RAW)
        fresh['servers'][0]['name'] = 'Atlanta (renamed)'
        raw = json.dumps(fresh).encode()
        servers = gc.load_group(self.root, self.cache, fetch=lambda url, limit: raw)
        self.assertEqual(servers[0]['name'], 'Atlanta (renamed)')
        offline = gc.load_group(self.root, self.cache, fetch=lambda url, limit: (_ for _ in ()).throw(OSError()))
        self.assertEqual(offline[0]['name'], 'Atlanta (renamed)')  # last good copy, not the older built-in one

    def test_offline_first_start_uses_the_built_in_list(self):
        def down(url, limit):
            raise OSError('store down')
        self.assertEqual([s['id'] for s in gc.load_group(self.root, self.cache, fetch=down)], ['atl1', 'gameserver01'])

    def test_release_channels_use_different_refresh_addresses_and_caches(self):
        production = json.loads(GROUP_RAW)
        test = json.loads(GROUP_RAW)
        test['servers'][1]['name'] = 'Development Host'
        test['servers'][1]['id'] = 'dev-host'
        test_url = production['refresh'].rsplit('/', 1)[0] + '/server-group-test.json'
        fetch = Mock(side_effect=lambda url, _: json.dumps(
            {production['refresh']: production, test_url: test}[url]).encode())

        dev = gc.load_group(self.root, self.cache, channel='test', fetch=fetch)
        stable = gc.load_group(self.root, self.cache, channel='stable', fetch=fetch)
        self.assertEqual([server['id'] for server in gc.channel_servers(dev, 'test')], ['dev-host'])
        self.assertEqual(stable, production['servers'])
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [test_url, production['refresh']])

        fetch.side_effect = OSError('store down')
        self.assertEqual(gc.load_group(self.root, self.cache, channel='test', fetch=fetch), dev)
        self.assertEqual(gc.load_group(self.root, self.cache, channel='stable', fetch=fetch), stable)

    def test_test_refresh_uses_embedded_list_on_first_start_with_stable_cache(self):
        old = json.loads(GROUP_RAW)
        old['servers'][1]['name'] = 'Stale production cache'
        self.cache.mkdir()
        (self.cache / gc.CACHE).write_text(json.dumps(old), encoding='utf-8')
        fetch = Mock(side_effect=OSError('test mirror not published yet'))
        servers = gc.load_group(self.root, self.cache, channel='test', fetch=fetch)
        self.assertEqual(servers, json.loads(GROUP_RAW)['servers'])
        self.assertTrue(fetch.call_args.args[0].endswith('/server-group-test.json'))

    def test_legacy_profile_copies_require_an_explicit_beta_choice(self):
        edited = json.loads(GROUP_RAW)
        edited['refresh'] = 'https://example.invalid/private-directory.json'
        edited['servers'][1]['name'] = 'Local development host'
        raw = json.dumps(edited)
        self.cache.mkdir()
        for name in ('server-group.json', 'server-group-test.json'):
            (self.cache / name).write_text(raw, encoding='utf-8')
        fetch = Mock(side_effect=OSError('offline'))
        published = json.loads(GROUP_RAW)
        self.assertEqual(gc.list_directory(self.root, self.cache, channel='test', fetch=fetch),
                         (published['servers'], ''))
        self.assertTrue(fetch.call_args.args[0].endswith('/server-group-test.json'))
        path = self.cache / 'server-group-test.json'
        gc.set_local_list(self.cache, path)
        fetch.reset_mock()
        self.assertEqual(gc.list_directory(self.root, self.cache, channel='test', fetch=fetch),
                         ([edited['servers'][1]], 'Local server list'))
        fetch.assert_not_called()
        self.assertEqual(gc.list_directory(self.root, self.cache, channel='stable', fetch=fetch),
                         (published['servers'], ''))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], gc.candidates(published['refresh']))
        gc.set_local_list(self.cache, None)
        self.assertEqual(gc.list_directory(self.root, self.cache, channel='test', fetch=fetch),
                         (published['servers'], ''))

    def test_unreadable_local_list_restores_the_published_directory(self):
        edited = json.loads(GROUP_RAW)
        path = self.root / 'local-directory.json'
        path.write_text(json.dumps(edited), encoding='utf-8')
        gc.set_local_list(self.cache, path)
        path.write_text('unreadable json', encoding='utf-8')
        servers, notice = gc.list_directory(self.root, self.cache, channel='test',
                                            fetch=Mock(side_effect=OSError('offline')))
        self.assertEqual(servers, edited['servers'])
        self.assertEqual(notice, 'Could not read the local server list. Using the published list.')
        with self.assertRaises(ValueError):
            gc.set_local_list(self.cache, path)
        self.assertEqual(gc.local_list_path(self.cache), path.resolve())

    def test_beta_settings_choose_and_clear_a_file(self):
        import tkinter as tk
        from direct_client import RegionalServerPicker

        try:
            window = tk.Tk()
        except tk.TclError:
            self.skipTest('no display')
        self.addCleanup(window.destroy)
        window.withdraw()
        launcher = Mock()
        launcher.label.side_effect = lambda parent, text, *_args, **_kwargs: tk.Label(parent, text=text)
        launcher.button.side_effect = lambda parent, text, command, *_args: tk.Button(
            parent, text=text, command=command)
        picker = Mock(desktop=launcher, profile=self.cache, loading=False)
        path = self.root / 'local.json'
        path.write_bytes(GROUP_RAW)
        with patch('release_channel.current', return_value='stable'):
            RegionalServerPicker.add_local_list_setting(picker, window)
        self.assertEqual(window.winfo_children(), [])

        with patch('release_channel.current', return_value='test'):
            RegionalServerPicker.add_local_list_setting(picker, window)
        frame = next(widget for widget in window.winfo_children()
                     if isinstance(widget, tk.Frame) and widget.winfo_children())
        choose, reset = frame.winfo_children()
        self.assertEqual(reset.cget('state'), 'disabled')
        with patch('tkinter.filedialog.askopenfilename', return_value=str(path)):
            choose.invoke()
        self.assertEqual(gc.local_list_path(self.cache), path.resolve())
        self.assertEqual(reset.cget('state'), 'normal')
        reset.invoke()
        self.assertIsNone(gc.local_list_path(self.cache))
        self.assertEqual(reset.cget('state'), 'disabled')
        self.assertEqual(picker.refresh.call_count, 2)

    def test_server_browser_refresh_uses_the_running_release_channel(self):
        import direct_client

        picker = Mock(loading=False, profile=self.cache, refresh_requested=False)
        picker.desktop.closing = False
        servers = json.loads(GROUP_RAW)['servers']

        def immediate_thread(*, target, daemon):
            return Mock(start=target)

        with (patch('code_sets.running_release', return_value={'channel': 'test'}),
              patch.object(gc, 'list_directory', return_value=(servers, 'Local server list')) as load,
              patch.object(direct_client.threading, 'Thread', side_effect=immediate_thread),
              patch.object(direct_client, 'regional_servers') as coordinator):
            direct_client.RegionalServerPicker.refresh(picker)
            picker.desktop.access_messages.put.call_args.args[0]()
        load.assert_called_once_with(direct_client.ROOT, self.cache, channel='test')
        coordinator.assert_not_called()
        self.assertEqual(list(picker.render.call_args.args[0]), [servers[1]['server_id']])
        picker.show_notice.assert_called_once_with('Local server list')

    def test_a_bad_or_foreign_refresh_is_ignored(self):
        for raw in (b'not json', json.dumps(dict(json.loads(GROUP_RAW), group='someone-else')).encode()):
            with self.subTest(raw=raw[:12]):
                servers = gc.load_group(self.root, self.cache, fetch=lambda url, limit, r=raw: r)
                self.assertEqual(servers[0]['name'], 'Atlanta')

    def test_rows_and_default(self):
        servers = json.loads(GROUP_RAW)['servers']
        rows = gc.server_rows(servers)
        atl1 = next(row for sid, row in rows.items() if row[2]['hostname'] == 'atl1.phoenixrises.gg')
        self.assertEqual((atl1[0], atl1[2]['first_udp_port'], atl1[3]), ('Atlanta', 18000, True))
        self.assertIn('(test)', next(row[0] for row in rows.values() if 'duckdns' in row[2]['hostname']))
        self.assertEqual(gc.default_server(servers)['id'], 'atl1')

    def test_each_channel_uses_only_its_own_servers(self):
        servers = json.loads(GROUP_RAW)['servers']
        self.assertEqual([s['id'] for s in gc.login_order(servers, 'stable')], ['atl1'])
        self.assertEqual([s['id'] for s in gc.login_order(servers, 'test')], ['gameserver01'])
        self.assertEqual(gc.default_server(servers, 'test')['id'], 'gameserver01')
        self.assertEqual([s['id'] for s in gc.channel_servers(servers, 'test')], ['gameserver01'])
        extra = dict(servers[0], id='atl2', name='Atlanta 2')
        self.assertEqual([s['id'] for s in gc.login_order([extra] + servers, 'stable')],
                         ['atl1', 'atl2'])  # the default production server first, then the next production one

    def test_reconnect_prefers_the_requested_host_only_within_the_release_channel(self):
        atlanta, gameserver = json.loads(GROUP_RAW)['servers']
        tokyo = dict(gameserver, id='nrt1', server_id='b' * 64)
        servers = [atlanta, gameserver, tokyo]
        self.assertEqual(gc.login_order(servers, 'test', reconnect_server=tokyo['server_id']),
                         [tokyo, gameserver])
        self.assertEqual(gc.login_order(servers, 'stable', reconnect_server=tokyo['server_id']), [atlanta])
        self.assertEqual(gc.login_order(servers, 'test', reconnect_server='f' * 64), [gameserver, tokyo])

    def test_release_restart_reconnects_once_to_the_host_that_requested_it(self):
        from code_sets import needed_code_set, running_release, server_release
        from direct_client import preferred_group_lobby
        from release_contract import RELEASE_FILE, release_file
        from release_installs import RECONNECT_SERVER_ENV, launch_install

        atlanta, gameserver = json.loads(GROUP_RAW)['servers']
        tokyo = dict(gameserver, id='nrt1', server_id='b' * 64, hostname='tokyo.example.com',
                     name='Tokyo', region='Japan')
        (self.root / RELEASE_FILE).write_bytes(release_file('test', '2026.12.01.002'))
        (self.root / 'python').mkdir()
        (self.root / 'python/pythonw.exe').touch()
        (self.root / 'clan_wars_windows.pyw').touch()
        start = Mock()
        launch_install(self.root, reconnect_server=tokyo['server_id'], popen=start)
        inherited = start.call_args.kwargs['env'][RECONNECT_SERVER_ENV]
        running = running_release(self.root)
        other = dict(running, version='2026.12.01.004', client='test-v2026.12.01.004')

        def fake_client(connection, **kwargs):
            release = running if connection['hostname'] == tokyo['hostname'] else other
            return Mock(capabilities=Mock(return_value={'release': release}))

        with (patch.dict(os.environ, {RECONNECT_SERVER_ENV: inherited}),
              patch('group_connect.load_group', return_value=[atlanta, gameserver, tokyo]) as load,
              patch('group_connect.player_seed', return_value=b'key'),
              patch('group_connect.connect_listed', side_effect=lambda endpoint, *args, **kw: endpoint),
              patch('direct_client.DirectClient', side_effect=fake_client)):
            lobby, selected = preferred_group_lobby(self.root)
            self.assertEqual(load.call_args.kwargs['channel'], 'test')
            self.assertEqual(selected[0], tokyo['server_id'])
            self.assertIsNone(needed_code_set(running, server_release(lobby.capabilities())))
            self.assertNotIn(RECONNECT_SERVER_ENV, os.environ)

            lobby, selected = preferred_group_lobby(self.root)
            self.assertEqual(selected[0], gameserver['server_id'])
            self.assertEqual(needed_code_set(running, server_release(lobby.capabilities())), other['client'])

    def failed_start(self, failures, *, choices=(('quit', None),), local_available=False, invitation='',
                     offline=None):
        from direct_client import show_direct_starter
        atlanta = json.loads(GROUP_RAW)['servers'][0]
        servers = [atlanta, dict(atlanta, id='atl2', name='Second production server', region='US Central')]
        on_ready = Mock()
        with (patch.dict(os.environ, {'LOCALAPPDATA': str(self.cache)}),
              patch('group_connect.load_group', return_value=servers),
              patch('group_connect.player_seed', return_value=b'key'),
              patch('group_connect.connect_listed', side_effect=failures) as sign_in,
              patch('startup_paths.installation_options', return_value=(self.root, self.cache)),
              patch('client_support.discover_game', return_value=self.root),
              patch('direct_client.LocalHostSession', return_value=Mock(available=local_available)),
              patch('direct_client.OfflineLobby', side_effect=offline) as offline_lobby,
              patch('direct_client.ask_after_connect_failure', side_effect=list(choices)) as ask,
              patch('tkinter.Tk'),
              patch('tkinter.messagebox.showerror') as show_error,
              patch('tkinter.filedialog.askopenfilename', return_value=invitation) as ask_for_invite):
            self.assertIsNone(show_direct_starter(self.root, on_ready=on_ready))
        self.assertEqual(sign_in.call_count, 2)
        on_ready.assert_called_once()
        return ask, ask_for_invite, show_error, offline_lobby

    def test_failed_signins_explain_the_problem_instead_of_opening_the_invitation_picker(self):
        from direct_client import CommunityConnectionError

        def wrapped(cause):
            failure = CommunityConnectionError('Could not securely contact the community lobby.')
            failure.__cause__ = cause
            return failure
        cert_error = ssl.SSLCertVerificationError('certificate has expired')
        cert_error.verify_code = 10
        for failures, reason in (
            ([wrapped(cert_error), wrapped(cert_error)], 'certificate'),
            ([wrapped(cert_error), wrapped(TimeoutError('timed out connecting to 64.177.62.21'))], 'timeout'),
            ([wrapped(ConnectionRefusedError()), wrapped(ConnectionRefusedError())], 'refused'),
        ):
            with self.subTest(reason=reason):
                ask, ask_for_invite, show_error, _offline = self.failed_start(failures)
                ask_for_invite.assert_not_called()  # #249: never opened on its own
                show_error.assert_not_called()
                report = ask.call_args.args[1]
                self.assertEqual(report.reason, reason)
                self.assertEqual([attempt[0] for attempt in report.attempts], ['Atlanta', 'Second production server'])
                if reason == 'certificate':  # the #196 guidance comes first
                    self.assertEqual(report.advice()[0], report.certificate_help)
                log = Path(ask.call_args.kwargs['log_path'])
                self.assertEqual(log.parent, self.cache / 'Tribes3DirectStarter' / 'logs')
                text = log.read_text(encoding='utf-8')
                self.assertIn('Atlanta (US East)', text)
                self.assertIn(f'Reason: {reason}', text)
                self.assertNotIn('64.177.62.21', text)

    def test_the_invitation_picker_opens_only_when_the_player_asks_and_cancel_goes_back(self):
        timeout = TimeoutError('timed out')
        ask, ask_for_invite, _show_error, _offline = self.failed_start(
            [timeout, timeout], choices=[('invitation', None), ('quit', None)])
        ask_for_invite.assert_called_once()
        self.assertEqual(ask.call_count, 2)  # a canceled picker returns to the explanation, not a dead end

    def test_quit_with_local_play_available_exits_and_play_offline_uses_local_play(self):
        timeout = TimeoutError('timed out')
        ask, _invite, _error, offline = self.failed_start([timeout, timeout], local_available=True)
        self.assertTrue(ask.call_args.kwargs['local_available'])
        offline.assert_not_called()  # Quit means quit, even when Local Play could start
        with self.assertRaises(SystemExit):  # Play offline goes on to the Starter window with Local Play
            self.failed_start([timeout, timeout], choices=[('offline', None)], local_available=True,
                              offline=SystemExit)

    def test_retry_signs_in_again_with_a_fresh_report(self):
        from direct_client import ConnectReport, recover_from_connect_failure
        lobby = Mock()

        def ask(parent, report, *, retry, **kwargs):
            return 'connected', retry(ConnectReport())
        with (patch('direct_client.preferred_group_lobby', return_value=(lobby, ('id', 'Atlanta (US East)'))) as login,
              patch('direct_client.ask_after_connect_failure', side_effect=ask)):
            outcome = recover_from_connect_failure(None, ConnectReport(), root=self.root, profile=self.cache,
                                                   saved=self.cache / 'connection.json', local_available=False)
        self.assertEqual(outcome, ('connected', (lobby, ('id', 'Atlanta (US East)'))))
        self.assertEqual(login.call_args.kwargs['profile'], self.cache)
        self.assertIsInstance(login.call_args.kwargs['report'], ConnectReport)


class ConnectFailureReport(unittest.TestCase):
    """The plain-language explanation and log shown when the Starter cannot reach a server (#249)."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.profile = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_reasons_look_through_the_lobby_error_to_its_cause(self):
        import socket
        from direct_client import CommunityConnectionError, CommunityError, connect_failure_reason

        def wrapped(cause):
            failure = CommunityConnectionError('Could not securely contact the community lobby.')
            failure.__cause__ = cause
            return failure
        cases = {
            'timeout': wrapped(socket.timeout('timed out')),
            'refused': wrapped(ConnectionRefusedError(10061, 'refused')),
            'dropped': wrapped(ConnectionResetError()),
            'dns': wrapped(socket.gaierror(11001, 'getaddrinfo failed')),
            'certificate': wrapped(ssl.SSLCertVerificationError('unable to get local issuer certificate')),
            'secure': wrapped(ssl.SSLError('wrong version number')),
            'network': wrapped(OSError(10051, 'network is unreachable')),
            'rejected': CommunityError('The server did not accept this player.'),
            'server_error': CommunityError('Lobby request failed.'),
            'no_list': OSError('The server list is unavailable. Check your connection and try again.'),
            'unknown': wrapped(OSError('something else')),
        }
        for reason, error in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(connect_failure_reason(error), reason)

    def test_summary_names_the_servers_tried_and_the_most_common_reason(self):
        from direct_client import ConnectReport
        report = ConnectReport()
        self.assertEqual((report.reason, report.headline()), ('no_servers', "Can't find a server"))
        for name in ('Atlanta', 'Palo Alto'):
            report.add({'name': name, 'region': 'US', 'hostname': 'example.test', 'https_port': 1}, TimeoutError())
        report.add({'name': 'Tokyo'}, ConnectionRefusedError())
        self.assertEqual((report.reason, report.headline()), ('timeout', "Can't reach the server"))
        self.assertIn('all 3 servers for this release (Atlanta, Palo Alto and Tokyo)', report.summary())
        self.assertTrue(any('Play offline' in step for step in report.advice(local_available=True)))
        self.assertFalse(any('Play offline' in step for step in report.advice(local_available=False)))
        self.assertTrue(any('Open log' in step for step in report.advice()))

    def test_log_keeps_addresses_tokens_and_the_user_folder_out(self):
        from direct_client import ConnectReport, scrub_log_text
        token = 'Q' * 43
        home = str(Path.home())
        text = scrub_log_text(f'to 10.1.2.3 and fe80:0:0:0:1:2:3:4 with {token} at {home}')
        for secret in ('10.1.2.3', 'fe80', token, home):
            self.assertNotIn(secret, text)
        report = ConnectReport('test')
        report.add({'name': 'GameServer01', 'hostname': 'host.example', 'https_port': 443, 'address': '192.0.2.7',
                    'server_id': 'f' * 64}, TimeoutError(f'access_token={token} from 192.0.2.7'))
        log = report.write(self.profile, starter='Dev build 2026.12.04.001').read_text(encoding='utf-8')
        self.assertIn('Release channel: test', log)
        self.assertIn('GameServer01, host.example:443', log)
        for secret in ('192.0.2.7', token, 'f' * 64):
            self.assertNotIn(secret, log)

    def test_old_logs_are_pruned_to_the_newest_few(self):
        from direct_client import CONNECT_LOG_KEEP, ConnectReport
        report = ConnectReport()
        paths = [report.write(self.profile) for _ in range(CONNECT_LOG_KEEP + 3)]
        kept = sorted((self.profile / 'logs').glob('connect-*.log'))
        self.assertEqual(len(kept), CONNECT_LOG_KEEP)
        self.assertEqual(kept[-1], paths[-1])

    def test_certificate_steps_follow_the_platform(self):
        from direct_client import ConnectReport
        error = ssl.SSLCertVerificationError('certificate has expired')
        error.verify_code = 10
        for platform, expected in (('win32', 'Sync now'), ('linux', 'ca-certificates')):
            with self.subTest(platform=platform), patch('sys.platform', platform):
                report = ConnectReport()
                report.add({'name': 'Atlanta'}, error)
                self.assertIn(expected, report.advice()[0])

    def test_retry_waits_longer_each_time(self):
        from direct_client import connect_retry_delay
        self.assertEqual([connect_retry_delay(n) for n in range(1, 8)], [3, 6, 12, 24, 30, 30, 30])

    def test_window_builds_with_the_phoenix_artwork(self):
        for invitation in (True, False):
            with self.subTest(invitation=invitation):
                texts = self.build_window(invitation=invitation)
                self.assertEqual(any('invitation file' in text for text in texts), invitation)

    def build_window(self, *, invitation):
        import tkinter as tk
        from direct_client import ConnectReport, ask_after_connect_failure
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest('no display')
        root.withdraw()
        seen = {}
        try:
            report = ConnectReport()
            report.add({'name': 'Atlanta', 'region': 'US East'}, TimeoutError())

            def texts(widget):
                own = [str(widget.cget('text'))] if 'text' in widget.keys() else []
                return own + [text for child in widget.winfo_children() for text in texts(child)]

            def close():
                window = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)][0]
                seen['images'] = len(window._phoenix_images)
                seen['texts'] = texts(window)
                window.destroy()
            root.after(300, close)
            choice = ask_after_connect_failure(root, report, local_available=True, retry=Mock(),
                                               log_path=self.profile / 'connect.log', invitation=invitation)
        finally:
            root.destroy()
        self.assertEqual(choice, ('quit', None))
        self.assertEqual(seen['images'], 2)  # the window icon and the emblem
        return seen['texts']


class FakeServer:
    """A host's enrollment route answering with player_logins' rules, in memory."""

    def __init__(self, authority):
        self.authority, self.challenges = authority, set()

    def __call__(self, settings, ssl_context=None):
        server = self

        class Client:
            def _request(self, route, data, use_lobby_token=True):
                if set(data) == {'playerChallenge'}:
                    challenge = pi.new_challenge()
                    server.challenges.add(challenge)
                    return {'challenge': challenge}
                server.challenges.remove(data['challenge'])
                player = pi.check_login(data, server.authority, data['challenge'])
                return {'registered': True, 'device_id': 1, 'access_token': 'A' * 43, 'player_id': player}

            def close(self):
                pass
        return Client()


class ConnectUnlisted(unittest.TestCase):
    release = dict(channel='test', version='2026.12.11.001', client='test-v2026.12.11.001')
    link = 'phoenix-test://dev.example.org:8443/' + 'f'*32

    def connect(self, **change):
        from direct_client import DirectClient, UnlistedConnection
        from community_transport import CommunityError
        challenge = pi.new_challenge()
        offer = dict(hostId='f'*32, release=self.release, address='8.8.8.8', firstPort=18000, lastPort=18001)
        offer.update(change)
        client = Mock()
        client.return_value._request.side_effect = [
            dict(challenge=challenge, directJoin=offer), dict(registered=True, access_token='A'*43)]
        with tempfile.TemporaryDirectory() as temp, patch('code_sets.running_release', return_value=self.release), \
                patch('socket.gethostbyname', return_value='8.8.8.8'), patch.object(gc, 'player_seed', return_value=b'a'*32):
            if change:
                with self.assertRaises((CommunityError, ValueError)):
                    gc.connect_unlisted(self.link, ROOT, temp, client=client)
                self.assertEqual(client.return_value._request.call_count, 1)
                return
            connection = gc.connect_unlisted(self.link, ROOT, temp, client=client)
            self.assertEqual(list(Path(temp).iterdir()), [])
            self.assertIsInstance(connection, UnlistedConnection)
            self.assertEqual(connection['last_udp_port'], 18001)
            first, signed = client.return_value._request.call_args_list
            self.assertEqual(first.args[1], dict(directJoin=dict(hostId='f'*32, client=self.release['client'])))
            pi.check_login(signed.args[1], 'dev.example.org:8443', challenge)
            lobby = DirectClient(connection)
            try:
                self.assertIsInstance(lobby.connection, UnlistedConnection)
                for caps in ({}, dict(release=self.release, careerStats=1)):
                    with self.assertRaises(CommunityError):
                        lobby.apply_direct_capabilities(caps)
                lobby.apply_direct_capabilities(dict(release=self.release))
                for extra in (dict(port=18002), dict(port=18000, communityHost=True)):
                    with self.assertRaisesRegex(CommunityError, 'endpoint differs|cannot redirect'):
                        lobby._validated_target(dict(address='8.8.8.8', **extra), 'Pilot')
            finally:
                lobby.close()

    def test_failure_screen_can_connect_without_a_directory_or_saved_file(self):
        import direct_client as dc
        lobby, selected = Mock(), ('unlisted:example.org:443', 'Unlisted · example.org:443')
        with (tempfile.TemporaryDirectory() as folder,
              patch.object(dc, 'ask_after_connect_failure', return_value=('direct', None)),
              patch.object(dc, 'ask_dev_link', return_value=self.link),
              patch.object(dc, 'dev_link_lobby', return_value=(lobby, selected, {})) as connect):
            result = dc.recover_from_connect_failure(None, dc.ConnectReport('test'), root=ROOT,
                                                     profile=folder, saved=None, local_available=False)
            self.assertEqual(result, ('connected', (lobby, selected)))
            connect.assert_called_once()

    def test_direct_login_keeps_exact_range_and_authority(self):
        self.connect()

    def test_bad_offers_never_receive_a_signature(self):
        for change in (dict(hostId='b'*32), dict(release={}), dict(address='1.1.1.1'),
                       dict(firstPort=80), dict(lastPort=18020), dict(lastPort=True)):
            with self.subTest(change=change):
                self.connect(**change)

    def test_stable_missing_release_and_invalid_links_fail_before_dns(self):
        with patch('socket.gethostbyname') as resolve:
            for release in (None, dict(channel='stable'), self.release):
                with patch('code_sets.running_release', return_value=release):
                    for link in ('dev.example.org', self.link + '?token=x', self.link.replace('8443','99999'),
                                 self.link.replace('dev.', 'user@dev.'), self.link[:-1]):
                        with self.assertRaises(ValueError):
                            gc.connect_unlisted(link, ROOT, ROOT)
                    if release != self.release:
                        with self.assertRaises(ValueError):
                            gc.connect_unlisted(self.link, ROOT, ROOT)
            resolve.assert_not_called()


class ConnectListed(unittest.TestCase):
    def test_key_login_returns_a_connection(self):
        servers = json.loads(GROUP_RAW)['servers']
        target = gc.endpoint(next(s for s in servers if s['id'] == 'atl1'))
        connection = gc.connect_listed(target, b'\x09' * 32, client=FakeServer('atl1.phoenixrises.gg:18443'))
        self.assertEqual((connection['hostname'], connection['access_token']), ('atl1.phoenixrises.gg', 'A' * 43))

    def test_a_server_at_another_address_rejects_the_signature(self):
        servers = json.loads(GROUP_RAW)['servers']
        target = gc.endpoint(next(s for s in servers if s['id'] == 'atl1'))
        with self.assertRaises(ValueError):
            gc.connect_listed(target, b'\x09' * 32, client=FakeServer('impostor.example:18443'))


if __name__ == '__main__':
    unittest.main()
