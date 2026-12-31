"""Client guards for the repair station, the held repair tool and the neutral team (T3BackEndServer#1112).

The shared contract and runtime are byte for byte the host's (shared-contracts.json); these tests pin what this
Starter does with them: a neutral or station plain actor is placed and drawn as it stands, never handed to the
vehicle scenery, a held tool is never placed, and today's TA-BASE gives the same rows.
"""
import hashlib
import json
import shutil
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc
import asset_packs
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
        # #641 preserves the named panel boxes. Verify them separately and keep the pre-change digest.
        self.assertEqual([box.pop('bone', None) for box in rows['roles']['generator']['shapes']],
                         [None, 'Top', 'back', 'Front', 'Left', 'Left', 'Right', 'Right'])
        self.assertEqual(hashlib.sha256(apc.lua_value(rows).encode()).hexdigest(), FIXTURE_ROWS_BEFORE)

    def test_team_rules_per_role(self):
        # FIX(asset-pack-neutral-team) guard: repair stations take 1, 2 or 255; the inventory station, turret and
        # sensor only 255 (team ones stay retail placements).
        self.assertEqual(self.check(actor('a', 'inventory_station', 255), actor('b', 'repair_station', 1),
                                    actor('c', 'base_turret', 255), actor('d', 'sensor', 255))[:3], (4, None, 0))
        for bad in (actor('a', 'generator', 255), actor('a', 'repair_tool', 255)):
            self.assertEqual(self.check(bad), (None, 'actor_1'), bad)
        # FIX(asset-pack-plain-actor-skip) guard: a plain actor with the wrong team is skipped by name, as on the host.
        for bad in (actor('a', 'base_turret', 1), actor('a', 'sensor', 2), actor('a', 'inventory_station', 3)):
            count, problem, _, skipped = self.check(bad)
            self.assertEqual((count, problem, dict(skipped)), (0, None, {'a': 'team'}), bad)

    def test_team_stations_are_placed_as_on_the_host(self):
        # FIX(team-station-gate) guard (T3BackEndServer#1320): TA's team inventory stations are kept with their team,
        # in both Lua copies and the contract, so this Starter places the same collision as the host.
        for team in (1, 2):
            self.assertEqual(self.check(actor('a', 'inventory_station', team))[:3], (1, None, 0), team)
            self.assertTrue(apc.actor_team_allowed('inventory_station', team))
        self.assertEqual((ROOT / 'lua/asset_pack_shapes.lua').read_bytes(),
                         (ROOT / 'runtime-fixes/asset_pack_shapes.lua').read_bytes())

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

    def test_a_station_only_map_starts_and_places_the_neutral_station(self):
        rows = apc.lua_value(neutral_rows(('inventory_station',)))
        actors = '{' + actor('is1', 'inventory_station', 255) + '}'
        for layout in ('nil', '{}'):
            with self.subTest(layout=layout):
                log, _ = self.run_lua(rows, layout, generators='{}', actors=actors)
                lines = list(log.values())
                self.assertIn('ASSET_PACK_CLIENT_READY|map=B|placements=1', lines)
                self.assertEqual(sum(line.startswith('ASSET_PACK_ACTOR|id=is1|role=inventory_station|team=255|')
                                     for line in lines), 1, lines)
                self.assertFalse(any(line.startswith('RUNTIME_ERROR|') for line in lines), lines)

    def test_no_placements_and_unrecognized_roles_still_stop_startup(self):
        rows = apc.lua_value(neutral_rows(('inventory_station',)))
        station = actor('is1', 'inventory_station', 255)
        for layout, actors, reason in (
            ('nil', 'nil', 'no_pack_placements=B'),
            ('{}', '{}', 'actors_invalid=actors B'),
            ('{}', '{' + actor('x1', 'repair_tool', 255) + '}', 'actors_invalid=actor_1 B'),
            ('{}', '{' + ','.join((station, station)) + '}', 'actors_invalid=actor_2 B'),
            ('false', '{' + station + '}', 'layout_invalid=B'),
            ('{unexpected=true}', '{' + station + '}', 'layout_invalid=B'),
            ('{{id="x1",role="generator"}}', '{' + station + '}', 'placement_invalid=x1'),
        ):
            with self.subTest(layout=layout, actors=actors):
                log, _ = self.run_lua(rows, layout, generators='{}', actors=actors)
                lines = list(log.values())
                self.assertTrue(any(line.startswith('RUNTIME_ERROR|asset_pack_') and reason in line
                                    for line in lines), lines)
                self.assertFalse(any(line.startswith('ASSET_PACK_CLIENT_READY|') for line in lines), lines)

    def test_the_catalog_keeps_plain_pack_actors_without_legacy_entries(self):
        from client_entry import write_map_definitions
        from community_maps import MapDefinition

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / 'lua').mkdir()
            shutil.copyfile(ROOT / 'lua/community_maps.lua', root / 'lua/community_maps.lua')
            run = root / 'run'
            run.mkdir()
            arena = MapDefinition('B', 'Arena', 'B', 'B')
            world = f'{arena.package}.{arena.level}:'
            station = actor('is1', 'inventory_station', 255)
            source = (f'return {{format=1,map_id={arena.id!r},package={arena.package!r},world={world!r},'
                      f'\n asset_packs={{"TA-BASE"}},\n source_units_per_metre={UNITS},\n'
                      f'editor_layout={{format=1,map_id={arena.id!r},package={arena.package!r},world={world!r},'
                      f'layout={{pack_actors={{{station}}}}}}}}}').encode()
            name = f'lua/{arena.id}/objectives.lua'
            (root / name).parent.mkdir()
            (root / name).write_bytes(source)
            file_row = {'path': name, 'bytes': len(source), 'sha256': hashlib.sha256(source).hexdigest()}
            document = json.loads(DATA)
            document['roles']['inventory_station'] = document['roles']['generator']
            pack = json.dumps(document).encode()
            digest = hashlib.sha256(pack).hexdigest()
            cached = asset_packs.cache_file(root, digest)
            cached.parent.mkdir(parents=True)
            cached.write_bytes(pack)
            announcement = {'style': 'source_game_default', 'packs': [
                {'id': 'TA-BASE', 'version': VERSION, 'sha256': digest, 'bytes': len(pack)}]}
            path = write_map_definitions(root, run, {arena.id: arena}, arena, {'files': [file_row]},
                                         asset_packs=announcement, workspace=root)
            row = LuaRuntime().execute(path.read_text(encoding='utf-8'))[arena.id]
            self.assertEqual(len(row.asset_pack_layout), 0)
            self.assertEqual(len(row.asset_pack_actors), 1)
            self.assertEqual((row.asset_pack_actors[1].role, row.asset_pack_actors[1].team),
                             ('inventory_station', 255))
            log, _ = self.run_lua('nil', 'nil', generators='{}', catalog=path)
            lines = list(log.values())
            self.assertIn('ASSET_PACK_CLIENT_READY|map=B|placements=1', lines)
            self.assertEqual(sum(line.startswith('ASSET_PACK_ACTOR|id=is1|role=inventory_station|team=255|')
                                 for line in lines), 1, lines)
            self.assertFalse(any(line.startswith('RUNTIME_ERROR|') for line in lines), lines)

    def test_only_the_station_and_pad_take_vehicle_scenery(self):
        # FIX(asset-pack-neutral-team) guard: with vehicles on, a station or neutral object still draws its own model.
        client = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        block = client[client.index("This client's own plain actors"):client.index("if packActor.role=='vehicle_pad'")]
        self.assertIn('local vehicleScenery=module().ACTOR_ROLES[packActor.role]~=nil', block)
        self.assertIn('if row.asset_pack_gameplay.vehicles and vehicleScenery then', block)
        self.assertIn('if not row.asset_pack_gameplay.vehicles or not vehicleScenery then',
                      client[client.index("This client's own plain actors"):])



