"""Map fields that land before the full rebuild (Tribes3MapTool#549) leave a Starter that does not read them as it was.

The TA map music goes in a top-level music_cues (Tribes3MapTool#564), because a Starter refuses any key inside
music but track, playlist and first, and a refused music block cost the map its whole sound pack. Starters read
objectives' top-level keys by name and ignore the rest; this keeps that true for every later Starter too.
"""
import unittest

from test_packaged_map_weather import MapDefinition, PackagedMapWeatherTest, write_map_definitions

MUSIC_CUES = ('music_cues={battle={low="AUD_MUS_Level_X.Level.A_CUE_Mus_Level_Low"},flag="F",'
              'intensity={by="goal_fraction",medium=0.3333,high=0.6666},fade_s={out=1,["in"]=0.2}},')


class MapFieldCompatTest(PackagedMapWeatherTest):
    def row(self, map_id, music, extra):
        draft = MapDefinition(map_id, 'Converted', map_id, f'Arena_{map_id}_P')
        self.definitions[draft.id] = draft
        world = draft.package + '.' + draft.level + ':'
        source = f'''return setmetatable({{format=1,map_id={draft.id!r},package={draft.package!r},
          world={world!r},sound_set={map_id[5:7]!r},{music}{extra}
          liquids={{{{id="liquid1",splash_pool_tag="T3HazardSplash"}}}},
          editor_layout={{format=1,map_id={draft.id!r},package={draft.package!r},world={world!r},
            layout={{turrets_per_team=2}}}} }}, {{__call=function() return nil end}})'''
        self.run = self.root / f'{map_id}-{len(extra)}'
        self.run.mkdir()
        row = self.add_adapter(source, draft)
        path = write_map_definitions(self.root, self.run, self.definitions, draft, {'files': [row]})
        printed = []
        self.lua.globals().print = lambda *parts: printed.append(' '.join(map(str, parts)))
        data = self.lua.execute(path.read_text(encoding='utf-8'))[draft.id]
        self.music_cues = data.music_cues  # read by the Starter that knows it (test_map_music_cues)
        # What the Starter said about the map: a refused block, and which sound pack it asked for.
        said = sorted(line.replace(map_id, '<map>') for line in printed)
        return dict(sound_set=data.sound_set, music_route=data.music_route, turrets=data.turrets_per_team,
                    liquid=data.liquids and data.liquids[1].id, said=said)

    def test_an_unknown_top_level_field_leaves_the_map_its_sound_pack_and_music(self):
        before = self.row('DraftT2047', 'music={track="t2-lush"},', '')
        after = self.row('DraftT2047', 'music={track="t2-lush"},', MUSIC_CUES + 'future_field={1,2},')
        self.assertEqual(before, after)
        self.assertEqual(after['music_route'], 't2_lush')
        self.assertEqual(after['liquid'], 'liquid1')
        # A TA draft is read from its top-level table, where music_cues sits.
        before = self.row('DraftTA053', '', '')
        after = self.row('DraftTA053', '', MUSIC_CUES + 'future_field={1,2},')
        self.assertEqual(before, after)
        self.assertEqual(after['liquid'], 'liquid1')

    def test_a_key_inside_music_is_what_a_starter_refuses(self):
        # Why the TA data is not music.cues: the refused block costs the map its music and its pack request.
        refused = self.row('DraftT2048', 'music={track="t2-lush",cues={flag="F"}},', '')
        self.assertIsNone(refused['music_route'])
        refused = self.row('DraftTA055', 'music={cues={flag="F"}},', '')
        self.assertTrue(any('map_music_contract' in line for line in refused['said']), refused['said'])
        self.assertTrue(any('requested=none' in line for line in refused['said']), refused['said'])


def load_tests(loader, tests, pattern):
    # Only this file's tests; the inherited harness's own tests run from their own file.
    return loader.loadTestsFromNames(
        [f'{__name__}.MapFieldCompatTest.{name}' for name in vars(MapFieldCompatTest) if name.startswith('test_')])


if __name__ == '__main__':
    unittest.main()
