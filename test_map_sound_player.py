"""The Starter's player for a map's sounds.json (T3BackEndServer#657, step 2): Lua player and launcher rows."""
from hashlib import sha256
import io
import json
import re
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest

try:
    from lupa.lua54 import LuaRuntime
except ImportError:  # pragma: no cover - CI installs lupa
    LuaRuntime = None

import client_entry
from client_preparation import MAP_SOUNDS_STAGED

ROOT = Path(__file__).parent
SOURCE = (ROOT / 'lua' / 'damnation_water.lua').read_text(encoding='utf-8')
PLAYER = SOURCE[SOURCE.index('local function held_objects'):SOURCE.index('local function pack_ambience')] + SOURCE[SOURCE.index('-- FIX(pack-cue-graph-player)'):SOURCE.index('-- The pack has paired waves')]

FAKES = r'''
spawned,reports,calls={},{},0
local game={}
local function voice(kind,asset,volume,pitch,location)
    calls=calls+1
    local v={kind=kind,asset=asset,volume=volume,pitch=pitch,location=location,playing=true,born=now}
    function v:Stop() calls=calls+1;self.playing=false end
    function v:GetFullName() calls=calls+1;return 'AudioComponent '..tostring(self) end
    function v:IsPlaying() calls=calls+1;return self.playing end
    function v:SetVolumeMultiplier(value) calls=calls+1;self.volume=value end
    function v:Play(start) self.replays=(self.replays or 0)+1;self.played_priority=self.bOverridePriority and self.Priority end
    spawned[#spawned+1]=v
    return v
end
function game:SpawnSoundAtLocation(_,asset,location,_,volume,pitch) return voice('at',asset,volume,pitch,location) end
function game:SpawnSound2D(_,asset,volume,pitch) return voice('2d',asset,volume,pitch) end
function StaticFindObject() return game end
local address=1
world={GetAddress=function() return address end}
function set_world(value) address=value end
now,x=0,0
gs={}
function gs:GetWorld() return world end
function gs:GetServerWorldTimeSeconds() return now end
pc={PlayerCameraManager={GetCameraLocation=function() return {X=x,Y=0,Z=0} end}}
function pc:GetWorld() return world end
function playing()
    local n=0
    for _,v in ipairs(spawned) do if v.playing then n=n+1 end end
    return n
end
'''


