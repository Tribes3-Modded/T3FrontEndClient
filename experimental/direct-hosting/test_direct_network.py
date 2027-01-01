import hashlib,json,pathlib,secrets,socket,sys,tempfile,threading,time,unittest
from unittest.mock import Mock, patch
from contextlib import closing
from unittest.mock import patch
ROOT=pathlib.Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT/'src')]
from direct_network import InviteStore,ReplayWindow,UdpServer,UdpClient,frame,unframe,write_json,valid_public_address

class Echo:
    def __init__(self):
        self.sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);self.sock.bind(('127.0.0.1',0));self.sock.settimeout(.1);self.port=self.sock.getsockname()[1];self.peers=[];self.done=False
        self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
    def run(self):
        while not self.done:
            try:
                data,peer=self.sock.recvfrom(65535);self.peers.append(peer);self.sock.sendto(data,peer)
            except socket.timeout:pass
            except OSError:break
    def close(self):self.done=True;self.thread.join(1);self.sock.close()

class DirectNetworkTests(unittest.TestCase):
    def test_existing_invitation_accepts_new_friend_host_slots_with_matching_admission(self):
        from community_transport import CommunityError
        from direct_client import DirectClient

        connection = {
            'format': 1, 'hostname': 'localhost', 'public_address': '127.0.0.1',
            'https_port': 18443, 'first_udp_port': 18000, 'last_udp_port': 18000,
            'access_token': 'x'*43,
        }
        client = DirectClient(connection, test_source='127.0.0.2')
        self.addCleanup(client.close)
        match = {'id':'match', 'map':'Katabatic', 'contentHash':'a'*64,
                 'address':'127.0.0.1', 'port':18004}
        grant = {'matchId':'match', 'id':'grant', 'port':18004}
        with patch('direct_client.UdpClient') as proxy:
            proxy.return_value.port = 20500
            for bad in (dict(match, address='127.0.0.2', udpGrant=grant),
                        dict(match, port=18010, udpGrant=dict(grant, port=18010))):
                with self.assertRaisesRegex(CommunityError, 'differs from this invitation'):
                    client._validated_target(bad, 'Katabatic')
            for missing in (match, dict(match, udpGrant=dict(grant, port=18000))):
                with self.assertRaisesRegex(CommunityError, 'admission is unavailable'):
                    client._validated_target(missing, 'Katabatic')
            proxy.assert_not_called()
            target = client._validated_target(dict(match, udpGrant=grant), 'Katabatic')
            self.assertEqual(target['endpoint'], '127.0.0.1:20500')
            proxy.assert_called_once_with('127.0.0.1', grant)

    def test_join_rereads_the_server_catalog_for_a_newly_added_map(self):
        # A host can add a map after this Starter read its catalog; joining that match must not fail until
        # the Starter restarts (atl1, Dec 4).
        from community_transport import CommunityError
        from direct_client import DirectClient

        connection = {'format': 1, 'hostname': 'localhost', 'public_address': '127.0.0.1',
                      'https_port': 18443, 'first_udp_port': 18000, 'last_udp_port': 18000,
                      'access_token': 'x'*43}
        client = DirectClient(connection, test_source='127.0.0.2')
        self.addCleanup(client.close)
        client.server_maps = {'Katabatic': 'Katabatic'}
        reads = []

        def capabilities():
            reads.append(True)
            client.server_maps = {'Katabatic': 'Katabatic', 'DMW_S5Icedance_T2': 'S5 Icedance T2 v002'}

        client.capabilities = capabilities
        match = {'id': 'match', 'map': 'DMW_S5Icedance_T2', 'contentHash': 'a'*64,
                 'address': '127.0.0.1', 'port': 18004,
                 'udpGrant': {'matchId': 'match', 'id': 'grant', 'port': 18004}}
        with patch('direct_client.UdpClient') as proxy:
            proxy.return_value.port = 20500
            self.assertEqual(client._validated_target(match, 'DMW_S5Icedance_T2')['endpoint'], '127.0.0.1:20500')
            self.assertEqual(len(reads), 1)
            # A map the server still does not list fails after one fresh read.
            with self.assertRaisesRegex(CommunityError, 'valid map version'):
                client._validated_target(dict(match, map='Missing'), 'Missing')
            self.assertEqual(len(reads), 2)
            client._validated_target(dict(match, map='Katabatic'), 'Katabatic')
            self.assertEqual(len(reads), 2)

    def test_stock_invitation_accepts_migrated_ports_with_pinned_address_and_grant(self):
        from community_transport import CommunityError
        from direct_client import DirectClient

        connection = {'format': 1, 'hostname': 'localhost', 'public_address': '127.0.0.1',
                      'https_port': 443, 'first_udp_port': 18000, 'last_udp_port': 18004,
                      'access_token': 'x'*43}
        match = {'id': 'match', 'map': 'Katabatic', 'contentHash': 'a'*64,
                 'address': '127.0.0.1', 'port': 18447}
        grant = {'matchId': 'match', 'id': 'grant', 'port': 18447}
        client = DirectClient(connection, test_source='127.0.0.2')
        self.addCleanup(client.close)
        custom = DirectClient(dict(connection, first_udp_port=17000, last_udp_port=17002),
                              test_source='127.0.0.2')
        self.addCleanup(custom.close)

        with patch('direct_client.UdpClient') as proxy:
            proxy.return_value.port = 20500
            for bad in (dict(match, address='127.0.0.2', udpGrant=grant),
                        dict(match, port=18453, udpGrant=dict(grant, port=18453)),
                        dict(match, port=18100, udpGrant=dict(grant, port=18100))):
                with self.assertRaisesRegex(CommunityError, 'differs from this invitation'):
                    client._validated_target(bad, 'Katabatic')
            with self.assertRaisesRegex(CommunityError, 'differs from this invitation'):
                custom._validated_target(dict(match, udpGrant=grant), 'Katabatic')
            with self.assertRaisesRegex(CommunityError, 'admission is unavailable'):
                client._validated_target(dict(match, udpGrant=dict(grant, port=18443)), 'Katabatic')
            proxy.assert_not_called()

            target = client._validated_target(dict(match, udpGrant=grant), 'Katabatic')
            self.assertEqual(target['endpoint'], '127.0.0.1:20500')
            proxy.assert_called_once_with('127.0.0.1', grant)

    def test_next_game_process_rotates_admission_without_changing_lobby_membership(self):
        from direct_client import DirectClient

        client = DirectClient({
            'format': 1, 'hostname': 'localhost', 'public_address': '127.0.0.1',
            'https_port': 18443, 'first_udp_port': 18000, 'last_udp_port': 18000,
            'access_token': 'x'*43,
        }, test_source='127.0.0.2')
        client.code, client.token, client.player_id = 'ABC234', 'lobby-token', 'player'
        first = client.direct_session
        old_proxy = Mock()
        client.proxies[('match', 'grant')] = old_proxy
        client.begin_game_attempt()
        old_proxy.close.assert_called_once()
        self.assertEqual(client.proxies, {})
        self.assertNotEqual(client.direct_session, first)
        self.assertEqual((client.code, client.token, client.player_id), ('ABC234', 'lobby-token', 'player'))

    def test_invites_store_hashes_and_revocation_fails_closed(self):
        with tempfile.TemporaryDirectory(dir=ROOT)as folder:
            store=InviteStore(pathlib.Path(folder)/'invites.json');a,token=store.issue('one');b,other=store.issue('two')
            # The standalone Starter does not ship the host's tailnet_identity module.
            from collections import namedtuple
            from types import SimpleNamespace
            peer_type = namedtuple('Peer', 'address node_id user_id')
            with patch.dict(sys.modules, tailnet_identity=SimpleNamespace(Peer=peer_type)):
                self.assertNotEqual(store.peer(a).address,store.peer(b).address)
            self.assertEqual(store.authenticate(token),a)
            self.assertNotIn(token,store.path.read_text());self.assertNotIn(other,store.path.read_text())
            store.revoke(a)
            with self.assertRaises(ValueError):store.authenticate(token)
            self.assertEqual(store.authenticate(other),b)
            store.path.write_text('{broken');store.last_read=0
            self.assertFalse(store.active(b))

    def test_authenticated_out_of_order_and_replay(self):
        key=secrets.token_bytes(32);identity=secrets.token_hex(16);window=ReplayWindow()
        p=frame(key,identity,8,b'game',b'C')
        self.assertEqual(unframe(key,identity,p,b'C',window),b'game')
        self.assertIsNone(unframe(key,identity,p,b'C',window))
        self.assertEqual(unframe(key,identity,frame(key,identity,7,b'older',b'C'),b'C',window),b'older')
        self.assertIsNone(unframe(key,identity,frame(key,identity,99,b'forged',b'S'),b'C',window))
        self.assertEqual(window.high,8)
        self.assertIsNone(unframe(key,identity,p[:-1]+bytes([p[-1]^1]),b'C',window))

    def test_public_address_rejects_lan_loopback_and_overlay(self):
        for value in ('127.0.0.1','192.168.1.2','100.64.0.1','0.0.0.0'):
            with self.assertRaises(ValueError):valid_public_address(value)

    def test_two_same_ip_clients_round_trip_with_distinct_native_addresses(self):
        echo=Echo();allowed={('a'*32,1),('a'*32,2)};server=UdpServer('127.0.0.1',0,echo.port,lambda m,i:(m,i)in allowed)
        clients=[];games=[]
        try:
            for identity in (1,2):
                clients.append(UdpClient('127.0.0.1',server.grant('a'*32,identity)))
                game=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);game.bind(('127.0.0.1',0));game.settimeout(2);games.append(game)
            for index,(client,game)in enumerate(zip(clients,games)):
                data=('player-'+str(index)).encode();game.sendto(data,('127.0.0.1',client.port));self.assertEqual(game.recv(100),data)
            self.assertEqual({p[0]for p in echo.peers},{InviteStore.address(1),InviteStore.address(2)})
            allowed.remove(('a'*32,1));games[0].settimeout(.5);games[0].sendto(b'revoked',('127.0.0.1',clients[0].port))
            with self.assertRaises(socket.timeout):games[0].recv(100)
            games[1].sendto(b'still-live',('127.0.0.1',clients[1].port));self.assertEqual(games[1].recv(100),b'still-live')
        finally:
            for game in games:game.close()
            for client in clients:client.close()
            server.close();echo.close()

    def test_raw_udp_rejected_and_new_starter_session_rotates_key(self):
        echo=Echo();server=UdpServer('127.0.0.1',0,echo.port,lambda m,i:True);raw=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        try:
            raw.sendto(b'untrusted game packet',('127.0.0.1',server.public_port));time.sleep(.25);self.assertEqual(echo.peers,[])
            a=server.grant('b'*32,1,'session-one');self.assertEqual(a,server.grant('b'*32,1,'session-one'))
            b=server.grant('b'*32,1,'session-two');self.assertNotEqual(a['id'],b['id']);self.assertNotEqual(a['key'],b['key']);self.assertEqual(len(server.grants),1)
            raw.sendto(frame(bytes.fromhex(a['key']),a['id'],0,b'old grant',b'C'),('127.0.0.1',server.public_port));time.sleep(.25);self.assertEqual(echo.peers,[])
        finally:raw.close();server.close();echo.close()

    def test_stopped_match_invalidates_transport(self):
        echo=Echo();alive=[True];server=UdpServer('127.0.0.1',0,echo.port,lambda m,i:alive[0])
        try:
            server.grant('c'*32,1);alive[0]=False;server.prune();self.assertEqual(server.grants,{})
            with self.assertRaises(ValueError):server.grant('c'*32,1)
        finally:server.close();echo.close()

    def test_relative_grant_survives_clock_skew_and_preserves_udp_relay(self):
        echo = Echo()
        self.addCleanup(echo.close)
        server_time, client_time = [100.0], [500.0]
        with closing(UdpServer('127.0.0.1', 0, echo.port, lambda *_: True,
                               clock=lambda: server_time[0], renew=True)) as server:
            match = 'f'*32
            with patch('direct_network.time.time', return_value=10_000):
                legacy = server.grant(match, 1, 'session')
                grant = server.grant(match, 1, 'session', relative=True)
            self.assertEqual(legacy.keys(), {'id', 'key', 'matchId', 'port', 'expires'})
            self.assertEqual(grant['id'], legacy['id'])
            with patch('direct_network.time.time', return_value=9_900):
                with self.assertRaisesRegex(ValueError, 'deadline'):
                    UdpClient('127.0.0.1', legacy)
                client = UdpClient('127.0.0.1', grant, clock=lambda: client_time[0])
            with closing(client), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as game:
                game.bind(('127.0.0.1', 0))
                game.settimeout(2)
                game.sendto(b'clock-skew fixture', ('127.0.0.1', client.port))
                self.assertEqual(game.recv(100), b'clock-skew fixture')
                server_time[0] += 10
                client_time[0] += 12
                repeated = server.grant(match, 1, 'session', relative=True)
                self.assertEqual(repeated['expires_in'], grant['expires_in'] - 10)
                client.renew(repeated, allow_extension=False)
                self.assertEqual(client.deadline, 7700)
                for altered in (dict(repeated, expires_in=7201), dict(repeated, key='a'*64)):
                    with self.assertRaises(ValueError):
                        client.renew(altered)
                server_time[0] = 6750
                client_time[0] = 7150
                with patch('direct_network.time.time', return_value=-80_000):
                    renewed = server.grant(match, 1, 'session', relative=True)
                    self.assertTrue(server.voice_admitted(match, 1, 'session', grant['id']))
                self.assertEqual((renewed['id'], renewed['renewal']), (grant['id'], 1))
                with self.assertRaisesRegex(ValueError, 'Unexpected UDP grant renewal'):
                    client.renew(renewed, allow_extension=False)
                client.renew(renewed)
                self.assertEqual(client.deadline, 14350)
                client.renew(repeated)
                self.assertEqual(client.deadline, 14350)
                server_time[0] += 7200
                self.assertFalse(server.voice_admitted(match, 1, 'session', grant['id']))
                server.prune()
                self.assertEqual(server.grants, {})


