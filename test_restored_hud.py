"""Exercise late flag replication in the native CTF score and minimap widgets."""

from pathlib import Path
import re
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
local f={pc=pc,world=world,now=0}
local function FindAllOf(class)
    if class=='TopPickup_Flag' then return flags end
    if class=='UI_Game_Map_C' then return widgets end
    if class=='UI_Game_Overlays_C' then return f.overlays or {} end
    error(class)
end
local function valid(o) return o~=nil and not o.invalid end
local function same_object(a,b)
    return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()
end
local function FText(text) return text end
local function reconcile_score_bar(_,update) update() end
local borderClass={GetFullName=function()return 'Class /Script/UMG.Border' end}
-- The pawns here are ValCharacters, which answer their own team (client.lua's pawn_team, vehicle-pawn-team).
local valCharacter={}
-- pawn_team (pawn-team-shared) tells a hull by its exact class, /Script/Engine.Character.
local hullClass=object('Character')
f.hullClass=hullClass
local reports={}
f.reports=reports
local function report(text) reports[#reports+1]=text end
local function StaticFindObject(path)
    if path=='/Script/Valhalla.ValCharacter' then return valCharacter end
    if path=='/Script/Engine.Character' then return hullClass end
    if f.overlayTypes and f.overlayTypes[path] then return f.overlayTypes[path] end
    if path=='/Script/Topaz.TopOverlayWidget_Character' then return nil end
    assert(path=='/Script/UMG.Border')
    return borderClass
end
local function StaticConstructObject(class,tree)
    assert(class==borderClass and tree.RootWidget)
    local border={}
    function border:SetBrush(brush)
        assert(brush.DrawAs==4 and brush.TintColor.SpecifiedColor.A==0)
        assert(brush.OutlineSettings.Width>0 and brush.OutlineSettings.Color.SpecifiedColor.R==1)
    end
    function border:SetPadding(padding) assert(padding.Left==0) end
    function border:SetVisibility(state) self.state=state end
    return border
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
    function pawn:IsA(class) return class==valCharacter end
    function pawn:setName(name)
        self.PlayerState={GetPlayerName=function()return name end}
    end
    return pawn
end
local function icon(class,flag)
    local w=object(class,world)
    w.CachedActor=flag
    w.CachedHolderInfo={bReturned=false}
    function w:GetParent() return self.parent end
    if class=='WBP_Game_ScoreBar_CTF_FlagIcon' then
        local root,overlay=panel(),panel()
        overlay.GetClass=function() return {GetFullName=function()return 'Class /Script/UMG.Overlay' end} end
        function overlay:AddChildToOverlay(child)
            self:add(child)
            return {SetHorizontalAlignment=function(_,v)assert(v==0)end,
                    SetVerticalAlignment=function(_,v)assert(v==0)end}
        end
        overlay:add({GetClass=function()return {GetFullName=function()return 'Class /Script/UMG.Image' end}end})
        root:add({GetClass=function()return {GetFullName=function()return 'Class /Script/UMG.CanvasPanel' end}end})
        root:add(overlay)
        w.WidgetTree={RootWidget=root}
    end
    w.Text=label()
    w.visible=false
    function w:IsVisible()return self.visible end
    function w:OnFlagHeldChanged(actor,info,_)
        assert(actor==self.CachedActor)
        self.CachedHolderInfo=info
        self.ShouldUpdateLocation=info.bReturned or info.Holder==nil
        self.visible=self.ShouldUpdateLocation
        if info.bReturned then
            self.Text.value=''
        elseif info.Holder then
            if info.Holder.PlayerState then self.Text.value=info.Holder.PlayerState:GetPlayerName() end
        else
            self.Text.value='DROPPED'
        end
    end
    function w:RemoveFromParent()
        for i,child in ipairs(self.parent.children) do
            if child==self then table.remove(self.parent.children,i);return end
        end
    end
    return w
end
function f.score(team)
    local score=object('WBP_Game_ScoreBar_CTF',world)
    score.FriendlyObjectives,score.EnemyObjectives=panel(),panel()
    score.binds=0
    function score:add(flag)
        local w=icon('WBP_Game_ScoreBar_CTF_FlagIcon',flag)
        local p=flag.r_TeamId==team and self.FriendlyObjectives or self.EnemyObjectives
        p:add(w)
        return w
    end
    function score:BindFlags()
        self.binds=self.binds+1
        for _,flag in ipairs(flags) do
            if valid(flag) and flag.world==world then self:add(flag) end
        end
    end
    return score
end
function f.map(foreign,nonOwner,hidden)
    local map=object('UI_Game_Map',foreign and elsewhere or world)
    function map:GetFullName() return 'UI_Game_Map '..tostring(self) end
    map.Flags=panel()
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
function f.unrelated() return object('OtherWidget',world) end
'''


class FlagHudTest(unittest.TestCase):
    def run_lua(self, checks, mutate=None, protected=False):
        source = SOURCE.read_text(encoding='utf-8')
        if mutate:
            source = mutate(source)
        start = source.index('local function flag_hud_holder')
        end = source.index('local function flag_marker_policy', start)
        block = source[start:end].replace('local ctfFlagHud=', 'local hud=', 1)
        # The block reads a pawn's team through the file's own pawn_team (vehicle-pawn-team), defined near the top.
        team = re.search(r'\nlocal pawn_team=\(function\(\)\n.*?\nend\)\(\)\(.*?\n', source, re.S).group()
        helpers = source[source.index('local function object_name(o)'):source.index('local function reconcile_score_bar(')]
        if protected:
            wrap = source.index('local function reconcile_score_bar(')
            helpers += 'local scoreBarErrors={}\n' + source[wrap:source.index('\nend\n', wrap) + 5]
        result = LuaRuntime().execute(FIXTURE + team + helpers + block + checks)
        self.assertTrue(result)
        return result

    def neutral_markers_while_riding(self, answer, mutate=None, setup=''):
        """The viewer drives a team-less hull; the native widget is stubbed to answer `answer` for every player.
        `setup` runs just before the ticks."""
        return self.run_lua(r"""
local localState=object('viewer',world)
pc.PlayerState=localState
local function possess(state,team)
    local pawn=f.pawn()
    state.PawnPrivate,state.r_TeamId=pawn,team
    pawn.PlayerState,pawn.team=state,team
    function pawn:GetTeamId() return self.team end
    return pawn
end
local foe,mate=object('foe',world),object('mate',world)
possess(foe,2);possess(mate,1)
local hull=object('hull',world)
function hull:IsA(_) return false end
function hull:GetClass() return f.hullClass end
hull.PlayerState=localState
localState.PawnPrivate,localState.r_TeamId=hull,1
pc.Pawn=hull
local config,cls={},{}
f.overlayTypes={['/Script/Topaz.TopOverlayWidget_Character']=cls,
  ['/Game/Topaz/Common/Overlays/Config/OverlayConfig_Character.OverlayConfig_Character']=config}
local function marker(state)
    local icon=object('character_overlay',world)
    function icon:IsA(class)return class==cls end
    function icon:GetOwningPlayerState() return state end
    icon.writes,icon.CachedTeamRelation=0,0
    function icon:SetOwningConfig(pawn,value) assert(value==config and pawn.PlayerState==state) self.writes=self.writes+1 self.CachedTeamRelation=ANSWER end
    return icon
end
local foeIcon,mateIcon=marker(foe),marker(mate)
local overlay=object('Overlays/UI_Game_Overlays',world)
function overlay:GetClass()return {GetFullName=function()
    return 'WidgetBlueprintGeneratedClass '..ui..'Overlays/UI_Game_Overlays.UI_Game_Overlays_C' end}end
function overlay:GetOwningPlayer()return pc end
overlay.Players=panel();overlay.Players:add(foeIcon);overlay.Players:add(mateIcon)
f.overlays={overlay}
local gs={PlayerArray={ForEach=function(_,visit)
    for i,s in ipairs({localState,foe,mate})do visit(i,{get=function()return s end})end end}}
SETUP
for _=1,4 do hud.prepare(pc,world);hud.players(pc,world,gs,1) end
return {foe=foeIcon.CachedTeamRelation,mate=mateIcon.CachedTeamRelation,foeWrites=foeIcon.writes,
  mateWrites=mateIcon.writes,reports=table.concat(f.reports,';')}
""".replace('ANSWER', str(answer)).replace('SETUP', setup), mutate)

    def test_a_riders_markers_are_never_neutral_for_players_with_a_team(self):
        # FIX(driver-neutral-markers) guard (#1138): the game's widget answers Neutral while the viewer is the
        # team-less hull. The roster knows both teams, so the foe shows Enemy and the teammate Friendly.
        result = self.neutral_markers_while_riding(0)
        self.assertEqual((result['foe'], result['mate']), (2, 1))
        # Each marker is bound once; the set relation then holds and nothing is rebound every tick.
        self.assertEqual((result['foeWrites'], result['mateWrites']), (1, 1))
        self.assertIn('HUD_TEAM_RELATION_SET|from=0|to=2', result['reports'].split(';'))

    def test_proof_without_the_fix_a_rider_sees_everyone_neutral(self):
        # The guard above fails without FIX(driver-neutral-markers): the old reconcile ignored Neutral.
        def old(source):
            start = source.index('        local answer=icon.CachedTeamRelation\n')
            end = source.index('        bindings[key]={viewer=viewer,team=row.team,pawn=row.pawn,state=row.state,wrong=stuck}')
            source = source[:start] + '        local stuck=wrong and icon.CachedTeamRelation==relation\n' + source[end:]
            return source.replace('local known=relation==0 or relation==1 or relation==2',
                                  'local known=relation==1 or relation==2', 1)
        result = self.neutral_markers_while_riding(0, old)
        self.assertEqual((result['foe'], result['mate']), (0, 0))

    def test_a_right_native_answer_is_left_alone(self):
        # FIX(driver-neutral-markers) guard: when the game already answers by team, nothing is written over it.
        result = self.neutral_markers_while_riding('(pawn.team==1 and 1 or 2)')
        self.assertEqual((result['foe'], result['mate']), (2, 1))
        self.assertEqual(result['reports'], '')

    def test_each_wrong_answer_is_logged_once_with_its_values(self):
        # team-answer-lines (#1138): DMW's matches logged no HUD_TEAM_RELATION_SET, so nothing said what
        # the game answered. Each wrong answer is now one line with the values, once per distinct line.
        lines = self.neutral_markers_while_riding(0)['reports'].split(';')
        self.assertIn('HUD_TEAM_WRONG|bot=0|team=2|viewer=1|kind=hull|had=0|rebound=0|expected=2', lines)
        self.assertIn('HUD_TEAM_WRONG|bot=0|team=1|viewer=1|kind=hull|had=0|rebound=0|expected=1', lines)
        self.assertEqual(len(lines), len(set(lines)))  # four ticks, each line once

    def test_a_bot_whose_body_answers_another_team_is_logged(self):
        # The roster drops a player whose body answers another team than its PlayerState; a bot dropped there gets
        # no marker correction, so the line says so with both teams.
        result = self.neutral_markers_while_riding(0, setup='foe.bIsABot=true;foe.PawnPrivate.team=255')
        lines = result['reports'].split(';')
        self.assertIn('HUD_TEAM_SKIP|reason=pawn_team|bot=1|team=2|pawn_team=255|kind=body|viewer=1', lines)
        self.assertFalse(any(l.startswith('HUD_TEAM_WRONG|bot=1') for l in lines))

    def test_a_player_no_marker_reaches_is_logged_with_why(self):
        # A roster player with no overhead overlay and no screen-space marker: the line names the overhead reason.
        result = self.neutral_markers_while_riding(0, setup='overlay.Players=panel()')
        lines = result['reports'].split(';')
        self.assertIn('HUD_TEAM_SKIP|reason=no_component|bot=0|team=2|viewer=1|kind=hull', lines)

    def test_a_viewer_gate_is_logged(self):
        # The correction runs only for a viewer whose pawn is its own; when that fails the line says which check.
        result = self.neutral_markers_while_riding(0, setup='localState.PawnPrivate=foe.PawnPrivate')
        self.assertIn('HUD_TEAM_GATE|reason=pawn_private|viewer=1|pawn_team=1|kind=hull', result['reports'].split(';'))

    # FIX(team-hidden-lines) guards (#1138): an enemy in the viewer's clear sight, whose marker holds Enemy, gets one line
    # with the marker's drawn state; a teammate or an enemy out of sight gets none.
    SIGHT = (
        "function pc:LineOfSightTo(actor,at,alt) return SEEN end;"
        "pc.PlayerCameraManager={GetCameraLocation=function() return {X=0,Y=0,Z=0} end};"
        "function foe.PawnPrivate:K2_GetActorLocation() return {X=1000,Y=0,Z=0} end;"
        "function foeIcon:GetVisibility() return 2 end;function foeIcon:GetRenderOpacity() return 1 end;"
        "function mateIcon:GetVisibility() return 0 end;function mateIcon:GetRenderOpacity() return 1 end"
    )
    RIGHT = '(pawn.team==1 and 1 or 2)'

    def test_guard_an_enemy_in_sight_logs_its_marker_state(self):
        lines = self.neutral_markers_while_riding(self.RIGHT, setup=self.SIGHT.replace('SEEN', 'true'))['reports'].split(';')
        hidden = [l for l in lines if l.startswith('HUD_TEAM_HIDDEN|')]
        self.assertEqual(hidden, ['HUD_TEAM_HIDDEN|bot=0|team=2|kind=hull|path=screen|component_visible=-'
                                  '|hidden_in_game=-|widget_visibility=2|opacity=1|distance=near'])

    def test_guard_an_enemy_out_of_sight_logs_nothing(self):
        lines = self.neutral_markers_while_riding(self.RIGHT, setup=self.SIGHT.replace('SEEN', 'false'))['reports'].split(';')
        self.assertFalse([l for l in lines if l.startswith('HUD_TEAM_HIDDEN|')])

    # Only a marker that isn't drawn is a line (#1138, #900): SelfHitTestInvisible (4) at full opacity is drawn.
    DRAWN = "function foeIcon:GetVisibility() return 4 end;function foeIcon:GetRenderOpacity() return OPACITY end"

    def hidden_lines(self, opacity, mutate=None):
        setup = self.SIGHT.replace('SEEN', 'true') + ';' + self.DRAWN.replace('OPACITY', opacity)
        lines = self.neutral_markers_while_riding(self.RIGHT, mutate, setup)['reports'].split(';')
        return [l for l in lines if l.startswith('HUD_TEAM_HIDDEN|')]

    def test_guard_a_drawn_marker_in_sight_logs_nothing_and_a_faint_one_does(self):
        self.assertEqual(self.hidden_lines('1'), [])
        self.assertEqual(self.hidden_lines('0'), ['HUD_TEAM_HIDDEN|bot=0|team=2|kind=hull|path=screen|component_visible=-'
                                                  '|hidden_in_game=-|widget_visibility=4|opacity=0|distance=near'])

    def test_undo_proof_a_drawn_marker_logs_without_the_drawn_test(self):
        def every_enemy(source):
            old = '        if not (visible==0 or hidden==1 or shown==1 or shown==2 or faint) then return end\n'
            self.assertEqual(source.count(old), 1)
            return source.replace(old, '', 1)
        self.assertEqual(len(self.hidden_lines('1', every_enemy)), 1)

    # FIX(team-lines-no-turrets) guard (#1138): a base turret's PlayerState is on a team, but no team line names it.
    def test_guard_base_turrets_are_left_out_of_the_team_lines(self):
        turret = ("foe.bIsABot=true;function foe.PawnPrivate:GetClass() return {GetFName=function() return "
                  "{ToString=function() return 'BP_Topaz_BaseTurret_C' end} end} end;overlay.Players=panel()")
        lines = self.neutral_markers_while_riding(0, setup=turret)['reports'].split(';')
        self.assertFalse([l for l in lines if l.startswith('HUD_TEAM_SKIP|') and '|team=2|' in l], lines)
        self.assertIn('HUD_TEAM_SKIP|reason=no_component|bot=0|team=1|viewer=1|kind=hull', lines)

    def test_undo_proof_the_hidden_and_turret_guards_fail_without_their_fixes(self):
        def no_hidden(source):
            return source.replace('        if expected==2 and not row.turret then hidden_line(icon,component,row,roster) end\n', '', 1)
        lines = self.neutral_markers_while_riding(self.RIGHT, no_hidden, self.SIGHT.replace('SEEN', 'true'))['reports']
        self.assertNotIn('HUD_TEAM_HIDDEN|', lines)
        def turrets_back(source):
            source = source.replace('                if not row.turret then skipped[key]=skip end\n', '                skipped[key]=skip\n', 1)
            return source.replace('                if is_base_turret(pawn) then return end\n', '', 1)
        turret = ("foe.bIsABot=true;function foe.PawnPrivate:GetClass() return {GetFName=function() return "
                  "{ToString=function() return 'BP_Topaz_BaseTurret_C' end} end} end;overlay.Players=panel()")
        lines = self.neutral_markers_while_riding(0, turrets_back, turret)['reports'].split(';')
        self.assertTrue([l for l in lines if l.startswith('HUD_TEAM_SKIP|') and '|team=2|' in l], lines)

    # FIX(team-hidden-after-cap) guards (#1074): with the match's team lines full, an enemy in sight is not traced.
    TRACE = ("pc.PlayerCameraManager={GetCameraLocation=function() return {X=0,Y=0,Z=0} end};"
             "function foe.PawnPrivate:K2_GetActorLocation() return {X=1000,Y=0,Z=0} end;"
             "function foeIcon:GetVisibility() return 2 end;function foeIcon:GetRenderOpacity() return 1 end;"
             "function pc:LineOfSightTo() f.reports[#f.reports+1]='TRACED';return true end")

    @staticmethod
    def full_lines(source):
        old = 'local TEAM_LINES_MAX=96'
        assert source.count(old) == 1
        return source.replace(old, 'local TEAM_LINES_MAX=0', 1)

    def traced(self, mutate):
        return self.neutral_markers_while_riding(self.RIGHT, mutate, self.TRACE)['reports'].split(';').count('TRACED')

    def test_guard_no_sight_trace_once_the_team_lines_are_full(self):
        self.assertEqual(self.traced(self.full_lines), 0)
        self.assertGreater(self.traced(None), 0, 'below the cap the enemy is still traced')

    def test_undo_proof_the_trace_runs_after_the_cap_without_the_fix(self):
        def undo(source):
            old = '        if teamLineCount>=TEAM_LINES_MAX then return end\n        local pc,now=roster.pc,os.clock()\n'
            self.assertEqual(source.count(old), 1)
            return self.full_lines(source.replace(old, '        local pc,now=roster.pc,os.clock()\n', 1))
        self.assertGreater(self.traced(undo), 0)

    def test_the_lines_are_capped(self):
        source = SOURCE.read_text(encoding='utf-8')
        self.assertIn('local TEAM_LINES_MAX=96', source)
        self.assertIn('if teamLines[text] or teamLineCount>=TEAM_LINES_MAX then return end', source)
        self.assertIn('teamLines,teamLineCount={},0', source.split('previousFlag,playerSnapshots,overlayWidgets', 1)[1][:200])

    def test_the_neutral_rule_covers_only_team_players(self):
        # FIX(driver-neutral-markers) guard: the correction lives in refresh_chevron, which only roster rows reach,
        # and the roster keeps team 1 and 2 players only; a truly neutral thing is never in it.
        source = SOURCE.read_text(encoding='utf-8')
        self.assertIn("            if team~=1 and team~=2 then return end\n", source)
        self.assertIn('local known=relation==0 or relation==1 or relation==2', source)
        self.assertIn('icon.CachedTeamRelation=expected', source)
        self.assertNotIn('(relation==1 or relation==2) and relation~=expected', source)

    def test_score_uses_native_icons_and_recovers_late_names_for_both_teams(self):
        self.run_lua(r'''
local own=f.flag(1)
local blue,red=f.score(1),f.score(2)
local generator=f.unrelated()
blue.FriendlyObjectives:add(generator)
blue:add(own)
assert(hud.prepare(f.pc,f.world)==nil and blue.binds==0)
local enemy=f.flag(2)
f.flag(2,true)
local hunter,runner=f.pawn(),f.pawn()
hunter:setName('Hunter')
own:take(hunter)
enemy:take(runner)
local function update(now)
    local flags=assert(hud.prepare(f.pc,f.world))
    hud.score(blue,flags,1,now)
    hud.score(red,flags,2,now)
end
update(1)
assert(blue.binds==1 and red.binds==1)
assert(blue.FriendlyObjectives:GetChildAt(0)==generator)
local blueHome,redHome=blue.FriendlyObjectives:GetChildAt(1),red.EnemyObjectives:GetChildAt(0)
local blueAway,redAway=blue.EnemyObjectives:GetChildAt(0),red.FriendlyObjectives:GetChildAt(0)
update(2)
assert(blueHome.Text.value=='Hunter' and redHome.Text.value=='Hunter')
assert(blueAway.Text.value=='' and redAway.Text.value=='')
runner:setName('Runner')
update(3)
assert(blueAway.Text.value=='Runner' and redAway.Text.value=='Runner')
enemy:drop(500,true)
update(4)
assert(blueAway.Text.value=='DROPPED' and redAway.Text.value=='DROPPED')
assert(enemy.info.Holder==runner)
blueAway.Text.value=''
update(4.5)
assert(blueAway.Text.value=='DROPPED')
enemy:take(hunter)
update(5)
assert(blueAway.Text.value=='Hunter' and redAway.Text.value=='Hunter')
enemy:reset()
own:reset()
update(6)
assert(blueAway.Text.value=='' and redAway.Text.value=='')
assert(blueHome.Text.value=='' and redHome.Text.value=='')
assert(blue.binds==1 and red.binds==1)
return true
''')

    def test_score_repairs_late_carrier_text_with_a_current_drop_cache(self):
        self.run_lua(r'''
local one,two=f.flag(1),f.flag(2)
local blue,red=f.score(1),f.score(2)
local a,b=f.pawn(),f.pawn()
a:setName('Runner')
b:setName('Hunter')
one:take(a)
two:take(b)
local function update(now)
    local flags=assert(hud.prepare(f.pc,f.world))
    hud.score(blue,flags,1,now)
    hud.score(red,flags,2,now)
end
update(1)
update(2)
local icons={blue.FriendlyObjectives:GetChildAt(0),red.EnemyObjectives:GetChildAt(0)}
for _,icon in ipairs(icons) do
    assert(icon.Text.value=='Runner')
    local native=icon.OnFlagHeldChanged
    icon.calls=0
    function icon:OnFlagHeldChanged(flag,info,old)
        self.calls=self.calls+1
        native(self,flag,info,old)
        if not info.bReturned and not info.Holder then self.Text.value='ABGELEGT' end
    end
    icon.CachedHolderInfo={bReturned=false}
end
one:drop(500,true)
update(3)
for _,icon in ipairs(icons) do
    assert(icon.Text.value=='ABGELEGT','stale carrier text on drop')
    icon.Text.value='Runner'
end
update(3.1)
update(3.9)
for _,icon in ipairs(icons) do assert(icon.calls==1) end
update(4)
update(5)
for _,icon in ipairs(icons) do
    assert(icon.Text.value=='ABGELEGT' and icon.calls==2)
end
assert(blue.EnemyObjectives:GetChildAt(0).Text.value=='Hunter')
assert(red.FriendlyObjectives:GetChildAt(0).Text.value=='Hunter')
blue.FriendlyObjectives:RemoveChildAt(0)
local replacement=blue:add(one)
replacement.Text.value='Runner'
update(5.1)
assert(replacement.Text.value=='DROPPED' and icons[2].calls==2)
icons[1]=replacement
one:reset()
update(6)
for _,icon in ipairs(icons) do assert(icon.Text.value=='') end
one:take(a)
update(7)
for _,icon in ipairs(icons) do assert(icon.Text.value=='Runner') end
return true
''')

    def test_player_markers_rebuild_after_team_and_pawn_changes(self):
        self.run_lua(r'''
local own,enemy=f.flag(1),f.flag(2)
local map=f.map()
local state=object('player',world)
local viewer=1
pc.PlayerState=object('viewer',world)
pc.Pawn=f.pawn()
pc.Pawn.PlayerState,pc.PlayerState.PawnPrivate=pc.PlayerState,pc.Pawn
function pc.Pawn:GetTeamId()return viewer end
local pawn
local function spawn(team)
    pawn=f.pawn()
    pawn.PlayerState=state
    pawn.team=team
    function pawn:GetTeamId()return self.team end
    state.r_TeamId,state.PawnPrivate=team,pawn
end
local players={state}
local gs={PlayerArray={ForEach=function(_,visit)
    for i,ps in ipairs(players) do visit(i,{get=function()return ps end}) end
end}}
local refreshes,reset=0,false
function map:ResetPlayers() reset=true end
function map:FlagAllTeamsNeedUpdate()
    assert(reset)
    reset=false
    refreshes=refreshes+1
end
local function tick(t)
    local _,markers=hud.prepare(f.pc,f.world)
    hud.minimap(f.pc,f.world,markers,t)
    hud.players(f.pc,f.world,gs,viewer)
end
spawn(2)
tick(1)
tick(2)
assert(refreshes==1)
state.r_TeamId=1
tick(3)
assert(refreshes==1)
pawn.team=1
tick(4)
local settled=refreshes
assert(settled>1)
tick(5)
assert(refreshes==settled)
spawn(1)
tick(6)
assert(refreshes==settled+1)
viewer=2
tick(7)
assert(refreshes==settled+2)
players={}
tick(8)
assert(refreshes==settled+3)
return true
''')

    def run_player_maps(self, checks):
        self.run_lua(r'''
local viewer,otherState=object('viewer',world),object('other',world)
local body,hull,remote=f.pawn(),object('hull',world),f.pawn()
pc.PlayerState=viewer
viewer.r_TeamId,otherState.r_TeamId=1,1
remote.PlayerState,otherState.PawnPrivate=otherState,remote
function body:GetTeamId() return 1 end
function hull:IsA(_) return false end
function hull:GetClass() return f.hullClass end
function remote:GetTeamId() return self.team end
remote.team=1
local players={viewer,otherState}
local gs={PlayerArray={ForEach=function(_,visit)
    for i,ps in ipairs(players) do visit(i,{get=function()return ps end}) end
end}}
local function possess(pawn)
    if pc.Pawn then pc.Pawn.PlayerState=nil end
    pc.Pawn,viewer.PawnPrivate=pawn,pawn
    if pawn then pawn.PlayerState=viewer end
end
local function watch(w)
    w.resets,w.calls=0,0
    function w:ResetPlayers() self.resets=self.resets+1 end
    function w:FlagAllTeamsNeedUpdate() self.calls=self.calls+1 end
    return w
end
local map,second=watch(f.map()),watch(f.map())
local function update()
    hud.prepare(pc,world)
    hud.players(pc,world,gs,1)
end
possess(body)
''' + checks + '\nreturn true', protected=True)

    def test_local_minimap_rebinds_after_a_ride_hidden_by_unsettled_teams(self):
        # The game renders the icon. Here the map stays fixed while bindings change.
        self.run_player_maps(r'''
local hidden=false
function second:GetVisibility() return hidden and 1 or 0 end
local centre={X=-15,Y=40}
map.TargetTranslation,map.DefaultMapTranslation=centre,centre
local function tick(expected,other)
    update()
    assert(map.calls==expected and second.calls==(other or expected),
        ('expected %d/%d refreshes, got %d/%d'):format(expected,other or expected,map.calls,second.calls))
    assert(map.resets==map.calls and second.resets==second.calls and not next(scoreBarErrors))
    assert(map.TargetTranslation==centre and map.DefaultMapTranslation==centre and centre.X==-15 and centre.Y==40)
end
tick(1)
-- A bad remote row alone, or a local pawn ahead of its PlayerState, cannot trigger a refresh.
remote.team=2;tick(1)
pc.Pawn=hull;hull.PlayerState=viewer;tick(1)
pc.Pawn=body;hull.PlayerState=nil;remote.team=1;tick(1)
-- The entire ride fits inside a mismatch. The settled roster is identical to the first.
remote.team=2;possess(hull);tick(1);tick(1)
possess(nil);tick(1)
possess(body);tick(1)
hidden=true;remote.team=1;tick(2,1);tick(2,1)
hidden=false;tick(2);tick(2)
-- Normal boarding and exit each rebind once. Delayed data can also settle mid-ride.
possess(hull);tick(3);tick(3)
possess(body);tick(4);tick(4)
remote.team=2;possess(hull);tick(4)
remote.team=1;tick(5);tick(5)
remote.team=2;possess(body);tick(5)
remote.team=1;tick(6);tick(6)
''')

    def test_delayed_minimap_refresh_skips_stale_widgets_between_scans(self):
        for change in ('function map:GetOwningPlayer() return other end', 'map.world=elsewhere',
                       'map.GetClass=f.unrelated().GetClass', 'map.invalid=true',
                       'function map:GetFullName() return "recycled" end', 'function map:GetAddress() return 99 end'):
            with self.subTest(change=change):
                self.run_player_maps(r'''
update()
remote.team=2;possess(hull);update()
assert(map.resets==1 and second.resets==1)
''' + change + r'''
remote.team=1;possess(body);update()  -- the next scan is one tick later
assert(map.resets==1 and map.calls==1,'stale map received the delayed refresh')
assert(second.calls==2 and not next(scoreBarErrors),'the other map must still refresh')
''')

        self.run_player_maps(r'''
local owner=pc
function map:GetOwningPlayer() return owner end
update()
owner=other;update()
assert(map.resets==1)
owner=pc;update()
assert(map.calls==2 and second.calls==1,'same roster hid an ownership change')
''')

    def test_minimap_transfer_during_visibility_read_interrupts_the_refresh(self):
        for read in (1, 2, 3):
            with self.subTest(read=read):
                self.run_player_maps(r'''
update()
remote.team=2;possess(hull);update()
local owner,reads,transfer=pc,0,''' + str(read) + r'''
function map:GetOwningPlayer() return owner end
function map:GetVisibility()
    reads=reads+1
    if reads==transfer then owner=other end
    return 0
end
remote.team=1;possess(body);update()
local resets=transfer==1 and 1 or 2
local calls=transfer==3 and 2 or 1
assert(map.resets==resets,'reset a transferred map')
assert(map.calls==calls,'updated teams on a transferred map')
assert(owner==other and second.calls==2 and not next(scoreBarErrors))
owner=pc;update();update()
assert(map.resets==resets+1 and map.calls==calls+1,'cached a transferred map as current')
assert(second.calls==2 and not next(scoreBarErrors))
''')

    def test_minimap_revalidates_after_each_native_call(self):
        for change in ('self.invalid=true', 'self.world=elsewhere', 'function self:GetOwningPlayer() return other end',
                       'function self:GetVisibility() return 2 end', 'function self:GetFullName() return "recycled" end'):
            with self.subTest(change=change):
                self.run_player_maps(r'''
update()
remote.team=2;possess(hull);update()
function map:ResetPlayers()
    self.resets=self.resets+1
    ''' + change + r'''
end
remote.team=1;possess(body);update()
assert(map.resets==2 and map.calls==1,'second call reached a stale map')
assert(second.calls==2 and not next(scoreBarErrors))
''')
        self.run_player_maps(r'''
local owner=pc
function map:GetOwningPlayer() return owner end
function map:FlagAllTeamsNeedUpdate() self.calls=self.calls+1;owner=other end
update()
owner=pc;update()
assert(map.calls==2 and second.calls==1,'cached a map lost during the second call')
''')

    def test_local_minimap_recognises_a_new_possession_at_the_same_address(self):
        for replaced in ('pawn', 'state'):
            with self.subTest(replaced=replaced):
                self.run_player_maps(r'''
local target=''' + repr(replaced) + r'''
local function identify(o,address,name)
    function o:GetAddress() return address end
    function o:GetFullName() return name end
end
identify(body,41,'Body 1')
identify(viewer,42,'State 1')
update()
-- Same native body with a fresh wrapper and one unavailable name does not mean a new ride.
body=setmetatable({}, {__index=body})
possess(body)
update()
function body:GetFullName() error('busy') end
update()
identify(body,41,'Body 1')
update()
assert(map.calls==1 and second.calls==1)
remote.team=2
if target=='pawn' then
    body.invalid=true
    identify(hull,41,'Hull 2')
    possess(hull)
else
    viewer.invalid=true
    viewer=object('new viewer',world)
    pc.PlayerState,players[1],viewer.r_TeamId=viewer,viewer,1
    identify(viewer,42,'State 2')
    possess(body)
end
update()
assert(map.calls==1 and second.calls==1)
remote.team=1;update();update()
assert(map.calls==2 and second.calls==2,'reused address hid a new possession')
assert(map.resets==2 and second.resets==2 and not next(scoreBarErrors))
''')

    def test_replacement_minimap_cannot_inherit_a_recycled_address(self):
        self.run_player_maps(r'''
function map:GetAddress() return 42 end
update()
map.invalid=true
local replacement=watch(f.map())
function replacement:GetAddress() return 42 end
for i=1,7 do update() end
assert(replacement.calls==1 and second.calls==1,'replacement missed its first refresh or refreshed twice')
''')

    def test_failed_minimap_refresh_retries_even_if_the_roster_rolls_back(self):
        self.run_player_maps(r'''
update()
local finish=map.FlagAllTeamsNeedUpdate
function map:FlagAllTeamsNeedUpdate() error('widget tree rebuilding') end
otherState.r_TeamId,remote.team=2,2
update()
assert(scoreBarErrors.minimap_players and map.resets==2 and second.calls==2)
map.FlagAllTeamsNeedUpdate=finish
otherState.r_TeamId,remote.team=1,1
update();update()
assert(map.resets==3 and map.calls==2 and second.calls==3,'failed reset left the old roster cached')
''')

    def test_overhead_chevrons_follow_settled_team_and_current_pawn(self):
        self.run_lua(r'''
local state,localState=object('state',world),object('viewer',world)
pc.PlayerState=localState
local function possess(state,team)
    local pawn=f.pawn()
    state.PawnPrivate,state.r_TeamId=pawn,team
    pawn.PlayerState,pawn.team=state,team
    function pawn:GetTeamId() return self.team end
    return pawn
end
local enemy=possess(state,2)
pc.Pawn=possess(localState,1)
local config,cls={},{}
f.overlayTypes={
    ['/Script/Topaz.TopOverlayWidget_Character']=cls,
    ['/Game/Topaz/Common/Overlays/Config/OverlayConfig_Character.OverlayConfig_Character']=config,
}
local function widget(state)
    local icon=object('character_overlay',world)
    function icon:IsA(class)return class==cls end
    function icon:GetOwningPlayerState() return state end
    icon.writes=0
    function icon:SetOwningConfig(pawn,value)
        assert(value==config and pawn.PlayerState==state and pawn==state.PawnPrivate)
        self.writes=self.writes+1
        self.actor=pawn
        self.friendly=pawn.team==localState.r_TeamId
        self.CachedTeamRelation=self.friendly and 1 or 2
    end
    return icon
end
local overlay=object('Overlays/UI_Game_Overlays',world)
-- The generated class basename excludes the package folder.
function overlay:GetClass()return {GetFullName=function()
    return 'WidgetBlueprintGeneratedClass '..ui..'Overlays/UI_Game_Overlays.UI_Game_Overlays_C'
end}end
function overlay:GetOwningPlayer()return pc end
overlay.Players=panel()
local marker,selfIcon,unknown=widget(state),widget(localState),widget(state)
function unknown:IsA(_)return false end
for _,i in ipairs({marker,selfIcon,unknown})do overlay.Players:add(i)end
f.overlays={overlay}
local gs={PlayerArray={ForEach=function(_,visit)
    for i,s in ipairs({localState,state})do visit(i,{get=function()return s end})end
end}}
local function tick()
    hud.prepare(pc,world)
    hud.players(pc,world,gs,localState.r_TeamId)
end
tick();tick()
assert(marker.writes==1 and not marker.friendly)
state.r_TeamId=1
tick()
assert(marker.writes==1)
enemy.team=1
tick()
assert(marker.writes==2 and marker.friendly)
local replacement=possess(state,1)
tick()
assert(marker.writes==3 and marker.actor==replacement)
localState.r_TeamId=2
tick()
assert(marker.writes==3 and marker.friendly)
pc.Pawn=possess(localState,2)
tick();tick()
assert(marker.writes==4 and not marker.friendly and selfIcon.writes==0 and unknown.writes==0)
-- The rendered HUD can have an empty screen-space Players panel. Repair the
-- pawn-owned widget even when its cached tint flips without a roster change.
replacement.TopOverlayComponent={GetOwner=function()return replacement end,OverlayConfig=config,OverlayWidget=marker}
marker.CachedTeamRelation=1
tick()
assert(marker.writes==5 and marker.CachedTeamRelation==2) -- shared widget corrected just once
overlay.Players.children={}
marker.CachedTeamRelation=1
tick();tick()
assert(marker.writes==6 and marker.CachedTeamRelation==2)
replacement.TopOverlayComponent.GetOwner=function()return enemy end
marker.CachedTeamRelation=1
tick()
assert(marker.writes==6)
return true
''')
