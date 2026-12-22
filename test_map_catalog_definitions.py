"""Ensure source map choices retain the full verified player-package catalog."""
from pathlib import Path
import unittest
from community_maps import BY_ID, MAX_MAPS, declared_definitions, options, read_options

class CatalogDefinitionTests(unittest.TestCase):
 def test_full_catalog_and_native_namespace_are_retained(self):
  native={'Torment','DangerousCrossing','Drydock','Katabatic','Wavemist','Hollow','Raindance','Moonrise'}
  import community_maps
  retired = getattr(community_maps, 'retired_identities', lambda: {})()
  self.assertFalse(set(BY_ID) & set(retired))
  self.assertEqual(len(BY_ID) + len(retired), 22)
  self.assertEqual({n for n,d in BY_ID.items()if d.native},native)
  for name in native:self.assertTrue(BY_ID[name].package.startswith('/Game/Maps/Active/'))
 def test_catalog_limit_counts_only_published_maps(self):
  retail = [name for name, definition in BY_ID.items() if definition.native]
  portable = {f'Store{i}': dict(label=f'Store {i}', asset_group=f'Group{i}', level=f'Level{i}')
              for i in range(MAX_MAPS - len(retail))}
  manifest = dict(community_maps=retail + list(portable), map_definitions=portable)
  definitions = declared_definitions(manifest)
  self.assertEqual(len(definitions), 128)
  self.assertEqual(len(read_options(options(list(definitions), definitions), dynamic=True)), 128)
  # A legacy entry still present in the package counts towards the same cap.
  manifest['community_maps'].append('Stonehenge')
  with self.assertRaises(ValueError):
   declared_definitions(manifest)

 def test_source_and_packaged_helper_definitions_agree(self):
  root=Path(__file__).resolve().parent
  path=root/'lib/community_maps.py'
  if not path.exists():path=root/'host/lib/community_maps.py'
  self.assertEqual((root/'community_maps.py').read_text(),path.read_text())

if __name__=='__main__':unittest.main()