class ForwardingLockFreeTest(unittest.TestCase):
    """Guard for forwarding-lock-free (T3BackEndServer#1617): the bridge checks permission outside its own lock."""

    def test_the_bridge_checks_permission_outside_its_own_lock(self):
        public, game = Mock(), Mock()
        public.getsockname.return_value = ('127.0.0.1', 18000)
        with patch('direct_network.threading.Thread'), patch('direct_network.socket.socket', side_effect=[public, game]):
            server = UdpServer('127.0.0.1', 0, 19000, lambda *_: True)
            self.addCleanup(server.close)
            grant = server.grant('match', 1)
        packet = frame(bytes.fromhex(grant['key']), grant['id'], 1, b'move', b'C')
        checks, turns = [], []

        def forward(*_):
            checks.append(server.lock._is_owned())
            return True

        def ready(*args):
            turns.append(1)
            if len(turns) > 1:
                server.stop.set()
                return [], [], []
            return [public, game], [], []

        server.forward = forward
        public.recvfrom.return_value = (packet, ('127.0.0.1', 1234))
        game.recv.return_value = b'update'
        with patch('direct_network.select.select', ready):
            server.run()
        game.send.assert_called_once_with(b'move')
        public.sendto.assert_called_once()
        self.assertEqual(checks, [False, False], 'a forwarding check ran under the bridge lock')

    def test_reconnect_during_reply_check_keeps_only_the_new_reply(self):
        public, first, second = Mock(), Mock(), Mock()
        public.getsockname.return_value = ('127.0.0.1', 18000)
        first.recv.return_value = second.recv.return_value = b'update'

        def reconnect(match, peer):
            server.forward = server.permitted
            grant = server.grant(match, peer, session='second')
            server.grants[grant['id']]['remote'] = ('127.0.0.1', 1235)
            return True

        def ready(*args):
            if second.recv.called:
                server.stop.set()
                return [], [], []
            return [second if first.recv.called else first], [], []

        with patch('direct_network.threading.Thread'), patch('direct_network.select.select', ready), \
                patch('direct_network.socket.socket', side_effect=[public, first, second]):
            server = UdpServer('127.0.0.1', 0, 19000, lambda *_: True, forward=reconnect)
            self.addCleanup(server.close)
            grant = server.grant('match', 1, session='first')
            old = server.grants[grant['id']]
            old['remote'] = ('127.0.0.1', 1234)
            server.run()

        first.close.assert_called_once()
        self.assertEqual(old['sent'], 0)
        public.sendto.assert_called_once()
        self.assertEqual(public.sendto.call_args.args[1], ('127.0.0.1', 1235))

    def test_a_grant_closed_during_the_check_is_not_used(self):
        public, game = Mock(), Mock()
        public.getsockname.return_value = ('127.0.0.1', 18000)
        with patch('direct_network.threading.Thread'), patch('direct_network.socket.socket', side_effect=[public, game]):
            server = UdpServer('127.0.0.1', 0, 19000, lambda *_: True)
            self.addCleanup(server.close)
            grant = server.grant('match', 1)
        packet = frame(bytes.fromhex(grant['key']), grant['id'], 1, b'move', b'C')
        turns = []

        def forward(*_):
            with server.lock:
                server.grants.clear()  # revoked while the check ran
            return True

        def ready(*args):
            turns.append(1)
            if len(turns) > 1:
                server.stop.set()
                return [], [], []
            return [public], [], []

        server.forward = forward
        public.recvfrom.return_value = (packet, ('127.0.0.1', 1234))
        with patch('direct_network.select.select', ready):
            server.run()
        game.send.assert_not_called()


