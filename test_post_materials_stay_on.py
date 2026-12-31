"""Fog, sky and liquid screens stay on (T3BackEndServer#1220).

These tests run the real lua/client.lua code: the keep_view_settings block and the head of client_tick, up to the
first call after it. The engine is replaced by fakes that answer the way UE4SS calls do: GetConsoleVariableIntValue
gives a Lua integer (0 for an unknown name), ExecuteConsoleCommand gives nothing back, and a failed UFunction call
raises a Lua error. As in the engine, a value written through the console holds console priority: a later set from a
lower-priority source (ini, scalability) is refused. Every setting starts at its UE 5.3 default.
"""
from pathlib import Path
import unittest

from lupa.lua54 import LuaError, LuaRuntime

SOURCE = (Path(__file__).resolve().parent / 'lua/client.lua').read_text(encoding='utf-8')
NAME = 'r.PostProcessing.DisableMaterials'
FOG = 'r.Fog'
SKY = 'r.SkyAtmosphere'
DEFAULTS = {NAME: 0, FOG: 1, SKY: 1}

FAKES = r'''
local reports={}
local function report(text) reports[#reports+1]=tostring(text) end
local function valid(o) return o~=nil and o:IsValid() end
local function object(address)
 return {IsValid=function() return true end,GetAddress=function() return address end}
end
local cvars={['r.PostProcessing.DisableMaterials']=0,['r.Fog']=1,['r.SkyAtmosphere']=1}
local console={}
local failReads,failWrites={},{}
local refuse=false
local writes={}
local world=object(1)
local gs=object(100)
function gs:GetWorld() return world end
function gs:HasAuthority() return false end
function gs:GetFullName() return 'TopGameState /Game/Maps/Test.Test:PersistentLevel.GS' end
local sys={}
function sys:GetConsoleVariableIntValue(name)
 assert(type(name)=='string')
 if (failReads[name] or 0)>0 then failReads[name]=failReads[name]-1;error('UFunction GetConsoleVariableIntValue failed') end
 local value=cvars[name]
 if value==nil then return 0 end
 return math.tointeger(value)
end
function sys:ExecuteConsoleCommand(context,command,player)
 assert(valid(context) and player==nil,'world context object and no player expected')
 local key,value=command:match('^(%S+) (%-?%d+)$')
 assert(key,'console command shape')
 if (failWrites[key] or 0)>0 then failWrites[key]=failWrites[key]-1;error('UFunction ExecuteConsoleCommand failed') end
 writes[key]=(writes[key] or 0)+1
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
 fail=function(name,reads,writes_) failReads[name]=reads;failWrites[name]=writes_ or 0 end,
 refuse=function(on) refuse=on end,
 writes=function(name) return writes[name] or 0 end,
 reached=function() return reached end,
 reports=function()
  local out={}
  for i,text in ipairs(reports) do out[i]=text end
  return out
 end,
}
'''


def chunk(source):
    """The keeper block and the head of client_tick, cut where the tick reaches configure_geometry."""
    helper = source[source.index('-- FIX(post-materials-stay-on)'):source.index('local configure_community_lighting=')]
    tick = source.index('local function client_tick(sys)')
    cut = source.index('    configure_geometry(gs)\n', tick)
    return helper + source[tick:cut] + '    configure_geometry(gs)\nend\n'


def runtime(source=SOURCE):
    lua = LuaRuntime()
    return lua.execute(FAKES + chunk(source) + DRIVER)


def lines(api, tag=None):
    found = list(api.reports().values())
    return [line for line in found if tag is None or line.split('|')[0].rsplit('_', 1)[0] == tag]


# Each guard takes the source so the undo proofs below can run it against a copy without the fix.
def guard_set_back_on_tick(test, source=SOURCE):
    api = runtime(source)
    api.set(NAME, 1)  # already 1 when the match starts
    api.tick()
    test.assertEqual(api.get(NAME), 0)
    test.assertEqual(lines(api, 'POST_MATERIALS'), ['POST_MATERIALS_RESET|was=1|now=0'])
    api.tick()
    test.assertEqual(api.writes(NAME), 1)  # nothing is written while the value is already 0
    api.set(NAME, 1)  # changed during the match
    api.tick()
    test.assertEqual(api.get(NAME), 0)
    test.assertEqual(api.writes(NAME), 2)
    test.assertEqual(api.reached(), 3)


