"""Start the packaged retail Phoenix home in an owned Windows game process."""

import json
import os
from pathlib import Path
import re
from threading import Event, Lock, Thread
import time
from uuid import uuid4

from phoenix_retail_package import DIRECTORY, LINEUP, MANIFEST, verify

START_STAGE = re.compile(r'[a-z][a-z-]{0,39}')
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


CANCEL = 'cancel.json'  # in the run folder: closes the owned game (the Linux Starter uses it too, ubuntu_menu)


def _load_package(root):
    directory = (root / DIRECTORY).resolve(strict=True)

    def read(name, size):
        path = directory / name
        if path.resolve() != path or path.stat().st_size != size:
            raise ValueError('The retail menu install is incomplete.')
        return path.read_bytes()

    return verify((directory / MANIFEST).read_bytes(), read)


def _store_map(root, workspace, map_id):
    from direct_client import preferred_group_lobby
    from map_sync import MapSync, load_overlay
    from map_sync_contract import CONTENT_STORE_CAPABILITY
    from community_maps import custom_definitions
    from verified_file_cache import verify_package

    lobby, _ = preferred_group_lobby(root)
    if lobby is None:
        raise RuntimeError('Connect to GameServer01 to download the retail home map.')
    try:
        caps = lobby.capabilities()
        sync = MapSync(lobby, root, workspace)
        sync.start(caps.get('mapFileSync'), session_version=caps.get('mapSessionSync'),
                   content_store=caps.get(CONTENT_STORE_CAPABILITY))
        if not sync.session_enabled or not sync.store:
            raise RuntimeError('GameServer01 has not advertised the menu map store.')
        row = next((row for row in sync.map_index() if row['id'] == map_id), None)
        if row is None:
            raise RuntimeError(f'The test map catalog does not contain {map_id}.')
        revision = sync.revision_for(map_id, row['contentHash'], row['manifestHash'])
        package = verify_package(root, skip_cooked=True)
        overlay, catalog, definitions, objectives = load_overlay(workspace, revision, package)
        selected = custom_definitions(definitions).get(map_id)
        if selected is None or catalog.get(map_id) != row['contentHash']:
            raise ValueError('The verified menu map definition does not match the test catalog.')
        return package, overlay, catalog, definitions, objectives, selected.package
    finally:
        lobby.close()


def _stage_home(root, game, artifact, map_package, assets):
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
        'MAP': map_package, 'STARTER_PANELS': artifact.as_posix(),
        'LOGO': (root / 'branding/phoenix-emblem.png').as_posix(),
        'SHOWCASE': (scripts / 'phoenix_retail_showcase.lua').as_posix(),
        'SCENES': (scripts / 'phoenix_retail_scenes.lua').as_posix(),
        'SCENE_ART': None, 'LINEUP': (root / DIRECTORY / LINEUP).as_posix(),
    }
    template = (scripts / 'phoenix_retail_menu.lua').read_text(encoding='utf-8')
    for key, value in values.items():
        template = template.replace(f'@@{key}@@', 'nil' if value is None else json.dumps(value, ensure_ascii=False))
    if '@@' in template:
        raise ValueError('The retail menu runtime is incomplete.')
    write_launcher_script(game / REL, template)
    return exchange


class RetailSession:
    """One owned native window and at most one authenticated match travel."""

    fullscreen_default = True

    def __init__(self, game, profile, exchange, expected):
        self.game, self.profile, self.exchange, self.expected = game, profile, exchange, expected
        self.lock = Lock()
        self.stopped = Event()

    def directory(self, _run):
        return self.profile

    def join(self, argv, artifacts):
        from client import main
        from community_transport import CommunityError

        if not self.lock.acquire(blocking=False):
            raise CommunityError('Wait for the previous match to return to the home screen.')
        try:
            self.artifacts = artifacts
            (artifacts / 'owner').mkdir(exist_ok=True)
            return main(argv, retail_join=self)
        finally:
            self.lock.release()

    def mount_match(self, prepared_game, files):
        from client_support import digest, relative

        created = []
        try:
            for name in files:
                if not name.startswith(('Topaz/Content/Community/', 'Topaz/Content/Maps/Community/')):
                    continue
                path = relative(name)
                source, target = prepared_game / path, self.game / path
                if target.resolve() != target:
                    raise ValueError('The staged match escaped the retail game folder.')
                if target.exists():
                    if not source.samefile(target) and digest(source) != digest(target):
                        raise ValueError('This match uses a different revision of an open map asset. Restart Starter before joining.')
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                os.link(source, target)
                created.append(target)
        except BaseException:
            for target in reversed(created):
                target.unlink(missing_ok=True)
            raise

    def travel(self, endpoint, template, _run, *, spectate=False):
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
        atomic_bytes(script, template.encode('utf-8'))
        atomic_bytes(request, f'{nonce}|{endpoint}|{int(spectate)}\n'.encode('ascii'))
        try:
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
                if cancelling is None and ((self.artifacts / 'stop.json').exists()
                                           or phase != b'PLAYING' and time.monotonic() - started > 90):
                    cancelling = time.monotonic()
                    atomic_bytes(cancel, (nonce + '\n').encode('ascii'))
                if cancelling is not None and time.monotonic() - cancelling > 30:
                    self.stopped.set()
                    raise RuntimeError('The retail game could not return home and was closed.')
            return 'stopped'
        finally:
            for path in (request, cancel, script, state):
                path.unlink(missing_ok=True)


