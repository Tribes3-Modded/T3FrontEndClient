"""Destruction notices through the real passenger/spectator runtime and synthetic UE components."""
import unittest

import test_vehicle_client as client


SETUP = r"""
env.player=false;ps.bOnlySpectator=true
env.rows.packs={{id='TA-VEH',version=version}}
local spec={role=role,scale=1.92,paints={'body'}}
if role=='assault_tank' then spec.paints[2]='top' end
env.rows.vehicles.choices={{spec=spec}}
local find=StaticFindObject
local reloaded={}
local lampClass,poseClass=object(),object()
lampClass.name='Class /Script/Engine.PointLightComponent'
poseClass.name='Class /Script/Engine.PoseableMeshComponent'
function StaticFindObject(k)
 if reloaded[k] then return reloaded[k] end
 if k=='/Script/Engine.PointLightComponent' then return lampClass end
 if k=='/Script/Engine.PoseableMeshComponent' then return poseClass end
 return find(k)
end
local count=({grav_cycle=14,scout_flier=24,assault_tank=104})[role]
local crew=vehicle(37,role)
local mesh,body,gun=object(),object(),object()
mesh.name='SkeletalMesh /Game/Packs/SK_Craft.SK_Craft'
body.name='MaterialInstanceConstant /Game/Packs/MI_Body.MI_Body'
gun.name='MaterialInstanceConstant /Game/Packs/MI_Top.MI_Top'
-- vehicle-kept-assets: the model is gone, the collector frees its mesh and paint, their slots come back as other
-- objects that IsValid() still accepts, and the next find of each path is a new object.
function collect()
 local fresh={}
 for _,o in ipairs({mesh,body,gun}) do
  local f=object();f.name=o.name;reloaded[o.name:match('^%S+ (.+)$')]=f;fresh[#fresh+1]=f
  o.name='Texture2D /Engine/Transient.Reused'
 end
 mesh,body,gun=fresh[1],fresh[2],fresh[3]
 found=fresh
end
local root=visible[37].actor.RootComponent
local loc={X=5100,Y=-4210,Z=60}
function root:GetSkeletalMeshAsset() return mesh end
function root:GetMaterial(i) if i==0 then return body elseif i==1 then return gun end end
function root:K2_GetComponentLocation() return loc end
function root:K2_GetComponentRotation() return {Yaw=115,Pitch=10,Roll=0} end
function crew:GetVelocity() return {X=8000,Y=0,Z=100} end
function vanish() visible[37]=nil;crew.dead=true;root.dead=true;loc.X=-1000 end
owner=object()
owner.bReplicates=false
env.pads={b=owner}
env.shapes.rotator_quat=function(r)return {X=0,Y=0,Z=math.sin(r[2]*math.pi/360),W=math.cos(r[2]*math.pi/360)} end
env.shapes.quat_mul=function(a,b)assert(b.W==1);return a end
local function rest(z)
 return {Translation={X=1,Y=2,Z=z or 3},Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}}
end
created,cleared=0,0
function owner:AddComponentByClass(kind,manual,tr,defer)
 assert(manual and not defer and tr.Translation.X==5100 and tr.Rotation.Z>.8)
 local c=object()
 created=created+1
 c.bReplicates=false
 function c:GetOwner()return owner end
 function c:K2_DestroyComponent(a)assert(a==owner and not self.dead);self.dead=true;cleared=cleared+1 end
 function c:SetVisibility(on,kids)assert(not kids);self.visible=on end
 function c:SetMobility(m)assert(m==2) end
 function c:K2_SetWorldLocation(p,sweep,_,teleport) assert(not sweep and teleport);self.pos=p end
 if kind==lampClass then
  lamp=c
  function lamp:SetCastShadows(enabled)assert(not enabled)end
  function lamp:SetAttenuationRadius(radius)assert(radius>950)end
  function lamp:SetLightColor(rgb,srgb)assert(rgb.R==1 and not srgb)end
  function lamp:SetIntensity(n)self.brightness=n end
  return lamp
 end
 assert(kind==poseClass)
 pose=c;pose.targets={};pose.materials={};pose.probes=0
 function pose:SetCollisionEnabled(n)assert(n==0);self.coll=n end
 function pose:GetCollisionEnabled()return self.coll end
 function pose:SetAbsolute(a,b,c)assert(a and b and c)end
 function pose:SetSkinnedAssetAndUpdate(m,b)assert(m==mesh and b and self.visible==false and self.coll==0);self.mesh=m end
 function pose:GetSkinnedAsset()return self.mesh end
 function pose:GetNumBones()return count end
 function pose:GetBoneName(i)return 'Bone'..i end
 function pose:GetRefPoseTransform(i)self.probes=self.probes+1;return rest()end
 function pose:GetSocketTransform(n,space)
  if space==3 then return rest(bad and 8 or 3) end
  -- RTS_Actor would measure this against the remote pad, including its
  -- yaw and scale. The setter takes the mesh's own component frame.
  if space==1 then
   local t=rest(1050)
   t.Translation.X=-2530;t.Translation.Y=7200;t.Scale3D.X=1.92
   t.Rotation={X=0,Y=0,Z=.8,W=.6}
   return t
  end
  assert(space==2)
  return self.targets[n] or rest()
 end
 function pose:GetBoneIndex(n)if missing then return -1 end;return 1 end
 function pose:SetBoneTransformByName(n,t,space)
  assert(space==1 and n~='Root' and n~='Driver' and n~='Passenger')
  assert(t.Scale3D.X==1 and math.abs(t.Translation.X)<250 and math.abs(t.Translation.Z)<200)
  if not stalled then self.targets[n]=t end
 end
 function pose:SetMaterial(i,m)assert(m==(i==0 and body or gun));self.materials[i]=m end
 function pose:GetMaterial(i)return self.materials[i] end
 function pose:K2_SetWorldTransform(t,sw,_,tp)
  assert(not sw and tp and t.Scale3D.X==spec.scale and t.Translation.X==5100)
 end
 return c
end
function death()
 service.wreck(pc,'37');service.wreck(pc,'37')
end
"""


