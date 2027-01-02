"""Asset pack gameplay data on the client (#614, T3BackEndServer#857 and docs/ASSET_PACKS.md there)."""
import gzip
import hashlib
import io
import json
import re
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc
import asset_packs
from asset_packs import AssetPackRefused

ROOT = Path(__file__).resolve().parent
FIXTURE = ROOT / 'testdata/asset_packs/TA-BASE.fixture.json'
SHAPES = ROOT / 'runtime-fixes/asset_pack_shapes.lua'
DATA = FIXTURE.read_bytes()
SHA = hashlib.sha256(DATA).hexdigest()
VERSION = json.loads(DATA)['version']
UNITS = 52.0833
ANNOUNCEMENT = {'style': 'source_game_default',
                'packs': [{'id': 'TA-BASE', 'version': VERSION, 'sha256': SHA, 'bytes': len(DATA)}]}
PLACEMENT = '{position_cm={1000,2000,300},rotation_xyzw={0,0,0,1}}'
OBJECTIVES = ('return setmetatable({\n asset_packs={"TA-BASE"},\n source_units_per_metre=52.0833,\n'
              ' editor_layout={layout={entries={{id="g1",role="generator",team=1,anchor_position_cm={1000.5,2000,300},'
              'source_transform=' + PLACEMENT + '}}}}},{})\n')


def workspace_with(root, data=DATA):
    path = asset_packs.cache_file(root, SHA)
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    return path


class FetchTest(unittest.TestCase):
    """The exact announced pack.json: cache, then store, then host; anything else refuses the join."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.log = []

    def fetch(self, *, store=None, host=None):
        opener = None
        if store is not None:
            def opener(request, timeout):
                self.log.append(('store', request.full_url))
                if isinstance(store, Exception):
                    raise store
                return mock.MagicMock(status=200, read=lambda limit: store[:limit],
                                      __enter__=lambda s: s, __exit__=lambda *a: False)

        def host_get(sha, size):
            self.log.append(('host', sha))
            if isinstance(host, Exception):
                raise host
            return host
        return asset_packs.fetch(ANNOUNCEMENT, self.root, store=('https://store.example', 'v1') if store is not None else None,
                                 store_open=opener, host_get=host_get if host is not None else None,
                                 emit=lambda line: None)

    def test_the_cache_is_used_without_any_download(self):
        workspace_with(self.root)
        result = self.fetch(store=b'other', host=b'other')
        self.assertEqual(result['TA-BASE'].read_bytes(), DATA)
        self.assertEqual(self.log, [])

    def test_the_store_comes_before_the_host_and_fills_the_cache(self):
        self.fetch(store=DATA, host=DATA)
        self.assertEqual(self.log, [('store', f'https://store.example/v1/files/{SHA}')])
        self.assertEqual(asset_packs.cached(self.root, ANNOUNCEMENT['packs'][0]), DATA)

    def test_a_store_copy_with_another_hash_falls_back_to_the_host(self):
        self.fetch(store=DATA + b' ', host=DATA)
        self.assertEqual([source for source, _ in self.log], ['store', 'host'])
        self.assertEqual(asset_packs.cached(self.root, ANNOUNCEMENT['packs'][0]), DATA)

    def test_a_store_failure_falls_back_to_the_host(self):
        self.fetch(store=OSError('offline'), host=DATA)
        self.assertEqual([source for source, _ in self.log], ['store', 'host'])

    def test_no_source_with_the_announced_bytes_refuses_the_join(self):
        changed = DATA.replace(b'2.5', b'3.5')
        with self.assertRaisesRegex(AssetPackRefused, 'TA-BASE'):
            self.fetch(store=changed, host=changed)
        self.assertIsNone(asset_packs.cached(self.root, ANNOUNCEMENT['packs'][0]))

    def test_a_damaged_cache_is_not_used(self):
        workspace_with(self.root, DATA[:-1] + b' ')
        with self.assertRaises(AssetPackRefused):
            self.fetch()
        self.fetch(host=DATA)
        self.assertEqual(asset_packs.cached(self.root, ANNOUNCEMENT['packs'][0]), DATA)

    def test_an_invalid_announcement_is_refused(self):
        with self.assertRaises(apc.AssetPackError):
            asset_packs.fetch(dict(ANNOUNCEMENT, style='other'), self.root, emit=lambda line: None)


class MatchRowsTest(unittest.TestCase):
    """The client builds exactly the host's runtime rows from the same pack.json bytes."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        workspace_with(self.root)

    def rows(self, objectives=OBJECTIVES, announcement=ANNOUNCEMENT):
        return asset_packs.match_rows(announcement, objectives, self.root, emit=lambda line: None)

    def test_rows_equal_the_hosts_rows(self):
        host = apc.runtime_rows([('TA-BASE', VERSION, SHA, json.loads(DATA))], UNITS)
        result = self.rows()
        self.assertEqual(result['gameplay'], host)
        self.assertEqual(apc.lua_value(result['gameplay']), apc.lua_value(host))
        self.assertEqual(result['models'], {})

    def test_source_metadata_does_not_opt_an_older_map_into_pack_collision(self):
        for tag, game in apc.SOURCE_GAMES.items():
            ident = tag + '-BASE'
            with self.subTest(game=game):
                legacy = 'return {\n asset_source="' + game + '",\n source_units_per_metre=52.0833,\n}'
                selected, _ = apc.requested(legacy)
                self.assertEqual(apc.resolve(apc.DEFAULT_STYLE, selected, game), ())
                with self.assertRaisesRegex(AssetPackRefused, 'different asset packs'):
                    self.rows(legacy)
                opted = legacy.replace('return {', 'return {\n asset_packs={"' + ident + '"},')
                selected, _ = apc.requested(opted)
                self.assertEqual(apc.resolve(apc.DEFAULT_STYLE, selected, game), (ident,))

    def test_the_map_must_name_the_announced_packs(self):
        with self.assertRaisesRegex(AssetPackRefused, 'different asset packs'):
            self.rows(OBJECTIVES.replace('"TA-BASE"', '"TA-BASE","TA-VEH"'))
        with self.assertRaises(AssetPackRefused):
            self.rows('return {}')


    def test_station_override_cannot_add_vehicles_without_an_authored_pair(self):
        vehicle = {'id': 'TA-VEH', 'version': '2026.12.19.001', 'sha256': 'e' * 64, 'bytes': 100}
        both = [*ANNOUNCEMENT['packs'], vehicle]
        with self.assertRaisesRegex(AssetPackRefused, 'linked stations'):
            self.rows(announcement={'style': apc.STATION_STYLE, 'packs': both})
        with self.assertRaisesRegex(AssetPackRefused, 'different asset packs'):
            self.rows(announcement={'style': apc.DEFAULT_STYLE, 'packs': both})
        for wrong in (both[:1], both[::-1]):
            with self.assertRaises(apc.AssetPackError):
                apc.validated_announcement({'style': apc.STATION_STYLE, 'packs': wrong})

    def test_a_pack_not_in_the_cache_is_refused(self):
        asset_packs.cache_file(self.root, SHA).write_bytes(b'{}')
        with self.assertRaises(AssetPackRefused):
            self.rows()

    def test_a_role_the_client_cannot_build_refuses_the_join(self):
        document = json.loads(DATA)
        # A flag is never a pack collision actor. Supply a shape to exercise the unsupported role check.
        document['roles']['flag'] = document['roles']['generator']
        data = json.dumps(document).encode()
        sha = hashlib.sha256(data).hexdigest()
        path = asset_packs.cache_file(self.root, sha)
        path.write_bytes(data)
        announcement = {'style': 'source_game_default',
                        'packs': [{'id': 'TA-BASE', 'version': VERSION, 'sha256': sha, 'bytes': len(data)}]}
        with self.assertRaisesRegex(AssetPackRefused, 'flag'):
            self.rows(announcement=announcement)


class T2VehicleRolesTest(unittest.TestCase):
    """T3BackEndServer#1308: bomber, hapc and mobile_base are in the shared contract, but no Starter builds them."""

    def test_guard_t2_vehicle_roles_are_contract_only(self):
        # Guard for asset-pack-t2-vehicle-roles: the roles are VEH roles in the contract shared with the backend,
        # this Starter builds none of them, so a map naming them is refused, and the playable fleet is unchanged.
        for role in ('bomber', 'hapc', 'mobile_base'):
            with self.subTest(role=role):
                self.assertEqual(apc.ROLES[role], 'VEH')
                self.assertNotIn(role, asset_packs.CLIENT_ROLES)
                self.assertNotIn(role, apc.VEHICLE_SEATS)
        self.assertEqual(set(apc.VEHICLE_SEATS), {'grav_cycle', 'assault_tank', 'scout_flier'})


