"""Exercise the private and remote paths, including the real Lua projection on fake components."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

from lupa.lua54 import LuaRuntime
from client_entry import apply_match_weapon_choices
from community_game import CommunityGame
from skin_contract import TARGETS, validate_designs
from skin_session import _poll, remote_snapshot, write_snapshot
from skin_studio import SkinLibrary
from tools.build_client_release import RELEASE_FILES

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'experimental/direct-hosting/src'))
from direct_client import DirectClient, WEAPON_EQUIP_OPTIONS

MATCH = '8' * 32
RED = dict(target='weapon:1', base='#FF0000', accent='#0000FF', glow=10, metallic=50, decal='star')
BLUE = dict(RED, base='#0000FF')


class StudioTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.state = self.root / 'state'
        self.library = SkinLibrary(self.state)
        self.lobby = SimpleNamespace(weapon_finishes=Mock(return_value={
            'matchId': MATCH, 'designs': {'0': [BLUE]}, 'canShareDesigns': True,
        }), can_share_designs=False, official_skins=())

    def poll(self, remote, watch=None, legacy=()):
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = lambda _: setattr(stop.is_set, 'return_value', True)
        _poll(stop, self.root, self.lobby, self.state, ROOT, MATCH, None, watch, remote, legacy)

    def test_exhaustive_targets_and_bounds(self):
        items = {f'weapon:{v[2]}' for options in WEAPON_EQUIP_OPTIONS.values() for v in options.values()}
        self.assertEqual(TARGETS, items | {'armor:light', 'armor:medium', 'armor:heavy'})
        choices = [dict(RED, target=k) for k in TARGETS]
        response = {'matchId': MATCH, 'round': 2, 'designs': {str(2**31-i-1): choices for i in range(64)}}
        write_snapshot(self.root / 'full.txt', remote_snapshot(response, MATCH, 2, {}))
        for bad in ([RED, RED], [dict(RED, glow=True)], [dict(RED, metallic=101)], [dict(RED, base='#aabbcc\n')],
                    [dict(RED, target='weapon:0')], [dict(RED, path='a')], [dict(RED, official='valid')],
                    [{'target':'armor:heavy', 'official':'../other'}], [None]):
            with self.assertRaises(ValueError):
                validate_designs(bad)
        for match, number in ((MATCH, 1), ('a'*32, 2), (MATCH, None)):
            with self.assertRaises(ValueError):
                remote_snapshot(response, match, number, {})

    def test_mount_before_use_and_never_send_local_designs_or_names(self):
        self.library.put('Private name', RED, equip=True)
        self.poll(True)
        self.lobby.weapon_finishes.assert_not_called()
        (self.root/'studio.ready').touch()
        self.poll(False)
        self.lobby.weapon_finishes.assert_not_called()
        self.assertIn('self weapon:1 FF0000', (self.root/'studio-local.txt').read_text())
        self.poll(True)
        self.assertEqual(self.lobby.weapon_finishes.call_args.kwargs['designs'], [])
        self.library.put('Private name', RED, equip=True, shared=True)
        self.lobby.can_share_designs = False
        self.poll(True)
        self.assertEqual(self.lobby.weapon_finishes.call_args.kwargs['designs'], [])
        self.poll(True)
        self.assertEqual(self.lobby.weapon_finishes.call_args.kwargs['designs'], [RED])
        self.poll(True, legacy={'weapon:1'})
        self.assertEqual(self.lobby.weapon_finishes.call_args.kwargs['designs'], [])
        self.poll(True, 'watch')
        self.assertIsNone(self.lobby.weapon_finishes.call_args.kwargs['designs'])

    def test_official_resolves_only_from_local_trusted_catalog(self):
        official = {'target':'weapon:1','official':'s1'}
        response = {'matchId': MATCH, 'designs': {'7':[official]}}
        self.assertEqual(remote_snapshot(response, MATCH, None, {}), [])
        self.assertEqual(remote_snapshot(response, MATCH, None, {'s1':{'design':dict(RED, target='weapon:2')}}), [])
        self.assertIn('7 weapon:1 FF0000', remote_snapshot(response, MATCH, None, {'s1':{'design':RED}})[0])

    def test_owned_official_equip_and_preview_are_independent_of_custom_sharing(self):
        (self.root/'studio.ready').touch()
        official = {'target': 'weapon:1', 'official': 's1'}
        self.library.put('Premium', official, equip=True, shared=True)
        catalog = {'s1': {'name': 'Premium', 'design': RED, 'requiresGrant': True}}
        response = {'matchId': MATCH, 'designs': {'7': [official]}}
        self.assertIn('7 weapon:1 FF0000', remote_snapshot(response, MATCH, None, catalog)[0])
        with patch('official_skins.official_designs', return_value=catalog):
            local = self.root/'studio-local.txt'
            for ids, active in [((), False), (('s1',), True), ((), False)]:
                self.lobby.official_skins = ids
                self.poll(False)
                self.assertEqual('weapon:1' in local.read_text(), active)
                self.poll(True)
                sent = self.lobby.weapon_finishes.call_args.kwargs['designs']
                self.assertEqual(sent, [official] if active else [])
            self.library.put('Free for me', BLUE, equip=True)
            self.poll(False)
            self.assertIn('self weapon:1 0000FF', local.read_text())

    def test_staging_verifies_exact_bytes_and_only_signals_owned_game(self):
        src = self.state/'weapon-library/SkinStudio'
        src.mkdir(parents=True)
        (src/'a').write_bytes(b'pinned')
        self.enterContext(patch('skin_materials.STUDIO_SHA256', {'a':sha256(b'pinned').hexdigest()}))
        bad = self.root/'old'/'SkinStudio'
        bad.mkdir(parents=True)
        (bad/'a').write_bytes(b'bad')
        import json
        (self.state/'weapon-library.json').write_text(json.dumps({'directory':str(bad.parent)}))
        package = ROOT
        game = CommunityGame.__new__(CommunityGame)
        game.weapon_state, game.package, game.lobby = self.state, package, self.lobby
        argv = []
        game._weapon_options(argv, {}, None)
        self.assertEqual(argv, ['--studio-library', str(src)])
        args = SimpleNamespace(studio_artifacts=self.root, studio_library=src)
        native = self.root/'game'
        (native/'Topaz/Content').mkdir(parents=True)
        template = (ROOT/'lua/client.lua').read_text(encoding='utf8')
        dest = native/'Topaz/Content/Community/SkinStudio'
        with ExitStack() as resources:
            result = apply_match_weapon_choices(template, args, native, resources)
            self.assertEqual((dest/'a').read_bytes(), b'pinned')
            self.assertIn('skin_studio.lua', result)
        self.assertFalse(dest.exists())
        (self.root/'studio.ready').unlink()
        (src/'a').write_bytes(b'changed')
        with ExitStack() as resources:
            self.assertEqual(apply_match_weapon_choices(template, args, native, resources), template)
        self.assertFalse((self.root/'studio.ready').exists())
        self.assertFalse(dest.exists())
        for name in ['official_skins.py','skin_studio.py','skin_materials.py','skin_contract.py',
                     'skin_session.py','lua/skin_studio.lua']:
            self.assertEqual(RELEASE_FILES[name], name)

    def test_release_has_all_reviewed_material_pins(self):
        from official_skins import MATERIALS
        from skin_materials import STUDIO_SHA256
        self.assertEqual({'SkinStudio/' + name for name in STUDIO_SHA256}, set(MATERIALS))
        for digest in STUDIO_SHA256.values():
            self.assertRegex(digest, r'^[a-f0-9]{64}$')

    def test_projection_isolated_owners_and_expiry(self):
        local = self.root/'studio-local.txt'
        remote = self.root/'studio-remote.txt'
        local.write_text('100\nself weapon:1 FF0000 FFFFFF 0 25 1\nself armor:light FF0000 FFFFFF 0 25 1\nend\n', newline='\n')
        remote.write_text('100\n1 weapon:1 00FF00 FFFFFF 0 25 2\n2 weapon:1 0000FF FFFFFF 50 5 3\nend\n', newline='\n')
        runtime = LuaRuntime()
        factory = runtime.execute((ROOT/'lua/skin_studio.lua').read_text())
        runtime.globals().factory = factory
        runtime.globals().folder = self.root.as_posix()
        runtime.execute("""
        local now=100
        os.time=function()return now end
        local function valid(v)return v~=nil end
        local function same(a,b)return a~=nil and a==b end
        local world,stock,ammo={},{},{}
        local function named(name)return {GetFullName=function()return name end}end
        local mesh=named('SkeletalMesh /Game/Weapons/LightSpinfusor/1p/SK_x.SK_x')
        local function part(id,pawn)
            return {[0]=stock,[1]=ammo,GetOwner=function()return pawn end,
                GetSkeletalMeshAsset=function()return mesh end, GetAddress=function()return id end,
                GetNumMaterials=function()return 2 end,GetMaterial=function(s,i)return s[i] end,
                SetMaterial=function(s,i,m)assert(i==0);s[i]=m end}
        end
        local function make(id)
            local ps={r_bDead=false,IsABot=function()return false end,GetPlayerId=function()return id end,
                      GetWorld=function()return world end}
            local pawn={PlayerState=ps,bInitialized=true,GetWorld=ps.GetWorld,
                        GetClass=function()return named('BP_TopazCharacter_Light_C')end}
            pawn.FP_Gun=part(id*10,pawn)
            pawn.gun,pawn.body=part(id*10+1,pawn),part(id*10+2,pawn)
            function pawn:GetGunMesh3P()return self.gun end
            function pawn:GetMesh3P()return self.body end
            return pawn
        end
        local a,b=make(1),make(2)
        local people={a,b}
        FindAllOf=function()return people end
        FName=function(n)return n end
        local function set(s,k,v)s[k]=v end
        local lib={CreateDynamicMaterialInstance=function(_,part,parent)
            return {SetVectorParameterValue=set,SetScalarParameterValue=set,
                    shader=parent:GetFullName():match('%.(%w+_%w+)$')}
        end,Conv_SoftObjPathToSoftObjRef=function(s,x)return x end,
        MakeSoftObjectPath=function(s,x)return x end,LoadAsset_Blocking=function(s,x)return named('Material '..x)end}
        StaticFindObject=function()return lib end
        local frame
        ExecuteInGameThreadAfterFrames=function(n,callback) assert(n==1 and not frame); frame=callback end
        local function step()
            local old=assert(frame)
            frame=nil
            old()
        end
        local function view(pc,scene)
            assert(scene==world)
            if not pc.Pawn or pc.Pawn.PlayerState.r_bDead or pc.transition then return end
            return pc.third and 'third' or 'first'
        end
        local paint=factory(folder,valid,same,error,view)
        local pc={Pawn=a,third=false,GetWorld=function()return world end}
        paint(pc,world,true)
        assert(a.FP_Gun[0].shader=='M_StudioFirst' and a.gun[0].shader=='M_StudioBody')
        assert(a.body[0].shader=='M_StudioBody' and b.gun[0].shader=='M_StudioBody')
        assert(a.FP_Gun[0].StudioBase.R==1 and a.body[0].StudioBase.R==1)
        assert(b.gun[0].StudioBase.B==1 and b.gun[0].StudioDecal==3)
        assert(b.FP_Gun[0]==stock and b.body[0]==stock and a.gun[1]==ammo)
        step()
        assert(a.FP_Gun[0].shader=='M_StudioFirst')
        pc.third=true; step()
        assert(a.FP_Gun[0]==stock and a.gun[0].shader=='M_StudioBody' and not frame)
        people[3]=make(2); now=101; paint(pc,world,true); assert(b.gun[0]==stock)
        assert(a.FP_Gun[0]==stock and a.gun[1]==ammo)
        pc.third=false
        people[3]=nil; now=102; paint(pc,world,true); assert(b.gun[0]~=stock)
        a.PlayerState.r_bDead=true; step()
        assert(a.FP_Gun[0]==stock and not frame)
        a.PlayerState.r_bDead=false
        -- The two camera paths can point at the very same native component.
        local originalGun,armor,remote=a.gun,a.body[0],b.gun[0]
        a.gun=a.FP_Gun
        pc.third=true; now=103; paint(pc,world,true)
        local third=a.gun[0]
        assert(third.shader=='M_StudioBody' and originalGun[0]==stock)
        now=104; paint(pc,world,true); assert(a.gun[0]==third)
        pc.third=false; now=105; paint(pc,world,true)
        assert(a.gun[0].shader=='M_StudioFirst' and a.gun[0].StudioBase.R==1)
        pc.transition=true; step()
        assert(a.gun[0]==stock and not frame)
        pc.transition=false; pc.third=true; now=106; paint(pc,world,true)
        assert(a.gun[0].shader=='M_StudioBody' and a.gun[1]==ammo)
        assert(a.body[0]==armor and b.gun[0]==remote and b.FP_Gun[0]==stock)
        now=108; paint(pc,world,true)
        assert(b.gun[0]==stock and a.gun[0]==stock and a.FP_Gun[0]==stock and a.body[0]==stock)
        pc.third=false
        mesh=named('SkeletalMesh /Game/Weapons/Minigun/1p/SK_Minigun_1p.SK_Minigun_1p')
        for _,row in ipairs({{'Light',448},{'Medium',8},{'Heavy',449}}) do
            a.GetClass=function()return named('BP_TopazCharacter_'..row[1]..'_C')end
            now=now+1
            local f=assert(io.open(folder..'/studio-local.txt','wb'))
            f:write(now,'\\nself weapon:',row[2],' FFFFFF 000000 10 10 0\\nend\\n');f:close()
            paint(pc,world,true)
            assert(a.FP_Gun[0].StudioBase.R==1)
            if row[1]=='Medium' then
                local old=mesh
                mesh=named('SkeletalMesh /Game/Weapons/Thumper/1p/SK_Thumper_1p.SK_Thumper_1p')
                step()
                assert(a.FP_Gun[0]==nil and not frame)
                mesh=old
                a.FP_Gun[0]=stock
            else
                pc.Pawn=nil; step(); pc.Pawn=a
                assert(a.FP_Gun[0]==stock and not frame)
            end
        end
        """)

    def test_direct_request_is_additive(self):
        lobby = DirectClient.__new__(DirectClient)
        lobby._request = Mock()
        lobby.weapon_finishes(MATCH)
        lobby._request.assert_called_once_with('weapon-finishes', {'matchId': MATCH}, use_lobby_token=False)
        lobby.skin_studio_supported = True
        lobby.weapon_finishes(MATCH, studio=True, round_id=12, designs=[RED])
        self.assertEqual(lobby._request.call_args.args[1],
                         {'matchId': MATCH, 'round':12,'studio':True, 'designs':[RED]})
