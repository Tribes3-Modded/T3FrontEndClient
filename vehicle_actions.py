"""Direct station input from one owned player run. No credentials enter game files."""
from contextlib import closing
import logging
import os
import re
import stat
import threading
import time


_EVENT = re.compile(rb'VEHICLE_ACTION\|(grav_cycle|assault_tank|scout_flier|board|exit|fire|stop|seat_driver|seat_passenger)'
                    rb'\|(0|[1-9][0-9]{0,7})\r?')
# FIX(vehicle-seat-switch) backend #1450: a seated player's request for the other seat of the same vehicle (F1 the
# driver's, F2 the passenger's). It keeps the ride and the seat: a refused request changes nothing, so the gun keeps
# working. The next confirmation of the seat goes at once, so a new seat binds without waiting for a renewal.
# Depends on: vehicle_client.lua sending it only from a confirmed seat; the host relay taking both words with the
# vehicle's id (backend host_vehicle_actions.py); the host binding the new seat on that confirmation.
SEAT_WORDS = ('seat_driver', 'seat_passenger')
_BOUND = re.compile(rb'VEHICLE_BOUND\|([1-9][0-9]{0,7})\r?')
# FIX(vehicle-fire-state) backend #926
# Depends on: vehicle_client.lua reporting local state separately from actual fire commands.
_FIRE_STATE = re.compile(rb'VEHICLE_FIRE_STATE\|(controls|leaving|no_weapon|no_mounts|no_hull|destroyed|'
                         rb'paused|camera|input_error|release|armed|sent)\r?')
_LIMIT = 1048576  # same bound as CommunityGame and the game adapter
# FIX(vehicle-fire-spacing) backend #926: fire requests leave at least this far apart. The game asks for a press no
# sooner than 0.15 s after its last 'fire', but the reader takes one batch of lines every 0.1 s, which can bring two
# presses 0.1 s together; the host's relay refuses a press less than 0.1 s after the last one it took.
# Depends on: vehicle_client.lua's GAP (0.15 s); the host relay's FIRE_INTERVAL (0.1 s).
_FIRE_GAP = .15


def _pause(seconds):
    threading.Event().wait(seconds)


# FIX(vehicle-seat-renewal-once) #856 [MUST STAY ACTIVE]: one request per confirmation. Confirmations of the same seat
# within one read are one request; a seat the host has confirmed is renewed at most every RENEW_SECONDS, one it has not
# (a refused or unanswered request) is asked again at most every RETRY_SECONDS. A confirmation that comes too soon is
# kept and goes out once it is due, even with no new line. The first confirmation of a seat, exits and orders go at once.
# So no burst of lines can use up the host's seat budget (60 a minute per player) and leave a ride unconfirmed.
# Depends on: vehicle_client.lua confirming every 5 s (vehicle-seat-confirm); the host's 15 s binding deadline, its
# 0.25 s seat interval and its per-player seat budget.
RENEW_SECONDS = 5
RETRY_SECONDS = 1

# FIX(vehicle-exit-retry) #862: only a fresh heartbeat for the same ride can repeat an unanswered exit.
# Depends on: the Direct sender returning None on uncertainty, False on session loss and True on acceptance.
EXIT_RETRIES = 3
EXIT_NOTICE = 'vehicle-exit-notice.txt'


