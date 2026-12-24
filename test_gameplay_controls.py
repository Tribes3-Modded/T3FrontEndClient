"""FIX(gameplay-field) T3BackEndServer#992: the Starter draws the settings its host lists, and only those."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import json
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from boundary_controls import (
    GameplayDialog, gameplay_default, gameplay_rows, gameplay_sections, gameplay_summary, gameplay_text, gameplay_unused, parse_gameplay, supported_gameplay,
)
from community_transport import CommunityClient, CommunityError, validated_gameplay_choices
from desktop_launcher import filter_lobby_rules, lobby_rule_snapshot, room_has_flags, room_has_outposts
import test_desktop_launcher
from test_desktop_launcher import MutatorLobby

EMPTY = {'key': 'vehicle_empty_seconds', 'label': 'Empty vehicle stays', 'section': 'Vehicles', 'default': 60,
         'low': 0, 'high': 600, 'unit': 's',
         'choices': [[0, 'Until destroyed'], [15, '15'], [30, '30'], [60, '60'], [120, '120']]}
SAMPLE = {'key': 'sample_rule', 'label': 'Sample rule', 'section': 'Sample', 'default': 'off',
          'choices': [['off', 'Off'], ['on', 'On']]}
DRAG = {'key': 'sample_drag', 'label': 'Sample drag', 'section': 'Detail', 'default': 0.15, 'advanced': True, 'decimals': 2,
        'low': 0, 'high': 5, 'unit': 'x', 'choices': [[0.15, '0.15'], [1, '1']]}
CAPS = {'gameplaySettings': [EMPTY, SAMPLE]}


class LogicTests(unittest.TestCase):
    def test_only_complete_descriptions_are_drawn(self):
        self.assertEqual(gameplay_rows(CAPS), [EMPTY, SAMPLE])
        for none in ({}, None, {'gameplaySettings': None}, {'gameplaySettings': {}}):
            self.assertEqual(gameplay_rows(none), [])
        bad = (None, {}, dict(EMPTY, key=''), dict(EMPTY, label='two\nlines'), dict(EMPTY, choices=[]), dict(EMPTY, choices=[[1]]),
               dict(EMPTY, low=None), dict(EMPTY, low=9, high=1), dict(EMPTY, default=float('nan')), dict(DRAG, decimals=9), dict(DRAG, high=float('inf')), dict(EMPTY, unit='x' * 13))
        self.assertEqual(gameplay_rows({'gameplaySettings': [*bad, SAMPLE, SAMPLE]}), [SAMPLE])

    def test_text_becomes_a_value_and_back(self):
        self.assertEqual(gameplay_default(EMPTY), 'Default (60 s)')
        for text, value in (('Until destroyed', 0), ('15 s', 15), ('90', 90), ('90 s', 90), ('', None), ('Default (60 s)', None)):
            with self.subTest(text=text):
                self.assertEqual(parse_gameplay(EMPTY, text), value)
        self.assertEqual(gameplay_text(EMPTY, 90), '90 s')
        for text, value in (('0.4', 0.4), ('0.15 x', 0.15), ('2', 2), ('1 x', 1)):
            self.assertEqual(parse_gameplay(DRAG, text), value)
        for text in ('0.155', '5.1', '1e1', 'nan'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_gameplay(DRAG, text)
        self.assertEqual(parse_gameplay(SAMPLE, 'On'), 'on')
        for row, text in ((EMPTY, '601'), (EMPTY, '-1'), (EMPTY, '2.5'), (EMPTY, 'soon'), (SAMPLE, 'Maybe')):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_gameplay(row, text)

    def test_choices_the_host_lacks_are_split_off(self):
        self.assertEqual(supported_gameplay({'vehicle_empty_seconds': 15, 'sample_rule': 'on', 'newer': 1}, [EMPTY, SAMPLE]),
                         ({'vehicle_empty_seconds': 15, 'sample_rule': 'on'}, ['newer']))
        self.assertEqual(supported_gameplay({'vehicle_empty_seconds': 999, 'sample_rule': True}, [EMPTY, SAMPLE]),
                         ({}, ['sample_rule', 'vehicle_empty_seconds']))
        self.assertEqual(gameplay_summary({}, [EMPTY]), 'Every setting is on its default.')
        self.assertEqual(gameplay_summary({'vehicle_empty_seconds': 0}, [EMPTY]), 'Changed: Empty vehicle stays: Until destroyed')

    def test_an_older_host_gets_no_gameplay_field(self):
        room = {'map': 'Drydock', 'gameplay': {'vehicle_empty_seconds': 15}}
        self.assertNotIn('gameplay', lobby_rule_snapshot(room, {}))
        # A lobby on its defaults has no gameplay field; the host's list is what says it takes changes.
        self.assertEqual(lobby_rule_snapshot({'map': 'Drydock'}, CAPS)['gameplay'], {})
        saved = {'version': 1, 'gameplay': {'vehicle_empty_seconds': 15}}
        self.assertEqual(filter_lobby_rules(saved, lobby_rule_snapshot(room, {})), {'version': 1})
        self.assertEqual(filter_lobby_rules(saved, lobby_rule_snapshot(room, CAPS)), saved)

    def test_a_change_to_every_setting_leaves_the_starter(self):
        """About 110 vehicle values are planned (T3BackEndServer#1037); the request limit must let them out."""
        class Sent(Exception):
            pass

        client = object.__new__(CommunityClient)
        client.hostname, client.port, client.server_address, client.origin = 'lobby.test', 443, '127.0.0.1', 'https://lobby.test:443'
        client.token = client.test_source = client.context = None
        full = {'gameplay': {f'vehicle_grav_cycle_turn_torque_limit_{n:03}': 1234.567 for n in range(200)}}
        with (patch.object(CommunityClient, 'request_headers', return_value={}),
              patch('community_transport.PinnedHTTPSConnection', side_effect=Sent)):
            with self.assertRaises(Sent):
                client._request('rules', full)
            with self.assertRaisesRegex(CommunityError, 'too large'):
                client._request('team', full)

    def test_the_transport_accepts_what_the_dialog_sends(self):
        self.assertEqual(validated_gameplay_choices({'vehicle_empty_seconds': 0, 'sample_rule': 'on'}),
                         {'vehicle_empty_seconds': 0, 'sample_rule': 'on'})


STATIONS = dict(EMPTY, applies=[['stationVehicles', [True], 'vehicle stations are off']])
DEEP = dict(DRAG, applies=[['stationVehicles', [True], 'vehicle stations are off'], ['gameplay.sample_rule', ['on'], 'only with Sample rule on']])


class UnusedTests(unittest.TestCase):
    def test_a_setting_that_does_nothing_here_says_so(self):
        rows = [STATIONS, SAMPLE, DEEP]
        self.assertEqual(gameplay_rows({'gameplaySettings': rows}), rows)
        for room in ({}, {'stationVehicles': False}, None):
            self.assertEqual(gameplay_unused(STATIONS, room, {}, rows), 'vehicle stations are off')
        on = {'stationVehicles': True}
        self.assertIsNone(gameplay_unused(STATIONS, on, {}, rows))
        self.assertIsNone(gameplay_unused(SAMPLE, {}, {}, rows))
        # A setting may depend on another one: its default counts until the leader changes it.
        self.assertEqual(gameplay_unused(DEEP, on, {}, rows), 'only with Sample rule on')
        self.assertIsNone(gameplay_unused(DEEP, on, {'sample_rule': 'on'}, rows))
        text = gameplay_summary({'vehicle_empty_seconds': 15}, rows, {})
        self.assertIn('Changed: Empty vehicle stays: 15 s\nNot used in this lobby: Empty vehicle stays (vehicle stations are off)', text)
        self.assertNotIn('Not used', gameplay_summary({'vehicle_empty_seconds': 15}, [STATIONS], on))
        for bad in ('x', [[]], [['a', 'b', 'c']], [['a', [None], 'c']], [['a', [1], '']]):
            self.assertEqual(gameplay_rows({'gameplaySettings': [dict(EMPTY, applies=bad)]}), [])

    def test_the_window_says_so_and_follows_the_choices(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        dialog = GameplayDialog(root, [STATIONS, SAMPLE, DEEP], {'sample_drag': 1}, lambda _: None, {'stationVehicles': True})
        first, deep = dialog.notes['vehicle_empty_seconds'], dialog.notes['sample_drag']
        self.assertFalse(first.winfo_manager())
        self.assertEqual(deep.cget('text'), 'Not used in this lobby: only with Sample rule on.')
        self.assertTrue(deep.winfo_manager())
        dialog.fields['sample_rule'].set('On')
        dialog.fields['sample_rule'].event_generate('<<ComboboxSelected>>')
        self.assertFalse(deep.winfo_manager())
        dialog = GameplayDialog(root, [STATIONS], {}, lambda _: None, {})
        self.assertTrue(dialog.notes['vehicle_empty_seconds'].winfo_manager())

    def test_scrolling_over_a_field_never_changes_it(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        dialog = GameplayDialog(root, [EMPTY], {}, lambda _: None)
        self.assertTrue(dialog.fields['vehicle_empty_seconds'].bind('<MouseWheel>'))
        self.assertEqual(dialog.wheel_over_field(SimpleNamespace(delta=-120)), 'break')


TELEPORTS = {'key': 'outpost_teleports', 'label': 'Teleports', 'section': 'Outposts', 'default': 'on',
             'choices': [['on', 'On'], ['off', 'Off']], 'offered': [['outposts', ['on', 'off']]],
             'applies': [['outposts', ['on', 'off'], 'this map has no outpost'], ['outposts', ['on'], 'Outposts are off']]}


class OfferedTests(unittest.TestCase):
    def window(self, choices, room):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        applied = []
        return GameplayDialog(root, [EMPTY, TELEPORTS], choices, applied.append, room), applied

    def test_a_setting_shows_only_where_the_map_has_it(self):
        rows = [EMPTY, TELEPORTS]
        self.assertEqual(gameplay_rows({'gameplaySettings': rows}), rows)
        for room, shown in (({'outposts': 'on'}, True), ({'outposts': 'off'}, True), ({}, False), (None, False)):
            with self.subTest(room=room):
                self.assertEqual('Outposts' in gameplay_sections(rows, room), shown)
                self.assertEqual('Teleports' in gameplay_summary({'outpost_teleports': 'off'}, rows, room), shown)
                self.assertEqual('outpost_teleports' in self.window({}, room)[0].fields, shown)
        for bad in ('x', [[]], [['a']], [['a', 'b']], [['a', [None]]], [['', ['b']]]):
            self.assertEqual(gameplay_rows({'gameplaySettings': [dict(EMPTY, offered=bad)]}), [])

    def test_teleports_say_why_they_are_not_used(self):
        off, _ = self.window({}, {'outposts': 'off'})
        self.assertEqual(off.notes['outpost_teleports'].cget('text'), 'Not used in this lobby: Outposts are off.')
        on, _ = self.window({}, {'outposts': 'on'})
        self.assertFalse(on.notes['outpost_teleports'].winfo_manager())

    def test_a_choice_for_another_map_is_kept_until_everything_is_reset(self):
        choices = {'outpost_teleports': 'off'}
        dialog, applied = self.window(choices, {})
        dialog.fields['vehicle_empty_seconds'].set('30 s')
        dialog.submit()
        dialog, reset = self.window(choices, {})
        dialog.reset()
        dialog.submit()
        self.assertEqual((applied, reset), ([{'outpost_teleports': 'off', 'vehicle_empty_seconds': 30}], [{}]))


class RoomRuleTests(unittest.TestCase):
    """FIX(outposts-toggle) #821: the host says which rules a room has; the mode's name counts only when it doesn't."""

    def test_the_host_decides_which_rules_a_room_has(self):
        for room, flags, outposts in (
                ({'matchMode': 'future_mode', 'boundaryDefault': None, 'outposts': 'on'}, True, True),
                ({'matchMode': 'future_mode', 'boundaryDefault': None, 'outposts': 'off'}, True, True),
                ({'matchMode': 'future_mode', 'boundaryDefault': None, 'map': 'DMW_Example_T2'}, True, False),
                ({'matchMode': 'ctf', 'boundaryDefault': None, 'map': 'DMW_Example_T2', 'outposts': 'on'}, True, True),
                ({'matchMode': 'ctf', 'boundaryDefault': None, 'map': 'Katabatic', 'outposts': None}, True, False),
                ({'matchMode': 'tdm', 'map': 'Katabatic'}, False, False),
                # Hosts that say neither: Capture the Flag has flags, and an original map has an outpost.
                ({'matchMode': 'ctf', 'map': 'Katabatic'}, True, True),
                ({'map': 'Katabatic'}, True, True),
                ({'matchMode': 'ctf', 'map': 'DMW_Example_T2'}, True, False)):
            with self.subTest(room=room):
                self.assertEqual((room_has_flags(room), room_has_outposts(room)), (flags, outposts))
                saved = lobby_rule_snapshot({**room, 'boundaryOverridesEnabled': True}, {'matchRulesEnabled': True})
                self.assertEqual(('flagIndicators' in saved['rules'], 'retailCapturePoint' in saved['rules'],
                                  'boundary' in saved), (flags, outposts, flags))


class AdvancedTests(unittest.TestCase):
    def test_advanced_settings_wait_behind_their_own_view(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        many = [dict(DRAG, key=f'drag_{n}') for n in range(120)]
        applied = []
        dialog = GameplayDialog(root, [EMPTY, *many], {}, applied.append)
        first = dialog.fields['drag_0']
        self.assertFalse(dialog.advanced.get())
        self.assertFalse(first.winfo_manager())
        self.assertTrue(dialog.fields['vehicle_empty_seconds'].winfo_manager())
        self.assertFalse(dialog.scroll.winfo_manager())
        dialog.advanced.set(True)
        dialog.show()
        self.assertTrue(first.winfo_manager())
        self.assertTrue(dialog.scroll.winfo_manager())  # 120 settings scroll instead of leaving the screen
        self.assertLess(int(dialog.canvas['height']), root.winfo_screenheight())
        first.set('0.4')
        dialog.submit()
        self.assertEqual(applied, [{'drag_0': 0.4}])
        self.assertTrue(GameplayDialog(root, [EMPTY, *many], applied[0], applied.append).advanced.get())

    def test_many_changes_are_counted(self):
        rows = [dict(DRAG, key=f'drag_{n}') for n in range(6)]
        self.assertTrue(gameplay_summary({row['key']: 1 for row in rows}, rows).endswith('and 2 more'))


class GameplayLobby(MutatorLobby):
    def create(self, name, **options):
        return super().create(name, **options)

    def action(self, operation, **data):
        room = super().action(operation, **data)
        settings = data.get('preset', data)
        if operation == 'rules' and 'gameplay' in settings:
            self.room = room = {key: value for key, value in self.room.items() if key != 'gameplay'}
            if settings['gameplay']:
                room['gameplay'] = settings['gameplay']
        return room


class LauncherTests(unittest.TestCase):
    setUp = test_desktop_launcher.DesktopTest.setUp
    new_mutator_starter = test_desktop_launcher.DesktopTest.new_mutator_starter
    wait_for_mutator_response = test_desktop_launcher.DesktopTest.wait_for_mutator_response

    def dialog(self, app):
        app.open_gameplay_settings()
        window = next(child for child in app.mutators_window.winfo_children()
                      if isinstance(child, tk.Toplevel) and child.title() == 'Gameplay settings')
        return window

    def test_the_dialog_sends_only_what_changed(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        applied = []
        dialog = GameplayDialog(root, [EMPTY, SAMPLE], {'sample_rule': 'on'}, applied.append)
        self.assertEqual(dialog.fields['sample_rule'].get(), 'On')
        dialog.fields['vehicle_empty_seconds'].set('700')
        dialog.submit()
        self.assertIn('0 to 600', dialog.error.get())
        dialog.fields['vehicle_empty_seconds'].set('15 s')
        dialog.submit()
        dialog = GameplayDialog(root, [EMPTY, SAMPLE], applied[-1], applied.append)
        dialog.reset()
        dialog.submit()
        self.assertEqual(applied, [{'vehicle_empty_seconds': 15, 'sample_rule': 'on'}, {}])

    def test_only_the_leader_changes_settings_and_only_during_setup(self):
        lobby = GameplayLobby(**CAPS)
        app = self.new_mutator_starter(lobby)
        room = lobby.create('One')
        app.render(room)
        self.assertFalse(app.gameplay_button.instate(['disabled']))
        with patch('desktop_launcher.GameplayDialog') as window, patch.object(app, 'call_action') as call:
            app.open_gameplay_settings()
            apply = window.call_args.args[3]
            apply({'vehicle_empty_seconds': 15})
            call.assert_called_once_with('rules', gameplay={'vehicle_empty_seconds': 15})
            for changed in ({'players': [dict(room['players'][0], leader=False)]}, {'phase': 'starting'}, {'code': 'ZZZ234'}):
                with self.subTest(changed=changed):
                    call.reset_mock()
                    window.reset_mock()
                    app.room = {**room, **changed}  # the lobby changed while the window was open
                    apply({'vehicle_empty_seconds': 15})
                    call.assert_not_called()
            for changed in ({'players': [dict(room['players'][0], leader=False)]}, {'phase': 'starting'}):
                with self.subTest(button=changed):
                    app.render({**room, **changed})
                    self.assertTrue(app.gameplay_button.instate(['disabled']))
                    app.open_gameplay_settings()
                    window.assert_not_called()

    def test_the_row_follows_the_host(self):
        for caps in (CAPS, {}):
            with self.subTest(caps=bool(caps)):
                lobby = GameplayLobby(**caps)
                app = self.new_mutator_starter(lobby)
                app.render(lobby.create('One'))
                self.assertEqual(bool(app.gameplay_row.winfo_manager()), bool(caps))

    def test_a_choice_is_saved_restored_and_left_out_where_unknown(self):
        lobby = GameplayLobby(**CAPS)
        app = self.new_mutator_starter(lobby)
        app.create()
        self.wait_for_mutator_response(app, lambda: app.room is not None)
        app.call_action('rules', gameplay={'vehicle_empty_seconds': 15})
        self.wait_for_mutator_response(app, lambda: app.room.get('gameplay') == {'vehicle_empty_seconds': 15})
        self.assertIn('15 s', app.gameplay_text.get())
        path = app.lobby_rules_path.with_name('hybrid.json')
        with patch('desktop_launcher.filedialog.asksaveasfilename', return_value=str(path)):
            app.save_rule_preset()
        saved = json.loads(path.read_bytes())
        self.assertEqual(saved['gameplay'], {'vehicle_empty_seconds': 15})
        saved['gameplay']['newer'] = 1
        path.write_text(json.dumps(saved), encoding='utf-8')
        with (patch('desktop_launcher.filedialog.askopenfilename', return_value=str(path)),
              patch.object(app, 'call_action') as call):
            app.load_rule_preset()
            self.assertEqual(call.call_args.kwargs['preset']['gameplay'], {'vehicle_empty_seconds': 15})
            self.assertIn('left out: newer', app.mutator_feedback.get())
            call.reset_mock()
            app.caps.pop('gameplaySettings')
            app.render(app.room)
            app.load_rule_preset()
            self.assertNotIn('gameplay', call.call_args.kwargs['preset'])
            self.assertIn('vehicle empty seconds', app.mutator_feedback.get())
        app.close()
        app.close_worker.join(2)
        again = self.new_mutator_starter(GameplayLobby(**CAPS))
        again.create()
        self.wait_for_mutator_response(again, lambda: again.room is not None)
        self.assertEqual(again.room['gameplay'], {'vehicle_empty_seconds': 15})


if __name__ == '__main__':
    unittest.main()
