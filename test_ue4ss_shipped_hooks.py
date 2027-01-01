"""Shipped code registers only hooks the shipped UE4SS runtime calls (#833, #1007).

The game client's UE4SS settings switch most engine hooks off. Registering a hook that is off raises no error, and
the fakes in the unit tests call it anyway, so a fix built on one passes every test and does nothing in the game:
the map-load stop of #833 did exactly that. regression_guards/ue4ss_shipped_hooks.json records the shipped switches.
"""
from pathlib import Path
import json
import re
import unittest

ROOT = Path(__file__).parent
SHIPPED = json.loads((ROOT / 'regression_guards/ue4ss_shipped_hooks.json').read_text(encoding='utf-8'))

# The UE4SS Lua call and the [Hooks] switch it needs.
HOOK_SWITCH = {
    'LoadMap': 'HookLoadMap',
    'BeginPlay': 'HookBeginPlay',
    'EndPlay': 'HookEndPlay',
    'InitGameState': 'HookInitGameState',
    'CallFunctionByNameWithArguments': 'HookCallFunctionByNameWithArguments',
    'ULocalPlayerExec': 'HookLocalPlayerExec',
    'LocalPlayerExec': 'HookLocalPlayerExec',
    'AActorTick': 'HookAActorTick',
    'ActorTick': 'HookAActorTick',
    'EngineTick': 'HookEngineTick',
    'GameViewportClientTick': 'HookGameViewportClientTick',
    'ProcessEvent': 'HookUObjectProcessEvent',
    'ProcessConsoleExec': 'HookProcessConsoleExec',
}
REGISTER = re.compile(r'\bRegister(' + '|'.join(sorted(HOOK_SWITCH, key=len, reverse=True)) + r')(?:Pre|Post)Hook\b')

# A hook registration and its path argument: called directly, or through pcall (T3FrontEndClient#1072: a /Game/ path in
# pcall(RegisterHook,path,...) passed this check unseen).
HOOK_CALL = re.compile(r'\b(?:(?:RegisterHook|register)\s*\(|pcall\s*\(\s*(?:RegisterHook|register)\s*,)\s*'
                       r'([A-Za-z_]\w*|\'[^\']*\'|"[^"]*")')

# Known registrations of a hook that is off, each with what tracks it. A new one fails; so does one that is gone,
# so this list stays true.
KNOWN_OFF = {
    ('lua/phoenix_retail_menu.lua', 'RegisterLoadMapPreHook'):
        '#833: an extra, earlier stop for a runtime with HookLoadMap on; the gate\'s world check does the stop',
}


def shipped_lua():
    """Every Lua file that runs in the game client: the match runtime, the retail home and the runtime fixes."""
    return [path for folder in ('lua', 'runtime-fixes', 'tools/bot_training')
            for path in sorted((ROOT / folder).glob('*.lua'))]


def code(path):
    return '\n'.join(line.split('--', 1)[0] for line in path.read_text(encoding='utf-8').splitlines())


class ShippedHookTests(unittest.TestCase):
    def test_shipped_code_registers_no_hook_the_shipped_runtime_switches_off(self):
        found = set()
        for path in shipped_lua():
            name = path.relative_to(ROOT).as_posix()
            for match in REGISTER.finditer(code(path)):
                if SHIPPED['hooks'][HOOK_SWITCH[match[1]]] != 1:
                    found.add((name, match[0]))
        self.assertEqual(found - set(KNOWN_OFF), set(), 'registers a hook the shipped runtime never calls')
        self.assertEqual(set(KNOWN_OFF) - found, set(), 'no longer registered: remove it from KNOWN_OFF')

    def test_hooked_functions_are_native(self):
        # A Blueprint function (/Game/...) is hooked through the script-function hooks, which are off. A path given
        # as a literal or a local string in the same file is checked; a path passed in from elsewhere is not.
        self.assertEqual((SHIPPED['hooks']['HookProcessInternal'], SHIPPED['hooks']['HookProcessLocalScriptFunction']),
                         (0, 0))
        for path in shipped_lua():
            text = code(path)
            for match in HOOK_CALL.finditer(text):
                argument = match[1]
                if argument[0] in '\'"':
                    target = argument[1:-1]
                else:
                    assigned = re.findall(r'\b' + re.escape(argument) + r'\s*=\s*([\'"])(.*?)\1', text[:match.start()])
                    if not assigned:
                        continue
                    target = assigned[-1][1]
                self.assertFalse(target.startswith('/Game/'), f'{path.name}: {target}')

    def test_the_hook_pattern_sees_every_form_of_registration(self):
        forms = ("RegisterHook('/Game/A.B_C:F',pre,post)", 'register("/Game/A.B_C:F",pre,post)',
                 "pcall(RegisterHook,'/Game/A.B_C:F',pre,post)", 'pcall( register , path ,pre,post)')
        self.assertEqual([m[1] for f in forms for m in HOOK_CALL.finditer(f)],
                         ["'/Game/A.B_C:F'", '"/Game/A.B_C:F"', "'/Game/A.B_C:F'", 'path'])

    def test_game_thread_callbacks_run_from_a_hook_that_is_on(self):
        # ExecuteInGameThread, its delayed and per-frame forms and every match timer run from this hook.
        method = SHIPPED['general']['DefaultExecuteInGameThreadMethod']
        self.assertEqual(SHIPPED['hooks'][{'EngineTick': 'HookEngineTick', 'ProcessEvent': 'HookUObjectProcessEvent'}[method]], 1)

    def test_the_recorded_switches_match_the_settings_file_when_it_is_here(self):
        # A local kit or release folder may carry the real file; when one is given, it must match this record.
        import os
        given = os.environ.get('UE4SS_SETTINGS')
        if not given:
            self.skipTest('set UE4SS_SETTINGS to a UE4SS-settings.ini to compare')
        values = {}
        for line in Path(given).read_text(encoding='utf-8', errors='replace').splitlines():
            key, sep, value = line.split(';', 1)[0].partition('=')
            if sep:
                values[key.strip()] = value.strip()
        for key, value in SHIPPED['hooks'].items():
            self.assertEqual(values.get(key), str(value), key)
        for key, value in SHIPPED['general'].items():
            self.assertEqual(values.get(key), value, key)


if __name__ == '__main__':
    unittest.main()
