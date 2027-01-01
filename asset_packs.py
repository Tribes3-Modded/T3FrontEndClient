"""The asset pack gameplay data a match plays with (T3BackEndServer docs/ASSET_PACKS.md, #857; #614 here).

A host that plays a map naming ``asset_packs`` announces, with the match, the exact ``pack.json`` of each
pack by id, version, SHA-256 and size (``assetPacks`` on the match target, community_transport). Collision
comes from that file, so the client must build it from the same bytes as the host. This module:

* gets each announced ``pack.json`` by SHA-256: the local cache first, then the content store
  (``files/<sha256>``), then the host's lobby file route, and checks its size and SHA-256;
* builds the runtime rows the client Lua builds collision from (``asset_pack_contract.runtime_rows``) at the
  map's ``source_units_per_metre`` (``asset_pack_contract.requested`` on the map's objectives.lua);
* notes, per pack, whether the cooked model for exactly the announced version is installed and staged;
* installs a pack's cooked model files (``install_model``): its store manifest at exactly one version, every
  model file checked by SHA-256, the record written last. It runs beside a join, never in front of one.

Any problem with the gameplay data refuses the join (``AssetPackRefused``): the client never plays against
different collision from the host. The model is optional: without it, or with another version, the actor
draws retail and plays with the same collision. Nothing here runs for a match without an announcement.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import threading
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
# FIX(asset-pack-turret-collision) T3BackEndServer#872: the base turret joins the generator once the contract
# builds its gameplay rows; lua/client.lua builds its collision on each replicated BP_Topaz_BaseTurret.
# Depends on: asset_pack_contract.role_gameplay returning base_turret rows (until then it stays in "retail").
# FIX(asset-pack-flag-stand-unplaced) T3BackEndServer#872: flag_stand is never a client role. A TA flag stand has
# no collision (the stand is no obstacle, DeadManWalking Dec 20), so the contract makes no row for it to refuse.
# Depends on: role_gameplay returning no row for a role with no collision shapes; the TA-BASE builder writing none.
# FIX(asset-pack-sensor-client) T3BackEndServer#877: the client builds the TA sensor on each retail radar, as the host.
# Depends on: asset_pack_contract building sensor rows (CYLINDER_ROLES, OWN_RECEIVER_ROLES) and lua/client.lua's radar
# pass placing them on BP_Objective_RadarSensor_C.
# FIX(asset-pack-inventory-station-client) #905: the inventory station joins them. The next TA-BASE gives every match
# that names it an inventory_station row, placed or not, so without it every TA-BASE map would refuse the join. Its
# collision is the plain actor lua/asset_pack_shapes.lua already places for a neutral station (#1112).
# Depends on: asset_pack_shapes.lua PLAIN_ROLES naming inventory_station.
# FIX(asset-pack-repair-station-client) #816: a repair station uses the plain actor and its own pack model.
# Depends on: the shared shape builder accepting teams 1, 2 and 255 and the contract excluding held tools.
# FIX(deployed-sentry-pack) #661
# Depends on: client.lua finding live deployments in the shared collision scan.
CLIENT_ROLES = frozenset({'generator', 'base_turret', 'sentry_turret', 'sensor', 'inventory_station', 'repair_station'}) | apc.NO_RETAIL_ROLES
# Roles drawn as a look only, on the actor the game already has (flag-stand-pack-model, T3BackEndServer#881).
DRAWN_ONLY_ROLES = frozenset({'flag_stand'})
MAX_OBJECTIVES = 8 * 1024 * 1024
MODEL_RECORD = 1024 * 1024
ASSET_PATH = re.compile(r'/Game/Community/AssetPacks/(T1|T2|TV|TA)/(BASE|VEH)/[A-Za-z0-9_/]{1,200}\.[A-Za-z0-9_]{1,128}')
# A pack's package path, as pack.json names its meshes (asset_root/<folder>/<asset>), without the object name.
PACKAGE_PATH = re.compile(r'/Game/Community/AssetPacks/(T1|T2|TV|TA)/(BASE|VEH)/[A-Za-z0-9_/]{1,200}')
MODEL_CONTENT = 'content/Community/AssetPacks/'
MODEL_FILE = re.compile(r'content/Community/AssetPacks/(T1|T2|TV|TA)/(BASE|VEH)/'
                        r'(?:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}/){0,8}[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}'
                        r'\.(?:uasset|uexp|ubulk|uptnl)')
MAX_MANIFEST = 16 * 1024 * 1024
MAX_INDEX = 4 * 1024 * 1024
MAX_MODEL_FILES = 4000
MAX_MODEL_FILE = 256 * 1024 * 1024
MAX_MODEL_BYTES = 2 * 1024 ** 3
CHUNK = 128 * 1024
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


def _model_record(workspace, pack_id):
    """The installed model record ({id, version, files}) for a pack, or None."""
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
    return record


def installed_model(workspace, pack_id):
    """The version of the cooked model installed for a pack, or None.

    ``install_model`` writes ``asset-packs/models/<id>.json`` ({id, version, files}) once every model file is
    verified and cached."""
    record = _model_record(workspace, pack_id)
    return record['version'] if record is not None else None


def model_content_file(workspace, sha):
    if not isinstance(sha, str) or not apc.SHA256.fullmatch(sha):
        raise ModelUnavailable('Invalid model file hash.')
    return Path(workspace) / CACHE / 'content' / sha


class ModelUnavailable(ValueError):
    """A pack's model can't be installed now; its actors draw retail and play goes on."""


def _pack_folder(pack_id):
    game, kind = apc.PACK_ID.fullmatch(pack_id).group(1, 2)
    return f'{MODEL_CONTENT}{game}/{kind}/'


def model_rows(manifest, pack_id, version, *, pack_json=None):
    """The model files of a pack's store manifest at exactly ``version``: [{path, sha256, bytes}].

    ``pack_json`` ({sha256, bytes}), when given, must be the manifest's pack.json: that ties the manifest to the
    pack.json the host announced. Raises ModelUnavailable on anything unexpected."""
    if (not isinstance(manifest, dict) or manifest.get('kind') != 'assetpack' or manifest.get('id') != pack_id
            or manifest.get('version') != version or not isinstance(manifest.get('files'), list)
            or not 1 <= len(manifest['files']) <= MAX_MODEL_FILES):
        raise ModelUnavailable('The store manifest is not this pack version.')
    folder, rows, seen, total, own = _pack_folder(pack_id), [], set(), 0, None
    for item in manifest['files']:
        if (not isinstance(item, dict) or not isinstance(item.get('path'), str)
                or not isinstance(item.get('sha256'), str) or not apc.SHA256.fullmatch(item['sha256'])
                or type(item.get('bytes')) is not int or not 0 <= item['bytes'] <= MAX_MODEL_FILE):
            raise ModelUnavailable('The store manifest has an invalid file.')
        key = item['path'].casefold()
        if key in seen:
            raise ModelUnavailable('The store manifest repeats a file.')
        seen.add(key)
        if item['path'] == 'pack.json':
            own = item
        elif item['path'].startswith(MODEL_CONTENT):
            if not MODEL_FILE.fullmatch(item['path']) or not item['path'].startswith(folder):
                raise ModelUnavailable('The store manifest has a model file outside its pack.')
            total += item['bytes']
            rows.append({'path': item['path'], 'sha256': item['sha256'], 'bytes': item['bytes']})
    if pack_json is not None and (own is None or own['sha256'] != pack_json['sha256']
                                  or own['bytes'] != pack_json['bytes']):
        raise ModelUnavailable('The store manifest is not the announced pack.json.')
    if not rows or total > MAX_MODEL_BYTES:
        raise ModelUnavailable('The store manifest has no model files.')
    return sorted(rows, key=lambda row: row['path'])


def _get(store, opener, key, limit):
    import urllib.request
    base, prefix = store
    url = f'{base}/{prefix.strip("/") + "/" if prefix else ""}{key}'
    request = urllib.request.Request(url, headers={'User-Agent': AGENT})
    return opener(request, timeout=TIMEOUT), url, limit


def _read_document(store, opener, key, limit):
    response, url, limit = _get(store, opener, key, limit)
    with response:
        if response.status != 200:
            raise ModelUnavailable(f'{key}: HTTP {response.status}')
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ModelUnavailable(f'{key} is too large.')
    return raw


def _atomic(path, write):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            write(stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _cached_model_file(workspace, row):
    path = model_content_file(workspace, row['sha256'])
    try:
        return (path.is_file() and not path.is_symlink() and path.stat().st_size == row['bytes']
                and _sha256_file(path) == row['sha256'])
    except OSError:
        return False


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk := stream.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _download_model_file(workspace, store, opener, row, check):
    response, url, _ = _get(store, opener, 'files/' + row['sha256'], row['bytes'])
    digest, size = hashlib.sha256(), 0

    def write(stream):
        nonlocal size
        with response:
            if response.status != 200:
                raise ModelUnavailable(f'{row["path"]}: HTTP {response.status}')
            while True:
                if check is not None:
                    check()
                chunk = response.read(min(CHUNK, row['bytes'] + 1 - size))
                if not chunk:
                    break
                size += len(chunk)
                if size > row['bytes']:
                    raise ModelUnavailable(f'{row["path"]} is larger than its manifest says.')
                digest.update(chunk)
                stream.write(chunk)
        if size != row['bytes'] or digest.hexdigest() != row['sha256']:
            raise ModelUnavailable(f'{row["path"]} does not match its manifest.')
    _atomic(model_content_file(workspace, row['sha256']), write)


def install_model(workspace, pack_id, version, *, store, opener, pack_json=None, manifest_sha256=None, check=None,
                  emit=print):
    """Install a pack's cooked model at exactly ``version``; returns the version, or raises ModelUnavailable.

    The manifest is ``assetpacks/<id>/<version>.json`` on the content store. It is tied to what the match
    plays with by ``pack_json`` (the announced pack.json: its SHA-256 and size must be the manifest's own
    pack.json) or ``manifest_sha256`` (the channel index's hash of the manifest). Each model file is checked
    against the manifest and cached under asset-packs/content/<sha256>; the record is written last, so a
    failure leaves the previous model in place."""
    # FIX(asset-pack-model-install) #614
    # Depends on: the store layout assetpacks/<id>/<version>.json and files/<sha256> (T3BackEndServer
    # docs/ASSET_PACKS.md "Store layout"), and the manifest naming pack.json and content/Community/AssetPacks/ files.
    if not isinstance(pack_id, str) or not apc.PACK_ID.fullmatch(pack_id) or not isinstance(version, str) \
            or not apc.VERSION.fullmatch(version):
        raise ModelUnavailable('Invalid pack id or version.')
    if pack_json is None and manifest_sha256 is None:
        raise ModelUnavailable('Nothing ties the store manifest to this match.')
    if store is None or opener is None:
        raise ModelUnavailable('No content store.')
    raw = _read_document(store, opener, f'assetpacks/{pack_id}/{version}.json', MAX_MANIFEST)
    if manifest_sha256 is not None and hashlib.sha256(raw).hexdigest() != manifest_sha256:
        raise ModelUnavailable('The store manifest does not match the index.')
    try:
        manifest = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ModelUnavailable('The store manifest is not JSON.') from exc
    rows = model_rows(manifest, pack_id, version, pack_json=pack_json)
    fetched = 0
    for row in rows:
        if check is not None:
            check()
        if _cached_model_file(workspace, row):
            continue
        _download_model_file(workspace, store, opener, row, check)
        fetched += 1
    # FIX(asset-pack-fleet-fallback) #613
    # Depends on: vehicle_assets checking this manifest against its independent TA pin before mounting any cook.
    # A complete model install must also work for the first vehicle join when the store goes offline.
    if pack_id in ('TA-BASE', 'TA-VEH'):
        path = Path(workspace) / CACHE / 'content' / (hashlib.sha256(raw).hexdigest() + '.json')
        _atomic(path, lambda stream: stream.write(raw))
    record = json.dumps({'id': pack_id, 'version': version, 'files': rows}, sort_keys=True).encode()
    if len(record) > MODEL_RECORD:
        raise ModelUnavailable('The model record is too large.')
    _atomic(Path(workspace) / CACHE / 'models' / (pack_id + '.json'), lambda stream: stream.write(record))
    emit(f'ASSET_PACK_MODEL_INSTALLED|id={pack_id}|version={version}|files={len(rows)}|downloaded={fetched}')
    return version


def staged_model_rows(workspace):
    """Installed model files to stage, as (row, cached path) pairs, and {pack id: version}.

    Skip the entire optional model when a file is absent or damaged, before preparing the game."""
    folder = Path(workspace) / CACHE / 'models'
    rows, versions = [], {}
    try:
        names = sorted(path.name for path in folder.glob('*.json')) if folder.is_dir() else []
    except OSError:
        return [], {}
    for name in names:
        pack_id = name[:-len('.json')]
        found = _complete_model(workspace, pack_id, verify=True)
        if found is None:
            continue
        rows.extend(found[1])
        versions[pack_id] = found[0]
    return rows, versions


def _complete_model(workspace, pack_id, *, verify=False):
    """(version, [(row, cached path)]) when every file of the installed model is cached, else None."""
    record = _model_record(workspace, pack_id)
    if record is None:
        return None
    try:
        files = model_rows({'kind': 'assetpack', 'id': pack_id, 'version': record['version'],
                            'files': record.get('files')}, pack_id, record['version'])
        paths = [model_content_file(workspace, row['sha256']) for row in files]
        # FIX(asset-pack-fleet-fallback) #613
        # Depends on: verified_file_cache reusing digests only for unchanged identities and preparation
        # checking again before linking. Keep bulk reads off the background installer dispatch path.
        if verify:
            from verified_file_cache import digest
        installed_at = (Path(workspace) / CACHE / 'models' / (pack_id + '.json')).stat().st_mtime_ns
        for path, row in zip(paths, files):
            if not path.is_file() or path.is_symlink():
                return None
            info = path.stat()
            if info.st_size != row['bytes'] or (verify and digest(path) != row['sha256']):
                return None
            if not verify and info.st_mtime_ns > installed_at:
                return None  # Recheck a modified cache in the installer thread and repair it if necessary.
    except (ValueError, OSError):
        return None
    return record['version'], list(zip(files, paths))


_INSTALLING = set()
_INSTALL_LOCK = threading.Lock()


def install_in_background(workspace, pack_id, version, *, emit=print, **kwargs):
    """Start ``install_model`` on a daemon thread and return at once (None when it already runs or is installed).

    A join never waits for a model ("Fallback"): until it is installed and staged, the pack draws retail."""
    # FIX(asset-pack-model-never-blocks) #614
    # Depends on: nothing on the join path joining this thread; match_rows drawing only the staged version.
    complete = _complete_model(workspace, pack_id)
    if complete is not None and complete[0] == version:
        return None  # a record whose files went missing is installed again
    key = (str(Path(workspace)), pack_id, version)
    with _INSTALL_LOCK:
        if key in _INSTALLING:
            return None
        _INSTALLING.add(key)

    def run():
        try:
            install_model(workspace, pack_id, version, emit=emit, **kwargs)
        except Exception as exc:  # noqa: BLE001 - a model failure only means the retail look
            emit(f'ASSET_PACK_MODEL_UNAVAILABLE|id={pack_id}|version={version}|reason={type(exc).__name__}: '
                 f'{str(exc)[:200]}')
        finally:
            with _INSTALL_LOCK:
                _INSTALLING.discard(key)
    thread = threading.Thread(target=run, name=f'asset-pack-model-{pack_id}', daemon=True)
    thread.start()
    return thread


def index_model(index_raw, pack_id, channel_version=None):
    """(version, manifestSha256) of a released pack in a channel index document, or None."""
    try:
        index = json.loads(index_raw)
    except (ValueError, RecursionError, TypeError):
        return None
    items = index.get('items') if isinstance(index, dict) else None
    for item in items if isinstance(items, list) else ():
        if (isinstance(item, dict) and item.get('kind') == 'assetpack' and item.get('id') == pack_id
                and item.get('released') is True and isinstance(item.get('version'), str)
                and apc.VERSION.fullmatch(item['version']) and isinstance(item.get('manifestSha256'), str)
                and apc.SHA256.fullmatch(item['manifestSha256'])):
            least = item.get('minClientVersion')
            if (least is not None and channel_version is not None and apc.VERSION.fullmatch(channel_version)
                    and channel_version < least):
                return None
            return item['version'], item['manifestSha256']
    return None


MODEL_KINDS = ('static', 'skeletal')


def object_path(mesh):
    """The object path the engine loads for a pack mesh: pack.json names the package (``.../SK_STN_Vehicle``),
    the engine loads ``.../SK_STN_Vehicle.SK_STN_Vehicle``. None for anything outside the pack paths."""
    if not isinstance(mesh, str):
        return None
    if ASSET_PATH.fullmatch(mesh):
        return mesh
    if PACKAGE_PATH.fullmatch(mesh) and '.' not in mesh:
        return f'{mesh}.{mesh.rsplit("/", 1)[1]}'
    return None


# FIX(turret-pack-turns) #661 (Tribes3MapTool#430, Option A): a turret model with no model.aim (T2-BASE) turns
# from the pack's own game-neutral gameplay.turns: signed limits, a constant degrees-per-second or approach speed,
# and the mounted part's turn_speed. Its mounted parts (swappable barrels) and each part's fire clips reach
# runtime-fixes/turret_anim.lua too. Anything malformed leaves the static model, never the map.
# Depends on: T3BackEndServer validate_asset_pack checking gameplay.turns and gameplay.parts (#1071) before
# publishing; turret_anim.lua bind_turns reading this form; TA turrets keeping model.aim (they never reach here).
TURN_AXES = ('yaw', 'pitch')
MAX_TURNS, MAX_PARTS, MAX_FIRE_ROWS = 8, 16, 8
NAME = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}')


def _number(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def _speed(speed):
    """{kind, value} for a turn or part speed: constant degrees per second, or an approach rate per second."""
    if not isinstance(speed, dict):
        return None
    if speed.get('kind') == 'constant' and _number(speed.get('value'), 0, 3600) and speed['value'] > 0:
        return {'kind': 'constant', 'value': float(speed['value'])}
    if speed.get('kind') == 'approach' and _number(speed.get('value'), 0, 100) and speed['value'] > 0:
        return {'kind': 'approach', 'value': float(speed['value'])}
    return None


def _turn(row):
    if not isinstance(row, dict) or row.get('part', 'role') != 'role':
        return None  # Only turns on the role's own skeleton are drawn; a part's turn keeps the model still.
    ident, bone, axis, vector = row.get('id'), row.get('bone'), row.get('axis'), row.get('axis_vector')
    if not (isinstance(ident, str) and NAME.fullmatch(ident) and isinstance(bone, str) and NAME.fullmatch(bone)
            and axis in TURN_AXES and isinstance(vector, list) and len(vector) == 3
            and all(_number(value, -1, 1) for value in vector)):
        return None
    length = math.sqrt(sum(value * value for value in vector))
    if abs(length - 1) > 1e-3:
        return None
    low, high, rest, speed = row.get('min'), row.get('max'), row.get('rest', 0), _speed(row.get('speed'))
    limit = 90 if axis == 'pitch' else 180
    if axis == 'yaw' and low is None and high is None:
        limited = False
    elif _number(low, -limit, limit) and _number(high, -limit, limit) and low <= high:
        limited = True
    else:
        return None
    if speed is None or not _number(rest, -limit, limit) or (limited and not low <= rest <= high):
        return None  # The host refuses to aim with a turn whose speed was not read; so does the drawn model.
    out = {'id': ident, 'bone': bone, 'axis': axis, 'axis_vector': [float(value) / length for value in vector],
           'rest': float(rest), 'speed': speed}
    if limited:
        out['min'], out['max'] = float(low), float(high)
    return out


def _fire_rows(look, root):
    """The fire clips a part's model.animation plays on a shot, in trigger order, or [] for none or a bad one."""
    animation = look.get('animation')
    if not isinstance(animation, dict):
        return []
    try:
        sequences = {row['name']: row for row in animation['sequences']}
        rows = []
        for row in animation['triggers']:
            if row['event'] != 'fire':
                continue
            clip = sequences[row['play']]
            asset, length = clip['asset'], clip['length']
            if (not isinstance(asset, str) or object_path(asset) is None or not asset.startswith(root)
                    or '.' in asset or not _number(length, 0, 60) or length <= 0):
                return []
            out = {'asset': asset, 'length': float(length)}
            if 'order' in row:
                if type(row['order']) is not int or not 1 <= row['order'] <= MAX_FIRE_ROWS:
                    return []
                out['order'] = row['order']
            if 'restart_after' in row:
                # {seconds, source}, only on an ordered row (T3BackEndServer#1188).
                after = row['restart_after']
                if ('order' not in out or not isinstance(after, dict) or not _number(after.get('seconds'), 0, 60)
                        or after['seconds'] <= 0):
                    return []
                out['restart_after'] = float(after['seconds'])
            rows.append(out)
    except (TypeError, KeyError, AttributeError):
        return []
    ordered = sorted((row for row in rows if 'order' in row), key=lambda row: row['order'])
    if ordered:
        # Ordered rows are numbered 1..n (n at least 2), each once, all with the same restart_after or none. Rows
        # without an order still play on every shot; a part shows one clip at a time, so the ordered turn wins.
        if ([row['order'] for row in ordered] != list(range(1, len(ordered) + 1)) or len(ordered) < 2
                or len({row.get('restart_after') for row in ordered}) != 1):
            return []
        return ordered
    return rows[:MAX_FIRE_ROWS]


def _part(row, looks, root, turn_ids, model=None):
    if not isinstance(row, dict) or row.get('parent') != 'role':
        return None  # Parts mounted on parts wait for a pack that has them.
    ident, socket, child = row.get('id'), row.get('parent_socket'), row.get('child_socket')
    offset, group = row.get('offset'), row.get('swap_group')
    look = looks.get(ident) if isinstance(looks, dict) else None
    if not (isinstance(ident, str) and NAME.fullmatch(ident) and ident != 'role' and isinstance(socket, str)
            and NAME.fullmatch(socket) and (child is None or (isinstance(child, str) and NAME.fullmatch(child)))
            and (group is None or (isinstance(group, str) and NAME.fullmatch(group)))
            and isinstance(offset, dict) and isinstance(look, dict)):
        return None
    location, rotation = offset.get('location'), offset.get('rotation')
    if not all(isinstance(value, list) and len(value) == 3 and all(_number(item, -1e6, 1e6) for item in value)
               for value in (location, rotation)):
        return None
    mesh, kind = object_path(look.get('mesh')), look.get('mesh_kind')
    if mesh is None or not mesh.startswith(root) or kind not in MODEL_KINDS:
        return None
    out = {'id': ident, 'parent_socket': socket, 'location': [float(value) for value in location],
           'rotation': [float(value) for value in rotation], 'mesh': mesh, 'kind': kind}
    if child is not None:
        out['child_socket'] = child
    # FIX(pack-socket-place) #1016: a mount the pack lists as a socket row carries it; turret_anim uses it when the
    # name is not a bone of the model.
    # Depends on: _socket_find; turret_anim mount_part.
    parent_row, _ = _socket_find(model, socket)
    if parent_row:
        out['parent_row'] = parent_row
    if group is not None:
        out['swap_group'] = group
    speeds = {}
    for turn, speed in (row.get('turn_speed') or {}).items() if isinstance(row.get('turn_speed'), dict) else ():
        checked = _speed(speed)
        if turn not in turn_ids or checked is None:
            return None
        speeds[turn] = checked
    if speeds:
        out['turn_speed'] = speeds
    fire = _fire_rows(look, root) if kind == 'skeletal' else []
    if fire:
        out['fire'] = fire
    return out


def turret_turns(entry, asset_root):
    """{turns, parts} for a turret role without model.aim, or None (the model stays still)."""
    try:
        gameplay, model = entry['gameplay'], entry['model']
        rows = gameplay.get('turns')
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_TURNS or not isinstance(asset_root, str):
            return None
        turns = [_turn(row) for row in rows]
        if any(turn is None for turn in turns) or len({turn['id'] for turn in turns}) != len(turns):
            return None
        root = asset_root.rstrip('/') + '/'
        parts = []
        for row in (gameplay.get('parts') or [])[:MAX_PARTS]:
            part = _part(row, model.get('parts'), root, {turn['id'] for turn in turns}, model)
            if part is not None:
                parts.append(part)
        out = {'turns': turns, 'parts': parts}
        apc.lua_value(out)
        return out
    except (TypeError, KeyError, AttributeError, apc.AssetPackError):
        return None


# FIX(vehicle-part-pose) #785: keep a vehicle's local meshes in the same mount order as the pack.
# Depends on: asset_pack_contract retaining the whole fixed seat and vehicle_nozzles drawing only that seat.
def _vehicle_mounts(document, role, row):
    """Optional, model-only. Never admit a fleet or derive a firing solution from a look."""
    try:
        entry = document['roles'][role]
        model, gameplay = entry['model'], entry['gameplay']
        parts = gameplay.get('parts')
        if not isinstance(parts, list) or not 1 <= len(parts) <= MAX_PARTS:
            return None
        root = document['asset_root'].rstrip('/') + '/'
        if root != '/Game/Community/AssetPacks/' + row['pack'].replace('-', '/') + '/':
            return None
        mesh = object_path(model['mesh'])
        if not mesh or not mesh.startswith(root) or model.get('mesh_kind') != 'skeletal':
            return None
        # Only the two seats represented on the current aim wire. Never guess a missing turn or swap.
        turns = row.get('mounted_turns', [])
        declared = apc.role_parts(gameplay)
        if len(declared) != len(parts) or (gameplay.get('turns') and
                                          (not turns or row.get('parts') != declared)):
            return None
        if turns and turns[0]['seat'] not in ('driver', 'gunner:1'):
            return None
        result = {'mesh': mesh, 'parts': []}
        trees = {'role': apc._mount_tree(gameplay['skeleton'])}
        for raw in parts:
            ident = raw['id']
            part = declared[ident]
            parent, child = part['parent'], part['child_socket']
            if part['swap_group'] or part['turn_speed'] or part['parent_socket'] not in trees.get(parent, {}):
                return None
            trees[ident] = apc._mount_tree(raw['skeleton'])
            if not trees[ident] or (child and child not in trees[ident]):
                return None
            look = model['parts'][ident]
            path = object_path(look['mesh'])
            materials = _material_rows(look.get('materials'), root)
            if not path or not path.startswith(root) or look.get('mesh_kind') != 'skeletal' or not materials:
                return None
            spec = dict(id=ident, parent=parent, parent_socket=part['parent_socket'], child_socket=child,
                        offset=part['offset'], mesh=path, materials=materials)
            if turns and turns[0]['part'] == ident:
                spec['turns'] = turns
            else:
                clips = _fire_rows(look, root)
                if clips:
                    spec['fire'] = clips
            result['parts'].append(spec)
        # The launch record carries a seat and barrel index, but no weapon selector. A seat with
        # multiple weapons cannot be resolved. Never play another weapon's fire animation for it.
        muzzles = gameplay.get('muzzles') or []
        if isinstance(muzzles, list) and len(muzzles) <= 64 and all(isinstance(m, dict) for m in muzzles):
            for seat in ('driver', 'gunner:1'):
                own = [m for m in muzzles if m.get('seat') == seat]
                if own and all(m.get('weapon') == 0 and m.get('part') in declared for m in own):
                    result['driver' if seat == 'driver' else 'gunner'] = [m['part'] for m in own]
        apc.lua_value(result)
        return result
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError, apc.AssetPackError):
        return None


