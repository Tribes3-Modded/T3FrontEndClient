"""Client-only TA-VEH cook for an explicitly opted-in match (#258, T3BackEndServer#879).

Call fetch after asset_packs.fetch, then staged inside the owned game's ExitStack
after checking the selected map's objectives. The announcement pins gameplay
bytes. The Starter independently pins the cook, including its pack.json entry.
No map or host can provide extra game paths or select an unreviewed cook.
"""
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile, TemporaryDirectory
import urllib.request

import asset_pack_contract as contract
import asset_packs
import vehicle_bind
from asset_packs import AssetPackRefused


PACK_ID = 'TA-VEH'
VERSION = '2026.12.19.001'
PACK = {'id': PACK_ID, 'version': VERSION, 'bytes': 90275,
        'sha256': '046ff92456d9dacc1a74edec40cdc01b6c93c5ef592a61180d5b22e4dd62368f'}
MANIFEST = {'bytes': 17005, 'sha256': '8b8101c7f1295379f70e7913d210b1925e3b08922af408136b8e36e9203331c4'}
NAMESPACE = 'Community/AssetPacks/TA/VEH'
# TA-BASE 2026.12.20.001 (T3BackEndServer#872): its store manifest as published, gated to .008.
BASE_PACK = {'id': 'TA-BASE', 'version': '2026.12.20.001', 'bytes': 350825,
             'sha256': 'ffe096f4fe1c98db4535926d9960b595c69daddaf97df7ece7b19a6a3b543f40'}
BASE_MANIFEST = {'bytes': 58781, 'sha256': '1a0cf19233f35d282ac4a99dc6e2636be3d4a9f6c69ad0b8cbd88840151a688f'}
# FIX(ta-base-station-repin) T3BackEndServer#872: the station cook is TA-BASE 2026.12.20.001 as published; its other
# role folders are skipped by name, and an unknown folder still refuses the cook.
# Depends on: the backend's TA_STATION_PACK naming the same version and pack.json sha256.
BASE_OTHER_ROLES = ('Generator/', 'Sensor/', 'BaseTurret/', 'FlagStand/', 'SentryTurret/')
COOKED = re.compile(r'([A-Za-z0-9_]+)/(Textures/)?[A-Za-z0-9_]+\.(uasset|uexp|ubulk)')


@dataclass(frozen=True)
class _Cook:
    pack: dict
    manifest: dict
    namespace: str
    folders: tuple
    count: int
    size: int

    @property
    def key(self):
        return f'assetpacks/{self.pack["id"]}/{self.pack["version"]}.json'

    @property
    def filename(self):
        return self.manifest['sha256'] + '.json'


VEHICLE = _Cook(PACK, MANIFEST, NAMESPACE, ('Beowulf', 'GravCycle', 'Shrike'), 64, 52209291)
STATION = _Cook(BASE_PACK, BASE_MANIFEST, 'Community/AssetPacks/TA/BASE',
                ('VehiclePad', 'VehicleStation'), 72, 29620209)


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


def _layouts(cook):
    if cook is VEHICLE and (cook.pack['version'], cook.pack['sha256']) == ('2026.12.19.001', vehicle_bind.PACK_SHA):
        return (vehicle_bind.TANK,)
    if cook is STATION and (cook.pack['version'], cook.pack['sha256']) == ('2026.12.20.001', vehicle_bind.BASE_SHA):
        return vehicle_bind.TERMINAL, vehicle_bind.PAD
    return ()


def _render_copy(cache, row, layout):
    """Keep publisher and render bytes under their own content hashes."""
    if row['sha256'] != layout.source_sha:
        raise AssetPackRefused('Unexpected model source. Verify the asset pack.')
    source = _read(cache / layout.source_sha, row)
    if source is None:
        raise AssetPackRefused('The cached model changed. Rejoin to verify the asset pack.')
    render = dict(row, sha256=layout.render_sha)
    path = cache / layout.render_sha
    if _read(path, render) is None:
        raw = vehicle_bind.corrected_render(source, layout)
        if not asset_packs._verified(raw, render):
            raise AssetPackRefused('Could not verify the model render copy.')
        asset_packs._atomic(path, lambda stream: stream.write(raw))
    return render, path