@unittest.skipUnless(LuaRuntime, 'Lua 5.4 test runtime required')
class MapSoundPlayerTests(unittest.TestCase):
    def run_lua(self, body):
        LuaRuntime().execute(FAKES + PLAYER + r'''
        tick,clear=map_sound_player({valid=function(o) return type(o)=='table' end,
            report=function(line) reports[#reports+1]=line end},function(asset) return asset end)
        local function row(id,extra)
            local r={id=id,choices={{asset=id..'.wav',weight=1,volume=1,pitch=1}},volume={1,1},pitch={1,1},
                     x=0,y=0,z=0,inner=100,outer=1000,mode='continuous'}
            for k,v in pairs(extra or {}) do r[k]=v end
            return r
        end
        ''' + body)

    def test_peak_excludes_finished_once_and_waiting_repeat(self):
        self.run_lua(r'''
        local map={map_sounds={row('bell',{mode='once'}),row('drip',{mode='repeat',count=2,gap={3,3}}),
                              row('wind',{x=1200}),row('rain',{x=1200})}}
        local function peaks()
            local values={}
            for _,line in ipairs(reports) do
                local count=line:match('^MAP_SOUNDS_VOICES|playing=(%d+)$')
                if count then values[#values+1]=count end
            end
            return table.concat(values,',')
        end
        tick(gs,pc,map)
        assert(playing()==2 and peaks()=='2')
        spawned[1].playing,spawned[2].playing=false,false
        x=500;now=1;tick(gs,pc,map)
        assert(playing()==2 and peaks()=='2','silent components raised the peak to '..peaks())
        now=4.5;tick(gs,pc,map)
        assert(playing()==3 and peaks()=='2,3','repeat did not rejoin the count')
        ''')

    def test_nothing_keeps_playing_after_a_map_change(self):
        # The first guard of step 2: a new world, a lost controller or a map without rows stops every voice.
        self.run_lua(r'''
        local map={map_sounds={row('wind'),row('rain',{everywhere=true,x=nil,y=nil,z=nil})}}
        tick(gs,pc,map)
        assert(#spawned==2 and playing()==2)
        set_world(2);now=1
        tick(gs,pc,map)
        assert(not spawned[1].playing and not spawned[2].playing, 'the old world kept a voice')
        assert(#spawned==4 and playing()==2, 'the new world starts its own voices')
        now=2
        tick(gs,pc,{world='other'})
        assert(playing()==0, 'a map without sounds left a voice playing')
        now=3
        tick(gs,pc,map)
        assert(playing()==2)
        now=4
        tick(gs,nil,map)
        assert(playing()==0, 'a lost controller left a voice playing')
        now=5
        tick(gs,pc,map)
        clear()
        assert(playing()==0, 'clear() left a voice playing')
        ''')

    def test_guard_map_rows_ask_for_a_voice_below_the_games_own_sounds(self):
        # Guard for map-sound-priority (#945): with all 32 voices asked for, every placed row's component asks at
        # Priority 0.1, set before its one Play restart; the player keeps and updates that same component, and nothing
        # else is spawned for it.
        self.run_lua(r'''
        local rows={}
        for i=1,16 do rows[#rows+1]=row('w'..i) end
        for i=1,16 do rows[#rows+1]=row('e'..i,{everywhere=true,x=nil,y=nil,z=nil}) end
        local map={map_sounds=rows}
        tick(gs,pc,map)
        assert(#spawned==32 and playing()==32)
        for _,c in ipairs(spawned) do
            assert(c.played_priority==0.1, 'a map row asked at the default priority')
            assert(c.replays==1, 'a map row was restarted more than once')
        end
        x=550;now=1;tick(gs,pc,map)
        assert(#spawned==32, 'a restarted row was spawned again')
        assert(math.abs(spawned[1].volume-0.5)<1e-9, 'the kept component is no longer the one updated')
        ''')

    def test_guard_engine_calls_are_spread_over_the_frames_of_an_update(self):
        # Guard for map-sound-update-slices (#945): 92 live loops (Katabatic's busiest spot) at 144 frames a second,
        # listener still and then moving: no frame after the first makes more than a slice's share of engine calls
        # (12 voices x 3), against 92 x 3 in one frame before; standing still, a loop costs two calls a second.
        self.run_lua(r'''
        local rows={}
        for i=1,92 do rows[#rows+1]=row('w'..i,{x=i,outer=100000,inner=10}) end
        local map={map_sounds=rows}
        tick(gs,pc,map)
        assert(#spawned==92 and playing()==92)
        local most,still=0,0
        for frame=1,144*3 do
            now=now+1/144
            if frame>144 then x=x+5 end      -- the last two seconds the listener walks
            calls=0
            tick(gs,pc,map)
            if calls>most then most=calls end
            if frame<=144 then still=still+calls end
        end
        -- Standing still, each loop is checked once in the second (held's GetFullName and IsPlaying), no volume sent.
        assert(still<=92*2+8, 'calls in a still second: '..still)
        assert(#spawned==92, 'a live loop was spawned again')
        assert(most<=36, 'most calls in one frame: '..most)
        assert(math.abs(spawned[1].volume-(100000-(x-1))/(100000-10))<0.03, 'a moving listener is not followed')
        ''')

    def test_guard_no_row_waits_longer_than_its_update(self):
        # Guard for map-sound-update-slices (#945): entering range starts every row within 0.25 s plus one frame, at
        # 144 and at 10 frames a second, and a loop the engine dropped comes back within its check and an update.
        for fps in (144, 10):
            with self.subTest(fps=fps):
                self.run_lua(r'''
                local fps=%d
                local rows={}
                for i=1,40 do rows[#rows+1]=row('w'..i,{x=5000,outer=1000,inner=10}) end
                local map={map_sounds=rows}
                for frame=1,fps do now=now+1/fps;tick(gs,pc,map) end
                assert(#spawned==0)
                x=5000
                local entered=now
                for frame=1,fps do now=now+1/fps;tick(gs,pc,map) end
                assert(#spawned==40, 'rows started: '..#spawned)
                for _,c in ipairs(spawned) do
                    assert(c.born-entered<=0.25+1/fps+1e-9, 'a row waited '..(c.born-entered))
                end
                spawned[1].playing=false
                local dropped=now
                for frame=1,2*fps do now=now+1/fps;tick(gs,pc,map) end
                assert(#spawned==41 and spawned[41].born-dropped<=1.25+1/fps+1e-9, 'a dropped loop did not return')
                ''' % fps)

    def test_guard_only_map_rows_lower_their_priority(self):
        # Guard for map-sound-priority (#945): vehicle, weapon, event, music and splash sounds keep theirs: the
        # priority is set in one place, on map-row components, and on no sound asset.
        self.assertEqual(len(re.findall(r'bOverridePriority\s*=', SOURCE)), 1)
        self.assertEqual(len(re.findall(r'[.:]Priority\s*=', SOURCE)), 1)
        # The map players only: placed wave rows (map_sound_player) and placed cue rows (cue_graph, #943).
        players = (SOURCE[SOURCE.index('local function cue_graph'):SOURCE.index('local function map_sound_player')]
                   + SOURCE[SOURCE.index('local function map_sound_player'):SOURCE.index('local function map_zone_player')])
        self.assertEqual(SOURCE.count('lower_priority(component)'), 1 + players.count('lower_priority(component)'))
        for name in sorted((ROOT / 'lua').glob('*.lua')) + sorted((ROOT / 'runtime-fixes').glob('*.lua')):
            if name.name != 'damnation_water.lua':
                self.assertNotIn('Priority', name.read_text(encoding='utf-8').replace('SubtitlePriority', ''), name.name)

    def test_distance_fades_between_inner_and_outer_and_stops_beyond(self):
        self.run_lua(r'''
        local map={map_sounds={row('wind',{volume={0.5,0.5}})}}
        x=550;tick(gs,pc,map)
        assert(#spawned==1 and spawned[1].kind=='at' and math.abs(spawned[1].volume-0.25)<1e-9)
        x=50;now=1;tick(gs,pc,map)
        assert(math.abs(spawned[1].volume-0.5)<1e-9)
        x=1000;now=2;tick(gs,pc,map)
        assert(not spawned[1].playing)
        x=0;now=3;tick(gs,pc,map)
        assert(#spawned==2 and spawned[2].playing)
        ''')

    def test_once_plays_once_and_repeat_waits_its_gap(self):
        self.run_lua(r'''
        local map={map_sounds={row('bell',{mode='once'}),row('drip',{mode='repeat',count=2,gap={3,3}})}}
        tick(gs,pc,map)
        assert(#spawned==2)
        spawned[1].playing,spawned[2].playing=false,false
        now=1;tick(gs,pc,map)
        assert(#spawned==2, 'once played again, or repeat skipped its gap')
        now=3.9;tick(gs,pc,map)
        assert(#spawned==2)
        now=4.5;tick(gs,pc,map)
        assert(#spawned==3 and spawned[3].asset=='drip.wav')
        spawned[3].playing=false
        now=20;tick(gs,pc,map);now=30;tick(gs,pc,map)
        assert(#spawned==3, 'repeat played past its count')
        ''')

    def test_a_repeat_sound_left_and_reentered_still_waits_its_gap(self):
        # Walking along the outer edge must not restart a repeat sound each crossing or spend its count.
        self.run_lua(r'''
        local map={map_sounds={row('drip',{mode='repeat',count=-1,gap={3,3}})}}
        tick(gs,pc,map)
        assert(#spawned==1)
        x=2000;now=1;tick(gs,pc,map)
        assert(not spawned[1].playing)
        x=0;now=2;tick(gs,pc,map)
        assert(#spawned==1, 're-entry skipped the repeat gap')
        now=4.5;tick(gs,pc,map)
        assert(#spawned==2, 'the repeat never came back after its gap')
        ''')

    def test_a_sound_heard_everywhere_plays_flat(self):
        self.run_lua(r'''
        local map={map_sounds={row('rain',{everywhere=true,x=nil,y=nil,z=nil,inner=nil,outer=nil})}}
        x=99999;tick(gs,pc,map)
        assert(#spawned==1 and spawned[1].kind=='2d' and spawned[1].volume==1)
        ''')


