"""Exercise the late-binding adapter around the retail world flag widgets."""
from pathlib import Path
import json
import tempfile
import unittest

from lupa.lua54 import LuaRuntime


SOURCE = Path(__file__).with_name('lua') / 'client.lua'
FIXTURE = r'''
local f={flags={},stands={},overlays={},now=0,hooks={},cvars={['r.ScreenPercentage']=100}}
local libraries={
    ['/Script/UMG.Default__WidgetLayoutLibrary']={},
    ['/Script/Engine.Default__KismetSystemLibrary']={},
    ['/Script/Topaz.TopPickup_Flag']={},
    ['/Script/Topaz.TopFlagStand']={},
    ['/Game/Topaz/Game/Objectives/BP_FlagStand.BP_FlagStand_C']={},
    ['/Script/Engine.Default__GameplayStatics']={},
}
local kismet=libraries['/Script/Engine.Default__KismetSystemLibrary']
function kismet:GetConsoleVariableFloatValue(key) return f.cvars[key] end
local function StaticFindObject(path) return libraries[path] end
local os={time=function() return f.now end}
local world,otherWorld={},{}
local function valid(o) return type(o)=='table' and not o.invalid end
local function same_object(a,b) return valid(a) and valid(b) and a==b end
local function FindAllOf(class)
    if class=='TopPickup_Flag' then return f.flags end
    if class=='TopFlagStand' then return f.stands end
    if class=='UI_Game_Overlays_C' then return f.overlays end
    error(class)
end
local function panel()
    local p={items={}}
    function p:GetChildrenCount() return #self.items end
    function p:GetChildAt(index) return self.items[index+1] end
    return p
end
local function object(class,w)
    local o={}
    -- A new class wrapper on each call, as the engine returns; its address names the class.
    function o:GetClass()
        local name='WidgetBlueprintGeneratedClass /Game/UI/Components/Game/Overlays/'..class..'.'..class..'_C'
        return {GetFullName=function() f.classNames=(f.classNames or 0)+1;return name end,
            GetAddress=function() return name end}
    end
    function o:GetWorld() return w end
    function o:GetAddress() return self end
    function o:K2_GetActorLocation() local at=rawget(self,'at') or {X=0,Y=0,Z=0};return {X=at.X,Y=at.Y,Z=at.Z} end
    return o
end
local pc=object('controller',world)
function pc:HasAuthority() return false end
function pc:IsLocalPlayerController() return true end
local ps={r_TeamId=1}
local gs=object('game',world)
function gs:GetServerWorldTimeSeconds() return f.now end
function gs:GetFlagPickups()
    local refs={}
    for _,flag in ipairs(f.pickups or f.flags) do
        if valid(flag) and flag:GetWorld()==world then
            refs[#refs+1]={get=function() return flag end}
        end
    end
    return refs
end
function f.flag(team,foreign)
    local flag=object('flag',foreign and otherWorld or world)
    flag.r_TeamId=team
    flag.heldBy={bReturned=true}
    function flag:GetHeldBy() return self.heldBy end
    f.flags[#f.flags+1]=flag
    return flag
end
function f.stand(team,w)
    local stand=object('base',w or world)
    stand.TeamNum=team or 1
    f.stands[#f.stands+1]=stand
    return stand
end
-- What the client builds from replicated r_FlagStandData on maps whose stands never replicate.
local function FName(name) return {name=name} end
local function LoadAsset() return nil end
f.spawned={}
local spawner=libraries['/Script/Engine.Default__GameplayStatics']
function spawner:BeginDeferredActorSpawnFromClass(context,class,transform)
    assert(class==libraries['/Game/Topaz/Game/Objectives/BP_FlagStand.BP_FlagStand_C'])
    local stand=f.stand(0,context:GetWorld())
    stand.TeamNum=nil
    stand.at=transform.Translation
    stand.local_copy=true
    function stand:SetActorEnableCollision(on) self.collision=on end
    stand.held={}
    -- The stand's own held-change handler, which real stands get from the game state.
    function stand:OnFlagHeldByChanged(flag,info,last)
        assert(info==last)
        self.held[#self.held+1]={flag=flag,bReturned=info.bReturned,Holder=info.Holder}
    end
    function stand:K2_DestroyActor()
        self.invalid=true
        for i,other in ipairs(f.stands) do if other==self then table.remove(f.stands,i) break end end
    end
    f.spawned[#f.spawned+1]=stand
    return stand
end
function spawner:FinishSpawningActor(actor) actor.finished=true;return actor end
-- The retail widgets as a native probe recorded them (#416, Dec 13): the game places the
-- icon through the inner Container panel's slot; the widget's own slot never moves. Home
-- stand widgets have CachedFlag and no Content; moving flag widgets have CachedActor.
function f.marker(class,flag)
    local widget=object(class,world)
    local stand=class=='UI_Game_Overlay_FlagBase'
    if stand then
        function widget:IsFriendly() return false end
        function widget:OnFlagHeldChanged() end
        -- The stand icon's world offset from its stand (probe 545 names the field; the value here is the fixture's).
        widget.VectorOffset={X=0,Y=0,Z=150}
    else
        widget.CachedActor=flag
        widget.CachedHolderInfo={bReturned=true}
        widget.heldCalls=0
        -- The retail callback: the widget caches the holder state it was given.
        function widget:OnFlagHeldChanged(_,info)
            self.heldCalls=self.heldCalls+1
            rawset(self,'CachedHolderInfo',{bReturned=info.bReturned,Holder=info.Holder})
        end
    end
    widget.scaleWrites=0
    local slot={position={X=0,Y=0},alignment=stand and {X=0,Y=0} or {X=0.5,Y=1},writes=0}
    function slot:IsValid() return true end
    function slot:GetPosition() return {X=self.position.X,Y=self.position.Y} end
    function slot:SetPosition(p) self.position={X=p.X,Y=p.Y};self.writes=self.writes+1 end
    function slot:GetAlignment() return {X=self.alignment.X,Y=self.alignment.Y} end
    local container={Slot=slot,RenderTransform={Translation={X=0,Y=0},Scale={X=1,Y=1}}}
    function container:IsValid() return true end
    function container:SetRenderTransformPivot(pivot) widget.pivot={X=pivot.X,Y=pivot.Y} end
    function container:SetRenderScale(scale)
        widget.scale={X=scale.X,Y=scale.Y}
        widget.scaleWrites=widget.scaleWrites+1
        self.RenderTransform.Scale={X=scale.X,Y=scale.Y}
    end
    function container:GetDesiredSize() return {X=67,Y=64} end
    container.translationWrites=0
    function container:SetRenderTranslation(t)
        self.RenderTransform.Translation={X=t.X,Y=t.Y}
        self.translationWrites=self.translationWrites+1
    end
    widget.Container=container
    -- Retail draws the distance text below the icon: top at +24, about 19.5 tall (probed).
    local text={Slot={}}
    function text:IsValid() return true end
    function text:GetVisibility() return 4 end
    function text:GetDesiredSize() return {X=25.5,Y=19.5} end
    function text.Slot:IsValid() return true end
    function text.Slot:GetPosition() return {X=0,Y=24} end
    widget.DistanceText=text
    local outer={}
    function outer:IsValid() return true end
    function outer:GetPosition() return {X=0,Y=0} end
    function outer:SetPosition() error('moved the widget slot the game never writes (#416)') end
    widget.Slot=outer
    function widget:SetRenderScale()
        error('marker size scaled the whole native widget and its placement (#416)')
    end
    return setmetatable(widget,{__newindex=function(o,key,value)
        assert(key=='scale' or key=='pivot','adapter rewrote native widget state: '..key)
        rawset(o,key,value)
    end})
end
function f.overlay(foreignOwner,otherArena)
    local overlay=object('overlay',otherArena and otherWorld or world)
    function overlay:GetOwningPlayer() return foreignOwner and {} or pc end
    overlay.Flags,overlay.FlagStands=panel(),panel()
    overlay.binds,overlay.standBinds=0,0
    function overlay:BindFlagObjectives()
        self.binds=self.binds+1
        self.Flags.items={}
        for _,ref in ipairs(gs:GetFlagPickups()) do
            self.Flags.items[#self.Flags.items+1]=f.marker('UI_Game_Overlay_FlagObjective',ref:get())
        end
    end
    function overlay:UpdateFlagStands()
        self.standBinds=self.standBinds+1
        self.FlagStands.items={}
        for _,stand in ipairs(f.stands) do
            if valid(stand) then
                local widget=f.marker('UI_Game_Overlay_FlagBase')
                rawset(widget,'CachedTopFlagStandActor',stand)
                rawset(widget,'CachedFlag',false)
                self.FlagStands.items[#self.FlagStands.items+1]=widget
            end
        end
    end
    f.overlays[#f.overlays+1]=overlay
    return overlay
end
'''


