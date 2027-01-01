"""Owned development client session started from an authenticated lobby state."""
import importlib.util
import hashlib
import json
import os
import re
from pathlib import Path
import threading
import time
import uuid

from client_preparation import (MAX_PREPARED_IDENTITIES, empty_client_job, logged_stage,
                                remove_staged_game, stable_lobby_path, staged_session)
# FIX(vehicle-pad-fleet) #258, #785
# Depends on: the verified Direct announcement naming the full station and vehicle pair.
from asset_pack_contract import vehicle_session
from community_transport import LOBBY_REMOVED, CommunityConnectionError, CommunityError
from map_catalog import verified_catalog
from runtime_health import runtime_failure
from startup_progress import PHASES, observed_phase, observed_failure, runtime_phase, archive_caption

PUBLIC_CONNECT_SECONDS = 150
JOIN_REQUEST = 'JOIN_REQUESTED'
LOBBY_CHECK_SECONDS = 5  # how often the Starter checks its lobby while it prepares a match
MATCH_PLACE_SECONDS = 60  # how long prepared files wait for the match to let this player in
MATCH_STARTED = "Match started. You'll join as soon as your files are ready."


def _cancelled_job_receipt(error, argv, artifacts):
    """Accept a failed stop-file read only after the supervisor emptied this Job."""
    if not isinstance(error, PermissionError) or error.filename != str(artifacts / 'stop.json'):
        return None
    try:
        receipt = json.loads((artifacts / 'owner/execution.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if (isinstance(receipt, dict) and receipt.get('status') == 'supervisor_error'
            and receipt.get('argv') == argv and receipt.get('assigned_suspended') is True
            and 'job_active_processes_after_cleanup' in receipt and empty_client_job(receipt)):
        return receipt
    return None


PLACE_LOST = ('The match started while your files were being prepared, and this server gave your place away. '
              'Join the match again from Play.')


class PublicJoinCancelled(CommunityError):
    """The player chose Leave while waiting for a public match target."""


class MatchOver(CommunityError):
    """The match ended or was replaced while this Starter prepared it. The player is still in the lobby."""


# FIX(join-keeps-place-while-preparing) T3BackEndServer#1618: preparing a match can take longer than the match waits.
# The Starter's window makes no lobby check while a join runs, so the host took the player for gone and nobody told them.
# Depends on: the host keeping the place of a Starter whose own lobby session was used in the last 90 seconds
# (lobby_controller._starter_present); a host without that answering session_invalid once the place is gone; only a
# private match as a player making this check, so ranked, public and spectator joins stay as they are.
class LobbyWatch:
    """Checks the lobby while this Starter prepares one private match, and stops preparing when it no longer helps."""

    def __init__(self, game, match_id):
        self.game, self.match_id = game, match_id
        self.ended = None
        # The lobby is fine, but the match has not let this player in yet. The host shows a running match as starting
        # to a player it has not taken back, so this also covers a match that the others already play.
        self.waiting = False
        self.reason = None  # what the server says this player waits for
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, name='lobby-while-preparing', daemon=True)
        self.thread.start()

    def _run(self):
        while not self.done.wait(LOBBY_CHECK_SECONDS):
            if self.ended is None:
                self.look()
            if self.ended is not None:
                self.game.stop_useless_preparation(self)

    def look(self):
        """Read the lobby once. Keeps the reason when this match can't be joined any more."""
        try:
            room = self.game.lobby.action('state')
        except CommunityConnectionError:
            return  # a lost connection says nothing about the match; the next check tries again
        except CommunityError as exc:
            if exc.code in ('lobby_missing', 'session_invalid'):
                self.ended = self.lost(exc)
            return
        match = room.get('match')
        self.waiting = not (isinstance(match, dict) and room.get('phase') == match.get('status') == 'ready')
        loading = match.get('loading') if isinstance(match, dict) else None
        progress = match.get('progress') if isinstance(match, dict) else None
        self.reason = progress.strip() if isinstance(progress, str) and progress.strip() else None
        if not isinstance(match, dict) or match.get('id') != self.match_id or room.get('phase') not in ('starting', 'ready'):
            reason = room.get('error')
            reason = reason.strip() + ' ' if isinstance(reason, str) and reason.strip() else ''
            self.ended = MatchOver(reason + 'This match ended while your files were being prepared. '
                                   "You're still in the lobby.")
        elif isinstance(loading, dict) and loading.get('state') == 'playing':
            with self.game.lock:
                if not self.done.is_set():  # an answer that arrives after this join says nothing about the next one
                    self.game.join_notice = MATCH_STARTED

    @staticmethod
    def lost(exc):
        return exc if exc.code == 'lobby_missing' or str(exc) == LOBBY_REMOVED else CommunityError(PLACE_LOST, exc.code)

    def check(self):
        if self.ended is not None:
            raise self.ended

    def place(self, target_loader):
        """The match's fresh target, once the match lets this player in."""
        until = time.monotonic() + MATCH_PLACE_SECONDS
        retried = False
        while True:
            self.check()
            if self.game.stop_requested:
                return None
            try:
                return target_loader()
            except CommunityError as exc:
                if exc.code in ('lobby_missing', 'session_invalid'):
                    raise self.lost(exc) from exc
                self.look()
                self.check()
                # Once more when the match let the player in between the two requests; then the error is a real one.
                if not self.waiting and retried:
                    raise
                retried = not self.waiting
                if time.monotonic() >= until:
                    raise CommunityError('The match did not let you in within a minute. You are still in the lobby. '
                                         f'The server says: {self.reason or exc}') from exc
                with self.game.lock:
                    self.game.startup_phase = 'waiting_match_place'
            self.done.wait(1)

    def close(self):
        self.done.set()


