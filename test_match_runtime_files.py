"""Every runtime file the client's match Lua loads ships in each release, and a missing turret animation file
never ends the player's match (#660: a .009 client without turret_anim.lua was sent home from Blueshift)."""
import shutil
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

from lupa import LuaRuntime

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import build_desktop_client  # noqa: E402
import starter_update  # noqa: E402
from tools import build_client_release, build_player_release  # noqa: E402
from tools.match_runtime_files import RELEASE_ONLY, missing, required  # noqa: E402

BLAST_WAVS = tuple(f'runtime-fixes/vehicle_blast_{i}.wav' for i in (1, 2, 3))
EMBEDDED = {'runtime-fixes/projectile_inheritance.lua'}  # carried inside client.py (client_entry_payload)


class PackagedRuntimeTest(unittest.TestCase):
    """FIX(release-match-runtime-files) guard: the derived set is in every builder's list."""

    def test_the_derived_set_follows_the_lua_loads(self):
        names = required()
        self.assertIn('runtime-fixes/turret_anim.lua', names)
        self.assertIn('runtime-fixes/vehicle_runtime.lua', names)
        self.assertIn('runtime-fixes/vehicle_picker.lua', names)  # loaded by vehicle_hud.lua, two levels down
        self.assertIn('runtime-fixes/asset_pack_shapes.lua', names)
        self.assertEqual(missing(names - {'runtime-fixes/turret_anim.lua'}), ['runtime-fixes/turret_anim.lua'])

    def test_a_new_load_in_client_lua_is_found(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'lua').mkdir()
            (root / 'runtime-fixes').mkdir()
            (root / 'client_entry.py').write_text('', encoding='utf-8')
            (root / 'lua/client.lua').write_text("local x=loadfile(directory()..'new_thing.lua')", encoding='utf-8')
            (root / 'runtime-fixes/new_thing.lua').write_text("local y=loadfile(env.directory..'deeper.lua')",
                                                              encoding='utf-8')
            (root / 'runtime-fixes/deeper.lua').write_text('return 1', encoding='utf-8')
            self.assertEqual(required(root), {'runtime-fixes/new_thing.lua', 'runtime-fixes/deeper.lua'})

    def test_the_release_builder_carries_every_one(self):
        self.assertEqual(missing(build_client_release.RELEASE_FILES), [])
        source = (ROOT / 'tools/build_client_release.py').read_text(encoding='utf-8')
        self.assertIn('absent = missing_runtime(files)', source)  # and the build refuses a release without one

    def test_the_player_release_and_desktop_client_carry_every_one(self):
        self.assertEqual(missing(build_player_release.SOURCE_MEMBERS), [])
        self.assertEqual(missing({*build_desktop_client.MATCH_RUNTIME, *starter_update.VEHICLE_FILES}), [])

    def test_vehicle_blast_and_both_atlases_ship_together_only_in_full_kits(self):
        # #968: the optional script, textures and sound variants share env.directory.
        script = 'runtime-fixes/vehicle_blast.lua'
        files = {script, 'runtime-fixes/vehicle_blast.png', 'runtime-fixes/vehicle_plume.png', *BLAST_WAVS}
        self.assertTrue(files <= set(RELEASE_ONLY))
        self.assertIn(script, required())
        for name in files:
            self.assertTrue((ROOT / name).is_file(), name)
            self.assertEqual(build_client_release.RELEASE_FILES[name], name)
            self.assertEqual(build_player_release.SOURCE_MEMBERS[name], name)
            self.assertIn(name, build_player_release.NEW_SOURCE_MEMBERS)
            self.assertIn(name, build_desktop_client.MATCH_RUNTIME)
        for channel, (_, allowed) in starter_update.UPDATE_CHANNELS.items():
            self.assertFalse(files & allowed, channel)

    def test_the_vehicle_shot_log_ships_only_in_full_kits(self):
        # FIX(vehicle-shot-log) T3BackEndServer#1535: optional test logging, so a new path never goes in the signed
        # update index (older Starters refuse an index with one); full kits carry it.
        name = 'runtime-fixes/vehicle_shot_log.lua'
        self.assertIn(name, RELEASE_ONLY)
        self.assertIn(name, required())
        self.assertTrue((ROOT / name).is_file())
        self.assertEqual(build_client_release.RELEASE_FILES[name], name)
        self.assertEqual(build_player_release.SOURCE_MEMBERS[name], name)
        self.assertIn(name, build_player_release.NEW_SOURCE_MEMBERS)
        self.assertIn(name, build_desktop_client.MATCH_RUNTIME)
        self.assertNotIn(name, starter_update.VEHICLE_FILES)
        for channel, (_, allowed) in starter_update.UPDATE_CHANNELS.items():
            self.assertNotIn(name, allowed, channel)

    def test_vehicle_blast_sounds_are_distinct_mono_pcm16(self):
        clips = set()
        for name in BLAST_WAVS:
            with self.subTest(name=name), wave.open(str(ROOT / name), 'rb') as sound:
                self.assertEqual(sound.getcomptype(), 'NONE')
                self.assertEqual((sound.getnchannels(), sound.getsampwidth()), (1, 2))
                self.assertEqual((sound.getframerate(), sound.getnframes()), (24000, 66000))
                pcm = sound.readframes(66000)
                self.assertEqual(len(pcm), 132000)
                samples = struct.unpack('<66000h', pcm)
                self.assertEqual((samples[0], samples[-1]), (0, 0))
                self.assertLess(max(map(abs, samples)), 26000)
                # Keep the 200 ms hit strong and well above the late rumble.
                hit = sum(v * v for v in samples[:4800])
                tail = sum(v * v for v in samples[31200:36000])
                self.assertGreater(hit, 4800 * 8700 ** 2)
                self.assertGreater(hit, 25 * tail)
                clips.add(pcm)
        self.assertEqual(len(clips), 3)

    def test_the_update_index_carries_the_rest(self):
        # A new update path makes older Starters refuse the index, so RELEASE_ONLY files stay out of it and the
        # client degrades without them (turret-anim-optional).
        for channel in starter_update.UPDATE_CHANNELS:
            allowed = starter_update.UPDATE_CHANNELS[channel][1]
            self.assertEqual(missing(allowed | set(RELEASE_ONLY) | EMBEDDED), [], channel)


