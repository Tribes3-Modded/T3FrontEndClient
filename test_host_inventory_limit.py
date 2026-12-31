"""Guards for the shared merged map inventory limit (T3BackEndServer#1466)."""
import hashlib
import json
from pathlib import Path
import unittest

from verified_file_cache import MAX_MERGED_HOST_FILES

ROOT = Path(__file__).resolve().parent


class MergedInventoryLimitTest(unittest.TestCase):

    def test_the_limit_has_the_headroom_the_full_ta_conversions_need(self):
        # Dec 30: the released test maps and packs came to 70,036 distinct files; hosts refused new maps at 65,536.
        self.assertGreaterEqual(MAX_MERGED_HOST_FILES, 262_144)

    def test_the_map_zip_checks_read_the_shared_limit(self):
        text = (ROOT / 'map_sync.py').read_text(encoding='utf-8')
        self.assertIn('len(archive.infolist()) <= MAX_MERGED_HOST_FILES + 2', text)
        self.assertIn('len(entries) > MAX_MERGED_HOST_FILES + 3', text)

    def test_the_file_matches_the_host_copy(self):
        contracts = json.loads((ROOT / 'shared-contracts.json').read_text(encoding='utf-8'))
        actual = hashlib.sha256((ROOT / 'verified_file_cache.py').read_bytes()).hexdigest()
        self.assertIn(actual, json.dumps(contracts))


if __name__ == '__main__':
    unittest.main()
