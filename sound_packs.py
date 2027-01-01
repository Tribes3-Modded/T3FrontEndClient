"""Download the released sound packs a map asks for from the content store (T3BackEndServer#117).

Hosts can mirror verified packs outside the match bundle (T3BackEndServer#232). A Starter fetches them first
from the content store the server advertises (``contentStore``), reading its own channel's index:
``index/production.json`` for Stable and ``index/test.json`` for Beta (release_channel.py).

Packs belong to a source game, not to a map. A map that asks for ``sound_set="T2"`` makes the Starter fetch the
released ``T2-ENV`` and ``T2-MUS`` packs once per version; every other T2 map then reuses them. The files are
stored by SHA-256 under ``<workspace>/sound-packs/files``. A release manifest that passed verification gets a receipt
keyed by its own SHA-256, ``<workspace>/sound-packs/verified/<manifestSha256>.json``: there is one content store, so
a pack verified for Beta is the same pack Stable would use, and neither downloads it again. Each channel's index
still chooses the version; ``<workspace>/sound-packs/<channel>/<id>.json`` records that choice. (Starters before
this change kept only that per-channel file, written after verification; it still counts as a receipt.) Staging copies the cooked
files into the session's ``Topaz/Content`` and ``pack.json`` beside the session as ``sound-packs/<id>/pack.json``,
where the sound catalog finds it.

Nothing here may block a join: a missing, unreleased or failed pack uses retail T3 sounds for its category.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import stat
from tempfile import TemporaryDirectory
import threading
import time
import urllib.error
import urllib.request
import uuid

from verified_file_cache import digest

SOURCE_SETS = ('T1', 'T2', 'TV', 'TA')
PACK_TYPES = ('ENV', 'MUS')
ARCHIVE_CATALOG = 'sound-pack-catalog.json'
INDEX_CHANNELS = {'stable': 'production', 'test': 'test'}
AGENT = 'T3-Community-Starter/sound-packs'  # r2.dev refuses Python's default User-Agent
TIMEOUT = 15
BUSY_STATUSES = (429, 503)
BUSY_RETRIES = 4
WORKERS = 8
SYNC_SECONDS = 180  # a slow store stops here; what arrived stays cached for the next join
MAX_INDEX = 4 * 1024 * 1024
MAX_MANIFEST = 16 * 1024 * 1024
MAX_FILES = 20000
MAX_FILE = 256 * 1024 * 1024
MAX_PACK_BYTES = 2 * 1024 ** 3
MAX_PACK_JSON = 32 * 1024 * 1024
CHUNK = 128 * 1024
SHA = re.compile(r'[0-9a-f]{64}')
VERSION = re.compile(r'\d{4}\.\d{2}\.\d{2}\.\d{3}')
COOKED = ('.umap', '.uasset', '.uexp', '.ubulk', '.uptnl')
PART = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}')
RESERVED = re.compile(r'CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]', re.I)
ITEM_FIELDS = {'kind', 'id', 'version', 'manifest', 'manifestSha256', 'released', 'minHostVersion', 'minClientVersion'}
MANIFEST_FIELDS = {'format', 'kind', 'id', 'version', 'source_sha', 'created', 'total_bytes', 'files'}
# objectives.lua names the set as sound_set="T2" or ["sound_set"]="T2" (Map Tool drafts).
REQUESTED = re.compile(r'''(?:\[\s*["']sound_set["']\s*\]|\bsound_set)\s*=\s*["']([A-Z0-9]{2})["']''')


class SoundPackError(ValueError):
    pass


def index_channel(root):
    """The content index channel for this Starter: production for Stable (and unreleased builds), test for Beta."""
    from release_channel import current
    return INDEX_CHANNELS.get(current(root) or 'stable', 'production')


def requested_set(raw):
    """The source sound set a map's objectives ask for, or None (retail T3 sounds)."""
    text = raw.decode('utf-8', 'replace') if isinstance(raw, (bytes, bytearray)) else str(raw)
    found = {match for match in REQUESTED.findall(text)}
    if len(found) == 1 and (name := found.pop()) in SOURCE_SETS:
        return name
    return None


def pack_ids(sound_set):
    return [f'{sound_set}-{kind}' for kind in PACK_TYPES]


def _version_key(value):
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise SoundPackError(f'Invalid version {value!r}.')
    return tuple(int(part) for part in value.split('.'))


