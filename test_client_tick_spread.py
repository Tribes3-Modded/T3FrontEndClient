"""The once-a-second client tick runs in eight stages 15 ms apart, with shared searches (T3FrontEndClient#1059).

Fixes: client-tick-spread, client-tick-shared-searches. These run the real client_tick and FindAllOf code from
lua/client.lua with recording fakes for every step it calls.
"""
from pathlib import Path
import re
import unittest

try:
    from lupa.lua54 import LuaRuntime
except ImportError:  # pragma: no cover - CI installs lupa
    LuaRuntime = None

ROOT = Path(__file__).parent
SOURCE = (ROOT / 'lua' / 'client.lua').read_text(encoding='utf-8')
TICK = re.sub(r'@@[A-Z0-9_]+@@', '"fixture"', SOURCE[
    SOURCE.index('-- FIX(client-tick-spread) T3FrontEndClient#1059: the once'):SOURCE.index('\nlocal schedule\n')])
SEARCH = SOURCE[SOURCE.index('local engineFindAllOf=FindAllOf'):
                SOURCE.index('\nend\n', SOURCE.index('local function shared_searches(stage,fresh)')) + 5]
SCHEDULE = SOURCE[SOURCE.index('\nlocal schedule\n'):SOURCE.index('report("RUNTIME_LOADED|client");schedule()')]

# Every step the tick calls records its name; the objects are plain tables that valid() accepts until marked gone.
HARNESS = r'''
steps={}
local function step(name) return function() steps[#steps+1]=name end end
local function valid(o) return type(o)=='table' and not o.gone end
local function keep(o) if valid(o) then return o end end
local function same_object(a,b) return valid(a) and valid(b) and a==b end
local function report(line) steps[#steps+1]='report:'..line end
local world={}
function world:GetWorld() return self end
gs={}
function gs:GetWorld() return world end
function gs:HasAuthority() return false end
function gs:GetFullName() return 'ValGameState /Game/Maps/Fixture:PersistentLevel.GameState' end
function gs:GetServerWorldTimeSeconds() return 8 end
local ps={r_TeamId=1,r_bDead=false}
function ps:GetWorld() return world end
pawn={bInitialized=true}
function pawn:GetClass() return {GetFullName=function() return 'BlueprintGeneratedClass /Game/Fixture.Body_C' end} end
pc={Pawn=pawn,PlayerState=ps,PlayerLoadoutComponent={}}
function pc:GetWorld() return world end
function pc:IsLocalPlayerController() return true end
function pc:HasAuthority() return false end
searches={}
FindAllOf=function(name) searches[#searches+1]=name;if name=='ValPlayerController' then return {pc} end end
local function state() steps[#steps+1]='state';return gs end
local joined,externalTravel,lastJoin,clientWorld=true,false,os.time(),nil
local SPECTATOR_ROLE='player'
local vehicleExit,playerRoll,starterWeaponSkin,studioPaint,predictSpeedCap=nil,nil,nil,nil,nil
local starterChampionSkinChoices,starterWeaponSkinChoice,starterWeaponLoadout=nil,nil,nil
local nativeSpectatorPresentation,shockLanceVisualFailed=false,true
local scoreBars,generatorIconRepairs={},{}
postMatchEscapeActive=false
local keep_view_settings=step('keep_view_settings')
local configure_geometry=step('configure_geometry')
local configure_community_lighting=step('configure_community_lighting')
local apply_saved_sound_settings=step('apply_saved_sound_settings')
local observe_lift_zones=step('observe_lift_zones')
local observe_launchers=step('observe_launchers')
local observe_movement_limits=step('observe_movement_limits')
local refresh_match_server_label=step('refresh_match_server_label')
local configurePerimeter=step('configurePerimeter')
local configure_weather=step('configure_weather')
local configure_base_lighting=step('configure_base_lighting')
local configure_draft_interior_lighting=step('configure_draft_interior_lighting')
local configure_force_field_colors=step('configure_force_field_colors')
local configure_water=step('configure_water')
local thirdPersonSki=step('thirdPersonSki')
local configure_enemy_ping=step('configure_enemy_ping')
local refresh_match_notices=step('refresh_match_notices')
local update_match_music=step('update_match_music')
local configure_shield_wall_preview=step('configure_shield_wall_preview')
local refresh_ctf_score_bar=step('refresh_ctf_score_bar')
local refresh_rounds_goal=step('refresh_rounds_goal')
local configure_shock_lance=step('configure_shock_lance')
local ensure_flag_release_handoff=step('ensure_flag_release_handoff')
local inheritanceSetting=step('inheritanceSetting')
local ensure_projectile_launch_visual=step('ensure_projectile_launch_visual')
local observe_markers=step('observe_markers')
local refresh_radar_border=step('refresh_radar_border')
local observe_post_match_result=nil
local function bind_post_match_escape() steps[#steps+1]='bind_post_match_escape';postMatchEscapeActive=true end
local function player_record() steps[#steps+1]='player_record'
    return {ready=true,starterWeaponAttempted=true,selectionAttempted=true} end
local function reconcile_score_bar(section,work) steps[#steps+1]='score_bar:'..section;work() end
local assetPacks={vehicles=function() return false end,reset=step('assetPacks.reset'),tick=step('assetPacks.tick'),
                  inventoryMap=function() return false end}
local lightning_client={observe=step('lightning_client.observe')}
local championWeaponSkin={watch=step('championWeaponSkin.watch')}
local ctfFlagHud={prepare=function() steps[#steps+1]='ctfFlagHud.prepare' end,minimap=step('ctfFlagHud.minimap'),
                  players=step('ctfFlagHud.players'),score=step('ctfFlagHud.score')}
local releaseRadarRuntime={tick=step('releaseRadarRuntime.tick')}
'''

