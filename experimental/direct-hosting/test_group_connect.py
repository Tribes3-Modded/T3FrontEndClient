"""The Starter finds the server group and logs in by key, with no coordinator (T3BackEndServer#205)."""
import json
import os
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE / 'src'), str(ROOT)]
import group_connect as gc  # noqa: E402
import player_identity as pi  # noqa: E402
import server_group as sg  # noqa: E402

GROUP_RAW = (ROOT / sg.PATH).read_bytes()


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

    def test_server_browser_refresh_uses_the_running_release_channel(self):
        import direct_client

        picker = Mock(loading=False, profile=self.cache)
        picker.desktop.closing = False
        servers = json.loads(GROUP_RAW)['servers']

        def immediate_thread(*, target, daemon):
            return Mock(start=target)

        with (patch('code_sets.running_release', return_value={'channel': 'test'}),
              patch.object(gc, 'load_group', return_value=servers) as load,
              patch.object(direct_client.threading, 'Thread', side_effect=immediate_thread),
              patch.object(direct_client, 'regional_servers') as coordinator):
            direct_client.RegionalServerPicker.refresh(picker)
            picker.desktop.access_messages.put.call_args.args[0]()
        load.assert_called_once_with(direct_client.ROOT, self.cache, channel='test')
        coordinator.assert_not_called()
        self.assertEqual(list(picker.render.call_args.args[0]), [servers[1]['server_id']])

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

    def test_failed_certificate_signins_show_guidance_without_invitation_picker(self):
        from direct_client import CommunityConnectionError, show_direct_starter

        cert_error = ssl.SSLCertVerificationError('certificate has expired')
        cert_error.verify_code = 10
        tls_failure = CommunityConnectionError('Could not securely contact the community lobby.')
        tls_failure.__cause__ = cert_error
        atlanta = json.loads(GROUP_RAW)['servers'][0]
        servers = [atlanta, dict(atlanta, id='atl2', name='Second production server')]
        for failures, certificate_only in (
            ([tls_failure, tls_failure], True),
            ([tls_failure, TimeoutError('network timeout')], False),
        ):
            with self.subTest(certificate_only=certificate_only):
                on_ready = Mock()
                with (patch.dict(os.environ, {'LOCALAPPDATA': str(self.cache)}),
                      patch('group_connect.load_group', return_value=servers),
                      patch('group_connect.player_seed', return_value=b'key'),
                      patch('group_connect.connect_listed', side_effect=failures) as sign_in,
                      patch('startup_paths.installation_options', return_value=(self.root, self.cache)),
                      patch('client_support.discover_game', return_value=self.root),
                      patch('direct_client.LocalHostSession', return_value=Mock(available=False)),
                      patch('tkinter.Tk'),
                      patch('tkinter.messagebox.showerror') as show_error,
                      patch('tkinter.filedialog.askopenfilename', return_value='') as ask_for_invite):
                    self.assertIsNone(show_direct_starter(self.root, on_ready=on_ready))
                self.assertEqual(sign_in.call_count, 2)
                on_ready.assert_called_once()
                if certificate_only:
                    ask_for_invite.assert_not_called()
                    show_error.assert_called_once()
                    self.assertIn('Sync now', show_error.call_args.args[1])
                else:
                    ask_for_invite.assert_called_once()
                    show_error.assert_not_called()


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
