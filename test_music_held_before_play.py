"""FIX(music-held-before-play) T3FrontEndClient#1188: a map's music states and stingers are loaded one file a round
before play and held for the match, so a flag play or a death loads nothing at that moment."""
import json
from pathlib import Path
import tempfile
import unittest

from lupa.lua54 import LuaRuntime

from test_map_music import PLAYBACK
from test_ta_music_cues import CUE_PRELUDE

ROOT = Path(__file__).resolve().parent
STEP = '            hold_music_step(gs,cueRow,stingerRow,gain<=0 or (master~=nil and master<=0))  -- music-held-before-play\n'
RELEASE = '            release_held_music()\n'
PRELOAD = '            lateLoadPreload=true -- pack-asset-in-memory marks a late load of ours as |preload\n'

# The engine's memory as the loader sees it: a loaded wave stays findable until a collection, and a collection keeps
# only the waves something still holds (a holder's or a playing component's Sound).
MEMORY = r'''
EObjectFlags={RF_NeedLoad=0x400,RF_NeedPostLoad=0x1000,RF_NeedPostLoadSubobjects=0x2000}
EInternalObjectFlags={AsyncLoading=0x100000}
loads=0
local memory={}
preloadLoads,playLoads=0,0
local LoadAsset=(function(base) return function(path)
 loads=loads+1
 if lateLoadPreload then preloadLoads=preloadLoads+1 else playLoads=playLoads+1 end
 local asset,registered=base(path)
 if asset then memory[path]=asset end
 return asset,registered
end end)(LoadAsset)
local StaticFindObject=(function(base) return function(path)
 if type(path)=='string' and path:find('^/Game/Community/') then return memory[path] end
 if base then return base(path) end
end end)(StaticFindObject)
function collect()
 local kept={}
 for _,h in ipairs(holders) do if not h.destroyed and h.Sound then kept[h.Sound]=true end end
 for _,c in pairs(playing) do if c.active and c.Sound then kept[c.Sound]=true end end
 for path,asset in pairs(memory) do if not kept[asset] then memory[path]=nil end end
end
'''


def client():
    return (ROOT / 'lua/client.lua').read_text(encoding='utf-8')


