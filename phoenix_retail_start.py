"""Start the packaged retail Phoenix home in an owned Windows game process."""

import json
import os
from pathlib import Path
import re
import shutil
from threading import Event, Lock, Thread
import time
from uuid import uuid4

from release_installs import SKIP_RELEASE_ENV
from phoenix_retail_package import DIRECTORY, LINEUP, MANIFEST, verify

START_STAGE = re.compile(r'[a-z][a-z-]{0,39}')
RUNS_KEPT = 5
OWN_FOLDER_ENV = 'PHOENIX_MENU_OWN_FOLDER'  # =1: the menu stages a game folder of its own each start, as before #394
_start_origin = None


def start_mark(stage, *, earlier=(), clock=time.time, emit=None):
    """Write when one stage of the menu start was reached, so a slow start can be read from one log.

    A line is START_TIME|stage|UTC time|seconds since the first known time. The Linux Starter hands the
    times it measured before this process existed over in PHOENIX_START_TIMES; they are written first."""
    from datetime import datetime, timezone
    from release_installs import START_TIMES_ENV

    global _start_origin
    emit = emit or (lambda line: print(line, flush=True))
    try:
        now, marks = clock(), []
        if _start_origin is None:
            handed = [item.partition('=')[::2] for item in os.environ.get(START_TIMES_ENV, '').split(';')[:16]]
            for name, moment in (*handed, *earlier):
                try:
                    moment = None if isinstance(moment, bool) else float(moment)
                except (TypeError, ValueError):
                    continue
                # A time from before this start (or a broken one) would make every later figure meaningless.
                if moment is not None and START_STAGE.fullmatch(str(name)) and now - 86400 < moment <= now:
                    marks.append((moment, name))
            marks.sort()
        marks.append((now, stage))
        if _start_origin is None:
            _start_origin = marks[0][0]
        for moment, name in marks:
            written = datetime.fromtimestamp(moment, timezone.utc).isoformat(timespec='milliseconds')
            emit(f'START_TIME|{name}|{written}|{moment - _start_origin:.3f}')
    except (ArithmeticError, OSError, ValueError):
        pass  # the times are for reading afterwards; a start never fails over one


# What the player sees while the menu starts (#493): each step in plain words, with a count where one is
# known. Windows shows it in the Starting window; the Linux Proton end hands a teller that writes it to the
# native Starter's window.
_teller = None


def set_teller(teller):
    """Linux Proton end: ``teller(words, done, total)`` gets every step line; None restores the default."""
    global _teller
    _teller = teller


def tell(words, done=None, total=None):
    """Show the step the start is on. ``done`` of ``total`` gives a real bar; without them the window keeps its
    moving bar. Never raises: a start never fails over a status line."""
    if isinstance(total, int) and total > 0 and isinstance(done, int):
        words = f'{words}: {min(done, total)} of {total}'
    else:
        done = total = None
    try:
        if _teller is not None:
            _teller(words, done, total)
        elif os.name == 'nt':
            import starting_popup
            starting_popup.say(words, done=done, total=total)
    except Exception as exc:  # noqa: BLE001
        print(f'Start step not shown: {exc}', flush=True)


class following:
    """While a step runs, show the count ``read()`` returns as (done, total) every quarter second."""

    def __init__(self, words, read, *, interval=.25):
        self.words, self.read, self.interval = words, read, interval
        self.stop = Event()
        self.thread = Thread(target=self.run, name='Start step progress', daemon=True)

    def run(self):
        shown = None
        while not self.stop.wait(self.interval):
            try:
                value = self.read()
            except Exception:  # noqa: BLE001
                value = None
            if isinstance(value, tuple) and len(value) == 2 and value != shown:
                shown = value
                tell(self.words, *value)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()


BORDERLESS_ENV = 'PHOENIX_MENU_BORDERLESS'


def screen_size():
    import ctypes

    metrics = ctypes.windll.user32.GetSystemMetrics
    return metrics(0), metrics(1)


def window_commands(environ=None, *, size=screen_size, emit=print):
    """Extra console commands for the menu's window. PHOENIX_MENU_BORDERLESS=1 asks the engine for a
    borderless window the size of the screen in place of exclusive fullscreen.

    A comparison switch for Linux testers (Dec 11): it is off unless set, and not yet tried in game."""
    environ = os.environ if environ is None else environ
    if environ.get(BORDERLESS_ENV) != '1':
        return ''
    try:
        width, height = size()
    except (AttributeError, OSError, ValueError):
        return ''
    if type(width) is not int or type(height) is not int or not (640 <= width <= 16384 and 480 <= height <= 16384):
        return ''
    emit(f'Menu window: borderless {width}x{height} ({BORDERLESS_ENV}=1).', flush=True)
    return f',r.SetRes {width}x{height}wf'


