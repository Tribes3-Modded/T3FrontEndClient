import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from release_contract import release_file
from tools.build_linux_starter_release import build, digest, ENTRY, sha, source_package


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
        }
        manifest = {'files': [{'path': name, 'bytes': len(raw), 'sha256': sha(raw)} for name, raw in files.items()]}
        with ZipFile(self.base, 'w') as archive:
            for name, raw in files.items():
                archive.writestr('Client Files/' + name, raw)
            archive.writestr('Client Files/package-manifest.json', json.dumps(manifest))
            archive.writestr('Start Phoenix Rising.bat', 'Windows opener')

    def build(self, output):
        return build(self.base, digest(self.base), self.runtime, digest(self.runtime), self.source, output)

    def test_build_reuses_the_verified_release_and_has_a_reproducible_linux_entry(self):
        first = self.build(self.root / 'one')
        second = self.build(self.root / 'two')
        self.assertEqual(first.name, 'Phoenix-Rising-Starter-Linux-Dev.run')
        self.assertEqual(digest(first), digest(second))
        with ZipFile(first) as archive:
            self.assertNotIn('Start Phoenix Rising.bat', archive.namelist())
            self.assertIn(b'--ubuntu-native', archive.read(ENTRY))
            self.assertEqual(archive.read('bulk_asset_cache.py'), b'keep the Windows release gameplay fix')
            support = json.loads(archive.read('linux-support.json'))
            self.assertEqual(support['frontend_source_commit'], self.source)
            self.assertFalse(support['gameplay_qualified'])

    def test_wrong_frontend_source_or_runtime_digest_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'pinned frontend source'):
            source_package(self.base, 'b' * 40)
        with self.assertRaisesRegex(ValueError, 'pinned SHA-256'):
            build(self.base, digest(self.base), self.runtime, '0' * 64, self.source, self.root / 'output')