class ClientRolesTest(unittest.TestCase):
    """#627: a map whose pack carries the vehicle station and pad can be joined; the client builds them (#626)."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        workspace_with(self.root)

    def test_the_station_and_pad_do_not_refuse_the_join(self):
        document = json.loads(DATA)
        station = json.loads(json.dumps(document['roles']['generator']))
        station['gameplay']['collision'] = station['gameplay']['collision'][:2]
        document['roles'].update(vehicle_station=station, vehicle_pad=json.loads(json.dumps(station)))
        data = json.dumps(document).encode()
        sha = hashlib.sha256(data).hexdigest()
        asset_packs.cache_file(self.root, sha).write_bytes(data)
        announcement = {'style': 'source_game_default',
                        'packs': [{'id': 'TA-BASE', 'version': VERSION, 'sha256': sha, 'bytes': len(data)}]}
        result = asset_packs.match_rows(announcement, OBJECTIVES, self.root, emit=lambda line: None)
        self.assertTrue({'vehicle_station', 'vehicle_pad'} <= set(result['gameplay']['roles']))

    def test_guard_an_inventory_station_row_does_not_refuse_the_join(self):
        # Guard for asset-pack-inventory-station-client (#905): the next TA-BASE gives every match an inventory_station
        # row; the join goes on and the row reaches the Lua, which places it as a plain neutral actor.
        document = json.loads(DATA)
        document['roles']['inventory_station'] = json.loads(json.dumps(document['roles']['generator']))
        data = json.dumps(document).encode()
        sha = hashlib.sha256(data).hexdigest()
        asset_packs.cache_file(self.root, sha).write_bytes(data)
        announcement = {'style': 'source_game_default',
                        'packs': [{'id': 'TA-BASE', 'version': VERSION, 'sha256': sha, 'bytes': len(data)}]}
        result = asset_packs.match_rows(announcement, OBJECTIVES, self.root, emit=lambda line: None)
        self.assertIn('inventory_station', result['gameplay']['roles'])

    def test_guard_inventory_station_is_a_plain_role_the_lua_places(self):
        # Guard for asset-pack-inventory-station-client: the accepted role is one asset_pack_shapes.lua builds, and the
        # repair station uses the same placement path.
        lua = (ROOT / 'lua/asset_pack_shapes.lua').read_text(encoding='utf-8')
        plain = set(re.findall(r'(\w+)=', re.search(r'local PLAIN_ROLES=\{([^}]*)\}', lua).group(1)))
        self.assertIn('inventory_station', plain)
        self.assertIn('inventory_station', asset_packs.CLIENT_ROLES)
        self.assertIn('repair_station', plain)
        self.assertIn('repair_station', asset_packs.CLIENT_ROLES)
        self.assertNotIn('repair_tool', asset_packs.CLIENT_ROLES)

    def test_repair_station_admission_and_held_tool(self):
        document = json.loads(DATA)
        root = document['asset_root']
        repair = dict(document['roles']['generator'], model=dict(mesh=root + '/Repair/Station', mesh_kind='static'))
        document['roles'].update(repair_station=repair, repair_tool={'model': repair['model']})
        data = json.dumps(document).encode()
        sha = hashlib.sha256(data).hexdigest()
        asset_packs.cache_file(self.root, sha).write_bytes(data)
        announcement = dict(style=apc.DEFAULT_STYLE,
                            packs=[dict(id='TA-BASE', version=VERSION, sha256=sha, bytes=len(data))])
        host = apc.runtime_rows([('TA-BASE', VERSION, sha, document)], UNITS)
        for version in (VERSION, '2026.01.01.001', None):
            with self.subTest(version=version):
                result = asset_packs.match_rows(announcement, OBJECTIVES, self.root, emit=lambda line: None,
                                               staged={'TA-BASE': version})
                self.assertEqual(result['gameplay'], host)
                self.assertIn('repair_station', host['roles'])
                self.assertNotIn('repair_tool', host['roles'])
                self.assertNotIn('repair_tool', result['models'])
                self.assertNotIn('vehicles', host)
                if version == VERSION:
                    self.assertEqual(result['models']['repair_station']['mesh'], root + '/Repair/Station.Station')
                else:
                    self.assertNotIn('repair_station', result['models'])

    def test_every_role_the_client_lua_places_is_accepted(self):
        self.assertTrue(apc.NO_RETAIL_ROLES <= asset_packs.CLIENT_ROLES)
        lua = (ROOT / 'lua/asset_pack_shapes.lua').read_text(encoding='utf-8')
        actor_roles = set(re.findall(r'(\w+)=', re.search(r'local ACTOR_ROLES=\{([^}]*)\}', lua).group(1)))
        self.assertTrue(actor_roles and actor_roles <= asset_packs.CLIENT_ROLES, actor_roles)


class ModelVersionTest(unittest.TestCase):
    """The model is drawn only from exactly the announced version; the collision never depends on it."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        document = json.loads(DATA)
        document['roles']['generator']['model'] = {'mesh': '/Game/Community/AssetPacks/TA/BASE/SM_Generator.SM_Generator',
                                                   'mesh_kind': 'static'}
        self.data = json.dumps(document).encode()
        self.row = {'id': 'TA-BASE', 'version': VERSION, 'sha256': hashlib.sha256(self.data).hexdigest(),
                    'bytes': len(self.data)}
        path = asset_packs.cache_file(self.root, self.row['sha256'])
        path.parent.mkdir(parents=True)
        path.write_bytes(self.data)

    def install(self, version):
        path = self.root / 'asset-packs/models/TA-BASE.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'id': 'TA-BASE', 'version': version}), encoding='utf-8')

    def rows(self):
        return asset_packs.match_rows({'style': 'source_game_default', 'packs': [self.row]}, OBJECTIVES, self.root,
                                      emit=lambda line: None)

    def test_no_installed_model_draws_retail(self):
        self.assertEqual(self.rows()['models'], {})

    def test_another_model_version_draws_retail_with_the_same_collision(self):
        self.install('2026.12.18.001')
        result = self.rows()
        self.assertEqual(result['models'], {})
        self.install(VERSION)
        self.assertEqual(self.rows()['gameplay'], result['gameplay'])

    def test_the_announced_version_draws_the_model(self):
        self.install(VERSION)
        self.assertEqual(self.rows()['models'], {'generator': {
            'mesh': '/Game/Community/AssetPacks/TA/BASE/SM_Generator.SM_Generator', 'kind': 'static',
            'pack': 'TA-BASE', 'version': VERSION}})

    def add_flag_stand(self, **change):
        # TA-BASE 2026.12.21.002's flag_stand, trimmed: no collision, its own mesh per team (Blood Eagle, Diamond Sword).
        root = '/Game/Community/AssetPacks/TA/BASE/FlagStand/'
        role = {'source_classes': ['TrCTFBase_BloodEagle', 'TrCTFBase_DiamondSword'],
                'source_mesh': 'CTF_Flags.BloodEagle.Models.SKL_BE_FlagStand', 'source_scale': 1.0,
                'pivot': {'translation': [0.0, 0.0, -60.0]},
                'gameplay': {'collision': [], 'blocks': {'players': False, 'shots': False}},
                'model': {'mesh': root + 'SK_BE_FlagStand', 'mesh_kind': 'skeletal', 'materials': []},
                'team_variants': {team: {'source_class': cls, 'source_scale': 1.0,
                                         'pivot': {'translation': [0.0, 0.0, -60.0]},
                                         'gameplay': {'collision': []},
                                         'model': {'mesh': root + mesh, 'mesh_kind': 'skeletal', 'materials': []}}
                                  for team, cls, mesh in (('1', 'TrCTFBase_BloodEagle', 'SK_BE_FlagStand'),
                                                          ('2', 'TrCTFBase_DiamondSword', 'SK_DS_FlagStand'))}}
        role.update(change)
        document = json.loads(self.data)
        document['roles']['flag_stand'] = role
        data = json.dumps(document).encode()
        self.row = dict(self.row, sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
        asset_packs.cache_file(self.root, self.row['sha256']).write_bytes(data)

    def test_the_flag_stand_is_drawn_as_a_look_with_each_teams_own_mesh(self):
        # FIX(flag-stand-pack-model) T3BackEndServer#881: no collision row, yet the model, its frame and team meshes.
        self.install(VERSION)
        self.add_flag_stand()
        result = self.rows()
        self.assertNotIn('flag_stand', result['gameplay']['roles'])
        stand = result['models']['flag_stand']
        self.assertEqual(stand['frame'], {'source_scale': 1.0, 'pivot': [0.0, 0.0, -60.0]})
        self.assertEqual(stand['kind'], 'skeletal')
        meshes = {look['team']: look.get('mesh') for look in stand.get('teams', [])}
        self.assertTrue(meshes[1].endswith('SK_BE_FlagStand.SK_BE_FlagStand'), meshes)
        self.assertTrue(meshes[2].endswith('SK_DS_FlagStand.SK_DS_FlagStand'), meshes)

    def stand_animation(self, side, events=('flag_taken', 'flag_home')):
        # Tribes3MapTool#659's shape: TA's OpenCloseBlendList with the flag_taken and flag_home triggers.
        root = '/Game/Community/AssetPacks/TA/BASE/FlagStand/'
        plays = {'flag_taken': 'Open', 'flag_home': 'Close'}
        return {'node': 'OpenCloseBlendList',
                'sequences': [{'name': name, 'asset': root + f'A_{side}_FlagStand_{name}', 'length': 0.667,
                               'frames': 20} for name in ('Open', 'Close')],
                'triggers': [{'event': event, 'play': plays[event], 'blend': 0.0} for event in events]}

    def test_each_teams_stand_carries_its_own_open_and_close(self):
        # FIX(flag-stand-open-close) T3FrontEndClient#643: each team's mesh row carries its own two clips; a pack
        # without them (.002), or with only one, carries none and the stand stays still.
        self.install(VERSION)
        self.add_flag_stand()
        role = json.loads(asset_packs.cache_file(self.root, self.row['sha256']).read_text())['roles']['flag_stand']
        for team, side in (('1', 'BE'), ('2', 'DS')):
            role['team_variants'][team]['model']['animation'] = self.stand_animation(side)
        self.add_flag_stand(team_variants=role['team_variants'])
        teams = {look['team']: look for look in self.rows()['models']['flag_stand']['teams']}
        root = '/Game/Community/AssetPacks/TA/BASE/FlagStand/'
        self.assertEqual(teams[2]['events'], {'flag_taken': {'asset': root + 'A_DS_FlagStand_Open', 'length': 0.667},
                                              'flag_home': {'asset': root + 'A_DS_FlagStand_Close', 'length': 0.667}})
        self.assertEqual(teams[1]['events']['flag_taken']['asset'], root + 'A_BE_FlagStand_Open')
        role['team_variants']['1']['model']['animation'] = self.stand_animation('BE', ('flag_taken',))
        role['team_variants']['2']['model']['animation'] = dict(self.stand_animation('DS'), sequences=[
            {'name': 'Open', 'asset': '/Game/Elsewhere/A_Open', 'length': 0.667},
            {'name': 'Close', 'asset': root + 'A_DS_FlagStand_Close', 'length': 0.667}])
        self.add_flag_stand(team_variants=role['team_variants'])
        teams = {look['team']: look for look in self.rows()['models']['flag_stand']['teams']}
        self.assertNotIn('events', teams[1])
        self.assertNotIn('events', teams[2])

    def test_the_flag_stand_stays_as_it_is_without_the_model_or_its_frame(self):
        # FIX(flag-stand-pack-model): another model version, or a stand with no pivot, draws nothing over the stand.
        self.add_flag_stand()
        self.install('2026.12.18.001')
        self.assertNotIn('flag_stand', self.rows()['models'])
        self.install(VERSION)
        self.add_flag_stand(pivot={})
        self.assertNotIn('flag_stand', self.rows()['models'])

    def set_model(self, model):
        document = json.loads(self.data)
        document['roles']['generator']['model'] = model
        data = json.dumps(document).encode()
        self.row = dict(self.row, sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
        asset_packs.cache_file(self.root, self.row['sha256']).write_bytes(data)

    def test_a_skeletal_model_named_by_package_draws_by_its_object_path(self):
        # Guard for asset-pack-skeletal-models: TA-BASE 2026.12.19.002 names every model this way.
        self.install(VERSION)
        self.set_model({'mesh': '/Game/Community/AssetPacks/TA/BASE/Generator/SK_STN_BaseGenerator',
                        'mesh_kind': 'skeletal'})
        self.assertEqual(self.rows()['models'], {'generator': {
            'mesh': '/Game/Community/AssetPacks/TA/BASE/Generator/SK_STN_BaseGenerator.SK_STN_BaseGenerator',
            'kind': 'skeletal', 'pack': 'TA-BASE', 'version': VERSION}})

    def test_only_the_staged_version_draws(self):
        # Guard for asset-pack-model-version-match: installed but not in this session's game draws retail.
        self.install(VERSION)
        self.assertEqual(asset_packs.match_rows({'style': 'source_game_default', 'packs': [self.row]}, OBJECTIVES,
                                                self.root, emit=lambda line: None, staged={})['models'], {})
        self.assertEqual(asset_packs.match_rows({'style': 'source_game_default', 'packs': [self.row]}, OBJECTIVES,
                                                self.root, emit=lambda line: None,
                                                staged={'TA-BASE': '2026.12.18.001'})['models'], {})
        self.assertIn('generator', asset_packs.match_rows({'style': 'source_game_default', 'packs': [self.row]},
                                                          OBJECTIVES, self.root, emit=lambda line: None,
                                                          staged={'TA-BASE': VERSION})['models'])

    def test_a_mesh_outside_the_pack_or_of_an_unknown_kind_draws_retail(self):
        self.install(VERSION)
        for model in ({'mesh': '/Game/Community/AssetPacks/T2/BASE/SM_G.SM_G', 'mesh_kind': 'static'},
                      {'mesh': '/Game/Topaz/SM_G.SM_G', 'mesh_kind': 'static'},
                      {'mesh': '/Game/Topaz/SK_G', 'mesh_kind': 'skeletal'},
                      {'mesh': '/Game/Community/AssetPacks/TA/BASE/SK_G.SK_G', 'mesh_kind': 'morph'},
                      {'mesh': '/Game/Community/AssetPacks/TA/BASE/../SK_G', 'mesh_kind': 'skeletal'}):
            document = json.loads(self.data)
            document['roles']['generator']['model'] = model
            data = json.dumps(document).encode()
            self.row = dict(self.row, sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
            asset_packs.cache_file(self.root, self.row['sha256']).write_bytes(data)
            self.assertEqual(self.rows()['models'], {}, model)


class StarterReleaseTest(unittest.TestCase):
    """The Starter says which release it is; a host refuses Starters that send nothing on pack maps."""

    def test_release_source_and_unreadable(self):
        from release_contract import release_file
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(asset_packs.starter_release(root), 'source')
            (root / 'RELEASE.json').write_bytes(release_file('test', '2026.12.19.002'))
            self.assertEqual(asset_packs.starter_release(root), '2026.12.19.002')
            (root / 'RELEASE.json').write_bytes(b'{')
            self.assertIsNone(asset_packs.starter_release(root))

    def test_header_is_sent_only_when_set(self):
        from community_transport import CommunityClient, STARTER_RELEASE_HEADER
        client = CommunityClient.__new__(CommunityClient)
        client.starter_release, client.authority = None, 'h:1'
        self.assertNotIn(STARTER_RELEASE_HEADER, client.request_headers())
        client.starter_release = '2026.12.19.002'
        self.assertEqual(client.request_headers()[STARTER_RELEASE_HEADER], '2026.12.19.002')

    def test_the_starters_set_it(self):
        for name, text in (('desktop_launcher.py', 'lobby.starter_release = starter_release(CLIENT_PACKAGE)'),
                           ('experimental/direct-hosting/src/direct_client.py',
                            'self.starter_release = starter_release(ROOT)')):
            self.assertIn(text, (ROOT / name).read_text(encoding='utf-8'), name)

    def test_the_hosts_refusal_message_reaches_the_player(self):
        from community_transport import CommunityClient, CommunityError
        client = CommunityClient.__new__(CommunityClient)
        client.starter_release, client.token, client.test_source = 'source', None, None
        client.hostname, client.port, client.server_address, client.context = 'h', 1, '1.1.1.1', None
        client.origin, client.authority = 'https://h:1', 'h:1'
        body = json.dumps({'error': 'Update your Starter to join this map.',
                           'code': 'asset_pack_update_required'}).encode()
        response = SimpleNamespace(status=409, read=lambda limit: body,
                                   getheader=lambda name, default='': 'application/json')
        connection = mock.MagicMock()
        connection.getresponse.return_value = response
        with mock.patch('community_transport.PinnedHTTPSConnection', return_value=connection):
            with self.assertRaisesRegex(CommunityError, 'Update your Starter to join this map.'):
                client._request('join', {'code': 'ABCDEF', 'name': 'P'})


class JoinTest(unittest.TestCase):
    """A match without assetPacks is untouched; a pack match is fetched first or refused."""

    def game(self, map_sync):
        from community_game import CommunityGame
        game = CommunityGame.__new__(CommunityGame)
        import threading
        game.lock, game.map_sync = threading.RLock(), map_sync
        return game

    def test_no_announcement_changes_nothing(self):
        sync = mock.Mock()
        self.assertIsNone(self.game(sync)._asset_packs({'map': 'X'}, 'prepared-client-v1'))
        sync.fetch_asset_packs.assert_not_called()

    def test_a_pack_match_is_fetched_before_launch(self):
        sync = mock.Mock()
        self.assertEqual(self.game(sync)._asset_packs({'assetPacks': ANNOUNCEMENT}, 'prepared-client-v1'),
                         ANNOUNCEMENT)
        sync.fetch_asset_packs.assert_called_once_with(ANNOUNCEMENT)

    def test_a_client_that_cannot_build_packs_is_refused(self):
        from community_transport import CommunityError
        with self.assertRaisesRegex(CommunityError, 'Update the community client'):
            self.game(None)._asset_packs({'assetPacks': ANNOUNCEMENT}, 'prepared-client-v1')
        with self.assertRaisesRegex(CommunityError, 'Update the community client'):
            self.game(mock.Mock())._asset_packs({'assetPacks': ANNOUNCEMENT}, 'verified-child-map-v1')
        with self.assertRaisesRegex(CommunityError, 'Public CTF'):
            self.game(mock.Mock())._asset_packs({'assetPacks': ANNOUNCEMENT}, 'prepared-client-v1', public=True)

    def test_the_join_passes_the_announcement_to_the_client(self):
        source = (ROOT / 'community_game.py').read_text(encoding='utf-8')
        self.assertIn("argv += ['--asset-packs', json.dumps(asset_packs", source)
        entry = (ROOT / 'client_entry.py').read_text(encoding='utf-8')
        self.assertIn("asset_packs=asset_pack_announcement(args.asset_packs), workspace=workspace", entry)

    def test_host_route_fetch_is_gzip_and_checked_by_the_caller(self):
        from map_sync import MapSync
        sync = MapSync.__new__(MapSync)
        sync.cancelled = mock.Mock()
        sync._check_cancelled = lambda: None
        sync.lobby = mock.Mock(request_headers=lambda: {})
        packed = gzip.compress(DATA)
        response = mock.MagicMock(status=200)
        response.getheader.side_effect = lambda name, default=None: {
            'Content-Type': 'application/octet-stream', 'Content-Encoding': 'gzip'}.get(name, default)
        stream = io.BytesIO(packed)
        response.read.side_effect = stream.read
        response.__enter__.return_value = response
        connection = mock.MagicMock()
        connection.getresponse.return_value = response
        sync._connection = lambda: connection
        self.assertEqual(sync._host_asset_pack(SHA, len(DATA)), DATA)
        self.assertTrue(connection.request.call_args[0][1].endswith(SHA))


class DefinitionsTest(unittest.TestCase):
    """client_entry renders the selected map's rows exactly as the host renders them."""

    def test_rows_render_like_the_host(self):
        from client_entry import _asset_pack_calls
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace_with(root)
            selected = SimpleNamespace(id='DMW_Blueshift_TA')
            calls = _asset_pack_calls(selected, False, OBJECTIVES.encode(), ANNOUNCEMENT, root)
        host = apc.lua_value(apc.runtime_rows([('TA-BASE', VERSION, SHA, json.loads(DATA))], UNITS))
        self.assertEqual(calls, [f'assert(maps["DMW_Blueshift_TA"]).asset_pack_gameplay={host}',
                                 'assert(maps["DMW_Blueshift_TA"]).asset_pack_models={}'])

    def test_a_pack_match_needs_a_private_verified_map(self):
        from client_entry import _asset_pack_calls
        with self.assertRaises(ValueError):
            _asset_pack_calls(None, False, OBJECTIVES.encode(), ANNOUNCEMENT, Path('.'))
        with self.assertRaises(ValueError):
            _asset_pack_calls(SimpleNamespace(id='X'), True, OBJECTIVES.encode(), ANNOUNCEMENT, Path('.'))
        with self.assertRaisesRegex(ValueError, 'objectives'):
            _asset_pack_calls(SimpleNamespace(id='X'), False, None, ANNOUNCEMENT, Path('.'))

    def test_an_invalid_command_line_announcement_is_refused(self):
        from client_entry import asset_pack_announcement
        self.assertIsNone(asset_pack_announcement(None))
        self.assertEqual(asset_pack_announcement(json.dumps(ANNOUNCEMENT)), ANNOUNCEMENT)
        with self.assertRaises(ValueError):
            asset_pack_announcement('{"style":"source_game_default","packs":[]}')

    def test_without_an_announcement_no_pack_lines_are_written(self):
        source = (ROOT / 'client_entry.py').read_text(encoding='utf-8')
        self.assertIn('    if asset_packs is not None:\n        calls[:0] = _asset_pack_calls(', source)
        self.assertIn("if export and type(layout)=='table' and row.asset_pack_gameplay~=nil", source)


RUNTIME_FAKES = '''
local log={}
RADARS=RADARS or {}
function FindAllOf(name) if name=='BP_Objective_RadarSensor_C' then return RADARS end
 if name=='TopFlagStand' then STAND_SEARCHES=(STAND_SEARCHES or 0)+1 return STANDS or {} end
 if name=='TopPickup_Flag' then FLAG_READS=(FLAG_READS or 0)+1 return FLAGS or {} end return {} end
-- The runtime's clock, so a test can step it (the stand search runs at most once a second).
CLOCK=CLOCK or 0
os.clock=function() return CLOCK end
-- A replicated retail radar as the client sees it (T3BackEndServer#947: a station's hidden health radar).
function radar(team,x,y,z)
 local self={team=team,collision=true,hidden=false}
 function self:GetAddress() return 5000+x end
 function self:GetWorld() return {GetAddress=function() return 1 end} end
 function self:GetClass() return {GetFullName=function()
  return 'BlueprintGeneratedClass /Game/Topaz/Game/Objectives/BP_Objective_RadarSensor.BP_Objective_RadarSensor_C' end} end
 function self:GetTeamId() return self.team end
 function self:K2_GetActorLocation() return {X=x,Y=y,Z=z} end
 function self:SetActorEnableCollision(v) self.collision=v end
 function self:SetActorHiddenInGame(v) self.hidden=v end
 -- Its own overlay (the game's radar icon and bars, #780): hiding the actor leaves the component's flag visible.
 self.overlay={visible=true}
 function self.overlay:GetClass() return {GetFName=function() return {ToString=function() return 'TopOverlayComponent' end} end} end
 function self.overlay:IsVisible() return self.visible end
 function self.overlay:SetVisibility(v) self.visible=v end
 self.mesh={visible=true}
 function self.mesh:GetClass() return {GetFName=function() return {ToString=function() return 'StaticMeshComponent' end} end} end
 function self.mesh:SetVisibility(v) self.visible=v end
 function self:K2_GetComponentsByClass()
  return {{get=function() return self.mesh end},{get=function() return self.overlay end}}
 end
 return self
end
local function valid(o) return o~=nil and (type(o)~='table' or o.IsValid==nil or o:IsValid()) end
local function report(line) log[#log+1]=line end
local addresses=0
local function component(kind,enabled)
 addresses=addresses+1
 local self={kind=kind,enabled=enabled,responses={},visible=true,address=addresses}
 function self:GetAddress() return self.address end
 function self:GetFullName() return self.kind end
 function self:GetCollisionEnabled() return self.enabled end
 function self:GetCollisionObjectType() return self.object or self.base_object or 6 end
 function self:GetCollisionResponseToChannel(channel)
  if self.responses[channel]~=nil then return self.responses[channel] end
  if self.base then return tonumber(self.base:sub(channel+1,channel+1)) end
  return channel%3
 end
 function self:SetCollisionEnabled(value) self.enabled=value end
 function self:SetCollisionObjectType(value) self.object=value end
 function self:SetCollisionResponseToChannel(channel,value) self.responses[channel]=value end
 function self:SetAbsolute() end
 function self:SetMobility(m) self.mobility=m end
 function self:K2_SetWorldTransform(t) self.transform=t end
 -- As the engine's components (#1158 places the local effect actor at the first effect object).
 function self:K2_GetComponentLocation()
  local t=self.transform and self.transform.Translation
  return t and {X=t.X,Y=t.Y,Z=t.Z} or {X=0,Y=0,Z=0}
 end
 function self:SetBoxExtent(e) self.extent=e end
 function self:SetStaticMesh(m) self.mesh=m;self.StaticMesh=m end
 function self:SetMaterial(slot,m) self.materials=self.materials or {};self.materials[slot]=m end
 function self:SetSkeletalMeshAsset(m) self.mesh=m;self.SkeletalMesh=m end
 -- As retail TRIBES 3: SetSkinnedAssetAndUpdate and the reflected bForceRefpose flag, but no SetForceRefPose
 -- (absent from TribesRivals.exe; calling it removed every model on GS01, #633). FLAG='missing' makes the flag
 -- write fail as an unknown property would.
 function self:SetSkinnedAssetAndUpdate(m,reinit) self.mesh=m;self.SkeletalMesh=m;self.reinit=reinit end
 if FLAG=='missing' then
  setmetatable(self,{__newindex=function(t,k,v) if k=='bForceRefpose' then error('no_property') end rawset(t,k,v) end})
 end
 function self:SetBoundsScale(v) self.boundsScale=v end
 function self:GetNumBones() return self.mesh and 3 or 0 end
 function self:GetBoneName(i) return 'bone'..i end
 local function pose(i) return {Translation={X=10*i,Y=0,Z=5},Rotation={X=0,Y=0,Z=0,W=1}} end
 function self:GetRefPoseTransform(i) assert(POSE~='unreadable','no_ref_pose') return pose(i) end
 function self:GetSocketTransform(name,space)
  assert(space==3,'parent_bone_space')
  local i=tonumber(name:match('%d+'))
  -- POSE='ref': the reference pose only once bound with a pose reset; 'free': the reference pose with no hint;
  -- otherwise scattered, as an un-animated component drew on Blueshift (#633).
  if (self.reinit and POSE=='ref') or POSE=='free' then return pose(i) end
  return {Translation={X=10*i,Y=300*i,Z=-200},Rotation={X=0.7071,Y=0,Z=0,W=0.7071}}
 end
 function self:IsVisible() return self.visible end
 function self:SetVisibility(v) self.visible=v end
 function self:K2_DestroyComponent() self.destroyed=true end
 -- Single-node play, as a stand's Open and Close use it.
 function self:SetAnimationMode(m) self.animMode=m end
 function self:SetAnimation(a) self.anim=a and a.path;self.playing=false;self.anims=(self.anims or 0)+1 end
 function self:SetPlayRate(r) self.rate=r end
 function self:SetPosition(p) self.position=p end
 function self:Play(loop) self.playing=true;self.plays=(self.plays or 0)+1 end
 return self
end
local world={GetAddress=function() return WORLD_KEY or 1 end}  -- flag-stand-clips-held: a test may change worlds
-- A team's flag as the HUD reads it: GetHeldBy().bReturned while it is home. Reads are counted; nothing is written.
function flag_actor(team,home)
 local self={r_TeamId=team,home=home,reads=0}
 function self:GetAddress() return 7000+team end
 function self:GetWorld() return world end
 function self:GetHeldBy() self.reads=self.reads+1 return {bReturned=self.home} end
 return self
end
-- A Map Tool map's local flag stand (map-tool-local-flag-stands): team set on this client, no mesh of its own.
-- Its own parts as the retail stand has them: a mesh, a trigger that captures (collision on) and its icon overlay.
-- The flag is its own actor beside it, never one of the stand's components.
function stand(team,x)
 local mesh,trigger,overlay=component('standmesh',3),component('trigger',1),component('overlay',0)
 function overlay:GetClass() return {GetFName=function() return {ToString=function() return 'TopOverlayComponent' end} end} end
 local self={TeamNum=team,added={},mesh=mesh,trigger=trigger,overlay=overlay,flag={visible=true,hidden=false}}
 function self:GetAddress() return 9000+x end
 function self:GetWorld() return world end
 function self:AddComponentByClass(class) local made=component(class,0);self.added[#self.added+1]=made;return made end
 function self:K2_GetComponentsByClass()
  local list={}
  for _,part in ipairs({mesh,trigger,overlay}) do list[#list+1]={get=function() return part end} end
  for _,part in ipairs(self.added) do if not part.destroyed then list[#list+1]={get=function() return part end} end end
  return list
 end
 return self
end
local function generator(team,x,y,z)
 local retail=component('mesh',3)
 function retail:GetClass() return {GetFName=function() return {ToString=function() return 'StaticMeshComponent' end} end} end
 -- The retail weapon hit box: query only, object 16, ignores the Pawn.
 local hitbox=component('hitbox',1);hitbox.base_object=16;hitbox.base='00002000022222120002201200222222'
 function hitbox:GetClass() return {GetFName=function() return {ToString=function() return 'BoxComponent' end} end} end
 local self={retail=retail,hitbox=hitbox,added={},r_TeamId=team}
 function self:GetAddress() return 100+x end
 function self:GetClass() return {GetFullName=function() return 'BlueprintGeneratedClass /Game/Topaz/Game/Objectives/BP_Objective_Generator.BP_Objective_Generator_C' end} end
 function self:K2_GetActorLocation() return {X=x,Y=y,Z=z} end
 -- As UE4SS returns it: a 1-based table of remote params, each read with :get().
 function self:K2_GetComponentsByClass()
  local list={{get=function() return retail end},{get=function() return hitbox end}}
  if self.overlay then list[3]={get=function() return self.overlay end} end
  return list
 end
 function self:GetWorld() return world end
 function self:AddComponentByClass(class)
  local made=component(class,0)
  made.GetOwner=function() return self end
  made.GetWorld=function() return world end
  self.added[#self.added+1]=made
  return made
 end
 -- OVERLAY: the retail generator's own TopOverlayComponent (the game's icon and bars, #780), 120 cm above the actor.
 if OVERLAY then
  local o=component('overlay',0)
  o.at={X=x+7,Y=y-3,Z=z+120}  -- off the model's X and Y: the lift keeps them
  function o:GetClass() return {GetFName=function() return {ToString=function() return 'TopOverlayComponent' end} end} end
  function o:K2_GetComponentLocation() return self.at end
  function o:K2_SetWorldLocation(at) self.at=at end
  self.overlay=o
 end
 return self
end
-- The drawn model's bounds: 400 cm tall above its placed point (BOUNDS='bad' answers nothing usable).
function StaticFindObject(path)
 if path~='/Script/Engine.Default__KismetSystemLibrary' then return nil end
 return {GetComponentBounds=function(_,c,origin,extent)
  if BOUNDS=='bad' then return end
  local p=c.transform and c.transform.Translation or {X=0,Y=0,Z=0}
  origin.Origin={X=p.X,Y=p.Y,Z=BOUNDS=='inf' and math.huge or p.Z+200}
  extent.BoxExtent={X=100,Y=100,Z=BOUNDS=='flat' and 0 or 200}
 end}
end
-- BP_Objective_Generator_C's parts in the order and with the settings the second Blueshift match logged (Dec 19):
-- the retail weapon hit box (ignores Pawn), the mesh (QueryAndPhysics, blocks all), an overlay, the defender volume.
local function real_generator(team,x,y,z)
 local self=generator(team,x,y,z)
 local function part(kind,enabled,object,base)
  local c=component(kind,enabled);c.base_object=object;c.base=base;return c
 end
 self.parts={part('BoxCollision',1,16,'00002000022222120002201200222222'),
             part('ActorMesh',3,0,'22222222022222222022202200222222'),
             part('OverlayComponent',0,1,'11121111022222111020201200222222'),
             part('GenerDefenderVolume',1,1,'00100000022222000000000000022222')}
 -- Its root is BoxCollision (rootClass BoxComponent: Arx Novena on the test server, Dec 15); UE4SS gives a new wrapper.
 function self:K2_GetRootComponent() return setmetatable({},{__index=self.parts[1]}) end
 function self:K2_GetComponentsByClass()
  local list={};for i,c in ipairs(self.parts) do list[i]={get=function() return c end} end;return list
 end
 return self
end
local function state(list)
 local array={}
 for i,g in ipairs(list) do array[i]={Get=function() return g end} end
 function array:GetArrayNum() return #list end
 return {r_Generators=array,GetFullName=function() return 'ValGameState /Game/Maps/Community/B/B.B:GS' end,
         GetWorld=function() return world end,GetAddress=function() return 'gs' end,
         -- flag-stand-clips-held: a holder on the game state, when a test gives one (GS_ADD).
         AddComponentByClass=function(self,...) if GS_ADD then return GS_ADD(self,...) end end}
end
'''


class ClientLuaTest(unittest.TestCase):
    """lua/client.lua builds the host's shapes on the replicated generator, or stops the game."""

    def run_lua(self, rows, layout, models='{}', generators='{generator(1,1000,2000,250)}', actors='nil',
                ticks=4, pose='ref', flag='ok', radars='{}', overlay=False, bounds='ok', stands='{}', flag_stands='nil',
                clock_step=0, after_first='', flags='{}', steps='{}', catalog=None):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        start = source.index('local asset_pack_runtime=function(env)')
        factory = source[start:source.index('local assetPacks=', start)]
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.globals().shapes_file = SHAPES.as_posix()
        lua.globals().catalog_file = None if catalog is None else catalog.as_posix()
        lua.globals().POSE = pose
        lua.globals().FLAG = flag
        lua.globals().OVERLAY = overlay
        lua.globals().BOUNDS = bounds
        self.lua = lua
        return lua.execute(RUNTIME_FAKES + factory + f'''
local descriptors=catalog_file and assert(loadfile(catalog_file))()
 or {{B={{world='/Game/Maps/Community/B/B.B:',asset_pack_gameplay={rows},asset_pack_layout={layout},
                       asset_pack_models={models},asset_pack_actors={actors},asset_pack_flag_stands={flag_stands}}}}}
spawned={{}}
local runtime=asset_pack_runtime({{valid=valid,report=report,descriptors=descriptors,shapes_path=shapes_file,
 load_asset=function(path) if path:find('FlagStand',1,true) then STAND_LOADS=(STAND_LOADS or 0)+1 end
  if path:find('Missing',1,true) then return nil end
  if ON_ASSET_LOAD then ON_ASSET_LOAD(path) end
  local kind=path:find('/SM_') and 'StaticMesh ' or path:find('/Anim_') and 'AnimSequence ' or 'SkeletalMesh '
  return {{path=path,GetAddress=function() return path end,GetFullName=function() return kind..path end}}
 end,load_class=function(path) if ON_CLASS_LOAD then ON_CLASS_LOAD(path) end;return path end,
 spawn_actor=function(context,transform)
  local made={{added={{}},transform=transform}}
  function made:AddComponentByClass(class) local c=component(class,0);self.added[#self.added+1]=c;return c end
  function made:K2_DestroyActor() self.destroyed=true end
  spawned[#spawned+1]=made
  return made
 end}})
runtime.check()
local generators={generators}
RADARS={radars}
STANDS={stands}
FLAGS={flags}
local steps={steps}
for i=1,{ticks} do
 if steps[i] then steps[i]() end
 runtime.tick(state(generators))
 if i==1 then {after_first} end
 CLOCK=CLOCK+{clock_step}
end
return log,generators
''')

    def rows(self):
        return apc.lua_value(apc.runtime_rows([('TA-BASE', VERSION, SHA, json.loads(DATA))], UNITS))

    LAYOUT = ('{{id="g1",role="generator",team=1,anchor_position_cm={1000.5,2000,300},source_transform=' + PLACEMENT
              + '},{id="r1",role="radar",team=1,anchor_position_cm={0,0,0}}}')

    STAND_MODEL = ('{flag_stand={mesh="/Game/Community/AssetPacks/TA/BASE/FlagStand/SM_BE.SM_BE",kind="static",'
                   'pack="TA-BASE",version="' + VERSION + '",frame={source_scale=1,pivot={0,0,-60}},'
                   'teams={{team=2,mesh="/Game/Community/AssetPacks/TA/BASE/FlagStand/SM_DS.SM_DS",kind="static",'
                   'materials={}}}}}')
    STAND_ROWS = ('{{id="s1",team=1,source_transform=' + PLACEMENT + '},'
                  '{id="s2",team=2,source_transform={position_cm={-1000,2000,300},rotation_xyzw={0,0,1,0}}}}')

    def test_each_team_stand_gets_its_own_model_once_and_no_collision(self):
        # FIX(flag-stand-pack-model) T3BackEndServer#881: drawn on the local stand of the row's team, that team's mesh.
        log, _ = self.run_lua(self.rows(), self.LAYOUT, models=self.STAND_MODEL, stands='{stand(1,1),stand(2,2)}',
                              flag_stands=self.STAND_ROWS, ticks=4)
        stands = self.lua.globals().STANDS
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith(('RUNTIME_ERROR', 'ASSET_PACK_FLAG_STAND_ERROR'))],
                         lines)
        for team, mesh in ((1, 'SM_BE'), (2, 'SM_DS')):
            added = list(stands[team].added.values())
            self.assertEqual(len(added), 1, team)  # once, though the runtime ticked four times
            self.assertTrue(added[0].mesh.path.endswith(mesh + '.' + mesh))
            self.assertEqual(added[0].enabled, 0)  # a look only: stands are no obstacle
        self.assertEqual(sum(line.startswith('ASSET_PACK_MODEL|id=s') for line in lines), 2)

    def test_the_retail_stand_is_hidden_under_the_pack_stand_and_nothing_else_changes(self):
        # FIX(flag-stand-retail-hidden) T3BackEndServer#881: 1:1, the source game's own stand only. The retail stand's
        # mesh is hidden; its capture trigger keeps its collision, its icon overlay stays shown, and the flag (its own
        # actor) is never touched. Visibility never spreads to attached children.
        log, _ = self.run_lua(self.rows(), self.LAYOUT, models=self.STAND_MODEL, stands='{stand(1,1),stand(2,2)}',
                              flag_stands=self.STAND_ROWS)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith(('RUNTIME_ERROR', 'ASSET_PACK_FLAG_STAND_ERROR'))],
                         lines)
        for team in (1, 2):
            stand = self.lua.globals().STANDS[team]
            self.assertFalse(stand.mesh.visible, team)
            self.assertTrue(stand.overlay.visible, team)
            self.assertEqual((stand.trigger.enabled, len(stand.trigger.responses)), (1, 0), team)
            self.assertEqual((stand.mesh.enabled, len(stand.mesh.responses)), (3, 0), team)
            self.assertEqual((stand.flag.visible, stand.flag.hidden), (True, False), team)
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        body = source[source.index(' local function draw_stands('):source.index(' local function tick(gs,pc)')]
        self.assertNotRegex(body, r'SetCollision|SetActorEnableCollision|SetActorHiddenInGame|SetHiddenInGame')
        self.assertNotIn('SetVisibility(true,true)', body)

    def test_the_retail_stand_comes_back_when_the_pack_stand_goes(self):
        # FIX(flag-stand-retail-hidden): the pack stand removed (or failed): exactly the hidden parts are shown again.
        gone = 'for _,s in ipairs(STANDS) do for _,p in ipairs(s.added) do p.destroyed=true end end'
        log, _ = self.run_lua(self.rows(), self.LAYOUT, models=self.STAND_MODEL, stands='{stand(1,1),stand(2,2)}',
                              flag_stands=self.STAND_ROWS, ticks=2, clock_step=1.5, after_first=gone)
        lines = list(log.values())
        self.assertEqual(sum(line.startswith('ASSET_PACK_FLAG_STAND_RETAIL|') for line in lines), 2, lines)
        for team in (1, 2):
            stand = self.lua.globals().STANDS[team]
            self.assertTrue(stand.mesh.visible, team)
            self.assertTrue(stand.overlay.visible, team)

    ANIM_ROOT = '/Game/Community/AssetPacks/TA/BASE/FlagStand/'

    def stand_anim_model(self, events=True, open_asset='A_BE_Open'):
        looks = []
        for team, side in ((1, 'BE'), (2, 'DS')):
            clips = (',events={flag_taken={asset="' + self.ANIM_ROOT + (open_asset if team == 1 else 'A_DS_Open')
                     + '",length=0.667},flag_home={asset="' + self.ANIM_ROOT + 'A_' + side + '_Close",length=0.667}}'
                     ) if events else ''
            looks.append('{team=' + str(team) + ',mesh="' + self.ANIM_ROOT + 'SK_' + side + '.SK_' + side
                         + '",kind="skeletal",materials={}' + clips + '}')
        return ('{flag_stand={mesh="' + self.ANIM_ROOT + 'SK_BE.SK_BE",kind="skeletal",pack="TA-BASE",version="'
                + VERSION + '",frame={source_scale=1,pivot={0,0,-60}},teams={' + ','.join(looks) + '}}}')

    def drawn_stand(self, team):
        added = self.lua.globals().STANDS[team].added
        return added[len(added)]

    def test_a_stand_starts_in_its_flags_pose_without_playing(self):
        # FIX(flag-stand-open-close) T3FrontEndClient#643: a late joiner (or a stand drawn while its flag is away)
        # sees the stand where it already is: the end of Close at home, the end of Open while away, never replayed.
        log, _ = self.run_lua(self.rows(), self.LAYOUT, models=self.stand_anim_model(),
                              stands='{stand(1,1),stand(2,2)}', flag_stands=self.STAND_ROWS,
                              flags='{flag_actor(1,true),flag_actor(2,false)}', ticks=8, clock_step=0.3)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith(('RUNTIME_ERROR', 'ASSET_PACK_FLAG_STAND'))], lines)
        for team, clip in ((1, 'A_BE_Close'), (2, 'A_DS_Open')):
            c = self.drawn_stand(team)
            self.assertEqual((c.anim, c.position, c.playing, c.anims), (self.ANIM_ROOT + clip + '.' + clip, 0.667,
                                                                        False, 1), team)

    def test_taken_opens_and_only_home_closes(self):
        # FIX(flag-stand-open-close): taken plays Open from the start; dropped (not home) stays open; home plays Close.
        steps = ('{[4]=function() FLAGS[1].home=false end,[7]=function() FLAGS[1].home=false end,'
                 '[10]=function() FLAGS[1].home=true end}')
        log, _ = self.run_lua(self.rows(), self.LAYOUT, models=self.stand_anim_model(),
                              stands='{stand(1,1),stand(2,2)}', flag_stands=self.STAND_ROWS,
                              flags='{flag_actor(1,true),flag_actor(2,true)}', ticks=13, clock_step=0.3,
                              steps=steps.replace('[7]=function() FLAGS[1].home=false end,',
                                                  '[7]=function() OPENED={STANDS[1].added[#STANDS[1].added].anim,'
                                                  'STANDS[1].added[#STANDS[1].added].plays,'
                                                  'STANDS[1].added[#STANDS[1].added].position} end,'))
        g = self.lua.globals()
        self.assertEqual((g.OPENED[1], g.OPENED[2], g.OPENED[3]), (self.ANIM_ROOT + 'A_BE_Open.A_BE_Open', 1, 0))
        c = self.drawn_stand(1)
        self.assertEqual((c.anim, c.plays, c.position, c.anims), (self.ANIM_ROOT + 'A_BE_Close.A_BE_Close', 2, 0, 3))
        other = self.drawn_stand(2)
        self.assertEqual((other.anims, other.plays), (1, None))
        self.assertFalse([line for line in log.values() if line.startswith(('RUNTIME_ERROR', 'ASSET_PACK_FLAG_STAND'))])

    def test_a_stand_waits_for_its_model_to_show(self):
        # FIX(flag-stand-open-close): a skeletal stand still hidden (its pose not checked) is never given a clip.
        self.run_lua(self.rows(), self.LAYOUT, models=self.stand_anim_model(), stands='{stand(1,1)}',
                     flag_stands=self.STAND_ROWS, flags='{flag_actor(1,false)}', ticks=8, clock_step=0.3,
                     pose='scattered')
        c = self.drawn_stand(1)
        self.assertFalse(c.visible)
        self.assertIsNone(c.anims)
        # Nor is a stand whose flag can't be read (none found yet, or its state unreadable): it is not "taken".
        self.run_lua(self.rows(), self.LAYOUT, models=self.stand_anim_model(), stands='{stand(1,1)}',
                     flag_stands=self.STAND_ROWS, flags='{}', ticks=8, clock_step=0.3)
        self.assertTrue(self.drawn_stand(1).visible)
        self.assertIsNone(self.drawn_stand(1).anims)

    def test_a_pack_without_clips_or_a_missing_clip_leaves_the_stand_still(self):
        # FIX(flag-stand-open-close): TA-BASE .002 (no animation) never reads a flag; a clip that can't be found
        # is reported once and that stand stays still.
        self.run_lua(self.rows(), self.LAYOUT, models=self.stand_anim_model(events=False), stands='{stand(1,1)}',
                     flag_stands=self.STAND_ROWS, flags='{flag_actor(1,false)}', ticks=8, clock_step=0.3)
        self.assertIsNone(self.lua.globals().FLAG_READS)
        self.assertIsNone(self.drawn_stand(1).anims)
        log, _ = self.run_lua(self.rows(), self.LAYOUT, models=self.stand_anim_model(open_asset='Missing_Open'),
                              stands='{stand(1,1)}', flag_stands=self.STAND_ROWS, flags='{flag_actor(1,false)}',
                              ticks=8, clock_step=0.3)
        lines = list(log.values())
        self.assertEqual([line for line in lines if line.startswith('ASSET_PACK_FLAG_STAND_STILL|')],
                         ['ASSET_PACK_FLAG_STAND_STILL|team=1|reason=clip_missing|event=flag_taken'])
        self.assertIsNone(self.drawn_stand(1).anims)

    def test_the_stand_player_only_reads_the_flags(self):
        # FIX(flag-stand-open-close): read only. The flags' state, icons, capture and the flag fixes are untouched:
        # the player calls nothing on a flag but GetWorld, GetHeldBy and reads r_TeamId.
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        body = source[source.index(' local function stand_motion('):source.index(' local function tick(gs,pc)')]
        self.assertEqual(set(re.findall(r'\bflag[:.](\w+)', body)), {'GetWorld', 'GetHeldBy', 'r_TeamId'})
        self.assertNotRegex(body, r'\bflag\.\w+\s*=[^=]|info\.\w+\s*=[^=]')
        self.assertNotRegex(body, r'SetCollision|SetVisibility|OnFlag|Marker|Icon')

    def test_the_stand_search_runs_at_most_once_a_second(self):
        # FIX(flag-stand-search-limit) T3BackEndServer#881: a map whose mode has no stands searches once a second,
        # not on every tick, and a stand whose model can't be drawn is tried a bounded number of times a world.
        self.run_lua(self.rows(), self.LAYOUT, models=self.STAND_MODEL, flag_stands=self.STAND_ROWS, ticks=10,
                     clock_step=0.25)
        self.assertEqual(self.lua.globals().STAND_SEARCHES, 3)  # at 0, 1.0 and 2.0 s of 2.25
        missing = self.STAND_MODEL.replace('SM_DS.SM_DS', 'Missing.Missing').replace('SM_BE.SM_BE', 'Missing.Missing')
        self.run_lua(self.rows(), self.LAYOUT, models=missing, stands='{stand(1,1)}', flag_stands=self.STAND_ROWS,
                     ticks=20, clock_step=1.5)
        self.assertEqual(self.lua.globals().STAND_LOADS, 3)

    def test_a_stand_stays_as_it_is_without_rows_model_or_its_stand(self):
        # FIX(flag-stand-pack-model): no rows (an older map), no model (no installed pack) or no local stand yet.
        for name, options in {'no rows': dict(models=self.STAND_MODEL),
                              'no model': dict(flag_stands=self.STAND_ROWS),
                              'no stand': dict(models=self.STAND_MODEL, flag_stands=self.STAND_ROWS, stands='{}')}.items():
            with self.subTest(name):
                options.setdefault('stands', '{stand(1,1),stand(2,2)}')
                log, _ = self.run_lua(self.rows(), self.LAYOUT, **options)
                stands = self.lua.globals().STANDS
                lines = list(log.values())
                self.assertFalse([line for line in lines if line.startswith(('RUNTIME_ERROR', 'ASSET_PACK_MODEL|id=s',
                                                                             'ASSET_PACK_FLAG_STAND_ERROR'))], lines)
                for index in range(1, len(stands) + 1):
                    self.assertEqual(len(stands[index].added), 0)

    def test_the_maps_stand_rows_reach_client_lua(self):
        # FIX(flag-stand-pack-model): the export's editor_layout flag_stands become the row client.lua draws from.
        source = (ROOT / 'client_entry.py').read_text(encoding='utf-8')
        self.assertIn("if type(layout.flag_stands)=='table' then row.asset_pack_flag_stands=layout.flag_stands end",
                      source)

    def test_a_stand_that_cannot_be_drawn_never_stops_the_match(self):
        # FIX(flag-stand-pack-model): a broken stand is reported once; the pack runtime and its collision go on.
        log, generators = self.run_lua(self.rows(), self.LAYOUT, models=self.STAND_MODEL,
                                          stands='{setmetatable({TeamNum=1},{__index=function() error("broken") end})}',
                                          flag_stands=self.STAND_ROWS)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        self.assertEqual(sum(line.startswith('ASSET_PACK_FLAG_STAND_ERROR|') for line in lines), 1)
        self.assertEqual(len(generators[1].added), 17)

    def test_the_generator_gets_the_hosts_shapes(self):
        log, generators = self.run_lua(self.rows(), self.LAYOUT)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        self.assertIn('ASSET_PACK_CLIENT_READY|map=B|placements=1', lines)
        self.assertEqual(sum(line.startswith('ASSET_PACK_PLACEMENT|id=g1') for line in lines), 1)
        generator = generators[1]
        self.assertEqual(len(generator.added), 17)  # a movement and a weapon copy per shape, and the explosion box
        self.assertEqual((generator.retail.enabled, generator.hitbox.enabled), (0, 0))
        # The same world shapes the shared module gives the host for this placement and anchor.
        lua = LuaRuntime(unpack_returned_tuples=True)
        module = lua.execute(SHAPES.read_text(encoding='utf-8'))
        expected, _ = module.placement_shapes(lua.execute('return ' + self.rows()), 'generator',
                                              lua.execute('return ' + PLACEMENT), lua.execute('return {1000.5,2000,300}'))
        for index in range(1, 9):
            want = expected[index].location
            for made in (generator.added[2 * index - 1], generator.added[2 * index]):
                at = made.transform.Translation
                self.assertEqual((at.X, at.Y, at.Z), (want.X, want.Y, want.Z))

    def test_one_object_without_a_hit_box_stays_retail_and_the_rest_still_builds(self):
        # Guard for asset-pack-object-fallback (T3BackEndServer#903): no RUNTIME_ERROR, the generator keeps its
        # retail collision and look, and the client logs the fallback as the host does.
        broken = ('{(function() local g=generator(1,1000,2000,250); g.hitbox.enabled=0; g.hitbox.base_object=0;'
                  ' return g end)()}')
        log, generators = self.run_lua(self.rows(), self.LAYOUT, generators=broken)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        self.assertIn('ASSET_PACK_COLLISION_FALLBACK|id=g1|kind=generator|reason=retail_weapon_receiver', lines)
        self.assertFalse([line for line in lines if line.startswith('ASSET_PACK_PLACEMENT|id=g1')])
        generator = generators[1]
        self.assertEqual((len(generator.added), generator.retail.enabled), (0, 3))
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertNotIn("'collision_failed='", source)

    def test_a_retail_anchor_away_from_the_source_no_longer_stops_the_game(self):
        # asset-pack-two-poses (T3BackEndServer#875): the anchor may be the T3 prop's corrected place. An actor that is
        # neither at its source nor at that place stays retail on this Starter (no pack at a moved actor), logged.
        log, generators = self.run_lua(self.rows(), self.LAYOUT.replace('{1000.5,2000,300}', '{1100,2000,300}'))
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        self.assertIn('ASSET_PACK_HOST_RETAIL|id=g1|kind=generator|pose=unknown', lines)
        self.assertEqual((len(generators[1].added), generators[1].retail.enabled), (0, 3))

    def test_the_host_fell_back_so_this_starter_draws_no_pack_at_the_moved_actor(self):
        # Guard for asset-pack-host-retail (T3BackEndServer#875): the host could not build the pack and moved the
        # generator to its retail pose (anchor); the Starter builds no pack collision and no model there.
        layout = self.LAYOUT.replace('{1000.5,2000,300}', '{1300,2000,300}')
        log, generators = self.run_lua(self.rows(), layout, models=self.GENERATOR_MODEL,
                                       generators='{generator(1,1300,2000,300)}')
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        self.assertEqual(sum(line == 'ASSET_PACK_HOST_RETAIL|id=g1|kind=generator|pose=retail' for line in lines), 1)
        self.assertFalse([line for line in lines if line.startswith('ASSET_PACK_PLACEMENT|id=g1')])
        self.assertEqual((len(generators[1].added), generators[1].retail.enabled), (0, 3))
        self.assertTrue(generators[1].retail.visible)  # the model is announced and loads, but is not drawn here
        self.assertFalse([line for line in lines if line.startswith('ASSET_PACK_MODEL|id=g1')])

    def test_a_pack_backed_actor_at_its_source_is_built_though_its_anchor_is_elsewhere(self):
        # asset-pack-host-retail: a T2 generator's anchor carries its setback; the host stood it at its source.
        layout = self.LAYOUT.replace('{1000.5,2000,300}', '{1300,2000,300}')
        log, generators = self.run_lua(self.rows(), layout, generators='{generator(1,1000,2000,300)}')
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        self.assertEqual(sum(line.startswith('ASSET_PACK_PLACEMENT|id=g1') for line in lines), 1)
        self.assertEqual(len(generators[1].added), 17)

    def test_a_pack_map_without_pack_placements_stops_the_game(self):
        # The host's rule (pack_placements): a pack map must place a role its packs carry.
        log, generators = self.run_lua(self.rows(), '{{id="r1",role="radar",team=1,anchor_position_cm={0,0,0}}}')
        lines = list(log.values())
        self.assertTrue(any(line.startswith('RUNTIME_ERROR|asset_pack_') and 'no_pack_placements' in line
                            for line in lines), lines)
        self.assertEqual(len(generators[1].added), 0)

    def test_a_generator_placement_without_source_transform_stops_the_game(self):
        log, _ = self.run_lua(self.rows(), self.LAYOUT.replace('source_transform=' + PLACEMENT, ''))
        self.assertTrue(any('placement_invalid=g1 source_transform' in line for line in log.values()))

    def test_a_pack_map_without_its_layout_stops_the_game(self):
        log, _ = self.run_lua(self.rows(), 'nil')
        self.assertTrue(any(line.startswith('RUNTIME_ERROR|asset_pack_') for line in log.values()))

    def test_an_unmatched_generator_stops_the_game(self):
        log, _ = self.run_lua(self.rows(), self.LAYOUT, generators='{generator(2,1000,2000,250)}')
        self.assertTrue(any('generator_unmatched' in line for line in log.values()))

    def test_a_map_without_packs_is_untouched(self):
        log, generators = self.run_lua('nil', 'nil')
        self.assertEqual(list(log.values()), [])
        self.assertEqual(len(generators[1].added), 0)

    GENERATOR_MODEL = '{generator={mesh="/Game/Community/AssetPacks/TA/BASE/SM_G.SM_G",kind="static",pack="TA-BASE",version="v"}}'

    def test_the_model_draws_only_when_announced_and_retail_is_hidden(self):
        models = self.GENERATOR_MODEL
        log, generators = self.run_lua(self.rows(), self.LAYOUT, models=models)
        generator = generators[1]
        self.assertEqual(len(generator.added), 18)  # 16 copies, the explosion box, the model
        self.assertEqual(generator.added[18].mesh.path, '/Game/Community/AssetPacks/TA/BASE/SM_G.SM_G')
        self.assertFalse(generator.retail.visible)
        self.assertTrue(any(line.startswith('ASSET_PACK_MODEL|id=g1') for line in log.values()))
        log, generators = self.run_lua(self.rows(), self.LAYOUT)
        self.assertEqual(len(generators[1].added), 17)
        self.assertTrue(generators[1].retail.visible)

    def test_the_shapes_block_like_the_mesh_and_take_hits_like_the_hit_box_on_the_real_generator(self):
        # The second Blueshift match (Dec 19) copied the retail weapon hit box, which ignores the Pawn.
        log, generators = self.run_lua(self.rows(), self.LAYOUT, generators='{real_generator(1,1000,2000,250)}')
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        generator = generators[1]
        self.assertEqual(len(generator.added), 16)  # no explosion box: the root BoxCollision is the receiver
        movement = [shape for shape in generator.added.values() if shape.object == 0]
        weapon = [shape for shape in generator.added.values() if shape.object == 16]
        self.assertEqual((len(movement), len(weapon)), (8, 8))
        for shape in movement:
            self.assertEqual((shape.enabled, shape.responses[2], shape.responses[1], shape.responses[23]), (3, 2, 2, 2))
        # The third Blueshift match: hitscan hits need the retail weapon hit box's settings on each TA shape.
        for shape in weapon:
            self.assertEqual((shape.enabled, shape.responses[2]), (1, 0))
            # The hit box's responses, except channel 15: one explosion receiver answers it
            # (T3BackEndServer asset-pack-explosion-receiver).
            self.assertEqual(''.join(str(shape.responses[c]) for c in range(32)), '00002000022222100002201200222222')
        # FIX(asset-pack-retail-root-receiver) guard: no added part answers explosions; the generator's root
        # BoxCollision does, alone, QueryOnly, for channel 15 only. The mesh is off; the volume keeps its overlap.
        self.assertEqual([shape for shape in generator.added.values() if shape.responses[15] == 2], [])
        parts = {part.kind: part for part in generator.parts.values()}
        root = parts['BoxCollision']
        self.assertEqual((root.enabled, ''.join(str(root.GetCollisionResponseToChannel(root, c)) for c in range(32))),
                         (1, '0' * 15 + '2' + '0' * 16))
        self.assertEqual(parts['ActorMesh'].enabled, 0)
        volume = parts['GenerDefenderVolume']
        self.assertEqual(volume.enabled, 1)
        self.assertEqual(''.join(str(volume.GetCollisionResponseToChannel(volume, c)) for c in range(32)),
                         '00100000000000000000000000000000')

    def test_the_explosion_box_is_one_the_blast_can_find(self):
        # FIX(asset-pack-findable-receiver) guard (T3BackEndServer #945): a generator with no findable retail part
        # (a WorldStatic mesh and its weapon hit box only) gets the one explosion box, WorldDynamic, QueryOnly,
        # Blocking channel 15 alone, as the host builds it. A WorldStatic part took no splash on test .005 and .006.
        log, generators = self.run_lua(self.rows(), self.LAYOUT)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        generator = generators[1]
        self.assertEqual(len(generator.added), 17)  # 16 copies, then the explosion box
        receivers = [shape for shape in generator.added.values() if shape.responses[15] == 2]
        self.assertEqual(len(receivers), 1)
        box = receivers[0]
        self.assertEqual((box.object, box.enabled), (1, 1))
        self.assertEqual(''.join(str(box.responses[c]) for c in range(32)), '0' * 15 + '2' + '0' * 16)

    def test_the_skeletal_generator_model_draws_and_hides_retail(self):
        models = '{generator={mesh="/Game/Community/AssetPacks/TA/BASE/SK_G.SK_G",kind="skeletal",pack="TA-BASE",version="v"}}'
        log, generators = self.run_lua(self.rows(), self.LAYOUT, models=models)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith(('RUNTIME_ERROR', 'ASSET_PACK_MODEL_RETAIL'))], lines)
        generator = generators[1]
        self.assertEqual(len(generator.added), 18)
        model = generator.added[18]
        self.assertEqual((model.kind, model.mesh.path, model.enabled),
                         ('/Script/Engine.SkeletalMeshComponent', '/Game/Community/AssetPacks/TA/BASE/SK_G.SK_G', 0))
        self.assertFalse(generator.retail.visible)
        self.assertIn('ASSET_PACK_MODEL|id=g1|role=generator|pack=TA-BASE|version=v', lines)

    # FIX(objective-overlay-kept) guards (#780): the pack model hides the retail parts but keeps the game's overlay,
    # lifted above the model, for static and skeletal models alike.
    def test_the_game_overlay_stays_and_sits_above_a_static_model(self):
        models = '{generator={mesh="/Game/Community/AssetPacks/TA/BASE/SM_G.SM_G",kind="static",pack="TA-BASE",version="v"}}'
        log, generators = self.run_lua(self.rows(), self.LAYOUT, models=models, overlay=True)
        generator = generators[1]
        self.assertFalse(generator.retail.visible)  # the retail model and hit box are still hidden
        self.assertFalse(generator.hitbox.visible)
        self.assertTrue(generator.overlay.visible)
        model = generator.added[18].transform.Translation
        self.assertEqual(generator.overlay.at.Z, model.Z + 400 + 50)
        self.assertEqual((generator.overlay.at.X, generator.overlay.at.Y), (1007, 1997))  # X and Y as they were
        self.assertIn('ASSET_PACK_OBJECTIVE_OVERLAY|role=generator|kept=1', list(log.values()))

    def check_overlay_class(self, failure):
        for kind in ('static', 'skeletal'):
            with self.subTest(kind=kind):
                models = ('{generator={mesh="/Game/Community/AssetPacks/TA/BASE/G.G",kind="' + kind +
                          '",pack="TA-BASE",version="v"}}')
                generators = '''{(function()
                    local g=generator(1,1000,2000,250)
                    local part=g.overlay
                    local original=part.GetClass
                    function part:GetClass()
                        self.reads=(self.reads or 0)+1
                        ''' + failure + '''
                    end
                    function part:SetVisibility(v) self.changed=true;self.visible=v end
                    return g
                end)()}'''
                log, actors = self.run_lua(self.rows(), self.LAYOUT, models=models, generators=generators,
                                           overlay=True, ticks=10)
                actor, lines = actors[1], list(log.values())
                self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
                self.assertEqual(sum(line.startswith('ASSET_PACK_PLACEMENT|id=g1|kind=generator|') for line in lines), 1)
                self.assertTrue(actor.overlay.visible, lines)
                self.assertFalse(actor.overlay.changed)
                yield actor, lines

    def test_transient_class_read_keeps_the_objective_overlay_visible(self):
        for actor, lines in self.check_overlay_class("if self.reads==1 then error('busy') end return original(self)"):
            self.assertFalse(actor.retail.visible or actor.hitbox.visible)
            self.assertEqual(actor.overlay.at.Z, actor.added[18].transform.Translation.Z + 450)
            self.assertIn('ASSET_PACK_OBJECTIVE_OVERLAY|role=generator|kept=1', lines)

    def test_unknown_overlay_class_keeps_the_retail_look(self):
        for actor, lines in self.check_overlay_class('return nil'):
            self.assertTrue(actor.retail.visible and actor.hitbox.visible)
            self.assertEqual(actor.overlay.at.Z, 370)
            self.assertTrue(actor.added[18].destroyed)
            self.assertTrue(any('ASSET_PACK_MODEL_RETAIL|' in line for line in lines), lines)
            self.assertFalse(any('kept=1' in line for line in lines), lines)

    def test_the_game_overlay_stays_and_sits_above_a_skeletal_model(self):
        models = '{generator={mesh="/Game/Community/AssetPacks/TA/BASE/SK_G.SK_G",kind="skeletal",pack="TA-BASE",version="v"}}'
        log, generators = self.run_lua(self.rows(), self.LAYOUT, models=models, overlay=True)
        generator = generators[1]
        self.assertFalse(generator.retail.visible)
        self.assertTrue(generator.overlay.visible)
        self.assertEqual(generator.overlay.at.Z, generator.added[18].transform.Translation.Z + 450)
        self.assertIn('ASSET_PACK_OBJECTIVE_OVERLAY|role=generator|kept=1', list(log.values()))

    def test_an_overlay_that_cannot_be_lifted_stays_at_its_retail_spot(self):
        # DeadManWalking, Dec 25: ours is never drawn on these roles, so a bar in the wrong place beats none.
        models = '{generator={mesh="/Game/Community/AssetPacks/TA/BASE/SM_G.SM_G",kind="static",pack="TA-BASE",version="v"}}'
        log, generators = self.run_lua(self.rows(), self.LAYOUT, models=models, overlay=True, bounds='bad')
        self.assertTrue(generators[1].overlay.visible)
        self.assertEqual(generators[1].overlay.at.Z, 250 + 120)
        self.assertFalse(generators[1].retail.visible)
        lines = [l for l in log.values() if l.startswith('ASSET_PACK_OBJECTIVE_OVERLAY')]
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith('ASSET_PACK_OBJECTIVE_OVERLAY|role=generator|kept=0|reason='), lines)

    def test_bounds_with_no_height_or_no_end_leave_the_overlay_at_its_retail_spot(self):
        models = '{generator={mesh="/Game/Community/AssetPacks/TA/BASE/SM_G.SM_G",kind="static",pack="TA-BASE",version="v"}}'
        for bounds in ('flat', 'inf'):
            with self.subTest(bounds=bounds):
                log, generators = self.run_lua(self.rows(), self.LAYOUT, models=models, overlay=True, bounds=bounds)
                self.assertTrue(generators[1].overlay.visible)
                self.assertEqual(generators[1].overlay.at.Z, 250 + 120)
                self.assertTrue(any(l.startswith('ASSET_PACK_OBJECTIVE_OVERLAY|role=generator|kept=0|reason=')
                                    for l in log.values()))

    def test_a_skeletal_model_that_fails_its_pose_leaves_the_overlay_where_it_was(self):
        models = '{generator={mesh="/Game/Community/AssetPacks/TA/BASE/SK_G.SK_G",kind="skeletal",pack="TA-BASE",version="v"}}'
        log, generators = self.run_lua(self.rows(), self.LAYOUT, models=models, overlay=True, pose='scattered', ticks=50)
        self.assertTrue(any(l.startswith('ASSET_PACK_MODEL_RETAIL|') for l in log.values()))
        self.assertTrue(generators[1].overlay.visible)
        self.assertEqual(generators[1].overlay.at.Z, 250 + 120)

    def test_no_model_leaves_the_overlay_untouched(self):
        log, generators = self.run_lua(self.rows(), self.LAYOUT, overlay=True)
        self.assertTrue(generators[1].overlay.visible)
        self.assertEqual(generators[1].overlay.at.Z, 250 + 120)
        self.assertFalse([l for l in log.values() if l.startswith('ASSET_PACK_OBJECTIVE_OVERLAY')])

    def test_optional_generator_load_exception_keeps_retail_and_collision(self):
        models = '{generator={mesh="/Game/Community/AssetPacks/TA/BASE/SK_G.SK_G",kind="skeletal",pack="TA-BASE"}}'
        for hook, match in (('ON_ASSET_LOAD', 'SK_G'), ('ON_CLASS_LOAD', 'SkeletalMeshComponent')):
            with self.subTest(hook=hook):
                steps = ("{[1]=function() " + hook + "=function(path) "
                         "if path:find('" + match + "',1,true) then error('community_asset_registry_required') end "
                         "end end}")
                logs, actors = self.run_lua(self.rows(), self.LAYOUT, models=models, steps=steps)
                lines = list(logs.values())
                self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
                self.assertEqual(sum(line.startswith('ASSET_PACK_MODEL_RETAIL|') for line in lines), 1, lines)
                self.assertTrue(actors[1].retail.visible)
                self.assertEqual(len(actors[1].added), 17)

    def test_a_model_that_fails_keeps_the_retail_look_and_the_collision(self):
        models = '{generator={mesh="/Game/Community/AssetPacks/TA/BASE/SK_Missing.SK_Missing",kind="skeletal",pack="TA-BASE",version="v"}}'
        log, generators = self.run_lua(self.rows(), self.LAYOUT, models=models)
        lines = list(log.values())
        self.assertTrue(any(line.startswith('ASSET_PACK_MODEL_RETAIL|pack=TA-BASE') for line in lines), lines)
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')])
        self.assertEqual(len(generators[1].added), 17)
        self.assertTrue(generators[1].retail.visible)

    def test_client_template_wires_the_runtime(self):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn('shapes_path=@@ASSET_PACK_SHAPES@@', source)
        self.assertIn('assetPacks.check()', source)
        self.assertIn(' assetPacks.tick(gs,pc)\n', source)  # the controller too, for the objective bars (#692)
        entry = (ROOT / 'client_entry.py').read_text(encoding='utf-8')
        self.assertIn("template.replace('@@ASSET_PACK_SHAPES@@'", entry)
        self.assertIn("failure.startswith('RUNTIME_ERROR|asset_pack_')", entry)


