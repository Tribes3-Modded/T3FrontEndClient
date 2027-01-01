"""Native Ubuntu lobby UI. Steam is contacted only for a requested game, or to open a test release's
in-game menu (ubuntu_menu), which is the game itself."""
import argparse
from base64 import b64encode
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT/'lib')]
from linux_launcher import APP_ID, armor_viewport, prepare_launch, run_in_terminal
from ubuntu_startup import exclusive, private_area

MARKER = '-clanwars-ubuntu-join='
ACTIVE = ('starting', 'playing', 'stopping', 'quarantined')
HANDOFF_WAIT = 600
SNAP_LOCK = 'host-steam-session.lock'
SOURCE_STARTER_REVISION = None
VDF_TOKEN = re.compile(r'//[^\r\n]*|"(?:\\.|[^"\\\r\n])*"|[{}]|[^\s{}"]+')


def write_private(path, value):
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
        json.dump(value, stream)


def steam_handoff():
    """The part of the Steam launch option that hands the game to this install."""
    root = ROOT
    if (ROOT/'linux-support.json').is_file() and (ROOT/'linux_release.py').is_file():
        from linux_release import base_folder
        root = base_folder(ROOT)
    return shlex.quote(str(root/'Start Community Starter.sh')) + ' --ubuntu-dispatch'


def steam_option():
    return '/bin/sh ' + steam_handoff() + ' %command%'


def steam_snap_common(steam, home):
    if steam and (Path(steam).parent == Path('/snap/bin') or Path(steam).resolve().name == 'snap'):
        return home/'snap/steam/common'
    return None


def snap_state(common):
    if not common.is_absolute():
        raise ValueError('The Steam Snap data folder must be absolute.')
    state = common/'.local/share/ClanWarsUbuntuStarter'
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = state.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('Clan Wars Steam Snap data must be private to your Linux user.')
    return state


def join_state(state, steam, home):
    common = steam_snap_common(steam, home)
    if common is None:
        return state
    target = snap_state(common)
    # Both namespaces must lock the same inode. The Snap can open its own
    # link while the native launcher and updater keep using the original.
    native_lock = state/'steam-session.lock'
    fd = os.open(native_lock, os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW, 0o600)
    try:
        lock = target/SNAP_LOCK
        try:
            os.link(native_lock, lock, follow_symlinks=False)
        except FileExistsError:
            pass
        info = lock.lstat()
        native = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or (info.st_dev, info.st_ino) != (native.st_dev, native.st_ino)):
            raise ValueError('The Steam Snap game-session lock does not match Clan Wars.')
    except OSError as exc:
        raise ValueError('Could not share the Clan Wars game-session lock with Steam Snap. '
                         'Keep Clan Wars Linux data on the same volume as your home directory.') from exc
    finally:
        os.close(fd)
    return target


def steam_config_roots(steam, home):
    common = steam_snap_common(steam, home)
    homes = (common, common.parent/'current') if common is not None else (home,)
    if common is None:
        yield Path(os.environ.get('XDG_DATA_HOME') or home/'.local/share')/'Steam'
    for steam_home in homes:
        for relative in ('.local/share/Steam', '.steam/root', '.steam/steam', '.steam/debian-installation', 'Steam'):
            yield steam_home/relative


def read_steam_vdf(path, *, limit=256 * 1024, depth=16):
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Steam config is too large.')
    tokens = (match[0] for match in VDF_TOKEN.finditer(raw.decode('utf-8-sig')) if not match[0].startswith('//'))

    def string(token):
        return re.sub(r'\\(["\\])', r'\1', token[1:-1]) if token.startswith('"') else token

    def block(level):
        if level > depth:
            raise ValueError('Steam config has too many nested blocks.')
        entries = {}
        for key in tokens:
            if key == '}' and level:
                return entries
            value = next(tokens, None)
            if key in ('{', '}') or value in (None, '}'):
                raise ValueError('Steam config is incomplete.')
            entries[string(key).casefold()] = block(level + 1) if value == '{' else string(value)
        if level:
            raise ValueError('Steam config is incomplete.')
        return entries

    return block(0)


def read_login_users(path):
    users = read_steam_vdf(path).get('users')
    if not isinstance(users, dict):
        return []
    return [account for steam_id, account in users.items()
            if re.fullmatch('[0-9]{17}', steam_id) and isinstance(account, dict)]


def steam_persona(steam, home):
    """Read an unambiguous display name from the selected Steam installation."""
    from player_names import display_name
    seen = set()
    for root in steam_config_roots(steam, home):
        try:
            path = (root/'config/loginusers.vdf').resolve()
            if path in seen:
                continue
            seen.add(path)
            accounts = read_login_users(path)
            candidates = [account for account in accounts if account.get('mostrecent') == '1'] or accounts
            if len(candidates) == 1:
                return display_name(candidates[0].get('personaname'))
        except (OSError, RuntimeError, ValueError):
            continue
    return None


def retail_profiles(steam, home):
    from ubuntu_join_worker import IMPORT_INIS
    libraries = set(steam_config_roots(steam, home))
    for root in sorted(libraries):
        try:
            data = read_steam_vdf(root/'steamapps/libraryfolders.vdf').get('libraryfolders', {})
            for key, entry in data.items():
                path = entry.get('path') if isinstance(entry, dict) else entry
                if key.isdecimal() and isinstance(path, str) and Path(path).is_absolute():
                    libraries.add(Path(path))
        except (OSError, ValueError, AttributeError):
            continue
    candidates = set()
    for library in libraries:
        users = library/f'steamapps/compatdata/{APP_ID}/pfx/drive_c/users'
        for config in users.glob('*/AppData/Local/Topaz/Saved/Config/Windows'):
            if any((config/name).is_file() for name in IMPORT_INIS):
                candidates.add(config.resolve())
    return sorted(candidates)


