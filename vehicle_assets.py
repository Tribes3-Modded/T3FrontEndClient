"""Required fleet cooks for an explicitly opted-in match (#258, #613, T3BackEndServer#879).

Call fetch after asset_packs.fetch, then staged inside the owned game's ExitStack
after checking the selected map's objectives. The announcement pins gameplay
bytes. The Starter independently pins the cook, including its pack.json entry.
No map or host can provide extra game paths or select an unreviewed cook.
"""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
from http.client import HTTPException
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile, TemporaryDirectory
import urllib.request

import asset_pack_contract as contract
import asset_packs
from asset_packs import AssetPackRefused


PACK_ID = 'TA-VEH'
VERSION = '2026.12.31.001'
PACK = {'id': PACK_ID, 'version': VERSION, 'bytes': 291112,
        'sha256': '1e64faaf510ec9fe8be0c9c3e44bc62dca795537b7bf2d4676962968004ed4c4'}
MANIFEST = {'bytes': 175657, 'sha256': 'c08b54ef113f98756b027d422f5b9d1d9112863cde479504e6f025977062c64d'}
NAMESPACE = 'Community/AssetPacks/TA/VEH'
# TA-BASE 2026.12.29.004 (Map Tool 43bdfb59) and TA-VEH 2026.12.31.001 (Map Tool 1fffc6ee): store manifests as published.
# TA-VEH's riders' sitting clips lie beside each hull (GravCycle/, Shrike/) and are mounted with it; nothing plays
# them yet (T3BackEndServer#1452).
# Both are cooked from FBX whose bind equals each bone's time-0 transform (Tribes3MapTool#460), so Unreal
# holds the terminal, pad and Beowulf as TA drew them, and every cooked file is mounted exactly as published.
# FIX(ta-veh-effects-skipped) T3BackEndServer#944: TA-VEH adds an Effects/ folder (model.effects). The vehicle
# cook skips that folder by name, and an unknown folder still refuses the cook. Playback reads Effects/ from
# the installed pack that client_preparation stages in full.
# Depends on: the vehicle cook's own folders staying Beowulf, GravCycle, Shrike and Decals; _inventory skipping
# cook.skipped.
# FIX(ta-veh-decals-mounted) T3BackEndServer#1417: TA-VEH has Decals/ since 2026.12.29.004. vehicle_shot.lua loads
# each weapon's decal.material from /Game/Community/AssetPacks/TA/VEH/Decals/, so the vehicle cook mounts that
# folder with the hulls. COOKED admits the pack's hyphenated decal-* names. Effects/ stays skipped.
# Depends on: pack.json naming those materials under asset_root/Decals/; COOKED matching Decals/<name>.
VEH_OTHER_ROLES = ('Effects/',)
BASE_PACK = {'id': 'TA-BASE', 'version': '2026.12.29.004', 'bytes': 487254,
             'sha256': '6ce581ca93c8f5d4c3f6ad43f0d83652e52e13f40bc5579f45ef1c206b7f958e'}
BASE_MANIFEST = {'bytes': 138242, 'sha256': 'f7fdf940edca88b8e245657e740a4d68cf8cbbc08d4662bed28befdc5ee56349'}
# FIX(ta-base-station-repin) T3BackEndServer#872: the station cook is TA-BASE 2026.12.29.004 as published; its other
# role folders are skipped by name, and an unknown folder still refuses the cook. This pack has no SentryTurret/
# folder; the skip name stays so an older pack that still carries it is unchanged.
# Depends on: the backend's TA_STATION_PACK naming the same version and pack.json sha256.
# FIX(asset-pack-inventory-station-client) #905: the next TA-BASE adds InventoryStation/ and Effects/ folders; they
# are skipped by name like the other roles, so 2026.12.21.002's station cook is unchanged.
# Depends on: the station cook's own folders staying VehiclePad and VehicleStation.
BASE_OTHER_ROLES = ('Generator/', 'Sensor/', 'BaseTurret/', 'FlagStand/', 'SentryTurret/', 'InventoryStation/',
                    'Effects/')