RELAUNCH = 'relaunch.json'  # in the run folder: the menu closed its game to free a stale community file (#663)
# One asset pack's folder in a game: it holds exactly one version of that pack (T3BackEndServer#919).
PACK_FOLDER = re.compile(r'Topaz/Content/Community/AssetPacks/(?:T1|T2|TV|TA)/(?:BASE|VEH)/')
JOIN_START_SECONDS = 90  # from the match request until home starts connecting to the match
JOIN_LOAD_SECONDS = 240  # from the match request until the match world is up, once home is connecting
CANCEL = 'cancel.json'  # in the run folder: closes the owned game (the Linux Starter uses it too, ubuntu_menu)


def prune_menu_runs(runs, current, *, keep=RUNS_KEPT, emit=print):
    """Keep the logs of the newest few menu starts and remove the older run folders.

    Nothing removed them before, so they grew by one per start (110 on one PC, Dec 11). The caller holds
    the native resource gate, so no other menu is using one of them."""
    runs, current = Path(runs), Path(current)
    removed = 0
    try:
        if runs.is_symlink() or runs.is_junction():
            return 0
        older = sorted(((path.stat().st_mtime, path.name) for path in runs.iterdir()
                        if path != current and re.fullmatch(r'[0-9a-f]{32}', path.name)
                        and path.is_dir() and not path.is_symlink() and not path.is_junction()), reverse=True)
    except OSError:
        return 0
    for _, name in older[max(keep - 1, 0):]:  # the current start is one of the kept ones
        try:
            shutil.rmtree(runs / name)
            removed += 1
        except OSError:
            continue  # A file still open elsewhere; the next start tries again.
    if removed:
        emit(f'Menu logs: removed {removed} old run folder(s); the newest {keep} are kept.')
    return removed


def copy_note(lines, game, size):
    """One plain line when the kept game holds real copies in place of links to the Steam files, or None."""
    from client_preparation import gigabytes

    mode = next((line.split('|') for line in lines if line.startswith('BULK_STAGE|')), ('', ''))[1]
    try:
        counts = json.loads(next(line for line in lines if line.startswith('BULK_STAGE_SUMMARY|')).split('|', 1)[1])
    except (StopIteration, ValueError):
        counts = {}
    if mode == 'private_copy':
        return (f'This drive cannot link files to the Steam install, so Phoenix Rising keeps one copy of the game '
                f'({gigabytes(size)}) at {game}. It is made once and reused.')
    if counts.get('cache_hardlinks') or counts.get('cache_published_bytes'):
        return (f'The Steam library is on another drive, so Phoenix Rising keeps one copy of the game '
                f'({gigabytes(size)}) at {counts.get("cache_root")}. It is made once and reused.')
    return None


def _load_package(root):
    directory = (root / DIRECTORY).resolve(strict=True)

    def read(name, size):
        path = directory / name
        if path.resolve() != path or path.stat().st_size != size:
            raise ValueError('The retail menu install is incomplete.')
        return path.read_bytes()

    return verify((directory / MANIFEST).read_bytes(), read)


class ReleaseUpdateNeeded(Exception):
    """Unwind sign-in and release the native gate before installing a different code set."""

    def __init__(self, tag, server):
        super().__init__(tag)
        self.tag, self.server = tag, server


NATIVE_ASKS_ENV = 'PHOENIX_RELEASE_ASKED_NATIVE'  # Linux: the native Starter asks in its own window
UPDATE_BUTTONS = ('Update now', 'Not now')
NOTICE_SECONDS = 4.0


def confirm_release(current, tag, *, popup=None, message_box=None):
    """Ask before switching (#465), in the launch window the player already sees (#462): the Starting window
    on Windows, the native Starter's window on Linux. A message box only when neither can ask."""
    if os.environ.get(NATIVE_ASKS_ENV) == '1':
        return True  # ubuntu_menu.run_native asks in the same window before it installs anything
    question = f'The server uses {tag}. You have {current}. Update before TRIBES 3 starts?'
    if popup is None:
        import starting_popup as popup
    answer = popup.ask(question, UPDATE_BUTTONS)
    if answer is not None:
        return answer == 0
    if message_box is None:
        import ctypes
        message_box = ctypes.windll.user32.MessageBoxW
    return message_box(None, f'The server uses {tag}. You have {current}.\n\n'
                       'Switch to the server release before starting TRIBES 3?',
                       'Phoenix Rising', 0x24) == 6  # MB_YESNO | MB_ICONQUESTION, IDYES


def update_notice(error, *, popup=None, sleep=time.sleep):
    print(f'Pre-launch update failed: {error}', flush=True)
    words = 'The update failed. Starting your current release.'
    if popup is None:
        import starting_popup as popup
    if popup.say(f'{words} {" ".join(str(error).split())[:120]}', quips=False):  # no joke under an error
        sleep(NOTICE_SECONDS)
        popup.say(None)
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, words + '\n' + str(error)[:300], 'Phoenix Rising', 0x30)
    except Exception:
        pass  # The log still has the failure.