class OptInOnlyTest(unittest.TestCase):
    def test_maps_without_asset_packs_get_no_packs(self):
        self.assertFalse(apc.DEFAULT_FROM_SOURCE_GAME)
        self.assertEqual(apc.resolve(None, (), 'ascend'), ())
        self.assertEqual(apc.requested('return {sound_set="TA"}'), ((), None))


class VehicleStationRowsTest(unittest.TestCase):
    """T3BackEndServer#865: the client builds the same rows as the host for TA's vehicle station."""

    def test_the_station_rows_are_its_boxes_without_the_cylinder(self):
        document = json.loads(DATA)
        station = json.loads(json.dumps(document['roles']['generator']))
        station['gameplay'] = {'collision': [
            {'kind': 'box', 'centre': [4.0611, 1.8511, 6.8567], 'rotation': [0, 180, 90],
             'half_extent': [50.5449, 6.3878, 54.1376], 'source': 'PHYS_Station.RB_BodySetup_0.AggGeom.BoxElems[0]'},
            {'kind': 'cylinder', 'centre': [0, 0, 10], 'radius': 60, 'half_height': 5, 'rotation': [0, 0, 0],
             'source': 'Default__TrVehicleStation.CollisionCylinder'}]}
        document['roles']['vehicle_station'] = station
        rows = apc.runtime_rows([('TA-BASE', VERSION, SHA, document)], UNITS)
        self.assertEqual([row['kind'] for row in rows['roles']['vehicle_station']['shapes']], ['box'])
        # A role with a retail actor still stays retail when it holds a cylinder.
        document['roles']['generator']['gameplay']['collision'].append(station['gameplay']['collision'][1])
        self.assertIn('generator', apc.runtime_rows([('TA-BASE', VERSION, SHA, document)], UNITS)['retail'])