COOKED = re.compile(r'([A-Za-z0-9_]+)/(Textures/)?[A-Za-z0-9_-]+\.(uasset|uexp|ubulk)')


@dataclass(frozen=True)
class _Cook:
    pack: dict
    manifest: dict
    namespace: str
    folders: tuple
    count: int
    size: int
    skipped: tuple = ()  # other role folders of the pack, skipped by name

    @property
    def other_folders(self):
        """The skipped role folders' names at the top of the namespace (client_preparation stages them too)."""
        return frozenset(name.rstrip('/') for name in self.skipped)

    @property
    def key(self):
        return f'assetpacks/{self.pack["id"]}/{self.pack["version"]}.json'

    @property
    def filename(self):
        return self.manifest['sha256'] + '.json'


VEHICLE = _Cook(PACK, MANIFEST, NAMESPACE, ('Beowulf', 'GravCycle', 'Shrike', 'Decals'), 176, 51542731, VEH_OTHER_ROLES)
STATION = _Cook(BASE_PACK, BASE_MANIFEST, 'Community/AssetPacks/TA/BASE',
                ('VehiclePad', 'VehicleStation'), 72, 29598009, BASE_OTHER_ROLES)


def _required(announcement, workspace):
    if announcement is None:
        return ()
    rows = {r['id']: r for r in contract.validated_announcement(announcement)['packs']}
    if PACK_ID not in rows:
        return ()
    root = Path(workspace).absolute() / asset_packs.CACHE
    # Share the content-addressed blobs with the Starter's background
    # model installer (#614). The pinned manifest is still checked here.
    cache = root / 'content'
    if (root / 'files').resolve() != root / 'files' or cache.resolve() != cache:
        raise AssetPackRefused('Unsafe vehicle cache directory.')
    cooks = (VEHICLE, STATION) if 'TA-BASE' in rows else (VEHICLE,)
    for cook in cooks:
        row = rows[cook.pack['id']]
        if row != cook.pack or asset_packs.cached(workspace, row) is None:
            raise AssetPackRefused(f'{row["id"]} needs the matching verified gameplay pack. Update the Starter and rejoin.')
    return [(cook, cache) for cook in cooks]


# FIX(asset-pack-fleet-fallback) #613, #785
# Depends on: the released channel index binding the T2 manifests, each manifest naming the announced
# gameplay bytes, and the Map Tool writing each vehicle and its parts together in its own folder.
# TA retains its independent cook pins. T2 has no retail hull, terminal or pad to substitute.
def _t2_pair(announcement):
    if announcement is None:
        return ()
    rows = contract.validated_announcement(announcement)['packs']
    by_id = {row['id']: row for row in rows}
    if 'T2-VEH' not in by_id:
        return ()
    if set(by_id) != {'T2-BASE', 'T2-VEH'} or announcement['style'] != contract.DEFAULT_STYLE:
        raise AssetPackRefused('T2 vehicles need the matching T2 base pack.')
    return by_id['T2-BASE'], by_id['T2-VEH']


def _t2_inventory(workspace, pack, raw):
    ident, version = pack['id'], pack['version']
    gameplay = contract.load_pack(asset_packs.cached(workspace, pack))
    if contract.identity(gameplay) != (ident, version):
        raise AssetPackRefused('The vehicle gameplay pack changed. Rejoin the match.')
    root = '/Game/Community/AssetPacks/' + ident.replace('-', '/') + '/'
    try:
        manifest = json.loads(raw)
        rows = asset_packs.model_rows(manifest, ident, version, pack_json=pack)
        if manifest['format'] != 1 or gameplay['asset_root'].rstrip('/') + '/' != root:
            raise ValueError('Unexpected asset pack root or format.')
        files = {item['path'] for item in rows if item['bytes'] > 0}
        folders = set()

        def required(path):
            asset = asset_packs.object_path(path)
            if not asset or not asset.startswith(root):
                raise ValueError('Unexpected vehicle asset.')
            package, name = asset.rsplit('.', 1)
            if package.split('/')[-1] != name or '/' not in package[len(root):]:
                raise ValueError('Unexpected vehicle object path.')
            base = 'content/' + package[len('/Game/'):]
            if not {base + '.uasset', base + '.uexp'} <= files:
                raise ValueError('Missing cooked vehicle asset.')
            folders.add(base.rsplit('/', 1)[0] + '/')

        roles = contract.VEHICLE_SEATS if ident == 'T2-VEH' else contract.NO_RETAIL_ROLES
        for role in roles:
            entry = gameplay['roles'][role]
            model = entry['model']
            parts = [model['parts'][part['id']] for part in entry['gameplay'].get('parts', ())]
            for look in [model, *parts]:
                required(look['mesh'])
                for paint in look['materials']:
                    required(paint['instance'])
        # Unrelated base roles, inactive hulls and Effects remain optional. Keep textures and bulk
        # data under the required role folders, even when they are referenced only by cooked assets.
        return [item for item in rows if item['path'].startswith(tuple(folders))]
    except (AttributeError, TypeError, KeyError, ValueError, RecursionError) as exc:
        raise AssetPackRefused(f'{ident} does not contain the required vehicle models. Update and rejoin.') from exc


