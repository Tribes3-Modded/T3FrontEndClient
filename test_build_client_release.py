"""The versioned Starter build: no community maps or credentials, installable by the release installer."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from pathlib import Path

import release_installs as ri
from release_contract import read_release_file, release_file
from tools import build_client_release as bcr

NATIVE = ['Torment', 'DangerousCrossing', 'Drydock', 'Katabatic', 'Wavemist', 'Hollow', 'Raindance', 'Moonrise']
RUNTIME = ['lua/community_maps.lua']


def base_zip(extra=None):
    client = {'python/pythonw.exe': b'python', 'runtime/native.dll': b'native', 'lua/community_maps.lua': b'-- maps',
              'content/Community/Stonehenge/T_Rock.uasset': b'map bytes', 'group-invitation.json': b'{"token":"x"}',
              '.starter-update/previous/x': b'state', 'desktop_launcher.py': b'old = 1\n', 'client.py': b'old = 1\n',
              'lua/snowblind_weather.lua': b'-- retail map runtime', 'lib/dynamic_destination.py': b'old = 1\n',
              'lib/community_maps.py': b'frozen = 1\n',
              'community_transport.py': b'old = 1\n', 'map_sync_contract.py': b'old = 1\n',  # boundary_controls needs these
              'player_names.py': b'old = 1\n',
              **(extra or {})}
    manifest = {'build_id': 'base', 'community_maps': NATIVE + ['Stonehenge2026'],
                'map_runtime': {name: RUNTIME for name in NATIVE + ['Stonehenge2026']},
                'shared_content': {'content/Community/Stonehenge/': ['Stonehenge2026']},
                'files': [{'path': n, 'bytes': len(r), 'sha256': hashlib.sha256(r).hexdigest()} for n, r in client.items()]}
    client['package-manifest.json'] = json.dumps(manifest).encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as bundle:
        bundle.writestr('Start Clan Wars.bat', b'@echo off')
        for name, raw in client.items():
            bundle.writestr('Client Files/' + name, raw)
    return buffer.getvalue()


class BuildClientRelease(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.top = Path(self.temp.name).resolve()
        self.base = self.top / 'base.zip'
        self.base.write_bytes(base_zip())
        self.sha = hashlib.sha256(self.base.read_bytes()).hexdigest()
        # A T3ServerGroup clone whose list differs from the client repository's own copy.
        self.group_repo = self.top / 'T3ServerGroup'
        (self.group_repo / 'servers').mkdir(parents=True)
        group = json.loads((bcr.ROOT / bcr.SERVER_GROUP).read_bytes())
        group['servers'][0]['name'] = 'Atlanta (from T3ServerGroup)'
        self.group_raw = (json.dumps(group, indent=2) + '\n').encode()
        (self.group_repo / bcr.SERVER_GROUP).write_bytes(self.group_raw)
        for args in (['init', '-q'], ['config', 'core.autocrlf', 'false'], ['add', '-A'],
                     ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'list']):
            subprocess.run(['git', '-C', str(self.group_repo), *args], check=True)
        self.group_sha = subprocess.run(['git', '-C', str(self.group_repo), 'rev-parse', 'HEAD'],
                                        capture_output=True, text=True, check=True).stdout.strip()
        self.group = (bcr.server_group_list(self.group_repo, self.group_sha, 'test', branch_check=False),
                      self.group_sha)

    def tearDown(self):
        self.temp.cleanup()

    def build(self, output='out', **options):
        return bcr.build(self.base, self.sha, 'test', '2026.11.30.001', 'a' * 40, 'https://store.example',
                         self.top / output, self.group, now=1796000000, launcher=lambda *a: b'MZ launcher', **options)

    def retail_fixture(self):
        from phoenix_retail_package import LINEUP, WIDGET, WIDGET_FILES

        cook = self.top / 'retail.zip'
        files = {name: b'cooked widget' for name in WIDGET_FILES} | {LINEUP: b'return {}'}
        package = {'format': 1, 'engine': '5.3.2', 'widget': WIDGET, 'menuMap': 'AirArena',
                   'files': [{'path': name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
                             for name, raw in files.items()]}
        with zipfile.ZipFile(cook, 'w') as archive:
            archive.writestr('package.json', json.dumps(package))
            for name, raw in files.items():
                archive.writestr(name, raw)
        pin = hashlib.sha256(cook.read_bytes()).hexdigest()
        return cook, pin, package

    def test_retail_window_build_includes_the_verified_widgets_without_its_map(self):
        cook, pin, package = self.retail_fixture()
        self.build(retail_menu=(cook, pin))
        client = self.top / 'out/client'
        for name in bcr.RETAIL_MENU_SOURCE:
            self.assertTrue((client / name).is_file(), name)
        self.assertEqual(json.loads((client / 'RetailMenu/package.json').read_bytes()), package)
        self.assertFalse((client / 'Menu').exists())
        self.assertEqual(list((client / 'RetailMenu').rglob('*.umap')), [])
        with self.assertRaisesRegex(bcr.ReleaseError, 'build pin'):
            self.build(output='bad-pin', retail_menu=(cook, '0' * 64))

    def test_local_play_bundle_is_in_the_archive_and_signed_install_inventory(self):
        self.base.write_bytes(base_zip({'python/python.exe': b'python', 'local-host/operator/old.py': b'# stale'}))
        self.sha = bcr.file_sha256(self.base)
        expected = {'RELEASE.json': release_file('test', '2026.11.30.001'),
                    'shared-content.json': b'{"format":1,"paths":[]}',
                    'host/package-manifest.json': b'{}', 'host/base-game-manifest.json': b'{}',
                    'operator/direct_service.py': b'# new host', 'operator/local_play_service.py': b''}
        path = self.top / 'local-play.zip'
        bcr.write_zip(path, expected)
        digest = bcr.file_sha256(path)
        with self.assertRaisesRegex(bcr.ReleaseError, 'pinned SHA-256'):
            self.build('bad', local_host=bcr.LocalHostBundle(path, '0' * 64, 'b' * 40))
        self.build(local_host=bcr.LocalHostBundle(path, digest, 'b' * 40))
        out = self.top / 'out'
        record = json.loads((out / 'starter-install.json').read_bytes())
        rows = ri.validate_manifest((out / 'client-manifest.json').read_bytes(), record)
        self.assertEqual({row['path'] for row in rows if row['path'].startswith('local-host/')},
                         {'local-host/' + name for name in expected})
        with zipfile.ZipFile(out / bcr.ARCHIVE['test']) as starter:
            for name, raw in expected.items():
                self.assertEqual(starter.read('Client Files/local-host/' + name), raw)
            info = json.loads(starter.read('Client Files/SOURCE-INFO.json'))
        self.assertEqual(info['local_play'], {'backend_commit': 'b' * 40, 'bundle_sha256': digest})
        self.build('without-new-host')
        self.assertFalse((self.top / 'without-new-host/client/local-host').exists())

    def run_release_command(self, channel='test', more_args=()):
        args = [
            '--base', str(self.base), '--base-sha256', self.sha,
            '--channel', channel, '--version', '2026.11.30.001', '--source-sha', 'a' * 40,
            '--store', 'https://store.example/', '--output', str(self.top / 'out'),
            '--server-group-repo', str(self.group_repo), '--server-group-sha', self.group_sha,
        ]
        clean = {k: v for k, v in os.environ.items()
                 if not k.startswith(('PHOENIX_STARTER_UNREAL', 'PHOENIX_STARTER_RETAIL'))}
        with patch.object(bcr.os, 'environ', clean), patch.object(bcr, 'server_group_list', return_value=self.group_raw), \
             redirect_stdout(io.StringIO()):
            bcr.main([*args, *more_args])

    def test_windows_dev_command_downloads_the_pinned_retail_menu(self):
        menu, digest, package = self.retail_fixture()
        raw = menu.read_bytes()
        with patch.object(bcr, 'DEV_RETAIL_MENU_SHA256', digest), patch.object(bcr, 'DEV_RETAIL_MENU_BYTES', len(raw)), \
             patch.object(bcr, 'urlopen', return_value=io.BytesIO(raw)) as fetch:
            self.run_release_command()
        client = self.top / 'out/client'
        source = json.loads((client / 'SOURCE-INFO.json').read_bytes())
        self.assertEqual(source['retail_menu_archive_sha256'], digest)
        self.assertEqual(json.loads((client / 'RetailMenu/package.json').read_bytes()), package)
        self.assertFalse((client / 'Menu').exists())
        self.assertEqual(fetch.call_args.args[0].full_url, f'https://store.example/files/{digest}')

    def test_retail_menu_download_rejects_wrong_size_or_digest_before_building(self):
        for raw in (b'too short', b'x' * bcr.DEV_RETAIL_MENU_BYTES):
            with self.subTest(size=len(raw)), patch.object(bcr, 'urlopen', return_value=io.BytesIO(raw)), \
                 self.assertRaisesRegex(bcr.ReleaseError, 'pinned size and SHA-256'):
                self.run_release_command()
        self.assertFalse((self.top / 'out').exists())

    def test_explicit_retail_menu_skips_the_download(self):
        menu, digest, _ = self.retail_fixture()
        with patch.object(bcr, 'urlopen') as fetch:
            self.run_release_command(more_args=('--retail-menu-archive', str(menu), '--retail-menu-sha256', digest))
        fetch.assert_not_called()

    def test_stable_command_downloads_the_same_pinned_retail_menu(self):
        menu, digest, package = self.retail_fixture()
        raw = menu.read_bytes()
        with patch.object(bcr, 'DEV_RETAIL_MENU_SHA256', digest), patch.object(bcr, 'DEV_RETAIL_MENU_BYTES', len(raw)), \
             patch.object(bcr, 'urlopen', return_value=io.BytesIO(raw)) as fetch:
            self.run_release_command(channel='stable')
        client = self.top / 'out/client'
        self.assertEqual(json.loads((client / 'SOURCE-INFO.json').read_bytes())['retail_menu_archive_sha256'], digest)
        self.assertEqual(json.loads((client / 'RetailMenu/package.json').read_bytes()), package)
        for name in ('phoenix_unreal_start.py', 'phoenix_retail_start.py', 'phoenix_menu_panels.py'):
            self.assertTrue((client / name).is_file(), name)
        self.assertFalse((client / 'Menu').exists())
        self.assertEqual(fetch.call_args.args[0].full_url, f'https://store.example/files/{digest}')

    def test_a_stable_build_stops_when_the_pinned_retail_menu_cannot_be_had(self):
        with patch.object(bcr, 'urlopen', side_effect=OSError('not found')), \
             self.assertRaisesRegex(bcr.ReleaseError, 'Cannot download the pinned retail Phoenix menu'):
            self.run_release_command(channel='stable')
        self.assertFalse((self.top / 'out').exists())

    def test_server_list_comes_from_the_pinned_server_group_commit(self):
        self.build()
        tree = self.top / 'out' / 'client'
        self.assertEqual((tree / bcr.SERVER_GROUP).read_bytes(), self.group_raw)
        source = json.loads((tree / 'SOURCE-INFO.json').read_bytes())
        self.assertEqual(source['server_group'], {'repository': 'Tribes3-Modded/T3ServerGroup', 'commit': self.group_sha})
        self.assertEqual((tree / 'CREDITS.md').read_bytes(), (bcr.ROOT / 'CREDITS.md').read_bytes())

    def test_server_list_must_be_on_the_channel_branch_and_valid(self):
        with self.assertRaises(bcr.ReleaseError):  # no origin/test to prove the commit is on test
            bcr.server_group_list(self.group_repo, self.group_sha, 'test')
        with self.assertRaises(bcr.ReleaseError):
            bcr.server_group_list(self.group_repo, 'abc', 'test', branch_check=False)
        (self.group_repo / bcr.SERVER_GROUP).write_text('{"not": "a server group"}')
        subprocess.run(['git', '-C', str(self.group_repo), '-c', 'user.name=t', '-c', 'user.email=t@t',
                        'commit', '-qam', 'broken'], check=True)
        broken = subprocess.run(['git', '-C', str(self.group_repo), 'rev-parse', 'HEAD'],
                                capture_output=True, text=True, check=True).stdout.strip()
        with self.assertRaises(ValueError):
            bcr.server_group_list(self.group_repo, broken, 'test', branch_check=False)

    def test_release_has_no_community_maps_credentials_or_state(self):
        report = self.build()
        tree = self.top / 'out' / 'client'
        self.assertFalse((tree / 'content').exists())
        self.assertFalse((tree / 'group-invitation.json').exists())
        self.assertTrue((tree / 'player_key_backup.py').is_file())
        for name in ('Player-Identity.json', 'Phoenix-Rising-Player-Key.json', 'manage-player-key.next'):
            self.assertFalse(bcr.include_base_client_file('profile/' + name))
        self.assertFalse((tree / '.starter-update').exists())
        manifest = json.loads((tree / 'package-manifest.json').read_bytes())
        self.assertEqual(manifest['community_maps'], NATIVE)
        self.assertEqual(manifest['shared_content'], {})
        self.assertNotIn('Stonehenge2026', manifest['map_runtime'])
        self.assertEqual(report['retail_maps'], NATIVE)
        self.assertEqual(read_release_file((tree / 'RELEASE.json').read_bytes())['client'], 'test-v2026.11.30.001')
        for row in manifest['files']:  # the package's own inventory matches every file
            self.assertEqual(hashlib.sha256((tree / row['path']).read_bytes()).hexdigest(), row['sha256'])

    def test_packaged_map_verifier_handles_a_retail_only_archive_and_optional_sound_packs(self):
        stale = b'def inventory(bundle): raise RuntimeError("obsolete verifier")'
        self.base.write_bytes(base_zip({
            'base-game-manifest.json': b'{}',
            'community_maps.py': b'old = 1',
            'verified_file_cache.py': (bcr.ROOT / 'verified_file_cache.py').read_bytes(),
            'map_catalog.py': b'old = 1',
            'compare_map_packages.py': stale,
            'lib/compare_map_packages.py': stale,
        }))
        self.sha = hashlib.sha256(self.base.read_bytes()).hexdigest()
        self.build()
        with zipfile.ZipFile(self.top / 'out' / bcr.ARCHIVE['test']) as archive:
            archive.extractall(self.top / 'extracted')
        tree = self.top / 'extracted' / 'Client Files'
        self.assertFalse((tree / 'content').exists())
        for module in ('community_maps.py', 'compare_map_packages.py'):
            expected = (bcr.ROOT / module).read_bytes()
            for path in (tree / module, tree / 'lib' / module):
                self.assertEqual(path.read_bytes(), expected, str(path))
        script = r'''
import sys
from pathlib import Path
tree = Path(sys.argv[1])
sys.path[:0] = [str(tree), str(tree / 'lib')]
from boundary_controls import override_from_fields
from compare_map_packages import CompatibilityError
from map_catalog import verified_catalog

assert override_from_fields({'grace_s': '5'}, {}) == {'grace_s': 5}
for fields in ({'grace_s': '-1'}, {'flag_rule': 'Return home after a delay'}):
    try:
        override_from_fields(fields, {})
    except ValueError:
        pass
    else:
        raise AssertionError(f'Invalid boundary accepted: {fields}')

baseline = verified_catalog(tree)
assert set(baseline) == set(sys.argv[2:])
sound = tree / 'content/Community/SoundPacks/T2/ENV/Splash.uasset'
sound.parent.mkdir(parents=True)
sound.write_bytes(b'sound pack outside the map inventory')
assert verified_catalog(tree) == baseline
stray = tree / 'content/Extra.uasset'
stray.write_bytes(b'unlisted non-pack content')
try:
    verified_catalog(tree)
except CompatibilityError as exc:
    assert 'differs from the package inventory' in str(exc)
else:
    raise AssertionError('Unlisted non-pack content passed verification')
'''
        subprocess.run([sys.executable, '-I', '-c', script, str(tree), *NATIVE], check=True)

    def test_source_replaces_base_code_and_frozen_parts_stay(self):
        self.build()
        tree = self.top / 'out' / 'client'
        self.assertEqual((tree / 'python/pythonw.exe').read_bytes(), b'python')
        self.assertEqual((tree / 'runtime/native.dll').read_bytes(), b'native')
        self.assertNotEqual((tree / 'desktop_launcher.py').read_bytes(), b'old = 1\n')
        self.assertEqual((tree / 'clan_wars_windows.pyw').read_bytes(),
                         (bcr.ROOT / 'branding/clan_wars_windows.pyw').read_bytes())
        for name in ('release_installs.py', 'release_channel.py', 'sound_packs.py', 'group_connect.py', 'servers/server-group.json',
                     'branding/icons/phoenix_rising_client_v3.ico'):
            self.assertTrue((tree / name).is_file(), name)
        manifest = json.loads((tree / 'package-manifest.json').read_bytes())
        rows = {row['path']: row for row in manifest['files']}
        for name in ('starter_tls.py', 'third_party/certifi/ca-bundle.crt', 'third_party/certifi/LICENSE',
                     'lua/radar_border.png'):
            self.assertEqual((tree / name).read_bytes(), (bcr.ROOT / name).read_bytes())
            self.assertEqual(rows[name]['sha256'], bcr.sha256((bcr.ROOT / name).read_bytes()))

    def test_only_files_the_pipelines_replace_come_from_source(self):
        self.build()
        tree = self.top / 'out' / 'client'
        # All seven fingerprint inputs now come from the paired release contract, not the inherited base.
        pins = json.loads((bcr.ROOT / 'shared-contracts.json').read_bytes())['map_runtime']
        manifest = json.loads((tree / 'package-manifest.json').read_bytes())
        rows = {row['path']: row for row in manifest['files']}
        self.assertEqual(len(pins), 7)
        for name, expected in pins.items():
            self.assertEqual(bcr.sha256((tree / name).read_bytes()), expected)
            self.assertEqual(rows[name]['sha256'], expected)
        # build_direct.py's replacement: lib/dynamic_destination.py comes from the root module.
        self.assertEqual((tree / 'lib/dynamic_destination.py').read_bytes(),
                         (bcr.ROOT / 'dynamic_destination.py').read_bytes())
        self.assertIn(b'DIRECT_BRIDGE_POLICY', (tree / 'lib/dynamic_destination.py').read_bytes())

    def test_every_python_module_of_the_base_ships_at_the_checkout_revision(self):
        """#427: lib/client_support.py shipped at the base's revision, without its crash-safe write."""
        stale = {name: b'stale = 1\n' for name in (
            'lib/client_support.py', 'client_support.py', 'lib/owned_native_session.py', 'lib/local_http_proxy.py',
            'lib/compare_map_packages.py', 'player_profile.py', 'client_preparation.py', 'map_sync.py',
            'release_installs.py', 'sound_packs.py', 'starter_shortcut.py', 'clan_wars.py', 'linux_release.py',
            'ubuntu_menu.py', 'direct_client.py', 'group_connect.py',
            'base_only_module.py')}
        self.base.write_bytes(base_zip(stale))
        self.sha = hashlib.sha256(self.base.read_bytes()).hexdigest()
        self.build()
        tree = self.top / 'out' / 'client'
        rows = {row['path']: row['sha256'] for row in json.loads((tree / 'package-manifest.json').read_bytes())['files']}
        # Crash-safe writes reach the zip (desktop_launcher saves through lib/client_support.save).
        self.assertIn(b'os.fsync', (tree / 'lib/client_support.py').read_bytes())
        self.assertEqual((tree / 'lib/client_support.py').read_bytes(), (bcr.ROOT / 'lib/client_support.py').read_bytes())
        self.assertEqual((tree / 'lib/compare_map_packages.py').read_bytes(),
                         (bcr.ROOT / 'compare_map_packages.py').read_bytes())  # lib/ ships the root module
        self.assertEqual((tree / 'base_only_module.py').read_bytes(), b'stale = 1\n')  # nothing to replace it with
        feed = bcr.UPDATE_CHANNELS[bcr.DIRECT_CHANNEL][1]
        for name in rows:
            if not name.endswith(('.py', '.pyw')) or name in feed:
                continue  # the signed feed's files are packaged by source_payload
            source = bcr.RELEASE_FILES.get(name) or bcr.runtime_source(name)
            if name in bcr.MENU_ONLY or source is None:
                continue
            with self.subTest(name=name):
                raw = (bcr.ROOT / source).read_bytes()
                self.assertEqual((tree / name).read_bytes(), raw)
                self.assertEqual(rows[name], bcr.sha256(raw))
        for name in stale:
            if name != 'base_only_module.py':
                with self.subTest(name=name):
                    self.assertNotEqual((tree / name).read_bytes(), b'stale = 1\n')

    def test_runtime_source_maps_lib_copies_and_leaves_frozen_or_unknown_files(self):
        self.assertEqual(bcr.runtime_source('lib/client_support.py'), 'lib/client_support.py')
        self.assertEqual(bcr.runtime_source('lib/owned_native_session.py'), 'owned_native_session.py')
        self.assertEqual(bcr.runtime_source('direct_network.py'), f'{bcr.DIRECT_SOURCE}/direct_network.py')
        self.assertEqual(bcr.runtime_source('player_profile.py'), 'player_profile.py')
        for name in ('python/Lib/os.py', 'runtime/x.py', 'lua/client.lua', 'base_only_module.py'):
            self.assertIsNone(bcr.runtime_source(name), name)

    def test_no_launcher_exe_unless_asked(self):
        bcr.build(self.base, self.sha, 'test', '2026.11.30.001', 'a' * 40, 'https://store.example',
                  self.top / 'plain', self.group, now=1796000000)
        with zipfile.ZipFile(self.top / 'plain' / 'Phoenix-Rising-Starter-Windows-Dev.zip') as bundle:
            names = bundle.namelist()
        self.assertNotIn('Phoenix Rising.exe', names)
        # A release ZIP's root holds only the opener; everything else is in Client Files/.
        self.assertEqual({n for n in names if '/' not in n}, {'Start Phoenix Rising.bat'})
        self.assertTrue(all(n.startswith('Client Files/') for n in names if '/' in n))

    def test_release_is_branded_phoenix_rising(self):
        self.build()
        tree = self.top / 'out' / 'client'
        with zipfile.ZipFile(self.top / 'out' / 'Phoenix-Rising-Starter-Windows-Dev.zip') as bundle:
            opener = bundle.read('Start Phoenix Rising.bat')
            self.assertNotIn('Start Clan Wars.bat', bundle.namelist())
        self.assertIn(b'clan_wars_windows.pyw', opener)  # still starts the Direct Starter entry
        branding = (tree / 'clan_wars.py').read_text(encoding='utf-8')
        self.assertIn('Phoenix Rising', branding)
        self.assertNotIn('clan-wars.png', branding)  # the v3 icon is no longer overridden
        self.assertIn(b'PhoenixRising.Starter', (tree / 'clan_wars_windows.pyw').read_bytes())

    def test_the_zip_name_says_the_channel(self):
        self.assertEqual(bcr.ARCHIVE['test'], 'Phoenix-Rising-Starter-Windows-Dev.zip')
        stable = bcr.build(self.base, self.sha, 'stable', '2026.12.01.001', 'a' * 40, 'https://store.example',
                           self.top / 'stable', self.group, now=1796000000)
        self.assertTrue((self.top / 'stable' / 'Phoenix-Rising-Starter-Windows.zip').is_file())
        self.assertEqual(stable['tag'], 'v2026.12.01.001')

    def test_test_release_uses_the_pinned_cooked_menu_in_the_ordinary_zip(self):
        menu = self.top / 'playtest.zip'
        with zipfile.ZipFile(menu, 'w') as archive:
            for name in bcr.MENU_FILES:
                archive.writestr(name, b'cooked payload')
            archive.writestr('Dev Starter/Client Files/clan_wars_windows.pyw', b'stale starter')
            archive.writestr('support/launch_playtest.py', b'not part of the menu')
        digest = bcr.file_sha256(menu)
        with self.assertRaisesRegex(bcr.ReleaseError, 'verified Dev menu pin'):
            self.build(output='stale-menu', unreal_menu=(menu, digest))
        with patch.object(bcr, 'DEV_UNREAL_MENU_SHA256', digest):
            self.build(unreal_menu=(menu, digest))
        out = self.top / 'out'
        rows = {row['path']: row for row in json.loads((out / 'client-manifest.json').read_bytes())['files']}
        with zipfile.ZipFile(out / bcr.ARCHIVE['test']) as archive:
            names = set(archive.namelist())
            self.assertIn(b'PHOENIX_STARTER_CLASSIC=1', archive.read('Start Phoenix Rising.bat'))
            launch_files = {'phoenix_unreal_start.py', 'phoenix_menu_panels.py',
                            'owned_native_session.py', 'native_resource_gate.py'}
            for name in bcr.MENU_FILES | launch_files:
                self.assertEqual(rows[name]['sha256'], bcr.sha256(archive.read('Client Files/' + name)))
            self.assertNotIn('Client Files/support/launch_playtest.py', names)
            self.assertIn(b'close_starter_after_menu', archive.read('Client Files/clan_wars_windows.pyw'))
        info = json.loads((out / 'client/SOURCE-INFO.json').read_bytes())
        self.assertEqual(info['unreal_menu_archive_sha256'], digest)
        with patch.object(bcr, 'DEV_UNREAL_MENU_SHA256', '0' * 64), \
             self.assertRaisesRegex(bcr.ReleaseError, 'pinned SHA-256'):
            self.build(output='bad-menu-hash', unreal_menu=(menu, '0' * 64))
        with self.assertRaises(bcr.ReleaseError):
            bcr.build(self.base, self.sha, 'stable', '2026.12.04.007', 'a' * 40, 'https://store.example',
                      self.top / 'bad-stable', self.group, unreal_menu=(menu, digest))

    def earlier_release(self):
        """A built test release carrying the pinned menu, served like GitHub and the content store."""
        menu = self.top / 'playtest.zip'
        with zipfile.ZipFile(menu, 'w') as archive:
            for name in bcr.MENU_FILES:
                archive.writestr(name, b'cooked ' + name.encode())
        digest = bcr.file_sha256(menu)
        with patch.object(bcr, 'DEV_UNREAL_MENU_SHA256', digest):
            self.build(output='earlier', unreal_menu=(menu, digest))
        out = self.top / 'earlier'
        record = (out / 'starter-install.json').read_bytes()
        manifest = (out / 'client-manifest.json').read_bytes()
        objects = {row['sha256']: (out / 'client' / row['path']).read_bytes()
                   for row in json.loads(manifest)['files']}
        tag = 'test-v2026.11.30.001'

        def fetch(url, limit):
            return manifest if url.endswith('clients/windows-starter/2026.11.30.001.json') else objects[url.rsplit('/', 1)[1]]
        return digest, objects, bcr.MenuRelease(tag, lambda wanted: record, fetch)

    def test_a_test_release_can_reuse_the_pinned_menu_of_an_earlier_release(self):
        digest, objects, source = self.earlier_release()
        earlier = {name: (self.top / 'earlier' / 'client' / name).read_bytes() for name in bcr.MENU_FILES}
        with patch.object(bcr, 'DEV_UNREAL_MENU_SHA256', digest):
            self.build(output='reused', unreal_menu=source)
        out = self.top / 'reused'
        with zipfile.ZipFile(out / bcr.ARCHIVE['test']) as archive:
            for name in bcr.MENU_FILES:
                self.assertEqual(archive.read('Client Files/' + name), earlier[name])
            self.assertIn('Client Files/phoenix_unreal_start.py', archive.namelist())
        info = json.loads((out / 'client/SOURCE-INFO.json').read_bytes())
        self.assertEqual(info['unreal_menu_archive_sha256'], digest)
        manifest_sha = json.loads((self.top / 'earlier' / 'starter-install.json').read_bytes())['manifestSha256']
        self.assertEqual(info['unreal_menu_from_release'],
                         {'release': 'test-v2026.11.30.001', 'client_manifest_sha256': manifest_sha})

    def test_menu_reuse_refuses_a_release_with_another_menu(self):
        _, _, source = self.earlier_release()
        with patch.object(bcr, 'DEV_UNREAL_MENU_SHA256', '1' * 64),              self.assertRaisesRegex(bcr.ReleaseError, 'verified Dev menu pin'):
            self.build(output='other-menu', unreal_menu=source)
        with self.assertRaisesRegex(bcr.ReleaseError, 'earlier test release'):
            self.build(output='stable-tag', unreal_menu=bcr.MenuRelease('v2026.11.30.001', source.fetch_record,
                                                                         source.fetch))

    def test_menu_reuse_refuses_tampered_files(self):
        digest, objects, source = self.earlier_release()
        pak = (self.top / 'earlier' / 'client' / bcr.MENU_PAK).read_bytes()
        objects[bcr.sha256(pak)] = b'tampered' + pak[8:]
        with patch.object(bcr, 'DEV_UNREAL_MENU_SHA256', digest),              self.assertRaisesRegex(bcr.ReleaseError, 'failed its hash check'):
            self.build(output='tampered', unreal_menu=source)
        bad_record = bcr.MenuRelease(source.tag, lambda wanted: b'{}', source.fetch)
        with patch.object(bcr, 'DEV_UNREAL_MENU_SHA256', digest),              self.assertRaisesRegex(bcr.ReleaseError, 'Cannot verify'):
            self.build(output='bad-record', unreal_menu=bad_record)

    def test_windows_dev_command_takes_an_earlier_release_for_the_menu(self):
        args = ['--base', str(self.base), '--base-sha256', self.sha, '--channel', 'test', '--version', '2026.11.30.002',
                '--source-sha', 'a' * 40, '--store', 'https://store.example', '--output', str(self.top / 'cli'),
                '--server-group-repo', str(self.group_repo), '--server-group-sha', self.group_sha]
        clean = {k: v for k, v in os.environ.items() if not k.startswith('PHOENIX_STARTER_UNREAL')}
        with patch.object(bcr, 'build', return_value={}) as build, patch.object(bcr, 'server_group_list'),              patch.object(bcr.os, 'environ', clean), redirect_stdout(io.StringIO()):
            bcr.main(args + ['--unreal-menu-from-release', 'test-v2026.12.06.007'])
        self.assertEqual(build.call_args.kwargs['unreal_menu'], bcr.MenuRelease('test-v2026.12.06.007'))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            bcr.main(args + ['--unreal-menu-from-release', 'test-v2026.12.06.007',
                             '--unreal-menu-archive', 'menu.zip', '--unreal-menu-sha256', '0' * 64])

    def test_versioned_base_can_drop_an_older_menu(self):
        original = base_zip({'Menu/retired.dll': b'old', 'phoenix_unreal_start.py': b'old',
                             'phoenix_menu_panels.py': b'old'})
        with zipfile.ZipFile(io.BytesIO(original)) as old, zipfile.ZipFile(self.base, 'w') as new:
            for name in old.namelist():
                new.writestr(bcr.RELEASE_OPENER if name == bcr.OPENER else name, old.read(name))
        self.sha = bcr.file_sha256(self.base)
        read = zipfile.ZipFile.read

        def read_retained(archive, entry, *args):
            name = entry if isinstance(entry, str) else entry.filename
            self.assertNotEqual(name, 'Client Files/Menu/retired.dll')
            return read(archive, entry, *args)

        with patch.object(zipfile.ZipFile, 'read', read_retained):
            report = self.build()
        self.assertGreaterEqual(report['dropped'], 3)
        with zipfile.ZipFile(self.top / 'out' / bcr.ARCHIVE['test']) as archive:
            self.assertNotIn('Client Files/Menu/retired.dll', archive.namelist())
            self.assertNotIn('Client Files/phoenix_unreal_start.py', archive.namelist())
            self.assertNotIn('Client Files/phoenix_menu_panels.py', archive.namelist())

    def test_record_and_manifest_install_with_the_release_installer(self):
        self.build()
        out = self.top / 'out'
        record = (out / 'starter-install.json').read_bytes()
        manifest = (out / 'client-manifest.json').read_bytes()
        rows = json.loads(manifest)['files']
        objects = {row['sha256']: (out / 'client' / row['path']).read_bytes() for row in rows}

        def fetch(url, limit):
            return manifest if url.endswith('clients/windows-starter/2026.11.30.001.json') else objects[url.rsplit('/', 1)[1]]

        home = self.top / 'player' / 'Client Files'
        home.mkdir(parents=True)
        folder = ri.install(home, 'test-v2026.11.30.001', fetch_record=lambda tag: record, fetch=fetch,
                            reserve_bytes=0, )
        self.assertTrue(ri.built_as_release(folder))
        self.assertEqual(ri.entry_script(folder).name, 'clan_wars_windows.pyw')

    def test_full_zip_has_the_launcher_folder_icon_and_checksums(self):
        self.build()
        out = self.top / 'out'
        archive = out / 'Phoenix-Rising-Starter-Windows-Dev.zip'
        with zipfile.ZipFile(archive) as bundle:
            names = set(bundle.namelist())
        self.assertTrue({'Start Phoenix Rising.bat', 'Phoenix Rising.exe', 'Client Files/RELEASE.json'} <= names)
        # Only the opener (and the launcher when asked for) in the root; everything else in Client Files/.
        self.assertEqual({n for n in names if '/' not in n}, {'Start Phoenix Rising.bat', 'Phoenix Rising.exe'})
        self.assertFalse(any(n.startswith('Client Files/content/') for n in names))
        self.assertNotIn(b'\r', (out / 'SHA256SUMS.txt').read_bytes())  # Linux sha256sum -c (T3BackEndServer#216)
        sums = (out / 'SHA256SUMS.txt').read_text()
        self.assertIn(f'{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}', sums)

    def test_a_changed_base_is_refused(self):
        self.base.write_bytes(base_zip({'runtime/native.dll': b'swapped'}))
        with self.assertRaises(bcr.ReleaseError):
            self.build()


if __name__ == '__main__':
    unittest.main()
