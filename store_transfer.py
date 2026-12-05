"""Compressed transfer copies in the content store (T3BackEndServer#279, Tribes3MapTool#144).

Shared by the backend and T3FrontEndClient (listed in shared-contracts.json); keep both copies identical.

The plain object ``files/<sha256>`` never changes, so older hosts and Starters keep working. A newer
upload may also store ``files/<sha256>.gz``: the same file, gzip-compressed. Readers prefer the copy and
fall back to the plain object on any miss or failure. A copy is always checked by unpacking it, capped at
the plain size, and comparing the plain SHA-256 that the release manifest pins, so a bad or missing copy
can only cause a fallback, never a wrong file. Caches stay keyed by the plain SHA-256.

Release manifests are unchanged; older readers reject unknown fields. A release that has copies also gets
a sidecar next to its manifest, ``<kind>s/<id>/<version>.transfer.json``::

    {"format": 1, "encoding": "gzip", "files": {"<plain sha256>": <compressed bytes>, ...}}

Hosts read the sidecar, so they ask only for copies that exist. Starters download by hash without knowing
the release, so they ask for a copy of each large file and stop asking after repeated misses.
"""
import gzip
import re

ENCODING = 'gzip'
SUFFIX = '.gz'
FORMAT = 1
LEVEL = 6               # Same size as level 9 on map payloads, about 2.5 times faster (Stonehenge2 TA: 30%).
MIN_BYTES = 64 * 1024   # Smaller files gain little and are not worth a second request.
MIN_SAVING = 0.10       # Store a copy only when it is at least 10% smaller.
MAX_SIDECAR_BYTES = 4 * 1024 * 1024
MAX_FILES = 20000
SHA256 = re.compile(r'[0-9a-f]{64}')


class TransferError(ValueError):
    pass


def wanted(plain_bytes):
    """True when a file is large enough to have a compressed copy."""
    return type(plain_bytes) is int and plain_bytes >= MIN_BYTES


def compressed_key(file_key):
    """The copy of ``files/<sha256>`` (with any prefix)."""
    return file_key + SUFFIX


def sidecar_key(manifest_key):
    """``<kind>s/<id>/<version>.json`` -> ``<kind>s/<id>/<version>.transfer.json``."""
    if not manifest_key.endswith('.json'):
        raise TransferError('Not a release manifest key.')
    return manifest_key[:-len('.json')] + '.transfer.json'


def max_compressed(plain_bytes):
    """The most bytes a gzip copy of plain_bytes may take (stored blocks plus header and trailer)."""
    return plain_bytes + plain_bytes // 1000 + 1024


def compress(data):
    """A reproducible gzip copy, or None when the file is too small or would not shrink enough."""
    if not wanted(len(data)):
        return None
    packed = gzip.compress(data, compresslevel=LEVEL, mtime=0)
    return packed if len(packed) <= len(data) * (1 - MIN_SAVING) else None


def sidecar(copies):
    """The sidecar document for {plain sha256: compressed bytes}."""
    return {'format': FORMAT, 'encoding': ENCODING, 'files': dict(sorted(copies.items()))}


def validate_sidecar(doc, rows=None):
    """Return {plain sha256: compressed bytes}; with rows (manifest files), only hashes the release uses."""
    if (not isinstance(doc, dict) or set(doc) != {'format', 'encoding', 'files'} or doc['format'] != FORMAT
            or doc['encoding'] != ENCODING or not isinstance(doc['files'], dict)
            or len(doc['files']) > MAX_FILES):
        raise TransferError('Invalid transfer sidecar.')
    sizes = None if rows is None else {row['sha256']: row['bytes'] for row in rows}
    copies = {}
    for sha, size in doc['files'].items():
        if not isinstance(sha, str) or not SHA256.fullmatch(sha) or type(size) is not int or size <= 0:
            raise TransferError('Invalid transfer sidecar entry.')
        if sizes is None:
            copies[sha] = size
        elif sha in sizes and wanted(sizes[sha]) and size <= max_compressed(sizes[sha]):
            copies[sha] = size
    return copies


def unpacked(source):
    """A reader of the plain bytes in a gzip stream; callers cap and verify what they read."""
    return gzip.GzipFile(fileobj=source, mode='rb')
