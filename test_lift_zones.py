"""TA conduit lift zones reach the client runtime (T3BackEndServer#376, Tribes3MapTool#148)."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from lupa.lua54 import LuaRuntime

from client_entry import write_map_definitions
from community_maps import MapDefinition


ROOT = Path(__file__).resolve().parent
DRAFT = MapDefinition('DraftTA001', 'Katabatic (TA)', 'DraftTA001', 'Arena_DraftTA001_P')
CONDUIT = ('{id="trconduitvolume_0",kind="ta_conduit",jet_energy_free=true,'
           'box_min_cm={-200,-200,0},box_max_cm={200,200,3000}}')


class LiftCapacityTest(unittest.TestCase):
    def test_guard_last_conduit_piece(self):
        lua = LuaRuntime(unpack_returned_tuples=True)
        api = lua.execute((ROOT / 'runtime-fixes/lift_zones.lua').read_text(encoding='utf-8'))
        for count in (16, 34, 64, 65):
            with self.subTest(count=count):
                rows = lua.eval('function(n) local t={} for i=1,n do '
                                't[i]={id="z"..i,kind="ta_conduit",jet_energy_free=true,'
                                'box_min_cm={i*10,0,0},box_max_cm={i*10+5,5,5}} end return t end')(count)
                zones, skipped = api.validate(rows)
                last = min(count, 64)
                self.assertEqual(len(zones), last)
                self.assertEqual(len(skipped), count - last)
                self.assertEqual(api.free_jet_zone(zones, last * 10 + 2, 2, 2).id, f'z{last}')
                self.assertIsNone(api.free_jet_zone(zones, 652, 2, 2))


class LiftZoneCatalogTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.run = self.root / 'run'
        self.run.mkdir()
        (self.root / 'lua').mkdir()
        shutil.copyfile(ROOT / 'lua/community_maps.lua', self.root / 'lua/community_maps.lua')

    def catalog(self, source):
        name = f'lua/{DRAFT.id}/objectives.lua'
        path = self.root / name
        path.parent.mkdir()
        raw = source.encode()
        path.write_bytes(raw)
        row = dict(path=name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        file = write_map_definitions(self.root, self.run, {DRAFT.id: DRAFT}, DRAFT, {'files': [row]}, public=True)
        return LuaRuntime().execute(file.read_text(encoding='utf-8'))

    def test_factory_adapter_metadata_with_only_lift_zones(self):
        world = f'{DRAFT.package}.{DRAFT.level}:'
        maps = self.catalog(f'local adapter=(function()\nreturn function(factory) end\nend)()\n'
                            f'return adapter, {{format=1,map_id="{DRAFT.id}",package="{DRAFT.package}",'
                            f'world="{world}",lift_zones={{{CONDUIT}}}}}\n')
        self.assertEqual(maps[DRAFT.id].lift_zones[1].kind, 'ta_conduit')

    def test_maps_without_zones_have_none(self):
        world = f'{DRAFT.package}.{DRAFT.level}:'
        maps = self.catalog(f'return {{format=1,map_id="{DRAFT.id}",package="{DRAFT.package}",world="{world}",'
                            f'sound_set="TA"}}\n')
        self.assertIsNone(maps[DRAFT.id].lift_zones)


class LiftZoneRuntimeTest(unittest.TestCase):
    def run_observer(self, scenario):
        """Run the Starter observer and the real delayed refund loop with simulated Unreal actors."""
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')

        def block(start, end):
            pos = source.index(start)
            return source[pos:source.index(end, pos)]

        valid = block('local valid,keep,shared_searches=(function()', 'local function report(text)')
        same = block('local function same_object(a,b)', 'local function reconcile_score_bar')
        observer = block('local observe_lift_zones=', 'local bind_blink_movement=')
        lua = LuaRuntime()
        lua.globals().lift_file = (ROOT / 'runtime-fixes/lift_zones.lua').as_posix()
        lua.globals().zones = lua.eval('{' + CONDUIT + '}')
        lua.execute(valid + same + '''
local errors,timers={},{}
local function report(text)
 if text:find('ERROR') or text:find('UNAVAILABLE') then table.insert(errors,text) end
end
local function scope() end
local function signature() end
function ExecuteInGameThreadWithDelay(ms,callback)
 assert(ms==50)
 table.insert(timers,callback)
end
local function poll()
 assert(#timers<=1,'duplicate lift poll')
 if #timers==1 then table.remove(timers,1)() end
 assert(#errors==0,errors[1])
end
local function actor(id,name,world)
 return {world=world,IsValid=function(self) return not self.invalid end,
  GetAddress=function() return id end,GetFullName=function() return name end,
  GetWorld=function(self) return self.world end,HasAuthority=function() return false end}
end
local function map(id,path,rows)
 local world=actor(id,path)
 return {world=path,lift_zones=rows},actor(id+10,'ValGameState '..path..'GS',world)
end
local A,gsA=map(1,'/Game/Maps/Community/A/A.A:',zones)
local B,gsB=map(2,'/Game/Maps/Community/B/B.B:',nil)
local retail,gsRetail=map(3,'/Game/Maps/Active/C/C.C:',zones)
local mapDefinitions={A,B,retail}
local pc=actor(20,'ValPlayerController',gsA.world)
function pc:IsLocalPlayerController() return true end
local function pawn(id,map,gs)
 local p=actor(id,'ValCharacter '..map.world..'Pawn_'..id,gs.world)
 p.Controller,p.bInitialized,p.energy=pc,true,80
 p.CharacterMovement=actor(id+100,'Movement',gs.world)
 p.CharacterMovement.bIsJetpackActive=true
 function p:K2_GetActorLocation() return {X=0,Y=0,Z=500} end
 function p:GetHealth() return 100 end
 function p:GetEnergy() return self.energy end
 function p:UpdateEnergy(amount) self.energy=self.energy+amount end
 return p
end
local function drain(p,expected)
 local before=p.energy-1
 p.energy=before
 poll()
 assert(p.energy==before+expected,'expected refund '..expected..', got '..(p.energy-before))
end
local first=pawn(30,A,gsA)
pc.Pawn=first
''' + observer.replace('@@LIFT_ZONES@@', 'lift_file') + '''
local function activate(p)
 pc.Pawn,pc.world=p,gsA.world
 observe_lift_zones(pc,gsA)
 observe_lift_zones(pc,gsA)
 poll()
 drain(p,1)
end
''' + scenario + '''
assert(#timers==1 and #errors==0,errors[1])
''')

    def test_held_input_bridges_a_late_active_flag_only_in_free_zones(self):
        self.run_observer(r'''
local movement=first.CharacterMovement
movement.bIsJetpackActive=false
movement.bWantsToJetpack=true
observe_lift_zones(pc,gsA)
poll()
drain(first,1)
movement.bWantsToJetpack=false
local ability=actor(90,'jet',gsA.world)
function ability:GetClass() return self end
local spec={InputPressed=true,Ability=ability,InputID=7}
function ability:GetFullName() return 'BlueprintGeneratedClass /Game/Abilities/Devices/Jet_Pack/GA_Jetpack.GA_Jetpack_C' end
local system=actor(91,'abilities',gsA.world)
system.ActivatableAbilities={Items={ForEach=function(_,cb) cb(1,{get=function() return spec end}) end}}
first.AbilitySystemComponent=system
for i=1,10 do drain(first,1) end
function ability:GetFullName() return 'OtherAbility' end
poll()
drain(first,0)
movement.bWantsToJetpack=true
function first:K2_GetActorLocation() return {X=5000,Y=0,Z=500} end
drain(first,0)
''')

    def test_stale_world_cannot_grant_a_lift_refund(self):
        self.run_observer('''
local second=pawn(31,B,gsB)
pc.Pawn,pc.world=second,gsB.world
observe_lift_zones(pc,gsA) -- Previous game state still visible during travel.
poll()
drain(second,0)
observe_lift_zones(pc,gsB)
drain(second,0)
pc.world=gsA.world -- Controller and game state agree, pawn still belongs to B.
observe_lift_zones(pc,gsA)
poll()
drain(second,0)
pc.Pawn,pc.world=first,gsB.world -- Only the controller belongs to B.
observe_lift_zones(pc,gsA)
poll()
drain(first,0)
activate(first)
''')

    def test_lift_tracking_detaches_and_recovers_across_travel(self):
        self.run_observer('''
activate(first)
A.lift_zones=nil
observe_lift_zones(pc,gsA)
drain(first,0)
A.lift_zones=zones
activate(first)
A.lift_zones={{id='disabled',kind='ta_conduit',jet_energy_free=false,
               box_min_cm={-200,-200,0},box_max_cm={200,200,3000}}}
observe_lift_zones(pc,gsA)
poll()
drain(first,0)
A.lift_zones=zones
activate(first)
observe_lift_zones(nil,nil)
drain(first,0)
activate(first)
pc.Pawn,pc.world=pawn(31,retail,gsRetail),gsRetail.world
observe_lift_zones(pc,gsRetail)
poll()
drain(first,0)
drain(pc.Pawn,0)
activate(first)
local nextPawn=pawn(32,A,gsA)
pc.Pawn=nextPawn -- A scheduled poll runs before the next client tick.
drain(first,0)
activate(nextPawn)
drain(first,0)
''')

    def test_delayed_samples_require_live_local_possession(self):
        self.run_observer('''
activate(first)
first.Controller=nil
drain(first,0)
first.Controller=pc
activate(first)
pc.IsLocalPlayerController=function() return false end
drain(first,0)
pc.IsLocalPlayerController=function() return true end
activate(first)
first.HasAuthority=function() return true end
drain(first,0)
first.HasAuthority=function() return false end
activate(first)
gsA.invalid=true
drain(first,0)
gsA.invalid=false
activate(first)
stopped=true
drain(first,0)
''')

    def test_client_tick_detaches_while_waiting_for_match_state(self):
        # Even if the last actors are still valid, do not refund when travel
        # leaves the tick without a unique game state or local controller.
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        tick = source[source.index('local function client_tick('):source.index('\nlocal schedule\n')]
        tick = tick.replace('@@SPECTATOR_RUNTIME@@', 'nil').replace('@@SPECTATOR_MATERIAL_RUNTIME@@', 'nil')
        self.run_observer("""
