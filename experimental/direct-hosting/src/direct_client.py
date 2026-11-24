"""Separate direct-host Starter entry with local per-device credentials."""
from collections import deque
from contextlib import closing, contextmanager
import ctypes as C
from ctypes import wintypes as W
import hashlib
import http.client
import json
import logging
import os
import pathlib
import queue
import re
import secrets
import socket
import threading
import time
from direct_network import (DIRECTORY_GUEST_LIMIT, DIRECTORY_GUEST_OFFSET, ENDPOINT_FIELDS, ENROLL_ROUTE, GROUP_FILE, MATCH_SLOT_LIMIT, MATCH_UDP_BASES,
                            MAX_DEVICES, TOKEN, UdpClient, UDP_GRANT_HEADER, UDP_GRANT_RELATIVE,
                            VoiceFrames, VOICE_AUDIO, VOICE_FRAME_BYTES, VOICE_KEEPALIVE, VOICE_PROTOCOL,
                            VOICE_RELEASE, VOICE_ROUTE, VOICE_SAMPLE_RATE,
                            locked_state, read_json, valid_public_address, validate_endpoint, validate_group, write_json)
from direct_network import TOOL_TIPS_ROUTE, TOOL_TIPS_LIMIT, decode_tool_tips
from community_transport import CommunityClient, CommunityConnectionError, CommunityError, PinnedHTTPSConnection
from community_game import CommunityGame
from dynamic_destination import DIRECT_BRIDGE_POLICY

ROOT=pathlib.Path(__file__).resolve().parent
DEFAULT_PTT_KEY = 0x78  # F9
PTT_KEY_NAMES = {
    **{key: chr(key) for key in (*range(0x30, 0x3a), *range(0x41, 0x5b))},
    **{0x70 + i: f'F{i + 1}' for i in range(24)},
    **{0x60 + i: f'Numpad {i}' for i in range(10)},
    0x08: 'Backspace', 0x09: 'Tab', 0x0d: 'Enter', 0x13: 'Pause',
    0x14: 'Caps Lock', 0x20: 'Space', 0x21: 'Page Up', 0x22: 'Page Down',
    0x23: 'End', 0x24: 'Home', 0x25: 'Left', 0x26: 'Up', 0x27: 'Right',
    0x28: 'Down', 0x2d: 'Insert', 0x2e: 'Delete', 0x5d: 'Menu',
    0x6a: 'Numpad *', 0x6b: 'Numpad +', 0x6d: 'Numpad −', 0x6e: 'Numpad .',
    0x6f: 'Numpad /', 0x90: 'Num Lock', 0x91: 'Scroll Lock',
    0xba: ';', 0xbb: '=', 0xbc: ',', 0xbd: '-', 0xbe: '.', 0xbf: '/',
    0xc0: '`', 0xdb: '[', 0xdc: '\\', 0xdd: ']', 0xde: "'", 0xe2: 'OEM 102',
}
WAVE_MAPPER = 0xffffffff
WAVE_DONE = 1
WAVE_IN_QUEUE = 0x10


def proximity_prompt(key):
    return f'Hold {PTT_KEY_NAMES[key]} to talk'


def read_proximity_key(path):
    if path is not None:
        try:
            settings = read_json(path, 1024)
            key = settings.get('key') if isinstance(settings, dict) else None
            if type(key) is int and key in PTT_KEY_NAMES:
                return key
        except (OSError, ValueError):
            pass
    return DEFAULT_PTT_KEY


def choose_proximity_key(parent, save):
    import tkinter as tk
    from tkinter import ttk

    dialog = tk.Toplevel(parent)
    dialog.title('Proximity voice key')
    dialog.transient(parent)
    dialog.resizable(False, False)
    prompt = tk.StringVar(dialog, 'Press a key to bind. Esc cancels.')
    ttk.Label(dialog, textvariable=prompt, wraplength=300, padding=16).pack()

    def capture(event):
        if event.keysym == 'Escape':
            dialog.destroy()
        elif event.keycode not in PTT_KEY_NAMES:
            prompt.set('Choose a keyboard key such as a letter, Space, or F9.')
        else:
            try:
                save(event.keycode)
            except OSError:
                prompt.set('Could not save the key. Press it again to retry.')
            else:
                dialog.destroy()
        return 'break'

    dialog.bind('<KeyPress>', capture)
    dialog.wait_visibility()
    dialog.grab_set()
    dialog.focus_set()


class WaveFormat(C.Structure):
    _fields_ = [('format', W.WORD), ('channels', W.WORD), ('rate', W.DWORD),
                ('bytes_per_second', W.DWORD), ('alignment', W.WORD),
                ('bits', W.WORD), ('extension_size', W.WORD)]


class WaveHeader(C.Structure):
    _fields_ = [('data', C.c_void_p), ('size', W.DWORD), ('recorded', W.DWORD),
                ('user', C.c_size_t), ('flags', W.DWORD), ('loops', W.DWORD),
                ('next', C.c_void_p), ('reserved', C.c_size_t)]


class WindowsVoiceDevice:
    """Small, bounded PCM buffers on the Windows default communications path."""
    def __init__(self, capture):
        self.capture = capture
        self.handle = W.HANDLE()
        self.buffers = deque()
        dll = C.WinDLL('winmm')
        self.api = {}
        for suffix, arguments in (
            ('Open', [C.POINTER(W.HANDLE), W.UINT, C.POINTER(WaveFormat),
                      C.c_size_t, C.c_size_t, W.DWORD]),
            ('PrepareHeader', [W.HANDLE, C.POINTER(WaveHeader), W.UINT]),
            ('UnprepareHeader', [W.HANDLE, C.POINTER(WaveHeader), W.UINT]),
            ('AddBuffer' if capture else 'Write', [W.HANDLE, C.POINTER(WaveHeader), W.UINT]),
            ('Reset', [W.HANDLE]), ('Close', [W.HANDLE]),
        ):
            call = getattr(dll, ('waveIn' if capture else 'waveOut') + suffix)
            call.argtypes, call.restype = arguments, W.UINT
            self.api[suffix] = call
        if capture:
            dll.waveInStart.argtypes, dll.waveInStart.restype = [W.HANDLE], W.UINT
            self.api['Start'] = dll.waveInStart
        fmt = WaveFormat(1, 1, VOICE_SAMPLE_RATE, VOICE_SAMPLE_RATE * 2, 2, 16, 0)
        self.call('Open', C.byref(self.handle), WAVE_MAPPER, C.byref(fmt), 0, 0, 0)
        try:
            for _ in range(4):
                data = C.create_string_buffer(VOICE_FRAME_BYTES)
                header = WaveHeader(C.addressof(data), VOICE_FRAME_BYTES)
                self.header_call('PrepareHeader', header)
                self.buffers.append((data, header))
                if capture:
                    self.header_call('AddBuffer', header)
            if capture:
                self.call('Start', self.handle)
        except OSError:
            self.close()
            raise

    def call(self, name, *args):
        result = self.api[name](*args)
        if result:
            raise OSError(f'Windows voice device error {result} ({name}).')

    def header_call(self, name, header):
        self.call(name, self.handle, C.byref(header), C.sizeof(header))

    def recorded(self):
        frames = []
        for _ in range(len(self.buffers)):
            data, header = self.buffers[0]
            if not header.flags & WAVE_DONE:
                break
            if header.recorded == VOICE_FRAME_BYTES:
                frames.append(data.raw)
            self.header_call('AddBuffer', header)
            self.buffers.rotate(-1)
        return frames

    def play(self, frame):
        data, header = self.buffers[0]
        if not header.flags & WAVE_IN_QUEUE:
            data.raw = frame
            self.header_call('Write', header)
            self.buffers.rotate(-1)

    def close(self):
        if self.handle:
            self.api['Reset'](self.handle)
            for _, header in self.buffers:
                self.api['UnprepareHeader'](self.handle, C.byref(header), C.sizeof(header))
            self.api['Close'](self.handle)
            self.handle = None


class OwnedGameFocus:
    """Match the foreground window against the exact staged game's process."""
    def __init__(self, run):
        record = json.loads((run / 'execution/execution.json').read_bytes())
        executable = run / 'game/Topaz/Binaries/Win64/TribesRivals.exe'
        self.pid = record.get('pid')
        if (record.get('status') != 'running' or record.get('assigned_suspended') is not True
                or type(self.pid) is not int or self.pid < 1
                or pathlib.Path(record['argv'][0]) != executable):
            raise ValueError('Voice requires the owned game session.')
        self.user = C.WinDLL('user32', use_last_error=True)
        self.kernel = C.WinDLL('kernel32', use_last_error=True)
        self.user.GetForegroundWindow.argtypes = []
        self.user.GetForegroundWindow.restype = W.HWND
        self.user.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
        self.user.GetWindowThreadProcessId.restype = W.DWORD
        self.user.GetAsyncKeyState.argtypes = [C.c_int]
        self.user.GetAsyncKeyState.restype = C.c_short
        self.kernel.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
        self.kernel.OpenProcess.restype = W.HANDLE
        self.kernel.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
        self.kernel.QueryFullProcessImageNameW.restype = W.BOOL
        self.kernel.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
        self.kernel.WaitForSingleObject.restype = W.DWORD
        self.kernel.CloseHandle.argtypes = [W.HANDLE]
        self.kernel.CloseHandle.restype = W.BOOL
        self.handle = self.kernel.OpenProcess(0x101000, False, self.pid)
        if not self.handle:
            raise C.WinError(C.get_last_error())
        buffer = C.create_unicode_buffer(32768)
        size = W.DWORD(len(buffer))
        if (not self.kernel.QueryFullProcessImageNameW(self.handle, 0, buffer, C.byref(size))
                or pathlib.Path(buffer.value) != executable):
            self.close()
            raise ValueError('Voice game process identity changed.')

    def alive(self):
        return self.kernel.WaitForSingleObject(self.handle, 0) == 258

    def focused(self):
        return self.foreground_window() is not None

    def foreground_window(self):
        window = self.user.GetForegroundWindow()
        pid = W.DWORD()
        self.user.GetWindowThreadProcessId(window, C.byref(pid))
        return window if pid.value == self.pid and self.alive() else None

    def foreground_bounds(self):
        window = self.foreground_window()
        if window is None:
            return None
        self.user.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
        self.user.GetWindowRect.restype = W.BOOL
        rect = W.RECT()
        if self.user.GetWindowRect(window, C.byref(rect)) and rect.right > rect.left and rect.bottom > rect.top:
            return rect.left, rect.top, rect.right, rect.bottom

    def pressed(self, key):
        return bool(self.user.GetAsyncKeyState(key) & 0x8000)

    def close(self):
        self.kernel.CloseHandle(self.handle)


