"""The in-game Phoenix menu for the Linux Starter.

The menu is drawn by the game, and on Linux the game is the Windows game inside Steam Proton. The Linux
package already carries the Windows Python that owns a match there (ubuntu_join_worker), so the menu takes
the same road: the native Starter leaves a ``menu`` request for Steam, Steam starts Proton with this
package's launch option, and the Windows menu start (phoenix_unreal_start) runs inside Proton unchanged.
Its paths, its exchange folder and its panel window all live in that one Windows session.

Both ends are here. The native end decides whether to ask, waits, and falls back to the classic launcher
with a plain reason. The Proton end runs the menu, reports how it went, and hands a release switch back to
the native Starter, because only that one can install a Linux release.
"""
import json
import os
from pathlib import Path
import threading
import time
import traceback

from release_installs import SKIP_RELEASE_ENV, with_status_window

ROLE = 'menu'
SWITCH_FILE = 'release-switch.json'
CANCEL_FILE = 'cancel'
CLASSIC_ENV = 'PHOENIX_STARTER_CLASSIC'
MENU_FILES = ('RetailMenu/package.json', 'phoenix_unreal_start.py', 'phoenix_retail_start.py',
              'phoenix_menu_panels.py', 'linux_bootstrap.pyw', 'python/pythonw.exe')
LOCAL_CONFIG_LIMIT = 32 * 1024 * 1024  # Steam's per-account settings file grows with the library
STEAM_WAIT = 600  # Steam can spend minutes on first-time shader processing before it starts Proton
MENU_WAIT = 300  # from the game process starting to its menu drawing
ACTIVE = ('starting', 'playing')

WAITING = 'Waiting for Steam to start TRIBES 3. First-time shader processing can take several minutes.'
PREPARING = 'Preparing the game files for the in-game menu. The first start can take several minutes.'
NO_STEAM = 'Steam was not found, so the in-game menu could not open.'
SETUP_FIRST = ('The in-game menu needs the launch option from Steam Setup saved for TRIBES 3 in Steam. '
               'Paste it there, then start Phoenix Rising again.')
STEAM_SILENT = ('Steam did not start the game within 10 minutes. Check the TRIBES 3 launch option in Steam '
                'Setup, and that Steam is signed in.')
NO_MENU = ('The game started but its menu did not appear within 5 minutes, so it was closed. '
           'The menu script may not have loaded under this Proton version.')
NOT_SAVED_RELEASE = ('The in-game menu opens when this release is the saved one, because Steam starts the '
                     'saved release. Choose its channel under Release channel in Settings to save it.')
NOT_A_MENU_RELEASE = 'This release does not start in the in-game menu.'
CLOSED_WHILE_OPEN = 'The game was closed while the menu was open.'
CLOSED_BY_STARTER = 'The Linux Starter closed the menu before it opened.'


# --- Native end -------------------------------------------------------------------------------------------

def menu_release(root, environ=None):
    """True when this install starts in the in-game menu: a release, stable or test, that carries it.

    The same rule as the Windows Starter (phoenix_unreal_start): the classic option or a page handoff
    keeps the classic launcher."""
    from release_contract import read_release_file
    from release_installs import STARTER_PAGE_ENV

    environ = os.environ if environ is None else environ
    root = Path(root)
    if environ.get(CLASSIC_ENV) == '1' or environ.get(STARTER_PAGE_ENV):
        return False
    if not all((root / name).is_file() for name in MENU_FILES):
        return False
    try:
        return read_release_file((root / 'RELEASE.json').read_bytes())['channel'] in ('stable', 'test')
    except (OSError, ValueError, KeyError, TypeError):
        return False


def steam_proved(state):
    """True once Steam has handed a game to this Starter through its launch option.

    The handoff makes the Starter's own Proton folder in its data folder, which every release shares, so an
    update never asks for this again."""
    return (Path(state) / 'compatdata').is_dir()


def launch_option_saved(roots, app_id, handoff, read_vdf, *, limit=LOCAL_CONFIG_LIMIT):
    """True when a Steam account on this PC has this Starter's launch option saved for the game.

    Without the option Steam would open plain retail TRIBES 3, so the menu is asked for only when the
    option is there (or a handoff already worked, steam_proved). ``handoff`` is the part of the option that
    names this install; a player may have added their own words around it."""
    seen = set()
    for root in roots:
        try:
            configs = sorted(Path(root).glob('userdata/*/config/localconfig.vdf'))
        except OSError:
            continue
        for config in configs:
            try:
                config = config.resolve()
                if config in seen:
                    continue
                seen.add(config)
                node = read_vdf(config, limit=limit, depth=64)
                for key in ('userlocalconfigstore', 'software', 'valve', 'steam', 'apps', app_id,
                            'launchoptions'):
                    node = node[key]
            except (OSError, RuntimeError, ValueError, KeyError, TypeError):
                continue
            if isinstance(node, str) and handoff in node:
                return True
    return False