def archive_pack_versions(document):
    """Read the ZIP's inventory of offered pack versions, before checking the Store."""
    supported = {pack for sound_set in SOURCE_SETS for pack in pack_ids(sound_set)}
    if (not isinstance(document, dict) or set(document) != {'format', 'soundpacks'}
            or type(document['format']) is not int or document['format'] != 1
            or not isinstance(packs := document['soundpacks'], dict) or not packs
            or not packs.keys() <= supported):
        raise SoundPackError('The ZIP has an invalid sound pack catalog.')
    for version in packs.values():
        _version_key(version)
    return packs


def _safe_path(path):
    if not isinstance(path, str) or not 0 < len(path) <= 240 or '\\' in path:
        return False
    parts = path.split('/')
    return all(PART.fullmatch(part) and part not in ('.', '..') and not RESERVED.fullmatch(part.split('.')[0])
               for part in parts)


def select_items(index, channel, sound_set, *, client_version=None):
    """The released ENV/MUS pack items for one source set in this channel's index."""
    if sound_set not in SOURCE_SETS:
        raise SoundPackError(f'Unknown source sound set {sound_set!r}.')
    if (not isinstance(index, dict) or set(index) != {'format', 'channel', 'updated', 'items'}
            or index['format'] != 1 or index['channel'] != channel or not isinstance(index['items'], list)):
        raise SoundPackError('Invalid content index.')
    wanted = set(pack_ids(sound_set))
    selected = {}
    for item in index['items']:
        if not isinstance(item, dict) or item.get('kind') != 'soundpack' or item.get('id') not in wanted:
            continue  # other kinds are the hosts' business
        if (set(item) != ITEM_FIELDS or type(item['released']) is not bool
                or not isinstance(item['manifestSha256'], str) or not SHA.fullmatch(item['manifestSha256'])
                or not _safe_path(item['manifest'])
                or not item['manifest'].endswith(f'soundpacks/{item["id"]}/{item["version"]}.json')):
            raise SoundPackError(f'Invalid sound pack index item {item.get("id")!r}.')
        _version_key(item['version'])
        if item['id'] in selected:
            raise SoundPackError(f'Duplicate sound pack index item {item["id"]}.')
        if not item['released']:
            continue
        gate = item['minClientVersion']
        if gate is not None and (client_version is None or _version_key(client_version) < _version_key(gate)):
            continue
        selected[item['id']] = item
    return [selected[name] for name in pack_ids(sound_set) if name in selected]


def manifest_rows(manifest, item):
    """pack.json and the cooked files of one verified release manifest, keyed by path."""
    pack_id = item['id']
    sound_set, pack_type = pack_id.split('-', 1)
    prefix = f'content/Community/SoundPacks/{sound_set}/{pack_type}/'
    if (not isinstance(manifest, dict) or set(manifest) != MANIFEST_FIELDS or manifest['format'] != 1
            or (manifest['kind'], manifest['id'], manifest['version']) != ('soundpack', pack_id, item['version'])
            or not isinstance(manifest['files'], list) or not 0 < len(manifest['files']) <= MAX_FILES
            or type(manifest['total_bytes']) is not int):
        raise SoundPackError(f'{pack_id}: invalid release manifest.')
    rows, seen, total = {}, set(), 0
    for row in manifest['files']:
        if (not isinstance(row, dict) or set(row) != {'path', 'bytes', 'sha256'} or not _safe_path(row['path'])
                or type(row['bytes']) is not int or not 0 <= row['bytes'] <= MAX_FILE
                or not isinstance(row['sha256'], str) or not SHA.fullmatch(row['sha256'])
                or row['path'].casefold() in seen):
            raise SoundPackError(f'{pack_id}: invalid release manifest file entry.')
        path = row['path']
        if path != 'pack.json' and not (path.startswith(prefix) and path.endswith(COOKED)):
            raise SoundPackError(f'{pack_id}: {path} is not part of this sound pack.')
        if path == 'pack.json' and not 0 < row['bytes'] <= MAX_PACK_JSON:
            raise SoundPackError(f'{pack_id}: pack.json has an invalid size.')
        seen.add(path.casefold())
        total += row['bytes']
        rows[path] = row
    if total != manifest['total_bytes'] or total > MAX_PACK_BYTES:
        raise SoundPackError(f'{pack_id}: release manifest total does not match its files.')
    if 'pack.json' not in rows or len(rows) < 2:
        raise SoundPackError(f'{pack_id}: a sound pack needs pack.json and cooked files.')
    return rows


