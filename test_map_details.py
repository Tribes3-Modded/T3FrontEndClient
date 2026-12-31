import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import unittest
from unittest.mock import Mock

import map_details
import map_info

NECRO = {'kind': 'community', 'author': 'NecroBones', 'credit': 'Original map by NecroBones',
         'description_short': '[CTF]800 points to win'}
UNKNOWN = {'kind': 'unknown', 'author': None, 'credit': map_info.CREDIT_UNKNOWN}


class Summaries(unittest.TestCase):
    def test_good_entries_are_kept_by_casefolded_id(self):
        caps = {'mapInfo': {'DMW_Confusco': NECRO, 'Acrophobia': UNKNOWN}}
        result = map_details.summaries(caps)
        self.assertEqual(result['dmw_confusco'], NECRO)
        self.assertEqual(result['acrophobia'], UNKNOWN)

    def test_a_bad_entry_is_dropped_and_never_the_rest(self):
        bad = [
            dict(NECRO, extra='x'),  # unknown key
            dict(NECRO, kind='publisher'),
            dict(NECRO, author=''),
            dict(NECRO, credit='x' * 161),
            dict(NECRO, description_short='bad\x07text'),
            dict(UNKNOWN, author='Someone'),  # an unknown author has no name
            dict(UNKNOWN, credit='Original map by Dynamix (Tribes 2)'),  # never a made-up studio
            'not a dict',
        ]
        caps = {'mapInfo': {f'M{index}': entry for index, entry in enumerate(bad)} | {'Good': NECRO}}
        self.assertEqual(list(map_details.summaries(caps)), ['good'])

    def test_absent_or_malformed_blocks_give_nothing(self):
        for caps in ({}, {'mapInfo': None}, {'mapInfo': []}, None):
            self.assertEqual(map_details.summaries(caps), {})

    def test_an_entry_with_no_credit_yet_shows_nothing(self):
        entry = {'kind': None, 'author': None, 'credit': None}
        self.assertEqual(map_details.summaries({'mapInfo': {'X': entry}}), {'x': {}})
        self.assertEqual(map_details.hover_text({}), '')

    def test_the_host_summary_is_accepted(self):
        import json
        raw = json.dumps({'format': 1, 'credit': {'kind': 'community', 'author': 'NecroBones',
                                                  'credit': 'Original map by NecroBones', 'source': 'x.vl2'},
                          'description': 'word ' * 100}).encode()
        loaded = map_info.load_entry(raw)
        entry = map_details.summaries({'mapInfo': map_info.capabilities_block({'Confusco': loaded})})['confusco']
        self.assertEqual(entry['sha256'], loaded.sha256)
        self.assertTrue(entry['description_short'].endswith('…'))


class FullText(unittest.TestCase):
    def test_the_file_hash_is_kept_and_a_bad_one_drops_the_entry(self):
        good = dict(NECRO, sha256='a' * 64)
        self.assertEqual(map_details.summaries({'mapInfo': {'X': good}})['x']['sha256'], 'a' * 64)
        self.assertEqual(map_details.summaries({'mapInfo': {'X': dict(NECRO, sha256='nope')}}), {})

    def test_the_full_text_is_requested_only_from_hosts_that_offer_it(self):
        self.assertTrue(map_details.can_request({'mapInfoRequest': map_info.REQUEST_VERSION}))
        self.assertFalse(map_details.can_request({'mapInfo': {}}))
        self.assertFalse(map_details.can_request({'mapInfoRequest': 99}))

    def test_a_fetched_document_is_validated(self):
        lobby = Mock()
        lobby._request.return_value = {'format': 1, 'quote': 'Hi'}
        self.assertEqual(map_details.fetch(lobby, 'Confusco'), {'format': 1, 'quote': 'Hi'})
        lobby._request.assert_called_once_with('map-info', {'map': 'Confusco'})
        lobby._request.return_value = {'format': 1, 'surprise': True}
        with self.assertRaises(map_info.MapInfoError):
            map_details.fetch(lobby, 'Confusco')


