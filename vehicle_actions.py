"""Direct station input from one owned player run. No credentials enter game files."""
from contextlib import closing
import os
import re
import stat
import threading
import time


_EVENT = re.compile(rb'VEHICLE_ACTION\|(grav_cycle|assault_tank|scout_flier|board|exit|fire)\|(0|[1-9][0-9]{0,7})\r?')
_BOUND = re.compile(rb'VEHICLE_BOUND\|([1-9][0-9]{0,7})\r?')
_LIMIT = 1048576  # same bound as CommunityGame and the game adapter


def valid_id(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{32}', value) is not None


def valid_action(action, instance):
    return type(instance) is int and (
        (action in ('board', 'exit', 'bound', 'fire') and 1 <= instance <= 99999999)
        or (action in ('grav_cycle', 'assault_tank', 'scout_flier') and instance == 0))


def lobby_station_vehicles(room):
    from community_transport import CAPTURE_THE_FLAG
    # The host exposes this choice only when the selected map has usable
    # station and pad pairs. Never carry it into a saved rule set.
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


def _fire_focused(run):
    if os.name != 'nt':
        return True
    # Inspect only the stage's owned foreground process. The game supplies
    # the key event, including on platforms without Windows focus APIs.
    from direct_client import OwnedGameFocus
    with closing(OwnedGameFocus(run)) as focus:
        return focus.focused()


class VehicleActions:
    """Read complete records once. Disconnect drops outstanding commands until a fresh ready marker."""

    def __init__(self, run, send):
        self.run, self.send = run, send
        self.identity = None
        self.offset = 0
        self.partial = b''
        self.ready = False
        self.bound = 0
        self.last_poll = time.monotonic()
        self.shot = None
        self.partial_deadline = 0
        # A retained stage can have a previous game's events, including a partial line.
        if not self._read().endswith(b'\n') and self.offset:
            self.partial = b'!'

    def _read(self):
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

    def _fire(self, active, instance, deadline):
        try:
            if (self.bound == instance and time.monotonic() <= deadline and _fire_focused(self.run)
                    and active() and self.bound == instance and time.monotonic() <= deadline):
                self.send('fire', instance)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError):
            # A lost shot, unavailable focus or closed session cannot interrupt an exit.
            return

    def poll(self, active):
        # A slow HTTP request or a suspended launcher must not replay old
        # fire events. The previous read bounds the age of new complete lines.
        deadline = self.last_poll + .5
        self.last_poll = time.monotonic()
        data = self._read()
        if not data:
            return True
        records = (self.partial + data).split(b'\n')
        first_deadline = self.partial_deadline if self.partial else deadline
        self.partial = records.pop()
        self.partial_deadline = deadline if records else first_deadline
        pending = []
        shot = None
        for index, line in enumerate(records):
            marker = line.removesuffix(b'\r')
            if marker in (b'RECONNECTING_TO_FIXED_SERVER', b'JOIN_REQUESTED', b'RUNTIME_LOADED|client'):
                self.ready = False
                shot, self.bound = None, 0
                pending.clear()
            elif marker in (b'POST_MATCH_SCOREBOARD_VISIBLE', b'POST_MATCH_RETURN_READY'):
                self.bound = 0
                return False
            elif marker == b'REMOTE_PAWN_READY|role=client':
                self.ready = True
            elif self.ready and (bound := _BOUND.fullmatch(line)):
                self.bound = int(bound[1])
                pending.append(('bound', self.bound))
            elif self.ready and (event := _EVENT.fullmatch(line)):
                action, instance = event[1].decode('ascii'), int(event[2])
                if valid_action(action, instance):
                    if action == 'fire':
                        if instance == self.bound:
                            shot = instance
                            expires = deadline if index else first_deadline
                    else:
                        shot, self.bound = None, 0
                        pending.append((action, instance))
        for action, instance in pending:
            if not active() or self.send(action, instance) is False:
                return False
        # Always send seat actions first. One in-flight shot, no queue, no
        # retry. A slow fire response must never hold up the next seat poll.
        if shot and shot == self.bound and not (self.shot and self.shot.is_alive()):
            self.shot = threading.Thread(target=self._fire, args=(active, shot, expires),
                                         name='match-vehicle-fire', daemon=True)
            try:
                self.shot.start()
            except (OSError, RuntimeError):
                # Keep handling seat actions if the OS cannot start a fire worker.
                self.shot = None
        return True

    def watch(self, stop, active):
        while not stop.wait(.1):
            try:
                if active() and not self.poll(active):
                    return
            except (OSError, ValueError, RuntimeError):
                # Never follow another run or print the event contents or admission.
                return
