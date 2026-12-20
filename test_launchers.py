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

    def test_maps_without_launchers_have_none(self):
        world = f'{DRAFT.package}.{DRAFT.level}:'
        maps = self.catalog(f'return {{format=1,map_id="{DRAFT.id}",package="{DRAFT.package}",world="{world}",'
                            f'sound_set="TA"}}\n')
        self.assertIsNone(maps[DRAFT.id].launchers)


class LauncherRuntimeTest(unittest.TestCase):
    def run_observer(self, scenario):
        """Run the client observer and the real launcher poll with simulated Unreal actors on Blueshift."""
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')

        def block(start, end):
            pos = source.index(start)
            return source[pos:source.index(end, pos)]

        valid = block('local function valid(o)', 'local function report(text)')
        same = block('local function same_object(a,b)', 'local function reconcile_score_bar')
        observer = block('local observe_launchers=', '-- TA conduits (T3BackEndServer#376)')
        lua = LuaRuntime()
        lua.globals().launcher_file = (ROOT / 'runtime-fixes/launchers.lua').as_posix()
        lua.globals().rows = lua.eval(lua_table(BLUESHIFT['launchers']))
        lua.globals().gate_out = lua.eval(lua_table(outside(ROWS['triggervolume_1'])))
        lua.globals().gate_in = lua.eval(lua_table(centre(ROWS['triggervolume_1'])))
        lua.globals().gate_velocity = lua.eval(lua_table(ROWS['triggervolume_1']['velocity_cm_s']))
        lua.execute(valid + same + '''
local errors,timers,fires={},{},{}
local function report(text)
 if text:find('ERROR') or text:find('UNAVAILABLE') then table.insert(errors,text) end
 if text:find('LAUNCHER_FIRE') then table.insert(fires,text) end
end
local function scope() end
local function signature() end
function ExecuteInGameThreadWithDelay(ms,callback)
 assert(ms==30)
 table.insert(timers,callback)
end
local function poll()
 assert(#timers<=1,'duplicate launcher poll')
 if #timers==1 then table.remove(timers,1)() end
 assert(#errors==0,errors[1])
end
local function actor(id,name,world)
 return {world=world,IsValid=function(self) return not self.invalid end,
  GetAddress=function() return id end,GetFullName=function() return name end,
  GetWorld=function(self) return self.world end,HasAuthority=function() return false end}
end
local function map(id,path,launchers)
 local world=actor(id,path)
 return {world=path,launchers=launchers},actor(id+10,'ValGameState '..path..'GS',world)
end
local A,gsA=map(1,'/Game/Maps/Community/A/A.A:',rows)
local B,gsB=map(2,'/Game/Maps/Community/B/B.B:',nil)
local retail,gsRetail=map(3,'/Game/Maps/Active/C/C.C:',rows)
local mapDefinitions={A,B,retail}
local pc=actor(20,'ValPlayerController',gsA.world)
function pc:IsLocalPlayerController() return true end
local function pawn(id,map,gs,team)
 local p=actor(id,'ValCharacter '..map.world..'Pawn_'..id,gs.world)
 p.Controller,p.bInitialized,p.team,p.at=pc,true,team or 1,gate_out
 p.CharacterMovement=actor(id+100,'Movement',gs.world)
 p.CharacterMovement.Velocity={X=0,Y=0,Z=0}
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
 p.at,p.CharacterMovement.Velocity=gate_out,{X=0,Y=0,Z=0}
 poll()
 p.at=gate_in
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

    def test_shared_module_matches_the_contract(self):
        raw = (ROOT / 'runtime-fixes/launchers.lua').read_bytes()
        contract = json.loads((ROOT / 'shared-contracts.json').read_text(encoding='utf-8'))
        self.assertEqual(contract['files']['runtime-fixes/launchers.lua'], hashlib.sha256(raw).hexdigest())

    # Guard (ta-launchers): the client template loads the shared module and the tick observes the local pawn.
    def test_client_template_loads_the_module_on_the_local_pawn(self):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertEqual(source.count('@@LAUNCHERS@@'), 1)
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
