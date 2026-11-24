"""Portable archive and manifest rules for the Rust CTF map profile."""
import hashlib
import json
import re
import stat
from zipfile import ZipFile

MAP_ID = re.compile(r'[a-z][a-z0-9-]{0,39}')
SHA256 = re.compile(r'[0-9a-f]{64}')
ARCHIVE_ROUTE = '/api/rust-map-v1/'
MAX_MEMBERS = 128
MAX_MEMBER_BYTES = 4 * 1024**2
MAX_PACKAGE_BYTES = 128 * 1024**2
MAX_ARCHIVE_BYTES = MAX_PACKAGE_BYTES + 128 * 1024
MEMBER = re.compile(r'[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*')
RESERVED = re.compile(r'CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]', re.I)


def _verify_names(names):
    seen = {}
    for name in names:
        parts = name.split('/')
        if (len(name) > 240 or len(parts) > 9
                or any(not MEMBER.fullmatch(part) or RESERVED.fullmatch(part.split('.')[0])
                       for part in parts)):
            raise ValueError('Map package has an invalid member path.')
        for index in range(1, len(parts) + 1):
            prefix = '/'.join(parts[:index])
            if seen.setdefault(prefix.lower(), prefix) != prefix:
                raise ValueError('Map package has conflicting member paths.')


def _verified_rows(rows):
    names = [name for name, _ in rows]
    if not 1 <= len(rows) <= MAX_MEMBERS or len(set(names)) != len(rows) or 'manifest.json' not in names:
        raise ValueError('Map package requires a unique root manifest and a bounded file inventory.')
    _verify_names(names)
    name_set = set(names)
    for name in names:
        parts = name.split('/')
        if any('/'.join(parts[:index]) in name_set for index in range(1, len(parts))):
            raise ValueError('Map package has conflicting file and folder paths.')
    if any(not 0 <= size <= MAX_MEMBER_BYTES for _, size in rows) or sum(size for _, size in rows) > MAX_PACKAGE_BYTES:
        raise ValueError('Map package exceeds the member or total size limit.')


def _regular(path):
    info = path.lstat()
    if getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or stat.S_ISLNK(info.st_mode):
        raise ValueError('Map package has a symlink or reparse point.')
    return info


def directory_rows(root):
    if not stat.S_ISDIR(_regular(root).st_mode):
        raise ValueError('Map package folder is unavailable.')
    rows = []
    pending = [(root, 0)]
    entries = 0
    while pending:
        parent, depth = pending.pop()
        for entry in parent.iterdir():
            entries += 1
            if entries > MAX_MEMBERS * 9:
                raise ValueError('Map package has too many entries.')
            info = _regular(entry)
            if stat.S_ISDIR(info.st_mode) and depth < 8:
                pending.append((entry, depth + 1))
            elif stat.S_ISREG(info.st_mode):
                rows.append((entry.relative_to(root).as_posix(), info.st_size))
            else:
                raise ValueError('Map package has a non-regular member or exceeds the directory depth limit.')
    _verified_rows(rows)
    return sorted(rows)


def copy_member(stream, path, size):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as output:
        remaining = size
        while remaining:
            chunk = stream.read(min(128 * 1024, remaining))
            if not chunk:
                raise ValueError('A map file ended before its declared size.')
            output.write(chunk)
            remaining -= len(chunk)
        if stream.read(1):
            raise ValueError('A map file exceeded its declared size.')


def unzip_package(source, destination):
    if source.stat().st_size > MAX_ARCHIVE_BYTES:
        raise ValueError('Map archive exceeds its size limit.')
    with ZipFile(source) as archive:
        members = archive.infolist()
        if len(members) > MAX_MEMBERS * 9:
            raise ValueError('Map archive has too many entries.')
        if any(row.orig_filename != row.filename or row.flag_bits & 1
               or stat.S_IFMT(row.external_attr >> 16) not in (0, stat.S_IFDIR, stat.S_IFREG)
               for row in members):
            raise ValueError('Map archive contains a link, invalid name, or encrypted member.')
        files = [row for row in members if not row.is_dir()]
        top = {row.filename.split('/')[0] for row in files}
        prefix = next(iter(top)) + '/' if len(top) == 1 and all('/' in row.filename for row in files) else ''
        rows = [(row.filename[len(prefix):], row.file_size) for row in files]
        _verify_names([row.filename.rstrip('/') for row in members])
        _verified_rows(rows)
        for row, (name, size) in zip(files, rows, strict=True):
            with archive.open(row) as stream:
                copy_member(stream, destination / name, size)


def verify_package(root, *, map_id=None, fingerprint=None):
    """Verify portable paths, inventory and hashes. The Rust engine validates gameplay."""
    rows = directory_rows(root)
    raw = (root / 'manifest.json').read_bytes()
    manifest = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    actual = manifest.get('map_id') if isinstance(manifest, dict) else None
    if (not isinstance(actual, str) or not MAP_ID.fullmatch(actual)
            or map_id is not None and actual != map_id or fingerprint is not None and digest != fingerprint):
        raise ValueError('Map ID or manifest fingerprint differs from the requested map.')
    files = manifest.get('files')
    if not isinstance(files, dict) or files.keys() != {name for name, _ in rows if name != 'manifest.json'}:
        raise ValueError('Map manifest does not match the package inventory.')
    for name in files:
        with (root / name).open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != files[name]:
                raise ValueError(f'Map member failed its SHA-256 check: {name}')
    return actual, digest