ROOT_TA = '/Game/Community/AssetPacks/TA/BASE'


def mat(name, slot=0):
    return {'slot': slot, 'instance': f'{ROOT_TA}/Station/MI_{name}', 'source_material': f'STN.MAT_{name}',
            'parameters': []}


def look_document(role='inventory_station'):
    document = json.loads(DATA)
    entry = json.loads(json.dumps(document['roles']['generator']))
    entry['model'] = {'mesh': f'{ROOT_TA}/Station/SM_Inventory', 'mesh_kind': 'static', 'materials': [mat('BE'), mat('Trim', 1)],
                      'team_materials': {'2': [mat('DS')]}}
    entry['team_variants'] = {'255': {'model': {'materials': [mat('Neutral'), mat('NeutralTrim', 1)]}},
                              '1': {'model': {'mesh': f'{ROOT_TA}/Station/SM_Inventory_BE', 'mesh_kind': 'static',
                                              'materials': [mat('BE')]}}}
    document['roles'][role] = entry
    return document


class TeamLookRowsTest(unittest.TestCase):
    """#817: the Starter's model row carries each team's look, the neutral 255 included."""

    def test_each_team_gets_its_mesh_or_its_slots(self):
        # FIX(asset-pack-team-looks) guard: variant mesh, variant slots and team_materials, in one row form.
        model = asset_packs._model(look_document(), 'inventory_station', ROOT_TA)
        self.assertEqual(model['teams'], [
            {'team': 1, 'mesh': f'{ROOT_TA}/Station/SM_Inventory_BE.SM_Inventory_BE', 'kind': 'static', 'materials': []},
            {'team': 2, 'materials': [{'slot': 0, 'asset': f'{ROOT_TA}/Station/MI_DS.MI_DS'}]},
            {'team': 255, 'materials': [{'slot': 0, 'asset': f'{ROOT_TA}/Station/MI_Neutral.MI_Neutral'},
                                        {'slot': 1, 'asset': f'{ROOT_TA}/Station/MI_NeutralTrim.MI_NeutralTrim'}]}])
        self.assertIn('teams=', apc.lua_value({'models': model}))

    def test_a_bad_team_look_drops_only_that_team(self):
        # FIX(asset-pack-team-looks) guard: an outside asset, a repeated slot or 255 on a team-only role.
        document = look_document()
        document['roles']['inventory_station']['team_variants']['255']['model']['materials'][1]['instance'] = '/Game/X/MI'
        teams = asset_packs._model(document, 'inventory_station', ROOT_TA)['teams']
        self.assertEqual([row['team'] for row in teams], [1, 2])
        document = look_document()
        document['roles']['inventory_station']['model']['team_materials']['2'].append(mat('DS2'))
        self.assertEqual([row['team'] for row in asset_packs._model(document, 'inventory_station', ROOT_TA)['teams']],
                         [1, 255])
        teams = asset_packs._model(look_document('generator'), 'generator', ROOT_TA)['teams']
        self.assertEqual([row['team'] for row in teams], [1, 2])
        self.assertNotIn('teams', asset_packs._model(json.loads(DATA), 'generator', ROOT_TA) or {})


