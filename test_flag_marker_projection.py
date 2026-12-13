"""Exercise the late-binding adapter around the retail world flag widgets."""
from pathlib import Path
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
    function o:GetClass()
        return {GetFullName=function()
            return 'WidgetBlueprintGeneratedClass /Game/UI/Components/Game/Overlays/'..class..'.'..class..'_C'
        end}
    end
    function o:GetWorld() return w end
    function o:GetAddress() return self end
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
    f.flags[#f.flags+1]=flag
    return flag
end
function f.stand(team)
    local stand=object('base',world)
    stand.TeamNum=team or 1
    f.stands[#f.stands+1]=stand
    return stand
end
function f.marker(class,flag)
    local widget=object(class,world)
    widget.CachedActor=flag
    widget.scaleWrites=0
    local content={RenderTransform={Translation={X=0,Y=0},Scale={X=1,Y=1}}}
    function content:IsValid() return true end
    function content:GetAddress() return self end
    function content:SetRenderTransformPivot(pivot) widget.pivot=pivot end
    function content:SetRenderScale(scale)
        widget.scale=scale
        widget.scaleWrites=widget.scaleWrites+1
        self.RenderTransform.Scale={X=scale.X,Y=scale.Y}
    end
    function content:GetDesiredSize() return {X=64,Y=80} end
    widget.Content=content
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
                self.FlagStands.items[#self.FlagStands.items+1]=widget
            end
        end
    end
    f.overlays[#f.overlays+1]=overlay
    return overlay
end
'''


class RetailFlagOverlayTest(unittest.TestCase):
    def run_lua(self, case, scale=None, *, enabled=True):
        source = SOURCE.read_text(encoding='utf-8')
        start = source.index('local function flag_marker_placement(env)')
        end = source.index('local shockLanceVisualFailed', start)
        adapter = source[start:end]
        if scale is not None:
            adapter = adapter.replace('local markerScale=1.0', f'local markerScale={scale}', 1)
        setup = """
local errors={}
f.reports={}
local observe=flag_marker_policy({enabled=ENABLED,scope=function()end,valid=valid,signature=function() end,
    register=function(path,pre,post) f.hooks[path]=post end,report=function(line)
    f.reports[#f.reports+1]=line
    if line:find('OPTIONAL_FLAG_MARKER_ERROR',1,true) then errors[#errors+1]=line end
end})
local function tick(now)
    f.now=now
    observe(pc,ps,gs)
end
"""
        self.assertTrue(LuaRuntime().execute(FIXTURE + adapter + setup.replace("ENABLED", str(enabled).lower()) + case))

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

PLACEMENT = r'''
f.view={W=3440,H=1440}
local function project(p)
    if p.X<=0 then return false end
    local focal=(f.view.W/2)/math.tan(math.rad(60))
    return true,{X=f.view.W/2+focal*p.Y/p.X,Y=f.view.H/2-focal*p.Z/p.X}
end
local flagKind,standKind=libraries['/Script/Topaz.TopPickup_Flag'],libraries['/Script/Topaz.TopFlagStand']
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
local function actor(kind,at)
    local a={at=at}
    function a:IsA(k) return k==kind end
    function a:K2_GetActorLocation() return {X=self.at.X,Y=self.at.Y,Z=self.at.Z} end
    return a
end
local function world_flag(at)
    local flag=actor(flagKind,at)
    flag.Mesh={base=at}
    return flag
end
local function placed_widget(class)
    local widget=f.marker(class)
    rawset(widget,'Slot',{position={X=0,Y=0}})
    function widget.Slot:GetPosition() return {X=self.position.X,Y=self.position.Y} end
    function widget.Slot:SetPosition(p) self.position={X=p.X,Y=p.Y} end
    rawset(widget,'GetOwningPlayer',function() return pc end)
    rawset(widget,'GetDesiredSize',function() return {X=64,Y=120} end)
    return widget
end
-- The retail native write: the icon centred on its target, or clamped to the edge.
-- The retail update also rewrites its icon group's whole render transform, which
-- resets a size written earlier (test-v2026.12.13.005).
local function native_write(widget,target)
    local content=rawget(widget,'Content')
    if content then
        content.RenderTransform={Translation={X=0,Y=0},Scale={X=1,Y=1}}
        rawset(widget,'scale',{X=1,Y=1})
    end
    local front,screen=project(target)
    local x,y=front and screen.X/f.dpi,front and screen.Y/f.dpi
    if not x or x<0 or x>f.view.W/f.dpi or y<0 or y>f.view.H/f.dpi then
        x,y=f.view.W/f.dpi-32,f.view.H/f.dpi/2
    end
    widget.Slot.position={X=x,Y=y}
end
local root='/Script/ValhallaUI.ValRHUIGameOverlay:'
local function update_actor(widget,target)
    native_write(widget,target:K2_GetActorLocation())
    f.hooks[root..'UpdatePosition']({get=function() return widget end},{},{get=function() return target end})
end
local function update_vector(widget,v)
    native_write(widget,v)
    f.hooks[root..'UpdatePosition_Vector']({get=function() return widget end},{},{get=function() return v end})
end
local function ui(point)
    local _,screen=project(point)
    return {X=screen.X/f.dpi,Y=screen.Y/f.dpi}
end
local function near(a,b) return math.abs(a-b)<0.01 end
local function drawn(widget)
    local scale=widget.Content.RenderTransform.Scale
    return scale.X,scale.Y
end
'''


class FlagMarkerPlacementTest(unittest.TestCase):
    """#416: each icon sits on its flag at every marker size, viewport and UI scale."""

    def placement(self, body, scale=1.0):
        RetailFlagOverlayTest.run_lua(self, PLACEMENT + r'''
f.overlay();tick(1)
assert(f.reports[1]=='FLAG_MARKER_PLACEMENT_READY|owner=after_native_update_position|size='..@@SIZE@@,
    'the log must show the size the runtime saw')
'''.replace('@@SIZE@@', repr(scale)) + r'''
assert(f.hooks[root..'UpdatePosition'] and f.hooks[root..'UpdatePosition_Vector'] and #errors==0)
''' + body + '\nassert(#errors==0)\nreturn true', scale=scale)

    def test_icon_stays_on_its_flag_and_only_its_size_changes(self):
        for quarter in (1, 2, 3, 4):
            with self.subTest(size=quarter * 25):
                self.placement(r'''
local scale=@@SCALE@@
for _,view in ipairs({{W=1920,H=1080},{W=2560,H=1440},{W=3440,H=1440}}) do
    for _,dpi in ipairs({1.0,1.3333,2.0}) do
        f.view,f.dpi=view,dpi
        -- Close (about 42 m) and far (about 670 m) loose flags.
        for _,at in ipairs({{X=4200,Y=300,Z=-150},{X=66800,Y=1200,Z=400}}) do
            local flag=world_flag(at)
            local widget=placed_widget('UI_Game_Overlay_FlagObjective')
            rawset(widget,'CachedActor',flag)
            -- Every native update resets the icon group; the size must survive each one.
            for _=1,3 do
                update_actor(widget,flag)
                local x,y=drawn(widget)
                assert(x==scale and y==scale,'the saved marker size did not survive the native update')
            end
            if scale==1 then
                assert(widget.scaleWrites==0,'full size leaves the native icon alone')
            else
                assert(widget.pivot.X==0.5 and widget.pivot.Y==0.5,
                    'marker size must scale the icon about its own centre')
            end
            local top=ui({X=at.X,Y=at.Y,Z=at.Z+200})
            local pos=widget.Slot.position
            local bottom=pos.Y+80*scale/2
            assert(near(pos.X,top.X),'icon left its flag')
            assert(near(bottom,top.Y-8),'icon bottom is not just above the flag top')
            assert(bottom<ui(at).Y,'icon covers the flag')
        end
    end
end
'''.replace('@@SCALE@@', str(quarter / 4)), scale=quarter / 4)

    def test_carried_flag_keeps_the_native_carrier_target(self):
        self.placement(r'''
f.dpi=1.3333
local flag=world_flag({X=3000,Y=0,Z=0})
flag.r_HeldBy={}
local widget=placed_widget('UI_Game_Overlay_FlagObjective')
rawset(widget,'CachedActor',flag)
local holder={X=3000,Y=-200,Z=190}
update_vector(widget,holder)
assert(near(widget.Slot.position.X,ui(holder).X) and near(widget.Slot.position.Y,ui(holder).Y))
assert(drawn(widget)==0.5,'a carried flag icon keeps the saved size')
''', scale=0.5)

    def test_off_screen_flag_keeps_the_native_edge_clamp(self):
        self.placement(r'''
f.dpi=1.3333
local flag=world_flag({X=1000,Y=9000,Z=0})
local widget=placed_widget('UI_Game_Overlay_FlagObjective')
rawset(widget,'CachedActor',flag)
update_actor(widget,flag)
assert(near(widget.Slot.position.X,f.view.W/f.dpi-32) and near(widget.Slot.position.Y,f.view.H/f.dpi/2))
assert(drawn(widget)==0.5,'an edge-clamped icon keeps the saved size')
''', scale=0.5)

    def test_home_stand_icon_clears_its_flag_and_an_empty_stand_keeps_its_target(self):
        self.placement(r'''
f.dpi=1.0
local stand=actor(standKind,{X=5000,Y=0,Z=-200})
local flag=world_flag({X=5000,Y=0,Z=-120})
local widget=placed_widget('UI_Game_Overlay_FlagBase')
rawset(widget,'CachedFlag',flag)
update_actor(widget,stand)
assert(near(widget.Slot.position.Y+80*0.75/2,ui({X=5000,Y=0,Z=80}).Y-8))
flag.at={X=20000,Y=4000,Z=0} -- taken away from the stand
update_actor(widget,stand)
assert(near(widget.Slot.position.X,ui(stand.at).X) and near(widget.Slot.position.Y,ui(stand.at).Y))
assert(drawn(widget)==0.75,'a home stand icon keeps the saved size')
''', scale=0.75)

    def test_other_overlays_and_other_players_widgets_are_left_alone(self):
        self.placement(r'''
f.dpi=1.0
local flag=world_flag({X=4000,Y=0,Z=0})
local other=placed_widget('UI_Game_Overlay_Generator')
update_actor(other,flag)
local remote=placed_widget('UI_Game_Overlay_FlagObjective')
rawset(remote,'CachedActor',flag)
rawset(remote,'GetOwningPlayer',function() return {IsLocalPlayerController=function() return false end} end)
update_actor(remote,flag)
local native=ui(flag:K2_GetActorLocation())
assert(near(other.Slot.position.Y,native.Y) and near(remote.Slot.position.Y,native.Y))
assert(other.scaleWrites==0 and remote.scaleWrites==0,'only the local flag icons are resized')
''', scale=0.5)

    def test_size_is_rewritten_only_after_a_native_reset_and_reported_once(self):
        self.placement(r'''
f.dpi=1.0
local flag=world_flag({X=4000,Y=0,Z=0})
local widget=placed_widget('UI_Game_Overlay_FlagObjective')
rawset(widget,'CachedActor',flag)
update_actor(widget,flag)
local hook=f.hooks[root..'UpdatePosition']
local writes=widget.scaleWrites
-- An update that leaves the icon group alone needs no second write.
hook({get=function() return widget end},{},{get=function() return flag end})
assert(widget.scaleWrites==writes)
update_actor(widget,flag);update_actor(widget,flag)
local found=0
for _,line in ipairs(f.reports) do
    if line:find('FLAG_MARKER_SIZE_REAPPLIED|size=0.25|found=1',1,true) then found=found+1 end
end
assert(found==1,'a native reset is reported once')
''', scale=0.25)

    def test_missing_icon_group_keeps_full_size_and_says_so(self):
        self.placement(r'''
f.dpi=1.0
local flag=world_flag({X=4000,Y=0,Z=0})
local widget=placed_widget('UI_Game_Overlay_FlagObjective')
rawset(widget,'CachedActor',flag)
rawset(widget,'Content',nil)
rawset(widget,'GetDesiredSize',function() return {X=64,Y=80} end)
update_actor(widget,flag);update_actor(widget,flag)
local found=0
for _,line in ipairs(f.reports) do
    if line=='FLAG_MARKER_SIZE_UNAVAILABLE|size=0.5|reason=no_icon_group' then found=found+1 end
end
assert(found==1)
''', scale=0.5)
