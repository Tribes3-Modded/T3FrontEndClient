import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import linux_release as linux
from release_channel import LAUNCH_ENV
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

    def test_settings_identify_the_running_copy_with_newer_releases_installed(self):
        stable = self.install('v2026.12.03.012')
        beta = self.install(self.beta)
        newest = self.install('test-v2026.12.03.013')
        linux.select(self.base, newest)
        self.assertEqual(linux.versions_text(self.base),
                         f'Stable {self.stable} (current) · {stable.name} installed\nBeta {newest.name}')
        self.assertEqual(linux.versions_text(beta),
                         f'Stable {stable.name}\nBeta {self.beta} (current) · {newest.name} installed')
        self.assertEqual(linux.versions_text(newest), f'Stable {stable.name} / Beta {newest.name} (current)')
        self.assertEqual(linux.active_folder(self.base), newest)

    def test_settings_do_not_guess_the_running_tag_from_a_saved_choice(self):
        newer = self.install('v2026.12.03.012')
        linux.select(self.base, newer)
        record = self.base / 'RELEASE.json'
        record.unlink()
        self.assertEqual(linux.versions_text(self.base), f'Stable {newer.name} / Beta not installed')
        record.write_bytes(b'broken')
        self.assertEqual(linux.versions_text(self.base), f'Stable {newer.name} / Beta not installed')

    def test_menu_entry_channel_starts_an_installed_release_for_this_launch_only(self):
        folder = self.install(self.beta)
        self.addCleanup(os.environ.pop, LAUNCH_ENV, None)
        self.assertEqual(linux.shortcut_folder(self.base, 'test'), folder)
        self.assertEqual(os.environ[LAUNCH_ENV], 'test')
        self.assertEqual(linux.active_folder(self.base), self.base)  # the saved release is unchanged
        linux.select(self.base, folder)
        self.assertEqual(linux.shortcut_folder(self.base, 'stable'), self.base)
        self.assertEqual(linux.active_folder(self.base), folder)

    def test_menu_entry_channel_not_installed_starts_the_saved_release(self):
        self.addCleanup(os.environ.pop, LAUNCH_ENV, None)
        os.environ.pop(LAUNCH_ENV, None)
        self.assertIsNone(linux.shortcut_folder(self.base, 'test'))
        self.assertNotIn(LAUNCH_ENV, os.environ)

    def test_two_menu_entries_are_added_once_and_a_deleted_one_stays_deleted(self):
        (self.base / linux.LAUNCHER).write_text('#!/bin/sh\n', encoding='utf-8')
        applications = self.base.parent / 'applications'
        written = linux.write_menu_entries(self.base, applications)
        self.assertEqual(sorted(path.name for path in written), ['phoenix-rising-test.desktop', 'phoenix-rising.desktop'])
        test = (applications / 'phoenix-rising-test.desktop').read_text(encoding='utf-8')
        self.assertIn('Name=Phoenix Rising (Test)\n', test)
        launcher = str(self.base / linux.LAUNCHER).replace('\\', '\\\\\\\\')
        self.assertIn(f'Exec=/bin/sh "{launcher}" --channel test\n', test)
        stable = (applications / 'phoenix-rising.desktop').read_text(encoding='utf-8')
        self.assertIn('--channel stable\n', stable)
        (applications / 'phoenix-rising-test.desktop').unlink()
        self.assertEqual(linux.write_menu_entries(self.base, applications), [])
        self.assertFalse((applications / 'phoenix-rising-test.desktop').exists())

    def test_menu_entries_quote_awkward_install_paths(self):
        self.assertEqual(linux._exec_argument('/home/p q/a$b"c`d%e'), r'"/home/p q/a\\$b\\"c\\`d%%e"')
        self.assertEqual(linux._exec_argument('/x\\y'), r'"/x\\\\y"')
        for bad in ('', '/a\nb'):
            with self.assertRaises(ValueError):
                linux._exec_argument(bad)

    def test_no_menu_entries_for_an_unversioned_install(self):
        (self.base / 'linux-support.json').unlink()
        self.assertEqual(linux.write_menu_entries(self.base, self.base.parent / 'applications'), [])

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

    def test_update_check_stays_on_the_running_channel_and_skips_windows_only_releases(self):
        def release(tag, asset=linux.INSTALL_RECORD):
            return {'tag_name': tag, 'draft': False, 'prerelease': parse_tag(tag)[0] == 'test',
                    'assets': [{'name': asset, 'state': 'uploaded'}]}

        stable_update = 'v2026.12.02.012'
        releases = [release(self.stable), release(stable_update), release('test-v2026.12.02.013'),
                    release('v2026.12.02.014', asset='starter-install.json')]
        self.assertEqual(linux.available_update(self.base, listing=lambda: json.dumps(releases)), stable_update)
        latest = self.install(stable_update)
        self.assertIsNone(linux.available_update(latest, listing=lambda: json.dumps(releases)))
        self.assertEqual(linux.active_folder(self.base), self.base)

    def test_update_and_explicit_channel_switch_report_lookup_failures(self):
        def offline():
            raise OSError('offline')

        with self.assertRaisesRegex(OSError, 'offline'):
            linux.available_update(self.base, listing=offline)
        with self.assertRaisesRegex(InstallError, 'No Linux Starter'):
            linux.available_update(self.base, listing=lambda: '[]')
        with self.assertRaisesRegex(OSError, 'offline'):
            linux.switch_channel(self.base, 'stable', listing=offline, strict=True)
        with self.assertRaisesRegex(InstallError, 'No Linux Starter'):
            linux.switch_channel(self.base, 'stable', listing=lambda: '[]', strict=True)
        self.assertEqual(linux.active_folder(self.base), self.base)

    def test_selected_repair_wins_over_damaged_base_with_same_tag(self):
        beta = self.install(self.beta)
        linux.select(self.base, beta)
        member = self.base / 'client.py'
        member.write_bytes(b'x' * member.stat().st_size)  # Release metadata still matches.
        repaired = self.install(self.stable)
        self.assertNotEqual(repaired, self.base)
        self.assertEqual(linux.active_folder(self.base), beta)  # Staging alone cannot switch.
        linux.select(beta, repaired)
        self.assertEqual(linux.active_folder(beta), repaired)
        self.assertEqual(linux.active_folder(self.base), repaired)
        member.write_bytes(self.stable.encode())
        self.assertEqual(linux.active_folder(self.base), self.base)  # Prefer an intact base.

    def test_damaged_base_and_repair_fall_back_within_the_selected_channel(self):
        previous = self.install('v2026.12.02.009')
        self.install(self.beta)
        (self.base / 'client.py').unlink()
        repaired = self.install(self.stable)
        linux.select(self.base, repaired)
        (repaired / 'client.py').unlink()
        self.assertEqual(linux.active_folder(self.base), previous)

    def test_damaged_selected_base_uses_newest_intact_earlier_copy_without_repair(self):
        self.install('v2026.12.02.007')
        earlier = self.install('v2026.12.02.008')
        damaged = self.install('v2026.12.02.009')
        beta = self.install(self.beta)
        self.install('v2026.12.02.012')  # Staging an update cannot select it.
        linux.select(self.base, self.base)
        saved = linux.store(self.base) / linux.SELECTION
        choice = saved.read_bytes()
        for folder in (damaged, self.base):
            member = folder / 'client.py'
            member.write_bytes(b'x' * member.stat().st_size)
        self.assertEqual(linux.active_folder(self.base), earlier)
        self.assertEqual(linux.active_folder(beta), earlier)
        self.assertEqual(saved.read_bytes(), choice)
        (self.base / 'client.py').write_bytes(self.stable.encode())
        self.assertEqual(linux.active_folder(earlier), self.base)

    def test_missing_base_file_only_falls_back_to_a_complete_same_channel_copy(self):
        earlier = self.install('v2026.12.02.009')
        self.install('test-v2026.12.02.008')
        linux.select(self.base, self.base)
        (self.base / 'client.py').unlink()
        self.assertEqual(linux.active_folder(self.base), earlier)
        (earlier / 'client.py').unlink()
        self.assertEqual(linux.active_folder(self.base), self.base)  # No intact alternative.

    def test_incomplete_same_tag_repair_cannot_select_a_staged_update(self):
        earlier = self.install('v2026.12.02.009')
        beta = self.install(self.beta)
        self.install('v2026.12.02.012')
        linux.select(self.base, self.base)
        saved = linux.store(self.base) / linux.SELECTION
        selection = saved.read_bytes()
        (self.base / 'client.py').unlink()
        repair = self.install(self.stable)
        self.assertEqual(linux.active_folder(self.base), repair)
        (repair / 'client.py').unlink()
        self.assertEqual(linux.active_folder(self.base), earlier)
        self.assertEqual(linux.active_folder(beta), earlier)
        (earlier / 'client.py').unlink()
        self.assertEqual(linux.active_folder(self.base), self.base)
        self.assertEqual(saved.read_bytes(), selection)

    def test_empty_repair_folder_or_missing_base_metadata_cannot_promote_a_newer_tag(self):
        earlier = self.install('v2026.12.02.009')
        self.install('v2026.12.02.012')
        linux.select(self.base, self.base)
        repair = linux.store(self.base) / linux.RELEASES / self.stable
        repair.mkdir()
        self.assertEqual(linux.active_folder(self.base), self.base)
        (self.base / 'client.py').unlink()
        self.assertEqual(linux.active_folder(self.base), earlier)
        (self.base / 'Linux Python.sha256').unlink()
        self.assertEqual(linux.active_folder(self.base), earlier)

    def test_ordinary_base_launch_skips_inventory_without_a_usable_earlier_candidate(self):
        linux.select(self.base, self.base)
        with patch.object(linux, '_installed_release_is_intact', side_effect=AssertionError('unexpected hash')):
            self.assertEqual(linux.active_folder(self.base), self.base)
        self.install('test-v2026.12.02.009')
        self.install('v2026.12.02.012')
        incomplete = self.install('v2026.12.02.008')
        (incomplete / 'package-manifest.json').unlink()
        with patch.object(linux, '_installed_release_is_intact', side_effect=AssertionError('unexpected hash')):
            self.assertEqual(linux.active_folder(self.base), self.base)
        self.install('v2026.12.02.007')
        with patch.object(linux, '_installed_release_is_intact', wraps=linux._installed_release_is_intact) as verify:
            self.assertEqual(linux.active_folder(self.base), self.base)
            verify.assert_called_once_with(self.base, self.stable)
        (linux.store(self.base) / linux.SELECTION).unlink()
        with patch.object(linux, '_installed_release_is_intact', side_effect=AssertionError('unexpected hash')):
            self.assertEqual(linux.active_folder(self.base), self.base)

    def test_corrupt_selected_release_falls_back_to_intact_same_channel(self):
        previous = self.install(self.beta)
        latest = self.install('test-v2026.12.02.012')
        linux.select(self.base, latest)
        (latest / 'client.py').unlink()
        self.assertEqual(linux.active_folder(self.base), previous)