def proximity_connection(lobby, headers, grant):
    conn = PinnedHTTPSConnection(lobby.hostname, lobby.port, lobby.server_address,
                                 context=lobby.context, timeout=2)
    try:
        conn.request('GET', VOICE_ROUTE, headers={
            **headers, 'Origin': lobby.origin, 'Connection': 'Upgrade', 'Upgrade': VOICE_PROTOCOL,
            'X-Voice-Match': grant['matchId'], 'X-Voice-Grant': grant['id'],
        })
        with conn.getresponse() as response:
            if (response.status != 101 or response.getheader('Upgrade') != VOICE_PROTOCOL
                    or response.getheader('Connection', '').lower() != 'upgrade'):
                raise ValueError('The match did not accept proximity voice.')
        conn.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.sock.settimeout(0.012)
        return conn
    except BaseException:
        conn.close()
        raise


def run_proximity_voice(connection, focus, active, status, binding):
    frames = VoiceFrames()
    connection.sendall(VOICE_KEEPALIVE)
    next_heartbeat = time.monotonic() + 1
    last_receive = time.monotonic()
    key = binding()
    previous_press = focus.pressed(key)
    capture = playback = None
    playback_failed = False
    status(proximity_prompt(key))
    try:
        while active() and focus.alive() and time.monotonic() - last_receive < 5:
            selected_key = binding()
            changed = selected_key != key
            key = selected_key
            focused, pressed = focus.focused(), focus.pressed(key)
            if capture is not None and (changed or not (focused and pressed)):
                capture.close()
                capture = None
                connection.sendall(VOICE_RELEASE)
                status(proximity_prompt(key))
            if not focused and playback is not None:
                playback.close()
                playback = None
            if focused and pressed and not (changed or previous_press):
                try:
                    capture = WindowsVoiceDevice(capture=True)
                except OSError:
                    status('Microphone unavailable')
                else:
                    status('Proximity mic active')
            previous_press = pressed
            if capture is not None:
                for audio in capture.recorded():
                    if not active() or binding() != key or not focus.focused() or not focus.pressed(key):
                        break
                    connection.sendall(VOICE_AUDIO + audio)
            now = time.monotonic()
            if now >= next_heartbeat:
                connection.sendall(VOICE_KEEPALIVE)
                next_heartbeat = now + 1
            try:
                data = connection.recv(4096)
            except TimeoutError:
                continue
            if not data:
                return
            last_receive = time.monotonic()
            for kind, audio in frames.feed(data):
                if kind != VOICE_AUDIO or not active() or not focus.focused() or playback_failed:
                    continue
                try:
                    if playback is None:
                        playback = WindowsVoiceDevice(capture=False)
                    playback.play(audio)
                except OSError:
                    playback_failed = True
                    status('Voice playback unavailable')
    finally:
        if capture is not None:
            capture.close()
        if playback is not None:
            playback.close()

def validate_connection(d,*,local_test=False):
    if not isinstance(d,dict)or set(d)!=ENDPOINT_FIELDS|{'format','access_token'}or d['format']!=1:
        raise ValueError('Choose an invitation exported by the direct host.')
    validate_endpoint(d,local_test=local_test)
    if not isinstance(d['access_token'],str)or not TOKEN.fullmatch(d['access_token']):
        raise ValueError('Invalid invitation credential.')
    return dict(d)