# FIX(flag-stand-open-close) T3FrontEndClient#643: the TA flag stand's Open and Close, each team's own, as TA plays
# them from TrCTFBase.OnFlagTaken (Open) and OnFlagComesHome (Close). Both clips or none: a pack without them
# (TA-BASE .002), or with a clip out of shape, leaves the stand still.
# Depends on: Tribes3MapTool's asset_pack_anim TRIGGERS["flag_stand"] (#659) writing model.animation triggers
# flag_taken -> Open and flag_home -> Close; T3BackEndServer's validator accepting them (docs/ASSET_PACKS.md).
STAND_EVENTS = ('flag_taken', 'flag_home')


def _event_clips(animation, asset_root, events):
    """{event: {asset, length}} for every one of ``events`` in a model.animation, else None."""
    if not isinstance(animation, dict) or not isinstance(asset_root, str):
        return None
    root = asset_root.rstrip('/') + '/'
    try:
        sequences = {row['name']: row for row in animation['sequences']}
        found = {}
        for row in animation['triggers']:
            if row['event'] not in events or row['event'] in found:
                continue
            clip = sequences[row['play']]
            asset, length = clip['asset'], clip['length']
            if (not isinstance(asset, str) or object_path(asset) is None or not asset.startswith(root)
                    or '.' in asset or not _number(length, 0, 60) or length <= 0):
                return None
            found[row['event']] = {'asset': asset, 'length': float(length)}
    except (TypeError, KeyError, AttributeError):
        return None
    return found if set(found) == set(events) else None


