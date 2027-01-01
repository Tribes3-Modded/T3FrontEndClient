"""Install signed Community Starter changes before importing the desktop launcher."""
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import time
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener
import uuid

from starter_update_signing import verify


CHANNEL = 'windows-r12-v1'
DIRECT_CHANNEL = 'windows-direct-r12-v1'
LINUX_CHANNEL = 'linux-direct-v1'
BASE_URL = 'https://github.com/T24085/T3FrontEndClient/releases/download/starter-updates-v1/'
INDEX = 'starter-update.json'
# Explicit client inventory for TA-VEH (#258). Host logic and cooked assets stay out of Starter.
VEHICLE_FILES = (
    'vehicle_assets.py', 'vehicle_actions.py',
    *(f'runtime-fixes/vehicle_{name}.lua' for name in (
        'audio', 'client', 'controls', 'debris', 'driver', 'fleet', 'flight', 'ground', 'hold', 'hover', 'hud', 'picker', 'lights', 'anim', 'model', 'motion', 'mounts', 'nozzles',
        'runtime', 'scenery', 'shot', 'shot_log', 'spawn', 'station', 'view')),
    *(f'runtime-fixes/vehicle_picker_{name}.png' for name in ('deck', 'focus', 'cycle', 'tank', 'shrike')),
)
ASSET_PACK_FILES = ('asset_pack_contract.py', 'asset_packs.py', 'runtime-fixes/asset_pack_shapes.lua')
# Player movement: TA conduits and launchers, and the lobby's jet and fall limits (T3BackEndServer#1494).
TA_MOVEMENT_FILES = ('runtime-fixes/lift_zones.lua', 'runtime-fixes/launchers.lua', 'runtime-fixes/movement_limits.lua')
ALLOWED = frozenset({
    'bulk_asset_cache.py', 'bulk_verification_receipts.py', 'client.py', 'client_bootstrap.py',
    'boundary_controls.py', 'match_start_line.py', 'client_preparation.py', 'community_game.py', 'community_transport.py', 'desktop_launcher.py',
    'map_catalog.py', 'map_sounds.py', 'map_sync.py', 'map_sync_contract.py', 'player_names.py', 'player_profile.py', 'store_transfer.py',
    'runtime_health.py', 'server_access.py', 'server_access_contract.py', 'startup_paths.py',
    'startup_progress.py', 'startup_timing.py', 'steam_identity.py', 'verified_file_cache.py',
    'lua/client.lua', 'lua/damnation_water.lua', 'lua/spectator_client.lua', 'lua/spectator_materials.lua',
    *TA_MOVEMENT_FILES,
    # community_transport.py imports the asset pack contract; an update carries them together (#614).
    *ASSET_PACK_FILES, *VEHICLE_FILES,
})
UPDATE_CHANNELS = {
    CHANNEL: (BASE_URL, ALLOWED),
    DIRECT_CHANNEL: (None, ALLOWED | {'direct_client.py', 'direct_network.py'}),
    LINUX_CHANNEL: (None, ALLOWED | {'direct_client.py', 'direct_network.py',
                                    'linux_bootstrap.pyw', 'linux_launcher.py',
                                    'ubuntu_join_worker.py', 'ubuntu_starter.py'}),
}
MAX_INDEX = 32768
MAX_FILE = 1024 * 1024
MAX_TOTAL = 8 * MAX_FILE
MAX_LIFETIME = 180 * 86400
LINUX_CHUNK_BYTES = 32 * 1024
INVENTORY = 'package-manifest.json'
STATE_DIRECTORY = '.starter-update'


