import re
import unittest
from pathlib import Path

from lupa import LuaRuntime

SOURCE = Path(__file__).with_name('lua') / 'client.lua'

FIXTURE = r'''
local reports, calls = {}, {}
local function report(line) reports[#reports+1]=line end
local function valid(o) return o~=nil and o.dead~=true end
local function name(s) return {ToString=function() return s end} end
local layout={{'EnumProperty','InheritanceCategory'},{'FloatProperty','ForwardInheritance'},{'FloatProperty','LateralInheritance'}}
local rpc={}
function rpc:ForEachProperty(cb)
    for _,p in ipairs(layout) do
        cb({GetFullName=function() return p[1]..' /Script/Valhalla.ValPlayerController:ServerSetProjectileInheritanceSetting:'..p[2] end})
    end
end
local enum={}
function enum:ForEachName(cb)
    for i,n in ipairs({'None','Spinfusor','BoltLauncher','Chaingun','Thumper','PlasmaGun','Honorfusor','Num'}) do
        cb(name('EProjectileVelocityInheritanceCategory::'..n),i-1)
    end
end
local config={}
local settings={SavedSettingsConfig={}}
function settings.SavedSettingsConfig:ForEach(cb)
    for _,row in ipairs(config) do cb({get=function() return name(row[1]) end},{get=function() return name(row[2]) end}) end
end
local defaults={}
function defaults:GetGameUserSettings() return settings end
local objects={['/Script/Valhalla.ValPlayerController:ServerSetProjectileInheritanceSetting']=rpc,
    ['/Script/Valhalla.EProjectileVelocityInheritanceCategory']=enum,
    ['/Script/Engine.Default__GameUserSettings']=defaults}
function StaticFindObject(path) return objects[path] end
local function pawn() local p={} function p:GetAddress() return p end return p end
local pc={Pawn=pawn(),remote=true,PlayerState={r_TeamId=1}}
function pc:IsLocalPlayerController() return true end
function pc:HasAuthority() return false end
function pc:ServerSetProjectileInheritanceSetting(c,f,l) calls[#calls+1]={c,f,l} end
'''


