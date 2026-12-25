"""T2 turret aim from the pack's own gameplay.turns (#661, Tribes3MapTool#430 Option A): asset_packs.turret_turns
and the real turret_anim.lua turns path. TA turrets keep model.aim (test_turret_anim.py)."""
import copy
import math
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import asset_packs

ROOT = Path(__file__).resolve().parent
MODULE = ROOT / 'runtime-fixes/turret_anim.lua'
SHAPES = ROOT / 'runtime-fixes/asset_pack_shapes.lua'
PACK_ROOT = '/Game/Community/AssetPacks/T2/BASE'


def speed(value):
    return {'kind': 'constant', 'value': value, 'source': 'test'}


# A base turret as T2-BASE writes it (Map Tool asset_pack_t2.py): two turns on the role, two swappable barrels.
T2_TURRET = {
    'model': {
        'mesh': PACK_ROOT + '/Turret/SK_T2_BaseTurret', 'mesh_kind': 'skeletal',
        'parts': {
            'barrel_plasma': {
                'mesh': PACK_ROOT + '/Turret/SK_T2_BaseTurret_Plasma', 'mesh_kind': 'skeletal',
                'animation': {'sequences': [{'name': 'Fire', 'asset': PACK_ROOT + '/Turret/A_Plasma_Fire',
                                             'length': 0.7667}],
                              'triggers': [{'event': 'fire', 'play': 'Fire', 'source': 'test'}]}},
            'barrel_aa': {
                'mesh': PACK_ROOT + '/Turret/SK_T2_BaseTurret_AA', 'mesh_kind': 'skeletal',
                'animation': {'sequences': [{'name': 'Fire1', 'asset': PACK_ROOT + '/Turret/A_AA_Fire1', 'length': 0.2},
                                            {'name': 'Fire2', 'asset': PACK_ROOT + '/Turret/A_AA_Fire2', 'length': 0.2}],
                              'triggers': [{'event': 'fire', 'play': 'Fire2', 'order': 2,
                                            'restart_after': {'seconds': 0.7, 'source': 'test'}},
                                           {'event': 'fire', 'play': 'Fire1', 'order': 1,
                                            'restart_after': {'seconds': 0.7, 'source': 'test'}}]}},
        },
    },
    'gameplay': {
        'turns': [
            {'id': 'yaw', 'part': 'role', 'bone': 'DumTurn', 'axis': 'yaw', 'axis_vector': [0, 0, 1],
             'seat': None, 'min': None, 'max': None, 'rest': 0, 'speed': speed(180), 'source': 'test'},
            {'id': 'pitch', 'part': 'role', 'bone': 'DumElevate', 'axis': 'pitch', 'axis_vector': [0, 1, 0],
             'seat': None, 'min': -50, 'max': 75, 'rest': 0, 'speed': speed(45), 'source': 'test'},
        ],
        'parts': [
            {'id': 'barrel_plasma', 'parent': 'role', 'parent_socket': 'Mount0', 'child_socket': 'mountPoint',
             'offset': {'location': [0, 0, 0], 'rotation': [0, 0, 0]}, 'skeleton': None, 'swap_group': 'barrel',
             'fires': 'PlasmaBarrelBolt', 'turn_speed': {'yaw': speed(500), 'pitch': speed(300)}, 'source': 'test'},
            {'id': 'barrel_aa', 'parent': 'role', 'parent_socket': 'Mount0', 'child_socket': 'mountPoint',
             'offset': {'location': [0, 0, 0], 'rotation': [0, 0, 0]}, 'skeleton': None, 'swap_group': 'barrel',
             'fires': 'AABullet', 'turn_speed': {'yaw': speed(1080), 'pitch': speed(600)}, 'source': 'test'},
        ],
    },
}


