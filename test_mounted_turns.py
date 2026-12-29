"""Shared vehicle seat checks for Starter #785 and T3BackEndServer#1070.

Only synthetic gameplay rows. See Tribes3MapTool 8d43e9e2 test_asset_pack_t2.py
lines 2485-2500 for the three bone targets. No pack installation or game calls.
"""
import copy
import itertools
import unittest

import asset_pack_contract as apc


def bone(name, parent=None):
    return dict(name=name, parent=parent, location=[0, 0, 0], rotation=[0, 0, 0], source='fixture')


def part(name, parent, socket, bones):
    return dict(id=name, parent=parent, parent_socket=socket, skeleton=bones, source='fixture',
                child_socket=None if parent == 'role' else 'mountPoint',
                offset=dict(location=[0, 0, 0], rotation=[0, 0, 0]))


def entry():
    box = dict(kind='box', centre=[0, 0, 0], rotation=[0, 0, 0], half_extent=[1, 1, 1], source='fixture')
    parts = [part('turret', 'role', 'Mount10', [bone('dumTurn'), bone('dumActivate', 'dumTurn'),
                                               bone('mount0', 'dumActivate'), bone('mount1', 'dumActivate')]),
             part('barrel_mortar', 'turret', 'mount0', [bone('mountPoint')]),
             part('barrel_chaingun', 'turret', 'mount1', [bone('mountPoint')])]
    turns = []
    for name in ('dumTurn', 'mount0', 'mount1'):
        yaw = name == 'dumTurn'
        turns.append(dict(id='turret_yaw' if yaw else 'turret_pitch_' + name, part='turret',
                          seat='gunner:1', bone=name, axis='yaw' if yaw else 'pitch',
                          axis_vector=[0, 0, 1] if yaw else [0, 1, 0], rest=0,
                          min=None if yaw else -10, max=None if yaw else 90, source='fixture',
                          speed=dict(kind='constant', value=500, source='fixture')))
    return dict(source_scale=1, pivot=dict(translation=[0, 0, 0]),
                gameplay=dict(collision=[box], skeleton=[bone('Mount10')], parts=parts, turns=turns))


def project(tank):
    doc = dict(format=1, kind='asset-pack', set='T2', pack_type='VEH', source_game='tribes2',
               pack='T2-VEH', version='2026.12.26.001', roles={'assault_tank': tank})
    return apc.runtime_rows([('T2-VEH', doc['version'], 'a' * 64, doc)], 1)


EXPECTED = [dict(seat='gunner:1', low=-10, high=90, yaw_rate=500, pitch_rate=500)]


class MountedTurns(unittest.TestCase):
    def setUp(self):
        self.tank = entry()
        self.g = self.tank['gameplay']

    def row(self):
        rows = project(self.tank)
        self.assertNotIn('vehicles', rows)
        row = rows['roles']['assault_tank']
        self.assertEqual(len(row['shapes']), 1)
        return row

    def test_no_fleet_and_all_source_targets(self):
        self.row()
        raw = apc.role_turns(self.g)
        self.assertEqual([(r['part'], r['bone'], r['axis']) for r in raw],
                         [('turret', 'dumTurn', 'yaw'), ('turret', 'mount0', 'pitch'),
                          ('turret', 'mount1', 'pitch')])
        self.assertEqual(set(apc.role_parts(self.g)), {'turret', 'barrel_mortar', 'barrel_chaingun'})

    def test_role_control(self):
        self.g['turns'].pop()
        self.g['skeleton'] = self.g.pop('parts')[0]['skeleton']
        for turn in self.g['turns']:
            turn['part'] = 'role'
        self.assertEqual(self.row().get('turns'), EXPECTED)

    def test_one_mounted_pitch(self):
        self.g['turns'].pop()
        self.assertEqual(self.row().get('turns'), EXPECTED)

    def test_parallel_pitch_bones_describe_one_seat(self):
        self.assertEqual(self.row().get('turns'), EXPECTED)

    def test_mount_chain_survives(self):
        mounts = self.row().get('parts', {})
        self.assertEqual({k: (v['parent'], v['parent_socket']) for k, v in mounts.items()},
                         {'turret': ('role', 'Mount10'), 'barrel_mortar': ('turret', 'mount0'),
                          'barrel_chaingun': ('turret', 'mount1')})

    def test_undeclared_mount_is_not_a_seat(self):
        self.g['turns'].pop()
        self.g.pop('parts')
        self.assertFalse(self.row().get('turns'))

    def test_disagreeing_pitch_rates_are_ambiguous(self):
        self.g['turns'][2]['speed']['value'] = 300
        self.assertFalse(self.row().get('turns'))


