import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

import linux_release as linux
from release_contract import parse_tag, release_file
from release_installs import InstallError


class LinuxReleaseTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve() / 'Stable install'
        self.stable = 'v2026.12.02.010'
        self.beta = 'test-v2026.12.02.011'
        self.base.mkdir()
        for name, raw in self.payload(self.stable).items():
            (self.base / name).write_bytes(raw)

    @staticmethod
    def payload(tag):
        channel, version = parse_tag(tag)
        files = {
            'RELEASE.json': release_file(channel, version),
            'linux-support.json': json.dumps({'release': tag, 'platform': linux.PLATFORM}).encode(),
            **{name: name.encode() for name in linux.NATIVE_FILES},
            'client.py': tag.encode(),
        }
        manifest = {'files': [
            {'path': path, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
            for path, raw in files.items()
        ]}
        files['package-manifest.json'] = json.dumps(manifest).encode()
        return files

    def install(self, tag, *, client_id=linux.CLIENT_ID, channel=linux.INSTALL_CHANNEL, bad_file=False):
        payload = self.payload(tag)
        rows = [
            {'path': path, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
            for path, raw in payload.items()
        ]
        manifest = json.dumps({'kind': 'client', 'id': client_id,
                               'version': parse_tag(tag)[1], 'files': rows}).encode()
        record = json.dumps({
            'channel': channel, 'tag': tag, 'store': 'https://fixture.example',
            'manifest': 'clients/linux-starter/release.json', 'issued': int(time.time()),
            'manifestSha256': hashlib.sha256(manifest).hexdigest(),
        }).encode()
        objects = {row['sha256']: payload[row['path']] for row in rows}
        self.downloads = []

        def fetch(url, _limit):
            if url.endswith('/release.json'):
                return manifest
            digest = url.rsplit('/', 1)[-1]
            self.downloads.append(digest)
            data = objects[digest]
            if bad_file and data == tag.encode():
                return bytes(len(data))
            return data

        return linux.stage(self.base, tag, fetch_record=lambda _: record, fetch=fetch, reserve_bytes=0)

    def test_switch_reuses_verified_objects_and_uses_one_base_entry(self):
        folder = self.install(self.beta)
        shell_hash = hashlib.sha256((self.base / linux.ENTRY).read_bytes()).hexdigest()
        self.assertNotIn(shell_hash, self.downloads)
        self.assertEqual(linux.active_folder(self.base), self.base)

        linux.select(self.base, folder)
        self.assertEqual(linux.base_folder(folder), self.base)
        self.assertEqual(linux.active_folder(self.base), folder)
        self.assertEqual(linux.active_folder(folder), folder)

        def offline():
            raise OSError('offline')

        restored = linux.switch_channel(folder, 'stable', listing=offline)
        self.assertEqual(restored, self.base)
        linux.select(folder, restored)
        self.assertEqual(linux.active_folder(folder), self.base)

    def test_invalid_platform_or_failed_object_preserves_selection(self):
        with self.assertRaisesRegex(InstallError, 'another release'):
            self.install(self.beta, channel='windows-install-v1')
        with self.assertRaisesRegex(InstallError, 'another client platform'):
            self.install(self.beta, client_id='windows-starter')
        with self.assertRaisesRegex(InstallError, 'failed its hash check'):
            self.install(self.beta, bad_file=True)
        self.assertEqual(linux.active_folder(self.base), self.base)
        self.assertFalse((linux.store(self.base) / linux.RELEASES / self.beta).exists())

    def test_listing_skips_windows_only_releases_and_unpublished_assets(self):
        def release(tag, state='uploaded', asset=linux.INSTALL_RECORD):
            return {'tag_name': tag, 'draft': False, 'prerelease': True,
                    'assets': [{'name': asset, 'state': state}]}

        listing = json.dumps([
            release(self.beta),
            release('test-v2026.12.02.012', 'new'),
            release('test-v2026.12.02.013', asset='starter-install.json'),
        ])
        self.assertEqual(linux.newest_linux_tag('test', listing), self.beta)

    def test_corrupt_selected_release_falls_back_to_intact_same_channel(self):
        previous = self.install(self.beta)
        latest = self.install('test-v2026.12.02.012')
        linux.select(self.base, latest)
        (latest / 'client.py').unlink()
        self.assertEqual(linux.active_folder(self.base), previous)
