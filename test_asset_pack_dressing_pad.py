"""Starter guards for a vehicle pad with no station, marked dressing (T3BackEndServer#1125, Tribes3MapTool#592).

The shared contract and runtime are the host's (shared-contracts.json). These tests pin what this Starter does with a
dressing pad: it is accepted only with the exact mark, placed and drawn as it stands, and never handed to the vehicle
scenery or the vehicle pads (lights, debris, shots, spawn).
"""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc
import asset_packs
from client_entry import write_map_definitions
from community_maps import MapDefinition
from test_asset_pack_roles import actor, neutral_rows
import test_asset_packs as tap
from test_asset_packs import DATA, PLACEMENT, SHAPES, UNITS, VERSION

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

    run_lua = tap.ClientLuaTest.run_lua

    def test_a_dressing_pad_only_export_loads_through_the_catalog(self):
        mesh = '/Game/Community/AssetPacks/TA/BASE/VehiclePad/SM_Fixture'
        document = json.loads(DATA)
        document['roles']['vehicle_pad'] = {
            **document['roles']['generator'], 'model': {'mesh': mesh, 'mesh_kind': 'static'}}
        pack = json.dumps(document).encode()
        digest = hashlib.sha256(pack).hexdigest()
        announcement = {'style': 'source_game_default', 'packs': [
            {'id': 'TA-BASE', 'version': VERSION, 'sha256': digest, 'bytes': len(pack)}]}

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / 'lua').mkdir()
            shutil.copyfile(ROOT / 'lua/community_maps.lua', root / 'lua/community_maps.lua')
            cached = asset_packs.cache_file(root, digest)
            cached.parent.mkdir(parents=True)
            cached.write_bytes(pack)
            arena = MapDefinition('B', 'Arena', 'B', 'B')
            world = f'{arena.package}.{arena.level}:'
            name = f'lua/{arena.id}/objectives.lua'
            (root / name).parent.mkdir()
            for case, entries in (('omitted', ''), ('empty', 'entries={},')):
                with self.subTest(entries=case):
                    objectives = (f'return {{format=1,map_id={arena.id!r},package={arena.package!r},world={world!r},'
                                  f'\n asset_packs={{"TA-BASE"}},\n source_units_per_metre={UNITS},\n'
                                  f'editor_layout={{format=1,map_id={arena.id!r},package={arena.package!r},world={world!r},'
                                  f'layout={{{entries}pack_actors={{{dressing()}}}}}}}}}').encode()
                    (root / name).write_bytes(objectives)
                    file_row = {'path': name, 'bytes': len(objectives),
                                'sha256': hashlib.sha256(objectives).hexdigest()}
                    run = root / case
                    run.mkdir()
                    catalog = write_map_definitions(root, run, {arena.id: arena}, arena, {'files': [file_row]},
                                                    asset_packs=announcement, workspace=root,
                                                    asset_pack_models={'TA-BASE': VERSION})
                    row = self.lua.execute(catalog.read_text(encoding='utf-8'))[arena.id]
                    pad, = row.asset_pack_actors.values()
                    self.assertEqual((pad.role, pad.team, pad.dressing, pad.linked), ('vehicle_pad', 255, True, None))
                    self.assertEqual(len(row.asset_pack_layout), 0)
                    self.assertIsNone(row.asset_pack_gameplay.vehicles)

                    log, _ = self.run_lua('nil', 'nil', generators='{}', catalog=catalog)
                    lines = list(log.values())
                    self.assertIn('ASSET_PACK_CLIENT_READY|map=B|placements=1', lines)
                    prefix = 'ASSET_PACK_ACTOR|id=T2Object463|role=vehicle_pad|team=255|shapes='
                    self.assertEqual(sum(line.startswith(prefix) for line in lines), 1, lines)
                    self.assertIn(f'ASSET_PACK_MODEL|id=T2Object463|role=vehicle_pad|pack=TA-BASE|version={VERSION}',
                                  lines)
                    self.assertFalse(any(line.startswith(('RUNTIME_ERROR|', 'VEHICLE_', 'ASSET_PACK_SCENERY|'))
                                         for line in lines), lines)
                    platform, = self.lua.globals().spawned.values()
                    parts = list(platform.added.values())
                    self.assertEqual([part.mesh.path for part in parts if part.mesh],
                                     [mesh + '.SM_Fixture'])
                    self.assertTrue(any(part.enabled and part.responses[2] == 2 for part in parts if not part.mesh))
                    point = platform.transform.Translation
                    self.assertEqual((point.X, point.Y, point.Z), (1000, 2000, 300))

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
