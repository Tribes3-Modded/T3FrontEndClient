import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent / 'src'))
from community_transport import CommunityError
from direct_client import (CLAN_WARS_COORDINATOR, CLAN_WARS_DEFAULT_SERVER, DirectClient, ENROLL_ROUTE,
                           ClusterLobbyBrowser, OpenLobbySnapshot, RegionalServerPicker, connect_regional, main,
                           preferred_regional_lobby, regional_server_rows)


class CommunityHostTargetTests(unittest.TestCase):
    def setUp(self):
        self.client = DirectClient(dict(format=1, hostname='clanwars.example.com', public_address='8.8.8.8',
                                        https_port=18443, first_udp_port=18443, last_udp_port=18447,
                                        access_token='a' * 43))
        self.addCleanup(self.client.close)
        self.target = dict(id='b' * 32, address='1.1.1.1', port=19043, map='HighOctane2026',
                           contentHash='c' * 64, communityHost=True,
                           udpGrant=dict(id='d' * 32, key='e' * 64, matchId='b' * 32,
                                         expires=int(time.time()) + 60, port=19043))

    def test_regional_directory_filters_expired_unsupported_and_nonpublic_endpoints(self):
        now = 100
        base = dict(server_id='a'*64, name='Atlanta', region='US East', hostname='atl.example.com',
                    address='1.1.1.1', port=18443, protocol=1, mode='regional', expires_at=150,
                    private_enrollment={'first_udp_port':18000,'last_udp_port':18004})
        rows = [base, dict(base, server_id='b'*64, expires_at=99),
                dict(base, server_id='c'*64, protocol=2), dict(base, server_id='d'*64, address='127.0.0.1')]
        result = regional_server_rows({'format':1,'listings':[{'payload':row} for row in rows]}, now)
        self.assertEqual(list(result),['a'*64])
        self.assertEqual(result['a'*64][2]['first_udp_port'],18000)

    def test_regional_enrollment_sends_only_the_host_bound_ticket(self):
        endpoint = dict(hostname='atl.example.com',https_port=18443,public_address='1.1.1.1',
                        first_udp_port=18000,last_udp_port=18004)
        broker = Mock(context=self.client.context)
        broker._request.return_value = {'ticket':'t'*43}
        with patch('direct_client.DirectClient') as enroll:
            enroll.return_value._request.return_value = {'registered':True,'device_id':3,'access_token':'r'*43}
            connection = connect_regional(broker,'a'*64,endpoint)
        broker._request.assert_called_once_with('regional-ticket',{'server_id':'a'*64},use_lobby_token=False)
        enroll.return_value._request.assert_called_once_with(ENROLL_ROUTE.removeprefix('/api/'),
                                                              {'regional_ticket':'t'*43},use_lobby_token=False)
        enroll.return_value.close.assert_called_once()
        self.assertEqual(connection,dict(endpoint,format=1,access_token='r'*43))

    def test_clan_wars_uses_enrolled_atlanta_for_create_lobby(self):
        coordinator = Mock(hostname=CLAN_WARS_COORDINATOR[0], port=CLAN_WARS_COORDINATOR[1],
                           context=self.client.context)
        atlanta = dict(self.client.connection, hostname=CLAN_WARS_DEFAULT_SERVER)
        rows = {'elsewhere': ('Other', 'US West', self.client.connection, True),
                'atlanta': ('PhoenixRises', 'US East', atlanta, True)}
        with patch('direct_client.regional_servers', return_value=rows), \
                patch('direct_client.connect_regional', return_value=atlanta) as connect, \
                patch.object(DirectClient, 'capabilities', return_value={}), \
                patch.object(DirectClient, '_request', return_value={'room': {'code': 'ABCD23', 'playerId': '1'}, 'token': 't' * 32}) as request:
            lobby, selected = preferred_regional_lobby(coordinator)
            self.addCleanup(lobby.close)
            lobby.create('Player')
        self.assertEqual(lobby.hostname, CLAN_WARS_DEFAULT_SERVER)
        self.assertEqual(selected, ('atlanta', 'PhoenixRises (US East)'))
        connect.assert_called_once_with(coordinator, 'atlanta', atlanta)
        self.assertEqual(request.call_args.args[0], 'create')

    def test_default_server_falls_back_only_for_the_clan_wars_group(self):
        coordinator = Mock(hostname=CLAN_WARS_COORDINATOR[0], port=CLAN_WARS_COORDINATOR[1],
                           context=self.client.context)
        endpoint = {'hostname': CLAN_WARS_DEFAULT_SERVER}
        elsewhere = Mock(hostname='my-friend.example.com', port=18443)
        with patch('direct_client.regional_servers') as directory, patch('direct_client.connect_regional') as connect:
            self.assertEqual(preferred_regional_lobby(elsewhere), (elsewhere, None))
            directory.assert_not_called()
            directory.return_value = {'atlanta': ('PhoenixRises', 'US East', endpoint, False)}
            self.assertEqual(preferred_regional_lobby(coordinator), (coordinator, None))
            connect.assert_not_called()
            directory.return_value = {'atlanta': ('PhoenixRises', 'US East', endpoint, True)}
            connect.side_effect = CommunityError('Unavailable')
            self.assertEqual(preferred_regional_lobby(coordinator), (coordinator, None))
            directory.side_effect = CommunityError('Directory failed')
            self.assertEqual(preferred_regional_lobby(coordinator), (coordinator, None))

    def test_direct_join_is_visible_without_becoming_a_directory_target(self):
        picker = RegionalServerPicker.__new__(RegionalServerPicker)
        picker.coordinator = self.client
        picker.menu = MagicMock()
        picker.menu.current.return_value = -1
        picker.choices = []
        picker.rejected_hosts = set()
        picker.desktop = Mock(lobby=self.client)
        picker.selected = ('unlisted:dev.example.org:8443', 'Unlisted · dev.example.org:8443')
        with patch('direct_client.ROOT') as root:
            (root / 'RELEASE.json').is_file.return_value = True
            picker.render({})
        self.assertEqual(picker.directory_rows, {})
        self.assertEqual(picker.choices, [(*picker.selected, None)])
        picker.desktop.set_live_server.assert_called_with(picker.selected[1])
        picker.desktop.set_server_selection_status.assert_called_with('')
        picker.open_lobby_channel = 'test'
        self.assertEqual(picker.open_lobby_endpoints(), {})

    def test_versioned_picker_lists_the_connected_server_once(self):
        picker = RegionalServerPicker.__new__(RegionalServerPicker)
        picker.coordinator = self.client
        picker.selected = ('atlanta', 'Atlanta (US East)')
        picker.menu = MagicMock()
        picker.menu.current.return_value = -1
        picker.choices = []
        picker.rejected_hosts = set()
        picker.desktop = Mock()
        endpoint = self.client.connection
        rows = {
            'atlanta': ('Atlanta', 'US East', endpoint, True),
            'palo-alto': ('Palo Alto', 'US West', dict(endpoint, hostname='palo.example.com'), True),
            'tokyo': ('Tokyo', 'Japan', dict(endpoint, hostname='tokyo.example.com'), True),
        }
        with patch('direct_client.ROOT') as root:
            (root / 'RELEASE.json').is_file.return_value = True
            picker.render({'atlanta': rows['atlanta']})
            self.assertEqual(picker.choices, [('atlanta', 'Atlanta (US East)', endpoint)])
            picker.render(rows)
        self.assertEqual([choice[0] for choice in picker.choices], ['atlanta', 'palo-alto', 'tokyo'])
        self.assertEqual([choice[1] for choice in picker.choices],
                         ['Atlanta (US East)', 'Palo Alto (US West)', 'Tokyo (Japan)'])
        picker.menu.current.assert_any_call(0)

        picker.selected = ('tokyo-old-id', 'Tokyo (Japan)')
        picker.menu.current.return_value = -1
        picker.desktop = SimpleNamespace(closing=False, room=None, watch_id=None, game_status='idle', busy=False,
                                         lobby=SimpleNamespace(hostname='tokyo.example.com', port=endpoint['https_port']),
                                         set_live_server=Mock(), set_server_selection_status=Mock())
        with patch('direct_client.ROOT') as root:
            (root / 'RELEASE.json').is_file.return_value = True
            picker.render(rows)
        self.assertEqual([choice[0] for choice in picker.choices], ['atlanta', 'palo-alto', 'tokyo'])
        self.assertEqual(picker.connected_id, 'tokyo')
        picker.menu.current.assert_any_call(2)
        picker.menu.current.return_value = 2
        with patch('direct_client.DirectClient') as connect:
            picker.connect()
        connect.assert_not_called()
        picker.menu.current.return_value = 0
        picker.desktop.run_async = lambda work, done: (done(work()), True)[1]
        picker.status = Mock()
        picker.on_switch = Mock()
        with patch('direct_client.DirectClient') as connect:
            picker.connect()
        connect.assert_called_once_with(self.client.connection, ssl_context=self.client.context)
        picker.on_switch.assert_called_once_with(self.client.connection, ('atlanta', 'Atlanta (US East)'))

    def test_legacy_picker_keeps_the_coordinator_entry(self):
        picker = RegionalServerPicker.__new__(RegionalServerPicker)
        picker.coordinator = self.client
        picker.selected = ('atlanta', 'Atlanta (US East)')
        picker.menu = MagicMock()
        picker.menu.current.return_value = -1
        picker.choices = []
        picker.rejected_hosts = set()
        picker.desktop = Mock()
        endpoint = dict(self.client.connection, hostname='atl.example.com')
        with patch('direct_client.ROOT') as root:
            (root / 'RELEASE.json').is_file.return_value = False
            picker.render({'atlanta': ('Atlanta', 'US East', endpoint, True)})
        self.assertEqual(picker.choices, [(None, self.client.hostname, None), (*picker.selected, endpoint)])
        picker.menu.current.assert_any_call(1)

    def test_bad_or_missing_identity_leaves_other_host_capabilities_usable(self):
        for value in ('not an object', {'name': 'Bad\nHost', 'region': 'US West'}, {'name': 'Host'}):
            with self.subTest(value=value):
                self.client.apply_direct_capabilities({'serverIdentity': value, 'armorSuits': 1})
                self.assertIsNone(self.client.announced_server_label)
                self.assertTrue(self.client.armor_supported)

    def test_picker_removes_an_unenrolled_current_host_and_preserves_the_lobby(self):
        import tkinter as tk
        from tkinter import ttk

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        picker = RegionalServerPicker.__new__(RegionalServerPicker)
        picker.coordinator = self.client
        picker.selected = ('palo', 'Palo Alto (US West)')
        picker.menu = ttk.Combobox(root, state='readonly')
        picker.choices = []
        picker.rejected_hosts = set()
        picker.desktop = Mock(lobby=self.client, room={'phase': 'setup'})
        picker.on_switch = Mock()
        self.client.apply_direct_capabilities({'serverIdentity': {'name': 'Palo Alto Dev', 'region': 'US West'}})
        endpoint = dict(self.client.connection, hostname='atl.example.com')
        rows = {'palo': ('Palo Alto', 'US West', self.client.connection, True),
                'atlanta': ('Atlanta', 'US East', endpoint, True)}
        with patch('direct_client.ROOT') as package:
            (package / 'RELEASE.json').is_file.return_value = True
            picker.render(None)
            picker.desktop.set_server_selection_status.assert_called_with('')
            picker.desktop.set_live_server.assert_called_with('Palo Alto Dev (US West)')
            picker.render(rows)
            self.assertEqual(picker.menu.get(), 'Palo Alto (US West)')
            picker.desktop.set_live_server.assert_called_with('Palo Alto (US West)')
            picker.render(dict(rows, palo=(*rows['palo'][:3], False)))
            self.assertEqual(tuple(picker.menu['values']), ('Atlanta (US East)',))
            self.assertEqual(picker.menu.get(), '')
            picker.desktop.set_live_server.assert_called_with('Palo Alto Dev (US West)')
            picker.desktop.set_server_selection_status.assert_called_with(
                'Current host is no longer enrolled. Select another server.')
            picker.connect()
            picker.on_switch.assert_not_called()
            self.assertEqual(picker.desktop.room, {'phase': 'setup'})

            picker.menu.current(0)
            picker.update_selection_status()
            picker.desktop.set_server_selection_status.assert_called_with('Not connected to the selected server.')
            picker.render({})
            self.assertFalse(picker.menu['values'])
            self.assertEqual(picker.menu.get(), '')

            picker.render(rows)
            self.assertEqual(picker.menu.get(), 'Palo Alto (US West)')
            picker.desktop.set_server_selection_status.assert_called_with('')

            picker.desktop = SimpleNamespace(
                closing=False, room=None, watch_id=None, game_status='idle', busy=False,
                lobby=self.client, set_live_server=Mock(), set_server_selection_status=Mock(),
                run_async=lambda work, done: (done(work()), True)[1],
            )
            picker.profile, picker.status = Path('fixture-profile'), Mock()
            picker.menu.current(1)
            with (patch('group_connect.player_seed'),
                  patch('group_connect.connect_listed', side_effect=CommunityError('Player key login failed')) as login,
                  patch('direct_client.connect_regional',
                        side_effect=CommunityError('This host is no longer enrolled.'))):
                picker.connect()
                self.assertEqual(tuple(picker.menu['values']), ('Palo Alto (US West)',))
                picker.render(rows)  # A stale directory must not immediately restore the refused host.
                self.assertEqual(tuple(picker.menu['values']), ('Palo Alto (US West)',))
                picker.connect()
                login.assert_called_once()
            picker.on_switch.assert_not_called()
            picker.render({'palo': rows['palo']})
            picker.render(rows)
            self.assertEqual(tuple(picker.menu['values']), ('Palo Alto (US West)', 'Atlanta (US East)'))

    def test_offline_versioned_picker_keeps_its_channel_list(self):
        for release in ({'channel': 'test'}, {'channel': 'stable'}, None):
            with self.subTest(release=release):
                picker = RegionalServerPicker.__new__(RegionalServerPicker)
                picker.coordinator = self.client
                picker.profile = Path('fixture-profile')
                picker.loading, picker.render, picker.status = False, Mock(), Mock()
                picker.desktop = SimpleNamespace(closing=False, access_messages=Mock())
                rows = {'legacy': ('Legacy', 'US East', self.client.connection, True)}
                with patch('code_sets.running_release', return_value=release), \
                        patch('group_connect.list_directory', side_effect=OSError('Server list offline')), \
                        patch('direct_client.regional_servers', return_value=rows) as directory, \
                        patch('direct_client.threading.Thread') as worker:
                    picker.refresh()
                    worker.call_args.kwargs['target']()
                    picker.desktop.access_messages.put.call_args.args[0]()
                if release is None:
                    directory.assert_called_once_with(self.client)
                    picker.render.assert_called_once_with(rows)
                else:
                    directory.assert_not_called()
                    picker.render.assert_not_called()
                picker.status.configure.assert_called_once_with(text='Server list offline')
                self.assertFalse(picker.loading)

    def test_a_successful_empty_directory_refresh_clears_the_picker(self):
        picker = Mock(loading=False, refresh_requested=False)
        picker.desktop.closing = False
        with (patch('code_sets.running_release', return_value={'channel': 'test'}),
              patch('group_connect.list_directory', return_value=([], '')),
              patch('direct_client.threading.Thread') as worker):
            RegionalServerPicker.refresh(picker)
            worker.call_args.kwargs['target']()
            picker.desktop.access_messages.put.call_args.args[0]()
        picker.render.assert_called_once_with({})
        self.assertFalse(picker.loading)

    def test_a_connection_reply_cannot_switch_to_a_host_removed_during_signin(self):
        picker = RegionalServerPicker.__new__(RegionalServerPicker)
        picker.desktop = SimpleNamespace(closing=False, room=None, watch_id=None, game_status='idle',
                                         busy=False, run_async=Mock(return_value=True))
        picker.menu = Mock()
        picker.menu.current.return_value = 1
        picker.desktop.set_server_selection_status = Mock()
        picker.open_lobby_channel = 'test'
        picker.directory_rows = {}
        picker.connected_id = 'primary'
        primary = ('primary', 'Primary', self.client.connection)
        target = dict(self.client.connection, hostname='palo.example.com')
        picker.choices = [primary, ('palo', 'Palo Alto', target)]
        picker.status, picker.on_switch = Mock(), Mock()
        picker.connect()
        ready = picker.desktop.run_async.call_args.args[1]
        picker.choices = [primary]
        ready((target, {}, ''))
        picker.on_switch.assert_not_called()
        picker.menu.current.assert_any_call(0)
        self.assertFalse(picker.connecting)
        picker.status.configure.assert_called_with(text='This host is no longer enrolled.')

    def test_picker_keeps_connection_on_error_or_when_a_lobby_is_open(self):
        picker = RegionalServerPicker.__new__(RegionalServerPicker)
        picker.desktop = SimpleNamespace(closing=False,room=None,watch_id=None,game_status='idle',busy=False)
        picker.desktop.run_async = lambda work, done: (done(work()),True)[1]
        picker.coordinator = self.client
        picker.profile = Path("fixture-profile")
        picker.selected = None
        endpoint = {'hostname': 'atl.example.com', 'https_port': 18443}
        seed = b's' * 32
        picker.choices = [(None, 'Primary', None), ('a'*64, 'Atlanta', endpoint)]
        picker.connected_id = None
        picker.menu = Mock()
        picker.menu.current.return_value = 1
        picker.status = Mock()
        picker.on_switch = Mock()
        selected = dict(self.client.connection, hostname='atl.example.com')

        with (
            patch('group_connect.player_seed', return_value=seed) as player_seed,
            patch('group_connect.connect_listed', side_effect=CommunityError('Player-key login refused')) as listed,
            patch('direct_client.connect_regional', side_effect=CommunityError('Connection refused')) as legacy,
        ):
            picker.connect()
            picker.on_switch.assert_not_called()
            picker.status.configure.assert_called_with(text='Connection refused')
            picker.desktop.room = {'phase': 'setup'}
            picker.connect()
            player_seed.assert_called_once_with(picker.profile)
            listed.assert_called_once_with(endpoint, seed, ssl_context=self.client.context)
            legacy.assert_called_once_with(self.client, 'a'*64, endpoint)
            picker.on_switch.assert_not_called()

        picker.desktop.room = None
        with (
            patch('group_connect.player_seed', return_value=seed),
            patch('group_connect.connect_listed', return_value=selected) as listed,
            patch('direct_client.connect_regional') as legacy,
            patch('direct_client.DirectClient') as target,
        ):
            picker.connect()
            listed.assert_called_once_with(endpoint, seed, ssl_context=self.client.context)
            legacy.assert_not_called()
            target.assert_called_once_with(selected, ssl_context=self.client.context)
            target.return_value.capabilities.assert_called_once()
        picker.on_switch.assert_called_once_with(selected, ('a'*64, 'Atlanta'))

    def cluster_picker(self):
        picker = RegionalServerPicker.__new__(RegionalServerPicker)
        picker.desktop = SimpleNamespace(lobby=self.client, closing=False, room=None, watch_id=None,
                                         game_status='idle', busy=False, background_busy=False)
        picker.desktop.run_async = lambda work, done: (done(work()), True)[1]
        picker.coordinator = self.client
        picker.connected_id = 'local'
        picker.open_lobby_channel = 'test'
        picker.status, picker.on_switch = Mock(), Mock()
        return picker

    def test_cross_server_rows_are_keyed_by_host_and_preserve_region(self):
        picker = self.cluster_picker()
        origin = self.client.connection
        east = dict(origin, hostname='east.example.com')
        west = dict(origin, hostname='west.example.com')
        lobby = {'id': 'a' * 32, 'setup': True, 'canJoin': True}
        picker.choices = [('local', 'Here', origin), ('east', 'East (US East)', east),
                          ('west', 'West (US West)', west), ('duplicate', 'Duplicate', east)]
        picker.open_lobby_cache = {'east': OpenLobbySnapshot(east, 'test', 0, east, [lobby], 19, float('inf')),
                                   'west': OpenLobbySnapshot(west, 'test', 0, west, [lobby], 85, float('inf'))}
        rows = picker.open_lobby_rows()
        self.assertEqual([row['browser_key'] for row in rows], ['east/' + lobby['id'], 'west/' + lobby['id']])
        self.assertEqual([row['remote_label'] for row in rows], ['East (US East)', 'West (US West)'])
        self.assertEqual([row['remote_ping'] for row in rows], [19, 85])
        self.assertEqual([row['id'] for row in rows], [lobby['id'], lobby['id']])

        picker.choices[2] = ('west', 'West (US West)', dict(west, public_address='1.0.0.1'))
        self.assertEqual([row['remote_host'] for row in picker.open_lobby_rows()], ['east'])
        picker.open_lobby_channel = 'stable'
        self.assertEqual(picker.open_lobby_rows(), [])
        picker.open_lobby_channel = None
        self.assertEqual(picker.open_lobby_rows(), [])

    def test_cluster_poll_retains_lobbies_briefly_during_a_host_outage(self):
        import queue

        picker = self.cluster_picker()
        endpoint = dict(self.client.connection, hostname='west.example.com')
        lobby = {'id': 'a' * 32, 'setup': True}
        picker.choices = [('west', 'West (US West)', endpoint)]
        picker.open_lobby_cache = {}
        picker.open_lobby_queries = {'west'}
        picker.desktop.access_messages = queue.SimpleQueue()
        picker.desktop.refresh_remote_rows = Mock()

        with patch('direct_client.DirectClient') as connect, patch('direct_client.time.monotonic') as clock:
            client = connect.return_value
            client.capabilities.return_value = {}
            client.live_matches.return_value = [lobby]
            client.lobby_ping_ms.return_value = 85

            def poll(at):
                clock.return_value = at
                picker.fetch_open_lobbies('west', endpoint, endpoint, 'test')
                picker.desktop.access_messages.get_nowait()()

            poll(100)
            self.assertEqual(picker.open_lobby_rows()[0]['remote_ping'], 85)

            client.live_matches.side_effect = OSError('Refresh timed out')
            poll(112)
            rows = picker.open_lobby_rows()
            self.assertEqual([row['id'] for row in rows], [lobby['id']])
            self.assertIsNone(rows[0]['remote_ping'])
            self.assertIn('last seen', rows[0]['remote_label'])
            self.assertIn('West (US West)', picker.open_lobby_notice())
            self.assertLess(picker.open_lobby_cache['west'].refresh_at - 112, 12)

            poll(130)
            self.assertEqual([row['id'] for row in picker.open_lobby_rows()], [lobby['id']])
            poll(140)
            self.assertEqual(picker.open_lobby_rows(), [])
            self.assertIn('West (US West)', picker.open_lobby_notice())

            client.live_matches.side_effect = None
            poll(146)
            self.assertEqual(picker.open_lobby_rows()[0]['remote_ping'], 85)
            self.assertEqual(picker.open_lobby_notice(), '')

            client.live_matches.return_value = []
            poll(158)
            self.assertEqual(picker.open_lobby_rows(), [])
            self.assertEqual(picker.open_lobby_notice(), '')

            client.live_matches.return_value = [lobby]
            poll(170)
            client.capabilities.side_effect = CommunityError('Invitation is invalid or revoked.')
            poll(182)
            self.assertEqual(picker.open_lobby_rows(), [])
            self.assertIsNone(picker.open_lobby_cache['west'].connection)

    def test_cluster_poll_omits_a_host_announcing_a_different_release_channel(self):
        import queue
        from release_contract import RELEASE_CAPABILITY

        picker = self.cluster_picker()
        endpoint = dict(self.client.connection, hostname='west.example.com')
        picker.choices = [('west', 'West (US West)', endpoint)]
        lobby = {'id': 'a' * 32, 'setup': True}
        picker.open_lobby_cache = {
            'west': OpenLobbySnapshot(endpoint, 'test', 0, endpoint, [lobby], 85, float('inf'))
        }
        picker.open_lobby_queries = {'west'}
        picker.desktop.access_messages = queue.SimpleQueue()
        picker.desktop.refresh_remote_rows = Mock()
        with patch('direct_client.DirectClient') as connect:
            connect.return_value.capabilities.return_value = {
                RELEASE_CAPABILITY: {'channel': 'stable', 'version': '2026.12.04.003',
                                     'client': 'v2026.12.04.003'}
            }
            picker.fetch_open_lobbies('west', endpoint, endpoint, 'test')
            connect.return_value.live_matches.assert_not_called()
        picker.desktop.access_messages.get_nowait()()
        self.assertEqual(picker.open_lobby_rows(), [])
        self.assertEqual(picker.open_lobby_notice(), '')
        self.assertEqual(picker.open_lobby_queries, set())

    def test_remote_lobby_row_checks_destination_and_never_falls_back_to_coordinator(self):
        picker = self.cluster_picker()
        endpoint = dict(self.client.connection, hostname='west.example.com')
        credentials = dict(endpoint, access_token='b' * 43)
        lobby = {'id': 'a' * 32, 'setup': True, 'canJoin': True, 'canSpectate': False}
        row = dict(lobby, remote_host='west', remote_endpoint=endpoint)
        picker.choices = [('west', 'West (US West)', endpoint)]
        picker.open_lobby_cache = {
            'west': OpenLobbySnapshot(endpoint, 'test', 0, credentials, [lobby], None, float('inf'),
                                      unavailable=True)
        }

        with patch('direct_client.DirectClient') as connect, patch('direct_client.connect_regional') as legacy:
            connect.return_value.capabilities.return_value = {}
            connect.return_value.live_matches.return_value = []
            picker.connect_to_open_lobby(row, 'join', 'blue')
            picker.on_switch.assert_not_called()
            connect.return_value.live_matches.return_value = [lobby]
            picker.connect_to_open_lobby(row, 'join', 'blue')
            connect.assert_called_with(credentials, ssl_context=self.client.context)
            connect.return_value.live_matches.assert_called_with(open_only=True)
            legacy.assert_not_called()
        picker.on_switch.assert_called_once_with(credentials, ('west', 'West (US West)'))
        self.assertEqual(picker.switch_action, ('join', lobby['id'], True, 'blue'))
        picker.choices = [('west', 'West (US West)', dict(endpoint, public_address='1.0.0.1'))]
        picker.connect_to_open_lobby(row, 'join', 'blue')
        self.assertEqual(picker.on_switch.call_count, 1)

    def test_play_preserves_both_rows_with_the_same_match_id_and_dispatches_remote_click(self):
        import tkinter as tk
        from tempfile import TemporaryDirectory
        from desktop_launcher import Desktop
        from test_desktop_launcher import FakeGame, FakeLobby

        class Browser(ClusterLobbyBrowser, Desktop):
            pass

        with TemporaryDirectory() as profile, patch('desktop_launcher.local_directory', return_value=Path(profile)):
            root = tk.Tk()
            root.withdraw()
            app = Browser(root, FakeLobby(), lambda _: FakeGame())
            try:
                app.caps = {'privateLobbyAdmission': True, 'gameClientReady': True}
                app.set_live_server('Local (US East)')
                remote = dict(id='a' * 32, label='High Octane', playerCount=2, playerCapacity=24,
                              setup=True, canJoin=True, canSpectate=False, remote_host='west',
                              remote_label='West (US West)', remote_ping=85, browser_key='west/' + 'a' * 32)
                local = {name: remote[name] for name in ('id', 'label', 'playerCount', 'playerCapacity',
                                                         'setup', 'canJoin', 'canSpectate')}
                app.cluster_picker = Mock()
                app.cluster_picker.open_lobby_rows.return_value = [remote]
                app.cluster_picker.open_lobby_notice.return_value = ''
                app.cluster_picker.available.return_value = True
                app.busy = False
                app.render_live_matches([local], ping=22)
                self.assertEqual(app.live_list.get_children(), (local['id'], remote['browser_key']))
                self.assertEqual(app.live_list.set(local['id'], 'server'), 'Local (US East)')
                self.assertEqual(app.live_list.set(remote['browser_key'], 'server'), 'West (US West)')
                self.assertEqual(app.live_list.set(local['id'], 'ping'), '22 ms')
                self.assertEqual(app.live_list.set(remote['browser_key'], 'ping'), '85 ms')
                app.live_list.selection_set(remote['browser_key'])
                stale = dict(remote, remote_label='West (US West) (last seen)', remote_ping=None)
                app.cluster_picker.open_lobby_rows.return_value = [stale]
                app.cluster_picker.open_lobby_notice.return_value = 'Could not refresh lobbies on West. Retrying…'
                app.render_live_matches([local], ping=22)
                self.assertEqual(app.live_list.selection(), (remote['browser_key'],))
                self.assertEqual(app.live_list.set(remote['browser_key'], 'ping'), '—')
                self.assertIn('Could not refresh lobbies on West', app.live_status.get())
                app.render_live_controls()
                self.assertEqual(app.live_join_button.cget('text'), 'Join lobby')
                app.join_live_selected()
                app.cluster_picker.connect_to_open_lobby.assert_called_once_with(stale, 'join', 'auto')
                app.cluster_picker.open_lobby_rows.return_value = [remote]
                app.cluster_picker.open_lobby_notice.return_value = ''
                app.render_live_matches([local], ping=25)
                self.assertEqual(app.live_list.selection(), (remote['browser_key'],))
                self.assertEqual(app.live_list.set(remote['browser_key'], 'ping'), '85 ms')
                self.assertEqual(app.live_status.get(), '')
                running = dict(remote, setup=False, spectatorCount=0, spectatorCapacity=25,
                               teamBlocks={'red': 'Wait 8s'}, teamCounts={'blue': 2, 'red': 0})
                app.cluster_picker.open_lobby_rows.return_value = [running]
                app.render_live_matches([local], ping=25)
                app.live_team.current(2)
                app.render_live_controls()
                self.assertEqual(app.live_join_reason.get(), 'Wait 8s')
                self.assertEqual(app.live_join_button.cget('state'), 'disabled')
                app.join_live_selected()
                app.cluster_picker.connect_to_open_lobby.assert_called_once()
                app.live_team.current(1)
                app.render_live_controls()
                app.join_live_selected()
                app.cluster_picker.connect_to_open_lobby.assert_called_with(running, 'join', 'blue')
            finally:
                app.close()
                app.close_worker.join(3)

    def test_remote_setup_join_uses_the_destination_client_after_window_switch(self):
        browser = ClusterLobbyBrowser()
        lobby_id = 'a' * 32
        remote = {'id': lobby_id, 'setup': True, 'canJoin': True}
        browser.lobby = Mock()
        browser.lobby.live_matches.return_value = [remote]
        browser.cluster_picker = Mock()
        browser.cluster_picker.available.return_value = True
        browser.caps = {}
        browser.capabilities_loaded = True
        browser.busy = True
        browser.schedule_ui = Mock()
        browser.run_async = lambda work, ready: (ready(work()), True)[1]
        browser.join_live_target = Mock()
        browser.live_status = Mock()
        action = ('join', lobby_id, True, 'auto')
        browser.resume_open_lobby_action(action)
        browser.schedule_ui.assert_called_once_with(50, browser.resume_open_lobby_action, action)
        browser.lobby.live_matches.assert_not_called()
        browser.busy = False
        with patch('code_sets.running_release', return_value=None):
            browser.resume_open_lobby_action(action)
            browser.join_live_target.assert_called_once_with(remote, 'auto')
            browser.lobby.live_matches.return_value = []
            browser.resume_open_lobby_action(action)
            self.assertEqual(browser.join_live_target.call_count, 1)
            browser.live_status.set.assert_called_once_with('That lobby changed or is no longer open.')

    def test_windows_keeps_window_state_when_switching_server(self):
        primary = self.client.connection
        selection = (dict(primary,hostname='atl.example.com'),('a'*64,'Atlanta'))
        ready = Mock()
        with patch('direct_client.show_direct_starter',side_effect=[(primary,selection),None]) as show:
            main(Path('package'),on_ready=ready)
        self.assertEqual(show.call_count,2)
        initial, replacement = show.call_args_list
        state = initial.kwargs['window_state']
        self.assertIs(replacement.kwargs['window_state'], state)
        show.assert_called_with(Path('package'), primary=primary, selected=selection, on_ready=None, window_state=state)

    def test_private_match_uses_assigned_worker_instead_of_coordinator(self):
        with patch('direct_client.UdpClient') as udp:
            udp.return_value.port = 59321
            result = self.client._validated_target(self.target, 'HighOctane2026')
        self.assertEqual(result['endpoint'], '127.0.0.1:59321')
        udp.assert_called_once_with('1.1.1.1', self.target['udpGrant'])
        self.assertEqual(self.client.request_headers()['X-Community-Host'], '1')

    def test_worker_routes_are_rejected_for_lan_public_ctf_and_spectators(self):
        for target, flags in ((dict(self.target, address='192.168.1.10'), {}),
                              (self.target, {'public': True}), (self.target, {'spectator': True}),
                              (dict(self.target, communityHost=False), {})):
            with self.subTest(target=target, flags=flags), self.assertRaises(CommunityError):
                self.client._validated_target(target, 'HighOctane2026', **flags)
