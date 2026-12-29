"""The Starter's sound zone player (T3FrontEndClient#901, T3BackEndServer#1300): zone rows and the Lua player."""
import copy
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import unittest

try:
    from lupa.lua54 import LuaRuntime
except ImportError:  # pragma: no cover - CI installs lupa
    LuaRuntime = None

import client_entry
from map_sounds import validate

ROOT = Path(__file__).parent
SOURCE = (ROOT / 'lua' / 'damnation_water.lua').read_text(encoding='utf-8')
HELPER = SOURCE[SOURCE.index('local function held_objects'):SOURCE.index('local function pack_ambience')]
PLAYER = SOURCE[SOURCE.index('local function map_zone_player'):SOURCE.index('-- The pack has paired waves')]


def box(x0, x1, y0=-100, y1=100, z0=-100, z1=100):
    """A box hull: its 8 corners and its 6 outward planes."""
    points = [[x, y, z] for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
    planes = [[1, 0, 0, x1], [-1, 0, 0, -x0], [0, 1, 0, y1], [0, -1, 0, -y0], [0, 0, 1, z1], [0, 0, -1, -z0]]
    return {'pieces': [points], 'planes': [planes]}


def zone(ident, x0, x1, priority=0, clip='fx/environment/hum.wav', fade=0.5, **extra):
    row = {'id': ident, 'kind': 'sound', 'enabled': True, 'priority': priority, 'hull': box(x0, x1)}
    if clip:
        row['sound'] = {'sound': {'clip': clip}, 'volume': [1, 1], 'pitch': [1, 1], 'fade_s': fade}
    row.update(extra)
    return row


def document(*zones):
    return validate({'format': 1, 'set': 'T2', 'source_game': 'tribes2', 'emitters': [], 'zones': list(zones),
                     'triggers': [], 'not_carried': []}, strict=True)


WAVES = {'audio/fx/environment/hum.wav': '/Game/T2/hum.hum', 'audio/fx/environment/drone.wav': '/Game/T2/drone.drone'}
REVERB = {'apply': True, 'preset': 'StoneRoom', 'volume': 1.0, 'fade_s': 0.5}
FIXTURES = ROOT / 'testdata' / 'sound_packs'


def pack_table(pack='T2-ENV'):
    """The reverb table sound_reverb.py wrote from the game files (Tribes3MapTool#764), as the Starter reads it."""
    return client_entry.pack_reverb(json.loads((FIXTURES / f'{pack}.reverb.fixture.json').read_text(encoding='utf-8'))['reverb'])


class ZoneRowsTests(unittest.TestCase):
    def test_guard_zones_are_sorted_by_priority_and_boxed(self):
        zones, skipped = client_entry.map_sound_zones(document(
            zone('low', 0, 1000, priority=1), zone('high', 0, 500, priority=5),
            zone('also_low', 2000, 3000, priority=1)), WAVES)
        self.assertEqual([row['id'] for row in zones], ['high', 'low', 'also_low'])
        self.assertEqual(zones[0]['box'], [-1, -101, -101, 501, 101, 101])
        self.assertEqual(zones[0]['pieces'][0]['planes'][0], [1, 0, 0, 500])
        self.assertEqual(zones[0]['sound']['choices'][0]['asset'], '/Game/T2/hum.hum')
        self.assertEqual(zones[0]['sound']['fade'], 0.5)
        self.assertEqual(skipped, {})

    def test_guard_what_is_not_played_is_counted_by_name(self):
        no_planes = zone('flat', 0, 10)
        del no_planes['hull']['planes']
        zones, skipped = client_entry.map_sound_zones(document(
            zone('off', 0, 10, enabled=False), no_planes, zone('lost', 0, 10, clip='fx/environment/gone.wav'),
            zone('echo', 0, 10, kind='reverb', clip=None, reverb=REVERB),
            zone('inside', 0, 10, interior={name: 1 for name in (
                'exterior_volume', 'exterior_time_s', 'exterior_lpf', 'exterior_lpf_time_s', 'interior_volume',
                'interior_time_s', 'interior_lpf', 'interior_lpf_time_s')})), WAVES)
        self.assertEqual(skipped, {'disabled': 1, 'no_planes': 1, 'wave_missing': 1, 'reverb_no_preset': 1})
        # A zone without a playable sound still decides who is heard, so it stays.
        self.assertEqual([row['id'] for row in zones], ['lost', 'echo', 'inside'])
        self.assertEqual([('sound' in row) for row in zones], [False, False, True])

    def test_guard_interior_survives_missing_preset_and_names_each_omission(self):
        settings = dict(exterior_volume=0.25, exterior_time_s=1, exterior_lpf=0.4, exterior_lpf_time_s=2,
                        interior_volume=0.5, interior_time_s=3, interior_lpf=0.2, interior_lpf_time_s=4)
        flat = zone('old_brush', 10, 20)
        del flat['hull']['planes']
        room = zone('hall', 0, 10, kind='reverb', clip=None, reverb=REVERB, interior=settings)
        out = io.StringIO()
        with redirect_stdout(out):
            lines = self.calls(json.dumps(document(flat, room)).encode())
        self.assertEqual(out.getvalue().count('|id=old_brush|reason=no_planes'), 1)
        self.assertEqual(out.getvalue().count('|id=hall|reason=reverb_no_preset|preset=StoneRoom'), 1)
        self.assertTrue(any('row.map_zones=' in line and client_entry.pack_lua(settings) in line for line in lines))
        self.assertNotIn('interior_not_played', out.getvalue())

    def test_guard_the_selected_map_gets_its_zone_rows(self):
        raw = json.dumps(document(zone('hum', 0, 500))).encode()
        out = io.StringIO()
        with redirect_stdout(out):
            lines = self.calls(raw)
        self.assertTrue(any('row.map_zones=' in line for line in lines))
        self.assertIn('MAP_SOUND_ZONES|map=KataT2|zones=1|with_sound=1|with_reverb=0|left_out=none', out.getvalue())
        raw = json.dumps(document(zone('echo', 0, 10, kind='reverb', clip=None, reverb=REVERB))).encode()
        out = io.StringIO()
        with redirect_stdout(out):
            lines = self.calls(raw)
        self.assertFalse(any('row.map_zones=' in line for line in lines))
        self.assertIn('MAP_SOUND_ZONES|map=KataT2|zones=1|with_sound=0|left_out=reverb_no_preset=1', out.getvalue())
        # With the pack's table the same reverb-only zone is sent to the player.
        out = io.StringIO()
        with redirect_stdout(out):
            lines = self.calls(raw, reverb=pack_table())
        self.assertTrue(any('row.map_zones=' in line and 'DecayTime' in line for line in lines))
        self.assertIn('MAP_SOUND_ZONES|map=KataT2|zones=1|with_sound=0|with_reverb=1|left_out=none', out.getvalue())

    def calls(self, raw, reverb=None):
        import tempfile
        from hashlib import sha256
        from client_preparation import MAP_SOUNDS_STAGED
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder).resolve()
            (run / MAP_SOUNDS_STAGED).write_bytes(raw)
            row = {'path': 'lua/KataT2/sounds.json', 'bytes': len(raw), 'sha256': sha256(raw).hexdigest()}
            waves = {'T2': WAVES} if reverb is None else {'T2': WAVES, 'reverb:T2': reverb}
            return client_entry._map_sound_calls('KataT2', run, row, waves, False)

    def test_guard_a_reverb_zone_takes_its_packs_numbers(self):
        # Guard for zone-reverb-from-pack (#920): the preset matches the pack's name in any case (T2 writes StoneRoom
        # for STONEROOM); the zone keeps its volume and fade_s. A preset the pack lacks, or no table (an older pack),
        # is still skipped by name.
        table = pack_table()
        water = dict(REVERB, preset='Underwater', fade_s=0)
        zones, skipped = client_entry.map_sound_zones(document(
            zone('room', 0, 10, priority=1, kind='reverb', clip=None, reverb=REVERB),
            zone('water', 20, 30, kind='reverb', clip=None, reverb=water),
            zone('odd', 40, 50, kind='reverb', clip=None, reverb=dict(REVERB, preset='Nowhere'))), WAVES, table)
        self.assertEqual(skipped, {'reverb_no_preset': 1})
        self.assertEqual(zones[0]['reverb'], {'effect': table['stoneroom'], 'volume': 1.0, 'fade': 0.5})
        self.assertEqual(zones[1]['reverb']['effect']['GainHF'], 0.01)
        self.assertNotIn('reverb', zones[2])
        _, skipped = client_entry.map_sound_zones(document(zone('room', 0, 10, reverb=REVERB)), WAVES)
        self.assertEqual(skipped, {'reverb_no_preset': 1})

    def test_guard_a_t2_map_gets_t2_envs_underwater_numbers_only_from_the_table(self):
        # Guard for zone-reverb-from-pack (#920): the built-in underwater room's numbers come from T2-ENV's table;
        # without a table (or for TA alone) no line is written and the room keeps today's numbers.
        table = pack_table()
        lines = client_entry._underwater_reverb_calls('Damnation', {'reverb:T2': table})
        self.assertEqual(lines, ['do local row=maps["Damnation"]; if row and row.sound_set=="T2" then row.underwater_reverb='
                                 + client_entry.pack_lua(table['underwater']) + ' end end'])
        self.assertEqual(client_entry._underwater_reverb_calls('Damnation', {'reverb:T2': {}}), [])
        self.assertEqual(client_entry._underwater_reverb_calls('Damnation', {'reverb:TA': pack_table('TA-ENV')}), [])
        self.assertEqual(client_entry._underwater_reverb_calls('Damnation', None), [])
        source = Path(client_entry.__file__).read_text(encoding='utf-8')
        self.assertIn('calls.extend(_underwater_reverb_calls(selected.id, waves))', source)

    def test_guard_the_pack_table_reads_both_games_and_drops_only_bad_presets(self):
        self.assertEqual(len(pack_table('T2-ENV')), 26)
        self.assertEqual(len(pack_table('TA-ENV')), 23)
        self.assertIn('stoneroom', pack_table('TA-ENV'))
        good = pack_table()['underwater']
        table = {'Underwater': good, 'Bad Name': good, 'NaN': dict(good, Gain=float('nan')), 'Neg': dict(good, Gain=-1),
                 'Short': {k: v for k, v in good.items() if k != 'Gain'}, 'Flag': dict(good, Gain=True)}
        self.assertEqual(list(client_entry.pack_reverb(table)), ['underwater'])
        for bad in (None, [], 'x', {f'P{i}': good for i in range(65)}):
            self.assertEqual(client_entry.pack_reverb(bad), {})


