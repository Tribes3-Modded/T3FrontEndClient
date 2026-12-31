"""TA's camera weather and weather zones in game (T3FrontEndClient#786, Tribes3MapTool#558, #559): the client shows
the map's camera weather layers in front of the camera, stops them while the pawn touches a weather zone, and starts
that zone's doorway emitters for this player only, never on a timer for everyone."""

import hashlib
from pathlib import Path
import shutil
import tempfile
import unittest

from lupa.lua54 import LuaRuntime

from client_entry import write_map_definitions
from community_maps import MapDefinition

ROOT = Path(__file__).resolve().parent
RUNTIME = (ROOT / 'lua/weather.lua').as_posix()

# Katabatic's zone 2: one brush, a 400 x 200 x 300 cm box from the origin, with its doorway snow.
BOX = ('{{-1,0,0,0},{1,0,0,400},{0,-1,0,0},{0,1,0,200},{0,0,-1,0},{0,0,1,300}}')
CORNERS = '{' + ','.join(f'{{{x},{y},{z}}}' for x in (0, 400) for y in (0, 200) for z in (0, 300)) + '}'
PIECE = '{vertices_cm=' + CORNERS + ',planes=' + BOX + '}'
CAMERA = ('{kind="snow",distance_cm=571.4,follow_rotation=false,'
          'actors={{actor="TACameraWeather_0",index=0},{actor="TACameraWeather_1",index=1}},'
          'areas={{id="Katabatic_Ter.TrWeatherVolume_2",weather_off=true,emitters={"TAZoneEffect_emitter_64_0"},'
          'pieces={' + PIECE + '}}}}')
NAMES = ('TACameraWeather_0', 'TACameraWeather_1', 'TAZoneEffect_emitter_64_0', 'Snow00')
DOORS = ('TAZoneEffect_emitter_64_0', 'TAZoneEffect_emitter_82_0', 'TAZoneEffect_emitter_83_0')
CAMERA_THREE_DOORS = CAMERA.replace('emitters={"TAZoneEffect_emitter_64_0"}',
                                    'emitters={' + ','.join(f'"{name}"' for name in DOORS) + '}')

SCENE = '''
  world_name='/Game/Community/Kata.Kata:'
  local world={GetAddress=function()return 1 end}
  local getWorld=function()return world end
  gs={GetWorld=getWorld,HasAuthority=function()return false end,
      GetFullName=function()return world_name..'PersistentLevel.GS' end}
  camera_at={X=1000,Y=0,Z=150};turn={Pitch=0,Yaw=90,Roll=0}
  pawn_at={X=5000,Y=0,Z=150}
  local capsule={GetScaledCapsuleRadius=function()return 40 end,GetScaledCapsuleHalfHeight=function()return 90 end}
  pawn={CapsuleComponent=capsule,K2_GetActorLocation=function()return pawn_at end}
  pc={GetWorld=getWorld,IsLocalPlayerController=function()return true end,Pawn=pawn,
      PlayerCameraManager={GetCameraLocation=function()return camera_at end,
                           GetCameraRotation=function()return turn end}}
  actors={}
  for i,label in ipairs(names)do
    local body={vectors={},since={},untils={},timer={}}
    -- The cooked timer the Map Tool gave a zone emitter (15 s), read back from its material.
    local cooked={['Effect interval']=15,['Effect time on']=0,['Effect first fire']=0}
    function body:GetMaterial(i)
      if cooked_unreadable then error('no material') end
      return {K2_GetScalarParameterValue=function(_,name)
        if body.timer[name]~=nil then return body.timer[name] end
        return cooked[name] end}
    end
    function body:GetCollisionEnabled()return 0 end
    function body:SetVectorParameterValueOnMaterials(name,value)self.vectors[name]=value end
    function body:SetScalarParameterValueOnMaterials(name,value)
      if name=='Effect since' then self.since[#self.since+1]=value
      elseif name=='Effect until' then self.untils[#self.untils+1]=value
      elseif name=='Effect interval' or name=='Effect time on' or name=='Effect first fire' then self.timer[name]=value
      else error('unexpected parameter '..tostring(name)) end
    end
    local actor={StaticMeshComponent=body,GetWorld=getWorld,hidden=true,moves={},
                 GetFullName=function()return 'StaticMeshActor '..world_name..'PersistentLevel.'..label end}
    function actor:SetActorHiddenInGame(hidden)self.hidden=hidden end
    function actor:K2_TeleportTo(at,rotation)self.moves[#self.moves+1]={at=at,rotation=rotation};return true end
    actors[label]=actor
  end
  local list={}
  for _,label in ipairs(names)do list[#list+1]=actors[label] end
  t,nextTick=10,nil
  function FindAllOf(kind)return kind=='StaticMeshActor' and list or {} end
  function FName(name)return name end
  function StaticFindObject()return {GetTimeSeconds=function()return t end} end
  function ExecuteInGameThreadWithDelay(_,callback)nextTick=callback end
  function step(delta)t=t+delta;nextTick() end
  function last(values)return values[#values] end
  function back_on_timer(label)
    local door=actors[label or 'TAZoneEffect_emitter_64_0']
    local mesh=door.StaticMeshComponent
    assert(not door.hidden,'door hidden')
    assert(mesh.timer['Effect interval']==15 and mesh.timer['Effect time on']==0 and mesh.timer['Effect first fire']==0)
    assert(last(mesh.since)==-1e9 and last(mesh.untils)==1e9)
  end
  lines={}
  scan=assert(loadfile(runtime))()({descriptors=maps,valid=function(x)return x~=nil and not(type(x)=='table' and rawget(x,'invalid'))end,
              scope=function()end,report=function(line)lines[#lines+1]=line end})
'''


class CameraWeatherTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime()
        self.lua.globals().runtime = RUNTIME
        self.lua.globals().names = self.lua.table_from(NAMES)

    def scene(self, camera=CAMERA, extra=''):
        self.lua.execute(f'''maps={{Kata={{name="Kata",world="/Game/Community/Kata.Kata:",weather_camera={camera}}}}}
          {extra}''')
        self.lua.execute(SCENE)

    def test_camera_weather_follows_the_camera_and_starts_when_the_map_does(self):
        self.scene()
        self.lua.execute('''
          scan(gs,pc);scan(gs,pc)
          assert(#lines==1 and lines[1]=='WEATHER_CAMERA_READY|kind=snow|layers=2|areas=1|emitters=1|local_cosmetic=true',lines[1])
          local snow=actors.TACameraWeather_0
          assert(not snow.hidden and not actors.TAZoneEffect_emitter_64_0.hidden and actors.Snow00.hidden)
          step(0)
          -- TA's DistFromCamera along the view (yaw 90: +Y); m_bUpdateRotation off keeps its own rotation.
          local move=last(snow.moves)
          assert(math.abs(move.at.X-1000)<1e-9 and math.abs(move.at.Y-571.4)<1e-9 and move.at.Z==150)
          assert(move.rotation.Yaw==0 and move.rotation.Pitch==0)
          assert(last(snow.StaticMeshComponent.since)==10 and last(snow.StaticMeshComponent.untils)==1e9)
          -- The zone's emitter draws nothing for a player outside.
          local door=actors.TAZoneEffect_emitter_64_0.StaticMeshComponent
          assert(last(door.since)==1e9 and #door.since==1)
          -- Moving at 400 cm/s carries the world-space sprites back by that speed.
          camera_at={X=1100,Y=0,Z=150};step(.25)
          assert(snow.StaticMeshComponent.vectors['Effect carry'].X==400)
          assert(actors.TACameraWeather_1.StaticMeshComponent.vectors['Effect carry'].X==400)
        ''')

    def test_a_zone_stops_the_weather_and_starts_its_doorway_snow_for_this_player_only(self):
        self.scene()
        self.lua.execute('''
          scan(gs,pc);step(0)
          local snow=actors.TACameraWeather_0.StaticMeshComponent
          local door=actors.TAZoneEffect_emitter_64_0.StaticMeshComponent
          -- 30 cm beyond the wall: the pawn's 40 cm radius touches the brush, as TA's Touch did.
          pawn_at={X=430,Y=100,Z=150};step(1)
          assert(last(snow.since)==10 and last(snow.untils)==11)
          assert(last(door.since)==11 and last(door.untils)==1e9)
          pawn_at={X=200,Y=100,Z=150};step(1)
          assert(#door.since==2 and #snow.since==3)  -- nothing switches while inside
          -- Leaving: the doorway snow stops (its live sprites finish), the weather starts afresh.
          -- Leaving needs the pawn's reach plus the 20 cm edge band clear of the wall.
          pawn_at={X=461,Y=100,Z=150};step(1)
          assert(last(door.since)==11 and last(door.untils)==13)
          assert(last(snow.since)==13 and last(snow.untils)==1e9)
          -- No pawn (dead or spectating): in no zone.
          pawn_at={X=200,Y=100,Z=150};step(1)
          assert(last(snow.untils)==14)
          pc.Pawn=nil;step(1)
          assert(last(snow.since)==15 and last(snow.untils)==1e9 and last(door.untils)==15)
        ''')

    def test_the_doorway_snow_leaves_its_timer_when_this_starter_takes_it_over(self):
        # The Map Tool places zone emitters on their timer so an older Starter still shows them (Tribes Ascend
        # review of Tribes3MapTool ca2aa56); this Starter stops that timer before it switches them per player.
        self.scene()
        self.lua.execute('''
          scan(gs,pc);step(0)
          local door=actors.TAZoneEffect_emitter_64_0.StaticMeshComponent
          assert(door.timer['Effect interval']==0 and door.timer['Effect time on']==0
                 and door.timer['Effect first fire']==0)
          assert(next(actors.TACameraWeather_0.StaticMeshComponent.timer)==nil)
        ''')

    def test_after_the_last_failed_try_the_doorway_snow_plays_on_its_timer(self):
        # Coordinator, Dec 23: an error costs only the camera weather, never what an older Starter shows.
        self.scene()
        self.lua.execute('''
          actors.TACameraWeather_0.K2_TeleportTo=function()return false end
          for _=1,4 do scan(gs,pc);step(.05) end
          back_on_timer()
        ''')

    def test_a_set_up_error_after_the_takeover_puts_the_timer_back_and_counts_a_try(self):
        # Tribes Ascend review of 785a97b: an error inside the set-up after the emitters' timer was stopped must
        # restore it, and be retried like any other failure.
        self.scene()
        self.lua.execute('''
          local mesh=actors.TAZoneEffect_emitter_64_0.StaticMeshComponent
          local set=mesh.SetScalarParameterValueOnMaterials
          local fail=true
          mesh.SetScalarParameterValueOnMaterials=function(self,name,value)
            if fail and name=='Effect first fire' and value==0 and not mesh.broke then
              mesh.broke=true;error('set-up broke') end
            return set(self,name,value)
          end
          scan(gs,pc)
          assert(lines[1]:find('WEATHER_CAMERA_ERROR|',1,true) and lines[1]:find('set-up broke',1,true),lines[1])
          back_on_timer()
          assert(actors.TACameraWeather_0.hidden)
          fail=false
          scan(gs,pc)
          assert(lines[2]:find('WEATHER_CAMERA_READY',1,true),lines[2])
        ''')

    def test_an_error_on_the_second_of_three_doorways_puts_all_three_back_on_their_timer(self):
        # Coordinator and Tribes Ascend, Dec 23: an error partway through the takeover must restore the emitters
        # already taken over, and count as a try.
        self.lua.globals().names = self.lua.table_from(NAMES + DOORS[1:])
        self.scene(CAMERA_THREE_DOORS)
        self.lua.execute('''
          local mesh=actors.TAZoneEffect_emitter_82_0.StaticMeshComponent
          local set=mesh.SetScalarParameterValueOnMaterials
          mesh.SetScalarParameterValueOnMaterials=function(self,name,value)
            if name=='Effect interval' and value==0 and not mesh.broke then mesh.broke=true;error('second broke') end
            return set(self,name,value)
          end
          scan(gs,pc)
          assert(lines[1]:find('WEATHER_CAMERA_ERROR|',1,true) and lines[1]:find('second broke',1,true),lines[1])
          for _,label in ipairs({'TAZoneEffect_emitter_64_0','TAZoneEffect_emitter_82_0','TAZoneEffect_emitter_83_0'})do
            back_on_timer(label)
          end
          scan(gs,pc)
          assert(lines[2]:find('WEATHER_CAMERA_READY',1,true),lines[2])
        ''')

    def test_a_first_tick_that_cannot_be_scheduled_puts_the_timer_back_and_counts_a_try(self):
        # Tribes Ascend's probe: an error after the takeover, before the first tick runs, went past stop().
        self.scene()
        self.lua.execute('''
          local schedule=ExecuteInGameThreadWithDelay
          ExecuteInGameThreadWithDelay=function()error('no scheduler') end
          scan(gs,pc)
          assert(lines[#lines]:find('WEATHER_CAMERA_ERROR|',1,true) and lines[#lines]:find('no scheduler',1,true))
          back_on_timer()
          assert(actors.TACameraWeather_0.hidden)
          ExecuteInGameThreadWithDelay=schedule
          scan(gs,pc)
          assert(lines[#lines]:find('WEATHER_CAMERA_READY',1,true),lines[#lines])
        ''')

    def test_a_first_tick_that_never_schedules_leaves_the_doorway_snow_on_its_timer_after_the_last_try(self):
        # Tribes Ascend's probe2: the step after the takeover fails every time; after the last try the doorway
        # snow must still play on its timer.
        self.scene()
        self.lua.execute('''
          ExecuteInGameThreadWithDelay=function()error('no scheduler') end
          for _=1,4 do scan(gs,pc) end
          back_on_timer()
          assert(actors.TACameraWeather_0.hidden)
        ''')

    def test_an_unreadable_timer_leaves_the_doorway_snow_alone(self):
        self.scene()
        self.lua.execute('''
          cooked_unreadable=true
          scan(gs,pc);step(0)
          local door=actors.TAZoneEffect_emitter_64_0.StaticMeshComponent
          assert(next(door.timer)==nil and #door.since==0)
          assert(lines[1]:find('WEATHER_CAMERA_EMITTERS_KEPT|',1,true),lines[1])
          cooked_unreadable=nil
        ''')

    def test_an_error_mid_match_hides_the_weather_puts_the_doorway_snow_on_its_timer_and_sets_it_up_again(self):
        # Review of bf820c4: a failure once left the layers hanging in the air and the weather off for the match.
        self.scene()
        self.lua.execute('''
          scan(gs,pc);step(0)
          local snow=actors.TACameraWeather_0
          snow.K2_TeleportTo=function()return false end
          step(.05)
          assert(lines[2]:find('WEATHER_CAMERA_ERROR|',1,true) and lines[2]:find('weather_camera_move_failed',1,true))
          for _,label in ipairs({'TACameraWeather_0','TACameraWeather_1'})do
            assert(actors[label].hidden,label)
          end
          back_on_timer()
          snow.K2_TeleportTo=function(self,at,rotation)self.moves[#self.moves+1]={at=at};return true end
          scan(gs,pc)
          assert(lines[3]:find('WEATHER_CAMERA_READY',1,true) and not snow.hidden)
          step(.05)
          assert(#lines==3)
        ''')

    def test_a_replaced_controller_in_the_same_world_hides_the_weather(self):
        self.scene()
        self.lua.execute('''
          scan(gs,pc);step(0)
          rawset(pc,'invalid',true)
          step(.05)
          assert(lines[2]:find('weather_camera_context_lost',1,true),lines[2])
          for _,label in ipairs({'TACameraWeather_0','TACameraWeather_1'})do
            assert(actors[label].hidden,label)
          end
          back_on_timer()
          rawset(pc,'invalid',nil)
          scan(gs,pc)
          assert(lines[3]:find('WEATHER_CAMERA_READY',1,true) and not actors.TACameraWeather_0.hidden)
        ''')

    def test_a_failing_setup_stops_retrying_after_three_tries(self):
        self.scene()
        self.lua.execute('''
          actors.TACameraWeather_0.K2_TeleportTo=function()return false end
          for n=1,5 do scan(gs,pc);if nextTick then step(.05);nextTick=nil end end
          local errors=0
          for _,line in ipairs(lines)do if line:find('WEATHER_CAMERA_ERROR',1,true)then errors=errors+1 end end
          assert(errors==3,errors)
        ''')

    def test_a_vehicle_pawn_switches_the_zones_by_its_own_cylinder(self):
        self.scene()
        self.lua.execute('''
          -- A vehicle has no capsule: reading it raises, and its own collision cylinder is used instead.
          local vehicle=setmetatable({K2_GetActorLocation=function()return pawn_at end,
                                      GetSimpleCollisionRadius=function()return 300 end,
                                      GetSimpleCollisionHalfHeight=function()return 100 end},
                                     {__index=function(_,key)error('no property '..key)end})
          pc.Pawn=vehicle
          scan(gs,pc);step(0)
          local snow=actors.TACameraWeather_0.StaticMeshComponent
          assert(last(snow.untils)==1e9)
          pawn_at={X=650,Y=100,Z=150};step(1)
          assert(#lines==1 and last(snow.untils)==11,lines[2])
          -- A pawn that gives no reach is tested as a point and never stops the weather.
          pc.Pawn=setmetatable({K2_GetActorLocation=function()return pawn_at end},
                               {__index=function(_,key)error('no property '..key)end})
          step(1)
          assert(#lines==1 and last(snow.since)==12 and last(snow.untils)==1e9)
        ''')

    def test_standing_on_a_zone_edge_does_not_flicker(self):
        self.scene()
        self.lua.execute('''
          scan(gs,pc);step(0)
          local snow=actors.TACameraWeather_0.StaticMeshComponent
          local before=#snow.since
          -- The pawn's 40 cm radius reaches the wall at x=440; it wobbles 1 cm either side for 60 frames.
          for n=1,60 do pawn_at={X=n%2==0 and 439 or 441,Y=100,Z=150};step(1/60) end
          assert(#snow.since-before<=2,#snow.since-before)
        ''')

    def test_a_far_area_is_never_plane_tested(self):
        self.scene()
        self.lua.execute('''
          -- Planes that would claim every point: only the corners' bounding box keeps a far player out.
          maps.Kata.weather_camera.areas[1].pieces[1].planes={{1,0,0,1e7},{-1,0,0,1e7},{0,1,0,1e7},{0,-1,0,1e7}}
          scan(gs,pc);step(0)
          pawn_at={X=90000,Y=90000,Z=150};step(.05)
          local snow=actors.TACameraWeather_0.StaticMeshComponent
          assert(last(snow.since)==10 and last(snow.untils)==1e9)
        ''')

    def test_a_still_camera_writes_the_carry_once(self):
        self.scene()
        self.lua.execute('''
          scan(gs,pc);step(0)
          local writes=0
          local body=actors.TACameraWeather_0.StaticMeshComponent
          local set=body.SetVectorParameterValueOnMaterials
          body.SetVectorParameterValueOnMaterials=function(self,name,value)writes=writes+1;set(self,name,value)end
          for n=1,10 do step(.016) end
          assert(writes==0,writes)
          camera_at={X=1010,Y=0,Z=150};step(.02)
          assert(writes==1)
        ''')

    def test_a_teleport_starts_the_weather_afresh(self):
        self.scene()
        self.lua.execute('''
          scan(gs,pc);step(0)
          local snow=actors.TACameraWeather_0.StaticMeshComponent
          camera_at={X=90000,Y=0,Z=150};step(.05)
          assert(last(snow.since)==10.05 and snow.vectors['Effect carry'].X==0)
        ''')

    def test_weather_off_never_shows_it(self):
        self.scene(extra='maps.Kata.weather_off=true')
        self.lua.execute('''
          scan(gs,pc)
          assert(#lines==1 and lines[1]:find('WEATHER_OFF_READY',1,true) and nextTick==nil,lines[1])
          for _,label in ipairs(names)do assert(actors[label].hidden) end
        ''')

    def test_weather_off_hides_cooked_doorways_without_taking_over_their_timers(self):
        self.lua.globals().names = self.lua.table_from(NAMES + DOORS[1:])
        self.scene(CAMERA_THREE_DOORS, extra='maps.Kata.weather_off=true')
        self.lua.execute('''
          -- Map Tool #559 cooks the doorway effects visible and on their own timer for older clients.
          for _,name in ipairs(names)do actors[name].hidden=false end
          actors.TACameraWeather_0.hidden=true;actors.TACameraWeather_1.hidden=true
          scan(gs,pc);scan(gs,pc)
          for _,name in ipairs(names)do
            local actor=actors[name]
            assert(actor.hidden==(name~='Snow00'),name)
            assert(#actor.moves==0 and next(actor.StaticMeshComponent.timer)==nil)
          end
          assert(#lines==1 and lines[1]:find('WEATHER_OFF_READY',1,true) and nextTick==nil)
        ''')

    def test_weather_off_skips_unsafe_or_foreign_camera_effects(self):
        self.lua.globals().names = self.lua.table_from(NAMES + DOORS[1:])
        self.scene(CAMERA_THREE_DOORS, extra='maps.Kata.weather_off=true')
        self.lua.execute('''
          for _,name in ipairs(names)do actors[name].hidden=false end
          actors.TAZoneEffect_emitter_64_0.bReplicates=true
          function actors.TAZoneEffect_emitter_82_0.StaticMeshComponent:GetCollisionEnabled()return 1 end
          function actors.TAZoneEffect_emitter_83_0:GetWorld()return {GetAddress=function()return 2 end} end
          scan(gs,pc)
          for _,name in ipairs(names)do
            assert(actors[name].hidden==(name:find('TACameraWeather_',1,true)==1),name)
          end
          assert(nextTick==nil)
        ''')

    def test_a_map_never_shows_two_kinds_of_weather(self):
        self.scene(extra='maps.Kata.weather_drawn={kind="leaves",actors={{actor="Snow00",index=0}}}')
        self.lua.execute('''
          scan(gs,pc)
          assert(lines[1]=='WEATHER_CAMERA_ERROR|weather_camera_beside_other_weather',lines[1])
          assert(actors.TACameraWeather_0.hidden and #actors.TACameraWeather_0.StaticMeshComponent.since==0)
        ''')

    def test_an_older_level_without_the_actors_is_left_alone(self):
        self.lua.globals().names = self.lua.table_from(('TACameraWeather_0', 'Snow00'))
        self.scene()
        self.lua.execute('''
          scan(gs,pc)
          assert(lines[1]=='WEATHER_CAMERA_UNAVAILABLE|map=Kata|reason=missing_cooked_actors',lines[1])
          assert(actors.TACameraWeather_0.hidden and nextTick==nil)
        ''')

    def test_malformed_camera_weather_is_refused_before_actor_setup(self):
        good = CAMERA[1:-1]
        for bad, error in (
                ('kind="Snow"', 'weather_camera_requires_its_kind'),
                ('distance_cm=-1', 'weather_parameter_out_of_range'),
                ('follow_rotation=0', 'weather_camera_rotation_requires_boolean'),
                ('actors={}', 'weather_camera_actor_contract'),
                ('actors={{actor="TACameraWeather_0",index=1}}', 'weather_camera_actor_identity'),
                ('areas={{id="a",weather_off=1,emitters={},pieces={}}}', 'weather_camera_area_switch_requires_boolean'),
                ('areas={{id="a",weather_off=true,emitters={},pieces={}}}', 'weather_camera_area_requires_pieces'),
                ('areas={{id="a",weather_off=true,emitters={},pieces={{vertices_cm=' + CORNERS + ',planes={{0,0,2,1},'
                 '{0,0,1,1},{0,0,1,1},{0,0,1,1}}}}}}', 'weather_camera_area_piece'),
                ('areas={{id="a",weather_off=true,emitters={},pieces={{vertices_cm={},planes=' + BOX + '}}}}',
                 'weather_camera_area_piece'),
                ('areas={{id="a",weather_off=true,emitters={"TACameraWeather_0"},pieces={' + PIECE + '}}}',
                 'weather_camera_area_emitter_is_a_layer'),
                ('areas={{id="a b",weather_off=true,emitters={},pieces={' + PIECE + '}}}',
                 'weather_camera_area_identity')):
            with self.subTest(bad=bad):
                self.setUp()
                self.scene('{' + good + ',' + bad + '}')
                self.lua.globals().expected = error
                self.lua.execute('''
          scan(gs,pc)
          assert(#lines==1 and lines[1]:find('WEATHER_CAMERA_ERROR',1,true) and lines[1]:find(expected,1,true),lines[1])
          for _,label in ipairs(names)do assert(actors[label].hidden) end
                ''')


