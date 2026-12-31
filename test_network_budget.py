"""Offline Direct connection speed settings. No network or persistent profile."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import player_profile as profile
sys.path.insert(0, str(Path(__file__).parent / 'experimental/direct-hosting/src'))
from direct_client import DirectClient


class NetworkBudgetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(profile, 'user_profile_root', return_value=self.root))
        self.client = DirectClient(dict(format=1, hostname='localhost', public_address='127.0.0.1',
                                        https_port=18443, first_udp_port=18000, last_udp_port=18000,
                                        access_token='x'*43), test_source='127.0.0.2')

    def test_explicit_per_join_only(self):
        client = self.client
        client.begin_game_attempt()
        header = 'X-Match-Net-Rate'
        self.assertNotIn(header, client.request_headers())
        for choice in (750000, 500000, 0):
            profile.save_network_budget(choice)
            self.assertEqual(profile.load_network_budget(), choice)
            client.begin_game_attempt()
            self.assertEqual(client.request_headers().get(header), str(choice) if choice else None)
        for value in (True, -1, 100000, 500000.0, '750000'):
            with self.assertRaises(profile.ProfileError):
                profile.save_network_budget(value)
        (self.root / 'connection-rate.json').write_bytes(b'500000.0')
        self.assertEqual(profile.load_network_budget(), 0)

    def test_host_confirmation(self):
        client = self.client
        profile.save_network_budget(500000)
        client.begin_game_attempt()
        match = dict(id='a'*32, map='Katabatic', contentHash='b'*64,
                     address='127.0.0.1', port=18000, udpGrant=dict(id='c'*32, matchId='a'*32, port=18000))
        with patch('direct_client.UdpClient', return_value=Mock(port=20500)):
            for reply in (None, False, 100000, 500000.0, 500000, 750000):
                target = client._validated_target(dict(match, networkBudget=reply), 'Katabatic')
                expected = reply if type(reply) is int and reply in (500000, 750000) else None
                self.assertEqual(target.get('networkBudget'), expected)
                self.assertEqual('host default' in client.network_budget_note, expected is None)
