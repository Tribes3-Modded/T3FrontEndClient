"""Signed, optional official cosmetics. Match hosts and players cannot supply download URLs."""
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from functools import lru_cache
from http.client import HTTPException
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.request import Request, build_opener

import player_profile as profile
import release_channel
import skin_materials
from skin_contract import OFFICIAL_ID, validate_designs
from starter_tls import StarterHTTPSHandler
from starter_update import DirectRedirect, atomic_write, encoded, sha
from starter_update_signing import verify
from store_address import PRIMARY, fallback_open

DOMAIN = 'phoenix-official-skins-v1'
MAX_INDEX = 512 * 1024
MAX_TOTAL = 512 * 1024**2
MAX_FILES = 768
MAX_MODELS = 256
MAX_DESIGNS = 128
MAX_LIFETIME = 180 * 86400
MAX_SECONDS = 240
MATERIALS = frozenset(f'SkinStudio/{name}.{ext}' for name in ('M_StudioBody', 'M_StudioFirst')
                      for ext in ('uasset', 'uexp'))
MODEL = re.compile(r'models/[a-f0-9]{16}\.t3m')
COOKED = re.compile(r'[A-Za-z0-9_]{1,100}\.(?:uasset|uexp|ubulk)')
RESERVED = re.compile(r'CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]', re.I)
FAILURES = (ValueError, OSError, RuntimeError, HTTPException, subprocess.SubprocessError)


def file_limit(name):
    """Only existing picker data and the recognized Windows cook layouts."""
    if name == 'catalog.json':
        return 1024**2
    if name in MATERIALS:
        return 8 * 1024**2
    if MODEL.fullmatch(name):
        return 68 * 1024**2
    parts = name.split('/')
    if COOKED.fullmatch(parts[-1]) and not RESERVED.fullmatch(parts[-1].split('.')[0]):
        if parts[0] == skin_materials.WORLD_PACK and skin_materials.world_file('/'.join(parts[1:])):
            return skin_materials.WORLD_FILE_LIMIT
        if parts[0] == 'skins' and (len(parts) == 2 or
                                     len(parts) == 3 and parts[1] in profile.WEAPON_SKINS.values()):
            return 16 * 1024**2
        if (parts[0] == profile.THUMPER_WEAPON_PACK and len(parts) == 3
                and parts[1] in profile.THUMPER_SHA256):
            return 16 * 1024**2
        if (parts[0] == profile.CHAMPION_WEAPON_PACK and len(parts) == 3
                and parts[1] in profile.CHAMPION_WEAPON_SKINS):
            return 32 * 1024**2
    raise ValueError('Unsupported official skin file.')


def _check_pack(files, folder, pins):
    rows = sorted([name.removeprefix(folder + '/'), record['sha256']] for name, record in files.items()
                  if name.startswith(folder + '/'))
    if rows:
        allowed = pins.get(len(rows), ()) if isinstance(pins, dict) else pins
        if sha(json.dumps(rows, separators=(',', ':')).encode()) not in allowed:
            raise ValueError(f'Unrecognized official skin cook in {folder}.')


