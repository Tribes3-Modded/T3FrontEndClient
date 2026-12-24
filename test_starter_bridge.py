"""An old Direct Starter moves itself to the newest stable release, and still opens if it cannot (#179)."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import functools
import hashlib
import json
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import release_installs as ri
import starter_bridge as bridge
from release_contract import RELEASE_FILE, release_file

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'tools'))
import build_starter_update as build  # noqa: E402

STORE = 'https://store.example'
TAG = 'v2026.12.01.001'
OLD_CLIENT = (b"ROOT = None\n\n\ndef main(root=ROOT, *, on_ready=None):\n    return ('old', root, on_ready)\n\n\n"
              b"if __name__=='__main__':main()\n")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


class FakeStore:
    """The GitHub release record and the content store of one stable release."""

    def __init__(self, files):
        rows = [{'path': path, 'bytes': len(raw), 'sha256': sha(raw)} for path, raw in sorted(files.items())]
        manifest = json.dumps({'format': 1, 'kind': 'client', 'id': 'Starter', 'version': TAG[1:], 'files': rows}).encode()
        self.objects = {f'{STORE}/files/{sha(raw)}': raw for raw in files.values()}
        self.objects[f'{STORE}/clients/Starter.json'] = manifest
        self.record = json.dumps({'channel': ri.INSTALL_CHANNEL, 'tag': TAG, 'store': STORE,
                                  'manifest': 'clients/Starter.json', 'manifestSha256': sha(manifest),
                                  'issued': int(time.time())}).encode()
        self.fetched = []

    def fetch_record(self, tag):
        return self.record

    def fetch(self, url, limit):
        self.fetched.append(url)
        return self.objects[url]

    @property
    def switch(self):
        return functools.partial(ri.switch_release, fetch_record=self.fetch_record, fetch=self.fetch)


class OldInstall(unittest.TestCase):
    """An old Starter: <top>/Client Files with a package manifest and no RELEASE.json."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.top = Path(self.temp.name) / 'Clan Wars'
        self.root = self.top / 'Client Files'
        self.kept = b'a file both Starters have'
        files = {'clan_wars_windows.pyw': b'# old entry\n', 'shared.bin': self.kept}
        for name, raw in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes(raw)
        rows = [{'path': name, 'bytes': len(raw), 'sha256': sha(raw)} for name, raw in files.items()]
        (self.root / 'package-manifest.json').write_text(json.dumps({'files': rows}), encoding='utf-8')
        current = {RELEASE_FILE: release_file('stable', TAG[1:]), 'shared.bin': self.kept,
                   'clan_wars_windows.pyw': b'# new entry\n', 'python/pythonw.exe': b'python',
                   'release_installs.py': b'# new module\n'}
        inventory = [{'path': name, 'bytes': len(raw), 'sha256': sha(raw)} for name, raw in current.items()]
        current['package-manifest.json'] = json.dumps({'files': inventory}).encode()
        self.store = FakeStore(current)
        self.events = []
        for patch in (mock.patch.object(bridge.os, 'name', 'nt'), mock.patch.object(bridge.traceback, 'print_exc')):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.temp.cleanup)

    def window(self, root):
        try:
            return bridge.migrate(root, switch=self.store.switch), None
        except Exception as exc:
            return None, str(exc)

    def start(self, **overrides):
        options = {'on_ready': lambda: self.events.append('accepted'), 'window': self.window,
                   'launch': lambda folder: self.events.append(('launch', folder.name)),
                   'failed': lambda reason: self.events.append(('failed', reason))}
        options.update(overrides)
        return bridge.start(self.root, lambda root, on_ready=None: self.events.append('old starter') or 'old', **options)


