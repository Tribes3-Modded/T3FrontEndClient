"""FIX(client-rules) T3BackEndServer#992: match settings the game script reads, as the Starter checks them."""
import contextlib
import io
import unittest
from unittest.mock import patch

import client_entry
import community_transport
from community_transport import (CLIENT_RULES_HEADER, CommunityClient, CommunityError, client_rules_header,
                                read_client_rules_header)

KNOWN = {'vehicle.sample_control': ('none', 'mouse'), 'vehicle.sample_damping': ()}
RULES = {'vehicle': {'sample_control': 'mouse', 'sample_damping': 0.15, 'sample_free': True}}


class ClientRulesTests(unittest.TestCase):
    def target(self, spectator=False, **match):
        client = object.__new__(CommunityClient)
        client.map_label, client.policy, client.test_source = (lambda name: name), None, None
        reply = {'map': 'Katabatic', 'contentHash': 'a' * 64, 'id': 'a' * 32, 'address': '127.0.0.1', 'port': 7777, **match}
        with patch('community_transport.destination', side_effect=lambda value, *a, **k: value):
            return client._validated_target(reply, 'Katabatic', spectator=spectator)

    def test_a_player_gets_the_rules_and_a_spectator_does_not(self):
        self.assertEqual(self.target(clientRules=RULES)['clientRules'], RULES)
        self.assertNotIn('clientRules', self.target())
        self.assertNotIn('clientRules', self.target(spectator=True, role='spectator', clientRules=RULES))

    def test_a_value_that_is_not_plain_refuses_the_match(self):
        for bad in (None, {}, {'vehicle': {}}, {'vehicle': {'a-b': 1}}, {'vehicle': {'a': None}}, {'vehicle': {'a': [1]}},
                    {'vehicle': {'a': 'two words'}}, {'vehicle': {'a': float('nan')}}):
            with self.subTest(bad=bad), self.assertRaises(CommunityError):
                self.target(clientRules=bad)

    def test_the_starter_knows_the_vehicle_handling(self):
        client = object.__new__(CommunityClient)
        client.authority, client.starter_release = 'host', None
        known = read_client_rules_header([client.request_headers()[CLIENT_RULES_HEADER]])
        self.assertEqual(known['vehicle.handling'], ('simple', 'full'))

    def test_the_starter_says_which_rules_it_knows(self):
        client = object.__new__(CommunityClient)
        client.authority, client.starter_release = 'host', None
        with patch.dict(community_transport.CLIENT_RULES, KNOWN, clear=True):
            self.assertEqual(client.request_headers()[CLIENT_RULES_HEADER], client_rules_header(KNOWN))
            self.assertEqual(read_client_rules_header([client.request_headers()[CLIENT_RULES_HEADER]]), KNOWN)

    def test_only_a_private_player_match_may_carry_them(self):
        base = ['--endpoint', '127.0.0.1:7777', '--expected-map', 'Katabatic', '--expected-content-hash', 'a' * 64,
                '--client-rules', '{"vehicle":{"a":1}}']
        for extra in (['--public-session'], ['--spectate', '--match-id', 'a' * 32, '--watch-id=' + 'a' * 43]):
            with self.subTest(extra=extra[0]), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaisesRegex((ValueError, SystemExit), 'private player match'):
                client_entry.main(base + extra)


if __name__ == '__main__':
    unittest.main()
