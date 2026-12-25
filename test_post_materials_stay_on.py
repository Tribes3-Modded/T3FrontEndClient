"""Fog and liquid screens stay on (T3BackEndServer#1220).

These tests run the real lua/client.lua code: the keep_post_materials block and the head of client_tick, up to the
first call after it. The engine is replaced by fakes that answer the way UE4SS calls do: GetConsoleVariableIntValue
gives a Lua integer (0 for an unknown name), ExecuteConsoleCommand gives nothing back, and a failed UFunction call
raises a Lua error. As in the engine, a value written through the console holds console priority: a later set from a
lower-priority source (ini, scalability) is refused.
"""
from pathlib import Path
import unittest

from lupa.lua54 import LuaError, LuaRuntime

SOURCE = (Path(__file__).resolve().parent / 'lua/client.lua').read_text(encoding='utf-8')
NAME = 'r.PostProcessing.DisableMaterials'

FAKES = r'''
local reports={}
local function report(text) reports[#reports+1]=tostring(text) end
local function valid(o) return o~=nil and o:IsValid() end
local function object(address)
 return {IsValid=function() return true end,GetAddress=function() return address end}
end
local cvars={}
local console={}
local fail={read=0,write=0}
local refuse=false
local writes=0
local world=object(1)
local gs=object(100)
function gs:GetWorld() return world end
function gs:HasAuthority() return false end
function gs:GetFullName() return 'TopGameState /Game/Maps/Test.Test:PersistentLevel.GS' end
local sys={}
function sys:GetConsoleVariableIntValue(name)
 assert(type(name)=='string')
 if fail.read>0 then fail.read=fail.read-1;error('UFunction GetConsoleVariableIntValue failed') end
 local value=cvars[name]
 if value==nil then return 0 end
 return math.tointeger(value)
end
function sys:ExecuteConsoleCommand(context,command,player)
 assert(valid(context) and player==nil,'world context object and no player expected')
 if fail.write>0 then fail.write=fail.write-1;error('UFunction ExecuteConsoleCommand failed') end
 local key,value=command:match('^(%S+) (%-?%d+)$')
 assert(key,'console command shape')
 writes=writes+1
 if not refuse then cvars[key]=math.tointeger(tonumber(value));console[key]=true end
end
local function state() return gs end
local function same_object(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
local externalTravel,joined,lastJoin=true,true,0
local reached=0
local function configure_geometry() reached=reached+1 end
'''

DRIVER = r'''
return {
 tick=function() client_tick(sys) end,
 set=function(name,value) cvars[name]=value end,
 low=function(name,value) if not console[name] then cvars[name]=value end end,
 get=function(name) return cvars[name] end,
 move=function(address) world=object(address) end,
 fail=function(reads,writes_) fail.read=reads;fail.write=writes_ or 0 end,
 refuse=function(on) refuse=on end,
 writes=function() return writes end,
 reached=function() return reached end,
 reports=function()
  local out={}
  for i,text in ipairs(reports) do out[i]=text end
  return out
 end,
}
'''


def chunk(source):
    """The keep_post_materials block and the head of client_tick, cut where the tick reaches configure_geometry."""
    helper = source[source.index('-- FIX(post-materials-stay-on)'):source.index('local configure_community_lighting=')]
    tick = source.index('local function client_tick(sys)')
    cut = source.index('    configure_geometry(gs)\n', tick)
    return helper + source[tick:cut] + '    configure_geometry(gs)\nend\n'


def runtime(source=SOURCE):
    lua = LuaRuntime()
    return lua.execute(FAKES + chunk(source) + DRIVER)


def lines(api):
    return list(api.reports().values())


# Each guard takes the source so the undo proofs below can run it against a copy without the fix.
def guard_set_back_on_tick(test, source=SOURCE):
    api = runtime(source)
    api.set(NAME, 1)  # already 1 when the match starts
    api.tick()
    test.assertEqual(api.get(NAME), 0)
    test.assertEqual(lines(api), ['POST_MATERIALS_RESET|was=1|now=0'])
    api.tick()
    test.assertEqual(api.writes(), 1)  # nothing is written while the value is already 0
    api.set(NAME, 1)  # changed during the match
    api.tick()
    test.assertEqual(api.get(NAME), 0)
    test.assertEqual(api.writes(), 2)
    test.assertEqual(api.reached(), 3)


def guard_failed_call_never_stops_client(test, source=SOURCE):
    api = runtime(source)
    api.set(NAME, 1)
    api.fail(3)
    for _ in range(3):
        api.tick()  # raises if a failed call escapes into client_tick
    test.assertEqual(api.reached(), 3)
    test.assertEqual(api.get(NAME), 1)
    api.tick()  # the next second tries again
    test.assertEqual(api.get(NAME), 0)
    api.set(NAME, 1)
    api.fail(0, 1)
    api.tick()
    api.tick()
    test.assertEqual(api.get(NAME), 0)
    test.assertEqual(api.reached(), 6)
    found = lines(api)
    test.assertEqual([line.split('|')[0] for line in found],
                     ['POST_MATERIALS_ERROR', 'POST_MATERIALS_RESET', 'POST_MATERIALS_ERROR', 'POST_MATERIALS_RESET'])