class RetailFlagOverlayTest(unittest.TestCase):
    def run_lua(self, case, scale=None, *, enabled=True, size_file=None, mutate=None, placement=None):
        source = SOURCE.read_text(encoding='utf-8')
        if mutate:
            source = mutate(source)
        start = source.index('local function flag_marker_placement(env)')
        end = source.index('local shockLanceVisualFailed', start)
        adapter = source[start:end]
        helper = source.index('local function flag_hud_holder(flag,info,previousAttachment)')
        adapter = source[helper:source.index('\nlocal ', helper + 10)] + '\n' + adapter
        if scale is not None:
            adapter = adapter.replace('local markerScale=1.0', f'local markerScale={scale}', 1)
        if size_file is not None:
            adapter = adapter.replace('local markerSizeFile=nil', f'local markerSizeFile={json.dumps(size_file)}', 1)
        setup = """
local errors={}
f.reports={}
f.registrations=0
f.frameQueue,f.clock={},0
local function policy_env()
    return {enabled=ENABLED,placement=PLACEMENT_MODE,scope=function()end,valid=valid,signature=function() end,flag_holder=flag_hud_holder,
    after_frames=function(n,fn) assert(n==1);f.frameQueue[#f.frameQueue+1]=fn end,clock=function() return f.clock end,
    register=function(path,pre,post) f.registrations=f.registrations+1;f.hooks[path]=post end,report=function(line)
    f.reports[#f.reports+1]=line
    if line:find('OPTIONAL_FLAG_MARKER_ERROR',1,true) then errors[#errors+1]=line end
end}
end
local observe=flag_marker_policy(policy_env())
local function tick(now)
    f.now=now
    observe(pc,ps,gs)
end
"""
        setup = setup.replace("ENABLED", str(enabled).lower()).replace(
            "PLACEMENT_MODE", json.dumps(placement) if placement else 'nil')
        self.assertTrue(LuaRuntime().execute(FIXTURE + adapter + setup + case))

    def test_disabled_indicators_hide_home_and_moving_flags_only_for_the_local_hud(self):
        self.run_lua(r'''
local function canvas(name,w)
    local item=object(name,w or world)
    function item:SetVisibility(value) self.visibility=value end
    return item
end
local function hud(foreign)
    local overlay=f.overlay(foreign)
    overlay.Flags=canvas('Moving')
    overlay.FlagStands=canvas('Home')
    overlay.Minimap=canvas('Radar')
    return overlay
end
local own=hud(false)
local moving=own.Flags
own.Flags=nil
pc.PlayerState=ps
tick(1)
assert(own.FlagStands.visibility==1 and not own.Minimap.visibility,'home canvas stayed visible')
own.Flags=moving
local other=hud(true)
tick(1)
assert(moving.visibility==1 and not other.Flags.visibility and not other.FlagStands.visibility)
own.Flags=canvas('Stale',otherWorld)
own.FlagStands=canvas('Replacement')
tick(1)
assert(not own.Flags.visibility and own.FlagStands.visibility==1)
own.FlagStands=nil
own.Flags=canvas('MovingOnly')
local duplicate=hud(false)
tick(1)
assert(not own.Flags.visibility and not duplicate.Flags.visibility)
duplicate.invalid=true
tick(1)
assert(own.Flags.visibility==1)
return true
''', enabled=False)

    def test_stock_widgets_keep_native_layout_and_lifetime(self):
        self.run_lua(r'''
local one,two=f.flag(1),f.flag(2)
local overlay=f.overlay()
local home,away=f.marker('UI_Game_Overlay_FlagObjective',one),f.marker('UI_Game_Overlay_FlagObjective',two)
local stand=f.marker('UI_Game_Overlay_FlagBase')
overlay.Flags.items={home,away}
overlay.FlagStands.items={stand}
tick(1);tick(2)
assert(overlay.binds==0 and overlay.standBinds==0)
assert(overlay.Flags.items[1]==home and overlay.Flags.items[2]==away)
assert(home.scaleWrites==0 and away.scaleWrites==0 and stand.scaleWrites==0)
return true
''')

    def test_refreshes_native_objectives_and_stands_when_replication_arrives_late(self):
        self.run_lua(r'''
f.flag(1)
local overlay=f.overlay()
tick(1)
assert(overlay.binds==0 and overlay.standBinds==0)
local old=f.flag(2)
tick(2)
assert(overlay.binds==1 and overlay.standBinds==0)
f.stand()
tick(3)
assert(overlay.binds==1 and overlay.standBinds==1)
old.invalid=true
local replacement=f.flag(2)
tick(4)
assert(overlay.binds==1)
tick(5)
assert(overlay.binds==2 and overlay.Flags.items[2].CachedActor==replacement)
tick(8)
assert(overlay.binds==2 and overlay.standBinds==1)
return true
''')

    def test_empty_retail_binder_never_creates_local_widgets(self):
        self.run_lua(r'''
f.flag(1);f.flag(2)
f.stand(1);f.stand(2)
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=1}},{TeamId=2,Location={X=2,Y=2,Z=2}}}
local overlay=f.overlay()
function overlay:BindFlagObjectives() self.binds=self.binds+1 end
function LoadAsset() error('unexpected fallback asset load') end
tick(1);tick(5)
assert(overlay.binds==2 and #overlay.Flags.items==0 and #f.spawned==0)
assert(#overlay.FlagStands.items==2)
for _,w in ipairs(overlay.FlagStands.items) do assert(not w.CachedFlag) end
assert(#errors==0,errors[1])
return true
''')

    def test_custom_map_fills_only_missing_objectives_and_yields_to_retail(self):
        self.run_lua(r'''
local a,b=f.flag(1),f.flag(2)
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=1}},{TeamId=2,Location={X=2,Y=2,Z=2}}}
local overlay=f.overlay()
local name='UI_Game_Overlay_FlagObjective'
local path='/Game/UI/Components/Game/Overlays/'..name..'.'..name..'_C'
libraries[path]={}
local created=0
libraries['/Script/UMG.Default__WidgetBlueprintLibrary']={Create=function(_,context,class,owner)
    assert(context==pc and class==libraries[path] and owner==pc)
    created=created+1
    return f.marker(name,false)
end}
local items=overlay.Flags.items
local sized={}
function overlay.Flags:AddChildToCanvas(widget)
    table.insert(items,widget)
    rawset(widget,'RemoveFromParent',function(self)
        for i,w in ipairs(items) do if w==self then table.remove(items,i);break end end
    end)
    -- #517: the retail binder's fixed 100x30 slot, never auto-sized.
    return {SetSize=function(_,size) sized[#sized+1]=size end,
        SetAutoSize=function() error('auto-sized slot moves the icon off the retail anchor') end}
end
function overlay:BindFlagObjectives() self.binds=self.binds+1 end
tick(1)
assert(#errors==0,errors[1])
assert(overlay.binds==1 and #items==2 and created==2)
assert(#sized==2 and sized[1].X==100 and sized[1].Y==30 and sized[2].X==100 and sized[2].Y==30)
assert(items[1].CachedActor==a and items[2].CachedActor==b)
assert(items[1].heldCalls==1 and items[2].heldCalls==1)
for _,w in ipairs(overlay.FlagStands.items) do
    assert(w.CachedFlag.r_TeamId==w.CachedTopFlagStandActor.TeamNum)
end
tick(5)
assert(created==2 and items[1].heldCalls==1)
local native=f.marker(name,a)
table.insert(items,native)
tick(6)
assert(#items==2 and items[2]==native)
b.invalid=true
local replacement=f.flag(2)
tick(10)
assert(#items==2 and items[1]==native and items[2].CachedActor==replacement and created==3)
for _,w in ipairs(overlay.FlagStands.items) do
    if w.CachedTopFlagStandActor.TeamNum==2 then assert(w.CachedFlag==replacement) end
end
f.stand(0)
tick(15)
assert(#items==1 and items[1]==native and created==3)
assert(#errors==0,errors[1])
return true
''')

    def test_custom_map_gets_local_stands_once_from_the_game_state(self):
        self.run_lua(r'''
f.flag(1);f.flag(2)
gs.r_FlagStandData={{TeamId=1,Location={X=100,Y=-5,Z=40}},{TeamId=2,Location={X=-100,Y=-5,Z=40}}}
local overlay=f.overlay()
tick(1)
assert(#f.spawned==2,'expected one local stand per listed team')
for _,stand in ipairs(f.spawned) do
    assert(stand.finished and stand.collision==false,'local stand must finish spawning with collision off')
    local team=stand.TeamNum
    assert(stand.TeamDefinition.name==(team==1 and 'TeamA' or 'TeamB'))
    assert(stand.at.X==(team==1 and 100 or -100) and stand.at.Z==40)
end
assert(overlay.standBinds==1 and #overlay.FlagStands.items==2)
tick(2);tick(5);tick(30)
assert(#f.spawned==2 and overlay.standBinds==1,'local stands are made once, not on every retry')
local made=0
for _,line in ipairs(f.reports) do if line:find('FLAG_STAND_LOCAL|team=',1,true) then made=made+1 end end
assert(made==2,'each local stand is reported once')
return true
''')

    def test_guard_stand_search_is_shared_only_until_a_change(self):
        self.run_lua(r'''
local search=FindAllOf
local reads=0
FindAllOf=function(class)
    if class~='TopFlagStand' then return search(class) end
    reads=reads+1
    return {table.unpack(f.stands)} -- engine results do not grow when we spawn a stand
end
f.flag(1);f.flag(2)
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=1}},{TeamId=2,Location={X=2,Y=2,Z=2}}}
local overlay=f.overlay()
tick(1)
assert(reads==2 and overlay.standBinds==1 and #overlay.FlagStands.items==2)
reads=0
for i=5,124 do tick(i) end
assert(reads==120,'expected one scan per steady refresh, got '..reads)
local server=f.stand(0)
tick(125)
assert(reads==122 and f.spawned[1].invalid and f.spawned[2].invalid and not server.invalid)
tick(126)
assert(reads==123)
return true
''')

    def test_retail_map_stands_are_left_alone(self):
        self.run_lua(r'''
f.flag(1);f.flag(2);f.stand(1);f.stand(2)
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=1}},{TeamId=2,Location={X=2,Y=2,Z=2}}}
local overlay=f.overlay()
tick(1);tick(5)
assert(#f.spawned==0 and overlay.standBinds==1)
return true
''')

    def test_retail_level_stands_without_a_replicated_team_are_left_alone(self):
        # #511: the host writes TeamNum on the server only, so retail level stands read 0 here.
        self.run_lua(r'''
f.flag(1);f.flag(2);f.stand(0);f.stand(0)
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=1}},{TeamId=2,Location={X=2,Y=2,Z=2}}}
f.overlay()
tick(1);tick(5);tick(30)
assert(#f.spawned==0,'a map with its own stands gets no local stands')
for _,line in ipairs(f.reports) do assert(not line:find('FLAG_STAND_LOCAL',1,true)) end
return true
''')

    def test_late_joiner_waits_for_the_stand_data(self):
        self.run_lua(r'''
f.flag(1);f.flag(2)
local overlay=f.overlay()
tick(1)
assert(#f.spawned==0 and overlay.standBinds==0)
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=1}}}
tick(1.5)
assert(#f.spawned==0,'checks at most once a second')
tick(2)
assert(#f.spawned==1 and f.spawned[1].TeamNum==1)
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=1}},{TeamId=2,Location={X=2,Y=2,Z=2}}}
tick(3)
assert(#f.spawned==2 and f.spawned[2].TeamNum==2)
return true
''')

    def test_server_stand_arriving_later_replaces_the_local_one(self):
        self.run_lua(r'''
f.flag(1);f.flag(2)
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=1}},{TeamId=2,Location={X=2,Y=2,Z=2}}}
local overlay=f.overlay()
tick(1)
local server=f.stand(0) -- its team may not replicate (#511)
tick(2)
assert(f.spawned[1].invalid and f.spawned[2].invalid and not server.invalid)
tick(5)
assert(#f.spawned==2,'no new local stands once the map stands arrive')
local replaced=0
for _,line in ipairs(f.reports) do if line:find('FLAG_STAND_LOCAL_REPLACED|team=',1,true) then replaced=replaced+1 end end
assert(replaced==2)
return true
''')

    def test_local_stands_get_the_held_state_at_spawn_and_on_every_change(self):
        # #526: local stands are not in the game state's registry; without the held state
        # their widget kept the away (stand) icon over a home flag (Arx Novena, Dec 15).
        self.run_lua(r'''
local one,two=f.flag(1),f.flag(2)
gs.r_FlagStandData={{TeamId=1,Location={X=100,Y=-5,Z=40}},{TeamId=2,Location={X=-100,Y=-5,Z=40}}}
f.overlay()
tick(1)
local stand={}
for _,s in ipairs(f.spawned) do stand[s.TeamNum]=s end
local function last(s) return s.held[#s.held] end
-- home: passed once at spawn
assert(#stand[1].held==1 and last(stand[1]).flag==one and last(stand[1]).bReturned==true,'home at spawn')
assert(#stand[2].held==1 and last(stand[2]).flag==two and last(stand[2]).bReturned==true)
tick(2);tick(3)
assert(#stand[1].held==1 and #stand[2].held==1,'unchanged state is not resent')
-- carried
local runner=object('pawn',world)
runner.bInitialized=true
function runner:IsAlive() return true end
function two:GetOwner() return runner end
two.heldBy={bReturned=false,Holder=runner}
tick(4)
assert(#stand[2].held==2 and last(stand[2]).bReturned==false and last(stand[2]).Holder==runner,'carried')
assert(#stand[1].held==1,'the other stand is left alone')
-- dropped
function two:GetOwner() return nil end
two.heldBy={bReturned=false}
tick(5)
assert(#stand[2].held==3 and last(stand[2]).bReturned==false and last(stand[2]).Holder==nil,'dropped')
-- a holder the flag still names after it detached counts as dropped, as for the moving widget
runner.alive=false
function runner:IsAlive() return false end
two.heldBy={bReturned=false,Holder=runner}
tick(6)
assert(#stand[2].held==3,'dead holder is still the dropped state')
-- returned
two.heldBy={bReturned=true}
tick(7)
assert(#stand[2].held==4 and last(stand[2]).bReturned==true,'returned')
assert(#errors==0,errors[1])
return true
''')

    def test_rebuilt_stand_widgets_get_the_local_stand_state_again(self):
        self.run_lua(r'''
f.flag(1);f.flag(2)
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=1}},{TeamId=2,Location={X=2,Y=2,Z=2}}}
local overlay=f.overlay()
tick(1)
local first=f.spawned[1]
assert(#first.held==1)
overlay.FlagStands.items={} -- the HUD lost its stand widgets
tick(5)
assert(overlay.standBinds==2,'stand widgets rebound')
tick(6)
assert(#first.held==2 and first.held[2].bReturned==true,'state passed again after the rebind')
assert(#errors==0,errors[1])
return true
''')

    def test_stand_widget_created_after_the_first_sync_gets_the_state(self):
        # #545: the sync ran before the HUD was ready (GS01, Dec 15); the widget the game
        # created afterwards kept the away icon until that flag's state next changed.
        self.run_lua(r'''
f.flag(1);f.flag(2)
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=1}},{TeamId=2,Location={X=2,Y=2,Z=2}}}
local overlay=f.overlay()
function overlay:UpdateFlagStands() self.standBinds=self.standBinds+1 end -- HUD not ready: no widgets yet
tick(1)
local stand={}
for _,s in ipairs(f.spawned) do stand[s.TeamNum]=s end
assert(#stand[1].held==1 and #stand[2].held==1,'state passed at spawn, before any widget')
tick(2)
assert(#stand[1].held==1,'no widget yet: nothing more to send')
-- The game now builds the stand widgets itself, without our rebind.
local function widget(s)
    local w=f.marker('UI_Game_Overlay_FlagBase')
    rawset(w,'CachedTopFlagStandActor',s);rawset(w,'CachedFlag',false)
    return w
end
local keep=widget(stand[2])
overlay.FlagStands.items={widget(stand[1]),keep}
tick(3)
assert(#stand[1].held==2 and stand[1].held[2].bReturned==true,'new widget got the home state')
assert(#stand[2].held==2 and stand[2].held[2].bReturned==true)
tick(4);tick(5)
assert(#stand[1].held==2 and #stand[2].held==2,'the same widget gets it once')
assert(overlay.standBinds==1,'no rebind of our own was needed')
-- The game replaces one stand's widget.
overlay.FlagStands.items={widget(stand[1]),keep}
tick(6)
assert(#stand[1].held==3,'replacement widget got the state')
assert(#stand[2].held==2,'the unchanged widget is left alone')
local count=0
for _,line in ipairs(f.reports) do
    if line=='FLAG_STAND_LOCAL_RESYNC|team=1|reason=widget' then count=count+1 end
end
assert(count==1,'resync reported once per match')
-- A real change still goes out once.
f.flags[1].heldBy={bReturned=false}
tick(7)
assert(#stand[1].held==4 and stand[1].held[4].bReturned==false,'drop still sent')
tick(8)
assert(#stand[1].held==4)
assert(#errors==0,errors[1])
return true
''')

    def test_local_stands_repair_opposite_pickup_and_wrong_away_label(self):
        for viewer in (1, 2):
            with self.subTest(viewer=viewer):
                self.run_lua(f"ps.r_TeamId={viewer}\n" + r'''
local flags={f.flag(1),f.flag(2)}
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=75}},{TeamId=2,Location={X=2,Y=2,Z=75}}}
local overlay=f.overlay()
local bind=overlay.UpdateFlagStands
local widgets={}
function overlay:UpdateFlagStands()
    bind(self)
    for _,w in ipairs(self.FlagStands.items) do
        local team=w.CachedTopFlagStandActor.TeamNum
        widgets[team]=w
        rawset(w,'CachedEnemyFlag',flags[team]) -- stale on bind
        rawset(w,'CachedCTFType',0)
        local switch={index=8,calls=0}
        function switch:GetActiveWidgetIndex() return self.index end
        rawset(w,'BackgroundSwitcher',switch)
        function w:IsFriendly() return self.CachedFlag.r_TeamId==ps.r_TeamId end
        function w:OnFlagHeldChanged(flag,state)
            assert(flag==self.CachedFlag)
            switch.calls=switch.calls+1
            switch.index=self:IsFriendly() and (state.bReturned and 2 or 7) or (state.bReturned and 0 or 8)
        end
    end
end
f.pickups={flags[2],flags[1]}
tick(1)
assert(widgets[1] and widgets[2])
for team,w in ipairs(widgets) do
    assert(w.CachedFlag==flags[team] and w.CachedEnemyFlag==flags[3-team],'wrong flag pair')
    local runner=object('pawn',world)
    flags[team].GetOwner=function() return runner end
    flags[team].heldBy={bReturned=false,Holder=runner}
end
tick(2)
for team,w in ipairs(widgets) do
    w.BackgroundSwitcher.index=team==ps.r_TeamId and 8 or 7
end
tick(3)
tick(4)
for team,w in ipairs(widgets) do
    assert(w.BackgroundSwitcher.index==(team==ps.r_TeamId and 7 or 8),'wrong taken label')
    assert(w.BackgroundSwitcher.calls==3,'healthy widget replayed')
    flags[team].heldBy={bReturned=false}
end
tick(5)
flags[2]=f.flag(2)
f.pickups={flags[1],flags[2]}
tick(6)
assert(widgets[1].CachedEnemyFlag==flags[2] and widgets[2].CachedFlag==flags[2])
assert(widgets[2].BackgroundSwitcher.index==(ps.r_TeamId==2 and 2 or 0))
local w=widgets[1]
local calls=w.BackgroundSwitcher.calls
w.CachedEnemyFlag=flags[1]
tick(7)
tick(8)
assert(w.CachedEnemyFlag==flags[2] and w.BackgroundSwitcher.calls==calls+1,'stale cache not reseeded once')
assert(#errors==0,errors[1])
return true
''')

    def test_local_stand_rechecks_a_reversed_taken_label_after_a_second_late_update(self):
        for viewer in (1, 2):
            with self.subTest(viewer=viewer):
                self.run_lua(f"ps.r_TeamId={viewer}\n" + r'''
local flags={f.flag(1),f.flag(2)}
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=75}},{TeamId=2,Location={X=2,Y=2,Z=75}}}
local overlay=f.overlay()
tick(1)
local switches={}
for _,w in ipairs(overlay.FlagStands.items) do
    local team=w.CachedTopFlagStandActor.TeamNum
    local switch={index=0,calls=0}
    switches[team]=switch
    function switch:GetActiveWidgetIndex() return self.index end
    rawset(w,'BackgroundSwitcher',switch)
    rawset(w,'CachedCTFType',0)
    function w:IsFriendly() return team==ps.r_TeamId end
    function w:OnFlagHeldChanged(flag,state)
        assert(flag==flags[team] and state.bReturned==false)
        switch.calls=switch.calls+1
        switch.index=self:IsFriendly() and 7 or 8
    end
    flags[team].heldBy={bReturned=false}
end
tick(2)
for now=3,4 do
    for team,s in ipairs(switches) do s.index=team==ps.r_TeamId and 8 or 7 end
    tick(now)
    for team,s in ipairs(switches) do
        assert(s.index==(team==ps.r_TeamId and 7 or 8),'repeated wrong taken label survived')
    end
end
tick(5);tick(6)
assert(switches[1].calls==3 and switches[2].calls==3,'healthy labels replayed')
assert(#errors==0,errors[1])
return true
''')

    def test_local_stand_widget_uses_its_own_pickup_cache_and_late_team(self):
        self.run_lua(r'''
local one,two=f.flag(1),f.flag(2)
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=75}},{TeamId=2,Location={X=2,Y=2,Z=75}}}
local overlay=f.overlay()
local friendly=nil
local function icon(stand)
    local w=f.marker('UI_Game_Overlay_FlagBase')
    rawset(w,'CachedTopFlagStandActor',stand)
    rawset(w,'CachedFlag',false)
    local switch={index=8,calls=0,cache={}}
    function switch:GetActiveWidgetIndex() return self.index end
    rawset(w,'BackgroundSwitcher',switch)
    rawset(w,'CachedCTFType',0)
    rawset(w,'IsFriendly',function(self) return self.CachedFlag==friendly end)
    -- Retail UpdateFlagState reads Team Definition[CachedFlag].bReturned.
    rawset(w,'OnFlagHeldChanged',function(self,flag,info)
        assert(flag==self.CachedFlag,'wrong cache key')
        switch.calls=switch.calls+1
        switch.cache[flag]=info
        local home=switch.cache[self.CachedFlag].bReturned
        switch.index=self:IsFriendly() and (home and 2 or 7) or (home and 0 or 8)
    end)
    return w
end
local byTeam={}
function overlay:UpdateFlagStands()
    for _,s in ipairs(f.spawned) do byTeam[s.TeamNum]=icon(s) end
    self.FlagStands.items=byTeam
end
tick(1)
local own,enemy=byTeam[1].BackgroundSwitcher,byTeam[2].BackgroundSwitcher
assert(enemy.index==0,'stand callback alone left GRAB empty')
friendly=one
tick(2)
assert(own.index==2,'late team assignment did not refresh DEFEND')
local calls=own.calls
tick(3);tick(4)
assert(own.calls==calls and enemy.calls==1,'healthy widgets should not be replayed')
own.index=8
tick(5)
assert(own.index==2,'stale home display did not recover')
local runner=object('pawn',world)
function two:GetOwner() return runner end
two.heldBy={bReturned=false,Holder=runner}
tick(6)
assert(enemy.index==8 and enemy.cache[two].Holder==runner,'carrier lost')
two.heldBy={bReturned=false}
tick(7)
assert(enemy.index==8 and not enemy.cache[two].Holder,'drop showed home or kept holder')
byTeam[2]=icon(byTeam[2].CachedTopFlagStandActor)
tick(8)
enemy=byTeam[2].BackgroundSwitcher
assert(enemy.calls==1 and enemy.index==8,'rejoin while away')
two.heldBy={bReturned=true}
tick(9)
assert(enemy.index==0,'return did not restore GRAB')
-- A callback failure on one side cannot swallow its transition or block the other.
local ready=byTeam[1].OnFlagHeldChanged
byTeam[1].OnFlagHeldChanged=function() error('widget not ready') end
one.heldBy={bReturned=false}
two.heldBy={bReturned=false}
tick(10)
assert(enemy.index==8 and own.index==2,'failure isolated to the unavailable widget')
byTeam[1].OnFlagHeldChanged=ready
tick(11)
assert(own.index==7,'missed friendly drop was not retried')
tick(12)
assert(own.index==7 and enemy.index==8,'away icons must stay away')
assert(#errors==0,errors[1])
return true
''')

    def test_retail_stands_never_get_the_local_held_state(self):
        self.run_lua(r'''
f.flag(1);f.flag(2)
local a,b=f.stand(1),f.stand(2)
function a:OnFlagHeldByChanged() error('retail stand written') end
function b:OnFlagHeldByChanged() error('retail stand written') end
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=1}},{TeamId=2,Location={X=2,Y=2,Z=2}}}
f.overlay()
tick(1);tick(5)
assert(#f.spawned==0 and #errors==0,errors[1])
return true
''')

    def test_map_change_drops_the_old_local_stands(self):
        self.run_lua(r'''
f.flag(1);f.flag(2)
gs.r_FlagStandData={{TeamId=1,Location={X=1,Y=1,Z=1}},{TeamId=2,Location={X=2,Y=2,Z=2}}}
f.overlay()
tick(1)
local first={f.spawned[1],f.spawned[2]}
function pc:GetWorld() return otherWorld end
function gs:GetWorld() return otherWorld end
f.overlay(false,true)
tick(2)
assert(first[1].invalid and first[2].invalid,'old map stands are destroyed')
assert(#f.spawned==4 and f.spawned[3]:GetWorld()==otherWorld and f.spawned[4]:GetWorld()==otherWorld)
return true
''')

    def test_home_stands_do_not_wait_for_pickup_panel_or_both_pickups(self):
        self.run_lua(r'''
local overlay=f.overlay()
local panel=overlay.Flags
overlay.Flags=nil
f.stand(1);f.stand(2)
tick(1)
assert(overlay.standBinds==1 and overlay.binds==0 and #errors==0)
overlay.Flags=panel
f.flag(1)
overlay.FlagStands.items={}
tick(4)
assert(overlay.standBinds==2 and overlay.binds==0)
f.flag(2)
tick(5)
assert(overlay.standBinds==2 and overlay.binds==1 and #errors==0)
return true
''', scale=0.5)

    def test_leaves_other_players_and_unrelated_widgets_alone(self):
        self.run_lua(r'''
f.flag(1);f.flag(2);f.flag(2,true)
local foreign,otherArena=f.overlay(true),f.overlay(false,true)
local overlay=f.overlay()
local unrelated=f.marker('UI_Game_Overlay_FlagObjective_TeamDeathmatch')
overlay.Flags.items={unrelated}
tick(1)
assert(foreign.binds==0 and otherArena.binds==0 and overlay.binds==0)
assert(overlay.Flags.items[1]==unrelated)
overlay.Flags.items={}
local duplicate=f.flag(2)
tick(2)
assert(overlay.binds==0)
duplicate.invalid=true
tick(3)
assert(overlay.binds==1)
return true
''')

    def test_follows_game_state_when_old_pickup_is_still_in_the_world(self):
        self.run_lua(r'''
local a,old=f.flag(1),f.flag(2)
local overlay=f.overlay()
tick(1)
local current=f.flag(2)
f.pickups={a,current}
tick(5);tick(9)
assert(overlay.binds==2 and overlay.Flags.items[2].CachedActor==current)
return true
''', scale=0.5)

    def test_repairs_partial_and_replaced_home_stands_without_rebinding_healthy_widgets(self):
        self.run_lua(r'''
f.flag(1);f.flag(2)
local a=f.stand(1)
local overlay=f.overlay()
tick(1)
assert(#overlay.FlagStands.items==1)
local b=f.stand(2)
tick(2)
assert(overlay.standBinds==1)
tick(4)
assert(overlay.FlagStands.items[2].CachedTopFlagStandActor==b)
b.invalid=true
local current=f.stand(2)
tick(7);tick(11)
assert(overlay.standBinds==3 and overlay.binds==1)
assert(overlay.FlagStands.items[2].CachedTopFlagStandActor==current)
local unrelated=f.marker('Unrelated')
overlay.FlagStands.items={unrelated}
tick(15)
assert(overlay.standBinds==3 and overlay.FlagStands.items[1]==unrelated)
return true
''')

    def test_failed_home_binding_does_not_starve_pickup_markers(self):
        self.run_lua(r'''
f.stand(1);f.stand(2);f.flag(1);f.flag(2)
local overlay=f.overlay()
local bind=overlay.UpdateFlagStands
function overlay:UpdateFlagStands() error('stand not ready') end
tick(1);tick(2);tick(4)
assert(#errors==1 and overlay.binds==1 and #overlay.Flags.items==2)
overlay.UpdateFlagStands=bind
tick(7)
assert(overlay.standBinds==1 and overlay.binds==1)
return true
''', scale=0.5)

    def test_pickup_failure_does_not_delay_new_stands_or_replacement_overlay(self):
        self.run_lua(r'''
local overlay=f.overlay()
local read=gs.GetFlagPickups
function gs:GetFlagPickups() error('pickup not ready') end
tick(1)
f.stand(1);f.stand(2)
tick(2)
assert(overlay.standBinds==1 and #errors==1)
overlay.invalid=true
local replacement=f.overlay()
gs.GetFlagPickups=read
f.flag(1);f.flag(2)
tick(2.5)
assert(replacement.binds==1 and replacement.standBinds==1)
return true
''')

    def test_transient_replication_error_retries_without_spamming_the_log(self):
        self.run_lua(r'''
f.flag(1);f.flag(2)
local overlay=f.overlay()
local read,calls=gs.GetFlagPickups,0
function gs:GetFlagPickups()
    calls=calls+1
    error('object not ready')
end
tick(1);tick(2);tick(4)
assert(calls==2 and #errors==1 and overlay.binds==0)
gs.GetFlagPickups=read
tick(5)
assert(overlay.binds==0)
tick(7);tick(11)
assert(overlay.binds==1 and #errors==1)
return true
''')

    # #416: no icon on a dropped flag since dbaa3de (Dec 4) removed the held-state refresh.
    HELD = r"""
local enemy=object('pawn',world)
enemy.bInitialized=true
function enemy:IsAlive() return true end
local function attach(flag,holder)
    local root={parent=holder and {GetOwner=function() return holder end,IsValid=function() return true end}}
    function root:IsValid() return true end
    function root:GetAttachParent() return self.parent end
    flag.RootComponent=root
    function flag:GetOwner() return holder end
end
local one,two=f.flag(1),f.flag(2)
attach(two,nil)
local overlay=f.overlay()
tick(1)
local widget=overlay.Flags.items[2]
assert(widget.CachedActor==two and widget.heldCalls==0,'a flag at home needs no refresh')
-- Pickup: the native callback ran, so the widget already matches.
two.heldBy={bReturned=false,Holder=enemy}
attach(two,enemy)
widget:OnFlagHeldChanged(two,two.heldBy)
local native=widget.heldCalls
tick(2)
assert(widget.heldCalls==native,'a current widget must not be refreshed')
"""

    def test_collapsed_drop_with_matching_cached_state_gets_one_clean_release(self):
        self.run_lua(self.HELD + r'''
local function drop(now)
    attach(two,nil)
    two.heldBy={bReturned=false,replicated=true}
    widget.CachedHolderInfo={bReturned=false}
    local before=widget.heldCalls
    local original=widget.OnFlagHeldChanged
    widget.OnFlagHeldChanged=function(self,flag,info,old)
        assert(flag==two and info~=two.heldBy and info.bReturned==false and not info.Holder)
        assert(not info.replicated)
        original(self,flag,info,old)
    end
    tick(now);collectgarbage();tick(now+1)
    assert(widget.heldCalls==before+1,'matching dropped cache still needs exactly one release')
    widget.OnFlagHeldChanged=original
end
drop(3)
two.heldBy={bReturned=true};tick(5)
drop(6)
two.heldBy={bReturned=false,Holder=enemy};attach(two,enemy);tick(8)
drop(9)
assert(#errors==0)
return true
''')

    def test_visible_flag_state_survives_late_native_team_refresh(self):
        self.run_lua(self.HELD + r'''
local switch=object('switch',world)
function switch:GetActiveWidget() return self.active end
rawset(widget,'BackgroundSwitcher',switch)
rawset(widget,'BlueDefend',object('defend',world))
rawset(widget,'RedGoTo',object('attack',world))
rawset(widget,'BlueGoTo',object('return',world))
rawset(widget,'CachedFriendly',false)
switch.active=widget.BlueDefend
local original=widget.OnFlagHeldChanged
function widget:OnFlagHeldChanged(flag,info,old)
    original(self,flag,info,old)
    if info.Holder then
        switch.active=self.CachedFriendly and self.RedGoTo or self.BlueDefend
    else
        switch.active=self.CachedFriendly and self.BlueGoTo or self.RedGoTo
    end
end
local before=widget.heldCalls
tick(3)
assert(widget.heldCalls==before)
-- A team callback can repaint the icon without updating CachedHolderInfo.
switch.active=widget.RedGoTo
tick(4);tick(5)
assert(switch.active==widget.BlueDefend and widget.heldCalls==before+1,'carried marker still hostile')
ps.r_TeamId=2;tick(6)
assert(widget.CachedFriendly and switch.active==widget.RedGoTo,'viewer changed')
attach(two,nil);tick(7)
assert(not widget.CachedHolderInfo.Holder and switch.active==widget.BlueGoTo)
switch.active=widget.RedGoTo
before=widget.heldCalls
tick(8);tick(9)
assert(switch.active==widget.BlueGoTo and widget.heldCalls==before+1,'late pickup paint survived drop')
assert(not widget.CachedHolderInfo.Holder and not widget.CachedHolderInfo.bReturned)
ps.r_TeamId=1;tick(10)
assert(not widget.CachedFriendly and switch.active==widget.RedGoTo)
-- Unknown native visuals are not evidence of an incorrect state.
switch.active=object('other',world)
before=widget.heldCalls
tick(11);tick(12)
assert(widget.heldCalls==before and #errors==0)
-- Same viewer, wrong affiliation on both sides of a death drop.
ps.r_TeamId=2
two.heldBy={bReturned=false,Holder=enemy}
attach(two,enemy);tick(13)
widget.CachedFriendly=false
switch.active=widget.BlueDefend
tick(14)
assert(widget.CachedFriendly and switch.active==widget.RedGoTo)
attach(two,nil);two.heldBy={bReturned=false}
widget.CachedFriendly=false
tick(15)
assert(widget.CachedFriendly and switch.active==widget.BlueGoTo)
-- A missing optional read must never block the real holder update.
function switch:GetActiveWidget() error('switcher rebuilding') end
attach(two,enemy);two.heldBy={bReturned=false,Holder=enemy};tick(16)
assert(widget.CachedHolderInfo.Holder==enemy and #errors==0)
return true
''')

    def test_viewer_switch_refreshes_moving_flag_once(self):
        self.run_lua(self.HELD + r'''
local home=overlay.Flags.items[1]
local before=widget.heldCalls
ps.r_TeamId=0;tick(3)
assert(widget.heldCalls==before)
ps.r_TeamId=2;tick(4);tick(5)
assert(widget.heldCalls==before+1,'carried flag missed team switch')
assert(widget.CachedHolderInfo.Holder==enemy)
attach(two,nil);two.heldBy={bReturned=false};tick(6)
before=widget.heldCalls
ps.r_TeamId=1;tick(7);tick(8)
assert(widget.heldCalls==before+1,'loose flag missed team switch')
assert(not widget.CachedHolderInfo.Holder and not widget.CachedHolderInfo.bReturned)
assert(home.heldCalls==0 and #errors==0)
return true
''')

    def test_late_carrier_callback_cannot_reclaim_a_dropped_marker(self):
        self.run_lua(self.HELD + r'''
local carry=two.heldBy
attach(two,nil)
tick(3)
assert(widget.CachedHolderInfo.Holder==nil)
-- Old carry arrives after our clean release, before the holder field catches up.
widget:OnFlagHeldChanged(two,carry)
tick(4)
assert(not widget.CachedHolderInfo.Holder,'stale carry survived a confirmed detach')
two.heldBy={bReturned=false}
widget:OnFlagHeldChanged(two,{bReturned=true})
tick(5)
assert(widget.CachedHolderInfo.bReturned==false,'stale home survived a drop')
local clean=widget.heldCalls
tick(6);tick(7)
assert(widget.heldCalls==clean,'clean drop replayed')
local runner=object('pawn',world)
two.heldBy={bReturned=false,Holder=runner}
attach(two,runner)
tick(8)
assert(widget.CachedHolderInfo.Holder==runner,'real pickup was lost')
assert(#errors==0,errors[1])
return true
''')

    def test_unresponsive_drop_cache_retries_at_most_once_per_second_and_allows_return(self):
        self.run_lua(self.HELD + r'''
attach(two,nil)
tick(3)
widget:OnFlagHeldChanged(two,two.heldBy)
local original=widget.OnFlagHeldChanged
local attempts=0
widget.OnFlagHeldChanged=function(self,flag,info,old)
    attempts=attempts+1
    if info.bReturned then original(self,flag,info,old) end
end
tick(3.01);tick(3.02);tick(3.5);tick(4)
assert(attempts==1,'stale drop retried per tick')
tick(4.02)
assert(attempts==2,'persistent stale drop never retried')
two.heldBy={bReturned=true}
tick(4.03)
assert(widget.CachedHolderInfo.bReturned and attempts==3,'retry timer delayed a return')
assert(#errors==0,errors[1])
return true
''')

    def test_drop_without_the_native_callback_refreshes_the_moving_flag_icon(self):
        self.run_lua(self.HELD + r"""
-- Drop: the flag detaches, the replicated holder still names the thrower, and no
-- native callback reaches the widget.
attach(two,nil)
tick(3)
assert(widget.heldCalls==native+1,'dropped flag widget was not refreshed')
assert(widget.CachedHolderInfo.bReturned==false and widget.CachedHolderInfo.Holder==nil,
    'widget still thinks the flag is carried')
tick(4);tick(5)
assert(widget.heldCalls==native+1,'refreshed again with nothing changed')
-- Return to the stand, again without a native callback.
two.heldBy={bReturned=true}
tick(6)
assert(widget.heldCalls==native+2 and widget.CachedHolderInfo.bReturned==true)
assert(#errors==0)
return true
""", scale=0.5)

    # #534: retail hides a loose flag's icon near the camera and only shows it again on a held
    # change or a view change (Drydock probe, Dec 14). The client shows it again once the flag
    # is on screen and more than 3 m from the camera.
    FAR = HELD + r"""
pc.PlayerCameraManager={IsValid=function() return true end,GetCameraLocation=function() return {X=0,Y=0,Z=150} end}
two.at={X=120,Y=0,Z=150}
function two:K2_GetActorLocation() return self.at end
local nativeHeld=widget.OnFlagHeldChanged
-- The native callback shows the icon; the native near hide is modelled by the test.
rawset(widget,'OnFlagHeldChanged',function(self,flag,info,old)
    nativeHeld(self,flag,info,old)
    rawset(self,'bIsDisplayed',true)
end)
rawset(widget,'bIsDisplayed',false)
rawset(widget,'bIsOffScreen',false)
local function hide() rawset(widget,'bIsDisplayed',false) end
-- Throw: the drop release shows the icon once, then the native near hide collapses it.
attach(two,nil)
two.heldBy={bReturned=false}
tick(3)
local released=widget.heldCalls
assert(released==native+1 and widget.bIsDisplayed==true,'drop release did not show the icon')
hide()
"""

    def test_loose_flag_near_the_camera_stays_hidden(self):
        self.run_lua(self.FAR + r"""
tick(4);tick(5)
assert(widget.heldCalls==released and widget.bIsDisplayed==false,'near hide overridden')
two.at={X=290,Y=0,Z=150}
tick(6)
assert(widget.heldCalls==released,'woke inside the 3 m margin')
assert(#errors==0)
return true
""")

    def test_loose_flag_far_on_screen_and_hidden_is_shown_again(self):
        self.run_lua(self.FAR + r"""
two.at={X=2500,Y=0,Z=150}
tick(4)
assert(widget.heldCalls==released+1 and widget.bIsDisplayed==true,'far loose flag stayed hidden')
assert(widget.CachedHolderInfo.bReturned==false and widget.CachedHolderInfo.Holder==nil)
tick(5);tick(6)
assert(widget.heldCalls==released+1,'shown icon woken again')
-- Off screen the native icon handles itself.
hide();rawset(widget,'bIsOffScreen',true)
tick(7)
assert(widget.heldCalls==released+1,'woke an off-screen icon')
assert(#errors==0)
return true
""")

    def test_far_wake_that_does_not_take_is_retried_at_most_once_a_second(self):
        self.run_lua(self.FAR + r"""
rawset(widget,'OnFlagHeldChanged',function(self,flag,info,old) nativeHeld(self,flag,info,old) end)
two.at={X=2500,Y=0,Z=150}
tick(4);tick(4.5);tick(4.9)
assert(widget.heldCalls==released+1,'woke more than once in a second')
tick(5)
assert(widget.heldCalls==released+2)
assert(#errors==0)
return true
""")

    def test_carried_and_home_flags_are_not_woken_by_distance(self):
        self.run_lua(self.FAR + r"""
-- Carried by another player, far away, icon hidden by the native carried rule.
two.heldBy={bReturned=false,Holder=enemy}
attach(two,enemy)
widget:OnFlagHeldChanged(two,two.heldBy)
hide()
two.at={X=2500,Y=0,Z=150}
local carried=widget.heldCalls
tick(4);tick(6)
assert(widget.heldCalls==carried and widget.bIsDisplayed==false,'carried flag woken by distance')
-- Returned home: the existing held-state sync is unchanged, distance adds nothing.
two.heldBy={bReturned=true}
attach(two,nil)
widget:OnFlagHeldChanged(two,two.heldBy)
hide()
local home=widget.heldCalls
tick(8);tick(10)
assert(widget.heldCalls==home,'home flag woken by distance')
assert(#errors==0)
return true
""")

    def test_far_wake_without_a_camera_or_display_state_does_nothing(self):
        self.run_lua(self.FAR + r"""
two.at={X=2500,Y=0,Z=150}
rawset(widget,'bIsDisplayed',nil)
tick(4)
assert(widget.heldCalls==released,'woke without the native display state')
rawset(widget,'bIsDisplayed',false)
pc.PlayerCameraManager=nil
tick(6)
assert(widget.heldCalls==released,'woke without a camera')
assert(#errors==0)
return true
""")

    def test_dead_carrier_drop_refreshes_the_moving_flag_icon(self):
        self.run_lua(self.HELD + r"""
function enemy:IsAlive() return false end -- the carrier died; holder data is stale
tick(3)
assert(widget.heldCalls==native+1 and widget.CachedHolderInfo.Holder==nil)
assert(#errors==0)
return true
""")

    def test_unreadable_holder_cache_still_refreshes_on_change_and_says_so(self):
        self.run_lua(self.HELD + r"""
rawset(widget,'OnFlagHeldChanged',function(self,_,info) self.heldCalls=self.heldCalls+1 end)
rawset(widget,'CachedHolderInfo',nil)
tick(3) -- first look records the state
local base=widget.heldCalls
attach(two,nil)
tick(4)
assert(widget.heldCalls==base+1,'drop not refreshed without the cached holder')
tick(5)
assert(widget.heldCalls==base+1)
local n=0
for _,line in ipairs(f.reports) do
    if line=='FLAG_MARKER_UNAVAILABLE|class=UI_Game_Overlay_FlagObjective_C|missing=CachedHolderInfo' then n=n+1 end
end
assert(n==1 and #errors==0)
return true
""")


