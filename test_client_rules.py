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

    def test_guard_the_beowulf_advertises_all_full_drive_rules(self):
        client = object.__new__(CommunityClient)
        client.authority, client.starter_release = 'host', None
        known = read_client_rules_header([client.request_headers()[CLIENT_RULES_HEADER]])
        tank = {
            'engine_torque': 7000, 'engine_damping': 3.5, 'inside_track_torque': 0.225, 'turn_in_place': 0.45,
            'gravity': 1040, 'gravity_scale': 2, 'boost_multiplier': 1.5, 'max_speed': 1800, 'energy_pool': 100,
            'boost_use': 25, 'energy_recharge': 10, 'dive_multiplier': 1.1, 'mass': 200.9, 'half_track': 141.3,
            'physics_step': 0.02, 'solver_iterations': 8,
        }
        for name in tank:
            self.assertEqual(known['vehicle.assault_tank_' + name], ())
        vehicle = {'handling': 'full', **{'assault_tank_' + key: value for key, value in tank.items()}}
        self.assertEqual(self.target(clientRules={'vehicle': vehicle})['clientRules']['vehicle'], vehicle)
        # A host without the drive sends no gate. The Starter never supplies one on its own.
        old = {'vehicle': {'handling': 'full'}}
        self.assertEqual(self.target(clientRules=old)['clientRules'], old)

    def test_guard_beowulf_boost_threshold_is_advertised_and_optional(self):
        client = object.__new__(CommunityClient)
        client.authority, client.starter_release = 'host', None
        known = read_client_rules_header([client.request_headers()[CLIENT_RULES_HEADER]])
        self.assertEqual(known['vehicle.assault_tank_boost_minimum'], ())
        for value in (None, 0, 5, 90):
            vehicle = {'handling': 'full', 'assault_tank_engine_torque': 7000}
            if value is not None:
                vehicle['assault_tank_boost_minimum'] = value
            self.assertEqual(self.target(clientRules={'vehicle': vehicle})['clientRules']['vehicle'], vehicle)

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
