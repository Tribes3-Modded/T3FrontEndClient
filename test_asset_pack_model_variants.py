"""Starter guards for model variants (T3BackEndServer#1124): T2's SolarPanel on generator, SensorMediumPulse on sensor.

The shared contract and runtime are the host's (shared-contracts.json). These tests pin what this Starter does with a
placement that names a variant: it builds the variant's collision, as the host does, and draws the variant's own
model with its own team looks, never the role's.
"""
from pathlib import Path
import copy
import json
import re
import unittest

import asset_packs

ROOT = Path(__file__).resolve().parent
FIXTURE = ROOT / 'testdata/asset_packs/TA-BASE.fixture.json'
ROOT_PATH = '/Game/Community/AssetPacks/TA/BASE'
SOLAR = ROOT_PATH + '/Generator/SK_T2_SolarPanel'


def document(*variants):
    pack = json.loads(FIXTURE.read_bytes())
    model = pack['roles']['generator']['model']
    model['variants'] = list(variants)
    return pack


def variant(ident='solar_panel', mesh=SOLAR, **changes):
    row = {'id': ident, 'model': {'mesh': mesh, 'mesh_kind': 'skeletal'}}
    row.update(changes)
    return row


class VariantModelRowsTest(unittest.TestCase):
    def test_each_variant_is_drawn_as_its_own_model(self):
        # FIX(asset-pack-model-variants) guard: the role's row keeps its mesh and carries each variant's own.
        drawn = asset_packs._model(document(variant()), 'generator', ROOT_PATH)
        self.assertTrue(drawn['mesh'].startswith(ROOT_PATH + '/Generator/SK_STN_BaseGenerator.'))
        self.assertEqual(drawn['variants']['solar_panel']['mesh'], SOLAR + '.SK_T2_SolarPanel')
        self.assertEqual(drawn['variants']['solar_panel']['kind'], 'skeletal')

    def test_a_variant_never_inherits_the_roles_team_looks(self):
        # FIX(asset-pack-model-variants) guard: its own team_variants, or none (its model for both teams).
        pack = document(variant(), variant('blue_panel', team_variants={'1': {'model': {
            'mesh': ROOT_PATH + '/Generator/SK_T2_SolarPanel_Blue', 'mesh_kind': 'skeletal'}}}))
        pack['roles']['generator']['team_variants'] = {'1': {'model': {
            'mesh': ROOT_PATH + '/Generator/SK_STN_BaseGenerator_Blue', 'mesh_kind': 'skeletal'}}}
        drawn = asset_packs._model(pack, 'generator', ROOT_PATH)
        self.assertTrue(drawn['teams'])
        self.assertNotIn('teams', drawn['variants']['solar_panel'])
        self.assertEqual(drawn['variants']['blue_panel']['teams'][0]['mesh'],
                         ROOT_PATH + '/Generator/SK_T2_SolarPanel_Blue.SK_T2_SolarPanel_Blue')

    def test_a_variant_out_of_shape_is_left_out(self):
        # FIX(asset-pack-model-variants) guard: never replaced by the role's model; the placement keeps the retail look.
        for bad in (variant('default'), variant('Solar'), variant(mesh='/Game/Elsewhere/SK_X'),
                    variant(model={'mesh': SOLAR, 'mesh_kind': 'flat'}), 'solar_panel'):
            with self.subTest(bad=bad):
                self.assertNotIn('variants', asset_packs._model(document(bad), 'generator', ROOT_PATH))
        self.assertNotIn('variants', asset_packs._model(json.loads(FIXTURE.read_bytes()), 'generator', ROOT_PATH))


class VariantClientTest(unittest.TestCase):
    def setUp(self):
        self.client = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')

    def test_every_placement_builds_the_variants_collision(self):
        # FIX(asset-pack-model-variants) guard: each placement_shapes call passes the entry's variant, as network.lua
        # does, so host and Starter block the same shapes.
        # Since T3BackEndServer#875 the generator, turret and radar share pack_made's one call.
        calls = [re.sub(r'\s+', '', call) for call in re.findall(r'placement_shapes\((?:[^()]|\([^()]*\))*\)', self.client)]
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertTrue(call.endswith(',entry.variant)'), call)
        for kind in ('generator', 'turret', 'radar'):
            self.assertIn("local made=pack_made(row,entry,'%s'," % kind, self.client)

    def test_every_model_draws_the_placements_variant(self):
        # FIX(asset-pack-model-variants) guard: every show_model call names the placement's variant.
        calls = re.findall(r'(?<!function )show_model\(row,[^)]*\)', self.client)
        # Deployed sentries are live actors without a map placement. All six placement calls still require a variant.
        sentry = "show_model(row,actor,id,'sentry_turret',placement,true,team)"
        self.assertEqual(calls.count(sentry), 1)
        calls.remove(sentry)
        self.assertEqual(len(calls), 6)  # the flag stand's look (flag-stand-pack-model, T3BackEndServer#881) is the sixth
        for call in calls:
            self.assertRegex(call, r',(entry|packActor)\.variant\)$')

    def test_a_missing_variant_keeps_the_retail_look(self):
        # FIX(asset-pack-model-variants) guard: show_model never falls back to the role's model for a variant.
        start = self.client.index(' local function show_model(row,owner,id,roleName,placement,hide_retail,team,parts,variant)')
        block = self.client[start:self.client.index(' local function tick(gs,pc)', start)]
        missing = block[block.index('  if variant~=nil then'):block.index('   local drawn={}')]
        self.assertIn("reason=variant_missing", missing)
        self.assertIn('    return\n   end', missing)
        self.assertLess(block.index('model=drawn'), block.index('draw_model(row,owner,roleName,placement,model'))


if __name__ == '__main__':
    unittest.main()