PLACEMENT = r'''
f.view,f.dpi={W=3440,H=1440},1.0
local function project(p)
    if p.X<=0 then return false end
    local focal=(f.view.W/2)/math.tan(math.rad(60))
    return true,{X=f.view.W/2+focal*p.Y/p.X,Y=f.view.H/2-focal*p.Z/p.X}
end
local layoutLib=libraries['/Script/UMG.Default__WidgetLayoutLibrary']
function layoutLib:GetViewportSize() return {X=f.view.W,Y=f.view.H} end
function layoutLib:GetViewportScale() return f.dpi end
function kismet:GetComponentBounds(mesh,origin,extent)
    origin.Origin={X=mesh.base.X,Y=mesh.base.Y,Z=mesh.base.Z+100}
    extent.BoxExtent={X=20,Y=20,Z=100} -- a 2 m flag above its pivot
end
function pc:ProjectWorldLocationToScreen(point,out)
    local front,screen=project(point)
    out.ScreenLocation=screen or {X=0,Y=0}
    return front
end
local function world_flag(at)
    local flag={at=at,Mesh={base=at},heldBy={bReturned=true}}
    function flag:K2_GetActorLocation() return {X=self.at.X,Y=self.at.Y,Z=self.at.Z} end
    function flag:GetHeldBy() return self.heldBy end
    function flag:GetAddress() return self end
    return flag
end
local function placed_widget(class,flag)
    local widget=f.marker(class,flag)
    if class=='UI_Game_Overlay_FlagBase' then rawset(widget,'CachedFlag',flag) end
    rawset(widget,'GetOwningPlayer',function() return pc end)
    return widget
end
local function position(widget)
    local p,t=widget.Container.Slot.position,widget.Container.RenderTransform.Translation
    return {X=p.X+t.X,Y=p.Y+t.Y}
end
-- The marker's lowest drawn edge below the point the game places: the distance text.
local BOTTOM=24+19.5
-- The retail write: Container's slot at the target's screen point, or held at the edge.
local function native_write(widget,target)
    local front,screen=project(target)
    local x,y=front and screen.X/f.dpi,front and screen.Y/f.dpi
    if not x or x<0 or x>f.view.W/f.dpi or y<0 or y>f.view.H/f.dpi then
        x,y=f.view.W/f.dpi-32,f.view.H/f.dpi/2
    end
    widget.Container.Slot.position={X=x,Y=y}
    if f.resetScale then widget.Container.RenderTransform.Scale={X=1,Y=1} end
end
local root='/Script/ValhallaUI.ValRHUIGameOverlay:'
local function hook(widget,v)
    f.hooks[root..'UpdatePosition_Vector']({get=function() return widget end},{},{get=function() return v end})
end
local function update(widget,v)
    native_write(widget,v)
    hook(widget,v)
end
local function ui(point)
    local _,screen=project(point)
    return {X=screen.X/f.dpi,Y=screen.Y/f.dpi}
end
local function near(a,b) return math.abs(a-b)<0.01 end
local function drawn(widget)
    local scale=widget.Container.RenderTransform.Scale
    return scale.X,scale.Y
end
-- A home flag on its stand, and the stand target the game aims at (below the flag top here).
local function home(at)
    local flag=world_flag(at)
    return flag,{X=at.X,Y=at.Y,Z=at.Z+150},{X=at.X,Y=at.Y,Z=at.Z+200}
end
local function reported(text)
    local n=0
    for _,line in ipairs(f.reports) do if line==text then n=n+1 end end
    return n
end
'''