class DirectClient(CommunityClient):
    address_error = 'A direct host must have a public IPv4 address.'
    reconnect_requires_new_game = True

    @staticmethod
    def accepts_server_address(address):
        return address.is_global and not address.is_multicast

    def __init__(self,connection,*,ssl_context=None,test_source=None,proximity_settings=None):
        d=validate_connection(connection,local_test=test_source is not None)
        super().__init__(d['hostname'],d['https_port'],d['public_address'],dict(DIRECT_BRIDGE_POLICY),
                         ssl_context=ssl_context,test_source=test_source)
        self.connection=d;self.access_token=d['access_token'];self.direct_session=secrets.token_hex(16);self.proxies={}
        self.proximity_supported = False
        self.proximity_enabled = threading.Event()
        self.proximity_enabled.set()
        self.proximity_settings = proximity_settings
        self.proximity_key = read_proximity_key(proximity_settings)
        self.proximity_status = proximity_prompt(self.proximity_key)
        self.public_supported = self.public_only = False
        self.armor_supported = False
        self.public_transport_state = None

    def capabilities(self):
        caps = super().capabilities()
        self.proximity_supported = os.name == 'nt' and caps.get('proximityVoice') == VOICE_PROTOCOL
        self.public_supported = caps.get('publicCTF') is True
        self.public_only = self.public_supported and caps.get('publicOnly') is True
        self.armor_supported = caps.get('armorSuits') == 1
        return caps

    def armor_suits(self, **data):
        return self._request('armor-suits', data, use_lobby_token=False)

    def _public(self, action, **data):
        response = self._request('public-' + action, data, use_lobby_token=False)
        if action == 'leave':
            return response
        state = response.get('public')
        if not isinstance(state, dict) or state.get('phase') not in ('idle', 'loading', 'playing', 'voting', 'traveling'):
            raise CommunityError('The host returned invalid Public CTF status.')
        return state

    def public_join(self, name, *, team='auto'):
        if team == 'auto':
            return self._public('join', name=name)
        return self._public('join', name=name, team=team)

    def public_map(self):
        deadline = time.monotonic() + 100
        while True:
            state = self.public_state()
            map_id, fingerprint = state.get('map'), state.get('contentHash')
            if (state['phase'] in ('idle', 'playing') and isinstance(map_id, str)
                    and self.map_label(map_id) is not None and isinstance(fingerprint, str)
                    and re.fullmatch('[0-9a-f]{64}', fingerprint)):
                return {'map': map_id, 'contentHash': fingerprint, 'phase': state['phase'],
                        **({'manifestHash': state['manifestHash']} if 'manifestHash' in state else {})}
            if time.monotonic() >= deadline:
                raise CommunityError(state.get('error') or 'Public CTF is preparing the next map. Try joining again.')
            time.sleep(2)

    def public_state(self, *, renew=False):
        state = self._public('state')
        if renew:
            with self.lock:
                previous = self.public_transport_state
                # The next round gets a fresh native session and UDP grant.
                if previous == (state.get('id'), state.get('round')) and state.get('target'):
                    self._validated_target(state['target'], state.get('map'), public=True, existing_only=True)
        return state

    def public_target(self, *, cancel=None):
        deadline = time.monotonic() + (80 if cancel is not None else 45)
        while True:
            if cancel is not None and cancel.is_set():
                raise CommunityError('Team switch cancelled.')
            state = self.public_state()
            if state.get('target'):
                with self.lock:
                    target = self._validated_target(state['target'], state.get('map'), public=True)
                    self.public_transport_state = (state['id'], state['round'])
                    return dict(target, publicRound=self.public_transport_state)
            if not state.get('team') or time.monotonic() >= deadline:
                raise CommunityError(state.get('error') or 'Your public match seat was not ready. Try joining again.')
            if cancel is None:
                time.sleep(1)
            else:
                cancel.wait(1)

    def public_vote(self, round_id, map_id):
        return self._public('vote', round=round_id, map=map_id)

    def public_switch(self, round_id, team):
        if type(round_id) is not int or team not in ('blue', 'red'):
            raise CommunityError('Choose Team A or Team B in the current round.')
        return self._public('switch', round=round_id, team=team)

    def public_leave(self):
        self._public('leave')

    def set_proximity_voice(self, enabled):
        if enabled:
            self.proximity_enabled.set()
            self.proximity_status = proximity_prompt(self.proximity_key)
        else:
            self.proximity_enabled.clear()
            self.proximity_status = 'Proximity voice muted'

    def bind_proximity_key(self, key):
        if type(key) is not int or key not in PTT_KEY_NAMES:
            raise ValueError('Unsupported proximity voice key.')
        if self.proximity_settings is not None:
            write_json(self.proximity_settings, {'key': key})
        self.proximity_key = key
        if self.proximity_enabled.is_set():
            self.proximity_status = proximity_prompt(key)

    @contextmanager
    def proximity_game(self, ready_run):
        with self.lock:
            proxy = next(iter(self.proxies.values()), None)
            admission = dict(proxy.grant) if proxy is not None else None
            headers = self.request_headers()
        if not self.proximity_supported or admission is None or self.test_source or getattr(proxy, 'community_host', False):
            yield
            return

        stop = threading.Event()

        def status(text):
            if self.proximity_enabled.is_set() and not stop.is_set():
                self.proximity_status = text

        def worker():
            focus = None
            try:
                while not stop.wait(0.15) and focus is None:
                    run = ready_run()
                    if run is not None:
                        try:
                            focus = OwnedGameFocus(run)
                        except (OSError, ValueError, KeyError, IndexError, TypeError):
                            continue
                if focus is None:
                    return
                with closing(focus):
                    while not stop.is_set() and focus.alive():
                        if not self.proximity_enabled.is_set():
                            stop.wait(0.15)
                            continue
                        try:
                            with closing(proximity_connection(self, headers, admission)) as conn:
                                run_proximity_voice(conn.sock, focus,
                                    lambda: not stop.is_set() and self.proximity_enabled.is_set() and ready_run() is not None,
                                    status, lambda: self.proximity_key)
                        except (OSError, ValueError, http.client.HTTPException):
                            status('Proximity voice reconnecting…')
                        if stop.wait(2):
                            return
            finally:
                status(proximity_prompt(self.proximity_key))

        thread = threading.Thread(target=worker, name='proximity-voice-client', daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(2.5)
            self.proximity_status = (proximity_prompt(self.proximity_key) if self.proximity_enabled.is_set()
                                     else 'Proximity voice muted')

    def request_headers(self):
        return dict(super().request_headers(), **{
            'Authorization': 'Bearer ' + self.access_token,
            'X-Direct-Session': self.direct_session,
            UDP_GRANT_HEADER: UDP_GRANT_RELATIVE,
            'X-Community-Host': '1',
        })

    def begin_game_attempt(self):
        """Use a new admission and native socket for each owned game process."""
        with self.lock:
            self.close()
            self.direct_session = secrets.token_hex(16)
            self.public_transport_state = None

    def enroll_public_directory(self):
        response = self._request(ENROLL_ROUTE.removeprefix('/api/'),
                                 {'public_device_token': self.access_token}, use_lobby_token=False)
        identity = response.get('device_id')
        if (set(response) != {'registered', 'device_id'} or response['registered'] is not True
                or type(identity) is not int or not DIRECTORY_GUEST_OFFSET < identity <= DIRECTORY_GUEST_LIMIT):
            raise CommunityError('The host returned an invalid Public CTF registration.')
        return identity

    def enroll(self, group):
        response=self._request(ENROLL_ROUTE.removeprefix('/api/'),{
            'host_id':group['host_id'], 'enrollment_token':group['enrollment_token'],
            'device_token':self.access_token,
        },use_lobby_token=False)
        identity=response.get('device_id')
        if (set(response)!={'registered','device_id'} or response['registered'] is not True
                or type(identity) is not int or not 1<=identity<=MAX_DEVICES):
            raise CommunityError('The host returned an invalid registration receipt.')
        return identity

    def _validated_target(self,match,name,*,spectator=False,public=False,existing_only=False):
        first, last = self.connection['first_udp_port'], self.connection['last_udp_port']
        allowed_ports = (range(first, last + 1),)
        # Stock invitations survive capacity increases and migration between the
        # two Friend Host ranges. Custom ranges keep their original bounds.
        if first in MATCH_UDP_BASES and last < first + MATCH_SLOT_LIMIT:
            allowed_ports = tuple(range(base, base + MATCH_SLOT_LIMIT) for base in MATCH_UDP_BASES)
        remote = isinstance(match, dict) and match.get('communityHost') is True and not public and not spectator
        if remote:
            try:
                address = valid_public_address(match['address'], local_test=bool(self.test_source))
                if type(match.get('port')) is not int or not 1024 <= match['port'] <= 65535:
                    raise ValueError('Invalid community host port')
            except (TypeError, ValueError, KeyError) as exc:
                raise CommunityError('The lobby returned an invalid community host endpoint.') from exc
        elif (not isinstance(match, dict) or match.get('address') != self.server_address
              or type(match.get('port')) is not int
              or not any(match['port'] in ports for ports in allowed_ports)):
            raise CommunityError('The public match endpoint differs from this invitation.')
        else:
            address = self.server_address
        grant=match.get('udpGrant')
        native=dict(match,address='127.0.0.1',port=DIRECT_BRIDGE_POLICY['first_port'])
        target=super()._validated_target(native,name,spectator=spectator)
        if (not isinstance(grant,dict) or grant.get('matchId')!=target['matchId']
                or grant.get('port')!=match['port'] or not isinstance(grant.get('id'),str)):
            raise CommunityError('Match admission is unavailable. Wait for the host to start the match and try again.')
        key=(grant.get('matchId'),grant.get('id'))
        with self.lock:
            proxy=self.proxies.get(key)
            if proxy is not None and remote and proxy.remote != (address, match['port']):
                raise CommunityError('The community host endpoint changed during admission.')
            if proxy is not None and proxy.grant!=grant:
                try:
                    proxy.renew(grant, allow_extension=public)
                except ValueError as exc:
                    raise CommunityError('UDP admission changed without a new identity.') from exc
            if proxy is None:
                if existing_only:
                    return None
                # One native session at a time is already enforced by CommunityGame.
                for old in self.proxies.values():old.close()
                self.proxies.clear()
                try:proxy=UdpClient(address,grant)
                except (TypeError, ValueError, OSError) as exc:
                    logging.getLogger(__name__).warning(
                        'UDP match admission could not be opened (%s): %s', type(exc).__name__, exc)
                    raise CommunityError('UDP match admission could not be opened.') from exc
                proxy.community_host = remote
                self.proxies[key]=proxy
            return dict(target,endpoint='127.0.0.1:'+str(proxy.port))

    def close(self):
        with self.lock:
            for proxy in self.proxies.values():proxy.close()
            self.proxies.clear()

def group_connection(root, local, *, ssl_context=None, test_source=None):
    return enroll_group_connection(read_json(root/GROUP_FILE,16384), local,
                                   ssl_context=ssl_context, test_source=test_source)


def enroll_group_connection(group, local, *, ssl_context=None, test_source=None):
    test=test_source is not None
    group=validate_group(group,local_test=test)
    path=local/'hosts'/(group['host_id']+'.json')
    with locked_state(path):
        if path.exists():
            state=read_json(path,16384)
        else:
            # Commit the token before the first network call so retries reuse it.
            state={'access_token':secrets.token_urlsafe(32),'device_id':None}
            write_json(path,state)
        if not isinstance(state,dict) or set(state)!={'access_token','device_id'}:
            raise ValueError('Invalid saved Direct Starter registration.')
        identity=state['device_id']
        if identity is not None and (type(identity) is not int or not 1<=identity<=MAX_DEVICES):
            raise ValueError('Invalid saved Direct Starter device ID.')
        connection=validate_connection(dict(validate_endpoint(group,local_test=test),format=1,
                                             access_token=state['access_token']),local_test=test)
        if identity is None:
            client=DirectClient(connection,ssl_context=ssl_context,test_source=test_source)
            state['device_id']=client.enroll(group)
            write_json(path,state)
        return connection


ARMOR_MODEL_BLOBS = {}


def download_armor_model(lobby, key):
    import lzma
    from armor_viewport import decode_model
    from direct_update_contract import ROUTE

    size, chunks = ARMOR_MODEL_BLOBS[key]
    compressed = bytearray()
    try:
        for digest, length in chunks:
            with closing(PinnedHTTPSConnection(lobby.hostname,lobby.port,lobby.server_address,
                                               context=lobby.context,timeout=8)) as connection:
                authority = f'{lobby.hostname.lower()}:{lobby.port}'
                connection.request('GET', ROUTE+'starter-file-'+digest+'.bin', headers={'Host':authority})
                response = connection.getresponse()
                if response.status != 200:
                    raise ValueError('The 3D model is unavailable from this host.')
                data = response.read(length+1)
                if len(data)!=length or hashlib.sha256(data).hexdigest()!=digest:
                    raise ValueError('The downloaded 3D model did not match the signed release.')
                compressed.extend(data)
        decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ,memlimit=32*1024*1024)
        raw = decoder.decompress(compressed,max_length=size+1)
        if len(raw)!=size or not decoder.eof or decoder.unused_data:
            raise ValueError('Invalid 3D model data.')
        model = decode_model(raw)
        if model.texture is None:
            raise ValueError('The 3D model is missing its suit texture.')
        return model
    except (OSError, http.client.HTTPException, ValueError, lzma.LZMAError) as exc:
        raise CommunityError(str(exc)) from exc


def load_weapon_library(directory):
    """Read the private library index without contacting the host."""
    with (directory / 'catalog.json').open('rb') as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError('The weapon library index is too large.')
    document = json.loads(raw)
    if not isinstance(document, dict) or document.get('format') != 1:
        raise ValueError('Unsupported weapon library index.')
    families = document.get('weapons')
    if not isinstance(families, dict) or not families:
        raise ValueError('The weapon library is empty.')
    for name, views in families.items():
        if not name or not isinstance(views, dict) or not views:
            raise ValueError('Invalid weapon library entry.')
        for view, entries in views.items():
            if view not in ('First person', 'Third person', 'Shared') or not isinstance(entries, dict) or not entries:
                raise ValueError('Invalid weapon view.')
            for asset, filename in entries.items():
                if not asset or (filename is not None and
                                 (not isinstance(filename, str) or not re.fullmatch(r'[a-f0-9]{16}\.t3m', filename))):
                    raise ValueError('Invalid weapon model entry.')
    return families


class WeaponLibraryPanel:
    def __init__(self, tk, desktop, parent, directory):
        from tkinter import ttk
        from desktop_launcher import BG, MUTED, PANEL

        self.directory = directory
        self.tk_error = tk.TclError
        self.panel = tk.Frame(parent, bg=BG)
        self.catalog = {}
        self.viewport = None
        self.fields = []
        self.caption = tk.StringVar(master=parent)
        row = tk.Frame(self.panel, bg=BG)
        row.pack(fill='x')
        for column, (label, callback) in enumerate((
                ('Weapon', self.choose_weapon), ('View', self.choose_view), ('Model / variant', self.show_model))):
            desktop.label(row, label, size=10, color=MUTED).grid(row=0, column=column, sticky='w')
            field = ttk.Combobox(row, state='disabled', width=15)
            field.grid(row=1, column=column, sticky='ew', padx=(0, 8) if column < 2 else 0)
            field.bind('<<ComboboxSelected>>', callback)
            row.columnconfigure(column, weight=1)
            self.fields.append(field)
        preview = tk.Frame(self.panel, bg=PANEL, width=460, height=335)
        preview.pack(fill='x', pady=(12, 4))
        preview.pack_propagate(False)
        self.preview = tk.Frame(preview, bg=PANEL, takefocus=True, cursor='fleur')
        self.notice = tk.Label(preview, bg=PANEL, fg=MUTED, wraplength=420)
        tk.Label(self.panel, textvariable=self.caption, bg=BG, fg=MUTED,
                 justify='left', wraplength=510).pack(anchor='w')

    def open(self):
        if self.catalog:
            return
        try:
            self.catalog = load_weapon_library(self.directory)
        except (OSError, ValueError):
            self.show_notice('The private weapon library could not be opened.')
            return
        self.set_options(0, sorted(self.catalog, key=str.casefold))
        self.choose_weapon()

    def set_options(self, index, values):
        field = self.fields[index]
        field.configure(values=values, state='readonly')
        field.current(0)

    def choose_weapon(self, _event=None):
        views = self.catalog[self.fields[0].get()]
        self.set_options(1, [view for view in ('First person', 'Third person', 'Shared') if view in views])
        self.choose_view()

    def choose_view(self, _event=None):
        entries = self.catalog[self.fields[0].get()][self.fields[1].get()]
        self.set_options(2, sorted(entries, key=lambda name: (entries[name] is None, name.casefold())))
        self.show_model()

    def show_notice(self, message):
        self.preview.pack_forget()
        self.notice.configure(text=message)
        self.notice.pack(fill='both', expand=True)
        self.caption.set('')

    def show_model(self, _event=None):
        weapon, view, asset = (field.get() for field in self.fields)
        filename = self.catalog[weapon][view][asset]
        if filename is None:
            self.show_notice('Asset inventoried. A 3D preview is unavailable for this model.')
            return
        try:
            from armor_viewport import ArmorViewport, read_model
            model = read_model(self.directory / 'models' / filename)
            self.notice.pack_forget()
            self.preview.pack(fill='both', expand=True)
            if self.viewport is None:
                self.viewport = ArmorViewport(self.preview)
            self.viewport.show(model)
        except (ImportError, OSError, ValueError, self.tk_error):
            self.show_notice('The local 3D preview could not be opened.')
            return
        finish = 'Texture preview' if model.texture is not None else 'Geometry preview · Retail materials unavailable'
        self.caption.set(f'{finish}\nDrag to rotate · Scroll to zoom · Home to reset')


