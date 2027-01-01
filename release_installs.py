"""Side-by-side Starter releases that share one file store (T3BackEndServer#190).

Layout, next to the base ``Client Files`` folder of an install::

    objects/<sha256>          every file once, by content
    releases/<tag>/           a complete Client Files tree of hard links into objects/
    release-selection.json    the release the base Starter starts next

A second release therefore costs only the files that differ from what is already stored. Each release is
a full tree, so every module finds its runtime, client files and manifest exactly where it always has, and
each keeps its own forward-only update state. The base Starter is the chooser: it starts the selected
release; a Starter running inside ``releases/`` never redirects again.

Trust is GitHub releases only (DeadManWalking, Nov 29; T3BackEndServer#204, a different method can be
added later). A release's ``starter-install.json`` is fetched only from the org's GitHub release over HTTPS,
with redirects limited to GitHub's own hosts. It pins the content store address, the key of the release's
``client`` manifest in that store and the manifest's SHA-256. The manifest lists every file with its size
and SHA-256, and every downloaded file is checked against it, so files from the store are only ever trusted
through hashes that came from GitHub.
"""
import gzip
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import URLError
from zlib import error as DeflateError

from release_contract import CHANNELS, RELEASE_FILE, parse_tag, read_release_file

RELEASES = 'releases'
OBJECTS = 'objects'
SELECTION = 'release-selection.json'
INSTALL_RECORD = 'starter-install.json'
INSTALL_CHANNEL = 'windows-install-v1'
MAX_RECORD = 16384
MAX_MANIFEST = 16 * 1024 * 1024
MAX_FILE = 512 * 1024 * 1024
DOWNLOAD_WORKERS = 6  # release files fetched at once (T3BackEndServer#277)
PARALLEL_MAX_FILE = 64 * 1024 * 1024  # larger files are fetched one at a time: each is held in memory
MAX_FILES = 50000
MAX_LIFETIME = 3650 * 86400
RESERVE_BYTES = 1024 ** 3
SHA = re.compile(r'[0-9a-f]{64}')
PART = re.compile(r'[A-Za-z0-9_ ()\[\]+,=&@~-][A-Za-z0-9_ ()\[\]+,.=&@~-]{0,127}')


class InstallError(RuntimeError):
    pass


def certificate_failure_message(error):
    """Explain an HTTPS certificate failure without changing certificate validation."""
    while error is not None:
        if isinstance(error, ssl.SSLCertVerificationError):
            trust_help = ('Run Windows Update to refresh trusted root certificates and reopen Starter. '
                          'If the error persists, ask support to check ISRG Root X1 and any HTTPS inspection.')
            # OpenSSL: certificate not yet valid (9) or expired (10).
            if getattr(error, 'verify_code', None) in (9, 10):
                return ('The HTTPS certificate could not be verified for the current date. '
                        'In Windows Settings, open Time & language > Date & time. Turn on Set time '
                        'automatically, check the time zone, select Sync now, and reopen Starter. '
                        + trust_help)
            return 'Starter could not verify an HTTPS certificate. ' + trust_help
        error = error.reason if isinstance(error, URLError) else getattr(error, '__cause__', None)
    return None


def home(root):
    """The folder that holds objects/, releases/ and the selection, for a base or a release Starter."""
    root = Path(root).resolve()
    return root.parent.parent if root.parent.name == RELEASES else root.parent


def is_release_copy(root):
    return Path(root).resolve().parent.name == RELEASES


# Install record (from the GitHub release) -----------------------------------------

def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')


def read_record(raw):
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_RECORD:
        raise InstallError('The release install record is missing or too large.')
    try:
        record = json.loads(raw)
    except ValueError as exc:
        raise InstallError('The release install record is not valid JSON.') from exc
    fields = {'channel', 'tag', 'store', 'manifest', 'manifestSha256', 'issued'}
    if not isinstance(record, dict) or record.keys() != fields:
        raise InstallError('Unsupported release install record.')
    return record


