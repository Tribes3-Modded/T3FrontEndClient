"""Source-game force-field styles on the client (T3BackEndServer#338, docs/FORCE_FIELD_STYLES.md).

The client restyles each field the host spawned from its map's style pack, and leaves the retail shield whenever
the map has no rows, the style has no pack, an asset is missing or no row matches the field.
"""
import hashlib
from pathlib import Path
import re
import shutil
import tempfile
import unittest

from lupa.lua54 import LuaRuntime

from client_entry import write_map_definitions
from community_maps import MapDefinition

ROOT = Path(__file__).resolve().parent
DRAFT = MapDefinition('DraftT2005', 'Minotaur (T2)', 'DraftT2005', 'Arena_DraftT2005_P')
WORLD = f'{DRAFT.package}.{DRAFT.level}:'
GATE = ('{id="T2Object77",team=1,field_type="defaultallslowfieldbare",position_cm={-29080.2,43894.3,17456.0},'
        'yaw_degrees=12.6,half_size_cm={935.2,321.2}}')
PACK = '/Game/Community/ForceFieldStyleT2/'

# Fakes for the engine calls the module makes. Every call is logged so a test can see what was drawn.
FAKES = r'''
FName=function(text) return text end
local log={}
local function object(fields)
 fields=fields or {}
 fields.IsValid=function() return true end
 return fields
end
local assets={}
local function find_asset(path)
 log[#log+1]='load '..path
 if not assets[path] then error('missing '..path) end
 return assets[path]
end
local function field(x,y,owner)
 local mesh=object({SetStaticMesh=function(self,m) log[#log+1]='mesh '..m.name end,
  SetVisibility=function(self,v) log[#log+1]='visible '..tostring(v) end,
  SetMaterial=function(self,i,m) log[#log+1]='material '..m.parent.name;self.material=m end,
  GetMaterial=function(self,i) return self.material end,
  K2_SetWorldLocationAndRotation=function(self,l) log[#log+1]=('place %g %g'):format(l.X,l.Y) end,
  SetWorldScale3D=function(self,s) log[#log+1]=('scale %.2f %.2f %.2f'):format(s.X,s.Y,s.Z) end})
 local box=object({GetScaledBoxExtent=function() return {X=10,Y=935.2,Z=321.2} end,
  K2_GetComponentLocation=function() return {X=x,Y=y,Z=0} end,
  K2_GetComponentRotation=function() return {Pitch=0,Yaw=12.6,Roll=0} end})
 return object({Box=box,ForceFieldMesh=mesh,GetFullName=function() return 'BP_Deployed_ForceField_C /Game/x' end,
  GetAddress=function() return tostring(x)..','..tostring(y) end,
  K2_GetActorLocation=function() return {X=x,Y=y,Z=0} end,
  GetOwner=function() return owner and object({}) or nil end,GetInstigator=function() return nil end,
  UpdateTeamColors=function() log[#log+1]='team colours' end,
  StartForceFieldAnimIn=function() log[#log+1]='anim in' end})
end
local actors={}
local clock=0
local translucency=0.3
local collections={}
local made=0
local library=object({SetVectorParameterValue=function(self,context,collection,name,c)
 log[#log+1]=('map fade %s %s %.2f %.2f %.2f %.2f'):format(collection.name,name,c.R,c.G,c.B,c.A) end,
CreateDynamicMaterialInstance=function(self,mesh,parent)
 made=made+1
 local own='MaterialInstanceDynamic /x.MID_'..made
 return object({parent=parent,GetFullName=function() return own end,SetScalarParameterValue=function(self,name,value)
  log[#log+1]=('param %s %.3f'):format(name,value) end,
  K2_GetScalarParameterValue=function(self,name) assert(name=='Translucency') return translucency end,
  K2_GetVectorParameterValue=function(self,name) assert(name=='Colour') return {R=1,G=0.4,B=0,A=1} end})
end})
local eye={X=0,Y=0,Z=0}
local camera=object({GetCameraLocation=function() return eye end,
 SetManualCameraFade=function(self,amount,c,audio)
  log[#log+1]=('fade %.2f %.2f %.2f %.2f %s'):format(amount,c.R,c.G,c.B,tostring(audio)) end,
 StopCameraFade=function() log[#log+1]='stop fade' end})
local pc=object({PlayerCameraManager=camera,
 GetFullName=function() return 'BP_PlayerController_C /Game/Maps/Community/'..'@WORLD@'..'PersistentLevel.PC_0' end})
return {log=log,assets=assets,actors=actors,field=field,tick=function() clock=clock+1 end,pc=pc,
 collections=collections,library=library,
 look=function(x,y,z) eye.X,eye.Y,eye.Z=x,y,z end,opaque=function() translucency=1 end,
 env=function(descriptors) return {valid=function(o) return o~=nil and o:IsValid() end,
  report=function(text) log[#log+1]=text end,descriptors=descriptors,load=find_asset,
  find=function(name) assert(name=='BP_Deployed_ForceField_C') return actors end,
  object=function(path) return collections[path] end,
  now=function() return clock end,library=function() return library end} end,
 gs=object({GetFullName=function() return 'GameState /Game/Maps/Community/'..'@WORLD@' end,
  GetAddress=function() return 'gs1' end}),
 object=object}
'''


