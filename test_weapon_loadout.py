"""Verify that Starter weapon preferences use inventory supplied by the native game."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from client_entry import apply_weapon_loadout
from player_profile import load_weapon_loadout, staged_weapon_skin, validated_weapon_loadout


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