def emitter(ident, **extra):
    row = {'id': ident, 'position_cm': [1, 2, 3], 'sound': {'choices': [{'wave': 'AUD_ENV.Wind', 'weight': 1, 'volume': 1, 'pitch': 1}]},
           'volume': [0.5, 0.5], 'pitch': [1, 1],
           'distance': {'attenuate': True, 'spatial': True, 'model': 'linear', 'inner_cm': 10, 'outer_cm': 900,
                        'lpf': None},
           'play': {'mode': 'continuous'}, 'start': 'on'}
    row.update(extra)
    return row


class MapSoundRowsTests(unittest.TestCase):
    WAVES = {'AUD_ENV.Wind': '/Game/Community/SoundPacks/TA/ENV/SW_Wind.SW_Wind',
             'audio/fx/environment/rain.wav': '/Game/Community/SoundPacks/T2/ENV/SW_rain.SW_rain'}

    def test_rows_carry_their_sound_place_and_rule_and_name_what_they_leave_out(self):
        document = {'emitters': [
            emitter('wind'),
            emitter('placed', in_level=True),
            emitter('switched', start='off'),
            emitter('storm', with_weather=True),
            emitter('lost', sound={'choices': [{'wave': 'AUD_ENV.Gone', 'weight': 1}]}),
            emitter('rain', position_cm=None, distance=None, sound={'clip': 'fx/environment/rain.wav'},
                    play={'mode': 'repeat', 'count': -1, 'gap_s': [1, 2]}),
            emitter('cue', distance=None, sound={'event': 'AUD_ENV.A_Cue'}, play={'mode': 'event'}),
        ]}
        rows, skipped = client_entry.map_sound_rows(document, self.WAVES, weather_off=True)
        self.assertEqual([row['id'] for row in rows], ['wind', 'rain', 'cue'])
        self.assertEqual(skipped, {'in_level': 1, 'trigger': 1, 'weather_off': 1, 'wave_missing': 1})
        wind, rain, cue = rows
        self.assertEqual((wind['x'], wind['y'], wind['z'], wind['inner'], wind['outer']), (1, 2, 3, 10, 900))
        self.assertEqual(wind['choices'][0]['asset'], self.WAVES['AUD_ENV.Wind'])
        self.assertTrue(rain['everywhere'])
        self.assertEqual((rain['mode'], rain['count'], rain['gap']), ('repeat', -1, [1, 2]))
        self.assertEqual(rain['choices'][0]['asset'], self.WAVES['audio/fx/environment/rain.wav'])
        self.assertEqual(cue['event'], 'AUD_ENV.A_Cue')
        self.assertNotIn('outer', cue)
        rows, _ = client_entry.map_sound_rows(document, self.WAVES, weather_off=False)
        self.assertIn('storm', [row['id'] for row in rows])

    def test_a_file_with_no_playable_row_keeps_todays_sounds(self):
        # A missing ENV pack leaves every row out: the map keeps the override's ambients instead of going silent.
        document = {'format': 1, 'set': 'TA', 'source_game': 'ascend', 'zones': [], 'triggers': [], 'not_carried': [],
                    'emitters': [emitter('lost', sound={'choices': [{'wave': 'AUD_ENV.Gone', 'weight': 1,
                                                                    'volume': 1, 'pitch': 1}]})]}
        lines, out = self.calls(json.dumps(document).encode())
        self.assertEqual(lines, [])
        self.assertIn('MAP_SOUNDS_SKIPPED|map=KataTA|reason=no_rows|left_out=wave_missing=1', out)

    def calls(self, raw, row=None):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder).resolve()
            (run / MAP_SOUNDS_STAGED).write_bytes(raw)
            row = row or {'path': 'lua/KataTA/sounds.json', 'bytes': len(raw), 'sha256': sha256(raw).hexdigest()}
            out = io.StringIO()
            with redirect_stdout(out):
                lines = client_entry._map_sound_calls('KataTA', run, row, {'TA': self.WAVES}, False)
            return lines, out.getvalue()

    def test_a_good_file_replaces_the_override_ambients_and_a_bad_one_drops_only_the_sounds(self):
        document = {'format': 1, 'set': 'TA', 'source_game': 'ascend', 'emitters': [emitter('wind')],
                    'zones': [], 'triggers': [], 'not_carried': []}
        lines, out = self.calls(json.dumps(document).encode())
        self.assertEqual(len(lines), 1)
        self.assertIn('row.map_sounds=', lines[0])
        self.assertIn('row.ambient_sounds=nil', lines[0])
        self.assertIn('MAP_SOUNDS_ROWS|map=KataTA|played=1|left_out=none', out)
        raw = json.dumps(document).encode()
        changed = {'path': 'lua/KataTA/sounds.json', 'bytes': len(raw), 'sha256': '0' * 64}
        for bad, row in ((b'{"format": 2}', None), (b'not json', None), (raw, changed)):
            with self.subTest(bad=bad[:12]):
                lines, out = self.calls(bad, row)
                self.assertEqual(lines, [])
                self.assertIn('MAP_SOUNDS_SKIPPED|map=KataTA|reason=', out)

    def test_guard_a_row_with_an_unknown_field_drops_only_that_row(self):
        # Guard for map-sounds-skip-unknown-row (T3BackEndServer#1300): a newer file's unknown field leaves out its row
        # and is named; the map's other sounds still play.
        newer = emitter('hum')
        newer['loudness'] = 1
        document = {'format': 1, 'set': 'TA', 'source_game': 'ascend', 'emitters': [emitter('wind'), newer],
                    'zones': [], 'triggers': [], 'not_carried': [], 'future_block': {}}
        lines, out = self.calls(json.dumps(document).encode())
        self.assertEqual(len(lines), 1)
        self.assertIn('MAP_SOUNDS_UNKNOWN_ROWS|map=KataTA|count=1|rows=emitters[1]: unknown loudness', out)
        self.assertIn('MAP_SOUNDS_ROWS|map=KataTA|played=1|left_out=none', out)

    def test_guard_engine_levels_survive_staging_and_the_bad_row_is_named(self):
        rows = [emitter('engine', volume=[20.0, 20.0]), emitter('other', volume=[65, 65]), emitter('wind')]
        doc = dict(format=1, set='TA', source_game='ascend', emitters=rows, zones=[], triggers=[], not_carried=[])
        lines, out = self.calls(json.dumps(doc).encode())
        self.assertEqual(len(lines), 1)
        self.assertIn('["id"]="engine"', lines[0])
        self.assertIn('["volume"]={20.0,20.0}', lines[0])
        self.assertIn('["id"]="wind"', lines[0])
        self.assertNotIn('["id"]="other"', lines[0])
        self.assertIn('MAP_SOUNDS_UNKNOWN_ROWS|map=KataTA|count=1|rows=emitters[1]: number outside 0 to 64', out)
        self.assertIn('MAP_SOUNDS_ROWS|map=KataTA|played=2|left_out=none', out)

    def test_guard_a_public_join_gives_its_map_the_staged_sounds(self):
        # Guard for map-sounds-public-join (#904): public sessions used to drop the staged sounds.json.
        from unittest.mock import patch
        from community_maps import MapDefinition
        selected = MapDefinition('KataTA', 'Kata', 'KatabaticTA', 'Arena_KatabaticTA_P')
        other = MapDefinition('OtherTA', 'Other', 'OtherTA', 'Arena_OtherTA_P')
        row = {'path': 'lua/KataTA/sounds.json', 'bytes': 2, 'sha256': '0' * 64}
        seen, indexes = [], []

        def packs(root, files, definitions, downloaded=None, downloaded_root=None, wave_index=None):
            indexes.append(wave_index)
            return {'packs': {}, 'maps': []}

        def sounds(map_id, run, staged, waves, weather_off):
            seen.append((map_id, staged))
            return ['-- sounds']

        for public in (False, True):
            with self.subTest(public=public), tempfile.TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                seen.clear(); indexes.clear()
                with patch.object(client_entry, 'verified_sound_packs', packs), \
                     patch.object(client_entry, '_map_sound_calls', sounds), \
                     patch('community_maps.lua_map_definitions', lambda root, run, chosen: run / 'maps.lua'):
                    result = client_entry.write_map_definitions(
                        root, root, {selected.id: selected, other.id: other}, selected, {'files': []},
                        public=public, map_sounds=row)
                self.assertEqual(seen, [('KataTA', row)])  # the joined map only, never the rotation's others
                self.assertEqual(indexes, [{}])
                self.assertIn('-- sounds', result.read_text(encoding='utf-8'))


