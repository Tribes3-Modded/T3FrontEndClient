"""Separate direct-host Starter entry with local per-device credentials."""
from collections import deque
from contextlib import closing, contextmanager
from dataclasses import dataclass
import ctypes as C
from ctypes import wintypes as W
import hashlib
import http.client
import json
import os
import pathlib
import queue
import re
import secrets
import shutil
import socket
import ssl
import tempfile
import threading
import time
from direct_network import (ENDPOINT_FIELDS, ENROLL_ROUTE, GROUP_FILE, MATCH_SLOT_LIMIT, MATCH_UDP_BASES,
                            MAX_DEVICES, TOKEN, UdpClient, UDP_GRANT_HEADER, UDP_GRANT_RELATIVE,
                            VoiceFrames, VOICE_AUDIO, VOICE_FRAME_BYTES, VOICE_KEEPALIVE, VOICE_PROTOCOL,
                            VOICE_RELEASE, VOICE_ROUTE, VOICE_SAMPLE_RATE,
                            locked_state, read_json, server_display_identity, valid_public_address,
                            validate_endpoint, validate_group, write_json)
from direct_network import TOOL_TIPS_ROUTE, TOOL_TIPS_LIMIT, decode_tool_tips, write_json
from community_transport import (CommunityClient, CommunityConnectionError, CommunityError, PinnedHTTPSConnection,
                                 PUBLIC_QUEUE, PUBLIC_QUEUE_FIELD, PUBLIC_QUEUE_NEXT_MAP, PUBLIC_QUEUE_NO_SEAT,
                                 PUBLIC_QUEUE_OFFERED, PUBLIC_QUEUE_STATES, validated_projectile_settings)
from armor_viewport import ArmorViewport, decode_model, read_model
# FIX(vehicle-pad-fleet) #258, #785
# Depends on: the verified Direct announcement naming the full station and vehicle pair.
from asset_pack_contract import vehicle_session
from community_game import CommunityGame, PublicJoinCancelled
from player_names import display_name
from player_profile import (CHAMPION_WEAPON_SKINS, THUMPER_WEAPON_SKINS, WEAPON_LOADOUT_FILE, WEAPON_SKINS,
                            available_thumper_weapon_skins,
                            available_champion_weapon_skins, available_weapon_skins, has_weapon_skin,
                            load_weapon_loadout, weapon_library_directories, weapon_skin_choices, with_weapon_skins)
from dynamic_destination import DIRECT_BRIDGE_POLICY

ROOT=pathlib.Path(__file__).resolve().parent
DEFAULT_PTT_KEY = 0x78  # F9
PTT_MOUSE_NAMES = {
    0x01: 'Mouse 1', 0x02: 'Mouse 2', 0x04: 'Mouse 3', 0x05: 'Mouse 4', 0x06: 'Mouse 5',
}
PTT_KEY_NAMES = {
    **PTT_MOUSE_NAMES,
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


def read_proximity_settings(path):
    if path is None:
        return DEFAULT_PTT_KEY, True
    try:
        settings = read_json(path, 1024)
    except FileNotFoundError:
        return DEFAULT_PTT_KEY, True
    except (OSError, ValueError):
        return DEFAULT_PTT_KEY, False
    if not isinstance(settings, dict):
        return DEFAULT_PTT_KEY, False
    key = settings.get('key')
    if type(key) is not int or key not in PTT_KEY_NAMES:
        key = DEFAULT_PTT_KEY
    # Old profiles stored only a binding. Never unmute on a malformed flag.
    return key, settings.get('enabled', type(settings.get('key')) is int) is True


def choose_proximity_key(parent, save):
    import tkinter as tk
    # FIX(starter-window-look) #811
    # Depends on: desktop_launcher's themed_window, themed_label, themed_button and show_over.
    from desktop_launcher import BG, show_over, themed_button, themed_label, themed_window

    dialog = themed_window(parent, 'Push-to-talk binding')
    prompt = tk.StringVar(dialog, 'Press a keyboard key or choose a mouse button. Esc cancels.')
    themed_label(dialog, textvariable=prompt, wraplength=300).pack(anchor='w', pady=(0, 14))

    def apply_binding(key):
        try:
            save(key)
        except OSError:
            prompt.set('Could not save the binding. Choose it again to retry.')
        else:
            dialog.destroy()

    def capture(event):
        if event.keysym == 'Escape':
            dialog.destroy()
        elif event.keycode not in PTT_KEY_NAMES:
            prompt.set('Press a key such as Space or F9, or choose a mouse button.')
        else:
            apply_binding(event.keycode)
        return 'break'

    mouse_buttons = tk.Frame(dialog, bg=BG)
    mouse_buttons.pack(anchor='w')
    for key, label in PTT_MOUSE_NAMES.items():
        themed_button(mouse_buttons, label, lambda key=key: apply_binding(key), False).pack(side='left', padx=(0, 8))

    dialog.bind('<KeyPress>', capture)
    show_over(dialog, parent)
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
    def __init__(self, run, *, retail_session=None):
        # FIX(vehicle-retail-focus) backend #926
        # Depends on: the same PID, image, running Job and foreground checks for
        # both a dedicated match process and a menu process travelling in place.
        if retail_session is not None:
            record, executable = retail_session.vehicle_execution(run)
        else:
            record = json.loads((run / 'execution/execution.json').read_bytes())
            executable = run / 'game/Topaz/Binaries/Win64/TribesRivals.exe'
            if pathlib.Path(record['argv'][0]) != executable:
                from client_preparation import stable_session_executable
                executable = stable_session_executable(ROOT, run, record)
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

class UnlistedConnection(dict):
    """In-memory only. Never write this session into the server directory."""


class DirectClient(CommunityClient):
    address_error = 'A direct host must have a public IPv4 address.'
    reconnect_requires_new_game = True
    local_host = False

    @staticmethod
    def accepts_server_address(address):
        return address.is_global and not address.is_multicast

    def __init__(self,connection,*,ssl_context=None,test_source=None,proximity_settings=None):
        d=validate_connection(connection,local_test=self.local_host or test_source is not None)
        super().__init__(d['hostname'],d['https_port'],d['public_address'],dict(DIRECT_BRIDGE_POLICY),
                         ssl_context=ssl_context,test_source=test_source)
        self.unlisted = isinstance(connection, UnlistedConnection)
        if self.unlisted:
            d = UnlistedConnection(d)
        self.connection=d;self.access_token=d['access_token'];self.direct_session=secrets.token_hex(16);self.proxies={}
        # This Starter builds asset pack collision (asset_packs.py, #614), so it says which release it is.
        from asset_packs import starter_release
        self.starter_release = starter_release(ROOT)
        self.proximity_supported = False
        self.proximity_enabled = threading.Event()
        self.proximity_settings = proximity_settings
        self.proximity_key, enabled = read_proximity_settings(proximity_settings)
        self._apply_proximity_voice(enabled)
        self.public_supported = self.public_only = False
        self.public_queue_supported = False
        self.armor_supported = False
        self.skin_studio_supported = self.can_share_designs = False
        self.official_skins = ()
        self.weapon_finishes_supported = False
        self.pug_supported = False
        self.career_supported = False
        self.shared_ranked_supported = False
        self.career_boards = False
        self.career_bests = False
        self.career_speed = False
        self.career_life = False
        self.career_seasons = False
        self.career_filters = False
        self.career_bots = False
        self.career_base_stats = False
        self.career_midairs = False
        self.career_distance = False
        self.pug_discord_supported = False
        self.public_transport_state = None
        self._lobby_ping_sample = None
        self.announced_server_label = None

    def lobby_ping_ms(self):
        """Sample the network round trip to the pinned lobby socket."""
        with self.lock:
            now = time.monotonic()
            sample = self._lobby_ping_sample
            if sample is not None and now - sample[0] < 15:
                return sample[1]

            source = (self.test_source, 0) if self.test_source else None
            started = time.perf_counter()
            try:
                with socket.create_connection((self.server_address, self.port), timeout=1,
                                              source_address=source):
                    ping = max(1, round((time.perf_counter() - started) * 1000))
            except OSError:
                ping = None
            self._lobby_ping_sample = (now, ping)
            return ping

    def capabilities(self):
        caps = super().capabilities()
        self.apply_direct_capabilities(caps)
        return caps

    def apply_direct_capabilities(self, caps):
        if self.unlisted:
            from code_sets import running_release, server_release
            release = running_release(ROOT)
            if not release or release['channel'] != 'test' or server_release(caps) != release or caps.get('careerStats'):
                raise CommunityError('Direct join requires the same Dev release and no shared stats.')
        identity = server_display_identity(caps.get('serverIdentity'))
        self.announced_server_label = f'{identity["name"]} ({identity["region"]})' if identity is not None else None
        self.proximity_supported = os.name == 'nt' and caps.get('proximityVoice') == VOICE_PROTOCOL
        self.public_supported = caps.get('publicCTF') is True
        self.public_only = self.public_supported and caps.get('publicOnly') is True
        # The waiting line for a full public round (#982): only on hosts that advertise it.
        self.public_queue_supported = self.public_supported and caps.get(PUBLIC_QUEUE) == 1
        self.armor_supported = caps.get('armorSuits') == 1
        self.skin_studio_supported = type(caps.get('skinStudio')) is int and caps['skinStudio'] == 1
        self.can_share_designs = self.skin_studio_supported and caps.get('canShareDesigns') is True
        ids = caps.get('officialSkins')
        self.official_skins = tuple(ids) if (self.skin_studio_supported and isinstance(ids, list)
                                             and len(ids) <= 128 and all(isinstance(i, str) for i in ids)) else ()
        self.weapon_finishes_supported = type(caps.get('weaponFinishes')) is int and caps['weaponFinishes'] == 1
        self.pug_supported = caps.get('rankedPug') == 1 and not self.public_only
        self.career_supported = caps.get('careerStats') == 1
        boards = caps.get('careerBoards')
        self.career_boards = self.career_supported and type(boards) is int and boards == 1
        bests = caps.get('careerBests')
        self.career_bests = self.career_boards and type(bests) is int and bests == 1
        filters = caps.get('careerFilters')
        self.career_filters = self.career_boards and type(filters) is int and filters == 1
        seasons = caps.get('careerSeasons')
        self.career_seasons = self.career_boards and type(seasons) is int and seasons == 1
        bots = caps.get('careerBots')
        self.career_bots = self.career_boards and type(bots) is int and bots == 1
        base_stats = caps.get('careerBaseStats')
        self.career_base_stats = self.career_boards and type(base_stats) is int and base_stats == 1
        midairs = caps.get('careerMidairs')
        self.career_midairs = self.career_boards and type(midairs) is int and midairs == 1
        distance = caps.get('careerDistance')
        self.career_distance = self.career_boards and type(distance) is int and distance == 1
        life = caps.get('careerLife')
        self.career_life = self.career_boards and type(life) is int and life == 1
        speed = caps.get('careerSpeed')
        self.career_speed = self.career_boards and type(speed) is int and speed == 1
        ranked_version = caps.get('careerRankedStats')
        self.shared_ranked_supported = self.career_supported and type(ranked_version) is int and ranked_version == 1
        self.pug_discord_supported = self.pug_supported and caps.get('rankedPugDiscord') == 1

    def armor_suits(self, **data):
        return self._request('armor-suits', data, use_lobby_token=False)

    def weapon_finishes(self, match_id, *, watch_id=None, update=False, finish=None,
                        studio=False, designs=None, round_id=None):
        options = {}
        if studio:
            if not self.skin_studio_supported or (watch_id is not None and (designs is not None or round_id is not None)):
                raise CommunityError('This session cannot publish designs.')
            options['studio'] = True
            if designs is not None:
                from skin_contract import validate_designs
                options['designs'] = validate_designs(designs)
            if round_id is not None:
                options['round'] = round_id
        if watch_id is not None:
            with self.lock:
                token = self._watch_tokens.get(watch_id)
            if token is None:
                raise CommunityError('No observer session is available.', 'spectator_session_invalid')
            return self._request('spectator-weapon-finishes', {'watchId': watch_id, **options},
                                 spectator_token=token, use_lobby_token=False)
        data = {'matchId': match_id, **options}
        if update:
            data['finish'] = finish
        return self._request('weapon-finishes', data, use_lobby_token=False)

    def career(self, **data):
        return self._request('career-stats', data, use_lobby_token=False)

    def shared_ranked(self, **data):
        return self._request('ranked-career-stats', data, use_lobby_token=False)

    def pug(self, action, **data):
        response = self._request('pug-' + action, data, use_lobby_token=False)
        if action == 'stats':
            return response
        state = response.get('pug')
        if not isinstance(state, dict) or state.get('requiredPlayers') != 14:
            raise CommunityError('The host returned invalid ranked PUG status.')
        return state

    def pug_target(self, room_id, game):
        response = self._request('pug-target', {'room': room_id}, use_lobby_token=False)
        target = response.get('target')
        return self._validated_target(target, game['map'])

    def _public(self, action, **data):
        response = self._request('public-' + action, data, use_lobby_token=False)
        if action == 'leave':
            return response
        state = response.get('public')
        if not isinstance(state, dict) or state.get('phase') not in ('idle', 'loading', 'playing', 'voting', 'traveling'):
            raise CommunityError('The host returned invalid public lobby status.')
        place = state.get(PUBLIC_QUEUE_FIELD)
        if place is not None and not (isinstance(place, dict) and place.get('state') in PUBLIC_QUEUE_STATES
                                      and type(place.get('position')) is int and type(place.get('length')) is int
                                      and 1 <= place['position'] <= place['length'] <= 64):
            raise CommunityError('The host returned an invalid public queue status.')
        return state

    def public_queue(self, name):
        """Join the public lobby, or wait in its line when the round is full (#982)."""
        return self._public('join', name=name, queue=True)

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
                raise CommunityError(state.get('error') or 'The public lobby is preparing the next map. Try joining again.')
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

    def public_target(self, *, cancelled=None):
        # A cold Public CTF round can take two to three minutes to admit players.
        deadline = time.monotonic() + 180
        while True:
            if cancelled is not None and cancelled():
                raise PublicJoinCancelled('Public lobby join cancelled.')
            state = self.public_state()
            if cancelled is not None and cancelled():
                raise PublicJoinCancelled('Public lobby join cancelled.')
            if state.get('target'):
                with self.lock:
                    target = self._validated_target(state['target'], state.get('map'), public=True)
                    self.public_transport_state = (state['id'], state['round'])
                    return dict(target, publicRound=self.public_transport_state)
            if not state.get('team') or time.monotonic() >= deadline:
                raise CommunityError(state.get('error') or 'Your public match seat was not ready. Try joining again.')
            time.sleep(1)

    def public_projectile_settings(self, match_id, round_id, settings):
        with self.lock:
            response = self._request('public-projectile-settings', {
                'matchId': match_id, 'round': round_id, 'settings': validated_projectile_settings(settings),
            }, use_lobby_token=False)
            if type(response.get('round')) is not int or response['round'] != round_id:
                raise CommunityError('The projectile settings belong to another public round.')
            return self._projectile_reply(response, match_id)

    def public_mode_vote(self, match_id, round_id, proposal, choice):
        return self._public('mode-vote', matchId=match_id, round=round_id, proposal=proposal, choice=choice)

    def public_vote(self, round_id, map_id):
        return self._public('vote', round=round_id, map=map_id)

    def public_leave(self):
        self._public('leave')

    def set_proximity_voice(self, enabled):
        # Mute immediately even if the disk is full. Never enable on a failed save.
        if not enabled:
            self._apply_proximity_voice(False)
        if self.proximity_settings is not None:
            write_json(self.proximity_settings, {'key': self.proximity_key, 'enabled': enabled})
        if enabled:
            self._apply_proximity_voice(True)

    def _apply_proximity_voice(self, enabled):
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
            write_json(self.proximity_settings, {'key': key, 'enabled': self.proximity_enabled.is_set()})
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
            **({'X-Match-Net-Rate': str(self.network_budget)} if getattr(self, 'network_budget', 0) else {}),
        })

    def begin_game_attempt(self):
        """Use a new admission and native socket for each owned game process."""
        with self.lock:
            self.close()
            # FIX(direct-network-budget) #802
            # Depends on: a fresh Direct session for each join. The server only reads this at UDP admission.
            from player_profile import load_network_budget
            self.network_budget = load_network_budget()
            self.network_budget_note = ''
            self.direct_session = secrets.token_hex(16)
            self.public_transport_state = None

    def vehicle_sender(self, target):
        """Bind to one player's local proxy. Never send a prior game's action under new credentials."""
        from copy import copy
        from vehicle_actions import valid_action, valid_id
        match = target.get('matchId')
        with self.lock:
            if (not valid_id(match) or target.get('role', 'player') != 'player'
                    or not vehicle_session(target.get('assetPacks'))
                    or len(self.proxies) != 1):
                return None
            key, proxy = next(iter(self.proxies.items()))
            grant = proxy.grant.get('id')
            if (not valid_id(grant) or key != (match, grant) or proxy.grant.get('matchId') != match
                    or target.get('endpoint') != '127.0.0.1:' + str(proxy.port)
                    or getattr(proxy, 'vehicle_session', None) != self.direct_session):
                return None
            # _request reads its session and authorization headers at send time.
            # Pin those attributes without holding the lobby lock over network I/O.
            bound = copy(self)

        def send(action, instance):
            if not valid_action(action, instance):
                return False
            # FIX(grav-cycle-gun) backend #926: a release of the Grav Cycle's trigger takes the fire route and sequence.
            # Depends on: the host's relay accepting 'stop' there (an older one turns it down, which ends nothing).
            firing = action in ('fire', 'stop')
            started = time.monotonic()
            with self.lock:
                if (self.proxies.get(key) is not proxy or self.direct_session != bound.direct_session
                        or proxy.vehicle_session != bound.direct_session or proxy.stop.is_set()
                        or proxy.clock() >= proxy.deadline or proxy.grant.get('id') != grant
                        or proxy.grant.get('matchId') != match):
                    return False
                if firing:
                    if proxy.vehicle_fire_seq >= 2147483647 or time.monotonic() - started > .25:
                        return None
                    proxy.vehicle_fire_seq += 1
                    seq = proxy.vehicle_fire_seq
                else:
                    if proxy.vehicle_seq >= 2147483647:
                        return False
                    proxy.vehicle_seq += 1
                    seq = proxy.vehicle_seq
            try:
                route = 'vehicle-fire' if firing else 'vehicle-action'
                response = bound._request(route, dict(matchId=match, grant=grant, action=action,
                                                     instance=instance, seq=seq), use_lobby_token=False)
            except CommunityError:
                # Acceptance is uncertain. Never retry the action or echo a server error.
                return None
            if isinstance(response, dict) and set(response) == {'accepted'} and response['accepted'] is True:
                return True
            return None

        return send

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
        if not self.local_host and not self.unlisted and first in MATCH_UDP_BASES and last < first + MATCH_SLOT_LIMIT:
            allowed_ports = tuple(range(base, base + MATCH_SLOT_LIMIT) for base in MATCH_UDP_BASES)
        remote = isinstance(match, dict) and match.get('communityHost') is True and not public and not spectator
        if remote:
            if self.unlisted:
                raise CommunityError('An unlisted server cannot redirect this match.')
            if self.local_host:
                raise CommunityError('This local host cannot hand off to another server.')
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
                except (TypeError,ValueError,OSError)as exc:raise CommunityError('UDP match admission could not be opened.')from exc
                proxy.community_host = remote
                proxy.vehicle_seq = 0
                proxy.vehicle_fire_seq = 0
                self.proxies[key]=proxy
            # Only a directly admitted player can submit a vehicle action on this host.
            enabled = (not spectator and not public and not remote and not proxy.community_host
                       and match.get('role', 'player') == 'player'
                       and vehicle_session(target.get('assetPacks')))
            proxy.vehicle_session = self.direct_session if enabled else None
            requested = getattr(self, 'network_budget', 0)
            if requested and not spectator and not existing_only:
                accepted = match.get('networkBudget')
                if not remote and type(accepted) is int and requested <= accepted and accepted in (500000, 750000):
                    target['networkBudget'] = accepted
                    self.network_budget_note = f'Last join used a host budget of {accepted // 1000} KB/s.'
                else:
                    self.network_budget_note = 'Last join used the host default. This host did not accept a lower rate.'
            return dict(target,endpoint='127.0.0.1:'+str(proxy.port))

    def close(self):
        with self.lock:
            for proxy in self.proxies.values():proxy.close()
            self.proxies.clear()

class LocalDirectClient(DirectClient):
    """A private Starter-owned connection with its own trust and device identity."""

    local_host = True
    address_error = 'Local Play must use the loopback address.'

    @staticmethod
    def accepts_server_address(address):
        return str(address) == '127.0.0.1'

    def __init__(self, session, *, proximity_settings=None):
        session = pathlib.Path(session).resolve(strict=True)
        path = session/'connection.json'
        certificate = session/'local-host.pem'
        if path.resolve(strict=True) != path or certificate.resolve(strict=True) != certificate:
            raise ValueError('Invalid Local Play session files.')
        connection = validate_connection(read_json(path, 16384), local_test=True)
        if (connection['hostname'] != 'localhost' or connection['public_address'] != '127.0.0.1'
                or connection['https_port'] < 1024 or connection['first_udp_port'] != connection['last_udp_port']):
            raise ValueError('Invalid Local Play host identity.')
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cafile=str(certificate))
        context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        super().__init__(connection, ssl_context=context, proximity_settings=proximity_settings)


def take_local_play_request(environ=os.environ):
    """The launch's --local-play request (#1085), taken once so a later restart of this window does not repeat it."""
    from release_channel import LOCAL_PLAY_ENV
    text = environ.pop(LOCAL_PLAY_ENV, None)
    if not text:
        return None
    try:
        request = json.loads(text)
    except ValueError:
        request = None
    if isinstance(request, dict):
        request.setdefault('score', None)  # a request from before --score
    if not isinstance(request, dict) or set(request) != {'map', 'mode', 'bots', 'score', 'start'}:
        print('Local Play start options ignored: unreadable request.')
        return None
    return request


def listed(names, limit=12):
    names = sorted(names, key=str.casefold)
    shown = ', '.join(names[:limit])
    return shown + (f' and {len(names) - limit} more' if len(names) > limit else '')


def check_local_play_request(request, maps, caps):
    """The map id and mode for a Local Play request, checked against what this local host offers (#1085).

    ``maps`` is the host's installed map list {id: name}. A wrong map or mode raises CommunityError naming what
    is allowed, before any lobby is made."""
    from community_transport import MATCH_MODE_LABELS
    modes = caps.get('lobbyModes') if isinstance(caps.get('lobbyModes'), dict) else {}
    mode = request['mode']
    # The create page's rule (map_details.create_mode_labels): a mode with maps; CTF on hosts that list none for it.
    allowed_modes = [code for code in MATCH_MODE_LABELS
                     if (isinstance(modes.get(code), list) and modes[code])
                     or (code == 'ctf' and not isinstance(modes.get(code), list))]
    if mode not in allowed_modes:
        raise CommunityError(f'Local Play cannot run {MATCH_MODE_LABELS.get(mode, mode)} here. Modes: '
                             + listed(MATCH_MODE_LABELS[code] for code in allowed_modes) + '.')
    mode_maps = modes.get(mode)
    offered = {name: label for name, label in maps.items()
               if not isinstance(mode_maps, list) or name in mode_maps}
    wanted = request['map']
    if wanted is None:
        return None, mode
    folded = wanted.casefold()
    matches = [name for name in offered if name.casefold() == folded]
    if not matches:
        matches = [name for name, label in offered.items() if label.casefold() == folded]
    if len(matches) > 1:
        raise CommunityError(f'More than one map is called {wanted}. Use its id: {listed(matches)}.')
    if not matches:
        installed = {name.casefold() for name in maps} | {label.casefold() for label in maps.values()}
        if folded not in installed:
            raise CommunityError(f'The map {wanted} is not installed for Local Play. Maps: '
                                 f'{listed(set(maps.values()))}.')
        raise CommunityError(f'The map {wanted} cannot be played as {MATCH_MODE_LABELS.get(mode, mode)}. '
                             f'Maps for it: {listed(set(offered.values()))}.')
    return matches[0], mode


def bot_units(caps):
    """What the lobby's bot number means on this host, in the page's own words (#1085)."""
    return 'Fill to (per team)' if caps.get('lobbyBotFill') is True else 'Total bots'


LOCAL_PLAY_START_WAIT = 120  # seconds for the host to close a prepared match before the start
LOCAL_PLAY_STEPS = {'check': 'checking the map and mode', 'create': 'creating the lobby', 'map': 'choosing the map',
                    'bots': 'setting the bots', 'score': 'setting the score limit', 'team': 'taking a team',
                    'start': 'starting the match'}


def local_play_steps(client, name, request, *, log=print, learn=None, wait=time.sleep, clock=time.monotonic):
    """The one Local Play path inside the private lobby (#1085): check the request, create the lobby with its map and
    mode, set the bots, take a team when the host did not give one (T3BackEndServer#1592), and start the match.
    Returns the room; the Starter's automatic join then puts the player in.

    FIX(local-play-options) #1085: every outcome writes a LOCAL_PLAY line to the launcher log, and a refused step
    stops the path with the step named (the kit runs' paths stopped with nothing logged). Depends on: nothing after a
    refused step being sent."""
    from map_sync_contract import SESSION_VERSION
    step = 'check'
    units = 'bots'
    try:
        caps = client.capabilities()
        units = bot_units(caps)
        maps = client.server_maps
        if maps is None:
            raise CommunityError('This local host does not list its maps. Update the Starter.')
        if learn is not None:  # the Local Play page offers what this host has, next time it opens
            try:
                learn(caps, maps)
            except Exception as exc:  # best effort: an odd host list never stops the match
                log(f'LOCAL_PLAY|facts not saved|{exc}', flush=True)
        map_id, mode = check_local_play_request(request, maps, caps)
        options = {}
        if mode != 'ctf':
            options['mode'] = mode
        if map_id is not None and (mode != 'ctf' or caps.get('mapSessionSync') == SESSION_VERSION):
            options['map_id'] = map_id
        step = 'create'
        room = client.create(name, **options)
        if map_id is not None and room.get('map') != map_id:
            step = 'map'
            room = client.action('map', map=map_id)
        bots = request['bots']
        size = caps.get('lobbyTeamSize')
        if type(size) is int and bots is not None and bots > size:
            # FIX(lobby-team-size) T3BackEndServer#1597: more bots than the host's team size play at the host's team
            # size, and the log and the status line say so; the match still starts with bots.
            # Depends on: the host reporting lobbyTeamSize, the number its botCount check uses; local_play_ready_text
            # naming the lowered number.
            log(f'LOCAL_PLAY|bots lowered|asked={bots}|host={size}', flush=True)
            bots = size
        if bots is not None:
            step = 'bots'
            if caps.get('matchRulesEnabled') is not True:
                raise CommunityError('This local host has no bot setting.')
            room = client.action('rules', botCount=bots)
        if request.get('score') is not None:
            step = 'score'
            if caps.get('matchLimitsEnabled') is not True:
                raise CommunityError('This local host has no score limit setting.')
            minutes = (room.get('matchLimits') or {}).get('matchMinutes')  # the time limit stays as it is
            room = client.action('rules', matchLimits={'scoreLimit': request['score'], 'matchMinutes': minutes})
        me = next((player for player in room.get('players', ()) if player.get('id') == room.get('playerId')), {})
        if me.get('team') not in ('blue', 'red'):
            step = 'team'
            room = client.action('team', team='blue')
        if request['start']:
            step = 'start'
            # FIX(local-play-start-wait) #1085: match 2 of the Dec 31 kit run. The bots and score were accepted, but a
            # changed native rule closes the host's prepared match, and a start sent during that is refused ("The
            # previous preparation is still closing"), so the path stopped before the match. Wait for it as the lobby's
            # Start button does (desktop_launcher.match_start_wait_message), then start.
            # Depends on: the host's room showing preparation.status 'stopping' until the old preparation has closed.
            deadline, told = clock() + LOCAL_PLAY_START_WAIT, False
            while (room.get('preparation') or {}).get('status') == 'stopping':
                if clock() >= deadline:
                    raise CommunityError('the previous server preparation is still closing. The lobby is open: '
                                         'select Start match in a moment.')
                if not told:
                    log('LOCAL_PLAY|waiting|previous preparation closing', flush=True)
                    told = True
                wait(0.5)
                room = client.action('state')
            room = client.action('start')
    except Exception as exc:
        log(f'LOCAL_PLAY|failed|step={step}|{exc}', flush=True)
        text = (f'Local Play: the host refused --bots {request["bots"]} ({exc}). The lobby is open: set the bots '
                'there and select Start match.' if step == 'bots'
                else f'Local Play stopped while {LOCAL_PLAY_STEPS[step]}: {exc}')
        # The error keeps its class and code: a lost connection or an invalid session keeps the window's own handling.
        kind = type(exc) if isinstance(exc, CommunityError) else CommunityError
        raise kind(text, getattr(exc, 'code', None)) from exc
    rules = room.get('rules') or {}
    log(f'LOCAL_PLAY|ready|map={room.get("map")}|mode={room.get("matchMode", mode)}|bots={rules.get("botCount", 0)}'
        f'|units={units}|score={(room.get("matchLimits") or {}).get("scoreLimit")}'
        f'|start={isinstance(room.get("match"), dict)}', flush=True)
    return room


def local_play_ready_text(room, request):
    """The status line once the Local Play lobby is made (#1085). A match with no bots says so plainly, since nothing
    in the start options set any."""
    match = room.get('match') if isinstance(room, dict) else None
    text = ('Starting the match\u2026' if isinstance(match, dict)
            else 'Local Play lobby ready. Select Start match when you are.')
    bots = ((room or {}).get('rules') or {}).get('botCount', 0)
    if type(request.get('bots')) is int and bots and request['bots'] > bots:
        text += f' Bots: {bots} per team, the most this PC takes (you chose {request["bots"]}).'
    if not bots:
        text += (' No bots: none were set. Add --bots N to the start options, or set the bots box.'
                 if request['bots'] is None else ' No bots (--bots 0).')
    return text


# FIX(local-play-first-visit) #1085: the page knows this PC's team size and maps before any Local Play match. The
# installed local host's own Python runs its own rule (host_capacity, as direct_service sizes a Local Play lobby) and
# reads its own map manifest (portable_maps, as match_allocator lists maps per mode); the Starter keeps no copy.
# Depends on: local-host/operator carrying host_capacity.py and portable_maps.py; direct_service giving Local Play
# this_host(None, slots=1) and LobbyController team_slots = private_slots(max_players) // 2.
LOCAL_PLAY_FACTS_CODE = (
    'import json, pathlib, sys\n'
    'root = pathlib.Path(sys.argv[1])\n'
    'sys.path.insert(0, str(root / "operator"))\n'
    'from host_capacity import private_slots, this_host\n'
    'from portable_maps import host_definitions, map_modes, read_host_manifest\n'
    '_, manifest = read_host_manifest(root / "host")\n'
    'maps = {}\n'
    'for name, row in host_definitions(manifest).items():\n'
    '    for code in map_modes(manifest, name):\n'
    '        maps.setdefault(code, []).append([name, row.label])\n'
    'print(json.dumps({"teamSize": private_slots(this_host(None, slots=1)["max_players"]) // 2, "maps": maps}))\n')
LOCAL_PLAY_FILE = 'local-play.json'
SCORE_CHOICES = ('Map default', 'Unlimited') + tuple(str(value) for value in range(1, 51))


def read_local_play(path):
    """The Local Play page's saved state (#1085): the last choices and what the local host offered last time."""
    try:
        saved = read_json(path, 256 * 1024)
    except (OSError, ValueError):
        saved = {}
    saved = saved if isinstance(saved, dict) else {}
    choices = saved.get('choices') if isinstance(saved.get('choices'), dict) else {}
    host = saved.get('host') if isinstance(saved.get('host'), dict) else {}
    mode = choices.get('mode') if choices.get('mode') in ('ctf', 'tdm', 'ta_arena') else 'ctf'
    # None: nothing saved yet, so the page fills in this PC's team size; a saved 0 stays 0.
    bots = choices.get('bots') if type(choices.get('bots')) is int and 0 <= choices['bots'] <= 12 else None
    score = choices.get('score') if type(choices.get('score')) is int and 0 <= choices['score'] <= 50 else None
    game_map = choices.get('map') if isinstance(choices.get('map'), str) and choices['map'].strip() else None
    size = host.get('teamSize') if type(host.get('teamSize')) is int and 1 <= host['teamSize'] <= 12 else None
    maps = host.get('maps') if isinstance(host.get('maps'), dict) else {}
    maps = {code: [[pair[0], pair[1]] for pair in names
                   if isinstance(pair, list) and len(pair) == 2 and all(isinstance(part, str) for part in pair)]
            for code, names in maps.items() if code in ('ctf', 'tdm', 'ta_arena') and isinstance(names, list)}
    maps = {code: pairs for code, pairs in maps.items() if pairs}
    units = host.get('units') if host.get('units') in ('Fill to (per team)', 'Total bots') else 'Fill to (per team)'
    return {'choices': {'map': game_map, 'mode': mode, 'bots': bots, 'score': score, 'start': True},
            'host': {'teamSize': size, 'maps': maps, 'units': units}}