# FIX(inventory-visit-playback) #642. Select a unique use_enter sequence on the actual inventory mesh.
# Depends on: the pack exporter naming its event use_enter and installing the clip below this pack root.
def _events(role, kind, model, asset_root):
    if kind != 'skeletal':
        return None
    animation = model.get('animation')
    if role == 'flag_stand':
        return _event_clips(animation, asset_root, STAND_EVENTS)
    if role != 'inventory_station' or not isinstance(animation, dict):
        return None
    try:
        # This player starts immediately. A delayed trigger must stay still until it can be scheduled.
        uses = [row for row in animation['triggers'] if row['event'] == 'use_enter']
        if len(uses) != 1 or 'delay' in uses[0]:
            return None
        if sum(row['name'] == uses[0]['play'] for row in animation['sequences']) != 1:
            return None
    except (KeyError, TypeError):
        return None
    events = _event_clips(animation, asset_root, ('use_enter',))
    if events:
        _inventory_notifies(model, asset_root, uses[0], events['use_enter'])
    return events


# FIX(inventory-visit-effects) #1136. Only the selected model's immediate opening clip can supply a cue.
# Depends on: Map Tool notifies, the same model's socket offsets and notify_effect checking local one-shot layers.
def _inventory_notifies(model, root, trigger, clip):
    animation = model['animation']
    sequence = next(row for row in animation['sequences'] if row['name'] == trigger['play'])
    notes, effects = sequence.get('notifies'), model.get('effects')
    sockets, bones = model.get('sockets'), animation.get('bones')
    origin, rate = sequence.get('source'), sequence.get('rate', 1)
    if (not isinstance(notes, list) or len(notes) > 64 or not isinstance(effects, dict)
            or not isinstance(sockets, list) or len(sockets) > 64
            or not isinstance(bones, list) or len(bones) > 128 or not all(isinstance(b, str) for b in bones)
            or type(rate) not in (int, float) or rate != 1
            or trigger.get('direction', 'forward') != 'forward' or trigger.get('resume', False) is not False):
        return
    bone_names = [bone.casefold() for bone in bones]
    unresolved = {s['name'].casefold() for s in sockets
                  if isinstance(s, dict) and s.get('open') and isinstance(s.get('name'), str)}
    # Two sockets can fire together. Never guess between conflicting declarations for the same socket or source.
    cues, seen, ambiguous = [], set(), set()
    for note in notes:
        if not isinstance(note, dict) or note.get('kind') != 'AnimNotify_PlayParticleEffect':
            continue
        at, socket, source = note.get('time'), note.get('socket'), note.get('source')
        if (not isinstance(socket, str) or not re.fullmatch('[A-Za-z0-9_]{1,128}', socket)
                or not isinstance(source, str) or not source.strip()
                or type(at) not in (int, float) or not 0 <= at <= clip['length']):
            continue
        if origin is not None and (not isinstance(origin, str) or not origin.strip()
                                   or not re.fullmatch(re.escape(origin) + r'\.Notifies\[[0-9]+\]', source)):
            continue
        keys = (source, (at, socket.casefold()))
        ambiguous.update(seen.intersection(keys))
        seen.update(keys)
        name = note.get('effect')
        effect = effects.get(name) if isinstance(name, str) and name.strip() else None
        if (not isinstance(effect, dict) or effect.get('source', name) != name or effect.get('open') or note.get('open')
                or type(note.get('attach')) is not bool or socket.casefold() in unresolved):
            continue
        try:
            place = _note_socket(model, socket)
            row = notify_effect(effect, root)
        except OverflowError:
            continue
        if (not place or bone_names.count(place['bone'].casefold()) != 1 or note.get('bone', place['bone']) != place['bone']
                or not row or any('strip' in layer for layer in effect['layers'])):
            continue
        cues.append((keys, dict(time=at, socket=place, attach=note['attach'], effect=row)))
    valid = [cue for keys, cue in cues if ambiguous.isdisjoint(keys)]
    if valid:
        clip['effects'] = sorted(valid, key=lambda cue: cue['time'])[:8]


