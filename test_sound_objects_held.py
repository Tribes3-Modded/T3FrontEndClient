"""Kept sound objects are checked by full name before every use (T3FrontEndClient#922, T3BackEndServer#1248).

Each guard spawns a sound, lets its slot come back as another object (same Lua table, other full name), and checks the
player never calls that object again. Each undo proof runs the same guard with the name check removed."""
import json
from pathlib import Path
import tempfile
import unittest

try:
    from lupa.lua54 import LuaRuntime
except ImportError:  # pragma: no cover - CI installs lupa
    LuaRuntime = None

# pack-asset-in-memory (T3FrontEndClient#1188): the community loader looks in memory first. These tests follow the
# first load of each music asset, so nothing of ours is in memory yet; other paths keep the test's own answer.
NOT_IN_MEMORY = (
    "local StaticFindObject=(function(base) return function(path)\n"
    " if type(path)=='string' and path:find('^/Game/Community/') then return nil end\n"
    " if base then return base(path) end\n"
    "end end)(StaticFindObject)\n"
)

ROOT = Path(__file__).parent
WATER = (ROOT / 'lua' / 'damnation_water.lua').read_text(encoding='utf-8')
HELPER = WATER[WATER.index('local function held_objects'):WATER.index('local function pack_ambience')]
NAME_CHECK = 'valid(k.o) and full_name(k.o)==k.name'
UNDONE = HELPER.replace(NAME_CHECK, 'valid(k.o)')


def slice_of(start, end):
    return WATER[WATER.index(start):WATER.index(end)]


AMBIENCE = slice_of('local function pack_ambience', '-- FIX(pack-cue-graph-player)')
EMITTERS = slice_of('-- FIX(pack-cue-graph-player)', 'local function map_zone_player')
LOOPS = slice_of('local function underwater_loops', 'local function underwater_room')
ROOM = slice_of('local function underwater_room', 'local function factory(env)')

FAKES = r'''
spawned={}
local function component(asset)
    local c={asset=asset,playing=true,calls=0,name='AudioComponent '..(#spawned+1)}
    function c:Stop() self.calls=self.calls+1;self.playing=false end
    function c:IsPlaying() self.calls=self.calls+1;return self.playing end
    function c:SetVolumeMultiplier(value) self.calls=self.calls+1;self.volume=value end
    function c:GetFullName() return self.name end
    spawned[#spawned+1]=c
    return c
end
game={}
function game:SpawnSoundAtLocation(_,asset) return component(asset) end
function game:SpawnSound2D(_,asset) return component(asset) end
function game:SpawnSoundAttached(asset) return component(asset) end
function StaticFindObject() return game end
function FName(text) return text end
world={GetAddress=function() return 1 end}
now=0
gs={r_GameplayPhaseInfo={Phase={TagName={ToString=function() return 'GamePhase.GameplayStartPhase' end}}}}
function gs:GetWorld() return world end
function gs:HasMatchEnded() return false end
function gs:GetServerWorldTimeSeconds() return now end
function gs:GetFullName() return 'GameState /Game/Test.Test:PersistentLevel.GameState' end
pc={PlayerCameraManager={GetCameraLocation=function() return {X=0,Y=0,Z=0} end}}
function pc:GetWorld() return world end
env={valid=function(o) return type(o)=='table' end,report=function() end,signature=function() end}
function reuse(c) c.name='SomethingElse 9';c.calls=0 end
'''