def process_started(*, proc=Path('/proc'), clock=time.time):
    """When this Starter process began, as a wall-clock time, or None when Linux does not say.

    The base install hands over to the saved release in the same process, so this is the player's click."""
    try:
        ticks = int((proc / 'self/stat').read_text(encoding='ascii').rpartition(')')[2].split()[19])
        running = float((proc / 'uptime').read_text(encoding='ascii').split()[0]) - ticks / os.sysconf('SC_CLK_TCK')
    except (AttributeError, IndexError, OSError, ValueError):
        return None
    return clock() - running if running >= 0 else None


def menu_request(environ=None, *, opened=None):
    from release_installs import RECONNECT_SERVER_ENV
    from server_group import SERVER_ID

    environ = os.environ if environ is None else environ
    server = environ.get(RECONNECT_SERVER_ENV)
    request = {'role': ROLE, 'reconnect_server': server if server and SERVER_ID.fullmatch(server) else None,
               'opened_at': opened}
    # Steam does not inherit the native Starter's environment.
    if environ.pop(SKIP_RELEASE_ENV, None) == '1':
        request['release_checked'] = True
    return request


def handoff_times(asked, handed, ready):
    """The Starter's own start times for the launch log: asked Steam, Steam handed over, Proton paths ready."""
    return ';'.join(f'{name}={moment:.3f}' for name, moment in (
        ('asked-steam', asked), ('steam-handed-over', handed), ('proton-paths-ready', ready)))


def early_exit(role, last_status, code, log):
    """Why Proton ended without a final report. A menu that had been on screen was closed, not a failed start."""
    if role == ROLE and last_status == 'playing':
        return f'{CLOSED_WHILE_OPEN} Log: {log}'
    return f'Proton exited with code {code} before reporting game status. Log: {log}'


def share_identity(native, shared):
    """Give the Proton session the player's own key when it cannot read the native profile (Steam Snap).

    The key is made in the native profile first, so the menu never invents a second player."""
    from player_identity import IDENTITY_FILE, load_or_create

    load_or_create(native)
    raw = (Path(native) / IDENTITY_FILE).read_bytes()
    target = Path(shared) / IDENTITY_FILE
    try:
        if target.read_bytes() == raw:
            return
    except OSError:
        pass
    pending = target.with_name(target.name + '.pending')
    descriptor = os.open(pending, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())  # The player's key: never publish an empty copy after a crash (#427).
    os.replace(pending, target)


def read_status(directory):
    try:
        value = json.loads((Path(directory) / 'status.json').read_bytes())
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) and isinstance(value.get('status'), str) else None


def read_switch(directory):
    """The release the player chose in the menu, for the native Starter to install: {'release': tag} or
    {'channel': name}, with the server to reconnect to. None when the menu just closed."""
    from release_contract import CHANNELS, parse_tag
    from release_installs import STABLE
    from server_group import SERVER_ID

    path = Path(directory) / SWITCH_FILE
    try:
        if path.stat().st_size > 4096:
            return None
        value = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or set(value) - {'release', 'channel', 'reconnect_server', 'before_game'}:
        return None
    release, channel, server = value.get('release'), value.get('channel'), value.get('reconnect_server')
    if (release is None) == (channel is None):
        return None
    if release is not None and not (isinstance(release, str) and (release == STABLE or parse_tag(release))):
        return None
    if channel is not None and channel not in CHANNELS:
        return None
    if not (isinstance(server, str) and SERVER_ID.fullmatch(server)):
        server = None
    result = {'release': release, 'channel': channel, 'reconnect_server': server}
    if 'before_game' in value:
        if value['before_game'] is not True or not release or release == STABLE:
            return None
        result['before_game'] = True
    return result


def cancel_request(directory):
    """Withdraw the request. Steam refuses it if still unclaimed; a running Proton end closes the game."""
    directory = Path(directory)
    try:
        (directory / CANCEL_FILE).touch()
        (directory / 'request.json').unlink(missing_ok=True)
    except OSError:
        pass


def follow(directory, report, cancelled=lambda: False, *, wait=STEAM_WAIT, clock=time.monotonic,
           sleep=time.sleep):
    """Wait for the menu this request asked for.

    Returns ('closed', switch or None) after the menu ran and the game closed, ('classic', reason) when it
    could not start, or ('classic', None) when the player asked for the classic launcher. ``report`` gets
    each progress line, and None once the menu is on screen."""
    deadline = clock() + wait
    shown = object()
    while True:
        if cancelled():
            cancel_request(directory)
            return 'classic', None
        status = read_status(directory)
        phase = status['status'] if status else None
        if phase is None:
            if clock() > deadline:
                cancel_request(directory)
                return 'classic', STEAM_SILENT
            line = WAITING
        elif phase == 'starting':
            line = status.get('progress') or WAITING
        elif phase == 'playing':
            line = None
        elif phase in ('finished', 'stopped'):
            return 'closed', read_switch(directory)
        else:
            return 'classic', str(status.get('error') or f'The menu session ended as {phase}.')
        if line != shown:
            report(line)
            shown = line
        sleep(.25)


