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
        # Unknown fields are refused by the strict check (the Map Tool, tests); a reader skips the row (#1300).
        with self.assertRaises(MapSoundsError):
            validate(dict(doc, extra=1), strict=True)
        bad = copy.deepcopy(doc)
        bad['emitters'][0]['loudness'] = 1
        with self.assertRaises(MapSoundsError):
            validate(bad, strict=True)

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


class MalformedFileTests(unittest.TestCase):
    """Guards for FIX(map-sounds-refuse-by-name): a malformed file is refused with MapSoundsError, never a crash."""

    def assertRefused(self, raw):
        with self.assertRaises(MapSoundsError):
            load(raw)

    def test_a_huge_integer_is_refused(self):
        doc = fixture('TA')
        doc['emitters'][0]['position_cm'] = [10 ** 400, 0, 0]
        self.assertRefused(raw(doc))

    def test_an_integer_past_the_digit_limit_is_refused_by_name(self):
        # Server manager review, Dec 24: json.loads raises a plain ValueError for more than 4300 digits.
        with self.assertRaises(MapSoundsError):
            load(b'{"format": ' + b'1' * 5000 + b'}')

    def test_deep_nesting_is_refused(self):
        self.assertRefused(b'{"format":1,"x":' + b'[' * 100000 + b']' * 100000 + b'}')

    def test_object_and_list_trigger_targets_are_refused(self):
        for target in ({'a': 1}, [1]):
            doc = fixture('TA')
            doc['triggers'] = [{'id': 'Seq_0', 'on': {'event': 'level_loaded'}, 'action': 'play', 'targets': [target]}]
            with self.subTest(target=target):
                self.assertRefused(raw(doc))
        doc = fixture('TA')
        doc['triggers'] = [{'id': 'Seq_0', 'on': {'event': 'level_loaded'}, 'action': 'one_shot',
                            'targets': [{'sound': {'event': 'AUD_X.Y.Z'}, 'emitter': {'a': 1}}]}]
        self.assertRefused(raw(doc))

    def test_source_ids_refuse_dot_dot_and_edge_spaces(self):
        first = fixture('TA')['emitters'][0]['id']
        for sound in ({'event': 'a/../../../etc/x'}, {'event': 'AUD_X.Y.Z '}, {'event': ' AUD_X.Y.Z'}):
            doc = fixture('TA')
            doc['emitters'][4]['sound'] = sound
            with self.subTest(sound=sound):
                self.assertRefused(raw(doc))
        doc = fixture('TA')
        doc['emitters'][0]['id'] = first + ' '
        self.assertRefused(raw(doc))

    def test_null_distance_and_event_mode_belong_to_cue_sounds_only(self):
        doc = fixture('T2')
        doc['emitters'][0]['distance'] = None
        self.assertRefused(raw(doc))
        doc = fixture('T2')
        doc['emitters'][0]['play'] = {'mode': 'event'}
        self.assertRefused(raw(doc))

    def test_clip_paths_are_lowercase_as_the_writer_folds_them(self):
        """Tribes 2 reads paths case-insensitively; the writer lowercases (retail fx/environment/ctmelody1-4.WAV)."""
        for number_ in range(1, 5):
            name = f'fx/environment/ctmelody{number_}.WAV'
            doc = fixture('T2')
            doc['emitters'][0]['sound'] = {'clip': name}
            with self.subTest(name=name):
                self.assertRefused(raw(doc))
                doc['emitters'][0]['sound'] = {'clip': name.lower()}
                validate(doc)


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


# The rows the #657 extension adds (Dec 23): a sound heard everywhere, cues an effect plays at a point it chooses,
# a box zone with its planes and no interior values. Shapes only; the Map Tool's readers supply the real values.
BOX_PLANES = [[-1, 0, 0, 0], [1, 0, 0, 400], [0, -1, 0, 0], [0, 1, 0, 200], [0, 0, -1, 0], [0, 0, 1, 300]]
BOX = [[x, y, z] for x in (0, 400) for y in (0, 200) for z in (0, 300)]


