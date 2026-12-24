"""The Starter shows which release and environment it is (T3BackEndServer#190)."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import json
import tempfile
import unittest
from pathlib import Path

import desktop_launcher
from release_contract import release_file


class StarterVersionLabel(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.package = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_releases_name_their_environment(self):
        (self.package / 'package-manifest.json').write_text(json.dumps({'starter_update_revision': 106}))
        (self.package / 'RELEASE.json').write_bytes(release_file('test', '2026.11.30.001'))
        self.assertEqual(desktop_launcher.starter_version(self.package), 'Dev build 2026.11.30.001')
        self.assertLessEqual(len(desktop_launcher.starter_version(self.package)), 29)  # fits the sidebar (#170)
        (self.package / 'RELEASE.json').write_bytes(release_file('stable', '2026.12.01.001'))
        self.assertEqual(desktop_launcher.starter_version(self.package), 'Release 2026.12.01.001')

    def test_older_packages_keep_their_build_number(self):
        (self.package / 'package-manifest.json').write_text(json.dumps({'starter_update_revision': 106}))
        self.assertEqual(desktop_launcher.starter_version(self.package), 'Build r106')


if __name__ == '__main__':
    unittest.main()