def check_release(root, caps, selected):
    from code_sets import running_release, server_release, needed_code_set
    from release_channel import follows

    if os.environ.pop(SKIP_RELEASE_ENV, None) == '1':
        return
    try:
        running, server = running_release(root), server_release(caps)
        if not running or not server or running['channel'] != server['channel']:
            return
        tag = needed_code_set(running, server)
        if not tag or not follows(root, tag) or not confirm_release(running['client'], tag):
            return
    except Exception as error:
        print(f'Pre-launch release check skipped: {error}', flush=True)
        return
    raise ReleaseUpdateNeeded(tag, selected[0] if selected else None)


def switch_before_game(root, update, *, popup=None):
    from release_installs import launch_install, switch_release, with_status_window

    if popup is None:
        import starting_popup as popup

    def install(report, _cancelled, *, counts=None):
        def progress(done, total):
            words = (f'Updating to {update.tag}: checking your files…' if total is None else
                     f'Updating to {update.tag}: {done} of {total} files…')
            report(words) if counts is None else counts(words, done, total)
        report(f'Updating to {update.tag}…')
        return switch_release(root, update.tag, progress=progress)

    if popup.showing():  # one window on launch (#462): the Starting window shows the download
        folder = install(lambda words: popup.say(words), None,
                         counts=lambda words, done, total: popup.say(words, done=done, total=total))
        popup.say(f'Starting {update.tag}…')  # the new release's Starter takes the window over
    else:
        folder = with_status_window(install, classic_button=False)
    os.environ[SKIP_RELEASE_ENV] = '1'
    try:
        launch_install(folder, reconnect_server=update.server)
    finally:
        os.environ.pop(SKIP_RELEASE_ENV, None)


# The in-game menu plays its home map only on this PC (#929): a server that lacks it does not stop the menu when the
# Starter has a copy of its own.
HOME_MAP_MISSING = ("The in-game menu needs the map {label}. This server doesn't have it, and it isn't on this PC yet. "
                    'Connect once to a server that has it.')
HOME_COPY_UNUSABLE = ("The in-game menu needs the map {label}. This server doesn't have it, and the copy on this PC "
                      "couldn't be checked or completed. Try again, or connect to a server that has it.")


def _cached_home(sync, map_id, label):
    """(revision, content hash) of this PC's own copy of the home map, completed from the map store if files are
    missing; HOME_MAP_MISSING when no recorded version can be used."""
    from community_transport import CommunityError
    from map_sync_contract import valid_sha

    package = json.loads((sync.package / 'package-manifest.json').read_bytes())
    tried = set()
    for path in sync._receipt_paths(map_id):  # the last synced version first, then each cached version
        try:
            with path.open('rb') as stream:
                receipt = json.loads(stream.read(512))
            revision, manifest_hash = receipt['revision'], receipt['manifestHash']
            if not valid_sha(revision) or not valid_sha(manifest_hash) or manifest_hash in tried:
                continue
            tried.add(manifest_hash)
            _, (_, _, catalog, _) = sync._cached_session(revision, package)
            content_hash = catalog.get(map_id)
            if not valid_sha(content_hash):
                continue
            # The same check as a listed map: files are compared with the recorded list; missing or changed ones
            # come from the map store. A list it cannot read sends it to the server, which lacks the map.
            return sync.sync_map(map_id, content_hash, manifest_hash), content_hash
        except (OSError, ValueError, TypeError, KeyError, RecursionError, CommunityError) as exc:
            print(f'MENU_HOME_COPY_UNUSABLE|map={map_id}|reason={type(exc).__name__}', flush=True)
    raise RuntimeError((HOME_COPY_UNUSABLE if tried else HOME_MAP_MISSING).format(label=label))


