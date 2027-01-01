"""Fetch and stage immutable cooked-map revisions without changing the client ZIP's files."""
import gzip
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from functools import partial
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import ssl
import stat
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import zlib
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from bulk_asset_cache import DISK_RESERVE_BYTES
from client_preparation import _try_lock
from community_transport import CommunityError, PinnedHTTPSConnection
from map_sync_contract import (CATALOG_ROUTE, CATALOG_VERSION, CHUNK, FILE_ROUTE, MANIFEST_ROUTE, MAX_MANIFEST, SHA, VERSION,
                               MAP_ARCHIVE_ASSETS, MAP_ARCHIVE_NAME, MAP_FILE_CHANGED, MAP_FILE_CHANGED_MESSAGE,
                               OBJECTIVES_HEADER,
                               SESSION_CORE, SESSION_INDEX, SESSION_MAP, SESSION_SHARED, SESSION_VERSION,
                               COOKED_PATH, MAP_STORE_CATALOG, STORE_MAP_VERSION, map_store_catalog,
                               cooked_rows, encode, map_catalog, map_groups, map_objective_rows,
                               minimap_payload, optional_rows, session_index, sha256_bytes, sounds_row, valid_sha,
                               content_store_address)
from community_maps import BY_ID, MAX_MAPS, declared_definitions, valid_id
from store_address import fallback_open
from verified_file_cache import MAX_MERGED_HOST_FILES, digest
try:
    import store_transfer
except ImportError:  # A Starter self-update can't deliver new files to older Starters: keep plain downloads.
    store_transfer = None


NOT_MODIFIED = object()
HOST_DOWNLOAD_WAIT = 'Waiting for a map download slot…'
MAP_IMPORT_CANCELLED = 'Map import cancelled.'
MAP_IMPORT_PAUSED = 'Map import paused for a match join.'
MAP_ZIP_PARTIAL = '{missing:,} of {total:,} files are not in the ZIP. They download when you join it.'
KEPT_ASSET_NS = 30 * 24 * 60 * 60 * 10**9  # files a ZIP import keeps for a later join (#1110)
MAP_CACHE_LIMIT = 16 * 1024**3
MAP_CACHE_FREE_TARGET = 2 * DISK_RESERVE_BYTES
DOWNLOAD_WORKERS = 6  # map files fetched at once from the store or the host (T3BackEndServer#277)
INCOMPLETE_DOWNLOAD_GRACE_NS = 24 * 60 * 60 * 10**9
CACHE_CLEANUP_ERRORS = (OSError, ValueError, KeyError, TypeError, sqlite3.Error)
# FIX(map-ledger-batches) #1053: downloaded files go into the cache ledger in batches, not one disk flush per file.
# Depends on: _flush_store_assets before every ledger read (_touch_store_revision, cleanup) and at the end of each
# map's file placement; a file missing from the ledger after a crash is only left untracked, never deleted.
LEDGER_BATCH = 500
PART_SUFFIX = '.part'  # <sha>.asset.part: a Store download in progress, continued after a restart (#1052)
COMPRESSED_PART_SUFFIX = '.gz.part'
PROGRESS_LOG_SECONDS = 10  # a MAP_PROGRESS line this often while a map's files arrive (#1052)
STALL_NOTICE_SECONDS = 15  # with no map data for this long, the Starter says so
FILE_PROGRESS = ('Syncing map files', 'Downloading map updates', 'No map data')
CLEANUP_FAILURES = CACHE_CLEANUP_ERRORS + (CommunityError,)


def bounded_read(stream):
    raw = stream.read(MAX_MANIFEST + 1)
    if len(raw) > MAX_MANIFEST:
        raise ValueError('Map inventory exceeds its size limit.')
    return raw


def cache_path(workspace, name, *, session=False):
    root = Path(workspace) / ('session-map-downloads' if session else 'map-downloads')
    path = root / name
    if path.resolve() != path or path.is_symlink() or root.is_symlink() or root.is_junction():
        raise ValueError('Map download cache must be a private workspace directory.')
    return path


# FIX(map-cache-one-listing) #1053: a map's files are looked up in one listing of the cache folder; only files that
# are there are opened, and each of those still gets its size and SHA-256 check.
# Depends on: the Linux Starter running in Proton, where a lookup of a missing name may read the whole folder to
# look for another spelling; the join and ZIP import paths holding the workspace cache lock while a map is checked
# (refresh() of the shared files holds only self.lock: an overlapping write there is the same verified file).
def folder_names(folder):
    """The names in a cache folder, read once; empty when the folder isn't there yet."""
    try:
        with os.scandir(folder) as entries:
            return frozenset(entry.name for entry in entries)
    except FileNotFoundError:
        return frozenset()



# FIX(menu-keeps-played-maps) T3FrontEndClient#1121: the game files of every installed map version, so a menu start keeps
# the prepared files of maps played before instead of linking them all again on the next join.
# Depends on: cached map manifests named <sha256 of their bytes>.json beside their <sha>.asset files, and their
# 'files' rows naming content/<path> (cooked_rows); client_preparation mapping content/ to Topaz/Content/.
def installed_map_files(workspace):
    """[(map id, manifest time ns, {game-relative path: sha256})]: one row per cached single-map version whose files
    are all still in the cache.

    An unreadable manifest, or one naming several maps, counts as not installed: its files are then prepared again,
    never kept unchecked."""
    result = []
    for session in (True, False):
        try:
            folder = cache_path(workspace, 'x', session=session).parent
        except ValueError:
            continue
        names = folder_names(folder)
        for name in names:
            stem = name[:-len('.json')]
            if not name.endswith('.json') or not valid_sha(stem):
                continue
            try:
                with (folder / name).open('rb') as stream:
                    raw = bounded_read(stream)
                    written = os.fstat(stream.fileno()).st_mtime_ns
                if hashlib.sha256(raw).hexdigest() != stem:
                    continue
                doc = json.loads(raw)
                map_id, = doc['maps']
                rows = cooked_rows(doc['files']) if doc['files'] else {}
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                continue
            if all(row['sha256'] + '.asset' in names for row in rows.values()):
                result.append((map_id, written, {'Topaz/Content/' + path[len('content/'):]: row['sha256']
                                                 for path, row in rows.items()}))
    return result

class ImportPaused(CommunityError):
    """A join asked for the map lock: the ZIP import lets it go first and then takes the same map again (#1110)."""


def cached_asset_identity(info):
    # Require the same file that the store download installed, even if the
    # player later places another file at that hash-addressed destination.
    return f'{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}'


def session_manifest_assets(root):
    revisions = {}
    for path in root.glob('*.json'):
        if not valid_sha(path.stem):
            continue
        if path.resolve() != path or not path.is_file():
            raise ValueError('Unsafe map cache manifest.')
        with path.open('rb') as stream:
            raw = bounded_read(stream)
        if sha256_bytes(raw) != path.stem:
            raise ValueError('A cached map manifest changed.')
        doc = json.loads(raw)
        map_id, = doc['maps']
        if doc['format'] != SESSION_VERSION or not valid_id(map_id):
            raise ValueError('Invalid session map manifest.')
        assets = {row['sha256'] for row in doc['files'] + doc['objectives'] + optional_rows(map_id, doc)}
        if not all(valid_sha(sha) for sha in assets):
            raise ValueError('Invalid cached map asset.')
        revisions[path.stem] = map_id, assets
    return revisions


def overlay(package, remote):
    return overlay_with_runtime(package, remote)[:4]


def overlay_with_runtime(package, remote):
    """Include the verified per-map runtime for builders that write a new package manifest."""
    if not isinstance(remote, dict) or type(remote.get('format')) is not int:
        raise ValueError('Unsupported map download inventory.')
    version = remote['format']
    fields = {'format', 'maps', 'files', 'shared_content'}
    if version in (CATALOG_VERSION, SESSION_VERSION):
        fields.update(('community_maps', 'map_definitions'))
        if version == SESSION_VERSION:
            fields.add('runtime')
            fields.update(key for key in ('minimap', 'sounds') if key in remote)
        if 'objectives' in remote:
            fields.add('objectives')
    if version not in (VERSION, CATALOG_VERSION, SESSION_VERSION) or set(remote) != fields:
        raise ValueError('Unsupported map download inventory.')
    if version == SESSION_VERSION and (not isinstance(remote['maps'], dict) or len(remote['maps']) != 1):
        raise ValueError('The session map inventory must describe a single map.')
    rows = {} if version == SESSION_VERSION and remote['files'] == [] else cooked_rows(remote['files'])
    bundled = [row for row in package['files'] if row['path'].startswith('content/')]
    local_files = {(row['sha256'], row['bytes']): row['path'] for row in bundled}
    local_paths = {row['path']: row for row in bundled}
    effective = dict(package, shared_content=remote['shared_content'],
                     files=[row for row in package['files'] if not row['path'].startswith('content/')] + list(rows.values()))
    custom = {}
    if version in (CATALOG_VERSION, SESSION_VERSION):
        custom = remote['map_definitions']
        effective.update(community_maps=remote['community_maps'], map_definitions=custom)
        selected = declared_definitions(effective)
        # FIX(portable-map-runtime-owner) #746: a portable replacement cannot inherit an old built-in's Lua.
        # Depends on: explicit package definitions own their runtime. A session supplies its own list below.
        portable = package.get('map_definitions', {})
        effective['map_runtime'] = {name: [] if name in custom and name not in portable
                                    else package['map_runtime'].get(name, []) for name in selected}
        if version == SESSION_VERSION:
            runtime = remote['runtime']
            local = {row['path'] for row in effective['files'] if row['path'].startswith('lua/')}
            if (len(selected) != 1 or not isinstance(runtime, list)
                    or any(not isinstance(path, str) or path not in local for path in runtime)
                    or len(set(runtime)) != len(runtime)):
                raise ValueError('This map requires a newer Starter runtime.')
            effective['map_runtime'] = {next(iter(selected)):runtime}
        elif any(name not in package['map_runtime'] and name in BY_ID and name not in custom for name in selected):
            raise ValueError('Server maps require a newer Starter or matching base game.')
    catalog = map_catalog(effective)
    if catalog != remote['maps']:
        raise ValueError('Server maps require a newer Starter or matching base game.')
    sources = {name: name if local_paths.get(name) == row else local_files.get((row['sha256'], row['bytes']))
               for name, row in rows.items()}
    if 'objectives' in fields:
        authored = map_objective_rows(remote['objectives'], selected)
        rows.update(authored)
        # Authored inputs are staged by the host hash for the selected session.
        sources.update(dict.fromkeys(authored))
    for row in optional_rows(next(iter(catalog)), {key: remote[key] for key in ('minimap', 'sounds') if key in fields}):
        rows[row['path']] = row
        sources[row['path']] = None
    return rows, sources, catalog, custom, effective['map_runtime']


# FIX(map-sounds-delivery) #657 sounds.json is optional like the minimap picture: a failed download keeps the map.
# Depends on: the host offering 'sounds' only to a Starter that sends the sounds header.
def optional_paths(raw):
    """The paths of a cached session manifest's optional files (minimap picture, map sounds)."""
    doc = json.loads(raw)
    return frozenset(row['path'] for row in optional_rows(next(iter(doc['maps'])), doc))


def load_overlay(workspace, revision, package, *, with_minimap=False):
    if not SHA.fullmatch(revision):
        raise ValueError('Invalid map revision.')
    session_path = cache_path(workspace, revision + '.json', session=True)
    # Legacy revisions still work for old hosts and existing prepared sessions.
    session = session_path.exists()
    path = session_path if session else cache_path(workspace, revision + '.json')
    with path.open('rb') as stream:
        raw = bounded_read(stream)
    if hashlib.sha256(raw).hexdigest() != revision:
        raise ValueError('The cached map revision changed. Reopen Starter to refresh it.')
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or session != (manifest.get('format') == SESSION_VERSION):
        raise ValueError('Cached map manifest does not match its storage format.')
    rows, sources, catalog, custom = overlay(package, manifest)
    result = ([(row, sources[name], cache_path(workspace, row['sha256'] + '.asset', session=session)
               if sources[name] is None else None)
               for name, row in rows.items()], catalog, custom, 'objectives' in manifest)
    return (*result, manifest.get('minimap')) if with_minimap else result


def has_session_revision(workspace, revision):
    return isinstance(revision, str) and valid_sha(revision) and cache_path(
        workspace, revision + '.json', session=True).is_file()


@contextmanager
def shared_map_zip(package):
    folders = [package]
    if package.name.casefold() == 'client files':
        folders.append(package.parent)
    for folder in folders:
        path = folder / MAP_ARCHIVE_NAME
        if not path.is_file() or path.is_symlink():
            continue
        try:
            archive = ZipFile(path)
        except (OSError, BadZipFile, UnicodeError):
            continue
        with archive:
            if len(archive.infolist()) <= MAX_MERGED_HOST_FILES + 2:
                yield archive
                return
    yield None


