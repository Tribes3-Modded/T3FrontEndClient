"""Exercise the restored native minimap flag reconciliation."""

from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


SOURCE = Path(__file__).with_name('lua') / 'client.lua'
FIXTURE = r'''
local ui='/Game/UI/Components/Game/'
local function object(class, world)
    local o={world=world}
    function o:GetAddress() return self end
    function o:GetWorld() return self.world end
    function o:GetClass()
        return {GetFullName=function()
            return 'WidgetBlueprintGeneratedClass '..ui..class..'.'..class..'_C'
        end}
    end
    return o
end
local function panel()
    local p={children={}}
    function p:GetChildrenCount() return #self.children end
    function p:GetChildAt(i) return self.children[i+1] end
    function p:RemoveChildAt(i) table.remove(self.children,i+1) end
    function p:add(child)
        child.parent=self
        self.children[#self.children+1]=child
    end
    return p
end
local function label()
    return {
        value='',
        GetText=function(self) return {ToString=function()return self.value end} end,
        SetText=function(self,new) self.value=new end,
    }
end
local world,elsewhere=object(),object()
local pc,other=object('controller',world),object('other player',world)
local flags,widgets={},{}
local f={pc=pc,world=world}
local function FindAllOf(class)
    if class=='TopPickup_Flag' then return flags end
    if class=='UI_Game_Map_C' then return widgets end
    if class=='UI_Game_Overlays_C' then return {} end
    error(class)
end
local function valid(o) return o~=nil and not o.invalid end
local function same_object(a,b)
    return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()
end
function f.flag(team,foreign)
    local flag=object('flag',foreign and elsewhere or world)
    flag.r_TeamId=team
    flag.info={bReturned=true}
    flag.position=team*100
    flag.RootComponent={GetAttachParent=function()return flag.attachment end}
    function flag:GetHeldBy()return self.info end
    function flag:GetOwner()return self.holder end
    function flag:attach(pawn)
        self.holder=pawn
        self.attachment={GetOwner=function()return pawn end}
    end
    function flag:replicate_holder(pawn)
        self.info={Holder=pawn,bReturned=false}
    end
    function flag:take(pawn)
        self:attach(pawn)
        self:replicate_holder(pawn)
    end
    function flag:drop(position,lag)
        self.position=position
        self.holder,self.attachment=nil,nil
        if not lag then self.info={bReturned=false} end
    end
    function flag:reset()
        self.position=team*100
        self.holder,self.attachment=nil,nil
        self.info={bReturned=true}
    end
    flags[#flags+1]=flag
    return flag
end
function f.pawn()
    local pawn=object('pawn',world)
    pawn.PlayerState=object('player state',world)
    pawn.bInitialized,pawn.alive=true,true
    function pawn:IsAlive() return self.alive end
    return pawn
end
local function icon(class,flag)
    local w=object(class,world)
    w.CachedActor=flag
    w.CachedHolderInfo={bReturned=false}
    w.Text=label()
    w.visible=false
    function w:IsVisible()return self.visible end
    function w:SetVisibility(value) self.visible=value~=1 and value~=2 end
    function w:OnFlagHeldChanged(actor,info,_)
        assert(actor==self.CachedActor)
        self.CachedHolderInfo=info
        self.ShouldUpdateLocation=info.bReturned or info.Holder==nil
        self.visible=self.ShouldUpdateLocation
        if info.bReturned or info.Holder then
            self.Text.value=''
        else
            self.Text.value='DROPPED'
        end
    end
    return w
end
function f.map(foreign,nonOwner,hidden)
    local map=object('UI_Game_Map',foreign and elsewhere or world)
    function map:GetFullName() return 'UI_Game_Map '..tostring(self) end
    map.Flags=panel()
    map.Players=panel()
    map.MapScale=0.01
    map.binds=0
    map.updates=0
    function map:GetOwningPlayer()return nonOwner and other or pc end
    function map:GetVisibility()return hidden and 1 or 0 end
    function map:BindFlags()
        self.binds=self.binds+1
        self.Flags.children={}
        for _,flag in ipairs(flags) do
            if valid(flag) and flag.world==world then
                local marker=object('UI_Game_Minimap_Flag',world)
                marker.CachedActor=flag
                marker.WBP_Game_MinimapFlagIcon=icon('WBP_Game_MinimapFlagIcon',flag)
                self.Flags:add(marker)
            end
        end
    end
    function map:UpdateFlags()
        self.updates=self.updates+1
        for _,marker in ipairs(self.Flags.children) do
            local w=marker.WBP_Game_MinimapFlagIcon
            if w and w.ShouldUpdateLocation then
                marker.location=marker.CachedActor.position*self.MapScale
            end
        end
    end
    widgets[#widgets+1]=map
    return map
end
function f.add_player(map,pawn,visible)
    local marker=object('UI_Game_Minimap_Player',world)
    marker.CachedPlayerState=pawn.PlayerState
    marker.visible=visible
    marker.FlagHolder={opacity=0,GetRenderOpacity=function(self)return self.opacity end}
    function marker:OnFlagStatusChanged(held) self.FlagHolder.opacity=held and 1 or 0 end
    map.Players:add(marker)
    return marker
end
function f.unrelated() return object('OtherWidget',world) end
'''