def _store_map(root, workspace, map_id, label=None):
    from direct_client import preferred_group_lobby
    from map_sync import MapSync, load_overlay
    from map_sync_contract import CONTENT_STORE_CAPABILITY
    from community_maps import BY_ID, custom_definitions
    from verified_file_cache import verify_package

    tell('Connecting to the community server…')
    lobby, selected = preferred_group_lobby(root)
    if lobby is None:
        raise RuntimeError('Connect to a community server to download the menu home map.')
    try:
        caps = lobby.capabilities()
        start_mark('server-connected')
        tell('Checking for updates…')
        check_release(root, caps, selected)
        start_mark('release-checked')
        tell('Checking the menu map…')
        sync = MapSync(lobby, root, workspace)
        sync.start(caps.get('mapFileSync'), session_version=caps.get('mapSessionSync'),
                   content_store=caps.get(CONTENT_STORE_CAPABILITY))
        # FIX(menu-home-map-local-copy) #929: a server without the home map, or without map sessions, uses this
        # PC's own copy. Depends on: map_sync keeping a receipt per synced version and sync_map completing a cached
        # version from the map store by its hashes.
        listed = sync.session_enabled and sync.store
        row = next((row for row in sync.map_index() if row['id'] == map_id), None) if listed else None
        start_mark('map-list-read')
        with following('Downloading the menu map', lambda: getattr(sync, 'progress', None)):
            if row is not None:
                content_hash = row['contentHash']
                revision = sync.revision_for(map_id, content_hash, row['manifestHash'])
            else:
                revision, content_hash = _cached_home(sync, map_id, label or map_id)
        start_mark('menu-map-ready')
        # Limit popup writes and Linux status reports even on a warm cache.
        last_report = None

        def verified(done, total):
            nonlocal last_report
            now = time.monotonic()
            if last_report is None or done == total or now - last_report >= .25:
                tell('Verifying your Starter files', done, total)
                last_report = now

        tell('Verifying your Starter files…')
        package = verify_package(root, skip_cooked=True, progress=verified)
        start_mark('starter-files-verified')
        tell('Loading the map list…')
        overlay, catalog, definitions, objectives = load_overlay(workspace, revision, package)
        # The map download cache is trimmed only while the kept game's lock is free, and from here on the menu
        # holds that lock until it closes (#394). So trim it now; the home map just read is the newest and stays.
        try:
            sync.cleanup_requested.set()
            sync.cleanup_cached_maps()
        except Exception as exc:
            print(f'The map download cache was not trimmed: {exc}', flush=True)
        selected = custom_definitions(definitions).get(map_id, BY_ID.get(map_id))
        if selected is None or catalog.get(map_id) != content_hash:
            raise ValueError('The verified menu map definition does not match the server catalog.')
        return package, overlay, catalog, definitions, objectives, selected.package
    finally:
        lobby.close()


def _home_map(root, workspace, default_id, scene):
    from phoenix_retail_package import HOME_SCENES
    label = HOME_SCENES.get(scene, HOME_SCENES['default']).removesuffix(' (default)')
    return _store_map(root, workspace, default_id, label)


def _stage_home(root, game, artifact, map_package, assets, *, scene='default'):
    from client import write_launcher_script
    from client_support import REL

    content = (game / 'Topaz/Content').resolve(strict=True)
    for name, data in assets.items():
        if name == LINEUP:
            continue
        path = content / 'Community' / name
        if path.resolve() != path or path.exists():
            raise ValueError('Retail menu assets overlap existing map content.')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    exchange = artifact / 'exchange'
    exchange.mkdir()
    scripts = root / 'lua'
    values = {
        'EVENTS': (artifact / 'menu-events.txt').as_posix(), 'EXCHANGE': exchange.as_posix(),
        'HOME_SCENE': None,
        'MAP': map_package, 'STARTER_PANELS': artifact.as_posix(),
        'LOGO': (root / 'branding/phoenix-emblem.png').as_posix(),
        'SHOWCASE': (scripts / 'phoenix_retail_showcase.lua').as_posix(),
        'SCENES': (scripts / 'phoenix_retail_scenes.lua').as_posix(),
        'BOARD': (scripts / 'phoenix_retail_board.lua').as_posix(),
        'SCENE_ART': None, 'LINEUP': (root / DIRECTORY / LINEUP).as_posix(),
    }
    template = (scripts / 'phoenix_retail_menu.lua').read_text(encoding='utf-8')
    for key, value in values.items():
        template = template.replace(f'@@{key}@@', 'nil' if value is None else json.dumps(value, ensure_ascii=False))
    if '@@' in template:
        raise ValueError('The retail menu runtime is incomplete.')
    write_launcher_script(game / REL, template)
    return exchange


# FIX(player-camera-roll) #45: older menu packages keep the optional material runtime disabled.
# Depends on: verified_files containing only the asset inventory returned by _load_package.
def _roll_template(template, assets):
    files = {'PhoenixMenu/M_PhoenixRoll.uasset', 'PhoenixMenu/M_PhoenixRoll.uexp'}
    if files.issubset(assets) and template.count('local rollContent=false') == 1:
        return template.replace('local rollContent=false', 'local rollContent=true', 1)
    return template


