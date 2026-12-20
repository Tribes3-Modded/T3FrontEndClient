"""TA base turret aim and recoil on the pack model (#648, T3BackEndServer#872): the real turret_anim.lua math."""
import math
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

ROOT = Path(__file__).resolve().parent
MODULE = ROOT / 'runtime-fixes/turret_anim.lua'
SHAPES = ROOT / 'runtime-fixes/asset_pack_shapes.lua'

# TA's heavy turret controls as Tribes3MapTool#427 reads them (model.aim), on a two-bone stand-in skeleton: the yaw
# bone at the origin and the pitch bone above it, both in the reference pose.
FIXTURE = r"""
function look(control,bone,limit,enabled,invert)
 return {control=control,bone=bone,look_at_axis='AXIS_X',up_axis='AXIS_Z',invert_look_at_axis=invert,
  allow_rotation={false,false,true},allow_rotation_space='BCS_BoneSpace',
  limit={enabled=enabled,max_angle=limit,outer_max_angle=90,from_ref_pose=false},
  interp_speed=0,blend_in=0.33,blend_out=0.33,strength=1}
end
spec={look_at={look('YawLookAt','Yaw',0,false,false),look('PitchLookAt','Pitch',40,true,false)},
 recoil={{control='GunBarrelRecoil',bone='Barrel',bone_space=true,duration=1.5,
  rotation={amplitude={0,0,0},frequency={0,0,0},phase={0,0,0},phase_start={'ERS_Zero','ERS_Zero','ERS_Zero'}},
  location={amplitude={0,-7,0},frequency={0,10,0},phase={0,7.3825,0},phase_start={'ERS_Zero','ERS_Zero','ERS_Zero'}},
  blend_in=0,blend_out=0,blend_type='ABT_EaseInOutExponent2',strength=1}}}
-- The pitch bone turns about its own Z, so it lies on its side: its Z is the yaw bone's Y.
local side={X=-math.sqrt(.5),Y=0,Z=0,W=math.sqrt(.5)}
function item()
 return {spec=spec,look={{angle=0},{angle=0}},kicks={},
  ref={Yaw={q={X=0,Y=0,Z=0,W=1},p={0,0,0}},Pitch={q=side,p={0,0,18}},Barrel={q=side,p={30,0,18}}},
  below={Yaw={'Yaw','Pitch','Barrel'},Pitch={'Pitch','Barrel'},Barrel={'Barrel'}}}
end
"""


class TurretAimTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        shapes = self.lua.execute(SHAPES.read_text(encoding='utf-8'))
        self.lua.execute(FIXTURE)
        env = self.lua.table_from({'valid': self.lua.eval('function(x) return x~=nil end'),
                                   'report': self.lua.eval('function() end'),
                                   'rotator_quat': shapes.rotator_quat, 'quat_mul': shapes.quat_mul,
                                   'rotate': shapes.rotate})
        self.module = self.lua.execute(MODULE.read_text(encoding='utf-8'))(env)
        self.identity = self.lua.table_from({'X': 0, 'Y': 0, 'Z': 0, 'W': 1})

    def direction(self, yaw, pitch_byte):
        d, _ = self.module.aim_direction(self.identity, yaw, pitch_byte)
        return [d[1], d[2], d[3]]

    def pose(self, yaw, pitch_byte, item=None, dt=0.016):
        item = item or self.lua.globals().item()
        d, _ = self.module.aim_direction(self.identity, yaw, pitch_byte)
        return item, self.module.solve(item, d, dt)

    def test_remote_view_pitch_is_a_signed_byte_of_360_over_256(self):
        _, up = self.module.aim_direction(self.identity, 0, 32)
        _, down = self.module.aim_direction(self.identity, 0, 224)
        self.assertAlmostEqual(up, 45.0)
        self.assertAlmostEqual(down, -45.0)

    def test_the_yaw_bone_turns_to_the_actor_yaw(self):
        # FIX(turret-model-aim) guard: the yaw bone follows the replicated actor yaw.
        _, pose = self.pose(90, 0)
        barrel = pose['Barrel'].p
        self.assertAlmostEqual(barrel[1], 0.0, places=4)
        self.assertAlmostEqual(barrel[2], 30.0, places=4)

    def test_the_pitch_bone_stops_at_tas_limit(self):
        # FIX(turret-model-aim) guard: TA's PitchLookAt MaxAngle (40) limits the barrel's elevation.
        _, pose = self.pose(0, 64)  # 90 degrees up
        barrel, pivot = pose['Barrel'].p, pose['Pitch'].p
        rise = math.degrees(math.atan2(barrel[3] - pivot[3], barrel[1] - pivot[1]))
        self.assertAlmostEqual(abs(rise), 40.0, places=3)

    def test_a_fire_cue_kicks_the_barrel_with_tas_recoil(self):
        item = self.lua.globals().item()
        item.kicks[1] = self.lua.table_from({'left': 1.5, 'phase': self.lua.table_from({
            'rotation': self.lua.table_from([0, 0, 0]), 'location': self.lua.table_from([0, 7.3825, 0])})})
        _, still = self.pose(0, 0)
        _, kicked = self.pose(0, 0, item=item, dt=0.5)
        left = 1.0
        shift = -7 * math.sin(7.3825 + left * 10) * (left / 1.5)
        moved = [kicked['Barrel'].p[i] - still['Barrel'].p[i] for i in (1, 2, 3)]
        self.assertAlmostEqual(math.sqrt(sum(v * v for v in moved)), abs(shift), places=4)

    def test_the_kick_ends_after_its_duration(self):
        item = self.lua.globals().item()
        item.kicks[1] = self.lua.table_from({'left': 0.1, 'phase': self.lua.table_from({
            'rotation': self.lua.table_from([0, 0, 0]), 'location': self.lua.table_from([0, 0, 0])})})
        self.pose(0, 0, item=item, dt=0.2)
        self.assertIsNone(item.kicks[1])