class VehicleDebrisTests(unittest.TestCase):
    def boot(self, role='grav_cycle', version='local'):
        # Reuse the engine shim without inheriting its unrelated tests.
        case = client.VehicleClientTests()
        self.addCleanup(case.doCleanups)
        self.addCleanup(lambda: self.assertEqual(case.actions(), []))
        run = case.start(f"version='{version}';role='{role}'\n" + SETUP)
        self.addCleanup(case.assert_healthy, case.lua)
        run('tick()')
        return run

    def test_only_the_lost_replica_breaks_up_once_on_either_delivery_order(self):
        for role, bone in [('grav_cycle', 'handleSteering'), ('scout_flier', 'L_rearEngine'),
                           ('assault_tank', 'turretRotate')]:
            for early in (True, False):
                with self.subTest(role=role, notice_first=early):
                    run = self.boot(role)
                    if early:
                        run('death();tick(nil,.03);assert(lamp and not pose);vanish()')
                    else:
                        run('vanish();tick(nil,.11);death()')
                    run("""
                        tick(nil,.03);assert(lamp.brightness>0 and pose.visible==false)
                        tick(nil,.03);assert(not pose.visible and pose.probes==pose:GetNumBones())
                        tick(nil,.03);assert(pose.visible and pose.pos.X>5100 and pose.pos.X<5160)
                        assert(pose.pos.Y==-4210 and pose.pos.Z>60 and pose.coll==0)
                        local before=pose.targets['%s'].Translation.Z
                        tick(nil,.06);assert(pose.targets['%s'].Translation.Z>before)
                        death();tick(nil,.60);death();tick()
                        assert(created==2 and cleared==2 and not pose.visible and lamp.dead)
                    """ % (bone, bone))

    def test_repaired_published_tank_breaks_up_with_both_materials(self):
        run = self.boot('assault_tank', '2026.12.19.001')
        run('''death();vanish();tick(nil,.04);tick(nil,.04);tick(nil,.04)
            assert(lamp and pose.visible and pose.coll==0 and pose.materials[0] and pose.materials[1])
            tick(nil,.72);assert(cleared==2)''')

    def test_no_wreck_after_voluntary_exit_old_notice_or_foreign_event(self):
        run = self.boot()
        run("""
            service.wreck(object(),'37');service.wreck(pc,'037');service.wreck(pc,'37|bad')
            service.wreck(pc,'38');vanish();tick(nil,1.02);death();assert(created==0)
        """)

    def test_a_blocked_exit_keeps_the_real_craft_without_a_duplicate_shell(self):
        run = self.boot()
        run('death();tick(nil,.1);tick(nil,.25);vanish();tick(nil,.1);tick(nil,.3);assert(created==1 and cleared==1)')

    def test_failed_reference_pose_missing_bone_or_unresponsive_skin_never_flashes_bad_geometry(self):
        for condition in ('bad', 'missing', 'stalled'):
            with self.subTest(condition=condition):
                run = self.boot()
                run(condition + """=true;death();vanish()
                    for i=1,14 do tick(nil,.04);assert(not pose.visible)end
                    assert(cleared==2)
                """)

    COLLECTED = """death();vanish();collect()
        tick(nil,.04);tick(nil,.04);tick(nil,.04)
        assert(pose and pose.visible,'the wreck did not show')
        assert(pose.mesh==found[1] and pose.materials[0]==found[2],'the wreck is not the found assets')
        assert(role~='assault_tank' or pose.materials[1]==found[3],'the wreck is not the found assets')
        tick(nil,.72)"""

    def test_guard_a_wreck_never_draws_a_collected_mesh_or_paint(self):
        for role in ('grav_cycle', 'assault_tank'):
            with self.subTest(role=role):
                self.boot(role)(self.COLLECTED)

    def test_undo_proof_the_wreck_asset_guard_fails_without_the_fix(self):
        from lupa.lua54 import LuaError
        source = (client.RUNTIME / 'vehicle_debris.lua').read_text('utf8')
        fixed = ("  t.mesh=assert(kept(t.mesh,t.meshName),'debris_mesh_gone')\n"
                 "  for i,m in ipairs(t.materials) do t.materials[i]=assert(kept(m,t.materialNames[i]),'debris_material_gone') end\n")
        self.assertEqual(source.count(fixed), 1)
        client.RUNTIME_SOURCE_OVERRIDE['vehicle_debris.lua'] = source.replace(fixed, '')
        try:
            case = client.VehicleClientTests()
            run = case.start("version='local';role='grav_cycle'\n" + SETUP)
            run('tick()')
            with self.assertRaisesRegex(LuaError, 'the wreck did not show'):
                run(self.COLLECTED)
        finally:
            client.RUNTIME_SOURCE_OVERRIDE.pop('vehicle_debris.lua', None)
            case.doCleanups()

    def test_no_local_components_on_a_replicated_pad(self):
        run = self.boot()
        run('owner.bReplicates=true;death();vanish();tick(nil,.05);assert(created==0)')

    def test_early_teardown_and_clock_reset_remove_owned_components(self):
        for finish in ('service.stop()', 'now=0;tick(nil,.01)'):
            with self.subTest(finish=finish):
                run = self.boot('scout_flier')
                run('death();vanish();tick(nil,.04);' + finish + ';assert(created==2 and cleared==2)')