def extended():
    doc = fixture('T2')
    doc['emitters'].append(dict(id='Precipitation', position_cm=None, sound={'clip': 'fx/environment/rain_light_1.wav'},
                                volume=[1, 1], pitch=[1, 1], distance=None, play={'mode': 'continuous'}, start='on',
                                with_weather=True))
    doc['cues'] = [
        dict(id='lightning.thunder', volume=[1, 1], pitch=[1, 1], distance=None,
             sound={'choices': [dict(clip=f'fx/environment/ctmelody{n}.wav', weight=2, volume=1, pitch=1)
                                for n in range(1, 5)]},
             delay={'speed_m_s': 330, 'horizontal': True}),
        dict(id='lightning.strike', volume=[1, 1], pitch=[1, 1], sound={'clip': 'fx/misc/lightning_impact.wav'},
             distance=dict(attenuate=True, spatial=True, model='linear', inner_cm=1000, outer_cm=60000, lpf=None)),
    ]
    doc['zones'].append(dict(id='WaterBlock_1', kind='reverb', enabled=True, priority=0,
                             hull={'pieces': [BOX], 'planes': [BOX_PLANES]},
                             reverb=dict(apply=True, preset='Underwater', volume=1.0, fade_s=0)))
    doc['zones'].append(dict(id='InteriorInstance_3', kind='reverb', enabled=True, priority=1,
                             hull={'pieces': [BOX], 'planes': [BOX_PLANES]},
                             reverb=dict(apply=True, preset='StoneRoom', volume=1.0, fade_s=0)))
    return doc