class Moving(OldInstall):
    def test_first_start_installs_the_stable_release_and_starts_it(self):
        self.assertIsNone(self.start())
        self.assertEqual(self.events, [('launch', TAG), 'accepted'])  # accepted only after the release started
        release = self.top / 'releases' / TAG
        self.assertEqual((release / 'clan_wars_windows.pyw').read_bytes(), b'# new entry\n')
        self.assertEqual(ri.selected(self.root), TAG)
        self.assertEqual((self.root / 'clan_wars_windows.pyw').read_bytes(), b'# old entry\n')  # old files untouched
        self.assertNotIn(f'{STORE}/files/{sha(self.kept)}', self.store.fetched)  # a file already on disk is reused

    def test_later_starts_hand_over_without_downloading(self):
        self.start()
        self.events.clear()
        self.store.fetched.clear()
        self.assertIsNone(self.start(window=lambda root: self.fail('downloaded again')))
        self.assertEqual(self.events, [('launch', TAG), 'accepted'])
        self.assertEqual(self.store.fetched, [])

    def test_a_failed_download_opens_the_old_starter_and_offers_the_page(self):
        self.store.objects.pop(f'{STORE}/files/{sha(b"python")}')
        self.assertEqual(self.start(), 'old')
        self.assertEqual([e if isinstance(e, str) else e[0] for e in self.events], ['failed', 'old starter'])
        self.assertIsNone(ri.selected(self.root))  # nothing half-installed is selected
        self.assertFalse((self.top / 'releases' / TAG).exists())

    def test_a_release_that_will_not_start_falls_back_and_is_not_accepted_by_the_bridge(self):
        def broken(folder):
            raise OSError('cannot start')
        self.assertEqual(self.start(launch=broken), 'old')
        self.assertEqual(self.events, ['old starter'])  # the old Starter accepts the revision itself when it is ready

    def test_an_unexpected_error_still_opens_the_old_starter(self):
        with mock.patch.object(bridge, 'active', side_effect=RuntimeError('boom')):
            self.assertEqual(self.start(), 'old')
        self.assertEqual(self.events, ['old starter'])


class NotAnOldStarter(OldInstall):
    def test_a_versioned_release_runs_as_it_is(self):
        (self.root / RELEASE_FILE).write_bytes(release_file('stable', TAG[1:]))
        self.assertEqual(self.start(window=lambda root: self.fail('moved a release')), 'old')
        self.assertEqual(self.events, ['old starter'])

    def test_other_platforms_run_as_they_are(self):
        with mock.patch.object(bridge.os, 'name', 'posix'):
            self.assertEqual(self.start(window=lambda root: self.fail('moved on Linux')), 'old')


class AfterAFailure(unittest.TestCase):
    def test_yes_opens_the_download_page_and_no_does_not(self):
        opened = []
        bridge.offer_download_page('offline', ask=lambda text: True, browse=opened.append)
        bridge.offer_download_page('offline', ask=lambda text: False, browse=opened.append)
        self.assertEqual(opened, [bridge.DOWNLOAD_PAGE])

    def test_a_broken_dialog_is_not_an_error(self):
        def broken(text):
            raise RuntimeError('no display')
        with mock.patch.object(bridge.traceback, 'print_exc'):
            bridge.offer_download_page('offline', ask=broken, browse=self.fail)


class Embedded(unittest.TestCase):
    def test_modules_the_package_lacks_are_loaded_from_source_in_order(self):
        sources = {'release_installs': 'import release_contract\nVALUE = release_contract.VALUE + 1\n',
                   'release_contract': 'VALUE = 1\n'}
        with mock.patch.dict(sys.modules):
            for name in bridge.EMBEDDED_ORDER:
                sys.modules.pop(name, None)
            bridge.load_embedded(sources, find=lambda name: None)
            self.assertEqual(sys.modules['release_installs'].VALUE, 2)

    def test_modules_the_package_has_are_left_alone(self):
        modules = {}
        bridge.load_embedded({'release_contract': 'raise RuntimeError("not run")'}, modules=modules,
                             find=lambda name: object())
        self.assertEqual(modules, {})

    def test_a_module_that_fails_to_load_is_not_left_half_registered(self):
        modules = {}
        with self.assertRaises(ZeroDivisionError):
            bridge.load_embedded({'release_contract': '1 / 0'}, modules=modules, find=lambda name: None)
        self.assertEqual(modules, {})