class MusicHeldBeforePlayTests(unittest.TestCase):
    def start(self, source=None, music='0.5', master='0.25'):
        source = source or client()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        config = Path(temp.name) / 'audio.ini'
        self.config = config
        self.set_levels(music, master)
        loader = source[source.index('-- FIX(pack-asset-in-memory)'):source.index('-- FIX(client-scope-once)')]
        begin = source.index('local update_match_music=(function()')
        body = source[begin:source.index('local shieldWallPreviewChecked', begin)]
        body = body.replace('@@MAP_SOUNDTRACK@@', 'nil').replace('@@MUSIC_SETTINGS@@', json.dumps(config.as_posix()))
        lua = LuaRuntime()
        tick = lua.execute(PLAYBACK + CUE_PRELUDE + MEMORY + loader + body + 'return update_match_music')
        g = lua.globals()
        g.use_stingers()
        g.set_flag(1, 'home')
        g.set_flag(2, 'home')

        def step():
            g.advance(1)
            before = g.loads
            tick(g.pc, g.gs)
            return g.loads - before
        return step, g

    def set_levels(self, music, master):
        self.config.write_text(f'SavedSettingsConfig=("MusicSoundVolume","{music}"),("MasterSoundVolume","{master}")\n')

    def warmed(self, source=None):
        step, g = self.start(source)
        per_round = [step() for _ in range(16)]  # 5 states and 8 stingers: 13 files
        g.collect()  # the engine's collection runs at some point in play
        return step, g, per_round

    def test_guard_every_cue_and_stinger_is_held_one_file_a_round(self):
        step, g, per_round = self.warmed()
        self.assertLessEqual(max(per_round), 1)
        self.assertEqual(sum(per_round), 13)
        held = sorted(h.Sound.GetFullName(h.Sound) for h in g.holders.values() if not h.destroyed)
        self.assertEqual(len(held), 13)
        self.assertTrue(all(not h.IsPlaying(h) and h.bAutoActivate is False for h in g.holders.values()))
        self.assertIn('MATCH_MUSIC_HELD|files=13|of=13', list(g.report_lines().values()))

    def test_guard_a_flag_grab_loads_nothing_at_that_moment(self):
        step, g, _ = self.warmed()
        g.set_flag(2, 'held')  # the enemy flag is taken from its stand: the stinger plays
        self.assertEqual(step(), 0)
        self.assertTrue(any(line.startswith('MATCH_MUSIC_STINGER|EnemyFlagPickedUpFromBase|')
                            for line in g.report_lines().values()))
        g.carry_flag(True)  # this player carries it: the flag music takes over
        self.assertEqual(step(), 0)

    def test_guard_a_death_loads_nothing_at_that_moment(self):
        step, g, _ = self.warmed()
        g.set_dead(True)
        self.assertEqual(step(), 0)
        self.assertTrue(any(line.startswith('MATCH_MUSIC_CUE_PLAYING|death|') for line in g.report_lines().values()))

    def test_guard_a_new_world_lets_them_go(self):
        step, g, _ = self.warmed()
        held = [h for h in g.holders.values()]
        g.replace_world()
        step()
        self.assertTrue(all(h.destroyed and h.Sound is None for h in held))

    def test_guard_nothing_is_held_while_the_players_music_is_off(self):
        for music, master in (('0', '0.25'), ('0.5', '0')):
            step, g = self.start(music=music, master=master)
            for _ in range(16):
                step()
            self.assertEqual((g.preloadLoads, len(g.holders)), (0, 0), (music, master))
            lines = [line for line in g.report_lines().values() if line.startswith('MATCH_MUSIC_HELD')]
            self.assertEqual(lines, ['MATCH_MUSIC_HELD|files=0|music_off'], (music, master))

    def test_guard_music_turned_off_lets_go_and_turned_on_holds_again(self):
        step, g, _ = self.warmed()
        held = list(g.holders.values())
        self.set_levels('0', '0.25')
        step()
        self.assertTrue(all(h.destroyed for h in held))
        self.set_levels('0.5', '0.25')
        for _ in range(16):
            step()
        self.assertEqual(sum(1 for h in g.holders.values() if not h.destroyed), 13)

    def test_guard_the_preload_marks_its_own_loads(self):
        step, g, _ = self.warmed()
        # The playing battle state loads its own file in the first round; the preload loads the other 12.
        self.assertEqual((g.preloadLoads, g.playLoads), (12, 1))
        self.assertIsNone(g.lateLoadPreload)

    def test_undo_proof_the_music_off_and_preload_mark(self):
        source = client()
        for name, old, new, guard in (
            ('music off', STEP, STEP.replace('gain<=0 or (master~=nil and master<=0)', 'false'),
             self.test_guard_nothing_is_held_while_the_players_music_is_off),
            ('mark', PRELOAD, '', self.test_guard_the_preload_marks_its_own_loads),
        ):
            self.assertEqual(source.count(old), 1, name)
            undone = source.replace(old, new)
            original = client
            try:
                globals()['client'] = lambda: undone
                with self.subTest(name), self.assertRaises(AssertionError):
                    guard()
            finally:
                globals()['client'] = original

    def test_undo_proof_the_guards_fail_without_the_fix(self):
        source = client()
        for name, old, guard in (
            ('held', STEP, self.test_guard_a_flag_grab_loads_nothing_at_that_moment),
            ('death', STEP, self.test_guard_a_death_loads_nothing_at_that_moment),
            ('release', RELEASE, self.test_guard_a_new_world_lets_them_go),
        ):
            self.assertEqual(source.count(old), 1, name)
            undone = source.replace(old, '')
            original = client
            try:
                globals()['client'] = lambda: undone
                with self.subTest(name), self.assertRaises(AssertionError):
                    guard()
            finally:
                globals()['client'] = original


if __name__ == '__main__':
    unittest.main()
