"""Lobby boundary mutator controls (#97)."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from boundary_controls import (FIELDS, BoundaryDialog, default_label, mode_selection, mode_values,
                               override_from_fields, summary, with_mode)

T1 = {'mode': 'flag_only', 'warn_players': True, 'flag_rule': 'return_after', 'flag_return_delay_s': 5}


class LogicTests(unittest.TestCase):
    def test_summary_names_the_rules(self):
        self.assertEqual(summary(T1), 'Flag-only · warn · flag home after 5 s')
        self.assertEqual(summary(None), "the map's own rules")
        self.assertIn('vehicles destroyed', summary({'mode': 'damage', 'grace_s': 0, 'vehicles': 'destroy'}))

    def test_mode_choice_keeps_other_overrides(self):
        values = mode_values(T1)
        self.assertTrue(values[0].startswith('Map default (Flag-only'))
        self.assertEqual(mode_selection(T1, None), values[0])
        override = with_mode({'vehicles': 'destroy'}, values.index('Block players and flag'))
        self.assertEqual(override, {'vehicles': 'destroy', 'mode': 'block'})
        self.assertEqual(with_mode(override, 0), {'vehicles': 'destroy'})
        self.assertIsNone(with_mode({'mode': 'block'}, 0))

    def test_t2_throw_home_is_selectable_and_round_trips(self):
        default = {'mode': 'flag_only', 'flag_rule': 'throw_home'}
        label = default_label('flag_rule', default)
        self.assertEqual(label, 'Map default (Throw toward home)')
        self.assertIn('thrown toward home', summary(default))
        self.assertIsNone(override_from_fields({'flag_rule': label}, default))
        self.assertEqual(override_from_fields({'flag_rule': 'Throw toward home'}, None),
                         {'flag_rule': 'throw_home'})

    def test_delayed_return_uses_map_delay_in_standalone_override(self):
        values = {'flag_rule': 'Return home after a delay',
                  'flag_return_delay_s': default_label('flag_return_delay_s', T1)}
        self.assertEqual(override_from_fields(values, T1),
                         {'flag_rule': 'return_after', 'flag_return_delay_s': 5})
        values['flag_return_delay_s'] = '9'
        self.assertEqual(override_from_fields(values, T1)['flag_return_delay_s'], 9)
        self.assertEqual(override_from_fields({'warn_players': 'Off'}, T1),
                         {'warn_players': False})

    def test_dialog_fields_become_a_validated_override(self):
        texts = {key: default_label(key, T1) for key, *_ in FIELDS}
        self.assertIsNone(override_from_fields(texts, T1))
        texts.update(flag_return_delay_s='10', vehicles='Destroy', grace_s='2.5')
        self.assertEqual(override_from_fields(texts, T1), {'flag_return_delay_s': 10, 'grace_s': 2.5, 'vehicles': 'destroy'})
        # Radar and power on maps without sensors or generators travel with the boundary override.
        texts.update(radar_without_sensors='No minimap', power_without_generators='Unpowered')
        self.assertEqual(override_from_fields(texts, T1), {'flag_return_delay_s': 10, 'grace_s': 2.5, 'vehicles': 'destroy',
                                                           'radar_without_sensors': 'hidden',
                                                           'power_without_generators': 'unpowered'})
        # Force field rules travel with it too, and offer exactly the values the host accepts (T3BackEndServer#995).
        from community_maps import FORCE_FIELD_CHOICES
        for key, states in FORCE_FIELD_CHOICES.items():
            self.assertEqual(tuple(value for value, _ in next(field[2] for field in FIELDS if field[0] == key)), states)
        texts.update(force_field_players='Nobody', force_field_shots='None pass', force_field_flags='Pass',
                     force_field_deployables='Allowed')
        chosen = override_from_fields(texts, T1)
        self.assertEqual((chosen['force_field_players'], chosen['force_field_shots'], chosen['force_field_flags'],
                          chosen['force_field_deployables']), ('none', 'none', 'pass', 'pass'))
        texts.update(force_field_players=default_label('force_field_players', T1),
                     force_field_shots=default_label('force_field_shots', T1),
                     force_field_flags=default_label('force_field_flags', T1),
                     force_field_deployables=default_label('force_field_deployables', T1))
        # The empty-vehicle time travels with it, in whole seconds (T3BackEndServer#1033).
        for text, seconds in (('15', 15), ('Until destroyed', 0), ('90', 90)):
            texts.update(vehicle_empty_seconds=text)
            self.assertEqual(override_from_fields(texts, T1)['vehicle_empty_seconds'], seconds)
        for bad in ('2.5', '601'):
            texts.update(vehicle_empty_seconds=bad)
            with self.assertRaises(ValueError):
                override_from_fields(texts, T1)
        texts.update(vehicle_empty_seconds=default_label('vehicle_empty_seconds', T1))
        self.assertNotIn('vehicle_empty_seconds', override_from_fields(texts, T1))
        texts.update(grace_s='99')
        with self.assertRaises(ValueError):
            override_from_fields(texts, T1)
        # Without a map delay, choosing "return home after a delay" needs a delay too.
        bare = {key: default_label(key, None) for key, *_ in FIELDS}
        bare['flag_rule'] = 'Return home after a delay'
        with self.assertRaisesRegex(ValueError, 'delay'):
            override_from_fields(bare, None)


class TkTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f'No display for Tk: {error}')
        self.root.withdraw()

    def tearDown(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass  # The launcher's close() already destroyed it.

    def test_dialog_applies_and_resets(self):
        applied = []
        dialog = BoundaryDialog(self.root, T1, {'vehicles': 'destroy'}, applied.append)
        self.assertEqual(dialog.fields['vehicles'].get(), 'Destroy')
        self.assertEqual(dialog.fields['mode'].get(), 'Map default (Flag-only)')
        dialog.fields['grace_s'].set('4')
        dialog.submit()
        self.assertEqual(applied, [{'grace_s': 4, 'vehicles': 'destroy'}])
        dialog = BoundaryDialog(self.root, T1, {'vehicles': 'destroy'}, applied.append)
        dialog.reset()
        dialog.submit()
        self.assertIsNone(applied[-1])
        dialog = BoundaryDialog(self.root, T1, None, applied.append)
        dialog.fields['damage_per_s'].set('5')
        dialog.submit()
        self.assertIn('between', dialog.error.get())
        dialog.window.destroy()

    def test_throw_home_reopens_and_resets_to_map_rule(self):
        applied = []
        dialog = BoundaryDialog(self.root, T1, {'flag_rule': 'throw_home'}, applied.append)
        field = dialog.fields['flag_rule']
        self.assertIn('Throw toward home', field['values'])
        self.assertEqual(field.get(), 'Throw toward home')
        dialog.submit()
        self.assertEqual(applied, [{'flag_rule': 'throw_home'}])
        dialog = BoundaryDialog(self.root, T1, applied[-1], applied.append)
        dialog.reset()
        dialog.submit()
        self.assertIsNone(applied[-1])

    def test_launcher_row_sends_mode_and_saves_rule_sets(self):
        from desktop_launcher import Desktop, lobby_rule_snapshot
        from test_desktop_launcher import FakeGame, FakeLobby

        lobby = FakeLobby()
        app = Desktop(self.root, lobby, lambda _: FakeGame())
        try:
            deadline = time.monotonic() + 2
            while app.busy and time.monotonic() < deadline:
                self.root.update()
                time.sleep(.01)
            app.render(lobby.room)
            self.assertFalse(app.boundary_row.winfo_manager())  # Older servers send no boundaryDefault.
            lobby.room.update(boundaryDefault=T1, boundary={'mode': 'block'})
            app.render(lobby.room)
            self.assertTrue(app.boundary_row.winfo_manager())
            self.assertEqual(str(app.boundary_choice.cget('state')), 'disabled')
            self.assertTrue(app.boundary_settings.instate(['disabled']))
            self.assertIn('Lobby overrides unavailable', app.boundary_text.get())
            self.assertIn(summary(T1), app.boundary_text.get())
            self.assertNotIn('boundary', lobby_rule_snapshot(lobby.room, app.caps))
            lobby.room['boundaryOverridesEnabled'] = False
            app.render(lobby.room)
            with patch.object(app, 'call_action') as call:
                app.boundary_choice.current(2)
                app.change_boundary()
                call.assert_not_called()

            lobby.room.update(boundaryOverridesEnabled=True, boundary=None)
            app.render(lobby.room)
            self.assertEqual(app.boundary_text.get(), summary(T1))
            with patch.object(app, 'call_action') as call:
                app.boundary_choice.current(2)  # Block players and flag
                app.change_boundary()
                call.assert_called_once_with('rules', boundary={'mode': 'block'})
            lobby.room.update(boundary={'mode': 'block'})
            app.render(lobby.room)
            self.assertTrue(app.boundary_text.get().startswith('Changed: Block players and flag'))
            with TemporaryDirectory() as folder:
                path = Path(folder) / 'Boundary.json'
                with patch('desktop_launcher.filedialog.asksaveasfilename', return_value=str(path)):
                    app.save_rule_preset()
                self.assertEqual(json.loads(path.read_bytes())['boundary'], {'mode': 'block'})
        finally:
            app.close()
            app.close_worker.join(2)


if __name__ == '__main__':
    unittest.main()