class MountGuards(unittest.TestCase):
    def setUp(self):
        self.tank = entry()
        self.g = self.tank['gameplay']
        self.g['collision'][0]['bone'] = 'Seat_Driver'
        self.parts = self.g['parts']
        self.turns = self.g['turns']
        self.bones = self.parts[0]['skeleton']

    def row(self):
        original = copy.deepcopy(self.tank)
        rows = project(self.tank)
        self.assertNotIn('vehicles', rows)
        row = rows['roles']['assault_tank']
        self.assertEqual(row['shapes'][0]['bone'], 'Seat_Driver')
        self.assertEqual(row.get('turns', []), apc.seat_turns(self.g))
        apc.lua_value(rows)
        self.assertEqual(self.tank, original)
        return row

    def absent(self):
        row = self.row()
        for key in ('turns', 'mounted_turns', 'parts'):
            self.assertNotIn(key, row)

    def test_all_orders_keep_both_original_drives(self):
        expected = apc.role_turns(self.g)
        for rows in itertools.permutations(self.turns):
            self.g['turns'] = list(rows)
            row = self.row()
            self.assertEqual(row['turns'], EXPECTED)
            self.assertEqual(row['mounted_turns'], expected)
            self.assertEqual(row['parts'], apc.role_parts(self.g))
            self.assertNotIn('source', str(row['mounted_turns']))

    def test_generic_names_and_seat(self):
        self.parts[0]['id'] = 'swivel'
        for p in self.parts[1:]:
            p['parent'] = 'swivel'
        for t in self.turns:
            t.update(part='swivel', seat='gunner:8')
        self.assertEqual(self.row()['turns'], [dict(EXPECTED[0], seat='gunner:8')])

    def test_separate_constant_axis_rates(self):
        self.turns[0]['speed']['value'] = 100
        self.assertEqual(self.row()['turns'], [dict(EXPECTED[0], yaw_rate=100)])

    def test_pitch_disagreement_and_invalid_speeds(self):
        for field, value in [('min', -11), ('max', 89), ('rest', 1), ('axis_vector', [0, -1, 0]),
                             ('id', self.turns[1]['id']), ('bone', 'mount0'), ('bone', 'missing'),
                             ('seat', 'gunner:2'), ('part', 'barrel_mortar'), ('speed', None),
                             ('speed', dict(kind='constant', value=0)), ('speed', dict(kind=[], value=1)),
                             ('speed', dict(kind='constant', value=10**500)),
                             ('speed', dict(kind='constant', value=float('inf'))),
                             ('speed', dict(kind='constant', value=3601))]:
            with self.subTest(field=field, value=value):
                self.g['turns'] = self.turns[:2] + [{**self.turns[2], field: value}]
                self.absent()

    def test_approach_or_nonzero_rest_even_if_both_agree(self):
        for patch in [dict(speed=dict(kind='approach', value=1)), dict(rest=3), dict(min=1, rest=1)]:
            self.g['turns'] = [self.turns[0]] + [dict(t, **patch) for t in self.turns[1:]]
            self.absent()

    def test_seat_outside_validator(self):
        for seat in (None, 'gunner:0', 'gunner:9', 'gunner:10'):
            self.g['turns'] = [dict(t, seat=seat) for t in self.turns]
            self.absent()

    def test_multiple_or_limited_yaw(self):
        self.g['turns'] = [dict(self.turns[0], min=-90, max=90)] + self.turns[1:]
        self.absent()
        self.g['turns'] = self.turns + [dict(self.turns[0], id='second_yaw', bone='dumActivate')]
        self.absent()
        self.g['turns'] = self.turns[1:]
        self.absent()

    def test_mixed_parts_even_with_same_bone(self):
        self.parts[1]['skeleton'].append(bone('mount1', 'mountPoint'))
        self.turns[2]['part'] = self.parts[1]['id']
        self.absent()

    def test_role_conflict_and_unrelated_role_seat(self):
        pair = [dict(t, part='role') for t in self.turns[:2]]
        self.g['turns'] = self.turns + pair
        self.absent()
        self.g['turns'] = self.turns + [dict(t, seat='driver') for t in pair]
        self.assertEqual(self.row()['turns'], [dict(EXPECTED[0], seat='driver')])

    def test_broken_chain_and_unsupported_choice(self):
        for patch in [dict(parent='missing'), dict(parent='barrel_mortar'), dict(parent_socket='missing'),
                      dict(child_socket='missing'), dict(id='turret'), dict(id='end'), dict(id='a.b'),
                      dict(swap_group='select'), dict(turn_speed={'turret_yaw': dict(kind='constant', value=20)})]:
            self.g['parts'] = self.parts[:1] + [dict(self.parts[1], **patch), self.parts[2]]
            self.absent()

    def test_duplicate_bone_cycle_or_wrong_ancestry(self):
        for parent in ['mount0', 'mount1', 'dumTurn', None, 'missing']:
            self.parts[0]['skeleton'] = self.bones[:3] + [bone('mount1', parent)]
            self.absent()
        self.parts[0]['skeleton'] = self.bones + [bone('mount1', 'dumActivate')]
        self.absent()
        self.parts[0]['skeleton'] = [bone('root'), bone('dumTurn', 'root'), bone('dumActivate', 'root')] + self.bones[2:]
        self.absent()

    def test_no_guessed_rest_or_extra_pitch(self):
        self.bones.append(bone('mount2', 'dumActivate'))
        self.g['turns'] = self.turns + [dict(self.turns[2], id='third_pitch', bone='mount2')]
        self.absent()
        self.g['turns'] = self.turns
        self.turns[2].pop('rest')
        self.absent()

    def test_bound_part_count_skeleton_and_mount_socket(self):
        self.g['parts'] = self.parts + [dict(self.parts[1], id='p' + str(i)) for i in range(14)]
        self.absent()
        self.g['parts'] = self.parts
        self.g['skeleton'] = [bone('other')]
        self.absent()
        self.g['skeleton'] = [bone('Mount10')] + [bone('p' + str(i), 'Mount10') for i in range(128)]
        self.absent()

    def test_legacy_minimal_role_turns(self):
        self.g['turns'] = [{k: t[k] for k in ('seat', 'axis', 'min', 'max', 'speed')} for t in self.turns[:2]]
        self.g.pop('parts')
        row = self.row()
        self.assertEqual(row['turns'], EXPECTED)
        self.assertNotIn('mounted_turns', row)
        self.assertNotIn('parts', row)


if __name__ == '__main__':
    unittest.main()
