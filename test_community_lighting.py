"""Exercise the client lighting changes against the current cooked actor layouts."""

from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


SOURCE = (Path(__file__).with_name('lua') / 'client.lua').read_text(encoding='utf-8')
PROFILE = SOURCE[SOURCE.index('local configure_community_lighting='):SOURCE.index('local starterWeaponLoadout')]
FIXTURE = r"""
local mapDefinitions=maps or {}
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

    def start_candidate(self, level="Arena_MinotaurT2_2026_P", config="{sky=6,targetSky=3}"):
        self.lua = LuaRuntime()
        self.lua.globals().maps = self.lua.table_from([self.lua.table_from(dict(
            name='Fixture', world=f'/Game/Maps/Community/MinotaurT2/{level}.{level}:',
            ambient_fill=self.lua.eval(config)))])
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
        self.assertIn('APPLIED|map=Fixture', self.fx.reports[1])

    def test_profile_follows_verified_data_instead_of_level_name(self):
        self.start_candidate("Other")
        self.tick(self.load_minotaur())
        self.assertEqual(self.fx.reads, 0)
        self.tick(self.fx.load("MinotaurT2", "Other", 6))
        self.assertEqual((self.fx.sky.Intensity, self.fx.writes), (3, 1))

    def test_malformed_profile_cannot_call_native_setters(self):
        for config in ("nil", "{sky=6,targetSky=0/0}", "{sky=6,targetSky=3,fog={StartDistance={3,-1}}}",
                       "{sky=6,targetSky=3,fog={{setter='SetOther'}}}", "false"):
            with self.subTest(config=config):
                self.start_candidate(config=config)
                self.tick(self.load_minotaur())
                self.assertEqual((self.fx.reads, self.fx.writes), (0, 0))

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


class FogProfileTest(unittest.TestCase):
    """Exercise the optional lighting fields without restoring a retired map (#746)."""

    def setUp(self):
        self.lua = LuaRuntime()
        self.lua.globals().maps = self.lua.eval("""
        {{name="Fixture",world="/Game/Maps/Community/Fixture/Arena_Fixture_P.Arena_Fixture_P:",
          ambient_fill={sky=6, targetSky=3, fog={
            FogDensity={0.45,0.2}, StartDistance={1575,3000}, FogMaxOpacity={1,0.7}}}}}
        """)
        self.fx, self.tick = self.lua.execute(FIXTURE + PROFILE + 'return f,configure_community_lighting')
        self.state = self.fx.load('Fixture', 'Arena_Fixture_P', 6)

    def test_waits_for_own_world_and_applies_once(self):
        actor = self.fx.fogActor
        own_world = actor.GetWorld
        actor.GetWorld = self.lua.eval('function() return {} end')
        self.tick(self.state)
        self.assertEqual(self.fx.writes, 0)
        actor.GetWorld = own_world
        self.tick(self.state)
        self.tick(self.state)
        fog = self.fx.fog
        self.assertEqual((self.fx.sky.Intensity, fog.FogDensity, fog.StartDistance, fog.FogMaxOpacity),
                         (3, 0.2, 3000, 0.7))
        self.assertEqual(self.fx.writes, 4)
        self.assertEqual(list(self.fx.reports.values()), ['COMMUNITY_MAP_LIGHTING_APPLIED|map=Fixture'])

    def test_changed_fog_keeps_all_authored_values(self):
        self.fx.fog.StartDistance = 1700
        self.tick(self.state)
        self.assertEqual(self.fx.writes, 0)
        self.assertIn('authored_values_changed', self.fx.reports[1])

    def test_last_fog_signature_is_checked_before_any_write(self):
        self.fx.badSignature = 'SetFogMaxOpacity'
        self.tick(self.state)
        self.assertEqual(self.fx.writes, 0)
        self.assertIn('UNAVAILABLE', self.fx.reports[1])

    def test_failed_readback_stops_later_writes(self):
        self.fx.fog.SetStartDistance = self.lua.eval('function() end')
        self.tick(self.state)
        self.assertEqual(self.fx.fog.FogMaxOpacity, 1)
        self.assertIn('StartDistance_readback_failed', self.fx.reports[1])
        self.assertEqual(len(self.fx.reports), 1)
