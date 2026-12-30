"""Bounded SHA256 reuse with fresh native file-identity guards.

This is a performance cache of observed bytes, never an authority/manifest cache.
Callers still compare the digest with their current expected digest and perform
their own inventory, containment and link checks. The default cache is process
local. Client preparers can opt into 24-hour receipts for immutable bulk files;
runtime code always hashes afresh in a new process. This does not protect against
a privileged metadata-forging writer; the original identity cache has the same
limitation.
"""
from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import threading
import time
import atexit


def identity(path):
    s = path.stat()
    if not stat.S_ISREG(s.st_mode):
        raise ValueError('Digest input is not a regular file: ' + str(path))
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def content_identity(value):
    """Identity fields that also agree between stat and fstat on Windows."""
    return value[:4]


# FIX(hash-cache-racy-files) #1348: file times move in clock ticks (a few ms on Linux, about 15 ms on Windows), so a
# file written, hashed and rewritten with the same size within one tick keeps its identity. A hash is kept only for a
# file whose modified and changed times are both more than RACY_NS away from the moment hashing started (git's "racy"
# rule); such a file is hashed again on its next use. A time far ahead (kept from an archive made in another time zone)
# is not racy: a rewrite now would move it.
# Depends on: identity() returning (device, inode, size, modified ns, changed ns) and the wall clock reading the same
# time base as the file times.
RACY_NS = 2_000_000_000


def racy(value, hashed_at_ns):
    """True when a file with this identity may still change within its current clock tick."""
    return any(abs(changed - hashed_at_ns) <= RACY_NS for changed in (value[3], value[4]))


MAX_PACKAGE_FILES = 20_000
# FIX(host-map-inventory-headroom) #1466: the host's merged map inventory (host package, every installed map and the
# shared asset packs) is capped so a bad package cannot make the host or the Starter walk an unbounded list; it does
# not size any buffer, file or message. 65,536 was too small once the Map Tool's full TA conversions landed (Dec 30:
# Crossfire 6,053 files, Bella Omega 7,947; the test index's released maps and packs came to 70,036 distinct files),
# and GameServer01 refused Crossfire on every sync. 262,144 is about twice what every map on both channels is
# expected to need once Drydock, Blueshift and the T2 republish are rebuilt the same way. Memory and hashing time grow
# with the files a host really carries, not with this number. The Starter's map ZIP checks read the same constant.
# Depends on: this file staying byte for byte the same in T3FrontEndClient (shared-contracts.json).
MAX_MERGED_HOST_FILES = 262_144
MAX_PACKAGE_MANIFEST_BYTES = 8 * 1024 * 1024

class VerifiedFileCache:
    def __init__(self, *, max_entries=MAX_PACKAGE_FILES, max_age_seconds=86400, clock=time.monotonic,
                 wall=time.time_ns):
        if type(max_entries) is not int or not 1 <= max_entries <= MAX_MERGED_HOST_FILES:
            raise ValueError('Invalid digest cache entry bound.')
        if not 0 < max_age_seconds <= 86400:
            raise ValueError('Invalid digest cache lifetime.')
        self.max_entries, self.max_age_seconds, self.clock = max_entries, max_age_seconds, clock
        self.wall = wall
        self.racy_files = 0
        self._entries, self._lock = OrderedDict(), threading.RLock()
        self.hits = self.bytes_hashed = self.files_hashed = 0
        self.receipts = None
        self.receipt_hits = 0

    def digest(self, value, *, force=False, archive_progress=None, resolved=False):
        # resolved=True: the caller found the path through PackageTree.member, which is what resolve() returns.
        path = Path(value) if resolved else Path(value).resolve(strict=True)
        # The resolved path remains in the key: another hardlink is not proof of
        # the caller-selected source path. stat follows resolve, on every use.
        key = str(path)
        with self._lock:
            before = identity(path)
            now = self.clock()
            old = self._entries.get(key)
            if not force and old is None and self.receipts is not None:
                retained = self.receipts.get(path, before, max_age=self.max_age_seconds)
                if retained is not None:
                    old = (before, retained[0], now - retained[1])
                    self._entries[key] = old
                    self.receipt_hits += 1
            if (not force and old is not None and old[0] == before
                    and 0 <= now - old[2] < self.max_age_seconds):
                current = identity(path)
                if content_identity(current) != content_identity(before):
                    self._entries.pop(key, None)
                    raise ValueError('File changed during cached digest verification: ' + key)
                if current == before:
                    self._entries.move_to_end(key)
                    while len(self._entries) > self.max_entries:
                        self._entries.popitem(last=False)
                    self.hits += 1
                    return old[1]
                before = current
            self._entries.pop(key, None)
            hashed_at = self.wall()
            for attempt in range(2):
                with path.open('rb') as stream:
                    # Windows stat and fstat can disagree about ctime. Check
                    # the open handle here and the complete path identity below.
                    opened = os.fstat(stream.fileno())
                    opened_id = (opened.st_dev, opened.st_ino, opened.st_size,
                                 opened.st_mtime_ns)
                    if opened_id != content_identity(before):
                        raise ValueError('File changed before hashing: ' + key)
                    if archive_progress is None or before[2] < ARCHIVE_THRESHOLD:
                        result = hashlib.file_digest(stream, 'sha256').hexdigest()
                    else:
                        result = _archive_digest(stream, before[2], archive_progress)
                after = identity(path)
                if after == before:
                    break
                if attempt or content_identity(after) != content_identity(before):
                    raise ValueError('File changed while hashing: ' + key)
                # A Linux hard link can change ctime without changing the
                # bytes. A write with the original mtime can look the same.
                # Read once more under the new identity before caching it.
                before = after
            if racy(before, hashed_at):
                self.racy_files += 1  # neither kept nor written as a receipt: hashed again on its next use
            else:
                self._entries[key] = (before, result, self.clock())
                if self.receipts is not None:
                    self.receipts.put(path, before, result)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)
            self.files_hashed += 1
            self.bytes_hashed += before[2]
            return result

    def snapshot(self):
        with self._lock:
            return {'entries': len(self._entries), 'cache_hits': self.hits,
                    'files_hashed': self.files_hashed, 'bytes_hashed': self.bytes_hashed,
                    'retained_bulk_hits': self.receipt_hits,
                    'scope': 'SHA256 reuse with fresh file identity guards; optional 24-hour immutable bulk receipts'}