def module():
    source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
    return re.search(r'-- FORCE_FIELD_STYLES_BEGIN\n(.*?)-- FORCE_FIELD_STYLES_END', source, re.S).group(1)


class ForceFieldStyleRuntimeTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime()
        self.fakes = self.lua.execute(FAKES.replace('@WORLD@', WORLD))
        self.styles = self.lua.execute(module() + '\nreturn force_field_styles')
        self.log = self.fakes.log

    def lines(self):
        return [self.log[index] for index in range(1, len(self.log) + 1)]

    def run_with(self, row, *, pack=True, actors=((-29000, 43900),), owned=False):
        if pack:
            for name in ('MI_defaultallslowfieldbare', 'SM_ForceFieldSlab'):
                self.fakes.assets[f'{PACK}{name}.{name}'] = self.fakes.object(self.lua.table(name=name))
        for index, (x, y) in enumerate(actors, 1):
            self.fakes.actors[index] = self.fakes.field(x, y, owned)
        descriptors = self.lua.execute(f'return {{{DRAFT.id}={row}}}')
        tick = self.styles(self.fakes.env(descriptors))
        tick(self.fakes.gs)
        self.fakes.tick()
        tick(self.fakes.gs)  # A field is decided once.
        return self.lines()

    def test_a_t2_gate_is_drawn_from_the_pack(self):
        lines = self.run_with(f'{{world="{WORLD}",force_field_source="T2",force_fields={{{GATE}}}}}')
        self.assertIn('mesh SM_ForceFieldSlab', lines)
        self.assertIn('material MI_defaultallslowfieldbare', lines)
        self.assertIn('param FieldWidthM 18.704', lines)
        self.assertIn('param FieldHeightM 6.424', lines)
        self.assertIn('scale 0.06 18.70 6.42', lines)
        self.assertIn('place -29000 43900', lines)
        self.assertEqual([line for line in lines if line.startswith('FORCE_FIELD_STYLED')],
                         ['FORCE_FIELD_STYLED|style=T2|gate=T2Object77|type=defaultallslowfieldbare|kind=frames'])
        self.assertNotIn('anim in', lines)  # A styled field keeps its slab.

    def test_the_slab_takes_the_fields_tribes_2_depth(self):
        # Minotaur's All Slow field is 62 cm deep; a row without half_depth_cm keeps the thin slab.
        deep = GATE.replace('half_size_cm=', 'half_depth_cm=31.0,half_size_cm=')
        lines = self.run_with(f'{{world="{WORLD}",force_field_source="T2",force_fields={{{deep}}}}}')
        self.assertIn('scale 0.62 18.70 6.42', lines)
        for bad in ('0', '-5', '"31"', '5000'):
            with self.subTest(depth=bad):
                self.setUp()
                row = GATE.replace('half_size_cm=', f'half_depth_cm={bad},half_size_cm=')
                lines = self.run_with(f'{{world="{WORLD}",force_field_source="T2",force_fields={{{row}}}}}')
                self.assertIn('scale 0.06 18.70 6.42', lines)

    def test_a_ta_map_keeps_the_retail_shield_even_with_its_pack(self):
        # FIX(force-field-style-ta) T3BackEndServer#1246: a TA map with no force_field_types says nothing about how to
        # draw TA's graph, so it stays retail and never loads the pack, as a Starter without the 'graph' kind does.
        ta = '/Game/Community/ForceFieldStyleTA/'
        for name in ('MI_ta_team_blocker', 'SM_ForceFieldSlab'):
            self.fakes.assets[f'{ta}{name}.{name}'] = self.fakes.object(self.lua.table(name=name))
        gate = GATE.replace('defaultallslowfieldbare', 'ta_team_blocker')
        lines = self.run_with(f'{{world="{WORLD}",force_field_source="TA",force_fields={{{gate}}}}}', pack=False)
        self.assertFalse([line for line in lines if line.startswith(('FORCE_FIELD_STYLED', f'load {ta}'))], lines)
        self.assertEqual(len([line for line in lines if line.startswith('FORCE_FIELD_RETAIL_SHOWN|')]), 1)

    def test_a_ta_map_without_its_pack_stays_retail(self):
        # FIX(force-field-style-ta): without the pack too, the retail shield, and no missing-asset noise.
        gate = GATE.replace('defaultallslowfieldbare', 'ta_team_blocker')
        lines = self.run_with(f'{{world="{WORLD}",force_field_source="TA",force_fields={{{gate}}}}}', pack=False)
        self.assertFalse([line for line in lines if line.startswith('FORCE_FIELD_STYLE_MISSING')], lines)
        self.assertEqual(len([line for line in lines if line.startswith('FORCE_FIELD_RETAIL_SHOWN|')]), 1)

    TA_ROOT = '/Game/Community/ForceFieldStyleTA/'
    TA_GATE = GATE.replace('defaultallslowfieldbare', 'trteamblockerstaticmeshactor')
    VIEWER = 'viewer_parameter={name="bBlocker",own_team=0,other_team=1,default=0,set_on="local_spawn"}'

    def ta_tick(self, types=None, gates=None):
        for name in ('MI_trteamblockerstaticmeshactor', 'SM_ForceFieldSlab'):
            self.fakes.assets[f'{self.TA_ROOT}{name}.{name}'] = self.fakes.object(self.lua.table(name=name))
        types = types or f'{{trteamblockerstaticmeshactor={{material_kind="graph",uv="unit",{self.VIEWER}}}}}'
        self.fakes.actors[1] = self.ta_field()
        row = (f'{{world="{WORLD}",force_field_source="TA",force_fields={{{gates or self.TA_GATE}}},'
               f'force_field_types={types}}}')
        return self.styles(self.fakes.env(self.lua.execute(f'return {{{DRAFT.id}={row}}}')))

    def spawn(self, address, team):
        pc = self.fakes.pc
        pc.Pawn = self.fakes.object(self.lua.table(GetAddress=self.lua.eval(f'function() return "{address}" end')))
        pc.PlayerState = self.fakes.object(self.lua.table(r_TeamId=team))

    def ta_field(self, team=1, pitch=0, yaw=12.6, roll=0, height=321.2, owner=False):
        # As in the host's powered_shields.create, the actor is below the box along the field's own up axis.
        from math import cos, radians, sin
        p, y, r = map(radians, (pitch, yaw, roll))
        up = (-cos(y)*sin(p)*cos(r) - sin(y)*sin(r), -sin(y)*sin(p)*cos(r) + cos(y)*sin(r), cos(p)*cos(r))
        centre = (-29080.2, 43894.3, 17456)
        box = tuple(a + (height - 321.2)*b for a, b in zip(centre, up))
        root = tuple(a - 143*height/160*b for a, b in zip(box, up))
        actor = self.fakes.field(*root[:2], owner)
        self.lua.execute("""
          local actor, team, pitch, yaw, roll, height, x, y, z, root_z = ...
          actor.GetTeamId=function() return team end
          local position=actor:K2_GetActorLocation()
          position.Z=root_z
          actor.K2_GetActorLocation=function() return position end
          actor.Box.K2_GetComponentLocation=function() return {X=x,Y=y,Z=z} end
          actor.Box.K2_GetComponentRotation=function() return {Pitch=pitch,Yaw=yaw,Roll=roll} end
          actor.Box.GetScaledBoxExtent=function() return {X=10,Y=935.2,Z=height} end
        """, actor, team, pitch, yaw, roll, height, *box, root[2])
        return actor

    def test_ta_tilted_fields_follow_the_viewer_at_spawn_and_on_the_next_team(self):
        for pitch, roll, height in ((0, -39.4, 321.2), (48, 0, 321.2), (33, -39.4, 160.6)):
            with self.subTest(pitch=pitch, roll=roll, height=height):
                self.setUp()
                tilted = self.TA_GATE[:-1] + f',pitch_degrees={pitch},roll_degrees={roll}}}'
                tick = self.ta_tick(gates=tilted)
                actor = self.ta_field(pitch=pitch, roll=roll, height=height)
                self.fakes.actors[1] = actor
                self.spawn('first', 2)
                tick(self.fakes.gs, self.fakes.pc)
                self.spawn('second', 1)
                self.fakes.tick()
                tick(self.fakes.gs, self.fakes.pc)
                self.assertEqual([s for s in self.lines() if s.startswith('param bBlocker')],
                                 ['param bBlocker 1.000', 'param bBlocker 0.000'])
                self.assertEqual(self.lines().count('material MI_trteamblockerstaticmeshactor'), 1)

    def test_ta_fields_ignore_another_gate_at_the_actor_root_or_on_the_floor_above(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                self.setUp()
                gate = self.TA_GATE[:-1] + ',roll_degrees=-39.4}'
                actor = self.ta_field(roll=-39.4)
                root = actor.K2_GetActorLocation()
                other = gate.replace('T2Object77', 'nearby').replace('team=1', 'team=2')
                rows = [other.replace('-29080.2,43894.3', f'{root.X},{root.Y}'),
                        gate.replace('T2Object77', 'above').replace('17456.0', '18456.0'),
                        gate.replace('T2Object77', 'upright').replace('-39.4', '0'), gate]
                tick = self.ta_tick(gates=','.join(rows[::-1] if reverse else rows))
                self.fakes.actors[1] = actor
                self.spawn('first', 1)
                tick(self.fakes.gs, self.fakes.pc)
                self.assertIn('param bBlocker 0.000', self.lines())
                self.assertIn('FORCE_FIELD_STYLED|style=TA|gate=T2Object77|type=trteamblockerstaticmeshactor|kind=graph',
                              self.lines())

    def test_late_ta_field_data_recovers_once_without_repeating_the_retail_animation(self):
        for case in ('team', 'scale', 'read', 'mesh'):
            with self.subTest(case=case):
                self.setUp()
                tick = self.ta_tick(gates=self.TA_GATE[:-1] + ',roll_degrees=-39.4}')
                self.spawn('first', 2)
                actor = self.ta_field(roll=-39.4)
                self.fakes.actors[1] = actor
                team, size, mesh = actor.GetTeamId, actor.Box.GetScaledBoxExtent, actor.ForceFieldMesh
                if case == 'team':
                    actor.GetTeamId = self.lua.eval('function() return 0 end')
                elif case == 'scale':
                    actor.Box.GetScaledBoxExtent = self.lua.eval('function() return {X=10,Y=200,Z=160} end')
                elif case == 'read':
                    actor.GetTeamId = self.lua.eval("function() error('not ready') end")
                else:
                    actor.ForceFieldMesh = None
                for _ in range(4):
                    tick(self.fakes.gs, self.fakes.pc)
                    self.fakes.tick()
                self.assertEqual(self.lines().count('anim in'), 1)
                self.assertFalse(any(s.startswith('param ') for s in self.lines()))
                actor.GetTeamId, actor.Box.GetScaledBoxExtent, actor.ForceFieldMesh = team, size, mesh
                for _ in range(3):
                    tick(self.fakes.gs, self.fakes.pc)
                    self.fakes.tick()
                self.spawn('second', 1)
                tick(self.fakes.gs, self.fakes.pc)
                self.assertEqual(self.lines().count('anim in'), 1)
                self.assertEqual(self.lines().count('material MI_trteamblockerstaticmeshactor'), 1)
                self.assertEqual([s for s in self.lines() if s.startswith('param bBlocker')],
                                 ['param bBlocker 1.000', 'param bBlocker 0.000'])

    def test_late_ta_field_disappearance_clears_the_pending_match(self):
        tick = self.ta_tick()
        actor = self.ta_field(team=0)
        self.fakes.actors[1] = actor
        tick(self.fakes.gs, self.fakes.pc)
        self.fakes.actors[1] = None
        self.fakes.tick()
        tick(self.fakes.gs, self.fakes.pc)
        replacement = self.ta_field(team=0)
        self.fakes.actors[1] = replacement
        self.fakes.tick()
        tick(self.fakes.gs, self.fakes.pc)
        self.assertEqual(self.lines().count('anim in'), 2)
        replacement.GetTeamId = self.lua.eval('function() return 1 end')
        self.fakes.tick()
        tick(self.fakes.gs, self.fakes.pc)
        self.assertEqual(self.lines().count('material MI_trteamblockerstaticmeshactor'), 1)

    def test_ta_fields_leave_unmatched_or_ambiguous_actors_retail(self):
        for case, changes in (('rotation', dict(roll=8)), ('team', dict(team=2)), ('size', dict(height=300)),
                              ('owner', dict(owner=True)), ('above', {}), ('duplicate', {})):
            with self.subTest(case=case):
                self.setUp()
                gates = self.TA_GATE
                if case == 'above':
                    gates = gates.replace('17456.0', '18456.0')
                if case == 'duplicate':
                    gates += ',' + gates.replace('T2Object77', 'other')
                tick = self.ta_tick(gates=gates)
                self.fakes.actors[1] = self.ta_field(**changes)
                tick(self.fakes.gs, self.fakes.pc)
                self.assertFalse([line for line in self.lines() if line.startswith(('load ', 'param ', 'mesh ',
                                                                                 'FORCE_FIELD_STYLES_UNAVAILABLE'))])
                if case != 'owner':
                    self.assertIn('anim in', self.lines())

    def test_a_ta_graph_field_is_drawn_with_unit_uv_and_the_viewer_default(self):
        # FIX(force-field-graph-kind) T3BackEndServer#1246: TA's own graph on the slab; no frame sizing (unit UV).
        # FIX(force-field-viewer-parameter): before any local spawn the field shows the default (TA's cyan, 0).
        tick = self.ta_tick()
        tick(self.fakes.gs, self.fakes.pc)
        lines = self.lines()
        self.assertIn('material MI_trteamblockerstaticmeshactor', lines)
        self.assertIn('param bBlocker 0.000', lines)
        self.assertFalse([line for line in lines if line.startswith(('param FieldWidthM', 'param FieldHeightM'))], lines)
        self.assertEqual([line for line in lines if line.startswith('FORCE_FIELD_STYLED')],
                         ['FORCE_FIELD_STYLED|style=TA|gate=T2Object77|type=trteamblockerstaticmeshactor|kind=graph'])

    def test_the_viewer_parameter_follows_each_local_spawn(self):
        # FIX(force-field-viewer-parameter): as TA's ClientRestart: set on each local spawn, kept otherwise.
        tick = self.ta_tick()
        self.spawn('pawn1', 2)  # the other team's field (the gate is team 1): red
        tick(self.fakes.gs, self.fakes.pc)
        self.assertEqual([line for line in self.lines() if line.startswith('param bBlocker')], ['param bBlocker 1.000'])
        start = len(self.lines())
        self.fakes.pc.PlayerState = self.fakes.object(self.lua.table(r_TeamId=1))  # team switch, same pawn: no change
        self.fakes.tick(); tick(self.fakes.gs, self.fakes.pc)
        self.assertEqual([line for line in self.lines()[start:] if line.startswith('param')], [])
        self.spawn('pawn2', 1)  # the next spawn on the new team: the own team's field, cyan
        self.fakes.tick(); tick(self.fakes.gs, self.fakes.pc)
        self.assertEqual([line for line in self.lines()[start:] if line.startswith('param')], ['param bBlocker 0.000'])
        start = len(self.lines())
        self.fakes.pc.Pawn = None  # dead or spectating: keep the last value
        self.fakes.tick(); tick(self.fakes.gs, self.fakes.pc)
        self.spawn('spectator', 255)  # a spectator pawn has no team: keep it too
        self.fakes.tick(); tick(self.fakes.gs, self.fakes.pc)
        self.assertEqual([line for line in self.lines()[start:] if line.startswith('param')], [])

    def test_a_field_drawn_after_a_spawn_takes_that_spawns_value(self):
        # FIX(force-field-viewer-parameter): a field that comes up later (power back) shows what the last spawn set.
        tick = self.ta_tick()
        self.spawn('pawn1', 2)
        tick(self.fakes.gs, self.fakes.pc)
        self.fakes.actors[2] = self.ta_field()  # the same gate, a new actor
        self.fakes.actors[2].GetAddress = self.lua.eval('function() return 2 end')
        self.fakes.tick(); tick(self.fakes.gs, self.fakes.pc)
        self.assertEqual([line for line in self.lines() if line.startswith('param bBlocker')],
                         ['param bBlocker 1.000', 'param bBlocker 1.000'])

    def test_a_pawn_whose_team_comes_late_still_sets_the_fields(self):
        # FIX(force-field-viewer-late-team): the pawn arrives before its team; the team a tick later still counts.
        tick = self.ta_tick()
        self.spawn('pawn1', 0)
        tick(self.fakes.gs, self.fakes.pc)
        self.fakes.pc.PlayerState = self.fakes.object(self.lua.table(r_TeamId=2))
        self.fakes.tick(); tick(self.fakes.gs, self.fakes.pc)
        self.assertEqual([line for line in self.lines() if line.startswith('param bBlocker')],
                         ['param bBlocker 0.000', 'param bBlocker 1.000'])

    def test_no_material_is_kept_across_a_map_or_a_replaced_one(self):
        # FIX(force-field-viewer-no-kept-material) T3BackEndServer#1248: in the next map, an object at the same
        # address and name as an old field is never written, and a field whose material is no longer the drawn one
        # (another object in its place) is left alone.
        tick = self.ta_tick()
        tick(self.fakes.gs, self.fakes.pc)
        stranger = self.lua.execute('''
          local log=...
          return {IsValid=function() return true end,GetFullName=function() return 'MaterialInstanceDynamic /x.MID_1' end,
                  SetScalarParameterValue=function(self,n,v) log[#log+1]='stranger '..n end}''', self.log)
        self.fakes.actors[1].ForceFieldMesh.material = stranger  # the same name, now another object: stand-in
        new_gs = self.fakes.object(self.lua.table(GetFullName=self.fakes.gs.GetFullName,
                                                  GetAddress=self.lua.eval('function() return "gs2" end')))
        self.spawn('pawn1', 2)
        self.fakes.tick(); tick(new_gs, self.fakes.pc)  # the spawn in the next map, before its first poll
        self.assertFalse([line for line in self.lines() if line.startswith('stranger')], self.lines())
        # Within a map: the field's mesh now carries a material other than the one drawn: never written.
        tick = self.ta_tick()
        tick(self.fakes.gs, self.fakes.pc)
        other = self.lua.execute('''
          local log=...
          return {IsValid=function() return true end,GetFullName=function() return 'MaterialInstanceDynamic /x.Other' end,
                  SetScalarParameterValue=function(self,n,v) log[#log+1]='other '..n end}''', self.log)
        self.fakes.actors[1].ForceFieldMesh.material = other
        self.spawn('pawn9', 2)
        self.fakes.tick(); tick(self.fakes.gs, self.fakes.pc)
        self.assertFalse([line for line in self.lines() if line.startswith('other')], self.lines())

    def test_a_kind_this_starter_does_not_know_keeps_the_retail_shield(self):
        # FIX(force-field-graph-kind): an unknown kind, uv or viewer key, or a type with no entry: retail, nothing loaded.
        bad = {
            'kind': '{trteamblockerstaticmeshactor={material_kind="shader",uv="unit"}}',
            'uv': '{trteamblockerstaticmeshactor={material_kind="graph",uv="world"}}',
            'viewer key': ('{trteamblockerstaticmeshactor={material_kind="graph",uv="unit",viewer_parameter={name="bBlocker",'
                           'own_team=0,other_team=1,default=0,set_on="local_spawn",fade=1}}}'),
            'viewer set_on': ('{trteamblockerstaticmeshactor={material_kind="graph",uv="unit",viewer_parameter={name="bBlocker",'
                              'own_team=0,other_team=1,default=0,set_on="tick"}}}'),
            'no entry': '{othertype={material_kind="graph",uv="unit"}}',
        }
        for name, types in bad.items():
            with self.subTest(name):
                self.setUp()
                tick = self.ta_tick(types)
                tick(self.fakes.gs, self.fakes.pc)
                lines = self.lines()
                self.assertFalse([line for line in lines if line.startswith(('FORCE_FIELD_STYLED', 'load', 'param'))],
                                 lines)
                self.assertEqual(len([line for line in lines if line.startswith('FORCE_FIELD_RETAIL_SHOWN|')]), 1)

    def test_a_t2_map_with_types_draws_frames_as_before(self):
        # FIX(force-field-graph-kind): T2 said out loud in force_field_types draws exactly as without the table.
        row = (f'{{world="{WORLD}",force_field_source="T2",force_fields={{{GATE}}},'
               'force_field_types={defaultallslowfieldbare={material_kind="frames"}}}')
        with_types = self.run_with(row)
        self.setUp()
        without = self.run_with(f'{{world="{WORLD}",force_field_source="T2",force_fields={{{GATE}}}}}')
        self.assertEqual(with_types, without)
        self.assertIn('param FieldWidthM 18.704', without)

    def test_the_retail_line_names_how_far_the_field_is_stretched(self):
        # FIX(force-field-retail-scale) T3BackEndServer#1246: Bella Omega's 63 x 23 m field is the stock one x15.85 x7.06.
        self.fakes.actors[1] = self.fakes.field(-29000, 43900, False)
        self.lua.execute('return function(a) a.GetActorScale3D=function() return {X=1,Y=15.85,Z=7.06} end end')(
            self.fakes.actors[1])
        descriptors = self.lua.execute(f'return {{{DRAFT.id}={{world="{WORLD}",sound_set="TA"}}}}')
        self.styles(self.fakes.env(descriptors))(self.fakes.gs)
        shown = [line for line in self.lines() if line.startswith('FORCE_FIELD_RETAIL_SHOWN|')]
        self.assertEqual(len(shown), 1)
        self.assertTrue(shown[0].endswith('|scale=1.00,15.85,7.06'), shown)

    def test_the_retail_shield_stays_without_rows_style_pack_or_match(self):
        cases = {
            'no rows': (f'{{world="{WORLD}",sound_set="T2"}}', {}),
            'T3 map': (f'{{world="{WORLD}",force_field_source="T3",force_fields={{{GATE}}}}}', {}),
            'no pack': (f'{{world="{WORLD}",force_field_source="T2",force_fields={{{GATE}}}}}', dict(pack=False)),
            'too far': (f'{{world="{WORLD}",force_field_source="T2",force_fields={{{GATE}}}}}',
                        dict(actors=((-28900, 43900),))),
            'bad type': (f'{{world="{WORLD}",force_field_source="T2",force_fields={{'
                         + GATE.replace('defaultallslowfieldbare', '../x') + '}}', {}),
        }
        for name, (row, options) in cases.items():
            with self.subTest(name):
                self.setUp()
                lines = self.run_with(row, **options)
                self.assertFalse([line for line in lines if line.startswith(('mesh', 'material', 'FORCE_FIELD_STYLED',
                                                                             'FORCE_FIELD_STYLES_UNAVAILABLE'))],
                                 lines)
                # The host's gate gets its retail look here, once (the host's calls never reach a client).
                self.assertEqual([line for line in lines if line in ('team colours', 'anim in', 'visible true')],
                                 ['team colours', 'anim in', 'visible true'])
                self.assertEqual(len([line for line in lines if line.startswith('FORCE_FIELD_RETAIL_SHOWN|')]), 1)
        self.setUp()
        missing = self.run_with(f'{{world="{WORLD}",force_field_source="T2",force_fields={{{GATE}}}}}', pack=False)
        self.assertEqual(missing.count(f'FORCE_FIELD_STYLE_MISSING|asset={PACK}MI_defaultallslowfieldbare.'
                                       'MI_defaultallslowfieldbare'), 1)

    def inside_run(self):
        deep = GATE.replace('half_size_cm=', 'half_depth_cm=31.0,half_size_cm=')
        row = f'{{world="{WORLD}",force_field_source="T2",force_fields={{{deep}}}}}'
        for name in ('MI_defaultallslowfieldbare', 'SM_ForceFieldSlab'):
            self.fakes.assets[f'{PACK}{name}.{name}'] = self.fakes.object(self.lua.table(name=name))
        self.fakes.actors[1] = self.fakes.field(-29000, 43900, False)
        tick = self.styles(self.fakes.env(self.lua.execute(f'return {{{DRAFT.id}={row}}}')))
        tick(self.fakes.gs, self.fakes.pc)  # Styles the field; the camera is far away.
        return tick, len(self.lines())

    def test_inside_a_field_the_whole_view_takes_its_tint(self):
        # From inside, the slab's ends and floor are behind walls, so it read as two panes (DeadManWalking, Dec 8).
        tick, start = self.inside_run()
        self.fakes.look(-29080.2 + 20, 43894.3, 17456.0 + 300)  # Inside: 20 cm across, near the top.
        tick(self.fakes.gs, self.fakes.pc)
        tick(self.fakes.gs, self.fakes.pc)  # Still inside: nothing more.
        self.fakes.look(-29080.2 + 60, 43894.3, 17456.0)  # 60 cm across: outside the 31 cm half depth.
        tick(self.fakes.gs, self.fakes.pc)
        self.assertEqual(self.lines()[start:], ['fade 0.30 1.00 0.40 0.00 false', 'visible false',
                                                'FORCE_FIELD_INSIDE|gate=T2Object77', 'visible true', 'stop fade'])

    def test_inside_a_tilted_field_is_measured_in_its_own_frame(self):
        # FIX(force-field-style-tilted-inside) T3BackEndServer#1246: Bella Omega's TA fields are rolled -39.4 degrees.
        # A point inside the tilted box (900 cm along it) reads outside on yaw alone, and a point above its top (330 cm
        # up) reads inside on yaw alone; the field's own frame gets both right.
        import math

        def world(across, along, up, pitch=0.0, yaw=12.6, roll=-39.4):
            p, y, r = (math.radians(v) * .5 for v in (pitch, yaw, roll))
            sp, cp, sy, cy, sr, cr = math.sin(p), math.cos(p), math.sin(y), math.cos(y), math.sin(r), math.cos(r)
            qx, qy, qz, qw = (cr*sp*sy - sr*cp*cy, -cr*sp*cy - sr*cp*sy, cr*cp*sy - sr*sp*cy, cr*cp*cy + sr*sp*sy)
            v = (across, along, up)
            tx, ty, tz = 2*(qy*v[2] - qz*v[1]), 2*(qz*v[0] - qx*v[2]), 2*(qx*v[1] - qy*v[0])
            d = (v[0] + qw*tx + qy*tz - qz*ty, v[1] + qw*ty + qz*tx - qx*tz, v[2] + qw*tz + qx*ty - qy*tx)
            return -29080.2 + d[0], 43894.3 + d[1], 17456.0 + d[2]

        tilted = GATE.replace('half_size_cm=', 'half_depth_cm=31.0,roll_degrees=-39.4,half_size_cm=')
        row = f'{{world="{WORLD}",force_field_source="T2",force_fields={{{tilted}}}}}'
        for name in ('MI_defaultallslowfieldbare', 'SM_ForceFieldSlab'):
            self.fakes.assets[f'{PACK}{name}.{name}'] = self.fakes.object(self.lua.table(name=name))
        self.fakes.actors[1] = self.fakes.field(-29000, 43900, False)
        tick = self.styles(self.fakes.env(self.lua.execute(f'return {{{DRAFT.id}={row}}}')))
        tick(self.fakes.gs, self.fakes.pc)
        start = len(self.lines())
        self.fakes.look(*world(20, 900, 0))  # Inside, far along the tilted field.
        tick(self.fakes.gs, self.fakes.pc)
        self.fakes.look(*world(20, 0, 330))  # Above its top: outside.
        tick(self.fakes.gs, self.fakes.pc)
        self.assertEqual(self.lines()[start:], ['fade 0.30 1.00 0.40 0.00 false', 'visible false',
                                                'FORCE_FIELD_INSIDE|gate=T2Object77', 'visible true', 'stop fade'])

    def test_a_map_that_draws_its_own_picture_gets_the_tint_too(self):
        # An Ascend map's material stands in for Unreal's tonemapper, which is where Unreal mixes a camera fade
        # in. The map carries a collection its material reads; the client sets the same colour and amount there.
        path = f'/Game/Community/{DRAFT.id}/Environment/MPC_ViewFade.MPC_ViewFade'
        self.fakes.collections[path] = self.fakes.object(self.lua.table(name='MPC_ViewFade'))
        tick, start = self.inside_run()
        self.fakes.look(-29080.2 + 20, 43894.3, 17456.0 + 300)
        tick(self.fakes.gs, self.fakes.pc)
        tick(self.fakes.gs, self.fakes.pc)
        self.fakes.look(-29080.2 + 60, 43894.3, 17456.0)
        tick(self.fakes.gs, self.fakes.pc)
        self.assertEqual(self.lines()[start:], [
            'fade 0.30 1.00 0.40 0.00 false', 'map fade MPC_ViewFade ViewFade 1.00 0.40 0.00 0.30', 'visible false',
            'FORCE_FIELD_INSIDE|gate=T2Object77', 'visible true', 'stop fade',
            'map fade MPC_ViewFade ViewFade 0.00 0.00 0.00 0.00'])

    def test_a_map_fade_failure_is_reported_once_and_the_tint_goes_on(self):
        path = f'/Game/Community/{DRAFT.id}/Environment/MPC_ViewFade.MPC_ViewFade'
        self.fakes.collections[path] = self.fakes.object(self.lua.table(name='MPC_ViewFade'))
        self.lua.execute('return function(l) l.SetVectorParameterValue=function() error("no collection") end end')(
            self.fakes.library)
        tick, start = self.inside_run()
        for x in (20, 60, 20, 60):
            self.fakes.look(-29080.2 + x, 43894.3, 17456.0)
            tick(self.fakes.gs, self.fakes.pc)
        lines = self.lines()[start:]
        self.assertEqual(len([line for line in lines if line.startswith('FORCE_FIELD_MAP_FADE_FAILED|')]), 1, lines)
        self.assertEqual(len([line for line in lines if line.startswith('fade ')]), 2, lines)
        self.assertEqual(lines.count('stop fade'), 2, lines)
        self.assertFalse([line for line in lines if line.startswith('FORCE_FIELD_INSIDE_TINT_FAILED')], lines)

    def test_an_opaque_field_never_tints_the_view(self):
        self.fakes.opaque()
        tick, start = self.inside_run()
        self.fakes.look(-29080.2, 43894.3, 17456.0)
        tick(self.fakes.gs, self.fakes.pc)
        self.assertFalse([line for line in self.lines()[start:] if 'fade' in line or 'INSIDE' in line])

    def test_a_tint_failure_is_reported_once_and_styling_goes_on(self):
        tick, start = self.inside_run()
        self.lua.execute('return function(pc) pc.PlayerCameraManager.SetManualCameraFade=function() error("no fade") end end')(
            self.fakes.pc)
        self.fakes.look(-29080.2, 43894.3, 17456.0)
        tick(self.fakes.gs, self.fakes.pc)
        tick(self.fakes.gs, self.fakes.pc)
        lines = self.lines()[start:]
        self.assertEqual(len([line for line in lines if line.startswith('FORCE_FIELD_INSIDE_TINT_FAILED|')]), 1, lines)
        self.assertNotIn('visible false', lines)  # The slab stays when the tint can't replace it.
        self.assertFalse([line for line in lines if line.startswith('FORCE_FIELD_STYLES_UNAVAILABLE')], lines)

    def test_a_players_deployed_field_is_left_alone(self):
        lines = self.run_with(f'{{world="{WORLD}",sound_set="T2"}}', owned=True)
        self.assertFalse([line for line in lines if line in ('team colours', 'anim in') or 'RETAIL' in line], lines)

    def test_a_retail_failure_is_reported_and_does_not_stop_styling(self):
        self.fakes.actors[1] = self.fakes.field(-29000, 43900, False)
        self.lua.execute('return function(a) a.StartForceFieldAnimIn=function() error("no anim") end end')(
            self.fakes.actors[1])
        descriptors = self.lua.execute(f'return {{{DRAFT.id}={{world="{WORLD}",sound_set="T2"}}}}')
        tick = self.styles(self.fakes.env(descriptors))
        tick(self.fakes.gs)
        lines = self.lines()
        self.assertTrue([line for line in lines if line.startswith('FORCE_FIELD_RETAIL_FAILED|')], lines)
        self.assertFalse([line for line in lines if line.startswith('FORCE_FIELD_STYLES_UNAVAILABLE')], lines)

    def test_it_runs_every_tick_from_observe_markers(self):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn('-- T3_FORCE_FIELD_STYLES_V1', source)
        self.assertRegex(source, r'local function observe_markers\(pc,ps,gs\)\n(?: .*\n)*? +style_force_fields\(gs,pc\)\n')


class ForceFieldStyleCatalogTest(unittest.TestCase):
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

    def test_the_map_rows_reach_the_client(self):
        maps = self.catalog(f'return {{format=1,map_id="{DRAFT.id}",package="{DRAFT.package}",world="{WORLD}",'
                            f'force_field_source="T2",force_fields={{{GATE}}}}}\n')
        self.assertEqual(maps[DRAFT.id].force_field_source, 'T2')
        self.assertEqual(maps[DRAFT.id].force_fields[1].field_type, 'defaultallslowfieldbare')

    def test_the_map_field_types_reach_the_client(self):
        # FIX(force-field-graph-kind) T3BackEndServer#1246: how each type is drawn rides beside the rows.
        gate = GATE.replace('defaultallslowfieldbare', 'trteamblockerstaticmeshactor')
        maps = self.catalog(f'return {{format=1,map_id="{DRAFT.id}",package="{DRAFT.package}",world="{WORLD}",'
                            f'force_field_source="TA",force_fields={{{gate}}},'
                            'force_field_types={trteamblockerstaticmeshactor={material_kind="graph",uv="unit"}}}\n')
        self.assertEqual(maps[DRAFT.id].force_field_types.trteamblockerstaticmeshactor.material_kind, 'graph')

    def test_maps_without_rows_have_none(self):
        maps = self.catalog(f'return {{format=1,map_id="{DRAFT.id}",package="{DRAFT.package}",world="{WORLD}",'
                            f'sound_set="T2"}}\n')
        self.assertIsNone(maps[DRAFT.id].force_fields)


if __name__ == '__main__':
    unittest.main()