# FIX(generator-panel-endpoints) #641
# Depends on: the TA-BASE source mesh, imported target set and zero damage defaults.
def _generator_panels(entry):
    """TA generator only. The Map Tool checks all five imported targets against its staged morph set."""
    model = entry['model']
    if (entry.get('source_mesh') != 'GEN_BaseGenerator.Models.SKL_STN_BaseGenerator'
            or model.get('mesh') != '/Game/Community/AssetPacks/TA/BASE/Generator/SK_STN_BaseGenerator'
            or model.get('mesh_kind') != 'skeletal'
            or model.get('morph_sets') != [{'name': 'MTS_STN_BaseGenerator',
                                            'source': 'Default__TrPowerGenerator.ObjectiveMesh.MorphSets'}]):
        return None
    try:
        bones = {apc._shape(row, 'generator').get('bone') for row in entry['gameplay']['collision']}
        parameters = model['materials'][0]['parameters']
        panels = []
        for bone in ('back', 'Front', 'Left', 'Right', 'Top'):
            suffix = bone.capitalize()
            scalar = 'SCL_Damage_' + suffix
            defaults = [p['value'] for p in parameters if p['name'] == scalar]
            if bone not in bones or len(defaults) != 1 or not apc.finite(defaults[0]) or defaults[0] != 0:
                return None
            panels.append({'target': 'SKL_STN_BaseGenerator_' + suffix, 'scalar': scalar})
        return panels
    except (AttributeError, TypeError, KeyError, IndexError):
        return None


