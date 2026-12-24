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
  return function()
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


if __name__ == '__main__':
    unittest.main()
