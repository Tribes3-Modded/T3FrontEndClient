import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from phoenix_unreal_start import (HANDOFF, MENU_EXECUTABLE, MENU_PAK,
                                  RECONNECT_SERVER_ENV, close_starter_after_menu)
from release_contract import release_file


class UnrealStarter(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'Client Files'
        self.root.mkdir()
        env = patch.object(os, 'environ', {'LOCALAPPDATA': temp.name})
        env.start()
        self.addCleanup(env.stop)
        for filename in (MENU_EXECUTABLE, MENU_PAK):
            path = self.root / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        (self.root / 'RELEASE.json').write_bytes(release_file('test', '2026.12.04.007'))
        group = self.root / 'servers/server-group.json'
        group.parent.mkdir()
        group.write_bytes((Path(__file__).parent / 'servers/server-group.json').read_bytes())
        self.server_id = next(server['server_id'] for server in json.loads(group.read_bytes())['servers']
                              if server['id'] == 'gameserver01')
        self.signal = None
        self.ready = True
        self.exit_code = 0

    def run_menu(self, command, cwd, env, artifact):
        self.assertEqual(command[0], str(self.root / MENU_EXECUTABLE))
        self.assertEqual(cwd, self.root / 'Menu')
        self.assertIn('-fullscreen', command)
        self.assertFalse(any(arg.startswith(('-windowed', '-ResX=', '-ResY=')) for arg in command))
        self.assertIn(f'-PhoenixStarterHandoff={artifact / "starter-handoff.txt"}', command)
        artifact.mkdir()
        if self.signal is not None:
            (artifact / 'starter-handoff.txt').write_bytes(self.signal)
        (artifact / 'stdout.log').write_bytes(b'PHOENIX_NATIVE_MENU_READY\n' if self.ready else b'')
        return {'status': 'terminal', 'exit_code': self.exit_code}

    def test_connect_continues_to_the_same_starter_release(self):
        self.signal = HANDOFF
        self.assertFalse(close_starter_after_menu(self.root, run=self.run_menu))
        self.assertEqual(os.environ[RECONNECT_SERVER_ENV], self.server_id)
        self.assertFalse(close_starter_after_menu(self.root, run=lambda *args: self.fail('reopened on reconnect')))

    def test_closing_the_visible_menu_exits_without_opening_desktop(self):
        self.assertTrue(close_starter_after_menu(self.root, run=self.run_menu))

    def test_failed_start_or_bad_signal_returns_to_the_desktop(self):
        self.ready = False
        self.assertFalse(close_starter_after_menu(self.root, run=self.run_menu))
        self.exit_code = 1
        self.signal = HANDOFF
        self.assertFalse(close_starter_after_menu(self.root, run=self.run_menu))
        self.exit_code = 0
        self.signal = b'invalid'
        self.assertFalse(close_starter_after_menu(self.root, run=self.run_menu))
        self.assertNotIn(RECONNECT_SERVER_ENV, os.environ)

    def test_classic_option_and_stable_release_skip_the_menu(self):
        with patch.dict(os.environ, {'PHOENIX_STARTER_CLASSIC': '1'}):
            self.assertFalse(close_starter_after_menu(self.root, run=lambda *args: self.fail('opened classic')))
        (self.root / 'RELEASE.json').write_bytes(release_file('stable', '2026.12.04.007'))
        self.assertFalse(close_starter_after_menu(self.root, run=lambda *args: self.fail('opened stable')))


if __name__ == '__main__':
    unittest.main()
