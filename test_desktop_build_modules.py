"""The desktop Starter build ships the modules its launcher imports for releases and the server group.

The build starts from a verified prepared-client package and then copies an explicit list of modules. The
modules below are imported by the launcher (some lazily, on connect) and exist only in this repository, so
they must be on that list, or a built Starter fails when it connects (T3BackEndServer#190, #205).
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REQUIRED = {'release_contract', 'code_sets', 'release_installs', 'release_channel', 'sound_packs', 'player_identity', 'server_group', 'map_sync',
            'map_sync_contract', 'desktop_launcher', 'community_starter'}


class DesktopBuildModules(unittest.TestCase):
    def test_release_and_server_group_modules_are_shipped(self):
        source = (ROOT / 'build_desktop_client.py').read_text(encoding='utf-8')
        shipped = set(re.findall(r"'([A-Za-z0-9_]+)\.pyw?'", source))
        self.assertEqual(sorted(REQUIRED - shipped), [])
        for name in REQUIRED:
            self.assertTrue((ROOT / f'{name}.py').is_file() or (ROOT / f'{name}.pyw').is_file(), name)

    def test_the_server_group_ships_with_the_starter(self):
        source = (ROOT / 'build_desktop_client.py').read_text(encoding='utf-8')
        self.assertIn("'server-group.json'", source)
        self.assertTrue((ROOT / 'servers' / 'server-group.json').is_file())


if __name__ == '__main__':
    unittest.main()
