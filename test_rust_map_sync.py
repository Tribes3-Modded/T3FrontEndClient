import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from community_transport import CommunityError
from rust_map_sync import map_for_match


class RustMapSyncTests(unittest.TestCase):
    def test_unverified_download_cannot_become_cached_map(self):
        payload = b'{"flag":"new position"}'
        manifest = json.dumps({'map_id': 'crosswind', 'files': {
            'gameplay.json': hashlib.sha256(payload).hexdigest()
        }}).encode()
        fingerprint = hashlib.sha256(manifest).hexdigest()
        transfers = [b'different gameplay', payload]

        def download(lobby, requested, destination):
            self.assertEqual(requested, fingerprint)
            with ZipFile(destination, 'x') as archive:
                archive.writestr('manifest.json', manifest)
                archive.writestr('gameplay.json', transfers.pop(0))

        with TemporaryDirectory() as temporary, patch('rust_map_sync._download', side_effect=download) as fetch:
            cache = Path(temporary)
            with self.assertRaisesRegex(CommunityError, 'verify'):
                map_for_match(None, None, cache, 'crosswind', fingerprint)
            self.assertEqual(list((cache / fingerprint).iterdir()), [])
            folder = map_for_match(None, None, cache, 'crosswind', fingerprint)
            self.assertEqual((folder / 'gameplay.json').read_bytes(), payload)
            self.assertEqual(map_for_match(None, None, cache, 'crosswind', fingerprint), folder)
            self.assertEqual(fetch.call_count, 2)