def _model(document, role, asset_root):
    """{mesh, kind} for a role's model under the pack's asset root, else None (retail look)."""
    # FIX(asset-pack-skeletal-models) #614
    # Depends on: pack.json naming each model's package path and mesh_kind; lua/client.lua draw_model drawing a
    # skeletal kind with SkeletalMeshComponent.SetSkeletalMeshAsset. Animation and damage require separate checks below.
    entry = document.get('roles', {}).get(role)
    model = entry.get('model') if isinstance(entry, dict) else None
    drawn = _drawn(role, entry, model, asset_root)
    if drawn is None:
        return None
    if role == 'generator' and document.get('pack') == 'TA-BASE' and drawn.get('loop'):
        panels = _generator_panels(entry)
        if panels:
            drawn['loop']['panels'] = panels
            drawn['loop']['panel_mesh'] = drawn['mesh']
            # FIX(generator-panel-events) #641
            # Depends on: shared pack validation of the source's PlayRestoreHealthEffects speed.
            response = apc.panel_response(document, entry)
            if response:
                drawn['loop']['restore_speed'] = response['restore_speed']
    # FIX(asset-pack-model-variants) T3BackEndServer#1124: each of the role's model variants, drawn like the role's
    # model with its own team looks (never the role's). A variant out of shape is left out, so a placement naming it
    # keeps the retail look rather than the role's model.
    # Depends on: T3BackEndServer's validator checking model.variants; lua/client.lua show_model picking by variant.
    variants = {}
    listed = model.get('variants')
    for variant in listed if isinstance(listed, list) else ():
        ident = variant.get('id') if isinstance(variant, dict) else None
        if not apc.variant_id(ident) or ident in variants:
            continue
        own = _drawn(role, variant, variant.get('model'), asset_root)
        if own is not None:
            variants[ident] = own
    if variants:
        drawn['variants'] = variants
    return drawn


# FIX(turret-state-poses) #640
# Depends on: model.animation trigger events, blend seconds and first-frame positions. These are
# poses, not moving clips. Never infer an event from sequence names or a position in the child list.
def _turret_poses(model, deployed=False):
    animation = model.get('animation')
    if not isinstance(animation, dict):
        return None
    try:
        bones = animation['bones']
        if (not isinstance(bones, list) or not 1 <= len(bones) <= 128
                or not all(isinstance(b, str) and NAME.fullmatch(b) for b in bones)
                or len({b.casefold() for b in bones}) != len(bones)):
            return None
        rows = animation['sequences']
        clips = {row['name']: row for row in rows}
        if len(rows) != len(clips) or animation['states'].get('loop') or animation.get('rate'):
            return None
        # A downed owner, and a live owner with or without power. Partial sets cannot
        # distinguish a disabled turret from a destroyed one after joining in progress.
        events = ('powered', 'unpowered', 'destroyed')
        result = {}
        folder = model['mesh'].rsplit('/', 1)[0] + '/'
        # FIX(turret-deployment-clip) #640 #661
        # Depends on: the paired validator admitting one immediate deploy event on an opted-in sentry.
        triggers = animation['triggers']
        if deployed and len(triggers) == 1 and triggers[0].get('event') == 'deploy':
            row = triggers[0]
            clip = clips[row['play']]
            path = object_path(clip['asset'])
            rate = clip.get('rate', 1)
            first, last = clip['poses']['first'], clip['poses']['last']
            if (set(row) != {'event', 'play', 'blend', 'source'} or row['blend'] != 0
                    or row['play'] not in animation['states']['children'] or animation.get('controls')
                    or type(clip['frames']) is not int or clip['frames'] < 2
                    or not _number(clip['length'], 0, 60) or clip['length'] <= 0
                    or not _number(rate, 0, 100) or rate <= 0
                    or not path or path.rsplit('/', 1)[0] + '/' != folder
                    or not all(isinstance(points, list) and len(points) == len(bones)
                               and all(apc.vector(point) for point in points) for points in (first, last))):
                return None
            return dict(bones=bones, deploy=dict(asset=path, length=clip['length'], rate=rate,
                                                 points=first, last=last))
        for row in triggers:
            event = row['event']
            if event not in events:
                continue
            clip = clips[row['play']]
            path = object_path(clip['asset'])
            points = clip['poses']['first']
            if (event in result or row['play'] not in animation['states']['children']
                    or not _number(row['blend'], 0, 60) or type(clip['frames']) is not int or clip['frames'] != 1
                    or any(key in row for key in ('delay', 'order', 'hold', 'spin'))
                    or not path or path.rsplit('/', 1)[0] + '/' != folder
                    or not isinstance(points, list) or len(points) != len(bones)
                    or not all(apc.vector(point) for point in points)):
                return None
            result[event] = dict(asset=path, blend=row['blend'], points=points)
        if set(result) == set(events):
            return dict(bones=bones, clips=result)
    except (TypeError, KeyError, AttributeError, OverflowError):
        return None


# FIX(turret-mounted-recoil) #785
# Depends on: the pack validator checking recoil against the named part's skeleton, independently of the body.
def _turret_aim(entry, model, asset_root):
    aim = model['aim']
    rows = aim.get('recoil') or []
    out = {'look_at': aim.get('look_at') or [],
           'recoil': [r for r in rows if isinstance(r, dict) and r.get('part', 'role') == 'role']}
    try:
        gameplay = entry.get('gameplay') or {}
        turn_ids = {r['id'] for r in gameplay.get('turns') or []}
        parts = []
        for raw in (gameplay.get('parts') or [])[:MAX_PARTS]:
            part = _part(raw, model.get('parts'), asset_root.rstrip('/') + '/', turn_ids, model)
            if part is None:
                continue
            if part['kind'] == 'skeletal':
                bones = apc._mount_tree(raw.get('skeleton'))
                kicks = [r for r in rows if isinstance(r, dict) and r.get('part') == part['id']
                         and r.get('bone') in bones]
                if kicks:
                    part['recoil'] = kicks
            parts.append(part)
        if parts:
            apc.lua_value(parts)
            out['parts'] = parts
    except (TypeError, KeyError, AttributeError, apc.AssetPackError):
        pass  # A missing or malformed mount must never redirect a kick to the body.
    return out


def _drawn(role, entry, model, asset_root):
    """{mesh, kind, ...} for one model (the role's or a variant's) under the asset root, else None."""
    if not isinstance(entry, dict) or not isinstance(model, dict):
        return None
    mesh, kind = object_path(model.get('mesh')), model.get('mesh_kind')
    if mesh is None or not isinstance(asset_root, str) or not mesh.startswith(asset_root.rstrip('/') + '/'):
        return None
    if kind not in MODEL_KINDS:
        return None
    drawn = {'mesh': mesh, 'kind': kind}
    # FIX(turret-model-aim) #648: a turret model carries TA's aim and recoil controls for runtime-fixes/turret_anim.lua.
    # Depends on: the backend validator accepting model.aim (asset-pack-aim-contract); a skeletal turret model.
    aim = model.get('aim')
    # FIX(turret-role-animation) #661
    # Depends on: the shared contract classifying turret roles before drawing.
    if role in apc.TURRET_ROLES:
        drawn['turret'] = True
    if drawn.get('turret') and kind == 'skeletal' and isinstance(aim, dict):
        drawn['aim'] = _turret_aim(entry, model, asset_root)
        gameplay = entry.get('gameplay')
        deployed = (role == 'sentry_turret' and isinstance(gameplay, dict)
                    and gameplay.get('deployed_sentry') is True)
        poses = _turret_poses(model, deployed)
        if poses is not None:
            drawn['aim']['poses'] = poses
    elif drawn.get('turret') and kind == 'skeletal':
        turns = turret_turns(entry, asset_root)
        if turns is not None:
            drawn['turns'] = turns
    loop = _loop(model.get('animation'), asset_root) if kind == 'skeletal' else None
    if loop is not None:
        drawn['loop'] = loop
    events = _events(role, kind, model, asset_root)
    if events is not None:
        drawn['events'] = events
    states = _model_states(model, asset_root)
    if states:
        drawn['states'] = states
    _add_state_effects(drawn, model, asset_root)
    if drawn.get('turret') and kind == 'skeletal':
        _turret_effects(drawn, model, asset_root)
    teams = _team_looks(role, entry, model, asset_root)
    if teams:
        drawn['teams'] = teams
    return drawn


