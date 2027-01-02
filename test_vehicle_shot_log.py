"""T3BackEndServer#1535, #1645: the Starter's half of the vehicle shot lines (vehicle_shot_log.lua), on the test
channel only. Each own shot that stops on, near or past a hull gives one VEHICLE_SHOT_SEEN line with the same weapon,
channel and box answer the host's VEHICLE_SHOT line carries."""
import unittest
from pathlib import Path

from lupa.lua54 import LuaError, LuaRuntime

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
        # vehicle-shot-seen-skip: no VEHICLE_SHOT_SEEN line; the skip line says why.
        self.assertEqual(got['far'], 'VEHICLE_SHOT_SEEN_SKIP|not_near|nearest=6000.0|from=shooter')
        self.assertEqual(got['other'], 'VEHICLE_SHOT_SEEN_SKIP|not_own|shooter=?|pawn=?')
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


class VehicleShotSeenSkipTests(unittest.TestCase):
    """FIX(vehicle-shot-seen-skip) T3BackEndServer#1645: why one of this player's stops gave no line, once a reason."""
    SCENE = """
local got,said={},{}
local function keep(l) if l~='' then said[#said+1]=l end end
local stranger=object{}
function stranger:GetClass() return {GetFName=function() return {ToString=function() return 'BP_Bot_C' end} end} end
keep(stop(shot(stranger,14,true),{X=950,Y=0,Z=0},hullPawn));keep(stop(shot(stranger,14,true),{X=950,Y=0,Z=0},hullPawn))
hooks['/Script/Valhalla.ValProjectile:OnProjectileStopped']({get=function() return shot(pawn,14,true) end},
 {get=function() return {} end})
keep(log[#log] or '');log={}
keep(stop(shot(pawn,14,true),{X=-5000,Y=0,Z=0}));keep(stop(shot(pawn,14,true),{X=-6000,Y=0,Z=0}))
got.first=table.concat(said,';')
local n=0
for i=1,20 do
 local o=object{};local name='BP_Other_'..i..'_C'
 function o:GetClass() return {GetFName=function() return {ToString=function() return name end} end} end
 if stop(shot(o,14,true),{X=950,Y=0,Z=0},hullPawn)~='' then n=n+1 end
end
got.capped=n
return got
"""

    def check(self, source=None):
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(HARNESS, source or MODULE.read_text(encoding='utf-8'))
        got = lua.execute(self.SCENE)
        self.assertEqual(got['first'].split(';'), [
            'VEHICLE_SHOT_SEEN_SKIP|not_own|shooter=BP_Bot_C|pawn=?',
            'VEHICLE_SHOT_SEEN_SKIP|no_point',
            'VEHICLE_SHOT_SEEN_SKIP|not_near|nearest=6000.0|from=shooter'])
        self.assertEqual(got['capped'], 5, 'the skip lines are not capped at 8')

    def test_guard_a_stop_without_a_line_says_why_once_a_reason(self):
        self.check()

    def test_undo_proof_the_skip_guard_fails_without_its_parts(self):
        source = MODULE.read_text(encoding='utf-8')
        for old, new in (("   return skip('own|'..pair,'not_own|'..pair)\n", "   return\n"),
                         ("  if skipSaid[key] or skipped>=SKIPS then return end\n", "  if skipped>=SKIPS then return end\n"),
                         ("  if skipSaid[key] or skipped>=SKIPS then return end\n", "  if skipSaid[key] then return end\n")):
            with self.subTest(new.strip()):
                self.assertEqual(source.count(old), 1, old)
                with self.assertRaises((AssertionError, LuaError)):
                    self.check(source.replace(old, new))


RIDE = r"""
reads=0
speed=0
local car=object{}
function car:GetVelocity() reads=reads+1;return {X=speed,Y=0,Z=0} end
bike={id=42,role='grav_cycle',pawn=car}
got={}
function at(t,row,passenger)
 log={}
 service.ride(row,passenger,t)
 got[#got+1]=log[1] or ''
 return log[1] or ''
end
"""