class SceneryAnimationTest(unittest.TestCase):
    """#638 (T3BackEndServer#889): the scenery row carries what vehicle_anim.lua plays, or nothing."""

    def entry(self):
        folder = '/Game/Community/AssetPacks/TA/BASE/VehicleStation'
        pose = [[0.0, 0.0, 0.0], [0.0, 0.0, 40.0]]
        return {'gameplay': {'collision': [
                    {'kind': 'cylinder', 'centre': [0, 0, 10], 'radius': 60, 'half_height': 5, 'rotation': [0, 0, 0]}]},
                'model': {'animation': {
                    'bones': ['Root', 'Arm'],
                    'sequences': [{'name': name, 'asset': f'{folder}/A_STN_Vehicle_{name}', 'length': 0.7,
                                   'poses': {'first': pose}} for name in ('IdleClosed', 'Deploy', 'Collapse')],
                    'states': {'rest': 'IdleClosed'},
                    'triggers': [{'event': 'use_enter', 'play': 'Deploy'}, {'event': 'use_leave', 'play': 'Collapse'}]}}}

    def test_the_station_row_carries_its_rest_pose_triggers_and_touch_cylinder(self):
        # FIX(asset-pack-scenery-animation) guard (#638).
        spec = apc._scenery_animation(self.entry())
        self.assertEqual((spec['rest'], spec['rest_pose'][1]), ('IdleClosed', [0.0, 0.0, 40.0]))
        self.assertEqual(spec['use'], {'centre': [0, 0, 10], 'radius': 60, 'half_height': 5})
        self.assertEqual([row['event'] for row in spec['triggers']], ['use_enter', 'use_leave'])
        self.assertEqual(spec['spins'], [])

    def test_a_broken_animation_is_left_out(self):
        entry = self.entry()
        entry['model']['animation']['states']['rest'] = 'Missing'
        self.assertIsNone(apc._scenery_animation(entry))
        entry = self.entry()
        entry['gameplay']['collision'] = []
        self.assertIsNone(apc._scenery_animation(entry))

    def test_flipbooks_and_threads_reach_the_player_only_when_the_pack_carries_them(self):
        # FIX(asset-pack-flipbooks) guard (T3BackEndServer#1070).
        entry = self.entry()
        folder = '/Game/Community/AssetPacks/TA/BASE/VehicleStation'
        entry['model']['mesh'] = folder + '/SK_STN_Vehicle'
        entry['model']['materials'] = [{'slot': 1, 'ifl': {
            'fps': 30, 'total_ticks': 5, 'parameter': ['DiffuseColor:T_x', 'EmissiveColor:T_x'],
            'unique_frames': [{'texture': 'a', 'asset': folder + '/T_a'}, {'texture': 'b', 'asset': folder + '/T_b'}],
            'frames': [{'texture': 'a', 'duration_frames': 3}, {'texture': 'b', 'duration_frames': 2}]}}]
        rows = {row['name']: row for row in entry['model']['animation']['sequences']}
        rows['Deploy'].update(flipbooks={'slots': [1], 'start': 0.25},
                              thread={'name': 'activate', 'priority': 1, 'blend': False})
        for name in ('IdleClosed', 'Collapse'):
            rows[name]['thread'] = {'name': 'power', 'priority': 1, 'blend': False}
        spec = apc._scenery_animation(entry)
        self.assertEqual(spec['flipbooks'], [{'slot': 1, 'parameters': ['DiffuseColor:T_x', 'EmissiveColor:T_x'],
                                              'textures': [folder + '/T_a', folder + '/T_b'],
                                              'ends': [0.1, 5 / 30], 'frames': [1, 2], 'total': 5 / 30}])
        played = {row['name']: row for row in spec['sequences']}
        self.assertEqual(played['Deploy']['flipbooks'], {'slots': [1], 'start': 0.25})
        self.assertEqual(played['IdleClosed']['thread'], {'name': 'power', 'priority': 1, 'blend': False})
        plain = apc._scenery_animation(self.entry())
        self.assertNotIn('flipbooks', plain)
        self.assertFalse(any('thread' in row for row in plain['sequences']))
        entry['model']['materials'][0]['ifl']['total_ticks'] = 9
        kept = apc._scenery_animation(entry)
        self.assertEqual(kept['rest'], 'IdleClosed')
        self.assertNotIn('flipbooks', kept)
        self.assertEqual({row['name']: row for row in kept['sequences']}['Deploy']['thread']['name'], 'activate')
        # A list too long to time, or a priority float, never reaches the player; the rest does.
        entry['model']['materials'][0]['ifl'].update(total_ticks=10 ** 400 + 2)
        entry['model']['materials'][0]['ifl']['frames'][0]['duration_frames'] = 10 ** 400
        rows['Deploy']['thread']['priority'] = 1.5
        kept = apc._scenery_animation(entry)
        self.assertNotIn('flipbooks', kept)
        self.assertNotIn('thread', {row['name']: row for row in kept['sequences']}['Deploy'])
        apc.lua_value(kept)

    def test_parts_reach_the_player_only_when_the_pack_carries_them(self):
        # FIX(asset-pack-part-visibility) guard (T3BackEndServer#1086).
        entry = self.entry()
        self.assertNotIn('parts', apc._scenery_animation(entry))
        model = entry['model']
        model['default_visibility'] = [{'object': 27, 'name': 'Screen', 'vis': 0.0, 'bone': 'Arm'},
                                       {'object': 3, 'name': 'PadInner', 'vis': 1.0, 'bone': 'Gone'}]
        row = model['animation']['sequences'][0]
        row.update(frames=2, cyclic=True, visibility={'source': 'x', 'keyframes': 2, 'cyclic': True, 'parts': [
            {'object': 27, 'name': 'Screen', 'default': 0.0, 'bone': 'Arm', 'vis': [0, 1]}]})
        spec = apc._scenery_animation(entry)
        self.assertEqual(spec['parts'], [{'object': 27, 'bone': 'Arm', 'vis': 0.0}])
        self.assertEqual(spec['visibility_cutoff'], 0.0)
        played = next(item for item in spec['sequences'] if item['name'] == row['name'])
        self.assertEqual(played['visibility'], {'cyclic': True, 'keyframes': 2,
                                                'parts': [{'object': 27, 'vis': [0.0, 1.0]}]})

    def test_a_looping_rest_reaches_the_player_only_when_the_pack_says_so(self):
        # FIX(asset-pack-scenery-loop) guard (T3BackEndServer#1083).
        entry = self.entry()
        self.assertNotIn('loop', apc._scenery_animation(entry))
        entry['model']['animation']['states']['loop'] = True
        self.assertIs(apc._scenery_animation(entry)['loop'], True)
        entry['model']['animation']['states']['loop'] = 'yes'
        self.assertNotIn('loop', apc._scenery_animation(entry))

    def test_a_reverse_row_reaches_the_player_only_when_the_pack_carries_it(self):
        # FIX(asset-pack-trigger-reverse) guard (T3BackEndServer#1070).
        entry = self.entry()
        entry['model']['animation']['triggers'][1].update(play='Deploy', direction='reverse', resume=True)
        spec = apc._scenery_animation(entry)
        self.assertEqual(spec['triggers'], [{'event': 'use_enter', 'play': 'Deploy'},
                                            {'event': 'use_leave', 'play': 'Deploy', 'direction': 'reverse',
                                             'resume': True}])
        for change in ({'direction': 'backward'}, {'resume': 'yes'}):
            broken = self.entry()
            broken['model']['animation']['triggers'][1].update(change)
            with self.subTest(change=change):
                self.assertIsNone(apc._scenery_animation(broken))

    def test_a_hold_reaches_the_player_only_when_the_pack_carries_it(self):
        # FIX(asset-pack-hold) guard (T3BackEndServer#1096).
        entry = self.entry()
        spec = apc._scenery_animation(entry)
        self.assertNotIn('rest_hold', spec)
        self.assertFalse(any('hold' in row for row in spec['triggers']))
        animation = entry['model']['animation']
        animation['triggers'][0]['hold'] = {'at': 'random', 'seconds': 0.1, 'source': 'x'}
        animation['states']['hold'] = {'at': 'first', 'source': 'x'}
        spec = apc._scenery_animation(entry)
        self.assertEqual(spec['triggers'][0]['hold'], {'at': 'random', 'seconds': 0.1})
        self.assertEqual(spec['rest_hold'], 'first')
        broken = self.entry()
        broken['model']['animation']['triggers'][0]['hold'] = {'at': 'random', 'seconds': 0}
        self.assertIsNone(apc._scenery_animation(broken))
        broken = self.entry()
        broken['model']['animation']['states']['hold'] = 'first'
        self.assertNotIn('rest_hold', apc._scenery_animation(broken))


    def test_a_delay_reaches_the_player_only_when_the_pack_carries_it(self):
        # FIX(asset-pack-trigger-delay) guard (T3BackEndServer#1330).
        entry = self.entry()
        before = apc._scenery_animation(entry)
        self.assertFalse(any('delay' in row for row in before['triggers']))
        for delay in (0.533334, 5, 60):
            entry = self.entry()
            entry['model']['animation']['triggers'][0]['delay'] = delay
            spec = apc._scenery_animation(entry)
            self.assertEqual(spec['triggers'][0]['delay'], delay)
            spec['triggers'][0].pop('delay')
            self.assertEqual(spec, before)
        for bad in (0, -1, 61, True, '5', None, float('nan'), float('inf')):
            broken = self.entry()
            broken['model']['animation']['triggers'][0]['delay'] = bad
            self.assertIsNone(apc._scenery_animation(broken), bad)

