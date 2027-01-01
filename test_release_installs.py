"""Side-by-side Starter releases share one file store and start the right one (T3BackEndServer#190)."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import gzip
import hashlib
import json
import os
import ssl
import tempfile
import time
import unittest
from http.client import IncompleteRead
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import URLError

import release_channel
import release_installs as ri
from release_contract import RELEASE_FILE, release_file

STORE = 'https://store.example/_smoke'


class ReleaseHTTPS(unittest.TestCase):
    def test_github_listing_requests_gzip_and_reads_plain_responses_too(self):
        listing = b'[{"tag_name":"test-v2026.12.07.004","assets":[]}]'
        for headers, payload in (({'Content-Encoding': 'gzip'}, gzip.compress(listing)), ({}, listing)):
            with self.subTest(headers=headers):
                response = BytesIO(payload)
                response.headers = headers
                with patch('urllib.request.OpenerDirector.open', return_value=response) as fetch:
                    self.assertEqual(release_channel.github_listing(), listing)
                request = fetch.call_args.args[0]
                self.assertEqual(request.full_url, release_channel.RELEASES_API)
                self.assertEqual(request.get_header('Accept-encoding'), 'gzip')

    def test_listing_size_limit_applies_after_gzip_expansion(self):
        response = BytesIO(gzip.compress(b' ' * 4096))
        response.headers = {'Content-Encoding': 'gzip'}
        with patch('urllib.request.OpenerDirector.open', return_value=response):
            with self.assertRaisesRegex(ri.InstallError, 'larger than allowed'):
                ri._get(release_channel.RELEASES_API, 512, github=True, accept_gzip=True)

    def test_interrupted_listing_surfaces_as_a_recoverable_download_error(self):
        truncated = BytesIO(gzip.compress(b'[]')[:-4])
        truncated.headers = {'Content-Encoding': 'gzip'}
        incomplete = BytesIO()
        incomplete.headers = {}
        with patch.object(incomplete, 'read', side_effect=IncompleteRead(b'[')):
            for response in (truncated, incomplete):
                with self.subTest(response=response):
                    with patch('urllib.request.OpenerDirector.open', return_value=response):
                        with self.assertRaisesRegex(OSError, 'incomplete or invalid response'):
                            release_channel.github_listing()

    def test_certificate_dates_get_clock_guidance_and_keep_the_cause(self):
        for verify_code in (9, 10):
            with self.subTest(verify_code=verify_code):
                cert_error = ssl.SSLCertVerificationError('invalid date')
                cert_error.verify_code = verify_code
                failure = URLError(cert_error)
                with patch('urllib.request.OpenerDirector.open', side_effect=failure) as fetch:
                    with self.assertRaisesRegex(ri.InstallError, 'Sync now') as raised:
                        ri.store_fetch(STORE, 16)
                self.assertIs(raised.exception.__cause__, failure)
                self.assertIn('ISRG Root X1', str(raised.exception))
                fetch.assert_called_once()

    def test_other_certificate_errors_and_timeouts_keep_distinct_diagnostics(self):
        cert_error = ssl.SSLCertVerificationError('untrusted issuer')
        cert_error.verify_code = 20
        with patch('urllib.request.OpenerDirector.open', side_effect=URLError(cert_error)):
            with self.assertRaisesRegex(ri.InstallError, 'ISRG Root X1'):
                ri.github_record(ri.STABLE)
        failure = URLError(TimeoutError())
        with patch('urllib.request.OpenerDirector.open', side_effect=failure):
            with self.assertRaises(URLError) as raised:
                ri.store_fetch(STORE, 16)
        self.assertIs(raised.exception, failure)


def record_bytes(record):
    return json.dumps(record).encode()  # trust is GitHub only: records are plain JSON from the release


class FakeStore:
    def __init__(self):
        self.objects, self.records, self.fetched = {}, {}, []

    def publish(self, tag, files):
        rows = []
        for path, data in sorted(files.items()):
            sha = hashlib.sha256(data).hexdigest()
            self.objects[f'{STORE}/files/{sha}'] = data
            rows.append({'path': path, 'bytes': len(data), 'sha256': sha})
        channel, version = ('test', tag[6:]) if tag.startswith('test-') else ('stable', tag[1:])
        manifest = json.dumps({'format': 1, 'kind': 'client', 'id': 'Starter', 'version': version,
                               'files': rows}).encode()
        key = f'clients/Starter/{version}.json'
        self.objects[f'{STORE}/{key}'] = manifest
        self.records[tag] = record_bytes({'channel': ri.INSTALL_CHANNEL, 'tag': tag, 'store': STORE, 'manifest': key,
                                  'manifestSha256': hashlib.sha256(manifest).hexdigest(),
                                  'issued': int(time.time())})

    def fetch_record(self, tag):
        return self.records[tag]

    def fetch(self, url, limit):
        self.fetched.append(url)
        return self.objects[url]


def starter(tag, code=b'print("hello")'):
    channel, version = ('test', tag[6:]) if tag.startswith('test-') else ('stable', tag[1:])
    return {RELEASE_FILE: release_file(channel, version), 'community_starter.pyw': code,
            'python/pythonw.exe': b'python runtime', 'python/python313.zip': b'stdlib ' * 1000,
            'lua/client.lua': b'-- client'}


def with_package_inventory(files):
    rows = [{'path': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
            for name, data in files.items()]
    return {**files, 'package-manifest.json': json.dumps({'files': rows}).encode()}


class ReleaseInstalls(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.top = Path(self.temp.name).resolve()  # CI temp paths are 8.3 short names; installs resolve
        self.base = self.top / 'Client Files'
        self.base.mkdir()
        self.store = FakeStore()

    def tearDown(self):
        self.temp.cleanup()

    def install(self, tag, **options):
        return ri.install(self.base, tag, fetch_record=self.store.fetch_record, fetch=self.store.fetch,
                          reserve_bytes=0, **options)

    def test_a_release_is_a_complete_tree_from_the_shared_store(self):
        self.store.publish('v2026.11.29.001', starter('v2026.11.29.001'))
        folder = self.install('v2026.11.29.001')
        self.assertEqual(folder, self.top / 'releases' / 'v2026.11.29.001')
        self.assertEqual((folder / 'python' / 'pythonw.exe').read_bytes(), b'python runtime')
        self.assertEqual(ri.installed(self.base), {'v2026.11.29.001': folder})
        self.assertEqual(len(list((self.top / 'objects').iterdir())), 5)

    def staging_move(self, tag, outcomes, *, platform='win32'):
        # Only the final directory move fails. The object store and selection use real file moves.
        target = self.top / ri.RELEASES / tag
        rename, replace = os.rename, os.replace
        moves = Mock(side_effect=outcomes)

        def move(src, dst):
            if Path(dst) == target:
                moves(src, dst)
            return rename(src, dst)

        def replace_file(src, dst):
            if Path(dst) == target:
                moves(src, dst)
                self.assertNotEqual(platform, 'win32', 'a Windows folder must never replace a competing install')
            return replace(src, dst)

        self.enterContext(patch('sys.platform', platform))
        self.enterContext(patch.object(ri.os, 'rename', move))
        self.enterContext(patch.object(ri.os, 'replace', replace_file))
        sleep = self.enterContext(patch.object(ri.time, 'sleep'))
        return target, moves, sleep

    @staticmethod
    def denied(code=5):
        error = PermissionError('temporary folder denial')
        error.winerror = code
        return error

    def test_temporary_windows_denial_retries_the_same_verified_release(self):
        tag = 'test-v2026.11.30.006'
        files = with_package_inventory(starter(tag))
        self.store.publish(tag, files)
        target, moves, sleep = self.staging_move(tag, [self.denied(), None])
        self.assertEqual(self.switch(tag), target)
        self.assertEqual(ri.selected(self.base), tag)
        self.assertEqual(moves.call_count, 2)
        self.assertEqual(moves.call_args_list[0], moves.call_args_list[1])
        sleep.assert_called_once_with(.05)
        self.assertEqual(len(self.store.fetched), len(files) + 1)
        self.assertTrue(ri._installed_release_is_intact(target, tag))
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_competing_release_during_wait_must_match_every_file(self):
        for index, complete in enumerate((True, False), 1):
            with self.subTest(complete=complete):
                before = ri.selected(self.base)
                tag = f'test-v2026.11.30.00{index}'
                files = with_package_inventory(starter(tag))
                self.store.publish(tag, files)
                target, moves, sleep = self.staging_move(tag, [self.denied()])

                def finish_elsewhere(delay):
                    for name, data in files.items():
                        path = target / name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(data)
                    if not complete:
                        (target / 'lua/client.lua').write_bytes(b'x' * len(files['lua/client.lua']))

                sleep.side_effect = finish_elsewhere
                if complete:
                    self.assertEqual(self.switch(tag), target)
                else:
                    with self.assertRaises(OSError):
                        self.switch(tag)
                    self.assertEqual(ri.selected(self.base), before)
                    self.assertEqual((target / 'lua/client.lua').read_bytes(), b'x' * len(files['lua/client.lua']))
                self.assertEqual(moves.call_count, 1)
                self.assertEqual(list(target.parent.glob('.staging-*')), [])

    def test_lasting_denial_keeps_the_selection_and_removes_only_the_stage(self):
        first, second = 'test-v2026.11.30.005', 'test-v2026.11.30.006'
        for tag in (first, second):
            self.store.publish(tag, starter(tag))
        previous = self.switch(first)
        errors = [self.denied() for _ in range(4)]
        target, moves, sleep = self.staging_move(second, errors)
        with self.assertRaises(PermissionError) as caught:
            self.switch(second)
        self.assertIs(caught.exception, errors[-1])
        self.assertEqual(moves.call_count, 4)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [.05, .1, .2])
        self.assertEqual(ri.selected(self.base), first)
        self.assertEqual(list(target.parent.iterdir()), [previous])

    def test_other_move_errors_do_not_wait(self):
        for index, (platform, code) in enumerate((('linux', 5), ('win32', 32)), 1):
            with self.subTest(platform=platform):
                tag = f'test-v2026.11.30.00{index}'
                self.store.publish(tag, starter(tag))
                error = self.denied(code)
                target, moves, sleep = self.staging_move(tag, [error], platform=platform)
                with self.assertRaises(PermissionError) as caught:
                    self.install(tag)
                self.assertIs(caught.exception, error)
                sleep.assert_not_called()
                self.assertEqual(moves.call_count, 1)
                self.assertEqual(list(target.parent.iterdir()), [])

    def test_a_second_release_downloads_only_what_differs(self):
        self.store.publish('v2026.11.29.001', starter('v2026.11.29.001'))
        self.store.publish('test-v2026.11.30.001', starter('test-v2026.11.30.001', code=b'print("test")'))
        self.install('v2026.11.29.001')
        self.store.fetched.clear()
        test = self.install('test-v2026.11.30.001')
        downloaded = [url for url in self.store.fetched if '/files/' in url]
        self.assertEqual(len(downloaded), 2)  # its RELEASE.json and its changed starter code only
        self.assertEqual((test / 'community_starter.pyw').read_bytes(), b'print("test")')
        shared = (test / 'python' / 'python313.zip').stat()
        if shared.st_nlink > 1:  # hard links share the bytes on NTFS and most Linux volumes
            self.assertEqual(shared.st_ino, (self.top / 'releases/v2026.11.29.001/python/python313.zip').stat().st_ino)

    def test_tampering_is_refused(self):
        self.store.publish('v2026.11.29.001', starter('v2026.11.29.001'))
        bad = dict(json.loads(self.store.records['v2026.11.29.001']), manifestSha256='0' * 64)
        self.store.records['v2026.11.29.001'] = json.dumps(bad).encode()
        with self.assertRaisesRegex(ri.InstallError, 'does not match its GitHub release record'):
            self.install('v2026.11.29.001')
        self.store.publish('v2026.11.29.001', starter('v2026.11.29.001'))
        sha = hashlib.sha256(b'python runtime').hexdigest()
        self.store.objects[f'{STORE}/files/{sha}'] = b'malware runtime'
        with self.assertRaisesRegex(ri.InstallError, 'hash check'):
            self.install('v2026.11.29.001')
        self.assertEqual(ri.installed(self.base), {})

    def test_a_record_for_another_release_or_a_wrong_release_json_is_refused(self):
        self.store.publish('v2026.11.29.001', starter('v2026.11.29.001'))
        self.store.records['v2026.11.29.002'] = self.store.records['v2026.11.29.001']
        with self.assertRaisesRegex(ri.InstallError, 'another release'):
            self.install('v2026.11.29.002')
        self.store.publish('v2026.11.29.003', starter('v2026.11.29.001'))
        with self.assertRaisesRegex(ri.InstallError, 'says it is'):
            self.install('v2026.11.29.003')
        self.assertEqual(list(ri.installed(self.base)), [])

    def test_the_base_starter_chooses_and_a_release_never_redirects(self):
        tag = 'test-v2026.11.30.001'
        self.store.publish(tag, with_package_inventory(starter(tag)))
        folder = self.install('test-v2026.11.30.001')
        self.assertIsNone(ri.chosen_install(self.base))
        ri.select(self.base, 'test-v2026.11.30.001')
        self.assertEqual(ri.chosen_install(self.base), folder)
        self.assertIsNone(ri.chosen_install(folder))  # inside releases/: no loop
        self.assertEqual(ri.selected(folder), 'test-v2026.11.30.001')  # the release sees the same home
        ri.select(folder, None)
        self.assertIsNone(ri.chosen_install(self.base))

    def test_launch_uses_the_release_python(self):
        self.store.publish('v2026.11.29.001', starter('v2026.11.29.001'))
        folder = self.install('v2026.11.29.001')
        calls = []
        ri.launch_install(folder, popen=lambda args, **kw: calls.append((args, kw['cwd'])))
        self.assertEqual(calls, [([str(folder / 'python' / 'pythonw.exe'), str(folder / 'community_starter.pyw')],
                                  str(folder))])

    def test_launch_passes_the_server_identity_to_the_new_process(self):
        self.store.publish('test-v2026.12.01.002', starter('test-v2026.12.01.002'))
        folder = self.install('test-v2026.12.01.002')
        server_id = 'b' * 64
        calls = []
        ri.launch_install(folder, reconnect_server=server_id, popen=lambda args, **kw: calls.append(kw))
        self.assertEqual(calls[0]['env']['PHOENIX_STARTER_RECONNECT_SERVER'], server_id)
        self.assertEqual(calls[0]['cwd'], str(folder))
        self.assertIsNot(calls[0]['env'], os.environ)

    def base_install(self, files):
        """A fresh install from a release ZIP: the files plus their package-manifest.json, nothing stored yet."""
        rows = []
        for name, raw in files.items():
            (self.base / name).parent.mkdir(parents=True, exist_ok=True)
            (self.base / name).write_bytes(raw)
            rows.append({'path': name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
        (self.base / 'package-manifest.json').write_text(json.dumps({'files': rows}))

    def test_a_switch_downloads_only_what_the_install_does_not_have(self):
        # #172: a fresh install's own files are reused, so only the changed file is downloaded.
        self.base_install(starter('test-v2026.11.30.005'))
        newer = starter('test-v2026.11.30.006')
        self.store.publish('test-v2026.11.30.006', newer)
        calls = []
        folder = self.install('test-v2026.11.30.006', progress=lambda done, total: calls.append((done, total)))
        downloaded = [url for url in self.store.fetched if '/files/' in url]
        self.assertEqual(len(downloaded), 1)  # only RELEASE.json differs
        self.assertEqual(calls, [(0, None), (0, 1), (1, 1)])
        self.assertEqual((folder / 'lua/client.lua').read_bytes(), b'-- client')

    def test_a_damaged_local_file_is_downloaded_not_reused(self):
        self.base_install(starter('test-v2026.11.30.005'))
        (self.base / 'lua/client.lua').write_bytes(b'-- edited after install')  # no longer matches its listing
        self.store.publish('test-v2026.11.30.006', starter('test-v2026.11.30.006'))
        folder = self.install('test-v2026.11.30.006')
        downloaded = [url for url in self.store.fetched if '/files/' in url]
        self.assertEqual(len(downloaded), 2)  # RELEASE.json and the damaged client.lua
        self.assertEqual((folder / 'lua/client.lua').read_bytes(), b'-- client')

    def test_damaged_cached_object_is_downloaded_before_switching(self):
        first, newer = 'test-v2026.11.30.005', 'test-v2026.11.30.006'
        self.store.publish(first, starter(first))
        self.install(first)
        expected = starter(newer)['lua/client.lua']
        pin = hashlib.sha256(expected).hexdigest()
        (self.top / 'objects' / pin).write_bytes(b' ' * len(expected))
        self.store.fetched.clear()
        self.store.publish(newer, starter(newer))
        progress = []
        folder = self.install(newer, progress=lambda done, total: progress.append((done, total)))
        self.assertEqual((folder / 'lua/client.lua').read_bytes(), expected)
        self.assertIn(f'{STORE}/files/{pin}', self.store.fetched)
        self.assertEqual(progress, [(0, None), (0, 2), (1, 2), (2, 2)])

    def test_damaged_cached_object_is_repaired_from_the_verified_base(self):
        first, newer = 'test-v2026.11.30.005', 'test-v2026.11.30.006'
        self.base_install(starter(first))
        expected = starter(newer)['lua/client.lua']
        pin = hashlib.sha256(expected).hexdigest()
        objects = self.top / 'objects'
        objects.mkdir()
        (objects / pin).write_bytes(b'short')
        self.store.publish(newer, starter(newer))
        folder = self.install(newer)
        self.assertEqual((folder / 'lua/client.lua').read_bytes(), expected)
        self.assertEqual((objects / pin).read_bytes(), expected)
        self.assertNotIn(f'{STORE}/files/{pin}', self.store.fetched)
        self.assertEqual(len([url for url in self.store.fetched if '/files/' in url]), 1)

    def test_switch_to_an_installed_release_repairs_its_damaged_file(self):
        tag = 'test-v2026.11.30.006'
        payload = starter(tag)
        self.store.publish(tag, payload)
        output = self.switch(tag)
        damaged = output / 'lua/client.lua'
        damaged.write_bytes(b'x' * len(payload['lua/client.lua']))
        unmanaged = output / 'player-settings.json'
        unmanaged.write_bytes(b'settings')
        self.store.fetched.clear()
        self.assertEqual(self.switch(tag), output)
        self.assertEqual(damaged.read_bytes(), payload['lua/client.lua'])
        self.assertEqual(unmanaged.read_bytes(), b'settings')
        expected = hashlib.sha256(payload['lua/client.lua']).hexdigest()
        self.assertEqual([url for url in self.store.fetched if '/files/' in url],
                         [f'{STORE}/files/{expected}'])

    def test_repair_rechecks_a_competing_fix_even_for_a_same_size_change(self):
        tag = 'test-v2026.11.30.006'
        files = with_package_inventory(starter(tag))
        self.store.publish(tag, files)
        folder = self.install(tag)
        for data in (files['lua/client.lua'], b'z' * len(files['lua/client.lua'])):
            with self.subTest(data=data):
                member = folder / 'lua/client.lua'
                member.unlink()
                member.write_bytes(b'x' * len(data))
                # Finish an independent repair after the initial damaged-file scan.
                def repair(count, total):
                    if total is not None:
                        member.write_bytes(data)
                with patch.object(ri, '_replace_link', wraps=ri._replace_link) as replace:
                    self.assertEqual(self.install(tag, progress=repair), folder)
                self.assertEqual(replace.call_count, int(data != files['lua/client.lua']))
                self.assertEqual(member.read_bytes(), files['lua/client.lua'])

    def test_repair_never_selects_a_mix_of_two_releases(self):
        previous, tag = 'test-v2026.11.30.005', 'test-v2026.11.30.006'
        self.store.publish(previous, starter(previous))
        self.switch(previous)
        self.store.publish(tag, with_package_inventory(starter(tag)))
        folder = self.install(tag)
        (folder / 'lua/client.lua').unlink()
        replace = ri._replace_link

        def mixed(source, target):
            replace(source, target)
            other = folder / 'community_starter.pyw'
            other.unlink()
            other.write_bytes(b'other release')

        with patch.object(ri, '_replace_link', side_effect=mixed):
            with self.assertRaises(ri.InstallError):
                self.switch(tag)
        self.assertEqual(ri.selected(self.base), previous)
        self.assertEqual(self.switch(tag), folder)
        self.assertTrue(ri._installed_release_is_intact(folder, tag))

    def test_failed_installed_release_repair_leaves_the_selected_release(self):
        first, second = 'test-v2026.11.30.005', 'test-v2026.11.30.006'
        payload = starter(second, code=b'second release')
        self.store.publish(first, starter(first))
        self.store.publish(second, payload)
        output = self.install(second)
        self.switch(first)
        corrupt = b'x' * len(payload['community_starter.pyw'])
        (output / 'community_starter.pyw').write_bytes(corrupt)
        key = hashlib.sha256(payload['community_starter.pyw']).hexdigest()
        self.store.objects[f'{STORE}/files/{key}'] = corrupt
        with self.assertRaisesRegex(ri.InstallError, 'hash check'):
            self.switch(second)
        self.assertEqual(ri.selected(self.base), first)
        self.assertEqual((output / 'community_starter.pyw').read_bytes(), corrupt)

    def test_healthy_installed_release_can_be_reused_offline(self):
        tag = 'test-v2026.11.30.006'
        self.store.publish(tag, with_package_inventory(starter(tag)))
        output = self.install(tag)
        self.store.records.clear()
        self.store.objects.clear()
        self.assertEqual(self.switch(tag), output)

    def test_the_direct_starter_entry_is_preferred_and_started(self):
        files = dict(starter('test-v2026.11.30.002'), **{'clan_wars_windows.pyw': b'direct'})
        self.store.publish('test-v2026.11.30.002', with_package_inventory(files))
        folder = self.install('test-v2026.11.30.002')
        self.assertEqual(ri.entry_script(folder), folder / 'clan_wars_windows.pyw')
        ri.select(self.base, 'test-v2026.11.30.002')
        (self.base / 'clan_wars_windows.pyw').write_bytes(b'base direct')
        calls = []
        self.assertTrue(ri.start_chosen(self.base, popen=lambda args, **kw: calls.append(args)))
        self.assertEqual(calls, [[str(folder / 'python' / 'pythonw.exe'), str(folder / 'clan_wars_windows.pyw')]])
        self.assertEqual(ri.base_folder(folder), self.base)  # a Direct base is found from inside a release

    def test_start_chosen_falls_back_to_this_starter(self):
        self.assertFalse(ri.start_chosen(self.base, popen=lambda *a, **k: self.fail('nothing chosen')))
        ri.select(self.base, 'test-v2026.11.30.009')  # selected but never installed
        self.assertFalse(ri.start_chosen(self.base, popen=lambda *a, **k: self.fail('not installed')))

    def test_start_chosen_falls_back_until_the_damaged_install_is_repaired(self):
        tag = 'test-v2026.11.30.006'
        files = with_package_inventory(starter(tag))
        self.store.publish(tag, files)
        output = self.switch(tag)
        entry = output / 'community_starter.pyw'
        entry.write_bytes(b'x' * len(files[entry.name]))
        self.assertFalse(ri.start_chosen(self.base, popen=lambda *a, **k: self.fail('damaged release launched')))
        self.assertEqual(ri.selected(self.base), tag)

        self.assertEqual(self.switch(tag), output)
        calls = []
        self.assertTrue(ri.start_chosen(self.base, popen=lambda args, **kw: calls.append(args[-1])))
        self.assertEqual(calls, [str(entry)])

    def test_release_built_starters_skip_the_older_signed_feed(self):
        self.assertFalse(ri.built_as_release(self.base))
        self.store.publish('v2026.11.29.001', starter('v2026.11.29.001'))
        self.assertTrue(ri.built_as_release(self.install('v2026.11.29.001')))
        (self.base / RELEASE_FILE).write_bytes(release_file('stable', '2026.11.29.001'))
        self.assertTrue(ri.built_as_release(self.base))  # a base Starter installed from a release ZIP

    def switch(self, needed):
        def record(tag):
            return self.store.records['latest' if tag == ri.STABLE else tag]
        return ri.switch_release(self.base, needed, fetch_record=record, fetch=self.store.fetch)

    def test_switching_to_test_and_back_to_stable(self):
        (self.base / 'community_starter.pyw').write_bytes(b'base')
        (self.base / RELEASE_FILE).write_bytes(release_file('stable', '2026.11.29.001'))
        self.store.publish('v2026.11.29.001', starter('v2026.11.29.001'))
        self.store.records['latest'] = self.store.records['v2026.11.29.001']
        self.store.publish('test-v2026.11.30.001', starter('test-v2026.11.30.001'))
        folder = self.switch('test-v2026.11.30.001')
        self.assertEqual((folder.name, ri.selected(self.base)), ('test-v2026.11.30.001', 'test-v2026.11.30.001'))
        # Back to stable: the base install already is the newest stable, so nothing is downloaded.
        self.store.fetched.clear()
        self.assertEqual(ri.switch_release(folder, ri.STABLE,
                                           fetch_record=lambda tag: self.store.records['latest'],
                                           fetch=self.store.fetch), self.base.resolve())
        self.assertEqual((self.store.fetched, ri.selected(self.base)), ([], None))

    def test_a_newer_stable_is_installed_beside_the_base(self):
        (self.base / 'community_starter.pyw').write_bytes(b'base')
        (self.base / RELEASE_FILE).write_bytes(release_file('stable', '2026.11.29.001'))
        self.store.publish('v2026.12.01.001', starter('v2026.12.01.001'))
        self.store.records['latest'] = self.store.records['v2026.12.01.001']
        folder = self.switch(ri.STABLE)
        self.assertEqual((folder.name, ri.selected(self.base)), ('v2026.12.01.001', 'v2026.12.01.001'))

    def test_disk_space_is_checked_first(self):
        self.store.publish('v2026.11.29.001', starter('v2026.11.29.001'))
        with self.assertRaisesRegex(ri.InstallError, 'disk space'):
            ri.install(self.base, 'v2026.11.29.001', fetch_record=self.store.fetch_record, fetch=self.store.fetch,
                       reserve_bytes=1 << 62)
        self.assertFalse((self.top / 'releases' / 'v2026.11.29.001').exists())



class ParallelFetchTest(unittest.TestCase):
    """Release files download several at once; large ones one at a time (T3BackEndServer#277)."""

    def test_small_files_run_together_and_large_ones_alone(self):
        import threading
        blobs = {hashlib.sha256(data).hexdigest(): data for data in [b'%d' % n for n in range(12)] + [b'large file']}
        large = hashlib.sha256(b'large file').hexdigest()
        lock, active, peak, order = threading.Lock(), [0], [0], []

        def fetch(url, size):
            sha = url.rsplit('/', 1)[1]
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
                order.append((sha, active[0]))
            time.sleep(0.02)
            with lock:
                active[0] -= 1
            return blobs[sha]

        progress = []
        missing = {sha: len(data) for sha, data in blobs.items()}
        with tempfile.TemporaryDirectory() as folder, patch.object(ri, 'PARALLEL_MAX_FILE', len(b'large file') - 1):
            ri._fetch_objects(missing, 'https://store.example', Path(folder), 'v1', fetch,
                              lambda done, total: progress.append((done, total)))
            for sha, data in blobs.items():
                self.assertEqual((Path(folder) / sha).read_bytes(), data)
        self.assertEqual(peak[0], ri.DOWNLOAD_WORKERS)
        self.assertEqual(order[-1], (large, 1))  # the large file came last, on its own
        self.assertEqual(progress[-1], (len(missing), len(missing)))

    def test_a_bad_file_stops_the_install(self):
        missing = {hashlib.sha256(b'%d' % n).hexdigest(): 1 for n in range(10)}
        with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(ri.InstallError, 'hash check'):
            ri._fetch_objects(missing, 'https://store.example', Path(folder), 'v1', lambda url, size: b'?', None)


if __name__ == '__main__':
    unittest.main()
