"""TA conduit lift zones reach the client runtime (T3BackEndServer#376, Tribes3MapTool#148)."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from lupa.lua54 import LuaRuntime

from client_entry import write_map_definitions
from community_maps import MapDefinition


ROOT = Path(__file__).resolve().parent
DRAFT = MapDefinition('DraftTA001', 'Katabatic (TA)', 'DraftTA001', 'Arena_DraftTA001_P')
CONDUIT = ('{id="trconduitvolume_0",kind="ta_conduit",jet_energy_free=true,'
           'box_min_cm={-200,-200,0},box_max_cm={200,200,3000}}')


class LiftZoneCatalogTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.run = self.root / 'run'
        self.run.mkdir()
        (self.root / 'lua').mkdir()
        shutil.copyfile(ROOT / 'lua/community_maps.lua', self.root / 'lua/community_maps.lua')

    def catalog(self, source):
        name = f'lua/{DRAFT.id}/objectives.lua'
        path = self.root / name
        path.parent.mkdir()
        raw = source.encode()
        path.write_bytes(raw)
        row = dict(path=name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        file = write_map_definitions(self.root, self.run, {DRAFT.id: DRAFT}, DRAFT, {'files': [row]}, public=True)
        return LuaRuntime().execute(file.read_text(encoding='utf-8'))

    def test_factory_adapter_metadata_with_only_lift_zones(self):
        world = f'{DRAFT.package}.{DRAFT.level}:'
        maps = self.catalog(f'local adapter=(function()\nreturn function(factory) end\nend)()\n'
                            f'return adapter, {{format=1,map_id="{DRAFT.id}",package="{DRAFT.package}",'
                            f'world="{world}",lift_zones={{{CONDUIT}}}}}\n')
        self.assertEqual(maps[DRAFT.id].lift_zones[1].kind, 'ta_conduit')

    def test_maps_without_zones_have_none(self):
        world = f'{DRAFT.package}.{DRAFT.level}:'
        maps = self.catalog(f'return {{format=1,map_id="{DRAFT.id}",package="{DRAFT.package}",world="{world}",'
                            f'sound_set="TA"}}\n')
        self.assertIsNone(maps[DRAFT.id].lift_zones)


class LiftZoneRuntimeTest(unittest.TestCase):
    def test_shared_module_matches_the_contract(self):
        raw = (ROOT / 'runtime-fixes/lift_zones.lua').read_bytes()
        contract = json.loads((ROOT / 'shared-contracts.json').read_text(encoding='utf-8'))
        self.assertEqual(contract['files']['runtime-fixes/lift_zones.lua'], hashlib.sha256(raw).hexdigest())

    def test_client_template_loads_the_module_on_the_local_pawn(self):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertEqual(source.count('@@LIFT_ZONES@@'), 1)
        self.assertIn("side='client'", source)
        self.assertIn(' observe_lift_zones(pc,gs)\n', source)
        entry = (ROOT / 'client_entry.py').read_text(encoding='utf-8')
        self.assertIn("template.replace('@@LIFT_ZONES@@'", entry)

    def test_module_ships_in_every_client_package(self):
        for name in ('tools/build_client_release.py', 'build_desktop_client.py', 'starter_update.py'):
            self.assertIn("'runtime-fixes/lift_zones.lua'", (ROOT / name).read_text(encoding='utf-8'), name)


if __name__ == '__main__':
    unittest.main()