def apply_switch(root, switch, report, *, releases=None, environ=None):
    """Install and select the release the player chose in the menu. The caller restarts into it."""
    from release_installs import RECONNECT_SERVER_ENV, STABLE

    if releases is None:
        import linux_release as releases
    environ = os.environ if environ is None else environ
    name = switch['channel'] or switch['release']

    def progress(done, total):
        report(f'Checking which files you already have for {name}…' if total is None
               else f'Downloading {name}: {done} of {total} files…')

    report(f'Preparing {name}…')
    channel = switch['channel'] or ('stable' if switch['release'] == STABLE else None)
    if channel is not None:
        # FIX(linux-same-channel-update) T3FrontEndClient#788: surface failures on explicit channel switches.
        # Depends on: switch_channel surfacing lookup errors in strict mode and run_native displaying them.
        folder = releases.switch_channel(root, channel, progress=progress, strict=bool(switch['channel']))
    else:
        folder = releases.stage(root, switch['release'], progress=progress)
    releases.select(root, folder)
    if switch['reconnect_server']:
        environ[RECONNECT_SERVER_ENV] = switch['reconnect_server']
    return folder


def run_native(root, directory, *, present=with_status_window, releases=None, wait_for_exit=None, start_steam=None):
    """Native end: wait for the menu, then carry out a release switch it asked for.

    Returns ('closed', None) when the Starter should exit (and restart if a release was selected), or
    ('classic', reason or None) for the classic launcher."""
    def work(report, cancelled):
        # One window from the menu wait to the restart (#462): the question and the download show here too.
        if start_steam is not None:
            if cancelled():
                cancel_request(directory)
                return 'classic', None
            try:
                start_steam()
            except (OSError, ValueError) as exc:
                return 'classic', f'The in-game menu could not be requested from Steam: {exc}'
        outcome, detail = follow(directory, report, cancelled)
        if outcome != 'closed' or detail is None:
            return outcome, detail
        name = detail['channel'] or detail['release']
        early = detail.get('before_game')
        if early:
            from code_sets import running_release
            from release_channel import current, release_channel_of
            if current(root) != release_channel_of(name):
                return 'classic', 'The requested update is on another channel.'
            ask = getattr(report, 'ask', None)
            running = running_release(root) or {}
            question = (f'The server uses {name}. You have {running.get("client") or "an older release"}. '
                        'Update before TRIBES 3 starts?')
            if ask is not None and ask(question, ('Update now', 'Not now')) not in (None, 0):
                return 'retry', None  # declined: the current release starts once, with no other window
            if wait_for_exit is not None:
                try:
                    wait_for_exit()
                except (OSError, ValueError) as error:
                    return 'classic', str(error)
            os.environ[SKIP_RELEASE_ENV] = '1'
        try:
            apply_switch(root, detail, report, releases=releases)
        except Exception as error:  # noqa: BLE001 - a failed download leaves the running release usable
            return ('retry' if early else 'classic'), f'Could not switch to {name}. {error}'
        return 'closed', None

    if start_steam is not None:
        return present(work, initial='Starting Phoenix Rising… ' + WAITING)
    return present(work)


# --- Proton end (Windows Python inside Steam Proton) --------------------------------------------------------