def guard_failed_call_never_stops_client(test, source=SOURCE):
    api = runtime(source)
    api.set(NAME, 1)
    api.fail(NAME, 3)
    for _ in range(3):
        api.tick()  # raises if a failed call escapes into client_tick
    test.assertEqual(api.reached(), 3)
    test.assertEqual(api.get(NAME), 1)
    api.tick()  # the next second tries again
    test.assertEqual(api.get(NAME), 0)
    api.set(NAME, 1)
    api.fail(NAME, 0, 1)
    api.tick()
    api.tick()
    test.assertEqual(api.get(NAME), 0)
    test.assertEqual(api.reached(), 6)
    test.assertEqual([line.split('|')[0] for line in lines(api, 'POST_MATERIALS')],
                     ['POST_MATERIALS_ERROR', 'POST_MATERIALS_RESET', 'POST_MATERIALS_ERROR', 'POST_MATERIALS_RESET'])


def guard_new_world_takes_console_priority(test, source=SOURCE):
    api = runtime(source)
    api.tick()  # every setting already at its default: written anyway
    for name, value in DEFAULTS.items():
        test.assertEqual(api.writes(name), 1, name)
        api.low(name, 1 - value)  # a lower-priority source between two ticks
        test.assertEqual(api.get(name), value, name)
    api.move(2)
    api.tick()
    for name in DEFAULTS:
        test.assertEqual(api.writes(name), 2, name)
    test.assertEqual(lines(api, 'POST_MATERIALS'), ['POST_MATERIALS_ON|now=0'] * 2)


def guard_fog_and_sky_set_back(test, source=SOURCE):
    api = runtime(source)
    api.set(FOG, 0)
    api.set(SKY, 0)
    api.tick()
    test.assertEqual((api.get(FOG), api.get(SKY)), (1, 1))
    test.assertEqual(lines(api, 'FOG'), ['FOG_RESET|was=0|now=1'])
    test.assertEqual(lines(api, 'SKY_ATMOSPHERE'), ['SKY_ATMOSPHERE_RESET|was=0|now=1'])
    api.set(FOG, 0)  # changed during the match
    api.set(SKY, 0)
    api.tick()
    test.assertEqual((api.get(FOG), api.get(SKY)), (1, 1))
    test.assertEqual((api.writes(FOG), api.writes(SKY)), (2, 2))


def guard_one_failure_never_blocks_the_others(test, source=SOURCE):
    api = runtime(source)
    api.tick()
    api.fail(FOG, 1000)  # r.Fog can't be read at all from here on
    for name in DEFAULTS:
        api.set(name, 1 - DEFAULTS[name])
    for _ in range(5):
        api.tick()
    test.assertEqual(api.get(NAME), 0)
    test.assertEqual(api.get(SKY), 1)
    test.assertEqual(api.reached(), 6)
    test.assertEqual([line.split('|')[0] for line in lines(api, 'FOG')], ['FOG_ON', 'FOG_ERROR'])