class RetailSession:
    """One owned native window and at most one authenticated match travel."""

    roll_files = ()
    fullscreen_default = True
    stable = None  # the kept game this menu holds, when it runs from it (client_entry adds match maps to it)

    def __init__(self, game, profile, exchange, expected, *, native_receipt=None, native_command=()):
        self.game, self.profile, self.exchange, self.expected = game, profile, exchange, expected
        self.native_receipt, self.native_command = native_receipt, tuple(native_command)
        self.vehicle_run = None
        self.last_match = None  # the event folder only while this trip owns it
        self._event_folder = None
        self._event_tail = None
        self._event_lock = Lock()  # game supervision and match travel run on separate threads
        self.lock = Lock()
        self.stopped = Event()
        self.relaunch = Event()  # set when a stale community file is locked; the menu restarts its game (#663)
        self.joining = self.travelling = False

    def directory(self, _run):
        return self.profile

    # FIX(prepare-between-matches-stale) #672: separate --prepare-only --menu-open subprocesses run outside
    # RetailSession.join(), so expose whether the menu's kept game is home with no match running.
    # Depends on: RetailSession.travelling being True throughout any match load/play until RETURNED.
    def idle_between_matches(self):
        """True while the menu's kept game is home with no match running (#672)."""
        return (not self.travelling and self.stable is not None
                and not self.stopped.is_set() and not self.relaunch.is_set())

    # FIX(vehicle-retail-focus) backend #926
    # Depends on: run_fullscreen_panels owning the native job through travel and
    # the current player match supplying its own event directory.
    def vehicle_execution(self, run):
        from client_preparation import EXECUTABLE
        if (not self.joining or not self.travelling or self.stopped.is_set() or self.relaunch.is_set()
                or self.vehicle_run is None or self.vehicle_run != run or self.native_receipt is None):
            raise ValueError('No active retail vehicle session.')
        record = json.loads(self.native_receipt.read_bytes())
        if (not isinstance(record, dict) or record.get('argv') != list(self.native_command)
                or record.get('cwd') != str(self.game)):
            raise ValueError('Retail game ownership changed.')
        return record, self.game / EXECUTABLE

    def between_matches(self):
        """True while this menu's own join prepares a match and no match is running in its game (#663).

        join holds the lock, and travel only returns once the game is home again (RETURNED), the last match's
        map unloaded. A menu game in a folder of its own is never relaunched, so it keeps refusing."""
        return self.joining and self.idle_between_matches()

    def join(self, argv, artifacts):
        from client import main
        from client_preparation import OpenAssetLocked
        from community_transport import CommunityError

        if not self.lock.acquire(blocking=False):
            raise CommunityError('Wait for the previous match to return to the home screen.')
        try:
            self.artifacts = artifacts
            (artifacts / 'owner').mkdir(exist_ok=True)
            self.joining = True
            return main(argv, retail_join=self)
        except OpenAssetLocked as exc:
            # FIX(menu-stale-community-files) #663
            # Depends on: _start_game's monitor closing the game on relaunch, and start() staging and starting again.
            self.relaunch.set()
            raise CommunityError('TRIBES 3 is restarting to load the new match files. '
                                 'Join again when the home screen is back.') from exc
        finally:
            self.joining = False
            self.lock.release()

    def mount_match(self, prepared_game, files):
        from client_preparation import STALE_REFUSED, STALE_REPLACEABLE, _link_owned, _replace_link, _rollback_file
        from client_support import digest, relative

        created = []
        try:
            for name in files:
                if not name.startswith(STALE_REPLACEABLE):
                    continue
                path = relative(name)
                source, target = prepared_game / path, self.game / path
                if target.resolve() != target:
                    raise ValueError('The staged match escaped the retail game folder.')
                if target.exists():
                    if not source.samefile(target) and digest(source) != digest(target):
                        if not self.between_matches():
                            raise ValueError(STALE_REFUSED)
                        # FIX(short-windows-replacement) #1170: stage the link beside the menu's target.
                        # Depends on: _replace_link using the checked name and tracking the link it created.
                        _replace_link(target, source)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                created.append((target, _link_owned(source, target)))
            self._retire_pack_files(files)
        except BaseException:
            for target, owner in reversed(created):
                _rollback_file(target, owner)
            raise

    # FIX(menu-retire-old-pack-files) T3BackEndServer#919
    # Depends on: one asset pack version per Community/AssetPacks/<set>/<type>/ folder (asset_packs.model_rows),
    # this match's game_outputs listing every file of each pack it stages (client_preparation.stage), and
    # vehicle_assets._mount refusing a pack folder whose names differ from the pinned pack.
    # The menu's game only ever gained files, so a pack upgraded between two matches (TA-VEH 2026.12.19.001 staged
    # by a vehicles-off match, 2026.12.20.001 by the vehicles-on match after it) kept the old version's renamed
    # files, and every later join was refused until the Starter restarted (Blueshift, test .012). Once the last
    # match is over, a file in a pack folder this match stages that the match does not list is removed.
    def _retire_pack_files(self, files):
        from client_preparation import STALE_REFUSED, OpenAssetLocked
        from client_support import relative

        listed = {name for name in files if PACK_FOLDER.match(name)}
        folders = {PACK_FOLDER.match(name)[0] for name in listed}
        for folder in sorted(folders):
            root = self.game / relative(folder)
            if not root.is_dir() or root.resolve() != root:
                continue
            stale = sorted(path for path in root.rglob('*')
                           if not path.is_dir() and path.relative_to(self.game).as_posix() not in listed)
            if stale and not self.between_matches():
                raise ValueError(STALE_REFUSED)
            for path in stale:
                # Windows refuses to delete a file the game holds open: the menu restarts its game, as for a swap.
                try:
                    path.unlink(missing_ok=True)
                except PermissionError as exc:
                    raise OpenAssetLocked('The game still has a file from the last match open: ' + path.name) from exc
            for directory in sorted((p for p in root.rglob('*') if p.is_dir()), key=lambda p: len(p.parts),
                                    reverse=True):
                if not any(directory.iterdir()):
                    directory.rmdir()

    def travel(self, endpoint, template, run, *, spectate=False):
        from phoenix_menu_panels import atomic_bytes

        if not re.fullmatch(r'127\.0\.0\.1:[0-9]{1,5}', endpoint) or not 0 < int(endpoint.rsplit(':', 1)[1]) <= 65535:
            raise ValueError('The retail home requires the existing loopback admission proxy.')
        nonce = self.artifacts.name
        if not re.fullmatch(r'[0-9a-f]{32}', nonce):
            raise ValueError('Invalid retail match identity.')
        request = self.exchange / 'match-request.txt'
        cancel = self.exchange / 'match-cancel.txt'
        script = self.exchange / f'match-{nonce}.lua'
        state = self.exchange / f'match-{nonce}.txt'
        started = time.monotonic()
        cancelling = None
        atomic_bytes(script, _roll_template(template, self.roll_files).encode('utf-8'))
        try:
            # FIX(menu-match-events) #1164: a fresh request owns a fresh event file, even on the same map.
            # Depends on: stage clearing events.txt before travel and Lua appending only after the request.
            with self._event_lock:
                if self.stopped.is_set():
                    return 'stopped'
                folder = _fresh_event_folder(run)
                atomic_bytes(request, f'{nonce}|{endpoint}|{int(spectate)}\n'.encode('ascii'))
                self._event_tail = None
                self._event_folder = folder
                self.last_match = run if folder is not None else None
                self.travelling = True
                self.vehicle_run = None if spectate else run
            while not self.stopped.wait(.15):
                try:
                    with state.open('rb') as stream:
                        phase = stream.read(32).strip()
                except OSError:
                    phase = b''
                if phase == b'RETURNED':
                    return 'stopped' if cancelling else 'finished'
                if phase == b'FAILED':
                    raise RuntimeError('The retail game did not connect to the match. Try joining again.')
                # FIX(match-join-progress) #833: a join counts as PLAYING only in the match's own world, so the time
                # to connect and load the match map counts too. Once home is connecting, a slow first load gets its
                # own, longer limit; a join that never connects or never loads still ends.
                # Depends on: the retail home writing CONNECTING when it starts connecting.
                limit = JOIN_LOAD_SECONDS if phase == b'CONNECTING' else JOIN_START_SECONDS
                if cancelling is None and ((self.artifacts / 'stop.json').exists()
                                           or phase != b'PLAYING' and time.monotonic() - started > limit):
                    cancelling = time.monotonic()
                    atomic_bytes(cancel, (nonce + '\n').encode('ascii'))
                if cancelling is not None and time.monotonic() - cancelling > 30:
                    self.stopped.set()
                    raise RuntimeError('The retail game could not return home and was closed.')
            return 'stopped'
        finally:
            # Preparation can replace the entire lobby as soon as we return home. Never look up that
            # path again for a finished trip. A failed read also supersedes the previous trip.
            with self._event_lock:
                if self.last_match is not None and not self.stopped.is_set():
                    self._event_tail = _match_tail(self.last_match, self._event_folder)
                self.last_match = None
                self._event_folder = None
            self.vehicle_run = None
            self.travelling = False
            for path in (request, cancel, script, state):
                path.unlink(missing_ok=True)


