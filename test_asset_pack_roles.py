"""Client guards for the repair station, the held repair tool and the neutral team (T3BackEndServer#1112).

The shared contract and runtime are byte for byte the host's (shared-contracts.json); these tests pin what this
Starter does with them: a neutral or station plain actor is placed and drawn as it stands, never handed to the
vehicle scenery, a held tool is never placed, and today's TA-BASE gives the same rows.
"""
import hashlib
import json
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc
import test_asset_packs as tap
from test_asset_packs import DATA, PLACEMENT, SHA, SHAPES, UNITS, VERSION

ROOT = Path(__file__).resolve().parent
# lua_value(runtime_rows) of the fixture with the contract before #1112 (the host's pin, T3BackEndServer b9f26b9).
FIXTURE_ROWS_BEFORE = '7c2370d48b11f4282050db265a5ae9dee6f48726a475c3250e925d99c14ec67f'


def neutral_rows(extra=('inventory_station', 'repair_station', 'base_turret', 'sensor')):
    document = json.loads(DATA)
    generator = document['roles']['generator']
    station = json.loads(json.dumps(generator))
    station['gameplay']['collision'] = station['gameplay']['collision'][:2]
    for role in ('vehicle_station', 'vehicle_pad') + tuple(extra):
        document['roles'][role] = json.loads(json.dumps(station))
    return apc.runtime_rows([('TA-BASE', VERSION, SHA, document)], UNITS)


def actor(ident, role, team):
    return '{id="' + ident + '",role="' + role + '",team=' + str(team) + ',source_transform=' + PLACEMENT + '}'


class SharedRulesTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self.api = self.lua.execute(SHAPES.read_text(encoding='utf-8'))
        self.rows = self.lua.execute('return ' + apc.lua_value(neutral_rows()))

    def check(self, *actors):
        return self.api.pack_actors(self.rows, self.lua.execute('return {' + ','.join(actors) + '}'))

    def test_the_fixture_gives_the_same_rows(self):
        # FIX(asset-pack-neutral-team) guard: today's TA-BASE builds the rows it built before #1112.
        rows = apc.runtime_rows([('TA-BASE', VERSION, SHA, apc.load_pack(DATA))], UNITS)
        self.assertEqual(hashlib.sha256(apc.lua_value(rows).encode()).hexdigest(), FIXTURE_ROWS_BEFORE)

    def test_team_rules_per_role(self):
        # FIX(asset-pack-neutral-team) guard: repair stations take 1, 2 or 255; the inventory station, turret and
        # sensor only 255 (team ones stay retail placements).
        self.assertEqual(self.check(actor('a', 'inventory_station', 255), actor('b', 'repair_station', 1),
                                    actor('c', 'base_turret', 255), actor('d', 'sensor', 255)), (4, None, 0))
        for bad in (actor('a', 'base_turret', 1), actor('a', 'sensor', 2), actor('a', 'inventory_station', 3),
                    actor('a', 'inventory_station', 1), actor('a', 'inventory_station', 2),
                    actor('a', 'generator', 255), actor('a', 'repair_tool', 255)):
            self.assertEqual(self.check(bad), (None, 'actor_1'), bad)

    def test_a_held_tool_is_never_a_row(self):
        # FIX(asset-pack-held-role) guard: the repair tool never becomes runtime collision on this client.
        document = json.loads(DATA)
        document['roles']['repair_tool'] = document['roles']['generator']
        rows = apc.runtime_rows([('TA-BASE', VERSION, SHA, document)], UNITS)
        self.assertNotIn('repair_tool', rows['roles'])
        self.assertEqual(rows['retail']['repair_tool'], 'held item, never placed')


class ClientPlacementTest(unittest.TestCase):
    run_lua = tap.ClientLuaTest.run_lua

    def test_a_neutral_station_is_placed_once_and_stands_there(self):
        # FIX(asset-pack-neutral-team) guard: the client builds its own plain actor for a neutral station.
        actors = '{' + actor('is1', 'inventory_station', 255) + ',' + actor('rs1', 'repair_station', 1) + '}'
        # The layout's radar has no source_transform, so the sensor role stays out of these rows.
        rows = neutral_rows(('inventory_station', 'repair_station'))
        log, _ = self.run_lua(apc.lua_value(rows), tap.ClientLuaTest.LAYOUT, actors=actors)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        self.assertEqual(sum(line.startswith('ASSET_PACK_ACTOR|id=is1|role=inventory_station|team=255|')
                             for line in lines), 1)
        self.assertEqual(sum(line.startswith('ASSET_PACK_ACTOR|id=rs1|role=repair_station|team=1|')
                             for line in lines), 1)
        self.assertFalse([line for line in lines if 'SCENERY' in line and 'is1' in line], lines)

    def test_only_the_station_and_pad_take_vehicle_scenery(self):
        # FIX(asset-pack-neutral-team) guard: with vehicles on, a station or neutral object still draws its own model.
        client = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        block = client[client.index("This client's own plain actors"):client.index("if packActor.role=='vehicle_pad'")]
        self.assertIn('local vehicleScenery=module().ACTOR_ROLES[packActor.role]~=nil', block)
        self.assertIn('if row.asset_pack_gameplay.vehicles and vehicleScenery then', block)
        self.assertIn('if not row.asset_pack_gameplay.vehicles or not vehicleScenery then',
                      client[client.index("This client's own plain actors"):])


if __name__ == '__main__':
    unittest.main()