def save_local_play(path, *, choices=None, caps=None, maps=None, facts=None):
    """Keep the last choices, what the host offered (its maps per mode, team size and bot units), or what the
    installed host reports before it runs (local_play_facts: team size and maps per mode; the units stay)."""
    saved = read_local_play(path)
    if facts is not None:
        modes = facts.get('maps') if isinstance(facts, dict) and isinstance(facts.get('maps'), dict) else {}
        size = facts.get('teamSize') if isinstance(facts, dict) else None
        saved['host'] = dict(saved['host'], teamSize=size if type(size) is int and 1 <= size <= 12 else None,
                             maps={code: sorted(([name, label] for name, label in pairs),
                                                key=lambda pair: (pair[1], pair[0]))
                                   for code, pairs in modes.items() if code in ('ctf', 'tdm', 'ta_arena')
                                   and isinstance(pairs, list) and pairs
                                   and all(isinstance(pair, list) and len(pair) == 2
                                           and all(isinstance(part, str) for part in pair) for pair in pairs)})
    if choices is not None:
        saved['choices'] = {key: choices.get(key) for key in ('map', 'mode', 'bots', 'score')}
    if caps is not None and maps is not None:
        modes = caps.get('lobbyModes') if isinstance(caps.get('lobbyModes'), dict) else {}
        offered = {}
        for code in ('ctf', 'tdm', 'ta_arena'):
            names = modes.get(code)
            # [id, label] pairs: names may repeat (a map's identity is its id), so the page keeps the id behind each.
            if isinstance(names, list):
                ids = {name for name in names if isinstance(name, str) and name in maps}
            else:
                ids = set(maps) if code == 'ctf' else set()
            offered[code] = sorted(([name, str(maps[name])] for name in ids), key=lambda pair: (pair[1], pair[0]))
        saved['host'] = {'teamSize': caps.get('lobbyTeamSize') if type(caps.get('lobbyTeamSize')) is int else None,
                         'maps': {code: names for code, names in offered.items() if names},
                         'units': bot_units(caps)}
    write_json(path, saved)


# FIX(local-play-page) #1085: the page opens with the last choices and the host's own maps and team size; Start saves
# the choices and runs the one Local Play path. Depends on: play_local(request); local_play_steps' learn hook writing
# what the host offered; show_panel hiding the page before pages that return early.
def map_choices(pairs):
    """{shown name: map id} for the page's map list: the name, or "name (id)" where two maps share a name."""
    counts = {}
    for _name, label in pairs:
        counts[label] = counts.get(label, 0) + 1
    return {(label if counts[label] == 1 else f'{label} ({name})'): name for name, label in pairs}


class LocalPlayPage:
    """The Local Play page (#1085): map, mode, bots and score, opening with the last choices; Start runs the one
    Local Play path into the match. The bots stop at this PC's team size, and start at it until a choice is saved.
    ``facts`` (LocalHostSession.local_play_facts) reports the team size and maps from the installed host."""

    MODE_LABELS = {'ctf': 'Capture the Flag', 'tdm': 'Team Deathmatch', 'ta_arena': 'Arena (Tribes: Ascend)'}

    def __init__(self, tk, desktop, path, facts=None):
        from tkinter import ttk
        from desktop_launcher import BG, MUTED, PANEL, TEXT
        self.desktop, self.path = desktop, path
        self.panel = tk.Frame(desktop.root, bg=BG)
        desktop.panel_heading(self.panel, 'Local Play')
        desktop.label(self.panel, 'A private match with bots on this PC. Start takes you straight into the match.',
                      10, color=MUTED).pack(anchor='w', pady=(2, 12))
        form = tk.Frame(self.panel, bg=PANEL, padx=16, pady=14)
        form.pack(anchor='w', fill='x')
        self.map_name, self.mode_label = tk.StringVar(), tk.StringVar()
        self.bots, self.score = tk.StringVar(), tk.StringVar()
        self.units_text, self.limit_text = tk.StringVar(), tk.StringVar()
        desktop.label(form, 'Mode', 10, bg=PANEL).grid(row=0, column=0, sticky='w', pady=4)
        self.mode_box = ttk.Combobox(form, textvariable=self.mode_label, state='readonly', width=28,
                                     values=tuple(self.MODE_LABELS.values()))
        self.mode_box.grid(row=0, column=1, sticky='w', padx=(10, 0), pady=4)
        self.mode_box.bind('<<ComboboxSelected>>', lambda _event: self.offer_maps())
        desktop.label(form, 'Map', 10, bg=PANEL).grid(row=1, column=0, sticky='w', pady=4)
        self.map_box = ttk.Combobox(form, textvariable=self.map_name, width=28)
        self.map_box.grid(row=1, column=1, sticky='w', padx=(10, 0), pady=4)
        tk.Label(form, textvariable=self.units_text, bg=PANEL, fg=TEXT, font=('Segoe UI', 10),
                 anchor='w').grid(row=2, column=0, sticky='w', pady=4)
        self.bots_box = ttk.Spinbox(form, textvariable=self.bots, from_=0, to=12, width=5, state='readonly')
        self.bots_box.grid(row=2, column=1, sticky='w', padx=(10, 0), pady=4)
        tk.Label(form, textvariable=self.limit_text, bg=PANEL, fg=MUTED, font=('Segoe UI', 9),
                 anchor='w').grid(row=3, column=1, sticky='w', padx=(10, 0))
        desktop.label(form, 'Score limit', 10, bg=PANEL).grid(row=4, column=0, sticky='w', pady=4)
        self.score_box = ttk.Combobox(form, textvariable=self.score, state='readonly', width=12, values=SCORE_CHOICES)
        self.score_box.grid(row=4, column=1, sticky='w', padx=(10, 0), pady=4)
        self.start_button = desktop.button(self.panel, 'Start', self.start, True)
        self.start_button.pack(anchor='w', pady=(14, 0))
        self.host, self.map_ids, self.kept_score = {}, {}, 'Map default'
        self.facts, self.checking, self.filled_bots = facts, None, None

    def open(self):
        saved = read_local_play(self.path)
        self.host, choices = saved['host'], saved['choices']
        self.mode_label.set(self.MODE_LABELS[choices['mode']])
        # Nothing saved yet: the bots start at this PC's team size (filled_bots), refilled when the check below reports
        # it, unless the player changed them first. A saved 0 stays 0.
        self.filled_bots = '' if choices['bots'] is None else None
        self.bots.set('' if choices['bots'] is None else str(choices['bots']))
        score = choices['score']
        self.kept_score = 'Map default' if score is None else 'Unlimited' if score == 0 else str(score)
        self.score.set(self.kept_score)
        if self.facts is not None and self.checking is None:
            self.check_pc()
        self.show_host(choices['map'])

    def show_host(self, keep=None):
        size = self.host['teamSize']
        self.units_text.set('Bots: ' + self.host['units'].lower())
        self.bots_box.configure(to=size or 12)
        self.limit_text.set(f'This PC takes up to {size} per team.' if size
                            else 'Checking what this PC takes...' if self.checking is not None
                            else 'This PC\'s limit shows after the first Local Play match.')
        if self.filled_bots is not None and self.bots.get() == self.filled_bots:
            self.filled_bots = str(size or 12)
            self.bots.set(self.filled_bots)
        else:
            self.bots.set(str(min(int(self.bots.get() or 0), size or 12)))
        self.offer_maps(keep)

    def check_pc(self):
        """Ask the installed host for this PC's team size and maps in the background; facts_arrived shows them."""
        result = {}

        def ask():
            try:
                result['facts'] = self.facts()
            except Exception as exc:  # the page keeps what it had
                result['error'] = exc
        self.checking = threading.Thread(target=ask, name='Local Play facts', daemon=True)
        self.checking.start()

        def wait():
            if self.checking is not None and self.checking.is_alive():
                self.desktop.root.after(100, wait)
            else:
                self.facts_arrived(result.get('facts'), result.get('error'))
        self.desktop.root.after(100, wait)

    def facts_arrived(self, facts, error=None):
        self.checking = None
        keep = self.request()['map']
        if facts is not None:
            try:
                save_local_play(self.path, facts=facts)
                self.host = read_local_play(self.path)['host']
            except (OSError, ValueError) as exc:
                error = exc
        if error is not None:
            print('LOCAL_PLAY|facts not read|' + str(error)[:300], flush=True)
        self.show_host(keep)

    def offer_maps(self, keep=None):
        code = self.mode_code()
        self.map_ids = map_choices(self.host['maps'].get(code, []) if self.host else [])
        names = list(self.map_ids)
        self.map_box.configure(values=names)
        current = keep if keep is not None else self.map_name.get()
        current = next((shown for shown, name in self.map_ids.items() if name == current), current)  # a saved id
        if names and current not in names:
            current = names[0]
        self.map_name.set(current or '')
        arena = code == 'ta_arena'
        if str(self.score_box.cget('state')) != 'disabled':
            self.kept_score = self.score.get()  # the player's pick survives a mode change and Arena
        self.score_box.configure(state='disabled' if arena else 'readonly')
        self.score.set('Map default' if arena else self.kept_score)

    def mode_code(self):
        return next((code for code, label in self.MODE_LABELS.items() if label == self.mode_label.get()), 'ctf')

    def request(self):
        score = self.score.get()
        game_map = self.map_name.get().strip()
        game_map = self.map_ids.get(game_map, game_map)  # the id behind the name; typed text as it is
        return {'map': game_map or None, 'mode': self.mode_code(), 'bots': int(self.bots.get() or 0),
                'score': None if score == 'Map default' else 0 if score == 'Unlimited' else int(score), 'start': True}

    def start(self):
        request = self.request()
        # Arena sends no score but keeps the last one for the other modes.
        kept = self.kept_score if request['mode'] == 'ta_arena' else self.score.get()
        choices = dict(request, score=None if kept == 'Map default' else 0 if kept == 'Unlimited' else int(kept))
        try:
            save_local_play(self.path, choices=choices)
        except OSError as exc:
            print('Local Play choices not saved:', exc, flush=True)
        self.desktop.play_local(request)


# FIX(local-play-start-options) T3FrontEndClient#1101: start options that lead into Local Play run once the Starter is
# free, whatever its first job (the capabilities request started in Desktop.__init__) ended with: success, failure or
# already finished. They used to run at the first idle moment, met a Starter still marked busy, and were dropped with
# only a status line. A kit patch that waited for set_capabilities never ran: a Local Play start uses OfflineLobby, whose
# capabilities request always fails, so that callback never comes. Every end writes a LOCAL_PLAY line.
# Depends on: Desktop.poll rescheduling itself through self.poll and clearing busy when the first job's reply, success
# or error, is read; Desktop.set_capabilities setting capabilities_loaded; play_local deciding by controls_busy.
# A Starter that stays busy past LOCAL_PLAY_START_WAIT drops the request with a line, so a run never waits silently.
class LocalPlayStartOptions:
    """Holds the start options' Local Play request until the Starter is free, then plays it, once."""

    start_options = None
    start_options_due = None
    start_options_clock = staticmethod(time.monotonic)

    def hold_start_options(self, request):
        self.start_options = request
        self.start_options_due = self.start_options_clock() + LOCAL_PLAY_START_WAIT

    def poll(self):
        super().poll()
        self.play_held_start_options()

    def play_held_start_options(self):
        request = self.start_options
        if request is None:
            return
        if self.closing:
            self.start_options = None
            print('LOCAL_PLAY|not started|the Starter closed first', flush=True)
            return
        if self.controls_busy:
            if self.start_options_clock() < self.start_options_due:
                return  # the first job (or another step) is still running; the next poll looks again
            self.start_options = None
            self.local_play_not_started(request, 'The Starter stayed busy, so Local Play did not start. '
                                                 'Select Local Play to try again.')
            return
        self.start_options = None
        caps = 'ok' if getattr(self, 'capabilities_loaded', False) else 'failed'
        print(f'LOCAL_PLAY|start options|running after the first job|caps={caps}', flush=True)
        self.play_local(request)

    def local_play_not_started(self, request, text):
        """Say why Local Play didn't go ahead; a request from the start options or the page also goes in the log."""
        self.status.set(text)
        if request is not None:
            print('LOCAL_PLAY|not started|' + text, flush=True)


# FIX(local-play-entry) #1085: the Local Play entry runs today's steps by itself: start the host if needed, then open
# its private lobby window. It keeps how Local Play works; the Start local host button stays.
# Depends on: toggle_local_host's start path (start_local_host) and open_local_host, unchanged; the entry disabled with
# LocalHostSession.unavailable_reason when the install has no host.
def local_play_action(server, *, enabled):
    """What the Local Play entry does now: 'open' a running host, 'wait' for one starting or stopping,
    'start' one, or 'busy' while a lobby or match runs."""
    if server is not None:
        thread = getattr(server, 'thread', None)
        if getattr(server, 'client', None) is not None and thread is not None and thread.is_alive():
            return 'open'
        return 'wait'
    return 'start' if enabled else 'busy'