DEFER = r'''
queue={}
tickFrames=function(stage) queue[#queue+1]=stage end
function pump()
    local now=queue;queue={}
    for _,stage in ipairs(now) do stage() end
end
'''


def stage_of(steps, name):
    return steps.index(name)


def pump_all(lua):
    """Runs the waiting stages one at a time and returns the steps each stage took."""
    stages = []
    while lua.eval('#queue') > 0:
        before = len(lua.eval('steps'))
        lua.execute('pump()')
        stages.append(list(lua.eval('steps').values())[before:])
    return stages


@unittest.skipUnless(LuaRuntime, 'Lua 5.4 test runtime required')
class ClientTickSpreadTests(unittest.TestCase):
    def lua(self, body, defer=True):
        lua = LuaRuntime()
        lua.execute(HARNESS + TICK + '\nclient_tick_global=client_tick\n' + (DEFER if defer else '') + body)
        return lua

    def steps(self, lua):
        return list(lua.eval('steps').values())

    def test_guard_one_name_read_per_state_lookup_even_after_travel(self):
        lookup = SOURCE[SOURCE.index('local allowedMaps='):SOURCE.index('local markerService=nil')]
        LuaRuntime().execute(r'''
local mapDefinitions={}
for i=1,64 do mapDefinitions[i]={name=i,world='/Level'..i..':'} end
local calls,path=0,'/Level64:State'
local gs={GetFullName=function() calls=calls+1;return path end}
local rows={gs}
local function FindAllOf(name) assert(name=='ValGameState');return rows end
local function valid(o) return o==gs end
''' + lookup + r'''
assert(state()==gs and calls==1)
path='/Foreign:State'
assert(state()==nil and calls==2)
path='/Level1:State'
assert(state()==gs and calls==3)
rows={gs,gs}
assert(state()==nil and calls==3)
''')

    def test_guard_the_round_runs_in_eight_stages_in_the_same_order(self):
        at_once = self.steps(self.lua('client_tick({})', defer=False))
        lua = self.lua('client_tick({})')
        stages = [self.steps(lua)] + pump_all(lua)
        self.assertEqual(len(stages), 8)
        self.assertEqual([name for stage in stages for name in stage], at_once, 'the same steps in the same order')
        expected = {0: 'observe_movement_limits', 1: 'configure_draft_interior_lighting', 2: 'configure_water',
                    3: 'refresh_match_notices', 4: 'update_match_music', 5: 'refresh_rounds_goal',
                    6: 'ctfFlagHud.players', 7: 'refresh_radar_border'}
        for index, name in expected.items():
            self.assertIn(name, stages[index], f'stage {index + 1}')
        self.assertNotIn('score_bar:server_label', stages[0])

    def test_guard_view_settings_stay_first_after_the_game_state(self):
        lua = self.lua('client_tick({})')
        first = self.steps(lua)
        self.assertEqual(first[first.index('state') + 1], 'keep_view_settings')

    def test_guard_view_settings_run_every_round_even_when_the_rest_is_skipped(self):
        lua = self.lua('client_tick({});pc.gone=true;pump();pc.gone=false;client_tick({})')
        self.assertEqual(self.steps(lua).count('keep_view_settings'), 2)

    def test_guard_a_later_stage_skips_when_the_controller_is_gone(self):
        lua = self.lua('client_tick({})')
        pump_all(lua)
        self.assertTrue(lua.eval('postMatchEscapeActive'), 'armed by a whole round')
        lua.execute('steps={};client_tick_global({});pc.gone=true;pump()')
        steps = self.steps(lua)
        self.assertNotIn('score_bar:server_label', steps)
        self.assertNotIn('configure_water', steps)
        self.assertEqual(lua.eval('#queue'), 0)
        self.assertFalse(lua.eval('postMatchEscapeActive'), 'a skipped round disarms the post-match escape')

    def test_guard_a_changing_pawn_never_holds_the_later_stages_back(self):
        lua = self.lua('client_tick({})')
        flips = 0
        while lua.eval('#queue') > 0:
            lua.execute('pawn.bInitialized=not pawn.bInitialized;pump()')
            flips += 1
        steps = self.steps(lua)
        self.assertEqual(flips, 7)
        self.assertIn('refresh_radar_border', steps, 'stage 8 still runs')
        self.assertIn('update_match_music', steps)
        # The pawn-dependent steps follow the pawn as it is at their own stage (not ready at stages 4 and 8).
        self.assertNotIn('thirdPersonSki', steps, 'stage 4 read the pawn again')
        self.assertNotIn('observe_markers', steps, 'stage 8 read the pawn again')

    def test_guard_an_old_round_never_runs_after_a_new_one(self):
        lua = self.lua('client_tick({});client_tick({});pump()')
        self.assertEqual(self.steps(lua).count('configure_water'), 0, 'the old round stops')
        pump_all(lua)
        self.assertEqual(self.steps(lua).count('configure_water'), 1, 'only the newest round goes on')

    def test_guard_a_round_run_at_once_is_whole_and_ends_the_waiting_one(self):
        lua = self.lua('client_tick({});local waiting=tickFrames;tickFrames=nil;client_tick({});tickFrames=waiting')
        self.assertEqual(self.steps(lua).count('refresh_radar_border'), 1, 'all eight stages at once')
        pump_all(lua)
        self.assertEqual(self.steps(lua).count('configure_water'), 1, 'the waiting round never goes on')

    def test_guard_a_round_that_stops_early_still_ends_a_waiting_one(self):
        lua = self.lua("client_tick({});local live=FindAllOf;FindAllOf=function(n) if n=='ValPlayerController' then return {} end return live(n) end;client_tick({});FindAllOf=live")
        pump_all(lua)
        self.assertNotIn('score_bar:server_label', self.steps(lua), 'no stage of the older round after a newer one')
        self.assertNotIn('refresh_radar_border', self.steps(lua))

    def test_guard_post_match_escape_stays_armed_between_stages(self):
        lua = self.lua('client_tick({})')
        pump_all(lua)
        self.assertTrue(lua.eval('postMatchEscapeActive'))
        lua.execute('client_tick_global({})')
        self.assertTrue(lua.eval('postMatchEscapeActive'), 'not dropped while the next round runs')

    def test_guard_no_game_mode_search_with_a_client_game_state(self):
        lua = self.lua('lastJoin=-100;client_tick({})', defer=False)
        self.assertNotIn('TopGameMode_Topaz', list(lua.eval('searches').values()))
        lua = self.lua('lastJoin=-100;gs.HasAuthority=function() return true end;client_tick({})', defer=False)
        self.assertIn('TopGameMode_Topaz', list(lua.eval('searches').values()))


