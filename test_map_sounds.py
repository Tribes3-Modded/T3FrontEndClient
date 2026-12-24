"""Map sounds contract: lua/<id>/sounds.json (#657, Tribes3MapTool#556)."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import map_sounds
from map_sounds import MapSoundsError, load, load_optional, validate

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / 'testdata' / 'map_sounds'


def fixture(game):
    return json.loads((FIXTURES / f'{game}.fixture.json').read_text(encoding='utf-8'))


def raw(doc):
    return json.dumps(doc).encode()


class FixtureTests(unittest.TestCase):
    def test_both_games_fixtures_validate(self):
        for game, emitters, zones in (('TA', 6, 1), ('T2', 2, 0)):
            doc = load((FIXTURES / f'{game}.fixture.json').read_bytes())
            self.assertEqual((len(doc['emitters']), len(doc['zones'])), (emitters, zones), game)

    def test_ta_fixture_covers_every_kind_of_row(self):
        doc = fixture('TA')
        modes = {row['play']['mode'] for row in doc['emitters']}
        self.assertEqual(modes, {'continuous', 'repeat', 'event'})
        self.assertIn('off', {row['start'] for row in doc['emitters']})
        self.assertTrue(any('attached_to' in row for row in doc['emitters']))
        self.assertTrue(any(row['distance'] and row['distance']['lpf'] for row in doc['emitters']))
        self.assertEqual(doc['zones'][0]['reverb']['preset'], 'StoneRoom')

    def test_no_fallback_radius_of_ours_in_the_fixtures(self):
        for game in ('TA', 'T2'):
            for row in fixture(game)['emitters']:
                if row['distance']:
                    self.assertNotEqual(row['distance']['outer_cm'], 3000, game)


class CompatibilityTests(unittest.TestCase):
    """Guards for FIX(map-sounds-optional): maps without the file keep working everywhere."""

    def test_a_map_without_sounds_json_loads_as_none(self):
        with TemporaryDirectory() as folder:
            self.assertIsNone(load_optional(folder))

    def test_a_map_with_sounds_json_loads_it(self):
        with TemporaryDirectory() as folder:
            (Path(folder) / map_sounds.FILE_NAME).write_bytes((FIXTURES / 'T2.fixture.json').read_bytes())
            self.assertEqual(load_optional(folder)['set'], 'T2')

    def test_the_file_sits_beside_map_json(self):
        self.assertEqual(map_sounds.map_path('DMW_Katabatic_TA'), 'lua/DMW_Katabatic_TA/sounds.json')


class RejectionTests(unittest.TestCase):
    def assertRejected(self, doc):
        with self.assertRaises(MapSoundsError):
            validate(doc)

    def test_format_and_unknown_fields(self):
        doc = fixture('T2')
        self.assertRejected(dict(doc, format=2))
        self.assertRejected(dict(doc, format=True))
        self.assertRejected(dict(doc, extra=1))
        bad = copy.deepcopy(doc)
        bad['emitters'][0]['loudness'] = 1
        self.assertRejected(bad)

    def test_set_and_game_must_match(self):
        self.assertRejected(dict(fixture('T2'), source_game='ascend'))

    def test_sound_names_exactly_one_source(self):
        bad = fixture('T2')
        bad['emitters'][0]['sound'] = {'clip': 'fx/a.wav', 'event': 'A.B'}
        self.assertRejected(bad)
        bad['emitters'][0]['sound'] = {'clip': '../a.wav'}
        self.assertRejected(bad)
        bad['emitters'][0]['sound'] = {'choices': [{'wave': 'A.B', 'weight': 0, 'volume': 1, 'pitch': 1}]}
        self.assertRejected(bad)

    def test_ranges_and_distances(self):
        bad = fixture('T2')
        bad['emitters'][0]['volume'] = [1.0, 0.5]
        self.assertRejected(bad)
        bad = fixture('T2')
        bad['emitters'][0]['distance']['inner_cm'] = bad['emitters'][0]['distance']['outer_cm'] + 1
        self.assertRejected(bad)
        bad = fixture('T2')
        bad['emitters'][0]['distance']['model'] = 'custom'
        self.assertRejected(bad)
        bad = fixture('T2')
        bad['emitters'][0]['position_cm'] = [0, 0]
        self.assertRejected(bad)

    def test_repeat_needs_a_count_and_gap(self):
        bad = fixture('T2')
        bad['emitters'][1]['play'] = {'mode': 'repeat', 'count': 0, 'gap_s': [10.0, 30.0]}
        self.assertRejected(bad)
        bad['emitters'][1]['play'] = {'mode': 'repeat', 'count': -1, 'gap_s': [30.0, 10.0]}
        self.assertRejected(bad)

    def test_duplicate_ids_and_keys(self):
        bad = fixture('T2')
        bad['emitters'][1]['id'] = bad['emitters'][0]['id']
        self.assertRejected(bad)
        with self.assertRaises(MapSoundsError):
            load(b'{"format": 1, "format": 1}')
        with self.assertRaises(MapSoundsError):
            load(b'{"format": NaN}')

    def test_relative_placement_needs_a_mover(self):
        bad = fixture('TA')
        row = next(row for row in bad['emitters'] if 'attached_to' in row)
        row.pop('attached_to')
        if 'relative_cm' not in row:
            row['relative_cm'] = [0, 0, 0]
        self.assertRejected(bad)

    def test_zone_hull_and_interior(self):
        bad = fixture('TA')
        bad['zones'][0]['hull']['pieces'] = [[[0, 0, 0]] * 3]
        self.assertRejected(bad)
        bad = fixture('TA')
        bad['zones'][0]['interior'].pop('interior_lpf')
        self.assertRejected(bad)

    def test_size_limit(self):
        with self.assertRaises(MapSoundsError):
            load(b' ' * (map_sounds.MAX_BYTES + 1))


class TriggerTests(unittest.TestCase):
    def doc(self, *triggers):
        doc = fixture('TA')
        doc['triggers'] = list(triggers)
        return doc

    def test_every_trigger_kind_validates(self):
        emitter = fixture('TA')['emitters'][4]['id']
        validate(self.doc(
            {'id': 'Seq_0', 'on': {'event': 'level_loaded'}, 'action': 'play', 'targets': [emitter]},
            {'id': 'Seq_1', 'on': {'event': 'generator', 'generator': 'GenA', 'state': 'off'}, 'action': 'stop',
             'targets': [emitter]},
            {'id': 'Seq_2', 'on': {'event': 'sequence', 'sequence': 'Matinee_0', 'time_s': 4.5}, 'action': 'one_shot',
             'targets': [{'sound': {'event': 'AUD_X.Y.Z'}, 'position_cm': [1, 2, 3]},
                         {'sound': {'event': 'AUD_X.Y.Z'}, 'emitter': emitter}]}))

    def test_triggers_only_name_emitters_in_the_file(self):
        with self.assertRaises(MapSoundsError):
            validate(self.doc({'id': 'Seq_0', 'on': {'event': 'level_loaded'}, 'action': 'play',
                               'targets': ['Nowhere']}))
        with self.assertRaises(MapSoundsError):
            validate(self.doc({'id': 'Seq_0', 'on': {'event': 'timer'}, 'action': 'play',
                               'targets': [fixture('TA')['emitters'][0]['id']]}))


if __name__ == '__main__':
    unittest.main()
