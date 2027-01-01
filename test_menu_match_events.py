"""#1164. A menu run keeps only its own newest trip's events, even if closing the panels fails."""
import hidden_windows  # noqa: F401  Keep Windows tests off the screen.
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import client_preparation
import phoenix_retail_start as retail
from ubuntu_menu import ProtonMenu


class MatchEventsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lobby = self.root / 'lobby'
        self.lobby.mkdir()
        self.events = self.lobby / 'events.txt'
        self.number = 0

    def trip(self, data, *, end_game=None):
        session = self.session
        self.number += 1
        nonce = f'{self.number:032x}'
        session.artifacts = self.root / nonce

        def poll(_):
            if data is not None:
                self.events.write_bytes(data)
            if end_game:
                end_game()
                return True
            (session.exchange / f'match-{nonce}.txt').write_bytes(b'RETURNED')
            return False

        with patch.object(session.stopped, 'wait', side_effect=poll):
            self.assertEqual(session.travel('127.0.0.1:1234', 'same map', self.lobby),
                             'stopped' if end_game else 'finished')

    def menu(self, scenario, *, proton=False, status='terminal', code=3, panel_error=False):
        artifact = self.root / f'{self.number:032x}'
        exchange = artifact / 'exchange'
        exchange.mkdir(parents=True)
        target = artifact / retail.MATCH_EVENTS
        receipt = dict(status=status, exit_code=code)

        def panels(run, command, root, env, folder, *, menu_workdir, retail_session, releases=None):
            self.assertEqual(folder, artifact)
            self.assertEqual(releases is not None, proton)
            self.session = retail_session
            scenario(lambda: run(command, menu_workdir, env, folder / 'native'))
            if panel_error:
                # After supervision, the panel can fail instead of returning the terminal result.
                raise OSError('panel closed')
            return receipt

        bridge = ProtonMenu(self.root, self.root, panels=panels)
        with (patch.object(bridge, 'watch'), patch.object(retail, 'window_commands', return_value=''),
              patch('owned_native_session.run_owned_job', return_value=receipt) as job):
            def launch():
                return retail._start_game(self.root, self.root, '/Game/Menu', self.root, artifact, exchange,
                                          bridge.host if proton else panels)
            if panel_error:
                with self.assertRaisesRegex(OSError, 'panel closed'):
                    launch()
            else:
                self.assertEqual(launch(), (receipt, False))
            job.assert_called_once()
        return target

    def test_guard_return_then_prepare_keeps_the_finished_trip(self):
        def prepare(stop):
            self.trip(b'first')
            self.events.replace(self.lobby / 'events-prev.txt')
            stop()

        for proton in (False, True):
            with self.subTest(proton=proton):
                target = self.menu(prepare, proton=proton)
                self.assertEqual(target.read_bytes() if target.exists() else None, b'first')

    def test_guard_panel_failure_after_active_crash_keeps_only_the_latest_trip(self):
        def crash(stop):
            self.trip(b'first')
            self.events.replace(self.lobby / 'events-prev.txt')
            self.trip(b'second', end_game=stop)
            self.events.write_bytes(b'too late')

        for proton in (False, True):
            with self.subTest(proton=proton):
                self.events.unlink(missing_ok=True)
                target = self.menu(crash, proton=proton, panel_error=True)
                self.assertEqual(target.read_bytes() if target.exists() else None, b'second')

    def test_guard_reused_lobby_does_not_replace_the_snapshot_or_cross_menu_runs(self):
        def returned(stop):
            self.trip(b'x' + b'a' * client_preparation.PREVIOUS_EVENTS_LIMIT)
            self.events.write_bytes(b'other preparation')
            stop()

        first = self.menu(returned)
        second = self.menu(lambda stop: stop())
        self.assertFalse(second.exists())
        self.assertTrue(first.read_bytes() == b'a' * client_preparation.PREVIOUS_EVENTS_LIMIT)

    def test_guard_active_trip_rejects_a_replaced_lobby(self):
        def replaced(stop):
            def before_exit():
                self.lobby.rename(self.root / 'previous')
                self.lobby.mkdir()
                self.events.write_bytes(b'other session')
                stop()

            self.trip(b'our session', end_game=before_exit)

        self.assertFalse(self.menu(replaced).exists())

    def test_guard_unreadable_new_trip_cannot_revive_an_earlier_one(self):
        def unreadable(stop):
            self.trip(b'old')
            self.events.unlink()
            with patch.object(client_preparation, '_previous_events', side_effect=PermissionError):
                self.trip(b'new')
            stop()

        self.assertFalse(self.menu(unreadable).exists())

    def test_guard_preexisting_events_are_never_adopted(self):
        self.events.write_bytes(b'old')
        self.assertFalse(self.menu(lambda stop: self.trip(None, end_game=stop)).exists())

    def test_guard_an_existing_report_cannot_be_replaced(self):
        self.events.write_bytes(b'old')
        target = self.root / 'earlier'
        target.mkdir()
        saved = target / retail.MATCH_EVENTS
        saved.write_bytes(b'keep')
        self.assertFalse(retail.keep_match_events(target, self.lobby))
        self.assertEqual(saved.read_bytes(), b'keep')

    def test_clean_rotation_missing_events_and_owner_restart_leave_no_report(self):
        def rotate(stop):
            self.trip(b'old')
            self.events.unlink()
            self.trip(None, end_game=stop)

        self.assertFalse(self.menu(rotate).exists())
        for status, code in [('terminal', 0), ('cancelled_by_owner_request', 130)]:
            self.events.unlink(missing_ok=True)
            self.assertFalse(self.menu(lambda stop: self.trip(b'clean', end_game=stop),
                                       status=status, code=code, panel_error=True).exists())