class Extra(unittest.TestCase):
    def test_extra_text_fields_show_with_readable_labels(self):
        self.assertEqual(map_details.extra_label('t2.musicTrack'), 'Music track')
        self.assertEqual(map_details.extra_label('t1.CTFNotes'), 'CTF notes')
        self.assertEqual(map_details.extra_label('t1.mission_info.author_note'), 'Mission info author note')
        doc = map_info.validate({'format': 1, 'extra': {'t2.musicTrack': 'lush', 't2.emptyNote': '  ',
                                                        't1.CTFNotes': 'Grab the flag'}})
        sections = map_details.details_sections('Confusco', None, doc)
        self.assertEqual(sections[1:], [('CTF notes', 'Grab the flag'), ('Music track', 'lush')])


class Display(unittest.TestCase):
    def test_hover_is_the_credit_then_the_short_description(self):
        self.assertEqual(map_details.hover_text(NECRO), 'Original map by NecroBones\n[CTF]800 points to win')
        self.assertEqual(map_details.hover_text(UNKNOWN), map_info.CREDIT_UNKNOWN)
        self.assertEqual(map_details.hover_text(None), '')

    def test_details_from_the_summary_only(self):
        self.assertEqual(map_details.details_sections('Confusco', NECRO),
                         [('Credit', 'Original map by NecroBones'), ('Description', '[CTF]800 points to win')])
        self.assertEqual(map_details.details_sections('Confusco'),
                         [('Credit', 'No credit has been published for this map yet.')])

    def test_details_from_a_full_document(self):
        doc = map_info.validate({
            'format': 1, 'display_name': 'Confusco', 'source_game': 'T2', 'game_types': ['CTF', 'Hunters'],
            'credit': {'kind': 'community', 'author': 'NecroBones', 'credit': 'Original map by NecroBones',
                       'source': 'Classic_maps_v1.vl2'},
            'description': 'Long description', 'quote': 'A quote', 'quote_by': '-- Someone',
            'briefing': 'Briefing text', 'comment_header': 'Header', 'truncated': ['briefing']})
        sections = dict(map_details.details_sections('Confusco', NECRO, doc))
        self.assertEqual(sections['About'], 'Game: Tribes 2\nSource: Classic_maps_v1.vl2\nGame types: CTF, Hunters')
        self.assertEqual(sections['Description'], 'Long description')
        self.assertEqual(sections['Quote'], 'A quote\n-- Someone')
        self.assertEqual(sections['Original map notes'], 'Header')
        self.assertIn('shortened', sections['Note'])


class LauncherSummary(unittest.TestCase):
    def test_the_launcher_reads_mapinfo_once_per_capabilities_block(self):
        from desktop_launcher import Desktop
        app = Mock(caps={'mapInfo': {'Confusco': NECRO}}, map_info_block=None, map_info={})
        self.assertEqual(Desktop.map_summary(app, 'confusco'), NECRO)
        cached = app.map_info
        self.assertIs(Desktop.map_summary(app, 'Confusco') and app.map_info, cached)
        self.assertIsNone(Desktop.map_summary(app, None))
        app.caps = {'matchStartEnabled': False}  # an older host: no credits, nothing breaks
        self.assertIsNone(Desktop.map_summary(app, 'Confusco'))