BUSY_STATUSES = (429, 503)
MAX_RETRY_AFTER = 10
HOST_BUSY_RETRIES = 30
# The host's content store (T3BackEndServer#202) is tried first for each file. After this many
# misses in a row (a map the store doesn't hold, or the store is down), files come only from the
# host until the next server connection.
STORE_MISSES = 3
STORE_BUSY_RETRIES = 4  # 429/503 from the store are waited out, not counted as misses
# A slow store is not a down store (T3FrontEndClient#244): a timeout or dropped connection is
# retried and the file resumes where it stopped. Only this many tries in a row that receive
# nothing count as a miss; any progress starts the count again.
STORE_STALL_RETRIES = 6
STORE_TIMEOUT = 30
# The content store holds most files but not always every one a server lists. A 404 for one file
# fetches just that file from the host; once a file has come from the store this connection, 404s
# never turn the store off (Discord, Dec 10: 138 missing textures sent 1.6 GB to the host).
STORE_ABSENT = 404
# A host download that cannot connect, stalls or is cut off is retried; only this many failures in a
# row for one file end the map update, with a message that says the server could not be reached.
HOST_STALL_RETRIES = 6
# Players see only the Starter's name; the interpreter path goes to the log for support.
HOST_UNREACHABLE = ('The game server did not answer a map download ({}). If a security app is blocking '
                    'Phoenix Rising Starter, allow it, then join again.')
