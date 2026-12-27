"""TA map music (music_cues, T3BackEndServer#657): each state's cue from the MUS pack, played as TrMusicManager does."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from lupa.lua54 import LuaRuntime

from client_entry import music_event_sound, packaged_sounds, write_map_definitions
from community_maps import MapDefinition
from test_map_music import PLAYBACK

ROOT = Path(__file__).resolve().parent
MAP = MapDefinition('KatabaticTA2026', 'Katabatic', 'KatabaticTA', 'Arena_KatabaticTA_P')
FOLDER = '/Game/Community/SoundPacks/TA/MUS/'
LOW = 'AUD_MUS_Level_Katabatic.Level.A_CUE_Mus_Level_Low'
FLAG = 'AUD_MUS_Level_Katabatic.Level.A_CUE_Mus_Level_Flag'


def looping(asset):
    return {'kind': 'looping', 'children': [{'kind': 'wave', 'asset': FOLDER + asset}]}


def modulated(asset, volume, pitch=(1.0, 1.0)):
    return {'kind': 'looping', 'children': [{'kind': 'modulator', 'properties': {
        'VolumeMin': volume, 'VolumeMax': volume, 'PitchMin': pitch[0], 'PitchMax': pitch[1]},
        'children': [{'kind': 'wave', 'asset': FOLDER + asset}]}]}


def event(event_id, graph, volume):
    return {'id': event_id, 'category': 'mus', 'properties': {'VolumeMultiplier': volume}, 'graph': graph}


class MusicEventTests(unittest.TestCase):
    """Guards for FIX(ta-music-cue-gains): the cue's own mix comes with each music event."""

    def test_guard_a_looping_cue_keeps_its_volume_multiplier(self):
        sound = music_event_sound(event(LOW, looping('SW_MUS_Katabatic_Low'), 0.6))
        self.assertEqual(sound, {'asset': FOLDER + 'SW_MUS_Katabatic_Low.SW_MUS_Katabatic_Low', 'gain': 0.6})

    def test_guard_flag_music_keeps_each_choices_fixed_modulator(self):
        graph = {'kind': 'random', 'properties': {'Weights': [1.0, 1.0]},
                 'children': [modulated('SW_MUS_Flag_01', 1.5), looping('SW_MUS_Flag_03')]}
        sound = music_event_sound(event(FLAG, graph, 0.5))
        self.assertEqual(sound['gain'], 0.5)
        self.assertEqual([(c['asset'].rsplit('.', 1)[1], c['gain']) for c in sound['choices']],
                         [('SW_MUS_Flag_01', 1.5), ('SW_MUS_Flag_03', 1.0)])

    def test_a_modulator_that_varies_is_left_to_the_older_reader(self):
        self.assertIsNone(music_event_sound(event(FLAG, modulated('SW_MUS_Flag_01', 1.5, (0.9, 1.1)), 0.5)))
        varying = modulated('SW_MUS_Flag_01', 1.5)
        varying['children'][0]['properties']['VolumeMin'] = 1.0
        self.assertIsNone(music_event_sound(event(FLAG, varying, 0.5)))


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / 'lua').mkdir()
        self.run = self.root / 'run'
        self.run.mkdir()
        shutil.copyfile(ROOT / 'lua/community_maps.lua', self.root / 'lua/community_maps.lua')

    def row(self, name, raw):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return {'path': name, 'bytes': len(raw), 'sha256': sha256(raw).hexdigest()}

    def fresh_run(self):
        self.run = Path(tempfile.mkdtemp(dir=self.root))

    def definitions(self, cues, **pack_fields):
        world = f'{MAP.package}.{MAP.level}:'
        objectives = (f'return {{format=1,map_id="{MAP.id}",package="{MAP.package}",world="{world}",'
                      f'sound_set="TA",music_cues={cues}}}')
        flag = {'kind': 'random', 'properties': {'Weights': [1.0, 1.0]},
                'children': [modulated('SW_MUS_Flag_01', 1.5), looping('SW_MUS_Flag_03')]}
        pack = {'format': 1, 'kind': 'pack', 'set': 'TA', 'pack': 'TA-MUS', 'pack_type': 'MUS',
                'events': [event(LOW, looping('SW_MUS_Katabatic_Low'), 0.6), event(FLAG, flag, 0.5)], **pack_fields}
        files = [self.row(f'lua/{MAP.id}/objectives.lua', objectives.encode()),
                 self.row('sound-packs/TA-MUS/pack.json', json.dumps(pack).encode())]
        path = write_map_definitions(self.root, self.run, {MAP.id: MAP}, MAP, {'files': files})
        printed = []
        lua = LuaRuntime()
        lua.globals().print = lambda *parts: printed.append(' '.join(map(str, parts)))
        return lua.execute(path.read_text(encoding='utf-8'))[MAP.id], printed

    def test_each_state_resolves_to_its_pack_cue_with_its_gains(self):
        row, said = self.definitions(f'{{battle={{low="{LOW}"}},flag="{FLAG}"}}')
        low = row.music_cue_sounds['battle.low'][1]
        self.assertEqual(low.asset, FOLDER + 'SW_MUS_Katabatic_Low.SW_MUS_Katabatic_Low')
        self.assertAlmostEqual(low.volume, 0.6)
        flag = row.music_cue_sounds.flag
        self.assertEqual([round(flag[i].volume, 3) for i in (1, 2)], [0.75, 0.5])
        self.assertFalse(any('MUSIC_CUES' in line for line in said), said)

    def test_guard_the_packs_track_volume_scales_every_music_state(self):
        # T3FrontEndClient#948: TA plays every track at TrMusicManager.m_fMusicVolume (0.4), from the TA-MUS pack.
        mix = {'track_volume': 0.4000000059604645, 'stinger_volume': 1.100000023841858,
               'source': 'TribesGame.u Default__TrMusicManager'}
        row, _ = self.definitions(f'{{battle={{low="{LOW}"}},flag="{FLAG}"}}', music_mix=mix)
        self.assertAlmostEqual(row.music_cue_sounds['battle.low'][1].volume, 0.6 * 0.4)
        self.assertEqual([round(row.music_cue_sounds.flag[i].volume, 3) for i in (1, 2)], [0.3, 0.2])

    def test_guard_without_a_music_mix_the_gain_is_exactly_todays(self):
        # T3FrontEndClient#948: T2, T3 and older packs carry no music_mix; a malformed one is ignored the same way.
        for fields in ({}, {'music_mix': {'track_volume': 0.4}}, {'music_mix': {'track_volume': 0,
                       'stinger_volume': 1.1}}, {'music_mix': {'track_volume': 5, 'stinger_volume': 1.1}},
                       {'music_mix': {'track_volume': True, 'stinger_volume': 1.1}}):
            self.fresh_run()
            row, _ = self.definitions(f'{{battle={{low="{LOW}"}},flag="{FLAG}"}}', **fields)
            self.assertEqual(row.music_cue_sounds['battle.low'][1].volume, 0.6, fields)
            self.assertEqual([row.music_cue_sounds.flag[i].volume for i in (1, 2)], [0.75, 0.5], fields)

    def test_guard_a_packs_match_track_takes_its_track_volume(self):
        # T3FrontEndClient#948: a map without music_cues plays the pack's music.match; TA scales that track too.
        pack = {'format': 1, 'kind': 'pack', 'set': 'TA', 'pack': 'TA-MUS', 'pack_type': 'MUS',
                'bindings': {'music.match': {'asset': FOLDER + 'SW_MUS_Match.SW_MUS_Match'}}}
        volumes = []
        for mix in (None, {'track_volume': 0.4, 'stinger_volume': 1.1}):
            self.fresh_run()
            fields = dict(pack, music_mix=mix) if mix else pack
            row = self.row('sound-packs/TA-MUS/pack.json', json.dumps(fields).encode())
            sounds = packaged_sounds(self.root, {row['path']: row}, row['path'], 'pack', sound_set='TA',
                                     pack_type='MUS')
            self.assertEqual(sounds.get('music_mix'), mix and {'track_volume': 0.4, 'stinger_volume': 1.1})
            objectives = (f'return {{format=1,map_id="{MAP.id}",package="{MAP.package}",'
                          f'world="{MAP.package}.{MAP.level}:",sound_set="TA"}}')
            files = [self.row(f'lua/{MAP.id}/objectives.lua', objectives.encode()), row]
            path = write_map_definitions(self.root, self.run, {MAP.id: MAP}, MAP, {'files': files})
            candidates = LuaRuntime().execute(path.read_text(encoding='utf-8'))[MAP.id].music_candidates
            volumes.append(candidates[1].volume)
        self.assertEqual(volumes, [1, 0.4])

    def test_guard_cue_gains_reach_only_the_state_player(self):
        # Review of 7546e7f: a music.match binding on a modulated cue must not start resolving through the gains.
        flag = {'kind': 'random', 'properties': {'Weights': [1.0, 1.0]},
                'children': [modulated('SW_MUS_Flag_01', 1.5), looping('SW_MUS_Flag_03')]}
        pack = {'format': 1, 'kind': 'pack', 'set': 'TA', 'pack': 'TA-MUS', 'pack_type': 'MUS',
                'events': [event(FLAG, flag, 0.5)], 'bindings': {'music.match': {'event': FLAG}}}
        row = self.row('sound-packs/TA-MUS/pack.json', json.dumps(pack).encode())
        sounds = packaged_sounds(self.root, {row['path']: row}, row['path'], 'pack', sound_set='TA', pack_type='MUS')
        self.assertNotIn(FLAG, sounds['events'])
        self.assertNotIn('music.match', sounds['bindings'])
        cue = sounds['cue_events'][FLAG]
        self.assertAlmostEqual(cue['gain'], 0.5)
        self.assertEqual([round(choice['gain'], 3) for choice in cue['choices']], [1.5, 1.0])

    def test_a_cue_the_pack_lacks_is_named_and_the_rest_still_play(self):
        row, said = self.definitions(f'{{battle={{low="{LOW}",high="AUD_MUS_Missing.A_CUE_High"}}}}')
        self.assertIsNotNone(row.music_cue_sounds['battle.low'])
        self.assertIsNone(row.music_cue_sounds['battle.high'])
        self.assertIn(f'MUSIC_CUES_MISSING|map={MAP.id}|cues=AUD_MUS_Missing.A_CUE_High', said)