local function noop() end
local assetPacks={reset=noop,vehicles=function()return false end} -- non-vehicle map
local configure_water,update_match_music,refresh_match_server_label=noop,noop,noop
local configure_geometry,configure_community_lighting,configure_stock_clouds=noop,noop,noop
local keep_view_settings=noop
local apply_saved_sound_settings=noop
local observe_launchers,observe_movement_limits=noop,noop
local lightning_client={observe=noop}
local joined,externalTravel,SPECTATOR_ROLE=true,true,'player'
local active,controllers
local function state() return active end
local function FindAllOf(name) assert(name=='ValPlayerController');return controllers end
""" + tick + """
activate(first)
client_tick({}) -- No game state.
drain(first,0)
active,controllers=gsA,{pc,pc}
activate(first)
client_tick({}) -- Two controllers during the handoff.
drain(first,0)
controllers={pc}
activate(first)
client_tick({}) -- No player state yet.
drain(first,0)
activate(first)
""")

    def test_shared_module_matches_the_contract(self):
        raw = (ROOT / 'runtime-fixes/lift_zones.lua').read_bytes()
        contract = json.loads((ROOT / 'shared-contracts.json').read_text(encoding='utf-8'))
        self.assertEqual(contract['files']['runtime-fixes/lift_zones.lua'], hashlib.sha256(raw).hexdigest())

    def test_client_template_loads_the_module_on_the_local_pawn(self):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertEqual(source.count('@@LIFT_ZONES@@'), 1)
        self.assertIn("side='client'", source)
        self.assertIn(' observe_lift_zones(pc,gs)\n', source)
        entry = (ROOT / 'client_entry.py').read_text(encoding='utf-8')
        self.assertIn("template.replace('@@LIFT_ZONES@@'", entry)

    def test_module_ships_in_every_client_package(self):
        import build_desktop_client  # copies the tuple it builds from (#660)
        self.assertIn('runtime-fixes/lift_zones.lua', build_desktop_client.MATCH_RUNTIME)
        for name in ('tools/build_client_release.py', 'starter_update.py'):
            self.assertIn("'runtime-fixes/lift_zones.lua'", (ROOT / name).read_text(encoding='utf-8'), name)


if __name__ == '__main__':
    unittest.main()
