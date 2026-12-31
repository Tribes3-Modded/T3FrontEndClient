"""The shared asset_pack_contract.py copy reads pack actor rows with nested tables (T3BackEndServer#1189)."""
import unittest

import asset_pack_contract as apc


TRANSFORM = ('["source_transform"]={["position_cm"]={0,10,-2.5},'
             '["rotation_xyzw"]={0,0,1,6.123e-17},["scale"]={1,1,1}}')
PAIR = ('{["id"]="west-1",["role"]="vehicle_station",["team"]=2,["linked"]="pad",' + TRANSFORM
        + '},{["id"]="pad",["role"]="vehicle_pad",["team"]=2,["linked"]="west-1",' + TRANSFORM + '}')


def layout(body):
    return ('return setmetatable({\n asset_packs={"TA-BASE"},\n source_units_per_metre=52.0833,\n'
            ' editor_layout={["layout"]={["pack_actors"]={' + body + '}}}},{})\n')


def turret(extra):
    return '{["id"]="t1",["role"]="base_turret",["team"]=255,' + extra + TRANSFORM + '}'


class NestedTableTest(unittest.TestCase):
    def test_a_nested_table_never_loses_the_maps_pack_actors(self):
        # FIX(station-pairs-nested-table) guard (T3BackEndServer#1189): the Starter's copy finds the vehicle pair
        # beside a row with starting parts or any other nested table, and stays strict for the pair itself.
        self.assertTrue(apc.station_pairs(layout(PAIR)))
        for extra in ('["parts"]={["barrel"]="barrel_aa"},', '["parts"]={},',
                      '["variant"]="solar",["parts"]={["barrel"]="barrel_elf"},',
                      '["note"]={["a"]={1,2},["b"]="x}{"},'):
            with self.subTest(extra=extra):
                self.assertTrue(apc.station_pairs(layout(PAIR + ',' + turret(extra))))
                self.assertTrue(apc.station_pairs(layout(turret(extra) + ',' + PAIR)))
        fields, _ = apc._station_fields(turret('["parts"]={["barrel"]="barrel_aa"},'), 0)
        self.assertEqual(fields['parts'], {'barrel': 'barrel_aa'})
        self.assertFalse(apc.station_pairs(layout(PAIR.replace('["linked"]="pad",', '["linked"]={"pad"},'))))
        self.assertFalse(apc.station_pairs(layout(PAIR + ',' + turret('["parts"]={["barrel"]="a",'))))


if __name__ == '__main__':
    unittest.main()