CUE_PRELUDE = r'''
local scores={1,0}
gs.r_ScoreToWin=10
gs.r_CurrentTeamScores={ForEach=function(self,f)
 for team,score in ipairs(scores) do f(nil,{get=function() return {TeamNum=team,Score=score} end}) end
end}
function set_scores(own,other) scores={own,other} end
pc.PlayerState={r_TeamId=1,r_bDead=false}
function set_dead(value) pc.PlayerState.r_bDead=value end
local rounds_won
function set_rounds(one,two) rounds_won={one,two} end
local function read_rounds_goal()
 if rounds_won then return 3,rounds_won[1],rounds_won[2],3,false end
 return nil
end
local flags={}
function carry_flag(value)
 pc.Pawn=object(40)
 flags=value and {{GetWorld=function() return world end,GetAddress=function() return 41 end,
  GetHeldBy=function() return {bReturned=false,Holder=pc.Pawn} end}} or {}
end
for _,name in ipairs({'Low','High','Flag','Death','Win'}) do
 local path='/Game/Community/Test/'..name..'.'..name
 sounds[path]=wave(path,bus)
end
local test=mapDefinitions.test
test.music_route,test.music_candidates=nil,nil
test.music_cues={intensity={by='goal_fraction',score='own',medium=0.3333,high=0.6666},fade_s={out=1,['in']=0.2,flag=0}}
test.music_cue_sounds={
 ['battle.low']={{asset='/Game/Community/Test/Low.Low',weight=1,volume=0.6}},
 ['battle.high']={{asset='/Game/Community/Test/High.High',weight=1,volume=0.4}},
 flag={{asset='/Game/Community/Test/Flag.Flag',weight=1,volume=0.75}},
 death={{asset='/Game/Community/Test/Death.Death',weight=1,volume=1}},
 won={{asset='/Game/Community/Test/Win.Win',weight=1,volume=1.25}},
}
function set_medium(value) test.music_cues.intensity.medium=value end
function drop_cues() test.music_cue_sounds,test.music_cues=nil,nil end
-- Review of 7546e7f: SpawnSound2D works only once bound, and every component the script made is visible.
local bound={}
local function signature(path) bound[path]=true end
local spawn=statics.SpawnSound2D
function statics:SpawnSound2D(...)
 assert(bound['/Script/Engine.GameplayStatics:SpawnSound2D'],'unbound SpawnSound2D')
 local made=spawn(self,...)
 function made:FadeIn(duration) self.faded_in=duration end
 function made:FadeOut(duration) self.fading_out=duration end
 return made
end
function report_lines() return reports end
local function FindAllOf(name)
 if name=='TopPickup_Flag' then return flags end
 local all={stock,effect}
 for _,made in ipairs(playing) do all[#all+1]=made end
 return all
end
'''