def validate_index(index, channel):
    if (not isinstance(index, dict) or set(index) !=
            {'format', 'channel', 'revision', 'issued', 'expires', 'designs', 'files'}
            or index['format'] != DOMAIN or index['channel'] != channel
            or channel not in ('stable', 'test')
            or any(type(index[k]) is not int for k in ('revision', 'issued', 'expires'))
            or not 1 <= index['revision'] < 2**31
            or not 0 < index['expires'] - index['issued'] <= MAX_LIFETIME):
        raise ValueError('Invalid official skin release.')
    designs = index['designs']
    if not isinstance(designs, dict) or len(designs) > MAX_DESIGNS:
        raise ValueError('Invalid official skin list.')
    for key, row in designs.items():
        if (not OFFICIAL_ID.fullmatch(key)
                or not isinstance(row, dict) or set(row) - {'requiresGrant'} != {'name', 'design'}
                or type(row.get('requiresGrant', False)) is not bool
                or not isinstance(row['name'], str) or not row['name'].isprintable()
                or not row['name'].strip() or len(row['name']) > 80
                or not isinstance(row['design'], dict) or 'official' in row['design']
                or validate_designs([row['design']]) != [row['design']]):
            raise ValueError('Invalid official skin design.')
    files = index['files']
    if (not isinstance(files, dict) or len(files) > MAX_FILES
            or len(set(name.lower() for name in files)) != len(files)):
        raise ValueError('Invalid official skin inventory.')
    for name, row in files.items():
        if (not isinstance(row, dict) or set(row) != {'bytes', 'sha256'}
                or type(row['bytes']) is not int or not 0 < row['bytes'] <= file_limit(name)
                or not isinstance(row['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', row['sha256'])):
            raise ValueError('Invalid official skin file record.')
    if (sum(row['bytes'] for row in files.values()) > MAX_TOTAL
            or sum(bool(MODEL.fullmatch(name)) for name in files) > MAX_MODELS
            or 'catalog.json' not in files and any(MODEL.fullmatch(name) for name in files)):
        raise ValueError('Official skin inventory is incomplete or oversized.')
    if MATERIALS.intersection(files) and not MATERIALS.issubset(files):
        raise ValueError('Incomplete Skin Studio material set.')
    _check_pack(files, 'skins', profile.WEAPON_SKIN_PACK_SHA256)
    _check_pack(files, skin_materials.WORLD_PACK, {skin_materials.WORLD_SHA256})
    _check_pack(files, profile.CHAMPION_WEAPON_PACK, profile.CHAMPION_WEAPON_PACK_SHA256)
    for slug, digest in profile.THUMPER_SHA256.items():
        _check_pack(files, f'{profile.THUMPER_WEAPON_PACK}/{slug}', {digest})


@lru_cache(maxsize=4)
def _verified(raw, channel):
    # Signed content alone is cached. Freshness and downgrade checks run on every sync.
    if len(raw) > MAX_INDEX:
        raise ValueError('Official skin index exceeds its size limit.')
    envelope = json.loads(raw)
    if (not isinstance(envelope, dict)
            or set(envelope) != {'payload', 'signature'}
            or any(not isinstance(v, str) for v in envelope.values())):
        raise ValueError('Invalid official skin envelope.')
    payload = b64decode(envelope['payload'], validate=True)
    if not verify(payload, b64decode(envelope['signature'], validate=True)):
        raise ValueError('Official skin signature failed.')
    index = json.loads(payload)
    if payload != encoded(index):
        raise ValueError('Noncanonical official skin metadata.')
    validate_index(index, channel)
    return index


def _location(state, root):
    channel = release_channel.current(root) if root is not None else None
    channel = channel or 'stable'
    return profile._child(Path(state).absolute(), 'official-skins/' + channel), channel


def _library(base, index):
    # Design-only updates reuse the exact same preview and cook files.
    return profile._child(base, sha(encoded(index['files'])))


def _local(state, root):
    if state is not None:
        try:
            base, channel = _location(state, root)
            raw = profile._read(profile._child(base, 'active.json'), MAX_INDEX)
            index = _verified(raw, channel)
            library = _library(base, index)
            if library.is_dir():
                return index, library
        except FAILURES:
            pass
    return {}, None


def official_library(state, root=None):
    """No network or large file hashing on match launch. Native staging rechecks cook pins."""
    index, library = _local(state, root)
    return library if index.get('files') else None


def official_designs(state, root=None):
    """Names and local preview data. Only target and official ID travel to the match."""
    return deepcopy(_local(state, root)[0].get('designs', {}))


def _download(key, limit, deadline):
    # No redirects, including to other HTTPS origins. Only local constants and checked digests form URLs.
    opener = fallback_open(build_opener(StarterHTTPSHandler(), DirectRedirect()).open)
    request = Request(f'{PRIMARY}/skins/{key}', headers={'User-Agent': 'T3-Community-Starter/skins'})
    with opener(request, timeout=12) as response:
        raw = bytearray()
        while len(raw) <= limit:
            if time.monotonic() >= deadline:
                raise ValueError('Official skin download timed out.')
            block = response.read1(min(128 * 1024, limit + 1 - len(raw)))
            if not block:
                return bytes(raw)
            raw.extend(block)
    raise ValueError('Official skin download is oversized.')


def _cached(library, name, row):
    if library is not None:
        try:
            path = profile._child(library, name)
            if path.is_file() and path.stat().st_size == row['bytes']:
                raw = profile._read(path, row['bytes'])
                if sha(raw) == row['sha256']:
                    return raw
        except (ValueError, OSError):
            pass
    return None


def check_previews(catalog, files):
    """Keep preview references inside the signed model inventory."""
    data = json.loads(catalog)
    if (not isinstance(data, dict) or type(data.get('format')) is not int or data['format'] != 1
            or not isinstance(data.get('weapons'), dict) or not data['weapons']):
        raise ValueError('Invalid official weapon catalog.')
    for weapon, views in data['weapons'].items():
        if (not weapon.strip() or len(weapon) > 80 or not isinstance(views, dict) or not views
                or not views.keys() <= {'First person', 'Third person', 'Shared'}):
            raise ValueError('Invalid official weapon views.')
        for variants in views.values():
            if not isinstance(variants, dict) or not variants:
                raise ValueError('Invalid official weapon variants.')
            for label, filename in variants.items():
                if not label.strip() or len(label) > 120:
                    raise ValueError('Invalid official weapon name.')
                if filename is not None and (not isinstance(filename, str) or 'models/' + filename not in files):
                    raise ValueError('Missing official weapon model.')


def _retire(base, previous, active, source):
    # Remove only members named in the signed inventory we have just superseded.
    # Preserve a prior generation for rollback and for clients that already opened the picker.
    if previous is None:
        return
    try:
        retired = _library(base, previous)
        if retired not in (active, source):
            folders = {retired}
            for name in previous['files']:
                path = profile._child(retired, name)
                path.unlink(missing_ok=True)
                while path.parent != retired:
                    path = path.parent
                    folders.add(path)
            for path in sorted(folders, key=lambda p: len(p.parts), reverse=True):
                path.rmdir()
    except FAILURES:
        pass  # A locked preview can outlive the application of a new release.


def _install(base, index, old, raw, deadline):
    files = index['files']
    library = _library(base, index)
    source = _library(base, old) if old else None
    existing = library.exists()
    if not existing and shutil.disk_usage(base).free < sum(v['bytes'] for v in files.values()) + 256 * 1024**2:
        raise ValueError('Insufficient disk space for official skins.')

    groups = {}
    for name, row in files.items():
        groups.setdefault((row['sha256'], row['bytes']), []).append(name)

    def populate(names):
        name = names[0]
        if time.monotonic() >= deadline:
            raise ValueError('Official skin download timed out.')
        row = files[name]
        data = _cached(library, name, row) if existing else None
        missing = names
        if data is not None:
            missing = names[1:]
        elif source != library:
            data = _cached(source, name, row)
        if data is None:
            data = _download('files/' + row['sha256'], row['bytes'], deadline)
            if len(data) != row['bytes'] or sha(data) != row['sha256']:
                raise ValueError('Official skin content did not match the signed inventory.')
        for path in missing:
            if not existing or path == name or _cached(library, path, row) is None:
                atomic_write(profile._child(candidate, path), data)

    with TemporaryDirectory(prefix='.install-', dir=base) as temporary:
        candidate = library if existing else Path(temporary) / 'library'
        candidate.mkdir(exist_ok=True)
        for folder in sorted({Path(n).parent for n in files if '/' in n}):
            profile._child(candidate, folder).mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(populate, groups.values()))
        if 'catalog.json' in files:
            check_previews(profile._read(profile._child(candidate, 'catalog.json'), file_limit('catalog.json')), files)
        if MATERIALS.issubset(files):
            from skin_materials import verify_studio_materials
            verify_studio_materials(profile._child(candidate, 'SkinStudio'))
        if any(name.startswith(skin_materials.WORLD_PACK + '/') for name in files):
            skin_materials.verify_world_materials(profile._child(candidate, skin_materials.WORLD_PACK))
        if index['expires'] <= time.time() or time.monotonic() >= deadline:
            raise ValueError('Official skin update expired before activation.')
        if candidate != library:
            candidate.rename(library)
        active = profile._child(base, 'active.json')
        previous = None
        if source is not None and source != library:
            backup = profile._child(base, 'previous.json')
            if backup.exists():
                previous = _verified(profile._read(backup, MAX_INDEX), index['channel'])
            atomic_write(backup, profile._read(active, MAX_INDEX))
        atomic_write(active, raw)
        _retire(base, previous, library, source)


def sync_official_skins(state, root=None):
    """Run off the UI thread. A failed download leaves the active signed inventory selected."""
    try:
        base, channel = _location(state, root)
        with closing(profile._acquire_profile_lock(base)):
            deadline = time.monotonic() + MAX_SECONDS
            raw = _download(channel + '.json', MAX_INDEX, deadline)
            index = _verified(raw, channel)
            now = int(time.time())
            if not index['issued'] <= now + 300 or index['expires'] <= now:
                raise ValueError('Official skin index is outside its validity window.')
            active = profile._child(base, 'active.json')
            old = _verified(profile._read(active, MAX_INDEX), channel) if active.exists() else None
            if old and (index['revision'] < old['revision']
                        or index['revision'] == old['revision'] and old != index):
                raise ValueError('Rejected a downgraded or conflicting official skin revision.')
            _install(base, index, old, raw, deadline)
            return _library(base, index)
    except FAILURES as exc:
        raise ValueError(f'Could not refresh official skins. {exc}') from exc
