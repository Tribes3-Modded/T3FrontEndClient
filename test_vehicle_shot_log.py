"""T3BackEndServer#1535, #1645: the Starter's half of the vehicle shot lines (vehicle_shot_log.lua), on the test
channel only. Each own shot that stops on, near or past a hull gives one VEHICLE_SHOT_SEEN line with the same weapon,
channel and box answer the host's VEHICLE_SHOT line carries."""
import unittest
from pathlib import Path

from lupa.lua54 import LuaRuntime

ROOT = Path(__file__).resolve().parent
MODULE = ROOT / 'runtime-fixes' / 'vehicle_shot_log.lua'
CLIENT = ROOT / 'runtime-fixes' / 'vehicle_client.lua'

HARNESS = r"""
local source=...
log,hooks={},{}
function RegisterHook(path,pre,post) hooks[path]=pre;return 1,2 end
function UnregisterHook(path) hooks[path]=nil end
function object(t) t=t or {};t.address=t.address or tostring(t);function t:GetAddress() return self.address end;return t end
local function box(x,channel)
 local c=object{}
 function c:K2_GetComponentLocation() return {X=x,Y=0,Z=0} end
 function c:GetCollisionResponseToChannel(n) return n==channel and 2 or 0 end
 function c:GetCollisionObjectType() return 2 end
 return {component=c,extent={X=100,Y=50,Z=50}}
end
pawn=object{}
function pawn:K2_GetActorLocation() return {X=0,Y=0,Z=0} end
hullPawn=object{}
function hullPawn:K2_GetActorLocation() return {X=1000,Y=0,Z=0} end
hull={id=42,role='grav_cycle',pawn=hullPawn,hull={boxes={box(1000,1)}}}
local pc={Pawn=pawn}
local view={eachReplica=function(fn) fn(hull) end,driverRow=function() end}
local env={valid=function(o) return o~=nil end,pc=pc,report=function(l) log[#log+1]=l end,
 shot_stops=function(fn)
  local path='/Script/Valhalla.ValProjectile:OnProjectileStopped'
  hooks[path]=fn
  return function() hooks[path]=nil end
 end}
service=assert(load(source))()(env,view)
function shot(instigator,channel,predicted)
 local p=object{Instigator=instigator,bIsClientProjectile=predicted}
 function p:GetClass() return {GetFName=function() return {ToString=function() return 'BP_Proj_Disc_C' end} end} end
 function p:GetCollisionComp() return {GetCollisionObjectType=function() return channel end,
  GetCollisionResponseToChannel=function(_,n) return n==2 and 1 or 0 end} end
 return p
end
function stop(projectile,at,actor)
 local component=actor and object{}
 if component then function component:GetOwner() return actor end end
 local hit={ImpactPoint=at,Component=component and {Get=function() return component end}}
 hooks['/Script/Valhalla.ValProjectile:OnProjectileStopped']({get=function() return projectile end},{get=function() return hit end})
 local l=log[#log];log={};return l or ''
end
"""


def run(script, source=None):
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.execute(HARNESS, source or MODULE.read_text(encoding='utf-8'))
    return lua.execute(script)


class VehicleShotSeenTests(unittest.TestCase):
    def lines(self, source=None):
        return run("""
local out={}
out.direct=stop(shot(pawn,14,true),{X=950,Y=0,Z=0},hullPawn)
out.block=stop(shot(pawn,1,false),{X=950,Y=0,Z=0},hullPawn)
out.through=stop(shot(pawn,14,true),{X=3000,Y=0,Z=0})
out.near=stop(shot(pawn,14,true),{X=1000,Y=300,Z=0})
out.far=stop(shot(pawn,14,true),{X=-5000,Y=0,Z=0})
local s=object{}
function s:GetCollisionResponseToChannel(n) return n==14 and 2 or 0 end
function s:GetCollisionObjectType() return 18 end
hull.hull.boxes[1].shot=s
out.shotbox=stop(shot(pawn,14,true),{X=950,Y=0,Z=0},hullPawn)
hull.hull.boxes[1].shot=nil
out.other=stop(shot(object{},14,true),{X=950,Y=0,Z=0},hullPawn)
service.close()
out.closed=hooks['/Script/Valhalla.ValProjectile:OnProjectileStopped']==nil
return out
""", source)

    def test_each_own_shot_says_where_it_stopped_with_the_hosts_facts(self):
        got = self.lines()
        self.assertEqual(got['direct'],
                         'VEHICLE_SHOT_SEEN|direct|42|grav_cycle|50.0|predicted|weapon=BP_Proj_Disc_C|ch=14|box=0|sees=1|shot=-|shot_sees=-')
        self.assertEqual(got['block'],
                         'VEHICLE_SHOT_SEEN|direct|42|grav_cycle|50.0|replicated|weapon=BP_Proj_Disc_C|ch=1|box=2|sees=1|shot=-|shot_sees=-')
        self.assertEqual(got['through'],
                         'VEHICLE_SHOT_SEEN|through|42|grav_cycle|1000.0|predicted|weapon=BP_Proj_Disc_C|ch=14|box=0|sees=1|shot=-|shot_sees=-')
        self.assertEqual(got['near'],
                         'VEHICLE_SHOT_SEEN|near|42|grav_cycle|300.0|predicted|weapon=BP_Proj_Disc_C|ch=14|box=0|sees=1|shot=-|shot_sees=-')
        # vehicle-shot-box (#1645): the shot box's answers both ways.
        self.assertEqual(got['shotbox'], 'VEHICLE_SHOT_SEEN|direct|42|grav_cycle|50.0|predicted|weapon=BP_Proj_Disc_C'
                         '|ch=14|box=0|sees=1|shot=2|shot_sees=0')
        self.assertEqual(got['far'], '')
        self.assertEqual(got['other'], '')
        self.assertTrue(got['closed'])

    def test_guard_the_lines_are_capped(self):
        count = run("""
local n=0
for _=1,500 do if stop(shot(pawn,14,true),{X=950,Y=0,Z=0},hullPawn)~='' then n=n+1 end end
return n
""")
        self.assertEqual(count, 400)

    def test_guard_only_the_test_channel_loads_it(self):
        source = CLIENT.read_text(encoding='utf-8')
        self.assertIn("view.shotLog=cosmetic(env.test_logging==true and view.eachReplica,'shot_log')", source)
        self.assertIn("{'shot_log',view.shotLog}} do", source)

    def test_undo_proof_the_guards_fail_without_the_fix(self):
        source = MODULE.read_text(encoding='utf-8')
        undone = source.replace("pcall(report,('VEHICLE_SHOT_SEEN|", "pcall(function() end,('VEHICLE_SHOT_SEEN|")
        self.assertNotEqual(source, undone)
        with self.assertRaises(AssertionError):
            self.assertEqual(self.lines(undone)['direct'],
                             'VEHICLE_SHOT_SEEN|direct|42|grav_cycle|50.0|predicted|weapon=BP_Proj_Disc_C|ch=14|box=0|sees=1')
        client = CLIENT.read_text(encoding='utf-8').replace(
            "cosmetic(env.test_logging==true and view.eachReplica,'shot_log')", "cosmetic(view.eachReplica,'shot_log')")
        with self.assertRaises(AssertionError):
            self.assertIn("view.shotLog=cosmetic(env.test_logging==true and view.eachReplica,'shot_log')", client)


if __name__ == '__main__':
    unittest.main()