class Columns(unittest.TestCase):
    ROW = {'id': 'DMW_TWLKatabatic_T2', 'label': 'DMW_TWLKatabatic_T2', 'gameTag': 'T2', 'manifestHash': 'b' * 64}

    LISTING = {'name': 'Katabatic', 'game': 'T2', 'source_version': 'TWL', 'version': '2026.12.06.003'}

    def test_listing_fields_are_checked_one_by_one(self):
        caps = {'mapListingVersion': 1, 'mapListing': {
            'DMW_TWLKatabatic_T2': self.LISTING, 'Original': {'name': 'Original', 'game': 'T3'},
            'Later': dict(self.LISTING, author_key='DMW'),  # a field added later is ignored, not fatal
            'Q3': dict(self.LISTING, game='Q3'), 'Date': dict(self.LISTING, version='2026.12.6.3'),
            'Blank': {}, 'Junk': {'name': '', 'game': 'Q3'}, 'NotDict': 'x'}}
        result = map_details.listings(caps)
        partial = {key: value for key, value in self.LISTING.items()}
        self.assertEqual(result, {
            'dmw_twlkatabatic_t2': self.LISTING, 'original': {'name': 'Original', 'game': 'T3'},
            'later': self.LISTING, 'q3': {key: value for key, value in partial.items() if key != 'game'},
            'date': {key: value for key, value in partial.items() if key != 'version'}})

    def test_a_listing_of_another_shape_or_none_is_ignored(self):
        for caps in ({'mapListing': {'X': self.LISTING}}, {'mapListingVersion': 2, 'mapListing': {'X': self.LISTING}},
                     {'mapListingVersion': 1, 'mapListing': []}, {}, None):
            self.assertEqual(map_details.listings(caps), {})

    def test_the_host_listing_is_accepted(self):
        import json
        raw = json.dumps({'format': 1, 'display_name': 'Katabatic', 'source_game': 'T2',
                          'source_version': 'TWL'}).encode()
        block = map_info.listing_block({'DMW_TWLKatabatic_T2': map_info.load_entry(raw)},
                                       versions={'DMW_TWLKatabatic_T2': '2026.12.06.003'})
        self.assertEqual(map_details.listings({'mapListingVersion': map_info.LISTING_VERSION, 'mapListing': block}),
                         {'dmw_twlkatabatic_t2': self.LISTING})

    def test_friendly_name_falls_back_to_the_id_without_key_tag_or_version(self):
        for raw, name in (('DMW_TWLKatabatic_T2', 'TWL Katabatic'), ('DMW_DangerousCrossing_TA_003', 'Dangerous Crossing'),
                          ('Arx Novena (TA)', 'Arx Novena'), ('DMW_Katabatic_T2_v003', 'Katabatic'),
                          ('Raindance', 'Raindance'), ('T2', 'T2')):
            self.assertEqual(map_details.plain_name(raw), name)

    def test_columns_come_from_the_listing_when_the_host_sends_it(self):
        self.assertEqual(map_details.map_columns(self.ROW, self.LISTING),
                         {'name': 'Katabatic', 'game': 'T2', 'source_version': 'TWL', 'version': '2026.12.06.003'})

    def test_an_older_host_still_gets_every_column(self):
        self.assertEqual(map_details.map_columns(self.ROW),
                         {'name': 'TWL Katabatic', 'game': 'T2', 'source_version': '', 'version': 'b' * 8})


    def test_picker_uses_listing_fields_and_keeps_split_editions_selectable(self):
        labels = {'DraftT2026': 'ArxNovena TA v014', 'DraftT2027': 'ArxNovena (TA)',
                  'Beggar2026': "Beggar's Run TWL (T2 2026)", 'Drydock': 'Drydock',
                  'HighOctane2026': 'High Octane (2026)', 'NewMap': 'New Map'}
        listing = {'name': 'Arx Novena', 'game': 'TA', 'source_version': '2016'}
        caps = {'mapListingVersion': 1, 'mapListing': {
            'draftt2026': listing, 'DraftT2027': dict(listing, name='arx novena'),
            'HighOctane2026': {'game': 'T2'},
        }}
        self.assertEqual(map_details.picker_labels(labels, caps), {
            'DraftT2026': 'Arx Novena (DraftT2026) : TA : 2016',
            'DraftT2027': 'arx novena (DraftT2027) : TA : 2016',
            'Beggar2026': "Beggar's Run TWL : T2 : 2026",
            'Drydock': 'Drydock : T3 : Retail',
            'HighOctane2026': 'High Octane : T2 : 2026',
            'NewMap': 'New Map : — : —',
        })
        fallback = map_details.picker_labels(labels, dict(caps, mapListingVersion=2))
        self.assertEqual(fallback['DraftT2026'], 'Arx Novena : TA : v014')
        self.assertEqual(fallback['Drydock'], 'Drydock : T3 : Retail')

    def test_search_finds_the_friendly_name_and_the_raw_id(self):
        columns = map_details.map_columns(self.ROW, {'name': 'Katabatic'})
        for query in ('kata', 'DMW_TWL', '', '  KATABATIC '):
            self.assertTrue(map_details.matches(query, self.ROW, columns))
        self.assertFalse(map_details.matches('crossing', self.ROW, columns))


if __name__ == '__main__':
    unittest.main()
