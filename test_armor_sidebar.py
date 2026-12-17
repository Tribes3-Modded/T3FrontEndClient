"""Armor keyboard navigation and availability in the Starter."""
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
    def panel(self, server, coordinator=None, *, embedded=None):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        navigated = []
        desktop = SimpleNamespace(root=root, sidebar=tk.Frame(root), show_panel=navigated.append)
        desktop.schedule_ui = lambda delay, callback: (root.after_idle(callback) if delay is None
                                                       else root.after(delay, callback))
        desktop.label = lambda *args, **kwargs: Desktop.label(desktop, *args, **kwargs)
        desktop.button = lambda *args, **kwargs: Desktop.button(desktop, *args, **kwargs)
        desktop.embedded = embedded
        desktop.panel_heading = Mock()
        desktop.wrap_button_row = Mock()
        panel = ArmorPanel(tk, desktop, server, preview_lobby=coordinator)
        button, = desktop.sidebar.winfo_children()
        self.assertEqual(button.cget('text'), 'Armor')
        button.invoke()
        self.assertEqual(navigated, ['armor'])
        return panel

    def test_arrow_keys_select_and_preview_one_suit_without_saving(self):
        embedded = Mock(cooked_suits=set())
        lobby = Mock(armor_supported=True)
        panel = self.panel(lobby, embedded=embedded)
        root = panel.desktop.root
        panel.panel.pack()
        root.deiconify()
        root.update()
        panel.suit_box.focus_force()
        root.update()
        panel.suit_box.event_generate('<KeyPress-Right>')
        self.assertEqual(str(panel.suit_box.cget('state')), 'disabled')

        response = {
            'catalog': {weight: {'default': 'Default', 'arctic': 'Arctic', 'desert': 'Desert'}
                        for weight in panel.classes},
            'choices': dict.fromkeys(panel.classes, 'default'),
        }
        with patch.object(panel, 'show_model', return_value=True) as preview:
            panel.load_choices(response)
            panel.open(focus_suit=True)
            root.update()
            self.assertEqual(root.focus_get(), panel.suit_box)
            preview.reset_mock()
            for key, expected in (('Left', 'default'), ('Right', 'arctic'), ('Down', 'desert'),
                                  ('Right', 'desert'), ('Up', 'arctic'), ('Left', 'default')):
                with self.subTest(key=key, expected=expected):
                    panel.suit_box.event_generate(f'<KeyPress-{key}>')
                    root.update()
                    self.assertEqual(panel.current_selection(), ('Light', expected))
                    self.assertEqual(panel.caption.get(), f'Light armor · {response["catalog"]["Light"][expected]}')
                    self.assertEqual(str(panel.save.cget('state')), 'disabled' if expected == 'default' else 'normal')
            self.assertEqual([call.args[0] for call in preview.call_args_list],
                             [('Light', suit) for suit in ('arctic', 'desert', 'arctic', 'default')])
            self.assertEqual(panel.saved, response['choices'])
            lobby.armor_suits.assert_not_called()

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
