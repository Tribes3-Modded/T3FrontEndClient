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


class CreateLobbyMapTest(unittest.TestCase):
    def test_only_explicit_empty_ctf_omits_the_legacy_ctf_mode(self):
        import map_details
        ctf = transport.MATCH_MODE_LABELS['ctf']
        arena = transport.MATCH_MODE_LABELS['ta_arena']
        self.assertEqual(map_details.create_mode_labels(None), [ctf])
        self.assertEqual(map_details.create_mode_labels({'ta_arena': ['AirArena']}), [ctf, arena])
        self.assertEqual(map_details.create_mode_labels({'ctf': [], 'ta_arena': ['AirArena']}), [arena])
        self.assertEqual(map_details.create_mode_labels({'ctf': [], 'ta_arena': []}), [])

    def test_map_list_shows_only_maps_declaring_the_selected_mode(self):
        import map_details
        maps = [{'id': 'Drydock', 'label': 'Drydock'}, {'id': 'DMW_AirArena', 'label': 'Air Arena'}]
        modes = {'ctf': ['Drydock'], 'ta_arena': ['DMW_AirArena']}
        self.assertEqual([m['id'] for m in map_details.for_mode(maps, modes, 'ctf')], ['Drydock'])
        self.assertEqual([m['id'] for m in map_details.for_mode(maps, modes, 'ta_arena')], ['DMW_AirArena'])
        # Older hosts list no modes: the catalog stays as it is.
        self.assertEqual(map_details.for_mode(maps, {}, 'ctf'), maps)
        self.assertEqual(map_details.for_mode(maps, None, 'ctf'), maps)

    def test_picker_shows_the_export_number_from_the_store_version(self):
        import map_details, map_info
        caps = {'mapListingVersion': map_info.LISTING_VERSION,
                'mapListing': {'DMW_AirArena': {'name': 'Air Arena', 'game': 'TA', 'version': '2026.12.09.002'},
                               'DMW_Hollow': {'name': 'Hollow', 'game': 'TA', 'source_version': 'June 2012',
                                              'version': '2026.12.09.004'}}}
        labels = map_details.picker_labels({'DMW_AirArena': 'Air Arena', 'DMW_Hollow': 'Hollow', 'DMW_Old': 'Old Map'},
                                           caps)
        self.assertEqual(labels['DMW_AirArena'], 'Air Arena : TA : v002')
        self.assertEqual(labels['DMW_Hollow'], 'Hollow : TA : June 2012')  # the source edition still wins
        self.assertEqual(labels['DMW_Old'], 'Old Map : — : —')


if __name__ == '__main__':
    unittest.main()
