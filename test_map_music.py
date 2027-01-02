from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, call

from lupa.lua54 import LuaRuntime

from client_entry import T2_EXIT_START_TIMES, TA_VEHICLE_SOUNDS, write_map_definitions
from community_maps import MapDefinition
from map_soundtracks import REMOTE_TRACKS, _play_soundtracks, fetch_track
from tools.build_starter_update import soundtrack_entry


# pack-asset-in-memory (T3FrontEndClient#1188): the community loader looks in memory first. These tests follow the
# first load of each music asset, so nothing of ours is in memory yet; other paths keep the test's own answer.
NOT_IN_MEMORY = (
    "local StaticFindObject=(function(base) return function(path)\n"
    " if type(path)=='string' and path:find('^/Game/Community/') then return nil end\n"
    " if base then return base(path) end\n"
    "end end)(StaticFindObject)\n"
)

class NativeSoundtrackLifecycleTests(unittest.TestCase):
    def test_match_requests_control_playback_and_clear_readiness(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            first, second = run / 'first.mp3', run / 'second.mp3'
            first.touch()
            second.touch()
            request = run / 'map-soundtrack-request'
            ready = run / 'map-soundtrack-ready'
            request.write_text('music 400 1', encoding='ascii')
            device = Mock(opened=False)
            device.open.side_effect = lambda _: setattr(device, 'opened', True)
            device.close.side_effect = lambda: setattr(device, 'opened', False)
            device.finished.side_effect = (True, False, False)
            stop = Mock()
            stop.is_set.side_effect = (False, False, False, False, False, True)
            polls = iter(('music 600 1', 'music 600 0', 'music 600 1', 'unknown 0 1', None))

            def advance(_):
                update = next(polls)
                if update is not None:
                    self.assertTrue(ready.read_text(encoding='ascii').startswith('music '))
                    request.write_text(update, encoding='ascii')
                else:
                    self.assertFalse(ready.exists())

            stop.wait.side_effect = advance
            _play_soundtracks(run, {'music': [first, second]}, stop, device)

            self.assertEqual(device.open.call_args_list, [call(first), call(second)])
            self.assertEqual(device.volume.call_args_list, [call(400), call(600)])
            self.assertEqual(device.play.call_count, 3)
            device.pause.assert_called_once_with()
            self.assertFalse(device.opened)
            self.assertFalse(ready.exists())


ROOT = Path(__file__).resolve().parent
MAP = MapDefinition('HildebrandT2', 'Hildebrand', 'HildebrandT2', 'Arena_HildebrandT2_P')
SOURCE = '/Game/Community/HildebrandT2/Audio/'
DESCRIPTOR = """
return {format=1,map_id="HildebrandT2", package="%s", world="%s",
        music={track="%s"}, sound_set="T2"}
"""
PLAYBACK = r'''

local function object(id)
 local o={id=id}
 function o:GetAddress() return self.id end
 function o:GetFullName() return self.full_name or ('Object '..self.id) end
 return o
end
local busPath='/Game/Audio/Submixes/MUS_Game_Submix.MUS_Game_Submix'
local bus=object(1)
function bus:GetFullName() return 'SoundSubmix '..busPath end
function bus:SetSubmixOutputVolume(_,gain) bus.gain=gain end
local world=object(2)
pc=object(3)
function pc:GetWorld() return world end
gs=object(4)
local phase='GamePhase.GameplayStartPhase'
local ended=false
function set_phase(value) phase=value end
function end_match(value) ended=value end
function gs:HasMatchEnded() return ended end
gs.r_GameplayPhaseInfo={Phase={TagName={ToString=function() return phase end}}}
function gs:GetFullName() return '/Game/TestWorld.TestWorld:PersistentLevel.GameState' end
local function valid(x) return type(x)=='table' end
local function same_object(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
local function signature() end
local reports={}
local function report(line) reports[#reports+1]=line end
local function wave(path, submix)
 local a={bEnableBaseSubmix=true,SoundSubmixObject=submix}
 function a:GetFullName() return 'SoundWave '..path end
 function a:GetAddress() return path end  -- as every engine object has
 function a:HasAnyFlags() return false end  -- loaded whole (pack-asset-whole)
 function a:HasAnyInternalFlags() return false end
 return a
end
local sounds={
 ['/Game/Community/Test/Override.Override']=wave('/Game/Community/Test/Override.Override', {}),
 ['/Game/Community/Test/Selected.Selected']=wave('/Game/Community/Test/Selected.Selected', bus),
 ['/Game/Community/Test/Default.Default']=wave('/Game/Community/Test/Default.Default',bus),
}
local scan_path='/Game/Community/Test/Selected.Selected'
local scan_count=0
local function LoadAsset(path)
 if path==scan_path and scan_count==0 then return nil,false end
 return path==busPath and bus or sounds[path]
end
local registry={}
function registry:ScanFilesSynchronous(paths,force)
 assert(#paths==1 and paths[1]=='/Game/Community/Test/Selected.uasset' and force==false)
 scan_count=scan_count+1
end
local helpers={}
function helpers:GetAssetRegistry() return registry end
function scanned_files() return scan_count end
local function component(id,sound)
 local c=object(id)
 c.active,c.Sound=true,sound
 function c:GetWorld() return world end
 function c:IsPlaying() return self.active end
 function c:Stop() self.active=false end
 function c:SetVolumeMultiplier(gain) self.gain=gain end
 function c:SetPaused(value) self.paused=value end
 return c
end
stock=component(5,wave('/Game/Audio/Stock.Stock',bus))
effect=component(6,wave('/Game/Audio/Effects.Effects',nil))
local function FindAllOf() return {stock,effect,last} end
local creates=0
playing={}
local statics={}
function statics:SpawnSound2D(context,sound,volume,pitch,start,concurrency,persist,destroy)
 assert(context==pc and volume>=0 and persist==false and destroy==true)
 creates=creates+1
 last=component(6+creates,sound)
 last.gain=volume
 playing[#playing+1]=last
 return last
end
local function loaded(path)
 if path=='/Script/AssetRegistry.Default__AssetRegistryHelpers' then return helpers end
 return statics
end
local mapDefinitions={test={world='/Game/TestWorld.TestWorld:',music_route='t2_desert',
 music_candidates={
   {asset='/Game/Community/Test/Override.Override',volume=0.4,pitch=1},
   {asset='/Game/Community/Test/Selected.Selected',volume=0.8,pitch=1},
   {asset='/Game/Community/Test/Default.Default',volume=1,pitch=1},
 } }}
function remove_declaration() mapDefinitions.test.music_route,mapDefinitions.test.music_candidates=nil,nil end
function mute_level() return bus.gain end
function use_legacy() mapDefinitions.test.music_candidates=nil end
function replace_world() world=object(19) end

'''
# The real held-object helper (FIX(music-objects-held), #922): the music keeps its objects through it.
_CLIENT = (Path(__file__).parent / 'lua/client.lua').read_text(encoding='utf-8')
PLAYBACK += _CLIENT[_CLIENT.index('local function object_name'):_CLIENT.index('local function reconcile_score_bar')]



class MapMusicTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root/'lua').mkdir()
        self.run = self.root/'run'
        self.run.mkdir()
        shutil.copyfile(ROOT/'lua/community_maps.lua', self.root/'lua/community_maps.lua')

    def row(self, name, raw):
        path = self.root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return {'path': name, 'bytes': len(raw), 'sha256': sha256(raw).hexdigest()}

    def test_verified_descriptor_layers_native_tracks(self):
        event = 'AUD_MUS.Level.Desert'
        selected = {
            'format': 1, 'kind': 'pack', 'set': 'T2',
            'events': [{'id': event, 'category': 'mus',
                        'graph': {'kind': 'looping', 'children': [
                            {'kind': 'wave', 'asset': SOURCE+'Selected'}]}}],
            'bindings': {'music.match': {'event': event, 'pitch': 0.9}},
        }
        default = {
            'format': 1, 'kind': 'pack', 'set': 'T3',
            'bindings': {'music.match': {'assets': [SOURCE+'Silent', SOURCE+'Default'],
                                         'weights': [0, 1]}},
        }
        override = {
            'format': 1, 'kind': 'map-override', 'set': 'T2', 'map_id': MAP.id,
            'bindings': {'music.match': {'asset': SOURCE+'Override.Override', 'volume': 0.4}},
        }
        world = f'{MAP.package}.{MAP.level}:'
        descriptor = DESCRIPTOR % (MAP.package, world, 'music.match')
        files = [
            self.row(f'lua/{MAP.id}/objectives.lua', descriptor.encode()),
            self.row('sound-packs/T2/pack.json', json.dumps(selected).encode()),
            self.row('sound-packs/T3/pack.json', json.dumps(default).encode()),
            self.row(f'sound-packs/maps/{MAP.id}/override.json', json.dumps(override).encode()),
        ]
        path = write_map_definitions(self.root, self.run, {MAP.id: MAP}, MAP, {'files': files})
        result = LuaRuntime().execute(path.read_text(encoding='utf-8'))[MAP.id]
        self.assertIsNone(result.music_route)
        self.assertEqual([item.asset for item in result.music_candidates.values()],
                         [SOURCE+f'{name}.{name}' for name in ('Override', 'Selected')])
        self.assertAlmostEqual(result.music_candidates[1].volume, 0.4)
        self.assertAlmostEqual(result.music_candidates[2].pitch, 0.9)

    def test_ta_vehicles_without_liquids_require_exact_inventory_and_keep_author_bindings(self):
        descriptor = (DESCRIPTOR % (MAP.package, f'{MAP.package}.{MAP.level}:', 'music.match')).replace(
            'sound_set="T2"', 'sound_set="TA"')
        files = [self.row(f'lua/{MAP.id}/objectives.lua', descriptor.encode())]
        prefix = '/Game/Community/SoundPacks/TA/ENV/'
        waves = [{'asset': prefix + suffix, 'object_path': suffix.replace('/SW_', '/').replace('/', '.')}
                 for suffix in TA_VEHICLE_SOUNDS.values()]
        broken = 'vehicle.assault_tank.engine'
        next(w for w in waves if w['asset'] == prefix + TA_VEHICLE_SOUNDS[broken])['object_path'] = 'other'
        custom = 'vehicle.scout_flier.boost'
        pack = {'format': 1, 'kind': 'pack', 'set': 'TA', 'pack': 'TA-ENV', 'pack_type': 'ENV',
                'waves': [None, {'asset': []}, *waves], 'bindings': {custom: {'asset': SOURCE+'PackBoost'}}}
        override = {'format': 1, 'kind': 'map-override', 'set': 'TA', 'map_id': MAP.id,
                    'bindings': {custom: {'asset': SOURCE+'MapBoost'}}}
        files.append(self.row(f'sound-packs/maps/{MAP.id}/override.json', json.dumps(override).encode()))
        name = 'sound-packs/TA-ENV/pack.json'
        raw = json.dumps(pack).encode()
        (self.run/name).parent.mkdir(parents=True)
        (self.run/name).write_bytes(raw)
        downloaded = [{'path': name, 'bytes': len(raw), 'sha256': sha256(raw).hexdigest()}]
        path = write_map_definitions(self.root, self.run, {MAP.id: MAP}, MAP, {'files': files},
                                     sound_packs=downloaded)
        result = LuaRuntime().execute(path.read_text(encoding='utf-8'))[MAP.id]
        self.assertEqual(result.sound_set, 'TA')
        self.assertEqual(len(TA_VEHICLE_SOUNDS), 17)
        self.assertIsNone(result.resolve_sound(broken))
        for key, suffix in TA_VEHICLE_SOUNDS.items():
            if key not in (broken, custom):
                self.assertEqual(result.resolve_sound(key)[1].asset, prefix + suffix + '.' + suffix.split('/')[-1])
        self.assertEqual([item.asset for item in result.resolve_sound(custom).values()],
                         [SOURCE+'MapBoost.MapBoost', SOURCE+'PackBoost.PackBoost'])

    def test_staged_t2_vehicle_audio_only_fills_missing_ta_vehicle_set(self):
        from unittest.mock import patch
        variant = 'vehicle.scout_flier.engine'
        custom = 'vehicle.assault_tank.boost'
        folder = '/Game/Community/SoundPacks/T2/ENV/Vehicles/'
        def wave(name, looping):
            return dict(asset=folder+'SW_'+name, object_path='audio/fx/vehicles/'+name+'.wav',
                        properties={'looping': looping})

        staged = {'format': 1, 'kind': 'pack', 'set': 'T2', 'pack': 'T2-ENV', 'pack_type': 'ENV',
                  'waves': [None, wave('outrider_engine', True), wave('shrike_engine', True),
                            wave('tank_engine', False), wave('outrider_boost', False),
                            dict(wave('shrike_boost', False), object_path='other'), wave('tank_boost', False),
                            wave('mount', False), wave('mount_dis', False), wave('shrike_blaster', False)],
                  'bindings': {'liquid.water.enter': {'asset': SOURCE+'Water'}}}
        name = 'sound-packs/T2-ENV/pack.json'
        pack = self.row(name, json.dumps(staged).encode())
        override = {'format': 1, 'kind': 'map-override', 'set': 'TA', 'map_id': MAP.id,
                    'bindings': {custom: {'asset': SOURCE+'Preferred'}}}
        custom_row = self.row(f'sound-packs/maps/{MAP.id}/override.json', json.dumps(override).encode())
        ta = {'format': 1, 'kind': 'pack', 'set': 'TA', 'pack': 'TA-ENV', 'pack_type': 'ENV',
              'bindings': {variant: {'asset': SOURCE+'Authored'}}}
        ta_row = self.row('sound-packs/TA-ENV/pack.json', json.dumps(ta).encode())
        def generate(label, items, vehicle=True, choice='TA'):
            run = self.run/label
            run.mkdir()
            text = (DESCRIPTOR % (MAP.package, f'{MAP.package}.{MAP.level}:', 'music.match')).replace(
                'sound_set="T2"', f'sound_set="{choice}"')
            files = [self.row(f'lua/{MAP.id}/objectives.lua', text.encode()), *items]
            rows = {'gameplay': {'vehicles': {'scout_flier': {}}} if vehicle else {}, 'models': {}}
            with patch('asset_packs.match_rows', return_value=rows):
                path = write_map_definitions(self.root, run, {MAP.id: MAP}, MAP, {'files': files},
                                             asset_packs={}, workspace=self.root)
            return LuaRuntime().execute(path.read_text('utf-8'))[MAP.id]

        row = generate('fallback', [pack, custom_row])
        self.assertIsNone(row.sound_set)
        self.assertIsNone(row.resolve_sound(variant))
        self.assertIsNone(row.resolve_sound('liquid.water.enter'))
        self.assertIsNone(row.resolve_vehicle_sound('liquid.water.enter'))
        self.assertEqual(row.resolve_vehicle_sound(custom)[1].asset, SOURCE+'Preferred.Preferred')
        for key, sound in ((variant, 'shrike_engine'), ('vehicle.grav_cycle.engine', 'outrider_engine'),
                           ('vehicle.grav_cycle.boost', 'outrider_boost'), ('ui.vehicle.enter', 'mount'),
                           ('ui.vehicle.exit', 'mount_dis'), ('vehicle.scout_flier.fire', 'shrike_blaster')):
            self.assertEqual(row.resolve_vehicle_sound(key)[1].asset, folder+f'SW_{sound}.SW_{sound}')
        self.assertIsNone(row.resolve_vehicle_sound('vehicle.assault_tank.engine'))
        self.assertIsNone(row.resolve_vehicle_sound('vehicle.scout_flier.boost'))
        self.assertIsNone(generate('disabled', [pack], vehicle=False).resolve_vehicle_sound)
        self.assertIsNone(generate('no-pack', []).resolve_vehicle_sound)
        self.assertIsNone(generate('tampered', [dict(pack, sha256='0'*64)]).resolve_vehicle_sound)
        preferred = generate('both', [pack, ta_row])
        self.assertIsNone(preferred.resolve_vehicle_sound)
        self.assertEqual(preferred.resolve_sound(variant)[1].asset, SOURCE+'Authored.Authored')
        t2 = generate('t2', [pack], choice='T2')
        self.assertIsNone(t2.resolve_vehicle_sound)
        self.assertEqual(t2.resolve_sound(variant)[1].asset, folder+'SW_shrike_engine.SW_shrike_engine')

    def test_downloaded_packs_beside_the_session_select_the_maps_set(self):
        """Packs the Starter downloaded (#117) are staged as run/sound-packs/<id>/pack.json, not in the package."""
        splash = 'liquid.water.enter.easy'
        descriptor = DESCRIPTOR % (MAP.package, f'{MAP.package}.{MAP.level}:', 'music.match')
        files = [self.row(f'lua/{MAP.id}/objectives.lua', descriptor.encode())]
        pack = {'format': 1, 'kind': 'pack', 'set': 'T2', 'pack': 'T2-ENV', 'pack_type': 'ENV',
                'bindings': {splash: {'asset': SOURCE+'DownloadedSplash'}}}
        raw = json.dumps(pack).encode()
        name = 'sound-packs/T2-ENV/pack.json'
        (self.run/name).parent.mkdir(parents=True)
        (self.run/name).write_bytes(raw)
        downloaded = [{'path': name, 'bytes': len(raw), 'sha256': sha256(raw).hexdigest()}]
        path = write_map_definitions(self.root, self.run, {MAP.id: MAP}, MAP, {'files': files},
                                     sound_packs=downloaded)
        result = LuaRuntime().execute(path.read_text(encoding='utf-8'))[MAP.id]
        self.assertEqual(result.sound_set, 'T2')
        self.assertEqual([item.asset for item in result.resolve_sound(splash).values()],
                         [SOURCE+'DownloadedSplash.DownloadedSplash'])

        rerun = self.run/'tampered'
        (rerun/name).parent.mkdir(parents=True)
        (rerun/name).write_bytes(raw.replace(b'Downloaded', b'Tampered!!'))
        path = write_map_definitions(self.root, rerun, {MAP.id: MAP}, MAP, {'files': files}, sound_packs=downloaded)
        result = LuaRuntime().execute(path.read_text(encoding='utf-8'))[MAP.id]
        self.assertIsNone(result.sound_set)  # a changed descriptor falls back to retail T3

    def test_released_t2_exit_offsets_follow_only_the_measured_waves(self):
        prefix = '/Game/Community/SoundPacks/T2/ENV/Armor/'
        medium, light = prefix + 'SW_general_water_exit', prefix + 'SW_general_water_exit2'
        entry = prefix + 'SW_general_water_smallsplash'
        exit_event = 'liquid.water.exit'
        entry_event = 'liquid.water.enter.easy'
        descriptor = DESCRIPTOR % (MAP.package, f'{MAP.package}.{MAP.level}:', 'music.match')
        package = {'files': [self.row(f'lua/{MAP.id}/objectives.lua', descriptor.encode())]}
        pack = {'format': 1, 'kind': 'pack', 'set': 'T2', 'pack': 'T2-ENV', 'pack_type': 'ENV',
                'bindings': {exit_event + '.medium': {'asset': medium},
                             exit_event + '.light': {'asset': light},
                             entry_event: {'asset': entry}}}
        raw, name = json.dumps(pack).encode(), 'sound-packs/T2-ENV/pack.json'
        for changed in (False, True):
            with self.subTest(changed=changed):
                run = self.run / str(changed)
                (run / name).parent.mkdir(parents=True)
                (run / name).write_bytes(raw)
                downloaded = [{'path': name, 'bytes': len(raw), 'sha256': sha256(raw).hexdigest()}]
                for wave, (bulk_hash, export_hash, _) in T2_EXIT_START_TIMES.items():
                    stem = prefix.replace('/Game/', 'content/') + wave
                    for ext, digest in (('ubulk', bulk_hash), ('uexp', export_hash)):
                        if changed and wave == 'SW_general_water_exit' and ext == 'uexp':
                            digest = '0' * 64
                        downloaded.append({'path': f'{stem}.{ext}', 'bytes': 1, 'sha256': digest})
                path = write_map_definitions(self.root, run, {MAP.id: MAP}, MAP, package, sound_packs=downloaded)
                result = LuaRuntime().execute(path.read_text(encoding='utf-8'))[MAP.id]
                medium_cue = result.resolve_sound(exit_event, exit_event + '.medium')[1]
                light_cue = result.resolve_sound(exit_event, exit_event + '.light')[1]
                entry_cue = result.resolve_sound(entry_event)[1]
                self.assertEqual(medium_cue.asset, medium + '.SW_general_water_exit')
                self.assertEqual(light_cue.asset, light + '.SW_general_water_exit2')
                self.assertEqual(medium_cue.start_time, None if changed else 0.060)
                self.assertEqual(light_cue.start_time, 0.020)
                self.assertIsNone(entry_cue.start_time)

    def test_split_packs_resolve_separately_and_cannot_fill_another_pack_type(self):
        splash = 'liquid.water.enter.easy'
        descriptor = DESCRIPTOR % (MAP.package, f'{MAP.package}.{MAP.level}:', 'music.match')
        for kinds in (('ENV',), ('MUS',), ('ENV', 'MUS'), ('ENV', 'invalid-MUS')):
            with self.subTest(kinds=kinds):
                files = [self.row(f'lua/{MAP.id}/objectives.lua', descriptor.encode())]
                legacy = {'format': 1, 'kind': 'pack', 'set': 'T2',
                          'bindings': {'music.match': {'asset': SOURCE+'LegacyMusic'},
                                       splash: {'asset': SOURCE+'LegacySplash'}}}
                files.append(self.row('sound-packs/T2/pack.json', json.dumps(legacy).encode()))
                for name in kinds:
                    kind = name.removeprefix('invalid-')
                    pack = {'format': 1, 'kind': 'pack', 'set': 'T2',
                            'pack': f'T2-{kind}', 'pack_type': 'VOX' if name.startswith('invalid') else kind,
                            'bindings': {'music.match': {'asset': SOURCE+kind+'Music'},
                                         splash: {'asset': SOURCE+kind+'Splash'}}}
                    files.append(self.row(f'sound-packs/T2-{kind}/pack.json', json.dumps(pack).encode()))
                run = self.run / '-'.join(kinds)
                run.mkdir()
                path = write_map_definitions(self.root, run, {MAP.id: MAP}, MAP, {'files': files})
                result = LuaRuntime().execute(path.read_text(encoding='utf-8'))[MAP.id]

                if 'ENV' in kinds:
                    self.assertEqual(result.sound_set, 'T2')
                    sounds = result.resolve_sound(splash)
                    self.assertEqual([item.asset for item in sounds.values()], [SOURCE+'ENVSplash.ENVSplash'])
                    self.assertIsNone(result.resolve_sound('music.match'))
                else:
                    self.assertIsNone(result.sound_set)
                    self.assertIsNone(result.resolve_sound)
                if 'MUS' in kinds:
                    self.assertEqual([item.asset for item in result.music_candidates.values()],
                                     [SOURCE+'MUSMusic.MUSMusic'])
                else:
                    self.assertIsNone(result.music_candidates)

    def test_first_t2_env_pack_exposes_verified_loops_and_footsteps(self):
        from client_entry import verified_sound_packs

        root = '/Game/Community/SoundPacks/T2/ENV/Armor/'
        existing = {'liquid.water.enter.medium': {'asset': root + 'SW_water'}}
        cases = [('armor.jet.underwater', 'thrust_uw', True), ('armor.underwater.bubbles', 'bubbletrail2', True)]
        cases.extend([('armor.underwater.breath', 'breath_uw', True),
                      ('armor.underwater.breath.female', 'breath_fem_uw', True),
                      ('armor.underwater.breath.bioderm', 'breath_bio_uw', True)])
        for foot in ('lf', 'rf'):
            for weight, prefix in (('light', 'light'), ('medium', 'med'), ('heavy', 'heavy')):
                for depth in ('water', 'uw'):
                    cases.append((f'armor.footstep.{weight}.{depth}.{foot}', f'{prefix}_{foot.upper()}_{depth}', False))
            cases.append((f'armor.footstep.light.wade.{foot}', f'light_{foot.upper()}_wade', False))
        for event, source, looping in cases:
            asset = root + f'SW_{source}'
            wave = {'object_path': f'audio/fx/armor/{source}.wav', 'asset': asset, 'properties': {'looping': looping}}
            for name, waves, explicit, expected in (
                ('published', [wave], {}, f'{asset}.SW_{source}'),
                ('missing', [], {}, None),
                ('wrong_loop', [{**wave, 'properties': {'looping': not looping}}], {}, None),
                ('wrong_path', [{**wave, 'object_path': 'other.wav'}], {}, None),
                ('bound', [wave], {event: {'asset': root + 'SW_new'}}, root + 'SW_new.SW_new'),
            ):
                with self.subTest(event=event, name=name):
                    pack = {'format': 1, 'kind': 'pack', 'set': 'T2', 'pack': 'T2-ENV', 'pack_type': 'ENV',
                            'waves': waves, 'bindings': {**existing, **explicit}}
                    path = 'sound-packs/T2-ENV/pack.json'
                    row = self.row(path, json.dumps(pack).encode())
                    catalog = verified_sound_packs(self.root, {path: row}, [])
                    binding = catalog['packs']['T2']['ENV']['bindings'].get(event, {})
                    self.assertEqual(binding.get('asset'), expected)

    def test_mus_playlist_keeps_the_existing_windows_route(self):
        playlist = 'playlist_t1_4'
        asset = '/Game/Community/SoundPacks/T1/MUS/Playlist4'
        descriptor = DESCRIPTOR % (MAP.package, f'{MAP.package}.{MAP.level}:', 'unused')
        descriptor = descriptor.replace('track="unused"', 'playlist="t1",first=4')
        descriptor = descriptor.replace('sound_set="T2"', 'sound_set="T1"')
        authored = self.row(f'lua/{MAP.id}/objectives.lua', descriptor.encode())
        pack = {'format': 1, 'kind': 'pack', 'set': 'T1', 'pack': 'T1-MUS', 'pack_type': 'MUS',
                'events': [{'id': playlist, 'graph': {'kind': 'wave', 'asset': asset}}]}
        packaged = self.row('sound-packs/T1-MUS/pack.json', json.dumps(pack).encode())

        for name, files in (('installed', [authored, packaged]), ('missing', [authored])):
            with self.subTest(name=name):
                run = self.run / name
                run.mkdir()
                path = write_map_definitions(self.root, run, {MAP.id: MAP}, MAP, {'files': files})
                result = LuaRuntime().execute(path.read_text(encoding='utf-8'))[MAP.id]

                self.assertEqual(result.music_route, playlist)
                if name == 'installed':
                    self.assertEqual(result.music_candidates[1].asset, f'{asset}.Playlist4')
                else:
                    self.assertIsNone(result.music_candidates)

    def test_resolves_armor_specific_and_generic_liquid_bindings_within_each_layer(self):
        event = 'liquid.water.enter.easy'
        source = 'AUD_LIQUID.Splash'
        override = {
            'format': 1, 'kind': 'map-override', 'set': 'TA', 'map_id': MAP.id,
            'bindings': {event: {'asset': SOURCE+'MapSplash'}},
            'ambient_playback': 'runtime',
            'ambients': [{'position_cm': [10, 20, 30], 'event': source},
                         {'position_cm': [0, 0, 0], 'ambient': {'slots': [
                             {'asset': SOURCE+'Wind', 'volume_scale': 0.5, 'pitch_scale': 0.75},
                             {'asset': SOURCE+'Unsafe', 'pitch_scale': True},
                             {'asset': SOURCE+'Unsafe', 'volume_scale': -1},
                             {'asset': SOURCE+'Birds', 'weight': 2},
                         ]}}],
        }
        selected = {
            'format': 1, 'kind': 'pack', 'set': 'TA',
            'bindings': {event+'.light': {'event': source, 'pitch': 1.3}},
            'events': [{'id': source, 'category': 'env',
                        'graph': {'kind': 'random', 'properties': {'Weights': [0, 1]}, 'children': [
                            {'kind': 'wave', 'asset': SOURCE+'SilentSplash'},
                            {'kind': 'wave', 'asset': SOURCE+'SelectedSplash'},
                        ]}}],
        }
        default = {'format': 1, 'kind': 'pack', 'set': 'T3',
                   'bindings': {event: {'asset': SOURCE+'DefaultSplash'}}}
        descriptor = (DESCRIPTOR % (MAP.package, f'{MAP.package}.{MAP.level}:', 't2-desert')).replace(
            'sound_set="T2"', 'sound_set="TA"')
        files = [
            self.row(f'lua/{MAP.id}/objectives.lua', descriptor.encode()),
            self.row(f'sound-packs/maps/{MAP.id}/override.json', json.dumps(override).encode()),
            self.row('sound-packs/TA/pack.json', json.dumps(selected).encode()),
            self.row('sound-packs/T3/pack.json', json.dumps(default).encode()),
        ]
        path = write_map_definitions(self.root, self.run, {MAP.id: MAP}, MAP, {'files': files})
        row = LuaRuntime().execute(path.read_text(encoding='utf-8'))[MAP.id]
        result = row.resolve_sound(event, event+'.light')
        self.assertEqual([item.asset for item in result.values()],
                         [SOURCE+f'{name}.{name}' for name in ('MapSplash', 'SelectedSplash')])
        self.assertAlmostEqual(result[2].pitch, 1.3)
        self.assertEqual(row.ambient_sounds[1].event, source)
        self.assertEqual(row.ambient_sounds[1].z, 30)
        inline = row.ambient_sounds[2]
        self.assertEqual(inline.radius, 3000)
        self.assertEqual(len(inline.choices), 2)
        wind, birds = inline.choices[1], inline.choices[2]
        self.assertEqual((wind.asset, wind.volume, wind.pitch), (SOURCE+'Wind.Wind', 0.5, 0.75))
        self.assertEqual((birds.weight, birds.volume, birds.pitch), (2, 1, 1))
        self.assertEqual(row.resolve_sound(source)[1].asset, SOURCE+'SelectedSplash.SelectedSplash')
        self.assertEqual(row.music_route, 't2_desert')

    def test_corrupt_map_override_preserves_verified_legacy_track(self):
        world = f'{MAP.package}.{MAP.level}:'
        descriptor = DESCRIPTOR % (MAP.package, world, 't2-desert')
        override = f'sound-packs/maps/{MAP.id}/override.json'
        files = [
            self.row(f'lua/{MAP.id}/objectives.lua', descriptor.encode()),
            self.row(override, b'{}'),
        ]
        (self.root/override).write_bytes(b'[]')
        path = write_map_definitions(self.root, self.run, {MAP.id: MAP}, MAP, {'files': files})
        result = LuaRuntime().execute(path.read_text(encoding='utf-8'))[MAP.id]
        self.assertEqual(result.music_route, 't2_desert')
        self.assertIsNone(result.music_candidates)

    def test_only_explicit_available_packs_can_supply_global_audio(self):
        def pack(name):
            return json.dumps({'format': 1, 'kind': 'pack', 'set': name,
                               'bindings': {'music.match': {'asset': SOURCE+name}}}).encode()

        descriptor = DESCRIPTOR % (MAP.package, f'{MAP.package}.{MAP.level}:', 'music.match')
        tagged_map = MapDefinition(MAP.id, 'Hildebrand (T2 2026)', MAP.asset_group, MAP.level)
        legacy_pack = self.row('sound-packs/T2/pack.json', pack('T2'))
        community_t3 = self.row('sound-packs/T3/pack.json', pack('T3'))
        corrupt_pack_path = 'sound-packs/TV/pack.json'
        corrupt_pack = self.row(corrupt_pack_path, pack('TV'))
        (self.root/corrupt_pack_path).write_bytes(b'{}')
        empty_pack = self.row('sound-packs/TA/pack.json',
                              b'{"format":1,"kind":"pack","set":"TA","bindings":{"music.match":{"event":"Missing"}}}')
        for index, (assignment, expected, logged) in enumerate([
            ('', None, 'none'), ('sound_set={}', None, 'invalid'), ('sound_set="TA"', None, 'TA'),
            ('sound_set="TV"', None, 'TV'), ('sound_set="CW"', None, 'CW'),
            ('sound_set="T2"', 'T2', None), ('sound_set="T3"', 'T3', None),
        ]):
            with self.subTest(assignment=assignment):
                authored = self.row(f'lua/{MAP.id}/objectives.lua',
                                    descriptor.replace('sound_set="T2"', assignment).encode())
                run = self.run/str(index)
                run.mkdir()
                files = [authored, legacy_pack, community_t3, corrupt_pack, empty_pack]
                catalog = write_map_definitions(self.root, run, {MAP.id: tagged_map}, tagged_map, {'files': files})
                lua = LuaRuntime()
                logs = []
                lua.globals().print = logs.append
                row = lua.execute(catalog.read_text(encoding='utf-8'))[MAP.id]
                self.assertEqual(row.sound_set, expected)
                if expected:
                    self.assertEqual(row.music_candidates[1].asset, SOURCE+f'{expected}.{expected}')
                    self.assertEqual(logs, [])
                else:
                    self.assertIsNone(row.music_candidates)
                    self.assertIsNone(row.resolve_sound)
                    self.assertEqual(logs, [f'SOUND_SET_FALLBACK|map={MAP.id}|requested={logged}|used=retail_T3'])

    def test_map_override_remains_available_with_a_missing_global_pack(self):
        event = 'liquid.water.enter.easy'
        descriptor = DESCRIPTOR % (MAP.package, f'{MAP.package}.{MAP.level}:', 't2-desert')
        override = {'format': 1, 'kind': 'map-override', 'set': 'T2', 'map_id': MAP.id,
                    'bindings': {event: {'asset': SOURCE+'OwnSplash'}}}
        files = [self.row(f'lua/{MAP.id}/objectives.lua', descriptor.encode()),
                 self.row(f'sound-packs/maps/{MAP.id}/override.json', json.dumps(override).encode())]
        path = write_map_definitions(self.root, self.run, {MAP.id: MAP}, MAP, {'files': files})
        row = LuaRuntime().execute(path.read_text(encoding='utf-8'))[MAP.id]
        self.assertIsNone(row.sound_set)
        self.assertEqual(row.resolve_sound(event)[1].asset, SOURCE+'OwnSplash.OwnSplash')
        self.assertIsNone(row.resolve_sound('liquid.water.exit'))
        self.assertEqual(row.music_route, 't2_desert')

    def test_native_music_falls_through_incompatible_asset_and_cleans_up_at_match_end(self):
        config = self.root/'audio.ini'
        config.write_text('SavedSettingsConfig=("MusicSoundVolume","0.5"),("MasterSoundVolume","0.25")\n')
        source = (ROOT/'lua/client.lua').read_text(encoding='utf-8')
        loader = NOT_IN_MEMORY + source[source.index('-- FIX(pack-asset-in-memory)'):source.index('-- FIX(client-scope-once)')]
        start = source.index('local update_match_music=(function()')
        end = source.index('local shieldWallPreviewChecked', start)
        body = source[start:end].replace('@@MAP_SOUNDTRACK@@', '{routes={}}')
        body = body.replace('@@MUSIC_SETTINGS@@', json.dumps(config.as_posix()))
        lua = LuaRuntime()
        tick = lua.execute(PLAYBACK+loader+body+'return update_match_music')
        env = lua.globals()
        tick(env.pc, env.gs)
        selected = env.playing[1]
        self.assertEqual(selected.Sound.GetFullName(selected.Sound), 'SoundWave /Game/Community/Test/Selected.Selected')
        self.assertAlmostEqual(selected.gain, .4)
        self.assertEqual(env.scanned_files(), 1)
        self.assertTrue(env.stock.paused)
        self.assertIsNone(env.effect.paused)
        self.assertIsNone(env.mute_level())
        env.end_match(True)
        tick(env.pc, env.gs)
        self.assertFalse(selected.active)
        self.assertFalse(env.stock.paused)
        env.end_match(False)
        env.remove_declaration()
        tick(env.pc, env.gs)
        self.assertIsNone(env.playing[2])

    def test_legacy_music_clears_before_restarting_same_track_in_a_new_world(self):
        config = self.root/'audio.ini'
        config.write_text('SavedSettingsConfig=("MusicSoundVolume","0.5"),("MasterSoundVolume","0.25")\n')
        source = (ROOT/'lua/client.lua').read_text(encoding='utf-8')
        loader = NOT_IN_MEMORY + source[source.index('-- FIX(pack-asset-in-memory)'):source.index('-- FIX(client-scope-once)')]
        start = source.index('local update_match_music=(function()')
        end = source.index('local shieldWallPreviewChecked', start)
        playback = '{directory='+json.dumps(self.run.as_posix())+',routes={t2_desert=true}}'
        body = source[start:end].replace('@@MAP_SOUNDTRACK@@', playback)
        body = body.replace('@@MUSIC_SETTINGS@@', json.dumps(config.as_posix()))
        lua = LuaRuntime()
        tick = lua.execute(PLAYBACK+loader+body+'return update_match_music')
        env = lua.globals()
        env.use_legacy()
        request = self.run/'map-soundtrack-request'
        ready = self.run/'map-soundtrack-ready'
        tick(env.pc, env.gs)
        self.assertEqual(request.read_text(), 't2_desert 125 0')
        ready.write_text(f't2_desert {env.os.time()}')
        tick(env.pc, env.gs)
        self.assertEqual(request.read_text(), 't2_desert 125 1')
        env.replace_world()
        tick(env.pc, env.gs)
        self.assertEqual(request.read_text(), '')
        ready.unlink()
        tick(env.pc, env.gs)
        self.assertEqual(request.read_text(), 't2_desert 125 0')

    def test_signed_entry_embeds_the_same_legacy_track_pins(self):
        canonical = (ROOT/'client_entry.py').read_bytes()
        output = soundtrack_entry(canonical, ROOT)
        compile(output, 'client.py', 'exec')
        self.assertIn(b'_SIGNED_SOUNDTRACK_PLAYER = soundtrack_player', output)
        self.assertEqual(len(REMOTE_TRACKS), 16)
        raw = b'fixture'
        pin = sha256(raw).hexdigest()
        track = fetch_track(lambda name, size: raw, [(pin, len(raw))], pin)
        self.assertEqual(track, raw)
        with self.assertRaises(ValueError):
            fetch_track(lambda name, size: b'corrupt', [(pin, len(raw))], pin)