FAKES = r'''
spawned,reports,ended={},{},false
local game={}
function game:SpawnSound2D(_,asset,volume,pitch)
    local v={asset=asset,volume=volume,pitch=pitch,playing=true,calls=0,name='AudioComponent '..(#spawned+1)}
    function v:Stop() self.calls=self.calls+1;self.playing=false end
    function v:IsPlaying() self.calls=self.calls+1;return self.playing end
    function v:SetVolumeMultiplier(value) self.calls=self.calls+1;self.volume=value end
    function v:GetFullName() return self.name end
    spawned[#spawned+1]=v
    return v
end
function StaticFindObject() return game end
local address=1
world={GetAddress=function() return address end}
function set_world(value) address=value end
now,x=0,0
gs={}
function gs:GetWorld() return world end
function gs:GetServerWorldTimeSeconds() return now end
function gs:HasMatchEnded() return ended end
pc={PlayerCameraManager={GetCameraLocation=function() return {X=x,Y=0,Z=0} end}}
function pc:GetWorld() return world end
function playing()
    local n,last=0,nil
    for _,v in ipairs(spawned) do if v.playing then n=n+1;last=v end end
    return n,last
end
'''


@unittest.skipUnless(LuaRuntime, 'Lua 5.4 test runtime required')
class ZonePlayerTests(unittest.TestCase):
    def run_lua(self, zones, body, loader='function(asset) return asset end', helper=None, reverb=None):
        rows = client_entry.map_sound_zones(document(*zones), WAVES, reverb)[0]
        lua = LuaRuntime()
        lua.execute(FAKES + (helper or HELPER) + PLAYER + f'''
        tick,clear=map_zone_player({{valid=function(o) return type(o)=='table' end,
            report=function(line) reports[#reports+1]=line end}},{loader})
        descriptor={{map_zones=load('return '..{json.dumps(client_entry.pack_lua(rows))})()}}
        function step(seconds)
            local stop=now+seconds
            while now<stop-1e-9 do now=now+0.05;tick(gs,pc,descriptor) end
        end
        ''' + body)
        return lua

    def test_guard_a_zone_sound_plays_only_inside_its_hull(self):
        lua = self.run_lua([zone('hum', 0, 500, fade=0)], r'''
        x=-1000; step(1); outside=playing()
        x=250; step(1); inside,voice=playing(); asset=voice and voice.asset
        x=-1000; step(1); after=playing()
        ''')
        self.assertEqual(lua.globals().outside, 0)
        self.assertEqual(lua.globals().inside, 1)
        self.assertEqual(lua.globals().asset, '/Game/T2/hum.hum')
        self.assertEqual(lua.globals().after, 0)

    def test_guard_the_highest_priority_zone_decides(self):
        # A small loud room inside a large quiet hall: inside the room only the room plays; a silent zone of higher
        # priority mutes both.
        lua = self.run_lua([zone('hall', 0, 2000, priority=1, fade=0),
                            zone('room', 0, 500, priority=5, clip='fx/environment/drone.wav', fade=0),
                            zone('quiet', 600, 900, priority=9, clip=None, kind='reverb', reverb=REVERB)], r'''
        x=250; step(1); in_room,room=playing(); room_asset=room.asset
        x=1500; step(1); in_hall,hall=playing(); hall_asset=hall.asset
        x=750; step(1); in_quiet=playing()
        ''')
        g = lua.globals()
        self.assertEqual((g.in_room, g.room_asset), (1, '/Game/T2/drone.drone'))
        self.assertEqual((g.in_hall, g.hall_asset), (1, '/Game/T2/hum.hum'))
        self.assertEqual(g.in_quiet, 0)

    def test_guard_sounds_fade_in_and_out_over_fade_s(self):
        lua = self.run_lua([zone('hum', 0, 500, fade=2)], r'''
        x=250; step(1); _,voice=playing(); half=voice.volume
        step(1.5); full=voice.volume
        x=-1000; step(1); fading=voice.volume; still=voice.playing
        step(1.5); gone=voice.playing
        ''')
        g = lua.globals()
        self.assertGreater(g.half, 0.2)
        self.assertLess(g.half, 0.8)
        self.assertAlmostEqual(g.full, 1.0)
        self.assertLess(g.fading, 0.8)
        self.assertTrue(g.still)
        self.assertFalse(g.gone)

    REVERB_FAKES = r'''
    reverbs={}
    function game:ActivateReverbEffect(context,effect,tag,priority,volume,fade)
        if fail_reverb then error('no reverb') end
        reverbs[#reverbs+1]={op='on',context=context,effect=effect,tag=tag,priority=priority,volume=volume,fade=fade}
    end
    function game:DeactivateReverbEffect(context,tag) reverbs[#reverbs+1]={op='off',context=context,tag=tag} end
    function StaticConstructObject(class,outer) return {} end
    function FName(value) return value end
    function gs:GetFullName() return 'GameState /Game/Test' end
    function ops() local r={} for _,v in ipairs(reverbs) do r[#r+1]=v.op end return table.concat(r,',') end
    '''

    def test_guard_a_zone_reverb_plays_inside_it_with_the_packs_numbers(self):
        # Guard for zone-reverb-from-pack (#920): entering activates the zone's effect under one tag with its
        # priority, volume and fade; a zone without reverb, leaving and the match end deactivate it; a world change
        # drops it without a call (the audio flush cleared it).
        table = pack_table()
        lua = self.run_lua([zone('hall', 0, 2000, priority=1, clip=None, kind='reverb', reverb=REVERB),
                            zone('room', 0, 500, priority=5, fade=0),
                            zone('water', 3000, 4000, clip=None, kind='reverb',
                                 reverb=dict(REVERB, preset='Underwater', fade_s=0))], self.REVERB_FAKES + r'''
        x=1500; step(1); first=reverbs[1]
        x=250; step(1); in_room=ops()
        x=1500; step(1); x=3500; step(1); in_water=reverbs[#reverbs]
        x=-1000; step(1); left=ops()
        x=1500; step(1); ended=true; step(0.5); at_end=ops()
        ended=false; step(1); set_world(2); step(0.1); after_world=ops()
        ''', reverb=table)
        g = lua.globals()
        first = g.first
        self.assertEqual((first.op, first.tag, first.priority, first.volume, first.fade),
                         ('on', 'PhoenixMapZone', 1, 1.0, 0.5))
        self.assertEqual(dict(first.effect), table['stoneroom'])
        self.assertEqual(g.in_room, 'on,off')
        self.assertEqual((g.in_water.tag, g.in_water.priority, g.in_water.effect.GainHF), ('PhoenixMapZone', 0, 0.01))
        self.assertEqual(g.left, 'on,off,on,on,off')
        self.assertEqual(g.at_end, g.left + ',on,off')
        # The new world starts afresh: the old reverb is not called, the zone's reverb is activated again.
        self.assertEqual(g.after_world, g.at_end + ',on,on')

    def test_guard_a_reverb_failure_is_named_once_and_the_zone_sound_still_plays(self):
        lua = self.run_lua([zone('room', 0, 500, fade=0, kind='reverb', reverb=REVERB)], self.REVERB_FAKES + r'''
        fail_reverb=true
        x=250; step(1); x=-1000; step(1); x=250; step(1); inside=playing()
        ''', reverb=pack_table())
        g = lua.globals()
        self.assertEqual(g.inside, 1)
        named = [line for line in g.reports.values() if line.startswith('MAP_ZONES_REVERB_ERROR|')]
        self.assertEqual(len(named), 1)

    def test_guard_nothing_plays_after_the_map(self):
        lua = self.run_lua([zone('hum', 0, 500, fade=0)], r'''
        x=250; step(1); before=playing()
        ended=true; step(0.5); at_end=playing()
        ended=false; step(1); again=playing()
        _,old=playing(); spawned_before=#spawned
        -- The level ends its own components (bPersistAcrossLevelTransition=false); the player starts afresh.
        set_world(2); old.playing=false; step(0.1); new_world=playing(); fresh=#spawned-spawned_before
        tick(gs,pc,nil); left=playing()
        ''')
        g = lua.globals()
        self.assertEqual((g.before, g.at_end, g.again), (1, 0, 1))
        self.assertEqual(g.new_world, 1)
        self.assertEqual(g.fresh, 1)
        self.assertEqual(g.left, 0)

    def test_guard_a_loop_that_ends_starts_again(self):
        lua = self.run_lua([zone('hum', 0, 500, fade=0)], r'''
        x=250; step(0.5); _,first=playing(); first:Stop()
        step(0.5); count=#spawned; n=playing()
        ''')
        self.assertEqual(lua.globals().count, 2)
        self.assertEqual(lua.globals().n, 1)

    def test_guard_a_missing_asset_is_named_once_and_never_throws(self):
        lua = self.run_lua([zone('hum', 0, 500, fade=0)], r'''
        x=250; step(5); n=playing(); lines=#reports; first=reports[1]
        ''', loader='function(asset) return nil end')
        g = lua.globals()
        self.assertEqual(g.n, 0)
        self.assertEqual(g.lines, 1)
        self.assertEqual(g.first, 'MAP_ZONES_NO_ASSET|id=hum')

    def test_guard_the_cost_per_check_is_bounded(self):
        # Many wedge zones whose boxes hold the camera but whose planes don't: the check stops at its plane budget,
        # names it once and keeps its last answer.
        diagonal = [0.7071067811865476, 0.7071067811865476, 0, 0]  # x + y <= 0
        wedge = [[-100, -100, -100], [-100, -100, 100], [100, -100, -100], [100, -100, 100],
                 [-100, 100, -100], [-100, 100, 100]]
        planes = [diagonal, [-1, 0, 0, 100], [0, -1, 0, 100], [0, 0, -1, 100]] + [[0, 0, 1, 100]] * 56
        many = []
        for index in range(512):
            row = zone(f'z{index}', -100, 100, fade=0)
            row['hull'] = {'pieces': [wedge], 'planes': [planes]}
            many.append(row)
        lua = self.run_lua(many, r'''
        x=50; step(1); lines=#reports; first=reports[1]; n=playing()
        ''')
        g = lua.globals()
        self.assertEqual(g.lines, 1)
        self.assertEqual(g.first, 'MAP_ZONES_BUDGET|zones=512')
        self.assertEqual(g.n, 0)


    def test_guard_a_dead_fading_sound_frees_its_place(self):
        # Four sounds fading out whose components die are dropped at once; a fifth zone's sound then fades out
        # normally instead of being cut to make room.
        zones = [zone(f'z{i}', i * 1000, i * 1000 + 500, fade=600) for i in range(6)]
        lua = self.run_lua(zones, r'''
        for i=0,4 do x=i*1000+250; step(0.5) end
        for i=1,4 do spawned[i]:Stop() end
        step(0.5)
        x=5250; step(0.5)
        fifth=spawned[5].playing
        ''')
        self.assertTrue(lua.globals().fifth)

    def test_guard_crossing_a_doorway_turns_the_same_fade_around(self):
        lua = self.run_lua([zone('hum', 0, 500, fade=2)], r'''
        x=250; step(3); _,voice=playing(); full=voice.volume
        x=-1000; step(1); out=voice.volume
        x=250; step(0.25); back=voice.volume
        step(0.5); rising=voice.volume
        count=#spawned; same=(select(2,playing())==voice)
        ''')
        g = lua.globals()
        self.assertAlmostEqual(g.full, 1.0)
        self.assertLess(g.out, 0.8)
        self.assertGreater(g.out, 0.2)
        # No jump: the fade turns around from where it was.
        self.assertLess(abs(g.back - g.out), 0.2)
        self.assertGreater(g.rising, g.back)
        self.assertEqual(g.count, 1)
        self.assertTrue(g.same)


    HELD_BODY = r'''
    x=250; step(0.5); _,first=playing()
    first.name='SomethingElse 9'; first.calls=0
    step(1); reused_calls=first.calls; count=#spawned; n=playing()
    '''

    def test_guard_a_reused_component_slot_is_never_called(self):
        # The component's slot comes back as another object (same table, other full name): the voice counts as
        # ended, the new object is never called, and the zone's sound starts again on a new component.
        lua = self.run_lua([zone('hum', 0, 500, fade=0)], self.HELD_BODY)
        g = lua.globals()
        self.assertEqual(g.reused_calls, 0)
        self.assertEqual(g.count, 2)

    def test_guard_a_world_change_drops_voices_without_calling_them(self):
        lua = self.run_lua([zone('hum', 0, 500, fade=0)], r'''
        x=250; step(0.5); _,old=playing(); old.calls=0
        set_world(2); step(0.05); old_calls=old.calls
        ''')
        self.assertEqual(lua.globals().old_calls, 0)

    def test_undo_proof_the_held_guard_fails_without_the_name_check(self):
        undone = HELPER.replace("valid(k.o) and full_name(k.o)==k.name", "valid(k.o)")
        self.assertNotEqual(undone, HELPER)
        lua = self.run_lua([zone('hum', 0, 500, fade=0)], self.HELD_BODY, helper=undone)
        self.assertGreater(lua.globals().reused_calls, 0)


