"""The bounded verification cache should save the most repeat hashing work."""
from time import time_ns
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bulk_verification_receipts as receipts
from verified_file_cache import VerifiedFileCache


class LargeCatalogTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.content = self.root / 'content'
        self.content.mkdir()
        self.now = 100000
        self.files = []
        for i, size in enumerate((4096, 1024, 128, 32, 8)):
            path = self.content / f'{i}.ubulk'
            path.write_bytes(bytes(size))
            self.files.append(path)

    def scan(self):
        cache = VerifiedFileCache(wall=lambda: time_ns() + 60_000_000_000)  # hashed a minute after writing, as on a server (#1348 racy rule)
        store = receipts.BulkReceipts(self.root, self.root, clock=lambda: self.now)
        cache.receipts = store
        for path in self.files:
            self.now += 1
            self.assertEqual(cache.digest(path), hashlib.sha256(path.read_bytes()).hexdigest())
        store.flush()
        self.assertLessEqual(store.path.stat().st_size, receipts.LIMIT)
        self.assertLessEqual(len(receipts.BulkReceipts(self.root, self.root).records), receipts.MAX_ENTRIES)
        return cache.snapshot()['bytes_hashed']

    @patch.object(receipts, 'MAX_ENTRIES', 2)
    def test_repeated_scans_keep_expensive_files_without_renewing_age(self):
        self.assertEqual(self.scan(), 5288)
        self.assertEqual(self.scan(), 168)
        self.assertEqual(self.scan(), 168)
        self.files[0].write_bytes(b'x' * 4097)
        self.assertEqual(self.scan(), 4265)
        self.now += receipts.MAX_AGE
        self.assertEqual(self.scan(), 5289)

    def test_byte_limit_still_saves_the_largest_asset(self):
        with patch.object(receipts, 'LIMIT', 700):
            self.scan()
            self.assertLessEqual(self.scan(), 1192)