class ExtensionTests(unittest.TestCase):
    """Rain without a position, thunder and strike cues, underwater boxes and hull planes (#657, Dec 23)."""

    def assertRejected(self, doc):
        with self.assertRaises(MapSoundsError):
            validate(doc, strict=True)

    def test_the_new_rows_validate_and_old_files_stay_valid(self):
        doc = load(raw(extended()))
        self.assertEqual([row['id'] for row in doc['cues']], ['lightning.thunder', 'lightning.strike'])
        self.assertIsNone(doc['emitters'][-1]['position_cm'])
        for game in ('TA', 'T2'):
            self.assertNotIn('cues', load(raw(fixture(game))))

    def test_a_sound_heard_everywhere_has_no_place(self):
        for change in (dict(distance=dict(attenuate=True, spatial=True, model='linear', inner_cm=0, outer_cm=1,
                                          lpf=None)),
                       dict(cone=dict(inside_degrees=0, outside_degrees=0, outside_volume=0, direction=[1, 0, 0])),
                       dict(attached_to='Mover_1'), dict(rotation=[0, 0, 0]), dict(with_weather=1)):
            bad = extended()
            bad['emitters'][-1].update(change)
            self.assertRejected(bad)

    def test_a_placed_clip_still_needs_its_distance(self):
        bad = extended()
        bad['emitters'][0]['distance'] = None
        self.assertRejected(bad)

    def test_bad_cues_are_refused(self):
        for edit in (lambda c: c.update(delay={'speed_m_s': 0, 'horizontal': True}),
                     lambda c: c.update(delay={'speed_m_s': 330}),
                     lambda c: c.update(delay={'speed_m_s': 330, 'horizontal': 1}),
                     lambda c: c.update(volume=[1, 65]),
                     lambda c: c.update(pitch=[0, 1]),
                     lambda c: c['sound']['choices'][0].update(wave='AUD.Thunder'),
                     lambda c: c['sound']['choices'][0].pop('clip'),
                     lambda c: c['sound']['choices'][0].update(clip='fx/Environment/x.wav')):
            bad = extended()
            edit(bad['cues'][0])
            self.assertRejected(bad)
        bad = extended()
        bad['cues'].append(copy.deepcopy(bad['cues'][0]))
        self.assertRejected(bad)
        self.assertRejected(dict(extended(), cues={}))

    def test_choices_do_not_mix_waves_and_clips(self):
        bad = extended()
        bad['cues'][0]['sound']['choices'][1] = dict(wave='AUD_ENV.Thunder', weight=1, volume=1, pitch=1)
        self.assertRejected(bad)

    def test_delay_belongs_to_cues_only(self):
        bad = extended()
        bad['emitters'][-1]['delay'] = {'speed_m_s': 330, 'horizontal': True}
        with self.assertRaises(MapSoundsError):
            validate(bad, strict=True)
        bad = extended()
        bad['cues'][0]['position_cm'] = [0, 0, 0]
        with self.assertRaises(MapSoundsError):
            validate(bad, strict=True)

    def test_cue_ids_are_their_own_namespace(self):
        doc = extended()
        doc['cues'][0]['id'] = doc['emitters'][0]['id']
        self.assertIs(validate(doc), doc)

    def test_a_row_placed_in_the_level_says_so_with_true_only(self):
        # T3BackEndServer#657 playback design: the export marks every row it also places as a level actor, so a
        # Starter that plays sounds.json never plays it twice.
        doc = extended()
        doc['emitters'][0]['in_level'] = True
        self.assertIs(validate(doc)['emitters'][0]['in_level'], True)
        for bad in (False, 1, 'true', None):
            doc['emitters'][0]['in_level'] = bad
            with self.subTest(bad=bad), self.assertRaises(MapSoundsError):
                validate(doc)
        # A sound heard everywhere (Tribes 2 rain) comes from the weather, never from a placed actor.
        doc['emitters'][0]['in_level'] = True
        rain = next(row for row in doc['emitters'] if row['position_cm'] is None)
        rain['in_level'] = True
        with self.assertRaises(MapSoundsError):
            validate(doc)

    def test_tribes_2_rows_follow_the_engine(self):
        # Grok's T2 review on #657: rain follows only the Weather setting (no outside_only), a room plays at level 1.0
        # (effectVolume is ignored with useRoom), and an interior wins over water, so water ranks below interiors.
        doc = validate(extended())
        rain = next(row for row in doc['emitters'] if row['id'] == 'Precipitation')
        self.assertNotIn('outside_only', rain)
        water = [row for row in doc['zones'] if row['reverb']['preset'] == 'Underwater']
        rooms = [row for row in doc['zones'] if row['reverb']['preset'] != 'Underwater']
        self.assertTrue(water and rooms)
        self.assertTrue(all(row['reverb']['volume'] == 1.0 for row in water))
        self.assertLess(max(row['priority'] for row in water), min(row['priority'] for row in rooms))

    def test_todays_fixtures_pass_byte_for_byte(self):
        for game in ('TA', 'T2'):
            self.assertEqual(load((FIXTURES / f'{game}.fixture.json').read_bytes())['set'], game)

    def test_hull_planes_match_their_pieces(self):
        for planes in ([], [BOX_PLANES, BOX_PLANES], [BOX_PLANES[:3]], [[[0, 0, 2, 1]] + BOX_PLANES[1:]],
                       [[[0, 0, 1]] + BOX_PLANES[1:]], [[BOX_PLANES[0], [0.5, 0, 0, 200]] + BOX_PLANES[2:]],
                       [[[1, 0, 0, -10]] + BOX_PLANES[1:]]):
            bad = extended()
            bad['zones'][-1]['hull']['planes'] = planes
            self.assertRejected(bad)
        doc = extended()
        doc['zones'][-1]['hull']['planes'][0][1][3] = 400.9  # within 1 cm of its corner
        self.assertIs(validate(doc), doc)
        bad = extended()
        bad['zones'][-1]['interior'] = {'exterior_volume': 1}
        self.assertRejected(bad)



def zoned():
    doc = fixture('TA')
    doc['zones'][0]['sound'] = {'sound': {'clip': 'fx/environment/hum.wav'}, 'volume': [1, 1], 'pitch': [1, 1],
                                'fade_s': 0.5}
    return doc


class ZoneSoundTests(unittest.TestCase):
    """#1300: a zone may carry a looping sound heard only inside its hull, and then needs no reverb."""

    def test_guard_a_zone_carries_a_sound_and_reverb_is_optional(self):
        doc = zoned()
        self.assertIs(validate(doc, strict=True), doc)
        doc['zones'][0]['kind'] = 'sound'
        del doc['zones'][0]['reverb']
        self.assertIs(validate(doc, strict=True), doc)
        self.assertEqual(load(raw(doc), strict=True)['zones'][0]['sound']['fade_s'], 0.5)

    def test_guard_each_kind_needs_its_own_block(self):
        doc = zoned()
        del doc['zones'][0]['reverb']
        with self.assertRaises(MapSoundsError):
            validate(doc)  # a reverb zone still needs reverb
        doc = fixture('TA')
        doc['zones'][0]['kind'] = 'sound'
        with self.assertRaises(MapSoundsError):
            validate(doc)  # a sound zone needs sound

    def test_guard_bad_zone_sounds_are_refused(self):
        for edit in (lambda s: s.update(volume=[1, 65]), lambda s: s.update(pitch=[0, 1]),
                     lambda s: s.update(fade_s=601), lambda s: s.update(sound={'clip': '../hum.wav'}),
                     lambda s: s.pop('fade_s')):
            doc = zoned()
            edit(doc['zones'][0]['sound'])
            with self.subTest(edit=edit), self.assertRaises(MapSoundsError):
                validate(doc, strict=True)


