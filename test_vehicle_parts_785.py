"""Starter #785. Fixed vehicle mounts against a synthetic seat, with no fleet release."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

from asset_pack_contract import lua_value
from asset_packs import _vehicle_mounts
from test_mounted_turns import entry, project
import test_vehicle_client as client

RUNTIME = Path(__file__).resolve().parent / 'runtime-fixes'
ROOT = '/Game/Community/AssetPacks/T2/VEH'
ROLE = 'assault_tank'


class MountedVehicleTests(unittest.TestCase):
    start = client.VehicleClientTests.start
    assert_healthy = client.VehicleClientTests.assert_healthy

    def setUp(self):
        tank = entry()
        self.game = tank['gameplay']
        self.parts = {
            p['id']: dict(mesh=ROOT + '/Model/' + p['id'], mesh_kind='skeletal',
                          materials=[dict(slot=0, instance=ROOT + '/Model/Mat')])
            for p in self.game['parts']
        }
        self.parts['barrel_mortar']['animation'] = dict(
            triggers=[dict(event='fire', play='Fire')],
            sequences=[dict(name='Fire', asset=ROOT + '/Model/Fire', length=.3)])
        self.game['muzzles'] = [dict(seat='gunner:1', part='barrel_mortar', weapon=0)]
        tank['model'] = dict(mesh=ROOT + '/Model/Hull', mesh_kind='skeletal', parts=self.parts)
        self.doc = dict(asset_root=ROOT, roles={ROLE: tank})
        self.row = project(tank)['roles'][ROLE]

    def model(self):
        return _vehicle_mounts(self.doc, ROLE, self.row)

    def scene(self):
        model = self.model()
        self.assertIsNotNone(model)
        lua = LuaRuntime()
        for name, filename in (('shapes', 'asset_pack_shapes'), ('make', 'vehicle_nozzles')):
            lua.globals()[name] = lua.execute((RUNTIME / (filename + '.lua')).read_text('utf-8'))
        lua.execute('model=' + lua_value(model))
        lua.execute(SCENE)
        return lua.execute

    def test_parts_are_local_and_turn_together(self):
        self.scene()("""
            service.tick(0,aim)
            assert(#parts==3 and #errors==0,errors[1])
            local t,b,c=table.unpack(parts)
            assert(t.parent==root and t.socket=='Mount10')
            assert(b.parent==t and b.socket=='mount0' and c.parent==t and c.socket=='mount1')
            assert(b.relative.Translation.X==-3 and c.relative.Translation.X==-3)
            for _,p in ipairs(parts) do assert(p.visible and p.collision==0 and p.mat) end
            for _,name in ipairs({'mount0','mount1'}) do
             local pose=t.poses[name]
             assert(math.abs(pose.Translation.X)<.001 and math.abs(pose.Translation.Y-4)<.001)
             local f=shapes.rotate(pose.Rotation,{1,0,0})
             assert(math.abs(f[1])<.001 and math.abs(f[2]-.5)<.001 and f[3]>.86)
            end
            service.tick(.01,{})
            assert(t.poses.mount0.Translation.X==4 and t.poses.mount1.Rotation.W==1)
            service.close()
            assert(root.visible and b.dead and c.dead and t.dead and not root.dead)
        """)

    def test_refused_component_rolls_back_only_our_parts(self):
        self.scene()("""
            refuse=3
            service.tick(0,aim)
            assert(#parts==3 and #errors==1 and errors[1]:find('attach_mount'))
            for _,p in ipairs(parts) do assert(p.dead and not p.visible) end
            assert(root.visible and not root.dead)
        """)

    def test_fire_requires_same_vehicle_and_unambiguous_barrel(self):
        self.scene()("""
            service.tick(0,aim)
            service.fire(7,0,1,0)
            service.fire(7,1,2,0)
            assert(not played)
            service.fire(7,1,1,.1)
            assert(played==1 and parts[2].clip:GetFullName():find('Fire.Fire',1,true))
            source={}
            service.fire(7,1,1,.2)
            assert(played==1)
        """)
        self.game['muzzles'].append(dict(seat='gunner:1', part='barrel_chaingun', weapon=1))
        self.assertNotIn('gunner', self.model())

    def test_stalled_pose_is_removed_without_touching_the_hull(self):
        self.scene()("""
            service.tick(0,aim)
            stalled=true
            service.tick(.1,aim)
            assert(not parts[1].dead)
            service.tick(.61,aim)
            assert(#errors==1 and errors[1]:find('mount_pose_stalled'))
            assert(parts[1].dead and root.visible and not root.dead)
        """)

    def test_changed_owner_is_not_destroyed(self):
        self.scene()("""
            service.tick(0,aim)
            parts[2].owner=obj()
            service.tick(.1,aim)
            assert(#errors==1 and not parts[2].dead and parts[3].dead and parts[1].dead)
        """)

    def test_foreign_assets_missing_sockets_and_missing_limits_stay_off(self):
        self.assertIsNotNone(self.model())
        original = self.parts['turret']['mesh']
        self.parts['turret']['mesh'] = original.replace('T2/', 'TA/')
        self.assertIsNone(self.model())
        self.parts['turret']['mesh'] = original
        self.game['parts'][1]['parent_socket'] = 'notPresent'
        self.assertIsNone(self.model())
        self.game['parts'][1]['parent_socket'] = 'mount0'
        self.row.pop('mounted_turns')
        self.assertIsNone(self.model())

    def test_wire_validates_mounted_seat_pitch(self):
        self.row['mounted_model'] = self.model()
        run = self.start(client.WEAPON_FIXTURE + ' env.rows.roles={assault_tank=' + lua_value(self.row) + '}' + """
            local factory=modules.hud
            modules.hud=function(e)
             local hud,remove,guide=factory(e)
             return hud,remove,function(row,passenger,ray,seq,now,aim)
              received=aim
              return guide(row,passenger,ray,seq,now,aim)
             end
            end
        """)
        run("""
            mount(13,'assault_tank',true);tick()
            local function send(r)
             service.spawned(pc,'aim|13|0|0|0|'..r,'t3vehicleposev1');tick()
            end
            send(-1001);assert(not received)
            send(9001);assert(not received)
            send(9000);assert(received and received.gunner.pitch==90)
        """)


SCENE = """
function obj()
 return {GetAddress=function(self)return self end}
end
function FName(s)return s end
function StaticFindObject(path)
 local o=obj()
 local kind=path:find('/Script/') and 'Class' or path:find('/Mat%.') and 'MaterialInstanceConstant'
            or path:find('/Fire%.') and 'AnimSequence' or 'SkeletalMesh'
 function o:GetFullName()return kind..' '..path end
 return o
end
world,actor,root,parts,errors=obj(),obj(),obj(),{},{}
root.visible=true
root.mesh=StaticFindObject(model.mesh)
function root:GetSkeletalMeshAsset()return self.mesh end
function root:IsVisible()return self.visible end
function root:GetBoneIndex(name)return name=='Mount10' and 0 or -1 end
actor.RootComponent=root
function actor:HasAuthority()return false end
function actor:GetWorld()return world end
function actor:AddComponentByClass(cls,manual,tr,deferred)
 local c=obj()
 parts[#parts+1]=c
 c.owner,c.bReplicates,c.poses=self,false,{}
 function c:GetOwner()return self.owner end
 function c:SetVisibility(v)self.visible=v end
 function c:SetCollisionEnabled(v)self.collision=v end
 function c:GetCollisionEnabled()return self.collision end
 function c:SetSkinnedAssetAndUpdate(m)self.mesh=m end
 function c:GetSkinnedAsset()return self.mesh end
 function c:SetMaterial(_,mat)self.mat=mat end
 function c:GetMaterial()return self.mat end
 function c:K2_AttachToComponent(parent,socket)self.parent,self.socket=parent,socket;return #parts~=refuse end
 function c:GetAttachParent()return self.parent end
 function c:GetBoneIndex()return 0 end
 function c:GetSocketTransform(name,space)
  assert(space==2)
  if self.poses[name] and not stalled then return self.poses[name] end
  local x=name=='mountPoint' and 3 or name=='dumTurn' and 0 or 4
  return {Translation={X=x,Y=0,Z=0},Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}}
 end
 function c:K2_SetRelativeTransform(t)self.relative=t end
 function c:SetBoneTransformByName(n,t,space)assert(space==1);self.poses[n]=t end
 function c:K2_DestroyComponent(owner)assert(owner==self.owner);self.dead=true end
 function c:SetAnimationMode()end
 function c:SetAnimation(a)self.clip=a end
 function c:SetPlayRate()end
 function c:SetPosition()end
 function c:Play(loop)assert(not loop);played=(played or 0)+1 end
 return c
end
row={id=7,actor=actor,role='assault_tank'}
source=row
aim={[7]={gunner={yaw=90,pitch=60},driver={yaw=0,pitch=0}}}
service=make({world=world,shapes=shapes,valid=function(o)return o and not o.dead end,
 report=function(s)errors[#errors+1]=s end,rows={roles={assault_tank={mounted_model=model}}}},
 {replica=function()return row end,eachReplica=function(f)f(row) end,shotSource=function()return source end})
"""
