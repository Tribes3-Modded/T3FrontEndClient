"""Leave a retail match and join again in one game process: only the current match's callbacks run (#833)."""
from pathlib import Path
import re
import tempfile
import unittest

from lupa.lua54 import LuaRuntime


LUA = Path(__file__).parent / 'lua'
MENU = (LUA / 'phoenix_retail_menu.lua').read_text(encoding='utf-8')
CLIENT = (LUA / 'client.lua').read_text(encoding='utf-8')

# A match runtime written like client.lua: a begin-play hook added once per runtime, a frame chain that
# runs until the world it holds is gone, and a timer. Each records which match it belongs to.
MATCH = r'''
local id = MATCH_ID
local world = {id=id}
RegisterBeginPlayPostHook(function(actor) seen[#seen+1] = id .. ':' .. actor.id .. ':' .. world.id end)
local function frame()
    frames[id] = (frames[id] or 0) + 1
    ExecuteInGameThreadAfterFrames(1, frame)
end
ExecuteInGameThreadAfterFrames(1, frame)
ExecuteInGameThreadWithDelay(1000, function() ticks[id] = (ticks[id] or 0) + 1 end)
'''

FAKES = r'''
seen, frames, ticks = {}, {}, {}
nativeBeginPlay, queued, timers = {}, {}, {}
function RegisterHook() return 1, 2 end
function UnregisterHook() end
function RegisterKeyBind() end
function ExecuteInGameThread(fn) fn() end
function ExecuteInGameThreadWithDelay(_, fn) timers[#timers+1] = fn end
function ExecuteInGameThreadAfterFrames(_, fn) queued[#queued+1] = fn end
function RegisterBeginPlayPostHook(fn) nativeBeginPlay[#nativeBeginPlay+1] = fn end
function run_frames(n)
    for _ = 1, n do
        local now = queued; queued = {}
        for _, fn in ipairs(now) do fn() end
    end
end
function run_timers()
    local now = timers; timers = {}
    for _, fn in ipairs(now) do fn() end
end
function begin_play(actor) for _, fn in ipairs(nativeBeginPlay) do fn(actor) end end
'''


def bridge(exchange):
    keys = MENU[MENU.index('local keyHandlers = {}'):MENU.index('\n\n', MENU.index('local keyHandlers = {}'))]
    runtime = MENU[MENU.index('local function install_match_runtime'):MENU.index('local function check_retail_match')]
    return (f'local EXCHANGE = {exchange!r}\n'
            'local retailMatch, networkWorld, departure\n'
            'local function report(_) end\n'
            'local function write_match_state(_, _) end\n'
            + keys + '\n' + runtime + r'''
function join(id)
    retailMatch = {id=id, started=0}
    install_match_runtime(retailMatch)
    retailMatch.connected = true
end
function leave() finish_retail_match("RETURNED") end
''')


class RetailMatchCallbackTests(unittest.TestCase):
    def run_two_joins(self):
        with tempfile.TemporaryDirectory() as folder:
            exchange = Path(folder).as_posix()
            first, second = 'a' * 32, 'b' * 32
            for match in (first, second):
                (Path(folder) / f'match-{match}.lua').write_text(
                    MATCH.replace('MATCH_ID', repr(match)), encoding='utf-8')
            lua = LuaRuntime()
            lua.execute(FAKES)
            lua.execute(bridge(exchange))
            lua.execute(f'''
                join("{first}"); run_frames(3); begin_play({{id="one"}}); run_timers()
                leave(); run_frames(3); begin_play({{id="menu"}}); run_timers()
                join("{second}"); run_frames(3); begin_play({{id="two"}}); run_timers()
            ''')
            g = lua.globals()
            seen = [g.seen[i] for i in range(1, len(g.seen) + 1)]
            return first, second, seen, dict(g.frames), dict(g.ticks), len(g.nativeBeginPlay)

    def test_second_join_runs_only_the_current_match_callbacks(self):
        first, second, seen, frames, ticks, native = self.run_two_joins()
        # The finished match's begin-play handler never sees the menu's or the next match's actors.
        self.assertEqual(seen, [f'{first}:one:{first}', f'{second}:two:{second}'])
        # Its frame chain stops when the match ends instead of running on into the next match.
        self.assertEqual(frames[first], 3)
        self.assertEqual(frames[second], 3)
        self.assertEqual(ticks, {first: 1, second: 1})
        # The begin-play hook can't be removed: the game process gets exactly one.
        self.assertEqual(native, 1)

    def test_client_runtime_reaches_the_gated_names(self):
        # client.lua runs in the match env; a _G. prefix or rawget would bypass the gate.
        self.assertIn('RegisterBeginPlayPostHook(function(context)', CLIENT)
        self.assertIn('ExecuteInGameThreadAfterFrames', CLIENT)
        self.assertIsNone(re.search(r'_G\s*[.\[]|rawget\s*\(\s*_G|_ENV', CLIENT))
        self.assertIn('FIX(retail-match-frame-callbacks)', MENU)


if __name__ == '__main__':
    unittest.main()