class FogAndLiquidScreensStayOnTest(unittest.TestCase):
    def test_the_tick_sets_a_changed_value_back_to_zero(self):
        guard_set_back_on_tick(self)

    def test_a_failed_call_never_stops_the_client(self):
        guard_failed_call_never_stops_client(self)

    def test_each_new_world_is_written_at_console_priority(self):
        guard_new_world_takes_console_priority(self)

    def test_fog_and_sky_are_set_back_to_one(self):
        guard_fog_and_sky_set_back(self)

    def test_a_failure_on_one_setting_never_blocks_the_others(self):
        guard_one_failure_never_blocks_the_others(self)

    def test_the_check_runs_first_for_players_and_spectators(self):
        tick = SOURCE[SOURCE.index('local function client_tick(sys)'):]
        head = tick[:tick.index('    configure_geometry(gs)\n')]
        after_state = head[head.index('    local gs=state();if not gs or gs:HasAuthority() then return suspend_match_services() end\n'):]
        self.assertEqual(after_state.splitlines()[1].split('--')[0].strip(), 'keep_view_settings(sys,gs)')
        self.assertLess(tick.index('keep_view_settings(sys,gs)'), tick.index('if SPECTATOR_ROLE=="spectator" then'))

    def test_each_setting_keeps_the_ue_default(self):
        block = SOURCE[SOURCE.index('local keep_view_settings='):SOURCE.index('local configure_community_lighting=')]
        self.assertIn("{name='r.PostProcessing.DisableMaterials',value=0,tag='POST_MATERIALS'}", block)
        self.assertIn("{name='r.Fog',value=1,tag='FOG'}", block)
        self.assertIn("{name='r.SkyAtmosphere',value=1,tag='SKY_ATMOSPHERE'}", block)

    def test_a_player_who_changed_nothing_sees_no_change(self):
        api = runtime()
        for address in (1, 1, 2, 2, 3):
            api.move(address)
            api.tick()
            for name, value in DEFAULTS.items():
                self.assertEqual(api.get(name), value, name)
        for name in DEFAULTS:
            self.assertEqual(api.writes(name), 3, name)  # one write of the same value per world, nothing else
        self.assertTrue(all('_ON|now=' in line for line in lines(api)))

    def test_a_world_is_written_once_and_then_only_read(self):
        api = runtime()
        for _ in range(5):
            api.tick()
        self.assertEqual(api.writes(NAME), 1)
        self.assertEqual(lines(api, 'POST_MATERIALS'), ['POST_MATERIALS_ON|now=0'])

    def test_an_unknown_value_is_written_as_the_default_too(self):
        api = runtime()
        api.set(NAME, -3)
        api.set(FOG, 7)
        api.tick()
        self.assertEqual((api.get(NAME), api.get(FOG)), (0, 1))

    def test_a_refused_write_is_logged_and_tried_every_second(self):
        api = runtime()
        api.set(NAME, 1)
        api.refuse(True)
        for _ in range(5):
            api.tick()
        self.assertEqual(api.writes(NAME), 5)
        self.assertEqual(lines(api, 'POST_MATERIALS')[0], 'POST_MATERIALS_RESET|was=1|now=1')

    def test_the_log_is_bounded_per_setting_but_values_are_always_set_back(self):
        api = runtime()
        for _ in range(100):
            api.set(FOG, 0)
            api.tick()
        self.assertEqual(api.writes(FOG), 100)
        self.assertEqual(api.get(FOG), 1)
        self.assertEqual(len(lines(api, 'FOG')), 20)
        api.set(NAME, 1)
        api.tick()
        self.assertEqual(lines(api, 'POST_MATERIALS')[-1], 'POST_MATERIALS_RESET|was=1|now=0')

    def test_the_guards_fail_without_the_fix(self):
        call = '    keep_view_settings(sys,gs) -- fog, sky and liquid screens stay on (#1220); first, for players and spectators\n'
        write = "            sys:ExecuteConsoleCommand(gs,setting.name..' '..setting.value,nil)\n"
        check = '        if value~=setting.value or fresh then\n'
        undone = {
            'the tick no longer calls it': SOURCE.replace(call, ''),
            'nothing is written back': SOURCE.replace(write, ''),
            'only a new world is checked': SOURCE.replace(check, '        if fresh then\n'),
            'no write on a new world': SOURCE.replace(check, '        if value~=setting.value then\n'),
            'a failed call escapes': SOURCE.replace('local ok,why=pcall(keep,sys,gs,setting)',
                                                    'local ok,why=true,keep(sys,gs,setting)'),
            'fog is not kept': SOURCE.replace("        {name='r.Fog',value=1,tag='FOG'},\n", ''),
            'sky is not kept': SOURCE.replace("        {name='r.SkyAtmosphere',value=1,tag='SKY_ATMOSPHERE'},\n", ''),
        }
        for what, source in undone.items():
            with self.subTest(what):
                self.assertNotEqual(source, SOURCE)
        expect = {
            guard_set_back_on_tick: ('the tick no longer calls it', 'nothing is written back',
                                     'only a new world is checked'),
            guard_failed_call_never_stops_client: ('the tick no longer calls it', 'a failed call escapes'),
            guard_new_world_takes_console_priority: ('the tick no longer calls it', 'no write on a new world'),
            guard_fog_and_sky_set_back: ('the tick no longer calls it', 'nothing is written back', 'fog is not kept',
                                         'sky is not kept'),
            guard_one_failure_never_blocks_the_others: ('a failed call escapes',),
        }
        for guard, cases in expect.items():
            for what in cases:
                with self.subTest(guard=guard.__name__, undone=what), self.assertRaises((AssertionError, LuaError)):
                    guard(self, undone[what])


if __name__ == '__main__':
    unittest.main()