def _t2_manifest(workspace, pack):
    return Path(workspace).absolute() / asset_packs.CACHE / 'fleets' / (pack['sha256'] + '.json')


def _t2_read(path, expected=None):
    if path.resolve() != path:
        raise AssetPackRefused('Unsafe fleet cache directory.')
    if path.is_file() and path.stat().st_size <= asset_packs.MAX_MANIFEST + 65:
        digest, _, raw = path.read_bytes().partition(b'\n')
        if (expected is None or digest == expected.encode()) and hashlib.sha256(raw).hexdigest().encode() == digest:
            return raw
    return None


def fetch_t2(announcement, workspace, *, store, store_open, release, check):
    """Verify the released pair before preparing the client. Only the visible fleet is mandatory."""
    from sound_packs import INDEX_CHANNELS
    packs = _t2_pair(announcement)
    if not packs:
        return
    if not store or not store_open:
        raise AssetPackRefused('T2 vehicles need a released cook. Rejoin with the content store available.')
    channel, version = release
    check()
    index = asset_packs._read_document(store, store_open, f'index/{INDEX_CHANNELS[channel]}.json',
                                       asset_packs.MAX_INDEX)
    for pack in packs:
        ident = pack['id']
        found = asset_packs.index_model(index, ident, version)
        if not found or found[0] != pack['version']:
            raise AssetPackRefused(f'{ident} needs the matching released vehicle cook. Update and rejoin.')
        path = _t2_manifest(workspace, pack)
        raw = _t2_read(path, found[1])
        if raw is None:
            check()
            key = f'assetpacks/{ident}/{found[0]}.json'
            raw = asset_packs._read_document(store, store_open, key, asset_packs.MAX_MANIFEST)
            if hashlib.sha256(raw).hexdigest() != found[1]:
                raise AssetPackRefused(f'{ident} manifest differs from the released version.')
        for row in _t2_inventory(workspace, pack, raw):
            check()
            cache = asset_packs.model_content_file(workspace, row['sha256']).absolute()
            if cache.resolve() != cache:
                raise AssetPackRefused('Unsafe vehicle cache file.')
            if not asset_packs._cached_model_file(workspace, row):
                asset_packs._download_model_file(workspace, store, store_open, row, check)
        check()
        asset_packs._atomic(path, lambda stream: stream.write(found[1].encode() + b'\n' + raw))


def _t2_plans(announcement, workspace):
    for pack in _t2_pair(announcement):
        raw = _t2_read(_t2_manifest(workspace, pack))
        if not raw:
            raise AssetPackRefused('Missing verified vehicle manifest. Rejoin the match.')
        yield pack, _t2_inventory(workspace, pack, raw)


