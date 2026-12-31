"""Verify that Starter weapon preferences use inventory supplied by the native game."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from client_entry import apply_weapon_loadout
from player_profile import (CHAMPION_WEAPON_PACK, CHAMPION_WEAPON_SKINS, available_champion_weapon_skins,
                            load_weapon_loadout, staged_weapon_skin, validated_weapon_loadout,
                            weapon_library_directories)


class WeaponLoadoutTest(unittest.TestCase):
    def test_profile_loads_only_the_bounded_native_loadout(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'weapons.json'
            options = {'loadout': 531, 'slots': {'1': 380, '3': 32}}
            path.write_text(json.dumps(options), encoding='utf-8')
            self.assertEqual(load_weapon_loadout(path), options)
            for invalid in [
                {'loadout': True, 'slots': {'1': 10}},
                {'loadout': 1, 'slots': {'4': 10}},
                {'loadout': 1, 'slots': {'2': 'unsafe'}},
                {'loadout': 1, 'slots': {}},
            ]:
                with self.assertRaisesRegex(ValueError, 'Invalid weapon loadout'):
                    validated_weapon_loadout(invalid)
            path.write_bytes(b'{'*1025)
            self.assertEqual(load_weapon_loadout(path), {})

    def test_versioned_release_can_use_base_starter_library(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            state = home/'state'
            state.mkdir()
            saved = home/'selected-library'
            (state/'weapon-library.json').write_text(
                json.dumps({'directory': str(saved)}), encoding='utf-8')
            base = home/'Client Files'
            base.mkdir()
            launcher = base/'clan_wars_windows.pyw'
            launcher.touch()
            release = home/'releases'/'test-v2026.12.01.004'
            release.mkdir(parents=True)

            preferred = [saved, state/'weapon-library', release/'weapon-library']
            self.assertEqual(weapon_library_directories(state, release/'weapon-library'),
                             [*preferred, base/'weapon-library'])
            self.assertEqual(weapon_library_directories(state, base/'weapon-library'),
                             [*preferred[:2], base/'weapon-library'])

            launcher.unlink()
            self.assertEqual(weapon_library_directories(state, release/'weapon-library'), preferred)

    def test_skin_is_bound_only_to_the_native_light_spinfusor(self):
        source = (Path(__file__).resolve().parent/'lua/client.lua').read_text(encoding='utf8')
        choice = {'loadout': 527, 'slots': {'1': 1}, 'skin': 'PandaMonium_Gilded_Fang'}
        self.assertEqual(validated_weapon_loadout(choice), choice)
        bound = apply_weapon_loadout(source, choice)
        self.assertIn('local starterWeaponSkinChoice = "PandaMonium_Gilded_Fang"', bound)
        self.assertIn('local choice = {["loadout"]=527,["slots"]={["1"]=1}}', bound)
        for skin in ('PandaMonium_Gilded_Fang_Night_Finish', 'Glem_Red_Vanguard'):
            with self.subTest(skin=skin):
                self.assertIn(f'local starterWeaponSkinChoice = "{skin}"',
                              apply_weapon_loadout(source, dict(choice, skin=skin)))
        self.assertIn('local starterWeaponSkinChoice = nil', apply_weapon_loadout(
            source, {'loadout': 527, 'slots': {'1': 1}}))
        for selection in (dict(choice, loadout=531), dict(choice, slots={'1': 3}),
                          dict(choice, skin='../../untrusted')):
            with self.subTest(selection=selection), self.assertRaisesRegex(ValueError, 'requires the Light Spinfusor'):
                validated_weapon_loadout(selection)

    def test_independent_finishes_validate_per_weapon_and_can_launch_without_slots(self):
        source = (Path(__file__).resolve().parent/'lua/client.lua').read_text(encoding='utf-8')
        choice = {'skins': {'1': 'Moo_Cow', '446': 'SlalomGold', '9': 'OrbitalStrike'}}
        bound = apply_weapon_loadout(source, choice)
        self.assertIn('local choice = nil', bound)
        self.assertIn('local starterWeaponSkinChoice = "Moo_Cow"', bound)
        self.assertIn('local starterChampionSkinChoices = {"SlalomGold","OrbitalStrike"}', bound)
        for bad in ({'9': 'SlalomGold'}, {'1': ['Moo_Cow']}, {'999': 'Unknown'}):
            with self.assertRaisesRegex(ValueError, 'Invalid weapon skins'):
                validated_weapon_loadout({'skins': bad})

    def test_champion_pack_is_detected_and_restored_only_when_all_files_verify(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pack = root / 'library' / CHAMPION_WEAPON_PACK
            game = root / 'game'
            content = game / 'Topaz/Content'
            content.mkdir(parents=True)
            entries = []
            for skin, (_, _, loadout, slot, item) in CHAMPION_WEAPON_SKINS.items():
                mesh = pack / skin / 'SK_Champion.uasset'
                mesh.parent.mkdir(parents=True)
                data = skin.encode()
                mesh.write_bytes(data)
                entries.append([mesh.relative_to(pack).as_posix(), hashlib.sha256(data).hexdigest()])
                choice = {'loadout': loadout, 'slots': {str(slot): item}, 'skin': skin}
                self.assertEqual(validated_weapon_loadout(choice), choice)
                with self.assertRaisesRegex(ValueError, 'requires'):
                    validated_weapon_loadout(dict(choice, slots={str(slot): item + 1}))
            digest = hashlib.sha256(json.dumps(sorted(entries), separators=(',', ':')).encode()).hexdigest()
            library = pack.parent
            self.assertEqual(available_champion_weapon_skins(library), {})
            with patch('player_profile.CHAMPION_WEAPON_PACK_SHA256', {digest}):
                self.assertEqual(available_champion_weapon_skins(library), CHAMPION_WEAPON_SKINS)
                with staged_weapon_skin(library, game, 'SlalomGold'):
                    self.assertEqual(
                        (content / 'Community' / CHAMPION_WEAPON_PACK / 'SlalomGold/SK_Champion.uasset').read_bytes(),
                        b'SlalomGold',
                    )
                self.assertFalse((content / 'Community').exists())
                mesh.write_bytes(b'tampered')
                self.assertEqual(available_champion_weapon_skins(library), {})
                with self.assertRaisesRegex(ValueError, 'verified'):
                    with staged_weapon_skin(library, game, 'SlalomGold'):
                        self.fail('An invalid cook was staged.')
                self.assertFalse((content / 'Community').exists())

    def test_skin_reapplies_after_native_equip_and_rolls_back_failed_binding(self):
        from lupa import LuaRuntime

        source = (Path(__file__).resolve().parent/'lua/client.lua').read_text(encoding='utf-8')
        binding = source[source.index('local starterWeaponSkin=(function()'):
                         source.index('local starterWeaponSkinChoice = nil')]
        setup = """
            local body = 'stock body'
            local ammo = 'native ammo'
            local chamber = 'stock chamber'
            local writes = 0
            local materialSlots = {body, ammo, chamber}
            local appearancePath = '/Game/Topaz/Abilities/Weapons/LightSpinfusor/AV_Topaz_LightSpinfusor.AV_Topaz_LightSpinfusor'
            local skinPath = '/Game/Community/WeaponSkinsLocal/PandaMonium_Wild/'
            local av = {GetFullName=function() return 'ValDeviceAudioVisual '..appearancePath end}
            av.MaterialOverrides1P = setmetatable({GetArrayNum=function() return 3 end}, {
                __index=function(_, i) return materialSlots[i] end,
                __newindex=function(_, i, value)
                    assert(i == 1 or i == 3)
                    materialSlots[i] = value
                    writes = writes + 1
                end,
            })
            local assets = {}
            function av:GetMaterialOverride1P(slot)
                if rejectChamber and slot == 2 then return nil end
                return assets[materialSlots[slot+1]]
            end
            local function valid(value) return value ~= nil end
            local function same_object(a, b) return a == b end
            local function signature() end
            local function report(line) message = line end
            local queued
            local function IsInGameThread() return true end
            local function ExecuteInGameThreadAfterFrames(frames, callback)
                assert(frames == 1 and not queued)
                queued = callback
            end
            local function run_frame()
                local callback = assert(queued)
                queued = nil
                callback()
            end
            local function StaticFindObject(path) assert(path == appearancePath); return av end
            local function loaded()
                return {MakeSoftObjectPath=function(_, path) return path end,
                        Conv_SoftObjPathToSoftObjRef=function(_, path) return path end,
                        LoadAsset_Blocking=function(_, path)
                            local material = {GetFullName=function() return 'MaterialInstanceConstant '..path end}
                            assets[path] = material
                            return material
                        end}
            end
        """
        check = """
            starterWeaponSkin.prepare('PandaMonium_Wild')
            starterWeaponSkin.prepare('PandaMonium_Wild')
            assert(materialSlots[2] == ammo)
            if rejectChamber then
                assert(materialSlots[1] == body and materialSlots[3] == chamber and writes == 4)
                assert(message:find('WEAPON_SKIN_UNAVAILABLE', 1, true))
            else
                assert(materialSlots[1] == skinPath..'MI_Body.MI_Body')
                assert(materialSlots[3] == skinPath..'MI_Chamber.MI_Chamber' and writes == 2)
                assert(message:find('WEAPON_SKIN_BOUND', 1, true))
                local expectedBody = av:GetMaterialOverride1P(0)
                local chamberMID = {Parent=av:GetMaterialOverride1P(2)}
                local parts = {[0]=body, [1]=ammo, [2]=chamberMID}
                local lightMesh = {GetFullName=function()
                    return 'SkeletalMesh /Game/Weapons/LightSpinfusor/1p/SK_LightSpinfusor_1p.SK_LightSpinfusor_1p'
                end}
                local otherMesh = {GetFullName=function() return 'other mesh' end}
                local gun = {SkeletalMesh=lightMesh}
                local changes = 0
                function gun:GetNumMaterials() return 3 end
                function gun:GetMaterial(index) return parts[index] end
                function gun:SetMaterial(index, material)
                    assert(index == 0 or index == 2)
                    parts[index] = material
                    changes = changes + 1
                end
                local pc = {Pawn={bInitialized=true, FP_Gun=gun}, world={},PlayerState={r_bDead=false}}
                local pawn=pc.Pawn
                pawn.Controller,pawn.PlayerState=pc,pc.PlayerState
                function pawn:GetWorld() return pc.world end
                function pawn:IsAlive() return true end
                function gun:GetOwner() return pawn end
                function pc:GetViewTarget() return pawn end
                function pc:IsThirdPerson() return self.third==true end
                pawn.FirstPersonCameraComponent={GetOwner=gun.GetOwner,K2_GetComponentLocation=function()return {X=0,Y=0,Z=0} end}
                pc.PlayerCameraManager={GetCameraLocation=pawn.FirstPersonCameraComponent.K2_GetComponentLocation}
                function pc:GetWorld() return self.world end
                starterWeaponSkin.watch(pc, 'PandaMonium_Wild')
                starterWeaponSkin.watch(pc, 'PandaMonium_Wild')
                assert(parts[0] == expectedBody and changes == 1)
                run_frame()
                assert(changes == 1)
                gun.SkeletalMesh = otherMesh
                run_frame()
                assert(parts[0] == nil and changes == 2)
                parts[0] = 'native secondary'
                run_frame()
                assert(parts[0] == 'native secondary' and changes == 2)
                gun.SkeletalMesh, parts[0] = lightMesh, body
                run_frame()
                assert(parts[0] == expectedBody and changes == 3)
                assert(parts[1] == ammo and parts[2] == chamberMID)
                -- Unequip projected overrides while watching another life or a third-person camera.
                pc.third=true
                run_frame()
                assert(parts[0]==body and parts[1]==ammo and parts[2]~=chamberMID)
                -- Native equip can pre-populate both projected slots without any watcher writes.
                parts[0],parts[2]=expectedBody,chamberMID
                run_frame()
                assert(parts[0]~=expectedBody and parts[2]~=chamberMID)
                pc.third=false
                run_frame()
                assert(parts[0]==expectedBody and parts[1]==ammo and parts[2]==chamberMID)
                pc.PlayerState.r_bDead=true
                run_frame()
                assert(parts[0]~=expectedBody)
                pc.world = {}
                run_frame()
                assert(not queued)
            end
        """
        for reject_chamber in (False, True):
            with self.subTest(reject_chamber=reject_chamber):
                lua = LuaRuntime()
                lua.globals().rejectChamber = reject_chamber
                lua.execute(setup + binding + check)

    def test_champion_overlay_keeps_retail_gun_and_restores_it_on_switch(self):
        from lupa.lua54 import LuaRuntime

        script = (Path(__file__).resolve().parent / 'lua/client.lua').read_text(encoding='utf-8')
        start = script.index('local starterWeaponSkin=(function()')
        end = script.index('local starterWeaponSkinChoice =', start)
        fixture = '''
            local weapon, skin, matching, scenario = ...
            local worldSkinsAvailable=scenario and scenario~='uninstalled' and scenario~='shared-fallback'
            local function valid(value) return type(value)=='table' end
            local function same_object(a,b) return a==b end
            local function signature(...) end
            local function FName(name) return name end
            local function StaticFindObject(path) return {} end
            local function IsInGameThread() return true end
            local queued
            local function ExecuteInGameThreadAfterFrames(_,fn) queued=fn end
            local log={}
            local function report(message) table.insert(log,message) end
            local function mesh(name)
                return {GetFullName=function() return 'SkeletalMesh '..name end}
            end
            local library = {
                LoadAsset_Blocking=function(_, path)
                    if scenario=='missing' and path:find('/WeaponSkinsWorld/',1,true) then return nil end
                    if path:find('/M_',1,true) then
                        return {GetFullName=function() return 'Material '..path end}
                    end
                    return mesh(path)
                end,
                Conv_SoftObjPathToSoftObjRef=function(_, path) return path end,
                MakeSoftObjectPath=function(_, path) return path end,
            }
            local function loaded(...) return library end
        '''
        verify = '''
            local world = {}
            local pawn={bInitialized=true, GetWorld=function() return world end}
            local stockMesh=mesh('/Game/Weapons/'..weapon..'/1p/SK_'..weapon..'_1p.SK_'..weapon..'_1p')
            local stockDisplay={}
            local gun={
                SkeletalMesh=stockMesh, visible=true,
                VisibilityBasedAnimTickOption=1,
                GetMaterial=function(_,i) assert(i==1); return stockDisplay end,
                GetBoneIndex=function(_,name) return matching and 0 or -1 end,
                IsVisible=function(self) return self.visible end,
                SetVisibility=function(self,value) self.visible=value end,
            }
            local third,eyeOffset,position=false,0,0
            local function eye()return {X=position,Y=0,Z=180}end
            local function attach(actor,fp)
                actor.FP_Gun=fp
                actor.IsAlive=function(self)return not self.dead end
                fp.GetOwner=function()return actor end
                actor.FirstPersonCameraComponent={GetOwner=fp.GetOwner,K2_GetComponentLocation=eye}
            end
            attach(pawn,gun)
            local native=setmetatable({
                visible=true, VisibilityBasedAnimTickOption=2, display={},
                GetMaterial=function(self,i) assert(i==1); return self.display end,
                GetSkeletalMeshAsset=function(self) return self.SkeletalMesh end,
                GetOwner=function() return scenario=='foreign' and {} or pawn end,
            },{__index=gun})
            pawn.GetGunMesh3P=function() return scenario=='shared-fallback' and gun or native end
            local overlay={
                GetOwner=function() return pawn end,
                SetCollisionEnabled=function(_,value) assert(value==0) end,
                SetCastShadow=function(_,value) assert(value==false) end,
                SetBoundsScale=function(_,value) assert(value==6) end,
                GetMaterialIndex=function(_, name)
                    local slots={
                        Championship_enamel_and_engraved_gold=0, Champions_engraving=1,
                        Polished_trophy_brass=2, Telemetry_glass=3, Emerald_disc_chamber=4, Body=0,
                    }
                    return slots[name] or -1
                end,
                SetSkeletalMeshAsset=function(self,value) self.SkeletalMesh=value end,
                SetLeaderPoseComponent=function(self,leader,refresh,tick)
                    assert(leader==self.parent and refresh and not tick)
                end,
                K2_AttachToComponent=function(self,parent,socket,x,y,z,weld)
                    assert(socket=='None' and x==2 and y==2 and z==2 and not weld)
                    self.parent=parent
                    return parent==(third and native or gun)
                end,
                SetVisibility=function(self,value) self.visible=value end,
                IsVisible=function(self) return self.visible end,
                materials={},
                SetMaterial=function(self,slot,value) self.materials[slot]=value end,
                GetMaterial=function(self,slot) return self.materials[slot] end,
                GetNumBones=function() return 1 end,
                GetBoneName=function() return 'R_WEP_root' end,
                K2_DestroyComponent=function(self) self.destroyed=true end,
            }
            pawn.FP_Gun=gun
            pawn.AddComponentByClass=function() return overlay end
            local controller={Pawn=pawn,GetWorld=function() return world end,IsThirdPerson=function() return third end}
            local ps={r_bDead=false,PawnPrivate=pawn}
            controller.PlayerState,pawn.PlayerState,pawn.Controller=ps,ps,controller
            controller.GetViewTarget=function(self)return self.target or self.Pawn end
            controller.PlayerCameraManager={GetCameraLocation=function()return {X=eyeOffset,Y=0,Z=180} end}
            championWeaponSkin.watch(controller,{"SlalomGold", "OrbitalStrike", skin})
            if not matching then
                assert(overlay.destroyed and gun.visible and queued)
                return log[1]
            end
            assert(overlay.visible and not gun.visible)
            assert(overlay.materials[3]==stockDisplay and gun.SkeletalMesh==stockMesh)
            if skin:sub(1,7)=='custom:' then
                local root='/Game/Community/CustomWeaponSkins/'..skin:sub(8)..'/'
                assert(overlay.materials[0]:GetFullName()=='Material '..root..'M_Body.M_Body')
                assert(overlay.SkeletalMesh:GetFullName()=='SkeletalMesh '..root..'SK_Custom.SK_Custom')
            else
                assert(overlay.materials[0]:GetFullName():find('/M_Championship_enamel',1,true))
            end
            if scenario then
                local latest
                pawn.AddComponentByClass=function()
                    latest=setmetatable({visible=false,destroyed=false,materials={}}, {__index=overlay})
                    return latest
                end
                if scenario=='skiing' then
                    -- Camera manager can still contain the previous frame while skiing.
                    for i=1,5 do
                        eyeOffset,position=position,position+120
                        queued()
                        assert(overlay.visible and not overlay.destroyed and not latest)
                        assert(starterWeaponSkin.view(controller,world)=='first','second skin check disagreed')
                    end
                    eyeOffset=position-350
                    queued()
                    assert(overlay.destroyed and not overlay.visible)
                    return log[1]
                elseif scenario=='shared-fallback' then
                    third=true
                    queued()
                    assert(overlay.destroyed and gun.visible and not latest,'shared stock gun hidden in third person')
                    third=false
                    queued()
                    assert(latest.visible and latest.parent==gun and not gun.visible)
                    return log[1]
                elseif scenario=='view-read' then
                    local original=controller.GetViewTarget
                    controller.GetViewTarget=function()error('camera being replaced')end
                    local frame=queued; queued=nil; frame()
                    assert(not overlay.visible and not gun.visible and queued)
                    controller.GetViewTarget=original
                    queued()
                    assert(latest.visible and latest.parent==gun and not gun.visible)
                    return log[1]
                end
                if scenario=='death' or scenario=='lost-state' or scenario=='swapped' or scenario=='blend'
                    or scenario=='unpossessed' or scenario=='inactive' or scenario=='detached' then
                    if scenario=='lost-state' then pawn.PlayerState=nil; ps.r_bDead=true
                    elseif scenario=='death' then ps.r_bDead=true
                    elseif scenario=='swapped' then controller.target={}
                    elseif scenario=='blend' then eyeOffset=300
                    elseif scenario=='unpossessed' then controller.Pawn=nil
                    elseif scenario=='inactive' then pawn.dead=true
                    else pawn.Controller=nil end
                    queued()
                    assert(overlay.destroyed and not overlay.visible and not latest,'projected skin survived transition')
                    assert(not gun.visible and gun.VisibilityBasedAnimTickOption==1,'outgoing view model reappeared')
                    if scenario=='death' or scenario=='lost-state' or scenario=='unpossessed' then
                        controller.Pawn=nil
                        queued()
                        third=true
                        pawn={bInitialized=true,GetWorld=pawn.GetWorld,AddComponentByClass=pawn.AddComponentByClass,
                              GetGunMesh3P=pawn.GetGunMesh3P,PlayerState=ps,Controller=controller}
                        local replacement=setmetatable({visible=true},{__index=gun})
                        attach(pawn,replacement)
                        controller.Pawn,ps.PawnPrivate,ps.r_bDead=pawn,pawn,false
                        queued()
                        assert(not gun.visible and latest.visible and latest.parent==native)
                        assert(latest:GetMaterial(0):GetFullName():find('/WeaponSkinsWorld/',1,true))
                        gun=replacement
                    else
                        controller.target,eyeOffset,pawn.dead,pawn.Controller=ps,0,false,controller
                    end
                    third=false
                    queued()
                    assert(latest.visible and latest.parent==gun and not gun.visible,'first person failed to recover')
                    assert(latest:GetMaterial(3)==stockDisplay)
                    return log[1]
                end
                third=true
                queued()
                assert(overlay.destroyed and not gun.visible and gun.VisibilityBasedAnimTickOption==1)
                if scenario=='uninstalled' or scenario=='foreign' then
                    assert(not latest and native.visible)
                elseif scenario=='missing' then
                    assert(latest.destroyed and native.visible and native.VisibilityBasedAnimTickOption==2)
                    assert(log[2]:find('champion_weapon_asset_unavailable',1,true))
                else
                    assert(latest.visible and not native.visible and native.VisibilityBasedAnimTickOption==0)
                    assert(latest:GetMaterial(3)==native.display and native.SkeletalMesh==stockMesh)
                    assert(latest.SkeletalMesh:GetFullName()==overlay.SkeletalMesh:GetFullName())
                    for slot,material in pairs(overlay.materials) do
                        if slot~=3 then
                            local expected=material:GetFullName():gsub('/Community/','/Community/WeaponSkinsWorld/')
                            assert(latest:GetMaterial(slot):GetFullName()==expected)
                        end
                    end
                    assert(log[2]==log[1]..'|view=3p')
                    local applied=latest
                    native.display={}
                    queued()
                    assert(latest==applied and latest:GetMaterial(3)==native.display)
                    if scenario=='travel' then world={}
                    elseif scenario=='respawn' then controller.Pawn=nil
                    elseif scenario=='switch' then native.SkeletalMesh=mesh('/OtherWeapon')
                    elseif scenario=='hidden' then native.bHiddenInGame=true
                    elseif scenario=='telemetry' then native.display=nil
                    else third=false end
                    queued()
                    assert(applied.destroyed and not applied.visible and native.visible)
                    assert(native.VisibilityBasedAnimTickOption==2)
                    if scenario~='toggle' then return log[1] end
                end
                third=false
                queued()
                assert(latest.visible and not latest.destroyed and not gun.visible and native.visible)
                assert(latest:GetMaterial(3)==stockDisplay)
                assert(latest:GetMaterial(0):GetFullName()==overlay:GetMaterial(0):GetFullName())
                return log[1]
            end
            -- The same FP_Gun is reused for another selected finish. The old
            -- overlay must be destroyed before the new overlay is shown.
            local other=weapon=='Thumper' and 'MortarLauncher' or 'Thumper'
            local replacement=setmetatable({materials={}}, {__index=overlay})
            pawn.AddComponentByClass=function() return replacement end
            gun.SkeletalMesh=mesh('/Game/Weapons/'..other..'/1p/SK_'..other..'_1p.SK_'..other..'_1p')
            queued()
            assert(overlay.destroyed and replacement.visible and not gun.visible)
            assert(replacement:GetMaterial(3)==stockDisplay)
            gun.SkeletalMesh=mesh('/OtherWeapon')
            queued()
            assert(not replacement.visible and gun.visible)
            assert(gun.VisibilityBasedAnimTickOption==1)
            return log[1]
        '''
        runtime = LuaRuntime()
        for weapon, skin in [('LightSpinfusor', 'EmeraldDisc'), ('Thumper', 'SlalomGold'),
                             ('MortarLauncher', 'OrbitalStrike'), ('Thumper', 'custom:donald_thumper'),
                             ('Thumper', 'custom:afterburn')]:
            with self.subTest(skin=skin):
                prefix = 'CUSTOM' if skin.startswith('custom:') else 'CHAMPION'
                self.assertEqual(runtime.execute(fixture + script[start:end] + verify, weapon, skin, True),
                                 f'{prefix}_WEAPON_APPLIED|skin={skin}|weapon={weapon}')
                self.assertIn('champion_weapon_skeleton_mismatch',
                              runtime.execute(fixture + script[start:end] + verify, weapon, skin, False))
                for scenario in ('toggle', 'switch', 'respawn', 'travel', 'hidden', 'telemetry',
                                 'uninstalled', 'missing', 'foreign', 'death', 'lost-state', 'swapped',
                                 'blend', 'unpossessed', 'inactive', 'detached', 'shared-fallback', 'view-read', 'skiing'):
                    with self.subTest(scenario=scenario):
                        self.assertEqual(runtime.execute(fixture + script[start:end] + verify,
                                                         weapon, skin, True, scenario),
                                         f'{prefix}_WEAPON_APPLIED|skin={skin}|weapon={weapon}')

    def test_unverified_skin_pack_never_mounts_in_the_prepared_game(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            game = root/'game'
            content = game/'Topaz/Content'
            content.mkdir(parents=True)
            library = root/'library'
            skin = library/'skins'/'PandaMonium_Gilded_Fang'
            skin.mkdir(parents=True)
            (skin/'MI_Body.uasset').write_bytes(b'unverified')
            with self.assertRaises((OSError, ValueError)):
                with staged_weapon_skin(library, game):
                    self.fail('The unverified pack mounted.')
            self.assertEqual(list(content.iterdir()), [])

    def test_binds_only_native_inventory_items_and_then_selects_the_loadout(self):
        from lupa import LuaRuntime

        source = (Path(__file__).resolve().parent/'lua/client.lua').read_text(encoding='utf-8')
        block = source[source.index('local starterWeaponLoadout ='):source.index('local function client_tick(sys)')]
        # client_entry.py fills this marker with the module's path; the block only needs it to compile.
        block = block.replace('@@MOVEMENT_LIMITS@@', "'movement_limits.lua'")
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute('''
            FName = function(tag) return tag end
            report = function(_) end
            signature = function(_, _) end
            local inventoryItem = {ItemId=380}
            calls = {}
            inventory = {
                GetLoadoutEquipSlotItems = function(_, id, slot, out)
                    assert(id==531)
                    if slot.TagName=='EquipSlot.WeaponSlot.1' then
                        out[1] = {get=function() return inventoryItem end}
                    end
                end,
                RequestLoadoutItem = function(_, id, slot, item)
                    assert(id==531 and slot.TagName=='EquipSlot.WeaponSlot.1' and item==inventoryItem)
                    calls[#calls+1] = 'item'
                end,
                RequestLoadout = function(_, id)
                    assert(id==531)
                    calls[#calls+1] = 'loadout'
                end,
            }
            available = {ForEach=function(_, iterator)
                iterator(0,{get=function() return {LoadoutId=531} end})
            end}
            empty = {ForEach=function(_, _) end}
        ''')
        desired = {'loadout': 531, 'slots': {'1': 380, '2': 555}}
        equip = lua.execute(apply_weapon_loadout(block, desired)+'\nreturn starterWeaponLoadout')
        self.assertFalse(equip(lua.globals().inventory, lua.globals().empty))
        self.assertEqual(len(lua.globals().calls), 0)
        self.assertTrue(equip(lua.globals().inventory, lua.globals().available))
        self.assertEqual(list(lua.globals().calls.values()), ['item', 'loadout'])
        unavailable = {'loadout': 531, 'slots': {'2': 555}}
        equip = lua.execute(apply_weapon_loadout(block, unavailable)+'\nreturn starterWeaponLoadout')
        self.assertFalse(equip(lua.globals().inventory, lua.globals().available))
        self.assertEqual(len(lua.globals().calls), 2)