class SoundRangeTests(unittest.TestCase):
    def test_guard_engine_and_nested_volume_limits(self):
        doc = zoned()
        doc['cues'] = extended()['cues']
        doc['emitters'][0]['volume'] = [20.0, 20.0]
        doc['zones'][0]['sound']['volume'] = [0, 64]
        doc['cues'][0]['volume'] = [20, 64]
        doc['cues'][0]['sound']['choices'][0]['volume'] = 64
        self.assertEqual(load(raw(doc), strict=True), doc)
        self.assertEqual(load(raw(doc)), doc)
        for name, block, value in (
                ('emitters', doc['emitters'][0], [65, 65]),
                ('zones', doc['zones'][0]['sound'], [1, 65]),
                ('cues', doc['cues'][0], [-1, 0]),
                ('cues', doc['cues'][0]['sound']['choices'][0], 64.01)):
            with self.subTest(name=name, value=value):
                old = block['volume']
                block['volume'] = value
                notes = []
                self.assertEqual(load(raw(doc), skipped=notes)[name], doc[name][1:])
                self.assertIn(name + '[0]', notes[0])
                with self.assertRaises(MapSoundsError):
                    validate(doc, strict=True)
                block['volume'] = old

    def test_guard_bad_number_skips_its_row_and_dependents(self):
        doc = fixture('T2')
        bad, good = doc['emitters'][:2]
        bad['pitch'] = [1, 17]
        doc['triggers'] = [dict(id='start', on=dict(event='level_loaded'), action='play', targets=[bad['id']])]
        notes = []
        kept = load(raw(doc), skipped=notes)
        self.assertIn(good, kept['emitters'])
        self.assertNotIn(bad, kept['emitters'])
        self.assertEqual(kept['triggers'], [])
        self.assertEqual([n.split(':')[0] for n in notes], ['emitters[0]', 'triggers[0]'])
        for changes in (dict(volume=[False, 65]), dict(start=1), dict(play=[]), dict(pitch=[65, 'x'])):
            with self.subTest(changes=changes), self.assertRaises(MapSoundsError):
                validate(dict(doc, emitters=[dict(bad, **changes), good]))

    def test_guard_other_number_limits_still_apply(self):
        for doc, name, changes in (
                (zoned(), 'zones', dict(reverb=dict(apply=True, preset='Cave', volume=17, fade_s=1))),
                (zoned(), 'emitters', dict(fade=dict(in_s=1, in_volume=17, out_s=1, out_volume=1))),
                (extended(), 'cues', dict(delay=dict(horizontal=False, speed_m_s=0))),
                (zoned(), 'emitters', dict(play=dict(mode='repeat', count=10001, gap_s=[1, 1])))):
            with self.subTest(changes=changes):
                doc[name][0].update(changes)
                self.assertEqual(validate(doc)[name], doc[name][1:])
                with self.assertRaises(MapSoundsError):
                    validate(doc, strict=True)