_PROCESS_CACHE = VerifiedFileCache(max_entries=MAX_MERGED_HOST_FILES)


def enable_bulk_receipts(package, workspace):
    """Opt in for a preparer; cache failures never disable byte verification."""
    from bulk_verification_receipts import BulkReceipts
    try:
        store = BulkReceipts(package, workspace)
    except (OSError, ValueError):
        return False
    _PROCESS_CACHE.receipts = store
    def flush():
        try:
            store.flush()
        except (OSError, ValueError):
            pass  # Optional acceleration only; next run hashes the bytes again.
    atexit.register(flush)
    return True


ARCHIVE_THRESHOLD = 256 * 1024 * 1024


def _archive_digest(stream, size, progress):
    # Publish bounded reads, not an ETA or proof that verification succeeded.
    checksum = hashlib.sha256()
    buffer = memoryview(bytearray(1024 * 1024))
    done = 0
    last = -1
    while count := stream.readinto(buffer):
        checksum.update(buffer[:count])
        done += count
        percent = min(99, done * 100 // size)
        if percent > last:
            progress(percent)
            last = percent
    return checksum.hexdigest()


def _report_archive(percent):
    print(f'GAME_ARCHIVE_PROGRESS|{percent}', flush=True)


def original_game_digest(path):
    return _PROCESS_CACHE.digest(path, force=True, archive_progress=_report_archive)


def archive_progress(line):
    match = re.fullmatch(r'GAME_ARCHIVE_PROGRESS\|([0-9]{1,2})', line)
    return f'Checking game archive ({int(match[1])}%)' if match else None


def digest(path, *, force=False, resolved=False):
    return _PROCESS_CACHE.digest(path, force=force, resolved=resolved)


class PackageTree:
    """Find package members under a resolved root with one directory listing per folder (#1328).

    Path.resolve(strict=True) is slow per file on Windows, and checking a map with many asset pack files that
    way made Start time out. member() takes a path only when every part of it is a
    plain folder or regular file in its parent's listing: no link, no junction, nothing outside the root. Then
    root/<the names on disk> is exactly the path resolve() returns. For anything else it returns None and the
    caller resolves as before, so a link, a short name or a missing file is judged the same way as always."""

    def __init__(self, root):
        self.root = Path(root)
        self._folders = {}

    @staticmethod
    def _key(name):
        return name.lower() if os.name == 'nt' else name

    def _listing(self, parts):
        found = self._folders.get(parts)
        if found is None:
            found = {}
            try:
                with os.scandir(self.root.joinpath(*parts)) as entries:
                    for entry in entries:
                        # Two names one key (case-sensitive folders on Windows): leave both to resolve().
                        key = self._key(entry.name)
                        found[key] = None if key in found else entry
            except OSError:
                pass
            self._folders[parts] = found
        return found

    def member(self, relative):
        """(path as resolve() gives it, its DirEntry) for a plain regular file, else None."""
        names = relative.split('/')
        actual = ()
        for index, name in enumerate(names):
            entry = self._listing(actual).get(self._key(name))
            # Only the exact name: lower() is not NTFS's own comparison (Kelvin sign, case-sensitive folders),
            # so any other spelling is left to resolve(), which judges it the way Windows does.
            if entry is None or entry.name != name or name in ('', '.', '..'):
                return None
            try:
                if entry.is_symlink() or entry.is_junction():
                    return None
                plain = (entry.is_file(follow_symlinks=False) if index == len(names) - 1
                         else entry.is_dir(follow_symlinks=False))
            except OSError:
                return None
            if not plain:
                return None
            actual += (entry.name,)
        return self.root.joinpath(*actual), entry

    def walk(self, top):
        """Yield (relative parts, DirEntry) for every entry below top, depth first, from the same listings."""
        pending = [tuple(top)]
        while pending:
            parts = pending.pop()
            listing = self._listing_or_raise(parts)
            for entry in listing:
                yield parts + (entry.name,), entry
                try:
                    if (not entry.is_symlink() and not entry.is_junction()
                            and entry.is_dir(follow_symlinks=False)):
                        pending.append(parts + (entry.name,))
                except OSError:
                    pass

    def _listing_or_raise(self, parts):
        """Every entry of one folder; an unreadable folder raises, as os.walk's onerror did."""
        with os.scandir(self.root.joinpath(*parts)) as entries:
            listed = list(entries)
        found = {}
        for entry in listed:
            key = self._key(entry.name)
            found[key] = None if key in found else entry
        self._folders.setdefault(parts, found)
        return listed


def member_size_is(path, expected):
    """True when the file is still a regular file of the expected size, from a fresh stat.

    Never from the listing: NTFS updates a folder listing's size lazily, for example after a write through
    another hard link, so the listing can show the old size of a changed file."""
    return identity(path)[2] == expected


def metrics():
    return _PROCESS_CACHE.snapshot()


def verify_package(root, *, force=False, merge_manifest=None, skip_cooked=False, progress=None):
    """Verify every current manifest member; reuse only this process's hashes.

    Callers' content census/ownership checks remain separate. Manifest bytes are
    always read fresh, bounded and checked again at the end of the operation.
    """
    root = Path(root).resolve(strict=True)
    manifest_path = root / 'package-manifest.json'
    before = identity(manifest_path)
    with manifest_path.open('rb') as stream:
        raw = stream.read(MAX_PACKAGE_MANIFEST_BYTES + 1)
    if len(raw) > MAX_PACKAGE_MANIFEST_BYTES or identity(manifest_path) != before:
        raise ValueError('Package manifest is too large or changed while reading.')
    result = json.loads(raw)
    if merge_manifest is not None and isinstance(result, dict):
        result = merge_manifest(root, result)
    items = result.get('files') if isinstance(result, dict) else None
    limit = MAX_MERGED_HOST_FILES if merge_manifest is not None else MAX_PACKAGE_FILES
    if not isinstance(items, list) or not 1 <= len(items) <= limit:
        raise ValueError('Invalid package inventory.')
    # Count only members checked here. The loop still validates every row,
    # including the metadata for map assets verified separately at staging.
    if progress is not None:
        total = len(items)
        if skip_cooked:
            total -= sum(1 for row in items if isinstance(row, dict)
                         and isinstance(row.get('path'), str) and row['path'].startswith('content/'))
        done = 0
        if total:
            progress(0, total)
    seen = set()
    # FIX(package-check-no-resolve-per-file) #1328: one listing per folder instead of resolve() per file.
    # Depends on: PackageTree.member returning None for links, junctions and unmatched names, so those still
    # take resolve(strict=True) and the containment check below.
    tree = PackageTree(root)
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('path'), str):
            raise ValueError('Invalid package inventory entry.')
        name = item['path']
        rel = PurePosixPath(name)
        if (not rel.parts or rel.as_posix() != name or rel.is_absolute()
                or '..' in rel.parts or ':' in name or '\\' in name
                or name.casefold() in seen):
            raise ValueError('Unsafe or duplicate package path.')
        seen.add(name.casefold())
        size, expected = item.get('bytes'), item.get('sha256')
        if (type(size) is not int or size < 0 or not isinstance(expected, str)
                or re.fullmatch('[0-9a-f]{64}', expected) is None):
            raise ValueError('Invalid package member digest.')
        if skip_cooked and name.startswith('content/'):
            continue  # Session staging verifies the selected cooked assets against their map manifest.
        found = tree.member(name)
        if found is not None:
            path = found[0]
            if not member_size_is(path, size):
                raise ValueError('Missing, escaped or changed package file: ' + name)
        else:
            path = root.joinpath(*rel.parts).resolve(strict=True)
            if root not in path.parents or identity(path)[2] != size:
                raise ValueError('Missing, escaped or changed package file: ' + name)
        if digest(path, force=force, resolved=found is not None) != expected:
            raise ValueError('Package file failed verification: ' + name)
        if progress is not None:
            done += 1
            if done < total:
                progress(done, total)
    with manifest_path.open('rb') as stream:
        current_raw = stream.read(MAX_PACKAGE_MANIFEST_BYTES + 1)
    if identity(manifest_path) != before or current_raw != raw:
        raise ValueError('Package manifest changed while verifying members.')
    if merge_manifest is not None and merge_manifest(root, json.loads(raw)) != result:
        raise ValueError('Map inventory changed while verifying members.')
    if progress is not None and total:
        progress(done, total)
    return result