class FlagMarkerPlacementTest(unittest.TestCase):
    """#416: marker size and the home-stand lift on the probed retail widgets, through the placement hook.

    Since #1072 the hook is the fallback for a game that does not apply the stand's VectorOffset (FlagStandLiftTest);
    these cases run it from the start (env placement='hook').
    """

    def placement(self, body, scale=1.0, size_file=None, mutate=None):
        RetailFlagOverlayTest.run_lua(self, PLACEMENT + r'''
f.overlay();tick(1)
assert(f.reports[1]=='FLAG_MARKER_PLACEMENT_READY|owner=after_native_update_position_vector|size='..@@SIZE@@,
    'the log must show the size the runtime saw')
'''.replace('@@SIZE@@', repr(scale)) + r'''
assert(f.hooks[root..'UpdatePosition_Vector'] and not f.hooks[root..'UpdatePosition'],
    'the game only calls UpdatePosition_Vector')
assert(#errors==0)
''' + body + '\nassert(#errors==0)\nreturn true', scale=scale, size_file=size_file, mutate=mutate,
                                  placement='hook')

    def test_home_stand_icon_clears_its_flag_at_every_size_view_and_ui_scale(self):
        for quarter in (1, 2, 3, 4):
            with self.subTest(size=quarter * 25):
                self.placement(r'''
local scale=@@SCALE@@
for _,view in ipairs({{W=1920,H=1080},{W=2560,H=1440},{W=3440,H=1440}}) do
    for _,dpi in ipairs({1.0,1.3333,2.0}) do
        f.view,f.dpi=view,dpi
        -- Close (about 42 m) and far (about 670 m) home flags.
        for _,at in ipairs({{X=4200,Y=300,Z=-150},{X=66800,Y=1200,Z=400}}) do
            local flag,target,top=home(at)
            local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
            for _=1,3 do
                update(widget,target)
                local pos=position(widget)
                local bottom=pos.Y+BOTTOM*scale
                assert(widget.Container.Slot.writes==0,'lift moved the slot the game owns')
                assert(near(pos.X,ui(target).X),'stand icon left its flag')
                assert(bottom<=ui(top).Y-8+0.01,'stand icon still covers the flag')
                assert(near(bottom,ui(top).Y-8) or near(pos.Y,ui(target).Y),'lift is not just enough')
                local x,y=drawn(widget)
                assert(x==scale and y==scale,'marker size not applied')
            end
        end
    end
end
'''.replace('@@SCALE@@', str(quarter / 4)), scale=quarter / 4)

    def test_far_home_flag_is_cleared_by_the_icon_and_its_distance_text(self):
        # DMW .007: at 95 m the icon and its distance covered the flag. The game aims
        # the stand icon about 55 cm above the flag top.
        self.placement(r'''
f.view,f.dpi={W=2560,H=1440},1.0
for _,range in ipairs({9500,30000,1300}) do
    local flag=world_flag({X=range,Y=200,Z=-300})
    local top={X=range,Y=200,Z=-300+200}
    local target={X=range,Y=200,Z=-300+255}
    local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
    for _=1,3 do
        update(widget,target)
        local pos=position(widget)
        assert(pos.Y+BOTTOM<=ui(top).Y-8+0.01,'distance text still covers the flag at '..range)
        assert(pos.Y+32<ui(top).Y,'icon still covers the flag at '..range)
    end
end
''')

    def test_lift_survives_the_game_rewriting_its_slot_after_the_update(self):
        self.placement(r'''
local flag,target,top=home({X=9500,Y=0,Z=0})
local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
update(widget,target)
native_write(widget,target) -- the game writes Container's slot again later in the frame
assert(position(widget).Y+BOTTOM*0.5<=ui(top).Y-8+0.01,'the game undid the lift')
assert(widget.Container.Slot.writes==0)
''', scale=0.5)

    def test_lift_never_builds_up_when_the_game_skips_a_write(self):
        self.placement(r'''
local flag,target,top=home({X=4200,Y=0,Z=0})
local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
update(widget,target)
local first={X=position(widget).X,Y=position(widget).Y}
assert(first.Y<ui(target).Y,'close stand icon must be lifted')
for _=1,5 do hook(widget,target) end -- updates where the game did not rewrite Container
assert(near(position(widget).Y,first.Y) and near(position(widget).X,first.X),'lift built up')
update(widget,target)
assert(near(position(widget).Y,first.Y),'lift changed after a fresh native write')
local writes=widget.Container.translationWrites
update(widget,target)
assert(widget.Container.translationWrites==writes,'an unchanged lift is rewritten every update')
''', scale=0.5)

    def test_size_scales_the_container_about_the_point_the_game_places(self):
        self.placement(r'''
local flag,target=home({X=4200,Y=0,Z=0})
local stand=placed_widget('UI_Game_Overlay_FlagBase',flag)
local moving=placed_widget('UI_Game_Overlay_FlagObjective',world_flag({X=3000,Y=100,Z=0}))
for _=1,3 do
    update(stand,target);update(moving,{X=3000,Y=100,Z=0})
    assert(drawn(stand)==0.25 and drawn(moving)==0.25,'size not applied')
end
assert(stand.pivot.X==0 and stand.pivot.Y==0)
assert(moving.pivot.X==0.5 and moving.pivot.Y==1)
''', scale=0.25)

    # FIX(flag-marker-size-once) guards (#1074): a moving flag icon is sized once; later placements neither set its
    # size nor read its render transform. A new widget is sized on its first placement.
    SIZE_ONCE = r'''
local moving=placed_widget('UI_Game_Overlay_FlagObjective',world_flag({X=3000,Y=100,Z=0}))
local container=moving.Container
local transform=rawget(container,'RenderTransform')
rawset(container,'RenderTransform',nil)
local reads=0
setmetatable(container,{__index=function(_,key) if key=='RenderTransform' then reads=reads+1;return transform end end})
update(moving,{X=3000,Y=100,Z=0})
assert(drawn(moving)==0.25 and moving.scaleWrites==1)
local first=reads
for _=1,5 do update(moving,{X=3000,Y=100,Z=0}) end
assert(moving.scaleWrites==1,'the size was set again')
f.moreReads=reads-first
local again=placed_widget('UI_Game_Overlay_FlagObjective',world_flag({X=3100,Y=100,Z=0}))
update(again,{X=3100,Y=100,Z=0})
assert(drawn(again)==0.25,'a new widget was not sized')
'''

    def test_guard_the_size_is_set_once_per_widget(self):
        self.placement(self.SIZE_ONCE + "\nassert(f.moreReads==0,'the size was checked on every placement')", scale=0.25)

    def test_undo_proof_the_size_is_read_on_every_placement_without_the_fix(self):
        self.placement(self.SIZE_ONCE + "\nassert(f.moreReads==5,f.moreReads)", scale=0.25,
                       mutate=lambda source: source.replace(
                           '        if same and done.scale==markerScale then return done end\n',
                           "        local s=container.RenderTransform.Scale\n"
                           "        if s.X==markerScale and s.Y==markerScale then return done end\n", 1))

    def test_size_changed_during_a_match_applies_without_rejoining(self):
        # DMW Dec 14 (#491): 25% in the Starter did nothing to the match he was playing.
        with tempfile.TemporaryDirectory() as folder:
            path = (Path(folder) / 'flag-marker-size.json').as_posix()
            Path(path).write_text('{"sizePercent": 100}', encoding='ascii')
            self.placement(r'''
local function save(percent)
    local file=assert(io.open(@@PATH@@,'wb'));file:write(percent);file:close()
end
local flag,target,top=home({X=4200,Y=0,Z=0})
local stand=placed_widget('UI_Game_Overlay_FlagBase',flag)
update(stand,target)
assert(stand.scaleWrites==0,'100% must leave the native size alone')
local full=position(stand).Y
save('{"sizePercent": 25}');tick(1);update(stand,target)
assert(drawn(stand)==1,'the size is reread at most once a second')
tick(2);update(stand,target)
assert(drawn(stand)==0.25,'a size saved during the match was ignored')
assert(reported('FLAG_MARKER_SIZE_CHANGED|size=0.25')==1)
assert(position(stand).Y>full,'the smaller icon needs a smaller lift')
assert(position(stand).Y+BOTTOM*0.25<=ui(top).Y-8+0.01,'the smaller icon covers the flag')
save('{"sizePercent": 100}');tick(3);update(stand,target)
assert(drawn(stand)==1,'going back to 100% kept the old size')
assert(near(position(stand).Y,full),'going back to 100% kept the old lift')
for i,bad in ipairs({'junk','2','{"sizePercent": 200}','{"sizePercent": 2}'}) do -- old steps and other units are not sizes
    save(bad);tick(3+i);update(stand,target)
    assert(drawn(stand)==1,'an unreadable size was applied: '..bad)
end
'''.replace('@@PATH@@', json.dumps(path)), size_file=path)

    def test_every_slider_step_gives_the_same_scale_live_as_at_a_cold_join(self):
        # DMW Dec 14 (#491): the setting is saved as the real percent; the live reread and the join read it
        # the same way, and a raised size still clears the flag.
        for percent in (25, 37, 50, 75, 100):
            with self.subTest(percent=percent), tempfile.TemporaryDirectory() as folder:
                path = (Path(folder) / 'flag-marker-size.json').as_posix()
                Path(path).write_text('{"sizePercent": 25}', encoding='ascii')
                self.placement(r'''
local flag,target,top=home({X=8700,Y=0,Z=0})
local stand=placed_widget('UI_Game_Overlay_FlagBase',flag)
update(stand,target)
assert(position(stand).Y+BOTTOM*0.25<=ui(top).Y-8+0.01,'25% icon covers the flag')
local file=assert(io.open(@@PATH@@,'wb'));file:write('{"sizePercent": @@P@@}');file:close()
tick(2);update(stand,target)
local scale=@@P@@/100
assert(drawn(stand)==scale,'the live size is not the saved percent')
assert(position(stand).Y+BOTTOM*scale<=ui(top).Y-8+0.01,'the resized icon covers the flag')
'''.replace('@@PATH@@', json.dumps(path)).replace('@@P@@', str(percent)), scale=0.25, size_file=path)

    def test_a_failed_read_keeps_the_lift_instead_of_covering_the_flag(self):
        self.placement(r'''
local flag,target=home({X=7100,Y=0,Z=0})
local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
update(widget,target)
local lifted=position(widget).Y
assert(lifted<ui(target).Y)
function widget.Container:GetDesiredSize() return {} end
for _=1,3 do update(widget,target) end
assert(near(position(widget).Y,lifted),'a failed read dropped the icon onto the flag')
assert(reported('FLAG_STAND_LIFT_KEPT|reason=icon_size')==1,'the reason is reported once')
''', scale=0.5)

    def test_a_kept_lift_is_rescaled_when_the_size_changes(self):
        # #491, 904: a lift kept from 25% used to stay while a live change made the icon
        # bigger, so its bottom sat on the flag. The kept lift now follows the size.
        with tempfile.TemporaryDirectory() as folder:
            path = (Path(folder) / 'flag-marker-size.json').as_posix()
            Path(path).write_text('{"sizePercent": 25}', encoding='ascii')
            self.placement(r'''
local flag,target,top=home({X=7100,Y=0,Z=0})
local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
update(widget,target)
assert(position(widget).Y+BOTTOM*0.25<=ui(top).Y-8+0.01)
function widget.Container:GetDesiredSize() return {} end -- the reading keeps failing
for i,percent in ipairs({50,100}) do
    local file=assert(io.open(@@PATH@@,'wb'));file:write('{"sizePercent": '..percent..'}');file:close()
    tick(1+i);update(widget,target)
    assert(drawn(widget)==percent/100)
    assert(position(widget).Y+BOTTOM*percent/100<=ui(top).Y-8+0.01,'the kept lift left the icon on the flag at '..percent)
end
assert(reported('FLAG_STAND_LIFT_KEPT|reason=icon_size')==1)
'''.replace('@@PATH@@', json.dumps(path)), scale=0.25, size_file=path)

    def test_a_flag_top_above_the_screen_still_lifts_the_icon(self):
        # Spawning by your own flag: the stand target is on screen and the flag top is above
        # the top edge. That used to be a failed read (flag_top_off_screen); now the icon is
        # lifted as far as the top edge allows.
        self.placement(r'''
local flag,target,top=home({X=300,Y=0,Z=40})
assert(ui(target).Y>0 and ui(top).Y<0)
local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
update(widget,target)
for _,line in ipairs(f.reports) do assert(not line:find('FLAG_STAND_LIFT_KEPT'),line) end
assert(position(widget).Y<ui(target).Y-1,'the icon was not lifted')
assert(position(widget).Y-32*0.5>=-0.01,'the icon was lifted off the top of the screen')
''', scale=0.5)

    def test_full_size_leaves_the_native_icons_alone(self):
        self.placement(r'''
local stand=placed_widget('UI_Game_Overlay_FlagBase',world_flag({X=4200,Y=0,Z=0}))
local moving=placed_widget('UI_Game_Overlay_FlagObjective',world_flag({X=3000,Y=0,Z=0}))
update(stand,{X=4200,Y=0,Z=150});update(moving,{X=3000,Y=0,Z=0})
assert(stand.scaleWrites==0 and moving.scaleWrites==0)
''')

    def test_moving_flag_icons_keep_the_native_position(self):
        self.placement(r'''
f.dpi=1.3333
for _,v in ipairs({{X=3000,Y=-200,Z=190},{X=2500,Y=400,Z=-60}}) do -- carried, dropped
    local widget=placed_widget('UI_Game_Overlay_FlagObjective',world_flag(v))
    update(widget,v)
    assert(near(position(widget).X,ui(v).X) and near(position(widget).Y,ui(v).Y))
    assert(widget.Container.Slot.writes==0 and widget.Container.translationWrites==0,'moving flag icon was moved')
    assert(drawn(widget)==0.5)
end
''', scale=0.5)

    def test_stand_icon_off_screen_keeps_the_native_edge_clamp(self):
        self.placement(r'''
local flag,target=home({X=1000,Y=9000,Z=0})
local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
update(widget,target)
assert(near(position(widget).X,f.view.W/f.dpi-32) and near(position(widget).Y,f.view.H/f.dpi/2))
''', scale=0.5)

    def test_stand_whose_flag_left_keeps_the_native_target_and_drops_the_old_lift(self):
        self.placement(r'''
local flag,target=home({X=5000,Y=0,Z=-200})
local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
update(widget,target)
assert(position(widget).Y<ui(target).Y)
flag.at={X=20000,Y=4000,Z=0} -- taken from the stand
hook(widget,target) -- the game skipped its write this time
assert(near(position(widget).Y,ui(target).Y),'old lift left behind')
update(widget,target)
assert(near(position(widget).X,ui(target).X) and near(position(widget).Y,ui(target).Y))
''', scale=0.75)

    def test_stand_icon_is_lifted_only_while_its_flag_is_home_by_state(self):
        # #522: a flag carried or dropped next to its stand is not home; the stand icon
        # stays at ground level. Returned, it is lifted again.
        self.placement(r'''
local flag,target=home({X=5000,Y=0,Z=-200})
local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
local function lifted() update(widget,target);return position(widget).Y<ui(target).Y-1 end
local function ground() return near(position(widget).X,ui(target).X) and near(position(widget).Y,ui(target).Y) end
assert(lifted(),'home flag must lift the stand icon')
flag.heldBy={bReturned=false,Holder={}} -- picked up, still within 1 m of the stand
flag.at={X=flag.at.X+60,Y=flag.at.Y+60,Z=flag.at.Z}
assert(not lifted() and ground(),'carried flag next to its stand lifted the icon')
flag.heldBy={bReturned=false} -- dropped right next to the stand
assert(not lifted() and ground(),'dropped flag next to its stand lifted the icon')
flag.at={X=20000,Y=4000,Z=0} -- dropped far away
assert(not lifted() and ground())
flag.heldBy={bReturned=true};flag.at={X=5000,Y=0,Z=-200} -- returned
assert(lifted(),'returned flag must lift the icon again')
flag.heldBy={} -- unreadable state: keep the last lift rather than drop onto the flag
local before=position(widget).Y
update(widget,target)
assert(near(position(widget).Y,before),'unreadable state dropped the lift')
''', scale=0.75)

    def test_other_overlays_and_other_players_widgets_are_left_alone(self):
        self.placement(r'''
local flag,target=home({X=4000,Y=0,Z=0})
local other=placed_widget('UI_Game_Overlay_Generator',flag)
update(other,target)
local remote=placed_widget('UI_Game_Overlay_FlagBase',flag)
rawset(remote,'GetOwningPlayer',function() return {IsLocalPlayerController=function() return false end,IsValid=function() return true end} end)
update(remote,target)
assert(near(position(other).Y,ui(target).Y) and near(position(remote).Y,ui(target).Y))
assert(other.scaleWrites==0 and remote.scaleWrites==0,'only the local flag icons are changed')
''', scale=0.5)

    def test_missing_retail_names_are_reported_once_with_the_widget_class(self):
        self.placement(r'''
local flag,target=home({X=4000,Y=0,Z=0})
local stand=placed_widget('UI_Game_Overlay_FlagBase',flag)
rawset(stand,'CachedFlag',nil)
update(stand,target);update(stand,target)
assert(reported('FLAG_MARKER_UNAVAILABLE|class=UI_Game_Overlay_FlagBase_C|missing=CachedFlag')==1)
local bare=placed_widget('UI_Game_Overlay_FlagObjective',flag)
rawset(bare,'Container',nil)
hook(bare,target);hook(bare,target)
assert(reported('FLAG_MARKER_UNAVAILABLE|class=UI_Game_Overlay_FlagObjective_C|missing=Container')==1)
''', scale=0.5)

    def test_one_hook_per_runtime_across_marker_services(self):
        self.placement(r'''
local second=flag_marker_policy(policy_env())
second(pc,ps,gs)
assert(f.registrations==1,'a later match added a second native hook')
assert(reported('FLAG_MARKER_PLACEMENT_READY|owner=after_native_update_position_vector|size=0.5')==2)
local flag,target=home({X=4200,Y=0,Z=0})
local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
update(widget,target)
assert(drawn(widget)==0.5 and position(widget).Y<ui(target).Y,'the current match handles the hook')
''', scale=0.5)

