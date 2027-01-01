"""Match Lua runs only on the game thread (T3FrontEndClient#1130).

UE4SS runs key binds on its own update thread and LoopAsync, ExecuteAsync and ExecuteWithDelay on its async thread,
on the Lua state its game-thread hooks and timers use; those take no lock while they run. A key press that lands while
a game-thread call runs can change that call's Lua stack and close the game. So no shipped Lua calls them, match code
is refused them, and keys are read on the game thread through the menu's WatchKey.
"""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from lupa.lua54 import LuaRuntime

from test_retail_match_callbacks import FAKES, bridge

ROOT = Path(__file__).parent
OFF_THREAD = ('RegisterKeyBind', 'RegisterKeyBindAsync', 'LoopAsync', 'ExecuteAsync', 'ExecuteWithDelay')


def shipped_lua():
    """Every Lua file in the repository (the menu ships as the CommunityLauncher mod's main.lua)."""
    listed = subprocess.run(['git', 'ls-files', '*.lua'], cwd=ROOT, capture_output=True, text=True, check=True)
    return [ROOT / name for name in listed.stdout.split()]


def code_only(text):
    """Lua source without comments and string literals, so a name in a message or a comment is not a call."""
    text = re.sub(r'--\[(=*)\[.*?\]\1\]', ' ', text, flags=re.S)
    text = re.sub(r'\[(=*)\[.*?\]\1\]', '""', text, flags=re.S)
    out = []
    for line in text.splitlines():
        line = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', line)
        out.append(line.split('--', 1)[0])
    return '\n'.join(out)


