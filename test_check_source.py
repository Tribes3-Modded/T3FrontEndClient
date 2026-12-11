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
        for checkout in (self.local, self.peer):
            checkout.mkdir()
            (checkout / 'shared.py').write_bytes(module)
            self.write_pins(checkout, self.pins)
        tools = self.local / 'tools'
        tools.mkdir()
        self.checker = tools / 'check_source.py'
        shutil.copyfile(Path(__file__).parent / 'tools/check_source.py', self.checker)

    @staticmethod
    def write_pins(checkout, files):
        (checkout / 'shared-contracts.json').write_text(json.dumps({'format': 1, 'files': files}),
                                                        encoding='utf-8')

    def run_checker(self, *args, optimized=False):
        flags = ['-B', '-O'] if optimized else ['-B']
        return subprocess.run([sys.executable, *flags, str(self.checker), *args], capture_output=True,
                              text=True, timeout=15)

    def test_matching_manifests_and_files_pass(self):
        result = self.run_checker('--peer', str(self.peer))
        self.assertEqual(result.returncode, 0, result.stderr)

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
