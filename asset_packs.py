"""The asset pack gameplay data a match plays with (T3BackEndServer docs/ASSET_PACKS.md, #857; #614 here).

A host that plays a map naming ``asset_packs`` announces, with the match, the exact ``pack.json`` of each
pack by id, version, SHA-256 and size (``assetPacks`` on the match target, community_transport). Collision
comes from that file, so the client must build it from the same bytes as the host. This module:

* gets each announced ``pack.json`` by SHA-256: the local cache first, then the content store
  (``files/<sha256>``), then the host's lobby file route, and checks its size and SHA-256;
* builds the runtime rows the client Lua builds collision from (``asset_pack_contract.runtime_rows``) at the
  map's ``source_units_per_metre`` (``asset_pack_contract.requested`` on the map's objectives.lua);
* notes, per pack, whether the cooked model for exactly the announced version is installed.

Any problem with the gameplay data refuses the join (``AssetPackRefused``): the client never plays against
different collision from the host. The model is optional: without it, or with another version, the actor
draws retail and plays with the same collision. Nothing here runs for a match without an announcement.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import uuid

import asset_pack_contract as apc

CACHE = 'asset-packs'
AGENT = 'T3-Community-Starter/asset-packs'  # r2.dev refuses Python's default User-Agent
TIMEOUT = 15
# Roles the client can build on its copy of the retail actor today (step 1: the TA generator). A pack role the
# host would build and the client can't refuses the join, rather than playing with different collision.
# FIX(asset-pack-client-roles) #627
# Depends on: lua/asset_pack_shapes.lua pack_actors/place_actor building the plain station and pad actors (#626),
# and asset_pack_contract.NO_RETAIL_ROLES naming exactly those roles. A role outside this set refuses the join.
CLIENT_ROLES = frozenset({'generator'}) | apc.NO_RETAIL_ROLES
MAX_OBJECTIVES = 8 * 1024 * 1024
MODEL_RECORD = 4096
ASSET_PATH = re.compile(r'/Game/Community/AssetPacks/(T1|T2|TV|TA)/(BASE|VEH)/[A-Za-z0-9_/]{1,200}\.[A-Za-z0-9_]{1,128}')
REFUSED = 'This match uses asset pack {pack} {version}, and its gameplay data could not be verified ({reason}). Try joining again.'


class AssetPackRefused(ValueError):
    """The client can't build the collision the host plays with, so it does not join."""


# X-T3-Starter-Release (community_transport.STARTER_RELEASE_HEADER) for a Starter run without RELEASE.json.
SOURCE_BUILD = 'source'


def starter_release(root):
    """What this Starter sends as X-T3-Starter-Release, or None to send nothing.

    A released Starter sends its RELEASE.json version and a checkout (no RELEASE.json) sends 'source'. A
    RELEASE.json that can't be read sends nothing, so the host refuses it on asset pack maps rather than let
    it pass as a source build (T3BackEndServer docs/ASSET_PACKS.md, "Compatibility")."""
    from release_contract import RELEASE_FILE, read_release_file
    path = Path(root) / RELEASE_FILE
    if not path.exists():
        return SOURCE_BUILD
    try:
        return read_release_file(path.read_bytes())['version']
    except (OSError, ValueError, KeyError, TypeError):
        return None


def cache_file(workspace, sha):
    if not isinstance(sha, str) or not apc.SHA256.fullmatch(sha):
        raise AssetPackRefused('Invalid asset pack hash.')
    return Path(workspace) / CACHE / 'files' / (sha + '.json')


def _verified(raw, row):
    return (isinstance(raw, (bytes, bytearray)) and len(raw) == row['bytes']
            and hashlib.sha256(raw).hexdigest() == row['sha256'])


def cached(workspace, row):
    """The cached pack.json bytes for an announced row, or None when absent or not the announced bytes."""
    path = cache_file(workspace, row['sha256'])
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size != row['bytes']:
            return None
        raw = path.read_bytes()
    except OSError:
        return None
    return raw if _verified(raw, row) else None


def _store(workspace, row, raw):
    path = cache_file(workspace, row['sha256'])
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def store_get(store, opener, row):
    """pack.json from the content store's files/<sha256>, or None when the store can't supply it."""
    import urllib.request
    base, prefix = store
    url = f'{base}/{prefix.strip("/") + "/" if prefix else ""}files/{row["sha256"]}'
    request = urllib.request.Request(url, headers={'User-Agent': AGENT})
    with opener(request, timeout=TIMEOUT) as response:
        if response.status != 200:
            return None
        return response.read(row['bytes'] + 1)


def fetch(announcement, workspace, *, store=None, store_open=None, host_get=None, check=None, emit=print):
    """Make sure every announced pack.json is cached and verified; returns {pack id: cached path}.

    The order is the local cache, the content store, then the host (``host_get(sha256, bytes)`` returns the
    bytes). A source that fails or answers with other bytes is skipped; when none supplies the exact bytes
    the join is refused."""
    announcement = apc.validated_announcement(announcement)
    result = {}
    for row in announcement['packs']:
        if check is not None:
            check()
        source = 'cache'
        raw = cached(workspace, row)
        reasons = []
        for name, get in (('store', (lambda: store_get(store, store_open, row))
                           if store is not None and store_open is not None else None),
                          ('host', (lambda: host_get(row['sha256'], row['bytes'])) if host_get is not None else None)):
            if raw is not None:
                break
            if get is None:
                continue
            try:
                candidate = get()
            except Exception as exc:  # noqa: BLE001 - every source failure moves on to the next source
                if check is not None:
                    check()
                reasons.append(f'{name}: {type(exc).__name__}')
                continue
            if _verified(candidate, row):
                raw, source = bytes(candidate), name
            else:
                reasons.append(f'{name}: SHA-256 or size mismatch' if candidate is not None else f'{name}: missing')
        if raw is None:
            emit(f'ASSET_PACK_UNAVAILABLE|id={row["id"]}|version={row["version"]}|reason={"; ".join(reasons) or "no source"}')
            raise AssetPackRefused(REFUSED.format(pack=row['id'], version=row['version'],
                                                  reason='; '.join(reasons) or 'no source'))
        if source != 'cache':
            _store(workspace, row, raw)
        emit(f'ASSET_PACK_READY|id={row["id"]}|version={row["version"]}|source={source}')
        result[row['id']] = cache_file(workspace, row['sha256'])
    return result


