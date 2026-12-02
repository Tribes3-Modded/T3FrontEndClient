"""The Starter works out which code set a server needs (T3BackEndServer#190)."""
import tempfile
import unittest
from pathlib import Path

import code_sets as cs
from release_contract import RELEASE_FILE, release_file

STABLE = {'channel': 'stable', 'version': '2026.11.29.001', 'client': 'v2026.11.29.001'}
TEST = {'channel': 'test', 'version': '2026.11.30.001', 'client': 'test-v2026.11.30.001'}


class CodeSets(unittest.TestCase):
    def test_running_release_reads_release_json(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertIsNone(cs.running_release(root))
            (root / RELEASE_FILE).write_bytes(release_file('test', '2026.11.30.001'))
            self.assertEqual(cs.running_release(root), TEST)
            (root / RELEASE_FILE).write_bytes(b'broken')
            self.assertIsNone(cs.running_release(root))

    def test_server_release_ignores_missing_or_bad_announcements(self):
        self.assertEqual(cs.server_release({'release': TEST}), TEST)
        for caps in (None, {}, {'release': {'channel': 'beta'}}, {'release': dict(TEST, client='v2026.11.30.001')}):
            with self.subTest(caps=caps):
                self.assertIsNone(cs.server_release(caps))

    def test_needed_code_set(self):
        self.assertIsNone(cs.needed_code_set(TEST, TEST))
        self.assertEqual(cs.needed_code_set(STABLE, TEST), 'test-v2026.11.30.001')
        self.assertEqual(cs.needed_code_set(None, TEST), 'test-v2026.11.30.001')
        # A server that announces nothing counts as stable.
        self.assertIsNone(cs.needed_code_set(STABLE, None))
        self.assertIsNone(cs.needed_code_set(None, None))
        self.assertEqual(cs.needed_code_set(TEST, None), cs.STABLE)
        newer = {'channel': 'stable', 'version': '2026.12.01.001', 'client': 'v2026.12.01.001'}
        self.assertEqual(cs.needed_code_set(STABLE, newer), 'v2026.12.01.001')

    def test_describe(self):
        self.assertIsNone(cs.describe(TEST, TEST))
        self.assertEqual(cs.describe(STABLE, TEST),
                         'This server runs the test release 2026.11.30.001; this Starter runs stable 2026.11.29.001.')
        self.assertEqual(cs.describe(TEST, None),
                         'This server runs the stable release; this Starter runs test 2026.11.30.001.')


if __name__ == '__main__':
    unittest.main()
