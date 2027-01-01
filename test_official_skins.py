from base64 import b64encode
from contextlib import ExitStack
import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import official_skins as skins
import player_profile as profile
import skin_materials
from client_entry import apply_match_weapon_choices
from community_game import CommunityGame
from release_contract import release_file
from tools import build_official_skins as publisher


MODEL = 'models/0123456789abcdef.t3m'
CATALOG = skins.encoded({'format': 1, 'weapons': {'Light Spinfusor': {
    'First person': {'Stock': MODEL.split('/')[1]}}}})
DESIGNS = json.loads((Path(__file__).parent / 'docs/official_skins.example.json').read_bytes())
WORLD_MARKER = 'local worldSkinsAvailable = false -- Starter world materials'
WORLD_ENABLED = 'local worldSkinsAvailable = true'


def cook(root, names):
    entries = []
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
        entries.append([name, skins.sha(path.read_bytes())])
    return skins.sha(json.dumps(sorted(entries), separators=(',', ':')).encode())


def envelope(index):
    payload = skins.encoded(index)
    return skins.encoded({'payload': b64encode(payload).decode(),
                          'signature': b64encode(hashlib.sha256(payload).digest()).decode()})


class CatalogRenameTests(unittest.TestCase):
    """Only the final folder move is under test. Use an empty temporary stage."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.output = self.root / 'result'
        self.args = SimpleNamespace(output=self.output, unsigned=True, channel='test', revision=1)
        self.release = self.enterContext(patch.object(publisher, '_release', return_value=(b'{}', 0, 0, 0)))
        self.enterContext(patch.object(publisher.shutil, 'disk_usage', return_value=SimpleNamespace(free=10**12)))
        self.enterContext(patch.object(publisher.sys, 'platform', 'win32'))
        self.sleep = self.enterContext(patch.object(publisher.time, 'sleep'))
        self.rename = self.enterContext(patch.object(Path, 'rename', autospec=True))

    @staticmethod
    def denied(code=5):
        error = PermissionError('folder busy')
        error.winerror = code
        return error

    def test_one_denial_retries_only_the_same_rename(self):
        self.rename.side_effect = [self.denied(), None]
        publisher.build(self.args)
        self.release.assert_called_once()
        self.assertEqual(self.rename.call_count, 2)
        self.assertEqual(self.rename.call_args_list[0], self.rename.call_args_list[1])
        self.sleep.assert_called_once()

    def test_repeated_denials_raise_the_final_error(self):
        errors = [self.denied() for _ in range(4)]
        self.rename.side_effect = errors
        with self.assertRaises(PermissionError) as caught:
            publisher.build(self.args)
        self.assertIs(caught.exception, errors[-1])
        self.assertEqual(self.rename.call_count, 4)
        self.assertEqual([call.args[0] for call in self.sleep.call_args_list], [.05, .1, .2])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_destination_created_during_wait_is_never_replaced(self):
        self.rename.side_effect = self.denied()
        self.sleep.side_effect = lambda _: self.output.mkdir()
        with self.assertRaises(FileExistsError):
            publisher.build(self.args)
        self.rename.assert_called_once()
        self.assertTrue(self.output.is_dir())

    def test_existing_destination_and_missing_stage_are_not_retried(self):
        for missing in (True, False):
            with self.subTest(missing=missing):
                error = self.denied()

                def refused(stage, output):
                    if not missing:
                        output.mkdir()
                    raise error

                self.rename.reset_mock()
                self.rename.side_effect = refused
                is_dir = Path.is_dir

                def present(path):
                    return not (missing and path.name == 'publish') and is_dir(path)

                with patch.object(Path, 'is_dir', present), self.assertRaises(PermissionError) as caught:
                    publisher.build(self.args)
                self.assertIs(caught.exception, error)
                self.rename.assert_called_once()
                self.sleep.assert_not_called()

    def test_fast_success_and_unrelated_failures_do_not_sleep(self):
        for platform, error in (('win32', None), ('win32', self.denied(87)), ('win32', FileNotFoundError()),
                                ('win32', PermissionError()), ('linux', self.denied())):
            with self.subTest(platform=platform, error=error), patch.object(publisher.sys, 'platform', platform):
                self.rename.reset_mock()
                self.rename.side_effect = error
                if error is None:
                    publisher.build(self.args)
                else:
                    with self.assertRaises(type(error)) as caught:
                        publisher.build(self.args)
                    self.assertIs(caught.exception, error)
                self.rename.assert_called_once()
                self.sleep.assert_not_called()


class OfficialSkins(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.state = self.root / 'state'
        self.store = {}
        self.reads = []
        self.addCleanup(skins._verified.cache_clear)
        self.enterContext(patch.object(skins, 'verify', lambda raw, sig: hashlib.sha256(raw).digest() == sig))
        self.enterContext(patch.object(skins, '_download', self.download))

    def download(self, key, limit, deadline):
        self.reads.append(key)
        return self.store[key]

    def index(self, revision=1, files=None, channel='stable', **changes):
        now = int(time.time())
        manifest = {'channel': channel, 'format': skins.DOMAIN, 'designs': DESIGNS,
                    'revision': revision, 'files': {}, 'issued': now - 10, 'expires': now + 3600}
        for path, data in (files or {}).items():
            digest = skins.sha(data)
            self.store['files/' + digest] = data
            manifest['files'][path] = {'sha256': digest, 'bytes': len(data)}
        manifest.update(changes)
        self.store[channel + '.json'] = envelope(manifest)
        return manifest

    def sync(self):
        return skins.sync_official_skins(self.state, self.root)

    def test_official_equip_flag_is_a_signed_boolean(self):
        for malformed in [1, 'yes', None, []]:
            self.index(designs={'test': dict(DESIGNS['skyforge-disc'], requiresGrant=malformed)})
            with self.assertRaises(ValueError):
                skins.sync_official_skins(self.state)
        self.index()
        skins.sync_official_skins(self.state)
        self.assertIs(skins.official_designs(self.state)['ember-thumper']['requiresGrant'], True)

    def test_offline_and_channel_isolation(self):
        self.index()
        self.sync()
        rows = skins.official_designs(self.state)
        self.assertEqual(rows, DESIGNS)
        rows['skyforge-disc']['design']['base'] = 'changed'
        self.assertEqual(skins.official_designs(self.state), DESIGNS)
        self.assertIsNone(skins.official_library(self.state))
        (self.root / 'RELEASE.json').write_bytes(release_file('test', '2026.12.18.001'))
        self.assertEqual(skins.official_designs(self.state, self.root), {})
        self.store['test.json'] = self.store['stable.json']
        with self.assertRaises(ValueError):
            self.sync()
        self.index(channel='test', designs={})
        self.sync()
        self.assertEqual(self.reads, ['stable.json', 'test.json', 'test.json'])
        self.assertEqual(skins.official_designs(self.state), DESIGNS)

    def test_incremental_install_rollback_cache_repair_and_retirement(self):
        files = {'catalog.json': CATALOG, MODEL: b'first'}
        self.index(files=files)
        first = self.sync()
        self.assertEqual(first, skins.official_library(self.state))
        self.reads.clear()
        self.assertEqual(self.sync(), first)
        self.assertEqual(self.reads, ['stable.json'])
        (first / MODEL).write_bytes(b'wrong')
        self.sync()
        self.assertEqual((first / MODEL).read_bytes(), b'first')
        self.reads.clear()
        self.index(2, {**files, MODEL: b'second'})
        second = self.sync()
        self.assertEqual(self.reads, ['stable.json', 'files/' + skins.sha(b'second')])
        self.assertTrue(first.is_dir())
        self.index(1, files)
        with self.assertRaisesRegex(ValueError, 'downgraded'):
            self.sync()
        self.index(2, files)
        with self.assertRaisesRegex(ValueError, 'conflicting'):
            self.sync()
        self.assertEqual(skins.official_library(self.state), second)
        self.index(3, {**files, MODEL: b'third'})
        self.sync()
        self.assertTrue(second.is_dir())
        self.assertFalse(first.exists())

    def test_untrusted_bad_or_missing_content_never_activates(self):
        self.index()
        first = self.sync()
        manifest = self.index(2, {'catalog.json': CATALOG, MODEL: b'good'})
        self.store['files/' + skins.sha(b'good')] = b'evil'
        with self.assertRaisesRegex(ValueError, 'signed inventory'):
            self.sync()
        self.assertEqual(list(first.parent.glob('.install-*')), [])
        self.index(2, {'catalog.json': CATALOG})
        with self.assertRaisesRegex(ValueError, 'Missing official weapon model'):
            self.sync()
        bad = json.loads(envelope(manifest))
        bad['signature'] = b64encode(b'invalid').decode()
        self.store['stable.json'] = skins.encoded(bad)
        with self.assertRaisesRegex(ValueError, 'signature'):
            self.sync()
        self.assertEqual(skins.official_designs(self.state), DESIGNS)
        self.assertIsNone(skins.official_library(self.state))

    def test_unsupported_and_unsafe_files_fail_before_transfer(self):
        for path in ('../bad', '/abs', 'models/../x.t3m', 'skins/CON.uexp', 'catalog.py',
                     'skins/M_Bad.uasset', 'ChampionWeaponSkins/EmeraldDisc/other.uasset',
                     'SkinStudio/M_StudioBody.uasset', 'SkinStudio/extra.uexp'):
            with self.subTest(path=path):
                self.index(files={path: b'x'})
                with self.assertRaises(ValueError):
                    self.sync()
        self.assertEqual(set(self.reads), {'stable.json'})

    def test_only_exact_studio_assets_after_local_pin_check(self):
        self.index(files={name: b'fake' for name in skins.MATERIALS})
        module = Mock()
        with patch.dict('sys.modules', skin_materials=module):
            module.verify_studio_materials.side_effect = ValueError('Bad pin')
            with self.assertRaisesRegex(ValueError, 'Bad pin'):
                self.sync()
            self.assertIsNone(skins.official_library(self.state))
            module.verify_studio_materials.side_effect = None
            library = self.sync()
            self.assertEqual(skins.official_library(self.state), library)
            self.assertEqual(module.verify_studio_materials.call_count, 2)
            self.assertEqual(self.reads.count('files/' + skins.sha(b'fake')), 2)
            self.assertTrue((library / 'SkinStudio' / 'M_StudioBody.uasset').is_file())

    def test_only_known_thumper_cooks_can_ship_and_mount(self):
        pins = {}
        weapons = self.root / 'Weapons'
        output = self.root / 'output'
        args = publisher.parser().parse_args(['--output', str(output), '--channel', 'stable', '--revision', '5',
                                              '--thumpers', str(weapons), '--unsigned'])
        for slug in profile.THUMPER_SHA256:
            folder = weapons / slug / 'Cooked'
            folder.mkdir(parents=True)
            mesh = folder / 'SK_Custom.uasset'
            mesh.write_bytes(slug.encode())
            entries = [[mesh.name, skins.sha(mesh.read_bytes())]]
            pins[slug] = skins.sha(json.dumps(entries, separators=(',', ':')).encode())
        with self.assertRaisesRegex(ValueError, 'Unrecognized official skin cook'):
            publisher.build(args)
        with patch.object(profile, 'THUMPER_SHA256', pins):
            publisher.build(args)
            index = json.loads((output / 'unsigned-payload.json').read_bytes())
            self.store['stable.json'] = envelope(index)
            for file in (output / 'skins/files').iterdir():
                self.store['files/' + file.name] = file.read_bytes()
            library = self.sync()
            self.assertEqual(profile.available_thumper_weapon_skins(library), profile.THUMPER_WEAPON_SKINS)
            game = CommunityGame.__new__(CommunityGame)
            game.package = self.root
            game.weapon_state = self.state
            game.lobby = SimpleNamespace(weapon_finishes_supported=False)
            local = self.root / 'match'
            content = local / 'Topaz/Content'
            content.mkdir(parents=True)
            namespace = content / 'Community' / profile.THUMPER_WEAPON_PACK
            marker = 'local starterChampionSkinChoices = nil -- Starter champion weapon skins'
            for skin in profile.THUMPER_WEAPON_SKINS:
                choice = {'skins': {'446': skin}}
                self.assertEqual(profile.validated_weapon_loadout(choice), choice)
                with self.assertRaises(ValueError):
                    profile.validated_weapon_loadout({'skins': {'1': skin}})
                self.assertIsNone(profile.shared_light_finish(choice))
                (self.state / profile.WEAPON_LOADOUT_FILE).write_bytes(skins.encoded(choice))
                argv = []
                game._weapon_options(argv, {}, None)
                self.assertEqual(argv[:2], ['--thumper-weapon-library', str(library)])
                launch = SimpleNamespace(weapon_loadout=json.loads(argv[-1]), thumper_weapon_library=library)
                slug = skin.removeprefix('custom:')
                with ExitStack() as stack:
                    script = apply_match_weapon_choices(marker, launch, local, stack)
                    self.assertIn(skin, script)
                    self.assertEqual([slug], [entry.name for entry in namespace.iterdir()])
                    self.assertEqual((namespace / slug / 'SK_Custom.uasset').read_bytes(), slug.encode())
                self.assertFalse(namespace.exists())
                (library / profile.THUMPER_WEAPON_PACK / slug / 'SK_Custom.uasset').write_bytes(b'changed')
                with ExitStack() as stack:
                    self.assertEqual(apply_match_weapon_choices(marker, launch, local, stack), marker)
                    self.assertFalse(namespace.exists())

    def test_world_cook_can_ship_separately_and_complement_an_older_legacy_library(self):
        world = self.root / 'WeaponSkinsWorld'
        names = [f'{stem}.{ext}' for stem in (
            'WeaponSkinsLocal/M_WeaponSkinBody', 'WeaponSkinsLocal/M_WeaponSkinChamber',
            'WeaponSkinsLocal/Annaberries/MI_Body', 'ChampionWeaponSkins/EmeraldDisc/M_Body',
            'CustomWeaponSkins/afterburn/M_Body') for ext in ('uasset', 'uexp')]
        output = self.root / 'output'
        args = publisher.parser().parse_args(['--output', str(output), '--unsigned', '--channel', 'stable',
                                              '--revision', '1', '--world-materials', str(world)])
        digest = cook(world, reversed(names))
        with self.assertRaisesRegex(ValueError, 'Unverified weapon world materials'):
            publisher.build(args)
        self.enterContext(patch.object(skin_materials, 'WORLD_SHA256', digest))
        publisher.build(args)
        index = json.loads((output / 'unsigned-payload.json').read_bytes())
        self.assertEqual(set(index['files']), {'WeaponSkinsWorld/' + n for n in names})
        self.store['stable.json'] = envelope(index)
        for file in (output / 'skins/files').iterdir():
            self.store['files/' + file.name] = file.read_bytes()
        installed = self.sync() / 'WeaponSkinsWorld'
        self.assertEqual(skin_materials.verify_world_materials(installed), sorted(names))

        old = self.state / 'weapon-library'
        pin = cook(old / 'skins', ['Annaberries/MI_Body.uasset', 'Annaberries/MI_Chamber.uasset'])
        self.enterContext(patch.object(profile, 'WEAPON_SKIN_PACK_SHA256', {2: {pin}}))
        corrupt = old / 'WeaponSkinsWorld'
        cook(corrupt, names[:2])
        choice = {'skins': {'1': 'Annaberries'}}
        (self.state / profile.WEAPON_LOADOUT_FILE).write_bytes(skins.encoded(choice))
        game = CommunityGame.__new__(CommunityGame)
        game.package, game.weapon_state = self.root, self.state
        native = self.root / 'game'
        (native / 'Topaz/Content').mkdir(parents=True)
        mounts = native / 'Topaz/Content/Community'
        template = (WORLD_MARKER + '\nlocal sharedFinishes = nil -- Starter shared weapon finishes\n'
                    'local starterWeaponSkinChoice = nil -- Starter weapon skin')
        for viewer in (False, True):
            game.lobby = SimpleNamespace(weapon_finishes_supported=viewer)
            argv = []
            game._weapon_options(argv, {'matchId': 'a'*32}, 'watcher' if viewer else None)
            self.assertNotIn('--studio-library', argv)
            self.assertEqual(argv[:2], ['--weapon-library', str(old)])
            options = [Path(argv[i+1]) for i, flag in enumerate(argv) if flag == '--world-library']
            self.assertEqual(options, [corrupt, installed])
            launch = SimpleNamespace(world_library=options, weapon_library=[old],
                                     weapon_finishes=self.root / 'finishes.txt' if viewer else None,
                                     weapon_loadout=None if viewer else choice)
            with ExitStack() as stack:
                result = apply_match_weapon_choices(template, launch, native, stack)
                self.assertIn(WORLD_ENABLED, result)
                self.assertIn('Annaberries', result)
                self.assertTrue((mounts / 'WeaponSkinsLocal').is_dir())
                self.assertEqual(skin_materials.verify_world_materials(mounts / world.name), sorted(names))
            self.assertFalse(mounts.exists())
        (installed / names[0]).write_bytes(b'changed after download')
        with ExitStack() as stack:
            result = apply_match_weapon_choices(template, launch, native, stack)
            self.assertIn(WORLD_MARKER, result)
            self.assertIn('Annaberries', result)
            self.assertFalse((mounts / world.name).exists())
        self.assertFalse(mounts.exists())

    def test_world_materials_need_a_mounted_finish_and_an_unoccupied_namespace(self):
        native = self.root / 'game'
        (native / 'Topaz/Content').mkdir(parents=True)
        mounts = native / 'Topaz/Content/Community'
        world = self.root / 'WeaponSkinsWorld'
        digest = cook(world, ['CustomWeaponSkins/afterburn/M_Body.' + ext for ext in ('uexp', 'uasset')])
        self.enterContext(patch.object(skin_materials, 'WORLD_SHA256', digest))
        champion = cook(self.root / profile.CHAMPION_WEAPON_PACK,
                        [key + '/SK_Champion.uasset' for key in profile.CHAMPION_WEAPON_SKINS])
        thumper = cook(self.root / profile.THUMPER_WEAPON_PACK / 'afterburn', ['SK_Custom.uasset'])
        self.enterContext(patch.object(profile, 'CHAMPION_WEAPON_PACK_SHA256', {champion}))
        self.enterContext(patch.dict(profile.THUMPER_SHA256, afterburn=thumper))
        template = WORLD_MARKER + '\nlocal starterChampionSkinChoices = nil -- Starter champion weapon skins'
        for item, skin in [('1', 'EmeraldDisc'), ('446', 'custom:afterburn')]:
            launch = SimpleNamespace(world_library=[world], weapon_loadout={'skins': {item: skin}},
                                     thumper_weapon_library=self.root, champion_weapon_library=self.root)
            with ExitStack() as stack:
                result = apply_match_weapon_choices(template, launch, native, stack)
                self.assertIn(WORLD_ENABLED, result)
                self.assertIn(skin, result)
            self.assertFalse(mounts.exists())
        launch.thumper_weapon_library = self.root / 'missing'
        with ExitStack() as stack:
            self.assertEqual(apply_match_weapon_choices(template, launch, native, stack), template)
            self.assertFalse((mounts / world.name).exists())
        occupied = mounts / world.name
        occupied.mkdir(parents=True)
        (occupied / 'keep').write_bytes(b'original')
        launch.thumper_weapon_library = self.root
        with ExitStack() as stack:
            result = apply_match_weapon_choices(template, launch, native, stack)
            self.assertIn(WORLD_MARKER, result)
            self.assertIn('custom:afterburn', result)
        self.assertEqual((occupied / 'keep').read_bytes(), b'original')

    def test_world_cook_rejects_unknown_assets_and_partial_packs_before_download(self):
        for path in ('WeaponSkinsLocal/M_WeaponSkinBody.uexp', 'WeaponSkinsLocal/unknown.uasset',
                     'CustomWeaponSkins/afterburn/M_Body.ubulk', 'ChampionWeaponSkins/../M_Body.uexp',
                     'Other/Annaberries/MI_Body.uasset', 'ChampionWeaponSkins/Unknown/M_Body.uasset'):
            self.index(files={'WeaponSkinsWorld/' + path: b'x'})
            with self.assertRaises(ValueError):
                self.sync()
        self.assertEqual(set(self.reads), {'stable.json'})

    def test_limits_dates_and_nested_references(self):
        invalid = self.index()
        for change in ({'revision': True}, {'expires': int(time.time()) - 1}, {'format': 'starter'},
                       {'files': {'catalog.json': {'sha256': 'a'*64, 'bytes': 2**30}}},
                       {'designs': {'nest': {'name': 'Nested', 'design': {
                           'target': 'weapon:1', 'official': 'other'}}}}):
            with self.subTest(change=change):
                self.store['stable.json'] = envelope({**invalid, **change})
                with self.assertRaises(ValueError):
                    self.sync()
        self.assertEqual(skins.official_designs(self.state), {})

    def test_publisher_outputs_unsigned_rehearsal_and_rejects_extra_files(self):
        (self.root / 'catalog.json').write_bytes(CATALOG)
        (self.root / 'models').mkdir()
        (self.root / MODEL).write_bytes(b'preview')
        output = self.root / 'rehearsal'
        args = publisher.parser().parse_args(['--output', str(output), '--unsigned', '--revision', '1',
                                              '--channel', 'test', '--models', str(self.root)])
        (self.root / 'models/extra.py').write_bytes(b'print()')
        with self.assertRaises(ValueError):
            publisher.build(args)
        self.assertFalse(output.exists())
        (self.root / 'models/extra.py').unlink()
        publisher.build(args)
        raw = (output / 'unsigned-payload.json').read_bytes()
        self.assertFalse((output / 'skins/test.json').exists())
        with self.assertRaises(ValueError):
            skins._verified(raw, 'test')
        self.assertEqual((output / 'skins/files' / skins.sha(b'preview')).read_bytes(), b'preview')

    def test_publisher_signed_shape_roundtrip(self):
        source = self.root / 'input.json'
        output = self.root / 'release'
        args = publisher.parser().parse_args(['--output', str(output), '--certificate', 'test-only',
                                              '--revision', '4', '--channel', 'stable', '--designs', str(source)])
        source.write_bytes(b'{"id": {}, "id": {}}')
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            publisher.build(args)
        source.write_bytes(skins.encoded(DESIGNS))

        def sign(argv, check):
            digest = hashlib.sha256(Path(argv[argv.index('-Payload') + 1]).read_bytes()).digest()
            Path(argv[argv.index('-Signature') + 1]).write_bytes(digest)

        with patch.object(publisher.subprocess, 'run', side_effect=sign):
            publisher.build(args)
        self.store['stable.json'] = (output / 'skins/stable.json').read_bytes()
        self.sync()
        self.assertEqual(skins.official_designs(self.state), DESIGNS)

    def test_cache_and_disk_safety(self):
        self.index(files={'catalog.json': CATALOG, MODEL: b'x'})
        with patch.object(skins.shutil, 'disk_usage', return_value=Mock(free=0)):
            with self.assertRaisesRegex(ValueError, 'disk space'):
                self.sync()
        self.assertEqual(self.reads, ['stable.json'])
        self.assertIsNone(skins.official_library(self.state))
        with patch.object(skins.profile, '_plain', side_effect=ValueError('reject link')):
            with self.assertRaisesRegex(ValueError, 'reject link'):
                self.sync()
        self.assertEqual(self.reads, ['stable.json'])


class StoreTransport(unittest.TestCase):
    def test_bounded_transport_uses_fixed_https_and_denies_redirects(self):
        with patch.object(skins, 'build_opener') as build:
            build.return_value.open.return_value = BytesIO(b'oversized')
            with self.assertRaisesRegex(ValueError, 'oversized'):
                skins._download('test.json', 8, time.monotonic() + 1)
            request = build.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, skins.PRIMARY + '/skins/test.json')
            with self.assertRaises(ValueError):
                build.call_args.args[1].redirect_request(None, None, 302, '', {}, 'https://example.com')
