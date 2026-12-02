"""The Starter finds the server group and logs in by key, with no coordinator (T3BackEndServer#205)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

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