class UnknownFieldTests(unittest.TestCase):
    """#1300: an unknown field leaves out only its row; the rest of the map's sounds still play."""

    def test_guard_an_unknown_field_skips_only_its_row(self):
        doc = fixture('TA')
        first, second = doc['emitters'][0]['id'], doc['emitters'][1]['id']
        doc['emitters'][0]['loudness'] = 1
        doc['zones'][0]['reverb']['wet'] = 1  # inside a block of the row
        skipped = []
        kept = validate(doc, skipped=skipped)
        self.assertNotIn(first, [row['id'] for row in kept['emitters']])
        self.assertIn(second, [row['id'] for row in kept['emitters']])
        self.assertEqual(kept['zones'], [])
        self.assertEqual(len(skipped), 2)
        self.assertTrue(any('loudness' in note for note in skipped))
        with self.assertRaises(MapSoundsError):
            validate(doc, strict=True)

    def test_guard_unknown_top_level_keys_and_sound_kinds_are_ignored(self):
        doc = fixture('T2')
        doc['future_block'] = {'anything': 1}
        doc['emitters'][0]['sound'] = {'synth': 'hum'}
        kept = load(raw(doc))
        self.assertNotIn('future_block', kept)
        self.assertEqual(len(kept['emitters']), len(doc['emitters']) - 1)

    def test_guard_a_trigger_naming_a_skipped_emitter_is_skipped_too(self):
        doc = fixture('T2')
        target = doc['emitters'][0]['id']
        doc['emitters'][0]['loudness'] = 1
        doc['triggers'] = [{'id': 'start', 'on': {'event': 'level_loaded'}, 'action': 'play', 'targets': [target]}]
        self.assertEqual(validate(doc)['triggers'], [])
        doc['triggers'][0]['targets'] = ['no_such_emitter']
        with self.assertRaises(MapSoundsError):
            validate(doc)  # an emitter that never existed still refuses the file

    def test_guard_caps_count_skipped_rows_and_run_first(self):
        doc = fixture('T2')
        row = dict(doc['emitters'][0], loudness=1)
        doc['emitters'] = [dict(row, id=f'e{i}') for i in range(map_sounds.MAX_EMITTERS + 1)]
        with self.assertRaises(MapSoundsError):
            validate(doc)  # every row would be skipped, but the list is over its cap first
        nested = b'{"format": 1, "future": ' + b'[' * 100000 + b']' * 100000 + b'}'
        with self.assertRaises(MapSoundsError):
            load(nested)  # an ignored top-level key is still parsed under the nesting limit

    def test_guard_a_trigger_with_any_target_not_kept_goes_too(self):
        doc = fixture('T2')
        kept, dropped = doc['emitters'][1]['id'], doc['emitters'][0]['id']
        doc['emitters'][0]['loudness'] = 1
        for targets in ([kept, dropped], [dropped, kept]):
            doc['triggers'] = [{'id': 'go', 'on': {'event': 'level_loaded'}, 'action': 'play', 'targets': targets}]
            with self.subTest(targets=targets):
                self.assertEqual(validate(doc)['triggers'], [])
        doc['triggers'] = [{'id': 'hit', 'on': {'event': 'level_loaded'}, 'action': 'one_shot',
                            'targets': [{'sound': {'clip': 'fx/a.wav'}, 'emitter': dropped}]}]
        self.assertEqual(validate(doc)['triggers'], [])

    def test_guard_skipped_notes_are_cleaned_cut_and_bounded(self):
        doc = fixture('T2')
        doc['emitters'][0]['bad\nkey|' + 'x' * 100] = 1
        doc['emitters'][0].update({f'k{i}': 1 for i in range(5)})
        doc['not_carried'] = [{'object': 'A', 'property': 'b', 'reason': 'c', f'n{i}': 1} for i in range(12)]
        skipped = []
        validate(doc, skipped=skipped)
        self.assertEqual(len(skipped), 13)
        self.assertNotIn('\n', skipped[0])
        self.assertNotIn('|', skipped[0])
        self.assertIn('(+3 more)', skipped[0])
        self.assertTrue(all(len(part) <= map_sounds.UNKNOWN_KEY_CHARS
                            for note in skipped for part in note.split(': unknown ')[-1].split(', ')))
        line = map_sounds.skipped_summary(skipped)
        self.assertEqual(line.count('; '), map_sounds.SKIPPED_IN_LOG)
        self.assertTrue(line.endswith('; +5 more'))

    def test_guard_other_bad_values_still_refuse_the_file(self):
        doc = fixture('T2')
        doc['emitters'][0]['volume'] = [1, '17']
        doc['emitters'][1]['loudness'] = 1
        with self.assertRaises(MapSoundsError):
            validate(doc)
        with self.assertRaises(MapSoundsError):
            validate(dict(fixture('T2'), format=2))


if __name__ == '__main__':
    unittest.main()
