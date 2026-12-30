"""FIX(lobby-choices-kept) #826: a player's lobby settings stay until the player changes them."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import ast
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from boundary_controls import GameplayDialog, KEPT_ANOTHER, NOT_CONFIRMED, choice_text, plan_choices, saved_choices, send_choices
from community_maps import options
from community_transport import CommunityClient, CommunityConnectionError, CommunityError, DEFAULT_LOBBY_RULES, DEFAULT_MATCH_LIMITS
from desktop_launcher import Desktop, LOBBY_LOCK_RULES_ENABLED, lobby_values
import test_desktop_launcher
from test_desktop_launcher import FakeLobby

HANDLING = {'key': 'vehicle_handling', 'label': 'Vehicle handling', 'section': 'Vehicles', 'default': 'simple',
            'choices': [['simple', 'Simple'], ['full', 'Original physics']]}
EMPTY = {'key': 'vehicle_empty_seconds', 'label': 'Empty vehicle stays', 'section': 'Vehicles', 'default': 60,
         'low': 0, 'high': 600, 'unit': 's', 'choices': [[15, '15'], [60, '60']]}
CAPS = {'matchStartEnabled': True, 'matchRulesEnabled': True, 'matchLimitsEnabled': True, 'fallDamageEnabled': True,
        'privateLobbyAdmission': True, LOBBY_LOCK_RULES_ENABLED: True, 'waitForAllPlayersEnabled': True,
        'spectateEnabled': True, 'speedCapsEnabled': True, 'teamBalanceLimitEnabled': True, 'roomModeChange': 1,
        'lobbyModes': {'ctf': ['Drydock', 'Katabatic'], 'tdm': ['Drydock', 'Katabatic']},
        'gameplaySettings': [HANDLING, EMPTY]}
# Another value than the default for each setting that isn't in the host's own list. A new lobby control fails
# test_guard_every_control_is_a_setting_that_comes_back until lobby_values and this table have it.
OTHER = {'flagIndicators': False, 'botCount': 4, 'retailCapturePoint': False, 'fallDamage': True, 'weather': False,
         'boundary': {'mode': 'block'}, 'matchLimits': {'scoreLimit': 7, 'matchMinutes': 25}, 'teamBalanceLimit': 3,
         'waitForAllPlayers': True, 'speedCaps': {'light': 300, 'medium': 0, 'heavy': 0}, 'stationVehicles': False,
         'allowSpectators': False, 'blueSide': 'B'}


class HostLobby(FakeLobby):
    """Creates and changes a room as lobby_controller.py does, with defaults the host's operator may have set."""

    def __init__(self, *, defaults=None, refuse=(), **caps):
        super().__init__()
        self.room, self.defaults, self.refuse = None, defaults or {}, set(refuse)
        self.caps = {key: value for key, value in {**copy.deepcopy(CAPS), **caps}.items() if value is not None}
        self.lose = 0  # how many rules requests get no reply
        self.stations = {'Drydock', 'Katabatic'}

    def capabilities(self):
        return self.caps

    def create(self, name, *, locked=False, map_id=None, mode='ctf', **_options):
        self.calls.append(('create', name))
        self.room = {'code': f'LOBBY{sum(call[0] == "create" for call in self.calls)}', 'map': map_id or 'Drydock',
                     'phase': 'setup', 'playerId': 'one', 'matchMode': mode,
                     'players': [{'id': 'one', 'name': name, 'team': None, 'leader': True}],
                     'availableMaps': options(('Drydock', 'Katabatic')), 'locked': locked, 'allowSpectators': True,
                     'weather': None, 'weatherDefault': True, 'waitForAllPlayers': False, 'teamBalanceLimit': 1,
                     'speedCaps': {'light': 0, 'medium': 0, 'heavy': 0}, 'blueSide': 'A',
                     'rules': dict(DEFAULT_LOBBY_RULES)}
        if self.defaults:
            self.room['gameplay'] = dict(self.defaults)
        self.enter_mode(mode)
        return copy.deepcopy(self.room)

    def enter_mode(self, mode):
        flags = mode == 'ctf'
        self.room['matchMode'] = mode
        self.room['rules']['flagIndicators'] = flags
        self.room['matchLimits'] = dict(DEFAULT_MATCH_LIMITS)
        for key in ('boundary', 'boundaryDefault', 'boundaryOverridesEnabled', 'stationVehicles'):
            self.room.pop(key, None)
        if flags:
            self.room.update(boundary=None, boundaryDefault={'mode': 'flag_only'}, boundaryOverridesEnabled=True)
        self.enter_map(self.room['map'])

    def enter_map(self, name):
        self.room['map'] = name
        self.room.pop('stationVehicles', None)
        if self.room['matchMode'] == 'ctf' and name in self.stations:
            self.room['stationVehicles'] = True

    def action(self, operation, **data):
        self.calls.append((operation, copy.deepcopy(data)))
        if operation == 'mode':
            self.enter_mode(data['matchMode'])
        elif operation == 'map':
            self.enter_map(data['map'])
        elif operation == 'spectators':
            self.room['allowSpectators'] = data['allow']
        elif operation == 'rules':
            if self.lose:
                self.lose -= 1
                raise CommunityConnectionError('No reply.')
            settings = dict(data.get('preset', data))
            settings.pop('version', None)
            rules = settings.pop('rules', {key: settings.pop(key) for key in DEFAULT_LOBBY_RULES if key in settings})
            asked = {*rules, *settings, *('gameplay.' + key for key in settings.get('gameplay', {}))}
            if refused := sorted(asked & self.refuse):
                raise CommunityError(f'Refused: {refused[0]}.')
            if 'gameplay' in settings:
                gameplay = {row['key']: settings['gameplay'][row['key']] for row in self.caps['gameplaySettings']
                            if settings['gameplay'].get(row['key'], row['default']) != row['default']}
                self.room.pop('gameplay', None)
                settings = {**settings, 'gameplay': gameplay}
                if not gameplay:
                    del settings['gameplay']
            self.room['rules'].update(rules)
            self.room.update(settings)
        return copy.deepcopy(self.room)