def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def decode_index(raw, *, channel=CHANNEL, verifier=verify, now=None):
    if len(raw) > MAX_INDEX:
        raise ValueError('Update index exceeds its size limit.')
    try:
        envelope = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ValueError('Invalid JSON from the Starter update index. No update was installed.') from exc
    if not isinstance(envelope, dict) or envelope.keys() != {'payload', 'signature'}:
        raise ValueError('Invalid signed update envelope.')
    payload = b64decode(envelope['payload'], validate=True)
    signature = b64decode(envelope['signature'], validate=True)
    if not verifier(payload, signature):
        raise ValueError('Update signature is invalid.')
    index = json.loads(payload)
    if not isinstance(index, dict) or index.keys() != {'channel', 'revision', 'issued', 'expires', 'files'}:
        raise ValueError('Unsupported update index.')
    if payload != encoded(index) or index['channel'] != channel:
        raise ValueError('Unsupported update channel or metadata encoding.')
    current = int(time.time() if now is None else now)
    revision, issued, expires = (index[key] for key in ('revision', 'issued', 'expires'))
    if (type(revision) is not int or not 1 <= revision < 2**31
            or type(issued) is not int or type(expires) is not int
            or not 0 < expires - issued <= MAX_LIFETIME or not issued <= current + 300 or expires <= current):
        raise ValueError('Update revision or validity period is invalid.')
    files = index['files']
    if not isinstance(files, dict) or not files.keys() <= UPDATE_CHANNELS[channel][1]:
        raise ValueError('Update contains an unsupported file path.')
    required = {'bytes', 'sha256'}
    allowed = required | {'chunks'} if channel == LINUX_CHANNEL else required
    for row in files.values():
        if (not isinstance(row, dict) or not required <= row.keys() <= allowed
                or type(row['bytes']) is not int or not 0 < row['bytes'] <= MAX_FILE
                or not isinstance(row['sha256'], str) or re.fullmatch('[a-f0-9]{64}', row['sha256']) is None):
            raise ValueError('Invalid update file inventory.')
        if 'chunks' in row:
            chunks = row['chunks']
            count = (row['bytes'] + LINUX_CHUNK_BYTES - 1) // LINUX_CHUNK_BYTES
            if (not isinstance(chunks, list) or count < 2 or len(chunks) != count
                    or any(not isinstance(part, str) or re.fullmatch('[a-f0-9]{64}', part) is None for part in chunks)):
                raise ValueError('Invalid Linux update chunks.')
    if sum(row['bytes'] for row in files.values()) > MAX_TOTAL:
        raise ValueError('Update exceeds its total size limit.')
    return index


