"""Offline TA-VEH cache and per-match mounting checks. No game files or store requests."""
import hashlib
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import asset_pack_contract
import asset_packs
import vehicle_assets as vehicles


def digest(data):
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def announce(pack):
    return {'style': 'source_game_default', 'packs': [pack]}


class VehicleVersionTests(unittest.TestCase):
    def test_mesh_repair_only_accepts_reviewed_export_and_reverses_nested_pose_in_order(self):
        bind = vehicles.vehicle_bind
        with self.assertRaises(asset_packs.AssetPackRefused):
            bind.corrected_positions(b'unknown cook')
        import math
        half = math.sqrt(0.5)
        root = (0, 0, half, half, 11, 22, 33)
        child = (half, 0, 0, half, 1, 2, 3)
        local = bind._undo_pose(bind._undo_pose((14, 26, 40), root), child)
        for value, expected in zip(local, (3, 4, 5)):
            self.assertAlmostEqual(value, expected)

    def test_rigid_body_and_chaingun_use_separate_bone_maps_and_verified_output(self):
        # Synthetic rigid sections only. No game data in this fixture.
        import struct
        bind = vehicles.vehicle_bind
        data = bytearray(996548)
        for joint in range(104):
            struct.pack_into('<i', data, 2443 + joint * 12, -1 if not joint else 0)
            struct.pack_into('<7d', data, 3687 + joint * 80, 0, 0, 0, 1, joint, 0, 1)
        struct.pack_into('<H', data, 13530, 1)
        struct.pack_into('<H', data, 13701, 2)
        expected = data.copy()
        for i in range(23212):
            x = 1 if i < 13921 else 2
            struct.pack_into('<3f', expected, 160808 + i * 12, -x, 0, -2)
        layout = replace(bind.TANK, source_sha=digest(data)['sha256'], position_sha=digest(expected)['sha256'])
        before = bytes(data)
        self.assertEqual(bind.corrected_positions(before, layout), expected)
        self.assertEqual(data, before)
        with self.assertRaises(asset_packs.AssetPackRefused):
            bind.corrected_positions(before, replace(layout, position_sha='0'*64))

    def test_uv_direction_and_mirrored_section_keep_normals_and_degenerate_fallback(self):
        import struct
        bind = vehicles.vehicle_bind
        raw = bytearray(996548)
        frames = 160808 + 23212 * 12 + 26
        coords = frames + 23212 * 8 + 8
        expected = raw.copy()
        for data in (raw, expected):
            # The remaining faces have collapsed UVs.
            struct.pack_into('<6H', data, 13948, 0, 1, 2, 3, 4, 5)
            for i in range(7):
                x, y = [(0, 0), (2, 0), (0, 2)][i % 3]
                struct.pack_into('<3f', data, 160808 + i * 12, x, y, 0)
                struct.pack_into('<2e', data, coords + i * 8, x if i < 3 else -x, y)
                struct.pack_into('<8b', data, frames + i * 8, 0, 127, 0, 127, 0, 0, 127, -127)
        for i in range(6):
            struct.pack_into('<3b', expected, frames + i * 8, 127 if i < 3 else -127, 0, 0)
        layout = replace(bind.TANK, render_sha=digest(expected)['sha256'])
        with patch.object(bind, 'corrected_positions', return_value=bytes(raw)):
            self.assertEqual(bind.corrected_render(b'fixture', layout), expected)
            with self.assertRaises(asset_packs.AssetPackRefused):
                bind.corrected_render(b'fixture', replace(layout, render_sha='0'*64))

    def test_exact_layouts_reject_unreviewed_cooks(self):
        bind = vehicles.vehicle_bind
        for layout, offsets in ((bind.TANK, (160808, 810812)), (bind.TERMINAL, (24432, 122684)),
                                (bind.PAD, (67864, 313572))):
            self.assertEqual((layout.positions, layout.weights), offsets)
            with self.assertRaises(asset_packs.AssetPackRefused):
                bind.corrected_render(b'unknown cook', layout)
        self.assertEqual(vehicles._layouts(vehicles.STATION), (bind.TERMINAL, bind.PAD))
        self.assertEqual(vehicles._layouts(vehicles.VEHICLE), (bind.TANK,))

    def test_the_published_ta_base_manifest_is_the_pinned_station_cook(self):
        # Guard for ta-base-station-repin: the exact store manifest of TA-BASE 2026.12.21.001 (T3BackEndServer#872)
        # passes the station inventory, and its terminal and pad meshes are the bytes the render repair expects.
        raw = (Path(__file__).parent / 'testdata/asset_packs/ta-base-2026.12.21.001-manifest.json').read_bytes()
        self.assertEqual((len(raw), hashlib.sha256(raw).hexdigest()),
                         (vehicles.STATION.manifest['bytes'], vehicles.STATION.manifest['sha256']))
        rows = vehicles._inventory(raw, vehicles.STATION)
        self.assertEqual(len(rows), 72)
        layouts = vehicles._layouts(vehicles.STATION)
        bind = vehicles.vehicle_bind
        self.assertEqual(layouts, (bind.TERMINAL, bind.PAD))
        for layout in layouts:
            self.assertEqual(rows[layout.mesh]['sha256'], layout.source_sha)

    def test_the_published_ta_veh_manifest_is_the_pinned_vehicle_cook(self):
        # Guard for ta-base-station-repin: the exact store manifest of TA-VEH 2026.12.20.001 passes the vehicle
        # inventory, and its Beowulf mesh is the bytes the tank render repair expects.
        raw = (Path(__file__).parent / 'testdata/asset_packs/ta-veh-2026.12.20.001-manifest.json').read_bytes()
        self.assertEqual((len(raw), hashlib.sha256(raw).hexdigest()),
                         (vehicles.VEHICLE.manifest['bytes'], vehicles.VEHICLE.manifest['sha256']))
        rows = vehicles._inventory(raw, vehicles.VEHICLE)
        self.assertEqual(len(rows), 64)
        bind = vehicles.vehicle_bind
        self.assertEqual(vehicles._layouts(vehicles.VEHICLE), (bind.TANK,))
        self.assertEqual(rows[bind.TANK.mesh]['sha256'], bind.TANK.source_sha)

    def test_ta_base_role_folders_outside_the_station_are_skipped_by_name(self):
        # Guard for ta-base-station-repin: only the named other roles are skipped; an unknown folder still refuses.
        self.assertEqual(vehicles.BASE_OTHER_ROLES,
                         ('Generator/', 'Sensor/', 'BaseTurret/', 'FlagStand/', 'SentryTurret/'))

    def test_published_cook_and_gameplay_descriptors_use_the_same_release(self):
        for cook, gameplay in ((vehicles.VEHICLE, asset_pack_contract.TA_VEHICLE_PACK),
                               (vehicles.STATION, asset_pack_contract.TA_STATION_PACK)):
            with self.subTest(pack=cook.pack['id']):
                self.assertEqual((cook.pack['version'], cook.pack['sha256']), gameplay)


class VehicleAssetsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.game = self.root / 'client-0123456789ab/game'
        self.content = self.game / 'Topaz/Content'
        self.content.mkdir(parents=True)
        self.target = self.content / vehicles.NAMESPACE
        gameplay = b'{}'
        self.pack = dict(vehicles.PACK, **digest(gameplay))
        self.announcement = announce(self.pack)
        self.descriptor = asset_packs.cache_file(self.root, self.pack['sha256'])
        self.descriptor.parent.mkdir(parents=True)
        self.descriptor.write_bytes(gameplay)
        self.cooked = {'Beowulf/SK.uasset': b'tank', 'Shrike/SK.uexp': b'flier',
                       'GravCycle/Textures/T_D.ubulk': b'cycle'}
        self.rows = [dict(path='pack.json', **digest(gameplay)), dict(path='source/a.fbx', **digest(b'editor'))]
        self.rows.extend(dict(path=f'content/{vehicles.NAMESPACE}/{name}', **digest(data))
                         for name, data in self.cooked.items())
        self.manifest = json.dumps({'format': 1, 'kind': 'assetpack', 'id': 'TA-VEH',
                                    'version': vehicles.VERSION, 'files': self.rows}).encode()
        self.enterContext(patch.object(vehicles, 'VEHICLE', replace(vehicles.VEHICLE, pack=self.pack,
                                        manifest=digest(self.manifest), count=3, size=sum(map(len, self.cooked.values())))))
        self.prefix = 'https://store.example/test/'
        self.key = f'assetpacks/TA-VEH/{vehicles.VERSION}.json'
        self.store = {self.key: self.manifest}
        self.store.update({'files/' + digest(data)['sha256']: data for data in self.cooked.values()})
        self.log = []

    def open(self, request, *, timeout):
        self.assertTrue(request.full_url.startswith(self.prefix))
        self.assertTrue(request.get_header('User-agent'))
        self.assertEqual(timeout, asset_packs.TIMEOUT)
        key = request.full_url.removeprefix(self.prefix)
        self.log.append(key)
        response = BytesIO(self.store[key])
        response.status = 200
        return response

    def fetch(self, **options):
        return vehicles.fetch(self.announcement, self.root, store=('https://store.example', '/test/'),
                              store_open=self.open, emit=lambda _: None, **options)

    def stage(self):
        return vehicles.staged(self.announcement, self.root, self.game)

    def bind_fixture(self):
        bind = vehicles.vehicle_bind
        tank = replace(bind.TANK, mesh='Beowulf/SK.uasset', source_sha=digest(b'tank')['sha256'],
                       render_sha=digest(b'hull')['sha256'])
        self.enterContext(patch.multiple(bind, TANK=tank, PACK_SHA=self.pack['sha256']))
        return self.enterContext(patch.object(bind, 'corrected_render', return_value=b'hull'))

    def test_session_repair_cold_empty_and_warm_does_not_replace_source(self):
        fix = self.bind_fixture()
        cache = self.fetch().parent
        original = cache / digest(b'tank')['sha256']
        copy = cache / digest(b'hull')['sha256']
        self.assertFalse(copy.exists())
        for warm in (False, True):
            if warm:
                self.target.mkdir(parents=True)
            with self.stage() as mounted:
                self.assertEqual((mounted/'Beowulf/SK.uasset').read_bytes(), b'hull')
                self.assertEqual((mounted/'Shrike/SK.uexp').read_bytes(), b'flier')
            self.assertFalse((self.target/'Beowulf/SK.uasset').exists())
            self.assertEqual(original.read_bytes(), b'tank')
            self.assertEqual(copy.read_bytes(), b'hull')
        fix.assert_called_once_with(b'tank', vehicles.vehicle_bind.TANK)
        copy.write_bytes(b'bad!')
        with self.stage() as mounted:
            self.assertEqual((mounted/'Beowulf/SK.uasset').read_bytes(), b'hull')
        self.assertEqual(fix.call_count, 2)
        original.write_bytes(b'xxxx')
        with self.assertRaises(asset_packs.AssetPackRefused), self.stage():
            self.fail('used a render copy without a verified publisher file')

    def test_changing_geometry_or_pack_identity_cannot_apply_a_wrong_fix(self):
        fix = self.bind_fixture()
        self.fetch()
        fix.return_value = b'junk'
        with self.assertRaises(asset_packs.AssetPackRefused), self.stage():
            self.fail('accepted a failed geometry repair')
        self.assertFalse(self.target.exists())
        with patch.object(vehicles.vehicle_bind, 'PACK_SHA', '0' * 64), self.stage() as mounted:
            self.assertEqual((mounted/'Beowulf/SK.uasset').read_bytes(), b'tank')
        fix.assert_called_once()

    def test_preinstalled_render_matches_fresh_mount_and_leaves_installer_intact(self):
        fix = self.bind_fixture()
        asset_packs.install_model(self.root, 'TA-VEH', vehicles.VERSION,
                                  store=('https://store.example', 'test'), opener=self.open,
                                  manifest_sha256=digest(self.manifest)['sha256'], emit=lambda _: None)
        self.fetch()
        installed = asset_packs.staged_model_rows(self.root)
        plan, versions = vehicles.compatible_models(self.announcement, self.root, installed)
        self.assertEqual(installed, asset_packs.staged_model_rows(self.root))
        self.assertEqual(versions, installed[1])
        self.assertEqual(sum(a != b for a, b in zip(plan, installed[0])), 1)
        for row, cached in plan:
            dest = self.content / row['path'].removeprefix('content/')
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(cached.read_bytes())
        dest = self.target/'Beowulf/SK.uasset'
        with vehicles.staged(self.announcement, self.root, self.game, prepared=versions):
            self.assertEqual(dest.read_bytes(), b'hull')
        self.assertEqual(dest.read_bytes(), b'hull')
        fix.assert_called_once_with(b'tank', vehicles.vehicle_bind.TANK)
        dest.write_bytes(b'tank')
        with self.assertRaises(asset_packs.AssetPackRefused), vehicles.staged(
                self.announcement, self.root, self.game, prepared=versions):
            self.fail('borrowed uncorrected art from an old game')
        self.assertEqual(dest.read_bytes(), b'tank')

    def test_vehicles_off_and_on_stage_the_same_installed_tank_bytes(self):
        # #663: a vehicles-off match left the published tank in the menu's game; vehicles-on then needed the render
        # copy, and the join stopped with "a different revision of an open map asset" (Blueshift, Dec 20).
        fix = self.bind_fixture()
        asset_packs.install_model(self.root, 'TA-VEH', vehicles.VERSION,
                                  store=('https://store.example', 'test'), opener=self.open,
                                  manifest_sha256=digest(self.manifest)['sha256'], emit=lambda _: None)
        self.fetch()
        installed = asset_packs.staged_model_rows(self.root)
        off = vehicles.compatible_models(None, self.root, installed)
        on = vehicles.compatible_models(self.announcement, self.root, installed)
        self.assertEqual(off, on)
        self.assertIn('TA-VEH', off[1])
        tank = [row for row, _ in off[0] if row['path'].endswith(vehicles.vehicle_bind.TANK.mesh)]
        self.assertEqual([row['sha256'] for row in tank], [digest(b'hull')['sha256']])
        fix.assert_called_once()  # the render copy is cached and reused
        # Optional art: a render copy that cannot be made drops TA-VEH from a vehicles-off match instead.
        (self.root / asset_packs.CACHE / 'content' / digest(b'tank')['sha256']).write_bytes(b'xxxx')
        dropped = vehicles.compatible_models(None, self.root, installed)
        self.assertNotIn('TA-VEH', dropped[1])

    def add_station(self):
        descriptor = b'base'
        base = dict(vehicles.BASE_PACK, **digest(descriptor))
        asset_packs.cache_file(self.root, base['sha256']).write_bytes(descriptor)
        self.announcement['packs'].insert(0, dict(base))
        rows = [dict(path='pack.json', **digest(descriptor))]
        for name in ('VehicleStation', 'VehiclePad', 'Generator', 'Sensor'):
            data = name.encode()
            rows.append(dict(path=f'content/{vehicles.STATION.namespace}/{name}/Mesh.uasset', **digest(data)))
            if name.startswith('Vehicle'):
                self.store['files/' + digest(data)['sha256']] = data
        manifest = json.dumps({'format': 1, 'kind': 'assetpack', 'id': base['id'],
                               'version': base['version'], 'files': rows}).encode()
        self.store[vehicles.STATION.key] = manifest
        self.enterContext(patch.object(vehicles, 'STATION', replace(vehicles.STATION, pack=base,
                                         manifest=digest(manifest), count=2, size=len(b'VehicleStationVehiclePad'))))
        return self.content / vehicles.STATION.namespace

    def scenery_fixture(self):
        station = self.add_station()
        bind = vehicles.vehicle_bind
        def rig(layout, folder):
            raw = folder.encode()
            return replace(layout, mesh=folder + '/Mesh.uasset', source_sha=digest(raw)['sha256'],
                           render_sha=digest(raw.upper())['sha256'])
        self.enterContext(patch.multiple(bind, BASE_SHA=vehicles.STATION.pack['sha256'],
                                         TERMINAL=rig(bind.TERMINAL, 'VehicleStation'),
                                         PAD=rig(bind.PAD, 'VehiclePad')))
        self.enterContext(patch.object(bind, 'corrected_render', side_effect=lambda raw, layout: raw.upper()))
        self.fetch()
        return station

    def test_both_station_exports_are_corrected_and_cleaned_without_changing_gameplay(self):
        station = self.scenery_fixture()
        descriptor = self.announcement['packs'][0]
        for _ in range(2):
            with self.stage():
                for name in ('VehiclePad', 'VehicleStation'):
                    self.assertEqual((station/name/'Mesh.uasset').read_bytes(), name.upper().encode())
                    path = asset_packs.model_content_file(self.root, digest(name.encode())['sha256'])
                    self.assertEqual(path.read_bytes(), name.encode())
                self.assertEqual(asset_packs.cached(self.root, descriptor), b'base')
            self.assertFalse(station.exists())

    def test_optional_station_preserves_other_art_and_never_blocks_an_ordinary_game(self):
        station = self.scenery_fixture()
        rows = []
        for name in ('VehiclePad', 'VehicleStation', 'Generator', 'Sensor'):
            raw = name.encode()
            row = dict(path='content/' + vehicles.STATION.namespace + '/' + name + '/Mesh.uasset', **digest(raw))
            path = asset_packs.model_content_file(self.root, row['sha256'])
            if not path.exists():
                path.write_bytes(raw)
            rows.append((row, path))
        installed = rows, {'TA-BASE': vehicles.BASE_PACK['version'], 'OTHER-BASE': 'unchanged'}
        for target in (None, announce(self.announcement['packs'][0]), self.announcement):
            plan, kept = vehicles.compatible_models(target, self.root, installed)
            self.assertEqual(kept, installed[1])
            self.assertEqual(plan[2:], rows[2:])
            for (row, path), (_, source) in zip(plan[:2], rows[:2]):
                self.assertEqual(path.read_bytes(), source.read_bytes().upper())
                self.assertEqual(row['sha256'], digest(path.read_bytes())['sha256'])
        for row, path in plan:
            dest = self.content / row['path'].removeprefix('content/')
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(path.read_bytes())
        before = {p: p.read_bytes() for p in station.rglob('*') if p.is_file()}
        with vehicles.staged(self.announcement, self.root, self.game, prepared=kept):
            self.assertTrue(self.target.exists())
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        rows[0][1].write_bytes(b'broken')
        _, kept = vehicles.compatible_models(None, self.root, installed)
        self.assertEqual(kept, {'OTHER-BASE': 'unchanged'})
        with self.assertRaises(asset_packs.AssetPackRefused):
            vehicles.compatible_models(self.announcement, self.root, installed)
        with self.assertRaises(asset_packs.AssetPackRefused), self.stage():
            self.fail('accepted a damaged pad because a render copy was still cached')
        self.assertFalse(self.target.exists())

    def test_station_mount_preserves_ordinary_base_files(self):
        station = self.add_station()
        generator = station / 'Generator/Other.uasset'
        generator.parent.mkdir(parents=True)
        generator.write_bytes(b'keep')
        self.fetch()
        self.assertCountEqual(self.log, self.store)
        with self.stage() as mounted:
            self.assertEqual(mounted, self.target)
            for name in ('VehicleStation', 'VehiclePad'):
                self.assertEqual((station / name / 'Mesh.uasset').read_bytes(), name.encode())
            self.assertFalse((station / 'Sensor').exists())
        self.assertEqual(list(station.iterdir()), [generator.parent])
        self.assertEqual(generator.read_bytes(), b'keep')
        self.assertFalse(self.target.exists())

    def test_stale_optional_models_leave_pinned_station_and_vehicle_namespaces_free(self):
        station = self.add_station()
        self.fetch()
        versions = {'TA-BASE': '2026.12.19.001', 'TA-VEH': '2026.12.18.002', 'OTHER-BASE': 'v'}
        installed = ([], versions.copy())
        _, kept = vehicles.compatible_models(self.announcement, self.root, installed)
        self.assertEqual(kept, {'OTHER-BASE': 'v'})
        self.assertEqual(installed[1], versions)
        self.assertIs(vehicles.compatible_models(announce(vehicles.BASE_PACK), None, installed), installed)
        current = ([], {'TA-BASE': vehicles.BASE_PACK['version'], 'TA-VEH': vehicles.VERSION})
        self.assertIs(vehicles.compatible_models(self.announcement, self.root, current), current)
        # Empty folders remain after a stable game's old model files retire.
        pad = station / 'VehiclePad'
        pad.mkdir(parents=True)
        texture = self.target / 'GravCycle/Textures'
        texture.mkdir(parents=True)
        before = set(self.content.rglob('*'))
        with vehicles.staged(self.announcement, self.root, self.game, prepared=kept):
            self.assertEqual((pad/'Mesh.uasset').read_bytes(), b'VehiclePad')
            self.assertEqual((texture/'T_D.ubulk').read_bytes(), b'cycle')
        self.assertEqual(set(self.content.rglob('*')), before)

    def test_leftover_folders_never_replace_foreign_files_or_keep_partial_copies(self):
        path = self.fetch()
        foreign = self.target / 'Beowulf/SK.uasset'
        foreign.parent.mkdir(parents=True)
        foreign.write_bytes(b'other')
        with self.assertRaises(asset_packs.AssetPackRefused), self.stage():
            self.fail('overlaid a foreign file')
        self.assertEqual(foreign.read_bytes(), b'other')
        foreign.unlink()
        (path.parent / digest(b'cycle')['sha256']).unlink()
        with self.assertRaises(asset_packs.AssetPackRefused), self.stage():
            self.fail('accepted a missing cached file')
        self.assertEqual(list(self.target.rglob('*')), [foreign.parent])

    def test_failed_station_mount_unwinds_pad_and_craft(self):
        station = self.add_station()
        path = self.fetch()
        (path.parent / digest(b'VehicleStation')['sha256']).unlink()
        with self.assertRaises(asset_packs.AssetPackRefused), self.stage():
            self.fail('mounted with missing station')
        self.assertFalse(station.exists())
        self.assertFalse(self.target.exists())

    def test_reuse_background_installer_bytes_and_never_remove_its_stage(self):
        asset_packs.install_model(self.root, 'TA-VEH', vehicles.VERSION,
                                  store=('https://store.example', 'test'), opener=self.open,
                                  manifest_sha256=digest(self.manifest)['sha256'], emit=lambda _: None)
        self.log.clear()
        self.fetch()
        self.assertEqual(self.log, [self.key])  # no second download of the model files
        rows, versions = asset_packs.staged_model_rows(self.root)
        self.assertEqual(versions, {'TA-VEH': vehicles.VERSION})
        for row, cached in rows:
            dest = self.content / row['path'].removeprefix('content/')
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(cached.read_bytes())
        for _ in range(2):
            with vehicles.staged(self.announcement, self.root, self.game, prepared=versions) as mounted:
                self.assertEqual(mounted, self.target)
            self.assertTrue(self.target.is_dir())
        with self.assertRaises(asset_packs.AssetPackRefused), self.stage():
            self.fail('borrowed a directory without a prepared pack record')
        with self.assertRaises(asset_packs.AssetPackRefused), vehicles.staged(
                self.announcement, self.root, self.game, prepared={'TA-VEH': '2026.12.18.001'}):
            self.fail('borrowed another revision')
        changed = self.target / 'Beowulf/SK.uasset'
        changed.write_bytes(b'Tank')
        with self.assertRaises(asset_packs.AssetPackRefused), vehicles.staged(
                self.announcement, self.root, self.game, prepared=versions):
            self.fail('accepted different bytes of equal length')
        self.assertEqual(changed.read_bytes(), b'Tank')

    def test_optional_base_stage_survives_a_temporary_vehicle_mount(self):
        base = self.add_station()
        self.fetch()
        files = {}
        for name in ('VehicleStation', 'VehiclePad', 'Generator'):
            dest = base / name / 'Mesh.uasset'
            dest.parent.mkdir(parents=True)
            dest.write_bytes(name.encode())
            files[dest] = dest.read_bytes()
        versions = {'TA-BASE': vehicles.BASE_PACK['version']}
        with vehicles.staged(self.announcement, self.root, self.game, prepared=versions):
            self.assertTrue(self.target.exists())
        self.assertFalse(self.target.exists())
        self.assertEqual(files, {path: path.read_bytes() for path in files})
        extra = base / 'VehiclePad/Unexpected.uexp'
        extra.write_bytes(b'keep')
        with self.assertRaises(asset_packs.AssetPackRefused), vehicles.staged(
                self.announcement, self.root, self.game, prepared=versions):
            self.fail('accepted an unpinned pad file')
        self.assertEqual(extra.read_bytes(), b'keep')
        self.assertFalse(self.target.exists())

    def test_wrong_station_version_fails_before_network(self):
        self.add_station()
        self.announcement['packs'][0]['version'] = '2026.12.19.001'
        with self.assertRaises(asset_packs.AssetPackRefused):
            self.fetch()
        self.assertEqual([], self.log)

    def test_no_announcement_or_base_only_never_touches_disk_or_store(self):
        for announcement in (None, announce(dict(self.pack, id='TA-BASE'))):
            self.assertIsNone(vehicles.fetch(announcement, None, store_open=self.open))
            with vehicles.staged(announcement, None, None) as path:
                self.assertIsNone(path)
        self.assertEqual([], self.log)

    def test_identity_must_match_announcement_and_cached_descriptor(self):
        for changes in ({'sha256': '0'*64}, {'version': '2026.12.19.002'}, {'bytes': 1}):
            self.announcement = announce(dict(self.pack, **changes))
            with self.assertRaises(asset_packs.AssetPackRefused):
                self.fetch()
        self.announcement = announce(self.pack)
        self.descriptor.write_bytes(b'[]')
        with self.assertRaises(asset_packs.AssetPackRefused):
            self.fetch()
        self.assertEqual([], self.log)

    def test_cold_then_offline_cache_and_clean_private_game_copies(self):
        manifest = self.fetch()
        self.assertCountEqual(self.log, self.store)
        self.assertEqual(manifest, vehicles.fetch(self.announcement, self.root, emit=lambda _: None))
        for _ in range(2):
            with self.stage() as mounted:
                self.assertEqual(mounted, self.target)
                staged = {p.relative_to(mounted).as_posix(): p.read_bytes() for p in mounted.rglob('*') if p.is_file()}
                self.assertEqual(staged, self.cooked)
                (mounted / 'Beowulf/SK.uasset').write_bytes(b'changed')  # no hard link back to cache
            self.assertEqual([], list(self.content.iterdir()))

    def test_reject_foreign_or_already_mounted_tree_and_unwind_on_failure(self):
        self.fetch()
        self.target.mkdir(parents=True)
        marker = self.target / 'foreign'
        marker.write_bytes(b'keep')
        with self.assertRaises(asset_packs.AssetPackRefused), self.stage():
            self.fail('mounted over unrelated files')
        self.assertEqual(marker.read_bytes(), b'keep')
        marker.unlink()
        self.target.rmdir()
        with self.assertRaisesRegex(RuntimeError, 'launch failed'), self.stage():
            raise RuntimeError('launch failed')
        self.assertFalse(self.target.exists())
        self.assertTrue(self.target.parent.exists())
        with self.assertRaises(asset_packs.AssetPackRefused), vehicles.staged(
                self.announcement, self.root, self.root.parent / 'game'):
            self.fail('used an unstaged game')

    def test_corruption_before_mount_rolls_back_then_only_one_file_downloads(self):
        manifest = self.fetch()
        bad = manifest.parent / digest(b'cycle')['sha256']
        bad.write_bytes(b'xxxxx')
        with self.assertRaises(asset_packs.AssetPackRefused), self.stage():
            self.fail('mounted corrupted file')
        self.assertEqual([], list(self.content.iterdir()))
        self.log.clear()
        self.fetch()
        self.assertEqual(self.log, ['files/' + bad.name])
        manifest.write_bytes(b'{}')
        with self.assertRaises(asset_packs.AssetPackRefused), self.stage():
            self.fail('mounted without pinned manifest')

    def test_refuse_changed_store_bytes_and_partial_download(self):
        self.store[self.key] = self.manifest.replace(b'Beowulf', b'WoeBulf')
        with self.assertRaises(asset_packs.AssetPackRefused):
            self.fetch()
        self.assertEqual(self.log, [self.key])
        self.store[self.key] = self.manifest
        key = 'files/' + digest(b'tank')['sha256']
        for wrong in (b'junk', b'tank!', b''):
            self.store[key] = wrong
            with self.assertRaises(asset_packs.AssetPackRefused):
                self.fetch()
        with self.assertRaises(asset_packs.AssetPackRefused):
            vehicles.fetch(self.announcement, self.root)
        self.assertFalse(self.target.exists())

    def test_cancel_inflight_download(self):
        def cancel():
            if len(self.log) == 2:
                raise RuntimeError('cancelled')
        with self.assertRaisesRegex(RuntimeError, 'cancelled'):
            self.fetch(check=cancel)
        self.assertEqual(len(self.log), 2)
        self.assertFalse(self.target.exists())

    def test_invalid_releases_rejected_even_if_repinned(self):
        for replacement in ('../bad', 'Shrike/bad.dll', 'Shrike/sk.uexp'):
            bad = self.manifest.replace(b'Beowulf/SK.uasset', replacement.encode())
            with self.assertRaises(asset_packs.AssetPackRefused):
                vehicles._inventory(bad, replace(vehicles.VEHICLE, manifest=digest(bad)))