class ArmorPanel:
    classes = ('Light', 'Medium', 'Heavy')

    def __init__(self, tk, desktop, lobby, *, model_directory=None, weapon_directory=None):
        from tkinter import ttk
        from desktop_launcher import BG, MUTED, PANEL

        self.tk, self.desktop, self.lobby = tk, desktop, lobby
        self.results = queue.Queue()
        self.catalog = {}
        self.saved = {}
        self.requests = set()
        self.models = {}
        self.model_directory = model_directory
        self.viewport = None
        self.displayed_model = None
        self.weight = tk.StringVar(value=self.classes[0])
        self.suit = tk.StringVar()
        self.status = tk.StringVar()
        self.caption = tk.StringVar()
        self.panel = tk.Frame(desktop.root, bg=BG)
        desktop.label(self.panel, 'Armor', 27, True).pack(anchor='w')
        self.suits_panel = tk.Frame(self.panel, bg=BG)
        self.weapons_panel = None
        if os.name == 'nt' and weapon_directory is not None and (weapon_directory / 'catalog.json').is_file():
            self.weapons_panel = WeaponLibraryPanel(tk, desktop, self.panel, weapon_directory)
            nav = tk.Frame(self.panel, bg=BG)
            nav.pack(fill='x', pady=(8, 12))
            desktop.button(nav, 'Suits', lambda: self.show_section(False), False).pack(side='left', padx=(0, 8))
            desktop.button(nav, 'Weapons', lambda: self.show_section(True), False).pack(side='left')
        self.suits_panel.pack(fill='both', expand=True)
        desktop.label(self.suits_panel, 'Choose a suit for each armor class.', color=MUTED).pack(anchor='w', pady=(4, 18))
        row = tk.Frame(self.suits_panel, bg=BG)
        row.pack(anchor='w')
        self.weight_box = ttk.Combobox(row, textvariable=self.weight, values=self.classes, state='readonly', width=12)
        self.weight_box.pack(side='left')
        self.weight_box.bind('<<ComboboxSelected>>', self.select_class)
        self.suit_box = ttk.Combobox(row, textvariable=self.suit, state='disabled', width=25)
        self.suit_box.pack(side='left', padx=(8, 0))
        self.suit_box.bind('<<ComboboxSelected>>', self.select_suit)
        preview = tk.Frame(self.suits_panel, bg=PANEL, width=460, height=335)
        preview.pack(anchor='w', pady=(12, 4), fill='x')
        preview.pack_propagate(False)
        self.model_status = tk.Label(preview, text='Loading available suits…', bg=PANEL, fg=MUTED)
        self.model_status.pack(fill='both', expand=True)
        self.model_frame = tk.Frame(preview, bg=PANEL, takefocus=True, cursor='fleur')
        self.orbit_help = desktop.label(self.suits_panel, 'Drag to rotate · Scroll to zoom · Home to reset', color=MUTED)
        tk.Label(self.suits_panel, textvariable=self.caption, bg=BG, fg=MUTED).pack(anchor='w')
        self.save = desktop.button(self.suits_panel, 'Save armor choices', self.save_choices)
        self.save.pack(anchor='w', pady=(10, 0))
        self.save.configure(state='disabled')
        tk.Label(self.suits_panel, textvariable=self.status, bg=BG, fg=MUTED, wraplength=530,
                 justify='left').pack(anchor='w', pady=(6, 0))
        desktop.button(desktop.sidebar, 'Armor', lambda: desktop.show_panel('armor'), False).pack(
            fill='x', padx=18, pady=(6, 0))

    def show_section(self, weapons):
        self.suits_panel.pack_forget()
        self.weapons_panel.panel.pack_forget()
        if weapons:
            self.weapons_panel.panel.pack(fill='both', expand=True)
            self.weapons_panel.open()
        else:
            self.suits_panel.pack(fill='both', expand=True)
            self.open()

    def submit(self, key, **data):
        if key in self.requests:
            return
        self.requests.add(key)

        def run():
            try:
                response = download_armor_model(self.lobby,key) if isinstance(key,tuple) else self.lobby.armor_suits(**data)
                self.results.put((key, response, None))
            except CommunityError as exc:
                self.results.put((key, None, str(exc)))

        threading.Thread(target=run, daemon=True).start()
        if len(self.requests) == 1:
            self.desktop.root.after(80, self.tick)

    def open(self):
        if not self.catalog:
            self.status.set('Loading available suits…')
            self.submit('load')
        elif self.current_selection() != self.displayed_model:
            self.select_suit()

    def current_selection(self):
        weight = self.weight.get()
        suit = self.selected.get(weight) if self.catalog else None
        return weight, suit

    def select_class(self, _event=None):
        if self.catalog:
            weight, suit = self.current_selection()
            options = self.catalog[weight]
            self.suit_box.configure(values=list(options.values()), state='readonly')
            self.suit.set(options[suit])
            self.select_suit()

    def select_suit(self, _event=None):
        weight = self.weight.get()
        suit = next(key for key, label in self.catalog[weight].items() if label == self.suit.get())
        self.selected[weight] = suit
        key = (weight, suit)
        self.caption.set(f'{weight} armor · {self.suit.get()}')
        if key != self.displayed_model and not self.show_model(key):
            self.displayed_model = None
            self.model_frame.pack_forget()
            self.orbit_help.pack_forget()
            loading = os.name=='nt' and key in ARMOR_MODEL_BLOBS and key not in self.models
            self.model_status.configure(text='Loading 3D suit…' if loading else '3D model unavailable for this suit.')
            self.model_status.pack(fill='both', expand=True)
            if loading:
                self.submit(key)
        self.refresh_save()

    def show_model(self, key):
        if os.name != 'nt':
            return False
        weight, suit = key
        if not re.fullmatch(r'[a-z0-9-]{1,48}', suit):
            return False
        try:
            model = self.models.get(key)
            if model is None:
                if self.model_directory is None:
                    return False
                from armor_viewport import read_model
                path = self.model_directory / f'{weight.lower()}-{suit}.t3m'
                model = read_model(path)
            if model.texture is None:
                return False
            self.present_model(model)
        except (ImportError, OSError, ValueError, self.tk.TclError):
            return False
        self.displayed_model = key
        return True

    def present_model(self, model):
        from armor_viewport import ArmorViewport
        if self.viewport is None:
            self.viewport = ArmorViewport(self.model_frame)
        self.model_status.pack_forget()
        self.model_frame.pack(fill='both', expand=True)
        self.viewport.show(model)
        self.orbit_help.pack(anchor='w', before=self.save)

    def refresh_save(self):
        self.save.configure(state='normal' if self.selected != self.saved and 'save' not in self.requests else 'disabled')

    def save_choices(self):
        self.submit('save', choices=dict(self.selected))
        self.status.set('Saving armor choices…')
        self.refresh_save()

    def load_choices(self, response):
        catalog, choices = response.get('catalog'), response.get('choices')
        if not isinstance(catalog, dict) or not isinstance(choices, dict):
            raise ValueError('The host returned an invalid armor catalog.')
        for weight in self.classes:
            options = catalog.get(weight)
            suit = choices.get(weight)
            if (not isinstance(options, dict) or type(suit) is not str or suit not in options
                    or any(type(label) is not str or not label or len(label) > 80 for label in options.values())
                    or len(set(options.values())) != len(options)):
                raise ValueError('The host returned an invalid armor catalog.')
        self.catalog = catalog
        self.saved = dict(choices)
        self.selected = dict(choices)
        self.status.set('')
        self.select_class()

    def tick(self):
        if self.desktop.closing:
            return
        while not self.results.empty():
            key, response, error = self.results.get_nowait()
            try:
                if error:
                    raise ValueError(error)
                if key == 'load':
                    self.load_choices(response)
                elif key == 'save':
                    saved = response.get('choices')
                    if not isinstance(saved, dict) or set(saved) != set(self.classes) or any(
                            type(saved[weight]) is not str or saved[weight] not in self.catalog[weight] for weight in self.classes):
                        raise ValueError('The host did not confirm your armor choices.')
                    self.saved = saved
                    self.status.set('Armor choices saved. They apply the next time you spawn.')
                else:
                    if len(self.models)>=3:
                        self.models.pop(next(iter(self.models)))
                    self.models[key] = response
                    if key==self.current_selection() and not self.show_model(key):
                        self.model_status.configure(text='The 3D viewport could not open.')
            except ValueError as exc:
                if isinstance(key,tuple):
                    if key==self.current_selection():
                        self.model_status.configure(text='3D model unavailable. Select the suit again to retry.')
                else:
                    self.status.set(str(exc))
            finally:
                self.requests.remove(key)
                if self.catalog:
                    self.refresh_save()
        if self.requests:
            self.desktop.root.after(80, self.tick)


