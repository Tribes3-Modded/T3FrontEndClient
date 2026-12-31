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

    def test_guard_large_inventory_survives_rotation(self):
        import io
        from verified_file_cache import MAX_MERGED_HOST_FILES
        # Long keys make a >8 MiB format-1 receipt without creating files.
        folder = self.content / ('directory' * 18) / ('nested' * 27)
        store = receipts.BulkReceipts(self.root, self.root, clock=lambda: self.now)
        count = 16_000
        digest = 'd' * 64
        for i in range(count):
            path = folder / f'{i:05d}.uasset'
            stamp = (42, i, count - i, 1700000000000000000, 1700000000000000000)
            store.put(path, stamp, digest)
        stream = io.BytesIO()
        with patch.object(Path, 'open', return_value=stream), patch.object(stream, 'close'), \
                patch.object(receipts.os, 'replace'):
            store.flush()
            raw = stream.getvalue()
        with patch.object(Path, 'open', return_value=io.BytesIO(raw)):
            fresh = receipts.BulkReceipts(self.root, self.root, clock=lambda: self.now)
        self.assertEqual(fresh.get(path, stamp), (digest, 0))
        self.assertEqual(len(fresh.records), count)
        self.assertGreater(len(raw), 8 * 1024 * 1024)
        self.assertEqual(receipts.MAX_ENTRIES, MAX_MERGED_HOST_FILES)
        self.assertIsNone(fresh.get(path, (43, *stamp[1:])))
        self.now += receipts.MAX_AGE
        self.assertIsNone(fresh.get(path, stamp))

    def test_guard_small_receipt_read(self):
        import io
        store = receipts.BulkReceipts(self.root, self.root, clock=lambda: self.now)
        stamp = (1, 2, 0, 4, 5)
        store.put(self.files[0], stamp, 'a' * 64)
        store.flush()  # Zero-byte files still need a checkpoint.
        raw = store.path.read_bytes()
        stream = io.BytesIO(raw)
        with patch.object(Path, 'open', return_value=stream), patch.object(stream, 'read', wraps=stream.read) as read:
            fresh = receipts.BulkReceipts(self.root, self.root, clock=lambda: self.now)
            self.assertEqual(fresh.get(self.files[0], stamp), ('a' * 64, 0))
            read.assert_called_once_with(len(raw) + 1)

    def test_guard_clean_exit_keeps_the_same_receipt(self):
        store = receipts.BulkReceipts(self.root, self.root, clock=lambda: self.now)
        store.put(self.files[0], (1, 2, 0, 4, 5), 'a' * 64)
        store.flush()
        fresh = receipts.BulkReceipts(self.root, self.root, clock=lambda: self.now)
        self.assertEqual(len(fresh.records), 1)
        with patch.object(receipts.os, 'replace') as replace:
            store.flush()
            fresh.flush()
            replace.assert_not_called()

    def test_guard_impossible_timestamp_is_a_miss(self):
        store = receipts.BulkReceipts(self.root, self.root, clock=lambda: float(self.now))
        stamp = (1, 2, 3, 4, 5)
        store.put(self.files[0], stamp, 'a' * 64)
        store.records[str(self.files[0])]['verified_at'] = 10**400
        self.assertIsNone(store.get(self.files[0], stamp))
        store.put(self.files[1], stamp, 'b' * 64)
        store.flush()
        self.assertEqual(list(receipts.BulkReceipts(self.root, self.root).records), [str(self.files[1])])

    def test_guard_large_catalog_spaces_checkpoints_and_saves_on_exit(self):
        # Model a large host without repeatedly creating its catalog on disk.
        store = receipts.BulkReceipts(self.root, self.root, clock=lambda: self.now)
        # Expired entries count toward the table until the next save prunes them.
        store.records = dict.fromkeys(range(70_000), {'verified_at': 0})
        with patch.object(store, 'flush', wraps=store.flush) as flush:
            chunk = (1, 2, 128 * 1024 * 1024, 4, 5)
            for i in range(7):
                store.put(self.files[0], chunk, 'a' * 64)
            flush.assert_not_called()
            store.put(self.files[0], chunk, 'b' * 64)
            self.assertEqual(flush.call_count, 1)
            self.now += 15
            store.put(self.files[1], chunk, 'c' * 64)
            self.assertEqual(flush.call_count, 2)
            store.put(self.files[2], chunk, 'd' * 64)
            store.flush()
        fresh = receipts.BulkReceipts(self.root, self.root, clock=lambda: self.now)
        self.assertEqual(fresh.get(self.files[2], chunk), ('d' * 64, 0))
