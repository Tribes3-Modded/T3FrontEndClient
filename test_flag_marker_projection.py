"""Exercise the late-binding adapter around the retail world flag widgets."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


SOURCE = Path(__file__).with_name('lua') / 'client.lua'
FIXTURE = r'''
local f={flags={},stands={},overlays={},now=0}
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
    function widget:SetRenderScale(scale)
        self.scale=scale
        self.scaleWrites=self.scaleWrites+1
    end
    return setmetatable(widget,{__newindex=function(o,key,value)
        assert(key=='scale','adapter rewrote native widget state: '..key)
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
        start = source.index('local function flag_marker_policy(env)')
        end = source.index('local shockLanceVisualFailed', start)
        adapter = source[start:end]
        if scale is not None:
            adapter = adapter.replace('local markerScale=1.0', f'local markerScale={scale}', 1)
        setup = """
local errors={}
local observe=flag_marker_policy({enabled=ENABLED,scope=function()end,valid=valid,report=function(line)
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
assert(overlay.FlagStands.items[1].scale.X==0.5)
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
assert(overlay.Flags.items[2].scaleWrites==1)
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
assert(overlay.Flags.items[1].scaleWrites==1)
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

    def test_saved_size_scales_the_outer_widget_once_including_after_rebind(self):
        self.run_lua(r'''
local one,two=f.flag(1),f.flag(2)
f.stand()
local overlay=f.overlay()
tick(1);tick(2)
local home=overlay.Flags.items[1]
local stand=overlay.FlagStands.items[1]
assert(home.scale.X==0.25 and home.scale.Y==0.25 and home.scaleWrites==1)
assert(stand.scale.X==0.25 and stand.scaleWrites==1)
two.invalid=true
f.flag(2)
tick(4);tick(5)
local replacement=overlay.Flags.items[2]
assert(replacement.scale.X==0.25 and replacement.scaleWrites==1)
assert(stand.scaleWrites==1)
return true
''', scale=0.25)