class GameThreadOnlyCallbackTests(unittest.TestCase):
    FIRST, SECOND = 'a' * 32, 'b' * 32

    def test_guard_no_shipped_lua_calls_a_callback_that_runs_off_the_game_thread(self):
        files = shipped_lua()
        self.assertIn(ROOT / 'lua/phoenix_retail_menu.lua', files)
        self.assertIn(ROOT / 'runtime-fixes/spectator_client.lua', files)
        call = re.compile(r'\b(' + '|'.join(OFF_THREAD) + r')\s*[(,]')
        for path in files:
            found = call.findall(code_only(path.read_text(encoding='utf-8')))
            self.assertEqual(found, [], path.relative_to(ROOT).as_posix())

    def lua(self, script):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for match in (self.FIRST, self.SECOND):
            (Path(folder.name) / f'match-{match}.lua').write_text(
                f'local MATCH_ID = {match!r}\n' + script, encoding='utf-8')
        lua = LuaRuntime()
        lua.execute(FAKES)
        lua.execute('function valid(obj) return obj ~= nil end\nrefused, pressed = {}, {}\n'
                    'loops = {}\nfunction LoopAsync(_, fn) loops[#loops+1] = fn end\n'
                    'ExecuteAsync = function(fn) loops[#loops+1] = fn end\nExecuteWithDelay = LoopAsync\n')
        lua.execute(bridge(Path(folder.name).as_posix()))
        return lua

    def test_guard_match_code_is_refused_every_off_thread_callback(self):
        lua = self.lua(r'''
            for _, name in ipairs({"RegisterKeyBind", "RegisterKeyBindAsync", "LoopAsync", "ExecuteAsync",
                                   "ExecuteWithDelay"}) do
                local ok, why = pcall(_ENV[name], 27, function() end)
                refused[name] = not ok and tostring(why)
            end
        ''')
        lua.execute(f'join("{self.FIRST}")')
        g = lua.globals()
        for name in OFF_THREAD:
            self.assertIn('runs off the game thread', g.refused[name] or '', name)
        # Nothing reached UE4SS.
        self.assertEqual(len(g.nativeKeys), 0)
        self.assertEqual(len(g.loops), 0)

    WATCH = r'''
        WatchKey(PC, Key.ESCAPE, function() pressed[#pressed+1] = MATCH_ID .. ":esc" end,
            function() return not escapeOff end)
        WatchKey(PC, Key.F7, function() pressed[#pressed+1] = MATCH_ID .. ":f7"; return false end)
    '''

    def test_guard_a_watched_key_calls_back_from_one_game_thread_frame_chain(self):
        lua = self.lua(self.WATCH)
        g = lua.globals()
        # A key already down when its watch starts is no press.
        lua.execute(f'PC.down.Escape = true; join("{self.FIRST}"); run_frames(1)')
        self.assertEqual(len(g.pressed), 0)
        # One frame chain for both keys, and only one callback per press.
        self.assertEqual(len(g.queued), 1)
        lua.execute('PC.down.Escape = false; run_frames(1); press("Escape"); run_frames(1); press("Escape")')
        self.assertEqual(list(g.pressed.values()), [f'{self.FIRST}:esc'] * 2)
        # A callback that returns false ends its watch.
        lua.execute('press("F7"); press("F7")')
        self.assertEqual(list(g.pressed.values())[-1], f'{self.FIRST}:f7')
        self.assertEqual(len(g.pressed), 3)
        # A watch whose active() turns false ends; with none left the chain stops: normal play reads no keys.
        lua.execute('escapeOff = true; run_frames(1)')
        self.assertEqual(len(g.queued), 0)
        lua.execute('escapeOff = false; press("Escape")')
        self.assertEqual(len(g.pressed), 3)

    def test_guard_the_key_watch_stops_with_the_match(self):
        lua = self.lua(self.WATCH)
        g = lua.globals()
        lua.execute(f'join("{self.FIRST}"); run_frames(1); leave(); press("Escape"); run_frames(1)')
        self.assertEqual(len(g.pressed), 0)
        self.assertEqual(len(g.queued), 0)
        lua.execute(f'join("{self.SECOND}"); run_frames(1); press("Escape")')
        self.assertEqual(list(g.pressed.values()), [f'{self.SECOND}:esc'])

    def test_guard_a_key_callback_that_watches_another_key_keeps_one_chain(self):
        lua = self.lua(r'''
            WatchKey(PC, Key.ESCAPE, function()
                pressed[#pressed+1] = "esc"
                WatchKey(PC, Key.F8, function() pressed[#pressed+1] = "f8" end)
                return false
            end)
        ''')
        g = lua.globals()
        lua.execute(f'join("{self.FIRST}"); run_frames(1); press("Escape")')
        self.assertEqual(len(g.queued), 1)
        lua.execute('run_frames(1); press("F8")')
        self.assertEqual(list(g.pressed.values()), ['esc', 'f8'])
        self.assertEqual(len(g.queued), 1)

    def test_the_guards_fail_without_the_fix(self):
        # Without the refusal, match code reaches UE4SS's key bind and async loop.
        refusal = ('        env[name] = function() error(name .. " is not available to match code: it runs off the game '
                   'thread", 2) end\n')
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / f'match-{self.FIRST}.lua').write_text(
            'RegisterKeyBind(27, function() end)\nLoopAsync(10, function() end)\n', encoding='utf-8')
        lua = LuaRuntime()
        lua.execute(FAKES)
        lua.execute('function valid(obj) return obj ~= nil end\nloops = {}\n'
                    'function LoopAsync(_, fn) loops[#loops+1] = fn end\n')
        source = bridge(Path(folder.name).as_posix())
        self.assertEqual(source.count(refusal), 1)
        lua.execute(source.replace(refusal, ''))
        lua.execute(f'join("{self.FIRST}")')
        self.assertEqual((len(lua.globals().nativeKeys), len(lua.globals().loops)), (1, 1))
        # A key bind put back in a shipped file is found.
        spectator = (ROOT / 'runtime-fixes/spectator_client.lua').read_text(encoding='utf-8')
        call = re.compile(r'\b(' + '|'.join(OFF_THREAD) + r')\s*[(,]')
        self.assertEqual(call.findall(code_only(spectator)), [])
        self.assertEqual(call.findall(code_only(spectator.replace('WatchKey(pc,Key.F7', 'RegisterKeyBind(Key.F7'))),
                         ['RegisterKeyBind'])

    def test_no_key_watch_runs_without_a_watched_key(self):
        lua = self.lua('')
        lua.execute(f'join("{self.FIRST}"); run_frames(3)')
        self.assertEqual(len(lua.globals().queued), 0)


if __name__ == '__main__':
    unittest.main()
