"""T3FrontEndClient#859: one changeable key for getting in and out of a vehicle, G by default."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lupa.lua54 import LuaRuntime

import client_entry
import player_profile
from player_profile import (DEFAULT_VEHICLE_KEY, VEHICLE_KEYS, ProfileError, load_vehicle_key, save_vehicle_key,
                            vehicle_key_clash)

SOURCE = Path(__file__).with_name('lua') / 'client.lua'


def join_args(**values):
    return SimpleNamespace(**{'headless': False, 'spectate': False, 'vehicle_key': None, **values})


def vehicle_env_key(template):
    """vehicleEnv.vehicle_key as the shipped client.lua block computes it from ``template``."""
    start = template.index('     local clientRules=nil\n')
    end = template.index('\n', template.index("      vehicle_key=vehicleKey or 'G',", start))
    return LuaRuntime().execute(template[start:end] + '\n     }\n     return vehicleEnv.vehicle_key')


class VehicleKeyProfile(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        patcher = patch('player_profile.user_profile_root', return_value=self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.file = self.root / player_profile.VEHICLE_KEY_FILE

    def test_guard_the_list_offers_g_by_default_and_no_drive_or_vehicle_choice_key(self):
        self.assertEqual(DEFAULT_VEHICLE_KEY, 'G')
        self.assertIn('G', VEHICLE_KEYS)
        for key in ('Q', 'Z', 'Zero', 'Nine', 'F1', 'F4', 'F8', 'F12', 'Home', 'End', 'BackSpace', 'CapsLock',
                    'RightAlt', 'MiddleMouseButton', 'ThumbMouseButton2'):
            self.assertIn(key, VEHICLE_KEYS)
        for key in ('W', 'A', 'S', 'D', 'SpaceBar', 'LeftControl', 'RightControl', 'LeftShift', 'Left', 'Right',
                    'LeftMouseButton', 'RightMouseButton', 'Escape', 'Enter', 'F5', 'F6', 'F7', 'g', ''):
            self.assertNotIn(key, VEHICLE_KEYS)
        self.assertEqual(len(VEHICLE_KEYS), len(set(VEHICLE_KEYS)))
        self.assertEqual(len(VEHICLE_KEYS), 22 + 10 + 9 + 14)

    def test_guard_a_saved_key_survives_and_a_missing_or_bad_file_gives_g(self):
        self.assertEqual(load_vehicle_key(), 'G')
        for key in ('H', 'F8', 'ThumbMouseButton'):
            with self.subTest(key=key):
                save_vehicle_key(key)
                self.assertEqual(json.loads(self.file.read_text()), {'key': key})
                self.assertEqual(load_vehicle_key(), key)
        for raw in ('junk', '{"key": "W"}', '{"key": "F6"}', '{"key": 7}', '"H"', '[]', '{}', 'x' * 100):
            with self.subTest(raw=raw):
                self.file.write_text(raw, encoding='ascii')
                self.assertEqual(load_vehicle_key(), 'G')
                self.assertEqual(self.file.read_text(), raw)  # left alone
        for key in ('W', 'F5', 'h', None, 7):
            with self.subTest(key=key), self.assertRaises(ProfileError):
                save_vehicle_key(key)

    def test_the_clash_reader_names_the_game_actions_the_player_bound_to_the_key(self):
        config = self.root / 'profile/Saved/Config/Windows'
        config.mkdir(parents=True)
        (config / 'Input.ini').write_text(
            '[/Script/Valhalla.ValPlayerInput]\r\n!CustomActionKeyMappings=ClearArray\r\n'
            '+CustomActionKeyMappings=(Ski,LeftShift)\r\n+CustomActionKeyMappings=(Grenade,G)\r\n'
            '-CustomActionKeyMappings=(Melee,G)\r\n'
            '[/Script/Engine.InputSettings]\r\n+ActionMappings=(ActionName="Emote",bShift=False,Key=G)\r\n'
            '[Other]\r\nCustomActionKeyMappings=(Elsewhere,G)\r\n', encoding='utf-8')
        self.assertEqual(vehicle_key_clash('G'), ['Grenade', 'Emote'])
        self.assertEqual(vehicle_key_clash('LeftShift'), ['Ski'])
        self.assertEqual(vehicle_key_clash('H'), [])
        (config / 'Input.ini').write_bytes(b'not an ini file\r\n')
        self.assertEqual(vehicle_key_clash('G'), [])
        (config / 'Input.ini').unlink()
        self.assertEqual(vehicle_key_clash('G'), [])

    def test_guard_effective_bindings_keep_other_keys_and_ignore_clears_and_removals(self):
        path = self.root / 'profile/Saved/Config/Windows/Input.ini'
        path.parent.mkdir(parents=True)
        raw = (
            '[/Script/Engine.InputSettings]\n'
            '+ActionMappings=(ActionName="Old",Key=G)\n'
            '!ActionMappings=ClearArray\n'
            '+ActionMappings=(ActionName="ThrowFlag",Key=G)\n'
            '+ActionMappings=(ActionName="Grenade",Key=H)\n'
            '+ActionMappings=(ActionName="Cancelled",Key=G)\n'
            '-ActionMappings=(ActionName="Cancelled",Key=G)\n'
            '+ActionMappings=(ActionName="Modified",Key=G,bShift=True)\n'
            '-ActionMappings=(ActionName="Modified",Key=G,bShift=False)\n'
            '+AxisMappings=(AxisName="Move",Key=G,Scale=1.0)\n'
            '[/Script/Valhalla.ValPlayerInput]\n'
            '+CustomActionKeyMappings=(OldCustom,G)\n'
            '!CustomActionKeyMappings=ClearArray\n'
            '+CustomActionKeyMappings=(throwflag,J)\n'
            '.CustomActionKeyMappings=(throwflag,K)\n'
            '+CustomActionKeyMappings=(Deleted,G)\n'
            '-CustomActionKeyMappings=(Deleted,G)\n'
            '[Other]\n+ActionMappings=(ActionName="Other",Key=G)\n').encode('utf-16')
        path.write_bytes(raw)
        self.assertEqual(vehicle_key_clash('G'), ['Modified', 'Move'])
        self.assertEqual(vehicle_key_clash('h'), ['Grenade'])
        self.assertEqual(vehicle_key_clash('J'), ['throwflag'])
        self.assertEqual(vehicle_key_clash('K'), ['throwflag'])
        self.assertEqual(path.read_bytes(), raw)

    def test_guard_proton_uses_only_one_community_player(self):
        users = self.root / 'compatdata/pfx/drive_c/users'
        community = 'AppData/Local/Tribes3CommunityStarter/player-settings/profile/Saved/Config/Windows/Input.ini'
        for path, action in ((users / 'steamuser' / community, 'ThrowFlag'),
                             (users / 'steamuser/AppData/Local/Topaz/Saved/Config/Windows/Input.ini', 'Retail'),
                             (self.root / 'profile/Saved/Config/Windows/Input.ini', 'Launcher')):
            path.parent.mkdir(parents=True)
            path.write_text(f'[/Script/Valhalla.ValPlayerInput]\n+CustomActionKeyMappings=({action},G)\n')
        self.assertEqual(vehicle_key_clash('G', proton_storage=self.root), ['ThrowFlag'])
        self.assertEqual(vehicle_key_clash('G'), ['Launcher'])
        other = users / 'other' / community
        other.parent.mkdir(parents=True)
        other.write_text('[/Script/Valhalla.ValPlayerInput]\n+CustomActionKeyMappings=(Private,G)\n')
        self.assertEqual(vehicle_key_clash('G', proton_storage=self.root), [])


class VehicleKeyJoin(unittest.TestCase):
    def setUp(self):
        self.template = SOURCE.read_text(encoding='utf-8')

    def test_guard_the_saved_key_reaches_the_vehicle_runtime_at_join(self):
        self.assertEqual(self.template.count('local vehicleKey=nil'), 1)
        self.assertEqual(vehicle_env_key(self.template), 'G')  # no Starter value: G
        with patch('player_profile.load_vehicle_key', return_value='H'):
            rendered = client_entry.render_vehicle_key(self.template, join_args())
        self.assertIn('local vehicleKey="H"\n', rendered)
        self.assertEqual(vehicle_env_key(rendered), 'H')
        rendered = client_entry.render_vehicle_key(self.template, join_args(vehicle_key='ThumbMouseButton'))
        self.assertEqual(vehicle_env_key(rendered), 'ThumbMouseButton')  # the Linux handoff wins

    def test_guard_spectators_headless_runs_and_a_failed_read_keep_nil(self):
        for args in (join_args(spectate=True), join_args(headless=True)):
            self.assertEqual(client_entry.render_vehicle_key(self.template, args), self.template)
        with patch('player_profile.load_vehicle_key', side_effect=OSError('locked')):
            self.assertEqual(client_entry.render_vehicle_key(self.template, join_args()), self.template)
        self.assertEqual(client_entry.render_vehicle_key('-- no line', join_args()), '-- no line')

    def test_guard_only_local_remaps_and_a_conflict_bit_reach_the_vehicle(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / player_profile.CONFIG_DIRECTORY / 'Input.ini'
            path.parent.mkdir(parents=True)
            raw = ('[/Script/Valhalla.ValPlayerInput]\n'
                   '+CustomActionKeyMappings=(Ski,LeftShift)\n'
                   '+CustomActionKeyMappings=(Grenade,J)\n'
                   '+CustomActionKeyMappings=(Cancelled,G)\n'
                   '-CustomActionKeyMappings=(Cancelled,G)\n'
                   '+CustomActionKeyMappings=(Bad";error("42"),X)\n').encode('utf-16')
            path.write_bytes(raw)
            for key, shared in [('G', False), ('J', True)]:
                rendered = client_entry.render_vehicle_key(self.template, join_args(vehicle_key=key), Path(directory))
                start = rendered.index('     local clientRules=nil\n')
                end = rendered.index('\n', rendered.index("      vehicle_key=vehicleKey or 'G',", start))
                block = rendered[start:end] + '\n     }\n     return vehicleEnv.vehicle_bindings'
                bindings = LuaRuntime().execute(block)
                self.assertEqual(bindings.shared, shared)
                self.assertEqual(dict(bindings.remapped), {'ski': True, 'grenade': True})
                self.assertNotIn('LeftShift', block)
                self.assertNotIn('error("42")', block)
                self.assertEqual(path.read_bytes(), raw)

    def test_the_linux_flag_takes_only_a_listed_key(self):
        self.assertEqual(client_entry.vehicle_key_argument('H'), 'H')
        for bad in ('W', 'F6', 'g', ''):
            with self.subTest(bad=bad), self.assertRaises(Exception):
                client_entry.vehicle_key_argument(bad)
        with contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            client_entry.main(['--vehicle-key', 'W'])
        self.assertIn('--vehicle-key', error.getvalue())


class VehicleKeyHandoff(unittest.TestCase):
    def setUp(self):
        from community_game import CommunityGame
        from test_community_game import FakeLobby

        folder = TemporaryDirectory(prefix='tribes-vehicle-key-')
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        package, source = root / 'package', root / 'source'
        (package / 'lib').mkdir(parents=True)
        (package / 'lib/owned_native_session.py').write_text('def run_owned_job(*args, **kwargs): return {}\n')
        (package / 'package-manifest.json').write_text(json.dumps({'startup_contract': 'prepared-client-v1'}))
        source.mkdir()
        self.lobby = FakeLobby()
        self.game = CommunityGame(self.lobby, package, source, root / 'workspace', root / 'artifacts',
                                  catalog_loader=lambda _: {'Katabatic': 'a' * 64})

    def argv(self):
        argv = []
        self.game._prepared_for_join = lambda revision: {'path': 'prepared', 'sha256': 'a' * 64}
        self.game._run = lambda args, artifacts: argv.extend(args)
        self.assertEqual(self.game.start(), 'starting')
        self.game.thread.join(3)
        return argv

    def test_guard_the_linux_handoff_passes_its_key_to_the_game_script(self):
        self.game.vehicle_key = 'H'
        argv = self.argv()
        self.assertEqual(argv[argv.index('--vehicle-key') + 1], 'H')

    def test_windows_passes_no_key_and_the_game_script_reads_the_profile(self):
        self.assertNotIn('--vehicle-key', self.argv())


class VehicleKeySettingsOption(unittest.TestCase):
    def test_the_option_saves_on_select_and_says_when_it_applies_and_what_else_uses_the_key(self):
        import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
        import tkinter as tk
        from tkinter import ttk
        from desktop_launcher import Desktop
        from test_desktop_launcher import FakeGame, FakeLobby

        root = tk.Tk()
        root.withdraw()
        app = Desktop(root, FakeLobby(), lambda _: FakeGame())
        try:
            with TemporaryDirectory() as directory, \
                    patch('player_profile.user_profile_root', return_value=Path(directory)):
                config = Path(directory) / 'profile/Saved/Config/Windows'
                config.mkdir(parents=True)
                (config / 'Input.ini').write_text('[/Script/Valhalla.ValPlayerInput]\n'
                                                  '+CustomActionKeyMappings=(Grenade,H)\n', encoding='utf-8')
                app.show_settings()
                panel = app.settings_window
                picker = next(widget for widget in panel.winfo_children()
                              if isinstance(widget, ttk.Combobox) and 'ThumbMouseButton' in widget.cget('values'))

                def hint():
                    return [panel.getvar(str(widget.cget('textvariable'))) for widget in panel.winfo_children()
                            if isinstance(widget, tk.Label) and str(widget.cget('textvariable'))
                            and 'next match' in panel.getvar(str(widget.cget('textvariable')))]

                controls = [widget.cget('text') for widget in panel.winfo_children() if isinstance(widget, tk.Label)]
                self.assertTrue(any('Left Shift' in text and 'W/S' in text and 'F5' in text for text in controls))
                self.assertEqual(picker.get(), 'G')
                self.assertEqual(hint(), ['Applies from the next match. Check game defaults in Controls too.'])
                picker.set('H')
                picker.event_generate('<<ComboboxSelected>>')
                root.update()
                self.assertEqual(load_vehicle_key(), 'H')
                self.assertEqual(hint(), ["Saved. Applies from the next match. H is also bound in the game to: "
                                          "Grenade. Choose another key or change the game's binding."])
        finally:
            app.close()
            app.close_worker.join(2)


if __name__ == '__main__':
    unittest.main()
