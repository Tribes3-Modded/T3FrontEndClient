import json
import unittest
from unittest.mock import Mock, patch

from community_transport import (CommunityClient, CommunityError, DEFAULT_SPEED_CAPS,
                                 decode_match_rule_preset, validated_speed_caps)


class SpeedCapsContract(unittest.TestCase):
    def test_caps_are_complete_and_strictly_integral(self):
        caps = {'light': 1000, 'medium': 0, 'heavy': 1}
        self.assertEqual(validated_speed_caps(caps), caps)
        self.assertIsNot(validated_speed_caps(caps), caps)
        invalid = [True, None, [], {}, {'light': 50}, dict(caps, vehicle=35)]
        invalid.extend(dict(caps, heavy=x) for x in (-1, 1001, True, 0.5, '42', None))
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validated_speed_caps(value)
        for preset in ({'version': 1, 'speedCaps': caps}, {'version': 1, 'weather': False}):
            self.assertEqual(decode_match_rule_preset(json.dumps(preset).encode()), preset)
        with self.assertRaises(ValueError):
            decode_match_rule_preset(b'{"version":1,"speedCaps":{"light":1,"light":2,"medium":0,"heavy":0}}')

    @patch('community_transport.destination', return_value='test-endpoint')
    def test_only_a_validated_player_receives_caps(self, _destination):
        client = CommunityClient.__new__(CommunityClient)
        client.policy, client.test_source = {}, None
        client.map_label = Mock(return_value='Map')
        match = dict(id='b'*32, contentHash='c'*64, address='host', port=1234)
        self.assertNotIn('speedCaps', client._validated_target(match, 'Map'))
        match['speedCaps'] = dict(DEFAULT_SPEED_CAPS, medium=210)
        target = client._validated_target(match, 'Map')
        self.assertEqual(target['speedCaps'], match['speedCaps'])
        self.assertIsNot(target['speedCaps'], match['speedCaps'])
        watch = client._validated_target(dict(match, role='spectator'), 'Map', spectator=True)
        self.assertNotIn('speedCaps', watch)
        match['speedCaps']['medium'] = True
        with self.assertRaisesRegex(CommunityError, 'Invalid match speed caps'):
            client._validated_target(match, 'Map')