# FIX(asset-pack-team-looks) #817: each team's look, the neutral 255 included, as T3BackEndServer's validator checks
# it: team_variants[team].model with its own mesh (drawn instead of the role's), or only material rows, and
# model.team_materials[team] rows on the role's mesh. Each row is {team, mesh?, kind?, materials=[{slot, asset}]}.
# A team whose look is out of shape draws the role's model, as before; the others keep theirs.
# Depends on: T3BackEndServer asset-pack-team-looks (the row form); lua/client.lua draw_model reading teams.
TEAM_KEYS = {'1': 1, '2': 2, str(apc.NEUTRAL_TEAM): apc.NEUTRAL_TEAM}


# FIX(asset-pack-model-states) #776: project only checked state meshes, never UE3 effect names or source paths.
# Depends on: match_rows selecting the installed pack version, and lua/client.lua using the team's own base mesh.
def _add_state_effects(drawn, model, root):
    # A UE3 template name by itself is never loadable. Only link the matching
    # converted material layers in the same versioned, installed model.
    states, effects = model.get('states'), model.get('effects')
    if not isinstance(states, dict) or not isinstance(effects, dict):
        return
    destroyed = states.get('destroyed')
    names = destroyed.get('effects') if isinstance(destroyed, dict) else None
    if not isinstance(names, list):
        return
    rows = []
    seen = set()
    for name in names:
        if not isinstance(name, str) or name in seen:
            continue
        seen.add(name)
        effect = effects.get(name)
        if isinstance(effect, dict) and effect.get('source') == name:
            row = notify_effect(effect, root)
            if row:
                rows.append(row)
    if rows:
        drawn['destroyed_effects'] = rows


# FIX(turret-cue-effects) #648. Keep only converted one-shots in this installed role's effect table.
# Depends on: Map Tool model.weapons.turret naming UE3 sources and notify_effect checking the local layers.
def _turret_effects(drawn, model, root):
    weapons, effects = model.get('weapons'), model.get('effects')
    turret = weapons.get('turret') if isinstance(weapons, dict) else None
    if not isinstance(turret, dict) or not isinstance(effects, dict):
        return
    for event in ('muzzle', 'impact'):
        name = turret.get(event)
        effect = effects.get(name) if isinstance(name, str) and name else None
        if isinstance(effect, dict) and effect.get('source') == name:
            row = notify_effect(effect, root)
            if row:
                drawn.setdefault('turret_effects', {})[event] = row


def _model_states(model, asset_root):
    states = model.get('states')
    if not isinstance(states, dict):
        return {}
    out = {}
    for name in ('unpowered', 'destroyed'):
        row = states.get(name)
        mesh = object_path(row.get('mesh')) if isinstance(row, dict) else None
        if mesh and mesh.startswith(asset_root.rstrip('/') + '/'):
            out[name] = mesh
    return out


def _material_rows(rows, root):
    if not isinstance(rows, list) or not rows:
        return None
    found = {}
    for row in rows:
        asset = object_path(row.get('instance')) if isinstance(row, dict) else None
        if (asset is None or not asset.startswith(root) or type(row.get('slot')) is not int
                or not 0 <= row['slot'] < 64 or row['slot'] in found):
            return None
        found[row['slot']] = asset
    return [{'slot': slot, 'asset': found[slot]} for slot in sorted(found)]


def _team_looks(role, entry, model, asset_root):
    if not isinstance(asset_root, str):
        return []
    root = asset_root.rstrip('/') + '/'
    variants = entry.get('team_variants') if isinstance(entry.get('team_variants'), dict) else {}
    materials = model.get('team_materials') if isinstance(model.get('team_materials'), dict) else {}
    looks = []
    for key in sorted(set(variants) | set(materials), key=lambda name: TEAM_KEYS.get(name, 1 << 20)):
        team = TEAM_KEYS.get(key)
        if team is None or key not in apc.team_keys(role):
            continue
        variant = variants.get(key)
        look = variant.get('model') if isinstance(variant, dict) else None
        row = {'team': team}
        if isinstance(look, dict) and 'mesh' in look:
            mesh, kind = object_path(look.get('mesh')), look.get('mesh_kind')
            if mesh is None or not mesh.startswith(root) or kind not in MODEL_KINDS:
                continue
            row.update(mesh=mesh, kind=kind)
            states = _model_states(look, asset_root)
            if states:
                row['states'] = states
            _add_state_effects(row, look, asset_root)
            # flag-stand-open-close: a team's own stand mesh plays that team's own Open and Close.
            events = _events(role, kind, look, asset_root)
            if events is not None:
                row['events'] = events
            slots = []
        else:
            slots = []
            if isinstance(look, dict):
                slots = _material_rows(look.get('materials'), root)
                if slots is None:
                    continue
            if key in materials:
                extra = _material_rows(materials[key], root)
                if extra is None:
                    continue
                taken = {item['slot'] for item in extra}
                slots = sorted([item for item in slots if item['slot'] not in taken] + extra, key=lambda item: item['slot'])
            if not slots:
                continue
        row['materials'] = slots
        looks.append(row)
    return looks


# Conditions a looping objective's play rate waits on: alive (not destroyed) and powered (its team's power).
LOOP_CONDITIONS = ('alive', 'powered')


def _loop(animation, asset_root):
    """{asset, rate, full_when, full, otherwise, interp_speed} for runtime-fixes/objective_anim.lua, else None.

    The generator and sensor loop Active while TA's Tick eases its AnimScale play rate toward full or otherwise
    (Tribes3MapTool#455). Animation is art: anything missing or malformed leaves the model still."""
    # FIX(objective-loop-rate) #641
    # Depends on: pack.json model.animation.rate as the backend validator checks it (T3BackEndServer
    # asset-pack-power-rate-contract): a looping states row whose rest is the played sequence.
    try:
        rate, states = animation['rate'], animation['states']
        if states.get('loop') is not True or rate['node'] != states['node']:
            return None
        row = next(item for item in animation['sequences'] if item['name'] == states['rest'])
        asset = object_path(row['asset'])
        full_when = rate['full_when']
        numbers = [rate['full'], rate['otherwise'], rate['interp_speed'], row.get('rate', 1.0)]
        if (asset is None or not isinstance(asset_root, str) or not asset.startswith(asset_root.rstrip('/') + '/')
                or not isinstance(full_when, list) or not all(item in LOOP_CONDITIONS for item in full_when)
                or not all(apc.finite(value, 100) for value in numbers)
                or not 0 <= rate['full'] <= 1 or not 0 <= rate['otherwise'] <= 1 or rate['interp_speed'] <= 0):
            return None
        return {'asset': asset, 'rate': float(row.get('rate', 1.0)), 'full_when': list(full_when),
                'full': float(rate['full']), 'otherwise': float(rate['otherwise']),
                'interp_speed': float(rate['interp_speed'])}
    except (TypeError, KeyError, AttributeError, StopIteration):
        return None


