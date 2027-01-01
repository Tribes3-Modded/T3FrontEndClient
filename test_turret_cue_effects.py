"""Starter #648. Route the two observed multicast cues on the checked turret only."""
import unittest

import asset_pack_contract as contract
import asset_packs
import test_asset_packs as fixtures
from test_turret_anim import TURRET_MOCK, turret_rows


ROOT = '/Game/Community/AssetPacks/TA/BASE'


def model():
    def effect(name):
        layer = dict(mesh=f'{ROOT}/Effects/{name}.{name}', material=ROOT+'/Effects/Mat.Mat')
        return dict(one_shot=True, source='P.'+name, duration_s=2, units_per_metre=52,
                    start_parameter='Effect start', layers=[layer])
    return dict(mesh=ROOT+'/Turret/SK', mesh_kind='skeletal', aim=dict(look_at=[], recoil=[]),
                weapons={'turret': dict(muzzle='P.Flash', impact='P.Hit')},
                effects={'P.Flash': effect('Flash'), 'P.Hit': effect('Hit')})


class TurretCues(unittest.TestCase):
    run_lua = fixtures.ClientLuaTest.run_lua

    def test_templates_require_matching_local_one_shots(self):
        art = model()
        for role in ('base_turret', 'sentry_turret'):
            drawn = asset_packs._drawn(role, {}, art, ROOT)
            self.assertEqual(set(drawn['turret_effects']), {'muzzle', 'impact'})
            self.assertNotIn('P.Flash', contract.lua_value(drawn))
        self.assertNotIn('turret_effects', asset_packs._drawn('generator', {}, art, ROOT))
        for change in (dict(source='P.Wrong'), dict(one_shot=False), dict(duration_s=float('inf')),
                       dict(layers=[dict(mesh='/Game/Foreign.X', material=ROOT+'/Effects/Mat.Mat')])):
            art = model()
            art['effects']['P.Flash'].update(change)
            self.assertEqual(set(asset_packs._drawn('base_turret', {}, art, ROOT)['turret_effects']), {'impact'})
        art['weapons']['turret']['impact'] = []
        self.assertNotIn('turret_effects', asset_packs._drawn('base_turret', {}, art, ROOT))

    def replay(self, *events):
        drawn = asset_packs._drawn('base_turret', {}, model(), ROOT)
        actor = 'gun=(function()\n' + TURRET_MOCK + '\nend)()\n'
        log, _ = self.run_lua(contract.lua_value(turret_rows()),
                              "{{id='t',role='turret',team=1,anchor_position_cm={1000,2000,300},source_transform="
                              + fixtures.PLACEMENT + '}}', generators='{}',
                              models=contract.lua_value(dict(base_turret=drawn)), after_first=actor + SETUP,
                              ticks=6, steps='{[5]=function() ' + ';'.join(events) + ' end}')
        lines = list(log.values())
        self.assertFalse([s for s in lines if s.startswith('RUNTIME_ERROR')], lines)
        self.assertTrue(any('MODEL_POSE|id=t|role=base_turret|ok=1' in s for s in lines), lines)
        self.assertEqual(len(self.lua.globals().spawned), 1)
        return list(self.lua.globals().played.values()), self.lua.globals().kicks

    def test_multicast_uses_actual_cue_positions_and_preserves_recoil(self):
        hits, kicks = self.replay("cue('Other',8)", "cue('Fire',10)", "cue('Projectile.Impact',77)",
                                  "cue('Fire',0/0)", "cue('Fire',nil)")
        self.assertEqual(kicks, 3)
        self.assertEqual(hits, ['Flash:10', 'Hit:77'])

    def test_guard_shots_and_hits_hang_on_the_one_match_effect_actor(self):
        # FIX(effect-assets-held) #1158: the impact's holders live on the match's effect actor, not on the shot.
        hits, _ = self.replay("cue('Fire',1)", "cue('Projectile.Impact',2)", "cue('Projectile.Impact',3)",
                              "cue('Fire',4)")
        self.assertEqual(hits, ['Flash:1', 'Hit:2', 'Hit:3', 'Flash:4'])
        self.assertEqual(len(self.lua.globals().spawned), 1)

    def test_guard_the_turret_holds_its_shot_and_hit_before_the_first_shot(self):
        # FIX(effect-assets-held) #1158: set up with the turret, on the same actor, before any cue plays.
        self.replay("cue('Fire',1)")
        self.assertEqual(list(self.lua.globals().warmed.values()), ['Flash:0', 'Hit:0'])

    def test_shutdown_cannot_create_another_effect_actor(self):
        hits, _ = self.replay("cue('Fire',1)", "runtime.reset()", "cue('Projectile.Impact',4)")
        self.assertEqual(hits, ['Flash:1'])

    def test_replacement_owner_and_wrong_world_cannot_play(self):
        hits, _ = self.replay("cue('Fire',1)", "gun.id=3", "cue('Fire',2)", "gun.id=2",
                              "gun.name='other'", "cue('Fire',3)", "gun.name='gun'",
                              "gun.world={GetAddress=function()return 99 end}", "cue('Projectile.Impact',4)")
        self.assertEqual(hits, ['Flash:1'])


