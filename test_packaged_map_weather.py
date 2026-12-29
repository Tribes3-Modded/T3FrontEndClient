from base64 import b64decode
import hashlib
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

from lupa.lua54 import LuaRuntime

from client_entry import weather_runtime_path, write_map_definitions
from community_maps import BY_ID, MapDefinition


ROOT = Path(__file__).resolve().parent
KATA = MapDefinition('KatabaticT22026', 'Kata', 'KatabaticT2', 'Arena_KatabaticT2_2026_P')
# A bundled retail map beside the packaged one: nothing of the adapter reaches it (#978 retired the bundled
# weather maps this used to be).
BLIZZARD = BY_ID['Raindance']
DESCRIPTOR = '''
return {descriptor=function(row)
 row.weather={kind="snow",density=.5,speed=325,color={.2,.4,1},wind={125,-60},
              actors={{actor="Snow00",index=0},{actor="Snow01",index=1}}}
 row.objectives={server_only=true}
 return row
end}
'''


class PackagedMapWeatherTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.run = self.root / 'run'
        self.run.mkdir()
        (self.root / 'lua').mkdir()
        shutil.copyfile(ROOT / 'lua/community_maps.lua', self.root / 'lua/community_maps.lua')
        self.lua = LuaRuntime()
        self.definitions = {item.id: item for item in (KATA, BLIZZARD)}

    def add_adapter(self, source, definition=KATA):
        name = f'lua/{definition.id}/objectives.lua'
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        raw = source.encode()
        path.write_bytes(raw)
        return dict(path=name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())

    def catalog(self, rows, public=False):
        file = write_map_definitions(self.root, self.run, self.definitions, KATA, {'files': rows}, public=public)
        return self.lua.execute(file.read_text(encoding='utf-8'))

    def test_verified_adapter_passes_authored_liquids_to_the_selected_map(self):
        world = f'{KATA.package}.{KATA.level}:'
        adapter = self.add_adapter(f'''
return {{format=1,map_id="{KATA.id}",package="{KATA.package}",world="{world}",
         liquids={{{{id="River",liquid_type="river_water"}}}},
         liquid_profile_packs={{{{format=1,profiles={{river_water={{minimum=10}}}}}}}}}}
''')
        maps = self.catalog([adapter], public=True)
        self.assertEqual(maps[KATA.id].liquids[1].id, 'River')
        self.assertEqual(maps[KATA.id].liquid_profile_packs[1].profiles.river_water.minimum, 10)
        self.assertIsNone(maps[BLIZZARD.id].liquids)

    def test_weather_off_hides_only_safe_authored_meshes_and_fog_in_selected_world(self):
        adapter = self.add_adapter(DESCRIPTOR)
        path = write_map_definitions(self.root, self.run, self.definitions, KATA,
                                     {'files': [adapter]}, weather_off=True)
        maps = self.lua.execute(path.read_text(encoding='utf-8'))
        self.assertIs(maps[KATA.id].weather_off, True)
        self.assertIsNone(maps[BLIZZARD.id].weather_off)
        self.lua.globals().maps = maps
        self.lua.globals().runtime = (ROOT / 'lua/weather.lua').as_posix()
        self.lua.execute('''
          local row=maps.KatabaticT22026
          local world={GetAddress=function()return 1 end}
          local other={GetAddress=function()return 2 end}
          local pc={GetWorld=function()return world end,IsLocalPlayerController=function()return true end}
          local gs={GetWorld=pc.GetWorld,HasAuthority=function()return false end,
                    GetFullName=function()return row.world.."PersistentLevel.State" end}
          local function fog(owner)
            return {GetWorld=function()return owner end,
                    Component={SetVisibility=function(self,visible,propagate)
                       assert(not propagate);self.visible=visible
                    end}}
          end
          local function mesh(owner, name, replicated, collision)
            return {GetWorld=function()return owner end,bReplicates=replicated,
                    GetFullName=function()return "StaticMeshActor "..row.world.."PersistentLevel."..name end,
                    StaticMeshComponent={GetCollisionEnabled=function()return collision end},
                    SetActorHiddenInGame=function(self,hidden)self.hidden=hidden end}
          end
          local fogs={fog(world),fog(other)}
          local meshes={mesh(world,"Snow00",false,0),mesh(world,"Snow01",false,0),
                        mesh(other,"Snow00",false,0),mesh(world,"Terrain",false,0),
                        mesh(world,"Snow00",true,0),mesh(world,"Snow01",false,1)}
          function FindAllOf(kind)
            if kind=="ExponentialHeightFog" then return fogs end
            assert(kind=="StaticMeshActor")
            return meshes
          end
          local reports={}
          local config=assert(loadfile(runtime))()({descriptors=maps,valid=function(x)return x~=nil end,
                     scope=function()error("weather motion should not start")end,
                     report=function(line)reports[#reports+1]=line end})
          config(gs,pc)
          config(gs,pc)
          assert(fogs[1].Component.visible==false and fogs[2].Component.visible==nil)
          assert(meshes[1].hidden and meshes[2].hidden)
          for i=3,#meshes do assert(meshes[i].hidden==nil) end
          assert(#reports==1 and reports[1]=="WEATHER_OFF_READY|map="..row.name.."|fog=1|groups=2")
        ''')

    def test_private_and_public_catalogs_use_the_packaged_descriptor(self):
        row = self.add_adapter(DESCRIPTOR)
        for public in (False, True):
            with self.subTest(public=public):
                self.run = self.root / str(public)
                self.run.mkdir()
                maps = self.catalog([row], public=public)
                kata = maps[KATA.id]
                self.assertEqual(kata.weather.kind, 'snow')
                self.assertEqual(kata.weather.density, .5)
                self.assertEqual(kata.weather.speed, 325)
                self.assertEqual(kata.weather.color[3], 1)
                self.assertIsNone(kata.objectives)
                self.assertIsNone(maps[BLIZZARD.id].weather)

    def test_replaced_community_world_reaches_the_private_and_public_runtime(self):
        name = 'Stonehenge'
        selected = MapDefinition(name, name, 'StonehengeNew', 'Arena_Stonehenge_New_P')
        world = f'{selected.package}.{selected.level}:'
        row = self.add_adapter(DESCRIPTOR, selected)
        for public in (False, True):
            with self.subTest(public=public):
                self.run = self.root / f'replacement-{public}'
                self.run.mkdir()
                path = write_map_definitions(self.root, self.run, {name: selected}, selected,
                                             {'files': [row]}, public=public)
                data = self.lua.execute(path.read_text(encoding='utf-8'))[name]
                self.assertEqual(data.package, selected.package)
                self.assertEqual(data.world, world)
                self.assertEqual(data.weather.kind, 'snow')

    def test_minimap_config_loads_verified_png_and_falls_back_when_it_changes(self):
        png = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jX2sAAAAASUVORK5CYII=')
        picture = {'path':f'lua/{KATA.id}/map.png','bytes':len(png),'sha256':hashlib.sha256(png).hexdigest()}
        config = {'settings':{'center':[12,-24],'image':'map.png','image_bounds':[[0,0],[100,200]]},'image':picture}
        (self.run/'minimap.png').write_bytes(png)
        entry = write_map_definitions(self.root, self.run, self.definitions, KATA, {'files':[]}, minimap=config)
        settings = self.lua.execute(entry.read_text(encoding='utf-8'))[KATA.id].minimap
        self.assertEqual(settings.image_file, (self.run/'minimap.png').as_posix())
        self.assertEqual(settings.image_bounds[2][2], 200)
        self.run = self.root/'changed'
        self.run.mkdir()
        (self.run/'minimap.png').write_bytes(b'X'+png[1:])
        entry = write_map_definitions(self.root, self.run, self.definitions, KATA, {'files':[]}, minimap=config)
        settings = self.lua.execute(entry.read_text(encoding='utf-8'))[KATA.id].minimap
        self.assertIsNone(settings.image_file)
        self.assertIsNone(settings.image_bounds)
        self.assertEqual((settings.center[1],settings.center[2]), (12,-24))

    def test_minimap_option_uses_the_same_verified_descriptors(self):
        for public in (False, True):
            with self.subTest(public=public):
                self.run = self.root / str(public)
                self.run.mkdir()
                if public:
                    source = f'''return {{format=1,map_id={KATA.id!r},package={KATA.package!r},
                      world={(KATA.package + '.' + KATA.level + ':')!r},
                      layout={{radars_per_team=0}},hide_minimap=true}}'''
                else:
                    source = '''return {descriptor=function(row)
                      row.base_layout={radars_per_team=0};row.hide_minimap=true;return row end}'''
                maps = self.catalog([self.add_adapter(source)], public=public)
                self.assertEqual(maps[KATA.id].radars_per_team, 0)
                self.assertTrue(maps[KATA.id].hide_minimap)
                self.assertIsNone(maps[BLIZZARD.id].hide_minimap)

    def test_match_minimap_override_changes_only_the_selected_sensorless_map(self):
        cases = ((0, 'hidden', True), (1, 'hidden', None), (None, 'hidden', True),
                 (0, 'hidden_if_sensorless', True), (1, 'hidden_if_sensorless', None),
                 (None, 'hidden_if_sensorless', None))
        for index, (radars, visibility, expected) in enumerate(cases):
            with self.subTest(radars=radars, visibility=visibility):
                self.run = self.root / str(index)
                self.run.mkdir()
                rows = []
                if radars is not None:
                    rows.append(self.add_adapter(
                        f'return {{descriptor=function(row) row.base_layout={{radars_per_team={radars}}};'
                        'return row end}'))
                catalog = write_map_definitions(self.root, self.run, self.definitions, KATA,
                                                {'files': rows}, minimap_visibility=visibility)
                maps = self.lua.execute(catalog.read_text(encoding='utf-8'))
                self.assertEqual(maps[KATA.id].match_hide_minimap, expected)
                self.assertIsNone(maps[KATA.id].hide_minimap)
                self.assertIsNone(maps[BLIZZARD.id].match_hide_minimap)

    def test_private_and_public_catalogs_keep_authored_radar_counts(self):
        for public in (False, True):
            with self.subTest(public=public):
                self.run = self.root / str(public)
                self.run.mkdir()
                source = 'return {descriptor=function(row) row.base_layout={radars_per_team=2};return row end}'
                self.assertEqual(self.catalog([self.add_adapter(source)], public=public)[KATA.id].radars_per_team, 2)

    def test_hiding_is_ignored_when_descriptor_does_not_omit_radars(self):
        source = '''return {descriptor=function(row)
          row.base_layout={radars_per_team=1};row.hide_minimap=true;return row end}'''
        self.assertIsNone(self.catalog([self.add_adapter(source)])[KATA.id].hide_minimap)

    def test_uninventoried_adapter_is_ignored_and_changed_bytes_are_rejected(self):
        row = self.add_adapter(DESCRIPTOR)
        self.assertIsNone(self.catalog([])[KATA.id].weather)
        self.run = self.root / 'corrupt'
        self.run.mkdir()
        (self.root / row['path']).write_text('return {}')
        with self.assertRaisesRegex(ValueError, 'failed package verification'):
            self.catalog([row])

    def test_verified_draft_adapter_loads_its_interior_circuits(self):
        draft = MapDefinition('DraftT2001', 'Converted', 'DraftT2001', 'Arena_DraftT2001_P')
        self.definitions[draft.id] = draft
        source = f'''return setmetatable({{editor_layout={{format=1,map_id={draft.id!r},
          package={draft.package!r},world={(draft.package+'.'+draft.level+':')!r},
          layout={{radars_per_team=1, turrets_per_team=2, powered_interiors={{{{actor="Room"}}}},
                power_groups={{T2Group1={{mode="generators"}}}}, entries={{{{role="generator"}}}}}} }} }},
          {{__call=function() return nil end}})'''
        row = self.add_adapter(source, draft)
        path = write_map_definitions(self.root, self.run, self.definitions, draft, {'files': [row]})
        data = self.lua.execute(path.read_text(encoding='utf-8'))[draft.id]
        self.assertEqual(data.interior_power.interiors[1].actor, 'Room')
        self.assertEqual(data.interior_power.groups.T2Group1.mode, 'generators')
        self.assertEqual(data.radars_per_team, 1)
        self.assertEqual(data.turrets_per_team, 2)

    def test_verified_force_field_layout_colors_only_matching_remote_fields(self):
        world = f'{KATA.package}.{KATA.level}:'
        adapter = self.add_adapter(f'''return {{editor_layout={{format=1,map_id={KATA.id!r},
            package={KATA.package!r},world={world!r},layout={{
                power_groups={{T2Group1={{mode='always'}}}}, powered_shields={{
                    {{team=1,power_group='T2Group1',passable='team',position_cm={{0,0,0}},half_size_cm={{100,160}},yaw_degrees=0}},
                    {{team=1,power_group='T2Group1',passable='all',position_cm={{200,0,0}},half_size_cm={{100,160}},yaw_degrees=0}},
                    {{team=1,power_group='T2Group1',passable='enemy',position_cm={{400,0,0}},half_size_cm={{100,160}},yaw_degrees=0}},
                    {{team=1,power_group='T2Group1',passable='none',position_cm={{600,0,0}},half_size_cm={{100,160}},yaw_degrees=180,on_power_loss='weaken'}},
                    {{team=1,power_group='T2Group1',position_cm={{800,0,0}},half_size_cm={{100,160}},yaw_degrees=0}}
                }}
            }} }} }}''')
        maps = self.catalog([adapter], public=True)
        self.assertEqual(maps[KATA.id].force_fields[4].passable, 'none')
        self.assertIsNone(maps[BLIZZARD.id].force_fields)
        # The host's rows stay for the client's access mirror even when a source-game style replaces force_fields.
        self.assertEqual(maps[KATA.id].shield_access[2].passable, 'all')
        self.assertIsNone(maps[BLIZZARD.id].shield_access)
        self.lua.globals().mapDefinitions = maps
        self.lua.globals().fieldWorldPrefix = world
        self.lua.execute('''
            function valid(object) return object ~= nil end
            function FName(value) return value end
            function report(message) error(message) end
            local function object()
                return {GetAddress=function(self) return self end}
            end
            local world, other_world = object(), object()
            gs = object()
            function gs:GetWorld() return world end
            function gs:GetFullName() return 'GameState ' .. fieldWorldPrefix .. 'PersistentLevel.State' end
            function shield(x, z, rotation, height)
                local actor, material, mesh = object(), object(), object()
                actor.ForceFieldMesh, actor.CachedMID = mesh, material
                function actor:GetClass()
                    return {GetFullName=function() return 'BlueprintGeneratedClass /Game/Topaz/Abilities/Packs/ForceField/BP_Deployed_ForceField.BP_Deployed_ForceField_C' end}
                end
                function actor:GetWorld() return self.world or world end
                function actor:HasAuthority() return self.authority end
                function actor:GetOwner() return self.owner end
                function actor:GetInstigator() return self.instigator end
                function actor:GetTeamId() return self.team or 1 end
                function actor:K2_GetActorLocation() return {X=x,Y=0,Z=z} end
                function actor:K2_GetActorRotation() return {Pitch=0,Roll=0,Yaw=rotation} end
                function actor:GetActorScale3D() return {X=1,Y=.5,Z=height} end
                function mesh:GetOwner() return actor end
                function mesh:GetMaterial(index) assert(index==0); return material end
                material.color, material.writes = {R=.07,G=.08,B=.09,A=.75}, 0
                function material:K2_GetVectorParameterValue(name) assert(name=='Outline_Color'); return self.color end
                function material:SetVectorParameterValue(name, color)
                    assert(name=='Outline_Color')
                    self.writes, self.color = self.writes+1, color
                end
                return actor
            end
            actors = {shield(0,-143,0,1), shield(200,-143,0,1), shield(400,-143,0,1),
                      shield(600,-151.5,-180,.5), shield(800,-143,0,1), shield(0,-143,0,1),
                      shield(200,-143,0,1), shield(400,-143,0,1), shield(0,-143,90,1),
                      shield(600,-143,180,1), shield(0,-143,0,1), shield(0,-143,0,1)}
            actors[6].owner = object()
            actors[7].world = other_world
            actors[8].team = 2
            actors[10].authority = true
            actors[11].instigator = object()
            actors[12].CachedMID = nil
            function FindAllOf(class) assert(class=='BP_Deployed_ForceField_C'); return actors end
        ''')
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        start = source.index('local configure_force_field_colors=') + len('local configure_force_field_colors=')
        finish = source.index('\nlocal allowedMaps=', start)
        color_fields = self.lua.execute('return ' + source[start:finish])
        game_state = self.lua.globals().gs
        color_fields(game_state)
        color_fields(game_state)
        actors = self.lua.globals().actors
        expected = ((.28, .89, .31), (1, .4, 0), (.55, .55, .55), (0, .55, .99))
        for index, rgb in enumerate(expected, 1):
            material = actors[index].CachedMID
            self.assertEqual((material.color.R, material.color.G, material.color.B), rgb)
            self.assertEqual(material.color.A, .75)
            self.assertEqual(material.writes, 1)
        for index in range(5, 12):
            self.assertEqual(actors[index].CachedMID.writes, 0)

        self.lua.execute('''
            actors[1].CachedMID.color.R = .07
            fieldWorldPrefix = '/Game/Nonmatching.World:'
        ''')
        color_fields(game_state)
        self.assertEqual(actors[1].CachedMID.writes, 2)
        other_state = self.lua.eval('''{GetAddress=function(self) return self end,
            GetFullName=gs.GetFullName,GetWorld=gs.GetWorld}''')
        actors[1].CachedMID.color.R = .07
        color_fields(other_state)
        self.assertEqual(actors[1].CachedMID.writes, 2)

    def field_catalog(self, rows, group="mode='always'"):
        world = f'{KATA.package}.{KATA.level}:'
        adapter = self.add_adapter(f'''return {{editor_layout={{format=1,map_id={KATA.id!r},
            package={KATA.package!r},world={world!r},layout={{
                power_groups={{T2Group1={{{group}}}}}, powered_shields={{{','.join(rows)}}}
            }} }} }}''')
        printed = []
        self.lua.globals().print = lambda *items: printed.append(' '.join(str(item) for item in items))
        return self.catalog([adapter]), printed

    def test_neutral_barriers_need_independent_power_and_authored_depth(self):
        gate = ("{team=0,power_group='T2Group1',passable='none',position_cm={0,0,0},"
                "half_size_cm={269,1034},half_depth_cm=268.406,yaw_degrees=0}")
        maps, printed = self.field_catalog([gate, gate.replace('268.406', '0'), gate.replace('268.406', '1001')],
                                           "team=0,mode='always_on'")
        fields = maps[KATA.id].shield_access
        self.assertEqual(len(fields), 1)
        self.assertEqual(fields[1].half_depth_cm, 268.406)
        self.assertEqual(sum(line.startswith('FORCE_FIELD_ROW_SKIPPED|') for line in printed), 2)

    def test_no_neutral_gate_on_a_team_circuit(self):
        gate = ("{team=0,power_group='T2Group1',passable='none',position_cm={0,0,0},"
                "half_size_cm={269,1034},half_depth_cm=268.406,yaw_degrees=0}")
        maps, _ = self.field_catalog([gate], "team=1,mode='generators'")
        self.assertIsNone(maps[KATA.id].shield_access)

    def test_a_bad_field_row_is_left_out_alone(self):
        # FIX(client-field-row-isolated) #764, T3BackEndServer#1014: one bad row never drops the map's other fields.
        good = "{team=1,power_group='T2Group1',passable='team',position_cm={0,0,0},half_size_cm={100,160},yaw_degrees=0}"
        bella = ("{team=2,power_group='T2Group1',passable='team',position_cm={0,0,0},half_size_cm={3172.5,1131.5},"
                 "yaw_degrees=0,roll_degrees=-39.4}")
        too_big = "{team=1,power_group='T2Group1',passable='team',position_cm={0,0,0},half_size_cm={3500.5,100},yaw_degrees=0}"
        bad_roll = "{team=1,power_group='T2Group1',passable='team',position_cm={0,0,0},half_size_cm={100,100},yaw_degrees=0,roll_degrees=400}"
        maps, printed = self.field_catalog([good, too_big, bella, bad_roll])
        fields = maps[KATA.id].force_fields
        self.assertEqual([fields[i].team for i in range(1, len(fields) + 1)], [1, 2])
        self.assertEqual(fields[2].half_size_cm[1], 3172.5)
        self.assertEqual(len(maps[KATA.id].shield_access), 2)
        self.assertEqual([line for line in printed if line.startswith('FORCE_FIELD_ROW_SKIPPED|')],
                         [f'FORCE_FIELD_ROW_SKIPPED|map={KATA.id}|row=2|reason=extent',
                          f'FORCE_FIELD_ROW_SKIPPED|map={KATA.id}|row=4|reason=rotation'])

    def test_the_field_limit_is_one_constant_with_the_hosts_marker(self):
        import re
        source = (ROOT / 'client_entry.py').read_text(encoding='utf-8')
        self.assertEqual((re.findall(r'^local FIELD_HALF_LIMIT_CM=(\d+)$', source, re.M),
                          re.findall(r'^-- T3_FORCE_FIELD_HALF_LIMIT_CM (\d+)$', source, re.M)), (['3500'], ['3500']))
        self.assertEqual(re.findall(r'in_range\(half\[[12]\],0,(\w+)\)', source), ['FIELD_HALF_LIMIT_CM'] * 2)

    def test_a_tilted_field_gets_its_team_colour(self):
        # FIX(client-field-full-rotation) #764: Permafrost's fields are rolled -39.4 degrees.
        import math
        rolled = ("{team=1,power_group='T2Group1',passable='team',position_cm={1000,0,500},half_size_cm={300,325},"
                  "yaw_degrees=90,roll_degrees=-39.4}")
        maps, _ = self.field_catalog([rolled])
        self.lua.globals().mapDefinitions = maps
        self.lua.globals().fieldWorldPrefix = f'{KATA.package}.{KATA.level}:'
        self.lua.execute('''
            function valid(object) return object ~= nil end
            function FName(value) return value end
            function report(message) error(message) end
            local function object() return {GetAddress=function(self) return self end} end
            local world = object()
            gs = object()
            function gs:GetWorld() return world end
            function gs:GetFullName() return 'GameState ' .. fieldWorldPrefix .. 'PersistentLevel.State' end
            function shield(x, y, z, pitch, yaw, roll)
                local actor, material, mesh = object(), object(), object()
                actor.ForceFieldMesh, actor.CachedMID = mesh, material
                function actor:GetClass()
                    return {GetFullName=function() return 'BlueprintGeneratedClass /Game/Topaz/Abilities/Packs/ForceField/BP_Deployed_ForceField.BP_Deployed_ForceField_C' end}
                end
                function actor:GetWorld() return world end
                function actor:HasAuthority() return false end
                function actor:GetOwner() return nil end
                function actor:GetInstigator() return nil end
                function actor:GetTeamId() return 1 end
                function actor:K2_GetActorLocation() return {X=x,Y=y,Z=z} end
                function actor:K2_GetActorRotation() return {Pitch=pitch,Roll=roll,Yaw=yaw} end
                function actor:GetActorScale3D() return {X=1,Y=1.5,Z=325/160} end
                function mesh:GetOwner() return actor end
                function mesh:GetMaterial(index) return material end
                material.color, material.writes = {R=.07,G=.08,B=.09,A=.75}, 0
                function material:K2_GetVectorParameterValue(name) return self.color end
                function material:SetVectorParameterValue(name, color) self.writes, self.color = self.writes+1, color end
                return actor
            end
        ''')
        # The host's root: 143 cm (scaled) down the field's own up axis from its centre. UE's FRotationMatrix Z axis
        # at pitch 0 is (-sin(roll) sin(yaw), cos(yaw) sin(roll), cos(roll)).
        roll, yaw = math.radians(-39.4), math.radians(90)
        drop = -143 * 325 / 160
        x, y, z = (1000 - drop * math.sin(roll) * math.sin(yaw), drop * math.cos(yaw) * math.sin(roll),
                   500 + drop * math.cos(roll))
        actors = self.lua.eval('function(...) return {...} end')(
            self.lua.globals().shield(x, y, z, 0, 90, -39.4),
            self.lua.globals().shield(1000, 0, 500 + drop, 0, 90, 0))
        self.lua.globals().actors = actors
        self.lua.execute("function FindAllOf(class) return actors end")
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        start = source.index('local configure_force_field_colors=') + len('local configure_force_field_colors=')
        color_fields = self.lua.execute('return ' + source[start:source.index('\nlocal allowedMaps=', start)])
        color_fields(self.lua.globals().gs)
        self.assertEqual(actors[1].CachedMID.writes, 1)
        self.assertEqual((actors[1].CachedMID.color.R, actors[1].CachedMID.color.G), (.28, .89))
        self.assertEqual(actors[2].CachedMID.writes, 0)  # Upright where the field is rolled: another field.

    def test_unverified_or_legacy_force_field_layout_does_not_color_runtime_fields(self):
        world = f'{KATA.package}.{KATA.level}:'
        cases = ((world, '{}', "passable='all',"),
                 (world, '{T2Group1={}}', ''),
                 ('WrongWorld:', '{T2Group1={}}', "passable='all',"),
                 (world, '{T2Group1={}}', "passable='invalid',"))
        for index, (editor_world, group, access) in enumerate(cases):
            with self.subTest(editor_world=editor_world, group=group, access=access):
                self.run = self.root / f'field-layout-{index}'
                self.run.mkdir()
                adapter = self.add_adapter(f'''return {{editor_layout={{format=1,map_id={KATA.id!r},
                  package={KATA.package!r},world={editor_world!r},layout={{
                    power_groups={group}, powered_shields={{{{team=1,power_group='T2Group1',{access}
                         position_cm={{0,0,0}},half_size_cm={{100,160}},yaw_degrees=0}}}}
                  }} }} }}''')
                self.assertIsNone(self.catalog([adapter])[KATA.id].force_fields)

    def test_author_named_map_uses_only_its_own_valid_turret_layout(self):
        name = 'DMW_Confusco_T2'
        map_definition = MapDefinition(name, 'Confusco', name, f'Arena_{name}_P')
        self.definitions[name] = map_definition
        world = f'{map_definition.package}.{map_definition.level}:'
        for index, (map_id, package, layout_world, count, expected) in enumerate((
                (name, map_definition.package, world, '3', 3),
                (name, map_definition.package, world, '11', None),
                ('AnotherMap', map_definition.package, world, '3', None),
                (name, '/Game/Maps/Community/AnotherMap/Level', world, '3', None),
                (name, map_definition.package, 'AnotherLevel:', '3', None),
        )):
            with self.subTest(map_id=map_id, package=package, world=layout_world, count=count):
                self.run = self.root / f'named-map-{index}'
                self.run.mkdir()
                source = f'''return setmetatable({{editor_layout={{format=1,map_id={map_id!r},
                  package={package!r},world={layout_world!r},layout={{turrets_per_team={count}}}}}}},
                  {{__call=function() return nil end}})'''
                row = self.add_adapter(source, map_definition)
                path = write_map_definitions(self.root, self.run, self.definitions, map_definition, {'files': [row]})
                data = self.lua.execute(path.read_text(encoding='utf-8'))[name]
                self.assertEqual(data.turrets_per_team, expected)

    def author_key_export(self, editor_world=None, top_level=True):
        # Shaped like DMW_TWLKatabatic_T2 v008 (#577): an author-key id, the layout and its interior circuits in
        # editor_layout, and the sound set and weather only at the top level.
        name = 'DMW_TWLKatabatic_T2'
        definition = MapDefinition(name, 'Katabatic', name, f'Arena_{name}_P')
        self.definitions[name] = definition
        world = f'{definition.package}.{definition.level}:'
        editor = f'''editor_layout={{format=1,map_id={name!r},package={definition.package!r},
              world={(editor_world or world)!r},descriptor={{asset_group={name!r}}},
              layout={{radars_per_team=1,turrets_per_team=2,generators_per_team=2,
                entries={{{{role="generator",team=1,power_group="T2Group19"}}}},
                power_groups={{T2Group19={{team=1,mode="generators"}},T2Group70={{team=1,mode="always_on"}}}},
                powered_interiors={{{{actor="StaticMeshActor_1",power_group="T2Group19"}}}}}}}}'''
        header = (f'format=1,map_id={name!r},package={definition.package!r},world={world!r},sound_set="T2",'
                  'weather={kind="snow",density=1.0,speed=91.88,actors={{actor="Weather_00",index=0}}},'
                  if top_level else '')
        source = f'return setmetatable({{{header}{editor}}},{{__call=function() return nil end}})'
        row = self.add_adapter(source, definition)
        path = write_map_definitions(self.root, self.run, self.definitions, definition, {'files': [row]})
        return self.lua.execute(path.read_text(encoding='utf-8'))[name], world

    def test_author_key_t2_export_keeps_emergency_lighting_turrets_and_top_level_weather(self):
        data, world = self.author_key_export()
        # client.lua's emergency lighting runs for the row whose world matches and that has interior_power.
        self.assertEqual(data.world, world)
        self.assertEqual(data.interior_power.interiors[1].actor, 'StaticMeshActor_1')
        self.assertEqual(data.interior_power.groups.T2Group19.mode, 'generators')
        self.assertEqual(data.interior_power.entries[1].role, 'generator')
        self.assertEqual(data.turrets_per_team, 2)
        self.assertEqual(data.radars_per_team, 1)
        # Unwrapping editor_layout must not drop what the export keeps only at the top level.
        self.assertEqual(data.weather.kind, 'snow')

    def test_bare_editor_layout_wrapper_is_unwrapped_from_its_data(self):
        data, _ = self.author_key_export(top_level=False)
        self.assertEqual(data.interior_power.interiors[1].actor, 'StaticMeshActor_1')
        self.assertEqual(data.turrets_per_team, 2)

    def test_editor_layout_for_another_world_is_not_unwrapped(self):
        data, _ = self.author_key_export(editor_world='/Game/Maps/Community/Other/Arena_Other_P.Arena_Other_P:')
        self.assertIsNone(data.interior_power)
        self.assertIsNone(data.turrets_per_team)
        self.assertIsNone(data.radars_per_team)
        self.assertEqual(data.weather.kind, 'snow')

    def test_hand_built_adapter_layout_keeps_its_own_turrets_and_lighting(self):
        # Hand-built 2026 adapters (Stonehenge2026 and others) carry a host layout at the top level, not a Map Tool
        # editor_layout: the client turret count and interior circuits stay as they were before #577.
        world = f'{KATA.package}.{KATA.level}:'
        adapter = self.add_adapter(f'''return {{format=1,map_id={KATA.id!r},package={KATA.package!r},
          world={world!r},weather={{kind="snow",density=.5,speed=325,actors={{}}}},
          layout={{turrets_per_team=3,powered_interiors={{{{actor="Room"}}}},power_groups={{T2Group1={{}}}}}}}}''')
        data = self.catalog([adapter])[KATA.id]
        self.assertEqual(data.weather.kind, 'snow')
        self.assertIsNone(data.turrets_per_team)
        self.assertIsNone(data.interior_power)

    def test_draft_keeps_its_top_level_liquids_music_and_weather_beside_editor_layout(self):
        # Quagmire T2 v004 (DraftT2047, Dec 2): the Map Tool writes sound_set, liquids and music at the top level
        # and the layout in editor_layout; reading only editor_layout lost the T2 sounds and every splash.
        draft = MapDefinition('DraftT2047', 'Converted', 'DraftT2047', 'Arena_DraftT2047_P')
        self.definitions[draft.id] = draft
        world = draft.package + '.' + draft.level + ':'
        for layout in ('layout={turrets_per_team=2}',
                       'descriptor=function(row) row.base_layout={turrets_per_team=2};return row end'):
            with self.subTest(layout=layout.split('=')[0]):
                source = f'''return setmetatable({{format=1,map_id={draft.id!r},package={draft.package!r},
                  world={world!r},sound_set="T2",music={{track="t2-lush"}},
                  weather_drawn={{kind="leaves",actors={{{{actor="DraftT2047_Weather_00",index=0}}}}}},
                  liquids={{{{id="liquid1",splash_pool_tag="T3HazardSplash"}}}},
                  editor_layout={{format=1,map_id={draft.id!r},package={draft.package!r},world={world!r},
                    {layout}}} }}, {{__call=function() return nil end}})'''
                self.run = self.root / ('draft-' + layout.split('=')[0])
                self.run.mkdir()
                row = self.add_adapter(source, draft)
                path = write_map_definitions(self.root, self.run, self.definitions, draft, {'files': [row]})
                data = self.lua.execute(path.read_text(encoding='utf-8'))[draft.id]
                self.assertEqual(data.liquids[1].id, 'liquid1')
                self.assertEqual(data.liquids[1].splash_pool_tag, 'T3HazardSplash')
                self.assertEqual(data.turrets_per_team, 2)
                self.assertEqual(data.music_route, 't2_lush')
                self.assertEqual(data.weather_drawn.kind, 'leaves')

    def test_downloaded_objectives_override_bundled_and_signed_runtime_is_independent(self):
        module = (ROOT / 'lua/weather.lua').read_bytes()
        with patch('client_entry._SIGNED_WEATHER_MODULE', module):
            runtime = weather_runtime_path(self.root, self.run, {'files': []})
            self.assertEqual(runtime, self.run / 'weather.lua')
            self.assertEqual(runtime.read_bytes(), module)
            self.run = self.root / 'packaged'
            self.run.mkdir()
            authored_off = self.add_adapter(DESCRIPTOR.replace('row.objectives=', 'row.weather=false;row.objectives='))
            name = authored_off['path']
            path = self.run / 'downloaded-objectives' / name
            path.parent.mkdir(parents=True)
            raw = DESCRIPTOR.encode()
            path.write_bytes(raw)
            downloaded = dict(path=name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            output = write_map_definitions(self.root, self.run, self.definitions, KATA,
                                           {'files': [authored_off]}, objectives=[downloaded])
            self.assertEqual(self.lua.execute(output.read_text())[KATA.id].weather.kind, 'snow')
            package = {'files': [{'path': 'lua/weather.lua'}]}
            replacement = weather_runtime_path(self.root, self.run, package)
            self.assertEqual(replacement, self.run / 'weather.lua')
            self.assertEqual(replacement.read_bytes(), module)
        self.assertEqual(weather_runtime_path(self.root, self.run, package), self.root / 'lua/weather.lua')

    def test_per_map_cache_materializes_the_selected_verified_objectives(self):
        objective = self.add_adapter(DESCRIPTOR)
        cache = self.root / 'session-map-downloads'
        cache.mkdir()
        (self.root / objective['path']).replace(cache / (objective['sha256'] + '.asset'))
        catalog = write_map_definitions(self.root, self.run, self.definitions, KATA, {'files': []},
                                        objectives=[objective], objectives_cache=self.root,
                                        objectives_session_cache=True)
        self.assertEqual(self.lua.execute(catalog.read_text())[KATA.id].weather.density, .5)

    def test_shared_objectives_cache_only_materializes_private_selected_map(self):
        other = MapDefinition('MinotaurT22026', 'Minotaur', 'MinotaurT2', 'Arena_MinotaurT2_2026_P')
        self.definitions[other.id] = other
        rows = [self.add_adapter(DESCRIPTOR), self.add_adapter(DESCRIPTOR.replace('.5,speed', '.7,speed'), other)]
        cache = self.root / 'map-downloads'
        cache.mkdir()
        for row in rows:
            (self.root / row['path']).replace(cache / (row['sha256'] + '.asset'))
        private = write_map_definitions(self.root, self.run, self.definitions, KATA, {'files': []},
                                        objectives=rows, objectives_cache=self.root)
        self.assertEqual(self.lua.execute(private.read_text())[KATA.id].weather.density, .5)
        self.assertEqual(list((self.run/'map-descriptors').iterdir()), [self.run/'map-descriptors'/KATA.id])

        rotation = self.root / 'rotation'
        rotation.mkdir()
        public = write_map_definitions(self.root, rotation, self.definitions, KATA, {'files': []},
                                       public=True, objectives=rows, objectives_cache=self.root)
        maps = self.lua.execute(public.read_text())
        self.assertEqual(maps[KATA.id].weather.density, .5)
        self.assertEqual(maps[other.id].weather.density, .7)
        self.assertFalse((rotation/'map-descriptors').exists())
        self.assertEqual(len(list(cache.iterdir())), 2)

        (cache / (rows[0]['sha256'] + '.asset')).write_text('x' * rows[0]['bytes'])
        retry = self.root / 'retry'
        retry.mkdir()
        with self.assertRaisesRegex(ValueError, 'failed package verification'):
            write_map_definitions(self.root, retry, self.definitions, KATA, {'files': []},
                                  objectives=rows, objectives_cache=self.root)

    def test_legacy_stub_loads_generic_runtime_and_options_affect_cooked_actors(self):
        for kind in ('snow', 'rain', 'ash', 'wind'):
            with self.subTest(kind=kind):
                self.run = self.root / kind
                self.run.mkdir()
                name = f'lua/{KATA.id}/objectives.lua'
                path = self.root / name
                path.parent.mkdir(exist_ok=True)
                raw = DESCRIPTOR.replace('kind="snow"', f'kind="{kind}"').replace('color=', 'tint=').encode()
                path.write_bytes(raw)
                self.check_weather_runtime(dict(path=name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest()))

    def test_lighting_profile_reaches_only_the_verified_world(self):
        world = f'{KATA.package}.{KATA.level}:'
        raw = f"""return {{format=1,map_id="{KATA.id}",package="{KATA.package}",world="{world}",
                   ambient_fill={{sky=6,targetSky=3,fog={{FogDensity={{0.4,0.2}}}}}}}}"""
        # Simulate the identity of an archived, verified objectives file without bundling the map.
        archived = MapDefinition('MinotaurT22026', 'Minotaur', 'MinotaurT2', 'Arena_MinotaurT2_2026_P')
        self.definitions[archived.id] = archived
        legacy = self.add_adapter(DESCRIPTOR, archived)
        legacy['sha256'] = '121386c153dc0985f52d5b1420d808880ae5f030a2de834df4c5fee372def64e'
        original = hashlib.sha256
        archived_digest = Mock()
        archived_digest.hexdigest.return_value = legacy['sha256']

        def digest(data=b''):
            return archived_digest if data == DESCRIPTOR.encode() else original(data)

        with patch('hashlib.sha256', side_effect=digest):
            maps = self.catalog([self.add_adapter(raw), legacy], public=True)
        self.assertIsNone(maps[archived.id].ambient_fill)
        self.assertEqual(maps[archived.id].weather.density, .5)
        self.assertIsNone(maps[BLIZZARD.id].ambient_fill)
        self.assertEqual(maps[KATA.id].ambient_fill.fog.FogDensity[2], .2)
        self.assertEqual(maps[KATA.id].ambient_fill.targetSky, 3)

    def test_cooked_snow_needs_a_complete_local_layout_and_no_authored_weather(self):
        self.lua.globals().runtime = (ROOT / 'lua/weather.lua').as_posix()
        probe = self.lua.eval("""
        function(level,off,fault,late_index)
          local world={GetAddress=function() return 1 end}
          local prefix='/Game/Maps/Community/Fixture/'..level..'.'..level..':'
          local row={world=prefix,name='Test',weather_off=off,weather_authored=fault=='disabled'}
          local scheduled,hidden,reads,callback,moved=0,0,0,nil,0
          local function valid(v) return type(v)=='table' end
          local function no() return false end
          local function here() return world end
          local pc={GetWorld=here,IsLocalPlayerController=function() return true end,HasAuthority=no}
          local gs={GetWorld=here,HasAuthority=no,GetFullName=function()
            return 'ValGameState '..prefix..'PersistentLevel.GameState' end}
          pc.PlayerCameraManager={GetCameraLocation=function()return {X=0,Y=0,Z=0}end}
          function ExecuteInGameThreadWithDelay(ms,fn) assert(ms==20);scheduled=scheduled+1;callback=fn end
          function FindAllOf(kind) assert(kind=='ExponentialHeightFog');return {} end
          function StaticFindObject(path)
            if path=='/Script/Engine.Default__GameplayStatics' then return {GetTimeSeconds=function()return 1 end} end
            reads=reads+1
            local n=tonumber(path:match('Snowblind_Snowfall_(%d+)$'))
            assert(n and path==prefix..'PersistentLevel.Snowblind_Snowfall_'..n)
            local bad=n==(late_index or 47)
            if fault=='none' or (bad and (fault=='missing' or fault=='late')) then return nil end
            if bad and fault=='duplicate' then path=path:gsub('_47$','_46') end
            return {GetWorld=function() if bad and fault=='foreign' then return {GetAddress=function()return 2 end} end;return world end,
              GetFullName=function() return 'StaticMeshActor '..path end,
              bReplicates=bad and fault=='replicates',
              K2_TeleportTo=function() moved=moved+1;return true end,
              StaticMeshComponent={GetCollisionEnabled=function() return bad and fault=='solid' and 1 or 0 end},
              SetActorHiddenInGame=function(self,on)assert(on);hidden=hidden+1 end}
          end
          local tick=assert(loadfile(runtime))()({valid=valid,report=function()end,descriptors={row},scope=function()end})
          tick(gs,pc)
          if fault=='late' then fault='' end
          for i=1,8 do tick(gs,pc) end
          if fault=='transfer' or fault=='control' then
           if fault=='transfer' then fault='foreign' end
           callback()
           return scheduled,moved
          end
          return scheduled,hidden,reads
        end
        """)
        for level in ('Arena_Snowblind_Blizzard_P', 'CompletelyRenamed'):
            self.assertEqual(probe(level, False, 'transfer'), (1, 47))
            self.assertEqual(probe(level, False, 'control'), (2, 48))
            for off in (True, False):
                with self.subTest(level=level, off=off):
                    self.assertEqual(probe(level, off, ''), (0, 48, 48) if off else (1, 0, 48))
                    self.assertEqual(probe(level, off, 'disabled'), (0, 0, 0))
                    for late_index in (0, 1, 47):
                        reads = late_index + 1 + 48
                        self.assertEqual(probe(level, off, 'late', late_index),
                                         (0, 48, reads) if off else (1, 0, reads))
                    self.assertEqual(probe(level, off, 'none'), (0, 0, 3))
                    self.assertEqual(probe(level, off, 'missing'), (0, 0, 144))
                    for fault in ('duplicate', 'foreign', 'solid', 'replicates'):
                        self.assertEqual(probe(level, off, fault), (0, 0, 48))

    def test_authored_weather_takes_precedence_in_the_legacy_world(self):
        # #746. A map's own rain still runs when its world matches the pinned compatibility loader.
        rain = DESCRIPTOR.replace('kind="snow"', 'kind="rain"')
        self.check_weather_runtime(self.add_adapter(rain),
                                   world='/Game/Maps/Community/Snowblind/Arena_Snowblind_Blizzard_P.Arena_Snowblind_Blizzard_P:')

    def check_weather_runtime(self, adapter, *, world=None):
        maps = self.catalog([adapter])
        if world:
            self.assertTrue(maps[KATA.id].weather_authored)
            maps[KATA.id].world = world
        self.lua.globals().maps = maps
        self.lua.globals().stub = (ROOT / 'lua/snowblind_weather.lua').as_posix()
        self.lua.execute('''
          local world={GetAddress=function()return 1 end}
          local row=maps.KatabaticT22026
          local pc={GetWorld=function()return world end,IsLocalPlayerController=function()return true end,
                    HasAuthority=function()return false end}
          pc.PlayerCameraManager={GetCameraLocation=function()return {X=0,Y=0,Z=0}end}
          local gs={GetWorld=pc.GetWorld,HasAuthority=pc.HasAuthority,GetAddress=function()return 2 end,
                    GetFullName=function()return row.world.."PersistentLevel.State"end}
          local actors={}
          for i=1,2 do
            local body={}
            function body:GetCollisionEnabled()return 0 end
            function body:SetVectorParameterValueOnMaterials(name,tint)
              assert(name=="WeatherColor" and tint.X==.2 and tint.Z==1);self.tinted=true
            end
            local a={bReplicates=false,StaticMeshComponent=body,GetWorld=pc.GetWorld}
            function a:GetFullName()return "StaticMeshActor "..row.world.."PersistentLevel.Snow0"..(i-1)end
            function a:SetActorHiddenInGame(hidden)self.hidden=hidden end
            function a:K2_TeleportTo(p)self.position=p;return true end
            actors[i]=a
          end
          function FindAllOf()return actors end
          function FName(n)return n end
          local t=0
          function StaticFindObject()return {GetTimeSeconds=function()return t end}end
          local nextTick
          function ExecuteInGameThreadWithDelay(_,callback)nextTick=callback end
          local config=assert(loadfile(stub))()({descriptors=maps,valid=function(x)return x~=nil end,
                    scope=function()end,report=function(line)assert(not line:find("_ERROR"))end})
          config(gs,pc)
          assert(actors[1].hidden and actors[2].StaticMeshComponent.tinted)
          nextTick();local before=actors[2].position;t=1;nextTick()
          local after=actors[2].position
          assert(after.X-before.X==125 and after.Y-before.Y==-60)
          local fall=row.weather.kind=='wind' and 0 or 325*217/280
          assert(math.abs(before.Z-after.Z-fall)<.001)
        ''')

    def test_exclusion_material_setup_and_opt_in_camera_fade(self):
        self.lua.globals().runtime = (ROOT / 'lua/weather.lua').as_posix()
        for count, fade in ((0, 'true'), (1, 'false'), (16, 'true')):
            with self.subTest(count=count, fade=fade):
                self.run = self.root / str(count)
                self.run.mkdir()
                boxes = ['{center_cm={100,-200,250},half_cm={5,20,30},yaw=90}']
                boxes += ['{center_cm={10000,10000,10000},half_cm={1,2,3},yaw=0}'] * 15
                descriptor = DESCRIPTOR.replace('row.objectives=',
                    f'row.weather.exclusions={{{",".join(boxes[:count])}}};'
                    f'row.weather.fade_when_camera_inside={fade};row.objectives=')
                self.lua.globals().maps = self.catalog([self.add_adapter(descriptor)])
                self.lua.execute('''
          local row=maps.KatabaticT22026
          local world={GetAddress=function()return 1 end}
          local getWorld=function()return world end
          local gs={GetWorld=getWorld,HasAuthority=function()return false end,
                    GetFullName=function()return row.world..'PersistentLevel.GS' end}
          local position={X=100,Y=-185,Z=250}
          local pc={GetWorld=getWorld,IsLocalPlayerController=function()return true end,
                    PlayerCameraManager={GetCameraLocation=function()return position end}}
          local actors={}
          for i=0,1 do
            local body={vectors={},writes=0,opacity={}}
            function body:GetCollisionEnabled()return 0 end
            function body:SetVectorParameterValueOnMaterials(name,value)
              assert(not self.vectors[name]);self.vectors[name]=value;self.writes=self.writes+1
            end
            function body:SetScalarParameterValueOnMaterials(name,value)
              assert(name=='WeatherOpacity');self.opacity[#self.opacity+1]=value
            end
            local actor={StaticMeshComponent=body,GetWorld=getWorld,
                         GetFullName=function()return 'StaticMeshActor '..row.world..'PersistentLevel.Snow0'..i end}
            function actor:SetActorHiddenInGame(hidden)self.hidden=hidden end
            function actor:K2_TeleportTo()return true end
            actors[i+1]=actor
          end
          local t,nextTick=0,nil
          function FindAllOf()return actors end
          function FName(name)return name end
          function StaticFindObject()return {GetTimeSeconds=function()return t end} end
          function ExecuteInGameThreadWithDelay(_,callback)nextTick=callback end
          local function step(delta)t=t+delta;nextTick() end
          local scan=assert(loadfile(runtime))()({descriptors=maps,valid=function(x)return x~=nil end,
                      scope=function()end,report=function(line)assert(not line:find('_ERROR'),line)end})
          scan(gs,pc);scan(gs,pc)
          local disabled,active=actors[1].StaticMeshComponent,actors[2].StaticMeshComponent
          assert(actors[1].hidden and disabled.writes==0 and #disabled.opacity==0)
          local count=#row.weather.exclusions
          local expectedWrites=1+3*count
          assert(active.writes==expectedWrites and not active.vectors['WeatherBox'..(count+1)..'_Center'])
          assert(active.vectors.WeatherColor.Z==1)
          if count>0 then
            local center=active.vectors.WeatherBox1_Center
            local half=active.vectors.WeatherBox1_Half
            local axis=active.vectors.WeatherBox1_Axis
            assert(center.X==100 and center.Y==-200 and center.Z==250)
            assert(half.X==5 and half.Y==20 and half.Z==30)
            assert(math.abs(axis.X)<1e-12 and axis.Y==1 and axis.Z==0)
          end
          if count==16 then assert(active.vectors.WeatherBox16_Half.Z==3) end
          step(0);step(.25)
          position={X=115,Y=-200,Z=250};step(.25);step(.25);step(.25)
          position.Z=281;step(.25);step(.25);step(.25)
          assert(active.writes==expectedWrites and not actors[2].hidden)
          if count>0 and row.weather.fade_when_camera_inside then
            local expected={1,.5,0,.5,1}
            assert(#active.opacity==#expected)
            for i,value in ipairs(expected)do assert(active.opacity[i]==value) end
          else
            assert(#active.opacity==0)
          end
                ''')

    def drawn_scene(self):
        return '''
          local row=maps.KatabaticT22026
          local world={GetAddress=function()return 1 end}
          local getWorld=function()return world end
          gs={GetWorld=getWorld,HasAuthority=function()return false end,
              GetFullName=function()return row.world..'PersistentLevel.GS' end}
          position={X=100,Y=-185,Z=250}
          pc={GetWorld=getWorld,IsLocalPlayerController=function()return true end,
              PlayerCameraManager={GetCameraLocation=function()return position end}}
          actors={}
          for i=0,2 do
            local body={vectors={},opacity={}}
            function body:GetCollisionEnabled()return 0 end
            function body:SetVectorParameterValueOnMaterials(name,value)self.vectors[name]=value end
            function body:SetScalarParameterValueOnMaterials(name,value)
              assert(name=='WeatherOpacity');self.opacity[#self.opacity+1]=value
            end
            local label=i<2 and 'Kata_Weather_0'..i or 'Snow00'
            local actor={StaticMeshComponent=body,GetWorld=getWorld,moves=0,
                         GetFullName=function()return 'StaticMeshActor '..row.world..'PersistentLevel.'..label end}
            function actor:SetActorHiddenInGame(hidden)self.hidden=hidden end
            function actor:K2_TeleportTo()self.moves=self.moves+1;return true end
            actors[i+1]=actor
          end
          t,nextTick=0,nil
          function FindAllOf(kind)return kind=='StaticMeshActor' and actors or {} end
          function FName(name)return name end
          function StaticFindObject()return {GetTimeSeconds=function()return t end} end
          function ExecuteInGameThreadWithDelay(_,callback)nextTick=callback end
          function step(delta)t=t+delta;nextTick() end
          lines={}
          scan=assert(loadfile(runtime))()({descriptors=maps,valid=function(x)return x~=nil end,
                      scope=function()end,report=function(line)lines[#lines+1]=line end})
        '''

    def test_weather_a_map_draws_itself_goes_under_its_own_name(self):
        # No list of kinds: the map's materials move and mask the weather; the client sets the indoor boxes,
        # fades indoors and moves nothing.
        self.lua.globals().runtime = (ROOT / 'lua/weather.lua').as_posix()
        drawn = ('row.weather=nil;row.weather_drawn={kind="leaves",fade_when_camera_inside=true,'
                 'actors={{actor="Kata_Weather_00",index=0},{actor="Kata_Weather_01",index=1}},'
                 'exclusions={{center_cm={100,-200,250},half_cm={5,20,30},yaw=90}}};row.objectives=')
        self.lua.globals().maps = self.catalog([self.add_adapter(DESCRIPTOR.replace('row.objectives=', drawn))])
        self.lua.execute(self.drawn_scene() + '''
          local row=maps.KatabaticT22026
          assert(row.weather==nil and row.weather_drawn.kind=='leaves')
          scan(gs,pc);scan(gs,pc)
          assert(#lines==1 and lines[1]=='WEATHER_DRAWN_READY|kind=leaves|layers=2|boxes=1|local_cosmetic=true',lines[1])
          for i=1,2 do
            local mesh=actors[i].StaticMeshComponent
            assert(mesh.vectors.WeatherBox1_Center.Y==-200 and mesh.vectors.WeatherBox1_Half.Z==30)
            assert(math.abs(mesh.vectors.WeatherBox1_Axis.X)<1e-12 and mesh.vectors.WeatherBox1_Axis.Y==1)
            assert(mesh.vectors.WeatherColor==nil and not actors[i].hidden)
          end
          assert(next(actors[3].StaticMeshComponent.vectors)==nil)
          step(0);step(.25)
          position={X=115,Y=-200,Z=250};step(.25);step(.25);step(.25)
          position.Z=281;step(.25);step(.25);step(.25)
          local expected={1,.5,0,.5,1}
          for i=1,2 do
            local opacity=actors[i].StaticMeshComponent.opacity
            assert(#opacity==#expected)
            for n,value in ipairs(expected)do assert(opacity[n]==value) end
            assert(actors[i].moves==0)
          end
        ''')

    def test_drawn_weather_runs_beside_the_maps_other_weather_and_goes_with_weather_off(self):
        self.lua.globals().runtime = (ROOT / 'lua/weather.lua').as_posix()
        drawn = ('row.weather.actors={{actor="Snow00",index=0}};row.weather_drawn={kind="spores_2",'
                 'actors={{actor="Kata_Weather_00",index=0},{actor="Kata_Weather_01",index=1}}};row.objectives=')
        adapter = self.add_adapter(DESCRIPTOR.replace('row.objectives=', drawn))
        self.lua.globals().maps = self.catalog([adapter])
        self.lua.execute(self.drawn_scene() + '''
          scan(gs,pc)
          assert(lines[1]=='WEATHER_DRAWN_READY|kind=spores_2|layers=2|boxes=0|local_cosmetic=true',lines[1])
          assert(lines[2]:find('WEATHER_2026_READY|kind=snow',1,true),lines[2])
          step(.25)
          assert(actors[3].moves>0 and actors[1].moves==0 and actors[2].moves==0)
          assert(#actors[1].StaticMeshComponent.opacity==0)
          -- Weather Off hides the map-drawn layers with the rest.
          maps.KatabaticT22026.weather_off=true
          gs.HasAuthority=function()return false end
          local off=assert(loadfile(runtime))()({descriptors=maps,valid=function(x)return x~=nil end,
                      scope=function()end,report=function(line)lines[#lines+1]=line end})
          off(gs,pc)
          assert(actors[1].hidden and actors[2].hidden and actors[3].hidden)
        ''')

    def test_bad_drawn_weather_still_starts_the_maps_legacy_weather(self):
        self.lua.globals().runtime = (ROOT / 'lua/weather.lua').as_posix()
        for drawn in ('{kind="two words",actors={{actor="Kata_Weather_00",index=0}}}', 'true'):
            with self.subTest(drawn=drawn):
                self.run = self.root / ('bad-type' if drawn == 'true' else 'bad-kind')
                self.run.mkdir()
                fields = f'row.weather.actors={{{{actor="Snow00",index=0}}}};row.weather.density=1;row.weather_drawn={drawn};row.objectives='
                self.lua.globals().maps = self.catalog([self.add_adapter(DESCRIPTOR.replace('row.objectives=', fields))])
                self.lua.execute(self.drawn_scene() + '''
          scan(gs,pc);scan(gs,pc)
          assert(#lines==2 and lines[1]:find('WEATHER_DRAWN_ERROR',1,true))
          assert(lines[2]:find('WEATHER_2026_READY|kind=snow',1,true))
          step(0)
          assert(actors[1].moves==0 and actors[2].moves==0 and actors[3].moves==1)
                ''')

    def test_drawn_weather_rejects_malformed_values_before_actor_setup(self):
        self.lua.globals().runtime = (ROOT / 'lua/weather.lua').as_posix()
        good = 'kind="leaves",actors={{actor="Kata_Weather_00",index=0},{actor="Kata_Weather_01",index=1}}'
        for index, (bad, error) in enumerate((
                ('kind="two words",actors={{actor="Kata_Weather_00",index=0}}', 'weather_drawn_requires_its_name'),
                ('actors={{actor="Kata_Weather_00",index=0}}', 'weather_drawn_requires_its_name'),
                ('kind="leaves",actors={}', 'weather_drawn_actor_contract'),
                ('kind="leaves",actors={{actor="Kata_Weather_00",index=0},[3]={actor="Kata_Weather_01",index=2}}',
                 'weather_drawn_actor_contract'),
                ('kind="leaves",actors={{actor="Kata_Weather_00",index=1}}', 'weather_drawn_actor_identity'),
                (good + ',fade_when_camera_inside=1', 'weather_camera_fade_requires_boolean'),
                (good + ',exclusions={{center_cm={0,0,0},half_cm={0,1,1},yaw=0}}',
                 'weather_exclusion_requires_positive_half_extents'))):
            with self.subTest(bad=bad):
                self.run = self.root / f'bad{index}'
                self.run.mkdir()
                drawn = f'row.weather=nil;row.weather_drawn={{{bad}}};row.objectives='
                self.lua.globals().maps = self.catalog([self.add_adapter(DESCRIPTOR.replace('row.objectives=', drawn))])
                self.lua.globals().expected = error
                self.lua.execute(self.drawn_scene() + '''
          scan(gs,pc);scan(gs,pc)
          assert(#lines==1 and lines[1]:find('WEATHER_DRAWN_ERROR',1,true) and lines[1]:find(expected,1,true))
          for i=1,3 do assert(next(actors[i].StaticMeshComponent.vectors)==nil and not actors[i].hidden) end
                ''')

    def test_exclusions_reject_malformed_values_before_actor_setup(self):
        self.lua.globals().runtime = (ROOT / 'lua/weather.lua').as_posix()
        self.lua.execute('''
          local world={GetAddress=function()return 1 end}
          local gs={GetWorld=function()return world end,HasAuthority=function()return false end,
                    GetFullName=function()return 'Test:PersistentLevel.GS' end}
          local pc={GetWorld=gs.GetWorld,IsLocalPlayerController=function()return true end}
          function FindAllOf()error('unexpected actor setup') end
          local weather={kind='snow',actors={{actor='Snow00',index=0}}}
          local env={descriptors={{world='Test:',weather=weather}},valid=function(value)return value~=nil end,
                     report=function()end}
          local scan=assert(loadfile(runtime))()(env)
          local box={center_cm={0,0,0},half_cm={1,2,3},yaw=0}
          local function rejects(exclusions,fade,message)
            weather.exclusions=exclusions;weather.fade_when_camera_inside=fade
            local ok,err=pcall(scan,gs,pc)
            assert(not ok and err:find(message,1,true),err)
          end
          rejects('room',nil,'ordered_boxes')
          rejects({box,[3]=box},nil,'ordered_boxes')
          local tooMany={};for i=1,17 do tooMany[i]=box end
          rejects(tooMany,nil,'ordered_boxes')
          rejects({{center_cm={0/0,0,0},half_cm={1,2,3},yaw=0}},nil,'center_xyz')
          rejects({{center_cm={0,0,0},half_cm={1,2},yaw=0}},nil,'half_xyz')
          rejects({{center_cm={0,0,0},half_cm={1,2,math.huge},yaw=0}},nil,'half_xyz')
          rejects({{center_cm={0,0,0},half_cm={1,0,3},yaw=0}},nil,'positive_half_extents')
          rejects({{center_cm={0,0,0},half_cm={1,2,3},yaw='90'}},nil,'requires_yaw')
          rejects({},1,'fade_requires_boolean')
        ''')

    def test_static_descriptor_can_own_lighting_without_precipitation(self):
        world = f'{KATA.package}.{KATA.level}:'
        data = f'''
return {{format=1,map_id="{KATA.id}",package="{KATA.package}",world="{world}",
         weather={{kind="lighting",lighting={{actors={{"StormLight"}},intensity=2500}}}}}}
'''
        self.lua.globals().maps = self.catalog([self.add_adapter(data)])
        self.lua.globals().runtime = (ROOT / 'lua/weather.lua').as_posix()
        self.lua.execute('''
          local world={GetAddress=function()return 1 end}
          local row=maps.KatabaticT22026
          local pc={GetWorld=function()return world end,IsLocalPlayerController=function()return true end}
          local gs={GetWorld=pc.GetWorld,HasAuthority=function()return false end,
                    GetFullName=function()return row.world.."PersistentLevel.State" end}
          local light={Mobility=2,SetIntensity=function(self,value) self.intensity=value end}
          local actor={bReplicates=false,LightComponent=light,GetWorld=pc.GetWorld,
                       GetFullName=function()return "PointLight "..row.world.."PersistentLevel.StormLight" end}
          function FindAllOf(kind) assert(kind=="PointLight");return {actor} end
          function ExecuteInGameThreadWithDelay() error("lighting-only must not schedule precipitation") end
          local tick=assert(loadfile(runtime))()({descriptors=maps,valid=function(x)return x~=nil end,
                    scope=function()end,report=function()end})
          tick(gs,pc)
          assert(light.intensity==2500)
          light.intensity=1000
          tick(gs,pc)
          assert(light.intensity==1000)
        ''')

    def test_adapter_has_no_engine_or_filesystem_globals(self):
        adapter = self.add_adapter('return io.open("unexpected")')
        maps = self.catalog([adapter])
        self.assertIsNone(maps[KATA.id].weather)
        self.assertIsNone(maps[BLIZZARD.id].weather)

    def test_packaged_lighting_opt_out_without_weather(self):
        descriptor = '''return {descriptor=function(row)
            row.emergency_lighting=false
            return row
        end}'''
        maps = self.catalog([self.add_adapter(descriptor)])
        self.assertIs(maps[KATA.id].emergency_lighting, False)
        self.assertIsNone(maps[KATA.id].weather)