def _check_pack_json(raw, pack_id):
    sound_set, pack_type = pack_id.split('-', 1)
    try:
        document = json.loads(raw)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise SoundPackError(f'{pack_id}: pack.json is not valid JSON.') from exc
    if (not isinstance(document, dict) or document.get('kind') != 'pack' or document.get('set') != sound_set
            or document.get('pack') != pack_id or document.get('pack_type') != pack_type):
        raise SoundPackError(f'{pack_id}: pack.json names a different pack.')


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def default_opener():
    from store_address import fallback_open
    return fallback_open(urllib.request.build_opener(_NoRedirect).open)  # custom domain, then r2.dev (#277)


class SoundPackCache:
    """Verified sound pack files, receipts keyed by manifest SHA-256 and each channel's selection."""

    def __init__(self, workspace, channel):
        if channel not in INDEX_CHANNELS.values():
            raise SoundPackError(f'Unknown content channel {channel!r}.')
        self.root = Path(workspace) / 'sound-packs'
        self.channel = channel
        for path in (self.root, self.root / 'files', self.root / 'manifests', self.root / 'verified',
                     *(self.root / name for name in INDEX_CHANNELS.values())):
            if path.is_symlink() or path.is_junction():
                raise SoundPackError('The sound pack cache must be a private workspace directory.')

    def file(self, sha):
        if not SHA.fullmatch(sha):
            raise SoundPackError('Invalid file hash.')
        return self.root / 'files' / (sha + '.asset')

    def _manifest_path(self, sha):
        return self.root / 'manifests' / (sha + '.json')

    def _verified_path(self, sha):
        if not SHA.fullmatch(sha):
            raise SoundPackError('Invalid manifest hash.')
        return self.root / 'verified' / (sha + '.json')

    def _selection_path(self, pack_id, channel=None):
        return self.root / (channel or self.channel) / (pack_id + '.json')

    @staticmethod
    def _record(path, pack_id):
        """A {id, version, manifestSha256} record for this pack, or None."""
        try:
            raw = path.read_bytes()
            record = json.loads(raw) if len(raw) <= 4096 else None
        except (OSError, ValueError, RecursionError):
            return None
        if (not isinstance(record, dict) or set(record) != {'id', 'version', 'manifestSha256'}
                or record['id'] != pack_id or not isinstance(record['manifestSha256'], str)
                or not SHA.fullmatch(record['manifestSha256']) or not isinstance(record['version'], str)
                or not VERSION.fullmatch(record['version'])):
            return None
        return record

    def selection(self, pack_id):
        """The manifest this channel last selected for the pack, or None."""
        return self._record(self._selection_path(pack_id), pack_id)

    def verified(self, pack_id, sha):
        """(receipt, rows) of a verified release manifest, whichever channel verified it, else None."""
        record = self._record(self._verified_path(sha), pack_id)
        if record is not None and record['manifestSha256'] != sha:
            record = None
        if record is None:
            # Starters before receipts were keyed by manifest (Dec 2) wrote one per channel, after the same
            # verification. Honour it and move it to the shared receipt, with no new download.
            for channel in INDEX_CHANNELS.values():
                legacy = self._record(self._selection_path(pack_id, channel), pack_id)
                if legacy is not None and legacy['manifestSha256'] == sha:
                    record = legacy
                    try:
                        self._write_record(self._verified_path(sha), legacy)
                    except OSError:
                        pass
                    break
        if record is None:
            return None
        try:
            manifest_raw = self._manifest_path(sha).read_bytes()
            if len(manifest_raw) > MAX_MANIFEST or hashlib.sha256(manifest_raw).hexdigest() != sha:
                return None
            item = {'id': pack_id, 'version': record['version']}
            return record, manifest_rows(json.loads(manifest_raw), item)
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return None

    # FIX(sound-pack-no-rehash) #1120: a full check hashes a pack file through the process digest cache, so a file
    # whose identity is unchanged since it was hashed (and wasn't written within its clock tick) isn't read again.
    # Before, every TA map download and join read all TA-ENV and TA-MUS files (about 4,500). A changed, replaced
    # or missing file still fails the check and is downloaded again. Client preparation also gets the cache's
    # 24-hour receipts there (enable_bulk_receipts).
    # Depends on: verified_file_cache.digest keeping a hash only while the file's identity is the same and the file
    # isn't racy (#1348); __init__ refusing a linked cache folder, and lstat a linked file.
    @staticmethod
    def _matches(path, row, *, full=True):
        try:
            info = os.lstat(path)
            if not stat.S_ISREG(info.st_mode) or info.st_size != row['bytes']:
                return False
            if not full:
                return True
            return digest(path, resolved=True) == row['sha256']
        except (OSError, ValueError):
            return False

    def receipt(self, pack_id):
        """(receipt, rows) of the verified manifest this channel selected, else None."""
        selected = self.selection(pack_id)
        return None if selected is None else self.verified(pack_id, selected['manifestSha256'])

    def installed(self, pack_id, *, full=False, manifest_sha=None):
        """The rows of one complete installed pack, each with its cached file, or None.

        Without ``manifest_sha`` it is the channel's selected version; with it, that exact verified manifest.
        """
        found = self.receipt(pack_id) if manifest_sha is None else self.verified(pack_id, manifest_sha)
        if found is None:
            return None
        receipt, rows = found
        result = []
        for path, row in rows.items():
            source = self.file(row['sha256'])
            if not self._matches(source, row, full=full):
                return None
            result.append((row, source))
        return receipt, result

    def staged_rows(self, sound_sets=SOURCE_SETS):
        """Every complete installed pack of these sets: {pack id: (version, [(row, cached file)])}."""
        packs = {}
        for sound_set in sound_sets:
            for pack_id in pack_ids(sound_set):
                if found := self.installed(pack_id, full=True):
                    packs[pack_id] = (found[0]['version'], found[1])
        return packs

    def store_manifest(self, sha, raw):
        _atomic_write(self._manifest_path(sha), raw)

    @staticmethod
    def _write_record(path, item):
        raw = json.dumps({'id': item['id'], 'version': item['version'], 'manifestSha256': item['manifestSha256']},
                         sort_keys=True).encode('utf-8')
        _atomic_write(path, raw)

    def store_receipt(self, item):
        """Mark a release manifest verified (for every channel) and select it for this one."""
        self._write_record(self._verified_path(item['manifestSha256']), item)
        self.select(item)

    def select(self, item):
        self._write_record(self._selection_path(item['id']), item)

    def unselect(self, pack_id):
        """Forget this channel's selection: the pack is no longer staged. Its verified files stay in the cache."""
        self._selection_path(pack_id).unlink(missing_ok=True)