class LocalHostSession:
    """Own the local lobby service and all children it starts."""
    def __init__(self, package, source, workspace):
        self.package = package.resolve(strict=True)
        self.runtime = self.package/'local-host'
        self.source = source.resolve(strict=True)
        self.workspace = workspace.resolve()
        self.thread = None
        self.session = None
        self.client = None
        self.result = None
        self.error = None
        self.stop_requested = threading.Event()

    @property
    def available(self):
        return self.unavailable_reason is None

    @property
    def unavailable_reason(self):
        """Why this install cannot run Local Play, in words for the menu (#1085); None when it can."""
        if os.name != 'nt':
            return 'Local Play runs through the Windows Starter.'
        if not ((self.runtime/'operator/direct_service.py').is_file()
                and (self.runtime/'host/package-manifest.json').is_file()
                and (self.package/'python/python.exe').is_file()):
            return 'This install has no Local Play host. Install the full Starter to get it.'
        return None

    def local_play_facts(self):
        """This PC's team size and the maps per mode, from the local host's own code and map manifest (#1085
        follow-up), without starting the host. Raises on any failure; the caller keeps what it had."""
        import subprocess
        done = subprocess.run(
            [str(self.package/'python/python.exe'), '-I', '-B', '-c', LOCAL_PLAY_FACTS_CODE, str(self.runtime)],
            capture_output=True, timeout=60, cwd=str(self.runtime/'operator'),
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if done.returncode != 0:
            raise CommunityError('The local host could not report its maps: '
                                 + done.stderr.decode('utf-8', 'replace').strip()[-300:])
        if len(done.stdout) > 512 * 1024:
            raise CommunityError('The local host reported too many maps.')
        return json.loads(done.stdout.decode('utf-8'))

    def verify_runtime(self):
        from verified_file_cache import verify_package

        package = verify_package(self.package)
        rows = {row['path'] for row in package['files']}
        expected = {name for name in rows if name.startswith('local-host/')}
        actual = {path.relative_to(self.package).as_posix()
                  for path in self.runtime.rglob('*') if path.is_file()}
        if (expected != actual
                or not {'local-host/operator/direct_service.py', 'local-host/host/package-manifest.json',
                        'local-host/shared-content.json', 'python/python.exe'} <= rows):
            raise CommunityError('Local Play files differ from the verified Starter package.')
        layout = read_json(self.runtime/'shared-content.json', 2*1024**2)
        from map_sync_contract import COOKED_PATH
        paths = layout.get('paths') if isinstance(layout, dict) else None
        if (not isinstance(paths, list) or set(layout) != {'format', 'paths'} or layout['format'] != 1
                or any(not isinstance(name, str) or not COOKED_PATH.fullmatch(name)
                       or name not in rows for name in paths)
                or len(paths) != len(set(paths))):
            raise CommunityError('Local Play has an invalid shared map inventory.')
        return actual, paths

    def stage_runtime(self, staging, files, shared):
        def place(source, destination):
            if destination.exists():
                raise CommunityError('Duplicate Local Play staged file.')
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(source, destination)
            except OSError:
                shutil.copyfile(source, destination)

        for name in sorted(files):
            place(self.package/name, staging/name.removeprefix('local-host/'))
        for name in shared:
            place(self.package/name, staging/'host'/name)

    def start(self):
        if not self.available:
            raise CommunityError('Local Play is unavailable in this Starter package.')
        if self.thread is not None:
            raise CommunityError('Stop the current local host before starting another.')
        from owned_native_session import run_owned_job

        files, shared = self.verify_runtime()
        if self.stop_requested.is_set():
            raise CommunityError('The local host was stopped.')
        owner_root = self.workspace/'local-host'
        owner_root.mkdir(parents=True, exist_ok=True)
        run = pathlib.Path(tempfile.mkdtemp(prefix='local-', dir=owner_root))
        self.session = run/'session'
        self.session.mkdir()
        self.cancel_path = run/'cancel.json'
        staging = run/'runtime'

        def discard_staging():
            if staging.resolve().parent == run.resolve() and staging.name == 'runtime':
                shutil.rmtree(staging, ignore_errors=True)

        try:
            self.stage_runtime(staging, files, shared)
            if self.stop_requested.is_set():
                raise CommunityError('The local host was stopped.')
        except Exception:
            discard_staging()
            raise
        script = staging/'operator/direct_service.py'
        # The bundled Python uses an isolated ._pth file. Add just the
        # packaged operator directory before running its normal entry point.
        bootstrap = ('import pathlib, runpy, sys; '
                     'sys.argv = sys.argv[1:]; '
                     'sys.path.insert(0, str(pathlib.Path(sys.argv[0]).parent)); '
                     'runpy.run_path(sys.argv[0], run_name="__main__")')
        command = [
            str(self.package/'python/python.exe'), '-B', '-u', '-c', bootstrap, str(script),
            '--local-session', str(self.session), '--local-game', str(self.source),
            '--local-workspace', str(owner_root/'game-staging'),
        ]

        def own():
            try:
                self.result = run_owned_job(command, staging, dict(os.environ),
                                            run/'owner', budget=None, cancellation_path=self.cancel_path)
            except (OSError, ValueError) as exc:
                self.error = str(exc)
            finally:
                discard_staging()
                for name in ('connection.json', 'local-host-key.pem'):
                    try:
                        (self.session/name).unlink(missing_ok=True)
                    except OSError:
                        pass

        self.thread = threading.Thread(target=own, name='Local Play host')
        self.thread.start()
        status_path = self.session/'status.json'
        try:
            deadline = time.monotonic()+900
            while time.monotonic() < deadline:
                if self.stop_requested.wait(0.15):
                    raise CommunityError('The local host was stopped.')
                try:
                    status = read_json(status_path, 16384)
                except (FileNotFoundError, PermissionError):
                    # On Windows the atomic status replacement can briefly deny a read.
                    status = {}
                if status.get('status') == 'failed':
                    raise CommunityError(status.get('message') or 'The local host could not start.')
                if self.error is not None or not self.thread.is_alive():
                    raise CommunityError(self.error or 'The local host exited during startup.')
                if status.get('status') == 'ready':
                    client = LocalDirectClient(self.session)
                    try:
                        caps = client.capabilities()
                        if self.stop_requested.is_set():
                            raise CommunityError('The local host was stopped.')
                    except (OSError, ValueError, CommunityError):
                        client.close()
                        raise
                    self.client = client
                    return client, caps
            raise CommunityError('Local host startup timed out while verifying the game package.')
        except (OSError, ValueError, CommunityError):
            self.stop()
            raise

    def stop(self):
        self.stop_requested.set()
        if self.client is not None:
            self.client.close()
        thread = self.thread
        if thread is None or not thread.is_alive():
            return
        # Write the stop request even if the service has not opened HTTPS.
        # The owner only cancels its own Job if graceful cleanup stalls.
        write_json(self.session/'stop.json', {'stop': True})
        thread.join(45)
        if thread.is_alive():
            write_json(self.cancel_path, {'cancel': True, 'reason': 'Requested Local Play shutdown'})
            thread.join(10)
        if thread.is_alive():
            raise CommunityError('The local host is still closing.')


def group_connection(root, local, *, ssl_context=None, test_source=None):
    test=test_source is not None
    group=validate_group(read_json(root/GROUP_FILE,16384),local_test=test)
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


WEAPON_VIEWS = ('First person', 'Third person', 'Shared')
WEAPON_FAMILIES = (
    'Assault Rifle', 'Bolt Launcher', 'Bomb Sphere', 'Disclauncher', 'Flame Axe',
    'Gladiator', 'Grenade', 'Grenade Launcher', 'HRM30KS', 'Heavy Spinfusor',
    'Jackal', 'LMG', 'Light Bolt Launcher', 'Light Spinfusor', 'Minigun', 'Minigun B',
    'Mortar Launcher', 'Nova Blaster', 'Phase Rifle', 'Pistol', 'Plasma Gun',
    'Repair Tool', 'S12', 'Sabre Launcher', 'Sahara', 'Shock Lance', 'Shotgun',
    'SMG', 'Sniper Rifle', 'Spinfusor', 'T3 Throwing Knives', 'Tactical Assault Rifle',
    'Throwing Knives', 'Thumper',
)


# Retail inventory entries read for the native Katabatic loadouts. Preview
# filenames and variants never become part of the native equip request.
WEAPON_EQUIP_OPTIONS = {
    'Bolt Launcher': {'Heavy · Slot 1': (531, 1, 380)},
    'Chain Cannon': {'Heavy · Slot 2': (531, 2, 449)},
    'Chaingun': {'Medium · Slot 2': (529, 2, 8)},
    'Gladiator': {'Heavy · Slot 2': (531, 2, 378)},
    'Grenade Launcher': {'Medium · Slot 2': (529, 2, 6)},
    'Heavy Spinfusor': {'Heavy · Slot 1': (531, 1, 3)},
    'Light Bolt Launcher': {'Light · Slot 1': (527, 1, 26)},
    'Light Chaingun': {'Light · Slot 2': (527, 2, 448)},
    'Light Spinfusor': {'Light · Slot 1': (527, 1, 1)},
    'Mortar Launcher': {'Heavy · Slot 2': (531, 2, 9)},
    'Nova Blaster': {'Medium · Slot 2': (529, 2, 421)},
    'Phase Rifle': {'Light · Slot 2': (527, 2, 5)},
    'Pistol': {'Light · Slot 3': (527, 3, 4), 'Medium · Slot 3': (529, 3, 4), 'Heavy · Slot 3': (531, 3, 4)},
    'Plasma Gun': {'Medium · Slot 1': (529, 1, 370), 'Heavy · Slot 2': (531, 2, 370)},
    'Shock Lance': {'Light · Slot 3': (527, 3, 427), 'Medium · Slot 3': (529, 3, 427), 'Heavy · Slot 3': (531, 3, 427)},
    'Shotgun': {'Light · Slot 3': (527, 3, 7), 'Medium · Slot 3': (529, 3, 7), 'Heavy · Slot 3': (531, 3, 7)},
    'Spinfusor': {'Medium · Slot 1': (529, 1, 2)},
    'Thumper': {'Medium · Slot 1': (529, 1, 446)},
}


def load_weapon_library(directory):
    """Read the model index from a locally supplied Clan Wars weapon library."""
    try:
        document = read_json(directory / 'catalog.json', 1024 * 1024)
    except RecursionError as exc:
        raise ValueError('Invalid weapon library index.') from exc
    if not isinstance(document, dict) or type(document.get('format')) is not int or document['format'] != 1:
        raise ValueError('Unsupported weapon library format.')
    catalog = document.get('weapons')
    if not isinstance(catalog, dict) or not catalog:
        raise ValueError('The weapon library is empty.')
    for weapon, views in catalog.items():
        if not weapon.strip() or len(weapon) > 80 or not isinstance(views, dict) or not views:
            raise ValueError('Invalid weapon library entry.')
        for view, variants in views.items():
            if view not in WEAPON_VIEWS or not isinstance(variants, dict) or not variants:
                raise ValueError('Invalid weapon view.')
            for variant, filename in variants.items():
                if (not variant.strip() or len(variant) > 120 or
                        (filename is not None and (not isinstance(filename, str)
                         or not re.fullmatch(r'[a-f0-9]{16}\.t3m', filename)))):
                    raise ValueError('Invalid weapon model entry.')
    return catalog


class WeaponLibraryPanel:
    native_view = None
    def __init__(self, tk, desktop, parent, directory, state, viewport_factory):
        from tkinter import ttk
        from desktop_launcher import BG, MUTED, PANEL

        self.desktop = desktop
        self.native_view = getattr(desktop, 'embedded', None)
        self.directory = directory
        self.state = state
        self.viewport_factory = viewport_factory
        self.saved_loadout = load_weapon_loadout(self.equip_preference)
        self.tk_error = tk.TclError
        self.catalog = None
        self.champion_skins = {}
        self.weapon_labels = {}
        self.model_directory = None
        self.library_directory = None
        self.viewport = None
        fields = []
        self.panel = tk.Frame(parent, bg=BG)
        if not self.native_view:
            desktop.label(self.panel, 'Browse by armor class and save a skin for each weapon.', color=MUTED).pack(
                anchor='w', pady=(8, 8))
        row = tk.Frame(self.panel, bg=BG)
        row.pack(fill='x', pady=(6, 0) if self.native_view else 0)
        for column, (label, callback) in enumerate((
                ('Class', self.choose_class), ('Weapon', self.choose_weapon),
                ('View', self.choose_view), ('Variant / skin', self.show_model))):
            desktop.label(row, label, size=10, color=MUTED).grid(row=0, column=column, sticky='w')
            field = ttk.Combobox(row, state='disabled', width=5 if self.native_view else (8, 18, 12, 18)[column])
            field.grid(row=1, column=column, sticky='ew', padx=(0, 8) if column < 3 else 0, pady=(0, 6))
            field.bind('<<ComboboxSelected>>', callback)
            row.columnconfigure(column, weight=(1, 2, 1, 2)[column] if self.native_view else 1)
            fields.append(field)
        self.armor_class, self.weapon, self.view, self.variant = fields
        preview = tk.Frame(self.panel, bg=PANEL, width=460, height=315)
        if not self.native_view:
            preview.pack(fill='x', pady=(12, 4))
        preview.pack_propagate(False)
        self.model_frame = tk.Frame(preview, bg=PANEL, takefocus=True, cursor='fleur')
        self.notice = tk.Label(preview, bg=PANEL, fg=MUTED, wraplength=400)
        self.caption = tk.StringVar(master=self.panel)
        self.status = tk.StringVar(master=self.panel)
        caption = tk.Label(self.panel, textvariable=self.caption, bg=BG, fg=MUTED)
        if not self.native_view:
            caption.pack(anchor='w')
        equip_controls = tk.Frame(self.panel, bg=BG)
        equip_controls.pack(fill='x', pady=(7, 2))
        self.equip_slot = ttk.Combobox(equip_controls, state='disabled', width=16)
        self.skin_button = desktop.button(equip_controls, 'Save skin', self.save_skin)
        self.equip_button = desktop.button(equip_controls, 'Set starting weapon', self.save_equip)
        self.clear_equip_button = desktop.button(equip_controls, 'Clear choices', self.clear_equip, False)
        equip_fields = (self.equip_slot, self.skin_button, self.equip_button, self.clear_equip_button)
        if self.native_view:
            desktop.wrap_button_row(equip_fields, float('inf'))
            equip_controls.bind('<Configure>', lambda event: desktop.wrap_button_row(equip_fields, event.width))
        else:
            for index, widget in enumerate(equip_fields):
                widget.pack(side='left', padx=(8 if index else 0, 0))
        self.equip_status = tk.StringVar(master=self.panel)
        tk.Label(self.panel, textvariable=self.equip_status, bg=BG, fg=MUTED, wraplength=435,
                 justify='left').pack(anchor='w')
        if self.native_view:
            self.library_button = desktop.button(self.panel, 'Open weapon library…', self.browse_library, False)
            self.library_button.pack(anchor='w', pady=(3, 0))
            tk.Label(self.panel, textvariable=self.status, bg=BG, fg=MUTED, wraplength=600,
                     anchor='w', justify='left').pack(fill='x')
        else:
            actions = tk.Frame(self.panel, bg=BG)
            actions.pack(fill='x', pady=(4, 0))
            desktop.button(actions, 'Open weapon library…', self.browse_library, False).pack(side='left')
            tk.Label(actions, textvariable=self.status, bg=BG, fg=MUTED, wraplength=285,
                     justify='left').pack(side='left', padx=(8, 0))

    @property
    def preference(self):
        return self.state / 'weapon-library.json' if self.state is not None else None

    def open(self):
        if self.native_view:
            self.native_view.armory_view('weapons')
        catalog, preview_directory = {}, None
        for directory in weapon_library_directories(self.state, self.directory):
            try:
                catalog = load_weapon_library(directory)
            except (OSError, ValueError):
                continue
            preview_directory = directory
            break
        self.set_catalog(catalog, preview_directory)

    def browse_library(self):
        from tkinter import filedialog

        selected = filedialog.askdirectory(parent=self.panel, mustexist=True, title='Open weapon library')
        if not selected:
            return
        directory = pathlib.Path(selected).resolve()
        try:
            catalog = load_weapon_library(directory)
        except (OSError, ValueError):
            catalog = {}
        champions = available_champion_weapon_skins(directory) if os.name == 'nt' else {}
        if not catalog and not champions and not (os.name == 'nt' and available_thumper_weapon_skins(directory)):
            self.status.set('Choose a folder containing a weapon catalog or verified skin pack.')
            return
        self.set_catalog(catalog, directory)
        if self.preference is not None:
            try:
                write_json(self.preference, {'directory': str(directory)})
            except OSError:
                self.status.set('Library opened for this session. The folder could not be saved.')

    def set_catalog(self, catalog, directory):
        # Derived view entries must disappear when switching to an unverified library.
        from copy import deepcopy
        catalog = deepcopy(catalog)
        champions, thumpers = {}, {}
        world_ready = False
        self.world_variants = set()
        self.legacy_skins = set()
        if os.name == 'nt':
            directories = dict.fromkeys(([directory] if directory is not None else [])
                                        + weapon_library_directories(self.state, self.directory))
            for path in directories:
                if not champions:
                    champions = available_champion_weapon_skins(path)
                self.legacy_skins.update(available_weapon_skins(path / 'skins'))
                thumpers.update(available_thumper_weapon_skins(path))
                if not world_ready:
                    try:
                        from skin_materials import WORLD_PACK, verify_world_materials
                        verify_world_materials(path / WORLD_PACK)
                        world_ready = True
                    except (ImportError, OSError, ValueError, RuntimeError):
                        pass
        if self.legacy_skins:
            variants = catalog.setdefault('Light Spinfusor', {}).setdefault('First person', {})
            variants.setdefault('Light Spinfusor', None)
            for name, skin in WEAPON_SKINS.items():
                if skin in self.legacy_skins:
                    variants.setdefault(f'{name} (Custom)', None)
        self.champion_skins = {}
        for skin, (family, name, *_) in (champions | thumpers).items():
            label = f'{name} (Custom)'
            variants = catalog.setdefault(family, {}).setdefault('First person', {})
            variants.setdefault(family, None)
            variants.setdefault(label, None)
            self.champion_skins[(family, label)] = skin
        self.library_directory = directory
        if world_ready:
            # The world cook contains materials. A finish still needs its own installed pack.
            for family, views in catalog.items():
                first = views.get('First person', {})
                for label in first:
                    if self.skin_for_label(family, label) is None:
                        continue
                    third = views.setdefault('Third person', {})
                    for variant in (family, label):
                        if third.get(variant) is None:
                            third[variant] = first.get(variant)
                        self.world_variants.add((family, variant))
        self.catalog = catalog
        self.model_directory = directory / 'models' if directory is not None else None
        self.status.set('')
        self.set_options(self.armor_class, ['All', 'Light', 'Medium', 'Heavy', 'More previews'])
        self.choose_class()

    def choose_class(self, _event=None):
        previous = self.weapon_family()
        armor_class = self.armor_class.get()
        weapons = sorted(set(WEAPON_FAMILIES) | self.catalog.keys() | WEAPON_EQUIP_OPTIONS.keys(), key=str.casefold)
        self.weapon_labels = {}
        for weapon in weapons:
            options = WEAPON_EQUIP_OPTIONS.get(weapon, {})
            if armor_class == 'More previews':
                if options:
                    continue
            elif armor_class != 'All' and not any(label.startswith(armor_class + ' ·') for label in options):
                continue
            skins = {label for variants in self.catalog.get(weapon, {}).values()
                     for label in variants if label.endswith(' (Custom)')}
            self.weapon_labels[f'{weapon} ({len(skins)})' if skins else weapon] = weapon
        self.set_options(self.weapon, list(self.weapon_labels))
        for label, weapon in self.weapon_labels.items():
            if weapon == previous:
                self.weapon.set(label)
                break
        self.choose_weapon()

    def weapon_family(self):
        return self.weapon_labels.get(self.weapon.get(), self.weapon.get())

    @staticmethod
    def set_options(field, values):
        current = field.get()
        field.configure(values=values, state='readonly' if values else 'disabled')
        field.set(current if current in values else values[0] if values else '')

    def choose_weapon(self, _event=None):
        views = self.catalog.get(self.weapon_family(), {})
        self.set_options(self.view, [view for view in WEAPON_VIEWS if view in views])
        self.choose_view(restore_skin=True)

    def choose_view(self, _event=None, *, restore_skin=False):
        variants = self.catalog.get(self.weapon_family(), {}).get(self.view.get(), {})
        self.set_options(self.variant, sorted(
            variants, key=lambda name: (variants[name] is None, name != self.weapon_family(), name.casefold())))
        if restore_skin and self.view.get() in ('First person', 'Third person'):
            saved = weapon_skin_choices(self.saved_loadout)
            for label in variants:
                skin = self.skin_for_label(self.weapon_family(), label)
                if skin is not None and skin in saved.values() and self.skin_view(label):
                    self.variant.set(label)
                    break
        self.show_model()

    def skin_view(self, label):
        return (self.view.get() in ('', 'First person') or
                (self.view.get() == 'Third person' and (self.weapon_family(), label) in self.world_variants))

    def selected_skin(self):
        if not self.skin_view(self.variant.get()):
            return None
        return self.skin_for_label(self.weapon_family(), self.variant.get())

    def skin_for_label(self, family, label):
        if os.name != 'nt' or not label.endswith(' (Custom)'):
            return None
        champion_skin = self.champion_skins.get((family, label))
        if champion_skin:
            return champion_skin
        if family != 'Light Spinfusor':
            return None
        skin = WEAPON_SKINS.get(label.removesuffix(' (Custom)'))
        return skin if skin in self.legacy_skins or has_weapon_skin(self.library_directory, skin) else None

    def update_equip(self):
        family = self.weapon_family()
        variant = self.variant.get()
        custom = variant.endswith(' (Custom)')
        skin = self.selected_skin()
        options = self.equip_destinations(family)
        can_select = not custom or skin is not None
        self.set_options(self.equip_slot, list(options))
        ready = self.state is not None and bool(options) and can_select
        self.equip_button.configure(state='normal' if ready else 'disabled')
        active = self.saved_loadout
        saved = weapon_skin_choices(active)
        can_clear_skin = (not custom and self.skin_view(variant)
                          and any(str(item) in saved for _, _, item in options.values()))
        self.skin_button.configure(state='normal' if ready and (skin or can_clear_skin) else 'disabled',
                                   text='Use stock skin' if can_clear_skin else 'Save skin')
        self.clear_equip_button.configure(state='normal' if active else 'disabled')
        selected = {(active.get('loadout'), int(slot), item) for slot, item in active.get('slots', {}).items()}
        names = [name for name, destinations in WEAPON_EQUIP_OPTIONS.items()
                 if selected.intersection(destinations.values())]
        summary = 'Next match: ' + ', '.join(names) if names else ''
        skin_names = {key: name for name, key in WEAPON_SKINS.items()}
        skin_names.update({key: record[1] for key, record in (CHAMPION_WEAPON_SKINS | THUMPER_WEAPON_SKINS).items()})
        finishes = 'Saved skins: ' + ', '.join(skin_names[key] for key in saved.values()) if saved else ''
        if skin:
            message = ('First and third person use the same saved finish. Rejoin to apply.'
                       if (family, variant) in self.world_variants else
                       'First-person only. Download the official skins in Skin Studio for third person.')
        elif custom:
            message = ('This skin requires the cooked files in your weapon library.' if os.name == 'nt'
                       else 'In-match custom skins are available in Windows Starter.')
        elif not options:
            message = 'No retail loadout slot is available for this weapon.'
        else:
            message = ''
        if self.state is not None and saved and options:
            try:
                from skin_studio import equipped_designs
                studio_items = {row['target'] for row in equipped_designs(self.state)}
                if any(str(item) in saved and f'weapon:{item}' in studio_items
                       for _, _, item in options.values()):
                    message = 'This finish overrides Skin Studio. Choose the stock variant and use stock skin to restore it.'
            except ImportError:
                pass  # Older Starter versions do not include Skin Studio.
        self.equip_status.set('\n'.join(part for part in (summary, finishes, message) if part))

    @property
    def equip_preference(self):
        return self.state / WEAPON_LOADOUT_FILE if self.state is not None else None

    def equip_destinations(self, family):
        options = WEAPON_EQUIP_OPTIONS.get(family, {})
        armor_class = self.armor_class.get()
        if armor_class in ('Light', 'Medium', 'Heavy'):
            return {label: slot for label, slot in options.items() if label.startswith(armor_class + ' ·')}
        return options

    def save_equip(self):
        self.save_weapon_choice(starting=True)

    def save_skin(self):
        self.save_weapon_choice(starting=False)

    def save_weapon_choice(self, *, starting):
        destination = self.equip_destinations(self.weapon_family()).get(self.equip_slot.get())
        skin = self.selected_skin()
        if self.equip_preference is None or destination is None or (skin is None and self.variant.get().endswith(' (Custom)')):
            return
        loadout, slot, item = destination
        previous = self.saved_loadout
        skins = weapon_skin_choices(previous)
        if skin:
            skins[str(item)] = skin
        elif self.skin_view(self.variant.get()):
            skins.pop(str(item), None)
        choice = with_weapon_skins(previous, skins)
        if starting:
            slots = dict(previous['slots']) if previous.get('loadout') == loadout else {}
            slots[str(slot)] = item
            choice.pop('skin', None)
            if skins:
                choice['skins'] = skins
            choice.update(loadout=loadout, slots=slots)
        self.write_equip(choice)

    def clear_equip(self):
        if self.equip_preference is not None:
            self.write_equip({})

    def write_equip(self, value):
        try:
            write_json(self.equip_preference, value)
        except OSError:
            self.equip_status.set('Could not save weapon choices. Try again.')
            return
        self.saved_loadout = value
        self.update_equip()



    def show_notice(self, message):
        if self.native_view:
            self.status.set(message)
            self.caption.set('')
            self.native_view.publish_model('inspect', 'none', '', None)
            return
        self.model_frame.pack_forget()
        self.notice.configure(text=message)
        self.notice.pack(fill='both', expand=True)
        self.caption.set('')

    def show_model(self, _event=None):
        self.update_equip()
        family = self.weapon_family()
        views = self.catalog.get(family, {})
        filename = views.get(self.view.get(), {}).get(self.variant.get())
        cooked = (self.native_view and family in ('Light Spinfusor', 'Heavy Spinfusor')
                  and (self.view.get(), self.variant.get()) in (('', ''), ('First person', family)))
        if filename is None:
            if cooked:
                try:
                    self.native_view.publish_model('inspect', 'cooked:' + family, family, None)
                except OSError:
                    self.show_notice('The Unreal preview is unavailable.')
                    return
                self.caption.set(family)
                self.status.set('Previewing in Unreal.')
                return
            if self.model_directory is None:
                message = 'Open your local weapon library to view 3D models.'
            elif not views:
                message = 'This weapon has no preview in the selected library.'
            else:
                message = 'This variant has no 3D preview.'
            self.show_notice(message)
            return
        try:
            directory = self.model_directory.resolve(strict=True)
            path = (directory / filename).resolve(strict=True)
            if path.parent != directory or not path.is_file():
                raise ValueError('Invalid local weapon model path.')
            model = read_model(path)
            if self.native_view:
                self.native_view.publish_model('inspect', 'cooked:' + family if cooked else filename,
                                               self.variant.get(), model)
                self.caption.set(self.variant.get())
                self.status.set('Previewing in Unreal.')
                return
            self.notice.pack_forget()
            self.model_frame.pack(fill='both', expand=True)
            if self.viewport is None:
                self.viewport = self.viewport_factory(self.model_frame)
            self.viewport.show(model)
        except (ImportError, OSError, ValueError, self.tk_error):
            self.show_notice('The 3D preview could not be opened.')
            return
        finish = 'Textured preview' if model.texture is not None else 'Geometry preview'
        self.caption.set(f'{finish} · Drag to rotate · Scroll to zoom · Home to reset')


class ArmorPanel:
    classes = ('Light', 'Medium', 'Heavy')
    native_view = None
    legacy_cooked_suits = {
        ('Light', 'bloodeagle'), ('Medium', 'bloodeagle'),
        ('Medium', 'diamondsword-diamondsword'), ('Heavy', 'diamondsword-diamondsword'),
    }

    def __init__(self, tk, desktop, lobby, *, model_directory=None, preview_lobby=None,
                 weapon_directory=None, weapon_state=None, weapon_viewport=ArmorViewport):
        from tkinter import ttk
        from desktop_launcher import BG, MUTED, PANEL

        self.tk, self.desktop, self.lobby = tk, desktop, lobby
        self.native_view = getattr(desktop, 'embedded', None)
        self.native_suits = self.legacy_cooked_suits
        if self.native_view:
            self.native_suits = self.legacy_cooked_suits | self.native_view.cooked_suits
        self.can_save = lobby.armor_supported
        self.preview_lobby = lobby if self.can_save else (preview_lobby if preview_lobby is not lobby else None)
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
        if self.native_view:
            desktop.panel_heading(self.panel, 'Armor')
        else:
            desktop.label(self.panel, 'Armor', 27, True).pack(anchor='w')
        self.sections = ttk.Notebook(self.panel)
        self.sections.pack(fill='both', expand=not self.native_view, pady=(0 if self.native_view else 8, 0))
        self.suits_panel = suits = tk.Frame(self.sections, bg=BG)
        self.weapons = WeaponLibraryPanel(tk, desktop, self.sections, weapon_directory, weapon_state, weapon_viewport)
        self.sections.add(suits, text='Suits')
        self.sections.add(self.weapons.panel, text='Weapons')
        studio_root = ROOT.parents[2] if ROOT.parts[-3:] == ('experimental', 'direct-hosting', 'src') else ROOT
        if weapon_state is not None and (studio_root / 'skin_studio.py').is_file():
            self._studio_controls(BG, MUTED)
        self.sections.bind('<<NotebookTabChanged>>', self.section_changed)
        instructions = ('Choose a suit for each armor class.' if self.can_save
                        else 'Preview only. The selected server cannot save armor choices.')
        desktop.label(suits, instructions + ' Use arrow keys in the suit picker to browse.',
                      color=MUTED).pack(anchor='w', pady=(7, 7 if self.native_view else 18))
        row = tk.Frame(suits, bg=BG)
        row.pack(fill='x' if self.native_view else 'none', anchor='w')
        self.weight_box = ttk.Combobox(row, textvariable=self.weight, values=self.classes, state='readonly', width=12)
        self.weight_box.pack(side='left')
        self.weight_box.bind('<<ComboboxSelected>>', self.select_class)
        self.suit_box = ttk.Combobox(row, textvariable=self.suit, state='disabled', width=25)
        self.suit_box.pack(side='left', fill='x' if self.native_view else 'none',
                           expand=bool(self.native_view), padx=(8, 0))
        self.suit_box.bind('<<ComboboxSelected>>', self.select_suit)
        for key, step in (('Left', -1), ('Up', -1), ('Right', 1), ('Down', 1)):
            self.suit_box.bind(f'<{key}>', lambda _event, step=step: self.step_suit(step))
        preview = tk.Frame(suits, bg=PANEL, width=460, height=335)
        if not self.native_view:
            preview.pack(anchor='w', pady=(12, 4), fill='x')
        preview.pack_propagate(False)
        self.model_status = tk.Label(preview, text='Loading available suits…', bg=PANEL, fg=MUTED)
        self.model_status.pack(fill='both', expand=True)
        self.model_frame = tk.Frame(preview, bg=PANEL, takefocus=True, cursor='fleur')
        self.orbit_help = desktop.label(suits, 'Drag to rotate · Scroll to zoom · Home to reset', color=MUTED)
        tk.Label(suits, textvariable=self.caption, bg=BG, fg=MUTED).pack(
            anchor='w', pady=(5, 0) if self.native_view else 0)
        self.save = desktop.button(row if self.native_view else suits, 'Save armor choices', self.save_choices)
        if self.native_view:
            self.save.pack(side='right', padx=(12, 0))
        else:
            self.save.pack(anchor='w', pady=(10, 0))
        self.save.configure(state='disabled')
        tk.Label(suits, textvariable=self.status, bg=BG, fg=MUTED, wraplength=530,
                 justify='left').pack(anchor='w', pady=(6, 0))
        desktop.button(desktop.sidebar, 'Armor', lambda: desktop.show_panel('armor'), False).pack(
            fill='x', padx=18, pady=(6, 0))

    def request(self, key, **data):
        if key == 'save':
            if not self.can_save:
                raise CommunityError('The selected server cannot save armor choices.')
            return self.lobby.armor_suits(**data)
        if self.preview_lobby is None:
            raise CommunityError('Armor previews are unavailable for this server.')
        if isinstance(key, tuple):
            return download_armor_model(self.preview_lobby, key)
        if not self.can_save and self.preview_lobby.capabilities().get('armorSuits') != 1:
            raise CommunityError('Armor previews are unavailable for this server.')
        return self.preview_lobby.armor_suits()

    def submit(self, key, **data):
        if key in self.requests:
            return
        self.requests.add(key)

        def run():
            try:
                response = self.request(key, **data)
                self.results.put((key, response, None))
            except CommunityError as exc:
                self.results.put((key, None, str(exc)))

        threading.Thread(target=run, daemon=True).start()
        if len(self.requests) == 1:
            self.desktop.schedule_ui(80, self.tick)

    def _studio_controls(self, background, muted):
        tk = self.tk
        page = tk.Frame(self.sections, bg=background)
        self.sections.add(page, text='Skin Studio')
        self.studio_page = page
        self.studio_package = self.weapons.directory.parent if self.weapons.directory else ROOT
        state = self.weapons.state
        self.studio_auto = state / 'official-skins-auto'
        self.auto_update = tk.BooleanVar(page, self.studio_auto.is_file())
        self.studio_status = tk.StringVar(page)
        self.studio_busy = False
        def text(label, **opts):
            tk.Label(page, text=label, bg=background, fg=muted, justify='left',
                     wraplength=420, **opts).pack(anchor='w', padx=12, pady=(12, 4))
        text('Design a weapon or armor finish', font=('Segoe UI', 13, 'bold'))
        text('Create and equip designs for free on this device. Each design starts private. '
             'You can request sharing on servers where you have access.')
        self.studio_open = self.desktop.button(page, 'Open Skin Studio', self.open_studio, True)
        self.studio_open.pack(anchor='w', padx=12, pady=6)
        text('Official library', font=('Segoe UI', 13, 'bold'))
        text('Get verified previews, materials and finishes in the background. '
             'Download the materials before playing, then rejoin to load them.')
        self.studio_download = self.desktop.button(page, 'Download or update skins', self.sync_studio, False)
        self.studio_download.pack(anchor='w', padx=12, pady=5)
        self.studio_check = tk.Checkbutton(
            page, text='Automatically update at Starter launch', variable=self.auto_update,
            command=self.set_studio_auto, bg=background, selectcolor=background, fg=muted,
            activeforeground=muted, activebackground=background, font=('Segoe UI', 10), highlightthickness=0)
        self.studio_check.pack(anchor='w', padx=12)
        tk.Label(page, textvariable=self.studio_status, bg=background, fg=muted, wraplength=420,
                 justify='left').pack(anchor='w', padx=12, pady=6)
        if self.auto_update.get():
            page.after_idle(self.sync_studio)

    def studio_libraries(self):
        # The Studio tab can be opened without ever visiting the weapon picker.
        for directory in weapon_library_directories(self.weapons.state, self.weapons.directory):
            try:
                catalog = load_weapon_library(directory)
            except (OSError, ValueError):
                catalog = {}
            yield directory, catalog

    def open_studio(self):
        from skin_studio import open_studio
        return open_studio(self, WEAPON_EQUIP_OPTIONS, package=self.studio_package, refresh=self.sync_studio)

    def set_studio_auto(self):
        try:
            if self.auto_update.get():
                self.studio_auto.parent.mkdir(parents=True, exist_ok=True)
                self.studio_auto.touch(exist_ok=False)
                self.sync_studio()
            else:
                self.studio_auto.unlink(missing_ok=True)
        except OSError:
            self.auto_update.set(self.studio_auto.is_file())
            self.studio_status.set('Could not change the automatic download preference.')

    def sync_studio(self):
        if self.studio_busy:
            return 'Already checking the official library…'
        results = queue.Queue()
        self.studio_busy = True
        self.studio_download.configure(state='disabled')
        self.studio_status.set('Checking the signed skin library…')

        def fetch():
            success = False
            try:
                from official_skins import sync_official_skins
                sync_official_skins(self.weapons.state, self.studio_package)
                success = True
            except (ImportError, OSError, ValueError, RuntimeError):
                pass
            finally:
                results.put(success)

        def poll():
            try:
                success = results.get_nowait()
            except queue.Empty:
                self.panel.after(250, poll)
                return
            self.studio_busy = False
            self.studio_download.configure(state='normal')
            message = ('Official skins verified. Rejoin to load new materials.' if success else
                       'Update unavailable. Your installed library and personal designs are unchanged.')
            self.studio_status.set(message)
            studio = getattr(self, 'skin_studio', None)
            if studio and studio.window.winfo_exists():
                if success:
                    studio.reload_official()
                studio.message.set(message)
            if success and self.sections.select() == str(self.weapons.panel):
                self.weapons.open()

        threading.Thread(target=fetch, daemon=True, name='official-skins').start()
        self.panel.after(250, poll)
        return self.studio_status.get()

    def section_changed(self, _event):
        if self.panel.winfo_ismapped():
            self.open()

    def fit_tab(self):
        page = self.sections.nametowidget(self.sections.select())
        height = page.winfo_reqheight()
        if int(self.sections.cget('height')) != height:
            self.sections.configure(height=height)

    def open(self, *, focus_suit=False):
        if self.native_view:
            self.desktop.schedule_ui(None, self.fit_tab)
        if self.sections.select() == str(self.weapons.panel):
            self.weapons.open()
            return
        if self.sections.select() == str(getattr(self, 'studio_page', None)):
            self.studio_open.focus_set()
            return
        if focus_suit:
            self.suit_box.focus_set()
        if self.native_view:
            self.native_view.armory_view('armor')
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

    def step_suit(self, step):
        if not self.suit_box.instate(('disabled',)):
            current = self.suit_box.current()
            next_index = current + step
            if current >= 0 and 0 <= next_index < len(self.suit_box['values']):
                self.suit_box.current(next_index)
                self.select_suit()
        return 'break'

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
            if self.native_view:
                self.status.set('Loading armor preview…' if loading else 'This suit is unavailable in the local preview.')
        self.refresh_save()

    def show_model(self, key):
        if os.name != 'nt':
            return False
        weight, suit = key
        if not re.fullmatch(r'[a-z0-9-]{1,48}', suit):
            return False
        try:
            if self.native_view and key in self.native_suits:
                self.publish_armor(key, None)
                self.displayed_model = key
                self.status.set('')
                return True
            model = self.models.get(key)
            if model is None:
                if self.model_directory is None:
                    return False
                path = self.model_directory / f'{weight.lower()}-{suit}.t3m'
                model = read_model(path)
            if model.texture is None:
                return False
            if self.native_view:
                self.publish_armor(key, model)
                self.status.set('')
            else:
                self.present_model(model)
        except (ImportError, OSError, ValueError, self.tk.TclError):
            return False
        self.displayed_model = key
        return True

    def publish_armor(self, key, model):
        weight, suit = key
        self.native_view.publish_model(weight, suit, self.catalog[weight][suit], model)

    def present_model(self, model):
        if self.viewport is None:
            self.viewport = ArmorViewport(self.model_frame)
        self.model_status.pack_forget()
        self.model_frame.pack(fill='both', expand=True)
        self.viewport.show(model)
        self.orbit_help.pack(anchor='w', before=self.save)

    def refresh_save(self):
        changed = self.can_save and self.selected != self.saved and 'save' not in self.requests
        self.save.configure(state='normal' if changed else 'disabled')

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
        if self.native_view:
            for weight, suit in self.selected.items():
                key = weight, suit
                if key in self.native_suits:
                    self.publish_armor(key, None)
                elif key in ARMOR_MODEL_BLOBS:
                    self.submit(key)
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
                    if self.native_view and key[1] == self.selected.get(key[0]):
                        self.publish_armor(key, response)
                    if key==self.current_selection() and not self.show_model(key):
                        self.model_status.configure(text='The 3D viewport could not open.')
            except (OSError, ValueError) as exc:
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
            self.desktop.schedule_ui(80, self.tick)


class DirectGame(CommunityGame):
    """Own one native process at a time while retaining the public seat between rounds."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.public_name = None
        self.retiring_public_session = None

    def start_public(self, name, *, cancel=None, team='auto'):
        self.public_name = name
        try:
            status = self._start(public_name=name, public_cancel=cancel, public_team=team)
        except Exception:
            if self.role == 'public' and self.status in ('failed', 'stopped'):
                self.release_public()
            raise
        if status == 'stopped':
            self.release_public()
        return status

    def continue_public(self, next_round, *, on_stopping=None, cancel=None):
        with self.lock:
            current = self.public_round
            if (self.role != 'public' or self.status not in ('starting', 'playing') or self.thread is None
                    or self.round_change is not None or current is None
                    or current[0] != next_round[0] or current[1] >= next_round[1]):
                return None
            if cancel is None:
                cancel = threading.Event()
            self.round_change = cancel
            self.retiring_public_session = self.current_artifacts
            old_thread = self.thread
        try:
            # FIX(public-round-notice) #1144: let the Proton worker explain the wait before it blocks.
            # Depends on: CommunityGame distinguishing the old session from its successor under this lock.
            with self.lock:
                super().stop()
                notice = self._round_close_notice()
            if notice and on_stopping:
                on_stopping(notice)
            old_thread.join(45)
            with self.lock:
                if old_thread.is_alive() or self.status == 'quarantined':
                    raise CommunityError('The previous round is still closing. Wait for it to close before rejoining.')
                self.retiring_public_session = None
            # The retiring session kept the seat. On Leave there is no successor to release it.
            if cancel.is_set():
                self.release_public()
                return 'stopped'
            return self.start_public(self.public_name, cancel=cancel)
        finally:
            with self.lock:
                self.retiring_public_session = None
                self.round_change = None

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


def _ordinal(number):
    suffix = 'th' if 10 <= number % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th')
    return f'{number}{suffix}'


def queue_status_text(state, map_label=lambda map_id: None):
    """What a player waiting for a full public round is told (#982), from the host's public state."""
    from community_maps import MATCH_MODE_LABELS
    place = state.get(PUBLIC_QUEUE_FIELD)
    if not isinstance(place, dict):
        return None
    line = f"You're {_ordinal(place['position'])} in line."
    if place['state'] == PUBLIC_QUEUE_OFFERED:
        return 'A seat opened. Joining now…'
    if place['state'] == PUBLIC_QUEUE_NEXT_MAP:
        map_id, mode = place.get('nextMap'), place.get('nextMode')
        name = (map_label(map_id) or map_id) if isinstance(map_id, str) else 'the next map'
        mode_label = MATCH_MODE_LABELS.get(mode)
        return f'You have a seat on {name}{f" ({mode_label})" if mode_label else ""}. Loading the next map…'
    if place['state'] == PUBLIC_QUEUE_NO_SEAT:
        return ("The server is full. Even its biggest mode can't fit everyone waiting. " + line
                + " You'll join when a seat opens. A seat at the next map can't be promised.")
    if state.get('phase') == 'voting':
        seconds = state.get('seconds') if type(state.get('seconds')) is int else 0
        return (f'Players are choosing the next map ({seconds} s). ' + line
                + (' Every option on the ballot has room for you.' if place.get('vote') is True else ''))
    size = state.get('teamSize')
    mode_label = MATCH_MODE_LABELS.get(state.get('mode'))
    players = state.get('players')
    detail = (f' {mode_label} {size} v {size}, {players} of {2 * size} players.'
              if mode_label and type(size) is int and type(players) is int else '')
    if place.get('grow') is True:
        return ('This round is full.' + detail + ' ' + line
                + " Stay in the queue: the next map will use a bigger mode and you'll join then.")
    return 'This round is full.' + detail + ' ' + line + " You'll join when a seat opens, or at the next map."


class PublicCTFPanel:
    play_default_pending = False
    cancel_pickup = None

    def __init__(self, tk, desktop, lobby):
        from tkinter import ttk
        from desktop_launcher import BG, MUTED, PANEL, TEXT, match_result_for
        self.tk, self.desktop, self.lobby = tk, desktop, lobby
        self.root = desktop.root
        self.results = queue.Queue()
        self.pending = set()
        self.poll_at = 0
        self.ballot = None
        self.ballot_key = None
        # (server id, round) of a finished public round whose seat the host keeps while this Starter is back in
        # the lobby: the native world closes at match end, the vote and next map follow from here (#651).
        self.between = None
        # {'name': ...} while this Starter waits in the host's line for a full round (#982).
        self.queued = None
        self.state = {}
        self.status = tk.StringVar(value='Checking the public server…')
        self.format_label = tk.StringVar(value='Bots fill open slots')
        self.panel = tk.Frame(self.root, bg=BG)
        if not lobby.public_only:
            desktop.panel_heading(self.panel, 'Public lobby')
        tk.Label(self.panel, textvariable=self.format_label, bg=BG, fg=MUTED).pack(anchor='w', pady=(4, 18))
        tk.Label(self.panel, textvariable=self.status, bg=BG, fg=MUTED, wraplength=580,
                 justify='left').pack(anchor='w', pady=(0, 12))
        self.mode_box = tk.Frame(self.panel, bg=PANEL, padx=10, pady=6)
        self.mode_text = tk.Label(self.mode_box, bg=PANEL, fg=TEXT, justify='left', anchor='w', wraplength=370)
        self.mode_text.pack(fill='x')
        self.mode_actions = tk.Frame(self.mode_box, bg=PANEL)
        self.mode_actions.pack(fill='x')
        self.mode_key = None
        roster = self.roster = tk.Frame(self.panel, bg=BG)
        roster.pack(fill='both' if desktop.embedded else 'x', expand=bool(desktop.embedded), pady=(0, 10))
        roster.rowconfigure(0, weight=1)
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
            scrollbar_class = ttk.Scrollbar if desktop.embedded else tk.Scrollbar
            scrollbar = scrollbar_class(panel, orient='vertical', command=names.yview)
            names.configure(yscrollcommand=scrollbar.set)
            scrollbar.pack(side='right', fill='y')
            names.pack(side='left', fill='both', expand=True)
            self.team_lists[team] = (label, heading, names)
        self.empty_roster = desktop.label(self.panel, 'No players yet, be the first!', color=MUTED)
        actions = self.join_actions = tk.Frame(self.panel, bg=BG)
        actions.pack(anchor='w', pady=(2, 0))
        self.team_buttons = {}
        self.team_reasons = {}
        self.tooltip = None
        for team, label in (('auto', 'Auto Balance'), ('blue', 'Join A'), ('red', 'Join B')):
            button = desktop.button(actions, label, lambda choice=team: self.start(choice), team == 'auto')
            button.configure(state='disabled')
            button.pack(side='left', padx=(0, 8))
            button.bind('<Enter>', lambda event, choice=team: self.show_team_reason(event.widget, choice), add='+')
            button.bind('<Leave>', lambda _event: self.hide_team_reason(), add='+')
            self.team_buttons[team] = button
        self.leave = desktop.button(actions, 'Leave game', self.stop, False)
        self.leave.pack(side='left', padx=(8, 0))
        self.result_button = desktop.button(actions, 'Match results',
                                            lambda: desktop.show_match_result(match_result_for(self.state)), False)
        self.play_now = None
        if lobby.public_only:
            self.build_play_now(self.panel, self.panel.pack_slaves()[0])
        elif hasattr(desktop, 'server_toolbar'):
            self.build_play_now(desktop.server_toolbar, desktop.server_picker_slot)
            desktop.button(actions, 'Back to Play', lambda: desktop.show_panel('lobbies'), False).pack(
                side='left', padx=(8, 0))
        self.desktop.schedule_ui(150, self.tick)

    def build_play_now(self, parent, before):
        from desktop_launcher import MenuArt, PANEL, art_photo
        ui, tk = self.desktop, self.tk
        bar = tk.Frame(parent, bg=PANEL)
        bar.pack(fill='x', before=before, pady=(0, 8))
        image = getattr(ui, 'header_art', None) or art_photo(self.root, 'phoenix-world.png')
        self.public_bar = bar
        self.public_banner = MenuArt(bar, image, height=self.root.winfo_pixels('.93i'))
        self.public_banner.caption('Public lobby', self.status.get())
        self.status.trace_add('write', lambda *_: self.public_banner.caption('Public lobby', self.status.get()))
        actions = tk.Frame(bar, bg=PANEL)
        actions.pack(side='right', fill='y', padx=(8, 0))
        self.play_now = ui.button(actions, 'PLAY NOW', self.quick_join)
        self.play_now.configure(font=('Segoe UI', 17, 'bold italic'), state='disabled', padx=32, pady=4)
        self.play_now.pack(fill='both', expand=True)
        self.play_now.bind('<Enter>', self.show_play_help, add='+')
        self.play_now.bind('<Leave>', lambda _: self.hide_team_reason(), add='+')
        self.play_now.bind('<Unmap>', lambda _: self.hide_team_reason(), add='+')
        if not self.lobby.public_only:
            details = ui.button(actions, 'Teams and roster', lambda: ui.show_panel('public'), False)
            details.configure(pady=2)
            details.pack(fill='x', pady=(3, 0))
        self.public_banner.pack(fill='both', expand=True)

    def show_play_help(self, event):
        self.hide_team_reason()
        from desktop_launcher import PANEL, TEXT
        button = event.widget
        text = ('Join the public lobby with automatic team balance. New sessions start in Arena. '
                'Bots fill open slots. During a public match, open the pause menu with Esc for the roster '
                'and votes on supported hosts. Otherwise vote after the match.')
        reason = self.team_reasons.get('auto')
        tip = self.tooltip = self.tk.Toplevel(button)
        tip.wm_overrideredirect(True)
        label = self.tk.Label(tip, text=text + ('\n' + reason if reason else ''),
                              bg=PANEL, fg=TEXT, padx=12, pady=10, wraplength=320, justify='left')
        label.pack()
        self.hover_detail = ('auto', label, text)
        tip.update_idletasks()
        x = max(0, button.winfo_rootx() + button.winfo_width() - tip.winfo_reqwidth())
        tip.geometry(f'+{x}+{button.winfo_rooty()+button.winfo_height()+4}')

    def open_default_play(self):
        ui = self.desktop
        game = ui.game
        public = (game is not None and game.role == 'public'
                  and ui.game_status not in ('idle', 'stopped', 'finished', 'failed'))
        if self.lobby.public_only or public:
            ui.show_panel('public')
            return
        ui.show_panel('lobbies')
        if self.can_route_default_play():
            self.play_default_pending = True
            self.submit('poll', self.lobby.public_state)

    def can_route_default_play(self):
        ui = self.desktop
        return (ui.current_panel == 'lobbies' and ui.room is None and ui.lobby_start is None
                and ui.watch_id is None and ui.game_status in ('idle', 'stopped', 'finished', 'failed'))

    def resolve_default_play(self, state):
        if not self.play_default_pending:
            return
        self.play_default_pending = False
        # FIX(public-seat-default-play) T3BackEndServer#1384
        # Depends on: per-player public status confirms a reserved team; queued offers aren't claimed seats.
        if (self.can_route_default_play() and state.get('rejoin') is True
                and state.get('team') in ('blue', 'red') and PUBLIC_QUEUE_FIELD not in state):
            self.desktop.show_panel('public')

    def quick_join(self):
        self.hide_team_reason()
        if self.play_now['state'] == 'disabled' or 'start' in self.pending:
            return
        if not self.lobby.public_only:
            self.desktop.show_panel('public')
        self.start('auto')

    def submit(self, action, work):
        if action in self.pending:
            return
        self.pending.add(action)
        # When each request left, so a late answer can be told from a current one (#982). One request per action
        # is in flight at a time, so its result belongs to this send.
        if not hasattr(self, 'sent_at'):
            self.sent_at = {}
        self.sent_at[action] = time.monotonic()

        def run():
            try:
                self.results.put((action, work(), None))
            except Exception as exc:
                self.results.put((action, None, str(exc)))

        threading.Thread(target=run, daemon=True).start()

    def start(self, team='auto'):
        if 'start' in getattr(self, 'pending', ()) or self.team_buttons[team].cget('state') == 'disabled':
            return
        if (getattr(self.desktop, 'room', None) or getattr(self.desktop, 'lobby_start', None)
                or getattr(self.desktop, 'watch_id', None) is not None):
            self.status.set('Leave your other lobby first.')
            return
        self.hide_team_reason()
        from steam_identity import SteamIdentityError

        ui = self.desktop
        try:
            name = ui.player_name_for_action()
        except (SteamIdentityError, ValueError) as exc:
            self.status.set(str(exc))
            return
        if team == 'auto' and self.queue_available(self.state):
            self.queued = {'name': name}
            self.status.set('Joining the queue…')
            self.submit('queue', lambda: self.lobby.public_queue(name))
            return
        if not ui.game:
            ui.game = ui.game_factory(self.lobby)
        self.status.set('Reserving a seat… A cold server can take up to three minutes.')
        self.submit('start', lambda: ui.game.start_public(name, team=team))

    def queue_available(self, state):
        """A full round this host lets the player wait for (#982)."""
        lobby = getattr(self, 'lobby', None)
        return (getattr(lobby, 'public_queue_supported', False) is True and getattr(self, 'queued', None) is None
                and isinstance(state, dict) and state.get('queueable') is True)

    # FIX(public-queue-cancel) #982
    # Depends on: follow_queue running before any automatic join, and the host dropping a left place's seat.
    def cancel_queue(self, message='You left the queue.'):
        """Leave the line. A pending automatic join is cancelled: the player is never put into that game."""
        if self.queued is None and self.cancel_pickup is None:
            return
        self.queued = None
        self.queue_closed_at = time.monotonic()
        self.status.set(message)
        if self.cancel_pickup is not None:
            self.between = None
            self.cancel_pickup()
            return
        game = self.desktop.game
        if 'start' in self.pending and game is not None and getattr(game, 'role', None) == 'public':
            game.stop()
        self.submit('leave', self.lobby.public_leave)

    # FIX(public-queue-ghost-place) #982
    # Depends on: submit() recording when each request left, and the host's public-leave dropping a place in line.
    def note_queue_answer(self, action, state, public):
        """Watch answers for a place this Starter no longer wants (#987 review). A queue join that reaches the host
        after the leave puts the player back in line; a poll sent after the wait ended still shows it. Either one
        sends leave again. A poll sent before a claim or a cancel is out of date and changes nothing."""
        sent = getattr(self, 'sent_at', {}).get(action, 0)
        if action == 'queue':
            self.queue_answered_at = time.monotonic()
        self.state_sent = sent
        if getattr(self, 'queued', None) is not None:
            return
        if action == 'queue' and state.get('team'):
            # FIX(public-queue-late-seat) #743
            # Depends on: the host's public-leave releasing an unjoined seat for a device with no place in line.
            # A slot opened before the join landed, so the host seated the player instead of queueing them, after
            # the leave had already found nothing: release that seat too.
            self.leave_ghost = True
            return
        if not isinstance(state.get(PUBLIC_QUEUE_FIELD), dict):
            return
        if action == 'queue' or (action == 'poll' and sent > getattr(self, 'queue_closed_at', 0)):
            self.leave_ghost = True

    def drop_ghost_place(self, public):
        """Send leave for a place found by note_queue_answer, unless the player has since queued again or is
        joining or in the public game."""
        if not getattr(self, 'leave_ghost', False):
            return
        if getattr(self, 'queued', None) is not None or public or 'start' in self.pending or 'queue' in self.pending:
            self.leave_ghost = False
            return
        if 'leave' in self.pending:
            return  # after the leave in flight: it may have reached the host before the late join
        self.leave_ghost = False
        self.submit('leave', self.lobby.public_leave)

    def follow_queue(self, state, game, active, blocked):
        """While waiting (#982): keep the place, join automatically when a seat is ready, and cancel the wait when
        the player starts something else."""
        if 'start' not in self.pending:
            self.cancel_pickup = None
        if getattr(self, 'queued', None) is None and self.cancel_pickup is None:
            return
        if blocked or (active and getattr(game, 'role', None) != 'public'):
            self.cancel_queue('You left the queue to join another match.')
            return
        if active or 'start' in self.pending or 'queue' in self.pending or not isinstance(state, dict) or not state:
            return
        ui = self.desktop
        if state.get('team') and state.get('phase') in ('idle', 'playing'):
            name = self.queued['name']
            self.queued = None
            self.queue_closed_at = time.monotonic()
            if not ui.game:
                ui.game = ui.game_factory(self.lobby)
            self.status.set('A seat is ready. Joining now…')
            # FIX(public-queue-pickup) #740: release the seat on just one side of the handoff.
            # Depends on: start_public releasing stopped attempts, and _start recording the same event.
            game, gate, cancelled = ui.game, threading.Lock(), threading.Event()
            picked = False

            def cancel():
                with gate:
                    if cancelled.is_set():
                        return
                    cancelled.set()
                if not picked:
                    self.submit('leave', self.lobby.public_leave)
                    return
                with game.lock:
                    if getattr(game, 'public_cancel', None) is cancelled:
                        game.stop()

            def pickup():
                nonlocal picked
                with gate:
                    if cancelled.is_set():
                        return 'stopped'
                    picked = True
                if (ui.closing or ui.game is not game or ui.room is not None or ui.lobby_start is not None
                        or ui.watch_id is not None or ui.game_status not in ('idle', 'stopped', 'finished', 'failed')):
                    self.lobby.public_leave()
                    return 'stopped'
                return game.start_public(name, cancel=cancelled)

            self.cancel_pickup = cancel
            self.submit('start', pickup)
            return
        if not isinstance(state.get(PUBLIC_QUEUE_FIELD), dict) and not state.get('team'):
            # The place was lost (host restart, empty server) or a seat is free: ask again. The host seats the
            # player when there is room, and otherwise puts them back in line. Only on an answer to a poll sent
            # after the last queue answer: an older poll predates the place.
            answered = getattr(self, 'queue_answered_at', None)
            if answered is not None and getattr(self, 'state_sent', 0) <= answered:
                return
            name = self.queued['name']
            self.submit('queue', lambda: self.lobby.public_queue(name))
            return
        text = queue_status_text(state, self.lobby.map_label)
        if text:
            self.status.set(text)

    def stop(self):
        if getattr(self, 'queued', None) is not None or self.cancel_pickup is not None:
            self.cancel_queue()
            return
        retained = self.between is not None or self.state.get('phase') in ('voting', 'traveling')
        self.between = None
        if self.desktop.game:
            self.desktop.game.stop()
        if retained:
            # The host keeps a finished round's seat on the game's own exit; a second leave releases it (#651).
            self.submit('leave', self.lobby.public_leave)

    def follow_round(self, state, game, active, public):
        """Keep a finished round's seat from the lobby: vote there, then rejoin the next round (#651)."""
        round_id = state.get('round')
        if public and state.get('team') and type(round_id) is int:
            self.between = (state.get('id'), round_id)
            return
        if active or self.between is None:
            return
        if not state.get('team') or state.get('id') != self.between[0]:
            self.between = None  # the seat was released or expired, or the server restarted
            return
        name = getattr(game, 'public_name', None)
        if (state.get('phase') == 'playing' and type(round_id) is int and round_id > self.between[1]
                and name and 'start' not in self.pending):
            self.between = None
            self.status.set('Joining the next map…')
            self.submit('start', lambda: game.start_public(name))

    def show_team_reason(self, button, team):
        self.hide_team_reason()
        reason = self.team_reasons.get(team)
        if not reason or button.cget('state') != 'disabled':
            return
        from desktop_launcher import PANEL, TEXT
        tip = self.tooltip = self.tk.Toplevel(button)
        tip.wm_overrideredirect(True)
        tip.geometry(f'+{button.winfo_rootx()}+{button.winfo_rooty() + button.winfo_height() + 5}')
        label = self.tk.Label(tip, text=reason, bg=PANEL, fg=TEXT, padx=8, pady=5)
        label.pack()
        self.hover_detail = (team, label, '')

    def hide_team_reason(self):
        if self.tooltip is not None:
            self.tooltip.destroy()
            self.tooltip = None
            self.hover_detail = None

    def render_teams(self, state, can_join):
        teams = state.get('teams')
        choices = state.get('joinChoices')
        rejoin = state.get('rejoin') is True
        has_roster = isinstance(teams, dict)
        summary = state.get('teamCounts')
        has_counts = isinstance(summary, dict) and all(
            type(summary.get(side)) is int and 0 <= summary[side] <= 64 for side in ('blue', 'red'))
        counts = {}
        for team, (label, heading, names) in self.team_lists.items():
            roster = teams.get(team, []) if has_roster else []
            players = tuple(name for name in roster if isinstance(name, str)) if isinstance(roster, list) else ()
            counts[team] = summary[team] if has_counts and not has_roster else len(players)
            heading.configure(text=f'{label} ({counts[team]})' if has_roster or has_counts else label)
            if names.get(0, 'end') != players:
                names.delete(0, 'end')
                for name in players:
                    names.insert('end', name)
        if has_roster and not any(counts.values()):
            if not self.empty_roster.winfo_manager():
                self.empty_roster.pack(anchor='w', before=self.team_buttons['auto'].master, pady=(0, 8))
        else:
            self.empty_roster.pack_forget()

        waiting = getattr(self, 'queued', None) is not None
        queue_offer = self.queue_available(state)
        for team, button in self.team_buttons.items():
            reason = (choices.get(team, 'This team choice is unavailable.') if isinstance(choices, dict)
                      else None if team == 'auto' else 'This host only supports automatic team assignment.')
            if team == 'auto' and queue_offer:
                reason = None  # a full round: wait in line for a seat (#982)
            elif team == 'auto' and waiting:
                reason = "You're in the queue."
            if reason is not None and not isinstance(reason, str):
                reason = 'This team choice is unavailable.'
            # FIX(public-hover-reason) #718
            # Depends on: live joinChoices updates and clearing hover_detail with its window.
            hover = getattr(self, 'hover_detail', None)
            if hover and hover[0] == team and self.team_reasons.get(team) != reason:
                _, tip_label, help_text = hover
                if help_text:
                    tip_label.configure(text=help_text + ('\n' + reason if reason else ''))
                elif reason:
                    tip_label.configure(text=reason)
                else:
                    self.hide_team_reason()
            self.team_reasons[team] = reason
            enabled = can_join and reason is None
            if team == 'auto':
                label = ('Wait for a seat' if queue_offer else 'In queue' if waiting
                         else 'Rejoin' if rejoin else 'Auto Balance')
            else:
                label = f'Join {"A" if team == "blue" else "B"}'
                if has_roster or has_counts:
                    label += f' ({counts[team]})'
            button.configure(text=label, state='normal' if enabled else 'disabled')
            if team == 'auto' and self.play_now is not None:
                self.play_now.configure(text=('WAIT FOR A SEAT' if queue_offer else 'IN QUEUE' if waiting
                                              else 'REJOIN' if rejoin else 'PLAY NOW'),
                                        state='normal' if enabled else 'disabled')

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

    # FIX(public-mode-vote) #981
    # Depends on: a current confirmed public round and the host issuing a new proposal ID at each transition.
    def live_roster(self):
        ui, state = self.desktop, self.state
        return (ui.game_status == 'playing' and ui.game is not None and ui.game.role == 'public'
                and ui.room is None and ui.lobby_start is None and ui.watch_id is None
                and state.get('phase') == 'playing' and state.get('team') in ('blue', 'red')
                and isinstance(state.get('id'), str) and type(state.get('round')) is int
                and ui.game.public_round == (state['id'], state['round']) and PUBLIC_QUEUE_FIELD not in state)

    def mode_controls(self):
        state = self.state
        if not self.live_roster():
            return None, '', ()
        vote = state.get('modeVote')
        if not isinstance(vote, dict) or not isinstance(vote.get('id'), str):
            return None, 'In-match voting unavailable. Vote after the round.', ()
        key = (state['id'], state['round'], vote['id'])
        if vote.get('passed') is True:
            return key, 'Vote passed. Next round · ' + str(vote.get('label', '')), ()
        if 'label' in vote:
            text = (f"Next round · {vote['label']}?\n{vote.get('yes')} yes · {vote.get('no')} no · "
                    f"{vote.get('needed')} yes needed · {vote.get('seconds')}s left")
            if vote.get('answer') in ('yes', 'no'):
                return key, text + ' · You voted ' + vote['answer'], ()
            return key, text, (('yes', 'Yes'), ('no', 'No'))
        options = vote.get('options')
        rows = tuple((row['id'], 'Propose ' + row['label']) for row in options[:3]
                     if isinstance(row, dict) and isinstance(row.get('id'), str)
                     and isinstance(row.get('label'), str)) if isinstance(options, list) else ()
        if not rows:
            return key, vote.get('notice') or 'No other map and mode fits this roster.', ()
        notice = vote.get('notice') or ''
        return key, (notice + ' Choose once per round. A majority in 30s sets the next round.').strip(), rows

    def send_mode_vote(self, key, choice):
        current, _, choices = self.mode_controls()
        if ('mode' in self.pending or not key or key != current or choice not in dict(choices)
                or 'leave' in self.pending or self.desktop.closing):
            return
        self.submit('mode', lambda: self.lobby.public_mode_vote(*key, choice))

    def publish_vote_hint(self):
        """Only a short, fixed prompt crosses into the active game. The vote stays in the Starter."""
        session = getattr(self.desktop.embedded, 'retail_session', None)
        nonce = getattr(getattr(session, 'artifacts', None), 'name', None)
        if not isinstance(nonce, str) or not re.fullmatch('[0-9a-f]{32}', nonce) or not session.travelling:
            return
        vote = self.state.get('modeVote') if self.live_roster() else None
        if not isinstance(vote, dict):
            if getattr(self, 'vote_hint', None) is None:
                return
            token, message, duration = None, 'clear', 0
        elif 'label' not in vote:
            token, message, duration = (nonce, 'ready'), 'ready', 6
        elif vote.get('passed') is True:
            token, message, duration = (nonce, vote.get('id'), 'passed'), 'passed', 5
        elif vote.get('answer') in ('yes', 'no'):
            token, message, duration = (nonce, vote.get('id'), 'clear'), 'clear', 0
        else:
            token, message = (nonce, vote.get('id'), 'open'), 'open'
            seconds = vote.get('seconds')
            duration = min(30, max(0, seconds)) if type(seconds) is int else 0
        if token == getattr(self, 'vote_hint', None):
            return
        from phoenix_menu_panels import atomic_bytes
        try:
            atomic_bytes(session.exchange / 'mode-hint.txt',
                         f'{nonce}|{message}|{int(time.time()) + duration}\n'.encode('ascii'))
        except OSError:
            return  # An unavailable local notice must never interrupt the public poll.
        self.vote_hint = token

    def refresh_mode_controls(self):
        if not hasattr(self, 'mode_box'):
            return
        self.publish_vote_hint()
        if not self.live_roster():
            if self.mode_box.winfo_manager():
                self.mode_box.pack_forget()
                self.join_actions.pack(anchor='w', pady=(2, 0))
                if self.lobby.public_only:
                    self.public_bar.pack(fill='x', before=self.panel.pack_slaves()[0], pady=(0, 8))
            self.mode_key = None
            return
        if not self.mode_box.winfo_manager():
            self.mode_box.pack(fill='x', before=self.roster, pady=(0, 8))
            if self.desktop.embedded:
                self.join_actions.pack_forget()
                if self.lobby.public_only:
                    self.public_bar.pack_forget()
        key, message, choices = self.mode_controls()
        busy = 'mode' in self.pending
        self.mode_text.configure(text='Sending vote…' if busy else message)
        signature = key, choices, busy
        if self.mode_key != signature:
            self.mode_key = signature
            for child in self.mode_actions.winfo_children():
                child.destroy()
            for choice, label in choices:
                button = self.desktop.button(self.mode_actions, label,
                                             lambda value=choice: self.send_mode_vote(key, value), False)
                button.configure(state='disabled' if busy else 'normal')
                button.pack(fill='x', pady=(4, 0))

    # FIX(game-drawn-board) T3BackEndServer#1391: the game draws the vote, so an OBS game capture records it.
    # Depends on: GameBoard.show() answering False once the game can't; then refresh_ballot opens the window as before.
    def game_ballot(self, board, state, show):
        """Whether the game shows this vote, or still may. Closing it lasts for this vote, like closing the window."""
        if board is None:
            return False
        if not show:
            if board.key is not None and board.key[0] == 'the vote':
                board.close()
            return False
        round_id = state['round']
        key = ('the vote', state.get('id'), round_id, tuple(option['id'] for option in state['options']))
        if getattr(self, 'ballot_closed', None) == key:
            return True

        def dismiss():
            self.ballot_closed = key
            board.close()

        buttons = [(f'{"✓ " if state["selected"] == option["id"] else ""}{option["label"]} ({option["votes"]})',
                    state['selected'] == option['id'],
                    lambda choice=option['id']: self.submit('vote', lambda: self.lobby.public_vote(round_id, choice)))
                   for option in state['options']]
        return board.show(key, 'Vote for the next round', f'{state["seconds"]} seconds left',
                          [*buttons, ('Close', False, dismiss)])

    def refresh_ballot(self, state, active):
        from desktop_launcher import ACCENT, BG, MUTED, PANEL, TEXT

        place = state.get(PUBLIC_QUEUE_FIELD)
        # A waiting player votes once every option has room for them (#982).
        show = active and state.get('phase') == 'voting' and (
            state.get('team') or (isinstance(place, dict) and place.get('vote') is True))
        # FIX(menu-focus-recovery) #593: the topmost ballot must not cover another app on Alt+Tab.
        # Depends on: PanelWindow.in_foreground counting the ballot's own Tk thread as foreground.
        panels = getattr(self.desktop, 'embedded', None)
        # FIX(capture-lobby-controls) #351
        # Depends on: the retail Stream Play view dispatching the same eligible ballot choices.
        if show and getattr(panels, 'streaming', False) is True:
            show = False
        if self.game_ballot(getattr(panels, 'board', None), state, show):
            show = False
        if show and getattr(panels, 'retail_session', None) is not None and not panels.in_foreground():
            if self.ballot is not None and self.ballot.state() == 'withdrawn':
                return  # The player dismissed this vote. Don't reopen it on return.
            show = False  # Rebuild from the latest vote on return, without releasing the seat.
        if not show:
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
            self.ballot.title('Vote for the next round')
            self.ballot.attributes('-topmost', True)
            self.ballot.resizable(False, False)
            self.ballot.protocol('WM_DELETE_WINDOW', self.ballot.withdraw)
            self.ballot.configure(bg=BG)
            self.ballot_message = self.tk.StringVar()
            self.tk.Label(self.ballot, text='Vote for the next round', font=('Segoe UI', 24, 'bold'),
                          bg=BG, fg=TEXT).pack(padx=32, pady=(24, 4))
            self.tk.Label(self.ballot, textvariable=self.ballot_message, font=('Segoe UI', 15),
                          bg=BG, fg=MUTED).pack(padx=32, pady=(0, 20))
            self.ballot_buttons = {}
            # FIX(public-vote-label-wrap) T3BackEndServer#1383
            # Depends on: Tk buttons size to their wrapped text in the shared public vote dialog.
            label_width = min(600, self.ballot.winfo_screenwidth() - 128)
            for option in state['options']:
                map_id = option['id']
                button = self.tk.Button(self.ballot, wraplength=label_width, justify='center', anchor='center',
                    padx=16, pady=12, font=('Segoe UI', 18, 'bold'),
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
        from desktop_launcher import match_result_for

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
                if action == 'mode':
                    if error:
                        self.status.set(error)
                    self.poll_at = 0
                    continue
                if action == 'poll':
                    self.resolve_default_play(state if not error and isinstance(state, dict) else {})
                if error and action == 'queue':
                    self.queued = None  # refused (the line is full, or the host changed): nothing is pending
                if error:
                    if action == 'poll' and not public and self.between is None:
                        self.state = {}
                    self.status.set(error)
                elif isinstance(state, dict):
                    self.note_queue_answer(action, state, public)
                    self.state = state
                    if match_result_for(state):
                        self.result_button.pack(side='left', padx=(8, 0))
                    else:
                        self.result_button.pack_forget()
                    label = self.lobby.map_label(state['map']) or state['map']
                    phase = state['phase']
                    summary = {'idle': 'Play Now starts the server',
                               'loading': 'Preparing server (up to 3 minutes)', 'playing': label,
                               'voting': 'Voting for the next round', 'traveling': 'Loading the next map'}[phase]
                    team_size = state.get('teamSize', 12)
                    if type(team_size) is not int or not 1 <= team_size <= 64:
                        team_size = 12
                    self.format_label.set(f'{team_size} vs. {team_size} · Bots fill open slots')
                    self.status.set(state.get('error') or f'{summary} · {state["players"]}/{2 * team_size} players')
        except queue.Empty:
            pass
        self.drop_ghost_place(public)
        state = self.state
        if public and state.get('phase') == 'playing' and state.get('team'):
            current = game.public_round
            round_id = state.get('round')
            # FIX(ubuntu-public-round) #981
            # Depends on: the Ubuntu worker already handling travel for GameHandoff.
            if (current and current[0] == state.get('id') and type(round_id) is int and round_id > current[1]
                    and callable(getattr(game, 'continue_public', None))):
                self.submit('continue', lambda: game.continue_public((current[0], round_id)))
        if public and ui.game_status != 'playing':
            self.status.set(ui.status.get())
        blocked = ui.room is not None or ui.lobby_start is not None or ui.watch_id is not None
        if (not blocked or public) and self.cancel_pickup is None:
            self.follow_round(state, game, active, public)
        self.follow_queue(state, game, active, blocked)
        between = self.between is not None and not active
        continuing = 'continue' in self.pending
        joinable = state.get('phase') in ('idle', 'playing') or (
            isinstance(state.get('joinChoices'), dict) and state.get('phase') in ('loading', 'voting', 'traveling'))
        can_join = joinable and not blocked and not active and not continuing and 'start' not in self.pending
        if blocked and not public:
            self.status.set('Leave your other lobby or stop watching first.')
        elif 'start' in self.pending:
            self.status.set('Joining the public lobby… Startup can take up to three minutes.')
        self.render_teams(state, can_join)
        self.refresh_mode_controls()
        waiting = getattr(self, 'queued', None) is not None
        can_cancel = waiting or self.cancel_pickup is not None
        self.leave.configure(text='Leave queue' if can_cancel else 'Leave game',
                             state='normal' if public or continuing or between or can_cancel else 'disabled')
        self.refresh_ballot(state, (public and ui.game_status == 'playing') or between or waiting)
        now = time.monotonic()
        browsing = ui.current_panel == 'lobbies' and ui.entry_open and ui.play_entry_mode not in ('create', 'code')
        if now >= self.poll_at and (public or between or waiting or ui.current_panel == 'public' or browsing):
            self.poll_at = now + 2
            self.submit('poll', lambda: self.lobby.public_state(renew=public))
        self.desktop.schedule_ui(150, self.tick)

RANKED_TOTALS = (
    ('kills', 'Kills', 51, ('kills', 'kill')),
    ('deaths', 'Deaths', 62, ('deaths', 'death')),
    ('assists', 'Assists', 63, ('assists', 'assist', 'killassists')),
    ('captures', 'Captures', 75, ('captures', 'capture', 'flagcaptures', 'flagcapture', 'flagcaps')),
    ('returns', 'Returns', 68, ('returns', 'return', 'flagreturns', 'flagreturn')),
    ('grabs', 'Grabs', 57, ('flaggrabs',)),
    ('held', 'Flag time', 75, ('flagheldseconds',)),
)
RANKED_SUMMARY_KEYS = {key for _, _, _, keys in RANKED_TOTALS for key in keys}


def ranked_stat_key(key):
    name = key.rsplit('.', 1)[-1].lower().removeprefix('stat_')
    return re.sub(r'[^a-z0-9]', '', name)


def local_board_id(profile):
    # Match the public career ID only. Never create an identity just to view stats.
    try:
        from player_identity import IDENTITY_FILE
        from player_key_backup import fingerprint, read_key
        return 'k_' + fingerprint(read_key(profile / IDENTITY_FILE))
    except (ImportError, ValueError, OSError):
        return None


# FIX(ranked-role-labels) #1032
# Depends on: ranked host roleOptions, parallel queuedRoles and authenticated room.myRole.
RANKED_ROLES = {
    'Flex': 'Flex', 'Capper': 'Capper', 'MO': 'Medium Offense', 'HO': 'Heavy Offense',
    'MD': 'Medium Defense', 'LD': 'Light Defense', 'HoF': 'Heavy on Flag',
}


def ranked_role(code):
    return RANKED_ROLES.get(code) if isinstance(code, str) else None


def ranked_roles(rows, count):
    if isinstance(rows, list) and len(rows) == count and all(
            ranked_role(code) for code in rows):
        return tuple(RANKED_ROLES[code] for code in rows)
    return ()


class RankedPugPanel:
    """Launcher views for the current ranked room and its published statistics."""

    def __init__(self, tk, desktop, lobby):
        from tkinter import ttk
        from desktop_launcher import BG, MUTED, PANEL, team_name

        self.ui, self.lobby = desktop, lobby
        self.state, self.ranked_rows = {}, {}
        self.board_id = None
        self.responses = queue.Queue()
        self.pending = set()
        self.poll_at = 0
        self.offset = 0
        self.board_query = ''
        self.board_sort = 'mu'
        self.queue_revision = self.poll_revision = 0
        self.discord_linked = False
        self.ranked_invite = os.environ.pop('PHOENIX_RANKED_INVITE', None)
        self.ranked_supported = getattr(lobby, 'pug_supported', True)
        career_supported = getattr(lobby, 'career_supported', False)
        shared_ranked = career_supported and getattr(lobby, 'shared_ranked_supported', False)
        self.stats_view = 'career' if career_supported else 'ranked'
        self.stats_views = {}
        self.panel = panel = tk.Frame(desktop.root, bg=BG)
        self.stats_panel = stats = tk.Frame(desktop.root, bg=BG)
        if self.ranked_supported:
            desktop.button(desktop.play_actions, 'Ranked PUG 7v7', lambda: desktop.show_panel('pug'), False).pack(
                side='left', padx=(6, 0))
        desktop.button(desktop.sidebar, 'Stats', lambda: desktop.show_panel('stats'), False).pack(
            fill='x', padx=18, pady=(6, 0))

        desktop.panel_heading(panel, 'Ranked PUG', 26)
        self.status = tk.StringVar()
        status = desktop.label(panel, '', 11, color=MUTED)
        status.configure(textvariable=self.status, justify='left', wraplength=550)
        status.pack(anchor='w', pady=(5, 12))
        controls = tk.Frame(panel, bg=BG)
        controls.pack(fill='x', pady=(0, 12))
        self.join = desktop.button(controls, 'Join 7v7 queue', self.join_queue)
        self.leave = desktop.button(controls, 'Leave queue', lambda: self.action('leave'), False)
        self.launch = desktop.button(controls, 'Launch game', self.launch_game)
        for button in (self.join, self.leave, self.launch):
            button.pack(side='left', padx=(0, 8))
        self.discord_link = None
        if getattr(lobby, 'pug_discord_supported', False):
            self.discord_link = desktop.button(controls, 'Link Discord', self.link_discord, False)
            self.discord_link.pack(side='left')
            invitations = tk.Frame(panel, bg=BG)
            invitations.pack(fill='x', pady=(0, 6))
            desktop.button(invitations, 'Paste invitation', self.paste_invitation, False).pack(side='left')
            if os.name == 'nt':
                desktop.button(invitations, 'Enable DM launch', self.enable_dm_launch, False).pack(side='left', padx=6)
                desktop.label(invitations, 'Older shortcut? Enable again once.', 10, color=MUTED).pack(side='left')

        self.role_row = tk.Frame(panel, bg=BG)
        desktop.label(self.role_row, 'Queue role', 11, color=MUTED).pack(side='left', padx=(0, 8))
        self.selected_role = tk.StringVar(value='Flex')
        self.role_picker = ttk.Combobox(self.role_row, textvariable=self.selected_role, width=19, state='readonly')
        self.role_picker.pack(side='left', padx=(0, 8))
        self.change_role = desktop.button(self.role_row, 'Update queued role', self.join_queue, False)
        self.change_role.pack(side='left')

        self.ballot = tk.Frame(panel, bg=BG)
        self.ballot.pack(fill='x', pady=(0, 14))
        self.votes = []
        for col in range(3):
            self.ballot.columnconfigure(col, weight=1, uniform='ballot')
            button = desktop.button(self.ballot, '', lambda index=col: self.vote(index), False)
            button.configure(anchor='center', justify='center', wraplength=155)
            button.grid(row=0, column=col, sticky='nsew', padx=(0, 7))
            self.votes.append(button)
        self.roster = tk.Frame(panel, bg=PANEL, padx=12, pady=10)
        self.roster.pack(fill='both', expand=True)
        self.roster.rowconfigure(0, weight=1)
        self.teams = {}
        # FIX(team-names-everywhere) #1133: the ranked teams, a bot's team and the score column use the shared names.
        # Depends on: desktop_launcher.team_name.
        for column, (side, label, color) in enumerate((('blue', team_name('blue'), '#80c8ff'),
                                                       ('red', team_name('red'), '#ff9a9a'))):
            self.roster.columnconfigure(column, weight=1, uniform='teams')
            card = tk.Frame(self.roster, bg=PANEL)
            card.grid(row=0, column=column, sticky='nsew')
            desktop.label(card, label, 12, True, color=color, bg=PANEL).pack(anchor='w')
            names = desktop.label(card, '', 10, bg=PANEL)
            names.configure(justify='left', anchor='nw')
            names.pack(fill='both', expand=True, pady=(5, 0))
            self.teams[side] = names

        self.queue_names = self.queue_roles = ()
        self.queue_card = tk.Frame(self.roster, bg=PANEL)
        self.queue_tree = self.career_tree(tk, ttk, self.queue_card, PANEL,
                                           (('position', 'Position', 80), ('name', 'Queued player', 190),
                                            ('role', 'Queue role', 170)),
                                           expand=True)
        self.queue_tree.column('position', stretch=False)
        self.queue_tree.configure(selectmode='none')

        if career_supported:
            boards = getattr(lobby, 'career_boards', False)
            if self.ranked_supported or shared_ranked or boards:
                views = tk.Frame(stats, bg=BG)
                views.pack(fill='x', pady=(0, 8))
                tabs = [('career', 'Career')]
                if boards:
                    tabs.extend([('board-ranked', 'Ranked'), ('board-pubs', 'Pubs')])
                if shared_ranked:
                    tabs.append(('shared-ranked', 'Shared ranked'))
                if self.ranked_supported:
                    tabs.append(('ranked', 'Host ranked' if shared_ranked else 'Ranked PUG'))
                for name, label in tabs:
                    desktop.button(views, label, lambda view=name: self.open_stats_view(view), False).pack(
                        side='left', padx=(0, 8))
            self.build_career_view(tk, ttk, stats, BG)
            self.stats_views['career'] = self.career_stats
            if boards:
                for pool in ('ranked', 'pubs'):
                    self.build_board(tk, ttk, stats, BG, pool)
            if shared_ranked:
                self.build_shared_ranked_view(tk, ttk, stats, BG)
        self.ranked_stats = stats = tk.Frame(stats, bg=BG)
        if self.ranked_supported:
            self.stats_views['ranked'] = self.ranked_stats
        if self.stats_view == 'ranked':
            self.ranked_stats.pack(fill='both', expand=True)
        desktop.panel_heading(stats, 'Ranked stats', 26)
        search = tk.Frame(stats, bg=BG)
        search.pack(fill='x', pady=(10, 8))
        self.query = tk.StringVar()
        entry = ttk.Entry(search, textvariable=self.query, width=22)
        entry.bind('<Return>', lambda _event: self.filter_board())
        search_players = desktop.button(search, 'Search players', self.filter_board, False)
        my_stats = desktop.button(search, 'My stats', lambda: self.load_stats(profile=None), False)
        self.back = desktop.button(search, 'Previous', lambda: self.page(-25), False)
        self.next = desktop.button(search, 'Next', lambda: self.page(25), False)
        if desktop.embedded:
            stats_buttons = (search_players, my_stats, self.back, self.next)
            def layout_search(width):
                minimum = sum(widget.winfo_reqwidth() + 6 for widget in (entry, *stats_buttons))
                compact = width < minimum
                entry.grid(row=0, column=0, columnspan=4 if compact else 1, sticky='ew', padx=(0, 6))
                search.columnconfigure(0, weight=int(not compact))
                search.columnconfigure(4, weight=int(compact))
                for index, button in enumerate(stats_buttons):
                    button.grid(row=int(compact), column=index if compact else index + 1,
                                sticky='w', padx=(0, 6), pady=(4 if compact else 0, 0))

            layout_search(float('inf'))
            search.bind('<Configure>', lambda event: layout_search(event.width))
        else:
            entry.pack(side='left')
            search_players.pack(side='left', padx=6)
            my_stats.pack(side='left')
            self.next.pack(side='right')
            self.back.pack(side='right', padx=6)
        headings = (('rank', 'Rank', 50), ('name', 'Player', 145), ('mu', 'μ', 56),
                    ('record', 'W–L–D', 80)) + tuple((key, title, width) for key, title, width, _ in RANKED_TOTALS)
        board = tk.Frame(stats, bg=BG)
        board.pack(fill='both', expand=True)
        self.table = ttk.Treeview(board, columns=[item[0] for item in headings],
                                  show='headings', style='Live.Treeview', selectmode='browse', height=8)
        scroll = ttk.Scrollbar(board, orient='vertical', command=self.table.yview)
        horizontal = ttk.Scrollbar(board, orient='horizontal', command=self.table.xview)
        self.table.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        board.rowconfigure(0, weight=1)
        board.columnconfigure(0, weight=1)
        self.table.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        sorts = {'rank': 'mu', 'mu': 'mu', 'record': 'wins', 'grabs': 'flagGrabs', 'held': 'flagHeldSeconds'}
        for key, title, width in headings:
            self.table.heading(key, text=title)
            if key in sorts:
                self.table.heading(key, command=lambda sort=sorts[key]: self.sort_board(sort))
            self.table.column(key, width=width, minwidth=width, stretch=key == 'name',
                              anchor='w' if key == 'name' else 'center')
        self.table.bind('<<TreeviewSelect>>', self.select_ranked_player)
        self.profile = tk.StringVar()
        ttk.Label(stats, textvariable=self.profile, wraplength=575, justify='left').pack(
            anchor='w', fill='x', pady=(8, 0))
        profile_box = tk.Frame(stats, bg=BG)
        profile_box.pack(fill='both', pady=(4, 0))
        self.detail = ttk.Treeview(profile_box, columns=('stat', 'total'), show='headings',
                                   style='Live.Treeview', height=4 if desktop.embedded else len(RANKED_TOTALS))
        self.detail.heading('stat', text='Statistic')
        self.detail.heading('total', text='Career total')
        detail_scroll = ttk.Scrollbar(profile_box, orient='vertical', command=self.detail.yview)
        self.detail.configure(yscrollcommand=detail_scroll.set)
        self.detail.pack(side='left', fill='both', expand=True)
        detail_scroll.pack(side='right', fill='y')
        self.render()
        desktop.schedule_ui(150, self.tick)

    def build_career_view(self, tk, ttk, parent, background):
        self.career_stats = panel = tk.Frame(parent, bg=background)
        panel.pack(fill='both', expand=True)
        self.career_offset = 0
        self.career_message = tk.StringVar()
        self.career_history_message = tk.StringVar()
        self.career_opponents = tk.StringVar()
        self.ui.panel_heading(panel, 'Career stats', 26)
        controls = tk.Frame(panel, bg=background)
        controls.pack(fill='x', pady=(8, 6))
        self.career_back = self.ui.button(controls, 'Previous', lambda: self.load_career(-25), False)
        self.career_next = self.ui.button(controls, 'Next', lambda: self.load_career(25), False)
        self.ui.button(controls, 'Refresh', self.load_career, False).pack(side='right')
        for button in (self.career_back, self.career_next):
            button.pack(side='left', padx=(0, 8))
            button.configure(state='disabled')
        self.career_table = self.career_tree(tk, ttk, panel, background, (
            ('name', 'Player', 145), ('matches', 'Matches', 66), ('kills', 'Kills', 52),
            ('deaths', 'Deaths', 59), ('assists', 'Assists', 59), ('captures', 'Caps', 52),
            ('returns', 'Returns', 64), ('flagGrabs', 'Grabs', 55), ('flagHeldSeconds', 'Flag time', 68),
        ), expand=True)
        self.career_table.bind('<<TreeviewSelect>>', self.load_career_history)
        ttk.Label(panel, textvariable=self.career_message, wraplength=575).pack(anchor='w', pady=(4, 0))
        ttk.Label(panel, textvariable=self.career_history_message, wraplength=575).pack(anchor='w', pady=(6, 0))
        ttk.Label(panel, textvariable=self.career_opponents, wraplength=700, justify='left').pack(anchor='w', pady=(2, 0))
        self.career_history = self.career_tree(tk, ttk, panel, background, (
            ('map', 'Recent matches', 145), ('region', 'Server region', 100), ('kind', 'Lobby', 85),
            ('score', 'Score', 65), ('kills', 'Kills', 52), ('deaths', 'Deaths', 58),
        ), expand=False)

    metals = (('Fe', 'Iron'), ('Pb', 'Lead'), ('Al', 'Aluminium'), ('Zn', 'Zinc'), ('Cu', 'Copper'),
              ('Ni', 'Nickel'), ('Sn', 'Tin'), ('Ag', 'Silver'), ('Pd', 'Palladium'), ('Pt', 'Platinum'),
              ('Au', 'Gold'), ('Rh', 'Rhodium'))

    base_columns = (('baseRepair', 'Base repair', 132), ('baseDestruction', 'Base destruction', 160))

    @staticmethod
    def base_value(stats, key):
        value = stats.get(key)
        if value is None:
            return '—'
        if type(value) is not int or value < 0:
            raise ValueError('Invalid base counter')
        return str(value)

    def build_board(self, tk, ttk, parent, background, pool):
        view = self.stats_views['board-' + pool] = tk.Frame(parent, bg=background)
        view.offset, view.sort = 0, 'overall'
        controls = tk.Frame(view, bg=background)
        controls.pack(fill='x', pady=6)
        self.ui.label(controls, pool.title(), 18, True).pack(side='left')
        view.season = None
        view.period = ttk.Combobox(controls, state='disabled', values=('All time',), width=14)
        view.period.current(0)
        view.period.pack(side='left', padx=6)
        view.period.bind('<<ComboboxSelected>>', lambda _: self.change_season(pool))
        # FIX(pub-board-selection) T3BackEndServer#780
        # Depends on: careerFilters v1 echoes the selected mode and map on all Pubs views.
        view.mode = view.map_id = None
        view.filters = pool == 'pubs' and getattr(self.lobby, 'career_filters', False)
        if view.filters:
            bar = tk.Frame(view, bg=background)
            bar.pack(fill='x', pady=(0, 5))
            view.modes = ('All modes', 'CTF', 'TDM', 'Arena')
            view.mode_picker = ttk.Combobox(bar, values=view.modes, state='disabled', width=13)
            view.map_picker = ttk.Combobox(bar, values=('All maps',), state='disabled', width=28)
            for picker in (view.mode_picker, view.map_picker):
                picker.current(0)
                picker.pack(side='left', padx=4)
                picker.bind('<<ComboboxSelected>>', lambda _: self.change_season(pool))
        if getattr(self.lobby, 'career_bots', False):
            self.build_bot_board(tk, ttk, parent, background, pool)
            self.ui.button(controls, 'Top 5 bots', lambda: self.open_stats_view('bots-' + pool),
                           False).pack(side='left', padx=6)
        if getattr(self.lobby, 'career_bests', False):
            self.build_bests(tk, ttk, parent, background, pool)
            self.ui.button(controls, 'My stats', lambda: self.open_stats_view('bests-' + pool),
                           False).pack(side='left', padx=8)
        for label, step in [('Refresh', 0), ('Next', 25), ('Previous', -25)]:
            button = self.ui.button(controls, label, lambda n=step: self.load_board(pool, n), False)
            button.pack(side='right', padx=3)
            if step:
                button.configure(state='disabled')
                setattr(view, label.lower(), button)
        columns = (('name', 'Player', 145), ('overall', 'Overall', 78), ('matches', 'Games', 68),
                   ('kills', 'Kills', 85), ('deaths', 'Deaths', 85), ('kd', 'K/D', 92), ('assists', 'Assists', 85),
                   ('captures', 'Caps', 80), ('returns', 'Returns', 88), ('flagGrabs', 'Grabs', 80),
                   ('flagHeldSeconds', 'Carry', 108))
        if getattr(self.lobby, 'career_speed', False):
            columns += (('topSpeedKmh', 'Peak km/h', 112),)
        if getattr(self.lobby, 'career_life', False):
            columns += (('avgLifeMs', 'Avg life', 120), ('longestLifeMs', 'Longest life', 124))
        if getattr(self.lobby, 'career_distance', False):
            columns += (('longestKillM', 'Longest kill (m)', 154),)
        if getattr(self.lobby, 'career_midairs', False):
            columns += (('midairKills', 'Mid-air kills', 132),)
        if getattr(self.lobby, 'career_base_stats', False):
            columns += self.base_columns
        view.table = tree = self.career_tree(tk, ttk, view, background, columns, expand=True)
        tree.tag_configure('self', foreground='#ffcb7c')
        view.titles = {key: title for key, title, _ in columns}
        for key in list(view.titles)[1:]:
            tree.heading(key, command=lambda field=key: self.load_board(pool, sort=field))
        view.message = tk.StringVar()
        view.tip = tk.StringVar()
        ttk.Label(view, textvariable=view.message).pack(anchor='w')
        ttk.Label(view, textvariable=view.tip).pack(anchor='w')

        def hover(event):
            item = tree.identify_row(event.y)
            column = tree.identify_column(event.x)
            value = tree.set(item, column) if item and column and column != '#0' else ''
            symbol = value.split(' ')[-1] if column not in ('#1', '#3') else ''
            text = 'Iron (unranked)' if symbol == '*' else dict(self.metals).get(symbol, '')
            if column and column != '#0' and tree.column(column, 'id') == 'topSpeedKmh':
                text = (text + ' · ' if text else '') + 'Sampled peak speed. Metal uses the average of match peaks.'
            if column and column != '#0':
                key = tree.column(column, 'id')
                if key in ('baseRepair', 'baseDestruction'):
                    text = (text + ' · ' if text else '') + 'Retail base stat across all assets. Metal uses the average per reporting game.'
                elif key == 'midairKills':
                    text = (text + ' · ' if text else '') + 'Kills against airborne players. Only fully observed games count.'
                elif key == 'longestKillM':
                    text = (text + ' · ' if text else '') + 'Player separation at the kill. Metal uses the mean of match records.'
                elif key == 'avgLifeMs':
                    text = (text + ' · ' if text else '') + 'Observed time alive divided by observed lives.'
                elif key == 'longestLifeMs':
                    text = (text + ' · ' if text else '') + 'Longest observed life. Metal uses the mean of match records.'
            view.tip.set(text)

        tree.bind('<Motion>', hover)
        tree.bind('<Leave>', lambda _: view.tip.set(''))

    def build_bot_board(self, tk, ttk, parent, background, pool):
        view = self.stats_views['bots-' + pool] = tk.Frame(parent, bg=background)
        header = tk.Frame(view, bg=background)
        header.pack(fill='x', pady=6)
        self.ui.label(header, 'Top 5 bots  /  ' + pool.title(), 18, True).pack(side='left')
        self.ui.button(header, 'Back to board', lambda: self.open_stats_view('board-' + pool),
                       False).pack(side='right')
        self.ui.button(header, 'Refresh', lambda: self.load_bots(pool), False).pack(side='right', padx=6)
        view.message = tk.StringVar()
        ttk.Label(view, textvariable=view.message, wraplength=650).pack(anchor='w', pady=6)
        view.table = self.career_tree(tk, ttk, view, background, (
            ('name', 'Bot', 140), ('map', 'Map', 150), ('region', 'Region', 90), ('team', 'Team', 110),
            ('kills', 'Kills', 60), ('deaths', 'Deaths', 70), ('assists', 'Assists', 70),
            ('captures', 'Caps', 60), ('returns', 'Returns', 74)), expand=True)

    def load_bots(self, pool):
        key = 'bots-' + pool
        if key in self.pending:
            return
        view = self.stats_views[key]
        view.table.delete(*view.table.get_children())
        view.message.set('Loading bot scores...')
        period = self.board_period(pool)
        self.submit(key, lambda: self.lobby.career(pool=pool, sort='bots', offset=0, **period))

    def render_bots(self, pool, response):
        from desktop_launcher import team_name
        view = self.stats_views['bots-' + pool]
        view.table.delete(*view.table.get_children())
        try:
            bots = response['bots']
            if (response['pool'] != pool or response['sort'] != 'bots' or 'players' in response
                    or not self.matches_selection(pool, response)
                    or not isinstance(bots, list) or len(bots) > 5):
                raise ValueError
            rows = []
            for bot in bots:
                counts = [bot[k] for k in ('kills', 'deaths', 'assists', 'captures', 'returns')]
                if (any(type(v) is not int or not 0 <= v <= 1_000_000_000 for v in counts)
                        or bot['team'] not in ('blue', 'red')
                        or not all(isinstance(bot[k], str) and bot[k].isprintable() for k in ('name', 'region', 'map'))):
                    raise ValueError
                rows.append((bot['name'], self.lobby.map_label(bot['map']), bot['region'], team_name(bot['team']), *counts))
        except (KeyError, TypeError, ValueError):
            view.message.set('Invalid bot scores. Refresh to try again.')
            return
        label = self.selection_label(pool)
        view.message.set(label + ' / ' + ('Most kills in a single match. Bots never earn player ranks.' if rows
                                         else 'No bot scores recorded in this pool yet.'))
        for row in rows:
            view.table.insert('', 'end', values=row)

    def build_bests(self, tk, ttk, parent, background, pool):
        from desktop_launcher import team_name
        view = self.stats_views['bests-' + pool] = tk.Frame(parent, bg=background)
        header = tk.Frame(view, bg=background)
        header.pack(fill='x', pady=6)
        self.ui.label(header, 'My stats · ' + pool.title(), 18, True).pack(side='left')
        self.ui.button(header, 'Back to board', lambda: self.open_stats_view('board-' + pool),
                       False).pack(side='right')
        self.ui.button(header, 'Refresh', lambda: self.load_bests(pool), False).pack(side='right', padx=6)
        view.message = tk.StringVar()
        ttk.Label(view, textvariable=view.message, wraplength=650).pack(anchor='w', pady=4)
        view.records = tk.StringVar()
        self.ui.label(view, 'Single-match bests', 13, True).pack(anchor='w')
        ttk.Label(view, textvariable=view.records, wraplength=650).pack(anchor='w', pady=(4, 10))
        self.ui.label(view, 'Recent games · newest first', 13, True).pack(anchor='w', pady=4)
        columns = (
            ('map', 'Map', 145), ('region', 'Region', 90), ('mode', 'Mode', 70), ('kind', 'Lobby', 80),
            ('score', f"{team_name('blue')} – {team_name('red')}", 170), ('kills', 'Kills', 60), ('deaths', 'Deaths', 66),
            ('assists', 'Assists', 66), ('caps', 'Caps', 60), ('returns', 'Returns', 74),
            ('grabs', 'Grabs', 65), ('carry', 'Carry', 75))
        if getattr(self.lobby, 'career_speed', False):
            columns += (('topSpeedKmh', 'Peak km/h', 100),)
        if getattr(self.lobby, 'career_life', False):
            columns += (('avgLifeMs', 'Avg life', 120), ('longestLifeMs', 'Longest life', 124))
        if getattr(self.lobby, 'career_distance', False):
            columns += (('longestKillM', 'Longest kill (m)', 154),)
        if getattr(self.lobby, 'career_midairs', False):
            columns += (('midairKills', 'Mid-air kills', 132),)
        if getattr(self.lobby, 'career_base_stats', False):
            columns += self.base_columns
        view.table = self.career_tree(tk, ttk, view, background, columns, expand=True)

    @staticmethod
    def midair_kills(stats):
        value = stats.get('midairKills')
        if value is None:
            return '—'
        if type(value) is not int or not 0 <= value <= stats['kills']:
            raise ValueError('Invalid mid-air kill count')
        return str(value)

    @staticmethod
    def kill_distance(stats):
        if not isinstance(stats, dict):
            raise ValueError('Invalid distance record')
        value = stats.get('longestKillM')
        if value is None:
            return '—'
        if type(value) not in (int, float) or not 0 <= value <= 1_000_000_000:
            raise ValueError('Invalid kill distance')
        return f'{value:.1f}'

    @staticmethod
    def peak_speed(stats):
        if not isinstance(stats, dict):
            raise ValueError('Invalid speed record')
        value = stats.get('topSpeedKmh')
        if value is None:
            return '—'
        if type(value) not in (int, float) or not 0 <= value <= 1_000_000_000:
            raise ValueError('Invalid peak speed')
        return f'{value:.1f}'

    @staticmethod
    def life_time(ms):
        if ms is None:
            return '—'
        if type(ms) not in (int, float) or not 0 <= ms <= 1_000_000_000:
            raise ValueError('Invalid life duration')
        minutes, tenths = divmod(round(ms / 100), 600)
        return f'{minutes}:{tenths / 10:04.1f}'

    @classmethod
    def match_life_times(cls, stats):
        lives, total, longest = (stats.get(key) for key in ('lives', 'aliveMs', 'longestLifeMs'))
        if lives is total is longest is None:
            return ('—', '—')
        if (any(type(n) is not int for n in (lives, total, longest))
                or lives < 1 or not 0 <= longest <= total <= longest * lives):
            raise ValueError('Invalid life totals')
        return cls.life_time(total / lives), cls.life_time(longest)

    def load_bests(self, pool):
        key = 'bests-' + pool
        if key in self.pending:
            return
        view = self.stats_views[key]
        view.table.delete(*view.table.get_children())
        view.records.set('')
        profile = self.board_id
        if not profile:
            view.message.set('Sign in with a player key to see your records.')
            return
        view.message.set('Loading personal records…')
        period = self.board_period(pool)
        self.submit(key, lambda: self.lobby.career(pool=pool, profile=profile, **period))

    def render_bests(self, pool, response):
        view = self.stats_views['bests-' + pool]
        view.table.delete(*view.table.get_children())
        view.records.set('')
        try:
            matches, recent, best = response['matches'], response['recent'], response['best']
            if (not self.board_id or response['playerId'] != self.board_id or response['pool'] != pool
                    or not self.matches_selection(pool, response)
                    or type(matches) is not int or matches < 0 or not isinstance(recent, list)
                    or len(recent) != min(matches, 20)):
                raise ValueError
            if matches == 0 and best is None:
                view.message.set(self.selection_label(pool) + ' / No completed games in this pool yet.')
                return
            records = (f"Kills {best['kills']}   ·   Fewest deaths {best['deaths']}   ·   K/D {best['kd']:.2f}"
                       f"   ·   Assists {best['assists']}\nCaps {best['captures']}   ·   Returns {best['returns']}"
                       f"   ·   Grabs {best['flagGrabs']}   ·   Carry {self.duration(best['flagHeldSeconds'])}")
            speed = 'topSpeedKmh' in view.table['columns']
            if speed:
                records += f'   ·   Peak km/h {self.peak_speed(best)}'
            life = 'avgLifeMs' in view.table['columns']
            if life:
                records += (f"\nBest match avg life {self.life_time(best.get('avgLifeMs'))}"
                            f"   ·   Longest life {self.life_time(best.get('longestLifeMs'))}")
            rows = []
            base = 'baseRepair' in view.table['columns']
            midairs = 'midairKills' in view.table['columns']
            if midairs:
                records += f'   ·   Mid-air kills {self.midair_kills(best)}'
            distance = 'longestKillM' in view.table['columns']
            if distance:
                records += f'   ·   Longest kill (m) {self.kill_distance(best)}'
            if base:
                records += '\n' + '   ·   '.join(f'{title} {self.base_value(best, key)}'
                                                  for key, title, _ in self.base_columns)
            for game in recent:
                if game['kind'] not in (('ranked',) if pool == 'ranked' else ('public', 'private')):
                    raise ValueError
                stats = game['stats']
                mode = {'ctf': 'CTF', 'tdm': 'TDM', 'ta_arena': 'Arena'}[game['mode']]
                rows.append((self.lobby.map_label(game['map']), game['region'], mode, game['kind'].title(),
                             f"{game['blue']}–{game['red']}", stats['kills'], stats['deaths'], stats['assists'],
                             stats['captures'], stats['returns'], stats['flagGrabs'], self.duration(stats['flagHeldSeconds'])))
                if speed:
                    rows[-1] += (self.peak_speed(stats),)
                if life:
                    rows[-1] += self.match_life_times(stats)
                if distance:
                    rows[-1] += (self.kill_distance(stats),)
                if midairs:
                    rows[-1] += (self.midair_kills(stats),)
                if base:
                    rows[-1] += tuple(self.base_value(stats, key) for key, _, _ in self.base_columns)
        except (KeyError, TypeError, ValueError, OverflowError):
            view.message.set('Invalid personal stats. Refresh to try again.')
            return
        view.message.set(f'{self.selection_label(pool)} games: {matches}   ·   Showing the latest {len(rows)}')
        view.records.set(records)
        for row in rows:
            view.table.insert('', 'end', values=row)

    def board_period(self, pool):
        view = self.stats_views['board-' + pool]
        return {key: value for key, value in (
            ('season', view.season), ('mode', view.mode), ('map', view.map_id)) if value}

    def selection_label(self, pool):
        view = self.stats_views['board-' + pool]
        labels = [view.period.get()]
        if view.mode:
            labels.append(view.mode_picker.get())
        if view.map_id:
            labels.append(view.map_id)
        return ' / '.join(labels)

    def matches_selection(self, pool, response):
        selection = self.board_period(pool)
        return all(response.get(key) == selection.get(key) for key in ('season', 'mode', 'map'))

    def change_season(self, pool):
        view = self.stats_views['board-' + pool]
        if any(prefix + pool in self.pending for prefix in ('board-', 'bests-', 'bots-')):
            view.period.set(view.season or 'All time')
            if view.filters:
                view.mode_picker.current((None, 'ctf', 'tdm', 'ta_arena').index(view.mode))
                view.map_picker.set(view.map_id or 'All maps')
            view.message.set('Wait for the current request before changing filters.')
            return
        choice = view.period.get()
        if choice not in view.period['values']:
            view.period.set(view.season or 'All time')
            return
        if view.filters:
            if view.mode_picker.current() < 0 or view.map_picker.current() < 0:
                return
            view.mode = (None, 'ctf', 'tdm', 'ta_arena')[view.mode_picker.current()]
            view.map_id = view.map_picker.get() if view.map_picker.current() else None
        view.season = None if choice == 'All time' else choice
        view.offset = 0
        view.table.delete(*view.table.get_children())
        view.next.configure(state='disabled')
        view.previous.configure(state='disabled')
        view.tip.set('')
        self.load_board(pool, sort=view.sort)

    def load_board(self, pool, change=0, *, sort=None):
        key = 'board-' + pool
        if key in self.pending:
            return
        view = self.stats_views[key]
        offset = 0 if sort else max(0, view.offset + change)
        field = sort or view.sort
        view.message.set('Loading player stats…')
        period = self.board_period(pool)
        self.submit(key, lambda: (offset, field, self.lobby.career(pool=pool, sort=field, offset=offset, **period)))

    def render_board(self, pool, offset, sort, response):
        view = self.stats_views['board-' + pool]
        try:
            maps = response.get('maps', []) if isinstance(response, dict) else None
            if view.filters and (not isinstance(maps, list) or any(
                    not isinstance(m, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,39}', m)
                    for m in maps) or len(set(maps)) != len(maps) or (view.map_id and view.map_id not in maps)):
                raise ValueError
            seasons = response.get('seasons', []) if isinstance(response, dict) else None
            if (not isinstance(seasons, list) or any(not isinstance(s, str) or not re.fullmatch(
                    r'[A-Za-z][A-Za-z0-9_-]{0,31}', s) for s in seasons) or len(set(seasons)) != len(seasons)
                    or not self.matches_selection(pool, response) or (view.season and view.season not in seasons)):
                raise ValueError
            if (response['pool'] != pool or response['sort'] != sort or type(response['more']) is not bool
                    or not isinstance(response['players'], list) or len(response['players']) > 25):
                raise ValueError
            rows = []
            for player in response['players']:
                if not re.fullmatch('k_[a-f0-9]{32}', player['playerId']):
                    raise ValueError
                own = player['playerId'] == self.board_id
                values = [player['name'] + (' (you)' if own else '')]
                for key in list(view.titles)[1:]:
                    if key == 'matches':
                        values.append(player[key])
                        continue
                    if key in ('baseRepair', 'baseDestruction', 'midairKills', 'longestKillM', 'topSpeedKmh', 'avgLifeMs', 'longestLifeMs') and player.get(key) is None:
                        values.append('—')
                        continue
                    rank = player['ranks'][key]
                    if type(rank) is not int or not 1 <= rank <= len(self.metals):
                        raise ValueError
                    symbol = self.metals[rank-1][0]
                    if key == 'topSpeedKmh':
                        badge = symbol if player['speedMatches'] >= response['minimumMatches'] else 'Fe *'
                        values.append(f'{self.peak_speed(player)} {badge}')
                    elif key in ('baseRepair', 'baseDestruction'):
                        badge = symbol if player[key + 'Matches'] >= response['minimumMatches'] else 'Fe *'
                        values.append(f'{self.base_value(player, key)} {badge}')
                    elif key == 'midairKills':
                        badge = symbol if player['midairMatches'] >= response['minimumMatches'] else 'Fe *'
                        values.append(f'{self.midair_kills(player)} {badge}')
                    elif key == 'longestKillM':
                        badge = symbol if player['distanceMatches'] >= response['minimumMatches'] else 'Fe *'
                        values.append(f'{self.kill_distance(player)} {badge}')
                    elif key in ('avgLifeMs', 'longestLifeMs'):
                        badge = symbol if player['lifeMatches'] >= response['minimumMatches'] else 'Fe *'
                        values.append(f'{self.life_time(player[key])} {badge}')
                    elif key == 'overall':
                        values.append(symbol if player['qualified'] else 'Fe *')
                    else:
                        value = player[key]
                        if key == 'flagHeldSeconds':
                            value = self.duration(value)
                        elif key == 'kd':
                            value = f'{value:.2f}'
                        values.append(f'{value} {symbol}')
                rows.append((values, own))
            minimum = response['minimumMatches']
        except (KeyError, TypeError, ValueError, OverflowError):
            view.message.set('Invalid player stats. Refresh to try again.')
            return
        view.tip.set('')
        if view.filters:
            view.map_picker.configure(values=('All maps', *maps), state='readonly' if maps else 'disabled')
            view.mode_picker.configure(state='readonly' if 'maps' in response else 'disabled')
        if getattr(self.lobby, 'career_seasons', False):
            view.period.configure(values=('All time', *seasons), state='readonly' if seasons else 'disabled')
        view.offset, view.sort = offset, sort
        view.table.delete(*view.table.get_children())
        for row, own in rows:
            view.table.insert('', 'end', values=row, tags=('self',) if own else ())
        view.previous.configure(state='normal' if offset else 'disabled')
        view.next.configure(state='normal' if response['more'] and offset < 99975 else 'disabled')
        view.message.set(f'Sorted by {view.titles[sort]} ↓   ·   * Unranked until {minimum} games   ·   Hover for metal'
                         if rows else 'No player results yet.')

    def build_shared_ranked_view(self, tk, ttk, parent, background):
        panel = self.stats_views['shared-ranked'] = tk.Frame(parent, bg=background)
        self.shared_ranked_offset = 0
        self.shared_ranked_sort = 'rank'
        self.shared_ranked_message = tk.StringVar()
        self.ui.panel_heading(panel, 'Shared ranked ladder', 26)
        controls = tk.Frame(panel, bg=background)
        controls.pack(fill='x', pady=(8, 6))
        self.shared_ranked_back = self.ui.button(controls, 'Previous', lambda: self.load_shared_ranked(-25), False)
        self.shared_ranked_next = self.ui.button(controls, 'Next', lambda: self.load_shared_ranked(25), False)
        for button in (self.shared_ranked_back, self.shared_ranked_next):
            button.pack(side='left', padx=(0, 8))
            button.configure(state='disabled')
        self.ui.button(controls, 'Refresh', self.load_shared_ranked, False).pack(side='right')
        self.shared_ranked_table = self.career_tree(tk, ttk, panel, background, (
            ('rank', 'Rank', 85), ('name', 'Player', 145), ('mu', 'μ', 58), ('sigma', 'σ', 58),
            ('record', 'W–L–D', 80), ('server', 'Last ranked server', 180),
        ), expand=True)
        for column, sort in (('rank', 'rank'), ('mu', 'mu'), ('record', 'wins')):
            self.shared_ranked_table.heading(column, command=lambda value=sort: self.load_shared_ranked(sort=value))
        ttk.Label(panel, textvariable=self.shared_ranked_message, wraplength=575).pack(anchor='w', pady=(4, 0))

    def load_shared_ranked(self, change=0, *, sort=None):
        if 'shared-ranked' in self.pending:
            return
        offset = 0 if sort is not None else max(0, self.shared_ranked_offset + change)
        selected_sort = sort or self.shared_ranked_sort
        self.submit('shared-ranked', lambda: (
            offset, selected_sort, self.lobby.shared_ranked(offset=offset, sort=selected_sort)))

    def render_shared_ranked(self, offset, sort, response):
        try:
            environment = {'test': 'Dev', 'production': 'Stable'}[response['environment']]
            rows = []
            for row in response['players']:
                region, server = row['region'], row.get('serverName')
                label = f'{server} ({region})' if server and server != region else region
                rank = 'Provisional' if row['rank'] is None else row['rank']
                rows.append((rank, row['name'], f"{row['mu']:.2f}", f"{row['sigma']:.2f}",
                             f"{row['wins']}–{row['losses']}–{row['draws']}", label))
            more = response['more']
            if type(more) is not bool:
                raise ValueError('Invalid shared ranked page.')
        except (KeyError, TypeError, ValueError):
            self.shared_ranked_message.set('The host returned invalid shared ranked stats.')
            return
        self.shared_ranked_offset, self.shared_ranked_sort = offset, sort
        self.shared_ranked_table.delete(*self.shared_ranked_table.get_children())
        for row in rows:
            self.shared_ranked_table.insert('', 'end', values=row)
        self.shared_ranked_back.configure(state='normal' if offset else 'disabled')
        self.shared_ranked_next.configure(state='normal' if more and offset + 25 <= 99999 else 'disabled')
        message = f'{environment} ladder' if rows else f'{environment} ladder has no ranked matches yet.'
        self.shared_ranked_message.set(message)

    @staticmethod
    def career_tree(tk, ttk, parent, background, headings, *, expand):
        frame = tk.Frame(parent, bg=background)
        frame.pack(fill='both', expand=expand)
        tree = ttk.Treeview(frame, columns=[item[0] for item in headings], show='headings',
                            style='Live.Treeview', selectmode='browse', height=8 if expand else 4)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        tree.grid(row=0, column=0, sticky='nsew')
        vertical = ttk.Scrollbar(frame, orient='vertical', command=tree.yview)
        horizontal = ttk.Scrollbar(frame, orient='horizontal', command=tree.xview)
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        for key, title, width in headings:
            tree.heading(key, text=title)
            tree.column(key, width=width, minwidth=width, anchor='w' if key in ('name', 'map') else 'center')
        return tree

    def open_stats_view(self, view):
        self.stats_view = view
        for panel in self.stats_views.values():
            panel.pack_forget()
        self.stats_views[view].pack(fill='both', expand=True)
        self.open('stats')

    def load_career(self, change=0):
        if 'career' in self.pending:
            return
        offset = max(0, self.career_offset + change)
        self.submit('career', lambda: (offset, self.lobby.career(offset=offset)))

    def render_career(self, offset, response):
        self.career_offset = offset
        self.career_table.delete(*self.career_table.get_children())
        self.career_history.delete(*self.career_history.get_children())
        self.career_history_message.set('')
        self.career_opponents.set('')
        for row in response['players']:
            self.career_table.insert('', 'end', iid=row['playerId'], values=(
                *(row[key] for key in self.career_table['columns'][:-1]),
                self.duration(row['flagHeldSeconds']),
            ))
        self.career_back.configure(state='normal' if offset else 'disabled')
        self.career_next.configure(state='normal' if response['more'] else 'disabled')
        self.career_message.set('Select a player for match history.' if response['players'] else 'No completed matches yet.')

    def load_career_history(self, _event=None):
        selected = self.career_table.selection()
        if selected:
            self.career_history.delete(*self.career_history.get_children())
            self.career_history_message.set('Loading match history…')
            self.career_opponents.set('')
            self.submit('career-profile', lambda: self.lobby.career(profile=selected[0]))

    def render_career_history(self, response):
        selected = self.career_table.selection()
        if not selected:
            return
        if selected[0] != response['playerId']:
            self.load_career_history()
            return
        labels = {'public': 'Public', 'private': 'Private', 'ranked': 'Ranked'}
        summary = ' · '.join(f"{labels[row['kind']]} {row['matches']}" for row in response['modes'])
        self.career_history_message.set(summary)
        tracked = response.get('trackedMatches', 0)
        if tracked:
            opponents = response.get('opponents', ())
            match_label = 'match' if tracked == 1 else 'matches'
            lines = [f'Opponent stats from {tracked} tracked {match_label}']
            for kind, title in (('killed', 'Most killed'), ('killedBy', 'Killed by')):
                entries = [f"{row['name']} ×{row['count']}" for row in opponents if row['kind'] == kind]
                lines.append(title + ' · ' + (' · '.join(entries) or 'None'))
            self.career_opponents.set('\n'.join(lines))
        else:
            self.career_opponents.set('Opponent stats are unavailable for these matches.')
        for row in response['recent']:
            self.career_history.insert('', 'end', values=(
                self.lobby.map_label(row['map']), row['region'], labels[row['kind']],
                f"{row['blue']}–{row['red']}", row['stats']['kills'], row['stats']['deaths'],
            ))

    def submit(self, kind, work):
        if kind in self.pending:
            return
        self.pending.add(kind)

        def request():
            try:
                self.responses.put((kind, work(), None))
            except (CommunityError, OSError, ValueError, KeyError, TypeError) as exc:
                self.responses.put((kind, None, str(exc)))

        threading.Thread(target=request, name='ranked-' + kind, daemon=True).start()

    def action(self, action, **data):
        if 'queue' not in self.pending:
            self.queue_revision += 1
            self.submit('queue', lambda: self.lobby.pug(action, **data))
            self.render()

    def paste_invitation(self):
        from desktop_launcher import ask_text
        link = ask_text('Paste invitation', 'Paste the private launch link from your Discord DM.', parent=self.ui.root)
        if not link:
            return
        match = re.fullmatch(r'(?:https://[^\s#]+#|phoenixranked://open/)([a-f0-9]{48})', link.strip())
        if not match:
            self.status.set('Copy the full launch link from your Discord invitation.')
            return
        self.ranked_invite = match.group(1)
        self.approved_invite = None

    def finish_invite_poll(self, error):
        sent = getattr(self, 'sent_invite', None)
        self.sent_invite = None
        if sent and sent == self.ranked_invite:
            if not error:
                self.ranked_invite = self.approved_invite = None
            elif self.invite_attempts >= 3:
                self.approved_invite = None

    # FIX(ranked-invitation-confirmation) #888 [MUST STAY ACTIVE]
    # Depends on: idle Ranked panel, same server and one outstanding poll.
    def confirm_invitation(self):
        from tkinter import messagebox
        if getattr(self, 'approved_invite', None) == self.ranked_invite:
            return True
        self.confirming_invite = True
        try:
            accepted = messagebox.askyesno(
                'Ranked 7v7 invitation',
                f'Join Ranked 7v7 on {self.lobby.hostname}?\n\n'
                'Check in within 3 minutes of the Discord invitation. Teams are assigned '
                'when 14 players qualify. Keep Ranked PUG open while you wait.',
                default='no', parent=self.ui.root)
        finally:
            self.confirming_invite = False
        if not accepted:
            self.ranked_invite = None
            return False
        self.approved_invite = self.ranked_invite
        self.invite_attempts = 0
        return True

    def poll(self):
        if getattr(self, 'confirming_invite', False) or 'queue' in self.pending or 'poll' in self.pending:
            return
        # Only one poll can be pending. Discard both successes and failures
        # from a poll overtaken by a join, leave or role change.
        self.poll_revision = self.queue_revision
        discord_ready = {}
        invite = getattr(self, 'ranked_invite', None)
        if (self.discord_linked or invite) and self.ui.current_panel == 'pug' and self.idle_game():
            if invite and not self.confirm_invitation():
                self.submit('poll', lambda: self.lobby.pug('state'))
                return
            if self.ui.current_panel != 'pug' or not self.idle_game() or 'queue' in self.pending:
                return
            try:
                discord_ready['discordReady'] = self.ui.player_name_for_action()
                if invite:
                    discord_ready['rankedInvite'] = self.sent_invite = invite
                    self.invite_attempts += 1
            except (ValueError, RuntimeError):
                pass
        self.submit('poll', lambda: self.lobby.pug('state', **discord_ready))

    def enable_dm_launch(self):
        from tkinter import messagebox
        from starter_shortcut import enable_ranked_links

        if not messagebox.askyesno('Enable DM launch',
                                   'Open Phoenix Ranked links with this Starter and server on this Windows account?',
                                   parent=self.ui.root):
            return
        try:
            enable_ranked_links(ROOT, self.ui.release_server_id)
        except (OSError, ValueError) as exc:
            messagebox.showerror('DM launch', str(exc), parent=self.ui.root)
        else:
            messagebox.showinfo('DM launch', 'Enabled. Re-enable after moving Starter or changing servers.',
                                parent=self.ui.root)

    def link_discord(self):
        from desktop_launcher import ask_text

        if self.discord_linked:
            self.action('discord-unlink')
            return
        code = ask_text('Link Discord', 'Enter your code from /pug link in Discord.', parent=self.ui.root)
        if code and code.strip():
            self.action('discord-link', code=code.strip())

    def open(self, page):
        if page == 'pug':
            # A viewer's queue can expire while a different page is open.
            if self.state.get('queuedList'):
                self.state = dict(self.state, queuedList=None)
                self.render()
            self.poll()
        elif self.stats_view == 'career':
            self.load_career()
        elif self.stats_view in ('bots-ranked', 'bots-pubs'):
            self.load_bots(self.stats_view[5:])
        elif self.stats_view in ('bests-ranked', 'bests-pubs'):
            self.load_bests(self.stats_view[6:])
        elif self.stats_view in ('board-ranked', 'board-pubs'):
            self.load_board(self.stats_view[6:])
        elif self.stats_view == 'shared-ranked':
            self.load_shared_ranked()
        else:
            self.load_stats()

    def show_page(self, name):
        self.panel.pack_forget()
        self.stats_panel.pack_forget()
        if name not in ('pug', 'stats'):
            return False
        self.ui.current_panel = name
        self.ui.lobby_panel.pack_forget()
        panel = self.panel if name == 'pug' else self.stats_panel
        self.ui.pack_page(panel, pady=24)
        self.open(name)
        return True

    def join_queue(self):
        try:
            name = self.ui.player_name_for_action()
        except (ValueError, RuntimeError) as exc:
            self.status.set(str(exc))
            return
        data = {'name': name}
        if self.state.get('roleOptions'):
            selected = self.selected_role.get()
            code = next((key for key, label in RANKED_ROLES.items() if label == selected), None)
            if not code or (code != 'Flex' and code not in self.state['roleOptions']):
                self.status.set('Choose an available queue role.')
                return
            data['role'] = code
        self.action('join', **data)

    def vote(self, index):
        room = self.state.get('room')
        if room and room['phase'] == 'voting' and index < len(room['options']):
            self.action('vote', room=room['id'], map=room['options'][index]['id'])

    def launch_game(self):
        room = self.state.get('room')
        if room and room.get('game') and self.idle_game():
            if self.ui.game is None:
                self.ui.game = self.ui.game_factory(self.lobby)
            game = self.ui.game
            self.submit('launch', lambda: game.start_pug(room['id'], room['game']))
            self.render()

    def idle_game(self):
        return (self.ui.game_status in ('idle', 'stopped', 'finished', 'failed')
                and not self.ui.controls_busy and 'launch' not in self.pending)

    # FIX(ranked-queue-names) #604
    # Depends on: the host's optional ordered queuedList matching queuedPlayers and
    # the current panel's revision check discarding polls superseded by a queue action.
    def render_queue(self, count, room):
        names = ()
        rows = self.state.get('queuedList')
        if not room and isinstance(rows, list) and len(rows) == count:
            try:
                names = tuple(display_name(name) for name in rows)
            except ValueError:
                pass  # Reject the whole optional list. Never stringify a player record.
        roles = ranked_roles(self.state.get('queuedRoles'), len(names))
        if names == self.queue_names and roles == self.queue_roles:
            return  # Preserve scroll position across identical polls.
        self.queue_names, self.queue_roles = names, roles
        columns = ('position', 'name')
        self.queue_tree.configure(displaycolumns=columns + ('role',) if roles else columns)
        self.queue_tree.delete(*self.queue_tree.get_children())
        if names:
            for label in self.teams.values():
                label.master.grid_remove()
            self.queue_card.grid(row=0, column=0, columnspan=2, sticky='nsew')
            for position, name in enumerate(names, 1):
                values = (position, name, roles[position - 1]) if roles else (position, name)
                self.queue_tree.insert('', 'end', values=values)
        else:
            self.queue_card.grid_remove()
            for label in self.teams.values():
                label.master.grid()

    def render(self):
        from desktop_launcher import team_name
        state = self.state
        room = state.get('room')
        queued = state.get('queued') is True
        count = state.get('queuedPlayers', 0)
        # Role queues can exceed the 14 seats needed for one match.
        if type(count) is not int or not 0 <= count <= 256:
            count = '?'
        self.render_queue(count, room)
        idle = self.idle_game()
        busy = 'queue' in self.pending
        if type(state.get('discordLinked')) is bool:
            self.discord_linked = state['discordLinked']
        if self.discord_link is not None:
            self.discord_link.configure(text='Unlink Discord' if self.discord_linked else 'Link Discord',
                                        state='disabled' if busy else 'normal')
        self.join.configure(state='normal' if idle and not (room or queued or busy) else 'disabled')
        offered = state.get('roleOptions')
        roles = [code for code in RANKED_ROLES if code != 'Flex' and isinstance(offered, list) and code in offered]
        if roles and not room:
            values = ('Flex', *(RANKED_ROLES[code] for code in roles))
            if self.selected_role.get() not in values:
                self.selected_role.set('Flex')
            self.role_picker.configure(values=values, state='readonly' if idle and not busy else 'disabled')
            self.change_role.configure(state='normal' if queued and idle and not busy else 'disabled')
            self.role_row.pack(fill='x', pady=(0, 12), before=self.roster if self.roster.winfo_manager() else None)
        else:
            self.role_row.pack_forget()
        self.leave.configure(text='Withdraw from match' if room else 'Leave queue',
                             state='normal' if not busy and
                             (queued or (room and room['phase'] != 'playing' and idle)) else 'disabled')
        self.launch.configure(state='normal' if idle and room and room.get('game') else 'disabled')
        if room:
            phase = room['phase']
            assignment = ranked_role(room.get('myRole'))
            team = team_name(room['team']) + (f' · {assignment}' if assignment else '')
            self.roster.pack(fill='both', expand=True)
            for side, label in self.teams.items():
                names = room[side]
                assigned = ranked_roles(room.get(side + 'Roles'), len(names))
                if assigned:
                    names = [f'{role} · {name}' for role, name in zip(assigned, names)]
                label.configure(text='\n'.join(names))
            if phase == 'voting':
                self.ballot.pack(fill='x', pady=(0, 14), before=self.roster)
                for index, button in enumerate(self.votes):
                    if index >= len(room['options']):
                        button.grid_remove()
                        continue
                    button.grid()
                    choice = room['options'][index]
                    picked = ' ✓' if room.get('myVote') == choice['id'] else ''
                    button.configure(text=f"{choice['label']}{picked}\n{choice['votes']} votes",
                                     state='normal' if not busy else 'disabled')
                message = f"Vote for a map · {room['seconds']}s left · You’re on {team}"
                if room.get('progress'):
                    message += '\n' + room['progress']
            else:
                self.ballot.pack_forget()
                label = 'Match ready' if phase == 'checkin' else self.lobby.map_label(room['map']) or room['map']
                message = f"{label} · You’re on {team}"
                if room.get('progress'):
                    message += '\n' + room['progress']
                elif phase == 'loading' and room.get('game'):
                    loading = room.get('loading')
                    ready = loading.get('ready') if isinstance(loading, dict) else None
                    message += '\nWaiting for all 14 players to join the game.'
                    if type(ready) is int and 0 <= ready <= 14:
                        message += f' {ready}/14 ready.'
                elif phase == 'playing':
                    message += '\nMatch in progress.'
                elif phase == 'allocating':
                    message += '\nWaiting for a game slot.'
                else:
                    message += '\nPreparing the game server.'
        else:
            self.ballot.pack_forget()
            if self.queue_names:
                self.roster.pack(fill='both', expand=True)
            else:
                self.roster.pack_forget()
            balance = 'Teams balanced by μ' if state.get('muBalanced') else 'Random teams'
            message = f"{count}/14 queued · {balance} · CTF map vote"
            if len(roles) == len(RANKED_ROLES) - 1:
                message += '\nPer team, two Cappers and one of each other fixed role. Flex fills any opening.'
            if queued and roles:
                current = ranked_role(state.get('queuedRole') or 'Flex')
                if current:
                    message += f"\nQueued as {current}."
            if state.get('notice'):
                message += '\n' + state['notice']
            if state.get('discordInvites') and not queued:
                message += '\nType !add 1 in Discord. At 14/14, use Launch T3 Mod in your private message.'
            elif self.discord_linked and not queued:
                if state.get('discordPickup'):
                    message += '\nDiscord linked. Use !add 1 even with Starter closed. Check DMs at 14/14.'
                else:
                    message += '\nDiscord linked. Keep this page open and use !add 1 in Discord.'
        if 'launch' in self.pending:
            message += '\nPreparing your game…'
        self.status.set(message)

    def filter_board(self):
        self.offset, self.board_query = 0, self.query.get().strip()
        self.load_stats()

    def page(self, change):
        if 'stats' not in self.pending:
            self.offset = max(0, self.offset + change)
            self.load_stats()

    def sort_board(self, sort):
        if 'stats' not in self.pending:
            self.offset, self.board_sort = 0, sort
            self.load_stats()

    def load_stats(self, profile=None):
        data = dict(query=self.board_query, offset=self.offset, sort=self.board_sort)
        if profile is not None:
            data['profile'] = profile
        self.submit('stats', lambda: self.lobby.pug('stats', **data))

    @staticmethod
    def duration(seconds):
        minutes, rest = divmod(int(seconds), 60)
        return f'{minutes}:{rest:02d}'

    @classmethod
    def summary(cls, stats):
        by_name = {}
        for key, value in stats.items():
            by_name.setdefault(ranked_stat_key(key), value)
        totals = []
        for column, label, _, keys in RANKED_TOTALS:
            value = stats.get(f'native.{label}')
            if value is None:
                value = next((by_name[key] for key in keys if key in by_name), 0)
            totals.append((label, cls.duration(value) if column == 'held' else f'{value:,.0f}'))
        return totals

    def render_stats(self, result):
        self.table.delete(*self.table.get_children())
        self.ranked_rows = {str(row['id']): row for row in result['players']}
        for identity, row in self.ranked_rows.items():
            self.table.insert('', 'end', iid=identity, values=(
                row['rank'], row['name'], f"{row['mu']:.2f}", f"{row['wins']}–{row['losses']}–{row['draws']}",
                *(value for _, value in self.summary(row['stats']))))
        self.back.configure(state='normal' if self.offset else 'disabled')
        self.next.configure(state='normal' if result['hasMore'] else 'disabled')
        self.render_profile(result['profile'])

    def select_ranked_player(self, _event):
        selected = self.table.selection()
        if selected:
            self.render_profile(self.ranked_rows.get(selected[0]))

    def render_profile(self, row):
        self.detail.delete(*self.detail.get_children())
        if row is None:
            self.profile.set('No completed ranked matches for this player yet. Starting μ is 25.')
            return
        self.profile.set(f"#{row['rank']}  {row['name']}   ·   μ {row['mu']:.2f}   ·   σ {row['sigma']:.2f}")
        for label, total in self.summary(row['stats']):
            self.detail.insert('', 'end', values=(label, total))
        for key, value in sorted(row['stats'].items()):
            if ranked_stat_key(key) in RANKED_SUMMARY_KEYS:
                continue
            label = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', key.removeprefix('native.').split('.')[-1])
            label, total = label[:1].upper() + label[1:], f'{value:,.3f}'.rstrip('0').rstrip('.') if value % 1 else f'{int(value):,}'
            self.detail.insert('', 'end', values=(label, total))

    def tick(self):
        if self.ui.closing:
            return
        try:
            while True:
                kind, value, error = self.responses.get_nowait()
                self.pending.remove(kind)
                if kind == 'stats':
                    if error:
                        self.profile.set(error)
                    else:
                        self.render_stats(value)
                elif kind == 'career':
                    if error:
                        self.career_message.set(error)
                    else:
                        self.render_career(*value)
                elif kind == 'career-profile':
                    if error:
                        self.career_history_message.set(error)
                    else:
                        self.render_career_history(value)
                elif kind in ('bots-ranked', 'bots-pubs'):
                    if error:
                        self.stats_views[kind].message.set(error)
                    else:
                        self.render_bots(kind[5:], value)
                elif kind in ('bests-ranked', 'bests-pubs'):
                    if error:
                        self.stats_views[kind].message.set(error)
                    else:
                        self.render_bests(kind[6:], value)
                elif kind in ('board-ranked', 'board-pubs'):
                    if error:
                        self.stats_views[kind].message.set(error)
                    else:
                        self.render_board(kind[6:], *value)
                elif kind == 'shared-ranked':
                    if error:
                        self.shared_ranked_message.set(error)
                    else:
                        self.render_shared_ranked(*value)
                else:
                    # FIX(public-round-notice) #1144: a departed private lobby muted the player role.
                    # Depends on: Windows and Ubuntu returning starting for a newly accepted ranked player.
                    if kind == 'launch' and not error and value == 'starting':
                        self.ui.ignore_departed_game_notices = False
                    if kind == 'poll':
                        self.finish_invite_poll(error)
                    if kind == 'poll' and self.poll_revision != self.queue_revision:
                        continue
                    if kind in ('queue', 'poll'):
                        self.state = value if error is None else dict(self.state, queuedList=None)
                    self.render()
                    if error:
                        self.status.set(error)
        except queue.Empty:
            pass
        self.launch.configure(state='normal' if self.idle_game() and
                              (self.state.get('room') or {}).get('game') else 'disabled')
        now = time.monotonic()
        if self.ranked_supported and now >= self.poll_at and (self.ui.current_panel == 'pug'
                                    or self.state.get('queued') or self.state.get('room')):
            self.poll_at = now + 2
            self.poll()
        self.ui.schedule_ui(150, self.tick)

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
        self.desktop.schedule_ui(600, self.tick)


class OfflineLobby(CommunityClient):
    """Keep the normal Starter window available for Local Play when offline."""

    public_supported = armor_supported = proximity_supported = public_only = False
    pug_supported = career_supported = False

    @staticmethod
    def accepts_server_address(address):
        return str(address) == '127.0.0.1'

    def __init__(self):
        super().__init__('localhost', 443, '127.0.0.1', DIRECT_BRIDGE_POLICY)

    def _request(self, *_args, **_kwargs):
        raise CommunityConnectionError('The remote host is unavailable. Local Play is available on this PC.')

    def close(self):
        pass


REGIONAL_DIRECTORY = '/v1/server-directory'
REGIONAL_DIRECTORY_LIMIT = 3 * 1024 * 1024
CLAN_WARS_COORDINATOR = ('deadmansevier.duckdns.org', 18443)
CLAN_WARS_DEFAULT_SERVER = 'atl1.phoenixrises.gg'


def regional_server_rows(feed, now):
    listings = feed.get('listings') if isinstance(feed, dict) and type(feed.get('format')) is int and feed['format'] == 1 else None
    if not isinstance(listings, list) or len(listings) > 256:
        raise CommunityError('The coordinator returned an invalid server list.')
    rows = {}
    for listing in listings:
        row = listing.get('payload') if isinstance(listing, dict) else None
        if not isinstance(row, dict):
            continue
        ident, name, region = (row.get(key) for key in ('server_id', 'name', 'region'))
        expires = row.get('expires_at')
        if (type(row.get('protocol')) is not int or row['protocol'] != 1 or row.get('mode') != 'regional'
                or type(expires) is not int or not now < expires <= now + 70
                or not isinstance(ident, str) or not re.fullmatch('[0-9a-f]{64}', ident)
                or not isinstance(name, str) or not 0 < len(name) <= 80 or not name.isprintable()
                or not isinstance(region, str) or not 0 < len(region) <= 32 or not region.isprintable()):
            continue
        try:
            ports = row.get('private_enrollment')
            endpoint = validate_endpoint({'hostname': row['hostname'], 'https_port': row['port'],
                                          'public_address': row['address'],
                                          'first_udp_port': ports['first_udp_port'] if ports is not None else 1024,
                                          'last_udp_port': ports['last_udp_port'] if ports is not None else 1024})
        except (KeyError, TypeError, ValueError):
            continue
        rows[ident] = (name, region, endpoint, ports is not None)
    return rows


def regional_servers(coordinator):
    # The configured coordinator verifies announcements before serving them.
    # Use its existing pinned HTTPS endpoint, never URLs supplied by listings.
    try:
        with closing(PinnedHTTPSConnection(coordinator.hostname, coordinator.port, coordinator.server_address,
                                           context=coordinator.context, timeout=8)) as conn:
            conn.request('GET', REGIONAL_DIRECTORY, headers={'Host': coordinator.authority})
            reply = conn.getresponse()
            if reply.status == 404:
                return {}
            if reply.status != 200 or reply.getheader('Content-Type', '').split(';', 1)[0] != 'application/json':
                raise CommunityError('The regional server list is unavailable.')
            raw = reply.read(REGIONAL_DIRECTORY_LIMIT + 1)
            if len(raw) > REGIONAL_DIRECTORY_LIMIT:
                raise CommunityError('The regional server list is too large.')
        return regional_server_rows(json.loads(raw), time.time())
    except (OSError, ValueError, RecursionError, http.client.HTTPException) as exc:
        raise CommunityError('The regional server list is unavailable.') from exc


def connect_regional(coordinator, ident, endpoint):
    reply = coordinator._request('regional-ticket', {'server_id': ident}, use_lobby_token=False)
    ticket = reply.get('ticket')
    if not isinstance(ticket, str) or not TOKEN.fullmatch(ticket):
        raise CommunityError('The coordinator returned an invalid connection ticket.')
    # A regional host gets the one-use ticket, never the coordinator credential.
    provisional = dict(endpoint, format=1, access_token=secrets.token_urlsafe(32))
    with closing(DirectClient(provisional, ssl_context=coordinator.context)) as candidate:
        reply = candidate._request(ENROLL_ROUTE.removeprefix('/api/'), {'regional_ticket': ticket},
                                   use_lobby_token=False)
    identity = reply.get('device_id')
    if reply.get('registered') is not True or type(identity) is not int or not 1 <= identity <= MAX_DEVICES:
        raise CommunityError('The regional server returned an invalid registration.')
    try:
        return validate_connection(dict(endpoint, format=1, access_token=reply.get('access_token')))
    except ValueError as exc:
        raise CommunityError('The regional server returned an invalid credential.') from exc


def starter_profile():
    try:  # the native profile when the Linux Starter runs the menu inside Proton
        from release_installs import starter_profile as profile
    except ImportError:  # a package from before the Linux in-game menu
        return pathlib.Path(os.environ.get('LOCALAPPDATA', pathlib.Path.home())) / 'Tribes3DirectStarter'
    return profile()


class GroupCertificateError(CommunityConnectionError):
    """Every server attempted for this Starter rejected certificate verification."""


def preferred_group_lobby(root, *, ssl_context=None, proximity_settings=None, profile=None, report=None):
    """Join a group server by player key: no invitation, no coordinator (#205). A Starter logs in only to its
    own channel's servers (a test release to the test servers, a stable one to production), trying the next
    of that channel when one is down. A ConnectReport passed as `report` records every attempt (#249)."""
    import group_connect
    from code_sets import running_release
    from release_installs import RECONNECT_SERVER_ENV, certificate_failure_message

    reconnect_server = os.environ.pop(RECONNECT_SERVER_ENV, None)
    local = profile if profile is not None else starter_profile()
    release = running_release(root) if root is not None else None
    channel = release['channel'] if release else 'stable'
    if report is not None:
        report.channel = channel
    try:
        servers = group_connect.load_group(root if root is not None else local, local, channel=channel)
    except (OSError, ValueError) as exc:
        if report is not None:
            report.list_failed(exc)
        raise
    failure = None
    only_certificate_failures = True
    for server in group_connect.login_order(servers, channel, reconnect_server=reconnect_server):
        try:
            connection = group_connect.connect_listed(group_connect.endpoint(server),
                                                      group_connect.player_seed(local), ssl_context=ssl_context)
            lobby = DirectClient(connection, ssl_context=ssl_context, proximity_settings=proximity_settings)
            try:
                lobby.capabilities()
            except BaseException:
                lobby.close()
                raise
        except (CommunityError, OSError, ValueError) as exc:
            print(f'Player key login to {server.get("name")} failed: {exc}')
            if report is not None:
                report.add(server, exc)
            failure = exc
            only_certificate_failures = only_certificate_failures and certificate_failure_message(exc) is not None
            continue
        return lobby, (server['server_id'], f'{server["name"]} ({server["region"]})')
    if failure is not None:
        if only_certificate_failures:
            raise GroupCertificateError(certificate_failure_message(failure)) from failure
        raise failure
    return None, None


def preferred_regional_lobby(coordinator, *, proximity_settings=None):
    if (coordinator.hostname, coordinator.port) != CLAN_WARS_COORDINATOR:
        return coordinator, None
    lobby = None
    try:
        matches = [(ident, f'{name} ({region})', endpoint)
                   for ident, (name, region, endpoint, enrolled) in regional_servers(coordinator).items()
                   if enrolled and endpoint['hostname'].lower() == CLAN_WARS_DEFAULT_SERVER]
        if len(matches) != 1:
            return coordinator, None
        ident, label, endpoint = matches[0]
        connection = connect_regional(coordinator, ident, endpoint)
        lobby = DirectClient(connection, ssl_context=coordinator.context, proximity_settings=proximity_settings)
        lobby.capabilities()
        if not lobby.public_only:
            return lobby, (ident, label)
    except CommunityError:
        pass
    if lobby is not None:
        lobby.close()
    return coordinator, None


class ClusterLobbyBrowser:
    """Compose remote summaries with the standard Play browser on Windows and Linux."""
    cluster_picker = None
    local_live_matches = ()

    def selected_remote_lobby(self):
        selected = self.live_list.selection()
        target = self.live_targets.get(selected[0]) if selected else None
        return target if target and 'remote_host' in target else None

    def refresh_live_matches(self, *, background=False):
        if self.cluster_picker is not None and self.browsing_live_matches() and not self.closing:
            self.cluster_picker.refresh_open_lobbies(now=not background)
        super().refresh_live_matches(background=background)

    # FIX(play-list-refresh) #1131: opening Play and Refresh matches ask the other servers at once too.
    # Depends on: refresh_open_lobbies never asking a server whose last request is still running.
    def open_live_list(self):
        if self.cluster_picker is not None and self.browsing_live_matches() and not self.closing:
            self.cluster_picker.refresh_open_lobbies(now=True)
        super().open_live_list()

    def render_live_matches(self, matches, *, ping=None):
        self.local_live_matches = tuple(matches)
        picker = self.cluster_picker
        from desktop_launcher import LOADING_MATCHES
        remote = picker.open_lobby_rows() if picker is not None else []
        super().render_live_matches([*self.local_live_matches, *remote], ping=ping)
        if picker is not None and self.watch_id is None:
            notice = picker.open_lobby_notice()
            if not notice and not self.live_targets and picker.awaiting_servers():
                notice = LOADING_MATCHES
            if notice:
                self.live_status.set(notice)

    def refresh_remote_rows(self):
        if not self.closing and self.browsing_live_matches():
            self.render_live_matches(self.local_live_matches, ping=self.live_ping_ms)

    def render_live_controls(self):
        super().render_live_controls()
        target = self.selected_remote_lobby()
        if target is None:
            return
        picker = self.cluster_picker
        available = picker is not None and picker.available() and not self.controls_busy
        if not self.embedded and not self.live_join_row.winfo_manager():
            self.live_join_row.pack(side='left', before=self.spectate_button)
        self.live_join_button.configure(text='Join lobby' if target.get('setup') else 'Join match',
                                        state='normal' if available and target.get('canJoin')
                                        and not self.live_team_reason(target) else 'disabled')
        self.live_join_reason.set(target.get('joinReason') or self.live_team_reason(target))
        self.live_team.configure(state='readonly' if available and target.get('canJoin')
                                 and not target.get('setup') else 'disabled')
        self.spectate_button.configure(state='normal' if available and target.get('canSpectate') else 'disabled')

    def join_live_selected(self):
        target = self.selected_remote_lobby()
        if target is None:
            return super().join_live_selected()
        if self.live_join_button.cget('state') == 'normal':
            team = ('auto', 'blue', 'red')[max(0, self.live_team.current())]
            self.cluster_picker.connect_to_open_lobby(target, 'join', team)

    def spectate_selected(self):
        target = self.selected_remote_lobby()
        if target is None:
            return super().spectate_selected()
        if self.spectate_button.cget('state') == 'normal':
            self.cluster_picker.connect_to_open_lobby(target, 'spectate', 'auto')

    def resume_open_lobby_action(self, action):
        if self.busy:
            self.schedule_ui(50, self.resume_open_lobby_action, action)
            return
        if not self.capabilities_loaded or not self.cluster_picker.available():
            self.live_status.set('The destination could not open this lobby.')
            return
        from code_sets import describe, running_release, server_release
        mismatch = describe(running_release(ROOT), server_release(self.caps))
        if mismatch:
            self.live_status.set(mismatch + ' Switch to that release and try the lobby again.')
            return
        verb, lobby_id, setup, team = action
        if verb == 'join' and not setup and not self.caps.get('gameClientReady'):
            self.live_status.set('The destination is still preparing its game client. Try joining again shortly.')
            return

        def ready(target):
            if target is None:
                self.live_status.set('That lobby changed or is no longer open.')
            elif not self.cluster_picker.available():
                self.live_status.set('Leave your current lobby, game, or queue before joining another.')
            elif verb == 'join':
                self.join_live_target(target, team)
            else:
                self.spectate_live_target(target)

        self.run_async(lambda: check_open_lobby(self.lobby, verb, lobby_id, setup), ready)


def check_open_lobby(client, verb, lobby_id, setup):
    permitted = 'canJoin' if verb == 'join' else 'canSpectate'
    return next((row for row in client.live_matches(open_only=True)
                 if row['id'] == lobby_id and bool(row.get('setup')) == setup and row.get(permitted)), None)


@dataclass
class OpenLobbySnapshot:
    endpoint: dict
    channel: str
    refresh_at: float
    connection: dict | None
    matches: list
    ping: int | None
    visible_until: float
    unavailable: bool = False


OPEN_LOBBY_REFRESH_SECONDS = 12
OPEN_LOBBY_RETRY_SECONDS = 6
OPEN_LOBBY_MAX_AGE_SECONDS = 36


def ask_dev_link(parent):
    from desktop_launcher import ask_text
    return ask_text('Direct join · Dev only',
        'Paste a phoenix-test:// link from a host you trust.\n'
        'Unlisted servers are outside the approved directory.\n'
        'Use the same Dev version. Shared stats are unavailable.', parent=parent)


def dev_link_lobby(link, root, profile, *, proximity=None):
    import group_connect
    connection = group_connect.connect_unlisted(link, root, profile)
    lobby = DirectClient(connection, proximity_settings=proximity)
    try:
        caps = lobby.capabilities()
        address = f'{lobby.hostname}:{lobby.port}'
        return lobby, ('unlisted:' + address, 'Unlisted · ' + address), caps
    except BaseException:
        lobby.close()
        raise


class RegionalServerPicker:
    open_lobby_channel = None
    connecting = False
    refresh_requested = False

    def __init__(self, desktop, coordinator, selected, on_switch, *, profile=None):
        import tkinter as tk
        from tkinter import ttk
        from desktop_launcher import MUTED, PANEL

        self.desktop, self.coordinator, self.on_switch = desktop, coordinator, on_switch
        self.selected = selected  # The current regional (id, label) or None for the coordinator.
        self.profile = profile if profile is not None else starter_profile()
        self.choices, self.loading = [], False
        self.directory_rows = None
        self.rejected_hosts = set()
        self.open_lobby_cache = {}
        self.open_lobby_queries = set()
        self.switch_action = None
        desktop.cluster_picker = self
        desktop.server_display.pack_forget()
        row = desktop.server_picker_slot
        label = desktop.label(row, 'Server', 11, True, bg=PANEL)
        self.menu = ttk.Combobox(row, state='readonly', width=13)
        self.menu.bind('<<ComboboxSelected>>', self.select_server)
        connect = desktop.button(row, 'Connect', self.connect, False)
        refresh = desktop.button(row, 'Refresh servers', self.refresh, False)
        try:  # #154: which servers this Starter lists, for example "Beta: test servers"
            import release_channel
            channel_text = release_channel.picker_text(release_channel.current(ROOT))
        except ImportError:  # a package from before the channel switch
            channel_text = ''
        channel = desktop.label(row, channel_text, 9, color=MUTED, bg=PANEL) if channel_text else None
        if getattr(desktop, 'embedded', False):
            row.columnconfigure(1, weight=1)
            label.grid(row=0, column=0, sticky='w', padx=(0, 8))
            def layout(event):
                controls = (label, self.menu, connect, refresh) + ((channel,) if channel else ())
                compact = event.width < sum(control.winfo_reqwidth() + 8 for control in controls)
                self.menu.grid(row=0, column=1, columnspan=4 if compact else 1,
                               sticky='ew', padx=(0, 0 if compact else 8))
                connect.grid(row=int(compact), column=0 if compact else 2, sticky='w',
                             padx=(0, 8), pady=(4 if compact else 0, 0))
                refresh.grid(row=int(compact), column=1 if compact else 3, sticky='w',
                             pady=(4 if compact else 0, 0))
                if channel:
                    channel.grid(row=2 if compact else 0, column=0 if compact else 4,
                                 columnspan=5 if compact else 1, sticky='w',
                                 padx=(0 if compact else 8, 0))

            row.bind('<Configure>', layout, add='+')
        else:
            label.pack(side='left', padx=(0, 8))
            self.menu.pack(side='left', fill='x', expand=True, padx=(0, 8))
            connect.pack(side='left', padx=(0, 8))
            refresh.pack(side='left')
            if channel:
                channel.pack(side='left', padx=(8, 0))
        if channel_text and release_channel.current(ROOT) == 'test':
            desktop.button(desktop.server_toolbar, 'Direct join…', self.direct_join, False).pack(anchor='w')
        self.status = desktop.label(desktop.server_toolbar, '', 10, color=MUTED, bg=PANEL)
        self.status.bind('<Configure>', lambda event: self.status.configure(wraplength=max(event.width, 1)))
        self.render(None)
        row.bind('<Map>', lambda event: self.refresh() if event.widget is row else None)

    def show_notice(self, notice):
        self.status.configure(text=notice)
        if notice:
            self.status.pack(fill='x')
        else:
            self.status.pack_forget()

    def direct_join(self):
        if self.connecting or not self.available():
            self.show_notice('Leave your current lobby or match before joining directly.')
            return
        link = ask_dev_link(self.menu.winfo_toplevel())
        if not link or self.connecting or not self.available():
            return

        def work():
            try:
                lobby, selected, caps = dev_link_lobby(link, ROOT, self.profile)
                with closing(lobby):
                    return lobby.connection, selected, caps, ''
            except (OSError, ValueError, CommunityError) as exc:
                return None, None, None, str(exc) or 'Direct join failed.'

        def ready(result):
            self.connecting = False
            connection, selected, caps, error = result
            if error or not self.available():
                self.show_notice(error or 'Finish your current activity before connecting.')
                return
            self.switch_capabilities = caps
            self.switch_action = None
            self.on_switch(connection, selected)

        self.connecting = True
        self.show_notice('Checking the unlisted Dev host…')
        if not self.desktop.run_async(work, ready):
            self.connecting = False
            self.show_notice('Starter is busy. Try again in a moment.')

    def add_local_list_setting(self, panel):
        import tkinter as tk
        from tkinter import filedialog
        import group_connect
        from desktop_launcher import BG, MUTED, PANEL
        from release_channel import current

        if current(ROOT) != 'test':
            return
        self.desktop.label(panel, 'Beta server list', 16, True).pack(anchor='w')
        status = self.desktop.label(panel, '', 10, color=MUTED)
        status.configure(wraplength=420, justify='left')
        status.pack(anchor='w', pady=(4, 6))
        controls = tk.Frame(panel, bg=BG)
        controls.pack(anchor='w')

        def update_status():
            path = group_connect.local_list_path(self.profile)
            status.configure(text=f'Local server list: {path}' if path else 'Using the published server list.')
            reset.configure(state='normal' if path else 'disabled')

        def set_list(path):
            try:
                group_connect.set_local_list(self.profile, path)
            except (OSError, ValueError) as exc:
                status.configure(text=str(exc))
                return
            update_status()
            if self.loading:
                self.refresh_requested = True
            else:
                self.refresh()

        def choose():
            path = filedialog.askopenfilename(parent=panel, title='Use a local server list',
                                              filetypes=[('Server list (JSON)', '*.json')])
            if path:
                set_list(path)

        self.desktop.button(controls, 'Use a local server list', choose, False).pack(side='left', padx=(0, 8))
        reset = self.desktop.button(controls, 'Use published list', lambda: set_list(None), False)
        reset.pack(side='left')
        update_status()
        tk.Frame(panel, bg=PANEL, height=1).pack(fill='x', pady=(10, 14))

    def render(self, rows):
        index = self.menu.current()
        choice = self.choices[index][0] if 0 <= index < len(self.choices) else None
        self.directory_rows = rows
        versioned = (ROOT/'RELEASE.json').is_file()
        primary = (None, getattr(self.coordinator, 'announced_server_label', None) or self.coordinator.hostname, None)
        primary_listed = False
        endpoints = []
        if rows is not None:
            self.rejected_hosts.intersection_update(ident for ident, row in rows.items() if row[3])
        for ident, (name, region, endpoint, enrolled) in (rows or {}).items():
            if not enrolled or ident in self.rejected_hosts:
                continue
            label = f'{name} ({region})'
            if (endpoint['hostname'].lower(), endpoint['https_port']) == (self.coordinator.hostname, self.coordinator.port):
                primary_listed = True
                primary = (ident, label, endpoint) if versioned else (None, label, None)
            else:
                endpoints.append((ident, label, endpoint))
        choices = sorted(endpoints, key=lambda item: (item[1].casefold(), item[0]))
        if not versioned or primary[0] is not None:
            choices.insert(0, primary)
        current = self.selected[0] if self.selected else primary[0]
        if self.selected and str(current).startswith('unlisted:'):
            # Display the active session only. Never add it to directory rows or remote queries.
            choices.insert(0, (current, self.selected[1], None))
        if versioned and self.selected and not any(ident == current for ident, _, _ in choices):
            lobby = self.desktop.lobby
            current = next((ident for ident, _, endpoint in choices
                            if (endpoint['hostname'].lower(), endpoint['https_port']) ==
                            (lobby.hostname, lobby.port)), current)
        self.choices, self.connected_id = choices, current
        labels = [label for _, label, _ in choices]
        self.menu['values'] = [f'{label} · {endpoint["hostname"]}:{endpoint["https_port"]}'
                               if endpoint and labels.count(label) > 1 else label
                               for _, label, endpoint in choices]
        indices = {ident: i for i, (ident, _, _) in enumerate(choices)}
        selected_index = indices.get(choice, indices.get(current)) if index >= 0 else indices.get(current)
        if selected_index is None:
            self.menu.set('')
        else:
            self.menu.current(selected_index)
        label = self.selected[1] if self.selected else primary[1]
        if current in indices and (current is not None or primary_listed):
            label = choices[indices[current]][1]
        else:
            label = getattr(self.desktop.lobby, 'announced_server_label', None) or label
        self.desktop.set_live_server(label)
        self.update_selection_status()
        if self.open_lobby_channel is not None:
            self.refresh_open_lobbies()
            self.desktop.refresh_remote_rows()

    def update_selection_status(self):
        index = self.menu.current()
        if 0 <= index < len(self.choices) and self.choices[index][0] != self.connected_id:
            status = 'Not connected to the selected server.'
        elif self.directory_rows is not None and all(ident != self.connected_id for ident, _, _ in self.choices):
            status = 'Current host is no longer enrolled. Select another server.'
        else:
            status = ''
        self.desktop.set_server_selection_status(status)

    def refresh(self):
        if self.loading or self.desktop.closing:
            return
        self.loading = True
        def worker():
            # T3BackEndServer#205: the server group list first; the coordinator only adds what it still lists.
            rows, notice = None, ''
            release = None
            try:
                import group_connect
                from code_sets import running_release
                release = running_release(ROOT)
                channel = release['channel'] if release else 'stable'
                servers, notice = group_connect.list_directory(ROOT, self.profile, channel=channel)
                if release is not None:  # a versioned release lists only its own environment's servers
                    servers = group_connect.channel_servers(servers, channel)
                rows = group_connect.server_rows(servers)
            except (OSError, ValueError) as exc:
                notice = str(exc)
            try:
                if release is None:  # the coordinator's listing has no environments: older builds only
                    legacy = regional_servers(self.coordinator)
                    rows = legacy if rows is None else {**legacy, **rows}
            except CommunityError as exc:
                notice = notice or ('' if rows else str(exc))
            def finished():
                self.loading = False
                if self.refresh_requested:
                    self.refresh_requested = False
                    self.refresh()
                    return
                if rows is not None:
                    self.open_lobby_channel = release['channel'] if release is not None else None
                    self.render(rows)
                self.show_notice(notice)
            self.desktop.access_messages.put(finished)
        threading.Thread(target=worker, daemon=True).start()

    def open_lobby_endpoints(self):
        if self.open_lobby_channel is None:
            return {}
        lobby = self.desktop.lobby
        seen = {(lobby.hostname.lower(), lobby.port)}
        targets = {}
        for host_id, label, endpoint in self.choices:
            if host_id == self.connected_id or endpoint is None:
                continue
            address = endpoint['hostname'].lower(), endpoint['https_port']
            if address not in seen:
                seen.add(address)
                targets[host_id] = (label, endpoint)
        return targets

    def open_lobby_snapshot(self, host_id, endpoint):
        data = self.open_lobby_cache.get(host_id)
        if data is not None and data.endpoint == endpoint and data.channel == self.open_lobby_channel:
            return data
        return None

    def open_lobby_rows(self):
        rows = []
        now = time.monotonic()
        for host_id, (label, endpoint) in self.open_lobby_endpoints().items():
            data = self.open_lobby_snapshot(host_id, endpoint)
            if data is not None and now < data.visible_until:
                display_label = f'{label} (last seen)' if data.unavailable else label
                rows.extend(dict(match, browser_key=f'{host_id}/{match["id"]}', remote_endpoint=endpoint,
                                 remote_host=host_id, remote_label=display_label, remote_ping=data.ping)
                            for match in data.matches)
        return rows

    def open_lobby_notice(self):
        unavailable = []
        for host_id, (label, endpoint) in self.open_lobby_endpoints().items():
            data = self.open_lobby_snapshot(host_id, endpoint)
            if data is not None and data.unavailable:
                unavailable.append(label)
        return f'Could not refresh lobbies on {", ".join(unavailable)}. Retrying…' if unavailable else ''

    def awaiting_servers(self):
        """Another server hasn't answered yet, so an empty list isn't the whole answer."""
        return any(self.open_lobby_snapshot(host_id, endpoint) is None
                   for host_id, (_, endpoint) in self.open_lobby_endpoints().items())

    def refresh_open_lobbies(self, *, now=False):
        if self.desktop.closing:
            return
        if now:  # those over the limit of four at a time follow on the next turns
            for data in self.open_lobby_cache.values():
                data.refresh_at = 0
        targets = self.open_lobby_endpoints()
        for stale in self.open_lobby_cache.keys() - targets.keys():
            self.open_lobby_cache.pop(stale)
        moment = time.monotonic()
        for host_id, (_, endpoint) in targets.items():
            if len(self.open_lobby_queries) >= 4:
                break
            if host_id in self.open_lobby_queries:
                continue
            cached = self.open_lobby_snapshot(host_id, endpoint)
            if cached is not None and cached.refresh_at > moment:
                continue
            connection = cached.connection if cached is not None else None
            self.open_lobby_queries.add(host_id)
            threading.Thread(target=self.fetch_open_lobbies,
                             args=(host_id, endpoint, connection, self.open_lobby_channel), daemon=True).start()

    def fetch_open_lobbies(self, host_id, endpoint, connection, channel):
        from code_sets import server_release
        from group_connect import connect_listed, player_seed

        matches, ping = [], None
        delay = 30  # An enrolled host on another channel may return after its next rollout.
        unavailable = revoked = False
        try:
            if connection is None:
                connection = connect_listed(endpoint, player_seed(self.profile), ssl_context=self.coordinator.context)
            with closing(DirectClient(connection, ssl_context=self.coordinator.context)) as client:
                announced = server_release(client.capabilities())
                if announced is None or announced['channel'] == channel:
                    matches = client.live_matches(open_only=True)
                    ping = client.lobby_ping_ms()
                    delay = OPEN_LOBBY_REFRESH_SECONDS
        except (OSError, ValueError, CommunityError) as error:
            unavailable = True
            delay = OPEN_LOBBY_RETRY_SECONDS
            revoked = str(error) == 'Invitation is invalid or revoked.'
            if revoked:
                connection = None

        def finished():
            self.open_lobby_queries.discard(host_id)
            current = self.open_lobby_endpoints().get(host_id)
            if self.desktop.closing or current is None or current[1] != endpoint or channel != self.open_lobby_channel:
                return
            now = time.monotonic()
            previous = self.open_lobby_snapshot(host_id, endpoint)
            if unavailable:
                # Failed reads cannot extend the lifetime of the last verified list.
                retain = not revoked and previous is not None and now < previous.visible_until
                snapshot = OpenLobbySnapshot(endpoint, channel, now + delay, connection,
                                             previous.matches if retain else [], None,
                                             previous.visible_until if retain else 0, unavailable=True)
            else:
                snapshot = OpenLobbySnapshot(endpoint, channel, now + delay, connection, matches, ping,
                                             now + OPEN_LOBBY_MAX_AGE_SECONDS)
            self.open_lobby_cache[host_id] = snapshot
            self.desktop.refresh_remote_rows()

        self.desktop.access_messages.put(finished)

    def available(self, *, allow_lobby=False):
        desktop = self.desktop
        public = getattr(desktop, 'public_panel', None)
        pug = getattr(desktop, 'pug_panel', None)
        ranked = getattr(pug, 'state', {})
        return (not desktop.closing and getattr(desktop, 'lobby_start', None) is None
                and (allow_lobby or desktop.room is None) and desktop.watch_id is None
                and desktop.game_status in ('idle', 'stopped', 'finished', 'failed')
                and getattr(desktop, 'local_host', None) is None
                and not (ranked.get('queued') or ranked.get('room'))
                and not any(set(getattr(panel, 'pending', ())) - {'poll'} for panel in (public, pug)))

    def select_server(self, _event):
        if self.open_lobby_channel is not None:
            self.connect()
        else:
            self.update_selection_status()

    def restore_connected_selection(self):
        for index, (ident, _, _) in enumerate(self.choices):
            if ident == self.connected_id:
                self.menu.current(index)
                break
        else:
            self.menu.set('')
        self.update_selection_status()

    def connect(self):
        index = self.menu.current()
        if not 0 <= index < len(self.choices):
            return
        self.connect_choice(*self.choices[index])

    def connect_to_open_lobby(self, target, verb, team):
        host_id = target['remote_host']
        match = self.open_lobby_endpoints().get(host_id)
        if match is None or match[1] != target['remote_endpoint']:
            self.show_notice('This host changed. Refresh the lobby list and try again.')
            return
        action = (verb, target['id'], bool(target.get('setup')), team)
        self.connect_choice(host_id, *match, action=action)

    def connect_choice(self, ident, label, endpoint, *, action=None):
        if ident == self.connected_id or self.connecting:
            return
        dropdown = action is None and self.open_lobby_channel is not None
        blocked = 'Leave your lobby, game, or ranked queue before switching servers.'
        waiting = 'Wait for the current operation to finish.'
        removed = 'This host is no longer enrolled.'

        def fail(message):
            if dropdown:
                self.connecting = False
                self.menu.configure(state='readonly')
                self.restore_connected_selection()
            self.show_notice(message)

        if not self.available(allow_lobby=dropdown):
            return fail(blocked)
        if self.desktop.busy and (not self.desktop.background_busy or (not dropdown and action is None)):
            return fail(waiting)
        if ident is not None and endpoint is None:
            return fail('Refresh the server list before connecting.')

        if dropdown:
            self.connecting = True
            self.menu.configure(state='disabled')
            if self.desktop.room is not None:
                def left(error):
                    if error:
                        return fail(error)
                    if ident == self.connected_id:
                        return fail('')
                    if all((server_id, target) != (ident, endpoint) for server_id, _, target in self.choices):
                        return fail(removed)
                    self.connecting = False
                    self.connect_choice(ident, label, endpoint)

                self.show_notice('Leaving the current lobby…')
                if not self.desktop.exit_lobby(on_switch=left):
                    fail(waiting)
                return

        cached = self.open_lobby_snapshot(ident, endpoint) if action is not None else None
        open_connection = cached.connection if cached is not None else None
        channel = self.open_lobby_channel

        def work():
            try:
                if open_connection is not None:
                    connection = open_connection
                elif ident is None or (endpoint['hostname'].lower(), endpoint['https_port']) == (
                        self.coordinator.hostname, self.coordinator.port):
                    connection = self.coordinator.connection
                else:
                    # Player key login (#205); a coordinator ticket only for a server not yet updated.
                    import group_connect
                    try:
                        connection = group_connect.connect_listed(
                            endpoint, group_connect.player_seed(self.profile), ssl_context=self.coordinator.context)
                    except CommunityError:
                        if action is not None or getattr(self.coordinator, 'unlisted', False) is True:
                            raise
                        connection = connect_regional(self.coordinator, ident, endpoint)
                with closing(DirectClient(connection, ssl_context=self.coordinator.context)) as candidate:
                    caps = candidate.capabilities()
                    if action is not None:
                        from code_sets import server_release
                        announced = server_release(caps)
                        if announced is not None and announced['channel'] != channel:
                            raise CommunityError('That server moved to a different release channel.')
                        if check_open_lobby(candidate, *action[:3]) is None:
                            raise CommunityError('That lobby changed or is no longer open.')
                return connection, caps, ''
            except (OSError, ValueError, CommunityError) as exc:
                return None, None, str(exc)

        def ready(result):
            connection, caps, error = result
            if error:
                if error == removed and self.directory_rows is not None:
                    self.rejected_hosts.add(ident)
                    self.render(self.directory_rows)
                fail(error)
            elif all((server_id, target) != (ident, endpoint) for server_id, _, target in self.choices):
                fail(removed)
            elif self.available():
                self.switch_capabilities = caps
                self.switch_action = action
                self.on_switch(connection, (ident, label) if ident else None)
            else:
                fail(blocked)
        self.show_notice(f'Connecting to {label}…')
        if not self.desktop.run_async(work, ready):
            fail(waiting)


# --- Can't reach the server (#249) -------------------------------------------------------------------------
# When player-key sign-in to every listed server fails, the Starter explains why in its own branded window,
# writes a log the player can attach to a bug report, and offers Retry (with backoff) and Play offline. The
# invitation file picker opens only from that window's "I have an invitation file" button.

CONNECT_LOG_FOLDER = 'logs'
CONNECT_LOG_KEEP = 20
CONNECT_RETRY_DELAYS = (3, 6, 12, 24, 30)  # seconds before each Retry; the last repeats
CONNECT_REASONS = {
    # reason: (what happened, in a few words; what it usually means)
    'timeout': ('The server did not answer in time.',
                'It may be down or restarting, or a firewall or VPN may be blocking the connection.'),
    'refused': ('The server refused the connection.',
                'The server program is probably not running right now, or it is restarting.'),
    'dropped': ('The connection was dropped.',
                'The server or your network closed the connection part way through.'),
    'dns': ('The server name could not be found.',
            'Your PC may be offline, or your internet provider\'s name lookup (DNS) is not answering.'),
    'network': ('Your PC could not reach the network.',
                'Check that you are connected to the internet.'),
    'certificate': ('The server\'s security certificate could not be verified.',
                    'This is usually a wrong PC clock or out-of-date root certificates.'),
    'secure': ('A secure (HTTPS) connection could not be set up.',
               'Security software or a network filter may be interfering with the connection.'),
    'rejected': ('The server did not accept your player key.',
                 'The server may be closed to new players right now.'),
    'server_error': ('The server answered with an error.',
                     'The server is running but had a problem. It is usually fixed by trying again later.'),
    'no_list': ('The server list could not be downloaded.',
                'Starter needs the list once to know which servers to try.'),
    'no_servers': ('No server is listed for this Starter.',
                   'There is no server for this release channel at the moment.'),
    'unknown': ('Starter could not sign in.', 'The log has the details.'),
}
_IPV4 = re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b')
_IPV6 = re.compile(r'\b(?:[0-9a-fA-F]{1,4}:){2,7}[0-9a-fA-F]{1,4}\b')
_TOKENISH = re.compile(r'[A-Za-z0-9_\-+/=]{32,}')


def scrub_log_text(text):
    """Keep IP addresses, keys, tokens and the Windows user name out of a log players post publicly."""
    text = _TOKENISH.sub('[redacted]', _IPV6.sub('[address]', _IPV4.sub('[address]', str(text))))
    home = str(pathlib.Path.home())
    if len(home) > 3:
        text = text.replace(home, '~')
    return text


def connect_failure_reason(error):
    """One of CONNECT_REASONS for a sign-in failure, looking through the exception's causes."""
    import errno
    from urllib.error import URLError
    unreachable = {errno.ENETUNREACH, errno.EHOSTUNREACH, 10051, 10065}  # and WSAENETUNREACH, WSAEHOSTUNREACH
    seen, current = set(), error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLCertVerificationError):
            return 'certificate'
        if isinstance(current, (socket.timeout, TimeoutError)):
            return 'timeout'
        if isinstance(current, ConnectionRefusedError):
            return 'refused'
        if isinstance(current, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError,
                                http.client.RemoteDisconnected, http.client.IncompleteRead)):
            return 'dropped'
        if isinstance(current, socket.gaierror):
            return 'dns'
        if isinstance(current, ssl.SSLError):
            return 'secure'
        if isinstance(current, OSError) and getattr(current, 'errno', None) in unreachable:
            return 'network'
        current = current.reason if isinstance(current, URLError) else (
            current.__cause__ or current.__context__)
    message = str(error)
    if 'server list is unavailable' in message:
        return 'no_list'
    if 'did not accept this player' in message:
        return 'rejected'
    if isinstance(error, CommunityError) and not isinstance(error, CommunityConnectionError):
        return 'server_error'
    return 'unknown'


class ConnectReport:
    """What one sign-in walk tried and how each attempt failed; read by the window and written to the log."""

    def __init__(self, channel='stable'):
        self.channel = channel
        self.started = time.strftime('%Y-%m-%d %H:%M:%S %z')
        self.attempts = []  # (name, region, hostname, https_port, reason, detail)
        self.list_error = None
        self.certificate_help = None

    def add(self, server, error):
        from release_installs import certificate_failure_message
        reason = connect_failure_reason(error)
        if reason == 'certificate' and self.certificate_help is None:
            import sys
            # The #196 guidance names Windows settings; Linux gets the plain clock and certificate steps.
            self.certificate_help = (certificate_failure_message(error) if sys.platform == 'win32' else
                                     'Check that the system clock and time zone are right (timedatectl), update '
                                     'the ca-certificates package, and reopen Starter.')
        self.attempts.append((str(server.get('name') or server.get('id') or 'Server'), str(server.get('region') or ''),
                              str(server.get('hostname') or ''), server.get('https_port'), reason,
                              self._detail(error)))

    def list_failed(self, error):
        self.list_error = (connect_failure_reason(error) if 'server list' not in str(error) else 'no_list',
                           self._detail(error))

    @staticmethod
    def _detail(error):
        chain, seen, current = [], set(), error
        while current is not None and id(current) not in seen and len(chain) < 5:
            seen.add(id(current))
            chain.append(f'{type(current).__name__}: {current}')
            current = current.__cause__ or current.__context__
        return scrub_log_text(' <- '.join(chain))[:600]

    @property
    def reason(self):
        if not self.attempts:
            return 'no_list' if self.list_error else 'no_servers'
        reasons = [attempt[4] for attempt in self.attempts]
        if all(reason == 'certificate' for reason in reasons):
            return 'certificate'
        known = [reason for reason in reasons if reason not in ('certificate', 'unknown')] or reasons
        return max(dict.fromkeys(known), key=known.count)  # the most common; ties go to the first tried

    def headline(self):
        if self.reason in ('no_list', 'no_servers'):
            return 'Can\'t find a server'
        return 'Can\'t reach the server'

    def summary(self):
        what, why = CONNECT_REASONS[self.reason]
        if not self.attempts:
            return f'{what} {why}'
        names = [attempt[0] for attempt in self.attempts]
        tried = names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]
        count = 'the only server' if len(names) == 1 else f'all {len(names)} servers'
        return f'Starter tried {count} for this release ({tried}), and none let you in. {what} {why}'

    def advice(self, *, local_available=False):
        reason = self.reason
        steps = ['Select Retry. Starter waits a little longer before each try.']
        if reason == 'certificate':
            steps.insert(0, self.certificate_help or CONNECT_REASONS['certificate'][1])
        elif reason in ('dns', 'network', 'no_list', 'timeout', 'secure'):
            steps.append('Check your internet connection, and pause any VPN or firewall that might block Starter.')
        if reason in ('timeout', 'refused', 'server_error', 'rejected', 'no_servers', 'dropped'):
            steps.append('The server may be down for a moment. Check the community Discord for server news.')
        if local_available:
            steps.append('Select Play offline to use Local Play on this PC while the servers are away.')
        steps.append('Reporting a bug? Attach the log (Open log) so we can see what happened.')
        return steps

    def log_text(self, *, starter=''):
        import platform
        lines = ['Phoenix Rising Starter: connection log (#249)',
                 f'Time: {self.started}', f'Starter: {starter or "unknown"}', f'Release channel: {self.channel}',
                 f'System: {platform.system()} {platform.release()} ({platform.machine()}), '
                 f'Python {platform.python_version()}',
                 f'Result: {self.headline()} ({self.reason})', '']
        if self.list_error:
            lines += [f'Server list refresh failed ({self.list_error[0]}): {self.list_error[1]}', '']
        if not self.attempts:
            lines.append('No server was tried.')
        for number, (name, region, hostname, port, reason, detail) in enumerate(self.attempts, 1):
            place = f' ({region})' if region else ''
            target = f'{hostname}:{port}' if hostname else 'unknown address'
            lines += [f'{number}. {name}{place}, {target}', f'   Reason: {reason}: {CONNECT_REASONS[reason][0]}',
                      f'   Detail: {detail}']
        return scrub_log_text('\n'.join(lines)) + '\n'

    def write(self, profile=None, *, starter=''):
        """Write the log under the Starter profile's logs folder, keeping the newest few; returns its path."""
        folder = pathlib.Path(profile if profile is not None else starter_profile()) / CONNECT_LOG_FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime('%Y%m%d-%H%M%S')
        # Number after the newest log of this second, so a pruned name is never reused out of order.
        taken = [int(p.stem.rsplit('-', 1)[1]) for p in folder.glob(f'connect-{stamp}-*.log')
                 if p.stem.rsplit('-', 1)[1].isdigit()]
        path = folder / f'connect-{stamp}-{max(taken, default=0) + 1:02d}.log'
        path.write_text(self.log_text(starter=starter), encoding='utf-8')
        for old in sorted(folder.glob('connect-*.log'))[:-CONNECT_LOG_KEEP]:
            try:
                old.unlink()
            except OSError:
                pass
        return path