class CylinderContractTest(unittest.TestCase):
    """T3FrontEndClient#616 and #620 (T3BackEndServer#859, #866): the client's contract copy carries cylinders."""

    def document(self, *shapes):
        document = json.loads(DATA)
        station = json.loads(json.dumps(document['roles']['generator']))
        station['gameplay']['collision'] = list(shapes)
        document['roles']['vehicle_station'] = station
        return document

    CYLINDER = {'kind': 'cylinder', 'centre': [0, 0, 10], 'radius': 60, 'half_height': 5, 'rotation': [0, 0, 0],
                'source': 'Default__TrVehicleStation.CollisionCylinder'}

    def test_a_cylinder_is_a_contract_shape_that_no_runtime_builds_yet(self):
        self.assertIn('cylinder', apc.SHAPE_KINDS)
        self.assertNotIn('cylinder', apc.RUNTIME_SHAPE_KINDS)
        self.assertEqual(apc.NO_RETAIL_ROLES, frozenset({'vehicle_station', 'vehicle_pad'}))

    def test_a_station_of_only_a_cylinder_builds_nothing(self):
        rows = apc.runtime_rows([('TA-BASE', VERSION, SHA, self.document(self.CYLINDER))], UNITS)
        self.assertNotIn('vehicle_station', rows['roles'])

    def test_the_shared_fixture_keeps_tas_bone_names(self):
        bones = {shape.get('bone') for shape in json.loads(DATA)['roles']['generator']['gameplay']['collision']}
        self.assertIn('back', bones)
        self.assertNotIn('Back', bones)


