"""Exercise the actual client startup and join callbacks without a Settings widget."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


SOURCE = Path(__file__).with_name('lua').joinpath('client.lua').read_text(encoding='utf-8')


class StartupAudioTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime()
        match = SOURCE[SOURCE.index('local function same_object('):].split('\nend', 1)[0] + '\nend'
        score_bar = SOURCE[SOURCE.index('local function reconcile_score_bar('):
                           SOURCE.index('local function prune_generator_icons(')]
        server_label = SOURCE[SOURCE.index('local matchServerLabel=nil'):
                              SOURCE.index('local function refresh_ctf_score_bar(')]
        sound = SOURCE[SOURCE.index('local apply_saved_sound_settings='):SOURCE.index('local update_match_music=')]
        perimeter = SOURCE[SOURCE.index('local configurePerimeter='):SOURCE.index('local missionBoundaryWarnings=true')]
        packs = SOURCE[SOURCE.index('local asset_pack_runtime=function(env)'):SOURCE.index('local assetPacks=asset_pack_runtime(')]
        tick = SOURCE[SOURCE.index('local function client_tick('):SOURCE.index('\nlocal schedule\n')]
        tick = (tick.replace('@@SPECTATOR_RUNTIME@@', '"spectator fixture"')
                .replace('@@SPECTATOR_MATERIAL_RUNTIME@@', '"materials fixture"'))
        self.runtime = self.lua.execute('''
local function update_match_music() end
local scoreBarErrors = {}
local observations = {calls=0, applied=0, joined=0, events={}, order={}, fail=false, master=1, levels={}}
local function object(world)
    return {
        IsValid=function() return true end,
        GetAddress=function(self) return self end,
        GetWorld=function() return world end
    }
end
local function valid(o) return o ~= nil and o:IsValid() end
local function report(value) table.insert(observations.events,value) end
local MODE, DESTINATION, SPECTATOR_ROLE = 'expected CTF mode','local fixture','spectator'
local joined = false
local bootstrap = object(object())
bootstrap.GetClass = function() return {GetFullName=function() return MODE end} end
bootstrap.GetFullName = function() return '/Game/Maps/Active/Drydock/Arena_Drydock_P.Arena_Drydock_P:' end
bootstrap.HasAuthority = function() return true end
local function controller(world)
    local pc=object(world)
    pc.IsLocalPlayerController=function() return true end
    pc.HasAuthority=function() return false end
    pc.MyHUD=object(world)
    return pc
end
local function factory(owner)
    return {
        IsValid=function() return true end,
        GetOuter=function() return owner end,
        GetClass=function() return {GetFullName=function() return 'Class /Script/RallyHereStart.RHSettingsDataFactory' end} end,
        ApplySettingAsFloat=function(_,key,value)
            local name=key.ToString()
            observations.levels[name]=value
            if name=='MasterSoundVolume' then observations.master=value end
        end,
    }
end
local boot=controller(bootstrap:GetWorld())
local bootFactory=factory(boot.MyHUD)
local world = object()
local gs, pc, matchFactory
local function travel()
    world = object()
    gs = object(world)
    gs.GetFullName = function() return 'fixture match' end
    gs.HasAuthority = function() return false end
    pc = controller(world)
    matchFactory = factory(pc.MyHUD)
end
travel()
local function state() return gs end
local function FindAllOf(class)
    if class == 'TopGameMode_Topaz' then return {bootstrap} end
    if class == 'ValPlayerController' then return {joined and pc or boot} end
    if class == 'RHSettingsDataFactory' then
        if matchFactory then return {bootFactory,matchFactory} end
        return {bootFactory}
    end
    error('unexpected class '..class)
end
local function signature() end
local class = object()
local settings = object()
settings.IsA = function(_, candidate) return candidate == class end
local saved = {MasterSoundVolume='.25', SFXSoundVolume='0', AmbienceSoundVolume='1.5', FieldOfView='120'}
settings.SavedSettingsConfig = {ForEach=function(_,callback)
    for name,value in pairs(saved) do callback(name,{get=function() return value end}) end
end}
settings.ApplySoundSettings = function()
    observations.calls = observations.calls + 1
    assert(not observations.fail, 'audio device not ready')
    observations.applied = observations.applied + 1
    table.insert(observations.order,'apply')
end
local function loaded(path)
    if path == '/Script/Engine.Default__GameUserSettings' then
        return {GetGameUserSettings=function() return settings end}
    elseif path == '/Script/Valhalla.ValGameUserSettings' then
        return class
    elseif path == '/Script/Engine.Default__GameplayStatics' then
        return {OpenLevel=function()
            observations.joined = observations.joined + 1
            table.insert(observations.order,'join')
        end}
    end
    error('unexpected object '..path)
end
local function FName(text) return {ToString=function() return text end} end
local function noop() end
local observe_lift_zones, observe_launchers, observe_movement_limits = noop, noop, noop
local lightning_client={observe=noop}
local configure_geometry, configure_community_lighting, configure_stock_clouds = noop, noop, noop
local keep_view_settings = noop
local configure_weather, configure_base_lighting, configure_water = noop, noop, noop
local configure_draft_interior_lighting, configure_force_field_colors = noop, noop
local spectatorRuntime = {tick=noop}
local sys = {IsStandalone=function() return true end}
local assetPacks
local fleet={starts=0,stops=0}
clockNow=0
os.clock=function() return clockNow end
do
    local function loadfile(path)
        if path=='fixture/shapes.lua' then return function()return {} end end
        assert(path=='fixture/vehicle_runtime.lua')
        return function()return function(env)
            assert(env.pc==pc and env.gs==gs and env.live() and not fleet.owner)
            fleet.starts,fleet.owner=fleet.starts+1,pc
            fleet.current={stop=function()
                assert(fleet.owner==env.pc)
                fleet.stops,fleet.owner=fleet.stops+1,nil
            end}
            return fleet.current
        end end
    end
''' + packs + '''
    local fixture={world='VehicleFixture',asset_pack_gameplay={vehicles={}}}
    assetPacks=asset_pack_runtime({valid=valid,report=report,descriptors={fixture},shapes_path='fixture/shapes.lua'})
end
''' + match + '\n' + score_bar + server_label + sound + '\n' + perimeter + tick + '''
return {
    tick=function() client_tick(sys) end,
    travel=travel,
    settings_factory_ready=function(ready) matchFactory=ready and factory(pc.MyHUD) or nil end,
    player_mode=function() SPECTATOR_ROLE='player' end,
    player_ready=function()
        pc.Pawn=object(world)
        pc.Pawn.bInitialized=true
        -- Simulate the native mixer returning to its default during spawn.
        observations.master=1
    end,
    spectator_ready=function() pc.PlayerState=object(world) end,
    fleet=fleet,
    -- The vehicle runtime stopped on an error (#1107); cleaned says whether its close completed.
    fail=function(cleaned) fleet.owner=nil;if cleaned then fleet.current.failed=true end end,
    wait=function(seconds) clockNow=clockNow+seconds end,
    vehicle_map=function() gs.GetFullName=function()return '/Game/Maps/Community/VehicleFixture' end end,
    lose_state=function() pc.PlayerState=nil end,
    foreign_state=function() pc.PlayerState=object(bootstrap:GetWorld()) end,
    lose_controller=function() pc.IsValid=function()return false end end,
    replace_controller=function() pc=controller(world) end,
    lagging_controller=function() pc.GetWorld=function() return bootstrap:GetWorld() end end,
    observed=observations
}
''')

    def restart_lines(self):
        return [e for e in self.runtime.observed.events.values() if e.startswith('VEHICLE_RESTART')]

    def test_guard_vehicles_start_again_after_an_error_that_cleaned_up(self):
        # FIX(vehicle-runtime-restart) T3BackEndServer#1107
        runtime = self.runtime
        runtime.vehicle_map()
        runtime.tick()
        runtime.spectator_ready()
        runtime.tick()
        self.assertEqual(runtime.fleet.starts, 1)
        for n in (2, 3, 4):
            runtime.fail(True)
            runtime.tick()
            runtime.wait(1.9)
            runtime.tick()
            self.assertEqual(runtime.fleet.starts, n - 1, 'started again before 2 s')
            runtime.wait(0.2)
            runtime.tick()
            runtime.tick()
            self.assertEqual(runtime.fleet.starts, n)
        runtime.fail(True)
        for _ in range(3):
            runtime.wait(3)
            runtime.tick()
        self.assertEqual(runtime.fleet.starts, 4)
        self.assertEqual(self.restart_lines(), ['VEHICLE_RESTART|1', 'VEHICLE_RESTART|2', 'VEHICLE_RESTART|3',
                                                'VEHICLE_RESTART_REFUSED|limit'])
        self.assertEqual(runtime.fleet.stops, 0)

    def test_guard_vehicles_that_could_not_clean_up_stay_off(self):
        # FIX(vehicle-runtime-restart) T3BackEndServer#1107
        runtime = self.runtime
        runtime.vehicle_map()
        runtime.tick()
        runtime.spectator_ready()
        runtime.tick()
        runtime.fail(False)
        for _ in range(3):
            runtime.wait(3)
            runtime.tick()
        self.assertEqual((runtime.fleet.starts, self.restart_lines()), (1, []))

    def test_vehicle_late_join_keeps_the_fleet_only_for_the_same_controller(self):
        runtime = self.runtime
        runtime.vehicle_map()
        runtime.tick()  # enter the match

        def expect(starts, stops):
            runtime.tick()
            self.assertEqual((runtime.fleet.starts, runtime.fleet.stops), (starts, stops))
            self.assertFalse(any(e.startswith('RUNTIME_ERROR') for e in runtime.observed.events.values()))

        expect(0, 0)
        runtime.spectator_ready()
        expect(1, 0)
        runtime.lose_state()
        expect(1, 0)
        runtime.spectator_ready()
        expect(1, 0)
        runtime.replace_controller()
        expect(1, 1)
        runtime.spectator_ready()
        expect(2, 1)
        runtime.lose_controller()
        expect(2, 2)
        runtime.replace_controller()
        runtime.foreign_state()
        expect(2, 2)
        runtime.spectator_ready()
        expect(3, 2)

    def test_applies_before_travel_and_again_on_join_before_player_state_or_pawn(self):
        runtime = self.runtime
        runtime.tick()
        self.assertEqual(list(runtime.observed.order.values()), ['apply', 'join'])
        runtime.lagging_controller()
        runtime.tick()
        self.assertEqual(runtime.observed.calls, 1)
        runtime.travel()
        runtime.tick()
        self.assertEqual(runtime.observed.calls, 2)
        runtime.spectator_ready()
        runtime.tick()
        runtime.tick()
        self.assertEqual(runtime.observed.applied, 3)
        self.assertEqual(list(runtime.observed.events.values()).count('SAVED_SOUND_SETTINGS_APPLIED_READY'), 1)

    def test_player_ready_restores_saved_levels_after_native_spawn_resets_the_mix(self):
        runtime = self.runtime
        runtime.player_mode()
        runtime.tick()
        runtime.tick()
        self.assertEqual(runtime.observed.master, .25)

        runtime.player_ready()
        self.assertEqual(runtime.observed.master, 1)
        runtime.tick()
        self.assertEqual(runtime.observed.master, .25)

        runtime.tick()
        self.assertEqual(runtime.observed.calls, 3)

    def test_waits_for_local_factory_and_applies_only_valid_saved_levels(self):
        runtime = self.runtime
        runtime.tick()
        runtime.settings_factory_ready(False)
        runtime.tick()
        self.assertEqual(runtime.observed.calls, 1)
        runtime.settings_factory_ready(True)
        runtime.tick()
        self.assertEqual(runtime.observed.calls, 2)
        self.assertEqual(dict(runtime.observed.levels), {'MasterSoundVolume': .25, 'SFXSoundVolume': 0})

    def test_retries_failed_application_until_success_without_reapplying_afterward(self):
        runtime = self.runtime
        runtime.tick()
        runtime.observed.fail = True
        runtime.tick()
        self.assertEqual(runtime.observed.applied, 1)
        runtime.observed.fail = False
        runtime.tick()
        runtime.tick()
        self.assertEqual(runtime.observed.calls, 3)
        self.assertEqual(runtime.observed.applied, 2)

    def test_persistent_failure_is_bounded_and_new_world_gets_a_fresh_attempt(self):
        runtime = self.runtime
        runtime.tick()
        runtime.observed.fail = True
        for _ in range(20):
            runtime.tick()
        calls = runtime.observed.calls
        self.assertEqual(calls, 11)
        failures = [entry for entry in runtime.observed.events.values() if 'SAVED_SOUND_SETTINGS_UNAVAILABLE' in entry]
        self.assertEqual(len(failures), 1)
        runtime.observed.fail = False
        runtime.travel()
        runtime.tick()
        self.assertEqual(runtime.observed.calls, calls + 1)
        self.assertEqual(runtime.observed.applied, 2)
