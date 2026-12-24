"""Exercise the canonical Armor and Weapons picker with a local fixture library."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import json
import os
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import tkinter as tk
from types import SimpleNamespace
import unittest
from test_tk_cleanup import cleanup_tk_root
from unittest.mock import Mock, patch

from desktop_launcher import Desktop

sys.path.insert(0, str(Path(__file__).resolve().parent/'experimental/direct-hosting/src'))
from direct_client import ArmorPanel, WEAPON_EQUIP_OPTIONS, WEAPON_FAMILIES, load_weapon_library


class WeaponPickerTest(unittest.TestCase):
    model_file = 'a0123456789bcdef.t3m'

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.library = self.root/'private-library'
        (self.library/'models').mkdir(parents=True)
        self.index = self.library/'catalog.json'
        self.index.write_text(json.dumps({
            'format': 1,
            'weapons': {'Light Spinfusor': {'First person': {
                'Custom': self.model_file, 'Light Spinfusor': self.model_file,
                'PandaMonium - Gilded Fang (Custom)': self.model_file,
                'Missing': None}}}
        }), encoding='utf-8')
        model = struct.pack('<4sI', b'T3M1', 3) + b'\0'*(3*struct.calcsize('<10f'))
        (self.library/'models'/self.model_file).write_bytes(model)

    @unittest.skipUnless(os.name == 'nt', 'Windows Thumper overlay')
    def test_both_thumper_choices_persist_without_champion_pack(self):
        from player_profile import THUMPER_WEAPON_SKINS, load_weapon_loadout
        root = tk.Tk()
        root.withdraw()
        cleanup_tk_root(self, root)
        desktop = SimpleNamespace(root=root, sidebar=tk.Frame(root), show_panel=Mock(), closing=False)
        desktop.label = lambda *args, **kwargs: Desktop.label(desktop, *args, **kwargs)
        desktop.button = lambda *args, **kwargs: Desktop.button(desktop, *args, **kwargs)
        state = self.root / 'state'
        with patch('direct_client.available_thumper_weapon_skins', return_value=THUMPER_WEAPON_SKINS):
            panel = ArmorPanel(tk, desktop, Mock(armor_supported=True),
                               weapon_state=state, weapon_viewport=Mock())
            panel.sections.select(panel.weapons.panel)
            panel.open()
        chooser = panel.weapons
        chooser.armor_class.set('Medium')
        chooser.choose_class()
        self.assertIn('Thumper (2)', chooser.weapon['values'])
        chooser.weapon.set('Thumper (2)')
        chooser.choose_weapon()
        for skin, (_, name, *_) in THUMPER_WEAPON_SKINS.items():
            label = f'{name} (Custom)'
            self.assertIn(label, chooser.variant['values'])
            chooser.variant.set(label)
            chooser.show_model()
            chooser.skin_button.invoke()
            self.assertEqual(load_weapon_loadout(chooser.equip_preference), {'skins': {'446': skin}})

    @unittest.skipUnless(os.name == 'nt', 'Windows champion pack')
    def test_reopened_starter_uses_manually_chosen_folder_and_all_saved_skins(self):
        root = tk.Tk()
        root.withdraw()
        cleanup_tk_root(self, root)
        desktop = SimpleNamespace(root=root, sidebar=tk.Frame(root), show_panel=Mock(), closing=False)
        desktop.label = lambda *args, **kwargs: Desktop.label(desktop, *args, **kwargs)
        desktop.button = lambda *args, **kwargs: Desktop.button(desktop, *args, **kwargs)
        state = self.root / 'state'
        panel = ArmorPanel(tk, desktop, Mock(armor_supported=True),
                           weapon_state=state, weapon_viewport=Mock())
        panel.sections.select(panel.weapons.panel)
        panel.open()
        chooser = panel.weapons
        chooser.weapon.set('Mortar Launcher')
        chooser.choose_weapon()
        self.assertNotIn('Orbital Strike (Custom)', chooser.variant['values'])

        from player_profile import CHAMPION_WEAPON_SKINS
        library = (self.root / 'champions elsewhere').resolve()
        library.mkdir()
        with (patch('direct_client.available_champion_weapon_skins',
                    side_effect=lambda path: CHAMPION_WEAPON_SKINS if path == library else {}),
              patch('tkinter.filedialog.askdirectory', return_value=str(library))):
            chooser.browse_library()
        self.assertEqual(json.loads((state / 'weapon-library.json').read_bytes()),
                         {'directory': str(library)})
        for armor, weapon, finish in [
            ('Light', 'Light Spinfusor', 'Emerald Disc'),
            ('Medium', 'Thumper', 'Slalom Gold'),
            ('Heavy', 'Mortar Launcher', 'Orbital Strike'),
        ]:
            chooser.armor_class.set(armor)
            chooser.choose_class()
            label = f'{weapon} (1)'
            self.assertIn(label, chooser.weapon['values'])
            self.assertEqual(sum(value.endswith(' (1)') for value in chooser.weapon['values']), 1)
            chooser.weapon.set(label)
            chooser.choose_weapon()
            self.assertEqual(chooser.view.get(), 'First person')
            self.assertEqual(chooser.variant['values'], (weapon, f'{finish} (Custom)'))
            chooser.variant.set(f'{finish} (Custom)')
            chooser.show_model()
            chooser.skin_button.invoke()
        preference = state / 'weapon-loadout.json'
        skins = {'1': 'EmeraldDisc', '446': 'SlalomGold', '9': 'OrbitalStrike'}
        self.assertEqual(json.loads(preference.read_bytes()), {'skins': skins})
        chooser.equip_button.invoke()
        self.assertEqual(json.loads(preference.read_bytes()),
                         {'loadout': 531, 'slots': {'2': 9}, 'skins': skins})
        with patch('direct_client.available_champion_weapon_skins',
                   side_effect=lambda path: CHAMPION_WEAPON_SKINS if path == library else {}):
            reopened = ArmorPanel(tk, desktop, Mock(armor_supported=True),
                                  weapon_state=state, weapon_viewport=Mock())
            reopened.sections.select(reopened.weapons.panel)
            reopened.open()
        chooser = reopened.weapons
        self.assertEqual(chooser.saved_loadout['skins'], skins)
        from community_game import CommunityGame

        game = CommunityGame.__new__(CommunityGame)
        game.weapon_state = state
        game.package = self.root / 'new release'
        game.lobby = SimpleNamespace(weapon_finishes_supported=False)
        argv = []
        with patch('player_profile.available_champion_weapon_skins',
                   side_effect=lambda path: CHAMPION_WEAPON_SKINS if path == library else {}):
            game._weapon_options(argv, {}, None)
        self.assertEqual(argv[:2], ['--champion-weapon-library', str(library)])
        self.assertEqual(json.loads(argv[argv.index('--weapon-loadout') + 1]),
                         {'loadout': 531, 'slots': {'2': 9}, 'skins': skins})
        chooser.armor_class.set('Light')
        chooser.choose_class()
        chooser.weapon.set('Light Spinfusor (1)')
        chooser.choose_weapon()
        self.assertEqual(chooser.variant.get(), 'Emerald Disc (Custom)')
        chooser.variant.set('Light Spinfusor')
        chooser.show_model()
        chooser.skin_button.invoke()
        del skins['1']
        self.assertEqual(json.loads(preference.read_bytes()),
                         {'loadout': 531, 'slots': {'2': 9}, 'skins': skins})


    @unittest.skipUnless(os.name == 'nt', 'Windows world materials')
    def test_verified_world_pack_in_second_library_shares_finish_and_excludes_previews(self):
        from skin_materials import WORLD_PACK
        root = tk.Tk()
        root.withdraw()
        cleanup_tk_root(self, root)
        desktop = SimpleNamespace(root=root, sidebar=tk.Frame(root), show_panel=Mock(), closing=False)
        desktop.label = lambda *args, **kwargs: Desktop.label(desktop, *args, **kwargs)
        desktop.button = lambda *args, **kwargs: Desktop.button(desktop, *args, **kwargs)
        state = self.root/'state'
        viewport = Mock()
        panel = ArmorPanel(tk, desktop, Mock(armor_supported=True), weapon_state=state,
                           weapon_viewport=lambda _: viewport)
        chooser = panel.weapons
        family, label = 'Light Spinfusor', 'PandaMonium - Gilded Fang (Custom)'
        preview = 'Preview only (Custom)'
        catalog = load_weapon_library(self.library)
        catalog[family]['First person'][preview] = self.model_file
        for part in ('Body', 'Chamber'):
            folder = self.library/'skins'/'PandaMonium_Gilded_Fang'
            folder.mkdir(parents=True, exist_ok=True)
            (folder/f'MI_{part}.uasset').touch()
        chooser.set_catalog(catalog, self.library)
        chooser.weapon.set(family+' (2)')
        chooser.choose_weapon()
        chooser.variant.set(label)
        chooser.show_model()
        self.assertEqual(chooser.view['values'], ('First person',))
        self.assertIn('Download', chooser.equip_status.get())
        verified = state/'weapon-library'/WORLD_PACK

        def check(path):
            if path != verified:
                raise ValueError('unverified')
            return ['verified']

        with patch('skin_materials.verify_world_materials', side_effect=check):
            chooser.set_catalog(catalog, self.library)
        self.assertIn(family+' (2)', chooser.weapon['values'])
        self.assertEqual(chooser.view['values'], ('First person', 'Third person'))
        chooser.view.set('Third person')
        chooser.choose_view()
        self.assertNotIn(preview, chooser.variant['values'])
        self.assertEqual(chooser.catalog[family]['Third person'][label], self.model_file)
        chooser.variant.set(label)
        chooser.show_model()
        self.assertIn('same saved finish', chooser.equip_status.get())
        chooser.skin_button.invoke()
        self.assertEqual(json.loads(chooser.equip_preference.read_bytes()), {'skins': {'1': 'PandaMonium_Gilded_Fang'}})
        chooser.view.set('First person')
        chooser.choose_view(restore_skin=True)
        self.assertEqual(chooser.variant.get(), label)
        chooser.view.set('Third person')
        chooser.choose_view()
        chooser.variant.set(family)
        chooser.show_model()
        self.assertEqual(chooser.skin_button['text'], 'Use stock skin')
        chooser.skin_button.invoke()
        self.assertEqual(json.loads(chooser.equip_preference.read_bytes()), {})
        chooser.set_catalog(catalog, self.library)
        self.assertEqual(chooser.view['values'], ('First person',))

    def test_catalog_rejects_paths_outside_the_library(self):
        self.assertIn('Light Spinfusor', load_weapon_library(self.library))
        self.index.write_text(self.index.read_text(encoding='utf-8').replace(
            self.model_file, '../other.t3m'), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Invalid weapon model entry'):
            load_weapon_library(self.library)

    def test_armor_tab_can_open_catalog_and_remember_the_selected_folder(self):
        root = tk.Tk()
        root.withdraw()
        cleanup_tk_root(self, root)
        desktop = SimpleNamespace(root=root, sidebar=tk.Frame(root), show_panel=Mock(), closing=False)
        desktop.schedule_ui = root.after
        desktop.label = lambda *args, **kwargs: Desktop.label(desktop, *args, **kwargs)
        desktop.button = lambda *args, **kwargs: Desktop.button(desktop, *args, **kwargs)
        lobby = Mock(armor_supported=True)
        viewport = Mock()
        state = self.root/'state'
        panel = ArmorPanel(tk, desktop, lobby, weapon_state=state, weapon_viewport=Mock(return_value=viewport))
        panel.sections.select(panel.weapons.panel)
        panel.open()
        chooser = panel.weapons
        self.assertEqual(set(chooser.weapon['values']), set(WEAPON_FAMILIES) | WEAPON_EQUIP_OPTIONS.keys())
        self.assertIn('Open your local weapon library', chooser.notice['text'])
        self.assertFalse(lobby.armor_suits.called)

        chooser.weapon.set('Light Spinfusor')
        with patch('tkinter.filedialog.askdirectory', return_value=str(self.library)):
            chooser.browse_library()
        self.assertEqual(chooser.view.get(), 'First person')
        self.assertEqual(chooser.variant['values'], ('Light Spinfusor', 'Custom', 'PandaMonium - Gilded Fang (Custom)', 'Missing'))
        self.assertEqual(viewport.show.call_args.args[0].count, 3)
        self.assertIn('Geometry preview', chooser.caption.get())

        self.assertEqual(chooser.equip_slot.get(), 'Light · Slot 1')
        chooser.equip_button.invoke()
        self.assertEqual(json.loads((state/'weapon-loadout.json').read_bytes()),
                         {'loadout': 527, 'slots': {'1': 1}})
        self.assertIn('Next match: Light Spinfusor', chooser.equip_status.get())

        chooser.variant.set('Missing')
        chooser.show_model()
        self.assertIn('no 3D preview', chooser.notice['text'])
        self.assertEqual(viewport.show.call_count, 1)
        self.assertEqual(json.loads((state/'weapon-library.json').read_bytes()),
                         {'directory': str(self.library.resolve())})

        reopened = ArmorPanel(tk, desktop, lobby, weapon_state=state, weapon_viewport=lambda _: viewport)
        reopened.sections.select(reopened.weapons.panel)
        reopened.open()
        self.assertTrue(reopened.weapons.model_directory.samefile(self.library/'models'))

        self.assertEqual(reopened.weapons.saved_loadout, {'loadout': 527, 'slots': {'1': 1}})
        selection = reopened.weapons
        selection.weapon.set('Light Spinfusor')
        selection.choose_weapon()
        selection.variant.set('PandaMonium - Gilded Fang (Custom)')
        selection.update_equip()
        self.assertEqual(str(selection.equip_button['state']), 'disabled')
        material = self.library/'skins'/'PandaMonium_Gilded_Fang'
        material.mkdir(parents=True)
        for part in ('Body', 'Chamber'):
            (material/f'MI_{part}.uasset').touch()
        selection.update_equip()
        if os.name != 'nt':
            self.assertEqual(str(selection.equip_button['state']), 'disabled')
            return
        self.assertEqual(str(selection.equip_button['state']), 'normal')
        selection.equip_button.invoke()
        self.assertEqual(json.loads((state/'weapon-loadout.json').read_bytes()),
                         {'loadout': 527, 'slots': {'1': 1}, 'skins': {'1': 'PandaMonium_Gilded_Fang'}})
        self.assertIn('Gilded Fang', selection.equip_status.get())
        selection.variant.set('Light Spinfusor')
        selection.update_equip()
        selection.equip_button.invoke()
        self.assertNotIn('skins', json.loads((state/'weapon-loadout.json').read_bytes()))
        selection.clear_equip_button.invoke()
        self.assertEqual(json.loads((state/'weapon-loadout.json').read_bytes()), {})
        self.assertFalse(lobby.armor_suits.called)
        reopened.sections.select(0)
        with patch.object(reopened, 'submit') as submit:
            reopened.open()
            submit.assert_called_once_with('load')
