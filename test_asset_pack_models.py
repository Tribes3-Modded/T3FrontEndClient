"""Asset pack models on the client (#614): install from the store, stage, draw; never in front of a join.

T3BackEndServer docs/ASSET_PACKS.md "Store layout" and "Fallback": the model files are the pack's cooked
content/Community/AssetPacks/ files, listed in assetpacks/<id>/<version>.json; a missing model draws retail.
"""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import asset_packs
from asset_packs import ModelUnavailable

VERSION = '2026.12.19.002'
STORE = ('https://store.example', '')
FILES = {
    'content/Community/AssetPacks/TA/BASE/VehicleStation/SK_STN_Vehicle.uasset': b'station-mesh',
    'content/Community/AssetPacks/TA/BASE/VehicleStation/SK_STN_Vehicle.uexp': b'station-mesh-body',
    'content/Community/AssetPacks/TA/BASE/Generator/SK_STN_BaseGenerator.uasset': b'generator-mesh',
}
PACK_JSON = b'{"id":"TA-BASE"}'


def row(path, raw):
    return {'path': path, 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}


def manifest(files=None, *, version=VERSION, pack_json=PACK_JSON, extra=()):
    rows = [row('pack.json', pack_json), row('source/models/SK_STN_Vehicle.fbx', b'fbx')]
    rows += [row(path, raw) for path, raw in (files or FILES).items()]
    rows += list(extra)
    return json.dumps({'format': 1, 'kind': 'assetpack', 'id': 'TA-BASE', 'version': version,
                       'source_sha': '0' * 40, 'created': 'x', 'total_bytes': 1, 'files': rows}).encode()


class FakeStore:
    """files/<sha256> and assetpacks/... from dicts; records each key asked for."""

    def __init__(self, documents, blobs, *, gate=None):
        self.documents, self.blobs, self.asked, self.gate = documents, blobs, [], gate

    def __call__(self, request, timeout):
        key = request.full_url[len(STORE[0]) + 1:]
        self.asked.append(key)
        if self.gate is not None:
            self.gate.wait(10)
        if key.startswith('files/'):
            raw = self.blobs.get(key[len('files/'):])
        else:
            raw = self.documents.get(key)
        stream = io.BytesIO(raw or b'')
        return mock.MagicMock(status=200 if raw is not None else 404, read=stream.read,
                              __enter__=lambda s: s, __exit__=lambda *a: False)


def store_for(document=None, files=None):
    files = FILES if files is None else files
    document = manifest(files) if document is None else document
    blobs = {hashlib.sha256(raw).hexdigest(): raw for raw in files.values()}
    return FakeStore({f'assetpacks/TA-BASE/{VERSION}.json': document}, blobs)


PACK = {'sha256': hashlib.sha256(PACK_JSON).hexdigest(), 'bytes': len(PACK_JSON)}