STORE_AGENT = 'T3-Community-Starter/map-store'
# Large files are asked for as a compressed copy first (files/<sha256>.gz, T3BackEndServer#279). Older
# releases have none, so after this many misses with no hit the Starter stops asking until it reconnects.
COMPRESSED_GIVE_UP = 8


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A store answer is the file or nothing; never follow it anywhere else (or to plain HTTP)."""

    def redirect_request(self, *args, **kwargs):
        return None


def store_interrupted(error):
    """True when a store request was slow or cut off (retry it), not refused or missing (a miss)."""
    if isinstance(error, urllib.error.HTTPError):
        return False
    if isinstance(error, urllib.error.URLError):
        return isinstance(error.reason, BaseException) and store_interrupted(error.reason)
    return isinstance(error, (TimeoutError, ConnectionResetError, ConnectionAbortedError, BrokenPipeError,
                              http.client.IncompleteRead, http.client.RemoteDisconnected))


def host_interrupted(error):
    """True when a host file request could not connect or was slow or cut off (retry it)."""
    if isinstance(error, ssl.SSLError):
        return isinstance(error, ssl.SSLEOFError) or 'timed out' in str(error)
    return isinstance(error, (TimeoutError, ConnectionError, EOFError, http.client.IncompleteRead,
                              http.client.RemoteDisconnected))


def store_opener():
    from community_transport import starter_https_handler
    return urllib.request.build_opener(_NoRedirect, starter_https_handler()).open


def retry_after(value):
    """Seconds from a Retry-After header, kept to 1-10; None when absent or not a number of seconds."""
    try:
        seconds = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return min(MAX_RETRY_AFTER, max(1, seconds))


# FIX(map-step-times) T3FrontEndClient#1053: each map check, download and ZIP import logs its time per step.
# Depends on: MapSync._map_times wrapping sync_map and each ZIP map; _timed around every slow step.
class StepTimes:
    """Busy seconds per step for one map, summed over the download workers (#1053).

    One launcher.log line per map: MAP_TIME|<map>|<zip or join>|<ok, failed or cancelled>|total=..|files=..|bytes=..
    then <step>=<seconds> for every step that took time. Only names and numbers, never paths or server words."""

    def __init__(self, map_id, kind, clock=time.perf_counter):
        self.map_id, self.kind, self.clock = map_id, kind, clock
        self.began = clock()
        self.steps, self.files, self.bytes = {}, 0, 0
        self.arrived = 0  # progress toward the final file sizes, including saved prefixes
        self.transferred = 0  # bytes read this time, for the speed and stall notice (#1052)
        self.lock = threading.Lock()

    def arriving(self, count, *, transfer=True):
        with self.lock:
            self.arrived += count
            if transfer:
                self.transferred += count

    def add(self, step, seconds):
        with self.lock:
            self.steps[step] = self.steps.get(step, 0.0) + seconds

    def placed(self, length):
        with self.lock:
            self.files += 1
            self.bytes += length

    def line(self, outcome):
        with self.lock:
            steps = ''.join(f'|{step}={seconds:.2f}' for step, seconds in sorted(self.steps.items()))
            return (f'MAP_TIME|{self.map_id}|{self.kind}|{outcome}|total={self.clock() - self.began:.2f}'
                    f'|files={self.files}|bytes={self.bytes}{steps}')


class MapSync:
    def __init__(self, lobby, package, workspace):
        self.lobby = lobby
        self.package = Path(package)
        self.workspace = Path(workspace)
        self.lock = threading.Lock()
        self._step_times = threading.local()  # the StepTimes of the map this thread works on (#1053)
        self._ledger_pending, self._ledger_lock = [], threading.Lock()
        self._kept_pending = []  # files a ZIP import keeps for a later join, written with the ledger (#1110)
        self.cancelled = threading.Event()
        self.importing = None  # the MapImportProgress of a running ZIP import (#1106)
        self._import_thread = None
        self._import_locked = False  # the ZIP import holds the map lock (#1110)
        self._joins_waiting = 0  # joins and map downloads waiting for the map lock (#1110)
        self._joins_lock = threading.Lock()
        self.status = ''
        self.notice_target = None
        self.notice_active = False
        self.progress = None
        self.current = (None, {})
        self.bundled = None
        self.available = False
        self.version = None
        self.session_enabled = False
        self.map_index_cache = (None, None)
        self.local_version = 0
        self.core_hash = None
        self.prefetch_lock = threading.Lock()
        self.prefetch_target = None
        self.prefetch_thread = None
        self.cleanup_requested = threading.Event()
        self.store = None
        self.store_misses = 0
        self.store_hit = False
        self.compressed = [0, 0]  # hits, misses
        self.store_lock = threading.Lock()
        self.store_open = fallback_open(store_opener())  # custom domain first, then r2.dev (#277)
        self.pack_store = None
        self.pack_opener = None

    def _times(self):
        return getattr(self._step_times, 'value', None)

    @contextmanager
    def _timed(self, step):
        """Add the time spent inside to step of the current map, if a map is being timed (#1053)."""
        times = self._times()
        if times is None:
            yield
            return
        began = time.perf_counter()
        try:
            yield
        finally:
            times.add(step, time.perf_counter() - began)

    @contextmanager
    def _working_for(self, times):
        """Count a download worker's steps towards the map that started it."""
        previous = self._times()
        self._step_times.value = times
        try:
            yield
        finally:
            self._step_times.value = previous

    @contextmanager
    def _map_times(self, map_id, kind):
        """Time one map and log its MAP_TIME line; a map already timed in this thread keeps its own line."""
        if self._times() is not None:
            yield
            return
        times = StepTimes(map_id, kind)
        self._step_times.value = times
        outcome = 'failed'
        try:
            yield
            outcome = 'ok'
        except ImportPaused:
            outcome = 'paused'  # taken again after the join (#1110)
            raise
        except CommunityError:
            importing = self.importing  # the import's own Cancel counts too, never for a join's map (#1106)
            stopped = importing is not None and importing.cancel.is_set() and self._import_work()
            outcome = 'cancelled' if self.cancelled.is_set() or stopped else 'failed'
            raise
        finally:
            self._step_times.value = None
            print(times.line(outcome), flush=True)

    @contextmanager
    def _timed_locks(self):
        """The map lock and the workspace cache lock, with the wait counted as the lock step."""
        importing = self.importing is not None and self._import_work()
        with ExitStack() as held:
            if not importing:
                with self._joins_lock:
                    self._joins_waiting += 1
            try:
                with self._timed('lock'):
                    held.enter_context(self.lock)
                    held.enter_context(self._workspace_cache_lock())
            finally:
                if not importing:
                    with self._joins_lock:
                        self._joins_waiting -= 1
            if importing:
                self._import_locked = True
                held.callback(setattr, self, '_import_locked', False)
            yield

    def start(self, version, *, session_version=None, content_store=None):
        self.available = type(version) is int and version in (VERSION, CATALOG_VERSION)
        self.version = version if self.available else None
        self.session_enabled = type(session_version) is int and session_version == SESSION_VERSION
        with self.store_lock:
            self.store = content_store_address(content_store) if self.available else None
            self.store_misses = 0
            self.store_hit = False
            self.compressed = [0, 0]
            # Map misses never disable store-first audio or the optional host mirror.
            self.pack_store = self.store
        if self.session_enabled:
            self.cleanup_requested.set()

    @contextmanager
    def _store_ledger(self, *, create=False):
        path = self.session_path('store-downloads.sqlite3')
        if not create and not path.is_file():
            yield None
            return
        with closing(sqlite3.connect(path)) as db, db:
            if create:
                db.execute('CREATE TABLE IF NOT EXISTS assets (sha TEXT PRIMARY KEY, identity TEXT NOT NULL)')
                db.execute('CREATE TABLE IF NOT EXISTS kept (sha TEXT PRIMARY KEY, since INTEGER NOT NULL)')
                db.execute('''CREATE TABLE IF NOT EXISTS revisions (
                    revision TEXT PRIMARY KEY, map_id TEXT NOT NULL, manifest_hash TEXT NOT NULL,
                    accessed INTEGER NOT NULL, retired INTEGER NOT NULL DEFAULT 0)''')
            yield db

    @contextmanager
    def _workspace_cache_lock(self, *, blocking=True):
        try:
            path = self.session_path('store-downloads.lock')
            path.parent.mkdir(parents=True, exist_ok=True)
        except (OSError, ValueError) as exc:
            raise CommunityError('Could not open the map cache workspace.') from exc
        while True:
            self._check_cancelled()
            try:
                handle = _try_lock(path)
            except OSError as exc:
                raise CommunityError('Could not lock the map cache workspace.') from exc
            if handle is not None:
                with handle:
                    yield True
                return
            if not blocking:
                yield False
                return
            self.cancelled.wait(0.1)

    def _record_store_asset(self, output, sha):
        """Note a verified Store download for the cache ledger; written LEDGER_BATCH at a time (#1053).

        Each ledger write is a database commit with a disk flush: one per file took 8 to 10 minutes per map on a
        Linux PC. A file the ledger never heard of (a crash before the batch was written) stays on disk untracked."""
        try:
            identity = cached_asset_identity(output.stat())
        except CACHE_CLEANUP_ERRORS:
            return  # a successful verified download works even if ownership tracking fails
        with self._ledger_lock:
            self._ledger_pending.append((sha, identity))
            full = len(self._ledger_pending) >= LEDGER_BATCH
        if full:
            self._flush_store_assets()

    @staticmethod
    def _part_worth_keeping(partial, length, names=None):
        # names: the cache folder's listing from the map check; a part file not in it is never looked up (#1053).
        if names is not None and partial.name not in names:
            return False
        try:
            info = os.lstat(partial)
        except OSError:
            return False
        return stat.S_ISREG(info.st_mode) and 0 < info.st_size < length

    @contextmanager
    def _resume_part(self, partial, length, checksum, names=None):
        """Open a Store download's part file, continuing what an earlier try left (#1052).

        Yields the stream at its end and the number of saved bytes. Hash a plain prefix now. Compressed copies
        have no separate checksum and are verified in full when unpacked."""
        received = 0
        if names is not None and partial.name not in names:
            # FIX(map-cache-one-listing) #1053: a part file the listing doesn't have is created, not looked up first.
            # A part made after the listing (an earlier try in this download) is still found and continued.
            # Depends on: _fetch_pending passing the listing taken under the map lock; open('xb') failing on a part
            # that exists, which falls through to the normal resume below.
            try:
                stream = partial.open('xb')
            except FileExistsError:
                pass
            else:
                with stream:
                    yield stream, 0
                return
        try:
            info = os.lstat(partial)
        except FileNotFoundError:
            info = None
        if info is not None and (not stat.S_ISREG(info.st_mode) or info.st_size >= length):
            partial.unlink()
            info = None
        if info is None:
            with partial.open('xb') as stream:
                yield stream, 0
            return
        if checksum is None:
            with partial.open('r+b') as stream:
                yield stream, stream.seek(0, os.SEEK_END)
            return
        with partial.open('r+b') as stream, self._timed('resume check'):
            while block := stream.read(CHUNK):
                checksum.update(block)
                received += len(block)
        print(f'MAP_DOWNLOAD|resume|bytes={received}|of={length}', flush=True)
        with partial.open('r+b') as stream:
            stream.seek(received)
            yield stream, received

    def _keep_assets(self, shas):
        """Protect files a ZIP import placed for a map nobody joined yet from the day-old clean-up (#1110)."""
        since = time.time_ns()
        with self._ledger_lock:
            self._kept_pending.extend((sha, since) for sha in shas)

    def _flush_store_assets(self):
        """Write the noted downloads to the ledger in one transaction."""
        with self._ledger_lock:
            rows, self._ledger_pending = self._ledger_pending, []
            kept, self._kept_pending = self._kept_pending, []
        if not rows and not kept:
            return
        try:
            with self._timed('ledger'), self._store_ledger(create=True) as db:
                db.executemany('INSERT OR REPLACE INTO assets VALUES (?, ?)', rows)
                db.executemany('INSERT OR REPLACE INTO kept VALUES (?, ?)', kept)
            self.cleanup_requested.set()
        except CACHE_CLEANUP_ERRORS:
            pass

    def _touch_store_revision(self, revision, map_id, manifest_hash, assets):
        self._flush_store_assets()
        if not assets:
            return
        try:
            with self._timed('ledger'), self._store_ledger() as db:
                if db is None:
                    return
                known = dict(db.execute('SELECT sha, identity FROM assets'))
                if all(known.get(sha) == cached_asset_identity(self.session_path(sha + '.asset').stat())
                       for sha in assets):
                    db.execute('INSERT OR REPLACE INTO revisions VALUES (?, ?, ?, ?, 0)',
                               (revision, map_id, manifest_hash, time.time_ns()))
        except CACHE_CLEANUP_ERRORS:
            pass

    def cleanup_cached_maps(self):
        """Retire verified store assets while the Starter and native slots are idle."""
        if not self.lock.acquire(blocking=False):
            return
        try:
            self.cleanup_requested.clear()
            self._flush_store_assets()
            if not self.session_path('store-downloads.sqlite3').is_file():
                return
            with self._workspace_cache_lock(blocking=False) as acquired, ExitStack() as leases:
                if not acquired:
                    return
                for slot in self.workspace.glob('game-install-*'):
                    lock = slot / 'game.lock'
                    if lock.resolve() != lock or not lock.is_file():
                        # A slot without a recognizable lock may still be in preparation.
                        return
                    handle = _try_lock(lock)
                    if handle is None:
                        return
                    leases.enter_context(handle)
                self._prune_store_cache()
        except CLEANUP_FAILURES:
            # Broken provenance or an unreadable manifest cannot authorize deletion.
            pass
        finally:
            self.lock.release()

    def _remove_stale_parts(self):
        """Remove Store part files nobody continued for a day (#1052): a map that was left, not one still loading."""
        cutoff = time.time_ns() - INCOMPLETE_DOWNLOAD_GRACE_NS
        folders = (self.session_path('store-downloads.sqlite3').parent, cache_path(self.workspace, 'x').parent)
        for path in (path for folder in folders for suffix in (PART_SUFFIX, COMPRESSED_PART_SUFFIX)
                     for path in folder.glob('*.asset' + suffix)):
            try:
                info = os.lstat(path)
                if stat.S_ISREG(info.st_mode) and info.st_mtime_ns < cutoff:
                    path.unlink()
            except OSError:
                pass

    def _prune_store_cache(self):
        self._remove_stale_parts()
        with self._store_ledger() as db:
            known = {}
            for sha, identity in db.execute('SELECT sha, identity FROM assets'):
                if not valid_sha(sha):
                    continue
                path = self.session_path(sha + '.asset')
                try:
                    info = path.stat()
                except FileNotFoundError:
                    info = None
                if info is not None and identity == cached_asset_identity(info):
                    known[sha] = (path, info)
                else:
                    db.execute('DELETE FROM assets WHERE sha = ?', (sha,))
            # FIX(zip-kept-files) #1110: files a ZIP import kept for a map nobody joined yet stay KEPT_ASSET_NS, not
            # a day, and go only when the cache is over its cap or the disk runs low.
            # Depends on: _keep_assets noting every file a ZIP import places outside a complete map's receipt.
            try:
                db.execute('DELETE FROM kept WHERE sha NOT IN (SELECT sha FROM assets)')
                protected = {sha: since for sha, since in db.execute('SELECT sha, since FROM kept')
                             if since >= time.time_ns() - KEPT_ASSET_NS}
            except sqlite3.OperationalError:  # a ledger from before #1110 has no kept table yet
                protected = {}
            if not known:
                return
            manifests = session_manifest_assets(self.session_path('store-downloads.sqlite3').parent)
            retired = {revision for revision, in db.execute('SELECT revision FROM revisions WHERE retired = 1')}
            history = [record for record in db.execute(
                'SELECT revision, map_id, manifest_hash, accessed FROM revisions WHERE retired = 0 ORDER BY accessed')
                if record[0] in manifests and manifests[record[0]][0] == record[1]]
            kept = manifests.keys() - retired
            last_access = {revision: used for revision, _, _, used in history}
            def recency(revision):
                accessed = last_access.get(revision, 0)
                written = self.session_path(revision + '.json').stat().st_mtime_ns
                # The filesystem can round two writes to the same timestamp.
                return max(written, accessed), accessed

            latest = max(kept, default=None, key=recency)
            references = Counter(sha for key in kept for sha in manifests[key][1])
            size = sum(info.st_size for _, info in known.values())

            changed = False

            def remove(candidates):
                nonlocal size, changed
                all_removed = True
                for sha in candidates & known.keys():
                    self._check_cancelled()
                    path, info = known[sha]
                    try:
                        # If it was replaced after this scan, discard only the ledger record.
                        if cached_asset_identity(path.stat()) == cached_asset_identity(info):
                            path.unlink()
                            changed = True
                    except FileNotFoundError:
                        pass
                    except OSError:
                        all_removed = False
                        continue
                    size -= info.st_size
                    del known[sha]
                    db.execute('DELETE FROM assets WHERE sha = ?', (sha,))
                    if sha in protected:
                        db.execute('DELETE FROM kept WHERE sha = ?', (sha,))
                return all_removed

            cutoff = time.time_ns() - INCOMPLETE_DOWNLOAD_GRACE_NS
            remove({sha for sha, (_, info) in known.items()
                    if not references[sha] and info.st_mtime_ns < cutoff and sha not in protected})
            # Least recently used first, and only under pressure. A version is never retired because the connected
            # server lists another one: a map's test and stable versions are both live, so each stays cached until
            # the cache passes its cap or the disk runs low (T3BackEndServer two live versions, Dec 9).
            # Under pressure, files a ZIP import kept for maps nobody joined go first (oldest first), before any
            # map version people have played, so a ZIP bigger than the cap never pushes those out (#1110).
            # A low disk alone never removes what a ZIP import placed within the last day: the import may still be
            # running, and those are the files the player just asked for (the import keeps its own disk reserve).
            # Only a cache over its cap removes them at once.
            fresh = time.time_ns() - INCOMPLETE_DOWNLOAD_GRACE_NS
            for sha in sorted((sha for sha in protected if sha in known and not references[sha]), key=protected.get):
                over_cap = size > MAP_CACHE_LIMIT
                if not over_cap and shutil.disk_usage(self.workspace).free >= MAP_CACHE_FREE_TARGET:
                    break
                if not over_cap and protected[sha] >= fresh:
                    continue
                self._check_cancelled()
                remove({sha})
            evictable = [revision for revision, _, _, _ in history if revision != latest]
            for revision in evictable:
                self._check_cancelled()
                if size <= MAP_CACHE_LIMIT and shutil.disk_usage(self.workspace).free >= MAP_CACHE_FREE_TARGET:
                    break
                assets = manifests[revision][1]
                if remove({sha for sha in assets if references[sha] == 1}):
                    references.subtract(assets)
                    # Preserve small verified manifests and receipts for re-download.
                    db.execute('UPDATE revisions SET retired = 1 WHERE revision = ?', (revision,))
            if changed:
                self.local_version += 1

    def _store_download(self, row, output, check, names=None):
        """Fetch one file from the content store; False (and the host is used) on any miss."""
        with self.store_lock:
            store = self.store
        if store is None:
            return False
        partial = output.with_name(output.name + PART_SUFFIX)
        if (self._wants_compressed(row, output, names) and not self._part_worth_keeping(partial, row['bytes'], names)
                and self._store_download_compressed(store, row, output, check, names)):
            with self.store_lock:
                self.store_misses, self.store_hit = 0, True
            return True
        base, prefix = store
        url = f'{base}/{prefix + "/" if prefix else ""}files/{row["sha256"]}'
        sha, length = row['sha256'], row['bytes']
        # FIX(map-download-resume) #1052: the part file has a fixed name, so a restart continues it.
        # Depends on: the workspace cache lock (one Starter per workspace) and distinct outputs per worker; the
        # SHA-256 check of the whole file before it is installed; _prune_store_cache removing old part files.
        keep = False  # an interrupted or cancelled download keeps its bytes for the next try
        try:
            checksum, received, busy, stalls = hashlib.sha256(), 0, 0, 0
            with self._resume_part(partial, length, checksum, names) as (stream, received):
                if received and (times := self._times()) is not None:
                    times.arriving(received, transfer=False)  # bytes already here count toward the map's shown total
                while True:
                    check()
                    headers = {'User-Agent': STORE_AGENT}
                    if received:
                        headers['Range'] = f'bytes={received}-'
                    before = received
                    try:
                        with self.store_open(urllib.request.Request(url, headers=headers),
                                             timeout=STORE_TIMEOUT) as response:
                            if received and response.status == 206:
                                found = getattr(response, 'headers', None)
                                found = found.get('Content-Range') if found is not None else None
                                if found != f'bytes {received}-{length - 1}/{length}':
                                    raise ValueError('The content store resumed the wrong part of a file.')
                            elif response.status == 200:
                                if response.length is not None and response.length != length:
                                    raise ValueError('The content store returned an unexpected file.')
                                if received:  # the store sent the whole file again: start over
                                    if (times := self._times()) is not None:
                                        times.arriving(-received, transfer=False)
                                    stream.seek(0)
                                    stream.truncate()
                                    checksum, received, before = hashlib.sha256(), 0, 0
                            else:
                                raise ValueError('The content store returned an unexpected file.')
                            read = response.read1 if isinstance(response, http.client.HTTPResponse) else response.read
                            while chunk := read(min(CHUNK, length - received + 1)):
                                check()
                                received += len(chunk)
                                if (times := self._times()) is not None:
                                    times.arriving(len(chunk))
                                if received > length:
                                    raise ValueError('Map download exceeded its declared size.')
                                stream.write(chunk)
                                checksum.update(chunk)
                        if received == length:
                            break
                        raise http.client.IncompleteRead(b'', length - received)
                    except urllib.error.HTTPError as error:
                        # A busy store (r2.dev rate-limits) is not a miss: wait and try again.
                        if error.code not in BUSY_STATUSES or busy == STORE_BUSY_RETRIES:
                            raise
                        delay = retry_after(error.headers.get('Retry-After') if error.headers else None)
                        busy += 1
                        self.cancelled.wait(delay if delay is not None else busy)
                    except (urllib.error.URLError, http.client.HTTPException, OSError) as error:
                        if not store_interrupted(error):
                            raise
                        # Slow or cut off: keep what arrived and resume. Only tries that bring
                        # nothing at all count towards giving up on the store.
                        stalls = 0 if received > before else stalls + 1
                        if stalls > STORE_STALL_RETRIES:
                            raise
                        self.cancelled.wait(min(6, stalls) + (uuid.uuid4().int % 1000) / 1000)
            # The same size and SHA-256 check as a host download: the store cannot change the file.
            if checksum.hexdigest() != sha:
                raise ValueError('Map download failed SHA-256 verification.')
            with self._timed('install'):
                installed = self._install_asset(partial, output, sha, length)
            # On Windows (and in Proton) the install renamed the part file away: no second lookup of it (#1053).
            keep = installed and os.name == 'nt'
            if (times := self._times()) is not None:
                times.placed(length)
        except CommunityError:
            keep = self._part_worth_keeping(partial, length)
            raise  # cancelled: stop, don't fall back
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as error:
            # Kept for a resume: a cut or stalled connection. Discarded: wrong bytes, a store miss, a bad part file.
            keep = (store_interrupted(error) and not isinstance(error, urllib.error.HTTPError)
                    and self._part_worth_keeping(partial, length))
            if received and (times := self._times()) is not None:
                times.arriving(-received, transfer=False)
            absent = isinstance(error, urllib.error.HTTPError) and error.code == STORE_ABSENT
            with self.store_lock:
                # A file the store lacks comes from the host; the store stays on for the rest.
                if self.store == store and not (absent and self.store_hit):
                    self.store_misses += 1
                    if self.store_misses >= STORE_MISSES:
                        self.store = None
            return False
        finally:
            if not keep:
                partial.unlink(missing_ok=True)
        if store_transfer is not None and store_transfer.wanted(length):
            output.with_name(output.name + COMPRESSED_PART_SUFFIX).unlink(missing_ok=True)
        # On POSIX, removing the temporary hard link changes the installed inode's ctime.
        if installed and output.parent == self.workspace / 'session-map-downloads':
            self._record_store_asset(output, sha)
        with self.store_lock:
            self.store_misses, self.store_hit = 0, True
        return True

    def _connection(self):
        lobby = self.lobby
        return PinnedHTTPSConnection(lobby.hostname, lobby.port, lobby.server_address, context=lobby.context,
                                     timeout=15, source_address=(lobby.test_source, 0) if lobby.test_source else None)

    def _inventory(self):
        path = CATALOG_ROUTE if self.version == CATALOG_VERSION else MANIFEST_ROUTE
        return self._document(path)

    def _document(self, path, expected_hash=None, *, etag=None):
        with self._timed('server'):
            return self._document_once(path, expected_hash, etag=etag)

    def _document_once(self, path, expected_hash=None, *, etag=None):
        for attempt in range(3):
            self._check_cancelled()
            try:
                with closing(self._connection()) as connection:
                    headers = self.lobby.request_headers()
                    if path == CATALOG_ROUTE:
                        headers[OBJECTIVES_HEADER] = '1'
                    if etag is not None:
                        headers['If-None-Match'] = etag
                    connection.request('GET', path, headers=headers)
                    with connection.getresponse() as response:
                        if etag is not None and response.status == 304:
                            return NOT_MODIFIED
                        if response.status != 200 or response.getheader('Content-Type', '').split(';')[0] != 'application/json':
                            raise CommunityError('Server map inventory is unavailable.')
                        remaining = response.length
                        if remaining is not None and remaining > MAX_MANIFEST:
                            raise ValueError('Map inventory exceeds its size limit.')
                        raw = bounded_read(response)
                        if remaining is not None and len(raw) < remaining:
                            raise http.client.IncompleteRead(raw, remaining - len(raw))
                if expected_hash is not None and sha256_bytes(raw) != expected_hash:
                    raise ValueError('The map manifest changed. Refresh the server list and try again.')
                return json.loads(raw)
            except ssl.SSLError as exc:
                raise CommunityError('Could not securely download the map inventory.') from exc
            except (http.client.HTTPException, OSError) as exc:
                if attempt == 2:
                    raise CommunityError('The map catalog download was interrupted. Try again shortly.') from exc
                self.cancelled.wait(attempt + 1)

    def _wants_compressed(self, row, output=None, names=None):
        if store_transfer is None or not store_transfer.wanted(row['bytes']):
            return False
        with self.store_lock:
            hits, misses = self.compressed
        # A saved prefix is evidence for this file even if earlier files had no compressed copy.
        return (hits > 0 or misses < COMPRESSED_GIVE_UP
                or (output is not None and self._part_worth_keeping(
                    output.with_name(output.name + COMPRESSED_PART_SUFFIX), store_transfer.max_compressed(row['bytes']),
                    names)))

    def _store_download_compressed(self, store, row, output, check, names=None):
        """Fetch files/<sha256>.gz and unpack it; False on any miss, and the plain file is tried next.

        The copy is held in a part file (at most store_transfer.max_compressed bytes), then unpacked through
        the same capped, SHA-256-checked write as a host download, so a bad copy can't install anything.
        """
        base, prefix = store
        url = f'{base}/{prefix + "/" if prefix else ""}files/{row["sha256"]}{store_transfer.SUFFIX}'
        sha, length = row['sha256'], row['bytes']
        limit = store_transfer.max_compressed(length)
        partial = output.with_name(output.name + COMPRESSED_PART_SUFFIX)
        keep = False
        times = self._times()
        credited = 0
        try:
            # FIX(map-download-compressed) #1052: retain compressed bytes across restarts and report them as they arrive.
            # Depends on: one writer per cache file and _write_asset checking the full unpacked size and SHA-256.
            with self._resume_part(partial, limit, None, names) as (stream, received):
                if received:
                    print(f'MAP_DOWNLOAD|resume|bytes={received}|encoding=gzip', flush=True)
                for busy in range(STORE_BUSY_RETRIES + 1):
                    check()
                    try:
                        headers = {'User-Agent': STORE_AGENT}
                        if received:
                            headers['Range'] = f'bytes={received}-'
                        request = urllib.request.Request(url, headers=headers)
                        with self.store_open(request, timeout=STORE_TIMEOUT) as response:
                            if response.status == 200:
                                expected = response.length
                                if expected is not None and expected > limit:
                                    raise ValueError('The content store returned an unexpected compressed copy.')
                                if received:  # Range ignored: replace the old prefix instead of appending.
                                    stream.seek(0)
                                    stream.truncate()
                                    received = 0
                            elif response.status == 206 and received:
                                value = (getattr(response, 'headers', None) or {}).get('Content-Range') or ''
                                expected = int(value.rsplit('/', 1)[-1])
                                if (not received < expected <= limit
                                        or value != f'bytes {received}-{expected - 1}/{expected}'
                                        or response.length is not None and response.length != expected - received):
                                    raise ValueError('The content store resumed the wrong part of a compressed file.')
                            else:
                                raise ValueError('The content store returned an unexpected compressed copy.')
                            if times is not None:
                                credited = min(received, length)
                                times.arriving(credited, transfer=False)
                            # HTTPResponse.read(n) can wait for all n bytes on a slow link.
                            read = response.read1 if isinstance(response, http.client.HTTPResponse) else response.read
                            while chunk := read(min(CHUNK, limit - received + 1)):
                                check()
                                received += len(chunk)
                                if received > limit:
                                    raise ValueError('A compressed copy exceeded its size limit.')
                                stream.write(chunk)
                                if times is not None:
                                    times.arriving(len(chunk))
                                    credited += len(chunk)
                            if expected is not None and received != expected:
                                if received < expected:
                                    raise http.client.IncompleteRead(b'', expected - received)
                                raise ValueError('A compressed copy exceeded its declared size.')
                        break
                    except urllib.error.HTTPError as error:
                        if error.code not in BUSY_STATUSES or busy == STORE_BUSY_RETRIES:
                            raise
                        delay = retry_after(error.headers.get('Retry-After') if error.headers else None)
                        self.cancelled.wait(delay if delay is not None else busy + 1)
            with partial.open('rb') as packed, store_transfer.unpacked(packed) as plain:
                installed = self._write_asset(plain, output, sha, length, check=check, count_progress=False)
            if installed and output.parent == self.workspace / 'session-map-downloads':
                self._record_store_asset(output, sha)
        except CommunityError:
            keep = self._part_worth_keeping(partial, limit)
            raise  # cancelled: stop, don't fall back
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError, EOFError, zlib.error) as error:
            keep = store_interrupted(error) and self._part_worth_keeping(partial, limit)
            with self.store_lock:
                if self.store == store:
                    self.compressed[1] += 1
            return False
        else:
            # The map total is the installed size. Unpacking adds no network traffic.
            if times is not None:
                times.arriving(length - credited, transfer=False)
                credited = 0
        finally:
            if times is not None and credited:
                times.arriving(-credited, transfer=False)  # a plain fallback must not count the same file twice
            if not keep:
                partial.unlink(missing_ok=True)
        with self.store_lock:
            self.compressed[0] += 1
        return True

    def _download(self, row, output, *, check=None, names=None):
        check = check or self._check_cancelled
        if self._store_download(row, output, check, names):
            return
        self._download_from_host(row, output, check)
        # Also clear a saved prefix of either encoding after a successful host fallback (#1052).
        for suffix in (PART_SUFFIX, COMPRESSED_PART_SUFFIX):
            output.with_name(output.name + suffix).unlink(missing_ok=True)

    def _download_from_host(self, row, output, check):
        sha, length = row['sha256'], row['bytes']
        attempts = stalls = 0
        progress = self.progress
        while True:
            check()
            try:
                with closing(self._connection()) as connection:
                    connection.request('GET', FILE_ROUTE + sha, headers=self.lobby.request_headers())
                    with connection.getresponse() as response:
                        if response.status == 503 and self._host_file_changed(response):
                            raise CommunityError(MAP_FILE_CHANGED_MESSAGE)
                        # A busy host or a per-player request limit can clear on its own.
                        if response.status not in BUSY_STATUSES:
                            if (response.status != 200
                                    or response.getheader('Content-Type') != 'application/octet-stream'
                                    or response.getheader('Content-Encoding') != 'gzip'):
                                raise CommunityError('A requested map file is unavailable. Try joining again.')
                            self._write_verified(response, output, sha, length, check=check)
                            return
                        delay = retry_after(response.getheader('Retry-After'))
                stalls = 0
            except ssl.SSLCertVerificationError:
                raise
            except (OSError, http.client.HTTPException, EOFError, zlib.error) as exc:
                # Could not connect, or slow or cut off: try this file again.
                if not host_interrupted(exc):
                    raise
                stalls += 1
                if stalls > HOST_STALL_RETRIES:
                    print(f'MAP_HOST_UNREACHABLE|program={sys.executable}|error={type(exc).__name__}: {exc}', flush=True)
                    raise CommunityError(HOST_UNREACHABLE.format(exc)) from exc
                self.status = HOST_DOWNLOAD_WAIT
                self.cancelled.wait(min(6, stalls) + (uuid.uuid4().int % 1000) / 1000)
                continue
            # Each wait must lead to another request, including the wait that
            # reaches the host's 60-second request window when it asks for 2s.
            current = self.progress
            if progress is not None and current is not None and current[1] == progress[1] and current[0] > progress[0]:
                progress, attempts = current, 0
            if attempts == HOST_BUSY_RETRIES:
                break
            if delay is None:
                delay = min(6, 1 + attempts) + (uuid.uuid4().int % 1000) / 1000
            self.status = HOST_DOWNLOAD_WAIT
            attempts += 1
            self.cancelled.wait(delay)
        raise CommunityError('The map download server is busy. Try joining again.')

    @staticmethod
    def _host_file_changed(response):
        if response.getheader('Content-Type', '').split(';', 1)[0] != 'application/json':
            return False
        raw = response.read(4097)
        if len(raw) > 4096:
            return False
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            return False
        return isinstance(data, dict) and (data.get('code') == MAP_FILE_CHANGED
                                           or data.get('error') == MAP_FILE_CHANGED_MESSAGE)

    def _write_verified(self, response, output, sha, length, *, check=None):
        with gzip.GzipFile(fileobj=response) as incoming:
            self._write_asset(incoming, output, sha, length, check=check)

    def _write_asset(self, incoming, output, sha, length, *, check=None, count_progress=True):
        check = check or self._check_cancelled
        temporary = output.with_name(output.name + '.' + uuid.uuid4().hex + '.tmp')
        checksum = hashlib.sha256()
        times, clock = self._times(), time.perf_counter
        read = write = hashed = 0.0
        moved = False
        try:
            with self._timed('create'):  # a new name in the shared cache folder, timed apart for #1053
                stream = temporary.open('xb')
            with stream:
                remaining = length
                while True:
                    began = clock()
                    chunk = incoming.read(min(CHUNK, remaining + 1))
                    read += clock() - began
                    if not chunk:
                        break
                    if count_progress and times is not None:
                        times.arriving(len(chunk))
                    check()
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ValueError('Map download exceeded its declared size.')
                    began = clock()
                    stream.write(chunk)
                    written = clock()
                    checksum.update(chunk)
                    write, hashed = write + written - began, hashed + clock() - written
            if remaining or checksum.hexdigest() != sha:
                raise ValueError('Map download failed SHA-256 verification.')
            with self._timed('install'):
                installed = self._install_asset(temporary, output, sha, length)
            # On Windows (and in Proton) a successful install renamed the temporary file away; removing it again
            # would be one more lookup of a missing name in the shared cache folder (#1053).
            moved = installed and os.name == 'nt'
            if times is not None:
                times.placed(length)
            return installed
        finally:
            if times is not None:
                times.add('read', read)
                times.add('write', write)
                times.add('hash', hashed)
            if not moved:
                temporary.unlink(missing_ok=True)

    @staticmethod
    def _install_asset(temporary, output, sha, length):
        """Move a verified download into place; False when an intact copy was already there."""
        try:
            if os.name == 'nt':
                os.rename(temporary, output)
            else:
                os.link(temporary, output)
            return True
        except FileExistsError:
            if output.stat().st_size != length or digest(output) != sha:
                os.replace(temporary, output)
            return False

    @staticmethod
    def _archive_entry(archive, row):
        """The ZIP entry for a map file when its name and size match and it can be read, else None."""
        try:
            info = archive.getinfo(MAP_ARCHIVE_ASSETS + row['sha256'] + '.asset')
        except KeyError:
            return None
        if (info.is_dir() or info.file_size != row['bytes'] or info.flag_bits & 1
                or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED)):
            return None
        return info

    def _import_archive_asset(self, archive, row, output, *, check=None):
        try:
            info = self._archive_entry(archive, row)
            if info is None:
                return False
            with archive.open(info) as incoming:
                self._write_asset(incoming, output, row['sha256'], row['bytes'], check=check)
        except (KeyError, BadZipFile, zlib.error, EOFError, ValueError, NotImplementedError):
            return False
        return True

    def _check_cancelled(self):
        if self.cancelled.is_set():
            raise CommunityError('Map download cancelled.')
        importing = self.importing
        if importing is not None and importing.cancel.is_set() and self._import_work():
            raise CommunityError(MAP_IMPORT_CANCELLED)
        if importing is not None and self._import_locked and self._joins_waiting and self._import_work():
            raise ImportPaused(MAP_IMPORT_PAUSED)

    # FIX(zip-import-joins-first) #1110: a sync_map caller (a join, a Maps page download or the lobby's prefetch)
    # waiting in _timed_locks makes a running ZIP import stop after the current file, let it go, then take the same
    # map again with the files it already placed. remove_map() and refresh() take self.lock directly: they aren't
    # counted and wait for the current map.
    # Depends on: _timed_locks counting every waiter that isn't the import; _check_cancelled in every import loop
    # and download worker; _paused_for_joins around each import step that takes the map lock; the import keeping
    # its verified files when a map stops part way (zip-keep-verified).
    def _paused_for_joins(self, work):
        while True:
            try:
                return work()
            except ImportPaused:
                self._let_joins_go()

    def _let_joins_go(self):
        self._import_step('paused while a match join checks its map')
        print('MAP_IMPORT|paused for a join', flush=True)
        while True:
            self._check_cancelled()
            with self._joins_lock:
                waiting = self._joins_waiting
            if waiting:
                self.cancelled.wait(0.2)
            elif self.lock.acquire(timeout=0.5):  # the join that took the lock has finished
                self.lock.release()
                with self._joins_lock:
                    if not self._joins_waiting:
                        return

    def _import_work(self):
        """True in the ZIP import's thread and in the workers placing its files, never in a join's sync."""
        times = self._times()
        return threading.get_ident() == self._import_thread or (times is not None and times.kind == 'zip')

    def _import_step(self, step):
        importing = self.importing
        if importing is not None and self._import_work():
            importing.set_step(step)

    def bundled_catalog(self):
        if self.bundled is None:
            self.bundled = map_catalog(json.loads((self.package / 'package-manifest.json').read_bytes()))
        return self.bundled

    def revision_for(self, map_id, fingerprint, manifest_hash=None):
        if self.session_enabled:
            return self.sync_map(map_id, fingerprint, manifest_hash)
        if self.available and self.version == CATALOG_VERSION:
            # Weather may change without changing the cooked-map fingerprint.
            revision, _ = self.refresh(required=(map_id, fingerprint), recheck=True)
            return revision
        revision, catalog = self.current
        if catalog.get(map_id) == fingerprint:
            return revision
        if self.bundled_catalog().get(map_id) == fingerprint:
            return None
        if self.available:
            revision, catalog = self.refresh(required=(map_id, fingerprint))
            if catalog.get(map_id) == fingerprint:
                return revision
        raise CommunityError('Your map files do not match this match. Update the community client.')

    def map_index(self):
        return session_index(self._document(SESSION_INDEX))

    def map_store_catalog(self):
        return map_store_catalog(self._document(MAP_STORE_CATALOG))

    def refresh_map_index(self):
        # Only the Maps catalog worker writes this cache. Downloads use their
        # own manifest requests and can continue while the index is refreshed.
        etag, previous = self.map_index_cache
        document = self._document(SESSION_INDEX, etag=etag)
        if document is NOT_MODIFIED:
            return previous
        rows = session_index(document)
        current = previous if rows == previous else rows
        self.map_index_cache = ('"' + sha256_bytes(encode(document)) + '"', current)
        return current

    def session_path(self, name):
        return cache_path(self.workspace, name, session=True)

    def _receipt(self, map_id, manifest_hash=None):
        """The cached revision of one version of a map: map-<id>-<manifest hash>.json, so a test and a stable
        version of the same map stay cached side by side (T3BackEndServer two live versions, Dec 9). Without a
        hash, or for a version cached by an older Starter, map-<id>.json names the last version synced."""
        if not valid_id(map_id) or manifest_hash is not None and not valid_sha(manifest_hash):
            raise ValueError('Invalid map identity.')
        names = ([f'map-{map_id}-{manifest_hash}.json'] if manifest_hash else []) + [f'map-{map_id}.json']
        for name in names:
            try:
                with self.session_path(name).open('rb') as stream:
                    raw = stream.read(512)
                receipt = json.loads(raw)
            except (OSError, ValueError, RecursionError):
                continue
            if (isinstance(receipt, dict) and valid_sha(receipt.get('revision'))
                    and valid_sha(receipt.get('manifestHash'))
                    and (manifest_hash is None or receipt['manifestHash'] == manifest_hash)):
                return receipt
        return None

    def _receipt_paths(self, map_id):
        """Every receipt of a map: the last-synced one and one per cached version."""
        root = self.session_path(f'map-{map_id}.json').parent
        return [root / f'map-{map_id}.json', *(path for path in root.glob(f'map-{map_id}-*.json')
                                               if valid_sha(path.stem[len(f'map-{map_id}-'):]))]

    def _cached_session(self, revision, package):
        with self.session_path(revision + '.json').open('rb') as stream:
            raw = bounded_read(stream)
        if sha256_bytes(raw) != revision:
            raise ValueError('The cached map manifest changed.')
        saved = json.loads(raw)
        return raw, overlay(package, saved)

    def _session_document(self, map_id, fingerprint, manifest_hash, package):
        doc = self._document(SESSION_MAP + map_id, manifest_hash)
        fields = {'format', 'id', 'contentHash', 'coreHash', 'sharedHash', 'definition',
                  'files', 'objectives', 'runtime'}
        if (not isinstance(doc, dict) or not fields <= doc.keys() <= fields | {'minimap', 'sounds'}
                or doc['format'] != SESSION_VERSION or doc['id'] != map_id
                or doc['contentHash'] != fingerprint or not valid_sha(doc['coreHash'])
                or not isinstance(doc['files'], list)
                or doc['sharedHash'] is not None and not valid_sha(doc['sharedHash'])):
            raise ValueError('The map manifest does not match this session.')
        if doc['coreHash'] != self.core_hash:
            core = self._document(SESSION_CORE, doc['coreHash'])
            base, = (row['sha256'] for row in package['files'] if row['path'] == 'base-game-manifest.json')
            if core != {'format': SESSION_VERSION, 'baseGameHash': base}:
                raise ValueError('This server needs a different base game manifest.')
            self.core_hash = doc['coreHash']
        files = list(doc['files'])
        prefixes = []
        if doc['sharedHash'] is not None:
            shared = self._document(SESSION_SHARED + doc['sharedHash'], doc['sharedHash'])
            if (not isinstance(shared, dict) or shared.keys() != {'format', 'prefixes', 'files'}
                    or shared['format'] != SESSION_VERSION or not isinstance(shared['prefixes'], list)
                    or not shared['prefixes'] or any(not isinstance(prefix, str) for prefix in shared['prefixes'])):
                raise ValueError('Invalid shared map manifest.')
            prefixes = shared['prefixes']
            shared_rows = cooked_rows(shared['files'])
            if any(not name.startswith(tuple(prefixes)) for name in shared_rows):
                raise ValueError('Invalid shared map file ownership.')
            files.extend(shared_rows.values())
        return {'format': SESSION_VERSION, 'maps': {map_id: fingerprint}, 'community_maps': [map_id],
                'map_definitions': {map_id:doc['definition']} if doc['definition'] is not None else {},
                'shared_content': {prefix:[map_id] for prefix in prefixes}, 'files': files,
                'objectives': doc['objectives'], 'runtime':doc['runtime'],
                **({'minimap': minimap_payload(map_id, doc['minimap'])} if 'minimap' in doc else {}),
                **({'sounds': sounds_row(map_id, doc['sounds'])} if 'sounds' in doc else {})}

    def import_map_archive(self, path, progress=None):
        """Seed the normal map and sound caches using host and Store manifests.

        progress, a MapImportProgress, is kept current for the screen and its cancel stops the import after the
        current file; the maps already finished stay, and the result then has a 'cancelled' entry (#1106)."""
        from sound_packs import ARCHIVE_CATALOG, archive_pack_versions

        if not self.session_enabled:
            raise CommunityError('Connect to a server that supports per-map downloads.')
        try:
            with ZipFile(path) as archive:
                entries = archive.namelist()
                if len(entries) > MAX_MERGED_HOST_FILES + 3 or len(entries) != len(set(entries)):
                    raise ValueError('The ZIP has too many files or duplicate entries.')
                with archive.open('map-catalog.json') as stream:
                    catalog = json.loads(bounded_read(stream))
                if not isinstance(catalog, dict):
                    raise ValueError('The map ZIP has an invalid catalog.')
                maps = catalog.get('maps')
                if isinstance(maps, list):
                    maps = {row['id']: row['contentHash'] for row in session_index(catalog)}
                if (not isinstance(maps, dict) or not 1 <= len(maps) <= MAX_MAPS
                        or any(not valid_id(name) or not valid_sha(sha) for name, sha in maps.items())):
                    raise ValueError('The map ZIP has an invalid catalog.')
                # FIX(zip-older-newer) T3BackEndServer#1615: a ZIP from a newer host lists each map's Store version
                # beside its hash. It is only a hint for the wording: anything unusable counts as not listed.
                # Depends on: map_archive writing {'maps': ..., 'versions': {map id: YYYY.MM.DD.NNN}}.
                listed = catalog.get('versions')
                zip_versions = ({name: version for name, version in listed.items()
                                 if name in maps and isinstance(version, str) and STORE_MAP_VERSION.fullmatch(version)}
                                if isinstance(listed, dict) else {})
                packs = None
                if ARCHIVE_CATALOG in entries:
                    with archive.open(ARCHIVE_CATALOG) as stream:
                        packs = archive_pack_versions(json.loads(bounded_read(stream)))
                began = time.perf_counter()
                result = {'installed': [], 'skipped': [], 'rejected': []}
                # FIX(map-import-progress) #1106: the import names its map, map n of m, the step and the files
                # done, and Cancel stops it after the current file with the finished maps kept.
                # Depends on: _import_work telling the import's threads from a join's; _check_cancelled in every
                # import loop; begin_map/end_map around each map in _import_archive_maps and _preload_archive_maps.
                self.importing, self._import_thread = progress, threading.get_ident()
                try:
                    self._import_archive_maps(archive, maps, result, zip_versions)
                    if packs:
                        self._check_cancelled()
                        self._import_step('installing sound packs')
                        self._import_archive_packs(archive, packs, result)
                except CommunityError:
                    if progress is None or not progress.cancel.is_set() or self.cancelled.is_set():
                        raise
                    result['cancelled'] = [f'{len(maps) - progress.ended} of {len(maps)} maps']
                finally:
                    self.importing = self._import_thread = None
                # The whole ZIP import in one line, next to each map's MAP_TIME line (#1053).
                print(f'MAP_IMPORT|maps={len(maps)}|seconds={time.perf_counter() - began:.2f}'
                      + ''.join(f'|{key}={len(value)}' for key, value in sorted(result.items())), flush=True)
                for entry in result['rejected']:
                    print(f'MAP_IMPORT|not installed|{entry}', flush=True)
                return result
        except CommunityError:
            raise
        except (BadZipFile, KeyError, EOFError, RuntimeError, NotImplementedError, zlib.error) as exc:
            raise ValueError('Choose a readable Phoenix Rising map and sound pack ZIP.') from exc

    def _server_map_versions(self):
        """{map id casefolded: this server's Store version} from capabilities mapListing; {} when unknown."""
        try:
            import map_details
            return {ident: entry['version'] for ident, entry in map_details.listings(self.lobby.capabilities()).items()
                    if 'version' in entry}
        except Exception:  # only the wording depends on it: never fail an import over it
            return {}

    @staticmethod
    def _zip_age(name, zip_versions, server_versions):
        """'older' or 'newer' when the ZIP and this server both name a version of the map, else None."""
        mine, theirs = zip_versions.get(name), server_versions.get(name.casefold())
        if mine is None or theirs is None or mine == theirs:
            return None
        return 'older' if mine < theirs else 'newer'  # YYYY.MM.DD.NNN sorts as text

    def _import_archive_maps(self, archive, maps, result, zip_versions=None):
        progress = self.importing
        self._import_step('reading the map list')
        current = {row['id']: row for row in self.map_index() if row['id'] in maps}
        zip_versions = zip_versions or {}
        server_versions = self._server_map_versions() if zip_versions else {}
        ages = {name: self._zip_age(name, zip_versions, server_versions) for name in maps}
        if progress is not None:
            progress.plan(list(maps), {name: row.get('bytes') or 0 for name, row in current.items()})
        # FIX(zip-version-notice) #1110: right after the ZIP is opened, the player learns which of its maps are
        # another version than this server's (the ZIP's list has hashes, not version numbers, so older and newer
        # look the same) and which the server doesn't have. Both go to launcher.log.
        # Depends on: map_index giving this server's contentHash per map; retail maps left out (BY_ID native).
        retail = {name for name in maps if BY_ID.get(name) is not None and BY_ID[name].native}
        other = [name for name in maps if name in current and current[name]['contentHash'] != maps[name]
                 and name not in retail]
        absent = [name for name in maps if name not in current and name not in retail]
        if other or absent:
            notice = []
            if other:
                for age, wording in (('older', 'an older'), ('newer', 'a newer'), (None, 'another')):
                    count = sum(1 for name in other if ages[name] == age)
                    if count:
                        notice.append(f'This ZIP has {wording} version than this server of {count} of its maps.')
                notice.append('Most of their files can still be used; the rest downloads when you join.')
            if absent:
                notice.append(f"{len(absent)} of its maps aren't on this server.")
            result['notice'] = [' '.join(notice)]
            if progress is not None:
                progress.set_notice(result['notice'][0])
            print(f'MAP_IMPORT|versions|other={len(other)}|not on server={len(absent)}|same={len(maps) - len(other) - len(absent) - len(retail)}'
                  f'|retail={len(retail)}|older={sum(ages[name] == "older" for name in other)}'
                  f'|newer={sum(ages[name] == "newer" for name in other)}', flush=True)
        self._import_step('checking maps already installed')
        checked = 0

        def counted(_row):
            nonlocal checked
            checked += 1
            self.progress = (checked, len(current))
            self._check_cancelled()

        try:
            downloaded = {row['id'] for row in self.local_maps(current.values(), on_row=counted)
                          if row['state'] == 'Downloaded'}
        finally:
            self.progress = None
        deferred = []
        for name, fingerprint in maps.items():
            self._check_cancelled()
            item = current.get(name)
            label = item['label'] if item else name
            if progress is not None:
                progress.begin_map(name, label)
            installed, worked = False, True
            builtin = BY_ID.get(name)
            if builtin is not None and builtin.native and (item is None or item['contentHash'] != fingerprint):
                # A retail map comes with the game: there is nothing to install from a ZIP, so it is already
                # there, never "not installed" (#1106). Its own server version still goes through sync_map below.
                result['skipped'].append(label)
                worked = False
            elif item is None or item['contentHash'] != fingerprint:
                try:
                    with self._map_times(name, 'zip'):
                        restored = self._paused_for_joins(
                            lambda: self._restore_archive_map(archive, name, fingerprint))
                except (CommunityError, OSError, ValueError) as exc:
                    self._check_cancelled()
                    result['rejected'].append(f'{label}: {exc}')
                else:
                    if restored is None:
                        deferred.append((name, item))
                        if progress is not None:
                            progress.defer()  # counted again when the Store pass below takes it
                        continue
                    elif restored:
                        result.setdefault('restored', []).append(label)
                    else:
                        result['skipped'].append(label)
                        worked = False
            elif name in downloaded:
                result['skipped'].append(item['label'])
                worked = False
            else:
                try:
                    self._paused_for_joins(
                        lambda: self.sync_map(name, fingerprint, item['manifestHash'], archive=archive))
                except CommunityError as exc:
                    self._check_cancelled()
                    result['rejected'].append(f"{item['label']}: {exc}")
                else:
                    result['installed'].append(item['label'])
                    installed = True
            if progress is not None:
                progress.end_map(installed=installed, worked=worked)
        if deferred:
            self._preload_archive_maps(archive, deferred, result, ages)
        return result

    def _restore_archive_map(self, archive, name, fingerprint):
        """Use only cooked hashes from a previously verified session, never ZIP metadata."""
        package = None
        seen = set()
        for path in self._receipt_paths(name):
            self._check_cancelled()
            key = None if path.name == f'map-{name}.json' else path.stem[-64:]
            receipt = self._receipt(name, key)
            if not receipt or receipt['revision'] in seen:
                continue
            revision = receipt['revision']
            seen.add(revision)
            try:
                if package is None:
                    with self._timed('package'):
                        package = json.loads((self.package / 'package-manifest.json').read_bytes())
                with self._timed('session read'):
                    _, (rows, sources, catalog, _) = self._cached_session(revision, package)
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                continue
            if catalog != {name: fingerprint}:
                continue
            # Historical content may seed the shared cache, but only a host can
            # select a map version. Leave both current and versioned receipts alone.
            cooked = [row for key, row in rows.items() if sources[key] is None and COOKED_PATH.fullmatch(key)]
            if not cooked:
                return False
            counts = {}
            placed = self._cache_archive_cooked_map(archive, cooked, restore=(revision, name, receipt['manifestHash']),
                                                    counts=counts)
            if counts.get('missing'):
                # The ZIP names this version but lacks some of its files: like sync_map, the map is not installed,
                # and the files it placed stay for the join (#1110). "Other version in the ZIP" is only for maps
                # whose server version differs from the ZIP's (_preload_archive_maps).
                raise CommunityError(MAP_ZIP_PARTIAL.format(missing=counts['missing'], total=counts['total']))
            return placed
        return None

    def _store_map_document(self, base, key, *, expected_hash=None):
        self._check_cancelled()
        request = urllib.request.Request(base + key, headers={'User-Agent': STORE_AGENT})
        with self._timed('store'), self.store_open(request, timeout=STORE_TIMEOUT) as response:
            if response.status != 200:
                raise ValueError('The Store map catalog is unavailable.')
            raw = bounded_read(response)
        if expected_hash is not None and sha256_bytes(raw) != expected_hash:
            raise ValueError('The released Store map manifest failed verification.')
        return json.loads(raw)

    def _content_release(self):
        """Use the running Starter's release for both map and sound pack compatibility."""
        from release_contract import RELEASE_FILE, read_release_file

        try:
            release = read_release_file((self.package / RELEASE_FILE).read_bytes())
        except (OSError, ValueError):
            return 'stable', None
        return release['channel'], release['version']

    def _preload_archive_maps(self, archive, deferred, result, ages=None):
        from release_channel import content_index
        from release_contract import version_key

        with self.store_lock:
            store = self.pack_store
        released = {}
        if store is not None:
            url, prefix = store
            base = url + '/' + (prefix + '/' if prefix else '')
            release_channel, version = self._content_release()
            index_key = content_index(release_channel)
            channel = 'test' if release_channel == 'test' else 'production'
            client_version = version_key(version) if version is not None else None
            try:
                self._import_step('reading the Store catalog')
                index = self._store_map_document(base, index_key)
                if (not isinstance(index, dict) or type(index.get('format')) is not int
                        or index['format'] != 1 or index.get('channel') != channel
                        or not isinstance(index.get('items'), list) or len(index['items']) > 1024):
                    raise ValueError('Invalid Store release catalog.')
                wanted = {name.casefold() for name, _ in deferred}
                for row in index['items']:
                    if (isinstance(row, dict) and row.get('kind') == 'map'
                            and isinstance(row.get('id'), str) and row['id'].casefold() in wanted):
                        identity = row['id'].casefold()
                        if identity in released:
                            raise ValueError('Duplicate map in the Store release catalog.')
                        released[identity] = row
            except (OSError, ValueError, RecursionError, http.client.HTTPException):
                self._check_cancelled()
                released.clear()
        progress = self.importing
        for name, host in deferred:
            self._check_cancelled()
            label = host['label'] if host is not None else name
            if progress is not None:
                progress.begin_map(name, label)
            row = released.get(name.casefold())
            version = row.get('version') if row else None
            key = f'maps/{name}/{version}.json'
            if (row is None or row['id'] != name or row.get('released') is not True
                    or not isinstance(version, str) or not STORE_MAP_VERSION.fullmatch(version)
                    or not valid_sha(row.get('manifestSha256'))
                    or row.get('manifest') not in (key, (prefix + '/' if prefix else '') + key)):
                result['rejected'].append(f'{label}: No matching released Store version was available.')
                if progress is not None:
                    progress.end_map(worked=False)
                continue
            cached, counts = True, {}
            try:
                with self._map_times(name, 'zip'):
                    cached = self._paused_for_joins(lambda: self._preload_archive_map(
                        archive, row, name, version, base, key, client_version, counts))
            except (OSError, ValueError, KeyError, RecursionError, http.client.HTTPException, CommunityError) as exc:
                self._check_cancelled()
                result['rejected'].append(f'{label}: {exc}')
            else:
                missing, total = counts.get('missing', 0), counts.get('total', 0)
                if missing:
                    # The server has another version than the ZIP: its own line, not an error (#1110).
                    have = total - missing
                    age = (ages or {}).get(name)
                    label = f'{label} ({age} in the ZIP)' if age else label
                    result.setdefault('other version', []).append(
                        f'{label}: {have:,} of {total:,} files from the ZIP, the rest downloads when you join'
                        if have else f'{label}: no files in common with the ZIP, it downloads when you join')
                    print(f'MAP_IMPORT|other version|{name}|missing={missing}|of={total}', flush=True)
                elif cached:
                    result.setdefault('preloaded', []).append(f'{label} {version}')
                else:
                    result['skipped'].append(f'{label} {version}')
            if progress is not None:
                progress.end_map(worked=bool(cached))

    def _preload_archive_map(self, archive, row, name, version, base, key, client_version, counts=None):
        """Seed one released Store map's cooked files from the ZIP; True when files were added."""
        from release_contract import version_key

        minimum = row['minClientVersion']
        if minimum is not None and (client_version is None or client_version < version_key(minimum)):
            raise ValueError('This Store map needs a newer Starter.')
        self._import_step('getting the file list from the Store')
        manifest = self._store_map_document(base, key, expected_hash=row['manifestSha256'])
        if (not isinstance(manifest, dict) or type(manifest.get('format')) is not int
                or manifest['format'] != 1 or manifest.get('kind') != 'map'
                or manifest.get('id') != name or manifest.get('version') != version
                or not isinstance(manifest.get('files'), list)):
            raise ValueError('Invalid released Store map manifest.')
        # The Store can verify cooked blobs in advance. Only the session
        # manifest can supply map configuration, Lua, and launch authority.
        cooked = [file for file in manifest['files'] if isinstance(file, dict)
                  and isinstance(file.get('path'), str) and COOKED_PATH.fullmatch(file['path'])]
        return self._cache_archive_cooked_map(archive, cooked_rows(cooked).values(), counts=counts)

    def _cache_archive_cooked_map(self, archive, rows, *, restore=None, counts=None):
        """Place the map's cooked files the ZIP has; True when files were added.

        counts, a dict, gets 'missing' and 'total': files the ZIP doesn't have are left for the join (#1110)."""
        with self._timed_locks():
            pending = {}
            rows = list(rows)
            self._import_step('checking files')
            folder = self.session_path('store-downloads.sqlite3').parent
            with self._timed('lookup'):
                names = folder_names(folder)
            for checked, row in enumerate(rows, 1):
                self._check_cancelled()
                sha = row['sha256']
                with self._timed('lookup'):
                    name = sha + '.asset'
                    if name in names:
                        path = self.session_path(name)
                        exists = path.is_file()
                    else:
                        path, exists = folder / name, False
                with self._timed('verify'):
                    present = exists and path.stat().st_size == row['bytes'] and digest(path) == sha
                if not present:
                    pending[sha] = (row, path)
                self.progress = (checked, len(rows))
            if counts is not None:
                counts.update(missing=0, total=len(rows))
            if not pending:
                return False
            folder.mkdir(parents=True, exist_ok=True)
            try:
                missing = self._fetch_pending(list(pending.values()), archive, self._check_cancelled,
                                              session=True, optional_paths=frozenset(), folder=folder,
                                              archive_only=True, names=names)
                if counts is not None:
                    counts['missing'] = len(missing)
                absent = {row['sha256'] for row in missing}
                placed = [sha for sha in pending if sha not in absent]
                for sha in placed:
                    self._record_store_asset(pending[sha][1], sha)
                if restore and not missing:
                    self._flush_store_assets()
                    self._touch_store_revision(*restore, {row['sha256'] for row in rows})
                    self.local_version += 1
                else:
                    self._keep_assets(placed)  # no receipt refers to them until the map's join (#1110)
                    self._flush_store_assets()
                return bool(placed)
            finally:
                self.progress = None

    @contextmanager
    def _host_sound(self, channel, key, check):
        from sound_packs import SoundPackError
        if channel not in ('production', 'test') or (key != 'index.json' and not SHA.fullmatch(key)):
            raise SoundPackError('Invalid sound mirror request.')
        route = FILE_ROUTE + 'sound/' + channel + '/' + key
        for attempt in range(4):
            check()
            with closing(self._connection()) as connection:
                connection.request('GET', route, headers=self.lobby.request_headers())
                with connection.getresponse() as response:
                    if response.status == 200:
                        if key == 'index.json':
                            yield response
                        else:
                            if (response.getheader('Content-Type') != 'application/octet-stream'
                                    or response.getheader('Content-Encoding') != 'gzip'):
                                raise SoundPackError('Unexpected sound mirror response.')
                            with gzip.GzipFile(fileobj=response) as stream:
                                # SoundPackSync verifies the uncompressed size and SHA-256.
                                stream.status, stream.length = 200, None
                                try:
                                    yield stream
                                except (EOFError, zlib.error) as exc:
                                    raise SoundPackError('Incomplete sound mirror response.') from exc
                        return
                    if response.status not in BUSY_STATUSES or attempt == 3:
                        raise SoundPackError('The host cannot supply this sound pack.')
                    delay = retry_after(response.getheader('Retry-After'))
            self.cancelled.wait(delay or attempt + 1)

    def _sound_pack_sync(self, store, *, mirror=False):
        from sound_packs import INDEX_CHANNELS, SoundPackCache, SoundPackSync

        channel, version = self._content_release()
        cache = SoundPackCache(self.workspace, INDEX_CHANNELS[channel])
        return SoundPackSync(store, cache, opener=self.pack_opener or self.store_open,
                             host_open=self._host_sound if mirror and self.lobby is not None else None,
                             cancelled=self.cancelled, client_version=version,
                             disk_reserve=DISK_RESERVE_BYTES, emit=lambda line: print(line, flush=True))

    def _import_archive_packs(self, archive, packs, result):
        from sound_packs import SoundPackError

        try:
            with self.lock, self._workspace_cache_lock():
                with self.store_lock:
                    store = self.pack_store
                if store is None:
                    raise SoundPackError('This server does not advertise a content store.')
                sync = self._sound_pack_sync(store)
                sync.import_archive(packs, partial(self._import_archive_asset, archive), result)
        except (SoundPackError, OSError, http.client.HTTPException) as exc:
            self._check_cancelled()
            result['rejected'].extend(f'{pack} {version}: {exc}' for pack, version in packs.items())

    def sync_map(self, map_id, fingerprint, manifest_hash=None, *, obsolete=None, notice_target=None, archive=None):
        if not valid_id(map_id) or not valid_sha(fingerprint):
            raise CommunityError('The server did not provide a valid map version.')
        with self._map_times(map_id, 'zip' if archive is not None else 'join'):
            return self._sync_map(map_id, fingerprint, manifest_hash, obsolete=obsolete,
                                  notice_target=notice_target, archive=archive)

    def _sync_map(self, map_id, fingerprint, manifest_hash, *, obsolete, notice_target, archive):
        with self._timed_locks():
            try:
                self.notice_target = notice_target
                self.notice_active = True
                self.status = 'Checking selected map…'
                self._check_cancelled()
                if obsolete and obsolete():
                    raise CommunityError('The lobby selected another map.')
                if manifest_hash is None:
                    metadata = next((row for row in self.map_index() if row['id'] == map_id), None)
                    if metadata is None or metadata['contentHash'] != fingerprint:
                        raise ValueError('The selected map changed. Refresh the server list and try again.')
                    manifest_hash = metadata['manifestHash']
                if not valid_sha(manifest_hash):
                    raise ValueError('Invalid map manifest hash.')
                with self._timed('package'):
                    package = json.loads((self.package / 'package-manifest.json').read_bytes())
                receipt = self._receipt(map_id, manifest_hash)
                raw = None
                if receipt and receipt['manifestHash'] == manifest_hash:
                    try:
                        raw, (rows, sources, catalog, _) = self._cached_session(receipt['revision'], package)
                    except (OSError, ValueError, TypeError, KeyError):
                        pass
                    if raw is not None and catalog != {map_id: fingerprint}:
                        raw = None
                if raw is None:
                    self._import_step('getting the file list from the server')
                    remote = self._session_document(map_id, fingerprint, manifest_hash, package)
                    rows, sources, _, _ = overlay(package, remote)
                    raw = encode(remote)
                    if len(raw) > MAX_MANIFEST:
                        raise ValueError('The combined map manifest exceeds its size limit.')
                revision = sha256_bytes(raw)
                assets = self._cache_revision(rows, sources, revision, raw, session=True, obsolete=obsolete,
                                              optional_paths=optional_paths(raw),
                                              selected_archive=archive)
                record = encode({'revision': revision, 'manifestHash': manifest_hash})
                self._store(self.session_path(f'map-{map_id}-{manifest_hash}.json'), record)
                self._store(self.session_path(f'map-{map_id}.json'), record)  # Last synced, for older Starters.
                self._touch_store_revision(revision, map_id, manifest_hash, assets)
                self.local_version += 1
                if archive is None:
                    if receipt is None or receipt['revision'] != revision or receipt['manifestHash'] != manifest_hash:
                        self.cleanup_requested.set()
                    self.sync_sound_packs(map_id, rows, sources)
                    self.prefetch_asset_pack_models(map_id, rows, sources)
                self.status = 'Map ready.'
                return revision
            except (OSError, ValueError, TypeError, KeyError, EOFError, http.client.HTTPException, zlib.error) as exc:
                self.status = 'Map check paused. ' + str(exc)
                raise CommunityError('Map update failed. ' + str(exc)) from exc
            except CommunityError as exc:
                self.status = 'Map check paused. ' + str(exc)
                raise
            finally:
                self.notice_active = False
                self.progress = None

    def sync_sound_packs(self, map_id, rows, sources):
        """Fetch optional sound packs for the map, leaving retail audio for unavailable categories."""
        name = f'lua/{map_id}/objectives.lua'
        row = rows.get(name)
        with self.store_lock:
            store = self.pack_store
        if row is None or store is None:
            return None
        try:
            from sound_packs import requested_set
            path = self.session_path(row['sha256'] + '.asset') if sources[name] is None else self.package / sources[name]
            with path.open('rb') as stream:
                raw = stream.read(row['bytes'] + 1)
            if len(raw) != row['bytes'] or sha256_bytes(raw) != row['sha256']:
                raise ValueError('The cached map objectives changed.')
            sound_set = requested_set(raw)
            if sound_set is None:
                return None
            self.status = f'Checking {sound_set} sound packs…'
            return self._sound_pack_sync(store, mirror=True).sync(sound_set)
        except Exception as exc:  # noqa: BLE001 - a pack failure only means retail T3 sounds
            print(f'SOUND_PACK_UNAVAILABLE|map={map_id}|reason={type(exc).__name__}: {exc}', flush=True)
            return None

    def prefetch_asset_pack_models(self, map_id, rows, sources):
        """Start installing the cooked models of the packs a map names, at the channel index's version (#614).

        It only starts background threads: the map sync and the join never wait for a model."""
        # FIX(asset-pack-model-never-blocks) #614
        # Depends on: asset_packs.install_in_background returning at once; the index listing each released pack.
        name = f'lua/{map_id}/objectives.lua'
        row = rows.get(name)
        with self.store_lock:
            store = self.pack_store
        if row is None or store is None:
            return []
        try:
            import asset_pack_contract as apc
            from asset_packs import MAX_INDEX, _read_document, index_model, install_in_background
            from sound_packs import INDEX_CHANNELS
            path = self.session_path(row['sha256'] + '.asset') if sources[name] is None else self.package / sources[name]
            with path.open('rb') as stream:
                raw = stream.read(row['bytes'] + 1)
            if len(raw) != row['bytes'] or sha256_bytes(raw) != row['sha256']:
                raise ValueError('The cached map objectives changed.')
            ids, _ = apc.requested(raw.decode('utf-8'))
            if not ids:
                return []
            channel, version = self._content_release()
            opener = self.pack_opener or self.store_open
        except Exception as exc:  # noqa: BLE001 - a model failure only means the retail look
            print(f'ASSET_PACK_MODEL_UNAVAILABLE|map={map_id}|reason={type(exc).__name__}: {str(exc)[:200]}', flush=True)
            return []

        def run():  # the index read is a network call too: it runs off the sync and join path
            try:
                index = _read_document(store, opener, f'index/{INDEX_CHANNELS[channel]}.json', MAX_INDEX)
                for pack_id in ids:
                    found = index_model(index, pack_id, version)
                    if found is None:
                        print(f'ASSET_PACK_MODEL_UNAVAILABLE|id={pack_id}|reason=not in the {channel} index',
                              flush=True)
                        continue
                    install_in_background(self.workspace, pack_id, found[0], store=store, opener=opener,
                                          manifest_sha256=found[1], emit=lambda line: print(line, flush=True))
            except Exception as exc:  # noqa: BLE001 - a model failure only means the retail look
                print(f'ASSET_PACK_MODEL_UNAVAILABLE|map={map_id}|reason={type(exc).__name__}: {str(exc)[:200]}',
                      flush=True)
        thread = threading.Thread(target=run, name='asset-pack-model-index', daemon=True)
        thread.start()
        return [thread]

    def install_announced_models(self, announcement):
        """Start installing the model of each announced pack at exactly its announced version; never waits."""
        from asset_packs import install_in_background

        with self.store_lock:
            store = self.pack_store
        started = []
        for row in announcement.get('packs', ()) if store is not None else ():
            try:
                thread = install_in_background(self.workspace, row['id'], row['version'], store=store,
                                               opener=self.pack_opener or self.store_open,
                                               pack_json={'sha256': row['sha256'], 'bytes': row['bytes']},
                                               emit=lambda line: print(line, flush=True))
            except Exception as exc:  # noqa: BLE001 - a model failure only means the retail look
                print(f'ASSET_PACK_MODEL_UNAVAILABLE|id={row.get("id")}|reason={type(exc).__name__}', flush=True)
                continue
            if thread is not None:
                started.append(thread)
        return started

    def _host_asset_pack(self, sha, length):
        """One pack.json from the host's lobby file route (gzip, like map files); SHA-256 is checked by the caller."""
        for attempt in range(4):
            self._check_cancelled()
            with closing(self._connection()) as connection:
                connection.request('GET', FILE_ROUTE + sha, headers=self.lobby.request_headers())
                with connection.getresponse() as response:
                    if response.status == 200:
                        if (response.getheader('Content-Type') != 'application/octet-stream'
                                or response.getheader('Content-Encoding') != 'gzip'):
                            raise ValueError('Unexpected asset pack response from the host.')
                        with gzip.GzipFile(fileobj=response) as stream:
                            return stream.read(length + 1)
                    if response.status not in BUSY_STATUSES or attempt == 3:
                        return None
                    delay = retry_after(response.getheader('Retry-After'))
            self.cancelled.wait(delay or attempt + 1)
        return None

    def fetch_asset_packs(self, announcement):
        """Cache and verify the exact pack.json files a match announced (#614); CommunityError refuses the join."""
        from asset_packs import AssetPackRefused, fetch

        with self.store_lock:
            store = self.pack_store
        try:
            result = fetch(announcement, self.workspace, store=store, store_open=self.pack_opener or self.store_open,
                           host_get=self._host_asset_pack if self.lobby is not None else None,
                           check=self._check_cancelled, emit=lambda line: print(line, flush=True))
            # FIX(asset-pack-fleet-fallback) #613
            # Depends on: vehicle_assets requiring a verified cook only for explicitly enabled fleets.
            if any(row['id'] == 'T2-VEH' for row in announcement['packs']):
                import vehicle_assets
                vehicle_assets.fetch_t2(announcement, self.workspace, store=store,
                                        store_open=self.pack_opener or self.store_open,
                                        release=self._content_release(), check=self._check_cancelled)
            elif any(row['id'] == 'TA-VEH' for row in announcement['packs']):
                import vehicle_assets
                vehicle_assets.fetch(announcement, self.workspace, store=store, store_open=self.pack_opener or self.store_open,
                                     check=self._check_cancelled, emit=lambda line: print(line, flush=True))
        except (AssetPackRefused, ValueError, OSError, http.client.HTTPException) as exc:
            raise CommunityError(str(exc)) from exc
        self.install_announced_models(announcement)  # beside the join, never in front of it
        return result

    def prefetch(self, target):
        """Keep only the latest lobby selection when members switch maps."""
        with self.prefetch_lock:
            self.prefetch_target = target
            if target is not None and (self.prefetch_thread is None or not self.prefetch_thread.is_alive()):
                self.prefetch_thread = threading.Thread(target=self._prefetch_loop, name='lobby-map-sync', daemon=True)
                self.prefetch_thread.start()

    def _prefetch_loop(self):
        while True:
            with self.prefetch_lock:
                target = self.prefetch_target
                if target is None:
                    self.prefetch_thread = None
                    return
            try:
                self.sync_map(*target, obsolete=lambda: self.prefetch_target != target, notice_target=target)
            except CommunityError:
                pass  # Joining rechecks this exact map and surfaces an actionable failure.
            with self.prefetch_lock:
                if self.prefetch_target == target:
                    self.prefetch_target = None

    def local_maps(self, index, *, on_row=None):
        # Receipts and assets are written atomically. Concurrent removal is
        # treated as a cache miss until the next local status refresh.
        package = json.loads((self.package / 'package-manifest.json').read_bytes())
        bundled_groups = None
        result = []
        # FIX(map-list-no-rehash) #1118: the Maps list checks a cache file with one lstat and the process digest
        # cache (verified_file_cache, used before too), without a path resolve per file (session_path and _matches
        # each resolved every file). The folder gets session_path's private-folder check once; lstat refuses a
        # link in it; missing files come from one folder listing (#1053). The check before a match is unchanged.
        # Depends on: verified_file_cache.digest keeping a hash only while the file's identity is the same and the
        # file isn't racy (#1348); session_path refusing a linked or shared cache folder.
        folder = self.session_path('store-downloads.sqlite3').parent
        names = folder_names(folder)

        def unchanged(path, length, sha, cached):
            if not cached:
                return self._matches(path, length, sha)
            try:
                info = os.lstat(path)
                return (stat.S_ISREG(info.st_mode) and info.st_size == length
                        and digest(path, resolved=True) == sha)
            except (OSError, ValueError):
                return False

        for row in index:
            # Only this server's version counts. Another server's version of the same map (test and stable are
            # both live) is not an older copy of this one, so it never shows as "Update available".
            receipt = self._receipt(row['id'], row['manifestHash'])
            state = 'Not downloaded'
            removable = any(path.is_file() for path in self._receipt_paths(row['id']))
            if receipt:
                try:
                    raw, (rows, sources, _, _) = self._cached_session(receipt['revision'], package)
                    optional = optional_paths(raw)
                    for name, item in rows.items():
                        if name in optional:
                            continue
                        cached = sources[name] is None
                        asset = item['sha256'] + '.asset'
                        if cached and asset not in names:
                            raise ValueError('Missing cached map file.')
                        path = folder / asset if cached else self.package / sources[name]
                        if not unchanged(path, item['bytes'], item['sha256'], cached):
                            raise ValueError('Missing cached map file.')
                    state = 'Downloaded'
                except (OSError, ValueError, TypeError, KeyError):
                    pass
            elif not row['hasObjectives'] and not row.get('hasMinimap') and self.bundled_catalog().get(row['id']) == row['contentHash']:
                if bundled_groups is None:
                    _, bundled_groups = map_groups(package)
                if all(unchanged(self.package / path, size, sha, False)
                       for path, (size, sha) in bundled_groups[row['id']].items()
                       if path.startswith('content/')):
                    state = 'Downloaded'
            checked = dict(row, state=state, removable=removable)
            result.append(checked)
            if on_row is not None:
                on_row(checked)
        return result

    @staticmethod
    def _matches(path, length, sha):
        try:
            return (path.resolve() == path and path.is_file()
                    and path.stat().st_size == length and digest(path) == sha)
        except OSError:
            return False

    def remove_map(self, map_id):
        if not valid_id(map_id):
            raise ValueError('Invalid map identity.')
        with self.lock, self._workspace_cache_lock():
            root = self.session_path(f'map-{map_id}.json').parent
            removed = set()
            retained = set()
            selected = []
            for path in root.glob('*.json'):
                if not valid_sha(path.stem):
                    continue
                with self.session_path(path.name).open('rb') as stream:
                    raw = bounded_read(stream)
                if sha256_bytes(raw) != path.stem:
                    raise ValueError('A cached map manifest changed. Download it again before removing map files.')
                doc = json.loads(raw)
                assets = {row['sha256'] for row in doc['files'] + doc['objectives'] if valid_sha(row['sha256'])}
                # Removing a map removes its optional files too: minimap picture and map sounds.
                assets.update(row['sha256'] for row in optional_rows(next(iter(doc['maps'])), doc))
                if map_id in doc['maps']:
                    selected.append(path)
                    removed.update(assets)
                else:
                    retained.update(assets)
            for path in self._receipt_paths(map_id):
                path.unlink(missing_ok=True)
            for path in selected:
                path.unlink(missing_ok=True)
            for sha in removed - retained:
                self.session_path(sha + '.asset').unlink(missing_ok=True)
            self.local_version += 1

    def refresh(self, *, required=None, recheck=False):
        with self.lock:
            if required and not recheck and self.current[1].get(required[0]) == required[1]:
                return self.current
            self._check_cancelled()
            self.notice_target = None
            self.notice_active = True
            self.status = 'Checking for map updates...'
            try:
                return self._refresh(required)
            except (OSError, EOFError, ValueError, TypeError, KeyError, http.client.HTTPException, zlib.error) as exc:
                self.status = 'Map check paused. ' + str(exc)
                raise CommunityError('Map update failed. ' + str(exc)) from exc
            except CommunityError as exc:
                self.status = 'Map check paused. ' + str(exc)
                raise
            finally:
                self.notice_active = False
                self.progress = None

    def _refresh(self, required):
        package = json.loads((self.package / 'package-manifest.json').read_bytes())
        remote = self._inventory()
        rows, sources, catalog, _ = overlay(package, remote)
        if required and catalog.get(required[0]) != required[1]:
            raise CommunityError('The server map version changed. Refresh the lobby and try again.')
        if 'objectives' not in remote and catalog == self.bundled_catalog():
            self.current = (None, catalog)
        else:
            raw = encode(remote)
            revision = hashlib.sha256(raw).hexdigest()
            if self.current[0] != revision:
                self._cache_revision(rows, sources, revision, raw)
            self.current = (revision, catalog)
        self.status = 'Maps up to date.'
        return self.current

    def _cache_revision(self, rows, sources, revision, raw, *, session=False, obsolete=None, optional_paths=frozenset(),
                        selected_archive=None):
        def check():
            self._check_cancelled()
            if obsolete and obsolete():
                raise CommunityError('The lobby selected another map.')

        needed = {row['sha256']: row for name, row in rows.items()
                  if sources[name] is None and name not in optional_paths}
        for name in optional_paths:
            needed.setdefault(rows[name]['sha256'], rows[name])
        manifest_path = cache_path(self.workspace, revision + '.json', session=session)
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        pending = []
        self._import_step('checking files')
        folder = manifest_path.parent
        with self._timed('lookup'):
            names = folder_names(folder)
        for checked, (sha, row) in enumerate(needed.items(), 1):
            check()
            # 'lookup' is finding the file, 'verify' its size and SHA-256, so MAP_TIME tells a slow folder lookup
            # from hashing files that are already there (#1053).
            with self._timed('lookup'):
                name = sha + '.asset'
                if name in names:
                    path = cache_path(self.workspace, name, session=session)
                    exists = path.is_file()
                else:
                    path, exists = folder / name, False
            with self._timed('verify'):
                present = exists and path.stat().st_size == row['bytes'] and digest(path) == sha
            if not present:
                pending.append((row, path))
            if session:
                self.progress = (checked, len(needed))
        if pending:
            with ExitStack() as stack:
                archive = selected_archive if selected_archive is not None else stack.enter_context(
                    shared_map_zip(self.package))
                missing = self._fetch_pending(pending, archive, check, session=session, optional_paths=optional_paths,
                                              folder=manifest_path.parent, archive_only=selected_archive is not None,
                                              names=names)
                if missing:
                    # The ZIP names the server's version but lacks some of its files: not installed, the placed
                    # files stay for the join. Maps whose server version differs go under "Other version" (#1110).
                    raise CommunityError(MAP_ZIP_PARTIAL.format(missing=len(missing), total=len(needed)))
        check()
        self._store(manifest_path, raw)
        return needed.keys()

    def _fetch_pending(self, pending, archive, check, *, session, optional_paths, folder, archive_only=False,
                       names=None):
        """Place every pending asset with DOWNLOAD_WORKERS at a time (T3BackEndServer#277).

        Each file is still size- and SHA-256-checked before it is installed. The first failure or a cancel stops
        the other workers at their next check, and that error is raised once they have all stopped. The optional
        files (a minimap, map sounds) may each fail on their own without stopping the rest."""
        not_in_zip = []
        if archive_only:
            # FIX(zip-map-precheck) #1110: before anything is unpacked, the ZIP's list of names and sizes says which
            # files it has. A map whose server version is newer takes every file it shares with the ZIP, and the
            # rest are left for the join. Before, the first missing file failed the map after thousands of others.
            # Depends on: _archive_entry applying the same name, size and format rules as _import_archive_asset.
            not_in_zip = [item for item in pending if item[0]['path'] not in optional_paths
                       and self._archive_entry(archive, item[0]) is None]
            if not_in_zip:
                left_out = {id(item) for item in not_in_zip}
                pending = [item for item in pending if id(item) not in left_out]
                if not pending:
                    return [row for row, _ in not_in_zip]
        total = len(pending)
        times = self._times()
        self._import_step('unpacking files' if archive_only else 'downloading files')
        state = {'done': 0, 'started': 0, 'remaining': sum(row['bytes'] for row, _ in pending if row['path'] not in optional_paths)}
        state_lock, stop = threading.Lock(), threading.Event()
        created = []
        # names: the destination folder's listing from the check before, so a file known to be missing is never
        # looked up again (#1053). None means look each one up.
        with self._timed('lookup'):
            previous_names = folder_names(cache_path(self.workspace, 'x').parent) if session else frozenset()

        def missing(path):
            return path.name not in names if names is not None else not path.exists()

        def worker_check():
            if stop.is_set():
                raise CommunityError('Map download stopped.')
            check()

        def fetch_asset(row, path):
            if archive is not None and self._import_archive_asset(archive, row, path, check=worker_check):
                return
            if archive_only:
                raise CommunityError('A required file is missing from the ZIP or failed verification.')
            self._download(row, path, check=worker_check, names=names)

        def place(row, path):
            with self._working_for(times):
                place_timed(row, path)

        def place_timed(row, path):
            worker_check()
            with state_lock:
                state['started'] += 1
                started = state['started']
            self.status = (f'Syncing map files ({started:,}/{total:,})…' if session
                           else f'Downloading map updates ({started:,}/{total:,} files)...')
            new_archive_file = archive_only and missing(path)
            linked = False
            previous_name = row['sha256'] + '.asset'
            previous = cache_path(self.workspace, previous_name) if previous_name in previous_names else None
            with self._timed('verify'):
                reusable = (previous is not None and previous.is_file()
                            and previous.stat().st_size == row['bytes'] and digest(previous) == row['sha256'])
            if reusable and missing(path):
                try:
                    with self._timed('install'):
                        os.link(previous, path)
                    linked = True
                except OSError:
                    pass
            if row['path'] in optional_paths:
                try:
                    if not linked and shutil.disk_usage(folder).free >= DISK_RESERVE_BYTES + row['bytes']:
                        fetch_asset(row, path)
                except (OSError, ValueError, EOFError, http.client.HTTPException, zlib.error, CommunityError):
                    worker_check()
            elif not linked:
                with state_lock, self._timed('disk space'):  # the bytes still to come, including other workers' files
                    if shutil.disk_usage(folder).free < DISK_RESERVE_BYTES + state['remaining']:
                        raise CommunityError('Free up space on the game workspace drive to download map updates.')
                if reusable:
                    with previous.open('rb') as incoming:
                        self._write_asset(incoming, path, row['sha256'], row['bytes'], check=worker_check)
                else:
                    fetch_asset(row, path)
            with state_lock:
                if new_archive_file and path.is_file():
                    created.append(path)
                if row['path'] not in optional_paths:
                    state['remaining'] -= row['bytes']
                state['done'] += 1
                done = state['done']
                self.progress = (done, total)
                if self.status == HOST_DOWNLOAD_WAIT:
                    self.status = (f'Syncing map files ({done:,}/{total:,})…' if session
                                   else f'Downloading map updates ({done:,}/{total:,} files)...')

        self.progress = (0, total)
        failure = None
        finished, watcher = threading.Event(), None
        if times is not None:
            print(f'MAP_DOWNLOAD|start|{times.map_id}|files={total}|bytes={state["remaining"]}', flush=True)
            watcher = threading.Thread(target=self._watch_progress,
                                       args=(times, state, state_lock, total, session, finished),
                                       name='map-sync-progress', daemon=True)
            watcher.start()
        try:
            with ThreadPoolExecutor(max_workers=min(DOWNLOAD_WORKERS, total), thread_name_prefix='map-sync') as pool:
                futures = [pool.submit(place, row, path) for row, path in pending]
                for future in futures:
                    try:
                        future.result()
                    except BaseException as exc:  # noqa: B902 - re-raised below once every worker stopped
                        if (failure is None
                                or isinstance(failure, CommunityError) and str(failure) == 'Map download stopped.'):
                            failure = exc
                        stop.set()
        finally:
            finished.set()
            if watcher is not None:
                watcher.join(timeout=2)  # a status written after this returns is never overwritten by progress
            self._flush_store_assets()  # the files placed so far, also when the map stopped part way
        if failure is not None:
            # FIX(zip-keep-verified) #1110: the map has no new receipt, but every file it placed passed its size and
            # SHA-256 check, so it stays for the next try or the join's download. The ledger lists it as kept, so
            # the clean-up leaves it KEPT_ASSET_NS unless the cache is over its cap (zip-kept-files).
            # Depends on: _write_asset installing only verified files; _keep_created noting them in the ledger.
            self._keep_created(created)
            raise failure
        if not_in_zip:
            self._keep_created(created)  # the map stays without a receipt until its join fetches the rest
        return [row for row, _ in not_in_zip]

    def _keep_created(self, created):
        shas = [path.name[:-len('.asset')] for path in created]
        for path, sha in zip(created, shas, strict=True):
            self._record_store_asset(path, sha)
        self._keep_assets(shas)
        self._flush_store_assets()

    # FIX(map-download-progress) #1052: a map's files show the amount done and the speed, a stall is named on screen,
    # and launcher.log gets a MAP_PROGRESS line every PROGRESS_LOG_SECONDS.
    # Depends on: StepTimes.arriving called for every chunk read (_write_asset, _store_download); _fetch_pending
    # starting this watcher with the map's StepTimes and stopping it when the files are placed.
    def _watch_progress(self, times, state, state_lock, total, session, finished, *, clock=time.monotonic):
        megabyte = 1024 * 1024
        with state_lock:
            expected = state['remaining']
        began = last_change = clock()
        last_transfer, next_log = 0, began + PROGRESS_LOG_SECONDS
        while not finished.wait(1):
            now = clock()
            with times.lock:
                arrived, transferred = times.arrived, times.transferred
            if transferred != last_transfer:
                last_transfer, last_change = transferred, now
            idle, rate = now - last_change, transferred / max(now - began, 1)
            with state_lock:
                done = state['done']
            unit, divisor = ('KB', 1024) if 0 < arrived < megabyte else ('MB', megabyte)
            speed = f'{rate / megabyte:.1f} MB/s'
            if 0 < rate < megabyte / 10:
                speed = f'{rate / 1024:.1f} KB/s' if rate >= 1024 else f'{rate:.0f} B/s'
            detail = (f'{done:,}/{total:,} files, {arrived / divisor:,.0f} of {expected / divisor:,.0f} '
                      f'{unit}, {speed}')
            if self.status.startswith(FILE_PROGRESS):  # never over a host wait or another step's message
                if idle >= STALL_NOTICE_SECONDS:
                    self.status = f'No map data for {idle:.0f} s, still trying ({detail})…'
                else:
                    self.status = f"{'Syncing map files' if session else 'Downloading map updates'}: {detail}"
            if now >= next_log:
                print(f'MAP_PROGRESS|{times.map_id}|files={done}/{total}|bytes={arrived}/{expected}'
                      f'|rate={rate:.0f}|idle={idle:.0f}', flush=True)
                next_log = now + PROGRESS_LOG_SECONDS

    @staticmethod
    def _store(path, raw):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            with temporary.open('xb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())  # Never publish a zero-filled cache record after a crash (#427).
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