@unittest.skipUnless(LuaRuntime, 'Lua 5.4 test runtime required')
class SharedSearchTests(unittest.TestCase):
    def lua(self):
        lua = LuaRuntime()
        lua.execute(r'''
calls={}
function valid(o) return type(o)=='table' and not o.gone end
kept,keptNames=0,{}
function keep(o) if valid(o) then kept=kept+1;keptNames[o]={name=o.n};return o end end
made={}
function FindAllOf(name) calls[#calls+1]=name
    if name=='Nothing' or name=='TeamState' then return nil end
    local list={{n=name},{n=name..'2'}}
    made[name]=list
    return list end
''' + SEARCH + '\nshared_searches_global=shared_searches\n')
        return lua

    def test_guard_a_round_shares_listed_searches_as_valid_copies(self):
        lua = self.lua()
        lua.execute(r'''
shared_searches_global(function()
    local a=FindAllOf('TargetPoint');local b=FindAllOf('TargetPoint')
    assert(a~=b and a[1]==b[1] and a[2]==b[2] and #b==2,'one search, each caller a copy')
    table.remove(a,1);assert(#FindAllOf('TargetPoint')==2,'a caller cannot change the shared result')
    assert(FindAllOf('TeamState')==nil and FindAllOf('TeamState')==nil,'none found stays nil')
end,true)
made.TargetPoint[1].gone=true
shared_searches_global(function()
    local later=FindAllOf('TargetPoint')
    assert(#later==1 and later[1].n=='TargetPoint2','a later stage of the round gets only what is still valid')
    made.TargetPoint[2].gone=true
    assert(FindAllOf('TargetPoint')==nil,'nothing valid left reads as none found')
end)''')
        self.assertEqual(list(lua.eval('calls').values()), ['TargetPoint', 'TeamState'])
        self.assertEqual(lua.eval('kept'), 2, 'each shared object is kept, so a reused slot reads as gone')

    def test_guard_a_new_round_searches_again(self):
        lua = self.lua()
        lua.execute(r'''
shared_searches_global(function() FindAllOf('TargetPoint') end,true)
shared_searches_global(function() FindAllOf('TargetPoint') end)
shared_searches_global(function() FindAllOf('TargetPoint') end,true)''')
        self.assertEqual(len(lua.eval('calls')), 2)

    def test_guard_only_listed_classes_and_only_inside_a_stage(self):
        lua = self.lua()
        lua.execute(r'''
shared_searches_global(function() FindAllOf('TargetPoint') end,true)
FindAllOf('TargetPoint');FindAllOf('TargetPoint')
shared_searches_global(function() FindAllOf('AudioComponent');FindAllOf('AudioComponent');FindAllOf('TopFlagStand');FindAllOf('TopFlagStand') end)
FindAllOf('TargetPoint')''')
        self.assertEqual(len(lua.eval('calls')), 8)

    def test_guard_an_error_in_a_stage_still_ends_the_sharing(self):
        lua = self.lua()
        lua.execute(r'''
local ok=pcall(shared_searches_global,function() FindAllOf('TargetPoint');error('boom') end,true)
assert(not ok)
FindAllOf('TargetPoint')''')
        self.assertEqual(len(lua.eval('calls')), 2)

    def test_the_client_never_shares_classes_it_creates(self):
        listed = SEARCH[SEARCH.index('local SHARED_SEARCHES={'):SEARCH.index('}\n')]
        for name in ('TopFlagStand', 'BP_MinimapCapture_C', 'AudioComponent', 'StaticMeshActor', 'Actor',
                     'BP_Deployed_ForceField_C', 'ValProjectile', 'ValCharacter'):
            self.assertNotIn(name + '=', listed)


