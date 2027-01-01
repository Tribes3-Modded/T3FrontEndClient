"""Windows-side game ownership for a native Ubuntu Join Game request."""
from contextlib import suppress
from base64 import b64decode
import json
from pathlib import Path
import re
import threading
import time
from tempfile import TemporaryDirectory


VOICE_FILE = 'proximity-voice.json'
IMPORT_FILE = 'retail-settings-import.json'
IMPORT_RESULT = 'retail-settings-result.json'
IMPORT_INIS = ('Input.ini', 'GameUserSettings.ini', 'EnhancedInput.ini', 'Scalability.ini')
IMPORT_LIMIT = 6 * 1024 * 1024


def voice_preferences(path, previous=None):
    from direct_network import read_json
    try:
        value = read_json(path, 1024)
    except FileNotFoundError:
        return {} if previous is None else previous
    except (OSError, ValueError):
        value = None
    if isinstance(value, dict):
        if type(value.get('enabled')) is bool:
            return value
        if 'enabled' not in value and type(value.get('key')) is int:
            # A legacy key-only update must not override a live mute.
            return value if previous is None else dict(value, enabled=previous['enabled'])
    return {'enabled': False} if previous is None else previous


def steam_retail_local_data(prefix):
    """Only select a unique retail user from the original Steam prefix."""
    if not prefix or not Path(prefix).is_absolute():
        return None
    users = Path(prefix)/'pfx/drive_c/users'
    try:
        candidates = [config for config in users.glob('*/AppData/Local/Topaz/Saved/Config/Windows')
                      if any((config/name).is_file() for name in IMPORT_INIS)]
    except OSError:
        return None
    return candidates[0].parents[3] if len(candidates) == 1 else None


def apply_retail_import(state, directory):
    from direct_network import read_json, write_json
    from player_profile import CONFIG_DIRECTORY, INI_LIMIT, ProfileError, import_retail_settings
    pending = state/IMPORT_FILE
    try:
        data = read_json(pending, IMPORT_LIMIT)
    except FileNotFoundError:
        return
    except (OSError, ValueError) as exc:
        message = f'Could not read the queued retail settings: {exc}'
    else:
        try:
            first_launch = (isinstance(data, dict) and data.get('firstLaunch') is True
                            and data.keys() == {'firstLaunch', 'files'})
            if first_launch:
                data = data['files']
            if not isinstance(data, dict) or not data or not data.keys() <= set(IMPORT_INIS):
                raise ProfileError('Invalid queued retail settings.')
            with TemporaryDirectory(dir=directory) as temporary:
                local = Path(temporary)
                config = local/'Topaz'/CONFIG_DIRECTORY
                config.mkdir(parents=True)
                for name, encoded in data.items():
                    raw = b64decode(encoded, validate=True)
                    if len(raw) > INI_LIMIT:
                        raise ProfileError('Retail settings exceed their size limit.')
                    (config/name).write_bytes(raw)
                changed = import_retail_settings(retail_local_app_data=local, first_launch=first_launch)
            message = ('Retail settings imported.' if changed else 'Community settings already match retail.')
        except (OSError, TypeError, ValueError) as exc:
            message = f'Retail settings were not imported: {exc}'
    write_json(state/IMPORT_RESULT, {'message': message})
    pending.unlink(missing_ok=True)


def status(directory, phase, *, error=None, progress=None, watch_released=False, public_round=None):
    temporary = directory/'status.tmp'
    temporary.write_text(json.dumps(dict(status=phase,error=error,progress=progress,
                                         watch_released=watch_released,
                                         **({'publicRound': public_round} if public_round else {}))),encoding='utf-8')
    temporary.replace(directory/'status.json')