def decode_record(raw, tag, *, now=None, install_channel=INSTALL_CHANNEL):
    """Check the starter-install.json of one release (fetched from its GitHub release) and return it."""
    record = read_record(raw)
    if record['channel'] != install_channel or record['tag'] != tag or parse_tag(tag) is None:
        raise InstallError('The install record belongs to another release.')
    store = urllib.parse.urlsplit(record['store']) if isinstance(record['store'], str) else None
    if (store is None or store.scheme != 'https' or not store.hostname or store.query or store.fragment
            or store.username or store.password):
        raise InstallError('The install record names an invalid content store.')
    if (not isinstance(record['manifest'], str) or not safe_path(record['manifest'])
            or not isinstance(record['manifestSha256'], str) or not SHA.fullmatch(record['manifestSha256'])):
        raise InstallError('The install record names an invalid manifest.')
    current = int(time.time() if now is None else now)
    if type(record['issued']) is not int or not current - MAX_LIFETIME <= record['issued'] <= current + 300:
        raise InstallError('The install record date is invalid.')
    return record


def safe_path(path):
    if not isinstance(path, str) or not 0 < len(path) <= 400 or '\\' in path or path.startswith('/'):
        return False
    return all(PART.fullmatch(part) and part not in ('.', '..') for part in path.split('/'))


def validate_manifest(raw, record, *, client_id=None):
    if len(raw) > MAX_MANIFEST or hashlib.sha256(raw).hexdigest() != record['manifestSha256']:
        raise InstallError('The release manifest does not match its GitHub release record.')
    manifest = json.loads(raw)
    if (not isinstance(manifest, dict) or manifest.get('kind') != 'client' or not isinstance(manifest.get('files'), list)
            or not 0 < len(manifest['files']) <= MAX_FILES):
        raise InstallError('Invalid client release manifest.')
    if client_id is not None:
        _, version = parse_tag(record['tag'])
        if (manifest.get('id'), manifest.get('version')) != (client_id, version):
            raise InstallError('The manifest belongs to another client platform or release.')
    seen = set()
    for row in manifest['files']:
        if (not isinstance(row, dict) or set(row) != {'path', 'bytes', 'sha256'} or not safe_path(row['path'])
                or type(row['bytes']) is not int or not 0 <= row['bytes'] <= MAX_FILE
                or not isinstance(row['sha256'], str) or not SHA.fullmatch(row['sha256'])):
            raise InstallError('Invalid client release manifest entry.')
        key = row['path'].casefold()
        if key in seen:
            raise InstallError(f'Duplicate path in the client release: {row["path"]}')
        seen.add(key)
    if RELEASE_FILE not in {row['path'] for row in manifest['files']}:
        raise InstallError(f'The client release has no {RELEASE_FILE}.')
    return manifest['files']


# Store and links ------------------------------------------------------------------

def _matches_file(path, sha, size):
    try:
        return path.is_file() and path.stat().st_size == size and _file_sha(path) == sha
    except OSError:
        return False


