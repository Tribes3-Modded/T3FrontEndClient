"""The Starter's sound pack downloader (T3BackEndServer#117): index selection, hash checks, caching, fallback."""
from contextlib import redirect_stdout
import hashlib
import io
import json
import shutil
from pathlib import Path
import tempfile
import os
import time
import unittest
from unittest.mock import call, patch
import urllib.error
from zipfile import ZipFile

import sound_packs
from release_contract import RELEASE_FILE, release_file
from sound_packs import (SoundPackCache, SoundPackError, SoundPackSync, index_channel, requested_set, select_items,
                         stage_rows)

STORE = ('https://store.example', '')
VERSION = '2026.11.29.001'


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


class Response(io.BytesIO):
    def __init__(self, raw, status=200):
        super().__init__(raw)
        self.status = status
        self.length = len(raw)


class FakeStore:
    """An in-memory content store laid out like the R2 bucket: index/, soundpacks/ and files/<sha256>."""

    def __init__(self):
        self.objects = {}
        self.requests = []
        self.items = {'test': [], 'production': []}
        self.busy = {}

    def put(self, key, raw):
        self.objects[key] = raw
        return sha(raw)

    def pack(self, pack_id, version=VERSION, *, released=True, channels=('test', 'production'), extra=b'',
             pack_type=None, extra_files=None):
        sound_set, kind = pack_id.split('-')
        descriptor = json.dumps({'format': 1, 'kind': 'pack', 'set': sound_set, 'pack': pack_id,
                                 'pack_type': pack_type or kind, 'bindings': {}}).encode()
        files = {'pack.json': descriptor,
                 f'content/Community/SoundPacks/{sound_set}/{kind}/SW_one.uasset': b'one' + extra,
                 f'content/Community/SoundPacks/{sound_set}/{kind}/SW_one.uexp': b'one-exp',
                 f'content/Community/SoundPacks/{sound_set}/{kind}/SW_two.uasset': b'two' + pack_id.encode()}
        files.update(extra_files or {})
        rows = [{'path': path, 'bytes': len(raw), 'sha256': self.put('files/' + sha(raw), raw)}
                for path, raw in files.items()]
        manifest = json.dumps({'format': 1, 'kind': 'soundpack', 'id': pack_id, 'version': version,
                               'source_sha': 'fixture', 'created': '2026-11-30T00:00:00Z',
                               'total_bytes': sum(row['bytes'] for row in rows), 'files': rows}).encode()
        key = f'soundpacks/{pack_id}/{version}.json'
        item = {'kind': 'soundpack', 'id': pack_id, 'version': version, 'manifest': key,
                'manifestSha256': self.put(key, manifest), 'released': released,
                'minHostVersion': None, 'minClientVersion': None}
        for channel in channels:
            self.items[channel] = [row for row in self.items[channel] if row['id'] != pack_id] + [item]
        return item, rows

    def open(self, request, timeout=None):
        assert request.get_header('User-agent') == sound_packs.AGENT
        key = request.full_url.removeprefix(STORE[0] + '/')
        self.requests.append(key)
        if self.busy.get(key):
            self.busy[key] -= 1
            raise urllib.error.HTTPError(request.full_url, 429, 'busy', {'Retry-After': '1'}, None)
        if key.startswith('index/'):
            channel = key[len('index/'):-len('.json')]
            return Response(json.dumps({'format': 1, 'channel': channel, 'updated': 'now',
                                        'items': [{'kind': 'map', 'id': 'Other'}] + self.items[channel]}).encode())
        if key not in self.objects:
            raise urllib.error.HTTPError(request.full_url, 404, 'missing', {}, None)
        return Response(self.objects[key])

    def file_requests(self):
        return [key for key in self.requests if key.startswith('files/')]


