"""T3BackEndServer#1512: special test logging only in a Starter whose release channel is test."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import client_entry
from release_contract import release_file

ROOT = Path(__file__).resolve().parent
OFF = 'local testLogging=false\n'


class TestLoggingChannelTests(unittest.TestCase):
    def test_guard_only_a_test_channel_starter_turns_on_test_logging(self):
        client = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertEqual(client.count('\n' + OFF), 1)
        self.assertLess(client.index(OFF), client.index('local projectileLaunchVisualFactory=('))
        self.assertEqual(client.count('test_logging=testLogging,'), 2)
        entry = (ROOT / 'client_entry.py').read_text(encoding='utf-8')
        self.assertEqual(entry.count('        template = render_test_logging(template)\n'), 1)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual(client_entry.render_test_logging(client, root), client)
            for channel, on in (('test', True), ('stable', False)):
                (root / 'RELEASE.json').write_bytes(release_file(channel, '2026.12.30.016'))
                rendered = client_entry.render_test_logging(client, root)
                self.assertEqual('\nlocal testLogging=true\n' in rendered, on, channel)
                self.assertEqual(rendered.count('local testLogging='), 1, channel)


if __name__ == '__main__':
    unittest.main()