class CatalogTest(unittest.TestCase):
    def test_a_map_tool_export_passes_its_camera_weather_to_the_game(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / 'lua').mkdir()
            shutil.copyfile(ROOT / 'lua/community_maps.lua', root / 'lua/community_maps.lua')
            run = root / 'run'
            run.mkdir()
            kata = MapDefinition('DMW_Katabatic_TA', 'Katabatic', 'DMW_Katabatic_TA', 'Arena_DMW_Katabatic_TA_P')
            world = f'{kata.package}.{kata.level}:'
            source = (f'return {{format=1,map_id={kata.id!r},package={kata.package!r},world={world!r},'
                      f'weather_camera={CAMERA}}}').encode()
            name = f'lua/{kata.id}/objectives.lua'
            (root / name).parent.mkdir()
            (root / name).write_bytes(source)
            row = dict(path=name, bytes=len(source), sha256=hashlib.sha256(source).hexdigest())
            path = write_map_definitions(root, run, {kata.id: kata}, kata, {'files': [row]})
            data = LuaRuntime().execute(path.read_text(encoding='utf-8'))[kata.id]
            self.assertEqual(data.weather_camera.kind, 'snow')
            self.assertEqual(data.weather_camera.areas[1].emitters[1], 'TAZoneEffect_emitter_64_0')


if __name__ == '__main__':
    unittest.main()
