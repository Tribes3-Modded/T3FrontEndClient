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
  SetMaterial=function(self,i,m) log[#log+1]='material '..m.parent.name end,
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
local library=object({CreateDynamicMaterialInstance=function(self,mesh,parent)
 return object({parent=parent,SetScalarParameterValue=function(self,name,value)
  log[#log+1]=('param %s %.3f'):format(name,value) end})
end})
return {log=log,assets=assets,actors=actors,field=field,tick=function() clock=clock+1 end,
 env=function(descriptors) return {valid=function(o) return o~=nil and o:IsValid() end,
  report=function(text) log[#log+1]=text end,descriptors=descriptors,load=find_asset,
  find=function(name) assert(name=='BP_Deployed_ForceField_C') return actors end,
  now=function() return clock end,library=function() return library end} end,
 gs=object({GetFullName=function() return 'GameState /Game/Maps/Community/'..'@WORLD@' end}),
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
                         ['FORCE_FIELD_STYLED|style=T2|gate=T2Object77|type=defaultallslowfieldbare'])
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
        self.assertRegex(source, r'local function observe_markers\(pc,ps,gs\)\n(?: .*\n)*? style_force_fields\(gs\)\n')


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

    def test_maps_without_rows_have_none(self):
        maps = self.catalog(f'return {{format=1,map_id="{DRAFT.id}",package="{DRAFT.package}",world="{WORLD}",'
                            f'sound_set="T2"}}\n')
        self.assertIsNone(maps[DRAFT.id].force_fields)


if __name__ == '__main__':
    unittest.main()
