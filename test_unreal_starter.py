import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import json
import os
import time
from itertools import count
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
import unittest
from test_tk_cleanup import cleanup_tk_root
from types import SimpleNamespace
from unittest.mock import Mock, patch

from phoenix_menu_panels import (COOKED_ARMOR_INDEX, PAGES, PanelWindow,
                                 packaged_armor_suits, panel_rectangle, requested_page)
from phoenix_retail_start import RetailSession
from phoenix_unreal_start import (HANDOFF, MENU_EXECUTABLE, MENU_PAK,
                                  RECONNECT_SERVER_ENV, close_starter_after_menu, handoff_page)
from release_contract import release_file
from release_installs import STARTER_PAGE_ENV


class UnrealStarter(unittest.TestCase):
    def test_home_scene_selection_and_fallback(self):
        import phoenix_retail_start as retail
        from phoenix_retail_package import HOME_SCENES, read_scene, save_scene
        with TemporaryDirectory() as folder, patch.object(retail, '_store_map') as store, patch.object(retail, 'tell'):
            root = Path(folder)
            self.assertEqual(read_scene(root), 'default')
            (root / 'home-scene.txt').write_bytes(b'../../other')
            self.assertEqual(read_scene(root), 'default')
            with self.assertRaises(ValueError):
                save_scene(root, 'unknown')
            save_scene(root, 'default')
            self.assertEqual(read_scene(root), 'default')
            with patch.object(Path, 'replace', side_effect=PermissionError) as replace:
                with self.assertRaises(PermissionError):
                    save_scene(root, 'default')
                replace.assert_called_once()
            self.assertFalse(list(root.glob('*.tmp')))
            # A scene saved by an older client, and no longer offered, reads as the default home.
            for retired in ('bridge', 'oasis'):
                self.assertNotIn(retired, HOME_SCENES)
                (root / 'home-scene.txt').write_text(retired, encoding='ascii')
                self.assertEqual(read_scene(root), 'default')
            store.return_value = ('/Game/Home',)
            for scene in ('default', 'bridge'):
                self.assertEqual(retail._home_map(root, root, 'home', scene), ('/Game/Home',))
                store.assert_called_with(root, root, 'home', 'Air Arena')  # #929: the label for its message
            store.side_effect = OSError('failed')
            with self.assertRaises(OSError):
                retail._home_map(root, root, 'home', 'default')

    def test_scene_changes_camera_without_replacing_travel_package(self):
        import phoenix_retail_start as retail
        write = Mock()
        with TemporaryDirectory() as folder, patch.dict('sys.modules', {
                'client': SimpleNamespace(write_launcher_script=write), 'client_support': SimpleNamespace(REL='bin')}):
            game = Path(folder).resolve()
            (game / 'Topaz/Content').mkdir(parents=True)
            for scene, package in (('bridge', '/Game/Home'), ('default', '/Game/Community/PhoenixMenu/PhoenixOasis')):
                artifact = game / (scene + package.replace('/', '_'))
                artifact.mkdir()
                retail._stage_home(Path(__file__).parent, game, artifact, package, {}, scene=scene)
                script = write.call_args.args[1]
                self.assertIn('local MENU_MAP = ' + json.dumps(package), script)
                self.assertIn('[nil or MENU_MAP]', script)
        # The camera rig is chosen by the travel package itself.
        scenes = (Path(__file__).parent / 'lua/phoenix_retail_scenes.lua').read_text(encoding='utf-8')
        for package in ('/Game/Community/PhoenixMenu/PhoenixOasis', '/Game/Community/PhoenixMenu/PhoenixBridge'):
            self.assertIn('["' + package + '"]=', scenes)

    def test_retail_start_preserves_saved_screen_mode_and_vsync(self):
        import phoenix_retail_start as retail

        with TemporaryDirectory() as temp, patch.object(retail, 'window_commands', return_value=''):
            base = Path(temp)
            for first_run in (True, False):
                host = Mock(return_value={'exit_code': 0})
                retail._start_game(base, base, '/Game/Menu', base, base, base, host,
                                   fullscreen_default=first_run)
                args = host.call_args.args[1]
                self.assertEqual('-fullscreen' in args, first_run)
                self.assertNotIn('-NoVSync', args)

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
        self.ready = True
        self.exit_code = 0

    def host_menu(self, run, command, root, env, artifact):
        self.assertEqual(command[0], str(self.root / MENU_EXECUTABLE))
        # The standalone test PAK boots its own world. RetailMenu takes a separate path (#746).
        self.assertEqual(command[1], '/Game/Maps/Community/Rollercoaster/Arena_Rollercoaster_2026_P'
                                     '?game=/Script/TribesRecovered.RecoveredFrontEndGameMode')
        self.assertIn('-PhoenixFrontEnd', command)
        self.assertEqual(root, self.root)
        self.assertEqual(env[RECONNECT_SERVER_ENV], self.server_id)
        self.assertIn('-fullscreen', command)
        self.assertEqual([arg for arg in command if arg.startswith('-ExecCmds=')],
                         ['-ExecCmds=t.MaxFPS 30'])
        self.assertFalse(any(arg.startswith(('-windowed', '-ResX=', '-ResY=')) for arg in command))
        self.assertIn(f'-PhoenixStarterPanels={artifact / "panel-page.txt"}', command)
        self.assertFalse(any(arg.startswith('-PhoenixStarterHandoff=') for arg in command))
        artifact.mkdir()
        if self.ready:
            (artifact / 'panel-page.txt').write_bytes(b'home\n')
        return {'status': 'terminal', 'exit_code': self.exit_code}

    def test_fullscreen_host_connects_to_test_and_closes_with_the_menu(self):
        self.assertTrue(close_starter_after_menu(self.root, host=self.host_menu))
        self.assertNotIn(RECONNECT_SERVER_ENV, os.environ)
        self.assertNotIn(STARTER_PAGE_ENV, os.environ)

    def test_reconnect_can_use_the_fullscreen_host(self):
        with patch.dict(os.environ, {RECONNECT_SERVER_ENV: self.server_id}):
            self.assertTrue(close_starter_after_menu(self.root, host=self.host_menu))
            self.assertEqual(os.environ[RECONNECT_SERVER_ENV], self.server_id)

    def test_packaged_retail_home_takes_the_windows_test_entry_point(self):
        manifest = self.root / 'RetailMenu/package.json'
        manifest.parent.mkdir()
        manifest.touch()
        (self.root / MENU_EXECUTABLE).unlink()
        with patch('phoenix_retail_start.start', return_value=True) as start:
            self.assertTrue(close_starter_after_menu(self.root, host=self.host_menu))
            start.assert_called_once_with(self.root, self.host_menu, {})
        self.assertNotIn(RECONNECT_SERVER_ENV, os.environ)

    def test_retail_travel_releases_exchange_files_after_return(self):
        exchange = self.root / 'exchange'
        exchange.mkdir()
        session = RetailSession(self.root, self.root, exchange, 'owned command')
        match_id = 'a' * 32
        session.artifacts = self.root / match_id

        def return_home(_):
            self.assertEqual((exchange / 'match-request.txt').read_text(),
                             f'{match_id}|127.0.0.1:19003|0\n')
            self.assertEqual((exchange / f'match-{match_id}.lua').read_text(), 'match runtime')
            (exchange / f'match-{match_id}.txt').write_text('RETURNED\n')
            return False

        with patch.object(session.stopped, 'wait', side_effect=return_home):
            self.assertEqual(session.travel('127.0.0.1:19003', 'match runtime', self.root), 'finished')
        self.assertEqual(list(exchange.iterdir()), [])
        with self.assertRaisesRegex(ValueError, 'loopback admission proxy'):
            session.travel('192.0.2.1:19003', '', self.root)

    def join_cancelled_at(self, phases):
        """Seconds after the match request at which the Starter asks home to cancel, or None. phases(t) is the state."""
        import phoenix_retail_start
        exchange = self.root / f'exchange-{len(list(self.root.iterdir()))}'
        exchange.mkdir()
        session = RetailSession(self.root, self.root, exchange, 'owned command')
        match_id = 'b' * 32
        session.artifacts = self.root / match_id
        now, cancelled = [0], []

        def wait(_):
            now[0] += 1
            if phases(now[0]):
                (exchange / f'match-{match_id}.txt').write_text(phases(now[0]) + '\n')
            if (exchange / 'match-cancel.txt').exists() and not cancelled:
                cancelled.append(now[0] - 1)
            return bool(cancelled) or now[0] > 400

        with (patch.object(phoenix_retail_start.time, 'monotonic', lambda: now[0]),
              patch.object(session.stopped, 'wait', side_effect=wait)):
            session.travel('127.0.0.1:19003', 'match runtime', self.root)
        return cancelled[0] if cancelled else None

    def test_a_join_that_is_loading_the_match_map_gets_longer_but_a_stuck_one_still_ends(self):
        # Home never starts connecting: cancelled after 90 seconds, as before.
        self.assertEqual(self.join_cancelled_at(lambda t: ''), 91)
        # Connecting and loading the match map on a slow PC: not cancelled at 90, still ended if it never loads.
        self.assertEqual(self.join_cancelled_at(lambda t: 'CONNECTING' if t > 5 else ''), 241)
        # In the match world in time: never cancelled.
        self.assertIsNone(self.join_cancelled_at(lambda t: 'CONNECTING' if t < 150 else 'PLAYING'))

    def test_incompatible_or_failed_fullscreen_menu_reports_the_failure(self):
        self.ready = False
        with self.assertRaisesRegex(OSError, 'does not support in-window'):
            close_starter_after_menu(self.root, host=self.host_menu)
        self.exit_code = 1
        with self.assertRaisesRegex(OSError, 'exited with code 1'):
            close_starter_after_menu(self.root, host=self.host_menu)
        self.assertNotIn(RECONNECT_SERVER_ENV, os.environ)

    def test_panel_requests_are_allowlisted_single_lines(self):
        path = self.root / 'panel-page.txt'
        self.assertIsNone(requested_page(path))
        for page in PAGES:
            with self.subTest(page=page):
                path.write_bytes(page.encode('ascii') + b'\n')
                self.assertEqual(requested_page(path), page)
        for payload in (b'unknown\n', b'maps\nsettings\n', b'maps', b'\xff\n', b'maps\n' * 20):
            with self.subTest(payload=payload):
                path.write_bytes(payload)
                self.assertIsNone(requested_page(path))

    def test_play_opens_the_full_workspace_on_the_first_request(self):
        panels = PanelWindow.__new__(PanelWindow)
        panels.request = self.root / 'panel-page.txt'
        panels.status_file = self.root / 'panel-status.txt'
        panels.page = None
        panels.stopped = Mock()
        panels.stopped.is_set.return_value = False
        panels.user = Mock()
        panels.position = Mock()
        desktop, navigate = Mock(), Mock()

        panels.request.write_bytes(b'home\n')
        panels.start(desktop, navigate, 42)
        desktop.show_fullscreen_scene.assert_called_once_with()
        navigate.assert_not_called()

        panels.request.write_bytes(b'play\n')
        tick = desktop.schedule_ui.call_args.args[1]
        tick()
        tick()

        navigate.assert_called_once_with(desktop, 'play')
        desktop.set_play_entry_mode.assert_called_once_with(None)
        desktop.show_fullscreen_scene.assert_called_once_with()
        panels.position.assert_called_with(desktop, 42, 'play')

    def test_menu_recovers_after_borderless_transition(self):
        panels = PanelWindow.__new__(PanelWindow)
        panels.user, panels.moves, panels.hwnd, panels.placement = Mock(), Mock(), 7, None
        panels.user.IsIconic.return_value = False
        size = [1920, 1080]

        def bounds(_, rect):
            rect._obj.right, rect._obj.bottom = size
            return True

        panels.user.GetClientRect.side_effect = bounds
        desktop = Mock(settings_window=None)
        desktop.fullscreen_status.winfo_reqheight.return_value = 35
        for page in ('settings', 'play', 'maps', 'stats'):
            with self.subTest(page=page):
                panels.user.IsWindowVisible.side_effect = None
                panels.user.IsWindowVisible.return_value = True
                panels.placement = None
                panels.moves.reset_mock()
                panels.position(desktop, 42, page)
                move = panels.moves.put.call_args
                panels.position(desktop, 42, page)
                self.assertEqual(panels.moves.put.call_count, 1)
                panels.user.IsWindowVisible.side_effect = lambda handle: handle != panels.hwnd
                panels.position(desktop, 42, page)
                self.assertEqual(panels.moves.put.call_args_list, [move, move])
                panels.user.IsIconic.return_value = True
                panels.position(desktop, 42, page)
                panels.user.IsIconic.return_value = False
                size[:] = [1, 1]
                panels.position(desktop, 42, page)
                self.assertEqual(panels.moves.put.call_count, 2)
                size[:] = [1920, 1080]
                panels.user.IsWindowVisible.side_effect = None
                panels.position(desktop, 42, page)
                self.assertEqual(panels.moves.put.call_args_list, [move] * 3)

    def panel_session(self):
        panels = PanelWindow.__new__(PanelWindow)
        panels.request = self.root / 'panel-page.txt'
        panels.status_file = self.root / 'panel-status.txt'
        panels.request.write_bytes(b'play\n')
        panels.hwnd, panels.parent, panels.game_pid = 7, 42, 1234
        panels.page, panels.placement, panels.retail_session = None, None, Mock()
        panels.moves, panels.user, panels.stopped = SimpleQueue(), Mock(), Mock()
        panels.stopped.is_set.return_value = False
        user = panels.user
        user.GetForegroundWindow.return_value = 42
        user.GetAncestor.side_effect = lambda hwnd, _: 42 if hwnd == 12 else hwnd
        user.GetWindowThreadProcessId.side_effect = lambda hwnd, _: 5 if hwnd in (7, 13) else 6
        user.IsWindowVisible.return_value = True
        user.IsIconic.return_value = False
        user.GetParent.return_value = 42
        user.GetDpiForWindow.return_value = 96
        user.GetWindowDpiAwarenessContext.return_value = -4
        user.GetThreadDpiAwarenessContext.return_value = -4

        def bounds(_, rect):
            rect._obj.right, rect._obj.bottom = 1920, 1080
            return True

        user.GetClientRect.side_effect = bounds
        desktop = Mock(settings_window=None)
        desktop.fullscreen_status.winfo_reqheight.return_value = 35
        return panels, desktop

    @patch("phoenix_menu_panels.time", wraps=time)
    def test_alt_tab_hides_panels_and_restores_the_same_page(self, clock):
        from phoenix_menu_panels import atomic_bytes

        # Poll past the asynchronous positioning grace period.
        clock.monotonic.side_effect = count()

        panels, desktop = self.panel_session()
        marker = self.root / 'menu-focus.txt'
        navigate = Mock()
        panels.start(desktop, navigate, 42)
        tick = desktop.schedule_ui.call_args.args[1]
        show = panels.moves.get_nowait()
        self.assertIsNotNone(show[1])

        def read_applied_position(_, rect):
            left, top, width, height = show[1]
            rect._obj.left, rect._obj.top = left, top
            rect._obj.right, rect._obj.bottom = left + width, top + height
            return True

        # Dequeuing the initial move stands in for the Windows surface worker applying it.
        panels.user.GetWindowRect.side_effect = read_applied_position
        with patch('phoenix_menu_panels.atomic_bytes', wraps=atomic_bytes) as write:
            for hwnd in (7, 12, 13, 42):  # panel, owned dialog, Tk dropdown, game
                panels.user.GetForegroundWindow.return_value = hwnd
                tick()
            self.assertTrue(panels.moves.empty())
            write.assert_not_called()
            panels.user.GetForegroundWindow.return_value = 99  # unrelated app, game still visible
            tick()
            self.assertEqual(panels.moves.get_nowait(), (7, None, None))
            self.assertEqual(marker.read_bytes(), b'inactive')
            panels.user.IsWindowVisible.side_effect = lambda hwnd: hwnd != 7
            desktop.fullscreen_status.winfo_reqheight.return_value = 90
            tick()
            self.assertTrue(panels.moves.empty())
            self.assertEqual(write.call_count, 1)
            panels.user.GetForegroundWindow.return_value = 42
            # Windows may already have restored the popup at the wrong place.
            panels.user.IsWindowVisible.side_effect = None
            tick()
            tick()
            self.assertEqual(panels.moves.get_nowait(), show)
            self.assertTrue(panels.moves.empty())
            self.assertRegex(marker.read_bytes(), rb'^active:\d+$')
            self.assertEqual(write.call_count, 2)
        navigate.assert_called_once_with(desktop, 'play')
        panels.user.SetForegroundWindow.assert_not_called()

    def test_panel_worker_uses_measured_coordinates_on_scaled_displays(self):
        for monitor_dpi in (96, 120, 144, 168, 192):
            for left, top in ((0, 0), (110, 90), (-2100, -80)):
                with self.subTest(dpi=monitor_dpi, origin=(left, top)):
                    panels, desktop = self.panel_session()
                    user = panels.user
                    # The replacement game window and worker are DPI unaware.
                    # Tk still measures in per-monitor physical coordinates.
                    user.GetWindowDpiAwarenessContext.return_value = -1
                    user.GetDpiForWindow.return_value = 96  # unaware regardless of monitor
                    worker_context = -1
                    actual = []

                    def switch_context(context):
                        nonlocal worker_context
                        previous, worker_context = worker_context, context
                        return previous

                    def origin(_, point):
                        point._obj.x, point._obj.y = left, top
                        return True

                    def place(hwnd, after, x, y, w, h, flags):
                        scale = monitor_dpi / 96 if worker_context == -1 else 1
                        actual.append(tuple(round(v * scale) for v in (x, y, w, h)))
                        return True

                    user.ClientToScreen.side_effect = origin
                    user.SetThreadDpiAwarenessContext.side_effect = switch_context
                    user.SetWindowPos.side_effect = place
                    panels.position(desktop, 42, 'play')
                    panels.moves.put(None)
                    panels.move_surface()
                    self.assertEqual(actual, [(left + 451, top + 59, 1421, 993)])

    def test_panel_repairs_external_drift_with_unchanged_game_bounds(self):
        panels, desktop = self.panel_session()
        actual = [451, 59, 1872, 1052]

        def bounds(hwnd, rect):
            self.assertEqual(hwnd, panels.hwnd)
            r = rect._obj
            r.left, r.top, r.right, r.bottom = actual
            return True

        panels.user.GetWindowRect.side_effect = bounds
        with patch('phoenix_menu_panels.time.monotonic', return_value=0) as clock:
            def poll(at):
                clock.return_value = at
                panels.position(desktop, 42, 'play')
                panels.moves.put(None)
                panels.move_surface()
                return panels.user.SetWindowPos.call_count

            self.assertEqual(poll(0), 1)
            self.assertEqual(poll(1), 1)
            actual[:] = [677, 89, 2809, 1579]  # externally displaced and resized
            self.assertEqual(poll(2), 2)
            self.assertEqual(poll(2.1), 2)  # asynchronous move still settling
            self.assertEqual(panels.user.SetWindowPos.call_args.args[2:6], (451, 59, 1421, 993))
            actual[:] = [450, 60, 1872, 1053]  # fractional scaling rounding
            self.assertEqual(poll(3), 2)
            actual[2] += 350  # size alone can drift too
            self.assertEqual(poll(4), 3)
            for tick in range(1, 31):
                poll(4 + tick / 10)
            self.assertLessEqual(panels.user.SetWindowPos.call_count, 6)
            panels.user.SetForegroundWindow.assert_not_called()

    def test_panel_worker_rechecks_focus_and_dpi(self):
        panels, desktop = self.panel_session()
        user = panels.user

        def drain():
            panels.moves.put(None)
            panels.move_surface()

        panels.position(desktop, 42, 'play')
        user.GetForegroundWindow.return_value = 99
        drain()  # Alt+Tab between measuring and posting the move.
        user.SetWindowPos.assert_not_called()
        user.ShowWindowAsync.assert_called_once_with(7, 0)
        user.GetForegroundWindow.return_value = 42
        panels.hide_surface()
        panels.position(desktop, 42, 'play')
        user.GetDpiForWindow.return_value = 144
        panels.position(desktop, 42, 'play')
        drain()  # Only the latest move should survive, even at identical dimensions.
        user.SetThreadDpiAwarenessContext.assert_called_once_with(-4)
        user.SetWindowPos.assert_called_once()
        self.assertTrue(user.SetWindowPos.call_args.args[-1] & 0x0010)  # SWP_NOACTIVATE
        user.ShowWindowAsync.assert_called_once()
        user.GetDpiForWindow.return_value = 96
        panels.position(desktop, 42, 'play')
        self.assertFalse(panels.moves.empty())
        panels.request.write_bytes(b'match\n')
        drain()
        user.SetWindowPos.assert_called_once()
        self.assertEqual(user.ShowWindowAsync.call_count, 2)
        user.SetForegroundWindow.assert_not_called()

    def test_match_rehides_restored_popup_and_background_cannot_take_keys(self):
        panels, desktop = self.panel_session()
        user, navigate = panels.user, Mock()
        panels.keeps_focus = True
        user.GetWindowLongW.return_value = 0
        panels.request.write_bytes(b'match\n')
        panels.start(desktop, navigate, 42)
        tick = desktop.schedule_ui.call_args.args[1]
        self.assertEqual(panels.moves.get_nowait(), (7, None, None))
        user.IsWindowVisible.side_effect = lambda hwnd: hwnd != 7
        tick()
        self.assertTrue(panels.moves.empty())
        user.IsWindowVisible.side_effect = None
        tick()  # owner restored a visible panel while still playing
        self.assertEqual(panels.moves.get_nowait(), (7, None, None))
        panels.request.write_bytes(b'')  # transient gap while swapping pages
        tick()
        self.assertEqual(panels.moves.get_nowait(), (7, None, None))
        self.assertEqual((self.root / 'menu-focus.txt').read_bytes(), b'inactive')
        field = Mock(winfo_class=lambda: 'Entry', cget=lambda _: 'normal')
        panels.clicked(SimpleNamespace(widget=field))
        user.GetForegroundWindow.return_value = 99
        panels.request.write_bytes(b'code\n')
        tick()
        panels.clicked(SimpleNamespace(widget=field))
        navigate.assert_not_called()
        desktop.code_entry.focus_set.assert_not_called()
        field.focus_force.assert_not_called()
        user.SetForegroundWindow.assert_not_called()
        panels.retail_session = None
        with patch('phoenix_menu_panels.atomic_bytes') as write:
            panels.publish_focus(True)
            write.assert_not_called()

    def test_focus_retry_and_fresh_generation_when_lua_sleeps_through_alt_tab(self):
        panels, _ = self.panel_session()
        marker = self.root / 'menu-focus.txt'
        with patch('phoenix_menu_panels.atomic_bytes', side_effect=PermissionError):
            panels.publish_focus(False)
        panels.publish_focus(False)
        self.assertEqual(marker.read_bytes(), b'inactive')
        with patch('phoenix_menu_panels.time.monotonic_ns', side_effect=(123, 456)):
            panels.publish_focus(True)
            self.assertEqual(marker.read_bytes(), b'active:123')
            panels.publish_focus(False)
            panels.publish_focus(True)
            self.assertEqual(marker.read_bytes(), b'active:456')

    def test_replaced_game_window_reattaches_the_same_menu(self):
        panels = PanelWindow.__new__(PanelWindow)
        panels.request = self.root / 'panel-page.txt'
        panels.status_file = self.root / 'panel-status.txt'
        panels.hwnd, panels.parent, panels.game_pid = 7, 42, 1234
        panels.page, panels.placement = None, None
        panels.user, panels.stopped, panels.position = Mock(), Mock(), Mock()
        panels.stopped.is_set.return_value = False
        panels.user.IsIconic.return_value = False
        panels.moves = Mock()
        panels.user.GetForegroundWindow.return_value = 52
        panels.user.IsWindowVisible.side_effect = lambda hwnd: hwnd != 42
        panels.user.GetParent.side_effect = lambda hwnd: 52 if panels.user.SetWindowLongPtrW.called else 42
        panels.menu_window = Mock(side_effect=[None, 52])
        desktop, navigate = Mock(), Mock()
        panels.request.write_bytes(b'settings\n')
        panels.start(desktop, navigate, 42)
        tick = desktop.schedule_ui.call_args.args[1]
        tick()
        panels.menu_window.assert_called_with(1234)
        self.assertEqual(panels.parent, 52)
        panels.position.assert_called_with(desktop, 52, 'settings')
        for page in ('play', 'maps', 'stats', 'armor', 'about', 'settings'):
            panels.request.write_bytes((page + '\n').encode('ascii'))
            tick()
            navigate.assert_called_with(desktop, page)
            panels.position.assert_called_with(desktop, 52, page)
        desktop.close.assert_not_called()

    def test_lost_window_does_not_interrupt_match_and_menu_errors_keep_polling(self):
        panels = PanelWindow.__new__(PanelWindow)
        panels.request = self.root / 'panel-page.txt'
        panels.status_file = self.root / 'panel-status.txt'
        panels.hwnd, panels.parent, panels.game_pid = 7, 42, 1234
        panels.user, panels.stopped, panels.position = Mock(), Mock(), Mock()
        panels.moves, panels.retail_session = Mock(), Mock()
        panels.stopped.is_set.return_value = False
        panels.user.IsIconic.return_value = False
        panels.user.GetParent.return_value = 42
        panels.user.GetForegroundWindow.return_value = 42
        panels.page = None
        desktop, navigate = Mock(), Mock()
        panels.request.write_bytes(b'home\n')
        panels.start(desktop, navigate, 42)
        tick = desktop.schedule_ui.call_args.args[1]
        panels.request.write_bytes(b'settings\n')
        panels.position.side_effect = OSError('temporary display failure')
        desktop.schedule_ui.reset_mock()
        with self.assertRaises(OSError):
            tick()
        desktop.schedule_ui.assert_called_once_with(100, tick)
        panels.position.side_effect = None
        panels.request.write_bytes(b'play\n')
        tick()
        self.assertEqual(panels.page, 'play')
        panels.user.IsWindow.return_value = False
        panels.request.write_bytes(b'match\n')
        tick()
        desktop.close.assert_not_called()
        panels.request.write_bytes(b'home\n')
        tick()
        desktop.close.assert_called_once_with()
        self.assertTrue(panels.surface_lost)

    def test_fullscreen_tables_use_the_workspace_and_armory_fits_its_controls(self):
        for width, height in ((1280, 720), (1920, 1080), (3440, 1440)):
            with self.subTest(size=(width, height)):
                for page in ('play', 'matches', 'maps', 'public', 'ranked', 'stats'):
                    x, y, w, h = panel_rectangle(page, width, height)
                    self.assertGreater(x, width * .22)
                    self.assertGreater(w, width * .71)
                    self.assertGreater(h, height * .76)
                    self.assertLessEqual(x + w, width)
                    self.assertLessEqual(y + h, height)
                _, top, _, dock_height = panel_rectangle('armor', width, height, 172)
                self.assertEqual(dock_height, 172)
                self.assertGreater(top, height * .63)

    def test_panels_and_status_stay_in_small_and_ultrawide_viewports(self):
        for width, height in ((640, 480), (800, 600), (1280, 720), (1920, 1080), (3440, 1440), (5120, 1440)):
            for page in PAGES:
                with self.subTest(size=(width, height), page=page):
                    x, y, w, h = panel_rectangle(page, width, height, footer_height=92)
                    self.assertGreaterEqual(x, round(width * .23))
                    self.assertGreaterEqual(y, 0)
                    self.assertLessEqual(x + w, width)
                    self.assertLessEqual(y + h, height)
                    self.assertGreaterEqual(h, 92)
                    if page == 'home':
                        self.assertEqual(h, 92)
                        self.assertLessEqual(w, 530)
                    if page in ('play', 'matches') and width == 5120:
                        self.assertGreater(w, 2400)
                        self.assertLess(w, 2600)

    def test_cooked_armor_index_loads_class_and_key_from_package(self):
        index = self.root / COOKED_ARMOR_INDEX
        self.assertEqual(packaged_armor_suits(self.root), frozenset())
        index.write_text(json.dumps({
            'Light': {'bloodtiger': {'parts': ['/Game/Phoenix/Armor/Arms.Arms',
                                              '/Game/Phoenix/Armor/Chest.Chest'],
                                    'attachment': '/Game/Phoenix/Armor/Pack.Pack'}},
            'Medium': {'unsafe': '/Script/TribesRecovered.RecoveredCTFCharacter'},
            'Heavy': {'default': '/Game/Phoenix/Armor/Heavy/Default.Default'},
        }), encoding='utf-8')
        self.assertEqual(packaged_armor_suits(self.root), {('Light', 'bloodtiger'), ('Heavy', 'default')})

    def test_catalog_armors_resolve_shared_parts_and_their_dye(self):
        index = self.root / COOKED_ARMOR_INDEX
        part = {kind: f'/Game/Phoenix/Armor/{kind}.{kind}' for kind in ('mesh', 'normal', 'curvature')}
        recipe = {'parts': ['1', '2'], 'attachment': '3', 'dye': 'red'}
        index.write_text(json.dumps({
            'version': 2,
            'parts': dict.fromkeys(('1', '2', '3'), part),
            'dyes': {'red': '/Game/Phoenix/Armor/Red.Red'},
            'suits': {'Light': {'bloodtiger': recipe, 'missing': dict(recipe, dye='absent')},
                      'Medium': {}, 'Heavy': {}},
        }), encoding='utf-8')
        self.assertEqual(packaged_armor_suits(self.root), {('Light', 'bloodtiger')})

    def test_on_linux_the_game_keeps_focus_unless_the_switch_restores_the_windows_way(self):
        from phoenix_menu_panels import game_keeps_focus

        self.assertTrue(game_keeps_focus({}, wine=True))
        self.assertFalse(game_keeps_focus({'PHOENIX_PANEL_ACTIVATES': '1'}, wine=True))
        self.assertTrue(game_keeps_focus({'PHOENIX_PANEL_ACTIVATES': '0'}, wine=True))
        self.assertFalse(game_keeps_focus({}, wine=False))  # Windows is unchanged

    def test_only_a_field_the_player_can_type_in_takes_the_keyboard(self):
        from phoenix_menu_panels import takes_typing

        def widget(kind, state):
            return SimpleNamespace(winfo_class=lambda: kind, cget=lambda _option: state)

        for kind in ('Entry', 'TEntry', 'TSpinbox', 'Text'):
            self.assertTrue(takes_typing(widget(kind, 'normal')), kind)
        for kind, state in (('TCombobox', 'readonly'), ('Entry', 'disabled'), ('Treeview', 'normal'),
                            ('TButton', 'normal')):
            self.assertFalse(takes_typing(widget(kind, state)), kind)
        self.assertFalse(takes_typing('.popdown.f.l'))  # Tk hands over a name for a window it made itself

    @unittest.skipUnless(os.name == 'nt', 'Uses a real Windows window procedure')
    def test_a_click_does_not_activate_the_panel_until_the_player_types(self):
        import ctypes
        from ctypes import wintypes
        import tkinter as tk
        from phoenix_menu_panels import MA_NOACTIVATE, WM_ACTIVATE, WM_MOUSEACTIVATE

        root = tk.Tk()
        cleanup_tk_root(self, root)
        root.withdraw()
        root.update_idletasks()
        panels = PanelWindow(self.root / 'panel-page.txt', Mock(), set())
        hwnd = panels.user.GetParent(root.winfo_id())
        panels.hwnd, panels.parent, panels.keeps_focus = hwnd, hwnd, True
        self.assertTrue(panels.guard_activation(hwnd))
        send = panels.user.SendMessageW
        send.restype, send.argtypes = wintypes.LPARAM, (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        click = 1 | 0x0201 << 16  # in the client area, left button down
        self.assertEqual(send(hwnd, WM_MOUSEACTIVATE, hwnd, click), MA_NOACTIVATE)
        panels.typing = True
        self.assertNotEqual(send(hwnd, WM_MOUSEACTIVATE, hwnd, click), MA_NOACTIVATE)  # Tk's own answer
        send(hwnd, WM_ACTIVATE, 0, 0)  # the player clicked the game
        self.assertFalse(panels.typing)
        self.assertEqual(send(hwnd, WM_MOUSEACTIVATE, hwnd, click), MA_NOACTIVATE)
        root.update()  # Tk still gets every other message
        self.assertTrue(ctypes.windll.user32.IsWindow(hwnd))
        # The real case: the click arrives from the system while Tk's own loop is running.
        answers = []

        def from_outside():
            answers.append(send(hwnd, WM_MOUSEACTIVATE, hwnd, click))
            root.after(0, root.quit)

        from threading import Thread
        outside = Thread(target=from_outside)
        root.after(50, outside.start)
        root.after(5000, root.quit)
        root.mainloop()
        outside.join(5)
        self.assertEqual(answers, [MA_NOACTIVATE])

    @unittest.skipUnless(os.name == 'nt', 'Uses real Windows windows')
    def test_the_embedded_panel_is_guarded_on_linux_and_left_alone_on_windows(self):
        from ctypes import wintypes
        import tkinter as tk
        import phoenix_menu_panels
        from phoenix_menu_panels import GWL_EXSTYLE, MA_NOACTIVATE, WM_MOUSEACTIVATE, WS_EX_NOACTIVATE

        for linux in (True, False):
            with self.subTest(linux=linux):
                game = tk.Tk()  # stands in for the game's window
                cleanup_tk_root(self, game)
                game.geometry('960x620')
                game.update()
                root = tk.Toplevel(game)
                panels = PanelWindow(self.root / 'panel-page.txt', Mock(), set())
                parent = panels.user.GetParent(game.winfo_id())
                with (patch.object(phoenix_menu_panels, 'game_keeps_focus', return_value=linux),
                      patch('builtins.print')):
                    panels.embed(root, parent)
                send = panels.user.SendMessageW
                send.restype = wintypes.LPARAM
                send.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
                answer = send(panels.hwnd, WM_MOUSEACTIVATE, panels.hwnd, 1 | 0x0201 << 16)
                guarded = bool(panels.user.GetWindowLongW(panels.hwnd, GWL_EXSTYLE) & WS_EX_NOACTIVATE)
                self.assertEqual((panels.keeps_focus, guarded, answer == MA_NOACTIVATE), (linux, linux, linux))

    def test_a_text_field_takes_the_keyboard_and_any_other_click_gives_it_back(self):
        from phoenix_menu_panels import WS_EX_NOACTIVATE

        panels = PanelWindow.__new__(PanelWindow)
        panels.user, panels.hwnd, panels.parent, panels.keeps_focus = Mock(), 7, 42, True
        panels.page = 'code'
        panels.user.GetForegroundWindow.return_value = 7
        style = {'value': 0x80 | WS_EX_NOACTIVATE}
        panels.user.GetWindowLongW.side_effect = lambda *_: style['value']
        panels.user.SetWindowLongW.side_effect = lambda _hwnd, _index, value: style.update(value=value)
        field = Mock(winfo_class=lambda: 'Entry', cget=lambda _option: 'normal')
        row = Mock(winfo_class=lambda: 'Treeview', cget=lambda _option: 'normal')

        panels.clicked(SimpleNamespace(widget=row))  # browsing never touches focus
        field.focus_force.assert_not_called()
        panels.user.SetForegroundWindow.assert_not_called()

        panels.clicked(SimpleNamespace(widget=field))
        self.assertTrue(panels.typing)
        self.assertFalse(style['value'] & WS_EX_NOACTIVATE)
        field.focus_force.assert_called_once_with()
        panels.clicked(SimpleNamespace(widget=field))  # a second click in the field changes nothing
        field.focus_force.assert_called_once_with()

        panels.clicked(SimpleNamespace(widget=row))
        self.assertFalse(panels.typing)
        self.assertTrue(style['value'] & WS_EX_NOACTIVATE)
        panels.user.SetForegroundWindow.assert_called_once_with(42)  # the game

    def test_armor_marker_keeps_each_class_and_preserves_preview_data(self):
        panels = PanelWindow.__new__(PanelWindow)
        panels.armory = self.root / 'armory'
        panels.published = {}
        model = SimpleNamespace(count=3, width=4, height=2,
                                vertices=bytes(3 * 12 * 4), texture=bytes(range(24)))
        panels.publish_model('Light', 'bloodeagle', 'Blood Eagle', None)
        panels.publish_model('Heavy', 'azure', 'Azure', model)
        first = json.loads((panels.armory / 'Heavy.json').read_bytes())
        raw = (panels.armory / first['model']).read_bytes()
        self.assertEqual(raw[-len(model.texture):], model.texture)
        panels.publish_model('Heavy', 'aether', 'Aether', model)
        newest = json.loads((panels.armory / 'Heavy.json').read_bytes())
        self.assertNotEqual(first['model'], newest['model'])
        self.assertEqual(newest['key'], 'aether')
        self.assertEqual(json.loads((panels.armory / 'Light.json').read_bytes())['key'], 'bloodeagle')

    def test_standalone_preview_still_understands_a_legacy_handoff(self):
        self.assertEqual(handoff_page(HANDOFF), 'play')
        self.assertEqual(handoff_page(HANDOFF + b'maps\n'), 'maps')
        with self.assertRaises(ValueError):
            handoff_page(HANDOFF + b'maps\nsettings\n')

    def test_classic_option_and_a_stable_release_without_the_menu_skip_it(self):
        with patch.dict(os.environ, {'PHOENIX_STARTER_CLASSIC': '1'}):
            self.assertFalse(close_starter_after_menu(self.root, host=lambda *args: self.fail('opened classic')))
        (self.root / 'RELEASE.json').write_bytes(release_file('stable', '2026.12.04.007'))
        self.assertFalse(close_starter_after_menu(self.root, host=lambda *args: self.fail('opened stable')))

    def retail_release(self, channel):
        manifest = self.root / 'RetailMenu/package.json'
        manifest.parent.mkdir()
        manifest.touch()
        (self.root / 'RELEASE.json').write_bytes(release_file(channel, '2026.12.11.011'))

    def test_release_offer_precedes_map_and_retail_start(self):
        import phoenix_retail_start as retail
        from release_contract import RELEASE_CAPABILITY
        from release_channel import LAUNCH_ENV
        self.retail_release('test')
        order = []
        lobby = Mock()
        next_tag = 'test-v2026.12.11.012'
        announcement = dict(channel='test', version='2026.12.11.012', client=next_tag)
        lobby.capabilities.return_value = {RELEASE_CAPABILITY: announcement}
        lobby.close.side_effect = lambda: order.append('closed')

        def relaunch(folder, *, reconnect_server):
            self.assertEqual(os.environ.get(retail.SKIP_RELEASE_ENV), '1')
            order.append('relaunch')

        def install(root, tag, progress):
            self.assertEqual(tag, next_tag)
            self.assertEqual(os.environ[LAUNCH_ENV], 'test')
            order.append('install')
            return self.root / tag

        with (patch.dict(os.environ, {LAUNCH_ENV: 'test'}),
              patch.dict('sys.modules', direct_client=SimpleNamespace(
                  preferred_group_lobby=lambda _: (lobby, (self.server_id, 'test')))),
              patch.object(retail, '_load_package', return_value=('home', {})),
              patch('startup_paths.installation_options', return_value=(None, self.root / 'workspace')),
              patch('client_support.discover_game', return_value=self.root.parent / 'Steam'),
              patch('client_support.verify_game') as verify,
              patch('native_resource_gate.native_resources'),
              patch.object(retail, '_start_game') as game,
              patch.object(retail, 'confirm_release', return_value=True) as ask,
              patch('map_sync.MapSync') as sync,
              patch('release_installs.with_status_window', side_effect=lambda fn, **_: fn(Mock(), None)),
              patch('release_installs.switch_release', side_effect=install),
              patch('release_installs.launch_install', side_effect=relaunch) as launch):
            self.assertTrue(close_starter_after_menu(self.root))
            self.assertEqual(order, ['closed', 'install', 'relaunch'])
            self.assertNotIn(retail.SKIP_RELEASE_ENV, os.environ)
            verify.assert_not_called()
            game.assert_not_called()
            sync.assert_not_called()
            launch.assert_called_once_with(self.root / next_tag, reconnect_server=self.server_id)
            ask.assert_called_once()

    def test_prelaunch_offer_respects_channel_decline_and_one_attempt(self):
        import phoenix_retail_start as retail
        from release_contract import RELEASE_CAPABILITY
        from release_channel import LAUNCH_ENV
        self.retail_release('test')
        def caps(channel='test', version='2026.12.11.012'):
            tag = ('test-v' if channel == 'test' else 'v') + version
            return {RELEASE_CAPABILITY: dict(channel=channel, version=version, client=tag)}
        with patch.object(retail, 'confirm_release', return_value=False) as ask:
            for value in ({}, caps('stable'), caps(version='2026.12.11.011')):
                retail.check_release(self.root, value, None)
            with patch.dict(os.environ, {LAUNCH_ENV: 'stable'}):
                retail.check_release(self.root, caps(), None)
            with patch.dict(os.environ, {retail.SKIP_RELEASE_ENV: '1'}):
                retail.check_release(self.root, caps(), None)
                self.assertNotIn(retail.SKIP_RELEASE_ENV, os.environ)
            ask.assert_not_called()
            retail.check_release(self.root, caps(), None)
            ask.assert_called_once()

    def test_failed_login_cannot_trigger_a_release_switch(self):
        import phoenix_retail_start as retail
        self.retail_release('test')
        with (patch.dict('sys.modules', direct_client=SimpleNamespace(
                  preferred_group_lobby=Mock(side_effect=OSError('offline')))),
              patch.object(retail, 'confirm_release') as ask,
              self.assertRaisesRegex(OSError, 'offline')):
            retail._store_map(self.root, self.root / 'workspace', 'home')
        ask.assert_not_called()

    def test_failed_update_starts_current_game_once(self):
        import phoenix_retail_start as retail
        self.retail_release('test')
        calls = []
        def start(root, host, progress):
            if not os.environ.pop(retail.SKIP_RELEASE_ENV, None):
                calls.append('offer')
                raise retail.ReleaseUpdateNeeded('test-v2026.12.11.012', self.server_id)
            calls.append('game')
            return True
        with (patch.object(retail, 'start', start),
              patch.object(retail, 'update_notice') as notice,
              patch('release_installs.with_status_window', side_effect=lambda fn, **_: fn(Mock(), None)),
              patch('release_installs.switch_release', side_effect=OSError('offline')),
              patch('release_installs.launch_install') as launch):
            self.assertTrue(close_starter_after_menu(self.root))
            self.assertEqual(calls, ['offer', 'game'])
            notice.assert_called_once()
            launch.assert_not_called()

    def test_a_stable_release_with_the_menu_starts_in_it_on_production(self):
        self.retail_release('stable')
        servers = json.loads((self.root / 'servers/server-group.json').read_bytes())['servers']
        production = next(server['server_id'] for server in servers if server['role'] == 'production')
        seen = []

        def start(root, host, progress):
            seen.append(os.environ.get(RECONNECT_SERVER_ENV))
            return True

        with patch('phoenix_retail_start.start', side_effect=start):
            self.assertTrue(close_starter_after_menu(self.root, host=self.host_menu))
            # The sign-in picks among the production servers itself; a test server is never named.
            with patch.dict(os.environ, {RECONNECT_SERVER_ENV: self.server_id}):
                self.assertTrue(close_starter_after_menu(self.root, host=self.host_menu))
            with patch.dict(os.environ, {RECONNECT_SERVER_ENV: production}):
                self.assertTrue(close_starter_after_menu(self.root, host=self.host_menu))
        self.assertEqual(seen, [None, self.server_id, production])
        self.assertNotIn(RECONNECT_SERVER_ENV, os.environ)
        with patch.dict(os.environ, {'PHOENIX_STARTER_CLASSIC': '1'}):
            self.assertFalse(close_starter_after_menu(self.root, host=self.host_menu))

    def test_a_menu_that_fails_before_the_game_begins_can_fall_back_to_the_classic_launcher(self):
        from native_resource_gate import NativeResourceBusy
        from phoenix_unreal_start import MenuNotStarted

        def before(root, host, progress):
            raise RuntimeError('The test map catalog\ndoes not contain home.')

        def after(root, host, progress):
            progress['game_started'] = True
            raise OSError('The retail Phoenix home exited with code 3.')

        for channel in ('stable', 'test'):
            with self.subTest(channel=channel):
                self.retail_release(channel)
                with patch('phoenix_retail_start.start', side_effect=before), \
                     self.assertRaisesRegex(MenuNotStarted, '^The test map catalog does not contain home.$'):
                    close_starter_after_menu(self.root, host=self.host_menu)
                with patch('phoenix_retail_start.start', side_effect=after), \
                     self.assertRaisesRegex(OSError, 'exited with code 3'):
                    close_starter_after_menu(self.root, host=self.host_menu)  # the game ran: not a fallback
                with patch('phoenix_retail_start.start', side_effect=NativeResourceBusy('busy')), \
                     self.assertRaisesRegex(NativeResourceBusy, 'Map Tool map build'):
                    close_starter_after_menu(self.root, host=self.host_menu)
                (self.root / 'RetailMenu/package.json').unlink()
                (self.root / 'RetailMenu').rmdir()

    def test_the_windows_starter_opens_the_classic_launcher_only_for_a_menu_that_never_started(self):
        source = (Path(__file__).parent / 'branding/clan_wars_windows.pyw').read_text(encoding='utf-8')
        guard = source.index("if type(exc).__name__ != 'MenuNotStarted':")
        self.assertLess(source.index('if close_starter_after_menu(root):'), guard)
        self.assertLess(guard, source.index('from clan_wars import launch as start'))
        self.assertIn('raise', source[guard:guard + 80])


    def test_a_busy_engine_gives_a_plain_message(self):
        from contextlib import contextmanager
        import phoenix_unreal_start
        from native_resource_gate import NativeResourceBusy

        @contextmanager
        def busy(**_):
            raise NativeResourceBusy('Another cooperating TRIBES test or cook holds the native resource gate.')
            yield
        with patch.object(phoenix_unreal_start, 'native_resources', busy):
            with self.assertRaises(NativeResourceBusy) as caught:
                phoenix_unreal_start.run_menu(['menu.exe'], self.root, {}, self.root / 'run')
        self.assertEqual(str(caught.exception), phoenix_unreal_start.BUSY_MESSAGE)
        self.assertIn('Map Tool map build', str(caught.exception))
        self.assertNotIn('gate', str(caught.exception))


if __name__ == '__main__':
    unittest.main()


class OneWindowOnLaunch(unittest.TestCase):
    """#462: the pre-launch question, download and failure notice use the Starting window, never a second one."""

    def popup(self, *, showing=True, answer=0):
        popup = Mock()
        popup.showing.return_value = showing
        popup.say.return_value = showing
        popup.ask.return_value = answer if showing else None
        return popup

    def test_the_question_is_asked_in_the_starting_window_without_a_message_box(self):
        import phoenix_retail_start as retail
        box = Mock()
        for answer, expected in ((0, True), (1, False)):
            popup = self.popup(answer=answer)
            with patch.dict(os.environ):
                os.environ.pop(retail.NATIVE_ASKS_ENV, None)
                self.assertIs(retail.confirm_release('test-v1', 'test-v2', popup=popup, message_box=box), expected)
            popup.ask.assert_called_once_with(
                'The server uses test-v2. You have test-v1. Update before TRIBES 3 starts?', retail.UPDATE_BUTTONS)
        box.assert_not_called()

    def test_a_message_box_only_when_no_launch_window_can_ask(self):
        import phoenix_retail_start as retail
        box = Mock(return_value=6)
        with patch.dict(os.environ):
            os.environ.pop(retail.NATIVE_ASKS_ENV, None)
            self.assertTrue(retail.confirm_release('test-v1', 'test-v2', popup=self.popup(showing=False),
                                                   message_box=box))
        box.assert_called_once()

    def test_linux_leaves_the_question_to_the_native_window(self):
        import phoenix_retail_start as retail
        popup, box = self.popup(), Mock()
        with patch.dict(os.environ, {retail.NATIVE_ASKS_ENV: '1'}):
            self.assertTrue(retail.confirm_release('test-v1', 'test-v2', popup=popup, message_box=box))
        popup.ask.assert_not_called()
        box.assert_not_called()

    def test_the_download_shows_in_the_starting_window_not_a_status_window(self):
        import phoenix_retail_start as retail
        popup = self.popup()
        update = retail.ReleaseUpdateNeeded('test-v2026.12.11.012', 'b' * 64)

        def install(root, tag, progress):
            progress(0, None)
            progress(5, 10)
            return Path('new')

        with (patch('release_installs.switch_release', side_effect=install),
              patch('release_installs.with_status_window') as window,
              patch('release_installs.launch_install') as launch):
            retail.switch_before_game(Path('root'), update, popup=popup)
        window.assert_not_called()
        popup.say.assert_any_call('Updating to test-v2026.12.11.012: 5 of 10 files…', done=5, total=10)
        launch.assert_called_once_with(Path('new'), reconnect_server='b' * 64)

    def test_a_failed_update_is_told_in_the_same_window(self):
        import phoenix_retail_start as retail
        popup, slept = self.popup(), []
        with patch('ctypes.windll', create=True) as windll:
            retail.update_notice(OSError('offline'), popup=popup, sleep=slept.append)
        self.assertIn('The update failed. Starting your current release.', popup.say.call_args_list[0].args[0])
        popup.say.assert_called_with(None)  # back to "Starting Phoenix Rising" for the current release
        self.assertEqual(slept, [retail.NOTICE_SECONDS])
        windll.user32.MessageBoxW.assert_not_called()


class MenuGameFolder(unittest.TestCase):
    """The menu runs the one kept game that classic matches use, and keeps only the newest run folders
    (64 programs and 110 run folders had built up on one PC, #394)."""

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name).resolve()
        self.root, self.source, self.workspace = (self.top / name for name in ('Client Files', 'steam', 'workspace'))
        for folder in (self.root, self.source):
            folder.mkdir()
        self.runs = self.top / 'local/Tribes3DirectStarter/unreal-menu-runs'
        self.lines = []
        self.staging, self.counts = 'cache_ntfs|filesystem=NTFS', {'direct_hardlinks': 5000}
        self.kept_game_fails, self.switches, self.own, self.sessions = False, {}, [], []

    def old_run(self, name, age):
        folder = self.runs / name
        (folder / 'native').mkdir(parents=True)
        (folder / 'Unreal.log').write_text('log')
        os.utime(folder, (1_700_000_000 - age, 1_700_000_000 - age))
        return folder

    def test_only_the_newest_run_folders_are_kept(self):
        from phoenix_retail_start import prune_menu_runs
        runs = [self.old_run(f'{index:032x}', age=index * 60) for index in range(1, 9)]
        current = self.old_run('f' * 32, age=10_000)  # the start in progress, whatever its time says
        notes = self.old_run('notes', age=90_000)
        (self.runs / ('e' * 32)).write_text('a file with a run folder name')
        self.assertEqual(prune_menu_runs(self.runs, current, emit=self.lines.append), 4)
        self.assertEqual(sorted(path.name for path in self.runs.iterdir()),
                         sorted([*(run.name for run in runs[:4]), 'e' * 32, 'f' * 32, 'notes']))
        self.assertTrue((notes / 'Unreal.log').is_file())
        self.assertEqual(self.lines, ['Menu logs: removed 4 old run folder(s); the newest 5 are kept.'])
        self.assertEqual(prune_menu_runs(self.runs, current, emit=self.lines.append), 0)
        self.assertEqual(prune_menu_runs(self.top / 'missing', current), 0)

    def test_a_run_folder_that_is_a_link_is_never_followed(self):
        from phoenix_retail_start import prune_menu_runs
        outside = self.top / 'outside'
        outside.mkdir()
        (outside / 'keep.txt').write_text('not ours')
        self.runs.mkdir(parents=True)
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(outside), str(self.runs / ('a' * 32)))  # needs no privilege
        else:
            os.symlink(outside, self.runs / ('a' * 32), target_is_directory=True)
        self.assertEqual(prune_menu_runs(self.runs, self.runs / ('f' * 32), keep=0), 0)
        self.assertTrue((outside / 'keep.txt').is_file())

    def start_menu(self, *, gate=None, finish=None):
        from contextlib import contextmanager, nullcontext
        import phoenix_retail_start
        from client_support import REL

        started = []

        def stage(*_, stable, emit, objective_copies, **options):
            self.assertTrue(objective_copies)
            self.assertNotIn('additive', options)  # the menu's own start stages the whole game
            if stable is not None and self.kept_game_fails:
                raise ValueError('TRIBES 3 is still\nrunning from the last session.')
            run = stable.lobby if stable is not None else self.workspace / f'client-{len(self.own) + 1:012x}'
            game = stable.game if stable is not None else run / 'game'
            if stable is None:
                self.own.append(game)
            emit(f'Session: {run}')
            emit('BULK_STAGE|' + self.staging)
            for done in (0, 128, 341):
                emit(f'CLIENT_PREPARATION_PROGRESS|{done}/341')
            emit('BULK_STAGE_SUMMARY|' + json.dumps(self.counts))
            executable = game / REL / 'TribesRivals.exe'
            executable.parent.mkdir(parents=True, exist_ok=True)
            executable.write_bytes(b'game')

        def start_game(_root, game, _map, _profile, artifact, _exchange, _host, kept, *, fullscreen_default, verified_files):
            self.assertIsInstance(verified_files, tuple)
            self.assertTrue((game / REL / 'TribesRivals.exe').is_file())
            self.sessions.append(kept)
            started.append((game / REL / 'TribesRivals.exe', artifact))
            (game / 'left-by-the-session.txt').write_text('home map')
            if len(started) <= getattr(self, 'relaunches', 0):
                # The menu closed its game to free a file from the last match (#663).
                (artifact / phoenix_retail_start.RELAUNCH).write_text('{}')
                return {'status': 'cancelled_by_owner_request', 'exit_code': 1}, False
            if finish:
                return finish(artifact), False
            return {'status': 'terminal', 'exit_code': 0}, False

        @contextmanager
        def profile(**_):
            queued.assert_called_once_with(workspaces=(self.workspace.resolve(),))
            yield Mock(directory=Mock(return_value=self.top / 'profile'))

        with (patch.object(os, 'environ', {'LOCALAPPDATA': str(self.top / 'local'), **self.switches}),
              patch('builtins.print', lambda *line, **_: self.lines.append(' '.join(map(str, line)))),
              patch.object(phoenix_retail_start, '_start_origin', None),
              patch.object(phoenix_retail_start, '_load_package', return_value=('home', {})),
              patch.object(phoenix_retail_start, '_store_map', return_value=({}, [], {}, {}, False, '/Game/Home')),
              patch.object(phoenix_retail_start, '_stage_home', return_value=self.top / 'exchange'),
              patch.object(phoenix_retail_start, '_start_game', side_effect=start_game),
              patch('startup_paths.installation_options', return_value=(None, self.workspace)),
              patch('client_support.discover_game', return_value=self.source),
              patch('client_support.verify_game',
                    return_value=({'files': [{'bytes': 9_000_000_000}, {'bytes': 234_141_681}]}, {}, 'verified')),
              patch('native_resource_gate.native_resources', return_value=gate or nullcontext()),
              patch('player_profile.apply_queued_retail_import', return_value=None) as queued,
              patch('player_profile.ProfileSession', profile),
              patch('player_profile.retail_slate_override', return_value=lambda: None),
              patch('client_preparation.stage', stage)):
            self.assertTrue(phoenix_retail_start.start(self.root, Mock()))
        return started[0]

    def test_retail_switch_waits_for_gate_release(self):
        from contextlib import contextmanager
        from phoenix_menu_panels import run_fullscreen_panels
        events = []
        folder = self.top / 'beta'

        @contextmanager
        def gate():
            events.append('acquired')
            yield
            events.append('released')
            if fail:
                raise OSError('cleanup failed')

        def finish(artifact):
            with (patch('phoenix_menu_panels.PanelWindow', return_value=Mock(restart=(folder, 'target'))),
                  patch('phoenix_menu_panels.packaged_armor_suits', return_value=[])):
                return run_fullscreen_panels(lambda *_: dict(status='terminal', exit_code=0),
                                             [], self.root, {}, artifact, retail_session=Mock())

        def launch(path, *, reconnect_server):
            events.append((path, reconnect_server))

        with patch('release_installs.launch_install', side_effect=launch):
            fail = False
            self.start_menu(gate=gate(), finish=finish)
            self.assertEqual(events, ['acquired', 'released', (folder, 'target')])
            events.clear()
            fail = True
            with self.assertRaisesRegex(OSError, 'cleanup failed'):
                self.start_menu(gate=gate(), finish=finish)
            self.assertEqual(events, ['acquired', 'released'])

    def test_two_starts_run_the_same_executable_and_nothing_is_removed_when_the_menu_closes(self):
        left = self.workspace / 'client-0123456789ab/game'  # staged by a Starter from before this change
        left.mkdir(parents=True)
        (left / 'big.pak').write_bytes(b'payload')
        for index in range(1, 8):
            self.old_run(f'{index:032x}', age=index * 60)

        first, first_run = self.start_menu()
        self.assertTrue(first.is_file())  # kept after the menu closed
        from client_preparation import StableGame
        kept = StableGame(self.root, self.source, self.workspace)
        self.assertEqual(first.parents[3], kept.game)  # the match slot
        self.assertEqual(self.sessions[0].game, kept.game)  # a match joined from this menu adds its maps to it
        self.assertFalse(any(line.startswith(('This drive', 'The Steam library')) for line in self.lines))
        self.assertFalse(left.exists())
        self.assertEqual(len(list(self.runs.iterdir())), 5)
        self.assertIn(first_run, self.runs.iterdir())

        second, second_run = self.start_menu()
        self.assertEqual(second, first)
        self.assertNotEqual(second_run, first_run)
        self.assertEqual(len(list(self.runs.iterdir())), 5)
        self.assertEqual([path.name for path in self.workspace.iterdir() if path.name.startswith('client-')],
                         ['client-0123456789ab'])
        self.assertEqual(sum(line.startswith('START_TIME|game-files-staged|') for line in self.lines), 2)

    def test_a_game_closed_to_free_a_stale_match_file_starts_again_without_restarting_the_starter(self):
        # #663: a stale community file was still open, so the menu closed its game; the start goes on by itself.
        self.relaunches = 1
        self.start_menu()
        self.assertEqual(len(self.sessions), 2)
        self.assertIsNotNone(self.sessions[0])
        self.assertEqual(self.sessions[0].game, self.sessions[1].game)  # the same kept game and executable
        self.assertEqual(sum(line.startswith('Session: ') for line in self.lines), 2)  # staged again, game closed
        self.assertEqual(sum(line.startswith('MENU_RELAUNCH|') for line in self.lines), 1)

    def test_a_game_that_exits_without_a_relaunch_request_still_ends_the_start(self):
        import phoenix_retail_start
        self.relaunches = 0
        self.start_menu()
        self.assertEqual(len(self.sessions), 1)
        self.assertFalse(any(line.startswith('MENU_RELAUNCH|') for line in self.lines))
        self.assertFalse(phoenix_retail_start.relaunched(self.top))

    def test_the_player_is_told_once_per_start_why_a_real_copy_of_the_game_is_kept(self):
        from client_preparation import StableGame
        game = StableGame(self.root, self.source, self.workspace).game
        self.staging, self.counts = 'private_copy|filesystem=None', {'private_copied_bytes': 9_000_000_000}
        self.start_menu()
        self.assertIn(f'This drive cannot link files to the Steam install, so Phoenix Rising keeps one copy of the '
                      f'game (9.2 GB) at {game}. It is made once and reused.', self.lines)
        self.lines.clear()
        cache = str(self.workspace / 'asset-cache')
        self.staging, self.counts = 'cache_ntfs|filesystem=NTFS', {'cache_hardlinks': 4000, 'cache_root': cache}
        self.start_menu()
        self.assertIn(f'The Steam library is on another drive, so Phoenix Rising keeps one copy of the game '
                      f'(9.2 GB) at {cache}. It is made once and reused.', self.lines)

    def test_the_starting_window_shows_each_game_step_in_order(self):
        # DMW Dec 14 (#493): the Starting window showed only a moving bar for about 12 s.
        import phoenix_retail_start
        told = []
        with patch.object(phoenix_retail_start, '_teller', lambda words, done, total: told.append(words)):
            self.start_menu()
        self.assertEqual(told, ['Checking your TRIBES 3 game files…', 'Preparing the game files…',
                                'Preparing the game files: 0 of 341', 'Preparing the game files: 128 of 341',
                                'Preparing the game files: 341 of 341', 'Starting TRIBES 3…'])

    def test_the_server_and_map_steps_are_shown_and_timed(self):
        import phoenix_retail_start
        told, bars = [], []
        sync = Mock(session_enabled=True, store=True, progress=None)
        sync.map_index.return_value = [{'id': 'home', 'contentHash': 'c' * 64, 'manifestHash': 'd' * 64}]

        def download(*_):
            sync.progress = (3, 7)
            time.sleep(.6)  # the step follows the download's count while it runs
            return 'e' * 64

        def verify(_root, *, skip_cooked, progress):
            self.assertTrue(skip_cooked)
            with patch.object(phoenix_retail_start.time, 'monotonic', side_effect=[0, .01, .3, .31]):
                for done in range(4):
                    progress(done, 3)
            return {}

        sync.revision_for.side_effect = download
        with (patch.object(phoenix_retail_start, '_teller',
                           lambda words, done, total: (told.append(words), bars.append((done, total)))),
              patch.object(phoenix_retail_start, '_start_origin', None),
              patch('builtins.print', lambda *line, **_: self.lines.append(line[0])),
              patch.dict('sys.modules', {'direct_client': SimpleNamespace(
                  preferred_group_lobby=lambda _: (Mock(), None))}),
              patch('map_sync.MapSync', return_value=sync),
              patch('map_sync.load_overlay', return_value=([], {'home': 'c' * 64}, {'home': {}}, False)),
              patch('verified_file_cache.verify_package', side_effect=verify),
              patch('community_maps.custom_definitions',
                    return_value={'home': SimpleNamespace(package='/Game/Home')})):
            phoenix_retail_start._store_map(self.root, self.workspace, 'home')
        self.assertEqual(told, ['Connecting to the community server…', 'Checking for updates…',
                                'Checking the menu map…', 'Downloading the menu map: 3 of 7',
                                'Verifying your Starter files…', 'Verifying your Starter files: 0 of 3',
                                'Verifying your Starter files: 2 of 3', 'Verifying your Starter files: 3 of 3',
                                'Loading the map list…'])
        self.assertEqual(bars[-4:-1], [(0, 3), (2, 3), (3, 3)])
        self.assertIn((3, 7), bars)  # a real count gives the window a real bar
        self.assertEqual(bars[0], (None, None))  # a server call keeps the moving bar
        stages = [line.split('|')[1] for line in self.lines if line.startswith('START_TIME|')]
        self.assertEqual(stages[-5:], ['server-connected', 'release-checked', 'map-list-read', 'menu-map-ready',
                                       'starter-files-verified'])

    def test_a_status_line_never_stops_a_start(self):
        import phoenix_retail_start
        with (patch.object(phoenix_retail_start, '_teller', Mock(side_effect=OSError('window gone'))),
              patch('builtins.print', lambda *line, **_: self.lines.append(line[0]))):
            phoenix_retail_start.tell('Checking for updates…')
        self.assertEqual(self.lines, ['Start step not shown: window gone'])
        told = []
        with patch.object(phoenix_retail_start, '_teller', lambda *args: told.append(args)):
            phoenix_retail_start.tell('Preparing the game files', 5, 0)  # no real total: words only
            phoenix_retail_start.tell('Preparing the game files', 400, 341)
        self.assertEqual(told, [('Preparing the game files', None, None),
                                ('Preparing the game files: 341 of 341', 400, 341)])

    @unittest.skipUnless(os.name == 'nt', 'the Starting window is Windows only')
    def test_windows_shows_the_steps_in_the_starting_window(self):
        import phoenix_retail_start
        with patch('starting_popup.say') as say:
            phoenix_retail_start.tell('Verifying your Starter files', 32, 64)
        say.assert_called_once_with('Verifying your Starter files: 32 of 64', done=32, total=64)

    def test_no_note_is_made_from_a_staging_summary_that_cannot_be_read(self):
        from phoenix_retail_start import copy_note
        self.assertIsNone(copy_note([], self.top, 1))
        self.assertIsNone(copy_note(['BULK_STAGE|cache_ntfs|filesystem=NTFS', 'BULK_STAGE_SUMMARY|not json'], self.top, 1))

    def test_the_map_download_cache_is_trimmed_before_the_menu_takes_the_game(self):
        import phoenix_retail_start
        order = []
        sync = Mock(session_enabled=True, store=True)
        sync.map_index.return_value = [{'id': 'home', 'contentHash': 'c' * 64, 'manifestHash': 'd' * 64}]
        sync.revision_for.return_value = 'e' * 64
        sync.cleanup_cached_maps.side_effect = lambda: order.append('trimmed')
        lobby = Mock()

        def overlay(*_):
            order.append('home map read')
            return [], {'home': 'c' * 64}, {'home': {}}, False

        for failure in (None, OSError('cache is locked')):
            with (self.subTest(failure=failure), patch('builtins.print', lambda *line, **_: self.lines.append(line[0])),
                  patch.dict('sys.modules', {'direct_client': SimpleNamespace(
                      preferred_group_lobby=lambda _: (lobby, None))}),
                  patch('map_sync.MapSync', return_value=sync), patch('map_sync.load_overlay', overlay),
                  patch('verified_file_cache.verify_package', return_value={}),
                  patch('community_maps.custom_definitions',
                        return_value={'home': SimpleNamespace(package='/Game/Home')})):
                order.clear()
                if failure:
                    sync.cleanup_cached_maps.side_effect = failure
                result = phoenix_retail_start._store_map(self.root, self.workspace, 'home')
                self.assertEqual(result[-1], '/Game/Home')  # the start goes on either way
                self.assertEqual(order, ['home map read'] if failure else ['home map read', 'trimmed'])
        self.assertEqual(sync.cleanup_cached_maps.call_count, 2)
        self.assertEqual(lobby.close.call_count, 2)
        self.assertEqual([line for line in self.lines if not line.startswith('START_TIME|')],
                         ['The map download cache was not trimmed: cache is locked'])

    def test_the_switch_gives_the_menu_a_folder_of_its_own_as_before(self):
        from client_preparation import StableGame, lock_stable_game
        self.switches = {'PHOENIX_MENU_OWN_FOLDER': '1'}
        executable, _ = self.start_menu()
        self.assertEqual(executable.parents[3], self.own[0])
        self.assertEqual(self.sessions, [None])  # matches prepare and take the kept game themselves, as before
        self.assertFalse(self.own[0].exists())  # its own folder goes when the game has
        self.assertIn('Menu game folder: a folder of its own for this start (PHOENIX_MENU_OWN_FOLDER=1).', self.lines)
        self.assertFalse(StableGame(self.root, self.source, self.workspace).game.exists())
        with lock_stable_game(self.root, self.source, self.workspace):
            pass  # and the kept game was never locked

    def test_a_start_that_cannot_use_the_kept_game_goes_on_in_a_folder_of_its_own_and_says_why(self):
        from client_preparation import lock_stable_game
        self.kept_game_fails = True
        executable, _ = self.start_menu()
        self.assertEqual(executable.parents[3], self.own[0])
        self.assertEqual(self.sessions, [None])
        self.assertIn('Menu game folder: the kept game could not be used, so this start uses a folder of its own: '
                      'TRIBES 3 is still running from the last session.', self.lines)
        with lock_stable_game(self.root, self.source, self.workspace):
            pass  # the kept game's lock was given back for the matches
