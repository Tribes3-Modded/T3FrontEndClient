"""Offline player -> owned events -> Direct session fixtures. No game, sockets or devices."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from community_transport import CommunityError, decode_match_rule_preset
from vehicle_actions import VehicleActions

sys.path.insert(0, str(Path(__file__).resolve().parent / 'experimental/direct-hosting/src'))
from direct_client import DirectClient, DirectGame

READY = b'REMOTE_PAWN_READY|role=client\n'


class VehicleEventsTest(unittest.TestCase):
    def setUp(self):
        # These cases send confirmations back to back to test the renewal itself; the spacing of renewals
        # (vehicle-seat-renewal-once) has its own guards.
        self.enterContext(patch.multiple('vehicle_actions', RENEW_SECONDS=0, RETRY_SECONDS=0))
        self.run_dir = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.file = self.run_dir / 'events.txt'
        self.send = Mock(return_value=True)

    def append(self, data):
        with self.file.open('ab') as stream:
            stream.write(data)

    def test_only_complete_anchored_current_player_actions_in_order(self):
        self.append(READY + b'VEHICLE_ACTION|grav_cycle|0\nVEHICLE_')
        reader = VehicleActions(self.run_dir, self.send)
        self.append(b'ACTION|exit|42\nVEHICLE_ACTION|grav_cycle|0\n' + READY +
                    b'prefix|VEHICLE_ACTION|grav_cycle|0\nVEHICLE_ACTION|grav_cycle|0|junk\n'
                    b'VEHICLE_ACTION|exit|0\nVEHICLE_ACTION|exit|100000000\nVEHICLE_ACTION|exit|01\n'
                    b'VEHICLE_ACTION|assault_tank|1\nVEHICLE_ACTION|unknown|0\n'
                    b'VEHICLE_ACTION|scout_flier|0\r\nVEHICLE_ACTION|exit|99999999')
        reader.poll(lambda: True)
        self.send.assert_called_once_with('scout_flier', 0)
        self.append(b'\nVEHICLE_ACTION|assault_tank|0\n')
        reader.poll(lambda: True)
        reader.poll(lambda: True)
        self.assertEqual(self.send.call_args_list, [call('scout_flier', 0), call('exit', 99999999),
                                                    call('assault_tank', 0)])

    def test_driver_confirmations_share_the_current_grant_and_exact_instance_only(self):
        reader = VehicleActions(self.run_dir, self.send)
        self.append(b'VEHICLE_BOUND|5\n' + READY + b'VEHICLE_BOUND|42\r\nVEHICLE_BOUND|0\n'
                    b'VEHICLE_BOUND|01\nVEHICLE_BOUND|123456789\nVEHICLE_ACTION|bound|42\n'
                    b'VEHICLE_BOUND|42|bad\nVEHICLE_ACTION|exit|42\n')
        reader.poll(lambda: True)
        self.assertEqual(self.send.call_args_list, [call('bound', 42), call('exit', 42)])

    def test_fire_reports_only_closed_local_codes_once_and_never_forwards_them(self):
        relay = VehicleActions(self.run_dir, self.send)
        self.append(b'VEHICLE_ACTION|fire|7\n' + READY +
                    b'VEHICLE_FIRE_STATE|no_hull\r\nVEHICLE_FIRE_STATE|no_hull\n'
                    b'VEHICLE_FIRE_STATE|sent|private\nVEHICLE_FIRE_STATE|accepted\n'
                    b'VEHICLE_FIRE_STATE|private\nVEHICLE_ACTION|fire|8\n')
        with self.assertLogs('vehicle_actions', level='WARNING') as logged:
            relay.poll(lambda: True)
            relay._fire(lambda: True, 7, 0)
            relay.bound = 7
            relay._fire(lambda: False, 7, 0)
            self.append(b'VEHICLE_FIRE_STATE|no_hull\nVEHICLE_FIRE_STATE|armed\n')
            relay.poll(lambda: True)
        self.assertEqual([r.getMessage() for r in logged.records],
                         ['VEHICLE_FIRE|' + code for code in
                          ('not_ready', 'local_no_hull', 'unbound', 'inactive', 'local_armed')])
        self.send.assert_not_called()

    def test_transient_sharing_violation_reads_each_event_once(self):
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|7\nVEHICLE_ACTION|fire|7\n')
        busy = PermissionError()
        busy.winerror = 32
        with self.file.open('rb') as stream, patch.object(Path, 'open', side_effect=[busy, stream]), \
                patch('vehicle_actions._fire_focused', return_value=True):
            self.assertTrue(relay.poll(lambda: True))
            relay.shot.join(2)
        self.assertTrue(relay.poll(lambda: True))
        self.assertEqual(self.send.call_args_list, [call('bound', 7), call('fire', 7)])

    def test_busy_file_retry_preserves_deadline_and_identity(self):
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|7\n')
        relay.poll(lambda: True)
        self.append(b'VEHICLE_ACTION|fire|7\n')
        busy = PermissionError()
        busy.winerror = 33
        clock = SimpleNamespace(now=relay.last_poll + .499)
        clock.monotonic = lambda: clock.now
        clock.sleep = lambda delay: setattr(clock, 'now', clock.now + delay)
        with self.file.open('rb') as stream, patch.object(Path, 'open', side_effect=[busy, stream]), \
                patch('vehicle_actions.time', clock), \
                patch('vehicle_actions._fire_focused', return_value=True):
            self.assertTrue(relay.poll(lambda: True))
            relay.shot.join(2)
        self.assertIn('expired', relay.fire_outcomes)
        self.send.assert_called_once_with('bound', 7)
        replacement = self.run_dir / 'other.txt'
        replacement.write_bytes(self.file.read_bytes() + b'VEHICLE_ACTION|fire|7\n')
        with replacement.open('rb') as stream, patch.object(Path, 'open', side_effect=[busy, stream]):
            with self.assertRaises(ValueError):
                relay.poll(lambda: True)

    def test_persistent_sharing_violation_stops_after_three_waits(self):
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|7\n')
        busy = PermissionError()
        busy.winerror = 32
        with patch.object(Path, 'open', side_effect=busy) as attempt, patch('vehicle_actions.time.sleep') as wait:
            relay.watch(Mock(wait=Mock(side_effect=[False, True])), lambda: True)
        self.assertEqual(attempt.call_count, 4)
        self.assertEqual(wait.call_args_list, [call(.005)] * 3)
        self.assertIn('relay_stopped', relay.fire_outcomes)
        self.send.assert_not_called()

    def test_terminal_read_error_cancels_pending_focus_check(self):
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|7\nVEHICLE_ACTION|fire|7\n')
        entered, release = threading.Event(), threading.Event()

        def focus(*args, **kwargs):
            entered.set()
            return release.wait(3)

        with patch('vehicle_actions._fire_focused', side_effect=focus):
            relay.poll(lambda: True)
            try:
                self.assertTrue(entered.wait(2))
                with patch.object(Path, 'open', side_effect=PermissionError()) as attempt:
                    relay.watch(Mock(wait=Mock(side_effect=[False, True])), lambda: True)
                    attempt.assert_called_once()
            finally:
                release.set()
                relay.shot.join(2)
        self.send.assert_called_once_with('bound', 7)

    def test_fire_stops_safely_during_focus_check_busy_worker_or_read_error(self):
        relay = VehicleActions(self.run_dir, self.send)
        relay.bound = 7
        relay.shot = Mock()
        relay.shot.is_alive.return_value = True
        with self.assertLogs('vehicle_actions', level='WARNING') as logged:
            relay._dispatch(lambda: True, 7, float('inf'))
            with patch('vehicle_actions._fire_focused', return_value=True):
                relay._fire(Mock(side_effect=[True, False]), 7, float('inf'))
            with patch.object(relay, '_read', side_effect=OSError('private path')):
                relay.watch(Mock(wait=Mock(side_effect=[False, True])), lambda: True)
        self.assertEqual([r.getMessage() for r in logged.records],
                         ['VEHICLE_FIRE|' + code for code in ('busy', 'inactive', 'relay_stopped')])
        self.send.assert_not_called()

    def test_fire_requires_exact_current_binding_and_ignores_stale_or_malformed_lines(self):
        focus = self.enterContext(patch('vehicle_actions._fire_focused', return_value=True))
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_ACTION|fire|42\nVEHICLE_BOUND|42\n'
                    b'VEHICLE_ACTION|fire|43\nVEHICLE_ACTION|fire|0\nVEHICLE_ACTION|fire|042\n'
                    b'VEHICLE_ACTION|fire|42|location\nVEHICLE_ACTION|fire|42')
        relay.poll(lambda: True)
        self.assertIsNone(relay.shot)
        self.append(b'\nVEHICLE_ACTION|fire|42\r\n')
        self.assertTrue(relay.poll(lambda: True))
        relay.shot.join(2)
        focus.assert_called_once_with(self.run_dir, retail_session=None)
        self.assertEqual(self.send.call_args_list, [call('bound', 42), call('fire', 42)])
        self.append(b'VEHICLE_ACTION|fire|42\nRECONNECTING_TO_FIXED_SERVER\n' + READY +
                    b'VEHICLE_ACTION|fire|42\nVEHICLE_BOUND|8\nVEHICLE_ACTION|fire|8\nVEHICLE_ACTION|exit|8\n')
        relay.poll(lambda: True)
        self.assertEqual(self.send.call_args_list[2:], [call('bound', 8), call('exit', 8)])

    def test_suspended_reader_drops_aged_shots_including_partial_lines(self):
        clock = self.enterContext(patch('vehicle_actions.time', SimpleNamespace(monotonic=Mock(return_value=10))))
        self.enterContext(patch('vehicle_actions._fire_focused', return_value=True))
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|42\nVEHICLE_ACTION|fire|42\nVEHICLE_ACTION|fire|4')
        clock.monotonic.return_value = 12
        relay.poll(lambda: True)
        relay.shot.join(2)
        self.append(b'2\n')
        relay.poll(lambda: True)
        relay.shot.join(2)
        self.send.assert_called_once_with('bound', 42)
        self.append(b'VEHICLE_ACTION|fire|42\n')
        relay.poll(lambda: True)
        relay.shot.join(2)
        self.send.assert_called_with('fire', 42)

    def test_fresh_shot_does_not_wait_for_a_slow_same_seat_renewal(self):
        clock = self.enterContext(patch('vehicle_actions.time', SimpleNamespace(monotonic=Mock(return_value=10))))
        self.enterContext(patch('vehicle_actions._fire_focused', return_value=True))
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|42\n')
        relay.poll(lambda: True)
        fired = threading.Event()

        def send(action, instance):
            if action == 'bound':
                fired.wait(1)
                clock.monotonic.return_value = 11
            elif action == 'fire':
                fired.set()
            return True

        self.send.side_effect = send
        self.append(b'VEHICLE_ACTION|fire|42\nVEHICLE_BOUND|42\n')
        self.assertTrue(relay.poll(lambda: True))
        relay.shot.join(2)
        self.assertTrue(relay._finish_renewal(wait=True))
        self.assertTrue(fired.is_set())
        self.assertEqual(self.send.call_args_list.count(call('fire', 42)), 1)
        self.assertEqual(self.send.call_args_list.count(call('bound', 42)), 2)

    def test_same_poll_vehicle_change_invalidates_earlier_shot(self):
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|42\nVEHICLE_ACTION|fire|42\n'
                    b'VEHICLE_BOUND|17\nVEHICLE_BOUND|42\n')
        with patch('vehicle_actions._fire_focused', return_value=True):
            self.assertTrue(relay.poll(lambda: True))
            if relay.shot:
                relay.shot.join(2)
        self.assertEqual(self.send.call_args_list, [call('bound', 42), call('bound', 17), call('bound', 42)])

    def test_focus_check_cannot_carry_fire_into_a_new_ride_of_the_same_vehicle(self):
        self.enterContext(patch('vehicle_actions.time', SimpleNamespace(monotonic=lambda: 10)))
        for boundary in (b'JOIN_REQUESTED\n' + READY, b'VEHICLE_ACTION|exit|42\n',
                         b'VEHICLE_BOUND|17\n', b''):
            with self.subTest(boundary=boundary):
                self.send.reset_mock()
                relay = VehicleActions(self.run_dir, self.send)
                self.append(READY + b'VEHICLE_BOUND|42\nVEHICLE_ACTION|fire|42\n')
                entered, release = threading.Event(), threading.Event()

                def focus(*args, **kwargs):
                    entered.set()
                    return release.wait(3)

                with patch('vehicle_actions._fire_focused', side_effect=focus):
                    try:
                        self.assertTrue(relay.poll(lambda: True))
                        self.assertTrue(entered.wait(2))
                        self.append(boundary + b'VEHICLE_BOUND|42\n')
                        self.assertTrue(relay.poll(lambda: True))
                    finally:
                        release.set()
                        relay.shot.join(2)
                        relay._finish_renewal(wait=True)
                self.assertEqual(self.send.call_args_list.count(call('fire', 42)), int(not boundary))
                with patch('vehicle_actions._fire_focused', return_value=True):
                    self.append(b'VEHICLE_ACTION|fire|42\n')
                    self.assertTrue(relay.poll(lambda: True))
                    relay.shot.join(2)
                self.assertEqual(self.send.call_args_list.count(call('fire', 42)), 1 + int(not boundary))

    def test_late_renewal_cannot_restore_a_reset_seat(self):
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|42\n')
        relay.poll(lambda: True)
        started, release = threading.Event(), threading.Event()

        def renew(action, instance):
            started.set()
            release.wait(2)
            return True

        self.send.side_effect = renew
        try:
            self.append(b'VEHICLE_BOUND|42\n')
            self.assertTrue(relay.poll(lambda: True))
            self.assertTrue(started.wait(1))
            self.append(b'JOIN_REQUESTED\n' + READY + b'VEHICLE_ACTION|fire|42\n')
            self.assertTrue(relay.poll(lambda: True))
            self.assertEqual((relay.bound, relay.confirmed), (0, 0))
        finally:
            release.set()
            self.send.side_effect = None
        self.append(b'VEHICLE_BOUND|17\n')
        self.assertTrue(relay.poll(lambda: True))
        self.assertEqual((relay.bound, relay.confirmed), (17, 17))
        self.assertIsNone(relay.shot)
        self.assertEqual(self.send.call_args_list, [call('bound', 42), call('bound', 42), call('bound', 17)])

    def test_failed_renewal_drops_confirmation_and_rejection_stops_reader(self):
        for result in (False, None, OSError('disconnected')):
            with self.subTest(result=result):
                relay = VehicleActions(self.run_dir, self.send)
                self.send.side_effect = [True, result]
                self.append(READY + b'VEHICLE_BOUND|42\n')
                self.assertTrue(relay.poll(lambda: True))
                self.append(b'VEHICLE_BOUND|42\n')
                self.assertTrue(relay.poll(lambda: True))
                relay.renewal.join(2)
                self.assertFalse(relay.renewal.is_alive())
                self.assertEqual(relay.poll(lambda: True), result is None)
                self.assertEqual(relay.confirmed, 0)

    def test_renewal_thread_start_failure_preserves_ordered_exit(self):
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|42\n')
        relay.poll(lambda: True)
        self.append(b'VEHICLE_BOUND|42\n')
        with patch('vehicle_actions.threading.Thread.start', side_effect=RuntimeError('unavailable')):
            self.assertTrue(relay.poll(lambda: True))
        self.append(b'VEHICLE_ACTION|exit|42\n')
        self.assertTrue(relay.poll(lambda: True))
        self.assertEqual(self.send.call_args_list, [call('bound', 42), call('bound', 42), call('exit', 42)])

    def test_unconfirmed_bind_cannot_be_treated_as_a_renewal(self):
        relay = VehicleActions(self.run_dir, self.send)
        self.enterContext(patch('vehicle_actions._fire_focused', return_value=True))
        self.send.return_value = None
        self.append(READY + b'VEHICLE_BOUND|42\n')
        relay.poll(lambda: True)
        self.send.return_value = True
        self.append(b'VEHICLE_BOUND|42\nVEHICLE_ACTION|fire|42\n')
        with patch.object(relay, '_dispatch', wraps=relay._dispatch) as dispatch:
            def send(action, instance):
                if action == 'bound':
                    dispatch.assert_not_called()
                return True

            self.send.side_effect = send
            self.assertTrue(relay.poll(lambda: True))
        relay.shot.join(2)
        self.assertEqual(self.send.call_args_list, [call('bound', 42), call('bound', 42), call('fire', 42)])

    def test_slow_fire_never_queues_or_blocks_a_bound_and_exit(self):
        self.enterContext(patch('vehicle_actions._fire_focused', return_value=True))
        entered, done = threading.Event(), threading.Event()
        def send(action, instance):
            if action == 'fire':
                entered.set()
                done.wait(3)
            return True
        self.send.side_effect = send
        relay = VehicleActions(self.run_dir, self.send)
        try:
            self.append(READY + b'VEHICLE_BOUND|12\nVEHICLE_ACTION|fire|12\n')
            relay.poll(lambda: True)
            self.assertTrue(entered.wait(1))
            self.append(b'VEHICLE_ACTION|fire|12\n')
            relay.poll(lambda: True)
            self.append(b'VEHICLE_BOUND|12\nVEHICLE_ACTION|exit|12\n')
            self.assertTrue(relay.poll(lambda: True))
            self.assertTrue(relay.shot.is_alive())
            self.assertEqual(self.send.call_args_list, [call('bound', 12), call('fire', 12),
                                                        call('bound', 12), call('exit', 12)])
        finally:
            done.set()
            if relay.shot:
                relay.shot.join(2)

    # FIX(grav-cycle-gun) backend #926: the Grav Cycle's release follows the press it ends and is never dropped as busy.
    def test_guard_a_release_waits_for_the_press_in_flight_and_is_never_dropped(self):
        self.enterContext(patch('vehicle_actions._fire_focused', return_value=True))
        entered, done = threading.Event(), threading.Event()
        def send(action, instance):
            if action == 'fire':
                entered.set()
                done.wait(3)
            return True
        self.send.side_effect = send
        relay = VehicleActions(self.run_dir, self.send)
        try:
            self.append(READY + b'VEHICLE_BOUND|12\nVEHICLE_ACTION|fire|12\n')
            relay.poll(lambda: True)
            self.assertTrue(entered.wait(1))
            # Two releases and a press while the press is in flight: the press is dropped, one release waits.
            for line in (b'VEHICLE_ACTION|stop|12\n', b'VEHICLE_ACTION|fire|12\n', b'VEHICLE_ACTION|stop|12\n'):
                self.append(line)
                relay.poll(lambda: True)
            self.assertEqual(self.send.call_args_list, [call('bound', 12), call('fire', 12)])
        finally:
            done.set()
            if relay.shot:
                relay.shot.join(2)
        self.assertEqual(self.send.call_args_list, [call('bound', 12), call('fire', 12), call('stop', 12)])
        # With nothing in flight a release goes at once, without a focus check.
        with patch('vehicle_actions._fire_focused', return_value=False):
            self.append(b'VEHICLE_ACTION|stop|12\n')
            relay.poll(lambda: True)
            relay.shot.join(2)
        self.assertEqual(self.send.call_args_list[-1], call('stop', 12))

    # FIX(vehicle-fire-spacing) backend #926: two presses the reader takes 0.1 s apart still leave 0.15 s apart.
    # T3FrontEndClient#893: on a controlled clock whose every timed wait ends early, so the gap is exact.
    def fire_gap(self):
        clock = SimpleNamespace(now=100.0)
        clock.monotonic = lambda: clock.now
        self.enterContext(patch('vehicle_actions.time', clock))
        # A timed wait that ends 1 ms early, as a timer may; a wait of 2 ms or less is exact.
        self.enterContext(patch('vehicle_actions._pause', lambda seconds: setattr(
            clock, 'now', clock.now + (seconds - .001 if seconds > .002 else seconds))))
        self.enterContext(patch('vehicle_actions._fire_focused', return_value=True))
        sent = []
        self.send.side_effect = lambda action, instance: sent.append((action, clock.now)) or True
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|12\nVEHICLE_ACTION|fire|12\nVEHICLE_ACTION|stop|12\n')
        relay.poll(lambda: True)
        relay.shot.join(2)
        clock.now += .1  # the reader's next batch, 0.1 s later
        self.append(b'VEHICLE_ACTION|fire|12\n')
        relay.poll(lambda: True)
        relay.shot.join(2)
        fires = [at for action, at in sent if action == 'fire']
        self.assertEqual([action for action, _ in sent], ['bound', 'fire', 'stop', 'fire'])
        return fires[1] - fires[0]

    def test_guard_fire_requests_leave_at_least_the_gap_apart(self):
        gap = self.fire_gap()
        self.assertGreaterEqual(gap, .15, 'two presses left closer than the gap')
        self.assertLess(gap, .16, 'the second press waited far longer than the gap')

    def test_request_expiring_during_gap_wait_is_dropped(self):
        clock = SimpleNamespace(now=100.1)
        clock.monotonic = lambda: clock.now
        self.enterContext(patch('vehicle_actions.time', clock))
        self.enterContext(patch('vehicle_actions._fire_focused', return_value=True))
        # The worker resumes 1 ms past the original deadline after a scheduled 50 ms wait.
        pause = self.enterContext(patch('vehicle_actions._pause',
                                        side_effect=lambda seconds: setattr(clock, 'now', 100.501)))
        relay = VehicleActions(self.run_dir, self.send)
        relay.bound, relay.fired = 12, 100.0
        relay._fire(lambda: True, 12, 100.5)
        pause.assert_called_once()
        self.assertAlmostEqual(pause.call_args.args[0], .05)
        self.send.assert_not_called()
        self.assertIn('expired', relay.fire_outcomes)
        self.assertEqual(relay.fired, 100.0)

    def test_gap_wait_accepts_the_deadline_and_rejects_the_next_tick(self):
        from math import inf, nextafter

        deadline = 100.5
        clock = SimpleNamespace()
        clock.monotonic = lambda: clock.now
        self.enterContext(patch('vehicle_actions.time', clock))
        self.enterContext(patch('vehicle_actions._fire_focused', return_value=True))
        for wake in (deadline, nextafter(deadline, inf)):
            with self.subTest(wake=wake):
                clock.now = 100.1
                send = Mock(return_value=True)
                relay = VehicleActions(self.run_dir, send)
                relay.bound, relay.fired = 12, 100.0
                with patch('vehicle_actions._pause', side_effect=lambda seconds: setattr(clock, 'now', wake)) as pause:
                    relay._fire(lambda: True, 12, deadline)
                pause.assert_called_once()
                if wake == deadline:
                    send.assert_called_once_with('fire', 12)
                    self.assertEqual(relay.fired, deadline)
                else:
                    send.assert_not_called()
                    self.assertIn('expired', relay.fire_outcomes)
                    self.assertEqual(relay.fired, 100.0)

    def test_undo_proof_the_fire_gap_guard_fails_with_one_early_wait(self):
        import vehicle_actions
        source = Path(vehicle_actions.__file__).read_text('utf8')
        fixed = "            while (wait := self.fired + _FIRE_GAP - time.monotonic()) > 0 and wait != last:\n"
        self.assertEqual(source.count(fixed), 1)
        # The undone module runs in the module's own namespace, so the guard's clock patches reach it.
        self.addCleanup(exec, compile(source, vehicle_actions.__file__, 'exec'), vehicle_actions.__dict__)
        undone = source.replace(fixed, "            if (wait := self.fired + _FIRE_GAP - time.monotonic()) > 0:\n")
        exec(compile(undone, vehicle_actions.__file__, 'exec'),
             vehicle_actions.__dict__)
        global VehicleActions
        saved = VehicleActions
        self.addCleanup(lambda: globals().__setitem__('VehicleActions', saved))
        VehicleActions = vehicle_actions.VehicleActions
        with self.assertRaisesRegex(AssertionError, 'closer than the gap'):
            self.assertGreaterEqual(self.fire_gap(), .15, 'two presses left closer than the gap')

    def test_guard_a_release_belongs_to_its_ride_and_a_new_press_replaces_it(self):
        self.enterContext(patch('vehicle_actions._fire_focused', return_value=True))
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|12\nVEHICLE_ACTION|stop|13\nVEHICLE_ACTION|stop|12\nVEHICLE_ACTION|fire|12\n')
        relay.poll(lambda: True)
        relay.shot.join(2)
        self.assertEqual(self.send.call_args_list, [call('bound', 12), call('fire', 12)],
                         'a release before a press in the same look went, or one for another seat')
        self.send.reset_mock()
        self.append(b'VEHICLE_ACTION|fire|12\nVEHICLE_ACTION|stop|12\n')
        relay.poll(lambda: True)
        relay.shot.join(2)
        self.assertEqual(self.send.call_args_list, [call('fire', 12), call('stop', 12)])
        # A release read with the seat's renewal goes too.
        self.append(b'VEHICLE_ACTION|stop|12\nVEHICLE_BOUND|12\n')
        relay.poll(lambda: True)
        relay.shot.join(2)
        self.assertTrue(relay._finish_renewal(wait=True))
        self.assertEqual(self.send.call_args_list.count(call('stop', 12)), 2)
        # A release left over from a ride that ended is not sent.
        self.send.reset_mock()
        relay.release, relay.releasing = (lambda: True, 12, relay.ride - 1), True
        relay._drain()
        self.send.assert_not_called()

    def test_fire_thread_start_failure_does_not_stop_seat_commands(self):
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|42\nVEHICLE_ACTION|fire|42\n')
        with patch('vehicle_actions.threading.Thread.start', side_effect=RuntimeError('out of resources')):
            self.assertTrue(relay.poll(lambda: True))
        self.append(b'VEHICLE_ACTION|exit|42\n')
        self.assertTrue(relay.poll(lambda: True))
        self.assertEqual(self.send.call_args_list, [call('bound', 42), call('exit', 42)])

    def test_background_or_unavailable_owned_window_drops_shot_only(self):
        relay = VehicleActions(self.run_dir, self.send)
        focus = self.enterContext(patch('direct_client.OwnedGameFocus'))
        self.enterContext(patch('vehicle_actions.os', SimpleNamespace(name='nt', fstat=os.fstat)))
        focus.return_value.focused.return_value = False
        self.append(READY + b'VEHICLE_BOUND|16\nVEHICLE_ACTION|fire|16\n')
        relay.poll(lambda: True)
        relay.shot.join(2)
        focus.assert_called_once_with(self.run_dir, retail_session=None)
        focus.return_value.close.assert_called_once_with()
        focus.side_effect = OSError('missing process')
        self.append(b'VEHICLE_ACTION|fire|16\n')
        relay.poll(lambda: True)
        relay.shot.join(2)
        self.append(b'VEHICLE_ACTION|exit|16\n')
        self.assertTrue(relay.poll(lambda: True))
        self.assertEqual(self.send.call_args_list, [call('bound', 16), call('exit', 16)])

    def test_reconnect_discards_pending_actions_and_rebind_skips_history(self):
        reader = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_ACTION|grav_cycle|0\nRECONNECTING_TO_FIXED_SERVER\n'
                    b'VEHICLE_ACTION|exit|42\nJOIN_REQUESTED\n' + READY + b'VEHICLE_ACTION|exit|1\n')
        reader.poll(lambda: True)
        reader = VehicleActions(self.run_dir, self.send)
        self.append(b'VEHICLE_ACTION|grav_cycle|0\n' + READY + b'POST_MATCH_SCOREBOARD_VISIBLE\n'
                    b'VEHICLE_ACTION|grav_cycle|0\n')
        self.assertFalse(reader.poll(lambda: True))
        self.send.assert_called_once_with('exit', 1)

    def test_stop_between_actions_and_reject_changed_file(self):
        reader = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_ACTION|grav_cycle|0\nVEHICLE_ACTION|exit|3\n')
        self.assertFalse(reader.poll(Mock(side_effect=[True, False])))
        self.send.assert_called_once_with('grav_cycle', 0)
        other = self.run_dir / 'other'
        other.write_bytes(self.file.read_bytes() + READY + b'VEHICLE_ACTION|exit|2\n')
        other.replace(self.file)
        with self.assertRaises(ValueError):
            reader.poll(lambda: True)
        reader = VehicleActions(self.run_dir, self.send)
        self.file.write_bytes(b'')
        with self.assertRaises(ValueError):
            reader.poll(lambda: True)
        self.file.write_bytes(b'x' * (1048576 + 1))
        with self.assertRaises(ValueError):
            VehicleActions(self.run_dir, self.send)


class DirectVehicleTest(unittest.TestCase):
    def setUp(self):
        # These cases send confirmations back to back to test the renewal itself; the spacing of renewals
        # (vehicle-seat-renewal-once) has its own guards.
        self.enterContext(patch.multiple('vehicle_actions', RENEW_SECONDS=0, RETRY_SECONDS=0))
        self.connection = self.enterContext(patch('community_transport.PinnedHTTPSConnection'))
        self.http = self.connection.return_value
        self.response = self.http.getresponse.return_value
        self.response.status = 200
        self.response.getheader.return_value = 'application/json'
        self.response.read.return_value = b'{"accepted":true}'
        connection = dict(format=1, hostname='localhost', public_address='127.0.0.1',
                          https_port=18443, first_udp_port=18000, last_udp_port=18004, access_token='x'*43)
        self.client = DirectClient(connection, test_source='127.0.0.2')
        self.addCleanup(self.client.close)
        grant = dict(matchId='a'*32, id='b'*32, key='f'*64, port=18004)
        self.proxy = SimpleNamespace(port=20500, grant=grant, close=Mock(), stop=threading.Event(),
                                     clock=lambda: 1, deadline=100)
        self.enterContext(patch('direct_client.UdpClient', return_value=self.proxy))
        pack = dict(id='TA-VEH', version='2026.12.19.001', sha256='1'*64, bytes=100)
        self.match = dict(id=grant['matchId'], map='Katabatic', contentHash='e'*64, address='127.0.0.1',
                          port=18004, udpGrant=grant, assetPacks=dict(style='source_game_default', packs=[pack]))

    def target(self, **options):
        return self.client._validated_target(self.match, self.match['map'], **options)

    def test_station_rule_only_accepts_standalone_booleans_on_the_wire(self):
        self.client.code, self.client.player_id = 'ABC234', 'one'
        room = {'code': self.client.code, 'playerId': self.client.player_id}
        for enabled in (True, False):
            self.response.read.return_value = json.dumps({'room': dict(room, stationVehicles=enabled)}).encode()
            self.assertIs(self.client.action('rules', stationVehicles=enabled)['stationVehicles'], enabled)
            request = self.http.request.call_args
            self.assertEqual(request.args, ('POST', '/api/rules'))
            self.assertEqual(json.loads(request.kwargs['body']), {'code': self.client.code, 'stationVehicles': enabled})
        self.http.request.reset_mock()
        for invalid in (None, 0, 1, 'false', [], {}):
            with self.assertRaises(CommunityError):
                self.client.action('rules', stationVehicles=invalid)
        with self.assertRaises(CommunityError):
            self.client.action('rules', stationVehicles=True, locked=True)
        with self.assertRaises(CommunityError):
            self.client.action('map', stationVehicles=False)
        self.http.request.assert_not_called()
        with self.assertRaises(ValueError):
            decode_match_rule_preset(b'{"version":1,"stationVehicles":true}')
        for invalid in (None, 0, 1, 'false', [], {}):
            self.response.read.return_value = json.dumps({'room': dict(room, stationVehicles=invalid)}).encode()
            with self.assertRaisesRegex(CommunityError, 'vehicle station'):
                self.client.action('state')
        self.response.read.return_value = json.dumps({'room': room}).encode()
        self.assertEqual(self.client.action('state'), room)

    def test_private_grant_and_session_bound_only_to_vehicle_player(self):
        packs = self.match.pop('assetPacks')
        self.assertIsNone(self.client.vehicle_sender(self.target()))
        self.match['assetPacks'] = packs
        self.assertIsNone(self.client.vehicle_sender(self.target(public=True)))
        self.match['role'] = 'spectator'
        self.assertIsNone(self.client.vehicle_sender(self.target(spectator=True)))
        self.match['role'] = 'player'
        target = self.target()
        self.assertNotIn('udpGrant', target)
        self.assertIsNone(self.client.vehicle_sender(dict(target, endpoint='127.0.0.1:1')))
        self.assertIsNone(self.client.vehicle_sender(dict(target, matchId='c'*32)))
        self.assertIsNone(self.client.vehicle_sender(dict(target, assetPacks={})))
        send = self.client.vehicle_sender(target)
        self.assertFalse(send('exit', True))
        self.client.begin_game_attempt()
        self.assertFalse(send('grav_cycle', 0))
        self.http.request.assert_not_called()

    def test_community_host_or_revoked_opt_in_cannot_use_local_admission(self):
        self.match['communityHost'] = True
        self.assertIsNone(self.client.vehicle_sender(self.target()))
        self.client.begin_game_attempt()
        self.match.pop('communityHost')
        send = self.client.vehicle_sender(self.target())
        self.match.pop('assetPacks')
        self.target()
        self.assertFalse(send('assault_tank', 0))
        self.http.request.assert_not_called()

    def test_post_is_private_and_monotonic_even_after_lost_response(self):
        send = self.client.vehicle_sender(self.target())
        self.http.request.side_effect = [OSError('interrupted'), None, None]
        self.assertIsNone(send('grav_cycle', 0))
        self.response.read.return_value = b'{"accepted":1}'
        self.assertIsNone(send('assault_tank', 0))
        self.response.read.return_value = b'{"accepted":true}'
        self.assertTrue(self.client.vehicle_sender(self.target())('exit', 42))
        self.assertEqual(self.http.request.call_count, 3)
        for i, (action, instance) in enumerate([('grav_cycle', 0), ('assault_tank', 0), ('exit', 42)], 1):
            request = self.http.request.call_args_list[i-1]
            self.assertEqual(request.args, ('POST', '/api/vehicle-action'))
            self.assertEqual(json.loads(request.kwargs['body']),
                             dict(matchId='a'*32, grant='b'*32, action=action, instance=instance, seq=i))
            headers = request.kwargs['headers']
            self.assertEqual(headers['Authorization'], 'Bearer ' + 'x'*43)
            self.assertEqual(headers['X-Direct-Session'], self.client.direct_session)
            self.assertNotIn('X-Lobby-Token', headers)

    def test_board_event_requires_an_exact_instance_and_uses_the_existing_player_grant(self):
        send = self.client.vehicle_sender(self.target())
        for invalid in (0, True, -1, 1.0, '1', 100000000):
            self.assertFalse(send('board', invalid))
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        relay = VehicleActions(root, send)
        events = root / 'events.txt'
        events.write_bytes(b'VEHICLE_ACTION|board|8\n' + READY +
                           b'VEHICLE_ACTION|board|0\nVEHICLE_ACTION|board|01\nVEHICLE_ACTION|board|100000000\n'
                           b'VEHICLE_ACTION|board|1|extra\nVEHICLE_ACTION|board|42')
        self.assertTrue(relay.poll(lambda: True))
        self.http.request.assert_not_called()
        with events.open('ab') as stream:
            stream.write(b'\r\nVEHICLE_ACTION|exit|42\n')
        self.assertTrue(relay.poll(lambda: True))
        self.assertTrue(relay.poll(lambda: True))
        self.assertEqual([json.loads(request.kwargs['body']) for request in self.http.request.call_args_list],
                         [dict(matchId='a'*32, grant='b'*32, action=action, instance=42, seq=i)
                          for i, action in enumerate(('board', 'exit'), 1)])

    def test_fullscreen_travel_uses_the_owned_menu_process_for_vehicle_fire(self):
        import phoenix_retail_start as retail

        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        run, artifact = base / 'lobby-install-vehicle', base / 'menu'
        run.mkdir()
        (artifact / 'native').mkdir(parents=True)
        receipt = artifact / 'native/execution.json'
        send = self.client.vehicle_sender(self.target())
        self.enterContext(patch.dict(sys.modules, owned_native_session=SimpleNamespace(run_owned_job=Mock())))
        self.enterContext(patch('vehicle_actions.os', SimpleNamespace(name='nt', fstat=os.fstat)))
        self.enterContext(patch('vehicle_actions.time', SimpleNamespace(monotonic=lambda: 5)))
        user, kernel = Mock(), Mock()
        self.enterContext(patch('direct_client.C.WinDLL', create=True,
                                side_effect=lambda name, **kw: {'user32': user, 'kernel32': kernel}[name]))
        # Only the OS window/process calls are simulated. Use the real focus
        # lookup, travel, input file, fire worker, sender and HTTP serialization.
        pid = 3311
        user.GetForegroundWindow.return_value = 42
        kernel.OpenProcess.return_value = 17
        kernel.WaitForSingleObject.return_value = 258

        def host(_run, command, root, env, folder, *, menu_workdir, retail_session):
            session = retail_session
            session.artifacts = base / ('1' * 32)
            session.joining = True
            actual = dict(argv=command, cwd=str(menu_workdir), status='running', pid=pid, assigned_suspended=True)
            receipt.write_text(json.dumps(actual))
            self.assertFalse((run / 'execution/execution.json').exists())
            relay = VehicleActions(run, send, retail_session=session)

            def poll(events):
                with (run / 'events.txt').open('ab') as stream:
                    stream.write(events)
                self.assertTrue(relay.poll(lambda: True))
                if relay.shot:
                    relay.shot.join(2)
                    self.assertFalse(relay.shot.is_alive())

            def fire(foreground=pid, image=command[0]):
                user.GetWindowThreadProcessId.side_effect = lambda _, p: setattr(p._obj, 'value', foreground) or 1
                kernel.QueryFullProcessImageNameW.side_effect = lambda h, f, b, n: setattr(b, 'value', image) or True
                poll(b'VEHICLE_ACTION|fire|2\n')

            def during_travel(_):
                poll(READY + b'VEHICLE_BOUND|2\n')
                fire()
                fire(foreground=pid + 1)
                fire(image=str(base / 'other.exe'))
                receipt.write_text(json.dumps(dict(actual, status='terminal')))
                fire()
                receipt.write_text(json.dumps(actual))
                fire()
                (artifact / f'match-{session.artifacts.name}.txt').write_bytes(b'RETURNED')
                return False

            with patch.object(session.stopped, 'wait', side_effect=during_travel):
                session.travel('127.0.0.1:20500', 'test', run)
            fire()  # The same process is still open, but the player is home.
            poll(b'VEHICLE_ACTION|exit|2\n')
            return {'exit_code': 0}

        with patch.object(retail, 'window_commands', return_value=''):
            retail._start_game(base, base / 'game', '/Game/Test', base, artifact, artifact, host)
        self.assertEqual([call.args[1] for call in self.http.request.call_args_list],
                         ['/api/vehicle-action', '/api/vehicle-fire', '/api/vehicle-fire', '/api/vehicle-action'])
        kernel.OpenProcess.assert_called_with(0x101000, False, pid)
        self.assertEqual(kernel.CloseHandle.call_count, 4)

    def test_shot_written_during_renewal_posts_before_seat_reply(self):
        clock = self.enterContext(patch('vehicle_actions.time', SimpleNamespace(monotonic=Mock(return_value=10))))
        self.enterContext(patch('vehicle_actions._fire_focused', return_value=True))
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        relay = VehicleActions(root, self.client.vehicle_sender(self.target()))
        started, release, fired = threading.Event(), threading.Event(), threading.Event()
        requests = []

        def request(method, path, *, body, headers):
            data = json.loads(body)
            requests.append((path, data['action'], data['seq']))
            if data['action'] == 'bound' and data['seq'] == 2:
                started.set()
                release.wait(2)
                clock.monotonic.return_value = 11
            elif path == '/api/vehicle-fire':
                fired.set()

        def poll(events):
            with (root / 'events.txt').open('ab') as stream:
                stream.write(events)
            self.assertTrue(relay.poll(lambda: True))

        self.http.request.side_effect = request
        poll(READY + b'VEHICLE_BOUND|42\n')
        try:
            poll(b'VEHICLE_BOUND|42\n')
            self.assertTrue(started.wait(1))
            poll(b'VEHICLE_ACTION|fire|42\n')
            self.assertTrue(fired.wait(1))
            # A second heartbeat cannot queue an extra renewal or stall the reader.
            poll(b'VEHICLE_BOUND|42\n')
            self.assertEqual(clock.monotonic(), 10)
        finally:
            release.set()
            poll(b'VEHICLE_ACTION|exit|42\n')
            if relay.shot:
                relay.shot.join(2)
        self.assertEqual(requests, [('/api/vehicle-action', 'bound', 1), ('/api/vehicle-action', 'bound', 2),
                                    ('/api/vehicle-fire', 'fire', 1), ('/api/vehicle-action', 'exit', 3)])

    def test_fire_route_never_consumes_a_seat_sequence_or_changes_the_bound_identity(self):
        send = self.client.vehicle_sender(self.target())
        for wrong in (0, True, -1, 100000000):
            self.assertFalse(send('fire', wrong))
        self.assertTrue(send('bound', 42))
        self.assertTrue(send('fire', 42))
        self.assertTrue(self.client.vehicle_sender(self.target())('fire', 42))
        # FIX(grav-cycle-gun) backend #926: a release takes the fire route and its sequence.
        self.assertTrue(send('stop', 42))
        self.assertTrue(send('exit', 42))
        packets = [('bound', 1), ('fire', 1), ('fire', 2), ('stop', 3), ('exit', 2)]
        for i, (action, seq) in enumerate(packets):
            request = self.http.request.call_args_list[i]
            firing = action in ('fire', 'stop')
            self.assertEqual(request.args, ('POST', '/api/vehicle-fire' if firing else '/api/vehicle-action'))
            connection = self.connection.call_args_list[i]
            self.assertEqual(connection.kwargs['timeout'], .75 if firing else 10)
            self.assertEqual(json.loads(request.kwargs['body']),
                             dict(matchId='a'*32, grant='b'*32, action=action, instance=42, seq=seq))
            self.assertEqual(request.kwargs['headers']['X-Direct-Session'], self.client.direct_session)
            self.assertNotIn('X-Lobby-Token', request.kwargs['headers'])
        self.proxy.vehicle_fire_seq = 2147483647
        self.assertIsNone(send('fire', 42))
        self.assertTrue(send('bound', 15))
        self.client.begin_game_attempt()
        self.assertFalse(send('fire', 42))
        self.assertEqual(self.http.request.call_count, 6)

    def test_expired_grant_or_exhausted_sequence_cannot_send(self):
        send = self.client.vehicle_sender(self.target())
        self.proxy.vehicle_seq = 2147483646
        self.assertTrue(send('exit', 1))
        self.assertFalse(send('exit', 1))
        self.proxy.vehicle_seq = 0
        self.proxy.deadline = 1
        self.assertFalse(send('scout_flier', 0))
        self.http.request.assert_called_once()

    def test_explicit_pad_pair_prepares_and_dispatches_private_actions(self):
        row = self.match['assetPacks']['packs'][0]
        self.match['assetPacks']['packs'] = [dict(row, id='T2-BASE'), dict(row, id='T2-VEH')]
        self.assertIsNone(self.client.vehicle_sender(self.target(public=True)))
        self.assertIsNotNone(self.client.vehicle_sender(self.target()))
        self.assertIsNone(self.client.vehicle_sender(dict(self.target(), assetPacks=dict(packs=[dict(row, id='T2-VEH')]))))
        self.assertTrue(self.client.vehicle_sender(self.target())('scout_flier', 0))
        self.assertEqual(json.loads(self.http.request.call_args.kwargs['body'])['action'], 'scout_flier')

    def test_owned_direct_game_dispatches_without_voice_and_cleans_up(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        package, source = root/'package', root/'source'
        (package/'lib').mkdir(parents=True)
        (package/'lib/owned_native_session.py').write_text('')
        (package/'package-manifest.json').write_text('{"startup_contract":"prepared-client-v1"}')
        source.mkdir()
        game = DirectGame(self.client, package, source, root/'workspace', root/'artifacts', map_sync=Mock())
        run = game.workspace / 'client-0123456789ab'
        run.mkdir()
        self.client.match_target = self.target
        self.client.proximity_enabled.clear()
        game._prepared_for_join = Mock(return_value={'path':str(run/'prepared.json'), 'sha256':'f'*64})
        game._retire_payload = Mock()
        game._weapon_options = Mock()
        sent = threading.Event()
        self.http.request.side_effect = lambda *a, **kw: sent.set()

        def fake_owner(argv, package, env, owner, **options):
            owner.mkdir()
            (owner/'stdout.log').write_text('Session: ' + str(run) + '\n')
            (run/'events.txt').write_bytes(READY + b'VEHICLE_ACTION|grav_cycle|0\n')
            game.snapshot()
            sent.wait(2)
            with game.lock:
                game.stop_requested = True
            return dict(status='cancelled_by_owner_request')

        game.owner.run_owned_job = Mock(side_effect=fake_owner)
        with patch('community_game.empty_client_job', return_value=True):
            game.start()
            game.thread.join(4)
        self.assertEqual(game.status, 'stopped', game.error)
        self.assertIsNone(game.vehicle_actions)
        self.http.request.assert_called_once()
        self.assertEqual(json.loads(self.http.request.call_args.kwargs['body'])['action'], 'grav_cycle')
        args = game.owner.run_owned_job.call_args.args[0]
        self.assertFalse(any('b'*32 in arg or self.client.direct_session in arg for arg in args))


# FIX(vehicle-seat-renewal-once) #856: one request per due confirmation, spaced for the host's seat rules.
# Depends on: vehicle_actions.RENEW_SECONDS / RETRY_SECONDS left at their values here (the classes above set them to 0).
class SeatRenewalTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.enterContext(patch('vehicle_actions.time', SimpleNamespace(monotonic=lambda: self.now)))
        self.run_dir = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.send = Mock(return_value=True)
        self.relay = VehicleActions(self.run_dir, self.send)

    def poll(self, data=b''):
        if data:
            with (self.run_dir / 'events.txt').open('ab') as stream:
                stream.write(data)
        result = self.relay.poll(lambda: True)
        if self.relay.renewal is not None:
            self.relay.renewal.join(2)
        return result

    def test_guard_duplicate_confirmations_in_one_read_are_one_request(self):
        self.assertTrue(self.poll(READY + b'VEHICLE_BOUND|42\n' * 5))
        self.assertEqual(self.send.call_args_list, [call('bound', 42)])
        # A seat change still goes at once, and so does an exit.
        self.assertTrue(self.poll(b'VEHICLE_BOUND|17\nVEHICLE_BOUND|17\nVEHICLE_ACTION|exit|17\n'))
        self.assertEqual(self.send.call_args_list, [call('bound', 42), call('bound', 17), call('exit', 17)])

    def test_guard_a_seat_is_renewed_at_most_every_5_s_and_a_due_one_goes_without_a_new_line(self):
        self.poll(READY + b'VEHICLE_BOUND|42\n')
        for _ in range(49):
            self.now += .1
            self.poll(b'VEHICLE_BOUND|42\n')
        self.assertEqual(self.send.call_count, 1)
        self.now += .15
        self.poll()
        self.assertEqual(self.send.call_args_list, [call('bound', 42)] * 2)
        # Refused: asked again after 1 s, not on every line.
        self.send.return_value = None
        self.now += 5
        self.poll(b'VEHICLE_BOUND|42\n')
        for _ in range(9):
            self.now += .1
            self.poll(b'VEHICLE_BOUND|42\n')
        self.assertEqual(self.send.call_count, 3)
        self.now += .15
        self.poll()
        self.assertEqual(self.send.call_count, 4)

    def test_guard_a_ride_through_the_real_sender_keeps_its_seat_past_60_s(self):
        """A burst of confirmations (10 a second) through the real Direct sender, against the host's seat rules: a
        budget of 60 seat requests a minute counted before the relay, 0.25 s between seat actions, and the ride ended
        when no confirmation is accepted for 15 s."""
        connection = dict(format=1, hostname='localhost', public_address='127.0.0.1',
                          https_port=18443, first_udp_port=18000, last_udp_port=18004, access_token='x'*43)
        http = self.enterContext(patch('community_transport.PinnedHTTPSConnection')).return_value
        client = DirectClient(connection, test_source='127.0.0.2')
        self.addCleanup(client.close)
        grant = dict(matchId='a'*32, id='b'*32, key='f'*64, port=18004)
        proxy = SimpleNamespace(port=20500, grant=grant, close=Mock(), stop=threading.Event(),
                                clock=lambda: 1, deadline=100)
        self.enterContext(patch('direct_client.UdpClient', return_value=proxy))
        pack = dict(id='TA-VEH', version='2026.12.19.001', sha256='1'*64, bytes=100)
        match = dict(id=grant['matchId'], map='Katabatic', contentHash='e'*64, address='127.0.0.1', port=18004,
                     udpGrant=grant, assetPacks=dict(style='source_game_default', packs=[pack]))
        relay = VehicleActions(self.run_dir, client.vehicle_sender(client._validated_target(match, match['map'])))
        budget, host = [], dict(last=None, until=None, ended=None, accepted=0)

        def request(method, path, *, body, headers):
            data = json.loads(body)
            budget[:] = [t for t in budget if t > self.now - 60] + [self.now]
            status, reply = 200, {'accepted': True}
            if len(budget) > 60 or (host['last'] is not None and self.now - host['last'] < .25):
                status, reply = 429, {'error': 'Too many requests.'}
            else:
                host['last'] = self.now
                if data['action'] == 'bound':
                    host['until'], host['accepted'] = self.now + 15, host['accepted'] + 1
            http.getresponse.return_value = SimpleNamespace(
                status=status, read=lambda _limit: json.dumps(reply).encode(),
                getheader=lambda *_: 'application/json')

        http.request.side_effect = request
        events = self.run_dir / 'events.txt'
        with events.open('ab') as stream:
            stream.write(READY)
        start = self.now
        while self.now - start < 80:
            with events.open('ab') as stream:
                stream.write(b'VEHICLE_BOUND|42\n')
            self.assertTrue(relay.poll(lambda: True))
            if relay.renewal is not None:
                relay.renewal.join(2)
            if host['until'] is not None and self.now >= host['until'] and host['ended'] is None:
                host['ended'] = self.now - start
            self.now += .1
        self.assertIsNone(host['ended'], host)
        self.assertLessEqual(host['accepted'], 80 / 5 + 1)
        self.assertGreaterEqual(host['accepted'], 80 / 6)
