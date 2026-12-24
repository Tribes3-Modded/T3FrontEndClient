"""Starter guards for a vehicle pad with no station, marked dressing (T3BackEndServer#1125, Tribes3MapTool#592).

The shared contract and runtime are the host's (shared-contracts.json). These tests pin what this Starter does with a
dressing pad: it is accepted only with the exact mark, placed and drawn as it stands, and never handed to the vehicle
scenery or the vehicle pads (lights, debris, shots, spawn).
"""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc
from test_asset_pack_roles import actor, neutral_rows
from test_asset_packs import PLACEMENT, SHAPES

ROOT = Path(__file__).resolve().parent


def dressing(team=255, mark='true', role='vehicle_pad', linked=None):
    extra = ('' if mark is None else ',dressing=' + mark) + ('' if linked is None else ',linked="' + linked + '"')
    return ('{id="T2Object463",role="' + role + '",team=' + str(team) + extra + ',source_transform=' + PLACEMENT
            + '}')


class DressingPadStarterTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self.api = self.lua.execute(SHAPES.read_text(encoding='utf-8'))
        self.rows = self.lua.execute('return ' + apc.lua_value(neutral_rows()))

    def check(self, *actors):
        result = tuple(self.api.pack_actors(self.rows, self.lua.execute('return {' + ','.join(actors) + '}')))
        return (result + (None, None))[:3]

    def test_an_exact_dressing_pad_is_kept_and_is_no_pair(self):
        # FIX(asset-pack-dressing-pad) guard: the Whiteout row is kept as the map's one pack object, never a pair.
        self.assertEqual(self.check(dressing()), (1, None, 0))

    def test_any_other_mark_and_an_unmarked_lone_pad_are_refused(self):
        # FIX(asset-pack-dressing-pad) guard: the same refusals as the host, from the same shared runtime.
        for row in (dressing(mark=None), dressing(team=1), dressing(mark='false'), dressing(mark='"true"'),
                    dressing(linked='s1'), dressing(role='vehicle_station'), dressing(role='sensor'),
                    actor('p1', 'vehicle_pad', 255)):
            with self.subTest(row=row):
                count, problem, _ = self.check(row)
                self.assertIsNone(count)
                self.assertIn(problem, ('actor_1', 'actor_link_1'))

    def test_it_is_drawn_as_it_stands_and_never_joins_the_vehicle_pads(self):
        # FIX(asset-pack-dressing-pad) guard: the vehicle scenery and vehiclePads are only for linked pads, and an
        # engine failure on a dressing pad is a skip, as for a plain actor.
        client = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn("local vehicleScenery=module().ACTOR_ROLES[packActor.role]~=nil and packActor.dressing~=true",
                      client)
        self.assertIn("if not actor and (module().PLAIN_ROLES[packActor.role] or packActor.dressing==true) then", client)
        block = client[client.index('local vehicleScenery='):client.index('::next_actor::')]
        self.assertIn("if row.asset_pack_gameplay.vehicles and vehicleScenery then", block)
        self.assertLess(block.index('vehicleScenery then'), block.index("vehiclePads[packActor.id]=actor"))
        self.assertIn('if not row.asset_pack_gameplay.vehicles or not vehicleScenery then', block)

    def test_the_guard_fails_without_the_rule(self):
        # Proof: with dressing_pad answering no, the Whiteout row refuses the map, as before #1125.
        source = SHAPES.read_text(encoding='utf-8')
        old = (" return actor.dressing==true and actor.role=='vehicle_pad' and actor.team==NEUTRAL_TEAM"
               " and actor.linked==nil\n")
        self.assertEqual(source.count(old), 1)
        self.api = self.lua.execute(source.replace(old, ' return false\n'))
        self.assertEqual(self.check(dressing())[:2], (None, 'actor_1'))


if __name__ == '__main__':
    unittest.main()
