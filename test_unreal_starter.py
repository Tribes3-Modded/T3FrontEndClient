import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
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
            start.assert_called_once_with(self.root, self.host_menu)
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

    def test_classic_option_and_stable_release_skip_the_menu(self):
        with patch.dict(os.environ, {'PHOENIX_STARTER_CLASSIC': '1'}):
            self.assertFalse(close_starter_after_menu(self.root, host=lambda *args: self.fail('opened classic')))
        (self.root / 'RELEASE.json').write_bytes(release_file('stable', '2026.12.04.007'))
        self.assertFalse(close_starter_after_menu(self.root, host=lambda *args: self.fail('opened stable')))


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
