"""The Starter's copies of the shared starting-parts code (T3BackEndServer#1189).

asset_pack_contract.py and both copies of asset_pack_shapes.lua are the host's bytes (shared-contracts.json). These
guards run the Starter's copies: a base turret's turns and mounted parts reach the runtime rows as gameplay only, a
pack without them gives exactly the rows it gave before, and a placement's starting parts are checked the host's way.
"""
import copy
import hashlib
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc

ROOT = Path(__file__).resolve().parent
SHAPES = (ROOT / 'lua/asset_pack_shapes.lua', ROOT / 'runtime-fixes/asset_pack_shapes.lua')
TA_BASE = ROOT / 'testdata/asset_packs/TA-BASE.fixture.json'

SPEED = {'kind': 'constant', 'value': 90.0, 'source': 'fixture'}
GAMEPLAY = {
    'turns': [
        {'id': 'aim_yaw', 'part': 'role', 'bone': 'Yaw', 'axis': 'yaw', 'axis_vector': [0, 0, 1],
         'min': None, 'max': None, 'rest': 0, 'speed': SPEED, 'source': 'fixture'},
        {'id': 'aim_pitch', 'part': 'role', 'bone': 'Pitch', 'axis': 'pitch', 'axis_vector': [0, 1, 0],
         'min': -40, 'max': 80, 'rest': 0, 'speed': None, 'speed_source': 'not read: fixture', 'source': 'fixture'},
    ],
    'parts': [
        {'id': barrel, 'parent': 'role', 'parent_socket': 'Mount', 'child_socket': None, 'swap_group': 'barrel',
         'offset': {'location': [0, 0, 0], 'rotation': [0, 0, 0]}, 'skeleton': [], 'fires': None,
         'turn_speed': {'aim_yaw': {'kind': 'approach', 'value': 4.0, 'source': 'fixture'}},
         'source': 'fixture', 'mesh': 'never in the rows'}
        for barrel in ('barrel_aa', 'barrel_elf')
    ],
}


def rows_for(path):
    data = Path(path).read_bytes()
    document = apc.load_pack(data)
    ident, version = apc.identity(document)
    return apc.runtime_rows([(ident, version, hashlib.sha256(data).hexdigest(), document)], 52.5)


class StarterRowsTest(unittest.TestCase):
    def test_guard_the_rows_carry_turns_and_parts_as_gameplay_only(self):
        # FIX(asset-pack-starting-parts) guard: the Starter's contract copy writes the host's rows.
        turns = apc.role_turns(GAMEPLAY)
        self.assertEqual([turn['id'] for turn in turns], ['aim_yaw', 'aim_pitch'])
        self.assertEqual(turns[0]['speed'], {'kind': 'constant', 'value': 90.0})
        self.assertIsNone(turns[1]['speed'])
        parts = apc.role_parts(GAMEPLAY)
        self.assertEqual(set(parts), {'barrel_aa', 'barrel_elf'})
        self.assertEqual(set(parts['barrel_aa']),
                         {'swap_group', 'parent', 'parent_socket', 'child_socket', 'offset', 'turn_speed'})
        self.assertEqual(parts['barrel_aa']['turn_speed'], {'aim_yaw': {'kind': 'approach', 'value': 4.0}})
        broken = copy.deepcopy(GAMEPLAY)
        broken['parts'][0]['offset'] = {'location': [0, 0]}
        self.assertEqual(set(apc.role_parts(broken)), {'barrel_elf'})

    def test_guard_a_pack_without_parts_gives_exactly_todays_rows(self):
        # lua_value(runtime_rows) of the TA-BASE fixture from the contract before #1189 (the host pins the same).
        rows = rows_for(TA_BASE)
        # #641 preserves the named panel boxes. Verify them separately and keep the pre-change digest.
        self.assertEqual([box.pop('bone', None) for box in rows['roles']['generator']['shapes']],
                         [None, 'Top', 'back', 'Front', 'Left', 'Left', 'Right', 'Right'])
        self.assertEqual(hashlib.sha256(apc.lua_value(rows).encode('utf-8')).hexdigest()[:12], '32b784c70044')
        self.assertFalse(any('parts' in row for row in rows['roles'].values()))


class StarterChoiceTest(unittest.TestCase):
    ROWS = ('return {roles={base_turret={parts={'
            'barrel_aa={swap_group="barrel"},barrel_elf={swap_group="barrel"},sight={}}},generator={}}}')

    def check(self, path, parts):
        lua = LuaRuntime(unpack_returned_tuples=True)
        api = lua.execute(path.read_text(encoding='utf-8'))
        placement = lua.execute('return function(p) return {id="turret_1",parts=p} end')(
            lua.table_from(parts) if isinstance(parts, dict) else parts)
        chosen, skipped = api.starting_parts(lua.execute(self.ROWS), 'base_turret', placement)
        kept = None if chosen is None else dict(chosen.items())
        return kept, [(skipped[i].group, skipped[i].reason) for i in range(1, len(skipped) + 1)]

    def test_guard_both_lua_copies_check_the_choice_the_hosts_way(self):
        # FIX(asset-pack-starting-parts) guard: a good choice is kept; a bad or missing one skips only that part.
        for path in SHAPES:
            with self.subTest(path.parent.name):
                self.assertEqual(self.check(path, {'barrel': 'barrel_elf'}), ({'barrel': 'barrel_elf'}, []))
                self.assertEqual(self.check(path, None), (None, [('barrel', 'missing')]))
                self.assertEqual(self.check(path, {'barrel': 'sight'}), (None, [('barrel', 'not_in_group')]))
                self.assertEqual(self.check(path, {'barrel': 'barrel_aa', 'mount': 'x'}),
                                 ({'barrel': 'barrel_aa'}, [('mount', 'unknown_group')]))
                self.assertEqual(self.check(path, 'barrel_aa'), (None, [('barrel', 'bad_parts')]))


if __name__ == '__main__':
    unittest.main()
