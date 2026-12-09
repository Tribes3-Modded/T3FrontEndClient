"""Lobby lists show any server match mode; the create picker maps labels back to codes (M10, #288)."""
import unittest

import community_transport as transport


class ListedMatchModeTest(unittest.TestCase):
    def test_arena_is_a_known_mode_with_short_labels(self):
        self.assertEqual(transport.MATCH_MODE_LABELS['ta_arena'], 'Arena (Tribes: Ascend)')
        self.assertEqual(transport.MODE_SHORT_LABELS['ta_arena'], 'Arena')
        self.assertEqual(transport.mode_code('Arena (Tribes: Ascend)'), 'ta_arena')
        self.assertEqual(transport.mode_code('Team Deathmatch'), 'tdm')
        self.assertEqual(transport.mode_code('Unknown'), transport.CAPTURE_THE_FLAG)

    def test_lists_accept_well_formed_unknown_modes_only(self):
        for mode in ('ctf', 'ta_arena', 't2_arena', 'dm'):
            self.assertIsNotNone(transport.LISTED_MODE.fullmatch(mode), mode)
        for mode in ('', 'Arena', '1v1', 'x' * 17, 'ta-arena'):
            self.assertIsNone(transport.LISTED_MODE.fullmatch(mode), mode)


if __name__ == '__main__':
    unittest.main()
