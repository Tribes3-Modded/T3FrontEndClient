"""Replicated vehicle_spawned clips. Use the real event receiver with a synthetic fitted model."""
import unittest

from asset_pack_contract import _scenery_animation, lua_value
from asset_packs import object_path
import test_vehicle_client as client

SETUP = """
env.pads,env.sceneryMeshes={},{}
local path='/Game/Community/AssetPacks/T2/VEH/Bay/'
env.rows.roles={grav_cycle={spawn_animation=spec}}
local clip=object()
clip.name='AnimSequence '..path..'Open.Open'
local find=StaticFindObject
function StaticFindObject(name)
 if name~=path..'Open.Open' then return find(name) end
 if onLoad then onLoad() end
 return clip
end
function fit(a)
 local c=a.RootComponent
 a.SkeletalMeshComponent=c
 function a:GetActorEnableCollision()return false end
 c.asset=object();c.asset.name='SkeletalMesh '..spec.mesh
 c.count=0
 c.owner=a
 function c:GetOwner()return self.owner end
 function c:GetCollisionEnabled()return 0 end
 function c:GetSkeletalMeshAsset()return self.asset end
 function c:IsVisible()return true end
 function c:SetAnimationMode(mode,force) assert(mode==1 and force==true);self.count=self.count+1 end
 function c:SetAnimation(asset)assert(asset==clip)end
 function c:SetPlayRate(rate)self.rate=rate end
 function c:SetPosition(time,cues)assert(cues==false);self.time=time end
 function c:Play(loop)self.loop=loop end
 return c
end
function craft(id)
 vehicle(id,'grav_cycle')
 return fit(visible[id].actor)
end
function near(a,b)assert(math.abs(a-b)<.001,tostring(a)..' versus '..b)end
"""


class SpawnClipTests(unittest.TestCase):
    start = client.VehicleClientTests.start
    assert_healthy = client.VehicleClientTests.assert_healthy

    def scene(self, extra=''):
        source = (client.RUNTIME / 'vehicle_anim.lua').read_text('utf-8')
        path = '/Game/Community/AssetPacks/T2/VEH/Bay/'
        clip = dict(name='Open', asset=path + 'Open', length=2, poses=dict(first=[[0, 0, 0]]))
        data = dict(states=dict(rest='Open'), triggers=[dict(event='vehicle_spawned', play='Open')],
                    bones=['Root'], sequences=[clip])
        projected = _scenery_animation(dict(model=dict(animation=data)))
        spec = dict(projected, mesh=object_path(path + 'Hull'))
        return self.start('modules.anim=(function()\n' + source + '\nend)()\nspec=' + lua_value(spec) + SETUP + extra)

    def test_rpc_only_once_and_catch_up(self):
        self.scene()("""
            local first=craft(1)
            service.spawned(object(),'1');service.spawned(pc,'01');tick()
            assert(first.count==0)
            service.spawned(pc,'2');tick()
            local c=craft(2);tick()
            assert(c.count==1 and not c.loop and c.rate==1)
            near(c.time,.4)
            service.spawned(pc,'2');tick();assert(c.count==1)
            service.spawned(pc,'3');tick({},1.3)
            assert(craft(3).count==0);tick();assert(visible[3].actor.RootComponent.count==0)
            assert(first.count==0)
        """)

    def test_delayed_activation_rechecks_the_original_mesh_and_world(self):
        for change in ('c.owner=object()', 'c.asset=object()', 'c.name="recycled"',
                       'c.owner.world=object()', 'service.wreck(pc,"1")', 'ended=true'):
            with self.subTest(change=change):
                self.scene("spec.triggers[1].delay=.5")("""
                    local c,ok=craft(1),craft(2)
                    service.spawned(pc,'1');service.spawned(pc,'2');tick()
                    assert(c.count==0 and ok.count==0)
                    """ + change + """
                    tick({},.4)
                    assert(c.count==0 and ok.count==(ended and 0 or 1))
                    if not ended then near(ok.time,.1) end
                """)

    def test_pose_does_not_invent_a_spawn_and_replica_inherits_clock(self):
        self.scene()("""
            local actor=object();actor.RootComponent=object();actor.authority=true;actor.bReplicates=false
            local copy=fit(actor)
            env.fleet.observer=function(role,id)
             return {observer=function()return actor end,release=function()actor.dead=true end}
            end
            service.spawned(pc,'7|grav_cycle|2|10|0|0|0|0|0','t3vehicleposev1')
            tick();assert(copy.count==0)
            service.spawned(pc,'7');tick()
            assert(copy.count==1);near(copy.time,.2)
            local c=craft(7);tick()
            assert(copy.count==1 and c.count==1)
            near(c.time,.4)
            tick();assert(c.count==1)
        """)

    def test_delay_and_loop_on_the_event_clock(self):
        self.scene("spec.loop=true;spec.triggers[1].delay=5")("""
            local c=craft(1);service.spawned(pc,'1')
            tick();tick({},4.6);assert(c.count==0)
            tick({},2.5);assert(c.count==1 and c.loop)
            near(c.time,.3)
        """)

    def test_mesh_replacement_during_load_cancels_before_first_write(self):
        self.scene()("""
            local c=craft(1);onLoad=function() c.owner=object() end
            service.spawned(pc,'1');tick();assert(c.count==0)
            onLoad=nil
            local other=craft(2);service.spawned(pc,'2');tick();assert(other.count==1)
        """)

    def test_clock_reset_drops_delayed_play(self):
        self.scene("spec.triggers[1].delay=.5")("""
            local c=craft(1)
            service.spawned(pc,'1');tick()
            tick({},-.1);tick({},.6)
            assert(c.count==0)
        """)

    def test_unrelated_role_and_unknown_mesh_remain_static(self):
        self.scene()("""
            local wrong=craft(1);wrong.asset.name='SkeletalMesh Other'
            vehicle(2,'assault_tank')
            local other=fit(visible[2].actor)
            service.spawned(pc,'1');service.spawned(pc,'2')
            local valid=craft(3);service.spawned(pc,'3');tick()
            assert(wrong.count==0 and other.count==0 and valid.count==1)
        """)