class RequestedSetTest(unittest.TestCase):
    def test_reads_both_lua_forms_and_ignores_unknown_or_conflicting_sets(self):
        self.assertEqual(requested_set(b'return {["sound_set"]="T2",["liquids"]={}}'), 'T2')
        self.assertEqual(requested_set("descriptor = { sound_set = 'TA' }"), 'TA')
        self.assertIsNone(requested_set(b'return {name="Katabatic"}'))
        self.assertIsNone(requested_set(b'sound_set="T3"'))  # retail sounds need no download
        self.assertIsNone(requested_set(b'sound_set="T2" other={sound_set="TA"}'))
        self.assertIsNone(requested_set(b'my_sound_set="T2"'))


class IndexSelectionTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()

    def index(self, channel='test'):
        return json.loads(self.store.open(_request(f'index/{channel}.json')).read())

    def test_selects_released_env_and_mus_for_the_set_only(self):
        self.store.pack('T2-ENV')
        self.store.pack('T2-MUS')
        self.store.pack('TA-ENV', released=False)
        self.assertEqual([item['id'] for item in select_items(self.index(), 'test', 'T2')], ['T2-ENV', 'T2-MUS'])
        self.assertEqual(select_items(self.index(), 'test', 'TA'), [])

    def test_channel_must_match_and_test_only_releases_stay_off_production(self):
        self.store.pack('T2-ENV', channels=('test',))
        with self.assertRaises(SoundPackError):
            select_items(self.index('test'), 'production', 'T2')
        self.assertEqual(select_items(self.index('production'), 'production', 'T2'), [])

    def test_client_version_gate_and_invalid_items(self):
        item, _ = self.store.pack('T2-ENV')
        item['minClientVersion'] = '2026.12.01.001'
        self.assertEqual(select_items(self.index(), 'test', 'T2'), [])
        self.assertEqual(len(select_items(self.index(), 'test', 'T2', client_version='2026.12.02.004')), 1)
        item['manifest'] = '../escape.json'
        with self.assertRaises(SoundPackError):
            select_items(self.index(), 'test', 'T2')
        with self.assertRaises(SoundPackError):
            select_items(self.index(), 'test', 'T3')

    def test_channel_follows_the_starter_release(self):
        for release, expected in (('stable', 'production'), ('test', 'test'), (None, 'production')):
            with self.subTest(release=release), patch('release_channel.current', return_value=release):
                self.assertEqual(index_channel(Path('.')), expected)