@unittest.skipUnless(LuaRuntime, 'Lua 5.4 test runtime required')
class InteriorTests(unittest.TestCase):
    def simulate(self, body, setup=''):
        from test_map_sound_player import FAKES

        settings = dict(exterior_volume=0.25, exterior_time_s=1, exterior_lpf=0.4, exterior_lpf_time_s=2,
                        interior_volume=0.5, interior_time_s=0.5, interior_lpf=0.2, interior_lpf_time_s=1)
        rooms = document(zone('hall', 0, 100, kind='reverb', clip=None, reverb=REVERB, interior=settings),
                         zone('inner', 75, 90, priority=1, kind='reverb', clip=None, reverb=REVERB,
                              interior=dict(settings, exterior_volume=0.1, exterior_time_s=0)))
        zones = client_entry.map_sound_zones(rooms, WAVES)[0]
        runtime = LuaRuntime()
        runtime.globals().factory = runtime.execute(SOURCE)[0]
        runtime.execute(FAKES + '\nlocal zones=' + client_entry.pack_lua(zones) + r'''
        local env={valid=function(o) return type(o)=='table' end,
            report=function(line) reports[#reports+1]=line end, signature=function() end}
        function game:IsA() return true end
        function game:GetTimeSeconds() return -1 end  -- Water discovery can wait.
        function gs:GetFullName() return 'MapRoom' end
        local original=game.SpawnSoundAtLocation
        function game:SpawnSoundAtLocation(...)
            local c=original(self,...)
            function c:SetLowPassFilterEnabled(on) self.filtered=on end
            function c:SetLowPassFilterFrequency(hz) self.hz=hz end
            return c
        end
        function gs:HasMatchEnded() return ended==true end
        local function row(id,position)
            return {id=id,choices={{asset=id,weight=1}},x=position,y=0,z=0,
                    volume={1,1},pitch={1,1},mode='continuous'}
        end
        local map={map_zones=zones,map_sounds={row('out',-100),row('in',50),row('global',0)}}
        map.map_sounds[3].everywhere=true
        ''' + setup + r'''
        map.world='MapRoom'
        env.descriptors={map}
        local tick=factory(env)
        local function step(t,pos)
            now,x=t,pos
            tick(gs,pc)
        end
        local function eq(a,b) assert(a and math.abs(a-b)<0.0001,tostring(a)..' vs '..b) end
        ''' + body)

    def test_guard_two_way_room_and_filter_fades(self):
        self.simulate(r'''
        step(0,50)
        local out,inside,global=table.unpack(spawned)
        local outside_hz=40000*math.sin(math.pi*0.4/8)
        eq(out.volume,0.25);assert(out.filtered);eq(out.hz,outside_hz)
        eq(inside.volume,1);eq(global.volume,1);assert(not inside.filtered and not global.filtered)
        step(0.25,-1);step(0.75,-1)
        eq(out.volume,0.625);eq(out.hz,outside_hz+0.25*(20000-outside_hz))
        eq(inside.volume,0.5);eq(inside.hz,10000+20000*math.sin(math.pi*0.2/8))
        step(2.25,-1);eq(out.volume,1);assert(not out.filtered)
        step(2.5,50);step(2.75,50)
        eq(out.volume,0.8125);eq(inside.volume,0.75)
        step(3,-1);step(3.5,-1)
        eq(out.volume,0.8125);eq(inside.volume,0.5)
        assert(#spawned==3);tick(nil);assert(playing()==0)
        ''')

    def test_guard_priority_and_cue_tracks_keep_distance_gain(self):
        self.simulate(r'''
        step(0,80)
        eq(spawned[1].volume,0.1*0.5)
        eq(spawned[2].volume,0.5*0.1*0.8)
        assert(spawned[2].filtered)
        eq(spawned[2].hz,40000*math.sin(math.pi*0.2/8))
        step(0.25,50);step(2.25,50)
        eq(spawned[1].volume,0.25*(1-150/360))
        eq(spawned[2].volume,0.8);assert(not spawned[2].filtered)
        set_world(9);step(3,-50)
        eq(spawned[4].volume,1-50/360);assert(not spawned[4].filtered)
        ''', r'''
        map.map_sounds[1].inner,map.map_sounds[1].outer=0,360
        map.map_sounds[2].event='cue'
        map.map_sound_plans={cue={v=0.8,p=1,root={k='wave',a='hum',hold=true,tp=1}}}
        ''')

    def test_transition_through_an_unfiltered_zone_does_not_restart_audio(self):
        self.simulate(r'''
        step(0,50);eq(spawned[1].volume,0.25)
        step(0.25,-1);step(0.5,80);step(1.25,80)
        eq(spawned[1].volume,1);assert(#spawned==3)
        for _,line in ipairs(reports) do assert(not line:find('MAP_SOUNDS_ERROR')) end
        ''', 'zones[1].interior=nil')

    def test_guard_filters_reset_at_match_end_and_on_reentry(self):
        self.simulate(r'''
        step(0,50);local out=spawned[1]
        eq(out.volume,0.25);assert(out.filtered)
        ended=true;step(0.25,50)
        eq(out.volume,1);assert(not out.filtered)
        ended=false;step(0.5,50)
        eq(out.volume,0.25);assert(out.filtered)
        ''')

    def test_guard_filter_failure_keeps_gain_and_never_calls_a_reused_voice(self):
        self.simulate(r'''
        step(0,50);step(1,50)
        eq(spawned[1].volume,0.25);eq(spawned[2].volume,1)
        local errors=0
        for _,line in ipairs(reports) do if line:match('^MAP_ZONES_FILTER_UNAVAILABLE') then errors=errors+1 end end
        assert(errors==1)
        ''', r'''
        function env.signature(path)
            if path:find('LowPassFilter') then error('unsupported') end
        end
        ''')
        self.simulate(r'''
        step(0,-1)
        local first=spawned[1]
        function first:GetFullName() return 'Other' end
        function first:SetLowPassFilterFrequency() touched=true end
        step(0.25,50);step(0.5,50);assert(not touched)
        ''')


class ZoneShippingTests(unittest.TestCase):
    def test_the_factory_plays_and_clears_zones_with_the_other_map_sounds(self):
        factory = SOURCE[SOURCE.index('local function factory(env)'):]
        self.assertIn('local map_zones,clear_map_zones=map_zone_player(env,load)', factory)
        self.assertIn('clear_map_sounds();clear_map_zones();clear_underwater()', factory)
        self.assertIn("pcall(map_zones,game_state,pc,descriptor)", factory)
        self.assertIn("report('MAP_ZONES_ERROR|'", factory)


if __name__ == '__main__':
    unittest.main()
