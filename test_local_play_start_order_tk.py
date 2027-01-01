"""The real Starter start order with Tk (T3FrontEndClient#1101): Local Play start options meet a free Starter.

Builds a real Desktop on the hidden test desktop; run in CI, not on a PC where someone is playing."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
import time
import tkinter as tk
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'experimental/direct-hosting/src'))
from community_transport import CommunityConnectionError  # noqa: E402
from desktop_launcher import Desktop  # noqa: E402
from direct_client import LocalPlayStartOptions  # noqa: E402
from test_desktop_launcher import FakeGame, FakeLobby  # noqa: E402
from test_tk_cleanup import cleanup_tk_root  # noqa: E402


class OfflineStyleLobby(FakeLobby):
    """Like OfflineLobby, the lobby a Local Play start gets: its capabilities request always fails."""

    def capabilities(self):
        raise CommunityConnectionError('The remote host is unavailable. Local Play is available on this PC.')


class StartOrderTest(unittest.TestCase):
    def build(self, lobby):
        root = tk.Tk()
        root.withdraw()
        root._phoenix_embedded = True
        cleanup_tk_root(self, root)
        seen = []

        class Starter(LocalPlayStartOptions, Desktop):
            def play_local(self, request=None):
                seen.append((request, self.controls_busy))

        app = Starter(root, lobby, lambda _: FakeGame())
        return root, app, seen

    def run_for(self, root, seconds, condition=lambda: False):
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            root.update()
            time.sleep(.01)

    def play_held(self, lobby, *, hold_after_first_job=False):
        root, app, seen = self.build(lobby)
        out = io.StringIO()
        with redirect_stdout(out):
            if hold_after_first_job:
                self.run_for(root, 5, lambda: not app.busy)
                self.assertFalse(app.busy)
            app.hold_start_options({'bots': 12})
            self.run_for(root, 5, lambda: seen)
            self.run_for(root, .5)  # more polls: it must not play twice
        return app, seen, out.getvalue()

    def test_the_old_first_idle_met_a_busy_starter(self):
        """What the Dec 31 runs hit: at the first idle moment the capabilities job still marks the Starter busy."""
        root, app, seen = self.build(FakeLobby())
        root.after_idle(app.play_local, {'bots': 12})
        self.run_for(root, 5, lambda: seen)
        self.assertEqual(seen, [({'bots': 12}, True)])

    def test_after_a_successful_first_job(self):
        """Guard for local-play-start-options: held during the first job, played once when it succeeds."""
        app, seen, log = self.play_held(FakeLobby())
        self.assertEqual(seen, [({'bots': 12}, False)])
        self.assertTrue(app.capabilities_loaded)
        self.assertIn('LOCAL_PLAY|start options|running after the first job|caps=ok', log)

    def test_after_a_failed_first_job(self):
        """Guard for local-play-start-options: the offline lobby's first job fails, and the request still plays."""
        app, seen, log = self.play_held(OfflineStyleLobby())
        self.assertEqual(seen, [({'bots': 12}, False)])
        self.assertFalse(app.capabilities_loaded)
        self.assertIn('LOCAL_PLAY|start options|running after the first job|caps=failed', log)

    def test_held_after_the_first_job_had_finished(self):
        """Guard for local-play-start-options: options held once the Starter is already free play at the next poll."""
        _app, seen, log = self.play_held(OfflineStyleLobby(), hold_after_first_job=True)
        self.assertEqual(seen, [({'bots': 12}, False)])
        self.assertIn('LOCAL_PLAY|start options|running after the first job|caps=failed', log)


if __name__ == '__main__':
    unittest.main()
