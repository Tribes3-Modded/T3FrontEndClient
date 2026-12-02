"""Armor navigation stays available when the selected lobby has no armor service."""
import sys
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent / 'experimental/direct-hosting/src'))
from direct_client import ArmorPanel, CommunityError
from desktop_launcher import Desktop


class ArmorSidebarTests(unittest.TestCase):
    def panel(self, server, coordinator=None):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        navigated = []
        desktop = SimpleNamespace(root=root, sidebar=tk.Frame(root), show_panel=navigated.append)
        desktop.schedule_ui = root.after
        desktop.label = lambda *args, **kwargs: Desktop.label(desktop, *args, **kwargs)
        desktop.button = lambda *args, **kwargs: Desktop.button(desktop, *args, **kwargs)
        panel = ArmorPanel(tk, desktop, server, preview_lobby=coordinator)
        button, = desktop.sidebar.winfo_children()
        self.assertEqual(button.cget('text'), 'Armor')
        button.invoke()
        self.assertEqual(navigated, ['armor'])
        return panel

    def test_regional_server_uses_coordinator_for_previews_without_saving(self):
        regional = Mock(armor_supported=False)
        coordinator = Mock()
        coordinator.capabilities.return_value = {'armorSuits': 1}
        panel = self.panel(regional, coordinator)

        self.assertIs(panel.request('load'), coordinator.armor_suits.return_value)
        coordinator.armor_suits.assert_called_once_with()
        key = ('Light', 'default')
        with patch('direct_client.download_armor_model') as download:
            panel.request(key)
            download.assert_called_once_with(coordinator, key)

        panel.selected, panel.saved = {'Light': 'arctic'}, {'Light': 'default'}
        panel.refresh_save()
        self.assertEqual(str(panel.save.cget('state')), 'disabled')
        with self.assertRaisesRegex(CommunityError, 'cannot save armor choices'):
            panel.request('save', choices=panel.selected)
        coordinator.armor_suits.assert_called_once_with()
        regional.armor_suits.assert_not_called()

    def test_supported_server_loads_and_saves_its_own_choices(self):
        regional = Mock(armor_supported=True)
        coordinator = Mock()
        panel = self.panel(regional, coordinator)

        self.assertIs(panel.request('load'), regional.armor_suits.return_value)
        regional.armor_suits.assert_called_once_with()
        panel.selected, panel.saved = {'Light': 'arctic'}, {'Light': 'default'}
        panel.refresh_save()
        self.assertEqual(str(panel.save.cget('state')), 'normal')
        panel.request('save', choices=panel.selected)
        regional.armor_suits.assert_called_with(choices=panel.selected)
        coordinator.capabilities.assert_not_called()
        coordinator.armor_suits.assert_not_called()

    def test_tab_visible_when_preview_service_is_unavailable(self):
        server = Mock(armor_supported=False)
        fallback = Mock()
        fallback.capabilities.return_value = {}
        for coordinator in (None, fallback, server):
            with self.subTest(coordinator=coordinator):
                panel = self.panel(server, coordinator)
                with self.assertRaisesRegex(CommunityError, 'Armor previews are unavailable'):
                    panel.request('load')
        fallback.armor_suits.assert_not_called()
        server.armor_suits.assert_not_called()