def compatible_models(announcement, workspace, installed):
    """Plan per-game model sources without editing shared installer records."""
    rows, versions = installed
    required = [cook for cook, _ in _required(announcement, workspace)]
    for cook in required:
        pack = cook.pack['id']
        if pack in versions and versions[pack] != cook.pack['version']:
            # client_preparation.stage only stages packs in this version map.
            versions = {key: value for key, value in versions.items() if key != pack}

    # A terminal and pad can be drawn even when purchases are off. Prepare
    # their exact render copies in that case too, including warm starts.
    # FIX(menu-vehicle-toggle-same-bytes) #663
    # Depends on: client_preparation staging every installed pack in versions, whatever the lobby's vehicle setting.
    # An installed TA-VEH is staged either way, so its tank always takes the render copy: a vehicles-off match
    # then leaves the same bytes in the menu's game that a vehicles-on match needs (Blueshift, Dec 20).
    for cook in (VEHICLE, STATION):
        pack = cook.pack['id']
        if versions.get(pack) != cook.pack['version']:
            continue
        layouts = {f'content/{cook.namespace}/{item.mesh}': item for item in _layouts(cook)}
        if not layouts:
            continue
        cache = Path(workspace).absolute() / asset_packs.CACHE / 'content'
        try:
            rows = [_render_copy(cache, row, layouts[row['path']]) if row['path'] in layouts else (row, path)
                    for row, path in rows]
        except (AssetPackRefused, OSError) as exc:
            if cook in required:
                raise
            # Optional art cannot block an ordinary join. Keep other packs.
            print(f'ASSET_PACK_MODEL_NOT_STAGED|id={pack}|reason={exc}', flush=True)
            versions = {key: value for key, value in versions.items() if key != pack}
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
        if cook.pack['id'] == 'TA-BASE' and relative.startswith(BASE_OTHER_ROLES):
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


def _fill_empty(target, cache, rows, cleanup):
    # Stable preparation retires files but leaves empty directories. Only
    # borrow the exact directory names in this cook, never an existing file.
    folders = {target / parent for relative in rows for parent in Path(relative).parents}
    pending = [target]
    while pending:
        folder = pending.pop()
        if (folder not in folders or folder.is_symlink() or folder.is_junction()
                or not folder.is_dir() or folder.resolve() != folder):
            raise AssetPackRefused('Vehicle art needs an unused namespace in the prepared client game.')
        for child in folder.iterdir():
            if child not in folders:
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
def _mount(content, namespace, cache, rows, prepared):
    target = content / namespace
    if target.resolve() != target:
        raise AssetPackRefused('Vehicle art needs an unused namespace in the prepared client game.')
    if prepared:
        # An existing shared stage belongs to client_preparation. Borrow it
        # read-only when the version and every cooked byte match. Walk
        # just the pinned directories, refusing extra names and redirects.
        expected = {}
        for relative in rows:
            folder = target
            for part in Path(relative).parts:
                expected.setdefault(folder, set()).add(part)
                folder = folder / part
        for directory, names in expected.items():
            if (not directory.is_dir() or directory.resolve() != directory
                    or {p.name for p in directory.iterdir()} != names):
                raise AssetPackRefused('Prepared vehicle folder changed. Prepare the game again.')
        if any(_read(target / rel, row) is None for rel, row in rows.items()):
            raise AssetPackRefused('Prepared vehicle files changed. Prepare the game again.')
        yield target
        return
    with ExitStack() as cleanup:
        if os.path.lexists(target):
            _fill_empty(target, cache, rows, cleanup)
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
            for layout in _layouts(cook):
                if layout.mesh not in rows:
                    raise AssetPackRefused('The pinned asset pack is missing a required model.')
                rows[layout.mesh], _ = _render_copy(cache, rows[layout.mesh], layout)
            if cook is VEHICLE:
                result = mounts.enter_context(_mount(content, cook.namespace, cache, rows, reuse))
            else:
                # Leave the rest of TA-BASE to its normal installer.
                for name in cook.folders:
                    subset = {k.split('/', 1)[1]: v for k, v in rows.items() if k.startswith(name + '/')}
                    mounts.enter_context(_mount(content, cook.namespace + '/' + name, cache, subset, reuse))
        yield result