def guard_new_world_takes_console_priority(test, source=SOURCE):
    api = runtime(source)
    api.tick()  # already 0: written anyway
    test.assertEqual(api.writes(), 1)
    api.low(NAME, 1)  # a lower-priority source between two ticks
    test.assertEqual(api.get(NAME), 0)
    api.move(2)
    api.tick()
    test.assertEqual(api.writes(), 2)
    test.assertEqual(lines(api), ['POST_MATERIALS_ON|now=0', 'POST_MATERIALS_ON|now=0'])


class FogAndLiquidScreensStayOnTest(unittest.TestCase):
    def test_the_tick_sets_a_changed_value_back_to_zero(self):
        guard_set_back_on_tick(self)

    def test_a_failed_call_never_stops_the_client(self):
        guard_failed_call_never_stops_client(self)

    def test_the_check_runs_first_for_players_and_spectators(self):
        tick = SOURCE[SOURCE.index('local function client_tick(sys)'):]
        head = tick[:tick.index('    configure_geometry(gs)\n')]
        after_state = head[head.index('    local gs=state();if not gs or gs:HasAuthority() then return suspend_match_services() end\n'):]
        self.assertEqual(after_state.splitlines()[1].split('--')[0].strip(), 'keep_post_materials(sys,gs)')
        self.assertLess(tick.index('keep_post_materials(sys,gs)'), tick.index('if SPECTATOR_ROLE=="spectator" then'))

    def test_each_new_world_is_written_at_console_priority(self):
        guard_new_world_takes_console_priority(self)

    def test_a_world_is_written_once_and_then_only_read(self):
        api = runtime()
        for _ in range(5):
            api.tick()
        self.assertEqual(api.writes(), 1)
        self.assertEqual(lines(api), ['POST_MATERIALS_ON|now=0'])

    def test_an_unknown_value_is_written_as_zero_too(self):
        api = runtime()
        api.set(NAME, -3)
        api.tick()
        self.assertEqual(api.get(NAME), 0)

    def test_a_refused_write_is_logged_and_tried_every_second(self):
        api = runtime()
        api.set(NAME, 1)
        api.refuse(True)
        for _ in range(5):
            api.tick()
        self.assertEqual(api.writes(), 5)
        self.assertEqual(lines(api)[0], 'POST_MATERIALS_RESET|was=1|now=1')

    def test_the_log_is_bounded_but_the_value_is_always_set_back(self):
        api = runtime()
        for _ in range(100):
            api.set(NAME, 1)
            api.tick()
        self.assertEqual(api.writes(), 100)
        self.assertEqual(api.get(NAME), 0)
        self.assertEqual(len(lines(api)), 20)

    def test_the_guards_fail_without_the_fix(self):
        call = '    keep_post_materials(sys,gs) -- fog and liquid screens stay on (#1220); first, for players and spectators\n'
        write = "                sys:ExecuteConsoleCommand(gs,NAME..' 0',nil)\n"
        undone = {
            'the tick no longer calls it': SOURCE.replace(call, ''),
            'nothing is written back': SOURCE.replace(write, ''),
            'only a new world is checked': SOURCE.replace('            if value~=0 or fresh then\n',
                                                          '            if fresh then\n'),
            'no write on a new world': SOURCE.replace('            if value~=0 or fresh then\n',
                                                      '            if value~=0 then\n'),
            'a failed call escapes': SOURCE.replace('local ok,why=pcall(function()\n            local value=',
                                                    'local ok,why=true,(function()\n            local value=').replace(
                '        end)\n        if ok then failing=false', '        end)()\n        if ok then failing=false'),
        }
        for what, source in undone.items():
            with self.subTest(what):
                self.assertNotEqual(source, SOURCE)
        for what in ('the tick no longer calls it', 'nothing is written back', 'only a new world is checked'):
            with self.subTest(what), self.assertRaises(AssertionError):
                guard_set_back_on_tick(self, undone[what])
        for what in ('the tick no longer calls it', 'no write on a new world'):
            with self.subTest(what), self.assertRaises(AssertionError):
                guard_new_world_takes_console_priority(self, undone[what])
        for what in ('the tick no longer calls it', 'a failed call escapes'):
            with self.subTest(what), self.assertRaises((AssertionError, LuaError)):
                guard_failed_call_never_stops_client(self, undone[what])


if __name__ == '__main__':
    unittest.main()