def _write_synced(path, data):
    """Flush and fsync before the caller renames: a crash must never publish zero-filled bytes (#427)."""
    with open(path, 'xb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def store_object(objects, sha, data):
    target = objects / sha
    if _matches_file(target, sha, len(data)):
        return target
    temporary = objects / f'.{sha}.{uuid.uuid4().hex}.tmp'
    try:
        _write_synced(temporary, data)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def link_or_copy(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, target)  # shares the bytes: a release costs only the files that differ
    except OSError:
        shutil.copyfile(source, target)  # no hard links on this volume


def _replace_link(source, target):
    temporary = target.with_name(f'.{uuid.uuid4().hex}.tmp')
    try:
        link_or_copy(source, temporary)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def installed(root):
    """Installed releases as {tag: folder}."""
    folder = home(root) / RELEASES
    result = {}
    if folder.is_dir():
        for path in folder.iterdir():
            if path.is_dir() and parse_tag(path.name) is not None and (path / RELEASE_FILE).is_file():
                result[path.name] = path
    return result


def seed_objects(top, wanted, *, seed_from=()):
    """Verify the shared store, seed it from installed files, and return the objects still needed.

    Reuse only files with the expected size and SHA-256. Try the base Starter and installed releases
    before downloading a missing or damaged object.
    """
    objects = top / OBJECTS
    needed = {sha: size for sha, size in wanted.items() if not _matches_file(objects / sha, sha, size)}
    if not needed:
        return needed
    trees = [path for path in top.iterdir() if path.is_dir() and path.name not in (RELEASES, OBJECTS)]
    releases = top / RELEASES
    if releases.is_dir():
        trees += [path for path in releases.iterdir() if path.is_dir() and not path.name.startswith('.')]
    for tree in (*seed_from, *trees):
        try:
            rows = json.loads((tree / 'package-manifest.json').read_bytes()).get('files', [])
        except (OSError, ValueError, AttributeError):
            continue
        for row in rows:
            sha = row.get('sha256') if isinstance(row, dict) else None
            if sha not in needed or not safe_path(str(row.get('path', ''))):
                continue
            source = tree / row['path']
            if not _matches_file(source, sha, needed[sha]):
                continue
            try:
                _replace_link(source, objects / sha)
            except OSError:
                continue
            del needed[sha]
        if not needed:
            break
    return needed


def _file_sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_release_name(path, tag):
    release = read_release_file(path.read_bytes())
    if release['client'] != tag:
        raise InstallError(f'The downloaded release says it is {release["client"]}, not {tag}.')


def _installed_release_is_intact(target, tag):
    # The local inventory is an offline fast path. Repairs always use the GitHub-pinned inventory.
    try:
        _verify_release_name(target / RELEASE_FILE, tag)
        with (target / 'package-manifest.json').open('rb') as stream:
            raw = stream.read(MAX_MANIFEST + 1)
        if len(raw) > MAX_MANIFEST:
            return False
        rows = json.loads(raw)['files']
        return 0 < len(rows) <= MAX_FILES and all(
            safe_path(row['path']) and _matches_file(target / row['path'], row['sha256'], row['bytes'])
            for row in rows
        )
    except (OSError, ValueError, KeyError, TypeError, InstallError):
        return False


# FIX(release-install-rename) #1137: Windows can briefly deny the final move of a verified release.
# Depends on: Windows rename refusing existing targets and install_into verifying a competing release.
def _finish_install(staging, target):
    if sys.platform != 'win32':
        return os.replace(staging, target)
    for delay in (.05, .1, .2, None):
        try:
            # A second installer can finish between the check and the move. Never replace its folder.
            os.rename(staging, target)
            return
        except PermissionError as error:
            if (getattr(error, 'winerror', None) != 5 or delay is None
                    or os.path.lexists(target) or not staging.is_dir()):
                raise
            time.sleep(delay)
            if os.path.lexists(target) or not staging.is_dir():
                raise


def _release_member_matches(target, row):
    member = target / row['path']
    if member.resolve() != member:
        raise InstallError('Cannot repair a release that contains linked paths.')
    return _matches_file(member, row['sha256'], row['bytes'])


def install(root, tag, *, fetch_record, fetch, reserve_bytes=RESERVE_BYTES, progress=None):
    """Make releases/<tag> from its GitHub release record, downloading only files not already stored."""
    return install_into(home(root), tag, fetch_record=fetch_record, fetch=fetch,
                        reserve_bytes=reserve_bytes, progress=progress)


def install_into(top, tag, *, fetch_record, fetch, reserve_bytes=RESERVE_BYTES, progress=None,
                 install_channel=INSTALL_CHANNEL, client_id=None, seed_from=(), required_files=()):
    """Install a hash-verified release into a platform's own object store."""
    target = top / RELEASES / tag
    existing = target.is_dir()
    if (existing and all((target / name).is_file() for name in required_files)
            and _installed_release_is_intact(target, tag)):
        return target
    record = decode_record(fetch_record(tag), tag, install_channel=install_channel)
    base = record['store'].rstrip('/')
    files = validate_manifest(fetch(f'{base}/{record["manifest"]}', MAX_MANIFEST), record, client_id=client_id)
    if not set(required_files).issubset(row['path'] for row in files):
        raise InstallError('The release manifest omits required Starter files.')
    objects = top / OBJECTS
    objects.mkdir(parents=True, exist_ok=True)
    if progress is not None:
        progress(0, None)  # checking which files this install already has
    needed = files
    if existing:
        needed = [row for row in files if not _release_member_matches(target, row)]
    missing = seed_objects(top, {row['sha256']: row['bytes'] for row in needed}, seed_from=seed_from)
    if progress is not None:
        progress(0, len(missing))
    need = sum(missing.values())
    if shutil.disk_usage(top).free < need + reserve_bytes:
        raise InstallError(f'Not enough disk space for {tag}: {need >> 20} MiB needed.')
    _fetch_objects(missing, base, objects, tag, fetch, progress)
    if existing:
        release_row = next((row for row in needed if row['path'] == RELEASE_FILE), None)
        release_file = objects / release_row['sha256'] if release_row else target / RELEASE_FILE
        _verify_release_name(release_file, tag)
        for row in needed:
            # Another installer may have repaired this file while the download was running.
            if not _release_member_matches(target, row):
                _replace_link(objects / row['sha256'], target / row['path'])
        # Check even the files that matched before the repair against this one pinned manifest.
        if not all(_release_member_matches(target, row) for row in files):
            raise InstallError('The installed release changed during repair. Try the update again.')
        return target
    staging = top / RELEASES / f'.staging-{uuid.uuid4().hex}'
    try:
        for row in files:
            link_or_copy(objects / row['sha256'], staging / row['path'])
        _verify_release_name(staging / RELEASE_FILE, tag)
        try:
            _finish_install(staging, target)
        except OSError:
            if not all(_release_member_matches(target, row) for row in files):
                raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return target


# Selection and launch -------------------------------------------------------------

KEEP = object()  # select(): leave the player's chosen channel as it is


def select(root, tag, *, channel=KEEP):
    """Make the base Starter start this release next (None: the base Starter itself).

    The file also keeps the player's chosen channel (#154, ``stable`` or ``test``), which only the Stable/Beta
    setting changes; picking a release keeps it. Older Starters read only ``tag`` and ignore ``channel``."""
    path = home(root) / SELECTION
    if channel is KEEP:
        channel = selected_channel(root)
    elif channel is not None and channel not in CHANNELS:
        raise InstallError('Invalid release channel.')
    if tag is not None and parse_tag(tag) is None:
        raise InstallError('Invalid release tag.')
    if tag is None and channel is None:
        path.unlink(missing_ok=True)
        return
    data = {'format': 1, 'tag': tag}
    if channel is not None:
        data['channel'] = channel
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        _write_synced(temporary, (json.dumps(data) + '\n').encode('utf-8'))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _selection(root):
    try:
        data = json.loads((home(root) / SELECTION).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) and data.get('format') == 1 else {}
    except (OSError, ValueError):
        return {}


def selected(root):
    tag = _selection(root).get('tag')
    return tag if parse_tag(tag) else None


def selected_channel(root):
    """The channel the player chose in Settings, or None when they never chose one."""
    channel = _selection(root).get('channel')
    return channel if channel in CHANNELS else None


def chosen_install(root):
    """The release folder the base Starter should start instead of itself, or None to run itself."""
    if is_release_copy(root):
        return None  # a release never redirects, so this cannot loop
    tag = selected(root)
    folder = installed(root).get(tag) if tag else None
    if folder is not None and not _installed_release_is_intact(folder, tag):
        print(f'Starting this Starter instead of {tag}: its installed files need repair.')
        return None
    return folder


def base_folder(root):
    """The base Starter (the Client Files the ZIP installed), seen from the base or from a release."""
    root = Path(root).resolve()
    if not is_release_copy(root):
        return root
    for path in sorted(home(root).iterdir()):
        if path.name not in (RELEASES, OBJECTS) and entry_script(path) is not None:
            return path
    raise InstallError('The base Starter folder is missing.')


# GitHub and the content store -----------------------------------------------------

AGENT = 'T3-Community-Starter/releases'  # r2.dev refuses Python's default User-Agent


def _get(url, limit, *, github, accept_gzip=False):
    import urllib.request
    from starter_update import GitHubRedirect

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            raise InstallError('Unexpected content store redirect.')

    from starter_tls import StarterHTTPSHandler
    opener = urllib.request.build_opener(GitHubRedirect() if github else NoRedirect(), StarterHTTPSHandler())
    headers = {'User-Agent': AGENT}
    if accept_gzip:
        headers['Accept-Encoding'] = 'gzip'
    try:
        with opener.open(urllib.request.Request(url, headers=headers), timeout=60) as response:
            if accept_gzip and response.headers.get('Content-Encoding', '').lower() == 'gzip':
                with gzip.GzipFile(fileobj=response) as decoded:
                    data = decoded.read(limit + 1)
            else:
                data = response.read(limit + 1)
    except (IncompleteRead, EOFError, gzip.BadGzipFile, DeflateError) as exc:
        raise OSError('The release download ended with an incomplete or invalid response.') from exc
    except OSError as exc:
        message = certificate_failure_message(exc)
        if message is not None:
            raise InstallError(message) from exc
        raise
    if len(data) > limit:
        raise InstallError('A release download is larger than allowed.')
    return data


def github_record(tag):
    """A release's install record from its GitHub release; STABLE asks for the newest stable."""
    from release_contract import asset_url, latest_stable_url
    url = latest_stable_url(INSTALL_RECORD) if tag == STABLE else asset_url(tag, INSTALL_RECORD)
    return _get(url, MAX_RECORD, github=True)


def _fetch_objects(missing, base, objects, tag, fetch, progress):
    """Fetch and store every missing object, DOWNLOAD_WORKERS at a time for files up to PARALLEL_MAX_FILE; larger
    files follow one at a time, since each is held in memory while it is checked (T3BackEndServer#277)."""
    from concurrent.futures import ThreadPoolExecutor
    lock, done = threading.Lock(), [0]

    def one(sha, size):
        # The record's store address includes any key prefix, so files are always at <store>/files/<sha>.
        data = fetch(f'{base}/files/{sha}', size)
        if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
            raise InstallError(f'A {tag} file failed its hash check.')
        store_object(objects, sha, data)
        with lock:
            done[0] += 1
            count = done[0]
        if progress is not None:
            progress(count, len(missing))

    small = [(sha, size) for sha, size in missing.items() if size <= PARALLEL_MAX_FILE]
    if small:
        with ThreadPoolExecutor(max_workers=min(DOWNLOAD_WORKERS, len(small)), thread_name_prefix='release') as pool:
            futures = [pool.submit(one, sha, size) for sha, size in small]
            try:
                for future in futures:
                    future.result()
            except BaseException:
                for future in futures:
                    future.cancel()  # files not started yet are skipped; the ones running finish or fail
                raise
    for sha, size in missing.items():
        if size > PARALLEL_MAX_FILE:
            one(sha, size)


def store_fetch(url, limit):
    """Read the store through its cached custom domain, then r2.dev if that fails (T3BackEndServer#277)."""
    from store_address import candidates
    addresses = candidates(url)
    for address in addresses[:-1]:
        try:
            return _get(address, limit, github=False)
        except (OSError, InstallError):
            pass
    return _get(addresses[-1], limit, github=False)


STABLE = 'stable'


def record_tag(raw):
    """The release a record (from GitHub's newest stable release) belongs to, after checking it."""
    tag = read_record(raw)['tag']
    decode_record(raw, tag)
    return tag


def switch_release(root, needed, *, fetch_record=github_record, fetch=store_fetch, progress=None):
    """Install (only what is missing) and select the release a server needs; return the folder to start.

    During a shortcut's launch-only channel nothing is selected: the folder starts directly, and a launch
    without the shortcut still opens the saved release."""
    from release_channel import launch_channel
    keep = launch_channel() is not None
    base = base_folder(root)
    if needed == STABLE:
        raw = fetch_record(STABLE)
        tag = record_tag(raw)
        base_release = None
        try:
            base_release = read_release_file((base / RELEASE_FILE).read_bytes())
        except (OSError, ValueError):
            pass
        if base_release is not None and base_release['client'] == tag:
            if not keep:
                select(root, None)  # the base install already is the newest stable
            return base
        fetch_record = lambda wanted: raw  # noqa: E731 - reuse the record just checked
    else:
        tag = needed
    folder = install(root, tag, fetch_record=fetch_record, fetch=fetch, progress=progress)
    if not keep:
        select(root, tag)
    return folder


# The Direct Starter (clan_wars_windows.pyw) and the older Community Starter (community_starter.pyw).
ENTRIES = ('clan_wars_windows.pyw', 'community_starter.pyw')
RECONNECT_SERVER_ENV = 'PHOENIX_STARTER_RECONNECT_SERVER'
STARTER_PAGE_ENV = 'PHOENIX_STARTER_OPEN_PAGE'
STARTER_PROFILE_ENV = 'PHOENIX_STARTER_PROFILE'
START_TIMES_ENV = 'PHOENIX_START_TIMES'  # the Linux Starter's own start times, for the launch log (start_mark)


def starter_profile():
    """The Starter's own profile folder: the player's key and saved choices.

    On Linux the in-game menu runs this Windows code inside Steam Proton, where LOCALAPPDATA is a folder of
    the Proton prefix. The Linux Starter names its native profile here (ubuntu_menu), so the player keeps one
    key and one set of choices in the menu and in the classic launcher."""
    explicit = os.environ.get(STARTER_PROFILE_ENV)
    if explicit and Path(explicit).is_absolute():
        return Path(explicit)
    return Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'Tribes3DirectStarter'


def entry_script(folder):
    """The Starter entry script of a Client Files folder, or None."""
    return next((Path(folder) / name for name in ENTRIES if (Path(folder) / name).is_file()), None)


SKIP_RELEASE_ENV = 'PHOENIX_STARTER_RELEASE_CHECKED'  # one restart, never saved


def with_status_window(work, *, title='Phoenix Rising', classic_button=True, tick=.2, initial=''):
    """Run ``work(report, cancelled)`` on a thread behind a small window that shows its latest line.

    ``report(None)`` hides the window: the game is on screen. Closing the window or its button asks the
    work to stop. Without a display the lines go to the console.

    ``report.ask(question, buttons)`` puts a question in this same window (#462: one window on launch) and
    returns the clicked button's index, the last one if the window was closed, or None without a display."""
    state = {'line': initial, 'done': False, 'ask': None}
    stop = threading.Event()
    window = None

    def report(line):
        state['line'] = line

    def ask(question, buttons):
        if window is None:
            return None
        asked = {'question': question, 'buttons': list(buttons), 'answer': None, 'event': threading.Event()}
        state['ask'] = asked
        while not asked['event'].wait(.1):
            if stop.is_set() or state['done']:
                return len(asked['buttons']) - 1
        return asked['answer']

    report.ask = ask

    def run():
        try:
            state['result'] = work(report, stop.is_set)
        except Exception as error:  # noqa: BLE001 - reported by the caller's thread
            state['error'] = error
        finally:
            state['done'] = True

    worker = threading.Thread(target=run, name='Phoenix menu wait')
    try:
        import tkinter as tk
        window = tk.Tk()
    except Exception:  # noqa: BLE001 - no Tk or no display: the console still says what is happening
        window = None
    if window is None:
        if initial:
            print(initial, flush=True)
        printed = initial
        worker.start()
        while not state['done']:
            if state['line'] and state['line'] != printed:
                printed = state['line']
                print(printed, flush=True)
            time.sleep(tick)
    else:
        window.title(title)
        window.configure(bg='#0d1927', padx=22, pady=18)
        window.resizable(False, False)
        label = tk.Label(window, text=initial, bg='#0d1927', fg='#eff7ff', wraplength=440, justify='left',
                         anchor='w', width=58)
        label.pack(fill='x')
        if classic_button:
            tk.Button(window, text='Open the classic launcher instead', command=stop.set).pack(
                anchor='w', pady=(14, 0))
        window.protocol('WM_DELETE_WINDOW', stop.set)
        visible = True
        asking = False
        raised_until = None

        def refresh():
            nonlocal visible, asking, raised_until
            if state['done']:
                window.destroy()
                return
            if raised_until is not None and time.monotonic() >= raised_until:
                window.attributes('-topmost', False)
                raised_until = None
            if asking:
                window.after(int(tick * 1000), refresh)
                return
            asked = state['ask']
            if asked is not None:
                asking = True
                state['ask'] = None
                label.configure(text=asked['question'])
                row = tk.Frame(window, bg='#0d1927')
                row.pack(anchor='w', pady=(14, 0))

                def answer(index):
                    nonlocal asking
                    asking = False
                    row.destroy()
                    asked['answer'] = index
                    asked['event'].set()

                for index, text in enumerate(asked['buttons']):
                    tk.Button(row, text=text, command=lambda index=index: answer(index)).pack(
                        side='left', padx=(0, 10))
                if not visible:
                    window.deiconify()
                    visible = True
                window.lift()
                window.after(int(tick * 1000), refresh)
                return
            line = state['line']
            if line is None and visible:
                window.withdraw()
                visible = False
            elif line is not None:
                label.configure(text=line)
                if not visible:
                    window.deiconify()
                    visible = True
            window.after(int(tick * 1000), refresh)

        if initial:
            # Paint before Steam can raise its own startup dialog (#477).
            window.update_idletasks()
            window.lift()
            window.attributes('-topmost', True)
            raised_until = time.monotonic() + 4
        worker.start()
        refresh()
        window.mainloop()
    worker.join()
    if 'error' in state:
        raise state['error']
    return state['result']


def built_as_release(root):
    """A Starter from a versioned release (it carries RELEASE.json) updates from GitHub releases only,
    never from the older signed Starter feed, which could replace release files with older ones."""
    return is_release_copy(root) or (Path(root) / RELEASE_FILE).is_file()


def start_chosen(root, *, popen=subprocess.Popen):
    """Base Starter: start the release the player switched to instead of itself. True when it was started.

    Any problem with the release store falls back to running this Starter, so a damaged releases/ folder can
    never lock a player out.
    """
    try:
        folder = chosen_install(root)
        if folder is None:
            return False
        launch_install(folder, popen=popen)
        return True
    except Exception as exc:  # noqa: BLE001 - always fall back to this Starter
        print(f'Starting this Starter instead of the selected release: {exc}')
        return False


def launch_install(folder, *, reconnect_server=None, popen=subprocess.Popen):
    """Start the Starter in a release folder with that release's own Python, detached from this one."""
    from server_group import SERVER_ID

    python = folder / 'python' / 'pythonw.exe'
    entry = entry_script(folder)
    if not python.is_file() or entry is None:
        raise InstallError(f'{folder.name} is not a complete Starter.')
    flags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    options = {}
    if isinstance(reconnect_server, str) and SERVER_ID.fullmatch(reconnect_server):
        # Carry only the server identity into the next process. No settings or invitations are changed.
        options['env'] = dict(os.environ, **{RECONNECT_SERVER_ENV: reconnect_server})
    return popen([str(python), str(entry)], cwd=str(folder), creationflags=flags, close_fds=True, **options)