def compatible_models(announcement, workspace, installed):
    """Plan per-game model sources without editing shared installer records."""
    rows, versions = installed
    for pack, needed in _t2_plans(announcement, workspace):
        ident = pack['id']
        folder = asset_packs._pack_folder(ident)
        # This preparation owns the selection. A late optional installer, even another version,
        # cannot replace the required rows or change a shared installer record.
        present = {row['path']: row for row, _ in rows if row['path'].startswith(folder)}
        if versions.get(ident) == pack['version'] and all(present.get(r['path']) == r for r in needed):
            continue
        rows = [(row, path) for row, path in rows if not row['path'].startswith(folder)]
        rows.extend((row, asset_packs.model_content_file(workspace, row['sha256'])) for row in needed)
        versions = {**versions, ident: pack['version']}
    required = [cook for cook, _ in _required(announcement, workspace)]
    for cook in required:
        pack = cook.pack['id']
        if pack in versions and versions[pack] != cook.pack['version']:
            # client_preparation.stage only stages packs in this version map.
            versions = {key: value for key, value in versions.items() if key != pack}

    # FIX(menu-vehicle-toggle-same-bytes) #663
    # Depends on: client_preparation staging every installed pack in versions, whatever the lobby's vehicle setting,
    # and no pinned cook having a render copy (each is mounted as published, Tribes3MapTool#460).
    # A vehicles-off match and a vehicles-on match therefore leave the same published bytes in the menu's game.
    return installed if rows is installed[0] and versions is installed[1] else (rows, versions)


def _inventory(raw, cook):
    # Only bytes matching the embedded release digest reach the JSON reader.
    if not asset_packs._verified(raw, cook.manifest):
        raise AssetPackRefused(f'{cook.pack["id"]} manifest does not match this Starter.')
    doc = json.loads(raw)
    if (doc['format'], doc['kind'], doc['id'], doc['version']) != (1, 'assetpack', cook.pack['id'], cook.pack['version']):
        raise AssetPackRefused('Incorrect vehicle asset release.')
    rows, seen, gameplay = {}, set(), []
    for row in doc['files']:
        name = row['path']
        if name == 'pack.json':
            gameplay.append(row)
            continue
        if name.startswith('source/'):
            continue  # Editor sources are never downloaded or mounted.
        relative = name.removeprefix('content/' + cook.namespace + '/')
        if cook.skipped and relative.startswith(cook.skipped):
            continue
        match = COOKED.fullmatch(relative)
        if (name == relative or not match or match[1] not in cook.folders or relative.casefold() in seen
                or type(row['bytes']) is not int or not 0 < row['bytes'] <= 6 * 1024 * 1024
                or not contract.SHA256.fullmatch(row['sha256'])):
            raise AssetPackRefused('Invalid TA-VEH cooked file.')
        rows[relative] = row
        seen.add(relative.casefold())
    if (gameplay != [{'path': 'pack.json', 'bytes': cook.pack['bytes'], 'sha256': cook.pack['sha256']}]
            or len(rows) != cook.count or sum(r['bytes'] for r in rows.values()) != cook.size):
        raise AssetPackRefused('Incomplete or inconsistent vehicle cook.')
    return rows


def _read(path, row):
    if path.is_symlink() or path.resolve() != path:
        raise AssetPackRefused('Unsafe TA-VEH cache file.')
    if not path.is_file() or path.stat().st_size != row['bytes']:
        return None
    with path.open('rb') as stream:
        raw = stream.read(row['bytes'] + 1)
    return raw if asset_packs._verified(raw, row) else None