class CommunityGame:
    def __init__(self, lobby, package, game_source, workspace, artifacts, *, catalog_loader=verified_catalog,
                 map_sync=None, flag_marker_percent=None, weapon_state=None, retail_session=None, vehicle_key=None,
                 vehicle_seat_keys=None):
        self.lobby = lobby
        self.catalog_loader = catalog_loader
        self.map_sync = map_sync
        self.flag_marker_percent = flag_marker_percent
        # FIX(vehicle-key-setting) T3FrontEndClient#859: the Linux handoff's vehicle key; None reads the profile.
        # Depends on: client_entry's --vehicle-key writing it into the match script.
        self.vehicle_key = vehicle_key
        self.vehicle_seat_keys = vehicle_seat_keys
        self.weapon_state = weapon_state
        self.retail_session = retail_session
        self.package = Path(package).resolve(strict=True)
        self.game_source = Path(game_source).resolve(strict=True)
        self.workspace = Path(workspace).resolve()
        self.artifacts = Path(artifacts).resolve()
        if self.workspace == self.game_source or self.game_source in self.workspace.parents:
            raise ValueError('Client workspace must be outside the original game.')
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.artifacts.mkdir(parents=True, exist_ok=True)
        spec = importlib.util.spec_from_file_location('client_job_owner', self.package / 'lib/owned_native_session.py')
        self.owner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.owner)
        self.lock = threading.RLock()
        self.status = 'idle'
        self.error = None
        self.run = None
        self.current_artifacts = None
        self.vehicle_actions = None
        self.thread = None
        self.stop_requested = False
        self.scoreboard_return = False
        self.failure_reason = None
        self.cancellation_written = False
        self.startup_phase = None
        self.join_notice = None  # what happened in the lobby's match while this join prepares
        self.archive_caption = None
        self.startup_failure = None
        self.preparation_status = 'idle'
        self.preparation_error = None
        self.preparation_artifacts = None
        self.preparation_thread = None
        self.preparation_descriptor = None
        self.preparation_stop_requested = False
        self.preparation_revision = None
        self.preparation_vehicle_packs = None
        self.role = 'player'
        self.public_round = None
        self.public_cancel = self.round_change = None
        self.joining_next_round = False
        self.public_connect_deadline = None
        self.watch_id = None
        self.match_id = None
        self.watch_releasing = False

    def _release_watch(self):
        """Retain the grant until both process cleanup and server release succeed."""
        with self.lock:
            if self.status in ('starting', 'playing', 'stopping', 'quarantined'):
                return False
            watch_id = self.watch_id
            if watch_id is None:
                return True
            if self.watch_releasing:
                return False
            self.watch_releasing = True
        try:
            self.lobby.release_spectator(watch_id)
            with self.lock:
                if self.watch_id == watch_id:
                    self.watch_id = None
            return True
        finally:
            with self.lock:
                self.watch_releasing = False

    def start_spectating(self, watch_id):
        if not isinstance(watch_id, str) or not re.fullmatch('[A-Za-z0-9_-]{16,64}', watch_id):
            raise CommunityError('Invalid spectator session identity.')
        return self._start(watch_id=watch_id)

    def stop_spectating(self):
        with self.lock:
            if self.role != 'spectator':
                return
        self.stop()
        self._release_watch()

    def _startup_contract(self):
        path=self.package/'package-manifest.json'
        return json.loads(path.read_text(encoding='utf-8')).get('startup_contract') if path.is_file() else None

    def prepare(self, *, for_start=False, revision=None, vehicle_packs=None):
        """Prepare files only; no match endpoint, profile or native game yet."""
        if self._startup_contract() != 'prepared-client-v1': return False
        with self.lock:
            if self.preparation_status=='quarantined':return False
            if not for_start and self.preparation_status in ('failed','stopped','spent'):return False
            if self.status not in ('idle','stopped','finished','failed') and not (for_start and self.status=='starting'):
                return False
            if self.preparation_status in ('preparing','ready'): return True
            if self.preparation_thread and self.preparation_thread.is_alive(): return False
            if self.map_sync is not None and not for_start:
                revision, catalog = self.map_sync.current
                if self.map_sync.available and not catalog:
                    return False
            artifacts=self.artifacts/('prepare-'+uuid.uuid4().hex)
            artifacts.mkdir(exist_ok=False)
            self.preparation_artifacts=artifacts
            self.preparation_status,self.preparation_error='preparing',None
            self.preparation_descriptor=None
            self.preparation_stop_requested=False
            self.preparation_revision=revision
            self.preparation_vehicle_packs=vehicle_packs
            argv=[str(self.package/'python/python.exe'),'-B','-u',str(self.package/'client.py'),
                  '--prepare-only','--game-dir',str(self.game_source),'--workspace',str(self.workspace)]
            if revision is not None:
                argv += ['--map-revision', revision]
            if vehicle_packs is not None:
                argv += ['--asset-packs', json.dumps(vehicle_packs, separators=(',', ':'), sort_keys=True)]
            if getattr(self.retail_session, 'stable', None) is not None:
                # FIX(prepare-between-matches-stale) #672: tell the --prepare-only subprocess when the menu's
                # kept game is idle between matches so it replaces stale community files in place instead of
                # falling back to a second full folder. Never passed while a match is running.
                # Depends on: RetailSession.idle_between_matches() and client_entry --between-matches.
                idle_check = getattr(self.retail_session, 'idle_between_matches', None)
                if callable(idle_check) and idle_check():
                    argv.append('--between-matches')
                # The menu's game is running from the kept game folder; this match only adds its maps (#394).
                argv.append('--menu-open')
            self.preparation_thread=threading.Thread(target=self._prepare,args=(argv,artifacts),name='client-preparation',daemon=False)
            self.preparation_thread.start()
            return True

    def _prepare(self, argv, artifacts):
        failure_status='quarantined'
        unused = None
        try:
            result=self.owner.run_owned_job(argv,self.package,dict(os.environ),artifacts/'owner',
                                           budget=900,cancellation_path=artifacts/'stop.json')
            if not empty_client_job(result):
                raise CommunityError('Client preparation cleanup could not be confirmed.')
            failure_status='failed'
            log=artifacts/'owner/stdout.log'
            if log.is_file() and log.stat().st_size>1048576: raise CommunityError('Preparation output exceeded its bound.')
            lines=log.read_text(errors='replace').splitlines() if log.is_file() else []
            descriptors=[line[len('CLIENT_PREPARED|'):]for line in lines if line.startswith('CLIENT_PREPARED|')]
            for line in lines:
                if line.startswith('CLIENT_MENU_FALLBACK|'):print(line[:600],flush=True)  # say why in the Starter's own log
            unused = logged_stage(lines)
            with self.lock:
                if self.preparation_stop_requested:
                    self.preparation_status='stopped';return
            if result.get('status')!='terminal' or result.get('exit_code')!=0 or len(descriptors)!=1:
                raise CommunityError(observed_failure(lines) or 'Client file preparation did not finish.')
            descriptor=json.loads(descriptors[0]);path=Path(descriptor['path'])
            staged_session(self.workspace, path.parent, package=self.package)
            if (path.name!='prepared.json'
                    or path.resolve(strict=True)!=path or path.stat().st_size>4*1024*1024
                    or hashlib.sha256(path.read_bytes()).hexdigest()!=descriptor['sha256']):
                raise CommunityError('Client preparation returned an invalid owned descriptor.')
            if unused is not None and unused != path.parent:
                raise CommunityError('The prepared descriptor did not match its owned session.')
            with self.lock:
                if self.preparation_stop_requested:
                    self.preparation_status='stopped'
                else:
                    self.preparation_descriptor=descriptor
                    self.preparation_status='ready'
                    unused = None
        except Exception as exc:
            if (failure_status == 'quarantined' and self.preparation_stop_requested
                    and _cancelled_job_receipt(exc, argv, artifacts) is not None):
                failure_status = 'stopped'
            with self.lock:
                self.preparation_status = failure_status
                self.preparation_error = None if failure_status == 'stopped' else str(exc)
        finally:
            self._retire_payload(unused)

    def _retire_payload(self, run):
        if run is None or run == stable_lobby_path(self.workspace, self.package):
            return
        try:
            remove_staged_game(self.workspace, run)
        except (OSError, ValueError) as exc:
            # A locked or unsafe payload remains available to the offline cleanup tool.
            print(f'CLIENT_STORAGE_CLEANUP_DEFERRED|{exc}', flush=True)

    def _prepared_for_join(self, revision=None, *, vehicle_packs=None):
        with self.lock:
            # Background preparation may have staged an older, optional TA-BASE
            # model before we knew which station cook the player would join.
            stale = self.preparation_revision != revision or self.preparation_vehicle_packs != vehicle_packs
            previous = self.preparation_thread if stale else None
            if stale:
                self._cancel_preparation()
        if previous:
            previous.join()
        with self.lock:
            if self.stop_requested:
                return None
            if stale and self.preparation_status != 'quarantined':
                self.preparation_status = 'idle'
            if not self.prepare(for_start=True, revision=revision, vehicle_packs=vehicle_packs):
                raise CommunityError(self.preparation_error or 'Client preparation is unavailable.')
        with self.lock:thread=self.preparation_thread
        if thread:thread.join()
        with self.lock:
            if self.stop_requested:return None
            if self.preparation_status!='ready' or not self.preparation_descriptor:
                raise CommunityError(self.preparation_error or 'Client preparation is not ready.')
            result=self.preparation_descriptor
            self.preparation_descriptor=None;self.preparation_status='spent'
            return result

    def start(self, *, expected_map=None, expected_match_id=None):
        return self._start(expected_map=expected_map, expected_match_id=expected_match_id)

    def start_pug(self, room_id, game):
        return self._start(expected_map=game['map'], expected_match_id=game['matchId'],
                           pug_target=lambda: self.lobby.pug_target(room_id, game), pug_map=game)

    def _start(self, *, watch_id=None, expected_map=None, expected_match_id=None, public_name=None,
               public_cancel=None, public_team='auto', pug_target=None, pug_map=None):
        # FIX(public-queue-pickup) #740: a delayed offer leaves other sessions alone.
        # Depends on: start_public releasing a stopped pickup and the panel cancelling under this lock.
        if public_cancel is None:
            self._release_watch()
        # Desktop calls this on a worker. Reserve the session briefly, then keep
        # expensive verification outside the snapshot lock used by the Tk loop.
        with self.lock:
            if public_cancel is not None and (public_cancel.is_set() or self.watch_id is not None):
                return 'stopped'
            if self.status not in ('idle', 'stopped', 'finished', 'failed') or self.watch_id is not None:
                if public_cancel is not None and self.role != 'public':
                    return 'stopped'
                raise CommunityError('A game session is already active.')
            self.public_cancel = public_cancel
            self.joining_next_round = public_cancel is not None and public_cancel is self.round_change
            self.role = 'spectator' if watch_id is not None else 'public' if public_name is not None else 'player'
            self.public_round = None
            self.public_connect_deadline = None
            self.watch_id, self.match_id = watch_id, None
            self.status, self.error, self.run = 'starting', None, None
            self.current_artifacts, self.thread = None, None
            self.vehicle_actions = None
            self.stop_requested = False
            self.scoreboard_return = False
            self.failure_reason, self.cancellation_written = None, False
            self.startup_phase = 'checking_match'
            self.startup_failure = None
            self.join_notice = None
        prepared = watch = None
        try:
            public_reserved = False
            # The Ubuntu worker waits for the whole rotation here. Leave can arrive in the GUI
            # during the successor's map lookup or admission, after the old session has closed.
            def cancellation_requested():
                return self.stop_requested or (public_cancel is not None and public_cancel.is_set())

            def reserve_public():
                if public_team == 'auto':
                    self.lobby.public_join(public_name)
                else:
                    self.lobby.public_join(public_name, team=public_team)

            begin_attempt = getattr(self.lobby, 'begin_game_attempt', None)
            if begin_attempt is not None:
                begin_attempt()
            if public_name is not None:
                target_loader = lambda: self.lobby.public_target(cancelled=cancellation_requested)
                target = self.lobby.public_map()
            elif pug_target is not None:
                target_loader, target = pug_target, pug_map
            else:
                target_loader = (lambda: self.lobby.spectator_target(watch_id)) if watch_id is not None else self.lobby.match_target
                target = target_loader()
            if expected_match_id is not None and target.get('matchId') != expected_match_id:
                raise CommunityError('The match changed. Refresh the lobby before joining.')
            if expected_map is not None and target.get('map') != expected_map:
                raise CommunityError('The selected map changed. Refresh the lobby before joining.')
            if watch_id is not None:
                if (target.get('role') != 'spectator' or target.get('watchId') != watch_id
                        or not re.fullmatch('[0-9a-f]{32}', target.get('matchId', ''))):
                    raise CommunityError('The spectator target is invalid.')
                self.match_id = target['matchId']
            manifest = json.loads((self.package / 'package-manifest.json').read_text(encoding='utf-8')) if (self.package / 'package-manifest.json').is_file() else {}
            startup_contract = manifest.get('startup_contract')
            if watch_id is not None and manifest.get('spectator_contract') != 'native-spectator-v1':
                raise CommunityError('Update the community client to spectate this match.')
            if startup_contract not in (None, 'verified-child-map-v1', 'prepared-client-v1'):
                raise CommunityError('Unsupported client startup contract. Update the community client.')
            if startup_contract is None:
                with self.lock: self.startup_phase = 'verifying_maps'
                try: catalog = self.catalog_loader(self.package)
                except (OSError,ValueError,TypeError) as exc:
                    raise CommunityError('Client map files could not be verified.') from exc
                if catalog.get(target['map']) != target['contentHash']:
                    raise CommunityError('Your map files do not match this match. Update the community client.')
            if public_name is not None and target.get('phase') == 'idle' and not cancellation_requested():
                reserve_public()
                public_reserved = True
            vehicle_packs = None
            if startup_contract=='prepared-client-v1':
                revision = None
                if (watch_id is None and public_name is None and pug_target is None
                        and callable(getattr(self.lobby, 'action', None))):
                    watch = LobbyWatch(self, target.get('matchId'))
                if self.map_sync is not None:
                    with self.lock:self.startup_phase='checking_maps'
                    revision = self._map_revision(target)
                    if watch is not None:
                        watch.check()
                if (public_name is None and pug_target is None
                        and vehicle_session(target.get('assetPacks'))):
                    vehicle_packs = self._asset_packs(target, startup_contract)
                with self.lock:self.startup_phase='preparing_client'
                try:
                    prepared=(self._prepared_for_join(revision, vehicle_packs=vehicle_packs)
                              if vehicle_packs else self._prepared_for_join(revision))
                except CommunityError:
                    if watch is not None:
                        watch.check()  # a preparation stopped by the lobby check says why, not that it was stopped
                    raise
                if prepared is None:
                    with self.lock:self.status='stopped'
                    self._release_watch()
                    return self.status
            if public_name is not None:
                # Preparing a cold install can outlast a seat reservation or
                # a round. Stage the catalog before removing a live bot.
                with self.lock:
                    if cancellation_requested():
                        self.status = 'stopped'
                        return self.status
                    self.startup_phase = 'waiting_public_seat'
                if not public_reserved:
                    self.lobby.public_map()
                    if cancellation_requested():
                        with self.lock:
                            self.status = 'stopped'
                        return 'stopped'
                    reserve_public()
                    if cancellation_requested():
                        with self.lock:
                            self.status = 'stopped'
                        return 'stopped'
                prepared_target = target
                target = target_loader()
                self.public_round = target.get('publicRound')
                if (prepared is not None and getattr(self.map_sync, 'session_enabled', False)
                        and any(target.get(key) != prepared_target.get(key)
                                for key in ('map', 'contentHash', 'manifestHash'))):
                    self._retire_payload(Path(prepared['path']).parent)
                    prepared = None
                    with self.lock:self.startup_phase='checking_maps'
                    revision = self._map_revision(target)
                    with self.lock:self.startup_phase='preparing_client'
                    prepared = self._prepared_for_join(revision)
                    if prepared is None:
                        with self.lock:self.status = 'stopped'
                        return self.status
                    # A retry can confirm a rate after the host's first snapshot write failed.
                    verified = target_loader()
                    if ({key: value for key, value in verified.items() if key != 'networkBudget'}
                            != {key: value for key, value in target.items() if key != 'networkBudget'}):
                        raise CommunityError('The public round changed while preparing its map. Please join again.')
                    target = verified
                if startup_contract is None and catalog.get(target['map']) != target['contentHash']:
                    raise CommunityError('Your map files do not match this match. Update the community client.')
            elif pug_target is not None:
                verified = target_loader()
                if any(verified.get(key) != target.get(key)
                       for key in ('map', 'matchId', 'contentHash', 'manifestHash')):
                    raise CommunityError('The ranked match changed while preparing the game.')
                target = verified
                self.match_id = target['matchId']
            else:
                # Only the match itself must be unchanged. A direct host's endpoint is this client's local UDP
                # proxy for the current admission grant, which a long map preparation can outlive; join through
                # the fresh one (Quagmire and Arx on GameServer01, Dec 3).
                verified = target_loader() if watch is None else watch.place(target_loader)
                if verified is None:
                    with self.lock:self.status = 'stopped'
                    return self.status
                if ({key: value for key, value in verified.items() if key not in ('endpoint', 'networkBudget')}
                        != {key: value for key, value in target.items() if key not in ('endpoint', 'networkBudget')}):
                    raise CommunityError('The match changed while verifying your map. Please try again.')
                target = verified
            endpoint = target['endpoint']
            asset_packs = vehicle_packs or self._asset_packs(target, startup_contract, public=public_name is not None)
            ident = uuid.uuid4().hex
            argv = [str(self.package / 'python/python.exe'), '-B', '-u', str(self.package / 'client.py'),
                    '--endpoint', endpoint, '--game-dir', str(self.game_source), '--workspace', str(self.workspace)]
            server_label = (getattr(self.lobby, 'match_server_label', None)
                            or getattr(self.lobby, 'announced_server_label', None))
            if isinstance(server_label, str) and server_label:
                argv.append('--match-server-label=' + server_label)
            weather_off = target.get('weather') is False
            # Speed caps belong to this freshly verified private match, never the prepared game.
            capped = (watch_id is None and public_name is None and pug_target is None
                      and any(target.get('speedCaps', {}).values()))
            if capped:
                argv += ['--speed-caps', json.dumps(target['speedCaps'], separators=(',', ':'))]
            # FIX(client-rules) T3BackEndServer#992: the settings this match's own game script needs.
            # Depends on: community_transport checking them, and client_entry writing them into the match script.
            ruled = watch_id is None and public_name is None and pug_target is None and bool(target.get('clientRules'))
            if ruled:
                argv += ['--client-rules', json.dumps(target['clientRules'], separators=(',', ':'), sort_keys=True)]
            if (startup_contract in ('verified-child-map-v1','prepared-client-v1') or watch_id is not None or weather_off
                    or capped or ruled):
                argv += ['--expected-map', target['map'], '--expected-content-hash', target['contentHash']]
            self._weapon_options(argv, target, watch_id)
            if watch_id is None and target.get('projectileSettings') is True:
                from player_profile import load_projectile_settings
                # FIX(native-inheritance-menu) #550
                # Depends on: the retail session sending its saved categories via #548.
                # Request no legacy overrides for new matches. Preserve the local file.
                proposed = {} if self.retail_session is not None else load_projectile_settings()
                if public_name is None:
                    settings = self.lobby.projectile_settings(target['matchId'], proposed)
                else:
                    match_id, round_id = self.public_round
                    settings = self.lobby.public_projectile_settings(match_id, round_id, proposed)
                # Both host types pin the first accepted profile for a match. On
                # rejoin, mirror that response until the next match for prediction.
                if settings:
                    argv += ['--projectile-inheritance', json.dumps(settings, separators=(',',':'))]
            if target.get('flagIndicators') is True:
                argv.append('--show-flag-indicators')
                if self.flag_marker_percent is not None:
                    argv += ['--flag-marker-percent', str(self.flag_marker_percent)]
            # FIX(direct-network-budget) #802
            # Depends on: an accepted Direct target. A running retail menu already owns the game process.
            if (watch_id is None and self.retail_session is None and type(target.get('networkBudget')) is int
                    and target['networkBudget'] in (500000, 750000)):
                argv += ['--match-network-rate', str(target['networkBudget'])]
            if self.vehicle_key is not None and watch_id is None:
                argv += ['--vehicle-key', self.vehicle_key]
            # FIX(vehicle-seat-keys) T3BackEndServer#1463
            # Depends on: Linux passing both names to client_entry, Windows reading its own profile.
            if self.vehicle_seat_keys is not None and watch_id is None:
                argv += ['--vehicle-seat-keys', *self.vehicle_seat_keys]
            if weather_off:
                argv.append('--no-weather')
            if target.get('minimapVisibility'):
                argv += ['--minimap-visibility', target['minimapVisibility']]
            if asset_packs is not None:
                argv += ['--asset-packs', json.dumps(asset_packs, separators=(',', ':'), sort_keys=True)]
            if 'boundaryWall' in target:
                argv += ['--boundary-wall', 'block' if target['boundaryWall'] else 'ignore']
            if (target.get('boundary') or {}).get('warn_players') is False:
                argv.append('--no-boundary-warning')
            if public_name is not None:
                argv.append('--public-session')
            if watch_id is not None:
                argv += ['--spectate', '--match-id', target['matchId'], '--watch-id=' + watch_id]
            if prepared is not None:
                argv += ['--prepared',prepared['path'],'--prepared-sha256',prepared['sha256']]
            if self.lobby.test_source:
                argv += ['--headless', '--test-source', self.lobby.test_source]
            relay = None
            if (self.role != 'spectator' and asset_packs is not None
                    and vehicle_session(asset_packs)):
                bind = getattr(self.lobby, 'vehicle_sender', None)
                sender = bind(target) if bind and self.role == 'player' and pug_target is None else None
                if sender is None or prepared is None:
                    raise CommunityError('This vehicle map requires a private match on the primary Direct host.')
                from vehicle_actions import VehicleActions
                run = staged_session(self.workspace, Path(prepared['path']).parent, package=self.package)
                # FIX(vehicle-retail-focus) backend #926
                # Depends on: the exact RetailSession used by _run to join this match.
                relay = VehicleActions(run, sender, retail_session=self.retail_session)
            with self.lock:
                if cancellation_requested():
                    self.status = 'stopped'
                    cancelled = True
                else:
                    cancelled = False
                if not cancelled:
                    artifacts = self.artifacts / ident
                    artifacts.mkdir(exist_ok=False)
                    self.current_artifacts = artifacts
                    self.vehicle_actions = relay
                    self.startup_phase = 'launching_client'
                    self.thread = threading.Thread(target=self._run, args=(argv, artifacts), name='community-client-' + ident[:8], daemon=False)
                    self.thread.start()
                    prepared = None  # The owned join worker now owns the payload.
                    return self.status
            self._release_watch()
            return self.status
        except PublicJoinCancelled:
            with self.lock:
                self.status, self.error = 'stopped', None
                return self.status
        except Exception as exc:
            with self.lock:
                self.status, self.error = (('stopped', None) if self.stop_requested or isinstance(exc, MatchOver)
                                           else ('failed', str(exc)))
            self._release_watch()
            raise
        finally:
            if watch is not None:
                watch.close()
            if prepared is not None:
                self._retire_payload(Path(prepared['path']).parent)

    def _public_finish_route(self, public_round, watch_id):
        # Public CTF routes the legacy finish through the Studio-capable endpoint.
        # Observers use their separate watch grant and never send a round or finish.
        return (public_round is not None and watch_id is None
                and getattr(self.lobby, 'skin_studio_supported', False) is True)

    def _weapon_options(self, argv, target, watch_id):
        from player_profile import (CHAMPION_WEAPON_SKINS, THUMPER_WEAPON_SKINS, WEAPON_LOADOUT_FILE, available_weapon_skins,
                                    has_weapon_skin, load_weapon_loadout, shared_light_finish,
                                    weapon_library_directories, weapon_skin_choices, with_weapon_skins)
        match_id = target.get('matchId')
        public_round = target.get('publicRound')
        if self._public_finish_route(public_round, watch_id):
            match_id = public_round[0]
        shared = (getattr(self.lobby, 'weapon_finishes_supported', False) is True
                  and isinstance(match_id, str) and re.fullmatch('[0-9a-f]{32}', match_id) is not None)
        state = self.weapon_state
        loadout = load_weapon_loadout(state / WEAPON_LOADOUT_FILE) if state is not None and watch_id is None else {}
        directories = weapon_library_directories(state, self.package/'weapon-library')
        self.studio_match = match_id
        if state is not None and (self.package/'lua/skin_studio.lua').is_file():
            from skin_materials import verify_studio_materials
            for directory in directories:
                try:
                    verify_studio_materials(directory/'SkinStudio')
                except (OSError, ValueError, RuntimeError):
                    continue
                argv += ['--studio-library', str(directory/'SkinStudio')]
                break
        if not loadout and not shared:
            return
        skins = weapon_skin_choices(loadout)
        champion_skins = {item: skin for item, skin in skins.items() if skin in CHAMPION_WEAPON_SKINS}
        enabled = {}
        if champion_skins:
            library = next((path for path in directories if has_weapon_skin(path, next(iter(champion_skins.values())))), None)
            if library is not None:
                enabled.update(champion_skins)
                argv += ['--champion-weapon-library', str(library)]
        thumper = skins.get('446')
        if thumper in THUMPER_WEAPON_SKINS:
            library = next((path for path in directories if has_weapon_skin(path, thumper)), None)
            if library is not None:
                enabled['446'] = thumper
                argv += ['--thumper-weapon-library', str(library)]
        skin = shared_light_finish(loadout)
        candidates = []
        if shared:
            candidates = [(path, available_weapon_skins(path/'skins')) for path in directories]
            candidates = sorted(((path, paints) for path, paints in candidates if paints),
                                key=lambda entry: (skin in entry[1], len(entry[1])), reverse=True)[:4]
            if candidates and skin in candidates[0][1]:
                enabled['1'] = skin
            for library, _ in candidates:
                argv += ['--weapon-library', str(library)]
        elif skin:
            library = next((path for path in directories if has_weapon_skin(path, skin)), None)
            if library is not None:
                enabled['1'] = skin
                argv += ['--weapon-library', str(library)]
        if enabled or candidates:
            # The signed world cook can complement an older first-person library.
            # The child checks the bytes as it stages the first valid candidate.
            from skin_materials import WORLD_PACK
            for directory in directories:
                source = directory / WORLD_PACK
                try:
                    if source.is_dir():
                        argv += ['--world-library', str(source)]
                except OSError:
                    continue
        loadout = with_weapon_skins(loadout, enabled)
        if loadout:
            argv += ['--weapon-loadout', json.dumps(loadout, separators=(',', ':'))]
        if shared:
            argv += ['--weapon-finish-match', match_id]

    def _poll_weapon_finishes(self, stop, artifacts, match_id, watch_id, finish, public_round=None):
        from player_profile import WEAPON_SKINS, weapon_finish_snapshot

        options = {}
        if self._public_finish_route(public_round, watch_id):
            match_id, round_id = public_round
            if type(round_id) is not int or round_id < 1:
                return
            options = dict(studio=True, round_id=round_id)
        if watch_id is not None:
            finish = None
        snapshot = artifacts/'weapon-finishes.txt'
        status = snapshot.with_suffix('.status')
        temporary = snapshot.with_suffix('.tmp')
        registered = watch_id is not None
        expected = b'verified:' + finish.encode('ascii') if finish in WEAPON_SKINS.values() else None
        while not stop.is_set():
            try:
                if status.is_file():
                    with status.open('rb') as stream:
                        signal = stream.read(128)
                    equipped = signal == expected
                    mounted = equipped or signal == b'verified'
                    if mounted or not registered:
                        response = self.lobby.weapon_finishes(match_id, watch_id=watch_id, update=not registered,
                                                             finish=finish if equipped else None, **options)
                        if not mounted or stop.is_set():
                            return
                        if options and (not isinstance(response, dict) or type(response.get('round')) is not int
                                        or response['round'] != round_id):
                            raise ValueError('Weapon finishes belong to another public round.')
                        payload = weapon_finish_snapshot(response, match_id, int(time.time()))
                        temporary.write_bytes(payload)
                        os.replace(temporary, snapshot)
                        registered = True
                    else:
                        return
            except (CommunityError, OSError, ValueError):
                pass  # An expired snapshot falls back to stock without interrupting the match.
            stop.wait(1)

    def _asset_packs(self, target, startup_contract, *, public=False):
        """The match's asset pack announcement once every pack.json is cached and verified, else None (#614).

        A match without ``assetPacks`` is untouched. A pack match this client can't verify is refused: the
        client never plays against different collision from the host (T3BackEndServer docs/ASSET_PACKS.md)."""
        # FIX(asset-pack-client-collision) #614
        # Depends on: community_transport validating assetPacks on the match target, MapSync.fetch_asset_packs
        # verifying each pack.json by SHA-256, and client_entry building the rows from the same cached bytes.
        announcement = target.get('assetPacks')
        if announcement is None:
            return None
        if public:
            raise CommunityError('Public CTF cannot play maps with asset packs yet.')
        if self.map_sync is None or startup_contract != 'prepared-client-v1':
            raise CommunityError('Update the community client to join this map.')
        with self.lock:
            self.startup_phase = 'checking_maps'
        self.map_sync.fetch_asset_packs(announcement)
        return announcement

    def _map_revision(self, target):
        args = (target['map'], target['contentHash'])
        if 'manifestHash' in target:
            return self.map_sync.revision_for(*args, target['manifestHash'])
        return self.map_sync.revision_for(*args)

    def _session(self, artifacts):
        log = artifacts / 'owner/stdout.log'
        if log.is_file():
            if log.stat().st_size > 1048576:
                raise CommunityError('Client output exceeded its bound.')
            lines = log.read_text(errors='replace').splitlines()
            phase = observed_phase(lines)
            if phase is not None: self.startup_phase = phase
            self.archive_caption = archive_caption(lines) if phase == 'verifying_game' else None
            failure = observed_failure(lines)
            if failure is not None: self.startup_failure = failure
            for line in lines:
                if line.startswith('Session: '):
                    self.run = staged_session(self.workspace, Path(line[9:]), package=self.package)
                    break
        return self.run

    def _run(self, argv, artifacts):
        retire = None
        stop_finishes = threading.Event()
        try:
            owner = artifacts / 'owner'
            env = dict(os.environ, T3_CLIENT_DESKTOP_EXECUTION=str(owner/'execution.json'))
            relay = self.vehicle_actions
            if relay is not None:
                def active():
                    with self.lock:
                        return (not stop_finishes.is_set() and not self.stop_requested
                                and self.vehicle_actions is relay and self.current_artifacts == artifacts
                                and self.status == 'playing' and self.role == 'player'
                                and self.watch_id is None and self.run == relay.run)

                threading.Thread(target=relay.watch, args=(stop_finishes, active),
                                 name='match-vehicle-actions', daemon=True).start()
            if '--studio-library' in argv:
                from skin_session import start_studio
                from player_profile import weapon_skin_choices
                legacy = (weapon_skin_choices(json.loads(argv[argv.index('--weapon-loadout') + 1]))
                          if '--weapon-loadout' in argv else {})
                start_studio(stop_finishes, artifacts, self.lobby, self.weapon_state, self.package,
                             self.studio_match, self.public_round, self.watch_id,
                             {'weapon:' + item for item in legacy})
            if '--weapon-finish-match' in argv:
                match_id = argv[argv.index('--weapon-finish-match') + 1]
                from player_profile import shared_light_finish

                finish = (shared_light_finish(json.loads(argv[argv.index('--weapon-loadout') + 1]))
                          if '--weapon-loadout' in argv else None)
                threading.Thread(target=self._poll_weapon_finishes,
                                 args=(stop_finishes, artifacts, match_id, self.watch_id, finish, self.public_round),
                                 name='match-weapon-finishes', daemon=True).start()
            if self.retail_session is not None:
                if '--prepared' not in argv:
                    raise CommunityError('Retail home requires the verified preparation contract.')
                retire = Path(argv[argv.index('--prepared') + 1]).parent
                self.run = staged_session(self.workspace, retire, package=self.package)
                try:
                    outcome = self.retail_session.join(argv[4:], artifacts)
                    with self.lock:
                        self.status = 'failed' if self.failure_reason else outcome
                        # Travel reports stopped for both a requested return and a lost menu process.
                        if self.status == 'stopped' and self.scoreboard_return and not self.retail_session.stopped.is_set():
                            self.status = 'finished'
                except (CommunityError, OSError, ValueError, RuntimeError) as error:
                    with self.lock:
                        self.status, self.error = 'failed', str(error)
                try:
                    self._release_watch()
                except (CommunityError, OSError, ValueError) as error:
                    with self.lock:
                        self.error = 'Spectator admission release will be retried: ' + str(error)
                return
            recovered_cancellation = False
            try:
                result = self.owner.run_owned_job(argv, self.package, env, owner,
                                                  budget=None, cancellation_path=artifacts / 'stop.json')
            except PermissionError as exc:
                with self.lock:
                    if not self.cancellation_written:
                        raise
                result = _cancelled_job_receipt(exc, argv, artifacts)
                if result is None:
                    raise
                recovered_cancellation = True
            empty = empty_client_job(result)
            cancelled = result.get('status') == 'cancelled_by_owner_request'
            if empty:
                if '--prepared' in argv:
                    retire = Path(argv[argv.index('--prepared') + 1]).parent
                else:
                    log = artifacts / 'owner/stdout.log'
                    if log.is_file() and log.stat().st_size <= 1048576:
                        retire = logged_stage(log.read_text(errors='replace').splitlines())
            with self.lock:
                if not empty:
                    self.status, self.error = 'quarantined', 'Client process cleanup could not be confirmed.'
                elif self.failure_reason is not None:
                    self.status, self.error = 'failed', self.failure_reason
                elif self.stop_requested and (recovered_cancellation or (cancelled and not self.scoreboard_return)):
                    self.status = 'stopped'
                else:
                    # FIX(results-return-notice) #1124: a return request is not evidence of a clean exit.
                    # Depends on: owned_native_session cancelling with 130 and the native receipt for this run.
                    # A launcher that failed between the supervisor poll and cancellation keeps its exit code.
                    auto_close = (self.scoreboard_return and self.cancellation_written and cancelled
                                  and result.get('exit_code') in (None, 0, 130))
                    run = self.run if auto_close else self._session(artifacts)
                    record_path = run / 'execution/execution.json' if run else None
                    record = json.loads(record_path.read_text()) if record_path and record_path.is_file() else {}
                    # Cancelling the whole Job can leave the native receipt at running. A recorded
                    # terminal exit won the race and must still be checked, even after the results.
                    if auto_close and (not record or record.get('status') == 'running'):
                        self.status = 'finished'
                    elif ((auto_close or result['status'] == 'terminal' and result.get('exit_code') == 0)
                          and record.get('status') == 'terminal' and record.get('exit_code') == 0):
                        self.scoreboard_return = False
                        self.status = 'finished'
                    else:
                        self.status, self.error = 'failed', self.startup_failure or 'The game client did not close normally.'
        except Exception as exc:
            with self.lock:
                self.status, self.error = 'quarantined', 'Client ownership or cleanup failed: ' + repr(exc)
        finally:
            stop_finishes.set()
            with self.lock:
                if self.current_artifacts == artifacts:
                    self.vehicle_actions = None
            self._retire_payload(retire)
        # A native Job with unknown cleanup keeps its watcher grant and ownership.
        try:
            self._release_watch()
        except Exception as exc:
            with self.lock:
                self.error = 'Spectator admission release will be retried: ' + str(exc)

    def snapshot(self):
        with self.lock:
            if self.status in ('starting','playing') and self.current_artifacts is not None:
                run = self._session(self.current_artifacts)
                event_file = run / 'events.txt' if run else None
                if event_file and event_file.is_file():
                    if event_file.stat().st_size > 1048576:
                        raise CommunityError('Client evidence exceeded its bound.')
                    lines = event_file.read_text(errors='replace').splitlines()
                    phase = runtime_phase(lines, role='player' if self.role == 'public' else self.role,
                                          match_id=self.match_id, watch_id=self.watch_id)
                    if phase is not None: self.startup_phase = phase
                    if runtime_failure(lines):
                        self.failure_reason = self.error = 'The game client runtime reported an error.'
                        self.status = 'stopping'
                    elif self.role == 'player' and 'POST_MATCH_RETURN_READY' in lines:
                        self.scoreboard_return = self.stop_requested = True
                        self.status = 'stopping'
                    elif (self.status == 'playing' and self.role == 'player'
                          and getattr(self.lobby, 'reconnect_requires_new_game', False)
                          and 'POST_MATCH_SCOREBOARD_VISIBLE' not in lines
                          and next((line for line in reversed(lines) if line in
                                    ('REMOTE_PAWN_READY|role=client', 'RECONNECTING_TO_FIXED_SERVER')), None)
                          == 'RECONNECTING_TO_FIXED_SERVER'):
                        self.failure_reason = self.error = 'Disconnected from the match. Use Join game to reconnect.'
                        self.status = 'stopping'
                    elif self.role == 'public' and self._public_connection_expired(lines, phase):
                        self.failure_reason = self.error = 'Could not connect to the public lobby. Select Play Now to try again.'
                        self.status = 'stopping'
                    elif self.status == 'starting' and phase == 'playing':
                        self.status = 'playing'
                        self.startup_phase = 'playing'
                elif self.status == 'playing':
                    raise CommunityError('Game client status evidence is unavailable.')
            if self.status == 'stopping' and self.current_artifacts is not None and not self.cancellation_written:
                self._request_cancel()
            preparation=self.preparation_snapshot()
            progress=PHASES.get(self.startup_phase) if self.status=='starting' else None
            if self.status == 'starting' and self.startup_phase == 'verifying_game':
                progress = self.archive_caption or progress
            if self.scoreboard_return and not self.error:
                if self.status == 'stopping':
                    progress = ('Match ended. Returning to the lobby.' if self.retail_session is not None else
                                'Match ended. The Starter is closing TRIBES 3 to return you to the lobby.')
                elif self.status == 'finished':
                    progress = ('Match ended. Back in the lobby.' if self.retail_session is not None else
                                'Match ended. The Starter closed TRIBES 3 automatically. Back in the lobby.')
            if self.status=='starting' and self.startup_phase=='preparing_client' and preparation['status']=='preparing':
                progress=preparation['progress']
            if self.status=='starting' and self.startup_phase=='checking_maps':
                progress=self.map_sync.status or 'Checking map files…'
            if self.status == 'stopping' and not self.error:
                progress = self._round_close_notice() or progress
            elif self.status == 'starting' and self.joining_next_round and not self.error:
                # A fast close can fit between two desktop polls. Keep the actual loading step visible too.
                transition = ('Joining the next round.' if self.retail_session is not None else
                              'Restarting TRIBES 3 for the next round.')
                progress = f'{transition} {progress}' if progress else transition
            elif self.status=='starting' and self.join_notice and self.startup_phase in ('checking_maps','preparing_client'):
                progress=' '.join(filter(None, (self.join_notice, progress)))
            return {'status':self.status, 'error':self.error, 'run':str(self.run) if self.run else None,
                    'role':self.role, 'watchId':self.watch_id, 'matchId':self.match_id,
                    'progress':progress,
                    'preparation':preparation}

    def _public_connection_expired(self, lines, phase):
        if phase == 'playing':
            self.public_connect_deadline = None
        elif JOIN_REQUEST in lines:
            now = time.monotonic()
            if self.public_connect_deadline is None:
                self.public_connect_deadline = now + PUBLIC_CONNECT_SECONDS
            return now >= self.public_connect_deadline
        return False

    def preparation_snapshot(self):
        with self.lock:
            progress=None
            if self.preparation_status=='preparing' and self.preparation_artifacts:
                log=self.preparation_artifacts/'owner/stdout.log'
                if log.is_file():
                    if log.stat().st_size>1048576:raise CommunityError('Preparation output exceeded its bound.')
                    lines=log.read_text(errors='replace').splitlines()
                    phase = observed_phase(lines)
                    progress = PHASES.get(phase)
                    if phase == 'verifying_game':
                        progress = archive_caption(lines) or progress
                    for line in reversed(lines):
                        match=re.fullmatch(r'CLIENT_PREPARATION_PROGRESS\|([0-9]{1,5})/([0-9]{1,5})',line)
                        if match:
                            done,total=map(int,match.groups())
                            if 0<=done<=total<=MAX_PREPARED_IDENTITIES and total>0:
                                progress=f'Preparing game files: {done:,} / {total:,} files…'
                                break
            return {'status':self.preparation_status,'error':self.preparation_error,
                    'progress':progress or ('Game files ready.' if self.preparation_status=='ready' else 'Preparing game files in the background…')}

    def stop(self):
        with self.lock:
            self._cancel_preparation()
            self._stop_current_game()

    def stop_replaced_match(self, match_id):
        """Close only the owned player session named by the lobby restart."""
        with self.lock:
            if not match_id or self.match_id != match_id or self.role != 'player':
                return False
            return self._stop_current_game()

    def _stop_current_game(self):
        if self.status not in ('starting', 'playing', 'stopping'):
            return False
        self.stop_requested = True
        self.status = 'stopping'
        if self.current_artifacts is not None and not self.cancellation_written:
            self._request_cancel()
        return True

    def stop_useless_preparation(self, watch):
        """Stop preparing a match that can't be joined any more; the join itself reports watch.ended."""
        with self.lock:
            if not watch.done.is_set() and self.status == 'starting' and self.preparation_status == 'preparing':
                self._cancel_preparation()

    def _cancel_preparation(self):
        self.preparation_stop_requested=True
        if self.preparation_status == 'ready' and self.preparation_descriptor:
            run = Path(self.preparation_descriptor['path']).parent
            self.preparation_descriptor = None
            self.preparation_status = 'stopped'
            threading.Thread(target=self._retire_payload, args=(run,), name='client-storage-cleanup', daemon=False).start()
        if self.preparation_status=='preparing' and self.preparation_artifacts:
            path=self.preparation_artifacts/'stop.json'
            temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
            temporary.write_text(json.dumps({'cancel':True,'reason':'Client preparation cancelled.'}))
            os.replace(temporary,path)

    # FIX(public-round-notice) #1144: the old session closes automatically, the successor can be stopped manually.
    # Depends on: DirectGame passing the round change event as the successor's cancellation handle.
    def _round_close_notice(self):
        if (self.role == 'public' and self.status == 'stopping' and self.round_change is not None
                and self.round_change is not self.public_cancel and not self.round_change.is_set()):
            return ('Round ended. Returning to the menu for the next round.' if self.retail_session is not None else
                    'Round ended. The Starter is closing TRIBES 3 to start the next round.')
        return None

    def _request_cancel(self):
        path = self.current_artifacts / 'stop.json'
        temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            reason = ('Returning to the lobby after the results screen.' if self.scoreboard_return else
                      'Player stopped the owned game session.')
            reason = self.failure_reason or self._round_close_notice() or reason
            temporary.write_text(json.dumps({'cancel':True,'reason':reason}))
            os.replace(temporary, path)
            self.cancellation_written = True
        except OSError as exc:
            try: temporary.unlink(missing_ok=True)
            except OSError: pass
            raise CommunityError('The game could not yet be stopped; cleanup will be retried.') from exc

    def wait(self, timeout):
        with self.lock:
            thread = self.thread
        if thread:
            thread.join(timeout)
        return self.snapshot()
