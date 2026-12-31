"""Use the Direct Starter picker without sending directory data to a game view."""
import hidden_windows  # noqa: F401
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import phoenix_menu_panels as panels


class CaptureServerTests(unittest.TestCase):
    def setUp(self):
        src = Path(__file__).resolve().parent / 'experimental/direct-hosting/src'
        with patch.object(sys, 'path', [str(src), *sys.path]):
            from direct_client import RegionalServerPicker
        picker = self.picker = RegionalServerPicker.__new__(RegionalServerPicker)
        self.app = picker.desktop = SimpleNamespace(
            cluster_picker=picker, closing=False, controls_busy=False, busy=False, room=None,
            watch_id=None, game_status='idle', run_async=Mock(return_value=True),
            set_server_selection_status=Mock(), public_panel=SimpleNamespace(pending=set()))
        picker.open_lobby_channel = 'test'
        picker.connected_id = 'current'
        picker.loading = False
        picker.menu, picker.status, picker.on_switch, picker.refresh = Mock(), Mock(), Mock(), Mock()
        picker.choices = [('current', 'Private name', None)]
        picker.directory_rows = {}
        for index in range(1, 13):
            endpoint = {'hostname': f'private{index}.example', 'https_port': 18443}
            ident = f'private-{index}'
            picker.choices.append((ident, 'Private name', endpoint))
            region = 'US East' if index == 1 else 'Private region'
            picker.directory_rows[ident] = ('Private name', region, endpoint, True)

    def test_only_numbered_rows_cross_the_boundary(self):
        first, middle, last = (panels.capture_servers(self.app, page) for page in range(3))
        self.assertEqual([len(first), len(middle), len(last)], [7, 8, 5])
        self.assertEqual(first[0], ('Server 1 - Connected', None))
        self.assertEqual(first[1][0], 'Server 2 - US East')
        self.assertEqual([name for name, _ in first[2:]], ['Server 3', 'Server 4', 'Server 5',
                                                          'Next servers', 'Refresh servers'])
        self.assertEqual([name for name, _ in middle], [f'Server {n}' for n in range(6, 11)]
                         + ['Previous servers', 'Next servers', 'Refresh servers'])
        self.assertEqual([name for name, _ in last], ['Server 11', 'Server 12', 'Server 13',
                                                      'Previous servers', 'Refresh servers'])
        last[-1][1]()
        self.picker.refresh.assert_called_once_with()

    def test_selection_uses_picker_and_checks_the_current_list(self):
        picker = self.picker
        _, select = panels.capture_servers(self.app, 1)[2]
        select()
        self.assertTrue(picker.connecting)
        self.assertEqual(panels.capture_servers(self.app), [('Connecting to server', None)])
        self.app.run_async.assert_called_once()
        ready = self.app.run_async.call_args.args[1]
        ready(('new connection', {}, ''))
        picker.on_switch.assert_called_once_with('new connection', ('private-7', 'Private name'))

        picker.connecting = False
        old = panels.capture_server_identity(self.app)
        picker.choices[7][2]['https_port'] += 1
        self.assertNotEqual(old, panels.capture_server_identity(self.app))
        select()
        self.app.run_async.assert_called_once()
        _, select = panels.capture_servers(self.app, 1)[2]
        picker.choices.reverse()
        select()
        self.app.run_async.assert_called_once()

    def test_stale_actions_do_not_interrupt_a_lobby_or_queue(self):
        app = self.app
        _, select = panels.capture_servers(app)[1]
        for target, attribute, value in [
                (app, 'room', {}), (app, 'watch_id', 'active'), (app, 'controls_busy', True),
                (app.public_panel, 'queued', {}), (app.public_panel, 'cancel_pickup', Mock()),
                (app.public_panel, 'between', ('session', 1)), (app, 'game_status', 'starting')]:
            with self.subTest(attribute=attribute), patch.object(target, attribute, value, create=True):
                self.assertEqual(panels.capture_servers(app), [('Finish current activity to switch', None)])
                select()
        self.picker.loading = True
        self.assertEqual(panels.capture_servers(app), [('Refreshing servers', None)])
        select()
        app.run_async.assert_not_called()

    def test_offline_and_empty_picker(self):
        self.assertEqual(panels.capture_servers(SimpleNamespace()), [('Server selection unavailable', None)])
        self.picker.choices = []
        rows = panels.capture_servers(self.app, 12)
        self.assertEqual(rows[0], ('No listed servers', None))
        rows[1][1]()
        self.picker.refresh.assert_called_once_with()
