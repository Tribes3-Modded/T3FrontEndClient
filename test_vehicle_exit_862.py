"""Starter #862. One Direct reader, one real Lua ride and an offline transport."""
import hidden_windows
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, call, patch

import test_vehicle_client as client
from vehicle_actions import VehicleActions


READY = b'REMOTE_PAWN_READY|role=client\n'
BOUND = b'VEHICLE_BOUND|42\n'
EXIT = b'VEHICLE_ACTION|exit|42\n'
NOTICE = 'vehicle-exit-notice.txt'


class ExitRetryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('vehicle_actions.time.monotonic', return_value=100.0))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.file = self.folder / 'events.txt'
        self.notice = self.folder / NOTICE
        self.new_ride()

    def new_ride(self):
        self.send = Mock(return_value=True)
        self.relay = VehicleActions(self.folder, self.send)
        self.assertTrue(self.poll(READY + BOUND))
        self.send.reset_mock()

    def poll(self, data=b'', active=lambda: True):
        if data:
            with self.file.open('ab') as stream:
                stream.write(data)
        ok = self.relay.poll(active)
        if self.relay.renewal:
            self.relay.renewal.join(2)
        return ok

    def exits(self):
        return self.send.call_args_list.count(call('exit', 42))

    def test_fresh_confirmation_only_and_answer_stops_retries(self):
        self.send.return_value = None
        self.assertTrue(self.poll(EXIT))
        self.assertTrue(self.poll())
        self.assertTrue(self.poll(BOUND[:-1]))
        self.assertEqual(self.exits(), 1)
        self.send.return_value = True
        self.assertTrue(self.poll(b'\n' + BOUND * 3))
        self.assertEqual(self.send.call_args_list, [call('exit', 42), call('bound', 42), call('exit', 42)])
        self.poll(BOUND)
        self.assertEqual(self.exits(), 2)
        self.assertFalse(self.notice.exists())

    def test_same_read_supersession(self):
        board = b'VEHICLE_ACTION|board|42\n'
        back = b'RECONNECTING_TO_FIXED_SERVER\n' + READY
        for polls, replies, expected in (
                ((EXIT, BOUND), (None, True), 2),
                ((EXIT, board, BOUND), (None,), 1),
                ((EXIT + board, BOUND), (None,), 1),
                ((EXIT + BOUND + EXIT, BOUND), (None, True), 2),
                ((EXIT + BOUND + EXIT, BOUND), (True, None, True), 3),
                ((EXIT, BOUND + EXIT, BOUND), (None, True), 2),
                ((EXIT, BOUND + board + BOUND), (None,), 1),
                ((EXIT, back + BOUND), (None,), 1),
                ((EXIT + back + BOUND,), (), 0),
                ((EXIT + b'VEHICLE_BOUND|8\n' + BOUND, BOUND), (None,), 1)):
            with self.subTest(polls=polls, replies=replies):
                self.new_ride()
                answers = iter(replies)
                self.send.side_effect = lambda action, n: next(answers, True) if action == 'exit' else True
                for batch in polls:
                    self.assertTrue(self.poll(batch))
                self.assertEqual(self.exits(), expected)

    def test_answered_or_closed_session(self):
        self.poll(EXIT)
        self.poll(BOUND)
        self.assertEqual(self.exits(), 1)
        self.send.return_value = None
        self.poll(EXIT)
        self.send.return_value = False
        self.assertFalse(self.poll(BOUND))
        self.assertEqual(self.exits(), 2)

    def test_ride_end_cancels_even_if_id_returns(self):
        for end in (b'VEHICLE_ACTION|grav_cycle|0\n', b'VEHICLE_BOUND|8\n', b'VEHICLE_EXIT_ENDED\n',
                    b'JOIN_REQUESTED\n', b'RUNTIME_LOADED|client\n', b'POST_MATCH_RETURN_READY\n'):
            with self.subTest(end=end):
                self.new_ride()
                self.send.return_value = None
                self.poll(EXIT)
                self.poll(end)
                self.send.return_value = True
                self.poll(READY + BOUND)
                self.assertEqual(self.exits(), 1)

    def test_stale_or_partial_confirmation_and_deferred_renewal_never_retry(self):
        for prefix in (BOUND, BOUND[:-1]):
            with self.subTest(prefix=prefix):
                self.new_ride()
                self.send.return_value = None
                self.poll(EXIT)
                self.relay.last_poll -= 4
                self.poll(prefix)
                self.poll(b'\n')
                self.relay.bound_sent = (42, 0)
                self.poll()
                self.assertEqual(self.exits(), 1)
                self.send.return_value = True
                self.poll(BOUND)
                self.assertEqual(self.exits(), 2)

    def test_reconnect_during_confirmation_cancels_retry(self):
        def send(action, instance):
            if action == 'bound':
                with self.file.open('ab') as stream:
                    stream.write(b'JOIN_REQUESTED\n' + READY + BOUND)
                return True
            return None

        self.send.side_effect = send
        self.poll(EXIT)
        self.poll(BOUND)
        self.send.side_effect = None
        self.poll()
        self.assertEqual(self.exits(), 1)

    def test_fresh_heartbeat_survives_renewal_latency_and_unrelated_events(self):
        for delay, append in ((.39, b''), (.41, b''), (.05, b'UNRELATED\r\n')):
            with self.subTest(delay=delay, append=append):
                self.new_ride()
                now = 100.0

                def send(action, instance):
                    nonlocal now
                    if action == 'bound':
                        now += delay
                        if append:
                            with self.file.open('ab') as stream:
                                stream.write(append)
                        return True
                    return None

                self.send.side_effect = send
                self.poll(EXIT)
                with patch('vehicle_actions.time.monotonic', side_effect=lambda: now):
                    with self.assertLogs('vehicle_actions', 'WARNING') as captured:
                        for _ in range(3):
                            now += 5
                            self.poll()
                            now += .1
                            self.poll(BOUND)
                self.assertEqual(self.send.call_args_list, [call('exit', 42)] + [call('bound', 42), call('exit', 42)] * 3)
                self.assertEqual([r.getMessage() for r in captured.records], ['VEHICLE_EXIT_UNANSWERED'])
                self.assertEqual(self.notice.read_bytes(), b'unanswered 42\n')

    def test_reboard_during_confirmation_cancels_retry(self):
        def send(action, instance):
            if action == 'bound':
                with self.file.open('ab') as stream:
                    stream.write(b'UNRELATED\nVEHICLE_ACTION|board|42\r\n' + BOUND)
                return True
            return None

        self.send.side_effect = send
        self.poll(EXIT)
        self.poll(BOUND)
        self.send.side_effect = None
        self.poll()
        self.poll(BOUND)
        self.assertEqual(self.exits(), 1)

    def exhaust(self):
        self.send.return_value = None
        self.poll(EXIT)
        with self.assertLogs('vehicle_actions', 'WARNING') as captured:
            self.poll(BOUND)
            self.poll(BOUND)
            self.assertFalse(self.notice.exists())
            self.poll(BOUND)
            self.poll(BOUND)
        self.assertEqual(self.exits(), 4)
        self.assertEqual([r.getMessage() for r in captured.records], ['VEHICLE_EXIT_UNANSWERED'])
        self.assertEqual(self.notice.read_bytes(), b'unanswered 42\n')

    def test_notice_clears_on_each_boundary(self):
        for end in (EXIT, b'VEHICLE_ACTION|board|42\n', b'VEHICLE_EXIT_ENDED\n', b'VEHICLE_BOUND|8\n',
                    b'RECONNECTING_TO_FIXED_SERVER\n', b'POST_MATCH_SCOREBOARD_VISIBLE\n'):
            with self.subTest(end=end):
                self.new_ride()
                self.exhaust()
                self.poll(end)
                self.assertFalse(self.notice.exists())

    def test_retained_stage_and_stop(self):
        self.notice.write_bytes(b'unanswered 42\n')
        self.new_ride()
        self.assertFalse(self.notice.exists())
        self.exhaust()
        self.relay.watch(Mock(), lambda: True)
        self.assertFalse(self.notice.exists())


