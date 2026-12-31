"""A placed asset pack part is never a moving base, and still stops players and shots (T3BackEndServer#1105).

Shared by host and Starter: both build these parts with asset_pack_shapes.lua."""
import json
import math
from pathlib import Path
import unittest
import unittest.mock

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc

ROOT = Path(__file__).resolve().parent
MODULE = ROOT / 'runtime-fixes/asset_pack_shapes.lua'
FIXTURE = ROOT / 'testdata/asset_packs/TA-BASE.fixture.json'
UNITS_PER_METRE = 52.0833  # 1.92 cm per TA unit, the Ascend preset
YAW_90 = [0, 0, math.sin(math.pi / 4), math.cos(math.pi / 4)]
STATIONARY, MOVABLE = 1, 2


def runtime():
    lua = LuaRuntime(unpack_returned_tuples=True)
    return lua, lua.execute(MODULE.read_text(encoding='utf-8'))


def rows():
    document = json.loads(FIXTURE.read_bytes())
    return apc.runtime_rows([('TA-BASE', document['version'], 'a' * 64, document)], UNITS_PER_METRE)


def lua_table(lua, value):
    return lua.execute('return ' + apc.lua_value(value))


MOCK_UE = '''
local log={}
local function component(kind,enabled)
 local self={kind=kind,enabled=enabled,responses={},calls={},destroyed=false,base_object=6}
 function self:GetCollisionEnabled() return self.enabled end
 function self:GetCollisionObjectType() return self.object or self.base_object end
 function self:GetCollisionResponseToChannel(channel)
  if self.responses[channel]~=nil then return self.responses[channel] end
  if self.base then return tonumber(self.base:sub(channel+1,channel+1)) end
  return channel%3
 end
 function self:SetCollisionEnabled(value) self.enabled=value end
 function self:SetCollisionObjectType(value) self.object=value end
 function self:SetCollisionResponseToChannel(channel,value) self.responses[channel]=value end
 function self:SetAbsolute(a,b,c) self.absolute={a,b,c} end
 function self:SetMobility(m) self.mobility=m end
 function self:K2_SetWorldTransform(t) self.transform=t end
 function self:SetBoxExtent(e) self.extent=e end
 function self:SetSphereRadius(r) self.radius=r end
 function self:SetCapsuleSize(r,h) self.radius=r;self.half=h end
 function self:K2_DestroyComponent() self.destroyed=true end
 addresses=(addresses or 0)+1;self.address=addresses
 function self:GetAddress() return self.address end
 function self:GetFullName() return self.kind end
 return self
end
local mesh=component('mesh',3)
local hidden=component('hidden',0)
-- A retail weapon hit box: query only, object 16, ignores the Pawn, blocks weapon channels.
local hitbox=component('hitbox',1);hitbox.base_object=16;hitbox.base='00002000022222120002201200222222'
local actor={added={},hitbox=hitbox}
-- As UE4SS returns a UFunction's array: a 1-based table of remote params, each read with :get().
local function param(object) return {get=function() return object end} end
function actor:K2_GetComponentsByClass() return {param(mesh),param(hidden),param(hitbox)} end
function actor:AddComponentByClass(class)
 if class=='broken' then return nil end
 local made=component(class,0);self.added[#self.added+1]=made;return made
end
local classes={}
local ue={valid=function(value) return value~=nil end,report=function(line) log[#log+1]=line end,
          load_class=function(path) return classes[path] or path end}
-- BP_Objective_Generator_C as the second Blueshift match logged it (Dec 19), in component order:
-- BoxCollision (retail weapon hit box: QueryOnly, object 16, ignores Pawn), ActorMesh (QueryAndPhysics, blocks
-- everything), OverlayComponent (no collision), GenerDefenderVolume (QueryOnly, overlaps Pawn).
local function retail(kind,enabled,object,base)
 local c=component(kind,enabled);c.base_object=object;c.base=base;return c
end
local generator={added={}}
generator.parts={retail('BoxCollision',1,16,'00002000022222120002201200222222'),
                 retail('ActorMesh',3,0,'22222222022222222022202200222222'),
                 retail('OverlayComponent',0,1,'11121111022222111020201200222222'),
                 retail('GenerDefenderVolume',1,1,'00100000022222000000000000022222')}
local function param(object) return {get=function() return object end} end
function generator:K2_GetComponentsByClass()
 local list={};for i,c in ipairs(self.parts) do list[i]=param(c) end;return list
end
generator.AddComponentByClass=actor.AddComponentByClass
-- Its root is BoxCollision (rootClass BoxComponent: Arx Novena on the test server, Dec 15); UE4SS gives a new wrapper.
function generator:K2_GetRootComponent() return setmetatable({},{__index=self.parts[1]}) end
return actor,mesh,hidden,ue,classes,log,generator
'''