@unittest.skipUnless(LuaRuntime, 'Lua 5.4 test runtime required')
class HeldSoundObjectTests(unittest.TestCase):
    def run_lua(self, code, body, helper=HELPER):
        lua = LuaRuntime()
        lua.execute(FAKES + helper + code + body)
        return lua.globals()

    # The emitters of a map's sounds.json.
    EMITTER_BODY = r'''
    local tick=map_sound_player(env,function(asset) return asset end)
    local map={map_sounds={{id='wind',choices={{asset='wind.wav',weight=1,volume=1,pitch=1}},volume={1,1},
        pitch={1,1},x=0,y=0,z=0,inner=100,outer=1000,mode='continuous'}}}
    tick(gs,pc,map)
    first=spawned[1];reuse(first)
    for i=1,4 do now=now+0.25;tick(gs,pc,map) end
    reused_calls,count=first.calls,#spawned
    '''

    def test_guard_map_sound_emitters_never_call_a_reused_slot(self):
        g = self.run_lua(EMITTERS, self.EMITTER_BODY)
        self.assertEqual(g.reused_calls, 0)
        self.assertEqual(g.count, 2)  # the sound starts again on a new component

    def test_undo_proof_map_sound_emitters(self):
        self.assertGreater(self.run_lua(EMITTERS, self.EMITTER_BODY, UNDONE).reused_calls, 0)

    # The pack's ambient sounds.
    AMBIENCE_BODY = r'''
    local tick=pack_ambience(env,function(asset) return asset end)
    local row={ambient_sounds={{choices={{asset='Birds',weight=1}},x=0,y=0,z=0,radius=100,inner=0}}}
    tick(gs,pc,row)
    first=spawned[1];reuse(first)
    for i=1,4 do now=now+0.25;tick(gs,pc,row) end
    reused_calls=first.calls
    '''

    def test_guard_pack_ambience_never_calls_a_reused_slot(self):
        g = self.run_lua(AMBIENCE, self.AMBIENCE_BODY)
        self.assertEqual(g.reused_calls, 0)

    def test_undo_proof_pack_ambience(self):
        self.assertGreater(self.run_lua(AMBIENCE, self.AMBIENCE_BODY, UNDONE).reused_calls, 0)

    # A swimmer's underwater jet loop.
    LOOPS_BODY = r'''
    local update=underwater_loops(env,function(asset) return asset end,{{asset='jet.wav'}})
    local pawn={CharacterMovement={bIsJetpackActive=true}}
    function pawn:GetHealth() return 100 end
    function pawn:GetVelocity() return {X=0,Y=0,Z=0} end
    local lake={water=true,zmin=-1000,z=1000,xmin=-1000,xmax=1000,ymin=-1000,ymax=1000}
    local players={[1]={position={X=0,Y=0,Z=0},top=0,pawn=pawn,capsule={}}}
    update(game,gs,pc,{lake},players,0)
    first=spawned[1];reuse(first)
    for i=1,4 do update(game,gs,pc,{lake},players,i) end
    reused_calls,count=first.calls,#spawned
    '''

    def test_guard_underwater_loops_never_call_a_reused_slot(self):
        g = self.run_lua(LOOPS, self.LOOPS_BODY)
        self.assertEqual(g.reused_calls, 0)
        self.assertEqual(g.count, 2)

    def test_undo_proof_underwater_loops(self):
        self.assertGreater(self.run_lua(LOOPS, self.LOOPS_BODY, UNDONE).reused_calls, 0)

    # Damnation's underwater reverb.
    ROOM_BODY = r'''
    built,active={},{}
    function StaticConstructObject(class,outer) local e={outer=outer};built[#built+1]=e;return e end
    function game:ActivateReverbEffect(context,effect,tag,priority,volume,fade)
        active[tag]={effect=effect,priority=priority,volume=volume,fade=fade};calls=(calls or 0)+1
    end
    function game:DeactivateReverbEffect(context,tag) active[tag]=nil;calls=(calls or 0)+1 end
    local lake={water=true,zmin=-1000,z=1000,xmin=-1000,xmax=1000,ymin=-1000,ymax=1000}
    local room=underwater_room(env,gs,{lake})
    local camera_z=0
    pc.PlayerCameraManager={GetCameraLocation=function() return {X=0,Y=0,Z=camera_z} end}
    room(pc);first=active.PhoenixT2Water
    camera_z=5000;room(pc);after_leave=active.PhoenixT2Water
    camera_z=0;room(pc);second=active.PhoenixT2Water
    '''

    def test_guard_the_underwater_reverb_is_built_fresh_and_keeps_todays_numbers(self):
        g = self.run_lua(ROOM, self.ROOM_BODY + r'''
        same_effect=first.effect==second.effect
        effect=second.effect
        ''')
        self.assertIsNotNone(g.first)
        self.assertIsNone(g.after_leave)
        self.assertFalse(g.same_effect)  # nothing kept between entries
        self.assertEqual(len(g.built), 2)
        self.assertEqual((g.second.priority, g.second.volume, g.second.fade), (1, 0.6, 0.15))
        # Today's sound: the EFX UNDERWATER fields the Starter has always set.
        expected = {'Density': 0.3645, 'Diffusion': 1, 'Gain': 0.3162, 'GainHF': 0.01, 'DecayTime': 1.49,
                    'DecayHFRatio': 0.1, 'ReflectionsGain': 0.5963, 'ReflectionsDelay': 0.007, 'LateGain': 7.0795,
                    'LateDelay': 0.011, 'AirAbsorptionGainHF': 0.9943}
        self.assertEqual({name: g.effect[name] for name in expected}, expected)

    ROOM_GONE = r'''
    gs.GetFullName=function() return 'SomethingElse 9' end;calls=0
    camera_z=5000;room(pc);camera_z=0;room(pc)
    gone_calls=calls
    '''

    def test_guard_the_underwater_reverb_never_uses_a_game_state_that_is_gone(self):
        g = self.run_lua(ROOM, self.ROOM_BODY + self.ROOM_GONE)
        self.assertEqual(g.gone_calls, 0)

    def test_undo_proof_the_underwater_reverb(self):
        g = self.run_lua(ROOM, self.ROOM_BODY + self.ROOM_GONE, UNDONE)
        self.assertGreater(g.gone_calls, 0)