class VehicleRideLineTests(unittest.TestCase):
    """FIX(vehicle-ride-lines) T3BackEndServer#1651: the local ride as timed test-channel lines."""

    def ride(self, source=None):
        return run(RIDE + r"""
local out={}
out.before=at(-1,false,false)                               -- no ride yet (vehicle_client.lua hands false)
out.board=at(0,bike,false)
for i=1,20 do at(i/10,bike,false) end                       -- parked: a read every half second only
out.reads_parked=reads
out.still=table.concat(got,';'):match('VEHICLE_RIDE|still[^;]*') or ''
speed=500;out.moving=at(2.5,bike,false)
out.fast=at(3.0,bike,false)
speed=0;at(3.5,bike,false);at(4.0,bike,false);at(4.5,bike,false);out.still_again=at(5.0,bike,false)
out.exit=at(5.5,nil,false)
out.none=at(6.0,nil,false)
out.passenger=at(6.5,bike,true)
service.close()
out.closed=at(7.0,nil,false)
return out
""", source)

    def check(self, source=None):
        got = dict(self.ride(source).items())
        self.assertEqual(got['before'], '', 'a line before any ride')
        self.assertEqual(got['board'], 'VEHICLE_RIDE|board|grav_cycle|driver|42')
        self.assertEqual(got['reads_parked'], 4, 'the speed was not read on the half-second round only')
        self.assertEqual(got['still'], 'VEHICLE_RIDE|still|grav_cycle|driver|42', 'no still line after 2 s parked')
        self.assertEqual(got['moving'], 'VEHICLE_RIDE|moving|grav_cycle|driver|42')
        self.assertEqual(got['fast'], '', 'moving said twice')
        self.assertEqual(got['still_again'], 'VEHICLE_RIDE|still|grav_cycle|driver|42', 'still again after 2 s')
        self.assertEqual(got['exit'], 'VEHICLE_RIDE|exit|grav_cycle|driver|42')
        self.assertEqual(got['none'], '')
        self.assertEqual(got['passenger'], 'VEHICLE_RIDE|board|grav_cycle|passenger|42')
        self.assertEqual(got['closed'], '', 'a line after close')

    def test_guard_the_local_ride_says_board_still_moving_and_exit(self):
        self.check()
        source = CLIENT.read_text(encoding='utf-8')
        self.assertEqual(source.count(
            "  if env.test_logging==true then view.shotLog('ride',row,passenger~=nil and passenger~=false,now) end\n"), 1)

    def test_guard_the_ride_lines_are_capped(self):
        count = run(RIDE + r"""
local n=0
for i=1,1000 do if at(i,(i%2==0) and bike or nil,false)~='' then n=n+1 end end
return n
""")
        self.assertEqual(count, 400)

    def test_undo_proof_the_ride_guard_fails_without_its_lines(self):
        source = MODULE.read_text(encoding='utf-8')
        for old, new in (("(now>=ride.at and now<ride.at+ROUND)", "false"),
                         ("STILL*STILL then ride.since=now end", "STILL*STILL then end"),
                         ("tostring(row.id)) or nil", "tostring(row.id))"),
                         ("if say then ride.lines=ride.lines+1;pcall(report,'VEHICLE_RIDE|'..say) end",
                          "if say then ride.lines=ride.lines+1 end")):
            with self.subTest(old=old):
                self.assertEqual(source.count(old), 1)
                # Without "or nil" the first round before any ride stops with a Lua error: a failure as well.
                with self.assertRaises(Exception):
                    self.check(source.replace(old, new))