def _start_game(root, game, map_package, profile, artifact, exchange, host, kept=None, *, fullscreen_default=True, verified_files=()):
    from client_support import REL, engine_command_line, save
    from owned_native_session import run_owned_job

    cancel = artifact / CANCEL
    quit_requested = Event()
    command = [str(game / REL / 'TribesRivals.exe'), f'{map_package}?game=/Script/Engine.GameModeBase',
               '-offline', '-httpproxy=127.0.0.1:1', '-DefaultPlatformService=NULL', '-nosteam', '-noSteamV2', '-noeos',
               '-Port=0', '-MULTIHOME=127.0.0.1', '-NoSplash', '-NoStartupMovies', '-d3d11',
               f'-UserDir={profile}',
               f'-abslog={artifact / "Unreal.log"}']
    # Match the direct client's first-run default. Command-line overrides
    # otherwise replace the player's saved display mode and VSync on restart.
    if fullscreen_default:
        command.append('-fullscreen')
    # Limit only the home scene. Match travel reuses this process.
    window = window_commands().lstrip(',')
    if window:
        command.append('-ExecCmds=' + window)
    stopped = Event()
    session = RetailSession(game, profile, exchange, engine_command_line(command[1:]),
                            native_receipt=artifact / 'native/execution.json', native_command=command)
    session.roll_files = verified_files
    session.stable = kept

    def monitor():
        while not stopped.wait(.2):
            if session.relaunch.is_set():
                save(artifact / RELAUNCH, {'reason': 'A file from the last match was still open.'})
                save(cancel, {'cancel': True, 'reason': 'Restarting to load the new match files.'})
                return
            if session.stopped.is_set():
                save(cancel, {'cancel': True, 'reason': 'Retail match travel did not return home.'})
                return
            for request in exchange.glob('request-*.txt'):
                try:
                    with request.open('rb') as stream:
                        action = stream.read(5)
                    if action == b'QUIT|':
                        save(cancel, {'cancel': True, 'reason': 'Player exited the retail home.'})
                        quit_requested.set()
                        return
                except OSError:
                    continue

    # FIX(match-callback-trail) T3BackEndServer#1537, #1538: keep events beside this run's Unreal.log.
    # Depends on: the owned game's terminal result arriving before the panel host finishes closing.
    def finished(result):
        with session._event_lock:
            session.stopped.set()
            if result.get('status') == 'terminal' and result.get('exit_code') not in (None, 0):
                if keep_match_events(artifact, session.last_match, folder=session._event_folder,
                                     snapshot=session._event_tail):
                    try:
                        print(f'Match events kept for the error report: {artifact / MATCH_EVENTS}', flush=True)
                    except OSError:
                        pass  # The panel may already have closed its output pipe.

    def run(argv, cwd, env, receipts):
        try:
            result = run_owned_job(argv, cwd, env, receipts, budget=None, cancellation_path=cancel)
            finished(result)
            return result
        finally:
            session.stopped.set()

    watcher = Thread(target=monitor, name='Phoenix retail menu control')
    watcher.start()
    try:
        result = host(run, command, root, dict(os.environ, SteamAppId='2687970', SteamGameId='2687970'), artifact,
                      menu_workdir=game, retail_session=session)
    finally:
        stopped.set()
        watcher.join()
    if not session.stopped.is_set():  # a host that supplied its own result without invoking run
        finished(result)
    return result, quit_requested.is_set()