def serve(directory: Path, package: Path, game_dir: Path, workspace: Path, context):
    request_path = directory/'claimed.json'
    info = request_path.stat()
    if info.st_size > 32768:
        raise ValueError('Invalid Clan Wars handoff size.')
    request = json.loads(request_path.read_bytes())
    request_path.unlink()
    if not 0 <= time.time() - info.st_mtime <= 300:
        raise ValueError('The Clan Wars handoff expired.')
    # FIX(public-queue-pickup) #740: after Steam claims the request, Proton owns the queued offer.
    # Depends on: GameHandoff flagging automatic joins and keeping the same admission for public_leave.
    queued_offer = request.get('role') == 'public' and request.get('queued_offer') is True
    if (directory/'cancel').exists() and not queued_offer:
        status(directory,'stopped')
        return 0
    role = request['role']
    if role == 'menu':  # a test release starts in the in-game menu instead of the classic launcher
        from ubuntu_menu import serve_menu
        return serve_menu(directory, package, game_dir, workspace, request)
    from direct_client import DirectClient, DirectGame
    from map_sync import MapSync
    from player_profile import DEFAULT_FLAG_MARKER_PERCENT, DEFAULT_VEHICLE_KEY, VEHICLE_KEYS

    if role not in ('player', 'public', 'spectator', 'ranked'):
        raise ValueError('Invalid Clan Wars handoff role.')
    flag_marker_percent = request.get('flag_marker_percent', DEFAULT_FLAG_MARKER_PERCENT)
    if type(flag_marker_percent) is not int or not 25 <= flag_marker_percent <= 100:
        raise ValueError('Invalid flag marker size in Clan Wars handoff.')
    # FIX(vehicle-key-setting) T3FrontEndClient#859: the Starter's vehicle key; an older Starter, or a key outside
    # the list, plays with G.
    # Depends on: community_game passing it to client_entry as --vehicle-key.
    vehicle_key = request.get('vehicle_key', DEFAULT_VEHICLE_KEY)
    if vehicle_key not in VEHICLE_KEYS:
        vehicle_key = DEFAULT_VEHICLE_KEY
    # FIX(vehicle-seat-keys) T3BackEndServer#1463
    # Depends on: the Linux launcher sending the keys in driver, passenger order.
    from player_profile import DEFAULT_SEAT_KEYS, valid_vehicle_seat_keys
    pair = request.get('vehicle_seat_keys')
    seat_keys = tuple(pair) if valid_vehicle_seat_keys(pair) else DEFAULT_SEAT_KEYS
    public = role == 'public'
    team = request.get('team', 'auto') if public else 'auto'
    if team not in ('auto', 'blue', 'red'):
        raise ValueError('Invalid public lobby team choice.')
    session = request.get('direct_session')
    client_type = DirectClient
    # FIX(direct-network-budget) #802
    # Depends on: the Linux GUI recording the rate of this admission, independent of the Proton profile.
    from player_profile import NETWORK_BUDGETS
    budget = request.get('network_budget', 0)
    if role == 'spectator' or type(budget) is not int or budget not in NETWORK_BUDGETS:
        budget = 0
    if session is not None:
        if not isinstance(session, str) or re.fullmatch('[0-9a-f]{32}', session) is None:
            raise ValueError('Invalid Clan Wars handoff admission.')

        class HandoffClient(DirectClient):
            def begin_game_attempt(self):
                # Keep the GUI's admission identity when resetting owned sockets.
                with self.lock:
                    super().begin_game_attempt()
                    self.direct_session = session
                    self.network_budget = budget

        client_type = HandoffClient
    lobby = client_type(request['connection'], ssl_context=context)
    if session is not None:
        lobby.direct_session = session
        lobby.network_budget = budget
    game = None
    spectator = role == 'spectator'
    try:
        if queued_offer and (directory/'cancel').exists():
            with suppress(RuntimeError, OSError):
                lobby.public_leave()
            status(directory, 'stopped')
            return 0
        if spectator:
            watch_id, token = request.get('watch_id'), request.get('watch_token')
            if (not isinstance(watch_id, str) or not re.fullmatch('[A-Za-z0-9_-]{16,64}', watch_id)
                    or not isinstance(token, str) or not token.isascii() or not 32 <= len(token) <= 128):
                raise ValueError('Invalid spectator handoff.')
            lobby._watch_tokens[watch_id] = token
        caps = lobby.capabilities()
        lobby.code, lobby.token, lobby.player_id = request['code'], request['token'], request['player']
        lobby.match_server_label = request.get('match_server_label')
        state = directory.parent.parent
        voice_path = state/VOICE_FILE
        if (state/IMPORT_FILE).is_file():
            try:
                apply_retail_import(state, directory)
            except OSError as exc:
                print(f'Could not finish the retail settings import: {exc}', flush=True)
        previous_voice = None

        def refresh_voice():
            nonlocal previous_voice
            if not getattr(lobby, 'proximity_supported', False):
                return
            from direct_client import DEFAULT_PTT_KEY, PTT_KEY_NAMES
            preferences = voice_preferences(voice_path, previous_voice)
            key = preferences.get('key', DEFAULT_PTT_KEY)
            choice = {'key': key if type(key) is int and key in PTT_KEY_NAMES else DEFAULT_PTT_KEY,
                      'enabled': preferences.get('enabled') is not False}
            if choice != previous_voice:
                lobby.bind_proximity_key(choice['key'])
                lobby.set_proximity_voice(choice['enabled'])
                previous_voice = choice

        refresh_voice()
        sync = MapSync(lobby,package,workspace)
        if hasattr(sync, 'store_open'):  # store-first downloads (T3BackEndServer#202)
            from map_sync_contract import CONTENT_STORE_CAPABILITY
            sync.start(caps.get('mapFileSync'), session_version=caps.get('mapSessionSync'),
                       content_store=caps.get(CONTENT_STORE_CAPABILITY))
        elif hasattr(sync, 'session_enabled'):
            sync.start(caps.get('mapFileSync'), session_version=caps.get('mapSessionSync'))
        else:
            sync.start(caps.get('mapFileSync'))
        # StableGame binds the desktop Job receipt to this workspace path.
        game = DirectGame(lobby, package, game_dir, workspace,
                          workspace/'direct-desktop-control', map_sync=sync,
                          flag_marker_percent=flag_marker_percent, weapon_state=state, vehicle_key=vehicle_key,
                          vehicle_seat_keys=seat_keys)
        failure = []
        offer_stopped = threading.Event()

        class PublicCancellation(threading.Event):
            def is_set(self):
                # During a rotation the worker cannot poll Leave until the old game has closed.
                return super().is_set() or (directory/'cancel').exists()

        def join():
            try:
                if public:
                    if queued_offer:
                        if game.start_public(request['name'], team=team, cancel=PublicCancellation()) == 'stopped':
                            offer_stopped.set()
                    elif team == 'auto':
                        game.start_public(request['name'])
                    else:
                        game.start_public(request['name'], team=team)
                elif spectator:
                    game.start_spectating(watch_id)
                elif role == 'ranked':
                    game.start_pug(request['ranked_room'], request['ranked_game'])
                else:
                    game.start(expected_map=request['map'], expected_match_id=request['match'])
            except Exception as exc:
                failure.append(str(exc))
        # FIX(public-round-notice) #1144: the desktop cannot poll this worker during cleanup.
        # Depends on: DirectGame announcing only an accepted rotation before waiting for the old Job.
        def on_stopping(notice):
            with suppress(OSError):  # A busy status file must not cancel the handoff.
                status(directory, 'stopping', progress=notice)

        launch = threading.Thread(target=join,name='ubuntu-owned-game')
        launch.start()
        next_poll = 0
        next_voice = 0
        last = None
        while True:
            snapshot = game.snapshot()
            phase = snapshot['status']
            cancelled = (directory/'cancel').exists()
            if cancelled:
                game.stop()
            now = time.monotonic()
            if now >= next_voice:
                refresh_voice()
                next_voice = now + 1
            if public and not cancelled and phase == 'playing' and now >= next_poll:
                next_poll = now + 2
                with suppress(RuntimeError, OSError):
                    current = game.public_round
                    state = lobby.public_state(renew=True)
                    if (current and state.get('id') == current[0] and state.get('phase') == 'playing'
                            and type(state.get('round')) is int and state['round'] > current[1]):
                        # A failed handoff also changes status. Never publish the old playing snapshot over it.
                        with suppress(RuntimeError, OSError):
                            game.continue_public((current[0],state['round']), on_stopping=on_stopping,
                                                 cancel=PublicCancellation())
                        last = None
                        continue
            if offer_stopped.is_set() and not launch.is_alive() and phase == 'idle':
                status(directory, 'stopped')
                return 0
            if failure and not launch.is_alive() and phase == 'idle':
                status(directory,'failed',error=failure[0],
                       watch_released=spectator and watch_id not in lobby._watch_tokens)
                return 1
            if not launch.is_alive() and phase in ('stopped','finished','failed','quarantined'):
                if game.thread is not None and game.thread.is_alive():
                    time.sleep(.25)
                    continue
                # FIX(results-return-notice) #1124: the GUI can miss the entire stopping interval.
                # Depends on: CommunityGame publishing a final explanation of an automatic return.
                error = snapshot.get('error') or (failure[0] if failure else None)
                status(directory, phase, error=error,
                       progress=snapshot.get('progress') if phase == 'finished' and not error else None,
                       watch_released=spectator and watch_id not in lobby._watch_tokens)
                return int(phase in ('failed','quarantined'))
            # FIX(ubuntu-public-round) #981
            # Depends on: DirectGame.public_round coming from a validated public target, never a lobby poll.
            admitted = game.public_round if public and phase == 'playing' and not cancelled else None
            entry = (phase,snapshot.get('error'),snapshot.get('progress'),admitted)
            if entry != last:
                status(directory,'starting' if phase=='idle' else phase,
                       error=entry[1],progress=entry[2],public_round=entry[3])
                last = entry
            time.sleep(.25)
    finally:
        try:
            if game is not None:
                game.stop()
                if spectator:
                    with suppress(RuntimeError, OSError):
                        game.stop_spectating()
                sync.cancelled.set()
        finally:
            lobby.close()
