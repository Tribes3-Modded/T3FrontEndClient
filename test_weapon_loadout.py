"""Verify that Starter weapon preferences use inventory supplied by the native game."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from client_entry import apply_weapon_loadout
from player_profile import load_weapon_loadout, validated_weapon_loadout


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
