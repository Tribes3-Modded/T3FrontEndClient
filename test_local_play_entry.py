"""The Local Play entry in the Starter's left menu (#1085): today's Local Play steps, started from one place."""
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'experimental/direct-hosting/src'))
import direct_client  # noqa: E402
from direct_client import LocalHostSession, local_play_action  # noqa: E402

SOURCE = (HERE / 'experimental/direct-hosting/src/direct_client.py').read_text(encoding='utf-8')


def method(name):
    start = SOURCE.index(f'        def {name}(')
    end = SOURCE.index('\n        def ', start + 1)
    return SOURCE[start:end]


def host(*, client=True, alive=True):
    return SimpleNamespace(client=object() if client else None, thread=SimpleNamespace(is_alive=lambda: alive))


class LocalPlayActionTest(unittest.TestCase):
    def test_what_the_entry_does(self):
        """Guard for local-play-entry: open a running host, wait for one in between, start one when free."""
        self.assertEqual(local_play_action(host(), enabled=False), 'open')
        self.assertEqual(local_play_action(host(client=False), enabled=True), 'wait')  # still starting
        self.assertEqual(local_play_action(host(alive=False), enabled=True), 'wait')  # stopping
        self.assertEqual(local_play_action(SimpleNamespace(client=None, thread=None), enabled=True), 'wait')
        self.assertEqual(local_play_action(None, enabled=True), 'start')
        self.assertEqual(local_play_action(None, enabled=False), 'busy')  # in a lobby or match


class UnavailableReasonTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.package, self.game = self.base / 'package', self.base / 'game'
        self.package.mkdir()
        self.game.mkdir()

    def session(self):
        return LocalHostSession(self.package, self.game, self.base / 'work')

    def complete(self):
        for name in ('local-host/operator/direct_service.py', 'local-host/host/package-manifest.json',
                     'python/python.exe'):
            (self.package / name).parent.mkdir(parents=True, exist_ok=True)
            (self.package / name).write_text('x')

    def test_an_install_without_the_host_says_so(self):
        session = self.session()
        with patch.object(direct_client, 'os', SimpleNamespace(name='nt')):
            self.assertIn('no Local Play host', session.unavailable_reason)
            self.assertFalse(session.available)

    def test_a_complete_install_has_no_reason(self):
        self.complete()
        session = self.session()
        with patch.object(direct_client, 'os', SimpleNamespace(name='nt')):
            self.assertIsNone(session.unavailable_reason)
            self.assertTrue(session.available)

    def test_outside_the_windows_starter_it_says_where_it_runs(self):
        self.complete()
        session = self.session()
        with patch.object(direct_client, 'os', SimpleNamespace(name='posix')):
            self.assertIn('Windows Starter', session.unavailable_reason)


class LocalPlayWiringTest(unittest.TestCase):
    def test_the_entry_sits_under_play_and_is_disabled_with_the_reason(self):
        """Guard for local-play-entry: the entry is always shown; without a host it is disabled and says why."""
        setup = SOURCE[SOURCE.index("gui.local_play_nav = gui.button(gui.sidebar, 'Local Play', lambda: gui.show_panel('localplay')"):]
        setup = setup[:setup.index('gui.local_buttons')]
        self.assertIn('after=gui.lobbies_nav', setup)
        self.assertIn("configure(state='disabled')", setup)
        self.assertIn('text=local_reason', setup)

    def test_todays_button_stays(self):
        self.assertIn("gui.button(gui.play_actions, 'Start local host', gui.toggle_local_host, False)", SOURCE)
        self.assertIn('self.start_local_host()', method('toggle_local_host'))

    def test_the_entry_starts_the_host_and_opens_it_when_ready(self):
        play = method('play_local')
        self.assertLess(play.index('self.refresh_local_controls()'), play.index('local_play_action('))
        self.assertIn('local_play_action(self.local_host, enabled=self.local_play_enabled())', play)
        self.assertIn('self.start_local_host(open_when_ready=True', play)
        self.assertIn('self.open_local_host(', play)
        start = method('start_local_host')
        ready = start[start.index('if open_when_ready:'):start.index("self.status.set('Local host ready.")]
        self.assertIn('self.open_local_host(', ready)
        self.assertIn('self.local_host is not server', ready)  # a host stopped meanwhile is not opened

    def test_a_refused_start_leaves_nothing_waiting(self):
        start = method('start_local_host')
        refused = start[start.index('if not self.run_async(server.start, started):'):]
        self.assertIn('self.local_host = None', refused.split('self.refresh_local_controls()')[0])


if __name__ == '__main__':
    unittest.main()
