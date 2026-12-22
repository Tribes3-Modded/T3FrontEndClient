"""FIX(retired-bundled-maps) #978 (T3BackEndServer#978): the client keeps no special case for the maps the host no
longer bundles. Its community_maps.py is the host's coordinated copy, which keeps their identity only so an installed
package that still declares them can be read and retired."""
from pathlib import Path
import unittest

from community_maps import BY_ID, DEFINITIONS, retired_identities

ROOT = Path(__file__).resolve().parent
EDITIONS = ('HighOctane2026', 'Damnation2026', 'Scarabrae2026', 'Stonehenge2026', 'Snowblind2026',
            'SnowblindBlizzard2026', 'Rollercoaster2026')
GONE = (*EDITIONS, 'KatabaticMyrkwood', 'KatabaticT22026')


class RetiredBundledMaps(unittest.TestCase):
    def test_they_are_no_longer_bundled(self):
        self.assertFalse(set(GONE) & set(BY_ID))
        self.assertFalse({row.id for row in DEFINITIONS} & set(retired_identities()))
        self.assertEqual(set(EDITIONS), set(retired_identities()))
        catalog = (ROOT / 'lua/community_maps.lua').read_text(encoding='utf-8')
        for name in GONE:
            self.assertNotIn(f'["{name}"]', catalog)

    def test_the_client_has_no_special_case_for_them(self):
        for path in ('lua/client.lua', 'client_entry.py'):
            source = (ROOT / path).read_text(encoding='utf-8')
            for name in GONE:
                self.assertNotIn(name, source, f'{path}: {name}')
            self.assertNotIn('RollercoasterSand2026', source, path)
            self.assertNotIn('STOCK_CLOUD_MAP', source, path)


if __name__ == '__main__':
    unittest.main()
