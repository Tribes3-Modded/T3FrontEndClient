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
local gs={}
function gs:GetServerWorldTimeSeconds() return 12.5 end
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

    def test_saved_values_reach_the_host_once_per_pawn_and_on_change(self):
        # #740: the host flew discs at the category default (100% forward) while the client predicted 0%.
        self.run_lua(r'''
config={{'AntialiasingMethod','3'},{'SpinfusorForwardInheritance','0.0'},{'ChaingunForwardInheritance','0.5'},
        {'ChaingunLateralInheritance','0.25'}}
inheritanceSetting(pc,gs)
assert(#calls==2,'one call per saved category, got '..#calls)
assert(calls[1][1]==1 and calls[1][2]==0 and calls[1][3]==0,'Spinfusor 0/0, missing lateral sent as 0')
assert(calls[2][1]==3 and calls[2][2]==0.5 and calls[2][3]==0.25,'Chaingun forward and lateral')
assert(reports[1]=='PROJECTILE_INHERITANCE_CATEGORIES|None=0|Spinfusor=1|BoltLauncher=2|Chaingun=3|Thumper=4|PlasmaGun=5|Honorfusor=6|Num=7',reports[1])
assert(reports[2]=='PROJECTILE_INHERITANCE_SETTING_SENT|category=Spinfusor|cat=1|forward=0.0|lateral=0|reason=pawn|team=1|st=12.500',reports[2])
inheritanceSetting(pc,gs);inheritanceSetting(pc,gs)
assert(#calls==2,'unchanged values are not sent again')
-- the player changes Spinfusor in the game's Settings page during the match
config[2]={'SpinfusorForwardInheritance','0.6'}
inheritanceSetting(pc,gs)
assert(#calls==3 and calls[3][1]==1 and calls[3][2]==0.6,'changed category sent')
assert(reports[4]:find('reason=change',1,true))
-- respawn: a new pawn gets every saved category again
pc.Pawn=pawn()
inheritanceSetting(pc,gs)
assert(#calls==5,'new pawn resends both categories')
return true
''')

    def test_a_team_change_resends_the_saved_set(self):
        # #740: the host received the game's own default values around team assignment.
        self.run_lua(r'''
config={{'SpinfusorForwardInheritance','0.0'},{'ThumperForwardInheritance','0.0'}}
pc.PlayerState.r_TeamId=255
inheritanceSetting(pc,gs)
assert(#calls==2)
inheritanceSetting(pc,gs)
assert(#calls==2,'same team, nothing new')
pc.PlayerState.r_TeamId=2
inheritanceSetting(pc,gs)
assert(#calls==4,'team change resends both')
assert(reports[#reports]:find('|reason=team|team=2|',1,true),reports[#reports])
local listed=0
for _,line in ipairs(reports) do if line:find('PROJECTILE_INHERITANCE_CATEGORIES|',1,true) then listed=listed+1 end end
assert(listed==1,'enum list once')
return true
''')

    def test_a_missing_clock_or_player_state_still_sends(self):
        self.run_lua(r'''
config={{'SpinfusorForwardInheritance','0.0'}}
pc.PlayerState=nil
inheritanceSetting(pc,{})
assert(#calls==1 and reports[2]:find('|team=nil|st=na',1,true),reports[2])
return true
''')

    def test_categories_the_player_never_saved_keep_the_game_default(self):
        self.run_lua(r'''
config={{'FieldOfView','120.0'}}
inheritanceSetting(pc,gs)
assert(#calls==0 and #reports==1 and reports[1]:find('PROJECTILE_INHERITANCE_CATEGORIES|',1,true))
return true
''')

    def test_out_of_range_or_unreadable_values_are_not_sent(self):
        self.run_lua(r'''
config={{'SpinfusorForwardInheritance','-1'},{'ThumperForwardInheritance','abc'},{'PlasmaGunForwardInheritance','101'},
        {'BoltLauncherForwardInheritance','1.0'},{'BoltLauncherLateralInheritance','x'}}
inheritanceSetting(pc,gs)
assert(#calls==0,'nothing valid to send')
return true
''')

    def test_a_changed_native_parameter_layout_stops_it_and_says_so_once(self):
        self.run_lua(r'''
layout[2]={'IntProperty','ForwardInheritance'}
config={{'SpinfusorForwardInheritance','0.0'}}
inheritanceSetting(pc,gs);inheritanceSetting(pc,gs)
assert(#calls==0)
assert(#reports==1 and reports[1]:find('PROJECTILE_INHERITANCE_SETTING_UNAVAILABLE|',1,true)
       and reports[1]:find('inheritance_setting_parameter_changed',1,true),reports[1])
return true
''')

    def test_missing_category_enum_stops_it(self):
        self.run_lua(r'''
objects['/Script/Valhalla.EProjectileVelocityInheritanceCategory']=nil
config={{'SpinfusorForwardInheritance','0.0'}}
inheritanceSetting(pc,gs)
assert(#calls==0 and reports[1]:find('inheritance_category_enum_missing',1,true))
return true
''')

    def test_server_and_remote_controllers_are_left_alone(self):
        self.run_lua(r'''
config={{'SpinfusorForwardInheritance','0.0'}}
function pc:HasAuthority() return true end
inheritanceSetting(pc,gs)
function pc:HasAuthority() return false end
function pc:IsLocalPlayerController() return false end
inheritanceSetting(pc,gs)
pc.Pawn=nil
function pc:IsLocalPlayerController() return true end
inheritanceSetting(pc,gs)
assert(#calls==0)
return true
''')

    def test_client_tick_sends_the_settings(self):
        source = SOURCE.read_text(encoding='utf-8')
        tick = source[source.index('local function client_tick(sys)'):]
        self.assertIn('inheritanceSetting(pc,gs)', tick[:tick.index('\nend\n')])


if __name__ == '__main__':
    unittest.main()
