"""Exercise the installed music mute policy with a simulated mixer reset."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from lupa.lua54 import LuaRuntime


class MatchMusicTests(unittest.TestCase):
    def test_zero_is_reapplied_and_a_valid_nonzero_restores_native_volume(self):
        source = Path(__file__).with_name('lua').joinpath('client.lua').read_text(encoding='utf-8')
        block = source.split('local update_match_music=', 1)[1].split('local shieldWallPreviewChecked', 1)[0]
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'GameUserSettings.ini'
            lua = LuaRuntime()
            f = lua.execute("""
local f={calls=0,volume=1}
local world,pc,bus={},{},{}
local function valid(value) return value~=nil end
local function same_object(a,b) return a==b end
local function signature() end
local function report() end
local function LoadAsset(path)
    function bus:GetFullName() return 'SoundSubmix '..path end
    return bus
end
function bus:SetSubmixOutputVolume(_,volume)
    f.calls=f.calls+1
    f.volume=volume
end
function pc:GetWorld() return world end
local update_match_music=
""" + block.replace('@@MUSIC_SETTINGS@@', json.dumps(path.as_posix())) + """
f.update=function() update_match_music(pc) end
return f
""")
            def write(value, encoding='utf-8'):
                path.write_text('SavedSettingsConfig=(("MusicSoundVolume","'+value+'"))', encoding=encoding)

            write('0.0', 'utf-16')
            f.update()
            self.assertEqual(f.volume, 0)
            f.volume = 1
            f.update()
            self.assertEqual(f.volume, 0)
            write('partial')
            f.update()
            self.assertEqual(f.volume, 0)
            self.assertEqual(f.calls, 2)
            write('0.3')
            f.update()
            f.update()
            self.assertEqual(f.volume, 1)
            self.assertEqual(f.calls, 3)