STAND_LIFT = r"""
-- A stand at the flag's home, and the game's placement under #1072's reading: the stand icon goes to the stand's
-- location plus the widget's VectorOffset. ignoreOffset is a game that places it at the stand's own target.
local function stand_actor(at)
    local stand={at=at}
    function stand:K2_GetActorLocation() return {X=self.at.X,Y=self.at.Y,Z=self.at.Z} end
    function stand:GetAddress() return self end
    return stand
end
local original={X=0,Y=0,Z=150}
local function offset_write(widget,ignoreOffset)
    local stand=widget.CachedTopFlagStandActor
    local v=ignoreOffset and original or widget.VectorOffset
    native_write(widget,{X=stand.at.X+v.X,Y=stand.at.Y+v.Y,Z=stand.at.Z+v.Z})
end
local overlay=f.overlays[1]
local function stand_icon(at)
    local flag=world_flag(at)
    local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
    local stand=stand_actor(at)
    rawset(widget,'CachedTopFlagStandActor',stand)
    overlay.FlagStands.items[#overlay.FlagStands.items+1]=widget
    return widget,flag,stand
end
-- The flag handoff's replication hooks, as client.lua passes them on: the stand flag's handler by address.
local function replicated(flag)
    local event=flagStandEvents[flag:GetAddress()]
    if event then event(flag:GetAddress()) end
end
-- One game frame: runs what the frame step queued for it.
local function frame()
    local queued=f.frameQueue
    f.frameQueue={}
    for _,fn in ipairs(queued) do fn() end
    return #queued
end
local function lift(widget) return widget.Container.RenderTransform.Translation end
-- The icon's bottom edge clears the flag top by the margin exactly, or the icon is at the native target.
local function clears(widget,top,scale)
    return near(position(widget).Y+BOTTOM*scale,ui(top).Y-8) and near(position(widget).X,ui(top).X)
end
"""


