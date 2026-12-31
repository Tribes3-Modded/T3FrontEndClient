"""Local-first editing and opt-in publishing, without requiring a running game or network."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import json
from pathlib import Path
import sys
import time
from tempfile import TemporaryDirectory
import tkinter as tk
from types import SimpleNamespace
import unittest
from test_tk_cleanup import cleanup_tk_root
from unittest.mock import Mock, patch

from skin_contract import TARGETS
from skin_studio import DEFAULT, FILE, MAX_BYTES, SkinLibrary, _texture, equipped_designs, open_studio


class DesignTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name) / 'profile'
        self.library = SkinLibrary(self.state)
        self.weapon = dict(DEFAULT, target='weapon:1')
        self.armor = dict(DEFAULT, target='armor:light', decal='chevron')

    def test_private_by_default_across_targets_and_restarts(self):
        self.library.put('Private', self.weapon, equip=True)
        self.library.put('Same color', self.armor, shared=True, equip=True)
        self.library.put('Draft', dict(self.armor, glow=100), shared=True)
        self.assertEqual(equipped_designs(self.state), [self.weapon, self.armor])
        self.assertEqual(equipped_designs(self.state, shared=True), [self.armor])
        local = SkinLibrary(self.state)
        self.assertEqual(len(local.entries), 3)
        local.put('Same color', self.armor)
        self.assertEqual(equipped_designs(self.state, shared=True), [])
        self.assertEqual(equipped_designs(self.state), [self.weapon, self.armor])

    def test_official_and_personal_never_inherit_visibility(self):
        self.library.put('Same title', self.weapon, shared=True, equip=True)
        official = {'target': self.weapon['target'], 'official': 'founder'}
        self.library.put('Same title', official, equip=True)
        self.assertEqual(len(self.library.entries), 2)
        self.assertEqual(equipped_designs(self.state, shared=True), [])
        self.library.put('Same title', official, shared=True, equip=True)
        self.assertEqual(equipped_designs(self.state, shared=True), [official])
        self.library.unequip(self.weapon['target'])
        self.assertEqual(equipped_designs(self.state), [])
        self.assertEqual(len(self.library.entries), 2)
        key = self.library.put('Same title', self.weapon, equip=True)
        self.assertEqual(equipped_designs(self.state), [self.weapon])
        self.library.remove(key)
        self.assertEqual(equipped_designs(self.state), [])

    def test_all_targets_share_the_same_contract(self):
        for target in TARGETS:
            self.library.put('Tournament', dict(DEFAULT, target=target), equip=True, shared=True)
        self.assertEqual({d['target'] for d in equipped_designs(self.state, shared=True)}, TARGETS)

    def test_bad_profiles_fail_closed_and_preserve_original_bytes(self):
        self.library.put('Video', self.weapon, equip=True, shared=True)
        path = self.state / FILE
        row = next(iter(self.library.entries.values()))
        for items in ([row, row], [row, dict(row, name='Other')], [dict(row, shared='false')],
                      [dict(row, design=dict(self.weapon, target='weapon:33'))], [dict(row, url='file:///')]):
            raw = json.dumps({'format': 1, 'items': items}).encode()
            path.write_bytes(raw)
            self.assertEqual(equipped_designs(self.state, shared=True), [])
            with self.assertRaises(ValueError):
                self.library.put('New', self.weapon)
            self.assertEqual(path.read_bytes(), raw)
        for raw in (b'*' * (MAX_BYTES + 1), b'{}', b'\xff', b'[' * 2000):
            path.write_bytes(raw)
            self.assertEqual(equipped_designs(self.state), [])
        self.assertEqual(equipped_designs(None), [])

    def test_publication_failure_and_stale_views_cannot_lose_designs(self):
        stale = SkinLibrary(self.state)
        self.library.put('One', self.weapon, equip=True)
        with self.assertRaisesRegex(ValueError, 'Another window'):
            stale.put('Two', self.weapon, equip=True)
        with patch('skin_studio._atomic', side_effect=OSError):
            with self.assertRaises(OSError):
                self.library.put('One', self.weapon, shared=True)
        self.assertFalse(next(iter(self.library.entries.values()))['shared'])
        self.assertEqual(equipped_designs(self.state, shared=True), [])
        self.assertEqual(equipped_designs(self.state), [self.weapon])

    def test_editor(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest('Tk display required')
        cleanup_tk_root(self, root)
        root.withdraw()
        with patch.object(sys, 'path', [str(Path(__file__).parent / 'experimental/direct-hosting/src'), *sys.path]):
            from desktop_launcher import Desktop
            from direct_client import ArmorPanel, WEAPON_EQUIP_OPTIONS
            from armor_viewport import material_sample
            desktop = SimpleNamespace(root=root, sidebar=tk.Frame(root), show_panel=Mock())
            desktop.label = lambda *a, **k: Desktop.label(desktop, *a, **k)
            desktop.button = lambda *a, **k: Desktop.button(desktop, *a, **k)
            lobby = SimpleNamespace(armor_supported=False)
            panel = ArmorPanel(tk, desktop, lobby, weapon_state=self.state)
            panel.sections.select(panel.studio_page)
            catalog = {'founder': {'name': 'Founder', 'design': self.weapon}}
            with (patch('official_skins.official_designs', return_value=catalog),
                  patch('armor_viewport.StudioViewport') as viewport):
                panel.studio_open.invoke()
                win = panel.skin_studio.window
                self.assertIs(open_studio(panel, WEAPON_EQUIP_OPTIONS), win)
                studio = panel.skin_studio
                self.assertEqual(set(studio.targets.values()), TARGETS)
                studio.target_picker.set('Light Spinfusor')
                studio.load_target()
                self.assertIn('materials missing', studio.notice.get())
                self.assertIn('Private on this server', studio.permission.get())
                lobby.can_share_designs = True
                studio.update_access()
                self.assertIn('Sharing available', studio.permission.get())
                studio.name.set('My video')
                studio.scales['metallic'].set(40)
                studio.apply.invoke()
                self.assertEqual(equipped_designs(self.state), [dict(self.weapon, metallic=40)])
                self.assertEqual(equipped_designs(self.state, shared=True), [])
                studio.opt_in.invoke()
                studio.apply.invoke()
                self.assertEqual(equipped_designs(self.state, shared=True), [dict(self.weapon, metallic=40)])
                panel.weapons.saved_loadout = {'skins': {'1': 'Blood_Eagle'}}
                studio.update_access()
                self.assertEqual(studio.apply['state'], 'disabled')
                self.assertIn('takes priority', studio.notice.get())
                panel.weapons.saved_loadout = {}
                studio.picker.current(2)
                studio.select()
                self.assertIn('Private on this server', studio.permission.get())
                catalog['founder']['requiresGrant'] = True
                studio.update_access()
                self.assertIn('Preview only', studio.permission.get())
                self.assertEqual(studio.apply['state'], 'disabled')
                studio.save(True)
                self.assertEqual(equipped_designs(self.state), [dict(self.weapon, metallic=40)])
                lobby.official_skins = ('founder',)
                studio.update_access()
                self.assertIn('Sharing available', studio.permission.get())
                self.assertFalse(studio.shared.get())
                studio.apply.invoke()
                self.assertEqual(equipped_designs(self.state), [{'target': 'weapon:1', 'official': 'founder'}])
                self.assertEqual(equipped_designs(self.state, shared=True), [])
                studio.unequip_button.invoke()
                self.assertEqual(equipped_designs(self.state), [])
                studio.new()
                studio.name.set('My new studio')
                studio.reload_official()
                self.assertEqual(studio.name.get(), 'My new studio')
                studio.target_picker.set('Light armor')
                panel.selected = {'Light': 'selected'}
                model = panel.models[('Light', 'selected')] = material_sample()
                studio.load_target()
                studio.name.set('Local armor')
                studio.apply.invoke()
                root.update()
                self.assertIs(studio.model, model)
                self.assertEqual(equipped_designs(self.state), [dict(DEFAULT, target='armor:light')])
                studio.close()
                self.assertIsNone(panel.skin_studio)

    def test_download_controls_refresh_catalog_and_auto_update_is_opt_in(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest('Tk display required')
        cleanup_tk_root(self, root)
        root.withdraw()

        def finish(panel):
            deadline = time.monotonic() + 5
            root.update()
            while panel.studio_busy and time.monotonic() < deadline:
                root.after(10)
                root.update()
            self.assertFalse(panel.studio_busy)
            self.assertEqual(panel.studio_download['state'], 'normal')

        with patch.object(sys, 'path', [str(Path(__file__).parent / 'experimental/direct-hosting/src'), *sys.path]):
            from desktop_launcher import Desktop
            from direct_client import ArmorPanel
            desktop = SimpleNamespace(root=root, sidebar=tk.Frame(root), show_panel=Mock())
            desktop.label = lambda *a, **k: Desktop.label(desktop, *a, **k)
            desktop.button = lambda *a, **k: Desktop.button(desktop, *a, **k)
            lobby = SimpleNamespace(armor_supported=False)
            with (patch('official_skins.sync_official_skins') as sync,
                  patch('official_skins.official_designs', return_value={}) as catalog,
                  patch('armor_viewport.StudioViewport')):
                panel = ArmorPanel(tk, desktop, lobby, weapon_state=self.state)
                panel.sections.select(panel.studio_page)
                panel.studio_open.invoke()
                studio = panel.skin_studio
                studio.name.set('In progress')
                self.assertFalse(panel.auto_update.get())
                sync.assert_not_called()
                catalog.return_value = {'official': {'name': 'Founders', 'design': self.weapon}}
                panel.studio_check.invoke()
                self.assertTrue(panel.studio_auto.is_file())
                self.assertIn('Already checking', panel.sync_studio())
                finish(panel)
                sync.assert_called_once()
                self.assertIn('verified', panel.studio_status.get())
                self.assertEqual(studio.name.get(), 'In progress')
                self.assertTrue(any('Founders' in choice for choice in studio.picker['values']))
                sync.side_effect = ValueError('Rejected signature')
                panel.studio_download.invoke()
                finish(panel)
                self.assertIn('Update unavailable', studio.message.get())
                self.assertTrue(any('Founders' in choice for choice in studio.picker['values']))
                studio.close()
                reopened = ArmorPanel(tk, desktop, lobby, weapon_state=self.state)
                finish(reopened)
                self.assertEqual(sync.call_count, 3)
                self.assertTrue(reopened.auto_update.get())
                reopened.studio_check.invoke()
                self.assertFalse(panel.studio_auto.exists())
                another = ArmorPanel(tk, desktop, lobby, weapon_state=self.state)
                finish(another)
                self.assertFalse(another.auto_update.get())
                self.assertEqual(sync.call_count, 3)

    def test_patterns_and_colors_are_visually_distinct(self):
        surfaces = {_texture(dict(self.weapon, decal=key)) for key in ('none', 'stripe', 'star', 'chevron')}
        self.assertEqual(len(surfaces), 4)
        self.assertNotIn(_texture(dict(self.weapon, base='#00FFFF')), surfaces)
        self.assertNotIn(_texture(dict(self.weapon, accent='#FF1100')), surfaces)