def queue_retail_settings(config, storage, *, first_launch=False):
    from direct_network import write_json
    from player_profile import INI_LIMIT, _read
    from ubuntu_join_worker import IMPORT_FILE, IMPORT_INIS
    files = {name: b64encode(_read(config/name, INI_LIMIT)).decode('ascii') for name in IMPORT_INIS
             if (config/name).is_file()}
    if not files:
        raise ValueError('Choose the retail settings folder containing Input.ini or GameUserSettings.ini.')
    write_json(storage/IMPORT_FILE, {'firstLaunch': True, 'files': files} if first_launch else files)


def deferred_release_offer(deferred, needed, room, game_status, closing=False):
    """The mismatch text to offer now for a release switch held back in a lobby or match, else None.

    The Linux Starter holds the offer while the player is in a lobby or match; without this it was never
    offered again once they left, so the Starter stayed on the old release until it reconnected."""
    if not deferred or closing or room is not None or game_status in ACTIVE:
        return None
    held, mismatch = deferred
    return mismatch if held and held == needed else None


def linux_game_running(proc=Path('/proc')):
    image = b'TribesRivals.exe'
    for command in proc.glob('[0-9]*/comm'):
        try:
            if command.read_bytes().strip().lower() in (image.lower(), image[:15].lower()):
                return True
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return False


def ubuntu_retail_import_offer(steam, home, storage):
    from player_profile import community_has_saved_settings, retail_settings_modified
    from ubuntu_join_worker import IMPORT_FILE

    if (storage/IMPORT_FILE).exists() or linux_game_running():
        return None
    users = storage/'compatdata/pfx/drive_c/users'
    if any(community_has_saved_settings(root)
           for root in users.glob('*/AppData/Local/Tribes3CommunityStarter/player-settings')):
        return None
    profiles = retail_profiles(steam, home)
    if len(profiles) != 1:
        return None
    config, = profiles
    modified = retail_settings_modified(config.parents[3])
    return (config, modified) if modified is not None else None