class ForwardingPauseTest(unittest.TestCase):
    """One turn of the server loop, including both directions and a final prune."""
    def turn(self, *, read=0, lock=0, check=0, send=0, prune=0, fail=False):
        from unittest.mock import Mock
        public, game = Mock(), Mock()
        public.getsockname.return_value = ('127.0.0.1', 18000)
        with patch('direct_network.threading.Thread'), patch('direct_network.socket.socket', side_effect=[public, game]):
            server = UdpServer('127.0.0.1', 0, 19000, lambda *_: True)
            self.addCleanup(server.close)
            grant = server.grant('match', 1)
        packet = frame(bytes.fromhex(grant['key']), grant['id'], 1, b'move', b'C')
        now = 0

        def advance(ms):
            nonlocal now
            now += ms * 1_000_000

        def ready(*args):
            advance(3000)  # even a very long select is not active work
            if public.recvfrom.called:
                server.stop.set()
                return [], [], []
            return [public, game], [], []

        class SlowLock:
            def __enter__(self):
                nonlocal lock
                advance(lock)
                lock = 0

            def __exit__(self, *args):
                pass

        def receive(size):
            if lock:
                server.lock = SlowLock()
            advance(read)
            return packet, ('127.0.0.1', 1234)

        def reply(*args):
            advance(send)
            if fail:
                server.stop.set()
                raise OSError('send failed')

        public.recvfrom.side_effect = receive
        game.recv.return_value = b'update'
        public.sendto.side_effect = reply
        server.forward = lambda *_: advance(check) or True
        server.permitted = lambda *_: advance(prune if public.recvfrom.called else 0) or True
        with patch('direct_network.time') as clock, patch('direct_network.select.select', ready):
            clock.monotonic_ns.side_effect = lambda: now
            clock.time.return_value = 123.5
            server.run()
        game.send.assert_called_once_with(b'move')
        public.sendto.assert_called_once()
        return server

    def test_exclude_wait_and_exactly_fifty_ms(self):
        for active in (0, 50):
            self.assertEqual(self.turn(read=active).forwarding.count, 0)

    def test_active_time_includes_both_directions_and_prune(self):
        for times, ms, task, longest in [
                (dict(read=51), 51, 'client-read', 51),
                (dict(lock=144), 144, 'client-lock', 144),
                (dict(check=30), 60, 'client-check', 30),
                (dict(read=15, send=21, prune=16), 52, 'client-send', 21),
                (dict(prune=165), 165, 'prune', 165),
                (dict(send=125, fail=True), 125, 'client-send', 125)]:
            with self.subTest(times=times):
                watch = self.turn(**times).forwarding
                self.assertEqual(watch.count, 1)
                self.assertEqual(list(watch.events), [(1, 123.5, ms * 1_000_000, task, longest * 1_000_000)])


if __name__=='__main__':unittest.main(verbosity=2)
