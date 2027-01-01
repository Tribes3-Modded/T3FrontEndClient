"""Exercise the signed HUD dispatcher with the paired host's confirmed switch messages."""
import json
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

ROOT = Path(__file__).parent


class TeamSwitchNoticeTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime()
        self.factory = self.lua.execute((ROOT / 'runtime-fixes/mission_boundary_warning.lua').read_text(encoding='utf-8'))
        fixture = json.loads((ROOT / 'testdata/team_switch.json').read_text(encoding='utf-8'))
        self.fixture = self.lua.table_from(fixture, recursive=True)

    def exercise(self, scenario):
        self.lua.execute(r"""
        return function(factory,contract)
         local now,timer,rpc,shown,reports=10,nil,nil,{},{}
         local function object(name,world)
          return {GetAddress=function(o)return o end,GetFullName=function()return name end,
                  GetWorld=function()return world end}
         end
         local world,other=object('Map'),object('Next map')
         local function player(scene)
          local pc=object('Controller',scene)
          pc.IsLocalPlayerController=function()return true end
          pc.PlayerState,pc.Pawn=object('State',scene),object('Pawn',scene)
          return pc
         end
         local pc,remote=player(world),player(world)
         local function inventoryClock(owner,map)
          if owner==pc and map=='Map_A' then return now end
         end
         local path='/Script/Engine.PlayerController:ClientMessage'
         local fn=object('Function '..path)
         function fn:ForEachProperty(visit)
          for _,f in ipairs({{'StrProperty','S',0},{'NameProperty','Type',16},{'FloatProperty','MsgLifeTime',24}})do
           local field=object(f[1]..' '..path..':'..f[2])
           field.GetOffset_Internal=function()return f[3]end
           visit(field)
          end
         end
         function RegisterHook(name,_,callback)
          assert(name==path and not rpc,'one shared hook required')
          rpc=callback
          return 1,2
         end
         function ExecuteInGameThreadWithDelay(ms,callback)
          assert(ms==100 and not timer,'one shared timer required')
          timer=callback
          return 1
         end
         local function tick()
          local nextTick=assert(timer,'expected HUD timer')
          timer=nil
          nextTick()
         end
         local function arg(x)return {get=function()return x end}end
         local function receive(payload,tag,owner)
          rpc(arg(owner or pc),arg(payload),arg({ToString=function()return tag or contract.tag end}))
         end
         local panel=object('Canvas')
         panel.IsA=function()return true end
         function panel:AddChildToCanvas(block)
          block.parent=self
          local function ignore()end
          return {SetAnchors=function(_,a)block.y=a.Minimum.Y;shown[block.y]=block end,
                  SetAlignment=ignore,SetAutoSize=ignore,SetPosition=ignore,SetZOrder=ignore}
         end
         local function hud(owner)
          local overlay=object('/Engine/Transient.HUD',owner:GetWorld())
          overlay.Flags={GetParent=function()return panel end}
          overlay.GetOwningPlayer=function()return owner end
          return overlay
         end
         local overlays={hud(pc)}
         local marker=object('Flag limit',world)
         marker.ActorHasTag=function(_,tag)return tag=='T3MissionFlagMin' end
         local limits={}
         function FindAllOf(kind)return ({TargetPoint=limits,UI_Game_Overlays_C=overlays})[kind] end
         function StaticFindObject(name)return name==path and fn or {} end
         function StaticConstructObject(_,owner)
          local function ignore()end
          return {owner=owner,GetParent=function(o)return o.parent end,
                  RemoveFromParent=function(o)shown[o.y]=nil;o.parent=nil end,
                  SetText=function(o,value)o.text=value end,
                  SetVisibility=function(_,v)assert(v==4)end,SetColorAndOpacity=ignore,
                  SetShadowColorAndOpacity=ignore,SetShadowOffset=ignore}
         end
         function FText(text)return text end
         function FName(name)return name end
         local function start(enabled,crewHealth,stationReply,vehicleShape,visualsOnly,vehicleSpawn,vehicleWreck,vehiclePad,vehicleShot)
          local service=factory({valid=function(o)return o~=nil end,scope=function()end,
            now=function()return now end,boundary_warnings=enabled,crewHealth=crewHealth,stationReply=stationReply,vehicleShape=vehicleShape,vehicleSpawn=vehicleSpawn,vehicleWreck=vehicleWreck,
            inventoryClock=inventoryClock,vehiclePad=vehiclePad,vehicleShot=vehicleShot,
            report=function(event)reports[#reports+1]=event end})
          service(pc,pc.PlayerState,visualsOnly)
          return service
         end
         local first,second=contract.events[1],contract.events[2]
         local function news()return shown[0.70] and shown[0.70].text end
        """ + scenario + """
         assert(#reports==0,reports[1])
        end
        """)(self.factory, self.fixture)

    def test_spectator_shape_notifications_leave_other_hooks_dormant(self):
        self.exercise(r"""
         local seen={}
         local function reject() error('crew-only event') end
         start(true,reject,reject,function(owner,text)
          assert(owner==pc)
          seen[#seen+1]=text
         end,true,function(owner,id)
          assert(owner==pc and id=='42')
          seen.spawn=id
         end,function(owner,id)
          assert(owner==pc and id=='42')
          seen.wreck=id
         end,function(owner,id)
          assert(owner==pc and id=='west:pad')
          seen.pad=id
         end,function(owner,shot)
          assert(owner==pc and shot=='42|1|3|4|5|6|7|8')
          seen.shot=shot
         end)
         receive('bad','T3VehicleShotV1',remote)
         receive('42|1|3|4|5|6|7|8','T3VehicleShotV1')
         assert(seen.shot=='42|1|3|4|5|6|7|8')
         receive('east','T3VehiclePadV1',remote)
         receive('west:pad','T3VehiclePadV1')
         assert(seen.pad=='west:pad')
         receive('43','T3VehicleWreckV1',remote)
         receive('42','T3VehicleWreckV1')
         assert(seen.wreck=='42')
         receive('43','T3VehicleSpawnV1',remote)
         receive('42','T3VehicleSpawnV1')
         assert(seen.spawn=='42')
         receive('42|1|40|0|0|0','T3VehicleShapeV1',remote)
         receive('42|1|400|1000','T3VehicleHullV1')
         receive('grav_cycle|ready','T3VehicleStationV1')
         receive('42|2|40|10|0|0','T3VehicleShapeV1')
         assert(#seen==1 and seen[1]=='42|2|40|10|0|0' and not timer)
        """)

    def test_vehicle_poses_are_local_visual_events_only(self):
        self.exercise(r"""
         local n=0
         start(false,nil,nil,nil,true,function(owner,text,tag)
          assert(owner==pc and tag=='t3vehicleposev1' and text=='42|grav_cycle|2|0|0|0|0|-90|0')
          n=n+1
         end)
         receive('bad','T3VehiclePoseV1',remote)
         receive('42|grav_cycle|2|0|0|0|0|-90|0','T3VehiclePoseV1')
         assert(n==1)
        """)

    def test_vehicle_station_messages_do_not_cross_controllers_or_health_channel(self):
        self.exercise(r"""
         local seen={}
         start(false,function()error('leaked into HP')end,function(owner,text)
          assert(owner==pc)
          seen[#seen+1]=text
         end)
         receive('scout_flier|power','T3VehicleStationV1',remote)
         receive('scout_flier|power','T3VehicleStationV2')
         receive('scout_flier|ready','T3VehicleStationV1')
         assert(#seen==1 and seen[1]=='scout_flier|ready' and not timer)
        """)

    def test_crew_health_uses_shared_local_hook_even_with_warnings_off(self):
        self.exercise(r"""
         local seen={}
         start(false,function(owner,text)
          assert(owner==pc)
          seen[#seen+1]=text
         end)
         local tag='T3VehicleHullV1'
         receive('91|0|1500|1500',tag,remote)
         receive('91|0|1500|1500','T3VehicleHullV2')
         pc.PlayerState.GetWorld=function()return other end
         receive('91|0|1500|1500',tag)
         pc.PlayerState.GetWorld=function()return world end
         receive('91|1|1200|1500',tag)
         receive({ToString=function()return '91|2|700|1500' end},tag:lower())
         assert(#seen==2 and seen[1]=='91|1|1200|1500' and seen[2]=='91|2|700|1500' and not timer)
         receive(first.payload);tick()
         assert(news()==first.text and #seen==2)
        """)

    def test_guard_station_notice_survives_respawn_and_preserves_team_news(self):
        self.exercise(r"""
         start(false)
         local kind='T3StationClassOffV1'
         receive('off',kind,remote)
         receive('untrusted text',kind)
         pc.PlayerState.GetWorld=function()return other end
         receive('off',kind)
         pc.PlayerState.GetWorld=function()return world end
         assert(not timer)
         pc.PlayerState.r_bDead,pc.Pawn=true,nil
         receive('off',kind)
         tick()
         assert(shown[0.62].text=='Station class change is off for the rest of this match.')
         now=13
         pc.PlayerState.r_bDead,pc.Pawn=false,object('Respawn',world)
         receive(first.payload)
         receive('off',kind)
         tick()
         assert(shown[0.62] and news()==first.text)
         now=16;tick()
         assert(not shown[0.62] and news()==first.text)
         now=17;tick()
         assert(not timer and not news())
        """)

    def test_guard_station_wait_counts_up_to_the_next_second_and_expires(self):
        self.exercise(r"""
         start(false)
         local tag='T3InventoryLockV1'
         receive('Map_A|10000|12250',tag)
         tick()
         assert(shown[0.54].text=='Inventory station ready in 3 s')
         now=10.25;tick()
         assert(shown[0.54].text=='Inventory station ready in 2 s')
         now=11.5
         receive('Map_A|10000|30000',tag)
         tick()
         assert(shown[0.54].text=='Inventory station ready in 1 s')
         now=12.25;tick()
         assert(not timer and not shown[0.54])
         receive({ToString=function()return 'Map_A|12250|27250'end},tag)
         receive('off','T3StationClassOffV1')
         receive(first.payload)
         tick()
         assert(shown[0.54].text=='Inventory station ready in 15 s' and shown[0.62] and news()==first.text)
         now=16.25;tick()
         assert(not shown[0.54] and shown[0.62] and not news())
        """)

    def test_guard_station_wait_clock_and_body_faults_do_not_hide_team_news(self):
        self.exercise(r"""
         start(false)
         local tag='T3InventoryLockV1'
         receive('Map_A|10000|130000',tag)
         for i=1,41 do tick() end
         assert(not timer and not shown[0.54])
         now=12
         receive('Map_A|12000|15000',tag)
         receive(first.payload);tick()
         assert(shown[0.54] and news()==first.text)
         function pc.Pawn:GetWorld() error('lost') end
         tick()
         assert(not shown[0.54] and news()==first.text)
        """)

    def test_guard_station_wait_ignores_stale_and_unrelated_messages(self):
        self.exercise(r"""
         local service=start(false,nil,nil,nil,true)
         local tag='T3InventoryLockV1'
         local good='Map_A|10000|12000'
         receive(good,tag)
         assert(not timer)
         service(pc,pc.PlayerState)
         receive(good,tag,remote)
         receive(good,'T3InventoryLockV2')
         for _,bad in ipairs({'1','arbitrary text','Map_B|10000|12000','Map_A|7000|12000',
              'Map_A|10000|130001','Map_A|10000|10000','Map_A|11000|13000','Map_A|9999|10000',
              'Map_A|10000|10001|more'}) do receive(bad,tag) end
         assert(not timer)
         receive(good,tag);tick();assert(shown[0.54])
         pc.PlayerState.r_bDead=true;tick()
         assert(not timer and not shown[0.54])
         pc.PlayerState.r_bDead=false;now=11
         receive('Map_A|11000|12000',tag);tick();assert(shown[0.54])
         pc.GetWorld=function()return other end
         tick()
         assert(not timer and not shown[0.54])
        """)

    def test_guard_station_notice_stops_on_travel_and_skips_spectators(self):
        self.exercise(r"""
         local kind='T3StationClassOffV1'
         local service=start(true,nil,nil,nil,true)
         receive('off',kind)
         assert(not timer)
         service(pc,pc.PlayerState)
         receive({ToString=function()return 'off' end},kind)
         tick()
         assert(shown[0.62])
         pc.GetWorld=function()return other end
         tick()
         assert(not timer and not shown[0.62])
        """)

    def test_confirmed_moves_without_boundary_markers_or_a_living_pawn(self):
        self.exercise(r"""
         start(true)
         assert(not timer)
         pc.PlayerState.r_bDead,pc.Pawn=true,nil
         overlays={hud(remote),hud(pc)}
         receive(first.payload);tick()
         assert(news()==first.text and shown[0.70].owner==overlays[2])
         pc.PlayerState.r_bDead,pc.Pawn=false,object('Respawn',world)
         now=11
         receive({ToString=function()return second.payload end});tick()
         assert(news()==second.text)
         now=now+contract.seconds-1
         receive(first.payload);receive(second.payload);tick()
         assert(news()==second.text)
         now=now+1;tick()
         assert(not news() and not timer)
         receive(second.payload)
         assert(not timer,'a duplicate must not extend or replay the notice')
        """)

    def test_disabled_warnings_still_allow_switches_and_skip_invalid_messages(self):
        self.exercise(r"""
         limits={marker}
         start(false)
         receive('', 'T3FlagBoundaryDrop')
         receive('OUT OF BOUNDS  ·  RETURN WITHIN 4 s','T3BoundaryPlayer')
         receive(first.payload,'Other')
         receive(first.payload,nil,remote)
         pc.PlayerState.GetWorld=function()return other end
         receive(first.payload)
         pc.PlayerState.GetWorld=function()return world end
         for _,payload in ipairs({'0|B|No','01|A|No','9999999999|B|No','1|P|No','1|D|No','1|A|',
              '1|A| A','1|A|A ','1|A|<A','1|A|A>','1|A|A|B','1|A|A\0B','1|A|A\nB','1|A|A\127',
              '1|A|A\255','1|A|'..string.rep('x',97)})do receive(payload) end
         assert(not timer and not news())
         receive(first.payload);tick()
         assert(news()==first.text and not shown[0.36])
         local name=string.rep('é',48)
         receive('999999999|A|'..name);tick()
         assert(news()==name..' switched to Team A')
        """)

    def test_only_the_current_players_hud_can_display_a_notice(self):
        self.exercise(r"""
         start(true)
         overlays={hud(remote)}
         receive(first.payload);tick()
         assert(not news())
         local mine=hud(pc)
         mine.Players,mine.Flags=mine.Flags,nil
         overlays[2]=mine
         tick()
         assert(news()==first.text)
         pc.PlayerState.GetWorld=function()return other end
         tick()
         assert(not news() and not timer)
         pc.PlayerState.GetWorld=function()return world end
         receive(first.payload)
         assert(not timer,'stale notice must not replay')
        """)

    def test_travel_and_controller_replacement_retire_stale_notices(self):
        self.exercise(r"""
         local service=start(true)
         receive(first.payload);tick()
         local old=pc
         pc=player(world)
         overlays={hud(pc)}
         service(pc,pc.PlayerState)
         tick() -- callback from the replaced controller
         receive(first.payload)
         receive(second.payload,nil,old)
         assert(not timer and not news())
         receive(second.payload);tick()
         assert(news()==second.text)
         pc.GetWorld=function()return other end
         tick()
         assert(not timer and not news())
         old,pc=pc,player(other)
         overlays={hud(pc)}
         service(pc,pc.PlayerState)
         receive(second.payload,nil,old)
         assert(not timer)
         receive(first.payload);tick()
         assert(news()==first.text,'new worlds restart the sequence')
        """)

    def test_safety_warning_remains_visible_and_owns_its_timer(self):
        self.exercise(r"""
         limits={marker}
         start(true)
         receive('', 'T3FlagBoundaryGrace')
         receive(first.payload);tick()
         local safety=assert(shown[0.36])
         assert(safety.text:find('RETURN TO THE FLAG AREA',1,true) and news()==first.text)
         now=now+contract.seconds;tick()
         assert(not news() and shown[0.36]==safety and timer)
         overlays[1].GetOwningPlayer=function()error('unavailable team HUD') end
         receive(second.payload);tick()
         assert(not news() and shown[0.36]==safety and timer)
         receive('', 'T3FlagBoundaryGraceCleared');tick()
         assert(not shown[0.36])
         assert(table.remove(reports,1)=='MISSION_FLAG_LIMIT_GRACE_NOTICE_RECEIVED')
         assert(table.remove(reports,1)=='MISSION_FLAG_LIMIT_GRACE_NOTICE_CLEARED')
        """)