def valid_id(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{32}', value) is not None


def valid_action(action, instance):
    return type(instance) is int and (
        (action in ('board', 'exit', 'bound', 'fire', 'stop', *SEAT_WORDS) and 1 <= instance <= 99999999)
        or (action in ('grav_cycle', 'assault_tank', 'scout_flier') and instance == 0))


def lobby_station_vehicles(room):
    from community_transport import CAPTURE_THE_FLAG
    # The host exposes this choice only when the selected map has usable
    # station and pad pairs. A rule set file never carries it.
    if room and room.get('matchMode', CAPTURE_THE_FLAG) == CAPTURE_THE_FLAG:
        value = room.get('stationVehicles')
        if type(value) is bool:
            return value
    return None


class StationToggle:
    """Map-specific lobby option. Only the host can advertise or confirm it."""

    def __init__(self, app, parent, checkbox, is_leader):
        from tkinter import BooleanVar
        self.app = app
        self.is_leader = is_leader
        self.enabled = BooleanVar(parent, value=False)
        self.widget = checkbox(parent, 2, 'Enable vehicle stations', self.enabled, self.change)
        self.widget.grid_remove()

    def render(self, room, editable):
        vehicles = lobby_station_vehicles(room)
        self.enabled.set(vehicles is True)
        if vehicles is None:
            self.widget.grid_remove()
        else:
            self.widget.grid()
            enabled = editable and self.app.pending_mode_change is None
            self.widget.configure(state='normal' if enabled else 'disabled')

    def change(self):
        app = self.app
        if (app.controls_busy or app.pending_map is not None or app.pending_mode_change is not None
                or not self.is_leader(app.room) or lobby_station_vehicles(app.room) is None):
            return
        app.call_action('rules', stationVehicles=self.enabled.get())

    def check_selection(self, selected):
        # A background poll may have changed the selected map while this click was queued.
        from community_transport import CommunityError
        room = self.app.room
        if (not self.is_leader(room) or room['code'] != selected['code'] or room['map'] != selected['map']
                or lobby_station_vehicles(room) is None):
            raise CommunityError('Check the selected map before changing vehicle stations.')


def _fire_focused(run, retail_session=None):
    if os.name != 'nt':
        return True
    # Inspect only the stage's owned foreground process. The game supplies
    # the key event, including on platforms without Windows focus APIs.
    from direct_client import OwnedGameFocus
    # FIX(vehicle-retail-focus) backend #926
    # Depends on: OwnedGameFocus resolving the travelling game's original owner.
    with closing(OwnedGameFocus(run, retail_session=retail_session)) as focus:
        return focus.focused()


class VehicleActions:
    """Read complete records once. Disconnect drops outstanding commands until a fresh ready marker."""

    def __init__(self, run, send, *, retail_session=None):
        self.run, self.send = run, send
        self.retail_session = retail_session
        self.identity = None
        self.offset = 0
        self.partial = b''
        self.ready = False
        self.bound = 0
        self.ride = 0
        self.confirmed = 0
        self.last_poll = time.monotonic()
        self.shot = None
        # FIX(grav-cycle-gun) backend #926: the latest release waiting for the press in flight (one, never a queue).
        # Depends on: _drain() running after every fire worker (_fire_then_drain).
        self.release = None
        self.releasing = False
        self.fired = float('-inf')
        self.lock = threading.Lock()
        self.renewal = None
        self.renewal_accepted = None
        # vehicle-seat-renewal-once: the last seat confirmation sent (instance, time) and one waiting to be due.
        self.bound_sent = None
        self.owed = None
        self.fire_outcomes = set()
        self.partial_deadline = 0
        self._cancel_exit()
        # A retained stage can have a previous game's events, including a partial line.
        if not self._read().endswith(b'\n') and self.offset:
            self.partial = b'!'

    def _read(self):
        # FIX(vehicle-event-reader) #258
        # Depends on: checking file identity on every attempt and keeping poll's original shot deadline.
        for attempt in range(4):
            try:
                return self._read_once()
            except OSError as exc:
                if attempt == 3 or getattr(exc, 'winerror', None) not in (32, 33):
                    raise
                time.sleep(.005)

    def _read_once(self):
        path = self.run / 'events.txt'
        try:
            info = path.lstat()
        except FileNotFoundError:
            if self.identity is None:
                return b''
            raise
        if not stat.S_ISREG(info.st_mode) or path.resolve(strict=True) != path:
            raise ValueError('Invalid vehicle event source.')
        with path.open('rb') as stream:
            meta = os.fstat(stream.fileno())
            key = meta.st_dev, meta.st_ino
            if (not stat.S_ISREG(meta.st_mode) or not self.offset <= meta.st_size <= _LIMIT
                    or self.identity is not None and self.identity != key):
                raise ValueError('Vehicle event source changed.')
            self.identity = key
            stream.seek(self.offset)
            data = stream.read(meta.st_size-self.offset)
        self.offset += len(data)
        return data

    def _outcome(self, code):
        # Only closed codes, once per run. No event text, IDs or credentials.
        if code not in self.fire_outcomes:
            self.fire_outcomes.add(code)
            logging.getLogger(__name__).warning('VEHICLE_FIRE|%s', code)

    # FIX(vehicle-fire-ride) #258
    # Depends on: poll advancing the ride on every binding change, including
    # reconnects and exits, while preserving it for same-seat heartbeats.
    def _fire(self, active, instance, deadline, ride=None):
        if ride is None:
            ride = self.ride
        try:
            if self.bound != instance or self.ride != ride:
                return self._outcome('unbound')
            if not active():
                return self._outcome('inactive')
            if time.monotonic() > deadline:
                return self._outcome('expired')
            if not _fire_focused(self.run, retail_session=self.retail_session):
                return self._outcome('unfocused')
            if not active():
                return self._outcome('inactive')
            if self.bound != instance or self.ride != ride:
                return self._outcome('unbound')
            if time.monotonic() > deadline:
                return self._outcome('expired')
            # vehicle-fire-spacing, T3FrontEndClient#893: a timed wait may end a little early, so it waits again
            # until the whole gap has passed. A clock that hasn't moved since the last wait ends it.
            last = None
            while (wait := self.fired + _FIRE_GAP - time.monotonic()) > 0 and wait != last:
                last = wait
                _pause(min(wait, _FIRE_GAP))
                if self.bound != instance or self.ride != ride:
                    return self._outcome('unbound')
            # FIX(vehicle-fire-deadline) #973: a late wake must not consume the next request's gap.
            # Depends on: poll keeping the original deadline on the same monotonic clock as fired.
            now = time.monotonic()
            if now > deadline:
                return self._outcome('expired')
            self.fired = now
            accepted = self.send('fire', instance)
            self._outcome('accepted' if accepted is True else 'unconfirmed')
        except (ImportError, AttributeError, OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError):
            # A lost shot, unavailable focus or closed session cannot interrupt an exit.
            self._outcome('worker_error')

    # FIX(grav-cycle-gun) backend #926: a release of the Grav Cycle's trigger always follows the press it ends. It goes
    # after the press in flight, never dropped as busy; a newer release replaces one still waiting. It needs no focus and
    # has no deadline: the host lets go by itself anyway.
    # Depends on: the Direct sender sending 'stop' on the fire route; only the reader changing the binding and the ride.
    def _letgo(self, active, instance, ride):
        try:
            if self.bound != instance or self.ride != ride:
                return self._outcome('unbound')
            if not active():
                return self._outcome('inactive')
            accepted = self.send('stop', instance)
            self._outcome('released' if accepted is True else 'release_unconfirmed')
        except (ImportError, AttributeError, OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError):
            self._outcome('worker_error')

    def _drain(self):
        while True:
            with self.lock:
                waiting, self.release = self.release, None
                if waiting is None:
                    self.releasing = False
                    return
            self._letgo(*waiting)

    def _fire_then_drain(self, *args):
        try:
            self._fire(*args)
        finally:
            self._drain()

    def _release(self, active, instance):
        if instance != self.bound:
            return self._outcome('unbound')
        with self.lock:
            self.release = (active, instance, self.ride)
            if self.releasing:
                return
            self.releasing = True
        worker = threading.Thread(target=self._drain, name='match-vehicle-release', daemon=True)
        try:
            worker.start()
            self.shot = worker
        except (OSError, RuntimeError):
            with self.lock:
                self.release, self.releasing = None, False
            self._outcome('worker_unavailable')

    # FIX(vehicle-fire-during-renewal) backend #926
    # Depends on: the Direct sender's separate fire sequence and the host
    # checking the current grant, occupied seat and live pawn on every shot.
    def _renew(self, active, instance):
        # Only the reader changes the binding. A late response can revoke a
        # confirmation but must never restore it after a reconnect or exit.
        try:
            if not active():
                self.renewal_accepted = False
            elif self.bound != instance or self.confirmed != instance:
                self.renewal_accepted = None
            else:
                self.renewal_accepted = self.send('bound', instance)
        except (OSError, ValueError, RuntimeError):
            self.renewal_accepted = False
            self._outcome('relay_stopped')

    def _finish_renewal(self, *, wait=False):
        if self.renewal is None or (not wait and self.renewal.is_alive()):
            return True
        self.renewal.join()
        self.renewal = None
        if self.renewal_accepted is not True:
            self.confirmed = 0
        return self.renewal_accepted is not False

    def _too_soon(self, instance, now):
        # Only a renewal of the seat last sent is spaced; the parser forgets that seat on any change of ride or seat.
        last = self.bound_sent
        if last is None or last[0] != instance or instance != self.bound:
            return False
        return 0 <= now - last[1] < (RENEW_SECONDS if self.confirmed == instance else RETRY_SECONDS)

    def _space(self, pending):
        # vehicle-seat-renewal-once: one request per due confirmation; exits, orders and seat changes unchanged.
        now = time.monotonic()
        kept = []
        for item in pending:
            if kept and kept[-1] == item:
                continue  # the same seat again in this read
            if item[0] == 'bound' and self._too_soon(item[1], now):
                self.owed = item[1]
                continue
            kept.append(item)
        if kept:
            self.owed = None
        elif self.owed is not None and (self.owed != self.bound or not self._too_soon(self.owed, now)):
            kept = [('bound', self.owed)] if self.owed == self.bound else []
            self.owed = None
        return kept

    def _sending(self, instance):
        self.bound_sent = instance, time.monotonic()

    def poll(self, active):
        # A slow HTTP request or a suspended launcher must not replay old
        # fire events. The previous read bounds the age of new complete lines.
        deadline = self.last_poll + .5
        self.last_poll = time.monotonic()
        data = self._read()
        if not data and (self.owed is None or self._too_soon(self.owed, time.monotonic())):
            return self._finish_renewal()
        records = []
        first_deadline = self.partial_deadline if self.partial else deadline
        if data:
            records = (self.partial + data).split(b'\n')
            self.partial = records.pop()
            self.partial_deadline = deadline if records else first_deadline
        pending = []
        # The reader sees the entire batch before any requests are sent. Only its last surviving press
        # may arm a retry. A heartbeat from this same read cannot retry that press.
        press = heartbeat = None
        shot = stop = None
        for index, line in enumerate(records):
            marker = line.removesuffix(b'\r')
            if marker in (b'RECONNECTING_TO_FIXED_SERVER', b'JOIN_REQUESTED', b'RUNTIME_LOADED|client'):
                self.ride += 1
                self.ready = False
                self.confirmed = 0
                shot, stop, self.bound = None, None, 0
                self.bound_sent = self.owed = None
                pending.clear()
                press = None
                self._cancel_exit()
            elif marker == b'VEHICLE_EXIT_ENDED':
                press = None
                self._cancel_exit()
            elif marker in (b'POST_MATCH_SCOREBOARD_VISIBLE', b'POST_MATCH_RETURN_READY'):
                self._cancel_exit()
                self.bound = self.confirmed = 0
                self.bound_sent = self.owed = None
                return False
            elif marker == b'REMOTE_PAWN_READY|role=client':
                self.ready = True
            elif self.ready and (bound := _BOUND.fullmatch(line)):
                instance = int(bound[1])
                if instance != self.bound:
                    self.ride += 1
                    self.bound = instance
                    shot = stop = None
                    self.bound_sent = self.owed = None
                if press is not None and press != instance:
                    press = None
                if self.exit_instance is not None:
                    if self.exit_instance != instance:
                        self._cancel_exit()
                    elif self.exit_tries:
                        heartbeat = deadline if index else first_deadline
                pending.append(('bound', self.bound))
            elif self.ready and (state := _FIRE_STATE.fullmatch(line)):
                # Only retain the allowlisted state. It never binds a seat or sends input.
                self._outcome('local_' + state[1].decode('ascii'))
            elif event := _EVENT.fullmatch(line):
                action, instance = event[1].decode('ascii'), int(event[2])
                if valid_action(action, instance):
                    if not self.ready:
                        if action in ('fire', 'stop'):
                            self._outcome('not_ready')
                        continue
                    if action in SEAT_WORDS:
                        # vehicle-seat-switch: only for the seat this run holds; the next confirmation is not spaced.
                        if instance == self.bound:
                            self.confirmed = 0
                            self.bound_sent = self.owed = None
                            pending.append((action, instance))
                    elif action in ('fire', 'stop'):
                        if instance != self.bound:
                            self._outcome('unbound')
                        elif action == 'fire':
                            # A press after a release in the same poll: the trigger is held again.
                            shot, stop = instance, None
                            expires = deadline if index else first_deadline
                        else:
                            stop = instance
                    else:
                        self.ride += 1
                        shot, stop, self.bound = None, None, 0
                        self.bound_sent = self.owed = None
                        self._cancel_exit()
                        press = instance if action == 'exit' else None
                        pending.append((action, instance))
        pending = self._space(pending)
        # vehicle-seat-switch: the host keeps only a player's newest action, so the last seat word of a read goes after
        # its confirmations; a board, an exit or an order in the same read wins.
        seats = [item for item in pending if item[0] in SEAT_WORDS]
        if seats:
            pending = [item for item in pending if item[0] not in SEAT_WORDS]
            if all(item[0] == 'bound' for item in pending):
                pending.append(seats[-1])
        # Serialize seat changes. Keep the original trigger deadline even
        # when a new binding has to wait for a prior renewal.
        retry = heartbeat is not None and self.exit_tries > 0
        same_seat = not retry and bool(pending) and all(item == ('bound', self.confirmed) for item in pending)
        if not self._finish_renewal(wait=bool(pending) and not same_seat):
            return False
        # FIX(vehicle-fire-renewal) backend #926
        # Depends on: separate shot and seat sequences and the host rechecking
        # the active grant, bound instance and live possession for every shot.
        # Do not spend a fresh shot's half-second budget waiting for an HTTP
        # renewal of the same seat. Initial binds and seat changes still go first.
        renewing = same_seat and self.confirmed != 0
        if renewing:
            if shot:
                self._dispatch(active, shot, expires)
            if stop:
                self._release(active, stop)
            # A refresh still in flight covers a duplicate heartbeat.
            if self.renewal is not None:
                return True
            # The next click may arrive *after* this poll, during the HTTP
            # request. Keep polling the owned file at the usual cadence.
            if not active():
                return False
            self.renewal_accepted = False
            self._sending(self.confirmed)
            self.renewal = threading.Thread(target=self._renew, args=(active, self.confirmed),
                                            name='match-vehicle-renewal', daemon=True)
            try:
                self.renewal.start()
                return True
            except (OSError, RuntimeError):
                self.renewal = None  # Fall back to the ordered seat path.
        # Judge the heartbeat before waiting for the renewal response. Keep the exit last so
        # the host's newest-action slot contains the exit, not a renewal that overwrote it.
        retry = retry and not self.partial and time.monotonic() <= heartbeat
        unanswered = None
        for action, instance in pending:
            if not active():
                return False
            if action == 'bound':
                self._sending(instance)
            accepted = self.send(action, instance)
            self.confirmed = instance if action == 'bound' and accepted is True else 0
            if accepted is False:
                return False
            if action == 'exit':
                unanswered = instance if accepted is None else None
        if press is not None and press == unanswered:
            self.exit_instance, self.exit_tries = press, EXIT_RETRIES
        elif retry and not self._repeat_exit(active):
            return False
        if shot and not renewing:
            self._dispatch(active, shot, expires)
        if stop and not renewing:
            self._release(active, stop)
        return True

    def _dispatch(self, active, shot, expires):
        # One in-flight shot, no queue or retry. Never delay an exit.
        if shot != self.bound:
            return self._outcome('unbound')
        if self.shot and self.shot.is_alive():
            return self._outcome('busy')
        with self.lock:
            if self.releasing:
                return self._outcome('busy')
            self.releasing = True
        self.shot = threading.Thread(target=self._fire_then_drain, args=(active, shot, expires, self.ride),
                                     name='match-vehicle-fire', daemon=True)
        try:
            self.shot.start()
        except (OSError, RuntimeError):
            # Keep handling seat actions if the OS cannot start a fire worker.
            self.shot = None
            with self.lock:
                self.releasing = False
            self._outcome('worker_unavailable')

    def _cancel_exit(self):
        self.exit_instance, self.exit_tries = None, 0
        try:
            (self.run / EXIT_NOTICE).unlink(missing_ok=True)
        except OSError:
            pass

    def _repeat_exit(self, active):
        # Peek at complete events appended while the confirmation was in flight. The next
        # poll still owns them. A new press, reboard or lost ride supersedes this retry.
        offset = self.offset
        try:
            extra = self._read()
        finally:
            self.offset = offset
        if extra and not extra.endswith(b'\n'):
            return True
        for line in extra.split(b'\n'):
            if line.removesuffix(b'\r') in (b'RECONNECTING_TO_FIXED_SERVER', b'JOIN_REQUESTED', b'RUNTIME_LOADED|client',
                                           b'POST_MATCH_SCOREBOARD_VISIBLE', b'POST_MATCH_RETURN_READY', b'VEHICLE_EXIT_ENDED'):
                return True
            if (bound := _BOUND.fullmatch(line)) and int(bound[1]) != self.exit_instance:
                return True
            if (event := _EVENT.fullmatch(line)) and event[1] not in (b'fire', b'stop'):
                return True
        if not active():
            return False
        accepted = self.send('exit', self.exit_instance)
        if accepted is not None:
            self._cancel_exit()
            return accepted is not False
        self.exit_tries -= 1
        if not self.exit_tries:
            logging.getLogger(__name__).warning('VEHICLE_EXIT_UNANSWERED')
            # FIX(vehicle-exit-notice) #862: replace a complete LF record in this run only.
            # Depends on: vehicle_client.lua reading the notice only while seated after a press.
            import tempfile
            tmp = None
            try:
                with tempfile.NamedTemporaryFile(dir=self.run, delete=False) as f:
                    tmp = f.name
                    f.write(f'unanswered {self.exit_instance}\n'.encode('ascii'))
                os.replace(tmp, self.run / EXIT_NOTICE)
            except OSError:
                if tmp:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
        return True

    def watch(self, stop, active):
        try:
            while not stop.wait(.1):
                if active() and not self.poll(active):
                    return
        except (OSError, ValueError, RuntimeError):
            # Never follow another run or print the event contents or admission.
            self._outcome('relay_stopped')
        finally:
            self._cancel_exit()
            # FIX(vehicle-event-reader) #258
            # Depends on: the fire worker checking its ride again after the foreground check.
            self.ride += 1
            self.bound = self.confirmed = 0
            self.ready = False
