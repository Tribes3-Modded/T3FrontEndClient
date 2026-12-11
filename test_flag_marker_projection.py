"""Exercise the late-binding adapter around the retail world flag widgets."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


SOURCE = Path(__file__).with_name('lua') / 'client.lua'
FIXTURE = r'''
local f={flags={},stands={},overlays={},now=0}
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
function f.flag(team,foreign)
    local flag=object('flag',foreign and otherWorld or world)
    flag.r_TeamId=team
    f.flags[#f.flags+1]=flag
    return flag
end
function f.stand()
    f.stands[#f.stands+1]=object('base',world)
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
        for _,flag in ipairs(f.flags) do
            if valid(flag) and flag:GetWorld()==world then
                self.Flags.items[#self.Flags.items+1]=f.marker('UI_Game_Overlay_FlagObjective',flag)
            end
        end
    end
    function overlay:UpdateFlagStands()
        self.standBinds=self.standBinds+1
        self.FlagStands.items={f.marker('UI_Game_Overlay_FlagBase')}
    end
    f.overlays[#f.overlays+1]=overlay
    return overlay
end
'''


class RetailFlagOverlayTest(unittest.TestCase):
    def run_lua(self, case, scale=None):
        source = SOURCE.read_text(encoding='utf-8')
        start = source.index('local function enabled_flag_markers(env)')
        end = source.index('local shockLanceVisualFailed', start)
        adapter = source[start:end]
        if scale is not None:
            adapter = adapter.replace('local markerScale=1.0', f'local markerScale={scale}', 1)
        setup = """
local observe=enabled_flag_markers({valid=valid,report=function()end})
local function tick(now)
    f.now=now
    observe(pc,ps,gs)
end
"""
        self.assertTrue(LuaRuntime().execute(FIXTURE + adapter + setup + case))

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