class FlagStandLiftTest(unittest.TestCase):
    """flag-stand-lift-on-state (#1072): the home-stand lift is set on state changes, not on every placement."""

    def lift(self, body, scale=0.5, size_file=None, mutate=None):
        RetailFlagOverlayTest.run_lua(self, PLACEMENT + r'''
f.overlay();tick(1)
assert(f.reports[1]=='FLAG_MARKER_STATE_READY|owner=flag_replication_and_stand_offset|size='..@@SIZE@@,f.reports[1])
assert(f.registrations==0,'the stand lift registered a native hook of its own')
''' .replace('@@SIZE@@', repr(scale)) + STAND_LIFT + body + '\nassert(#errors==0)\nreturn true',
                                      scale=scale, size_file=size_file, mutate=mutate)

    # The guard: no hook on the game's placement, and one lift that holds while the view and range change.
    def test_guard_the_lift_is_set_once_and_the_game_carries_it_at_every_range_and_view(self):
        self.lift(r'''
assert(not f.hooks[root..'UpdatePosition_Vector'],'a hook runs on every native placement')
local near_,nearFlag=stand_icon({X=2000,Y=300,Z=-150})
local far_,farFlag=stand_icon({X=66800,Y=1200,Z=400})
tick(2)
for _,w in ipairs({near_,far_}) do
    local v,stand=w.VectorOffset,w.CachedTopFlagStandActor
    assert(near(v.Z,200) and near(v.X,0) and near(v.Y,0),'the offset is not the flag top: '..v.Z)
    assert(near(lift(w).Y,-(8+BOTTOM*0.5)) and lift(w).X==0,'the pixel lift is not the bottom edge and margin')
end
local writes=near_.Container.translationWrites+far_.Container.translationWrites
for _,view in ipairs({{W=1920,H=1080},{W=3440,H=1440}}) do
    for _,dpi in ipairs({1.0,1.3333,2.0}) do
        f.view,f.dpi=view,dpi
        for _,w in ipairs({near_,far_}) do
            offset_write(w)
            local at=w.CachedTopFlagStandActor.at
            assert(clears(w,{X=at.X,Y=at.Y,Z=at.Z+200},0.5),'the icon does not sit just above the flag')
            assert(w.Container.Slot.writes==0)
        end
    end
end
assert(near_.Container.translationWrites+far_.Container.translationWrites==writes,'the lift was written again')
''')

    def test_undo_proof_the_placement_hook_is_back_without_the_fix(self):
        with self.assertRaises(Exception):
            self.lift("assert(not f.hooks[root..'UpdatePosition_Vector'],'a hook runs on every native placement')",
                      mutate=lambda source: source.replace("        if env.placement=='hook' then\n",
                                                           "        if true then\n", 1))

    def test_guard_the_flag_leaving_and_coming_home_moves_the_icon_at_once(self):
        # #522: away puts the icon on the stand's own target (the ground); home lifts it again, in the frame the
        # flag's replication arrives (taken: its attachment; returned: its move home).
        self.lift(r'''
local widget,flag,stand=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
local top={X=2000,Y=0,Z=0}
offset_write(widget);assert(clears(widget,top,0.5))
flag.heldBy={bReturned=false,Holder={}}
flag.at={X=9000,Y=900,Z=0}
replicated(flag)
assert(widget.VectorOffset==original or (widget.VectorOffset.Z==150 and widget.VectorOffset.X==0),'own offset not back')
assert(lift(widget).Y==0,'the icon stayed lifted over an empty stand')
offset_write(widget)
assert(near(position(widget).Y,ui({X=2000,Y=0,Z=-50}).Y),'the icon is not on the stand target')
flag.heldBy={bReturned=true};flag.at={X=2000,Y=0,Z=-200}
replicated(flag)
offset_write(widget);assert(clears(widget,top,0.5),'returned flag not lifted at once')
tick(3)
for _,line in ipairs(f.reports) do assert(not line:find('FLAG_STAND_LIFT_LATE',1,true),line) end
''')

    def test_undo_proof_without_the_flag_event_the_icon_waits_for_the_pass(self):
        with self.assertRaises(Exception):
            self.lift(r'''
local widget,flag=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
flag.heldBy={bReturned=false,Holder={}};flag.at={X=9000,Y=900,Z=0}
replicated(flag)
assert(lift(widget).Y==0,'the icon stayed lifted over an empty stand')
''', mutate=lambda source: source.replace("                    flagStandEvents[id]=on_flag_event\n", "", 1))

    # The held state can come in a later update than the attachment: the stand is set from its state each frame for
    # a short while after the event, and the frames stop once that window and the edge have nothing left.
    def test_guard_a_held_state_after_the_attachment_is_set_within_the_window(self):
        self.lift(r'''
local widget,flag=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
flag.at={X=9000,Y=900,Z=0}
replicated(flag) -- the attachment, the held state still says home
assert(lift(widget).Y<0)
flag.heldBy={bReturned=false,Holder={}}
f.clock=0.2;frame()
assert(lift(widget).Y==0,'the state that came a frame later waited for the pass')
f.clock=0.8;frame() -- the window is over; the away icon has no edge to watch
assert(#f.frameQueue==0,'the frame step kept running with nothing to do')
flag.heldBy={bReturned=true};flag.at={X=2000,Y=0,Z=-200}
f.clock=0.9;frame()
assert(lift(widget).Y==0,'a frame step ran after it stopped')
replicated(flag)
assert(lift(widget).Y<0 and #f.frameQueue==1,'the next event did not start the frame step again')
tick(3)
for _,line in ipairs(f.reports) do assert(not line:find('FLAG_STAND_LIFT_LATE',1,true),line) end
''')

    def test_undo_proof_without_the_window_a_later_held_state_waits_for_the_pass(self):
        with self.assertRaises(Exception):
            self.lift(r'''
local widget,flag=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
replicated(flag)
flag.heldBy={bReturned=false,Holder={}}
f.clock=0.2;frame()
assert(lift(widget).Y==0,'the state that came a frame later waited for the pass')
''', mutate=lambda source: source.replace(
                "if now>row.endAt or not valid(row.widget) then settling[address]=nil else settle_stand(row.widget) end",
                "settling[address]=nil", 1))

    def test_only_a_stand_flag_sets_a_stand_and_the_first_event_is_said_once(self):
        self.lift(r'''
local widget,flag=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
local other=world_flag({X=500,Y=0,Z=0})
replicated(other)
assert(reported('FLAG_STAND_FLAG_EVENT_SEEN')==0,'another actor counted as a stand flag')
replicated(flag);replicated(flag)
assert(reported('FLAG_STAND_FLAG_EVENT_SEEN')==1)
''')

    def test_a_flag_event_before_the_flag_is_back_on_its_stand_keeps_the_measured_offset(self):
        self.lift(r'''
local widget,flag,stand=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
flag.heldBy={bReturned=false};replicated(flag)
flag.heldBy={bReturned=true};flag.at={X=7000,Y=3000,Z=0} -- home by state; its place not replicated yet
replicated(flag)
assert(near(widget.VectorOffset.Z,200),'the offset was measured again from a flag not on its stand')
''')

    def test_a_missed_flag_event_is_set_by_the_next_pass_and_reported_once(self):
        self.lift(r'''
local widget,flag=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
flag.heldBy={bReturned=false}
tick(3)
assert(lift(widget).Y==0)
flag.heldBy={bReturned=true};tick(4)
assert(lift(widget).Y<0)
assert(reported('FLAG_STAND_LIFT_LATE|from=home|to=away|stand=level')==1)
for _,line in ipairs(f.reports) do assert(not line:find('FLAG_STAND_LIFT_LATE|from=away',1,true),line) end
''')

    def test_a_new_size_rescales_the_lift_and_keeps_the_offset(self):
        with tempfile.TemporaryDirectory() as folder:
            path = (Path(folder) / 'flag-marker-size.json').as_posix()
            Path(path).write_text('{"sizePercent": 50}', encoding='ascii')
            self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
