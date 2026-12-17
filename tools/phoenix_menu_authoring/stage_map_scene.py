"""Mount a synced map's cooked assets in a private retail menu preview."""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def cached_scene(workspace, map_id):
    if not re.fullmatch(r'[A-Za-z0-9_]+', map_id):
        raise ValueError('Invalid preview map ID')
    session = workspace / 'session-map-downloads'
    receipt = json.loads((session / f'map-{map_id}.json').read_bytes())
    revision = receipt['revision']
    if not re.fullmatch(r'[0-9a-f]{64}', revision):
        raise ValueError('Invalid map cache revision')
    manifest = session / (revision + '.json')
    if digest(manifest) != revision:
        raise ValueError('The cached map manifest failed its checksum')
    payload = json.loads(manifest.read_bytes())
    level = payload['map_definitions'][map_id]['level']
    if set(payload['maps']) != {map_id} or not re.fullmatch(r'[A-Za-z0-9_]+', level):
        raise ValueError('The cached map manifest does not match this scene')

    assets, verified = {}, {}
    for row in payload['files']:
        name = PurePosixPath(row['path'])
        if name.parts[:1] != ('content',) or name.suffix not in {'.uasset', '.umap', '.uexp', '.ubulk', '.uptnl'}:
            continue
        relative = name.parts[1:]
        if (len(relative) < 3 or relative[0] not in {'Community', 'Maps'}
                or any(not re.fullmatch(r'[A-Za-z0-9_. -]+', part) or part == '..' for part in relative)):
            raise ValueError('Invalid cooked asset destination')
        sha = row['sha256']
        if not re.fullmatch(r'[0-9a-f]{64}', sha) or relative in assets:
            raise ValueError('Invalid or duplicate cooked asset')
        if sha not in verified:
            for cache in (session, workspace / 'map-downloads'):
                candidate = cache / (sha + '.asset')
                if candidate.is_file() and candidate.stat().st_size == row['bytes'] and digest(candidate) == sha:
                    verified[sha] = candidate
                    break
        if sha not in verified or verified[sha].stat().st_size != row['bytes']:
            raise ValueError(f'The map asset is missing or failed verification: {name}')
        assets[relative] = verified[sha]

    world = ('Maps', 'Community', map_id, level)
    if world[:-1] + (level + '.umap',) not in assets:
        raise ValueError('The cached map has no cooked level')
    return '/Game/' + '/'.join(world), assets


def mount_scene(content, assets):
    root = content.resolve(strict=True)
    for relative, source in assets.items():
        destination = root.joinpath(*relative)
        if destination.resolve() != destination or destination.exists():
            raise ValueError(f'The preview asset destination is already in use: {destination}')
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.link(source, destination)