class ProtonMenu:
    """Hosts the Windows menu panels for one request and speaks for the native Starter's releases."""

    def __init__(self, directory, package, *, panels=None, wait=MENU_WAIT):
        self.directory, self.package = Path(directory), Path(package)
        self.panels, self.wait = panels, wait
        self.reason = None

    def report(self, phase, **details):
        from ubuntu_join_worker import status
        status(self.directory, phase, **details)

    def mark(self, stage, **details):
        """Time one stage in the launch log (bridge.log). A mark never stops a start."""
        try:
            from phoenix_retail_start import start_mark
            start_mark(stage, **details)
        except Exception:  # noqa: BLE001 - the times are for reading afterwards only
            traceback.print_exc()

    # The Starter desktop asks these instead of the Windows release installer (desktop_launcher).
    def server_release(self, needed):
        return {'release': needed}

    def channel(self, channel):
        return {'channel': channel}

    def versions_text(self):
        try:
            import linux_release
            return linux_release.versions_text(self.package)
        except Exception as error:  # noqa: BLE001 - only a description in Settings
            print('Installed Linux releases could not be listed:', error, flush=True)
            return ''

    def restart(self, choice, *, reconnect_server=None):
        """Called after the game closed for a release switch: the native Starter installs it and restarts."""
        pending = self.directory / (SWITCH_FILE + '.pending')
        pending.write_text(json.dumps(dict(choice, reconnect_server=reconnect_server)), encoding='utf-8')
        pending.replace(self.directory / SWITCH_FILE)

    def stop_game(self, artifact, reason):
        from phoenix_retail_start import CANCEL

        pending = artifact / (CANCEL + '.pending')
        pending.write_text(json.dumps({'cancel': True, 'reason': reason[:256]}), encoding='utf-8')
        pending.replace(artifact / CANCEL)

    def watch(self, artifact, done, *, clock=time.monotonic):
        page, receipt = artifact / 'panel-page.txt', artifact / 'native' / 'execution.json'
        started = None
        shown = False
        while not done.wait(.25):
            if (self.directory / CANCEL_FILE).exists():
                self.reason = CLOSED_BY_STARTER
                self.stop_game(artifact, self.reason)
                return
            if shown:
                continue
            try:
                shown = page.stat().st_size > 0
            except OSError:
                shown = False
            if shown:
                self.mark('menu-on-screen')
                self.report('playing')
            elif receipt.is_file():
                started = clock() if started is None else started
                if clock() - started > self.wait:
                    self.reason = NO_MENU
                    self.stop_game(artifact, self.reason)
                    return

    def host(self, run, command, root, environment, artifact, **options):
        panels = self.panels
        if panels is None:
            from phoenix_menu_panels import run_fullscreen_panels as panels
        artifact = Path(artifact)
        done = threading.Event()
        watcher = threading.Thread(target=self.watch, args=(artifact, done), name='Linux menu watch')
        watcher.start()
        try:
            return panels(run, command, root, environment, artifact, releases=self, **options)
        finally:
            done.set()
            watcher.join()


def serve_menu(directory, package, game_dir, workspace, request, *, open_menu=None, panels=None):
    """Proton end: run the Windows menu start for a native request and report how it went."""
    import startup_paths
    from release_installs import RECONNECT_SERVER_ENV, STARTER_PROFILE_ENV
    from server_group import SERVER_ID

    directory = Path(directory)
    menu = ProtonMenu(directory, package, panels=panels)
    menu.report('starting', progress=PREPARING)
    menu.mark('proton-request-read', earlier=(('starter-opened', request.get('opened_at')),))
    # One player on both sides: the key and saved choices are the native Starter's, in the folder that
    # holds this request (ubuntu_join_worker reads its settings from the same place).
    os.environ[STARTER_PROFILE_ENV] = str(directory.parent.parent)
    server = request.get('reconnect_server')
    if isinstance(server, str) and SERVER_ID.fullmatch(server):
        os.environ[RECONNECT_SERVER_ENV] = server
    original = startup_paths.installation_options

    def steam_options(game_directory=None, explicit_workspace=None):
        return original(game_directory or str(game_dir), explicit_workspace or str(workspace))

    # The game and workspace are the ones Steam selected for this launch, as for a match.
    startup_paths.installation_options = steam_options
    try:
        if open_menu is None:
            from phoenix_unreal_start import close_starter_after_menu as open_menu
        if request.get('release_checked') is True:
            os.environ[SKIP_RELEASE_ENV] = '1'
        from phoenix_retail_start import NATIVE_ASKS_ENV, set_teller
        os.environ[NATIVE_ASKS_ENV] = '1'  # the native Starter asks in its own window, not a Proton box
        # Each start step shows in the native Starter's window, as on Windows (#493).
        set_teller(lambda words, _done, _total: menu.report('starting', progress=words))

        def prelaunch_switch(update):
            if not (directory / CANCEL_FILE).exists():
                menu.restart({'release': update.tag, 'before_game': True}, reconnect_server=update.server)

        opened = open_menu(Path(package), host=menu.host, prelaunch_switch=prelaunch_switch)
    except Exception as error:  # noqa: BLE001 - every failure becomes the classic launcher's reason
        traceback.print_exc()
        menu.report('failed', error=menu.reason or str(error))
        return 1
    finally:
        os.environ.pop(SKIP_RELEASE_ENV, None)
        os.environ.pop('PHOENIX_RELEASE_ASKED_NATIVE', None)
        startup_paths.installation_options = original
        try:
            from phoenix_retail_start import set_teller
            set_teller(None)
        except Exception:  # noqa: BLE001
            pass
    if not opened:
        menu.report('failed', error=NOT_A_MENU_RELEASE)
        return 1
    menu.report('finished')
    return 0
