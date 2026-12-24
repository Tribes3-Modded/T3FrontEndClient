"""The Starter's check of a map's TA music (music_cues, Tribes3MapTool#564): a bad block silences only the music."""
import unittest

from test_map_field_compat import MUSIC_CUES, MapFieldCompatTest


def plain(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return {key: plain(item) for key, item in value.items()}


class MusicCuesTest(MapFieldCompatTest):
    def test_a_good_block_is_kept_with_its_rule(self):
        row = self.row('DraftTA060', '', MUSIC_CUES)
        cues = plain(self.music_cues)
        self.assertEqual(cues['battle'], {'low': 'AUD_MUS_Level_X.Level.A_CUE_Mus_Level_Low'})
        self.assertEqual(cues['intensity'], dict(by='goal_fraction', score='own', medium=0.3333, high=0.6666))
        self.assertEqual(cues['fade_s'], {'out': 1, 'in': 0.2})
        self.assertFalse(any('MUSIC_CUES' in line for line in row['said']), row['said'])

    def test_a_bad_block_silences_only_the_music(self):
        good = self.row('DraftTA061', '', '')
        for block, reason in (('5', 'not_a_table'), ('{battle={low="../x"}}', 'battle.low'),
                              ('{intensity={by="goal_fraction",medium=0.9,high=0.2}}', 'intensity'),
                              ('{fade_s={out=-1}}', 'fade_s'), ('{volume=99}', 'volume'),
                              ('{stingers={FlagTaken={friendly=5}}}', 'stingers.FlagTaken'),
                              ('{intensity={by="goal_fraction",score=7,medium=0.3,high=0.6}}', 'intensity')):
            with self.subTest(block=block):
                bad = self.row('DraftTA061', '', f'music_cues={block},')
                self.assertIsNone(self.music_cues)
                self.assertIn(f'MUSIC_CUES_SKIPPED|map=<map>|reason={reason}', bad['said'])
                # The map keeps its pack request and everything else; only the skip line is new.
                self.assertEqual({k: v for k, v in bad.items() if k != 'said'},
                                 {k: v for k, v in good.items() if k != 'said'})
                self.assertEqual([line for line in bad['said'] if 'MUSIC_CUES' not in line], good['said'])

    def test_unknown_keys_and_rules_are_ignored_and_named(self):
        row = self.row('DraftTA062', '', 'music_cues={flag="F",later={1},battle={peak="P",low="L"},'
                                         'intensity={by="respawns_left",medium=0.3,high=0.6},'
                                         'stingers={SomeNewRole="S"}},')
        cues = plain(self.music_cues)
        self.assertEqual(cues['flag'], 'F')
        self.assertEqual(cues['battle'], {'low': 'L'})
        self.assertNotIn('intensity', cues)  # an unknown rule stays on low
        self.assertEqual(cues['stingers'], {'SomeNewRole': 'S'})  # roles are named by playback, not refused here
        self.assertIn('MUSIC_CUES_IGNORED|map=<map>|keys=battle.peak,intensity.by=respawns_left,later', row['said'])

    def test_unknown_names_inside_a_block_keep_the_rest(self):
        # Game modes review of 19db74c: a later score rule, fade or stinger side must not silence this map's music.
        for block, kept, named in (
                ('{flag="F",intensity={by="goal_fraction",score="trailing",medium=0.3,high=0.6}}',
                 {'flag': 'F'}, 'intensity.score=trailing'),
                ('{flag="F",intensity={by="goal_fraction",medium=0.3,high=0.6,smooth_s=2}}',
                 {'flag': 'F', 'intensity': dict(by='goal_fraction', score='own', medium=0.3, high=0.6)},
                 'intensity.smooth_s'),
                ('{flag="F",fade_s={out=1,stinger=0.5}}', {'flag': 'F', 'fade_s': {'out': 1}}, 'fade_s.stinger'),
                ('{flag="F",stingers={X={friendly="A",neutral="N"}}}',
                 {'flag': 'F', 'stingers': {'X': {'friendly': 'A'}}}, 'stingers.X.neutral')):
            with self.subTest(block=block):
                row = self.row('DraftTA063', '', f'music_cues={block},')
                self.assertEqual(plain(self.music_cues), kept)
                self.assertIn(f'MUSIC_CUES_IGNORED|map=<map>|keys={named}', row['said'])
                self.assertFalse(any('MUSIC_CUES_SKIPPED' in line for line in row['said']), row['said'])


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromNames(
        [f'{__name__}.MusicCuesTest.{name}' for name in vars(MusicCuesTest) if name.startswith('test_')])


if __name__ == '__main__':
    unittest.main()
