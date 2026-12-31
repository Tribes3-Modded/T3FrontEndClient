"""FIX(beowulf-gunner-gun) T3BackEndServer#1450: the Beowulf's gunner seat holds fire, so this Starter sends 'fire'
while it is held and 'stop' on the release, and the host fires the chaingun on its own clock."""
import unittest
from pathlib import Path

from lupa.lua54 import LuaRuntime

from asset_pack_contract import TA_VEHICLE_PACK

RUNTIME = Path(__file__).resolve().parent / 'runtime-fixes'
EXPECTED = (True, False, False, True, False)


def held(source):
    lua = LuaRuntime()
    lua.globals().mounts = source
    lua.globals().digest = TA_VEHICLE_PACK[1]
    return tuple(lua.execute("""
        local env={rows={packs={{id='TA-VEH',sha256=digest}},roles={}},shapes={}}
        local _,_,_,_,holds=assert(load(mounts))()(env)
        return {holds('assault_tank',true),holds('grav_cycle',true),holds('scout_flier',true),
                holds('grav_cycle',false),holds('assault_tank',false)}
    """).values())


class GunnerHoldTests(unittest.TestCase):
    def test_guard_the_gunner_seat_is_held_only_where_its_profile_says(self):
        """FIX(beowulf-gunner-gun): the Beowulf gunner holds fire; no other passenger does; the drivers' seats are as
        before (the Grav Cycle's held, the Beowulf main gun's one request at a time)."""
        self.assertEqual(held((RUNTIME / 'vehicle_mounts.lua').read_text('utf-8')), EXPECTED)

    def test_undo_proof_the_hold_guard_fails_without_its_part(self):
        source = (RUNTIME / 'vehicle_mounts.lua').read_text('utf-8')
        for old, new in (("  if passenger then return profile.gunnerHeld==true end\n", "  if passenger then return false end\n"),
                         ("pitch=-2.7,gunnerHeld=true}", "pitch=-2.7}")):
            with self.subTest(undo=old.strip()):
                self.assertEqual(source.count(old), 1, old)
                self.assertNotEqual(held(source.replace(old, new)), EXPECTED)


if __name__ == '__main__':
    unittest.main()