class TurretTurnsReadTest(unittest.TestCase):
    def turns(self, entry=None):
        return asset_packs.turret_turns(entry or copy.deepcopy(T2_TURRET), PACK_ROOT)

    def test_uneven_pitch_limits_and_constant_speeds_reach_the_client(self):
        # FIX(turret-pack-turns) guard: T2's own limits and degrees per second, not TA's symmetric look-at.
        out = self.turns()
        yaw, pitch = out['turns']
        self.assertNotIn('min', yaw)
        self.assertEqual((pitch['min'], pitch['max']), (-50.0, 75.0))
        self.assertEqual(pitch['speed'], {'kind': 'constant', 'value': 45.0})
        plasma = out['parts'][0]
        self.assertEqual(plasma['turn_speed']['yaw'], {'kind': 'constant', 'value': 500.0})
        self.assertEqual(plasma['fire'], [{'asset': PACK_ROOT + '/Turret/A_Plasma_Fire', 'length': 0.7667}])

    def test_ordered_fire_rows_are_sorted(self):
        aa = self.turns()['parts'][1]
        self.assertEqual([row['asset'].rsplit('_', 1)[1] for row in aa['fire']], ['Fire1', 'Fire2'])
        self.assertEqual([row['order'] for row in aa['fire']], [1, 2])

    def test_a_turn_without_a_read_speed_keeps_the_model_still(self):
        entry = copy.deepcopy(T2_TURRET)
        entry['gameplay']['turns'][1]['speed'] = None
        self.assertIsNone(self.turns(entry))

    def test_a_pitch_limit_past_90_or_reversed_keeps_the_model_still(self):
        for low, high in ((-95, 10), (20, 10)):
            entry = copy.deepcopy(T2_TURRET)
            entry['gameplay']['turns'][1].update(min=low, max=high)
            self.assertIsNone(self.turns(entry), (low, high))

    def test_an_order_gap_or_a_lone_ordered_row_plays_nothing(self):
        for change in ({'order': 3}, {'order': 1}):
            entry = copy.deepcopy(T2_TURRET)
            entry['model']['parts']['barrel_aa']['animation']['triggers'][0].update(change)
            self.assertNotIn('fire', self.turns(entry)['parts'][1], change)

    def test_restart_after_only_on_ordered_rows_as_seconds_and_source(self):
        entry = copy.deepcopy(T2_TURRET)
        entry['model']['parts']['barrel_aa']['animation']['triggers'][0]['restart_after'] = 0.7
        self.assertNotIn('fire', self.turns(entry)['parts'][1])
        entry = copy.deepcopy(T2_TURRET)
        entry['model']['parts']['barrel_plasma']['animation']['triggers'][0]['restart_after'] = {'seconds': 1}
        self.assertNotIn('fire', self.turns(entry)['parts'][0])

    def test_a_plain_row_beside_ordered_rows_leaves_the_ordered_turns(self):
        entry = copy.deepcopy(T2_TURRET)
        animation = entry['model']['parts']['barrel_aa']['animation']
        animation['triggers'].append({'event': 'fire', 'play': 'Fire1'})
        self.assertEqual([row['order'] for row in self.turns(entry)['parts'][1]['fire']], [1, 2])

    def test_a_part_speed_for_an_unknown_turn_drops_that_part(self):
        entry = copy.deepcopy(T2_TURRET)
        entry['gameplay']['parts'][0]['turn_speed']['roll'] = speed(10)
        self.assertEqual([part['id'] for part in self.turns(entry)['parts']], ['barrel_aa'])

    def test_a_part_mesh_outside_the_pack_is_dropped(self):
        entry = copy.deepcopy(T2_TURRET)
        entry['model']['parts']['barrel_plasma']['mesh'] = '/Game/Elsewhere/SK_Barrel'
        self.assertEqual([part['id'] for part in self.turns(entry)['parts']], ['barrel_aa'])

    def test_model_gives_turns_only_without_aim(self):
        document = {'roles': {'base_turret': copy.deepcopy(T2_TURRET)}}
        drawn = asset_packs._model(document, 'base_turret', PACK_ROOT)
        self.assertIn('turns', drawn)
        self.assertNotIn('aim', drawn)

    def test_a_ta_turret_with_aim_draws_exactly_as_before(self):
        # FIX(turret-pack-turns) guard: TA's turret keeps model.aim; its drawn row has no turns.
        root = '/Game/Community/AssetPacks/TA/BASE'
        entry = copy.deepcopy(T2_TURRET)
        entry['model'].update(mesh=root + '/Turret/SK_Turret', aim={'look_at': [{'bone': 'Yaw'}], 'recoil': []})
        drawn = asset_packs._model({'roles': {'base_turret': entry}}, 'base_turret', root)
        self.assertEqual(drawn, {'mesh': root + '/Turret/SK_Turret.SK_Turret', 'kind': 'skeletal', 'turret': True,
                                 'aim': {'look_at': [{'bone': 'Yaw'}], 'recoil': []}})


# A two-bone stand-in: the yaw bone at the origin, the pitch bone above it, a barrel tip 30 forward of it.
FIXTURE = r"""
function item(spec,part)
 return {spec=spec,turns=true,part=part,look={{angle=0},{angle=0}},
  ref={DumTurn={q={X=0,Y=0,Z=0,W=1},p={0,0,0}},DumElevate={q={X=0,Y=0,Z=0,W=1},p={0,0,18}},
       Tip={q={X=0,Y=0,Z=0,W=1},p={30,0,18}}},
  below={DumTurn={'DumTurn','DumElevate','Tip'},DumElevate={'DumElevate','Tip'}}}
end
"""


class TurretTurnsSolveTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        shapes = self.lua.execute(SHAPES.read_text(encoding='utf-8'))
        self.lua.execute(FIXTURE + '\nevents={}\nnow=0')
        env = self.lua.table_from({'valid': self.lua.eval('function(x) return x~=nil end'),
                                   'report': self.lua.eval('function(line) events[#events+1]=line end'),
                                   'clock': self.lua.eval('function() return now end'),
                                   'rotator_quat': shapes.rotator_quat, 'quat_mul': shapes.quat_mul,
                                   'rotate': shapes.rotate})
        self.module = self.lua.execute(MODULE.read_text(encoding='utf-8'))(env)
        self.identity = self.lua.table_from({'X': 0, 'Y': 0, 'Z': 0, 'W': 1})
        out = asset_packs.turret_turns(copy.deepcopy(T2_TURRET), PACK_ROOT)
        self.spec = self.lua.execute('return ' + asset_packs.apc.lua_value(out))

    def tip(self, yaw, pitch_byte, seconds, part=None, dt=0.05):
        item = self.lua.globals().item(self.spec, part)
        d, _ = self.module.aim_direction(self.identity, yaw, pitch_byte)
        pose = None
        for _ in range(int(round(seconds / dt))):
            pose = self.module.solve_turns(item, d, dt)
        tip = pose['Tip'].p
        return item, [tip[1], tip[2], tip[3] - 18]

    def test_yaw_turns_right_at_its_constant_speed(self):
        # 180 deg/s for 0.25 s toward 90 right: 45 degrees, not an approach curve.
        item, tip = self.tip(90, 0, 0.25)
        self.assertAlmostEqual(item.look[1].angle, 45.0, places=6)
        self.assertAlmostEqual(math.degrees(math.atan2(tip[1], tip[0])), 45.0, places=4)

    def test_the_mounted_barrels_turn_speed_replaces_the_role_speed(self):
        plasma = self.spec.parts[1]
        item, _ = self.tip(90, 0, 0.1, part=plasma)
        self.assertAlmostEqual(item.look[1].angle, 50.0, places=6)  # 500 deg/s

    def test_pitch_stops_at_t2s_upper_limit(self):
        # FIX(turret-pack-turns) guard: aim straight up stops at +75, not TA's symmetric 40 or 90.
        item, tip = self.tip(0, 64, 3)
        self.assertAlmostEqual(item.look[2].angle, 75.0, places=6)
        self.assertAlmostEqual(math.degrees(math.atan2(tip[2], tip[0])), 75.0, places=4)

    def test_pitch_stops_at_t2s_lower_limit(self):
        item, tip = self.tip(0, 192, 3)  # straight down
        self.assertAlmostEqual(item.look[2].angle, -50.0, places=6)
        self.assertAlmostEqual(math.degrees(math.atan2(tip[2], tip[0])), -50.0, places=4)

    def test_a_ceiling_sentrys_limits_hold(self):
        step = self.module.step_turn
        turn = self.lua.table_from({'min': -85, 'max': 1})
        fast = self.lua.table_from({'kind': 'constant', 'value': 960})
        self.assertEqual(step(turn, fast, 0, 45, 1), 1)
        self.assertEqual(step(turn, fast, 0, -89, 1), -85)

    def test_unlimited_yaw_takes_the_short_way_round(self):
        step = self.module.step_turn
        turn = self.lua.table_from({})
        slow = self.lua.table_from({'kind': 'constant', 'value': 10})
        self.assertAlmostEqual(step(turn, slow, 170, -170, 1), 180.0)

    def test_the_placements_choice_mounts_one_barrel(self):
        chosen = self.module.chosen_parts(self.spec, self.lua.table_from({'barrel': 'barrel_aa'}))
        self.assertEqual([chosen[i].id for i in range(1, len(chosen) + 1)], ['barrel_aa'])
        self.assertEqual(len(self.module.chosen_parts(self.spec, None)), 0)

    def test_the_aa_barrel_alternates_fire1_and_fire2(self):
        # FIX(turret-pack-turns) guard: one clip per shot, in order, back to Fire1 after the last.
        self.lua.execute(r"""
         played={}
         function StaticFindObject(path) return {path=path} end
         component={SetAnimationMode=function()end,SetAnimation=function(_,a) played[#played+1]=a.path end,
                    SetPlayRate=function()end,SetPosition=function()end,Play=function()end}
        """)
        aa = self.spec.parts[2]
        item = self.lua.table_from({'part': aa, 'partComponent': self.lua.globals().component})
        fire = self.module.fire_part
        for now in (0, 0.35, 0.7, 1.05):
            fire(item, now)
        fire(item, 2.5)  # after restart_after (0.7 s) without a shot: Fire1 again
        played = self.lua.globals().played
        names = [played[i].rsplit('.', 1)[1] for i in range(1, len(played) + 1)]
        self.assertEqual(names, ['A_AA_Fire1', 'A_AA_Fire2', 'A_AA_Fire1', 'A_AA_Fire2', 'A_AA_Fire1'])


if __name__ == '__main__':
    unittest.main()