def turret_aim_chunk():
    text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
    start = text.index(' local FIRE_CUE=')
    return text[start:text.index(' -- Every pack placement of every map with packs', start)]


class TurretAnimOptionalTest(unittest.TestCase):
    """FIX(turret-anim-optional) guard: no turret_anim.lua → logged once, the turret stays still, no RUNTIME_ERROR."""

    def run_aim(self, folder, use=True):
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.globals().USE = use
        lua.globals().shapes_path = (Path(folder) / 'asset_pack_shapes.lua').as_posix()
        return lua.execute('''
local log={}
local function report(line) log[#log+1]=line end
local function valid(x) return x~=nil end
function RegisterHook() end
local env={shapes_path=shapes_path}
local turrets,turretHooked=nil,false
local function directory() return env.shapes_path:match('^(.*/)') end
local shapes
local function module() if not shapes then shapes=assert(loadfile(env.shapes_path))() end return shapes end
''' + turret_aim_chunk() + '''
local first=turret_aim()
if USE then first.bind('t1',{},{},{});first.tick(0.1) end
local second=turret_aim()
first.stop()
return log,first==second
''')

    def test_a_missing_turret_animation_leaves_the_turret_still(self):
        with tempfile.TemporaryDirectory() as folder:
            shutil.copyfile(ROOT / 'runtime-fixes/asset_pack_shapes.lua', Path(folder) / 'asset_pack_shapes.lua')
            log, same = self.run_aim(folder)
            lines = list(log.values())
            self.assertEqual(len(lines), 1, lines)
            self.assertTrue(lines[0].startswith('ASSET_PACK_TURRET_ANIM|ok=0|reason='), lines)
            self.assertIn('turret_anim.lua', lines[0])
            self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')])
            self.assertTrue(same)  # tried once, not on every tick

    def test_the_real_turret_animation_still_loads(self):
        log, same = self.run_aim(ROOT / 'runtime-fixes', use=False)
        self.assertFalse([line for line in log.values() if line.startswith('ASSET_PACK_TURRET_ANIM|ok=0')])
        self.assertTrue(same)


if __name__ == '__main__':
    unittest.main()