class InheritanceSettingSyncTest(unittest.TestCase):
    def run_lua(self, case):
        source = SOURCE.read_text(encoding='utf-8')
        start = source.index('-- BEGIN_INHERITANCE_SETTING_SYNC')
        end = source.index('-- END_INHERITANCE_SETTING_SYNC')
        lua = LuaRuntime()
        self.assertTrue(lua.execute(FIXTURE + source[start:end] + case))

    def test_native_menu_edits_reach_match_rpc_for_every_category(self):
        menu = SOURCE.with_name('phoenix_retail_menu.lua').read_text(encoding='utf-8')
        profile = menu[menu.index('local function profile_context'):menu.index('local nextGraphicsCheck')]
        self.run_lua(r'''
local function FName(key) return key end
pc.MyHUD={GetAddress=function() return 7 end}
local factory={}
function factory:GetOuter() return pc.MyHUD end
function factory:GetClass()
    return {GetFullName=function() return 'Class /Script/RallyHereStart.RHSettingsDataFactory' end}
end
function factory:ApplySettingAsFloat(key,value) self.value=value end
function factory:SaveSettingAsFloat(key)
    for _,row in ipairs(config) do
        if row[1]==key then row[2]=tostring(self.value); return end
    end
    table.insert(config,{key,tostring(self.value)})
end
local function FindAllOf() return {factory} end
function settings:SaveSettings() end
config={}
for _,weapon in ipairs({'Spinfusor','BoltLauncher','Chaingun','Thumper','PlasmaGun','Honorfusor'}) do
    table.insert(config,{weapon..'ForwardInheritance','0.0'})
end
''' + profile + r'''
local before=apply_profile(pc,'read','inheritance')
local target='010060020050030040040030050020060010'
assert(apply_profile(pc,before..target,'inheritance')==target)
inheritanceSetting(pc)
inheritanceSetting(pc)
assert(#calls==6)
for i,call in ipairs(calls) do
    assert(call[1]==i and call[2]==i/10 and call[3]==(7-i)/10)
end
return true
''')

    def receipts(self, case):
        source = SOURCE.read_text(encoding='utf-8')
        self.assertIn('inheritanceReceipt=function(pc,text) receiveInheritance(pc,text) end', source)
        warning = (SOURCE.parent.parent / 'runtime-fixes/mission_boundary_warning.lua').read_text(encoding='utf-8')
        records = source[source.index('local function player_key('):source.index('-- BEGIN_INHERITANCE_SETTING_SYNC')]
        sync = source[source.index('-- BEGIN_INHERITANCE_SETTING_SYNC'):source.index('-- END_INHERITANCE_SETTING_SYNC')]
        LuaRuntime().execute(FIXTURE + r'''
local records,recordCount,receiveInheritance={},0,nil
local world=pawn()
local ps=pc.PlayerState
local function bind(o,id)
 function o:GetAddress() return id end
 function o:GetFullName() return 'object'..id end
 function o:GetWorld() return world end
end
bind(pc,1);bind(ps,2);bind(world,3)
local wrong={};bind(wrong,4)
local path='/Script/Engine.PlayerController:ClientMessage'
objects[path]={GetFullName=function()return 'Function '..path end,ForEachProperty=function(_,cb)
 for _,p in ipairs({{'StrProperty','S',0},{'NameProperty','Type',16},{'FloatProperty','MsgLifeTime',24}}) do
  cb({GetFullName=function()return p[1]..' '..path..':'..p[2] end,GetOffset_Internal=function()return p[3] end})
 end
end}
local hook
function RegisterHook(p,_,post)assert(not hook and p==path);hook=post;return 1,2 end
local function arg(x)return {get=function()return x end}end
local function deliver(text,owner,kind)
 hook(arg(owner or pc),arg(text),arg(name(kind or 'T3InheritanceV1')))
end
''' + records + sync + '\nlocal refresh=(function()\n' + warning + r'''
end)()({valid=valid,scope=function()end,report=report,boundary_warnings=false,
         inheritanceReceipt=function(pc,text) receiveInheritance(pc,text) end})
refresh(pc,ps)
local r=player_record(pc,ps,world)
local function tick() inheritanceSetting(pc,r) end
config={{'SpinfusorForwardInheritance','0.0'},{'ThumperForwardInheritance','0.3'},
        {'ThumperLateralInheritance','0.1'}}
tick();tick()
assert(#calls==2 and #reports==0)
''' + case)

    def test_native_resend_repairs_only_the_changed_saved_category(self):
        self.receipts(r'''
deliver('1|1|0|0');deliver('2|4|300000|100000')
tick();assert(#calls==2,'ordinary receipts must not echo')
for i=1,6 do deliver((i+2)..'|'..i..'|1000000|0') end
-- Native settings apply restores the Thumper before the next existing player tick.
deliver('9|4|300000|100000')
deliver('8|4|1000000|0')
assert(#calls==2,'never send inside the receipt hook')
tick();tick()
assert(#calls==3 and calls[3][1]==1 and calls[3][2]==0)
deliver('3|1|1000000|0');deliver('10|1|0|0')
for i=1,20 do tick() end
assert(#calls==3 and #reports==0,'no repeated send')
deliver('11|4|300000|0');tick()
assert(#calls==4 and calls[4][1]==4 and calls[4][3]==0.1)
''')

    def test_receipts_require_the_current_player_and_checked_category(self):
        self.receipts(r'''
for _,s in ipairs({'','0|1|1000000|0','1|1|-1|0','1|1|100000001|0','1|1|0|nan',
                   '1|1|1|1|x','1|1|x|0','1|7|1000000|0'}) do deliver(s) end
local reset='2|1|1000000|0'
deliver(reset,wrong);deliver(reset,pc,'T3InheritanceV2')
pc.PlayerState=wrong;deliver(reset);pc.PlayerState=ps
refresh(pc,ps,true);deliver(reset);refresh(pc,ps)
tick()
assert(#calls==2 and #reports==0)
deliver(reset);tick();assert(#calls==3)
''')

    def test_receipt_survives_interrupted_settings_and_uses_the_latest_choice(self):
        self.receipts(r'''
deliver('1|1|1000000|0')
settings.dead=true;tick();tick();assert(#calls==2)
settings.dead=false;tick();assert(#calls==3 and calls[3][2]==0)
deliver('2|1|1000000|0')
config[1][2]='0.4';tick();tick()
assert(#calls==4 and calls[4][2]==0.4)
deliver('3|1|1000000|0')
pc.PlayerState.r_TeamId=2;tick();tick()
assert(#calls==6 and calls[5][1]==1 and calls[6][1]==4 and #reports==0)
''')

    def test_saved_values_reach_the_host_once_per_pawn_and_on_change(self):
        # #740: the host flew discs at the category default (100% forward) while the client predicted 0%.
        self.run_lua(r'''
config={{'AntialiasingMethod','3'},{'SpinfusorForwardInheritance','0.0'},{'ChaingunForwardInheritance','0.5'},
        {'ChaingunLateralInheritance','0.25'}}
inheritanceSetting(pc)
assert(#calls==2,'one call per saved category, got '..#calls)
assert(calls[1][1]==1 and calls[1][2]==0 and calls[1][3]==0,'Spinfusor 0/0, missing lateral sent as 0')
assert(calls[2][1]==3 and calls[2][2]==0.5 and calls[2][3]==0.25,'Chaingun forward and lateral')
assert(#reports==0,'sends are not logged outside the TEST-ONLY probe')
inheritanceSetting(pc);inheritanceSetting(pc)
assert(#calls==2,'unchanged values are not sent again')
-- the player changes Spinfusor in the game's Settings page during the match
config[2]={'SpinfusorForwardInheritance','0.6'}
inheritanceSetting(pc)
assert(#calls==3 and calls[3][1]==1 and calls[3][2]==0.6,'changed category sent')
-- respawn: a new pawn gets every saved category again
pc.Pawn=pawn()
inheritanceSetting(pc)
assert(#calls==5,'new pawn resends both categories')
return true
''')

    def test_team_sync_recovers_after_interrupted_read(self):
        self.run_lua(r'''
config={{'SpinfusorForwardInheritance','0.0'},{'ThumperForwardInheritance','0.5'}}
pc.PlayerState.r_TeamId=1
inheritanceSetting(pc)
local original=settings.SavedSettingsConfig.ForEach
function settings.SavedSettingsConfig:ForEach(cb)
 original(self,cb)
 error('private settings')
end
pc.PlayerState.r_TeamId=2
inheritanceSetting(pc);inheritanceSetting(pc)
assert(#calls==2)
settings.SavedSettingsConfig.ForEach=original
inheritanceSetting(pc);inheritanceSetting(pc)
assert(#calls==4 and calls[3][2]==0 and calls[4][2]==0.5)
assert(#reports==1 and reports[1]=='PROJECTILE_INHERITANCE_SETTING_DEFERRED|settings_read')
return true
''')

    def test_return_to_team_during_unreadable_settings_resends_once(self):
        for fault in ("settings.dead=true", "defaults.dead=true",
                      "settings.SavedSettingsConfig.ForEach=function() error('interrupt') end"):
            with self.subTest(fault=fault):
                self.run_lua("""
config={{'SpinfusorForwardInheritance','0.0'},{'ThumperForwardInheritance','0.5'}}
local read=settings.SavedSettingsConfig.ForEach
inheritanceSetting(pc)
""" + fault + """
inheritanceSetting(pc)
settings.dead=false;defaults.dead=false;settings.SavedSettingsConfig.ForEach=read
inheritanceSetting(pc)
assert(#calls==2,'same team read must not cause a resend')
""" + fault + """
pc.PlayerState.r_TeamId=2
inheritanceSetting(pc);inheritanceSetting(pc)
assert(#calls==2,'unreadable settings must not be sent')
pc.PlayerState.r_TeamId=1
settings.dead=false;defaults.dead=false;settings.SavedSettingsConfig.ForEach=read
inheritanceSetting(pc);inheritanceSetting(pc)
assert(#calls==4 and calls[3][1]==1 and calls[3][2]==0 and calls[4][1]==4 and calls[4][2]==0.5,
       'return to the original team still needs the saved set')
return true
""")

    def test_interrupted_team_or_pawn_read_cannot_disable_future_sends(self):
        for fault in ("pc.Pawn.GetAddress=function() error('handoff') end",
                      "pc.PlayerState=setmetatable({},{__index=function() error('handoff') end})"):
            with self.subTest(fault=fault):
                self.run_lua("""
config={{'SpinfusorForwardInheritance','0.0'},{'ThumperForwardInheritance','0.5'}}
inheritanceSetting(pc)
local address,ps=pc.Pawn.GetAddress,pc.PlayerState
ps.r_TeamId=2
""" + fault + """
inheritanceSetting(pc);inheritanceSetting(pc)
assert(#calls==2,'no sends with uncertain identity')
pc.Pawn.GetAddress,pc.PlayerState=address,ps
inheritanceSetting(pc);inheritanceSetting(pc)
assert(#calls==4 and calls[3][1]==1 and calls[4][1]==4,'team change lost')
assert(#reports==1 and reports[1]=='PROJECTILE_INHERITANCE_SETTING_DEFERRED|identity_read')
return true
""")

    def test_reused_pawn_address_after_a_possession_gap_resends_once(self):
        self.run_lua(r'''
config={{'SpinfusorForwardInheritance','0.0'}}
local old=pc.Pawn
inheritanceSetting(pc)
pc.Pawn=nil
inheritanceSetting(pc)
assert(#calls==1)
pc.Pawn=pawn()
function pc.Pawn:GetAddress() return old end
inheritanceSetting(pc);inheritanceSetting(pc)
assert(#calls==2,'recycled address must not suppress a new spawn')
return true
''')

    def test_failed_send_is_not_retried(self):
        self.run_lua(r'''
config={{'SpinfusorForwardInheritance','0.0'}}
local attempts=0
function pc:ServerSetProjectileInheritanceSetting()
 attempts=attempts+1
 error('failed send')
end
inheritanceSetting(pc);inheritanceSetting(pc)
assert(attempts==1 and #reports==1)
return true
''')

    def test_a_team_change_resends_the_saved_set(self):
        # #740: the host received the game's own default values around team assignment.
        self.run_lua(r'''
config={{'SpinfusorForwardInheritance','0.0'},{'ThumperForwardInheritance','0.0'}}
pc.PlayerState.r_TeamId=255
inheritanceSetting(pc)
assert(#calls==2)
inheritanceSetting(pc)
assert(#calls==2,'same team, nothing new')
pc.PlayerState.r_TeamId=2
inheritanceSetting(pc)
assert(#calls==4,'team change resends both')
assert(calls[3][1]==1 and calls[4][1]==4)
assert(#reports==0)
return true
''')

    def test_a_missing_player_state_still_sends(self):
        self.run_lua(r'''
config={{'SpinfusorForwardInheritance','0.0'}}
pc.PlayerState=nil
inheritanceSetting(pc)
assert(#calls==1 and #reports==0)
return true
''')

    def test_categories_the_player_never_saved_keep_the_game_default(self):
        self.run_lua(r'''
config={{'FieldOfView','120.0'}}
inheritanceSetting(pc)
assert(#calls==0 and #reports==0)
return true
''')

    def test_out_of_range_or_unreadable_values_are_not_sent(self):
        self.run_lua(r'''
config={{'SpinfusorForwardInheritance','-1'},{'ThumperForwardInheritance','abc'},{'PlasmaGunForwardInheritance','101'},
        {'BoltLauncherForwardInheritance','1.0'},{'BoltLauncherLateralInheritance','x'}}
inheritanceSetting(pc)
assert(#calls==0,'nothing valid to send')
return true
''')

    def test_a_changed_native_parameter_layout_stops_it_and_says_so_once(self):
        self.run_lua(r'''
layout[2]={'IntProperty','ForwardInheritance'}
config={{'SpinfusorForwardInheritance','0.0'}}
inheritanceSetting(pc);inheritanceSetting(pc)
assert(#calls==0)
assert(#reports==1 and reports[1]:find('PROJECTILE_INHERITANCE_SETTING_UNAVAILABLE|',1,true)
       and reports[1]:find('inheritance_setting_parameter_changed',1,true),reports[1])
return true
''')

    def test_missing_category_enum_stops_it(self):
        self.run_lua(r'''
objects['/Script/Valhalla.EProjectileVelocityInheritanceCategory']=nil
config={{'SpinfusorForwardInheritance','0.0'}}
inheritanceSetting(pc)
assert(#calls==0 and reports[1]:find('inheritance_category_enum_missing',1,true))
return true
''')

    def test_server_and_remote_controllers_are_left_alone(self):
        self.run_lua(r'''
config={{'SpinfusorForwardInheritance','0.0'}}
function pc:HasAuthority() return true end
inheritanceSetting(pc)
function pc:HasAuthority() return false end
function pc:IsLocalPlayerController() return false end
inheritanceSetting(pc)
pc.Pawn=nil
function pc:IsLocalPlayerController() return true end
inheritanceSetting(pc)
assert(#calls==0)
return true
''')

    def test_same_team_state_replacement_recovers_the_player_tick_and_settings(self):
        # Exercise the actual player tick and loadout history. A tick exception stops the scheduler.
        source = SOURCE.read_text(encoding='utf-8')
        records = source[source.index('local function player_key('):
                         source.index('\nend\n', source.index('local function player_record(')) + 5]
        sync = source[source.index('-- BEGIN_INHERITANCE_SETTING_SYNC'):source.index('-- END_INHERITANCE_SETTING_SYNC')]
        tick = source[source.index('local function client_tick('):source.index('\nlocal schedule\n')]
        tick = re.sub(r'@@[A-Z0-9_]+@@', '"fixture"', tick)
        LuaRuntime().execute(FIXTURE + r'''
local function noop() end
local function same_object(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
local records,recordCount={},0
local world=pawn()
local gs={GetWorld=function() return world end, HasAuthority=function() return false end,
          GetFullName=function() return 'match' end, GetServerWorldTimeSeconds=function() return 8 end}
local function state() return gs end
local function FindAllOf() return {pc} end
local joined,externalTravel,SPECTATOR_ROLE=true,true,'player'
local assetPacks={vehicles=function() return false end,reset=noop}
local scoreBars,nativeSpectatorPresentation={},false
local observe_lift_zones,observe_launchers,observe_movement_limits,apply_saved_sound_settings=noop,noop,noop,noop
local lightning_client={observe=noop}
local configure_geometry,configure_community_lighting,configure_stock_clouds=noop,noop,noop
local keep_view_settings=noop
local configure_weather,configure_base_lighting,configure_water=noop,noop,noop
local configure_draft_interior_lighting,configure_force_field_colors=noop,noop
local configurePerimeter,thirdPersonSki,configure_enemy_ping=noop,noop,noop
local update_match_music,configure_shield_wall_preview,refresh_match_server_label=noop,noop,noop
local reconcile_score_bar,ensure_flag_release_handoff,bind_post_match_escape,configure_shock_lance=noop,noop,noop,noop
local ensure_projectile_launch_visual=noop
local observe_markers,refresh_radar_border,releaseRadarRuntime=noop,noop,{tick=noop}
local loadouts=0
local function starterWeaponLoadout() loadouts=loadouts+1;return true end
pc.PlayerLoadoutComponent={IsComponentReady=function()return true end,r_PlayerLoadouts={GetArrayNum=function()return 1 end}}
function pc:GetFullName() return 'PC1' end
function pc:GetAddress() return 1 end
pc.GetWorld=gs.GetWorld
pc.Pawn.bInitialized=true
pc.Pawn.GetWorld=gs.GetWorld
pc.Pawn.Controller=pc
local function player(id)
    return {r_TeamId=1,PawnPrivate=pc.Pawn,GetWorld=gs.GetWorld,
            GetFullName=function()return 'PS'..id end,GetAddress=function()return id end}
end
config={{'SpinfusorForwardInheritance','0.0'},{'ThumperForwardInheritance','0.5'}}
''' + records + sync + tick + r'''
pc.PlayerState=player(2);pc.Pawn.PlayerState=pc.PlayerState
client_tick({});client_tick({})
assert(#calls==2 and loadouts==1)
pc.PlayerState=nil;client_tick({})
pc.PlayerState=player(3)
client_tick({}) -- the pawn still references the previous state
assert(#calls==2)
pc.Pawn.PlayerState=pc.PlayerState
pc.PlayerState.GetWorld=function() return pawn() end
client_tick({})
pc.PlayerState.GetWorld=pc.GetWorld
pc.PlayerState.PawnPrivate=pawn();client_tick({})
pc.PlayerState.PawnPrivate=pc.Pawn
pc.Pawn.Controller=pawn();client_tick({})
assert(#calls==2 and loadouts==1)
pc.Pawn.Controller=pc
client_tick({});client_tick({})
assert(#calls==4 and calls[3][1]==1 and calls[3][2]==0 and calls[4][1]==4 and calls[4][2]==0.5)
assert(loadouts==1 and recordCount==1,'replacement must not repeat loadout selection or consume history')
pc.PlayerState.r_TeamId=2;client_tick({});client_tick({})
assert(#calls==6 and loadouts==1,'team changes must still work after replacement')
-- A pre-spawn replacement can request a loadout once the controller owns the state.
pc.Pawn=nil
pc.PlayerState=player(4)
pc.PlayerState.GetOwner=function() return pawn() end
assert(not player_record(pc,pc.PlayerState,world))
pc.PlayerState.GetOwner=function() return pc end
assert(player_record(pc,pc.PlayerState,world).selectionAttempted)
client_tick({})
assert(#calls==6 and loadouts==1 and recordCount==1)
''')

    def test_client_tick_sends_the_settings(self):
        source = SOURCE.read_text(encoding='utf-8')
        tick = source[source.index('local function client_tick(sys)'):]
        self.assertIn('inheritanceSetting(pc,r)', tick[:tick.index('\nend\n')])


if __name__ == '__main__':
    unittest.main()
