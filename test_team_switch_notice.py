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
         local function start(enabled)
          local service=factory({valid=function(o)return o~=nil end,scope=function()end,
            now=function()return now end,boundary_warnings=enabled,
            report=function(event)reports[#reports+1]=event end})
          service(pc,pc.PlayerState)
          return service
         end
         local first,second=contract.events[1],contract.events[2]
         local function news()return shown[0.70] and shown[0.70].text end
        """ + scenario + """
         assert(#reports==0,reports[1])
        end
        """)(self.factory, self.fixture)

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