def station_rows(pad_blocks=None):
    """TA-BASE rows with the vehicle station (2 boxes and its cylinder) and the pad, as T3BackEndServer#865 builds."""
    document = json.loads(FIXTURE.read_bytes())
    generator = document['roles']['generator']
    station = json.loads(json.dumps(generator))
    station['gameplay']['collision'] = station['gameplay']['collision'][:2] + [
        {'kind': 'cylinder', 'centre': [0, 0, 10], 'radius': 60, 'half_height': 5, 'rotation': [0, 0, 0],
         'source': 'Default__TrVehicleStation.CollisionCylinder'}]
    pad = json.loads(json.dumps(generator))
    if pad_blocks is not None:
        pad['gameplay']['blocks'] = pad_blocks
    document['roles'].update(vehicle_station=station, vehicle_pad=pad)
    return apc.runtime_rows([('TA-BASE', document['version'], 'a' * 64, document)], UNITS_PER_METRE)


def pair(team=1, station_link='p1', pad_link='s1'):
    placement = {'position_cm': [1000, 2000, 300], 'rotation_xyzw': YAW_90}
    return [{'id': 's1', 'role': 'vehicle_station', 'team': team, 'source_transform': placement, 'linked': station_link},
            {'id': 'p1', 'role': 'vehicle_pad', 'team': 1, 'source_transform': placement, 'linked': pad_link}]


PLAIN_UE = MOCK_UE.replace('return actor,mesh,hidden,ue,classes,log,generator', """
local spawned={}
ue.spawn=function(transform)
 local made={added={},transform=transform,destroyed=false}
 made.AddComponentByClass=actor.AddComponentByClass
 function made:K2_DestroyActor() self.destroyed=true end
 spawned[#spawned+1]=made
 return made
end
return ue,classes,log,spawned""")


class FixedBaseTest(unittest.TestCase):
    """FIX(asset-pack-fixed-base) T3BackEndServer#1105."""

    def built(self):
        lua, api = runtime()
        _, _, _, ue, _, _, generator = lua.execute(MOCK_UE)
        data = lua_table(lua, rows())
        placed, _ = api.placement_shapes(data, 'generator', lua_table(
            lua, {'position_cm': [0, 0, 0], 'rotation_xyzw': [0, 0, 0, 1]}), lua_table(lua, [0, 0, 0]))
        on_retail, reason = api.apply(ue, generator, placed)
        self.assertIsNone(reason)
        lua, api = runtime()
        plain_ue = lua.execute(PLAIN_UE)[0]
        parts = {'retail': list(on_retail.values())}
        for actor in pair():
            _, made = api.place_actor(plain_ue, lua_table(lua, station_rows()), lua_table(lua, actor))
            parts[actor['role']] = list(made.values())
        return parts

    def test_guard_no_placed_part_is_a_moving_base(self):
        # On a retail actor (the generator, and the hidden radar that carries the station's health) and on the
        # plain station and pad actors alike.
        for where, parts in self.built().items():
            with self.subTest(where=where):
                self.assertTrue(parts)
                self.assertEqual({part.mobility for part in parts}, {STATIONARY})

    def test_guard_fixed_parts_still_stop_players_and_shots(self):
        for where, parts in self.built().items():
            with self.subTest(where=where):
                movement = [p for p in parts if p.responses[2] == 2]   # ECC_Pawn: Block, players stand on it
                weapon = [p for p in parts if p.object == 16]          # the weapon hit box shots and damage find
                self.assertTrue(movement and weapon)
                for part in movement + weapon:
                    self.assertEqual(part.mobility, STATIONARY)
                    self.assertNotEqual(part.enabled, 0)
                # The retail weapon hit box's responses; explosions (15) go to the actor's one receiver (#945).
                hit_box = '00002000022222120002201200222222'
                for part in weapon:
                    self.assertEqual([part.responses[c] for c in range(32) if c != 15],
                                     [int(hit_box[c]) for c in range(32) if c != 15])

    def test_guards_fail_while_parts_stay_movable(self):
        source = MODULE.read_text('utf-8')
        call = '   component:SetMobility(STATIONARY)\n'
        self.assertEqual(source.count(call), 1)
        real = Path.read_text

        def movable(path, *args, **kwargs):
            text = real(path, *args, **kwargs)
            return text.replace(call, '   component:SetMobility(2)\n') if path.name == 'asset_pack_shapes.lua' else text
        with unittest.mock.patch.object(Path, 'read_text', movable):
            for guard in ('test_guard_no_placed_part_is_a_moving_base', 'test_guard_fixed_parts_still_stop_players_and_shots'):
                result = unittest.TestResult()
                FixedBaseTest(guard).run(result)
                self.assertTrue(result.failures or result.errors, guard + ' passed with movable parts')


if __name__ == '__main__':
    unittest.main()