class TeamLookDrawTest(unittest.TestCase):
    run_lua = tap.ClientLuaTest.run_lua
    MODELS = ('{inventory_station={mesh="' + ROOT_TA + '/Station/SM_Inventory.SM_Inventory",kind="static",pack="TA-BASE",'
              'version="v",teams={{team=255,materials={{slot=0,asset="' + ROOT_TA + '/Station/MI_Neutral.MI_Neutral"},'
              '{slot=1,asset="' + ROOT_TA + '/Station/MI_Missing.MI_Missing"}}}}},'
              'repair_station={mesh="' + ROOT_TA + '/Station/SM_Repair.SM_Repair",kind="static",pack="TA-BASE",version="v",'
              'teams={{team=2,mesh="' + ROOT_TA + '/Station/SM_Repair_DS.SM_Repair_DS",kind="static",materials={}}}}}')

    def test_a_neutral_station_draws_its_own_slots_and_a_team_one_the_role_mesh(self):
        # FIX(asset-pack-team-looks) guard: each plain actor draws its team's look; a missing slot is only reported.
        actors = '{' + actor('is1', 'inventory_station', 255) + ',' + actor('rs1', 'repair_station', 1) + ',' + \
                 actor('rs2', 'repair_station', 2) + '}'
        rows = neutral_rows(('inventory_station', 'repair_station'))
        log, _ = self.run_lua(apc.lua_value(rows), tap.ClientLuaTest.LAYOUT, actors=actors, models=self.MODELS)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith(('RUNTIME_ERROR', 'ASSET_PACK_MODEL_RETAIL'))], lines)
        self.assertIn('ASSET_PACK_TEAM_MATERIAL_MISSING|role=inventory_station|team=255|slot=1', lines)
        drawn = {}
        actors_made = self.lua.globals().spawned
        for i in range(1, len(actors_made) + 1):
            made = actors_made[i].added
            drawn[i] = made[len(made)]
        meshes = {i: drawn[i].mesh.path for i in drawn}
        self.assertEqual(meshes[1], ROOT_TA + '/Station/SM_Inventory.SM_Inventory')
        self.assertEqual(drawn[1].materials[0].path, ROOT_TA + '/Station/MI_Neutral.MI_Neutral')
        self.assertIsNone(drawn[1].materials[1])
        self.assertEqual(meshes[2], ROOT_TA + '/Station/SM_Repair.SM_Repair')
        self.assertIsNone(drawn[2].materials)
        self.assertEqual(meshes[3], ROOT_TA + '/Station/SM_Repair_DS.SM_Repair_DS')

    def test_retail_placements_pass_their_layout_team(self):
        client = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        for call in ("show_model(row,generator,entry.id,'generator',entry.source_transform,true,entry.team,nil,entry.variant)",
                     "show_model(row,turret,entry.id,'base_turret',entry.source_transform,true,entry.team,entry.parts,"
                     "entry.variant)",
                     "show_model(row,radar,entry.id,'sensor',entry.source_transform,true,entry.team,nil,entry.variant)",
                     "show_model(row,actor,packActor.id,packActor.role,packActor.source_transform,false,packActor.team,"
                     "nil,packActor.variant)"):
            self.assertIn(call, client)



