"""Start's map check and the match's package check stay cheap per file, and still refuse any change (#1328).

A start on a map with many asset pack files timed out even with a warm digest cache: every file was resolved with
Path.resolve(strict=True), which is slow per file on Windows, and resolved again by the digest cache. These guards
count the work per file instead of timing it."""
from time import time_ns
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from compare_map_packages import CompatibilityError
from map_catalog import verified_catalog
import verified_file_cache
from verified_file_cache import PackageTree, VerifiedFileCache, verify_package

# Big enough that per-file work dwarfs fixed work (one more call per file adds 1,500 against a fixed allowance
# of 200, and the old resolve-per-file code makes over 3,000 realpath calls against a limit of 20), small
# enough that CI builds it in seconds.
FILES = 1_500
LAST = FILES - 1
PACK = 'content/Community/PackShared/'


def write_package(root, count=FILES):
    """Two maps; the first also owns a shared pack of count files spread over count // 250 folders."""
    maps = ['PackMap', 'PlainMap']
    manifest = {'community_maps': maps, 'map_runtime': {name: [] for name in maps},
                'map_definitions': {name: {'label': name, 'asset_group': name, 'level': f'Arena_{name}_P'}
                                    for name in maps},
                'shared_content': {PACK: ['PackMap']}, 'files': []}
    files = {'base-game-manifest.json': b'base'}
    for index in range(count):
        files[f'{PACK}Folder{index // 250}/Asset{index}.uasset'] = b'asset %d' % index
    for name in maps:
        level = f'content/Maps/Community/{name}/Arena_{name}_P'
        for path in (level + '.umap', level + '.uexp', f'content/Community/{name}/Decor.uasset'):
            files[path] = path.encode()
    folders = set()
    for path, data in files.items():
        target = root / path
        if target.parent not in folders:
            target.parent.mkdir(parents=True, exist_ok=True)
            folders.add(target.parent)
        target.write_bytes(data)
        manifest['files'].append({'path': path, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    (root / 'package-manifest.json').write_text(json.dumps(manifest))
    return manifest


class Counted:
    """Counts realpath and stat calls made through os.path and os while active."""

    def __enter__(self):
        self.realpath = self.stat = 0
        real_realpath, real_stat = os.path.realpath, os.stat

        def realpath(*args, **kwargs):
            self.realpath += 1
            return real_realpath(*args, **kwargs)

        def counted_stat(*args, **kwargs):
            self.stat += 1
            return real_stat(*args, **kwargs)
        self._patches = [patch('os.path.realpath', realpath), patch('os.stat', counted_stat)]
        for item in self._patches:
            item.start()
        return self

    def __exit__(self, *exc):
        for item in reversed(self._patches):
            item.stop()


class PackageCheckSpeedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temporary = tempfile.TemporaryDirectory()
        cls.template = Path(cls._temporary.name).resolve() / 'template'
        cls.template.mkdir()
        write_package(cls.template)

    @classmethod
    def tearDownClass(cls):
        cls._temporary.cleanup()

    def setUp(self):
        # A fresh process cache per test, so one test's hashes never answer for another's files. It hashes "a minute
        # after writing", as on a server: files hashed within 2 s of being written are not kept (#1348), and the
        # warm-cache guards must not depend on how long the tests before them took.
        cache = VerifiedFileCache(max_entries=verified_file_cache.MAX_MERGED_HOST_FILES,
                                  wall=lambda: time_ns() + 60_000_000_000)
        patcher = patch.object(verified_file_cache, '_PROCESS_CACHE', cache)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cache = cache
        self.root = self.template

    def copy(self):
        """A private copy for a test that changes files."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve() / 'package'
        shutil.copytree(self.template, root)
        return root

    def test_guard_start_check_does_not_resolve_each_file_with_a_warm_cache(self):
        first = verified_catalog(self.root, only='PackMap')
        with Counted() as counted:
            self.assertEqual(verified_catalog(self.root, only='PackMap'), first)
        self.assertGreaterEqual(self.cache.hits, FILES)
        # resolve() per file was 2 realpath calls per hashed file and 1 per other file: over 2 * FILES here.
        self.assertLess(counted.realpath, 20, 'Start resolves package files one by one again (#1328).')
        # A fresh size stat per file plus the digest cache's 2 identity stats per hashed file; one more call per
        # file would add FILES, far above the fixed 200.
        self.assertLess(counted.stat, 3 * FILES + 200, 'Start does more file system work per file (#1328).')

    def test_guard_match_package_check_does_not_resolve_each_file_with_a_warm_cache(self):
        verify_package(self.root)
        with Counted() as counted:
            verify_package(self.root)
        self.assertLess(counted.realpath, 20, 'The match package check resolves files one by one again (#1328).')
        self.assertLess(counted.stat, 3 * FILES + 200, 'The match package check does more work per file (#1328).')

    def test_guard_start_check_matches_the_full_catalog(self):
        full = verified_catalog(self.root)
        self.assertEqual(verified_catalog(self.root, only='PackMap'), {'PackMap': full['PackMap']})
        self.assertEqual(verified_catalog(self.root, only='PlainMap'), {'PlainMap': full['PlainMap']})

    def test_guard_a_changed_file_still_refuses_with_a_warm_cache(self):
        root = self.copy()
        verified_catalog(root, only='PackMap')
        verify_package(root)
        target = root / PACK / f'Folder{800 // 250}/Asset800.uasset'
        data = target.read_bytes()
        target.write_bytes(b'X' * len(data))
        with self.assertRaisesRegex(CompatibilityError, 'digest mismatch'):
            verified_catalog(root, only='PackMap')
        with self.assertRaisesRegex(ValueError, 'failed verification'):
            verify_package(root)

    def test_guard_a_changed_size_still_refuses(self):
        root = self.copy()
        verified_catalog(root, only='PackMap')
        target = root / 'content/Community/PlainMap/Decor.uasset'
        target.write_bytes(target.read_bytes() + b' and more')
        with self.assertRaisesRegex(CompatibilityError, 'changed content'):
            verified_catalog(root, only='PackMap')
        with self.assertRaisesRegex(ValueError, 'changed package file'):
            verify_package(root)

    def test_guard_an_added_file_still_refuses(self):
        root = self.copy()
        verified_catalog(root, only='PackMap')
        (root / PACK / 'Folder3/Extra.uasset').write_bytes(b'not in the manifest')
        with self.assertRaisesRegex(CompatibilityError, 'differs from the package inventory'):
            verified_catalog(root, only='PackMap')

    def test_guard_a_missing_file_still_refuses(self):
        root = self.copy()
        verified_catalog(root, only='PackMap')
        (root / PACK / f'Folder{LAST // 250}/Asset{LAST}.uasset').unlink()
        with self.assertRaises((CompatibilityError, OSError)):
            verified_catalog(root, only='PackMap')
        with self.assertRaises((ValueError, OSError)):
            verify_package(root)
        (root / 'content/Community/PlainMap/Decor.uasset').unlink()
        with self.assertRaises((CompatibilityError, OSError)):
            verified_catalog(root, only='PackMap')

    @unittest.skipUnless(os.name == 'nt', 'directory junctions are Windows only')
    def test_guard_a_junctioned_content_folder_still_refuses(self):
        root = self.copy()
        folder = root / PACK / f'Folder{LAST // 250}'
        moved = root.parent / 'outside'
        folder.rename(moved)
        subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(folder), str(moved)],
                       check=True, capture_output=True)
        self.assertIsNone(PackageTree(root).member(f'{PACK}Folder{LAST // 250}/Asset{LAST}.uasset'))
        with self.assertRaises((CompatibilityError, OSError)):
            verified_catalog(root, only='PackMap')


class PackageTreeTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / 'Folder').mkdir()
        (self.root / 'Folder/File.bin').write_bytes(b'data')

    def test_member_gives_the_path_resolve_gives(self):
        path, entry = PackageTree(self.root).member('Folder/File.bin')
        self.assertEqual(path, (self.root / 'Folder/File.bin').resolve(strict=True))
        self.assertEqual(entry.name, 'File.bin')

    def test_missing_names_and_folders_are_left_to_resolve(self):
        tree = PackageTree(self.root)
        self.assertIsNone(tree.member('Folder/Missing.bin'))
        self.assertIsNone(tree.member('Folder'))
        self.assertIsNone(tree.member('Folder/File.bin/Deeper'))
        self.assertIsNone(tree.member('Folder/../Folder/File.bin'))

    @unittest.skipIf(os.name == 'nt', 'symbolic links need extra rights on Windows')
    def test_a_link_is_left_to_resolve_and_the_package_check_still_follows_it(self):
        (self.root / 'Link.bin').symlink_to(self.root / 'Folder/File.bin')
        self.assertIsNone(PackageTree(self.root).member('Link.bin'))


if __name__ == '__main__':
    unittest.main()