# FIX(vehicle-pack-notifies) #258, T3BackEndServer#1255
# Depends on: a verified, installed pack with the Map Tool's one-shot material layers.
def notify_effect(row, root):
    """Only expose finite, local one-shots. An unsupported effect leaves the animation intact."""
    if not isinstance(row, dict) or not isinstance(root, str):
        return None
    duration, units, layers = row.get('duration_s'), row.get('units_per_metre'), row.get('layers')
    if (row.get('one_shot') is not True or row.get('start_parameter') != 'Effect start'
            or not apc.finite(duration, 30) or duration <= 0 or not apc.finite(units, 10000) or units <= 0
            or not isinstance(layers, list) or not 1 <= len(layers) <= 32):
        return None
    prefix = root.rstrip('/') + '/Effects/'
    out = []
    for layer in layers:
        if not isinstance(layer, dict):
            return None
        pair = {}
        for field in ('mesh', 'material'):
            path = layer.get(field)
            if (not isinstance(path, str) or not path.startswith(prefix) or not ASSET_PATH.fullmatch(path)
                    or path.rsplit('/', 1)[-1].split('.')[0] != path.split('.')[-1]):
                return None
            pair[field] = path
        out.append(pair)
    return dict(one_shot=True, duration_s=duration, units_per_metre=units, start_parameter='Effect start', layers=out)


# FIX(vehicle-weapon-layers) #674
# Depends on: the staged model version matching the announced pack and Map Tool #453 effect layer paths.
def _weapon_effect(effect, root, moving):
    """Split converted meshes from world-space strips. Only moving shots can own indefinite loops."""
    if not isinstance(effect, dict):
        return None
    loop = effect.get('one_shot') is False
    if loop and (not moving or 'duration_s' in effect):
        return None
    # A flight ends at the host's end or withdrawal. Even an unbounded template cannot exceed the wire limit.
    source = dict(effect, one_shot=True, duration_s=30) if loop else effect
    row = notify_effect(source, root)
    if not row:
        return None
    if loop:
        row.update(one_shot=False, duration_s=60)
    regular, strips = [], []
    for layer, pair in zip(effect['layers'], row['layers']):
        if 'strip' not in layer:
            regular.append(pair)
            continue
        strip = layer['strip']
        if not moving or not isinstance(strip, dict) or strip.get('kind') not in ('beam', 'ribbon'):
            return None
        life, rate = strip.get('lifetime_s'), strip.get('rate')
        if (not apc.finite(life, 30) or life <= 0 or not apc.finite(rate, 10000)
                or rate < 0 or (not rate and strip['kind'] == 'ribbon')):
            return None
        strips.append(dict(kind=strip['kind'], rate=rate, lifetime_s=life, layer=pair))
    row.update(layers=regular, strips=strips)
    return row


def _weapon_art(model, root, emit=None, role=None):
    """Return optional cosmetics only. Never copy gameplay values, arbitrary keys or unverified paths to Lua."""
    out = {}
    if not isinstance(model, dict) or not isinstance(root, str):
        return out
    weapons, effects = model.get('weapons'), model.get('effects', {})
    if not isinstance(weapons, dict) or not isinstance(effects, dict):
        return out
    for source, seat in (('driver', 'driver'), ('gunner:1', 'gunner')):
        weapon = weapons.get(source)
        if not isinstance(weapon, dict):
            continue
        art = {}
        for event in ('muzzle', 'flight', 'tracer', 'impact', 'explosion'):
            name = weapon.get(event)
            if isinstance(name, str):
                template = effects.get(name)
                # A looping muzzle belongs to one firing interval. A missing or invalid interval fails validation.
                if (event == 'muzzle' and isinstance(template, dict) and template.get('one_shot') is False
                        and 'duration_s' not in template):
                    template = dict(template, one_shot=True, duration_s=weapon.get('refire_s'))
                effect = _weapon_effect(template, root, event in ('flight', 'tracer'))
                if effect:
                    art[event] = effect
        if 'muzzle' in art:
            # FIX(pack-socket-place) #1016: the muzzle flash is the gun class's own particle template, played where
            # the shot leaves: the seat's GunSocket, as the pack's socket row (vehicle_anim place()). TA attaches
            # it with no offset, turn or scale (TrVehicleWeapon.AttachMuzzleFlash); the seat's WeaponEffects
            # socket, Offset and Scale3D belong to a power-up overlay mesh (UTVehicle.ApplyWeaponEffects) and are
            # not used: with them the TA-VEH .004 flash sat 35 source units behind the shot's start. TA's own
            # MuzzleFlashSocket is not in the pack yet (Tribes3MapTool#840; docs/GAME_PRESETS.md in the backend).
            # Depends on: the Map Tool writing gun_sockets from Seats[n].GunSocket and its rows in model.sockets.
            sockets = weapon.get('gun_sockets')
            if (isinstance(sockets, list) and 1 <= len(sockets) <= 8
                    and all(isinstance(s, str) and re.fullmatch('[a-zA-Z0-9_]{1,128}', s) for s in sockets)):
                found = [_socket_find(model, s) for s in sockets]
                bad = next(((s, why) for s, (_, why) in zip(sockets, found) if why), None)
                if bad:
                    _dropped(emit, role, weapon.get('muzzle'), *bad)
                    del art['muzzle']
                else:
                    art['sockets'] = [row for row, _ in found]
            else:
                _dropped(emit, role, weapon.get('muzzle'), 'gun_sockets', 'no_gun_socket')
                del art['muzzle']
        decal = weapon.get('decal')
        if isinstance(decal, dict):
            path, size, seconds = decal.get('material'), decal.get('size'), decal.get('seconds')
            if (isinstance(path, str) and path.startswith(root.rstrip('/') + '/Decals/')
                    and ASSET_PATH.fullmatch(path) and path.split('.')[-1] == path.split('.')[0].rsplit('/', 1)[-1]
                    and apc.vector(size, 3, 10000) and min(size) > 0 and apc.finite(seconds, 300) and seconds > 0):
                art['decal'] = dict(material=path, size=size, seconds=seconds)
        cues = weapon.get('sounds')
        if isinstance(cues, dict):
            sounds = {}
            for name in ('fire', 'flight', 'impact', 'explosion', 'reload', 'flyby', 'tail'):
                cue = cues.get(name)
                if isinstance(cue, str) and re.fullmatch('[a-zA-Z0-9_]+(?:[.][a-zA-Z0-9_]+)*', cue) and len(cue) <= 256:
                    sounds[name] = cue
            if sounds:
                art['sounds'] = sounds
                interval = weapon.get('refire_s')
                if apc.finite(interval, 60) and interval > 0:
                    art['refire_s'] = interval
                for key in ('fade_in_s', 'fade_out_s'):
                    if apc.finite(weapon.get(key), 30) and weapon[key] >= 0:
                        art[key] = weapon[key]
        if art:
            out[seat] = art
    return out


# FIX(vehicle-pad-socket-data) T3BackEndServer#1255: a pack socket is data, not a mesh socket. The Map Tool lists
# TA's sockets in model.sockets (name, bone, offset in that bone's space) and never writes them into the cooked mesh,
# so asking the mesh for FX_Spawner always failed. A cue carries its socket row; the client places it from the bone.
# Depends on: Map Tool socket_rows (UE3 RelativeLocation in bone space, rotation pitch/yaw/roll degrees) and
# vehicle_anim placing the cue from the bone's live transform. A cue whose socket the pack does not list is left out.
# FIX(pack-socket-place) T3FrontEndClient#1016: one lookup for every pack socket (pad cue, gun flash, turret part),
# with a named reason when the pack does not list the socket usably, so a dropped cue is reported, never silent.
# Depends on: Map Tool socket_rows; vehicle_anim.lua place()/relative() using the projected row.
def _socket_find(model, name):
    """({name, bone, location, rotation (XYZW)}, None) for the pack's own socket row, or (None, reason)."""
    rows = model.get('sockets') if isinstance(model, dict) else None
    if not isinstance(rows, list) or len(rows) > 64:
        return None, 'no_socket_rows'
    if not isinstance(name, str):
        return None, 'no_name'
    found = [row for row in rows if isinstance(row, dict) and isinstance(row.get('name'), str)
             and row['name'].casefold() == name.casefold()]
    if len(found) != 1:
        return None, 'ambiguous' if found else 'no_row'
    row = found[0]
    if not isinstance(row.get('bone'), str) or not re.fullmatch('[A-Za-z0-9_]{1,128}', row['bone']):
        return None, 'bad_bone'
    if not apc.vector(row.get('location')):
        return None, 'bad_offset'
    if not apc.vector(row.get('rotation'), limit=360):
        return None, 'bad_turn'
    turn = apc._rotator_quat([float(n) for n in row['rotation']])
    return dict(name=name, bone=row['bone'], location=[float(n) for n in row['location']],
                rotation=[round(n, 9) for n in turn]), None


def _note_socket(model, name):
    """{name, bone, location, rotation (XYZW)} of the pack's own socket row for a cue, or None."""
    return _socket_find(model, name)[0]