# FIX(test-lines-null-reads) T3BackEndServer#1656: the same harness with engine-like fakes: any read on an invalid
# object is recorded (the game would crash there, pcall or not), and env.valid asks only whether it is there.
NULL_HARNESS = r'''
nullReads={}
NULLMT,nullNames={},setmetatable({},{__mode='k'})
NULLMT.__index=function(o,k)
 nullReads[#nullReads+1]=tostring(nullNames[o])..'.'..tostring(k)
 error('read on a null object: '..tostring(nullNames[o])..'.'..tostring(k),0)
end
function null(name) local o=setmetatable({},NULLMT);nullNames[o]=name;return o end
''' + HARNESS.replace("local env={valid=function(o) return o~=nil end,",
                      "local env={valid=function(o) return o~=nil and getmetatable(o)~=NULLMT end,", 1).replace(
    "service=assert(load(source))()(env,view)", "ENV=env\nservice=assert(load(source))()(env,view)", 1)

NULL_SHOT_GUARDS = {
    'the collision part': ("   if not valid(part) then part=nil;return end -- test-lines-null-reads\n", ""),
    'a hull box': ("  if finite(channel) and box and valid(box.component) then", "  if finite(channel) and box then"),
    'a box place': ("  if not valid(component) then return end -- test-lines-null-reads\n", ""),
    'a shot box': ("   if shot~=nil and valid(shot) then", "   if shot~=nil then"),
    'the controller': ("  if valid(pc) and same(shooter,pc.Pawn) then return true end -- test-lines-null-reads",
                       "  if same(shooter,pc.Pawn) then return true end"),
    'the ride pawn': ("   if not valid(row.pawn) then return end -- test-lines-null-reads\n", ""),
}


class ShotLogNullReadTests(unittest.TestCase):
    """FIX(test-lines-null-reads) T3BackEndServer#1656 [MUST STAY ACTIVE]: the shot log and the ride lines read nothing
    from a projectile's collision part, a hull box, a shot box, the controller or the ride's vehicle pawn that is not
    there (a part or vehicle destroyed mid-shot, the match ending)."""

    STORY = r'''
    -- A projectile whose collision part is gone.
    local p=shot(pawn,14,true)
    function p:GetCollisionComp() return null('collision part') end
    stop(p,{X=950,Y=0,Z=0},hullPawn)
    -- A shot box that is gone, then a hull box that is gone.
    hull.hull.boxes[1].shot=null('shot box')
    stop(shot(pawn,14,true),{X=950,Y=0,Z=0},hullPawn)
    hull.hull.boxes[1].shot=nil
    hull.hull.boxes[1].component=null('hull box')
    stop(shot(pawn,14,true),{X=950,Y=0,Z=0},hullPawn)
    stop(shot(pawn,14,true),{X=3000,Y=0,Z=0})
    -- The ride: the vehicle pawn gone while riding.
    local row={id=42,role='grav_cycle',pawn=hullPawn}
    service.ride(row,false,0)
    row.pawn=null('vehicle pawn')
    service.ride(row,false,1);service.ride(row,false,3)
    -- The match ends: the controller goes.
    ENV.pc=null('controller')
    stop(shot(object{},14,true),{X=950,Y=0,Z=0},hullPawn)
    '''

    def reads(self, source=None):
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(NULL_HARNESS, source or MODULE.read_text(encoding='utf-8'))
        try:
            lua.execute(self.STORY)
        except LuaError as e:  # a read no pcall caught: the crash as well
            return [str(e)]
        return list(lua.globals().nullReads.values())

    def test_guard_nothing_is_read_from_a_missing_part_box_controller_or_vehicle(self):
        self.assertEqual(self.reads(), [])

    def test_undo_proof_each_null_guard_fails_without_it(self):
        text = MODULE.read_text(encoding='utf-8')
        for name, (old, new) in NULL_SHOT_GUARDS.items():
            with self.subTest(name):
                self.assertEqual(text.count(old), 1, name)
                self.assertNotEqual(self.reads(text.replace(old, new, 1)), [], name)


if __name__ == '__main__':
    unittest.main()
