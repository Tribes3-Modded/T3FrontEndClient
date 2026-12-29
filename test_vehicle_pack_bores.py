"""Shared vehicle geometry from gameplay data only (Starter #785, backend #1070)."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc


RUNTIME = Path(__file__).resolve().parent / 'runtime-fixes'


def frame(bone, x=0, y=0, z=0, yaw=0):
    return dict(bone=bone, location=[x, y, z], rotation=[0, yaw, 0])


def joint(name, parent, *args):
    f = frame(name, *args)
    return dict(name=f.pop('bone'), parent=parent, **f)


def twin():
    # Parent yaw +90, inverse child yaw -90. At the muzzle the two turns cancel.
    parts, muzzles = [], []
    for name, y in (('left', -1), ('right', 1)):
        parts.append(dict(id=name, parent='role', parent_socket='Mount10', child_socket='MountPoint',
                          offset=dict(location=[y, 0, 0], rotation=[0, 0, 0]), fires='bolt',
                          skeleton=[joint('base', None), joint('MountPoint', 'base', 1, 0, 0, 90),
                                    joint('tip', 'base', 4, 0, 0)]))
        muzzles.append(dict(frame('tip', 1), part=name, seat='driver', weapon=0))
    return dict(parts=parts, muzzles=muzzles,
                skeleton=[joint('root', None, 1), joint('Mount10', 'root', 0, 0, 2, 90)])


class VehiclePackBores(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        for name in ('asset_pack_shapes', 'vehicle_mounts', 'vehicle_hover'):
            self.lua.globals()[name] = self.lua.execute((RUNTIME / (name + '.lua')).read_text(encoding='utf8'))
        self.lua.globals().digest = apc.TA_VEHICLE_PACK[1]
        self.lua.execute("""
            hash=string.rep('a',64)
            rows={packs={{id='T2-BASE',sha256=string.rep('b',64)},{id='T2-VEH',sha256=hash}},
                  cm_per_unit=100,vehicles={pack='T2-VEH',sha256=hash},
                  roles={scout_flier={source_scale=.5,pack='T2-VEH'},
                         assault_tank={source_scale=1,pack='T2-VEH',turns={
                             {seat='gunner:1',low=-10,high=90,yaw_rate=500,pitch_rate=500}}},
                         grav_cycle={source_scale=1,pack='T2-VEH'}}}
            env={rows=rows,shapes=asset_pack_shapes}
            body={K2_GetComponentLocation=function()return {X=100,Y=200,Z=20} end,
                  K2_GetComponentRotation=function()return {Pitch=0,Yaw=-90,Roll=0} end}
            mesh={K2_GetComponentLocation=body.K2_GetComponentLocation,
                  K2_GetComponentRotation=function()return {Pitch=0,Yaw=0,Roll=0} end}
        """)

    def test_fixed_pair_mounts_follow_source_sockets_and_fire_order(self):
        bores = apc._vehicle_bores(twin())
        self.assertEqual(len(bores), 2)
        for item, y in zip(bores, (-1, 1)):
            for n, want in zip(item['location'] + item['direction'], [5, y, 2, 1, 0, 0]):
                self.assertAlmostEqual(n, want)
        self.lua.execute('rows.roles.scout_flier.bores=' + apc.lua_value(bores))
        self.lua.execute("""
            local ray,step,sight,sighted,holds=vehicle_mounts(env)
            assert(sighted('scout_flier') and holds('scout_flier'))
            env.boomFor={scout_flier={pitch=0}}
            env.boomArm=function() return 0,0 end
            env.boomPivot=function()return {X=12,Y=0,Z=37} end
            local car={K2_GetActorLocation=body.K2_GetComponentLocation,K2_GetActorRotation=mesh.K2_GetComponentRotation}
            local eye,ahead=sight('scout_flier',car,0,0)
            assert(eye.X==112 and eye.Y==200 and eye.Z==57 and ahead.X==1)
            assert(not holds('grav_cycle') and not sighted('assault_tank'))
            for i=0,3 do
             for _,observer in ipairs({false,true}) do
              local _,s,g,n=ray('scout_flier',false,observer and mesh or body,i,40,nil,observer)
              local function near(a,b) return math.abs(a-b)<.00001 end
              assert(n==1+i%2 and near(s.X,350) and near(s.Y,n==1 and 150 or 250) and near(s.Z,120))
              assert(near(g.X,390) and near(g.Y,s.Y) and near(g.Z,s.Z))
             end
            end
            assert(not ray('scout_flier',true,body,0,40))
        """)

    def test_unavailable_bores_keep_the_gunner_turn_without_ta_muzzles(self):
        self.lua.execute("""
            local ray,step,_,sighted,holds=vehicle_mounts(env)
            local tank=vehicle_hover('assault_tank',nil,1.92,nil,nil,nil,nil,rows)
            local limits=tank.turns('gunner:1')
            local a=step(limits,{yaw=0,pitch=0},body,{Yaw=50,Pitch=-40},.04)
            assert(math.abs(a.yaw-20)<.00001 and math.abs(a.pitch+10)<.00001)
            for role in pairs(rows.roles) do
             assert(not ray(role,false,body,0,40) and not ray(role,true,body,0,40))
             assert(not sighted(role) and not holds(role))
            end
            local slot=rows.roles.scout_flier
            slot.bores={{location={1,2,3},direction={1,0,0}},{location={1,2,3},direction={1,1,0}}}
            assert(not vehicle_mounts(env)('scout_flier',false,body,0,40))
        """)

    def test_conflicting_ownership_or_unknown_weapon_refuses_both_barrels(self):
        for change in (lambda g: g['muzzles'][0].update(weapon=1),
                       lambda g: g['muzzles'][0].update(seat='gunner:1'),
                       lambda g: g['muzzles'][1].update(part='left'),
                       lambda g: g['parts'][0].update(swap_group='barrel'),
                       lambda g: g['parts'][0].update(child_socket='absent'),
                       lambda g: g['parts'][0].update(fires=None),
                       lambda g: g.update(turns=[{}]),
                       lambda g: g['skeleton'][0].update(parent='Mount10')):
            data = twin()
            change(data)
            self.assertEqual(apc._vehicle_bores(data), [])

    def test_only_the_exact_declared_fleet_uses_pack_bores(self):
        self.lua.execute("""
            rows.vehicles.sha256=string.rep('b',64)
            assert(not vehicle_mounts(env))
            rows.vehicles.sha256=hash
            rows.packs[3]=rows.packs[2]
            assert(not vehicle_mounts(env))
            rows.packs[3]={id='TA-VEH',sha256=digest}
            assert(not vehicle_mounts(env))
            rows.packs={rows.packs[3]}
            assert(not vehicle_mounts(env))
            rows.vehicles=nil
            rows.roles.scout_flier.pack='TA-VEH'
            local ray=vehicle_mounts(env)
            assert(ray('scout_flier',false,body,0,40))
            rows.packs[1].sha256=hash
            assert(not vehicle_mounts(env))
        """)
