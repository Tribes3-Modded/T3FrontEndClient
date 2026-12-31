"""The TDM score bar shows a rounds mode's round, rounds won and rounds to win, not the native kill goal (M10)."""

from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

from community_maps import ROUNDS_GOAL_BASE, ROUNDS_GOAL_LIVE, read_rounds_goal, rounds_goal

SOURCE = (Path(__file__).with_name('lua') / 'client.lua').read_text(encoding='utf-8')
BLOCK = 'local ROUNDS_GOAL_BASE,' + SOURCE.split('local ROUNDS_GOAL_BASE,', 1)[1].split('local matchServerLabel=nil', 1)[0]

FIXTURE = r"""
local f={widgets={},texts={}}
local function object(name)
    local obj={name=name,alive=true}
    function obj:IsValid() return self.alive end
    function obj:GetAddress() return self end
    function obj:GetFullName() return self.name end
    return obj
end
local function valid(obj) return obj~=nil and obj:IsValid() end
local function same_object(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
local function FText(value) return value end
f.world,f.other=object('world'),object('other world')
f.pc=object('controller')
f.pc.PlayerState=object('player state')
f.pc.PlayerState.r_TeamId=1
function f.pc:GetWorld() return f.world end
f.now=100
f.scores={[1]=25,[2]=25}
f.players={}
local function list(items) return {ForEach=function(self,fn) for i,item in ipairs(items()) do fn(i,{get=function() return item end}) end end} end
f.gs={GetServerWorldTimeSeconds=function() return f.now end}
-- The host's gameplay phase: its tag and end time (PhaseTimeRemaining is a server time stamp).
function f.phase(tag,ends)
    f.gs.r_GameplayPhaseInfo={Phase={TagName={ToString=function() return tag end}},PhaseTimeRemaining=ends}
end
f.gs.r_CurrentTeamScores=list(function()
    return {{TeamNum=1,Score=f.scores[1]},{TeamNum=2,Score=f.scores[2]}}
end)
f.gs.PlayerArray=list(function() return f.players end)
function f.addPlayer(team,alive)
    local ps=object('player '..#f.players)
    ps.r_TeamId,ps.hasPawn=team,alive
    function ps:GetPawn() return self.hasPawn and object('pawn') or nil end
    f.players[#f.players+1]=ps
    return ps
end
local class='WidgetBlueprintGeneratedClass /Game/UI/Components/Game/WBP_Game_ScoreBar_TDM.WBP_Game_ScoreBar_TDM_C'
local function text(path,value)
    local t=object('TextBlock '..path)
    t.value,t.visibility,t.opacity=value,4,1
    function t:GetRenderOpacity() return self.opacity end
    function t:SetRenderOpacity(v) self.opacity=v end
    function t:GetText() return {ToString=function() return tostring(self.value) end} end
    function t:SetText(v) self.value=v;self.writes=(self.writes or 0)+1 end
    function t:GetVisibility() return self.visibility end
    function t:SetVisibility(v) self.visibility=v end
    f.texts[#f.texts+1]=t
    return t
end
-- The visor's Content canvas, where the round clock and Arena notices are drawn.
f.canvas=object('CanvasPanel Content')
function f.canvas:GetClass() return {GetFullName=function() return 'Class /Script/UMG.CanvasPanel' end} end
function f.canvas:GetParent() return nil end
function f.canvas:AddChildToCanvas(block)
    local slot={}
    function slot:SetAnchors(v) block.anchor=v.Minimum.Y end
    function slot:SetAlignment() end
    function slot:SetAutoSize() end
    return slot
end
f.made={}
function StaticFindObject(path) return path end
function StaticConstructObject(class,outer)
    assert(class=='/Script/UMG.TextBlock' and outer==f.canvas)
    local block=text('overlay '..#f.made,nil)
    block.visibility,block.Font=4,{Size=0}
    function block:SetFont(font) self.size=font.Size end
    function block:SetShadowColorAndOpacity() end
    function block:SetShadowOffset() end
    function block:SetJustification() end
    f.made[#f.made+1]=block
    return block
end
function f.overlay(size)
    for _,block in ipairs(f.made) do if block.size==size then return block end end
end
f.pc.Pawn=object('own pawn')
function f.addBar(world,path)
    local bar=object('WBP_Game_ScoreBar_TDM_C '..path)
    function bar:GetParent() return f.canvas end
    function bar:GetClass() return {GetFullName=function() return class end} end
    function bar:GetWorld() return world end
    function bar:GetOwningPlayer() return f.pc end
    f.widgets[#f.widgets+1]=bar
    bar.goal=text(path..'.WidgetTree_7.TextBlock_134','50 Kills to Win.')
    bar.nested=text(path..'.WidgetTree_7.ScoreFriendly.WidgetTree_8.TextBlock_134','0')
    bar.sudden=text(path..'.WidgetTree_7.UI_Game_TimeRemaining.WidgetTree_9.TextBlock_47','SUDDEN DEATH')
    bar.icon=text(path..'.WidgetTree_7.WBP_Game_ScoreBar_TDM_FlagIcon_C_3.WidgetTree_4.Text','TEST')
    bar.timer=text(path..'.WidgetTree_7.UI_Game_TimeRemaining.WidgetTree_9.TimerText','59:12')
    bar.urgent=text(path..'.WidgetTree_7.UI_Game_TimeRemaining.WidgetTree_9.TimerText_UrgentFlash','59:12')
    bar.friendly=text(path..'.WidgetTree_7.ScoreFriendly.WidgetTree_8.ScoreText','0')
    bar.friendlyAnim=text(path..'.WidgetTree_7.ScoreFriendly.WidgetTree_8.ScoreText_anim','0')
    bar.enemy=text(path..'.WidgetTree_7.ScoreEnemy.WidgetTree_6.ScoreText','25')
    return bar
end
-- refresh_ctf_score_bar's list of this player's CTF score bars (client-tick stage 6).
local scoreBars={}
function f.addCtfBar(world)
    local bar=object('WBP_Game_ScoreBar_CTF_C')
    function bar:GetWorld() return world end
    scoreBars={bar}
    return bar
end
f.tdmSearches=0
function FindAllOf(name)
    if name=='WBP_Game_ScoreBar_TDM_C' then f.tdmSearches=f.tdmSearches+1;return f.widgets end
    if name=='TextBlock' then return f.texts end
end
"""


