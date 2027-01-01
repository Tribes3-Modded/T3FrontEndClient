"""Offline inventory checks with synthetic base packages. No signing key, store or game required."""
from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from build_desktop_client import copy_vehicle_runtime
from release_contract import release_file
from direct_update_contract import LINUX_INDEX
from starter_update import (ASSET_PACK_FILES, DIRECT_CHANNEL, INDEX, INVENTORY, LINUX_CHANNEL, UPDATE_CHANNELS,
                            VEHICLE_FILES, decode_index, encoded, prepare, recover, sha)
from test_starter_update import envelope, verify_fixture
from tools.build_client_release import RELEASE_FILES
from tools.build_linux_starter_release import source_package
from tools.build_player_release import NEW_SOURCE_MEMBERS, SOURCE_MEMBERS, build
from tools.build_starter_update import add_payload, source_payload, with_launcher_carriers, with_match_runtime


ROOT = Path(__file__).resolve().parent
MOVEMENT = {'runtime-fixes/lift_zones.lua', 'runtime-fixes/launchers.lua', 'runtime-fixes/movement_limits.lua'}
EXPECTED = {'vehicle_actions.py', 'vehicle_assets.py'} | {
    f'runtime-fixes/vehicle_{name}.lua'
    for name in 'anim audio client controls debris driver fleet flight ground hold hover hud picker lights model motion mounts nozzles runtime scenery shot shot_log spawn station view'.split()
} | {f'runtime-fixes/vehicle_picker_{name}.png' for name in ('deck', 'focus', 'cycle', 'tank', 'shrike')}


