"""The vehicle runtime says when an error stop may be restarted (#1107). Shared by host and Starter."""

from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


RUNTIME = Path(__file__).parent / 'runtime-fixes/vehicle_runtime.lua'

FIXTURE = """
local function object(name)
 local o={}
 function o:GetAddress() return self end
 function o:GetFullName() return name end
 return o
end
world,gs=object('World'),object('GameState')
function gs:GetWorld() return world end
function gs:HasAuthority() return host end
local sys={}
function sys:IsServer() return host end
clock=object('GameplayStatics')
now=0
function clock:GetTimeSeconds() if broken then error('clock broke') end return now end
function StaticFindObject() return clock end
function ExecuteInGameThreadWithDelay(ms,fn) timers[#timers+1]=fn;return 1 end
function loadfile(path)
 local name=path:match('vehicle_([%w_]+)%.lua$')
 return function()
  return function(...)
   if name=='hover' and hoverMade then return hoverMade(...) end
   if name=='host' or name=='client' then
    service={tick=function() return false end,close=function() closes=closes+1;return not holding,'held' end}
    return service
   end
   return {}
  end
 end
end
function start(side)
 host,timers,closes,events,broken,holding=side,{},0,{},false,false
 local env={host=side,world=world,gs=gs,valid=function(o) return o~=nil end,scope=function() return sys end,
  live=function() return true end,report=function(line) events[#events+1]=line end,directory='fixture/',
  rows={vehicles={choices={},touch={}},cm_per_unit=1.92},
  actors={{id='s',role='vehicle_station',team=1,linked='p',source_transform={position_cm={0,0,0}}},
          {id='p',role='vehicle_pad',team=1,source_transform={}}},
  shapes={pack_actors=function() return 2,nil,1 end,source_transform=function() return {} end,
          world_shapes=function() return {{kind='cylinder',location={X=0,Y=0,Z=0},radius=60,half_height=5}} end}}
 made=env
 return factory(env)
end
function step()
 local due=timers;timers={}
 for _,fn in ipairs(due) do fn() end
end
"""


class VehicleRuntimeRestart(unittest.TestCase):
    """FIX(vehicle-runtime-restart) T3BackEndServer#1107."""

    def stop(self, side, cleaned):
        vm = LuaRuntime()
        vm.globals().factory = vm.execute(RUNTIME.read_text(encoding='utf-8'))
        vm.execute(FIXTURE)
        return vm.execute(f"""
            local s=start({'true' if side else 'false'})
            assert(s==service and not s.failed)
            step();assert(not s.failed,'a running runtime is not failed')
            holding={'false' if cleaned else 'true'};broken=true
            step()
            assert(events[#events]:find('VEHICLE_UNAVAILABLE|',1,true),events[#events])
            return s.failed
        """)

    def test_guard_an_error_stop_that_cleaned_up_may_start_again(self):
        for side in (False, True):
            with self.subTest(host=side):
                self.assertIs(self.stop(side, True), True)

    def test_guard_an_error_stop_that_could_not_clean_up_may_not(self):
        for side in (False, True):
            with self.subTest(host=side):
                self.assertIsNone(self.stop(side, False))


class VehicleRuntimeSteepestReport(unittest.TestCase):
    """FIX(vehicle-steep-face) T3BackEndServer#1037: lobby drive numbers that give no usable steepest face keep .65,
    and that is said once."""

    def run_side(self, side, problems):
        vm = LuaRuntime()
        vm.globals().factory = vm.execute(RUNTIME.read_text(encoding='utf-8'))
        vm.execute(FIXTURE)
        return vm.execute(f"""
            local problems={{{problems}}}
            local n=0
            hoverMade=function(role) n=n+1;return {{steepest=problems[n] and .65 or .325,steepestProblem=problems[n]}} end
            start({'true' if side else 'false'})
            for i=1,3 do assert(made.hoverFactory('grav_cycle',function() end,1.92)) end
            local said={{}}
            for _,l in ipairs(events) do if l:find('VEHICLE_STEEPEST_',1,true) then said[#said+1]=l end end
            return table.concat(said,',')
        """)

    def test_guard_a_fallback_is_said_once(self):
        # FIX(vehicle-steep-face) T3BackEndServer#1037
        for side in (False, True):
            with self.subTest(host=side):
                said = self.run_side(side, "'push=inf,gravity=1996.8','push=5812,gravity=0'")
                self.assertEqual(said, 'VEHICLE_STEEPEST_DEFAULT|grav_cycle|push=inf,gravity=1996.8')
                self.assertEqual(self.run_side(side, ''), '')


class VehicleRuntimeCrowdBody(unittest.TestCase):
    """FIX(vehicle-object-blocks-hull) T3BackEndServer#1180 [MUST STAY ACTIVE]: every ground, the host's and the
    Starter's, is handed the shared vehicle_hold.lua's armor answer as crowdBody."""
    HOLD = Path(__file__).parent / 'runtime-fixes/vehicle_hold.lua'

    def grounds(self, source=None):
        vm = LuaRuntime()
        vm.globals().factory = vm.execute(source or RUNTIME.read_text(encoding='utf-8'))
        vm.globals().holdSource = self.HOLD.read_text(encoding='utf-8')
        vm.execute(FIXTURE)
        return vm.execute("""
            local stub=loadfile
            function loadfile(path)
             if path:find('vehicle_hold.lua',1,true) then return load(holdSource) end
             if path:find('vehicle_ground.lua',1,true) then
              return function() return function(ctx) seen=ctx;return 'ground' end end
             end
             return stub(path)
            end
            local function body(name) return {GetClass=function() return {GetFullName=function() return name end} end} end
            for _,side in ipairs({true,false}) do
             start(side)
             local given={}
             assert(made.groundFactory(given)=='ground' and seen==given,'the ground was not built from the caller ctx')
             local ask=given.crowdBody
             assert(type(ask)=='function','no armor answer handed to the ground')
             for _,armor in ipairs({'Light','Medium','Heavy'}) do
              assert(ask(body('BlueprintGeneratedClass /Game/X.BP_TopazCharacter_'..armor..'_C'))==true,armor)
             end
             assert(ask(body('BlueprintGeneratedClass /Game/Topaz/Game/AI/BotPawns/BP_Topaz_BaseTurret.BP_Topaz_BaseTurret_C'))==false)
             assert(ask(body('BlueprintGeneratedClass /Game/AI/BotPawns/BP_Turret_Deployable.BP_Turret_Deployable_C'))==false)
             assert(ask({})==false,'an unreadable class is an obstacle')
             -- A caller's own answer is kept.
             local own=function() return true end
             local mine={crowdBody=own}
             made.groundFactory(mine)
             assert(mine.crowdBody==own)
            end
            return true
        """)

    def test_guard_host_and_starter_grounds_get_the_armor_answer(self):
        self.assertIs(self.grounds(), True)

    def test_guard_fails_without_handing_it_on(self):
        from lupa.lua54 import LuaError
        source = RUNTIME.read_text(encoding='utf-8')
        old = '  if armored and ctx.crowdBody==nil then ctx.crowdBody=armored end\n'
        self.assertEqual(source.count(old), 1)
        with self.assertRaises(LuaError):
            self.grounds(source.replace(old, ''))


if __name__ == '__main__':
    unittest.main()
