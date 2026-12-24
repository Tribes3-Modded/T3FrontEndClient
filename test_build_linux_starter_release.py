import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from release_contract import map_runtime_payload, release_file
from linux_release import INSTALL_CHANNEL, INSTALL_RECORD
from release_installs import decode_record, validate_manifest
from tools.build_linux_starter_release import build, CLIENT_MANIFEST, digest, ENTRY, ROOT, sha, source_package
from tools.build_starter_update import source_payload


class LinuxStarterReleaseTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = 'a' * 40
        self.base = self.root / 'windows.zip'
        self.runtime = self.root / 'runtime.tar.gz'
        self.runtime.write_bytes(b'fixture runtime')
        tag = 'test-v2026.12.02.008'
        files = {
            'RELEASE.json': release_file('test', '2026.12.02.008'),
            'SOURCE-INFO.json': json.dumps({'release': tag, 'source_commits': {'frontend': self.source}}).encode(),
            'bulk_asset_cache.py': b'keep the Windows release gameplay fix',
            'desktop_launcher.py': b'# Older Windows lobby UI',
            'release_channel.py': b'# Older Windows channel detector',
            'release_installs.py': b'# Older Windows installer without install_into',
            'lua/radar_border.png': (ROOT / 'lua/radar_border.png').read_bytes(),
            'Menu/TribesRecovered/Binaries/Win64/TribesRecovered.exe': b'Windows fullscreen menu',
            'Menu/TribesRecovered/Content/Paks/Phoenix-Shared-Armor-01_P.pak': b'Windows cooked armor',
            'local-host/operator/direct_service.py': b'# Windows Local Play service',
            'local-host/host/python/python.exe': b'Windows Python',
        }
        contract = json.loads((ROOT / 'shared-contracts.json').read_bytes())
        self.map_runtime = map_runtime_payload(lambda name: (ROOT / name).read_bytes(), contract['map_runtime'])
        files.update(self.map_runtime)
        manifest = {'files': [{'path': name, 'bytes': len(raw), 'sha256': sha(raw)} for name, raw in files.items()]}
        with ZipFile(self.base, 'w') as archive:
            for name, raw in files.items():
                archive.writestr('Client Files/' + name, raw)
            archive.writestr('Client Files/package-manifest.json', json.dumps(manifest))
            archive.writestr('Start Phoenix Rising.bat', 'Windows opener')

    def build(self, output, **options):
        return build(self.base, digest(self.base), self.runtime, digest(self.runtime), self.source, output, **options)

    def test_build_reuses_the_verified_release_and_has_a_reproducible_linux_entry(self):
        first = self.build(self.root / 'one')
        second = self.build(self.root / 'two')
        self.assertEqual(first.name, 'Phoenix-Rising-Starter-Linux-Dev.run')
        self.assertEqual(digest(first), digest(second))
        with ZipFile(first) as archive:
            self.assertNotIn('Start Phoenix Rising.bat', archive.namelist())
            self.assertIn('player_key_backup.py', archive.namelist())
            self.assertFalse(any(name.startswith('Menu/') for name in archive.namelist()))
            self.assertFalse(any(name.startswith('local-host/') for name in archive.namelist()))
            self.assertIn(b'--ubuntu-native', archive.read(ENTRY))
            self.assertEqual(archive.read('bulk_asset_cache.py'), b'keep the Windows release gameplay fix')
            self.assertEqual(archive.read('lua/radar_border.png'), (ROOT / 'lua/radar_border.png').read_bytes())
            for name, raw in self.map_runtime.items():
                self.assertEqual(archive.read(name), raw)
            support = json.loads(archive.read('linux-support.json'))
            self.assertEqual(support['frontend_source_commit'], self.source)
            self.assertFalse(support['gameplay_qualified'])

    def test_linux_updater_ships_with_its_matching_shared_modules(self):
        installer = self.build(self.root / 'linux')
        with ZipFile(installer) as archive:
            for name in ('desktop_launcher.py', 'release_channel.py', 'release_installs.py', 'starter_tls.py'):
                with self.subTest(name=name):
                    self.assertEqual(archive.read(name), source_payload(ROOT, name))

    def test_content_manifest_matches_every_installer_member_and_preserves_installer_bytes(self):
        created = '2026-12-02T18:13:15Z'
        installer = self.build(self.root / 'linux', created=created, store='https://fixture.example')
        old_output = self.build(self.root / 'installer-only')
        self.assertEqual(digest(installer), digest(old_output))

        raw = installer.with_name(CLIENT_MANIFEST).read_bytes()
        manifest = json.loads(raw)
        self.assertEqual((manifest['id'], manifest['version'], manifest['source_sha'], manifest['created']),
                         ('linux-starter', '2026.12.02.008', self.source, created))
        record = decode_record(installer.with_name(INSTALL_RECORD).read_bytes(), 'test-v2026.12.02.008',
                               now=datetime.fromisoformat(created).timestamp(), install_channel=INSTALL_CHANNEL)
        self.assertEqual(record['manifest'], 'clients/linux-starter/2026.12.02.008.json')
        files = validate_manifest(raw, record, client_id='linux-starter')
        with ZipFile(installer) as archive:
            self.assertEqual({row['path'] for row in files}, set(archive.namelist()))
            self.assertEqual(sum(row['bytes'] for row in files), manifest['total_bytes'])
            for row in files:
                member = archive.read(row['path'])
                self.assertEqual((len(member), sha(member)), (row['bytes'], row['sha256']))

    def test_wrong_frontend_source_or_runtime_digest_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'pinned frontend source'):
            source_package(self.base, 'b' * 40)
        with self.assertRaisesRegex(ValueError, 'pinned SHA-256'):
            build(self.base, digest(self.base), self.runtime, '0' * 64, self.source, self.root / 'output')