class GameHandoff:
    def __init__(self, lobby, state, *, launch=subprocess.Popen):
        self.lobby = lobby
        self.state = state
        self.launch = launch
        # FIX(linux-window-keeps-answering) #1125: the window takes self.lock several times a second (snapshot, stop), so
        # nothing may hold it while it waits for the lobby or the network: one slow answer would stop every window.
        # Starts and stopped views take their turn in self.turn instead, which the window never takes.
        # Depends on: the launcher calling the start methods and stop_spectating from its background threads only;
        # the order turn, lobby.lock or self.lock, and never lobby.lock inside self.lock.
        self.lock = threading.RLock()
        self.turn = threading.RLock()
        self.stops = 0  # a stop during a start's wait ends that start
        self.directory = None
        self.deadline = 0
        self.role = 'player'
        self.public_round = None
        self.watch_id = None

    def snapshot(self):
        with self.lock:
            if self.directory is None:
                return {'status':'idle','error':None}
            # FIX(ubuntu-public-round) #981
            # Depends on: the owned Proton worker publishing an atomic status on every public round change.
            self.public_round = None
            status_file = self.directory/'status.json'
            try:
                result = json.loads(status_file.read_bytes())
                admitted = result.get('publicRound')
                if (self.role == 'public' and result.get('status') == 'playing'
                        and isinstance(admitted, list) and len(admitted) == 2
                        and isinstance(admitted[0], str) and re.fullmatch('[0-9a-f]{32}', admitted[0])
                        and type(admitted[1]) is int and admitted[1] > 0):
                    self.public_round = tuple(admitted)
                if result.get('watch_released') and self.watch_id:
                    # Without the lobby's lock: one pop can't be seen half done, and this runs on the window's thread.
                    self.lobby._watch_tokens.pop(self.watch_id, None)
                return dict(result, role=self.role, watchId=self.watch_id)
            except FileNotFoundError:
                if time.monotonic() <= self.deadline:
                    return {'status':'starting','error':None,
                            'progress':'Waiting for Steam. First-time shader processing can take several minutes.'}
                self._cancel()
                return {'status':'failed','error':'Steam did not hand off the game. Check Clan Wars Steam Setup.'}

    def _send(self, role, *, cancel=None, **values):
        from community_transport import CommunityError
        from player_profile import load_flag_marker_percent, load_vehicle_key, load_vehicle_seat_keys
        with self.turn:
            with self.lock:
                stops = self.stops
                # FIX(public-queue-pickup) #740: keep the event local to this Steam handoff.
                # Depends on: the public panel checking the same event under this lock before stopping a game.
                if cancel is not None and cancel.is_set():
                    return 'stopped'
                if self.snapshot()['status'] in ACTIVE:
                    if cancel is not None and self.role != 'public':
                        return 'stopped'
                    raise CommunityError('A Clan Wars game is already open.')
            steam = shutil.which('steam')
            if steam is None:
                raise CommunityError('Install native Steam on Ubuntu to join a game.')
            identifier = uuid.uuid4().hex
            request = join_state(self.state, steam, Path.home())/'joins'/identifier
            request.mkdir(mode=0o700, parents=True)
            with self.lobby.lock:
                # The lobby window keeps polling during preparation. Its requests
                # must use the same host admission as the Proton worker.
                if role == 'spectator':
                    token = self.lobby._watch_tokens.get(values['watch_id'])
                    if token is None:
                        request.rmdir()
                        raise CommunityError('This spectator reservation has expired.')
                    values['watch_token'] = token
                else:
                    self.lobby.begin_game_attempt()
                details = dict(connection=self.lobby.connection, role=role,
                               code=self.lobby.code, token=self.lobby.token, player=self.lobby.player_id,
                               direct_session=self.lobby.direct_session,
                               flag_marker_percent=load_flag_marker_percent(),
                               # FIX(direct-network-budget) #802
                               # Depends on: the Proton worker using this same choice throughout the admission.
                               network_budget=getattr(self.lobby, 'network_budget', 0) if role != 'spectator' else 0,
                               # FIX(vehicle-key-setting) T3FrontEndClient#859
                               # Depends on: ubuntu_join_worker passing it on as --vehicle-key.
                               vehicle_key=load_vehicle_key(),
                               # FIX(vehicle-seat-keys) T3BackEndServer#1463
                               # Depends on: the local Proton worker validating this pair at handoff.
                               vehicle_seat_keys=load_vehicle_seat_keys(request.parent.parent),
                               match_server_label=getattr(self.lobby, 'match_server_label', None),
                               **values)
            if cancel is not None:
                details['queued_offer'] = True
            write_private(request/'request.json', details)
            with self.lock:
                if self.stops != stops or cancel is not None and cancel.is_set():
                    (request/'request.json').unlink()
                    request.rmdir()
                    return 'stopped'
                try:
                    self.launch([steam, '-applaunch', APP_ID, MARKER+identifier],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
                except OSError:
                    (request/'request.json').unlink(missing_ok=True)
                    request.rmdir()
                    raise
                self.public_cancel = cancel
                self.directory = request
                self.public_round = None
                self.deadline = time.monotonic() + HANDOFF_WAIT
                self.role = 'player' if role == 'ranked' else role
                self.watch_id = values.get('watch_id')
                return 'starting'

    def start(self, *, expected_map=None, expected_match_id=None):
        return self._send('player', map=expected_map, match=expected_match_id)

    def start_pug(self, room_id, game):
        return self._send('ranked', ranked_room=room_id, ranked_game=game, match=game['matchId'])

    def start_public(self, name, *, team='auto', cancel=None):
        result = self._send('public', name=name, team=team, cancel=cancel)
        if result == 'stopped':
            self.lobby.public_leave()
        return result

    def start_spectating(self, watch_id):
        # FIX(linux-window-keeps-answering) #1125
        # Depends on: self.turn keeping a stop_spectating behind this start, so the place it gives back is known.
        with self.turn:
            try:
                result = self._send('spectator', watch_id=watch_id)
            except Exception:
                self._give_back(watch_id)
                raise
            if result == 'stopped':
                self._give_back(watch_id)
            return result

    def _give_back(self, watch_id):
        """Release a watching place that no game uses. If the server doesn't answer, stop_spectating tries again."""
        try:
            self.lobby.release_spectator(watch_id)
        except (OSError, ValueError, RuntimeError):
            with self.lock:
                if self.snapshot()['status'] not in ACTIVE:
                    self.watch_id = watch_id

    def stop_spectating(self):
        from community_transport import CommunityError
        # FIX(linux-window-keeps-answering) #1125
        # Depends on: self.turn keeping the next start behind this release.
        with self.turn:
            with self.lock:
                watch_id = self.watch_id
                if watch_id is None:
                    return
                self.stop()
                if self.snapshot()['status'] in ACTIVE:
                    return
            try:
                self.lobby.release_spectator(watch_id)
            except CommunityError as exc:
                if exc.code != 'spectator_session_invalid':
                    raise
            with self.lock:
                self.watch_id = None

    def _cancel(self):
        (self.directory/'cancel').touch()
        try:
            (self.directory/'request.json').unlink()
        except FileNotFoundError:
            return
        from ubuntu_join_worker import status
        status(self.directory, 'stopped')
        if getattr(self, 'public_cancel', None) is not None:
            # This request was not claimed, so there is no game worker to release the offer.
            self.public_cancel = None
            threading.Thread(target=self.lobby.public_leave, daemon=True).start()

    def stop(self):
        with self.lock:
            self.stops += 1
            if self.directory is not None and self.snapshot()['status'] in ACTIVE:
                self._cancel()


def wait_for_menu_exit(state, *, timeout=30):
    # Proton writes finished just before the Steam dispatcher releases
    # this lock. Both Snap and regular Steam lock the same inode.
    from ubuntu_startup import StarterBusy
    deadline = time.monotonic() + timeout
    while True:
        try:
            with exclusive(state / 'steam-session.lock'):
                return
        except StarterBusy:
            if time.monotonic() >= deadline:
                raise StarterBusy('Steam is still closing the last session. Try again when it exits.')
            time.sleep(.2)


def open_menu(state, *, launch=subprocess.Popen, present=None):
    """Start a test release in the in-game menu, as the Windows Starter does (ubuntu_menu).

    Returns None when this launch has no menu, ('closed', None) after the menu ran, or ('classic', reason)
    when it could not start: the classic launcher opens and shows the reason."""
    import ubuntu_menu
    if not ubuntu_menu.menu_release(ROOT):
        return None
    steam = shutil.which('steam')
    if steam is None:
        return 'classic', ubuntu_menu.NO_STEAM
    try:
        from linux_release import active_folder
        if active_folder(ROOT) != ROOT:
            return 'classic', ubuntu_menu.NOT_SAVED_RELEASE
        home = Path.home()
        shared = join_state(state, steam, home)
        if not (ubuntu_menu.steam_proved(shared) or ubuntu_menu.launch_option_saved(
                steam_config_roots(steam, home), APP_ID, steam_handoff(), read_steam_vdf)):
            return 'classic', ubuntu_menu.SETUP_FIRST
        if shared != state:
            ubuntu_menu.share_identity(state, shared)
        identifier = uuid.uuid4().hex
        request = shared/'joins'/identifier
        request.mkdir(mode=0o700, parents=True)
        write_private(request/'request.json', ubuntu_menu.menu_request(opened=ubuntu_menu.process_started()))
    except (OSError, ValueError) as exc:
        return 'classic', f'The in-game menu could not be requested from Steam: {exc}'

    def start_steam():
        try:
            launch([steam, '-applaunch', APP_ID, MARKER+identifier],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, ValueError):
            (request/'request.json').unlink(missing_ok=True)
            request.rmdir()
            raise

    return ubuntu_menu.run_native(ROOT, request, start_steam=start_steam,
                                  present=present or ubuntu_menu.with_status_window,
                                  wait_for_exit=lambda: wait_for_menu_exit(state))


def dispatch(command):
    """Preserve ordinary Steam Play. Consume a short-lived local Join Game request once."""
    if command[:1] == ['--']:
        command = command[1:]
    markers = [part for part in command if part.startswith(MARKER)]
    if not markers:
        if not command:
            raise ValueError('Steam did not supply a game command.')
        os.execvp(command[0], command)
    if len(markers) != 1 or not re.fullmatch('[0-9a-f]{32}', markers[0][len(MARKER):]):
        raise ValueError('The Clan Wars Steam handoff is invalid.')
    common = os.environ.get('SNAP_USER_COMMON') if os.environ.get('SNAP_NAME') == 'steam' else None
    state = snap_state(Path(common)) if common else private_area()
    request = state/'joins'/markers[0][len(MARKER):]
    if request.resolve() != request or not request.is_dir():
        raise ValueError('The Clan Wars Steam handoff expired.')
    lock = state/(SNAP_LOCK if common else 'steam-session.lock')
    if common and not lock.is_file():
        raise ValueError('The Steam Snap game-session lock is missing. Reopen Clan Wars and click Join Game.')
    with exclusive(lock):
        pending = request/'request.json'
        claimed = request/'claimed.json'
        if not pending.is_file() or (request/'cancel').exists() or time.time()-pending.stat().st_mtime > HANDOFF_WAIT:
            pending.unlink(missing_ok=True)
            raise ValueError('The Clan Wars Steam handoff expired. Click Join Game again.')
        handed = time.time()
        asked = pending.stat().st_mtime
        try:
            role = json.loads(pending.read_bytes()[:32768]).get('role')
        except (AttributeError, OSError, ValueError):
            role = None  # the Proton end reads the request again and refuses a broken one
        pending.rename(claimed)
        os.utime(claimed, None)
        from release_installs import START_TIMES_ENV
        from ubuntu_join_worker import status
        from ubuntu_menu import early_exit, handoff_times
        log_path = request/'proton.log'
        try:
            status(request, 'starting', progress='Starting Steam Proton…')
            compat = state/'compatdata'
            compat.mkdir(exist_ok=True)
            isolated_env = dict(os.environ, STEAM_COMPAT_DATA_PATH=str(compat))
            argv, env, session = prepare_launch(ROOT, [part for part in command if part not in markers],
                                               isolated_env, workspace=state/'game-files', state_directory=state,
                                               join_directory=request)
            # Proton runs the community game in a separate prefix. Read preferences
            # from Steam's original prefix only when its player is unambiguous.
            env.pop('T3_RETAIL_LOCAL_APP_DATA', None)
            from ubuntu_join_worker import steam_retail_local_data
            retail = steam_retail_local_data(os.environ.get('STEAM_COMPAT_DATA_PATH'))
            if retail:
                from linux_launcher import mapped_path, proton_drives
                local = mapped_path(retail, proton_drives(compat))
                if local:
                    env['T3_RETAIL_LOCAL_APP_DATA'] = local
            env[START_TIMES_ENV] = handoff_times(asked, handed, time.time())  # written to bridge.log
            with log_path.open('wb') as log:
                code = run_in_terminal(argv, env, ROOT, log)
            outcome = json.loads((request/'status.json').read_bytes())
            if outcome['status'] in ACTIVE:
                bridge_log = session/'bridge.log'
                diagnostic = bridge_log if bridge_log.is_file() else log_path
                status(request, 'failed', error=early_exit(role, outcome['status'], code, diagnostic))
            return code
        except Exception as exc:
            status(request, 'failed', error=f'{exc} — Startup files: {request}')
            return 1
        finally:
            claimed.unlink(missing_ok=True)


def show_starter(lobby, state, on_ready=None, *, coordinator=None, selected=None, browser=False,
                 window_state=None, notice=None):
    import tkinter as tk
    from tkinter import filedialog, ttk
    from desktop_launcher import (BG, MUTED, TEXT, Desktop, show_message, show_over, starter_version, themed_button,
                                  themed_label, themed_window)
    import direct_client
    from direct_network import VOICE_PROTOCOL, read_json, write_json
    from map_sync import MapSync
    from player_names import display_name
    from ubuntu_join_worker import IMPORT_FILE, IMPORT_RESULT, VOICE_FILE, voice_preferences

    manifest = json.loads((ROOT/'package-manifest.json').read_bytes())
    revision = manifest.get('linux_starter_update_revision', 0)
    build = SOURCE_STARTER_REVISION if revision and SOURCE_STARTER_REVISION else manifest.get('starter_update_revision')
    base_label = starter_version()
    versioned = (ROOT/'linux-support.json').is_file() and (ROOT/'linux_release.py').is_file()
    if versioned:
        import linux_release

    class UbuntuDesktop(direct_client.ClusterLobbyBrowser, Desktop):
        public_panel = None
        armor_panel = None
        pug_panel = None
        tool_tips = None

        def label(self, parent, text, *args, **kwargs):
            if revision and parent is getattr(self, 'sidebar', None) and text == base_label:
                text = f'Build r{build}\nLinux update {revision}' if type(build) is int else f'Linux update {revision}'
                label = super().label(parent, text, *args, **kwargs)
                label.configure(justify='left')
                return label
            return super().label(parent, text, *args, **kwargs)

        def offer_release_switch(self, mismatch):
            if versioned:
                if self.room is None and self.game_status not in ACTIVE:
                    self.release_deferred = None
                    super().offer_release_switch(mismatch)
                else:
                    # Offered again by maybe_auto_join once the player is out of the lobby and match.
                    self.release_deferred = (getattr(self, 'release_needed', None), mismatch)
                return
            needed = getattr(self, 'release_needed', None)
            if needed and getattr(self, 'release_offered', None) != needed:
                self.release_offered = needed
                self.show_release_progress(mismatch + ' Install the matching Linux Starter from GitHub Releases.')

        def maybe_auto_join(self):
            super().maybe_auto_join()
            mismatch = deferred_release_offer(getattr(self, 'release_deferred', None),
                                              getattr(self, 'release_needed', None), self.room, self.game_status,
                                              self.closing)
            if mismatch is not None:
                self.release_deferred = None
                needed = self.release_needed

                def offer_held_release():
                    if self.release_needed == needed:
                        self.offer_release_switch(mismatch)

                self.schedule_ui(200, offer_held_release)

        def installed_release_versions(self):
            return linux_release.versions_text(ROOT)

        def install_release_channel(self, channel, report):
            # FIX(linux-same-channel-update) T3FrontEndClient#788: surface failures on explicit channel switches.
            # Depends on: switch_channel surfacing lookup errors in strict mode and the desktop showing them.
            return linux_release.switch_channel(ROOT, channel, progress=report, strict=True)

        def install_server_release(self, needed, report):
            from release_installs import STABLE
            if needed == STABLE:
                return linux_release.switch_channel(ROOT, 'stable', progress=report)
            return linux_release.stage(ROOT, needed, progress=report)

        def launch_switched_release(self, folder, reconnect_server):
            from release_installs import RECONNECT_SERVER_ENV
            from server_group import SERVER_ID
            linux_release.select(ROOT, folder)
            if isinstance(reconnect_server, str) and SERVER_ID.fullmatch(reconnect_server):
                os.environ[RECONNECT_SERVER_ENV] = reconnect_server

        def set_capabilities(self, caps):
            lobby.proximity_supported = caps.get('proximityVoice') == VOICE_PROTOCOL
            super().set_capabilities(caps)
            self.refresh_voice_notice()

        def refresh_voice_notice(self):
            notice = getattr(self, 'voice_notice', None)
            if notice is None:
                return
            if lobby.proximity_supported:
                enabled = voice_preferences(storage/VOICE_FILE).get('enabled') is not False
                notice.configure(text='Proximity voice On' if enabled else 'Proximity voice Off')
                if not notice.winfo_manager():
                    notice.pack(anchor='w', pady=(4, 0))
            else:
                notice.pack_forget()

        def close(self, *, keep_window=False):
            if self.tool_tips is not None:
                self.tool_tips.closed.set()
            super().close(keep_window=keep_window)

        def show_panel(self, name):
            if self.closing:
                return
            if self.tool_tips is not None:
                tab = {'lobbies': 'create_lobby', 'live': 'lobby_browser', 'public': 'public_ctf'}.get(name, name)
                self.tool_tips.event('open_tab', tab)
            if self.armor_panel is not None:
                self.armor_panel.panel.pack_forget()
            if self.public_panel is not None:
                self.public_panel.panel.pack_forget()
            if self.pug_panel is not None and self.pug_panel.show_page(name):
                if self.maps_panel is not None:
                    self.maps_panel.pack_forget()
                return
            if name in ('lobbies', 'live') and lobby.public_only:
                name = 'public'
            panel = {'armor': self.armor_panel, 'public': self.public_panel}.get(name)
            if panel is not None:
                self.current_panel = name
                self.lobby_panel.pack_forget()
                if self.maps_panel is not None:
                    self.maps_panel.pack_forget()
                panel.panel.pack(side='left', fill='both', expand=True, padx=32, pady=28)
                if name == 'armor':
                    panel.open(focus_suit=True)
                return
            super().show_panel(name)

        def show_settings(self):
            previous = getattr(self, 'settings_window', None)
            if previous is not None and previous.winfo_exists():
                previous.lift()
                return
            settings = self.settings_window = tk.Toplevel(window, bg=BG, padx=24, pady=20)
            settings.title('Settings')
            settings.transient(window)
            if self.tool_tips is not None:
                self.tool_tips.event('open_tab', 'settings')

            def note(value):
                tk.Label(settings, textvariable=value, bg=BG, fg=MUTED, anchor='w', justify='left',
                         wraplength=420).pack(fill='x', pady=(4, 10))

            self.label(settings, 'Warrior Name', 16, True).pack(anchor='w')
            self.label(settings, 'Leave blank to use your Steam name.', color=MUTED).pack(anchor='w', pady=(4, 8))
            name = tk.StringVar(settings, warrior_name)
            entry = ttk.Entry(settings, textvariable=name)
            entry.pack(fill='x')
            name_status = tk.StringVar(settings)

            def save_name():
                nonlocal warrior_name
                raw = name.get().strip()
                try:
                    value = display_name(raw) if raw else ''
                    write_json(name_file, {'name': value})
                except (OSError, ValueError) as exc:
                    name_status.set(str(exc))
                    return
                warrior_name = value
                name.set(value)
                self.name.set(value)
                if not value:
                    fill_steam_name()
                name_status.set('Name saved for your next join.' if value else 'Using your Steam name.')

            self.button(settings, 'Save name', save_name, False).pack(anchor='w', pady=(8, 0))
            entry.bind('<Return>', lambda _event: save_name())
            note(name_status)

            self.label(settings, 'Game settings', 16, True).pack(anchor='w')
            detail = self.label(settings, 'Import your retail key bindings, weapon inheritance, and other game settings. '
                                'The import runs before your next match and backs up replaced settings.', color=MUTED)
            detail.configure(wraplength=420, justify='left')
            detail.pack(anchor='w', pady=(5, 8))
            import_status = tk.StringVar(settings)
            try:
                if (storage/IMPORT_FILE).is_file():
                    import_status.set('Retail settings are queued for your next game.')
                else:
                    import_status.set(read_json(storage/IMPORT_RESULT, 4096)['message'])
            except (OSError, ValueError, KeyError, TypeError):
                pass

            def import_settings():
                if self.controls_busy or self.game_status in ACTIVE:
                    import_status.set('Close TRIBES 3 and wait for the launcher to finish its current action.')
                    return
                try:
                    profiles = retail_profiles(shutil.which('steam'), home)
                    if len(profiles) == 1:
                        config = profiles[0]
                    else:
                        initial = profiles[0] if profiles else home
                        selected = filedialog.askdirectory(parent=settings, initialdir=initial, mustexist=True,
                                                          title='Choose the retail Saved/Config/Windows folder')
                        if not selected:
                            return
                        config = Path(selected)
                    with exclusive(state/'steam-session.lock'):
                        queue_retail_settings(config, storage)
                except (OSError, ValueError) as exc:
                    import_status.set(str(exc))
                    return
                result = 'Retail settings are queued for your next game.'
                import_status.set(result)
                if self.retail_import_complete is not None:
                    self.retail_import_complete(result)

            self.button(settings, 'Import settings from retail', import_settings).pack(anchor='w')
            note(import_status)

            if lobby.proximity_supported:
                self.label(settings, 'Proximity voice', 16, True).pack(anchor='w')
                keys = direct_client.PTT_KEY_NAMES
                key_names = {name: code for code, name in keys.items()}
                prefs = voice_preferences(storage/VOICE_FILE)
                enabled = tk.BooleanVar(settings, prefs.get('enabled') is not False)
                saved_key = prefs.get('key')
                key = tk.StringVar(settings, keys[saved_key] if type(saved_key) is int and saved_key in keys
                                   else keys[direct_client.DEFAULT_PTT_KEY])
                timing = 'Changes apply within a second during a match.'
                voice_status = tk.StringVar(settings, timing)

                saved_voice = (enabled.get(), key.get())

                def save_voice():
                    nonlocal saved_voice
                    try:
                        write_json(storage/VOICE_FILE, {'enabled': enabled.get(), 'key': key_names[key.get()]})
                    except (OSError, ValueError, KeyError):
                        enabled.set(saved_voice[0])
                        key.set(saved_voice[1])
                        voice_status.set('Could not save. The previous voice setting is still in use.')
                        return
                    saved_voice = (enabled.get(), key.get())
                    voice_status.set(('Proximity voice on. ' if enabled.get() else 'Proximity voice off. ') + timing)
                    self.refresh_voice_notice()
                    if self.tool_tips is not None:
                        self.tool_tips.event('setting_changed', 'proximity_voice')

                row = tk.Frame(settings, bg=BG)
                row.pack(anchor='w', pady=(6, 0))
                tk.Checkbutton(row, text='Enable proximity voice', variable=enabled, command=save_voice,
                               bg=BG, fg=TEXT, activebackground=BG, activeforeground=TEXT,
                               selectcolor='#20374a').pack(side='left')
                picker = ttk.Combobox(row, textvariable=key, values=tuple(key_names), state='readonly', width=14)
                picker.pack(side='left', padx=(12, 0))
                picker.bind('<<ComboboxSelected>>', lambda _event: save_voice())
                note(voice_status)

            if versioned:
                self.add_release_channel_setting(settings)
                if self.cluster_picker is not None:
                    self.cluster_picker.add_local_list_setting(settings)
            self.add_flag_marker_percent_setting(settings)
            # FIX(vehicle-key-setting) #859
            # Depends on: the match using storage/compatdata for the community Proton prefix.
            self.add_vehicle_key_setting(settings, proton_storage=storage)
            self.add_network_budget_setting(settings)
            self.button(settings, 'About this launcher', lambda: show_message(
                'About this launcher',
                f'Clan Wars connects to {lobby.authority} for lobbies and matches. '
                'It uses your Steam copy of TRIBES 3 in a separate Proton session and verifies community downloads.',
                parent=settings), False).pack(anchor='w')
            settings.bind('<Escape>', lambda _event: settings.destroy())

    def show_setup():
        # FIX(starter-window-look) #811
        # Depends on: desktop_launcher's themed_window, themed_label, themed_button and show_over.
        setup = themed_window(window, 'Steam Setup')
        setup.bind('<Escape>', lambda _event: setup.destroy())
        themed_label(setup, 'Steam Setup', 18, bold=True).pack(anchor='w', pady=(0, 8))
        instructions = ('Open Steam and sign in before your first join. Force a Proton version in '
                        'TRIBES 3 → Properties → Compatibility. Paste this line into General → Launch Options. '
                        'Once you are on a team, Clan Wars opens the game when the match is ready.')
        themed_label(setup, instructions, wraplength=620).pack(anchor='w', pady=(0, 12))
        field = tk.Entry(setup, width=82, bg='#20374a', fg=TEXT, readonlybackground='#20374a', relief='flat',
                         font=('Segoe UI', 10))
        field.insert(0, steam_option())
        field.configure(state='readonly')
        field.pack(fill='x', ipady=5)
        def copy():
            window.clipboard_clear()
            window.clipboard_append(steam_option())
            field.selection_range(0, 'end')
        themed_button(setup, 'Copy Launch Option', copy).pack(anchor='w', pady=(12, 0))
        show_over(setup, window)

    window_state = {} if window_state is None else window_state
    window = window_state.get('window')
    if window is None:
        try:
            window = tk.Tk()
        except tk.TclError as exc:
            raise ValueError('Open Clan Wars from your Ubuntu desktop session.') from exc
        window_state['window'] = window
    steam = shutil.which('steam')
    home = Path.home()
    common = steam_snap_common(steam, home)
    storage = snap_state(common) if common else state
    workspace = storage/'game-files'
    name_file = state/'warrior-name.json'
    try:
        warrior_name = display_name(read_json(name_file, 1024)['name'])
    except (OSError, ValueError, KeyError, TypeError):
        warrior_name = ''
    map_sync = MapSync(lobby, ROOT, workspace)
    app = UbuntuDesktop(window, lobby, lambda current:GameHandoff(current,state), map_sync=map_sync,
                        release_server_id=selected[0] if selected else None,
                        window_settings_dir=state)  # #248: the private Linux Starter data folder

    def fill_steam_name():
        if app.closing or app.name.get().strip():
            return
        persona = warrior_name or steam_persona(shutil.which('steam'), home)
        if persona:
            app.name.set(persona)
        else:
            app.schedule_ui(2500, fill_steam_name)

    fill_steam_name()
    window.title('Clan Wars • Ubuntu Starter Preview')
    app.button(app.sidebar, 'Steam Setup', show_setup, False).pack(fill='x', padx=18, pady=(6,0))
    if lobby.public_supported:
        app.public_panel = direct_client.PublicCTFPanel(tk, app, lobby)
        app.show_panel('public' if lobby.public_only else 'lobbies')
    if getattr(lobby, 'pug_supported', False):
        app.pug_panel = direct_client.RankedPugPanel(tk, app, lobby)
    armor_panel = getattr(direct_client, 'ArmorPanel', None)
    # FIX(armor-tab-always-visible) #156: the Armor tab is shown whatever the selected server supports.
    # Depends on: lobby.armor_supported gating only saving (direct_client.ArmorPanel); coordinator previews.
    if armor_panel is not None:
        viewport = armor_viewport(tk, direct_client.ArmorViewport)

        class UbuntuArmorPanel(armor_panel):
            def select_suit(self, event=None):
                super().select_suit(event)
                key = self.current_selection()
                if (key in direct_client.ARMOR_MODEL_BLOBS and key not in self.models
                        and key != self.displayed_model):
                    self.model_status.configure(text='Loading 3D suit…')
                    self.submit(key)

            def show_model(self, key):
                model = self.models.get(key)
                if model is None:
                    return False
                try:
                    if self.viewport is None:
                        self.viewport = viewport(self.model_frame)
                    self.present_model(model)
                except (AttributeError, OSError, ValueError, tk.TclError):
                    self.model_frame.pack_forget()
                    self.model_status.pack(fill='both', expand=True)
                    return False
                self.displayed_model = key
                return True

        app.armor_panel = UbuntuArmorPanel(tk, app, lobby, preview_lobby=coordinator,
                                            weapon_directory=ROOT/'weapon-library', weapon_state=state,
                                            weapon_viewport=viewport)
    app.settings_nav = app.button(app.sidebar, 'Settings', app.show_settings, False)
    app.settings_nav.pack(fill='x', padx=18, pady=(6, 0))
    launcher_tips = getattr(direct_client, 'LauncherTips', None)
    if launcher_tips is not None:
        sidebar_bg = app.sidebar.cget('bg')
        tips = tk.Frame(app.sidebar, bg=sidebar_bg)
        tips.pack(fill='x', padx=20, pady=(14, 0))
        app.label(tips, 'Tool Tips', 10, True, bg=sidebar_bg).pack(anchor='w')
        app.tool_tips = launcher_tips(tk, app, lobby, state, tips)
        app.voice_notice = app.label(tips, '', 9, color=MUTED, bg=sidebar_bg)
        app.refresh_voice_notice()
        app.tool_tips.tip_region.pack(fill='x')
        tk.Button(tips, text='Key Bindings Import in Settings', command=app.show_settings,
                  bg=sidebar_bg, fg=MUTED, activebackground=sidebar_bg, activeforeground=TEXT,
                  relief='flat', bd=0, padx=0, pady=2, anchor='w', cursor='hand2',
                  font=('Segoe UI', 9)).pack(anchor='w')

    def check_retail_import():
        with exclusive(state/'steam-session.lock'):
            offer = ubuntu_retail_import_offer(steam, home, storage)
        return offer[1] if offer is not None else None

    def import_first_launch_settings():
        with exclusive(state/'steam-session.lock'):
            offer = ubuntu_retail_import_offer(steam, home, storage)
            if offer is None:
                raise ValueError('Retail settings are unavailable for first-launch import. You can try again from Settings.')
            queue_retail_settings(offer[0], storage, first_launch=True)
        return 'Retail settings are queued for your next game. Check Settings for the import result.'

    next_server = None
    if coordinator is not None:
        def switch(connection, server):
            nonlocal next_server
            next_server = connection, server
            window_state['capabilities'] = picker.switch_capabilities
            window_state['open_lobby_action'] = picker.switch_action
            app.close(keep_window=True)
        picker = direct_client.RegionalServerPicker(app, coordinator, selected, switch, profile=state)
        if browser:
            app.show_panel('live')

    app.schedule_ui(None, app.offer_retail_import, storage, check_retail_import, import_first_launch_settings)
    if notice:  # why the in-game menu did not open; this window is the fallback
        app.show_release_progress(notice)
    if on_ready is not None:
        window.update_idletasks()
        on_ready()
    action = window_state.pop('open_lobby_action', None)
    if action is not None:
        app.schedule_ui(None, app.resume_open_lobby_action, action)
    window.mainloop()
    if getattr(app, 'close_worker', None):
        app.close_worker.join()
    return next_server


def recover_unreachable(report, state):
    """Explain a failed sign-in in the branded window (#249) and return (lobby, selected) after a successful
    Retry, or None when the player quits. Without a display, the console error is all there is."""
    import tkinter as tk
    import direct_client
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise RuntimeError(f'{report.headline()}. {report.summary()}') from exc
    root.withdraw()
    try:
        # Versioned Linux packages have no invitation route and no Local Play.
        choice, value = direct_client.recover_from_connect_failure(
            root, report, root=ROOT, profile=state, saved=None, local_available=False, voice=False)
    finally:
        root.destroy()
    return value if choice == 'connected' else None


def main(args=None, *, owned_state=None, on_ready=None):
    os.umask(0o077)
    args = list(sys.argv[1:] if args is None else args)
    if args[:1] == ['--dispatch']:
        return dispatch(args[1:])
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--steam-option', action='store_true')
    modes.add_argument('--check-lobby', action='store_true')
    parsed = parser.parse_args(args)
    if parsed.steam_option:
        print(steam_option())
        return 0
    import direct_client
    state = private_area() if owned_state is None else owned_state
    with exclusive(state/'starter.lock') if owned_state is None else nullcontext():
        from code_sets import running_release
        versioned = running_release(ROOT) is not None
        selected, browser = None, False
        notice = None
        if versioned and not parsed.check_lobby:
            menu = open_menu(state)
            if menu is not None and menu[0] == 'retry':
                # A pre-game switch failed. Ask Steam once for the current
                # release, carrying the one-shot guard in the new request.
                # No reason: the player chose "Not now" in the launch window (#462), so no second window.
                if menu[1]:
                    print(menu[1], file=sys.stderr)
                    try:
                        from tkinter import messagebox
                        messagebox.showwarning('Phoenix Rising', menu[1] + '\nStarting your current release.')
                    except Exception:
                        pass  # Keep the logged reason on a headless start.
                menu = open_menu(state)
            if menu is not None:
                if menu[0] == 'closed':
                    return 0  # ubuntu_startup restarts into a release selected from the menu
                if menu[1]:
                    notice = 'Classic launcher: ' + menu[1]
                    print(f'Phoenix Rising Starter: {menu[1]}', file=sys.stderr)
        if versioned:
            report = direct_client.ConnectReport()
            try:
                coordinator, selected = direct_client.preferred_group_lobby(ROOT, profile=state, report=report)
            except (direct_client.CommunityError, OSError, ValueError) as exc:
                if parsed.check_lobby:
                    raise
                print(f'Phoenix Rising Starter: server sign-in failed: {exc}', file=sys.stderr)
                coordinator = None
            if coordinator is None:
                if parsed.check_lobby:
                    raise ValueError('No server is listed for this Linux Starter release channel.')
                # #249: the same "Can't reach the server" window as Windows, instead of a console error.
                recovered = recover_unreachable(report, state)
                if recovered is None:
                    if on_ready is not None:
                        on_ready()  # an unreachable server does not invalidate a verified update
                    return 0
                coordinator, selected = recovered
            lobby = coordinator
        else:
            primary = direct_client.group_connection(ROOT, state)
            coordinator = direct_client.DirectClient(primary)
            lobby = coordinator
        try:
            if parsed.check_lobby:
                capabilities = coordinator.capabilities()
                coordinator.live_matches()
                print(f'Connected to Phoenix Rising. {len(coordinator.server_maps)} maps; '
                      f'Public lobby: {capabilities.get("publicCTF") is True}. Proton was not started.')
                return 0
            if not versioned:
                lobby, selected = direct_client.preferred_regional_lobby(coordinator)
                if lobby is coordinator:
                    lobby = direct_client.DirectClient(primary)
            needs_probe = not versioned and selected is None
            window_state = {}
            while True:
                try:
                    if needs_probe:
                        lobby.capabilities()
                    next_server = show_starter(lobby,state,on_ready,coordinator=coordinator,
                                               selected=selected,browser=browser,window_state=window_state,
                                               notice=notice)
                finally:
                    if lobby is not coordinator:
                        lobby.close()
                if next_server is None:
                    break
                connection, selected = next_server
                lobby = direct_client.DirectClient(connection, ssl_context=coordinator.context)
                lobby.apply_direct_capabilities(window_state.pop('capabilities'))
                needs_probe = False
                on_ready, browser, notice = None, True, None
        finally:
            coordinator.close()
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'Clan Wars Ubuntu Starter: {exc}',file=sys.stderr)
        sys.exit(1)
