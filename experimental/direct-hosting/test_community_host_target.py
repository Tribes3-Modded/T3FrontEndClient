import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent / 'src'))
from community_transport import CommunityError
from direct_client import (CLAN_WARS_COORDINATOR, CLAN_WARS_DEFAULT_SERVER, DirectClient, ENROLL_ROUTE,
                           RegionalServerPicker, connect_regional, main, preferred_regional_lobby, regional_server_rows)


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
        self.assertEqual(picker.choices, [(None, 'Default server', None), (*picker.selected, endpoint)])
        picker.menu.current.assert_any_call(1)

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
        endpoint = dict(self.client.connection, hostname='atl.example.com')
        rows = {'palo': ('Palo Alto', 'US West', self.client.connection, True),
                'atlanta': ('Atlanta', 'US East', endpoint, True)}
        with patch('direct_client.ROOT') as package:
            (package / 'RELEASE.json').is_file.return_value = True
            picker.render(None)
            picker.desktop.set_server_selection_status.assert_called_with('')
            picker.render(rows)
            self.assertEqual(picker.menu.get(), 'Palo Alto (US West)')
            picker.render(dict(rows, palo=(*rows['palo'][:3], False)))
            self.assertEqual(tuple(picker.menu['values']), ('Atlanta (US East)',))
            self.assertEqual(picker.menu.get(), '')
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
                        patch('group_connect.load_group', side_effect=OSError('Server list offline')), \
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
        picker = Mock(loading=False)
        picker.desktop.closing = False
        with (patch('code_sets.running_release', return_value={'channel': 'test'}),
              patch('group_connect.load_group', return_value=[]),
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