def connect_retry_delay(retries):
    """Seconds to wait before Retry number `retries` (1 for the first)."""
    return CONNECT_RETRY_DELAYS[min(max(retries, 1), len(CONNECT_RETRY_DELAYS)) - 1]


def reveal_path(path, *, folder=False):
    """Open the log, or its folder with the log selected, in the system's own viewer."""
    import subprocess
    import sys
    path = pathlib.Path(path)
    if sys.platform == 'win32':
        if folder:
            subprocess.Popen(['explorer', '/select,', str(path)])
        else:
            os.startfile(str(path))  # noqa: S606 - the player's own log file
    else:
        subprocess.Popen(['xdg-open', str(path.parent if folder else path)])


def ask_after_connect_failure(parent, report, *, local_available, retry, log_path, starter='', invitation=True):
    """Show the branded "Can't reach the server" window until the player picks something.

    Returns ('connected', (lobby, preferred)) after a successful Retry, or ('invitation', None), ('offline', None)
    or ('quit', None). `retry(report)` runs on a worker thread and returns (lobby, preferred) or raises. The
    invitation link is left out where the Starter has no invitation route (the versioned Linux Starter)."""
    import tkinter as tk
    try:
        from desktop_launcher import ACCENT, BG, MUTED, PANEL, TEXT, art_photo, set_phoenix_icon
    except ImportError:  # a trimmed package: plain colours, no artwork
        BG, PANEL, TEXT, MUTED, ACCENT = '#0a111b', '#132335', '#eff7ff', '#9fb3c6', '#4be4c1'
        art_photo = set_phoenix_icon = None
    state = {'choice': None, 'report': report, 'log': log_path, 'retries': 0, 'worker': None, 'result': None}
    window = tk.Toplevel(parent)
    window.title('Phoenix Rising Starter')
    window.configure(bg=BG, padx=24, pady=20)
    window.resizable(False, False)
    images = []
    if art_photo is not None:
        try:
            icon = art_photo(window, 'phoenix-icon.png')
            images.append(icon)
            set_phoenix_icon(window, icon)
            emblem = art_photo(window, 'phoenix-emblem.png')
            factor = max(1, emblem.width() // 120)
            emblem = emblem.subsample(factor, factor) if factor > 1 else emblem
            images.append(emblem)
        except (OSError, tk.TclError):
            emblem = None
    else:
        emblem = None
    window._phoenix_images = images  # keep the artwork alive while the window is open
    head = tk.Frame(window, bg=BG)
    head.pack(fill='x')
    if emblem is not None:
        tk.Label(head, image=emblem, bg=BG).pack(side='left', padx=(0, 16))
    titles = tk.Frame(head, bg=BG)
    titles.pack(side='left', fill='x', expand=True)
    tk.Label(titles, text='PHOENIX RISING', bg=BG, fg=ACCENT, font=('Segoe UI Semibold', 10)).pack(anchor='w')
    headline = tk.Label(titles, bg=BG, fg=TEXT, font=('Segoe UI Semibold', 18))
    headline.pack(anchor='w')
    summary = tk.Label(titles, bg=BG, fg=TEXT, font=('Segoe UI', 10), justify='left', wraplength=440)
    summary.pack(anchor='w', pady=(4, 0))
    body = tk.Frame(window, bg=PANEL, padx=14, pady=10)
    body.pack(fill='x', pady=(14, 0))
    tried = tk.Label(body, bg=PANEL, fg=MUTED, font=('Segoe UI', 9), justify='left', wraplength=560)
    tried.pack(anchor='w')
    tk.Label(body, text='What you can do', bg=PANEL, fg=TEXT,
             font=('Segoe UI Semibold', 10)).pack(anchor='w', pady=(8, 2))
    steps = tk.Label(body, bg=PANEL, fg=TEXT, font=('Segoe UI', 10), justify='left', wraplength=560)
    steps.pack(anchor='w')
    status = tk.Label(window, text='', bg=BG, fg=ACCENT, font=('Segoe UI', 10))
    status.pack(anchor='w', pady=(10, 0))
    buttons = tk.Frame(window, bg=BG)
    buttons.pack(fill='x', pady=(8, 0))

    def button(frame, text, command, *, primary=False):
        widget = tk.Button(frame, text=text, command=command, relief='flat', bd=0, padx=14, pady=6,
                           font=('Segoe UI Semibold' if primary else 'Segoe UI', 10), cursor='hand2',
                           bg=ACCENT if primary else '#20374a', fg=BG if primary else TEXT,
                           activebackground='#6ff0d4' if primary else '#31566c',
                           activeforeground=BG if primary else TEXT)
        widget.pack(side='left', padx=(0, 8))
        return widget

    def link(frame, text, command):
        widget = tk.Label(frame, text=text, bg=BG, fg=MUTED, font=('Segoe UI', 9, 'underline'), cursor='hand2')
        widget.bind('<Button-1>', lambda _event: command())
        widget.pack(side='left', padx=(0, 14))
        return widget

    def show(current):
        headline.configure(text=current.headline())
        summary.configure(text=current.summary())
        rows = [f'•  {name}{f" ({region})" if region else ""}: {CONNECT_REASONS[reason][0]}'
                for name, region, _host, _port, reason, _detail in current.attempts]
        tried.configure(text='Servers tried\n' + '\n'.join(rows) if rows else 'No server could be tried.')
        steps.configure(text='\n'.join(f'{n}.  {step}' for n, step in
                                       enumerate(current.advice(local_available=local_available), 1)))

    def finish(choice):
        if state['worker'] is not None:
            return  # a retry is running; it finishes first
        state['choice'] = choice
        window.destroy()

    def open_log(folder=False):
        try:
            reveal_path(state['log'], folder=folder)
        except OSError as exc:
            status.configure(text=f'Could not open the log: {exc}. It is at {state["log"]}')

    def set_busy(busy):
        for widget in (retry_button, *extra_buttons):
            widget.configure(state='disabled' if busy else 'normal')

    def countdown(remaining):
        if not window.winfo_exists():
            return
        if remaining > 0:
            status.configure(text=f'Trying again in {remaining} s…')
            window.after(1000, countdown, remaining - 1)
            return
        status.configure(text='Connecting to the servers…')
        fresh = ConnectReport(current_report().channel)

        def work():
            try:
                state['result'] = ('connected', retry(fresh))
            except Exception as exc:  # noqa: BLE001 - every failure is shown in the window
                state['result'] = ('failed', exc)
        state['report'] = fresh
        state['worker'] = threading.Thread(target=work, name='starter-retry', daemon=True)
        state['worker'].start()
        window.after(150, poll)

    def current_report():
        return state['report']

    def poll():
        worker = state['worker']
        if worker is not None and worker.is_alive():
            window.after(150, poll)
            return
        state['worker'] = None
        outcome, value = state['result']
        if outcome == 'connected' and value[0] is not None:
            state['choice'] = ('connected', value)
            window.destroy()
            return
        report_now = current_report()
        if outcome == 'failed' and not report_now.attempts and report_now.list_error is None:
            report_now.list_failed(value)
        try:
            state['log'] = report_now.write(starter=starter)
        except OSError:
            pass
        show(report_now)
        status.configure(text=f'Still can\'t connect (try {state["retries"] + 1}). The log is updated.')
        set_busy(False)

    def start_retry():
        state['retries'] += 1
        set_busy(True)
        countdown(connect_retry_delay(state['retries']))

    retry_button = button(buttons, 'Retry', start_retry, primary=True)
    extra_buttons = []
    if local_available:
        extra_buttons.append(button(buttons, 'Play offline', lambda: finish(('offline', None))))
    extra_buttons.append(button(buttons, 'Quit', lambda: finish(('quit', None))))
    links = tk.Frame(window, bg=BG)
    links.pack(fill='x', pady=(12, 0))
    link(links, 'Open log', open_log)
    link(links, 'Open log folder', lambda: open_log(folder=True))
    if report.channel == 'test':
        extra_buttons.append(link(links, 'Direct join…', lambda: finish(('direct', None))))
    if invitation:
        extra_buttons.append(link(links, 'I have an invitation file from my host…',
                                  lambda: finish(('invitation', None))))
    window.protocol('WM_DELETE_WINDOW', lambda: finish(('quit', None)))
    show(report)
    window.update_idletasks()
    width, height = window.winfo_reqwidth(), window.winfo_reqheight()
    left = max(0, (window.winfo_screenwidth() - width) // 2)
    top = max(0, (window.winfo_screenheight() - height) // 3)
    window.geometry(f'+{left}+{top}')
    window.lift()
    window.focus_force()
    retry_button.focus_set()
    window.wait_window()
    return state['choice'] or ('quit', None)


def choose_invitation_file(parent):
    """The legacy invitation picker, opened only when the player asked for it (#249)."""
    from tkinter import filedialog
    return filedialog.askopenfilename(parent=parent, title='Open the player invitation your host sent you',
                                      filetypes=[('Player invitation', '*.json')])


def recover_from_connect_failure(parent, report, *, root, profile, saved, local_available, voice=True):
    """Write the log, then loop on the branded window until the player connects, opens a valid invitation,
    plays offline or quits. Returns ('connected', (lobby, preferred)), ('invitation', connection), ('offline',
    None) or ('quit', None). With `saved` None (the Linux Starter) there is no invitation link."""
    from tkinter import messagebox
    try:
        from desktop_launcher import starter_version
        starter = starter_version(root)
    except Exception:  # noqa: BLE001 - the label is only for the log
        starter = ''
    try:
        log_path = report.write(profile, starter=starter)
    except OSError as exc:
        print('Could not write the connection log:', exc)
        log_path = pathlib.Path(profile) / CONNECT_LOG_FOLDER
    # The Windows Starter keeps its push-to-talk key beside the profile; Linux keeps voice settings elsewhere.
    proximity = pathlib.Path(profile) / 'proximity-voice.json' if voice else None

    def retry(fresh):
        return preferred_group_lobby(root, proximity_settings=proximity, profile=profile, report=fresh)

    while True:
        choice, value = ask_after_connect_failure(parent, report, local_available=local_available, retry=retry,
                                                  log_path=log_path, starter=starter, invitation=saved is not None)
        if choice == 'direct':
            link = ask_dev_link(parent)
            if link:
                try:
                    lobby, selected, _ = dev_link_lobby(link, root, profile, proximity=proximity)
                    return 'connected', (lobby, selected)
                except (CommunityError, OSError, ValueError) as exc:
                    messagebox.showerror('Direct join', str(exc), parent=parent)
            continue
        if choice != 'invitation':
            return choice, value
        filename = choose_invitation_file(parent)
        if not filename:
            continue  # canceled: back to the explanation, never a dead end
        try:
            connection = validate_connection(read_json(filename, 16384))
        except (OSError, ValueError) as exc:
            messagebox.showerror('Player invitation', f'That file is not a player invitation.\n\n{exc}', parent=parent)
            continue
        write_json(saved, connection)
        return 'invitation', connection


def open_startup_page(desktop, page):
    if page is not None and page != 'play' and getattr(desktop, 'public_panel', None) is not None:
        desktop.public_panel.play_default_pending = False
    if page == 'about':
        desktop.show_connection_info()
    elif page == 'settings':
        desktop.show_settings()
    elif page == 'weapons':
        armor = desktop.armor_panel
        armor.sections.select(armor.weapons.panel)
        desktop.show_panel('armor')
    elif page == 'armor' and getattr(desktop, 'embedded', False):
        armor = desktop.armor_panel
        armor.sections.select(armor.suits_panel)
        desktop.show_panel('armor')
    elif page in ('public', 'ranked', 'stats'):
        panel = desktop.public_panel if page == 'public' else desktop.pug_panel
        if panel is None:
            desktop.status.set('This community server does not support the requested page.')
        else:
            desktop.show_panel('pug' if page == 'ranked' else page)
    elif page == 'play' and desktop.public_panel is not None and desktop.play_entry_mode is None:
        desktop.public_panel.open_default_play()
    elif page in ('play', 'maps', 'armor'):
        desktop.show_panel('lobbies' if page == 'play' else page)
    else:
        desktop.show_connection_info_once()


def main(root=ROOT, *, on_ready=None, embedded=None):
    primary = selected = None
    # FIX(local-play-options) #1085: the start options' request is taken once and needs no server sign-in.
    # Depends on: release_channel.LOCAL_PLAY_ENV set by clan_wars_windows.pyw; the one Local Play path (play_local).
    window_state = {'embedded': embedded, 'local_play': None if embedded else take_local_play_request()}
    while True:
        switched = show_direct_starter(root, primary=primary, selected=selected, on_ready=on_ready,
                                      window_state=window_state)
        if switched is None:
            return
        primary, selected = switched
        on_ready = None


def show_direct_starter(root, *, primary=None, selected=None, on_ready=None, window_state=None):
    import tkinter as tk
    from tkinter import messagebox
    from desktop_launcher import Desktop
    from startup_paths import installation_options
    from client_support import discover_game
    from map_sync import MapSync
    from release_installs import STARTER_PAGE_ENV, certificate_failure_message
    from steam_identity import read_steam_name
    local=starter_profile()
    local.mkdir(parents=True,exist_ok=True);saved=local/'connection.json'
    window_state = {} if window_state is None else window_state
    embedded = window_state.get('embedded')
    local_request = window_state.pop('local_play', None)  # the start options' Local Play request (#1085)
    ranked_invite = bool(os.environ.get('PHOENIX_RANKED_INVITE'))  # a ranked match link; RankedPugPanel takes it
    window = window_state.get('window')
    chooser = window
    if chooser is None:
        chooser = tk.Tk()
        chooser.withdraw()
    lobby=None
    local_available=False
    local_reason='The game folder was not found.'
    quit_requested = False
    attempted = None
    open_browser = primary is not None
    use_default = not open_browser and (root/GROUP_FILE).exists()
    try:
        try:
            game,workspace=installation_options();source=discover_game(game)
            local_reason = LocalHostSession(root, source, workspace).unavailable_reason
            local_available = local_reason is None
        except RuntimeError as exc:
            # Steam discovery reports a missing or ambiguous game as RuntimeError.
            raise ValueError(str(exc)) from exc
        if local_request is not None and not local_available:
            raise ValueError(f'Local Play: {local_reason}')
        if local_request is None and primary is None and selected is None:
            # T3BackEndServer#205: join the server group by player key first. GameServer01, the invitation
            # file and the coordinator are only the fallback, so the network works while GameServer01 is down.
            attempted = ConnectReport()
            try:
                group_lobby, preferred = preferred_group_lobby(root, proximity_settings=local/'proximity-voice.json',
                                                               report=attempted)
            except (CommunityError, OSError, ValueError) as exc:  # GroupCertificateError included (#196)
                print('Server group login failed:', exc)
                group_lobby = None
            if group_lobby is not None:
                primary = group_lobby.connection
                selected = (primary, preferred)
                use_default = False
                group_lobby.close()
        if local_request is not None:
            pass  # Local Play needs no server: the private host on this PC is the lobby (#1085)
        elif primary is None:
            if (root/GROUP_FILE).exists():
                primary = group_connection(root,local)
            elif saved.exists():
                primary = validate_connection(read_json(saved,16384))
            elif selected is None and (attempted.attempts or attempted.list_error or not local_available):
                # #249: explain the failure in the Starter's own window. The invitation picker opens only
                # when the player asks for it there.
                outcome = recover_from_connect_failure(
                    chooser, attempted, root=root, profile=local, saved=saved, local_available=local_available)
                if outcome[0] == 'connected':
                    group_lobby, preferred = outcome[1]
                    primary = group_lobby.connection
                    selected = (primary, preferred)
                    use_default = False
                    group_lobby.close()
                elif outcome[0] == 'invitation':
                    primary = outcome[1]
                elif outcome[0] == 'quit':
                    quit_requested = True
        connection = None if local_request is not None else primary if selected is None else selected[0]
        if connection is not None:
            proximity = local/'proximity-voice.json'
            lobby = DirectClient(connection, proximity_settings=proximity)
            try:
                preferred = None
                if use_default:
                    primary_lobby = lobby
                    lobby, preferred = preferred_regional_lobby(primary_lobby, proximity_settings=proximity)
                    if preferred is not None:
                        selected = (lobby.connection, preferred)
                        primary_lobby.close()
                if preferred is None:
                    validated_caps = window_state.pop('capabilities', None)
                    if validated_caps is None:
                        lobby.capabilities()
                    else:
                        lobby.apply_direct_capabilities(validated_caps)
            except CommunityError as exc:
                lobby.close()
                lobby=None
                certificate_error = certificate_failure_message(exc)
                if certificate_error:
                    messagebox.showerror('Secure server sign-in', certificate_error, parent=chooser)
                elif not local_available:
                    messagebox.showerror('Direct host connection','Could not open the lobby. Ask the host to check your access, certificate and TCP forwarding.')
    except (OSError, ValueError, CommunityError) as exc:
        if lobby is not None:
            lobby.close()
        lobby=None
        if not local_available:
            messagebox.showerror('Direct Starter setup',str(exc))
    finally:
        if chooser is not window:
            chooser.destroy()
    if lobby is None and local_available and not quit_requested:
        lobby = OfflineLobby()
    if lobby is None:
        # A canceled invitation or unreachable host does not invalidate the update.
        if on_ready is not None:
            on_ready()
        if window is not None:
            window.destroy()
        return
    class DirectDesktop(LocalPlayStartOptions, ClusterLobbyBrowser, Desktop):
        public_panel = None
        pug_panel = None
        armor_panel = None
        local_host = None
        local_desktop = None
        local_room = None
        local_play_owned = None
        local_play_page = None
        local_row = 'this-pc-local-host'

        def local_play_enabled(self):
            return (not self.closing and not self.controls_busy and self.room is None
                    and self.game_status in ('idle', 'stopped', 'finished', 'failed'))

        def refresh_local_controls(self):
            buttons = getattr(self, 'local_buttons', ())
            if not buttons:
                return
            server = self.local_host
            running = server is not None and server.thread is not None and server.thread.is_alive()
            if server is not None and not running and not self.controls_busy:
                self.local_host = self.local_room = None
            enabled = (running or self.local_play_enabled()) and not self.controls_busy
            for button in buttons:
                button.configure(text='Stop local host' if running else 'Start local host',
                                 state='normal' if enabled else 'disabled')
            if self.browsing_live_matches():
                self.render_local_row()

        def render_local_row(self):
            server = self.local_host
            if server is None or server.client is None or not server.thread.is_alive():
                if self.live_list.exists(self.local_row):
                    self.live_list.delete(self.local_row)
                return
            room = self.local_room or {}
            map_name = server.client.map_label(room['map']) if room.get('map') else 'Choose in lobby'
            players = str(len(room.get('players', [])))
            values = ('Local host', map_name or room.get('map', ''), 'This PC', '—', players, '—', 'Private')
            if self.live_list.exists(self.local_row):
                self.live_list.item(self.local_row, values=values)
            else:
                self.live_list.insert('', 0, iid=self.local_row, values=values)

        def render_live_matches(self, matches, *, ping=None):
            local_selected = self.live_list.selection() == (self.local_row,)
            super().render_live_matches(matches, ping=ping)
            self.render_local_row()
            if local_selected and self.live_list.exists(self.local_row):
                self.live_list.selection_set(self.local_row)
            self.render_live_controls()

        def render_live_controls(self):
            super().render_live_controls()
            self.refresh_local_controls()
            if self.live_list.exists(self.local_row) and not self.live_targets and self.watch_id is None:
                self.live_status.set('The private host on this PC is available.')
            if self.live_list.selection() == (self.local_row,):
                if not self.live_join_row.winfo_manager():
                    self.live_join_row.pack(side='left', before=self.spectate_button)
                self.live_team.configure(state='disabled')
                self.live_join_reason.set('Opens the private lobby on this PC.')
                self.live_join_button.configure(text='Open local host',
                                                state='normal' if self.local_play_enabled() else 'disabled')

        def join_live_selected(self):
            if self.live_list.selection() == (self.local_row,):
                if self.local_play_enabled():
                    self.open_local_host()
                return
            super().join_live_selected()

        def toggle_local_host(self):
            previous = self.local_host
            if previous is not None:
                self.stop_local_host(previous)
                return
            if not self.local_play_enabled():
                return
            self.start_local_host()
        def play_local(self, request=None):
            """The Local Play entry (#1085): today's steps by itself, with plain status lines. A request (the start
            options) then creates the lobby and starts the match by the one Local Play path."""
            self.refresh_local_controls()  # clears a host whose start failed, so the entry starts a new one
            action = local_play_action(self.local_host, enabled=self.local_play_enabled())
            if action == 'open':
                if self.local_desktop is not None:
                    self.local_desktop.root.deiconify()
                    self.local_desktop.root.lift()
                    if request is not None:
                        self.local_desktop.run_local_play(request)
                else:
                    self.status.set('Opening Local Play…')
                    self.open_local_host(request)
            elif action == 'wait':
                self.local_play_not_started(request, 'The local host is still starting or stopping. Try again in a moment.')
            elif action == 'busy':
                self.local_play_not_started(request, 'Local Play opens when you are not in a lobby or match.')
            else:
                self.start_local_host(open_when_ready=True, request=request)
        def start_local_host(self, *, open_when_ready=False, request=None):
            server = LocalHostSession(root, source, workspace)
            self.local_host = server
            # A host Local Play started is Local Play's own: leaving Local Play stops it (#1085).
            self.local_play_owned = server if open_when_ready else None
            self.status.set('Starting the local host…' if open_when_ready else 'Verifying the local host package…')
            def started(_):
                if open_when_ready:
                    if self.closing or self.local_host is not server:
                        return
                    self.render_live_controls()
                    self.status.set('Opening Local Play…')
                    self.open_local_host(request)
                    return
                self.status.set('Local host ready. Choose it from live matches.')
                self.show_panel('live')
                self.render_local_row()
                if self.live_list.exists(self.local_row):
                    self.live_list.selection_set(self.local_row)
                self.render_live_controls()

            if not self.run_async(server.start, started):
                # The Starter is busy with another step: nothing started, so nothing is left waiting (#1085).
                self.local_host = None
                self.local_play_not_started(request, 'The Starter is busy. Try Local Play again in a moment.')
            self.refresh_local_controls()

        def stop_local_host(self, server):
            self.status.set('Stopping the local host…')

            def stopped(_):
                if self.local_host is server:
                    self.local_host = self.local_room = None
                    self.status.set('Local host stopped.')
                self.render_live_controls()

            return self.run_async(server.stop, stopped)  # False: the Starter is busy and nothing was stopped

        def open_local_host(self, request=None):
            server = self.local_host
            if server is None or server.client is None or not server.thread.is_alive():
                self.status.set('The local host has stopped.')
                self.render_live_controls()
                return
            client = server.client
            window = tk.Toplevel(self.root)
            local_workspace = workspace/'local-play-client'
            local_sync = MapSync(client, root, local_workspace)
            owner = self

            class LocalDesktop(Desktop):
                # FIX(starter-exit-entry) #1084: this window's Exit entry only closes Local Play.
                # Depends on: LocalDesktop.close returning to the Starter and leaving the local host running.
                exit_label = 'Back to the Starter'

                @property
                def local_host(self):
                    """The host closing this window stops: the one Local Play started (#1085), else none."""
                    return server if owner.local_play_owned is server else None

                def run_local_play(self, request):
                    """The one Local Play path (#1085): lobby, map, mode, bots, team and start, then the automatic
                    join. The page's Start button and the start options both come here."""
                    if self.room is not None:
                        owner.local_play_not_started(request, 'Leave this lobby first to start another Local Play match.')
                        self.status.set(owner.status.get())
                        return
                    if not (self.steam_name_loader and not self.warrior_name and not self.steam_lookup_running):
                        # enter_lobby takes the name this way here, and stops with only a status line without one.
                        from steam_identity import SteamIdentityError
                        try:
                            self.player_name_for_action()
                        except (ValueError, SteamIdentityError) as exc:
                            owner.local_play_not_started(request, f'No player name for Local Play: {exc}')
                            self.status.set(owner.status.get())
                            return
                    self.status.set('Creating the Local Play lobby\u2026')
                    learn = lambda caps, maps: save_local_play(local / LOCAL_PLAY_FILE, caps=caps, maps=maps)
                    self.enter_lobby(lambda name: local_play_steps(self.lobby, name, request, learn=learn),
                                     success=lambda room: self.local_play_ready(room, request))

                def local_play_ready(self, room, request):
                    self.render(room)
                    self.status.set(local_play_ready_text(room, request))
                    print('Local Play:', self.status.get(), flush=True)

                def render(self, room):
                    owner.local_room = room
                    super().render(room)

                def close(self):
                    match = (self.room or {}).get('match')
                    super().close()
                    if not isinstance(match, dict) or match.get('status') not in ('starting', 'ready'):
                        owner.local_room = None
                    owner.local_desktop = None
                    if owner.local_play_owned is server:  # leaving Local Play stops the host it started (#1085)
                        if owner.stop_local_host(server):
                            owner.local_play_owned = None
                        else:  # the Starter is busy: the host keeps running, still Local Play's, and the player is told
                            owner.status.set('Local Play is closed; the local host is still running. '
                                             'Stop it with Stop local host.')
                    owner.root.deiconify()
                    owner.render_live_controls()

            factory = lambda current: DirectGame(current, root, source, local_workspace,
                                                 local_workspace/'direct-desktop-control', map_sync=local_sync, weapon_state=local)
            # FIX(local-play-start-options) #1101: the Local Play window finds the player name as the Starter does (its
            # Warrior Name or Steam name, with the same saved files), not from a copy taken when it opened.
            # Depends on: Desktop reading the same default name files; enter_lobby using the Steam loader.
            # The Steam name the Starter already has is reused; only a Starter without one looks it up again.
            loader = self.steam_name_loader
            self.local_desktop = LocalDesktop(window, client, factory, map_sync=local_sync,
                                              steam_name_loader=(lambda: self.steam_name or loader()) if loader else None)
            if self.name.get().strip():
                self.local_desktop.name.set(self.name.get())
            window.title('Tribes Rivals: Clan Wars · Local Play')

            def stop_here():
                if self.local_desktop is not None:
                    self.local_desktop.close()
                self.stop_local_host(server)

            self.local_desktop.button(self.local_desktop.play_actions, 'Stop local host', stop_here, False).pack(
                side='left', padx=(4, 0))
            self.root.withdraw()
            self.watch_local_host(server, self.local_desktop)
            if request is not None:
                self.local_desktop.run_local_play(request)

        def watch_local_host(self, server, desktop):
            if self.closing or self.local_desktop is not desktop:
                return
            if not server.thread.is_alive():
                desktop.close()
                self.status.set('The local host stopped. The local match was closed.')
                return
            self.schedule_ui(500, self.watch_local_host, server, desktop)

        def show_fullscreen_scene(self):
            if self.public_panel is not None:
                self.public_panel.play_default_pending = False
            super().show_fullscreen_scene()

        def show_panel(self, name):
            if self.closing:
                return
            if self.public_panel is not None:
                self.public_panel.play_default_pending = False
            self.hide_inline_panels()
            if hasattr(self, 'tool_tips'):
                tab = {'lobbies': 'create_lobby', 'live': 'lobby_browser', 'public': 'public_ctf'}.get(name, name)
                self.tool_tips.event('open_tab', tab)
            if self.armor_panel is not None:
                self.armor_panel.panel.pack_forget()
            if self.local_play_page is not None:
                self.local_play_page.panel.pack_forget()
            if self.public_panel is not None:
                self.public_panel.panel.pack_forget()
            if self.maps_panel is not None:
                self.maps_panel.pack_forget()
            if self.pug_panel is not None:
                self.pug_panel.panel.pack_forget()
                self.pug_panel.stats_panel.pack_forget()
                if name in ('pug', 'stats'):
                    self.current_panel = name
                    self.lobby_panel.pack_forget()
                    panel = self.pug_panel.panel if name == 'pug' else self.pug_panel.stats_panel
                    self.pack_page(panel, pady=24)
                    self.pug_panel.open(name)
                    return
            if self.local_play_page is not None and name == 'localplay':
                self.current_panel = 'localplay'
                self.lobby_panel.pack_forget()
                self.pack_page(self.local_play_page.panel)
                self.local_play_page.open()
                return
            if name == 'armor' and self.armor_panel is not None:
                self.current_panel = 'armor'
                self.lobby_panel.pack_forget()
                self.pack_page(self.armor_panel.panel)
                self.armor_panel.open(focus_suit=True)
                return
            if self.public_panel is not None:
                if name == 'public' or (lobby.public_only and name != 'maps'):
                    self.current_panel = 'public'
                    self.lobby_panel.pack_forget()
                    self.pack_page(self.public_panel.panel)
                    return
            super().show_panel(name)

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
            window = getattr(window, '_phoenix_game_settings', window)
            from desktop_launcher import BG, MUTED, TEXT, show_message
            self.label(window, 'Proximity voice', 16, True).pack(anchor='w', pady=(14, 4))
            row = tk.Frame(window, bg=BG)
            row.pack(anchor='w')
            enabled = tk.BooleanVar(window, value=lobby.proximity_enabled.is_set())
            key = tk.StringVar(window, value=f'Change binding ({PTT_KEY_NAMES[lobby.proximity_key]})')

            def toggle():
                try:
                    lobby.set_proximity_voice(enabled.get())
                except OSError:
                    enabled.set(lobby.proximity_enabled.is_set())
                    show_message('Proximity voice', 'Voice is muted for this session. '
                                 'Could not save the setting. Check it after reconnecting.', parent=window)
                self.refresh_voice_notice()
                if hasattr(self, 'tool_tips'):
                    self.tool_tips.event('setting_changed', 'proximity_voice')

            def save_key(value):
                lobby.bind_proximity_key(value)
                key.set(f'Change binding ({PTT_KEY_NAMES[lobby.proximity_key]})')

            tk.Checkbutton(row, text='Enable proximity voice', variable=enabled, command=toggle,
                           bg=BG, fg=TEXT, activebackground=BG, activeforeground=TEXT,
                           selectcolor='#20374a').pack(side='left')
            button = self.button(row, 'Change binding', lambda: choose_proximity_key(window, save_key), False)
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

        def close(self, *, keep_window=False):
            if hasattr(self, 'tool_tips'):
                self.tool_tips.closed.set()
            if self.local_desktop is not None:
                self.local_desktop.close()
            try:super().close(keep_window=keep_window)
            finally:lobby.close()

    next_server = None
    coordinator = None
    try:
        if window is None:
            window = tk.Tk()
            window_state['window'] = window
        if embedded is not None:
            panels, parent = embedded
            if panels.stopped.is_set():
                window.destroy()
                return
            if not getattr(window, '_phoenix_embedded', False):
                panels.embed(window, parent)
        map_sync=MapSync(lobby,root,workspace)
        factory=lambda current:DirectGame(current,root,source,workspace,workspace/'direct-desktop-control',
                                          map_sync=map_sync,weapon_state=local,
                                          retail_session=getattr(embedded[0], 'retail_session', None) if embedded else None)
        gui=DirectDesktop(window,lobby,factory,
                          steam_name_loader=lambda:read_steam_name(source,root/'base-game-manifest.json'),
                          map_sync=map_sync, release_server_id=selected[1][0] if selected and selected[1] else None)
        facts = (lambda: LocalHostSession(root, source, workspace).local_play_facts()) if local_available else None
        gui.local_play_page = LocalPlayPage(tk, gui, local / LOCAL_PLAY_FILE, facts)  # map, mode, bots, score, Start
        gui.local_play_nav = gui.button(gui.sidebar, 'Local Play', lambda: gui.show_panel('localplay'), False)
        gui.local_play_nav.pack(fill='x', padx=18, pady=(6, 0), after=gui.lobbies_nav)
        if not local_available:
            gui.local_play_nav.configure(state='disabled')
            tk.Label(gui.sidebar, text=local_reason, bg='#0d1927', fg='#9fb3c6', font=('Segoe UI', 9),
                     justify='left', anchor='w', wraplength=175).pack(fill='x', padx=20, after=gui.local_play_nav)
        if local_available:
            gui.local_buttons = [gui.button(gui.play_actions, 'Start local host', gui.toggle_local_host, False)]
            for button in gui.local_buttons:
                button.pack(side='left', padx=(6, 0))
            gui.refresh_local_controls()
            if local_request is not None:
                gui.hold_start_options(local_request)  # played once the Starter is free (#1101)
        if lobby.public_supported:
            gui.public_panel = PublicCTFPanel(tk, gui, lobby)
            gui.lobbies_nav.configure(command=gui.public_panel.open_default_play)
            if lobby.public_only or (embedded is None and not open_browser):
                gui.public_panel.open_default_play()
            else:
                gui.show_panel('lobbies')
        if lobby.pug_supported or getattr(lobby, 'career_supported', False):
            gui.pug_panel = RankedPugPanel(tk, gui, lobby)
            if getattr(lobby, 'career_boards', False):
                gui.pug_panel.board_id = local_board_id(local)
        if primary is not None and isinstance(lobby, DirectClient):
            coordinator = lobby if selected is None else DirectClient(primary)
        # FIX(armor-tab-always-visible) #156: the Armor tab is always built; a server without Armor support gets
        # coordinator previews and cannot save. Mark both copies: ubuntu_starter.py does the same.
        # Depends on: lobby.armor_supported gating only saving; the primary (coordinator) server answering
        # armor previews.
        gui.armor_panel = ArmorPanel(tk, gui, lobby, model_directory=root/'armor-models',
                                     preview_lobby=coordinator, weapon_directory=root/'weapon-library',
                                     weapon_state=local)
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
        if coordinator is not None:
            def switch(connection, server):
                nonlocal next_server
                next_server = (connection, server)
                window_state['capabilities'] = picker.switch_capabilities
                window_state['open_lobby_action'] = picker.switch_action
                gui.close(keep_window=True)

            picker = RegionalServerPicker(gui, coordinator, selected[1] if selected else None, switch)
            if open_browser:
                gui.show_panel('live')
        window.protocol('WM_DELETE_WINDOW',gui.close)
        if on_ready is not None:
            window.update_idletasks()
            on_ready()
        if embedded is not None:
            panels.page = None
            gui.armor_panel.submit('load')
            panels.start(gui, open_startup_page, parent)
        else:
            gui.schedule_ui(None, open_startup_page, gui, os.environ.pop(STARTER_PAGE_ENV, None))
            if os.name == 'nt':
                gui.schedule_ui(None, gui.offer_windows_retail_import, workspace)
            gui.schedule_ui(None, gui.follow_launch_channel)
        action = window_state.pop('open_lobby_action', None)
        if embedded is None and local_request is None and action is None and not ranked_invite:
            # FIX(shortcut-asked-once) #1100: a start that leads into a match (Local Play start options, a lobby to
            # reopen, a ranked match link) never waits behind the shortcut question.
            # Depends on: local_request, action and ranked_invite being what this start carries.
            gui.schedule_ui(1500, gui.offer_desktop_shortcut)
        if action is not None:
            gui.schedule_ui(None, gui.resume_open_lobby_action, action)
        window.mainloop()
        if next_server is not None:
            gui.close_worker.join()
            return primary, next_server
    finally:
        if coordinator is not None and coordinator is not lobby:
            coordinator.close()
        lobby.close()
        if 'gui' in locals() and gui.local_host is not None:
            gui.local_host.stop()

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