def _dropped(emit, role, cue, socket, reason):
    if emit:
        emit(f'ASSET_PACK_CUE_DROPPED|role={role}|cue={cue}|socket={socket}|reason={reason}')


def _pad_notifies(spec, document, emit=None):
    model = document['roles']['vehicle_pad']['model']
    effects = model.get('effects')
    if not isinstance(effects, dict) or not spec.get('animation'):
        return
    clips = spec['animation']['sequences']
    for seq in model['animation']['sequences']:
        clip = next((c for c in clips if c['name'] == seq['name'] and c['asset'] == seq['asset']), None)
        notifies = seq.get('notifies')
        if clip is None or not isinstance(notifies, list) or len(notifies) > 64:
            continue
        for note in notifies:
            if not isinstance(note, dict) or note.get('kind') != 'AnimNotify_PlayParticleEffect':
                continue
            source, socket, at = note.get('effect'), note.get('socket'), note.get('time')
            if (not isinstance(source, str) or not isinstance(socket, str)
                    or not re.fullmatch('[A-Za-z0-9_]{1,128}', socket) or type(note.get('attach')) is not bool
                    or not apc.finite(at) or not 0 <= at <= clip['length']):
                continue
            effect = notify_effect(effects.get(source), document.get('asset_root'))
            place = _note_socket(model, socket)
            if effect and not place:
                _dropped(emit, 'vehicle_pad', source, socket, _socket_find(model, socket)[1])
            if effect and place and len(clip.get('effects', ())) < 8:
                clip.setdefault('effects', []).append(dict(time=at, socket=place, attach=note['attach'], effect=effect))


def match_rows(announcement, objectives_text, workspace, *, emit=print, staged=None):
    """{gameplay, models} for the selected map, from the cached pack.json files ``fetch`` verified.

    ``gameplay`` is ``asset_pack_contract.runtime_rows``; ``models`` maps a role to the model to draw, only for a
    pack whose model is exactly the announced version. ``staged`` ({pack id: version}) is what the session's
    game folder holds (client_preparation.stage); without it the installed record counts. Raises
    AssetPackRefused on anything that would leave this client with different collision from the host."""
    try:
        announcement = apc.validated_announcement(announcement)
        ids, units = apc.requested(objectives_text)
        selected = apc.resolve(announcement['style'], ids, objectives_text=objectives_text)
    except apc.AssetPackError as exc:
        raise AssetPackRefused(f'This match announced asset packs the map does not name correctly ({exc}).') from exc
    announced = tuple(row['id'] for row in announcement['packs'])
    if selected != announced:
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
    # FIX(vehicle-pad-fleet) #258, #785
    # Depends on: identical runtime_rows on the host and exact staged versions for both mandatory models.
    pad_fleet = (gameplay.get('vehicles') or {}).get('pack')
    if 'T2-VEH' in announced:
        if pad_fleet != 'T2-VEH':
            raise AssetPackRefused('This vehicle pack needs its own station and pad.')
        for item in announcement['packs']:
            installed = staged.get(item['id']) if staged is not None else installed_model(workspace, item['id'])
            if installed != item['version']:
                raise AssetPackRefused(f"Missing the announced vehicle model {item['id']} {item['version']}.")
    supported = CLIENT_ROLES
    if gameplay.get('vehicles'):
        supported = supported.union(apc.VEHICLE_SEATS)
    unsupported = sorted(set(gameplay['roles']) - supported)
    if unsupported:
        raise AssetPackRefused('Update your Starter to join this map: it cannot build '
                               + ', '.join(unsupported) + ' collision yet.')
    # FIX(asset-pack-model-version-match) #614
    # Depends on: the staged version (client_preparation.stage) or installed_model reading the version the model
    # installer recorded, and the host announcing the exact pack.json version it plays with. Any other version
    # keeps the retail look.
    models = {}
    for role, row in sorted(gameplay['roles'].items()):
        fleet = gameplay.get('vehicles') and (role in apc.VEHICLE_SEATS or role in apc.NO_RETAIL_ROLES)
        if fleet:
            if role in apc.VEHICLE_SEATS:
                document = documents[row['pack']]
                if pad_fleet:
                    entry = document['roles'][role]
                    anim = apc._fleet_clip(entry, document['asset_root'])
                    if anim and any(t['event'] == 'vehicle_spawned' for t in anim['triggers']):
                        row['spawn_animation'] = dict(anim, mesh=object_path(entry['model']['mesh']))
                if document['roles'][role].get('gameplay', {}).get('parts'):
                    installed = staged.get(row['pack']) if staged is not None else installed_model(workspace, row['pack'])
                    if installed == document['version']:
                        mounts = _vehicle_mounts(document, role, row)
                        if mounts:
                            row['mounted_model'] = mounts
                model = document['roles'][role].get('model')
                if isinstance(model, dict) and model.get('weapons'):
                    version = staged.get(row['pack']) if staged is not None else installed_model(workspace, row['pack'])
                    if version == document['version']:
                        art = _weapon_art(model, document.get('asset_root'), emit, role)
                        if art:
                            row['weapons'] = art
            if role == 'vehicle_pad':
                pack = next(item for item in announcement['packs'] if item['id'] == row['pack'])
                installed = staged.get(pack['id']) if staged is not None else installed_model(workspace, pack['id'])
                if installed == pack['version']:
                    _pad_notifies(gameplay['vehicles']['scenery'][role], documents[pack['id']], emit)
            emit(f'ASSET_PACK_ROLE|id={row["pack"]}|role={role}|look=station_fleet')
            if role in apc.VEHICLE_SEATS:
                continue
        pack = next(item for item in announcement['packs'] if item['id'] == row['pack'])
        installed = staged.get(pack['id']) if staged is not None else installed_model(workspace, pack['id'])
        model = _model(documents[pack['id']], role, documents[pack['id']].get('asset_root'))
        if fleet:
            # The scenery player owns the station and pad. Share only state art, never a second model or loop.
            if (installed == pack['version'] and model and model['kind'] == 'skeletal'
                    and (model.get('states') or model.get('destroyed_effects'))):
                models[role] = {key: model[key] for key in ('mesh', 'kind', 'states', 'destroyed_effects')
                                if key in model}
            continue
        if installed == pack['version'] and model is not None:
            models[role] = dict(model, pack=pack['id'], version=pack['version'])
            state = 'model'
        else:
            state = 'retail_look'
        emit(f'ASSET_PACK_ROLE|id={pack["id"]}|version={pack["version"]}|role={role}|look={state}'
             f'|installed_model={installed or "none"}')
    # FIX(flag-stand-pack-model) T3BackEndServer#881: a role drawn as a look only (the flag stand: no collision, so no
    # gameplay row) gets its model too, with the frame draw_model places it by (source_scale, pivot), from the first
    # pack in the map's order that carries it, only at the announced version.
    # Depends on: the pack's role source_scale and pivot.translation (the backend validator checks both);
    # lua/client.lua draw_model reading model.frame when the role has no gameplay row.
    for role in sorted(DRAWN_ONLY_ROLES - set(models)):
        for pack in announcement['packs']:
            document = documents[pack['id']]
            entry = document.get('roles', {}).get(role)
            if not isinstance(entry, dict):
                continue
            frame = _frame(entry)
            model = _model(document, role, document.get('asset_root'))
            installed = staged.get(pack['id']) if staged is not None else installed_model(workspace, pack['id'])
            if installed == pack['version'] and model is not None and frame is not None:
                models[role] = dict(model, pack=pack['id'], version=pack['version'], frame=frame)
                state = 'model'
            else:
                state = 'retail_look'
            emit(f'ASSET_PACK_ROLE|id={pack["id"]}|version={pack["version"]}|role={role}|look={state}'
                 f'|installed_model={installed or "none"}')
            break
    for role, reason in sorted(gameplay['retail'].items()):
        emit(f'ASSET_PACK_RETAIL|role={role}|reason={reason}')
    return {'gameplay': gameplay, 'models': models}


def _frame(entry):
    """{source_scale, pivot} of a drawn-only role, from its pack entry, else None."""
    scale, pivot = entry.get('source_scale'), entry.get('pivot')
    point = pivot.get('translation') if isinstance(pivot, dict) else None
    if (not isinstance(scale, (int, float)) or isinstance(scale, bool) or not 0 < scale < 1e3
            or not isinstance(point, list) or len(point) != 3
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e6 for v in point)):
        return None
    return {'source_scale': float(scale), 'pivot': [float(v) for v in point]}
