"""TA launchers reach the client runtime and launch the local pawn (T3BackEndServer#883, Tribes3MapTool#398).

The rows are Blueshift's own, read from Tribes: Ascend by the Map Tool (testdata/launchers, as in the backend).
"""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from lupa.lua54 import LuaRuntime

from client_entry import write_map_definitions
from community_maps import MapDefinition


ROOT = Path(__file__).resolve().parent
DRAFT = MapDefinition('DraftTA_Blueshift', 'Blueshift (TA)', 'DraftTA_Blueshift', 'Arena_DraftTA_Blueshift_P')
BLUESHIFT = json.loads((ROOT / 'testdata/launchers/DraftTA_Blueshift.launchers.json').read_text(encoding='utf-8'))
ROWS = {row['id']: row for row in BLUESHIFT['launchers']}
JET_BOOST = 1475.0  # Initialized Light capture. Other boost values below are synthetic.
BRAKE = dict(id='brake', box_min_cm=[0.0, -500.0, 0.0], box_max_cm=[400.0, 500.0, 600.0], team=0, physics='keep',
             retrigger_s=0.1, scale=[0.5, 0.5, 0.5])


def lua_table(value):
    if isinstance(value, dict):
        return '{' + ','.join(f'{key}={lua_table(item)}' for key, item in value.items()) + '}'
    if isinstance(value, list):
        return '{' + ','.join(lua_table(item) for item in value) + '}'
    if isinstance(value, str):
        return json.dumps(value)
    return repr(value)


def centre(row):
    return [(a + b) / 2 for a, b in zip(row['box_min_cm'], row['box_max_cm'])]


def outside(row, distance=1200):
    x, y, z = centre(row)
    vx, vy, _ = row['velocity_cm_s']
    length = (vx * vx + vy * vy) ** 0.5
    return [x - vx / length * distance, y - vy / length * distance, z]


class LauncherCatalogTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.run = self.root / 'run'
        self.run.mkdir()
        (self.root / 'lua').mkdir()
        shutil.copyfile(ROOT / 'lua/community_maps.lua', self.root / 'lua/community_maps.lua')

    def catalog(self, source):
        name = f'lua/{DRAFT.id}/objectives.lua'
        path = self.root / name
        path.parent.mkdir()
        raw = source.encode()
        path.write_bytes(raw)
        row = dict(path=name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        file = write_map_definitions(self.root, self.run, {DRAFT.id: DRAFT}, DRAFT, {'files': [row]}, public=True)
        return LuaRuntime().execute(file.read_text(encoding='utf-8'))

    # Guard (ta-launchers): objectives.lua `launchers` reaches the client's map row, even with no other field.
    def test_factory_adapter_metadata_with_only_launchers(self):
        world = f'{DRAFT.package}.{DRAFT.level}:'
        maps = self.catalog(f'local adapter=(function()\nreturn function(factory) end\nend)()\n'
                            f'return adapter, {{format=1,map_id="{DRAFT.id}",package="{DRAFT.package}",'
                            f'world="{world}",launchers={lua_table(BLUESHIFT["launchers"])}}}\n')
        self.assertEqual(sorted(row.id for row in maps[DRAFT.id].launchers.values()), sorted(ROWS))

    # Guard (ta-velocity-zones): objectives.lua `velocity_zones` reaches the client's map row, even alone.
    def test_velocity_zones_reach_the_map_row(self):
        world = f'{DRAFT.package}.{DRAFT.level}:'
        maps = self.catalog(f'return {{format=1,map_id="{DRAFT.id}",package="{DRAFT.package}",world="{world}",'
                            f'velocity_zones={lua_table([BRAKE])}}}\n')
        self.assertEqual([row.id for row in maps[DRAFT.id].velocity_zones.values()], ['brake'])
        self.assertIsNone(maps[DRAFT.id].launchers)

    def test_maps_without_launchers_have_none(self):
        world = f'{DRAFT.package}.{DRAFT.level}:'
        maps = self.catalog(f'return {{format=1,map_id="{DRAFT.id}",package="{DRAFT.package}",world="{world}",'
                            f'sound_set="TA"}}\n')
        self.assertIsNone(maps[DRAFT.id].launchers)


class LauncherRuntimeTest(unittest.TestCase):
    def run_observer(self, scenario, jet=JET_BOOST):
        """Run the client observer and the real launcher poll with simulated Unreal actors on Blueshift."""
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')

        def block(start, end):
            pos = source.index(start)
            return source[pos:source.index(end, pos)]

        valid = block('local valid,keep,shared_searches=(function()', 'local function report(text)')
        same = block('local function same_object(a,b)', 'local function reconcile_score_bar')
        observer = block('local observe_launchers=', '-- TA conduits (T3BackEndServer#376)')
        lua = LuaRuntime()
        lua.globals().launcher_file = (ROOT / 'runtime-fixes/launchers.lua').as_posix()
        lua.globals().rows = lua.eval(lua_table(BLUESHIFT['launchers']))
        lua.globals().gate_out = lua.eval(lua_table(outside(ROWS['triggervolume_1'])))
        lua.globals().gate_in = lua.eval(lua_table(centre(ROWS['triggervolume_1'])))
        lua.globals().gate_velocity = lua.eval(lua_table(ROWS['triggervolume_1']['velocity_cm_s']))
        lua.globals().boost = jet
        lua.globals().zones = lua.eval(lua_table([BRAKE]))
        lua.execute(valid + same + '''
local errors,timers,fires,offs,ready={},{},{},{},{}
local clock=0
function StaticFindObject(path)
 assert(path=='/Script/Engine.Default__GameplayStatics')
 return {IsValid=function() return true end,GetTimeSeconds=function() return clock end}
end
local function report(text)
 if text:find('ERROR') or text:find('UNAVAILABLE') then table.insert(errors,text) end
 if text:find('LAUNCHER_FIRE') or text:find('VELOCITY_ZONE_FIRE') then table.insert(fires,text) end
 if text:find('VELOCITY_ZONES_READY') then table.insert(ready,text) end
 if text:find('VELOCITY_ZONES_OFF') then table.insert(offs,text) end
end
local function scope() end
local function signature() end
function ExecuteInGameThreadWithDelay(ms,callback)
 assert(ms==30)
 table.insert(timers,callback)
end
local function poll()
 assert(#timers<=1,'duplicate launcher poll')
 clock=clock+0.03
 if #timers==1 then table.remove(timers,1)() end
 assert(#errors==0,errors[1])
end
local function actor(id,name,world)
 return {world=world,IsValid=function(self) return not self.invalid end,
  GetAddress=function() return id end,GetFullName=function() return name end,
  GetWorld=function(self) return self.world end,HasAuthority=function() return false end}
end
local function map(id,path,launchers,velocity_zones)
 local world=actor(id,path)
 return {world=path,launchers=launchers,velocity_zones=velocity_zones},actor(id+10,'ValGameState '..path..'GS',world)
end
local A,gsA=map(1,'/Game/Maps/Community/A/A.A:',rows)
local B,gsB=map(2,'/Game/Maps/Community/B/B.B:',nil)
local retail,gsRetail=map(3,'/Game/Maps/Active/C/C.C:',rows)
local Z,gsZ=map(4,'/Game/Maps/Community/Z/Z.Z:',nil,zones)
local mapDefinitions={A,B,retail,Z}
local pc=actor(20,'ValPlayerController',gsA.world)
function pc:IsLocalPlayerController() return true end
local function pawn(id,map,gs,team)
 local p=actor(id,'ValCharacter '..map.world..'Pawn_'..id,gs.world)
 p.Controller,p.bInitialized,p.team,p.at=pc,true,team or 1,gate_out
 p.CharacterMovement=actor(id+100,'Movement',gs.world)
 p.CharacterMovement.Velocity={X=0,Y=0,Z=0}
 p.CharacterMovement.MaxAcceleration=2048
 p.Attributes=actor(id+300,'Attributes',gs.world)
 function p.Attributes:GetOuter() return p end
 function p.CharacterMovement:GetOuter() return p end
 p.Attributes.JetpackVerticalBoost={CurrentValue=boost,BaseValue=1}
 p.CharacterMovement.JetpackAccelerationMultiplier=1
 p.CharacterMovement.DevJetpackAcceleration=1
 local name='JetpackVerticalAccelerationMultiplierLight'
 p.CharacterMovement.JetpackVerticalAccelerationMultiplier=actor(id+400,
    'CurveFloat /Game/Common/Curves/PlayerMovement/'..name..'.'..name,gs.world)
 function p.CharacterMovement:GetGravityZ() return -980 end
 p.CapsuleComponent=actor(id+200,'Capsule',gs.world)
 function p.CapsuleComponent:GetScaledCapsuleRadius() return 42 end
 function p.CapsuleComponent:GetScaledCapsuleHalfHeight() return 96 end
 function p:K2_GetActorLocation() return {X=self.at[1],Y=self.at[2],Z=self.at[3]} end
 function p:GetHealth() return 100 end
 function p:GetTeamId() return self.team end
 return p
end
-- Walk p through the gate: launched is whether its velocity became the gate's.
local function cross(p,launched)
 local v={X=(gate_in[1]-gate_out[1])/0.03,Y=(gate_in[2]-gate_out[2])/0.03,Z=(gate_in[3]-gate_out[3])/0.03}
 p.at,p.CharacterMovement.Velocity=gate_out,v
 poll()
 p.at,p.CharacterMovement.Velocity=gate_in,{X=v.X,Y=v.Y,Z=v.Z}
 poll()
 local v=p.CharacterMovement.Velocity
 local got=v.X==gate_velocity[1] and v.Y==gate_velocity[2] and v.Z==gate_velocity[3]
 assert(got==launched,(launched and 'expected' or 'unexpected')..' launch of '..p:GetFullName())
end
local first=pawn(30,A,gsA)
pc.Pawn=first
''' + observer.replace('@@LAUNCHERS@@', 'launcher_file') + '''
local function activate(p)
 pc.Pawn,pc.world=p,gsA.world
 observe_launchers(pc,gsA)
 observe_launchers(pc,gsA)
 cross(p,true)
end
''' + scenario + '''
assert(#errors==0,errors[1])
''')

    # Guard (ta-launchers): the local pawn on the launcher's map is launched with the gate's velocity, once per touch.
    def test_the_local_pawn_is_launched_through_a_gate(self):
        self.run_observer('''
activate(first)
assert(#fires==1,#fires)
poll() -- still inside: no second launch
assert(#fires==1,#fires)
''')

    def test_only_the_gates_own_team_is_launched(self):
        self.run_observer('''
first.team=2
pc.Pawn,pc.world=first,gsA.world
observe_launchers(pc,gsA)
cross(first,false)
''')

    # Guard (ta-launchers): a pawn from another world, or a map without launchers, is never launched.
    def test_stale_world_and_maps_without_launchers_do_not_launch(self):
        self.run_observer('''
local second=pawn(31,B,gsB)
pc.Pawn,pc.world=second,gsB.world
observe_launchers(pc,gsA) -- Previous game state still visible during travel.
assert(#timers<=1)
cross(second,false)
observe_launchers(pc,gsB)
cross(second,false)
activate(first)
observe_launchers(nil,nil)
cross(first,false)
activate(first)
pc.Pawn,pc.world=pawn(32,retail,gsRetail),gsRetail.world
observe_launchers(pc,gsRetail)
cross(pc.Pawn,false)
cross(first,false)
''')

    def test_zone_activation_reads_the_current_boost_and_both_factors(self):
        self.run_observer('''
local p=pawn(44,Z,gsZ)
pc.Pawn,pc.world=p,gsZ.world
p.CharacterMovement.JetpackAccelerationMultiplier=2
p.CharacterMovement.DevJetpackAcceleration=0.75
p.at,p.CharacterMovement.Velocity={-120,0,300},{X=3000,Y=0,Z=0}
observe_launchers(pc,gsZ)
poll()
assert(#ready==1 and ready[1]=='VELOCITY_ZONES_READY|side=client|jet_cm_s2=1950',ready[1])
p.at={-30,0,300}
poll()
assert(#fires==1 and p.CharacterMovement.Velocity.X==1500)
''', jet=1000)

    def test_both_boost_samples_constrain_prediction(self):
        # 4 cm beyond a 90 cm step exceeds the 1000 boost's 2.95 cm allowance.
        # 4000 on either side allows 4.70 cm. These inputs are synthetic.
        for before, after, fires in ((1000, 1000, 0), (4000, 1000, 1), (1000, 4000, 1)):
            with self.subTest(before=before, after=after):
                self.run_observer('''
local p=pawn(47,Z,gsZ)
pc.Pawn,pc.world=p,gsZ.world
p.at,p.CharacterMovement.Velocity={-120,0,300},{X=3000,Y=0,Z=0}
observe_launchers(pc,gsZ)
poll()
p.Attributes.JetpackVerticalBoost.CurrentValue=%d
p.at={-26,0,300}
poll()
assert(#fires==%d, #fires)
''' % (after, fires), jet=before)

    def test_an_unreadable_boost_cannot_replay_or_bridge_an_entry(self):
        self.run_observer('''
local p=pawn(45,Z,gsZ)
pc.Pawn,pc.world=p,gsZ.world
local attrs=p.Attributes
local v={X=3000,Y=0,Z=0}
p.at,p.CharacterMovement.Velocity={-210,0,300},v
observe_launchers(pc,gsZ)
poll()
p.at={-120,0,300}
p.Attributes=first.Attributes -- stale attribute set from another life
poll()
assert(#offs==1)
p.at,p.Attributes={-30,0,300},attrs
poll() -- no sweep over an unknown sample, no local fling on arrival
assert(#fires==0 and p.CharacterMovement.Velocity.X==3000)
p.at={-120,0,300}
poll()
p.at={-30,0,300}
poll()
assert(#fires==1 and p.CharacterMovement.Velocity.X==1500)
''')

    def test_one_way_zone_uses_measured_limit_and_accepts_correction(self):
        self.run_observer('''
zones[1].scale=nil
zones[1].gate={axis='x',op='>',value_cm_s=0}
zones[1].set_cm_s={500,0,800}
local p=pawn(46,Z,gsZ)
pc.Pawn,pc.world=p,gsZ.world
local function sample(x,v)
 p.at,p.CharacterMovement.Velocity={x,0,300},{X=v,Y=0,Z=0}
 poll()
end
observe_launchers(pc,gsZ)
sample(510,-3000);sample(420,-3000)
assert(#fires==0)
sample(-120,3000);sample(-30,3000)
assert(#fires==1 and p.CharacterMovement.Velocity.Z==800)
for _=1,5 do sample(-300,0) end
sample(5,3000)
assert(#fires==1 and p.CharacterMovement.Velocity.Z==0)
''')

    # Guard (ta-velocity-zones): the capsule reaches x=-43 halfway between these two samples.
    def test_the_local_brake_uses_velocity_at_contact(self):
        self.run_observer('''
local p=pawn(42,Z,gsZ)
pc.Pawn,pc.world=p,gsZ.world
p.at,p.CharacterMovement.Velocity={-88,0,300},{X=2800,Y=-100,Z=200}
observe_launchers(pc,gsZ)
poll()
p.at,p.CharacterMovement.Velocity={2,0,300},{X=3200,Y=100,Z=-200}
poll()
local v=p.CharacterMovement.Velocity
assert(v.X==1500 and v.Y==0 and v.Z==0,v.X)
poll()
assert(#fires==1 and p.CharacterMovement.Velocity.X==1500)
''')

    def test_incomplete_zone_velocity_does_not_stop_local_launchers(self):
        self.run_observer('''
local p=pawn(43,Z,gsZ)
pc.Pawn,pc.world=p,gsZ.world
p.at,p.CharacterMovement.Velocity={0,0,300},{X=200,Y=10}
observe_launchers(pc,gsZ)
poll()
poll()
assert(#offs==1 and #fires==0)
-- Recover without sweeping the gap. A subsequent valid entry still predicts.
p.CharacterMovement.Velocity={X=3000,Y=0,Z=0}
poll()
assert(#fires==0)
p.at={-120,0,300}
poll()
p.at={-30,0,300}
poll()
assert(#fires==1 and p.CharacterMovement.Velocity.X==1500)
activate(first)
assert(#fires==2 and #offs==1)
''')

    # Guard (ta-velocity-zones): the local pawn on a map with only velocity zones is braked once per entry, and a
    # correction that puts it back inside does not brake it again.
    def test_the_local_pawn_is_braked_once_by_a_zone(self):
        self.run_observer('''
local p=pawn(40,Z,gsZ)
pc.Pawn,pc.world=p,gsZ.world
p.at,p.CharacterMovement.Velocity={-120,0,300},{X=3000,Y=0,Z=0}
observe_launchers(pc,gsZ)
poll()
p.at={-30,0,300}
poll()
assert(p.CharacterMovement.Velocity.X==1500,p.CharacterMovement.Velocity.X)
assert(#fires==1,#fires)
p.at,p.CharacterMovement.Velocity={-300,0,300},{X=-3000,Y=0,Z=0}
poll() -- corrected out (a step the velocity doesn't explain)
p.CharacterMovement.Velocity={X=0,Y=0,Z=0}
for _=1,5 do poll() end -- waits outside, past the 0.1 s retrigger delay
p.at,p.CharacterMovement.Velocity={100,0,300},{X=3000,Y=0,Z=0}
poll() -- corrected back in: no second brake
assert(#fires==1,#fires)
assert(p.CharacterMovement.Velocity.X==3000,p.CharacterMovement.Velocity.X)
''')

    def test_a_late_observer_cannot_brake_the_same_entry_twice(self):
        self.run_observer('''
local p=pawn(43,Z,gsZ)
pc.Pawn,pc.world=p,gsZ.world
-- Prediction ran before the local observer was interrupted.
p.at,p.CharacterMovement.Velocity={-120,0,300},{X=3000,Y=0,Z=0}
observe_launchers(pc,gsZ)
poll()
p.at={-30,0,300}
poll()
assert(#fires==1 and p.CharacterMovement.Velocity.X==1500)
observe_launchers(nil,nil)
observe_launchers(pc,gsZ)
p.at={15,0,300}
poll()
p.at={60,0,300}
poll()
assert(#fires==1 and p.CharacterMovement.Velocity.X==1500,'already braked')
-- Corrected outside. A real, newly observed crossing still fires.
p.at,p.CharacterMovement.Velocity={-120,0,300},{X=3000,Y=0,Z=0}
poll()
p.at={-30,0,300}
poll()
assert(#fires==2 and p.CharacterMovement.Velocity.X==1500)
''')

    # Guard (ta-velocity-zones): without the jet limit the local pawn is still launched through a gate as before,
    # and a zones-only map's zones are off, reported once.
    def test_without_the_jet_limit_launchers_work_and_zones_are_off(self):
        self.run_observer('''
activate(first)
assert(#fires==1,#fires)
local p=pawn(41,Z,gsZ)
pc.Pawn,pc.world=p,gsZ.world
p.at,p.CharacterMovement.Velocity={-120,0,300},{X=3000,Y=0,Z=0}
observe_launchers(pc,gsZ)
poll()
p.at={-30,0,300}
poll()
assert(p.CharacterMovement.Velocity.X==3000,p.CharacterMovement.Velocity.X)
assert(#offs==1 and offs[1]=='VELOCITY_ZONES_OFF|side=client|reason=jet_limit',offs[1])
''', jet=None)

    # Guard (ta-velocity-zones): on a map with launchers and zones, a zone tick that fails (here the clock's owner is
    # missing) turns only the zones off, once; the local pawn is still launched through the gate.
    def test_a_zone_error_leaves_the_launchers_running(self):
        self.run_observer('''
function StaticFindObject() return {IsValid=function() return false end} end
local AZ,gsAZ=map(5,'/Game/Maps/Community/AZ/AZ.AZ:',rows,zones)
table.insert(mapDefinitions,AZ)
local p=pawn(50,AZ,gsAZ)
pc.Pawn,pc.world=p,gsAZ.world
observe_launchers(pc,gsAZ)
cross(p,true)
assert(#fires==1,#fires)
assert(#offs==1 and offs[1]:find('VELOCITY_ZONES_OFF|side=client|reason=error|',1,true)==1,offs[1])
poll() -- the poll keeps running (poll asserts it is scheduled and reports no error)
assert(#fires==1,#fires)
''')

    # Guard (ta-launchers): a launcher only sets the velocity, so it fires on a pawn whose Velocity can't be read
    # (T3BackEndServer#1020).
    def test_a_launcher_fires_when_the_velocity_cannot_be_read(self):
        self.run_observer('''
local p=pawn(60,A,gsA)
pc.Pawn,pc.world=p,gsA.world
observe_launchers(pc,gsA)
p.at,p.CharacterMovement.Velocity=gate_out,nil
poll()
p.at=gate_in
poll()
local v=p.CharacterMovement.Velocity
assert(v and v.X==gate_velocity[1] and v.Y==gate_velocity[2] and v.Z==gate_velocity[3],'no launch')
assert(#fires==1,#fires)
''')

    def test_shared_module_matches_the_contract(self):
        raw = (ROOT / 'runtime-fixes/launchers.lua').read_bytes()
        contract = json.loads((ROOT / 'shared-contracts.json').read_text(encoding='utf-8'))
        self.assertEqual(contract['files']['runtime-fixes/launchers.lua'], hashlib.sha256(raw).hexdigest())

    # Guard (ta-launchers): the client template loads the shared module and the tick observes the local pawn.
    def test_client_template_loads_the_module_on_the_local_pawn(self):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertEqual(source.count('@@LAUNCHERS@@'), 1)
        self.assertIn("rows,zones=row.launchers,row.velocity_zones;break", source)
        self.assertIn("  service(pawn,rows,zones)\n", source)
        self.assertIn("side='client',now=now})", source)
        self.assertIn('        observe_lift_zones(pc,gs)\n        observe_launchers(pc,gs)\n', source)
        self.assertEqual(source.count('        observe_launchers(nil,nil)\n'), 3)
        entry = (ROOT / 'client_entry.py').read_text(encoding='utf-8')
        self.assertIn("template.replace('@@LAUNCHERS@@'", entry)

    # Guard (ta-launchers): every client package carries the shared module.
    def test_module_ships_in_every_client_package(self):
        import build_desktop_client  # copies the tuple it builds from (#660)
        self.assertIn('runtime-fixes/launchers.lua', build_desktop_client.MATCH_RUNTIME)
        for name in ('tools/build_client_release.py', 'starter_update.py'):
            self.assertIn("'runtime-fixes/launchers.lua'", (ROOT / name).read_text(encoding='utf-8'), name)


if __name__ == '__main__':
    unittest.main()