class MinimapFlagsTest(unittest.TestCase):
    def run_lua(self, checks, own_arrow=True):
        source = SOURCE.read_text(encoding='utf-8')
        switch = 'local CARRIED_FLAG_ON_OWN_ARROW=true'
        self.assertEqual(source.count(switch), 1)
        if not own_arrow:
            source = source.replace(switch, 'local CARRIED_FLAG_ON_OWN_ARROW=false')
        start = source.index('local function flag_hud_holder')
        end = source.index('local function flag_marker_policy', start)
        self.assertIn('ctfFlagHud.minimap(pc,world,markers,now,flags~=nil)', source[end:])
        wrapper = '''
local function minimapFlagHud(pc,world,now)
    local flags,markers=ctfFlagHud.prepare(pc,world)
    ctfFlagHud.minimap(pc,world,markers,now,flags~=nil)
end
'''
        helpers = source[source.index('local function object_name(o)'):source.index('local function reconcile_score_bar(')]
        self.assertTrue(LuaRuntime().execute(FIXTURE + helpers + source[start:end] + wrapper + checks))

    def test_minimap_keeps_the_carried_flag_with_the_retail_badge_and_restores_the_dropped_icon(self):
        self.run_lua(r'''
local own,enemy=f.flag(1),f.flag(2)
local map=f.map()
local foreign,otherPlayer,hidden=f.map(true),f.map(false,true),f.map(false,false,true)
local runner=f.pawn()
local player=f.add_player(map,runner,false)
local hiddenMarker=f.add_player(hidden,runner,true)
local function update(now)
    minimapFlagHud(f.pc,f.world,now)
end
update(1)
local home,away=map.Flags:GetChildAt(0),map.Flags:GetChildAt(1)
assert(home.location==1 and away.location==2)
assert(home.WBP_Game_MinimapFlagIcon.visible and away.WBP_Game_MinimapFlagIcon.visible)
enemy:replicate_holder(runner) -- Holder info can arrive before the attached flag position.
update(2)
local icon=away.WBP_Game_MinimapFlagIcon
-- #524: the carried flag stays on the minimap, and the retail carrier badge stays too.
assert(icon.visible and icon.ShouldUpdateLocation)
assert(icon.CachedHolderInfo.Holder==runner and icon.Text.value=='')
assert(player.FlagHolder.opacity==1 and player.visible==false)
assert(hiddenMarker.FlagHolder.opacity==0)
assert(away.location==2 and home.location==1)
map.Players:RemoveChildAt(0)
player=f.add_player(map,runner,true) -- A fresh widget never received the pickup event.
enemy:attach(runner)
enemy.position=550 -- The attached flag actor moves with its carrier.
update(2.5)
assert(icon.visible and away.location==5.5 and map.binds==1 and player.FlagHolder.opacity==1)
icon:OnFlagHeldChanged(enemy,enemy.info,enemy.info) -- A native update hides the held flag again.
assert(not icon.visible)
enemy.position=600
update(2.7)
assert(icon.visible and away.location==6)
enemy:drop(750,true)
update(3)
assert(away.WBP_Game_MinimapFlagIcon.visible and away.location==7.5)
assert(away.WBP_Game_MinimapFlagIcon.Text.value=='DROPPED' and player.FlagHolder.opacity==0)
enemy.position=850
update(3.5)
assert(away.location==8.5)
enemy:reset()
update(4)
assert(away.WBP_Game_MinimapFlagIcon.Text.value=='' and away.location==2)
table.remove(map.Flags.children,2)
update(5)
assert(map.binds==2 and map.Flags:GetChildrenCount()==2)
local unknown=f.unrelated()
table.remove(map.Flags.children,2)
map.Flags:add(unknown)
update(10)
assert(map.binds==2 and map.Flags:GetChildAt(1)==unknown)
for _,skip in ipairs({foreign,otherPlayer,hidden}) do assert(skip.binds==0 and skip.updates==0) end
return true
''')

    OWN_CARRY = r'''
local own,enemy=f.flag(1),f.flag(2)
local map=f.map()
local me=f.pawn()
f.pc.Pawn=me
local function update(now) minimapFlagHud(f.pc,f.world,now) end
update(1)
local away=map.Flags:GetChildAt(1)
local icon=away.WBP_Game_MinimapFlagIcon
assert(icon.visible and away.location==2)
enemy:take(me)
enemy.position=300
update(2)
assert(icon.CachedHolderInfo.Holder==me and icon.Text.value=='')
assert(icon.visible==OWN_ARROW and icon.ShouldUpdateLocation==OWN_ARROW)
assert(away.location==(OWN_ARROW and 3 or 2))
enemy.position=420
update(3)
assert(icon.visible==OWN_ARROW and away.location==(OWN_ARROW and 4.2 or 2))
enemy:drop(500)
update(4)
assert(icon.visible and away.location==5 and icon.Text.value=='DROPPED')
enemy:reset()
update(5)
assert(icon.visible and away.location==2 and icon.Text.value=='')
return true
'''

    def test_both_flags_show_in_every_state_at_once(self):
        # #34 lost home and dropped flags while carried ones showed (d10ab58); 13ae302 fixed
        # that but lost the carried flag (#524). Every state must hold together.
        self.run_lua(r'''
local own,enemy=f.flag(1),f.flag(2)
local map=f.map()
local me,them=f.pawn(),f.pawn()
f.pc.Pawn=me
local function update(now) minimapFlagHud(f.pc,f.world,now) end
local function at(m,v) return math.abs(m.location-v)<1e-8 end
update(1)
local ownMarker,enemyMarker=map.Flags:GetChildAt(0),map.Flags:GetChildAt(1)
local ownIcon,enemyIcon=ownMarker.WBP_Game_MinimapFlagIcon,enemyMarker.WBP_Game_MinimapFlagIcon
assert(ownIcon.visible and ownMarker.location==1,'home: own flag')
assert(enemyIcon.visible and enemyMarker.location==2,'home: enemy flag')
enemy:take(me);enemy.position=330 -- you carry the enemy flag
own:take(them);own.position=480    -- they carry yours
update(2)
assert(enemyIcon.visible and at(enemyMarker,3.3),'carried by you: on your arrow')
assert(ownIcon.visible and at(ownMarker,4.8),'carried by another player: follows them')
enemy:drop(610)                    -- you drop it; yours is still carried
update(3)
assert(enemyIcon.visible and at(enemyMarker,6.1) and enemyIcon.Text.value=='DROPPED','dropped')
assert(ownIcon.visible and at(ownMarker,4.8),'carried beside a dropped flag')
own:reset();enemy:reset()          -- both returned home
update(4)
assert(ownIcon.visible and ownMarker.location==1 and enemyIcon.visible and enemyMarker.location==2,'returned')
return true
''')

    def test_own_carried_flag_follows_your_arrow_with_the_switch_on(self):
        self.run_lua('local OWN_ARROW=true\n' + self.OWN_CARRY)

    def test_own_carried_flag_is_hidden_as_in_retail_with_the_switch_off(self):
        self.run_lua('local OWN_ARROW=false\n' + self.OWN_CARRY, own_arrow=False)

    def test_death_and_detachment_override_a_stale_owner_on_the_minimap(self):
        self.run_lua(r'''
local own,enemy=f.flag(1),f.flag(2)
local map=f.map()
local first,second=f.pawn(),f.pawn()
local function update(now)
    minimapFlagHud(f.pc,f.world,now)
end
enemy:take(first)
update(1)
local marker=map.Flags:GetChildAt(1)
local icon=marker.WBP_Game_MinimapFlagIcon
assert(icon.visible and icon.CachedHolderInfo.Holder==first)
first.alive=false
enemy.position=750
update(2)
assert(icon.visible and marker.location==7.5 and icon.Text.value=='DROPPED')
enemy.position=850
update(3)
assert(marker.location==8.5 and map.Flags:GetChildrenCount()==2)
enemy:take(second)
update(4)
assert(icon.visible and icon.CachedHolderInfo.Holder==second)
enemy.attachment=nil -- Attachment can clear while the live owner's pointer is still set.
enemy.position=920
update(5)
assert(icon.visible and math.abs(marker.location-9.2)<1e-8 and icon.Text.value=='DROPPED')
enemy:reset()
update(6)
assert(icon.visible and marker.location==2 and icon.Text.value=='')
return true
''')

    def test_minimap_keeps_only_the_previously_witnessed_flag_during_actor_replacement(self):
        self.run_lua(r'''
local friendly,enemy=f.flag(1),f.flag(2)
local map=f.map()
minimapFlagHud(f.pc,f.world,1)
assert(map.Flags:GetChildrenCount()==2)

local replacement=f.flag(2)
map:BindFlags() -- The native binder sees all three actors.
assert(map.Flags:GetChildrenCount()==3)
minimapFlagHud(f.pc,f.world,2)
assert(map.Flags:GetChildrenCount()==2 and map.Flags:GetChildAt(1).CachedActor==enemy)

map.Flags:RemoveChildAt(1)
minimapFlagHud(f.pc,f.world,5)
assert(map.Flags:GetChildrenCount()==2 and map.Flags:GetChildAt(1).CachedActor==enemy)

enemy.invalid=true
minimapFlagHud(f.pc,f.world,9)
assert(map.Flags:GetChildrenCount()==2 and map.Flags:GetChildAt(1).CachedActor==replacement)
return true
''')