def _request(key):
    import urllib.request
    return urllib.request.Request(STORE[0] + '/' + key, headers={'User-Agent': sound_packs.AGENT})


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='sound-packs-')
        self.workspace = Path(self.tmp.name).resolve()
        self.store = FakeStore()
        self.store.pack('T2-ENV')
        self.store.pack('T2-MUS')
        self.cache = SoundPackCache(self.workspace, 'test')
        self.lines = []

    def tearDown(self):
        self.tmp.cleanup()

    def sync(self, sound_set='T2', **kwargs):
        options = dict(opener=self.store.open, emit=self.lines.append, workers=2)
        cache = kwargs.pop('cache', self.cache)
        options.update(kwargs)
        return SoundPackSync(STORE, cache, **options).sync(sound_set)

    def test_installs_verified_packs_once_per_version(self):
        self.assertEqual(self.sync(), {'T2-ENV': VERSION, 'T2-MUS': VERSION})
        self.assertEqual(len(self.store.file_requests()), 6)  # identical files are stored once
        self.assertTrue(all(line.startswith('SOUND_PACK_INSTALLED|id=T2-') for line in self.lines))
        self.store.requests.clear()
        self.assertEqual(self.sync(), {'T2-ENV': VERSION, 'T2-MUS': VERSION})
        self.assertEqual(self.store.requests, ['index/test.json'])  # nothing downloaded twice

    def test_a_new_version_downloads_only_the_changed_files(self):
        self.sync()
        self.store.requests.clear()
        self.store.pack('T2-ENV', '2026.12.02.001', extra=b'-v2')
        self.assertEqual(self.sync()['T2-ENV'], '2026.12.02.001')
        self.assertEqual(len(self.store.file_requests()), 1)
        self.assertEqual(self.cache.receipt('T2-ENV')[0]['version'], '2026.12.02.001')

    def test_older_zip_cannot_replace_a_newer_pack_with_a_missing_file(self):
        self.sync()
        newer = '2026.12.02.001'
        _, rows = self.store.pack('T2-ENV', newer, extra=b'-new')
        self.sync()
        selected = self.cache.selection('T2-ENV')
        changed = next(row for row in rows if row['path'].endswith('SW_one.uasset'))
        self.cache.file(changed['sha256']).unlink()
        self.store.pack('T2-ENV')  # the channel rolled back, and the older pack remains cached
        sync = SoundPackSync(STORE, self.cache, opener=self.store.open)
        result = {'installed': [], 'skipped': [], 'rejected': []}
        sync.import_archive({'T2-ENV': VERSION}, self.fail, result)
        self.assertEqual(self.cache.selection('T2-ENV'), selected)
        self.assertEqual(result['installed'], [])
        self.assertIn(newer, result['rejected'][0])

    def test_combined_zip_uses_only_released_pack_hashes_and_preserves_the_previous_selection(self):
        from map_sync import MapSync
        from map_sync_contract import MAP_ARCHIVE_ASSETS

        self.sync()
        previous = self.cache.selection('T2-ENV')
        new_version = '2026.12.02.001'
        item, env = self.store.pack('T2-ENV', new_version, extra=b'-new')
        item['minClientVersion'] = VERSION
        (self.workspace / RELEASE_FILE).write_bytes(release_file('test', VERSION))
        _, mus = self.store.pack('T2-MUS', new_version, extra=b'-music')
        newer_file = next(row for row in env if row['path'].endswith('SW_one.uasset'))
        zip_path = self.workspace / 'combined.zip'
        map_ids = {'Raindance': 'a' * 64}
        sync = MapSync(None, self.workspace, self.workspace)
        sync.start(2, session_version=3, content_store={'url': STORE[0]})
        sync.pack_opener = self.store.open
        index = [{'id': 'Raindance', 'label': 'Raindance', 'contentHash': map_ids['Raindance']}]
        offered = {'T2-ENV': new_version, 'T2-MUS': new_version, 'TA-ENV': new_version}

        def write_zip(tamper):
            with ZipFile(zip_path, 'w') as archive:
                archive.writestr('map-catalog.json', json.dumps({'maps': map_ids}))
                archive.writestr('sound-pack-catalog.json', json.dumps({'format': 1, 'soundpacks': offered}))
                for name, row in {row['sha256']: row for row in env + mus}.items():
                    raw = self.store.objects[f'files/{name}']
                    archive.writestr(f'{MAP_ARCHIVE_ASSETS}{name}.asset',
                                     b'X' * len(raw) if tamper and row == newer_file else raw)

        with (patch.object(sync, 'map_index', return_value=index),
              patch.object(sync, 'local_maps', return_value=[dict(index[0], state='Downloaded')])):
            self.store.requests.clear()
            write_zip(tamper=True)
            first = sync.import_map_archive(zip_path)
            self.assertEqual(first['installed'], [f'T2-MUS {new_version}'], first)
            self.assertEqual(first['skipped'], ['Raindance'])
            self.assertIn('failed verification', first['rejected'][0])
            self.assertIn('not listed for the current channel', first['rejected'][1])
            self.assertEqual(self.cache.selection('T2-ENV'), previous)
            self.assertFalse(self.cache.file(newer_file['sha256']).exists())

            write_zip(tamper=False)
            second = sync.import_map_archive(zip_path)
            self.assertEqual(second['installed'], [f'T2-ENV {new_version}'])
            self.assertEqual(second['skipped'], ['Raindance', f'T2-MUS {new_version}'])
            self.assertEqual(self.cache.file(newer_file['sha256']).read_bytes(), b'one-new')
            self.assertEqual(self.cache.receipt('T2-ENV')[0]['version'], new_version)
            self.assertIsNotNone(self.cache.verified('T2-ENV', previous['manifestSha256']))
            self.cache.file(newer_file['sha256']).write_bytes(b'X' * newer_file['bytes'])
            repaired = sync.import_map_archive(zip_path)
            self.assertEqual(repaired['installed'], [f'T2-ENV {new_version}'])
            self.assertIsNotNone(self.cache.installed('T2-ENV', full=True))
            self.assertFalse(self.store.file_requests())
            self.assertFalse(list(self.cache.root.glob('.zip-import-*')))

    def test_a_file_that_fails_its_hash_never_installs_its_pack(self):
        _, rows = self.store.pack('T2-ENV', '2026.12.02.001', extra=b'-tampered')
        changed = next(row for row in rows if row['path'].endswith('SW_one.uasset'))
        self.store.objects['files/' + changed['sha256']] = b'X' * changed['bytes']
        self.assertEqual(self.sync(), {'T2-MUS': VERSION})
        self.assertTrue(any('SHA-256' in line for line in self.lines))
        self.assertIsNone(self.cache.receipt('T2-ENV'))
        self.assertFalse(self.cache.file(changed['sha256']).exists())
        self.assertEqual(list((self.cache.root / 'files').glob('*.tmp')), [])

    def test_a_changed_manifest_or_wrong_pack_json_is_refused(self):
        item, _ = self.store.pack('T2-ENV')
        self.store.objects[item['manifest']] += b' '
        self.assertEqual(self.sync(), {'T2-MUS': VERSION})
        self.assertTrue(any('SHA-256' in line for line in self.lines))
        self.store.pack('T2-ENV', pack_type='MUS')
        self.assertEqual(self.sync(), {'T2-MUS': VERSION})
        self.assertTrue(any('different pack' in line for line in self.lines))
        self.assertIsNone(self.cache.receipt('T2-ENV'))

    def test_a_busy_store_is_waited_out(self):
        self.store.busy['index/test.json'] = 2
        # Only skip the store delay. Worker threads use their own events to signal startup (#1153).
        cancelled = sound_packs.threading.Event()
        with patch.object(cancelled, 'wait', return_value=False) as wait:
            installed = self.sync(cancelled=cancelled)
        self.assertEqual(wait.call_args_list, [call(1), call(1)])
        self.assertEqual(self.store.requests.count('index/test.json'), 3)
        self.assertEqual(installed, {'T2-ENV': VERSION, 'T2-MUS': VERSION})
        for pack_id in installed:
            self.assertIsNotNone(self.cache.installed(pack_id, full=True))

    def test_cancelling_a_busy_store_wait_stops_before_retry(self):
        self.store.busy['index/test.json'] = 2
        cancelled = sound_packs.threading.Event()

        def cancel(delay):
            cancelled.set()
            return True

        with patch.object(cancelled, 'wait', side_effect=cancel) as wait:
            with self.assertRaisesRegex(SoundPackError, 'cancelled'):
                self.sync(cancelled=cancelled)
        wait.assert_called_once_with(1)
        self.assertEqual(self.store.requests, ['index/test.json'])
        self.assertEqual(stage_rows(self.cache), ([], {}))

    def test_a_damaged_cached_file_is_downloaded_again(self):
        self.sync()
        _, rows = self.cache.installed('T2-ENV')
        row, cached = next(pair for pair in rows if pair[0]['path'].endswith('SW_two.uasset'))  # ENV only
        cached.write_bytes(b'Z' * row['bytes'])
        self.assertIsNotNone(self.cache.installed('T2-ENV'))  # same size: only a full check notices
        self.assertIsNone(self.cache.installed('T2-ENV', full=True))
        self.assertEqual(stage_rows(self.cache)[1], {'T2-MUS': VERSION})
        self.store.requests.clear()
        self.sync()
        self.assertEqual(len(self.store.file_requests()), 1)
        self.assertIsNotNone(self.cache.installed('T2-ENV', full=True))

    def test_a_join_never_hashes_unchanged_pack_files_again(self):
        """Guard for sound-pack-no-rehash (T3FrontEndClient#1120): unchanged files come from the digest cache."""
        import verified_file_cache

        cache = verified_file_cache._PROCESS_CACHE
        later = time.time_ns() + 60 * 10**9  # past the racy window of files written just now (#1348)
        self.sync()
        with patch.object(cache, 'wall', return_value=later):
            self.assertIsNotNone(self.cache.installed('T2-ENV', full=True))
            self.assertIsNotNone(self.cache.installed('T2-MUS', full=True))
            opened, real_open = [], Path.open

            def watched(path, *args, **kwargs):
                if path.name.endswith('.asset'):
                    opened.append(path.name)
                return real_open(path, *args, **kwargs)

            with patch.object(Path, 'open', watched):
                self.assertEqual(self.sync(), {'T2-ENV': VERSION, 'T2-MUS': VERSION})
                self.assertIsNotNone(self.cache.installed('T2-ENV', full=True))
            self.assertEqual(opened, [], 'unchanged pack files are not read again')
            _, rows = self.cache.installed('T2-ENV')
            row, cached = next(pair for pair in rows if pair[0]['path'].endswith('SW_two.uasset'))
            cached.write_bytes(b'Z' * row['bytes'])
            os.utime(cached, ns=(later, later))
            self.assertIsNone(self.cache.installed('T2-ENV', full=True))

    def test_out_of_time_stops_without_a_receipt(self):
        ticks = iter(range(0, 10000, 100))
        with self.assertRaisesRegex(SoundPackError, 'ran out of time'):
            self.sync(budget=150, clock=lambda: next(ticks))
        self.assertIsNone(self.cache.receipt('T2-ENV'))

    def test_cancelling_one_pack_stops_the_rest_of_the_sync(self):
        cancelled = sound_packs.threading.Event()
        item = next(item for item in self.store.items['test'] if item['id'] == 'T2-ENV')

        def cancel_on_manifest(request, timeout=None):
            if request.full_url.endswith(item['manifest']):
                cancelled.set()
                raise urllib.error.URLError('connection closed')
            return self.store.open(request, timeout=timeout)

        with self.assertRaises(urllib.error.URLError):
            self.sync(opener=cancel_on_manifest, cancelled=cancelled)
        self.assertEqual(self.store.requests, ['index/test.json'])
        self.assertEqual(stage_rows(self.cache), ([], {}))

    def test_stage_rows_install_pack_json_by_pack_id_and_keep_bundled_packs(self):
        self.sync()
        rows, versions = stage_rows(self.cache)
        names = {row['path'] for row, _ in rows}
        self.assertIn('sound-packs/T2-ENV/pack.json', names)
        self.assertIn('content/Community/SoundPacks/T2/MUS/SW_one.uasset', names)
        self.assertEqual(versions, {'T2-ENV': VERSION, 'T2-MUS': VERSION})
        for row, source in rows:
            self.assertEqual(sha(source.read_bytes()), row['sha256'])
        rows, versions = stage_rows(self.cache, bundled={'sound-packs/T2-ENV/pack.json'})
        self.assertEqual(versions, {'T2-MUS': VERSION})
        self.assertTrue(all('/T2/ENV/' not in row['path'] for row, _ in rows))

    def test_a_pack_the_index_no_longer_offers_is_not_staged_again(self):
        # Guard for sound-pack-withdrawn-not-staged (T3BackEndServer#1424): unlisting reaches a Starter that has it.
        self.sync()
        self.store.items['test'] = [item for item in self.store.items['test'] if item['id'] != 'T2-ENV']
        self.assertEqual(self.sync(), {'T2-MUS': VERSION})
        self.assertIn('SOUND_PACK_WITHDRAWN|id=T2-ENV|channel=test', self.lines)
        rows, versions = stage_rows(self.cache)
        self.assertEqual(versions, {'T2-MUS': VERSION})
        self.assertTrue(all('/T2/ENV/' not in row['path'] for row, _ in rows))
        # Its verified files stay cached: listing it again needs no download.
        self.store.pack('T2-ENV')
        self.store.requests.clear()
        self.assertEqual(self.sync(), {'T2-ENV': VERSION, 'T2-MUS': VERSION})
        self.assertEqual(self.store.file_requests(), [])

    def test_an_unreleased_pack_already_cached_is_not_staged(self):
        # Guard for sound-pack-withdrawn-not-staged (T3BackEndServer#1424): released=false in the index.
        self.sync()
        self.store.pack('T2-ENV', released=False)
        self.sync()
        self.assertEqual(stage_rows(self.cache)[1], {'T2-MUS': VERSION})
        # A failed index read withdraws nothing.
        def offline(request, timeout=None):
            raise urllib.error.URLError('offline')
        with self.assertRaises(urllib.error.URLError):
            self.sync(opener=offline)
        self.assertEqual(stage_rows(self.cache)[1], {'T2-MUS': VERSION})

    def test_each_channel_stages_only_what_its_own_index_selected(self):
        self.sync()
        production = SoundPackCache(self.workspace, 'production')
        self.assertEqual(stage_rows(production), ([], {}))

    def test_stable_reuses_a_manifest_verified_on_test(self):
        self.sync()
        self.store.requests.clear()
        production = SoundPackCache(self.workspace, 'production')
        self.assertEqual(self.sync(cache=production), {'T2-ENV': VERSION, 'T2-MUS': VERSION})
        self.assertEqual(self.store.requests, ['index/production.json'])  # no manifest, no files
        self.assertEqual([line.split('|')[0] for line in self.lines[-2:]], ['SOUND_PACK_REUSED'] * 2)
        self.assertEqual(stage_rows(production)[1], {'T2-ENV': VERSION, 'T2-MUS': VERSION})

    def test_a_different_version_on_each_channel_stays_separate(self):
        self.sync()
        production = SoundPackCache(self.workspace, 'production')
        self.sync(cache=production)
        beta = '2026.12.02.001'
        self.store.pack('T2-ENV', beta, channels=('test',), extra=b'-beta')
        self.store.requests.clear()
        self.assertEqual(self.sync()['T2-ENV'], beta)
        self.assertEqual(len(self.store.file_requests()), 1)
        self.assertEqual(self.sync(cache=production)['T2-ENV'], VERSION)
        self.assertEqual(stage_rows(self.cache)[1]['T2-ENV'], beta)
        self.assertEqual(stage_rows(production)[1]['T2-ENV'], VERSION)
        beta_rows = {row['sha256'] for row, _ in stage_rows(self.cache)[0]}
        stable_rows = {row['sha256'] for row, _ in stage_rows(production)[0]}
        self.assertNotEqual(beta_rows, stable_rows)

    def test_per_channel_receipts_from_older_starters_still_count(self):
        self.sync()
        shutil.rmtree(self.cache.root / 'verified')  # what a Starter before manifest-keyed receipts left
        self.assertEqual(stage_rows(self.cache)[1], {'T2-ENV': VERSION, 'T2-MUS': VERSION})
        self.assertEqual(len(list((self.cache.root / 'verified').glob('*.json'))), 2)  # migrated on first read
        shutil.rmtree(self.cache.root / 'verified')
        self.store.requests.clear()
        self.sync()
        self.sync(cache=SoundPackCache(self.workspace, 'production'))
        self.assertEqual(self.store.file_requests(), [])
        self.assertFalse(any(key.startswith('soundpacks/') for key in self.store.requests))

    def test_a_receipt_never_vouches_for_a_changed_manifest(self):
        self.sync()
        item = self.cache.selection('T2-ENV')
        manifest = self.cache._manifest_path(item['manifestSha256'])
        manifest.write_bytes(manifest.read_bytes() + b' ')
        self.assertIsNone(self.cache.installed('T2-ENV'))
        self.assertEqual(stage_rows(SoundPackCache(self.workspace, 'production'))[1], {})