class MapSoundsShippingTests(unittest.TestCase):
    """client_entry imports the shared contract map_sounds.py, so every Starter build carries it (#657)."""
    MODULE = 'map_sounds.py'

    def test_every_starter_file_list_carries_the_contract(self):
        import starter_update
        from tools.build_client_release import RELEASE_FILES
        from tools.build_player_release import NEW_SOURCE_MEMBERS, SOURCE_MEMBERS
        self.assertEqual(RELEASE_FILES[self.MODULE], self.MODULE)
        self.assertEqual(SOURCE_MEMBERS[self.MODULE], self.MODULE)
        self.assertIn(self.MODULE, NEW_SOURCE_MEMBERS)
        for channel, (_, allowed) in starter_update.UPDATE_CHANNELS.items():
            self.assertIn(self.MODULE, allowed, channel)
        for builder in ('build_desktop_client.py', 'build_dynamic_client.py'):
            self.assertIn(repr(self.MODULE).replace('"', "'"), (ROOT / builder).read_text(encoding='utf-8'), builder)

    def test_the_launcher_has_no_import_bridge(self):
        # A missing module must fail the build's tests, never ship as a quiet MAP_SOUNDS_SKIPPED|reason=ImportError.
        self.assertNotIn('reason=ImportError', (ROOT / 'client_entry.py').read_text(encoding='utf-8'))

    def test_a_built_player_kit_carries_the_contract_byte_for_byte(self):
        from test_player_release import PlayerReleaseTests
        from tools.build_player_release import SOURCE_MEMBERS, build
        from starter_update import INVENTORY
        fixture = PlayerReleaseTests('test_real_hash_audit_and_catalog_match')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.rebuild()
        base = fixture.archive()
        output = build(base, sha256(base.read_bytes()).hexdigest(), fixture.server, fixture.root / 'out', source=ROOT,
                       frontend_ref='a' * 40, backend_ref='b' * 40, tag='test', release_id='test',
                       archive_name='test.zip', source_members={self.MODULE: SOURCE_MEMBERS[self.MODULE]})
        from zipfile import ZipFile
        with ZipFile(output) as archive:
            prefix = 'TRIBES3-Community-Starter/'
            data = (ROOT / self.MODULE).read_bytes()
            self.assertEqual(archive.namelist().count(prefix + self.MODULE), 1)
            self.assertEqual(archive.read(prefix + self.MODULE), data)
            rows = json.loads(archive.read(prefix + INVENTORY))['files']
            self.assertEqual([r['sha256'] for r in rows if r['path'] == self.MODULE], [sha256(data).hexdigest()])

if __name__ == '__main__':
    unittest.main()