def fetch(announcement, workspace, *, store=None, store_open=None, check=None, emit=print):
    """Cache the exact manifest and cooked blobs only. A failed join can reuse completed files."""
    def ensure(path, row, key=None):
        if check is not None:
            check()
        raw = _read(path, row)
        if raw is not None:
            return raw
        if store is None or store_open is None:
            raise AssetPackRefused('The TA-VEH cook is missing. Rejoin with the content store available.')
        try:
            if key:
                base, prefix = store
                url = f'{base}/{prefix.strip("/") + "/" if prefix else ""}{key}'
                request = urllib.request.Request(url, headers={'User-Agent': asset_packs.AGENT})
                with store_open(request, timeout=asset_packs.TIMEOUT) as response:
                    raw = response.read(row['bytes'] + 1) if response.status == 200 else None
            else:
                raw = asset_packs.store_get(store, store_open, row)
        except (OSError, HTTPException) as exc:
            raise AssetPackRefused('The TA-VEH download was interrupted. Try joining again.') from exc
        if check is not None:
            check()
        if not asset_packs._verified(raw, row):
            raise AssetPackRefused('A TA-VEH download failed verification. Try joining again.')
        stream = NamedTemporaryFile(dir=path.parent, delete=False)
        temp = Path(stream.name)
        try:
            with stream:
                stream.write(raw)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
        return raw

    result = None
    for cook, cache in _required(announcement, workspace):
        cache.mkdir(exist_ok=True)
        manifest = cache / cook.filename
        for row in _inventory(ensure(manifest, cook.manifest, cook.key), cook).values():
            ensure(cache / row['sha256'], row)
        if cook is VEHICLE:
            result = manifest
        emit(f'VEHICLE_ASSETS_READY|id={cook.pack["id"]}|version={cook.pack["version"]}|files={cook.count}')
    return result


def _prune(directory):
    try:
        if directory.resolve() == directory:
            directory.rmdir()
    except OSError:
        pass  # A shared parent may now contain another pack.


def _remove_copy(path, owned):
    if path.resolve() != path or not os.path.samestat(owned, path.lstat()):
        raise AssetPackRefused('Vehicle file changed during use. Retaining it for inspection.')
    path.unlink()


def _plain_folder(folder):
    return (not folder.is_symlink() and not folder.is_junction() and folder.is_dir()
            and folder.resolve() == folder)


def _empty_tree(folder):
    """True for a plain directory holding only plain, empty directories: no file, link or junction anywhere."""
    pending = [folder]
    while pending:
        current = pending.pop()
        if not _plain_folder(current):
            return False
        pending.extend(current.iterdir())
    return True


def _fill_empty(target, cache, rows, cleanup, others=frozenset()):
    # Stable preparation retires files but leaves empty directories. Only
    # borrow the exact directory names in this cook, never an existing file.
    # FIX(leftover-pack-other-folders) #938: an earlier preparation that staged the whole pack leaves its other role
    # folders (cook.skipped) behind empty at the top of the namespace once a later one stages no pack. Such an empty
    # folder is left in place; one holding any file, and an unknown folder, still refuse the mount.
    # Depends on: client_preparation staging every file of an installed pack (all roles), and a stable preparation
    # retiring files but not directories.
    folders = {target / parent for relative in rows for parent in Path(relative).parents}
    pending = [target]
    while pending:
        folder = pending.pop()
        if folder not in folders or not _plain_folder(folder):
            raise AssetPackRefused('Vehicle art needs an unused namespace in the prepared client game.')
        for child in folder.iterdir():
            if child not in folders:
                if folder == target and child.name in others and _empty_tree(child):
                    continue
                raise AssetPackRefused('Vehicle art needs an unused namespace in the prepared client game.')
            pending.append(child)
    for directory in sorted(folders, key=lambda d: len(d.parts)):
        if not directory.exists():
            directory.mkdir()
            cleanup.callback(_prune, directory)
    for relative, row in rows.items():
        dest = target / relative
        raw = _read(cache / row['sha256'], row)
        if raw is None or dest.parent.resolve() != dest.parent:
            raise AssetPackRefused('A cached TA-VEH file failed verification. Try joining again.')
        with dest.open('xb') as out:
            cleanup.callback(_remove_copy, dest, os.fstat(out.fileno()))
            out.write(raw)