class MapSyncFallbackTest(unittest.TestCase):
    """A map's sound packs download after the map is ready; any failure leaves retail T3 sounds."""

    def setUp(self):
        from map_sync import MapSync
        self.tmp = tempfile.TemporaryDirectory(prefix='sound-pack-map-')
        root = Path(self.tmp.name).resolve()
        self.workspace = root / 'workspace'
        self.workspace.mkdir()
        self.sync = MapSync(None, root / 'package', self.workspace)
        self.sync.package.mkdir()
        (self.sync.package / RELEASE_FILE).write_bytes(release_file('test', VERSION))
        self.sync.pack_store = STORE
        self.store = FakeStore()
        self.store.pack('T2-ENV')
        self.store.pack('T2-MUS')
        self.sync.pack_opener = self.store.open
        objectives = b'return {["map_id"]="DraftT2047",["sound_set"]="T2"}'
        row = {'path': 'lua/DraftT2047/objectives.lua', 'bytes': len(objectives), 'sha256': sha(objectives)}
        path = self.sync.session_path(row['sha256'] + '.asset')
        path.parent.mkdir(parents=True)
        path.write_bytes(objectives)
        self.rows, self.sources = {row['path']: row}, {row['path']: None}

    def tearDown(self):
        self.tmp.cleanup()

    def run_sync(self):
        output = io.StringIO()
        with redirect_stdout(output):
            result = self.sync.sync_sound_packs('DraftT2047', self.rows, self.sources)
        return result, output.getvalue()

    def mirror(self, *, corrupt=None, channel='test'):
        import gzip
        from types import SimpleNamespace
        from map_sync_contract import FILE_ROUTE
        mirror = {}
        requested = []
        for key, raw in self.store.objects.items():
            mirror[sha(raw)] = gzip.compress(raw if sha(raw) != corrupt else b'wrong')
        mirror['index.json'] = self.store.open(_request(f'index/{channel}.json')).read()
        prefix = FILE_ROUTE + 'sound/test/'
        self.sync.lobby = SimpleNamespace(request_headers=lambda: {'X-Test': 'lobby'})

        def request(connection, verb, path, headers):
            self.assertEqual(verb, 'GET')
            self.assertTrue(path.startswith(prefix))
            self.assertEqual(headers, {'X-Test': 'lobby'})
            key = path[len(prefix):]
            requested.append(key)
            response = Response(mirror.get(key, b''), status=200 if key in mirror else 404)
            response.getheader = {'Content-Type': 'application/octet-stream', 'Content-Encoding': 'gzip'}.get
            connection.getresponse = lambda: response

        class Connection:
            def close(self):
                pass
        Connection.request = request
        self.sync._connection = Connection
        return requested

    def test_connected_host_supplies_index_manifest_and_files_during_outage(self):
        requested = self.mirror()
        def offline(*args, **kwargs):
            raise urllib.error.URLError('offline')
        self.sync.pack_opener = offline
        result, log = self.run_sync()
        self.assertEqual(result, {'T2-ENV': VERSION, 'T2-MUS': VERSION}, log)
        self.assertEqual(requested[0], 'index.json')
        self.assertEqual(len(requested), 9)
        self.assertIsNotNone(SoundPackCache(self.workspace, 'test').installed('T2-MUS', full=True))
        requested.clear()
        self.assertEqual(self.run_sync()[0], result)
        self.assertEqual(requested, ['index.json'])

    def test_store_index_pins_single_file_fallback(self):
        requested = self.mirror()
        key = next(key for key in self.store.objects if key.startswith('files/'))
        del self.store.objects[key]
        self.assertEqual(self.run_sync()[0], {'T2-ENV': VERSION, 'T2-MUS': VERSION})
        self.assertEqual(requested, [key.split('/')[1]])

    def test_invalid_mirror_does_not_poison_healthy_category(self):
        item = self.store.items['test'][0]
        requested = self.mirror(corrupt=item['manifestSha256'])
        del self.store.objects[item['manifest']]
        self.assertEqual(self.run_sync()[0], {'T2-MUS': VERSION})
        self.assertEqual(requested, [item['manifestSha256']])
        self.assertIsNone(SoundPackCache(self.workspace, 'test').installed('T2-ENV', full=True))

    def test_wrong_channel_mirror_never_serves_a_pack(self):
        requested = self.mirror(channel='production')
        self.sync.pack_opener = lambda *a, **k: (_ for _ in ()).throw(OSError('offline'))
        self.assertIsNone(self.run_sync()[0])
        self.assertEqual(requested, ['index.json'])

    def test_the_maps_set_is_installed_for_the_starters_channel(self):
        result, output = self.run_sync()
        self.assertEqual(result, {'T2-ENV': VERSION, 'T2-MUS': VERSION})
        self.assertIn('SOUND_PACK_INSTALLED|id=T2-ENV', output)
        self.assertIsNotNone(SoundPackCache(self.workspace, 'test').installed('T2-ENV', full=True))

    def test_store_sync_respects_the_running_starter_version(self):
        env, _ = self.store.pack('T2-ENV')
        music, _ = self.store.pack('T2-MUS')
        env['minClientVersion'] = VERSION
        music['minClientVersion'] = '2026.12.02.001'
        self.assertEqual(self.run_sync()[0], {'T2-ENV': VERSION})
        self.assertNotIn(music['manifest'], self.store.requests)

    def test_sound_packs_inherit_the_map_store_opener(self):
        self.sync.store_open = self.store.open
        self.sync.pack_opener = None
        with patch('sound_packs.default_opener', side_effect=AssertionError('Expected the map store opener')):
            result, _ = self.run_sync()
        self.assertEqual(result, {'T2-ENV': VERSION, 'T2-MUS': VERSION})

    def test_store_failures_never_fail_the_map(self):
        def down(request, timeout=None):
            raise urllib.error.URLError('offline')
        self.sync.pack_opener = down
        result, output = self.run_sync()
        self.assertIsNone(result)
        self.assertIn('SOUND_PACK_UNAVAILABLE|map=DraftT2047', output)

    def assert_missing_pack_preserves_the_other_type(self, missing, healthy):
        item = next(item for item in self.store.items['test'] if item['id'] == missing)
        del self.store.objects[item['manifest']]

        result, output = self.run_sync()
        self.assertEqual(result, {healthy: VERSION})
        self.assertIn(f'SOUND_PACK_UNAVAILABLE|id={missing}|', output)
        rows, versions = stage_rows(SoundPackCache(self.workspace, 'test'), ('T2',))
        self.assertEqual(versions, {healthy: VERSION})
        self.assertIn(f'sound-packs/{healthy}/pack.json', {row['path'] for row, _ in rows})

    def test_missing_environment_manifest_keeps_music_available(self):
        self.assert_missing_pack_preserves_the_other_type('T2-ENV', 'T2-MUS')

    def test_missing_music_manifest_keeps_environment_available(self):
        self.assert_missing_pack_preserves_the_other_type('T2-MUS', 'T2-ENV')

    def test_both_missing_manifests_leave_the_map_on_retail_audio(self):
        for item in self.store.items['test']:
            del self.store.objects[item['manifest']]

        result, output = self.run_sync()
        self.assertIsNone(result)
        self.assertIn('SOUND_PACK_UNAVAILABLE|map=DraftT2047', output)
        self.assertEqual(stage_rows(SoundPackCache(self.workspace, 'test'), ('T2',)), ([], {}))

    def test_no_store_or_no_requested_set_downloads_nothing(self):
        self.sync.pack_store = None
        self.assertEqual(self.run_sync(), (None, ''))
        self.sync.pack_store = STORE
        self.assertEqual(self.sync.sync_sound_packs('Katabatic', self.rows, self.sources), None)
        self.assertEqual(self.store.requests, [])


if __name__ == '__main__':
    unittest.main()