class PlainActorSkipClientTest(unittest.TestCase):
    """T3BackEndServer#1117: this Starter skips the bad plain actor the host skips, and the match goes on."""
    run_lua = tap.ClientLuaTest.run_lua

    def test_a_bad_plain_actor_is_skipped_and_the_others_placed(self):
        # FIX(asset-pack-plain-actor-skip) guard: a named line, no runtime error, the kept actors placed once.
        actors = '{' + actor('is1', 'inventory_station', 255) + ',' + actor('bt1', 'base_turret', 1) + ',' + \
                 actor('rs1', 'repair_station', 2) + '}'
        rows = neutral_rows(('inventory_station', 'repair_station'))
        log, _ = self.run_lua(apc.lua_value(rows), tap.ClientLuaTest.LAYOUT, actors=actors)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        self.assertEqual(lines.count('ASSET_PACK_ACTOR_SKIPPED|id=bt1|role=base_turret|reason=team'), 1)
        for ident in ('is1', 'rs1'):
            self.assertEqual(sum(line.startswith(f'ASSET_PACK_ACTOR|id={ident}|') for line in lines), 1, ident)
        self.assertFalse([line for line in lines if line.startswith('ASSET_PACK_ACTOR|id=bt1|')], lines)

    def test_a_starter_only_spawn_failure_still_draws_the_model_without_collision(self):
        # FIX(asset-pack-plain-actor-skip) guard: the host blocks there, so the player must see the object.
        with tempfile.TemporaryDirectory() as folder:
            failing = Path(folder) / 'shapes.lua'
            failing.write_text('local m=dofile(' + json.dumps(SHAPES.as_posix()) + ')\nlocal real=m.place_actor\n'
                               'm.place_actor=function(ue,rows,a) if a.id=="is1" then return nil,"actor_spawn" end '
                               'return real(ue,rows,a) end\nreturn m\n', encoding='utf-8')
            models = ('{inventory_station={mesh="' + ROOT_TA + '/Station/SM_Inventory.SM_Inventory",kind="static",'
                      'pack="TA-BASE",version="v"}}')
            with mock.patch.object(tap, 'SHAPES', failing):
                log, _ = self.run_lua(apc.lua_value(neutral_rows(('inventory_station',))), tap.ClientLuaTest.LAYOUT,
                                      actors='{' + actor('is1', 'inventory_station', 255) + '}', models=models)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        self.assertIn('ASSET_PACK_ACTOR_SKIPPED|id=is1|role=inventory_station|reason=spawn_actor_spawn', lines)
        self.assertIn('ASSET_PACK_MODEL|id=is1|role=inventory_station|pack=TA-BASE|version=v', lines)
        bare = self.lua.globals().spawned[1]
        self.assertEqual(len(bare.added), 1)  # the model alone: no collision component

    def test_vehicles_need_a_real_pair_and_plain_failures_are_skips(self):
        client = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn("assert(not row.asset_pack_gameplay.vehicles or (stationPairs or 0)>0,'vehicle_station_pair_required')",
                      client)
        self.assertIn('module().pack_placements(row.asset_pack_gameplay,roles,row.asset_pack_actors)', client)
        self.assertIn('for _,packActor in ipairs(module().kept_actors(row.asset_pack_actors,skipped)) do', client)
        self.assertIn("if not actor and (module().PLAIN_ROLES[packActor.role] or packActor.dressing==true) then", client)
        self.assertIn("assert(actor,'actor_failed='", client)


if __name__ == '__main__':
    unittest.main()