MATCH_EVENTS = 'match-events.txt'  # in the run folder: the last match's events when the game ended with an error


def _fresh_event_folder(run):
    """Only claim an empty slot. A previously existing event file may belong to another match."""
    try:
        folder = run.lstat()
        try:
            (run / 'events.txt').lstat()
        except FileNotFoundError:
            return folder
    except OSError:
        pass
    return None


def _match_tail(run, folder):
    from client_preparation import _previous_events

    try:
        run = Path(run)
        if run.is_symlink() or run.is_junction() or (folder is not None and not os.path.samestat(folder, run.lstat())):
            return None
        data = _previous_events(run)
        if folder is None or os.path.samestat(folder, run.lstat()):
            return data
        return None
    except OSError:
        return None


def keep_match_events(artifact, run, *, folder=None, snapshot=None):
    """Keep the newest match's client events in this start's run folder (the last 1 MiB, never through a link).

    The match folder is used again by the next match, which replaces its events (#538), so a game that ended with
    an error would otherwise lose the only record of what the match runtime last did."""
    data = _match_tail(run, folder) if run is not None else snapshot
    if data is None:
        return False
    try:
        target = Path(artifact) / MATCH_EVENTS
        if target.is_symlink() or target.is_junction():
            return False
        with target.open('xb') as stream:
            stream.write(data)
        return True
    except OSError:
        return False


def relaunched(artifact):
    """True when this run's game was closed by the menu to free a stale community file (#663)."""
    return (artifact / RELAUNCH).is_file()


