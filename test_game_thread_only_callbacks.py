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


class MatchCallbackDiagnosticsTests(unittest.TestCase):
    """#1159. Let the menu clock and the queued game frames advance independently."""

    def runtime(self, source=None):
        lua = LuaRuntime()
        lua.execute(FAKES)
        lua.execute(r'''
            clock, writes, fault = 0, {}, {}
            os.clock = function() return clock end
            function valid(obj) return obj ~= nil end
            function read(name) if cancel and name == "match-cancel.txt" then return "a\n" end end
            function open_menu() end
            function NotifyOnNewObject(_, fn) notify = fn; return "registered" end
            function io.open(path)
                assert(path:match("last%-callback.txt$"))
                return {setvbuf=function() end, seek=function() return 0 end, write=function(_, record)
                    assert(#record == 128)
                    writes[#writes+1] = record:gsub("%s+$", "")
                    return true
                end}
            end
            function loadfile(path, mode, env)
                return load([[
assert(NotifyOnNewObject("/Script/Engine.Actor", function(value)
    if value == fault then error(fault) end
    if value == "timer" then return timers[1](1) end
    return value, nil, "done"
end) == "registered")
ExecuteInGameThreadWithDelay(1, function(value) return notify(value) end)
results.watch = function()
    WatchKey(PC, Key.ESCAPE, function() seen[#seen+1] = "esc" end, function() return not inactive end)
    WatchKey(PC, Key.F7, function() seen[#seen+1] = "f7" end)
end
]], "@" .. path, mode, env)
            end
            function advance(n, deliver)
                for i=1,n do
                    clock = clock + .08
                    if deliver then run_frames(1) end
                    poll(false, PC, "k")
                end
            end
        ''')
        lua.execute((source or bridge("mock")) + '\nfunction current() return retailMatch end\njoin("a")')
        return lua

    @staticmethod
    def notices(lua):
        return [line for line in lua.globals().reports.values() if line.startswith('RETAIL_MATCH_KEY_CHAIN_ERROR|')]

    def test_guard_nested_object_notification_keeps_the_running_timer(self):
        lua = self.runtime()
        lua.execute('for n=1,100 do local a,b,c=timers[1](n); assert(a==n and b==nil and c=="done") end')
        self.assertEqual(list(lua.globals().writes.values()), ['match client.lua:6 timer'])
        lua.execute('local ok,why=pcall(timers[1],fault); assert(not ok and why==fault)')
        self.assertEqual(lua.execute('return notify(12)'), (12, None, 'done'))
        self.assertEqual(list(lua.globals().writes.values()),
                         ['match client.lua:6 timer', 'match client.lua:1 new_object'])
        # An object notice never takes ownership of the game thread's record.
        self.assertEqual(lua.execute('return notify("timer")'), (1, None, 'done'))
        self.assertEqual(lua.globals().writes[3], 'match client.lua:6 timer')
        self.assertTrue(lua.execute('leave(); return notify(13)'))
        self.assertEqual(lua.globals().writes[4], 'home')

    def test_guard_outside_watch_errors_report_once_and_keep_the_original_error(self):
        for phase, setup in (
            ('start', 'FName = function() error(fault) end'),
            ('start', 'ExecuteInGameThreadAfterFrames = function() error(fault) end'),
            ('frame', 'results.watch(); ExecuteInGameThreadAfterFrames = function() error(fault) end'),
            ('frame', 'results.watch(); current().worldAddress=1; FindFirstOf=function() error(fault) end'),
            ('frame', 'results.watch(); current().watches[1].active = function() '
                      'error(setmetatable({}, {__tostring=function() error(fault) end})) end'),
        ):
            with self.subTest(setup=setup):
                lua = self.runtime()
                lua.execute(setup)
                attempt = 'results.watch' if phase == 'start' else 'run_frames,1'
                self.assertTrue(lua.execute(f'local ok,why=pcall({attempt}); return not ok and why==fault'))
                lua.execute('advance(80)')
                self.assertEqual(self.notices(lua), ['RETAIL_MATCH_KEY_CHAIN_ERROR|reason=' + phase])
                self.assertEqual(len(lua.globals().queued), 0)

    def test_guard_no_frame_reports_once_without_adding_a_second_chain(self):
        for delivered in (0, 1):
            with self.subTest(delivered=delivered):
                lua = self.runtime()
                lua.execute(f'results.watch(); advance({delivered},true); advance(24)')
                self.assertFalse(self.notices(lua))
                lua.execute('advance(80)')
                self.assertEqual(self.notices(lua), ['RETAIL_MATCH_KEY_CHAIN_ERROR|reason=no_frame'])
                self.assertEqual(len(lua.globals().queued), 1)
                self.assertEqual(len(lua.globals().writes), 0)
                lua.execute('advance(40,true); press("Escape"); advance(1,true); press("F7")')
                self.assertEqual(list(lua.globals().seen.values()), ['esc', 'f7'])
                self.assertEqual(len(lua.globals().queued), 1)
                self.assertEqual(len(self.notices(lua)), 1)
                lua.execute('advance(40)')
                self.assertEqual(len(self.notices(lua)), 2)

    def test_guard_world_read_cannot_stop_the_next_match(self):
        lua = self.runtime()
        state = lua.execute("""
            results.watch()
            local old = current()
            old.worldAddress = 1
            function FindFirstOf() leave(); join("b"); results.watch() end
            run_frames(2)
            return current().id, current().worldGone, current().watching, old.watching, #old.watches, #queued
        """)
        self.assertEqual(state, ('b', None, True, False, 0, 1))
        self.assertEqual(self.notices(lua), [])

    def test_guard_leave_during_a_key_poll_drops_only_the_outgoing_chain(self):
        for phase, reads, callbacks in (('active', 0, 0), ('read', 1, 0), ('press', 1, 1)):
            for end in ('leave()', 'current().returning=true', 'stop("world_left")',
                        'leave(); join("b"); results.watch()'):
                with self.subTest(phase=phase, end=end):
                    lua = self.runtime()
                    actual = lua.execute("""
                        local phase = ...
                        results.watch()
                        local old = current()
                        local first = old.watches[1]
                        local reads, calls = 0, 0
                        local function finish() END_MATCH end
                        first.down = false
                        first.active = function() if phase == "active" then finish() end; return true end
                        function PC:IsInputKeyDown()
                            reads = reads + 1
                            if reads == 1 and phase == "read" then finish() end
                            return true
                        end
                        first.callback = function()
                            calls = calls + 1
                            if phase == "press" then finish() end
                        end
                        run_frames(1)
                        return reads, calls, old.watching, #old.watches, #queued
                    """.replace('END_MATCH', end), phase)
                    rejoined = 'join(' in end
                    self.assertEqual(actual, (reads, callbacks, False, 0, int(rejoined)))
                    if rejoined:
                        self.assertTrue(lua.execute('run_frames(1); return current().watching and #queued == 1'))
                    self.assertEqual(self.notices(lua), [])

    def test_guard_watch_checks_skip_hitches_quiet_stops_and_transitions(self):
        for finish in ('cancel=true', 'current().returning=true', 'stop("travel")', 'leave(); join("b")',
                       'current().watches[2].active=function() return false end; inactive=true; run_frames(1)',
                       'current().watches[1].active=function() error("one key") end; advance(40,true); leave()'):
            with self.subTest(finish=finish):
                lua = self.runtime()
                lua.execute('results.watch(); advance(24); clock=clock+15; advance(2); advance(1,true); advance(24)')
                lua.execute(finish + '; advance(60)')
                self.assertFalse(self.notices(lua))

    def test_guard_key_progress_is_only_observed_during_connected_menu_polls(self):
        lua = self.runtime()
        lua.execute('results.watch(); current().connected=false; current().homeKey="k"; advance(60)')
        lua.execute('current().connected=true; advance(24); clock=0; advance(24); advance(60,true)')
        self.assertFalse(self.notices(lua))
        self.assertEqual(len(lua.globals().writes), 0)
        self.assertEqual(len(lua.globals().queued), 1)

    def test_proof_the_new_object_and_key_chain_guards_are_independent(self):
        source = bridge('mock')
        nested = 'if partDepth == 0 then write_trail(record) end'
        self.assertEqual(source.count(nested), 1)
        lua = self.runtime(source.replace(nested, 'write_trail(record)'))
        lua.execute('timers[1](1)')
        self.assertEqual(lua.globals().writes[2], 'match client.lua:1 new_object')
        for line, action in (
            ('watch_problem(match, phase)', 'FName=function() error(fault) end; assert(not pcall(results.watch))'),
            ('pcall(check_watch_progress, retailMatch)', 'results.watch(); advance(60)'),
        ):
            with self.subTest(line=line):
                self.assertEqual(source.count(line), 1)
                lua = self.runtime(source.replace(line, ''))
                lua.execute(action)
                self.assertFalse(self.notices(lua))


if __name__ == '__main__':
    unittest.main()
