"""Contract for the cooked, Windows retail Phoenix menu input."""

import hashlib
import json
import re
from zipfile import ZipFile


DIRECTORY = 'RetailMenu/'
MANIFEST = 'package.json'
WIDGET = '/Game/Community/PhoenixMenu/WBP_PhoenixMenu.WBP_PhoenixMenu_C'
WIDGET_FILES = frozenset({'PhoenixMenu/WBP_PhoenixMenu.uasset', 'PhoenixMenu/WBP_PhoenixMenu.uexp'})
LINEUP = 'retail-armor-lineup.lua'
MAX_BYTES = 32 * 1024**2


# Only known camera rigs can be selected. Never pass profile text to Unreal.
# FIX(retired-bundled-maps) The Rollercoaster (2026) desert scenes went with that map (#738); a saved "oasis" or
# "bridge" reads as the default.
# Depends on: read_scene returning the default for a key HOME_SCENES does not hold.
HOME_SCENES = {'default': 'Air Arena (default)'}


def read_scene(profile):
    try:
        with (profile / 'home-scene.txt').open(encoding='ascii') as stream:
            key = stream.read(32).strip()
    except (OSError, UnicodeError):
        return 'default'
    return key if key in HOME_SCENES else 'default'


def save_scene(profile, key):
    from uuid import uuid4

    if key not in HOME_SCENES:
        raise ValueError('Unknown home scene.')
    profile.mkdir(parents=True, exist_ok=True)
    temp = profile / f'home-scene-{uuid4().hex}.tmp'
    try:
        temp.write_text(key, encoding='ascii')
        temp.replace(profile / 'home-scene.txt')
    finally:
        temp.unlink(missing_ok=True)


def asset_name(name):
    return name == LINEUP or re.fullmatch(
        r'PhoenixMenu/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.(?:uasset|uexp|ubulk|uptnl)', name)


def verify(raw, load):
    """Return the map ID and hash-verified loose widget/scene files."""
    if len(raw) > 65536:
        raise ValueError('Retail menu manifest exceeds its size limit.')
    doc = json.loads(raw)
    if (set(doc) != {'format', 'engine', 'widget', 'menuMap', 'files'}
            or doc['format'] != 1 or doc['engine'] != '5.3.2' or doc['widget'] != WIDGET
            or not re.fullmatch(r'[A-Za-z0-9_]+', doc['menuMap']) or not isinstance(doc['files'], list)):
        raise ValueError('Unsupported retail Phoenix menu package.')
    files, names, size = {}, set(), 0
    for row in doc['files']:
        name = row['path']
        if (set(row) != {'path', 'bytes', 'sha256'} or not asset_name(name)
                or name.casefold() in names or type(row['bytes']) is not int or row['bytes'] <= 0
                or not re.fullmatch(r'[0-9a-f]{64}', row['sha256'])):
            raise ValueError('Invalid retail Phoenix menu asset inventory.')
        names.add(name.casefold())
        size += row['bytes']
        if size > MAX_BYTES:
            raise ValueError('Retail menu assets exceed their size limit.')
        data = load(name, row['bytes'])
        if len(data) != row['bytes'] or hashlib.sha256(data).hexdigest() != row['sha256']:
            raise ValueError(f'Retail menu asset checksum mismatch: {name}')
        files[name] = data
    if not WIDGET_FILES <= files.keys() or LINEUP not in files:
        raise ValueError('Retail Phoenix menu is missing its widget or armor lineup.')
    return doc['menuMap'], files


def read_archive(path, expected):
    if path.stat().st_size > MAX_BYTES or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError('The retail menu archive does not match the build pin.')
    with ZipFile(path) as archive:
        members = archive.infolist()
        if len(members) > 65 or len({item.filename.casefold() for item in members}) != len(members):
            raise ValueError('Invalid retail menu archive inventory.')

        def load(name, size):
            member = archive.getinfo(name)
            if member.file_size > size:
                raise ValueError('Retail menu archive member exceeds its declared size.')
            return archive.read(member)

        raw = load(MANIFEST, 65536)
        _, assets = verify(raw, load)
        if set(archive.namelist()) != {MANIFEST, *assets}:
            raise ValueError('Retail menu archive contains unmanaged files.')
    return {DIRECTORY + name: data for name, data in {MANIFEST: raw, **assets}.items()}
