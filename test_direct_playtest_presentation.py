"""Exercise the production client presentation hooks with mocked Unreal objects."""

from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

from community_maps import rounds_goal


FIXTURE = r"""
local f={events={},widgets={},scoreboards={},team1=0,team2=0}
local function object(name)
    local obj={name=name,alive=true}
    function obj:IsValid() return self.alive end
    function obj:GetAddress() return self end
    function obj:GetFullName() return self.name end
    return obj
end
local function valid(obj) return obj~=nil and obj:IsValid() end
f.world,f.otherWorld=object('world'),object('other world')
local function report(message) f.events[#f.events+1]=message end
local function FText(value) return value end
local function array(values)
    return {
        GetArrayNum=function() return #values end,
        ForEach=function(_,callback)
            for i,value in ipairs(values) do callback(i,{get=function() return value end}) end
        end,
    }
end
f.pc=object('controller')
function f.pc:GetWorld() return f.world end
f.ps={r_TeamId=1}
f.gs=object('gamestate')
function f.gs:GetWorld() return f.world end
function f.setPhase(tag, deadline, now)
    f.gs.r_GameplayPhaseInfo={
        Phase={TagName={ToString=function() return tag end}},
        PhaseTimeRemaining=deadline,
    }
    f.gs.GetServerWorldTimeSeconds=function() return now end
end
function f.setScores(one,two,duplicate)
    f.team1,f.team2=one,two
    local rows={{TeamNum=2,Score=two},{TeamNum=1,Score=one}}
    if duplicate then rows[#rows+1]=rows[1] end
    f.gs.r_CurrentTeamScores=array(rows)
end
function f.setPartialScore(score)
    f.gs.r_CurrentTeamScores=array({{TeamNum=1,Score=score},{TeamNum=3,Score=0}})
end
f.setScores(0,0)
local function score_text(value)
    local text=object('ScoreText')
    text.value=value
    function text:GetText() return {ToString=function() return self.value end} end
    function text:SetText(updated) self.value=updated; self.writes=(self.writes or 0)+1 end
    return text
end
local class='WidgetBlueprintGeneratedClass /Game/UI/Components/Game/WBP_Game_ScoreBar_CTF.WBP_Game_ScoreBar_CTF_C'
function f.addScoreboard(world,controller)
    local board=object('scoreboard')
    local class='WidgetBlueprintGeneratedClass /Game/UI/Components/Game/UI_Game_Scoreboard.UI_Game_Scoreboard_C'
    function board:GetClass() return object(class) end
    function board:GetWorld() return world end
    function board:GetOwningPlayer() return controller end
    function board:IsVisible() return true end
    board.ScoreText_Friendly=score_text('0')
    board.ScoreText_Enemy=score_text('0')
    board.FriendlyScoreFill=object('FriendlyFill')
    board.EnemyScoreFill=object('EnemyFill')
    function board:UpdateScore(score,label,fill)
        assert((label==self.ScoreText_Friendly and fill==self.FriendlyScoreFill) or
               (label==self.ScoreText_Enemy and fill==self.EnemyScoreFill))
        if not self.skipBoundText then label:SetText(tostring(score)) end
        fill.score=score
    end
    f.scoreboards[#f.scoreboards+1]=board
    return board
end
function f.fillsOnly(board)
    -- Simulate a native update that advances the fill but leaves the label unbound.
    board.skipBoundText=true
end
function f.changeOnUpdate(board,fault)
    local label=board.ScoreText_Friendly
    function board:UpdateScore(score,text,fill)
        fill.score=score
        if text~=label then return end
        if fault=='owner' then
            function self:GetOwningPlayer() return f.otherWorld end
        elseif fault=='world' then
            function self:GetWorld() return f.otherWorld end
        elseif fault=='board' then self.alive=false
        elseif fault=='label' then label.alive=false
        elseif fault=='replace' then self.ScoreText_Friendly=score_text('0')
        elseif fault=='recycle' then label.name='New label'
        elseif fault=='readback' then
            function label:GetText()
                board.ScoreText_Friendly=score_text('0')
                return {ToString=function() return '0' end}
            end
        end
    end
    return label
end
function f.boardText(board)
    assert(board:IsVisible())
    return board.ScoreText_Friendly:GetText():ToString(), board.ScoreText_Enemy:GetText():ToString()
end
local function attach_label(panel,label)
    assert(not panel.target)
    panel.target,label.parent=label,panel
    local slot=object('score target slot')
    slot.SetAnchors=function() end
    slot.SetAlignment=function() end
    slot.SetAutoSize=function() end
    slot.SetPosition=function() end
    slot.SetZOrder=function() end
    slot.SetHorizontalAlignment=function() end
    slot.SetVerticalAlignment=function() end
    return slot
end
function f.addPanel(bar,kind)
    local panel=object('Class /Script/UMG.'..(kind or 'CanvasPanel'))
    function panel:GetClass() return self end
    function panel:GetParent() return nil end
    function panel:GetChildrenCount() return 0 end
    panel.AddChildToCanvas=attach_label
    panel.AddChildToOverlay=attach_label
    bar.FriendlyObjectives=panel
    return panel
end
function f.addWidget(world,controller)
    local bar=object('ScoreBar')
    bar.UI_Game_Scorebar_ScoreCount=object('Friendly')
    bar.UI_Game_Scorebar_ScoreCount_1=object('Enemy')
    bar.FriendlyScoreFill=object('FriendlyFill')
    bar.EnemyScoreFill=object('EnemyFill')
    for _,counter in ipairs({bar.UI_Game_Scorebar_ScoreCount,bar.UI_Game_Scorebar_ScoreCount_1}) do
        counter.CachedScore=0
        counter.ScoreText=score_text('0')
    end
    bar.calls=0
    function bar:GetClass() return object(class) end
    function bar:GetWorld() return world end
    function bar:GetOwningPlayer() return controller end
    function bar:IsVisible() return not self.hidden end
    function bar:UpdateScore(score,fill,counter)
        assert((fill==self.FriendlyScoreFill and counter==self.UI_Game_Scorebar_ScoreCount) or
               (fill==self.EnemyScoreFill and counter==self.UI_Game_Scorebar_ScoreCount_1))
        self.calls=self.calls+1
        if self.failFriendly and fill==self.FriendlyScoreFill then error('unbound friendly counter') end
        counter.CachedScore=score
        if not self.skipBoundText then counter.ScoreText.value=tostring(score) end
    end
    f.widgets[#f.widgets+1]=bar
    return bar
end
local function FindAllOf(className)
    if className=='UI_Game_Scoreboard_C' then return f.scoreboards end
    assert(className=='WBP_Game_ScoreBar_CTF_C')
    return f.widgets
end

local visualPath='/Game/Topaz/Abilities/Weapons/Shocklance/AV_Topaz_Shocklance.AV_Topaz_Shocklance'
local function effect(folder,name)
    return {
        ParticleSystem=object('NiagaraSystem /Game/VFX/Weapons/ShockLance/'..folder..'/'..name..'.'..name),
        SocketName={ToString=function() return 'MuzzleSocket' end},
    }
end
f.charge=effect('Ammo','NS_ShockLance_Standard_Ammo_1P')
f.worldCharge=effect('Ammo','NS_ShockLance_Standard_Ammo_3P')
f.reload=effect('Reload','NS_ShockLance_Standard_Reload_1P')
f.worldReload=effect('Reload','NS_ShockLance_Standard_Reload_3P')
f.visual=object('ValDeviceAudioVisual '..visualPath)
f.visual.RemainingAmmoActions=array({f.worldCharge,f.charge})
f.visual.ReloadActions=array({f.reload,f.worldReload})
f.visual.TracerFX1P=object('native tracer')
f.visual.FireActions=array({effect('MuzzleFlash','NS_ShockLance_Standard_MuzzleFlash_1P')})
f.visual.HitImpactFXList=array({effect('HitFX','NS_Shocklance_HitFX')})
local function StaticFindObject(path)
    if path=='/Script/UMG.TextBlock' then return object(path) end
    assert(path==visualPath)
    if not f.unloaded then return f.visual end
end
local function StaticConstructObject(class)
    assert(class.name=='/Script/UMG.TextBlock')
    f.labelCreations=(f.labelCreations or 0)+1
    local label=object('score target')
    function label:GetParent() return self.parent end
    function label:RemoveFromParent()
        self.parent.target=nil
        self.parent=nil
    end
    function label:SetText(text)
        self.text=text
        self.writes=(self.writes or 0)+1
    end
    label.SetVisibility=function() end
    label.SetColorAndOpacity=function() end
    label.SetShadowColorAndOpacity=function() end
    label.SetShadowOffset=function() end
    label.SetRenderTranslation=function() end
    return label
end
"""


