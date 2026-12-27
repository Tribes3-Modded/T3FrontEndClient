"""An ENV pack with a reverb table through the whole join path, with every published file (#920, T3BackEndServer#1333).

The download check, the cache, client preparation, the claimed game, verified_sound_packs and the map's zone rows run
as at a join, with the published paths of T2-ENV and TA-ENV 2026.11.29.001 (every T2 file, every TA folder); only
cooked bytes are synthetic. pack.json is the published descriptor (waves and most events left out) with the table sound_reverb.py
writes, so a pack with something new in it fails here and not at a player's join (#938's lesson)."""
import hashlib
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import unittest

import client_entry
import sound_packs
import test_client_preparation as preparation_tests
from client_preparation import MAP_SOUNDS_STAGED
from map_sounds import validate
from test_map_sound_zones import REVERB, zone

FIXTURES = Path(__file__).resolve().parent / 'testdata' / 'sound_packs'
GAMES = {'T2': 'tribes2', 'TA': 'ascend'}
# (pack, set, version, preset, table key, whole list): T2-ENV stages every published file. TA-ENV stages one file from
# each of its 396 published folders (#938 was an unknown folder): all 3,346 would take this module past 10 s on CI.
PUBLISHED = (('T2-ENV', 'T2', '2026.11.29.001', 'Underwater', 'underwater', True),
             ('TA-ENV', 'TA', '2026.11.29.001', 'StoneRoom', 'stoneroom', False))


class ReverbPackJoinPathTests(unittest.TestCase):
    inventory = preparation_tests.ClientPreparationTest.inventory
    prepare = preparation_tests.ClientPreparationTest.prepare
    claim = preparation_tests.ClientPreparationTest.claim

    def setUp(self):
        preparation_tests.ClientPreparationTest.setUp(self)
        self.addCleanup(self.tmp.cleanup)

    def rows(self, pack_id, version, descriptor, whole):
        """Preparation rows for the published pack (every file, or one per folder), from the download cache."""
        cache = sound_packs.SoundPackCache(self.workspace, 'test')
        paths = json.loads((FIXTURES / f'{pack_id}-{version}-paths.json').read_text(encoding='utf-8'))['paths']
        self.assertIn('pack.json', paths)
        if not whole:
            folders = {}
            for path in paths:
                folders.setdefault(path.rsplit('/', 1)[0] if '/' in path else path, path)
            paths = sorted(folders.values())
        rows = []
        for path in paths:
            raw = descriptor if path == 'pack.json' else b'cooked'  # one cached file: the guard is the paths
            row = {'path': path, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
            stored = cache.file(row['sha256'])
            if not stored.exists():
                stored.parent.mkdir(parents=True, exist_ok=True)
                stored.write_bytes(raw)
            rows.append((dict(row, path=f'sound-packs/{pack_id}/pack.json') if path == 'pack.json' else row, stored))
        return rows, len(paths)

    def zone_calls(self, run, waves, sound_set, preset):
        sounds = validate({'format': 1, 'set': sound_set, 'source_game': GAMES[sound_set], 'emitters': [],
                           'zones': [zone('room', 0, 500, clip=None, kind='reverb', reverb=dict(REVERB, preset=preset))],
                           'triggers': [], 'not_carried': []}, strict=True)
        raw = json.dumps(sounds).encode()
        (run / MAP_SOUNDS_STAGED).write_bytes(raw)
        row = {'path': 'lua/KataT2/sounds.json', 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
        out = io.StringIO()
        with redirect_stdout(out):
            lines = client_entry._map_sound_calls('KataT2', run, row, waves, False)
        return [line for line in lines if 'row.map_zones=' in line], out.getvalue()

    def test_guard_the_whole_published_packs_with_a_reverb_table_reach_the_zone_player(self):
        # Guard for zone-reverb-from-pack (#920): both packs' published files, prepared and claimed together as
        # at a join; with the table each pack's preset reaches the map's zone row, and the published descriptor
        # without it (today's store) joins as before, the reverb skipped by name.
        rows, counts, descriptors = [], {}, {}
        for pack_id, sound_set, version, _, _, whole in PUBLISHED:
            descriptor = (FIXTURES / f'{pack_id}.reverb.fixture.json').read_bytes()
            sound_packs._check_pack_json(descriptor, pack_id)  # the download check takes the table
            pack_rows, counts[sound_set] = self.rows(pack_id, version, descriptor, whole)
            rows += pack_rows
            descriptors[pack_id] = descriptor
        record = self.claim(self.prepare(sound_packs=rows))
        run = Path(record['run'])
        for sound_set, count in counts.items():
            cooked = run / 'game/Topaz/Content/Community/SoundPacks' / sound_set / 'ENV'
            self.assertEqual(sum(1 for path in cooked.rglob('*') if path.is_file()), count - 1)
        waves = {}
        catalog = client_entry.verified_sound_packs(run, {}, [], record['sound_packs'], run, wave_index=waves)
        self.assertNotIn('reverb', json.dumps(catalog))  # the table stays out of the Lua catalog
        for pack_id, sound_set, _, preset, key, _ in PUBLISHED:
            with self.subTest(pack=pack_id):
                self.assertEqual((run / f'sound-packs/{pack_id}/pack.json').read_bytes(), descriptors[pack_id])
                self.assertIn('ENV', catalog['packs'][sound_set])
                table = json.loads(descriptors[pack_id])['reverb']
                self.assertEqual(len(waves['reverb:' + sound_set]), len(table))
                zones, log = self.zone_calls(run, waves, sound_set, preset)
                self.assertEqual(len(zones), 1)
                effect = waves['reverb:' + sound_set][key]
                self.assertIn(client_entry.pack_lua({'effect': effect, 'volume': 1.0, 'fade': 0.5}), zones[0])
                self.assertIn('with_reverb=1|left_out=none', log)
        # The same descriptors without the table, as the store holds them today.
        old = run / 'old'
        old_rows = []
        for pack_id, sound_set, _, preset, _, _ in PUBLISHED:
            document_ = json.loads(descriptors[pack_id])
            document_.pop('reverb')
            raw = json.dumps(document_).encode()
            path = old / f'sound-packs/{pack_id}/pack.json'
            path.parent.mkdir(parents=True)
            path.write_bytes(raw)
            old_rows.append({'path': f'sound-packs/{pack_id}/pack.json', 'bytes': len(raw),
                             'sha256': hashlib.sha256(raw).hexdigest()})
        waves = {}
        client_entry.verified_sound_packs(old, {}, [], old_rows, old, wave_index=waves)
        for pack_id, sound_set, _, preset, _, _ in PUBLISHED:
            with self.subTest(pack=pack_id, table=False):
                self.assertEqual(waves['reverb:' + sound_set], {})
                zones, log = self.zone_calls(run, waves, sound_set, preset)
                self.assertEqual(zones, [])
                self.assertIn('with_sound=0|left_out=reverb_no_preset=1', log)

if __name__ == '__main__':
    unittest.main()