local file=assert(io.open(@@PATH@@,'wb'));file:write('{"sizePercent": 100}');file:close()
tick(3)
assert(drawn(widget)==1)
assert(near(lift(widget).Y,-(8+BOTTOM)),'the lift did not follow the size')
assert(near(widget.VectorOffset.Z,200))
offset_write(widget);assert(clears(widget,{X=2000,Y=0,Z=0},1))
'''.replace('@@PATH@@', json.dumps(path)), size_file=path)

    def test_guard_an_icon_size_read_on_the_second_try_is_not_reported(self):
        # The icon has no size until the game first lays it out: one miss is normal, two are reported (once).
        self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
local container=widget.Container
local size=container.GetDesiredSize
rawset(container,'GetDesiredSize',function() return {} end)
tick(2)
rawset(container,'GetDesiredSize',size)
tick(3)
for _,line in ipairs(f.reports) do assert(not line:find('FLAG_STAND_LIFT_KEPT',1,true),line) end
assert(near(lift(widget).Y,-(8+BOTTOM*0.5)),'the size read on the second try did not set the lift')
local other=stand_icon({X=3000,Y=0,Z=-200})
rawset(other.Container,'GetDesiredSize',function() return {} end)
tick(4);tick(5);tick(6)
assert(reported('FLAG_STAND_LIFT_KEPT|reason=icon_size')==1,'two misses are not reported once')
''')

    def test_undo_proof_the_first_size_miss_is_reported_without_the_fix(self):
        with self.assertRaises(Exception):
            self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
rawset(widget.Container,'GetDesiredSize',function() return {} end)
tick(2)
for _,line in ipairs(f.reports) do assert(not line:find('FLAG_STAND_LIFT_KEPT',1,true),line) end
''', mutate=lambda source: source.replace('if entry.sizeMisses>=2 then', 'if entry.sizeMisses>=1 then', 1))

    def test_at_the_screen_edge_the_icon_is_not_lifted(self):
        # #491: next to your own flag the flag top is above the screen and the game holds the icon at the edge. The
        # frame step reads the game's edge state of each lifted stand icon every frame, and writes only on a change.
        self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
assert(#f.frameQueue==1,'no frame step while a stand icon is lifted')
rawset(widget,'bIsOffScreen',true);frame()
assert(lift(widget).Y==0,'lifted off the screen at the edge')
local writes=widget.Container.translationWrites
for _=1,5 do assert(frame()==1,'the frame step stopped at the edge') end
assert(widget.Container.translationWrites==writes,'the translation was written again without a change')
rawset(widget,'bIsOffScreen',false);frame()
assert(lift(widget).Y<0,'not lifted again back on screen')
tick(3)
assert(reported('FLAG_STAND_EDGE_LATE')==0,'the frame step left the edge to the pass')
''')

    def test_undo_proof_without_the_frame_step_the_edge_waits_for_the_pass(self):
        with self.assertRaises(Exception):
            self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