class LogicTests(unittest.TestCase):
    ROWS = [HANDLING, EMPTY]

    def test_guard_only_what_the_server_cannot_take_has_a_reason(self):
        chosen = {'boundary': {'mode': 'block'}, 'weather': False, 'fallDamage': True, 'gameplay.gone': 3, 'old_rule': 1,
                  'gameplay.vehicle_empty_seconds': 9999, 'gameplay.vehicle_handling': 'full', 'stationVehicles': True,
                  'flagIndicators': True, 'retailCapturePoint': True, 'waitForAllPlayers': False}
        todo, unused = plan_choices(chosen, {'gameplay.vehicle_empty_seconds': 60}, self.ROWS, flags=False)
        self.assertEqual(todo, {})
        # The map or mode has no use for the others: vehicles, flags, outposts, boundary, weather and a hidden setting.
        self.assertEqual(unused.keys(), {'fallDamage', 'gameplay.gone', 'old_rule', 'gameplay.vehicle_empty_seconds'})
        self.assertIn('any more', unused['gameplay.vehicle_empty_seconds'])
        self.assertIn('This Starter', unused['old_rule'])
        self.assertIn('This server', unused['gameplay.gone'])
        self.assertIn('This server', plan_choices(chosen, {}, self.ROWS)[1]['boundary'])  # flags, but no boundary changes

    def test_guard_switches_are_named_only_on_a_server_without_lobby_rules(self):
        for name in ('flagIndicators', 'retailCapturePoint', 'stationVehicles'):
            with self.subTest(name=name):
                for value in (False, True):
                    self.assertEqual(plan_choices({name: value}, {}, [], flags=False), ({}, {}))
                self.assertEqual(plan_choices({name: True}, {name: False}, []), ({name: True}, {}))
                self.assertEqual(plan_choices({name: False}, {}, [], rules=False), ({}, {}))
        self.assertEqual(plan_choices({}, {}, [], flags=False), ({}, {}))
        self.assertIn('server', plan_choices({'retailCapturePoint': True}, {}, [], rules=False)[1].get('retailCapturePoint', ''))

    def headless(self, room, saved, folder):
        """What the Starter's choice code needs, without a window. show_choices_notice records each request for one."""
        app = Mock(spec=Desktop, room=room, caps={**CAPS, 'gameplaySettings': [HANDLING, EMPTY, self.TIED]}, choices_told=[],
                   damaged_settings=[], pending_map=None, pending_mode_change=None, closing=False, busy=False,
                   background_busy=False, queued_action=None, lobby=Mock(), choices_code=room['code'],
                   lobby_rules_path=Path(folder) / 'rules.json', lobby_access_path=Path(folder) / 'access.json',
                   choices_due={'code': room['code'], 'event': 'map', 'previous': None, 'tries': 0, 'at': 0})
        app.lobby_rules_path.write_text(json.dumps({'version': 1, **saved}), encoding='utf-8')
        for name in ('chosen_for', 'forget_told', 'inactive_gameplay'):
            if hasattr(Desktop, name):
                setattr(app, name, getattr(Desktop, name).__get__(app))
        return app

    TIED = dict(EMPTY, key='tied', label='Tied', applies=[['stationVehicles', [True], 'vehicle stations are off']])

    def test_guard_the_starter_asks_for_a_window_only_for_a_problem(self):
        fits = {'stationVehicles': True, 'weather': False, 'gameplay': {'tied': 15}}
        for problem in ({}, {'gone': 3}):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory() as folder:
                lobby = HostLobby()
                room = lobby.create('One')
                lobby.enter_mode('tdm')
                room = {**copy.deepcopy(lobby.room), 'gameplay': {'tied': 15}, 'weatherDefault': None}
                app = self.headless(room, {**fits, 'gameplay': {**fits['gameplay'], **problem}}, folder)
                with contextlib.redirect_stdout(io.StringIO()):
                    Desktop.flush_lobby_choices(app)
                    Desktop.remember_lobby_edit(app, room, 'rules', {'stationVehicles': True}, {**room, 'stationVehicles': False})
                rows = [entry for call in app.show_choices_notice.call_args_list for entry in call.args[0]]
                self.assertEqual([entry[0] for entry in rows], list(problem))
                app.run_async.assert_not_called()

    def test_guard_one_refusal_costs_one_setting(self):
        room, taken = {'gameplay': {'other': 1}}, {}

        def act(_operation, preset=None, **alone):
            parts = dict(preset or alone)
            parts.pop('version', None)
            flat = {**parts.pop('rules', {}), **{'gameplay.' + key: value for key, value in parts.pop('gameplay', {}).items()}, **parts}
            if 'botCount' in flat:
                raise CommunityError('Too many bots.')
            taken.update(flat)
            return room

        todo = {'botCount': 9, 'fallDamage': True, 'weather': False, 'gameplay.vehicle_handling': 'full', 'blueSide': 'B'}
        _room, refused = send_choices(act, room, todo)
        self.assertEqual(refused, {'botCount': 'Too many bots.'})
        self.assertEqual({name: taken[name] for name in todo if name in taken},
                         {name: value for name, value in todo.items() if name != 'botCount'})
        self.assertEqual(taken['gameplay.other'], 1)  # the host replaces the whole list, so its other changes go along

    def test_a_lost_connection_stops_at_once_and_a_closed_lobby_is_an_error(self):
        calls = []

        def lose(*_args, **_data):
            calls.append(1)
            raise CommunityConnectionError('No reply.')

        self.assertEqual(send_choices(lose, {}, {'weather': False, 'blueSide': 'B'})[1],
                         {'weather': NOT_CONFIRMED, 'blueSide': NOT_CONFIRMED})
        self.assertEqual(len(calls), 1)

        def closed(*_args, **_data):
            raise CommunityError('This lobby is gone.', 'lobby_missing')

        with self.assertRaises(CommunityError):
            send_choices(closed, {}, {'weather': False})

    def test_saved_files_of_earlier_releases_are_read(self):
        saved = {'version': 1, 'rules': {'fallDamage': True}, 'gameplay': {'vehicle_handling': 'full'},
                 'matchLimits': {'scoreLimit': 5, 'matchMinutes': None}, 'tdmLimits': {'scoreLimit': 40, 'matchMinutes': 15}}
        keys = ('matchLimits', 'tdmLimits', 'arenaLimits')
        self.assertEqual(saved_choices(saved, {'locked': True, 'allowSpectators': False}, 'tdmLimits', keys),
                         {'fallDamage': True, 'gameplay.vehicle_handling': 'full',
                          'matchLimits': saved['tdmLimits'], 'allowSpectators': False})
        self.assertNotIn('matchLimits', saved_choices(saved, {}, 'arenaLimits', keys))
        for damaged in ({}, {'version': 2, 'weather': False}, {'version': 1, 'rules': 'x', 'gameplay': []}):
            self.assertEqual(saved_choices(damaged, {}, 'matchLimits', keys), {})

    def test_values_read_as_the_lobby_shows_them(self):
        for name, value, text in (('weather', None, 'Map default'), ('fallDamage', True, 'On'), ('botCount', 0, 'Off'),
                                  ('gameplay.vehicle_handling', 'full', 'Original physics'), ('blueSide', 'B', 'Side B'),
                                  ('speedCaps', {'light': 300, 'heavy': 0}, 'Light 300 km/h, Heavy Off'),
                                  ('matchLimits', {'scoreLimit': 0, 'matchMinutes': 20}, 'Score: Unlimited, time: 20 min')):
            self.assertEqual(choice_text(name, value, self.ROWS), text)

    def test_guard_every_control_is_a_setting_that_comes_back(self):
        """Every setting a control sends must be in lobby_values, or the next lobby forgets it."""
        sent = set()
        for name in ('desktop_launcher.py', 'vehicle_actions.py'):
            for node in ast.walk(ast.parse((Path(__file__).parent / name).read_text(encoding='utf-8'))):
                if (isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'call_action' and node.args
                        and getattr(node.args[0], 'value', None) == 'rules'):
                    sent.update(word.arg for word in node.keywords)
        self.assertGreater(len(sent), 10)
        lobby = HostLobby()
        known = lobby_values(lobby.create('One'), lobby.caps)
        # The lock travels with the request that creates the lobby; the other two carry settings by name.
        self.assertEqual(sent - {'locked', 'preset', 'gameplay'} - known.keys(), set())
        self.assertEqual({name for name in known if not name.startswith('gameplay.')}, OTHER.keys())


