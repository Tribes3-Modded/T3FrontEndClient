"""Turret state, cue and mount checks. The synthetic poses have explicit trigger rows."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import asset_packs
from test_turret_turns import WORLD, T2_TURRET, PACK_ROOT

ROOT = Path(__file__).resolve().parent
BONES = ['Root', 'DumTurn', 'DumElevate', 'Tip']


def turret():
    names = {'powered': 'Raised', 'unpowered': 'Folded', 'destroyed': 'Broken'}
    clips = [{'name': name, 'frames': 1, 'asset': PACK_ROOT + '/Turret/A_' + name,
              'poses': {'first': [[0, 0, z] for _ in BONES]}}
             for name, z in zip(names.values(), [10, 0, -10])]
    animation = {'bones': BONES, 'states': {'children': list(names.values()), 'rest': 'Raised'},
                 'sequences': clips, 'triggers': [{'play': name, 'event': event, 'blend': 1}
                                                for event, name in names.items()]}
    look = dict(bone='DumTurn', allow_rotation=[False, False, True], look_at_axis='AXIS_X',
                limit={'enabled': False}, interp_speed=0, strength=1)
    return dict(mesh=PACK_ROOT + '/Turret/SK_Pose', mesh_kind='skeletal',
                aim={'look_at': [look]}, animation=animation)


def model(data):
    return asset_packs._model({'roles': {'base_turret': {'model': data}}}, 'base_turret', PACK_ROOT)


class TurretStateTests(unittest.TestCase):
    def setUp(self):
        lua = self.lua = LuaRuntime(unpack_returned_tuples=True)
        shapes = lua.execute((ROOT / 'runtime-fixes/asset_pack_shapes.lua').read_text(encoding='utf-8'))
        lua.execute(WORLD + """
            events={}
            function source:GetAddress() return 8 end
            function source:SetVisibility(on) self.visible=on end
            owner.RemoteViewPitch=0
            owner.rotation=90
            function owner:K2_GetActorRotation() return {Yaw=self.rotation} end
            power={r_bOwnerDowned=false,r_bGeneratorPowered=true,GetOwner=function() return owner end}
            owner.PoweredComp=power
            local add=owner.AddComponentByClass
            function owner:AddComponentByClass(class)
             local c=add(self,class)
             function c:GetSkeletalMeshAsset() return {} end
             function c:SetBoneTransformByName(n,t) self[n]=t end
             function c:SetAnimationMode(a,b) assert(a==1 and b==true) end
             function c:SetAnimation(anim) self.anim=anim end
             function c:SetPlayRate(r) assert(r==0 or r==1) end
             function c:SetPosition(s,f) assert(s==0 and f==false) end
             function c:Play(loop) assert(not loop) end
             if class.path=='/Script/Engine.SkeletalMeshComponent' then
              local original=c.GetSocketTransform
              function c:GetSocketTransform(n,space)
               if not self.anim then return original(self,n,space) end
               local z=({Raised=10,Folded=0,Broken=-10})[self.anim.path:match('_([%a]+)$')]
               if space==3 and n~='Root' then z=0 end
               return {Rotation={X=0,Y=0,Z=0,W=z<0 and -1 or 1},Translation={X=0,Y=0,Z=bad and 999 or z}}
              end
             end
             return c
            end
            function load(path)
             return {path=path,GetFullName=function() return 'AnimSequence '..path end}
            end
        """)
        env = lua.table_from({'valid': lua.eval('function(v) return v~=nil and not v.destroyed end'),
                              'report': lua.eval('function(s) events[#events+1]=s end'),
                              'rotator_quat': shapes.rotator_quat, 'quat_mul': shapes.quat_mul,
                              'rotate': shapes.rotate, 'load_asset': lua.globals().load})
        lua.globals().anim = lua.execute((ROOT / 'runtime-fixes/turret_anim.lua').read_text(encoding='utf-8'))(env)
        lua.globals().spec = lua.execute('return ' + asset_packs.apc.lua_value(model(turret())['aim']))
        turns = asset_packs.turret_turns(T2_TURRET, PACK_ROOT)
        lua.globals().turns = lua.execute('return ' + asset_packs.apc.lua_value(turns))

    def test_trigger_mapping_is_explicit_and_confined_to_the_mesh(self):
        self.assertIn('poses', model(turret())['aim'])
        for change in (lambda a: a['triggers'].pop(),
                       lambda a: a['triggers'][0].update(event='target'),
                       lambda a: a['triggers'][0].update(delay=1),
                       lambda a: a['sequences'][1].update(asset=PACK_ROOT + '/Other/A_Bad'),
                       lambda a: a['sequences'][0].update(frames=2),
                       lambda a: a['sequences'][1]['poses']['first'].pop(),
                       lambda a: a['triggers'][1].update(blend=float('nan'))):
            data = turret()
            change(data['animation'])
            aim = model(data)['aim']
            self.assertNotIn('poses', aim)
            self.assertEqual(aim['look_at'], data['aim']['look_at'])

    def test_power_destruction_and_interrupted_repairs_keep_live_aim(self):
        self.lua.execute("""
            anim.bind('a',source,owner,spec,'sentry_turret')
            for i=1,10 do anim.tick(.1) end
            local p=added[1]
            assert(added[2].destroyed and p.Tip.Translation.Z==10)
            assert(p.DumTurn.Rotation.Z>0)
            power.r_bGeneratorPowered=false;anim.tick(.25)
            assert(p.Tip.Translation.Z==7.5)
            owner.rotation=-30;power.r_bOwnerDowned=true;anim.tick(.5)
            assert(p.DumTurn.Rotation.Z<0 and p.Tip.Translation.Z==-1.25)
            anim.tick(.5);assert(p.Tip.Translation.Z==-10)
            power.r_bOwnerDowned=false;anim.tick(1);assert(p.Tip.Translation.Z==0)
            power.r_bGeneratorPowered=true;anim.tick(1);assert(p.Tip.Translation.Z==10)
            power.GetOwner=function() return source end
            power.r_bGeneratorPowered=false;anim.tick(1);assert(p.Tip.Translation.Z==10)
        """)

    def test_bad_animation_is_discarded_without_disabling_aim(self):
        self.lua.execute("""
            bad=true;anim.bind('b',source,owner,spec,'base_turret')
            for i=1,50 do anim.tick(.025) end
            assert(added[2].destroyed and events[3]:find('ASSET_PACK_TURRET_STATE_SKIPPED',1,true))
            owner.rotation=-45;anim.tick(.1);assert(added[1].DumTurn.Rotation.Z<0)
        """)

    def test_stop_releases_incomplete_sample(self):
        self.lua.execute("""
            anim.bind('c',source,owner,spec,'base_turret')
            anim.tick(.01);anim.stop()
            assert(added[1].destroyed and added[2].destroyed and source.visible)
        """)

    def test_turning_back_to_rest_writes_the_whole_chain_once(self):
        self.lua.execute("""
            anim.bind_turns('t',source,owner,turns,'base_turret')
            anim.tick(1);local pose=added[1]
            assert(pose.Tip.Rotation.Z>.5)
            owner.rotation=0;anim.tick(1)
            assert(pose.DumTurn.Rotation.Z==0 and pose.Tip.Rotation.Z==0)
            local written=pose.Tip;anim.tick(1);assert(written==pose.Tip)
        """)

    def test_pending_and_active_alternates_hide_the_pose_and_barrel(self):
        self.lua.execute("""
            source.visible=true
            anim.bind_turns('t',source,owner,turns,'base_turret',{barrel='barrel_aa'})
            assert(not anim.set_alternate(owner,source,true))
            anim.tick(.1)
            assert(source.visible and not added[1].visible and not added[2].visible)
            assert(anim.set_alternate(owner,source,false))
            assert(not source.visible and added[1].visible and added[2].visible)
            assert(not anim.set_alternate(owner,owner,true) and not source.visible)
            assert(anim.set_alternate(owner,source,true))
            anim.tick(.1)
            assert(source.visible and not added[1].visible and not added[2].visible)
            anim.stop()
            assert(not anim.set_alternate(owner,source,false))
        """)

    def test_recycled_owner_does_not_lose_or_redirect_fire(self):
        self.lua.execute("""
            local function mount()
             anim.bind_turns('t',source,owner,turns,'base_turret',{barrel='barrel_aa'})
             anim.tick(.1)
            end
            mount()
            local old=owner
            owner=setmetatable({},{__index=old})
            mount()
            local barrel=added[4]
            old.destroyed=true
            owner.destroyed=false
            anim.tick(.1)
            anim.fired(owner)
            assert(barrel.anim and barrel.anim.path:find('A_AA_Fire1',1,true))
            anim.set_alternate(owner,source,true)
            anim.fired(owner)
            assert(barrel.anim.path:find('A_AA_Fire1',1,true))
        """)