class DirectPlaytestPresentationTests(unittest.TestCase):
    def fixture(self):
        source = (Path(__file__).with_name('lua') / 'client.lua').read_text()
        block = source.split('-- BEGIN_DIRECT_PLAYTEST_PRESENTATION', 1)[1]
        block = block.split('-- END_DIRECT_PLAYTEST_PRESENTATION', 1)[0]
        lua = LuaRuntime(max_memory=8 * 1024 * 1024)
        return lua.execute(FIXTURE + block + """
            f.refresh=function() refresh_ctf_score_bar(f.pc,f.ps,f.gs) end
            f.configure=configure_shock_lance
            return f
        """)

    def test_ctf_score_target_updates_without_rewriting_team_counters(self):
        f = self.fixture()
        bar = f.addWidget(f.world, f.pc)
        panel = f.addPanel(bar)
        f.setScores(1, 2)
        f.gs.r_ScoreToWin = 5
        f.refresh()
        self.assertEqual(panel.target.text, 'Target: 5')
        self.assertEqual(bar.calls, 2)
        f.gs.r_ScoreToWin = 9
        f.refresh()
        f.refresh()
        self.assertEqual(panel.target.text, 'Target: 9')
        self.assertEqual(panel.target.writes, 2)
        self.assertEqual(f.labelCreations, 1)
        self.assertEqual(bar.calls, 2)

    def test_target_handles_unlimited_and_missing_replication(self):
        f = self.fixture()
        panel = f.addPanel(f.addWidget(f.world, f.pc), 'Overlay')
        f.gs.r_ScoreToWin = 0
        f.refresh()
        self.assertIsNone(panel.target)
        f.gs.r_ScoreToWin = -1
        f.refresh()
        self.assertEqual(panel.target.text, 'No score limit')
        f.gs.r_ScoreToWin = None
        f.refresh()
        self.assertIsNone(panel.target)

    def test_target_detaches_from_an_old_panel_and_disappears_when_hidden(self):
        f = self.fixture()
        bar = f.addWidget(f.world, f.pc)
        first = f.addPanel(bar)
        foreign = f.addPanel(f.addWidget(f.otherWorld, f.pc))
        f.gs.r_ScoreToWin = 5
        f.refresh()
        self.assertIsNotNone(first.target)
        self.assertIsNone(foreign.target)
        replacement = f.addPanel(bar)
        f.refresh()
        self.assertIsNone(first.target)
        self.assertEqual(replacement.target.text, 'Target: 5')
        bar.hidden = True
        f.refresh()
        self.assertIsNone(replacement.target)

    def test_both_team_views_follow_the_same_replicated_scores(self):
        f = self.fixture()
        bar = f.addWidget(f.world, f.pc)
        f.refresh()
        self.assertEqual(bar.calls, 0)
        f.setScores(1, 2)
        f.refresh()
        f.refresh()
        self.assertEqual(bar.calls, 2)
        self.assertEqual(bar.UI_Game_Scorebar_ScoreCount.CachedScore, 1)
        self.assertEqual(bar.UI_Game_Scorebar_ScoreCount_1.CachedScore, 2)
        f.ps.r_TeamId = 2
        f.refresh()
        self.assertEqual(bar.UI_Game_Scorebar_ScoreCount.CachedScore, 2)
        self.assertEqual(bar.UI_Game_Scorebar_ScoreCount_1.CachedScore, 1)

    def test_enemy_score_text_recovers_even_when_its_cached_score_is_current(self):
        f = self.fixture()
        bar = f.addWidget(f.world, f.pc)
        f.setScores(0, 2)
        bar.UI_Game_Scorebar_ScoreCount_1.CachedScore = 2
        f.refresh()
        f.refresh()
        self.assertEqual(bar.UI_Game_Scorebar_ScoreCount_1.ScoreText.value, '2')
        self.assertEqual(bar.calls, 1)

    def test_late_and_hidden_bars_refresh_without_touching_other_worlds(self):
        f = self.fixture()
        f.setScores(1, 0)
        f.refresh()
        foreign = f.addWidget(f.otherWorld, f.pc)
        hidden = f.addWidget(f.world, f.pc)
        hidden.hidden = True
        local = f.addWidget(f.world, f.pc)
        for _ in range(3):
            f.refresh()
        self.assertEqual((local.calls, foreign.calls, hidden.calls), (1, 0, 1))
        f.setScores(9, 0, True)
        f.refresh()
        self.assertEqual(local.calls, 1)

    def test_both_scores_must_be_present_before_updating_either_counter(self):
        f = self.fixture()
        bar = f.addWidget(f.world, f.pc)
        f.setPartialScore(5)
        f.refresh()
        self.assertEqual(bar.calls, 0)
        f.setScores(5, 3)
        f.refresh()
        self.assertEqual(bar.UI_Game_Scorebar_ScoreCount.ScoreText.value, '5')
        self.assertEqual(bar.UI_Game_Scorebar_ScoreCount_1.ScoreText.value, '3')

    def test_transient_counter_error_and_unbound_text_recover(self):
        f = self.fixture()
        bar = f.addWidget(f.world, f.pc)
        bar.failFriendly = True
        bar.skipBoundText = True
        f.setScores(4, 3)
        f.refresh()
        f.refresh()
        self.assertEqual(bar.UI_Game_Scorebar_ScoreCount.ScoreText.value, '0')
        self.assertEqual(bar.UI_Game_Scorebar_ScoreCount_1.ScoreText.value, '3')
        self.assertEqual(len(f.events), 2)
        bar.failFriendly = False
        f.refresh()
        self.assertEqual(bar.UI_Game_Scorebar_ScoreCount.ScoreText.value, '4')

    def test_arena_tab_tracks_round_wins_not_respawn_pools(self):
        for team in (1, 2):
            with self.subTest(team=team):
                f = self.fixture()
                f.ps.r_TeamId = team
                tab = f.addScoreboard(f.world, f.pc)
                foreign = f.addScoreboard(f.otherWorld, f.pc)
                for number, live, pools, wins in (
                    (2, True, (0, 0), (1, 0)),
                    (2, False, (0, 0), (1, 1)),
                    (3, True, (8, 6), (1, 1)),
                ):
                    f.setScores(*pools)
                    f.gs.r_ScoreToWin = rounds_goal(2, wins, number, live)
                    f.refresh()
                    self.assertEqual(tab.ScoreText_Friendly.value, str(wins[team - 1]))
                    self.assertEqual(tab.ScoreText_Enemy.value, str(wins[2 - team]))
                    self.assertEqual(foreign.ScoreText_Friendly.value, '0')
                    self.assertEqual(foreign.ScoreText_Enemy.value, '0')
                # When the host clears the encoded goal, use native final scores.
                f.gs.r_ScoreToWin = 2
                f.setScores(1, 2)
                f.refresh()
                self.assertEqual(tab.ScoreText_Friendly.value, str(team))
                self.assertEqual(tab.ScoreText_Enemy.value, str(3 - team))

    def test_late_results_repair_stale_labels_when_only_the_fills_update(self):
        for team, expected in ((1, (1, 4)), (2, (4, 1))):
            with self.subTest(team=team):
                f = self.fixture()
                f.ps.r_TeamId = team
                f.setScores(1, 4)
                f.refresh()
                f.setPhase('GamePhase.GameplayEndedPhase', 120, 120)
                result = f.addScoreboard(f.world, f.pc)
                result.skipBoundText = True
                for _ in range(10):
                    f.refresh()
                self.assertEqual((result.FriendlyScoreFill.score, result.EnemyScoreFill.score), expected)
                self.assertEqual((result.ScoreText_Friendly.value, result.ScoreText_Enemy.value),
                                 tuple(map(str, expected)))

    def test_tab_and_results_scoreboards_reconcile_late_and_use_local_team(self):
        f = self.fixture()
        f.ps.r_TeamId = 2
        f.setScores(1, 4)
        tab = f.addScoreboard(f.world, f.pc)
        f.refresh()
        result = f.addScoreboard(f.world, f.pc)
        foreign = f.addScoreboard(f.otherWorld, f.pc)
        for _ in range(3):
            f.refresh()
        for board in (tab, result):
            self.assertEqual(board.ScoreText_Friendly.value, '4')
            self.assertEqual(board.ScoreText_Enemy.value, '1')
            self.assertEqual(board.FriendlyScoreFill.score, 4)
            self.assertEqual(board.EnemyScoreFill.score, 1)
        self.assertEqual(foreign.ScoreText_Friendly.value, '0')
        f.setPartialScore(8)
        f.refresh()
        self.assertEqual(result.ScoreText_Enemy.value, '1')

    def test_late_results_readback_with_and_without_visible_tab(self):
        for team, scores in ((1, (1, 4)), (2, (4, 1))):
            expected = tuple(map(str, scores))
            for with_tab, stale in ((False, 'Results'), (True, 'Results'), (True, 'Tab'), (True, None)):
                with self.subTest(team=team, with_tab=with_tab, stale=stale):
                    f = self.fixture()
                    f.ps.r_TeamId = team
                    f.addWidget(f.world, f.pc)
                    f.setScores(1, 4)
                    boards = {}
                    if with_tab:
                        boards['Tab'] = f.addScoreboard(f.world, f.pc)
                        if stale == 'Tab':
                            f.fillsOnly(boards['Tab'])
                    for _ in range(3):
                        f.refresh()

                    # Results joins on the next scan. Tab stays visible and is logged first.
                    f.setPhase('GamePhase.GameplayEndedPhase', 120, 120)
                    boards['Results'] = f.addScoreboard(f.world, f.pc)
                    if stale == 'Results':
                        f.fillsOnly(boards['Results'])
                    f.refresh()
                    events = [line for line in f.events.values()
                              if line.startswith('CTF_CLIENT_ROUND_SCORE|boundary=result|')]
                    self.assertTrue(events)
                    row = dict(field.split('=', 1) for field in events[-1].split('|')[1:])
                    self.assertEqual((row['team1'], row['team2']), ('1', '4'))
                    self.assertEqual((row['hudFriendly'], row['hudEnemy']), expected)
                    shown = {'log': (row['scoreboardFriendly'], row['scoreboardEnemy'])}
                    for name, board in boards.items():
                        self.assertEqual((board.FriendlyScoreFill.score, board.EnemyScoreFill.score), scores)
                        shown[name] = f.boardText(board)
                    self.assertEqual(shown, dict.fromkeys(shown, expected))

    def test_score_fallback_stops_when_the_board_or_label_changes(self):
        for fault in ('owner', 'world', 'board', 'label', 'replace', 'recycle', 'readback'):
            with self.subTest(fault=fault):
                f = self.fixture()
                f.setScores(1, 4)
                board = f.addScoreboard(f.world, f.pc)
                old = f.changeOnUpdate(board, fault)
                other = f.addScoreboard(f.world, f.pc)
                f.fillsOnly(other)
                f.refresh()
                self.assertIsNone(old.writes)
                if fault in ('owner', 'world', 'board'):
                    self.assertIsNone(board.EnemyScoreFill.score)
                self.assertEqual(f.boardText(other), ('1', '4'))

    def test_correct_score_text_does_not_need_a_second_write(self):
        f = self.fixture()
        f.setScores(1, 4)
        board = f.addScoreboard(f.world, f.pc)
        board.ScoreText_Enemy.value = '04'
        for _ in range(4):
            f.refresh()
        self.assertEqual(f.boardText(board), ('1', '04'))
        self.assertEqual(board.ScoreText_Friendly.writes, 1)
        self.assertIsNone(board.ScoreText_Enemy.writes)

    def test_tie_logs_overtime_and_sudden_death_with_the_same_displayed_score(self):
        f = self.fixture()
        f.addWidget(f.world, f.pc)
        f.setScores(1, 1)
        phases = (
            ('time_limit', 'GameplayStartPhase', 900, 899),
            ('overtime', 'OvertimePhase', 1200, 901),
            ('overtime', 'SuddenDeath', 1500, 1201),
        )
        for _, tag, deadline, now in phases:
            f.setPhase(f'GamePhase.{tag}', deadline, now)
            f.refresh()
            f.refresh()
        observed = [line for line in f.events.values() if line.startswith('CTF_CLIENT_ROUND_SCORE|')]
        self.assertEqual(len(observed), len(phases))
        for line, (boundary, tag, _, _) in zip(observed, phases):
            self.assertIn(f'boundary={boundary}|phase=GamePhase.{tag}|', line)
            self.assertIn('|team1=1|team2=1|hudFriendly=1|hudEnemy=1|', line)

    def test_only_the_two_camera_lightning_slots_change(self):
        f = self.fixture()
        f.unloaded = True
        f.configure()
        self.assertIsNotNone(f.charge.ParticleSystem)
        f.unloaded = False
        f.configure()
        f.configure()
        self.assertIsNone(f.charge.ParticleSystem)
        self.assertIsNone(f.reload.ParticleSystem)
        for kept in (f.worldCharge.ParticleSystem, f.worldReload.ParticleSystem,
                     f.visual.TracerFX1P, f.visual.FireActions, f.visual.HitImpactFXList):
            self.assertIsNotNone(kept)
        self.assertEqual(len(f.events), 1)

    def test_unknown_reload_system_leaves_both_slots_intact(self):
        f = self.fixture()
        f.reload.ParticleSystem.name = 'Unrecognized effect'
        f.configure()
        self.assertIsNotNone(f.charge.ParticleSystem)
        self.assertIsNotNone(f.reload.ParticleSystem)