class LobbyTests(unittest.TestCase):
    setUp = test_desktop_launcher.DesktopTest.setUp
    new_mutator_starter = test_desktop_launcher.DesktopTest.new_mutator_starter
    wait_for_mutator_response = test_desktop_launcher.DesktopTest.wait_for_mutator_response

    def start(self, lobby):
        """A Starter in a new lobby, as after a restart: only the saved files are left from before."""
        app = self.new_mutator_starter(lobby)
        app.create()
        self.quiet(app)
        return app

    def quiet(self, app):
        self.wait_for_mutator_response(app, lambda: app.room is not None and app.choices_due is None and app.pending_map is None
                    and app.pending_mode_change is None)

    def others(self, lobby):
        return {**OTHER, **{'gameplay.' + row['key']: next(value for value, _ in row['choices'] if value != row['default'])
                            for row in lobby.caps['gameplaySettings']}}

    def choose(self, app, name, value):
        """Send one change as the lobby's own control does."""
        if name == 'allowSpectators':
            app.call_action('spectators', allow=value)
        elif name.startswith('gameplay.'):
            app.call_action('rules', gameplay={**app.room.get('gameplay', {}), name.removeprefix('gameplay.'): value})
        else:
            app.call_action('rules', **{name: value})
        self.wait_for_mutator_response(app, lambda: lobby_values(app.room, app.caps)[name] == value)

    def choose_all(self, app):
        wanted = self.others(app.lobby)
        for name, value in wanted.items():
            self.choose(app, name, value)
        return wanted

    def change_mode(self, app, mode):
        app.call_action('mode', matchMode=mode)
        self.wait_for_mutator_response(app, lambda: app.room['matchMode'] == mode)
        self.quiet(app)

    def change_map(self, app, name):
        app.map_name.set(app.map_picker_labels[name])
        app.choose_map()
        self.wait_for_mutator_response(app, lambda: app.room['map'] == name)
        self.quiet(app)

    def told(self, app):
        return [] if app.choices_notice is None else app.choices_notice.entries

    def test_guard_every_choice_survives_restart_map_and_mode_on_a_host_with_its_own_defaults(self):
        first = self.start(HostLobby())
        wanted = self.choose_all(first)
        first.close()
        first.close_worker.join(2)
        # The host now gives new lobbies other gameplay values, which is what stopped every choice from coming back.
        app = self.start(HostLobby(defaults={'vehicle_empty_seconds': 120}))
        self.assertEqual(lobby_values(app.room, app.caps), wanted)
        self.change_map(app, 'Katabatic')
        self.assertEqual(lobby_values(app.room, app.caps), wanted)
        self.change_mode(app, 'tdm')
        self.change_mode(app, 'ctf')
        self.assertEqual(lobby_values(app.room, app.caps), wanted)

    def test_guard_catalog_survives_restart_map_mode_and_server_changes(self):
        """Set T3_GAMEPLAY_SETTINGS_REPLY to the paired host's list_reply()[1] JSON to exercise every live row."""
        path = os.environ.get('T3_GAMEPLAY_SETTINGS_REPLY')
        # Standalone CI has no host checkout. Exercise a catalog larger than the old notice limit.
        rows = (json.loads(Path(path).read_text(encoding='utf-8-sig'))['settings'] if path else
                [HANDLING, EMPTY] + [dict(EMPTY, key=f'timer_{i}', label=f'Timer {i}') for i in range(135)])
        self.assertTrue(rows)

        class CatalogLobby(HostLobby):
            def enter_map(self, name):
                super().enter_map(name)
                for row in self.caps['gameplaySettings']:
                    for key, accepted in row.get('offered', []):
                        if name == 'Drydock':
                            self.room[key] = accepted[0]
                        else:
                            self.room.pop(key, None)

        first = self.start(CatalogLobby(gameplaySettings=rows))
        alternate = {}
        for row in rows:
            candidates = [value for value, _ in row['choices']]
            if 'low' in row:
                candidates += [row['low'], row['high']]
            self.assertTrue(any(v != row['default'] for v in candidates), row['key'])
            alternate[row['key']] = next(v for v in candidates if v != row['default'])
        self.assertEqual(len(alternate), len(rows))
        self.assertEqual({k[9:] for k in lobby_values(first.room, first.caps) if k.startswith('gameplay.')},
                         alternate.keys())
        # A single Apply in the real dialog sends all overrides, including typed numbers and advanced fields.
        dialog = GameplayDialog(first.root, rows, {}, lambda values: first.call_action('rules', gameplay=values), first.room)
        for row in rows:
            dialog.fields[row['key']].set(choice_text('gameplay.' + row['key'], alternate[row['key']], rows))
        self.assertEqual(dialog.values(), alternate)
        dialog.submit()
        self.wait_for_mutator_response(first, lambda: first.room.get('gameplay') == alternate)
        saved = first.lobby_rules_path.read_bytes()
        self.assertEqual(json.loads(saved)['gameplay'], alternate)
        first.close()
        first.close_worker.join(2)

        # The next host removed all of these keys. The same notice must not repeat after a restart.
        missing = self.start(HostLobby(gameplaySettings=[]))
        self.assertCountEqual([line[0] for line in self.told(missing)], [key.replace('_', ' ') for key in alternate])
        missing.close()
        missing.close_worker.join(2)
        self.assertEqual(self.told(self.start(HostLobby(gameplaySettings=[]))), [])

        # All defaults changed between versions. The new host echoes no overrides for these choices.
        updated = [dict(row, default=alternate[row['key']]) for row in rows]
        app = self.start(CatalogLobby(gameplaySettings=updated))
        self.assertFalse(app.room.get('gameplay'))
        self.change_map(app, 'Katabatic')
        self.change_mode(app, 'tdm')
        self.change_mode(app, 'ctf')
        self.change_map(app, 'Drydock')
        self.assertEqual(app.lobby_rules_path.read_bytes(), saved)
        back = self.start(CatalogLobby(gameplaySettings=rows))
        self.assertEqual(back.room.get('gameplay'), alternate)
        self.assertEqual(back.lobby_rules_path.read_bytes(), saved)

    def test_guard_a_choice_that_stops_applying_opens_no_window(self):
        row = dict(EMPTY, applies=[['stationVehicles', [True], 'vehicle stations are off']])
        app = self.start(HostLobby(gameplaySettings=[row]))
        self.choose(app, 'gameplay.vehicle_empty_seconds', 15)
        self.choose(app, 'stationVehicles', False)
        self.change_mode(app, 'tdm')
        self.change_mode(app, 'ctf')
        self.choose(app, 'stationVehicles', True)
        app.lobby.stations = {'Drydock'}
        self.change_map(app, 'Katabatic')
        self.assertNotIn('stationVehicles', app.room)
        self.change_map(app, 'Drydock')
        self.assertTrue(app.room['stationVehicles'])
        self.assertEqual(app.room['gameplay'], {'vehicle_empty_seconds': 15})
        self.assertIsNone(app.choices_notice)
        self.assertEqual(json.loads(app.lobby_rules_path.read_bytes())['gameplay'], {'vehicle_empty_seconds': 15})

    def test_guard_a_refusal_is_listed_without_what_does_not_apply(self):
        first = self.start(HostLobby())
        self.choose_all(first)
        self.choose(first, 'stationVehicles', True)
        lobby = HostLobby(refuse=('botCount',))
        lobby.stations = set()
        app = self.start(lobby)
        self.assertEqual(self.told(app), [('Bots', '4', 'Off', 'Refused: botCount.')])
        self.assertTrue(app.choices_notice.window.winfo_viewable())
        self.close_notice(app)
        self.change_mode(app, 'tdm')
        self.assertIsNone(app.choices_notice)

    def test_guard_a_host_edit_cannot_replace_the_requested_value(self):
        app = self.start(HostLobby())
        action = app.lobby.action

        def stubborn(operation, **data):
            room = action(operation, **data)
            room['teamBalanceLimit'] = 2
            room['gameplay'] = {'vehicle_empty_seconds': 30}
            return room

        app.lobby.action = stubborn
        app.call_action('rules', preset={'version': 1, 'teamBalanceLimit': 3, 'gameplay': {'vehicle_empty_seconds': 15}})
        self.wait_for_mutator_response(app, lambda: app.room['teamBalanceLimit'] == 2)
        self.assertCountEqual(self.told(app), [('Max team size difference', '3', '2', KEPT_ANOTHER),
                                               ('Empty vehicle stays', '15 s', '30 s', KEPT_ANOTHER)])
        again = self.start(HostLobby())
        self.assertEqual(again.room['teamBalanceLimit'], 3)
        self.assertEqual(again.room['gameplay'], {'vehicle_empty_seconds': 15})

    def test_guard_station_eligibility_uses_the_final_reply(self):
        row = dict(EMPTY, applies=[['stationVehicles', [True], 'vehicle stations are off']])

        class StationsOff(HostLobby):
            def enter_map(self, name):
                super().enter_map(name)
                self.room['stationVehicles'] = False

        for refused in (False, True):
            with self.subTest(refused=refused):
                lobby = StationsOff(gameplaySettings=[row], refuse=['stationVehicles'] if refused else [])
                app = self.new_mutator_starter(lobby)
                app.write_lobby_preferences(app.lobby_rules_path, {'version': 1, 'stationVehicles': True,
                                                                  'gameplay': {'vehicle_empty_seconds': 15}})
                app.create()
                self.quiet(app)
                self.assertEqual(app.room['gameplay'], {'vehicle_empty_seconds': 15})
                self.assertIs(app.room['stationVehicles'], not refused)
                expected = [('Vehicle stations', 'On', 'Off', 'Refused: stationVehicles.')]
                self.assertCountEqual(self.told(app), expected if refused else [])

    def test_guard_renamed_and_restricted_choices_return_unchanged(self):
        first = self.start(HostLobby())
        self.choose(first, 'gameplay.vehicle_empty_seconds', 15)
        self.choose(first, 'gameplay.vehicle_handling', 'full')
        saved = first.lobby_rules_path.read_bytes()
        other = self.start(HostLobby(gameplaySettings=[dict(EMPTY, low=30, choices=[[60, '60']]),
                                                       dict(HANDLING, key='renamed_handling')]))
        self.assertFalse(other.room.get('gameplay'))
        self.assertCountEqual(self.told(other), [
            ('Empty vehicle stays', '15 s', '60 s', 'This server does not take this value any more.'),
            ('vehicle handling', 'full', 'Not used here', 'This server does not have this setting.')])
        self.assertEqual(other.lobby_rules_path.read_bytes(), saved)
        again = self.start(HostLobby())
        self.assertEqual(again.room['gameplay'], {'vehicle_empty_seconds': 15, 'vehicle_handling': 'full'})

    def test_guard_a_host_default_reaches_only_settings_never_chosen(self):
        first = self.start(HostLobby())
        self.choose(first, 'fallDamage', True)
        self.choose(first, 'gameplay.vehicle_empty_seconds', 15)
        self.choose(first, 'gameplay.vehicle_empty_seconds', 60)  # back on the default is a choice too
        app = self.start(HostLobby(defaults={'vehicle_handling': 'full', 'vehicle_empty_seconds': 120}))
        self.assertTrue(app.room['rules']['fallDamage'])
        self.assertEqual(app.room['gameplay'], {'vehicle_handling': 'full'})
        self.assertEqual(self.told(app), [])
        saved = json.loads(app.lobby_rules_path.read_bytes())
        self.assertEqual(saved['gameplay'], {'vehicle_empty_seconds': 60})  # the host's own value is no choice

    def test_guard_an_explicit_default_survives_an_unchanged_reply(self):
        untouched = dict(EMPTY, key='other_timer', label='Other timer')
        first = self.start(HostLobby(defaults={'vehicle_handling': 'full'}, gameplaySettings=[HANDLING, EMPTY, untouched]))
        dialog = GameplayDialog(first.root, first.caps['gameplaySettings'], first.room['gameplay'],
                                lambda changed: first.call_action('rules', gameplay=changed), first.room)
        self.assertEqual(dialog.fields['vehicle_empty_seconds'].get(), 'Default (60 s)')
        dialog.fields['vehicle_empty_seconds'].set('60 s')
        dialog.submit()
        self.wait_for_mutator_response(first, lambda: any(call[0] == 'rules' for call in first.lobby.calls))
        self.assertEqual(first.room['gameplay'], {'vehicle_handling': 'full'})
        self.assertTrue(first.lobby_rules_path.exists())
        self.assertEqual(json.loads(first.lobby_rules_path.read_bytes())['gameplay'], {'vehicle_empty_seconds': 60})
        first.close()
        first.close_worker.join(2)
        again = self.start(HostLobby(defaults={'vehicle_empty_seconds': 120}))
        self.assertEqual(lobby_values(again.room, again.caps)['gameplay.vehicle_empty_seconds'], 60)
        self.assertNotIn('gameplay', again.room)
        self.assertEqual(self.told(again), [])

    def station_lobby(self):
        class StationLobby(HostLobby):
            inventory_maps = {'Drydock'}

            def create(self, *args, **kwargs):
                super().create(*args, **kwargs)
                self.room['code'] = 'ABC234'  # A valid code for CommunityClient._remember.
                return copy.deepcopy(self.room)

            def enter_map(self, name):
                super().enter_map(name)
                self.room.pop('inventoryStations', None)
                if name in self.inventory_maps:
                    self.room['inventoryStations'] = True

        row = {'key': 'inventory_station_lockout_s', 'label': 'Inventory station lockout per player',
               'section': 'Stations', 'default': 15, 'low': 0, 'high': 120, 'unit': 's', 'choices': [[0, 'None'], [15, '15']],
               'offered': [['inventoryStations', [True]]],
               'applies': [['inventoryStations', [True], 'this map has no inventory stations']]}
        return StationLobby(gameplaySettings=[row])

    def test_guard_a_hidden_gameplay_choice_comes_back_without_a_window(self):
        app = self.start(self.station_lobby())
        row = app.caps['gameplaySettings'][0]
        self.choose(app, 'gameplay.' + row['key'], 0)
        saved = app.lobby_rules_path.read_bytes()
        self.change_map(app, 'Katabatic')
        self.assertEqual(app.room['gameplay'], {row['key']: 0})  # The host still echoes the hidden choice.
        self.change_mode(app, 'tdm')
        self.change_map(app, 'Drydock')
        self.assertIn(row['label'] + ': None', app.gameplay_text.get())
        self.change_map(app, 'Katabatic')
        self.assertIsNone(app.choices_notice)
        self.assertEqual(app.lobby_rules_path.read_bytes(), saved)
        # A new room on a map without stations has no echo. Wait until its map offers the setting again.
        other = self.station_lobby()
        other.inventory_maps = {'Katabatic'}
        again = self.start(other)
        self.assertNotIn('gameplay', again.room)
        self.change_map(again, 'Katabatic')
        self.assertEqual(again.room['gameplay'], {row['key']: 0})
        self.change_map(again, 'Drydock')
        self.assertIsNone(again.choices_notice)

    def rejoin_shared_lobby(self, *, leader):
        first = self.start(self.station_lobby())
        self.choose(first, 'fallDamage', True)
        self.choose(first, 'gameplay.inventory_station_lockout_s', 0)
        saved = first.lobby_rules_path.read_bytes()
        self.change_map(first, 'Katabatic')
        self.change_mode(first, 'tdm')
        self.assertEqual(self.told(first), [])

        # Recover an existing seat through the public setup join. Only the transport reply is simulated.
        lobby = self.station_lobby()
        lobby.room = copy.deepcopy(first.room)
        lobby.room['players'][0]['leader'] = leader
        lobby.room['players'].append({'id': 'two', 'name': 'Two', 'team': None, 'leader': not leader})
        lobby.room['rules']['fallDamage'] = False  # The open room now differs from this PC.
        if not leader:
            lobby.room['gameplay']['inventory_station_lockout_s'] = 30
        target = {'id': 'd' * 32, 'setup': True}
        client = object.__new__(CommunityClient)
        client.lock = threading.RLock()
        client._request = Mock(return_value={'lobbyId': target['id'], 'room': copy.deepcopy(lobby.room), 'token': 't' * 32})
        lobby.join_setup_lobby = client.join_setup_lobby
        app = self.new_mutator_starter(lobby)
        app.join_live_target(target, 'auto')
        self.quiet(app)
        client._request.assert_called_once_with('join-lobby', {'lobbyId': target['id'], 'name': 'One'}, use_lobby_token=False)
        self.assertEqual((client.code, client.player_id), ('ABC234', 'one'))
        self.assertFalse(app.room['locked'])
        self.assertFalse(app.fall_damage.get())
        self.assertEqual(self.told(app), [])
        self.assertEqual(app.lobby_rules_path.read_bytes(), saved)
        return app, saved

    def test_guard_rejoin_keeps_a_hidden_choice_without_a_window(self):
        app, saved = self.rejoin_shared_lobby(leader=True)
        self.change_map(app, 'Drydock')
        self.assertEqual(lobby_values(app.room, app.caps)['gameplay.inventory_station_lockout_s'], 0)
        self.assertEqual(self.told(app), [])
        self.change_map(app, 'Katabatic')
        self.assertFalse(any(call[0] == 'rules' for call in app.lobby.calls))
        self.assertFalse(app.lobby.room['rules']['fallDamage'])
        self.assertEqual(app.lobby.room['gameplay'], {'inventory_station_lockout_s': 0})
        self.assertEqual(app.lobby_rules_path.read_bytes(), saved)
        self.assertEqual(self.told(app), [])

    def test_rejoining_as_a_guest_leaves_the_lobby_and_saved_choices_alone(self):
        app, _ = self.rejoin_shared_lobby(leader=False)
        self.assertEqual(app.fall_toggle.cget('state'), 'disabled')
        self.assertEqual(app.room['gameplay'], {'inventory_station_lockout_s': 30})
        self.assertFalse(any(call[0] == 'rules' for call in app.lobby.calls))

    def test_a_matching_but_invalid_choice_is_still_named_only_once(self):
        app = self.new_mutator_starter(self.station_lobby())
        # A value saved with decimals can equal the new whole-number default but fail validation.
        app.write_lobby_preferences(app.lobby_rules_path, {'version': 1, 'gameplay': {'inventory_station_lockout_s': 15.0}})
        app.create()
        self.quiet(app)
        self.assertEqual([entry[3] for entry in self.told(app)], ['This server does not take this value any more.'])
        self.close_notice(app)
        self.change_mode(app, 'tdm')
        self.assertEqual(self.told(app), [])

    def test_guard_a_refused_or_missing_choice_is_named_and_stays_saved(self):
        first = self.start(HostLobby())
        wanted = self.choose_all(first)
        saved = first.lobby_rules_path.read_bytes()
        lobby = HostLobby(refuse=('botCount',), gameplaySettings=[HANDLING])
        app = self.start(lobby)
        self.assertEqual(lobby_values(app.room, app.caps),
                         {**{name: value for name, value in wanted.items() if name != 'gameplay.vehicle_empty_seconds'},
                          'botCount': 0})
        self.assertCountEqual(self.told(app), [
            ('vehicle empty seconds', '15', 'Not used here', 'This server does not have this setting.'),
            ('Bots', '4', 'Off', 'Refused: botCount.')])
        self.assertTrue(app.choices_notice.window.winfo_viewable())
        self.choose(app, 'gameplay.vehicle_handling', 'simple')
        kept = json.loads(app.lobby_rules_path.read_bytes())
        self.assertEqual(kept, {**json.loads(saved), 'gameplay': {'vehicle_handling': 'simple', 'vehicle_empty_seconds': 15}})

    def test_guard_an_edit_the_reply_drops_stays_saved_without_a_window(self):
        lobby = HostLobby()
        app = self.start(lobby)
        self.choose(app, 'stationVehicles', False)
        action = lobby.action

        def omit_switch(operation, **data):
            reply = action(operation, **data)
            if operation == 'rules' and 'stationVehicles' in data:
                lobby.room.pop('stationVehicles', None)
                reply.pop('stationVehicles', None)
            return reply

        lobby.action = omit_switch
        app.call_action('rules', stationVehicles=True)
        self.wait_for_mutator_response(app, lambda: 'stationVehicles' not in app.room)
        self.assertIs(json.loads(app.lobby_rules_path.read_bytes())['stationVehicles'], True)
        self.change_mode(app, 'tdm')
        self.change_mode(app, 'ctf')
        self.assertIs(app.room['stationVehicles'], True)
        self.assertIsNone(app.choices_notice)

    def test_guard_switches_and_boundary_come_back_without_a_window(self):
        app = self.start(HostLobby())
        for name in ('flagIndicators', 'retailCapturePoint', 'stationVehicles'):
            self.choose(app, name, False)
            self.choose(app, name, True)
        self.choose(app, 'boundary', {'mode': 'block'})
        saved = app.lobby_rules_path.read_bytes()
        self.change_mode(app, 'tdm')
        self.change_map(app, 'Katabatic')
        # Restore some by request and the others directly from the host snapshot.
        app.lobby.room['rules']['retailCapturePoint'] = False
        self.change_mode(app, 'ctf')
        self.assertTrue(app.room['rules']['retailCapturePoint'])
        self.assertEqual(app.room['boundary'], {'mode': 'block'})
        self.change_mode(app, 'tdm')
        self.assertIsNone(app.choices_notice)
        self.assertEqual(app.lobby_rules_path.read_bytes(), saved)

    def close_notice(self, app):
        app.choices_notice.window.destroy()
        app.choices_notice = None

    def test_guard_a_damaged_file_is_kept_and_named_once(self):
        first = self.start(HostLobby())
        path = first.lobby_rules_path
        for damaged in (b'{"version": 1, "rules": {"botC', b'[]', b'\xff\xfe', b' ' * (1 << 20)):
            path.write_bytes(damaged)
            app = self.start(HostLobby())
            self.assertEqual([entry[0] for entry in self.told(app)], ['Saved lobby settings'])
            copy_of = path.with_name('last-lobby-rules.bad.json')
            self.assertIn(copy_of.name, self.told(app)[0][3])
            self.close_notice(app)
            self.choose(app, 'botCount', 4)  # writes a new file
            self.assertEqual(copy_of.read_bytes(), damaged)
            self.change_map(app, 'Katabatic')
            self.assertEqual(self.told(app), [])
            self.assertEqual(self.told(self.start(HostLobby())), [])

    def test_guard_the_same_refusal_is_named_once(self):
        self.choose(self.start(HostLobby()), 'botCount', 4)
        lobby = HostLobby(refuse=('botCount',))
        app = self.start(lobby)
        self.assertEqual([entry[0] for entry in self.told(app)], ['Bots'])
        self.close_notice(app)
        self.change_map(app, 'Katabatic')
        self.change_mode(app, 'tdm')
        self.assertEqual(self.told(app), [])
        self.assertEqual(self.told(self.start(HostLobby(refuse=('botCount',)))), [])  # nor after a restart
        lobby.refuse = set()
        self.change_mode(app, 'ctf')
        self.assertEqual(app.room['rules']['botCount'], 4)  # still sent every time
        # It worked in between, so the same refusal is news again; and so is another choice.
        self.assertEqual([entry[0] for entry in self.told(self.start(HostLobby(refuse=('botCount',))))], ['Bots'])
        self.choose(self.start(HostLobby()), 'botCount', 6)
        self.assertEqual([entry[1] for entry in self.told(self.start(HostLobby(refuse=('botCount',))))], ['6'])

    def test_guard_the_newest_lines_are_the_ones_kept(self):
        first = self.start(HostLobby())
        self.choose(first, 'botCount', 4)
        first.write_lobby_preferences(first.told_choices_path, {'version': 1, 'told': [
            [f'a{number:02}', '1', '', 'Gone.'] for number in range(50)]})
        self.assertEqual(len(self.told(self.start(HostLobby(refuse=('botCount',))))), 1)
        self.assertEqual(self.told(self.start(HostLobby(refuse=('botCount',)))), [])

    def test_a_setting_nobody_here_has_is_named_once_across_restarts(self):
        first = self.start(HostLobby())
        self.choose(first, 'gameplay.vehicle_empty_seconds', 15)
        older = {'gameplaySettings': [HANDLING]}
        self.assertEqual([entry[0] for entry in self.told(self.start(HostLobby(**older)))], ['vehicle empty seconds'])
        self.assertEqual(self.told(self.start(HostLobby(**older))), [])
        self.choose(self.start(HostLobby()), 'gameplay.vehicle_empty_seconds', 60)  # another choice is news again
        self.assertEqual([entry[1] for entry in self.told(self.start(HostLobby(**older)))], ['60'])

    def test_a_lost_reply_is_tried_again_and_then_named(self):
        first = self.start(HostLobby())
        self.choose(first, 'fallDamage', True)
        for lose, restored in ((1, True), (9, False)):
            lobby = HostLobby()
            lobby.lose = lose
            with patch('desktop_launcher.CHOICES_RETRY_SECONDS', .05):
                app = self.start(lobby)
            self.assertIs(app.room['rules']['fallDamage'], restored)
            self.assertEqual([entry[3] for entry in self.told(app)], [] if restored else [NOT_CONFIRMED])

    def test_guard_a_refusal_before_a_lost_reply_is_still_named(self):
        first = self.start(HostLobby())
        self.choose(first, 'botCount', 4)
        self.choose(first, 'fallDamage', True)
        lobby, answer, lost = HostLobby(), HostLobby.action, []

        def action(operation, **data):
            alone = (data.get('preset') or data).get('rules', data)
            if operation == 'rules' and 'botCount' in str(data):
                raise CommunityError('Too many bots.')
            if operation == 'rules' and 'fallDamage' in alone and not lost:
                lost.append(1)
                raise CommunityConnectionError('No reply.')
            return answer(lobby, operation, **data)

        lobby.action = action
        with patch('desktop_launcher.CHOICES_RETRY_SECONDS', .05):
            app = self.start(lobby)
        self.assertEqual(lost, [1])
        self.assertIs(app.room['rules']['fallDamage'], True)
        self.assertEqual([entry[0] for entry in self.told(app)], ['Bots'])

    def test_a_value_the_host_changes_is_named(self):
        first = self.start(HostLobby())
        self.choose(first, 'teamBalanceLimit', 3)
        lobby = HostLobby()
        action = lobby.action

        def stubborn(operation, **data):
            room = action(operation, **data)
            return {**room, 'teamBalanceLimit': 2} if operation == 'rules' else room

        lobby.action = stubborn
        app = self.start(lobby)
        self.assertEqual(self.told(app), [('Max team size difference', '3', '2', KEPT_ANOTHER)])

    def test_someone_elses_lobby_keeps_its_settings(self):
        first = self.start(HostLobby())
        self.choose_all(first)
        lobby = HostLobby()
        app = self.new_mutator_starter(lobby)
        lobby.create('One')
        lobby.room['players'].append({'id': 'two', 'name': 'Two', 'team': None, 'leader': False})
        app.render(copy.deepcopy(lobby.room))  # this player now leads a lobby another player set up
        self.change_map(app, 'Katabatic')
        self.assertFalse(app.room['rules']['fallDamage'])
        self.assertTrue(app.room['stationVehicles'])
        self.assertFalse(any(call[0] == 'rules' for call in lobby.calls))
        # A choice that was in force there does come back.
        self.choose(app, 'stationVehicles', False)
        self.change_map(app, 'Drydock')
        self.assertFalse(app.room['stationVehicles'])

    def test_a_restarted_starter_keeps_restoring_its_own_lobby(self):
        first = self.start(HostLobby())
        self.choose(first, 'boundary', {'mode': 'block'})
        app = self.new_mutator_starter(first.lobby)
        app.render(copy.deepcopy(first.lobby.room))
        self.change_mode(app, 'tdm')
        self.change_mode(app, 'ctf')
        self.assertEqual(app.room['boundary'], {'mode': 'block'})

    def test_reset_forgets_every_choice_but_the_side(self):
        app = self.start(HostLobby())
        self.choose_all(app)
        app.reset_lobby_mutators()
        self.wait_for_mutator_response(app, lambda: app.room['rules']['fallDamage'] is False)
        again = self.start(HostLobby())
        self.assertEqual(json.loads(again.lobby_rules_path.read_bytes()), {'version': 1, 'blueSide': 'B'})
        self.assertFalse(again.room['rules']['fallDamage'])
        self.assertEqual(again.room['blueSide'], 'B')

    def test_guard_access_keeps_the_request_when_the_server_echoes_the_old_value(self):
        app = self.start(HostLobby())
        app.lobby.action = lambda *a, **kw: copy.deepcopy(app.lobby.room)
        app.call_action('spectators', allow=False)
        self.quiet(app)
        app.call_action('rules', locked=True)
        self.quiet(app)
        self.assertTrue(app.room['allowSpectators'])
        self.assertFalse(app.room['locked'])
        self.assertCountEqual(self.told(app), [('Allow spectators', 'Off', 'On', KEPT_ANOTHER),
                                              ('Lock lobby after start', 'On', 'Off', KEPT_ANOTHER)])
        again = self.start(HostLobby())
        self.assertFalse(again.room['allowSpectators'])
        self.assertTrue(again.room['locked'])

    def test_the_lock_chosen_with_a_new_lobby_is_kept(self):
        app = self.new_mutator_starter(HostLobby())
        app.lock_lobby.set(True)
        app.create()
        self.quiet(app)
        self.assertTrue(self.new_mutator_starter(HostLobby()).lock_lobby.get())

    def test_the_log_names_each_setting_and_never_the_servers_words(self):
        first = self.start(HostLobby())
        self.choose(first, 'fallDamage', True)
        self.choose(first, 'botCount', 4)
        with contextlib.redirect_stdout(io.StringIO()) as log:
            self.start(HostLobby(refuse=('botCount',)))
        lines = [line for line in log.getvalue().splitlines() if line.startswith('LOBBY_SETTING|')]
        self.assertCountEqual(lines, ['LOBBY_SETTING|sent|fallDamage|true', 'LOBBY_SETTING|sent|botCount|4',
                                      'LOBBY_SETTING|restored|fallDamage|true', 'LOBBY_SETTING|refused|botCount|4',
                                      'LOBBY_SETTING|now|botCount|0'])


if __name__ == '__main__':
    unittest.main()
