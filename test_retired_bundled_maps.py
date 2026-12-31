"""FIX(retired-bundled-maps) #978 (T3BackEndServer#978): the client keeps no special case for the maps the host no
longer bundles. Its community_maps.py is the host's coordinated copy, which keeps their identity only so an installed
package that still declares them can be read and retired."""
from pathlib import Path
import unittest

from community_maps import BY_ID, DEFINITIONS, retired_identities

ROOT = Path(__file__).resolve().parent
EDITIONS = ('HighOctane2026', 'Damnation2026', 'Scarabrae2026', 'Stonehenge2026', 'Snowblind2026',
            'SnowblindBlizzard2026', 'Rollercoaster2026')
# The classic community maps and the T2 conversions went in the second PR (#978).
CLASSICS = ('Stonehenge', 'Snowblind', 'Rollercoaster', 'Damnation', 'HighOctane', 'Scarabrae', 'SnowblindBlizzard')
CONVERSIONS = ('BeggarsRunTWLT22026', 'QuagmireTWLT22026', 'RaindanceT22026', 'HildebrandT2')
GONE = (*EDITIONS, *CONVERSIONS, 'KatabaticMyrkwood', 'KatabaticT22026')


class RetiredBundledMaps(unittest.TestCase):
    def test_they_are_no_longer_bundled(self):
        self.assertFalse(set(GONE) & set(BY_ID))
        self.assertFalse({row.id for row in DEFINITIONS} & set(retired_identities()))
        self.assertEqual(set(EDITIONS) | set(CLASSICS), set(retired_identities()))
        self.assertEqual({row.id for row in DEFINITIONS}, {row.id for row in DEFINITIONS if row.native})
        catalog = (ROOT / 'lua/community_maps.lua').read_text(encoding='utf-8')
        for name in (*GONE, *CLASSICS):
            self.assertNotIn(f'["{name}"]', catalog)

    def test_the_client_has_no_special_case_for_them(self):
        for path in ('lua/client.lua', 'client_entry.py'):
            source = (ROOT / path).read_text(encoding='utf-8')
            for name in GONE:
                self.assertNotIn(name, source, f'{path}: {name}')
            self.assertNotIn('RollercoasterSand2026', source, path)
            self.assertNotIn('STOCK_CLOUD_MAP', source, path)

    def test_the_home_scene_and_lobby_name_no_classic_map(self):
        # The desert home scenes were Rollercoaster (2026) (#738); the launcher's first map is a retail map.
        from phoenix_retail_package import HOME_SCENES, read_scene, save_scene
        self.assertEqual(set(HOME_SCENES), {'default'})
        for path in ('phoenix_retail_package.py', 'phoenix_retail_start.py', 'lua/phoenix_retail_scenes.lua',
                     'desktop_launcher.py', 'lua/client.lua'):
            source = (ROOT / path).read_text(encoding='utf-8')
            for name in (*GONE, *CLASSICS):
                self.assertNotIn(f"'{name}", source, f'{path}: {name}')
                self.assertNotIn(f'/{name}/', source, f'{path}: {name}')
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'home-scene.txt').write_text('oasis', encoding='ascii')
            self.assertEqual(read_scene(Path(folder)), 'default')
            with self.assertRaises(ValueError):
                save_scene(Path(folder), 'oasis')


if __name__ == '__main__':
    unittest.main()