class PlainActorClientTest(unittest.TestCase):
    """T3BackEndServer#865: this client builds its own plain actors for TA's station and pad, as the host does."""
    run_lua = ClientLuaTest.run_lua

    def station_rows(self):
        document = json.loads(DATA)
        station = json.loads(json.dumps(document['roles']['generator']))
        station['gameplay']['collision'] = station['gameplay']['collision'][:2]
        document['roles'].update(vehicle_station=station, vehicle_pad=json.loads(json.dumps(station)))
        return apc.lua_value(apc.runtime_rows([('TA-BASE', VERSION, SHA, document)], UNITS))

    ACTORS = ('{{id="s1",role="vehicle_station",team=1,linked="p1",source_transform=' + PLACEMENT + '},'
              '{id="p1",role="vehicle_pad",team=1,linked="s1",source_transform=' + PLACEMENT + '}}')

    def test_the_station_and_pad_get_plain_actors_once_per_world(self):
        log, _ = self.run_lua(self.station_rows(), ClientLuaTest.LAYOUT, actors=self.ACTORS)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        self.assertIn('ASSET_PACK_CLIENT_READY|map=B|placements=3', lines)
        self.assertEqual(sum(line.startswith('ASSET_PACK_PLACEMENT|id=s1|kind=vehicle_station|shapes=4')
                             for line in lines), 1)  # two ticks, one actor
        self.assertIn('ASSET_PACK_ACTOR|id=p1|role=vehicle_pad|team=1|shapes=4|object=0|weapon_object=16', lines)

    def test_the_station_and_pad_draw_their_skeletal_models(self):
        # Guard for asset-pack-skeletal-models: the plain actors have no retail look, so without this they draw nothing.
        models = ('{vehicle_station={mesh="/Game/Community/AssetPacks/TA/BASE/VehicleStation/SK_STN_Vehicle.SK_STN_Vehicle",'
                  'kind="skeletal",pack="TA-BASE",version="v"},'
                  'vehicle_pad={mesh="/Game/Community/AssetPacks/TA/BASE/VehiclePad/SK_STN_VehicleSpawner.SK_STN_VehicleSpawner",'
                  'kind="skeletal",pack="TA-BASE",version="v"}}')
        log, _ = self.run_lua(self.station_rows(), ClientLuaTest.LAYOUT, actors=self.ACTORS, models=models)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith(('RUNTIME_ERROR', 'ASSET_PACK_MODEL_RETAIL'))], lines)
        self.assertIn('ASSET_PACK_MODEL|id=s1|role=vehicle_station|pack=TA-BASE|version=v', lines)
        self.assertIn('ASSET_PACK_MODEL|id=p1|role=vehicle_pad|pack=TA-BASE|version=v', lines)
        meshes = [line for line in lines if line.startswith('ASSET_PACK_MODEL|')]
        self.assertEqual(len(meshes), 2)  # two ticks, one model per actor

    MODELS = ('{vehicle_station={mesh="/Game/Community/AssetPacks/TA/BASE/VehicleStation/SK_STN_Vehicle.SK_STN_Vehicle",'
              'kind="skeletal",pack="TA-BASE",version="v"},'
              'vehicle_pad={mesh="/Game/Community/AssetPacks/TA/BASE/VehiclePad/SK_STN_VehicleSpawner.SK_STN_VehicleSpawner",'
              'kind="skeletal",pack="TA-BASE",version="v"},'
              'generator={mesh="/Game/Community/AssetPacks/TA/BASE/Generator/SK_STN_BaseGenerator.SK_STN_BaseGenerator",'
              'kind="skeletal",pack="TA-BASE",version="v"}}')

    def models_of(self):
        """The skeletal model component on each plain actor (the last one added)."""
        actors = self.lua.globals().spawned
        return [actors[i].added[len(actors[i].added)] for i in range(1, len(actors) + 1)]

    def test_stations_off_keep_tas_station_and_pad_drawn_and_solid(self):
        # Guard for vehicle-stations-off-keep-pads (#644): with "Enable vehicle stations" off the map carries no
        # gameplay.vehicles, and TA's station and pad still get their solid plain actors and draw their models.
        rows = apc.runtime_rows([('TA-BASE', VERSION, SHA, json.loads(DATA))], UNITS)
        self.assertNotIn('vehicles', rows)
        self.assertNotIn('vehicles=', self.station_rows())
        log, _ = self.run_lua(self.station_rows(), ClientLuaTest.LAYOUT, actors=self.ACTORS, models=self.MODELS)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith(('RUNTIME_ERROR', 'ASSET_PACK_MODEL_RETAIL'))], lines)
        for actor, role in (('s1', 'vehicle_station'), ('p1', 'vehicle_pad')):
            self.assertIn(f'ASSET_PACK_ACTOR|id={actor}|role={role}|team=1|shapes=4|object=0|weapon_object=16', lines)
            self.assertIn(f'ASSET_PACK_MODEL|id={actor}|role={role}|pack=TA-BASE|version=v', lines)

    def test_the_station_and_pad_actors_never_read_the_vehicle_setting(self):
        # Dependency guard for vehicle-stations-off-keep-pads (#644): placing the plain actors never tests
        # gameplay.vehicles, so turning stations off cannot hide or un-solid them.
        source = (Path(__file__).resolve().parent / 'runtime-fixes/asset_pack_shapes.lua').read_text(encoding='utf-8')
        for name in ('pack_actors', 'place_actor'):
            start = source.index(f'local function {name}(')
            body = source[start:source.index('\nend\n', start)]
            self.assertNotIn('vehicles', body, name)
        client = (Path(__file__).resolve().parent / 'lua/client.lua').read_text(encoding='utf-8')
        block = client[client.index("This client's own plain actors"):client.index('FIX(vehicle-stations-off-keep-pads)')]
        self.assertIn('module().place_actor(ue,row.asset_pack_gameplay,packActor)', block)
        self.assertLess(block.index('place_actor'), block.index('if row.asset_pack_gameplay.vehicles and vehicleScenery then'))

    def test_the_rebuilt_terminal_keeps_its_own_render_bounds(self):
        # Guard for ta-base-station-repin: TA-BASE 2026.12.21.002's terminal is cooked as TA drew it
        # (Tribes3MapTool#460), so its own bounds reach Y=-52.29 and no pack version scales them any more.
        # This replaces the 1.4 bounds scale that covered the render-copy repair on 2026.12.21.001.
        for version in ('2026.12.21.002', '2026.12.21.001'):
            with self.subTest(version=version):
                rows = self.station_rows().replace(VERSION, version)
                log, _ = self.run_lua(rows, ClientLuaTest.LAYOUT, actors=self.ACTORS, models=self.MODELS)
                self.assertFalse([line for line in log.values() if line.startswith('RUNTIME_ERROR')])
                station, pad = self.models_of()
                self.assertIsNone(pad.boundsScale)
                self.assertIsNone(station.boundsScale)
        client = (Path(__file__).resolve().parent / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertNotIn('component:SetBoundsScale(1.4)', client)

    def test_skeletal_models_draw_in_their_forced_reference_pose(self):
        # Guard for asset-pack-skeletal-ref-pose (#633): every skeletal pack model is drawn in its reference pose.
        log, generators = self.run_lua(self.station_rows(), ClientLuaTest.LAYOUT, actors=self.ACTORS, models=self.MODELS)
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith(('RUNTIME_ERROR', 'ASSET_PACK_MODEL_RETAIL'))], lines)
        for ident, role in (('s1', 'vehicle_station'), ('p1', 'vehicle_pad'), ('g1', 'generator')):
            self.assertIn(f'ASSET_PACK_MODEL_POSE|id={ident}|role={role}|ok=1|bones=3|worst_cm=0.000|worst_turn=0.000000',
                          lines)
        for model in self.models_of():
            self.assertEqual((model.kind, model.reinit, model.bForceRefpose, model.visible,
                              model.VisibilityBasedAnimTickOption),
                             ('/Script/Engine.SkeletalMeshComponent', True, True, True, 0))
            self.assertIsNone(model.SetForceRefPose)  # the retail stub, as TribesRivals.exe has it
        self.assertFalse(generators[1].retail.visible)

    def test_an_exploded_pose_is_never_shown(self):
        # Guard for asset-pack-skeletal-ref-pose (#633): a pose that is not the reference pose (Blueshift's scattered
        # station and pad) removes the model; the generator keeps its retail look, the station and pad their shapes.
        log, generators = self.run_lua(self.station_rows(), ClientLuaTest.LAYOUT, actors=self.ACTORS, models=self.MODELS,
                                       ticks=45, pose='exploded')
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        for ident, role in (('s1', 'vehicle_station'), ('p1', 'vehicle_pad'), ('g1', 'generator')):
            self.assertTrue([line for line in lines if line.startswith(
                f'ASSET_PACK_MODEL_POSE|id={ident}|role={role}|ok=0|bones=3|worst_cm=')], lines)
            self.assertIn(f'ASSET_PACK_MODEL_RETAIL|pack=TA-BASE|role={role}|reason=model_pose', lines)
        for model in self.models_of():
            self.assertTrue(model.destroyed)
            self.assertFalse(model.visible)
        self.assertTrue(generators[1].retail.visible)

    def test_models_draw_on_retail_without_set_force_ref_pose(self):
        # Guard for asset-pack-skeletal-ref-pose (#633): retail has no SetForceRefPose. Calling it errored and
        # every skeletal model fell back to retail (GS01, Dec 20); a failed bForceRefpose write never removes one.
        for flag in ('ok', 'missing'):
            with self.subTest(flag=flag):
                log, generators = self.run_lua(self.station_rows(), ClientLuaTest.LAYOUT, actors=self.ACTORS,
                                               models=self.MODELS, flag=flag)
                lines = list(log.values())
                self.assertFalse([line for line in lines
                                  if line.startswith(('RUNTIME_ERROR', 'ASSET_PACK_MODEL_RETAIL'))], lines)
                for ident, role in (('s1', 'vehicle_station'), ('p1', 'vehicle_pad'), ('g1', 'generator')):
                    self.assertIn(f'ASSET_PACK_MODEL_POSE|id={ident}|role={role}|ok=1|bones=3|worst_cm=0.000'
                                  '|worst_turn=0.000000', lines)
                for model in self.models_of():
                    self.assertTrue(model.visible and model.reinit)
                    self.assertIsNone(model.SetForceRefPose)
                self.assertFalse(generators[1].retail.visible)

    def test_a_reference_pose_without_any_hint_is_still_shown(self):
        # The check, not the hint, decides: a pose that is already right is drawn.
        log, _ = self.run_lua(self.station_rows(), ClientLuaTest.LAYOUT, actors=self.ACTORS, models=self.MODELS,
                              pose='free', flag='missing')
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith(('RUNTIME_ERROR', 'ASSET_PACK_MODEL_RETAIL'))])
        for model in self.models_of():
            self.assertTrue(model.visible)

    def test_no_runtime_calls_set_force_ref_pose(self):
        # Guard for asset-pack-skeletal-ref-pose (#633): the retail exe has no such function.
        for path in (ROOT / 'lua/client.lua', ROOT / 'runtime-fixes/vehicle_scenery.lua'):
            self.assertNotIn('SetForceRefPose(', path.read_text(encoding='utf-8'), path.name)

    def test_a_model_stays_hidden_until_its_pose_is_checked(self):
        log, generators = self.run_lua(self.station_rows(), ClientLuaTest.LAYOUT, actors=self.ACTORS, models=self.MODELS,
                                       ticks=2)
        self.assertFalse([line for line in log.values() if line.startswith('ASSET_PACK_MODEL_POSE')])
        for model in self.models_of():
            self.assertFalse(model.visible)
        self.assertTrue(generators[1].retail.visible)

    def test_a_pose_that_cannot_be_read_is_never_shown(self):
        # A game without the pose functions draws no model rather than an unchecked one.
        log, generators = self.run_lua(self.station_rows(), ClientLuaTest.LAYOUT, actors=self.ACTORS, models=self.MODELS,
                                       ticks=4, pose='unreadable')
        lines = list(log.values())
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        for ident, role in (('s1', 'vehicle_station'), ('p1', 'vehicle_pad'), ('g1', 'generator')):
            self.assertTrue([line for line in lines if line.startswith(
                f'ASSET_PACK_MODEL_POSE|id={ident}|role={role}|ok=0|reason=') and 'no_ref_pose' in line], lines)
        for model in self.models_of():
            self.assertTrue(model.destroyed)
        self.assertTrue(generators[1].retail.visible)

    def test_without_a_model_the_station_and_pad_keep_only_their_shapes(self):
        log, _ = self.run_lua(self.station_rows(), ClientLuaTest.LAYOUT, actors=self.ACTORS)
        self.assertFalse([line for line in log.values() if line.startswith('ASSET_PACK_MODEL')])

    def test_bad_pack_actors_stop_the_game(self):
        broken = self.ACTORS.replace('linked="s1"', 'linked="s9"')
        log, _ = self.run_lua(self.station_rows(), ClientLuaTest.LAYOUT, actors=broken)
        self.assertTrue(any(line.startswith('RUNTIME_ERROR|asset_pack_') and 'actors_invalid=actor_link_1' in line
                            for line in log.values()), list(log.values()))

    def test_the_entry_passes_the_layouts_pack_actors(self):
        entry = (ROOT / 'client_entry.py').read_text(encoding='utf-8')
        self.assertIn('row.asset_pack_actors=layout.pack_actors', entry)