class InstallModelTest(unittest.TestCase):
    """Guard for asset-pack-model-installs: exactly one version, every file checked, the record written last."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.lines = []

    def install(self, store, **kwargs):
        kwargs.setdefault('pack_json', PACK)
        return asset_packs.install_model(self.root, 'TA-BASE', VERSION, store=STORE, opener=store,
                                         emit=self.lines.append, **kwargs)

    def test_the_announced_version_is_installed_and_recorded(self):
        store = store_for()
        self.assertEqual(self.install(store), VERSION)
        self.assertEqual(asset_packs.installed_model(self.root, 'TA-BASE'), VERSION)
        self.assertEqual(store.asked[0], f'assetpacks/TA-BASE/{VERSION}.json')
        # Only the cooked model files: never pack.json or the source models.
        self.assertEqual(sorted(store.asked[1:]), sorted('files/' + hashlib.sha256(raw).hexdigest()
                                                         for raw in FILES.values()))
        rows, versions = asset_packs.staged_model_rows(self.root)
        self.assertEqual(versions, {'TA-BASE': VERSION})
        self.assertEqual({item['path'] for item, _ in rows}, set(FILES))
        for item, path in rows:
            self.assertEqual(path.read_bytes(), FILES[item['path']])
        self.assertIn(f'ASSET_PACK_MODEL_INSTALLED|id=TA-BASE|version={VERSION}|files=3|downloaded=3', self.lines)

    def test_a_second_install_downloads_nothing(self):
        self.install(store_for())
        store = store_for()
        self.install(store)
        self.assertEqual(store.asked, [f'assetpacks/TA-BASE/{VERSION}.json'])

    def test_a_manifest_that_is_not_the_announced_pack_json_is_refused(self):
        with self.assertRaisesRegex(ModelUnavailable, 'announced pack.json'):
            self.install(store_for(manifest(pack_json=b'{"id":"other"}')))
        self.assertIsNone(asset_packs.installed_model(self.root, 'TA-BASE'))

    def test_the_index_hash_must_match_the_manifest(self):
        document = manifest()
        with self.assertRaisesRegex(ModelUnavailable, 'does not match the index'):
            self.install(store_for(document), pack_json=None, manifest_sha256='0' * 64)
        self.assertEqual(self.install(store_for(document), pack_json=None,
                                      manifest_sha256=hashlib.sha256(document).hexdigest()), VERSION)

    def test_another_version_in_the_manifest_is_refused(self):
        with self.assertRaisesRegex(ModelUnavailable, 'not this pack version'):
            self.install(store_for(manifest(version='2026.12.19.001')))

    def test_files_outside_the_pack_are_refused(self):
        for path in ('content/Community/AssetPacks/T2/BASE/SK_G.uasset',
                     'content/Community/AssetPacks/TA/BASE/../../Maps/x.uasset',
                     'content/Community/AssetPacks/TA/BASE/SK_G.exe',
                     'content/Community/AssetPacks/TA/BASE/SK_G'):
            with self.assertRaisesRegex(ModelUnavailable, 'outside its pack', msg=path):
                self.install(store_for(manifest(extra=[row(path, b'x')])))

    def test_a_file_with_other_bytes_is_refused_and_the_old_model_stays(self):
        self.install(store_for())
        bad = dict(FILES)
        path = 'content/Community/AssetPacks/TA/BASE/Generator/SK_STN_BaseGenerator.uasset'
        bad[path] = b'generator-mesh-v2'
        store = store_for(manifest(bad))
        store.blobs[hashlib.sha256(bad[path]).hexdigest()] = b'tampered-bytes!!!'
        record = (self.root / 'asset-packs/models/TA-BASE.json').read_bytes()
        with self.assertRaisesRegex(ModelUnavailable, 'does not match its manifest'):
            asset_packs.install_model(self.root, 'TA-BASE', VERSION, store=STORE, opener=store,
                                      pack_json=PACK, emit=self.lines.append)
        self.assertEqual((self.root / 'asset-packs/models/TA-BASE.json').read_bytes(), record)
        self.assertFalse(list((self.root / 'asset-packs/content').glob('*.tmp')))

    def test_nothing_ties_an_unannounced_manifest(self):
        with self.assertRaisesRegex(ModelUnavailable, 'Nothing ties'):
            self.install(store_for(), pack_json=None)

    def test_same_size_damage_does_not_block_a_retail_join(self):
        self.install(store_for())
        path = asset_packs.staged_model_rows(self.root)[0][0][1]
        path.write_bytes(b'x' * path.stat().st_size)
        self.assertEqual(asset_packs.staged_model_rows(self.root), ([], {}))
        self.install(store_for())
        self.assertEqual(asset_packs.staged_model_rows(self.root)[1], {'TA-BASE': VERSION})

    def test_an_incomplete_cache_is_not_staged(self):
        self.install(store_for())
        asset_packs.staged_model_rows(self.root)[0][0][1].unlink()
        self.assertEqual(asset_packs.staged_model_rows(self.root), ([], {}))


class NeverBlocksTest(unittest.TestCase):
    """Guard for asset-pack-model-never-blockss: the join returns while the model still downloads."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)

    def sync(self, store):
        from map_sync import MapSync
        sync = MapSync.__new__(MapSync)
        sync.workspace, sync.store_lock, sync.pack_store = self.root, threading.Lock(), STORE
        sync.pack_opener, sync.store_open, sync.lobby = store, store, None
        sync._check_cancelled = lambda: None
        return sync

    def test_install_in_background_returns_at_once(self):
        store = store_for()
        store.gate = self.gate
        started = time.monotonic()
        thread = asset_packs.install_in_background(self.root, 'TA-BASE', VERSION, store=STORE, opener=store,
                                                   pack_json=PACK, emit=lambda line: None)
        self.assertLess(time.monotonic() - started, 1)
        self.assertTrue(thread.is_alive())
        self.assertIsNone(asset_packs.install_in_background(self.root, 'TA-BASE', VERSION, store=STORE,
                                                            opener=store, pack_json=PACK, emit=lambda line: None))
        self.gate.set()
        thread.join(10)
        self.assertEqual(asset_packs.installed_model(self.root, 'TA-BASE'), VERSION)

    def test_a_model_whose_files_went_missing_is_installed_again(self):
        asset_packs.install_model(self.root, 'TA-BASE', VERSION, store=STORE, opener=store_for(), pack_json=PACK,
                                  emit=lambda line: None)
        self.assertIsNone(asset_packs.install_in_background(self.root, 'TA-BASE', VERSION, store=STORE,
                                                            opener=store_for(), pack_json=PACK, emit=lambda line: None))
        asset_packs.staged_model_rows(self.root)[0][0][1].unlink()
        thread = asset_packs.install_in_background(self.root, 'TA-BASE', VERSION, store=STORE, opener=store_for(),
                                                   pack_json=PACK, emit=lambda line: None)
        thread.join(10)
        self.assertEqual(asset_packs.staged_model_rows(self.root)[1], {'TA-BASE': VERSION})

    def test_the_join_fetch_does_not_wait_for_the_model(self):
        announcement = {'style': 'source_game_default',
                        'packs': [{'id': 'TA-BASE', 'version': VERSION, **PACK}]}
        cached = asset_packs.cache_file(self.root, PACK['sha256'])
        cached.parent.mkdir(parents=True)
        cached.write_bytes(PACK_JSON)
        store = store_for()
        store.gate = self.gate
        sync = self.sync(store)
        with mock.patch('asset_packs.apc.validated_announcement', side_effect=lambda value: value):
            started = time.monotonic()
            result = sync.fetch_asset_packs(announcement)
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual(result, {'TA-BASE': cached})
        self.assertIsNone(asset_packs.installed_model(self.root, 'TA-BASE'))  # still downloading
        self.gate.set()
        deadline = time.monotonic() + 10
        while asset_packs.installed_model(self.root, 'TA-BASE') is None and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(asset_packs.installed_model(self.root, 'TA-BASE'), VERSION)

    def test_the_map_sync_prefetch_reads_the_index_off_the_sync_path(self):
        objectives = b'return {\n asset_packs={"TA-BASE"},\n source_units_per_metre=52.0833,\n}\n'
        index = json.dumps({'items': [{'kind': 'assetpack', 'id': 'TA-BASE', 'version': VERSION, 'released': True,
                                       'manifestSha256': hashlib.sha256(manifest()).hexdigest(),
                                       'minClientVersion': None}]}).encode()
        store = store_for()
        store.documents['index/test.json'] = index
        store.gate = self.gate
        sync = self.sync(store)
        sync.package = self.root
        sync._content_release = lambda: ('test', '2026.12.20.002')
        (self.root / 'objectives.lua').write_bytes(objectives)
        rows = {'lua/M/objectives.lua': {'sha256': hashlib.sha256(objectives).hexdigest(), 'bytes': len(objectives)}}
        started = time.monotonic()
        threads = sync.prefetch_asset_pack_models('M', rows, {'lua/M/objectives.lua': 'objectives.lua'})
        self.assertLess(time.monotonic() - started, 1)
        self.gate.set()
        for thread in threads:
            thread.join(10)
        deadline = time.monotonic() + 10
        while asset_packs.installed_model(self.root, 'TA-BASE') is None and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(asset_packs.installed_model(self.root, 'TA-BASE'), VERSION)
        self.assertIn('index/test.json', store.asked)

    def test_the_index_respects_the_starters_version(self):
        index = json.dumps({'items': [{'kind': 'assetpack', 'id': 'TA-BASE', 'version': VERSION, 'released': True,
                                       'manifestSha256': 'a' * 64, 'minClientVersion': '2026.12.20.001'}]})
        self.assertEqual(asset_packs.index_model(index, 'TA-BASE', '2026.12.20.002'), (VERSION, 'a' * 64))
        self.assertIsNone(asset_packs.index_model(index, 'TA-BASE', '2026.12.19.009'))
        self.assertIsNone(asset_packs.index_model(index, 'TA-VEH', '2026.12.20.002'))


class StagedModelsTest(unittest.TestCase):
    """Guard for asset-pack-model-version-matchs: the session records what it staged; only that is drawn."""

    def test_the_entry_draws_only_what_the_prepared_game_holds(self):
        import client_entry
        self.assertEqual(client_entry.staged_asset_pack_models({}), {})
        self.assertEqual(client_entry.staged_asset_pack_models({'asset_pack_models': 'x'}), {})
        self.assertEqual(client_entry.staged_asset_pack_models({'asset_pack_models': {'TA-BASE': VERSION}}),
                         {'TA-BASE': VERSION})
        source = (Path(client_entry.__file__)).read_text(encoding='utf-8')
        self.assertIn("staged=staged if staged is not None else {}", source)
        self.assertIn('asset_pack_models=staged_asset_pack_models(prepared)', source)
        self.assertIn('asset_pack_models=installed_asset_pack_models(workspace)', source)


if __name__ == '__main__':
    unittest.main()
