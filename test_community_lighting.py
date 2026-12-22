"""Exercise the client lighting changes against the current cooked actor layouts."""

from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


SOURCE = (Path(__file__).with_name('lua') / 'client.lua').read_text(encoding='utf-8')
PROFILE = SOURCE[SOURCE.index('local configure_community_lighting='):SOURCE.index('local starterWeaponLoadout')]
FIXTURE = r"""
local f={reads=0,writes=0,reports={},actors={}}
local world={}
local function valid(value) return type(value)=='table' end
local function same_object(a,b) return valid(a) and a==b end
local function report(line) table.insert(f.reports,line) end
local function signature(path,fields)
    assert(path:match('^/Script/Engine%.[^:]+:Set'))
    assert(fields[1][2]=='FloatProperty' and fields[1][3]==0)
    if f.badSignature and path:find(f.badSignature,1,true) then error('signature mismatch') end
end
local function StaticFindObject(path)
    f.reads=f.reads+1
    return f.actors[path]
end
local function setter(field)
    return function(self,value) f.writes=f.writes+1;self[field]=value end
end
function f.load(group,level,intensity)
    local prefix='/Game/Maps/Community/'..group..'/'..level..'.'..level..':PersistentLevel.'
    f.sky={Intensity=intensity,SetIntensity=setter('Intensity')}
    f.fog={FogDensity=0.45,StartDistance=1575,FogMaxOpacity=1,
        SetFogDensity=setter('FogDensity'),SetStartDistance=setter('StartDistance'),
        SetFogMaxOpacity=setter('FogMaxOpacity')}
    local function actor(kind,field,component)
        local path=prefix..kind..'_0'
        local object={GetWorld=function() return world end,
            GetFullName=function() return kind..' '..path end,[field]=component}
        f.actors[path]=object
        return object
    end
    f.skyActor=actor('SkyLight','LightComponent',f.sky)
    f.fogActor=actor('ExponentialHeightFog','Component',f.fog)
    return {GetFullName=function() return 'ValGameState '..prefix..'GameState' end,
        GetWorld=function() return world end}
end
"""


class CommunityLightingTest(unittest.TestCase):
    def setUp(self):
        self.start_candidate()

    def start_candidate(self):
        self.lua = LuaRuntime()
        self.fx, self.tick = self.lua.execute(FIXTURE + PROFILE + 'return f,configure_community_lighting')

    def load_minotaur(self, intensity=6):
        return self.fx.load('MinotaurT2', 'Arena_MinotaurT2_2026_P', intensity)

    def test_extra_ambient_fill_is_reduced_once_without_touching_fog(self):
        state = self.load_minotaur()
        self.tick(state)
        self.tick(state)
        self.assertEqual(self.fx.sky.Intensity, 3)
        self.assertEqual((self.fx.fog.FogDensity, self.fx.fog.StartDistance, self.fx.fog.FogMaxOpacity),
                         (0.45, 1575, 1))
        self.assertEqual((self.fx.reads, self.fx.writes), (1, 1))
        self.assertIn('APPLIED|map=MinotaurT22026', self.fx.reports[1])

    def test_unlisted_level_does_not_look_up_actors(self):
        self.tick(self.fx.load('KatabaticT2', 'Arena_KatabaticT2_2026_P', 6))
        self.assertEqual(self.fx.reads, 0)

    def test_waits_for_the_current_world_sky_component(self):
        state = self.load_minotaur()
        own_world = self.fx.skyActor.GetWorld
        self.fx.skyActor.GetWorld = self.lua.eval('function() return {} end')
        self.tick(state)
        self.assertEqual(self.fx.writes, 0)
        self.fx.skyActor.GetWorld = own_world
        self.tick(state)
        self.assertEqual(self.fx.writes, 1)

    def test_new_authored_values_are_kept(self):
        state = self.load_minotaur(intensity=7)
        self.tick(state)
        self.assertEqual(self.fx.writes, 0)
        self.assertEqual(self.fx.sky.Intensity, 7)
        self.assertIn('authored_values_changed', self.fx.reports[1])

    def test_native_signature_mismatch_prevents_all_writes(self):
        state = self.load_minotaur()
        self.fx.badSignature = 'SetIntensity'
        self.tick(state)
        self.assertEqual(self.fx.writes, 0)
        self.assertIn('UNAVAILABLE', self.fx.reports[1])