class ConvexClientTest(unittest.TestCase):
    """FIX(asset-pack-convex-runtime) #1030: the Starter builds a pack's hull from its own points, as the host does."""

    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self.api = self.lua.execute(SHAPES.read_text(encoding='utf-8'))

    def rows(self, points):
        document = json.loads(FIXTURE.read_bytes())
        document['roles']['generator']['gameplay']['collision'][0] = {'kind': 'convex', 'vertices': points,
                                                                     'source': 'x'}
        return apc.runtime_rows([('TA-BASE', document['version'], 'a' * 64, document)], 50)

    def test_the_starter_builds_the_hull_from_the_packs_points(self):
        corners = [[x, y, z] for x in (-10, 10) for y in (-5, 5) for z in (0, 30)]
        rows = self.rows(corners)
        role = rows['roles']['generator']
        placement = {'position_cm': [100, 0, 0], 'rotation_xyzw': [0, 0, 0, 1]}
        shapes, why = self.api.world_shapes(self.lua.execute('return ' + apc.lua_value(role)),
                                            self.lua.execute('return ' + apc.lua_value(placement)), rows['cm_per_unit'])
        self.assertIsNone(why)
        hull = shapes[1]
        self.assertEqual((hull.kind, hull.location.X, len(list(hull.points.values()))), ('convex', 100, 8))
        cm, mesh = rows['cm_per_unit'], role['source_scale'] * rows['cm_per_unit']
        for point, corner in zip(hull.points.values(), corners):
            for axis, index in (('X', 0), ('Y', 1), ('Z', 2)):
                self.assertAlmostEqual(getattr(point, axis), role['pivot'][index] * cm + corner[index] * mesh, places=6)
        # The components themselves come from the byte-pinned shared copy, guarded in the backend (ConvexTest).

    def test_a_flat_hull_keeps_the_role_retail_and_both_tests_agree(self):
        flat = [[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]]
        self.assertIn('generator', self.rows(flat)['retail'])
        tetra = [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]]
        for points in (tetra, flat, tetra[:3], [[1, 2, 3]] * 4, tetra + [[5, 5, 5]] * 253):
            with self.subTest(points=points[:4]):
                lua_points = self.lua.execute('return ' + apc.lua_value(points))
                self.assertEqual(bool(self.api.hull_solid(lua_points)), apc.hull_solid(points))