class GitHubRedirect(HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if (url.scheme != 'https' or url.netloc not in
                {'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}):
            raise ValueError('Unexpected Community Starter download redirect.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class DirectRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Unexpected Direct Starter download redirect.')


def direct_update_authority(root):
    group = root / 'group-invitation.json'
    saved = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'Tribes3DirectStarter/connection.json'
    with (group if group.exists() else saved).open('rb') as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError('Direct Starter invitation exceeds its size limit.')
    try:
        endpoint = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        name = group.name if group.exists() else saved.name
        raise ValueError(f'Invalid {name}. Restore the trusted Starter invitation.') from exc
    hostname, port = endpoint['hostname'], endpoint['https_port']
    if (not isinstance(hostname, str) or re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9.-]{0,251}[a-zA-Z0-9])?', hostname) is None
            or type(port) is not int or not 1 <= port <= 65535):
        raise ValueError('Invalid Direct Starter update endpoint.')
    return f'{hostname.lower()}:{port}'


def fetcher(*, channel=CHANNEL, ssl_context=None, root=None):
    headers = {'User-Agent': 'TRIBES3-Community-Starter-r12', 'Cache-Control': 'no-cache'}
    if channel in (DIRECT_CHANNEL, LINUX_CHANNEL):
        from direct_update_contract import ROUTE
        authority = direct_update_authority(root)
        base_url = 'https://' + authority + ROUTE
        headers['Host'] = authority
        redirect = DirectRedirect()
    else:
        base_url = UPDATE_CHANNELS[channel][0]
        redirect = GitHubRedirect()
    try:
        from starter_tls import StarterHTTPSHandler
    except ModuleNotFoundError:  # Older signed client trees cannot add managed files.
        StarterHTTPSHandler = HTTPSHandler
    opener = build_opener(redirect, StarterHTTPSHandler(context=ssl_context))
    deadline = time.monotonic() + (180 if channel == LINUX_CHANNEL else 20)

    def fetch(name, bound):
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError('The Community Starter update check timed out.')
        request = Request(base_url + name, headers=headers)
        timeout = 10 if channel == LINUX_CHANNEL else 4
        with opener.open(request, timeout=min(timeout, left)) as response:
            if response.status != 200:
                raise OSError('Update download did not complete.')
            raw = bytearray()
            while True:
                if time.monotonic() > deadline:
                    raise TimeoutError('The Community Starter update download timed out.')
                block = response.read(min(65536, bound + 1 - len(raw)))
                if not block:
                    return bytes(raw)
                raw.extend(block)
                if len(raw) > bound:
                    raise ValueError('Update download exceeds its declared size.')

    return fetch


def inside(root, name):
    path = root / name
    if path.resolve() != path or path.is_symlink():
        raise ValueError('Update path is redirected outside its package location.')
    return path


# FIX(starter-update-rename) #1154: Windows can briefly deny replacement of a prepared file.
# Depends on: the per-package startup lock and the same-directory temporary file remaining ours.
def _file_version(info, raw):
    return info.st_dev, info.st_ino, info.st_mtime_ns, sha(raw)


def _destination_snapshot(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Expected a regular Starter update file.')
    return _file_version(info, path.read_bytes())


def _owns_temp(temporary, created):
    try:
        return os.path.samestat(temporary.lstat(), created)
    except FileNotFoundError:
        return False


def _replace_file(temporary, created, path, raw):
    if sys.platform != 'win32':
        return os.replace(temporary, path)
    before = _destination_snapshot(path)
    for delay in (.05, .1, .2, None):
        try:
            return os.replace(temporary, path)
        except PermissionError as error:
            if delay is None or getattr(error, 'winerror', None) not in (5, 32):
                raise
            time.sleep(delay)
            if (not _owns_temp(temporary, created) or temporary.read_bytes() != raw
                    or _destination_snapshot(path) != before):
                raise


def atomic_write(path, raw):
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    created = None
    try:
        with temporary.open('xb') as stream:
            created = os.fstat(stream.fileno())
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        # Windows can finalize the modification time on close. Capture it before publishing the file.
        prepared = temporary.lstat()
        if not os.path.samestat(prepared, created):
            raise ValueError('Starter update temporary file changed before replacement.')
        _replace_file(temporary, created, path, raw)
        created = None
        return prepared
    finally:
        if created is not None and _owns_temp(temporary, created):
            temporary.unlink(missing_ok=True)


class StarterAlreadyOpen(RuntimeError):
    pass


@contextmanager
def startup_lock(root):
    import msvcrt

    state = inside(root, STATE_DIRECTORY)
    state.mkdir(exist_ok=True)
    with inside(state, 'instance.lock').open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise StarterAlreadyOpen('Community Starter is already open for this folder.') from exc
        yield state


def recover(root, state, *, channel=CHANNEL, written=None):
    pending = inside(state, 'pending')
    if not pending.exists():
        return False
    journal = json.loads(inside(pending, 'journal.json').read_bytes())
    files, revision = journal['files'], journal['revision']
    if (not files.keys() <= UPDATE_CHANNELS[channel][1] | {INVENTORY}
            or INVENTORY not in files or type(revision) is not int):
        raise ValueError('Invalid Starter update recovery journal.')
    originals = {name: inside(pending, name).read_bytes() for name in files}
    if any(sha(raw) != files[name] for name, raw in originals.items()):
        raise ValueError('The Starter update backup is incomplete.')
    for name, raw in originals.items():
        target = inside(root, name)
        # Immediate rollback must not undo a competing write or retry the failed destination.
        # On a later startup the journal still restores the complete backup as before.
        if written is not None and (name not in written or _destination_snapshot(target) != written[name]):
            continue
        atomic_write(target, raw)
    atomic_write(inside(state, 'rejected.json'), encoded(revision))
    retired = inside(state, 'recovered-' + uuid.uuid4().hex)
    os.replace(pending, retired)
    shutil.rmtree(retired, ignore_errors=True)
    return True


def accept(state):
    pending = inside(state, 'pending')
    previous = inside(state, 'previous')
    if previous.exists():
        shutil.rmtree(previous)
    os.replace(pending, previous)


def download_update_file(row, fetch):
    if 'chunks' not in row:
        return fetch(f"starter-file-{row['sha256']}.bin", row['bytes'])

    def download(pinned, length):
        raw = fetch(f'starter-file-{pinned}.bin', length)
        if (len(raw), sha(raw)) != (length, pinned):
            raise ValueError('Starter update file failed verification.')
        return raw

    sizes = [min(LINUX_CHUNK_BYTES, row['bytes'] - i * LINUX_CHUNK_BYTES)
             for i in range(len(row['chunks']))]
    with ThreadPoolExecutor(max_workers=4) as workers:
        return b''.join(workers.map(download, row['chunks'], sizes))


def prepare(root, state, *, channel=CHANNEL, fetch=None, verifier=verify):
    fetch = fetch or fetcher(channel=channel, root=root)
    inventory = inside(root, INVENTORY)
    original = inventory.read_bytes()
    try:
        manifest = json.loads(original)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f'Invalid {inventory.name}. Repair the Starter package before updating.') from exc
    linux = channel == LINUX_CHANNEL
    if (('direct_host_contract' in manifest) != (channel in (DIRECT_CHANNEL, LINUX_CHANNEL))
            or linux and manifest.get('linux_starter_update_channel') != LINUX_CHANNEL):
        raise ValueError('Update channel does not match this Starter package.')
    revision_key = 'linux_starter_update_revision' if linux else 'starter_update_revision'
    files_key = 'linux_starter_update_files' if linux else 'starter_update_files'
    revision = manifest.get(revision_key, 0)
    rejected = inside(state, 'rejected.json')
    index_name = INDEX
    if linux:
        from direct_update_contract import LINUX_INDEX
        index_name = LINUX_INDEX
    index = decode_index(fetch(index_name, MAX_INDEX), channel=channel, verifier=verifier)
    rejected_revision = 0
    if rejected.exists():
        try:
            rejected_revision = json.loads(rejected.read_bytes())
            if type(rejected_revision) is not int or rejected_revision < 0:
                raise ValueError('Invalid revision')
        except (ValueError, RecursionError):
            # Only repair this hint after authenticating the index. Never
            # skip checking the inventory, pending rollback or downloaded bytes.
            print(f'Invalid {rejected.name}. Rebuilding from the installed revision.')
            rejected_revision = revision
            atomic_write(rejected, encoded(revision))
    if index['revision'] <= max(revision, rejected_revision):
        return False
    rows = {row['path']: row for row in manifest['files']}
    frozen = {name for names in manifest['map_runtime'].values() for name in names}
    files = index['files']
    if not files.keys() <= rows.keys() or files.keys() & frozen:
        raise ValueError('Update does not match this Starter package.')
    if not set(manifest.get(files_key, [])) <= files.keys():
        raise ValueError('Update is missing files managed by a previous revision.')
    changes, originals = {}, {}
    for name, row in files.items():
        target = inside(root, name)
        previous = target.read_bytes()
        if (len(previous), sha(previous)) != (rows[name]['bytes'], rows[name]['sha256']):
            raise ValueError('Starter file differs from its inventory: ' + name)
        if (len(previous), sha(previous)) == (row['bytes'], row['sha256']):
            continue
        raw = download_update_file(row, fetch)
        if (len(raw), sha(raw)) != (row['bytes'], row['sha256']):
            raise ValueError('Starter update file failed verification: ' + name)
        if name.endswith(('.py', '.pyw')):
            compile(raw, name, 'exec')
        changes[name], originals[name] = raw, previous
        rows[name].update(bytes=row['bytes'], sha256=row['sha256'])
    manifest.update({revision_key: index['revision'], files_key: sorted(files)})
    changes[INVENTORY], originals[INVENTORY] = encoded(manifest), original
    stage = inside(state, 'staging-' + uuid.uuid4().hex)
    stage.mkdir()
    pending = inside(state, 'pending')
    try:
        for name, raw in originals.items():
            backup = stage / name
            backup.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(backup, raw)
        atomic_write(stage / 'journal.json', encoded({'revision': index['revision'],
                                                      'files': {name: sha(raw) for name, raw in originals.items()}}))
        os.replace(stage, pending)
        written = {}
        try:
            for name, raw in changes.items():
                target = inside(root, name)
                if target.read_bytes() != originals[name]:
                    raise ValueError('Starter files changed during update preparation.')
                prepared = atomic_write(target, raw)
                # Record our write before any fallible destination read, including the inventory swap.
                written[name] = _file_version(prepared, raw)
                if not os.path.samestat(prepared, target.lstat()):
                    raise ValueError('Starter file changed during replacement.')
        except BaseException:
            recover(root, state, channel=channel, written=written)
            raise
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
    return True


def run_startup(root, launch, *, channel=CHANNEL, ssl_context=None):
    """Update and launch under the same per-package lock."""
    with startup_lock(root) as state:
        return launch_updated(root, state, launch, channel=channel, ssl_context=ssl_context)


def launch_updated(root, state, launch, *, channel, ssl_context=None):
    """Run the update transaction while the caller holds its startup lock."""
    if recover(root, state, channel=channel):
        print('Restored the previous Starter after an interrupted update.')
    applied = False
    try:
        fetch = fetcher(channel=channel, ssl_context=ssl_context, root=root)
        applied = prepare(root, state, channel=channel, fetch=fetch)
    except Exception as exc:
        print('Starter update skipped:', exc)
        recover(root, state, channel=channel)

    try:
        result = launch(on_ready=(lambda: accept(state)) if applied else None)
    except BaseException as exc:
        if applied and recover(root, state, channel=channel):
            raise RuntimeError('The previous Starter was restored. Reopen Starter to continue.') from exc
        raise
    if applied:
        recover(root, state, channel=channel)
    return result