SETUP = """
gun.id=2;gun.name='gun';gun.world=world
function gun:GetAddress() return self.id end
function gun:GetFullName() return self.name end
function gun:GetTeamId() return 1 end
function gun:GetWorld() return self.world end
function gun:GetClass() return {GetFullName=function()
 return 'BlueprintGeneratedClass /Game/Topaz/Game/AI/BotPawns/BP_Topaz_BaseTurret.BP_Topaz_BaseTurret_C' end} end
function gun:K2_GetActorLocation() return {X=1000,Y=2000,Z=300} end
for _,part in ipairs(gun.parts) do
 function part:IsVisible() return true end
 function part:GetClass() return {GetFName=function()return {ToString=function()return 'Mesh'end}end} end
end
local add=gun.AddComponentByClass
function gun:AddComponentByClass(class,...)
 if class~='/Script/Engine.SkeletalMeshComponent' then return add(self,class,...) end
 local mesh=component(class,0)
 function mesh:GetOwner() return gun end
 function mesh:GetWorld() return world end
 return mesh
end
function FindAllOf(name) if name=='BP_Topaz_BaseTurret_C' then return {gun} end return {} end
function RegisterHook(path,fn)
 assert(path:find('NetMulticast_InvokeGameplayCueExecuted_WithParams'))
 hook=fn
end
local function param(v) return {get=function() return v end} end
function cue(kind,x)
 hook(param({GetOwner=function() return gun end}),
      param({TagName={ToString=function() return 'GameplayCue.Shoot.'..kind end}}),param({}),
      param({Location={X=x,Y=2,Z=3},Normal={X=0,Y=1,Z=0}}))
end
setmetatable(spawned,{__newindex=function(t,k,v)
 v.bReplicates=false
 function v:GetAddress() return self end
 function v:GetFullName() return 'fx' end
 function v:GetWorld() return world end
 rawset(t,k,v)
end})
played={};kicks=0;warmed={}
local load,find=loadfile,StaticFindObject
function StaticFindObject(path)
 if path:find('GameplayStatics') then return {GetTimeSeconds=function() return 10 end} end
 return find(path)
end
function loadfile(path)
 if path:find('turret_anim.lua') then
  return function() return function()
   return {bind=function()end,tick=function()end,stop=function()end,
           fired=function(actor) if actor==gun then kicks=kicks+1 end end}
  end end
 end
 if not path:find('vehicle_anim.lua') then return load(path) end
 return function() return function(env)
  assert(env.effectsOnly and env.world==world)
  return {play=function(row,a,p,q,scale,now)
   assert(a==spawned[1] and not a.bReplicates and q.Yaw==90 and scale>0 and now==10 and p.Y==2 and p.Z==3)
   played[#played+1]=row.layers[1].mesh:match('%.(%w+)$')..':'..p.X
  end,warm=function(row,a)
   assert(a==spawned[1] and not a.bReplicates)
   warmed[#warmed+1]=row.layers[1].mesh:match('%.(%w+)$')..':'..#played
  end,tick=function()end}
 end end
end
"""
