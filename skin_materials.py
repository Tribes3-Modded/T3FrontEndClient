"""Only mount the exact reviewed material cook, never client-provided content."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import player_profile as profile

WORLD_PACK = 'WeaponSkinsWorld'
WORLD_SHA256 = 'de62088c7791af0a8faa641e379407d6bd511da3bf67dd5006deecbd75c24f29'
WORLD_FILE_LIMIT = 8 * 1024**2
_WORLD_SKINS = {
    'WeaponSkinsLocal': frozenset(profile.WEAPON_SKINS.values()),
    profile.CHAMPION_WEAPON_PACK: profile.CHAMPION_WEAPON_SKINS.keys(),
    profile.THUMPER_WEAPON_PACK: profile.THUMPER_SHA256.keys(),
}

STUDIO_SHA256 = {
    'M_StudioBody.uasset': '0457da7e8e254bb44219bb8ca1b90eb08933602a3325dc0aea9064861b97f5b1',
    'M_StudioBody.uexp': '8e7ea570bb16b2284be14bd6a5263a9e6cea6e2ce3d3b01778370b7b78f9344d',
    'M_StudioFirst.uasset': '31f11080c0d60d9a828496a9df6e6b592bb4d590e5f98caae8d575095e30b4c9',
    'M_StudioFirst.uexp': 'e61b9ffd280da1ab1d7fd2fd891cd3d4a5c6e5a4d80dbf1284b7029151c64213',
}


def verify_studio_materials(source, destination=None):
    source = Path(source).absolute()
    if (not STUDIO_SHA256 or source.resolve(strict=True) != source
            or {p.name for p in source.iterdir()} != STUDIO_SHA256.keys()):
        raise ValueError('Unknown Skin Studio material inventory.')
    for name, digest in STUDIO_SHA256.items():
        item = source / name
        if item.resolve(strict=True) != item or not item.is_file():
            raise ValueError('Invalid Skin Studio material path.')
        with item.open('rb') as stream:
            data = stream.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('Unverified Skin Studio material.')
        if destination is not None:
            (destination / name).write_bytes(data)


def _world_folder(parts):
    return (len(parts) == 1 and parts[0] in _WORLD_SKINS
            or len(parts) == 2 and parts[1] in _WORLD_SKINS.get(parts[0], ()))


def world_file(relative):
    parts = relative.split('/')
    if not re.fullmatch(r'[A-Za-z0-9_]{1,100}\.(uasset|uexp)', parts[-1]):
        return False
    if len(parts) == 2 and parts[0] == 'WeaponSkinsLocal':
        return parts[1].split('.')[0] in ('M_WeaponSkinBody', 'M_WeaponSkinChamber')
    return len(parts) == 3 and _world_folder(parts[:-1])


def verify_world_materials(source, destination=None):
    """Check every path and hash the exact bytes entering the private mount."""
    source = Path(source).absolute()
    if source.resolve(strict=True) != source:
        raise ValueError('Invalid weapon world material path.')
    entries = []
    total = 0
    pending = [source]
    while pending:
        for item in pending.pop().iterdir():
            relative = item.relative_to(source)
            if item.resolve(strict=True) != item:
                raise ValueError('Linked weapon world material.')
            if item.is_dir() and _world_folder(relative.parts):
                pending.append(item)
                continue
            name = relative.as_posix()
            if len(entries) >= 256 or not item.is_file() or not world_file(name):
                raise ValueError('Unexpected weapon world material.')
            data = profile._read(item, WORLD_FILE_LIMIT)
            total += len(data)
            if not data or total > 64 * 1024**2:
                raise ValueError('Weapon world materials exceed size limits.')
            entries.append([name, hashlib.sha256(data).hexdigest()])
            if destination is not None:
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
    digest = hashlib.sha256(json.dumps(sorted(entries), separators=(',', ':')).encode()).hexdigest()
    if not entries or digest != WORLD_SHA256:
        raise ValueError('Unverified weapon world materials.')
    return sorted(name for name, _ in entries)


def staged_world(source, game):
    return _staged(source, game, WORLD_PACK, verify_world_materials)


def staged_studio(source, game):
    return _staged(source, game, 'SkinStudio', verify_studio_materials)


@contextmanager
def _staged(source, game, pack, verify):
    content = game / 'Topaz/Content'
    parent = content / 'Community'
    target = parent / pack
    if content.resolve(strict=True) != content or os.path.lexists(target):
        raise ValueError(f'{pack} requires its own game namespace.')
    created = not parent.exists()
    parent.mkdir(exist_ok=True)
    if parent.resolve(strict=True) != parent:
        raise ValueError(f'Invalid {pack} parent.')
    try:
        with TemporaryDirectory(dir=parent, prefix='.studio-') as folder:
            candidate = Path(folder) / target.name
            candidate.mkdir()
            verify(source, candidate)
            candidate.rename(target)
            try:
                yield target
            finally:
                target.rename(candidate)
    finally:
        if created:
            try:
                parent.rmdir()
            except OSError:
                pass
