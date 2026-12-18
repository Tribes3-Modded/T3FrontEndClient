"""Check the Starter's match-local cosmetic channel and independent native materials."""
from contextlib import ExitStack
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import unittest
from unittest.mock import Mock, patch

from lupa.lua54 import LuaRuntime

from client_entry import apply_match_weapon_choices
from community_game import CommunityGame
from player_profile import available_weapon_skins, weapon_finish_snapshot


ROOT = Path(__file__).resolve().parent
MATCH = 'a' * 32
RED = 'Glem_Red_Vanguard'
NIGHT = 'PandaMonium_Gilded_Fang_Night_Finish'
LEGACY = 'Annaberries'


class SharedWeaponFinishesTest(unittest.TestCase):
    def test_snapshot_accepts_only_current_match_known_finish_and_native_id(self):
        payload = {'matchId': MATCH, 'finishes': {'7': RED, '8': NIGHT}}
        self.assertEqual(weapon_finish_snapshot(payload, MATCH, 123),
                         f'123\n7 {RED}\n8 {NIGHT}\nend\n'.encode('ascii'))
        for finishes in ({'-1': RED}, {'007': RED}, {'2147483648': RED}, {'7': '../../x'}, {'7': True}):
            with self.subTest(finishes=finishes), self.assertRaises(ValueError):
                weapon_finish_snapshot({'matchId': MATCH, 'finishes': finishes}, MATCH, 123)
        with self.assertRaises(ValueError):
            weapon_finish_snapshot(payload, 'b'*32, 123)

    def test_viewer_can_use_private_companion_without_own_loadout(self):
        game = CommunityGame.__new__(CommunityGame)
        with TemporaryDirectory() as folder:
            game.package = Path(folder)
            game.weapon_state = None
            game.lobby = SimpleNamespace(weapon_finishes_supported=True)
            library = game.package/'weapon-library'
            skin = library/'skins'/RED
            skin.mkdir(parents=True)
            for part in ('MI_Body', 'MI_Chamber'):
                (skin/(part+'.uasset')).touch()
            args = []
            game._weapon_options(args, {'matchId': MATCH}, 'watcher')
            self.assertEqual(args, ['--weapon-library', str(library), '--weapon-finish-match', MATCH])
            game.lobby.weapon_finishes_supported = False
            args = []
            game._weapon_options(args, {'matchId': MATCH}, 'watcher')
            self.assertEqual(args, [])

    def test_owned_session_publishes_only_after_pack_mount_and_clears_on_stock(self):
        game = CommunityGame.__new__(CommunityGame)
        game.lobby = SimpleNamespace(weapon_finishes=Mock(return_value={'matchId': MATCH, 'finishes': {'7': RED}}))
        with TemporaryDirectory() as folder:
            root = Path(folder)
            signal = root/'weapon-finishes.status'
            signal.write_bytes(f'verified:{RED}'.encode('ascii'))
            stop = Mock()
            stop.is_set.side_effect = [False, False, False, False, True]
            with patch('community_game.time.time', return_value=123):
                game._poll_weapon_finishes(stop, root, MATCH, None, RED)
            self.assertEqual((root/'weapon-finishes.txt').read_bytes(), f'123\n7 {RED}\nend\n'.encode('ascii'))
            self.assertTrue(game.lobby.weapon_finishes.call_args_list[0].kwargs['update'])
            self.assertFalse(game.lobby.weapon_finishes.call_args_list[1].kwargs['update'])
            self.assertEqual(game.lobby.weapon_finishes.call_args_list[0].kwargs['finish'], RED)
            signal.write_bytes(b'verified')
            game.lobby.weapon_finishes.reset_mock()
            stop.is_set.side_effect = [False, False, True]
            game._poll_weapon_finishes(stop, root, MATCH, None, RED)
            game.lobby.weapon_finishes.assert_called_once_with(MATCH, watch_id=None, update=True, finish=None)
            signal.write_bytes(b'stock')
            game.lobby.weapon_finishes.reset_mock()
            stop.is_set.side_effect = [False]
            game._poll_weapon_finishes(stop, root, MATCH, None, RED)
            game.lobby.weapon_finishes.assert_called_once_with(MATCH, watch_id=None, update=True, finish=None)
            game.lobby.weapon_finishes.reset_mock()
            stop.is_set.side_effect = [False]
            game._poll_weapon_finishes(stop, root, MATCH, 'watcher', None)
            game.lobby.weapon_finishes.assert_not_called()

    def test_public_round_uses_bridge_id_and_checks_round_before_writing(self):
        game = CommunityGame.__new__(CommunityGame)
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        game.package, game.weapon_state = root, None
        game.lobby = SimpleNamespace(weapon_finishes_supported=True, skin_studio_supported=True,
                                     weapon_finishes=Mock())
        public = ('b' * 32, 1)
        argv = []
        game._weapon_options(argv, {'publicRound': public}, None)
        self.assertEqual(argv, ['--weapon-finish-match', public[0]])
        # The next launch may already have updated the game object before this worker runs.
        game.public_round = (public[0], 2)
        (root/'weapon-finishes.status').write_bytes(f'verified:{RED}'.encode('ascii'))
        snapshot = root/'weapon-finishes.txt'
        payload = {'matchId': public[0], 'finishes': {'7': RED}}
        for echo, accepted in (({}, False), ({'round': 2}, False), ({'round': True}, False),
                               ({'round': 1.0}, False), ({'round': 1, 'matchId': MATCH}, False),
                               ({'round': 1}, True)):
            with self.subTest(echo=echo), patch('community_game.time.time', return_value=123):
                game.lobby.weapon_finishes.reset_mock()
                game.lobby.weapon_finishes.return_value = {**payload, **echo}
                stop = Mock()
                stop.is_set.side_effect = [False, False, True]
                game._poll_weapon_finishes(stop, root, MATCH, None, RED, public)
                game.lobby.weapon_finishes.assert_called_once_with(
                    public[0], watch_id=None, update=True, finish=RED, studio=True, round_id=1)
                if accepted:
                    self.assertEqual(snapshot.read_bytes(), f'123\n7 {RED}\nend\n'.encode('ascii'))
                else:
                    self.assertFalse(snapshot.exists())

    def test_legacy_public_host_private_and_observer_keep_original_requests(self):
        game = CommunityGame.__new__(CommunityGame)
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        (root/'weapon-finishes.status').write_bytes(b'verified')
        public = ('b' * 32, 3)
        for capable, watch, context in ((False, None, public), (True, None, None), (True, 'watcher', public)):
            with self.subTest(capable=capable, watch=watch, context=context):
                request = Mock(return_value={'matchId': MATCH, 'finishes': {}})
                game.lobby = SimpleNamespace(skin_studio_supported=capable, weapon_finishes=request)
                stop = Mock()
                stop.is_set.side_effect = [False, False, True]
                game._poll_weapon_finishes(stop, root, MATCH, watch, RED, context)
                request.assert_called_once_with(MATCH, watch_id=watch, update=watch is None, finish=None)

    @staticmethod
    def make_library(directory, finishes):
        entries = []
        for finish in finishes:
            folder = directory/'skins'/finish
            folder.mkdir(parents=True, exist_ok=True)
            for name in ('MI_Body.uasset', 'MI_Chamber.uasset'):
                payload = f'fixture {finish}/{name}'.encode('ascii')
                (folder/name).write_bytes(payload)
                entries.append([f'{finish}/{name}', hashlib.sha256(payload).hexdigest()])
        return len(entries), hashlib.sha256(json.dumps(sorted(entries), separators=(',', ':')).encode()).hexdigest()

    def test_newer_private_library_precedes_a_legacy_library_only_for_shared_finishes(self):
        game = CommunityGame.__new__(CommunityGame)
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        game.package = root/'release'
        game.weapon_state = root/'state'
        game.lobby = SimpleNamespace(weapon_finishes_supported=True)
        saved = game.weapon_state/'weapon-library'
        newer = game.package/'weapon-library'
        self.make_library(saved, (LEGACY,))
        self.make_library(newer, (LEGACY, RED, NIGHT))
        loadout = {'loadout': 527, 'slots': {'1': 1}, 'skin': LEGACY}
        (game.weapon_state/'weapon-loadout.json').write_text(json.dumps(loadout), encoding='ascii')
        args = []
        game._weapon_options(args, {'matchId': MATCH}, None)
        self.assertEqual(args[:4], ['--weapon-library', str(newer), '--weapon-library', str(saved)])
        self.assertEqual(json.loads(args[args.index('--weapon-loadout') + 1]), loadout)
        game.lobby.weapon_finishes_supported = False
        args = []
        game._weapon_options(args, {'matchId': MATCH}, None)
        self.assertEqual(args[:2], ['--weapon-library', str(saved)])
        self.assertEqual(args.count('--weapon-library'), 1)

    def test_champion_pack_coexists_with_legacy_viewer_pack_without_sharing_its_choice(self):
        from player_profile import CHAMPION_WEAPON_PACK, CHAMPION_WEAPON_SKINS

        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        game = CommunityGame.__new__(CommunityGame)
        game.package = root / 'release'
        game.weapon_state = root / 'state'
        game.lobby = SimpleNamespace(weapon_finishes_supported=True)
        champion_library = game.weapon_state / 'weapon-library'
        legacy_library = game.package / 'weapon-library'
        count, legacy_digest = self.make_library(legacy_library, (LEGACY,))
        champion_entries = []
        for skin in CHAMPION_WEAPON_SKINS:
            name = f'{skin}/SK_Champion.uasset'
            path = champion_library / CHAMPION_WEAPON_PACK / name
            path.parent.mkdir(parents=True)
            path.write_bytes(skin.encode('ascii'))
            champion_entries.append([name, hashlib.sha256(path.read_bytes()).hexdigest()])
        champion_digest = hashlib.sha256(json.dumps(sorted(champion_entries), separators=(',', ':')).encode()).hexdigest()
        loadout = {'loadout': 531, 'slots': {'2': 9},
                   'skins': {'1': LEGACY, '446': 'SlalomGold', '9': 'OrbitalStrike'}}
        (game.weapon_state / 'weapon-loadout.json').write_text(json.dumps(loadout), encoding='ascii')
        native = root / 'owned'
        mounts = native / 'Topaz/Content/Community'
        mounts.parent.mkdir(parents=True)
        snapshot = root / 'weapon-finishes.txt'
        template = ('local sharedFinishes = nil -- Starter shared weapon finishes\n'
                    'local choice = nil -- Starter weapon loadout\n'
                    'local starterWeaponSkinChoice = nil -- Starter weapon skin\n'
                    'local starterChampionSkinChoices = nil -- Starter champion weapon skins')
        with (patch('player_profile.WEAPON_SKIN_PACK_SHA256', {count: {legacy_digest}}),
              patch('player_profile.CHAMPION_WEAPON_PACK_SHA256', {champion_digest}), ExitStack() as resources):
            argv = []
            game._weapon_options(argv, {'matchId': MATCH}, None)
            self.assertEqual(argv[:4], ['--champion-weapon-library', str(champion_library),
                                       '--weapon-library', str(legacy_library)])
            self.assertEqual(json.loads(argv[argv.index('--weapon-loadout') + 1]), loadout)
            args = SimpleNamespace(champion_weapon_library=champion_library, weapon_library=[legacy_library],
                                   weapon_finishes=snapshot, weapon_loadout=loadout)
            result = apply_match_weapon_choices(template, args, native, resources)
            self.assertIn(f'local starterWeaponSkinChoice = "{LEGACY}"', result)
            self.assertIn('local starterChampionSkinChoices = {"SlalomGold","OrbitalStrike"}', result)
            self.assertNotIn('OrbitalStrike', result.splitlines()[0])
            self.assertNotIn('SlalomGold', result.splitlines()[0])
            self.assertEqual(snapshot.with_suffix('.status').read_bytes(), f'verified:{LEGACY}'.encode('ascii'))
            self.assertTrue((mounts / 'WeaponSkinsLocal').is_dir())
            self.assertTrue((mounts / CHAMPION_WEAPON_PACK).is_dir())
        self.assertFalse(mounts.exists())

        with (patch('player_profile.WEAPON_SKIN_PACK_SHA256', {count: {legacy_digest}}),
              ExitStack() as resources):
            result = apply_match_weapon_choices(template, args, native, resources)
            self.assertIn(f'local starterWeaponSkinChoice = "{LEGACY}"', result)
            self.assertIn('local starterChampionSkinChoices = nil', result)
            self.assertTrue((mounts / 'WeaponSkinsLocal').is_dir())
            self.assertFalse((mounts / CHAMPION_WEAPON_PACK).exists())
        self.assertFalse(mounts.exists())

    def test_child_falls_back_to_verified_legacy_files_without_advertising_missing_choice(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        game = root/'game'
        (game/'Topaz/Content').mkdir(parents=True)
        corrupt = root/'corrupt'
        self.make_library(corrupt, (LEGACY, RED))
        old = root/'private-legacy'
        count, digest = self.make_library(old, (LEGACY,))
        snapshot = root/'weapon-finishes.txt'
        args = SimpleNamespace(weapon_library=[corrupt, old], weapon_finishes=snapshot,
                               weapon_loadout={'loadout': 527, 'slots': {'1': 1}, 'skin': RED})
        template = ('local sharedFinishes = nil -- Starter shared weapon finishes\n'
                    'local choice = nil -- Starter weapon loadout\n'
                    'local starterWeaponSkinChoice = nil -- Starter weapon skin')
        mounted = game/'Topaz/Content/Community/WeaponSkinsLocal'
        with patch('player_profile.WEAPON_SKIN_PACK_SHA256', {count: {digest}}), ExitStack() as resources:
            result = apply_match_weapon_choices(template, args, game, resources)
            self.assertEqual(available_weapon_skins(mounted), {LEGACY})
            self.assertIn(f'["{LEGACY}"]=true', result)
            self.assertNotIn(RED, result)
            self.assertIn('local starterWeaponSkinChoice = nil', result)
            self.assertIn('["loadout"]=527', result)
            self.assertEqual(snapshot.with_suffix('.status').read_bytes(), b'verified')
        self.assertFalse(mounted.exists())

    def test_materials_are_independent_and_restore_on_expiry_or_ambiguity(self):
        source = (ROOT/'lua/client.lua').read_text(encoding='utf-8')
        begin = source.index('local worldSkinsAvailable = false -- Starter world materials')
        end = source.index('local starterWeaponSkinChoice', begin)
        runtime = source[begin:end]
        marker = 'local sharedFinishes = nil -- Starter shared weapon finishes'
        self.assertEqual(runtime.count(marker), 1)
        config = 'local sharedFinishes={path="fixture",allowed={Glem_Red_Vanguard=true,PandaMonium_Gilded_Fang_Night_Finish=true}}'
        lua = LuaRuntime()
        lua.execute('''
            local function valid(o)
                assert(type(o)~='boolean')
                return o~=nil and o:IsValid()
            end
            local function same_object(a,b) return valid(a) and valid(b) and a==b end
            local function signature() end
            local function report(reason) error(reason) end
            local function material(name)
                return {IsValid=function()return true end,GetFullName=function()return name end}
            end
            local world=material('world')
            local stockMesh=material('SkeletalMesh /Game/Weapons/LightSpinfusor/1p/SK_LightSpinfusor_1p.SK_LightSpinfusor_1p')
            local otherMesh=material('SkeletalMesh Other')
            local function player(ident,bot)
                local pawn=material('pawn')
                pawn.bInitialized=true
                pawn.GetWorld=function()return world end
                pawn.PlayerState=material('player')
                pawn.PlayerState.GetWorld=pawn.GetWorld
                pawn.PlayerState.GetPlayerId=function() return ident end
                pawn.PlayerState.IsABot=function() return bot end
                pawn.PlayerState.r_bDead=false
                local gun=material('gun')
                gun.GetOwner=function()return pawn end
                gun.mesh=stockMesh
                gun.GetSkeletalMeshAsset=function(self)return self.mesh end
                gun.GetNumMaterials=function()return 3 end
                gun.base={[0]=material('stock body'),[1]=material('stock display'),[2]=material('stock chamber')}
                gun.painted={}
                gun.GetMaterial=function(self,i)return self.painted[i] or self.base[i] end
                gun.SetMaterial=function(self,i,value)assert(i==0 or i==2);self.painted[i]=value end
                pawn.GetGunMesh3P=function()return gun end
                return pawn,gun
            end
            local a,gunA=player(7,false)
            local b,gunB=player(8,false)
            local bot,gunBot=player(7,true)
            local actors={a,b,bot}
            local function FindAllOf()return actors end
            local function loaded()
                return {MakeSoftObjectPath=function(_,path)return path end,
                        Conv_SoftObjPathToSoftObjRef=function(_,path)return path end,
                        LoadAsset_Blocking=function(_,path)return material('MaterialInstanceConstant '..path)end}
            end
            local data='123\\n7 Glem_Red_Vanguard\\n8 PandaMonium_Gilded_Fang_Night_Finish\\n9 Annaberries\\nend\\n'
            local stamp=123
            io.open=function()return {read=function()return data end,close=function()end} end
            os.time=function()return stamp end
        ''' + runtime.replace(marker, config) + '''
            local tick=function()starterWeaponSkin.observe_remote(world)end
            -- Even with an approved selection, projected view-model materials
            -- must never be used as a fallback on the world component.
            tick()
            assert(gunA:GetMaterial(0)==gunA.base[0] and gunB:GetMaterial(2)==gunB.base[2])
            worldSkinsAvailable=true
            tick()
            assert(gunA:GetMaterial(0):GetFullName():find('/WeaponSkinsWorld/WeaponSkinsLocal/Glem_Red_Vanguard/',1,true))
            assert(gunB:GetMaterial(2):GetFullName():find('PandaMonium_Gilded_Fang_Night_Finish',1,true))
            assert(gunA:GetMaterial(1)==gunA.base[1] and gunB:GetMaterial(1)==gunB.base[1])
            assert(gunBot:GetMaterial(0)==gunBot.base[0])
            -- A locally selected finish wins even if the shared snapshot is stale
            -- or contains an older entry for this same player.
            local function mine() starterWeaponSkin.observe_remote(world,a,'Moo_Cow') end
            mine()
            assert(gunA:GetMaterial(0):GetFullName():find('/WeaponSkinsWorld/WeaponSkinsLocal/Moo_Cow/',1,true))
            assert(gunA:GetMaterial(2):GetFullName():find('/Moo_Cow/MI_Chamber.',1,true))
            assert(gunA:GetMaterial(1)==gunA.base[1])
            stamp=129
            mine()
            assert(gunB:GetMaterial(0)==gunB.base[0] and gunA:GetMaterial(0)~=gunA.base[0])
            a.PlayerState.r_bDead=true
            mine()
            assert(gunA:GetMaterial(0)==gunA.base[0] and gunA:GetMaterial(2)==gunA.base[2])
            a.PlayerState.r_bDead=false
            stamp=123
            tick()
            local duplicate,dupGun=player(7,false)
            table.insert(actors,duplicate)
            tick()
            assert(gunA:GetMaterial(0)==gunA.base[0] and dupGun:GetMaterial(0)==dupGun.base[0])
            assert(gunB:GetMaterial(2)~=gunB.base[2])
            table.remove(actors)
            tick()
            assert(gunA:GetMaterial(0)~=gunA.base[0])
            gunA.mesh=otherMesh
            tick()
            assert(gunA.painted[0]==nil and gunB:GetMaterial(2)~=gunB.base[2])
            gunA.mesh=stockMesh
            tick()
            assert(gunA:GetMaterial(0)~=gunA.base[0])
            local replacement,replacementGun=player(7,false)
            actors={replacement,b,bot}
            tick()
            assert(gunA:GetMaterial(0)==gunA.base[0] and replacementGun:GetMaterial(0)~=replacementGun.base[0])
            stamp=129
            tick()
            assert(replacementGun:GetMaterial(0)==replacementGun.base[0] and gunB:GetMaterial(2)==gunB.base[2])
        ''')