class SharedCopyTest(unittest.TestCase):
    def test_runtime_copies_and_pins(self):
        raw = SHAPES.read_bytes()
        self.assertEqual(raw, (ROOT / 'lua/asset_pack_shapes.lua').read_bytes())
        pins = json.loads((ROOT / 'shared-contracts.json').read_text(encoding='utf-8'))['files']
        for name in ('asset_pack_contract.py', 'runtime-fixes/asset_pack_shapes.lua',
                     'testdata/asset_packs/TA-BASE.fixture.json', 'community_transport.py', 'compare_map_packages.py'):
            self.assertEqual(pins[name], hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), name)

    def test_packaging_carries_the_new_files(self):
        from tools.build_client_release import RELEASE_FILES
        from starter_update import ALLOWED
        for name in ('asset_pack_contract.py', 'asset_packs.py', 'runtime-fixes/asset_pack_shapes.lua'):
            self.assertEqual(RELEASE_FILES[name], name)
            self.assertIn(name, ALLOWED)
        desktop = (ROOT / 'build_desktop_client.py').read_text(encoding='utf-8')
        self.assertIn("'asset_pack_contract.py','asset_packs.py'", desktop)
        import build_desktop_client  # copies the tuple it builds from (#660)
        self.assertIn('runtime-fixes/asset_pack_shapes.lua', build_desktop_client.MATCH_RUNTIME)

    def test_staged_asset_pack_models_are_not_map_content(self):
        import compare_map_packages
        self.assertEqual(compare_map_packages.ASSET_PACK_CONTENT, 'content/community/assetpacks/')


class SeatFieldsContractTest(unittest.TestCase):
    """T3BackEndServer#1288: seat rows from Map Tool #708 carry holds, mesh_offset and pose, which no host or Starter
    reads yet. The shared contract keeps each seat's place and visible as before, whatever those fields hold."""

    SEAT = {'socket': 'Seat_Driver', 'visible': True, 'offset': [10, 0, -5], 'source': 'x'}
    EXTRA = {'holds': 'own_weapon', 'mesh_offset': {'value': [1, 2, 3], 'frame': 'rider_mesh'},
             'pose': {'cooked': False, 'sets': [{'anim_set': 'a', 'anim_tree': 't', 'armor_dependent': True,
                                                 'faction_dependent': False}]}, 'later_field': {'any': 1}}
    BAD = {'holds': 'everything', 'mesh_offset': [1, 2], 'pose': 'sitting', 'later_field': None}

    def choices(self, extra):
        """runtime rows of a TA-VEH and TA-BASE built here, the Driver seat on a turned socket on a child bone."""
        folder = '/Game/Community/AssetPacks/TA'
        cylinder = {'kind': 'cylinder', 'centre': [0, 0, -40], 'radius': 60, 'half_height': 5, 'rotation': [0, 0, 0]}
        station = {'model': {'mesh': folder + '/BASE/VehicleStation/SK_STN_Vehicle', 'materials': [
                       {'slot': 0, 'instance': 'MI'}]},
                   'gameplay': {'collision': [cylinder], 'spawn': {'vehicles': [
                       {'vehicle': role, 'location': [0, 0, 0]} for role in apc.VEHICLE_SEATS]}}}
        pad = {'model': {'mesh': folder + '/BASE/VehiclePad/SK_STN_VehicleSpawner', 'materials': [
            {'slot': 0, 'instance': 'MI'}]}}
        skeleton = [{'name': 'root', 'parent': None, 'location': [0, 0, 0], 'rotation': [0, 0, 0]},
                    {'name': 'seat', 'parent': 'root', 'location': [5, 0, 20], 'rotation': [0, 90, 0]}]
        vehicles = {'roles': {}}
        for role, seats in apc.VEHICLE_SEATS.items():
            sockets = [{'name': name, 'bone': 'seat', 'location': [0, -10, 40], 'rotation': [0, 90, 0]}
                       for name in seats]
            vehicles['roles'][role] = {
                'model': {'mesh': f'{folder}/VEH/{role}', 'materials': [{'slot': 0, 'instance': 'MI'}],
                          'sockets': sockets},
                'gameplay': {'skeleton': skeleton, 'seats': [dict(self.SEAT, **extra)]}}
        rows = {'cm_per_unit': 2.0, 'roles': {
            role: {'pack': 'TA-VEH' if role in apc.VEHICLE_SEATS else 'TA-BASE', 'source_scale': 1.0,
                   'pivot': [0.0, 0.0, 0.0]} for role in (*apc.VEHICLE_SEATS, 'vehicle_station', 'vehicle_pad')}}
        apc._vehicle_options([('TA-VEH', *apc.TA_VEHICLE_PACK, vehicles),
                              ('TA-BASE', *apc.TA_STATION_PACK, {'roles': {'vehicle_station': station,
                                                                           'vehicle_pad': pad}})], rows)
        return {choice['spec']['role']: choice['seats'] for choice in rows['vehicles']['choices']}

    def test_guard_newer_seat_fields_leave_the_seats_place_and_visible(self):
        """FIX(vehicle-rider-seat) T3BackEndServer#1288: a pack whose seat rows carry holds, mesh_offset, pose or a
        field no Starter knows yet still loads, every seat where and as drawn as without them."""
        plain = self.choices({})
        driver = plain['assault_tank']['Seat_Driver']
        self.assertIs(driver['visible'], True)
        self.assertNotEqual(driver['place'], {'location': [0.0, 0.0, 0.0], 'rotation': [0.0, 0.0, 0.0]})
        for name, extra in (('newer fields', self.EXTRA), ('values not read yet', self.BAD)):
            with self.subTest(name):
                self.assertEqual(self.choices(extra), plain)
                row = dict(self.SEAT, **extra)
                self.assertEqual(apc._seat_rows({'seats': [row]}), {'Seat_Driver': row})


if __name__ == '__main__':
    unittest.main()