class NoticeHudTests(unittest.TestCase):
    start = client.VehicleClientTests.start
    assert_healthy = client.VehicleClientTests.assert_healthy

    def test_windows_notice_and_ride_end(self):
        self.enterContext(patch('vehicle_actions.time.monotonic', return_value=100.0))
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        events = folder / 'events.txt'
        notice = folder / NOTICE
        relay = VehicleActions(folder, Mock(return_value=None))
        run = self.start("env.vehicle_key='H';env.events_path=" + json.dumps(str(events)))
        run(client.VehicleClientTests.BOARD + 'tick({H=true});tick()')
        self.assertEqual(list(self.lua.globals().actions.values()), ['VEHICLE_ACTION|exit|13'])
        heartbeat = b'VEHICLE_BOUND|13\n'
        with self.assertLogs('vehicle_actions', 'WARNING'):
            for data in (READY + heartbeat + b'VEHICLE_ACTION|exit|13\n', heartbeat, heartbeat, heartbeat):
                with events.open('ab') as stream:
                    stream.write(data)
                self.assertTrue(relay.poll(lambda: True))
        packet = notice.read_bytes()
        self.assertEqual(packet, b'unanswered 13\n')
        for raw, shown in ((b'unanswered 14\n', False), (b'unanswered 13\r\n', True),
                           (b'unanswered 13\njunk', False), (packet, True)):
            with self.subTest(raw=raw):
                notice.write_bytes(raw)
                run('tick();tick()')
                self.assertEqual('Exit not confirmed. Press H to get out again' in self.lua.eval('label.text'), shown)
        run('possess(p);tick();possess(car);tick();tick()')
        self.assertIn('VEHICLE_EXIT_ENDED', list(self.lua.globals().events.values()))
        self.assertNotIn('Exit not confirmed', self.lua.eval('label.text'))

    def test_host_end_and_wreck_retire_only_the_matching_press(self):
        for event in ("service.stationReply(pc,'end|%d|exit')", "service.wreck(pc,'%d')"):
            with self.subTest(event=event):
                run = self.start()
                run(client.VehicleClientTests.BOARD + 'tick({G=true});tick()')
                run(event % 14)
                self.assertNotIn('VEHICLE_EXIT_ENDED', list(self.lua.globals().events.values()))
                run(event % 13)
                run('tick({},5)')
                self.assertIn('VEHICLE_EXIT_ENDED', list(self.lua.globals().events.values()))
                run('service.stop()')
                self.assertEqual(list(self.lua.globals().events.values()).count('VEHICLE_EXIT_ENDED'), 1)

    def test_close_cancels_a_pressed_exit(self):
        run = self.start()
        run(client.VehicleClientTests.BOARD + 'tick({G=true});service.stop()')
        self.assertEqual(list(self.lua.globals().events.values()).count('VEHICLE_EXIT_ENDED'), 1)