def start(root, host, progress=None):
    from contextlib import ExitStack
    from client_preparation import (empty_client_job, lock_stable_game, remove_per_run_games, remove_staged_game,
                                    stage)
    from client_support import discover_game, verify_game
    from native_resource_gate import native_resources
    from player_profile import ProfileError, ProfileSession, apply_queued_retail_import, retail_slate_override
    from startup_paths import installation_options

    map_id, assets = _load_package(root)
    explicit, workspace = installation_options(None, None)
    source = discover_game(explicit)
    workspace = workspace.resolve()
    if workspace == source or source in workspace.parents:
        raise ValueError('The retail menu workspace must be outside the Steam installation.')
    workspace.mkdir(parents=True, exist_ok=True)
    runs = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'Tribes3DirectStarter/unreal-menu-runs'
    artifact = runs / uuid4().hex
    artifact.mkdir(parents=True)

    staging = []
    run = None
    native_started = cleanup_confirmed = False

    def notice(message):
        nonlocal run
        if message.startswith('Session: '):
            run = Path(message.removeprefix('Session: '))
        if message.startswith(('BULK_STAGE|', 'BULK_STAGE_SUMMARY|')):
            staging.append(message)
        counted = re.fullmatch(r'CLIENT_PREPARATION_PROGRESS\|(\d+)/(\d+)', message)
        if counted:
            tell('Preparing the game files', int(counted[1]), int(counted[2]))
        print(message, flush=True)

    def staged(kept):
        staging.clear()
        stage(root, source, workspace, package, manifest, identities, verification, catalog=catalog,
              map_overlay=overlay, custom_maps=definitions, objectives_downloaded=objectives, emit=notice,
              stable=kept, objective_copies=True)

    with native_resources(timeout_ms=15000), ExitStack() as held:
        start_mark('menu-start')
        # Under the gate no other menu is running, so old run folders and per-start games are not in use.
        prune_menu_runs(runs, artifact, emit=notice)
        remove_per_run_games(workspace, emit=notice)
        start_mark('old-folders-cleared')
        from phoenix_retail_package import read_scene
        from release_installs import starter_profile
        scene = read_scene(starter_profile())
        package, overlay, catalog, definitions, objectives, map_package = _home_map(root, workspace, map_id, scene)
        start_mark('signed-in-and-map-checked')
        tell('Checking your TRIBES 3 game files…')
        manifest, identities, verification = verify_game(source, workspace)
        start_mark('game-files-checked')
        tell('Preparing the game files…')
        # The menu runs the one kept game that classic matches use (#394): the executable's path never changes,
        # so Windows, the graphics driver and the firewall see one program, and a later start stages only what
        # changed. The lock is held until the game's Job has ended; a match joined meanwhile only adds its maps
        # (client_preparation.open_menu_game). Nothing is removed at exit.
        kept = None
        if os.environ.get(OWN_FOLDER_ENV) == '1':
            notice(f'Menu game folder: a folder of its own for this start ({OWN_FOLDER_ENV}=1).')
        else:
            try:
                kept = held.enter_context(lock_stable_game(root, source, workspace))
                staged(kept)
            except Exception as exc:
                # Nothing has started yet, so the way every release before #394 worked is still open.
                held.close()
                kept = None
                notice('Menu game folder: the kept game could not be used, so this start uses a folder of its '
                       f'own: {" ".join(str(exc).split())}')
        try:
            if kept is None:
                staged(None)
            start_mark('game-files-staged')
            game = kept.game if kept is not None else run / 'game'
            note = copy_note(staging, game, sum(item['bytes'] for item in manifest['files']))
            if note:
                notice(note)
            try:
                imported = apply_queued_retail_import(workspaces=(workspace,))
            except (OSError, ProfileError) as exc:
                notice(f'Retail import failed: {exc}')
                tell('Retail import failed. See the Starter log for details.')
            else:
                if imported is not None:
                    notice('Retail import complete. Updated: ' + (', '.join(imported) or 'no changes'))
            while True:
                exchange = _stage_home(root, game, artifact, map_package, assets, scene=scene)
                with ProfileSession(mode='/Script/Engine.GameModeBase', workspaces=(workspace,), source_game=source,
                                    package_root=root, bootstrap_map=map_package) as player:
                    profile = player.directory(run)
                    restore_slate = retail_slate_override(profile)
                    player.starting_native()
                    native_started = True
                    if progress is not None:
                        progress['game_started'] = True  # from here a failure is the game's, not the start's
                    start_mark('game-starting')
                    tell('Starting TRIBES 3…')
                    try:
                        result, quit_requested = _start_game(root, game, map_package, profile, artifact, exchange, host,
                                                             kept, fullscreen_default=player.fullscreen_default,
                                                             verified_files=tuple(assets))
                    except Exception:
                        try:
                            receipt = json.loads((artifact / 'native/execution.json').read_bytes())
                        except (OSError, ValueError):
                            receipt = {}
                        if empty_client_job(receipt):
                            player.confirm_cleanup(receipt)
                            cleanup_confirmed = True
                            restore_slate()
                        raise
                    player.confirm_cleanup(result)
                    cleanup_confirmed = True
                    restore_slate()
                if not (relaunched(artifact) and kept is not None and not quit_requested
                        and result['status'] == 'cancelled_by_owner_request'):
                    break
                # FIX(menu-stale-community-files) #663: the game closed to free a file from the last match. Stage
                # the kept game again (nothing runs from it now) and start it again; the player joins from home.
                # Depends on: _start_game's monitor writing RELAUNCH before the cancel file that ends the game.
                notice('MENU_RELAUNCH|A file from the last match was still open; TRIBES 3 is starting again.')
                tell('Restarting TRIBES 3…')
                artifact = runs / uuid4().hex
                artifact.mkdir(parents=True)
                native_started = cleanup_confirmed = False
                staged(kept)
            if result['status'] == 'cancelled_by_owner_request' and quit_requested:
                return True
            if result['status'] != 'terminal' or result['exit_code'] != 0:
                raise OSError(f'The retail Phoenix home exited with code {result["exit_code"]}.')
        finally:
            # A folder of its own is this start's alone, so it goes when the game has. The kept game stays.
            if kept is None and run is not None and (not native_started or cleanup_confirmed):
                remove_staged_game(workspace, run)

    # FIX(retail-switch-after-cleanup) #1036: never race our replacement for the shared game or mutex.
    # Depends on: the panels returning a Windows switch only after a successful terminal exit.
    if result.get('starter_restart') is not None:
        from release_installs import launch_install
        folder, server = result['starter_restart']
        launch_install(folder, reconnect_server=server)
    return True
