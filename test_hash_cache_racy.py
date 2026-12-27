"""Guards for hash-cache-racy-files (#1348): a file changed within one clock tick of being hashed is hashed again.

File times move in clock ticks, so a same-size rewrite in the tick of the file's last write keeps its identity
(157 of 200 immediate rewrites did on a Windows PC). test_start_verification's shared-file check passed on some runs
and failed on others on Linux (#1189) because the cache reused the old hash."""
import hashlib
import os
from pathlib import Path
import tempfile
from time import time_ns
import unittest
from unittest.mock import patch

import verified_file_cache
from verified_file_cache import RACY_NS, VerifiedFileCache, racy

MINUTE = 60_000_000_000


class RacyFileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'Shared.uasset'
        self.path.write_bytes(b'A' * 64)
        real = verified_file_cache.identity
        self.pinned = real(self.path)

        def identity(path):
            # The rewrite falls in the same clock tick: device, inode, size and both times stay the same.
            return self.pinned if Path(path) == self.path else real(path)
        patcher = patch('verified_file_cache.identity', side_effect=identity)
        patcher.start()
        self.addCleanup(patcher.stop)

    def rewrite(self):
        self.path.write_bytes(b'B' * 64)
        # In the same tick the modified time doesn't move: put it back, as the open file's own check reads it.
        os.utime(self.path, ns=(self.pinned[3], self.pinned[3]))
        return hashlib.sha256(b'B' * 64).hexdigest()

    def test_guard_a_same_size_rewrite_in_the_same_tick_is_seen(self):
        cache = VerifiedFileCache()  # hashed right after the file was written
        self.assertEqual(cache.digest(self.path), hashlib.sha256(b'A' * 64).hexdigest())
        expected = self.rewrite()
        self.assertEqual(cache.digest(self.path), expected)  # without the rule: the old hash comes back
        self.assertEqual((cache.hits, cache.files_hashed, cache.racy_files), (0, 2, 2))

    def test_guard_a_racy_file_writes_no_receipt(self):
        class Receipts:
            def __init__(self):
                self.put_calls = []

            def get(self, *_args, **_kwargs):
                return None

            def put(self, path, value, digest):
                self.put_calls.append(digest)
        cache = VerifiedFileCache()
        cache.receipts = Receipts()
        cache.digest(self.path)
        self.assertEqual(cache.receipts.put_calls, [])

    def test_an_older_file_keeps_its_hash_as_before(self):
        cache = VerifiedFileCache(wall=lambda: time_ns() + MINUTE)  # hashed a minute after the last write
        first = cache.digest(self.path)
        self.assertEqual(cache.digest(self.path), first)
        self.assertEqual((cache.hits, cache.files_hashed, cache.racy_files), (1, 1, 0))

    def test_the_rule_looks_at_both_times_and_the_two_second_margin(self):
        now = 10 * MINUTE
        self.assertEqual(RACY_NS, 2_000_000_000)
        old = now - RACY_NS - 1
        self.assertFalse(racy((0, 0, 1, old, old), now))
        self.assertTrue(racy((0, 0, 1, old, now - RACY_NS), now))  # a changed time inside the margin
        self.assertTrue(racy((0, 0, 1, now, old), now))  # a modified time inside the margin
        self.assertTrue(racy((0, 0, 1, now + RACY_NS, old), now))  # just ahead of the clock
        # A time kept from an archive made hours ahead is no tick to race: a rewrite now would move it. Otherwise
        # such a file would be hashed on every Start.
        self.assertFalse(racy((0, 0, 1, now + 5 * 60 * MINUTE, old), now))


if __name__ == '__main__':
    unittest.main()
