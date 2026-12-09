"""The TDM score bar shows a rounds mode's round, rounds won and rounds to win, not the native kill goal (M10)."""

from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

from community_maps import ROUNDS_GOAL_BASE, read_rounds_goal, rounds_goal

SOURCE = (Path(__file__).with_name('lua') / 'client.lua').read_text(encoding='utf-8')
BLOCK = 'local ROUNDS_GOAL_BASE=' + SOURCE.split('local ROUNDS_GOAL_BASE=', 1)[1].split('local matchServerLabel=nil', 1)[0]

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
f.gs={}
local class='WidgetBlueprintGeneratedClass /Game/UI/Components/Game/WBP_Game_ScoreBar_TDM.WBP_Game_ScoreBar_TDM_C'
local function text(path,value)
    local t=object('TextBlock '..path)
    t.value,t.visibility=value,4
    function t:GetText() return {ToString=function() return self.value end} end
    function t:SetText(v) self.value=v;self.writes=(self.writes or 0)+1 end
    function t:GetVisibility() return self.visibility end
    function t:SetVisibility(v) self.visibility=v end
    f.texts[#f.texts+1]=t
    return t
end
function f.addBar(world,path)
    local bar=object('WBP_Game_ScoreBar_TDM_C '..path)
    function bar:GetClass() return {GetFullName=function() return class end} end
    function bar:GetWorld() return world end
    function bar:GetOwningPlayer() return f.pc end
    f.widgets[#f.widgets+1]=bar
    bar.goal=text(path..'.WidgetTree_7.TextBlock_134','50 Kills to Win.')
    bar.nested=text(path..'.WidgetTree_7.ScoreFriendly.WidgetTree_8.TextBlock_134','0')
    bar.sudden=text(path..'.WidgetTree_7.UI_Game_TimeRemaining.WidgetTree_9.TextBlock_47','SUDDEN DEATH')
    bar.icon=text(path..'.WidgetTree_7.WBP_Game_ScoreBar_TDM_FlagIcon_C_3.WidgetTree_4.Text','TEST')
    return bar
end
function FindAllOf(name)
    if name=='WBP_Game_ScoreBar_TDM_C' then return f.widgets end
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
        self.assertIn(f'local ROUNDS_GOAL_BASE={ROUNDS_GOAL_BASE}\n', SOURCE)
        self.assertIn('refresh_rounds_goal(pc,gs)', SOURCE)
        f = self.fixture()
        for case in ((2,), (2, (1, 0), 2), (3, (2, 1), 4), (99, (99, 99), 999), (1, (0, 0), 1)):
            goal = rounds_goal(*case)
            rounds, (team1, team2), round_number = read_rounds_goal(goal)
            self.assertEqual(list(f.read(goal).values()), [rounds, team1, team2, round_number])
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
        self.assertEqual(bar.sudden.visibility, 1)  # Collapsed: TA Arena has no sudden death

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


if __name__ == '__main__':
    unittest.main()