class DirectGame(CommunityGame):
    """Own one native process at a time while retaining the public seat between rounds."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.public_name = None
        self.round_change = None
        self.retiring_public_session = None

    def start_public(self, name, *, cancel=None, team='auto', retained_seat=False):
        self.public_name = name
        try:
            status = self._start(public_name=name, public_cancel=cancel, public_team=team,
                                 retained_public_seat=retained_seat)
        except Exception:
            if self.role == 'public' and self.status in ('failed', 'stopped'):
                self.release_public()
            raise
        if status == 'stopped':
            self.release_public()
        return status

    def continue_public(self, next_round):
        return self._reconnect_public(next_round)

    def switch_public_team(self, round_id, team):
        with self.lock:
            current = self.public_round
            if current is None or current[1] != round_id:
                raise CommunityError('The round changed. Refresh Public CTF and try again.')
        return self._reconnect_public(current, switch_team=team)

    def _reconnect_public(self, next_round, *, switch_team=None):
        switching = switch_team is not None
        with self.lock:
            current = self.public_round
            if (self.role != 'public' or self.thread is None or self.round_change is not None
                    or current is None or current[0] != next_round[0]
                    or (switching and (self.status != 'playing' or current != next_round))
                    or (not switching and (self.status not in ('starting', 'playing') or current[1] >= next_round[1]))):
                return None
            cancel = self.round_change = threading.Event()
            self.retiring_public_session = self.current_artifacts
            old_thread = self.thread
        handed_off = False
        try:
            if switching:
                try:
                    reply = self.lobby.public_switch(current[1], switch_team)
                except CommunityConnectionError:
                    reply = self.lobby.public_switch(current[1], switch_team)
                if reply.get('switchPending') is not True:
                    raise CommunityError('The host did not reserve the requested team switch.')
                if not cancel.is_set() and self._request_team_departure():
                    old_thread.join(2)
            super().stop()
            old_thread.join(45)
            with self.lock:
                if old_thread.is_alive() or self.status == 'quarantined':
                    raise CommunityError('The previous game is still closing. Wait for it to close before rejoining.')
                self.retiring_public_session = None
            handed_off = True
            return self.start_public(self.public_name, cancel=cancel, retained_seat=switching)
        finally:
            with self.lock:
                self.retiring_public_session = None
                self.round_change = None
            if not handed_off and cancel.is_set() and not old_thread.is_alive() and self.status != 'quarantined':
                self.release_public()

    def _request_team_departure(self):
        with self.lock:
            run = self.run
        if run is None or run.parent != self.workspace or not run.name.startswith('client-'):
            return False
        try:
            if run.resolve(strict=True) != run or run.is_symlink() or run.is_junction():
                return False
            with (run / 'public-team-switch.txt').open('xb') as request:
                request.write(b'leave\n')
        except OSError:
            return False
        return True

    def stop(self):
        with self.lock:
            if self.round_change is not None:
                self.round_change.set()
            super().stop()

    def release_public(self):
        try:
            self.lobby.public_leave()
        except CommunityError:
            pass  # The host expires seats that never reconnect.

    def _run(self, argv, artifacts):
        def ready_run():
            with self.lock:
                return self.run if self.status == 'playing' else None

        if self.role == 'player':
            with self.lobby.proximity_game(ready_run):
                super()._run(argv, artifacts)
        elif self.role == 'public':
            try:
                super()._run(argv, artifacts)
            finally:
                with self.lock:
                    retain_seat = artifacts == self.retiring_public_session or self.status == 'quarantined'
                if not retain_seat:
                    self.release_public()
        else:
            super()._run(argv, artifacts)


class PublicCTFPanel:
    def __init__(self, tk, desktop, lobby):
        from desktop_launcher import BG, MUTED, PANEL, TEXT
        self.tk, self.desktop, self.lobby = tk, desktop, lobby
        self.root = desktop.root
        self.results = queue.Queue()
        self.pending = set()
        self.poll_at = 0
        self.ballot = None
        self.ballot_key = None
        self.state = {}
        self.status = tk.StringVar(value='Checking the public server…')
        self.format_label = tk.StringVar(value='Bots fill open slots')
        self.panel = tk.Frame(self.root, bg=BG)
        desktop.label(self.panel, 'Public CTF', 27, True).pack(anchor='w')
        tk.Label(self.panel, textvariable=self.format_label, bg=BG, fg=MUTED).pack(anchor='w', pady=(4, 18))
        tk.Label(self.panel, textvariable=self.status, bg=BG, fg=MUTED, wraplength=580,
                 justify='left').pack(anchor='w', pady=(0, 12))
        roster = tk.Frame(self.panel, bg=BG)
        roster.pack(fill='x', pady=(0, 10))
        self.team_lists = {}
        for column, (team, label, color) in enumerate((
                ('blue', 'Team A', '#80c8ff'), ('red', 'Team B', '#ff9a9a'))):
            roster.columnconfigure(column, weight=1, uniform='team')
            panel = tk.Frame(roster, bg=PANEL, padx=12, pady=8)
            panel.grid(row=0, column=column, sticky='nsew', padx=(0, 8) if column == 0 else (0, 0))
            heading = desktop.label(panel, label, 11, True, color=color)
            heading.configure(bg=PANEL)
            heading.pack(anchor='w', pady=(0, 4))
            names = tk.Listbox(panel, height=5, width=1, bg=PANEL, fg=TEXT, relief='flat',
                               borderwidth=0, highlightthickness=0, exportselection=False,
                               font=('Segoe UI', 10))
            scrollbar = tk.Scrollbar(panel, orient='vertical', command=names.yview)
            names.configure(yscrollcommand=scrollbar.set)
            scrollbar.pack(side='right', fill='y')
            names.pack(side='left', fill='both', expand=True)
            self.team_lists[team] = (label, heading, names)
        self.empty_roster = desktop.label(self.panel, 'No players yet, be the first!', color=MUTED)
        actions = tk.Frame(self.panel, bg=BG)
        actions.pack(anchor='w', pady=(2, 0))
        self.team_buttons = {}
        self.team_reasons = {}
        self.tooltip = None
        for team, label in (('auto', 'Auto Balance'), ('blue', 'Join A'), ('red', 'Join B')):
            button = desktop.button(actions, label, lambda choice=team: self.start(choice), team == 'auto')
            button.configure(state='disabled')
            button.pack(side='left', padx=(0, 8))
            button.bind('<Enter>', lambda event, choice=team: self.show_team_reason(event.widget, choice))
            button.bind('<Leave>', lambda _event: self.hide_team_reason())
            self.team_buttons[team] = button
        self.leave = desktop.button(actions, 'Leave game', self.stop, False)
        self.leave.pack(side='left')
        self.nav = desktop.button(desktop.sidebar, 'Public CTF', lambda: desktop.show_panel('public'), False)
        self.nav.pack(fill='x', padx=18, pady=(6, 0))
        if lobby.public_only:
            desktop.lobbies_nav.pack_forget()
            desktop.live_nav.pack_forget()
        desktop.show_panel('public')
        self.root.after(150, self.tick)

    def submit(self, action, work):
        if action in self.pending:
            return
        self.pending.add(action)

        def run():
            try:
                self.results.put((action, work(), None))
            except Exception as exc:
                self.results.put((action, None, str(exc)))

        threading.Thread(target=run, daemon=True).start()

    def start(self, team='auto'):
        if self.team_buttons[team].cget('state') == 'disabled':
            return
        self.hide_team_reason()
        if getattr(self, 'switching_controls', False):
            self.status.set('Requesting team switch…')
            game, round_id = self.desktop.game, self.state['round']
            self.submit('switch', lambda: game.switch_public_team(round_id, team))
            return
        from steam_identity import SteamIdentityError

        ui = self.desktop
        try:
            name = ui.player_name_for_action()
        except (SteamIdentityError, ValueError) as exc:
            self.status.set(str(exc))
            return
        if not ui.game:
            ui.game = ui.game_factory(self.lobby)
        self.status.set('Reserving a seat…')
        self.submit('start', lambda: ui.game.start_public(name, team=team))

    def stop(self):
        if self.desktop.game:
            self.desktop.game.stop()

    def show_team_reason(self, button, team):
        self.hide_team_reason()
        reason = self.team_reasons.get(team)
        if not reason or button.cget('state') != 'disabled':
            return
        from desktop_launcher import PANEL, TEXT
        tip = self.tooltip = self.tk.Toplevel(button)
        tip.wm_overrideredirect(True)
        tip.geometry(f'+{button.winfo_rootx()}+{button.winfo_rooty() + button.winfo_height() + 5}')
        self.tk.Label(tip, text=reason, bg=PANEL, fg=TEXT, padx=8, pady=5).pack()

    def hide_team_reason(self):
        if self.tooltip is not None:
            self.tooltip.destroy()
            self.tooltip = None

    def render_teams(self, state, can_join, *, can_switch=False, switching_controls=False):
        teams = state.get('teams')
        self.switching_controls = switching_controls
        choices = state.get('switchChoices' if switching_controls else 'joinChoices')
        rejoin = state.get('rejoin') is True
        has_roster = isinstance(teams, dict)
        counts = {}
        for team, (label, heading, names) in self.team_lists.items():
            roster = teams.get(team, []) if has_roster else []
            players = tuple(name for name in roster if isinstance(name, str)) if isinstance(roster, list) else ()
            counts[team] = len(players)
            heading.configure(text=f'{label} ({len(players)})' if has_roster else label)
            if names.get(0, 'end') != players:
                names.delete(0, 'end')
                for name in players:
                    names.insert('end', name)
        if has_roster and not any(counts.values()):
            if not self.empty_roster.winfo_manager():
                self.empty_roster.pack(anchor='w', before=self.team_buttons['auto'].master, pady=(0, 8))
        else:
            self.empty_roster.pack_forget()

        for team, button in self.team_buttons.items():
            reason = (choices.get(team, 'This team choice is unavailable.') if isinstance(choices, dict)
                      else None if team == 'auto' else 'This host only supports automatic team assignment.')
            self.team_reasons[team] = reason
            enabled = ((can_switch and team != 'auto') if switching_controls else can_join) and reason is None
            if team == 'auto':
                label = 'Rejoin' if rejoin else 'Auto Balance'
            else:
                action = 'Switch to' if switching_controls else 'Join'
                label = f'{action} {"A" if team == "blue" else "B"}'
                if has_roster:
                    label += f' ({counts[team]})'
            button.configure(text=label, state='normal' if enabled else 'disabled')

    def center_ballot(self, ballot):
        bounds = (0, 0, ballot.winfo_screenwidth(), ballot.winfo_screenheight())
        run = getattr(self.desktop.game, 'run', None)
        if os.name == 'nt' and run is not None:
            try:
                focus = OwnedGameFocus(run)
                try:
                    bounds = focus.foreground_bounds() or bounds
                finally:
                    focus.close()
            except (OSError, ValueError, KeyError):
                pass  # The game can close while the ballot is being opened.
        ballot.update_idletasks()
        left, top, right, bottom = bounds
        x = left + max(0, (right - left - ballot.winfo_reqwidth()) // 2)
        y = top + max(0, (bottom - top - ballot.winfo_reqheight()) // 2)
        ballot.geometry(f'+{x}+{y}')
        ballot.deiconify()
        ballot.lift()

    def refresh_ballot(self, state, active):
        from desktop_launcher import ACCENT, BG, MUTED, PANEL, TEXT

        if state.get('phase') != 'voting' or not state.get('team') or not active:
            if self.ballot is not None:
                self.ballot.destroy()
                self.ballot = None
            self.ballot_key = None
            return
        round_id = state['round']
        key = (round_id, state['seconds'], state['selected'],
               tuple((option['id'], option['votes']) for option in state['options']))
        opening = self.ballot is None
        if opening:
            self.ballot = self.tk.Toplevel(self.root)
            self.ballot.withdraw()
            self.ballot.title('Vote for the next map')
            self.ballot.attributes('-topmost', True)
            self.ballot.resizable(False, False)
            self.ballot.protocol('WM_DELETE_WINDOW', self.ballot.withdraw)
            self.ballot.configure(bg=BG)
            self.ballot_message = self.tk.StringVar()
            self.tk.Label(self.ballot, text='Vote for the next map', font=('Segoe UI', 24, 'bold'),
                          bg=BG, fg=TEXT).pack(padx=32, pady=(24, 4))
            self.tk.Label(self.ballot, textvariable=self.ballot_message, font=('Segoe UI', 15),
                          bg=BG, fg=MUTED).pack(padx=32, pady=(0, 20))
            self.ballot_buttons = {}
            for option in state['options']:
                map_id = option['id']
                button = self.tk.Button(self.ballot, width=30, pady=12, font=('Segoe UI', 18, 'bold'),
                    bg=PANEL, fg=TEXT, activebackground=ACCENT, activeforeground=BG, relief='flat',
                    command=lambda choice=map_id: self.submit('vote', lambda: self.lobby.public_vote(round_id, choice)))
                button.pack(fill='x', padx=32, pady=(0, 12))
                self.ballot_buttons[map_id] = button
        if self.ballot_key != key:
            self.ballot_key = key
            self.ballot_message.set(f'{state["seconds"]} seconds left')
            for option in state['options']:
                selected = state['selected'] == option['id']
                prefix = '✓ ' if selected else ''
                self.ballot_buttons[option['id']].configure(text=f'{prefix}{option["label"]} ({option["votes"]})',
                    bg=ACCENT if selected else PANEL, fg=BG if selected else TEXT)
        if opening:
            self.center_ballot(self.ballot)

    def tick(self):
        ui = self.desktop
        if ui.closing:
            return
        game = ui.game
        active = ui.game_status not in ('idle', 'stopped', 'finished', 'failed')
        public = active and game is not None and game.role == 'public'
        try:
            while True:
                action, state, error = self.results.get_nowait()
                self.pending.discard(action)
                if error:
                    self.status.set(error)
                elif isinstance(state, dict):
                    self.state = state
                    label = self.lobby.map_label(state['map']) or state['map']
                    phase = state['phase']
                    summary = {'idle': 'Server asleep. Join to start it',
                               'loading': 'Preparing the server', 'playing': label,
                               'voting': 'Voting for the next map', 'traveling': 'Loading the next map'}[phase]
                    team_size = state.get('teamSize', 12)
                    if type(team_size) is not int or not 1 <= team_size <= 64:
                        team_size = 12
                    self.format_label.set(f'{team_size} vs. {team_size} · Bots fill open slots')
                    notice = state.get('switchNotice')
                    message = f'{summary} · {state["players"]}/{2 * team_size} players'
                    if isinstance(notice, str) and len(notice) <= 160:
                        message += '\n' + notice
                    self.status.set(state.get('error') or message)
        except queue.Empty:
            pass
        state = self.state
        if public and state.get('phase') == 'playing' and state.get('team'):
            current = game.public_round
            round_id = state.get('round')
            if ('switch' not in self.pending and current and current[0] == state.get('id')
                    and type(round_id) is int and round_id > current[1]):
                self.submit('continue', lambda: game.continue_public((current[0], round_id)))
        if public and ui.game_status != 'playing':
            self.status.set(ui.status.get())
        continuing = bool({'continue', 'switch'} & self.pending)
        joinable = state.get('phase') in ('idle', 'playing') or (
            isinstance(state.get('joinChoices'), dict) and state.get('phase') in ('loading', 'voting', 'traveling'))
        can_join = joinable and not active and not continuing and 'start' not in self.pending
        switch_controls = (public or continuing) and isinstance(state.get('switchChoices'), dict)
        can_switch = (public and ui.game_status == 'playing' and state.get('phase') == 'playing'
                      and type(state.get('round')) is int and not continuing)
        if 'switch' in self.pending or state.get('switchPending') is True:
            self.status.set('Switching teams. Waiting for your previous player to clear…')
        self.render_teams(state, can_join, can_switch=can_switch, switching_controls=switch_controls)
        self.leave.configure(state='normal' if public or continuing else 'disabled')
        self.refresh_ballot(state, public and ui.game_status == 'playing')
        now = time.monotonic()
        if now >= self.poll_at and (public or ui.current_panel == 'public'):
            self.poll_at = now + 2
            self.submit('poll', lambda: self.lobby.public_state(renew=public))
        self.root.after(150, self.tick)

class LauncherTips:
    """Present optional host messages without blocking the launcher event loop."""

    def __init__(self, tk, desktop, lobby, local, frame):
        from datetime import datetime, timezone
        from desktop_launcher import MUTED

        self.tk, self.desktop, self.lobby, self.frame = tk, desktop, lobby, frame
        self.clock = lambda: datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        self.messages = queue.Queue(maxsize=1)
        self.closed = threading.Event()
        self.document = {'version': 1, 'admin_messages': [], 'tips': []}
        self.render_key = None
        self.local_events = set()
        scope = hashlib.sha256(lobby.authority.encode()).hexdigest()[:24]
        self.path = local / ('tool-tips-seen-' + scope + '.json')
        try:
            stored = read_json(self.path, TOOL_TIPS_LIMIT)
            self.seen = dict.fromkeys(k for k in stored[-200:] if isinstance(k, str)) if isinstance(stored, list) else {}
        except (OSError, ValueError):
            self.seen = {}
        self.bg = frame.cget('bg')
        self.admin_region, self.admin = self.region()
        self.admin_region.pack(fill='x')
        self.tip_region, self.body = self.region()
        self.muted = MUTED
        threading.Thread(target=self.fetch, name='launcher-tool-tips', daemon=True).start()
        self.tick()

    def region(self):
        window = self.tk.Frame(self.frame, bg=self.bg)
        canvas = self.tk.Canvas(window, bg=self.bg, height=1, highlightthickness=0,
                                borderwidth=0)
        scrollbar = self.tk.Scrollbar(window, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side='left', fill='x', expand=True)
        content = self.tk.Frame(canvas, bg=self.bg)
        item = canvas.create_window(0, 0, window=content, anchor='nw')

        def resize(_event):
            height = content.winfo_reqheight()
            if height > 92:
                if not scrollbar.winfo_manager():
                    scrollbar.pack(side='right', fill='y')
            else:
                scrollbar.pack_forget()
                canvas.yview_moveto(0)
            if canvas.cget('height') != min(height, 92):
                canvas.configure(height=min(height, 92))
            canvas.configure(scrollregion=(0, 0, canvas.winfo_width(), height))

        content.bind('<Configure>', resize)
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(item, width=event.width))
        return window, content

    def fetch(self):
        while not self.closed.is_set():
            try:
                document = decode_tool_tips(self.lobby._request(TOOL_TIPS_ROUTE.removeprefix('/api/')))
            except (CommunityError, ValueError, OSError):
                document = {'version': 1, 'admin_messages': [], 'tips': []}
            try:
                self.messages.put_nowait(document)
            except queue.Full:
                pass
            self.closed.wait(30)

    def acknowledge(self, key):
        if key in self.seen:
            return
        self.seen[key] = None
        while len(self.seen) > 200:
            del self.seen[next(iter(self.seen))]
        try:
            write_json(self.path, list(self.seen))
        except OSError:
            pass

    def event(self, kind, target):
        if kind == 'open_tab' and target == 'settings':
            self.acknowledge('builtin-voice-settings')
        self.local_events.add((kind, target))
        for row in self.document['tips']:
            if row.get('ack') == kind and row.get('ack_target') == target:
                self.acknowledge(row['id'])

    def populate(self, frame, rows):
        for child in frame.winfo_children():
            child.destroy()
        for row in rows:
            color = row.get('color', self.muted)
            props = dict(text=row['text'], bg=self.bg, fg=color, justify='left',
                         anchor='w', wraplength=155, font=('Segoe UI', 9))
            if row.get('ack') == 'click':
                widget = self.tk.Button(frame, relief='flat', bd=0, cursor='hand2',
                                        padx=0, pady=0, activebackground=self.bg,
                                        activeforeground=color, command=lambda key=row['id']: self.acknowledge(key),
                                        **props)
            else:
                widget = self.tk.Label(frame, padx=0, pady=0, **props)
            widget.pack(fill='x', pady=(3, 1))

    def tick(self):
        if self.desktop.closing:
            self.closed.set()
            return
        try:
            self.document = self.messages.get_nowait()
        except queue.Empty:
            pass
        panel = {'lobbies': 'create_lobby', 'live': 'lobby_browser', 'public': 'public_ctf'}.get(
            self.desktop.current_panel, self.desktop.current_panel)
        settings = self.desktop.settings_window
        if settings is not None and settings.winfo_exists():
            panel = 'settings'
        self.event('open_tab', panel)
        for row in self.document['tips']:
            if row.get('ack') in ('open_tab', 'setting_changed') and (row['ack'], row['ack_target']) in self.local_events:
                self.acknowledge(row['id'])
        now = self.clock()

        def visible(row):
            return (row['id'] not in self.seen and (not row.get('starts') or row['starts'] <= now)
                    and (not row.get('expires') or now < row['expires']))

        admin = [row for row in self.document['admin_messages'] if visible(row)]
        tips = [row for row in self.document['tips'] if row.get('tab', 'all') in ('all', panel) and visible(row)]
        known = {row['id'] for row in self.document['tips']}
        if (self.lobby.proximity_supported and 'prox-voice-settings' not in known
                and 'builtin-voice-settings' not in self.seen):
            if panel == 'settings':
                self.acknowledge('builtin-voice-settings')
            else:
                tips.append({'id': 'builtin-voice-settings', 'text': 'Proximity voice controls are in Settings.',
                             'sticky': True, 'priority': 100})
        tips.sort(key=lambda row: (not row.get('sticky', False), row.get('tab', 'all') != 'all',
                                   -row.get('priority', 0)))
        key = (admin, tips)
        if key != self.render_key:
            self.render_key = key
            self.populate(self.admin, admin)
            self.populate(self.body, tips)
        self.desktop.root.after(600, self.tick)


def validate_player_invitation(invitation, *, local_test=False):
    if isinstance(invitation, dict) and 'enrollment_token' in invitation:
        return validate_group(invitation, local_test=local_test)
    return validate_connection(invitation, local_test=local_test)


def invitation_for_server(row, invitation, *, local_test=False):
    from server_directory import PROTOCOL_VERSION
    connection = validate_player_invitation(invitation, local_test=local_test)
    if (row['protocol'] != PROTOCOL_VERSION or connection['hostname'].lower() != row['hostname']
            or connection['public_address'] != row['address'] or connection['https_port'] != row['port']):
        raise ValueError('Choose an invitation for the selected server and protocol version.')
    return connection


def public_directory_connection(row, local, *, ssl_context=None, test_source=None):
    from server_directory import HEX_ID, PROTOCOL_VERSION
    registration = row.get('open_registration')
    ident = row['server_id']
    if (row['protocol'] != PROTOCOL_VERSION or not isinstance(ident, str) or HEX_ID.fullmatch(ident) is None
            or not isinstance(registration, dict) or set(registration) != {'udp_port'}):
        raise ValueError('This listing does not support open Public CTF registration.')
    path = local/'directory-public-devices'/(ident+'.json')
    with locked_state(path):
        if path.exists():
            saved = read_json(path, 4096)
            if not isinstance(saved, dict) or set(saved) != {'access_token'}:
                raise ValueError('Invalid saved Public CTF registration.')
            token = saved['access_token']
        else:
            token = secrets.token_urlsafe(32)
            write_json(path, {'access_token': token})
        connection = validate_connection({
            'format': 1, 'hostname': row['hostname'], 'public_address': row['address'], 'https_port': row['port'],
            'first_udp_port': registration['udp_port'], 'last_udp_port': registration['udp_port'], 'access_token': token,
        }, local_test=test_source is not None)
        client = DirectClient(connection, ssl_context=ssl_context, test_source=test_source)
        try:
            client.enroll_public_directory()
            caps = client.capabilities()
            if (caps.get('publicOnly') is not True or caps.get('publicCTF') is not True
                    or caps.get('gameClientReady') is not True):
                raise CommunityError('The host did not confirm Public CTF guest access.')
        finally:
            client.close()
    return connection


def load_server_directory(root, local):
    seed = root/'directory-seed.json'
    if seed.is_file():
        try:
            from server_browser import ServerDirectory
            return ServerDirectory(seed, local)
        except (ImportError, ValueError, OSError):
            logging.getLogger(__name__).warning('The Starter directory seed is unavailable.')
    return None


def choose_directory_connection(directory, local, row, browser, *, replace=False, intent=None, current=None, authorize=None):
    from tkinter import filedialog
    from server_directory import DirectoryError

    profile = local/'directory-invitations'/(row['server_id']+'.json') if row is not None else None
    saved = profile is not None and profile.exists()
    matching = None
    if current is not None and row is not None and not replace:
        try:
            matching = invitation_for_server(row, current)
        except ValueError:
            pass
    automatic = (row is not None and authorize is not None and not replace and not saved and not matching
                 and 'private_enrollment' in row)
    auto_register = (row is not None and not replace and not saved and not intent and not matching and not automatic
                     and 'open_registration' in row)
    if auto_register or automatic or matching:
        candidate = None
    elif saved and not replace:
        candidate = profile
    else:
        title = 'Choose the invitation for '+row['name'] if row is not None else 'Choose a host invitation'
        candidate = filedialog.askopenfilename(
            parent=browser.window, title=title,
            filetypes=[('Player invitation', '*.json')])
        if not candidate:
            return

    def check():
        try:
            if row is not None and directory.clock() >= row['expires_at']:
                raise DirectoryError('Refresh the listing before connecting.')
            if auto_register:
                connection = public_directory_connection(row, local)
            else:
                if automatic:
                    connection = authorize(row)
                else:
                    invitation = matching if matching else read_json(candidate, 16384)
                    connection = (invitation_for_server(row, invitation) if row is not None
                                  else validate_player_invitation(invitation))
                    if 'enrollment_token' in connection:
                        connection = enroll_group_connection(connection, local)
                client = DirectClient(connection)
                try:
                    caps = client.capabilities()
                    if not caps.get('gameClientReady'):
                        raise DirectoryError('This server does not support the current game client.')
                    if intent and (caps.get('publicOnly') or not caps.get(
                            'spectateEnabled' if intent[1] == 'spectate' else 'privateLobbyAdmission')):
                        raise DirectoryError('Use an invitation with access to this match.')
                finally:
                    client.close()
                if profile is not None:
                    with locked_state(profile):
                        write_json(profile, connection)
            if row is not None:
                try:
                    directory.connected(row['server_id'])
                except OSError:
                    logging.getLogger(__name__).warning('Could not save directory connection history.')
            return (connection, intent) if intent else connection
        except CommunityError as exc:
            raise DirectoryError(str(exc)) from exc

    browser.status.set('Connecting to the host…' if (auto_register or automatic) else 'Checking the invitation and server…')
    browser.submit('connect', check)


def browse_for_server(window, directory, local, *, on_ready=None):
    from server_browser import ServerBrowserWindow

    chosen = None

    def connected(connection):
        nonlocal chosen
        chosen = connection
        browser.window.destroy()

    browser = ServerBrowserWindow(window, directory,
        connect=lambda row, view, **opts: choose_directory_connection(directory, local, row, view, **opts),
        on_connected=connected)
    if on_ready is not None:
        browser.window.update_idletasks()
        on_ready()
    window.wait_window(browser.window)
    return chosen


def add_server_directory(gui, directory, local, on_connected, current=None, *, root=None):
    from server_browser import ServerBrowserWindow

    browser = None
    message = 'Leave the current lobby or game before changing servers.'
    auto_access = root is not None and (root/'coordinator.txt').is_file()

    def authorize(row):
        from regional_player_access import authorize_host, coordinator_connection
        primary = coordinator_connection(root,local,current,validate_connection,group_connection)
        return authorize_host(row,local,primary=primary,client_factory=DirectClient,validate=validate_connection)

    def can_change_host():
        if gui.closing or gui.room or gui.watch_id or gui.controls_busy:
            return False
        if gui.public_panel is not None and {'start', 'continue', 'switch'} & gui.public_panel.pending:
            return False
        phase = gui.game.snapshot()['status'] if gui.game is not None else gui.game_status
        return phase in ('idle', 'stopped', 'finished', 'failed')

    def show_directory():
        nonlocal browser
        if browser is not None and browser.window.winfo_exists():
            browser.window.lift()
            return

        def select(row, view, *, replace=False, intent=None):
            if can_change_host():
                choose_directory_connection(directory, local, row, view, replace=replace, intent=intent,
                                            current=current if current is not None and not gui.lobby.public_only else None,
                                            authorize=authorize if auto_access else None)
            else:
                view.status.set(message)

        def connected(connection):
            if can_change_host():
                on_connected(connection)
                gui.close()
            else:
                browser.status.set(message)
                browser.render()
                browser.poll_handle = browser.window.after(120, browser.poll)

        browser = ServerBrowserWindow(gui.root, directory, connect=select, on_connected=connected)

    if current is None or gui.lobby.public_only:
        gui.button(gui.sidebar, 'Community servers', show_directory, False).pack(fill='x', padx=18, pady=(6, 0))
        return
    from regional_lobby_hosts import HostChoice, install_picker

    def probe(host):
        connection = host.connection or authorize(host.row)
        client = DirectClient(connection)
        try:
            return HostChoice(host.label,connection,host.row),client.capabilities()
        finally:
            client.close()

    install_picker(gui,directory,local,current,on_connected,invitation_for_server,probe,can_change_host,
                   show_directory,auto_access=auto_access)


def main(root=ROOT, *, on_ready=None, weapon_directory=None):
    connection = None
    while True:
        connection = run_starter(root, on_ready=on_ready, weapon_directory=weapon_directory, selected=connection)
        if connection is None:
            return
        on_ready = None


def run_starter(root, *, on_ready=None, weapon_directory=None, selected=None):
    import tkinter as tk
    from tkinter import filedialog,messagebox
    from desktop_launcher import APP_TITLE, Desktop
    from startup_paths import installation_options
    from client_support import discover_game
    from map_sync import MapSync
    from steam_identity import read_steam_name
    local=pathlib.Path(os.environ.get('LOCALAPPDATA',pathlib.Path.home()))/'Tribes3DirectStarter'
    local.mkdir(parents=True,exist_ok=True);saved=local/'connection.json'
    chooser=tk.Tk();chooser.withdraw()
    lobby = source = None
    from regional_lobby_hosts import CreateLobby, resume_create
    match_intent = create_intent = None
    if isinstance(selected, tuple):
        selected, intent = selected
        if isinstance(intent, CreateLobby):
            create_intent = intent
        else:
            match_intent = intent
    directory = load_server_directory(root, local)
    try:
        try:
            try:
                game,workspace=installation_options();source=discover_game(game)
            except RuntimeError as exc:
                # Steam discovery reports a missing or ambiguous game as RuntimeError.
                raise ValueError(str(exc)) from exc
            if selected is not None:
                connection=selected
            elif (root/GROUP_FILE).exists():
                connection=group_connection(root,local)
            else:
                from regional_player_access import known_primary_connection
                migrated = known_primary_connection(root,local,validate_connection) if not saved.exists() else None
                if migrated is None and not saved.exists():
                    filename=filedialog.askopenfilename(title='Choose the player invitation JSON sent by your host',filetypes=[('Player invitation','*.json')])
                    if filename:
                        write_json(saved,validate_connection(read_json(filename,16384)))
                connection=validate_connection(read_json(saved,16384)) if saved.exists() else migrated
            if connection is not None:
                lobby=DirectClient(connection, proximity_settings=local/'proximity-voice.json')
                try:lobby.capabilities()
                except CommunityError:
                    lobby.close()
                    lobby=None
                    messagebox.showerror('Direct host connection','Could not open the lobby. Ask the host to check your access, certificate and TCP forwarding.')
        except (OSError, ValueError, CommunityError) as exc:
            if lobby is not None:
                lobby.close()
            lobby=None
            messagebox.showerror('Direct Starter setup',str(exc))
        if lobby is None and directory is not None and source is not None:
            return browse_for_server(chooser, directory, local, on_ready=on_ready)
    finally:
        chooser.destroy()
    if lobby is None:
        # A canceled invitation or unreachable host does not invalidate the update.
        if on_ready is not None:
            on_ready()
        return
    class DirectDesktop(Desktop):
        directory_match = match_intent
        public_panel = None
        armor_panel = None

        def show_panel(self, name):
            if self.closing:
                return
            if hasattr(self, 'tool_tips'):
                tab = {'lobbies': 'create_lobby', 'live': 'lobby_browser', 'public': 'public_ctf'}.get(name, name)
                self.tool_tips.event('open_tab', tab)
            if self.armor_panel is not None:
                self.armor_panel.panel.pack_forget()
            if self.public_panel is not None:
                self.public_panel.panel.pack_forget()
            if self.maps_panel is not None:
                self.maps_panel.pack_forget()
            if name == 'armor' and self.armor_panel is not None:
                self.current_panel = 'armor'
                self.lobby_panel.pack_forget()
                self.live_panel.pack_forget()
                self.armor_panel.panel.pack(side='left', fill='both', expand=True, padx=32, pady=28)
                self.armor_panel.open()
                return
            if self.public_panel is not None:
                if name == 'public' or (lobby.public_only and name != 'maps'):
                    self.current_panel = 'public'
                    self.lobby_panel.pack_forget()
                    self.live_panel.pack_forget()
                    self.public_panel.panel.pack(side='left', fill='both', expand=True, padx=32, pady=28)
                    return
            super().show_panel(name)

        def render_live_matches(self, matches):
            super().render_live_matches(matches)
            if self.directory_match is None:
                return
            match_id, operation = self.directory_match
            self.directory_match = None
            row = self.live_targets.get(match_id)
            if row is None or not row.get('canSpectate' if operation == 'spectate' else 'canJoin'):
                self.live_status.set('The host is no longer admitting players for that action.')
                return
            self.live_list.selection_set(match_id)
            self.live_list.see(match_id)
            self.render_live_controls()
            self.root.after_idle(self.spectate_selected if operation == 'spectate' else self.join_live_selected)

        def refresh_voice_notice(self):
            enabled = lobby.proximity_enabled.is_set()
            self.voice_notice.configure(text='On' if enabled else 'Off',
                                        fg='#80e6bd' if enabled else '#ffaaaa')

        def show_settings(self):
            if hasattr(self, 'tool_tips'):
                self.tool_tips.event('open_tab', 'settings')
            previous = self.settings_window
            super().show_settings()
            window = self.settings_window
            if window is previous or not lobby.proximity_supported:
                return
            from desktop_launcher import BG, MUTED, TEXT
            self.label(window, 'Proximity voice', 16, True).pack(anchor='w', pady=(14, 4))
            row = tk.Frame(window, bg=BG)
            row.pack(anchor='w')
            enabled = tk.BooleanVar(window, value=lobby.proximity_enabled.is_set())
            key = tk.StringVar(window, value=f'Change key ({PTT_KEY_NAMES[lobby.proximity_key]})')

            def toggle():
                lobby.set_proximity_voice(enabled.get())
                self.refresh_voice_notice()
                if hasattr(self, 'tool_tips'):
                    self.tool_tips.event('setting_changed', 'proximity_voice')

            def save_key(value):
                lobby.bind_proximity_key(value)
                key.set(f'Change key ({PTT_KEY_NAMES[lobby.proximity_key]})')

            tk.Checkbutton(row, text='Enable proximity voice', variable=enabled, command=toggle,
                           bg=BG, fg=TEXT, activebackground=BG, activeforeground=TEXT,
                           selectcolor='#20374a').pack(side='left')
            button = self.button(row, 'Change key', lambda: choose_proximity_key(window, save_key), False)
            button.configure(textvariable=key)
            button.pack(side='left', padx=(12, 0))
            detail = tk.Label(window, bg=BG, fg=MUTED, anchor='w')
            detail.pack(anchor='w', pady=(6, 0))

            pending = None

            def refresh_detail():
                nonlocal pending
                detail.configure(text=lobby.proximity_status)
                pending = detail.after(250, refresh_detail)

            detail.bind('<Destroy>', lambda _event: detail.after_cancel(pending) if pending else None)
            refresh_detail()

        def close(self):
            if hasattr(self, 'tool_tips'):
                self.tool_tips.closed.set()
            try:super().close()
            finally:lobby.close()

    chosen = []
    try:
        window=tk.Tk();window.title(APP_TITLE)
        map_sync=MapSync(lobby,root,workspace)
        factory=lambda current:DirectGame(current,root,source,workspace,workspace/'direct-desktop-control',map_sync=map_sync)
        gui=DirectDesktop(window,lobby,factory,
                          steam_name_loader=lambda:read_steam_name(source,root/'base-game-manifest.json'),
                          map_sync=map_sync)
        if lobby.public_supported:
            gui.public_panel = PublicCTFPanel(tk, gui, lobby)
            gui.show_panel('public' if lobby.public_only else 'lobbies')
        if lobby.armor_supported:
            gui.armor_panel = ArmorPanel(tk, gui, lobby, model_directory=root/'armor-models',
                                         weapon_directory=weapon_directory or local/'weapon-library')
        if directory is not None:
            add_server_directory(gui, directory, local, chosen.append, connection, root=root)
        if gui.settings_nav is not None:
            gui.settings_nav.pack_forget()
            gui.settings_nav.pack(fill='x', padx=18, pady=(6, 0))
        sidebar_bg = '#0d1927'
        tips = tk.Frame(gui.sidebar, bg=sidebar_bg)
        tips.pack(fill='x', padx=20, pady=(16, 0))
        gui.label(tips, 'Tool Tips', 10, True, bg=sidebar_bg).pack(anchor='w')
        gui.tool_tips = LauncherTips(tk, gui, lobby, local, tips)
        if lobby.proximity_supported:
            voice = tk.Frame(tips, bg=sidebar_bg)
            voice.pack(anchor='w', pady=(5, 0))
            gui.label(voice, 'Proximity voice', 9, bg=sidebar_bg).pack(side='left')
            gui.voice_notice = gui.label(voice, '', 9, True, bg=sidebar_bg)
            gui.voice_notice.pack(side='left', padx=(5, 0))
            gui.refresh_voice_notice()
        gui.tool_tips.tip_region.pack(fill='x')
        if gui.settings_nav is not None:
            tk.Button(tips, text='Key Bindings Import in Settings', command=gui.show_settings,
                      bg=sidebar_bg, fg='#9fb3c6', activebackground=sidebar_bg, activeforeground='#eff7ff',
                      relief='flat', bd=0, padx=0, pady=2, anchor='w', cursor='hand2',
                      font=('Segoe UI', 9)).pack(anchor='w')
        window.protocol('WM_DELETE_WINDOW',gui.close)
        if on_ready is not None:
            window.update_idletasks()
            on_ready()
        if create_intent:
            window.after_idle(lambda:resume_create(gui,create_intent))
        elif match_intent:
            window.after_idle(lambda: gui.show_panel('live'))
        else:
            window.after_idle(gui.show_connection_info_once)
        window.mainloop()
    finally:
        lobby.close()
    if chosen and getattr(gui, 'close_worker', None) is not None:
        gui.close_worker.join(8)
    return chosen[0] if chosen else None

def change_invitation():
    import tkinter as tk
    from tkinter import filedialog,messagebox
    root=tk.Tk();root.withdraw()
    try:
        if (ROOT/GROUP_FILE).exists():
            messagebox.showinfo('Group Starter','This Starter uses its bundled host. To switch hosts, open the Starter ZIP prepared by the other host.')
            return
        filename=filedialog.askopenfilename(title='Choose the new player invitation',filetypes=[('Player invitation','*.json')])
        if filename:
            d=validate_connection(read_json(filename,16384));p=pathlib.Path(os.environ.get('LOCALAPPDATA',pathlib.Path.home()))/'Tribes3DirectStarter/connection.json'
            write_json(p,d);messagebox.showinfo('Invitation saved','Close any other Direct Starter window, then reopen Direct Starter.')
    except Exception as exc:messagebox.showerror('Invitation',str(exc))
    finally:root.destroy()

if __name__=='__main__':main()