class VehiclePackagingTests(unittest.TestCase):
    def test_full_desktop_and_both_windows_overlays_use_only_the_client_modules(self):
        self.assertEqual(set(VEHICLE_FILES), EXPECTED)
        self.assertEqual(len(VEHICLE_FILES), len(EXPECTED))
        for name in EXPECTED.union(ASSET_PACK_FILES, MOVEMENT):
            self.assertEqual(RELEASE_FILES[name], name)
            self.assertEqual(SOURCE_MEMBERS[name], name)
            self.assertIn(name, NEW_SOURCE_MEMBERS)
            self.assertEqual(source_payload(ROOT, name), (ROOT/name).read_bytes())
        with TemporaryDirectory() as temporary:
            output = Path(temporary)
            copy_vehicle_runtime(output)
            inventory = {p.relative_to(output).as_posix(): p.read_bytes()
                         for p in output.rglob('*') if p.is_file()}
            self.assertEqual(inventory, {name: (ROOT/name).read_bytes() for name in EXPECTED | {'lua/client.lua'}})

    def test_full_rebuild_adds_launcher_and_replaces_existing_conduit_once(self):
        from test_player_release import PlayerReleaseTests

        fixture = PlayerReleaseTests('test_real_hash_audit_and_catalog_match')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.files['runtime-fixes/lift_zones.lua'] = b'-- old version'
        fixture.rebuild()
        base = fixture.archive()
        names = MOVEMENT | EXPECTED | {'lua/client.lua', 'runtime-fixes/projectile_inheritance.lua'}
        output = build(base, sha(base.read_bytes()), fixture.server, fixture.root/'out', source=ROOT,
                       frontend_ref='a'*40, backend_ref='b'*40, tag='test', release_id='test', archive_name='test.zip',
                       source_members={name: SOURCE_MEMBERS[name] for name in names})
        with ZipFile(output) as archive:
            prefix = 'TRIBES3-Community-Starter/'
            rows = json.loads(archive.read(prefix + INVENTORY))['files']
            for name in names:
                data = (ROOT/name).read_bytes()
                self.assertEqual(archive.namelist().count(prefix + name), 1)
                self.assertEqual(archive.read(prefix + name), data)
                self.assertEqual([r['sha256'] for r in rows if r['path'] == name], [sha(data)])

    def test_linux_reuses_verified_windows_vehicle_files(self):
        # source_package is the Linux builder's verified input, including the shared gameplay runtime.
        source = 'a' * 40
        files = {name: (ROOT/name).read_bytes() for name in EXPECTED | MOVEMENT}
        files['RELEASE.json'] = release_file('test', '2026.12.19.001')
        files['SOURCE-INFO.json'] = encoded({'release': 'test-v2026.12.19.001', 'source_commits': {'frontend': source}})
        base = BytesIO()
        with ZipFile(base, 'w') as archive:
            inventory = []
            for name, raw in files.items():
                archive.writestr('Client Files/' + name, raw)
                inventory.append({'path': name, 'bytes': len(raw), 'sha256': sha(raw)})
            archive.writestr('Client Files/package-manifest.json', json.dumps({'files': inventory}))
        payload, _, _ = source_package(base, source)
        self.assertEqual(payload, files)

    def test_requesting_one_runtime_module_pairs_all_adapters_across_channels(self):
        common = EXPECTED.union(ASSET_PACK_FILES, MOVEMENT, {'client.py', 'community_game.py', 'lua/client.lua', 'map_sync.py'})
        for channel, (_, allowed) in UPDATE_CHANNELS.items():
            required = common.copy()
            if channel in (DIRECT_CHANNEL, LINUX_CHANNEL):
                required.add('direct_client.py')
            if channel == LINUX_CHANNEL:
                required.update({'ubuntu_starter.py', 'ubuntu_join_worker.py'})
            for name in required:
                paths = with_launcher_carriers(with_match_runtime({name}, channel))
                self.assertTrue(required <= paths <= allowed, (channel, name))
            self.assertEqual(with_match_runtime({'player_names.py'}, channel), {'player_names.py'})
            for name in ('host', 'seat', 'pose', 'other'):
                self.assertNotIn(f'runtime-fixes/vehicle_{name}.lua', allowed)

    def test_cumulative_direct_update_still_fits_signed_index_and_file_limits(self):
        for channel in (DIRECT_CHANNEL, LINUX_CHANNEL):
            files, blobs = {}, {}
            for name in sorted(UPDATE_CHANNELS[channel][1]):
                raw = source_payload(ROOT, name, windows_revision=1)
                add_payload(name, raw, files, blobs, channel=channel, log=lambda message: None)
            payload = encoded(dict(channel=channel, revision=12, issued=1790000000, expires=1790600000, files=files))
            signature = bytes(512)  # fixture checks envelope size and inventory, not signing
            envelope = encoded(dict(payload=b64encode(payload).decode(), signature=b64encode(signature).decode()))
            result = decode_index(envelope, channel=channel, now=1790000000,
                                  verifier=lambda data, sig: data == payload and sig == signature)
            self.assertTrue(EXPECTED | MOVEMENT <= result['files'].keys())

    def test_incremental_replaces_only_changed_file_and_rolls_back_on_both_platforms(self):
        for module in ('driver', 'audio', 'nozzles', 'debris', 'shot'):
            with self.subTest(module=module):
                self._check_incremental(f'runtime-fixes/vehicle_{module}.lua')

    def _check_incremental(self, changed):
        payload = {name: (ROOT/name).read_bytes() for name in EXPECTED | MOVEMENT}
        previous = dict(payload, **{changed: b'-- prior vehicle module'})
        for channel, index_name in ((DIRECT_CHANNEL, INDEX), (LINUX_CHANNEL, LINUX_INDEX)):
            with TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                state = root / '.starter-update'
                state.mkdir()
                for name, raw in previous.items():
                    (root/name).parent.mkdir(exist_ok=True)
                    (root/name).write_bytes(raw)
                manifest = dict(map_runtime={}, direct_host_contract=1, linux_starter_update_channel=LINUX_CHANNEL,
                                files=[dict(path=name, bytes=len(raw), sha256=sha(raw)) for name, raw in previous.items()])
                requests = []

                def fetch(name, limit):
                    requests.append(name)
                    if name == index_name:
                        return envelope(payload, channel=channel)
                    return payload[changed]

                (root/INVENTORY).write_bytes(encoded(manifest))
                self.assertTrue(prepare(root, state, channel=channel, fetch=fetch, verifier=verify_fixture))
                self.assertEqual(requests, [index_name, f'starter-file-{sha(payload[changed])}.bin'])
                self.assertEqual((root/changed).read_bytes(), payload[changed])
                self.assertTrue(recover(root, state, channel=channel))
                self.assertEqual((root/changed).read_bytes(), previous[changed])
                self.assertEqual((root/INVENTORY).read_bytes(), encoded(manifest))