def _sha256_file(path):
    checksum = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            checksum.update(chunk)
    return checksum.hexdigest()


def _atomic_write(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())  # A crash must leave the old record or the new one, never zeros (#427).
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _retry_after(value):
    try:
        return min(10, max(1, int(str(value).strip())))
    except (TypeError, ValueError):
        return None


class SoundPackSync:
    """Fetch one source set's released packs from the content store, once per version."""

    def __init__(self, store, cache, *, opener=None, cancelled=None, client_version=None,
                 workers=WORKERS, budget=SYNC_SECONDS, clock=time.monotonic, disk_reserve=None, emit=print,
                 host_open=None):
        self.host_open = host_open
        self.host_only = False
        base, prefix = store
        self.base = f'{base}/{prefix.strip("/") + "/" if prefix else ""}'
        self.cache = cache
        self.open = opener or default_opener()
        self.cancelled = cancelled or threading.Event()
        self.client_version = client_version
        self.workers = workers
        self.deadline = None
        self.budget = budget
        self.clock = clock
        self.disk_reserve = disk_reserve
        self.emit = emit

    def _check(self):
        if self.cancelled.is_set():
            raise SoundPackError('Sound pack download cancelled.')
        if self.deadline is not None and self.clock() > self.deadline:
            raise SoundPackError('Sound pack download ran out of time; it continues on the next join.')

    @contextmanager
    def _response(self, key, digest):
        self._check()
        response = None
        if not self.host_only:
            request = urllib.request.Request(self.base + key, headers={'User-Agent': AGENT})
            for attempt in range(BUSY_RETRIES + 1):
                self._check()
                try:
                    response = self.open(request, timeout=TIMEOUT)
                    break
                except urllib.error.HTTPError as error:
                    error.close()
                    if error.code not in BUSY_STATUSES or attempt == BUSY_RETRIES:
                        if self.host_open is None:
                            raise SoundPackError(f'The content store answered {error.code} for {key}.') from error
                        break
                    delay = _retry_after(error.headers.get('Retry-After') if error.headers else None)
                    self.cancelled.wait(delay if delay is not None else attempt + 1)
                except (OSError, HTTPException):
                    if self.host_open is None:
                        raise
                    break
        if response is not None:
            with response:
                yield response
            return
        self._check()
        # Only an unavailable index delegates selection to the connected host.
        # An available store index pins every fallback request by digest.
        if digest is None:
            self.host_only = True
        with self.host_open(self.cache.channel, digest or 'index.json', self._check) as response:
            yield response

    def _get(self, key, limit, sha=None):
        with self._response(key, sha) as response:
            if response.status != 200:
                raise SoundPackError(f'The content store returned an unexpected answer for {key}.')
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise SoundPackError(f'{key} exceeds its size limit.')
            return raw

    def _document(self, key, limit, sha=None):
        raw = self._get(key, limit, sha)
        if sha is not None and hashlib.sha256(raw).hexdigest() != sha:
            raise SoundPackError(f'{key} failed SHA-256 verification.')
        try:
            return raw, json.loads(raw)
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise SoundPackError(f'{key} is not valid JSON.') from exc

    def _download(self, row):
        output = self.cache.file(row['sha256'])
        if self.cache._matches(output, row):
            return False
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(output.name + '.' + uuid.uuid4().hex + '.tmp')
        checksum = hashlib.sha256()
        try:
            with self._response('files/' + row['sha256'], row['sha256']) as response, temporary.open('xb') as stream:
                if response.status != 200 or response.length not in (None, row['bytes']):
                    raise SoundPackError('The content store returned an unexpected pack file.')
                remaining = row['bytes']
                while chunk := response.read(min(CHUNK, remaining + 1)):
                    self._check()
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise SoundPackError('A pack file exceeded its declared size.')
                    stream.write(chunk)
                    checksum.update(chunk)
            if remaining or checksum.hexdigest() != row['sha256']:
                raise SoundPackError('A pack file failed SHA-256 verification.')
            os.replace(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
        return True

    def sync(self, sound_set):
        """Install this set's released packs; returns {pack id: version} of the packs now installed."""
        self.host_only = False
        self.deadline = self.clock() + self.budget
        channel = self.cache.channel
        _, index = self._document(f'index/{channel}.json', MAX_INDEX)
        items = select_items(index, channel, sound_set, client_version=self.client_version)
        # FIX(sound-pack-withdrawn-not-staged) T3BackEndServer#1424: a pack the channel's index no longer offers to this
        # Starter (unlisted, unreleased or needing a newer Starter) loses its selection, so a copy already in the cache
        # is not placed for the next join. Taking a pack off the index then reaches Starters that already have it.
        # Depends on: SoundPackCache.installed reading only the channel's selection; stage_rows staging installed packs;
        # this running only after the index was read (a failed read raises before it).
        offered = {item['id'] for item in items}
        for pack_id in pack_ids(sound_set):
            if pack_id not in offered and self.cache.selection(pack_id) is not None:
                self.cache.unselect(pack_id)
                self.emit(f'SOUND_PACK_WITHDRAWN|id={pack_id}|channel={channel}')
        installed = {}
        first_error = None
        for item in items:
            try:
                self._check()
                self._sync_pack(item)
            except (SoundPackError, OSError, HTTPException) as exc:
                if self.cancelled.is_set():
                    raise
                if first_error is None:
                    first_error = exc
                self.emit(f'SOUND_PACK_UNAVAILABLE|id={item["id"]}|channel={channel}|reason={exc}')
            else:
                installed[item['id']] = item['version']
        if not installed and first_error is not None:
            raise first_error
        return installed

    def import_archive(self, offered, import_asset, result):
        """Use the channel's released manifests to verify locally supplied payloads."""
        channel = self.cache.channel
        _, index = self._document(f'index/{channel}.json', MAX_INDEX)
        source_sets = {pack.split('-', 1)[0] for pack in offered}
        released = {item['id']: item for sound_set in source_sets for item in
                    select_items(index, channel, sound_set, client_version=self.client_version)}
        for pack_id, version in offered.items():
            self._check()
            installed = self.cache.installed(pack_id, full=True)
            item = released.get(pack_id)
            # Damaged assets invalidate the installation, but do not erase the channel's selection.
            selected = installed[0] if installed else self.cache.selection(pack_id)
            if selected and _version_key(selected['version']) > _version_key(version):
                if installed:
                    result['skipped'].append(f"{pack_id} {selected['version']}")
                else:
                    result['rejected'].append(
                        f"{pack_id} {version}: The newer selection {selected['version']} needs repair. "
                        "Use a matching ZIP or sync from the store.")
            elif (installed and item is not None and installed[0]['manifestSha256'] == item['manifestSha256']
                  and installed[0]['version'] == version):
                result['skipped'].append(f"{pack_id} {installed[0]['version']}")
            elif item is None or item['version'] != version:
                result['rejected'].append(f'{pack_id} {version}: This version is not listed for the current channel.')
            else:
                try:
                    self._sync_pack(item, import_asset=import_asset)
                except (SoundPackError, OSError, HTTPException) as exc:
                    self._check()
                    result['rejected'].append(f'{pack_id} {version}: {exc}')
                else:
                    result['installed'].append(f'{pack_id} {version}')

    def _stage_archive_assets(self, missing, descriptor, pack_id, import_asset):
        self.cache.root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='.zip-import-', dir=self.cache.root) as folder:
            staged = {}
            for row in missing:
                self._check()
                path = Path(folder) / row['sha256']
                if not import_asset(row, path, check=self._check):
                    raise SoundPackError('A required sound file is missing from the ZIP or failed verification.')
                staged[row['sha256']] = path
            with staged.get(descriptor, self.cache.file(descriptor)).open('rb') as stream:
                _check_pack_json(stream.read(MAX_PACK_JSON + 1), pack_id)
            self._check()
            for sha, path in staged.items():
                target = self.cache.file(sha)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(path, target)
        return len(missing)

    def _sync_pack(self, item, *, import_asset=None):
        channel = self.cache.channel
        # An exact manifest verified by any channel is reused as it is.
        current = self.cache.installed(item['id'], full=True, manifest_sha=item['manifestSha256'])
        if current is not None:
            selected = self.cache.selection(item['id'])
            if selected is None or selected['manifestSha256'] != item['manifestSha256']:
                self.cache.select(item)
                self.emit(f'SOUND_PACK_REUSED|id={item["id"]}|version={item["version"]}|channel={channel}')
            return
        raw, manifest = self._document(item['manifest'], MAX_MANIFEST, item['manifestSha256'])
        rows = manifest_rows(manifest, item)
        unique = {row['sha256']: row for row in rows.values()}
        missing = [row for row in unique.values() if not self.cache._matches(self.cache.file(row['sha256']), row)]
        if self.disk_reserve is not None and missing:
            free = shutil.disk_usage(self.cache.root.parent).free
            if free < self.disk_reserve + sum(row['bytes'] for row in missing):
                raise SoundPackError('Not enough free space on the game workspace drive for sound packs.')
        descriptor = rows['pack.json']['sha256']
        if import_asset is not None:
            fetched = self._stage_archive_assets(missing, descriptor, item['id'], import_asset)
        else:
            with ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix='sound-pack') as pool:
                fetched = sum(pool.map(self._download, missing))
            self._check()
            with self.cache.file(descriptor).open('rb') as stream:
                _check_pack_json(stream.read(MAX_PACK_JSON + 1), item['id'])
        self.cache.store_manifest(item['manifestSha256'], raw)
        self.cache.store_receipt(item)
        source = 'downloaded' if import_asset is None else 'imported'
        self.emit(f'SOUND_PACK_INSTALLED|id={item["id"]}|version={item["version"]}|channel={channel}'
                  f'|{source}={fetched}|files={len(unique)}')


def stage_rows(cache, sound_sets=SOURCE_SETS, *, bundled=()):
    """Rows for client preparation: cooked files under content/ and each pack.json as sound-packs/<id>/pack.json.

    A pack the client package already bundles (``bundled`` holds its paths) keeps the bundled copy.
    """
    result, versions = [], {}
    for pack_id, (version, rows) in cache.staged_rows(sound_sets).items():
        descriptor = f'sound-packs/{pack_id}/pack.json'
        if descriptor in bundled:
            continue
        for row, source in rows:
            name = descriptor if row['path'] == 'pack.json' else row['path']
            result.append(({'path': name, 'bytes': row['bytes'], 'sha256': row['sha256']}, source))
        versions[pack_id] = version
    return result, versions