class TurretWiringTest(unittest.TestCase):
    def test_client_binds_the_turret_model_and_routes_the_fire_cue(self):
        # FIX(turret-model-aim) guard: client.lua starts the aim on a checked turret and hooks the fire cue.
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn("turret_anim.lua", text)
        self.assertIn('GameplayCue.Shoot.Fire', text)
        self.assertIn('NetMulticast_InvokeGameplayCueExecuted_WithParams', text)


class TurretModelRowTest(unittest.TestCase):
    def document(self, aim=True):
        model = {'mesh': '/Game/Community/AssetPacks/TA/BASE/BaseTurret/SK_DEP_TurretHeavy_3p', 'mesh_kind': 'skeletal'}
        if aim:
            model['aim'] = {'anim_tree': 'a', 'look_at': [{'control': 'YawLookAt', 'bone': 'DEP_gunRotate'}],
                            'recoil': [{'control': 'GunBarrelRecoil', 'bone': 'DEP_recoil'}]}
        return {'roles': {'base_turret': {'model': model}, 'generator': {'model': dict(model)}}}

    def test_a_turret_model_row_carries_tas_aim(self):
        # FIX(turret-model-aim) guard: the Lua model row carries model.aim for the turret.
        import asset_packs
        row = asset_packs._model(self.document(), 'base_turret', '/Game/Community/AssetPacks/TA/BASE')
        self.assertEqual([r['control'] for r in row['aim']['look_at']], ['YawLookAt'])
        self.assertEqual([r['control'] for r in row['aim']['recoil']], ['GunBarrelRecoil'])
        self.assertNotIn('aim', asset_packs._model(self.document(), 'generator', '/Game/Community/AssetPacks/TA/BASE'))
        self.assertNotIn('aim', asset_packs._model(self.document(aim=False), 'base_turret',
                                                   '/Game/Community/AssetPacks/TA/BASE'))

    def test_the_client_builds_base_turrets(self):
        # FIX(asset-pack-turret-collision) guard: base_turret is a client role and client.lua places turrets.
        import asset_packs
        self.assertIn('base_turret', asset_packs.CLIENT_ROLES)
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn("entry_for(row,turret,'turret',turret:GetTeamId())", text)
        self.assertIn("CLIENT_LAYOUT_ROLES={generator=true,turret=true}", text)
        # Every other pack-built layout role (radar and anything new) still stops the client (role_unsupported).
        self.assertIn("assert(CLIENT_LAYOUT_ROLES[entry.role],'role_unsupported='..tostring(entry.role))", text)
        self.assertIn("if type(packRoles)=='table' and packRoles.base_turret then", text)


if __name__ == '__main__':
    unittest.main()