class PlaybackTests(unittest.TestCase):
    """Guards for FIX(ta-music-cues-play): the map's own states, switched by its own rule."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        config = Path(temp.name) / 'audio.ini'
        config.write_text('SavedSettingsConfig=("MusicSoundVolume","0.5"),("MasterSoundVolume","0.25")\n')
        self.config = config
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        loader = source[source.index('local function load_community_asset'):source.index('local function scope()')]
        start = source.index('local update_match_music=(function()')
        body = source[start:source.index('local shieldWallPreviewChecked', start)]
        body = body.replace('@@MAP_SOUNDTRACK@@', 'nil').replace('@@MUSIC_SETTINGS@@', json.dumps(config.as_posix()))
        lua = LuaRuntime()
        self.tick = lua.execute(PLAYBACK + CUE_PRELUDE + loader + body + 'return update_match_music')
        self.env = lua.globals()

    def step(self):
        self.tick(self.env.pc, self.env.gs)
        playing = [c for c in self.env.playing.values() if c.active and not c.fading_out]
        return playing[-1] if playing else None

    def name(self, component):
        return component.Sound.GetFullName(component.Sound).rsplit('.', 1)[1]

    def test_guard_battle_level_follows_the_maps_own_goal_fraction(self):
        low = self.step()
        self.assertEqual(self.name(low), 'Low')
        self.assertAlmostEqual(low.gain, 0.5 * 0.6)  # the player's music volume times the cue's own gain
        self.assertTrue(self.env.stock.paused)
        self.env.set_scores(7, 0)
        high = self.step()
        self.assertEqual(self.name(high), 'High')
        self.assertEqual(low.fading_out, 1)  # the map's own fade_s.out
        self.assertFalse(low.paused)  # review of 7546e7f: the fading track is heard, not paused
        self.assertTrue(self.env.stock.paused)
        self.env.set_scores(5, 0)  # medium, which this map leaves out: the next lower state it has
        self.assertEqual(self.name(self.step()), 'Low')
        self.env.set_medium(0.4)
        self.env.set_scores(3, 0)  # 0.3 is under the map's own medium
        self.assertEqual(self.name(self.step()), 'Low')

    def test_guard_flag_death_and_result_take_over_in_tas_order(self):
        self.step()
        self.env.carry_flag(True)
        self.assertEqual(self.name(self.step()), 'Flag')
        self.env.set_dead(True)
        death = self.step()
        self.assertEqual(self.name(death), 'Death')
        death.active = False  # the dirge ended: it is not started again
        self.assertIsNone(self.step())
        self.env.set_dead(False)
        self.env.carry_flag(False)
        self.assertEqual(self.name(self.step()), 'Low')
        self.env.set_scores(6, 2)
        self.env.end_match(True)
        won = self.step()
        self.assertEqual(self.name(won), 'Win')
        won.active = False
        self.assertIsNone(self.step())

    def test_guard_a_cue_map_alone_binds_the_native_calls(self):
        # Review of 7546e7f: with no map track played earlier, the state player binds SpawnSound2D itself.
        self.assertEqual(self.name(self.step()), 'Low')
        self.assertFalse(any('UNAVAILABLE' in line for line in self.env.report_lines().values()),
                         list(self.env.report_lines().values()))

    def test_guard_the_bus_is_unmuted_on_a_later_map_without_cues_or_saved_level(self):
        self.step()
        self.env.set_scores(3, 3)
        self.env.end_match(True)
        self.step()
        self.assertEqual(self.env.mute_level(), 0)
        self.config.unlink()  # no saved music level, no soundtrack
        self.env.drop_cues()
        self.env.end_match(False)
        self.env.replace_world()
        self.step()
        self.assertEqual(self.env.mute_level(), 1)

    def test_retry_waits_on_the_wall_clock(self):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn('sync_cues(pc,gs,cueRow,gain,phase,ended,now)', source)
        self.assertNotIn('sync_cues(pc,gs,cueRow,gain,phase,ended,os.clock())', source)

    def test_arena_result_is_rounds_won_not_respawns_left(self):
        self.step()
        self.env.set_rounds(2, 1)
        self.env.set_scores(1, 5)  # respawns left in the last round
        self.env.end_match(True)
        self.assertEqual(self.name(self.step()), 'Win')

    def test_a_tie_plays_no_result_and_keeps_the_retail_music_muted(self):
        self.step()
        self.env.set_scores(3, 3)
        self.env.end_match(True)
        self.assertIsNone(self.step())
        self.assertEqual(self.env.mute_level(), 0)


if __name__ == '__main__':
    unittest.main()