def installed_model(workspace, pack_id):
    """The version of the cooked model installed for a pack, or None.

    The model installer writes ``asset-packs/models/<id>.json`` ({id, version}) once the model's files are
    verified and staged. REQUIRED FOLLOW-UP for #614, not optional (DMW, Dec 19): that installer (download
    from the store, verify, stage under content/Community/AssetPacks/) is not built yet, so this returns None
    until it is, and every pack actor keeps the retail look."""
    if not isinstance(pack_id, str) or not apc.PACK_ID.fullmatch(pack_id):
        return None
    path = Path(workspace) / CACHE / 'models' / (pack_id + '.json')
    try:
        raw = path.read_bytes() if path.is_file() and not path.is_symlink() else None
        record = json.loads(raw) if raw is not None and len(raw) <= MODEL_RECORD else None
    except (OSError, ValueError, RecursionError):
        return None
    if (not isinstance(record, dict) or record.get('id') != pack_id or not isinstance(record.get('version'), str)
            or not apc.VERSION.fullmatch(record['version'])):
        return None
    return record['version']


def _model(document, role, asset_root):
    """{mesh, kind} for a role's static model under the pack's asset root, else None (retail look)."""
    entry = document.get('roles', {}).get(role)
    model = entry.get('model') if isinstance(entry, dict) else None
    if not isinstance(model, dict):
        return None
    mesh, kind = model.get('mesh'), model.get('mesh_kind')
    if (not isinstance(mesh, str) or not ASSET_PATH.fullmatch(mesh) or not isinstance(asset_root, str)
            or not mesh.startswith(asset_root.rstrip('/') + '/')):
        return None
    if kind != 'static':
        # REQUIRED FOLLOW-UP for #614, not optional (DMW, Dec 19): draw skeletal models, the TA generator with
        # its damage morphs. Until then the role keeps the retail look.
        return None
    return {'mesh': mesh, 'kind': kind}


def match_rows(announcement, objectives_text, workspace, *, emit=print):
    """{gameplay, models} for the selected map, from the cached pack.json files ``fetch`` verified.

    ``gameplay`` is ``asset_pack_contract.runtime_rows``; ``models`` maps a role to the model to draw, only for a
    pack whose installed model is exactly the announced version. Raises AssetPackRefused on anything that would
    leave this client with different collision from the host."""
    try:
        announcement = apc.validated_announcement(announcement)
        ids, units = apc.requested(objectives_text)
    except apc.AssetPackError as exc:
        raise AssetPackRefused(f'This match announced asset packs the map does not name correctly ({exc}).') from exc
    announced = tuple(row['id'] for row in announcement['packs'])
    if tuple(apc.resolve(None, ids)) != announced:
        raise AssetPackRefused('The host announced different asset packs from the ones this map names.')
    packs, documents = [], {}
    for row in announcement['packs']:
        raw = cached(workspace, row)
        if raw is None:
            raise AssetPackRefused(REFUSED.format(pack=row['id'], version=row['version'], reason='not cached'))
        try:
            document = apc.load_pack(raw)
        except apc.AssetPackError as exc:
            raise AssetPackRefused(REFUSED.format(pack=row['id'], version=row['version'], reason=exc)) from exc
        documents[row['id']] = document
        packs.append((row['id'], row['version'], row['sha256'], document))
    try:
        gameplay = apc.runtime_rows(packs, units)
    except apc.AssetPackError as exc:
        raise AssetPackRefused(f'This match uses asset packs this Starter cannot read ({exc}).') from exc
    unsupported = sorted(set(gameplay['roles']) - CLIENT_ROLES)
    if unsupported:
        raise AssetPackRefused('Update your Starter to join this map: it cannot build '
                               + ', '.join(unsupported) + ' collision yet.')
    # FIX(asset-pack-model-version-match) #614
    # Depends on: installed_model reading the version the model installer recorded, and the host announcing the
    # exact pack.json version it plays with. Any other version, or a skeletal model, keeps the retail look.
    models = {}
    for role, row in sorted(gameplay['roles'].items()):
        pack = next(item for item in announcement['packs'] if item['id'] == row['pack'])
        installed = installed_model(workspace, pack['id'])
        model = _model(documents[pack['id']], role, documents[pack['id']].get('asset_root'))
        if installed == pack['version'] and model is not None:
            models[role] = dict(model, pack=pack['id'], version=pack['version'])
            state = 'model'
        else:
            state = 'retail_look'
        emit(f'ASSET_PACK_ROLE|id={pack["id"]}|version={pack["version"]}|role={role}|look={state}'
             f'|installed_model={installed or "none"}')
    for role, reason in sorted(gameplay['retail'].items()):
        emit(f'ASSET_PACK_RETAIL|role={role}|reason={reason}')
    return {'gameplay': gameplay, 'models': models}
