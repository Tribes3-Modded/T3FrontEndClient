"""FIX(music-pause-scan) T3FrontEndClient#1188: the game's own music is looked for among every audio component when
what plays changes, when a component it paused is gone, and at most every 10 s otherwise; never every round."""
import json
from pathlib import Path
import tempfile
import unittest

from lupa.lua54 import LuaRuntime

from test_map_music import PLAYBACK, NOT_IN_MEMORY
from test_ta_music_cues import CUE_PRELUDE

ROOT = Path(__file__).resolve().parent
STEADY = '        if not due then return end\n'
GONE = '            if not held_object(kept) then paused[address]=nil;due=true end\n'
BACKSTOP = ' or now-searchedAt>=10'

# Counts each search of every audio component, and lets a test start another game music component.
SEARCHES = r'''
audio_searches=0
local FindAllOf=(function(base) return function(name)
 if name~='AudioComponent' then return base(name) end
 audio_searches=audio_searches+1
 local all=base(name)
 if late then all[#all+1]=late end
 return all
end end)(FindAllOf)
function start_game_music() late=component(77,wave('/Game/Audio/Late.Late',bus));return late end
'''


def client():
    return (ROOT / 'lua/client.lua').read_text(encoding='utf-8')


class MusicPauseScanTests(unittest.TestCase):
    def start(self, source=None):
        source = source or client()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        config = Path(temp.name) / 'audio.ini'
        config.write_text('SavedSettingsConfig=("MusicSoundVolume","0.5"),("MasterSoundVolume","0.25")\n')
        loader = NOT_IN_MEMORY + source[source.index('-- FIX(pack-asset-in-memory)'):
                                        source.index('-- FIX(client-scope-once)')]
        begin = source.index('local update_match_music=(function()')
        body = source[begin:source.index('local shieldWallPreviewChecked', begin)]
        body = body.replace('@@MAP_SOUNDTRACK@@', 'nil').replace('@@MUSIC_SETTINGS@@', json.dumps(config.as_posix()))
        lua = LuaRuntime()
        tick = lua.execute(PLAYBACK + CUE_PRELUDE + SEARCHES + loader + body + 'return update_match_music')
        g = lua.globals()

        def step(seconds=1):
            g.advance(seconds)
            tick(g.pc, g.gs)
        return step, g

    def test_guard_steady_music_does_not_search_every_round(self):
        step, g = self.start()
        for _ in range(9):
            step()
        self.assertTrue(g.stock.paused)
        self.assertEqual(g.audio_searches, 1)  # the cue's start; nothing changed in the 8 rounds after

    def test_guard_a_cue_change_searches_again(self):
        step, g = self.start()
        step()
        step()
        self.assertEqual(g.audio_searches, 1)
        g.set_scores(7, 0)  # battle.high: a new cue component, the old one fading
        step()
        self.assertEqual(g.audio_searches, 2)
        self.assertTrue(g.stock.paused)

    def test_guard_a_paused_game_component_that_is_gone_is_looked_for_at_once(self):
        step, g = self.start()
        step()
        stock = g.stock
        stock.full_name, stock.paused = 'AudioComponent Another', False  # the game replaced its music in that slot
        step()
        self.assertTrue(stock.paused)
        self.assertEqual(g.audio_searches, 2)

    def test_guard_game_music_started_at_a_new_address_is_paused_within_10_s(self):
        step, g = self.start()
        step()
        late = g.start_game_music()
        for _ in range(10):
            step()
        self.assertTrue(late.paused)
        self.assertEqual(g.audio_searches, 2)

    def test_undo_proof_the_guards_fail_without_the_fix(self):
        source = client()
        for name, old, guard in (
            ('steady', STEADY, self.test_guard_steady_music_does_not_search_every_round),
            ('gone', GONE, self.test_guard_a_paused_game_component_that_is_gone_is_looked_for_at_once),
            ('backstop', BACKSTOP, self.test_guard_game_music_started_at_a_new_address_is_paused_within_10_s),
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