# The real schedule() with a fake timer: each round's later stages wait on 15 ms delays.
SCHEDULE_HARNESS = r'''
timers={}
function ExecuteInGameThreadWithDelay(ms,fn) timers[#timers+1]={ms=ms,fn=fn};return #timers end
function fire(ms)
    for i,t in ipairs(timers) do if t.ms==ms and t.fn then local fn=t.fn;t.fn=nil;fn();return true end end
    return false
end
local stopped,nextHandle,vehicleExit=false,nil,nil
reports={}
local function report(line) reports[#reports+1]=line end
local function update_match_music() end
local function scope() return {} end
local function shared_searches(stage,fresh) stage() end
local tickFrames,tickRound,stagesWaiting,stageQueuedAt=nil,0,0,0
local stagesLostReported,catchUpReported=false,false
local STAGE_GAP_MS=15
clock=1000
os.time=function() return clock end
rounds={}
local function client_tick()
    local deferred=tickFrames~=nil
    rounds[#rounds+1]=deferred and 'staged' or 'at once'
    local next_frame=tickFrames or function(stage) return stage() end
    return next_frame(function() rounds[#rounds+1]='stage 2' end)
end
'''


@unittest.skipUnless(LuaRuntime, 'Lua 5.4 test runtime required')
class ScheduleTests(unittest.TestCase):
    def test_guard_a_round_runs_at_once_while_stages_of_the_last_one_wait(self):
        lua = LuaRuntime()
        lua.execute(SCHEDULE_HARNESS + SCHEDULE + r'''
schedule()
assert(fire(1000))           -- round 1: stage 1 now, stage 2 waits 15 ms
assert(fire(1000))           -- round 2 before round 1's stage 2: runs whole at once
assert(fire(15))             -- round 1's stage 2 still fires
assert(fire(1000))           -- round 3: nothing waits, staged again
assert(fire(15))
''')
        self.assertEqual(list(lua.eval('rounds').values()),
                         ['staged', 'at once', 'stage 2', 'stage 2', 'staged', 'stage 2'])
        self.assertEqual(list(lua.eval('reports').values()), ['CLIENT_TICK_CATCH_UP'], 'named once')

    def test_guard_a_stage_that_never_fires_does_not_hold_rounds_at_once(self):
        lua = LuaRuntime()
        lua.execute(SCHEDULE_HARNESS + SCHEDULE + r'''
schedule()
assert(fire(1000))           -- round 1 queues its stage 2, which is then dropped and never fires
clock=clock+1;assert(fire(1000)) -- 1 s later the stage still counts: this round runs at once
clock=clock+2;assert(fire(1000)) -- 3 s after it was queued it counts as gone: staged again
''')
        self.assertEqual(list(lua.eval('rounds').values()), ['staged', 'at once', 'stage 2', 'staged'])
        self.assertEqual(list(lua.eval('reports').values()), ['CLIENT_TICK_CATCH_UP', 'CLIENT_TICK_STAGES_LOST|count=1'])

    def test_guard_a_stage_error_stops_the_runtime(self):
        lua = LuaRuntime()
        lua.execute(SCHEDULE_HARNESS.replace("rounds[#rounds+1]='stage 2'", "error('stage failed')") + SCHEDULE + r'''
schedule();assert(fire(1000));assert(fire(15))
fire(1000)
assert(#rounds==1,'no round after a stage error')
assert(reports[1]:find('RUNTIME_ERROR|',1,true) and reports[1]:find('stage failed',1,true))
''')

    def test_guard_the_schedule_wiring(self):
        self.assertIn('local queued=pcall(ExecuteInGameThreadWithDelay,STAGE_GAP_MS,function()', SCHEDULE)
        self.assertIn('if not queued then return stage() end', SCHEDULE)
        self.assertIn('tickFrames=stagesWaiting==0 and next_stage or nil\n'
                      '            shared_searches(function() client_tick(scope()) end,true)', SCHEDULE)
        self.assertIn('stagesWaiting,stageQueuedAt=stagesWaiting+1,os.time()', SCHEDULE)


class MusicPauseTests(unittest.TestCase):
    def test_guard_the_music_pause_asks_is_playing_first(self):
        start = SOURCE.index('local function pause_retail(keep, fading)')
        body = SOURCE[start:SOURCE.index('\n    end\n', start)]  # the whole function (music-pause-scan grew it)
        self.assertIn('if valid(component) and component:IsPlaying()\n', body)


if __name__ == '__main__':
    unittest.main()