def _start_game(root, game, map_package, profile, artifact, exchange, host):
    from client_support import REL, engine_command_line, save
    from owned_native_session import run_owned_job

    cancel = artifact / CANCEL
    quit_requested = Event()
    command = [str(game / REL / 'TribesRivals.exe'), f'{map_package}?game=/Script/Engine.GameModeBase',
               '-offline', '-httpproxy=127.0.0.1:1', '-DefaultPlatformService=NULL', '-nosteam', '-noSteamV2', '-noeos',
               '-Port=0', '-MULTIHOME=127.0.0.1', '-NoSplash', '-NoStartupMovies', '-fullscreen', '-d3d11', '-NoVSync',
               '-ExecCmds=t.MaxFPS 30,r.ScreenPercentage 55' + window_commands(), f'-UserDir={profile}',
               f'-abslog={artifact / "Unreal.log"}']
    stopped = Event()
    session = RetailSession(game, profile, exchange, engine_command_line(command[1:]))

    def monitor():
        while not stopped.wait(.2):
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

    def run(argv, cwd, env, receipts):
        try:
            return run_owned_job(argv, cwd, env, receipts, budget=None, cancellation_path=cancel)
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
    return result, quit_requested.is_set()


def start(root, host):
    from client_preparation import empty_client_job, remove_staged_game, stage
    from client_support import discover_game, verify_game
    from native_resource_gate import native_resources
    from player_profile import ProfileSession, retail_slate_override
    from startup_paths import installation_options

    map_id, assets = _load_package(root)
    explicit, workspace = installation_options(None, None)
    source = discover_game(explicit)
    workspace = workspace.resolve()
    if workspace == source or source in workspace.parents:
        raise ValueError('The retail menu workspace must be outside the Steam installation.')
    workspace.mkdir(parents=True, exist_ok=True)
    artifact = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'Tribes3DirectStarter/unreal-menu-runs' / uuid4().hex
    artifact.mkdir(parents=True)
    run = None
    native_started = cleanup_confirmed = False

    def notice(message):
        nonlocal run
        if message.startswith('Session: '):
            run = Path(message.removeprefix('Session: '))
        print(message, flush=True)

    with native_resources(timeout_ms=15000):
        try:
            start_mark('menu-start')
            package, overlay, catalog, definitions, objectives, map_package = _store_map(root, workspace, map_id)
            start_mark('signed-in-and-map-checked')
            manifest, identities, verification = verify_game(source, workspace)
            start_mark('game-files-checked')
            stage(root, source, workspace, package, manifest, identities, verification, catalog=catalog,
                  map_overlay=overlay, custom_maps=definitions, objectives_downloaded=objectives, emit=notice)
            start_mark('game-files-staged')
            game = run / 'game'
            exchange = _stage_home(root, game, artifact, map_package, assets)
            with ProfileSession(mode='/Script/Engine.GameModeBase', workspaces=(workspace,), source_game=source,
                                package_root=root, bootstrap_map=map_package) as player:
                profile = player.directory(run)
                restore_slate = retail_slate_override(profile)
                player.starting_native()
                native_started = True
                start_mark('game-starting')
                try:
                    result, quit_requested = _start_game(root, game, map_package, profile, artifact, exchange, host)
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
            if result['status'] == 'cancelled_by_owner_request' and quit_requested:
                return True
            if result['status'] != 'terminal' or result['exit_code'] != 0:
                raise OSError(f'The retail Phoenix home exited with code {result["exit_code"]}.')
            return True
        finally:
            if run is not None and (not native_started or cleanup_confirmed):
                remove_staged_game(workspace, run)
