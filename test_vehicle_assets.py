"""Offline TA-VEH cache and per-match mounting checks. No game files or store requests."""
import hashlib
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import asset_pack_contract
import client_entry
import asset_packs
import vehicle_assets as vehicles
import test_client_preparation as preparation_tests


def digest(data):
    return {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def announce(pack):
    return {'style': 'source_game_default', 'packs': [pack]}


class VehicleVersionTests(unittest.TestCase):
    # The cooks Tribes3MapTool#460 rebuilt: each bone's bind is its time-0 transform, so Unreal holds these meshes
    # as TA drew them and nothing repairs them any more.
    REBUILT = {'VehicleStation/SK_STN_Vehicle.uexp': '3307023a811b3b46c57b805b89eb3b451bb308765d230aa0ae4cd8b68f5f8ab4',
               'VehiclePad/SK_STN_VehicleSpawner.uexp':
                   '07188dc35f42fc5021f2b61bbcf1e498d0a90317da1cce9163c091453635ebac',
               'Beowulf/SK_VEH_Beowulf.uexp': '27c679286627f1ea862cfe7c61230f4936fe80b57bf10ed904d42240303663d1'}

    def test_no_pinned_cook_is_repaired_any_more(self):
        # Guard for ta-base-station-repin: replaces test_exact_layouts_reject_unreviewed_cooks and the three
        # vehicle_bind repair tests. The tank, terminal and pad repairs are retired with their module.
        self.assertFalse((Path(__file__).parent / 'vehicle_bind.py').exists())
        for name in ('vehicle_bind', '_layouts', '_render_copy'):
            self.assertFalse(hasattr(vehicles, name), name)

    def test_the_published_ta_base_manifest_is_the_pinned_station_cook(self):
        # Guard for ta-base-station-repin: the exact store manifest of TA-BASE 2026.12.29.004 (T3BackEndServer#872)
        # passes the station inventory, and its terminal and pad are the rebuilt meshes.
        raw = (Path(__file__).parent / 'testdata/asset_packs/ta-base-2026.12.29.004-manifest.json').read_bytes()
        self.assertEqual((len(raw), hashlib.sha256(raw).hexdigest()),
                         (vehicles.STATION.manifest['bytes'], vehicles.STATION.manifest['sha256']))
        rows = vehicles._inventory(raw, vehicles.STATION)
        self.assertEqual(len(rows), 72)
        self.assertEqual(sum(row['bytes'] for row in rows.values()), 29598009)
        for mesh in ('VehicleStation/SK_STN_Vehicle.uexp', 'VehiclePad/SK_STN_VehicleSpawner.uexp'):
            self.assertEqual(rows[mesh]['sha256'], self.REBUILT[mesh])
        self.assertFalse(any(name.startswith('SentryTurret/') for name in rows))

    def test_the_published_ta_veh_manifest_is_the_pinned_vehicle_cook(self):
        # Guard for ta-base-station-repin: the exact store manifest of TA-VEH 2026.12.31.001 passes the vehicle
        # inventory, and its Beowulf is the rebuilt mesh.
        raw = (Path(__file__).parent / 'testdata/asset_packs/ta-veh-2026.12.31.001-manifest.json').read_bytes()
        self.assertEqual((len(raw), hashlib.sha256(raw).hexdigest()),
                         (vehicles.VEHICLE.manifest['bytes'], vehicles.VEHICLE.manifest['sha256']))
        rows = vehicles._inventory(raw, vehicles.VEHICLE)
        self.assertEqual(len(rows), 176)
        self.assertEqual(sum(row['bytes'] for row in rows.values()), 51542731)
        self.assertEqual(rows['Beowulf/SK_VEH_Beowulf.uexp']['sha256'], self.REBUILT['Beowulf/SK_VEH_Beowulf.uexp'])

    def test_guard_the_vehicle_cook_skips_effects_by_name_only(self):
        # Guard for ta-veh-effects-skipped (#944): the published TA-VEH 2026.12.31.001 manifest carries Effects/ rows;
        # the vehicle cook skips them and nothing else, and an unknown folder still refuses the cook.
        raw = (Path(__file__).parent / 'testdata/asset_packs/ta-veh-2026.12.31.001-manifest.json').read_bytes()
        document = json.loads(raw)
        root = 'content/' + vehicles.VEHICLE.namespace + '/'
        self.assertTrue(any(row['path'].startswith(root + 'Effects/') for row in document['files']))
        self.assertEqual(vehicles.VEHICLE.skipped, ('Effects/',))
        self.assertEqual(vehicles.STATION.skipped, vehicles.BASE_OTHER_ROLES)
        rows = vehicles._inventory(raw, vehicles.VEHICLE)
        self.assertFalse(any(name.startswith('Effects/') for name in rows))
        unskipped = replace(vehicles.VEHICLE, skipped=())
        with self.assertRaisesRegex(asset_packs.AssetPackRefused, 'Invalid TA-VEH cooked file'):
            vehicles._inventory(raw, unskipped)
        stray = dict(document, files=document['files'] + [
            {'path': root + 'Unknown/SK_X.uasset', 'bytes': 1, 'sha256': '0' * 64}])
        changed = json.dumps(stray).encode()
        cook = replace(vehicles.VEHICLE, manifest={'bytes': len(changed),
                                                   'sha256': hashlib.sha256(changed).hexdigest()})
        with self.assertRaisesRegex(asset_packs.AssetPackRefused, 'Invalid TA-VEH cooked file'):
            vehicles._inventory(changed, cook)

    def test_guard_the_vehicle_cook_mounts_published_decals(self):
        # Guard for ta-veh-decals-mounted (T3BackEndServer#1417): playback loads pack.json decal.material from
        # TA/VEH/Decals/. The published cook carries those 14 files, including hyphenated decal-* names.
        raw = (Path(__file__).parent / 'testdata/asset_packs/ta-veh-2026.12.31.001-manifest.json').read_bytes()
        document = json.loads(raw)
        root = 'content/' + vehicles.VEHICLE.namespace + '/'
        published = [row['path'][len(root):] for row in document['files'] if row['path'].startswith(root + 'Decals/')]
        self.assertEqual(len(published), 14)
        self.assertIn('Decals', vehicles.VEHICLE.folders)
        rows = vehicles._inventory(raw, vehicles.VEHICLE)
        self.assertEqual(sorted(name for name in rows if name.startswith('Decals/')), sorted(published))
        self.assertTrue(any('-' in Path(name).name for name in published))
        without = replace(vehicles.VEHICLE, folders=('Beowulf', 'GravCycle', 'Shrike'), count=162, size=49693611)
        with self.assertRaisesRegex(asset_packs.AssetPackRefused, 'Invalid TA-VEH cooked file'):
            vehicles._inventory(raw, without)

    def test_the_mount_profile_names_the_pinned_ta_veh(self):
        # Guard for ta-base-station-repin: vehicle_mounts.lua admits only the pinned TA-VEH pack.json.
        text = (Path(__file__).parent / 'runtime-fixes/vehicle_mounts.lua').read_text(encoding='utf-8')
        self.assertIn("local digest='%s'" % vehicles.VEHICLE.pack['sha256'], text)

    def test_ta_base_role_folders_outside_the_station_are_skipped_by_name(self):
        # Guard for ta-base-station-repin: only the named other roles are skipped; an unknown folder still refuses.
        self.assertEqual(vehicles.BASE_OTHER_ROLES,
                         ('Generator/', 'Sensor/', 'BaseTurret/', 'FlagStand/', 'SentryTurret/', 'InventoryStation/',
                          'Effects/'))

    def test_guard_new_ta_base_folders_are_skipped_and_the_published_cook_is_unchanged(self):
        # Guard for asset-pack-inventory-station-client (#905): the published 2026.12.29.004 manifest, which carries
        # InventoryStation/ and Effects/, with more such files added still gives the same 72 station files; an
        # unknown folder refuses.
        raw = (Path(__file__).parent / 'testdata/asset_packs/ta-base-2026.12.29.004-manifest.json').read_bytes()
        published = vehicles._inventory(raw, vehicles.STATION)
        document = json.loads(raw)
        root = 'content/' + vehicles.STATION.namespace + '/'
        extra = [dict(path=root + name, bytes=4, sha256='a' * 64) for name in (
            'InventoryStation/SK_STN_Inventory.uasset', 'Effects/Textures/T_Glow.ubulk')]
        grown = json.dumps(dict(document, files=document['files'] + extra)).encode()
        cook = replace(vehicles.STATION, manifest={'bytes': len(grown), 'sha256': hashlib.sha256(grown).hexdigest()})
        self.assertEqual(vehicles._inventory(grown, cook), published)
        unknown = json.dumps(dict(document, files=document['files'] + [
            dict(path=root + 'RepairStation/SK_STN_Repair.uasset', bytes=4, sha256='a' * 64)])).encode()
        cook = replace(vehicles.STATION, manifest={'bytes': len(unknown), 'sha256': hashlib.sha256(unknown).hexdigest()})
        with self.assertRaises(vehicles.AssetPackRefused):
            vehicles._inventory(unknown, cook)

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

    def test_session_mounts_the_published_tank_cold_and_warm(self):
        # Replaces test_session_repair_cold_empty_and_warm_does_not_replace_source: the tank is mounted as published.
        cache = self.fetch().parent
        original = cache / digest(b'tank')['sha256']
        before = sorted(p.name for p in cache.iterdir())
        for warm in (False, True):
            if warm:
                self.target.mkdir(parents=True)
            with self.stage() as mounted:
                self.assertEqual((mounted/'Beowulf/SK.uasset').read_bytes(), b'tank')
                self.assertEqual((mounted/'Shrike/SK.uexp').read_bytes(), b'flier')
            self.assertFalse((self.target/'Beowulf/SK.uasset').exists())
            self.assertEqual(original.read_bytes(), b'tank')
        self.assertEqual(sorted(p.name for p in cache.iterdir()), before)  # no render copy is made

    def test_a_complete_background_install_can_mount_the_pinned_cook_offline(self):
        asset_packs.install_model(self.root, 'TA-VEH', vehicles.VERSION,
                                  store=('https://store.example', 'test'), opener=self.open,
                                  manifest_sha256=digest(self.manifest)['sha256'], emit=lambda _: None)
        self.log.clear()
        path = vehicles.fetch(self.announcement, self.root, emit=lambda _: None)
        self.assertEqual(path.read_bytes(), self.manifest)
        self.assertFalse(self.log)
        with self.stage() as mounted:
            self.assertEqual((mounted/'Beowulf/SK.uasset').read_bytes(), b'tank')
        path.write_bytes(b'x' * len(self.manifest))
        with self.assertRaises(asset_packs.AssetPackRefused):
            vehicles.fetch(self.announcement, self.root, emit=lambda _: None)

    def test_a_damaged_cached_tank_is_refused(self):
        # Replaces test_changing_geometry_or_pack_identity_cannot_apply_a_wrong_fix: with no repair left, a cached
        # file that no longer matches the pinned manifest still never reaches the game.
        cache = self.fetch().parent
        (cache / digest(b'tank')['sha256']).write_bytes(b'xxxx')
        with self.assertRaises(asset_packs.AssetPackRefused), self.stage():
            self.fail('mounted a damaged tank')
        self.assertFalse(self.target.exists())

    def test_preinstalled_models_mount_unchanged_and_leave_the_installer_intact(self):
        # Replaces test_preinstalled_render_matches_fresh_mount_and_leaves_installer_intact.
        asset_packs.install_model(self.root, 'TA-VEH', vehicles.VERSION,
                                  store=('https://store.example', 'test'), opener=self.open,
                                  manifest_sha256=digest(self.manifest)['sha256'], emit=lambda _: None)
        self.fetch()
        installed = asset_packs.staged_model_rows(self.root)
        plan, versions = vehicles.compatible_models(self.announcement, self.root, installed)
        self.assertEqual((plan, versions), installed)
        for row, cached in plan:
            dest = self.content / row['path'].removeprefix('content/')
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(cached.read_bytes())
        dest = self.target/'Beowulf/SK.uasset'
        with vehicles.staged(self.announcement, self.root, self.game, prepared=versions):
            self.assertEqual(dest.read_bytes(), b'tank')
        self.assertEqual(dest.read_bytes(), b'tank')
        self.assertEqual(installed, asset_packs.staged_model_rows(self.root))

    def test_vehicles_off_and_on_stage_the_same_installed_tank_bytes(self):
        # #663: a vehicles-off match left the published tank in the menu's game; vehicles-on then needed the render
        # copy, and the join stopped with "a different revision of an open map asset" (Blueshift, Dec 20).
        # With no render copy, both stage the published bytes.
        asset_packs.install_model(self.root, 'TA-VEH', vehicles.VERSION,
                                  store=('https://store.example', 'test'), opener=self.open,
                                  manifest_sha256=digest(self.manifest)['sha256'], emit=lambda _: None)
        self.fetch()
        installed = asset_packs.staged_model_rows(self.root)
        off = vehicles.compatible_models(None, self.root, installed)
        on = vehicles.compatible_models(self.announcement, self.root, installed)
        self.assertEqual(off, on)
        self.assertIn('TA-VEH', off[1])
        tank = [row for row, _ in off[0] if row['path'].endswith('Beowulf/SK.uasset')]
        self.assertEqual([row['sha256'] for row in tank], [digest(b'tank')['sha256']])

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
        self.fetch()
        return station

    def test_both_station_exports_mount_as_published_without_changing_gameplay(self):
        # Replaces test_both_station_exports_are_corrected_and_cleaned_without_changing_gameplay.
        station = self.scenery_fixture()
        descriptor = self.announcement['packs'][0]
        for _ in range(2):
            with self.stage():
                for name in ('VehiclePad', 'VehicleStation'):
                    self.assertEqual((station/name/'Mesh.uasset').read_bytes(), name.encode())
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
            self.assertEqual(vehicles.compatible_models(target, self.root, installed), installed)
        for row, path in rows:
            dest = self.content / row['path'].removeprefix('content/')
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(path.read_bytes())
        before = {p: p.read_bytes() for p in station.rglob('*') if p.is_file()}
        with vehicles.staged(self.announcement, self.root, self.game, prepared=installed[1]):
            self.assertTrue(self.target.exists())
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        cache = Path(self.root).absolute() / asset_packs.CACHE / 'content'
        (cache / digest(b'VehiclePad')['sha256']).write_bytes(b'broken!!!!')
        with self.assertRaises(asset_packs.AssetPackRefused), self.stage():
            self.fail('accepted a damaged pad')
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
        self.assertEqual(self.log, [])  # the pinned manifest and all cooked bytes were already verified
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


class FleetPackTests(unittest.TestCase):
    """#613 and #785. The channel and the match must agree before any T2 hull can be staged."""
    def setUp(self):
        from test_asset_pack_models import FakeStore, STORE, VERSION, row
        from map_sync import MapSync
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.game = self.root / 'client-0123456789ab/game'
        self.store = FakeStore({}, {})
        self.packs, self.manifests, self.releases = [], {}, []
        self.announcement = dict(style=asset_pack_contract.DEFAULT_STYLE, packs=self.packs)
        for kind, roles in [('BASE', ['vehicle_pad', 'vehicle_station']),
                            ('VEH', ['grav_cycle', 'scout_flier', 'assault_tank'])]:
            ident = 'T2-' + kind
            root = '/Game/Community/AssetPacks/T2/' + kind
            doc = dict(format=1, kind='asset-pack', set='T2', pack_type=kind, pack=ident, source_game='tribes2',
                       version=VERSION, asset_root=root, roles={})
            files = []
            for role in roles:
                folder = root + '/' + role
                model = dict(mesh=folder + '/Hull', materials=[dict(instance=folder + '/Skin')])
                game = {}
                names = ['Hull', 'Skin']
                if role == 'assault_tank':
                    game['parts'] = [dict(id='turret')]
                    model['parts'] = dict(turret=dict(mesh=folder + '/Gun', materials=[]))
                    names.append('Gun')
                doc['roles'][role] = dict(model=model, gameplay=game)
                for name in names:
                    for extension in ['uasset', 'uexp']:
                        path = 'content/' + folder[6:] + '/' + name + '.' + extension
                        data = path.encode()
                        files.append(row(path, data))
                        self.store.blobs[files[-1]['sha256']] = data
            # This cosmetic is unavailable. Its absence cannot block a vehicle match.
            files.append(row('content/' + root[6:] + '/Effects/Optional.uasset', b'missing'))
            raw = json.dumps(doc).encode()
            files.append(row('pack.json', raw))
            pack = dict(id=ident, version=VERSION, **digest(raw))
            self.packs.append(pack)
            self.store.blobs[pack['sha256']] = raw
            self.manifests[ident] = dict(format=1, id=ident, kind='assetpack', version=VERSION, files=files)
            self.releases.append(dict(id=ident, kind='assetpack', version=VERSION, released=True))
        self.publish()
        self.sync = MapSync.__new__(MapSync)
        self.sync.workspace = self.root
        self.sync.store_lock = threading.Lock()
        self.sync.pack_store, self.sync.pack_opener, self.sync.lobby = STORE, self.store, None
        self.sync._check_cancelled = lambda: None
        self.sync._content_release = lambda: ('test', VERSION)
        self.sync.install_announced_models = lambda announcement: []

    def publish(self):
        for release in self.releases:
            raw = json.dumps(self.manifests[release['id']]).encode()
            release['manifestSha256'] = digest(raw)['sha256']
            self.store.documents[f"assetpacks/{release['id']}/{release['version']}.json"] = raw
        self.store.documents['index/test.json'] = json.dumps(dict(items=self.releases)).encode()

    def fetch(self):
        return self.sync.fetch_asset_packs(self.announcement)

    def test_both_pack_orders_prepare_and_recheck_the_visible_fleet(self):
        for _ in range(2):
            self.packs.reverse()
            self.fetch()
            self.assertNotIn('files/' + digest(b'missing')['sha256'], self.store.asked)
            stale = [({'path': 'content/Community/AssetPacks/T2/VEH/stale.uasset'}, None)]
            plan, versions = vehicles.compatible_models(self.announcement, self.root, (stale, {'T2-VEH': 'old'}))
            self.assertEqual(len(plan), 22)
            self.assertEqual(versions, {p['id']: p['version'] for p in self.packs})
            for row, cached in plan:
                target = self.game / 'Topaz/Content' / row['path'][8:]
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_bytes(cached.read_bytes())
            with vehicles.staged(self.announcement, self.root, self.game, prepared=versions):
                pass
            with self.assertRaises(asset_packs.AssetPackRefused):
                with vehicles.staged(self.announcement, self.root, self.game, prepared={}):
                    self.fail('used an unprepared fleet')
            target.write_bytes(b'x' * target.stat().st_size)
            with self.assertRaises(asset_packs.AssetPackRefused):
                with vehicles.staged(self.announcement, self.root, self.game, prepared=versions):
                    self.fail('used a corrupted fleet')

    def test_no_release_or_missing_required_mount_refuses_before_staging(self):
        from community_transport import CommunityError
        self.releases[1]['released'] = False
        self.publish()
        with self.assertRaisesRegex(CommunityError, 'matching released'):
            self.fetch()
        self.releases[1]['released'] = True
        files = self.manifests['T2-VEH']['files']
        files[:] = [r for r in files if not r['path'].endswith('/Gun.uexp')]
        self.publish()
        with self.assertRaisesRegex(CommunityError, 'required vehicle models'):
            self.fetch()

    def test_unrelated_or_changed_cooks_never_supply_a_vehicle(self):
        from community_transport import CommunityError
        self.manifests['T2-VEH']['files'][-1]['sha256'] = '0' * 64
        self.publish()
        with self.assertRaisesRegex(CommunityError, 'required vehicle models'):
            self.fetch()
        self.store.documents['index/test.json'] = self.store.documents['index/test.json'].replace(
            self.releases[-1]['manifestSha256'].encode(), b'a' * 64)
        with self.assertRaisesRegex(CommunityError, 'manifest differs'):
            self.fetch()
        self.packs.pop(0)
        with self.assertRaisesRegex(CommunityError, 'matching T2 base'):
            self.fetch()


class PreparedPublishedPacksTests(unittest.TestCase):
    """The real join path with the whole published file lists of both pinned packs (#938, T3BackEndServer#1316).

    The background installer installs every model file of TA-BASE and TA-VEH (all roles), client_preparation
    stages them into the kept game, and vehicle_assets borrows that game. Each published path keeps its name; only
    its bytes are synthetic, so the next pack with a new role folder fails here and not at a player's join."""

    MANIFESTS = (('STATION', 'ta-base-2026.12.29.004-manifest.json'), ('VEHICLE', 'ta-veh-2026.12.31.001-manifest.json'))
    PREFIX = 'https://store.example/test/'

    inventory = preparation_tests.ClientPreparationTest.inventory
    prepare = preparation_tests.ClientPreparationTest.prepare
    claim = preparation_tests.ClientPreparationTest.claim
    stable = preparation_tests.ClientPreparationTest.stable

    def setUp(self):
        preparation_tests.ClientPreparationTest.setUp(self)
        self.addCleanup(self.tmp.cleanup)
        self.store, self.manifests, packs = {}, {}, []
        for name, filename in self.MANIFESTS:
            cook = getattr(vehicles, name)
            raw = (Path(__file__).parent / 'testdata/asset_packs' / filename).read_bytes()
            self.assertEqual(digest(raw), cook.manifest)  # the manifest as published
            document = json.loads(raw)
            inventoried = set(vehicles._inventory(raw, cook))
            self.assertEqual(len(inventoried), cook.count)
            files, size, gameplay = [], 0, None
            for row in document['files']:
                data = f'{cook.pack["id"]} {row["path"]}'.encode()
                files.append(dict(path=row['path'], **digest(data)))
                if row['path'] == 'pack.json':
                    gameplay = data
                elif row['path'].startswith('content/'):
                    self.store['files/' + digest(data)['sha256']] = data
                    if row['path'].removeprefix(f'content/{cook.namespace}/') in inventoried:
                        size += len(data)
            manifest = json.dumps(dict(document, files=files)).encode()
            pack = dict(cook.pack, **digest(gameplay))
            self.enterContext(patch.object(vehicles, name, replace(cook, pack=pack, manifest=digest(manifest),
                                                                   size=size)))
            self.store[f'assetpacks/{pack["id"]}/{pack["version"]}.json'] = manifest
            self.manifests[pack['id']] = manifest
            descriptor = asset_packs.cache_file(self.workspace, pack['sha256'])
            descriptor.parent.mkdir(parents=True, exist_ok=True)
            descriptor.write_bytes(gameplay)
            packs.append(pack)
        self.announcement = {'style': 'source_game_default', 'packs': packs}
        self.versions = {pack['id']: pack['version'] for pack in packs}
        for pack_id, manifest in self.manifests.items():
            asset_packs.install_model(self.workspace, pack_id, self.versions[pack_id], store=('https://store.example', 'test'),
                                      opener=self.open, manifest_sha256=digest(manifest)['sha256'], emit=lambda _: None)
        vehicles.fetch(self.announcement, self.workspace, store=('https://store.example', '/test/'),
                       store_open=self.open, emit=lambda _: None)
        self.installed = asset_packs.staged_model_rows(self.workspace)
        self.assertEqual(self.installed[1], self.versions)

    def open(self, request, *, timeout):
        response = BytesIO(self.store[request.full_url.removeprefix(self.PREFIX)])
        response.status = 200
        return response

    def join(self, stable, installed, announcement=None):
        """Prepare the kept game as client_entry does, then mount the vehicles for a vehicles-on match."""
        announcement = self.announcement if announcement is None else announcement
        models = vehicles.compatible_models(announcement, self.workspace, installed)
        record = self.claim(self.prepare(stable=stable, asset_pack_models=models), stable=stable)
        return record, client_entry.staged_asset_pack_models(record)

    def namespace(self, stable):
        return stable.game / 'Topaz/Content' / vehicles.NAMESPACE

    def test_guard_the_whole_published_packs_prepare_and_mount(self):
        # Guard for prepared-pack-other-folders (#938): TA-VEH 2026.12.31.001 staged in full (Effects/ and Decals/
        # included) is borrowed as prepared; f6e38618 refused it with "Prepared vehicle folder changed".
        with self.stable() as stable:
            _, prepared = self.join(stable, self.installed)
            self.assertEqual(prepared, self.versions)
            target = self.namespace(stable)
            self.assertEqual(sorted(p.name for p in target.iterdir()),
                             ['Beowulf', 'Decals', 'Effects', 'GravCycle', 'Shrike'])
            self.assertEqual(len([p for p in (target / 'Decals').iterdir() if p.is_file()]), 14)
            staged = {p.relative_to(target).as_posix() for p in target.rglob('*') if p.is_file()}
            self.assertEqual(len(staged), sum(1 for row, _ in self.installed[0] if row['path'].startswith(
                f'content/{vehicles.NAMESPACE}/')))
            for _ in range(2):
                with vehicles.staged(self.announcement, self.workspace, stable.game, prepared=prepared) as mounted:
                    self.assertEqual(mounted, target)
                self.assertEqual({p.relative_to(target).as_posix() for p in target.rglob('*') if p.is_file()}, staged)

    def test_guard_a_prepared_game_still_refuses_unknown_folders_extra_files_and_changed_bytes(self):
        # Guard for prepared-pack-other-folders (#938): only the pack's other role folders are accepted, and only at
        # the namespace's top.
        with self.stable() as stable:
            _, prepared = self.join(stable, self.installed)
            target = self.namespace(stable)
            tank = next(p for p in sorted((target / 'Beowulf').glob('*.uexp')))

            def refused(message):
                with self.assertRaisesRegex(asset_packs.AssetPackRefused, message), vehicles.staged(
                        self.announcement, self.workspace, stable.game, prepared=prepared):
                    self.fail('borrowed a changed prepared game')

            for folder in (target / 'Unknown', target / 'Beowulf/Effects'):
                folder.mkdir()
                refused('Prepared vehicle folder changed')
                folder.rmdir()
            extra = target / 'Beowulf/SK_VEH_Extra.uasset'
            extra.write_bytes(b'extra')
            refused('Prepared vehicle folder changed')
            extra.unlink()
            original = tank.read_bytes()
            tank.unlink()
            refused('Prepared vehicle folder changed')
            tank.write_bytes(bytes([original[0] ^ 1]) + original[1:])
            refused('Prepared vehicle files changed')
            tank.write_bytes(original)
            with vehicles.staged(self.announcement, self.workspace, stable.game, prepared=prepared):
                pass

    def test_guard_vehicles_off_on_then_a_game_without_the_pack_joins(self):
        # Guard for prepared-pack-other-folders and leftover-pack-other-folders (#938, #663): vehicles off, then on,
        # then a preparation that stages no TA-VEH (an installed version this Starter does not pin) all join.
        base_only = {'style': 'source_game_default', 'packs': [self.announcement['packs'][0]]}
        with self.stable() as stable:
            _, off = self.join(stable, self.installed, base_only)
            self.assertEqual(off, self.versions)  # vehicles off still stages the installed pack (#663)
            with vehicles.staged(base_only, self.workspace, stable.game, prepared=off) as mounted:
                self.assertIsNone(mounted)
            _, on = self.join(stable, self.installed)
            with vehicles.staged(self.announcement, self.workspace, stable.game, prepared=on) as mounted:
                self.assertTrue((mounted / 'Effects').is_dir())
                self.assertEqual(len([p for p in (mounted / 'Decals').iterdir() if p.is_file()]), 14)
            other = (self.installed[0], dict(self.installed[1], **{'TA-VEH': '2026.12.20.001'}))
            _, without = self.join(stable, other)
            self.assertNotIn('TA-VEH', without)
            target = self.namespace(stable)
            left = sorted(p for p in target.rglob('*'))
            self.assertTrue((target / 'Effects').is_dir())
            self.assertFalse(any(p.is_file() for p in left))  # the stable game retired the files, not the folders
            with vehicles.staged(self.announcement, self.workspace, stable.game, prepared=without) as mounted:
                self.assertEqual(len([p for p in mounted.rglob('*') if p.is_file()]), vehicles.VEHICLE.count)
                self.assertFalse(any(p.is_file() for p in (mounted / 'Effects').rglob('*')))
                self.assertEqual(len([p for p in (mounted / 'Decals').iterdir() if p.is_file()]), 14)
            self.assertEqual(sorted(p for p in target.rglob('*')), left)
            # A leftover folder of the pack that still holds a file is never borrowed.
            stray = target / 'Effects/Stray.uasset'
            stray.write_bytes(b'stray')
            with self.assertRaisesRegex(asset_packs.AssetPackRefused, 'unused namespace'), vehicles.staged(
                    self.announcement, self.workspace, stable.game, prepared=without):
                self.fail('borrowed a namespace holding a file')
            self.assertEqual(stray.read_bytes(), b'stray')
            stray.unlink()
            (target / 'Unknown').mkdir()
            with self.assertRaisesRegex(asset_packs.AssetPackRefused, 'unused namespace'), vehicles.staged(
                    self.announcement, self.workspace, stable.game, prepared=without):
                self.fail('borrowed a namespace with an unknown folder')
