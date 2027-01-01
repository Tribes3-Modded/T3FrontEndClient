import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
from base64 import b64decode
from contextlib import ExitStack, contextmanager, redirect_stdout
from io import StringIO
import gzip
import hashlib
from http.client import HTTPResponse
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import time
import threading
from threading import Thread
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from zipfile import ZipFile

from client_preparation import _try_lock
from map_sync import INCOMPLETE_DOWNLOAD_GRACE_NS, MapSync, load_overlay, overlay
import map_sync
from map_sync_contract import (MAP_ARCHIVE_ASSETS, MAP_ARCHIVE_NAME,
                               SESSION_CORE, SESSION_INDEX, SESSION_MAP, SESSION_SHARED,
                               encode, map_catalog, sha256_bytes)
from community_maps import MapDefinition, custom_definitions, lua_map_definitions
from client_bootstrap import CONTRACT, map_name

LEVEL = 'content/Maps/Community/Outpost/Arena_Outpost_P'
ASSET = 'content/Community/Outpost/Fixture.uasset'
OLD = 'content/Community/Outpost/Removed.uexp'
NEW = 'content/Community/Outpost/New.uexp'


def row(name, data):
    return {'path': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


class RetiredCatalogTest(unittest.TestCase):
    """Use the shipped identity tables without adding a bundled map to BY_ID (#746)."""

    def replacement(self, name, *, explicit=False, stripped=False, version=2):
        definition = {name: {'label': 'Portable', 'asset_group': 'Portable', 'level': 'Arena_Portable_P'}}
        stem = 'content/Maps/Community/Portable/Arena_Portable_P'
        files = [row(stem + '.umap', b'map'), row(stem + '.uexp', b'export'),
                 row('content/Community/Portable/Rock.uasset', b'asset')]
        base = row('base-game-manifest.json', b'game')
        lua = 'lua/community_maps.lua'
        runtime = [lua] if explicit else []
        host = dict(community_maps=[name], map_definitions=definition, map_runtime={name: runtime},
                    files=[base, row(lua, b'runtime'), *files])
        remote = dict(format=version, maps=map_catalog(host), shared_content={}, files=files,
                      community_maps=[name], map_definitions=definition)
        if version == map_sync.SESSION_VERSION:
            remote['runtime'] = runtime
        bundled = dict(community_maps=['Drydock'], map_runtime={'Drydock': [lua]},
                       files=[base, row(lua, b'runtime')])
        if not stripped:
            bundled['community_maps'].append(name)
            bundled['map_runtime'][name] = [lua]
        if explicit:
            bundled['map_definitions'] = definition
            bundled['files'].extend(files)
        self.assertEqual(overlay(bundled, remote)[2], remote['maps'])
        return bundled, remote

    def test_all_builders_keep_the_verified_catalog_after_a_portable_replacement(self):
        import tarfile
        import build_clan_wars_client as wrapper
        import build_linux_client as linux
        import build_linux_direct_client as direct

        name = 'Stonehenge2026'
        bundled, remote = self.replacement(name)
        old = 'content/Maps/Community/Stonehenge/Arena_Stonehenge_2026_P'
        files = {'base-game-manifest.json': b'game', 'lua/community_maps.lua': b'runtime',
                 old + '.umap': b'old', old + '.uexp': b'export', 'content/Community/Stonehenge/Prop.uasset': b'rock'}
        bundled.update(release_id='Windows-20261108-r12', capabilities=['join-only'], source_commits={},
                       direct_host_contract=True, starter_update_revision=1, starter_update_files=[])

        def manifest(members):
            return dict(bundled, files=[row(path, data) for path, data in members.items()])

        def check(raw):
            final = json.loads(raw)
            self.assertEqual(final['map_runtime'], {name: []})
            self.assertEqual(map_catalog(final), remote['maps'])

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            catalog = root / 'catalog.json'
            catalog.write_bytes(encode(remote))
            index = dict(revision=1, files={})
            (root / direct.INDEX).write_bytes(b'fixture')
            for data in (b'map', b'export', b'asset'):
                (root / (sha256_bytes(data) + '.asset')).write_bytes(data)
            # Exercise the real archive writers and their final fingerprint checks with local fixtures.
            for builder in (linux, direct, wrapper):
                with self.subTest(builder=builder.__name__):
                    members = dict(files)
                    if builder is linux:
                        members.update(dict.fromkeys(linux.WINDOWS_ONLY, b'Windows'))
                        members['RELEASE-INFO.json'] = encode({'verified_map_catalog': map_catalog(manifest(files))})
                        members['SOURCE-INFO.json'] = encode({'source_members': {}})
                    members[linux.MANIFEST] = encode(manifest(members))
                    if builder is direct:
                        members[direct.INVITATION] = b'{}'
                        members[direct.RELEASE] = encode(dict(role='player', group_enrollment=1))
                    if builder is wrapper:
                        source = root / 'base.tar.gz'
                        with tarfile.open(source, 'w:gz') as archive:
                            for path, data in members.items():
                                info = tarfile.TarInfo('base/' + path)
                                info.size = len(data)
                                archive.addfile(info, BytesIO(data))
                        proof = root / 'base.json'
                        proof.write_bytes(encode(dict(archive=source.name, verified_members=len(members),
                                                      bytes=source.stat().st_size, sha256=linux.file_sha(source))))
                        out = root / 'wrapped.zip'
                        with (patch.object(wrapper, 'decode_index', return_value=index),
                              patch.object(wrapper, 'verify_live_revision')):
                            wrapper.build(source, proof, out, feed=root, catalog=catalog, assets=root)
                        with ZipFile(out) as archive:
                            check(archive.read(wrapper.CLIENT + linux.MANIFEST))
                        continue
                    source = root / 'base.zip'
                    with ZipFile(source, 'w') as archive:
                        for path, data in members.items():
                            archive.writestr(linux.WINDOWS_ROOT + path, data)
                    out = root / (builder.__name__ + '.tar.gz')
                    with patch.object(builder, 'git', return_value=''):
                        if builder is linux:
                            linux.build(source, linux.file_sha(source), out, root / 'proof.json', catalog, root)
                        else:
                            with patch.object(direct, 'decode_index', return_value=index):
                                direct.build(source, linux.file_sha(source), catalog, root, root, out)
                    with tarfile.open(out, 'r:gz') as archive:
                        check(archive.extractfile(builder.__name__ + '/' + linux.MANIFEST).read())

    def test_v2_replacement_of_a_retired_bundle_drops_inherited_lua(self):
        # The older package shape is also used by test_build_client_release.base_zip.
        from community_maps import retired_identities

        for name in retired_identities():
            with self.subTest(name=name):
                self.replacement(name)

    def test_retail_only_package_has_no_old_runtime_to_inherit(self):
        self.replacement('Stonehenge2026', stripped=True)

    def test_session_uses_the_explicit_server_runtime(self):
        self.replacement('Stonehenge2026', version=map_sync.SESSION_VERSION)

    def test_existing_explicit_package_keeps_its_own_runtime(self):
        self.replacement('PortableMap', explicit=True)


class MapSyncTest(unittest.TestCase):
    def setUp(self):
        # Bundled (non-native) maps the Starter knows by ID. Every shipped built-in is now native (#978).
        self.enterContext(patch.dict(map_sync.BY_ID, {name: MapDefinition(name, name, name, f'Arena_{name}_P')
                                                      for name in ('Outpost', 'Ridgeline')}))
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.bundled = {'community_maps': ['Outpost'], 'map_runtime': {'Outpost': []},
                        'files': [row('base-game-manifest.json', b'game'), row(LEVEL + '.umap', b'map'),
                                  row(LEVEL + '.uexp', b'export'), row(ASSET, b'old'), row(OLD, b'move')]}
        self.manifest = self.root / 'package-manifest.json'
        self.manifest.write_text(json.dumps(self.bundled))
        self.remote = self.remote_for([*self.bundled['files'][1:3], row(ASSET, b'new'), row(NEW, b'move')])
        self.sync = MapSync(None, self.root, self.root)
        self.sync._inventory = lambda: self.remote

    def remote_for(self, rows):
        catalog = map_catalog(dict(self.bundled, files=[self.bundled['files'][0], *rows]))
        return {'format': 1, 'maps': catalog, 'shared_content': {}, 'files': rows}

    def inventory_connection(self, body, length):
        wire = (f'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n'
                f'Content-Length: {length}\r\n\r\n').encode('ascii') + body
        response = HTTPResponse(Mock(makefile=Mock(return_value=BytesIO(wire))))
        response.begin()
        return Mock(getresponse=Mock(return_value=response))

    def file_connection(self, status, *, body=b'', retry_after=None, content_type=None):
        headers = [f'HTTP/1.1 {status} X', f'Content-Length: {len(body)}']
        if status == 200:
            headers += ['Content-Type: application/octet-stream', 'Content-Encoding: gzip']
        if content_type is not None:
            headers.append(f'Content-Type: {content_type}')
        if retry_after is not None:
            headers.append(f'Retry-After: {retry_after}')
        wire = ('\r\n'.join(headers) + '\r\n\r\n').encode('ascii') + body
        response = HTTPResponse(Mock(makefile=Mock(return_value=BytesIO(wire))))
        response.begin()
        return Mock(getresponse=Mock(return_value=response))

    # Parallel downloads (T3BackEndServer#277) -----------------------------------------------------------------
    def pending_files(self, count):
        return [(row(f'content/Community/Kit/File{index}.uasset', b'file %d' % index),
                 self.root / f'parallel{index}.asset') for index in range(count)]

    def fetch_pending(self, pending):
        self.sync._fetch_pending(pending, None, self.sync._check_cancelled, session=False, optional_paths=frozenset(),
                                 folder=self.root)

    def test_map_files_download_several_at_once_and_are_each_verified(self):
        import threading
        pending = self.pending_files(10)
        index = {entry['path']: number for number, (entry, _) in enumerate(pending)}
        barrier = threading.Barrier(map_sync.DOWNLOAD_WORKERS, timeout=5)
        active, peak, lock = [0], [0], threading.Lock()

        def download(entry, target, check, **_):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            try:
                if index[entry['path']] < map_sync.DOWNLOAD_WORKERS:
                    barrier.wait()  # the first files are all in flight together
                data = b'file %d' % index[entry['path']]
                self.sync._write_asset(BytesIO(data), target, entry['sha256'], entry['bytes'], check=check)
            finally:
                with lock:
                    active[0] -= 1

        with patch.object(self.sync, '_download', side_effect=download):
            self.fetch_pending(pending)
        self.assertEqual(peak[0], map_sync.DOWNLOAD_WORKERS)
        self.assertEqual(self.sync.progress, (len(pending), len(pending)))
        for entry, target in pending:
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), entry['sha256'])

    def test_one_failed_file_stops_the_others_and_is_raised(self):
        pending = self.pending_files(30)
        started = []

        def download(entry, target, check, **_):
            started.append(entry['path'])
            if entry['path'].endswith('File0.uasset'):
                self.sync._write_asset(BytesIO(b'wrong'), target, entry['sha256'], entry['bytes'], check=check)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                check()  # Remain in flight until the download signals its workers to stop.
                time.sleep(0.005)
            self.fail('Another worker failed without stopping this download')

        with patch.object(self.sync, '_download', side_effect=download), \
                self.assertRaisesRegex(ValueError, 'SHA-256|size'):
            self.fetch_pending(pending)
        self.assertFalse((self.root / 'parallel0.asset').exists())
        self.assertLess(len(started), len(pending))

    def test_cancelling_stops_every_worker(self):
        pending = self.pending_files(30)
        calls = []

        def download(entry, target, check, **_):
            calls.append(entry['path'])
            self.sync.cancelled.set()
            check()

        with patch.object(self.sync, '_download', side_effect=download), \
                self.assertRaisesRegex(map_sync.CommunityError, 'cancelled'):
            self.fetch_pending(pending)
        self.assertLessEqual(len(calls), map_sync.DOWNLOAD_WORKERS)
        self.assertFalse(any(target.exists() for _, target in pending))

    def test_rate_limited_file_download_waits_and_retries(self):
        # T3BackEndServer#171: the host answers its per-player limit with 429.
        data = b'converted draft asset'
        entry = row(ASSET, data)
        connections = [self.file_connection(429, retry_after=30), self.file_connection(429, retry_after='soon'),
                       self.file_connection(503, retry_after=2), self.file_connection(429),
                       self.file_connection(200, body=gzip.compress(data))]
        output = self.root / 'fetched.asset'
        with (patch.object(self.sync, 'lobby', Mock()), patch.object(self.sync, '_connection', side_effect=connections),
              patch.object(self.sync.cancelled, 'wait') as wait):
            self.sync._download(entry, output)
        self.assertEqual(output.read_bytes(), data)
        delays = [call.args[0] for call in wait.call_args_list]
        self.assertEqual(len(delays), 4)
        self.assertEqual((delays[0], delays[2]), (10, 2))
        self.assertTrue(2 <= delays[1] < 3 and 4 <= delays[3] < 5)

    # T3BackEndServer#202: files come from the host's content store first, the host second.
    STORE = {'url': 'https://store.example', 'prefix': '_smoke'}

    class StoreResponse(BytesIO):
        def __init__(self, data, status=200):
            super().__init__(data)
            self.status, self.length = status, len(data)

    def test_store_hit_never_contacts_the_host(self):
        data = b'cooked from the store'
        entry, output, urls = row(ASSET, data), self.root / 'store.asset', []
        self.sync.start(2, session_version=3, content_store=self.STORE)
        self.sync.store_open = lambda request, timeout: urls.append(request.full_url) or self.StoreResponse(data)
        with patch.object(self.sync, '_connection', side_effect=AssertionError('host contacted')):
            self.sync._download(entry, output)
        self.assertEqual(output.read_bytes(), data)
        self.assertEqual(urls, [f'https://store.example/_smoke/files/{entry["sha256"]}'])

    def test_a_wrong_store_file_falls_back_to_the_host(self):
        data = b'the real file'
        entry, output = row(ASSET, data), self.root / 'fallback.asset'
        self.sync.start(2, session_version=3, content_store=self.STORE)
        self.sync.store_open = lambda request, timeout: self.StoreResponse(b'tampered bytes')
        with (patch.object(self.sync, 'lobby', Mock()),
              patch.object(self.sync, '_connection', side_effect=[self.file_connection(200, body=gzip.compress(data))])):
            self.sync._download(entry, output)
        self.assertEqual(output.read_bytes(), data)
        self.assertEqual(self.sync.store_misses, 1)
        self.assertEqual(list(self.root.glob('*.tmp')), [])

    def test_a_rate_limited_store_is_waited_out_not_counted_as_a_miss(self):
        import urllib.error
        data = b'busy store file'
        answers = [429, 503, 'ok']
        self.sync.start(2, session_version=3, content_store=self.STORE)

        def busy_then_ok(request, timeout):
            answer = answers.pop(0)
            if answer != 'ok':
                raise urllib.error.HTTPError(request.full_url, answer, 'Busy', {'Retry-After': '1'}, None)
            return self.StoreResponse(data)

        self.sync.store_open = busy_then_ok
        with (patch.object(self.sync, '_connection', side_effect=AssertionError('host contacted')),
              patch.object(self.sync.cancelled, 'wait') as wait):
            self.sync._download(row(ASSET, data), self.root / 'busy.asset')
        self.assertEqual((self.root / 'busy.asset').read_bytes(), data)
        self.assertEqual((self.sync.store_misses, wait.call_count), (0, 2))

    class CutOffResponse(StoreResponse):
        """Sends `keep` bytes, then the connection times out mid-file."""
        def __init__(self, data, keep):
            super().__init__(data)
            self.keep = keep

        def read(self, size=-1):
            if self.tell() >= self.keep:
                raise TimeoutError('The read operation timed out')
            return super().read(min(size, self.keep - self.tell()) if size >= 0 else self.keep - self.tell())

    class PartResponse(StoreResponse):
        def __init__(self, data, start, total):
            super().__init__(data[start:], status=206)
            self.headers = {'Content-Range': f'bytes {start}-{total - 1}/{total}'}

    def test_a_slow_store_is_retried_not_counted_as_a_miss(self):
        # T3FrontEndClient#244: a timed-out request is the store being slow, not down.
        import urllib.error
        data = b'slow store file'
        answers = [TimeoutError('timed out'), urllib.error.URLError(TimeoutError('timed out')), 'ok']
        self.sync.start(2, session_version=3, content_store=self.STORE)

        def slow_then_ok(request, timeout):
            answer = answers.pop(0)
            if answer != 'ok':
                raise answer
            return self.StoreResponse(data)

        self.sync.store_open = slow_then_ok
        with (patch.object(self.sync, '_connection', side_effect=AssertionError('host contacted')),
              patch.object(self.sync.cancelled, 'wait')):
            self.sync._download(row(ASSET, data), self.root / 'slow.asset')
        self.assertEqual((self.root / 'slow.asset').read_bytes(), data)
        self.assertEqual(self.sync.store_misses, 0)
        self.assertEqual(list(self.root.glob('*.part')), [])

    def store_without_copies(self, answer):
        """store_open for plain files only: the compressed copy is missing, so the plain download is tested."""
        import urllib.error

        def store_open(request, timeout):
            if request.full_url.endswith('.gz'):
                raise urllib.error.HTTPError(request.full_url, 404, 'Not Found', {}, None)
            return answer(request)
        return store_open

    def test_a_restart_continues_a_partly_downloaded_file(self):
        """Guard for map-download-resume (#1052): a restart no longer begins the download again."""
        data = bytes(range(256)) * 300
        keep = len(data) // 3
        output = self.root / 'resumed.asset'
        (self.root / ('resumed.asset' + map_sync.PART_SUFFIX)).write_bytes(data[:keep])  # left by the last start
        ranges = []
        self.sync.start(2, session_version=3, content_store=self.STORE)
        self.sync.store_open = self.store_without_copies(
            lambda request: ranges.append(request.get_header('Range')) or self.PartResponse(data, keep, len(data)))
        with patch.object(self.sync, '_connection', side_effect=AssertionError('host contacted')):
            self.sync._download(row(ASSET, data), output)
        self.assertEqual(output.read_bytes(), data)
        self.assertEqual(ranges, [f'bytes={keep}-'])
        self.assertEqual(list(self.root.glob('*.part')), [])

    def test_a_cut_download_keeps_its_bytes_for_the_next_start(self):
        data = bytes(range(256)) * 300
        keep = len(data) // 2
        output = self.root / 'cut.asset'
        self.sync.start(2, session_version=3, content_store=self.STORE)
        self.sync.store_open = self.store_without_copies(
            lambda request: self.CutOffResponse(data, keep) if not request.get_header('Range')
            else (_ for _ in ()).throw(TimeoutError('timed out')))
        with patch.object(self.sync.cancelled, 'wait'):
            self.assertFalse(self.sync._store_download(row(ASSET, data), output, self.sync._check_cancelled))
        part = self.root / ('cut.asset' + map_sync.PART_SUFFIX)
        self.assertEqual(part.read_bytes(), data[:keep])

    def test_a_damaged_part_file_is_discarded(self):
        data = bytes(range(256)) * 300
        keep = len(data) // 3
        output = self.root / 'damaged.asset'
        part = self.root / ('damaged.asset' + map_sync.PART_SUFFIX)
        part.write_bytes(b'x' * keep)  # wrong bytes: the whole file fails its SHA-256 check
        self.sync.start(2, session_version=3, content_store=self.STORE)
        self.sync.store_open = self.store_without_copies(lambda request: self.PartResponse(data, keep, len(data)))
        self.assertFalse(self.sync._store_download(row(ASSET, data), output, self.sync._check_cancelled))
        self.assertFalse(part.exists(), 'a part file that fails its check must not be continued again')
        self.assertFalse(output.exists())

    def test_old_part_files_are_cleaned_up(self):
        past = time.time() - 2 * 24 * 3600
        for folder in (self.sync.session_path('x').parent, map_sync.cache_path(self.sync.workspace, 'x').parent):
            folder.mkdir(parents=True, exist_ok=True)
            old, fresh = folder / ('a' * 64 + '.asset.part'), folder / ('b' * 64 + '.asset.part')
            old.write_bytes(b'old')
            fresh.write_bytes(b'fresh')
            os.utime(old, (past, past))
            self.sync._remove_stale_parts()
            self.assertEqual((old.exists(), fresh.exists()), (False, True), folder.name)

    def test_progress_never_writes_over_the_status_after_the_files_are_placed(self):
        """Guard for map-download-progress: _fetch_pending stops its watcher before it returns."""
        archive_path, rows = self.root / 'Late.zip', []
        with ZipFile(archive_path, 'w') as output:
            for number in range(3):
                data = b'late %d' % number
                output.writestr(MAP_ARCHIVE_ASSETS + sha256_bytes(data) + '.asset', data)
                rows.append({'sha256': sha256_bytes(data), 'bytes': len(data),
                             'path': f'content/Maps/Community/Late/F{number}.uasset'})

        def slow_watch(times, state, lock, total, session, finished, **options):
            finished.wait()
            time.sleep(0.3)  # still in its last turn when the files are placed
            self.sync.status = 'Syncing map files: stale'

        with (ZipFile(archive_path) as archive, patch.object(self.sync, '_watch_progress', slow_watch),
              redirect_stdout(StringIO()), self.sync._map_times('Late', 'join')):
            self.assertTrue(self.sync._cache_archive_cooked_map(archive, rows))
        self.sync.status = 'Map ready'
        time.sleep(0.5)
        self.assertEqual(self.sync.status, 'Map ready')

    def test_progress_shows_amount_speed_and_a_stall(self):
        """Guard for map-download-progress (#1052): the screen and the log say how far a map's files are."""
        import io
        from contextlib import redirect_stdout
        times = map_sync.StepTimes('Crossfire', 'join')
        state, lock = {'done': 1, 'remaining': 50 * 1024 * 1024}, threading.Lock()
        clock = iter([0, 1, 2, 20]).__next__
        ticks = iter([False, False, False, True])

        class Finished:
            def wait(self, seconds):
                if next(ticks) is False:
                    return False
                return True

        self.sync.status = 'Syncing map files (1/3)…'
        statuses = []
        times.arriving(10 * 1024 * 1024)
        log = io.StringIO()
        real_wait = Finished.wait

        def wait(finished, seconds):
            statuses.append(self.sync.status)
            return real_wait(finished, seconds)

        with patch.object(Finished, 'wait', wait), redirect_stdout(log):
            self.sync._watch_progress(times, state, lock, 3, True, Finished(), clock=clock)
        statuses.append(self.sync.status)
        self.assertEqual(statuses[1], 'Syncing map files: 1/3 files, 10 of 50 MB, 10.0 MB/s')
        self.assertTrue(statuses[-1].startswith('No map data for 19 s, still trying (1/3 files, 10 of 50 MB'),
                        statuses[-1])
        self.assertRegex(log.getvalue(), r'(?m)^MAP_PROGRESS\|Crossfire\|files=1/3\|bytes=10485760/52428800\|')
        self.sync.status = map_sync.HOST_DOWNLOAD_WAIT
        ticks = iter([False, True])
        clock = iter([0, 1]).__next__
        with patch.object(Finished, 'wait', wait), redirect_stdout(io.StringIO()):
            self.sync._watch_progress(times, state, lock, 3, True, Finished(), clock=clock)
        self.assertEqual(self.sync.status, map_sync.HOST_DOWNLOAD_WAIT, 'never written over a host wait')

    def test_a_cut_off_store_file_resumes_where_it_stopped(self):
        data = bytes(range(256)) * 300  # several chunks
        keep = len(data) // 3
        ranges = []
        self.sync.start(2, session_version=3, content_store=self.STORE)

        def cut_then_resume(request, timeout):
            if request.full_url.endswith('.gz'):  # no compressed copy: this test is about plain resume
                import urllib.error
                raise urllib.error.HTTPError(request.full_url, 404, 'Not Found', {}, None)
            ranges.append(request.get_header('Range'))
            if len(ranges) == 1:
                return self.CutOffResponse(data, keep)
            start = int(ranges[-1].split('=')[1].rstrip('-'))
            return self.PartResponse(data, start, len(data))

        self.sync.store_open = cut_then_resume
        with (patch.object(self.sync, '_connection', side_effect=AssertionError('host contacted')),
              patch.object(self.sync.cancelled, 'wait')):
            self.sync._download(row(ASSET, data), self.root / 'resumed.asset')
        self.assertEqual((self.root / 'resumed.asset').read_bytes(), data)
        self.assertEqual(ranges[0], None)
        self.assertEqual(ranges[1], f'bytes={keep}-')
        self.assertEqual(self.sync.store_misses, 0)

    def test_an_unreachable_store_falls_back_to_the_host_at_once(self):
        import urllib.error
        data = b'host copy'
        calls = []
        self.sync.start(2, session_version=3, content_store=self.STORE)

        def refused(request, timeout):
            calls.append(1)
            raise urllib.error.URLError(ConnectionRefusedError('refused'))

        self.sync.store_open = refused
        with (patch.object(self.sync, 'lobby', Mock()),
              patch.object(self.sync, '_connection', side_effect=[self.file_connection(200, body=gzip.compress(data))]),
              patch.object(self.sync.cancelled, 'wait') as wait):
            self.sync._download(row(ASSET, data), self.root / 'refused.asset')
        self.assertEqual((self.root / 'refused.asset').read_bytes(), data)
        self.assertEqual((len(calls), wait.call_count, self.sync.store_misses), (1, 0, 1))

    def test_a_store_that_never_answers_becomes_a_miss(self):
        import map_sync
        data = b'host copy after stalls'
        calls = []
        self.sync.start(2, session_version=3, content_store=self.STORE)

        def stalled(request, timeout):
            calls.append(1)
            raise TimeoutError('timed out')

        self.sync.store_open = stalled
        with (patch.object(self.sync, 'lobby', Mock()),
              patch.object(self.sync, '_connection', side_effect=[self.file_connection(200, body=gzip.compress(data))]),
              patch.object(self.sync.cancelled, 'wait')):
            self.sync._download(row(ASSET, data), self.root / 'stalled.asset')
        self.assertEqual((self.root / 'stalled.asset').read_bytes(), data)
        self.assertEqual((len(calls), self.sync.store_misses), (map_sync.STORE_STALL_RETRIES + 1, 1))
        self.assertEqual(list(self.root.glob('*.part')), [])

    def test_three_store_misses_switch_the_store_off(self):
        import urllib.error
        self.sync.start(2, session_version=3, content_store=self.STORE)
        calls = []

        def missing(request, timeout):
            calls.append(request.full_url)
            raise urllib.error.HTTPError(request.full_url, 404, 'Not Found', {}, None)

        self.sync.store_open = missing
        for index in range(5):
            data = f'host file {index}'.encode()
            with (patch.object(self.sync, 'lobby', Mock()),
                  patch.object(self.sync, '_connection', side_effect=[self.file_connection(200, body=gzip.compress(data))])):
                self.sync._download(row(ASSET, data), self.root / f'host{index}.asset')
        self.assertEqual(len(calls), 3)
        self.assertIsNone(self.sync.store)
        self.sync.start(2, session_version=3, content_store=self.STORE)  # a new connection tries the store again
        self.assertIsNotNone(self.sync.store)

    def test_files_the_store_lacks_come_from_the_host_without_turning_the_store_off(self):
        # Discord, Dec 10: a few textures missing from the store sent the rest of a 1.6 GB map to the host.
        import urllib.error
        self.sync.start(2, session_version=3, content_store=self.STORE)
        stored = b'from the store'
        calls = []

        def store(request, timeout):
            calls.append(request.full_url)
            if request.full_url.endswith(row(ASSET, stored)['sha256']):
                return self.StoreResponse(stored)
            raise urllib.error.HTTPError(request.full_url, 404, 'Not Found', {}, None)

        self.sync.store_open = store
        self.sync._download(row(ASSET, stored), self.root / 'stored.asset')
        for index in range(5):
            data = f'only on the host {index}'.encode()
            with (patch.object(self.sync, 'lobby', Mock()),
                  patch.object(self.sync, '_connection', side_effect=[self.file_connection(200, body=gzip.compress(data))])):
                self.sync._download(row(ASSET, data), self.root / f'host{index}.asset')
            self.assertEqual((self.root / f'host{index}.asset').read_bytes(), data)
        self.assertEqual(len(calls), 6)
        self.assertIsNotNone(self.sync.store)
        self.assertEqual(self.sync.store_misses, 0)

    def test_a_host_download_that_times_out_is_retried(self):
        data = b'host file after a slow connect'
        connections = [TimeoutError('timed out'), ConnectionResetError('reset'),
                       self.file_connection(200, body=gzip.compress(data))]
        output = self.root / 'retried.asset'
        with (patch.object(self.sync, 'lobby', Mock()), patch.object(self.sync, '_connection', side_effect=connections),
              patch.object(self.sync.cancelled, 'wait') as wait):
            self.sync._download(row(ASSET, data), output)
        self.assertEqual(output.read_bytes(), data)
        self.assertEqual(wait.call_count, 2)

    def test_a_host_that_never_answers_says_so(self):
        with (patch.object(self.sync, 'lobby', Mock()),
              patch.object(self.sync, '_connection', side_effect=TimeoutError('timed out')) as connect,
              patch.object(self.sync.cancelled, 'wait'),
              patch('builtins.print') as log,
              self.assertRaisesRegex(map_sync.CommunityError, 'did not answer a map download.*Phoenix Rising Starter')
              as raised):
            self.sync._download(row(ASSET, b'never arrives'), self.root / 'never.asset')
        message = str(raised.exception)
        self.assertNotIn('python', message.lower())
        self.assertNotIn('private', message.lower())
        self.assertIn('MAP_HOST_UNREACHABLE|program=', log.call_args.args[0])
        self.assertEqual(connect.call_count, map_sync.HOST_STALL_RETRIES + 1)
        self.assertEqual(list(self.root.glob('*.tmp')), [])

    def test_no_or_invalid_store_keeps_host_downloads(self):
        for advertised in (None, {'url': 'http://store.example'}, {'url': 'https://store.example/path'}):
            with self.subTest(advertised=advertised):
                self.sync.start(2, session_version=3, content_store=advertised)
                self.assertIsNone(self.sync.store)
        self.sync.start(None, content_store=self.STORE)  # no map sync, no store
        self.assertIsNone(self.sync.store)

    def test_cancelling_a_store_download_does_not_fall_back(self):
        from community_transport import CommunityError
        self.sync.start(2, session_version=3, content_store=self.STORE)
        self.sync.store_open = lambda request, timeout: self.StoreResponse(b'data')

        def cancelled():
            raise CommunityError('Map download cancelled.')

        with (patch.object(self.sync, '_connection', side_effect=AssertionError('host contacted')),
              self.assertRaisesRegex(CommunityError, 'cancelled')):
            self.sync._download(row(ASSET, b'data'), self.root / 'cancel.asset', check=cancelled)

    # T3BackEndServer#279: large files come as a compressed copy (files/<sha>.gz) when the store has one.
    BIG = b'terrain tile ' * 8000

    def test_a_compressed_copy_is_used_for_a_large_file(self):
        entry, output, urls = row(ASSET, self.BIG), self.root / 'big.asset', []
        self.sync.start(2, session_version=3, content_store=self.STORE)
        packed = gzip.compress(self.BIG)
        self.sync.store_open = lambda request, timeout: urls.append(request.full_url) or self.StoreResponse(packed)
        with patch.object(self.sync, '_connection', side_effect=AssertionError('host contacted')):
            self.sync._download(entry, output)
        self.assertEqual(output.read_bytes(), self.BIG)
        self.assertEqual(urls, [f'https://store.example/_smoke/files/{entry["sha256"]}.gz'])
        self.assertEqual(self.sync.compressed, [1, 0])
        self.assertEqual(list(self.root.glob('*.part')), [])

    def test_compressed_restart_continues_the_download_and_verifies_the_whole_file(self):
        data = self.BIG
        packed = gzip.compress(data)
        keep = len(packed) // 2
        output = self.root / 'restart.asset'
        part = self.root / 'restart.asset.gz.part'
        requests = []

        def interrupt(request, timeout):
            requests.append((request.full_url.endswith('.gz'), request.get_header('Range')))
            if len(requests) == 1:
                return self.CutOffResponse(packed, keep)
            raise TimeoutError('connection lost')

        self.sync.start(2, session_version=3, content_store=self.STORE)
        self.sync.store_open = interrupt
        with (patch.object(self.sync.cancelled, 'wait'), patch.object(map_sync, 'STORE_STALL_RETRIES', 0),
              patch.object(self.sync, '_connection', side_effect=TimeoutError('host unavailable')),
              patch.object(map_sync, 'HOST_STALL_RETRIES', 0), self.assertRaisesRegex(map_sync.CommunityError, 'join again')):
            self.sync._download(row(ASSET, data), output)
        self.assertEqual(part.read_bytes(), packed[:keep])
        self.assertFalse(output.exists())

        def resume(request, timeout):
            requests.append((request.full_url.endswith('.gz'), request.get_header('Range')))
            return self.PartResponse(packed, keep, len(packed))

        fresh = MapSync(None, self.root, self.root)
        fresh.start(2, session_version=3, content_store=self.STORE)
        fresh.store_open = resume
        fresh.compressed[1] = map_sync.COMPRESSED_GIVE_UP  # earlier files lacked a copy
        with (patch.object(fresh, '_connection', side_effect=AssertionError('host contacted')),
              fresh._map_times('Outpost', 'join')):
            fresh._fetch_pending([(row(ASSET, data), output)], None, fresh._check_cancelled,
                                 session=False, optional_paths=(), folder=self.root)
            self.assertEqual(fresh._times().arrived, len(data))
            self.assertEqual(fresh._times().transferred, len(packed) - keep)
        self.assertEqual(requests[0], (True, None))
        self.assertEqual(requests[-1], (True, f'bytes={keep}-'))
        self.assertEqual(output.read_bytes(), data)
        self.assertFalse(part.exists())

    def test_cancelled_compressed_prefix_survives_until_cache_cleanup(self):
        data = self.BIG
        packed = gzip.compress(data)
        keep = len(packed) // 2
        self.sync.start(2, session_version=3, content_store=self.STORE)
        for session in (False, True):
            output = map_sync.cache_path(self.root, sha256_bytes(data) + '.asset', session=session)
            output.parent.mkdir(parents=True, exist_ok=True)
            part = output.with_name(output.name + '.gz.part')

            class Cancelled(self.StoreResponse):
                def read(self, size=-1):
                    if self.tell():
                        raise map_sync.CommunityError('cancelled')
                    return super().read(keep)

            self.sync.store_open = lambda request, timeout: Cancelled(packed)
            with self.assertRaisesRegex(map_sync.CommunityError, 'cancelled'):
                self.sync._download(row(ASSET, data), output)
            self.sync._remove_stale_parts()
            self.assertEqual(part.read_bytes(), packed[:keep])
            past = time.time() - 2 * 24 * 3600
            os.utime(part, (past, past))
            self.sync._remove_stale_parts()
            self.assertFalse(part.exists())

    def test_partial_http_reads_update_progress_before_the_next_chunk(self):
        for compressed in (True, False):
            with self.subTest(compressed=compressed):
                data = self.BIG if compressed else b'x' * 2048
                payload = gzip.compress(data) if compressed else data
                sync = self.sync
                sync.start(2, session_version=3, content_store=self.STORE)
                observed = []

                class SlowStream(BytesIO):
                    def read1(self, size=-1):
                        observed.append(sync._times().transferred)
                        return self.read(min(64, size))

                wire = f'HTTP/1.1 200 OK\r\nContent-Length: {len(payload)}\r\n\r\n'.encode() + payload
                response = HTTPResponse(Mock(makefile=Mock(return_value=SlowStream(wire))))
                response.begin()
                sync.store_open = lambda request, timeout: response
                output = self.root / f'slow-{compressed}.asset'
                with sync._map_times('Outpost', 'join'):
                    sync._download(row(ASSET, data), output)
                    self.assertEqual(observed[:2], [0, 64])
                    self.assertEqual(sync._times().transferred, len(payload))
                self.assertEqual(output.read_bytes(), data)

    def test_compressed_progress_counts_wire_bytes_before_unpacking(self):
        import random
        data = random.Random(1052).randbytes(2**20) + bytes(2**20)
        packed = gzip.compress(data)
        sync = self.sync
        sync.start(2, session_version=3, content_store=self.STORE)
        snapshots = []

        class Active(self.StoreResponse):
            def read(self, size=-1):
                if self.tell() == 4 * map_sync.CHUNK:
                    # The watcher sees real transfer progress even though unpacking hasn't begun.
                    sync.status = 'Syncing map files'
                    done = Mock()
                    done.wait.side_effect = [False, True]
                    sync._watch_progress(sync._times(), {'remaining': len(data), 'done': 0},
                                         threading.Lock(), 1, True, done, clock=iter([0, 18]).__next__)
                    snapshots.append((sync._times().arrived, sync.status))
                return super().read(size)

        sync.store_open = lambda request, timeout: Active(packed)
        output = self.root / 'progress.asset'
        with sync._map_times('Outpost', 'join'):
            sync._download(row(ASSET, data), output)
            self.assertEqual(sync._times().arrived, len(data))
            self.assertEqual(sync._times().transferred, len(packed))
        self.assertEqual(snapshots[0][0], 4 * map_sync.CHUNK)
        self.assertEqual(snapshots[0][1], 'Syncing map files: 0/1 files, 512 of 2,048 KB, 28.4 KB/s')
        self.assertEqual(output.read_bytes(), data)

    def test_compressed_ranges_restart_or_fall_back_without_double_counting(self):
        data = self.BIG
        packed = gzip.compress(data)
        keep = len(packed) // 2
        for case in ('ignored', 'wrong range', 'oversize', 'bad prefix', 'wrong file', 'plain part'):
            with self.subTest(case=case):
                self.sync.start(2, session_version=3, content_store=self.STORE)
                output = self.root / (case + '.asset')
                part = self.root / (output.name + '.gz.part')
                part.write_bytes(b'x' * keep if case == 'bad prefix' else packed[:keep])
                if case == 'plain part':
                    (self.root / (output.name + '.part')).write_bytes(data[:keep])
                requests = []

                def answer(request, timeout):
                    compressed = request.full_url.endswith('.gz')
                    requests.append((compressed, request.get_header('Range')))
                    if not compressed:
                        return self.PartResponse(data, keep, len(data)) if case == 'plain part' else self.StoreResponse(data)
                    if case == 'ignored':
                        return self.StoreResponse(packed)
                    if case == 'wrong file':
                        return self.StoreResponse(gzip.compress(b'x' * len(data)))
                    result = self.PartResponse(packed, keep, len(packed))
                    if case == 'wrong range':
                        result.headers['Content-Range'] = f'bytes 0-{len(packed)-1}/{len(packed)}'
                    elif case == 'oversize':
                        limit = map_sync.store_transfer.max_compressed(len(data))
                        result.headers['Content-Range'] = f'bytes {keep}-{limit}/{limit+1}'
                    return result

                self.sync.store_open = answer
                with self.sync._map_times('Outpost', 'join'):
                    self.sync._download(row(ASSET, data), output)
                    self.assertEqual(self.sync._times().arrived, len(data))
                expected = [(True, f'bytes={keep}-')]
                if case == 'plain part':
                    expected = [(False, f'bytes={keep}-')]
                elif case != 'ignored':
                    expected.append((False, None))
                self.assertEqual(requests, expected)
                self.assertEqual(output.read_bytes(), data)
                self.assertFalse(part.exists())

    def test_a_missing_or_bad_copy_falls_back_to_the_plain_store_file(self):
        import urllib.error
        entry = row(ASSET, self.BIG)
        self.sync.start(2, session_version=3, content_store=self.STORE)
        for number, copy in enumerate((None, b'not gzip', gzip.compress(b'other bytes'), gzip.compress(self.BIG + b'x'))):
            with self.subTest(copy=copy and copy[:10]):
                urls, output = [], self.root / f'fallback{number}.asset'

                def answer(request, timeout):
                    urls.append(request.full_url)
                    if request.full_url.endswith('.gz'):
                        if copy is None:
                            raise urllib.error.HTTPError(request.full_url, 404, 'Not Found', {}, None)
                        return self.StoreResponse(copy)
                    return self.StoreResponse(self.BIG)

                self.sync.store_open = answer
                with patch.object(self.sync, '_connection', side_effect=AssertionError('host contacted')):
                    self.sync._download(entry, output)
                self.assertEqual(output.read_bytes(), self.BIG)
                self.assertEqual([url.endswith('.gz') for url in urls], [True, False])
        self.assertEqual(self.sync.store_misses, 0)  # copy misses never switch the store off
        self.assertEqual(list(self.root.glob('*.part')), [])

    def test_repeated_copy_misses_stop_the_requests_until_reconnecting(self):
        import urllib.error
        self.sync.start(2, session_version=3, content_store=self.STORE)
        urls = []

        def plain_only(request, timeout):
            urls.append(request.full_url)
            if request.full_url.endswith('.gz'):
                raise urllib.error.HTTPError(request.full_url, 404, 'Not Found', {}, None)
            return self.StoreResponse(self.BIG)

        self.sync.store_open = plain_only
        for index in range(map_sync.COMPRESSED_GIVE_UP + 3):
            self.sync._download(row(ASSET, self.BIG), self.root / f'old{index}.asset')
        self.assertEqual(sum(url.endswith('.gz') for url in urls), map_sync.COMPRESSED_GIVE_UP)
        self.sync.start(2, session_version=3, content_store=self.STORE)
        self.assertTrue(self.sync._wants_compressed(row(ASSET, self.BIG)))

    def test_small_files_and_starters_without_the_module_ask_only_for_plain_files(self):
        self.assertFalse(self.sync._wants_compressed(row(ASSET, b'small')))
        with patch.object(map_sync, 'store_transfer', None):
            self.assertFalse(self.sync._wants_compressed(row(ASSET, self.BIG)))

    def test_first_download_retries_at_the_end_of_the_hosts_request_window(self):
        payload = b'first map download'
        output = self.root / 'fetched.asset'
        elapsed = 0
        requested_at = []

        def get_file():
            requested_at.append(elapsed)
            if elapsed < 60:
                return self.file_connection(503, retry_after=2)
            return self.file_connection(200, body=gzip.compress(payload))

        def wait(seconds):
            nonlocal elapsed
            elapsed += seconds

        with (patch.object(self.sync, 'lobby', Mock()),
              patch.object(self.sync, '_connection', side_effect=get_file),
              patch.object(self.sync.cancelled, 'wait', side_effect=wait)):
            self.sync._download(row(ASSET, payload), output)
        self.assertEqual(requested_at, list(range(0, 61, 2)))
        self.assertEqual(output.read_bytes(), payload)

    def test_a_changed_host_file_stops_immediately_on_old_and_new_hosts(self):
        errors = (
            {'error': 'File was replaced.', 'code': 'map_file_changed'},
            {'error': 'Map file changed. Ask the server operator to restart map distribution.'},
        )
        for error in errors:
            with self.subTest(error=error):
                output = self.root / 'changed.asset'
                response = self.file_connection(503, body=encode(error), retry_after=2,
                                                content_type='application/json; charset=utf-8')
                with (patch.object(self.sync, 'lobby', Mock()),
                      patch.object(self.sync, '_connection', return_value=response) as connect,
                      patch.object(map_sync, 'HOST_BUSY_RETRIES', 0),
                      patch.object(self.sync.cancelled, 'wait') as wait,
                      self.assertRaisesRegex(Exception, 'Map file changed')):
                    self.sync._download(row(ASSET, b'x'), output)
                connect.assert_called_once()
                wait.assert_not_called()
                self.assertFalse(output.exists())

    def test_busy_wait_budget_renews_only_after_another_file_completes(self):
        payload = b'file'
        target = self.root / 'unblocked.asset'
        self.sync.progress = (0, 3)
        responses = [self.file_connection(503, retry_after=1) for _ in range(3)]
        responses.append(self.file_connection(200, body=gzip.compress(payload)))
        waits = []

        def wait(seconds):
            waits.append((seconds, self.sync.status))
            if len(waits) == 1:
                self.sync.progress = (1, 3)

        with (patch.object(map_sync, 'HOST_BUSY_RETRIES', 2),
              patch.object(self.sync, 'lobby', Mock()),
              patch.object(self.sync, '_connection', side_effect=responses),
              patch.object(self.sync.cancelled, 'wait', side_effect=wait)):
            self.sync._download(row(ASSET, payload), target)
        self.assertEqual([seconds for seconds, _ in waits], [1, 1, 1])
        self.assertTrue(all('Waiting for a map download slot' in status for _, status in waits))
        self.assertEqual(target.read_bytes(), payload)

    def test_missing_file_still_fails_without_retrying(self):
        with (patch.object(self.sync, 'lobby', Mock()),
              patch.object(self.sync, '_connection', side_effect=[self.file_connection(404)]),
              patch.object(self.sync.cancelled, 'wait') as wait,
              self.assertRaisesRegex(Exception, 'requested map file is unavailable')):
            self.sync._download(row(ASSET, b'x'), self.root / 'missing.asset')
        wait.assert_not_called()

    def test_download_gives_up_after_thirty_retries(self):
        with (patch.object(self.sync, 'lobby', Mock()),
              patch.object(self.sync, '_connection',
                           side_effect=lambda: self.file_connection(429, retry_after=1)) as connect,
              patch.object(self.sync.cancelled, 'wait') as wait,
              self.assertRaisesRegex(Exception, 'download server is busy')):
            self.sync._download(row(ASSET, b'x'), self.root / 'busy.asset')
        self.assertEqual(wait.call_count, 30)
        self.assertEqual(connect.call_count, 31)

    def test_a_map_downloads_only_the_shared_files_the_host_lists_for_it(self):
        # A host that knows each map's own shared files (_map_shared, from its pack lists) narrows each session; the
        # client counts the map from the files it receives and must match the host's contentHash (backend PR).
        names = ('Outpost', 'Ridgeline')
        prefix = 'content/Community/SharedFixture/'
        common = prefix + 'Shared.uasset'
        mine = {name: prefix + f'Only{name}.uasset' for name in names}
        data = {common: b'shared', **{path: path.encode() for path in mine.values()}}
        files = {}
        for name in names:
            level = f'content/Maps/Community/{name}/Arena_{name}_P'
            files[name] = [row(path, path.encode()) for path in
                           (level + '.umap', level + '.uexp', f'content/Community/{name}/Prop.uasset')]
            data.update({item['path']:item['path'].encode() for item in files[name]})
        shared = {name: [row(path, data[path]) for path in (common, mine[name])] for name in names}
        host = dict(self.bundled, community_maps=list(names), map_runtime=dict.fromkeys(names, []),
                    shared_content={prefix: list(names)},
                    _map_shared={name: [common, mine[name]] for name in names},
                    files=[self.bundled['files'][0], *[row(path, raw) for path, raw in data.items()
                                                       if path.startswith(prefix)],
                           *files[names[0]], *files[names[1]]])
        catalog = map_catalog(host)
        self.assertNotEqual(catalog, map_catalog({key: value for key, value in host.items() if key != '_map_shared'}))
        core = {'format':3, 'baseGameHash':self.bundled['files'][0]['sha256']}
        core_hash = sha256_bytes(encode(core))
        docs, meta = {SESSION_CORE:core}, []
        for name in names:
            shared_doc = {'format':3, 'files':shared[name], 'prefixes':[prefix]}
            shared_hash = sha256_bytes(encode(shared_doc))
            docs[SESSION_SHARED + shared_hash] = shared_doc
            document = {'format':3, 'id':name, 'contentHash':catalog[name], 'coreHash':core_hash,
                        'sharedHash':shared_hash, 'definition':None, 'files':files[name], 'objectives':[], 'runtime':[]}
            docs[SESSION_MAP + name] = document
            meta.append({'id':name, 'label':name, 'gameTag':'Community', 'hasObjectives':False,
                         'bytes':sum(item['bytes'] for item in files[name]+shared[name]), 'fileCount':5,
                         'contentHash':catalog[name], 'manifestHash':sha256_bytes(encode(document))})
        docs[SESSION_INDEX] = {'format':3, 'maps':meta, 'coreHash':core_hash}
        transfers = []

        def download(item, destination, **_):
            transfers.append(item['path'])
            self.sync._write_asset(BytesIO(data[item['path']]), destination, item['sha256'], item['bytes'])

        with (patch.object(self.sync, '_document', side_effect=lambda path, fingerprint=None: docs[path]),
              patch.object(self.sync, '_download', side_effect=download)):
            self.sync.start(2, session_version=3)
            first = meta[0]
            version = self.sync.revision_for(first['id'], first['contentHash'], first['manifestHash'])
            self.assertEqual(set(transfers), {item['path'] for item in files[first['id']] + shared[first['id']]})
            self.assertNotIn(mine[names[1]], transfers)
            _, current, _, _ = load_overlay(self.root, version, self.bundled)
            self.assertEqual(current, {first['id']: first['contentHash']})

    def test_per_map_sync_has_no_startup_request_and_reuses_only_shared_files(self):
        names = ('Outpost', 'Ridgeline')
        prefix = 'content/Community/SharedFixture/'
        data = {prefix + 'Shared.uasset': b'shared'}
        files = {}
        for name in names:
            level = f'content/Maps/Community/{name}/Arena_{name}_P'
            files[name] = [row(path, path.encode()) for path in
                           (level + '.umap', level + '.uexp', f'content/Community/{name}/Prop.uasset')]
            data.update({item['path']:item['path'].encode() for item in files[name]})
        shared = [row(path, raw) for path, raw in data.items() if path.startswith(prefix)]
        catalog = map_catalog(dict(self.bundled, community_maps=list(names),
                                   map_runtime=dict.fromkeys(names, []), shared_content={prefix: list(names)},
                                   files=[self.bundled['files'][0], *shared, *files[names[0]], *files[names[1]]]))
        core = {'format':3, 'baseGameHash':self.bundled['files'][0]['sha256']}
        shared_doc = {'format':3, 'files':shared, 'prefixes':[prefix]}
        core_hash, shared_hash = sha256_bytes(encode(core)), sha256_bytes(encode(shared_doc))
        docs = {SESSION_CORE:core, SESSION_SHARED+shared_hash:shared_doc}
        meta = []
        for name in names:
            document = {'format':3, 'id':name, 'contentHash':catalog[name], 'coreHash':core_hash,
                        'sharedHash':shared_hash, 'definition':None, 'files':files[name], 'objectives':[], 'runtime':[]}
            docs[SESSION_MAP + name] = document
            meta.append({'id':name, 'label':name, 'gameTag':'Community', 'hasObjectives':False,
                         'bytes':sum(item['bytes'] for item in files[name]+shared), 'fileCount':4,
                         'contentHash':catalog[name], 'manifestHash':sha256_bytes(encode(document))})
        docs[SESSION_INDEX] = {'format':3, 'maps':meta, 'coreHash':core_hash}
        requests, transfers = [], []

        def document(path, fingerprint=None):
            requests.append(path)
            response = docs[path]
            if fingerprint is not None:
                self.assertEqual(sha256_bytes(encode(response)), fingerprint)
            return response

        def download(item, destination, **_):
            transfers.append(item['path'])
            self.sync._write_asset(BytesIO(data[item['path']]), destination, item['sha256'], item['bytes'])

        with (patch.object(self.sync, '_document', side_effect=document),
              patch.object(self.sync, '_download', side_effect=download)):
            self.sync.start(2, session_version=3)
            self.assertEqual(requests, [])
            index = self.sync.map_index()
            self.assertTrue(all(item['state'] == 'Not downloaded' for item in self.sync.local_maps(index)))
            first = meta[0]
            version = self.sync.revision_for(first['id'], first['contentHash'], first['manifestHash'])
            self.assertEqual(requests, [SESSION_INDEX, SESSION_MAP+first['id'], SESSION_CORE, SESSION_SHARED+shared_hash])
            self.assertEqual(set(transfers), {item['path'] for item in files[first['id']]+shared})
            entries, current, _, _ = load_overlay(self.root, version, self.bundled)
            self.assertEqual(current, {first['id']: first['contentHash']})
            self.assertEqual(len(entries), 4)
            requests.clear()
            transfers.clear()
            self.assertEqual(self.sync.revision_for(first['id'], first['contentHash'], first['manifestHash']), version)
            self.assertEqual((requests, transfers), ([], []))
            second = meta[1]
            self.sync.revision_for(second['id'], second['contentHash'], second['manifestHash'])
            self.assertEqual(set(transfers), {item['path'] for item in files[second['id']]})
            emitted = []
            checked = self.sync.local_maps(index, on_row=emitted.append)
            self.assertEqual(emitted, checked)
            self.assertTrue(all(item['state'] == 'Downloaded' for item in checked))
            # Another server's version of the same map is not an update of this one (both versions are live).
            changed = dict(first, manifestHash='b'*64)
            self.assertEqual([(item['state'], item['removable']) for item in self.sync.local_maps([changed])],
                             [('Not downloaded', True)])
            self.sync.remove_map(first['id'])
            state = {item['id']:item['state'] for item in self.sync.local_maps(index)}
            self.assertEqual(state, {first['id']:'Not downloaded', second['id']:'Downloaded'})
            for item in files[first['id']]:
                self.assertFalse(self.sync.session_path(item['sha256'] + '.asset').exists())
            self.assertTrue(self.sync.session_path(shared[0]['sha256'] + '.asset').is_file())

    def cache_store_revision(self, name, payload, manifest_key, *, from_store=True):
        # The session transport is mocked, but the download, ledger, receipt,
        # and installed assets all go through the real Starter paths.
        files = [row(f'content/Community/{name}/{key}.uasset', raw) for key, raw in payload.items()]
        bundled = self.bundled['files']
        catalog = map_catalog(dict(self.bundled, community_maps=[name], map_runtime={name: []},
                                   files=[bundled[0], *bundled[1:3], *files]))
        remote = {'format': 3, 'maps': catalog, 'community_maps': [name], 'shared_content': {},
                  'map_definitions': {}, 'files': [*bundled[1:3], *files], 'runtime': [], 'objectives': []}
        by_sha = {item['sha256']: raw for item, raw in zip(files, payload.values())}
        self.sync.start(2, session_version=3, content_store=self.STORE if from_store else None)
        self.sync.store_open = lambda req, timeout: self.StoreResponse(by_sha[req.full_url.rsplit('/', 1)[1]])
        host_payloads = iter(payload.values())
        # Create only responses that are actually consumed by host fallback.
        def host_response():
            return self.file_connection(200, body=gzip.compress(next(host_payloads)))

        with (patch.object(self.sync, '_session_document', return_value=remote),
              patch.object(self.sync, 'lobby', Mock()),
              patch.object(self.sync, '_connection', side_effect=host_response)):
            revision = self.sync.sync_map(name, catalog[name], manifest_key)
        paths = {key: self.sync.session_path(item['sha256'] + '.asset') for key, item in zip(payload, files)}
        return revision, paths

    def test_the_maps_list_never_resolves_each_cache_file(self):
        """Guard for map-list-no-rehash (T3FrontEndClient#1118): no path resolve per cache file, no second read."""
        import verified_file_cache

        name = 'Outpost'
        _, paths = self.cache_store_revision(name, {'one': b'first file', 'two': b'second file'}, 'a'*64)
        index = [dict(id=name, manifestHash='a'*64, contentHash='c'*64, hasObjectives=False)]
        cache = verified_file_cache._PROCESS_CACHE
        later = time.time_ns() + 60 * 10**9  # past the racy window of files written just now (#1348)
        package, real_matches = self.sync.package, self.sync._matches

        def matches(path, *args):  # the fixture's bundled level files are not on disk; cache files go the real way
            return True if package in path.parents else real_matches(path, *args)

        with patch.object(cache, 'wall', return_value=later), patch.object(self.sync, '_matches', matches):
            self.assertEqual(self.sync.local_maps(index)[0]['state'], 'Downloaded')
            asked, real_open, real_resolve = [], Path.open, Path.resolve

            def watch(real, kind):
                def call(path, *args, **kwargs):
                    if path.name.endswith('.asset'):
                        asked.append((kind, path.name))
                    return real(path, *args, **kwargs)
                return call

            with patch.object(Path, 'open', watch(real_open, 'open')), \
                    patch.object(Path, 'resolve', watch(real_resolve, 'resolve')):
                self.assertEqual(self.sync.local_maps(index)[0]['state'], 'Downloaded')
            self.assertEqual(asked, [], 'unchanged cache files are neither resolved nor read again')
            paths['two'].write_bytes(b'second fil!')  # same size, other bytes
            os.utime(paths['two'], ns=(later, later))
            self.assertEqual(self.sync.local_maps(index)[0]['state'], 'Not downloaded')

    def test_cleanup_keeps_another_servers_version_until_the_cache_is_full(self):
        name = 'Outpost'
        old, old_files = self.cache_store_revision(name, {'old': b'old revision', 'shared': b'common'}, 'a'*64)
        _, current_files = self.cache_store_revision(name, {'current': b'new revision', 'shared': b'common'}, 'b'*64)
        local = self.sync.session_path(hashlib.sha256(b'local author file').hexdigest() + '.asset')
        local.write_bytes(b'local author file')
        # The connected server listing only the other version retires nothing: both versions are live.
        for listed in ('a'*64, 'b'*64):
            with patch.object(self.sync, 'map_index', return_value=[dict(id=name, manifestHash=listed)]):
                self.sync.cleanup_cached_maps()
            self.assertTrue(old_files['old'].is_file())
        with patch('map_sync.MAP_CACHE_LIMIT', 0):
            self.sync.cleanup_cached_maps()
        self.assertFalse(old_files['old'].exists())
        self.assertEqual(current_files['shared'].read_bytes(), b'common')
        self.assertEqual(current_files['current'].read_bytes(), b'new revision')
        self.assertEqual(local.read_bytes(), b'local author file')
        self.assertTrue(self.sync.session_path(old + '.json').exists())
        restored, restored_files = self.cache_store_revision(name, {'old': b'old revision', 'shared': b'common'}, 'a'*64)
        self.assertEqual(restored, old)
        self.assertEqual(restored_files['old'].read_bytes(), b'old revision')

    def test_a_test_and_a_stable_version_of_one_map_stay_cached_side_by_side(self):
        # One PC plays a map from a stable server and from a test server (Broadsidenef, Dec 9), in either order:
        # each version keeps its own receipt and files, neither is retired, and switching back downloads nothing.
        name = 'Outpost'
        stable, stable_files = self.cache_store_revision(name, {'map': b'stable map', 'lightmap': b'old cook'}, 'a'*64)
        test, test_files = self.cache_store_revision(name, {'map': b'test map', 'lightmap': b'new cook'}, 'b'*64)
        self.sync.cleanup_cached_maps()
        for revision, files, listed in ((stable, stable_files, 'a'*64), (test, test_files, 'b'*64)):
            self.assertEqual(self.sync._receipt(name, listed)['revision'], revision)
            self.assertTrue(all(path.is_file() for path in files.values()))
        self.sync.store_open = Mock(side_effect=AssertionError('downloaded again'))
        for payload, listed, revision in (({'map': b'stable map', 'lightmap': b'old cook'}, 'a'*64, stable),
                                          ({'map': b'test map', 'lightmap': b'new cook'}, 'b'*64, test)):
            files = [row(f'content/Community/{name}/{key}.uasset', raw) for key, raw in payload.items()]
            bundled = self.bundled['files']
            catalog = map_catalog(dict(self.bundled, community_maps=[name], map_runtime={name: []},
                                       files=[bundled[0], *bundled[1:3], *files]))
            remote = {'format': 3, 'maps': catalog, 'community_maps': [name], 'shared_content': {},
                      'map_definitions': {}, 'files': [*bundled[1:3], *files], 'runtime': [], 'objectives': []}
            with (patch.object(self.sync, '_session_document', return_value=remote) as fetched,
                  patch.object(self.sync, 'lobby', Mock()),
                  patch.object(self.sync, '_connection', side_effect=AssertionError('downloaded again'))):
                self.assertEqual(self.sync.sync_map(name, catalog[name], listed), revision)
            fetched.assert_not_called()  # The cached revision of this version is reused as is.
        cached = self.sync._matches  # The fixture's bundled level files are not on disk; check only the cache.
        with patch.object(self.sync, '_matches', side_effect=lambda path, *args: (
                self.sync.package in path.parents or cached(path, *args))):
            states = [item['state'] for item in self.sync.local_maps(
                [dict(id=name, manifestHash=listed, contentHash='c'*64, hasObjectives=False)
                 for listed in ('a'*64, 'b'*64)])]
        self.assertEqual(states, ['Downloaded', 'Downloaded'])
        self.sync.remove_map(name)
        self.assertEqual(list(self.root.glob(f'session-map-downloads/map-{name}*.json')), [])

    def test_pressure_eviction_preserves_recent_match_local_and_replaced_files(self):
        _, oldest = self.cache_store_revision('Outpost', {'old': b'old download', 'replaced': b'original'}, 'a'*64)
        _, local = self.cache_store_revision('Outpost', {'local': b'local test map'}, 'b'*64, from_store=False)
        _, latest = self.cache_store_revision('Outpost', {'current': b'most recent'}, 'c'*64)
        replacement = oldest['replaced'].with_suffix('.new')
        replacement.write_bytes(b'author file placed here')
        replacement.replace(oldest['replaced'])
        abandoned_data = b'interrupted store download'
        abandoned_row = row(ASSET, abandoned_data)
        abandoned = self.sync.session_path(abandoned_row['sha256'] + '.asset')
        self.sync.store_open = lambda req, timeout: self.StoreResponse(abandoned_data)
        self.sync._download(abandoned_row, abandoned)
        with (patch.object(self.sync, 'map_index', return_value=[]),
              patch('map_sync.MAP_CACHE_LIMIT', 0),
              patch('map_sync.time.time_ns', return_value=time.time_ns() + INCOMPLETE_DOWNLOAD_GRACE_NS + 5 * 10**9)):
            self.sync.cleanup_cached_maps()
        self.assertFalse(abandoned.exists())
        self.assertFalse(oldest['old'].exists())
        self.assertEqual(oldest['replaced'].read_bytes(), b'author file placed here')
        self.assertEqual(local['local'].read_bytes(), b'local test map')
        self.assertEqual(latest['current'].read_bytes(), b'most recent')

    def test_pressure_keeps_last_used_revision_when_manifest_times_tie(self):
        name = 'Outpost'
        now = time.time_ns()
        with patch('map_sync.time.time_ns', return_value=now - 2 * 10**9):
            previous, old_files = self.cache_store_revision(name, {'old': b'old map data'}, 'a'*64)
        with patch('map_sync.time.time_ns', return_value=now - 10**9):
            recent, new_files = self.cache_store_revision(name, {'new': b'new map data'}, 'b'*64)
        coarse_stamp = now + 2 * 10**9
        for revision in (previous, recent):
            manifest = self.sync.session_path(revision + '.json')
            os.utime(manifest, ns=(coarse_stamp, coarse_stamp))

        with patch.object(self.sync, 'map_index', return_value=[]), patch('map_sync.MAP_CACHE_LIMIT', 0):
            self.sync.cleanup_cached_maps()

        self.assertFalse(old_files['old'].exists())
        self.assertEqual(new_files['new'].read_bytes(), b'new map data')

    def test_cleanup_waits_for_native_slot_and_keeps_files_with_unknown_manifest(self):
        name = 'Outpost'
        _, old_files = self.cache_store_revision(name, {'old': b'unused once safe', 'shared': b'local dependency'}, 'a'*64)
        self.cache_store_revision(name, {'updated': b'updated map'}, 'b'*64)
        # An unowned revision references one of the old assets.
        reference = row(ASSET, b'local dependency')
        doc = encode({'format': 3, 'maps': {'DraftT2001': 'c'*64}, 'files': [reference], 'objectives': []})
        self.sync.session_path(sha256_bytes(doc) + '.json').write_bytes(doc)
        slot = self.root / ('game-install-' + 'd'*24)
        slot.mkdir()
        with (patch.object(self.sync, 'map_index', return_value=[dict(id=name, manifestHash='b'*64)]),
              patch('map_sync.MAP_CACHE_LIMIT', 0)):
            handle = _try_lock(slot / 'game.lock')
            self.assertIsNotNone(handle)
            with handle:
                self.sync.cleanup_cached_maps()
                self.assertTrue(old_files['old'].is_file())
            self.sync.cleanup_cached_maps()
        self.assertFalse(old_files['old'].exists())
        self.assertEqual(old_files['shared'].read_bytes(), b'local dependency')

    def test_session_objectives_use_the_cache_even_when_the_bundled_copy_matches(self):
        name = 'Outpost'
        cooked = self.bundled['files'][1:]
        payload = b'return {}'
        objective = row(f'lua/{name}/objectives.lua', payload)
        package = {'community_maps': [name], 'map_runtime': {name: []},
                   'files': [self.bundled['files'][0], *cooked, objective]}
        self.manifest.write_text(json.dumps(package))
        catalog = map_catalog(package)
        remote = {'format': 3, 'maps': catalog, 'community_maps': [name], 'shared_content': {},
                  'map_definitions': {}, 'files': cooked, 'runtime': [], 'objectives': [objective]}

        def download(item, destination, **_):
            self.assertEqual(item, objective)
            destination.write_bytes(payload)

        with (patch.object(self.sync, '_session_document', return_value=remote),
              patch.object(self.sync, '_download', side_effect=download) as fetch):
            revision = self.sync.sync_map(name, catalog[name], 'b'*64)
        fetch.assert_called_once()
        entries, _, _, _ = load_overlay(self.root, revision, package)
        _, bundled, cached = next(entry for entry in entries if entry[0] == objective)
        self.assertIsNone(bundled)
        self.assertEqual(cached, self.sync.session_path(objective['sha256'] + '.asset'))
        self.assertEqual(cached.read_bytes(), payload)

    def test_selected_map_zip_imports_verified_assets_without_downloading_or_pruning(self):
        self.sync.start(2, session_version=3)
        self.sync.cleanup_requested.clear()
        name = 'Outpost'
        original = self.sync.session_path('map-Outpost-' + 'a'*64 + '.json')
        original.parent.mkdir(parents=True)
        original.write_bytes(b'older receipt')
        for item, data in zip(self.bundled['files'][1:], (b'map', b'export', b'old', b'move'), strict=True):
            path = self.root / item['path']
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        fingerprint = self.remote['maps'][name]
        remote = dict(self.remote, format=3, community_maps=[name], map_definitions={}, objectives=[], runtime=[])
        index = [{'id': name, 'label': name, 'contentHash': fingerprint, 'manifestHash': 'b'*64,
                  'hasObjectives': False}]
        archive = self.root / 'Download.zip'
        with patch.object(self.sync, 'map_index', return_value=index), \
                patch.object(self.sync, '_session_document', return_value=remote), \
                patch.object(self.sync, '_download') as download, \
                patch.object(self.sync, 'sync_sound_packs') as sound_sync:
            for data in (b'bad', b'new'):
                with ZipFile(archive, 'w') as output:
                    output.writestr('map-catalog.json', encode({'maps': {name: fingerprint, 'Unknown': 'c'*64}}))
                    output.writestr(MAP_ARCHIVE_ASSETS + row(ASSET, b'new')['sha256'] + '.asset', data)
                    output.writestr(MAP_ARCHIVE_ASSETS + row(NEW, b'move')['sha256'] + '.asset', b'move')
                    output.writestr('../unrelated.txt', b'do not extract')
                result = self.sync.import_map_archive(archive)
                self.assertEqual(result['installed'], [name] if data == b'new' else [])
                if data == b'bad':
                    self.assertFalse(self.sync.session_path('map-Outpost-' + 'b'*64 + '.json').exists())
                    self.assertFalse(list(original.parent.glob('*.asset')))
                    self.assertTrue(result['rejected'][0].startswith('Outpost:'))
                self.assertTrue(result['rejected'][-1].startswith('Unknown:'))
            self.assertEqual(self.sync.import_map_archive(archive)['skipped'], [name])
            self.assertEqual(self.sync.local_maps(index)[0]['state'], 'Downloaded')
            download.assert_not_called()
            sound_sync.assert_not_called()
        self.assertEqual(original.read_bytes(), b'older receipt')
        self.assertFalse(self.sync.cleanup_requested.is_set())
        self.assertFalse((self.root.parent / 'unrelated.txt').exists())
        self.assertFalse(list(self.root.rglob('*.tmp')))

    def test_zip_import_logs_each_maps_time_per_step(self):
        """Guard for map-step-times (T3FrontEndClient#1053): the ZIP import says where each map's time goes."""
        import io
        from contextlib import redirect_stdout
        name = 'Outpost'
        self.sync.start(2, session_version=3)
        fingerprint = self.remote['maps'][name]
        remote = dict(self.remote, format=3, community_maps=[name], map_definitions={}, objectives=[], runtime=[])
        previous = {'id': name, 'label': name, 'contentHash': fingerprint, 'manifestHash': 'a'*64,
                    'hasObjectives': False}
        archive = self.root / 'Timed.zip'
        payload = self.sync.session_path(sha256_bytes(b'new') + '.asset')
        with ZipFile(archive, 'w') as output:
            output.writestr('map-catalog.json', encode({'maps': {name: fingerprint}}))
            output.writestr(MAP_ARCHIVE_ASSETS + payload.name, b'new')
        log = io.StringIO()
        with (patch.object(self.sync, 'map_index', return_value=[previous]),
              patch.object(self.sync, '_session_document', return_value=remote),
              patch.object(self.sync, '_download', side_effect=AssertionError('Unexpected download')),
              redirect_stdout(log)):
            self.assertEqual(self.sync.import_map_archive(archive)['installed'], [name])
        lines = [line for line in log.getvalue().splitlines() if line.startswith('MAP_TIME|')]
        self.assertEqual(len(lines), 1, log.getvalue())
        fields = lines[0].split('|')
        self.assertEqual(fields[1:4], [name, 'zip', 'ok'])
        values = dict(field.split('=', 1) for field in fields[4:])
        self.assertGreaterEqual(int(values['files']), 1)
        for step in ('total', 'lock', 'package', 'verify', 'read', 'write', 'hash', 'install', 'ledger'):
            self.assertIn(step, values)
            float(values[step])
        self.assertRegex(log.getvalue(), r'(?m)^MAP_IMPORT\|maps=1\|seconds=[0-9.]+\|installed=1\|')
        self.assertIn('lookup', dict(field.split('=', 1) for field in fields[4:]))

    def _progress_import(self, progress, *, zip_name='Progress.zip'):
        """Import Outpost (in the server index) and Unknown (not in it) with a MapImportProgress (#1106)."""
        name = 'Outpost'
        self.sync.start(2, session_version=3)
        fingerprint = self.remote['maps'][name]
        remote = dict(self.remote, format=3, community_maps=[name], map_definitions={}, objectives=[], runtime=[])
        index = [{'id': name, 'label': 'Outpost Label', 'contentHash': fingerprint, 'manifestHash': 'b'*64,
                  'hasObjectives': False, 'bytes': 3}]
        archive = self.root / zip_name
        with ZipFile(archive, 'w') as output:
            output.writestr('map-catalog.json', encode({'maps': {name: fingerprint, 'Unknown': 'c'*64}}))
            output.writestr(MAP_ARCHIVE_ASSETS + sha256_bytes(b'new') + '.asset', b'new')
        with (patch.object(self.sync, 'map_index', return_value=index),
              patch.object(self.sync, '_session_document', return_value=remote),
              patch.object(self.sync, '_download', side_effect=AssertionError('Unexpected download')),
              redirect_stdout(StringIO())):
            return self.sync.import_map_archive(archive, progress)

    def test_zip_import_names_map_step_and_files_and_marks_finished_maps(self):
        """Guard for map-import-progress (T3FrontEndClient#1106): map n of m, the step, files, finished maps."""
        from desktop_launcher import MapImportProgress

        seen = []

        class Recording(MapImportProgress):
            def set_step(self, step):
                super().set_step(step)
                seen.append(self.snapshot(sync.progress)['text'])

        sync = self.sync
        progress = Recording()
        result = self._progress_import(progress)
        self.assertEqual(result['installed'], ['Outpost Label'])
        self.assertEqual(progress.finished, ['Outpost'])
        self.assertEqual((progress.total, progress.ended), (2, 2))
        self.assertIn('Checking maps already installed', seen)
        for step in ('getting the file list from the server', 'checking files', 'unpacking files'):
            self.assertIn(f'Outpost Label, map 1 of 2: {step}', [text.split(' (')[0] for text in seen])
        self.assertEqual(progress.snapshot()['fraction'], 1.0)
        self.assertIsNone(self.sync.importing)

    def test_zip_import_cancel_stops_after_the_current_map_and_keeps_it(self):
        """Guard for map-import-progress (T3FrontEndClient#1106): Cancel keeps finished maps and reports the rest."""
        from desktop_launcher import MapImportProgress

        class CancelAfterFirst(MapImportProgress):
            def end_map(self, **kwargs):
                super().end_map(**kwargs)
                self.cancel.set()

        result = self._progress_import(CancelAfterFirst())
        self.assertEqual(result['installed'], ['Outpost Label'])
        self.assertEqual(result['cancelled'], ['1 of 2 maps'])
        self.assertTrue(self.sync.session_path('map-Outpost-' + 'b'*64 + '.json').is_file())
        self.assertIsNone(self.sync.importing)

    def test_zip_import_never_looks_up_a_missing_cache_file_by_name(self):
        """Guard for map-cache-one-listing (T3FrontEndClient#1053): missing files are known from one listing.

        In Proton each lookup of a missing name may read the whole shared cache folder. Files that are there still
        get their size and SHA-256 check (the other ZIP import tests)."""
        asked = []
        real = {name: getattr(Path, name) for name in ('is_file', 'exists', 'resolve', 'is_symlink', 'stat', 'unlink')}

        def watch(name):
            def call(path, *args, **kwargs):
                if '.asset' in path.name and not os.path.lexists(path):
                    asked.append((name, path.name))
                return real[name](path, *args, **kwargs)
            return call

        with ExitStack() as patches:
            for name in real:
                patches.enter_context(patch.object(Path, name, watch(name)))
            result = self._progress_import(None, zip_name='Listing.zip')
        self.assertEqual(result['installed'], ['Outpost Label'])
        self.assertEqual(asked, [])

    def test_a_join_download_never_looks_up_a_missing_cache_file_by_name(self):
        """Guard for map-cache-one-listing (T3FrontEndClient#1053): the Maps page download and the join use it too.

        Canyon Crusade Revival in Proton spent about 12 minutes on these lookups before its first download."""
        asked = []
        real = {name: getattr(Path, name) for name in ('is_file', 'exists', 'resolve', 'is_symlink', 'stat', 'unlink')}
        real_lstat = os.lstat

        def watch(name, call_real):
            def call(path, *args, **kwargs):
                path = Path(path)
                if '.asset' in path.name and not os.path.lexists(path):
                    asked.append((name, path.name))
                return call_real(path, *args, **kwargs)
            return call

        with ExitStack() as patches:
            for name in real:
                patches.enter_context(patch.object(Path, name, watch(name, real[name])))
            patches.enter_context(patch('map_sync.os.lstat', watch('lstat', real_lstat)))
            _, paths = self.cache_store_revision('Outpost', {'one': b'first file', 'two': b'second file'}, 'a'*64)
        self.assertEqual([path.read_bytes() for path in paths.values()], [b'first file', b'second file'])
        self.assertEqual(asked, [])

    def test_a_part_file_made_after_the_listing_is_still_continued(self):
        """Guard for map-cache-one-listing (T3FrontEndClient#1053): a stale listing never loses a saved part."""
        partial = self.root / 'x.asset.part'
        partial.write_bytes(b'saved')
        with self.sync._resume_part(partial, 100, None, frozenset()) as (stream, received):
            self.assertEqual(received, 5)
        self.assertEqual(partial.read_bytes(), b'saved')
        absent = self.root / 'y.asset.part'
        with patch('map_sync.os.lstat', side_effect=AssertionError('looked up a missing part file')):
            self.assertFalse(self.sync._part_worth_keeping(absent, 100, frozenset()))

    def test_a_retail_map_in_the_zip_is_already_there_not_rejected(self):
        """Guard for map-import-progress (T3FrontEndClient#1106): retail maps come with the game."""
        self.assertTrue(map_sync.BY_ID['Torment'].native)
        self.sync.start(2, session_version=3)
        archive = self.root / 'Retail.zip'
        with ZipFile(archive, 'w') as output:
            output.writestr('map-catalog.json', encode({'maps': {'Torment': 'd'*64}}))
        with (patch.object(self.sync, 'map_index', return_value=[]),
              patch.object(self.sync, '_store_map_document', side_effect=AssertionError('Unexpected Store read')),
              redirect_stdout(StringIO())):
            result = self.sync.import_map_archive(archive)
        self.assertEqual((result['skipped'], result['rejected']), (['Torment'], []))

    def _zip_rows(self, name, files, *, leave_out=(), wrong=()):
        archive_path = self.root / name
        rows = []
        with ZipFile(archive_path, 'w') as output:
            for number in range(files):
                data = b'file %d' % number
                sha = sha256_bytes(data)
                if number not in leave_out:
                    stored = data if number not in wrong else b'fake %d' % number
                    output.writestr(MAP_ARCHIVE_ASSETS + sha + '.asset', stored)
                rows.append({'sha256': sha, 'bytes': len(data), 'path': f'content/Maps/Community/Newer/F{number}.uasset'})
        return archive_path, rows

    def test_a_zip_without_every_file_of_the_map_places_the_rest_for_the_join(self):
        """Guard for zip-map-precheck (T3FrontEndClient#1110): a newer server version takes what the ZIP shares."""
        archive_path, rows = self._zip_rows('Older.zip', 3, leave_out=(2,))
        counts = {}
        with ZipFile(archive_path) as archive:
            self.assertTrue(self.sync._cache_archive_cooked_map(archive, rows, counts=counts))
        self.assertEqual(counts, {'missing': 1, 'total': 3})
        placed = {path.name for path in self.sync.session_path('x').parent.glob('*.asset')}
        self.assertEqual(placed, {rows[0]['sha256'] + '.asset', rows[1]['sha256'] + '.asset'})
        with self.sync._store_ledger() as db:
            self.assertEqual({sha for sha, in db.execute('SELECT sha FROM kept')}, {rows[0]['sha256'], rows[1]['sha256']})

    def test_files_a_zip_import_kept_outlive_the_day_old_clean_up_until_the_cache_is_full(self):
        """Guard for zip-kept-files (T3FrontEndClient#1110): an import one evening still helps a join days later."""
        archive_path, rows = self._zip_rows('Kept.zip', 3, leave_out=(2,))
        with ZipFile(archive_path) as archive:
            self.sync._cache_archive_cooked_map(archive, rows)
        kept = [self.sync.session_path(entry['sha256'] + '.asset') for entry in rows[:2]]
        days_later = time.time_ns() + 5 * 24 * 60 * 60 * 10**9
        with patch('map_sync.time.time_ns', return_value=days_later):
            self.sync.cleanup_cached_maps()
        self.assertTrue(all(path.exists() for path in kept))
        with patch('map_sync.time.time_ns', return_value=days_later), patch('map_sync.MAP_CACHE_LIMIT', 0):
            self.sync.cleanup_cached_maps()
        self.assertFalse(any(path.exists() for path in kept))
        archive_path, rows = self._zip_rows('Old.zip', 2, leave_out=(1,))
        with ZipFile(archive_path) as archive:
            self.sync._cache_archive_cooked_map(archive, rows)
        old = self.sync.session_path(rows[0]['sha256'] + '.asset')
        with patch('map_sync.time.time_ns', return_value=time.time_ns() + map_sync.KEPT_ASSET_NS + 10**9):
            self.sync.cleanup_cached_maps()
        self.assertFalse(old.exists(), 'kept files go after KEPT_ASSET_NS like any other')

    def test_under_pressure_kept_zip_files_go_before_a_played_map(self):
        """Guard for zip-kept-files (T3FrontEndClient#1110): a big ZIP never pushes out maps people play."""
        _, played = self.cache_store_revision('Outpost', {'old': b'played before'}, 'a'*64)
        self.cache_store_revision('Outpost', {'new': b'played now'}, 'b'*64)
        archive_path, rows = self._zip_rows('Big.zip', 3, leave_out=(2,))
        with ZipFile(archive_path) as archive:
            self.sync._cache_archive_cooked_map(archive, rows)
        kept = [self.sync.session_path(entry['sha256'] + '.asset') for entry in rows[:2]]
        cached = sum(path.stat().st_size for path in self.sync.session_path('x').parent.glob('*.asset'))
        limit = cached - sum(path.stat().st_size for path in kept)
        with (patch.object(self.sync, 'map_index', return_value=[]), patch('map_sync.MAP_CACHE_LIMIT', limit)):
            self.sync.cleanup_cached_maps()
        self.assertFalse(any(path.exists() for path in kept))
        self.assertEqual(played['old'].read_bytes(), b'played before')

    def test_a_low_disk_keeps_files_a_zip_import_just_placed(self):
        """Guard for zip-kept-files (T3FrontEndClient#1110): a nearly full disk doesn't undo today's ZIP import."""
        import collections
        _, played = self.cache_store_revision('Outpost', {'old': b'played before'}, 'a'*64)
        self.cache_store_revision('Outpost', {'new': b'played now'}, 'b'*64)
        archive_path, rows = self._zip_rows('Fresh.zip', 3, leave_out=(2,))
        with ZipFile(archive_path) as archive:
            self.sync._cache_archive_cooked_map(archive, rows)
        kept = [self.sync.session_path(entry['sha256'] + '.asset') for entry in rows[:2]]
        full = collections.namedtuple('usage', 'total used free')(10**12, 10**12, 0)
        with (patch.object(self.sync, 'map_index', return_value=[]), patch('map_sync.shutil.disk_usage',
                                                                          return_value=full)):
            self.sync.cleanup_cached_maps()
        self.assertTrue(all(path.exists() for path in kept), 'a low disk removed files a ZIP import placed today')
        later = time.time_ns() + 2 * 24 * 60 * 60 * 10**9
        with (patch.object(self.sync, 'map_index', return_value=[]), patch('map_sync.shutil.disk_usage',
                                                                          return_value=full),
              patch('map_sync.time.time_ns', return_value=later)):
            self.sync.cleanup_cached_maps()
        self.assertFalse(any(path.exists() for path in kept), 'kept files from an earlier day go first')

    def test_the_player_learns_before_unpacking_which_maps_are_another_version(self):
        """Guard for zip-version-notice (T3FrontEndClient#1110): said right after the ZIP is opened, and logged."""
        from desktop_launcher import MapImportProgress

        name = 'Outpost'
        self.sync.start(2, session_version=3)
        index = [{'id': name, 'label': name, 'contentHash': 'e'*64, 'manifestHash': 'b'*64, 'hasObjectives': False}]
        archive = self.root / 'Versions.zip'
        with ZipFile(archive, 'w') as output:
            output.writestr('map-catalog.json', encode({'maps': {name: self.remote['maps'][name], 'Unknown': 'c'*64,
                                                                 'Torment': 'd'*64}}))
        progress, log = MapImportProgress(), StringIO()
        with patch.object(self.sync, 'map_index', return_value=index), redirect_stdout(log):
            result = self.sync.import_map_archive(archive, progress)
        self.assertEqual(result['notice'], ["This ZIP has another version than this server of 1 of its maps. Most of "
                                            "their files can still be used; the rest downloads when you join. "
                                            "1 of its maps aren't on this server."])
        self.assertEqual(progress.snapshot()['notice'], result['notice'][0])
        self.assertIn('MAP_IMPORT|versions|other=1|not on server=1|same=0|retail=1|older=0|newer=0', log.getvalue())

    # Guards for zip-older-newer (T3BackEndServer#1615).
    def version_zip(self, versions):
        self.sync.start(2, session_version=3)
        names = ('Outpost', 'Alpha', 'Bravo', 'Charlie')
        index = [{'id': name, 'label': name, 'contentHash': 'e'*64, 'manifestHash': 'b'*64, 'hasObjectives': False}
                 for name in names]
        archive = self.root / 'Ages.zip'
        with ZipFile(archive, 'w') as output:
            output.writestr('map-catalog.json', encode({'maps': {name: 'c'*64 for name in names},
                                                        **({'versions': versions} if versions is not None else {})}))
        return index, archive

    def listing(self, **versions):
        import map_info
        return {'mapListingVersion': map_info.LISTING_VERSION,
                'mapListing': {name: {'version': version} for name, version in versions.items()}}

    def test_the_notice_says_older_or_newer_when_the_zip_and_the_server_name_versions(self):
        index, archive = self.version_zip({'Outpost': '2026.12.01.001', 'Alpha': '2026.12.30.002',
                                           'Bravo': '2026.12.30.001', 'Charlie': '2026.12.30.001'})
        caps = self.listing(outpost='2026.12.30.001', alpha='2026.12.30.001', bravo='2026.12.30.001')
        log = StringIO()
        with (patch.object(self.sync, 'map_index', return_value=index),
              patch.object(self.sync, 'lobby', SimpleNamespace(capabilities=lambda: caps)),
              patch.object(self.sync, '_restore_archive_map', return_value=False), redirect_stdout(log)):
            result = self.sync.import_map_archive(archive)
        self.assertEqual(result['notice'], ['This ZIP has an older version than this server of 1 of its maps. '
                                            'This ZIP has a newer version than this server of 1 of its maps. '
                                            'This ZIP has another version than this server of 2 of its maps. '
                                            'Most of their files can still be used; the rest downloads when you join.'])
        self.assertIn('|older=1|newer=1', log.getvalue())

    def test_without_usable_versions_the_notice_says_another_version(self):
        caps = self.listing(outpost='2026.12.30.001', alpha='2026.12.30.001')
        for versions, capabilities in ((None, caps), ({'Outpost': 'latest', 'Alpha': 7}, caps),
                                       ({'Outpost': '2026.12.01.001'}, OSError('offline'))):
            with self.subTest(versions=versions):
                index, archive = self.version_zip(versions)
                with (patch.object(self.sync, 'map_index', return_value=index),
                      patch.object(self.sync, 'lobby', SimpleNamespace(capabilities=Mock(side_effect=[capabilities]))),
                      patch.object(self.sync, '_restore_archive_map', return_value=False),
                      redirect_stdout(StringIO())):
                    result = self.sync.import_map_archive(archive)
                self.assertEqual(result['notice'], ['This ZIP has another version than this server of 4 of its maps. '
                                                    'Most of their files can still be used; the rest downloads when '
                                                    'you join.'])

    def test_a_map_that_fails_part_way_keeps_its_verified_files_in_the_ledger(self):
        """Guard for zip-keep-verified (T3FrontEndClient#1110): checked files stay, and the clean-up knows them."""
        archive_path, rows = self._zip_rows('Partly.zip', 2, wrong=(1,))
        with (patch.object(map_sync, 'DOWNLOAD_WORKERS', 1), ZipFile(archive_path) as archive,
              self.assertRaises(map_sync.CommunityError)):
            self.sync._cache_archive_cooked_map(archive, rows)
        kept = self.sync.session_path(rows[0]['sha256'] + '.asset')
        self.assertEqual(kept.read_bytes(), b'file 0')
        self.assertFalse(self.sync.session_path(rows[1]['sha256'] + '.asset').exists())
        with self.sync._store_ledger() as db:
            self.assertEqual({sha for sha, in db.execute('SELECT sha FROM assets')}, {rows[0]['sha256']})

    def test_a_join_goes_before_a_running_zip_import(self):
        """Guard for zip-import-joins-first (T3FrontEndClient#1110): the import stops after the current file."""
        from desktop_launcher import MapImportProgress

        order, steps, results = [], [], []
        entered, go = threading.Event(), threading.Event()
        real_write = self.sync._write_asset

        def write(*args, **kwargs):
            if not entered.is_set():
                entered.set()
                go.wait(10)
            written = real_write(*args, **kwargs)
            order.append('import wrote')
            return written

        class Recording(MapImportProgress):
            def set_step(self, step):
                super().set_step(step)
                steps.append(step)

        def join():
            with self.sync._timed_locks():
                order.append('join')

        with patch.object(self.sync, '_write_asset', write):
            importer = Thread(target=lambda: results.append(self._progress_import(Recording(), zip_name='Joins.zip')))
            importer.start()
            self.assertTrue(entered.wait(10))
            joiner = Thread(target=join)
            joiner.start()
            deadline = time.monotonic() + 10
            while self.sync._joins_waiting == 0 and time.monotonic() < deadline:
                time.sleep(0.01)
            go.set()
            joiner.join(10)
            importer.join(20)
        self.assertFalse(importer.is_alive() or joiner.is_alive())
        self.assertEqual(order, ['join', 'import wrote'])
        self.assertEqual(results[0]['installed'], ['Outpost Label'])
        self.assertIn('paused while a match join checks its map', steps)
        self.assertEqual(self.sync._joins_waiting, 0)
        self.assertFalse(self.sync._import_locked)

    def test_import_cancel_never_stops_a_join_sync(self):
        """Guard for map-import-progress (T3FrontEndClient#1106): only the import's own threads see its cancel."""
        from desktop_launcher import MapImportProgress
        from map_sync import StepTimes

        progress = MapImportProgress()
        progress.cancel.set()
        self.sync.importing, self.sync._import_thread = progress, -1
        self.sync._check_cancelled()  # a join or refresh in another thread carries on
        with self.sync._working_for(StepTimes('Outpost', 'join')):
            self.sync._check_cancelled()
        with self.sync._working_for(StepTimes('Outpost', 'zip')), self.assertRaises(map_sync.CommunityError):
            self.sync._check_cancelled()
        self.sync._import_thread = threading.get_ident()
        with self.assertRaisesRegex(map_sync.CommunityError, 'Map import cancelled'):
            self.sync._check_cancelled()
        log = StringIO()
        with redirect_stdout(log), self.assertRaises(map_sync.CommunityError):
            with self.sync._map_times('Outpost', 'zip'):
                self.sync._check_cancelled()
        self.assertIn('MAP_TIME|Outpost|zip|cancelled|', log.getvalue())
        self.sync._import_thread = -1
        log = StringIO()
        with redirect_stdout(log), self.assertRaises(map_sync.CommunityError):
            with self.sync._map_times('Outpost', 'join'):
                raise map_sync.CommunityError('Map update failed.')
        self.assertIn('MAP_TIME|Outpost|join|failed|', log.getvalue())

    def test_step_times_count_worker_threads_and_say_cancelled(self):
        from map_sync import StepTimes
        import io
        from contextlib import redirect_stdout
        log = io.StringIO()
        with redirect_stdout(log), self.assertRaises(map_sync.CommunityError):
            with self.sync._map_times('Outpost', 'join'):
                times = self.sync._times()
                worker = threading.Thread(target=lambda: self._timed_in(times))
                worker.start()
                worker.join()
                self.sync.cancelled.set()
                self.sync._check_cancelled()
        line = log.getvalue().strip()
        self.assertTrue(line.startswith('MAP_TIME|Outpost|join|cancelled|'), line)
        self.assertIn('|server=', line)
        self.assertIsNone(self.sync._times(), 'the next map starts its own line')
        clock = iter((10.0, 12.5)).__next__
        times = StepTimes('A', 'zip', clock=clock)
        times.add('read', 1.25)
        times.placed(7)
        self.assertEqual(times.line('ok'), 'MAP_TIME|A|zip|ok|total=2.50|files=1|bytes=7|read=1.25')

    def test_zip_files_go_into_the_ledger_in_batches(self):
        """Guard for map-ledger-batches (#1053): one ledger commit per file took 8 to 10 minutes per map on Linux."""
        archive_path = self.root / 'Many.zip'
        rows = []
        with ZipFile(archive_path, 'w') as output:
            for number in range(1200):
                data = b'file %d' % number
                sha = sha256_bytes(data)
                output.writestr(MAP_ARCHIVE_ASSETS + sha + '.asset', data)
                rows.append({'sha256': sha, 'bytes': len(data), 'path': f'content/Maps/Community/Many/F{number}.uasset'})
        commits = []
        ledger = self.sync._store_ledger

        @contextmanager
        def counted(**options):
            with ledger(**options) as db:
                yield db
            commits.append(options)

        with ZipFile(archive_path) as archive, patch.object(self.sync, '_store_ledger', counted):
            self.assertTrue(self.sync._cache_archive_cooked_map(archive, rows))
        self.assertLessEqual(len([options for options in commits if options.get('create')]), 4)
        with ledger() as db:
            recorded = {sha for sha, in db.execute('SELECT sha FROM assets')}
        self.assertEqual(recorded, {row['sha256'] for row in rows}, 'every placed file is in the ledger')
        self.assertEqual(self.sync._ledger_pending, [])

    def _timed_in(self, times):
        with self.sync._working_for(times), self.sync._timed('server'):
            pass

    def test_zip_restores_retained_map_without_replacing_the_current_receipt(self):
        name = 'Outpost'
        self.sync.start(2, session_version=3)
        for entry, data in zip(self.bundled['files'][1:], (b'map', b'export', b'old', b'move'), strict=True):
            path = self.root / entry['path']
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        fingerprint = self.remote['maps'][name]
        remote = dict(self.remote, format=3, community_maps=[name], map_definitions={}, objectives=[], runtime=[])
        previous = {'id': name, 'label': name, 'contentHash': fingerprint, 'manifestHash': 'a'*64,
                    'hasObjectives': False}
        current = dict(previous, contentHash='b'*64, manifestHash='c'*64)
        archive = self.root / 'Earlier.zip'
        payload = self.sync.session_path(sha256_bytes(b'new') + '.asset')

        def write_zip(data, identity=fingerprint):
            with ZipFile(archive, 'w') as output:
                output.writestr('map-catalog.json', encode({'maps': {name: identity}}))
                output.writestr(MAP_ARCHIVE_ASSETS + payload.name, data)

        with (patch.object(self.sync, 'map_index', return_value=[previous]) as host,
              patch.object(self.sync, '_session_document', return_value=remote) as fetch,
              patch.object(self.sync, '_download', side_effect=AssertionError('Unexpected download'))):
            write_zip(b'new')
            self.assertEqual(self.sync.import_map_archive(archive)['installed'], [name])
            receipt = self.sync._receipt(name)
            saved = self.sync.session_path(receipt['revision'] + '.json')
            manifest = saved.read_bytes()
            latest = self.sync.session_path('map-Outpost.json')
            newer = encode({'revision': 'd'*64, 'manifestHash': current['manifestHash']})
            latest.write_bytes(newer)
            payload.unlink()
            host.return_value = [current]
            saved.write_bytes(manifest + b' ')
            self.assertTrue(self.sync.import_map_archive(archive)['rejected'])
            saved.write_bytes(manifest)
            write_zip(b'new', 'f'*64)
            self.assertTrue(self.sync.import_map_archive(archive)['rejected'])
            write_zip(b'bad')
            self.assertTrue(self.sync.import_map_archive(archive)['rejected'])
            self.assertFalse(payload.exists())
            with ZipFile(archive, 'w') as output:  # names this version but lacks its file: not "Restored" (#1110)
                output.writestr('map-catalog.json', encode({'maps': {name: fingerprint}}))
            partial = self.sync.import_map_archive(archive)
            self.assertEqual((partial.get('restored'), partial.get('other version')), (None, None))
            self.assertIn('1 of 1 files are not in the ZIP', partial['rejected'][0])
            write_zip(b'new')
            self.assertEqual(self.sync.import_map_archive(archive)['restored'], [name])
            self.assertEqual(payload.read_bytes(), b'new')
            self.assertEqual(latest.read_bytes(), newer)
            self.assertEqual(self.sync._receipt(name, previous['manifestHash']), receipt)
            self.assertEqual(self.sync.import_map_archive(archive)['skipped'], [name])
            self.assertEqual(self.sync.local_maps([previous])[0]['state'], 'Downloaded')
            self.assertNotEqual(self.sync.local_maps([current])[0]['state'], 'Downloaded')
            fetch.assert_called_once()

    def test_map_zip_preloads_verified_store_revision_then_reuses_it_on_adoption(self):
        name = 'Outpost'
        self.sync.start(2, session_version=3, content_store={'url': 'https://store.example'})
        version = '2026.12.11.002'
        key = f'maps/{name}/{version}.json'
        data = b'new'
        asset = row(ASSET, data)
        ignored = row(f'lua/{name}/objectives.lua', b'host only')
        other = row(NEW, b'move')
        latest = encode({'format': 1, 'kind': 'map', 'id': name, 'version': version,
                         'files': [asset, other, ignored]})
        item = {'kind': 'map', 'id': name, 'version': version, 'released': True, 'minClientVersion': None,
                'manifest': key, 'manifestSha256': sha256_bytes(latest)}
        index = {'format': 1, 'channel': 'production', 'items': [item]}
        old = {'id': name, 'label': name, 'contentHash': 'a'*64, 'manifestHash': 'b'*64, 'hasObjectives': False}
        remote = dict(self.remote, format=3, community_maps=[name], map_definitions={}, objectives=[], runtime=[])
        fingerprint = remote['maps'][name]
        adopted = dict(old, contentHash=fingerprint, manifestHash='c'*64)
        for entry, payload in zip(self.bundled['files'][1:], (b'map', b'export', b'old', b'move'), strict=True):
            path = self.root / entry['path']
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        archive = self.root / 'Download.zip'
        cache = self.sync.session_path('store-downloads.sqlite3').parent
        cache.mkdir(parents=True)
        prior = cache / ('map-Outpost-' + old['manifestHash'] + '.json')
        prior.write_bytes(b'older receipt')

        def make_zip(asset_bytes):
            with ZipFile(archive, 'w') as output:
                output.writestr('map-catalog.json', encode({'maps': {name: fingerprint}}))
                for entry, payload in ((asset, asset_bytes), (other, b'move'), (ignored, b'host only')):
                    output.writestr(MAP_ARCHIVE_ASSETS + entry['sha256'] + '.asset', payload)

        def store(request, timeout):
            return self.StoreResponse({
                'https://store.example/index/production.json': encode(index),
                'https://store.example/' + key: latest,
            }[request.full_url])

        with (patch.object(self.sync, 'map_index', return_value=[old]) as host,
              patch.object(self.sync, 'local_maps', return_value=[dict(old, state='Downloaded')]),
              patch.object(self.sync, 'store_open', side_effect=store) as store_requests,
              patch.object(self.sync, '_session_document', return_value=remote) as session,
              patch.object(self.sync, '_download', side_effect=AssertionError('Unexpected payload download'))):
            make_zip(data)
            item['released'] = False
            self.assertTrue(self.sync.import_map_archive(archive)['rejected'])
            self.assertEqual(store_requests.call_count, 1)
            item['released'] = True
            item['minClientVersion'] = '2026.12.11.001'
            self.assertIn('needs a newer Starter', self.sync.import_map_archive(archive)['rejected'][0])
            item['minClientVersion'] = None
            item['manifestSha256'] = 'd'*64
            self.assertIn('manifest failed verification', self.sync.import_map_archive(archive)['rejected'][0])
            item['manifestSha256'] = sha256_bytes(latest)
            make_zip(b'bad')
            self.assertIn('failed verification', self.sync.import_map_archive(archive)['rejected'][0])
            self.assertFalse(self.sync.session_path(asset['sha256'] + '.asset').exists())
            with ZipFile(archive, 'w') as output:  # the server's version has a file the ZIP doesn't (#1110)
                output.writestr('map-catalog.json', encode({'maps': {name: fingerprint}}))
                output.writestr(MAP_ARCHIVE_ASSETS + other['sha256'] + '.asset', b'move')
            log = StringIO()
            with redirect_stdout(log):
                self.assertEqual(self.sync.import_map_archive(archive)['other version'],
                                 [f'{name}: 1 of 2 files from the ZIP, the rest downloads when you join'])
            self.assertIn(f'MAP_IMPORT|other version|{name}|missing=', log.getvalue())
            # Guard for zip-older-newer (T3BackEndServer#1615): a ZIP that names its version says older or newer.
            with ZipFile(archive, 'w') as output:
                output.writestr('map-catalog.json', encode({'maps': {name: fingerprint},
                                                            'versions': {name: '2026.12.11.001'}}))
                output.writestr(MAP_ARCHIVE_ASSETS + other['sha256'] + '.asset', b'move')
            with (patch.object(self.sync, '_server_map_versions', return_value={name.casefold(): version}),
                  redirect_stdout(StringIO())):
                self.assertEqual(self.sync.import_map_archive(archive)['other version'],
                                 [f'{name} (older in the ZIP): 1 of 2 files from the ZIP, the rest downloads when you join'])
            make_zip(data)
            self.assertEqual(self.sync.import_map_archive(archive)['preloaded'], [f'{name} {version}'])
            self.assertEqual(self.sync.import_map_archive(archive)['skipped'], [f'{name} {version}'])
            self.assertEqual(self.sync.session_path(asset['sha256'] + '.asset').read_bytes(), data)
            self.assertFalse(self.sync.session_path(ignored['sha256'] + '.asset').exists())
            self.assertEqual(list(cache.glob('*.json')), [prior])
            session.assert_not_called()
            host.return_value = [adopted]
            revision = self.sync.sync_map(name, fingerprint, adopted['manifestHash'])
            self.assertTrue(self.sync.session_path(revision + '.json').is_file())
            session.assert_called_once()
        self.assertEqual(prior.read_bytes(), b'older receipt')

    def test_minimap_graphic_is_optional_and_cached_with_its_verified_map(self):
        from community_transport import CommunityError

        self.sync.start(2, session_version=3)
        image_bytes = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jX2sAAAAASUVORK5CYII=')
        picture = row('lua/Outpost/minimap.png', image_bytes)
        catalog = map_catalog(self.bundled)
        core = {'format':3, 'baseGameHash':self.bundled['files'][0]['sha256']}
        core_hash = sha256_bytes(encode(core))
        meta = {'settings':{'center':[100,-200], 'image':'minimap.png'}, 'image':picture}
        manifest = {'format':3, 'id':'Outpost', 'contentHash':catalog['Outpost'], 'coreHash':core_hash,
                    'sharedHash':None, 'definition':None, 'files':self.bundled['files'][1:],
                    'objectives':[], 'runtime':[], 'minimap':meta}
        wanted = sha256_bytes(encode(manifest))
        docs = {SESSION_MAP+'Outpost':manifest, SESSION_CORE:core}
        index = [{'id':'Outpost','contentHash':catalog['Outpost'],'manifestHash':wanted,
                  'hasMinimap':True,'hasObjectives':False}]
        for member in self.bundled['files'][1:]:
            path = self.root / member['path']
            path.parent.mkdir(parents=True, exist_ok=True)
            known = {LEVEL + '.umap':b'map', LEVEL + '.uexp':b'export', ASSET:b'old', OLD:b'move'}
            path.write_bytes(known[member['path']])
        with (patch.object(self.sync, '_document', side_effect=lambda path, _: docs[path]),
              patch.object(self.sync, '_download', side_effect=CommunityError('Optional image unavailable.'))):
            revision = self.sync.sync_map('Outpost', catalog['Outpost'], wanted)
        overlay, current, _, _, entry = load_overlay(self.root, revision, self.bundled, with_minimap=True)
        self.assertEqual(entry, meta)
        self.assertEqual(current, catalog)
        _, original, cache = next(selected for selected in overlay if selected[0]==picture)
        self.assertIsNone(original)
        self.assertFalse(cache.exists())
        self.assertEqual(self.sync.local_maps(index)[0]['state'], 'Downloaded')
        def download(_: dict, path: Path, **__):
            self.sync._write_asset(BytesIO(image_bytes), path, picture['sha256'], picture['bytes'])
        with patch.object(self.sync, '_download', side_effect=download):
            self.assertEqual(self.sync.sync_map('Outpost', catalog['Outpost'], wanted), revision)
        self.assertEqual(cache.read_bytes(), image_bytes)
        self.sync.remove_map('Outpost')
        self.assertFalse(cache.exists())

    def sounds_session(self, *, sounds=None, minimap=None):
        """One portable map's session documents, as a host with map sounds serves them (T3BackEndServer#657)."""
        catalog = map_catalog(self.bundled)
        core = {'format':3, 'baseGameHash':self.bundled['files'][0]['sha256']}
        manifest = {'format':3, 'id':'Outpost', 'contentHash':catalog['Outpost'],
                    'coreHash':sha256_bytes(encode(core)), 'sharedHash':None, 'definition':None,
                    'files':self.bundled['files'][1:], 'objectives':[], 'runtime':[],
                    **({'minimap':minimap} if minimap is not None else {}),
                    **({'sounds':sounds} if sounds is not None else {})}
        for member in self.bundled['files'][1:]:
            path = self.root / member['path']
            path.parent.mkdir(parents=True, exist_ok=True)
            known = {LEVEL + '.umap':b'map', LEVEL + '.uexp':b'export', ASSET:b'old', OLD:b'move'}
            path.write_bytes(known[member['path']])
        return catalog, manifest, {SESSION_MAP+'Outpost':manifest, SESSION_CORE:core}

    def test_map_sounds_are_optional_and_cached_with_their_verified_map(self):
        # T3BackEndServer#657: sounds.json comes like the minimap picture; a failed download leaves the map playable.
        from community_transport import CommunityError

        self.sync.start(2, session_version=3)
        data = b'{"format": 1}'
        sounds = row('lua/Outpost/sounds.json', data)
        catalog, manifest, docs = self.sounds_session(sounds=sounds)
        wanted = sha256_bytes(encode(manifest))
        index = [{'id':'Outpost','contentHash':catalog['Outpost'],'manifestHash':wanted,'hasObjectives':False}]
        with (patch.object(self.sync, '_document', side_effect=lambda path, _: docs[path]),
              patch.object(self.sync, '_download', side_effect=CommunityError('Sounds unavailable.'))):
            revision = self.sync.sync_map('Outpost', catalog['Outpost'], wanted)
        overlay, current, _, _ = load_overlay(self.root, revision, self.bundled)
        self.assertEqual(current, catalog)
        _, original, cache = next(selected for selected in overlay if selected[0]==sounds)
        self.assertIsNone(original)
        self.assertFalse(cache.exists())
        self.assertEqual(self.sync.local_maps(index)[0]['state'], 'Downloaded')
        def download(_: dict, path: Path, **__):
            self.sync._write_asset(BytesIO(data), path, sounds['sha256'], sounds['bytes'])
        with patch.object(self.sync, '_download', side_effect=download):
            self.assertEqual(self.sync.sync_map('Outpost', catalog['Outpost'], wanted), revision)
        self.assertEqual(cache.read_bytes(), data)
        self.sync.remove_map('Outpost')
        self.assertFalse(cache.exists())

    def test_a_map_without_sounds_keeps_todays_manifest(self):
        self.sync.start(2, session_version=3)
        catalog, manifest, docs = self.sounds_session()
        wanted = sha256_bytes(encode(manifest))
        with (patch.object(self.sync, '_document', side_effect=lambda path, _: docs[path]),
              patch.object(self.sync, '_download') as download):
            revision = self.sync.sync_map('Outpost', catalog['Outpost'], wanted)
        download.assert_not_called()
        self.assertNotIn('sounds', json.loads(self.sync.session_path(revision + '.json').read_bytes()))

    def test_a_sounds_row_for_another_file_or_too_big_refuses_the_manifest(self):
        # A row the shared contract refuses is a host bug: the map manifest fails as for any other bad row.
        self.sync.start(2, session_version=3)
        data = b'{"format": 1}'
        for sounds in (row('lua/Outpost/objectives.lua', data), row('lua/Other/sounds.json', data),
                       dict(row('lua/Outpost/sounds.json', data), bytes=4 * 1024**2 + 1),
                       dict(row('lua/Outpost/sounds.json', data), extra=1)):
            catalog, manifest, docs = self.sounds_session(sounds=sounds)
            with (self.subTest(sounds=sounds), self.assertRaises(ValueError),
                  patch.object(self.sync, '_document', side_effect=lambda path, _: docs[path])):
                self.sync._session_document('Outpost', catalog['Outpost'], 'a' * 64, self.bundled)

    def test_the_starter_asks_for_map_sounds(self):
        from community_transport import CommunityClient
        from map_sync_contract import SOUNDS_HEADER, SOUNDS_VERSION

        headers = CommunityClient.request_headers(Mock(authority="host", starter_release=None, settings_list=None))
        self.assertEqual(headers[SOUNDS_HEADER], SOUNDS_VERSION)

    def test_catalog_uses_etag_and_reuses_rows_while_a_download_holds_its_lock(self):
        entry = {'id': 'Outpost', 'label': 'Outpost', 'gameTag': 'Community',
                 'hasObjectives': False, 'bytes': 400, 'fileCount': 3,
                 'contentHash': 'a'*64, 'manifestHash': 'b'*64}
        document = {'format': 3, 'maps': [entry], 'coreHash': 'c'*64}
        raw = encode(document)
        initial = self.inventory_connection(raw, len(raw))
        unchanged = MagicMock()
        unchanged.getresponse.return_value.__enter__.return_value.status = 304
        modified = encode(dict(document, maps=[dict(entry, label='Renamed')]))
        changed = self.inventory_connection(modified, len(modified))
        self.sync.lobby = Mock()
        self.sync.lobby.request_headers.side_effect = dict
        with patch.object(self.sync, '_connection', side_effect=[initial, unchanged, changed]):
            first = self.sync.refresh_map_index()
            result = []
            with self.sync.lock:
                worker = Thread(target=lambda: result.append(self.sync.refresh_map_index()))
                worker.start()
                worker.join(2)
                self.assertFalse(worker.is_alive(), 'Catalog refresh waited for the map download.')
            self.assertIs(result[0], first)
            unchanged.request.assert_called_once_with(
                'GET', SESSION_INDEX, headers={'If-None-Match': '"' + sha256_bytes(raw) + '"'})
            self.assertEqual(self.sync.refresh_map_index()[0]['label'], 'Renamed')

    def test_map_manifest_with_the_wrong_hash_is_rejected(self):
        response = self.inventory_connection(b'{}', 2)
        with (patch.object(self.sync, 'lobby', Mock()), patch.object(self.sync, '_connection', return_value=response)):
            with self.assertRaisesRegex(ValueError, 'manifest changed'):
                self.sync._document(SESSION_MAP + 'Outpost', 'a'*64)

    def test_inventory_retries_truncated_http_body(self):
        body = json.dumps(self.remote).encode()
        truncated = self.inventory_connection(body[:-12], len(body))
        complete = self.inventory_connection(body, len(body))
        with (
            patch.object(self.sync, 'lobby', Mock()),
            patch.object(self.sync, '_connection', side_effect=[truncated, complete]) as connect,
            patch.object(self.sync.cancelled, 'wait') as wait,
        ):
            self.assertEqual(MapSync._inventory(self.sync), self.remote)
        self.assertEqual(connect.call_count, 2)
        wait.assert_called_once_with(1)
        truncated.close.assert_called_once()
        complete.close.assert_called_once()

    def test_inventory_reports_interruption_after_repeated_truncation(self):
        with (
            patch.object(self.sync, 'lobby', Mock()),
            patch.object(self.sync, '_connection', side_effect=lambda: self.inventory_connection(b'{}', 12)) as connect,
            patch.object(self.sync.cancelled, 'wait'),
        ):
            with self.assertRaisesRegex(RuntimeError, 'map catalog download was interrupted'):
                MapSync._inventory(self.sync)
        self.assertEqual(connect.call_count, 3)

    def test_matching_package_checks_metadata_without_downloading(self):
        self.remote = self.remote_for(self.bundled['files'][1:])
        with patch.object(self.sync, '_download') as download:
            self.assertEqual(self.sync.refresh(), (None, self.remote['maps']))
        download.assert_not_called()
        self.assertFalse((self.root / 'map-downloads').exists())

    def test_join_fetches_changed_revision_and_next_start_reuses_it(self):
        fingerprint = self.remote['maps']['Outpost']
        self.sync.available = True

        def inventory():
            self.assertEqual(self.sync.status, 'Checking for map updates...')
            return self.remote

        def fetch(entry, target, **_):
            self.assertEqual(self.sync.status, 'Downloading map updates (1/1 files)...')
            self.assertEqual(entry['path'], ASSET)
            self.sync._write_verified(BytesIO(gzip.compress(b'new')), target, entry['sha256'], entry['bytes'])

        with (
            patch.object(self.sync, '_inventory', side_effect=inventory),
            patch.object(self.sync, '_download', side_effect=fetch) as download,
        ):
            revision = self.sync.revision_for('Outpost', fingerprint)
            download.assert_called_once()
        self.assertEqual(self.sync.status, 'Maps up to date.')
        entries, catalog, custom, objectives = load_overlay(self.root, revision, self.bundled)
        self.assertFalse(objectives)
        self.assertEqual(custom, {})
        self.assertEqual(catalog['Outpost'], fingerprint)
        paths = {item['path']: (bundled, download) for item, bundled, download in entries}
        self.assertNotIn(OLD, paths)
        self.assertEqual(paths[NEW], (OLD, None))
        self.assertEqual(paths[ASSET][1].read_bytes(), b'new')
        self.assertEqual(json.loads(self.manifest.read_text()), self.bundled)
        restarted = MapSync(None, self.root, self.root)
        restarted._inventory = self.sync._inventory
        with patch.object(restarted, '_download') as download:
            self.assertEqual(restarted.refresh(), (revision, catalog))
        download.assert_not_called()

    def test_bad_gzip_hash_or_size_cannot_publish_revision(self):
        bad_payloads = (gzip.compress(b'bad'), gzip.compress(b'new extra'), gzip.compress(b'new')[:-4])
        for raw in bad_payloads:
            with self.subTest(payload=raw), patch.object(self.sync, '_download', side_effect=lambda entry, target, **_:
                    self.sync._write_verified(BytesIO(raw), target, entry['sha256'], entry['bytes'])):
                with self.assertRaisesRegex(RuntimeError, 'Map update failed'):
                    self.sync.refresh()
                self.assertEqual(list((self.root / 'map-downloads').iterdir()), [])

    def test_objectives_refresh_even_when_the_cooked_fingerprint_is_unchanged(self):
        self.remote = dict(self.remote_for(self.bundled['files'][1:]), format=2,
                           community_maps=['Outpost'], map_definitions={})
        map_id = 'Outpost'
        fingerprint = self.remote['maps'][map_id]
        path = 'lua/Outpost/objectives.lua'
        self.sync.available = True
        self.sync.version = 2
        revisions = []
        for raw in (b'return {weather=false}', b'return {weather={kind="rain"}}'):
            entry = row(path, raw)
            self.remote['objectives'] = [entry]
            with patch.object(self.sync, '_download', side_effect=lambda item, target, **_:
                    self.sync._write_verified(BytesIO(gzip.compress(raw)), target, item['sha256'], item['bytes'])):
                revision = self.sync.revision_for(map_id, fingerprint)
            revisions.append(revision)
            entries, catalog, _, objectives = load_overlay(self.root, revision, self.bundled)
            self.assertTrue(objectives)
            self.assertEqual(catalog[map_id], fingerprint)
            self.assertEqual(entries[-1][2].read_bytes(), raw)
        self.assertNotEqual(*revisions)
        with self.assertRaisesRegex(ValueError, 'Invalid map objectives'):
            overlay(self.bundled, dict(self.remote, objectives=[row('lua/client.lua', b'return {}')]))

    def test_non_map_file_and_mismatched_fingerprint_rejected_before_download(self):
        with self.assertRaisesRegex(ValueError, 'Invalid or duplicate'):
            overlay(self.bundled, dict(self.remote, files=[row('lua/client.lua', b'no')]))
        with self.assertRaisesRegex(ValueError, 'newer Starter'):
            overlay(self.bundled, dict(self.remote, maps={'Outpost': '0' * 64}))

    def test_bundled_map_join_does_not_wait_for_background_update(self):
        fingerprint = map_catalog(self.bundled)['Outpost']
        self.sync.available = True
        with patch.object(self.sync, 'refresh') as refresh:
            self.assertIsNone(self.sync.revision_for('Outpost', fingerprint))
        refresh.assert_not_called()

    def test_new_host_map_downloads_and_supplies_the_verified_bootstrap(self):
        custom = {'NewMap': {'label': 'New Map', 'asset_group': 'NewMap', 'level': 'Arena_NewMap_P'}}
        extra = {'content/Maps/Community/NewMap/Arena_NewMap_P.umap': b'level',
                 'content/Maps/Community/NewMap/Arena_NewMap_P.uexp': b'export',
                 'content/Community/NewMap/Decor.uasset': b'decor'}
        host = dict(self.bundled, community_maps=['Outpost', 'NewMap'], map_definitions=custom,
                    map_runtime={'Outpost': [], 'NewMap': []},
                    files=self.bundled['files'] + [row(name, data) for name, data in extra.items()])
        self.remote = {'format': 2, 'maps': map_catalog(host), 'community_maps': host['community_maps'],
                       'map_definitions': custom, 'shared_content': {}, 'files': host['files'][1:]}
        self.sync.available = True
        requested = []

        def fetch(entry, target, **_):
            requested.append(entry['path'])
            data = extra[entry['path']]
            self.sync._write_verified(BytesIO(gzip.compress(data)), target, entry['sha256'], len(data))

        with patch.object(self.sync, '_download', side_effect=fetch):
            revision = self.sync.revision_for('NewMap', self.remote['maps']['NewMap'])
        self.assertCountEqual(requested, [name for name in extra if not name.endswith('.uexp')])
        entries, catalog, definitions, objectives = load_overlay(self.root, revision, self.bundled)
        self.assertFalse(objectives)
        self.assertEqual(catalog, self.remote['maps'])
        selected = custom_definitions(definitions)['NewMap']
        self.assertEqual(map_name(CONTRACT, 'NewMap', definitions={selected.id: selected}), selected.package)
        runtime = lua_map_definitions(self.root, self.root, selected)
        self.assertIn('/Game/Maps/Community/NewMap/Arena_NewMap_P.Arena_NewMap_P:', runtime.read_text())
        self.assertEqual(len(entries), len(host['files']) - 1)

    def test_dynamic_definition_rejects_injection_and_builtin_aliases(self):
        for name, level in (('outpost', 'Arena_New_P'), ('Drydock', 'Arena_New_P'),
                            ('NewMap', '../Unsafe'), ('NewMap', 'foo?listen')):
            with self.subTest(name=name, level=level), self.assertRaises(ValueError):
                custom_definitions({name: {'label': 'New Map', 'asset_group': 'NewMap', 'level': level}})
        # Another game's map may reuse a built-in label (identity is the ID and level package), never its package.
        row = {'label': 'Drydock', 'asset_group': 'NewMap', 'level': 'Arena_New_P'}
        self.assertEqual(custom_definitions({'Outpost': row})['Outpost'].label, 'Drydock')
        with self.assertRaises(ValueError):
            custom_definitions({'Outpost': {'label': 'Outpost', 'asset_group': 'Ridgeline',
                                            'level': 'Arena_Ridgeline_P'}})

    def test_verified_community_replacement_uses_the_same_map_id_and_new_world(self):
        name = 'Outpost'
        group, level = 'OutpostNew', 'Arena_Outpost_New_P'
        custom = {name: {'label': name, 'asset_group': group, 'level': level}}
        stem = f'content/Maps/Community/{group}/{level}'
        files = [row(stem + '.umap', b'new level'), row(stem + '.uexp', b'new export'),
                 row(f'content/Community/{group}/Terrain.uasset', b'new terrain')]
        host = dict(self.bundled, map_definitions=custom, files=[self.bundled['files'][0], *files])
        catalog = map_catalog(host)
        self.assertNotEqual(catalog[name], map_catalog(self.bundled)[name])
        old_runtime = 'lua/Outpost/standalone.lua'
        bundled = dict(self.bundled, map_runtime={name: [old_runtime]},
                       files=[*self.bundled['files'], row(old_runtime, b'legacy runtime')])
        for version in (map_sync.CATALOG_VERSION, map_sync.SESSION_VERSION):
            with self.subTest(version=version):
                remote = {'format': version, 'maps': catalog, 'community_maps': [name],
                          'map_definitions': custom, 'shared_content': {}, 'files': files}
                if version == map_sync.SESSION_VERSION:
                    remote['runtime'] = []
                entries, _, actual, definitions = overlay(bundled, remote)
                self.assertEqual(actual, catalog)
                self.assertEqual(set(entries), {item['path'] for item in files})
                selected = custom_definitions(definitions)[name]
                self.assertEqual(map_name(CONTRACT, name, definitions={name: selected}), selected.package)