class BuildingTheBridge(unittest.TestCase):
    def test_the_published_client_gets_the_bridge_and_keeps_its_own_code(self):
        raw = build.bridged_direct_client(OLD_CLIENT, ROOT)
        self.assertTrue(raw.startswith(OLD_CLIENT[:OLD_CLIENT.index(b"if __name__")].rstrip()))
        self.assertTrue(raw.rstrip().endswith(build.BRIDGE_TAIL))  # run-as-script stays last
        self.assertLess(len(raw), 1024 * 1024)
        raw.decode('ascii')
        namespace = {'__name__': 'direct_client'}
        exec(compile(raw, 'direct_client.py', 'exec'), namespace)  # noqa: S102
        calls = []
        fake = types.SimpleNamespace(start=lambda root, old, on_ready=None: calls.append((root, old('r'))) or 'bridged')
        with mock.patch.dict(sys.modules), mock.patch('types.ModuleType', return_value=fake), \
                mock.patch('builtins.exec'), mock.patch.object(fake, 'load_embedded', create=True):
            self.assertEqual(namespace['main']('root'), 'bridged')
        self.assertEqual(calls, [('root', ('old', 'r', None))])

    def test_the_embedded_sources_are_the_repository_files(self):
        namespace = {'__name__': 'direct_client'}
        exec(compile(build.bridged_direct_client(OLD_CLIENT, ROOT), 'direct_client.py', 'exec'), namespace)  # noqa: S102
        self.assertEqual(namespace['_STARTER_BRIDGE_SOURCE'], (ROOT / 'starter_bridge.py').read_text(encoding='utf-8'))
        self.assertEqual(set(namespace['_STARTER_BRIDGE_EMBEDDED']), set(bridge.EMBEDDED_ORDER))
        for name, source in namespace['_STARTER_BRIDGE_EMBEDDED'].items():
            original = (ROOT / f'{name}.py').read_text(encoding='utf-8')
            if name == 'starter_tls':
                roots = (ROOT / 'third_party/certifi/ca-bundle.crt').read_text(encoding='ascii')
                license_notice = (ROOT / 'third_party/certifi/LICENSE').read_text(encoding='ascii').splitlines()
                original = '\n'.join('# ' + line for line in license_notice) + '\n' + original
                original = original.replace('EMBEDDED_ROOTS = None', 'EMBEDDED_ROOTS = ' + repr(roots), 1)
            self.assertEqual(source, original)

    def test_a_bridge_that_cannot_load_runs_the_old_starter(self):
        raw = build.bridged_direct_client(OLD_CLIENT, ROOT).replace(
            b'_STARTER_BRIDGE_SOURCE = ', b'_STARTER_BRIDGE_SOURCE = "1 / 0" or ', 1)
        namespace = {'__name__': 'direct_client'}
        exec(compile(raw, 'direct_client.py', 'exec'), namespace)  # noqa: S102
        with mock.patch.dict(sys.modules), mock.patch('traceback.print_exc'):
            self.assertEqual(namespace['main']('root'), ('old', 'root', None))

    def test_bridging_twice_or_an_unknown_entry_is_refused(self):
        once = build.bridged_direct_client(OLD_CLIENT, ROOT)
        for raw in (once, b'def start():\n    pass\n'):
            with self.assertRaises(ValueError):
                build.bridged_direct_client(raw, ROOT)

    def test_every_other_published_file_stays_byte_identical(self):
        with tempfile.TemporaryDirectory() as temp:
            other = b'-- unchanged lua\n'
            files = {'direct_client.py': OLD_CLIENT, 'lua/client.lua': other}
            index = {'files': {name: {'bytes': len(raw), 'sha256': sha(raw)} for name, raw in files.items()}}
            for raw in files.values():
                (Path(temp) / f'starter-file-{sha(raw)}.bin').write_bytes(raw)
            result = build.bridge_payloads(index, temp, ROOT)
            self.assertEqual(result['lua/client.lua'], other)
            self.assertIn(build.BRIDGE_MARKER, result['direct_client.py'])
            (Path(temp) / f'starter-file-{sha(other)}.bin').write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError, 'lua/client.lua'):
                build.bridge_payloads(index, temp, ROOT)


if __name__ == '__main__':
    unittest.main()
