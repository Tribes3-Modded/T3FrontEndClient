"""Exercise the explicit paired source check with two tiny checkouts."""

from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


class CheckSourceTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.local, self.peer = self.root / 'local', self.root / 'peer'
        module = b'value = 1\n'
        self.pins = {'shared.py': sha256(module).hexdigest()}
        source = Path(__file__).parent
        self.runtime = json.loads((source / 'shared-contracts.json').read_bytes())['map_runtime']
        for checkout in (self.local, self.peer):
            checkout.mkdir()
            # A real set of Lua pairs with tiny, independent protocol manifests.
            shutil.copyfile(source / 'release_contract.py', checkout / 'release_contract.py')
            for folder in ('runtime-fixes', 'host/lua' if (source / 'host/lua').is_dir() else 'lua'):
                (checkout / folder).mkdir(parents=True)
                for script in (source / folder).glob('*.lua'):
                    shutil.copyfile(script, checkout / folder / script.name)
            (checkout / 'shared.py').write_bytes(module)
            self.write_pins(checkout, self.pins)
        tools = self.local / 'tools'
        tools.mkdir()
        self.checker = tools / 'check_source.py'
        shutil.copyfile(Path(__file__).parent / 'tools/check_source.py', self.checker)

    def write_pins(self, checkout, files):
        contract = {'format': 1, 'files': files, 'map_runtime': self.runtime}
        (checkout / 'shared-contracts.json').write_text(json.dumps(contract), encoding='utf-8')

    def run_checker(self, *args, optimized=False):
        flags = ['-B', '-O'] if optimized else ['-B']
        return subprocess.run([sys.executable, *flags, str(self.checker), *args], capture_output=True,
                              text=True, timeout=15)

    def test_matching_manifests_and_files_pass(self):
        result = self.run_checker('--peer', str(self.peer))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_identical_missing_or_incomplete_inventories_never_disable_validation(self):
        partial = dict(self.runtime)
        del partial['lua/geometry_runtime.lua']
        for fields in ({}, {'map_runtime': None}, {'map_runtime': {}}, {'map_runtime': partial}):
            for checkout in (self.local, self.peer):
                doc = {'format': 1, 'files': self.pins, **fields}
                (checkout / 'shared-contracts.json').write_text(json.dumps(doc), encoding='utf-8')
            for args in ((), ('--peer', str(self.peer))):
                with self.subTest(fields=fields, paired=bool(args)):
                    result = self.run_checker(*args, optimized=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('shared map runtime inventory is incomplete', result.stderr)

    def test_missing_peer_inventory_and_one_sided_script_drift_are_rejected(self):
        path = self.peer / 'shared-contracts.json'
        path.write_text(json.dumps({'format': 1, 'files': self.pins}), encoding='utf-8')
        result = self.run_checker('--peer', str(self.peer), optimized=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Paired map runtime pins differ', result.stderr)
        self.write_pins(self.peer, self.pins)
        for checkout in (self.local, self.peer):
            folder = 'host/lua' if (checkout / 'host').is_dir() else 'lua'
            script = checkout / folder / 'geometry_runtime.lua'
            original = script.read_bytes()
            try:
                script.write_bytes(original + b'-- drift\n')
                args = ('--peer', str(self.peer)) if checkout == self.peer else ()
                result = self.run_checker(*args, optimized=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('geometry_runtime.lua differs from the pinned shared map runtime', result.stderr)
            finally:
                script.write_bytes(original)

    def test_optimized_python_still_validates_local_and_peer_file_hashes(self):
        for checkout, expected in (
            (self.local, 'Update coordinated contract for changed file: shared.py'),
            (self.peer, 'Paired source differs: shared.py'),
        ):
            with self.subTest(checkout=checkout.name):
                module = checkout / 'shared.py'
                original = module.read_bytes()
                try:
                    module.write_bytes(b'value = 2\n')
                    result = self.run_checker('--peer', str(self.peer), optimized=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(expected, result.stderr)
                finally:
                    module.write_bytes(original)

    def test_valid_pair_passes_on_optimized_python(self):
        result = self.run_checker('--peer', str(self.peer), optimized=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_identical_files_cannot_hide_a_different_peer_pin(self):
        self.write_pins(self.peer, {'shared.py': '0' * 64})
        result = self.run_checker('--peer', str(self.peer))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Paired contract pin differs: shared.py', result.stderr)
        local = self.run_checker()
        self.assertEqual(local.returncode, 0, local.stderr)

    def test_peer_path_differences_are_reported_in_both_directions(self):
        self.write_pins(self.peer, {'other.py': '0' * 64})
        result = self.run_checker('--peer', str(self.peer))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing from peer: ['shared.py']", result.stderr)
        self.assertIn("Only in peer: ['other.py']", result.stderr)

    def test_local_and_peer_runtime_edits_cannot_hide_behind_shared_pins(self):
        for checkout in (self.local, self.peer):
            with self.subTest(checkout=checkout.name):
                path = checkout / 'runtime-fixes/flag_projection.lua'
                original = path.read_bytes()
                try:
                    path.write_bytes(b'-- drift\n' + original)
                    args = ('--peer', str(self.peer)) if checkout == self.peer else ()
                    result = self.run_checker(*args, optimized=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('Runtime copies differ:', result.stderr)
                    self.assertIn('flag_projection.lua', result.stderr)
                finally:
                    path.write_bytes(original)

    def test_missing_mirror_and_new_differing_mirror_fail(self):
        lua = self.local / ('host/lua' if (self.local / 'host').exists() else 'lua')
        (lua / 'new.lua').write_bytes(b'live\n')
        (self.local / 'runtime-fixes/new.lua').write_bytes(b'other\n')
        self.assertIn('Runtime copies differ:', self.run_checker().stderr)
        (lua / 'new.lua').write_bytes(b'other\n')
        self.assertEqual(self.run_checker().returncode, 0)
        (lua / 'flag_markers.lua').unlink()
        result = self.run_checker()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('flag_markers.lua', result.stderr)

    def test_factory_body_must_match_in_place_exactly_once(self):
        if (self.local / 'host').exists():
            path, name = 'host/lua/network.lua', 'flag_thrower_guard.lua'
        else:
            path, name = 'lua/client.lua', 'flag_release_handoff.lua'
        script = self.local / path
        original = script.read_bytes()
        module = self.local / 'runtime-fixes' / name
        body = module.read_bytes()
        self.assertEqual(original.count(body), 1)
        updated = b'-- synchronized change\n' + body
        changed = original.replace(body, updated)
        opening = original.split(body, 1)[0].splitlines()[-1]
        adjacent = original.replace(body, opening + b'\n' + body, 1)
        for bad in (changed + b'\n' + body, original + b'\n' + opening + b'\n', adjacent):
            script.write_bytes(bad)
            result = self.run_checker(optimized=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Embedded runtime copy differs:', result.stderr)
            self.assertIn(name, result.stderr)
        script.write_bytes(changed)
        module.write_bytes(updated)
        result = self.run_checker()
        self.assertEqual(result.returncode, 0, result.stderr)

    def _host_peer(self):
        # Starter CI has no backend checkout. Give its peer the host packaging
        # shape while keeping the real pinned map scripts and weather composite.
        from tools.check_source import HOST_FACTORIES, HOST_MIRRORS
        lua = self.peer / 'host/lua'
        fixes = self.peer / 'runtime-fixes'
        shutil.copytree(self.peer / 'lua', lua)
        shutil.copyfile(fixes / 'snowblind_weather_fingerprint.lua', lua / 'snowblind_weather.lua')
        for stem in HOST_MIRRORS:
            path = fixes / (stem + '.lua')
            if not path.exists():
                path.write_bytes(b'return true\n')
            shutil.copyfile(path, lua / path.name)
        blocks = []
        # Include the turret pair even when testing a checker that accidentally omitted it.
        factories = [row for row in HOST_FACTORIES if row[0] != 'base_turrets']
        factories.append(('base_turrets', 'baseKitTurretFactory', 1))
        for stem, factory, gap in factories:
            (fixes / (stem + '.lua')).write_bytes(b'return true\n')
            blocks.append(f'local {factory}=(function()\nreturn true\n' + '\n' * gap + 'end)()\n')
        (lua / 'network.lua').write_bytes(''.join(blocks).encode())
        (fixes / 'edition_2026_turret_pads.lua').write_bytes(b'return true\n')
        (lua / 'legacy_objective_layouts.lua').write_bytes(b' local pads=(function()\nreturn true\n end)()\n')

    def test_turret_factory_cannot_drift_in_host_or_peer(self):
        hosts = [self.peer]
        if (self.local / 'host').exists():
            hosts.append(self.local)
        else:
            self._host_peer()
        for host in hosts:
            args = ('--peer', str(host)) if host == self.peer else ()
            result = self.run_checker(*args, optimized=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            module = host / 'runtime-fixes/base_turrets.lua'
            script = host / 'host/lua/network.lua'
            marker = b'local baseKitTurretFactory=(function()\n'
            self.assertEqual(script.read_bytes().count(marker), 1)
            for path in (module, script):
                with self.subTest(host=host.name, file=path.name):
                    original = path.read_bytes()
                    try:
                        if path == module:
                            path.write_bytes(b'-- drift\n' + original)
                        else:
                            path.write_bytes(original.replace(marker, marker + b'-- drift\n', 1))
                        result = self.run_checker(*args, optimized=True)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn('Embedded runtime copy differs:', result.stderr)
                        self.assertIn('base_turrets.lua', result.stderr)
                    finally:
                        path.write_bytes(original)

    def test_snowblind_original_is_checked_inside_the_composite(self):
        module = self.peer / 'runtime-fixes/snowblind_weather.lua'
        module.write_bytes(module.read_bytes() + b'-- drift\n')
        result = self.run_checker('--peer', str(self.peer))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Embedded runtime copy differs:', result.stderr)
        self.assertIn('snowblind_weather.lua', result.stderr)