@unittest.skipUnless(LuaRuntime, 'Lua 5.4 test runtime required')
class HeldMusicObjectTests(unittest.TestCase):
    """FIX(music-objects-held): the match music's state player and its kept components."""

    def start(self, undo=False):
        from test_map_music import PLAYBACK
        from test_ta_music_cues import CUE_PRELUDE
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        config = Path(temp.name) / 'audio.ini'
        config.write_text('SavedSettingsConfig=("MusicSoundVolume","0.5"),("MasterSoundVolume","0.25")\n')
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        loader = NOT_IN_MEMORY + source[source.index('-- FIX(pack-asset-in-memory)'):source.index('-- FIX(client-scope-once)')]
        begin = source.index('local update_match_music=(function()')
        body = source[begin:source.index('local shieldWallPreviewChecked', begin)]
        body = body.replace('@@MAP_SOUNDTRACK@@', 'nil').replace('@@MUSIC_SETTINGS@@', json.dumps(config.as_posix()))
        playback = PLAYBACK
        if undo:
            fixed = 'valid(k.o) and object_name(k.o)==k.name'
            self.assertIn(fixed, playback)
            playback = playback.replace(fixed, 'valid(k.o)')
        lua = LuaRuntime()
        tick = lua.execute(playback + CUE_PRELUDE + loader + body + 'return update_match_music')
        g = lua.globals()
        return (lambda: tick(g.pc, g.gs)), g

    def reused_cue(self, undo=False):
        step, g = self.start(undo)
        step()
        first = g.playing[1]
        first.full_name, first.gain = 'SomethingElse 9', -1
        step()
        return first, g

    def test_guard_a_music_cue_never_calls_a_reused_slot(self):
        first, g = self.reused_cue()
        self.assertEqual(first.gain, -1)  # never given a volume again
        self.assertTrue(first.active)  # nor stopped
        self.assertEqual(len(g.playing), 2)  # the state's track starts again on a new component

    def test_undo_proof_the_music_cue(self):
        first, _ = self.reused_cue(undo=True)
        self.assertNotEqual(first.gain, -1)

    def reused_world(self, undo=False):
        step, g = self.start(undo)
        step()
        first = g.playing[1]
        g.pc.GetWorld(g.pc).full_name = 'World Elsewhere'  # the world's slot now holds another world
        step()
        return first, g

    def test_guard_a_reused_world_slot_counts_as_a_new_world(self):
        first, _ = self.reused_world()
        self.assertFalse(first.active)  # the old world's music is stopped

    def test_undo_proof_the_music_world(self):
        first, _ = self.reused_world(undo=True)
        self.assertTrue(first.active)

    def reused_paused(self, undo=False):
        step, g = self.start(undo)
        step()
        stock = g.stock
        self.assertTrue(stock.paused)  # the game's own music pauses under the map's track
        stock.full_name, stock.paused = 'AudioComponent Another', False  # its slot is another playing component
        step()
        return stock

    def test_guard_a_reused_paused_slot_is_paused_again(self):
        self.assertTrue(self.reused_paused().paused)

    def test_undo_proof_the_paused_slot(self):
        self.assertFalse(self.reused_paused(undo=True).paused)


if __name__ == '__main__':
    unittest.main()