rawset(widget,'bIsOffScreen',true);frame()
assert(lift(widget).Y==0,'lifted off the screen at the edge')
''', mutate=lambda source: source.replace(
                "        if offsetCheck~='unused' and lifts.edges()>0 then schedule() end\n", "", 1))

    def test_guard_the_frame_step_stops_with_no_lifted_icon_and_after_the_match(self):
        self.lift(r'''
local widget,flag=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
assert(#f.frameQueue==1)
flag.heldBy={bReturned=false,Holder={}};tick(3) -- away, with no event: the pass sets it
f.clock=1;frame()
assert(#f.frameQueue==0,'the frame step runs with no stand icon lifted')
flag.heldBy={bReturned=true};tick(4)
assert(#f.frameQueue==1,'the pass did not start the frame step for a lifted icon')
rawset(widget,'invalid',true) -- the match is left: its widgets are gone
f.clock=2;frame()
assert(#f.frameQueue==0,'the frame step outlived the match')
''')

    def test_guard_an_error_in_the_frame_step_does_not_end_it(self):
        self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
local container=widget.Container
local write=container.SetRenderTranslation
rawset(container,'SetRenderTranslation',function() error('failed write') end)
rawset(widget,'bIsOffScreen',true)
f.clock=0.1;frame()
assert(#errors==1 and errors[1]:find('|stand_step|',1,true),tostring(errors[1]))
assert(#f.frameQueue==1,'the frame step ended after an error')
rawset(container,'SetRenderTranslation',write)
errors[1]=nil
rawset(widget,'bIsOffScreen',false);f.clock=0.2;frame()
rawset(widget,'bIsOffScreen',true);f.clock=0.3;frame()
assert(lift(widget).Y==0,'the frame step after the error did not set the edge')
''')

    # Review of d7feada: a step taken as lost after a frame over a second may only be late. Only the newest queued
    # step runs, so a hitch never leaves two chains queuing every frame.
    def test_guard_a_late_step_and_its_replacement_run_as_one_chain(self):
        self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
assert(#f.frameQueue==1)
f.clock=2;tick(3) -- a frame over a second: the pass takes the queued step as lost and queues another
assert(#f.frameQueue==2)
frame()
assert(#f.frameQueue==1,'two frame step chains after a long frame: '..#f.frameQueue)
f.clock=2.1;frame()
assert(#f.frameQueue==1)
rawset(widget,'bIsOffScreen',true);f.clock=2.2;frame()
assert(lift(widget).Y==0,'the chain that was kept does not read the edge')
''')

    def test_undo_proof_both_steps_run_without_the_generation(self):
        with self.assertRaises(Exception):
            self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
f.clock=2;tick(3)
frame()
assert(#f.frameQueue==1,'two frame step chains after a long frame: '..#f.frameQueue)
''', mutate=lambda source: source.replace('if gen==stepGen then step() end', 'step()', 1))

    def test_guard_a_step_failing_every_frame_stops_and_the_pass_starts_it_again(self):
        self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
local address=widget.GetAddress
rawset(widget,'GetAddress',function() error('failed read') end)
for i=1,3 do f.clock=i/10;frame() end
assert(#f.frameQueue==0,'a step failing each frame kept running')
assert(#errors==1,'the step error was not reported once')
errors[1]=nil
rawset(widget,'GetAddress',address)
tick(9)
assert(#f.frameQueue==1,'the pass did not start the step again')
rawset(widget,'bIsOffScreen',true);f.clock=1;frame()
assert(lift(widget).Y==0)
''')

    def test_undo_proof_an_error_ends_the_frame_step_without_the_fix(self):
        with self.assertRaises(Exception):
            self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
rawset(widget.Container,'SetRenderTranslation',function() error('failed write') end)
rawset(widget,'bIsOffScreen',true)
f.clock=0.1;frame()
errors[1]=nil
assert(#f.frameQueue==1,'the frame step ended after an error')
''', mutate=lambda source: source.replace(
                "'|'..tostring(why):sub(1,500))\n            end\n            if stepErrors<3 then schedule() end\n",
                "'|'..tostring(why):sub(1,500))\n            end\n", 1))

    # Review of #1072 piece 1: the frame step is the early path, the pass the sure one.
    def test_guard_a_missed_edge_is_covered_by_the_next_pass(self):
        self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
assert(lift(widget).Y<0)
f.frameQueue={} -- frames lost
rawset(widget,'bIsOffScreen',true);f.clock=2;tick(3)
assert(#f.frameQueue==1,'a lost frame step was not started again')
assert(lift(widget).Y==0,'still lifted at the edge without the frame step')
rawset(widget,'bIsOffScreen',false);tick(4)
assert(lift(widget).Y<0,'not lifted again back on screen')
assert(reported('FLAG_STAND_EDGE_LATE')==1)
''')

    def test_guard_a_widget_given_to_another_stand_measures_its_offset_again(self):
        self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
tick(2)
assert(near(widget.VectorOffset.Z,200))
local other=stand_actor({X=2000,Y=0,Z=-400})
rawset(widget,'CachedTopFlagStandActor',other)
tick(3)
assert(near(widget.VectorOffset.Z,400),'the old stand\'s offset stayed on the new stand: '..widget.VectorOffset.Z)
for _,line in ipairs(f.reports) do assert(not line:find('FLAG_STAND_LIFT_LATE',1,true),line) end
''')

    def test_guard_the_offset_is_confirmed_once_a_match(self):
        self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
tick(2);offset_write(widget);tick(3);tick(4)
assert(reported('FLAG_STAND_OFFSET|used')==1)
assert(not f.hooks[root..'UpdatePosition_Vector'])
''')

    def test_guard_a_game_that_ignores_the_offset_gets_the_placement_hook(self):
        self.lift(r'''
local widget,flag=stand_icon({X=2000,Y=0,Z=-200})
tick(2);offset_write(widget,true);tick(3)
assert(reported('FLAG_STAND_OFFSET|unused|placement=hook')==1)
assert(widget.VectorOffset.Z==150 and widget.VectorOffset.X==0,'own offset not put back')
assert(reported('FLAG_MARKER_PLACEMENT_READY|owner=after_native_update_position_vector|size=0.5')==1)
local target={X=2000,Y=0,Z=-50}
update(widget,target)
assert(near(position(widget).Y+BOTTOM*0.5,ui({X=2000,Y=0,Z=0}).Y-8),'the hook does not lift the icon')
replicated(flag);f.clock=1;frame();tick(5)
update(widget,target)
assert(near(position(widget).Y+BOTTOM*0.5,ui({X=2000,Y=0,Z=0}).Y-8),'the state path undid the hook lift')
''')

    def fallback(self, body):
        # Force the real offset verdict. Each read of Container wraps the same underlying panel anew.
        RetailFlagOverlayTest.run_lua(self, PLACEMENT + r'''
local percent=25
io.open=function(path,mode)
    assert(path=='mock-size' and mode=='rb')
    return {read=function() return '{"sizePercent":'..percent..'}' end,close=function()end}
end
local env,names=policy_env(),setmetatable({},{__mode='k'})
env.keep=function(o) names[o]=o.name;return o end
env.valid=function(o) return valid(o) and (not names[o] or names[o]==o.name) end
observe=flag_marker_policy(env)
f.overlay();tick(1)
''' + STAND_LIFT + r'''
local widget,flag=stand_icon({X=2000,Y=0,Z=-200})
local target,top={X=2000,Y=0,Z=-50},{X=2000,Y=0,Z=0}
local panel=widget.Container
panel.name='First'
function panel:GetAddress() return 91 end
rawset(widget,'GetAddress',function() return 50 end)
rawset(widget,'Container',nil)
getmetatable(widget).__index=function(_,key)
    if key=='Container' then return setmetatable({},{__index=panel,__newindex=panel}) end
end
tick(2);offset_write(widget,true);tick(3)
assert(reported('FLAG_STAND_OFFSET|unused|placement=hook')==1 and f.registrations==1)
update(widget,target);assert(clears(widget,top,0.25))
collectgarbage('collect')
local function resize(p)
    percent=p;tick(f.now+1);update(widget,target)
    assert(drawn(widget)==p/100)
end
''' + body + '\nassert(#errors==0,table.concat(errors))\nreturn true', scale=0.25, size_file='mock-size')

    def test_guard_fresh_wrappers_keep_the_lift_through_a_resize(self):
        self.fallback(r'''
function panel:GetDesiredSize() return {} end
resize(50);assert(clears(widget,top,0.5))
resize(100);assert(clears(widget,top,1))
local writes=panel.translationWrites
update(widget,target)
assert(panel.translationWrites==writes and reported('FLAG_STAND_LIFT_KEPT|reason=icon_size')==1)
flag.heldBy.bReturned=false;update(widget,target)
flag.heldBy.bReturned=true;resize(25);assert(lift(widget).Y==0)
''')

    def test_guard_a_fading_stand_keeps_the_current_screen_clamp(self):
        self.fallback(r'''
function panel:GetDesiredSize() return {Y=0} end
flag.at={X=300,Y=0,Z=40};flag.Mesh.base=flag.at
target={X=300,Y=0,Z=190}
resize(100);assert(near(position(widget).Y-32,0))
flag.Mesh.invalid=true -- the projection fails too, so clamp the last good projection at this size
resize(50);assert(near(position(widget).Y-16,0))
flag.Mesh.invalid=false
update(widget,{X=-1,Y=0,Z=0});resize(25);assert(lift(widget).Y==0)
''')

    def test_guard_a_new_container_never_inherits_the_previous_lift(self):
        for address in (91, 92):
            with self.subTest(address=address):
                self.fallback(r'''
if ADDRESS==91 then panel.name='Recycled' end -- otherwise the old panel is still valid elsewhere
panel=placed_widget('UI_Game_Overlay_FlagBase',flag).Container
panel.name='Replacement'
function panel:GetAddress() return ADDRESS end
function panel:GetDesiredSize() return {} end
update(widget,target)
assert(drawn(widget)==0.25 and lift(widget).Y==0)
resize(50);assert(lift(widget).Y==0)
'''.replace('ADDRESS', str(address)))

    def test_guard_a_new_widget_in_the_same_slot_starts_without_a_lift(self):
        self.fallback(r'''
rawset(widget,'invalid',true)
widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
rawset(widget,'GetAddress',function() return 50 end)
rawset(widget,'Container',panel)
panel.RenderTransform.Translation={X=0,Y=0}
function panel:GetDesiredSize() return {} end
update(widget,target)
assert(lift(widget).Y==0)
''')

    def test_guard_the_fallback_releases_a_retired_widget(self):
        self.fallback(r'''
local old=setmetatable({widget},{__mode='v'})
rawset(widget,'invalid',true)
overlay.FlagStands.items={}
widget,panel=nil,nil
tick(4);collectgarbage('collect')
assert(old[1]==nil,'the hook still retains the retired widget')
''')

    def test_a_stand_too_close_to_tell_gets_no_verdict(self):
        self.lift(r'''
local widget=stand_icon({X=40000,Y=0,Z=-200}) -- offset and own target under 16 px apart
for second=2,40 do offset_write(widget,true);tick(second) end
for _,line in ipairs(f.reports) do assert(not line:find('FLAG_STAND_OFFSET|',1,true),'a verdict: '..line) end
''')

    def test_an_icon_at_neither_point_is_reported_unchecked_after_30_tries(self):
        self.lift(r'''
local widget=stand_icon({X=2000,Y=0,Z=-200})
for second=2,40 do widget.Container.Slot.position={X=5,Y=5};tick(second) end
local n,line=0
for _,l in ipairs(f.reports) do if l:find('FLAG_STAND_OFFSET|',1,true) then n=n+1;line=l end end
assert(n==1 and line:find('^FLAG_STAND_OFFSET|unchecked|fromTop=%d+|fromOwn=%d+$'),tostring(line))
assert(lift(widget).Y<0,'the lift stays when no verdict')
''')

    def test_the_current_service_takes_the_flag_events_with_no_hook_of_its_own(self):
        self.lift(r'''
local second=flag_marker_policy(policy_env())
second(pc,ps,gs)
assert(f.registrations==0,'a marker service registered a native hook: '..f.registrations)
local widget,flag=stand_icon({X=2000,Y=0,Z=-200})
f.now=2;second(pc,ps,gs)
flag.heldBy={bReturned=false};replicated(flag)
assert(lift(widget).Y==0,'the current service does not handle the flag event')
''')