@contextmanager
def _mount(content, namespace, cache, rows, prepared, others=frozenset()):
    """``others``: the pack's other role folders (cook.other_folders), allowed beside the cook at the top only."""
    target = content / namespace
    if target.resolve() != target:
        raise AssetPackRefused('Vehicle art needs an unused namespace in the prepared client game.')
    if prepared:
        # An existing shared stage belongs to client_preparation. Borrow it
        # read-only when the version and every cooked byte match. Walk
        # just the pinned directories, refusing extra names and redirects.
        # FIX(prepared-pack-other-folders) #938 T3BackEndServer#1316
        # Depends on: client_preparation staging every file of an installed pack (all roles, Effects/ included), and
        # cook.skipped naming each of the pack's other role folders.
        # client_preparation stages the whole pack, so the namespace's top also holds the folders the cook skips by
        # name. Only those, as plain directories, are accepted there; every deeper folder is exact as before.
        expected = {}
        for relative in rows:
            folder = target
            for part in Path(relative).parts:
                expected.setdefault(folder, set()).add(part)
                folder = folder / part
        for directory, names in expected.items():
            if not directory.is_dir() or directory.resolve() != directory:
                raise AssetPackRefused('Prepared vehicle folder changed. Prepare the game again.')
            found = {p.name for p in directory.iterdir()}
            extra = found - names
            if (not names <= found or not extra <= (others if directory == target else set())
                    or not all(_plain_folder(directory / name) for name in extra)):
                raise AssetPackRefused('Prepared vehicle folder changed. Prepare the game again.')
        if any(_read(target / rel, row) is None for rel, row in rows.items()):
            raise AssetPackRefused('Prepared vehicle files changed. Prepare the game again.')
        yield target
        return
    with ExitStack() as cleanup:
        if os.path.lexists(target):
            _fill_empty(target, cache, rows, cleanup, others)
            yield target
            return
        parent = content
        for part in Path(namespace).parent.parts:
            parent /= part
            if not parent.exists():
                parent.mkdir()
                cleanup.callback(_prune, parent)
        with TemporaryDirectory(dir=parent, prefix='.vehicle-') as folder:
            candidate = Path(folder) / target.name
            for relative, row in rows.items():
                raw = _read(cache / row['sha256'], row)
                if raw is None:
                    raise AssetPackRefused('A cached TA-VEH file failed verification. Try joining again.')
                dest = candidate / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open('xb') as out:
                    out.write(raw)
            candidate.rename(target)
            owned = target.stat()  # Directory IDs may change on rename on removable volumes.
            try:
                yield target
            finally:
                if target.resolve() != target or not os.path.samestat(owned, target.stat()):
                    raise AssetPackRefused('TA-VEH staging directory changed. Retaining it for inspection.')
                target.rename(candidate)


@contextmanager
def staged(announcement, workspace, game, *, prepared=None):
    """Mount a private verified copy for one game. Never replace an existing namespace."""
    with ExitStack() as mounts:
        result = None
        for pack, needed in _t2_plans(announcement, workspace):
            game = Path(game).absolute()
            if (game.name != 'game' or Path(workspace).absolute() not in game.parents
                    or (prepared or {}).get(pack['id']) != pack['version']):
                raise AssetPackRefused('The prepared game is missing required vehicle models. Prepare it again.')
            for row in needed:
                target = game / 'Topaz/Content' / row['path'].removeprefix('content/')
                if (not target.is_file() or target.resolve() != target or target.stat().st_size != row['bytes']
                        or asset_packs._sha256_file(target) != row['sha256']):
                    raise AssetPackRefused('Prepared vehicle files changed. Prepare the game again.')
        for cook, cache in _required(announcement, workspace):
            game = Path(game).absolute()
            content = game / 'Topaz/Content'
            if game.name != 'game' or Path(workspace).absolute() not in game.parents or not content.is_dir():
                raise AssetPackRefused('Vehicle assets require the prepared client game.')
            rows = _inventory(_read(cache / cook.filename, cook.manifest), cook)
            version = (prepared or {}).get(cook.pack['id'])
            if version is not None and version != cook.pack['version']:
                raise AssetPackRefused('Prepared vehicle pack version changed. Prepare the game again.')
            reuse = version is not None
            if cook is VEHICLE:
                result = mounts.enter_context(_mount(content, cook.namespace, cache, rows, reuse, cook.other_folders))
            else:
                # Leave the rest of TA-BASE to its normal installer.
                for name in cook.folders:
                    subset = {k.split('/', 1)[1]: v for k, v in rows.items() if k.startswith(name + '/')}
                    mounts.enter_context(_mount(content, cook.namespace + '/' + name, cache, subset, reuse))
        yield result