class RoundsGoalHudTest(unittest.TestCase):
    def fixture(self):
        lua = LuaRuntime()
        return lua.execute(FIXTURE + BLOCK + """
            f.refresh=function() refresh_rounds_goal(f.pc,f.gs) end
            f.read=function(limit) return {read_rounds_goal(limit)} end
            return f
        """)

    def test_client_and_host_share_the_goal_contract(self):
        self.assertIn('refresh_rounds_goal(pc,gs)', SOURCE)
        f = self.fixture()
        self.assertIn(f'local ROUNDS_GOAL_BASE,ROUNDS_GOAL_LIVE,ROUND_SECONDS={ROUNDS_GOAL_BASE},{ROUNDS_GOAL_LIVE},600' + chr(10), SOURCE)
        for case in ((2,), (2, (1, 0), 2), (3, (2, 1), 4), (99, (99, 99), 999), (1, (0, 0), 1),
                     (2, (1, 0), 2, True), (99, (99, 99), 999, True)):
            goal = rounds_goal(*case)
            self.assertLess(goal, 2 ** 31)
            rounds, (team1, team2), round_number, live = read_rounds_goal(goal)
            self.assertEqual(list(f.read(goal).values()), [rounds, team1, team2, round_number, live])
        for goal in (50, ROUNDS_GOAL_BASE, ROUNDS_GOAL_BASE + 5000, -1, ROUNDS_GOAL_BASE + 0.5):
            self.assertIsNone(read_rounds_goal(goal) if isinstance(goal, int) else None)
            self.assertEqual(len(f.read(goal)), 0)

    def test_rounds_goal_replaces_the_kill_goal(self):
        f = self.fixture()
        bar = f.addBar(f.world, '/Engine/Transient.Visor.WidgetTree_1.WBP_Game_ScoreBar_TDM_C_5')
        f.gs.r_ScoreToWin = rounds_goal(2)
        f.refresh()
        self.assertEqual(bar.goal.value, '2 Rounds to Win.')
        self.assertEqual(bar.nested.value, '0')
        f.refresh()
        self.assertEqual(bar.goal.writes, 1)
        bar.goal.value = '1,000,002 Kills to Win.'  # the native bar rewrites it
        f.refresh()
        self.assertEqual(bar.goal.value, '2 Rounds to Win.')
        f.gs.r_ScoreToWin = rounds_goal(1)
        f.refresh()
        self.assertEqual(bar.goal.value, '1 Round to Win.')

    def test_round_and_rounds_won_show_own_team_first(self):
        f = self.fixture()
        bar = f.addBar(f.world, '/Engine/Transient.Visor.WidgetTree_1.WBP_Game_ScoreBar_TDM_C_5')
        f.gs.r_ScoreToWin = rounds_goal(2, (1, 0), 2)
        f.refresh()
        self.assertEqual(bar.goal.value, 'Round 2  |  Rounds 1-0  |  First to 2')
        f.pc.PlayerState.r_TeamId = 2
        f.refresh()
        self.assertEqual(bar.goal.value, 'Round 2  |  Rounds 0-1  |  First to 2')
        # The round clock is drawn on the visor; the bar's own (hidden) sudden-death line is left to the game.
        self.assertEqual((f.overlay(28).value, f.overlay(28).visibility), ('10:00', 3))
        self.assertEqual((bar.sudden.value, bar.sudden.visibility), ('SUDDEN DEATH', 4))

    def test_round_clock_runs_ten_minutes_from_fight_and_replaces_the_match_clock(self):
        f = self.fixture()
        bar = f.addBar(f.world, '/Engine/Transient.Visor.WidgetTree_1.WBP_Game_ScoreBar_TDM_C_5')
        clock = lambda: (f.overlay(28).value, f.overlay(28).visibility)
        f.gs.r_ScoreToWin = rounds_goal(2, (0, 0), 1)  # countdown
        f.refresh()
        self.assertEqual((clock(), bar.timer.opacity, bar.urgent.opacity), (('10:00', 3), 0, 0))
        self.assertEqual(f.overlay(28).anchor, 0.105)
        f.gs.r_ScoreToWin = rounds_goal(2, (0, 0), 1, live=True)  # Fight!
        f.refresh()
        self.assertEqual(clock()[0], '10:00')
        f.now = 100 + 61.5
        f.refresh()
        self.assertEqual(clock()[0], '8:59')
        f.now = 100 + 700
        f.refresh()
        self.assertEqual(clock()[0], '0:00')
        f.gs.r_ScoreToWin = rounds_goal(2, (1, 0), 1)  # round over: the clock stops
        f.now = 100 + 705
        f.refresh()
        self.assertEqual(clock()[0], '0:00')
        f.gs.r_ScoreToWin = rounds_goal(2, (1, 0), 2)  # next round's countdown
        f.refresh()
        self.assertEqual(clock()[0], '10:00')
        self.assertEqual(len(f.made), 3)  # clock, title and detail are made once and reused
        f.gs.r_ScoreToWin = 50  # an ordinary match gives the native clock back
        f.refresh()
        self.assertEqual((clock()[1], bar.timer.opacity), (1, 1))

    def test_round_one_first_seen_live_runs_the_hosts_round_clock(self):
        # #741: round 1 goes live on the host tick its countdown starts, so the client never sees it before "Fight!".
        # The host's round phase (round_phases.lua) ends 600 s after "Fight!"; the clock counts that down.
        f = self.fixture()
        bar = f.addBar(f.world, '/Engine/Transient.Visor.WidgetTree_1.WBP_Game_ScoreBar_TDM_C_5')
        clock = lambda: (f.overlay(28).value, f.overlay(28).visibility)
        f.phase('GamePhase.GameplayStartPhase', 100 + 600)
        f.gs.r_ScoreToWin = rounds_goal(2, (0, 0), 1, live=True)
        f.refresh()
        self.assertEqual((clock(), bar.timer.opacity, bar.urgent.opacity), (('10:00', 3), 0, 0))
        f.now = 100 + 13.2  # DeadManWalking's 59:47 moment on GameServer01
        f.refresh()
        self.assertEqual(clock()[0], '9:47')
        f.now = 100 + 600.5
        f.refresh()
        self.assertEqual(clock()[0], '0:00')
        f.gs.r_ScoreToWin = rounds_goal(2, (1, 0), 1)  # round over: the clock stops
        f.now = 100 + 610
        f.refresh()
        self.assertEqual(clock()[0], '0:00')
        f.gs.r_ScoreToWin = rounds_goal(2, (1, 0), 2)  # round 2's countdown shows the full round
        f.refresh()
        self.assertEqual(clock()[0], '10:00')
        f.gs.r_ScoreToWin = rounds_goal(2, (1, 0), 2, live=True)  # Fight!: the host sets round 2's phase
        f.phase('GamePhase.GameplayStartPhase', 100 + 630 + 600)
        f.now = 100 + 630 + 61.5
        f.refresh()
        self.assertEqual(clock()[0], '8:59')

    def test_joining_a_live_round_shows_the_time_left_in_it(self):
        f = self.fixture()
        bar = f.addBar(f.world, '/Engine/Transient.Visor.WidgetTree_1.WBP_Game_ScoreBar_TDM_C_5')
        f.phase('GamePhase.GameplayStartPhase', 100 + 250.2)
        f.gs.r_ScoreToWin = rounds_goal(2, (1, 0), 2, live=True)
        f.refresh()
        self.assertEqual((f.overlay(28).value, bar.timer.opacity), ('4:11', 0))

    def test_a_match_long_phase_is_not_a_round_clock(self):
        # A host without round phases keeps the whole match's 60:00 phase: the clock counts from the live flag.
        f = self.fixture()
        f.addBar(f.world, '/Engine/Transient.Visor.WidgetTree_1.WBP_Game_ScoreBar_TDM_C_5')
        f.phase('GamePhase.GameplayStartPhase', 100 + 3590)
        f.gs.r_ScoreToWin = rounds_goal(2, (1, 0), 2)
        f.refresh()
        f.gs.r_ScoreToWin = rounds_goal(2, (1, 0), 2, live=True)
        f.refresh()
        self.assertEqual(f.overlay(28).value, '10:00')
        f.now = 100 + 61.5
        f.refresh()
        self.assertEqual(f.overlay(28).value, '8:59')
        f.phase('GamePhase.GameplayEndedPhase', 100 + 70)  # another phase is never read as the round
        f.now = 100 + 62
        f.refresh()
        self.assertEqual(f.overlay(28).value, '8:58')

    def test_a_host_without_round_phases_keeps_the_native_clock_for_a_missed_round_start(self):
        f = self.fixture()
        bar = f.addBar(f.world, '/Engine/Transient.Visor.WidgetTree_1.WBP_Game_ScoreBar_TDM_C_5')
        f.gs.r_ScoreToWin = rounds_goal(2, (0, 0), 1, live=True)
        f.refresh()
        self.assertEqual((len(f.made), bar.timer.opacity), (0, 1))
        f.gs.r_ScoreToWin = rounds_goal(2, (1, 0), 2)
        f.refresh()
        self.assertEqual((f.overlay(28).value, bar.timer.opacity), ('10:00', 0))

    def test_arena_notices_and_match_over_are_drawn_on_the_visor(self):
        f = self.fixture()
        bar = f.addBar(f.world, '/Engine/Transient.Visor.WidgetTree_1.WBP_Game_ScoreBar_TDM_C_5')
        f.gs.r_ScoreToWin = rounds_goal(2)
        f.refresh()
        f.gs.r_ScoreToWin = rounds_goal(2, (0, 0), 1)
        f.refresh()
        title, detail = f.overlay(48), f.overlay(24)
        self.assertEqual((title.value, title.visibility, title.anchor), ('ROUND 1', 3, 0.3))
        self.assertEqual(detail.value, 'begins in 20   ·   Rounds 0 - 0')
        f.gs.r_ScoreToWin = rounds_goal(2, (0, 0), 1, live=True)
        f.now += 20
        f.refresh()
        self.assertEqual((title.value, detail.visibility), ('FIGHT!', 1))
        f.now += 5
        f.scores[1] = 5
        f.refresh()
        self.assertEqual(title.visibility, 1)
        self.assertEqual((f.overlay(30).value, f.overlay(30).visibility), ('5 team respawns remain', 3))
        # Round 2 won, the match too; then the host ends it and the goal leaves the rounds range.
        f.gs.r_ScoreToWin = rounds_goal(2, (1, 0), 2, live=True)
        f.refresh()
        f.gs.r_ScoreToWin = rounds_goal(2, (2, 0), 2)
        f.refresh()
        self.assertEqual((title.value, detail.value), ('YOUR TEAM WINS THE MATCH', 'Rounds 2 - 0'))
        self.assertEqual(bar.goal.value, 'Match over  |  Rounds 2 - 0')
        f.gs.r_ScoreToWin = 2
        f.now += 30
        f.refresh()
        self.assertEqual((title.value, title.visibility, f.overlay(28).visibility), ('YOUR TEAM WINS THE MATCH', 3, 1))
        self.assertEqual(bar.goal.value, 'Match over  |  Rounds 2 - 0')
        # A new map (world) starts fresh: nothing carried over into an ordinary match.
        f.world = f.other
        f.addBar(f.other, '/Engine/Transient.Visor2.WidgetTree_1.WBP_Game_ScoreBar_TDM_C_9')
        f.refresh()
        self.assertEqual(title.visibility, 1)

    def test_a_team_without_respawns_shows_its_players(self):
        f = self.fixture()
        bar = f.addBar(f.world, '/Engine/Transient.Visor.WidgetTree_1.WBP_Game_ScoreBar_TDM_C_5')
        for team, alive in ((1, True), (1, False), (1, True), (2, True), (2, True)):
            f.addPlayer(team, alive)
        f.gs.r_ScoreToWin = rounds_goal(2, (0, 0), 1, live=True)
        f.scores[1] = 0
        f.refresh()
        self.assertEqual((bar.friendly.value, bar.friendlyAnim.value, bar.enemy.value), ('O O X', 'O O X', '25'))
        f.pc.PlayerState.r_TeamId = 2  # the enemy side is now team 1
        f.refresh()
        self.assertEqual(bar.enemy.value, 'O O X')
        for _ in range(4):
            f.addPlayer(1, False)
        f.refresh()
        self.assertEqual(bar.enemy.value, 'O O X X X')  # at most five

    def test_test_labels_go_in_every_tdm_match_and_sudden_death_stays_outside_arena(self):
        f = self.fixture()
        bar = f.addBar(f.world, '/Engine/Transient.Visor.WidgetTree_1.WBP_Game_ScoreBar_TDM_C_5')
        f.gs.r_ScoreToWin = 50
        f.refresh()
        self.assertEqual(bar.icon.value, '')
        self.assertEqual(bar.goal.value, '50 Kills to Win.')
        self.assertEqual(bar.sudden.visibility, 4)

    def test_ordinary_goals_and_other_worlds_are_left_alone(self):
        f = self.fixture()
        other = f.addBar(f.other, '/Engine/Transient.Old.WidgetTree_1.WBP_Game_ScoreBar_TDM_C_2')
        for limit in (50, ROUNDS_GOAL_BASE, None, -1, ROUNDS_GOAL_BASE + 0.5):
            f.gs.r_ScoreToWin = limit
            f.refresh()
        self.assertEqual(other.goal.value, '50 Kills to Win.')
        f.gs.r_ScoreToWin = rounds_goal(2)
        f.refresh()
        self.assertEqual((other.goal.value, other.icon.value, other.sudden.visibility),
                         ('50 Kills to Win.', 'TEST', 4))

    # FIX(tdm-bar-not-on-ctf) guards (#1074): a CTF match never searches for the TDM bar; a CTF bar left from another
    # world, or a gone one, does not stop the search.
    def test_guard_a_ctf_match_never_searches_for_the_tdm_bar(self):
        f = self.fixture()
        f.addCtfBar(f.world)
        f.gs.r_ScoreToWin = 50
        for _ in range(12):
            f.refresh()
        self.assertEqual(f.tdmSearches, 0)

    def test_guard_a_ctf_bar_of_another_world_or_a_gone_one_keeps_the_search(self):
        for gone in (False, True):
            with self.subTest(gone=gone):
                f = self.fixture()
                bar = f.addBar(f.world, '/Engine/Transient.Visor.WidgetTree_1.WBP_Game_ScoreBar_TDM_C_5')
                ctf = f.addCtfBar(f.world if gone else f.other)
                ctf.alive = not gone
                f.gs.r_ScoreToWin = 50
                f.refresh()
                self.assertEqual((f.tdmSearches, bar.icon.value), (1, ''))

    def test_undo_proof_the_ctf_guard_fails_without_the_fix(self):
        old = '            if valid(ctfBar) and same_object(ctfBar:GetWorld(),world) then return end\n'
        self.assertEqual(BLOCK.count(old), 1)
        lua = LuaRuntime()
        f = lua.execute(FIXTURE + BLOCK.replace(old, '', 1)
                        + "\nf.refresh=function() refresh_rounds_goal(f.pc,f.gs) end\nreturn f")
        f.addCtfBar(f.world)
        f.gs.r_ScoreToWin = 50
        for _ in range(12):
            f.refresh()
        self.assertGreater(f.tdmSearches, 0)


if __name__ == '__main__':
    unittest.main()
