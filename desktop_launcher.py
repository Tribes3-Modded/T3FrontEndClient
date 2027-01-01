"""Development-only Community Starter lobby and owned game launcher."""
from array import array
from collections import deque
from dataclasses import dataclass, field
from operator import itemgetter
import base64
import zlib
import tempfile
import argparse
import json
import os
import webbrowser
import logging
from pathlib import Path
import queue
import re
import secrets
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, ttk
from urllib.parse import parse_qs, urlsplit

from client_support import save as save_json
from community_game import CommunityGame, MatchOver
from vehicle_actions import StationToggle, lobby_station_vehicles
from startup_paths import installation_options, local_directory
from player_names import display_name
from community_transport import (
    CONNECT_GRACE_LIMITS, CONNECT_GRACE_STATES, LOBBY_REMOVED,
    CommunityClient, CommunityError, CommunityConnectionError, DEFAULT_LOBBY_RULES,
    CAPTURE_THE_FLAG, DEFAULT_MATCH_LIMITS, MATCH_MODE_LABELS, MAX_LOBBY_BOTS, MAX_MATCH_MINUTES,
    MAX_RULE_PRESET_BYTES, MAX_SCORE_LIMIT, MODE_SCORE_UNITS, MODE_SHORT_LABELS, mode_code,
    DEFAULT_SPEED_CAPS, MAX_SPEED_KMH, validated_speed_caps,
    decode_match_rule_preset, read_server_map_options, validated_match_result, validated_match_rule_preset,
)
from match_start_line import start_line
from community_maps import BY_ID, LEGACY_MAPS, TA_ARENA, TEAM_DEATHMATCH, options, read_options
from boundary_controls import BoundaryDialog, mode_selection, mode_values, summary as boundary_summary, with_mode
from boundary_controls import GameplayDialog, gameplay_rows, gameplay_sections, gameplay_summary, supported_gameplay
from boundary_controls import SPEED_CAP_CHOICES, parse_speed_cap, speed_cap_text
from boundary_controls import KEPT_ANOTHER, NOT_CONFIRMED, ChoicesNotice, choice_label, choice_text, plan_choices, same_choice, saved_choices, send_choices
from map_sync_contract import (CATALOG_VERSION, CONTENT_STORE_CAPABILITY, MAP_STORE_CATALOG_CAPABILITY,
                               MAP_STORE_CATALOG_VERSION, SESSION_VERSION, valid_sha)
from steam_identity import SteamIdentityError, read_local_name, save_local_name
try:
    import map_details  # map credits and details (#273)
except ImportError:  # an install from before map credits: maps list and launch as before
    map_details = None

LAST_LOBBY_RULES = 'last-lobby-rules.json'
LAST_LOBBY_ACCESS = 'last-lobby-access.json'
TOLD_CHOICES = 'told-lobby-choices.json'  # why a choice isn't in use, as the player was told (#829)
CHOICES_RETRY_SECONDS = 2  # after a lost reply, before the player's choices are sent again
DEFAULT_LOBBY_ACCESS = {'locked': False, 'allowSpectators': True}
# Match phases after the match is over: Restart starts a rematch at once, no reason asked (T3BackEndServer#933).
FINISHED_MATCH_PHASES = ('stopped', 'ended', 'failed')
REMATCH_REASON = 'Rematch'
# Mirror match_roster.MATCH_MODE_RULES. Arena times rounds separately
# from the whole-match clock and does not use a kill limit.
MODE_LIMITS = {
    CAPTURE_THE_FLAG: DEFAULT_MATCH_LIMITS,
    TEAM_DEATHMATCH: {'scoreLimit': 25, 'matchMinutes': 10},
    TA_ARENA: {'scoreLimit': None, 'matchMinutes': 60},
}
# Local preferences only. Exported presets and the wire keep matchLimits.
# Older untagged values have no mode information. Retain them for CTF.
LIMIT_KEYS = {CAPTURE_THE_FLAG: 'matchLimits', TEAM_DEATHMATCH: 'tdmLimits', TA_ARENA: 'arenaLimits'}


# Local files may include every setting from several hosts. The 16 KiB limit is for one exported preset.
MAX_LOBBY_FILE_BYTES = 512 * 1024


def read_lobby_preferences(path):
    try:
        with path.open('rb') as stream:
            raw = stream.read(MAX_LOBBY_FILE_BYTES + 1)
        value = json.loads(raw) if len(raw) <= MAX_LOBBY_FILE_BYTES else None
    except (OSError, ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


# FIX(lobby-choices-named-once) #829
# Depends on: Desktop calling this before anything saves lobby settings, and flush_lobby_choices keeping choices_told.
def set_aside_damaged(path):
    """Keep a settings file that can't be read under another name, before the next save replaces it (#829).

    Returns the line for the player, or None when nothing is wrong."""
    try:
        with path.open('rb') as stream:
            raw = stream.read(MAX_LOBBY_FILE_BYTES + 1)
        value = json.loads(raw) if len(raw) <= MAX_LOBBY_FILE_BYTES else None
    except OSError:
        return None  # No file yet, or Windows holds it for a moment.
    except (ValueError, RecursionError):
        value = None
    if isinstance(value, dict):
        return None
    copy = path.with_suffix('.bad.json')
    try:
        path.replace(copy)
    except OSError:
        return None
    print(f'LOBBY_SETTING|damaged file kept|{copy.name}|null', flush=True)
    return 'Saved lobby settings', 'Unknown', "The server's defaults", f'The file was damaged. A copy is kept as {copy.name}.'


def lobby_speed_caps(room, caps):
    if room and caps.get('speedCapsEnabled') is True:
        try:
            return validated_speed_caps(room.get('speedCaps'))
        except ValueError:
            pass
    return None


def lobby_gameplay(room, caps):
    """(the host's settings, the lobby's changes to them), or ([], {}) on a host that offers none."""
    rows = gameplay_rows(caps)
    if not rows or not room:
        return [], {}
    choices = room.get('gameplay')  # left out while every setting is on its default
    if not isinstance(choices, dict):
        choices = {}
    return rows, supported_gameplay(choices, rows)[0]


# FIX(outposts-toggle) #821: the host says which rules a room has; the Starter keeps no list of modes for them.
# Depends on: the host sending boundaryDefault only for a mode with flags, and 'outposts' only where they apply.
def room_has_flags(room):
    """Whether the room's mode is played with flags. The mode's name counts only for a host that doesn't say it."""
    return 'boundaryDefault' in room or room.get('matchMode', CAPTURE_THE_FLAG) == CAPTURE_THE_FLAG


def room_has_outposts(room):
    """Whether the Outposts rule applies. A host from before 'outposts' takes it on every original map with flags."""
    if 'outposts' in room:
        return room['outposts'] in ('on', 'off')
    definition = BY_ID.get(room.get('map'))
    return room_has_flags(room) and definition is not None and definition.native


def lobby_rule_snapshot(room, caps, *, defaults=False):
    """Return the v1 fields this room can accept, with confirmed or default values."""
    preset = {'version': 1}
    if type(room.get('weatherDefault')) is bool:
        preset['weather'] = None if defaults else room.get('weather')
    if room.get('boundaryOverridesEnabled') is True and room_has_flags(room):
        preset['boundary'] = None if defaults else room.get('boundary')
    if caps.get('matchRulesEnabled') is True:
        rules = {'botCount'}
        if room_has_flags(room):
            rules.add('flagIndicators')
        if room_has_outposts(room):
            rules.add('retailCapturePoint')
        if caps.get('fallDamageEnabled') is True:
            rules.add('fallDamage')
        settings = DEFAULT_LOBBY_RULES if defaults else {**DEFAULT_LOBBY_RULES, **room.get('rules', {})}
        preset['rules'] = {key: settings[key] for key in sorted(rules)}
    if caps.get('matchLimitsEnabled') is True:
        limits = MODE_LIMITS.get(room.get('matchMode'), DEFAULT_MATCH_LIMITS)
        preset['matchLimits'] = limits if defaults else room.get('matchLimits', limits)
    if caps.get('teamBalanceLimitEnabled') is True and type(room.get('teamBalanceLimit')) is int:
        preset['teamBalanceLimit'] = 1 if defaults else room['teamBalanceLimit']
    if caps.get('waitForAllPlayersEnabled') is True and type(room.get('waitForAllPlayers')) is bool:
        preset['waitForAllPlayers'] = False if defaults else room['waitForAllPlayers']
    speed_caps = lobby_speed_caps(room, caps)
    if speed_caps is not None:
        preset['speedCaps'] = dict(DEFAULT_SPEED_CAPS) if defaults else speed_caps
    settings, choices = lobby_gameplay(room, caps)
    if settings:
        preset['gameplay'] = {} if defaults else choices
    return preset


def lobby_values(room, caps):
    """{name: value} of every setting this room takes from its leader, named as in boundary_controls.saved_choices.

    The next lobby, map or mode gets the player's choices back by this list, so a new control needs its setting here."""
    snapshot = lobby_rule_snapshot(room, caps)
    values = {**snapshot.pop('rules', {}), **snapshot}
    del values['version']
    choices = values.pop('gameplay', {})
    # FIX(lobby-choices-kept) #826: the host echoes hidden settings even when they cannot affect this match.
    # Depends on: the same offered conditions as GameplayDialog. Keep the full list for saves.
    for row in gameplay_rows(caps, room):
        values['gameplay.' + row['key']] = choices.get(row['key'], row['default'])
    if caps.get('spectateEnabled') is True and type(room.get('allowSpectators')) is bool:
        values['allowSpectators'] = room['allowSpectators']
    if room.get('blueSide') in ('A', 'B'):
        values['blueSide'] = room['blueSide']
    if (stations := lobby_station_vehicles(room)) is not None:
        values['stationVehicles'] = stations
    return values


def log_choice(event, name, value):
    """One line in launcher.log: LOBBY_SETTING|<event>|<setting>|<value>. Only names and values, never the server's words."""
    print(f'LOBBY_SETTING|{event}|{json.dumps(name)[1:-1]}|{json.dumps(value, sort_keys=True)}', flush=True)


def lobby_setup_leader(room):
    return (room is not None and room.get('phase') == 'setup'
            and any(player.get('id') == room.get('playerId') and player.get('leader') is True
                    for player in room.get('players', ())))


def normalize_lobby_code(value):
    value = re.sub(r'^lobby\s+code\s*:\s*', '', value.strip(), flags=re.IGNORECASE)
    if '://' in value:
        try:
            invite = urlsplit(value)
            codes = parse_qs(invite.query, max_num_fields=20).get('code')
        except ValueError:
            return None
        segments = invite.path.strip('/').split('/')
        if invite.scheme.lower() == 't3' and invite.netloc.lower() == 'join' and len(segments) == 1:
            value = segments[0]
        elif invite.scheme.lower() in ('http', 'https') and invite.hostname:
            if codes and len(codes) == 1:
                value = codes[0]
            elif len(segments) >= 2 and segments[-2].lower() == 'join':
                value = segments[-1]
            else:
                return None
        else:
            return None
    value = value.upper()
    return value if re.fullmatch(r'[A-Z2-9]{6}', value) else None


LOBBY_LOCK_RULES_ENABLED = 'lobbyLockRulesEnabled'
ROOT = Path(__file__).resolve().parent
CLIENT_PACKAGE = ROOT if (ROOT / 'connection-policy.json').is_file() else ROOT / 'dynamic-client-development'
APP_TITLE = 'Tribes 3 Mod Community Edition: Phoenix Rising'
NOTICE_MS = 10000
TEAM_NAMES = {'blue': 'Children of The Phoenix', 'red': 'Diamond Sword'}
SWITCH_TEAM_NOTE = 'You start again on the other team. A flag you carry is dropped.'


# FIX(team-names-everywhere) #1133: a player never reads Blue or Red for a team; the values sent stay blue and red.
# Depends on: every text that names a team using this or TEAM_NAMES, and the Join match list keeping the order
# Auto Balance, blue, red, because the choice is read by position.
def team_name(team):
    """The short name, as on the lobby's buttons."""
    return {'blue': 'Phoenix', 'red': 'Diamond Sword'}[team]


def score_line(scores):
    return f"{team_name('blue')} {scores['blue']} – {scores['red']} {team_name('red')}"


BG, PANEL, TEXT, MUTED, ACCENT = '#0a111b', '#132335', '#eff7ff', '#9fb3c6', '#4be4c1'
# The approved credits statement (#273); the same text opens CREDITS.md (tools/credits_statement.md).
CREDITS_STATEMENT = (
    'Phoenix Rising is a free, non-commercial community project made by players. It is not affiliated with or '
    'endorsed by Hi-Rez Studios, Dynamix or any other rights holder, and nothing in it is sold.',
    'The community maps listed below were made by Tribes and Tribes 2 players and shared freely with the '
    'community, most of them as freeware map packs. We have converted them so they can still be played, and each '
    "one keeps its original author's credit as the original files give it. Maps from the retail games are "
    'credited to their studio in the game itself and are not listed here.',
    'Are you one of these authors? If your credit is wrong or missing, or you would like your map taken out, '
    'tell us through the map credit form and we will fix it. Maps whose author we could not find are marked '
    '"Author unknown, contact us to claim credit."',
)
CREDITS_URL = 'https://github.com/Tribes3-Modded/T3FrontEndClient/blob/test/CREDITS.md'
MAP_CREDIT_FORM_URL = 'https://github.com/Tribes3-Modded/T3FrontEndClient/issues/new?template=map-credit.yml'
RETAIL_MAP_STUDIOS = (
    ('Starsiege: Tribes and Tribes 2', 'Dynamix'),
    ('Tribes: Vengeance', 'Irrational Games'),
    ('Tribes: Ascend', 'Hi-Rez Studios'),
    ('TRIBES 3: Rivals', 'Prophecy Games'),
)


def map_credit_directory(archive, catalog, caps):
    """Use the bundled archive and the host's validated map credits."""
    try:
        lines = archive.read_text(encoding='utf-8').splitlines()
    except (OSError, UnicodeError):
        lines = ()
    rows = []
    game = None
    for line in lines:
        if line.startswith('## '):
            heading = re.fullmatch(r'## (.+) community maps \(\d+\)', line)
            game = heading[1] if heading else None
        if not game or not line.startswith('| ') or not line.endswith(' |'):
            continue
        cells = [cell.strip().replace(r'\|', '|') for cell in re.split(r'(?<!\\)\|', line[1:-1])]
        if len(cells) == 3 and cells[0] != 'Map':
            name, author, pack = cells
            rows.append((name, author, f'{game} · {pack}'))

    summaries = map_details.summaries(caps) if map_details is not None else {}
    for item in catalog:
        credit = summaries.get(item['id'].casefold(), {})
        if 'credit' in credit:
            author = credit.get('author') or credit['credit']
            if credit['kind'] == 'studio' and author == 'Hi-Rez Studios (Tribes: Vengeance)':
                author = 'Irrational Games (Tribes: Vengeance)'
            rows.append((item['label'], author, 'Current server'))
    return rows


SCOREBOARD_COLUMNS = (
    ('name', 'Player', 165),
    ('team', 'Team', 110),
    ('kills', 'Kills', 55),
    ('deaths', 'Deaths', 60),
    ('assists', 'Assists', 61),
    ('captures', 'Caps', 55),
    ('returns', 'Returns', 66),
    ('flagGrabs', 'Grabs', 58),
    ('flagHeldSeconds', 'Flag time', 78),
)

SKIN_NAMES = {'phoenix': 'Phoenix Rising', 'blood-eagle': 'Blood Eagle',
              'diamond-sword': 'Diamond Sword', 'blood-eagle-2': 'Blood Eagle 2'}
BASE_COLORS = (BG, PANEL, MUTED, ACCENT, '#0d1927', '#20374a', '#263e52', '#0b1a29',
               '#31566c', '#192c3d', '#a9c1d4', '#182c3d', '#6ff0d4', '#237939', '#19632d')
SKIN_COLORS = {
    'phoenix': {},
    'blood-eagle': dict(zip(BASE_COLORS, (
        '#181115', '#291a20', '#d4b5ab', '#ffb46f', '#23161b', '#42282e', '#513039', '#21151a',
        '#773b3b', '#342228', '#d9bab2', '#35232b', '#ffd49c', '#993b29', '#7d2c21',
    ))),
    'diamond-sword': dict(zip(BASE_COLORS, (
        '#08131f', '#102a40', '#aec8dd', '#85ddff', '#101d2c', '#1c3c57', '#234966', '#0c2031',
        '#2d597a', '#17334b', '#bed5e6', '#192e44', '#abebff', '#215887', '#19496f',
    ))),
}
SKIN_COLORS['blood-eagle-2'] = SKIN_COLORS['blood-eagle']
FULLSCREEN_PHOENIX_COLORS = dict(zip(BASE_COLORS, (
    '#0c1118', '#151d27', '#b2c1cf', '#ffb45c', '#111923', '#202d3b', '#293949', '#0f161f',
    '#385773', '#19232e', '#95a8bb', '#182331', '#ffcd8d', '#864329', '#693320',
)))
SKIN_COLOR_OPTIONS = ('background', 'foreground', 'activebackground', 'activeforeground',
                      'disabledforeground', 'readonlybackground', 'insertbackground',
                      'selectbackground', 'selectforeground', 'selectcolor', 'highlightbackground',
                      'highlightcolor')


def art_bytes(name):
    # The signed updater embeds the artwork in small allowlisted modules beside this one (#345):
    # startup_paths.LAUNCHER_ART, startup_timing.LAUNCHER_ICON_DEFLATE and player_profile.STARTER_SKIN_ART.
    # Kept out of this file, so a launcher change downloads only the launcher, well under the 1 MiB file limit.
    import startup_paths
    import startup_timing

    icon = getattr(startup_timing, 'LAUNCHER_ICON_DEFLATE', b'')
    if name == "phoenix.ico" and icon:
        return zlib.decompress(base64.b85decode(icon))
    embedded = getattr(startup_paths, 'LAUNCHER_ART', {}).get(name)
    if embedded is not None:
        return base64.b85decode(embedded)
    import player_profile

    embedded = getattr(player_profile, 'STARTER_SKIN_ART', {}).get(name)
    if embedded is not None:
        return base64.b85decode(embedded)
    return (ROOT / 'branding' / name).read_bytes()


def art_photo(root, name):
    return tk.PhotoImage(master=root, data=art_bytes(name), format='png')


def set_phoenix_icon(root, icon):
    root.iconphoto(True, icon)
    if sys.platform == 'win32':
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'phoenix.ico'
            path.write_bytes(art_bytes('phoenix.ico'))
            root.iconbitmap(str(path))


def saved_skin(path):
    try:
        with path.open('rb') as stream:
            value = json.loads(stream.read(129))
        if isinstance(value, str) and value in SKIN_NAMES:
            return value
    except (OSError, ValueError, RecursionError):
        pass
    return 'phoenix'


def maximize_window(root):
    if root.state() == 'withdrawn':
        return
    window_system = root.tk.call('tk', 'windowingsystem')
    if window_system == 'win32':
        root.state('zoomed')
    elif window_system == 'x11':
        root.attributes('-zoomed', True)


# The Starter window remembers its size, position and maximized state between sessions (#248, #142).
WINDOW_SETTINGS_FILE = 'starter-window.json'
DEFAULT_WINDOW_SIZE = (1030, 800)
MINIMUM_WINDOW_SIZE = (850, 570)
_GEOMETRY = re.compile(r'^(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$')  # Tk reports x and y as +N or +-N


def parse_geometry(text):
    """(width, height, x, y) from a Tk geometry string such as '1030x800+12+-4', or None."""
    match = _GEOMETRY.match(str(text).strip())
    if match is None:
        return None
    return tuple(int(part) for part in match.groups())


def parse_window_settings(value):
    """The saved window as {'width', 'height', 'x', 'y', 'maximized'}, or None when it is missing or invalid."""
    if not isinstance(value, dict) or value.get('format') != 1:
        return None
    numbers = [value.get(key) for key in ('width', 'height', 'x', 'y')]
    if any(type(number) is not int for number in numbers) or type(value.get('maximized')) is not bool:
        return None
    width, height, x, y = numbers
    if not (1 <= width <= 32000 and 1 <= height <= 32000 and abs(x) <= 64000 and abs(y) <= 64000):
        return None
    return {'width': width, 'height': height, 'x': x, 'y': y, 'maximized': value['maximized']}


def window_placement(saved, screens, *, default=DEFAULT_WINDOW_SIZE, minimum=MINIMUM_WINDOW_SIZE):
    """Where to open the Starter: (width, height, x, y), or None to keep the first-launch default.

    `screens` lists each monitor's usable area as ((x, y, width, height), is_primary). A window on no screen
    opens at the default size centered on the primary screen; one partly off its screen is moved fully on."""
    if saved is None or not screens:
        return None
    width, height = max(saved['width'], minimum[0]), max(saved['height'], minimum[1])
    x, y = saved['x'], saved['y']

    def overlap(area):
        sx, sy, sw, sh = area
        return max(0, min(x + width, sx + sw) - max(x, sx)) * max(0, min(y + height, sy + sh) - max(y, sy))
    area, _primary = max(screens, key=lambda screen: overlap(screen[0]))
    if overlap(area) == 0:
        area = next((screen for screen, primary in screens if primary), screens[0][0])
        width, height = default
        x, y = area[0] + (area[2] - width) // 2, area[1] + (area[3] - height) // 2
    sx, sy, sw, sh = area
    # Fit the screen, but never below the declared minimum; then pull the window fully onto it.
    width, height = max(min(width, sw), minimum[0]), max(min(height, sh), minimum[1])
    x = max(sx, min(x, sx + sw - width))
    y = max(sy, min(y, sy + sh - height))
    return width, height, x, y


def read_window_settings(path):
    try:
        return parse_window_settings(json.loads(Path(path).read_text(encoding='utf-8')))
    except (OSError, ValueError):
        return None


def write_window_settings(path, geometry, maximized):
    """Save the last normal (not maximized) geometry and whether the window was maximized."""
    if geometry is None:
        return
    width, height, x, y = geometry
    value = {'format': 1, 'width': width, 'height': height, 'x': x, 'y': y, 'maximized': bool(maximized)}
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        save_json(Path(path), value)
    except OSError as exc:
        logging.getLogger(__name__).info('Could not save the Starter window position: %s', exc)


def window_maximized(root):
    try:
        if root.tk.call('tk', 'windowingsystem') == 'x11':
            return bool(root.attributes('-zoomed'))
        return root.state() == 'zoomed'
    except tk.TclError:
        return False


def monitor_work_areas(root):
    """Each monitor's usable area (without the taskbar) as ((x, y, width, height), is_primary)."""
    if sys.platform == 'win32':
        try:
            import ctypes as C
            from ctypes import wintypes as W

            class MonitorInfo(C.Structure):
                _fields_ = [('cbSize', W.DWORD), ('rcMonitor', W.RECT), ('rcWork', W.RECT), ('dwFlags', W.DWORD)]
            user32 = C.windll.user32
            user32.GetMonitorInfoW.argtypes = [W.HMONITOR, C.POINTER(MonitorInfo)]
            areas = []

            def found(monitor, _dc, _rect, _data):
                info = MonitorInfo()
                info.cbSize = C.sizeof(MonitorInfo)
                if user32.GetMonitorInfoW(monitor, C.byref(info)):
                    work = info.rcWork
                    areas.append(((work.left, work.top, work.right - work.left, work.bottom - work.top),
                                  bool(info.dwFlags & 1)))  # MONITORINFOF_PRIMARY
                return True
            callback = C.WINFUNCTYPE(W.BOOL, W.HMONITOR, W.HDC, C.POINTER(W.RECT), W.LPARAM)(found)
            user32.EnumDisplayMonitors(None, None, callback, 0)
            if areas:
                return areas
        except (AttributeError, OSError):
            pass
    # Tk reports one screen; on X11 it spans every monitor of the display.
    return [((0, 0, root.winfo_screenwidth(), root.winfo_screenheight()), True)]


def uses_wslg_display(root):
    if sys.platform != 'linux' or root.tk.call('tk', 'windowingsystem') != 'x11':
        return False
    display = re.fullmatch(r'(?:unix)?:([0-9]+)(?:\.[0-9]+)?', root.winfo_screen())
    if display is None:
        return False
    socket = 'X' + display.group(1)
    try:
        return (Path('/tmp/.X11-unix') / socket).samefile(Path('/mnt/wslg/.X11-unix') / socket)
    except OSError:
        return False


def finish_wslg_window_placement(root, placement, maximized, schedule):
    # WSLg's Xwayland placement can subtract the 32 px shadow for a requested move (microsoft/wslg#1526).
    # Verify the displacement first so corrected WSLg versions and window-manager moves are left alone.
    width, height, x, y = placement
    if parse_geometry(root.geometry()) == (width, height, x - 32, y - 32):
        root.geometry(f'+{x + 32}+{y + 32}')
        if maximized:
            # Xwayland must apply the move before it records the normal bounds for maximize.
            schedule(250, maximize_window, root)
    elif maximized:
        maximize_window(root)


def place_starter_window(root, settings_path, schedule):
    """Open where the player left the Starter last time, or at the first-launch default."""
    root.minsize(*MINIMUM_WINDOW_SIZE)
    saved = read_window_settings(settings_path)
    placement = window_placement(saved, monitor_work_areas(root)) if saved is not None else None
    if placement is None:
        root.geometry('{}x{}'.format(*DEFAULT_WINDOW_SIZE))
        root._starter_normal_geometry = None
        maximize_window(root)
    else:
        root.geometry('{}x{}+{}+{}'.format(*placement))
        root._starter_normal_geometry = placement
        if uses_wslg_display(root):
            # Let the Xwayland window manager acknowledge the initial move before measuring it or maximizing.
            schedule(250, finish_wslg_window_placement, root, placement, saved['maximized'], schedule)
        elif saved['maximized']:
            maximize_window(root)  # un-maximizing returns to the saved normal size and place


def track_starter_window(root):
    """Keep the last normal (not maximized) geometry, so a maximized window is saved with the size it
    restores to. Re-attached for each Desktop: before Python 3.13, unbind(sequence, funcid) elsewhere (the
    backdrop's close) removed every <Configure> binding on the root."""
    binding = getattr(root, '_starter_geometry_binding', None)
    if binding is not None and binding in root.bind('<Configure>'):
        return

    def remember(event):
        if event.widget is root and root.state() == 'normal' and not window_maximized(root):
            geometry = parse_geometry(root.geometry())
            if geometry is not None and geometry[0] > 1 and geometry[1] > 1:
                root._starter_normal_geometry = geometry
    root._starter_geometry_binding = root.bind('<Configure>', remember, add='+')


def save_starter_window(root, settings_path):
    if getattr(root, '_starter_window_initialized', False):
        maximized = window_maximized(root)
        if not maximized and root.state() == 'normal':
            current = parse_geometry(root.geometry())
            if current is not None and current[0] > 1 and current[1] > 1:
                root._starter_normal_geometry = current
        write_window_settings(settings_path, getattr(root, '_starter_normal_geometry', None), maximized)


class PhoenixBackdrop:
    """Paint matching portions of one cover-scaled image into Tk's opaque frames."""
    def __init__(self, root, *, enabled=True):
        self.root = root
        self.enabled = enabled
        self.layers = {}
        self.regions = {}
        self.rows = []
        self.size = None
        self.pending = None
        self.closed = False
        self.bindings = {}
        if not enabled:
            return
        self.set_skin('phoenix')
        self.attach(root)
        self.bindings = {
            '<Configure>': root.bind('<Configure>', self.changed, add='+'),
            '<Map>': root.bind('<Map>', self.changed, add='+'),
            '<Destroy>': root.bind('<Destroy>', self.destroyed, add='+'),
        }

    def set_skin(self, skin):
        if not self.enabled:
            return
        image = art_photo(self.root, skin + '-world.png')
        width = image.width()
        rgb = self.root.tk.call(str(image), 'data', '-format', 'ppm').split(b'\n', 3)[3]
        packed = bytearray(width * image.height() * 4)
        for channel in range(3):
            packed[channel::4] = rgb[channel::3]
        pixels = array('I')
        pixels.frombytes(packed)
        self.source = [pixels[i:i+width] for i in range(0, len(pixels), width)]
        self.align_right = skin != 'phoenix'
        self.size = None
        self.schedule()

    def schedule(self):
        if self.pending is None:
            self.pending = self.root.after_idle(self.paint)

    def attach(self, frame, tint=0):
        if not self.enabled:
            return
        image = tk.Label(frame, bd=0, highlightthickness=0, anchor='nw', takefocus=False, bg=BG)
        image.place(x=0, y=0, relwidth=1, relheight=1, bordermode='outside')
        image.lower()
        self.layers[frame] = (image, tint, None)

    def logo(self, label, emblem):
        if self.enabled:
            self.layers[label] = (label, .80, emblem)

    def canvas(self, widget, item):
        if self.enabled:
            self.layers[widget] = (widget, 0, item)

    def changed(self, event):
        if self.closed:
            return
        widget = event.widget
        # Public CTF and Armor are supplied by the Direct client after Desktop starts.
        if isinstance(widget, tk.Frame) and widget.master is self.root and widget not in self.layers:
            self.attach(widget, .60)
        if widget in self.layers:
            self.schedule()

    def scale(self, width, height):
        sw, sh = len(self.source[0]), len(self.source)
        scale = max(width / sw, height / sh)
        top = (sh - height / scale) / 2
        left = max(0, sw - width / scale) if self.align_right else 0
        columns = [min(sw-1, int(left + (x+.5)/scale)) for x in range(width)]
        select = itemgetter(*columns)
        self.rows = []
        last_y = -1
        for y in range(height):
            source_y = min(sh-1, int(top + (y+.5)/scale))
            if source_y != last_y:
                rgba = array('I', select(self.source[source_y])).tobytes()
                row = bytearray(width * 3)
                for channel in range(3):
                    row[channel::3] = rgba[channel::4]
                last_y = source_y
            # Fade the foot of the image to keep the lobby status legible.
            shade = max(0, (y / height - .57) / .43) * .58
            self.rows.append(row.translate(self.table(shade)) if shade else row)

    @staticmethod
    def table(shade):
        return bytes(round(v * (1 - shade) + 16 * shade) for v in range(256))

    def paint(self):
        self.pending = None
        width, height = self.root.winfo_width(), self.root.winfo_height()
        if width < 2 or height < 2 or not self.root.winfo_viewable():
            return
        if self.size != (width, height):
            self.scale(width, height)
            self.size = (width, height)
            self.regions.clear()
        rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
        for widget, (target, tint, overlay) in self.layers.items():
            if not widget.winfo_viewable():
                continue
            x, y = widget.winfo_rootx() - rx, widget.winfo_rooty() - ry
            w, h = widget.winfo_width(), widget.winfo_height()
            if self.regions.get(widget) == (x,y,w,h):
                continue
            if x < 0 or y < 0 or x+w > width or y+h > height:
                continue
            raw = b''.join(row[3*x:3*(x+w)] for row in self.rows[y:y+h])
            if tint:
                raw = raw.translate(self.table(tint))
            photo = tk.PhotoImage(master=self.root, data=f'P6\n{w} {h}\n255\n'.encode() + raw, format='ppm')
            if isinstance(target, tk.Canvas):
                target.itemconfigure(overlay, image=photo)
            else:
                if overlay is not None:
                    left, top = (w - overlay.width()) // 2, (h - overlay.height()) // 2
                    self.root.tk.call(str(photo), 'copy', str(overlay),
                                      '-from', max(0, -left), max(0, -top),
                                      min(overlay.width(), w - left), min(overlay.height(), h - top),
                                      '-to', max(0, left), max(0, top), '-compositingrule', 'overlay')
                target.configure(image=photo)
            target._phoenix_photo = photo
            self.regions[widget] = (x,y,w,h)

    def destroyed(self, event):
        if event.widget is self.root:
            self.close()
        else:
            self.layers.pop(event.widget, None)
            self.regions.pop(event.widget, None)

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.pending is not None:
            self.root.after_cancel(self.pending)
            self.pending = None
        for event, binding in self.bindings.items():
            self.root.unbind(event, binding)
        self.bindings.clear()
        self.layers.clear()
        self.regions.clear()
        self.rows.clear()
        self.source = []


def starter_version(package=ROOT):
    # A versioned release names itself by its release (T3BackEndServer#190): test releases are the dev
    # pre-releases on GitHub, so players see which environment this Starter belongs to.
    try:
        from code_sets import running_release
        release = running_release(package)
    except ImportError:
        release = None
    if release is not None:  # short enough for the sidebar (#170): about 29 characters show
        if release['channel'] == 'test':
            return f'Dev build {release["version"]}'
        return f'Release {release["version"]}'
    try:
        manifest = json.loads((package / 'package-manifest.json').read_bytes())
        if isinstance(manifest, dict):
            revision = manifest.get('starter_update_revision')
            if type(revision) is int and revision > 0:
                return f'Build r{revision}'
            release = manifest.get('release_id')
            if isinstance(release, str) and release.strip():
                return f'Build {release}'
    except (OSError, ValueError):
        pass
    return 'Base build'


def lobby_waiting_for_map(room):
    return (room is not None and room.get('phase') == 'setup'
            and room.get('map', '') is None and room.get('availableMaps') == [])


def match_start_wait_message(room):
    if lobby_waiting_for_map(room):
        return 'Waiting for a map that supports this match mode.'
    preparation = (room or {}).get('preparation')
    if isinstance(preparation, dict) and preparation.get('status') == 'stopping':
        return 'The previous server preparation is closing. Wait for cleanup before starting.'
    return None


def room_mode_switch_available(room, caps, selectable):
    """In a lobby, offer the mode selector only when the host accepts the 'mode' action and has another mode."""
    if not room or caps.get('roomModeChange') != 1:
        return False
    current = MATCH_MODE_LABELS.get(room.get('matchMode', CAPTURE_THE_FLAG))
    return any(label != current for label in selectable)


def match_phase_text(room):
    if room is None:
        return 'Create a lobby or enter a code.'
    restart = room.get('restart')
    if isinstance(restart, dict):
        stage = restart.get('stage')
        if stage == 'countdown':
            return f"Restarting in {restart['seconds']}s · {restart['reason']}"
        if stage in ('draining', 'starting'):
            return f"Match restarting · {restart['reason']}"
        if stage == 'failed':
            return f"Restart failed · {restart['error']}"
    result = match_result_for(room)
    match = room.get('match')
    if result and isinstance(match, dict) and match.get('id') == result['matchId']:
        scores = result['scores']
        return f'Final score   {score_line(scores)}'
    text = 'Match: ' + room['phase']
    # FIX(lobby-finished-match-error) #1095, T3BackEndServer#1600: after automatic cleanup, the
    # most recent failure takes precedence over an older score. Keep preparation progress too.
    # Depends on: lobby_controller._sync keeping player-safe text until the next start.
    error = room.get('error')
    if room['phase'] in (*FINISHED_MATCH_PHASES, 'setup') and not lobby_waiting_for_map(room):
        if isinstance(error, str) and error.strip():
            text += ' — ' + error.strip()
        elif room['phase'] == 'setup' and match is None and result:
            scores = result['scores']
            text += f' — Last score   {score_line(scores)}'
    if room['phase']=='setup':
        start_wait = match_start_wait_message(room)
        if start_wait:
            return f'{text} — {start_wait}'
        preparation=room.get('preparation')
        if isinstance(preparation,dict):
            label={'waiting':'Waiting for a server slot…','preparing':'Preparing the selected map…',
                   'ready':'Server ready. Choose teams, then start.',
                   'failed':'Server preparation failed; Start match can retry.'}.get(preparation.get('status'))
            if label:text+=' — '+(preparation.get('progress') or label)
    if room['phase'] in ('starting', 'ready'):
        match = room.get('match')
        progress = match.get('progress') if isinstance(match, dict) else None
        if isinstance(progress, str) and progress.strip():
            text += ' — ' + progress.strip()
    return text


def leads_lobby(room):
    return any(player['id'] == room.get('playerId') and player.get('leader') for player in room.get('players') or ())


def owned_lobby_match(room):
    if room is None or room['phase'] == 'quarantined':
        return None
    match = room.get('match')
    player_id = room['playerId']
    if (isinstance(match, dict) and match.get('id')
            and any(player['id'] == player_id and player['leader'] for player in room['players'])):
        return room['code'], player_id, match['id']
    return None


def match_result_for(state):
    try:
        return validated_match_result((state or {}).get('lastResult'))
    except ValueError:
        return None


@dataclass
class LobbyStart:
    lobby: CommunityClient
    seat: tuple | None
    request_id: str = field(default_factory=lambda: secrets.token_hex(16))
    cancelled: threading.Event = field(default_factory=threading.Event)
    waiting: bool = True
    cancelling: bool = False
    started_at: float = field(default_factory=time.monotonic)
    sent: threading.Event = field(default_factory=threading.Event)

    def request_match(self):
        return self.lobby.request_match_start(self.request_id, self.seat, on_sent=self.sent.set)

    def caption(self):
        if self.cancelled.is_set():
            return 'Cancelling match start…' if self.cancelling else 'Start unconfirmed. Select Cancel to clear.'
        stage = 'Server is checking the map and players' if self.sent.is_set() else 'Sending start request'
        elapsed = max(0, int(time.monotonic() - self.started_at))
        return f'Match: starting — {stage} ({elapsed}s elapsed)'


# Monochrome action marks, drawn in the label colour. Use the same pixels
# under Windows and Proton without relying on an installed symbol font.
ACTION_MARKS = {
    'play':   (2, 14, 62, 254, 1022, 4094, 1022, 254, 62, 14, 2),
    'stop':   (0,) + (2046,) * 9 + (0,),
    'copy':   (255, 129, 129, 4089, 2057, 2057, 2057, 2063, 2056, 2056, 4088),
    'rules':  (8, 4095, 8, 0, 256, 4095, 256, 0, 16, 4095, 16),
    'add':    (0, 96, 96, 96, 2046, 2046, 96, 96, 96, 0, 0),
    'exit':   (63, 1, 257, 513, 1025, 4089, 1025, 513, 257, 1, 63),
}


def glass_surface(widget, width, height, gold, state, icon, label_width):
    """Draw a glass face at the actual button size. Tk keeps its native text and hit testing."""
    if gold:
        top, middle, bottom, rim = (255, 218, 153), (250, 164, 61), (211, 105, 21), (255, 201, 107)
    else:
        top, middle, bottom, rim = (68, 92, 117), (37, 52, 70), (18, 30, 45), (95, 123, 149)
    if state == 'pressed':
        top, bottom = bottom, top
    lift = 18 if state == 'hover' else 0

    def tint(color, amount=0):
        return bytes(max(0, min(255, c+amount+lift)) for c in color)

    face = bytearray()
    for y in range(height):
        t = y / max(1, height-1)
        a, b = (top, middle) if t < .5 else (middle, bottom)
        mix = t*2 if t < .5 else t*2-1
        color = tuple(round(start + (end-start)*mix) for start, end in zip(a, b))
        # Highlight the top bevel and feather the reflection towards the centre.
        shine = 18 if y == 1 else 6 if t < .42 else -5 if t < .49 else 0
        line = bytearray(tint(color, shine) * width)
        cut = max(0, 6 - min(y, height-1-y))
        if y in (0, height-1):
            line[:] = tint(rim, 22 if y == 0 else -25)*width
        else:
            edge = tint(rim, -10 if y > height//2 else 0)
            line[cut*3:cut*3+3] = edge
            right = (width-cut-1)*3
            line[right:right+3] = edge
        if cut:
            line[:cut*3] = line[-cut*3:] = bytes((15, 22, 31))*cut
        face.extend(line)
    if icon:
        rows = ACTION_MARKS[icon]
        ink = bytes((44, 26, 8) if gold else (224, 239, 255))
        left = (width-label_width)//2 - 19
        if left > 3:
            for y, mask in enumerate(rows):
                for x in range(12):
                    if mask & (1 << x):
                        offset = ((y + (height-len(rows))//2)*width + left+x)*3
                        face[offset:offset+3] = ink
    return tk.PhotoImage(master=widget, data=f'P6\n{width} {height}\n255\n'.encode()+face, format='ppm')


class PhoenixButton(tk.Button):
    """Keep real Tk buttons for focus, shortcuts, accessibility and disabled actions."""

    def __init__(self, parent, text, command, primary, anchor, icon):
        self.surface = FULLSCREEN_PHOENIX_COLORS[ACCENT if primary else '#263e52']
        self.icon = icon
        self.inside = self.pressed = False
        self.inset = [26 if icon else 14, 7]
        self.last_face = None
        ink = '#19150f' if primary else TEXT
        super().__init__(parent, text=text, command=command, bg=self.surface, fg=ink,
                         activebackground='#101821', activeforeground=ink, disabledforeground='#96a7b7',
                         highlightbackground='#101821', highlightcolor='#ffe1a6', highlightthickness=1,
                         relief='flat', bd=0, padx=0, pady=0, cursor='hand2', compound='center',
                         anchor=anchor, font=('Segoe UI', 10, 'bold'))
        self.bind('<Configure>', self._paint, add='+')
        for event in ('<Enter>', '<Leave>', '<ButtonPress-1>', '<ButtonRelease-1>'):
            self.bind(event, self._pointer, add='+')
        self._measure()

    def _measure(self):
        font = self['font']
        self.label_width = max(int(self.tk.call('font', 'measure', font, part))
                               for part in str(self['text']).split('\n'))
        line = int(self.tk.call('font', 'metrics', font, '-linespace'))
        # Buttons with a compound image use pixel sizes. Avoid feeding a stretched
        # button's width back into its parent when a grid shrinks again.
        self.natural = (max(18, self.label_width+2*self.inset[0]),
                        line*(str(self['text']).count('\n')+1)+2*self.inset[1]+4)
        self.last_face = None
        self._paint()

    def _pointer(self, event):
        if event.type in (tk.EventType.Enter, tk.EventType.Leave):
            self.inside = event.type == tk.EventType.Enter
        else:
            self.pressed = event.type == tk.EventType.ButtonPress
        self._paint()

    def _paint(self, _event=None):
        disabled = str(self['state']) == 'disabled'
        state = ('disabled' if disabled else 'pressed' if self.pressed and self.inside
                 else 'hover' if self.inside else 'normal')
        width, height = self.winfo_width()-2, self.winfo_height()-2
        if width < 16 or height < 14:
            width, height = self.natural
        key = (width, height, self.surface, state, self.label_width)
        if self.last_face == key:
            return
        self.last_face = key
        if disabled:
            # Windows stipples disabled image buttons, including their labels.
            super().configure(image='', width=0, height=0, padx=self.inset[0], pady=self.inset[1]+1,
                              background='#19232e', cursor='arrow')
            return
        self.face = glass_surface(self, width, height, self.surface == FULLSCREEN_PHOENIX_COLORS[ACCENT],
                                  state, self.icon, self.label_width)
        super().configure(image=self.face, width=self.natural[0], height=self.natural[1],
                          padx=0, pady=0, background='#101821', activebackground='#101821', cursor='hand2')

    def configure(self, cnf=None, **options):
        measure = any(key in options for key in ('font', 'padx', 'pady', 'textvariable'))
        if 'text' in options and str(options['text']) != str(self['text']):
            measure = True
        for i, key in enumerate(('padx', 'pady')):
            if key in options:
                self.inset[i] = int(options.pop(key))
        result = super().configure(cnf, **options)
        variable = options.get('textvariable')
        if isinstance(variable, tk.Variable):
            def changed(*_):
                self.after_idle(self._measure)
            token = variable.trace_add('write', changed)
            self.bind('<Destroy>', lambda _: variable.trace_remove('write', token), add='+')
        if measure:
            self._measure()
        elif 'state' in options:
            self._paint()
        return result

    config = configure


LOADING_MATCHES = 'Loading matches…'
LIST_REFRESH_MS = 3000  # the open Play list

# FIX(starter-window-look) #811
# Depends on: skin_widget_mapped recolouring these base colours for the chosen skin, and _phoenix_embedded on the root.
NOTE_COLOR, ERROR_COLOR = '#f6c78c', '#ff9393'


def themed_button(parent, text, command, primary=True):
    """A button in the Starter's look for a window that is built outside Desktop."""
    if getattr(parent._root(), '_phoenix_embedded', False):
        return PhoenixButton(parent, text, command, primary, 'center', None)
    return tk.Button(parent, text=text, command=command, bg=ACCENT if primary else '#263e52', fg=BG if primary else TEXT,
                     activebackground='#6ff0d4', relief='flat', padx=10, pady=7, font=('Segoe UI', 10, 'bold'))


def themed_label(parent, text='', size=10, *, bold=False, color=TEXT, **options):
    return tk.Label(parent, text=text, bg=parent['bg'], fg=color, justify='left', anchor='w',
                    font=('Segoe UI', size, 'bold' if bold else 'normal'), **options)


def themed_window(parent, title):
    """A window in the Starter's look, hidden until show_over places it."""
    window = tk.Toplevel(parent, bg=BG, padx=22, pady=18)
    window.withdraw()
    window.title(title)
    window.resizable(False, False)
    return window


def show_over(window, parent):
    """Show a themed_window in the middle of its parent, or of the screen while the parent is hidden."""
    owner = parent.winfo_toplevel()
    window.update_idletasks()
    width, height = window.winfo_reqwidth(), window.winfo_reqheight()
    if owner.winfo_viewable():
        window.transient(owner)
        x = owner.winfo_rootx() + (owner.winfo_width() - width) // 2
        y = owner.winfo_rooty() + (owner.winfo_height() - height) // 2
    else:  # Windows hides a window whose owner is hidden.
        x, y = (window.winfo_screenwidth() - width) // 2, (window.winfo_screenheight() - height) // 2
    window.geometry(f'+{max(0, x)}+{max(0, y)}')
    window.deiconify()
    window.lift()


def _prompt(parent, title, text, choices, *, closed, default=None, entry=False):
    """Ask in a themed window and wait. ``choices`` are (label, value), the main one first; closing it gives ``closed``."""
    window = themed_window(parent, title)
    result = closed
    themed_label(window, title, 16, bold=True).pack(anchor='w')
    themed_label(window, text, color=MUTED, wraplength=420).pack(anchor='w', pady=(5, 14))
    field = None
    if entry:
        field = tk.Entry(window, bg='#20374a', fg=TEXT, insertbackground=TEXT, relief='flat', font=('Segoe UI', 11), width=46)
        field.pack(fill='x', ipady=5, pady=(0, 14))

    def answer(value):
        nonlocal result
        result = field.get() if field is not None and value is not closed else value
        window.destroy()

    row = tk.Frame(window, bg=BG)
    row.pack(fill='x')
    buttons = {}
    for index, (label, value) in enumerate(choices):
        button = buttons[label] = themed_button(row, label, lambda value=value: answer(value), index == 0)
        button.pack(side='right', padx=(12, 0) if index == 0 else 0)
        button.bind('<Return>', lambda _event, value=value: answer(value))
    window.protocol('WM_DELETE_WINDOW', lambda: answer(closed))
    window.bind('<Escape>', lambda _event: answer(closed))
    show_over(window, parent)
    window.wait_visibility()
    try:
        window.grab_set()
    except tk.TclError:
        pass  # Another window, such as the game, holds the input. The question still works without it.
    if field is not None:
        field.bind('<Return>', lambda _event: answer(True))
        field.focus_set()
    else:
        buttons[default or choices[0][0]].focus_set()
    window.wait_window()
    return result


def ask_yes_no(title, text, *, parent, default='yes'):
    return _prompt(parent, title, text, (('Yes', True), ('No', False)), closed=False, default=default.title())


def ask_text(title, text, *, parent):
    """The typed text, or None when the player cancels."""
    return _prompt(parent, title, text, (('OK', True), ('Cancel', None)), closed=None, entry=True)


def show_message(title, text, *, parent):
    _prompt(parent, title, text, (('OK', None),), closed=None)


# FIX(channel-switch-reasons) #840
# Depends on: Settings and shortcuts checking the same lobby, game and foreground action state.
def _channel_switch_blocked(app, name, *, parent, notify, refused=False):
    if app.closing:
        return True
    if app.room is not None:
        reason = f'Leave your lobby before switching to {name}.'
    elif app.game_status not in ('idle', 'stopped', 'finished', 'failed'):
        reason = f'Close TRIBES 3 before switching to {name}.'
    elif app.controls_busy or refused:
        reason = f'Starter is busy. Wait for it to finish, then switch to {name}.'
    else:
        return False
    notify(reason)
    show_message('Release channel', reason, parent=parent)
    return True


class MenuArt(tk.Canvas):
    """Paint the bundled landscapes directly in the UI, with a shaded text area."""

    def __init__(self, parent, art, *, team=None, height=1):
        super().__init__(parent, width=1, height=height, bd=0, highlightthickness=0,
                         bg=FULLSCREEN_PHOENIX_COLORS[PANEL], takefocus=False)
        self.art = art
        self.team = team
        if team:
            dark, light = ((11, 23, 38), (80, 159, 230)) if team == 'blue' else ((26, 17, 26), (227, 105, 98))
            self.tones = [bytes(round(a+(b-a)*.57*v/255) for a,b in zip(dark,light)) for v in range(256)]
        self.title = self.detail = ''
        self.redraw = None
        self.bind('<Configure>', self.layout)
        self.bind('<Destroy>', self.cancel_draw)
        self.bind('<MouseWheel>', lambda e: parent.event_generate('<MouseWheel>', delta=e.delta))

    def cancel_draw(self, _event=None):
        if self.redraw:
            self.after_cancel(self.redraw)
            self.redraw = None

    def layout(self, _event=None):
        self.cancel_draw()
        self.redraw = self.after_idle(self.paint)

    def paint(self):
        self.redraw = None
        width, height = self.winfo_width(), self.winfo_height()
        if width < 2 or height < 2:
            return
        # Preserve aspect ratio and frame the flag or the warrior's helmet.
        source = self.art
        sw, sh = source.width(), source.height()
        scale = max(width / sw, height / sh)
        top = max(0, min(sh - height / scale, sh * (.30 if self.team else .22) - height / scale / 2))
        left = max(0, sw - width / scale) * (.86 if self.team == 'red' else .12)
        # Tk's integer zoom/subsample can be expensive at arbitrary window sizes.
        # Sample the artwork once per resize. Hot UI updates only change text.
        if not hasattr(source, 'pixels'):
            rgb = self.tk.call(str(source), 'data', '-format', 'ppm').split(b'\n', 3)[3]
            packed = bytearray(sw * sh * 4)
            for channel in range(3):
                packed[channel::4] = rgb[channel::3]
            pixels = array('I')
            pixels.frombytes(packed)
            source.pixels = [pixels[i:i+sw] for i in range(0, len(pixels), sw)]
        columns = itemgetter(*(min(sw-1, int(left+x/scale)) for x in range(width)))
        raw = bytearray()
        previous = -1
        for y in range(height):
            sy = min(sh-1, int(top + y/scale))
            if sy != previous:
                rgba = array('I', columns(source.pixels[sy])).tobytes()
                if self.team:
                    line = b''.join(self.tones[v] for v in rgba[1::4])
                else:
                    line = bytearray(width*3)
                    for channel in range(3):
                        line[channel::3] = rgba[channel::4]
                previous = sy
            raw.extend(line)
        if not self.team:
            # Quantize the fade so several columns share the same colour table.
            tables = {}
            for x in range(width):
                opacity = round(96 * (.08 + .78 * (x/width)**1.65)) / 96
                for channel, base in enumerate((14, 25, 38)):
                    key = (base, opacity)
                    if key not in tables:
                        tables[key] = bytes(round(base+(v-base)*opacity) for v in range(256))
                    offset = 3*x + channel
                    raw[offset::width*3] = raw[offset::width*3].translate(tables[key])
        self.photo = tk.PhotoImage(master=self, data=f'P6\n{width} {height}\n255\n'.encode()+raw, format='ppm')
        self.delete('scene')
        self.create_image(0, 0, image=self.photo, anchor='nw', tags='scene')
        self.tag_lower('scene')
        self.delete('caption')
        self.caption(self.title, self.detail)

    def caption(self, title, detail=''):
        if self.title == title and self.detail == detail and self.find_withtag('caption'):
            return
        self.title, self.detail = title, detail
        self.delete('caption')
        h = self.winfo_height()
        if self.team:
            if title:
                self.create_text(self.winfo_width()/2, h/2, text=title, fill=TEXT, tags='caption',
                                 font=('Segoe UI', 11, 'bold'))
            return
        self.create_rectangle(0, 0, 4, h, fill='#ffb45c', outline='', tags='caption')
        self.create_text(18, h*(.34 if detail else .5), text=title, fill=TEXT, anchor='w',
                         font=('Segoe UI', 17, 'bold'), tags='caption')
        if detail:
            self.create_text(19, h*.74, text=detail, fill='#dae6ef', anchor='w',
                             font=('Segoe UI', 10), tags='caption')


def roster_scroll(box, bar, first, last):
    bar.set(first, last)
    visible = float(first) > 0 or float(last) < 1
    if visible and not bar.winfo_manager():
        box.grid_configure(padx=(0, bar.winfo_reqwidth()))
        bar.place(in_=box, relx=1, relheight=1, anchor='nw')
    elif not visible and bar.winfo_manager():
        bar.place_forget()
        box.grid_configure(padx=0)


def team_banner(parent, name, team, color, emblem):
    surface = '#192f46' if team == 'blue' else '#38252e'
    banner = tk.Frame(parent, bg=surface)
    banner.grid(row=0, column=0, columnspan=2, sticky='ew')
    tk.Frame(banner, bg=color, width=3).pack(side='left', fill='y')
    title = tk.Label(banner, bg=surface, fg=color, text=name, font=('Segoe UI', 11, 'bold'),
                     image=emblem, compound='left', padx=10, pady=3, anchor='w')
    title.image = emblem
    title.pack(side='left')
    marks = tk.Canvas(banner, width=45, height=22, bg=surface, highlightthickness=0)
    marks.pack(side='right', padx=8)
    for x in (2, 13, 24):
        marks.create_polygon(x, 19, x+7, 3, x+13, 3, x+6, 19, fill=color if x == 24 else '#506073')
    return title


GAME_DEFAULT_READOUT = 'Game default (not set)'
UNSAVED_PROJECTILE_STATUS = 'Not saved yet. Press "Save weapon setting" to use it in your next match.'
MAP_IMPORT_ETA_AFTER_MAPS = 2  # time left shows once this many maps had work to do
MAP_IMPORT_REASONS_SHOWN = 8  # more go to launcher.log


# FIX(map-import-progress) #1106: map n of m, the step, files done, one bar weighted by map size, time left.
# Depends on: MapSync calling plan, begin_map, end_map and defer for every map of the ZIP.
class MapImportProgress:
    """What a map ZIP import is doing, written by the import thread and read by Tk twice a second (#1106).

    MapSync.import_map_archive only calls its methods. Only names and numbers."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.began = clock()
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.total = 0
        self.index = 0
        self.map_id = None
        self.label = ''
        self.step = 'reading the ZIP'
        self.notice = ''  # the ZIP's maps against this server's, said before unpacking (#1110)
        self.weights = {}
        self.weight_done = 0
        self.worked_weight = 0
        self.worked_maps = 0
        self.ended = 0  # maps done with, whatever the outcome
        self.map_began = None
        self.finished = []  # maps installed for this server, in order, for the Maps page

    def plan(self, maps, weights):
        """maps: ids in import order; weights: bytes per map where the server index knows them."""
        with self.lock:
            self.total = len(maps)
            known = [value for value in weights.values() if value > 0]
            average = sum(known) // len(known) if known else 1
            self.weights = {name: max(1, weights.get(name) or average) for name in maps}

    def set_step(self, step):
        with self.lock:
            self.step = step

    def set_notice(self, notice):
        with self.lock:
            self.notice = notice

    def begin_map(self, map_id, label):
        with self.lock:
            self.index += 1
            self.map_id, self.label = map_id, label
            self.step = 'checking files'
            self.map_began = self.clock()

    def defer(self):
        """The map is taken again later in the import (a Store map after the server's), so it isn't counted yet."""
        with self.lock:
            self.index -= 1
            self.map_id, self.label, self.map_began = None, '', None

    def end_map(self, *, installed=False, worked=True):
        with self.lock:
            weight = self.weights.get(self.map_id, 1)
            self.weight_done += weight
            self.ended += 1
            if worked:
                self.worked_weight += weight
                self.worked_maps += 1
            if installed and self.map_id is not None:
                self.finished.append(self.map_id)
            self.map_id, self.label, self.map_began = None, '', None
            self.step = 'starting the next map'

    def snapshot(self, files=None):
        """files: (done, total) of the current step, or None. Returns text, fraction 0..1, seconds left or None."""
        with self.lock:
            total_weight = sum(self.weights.values()) or 1
            part = 0.0
            if self.map_id is not None and files and files[1]:
                part = self.weights.get(self.map_id, 1) * min(1.0, files[0] / files[1])
            fraction = min(1.0, (self.weight_done + part) / total_weight)
            left = None
            elapsed = self.clock() - self.began
            if self.worked_maps >= MAP_IMPORT_ETA_AFTER_MAPS and self.worked_weight and fraction < 1:
                rate = self.worked_weight / elapsed if elapsed > 0 else 0
                if rate:
                    left = (total_weight - self.weight_done - part) / rate
            if self.map_id is None:
                text = self.step[:1].upper() + self.step[1:]
            else:
                text = f'{self.label}, map {self.index} of {self.total}: {self.step}'
            if files and files[1]:
                text += f' ({files[0]:,} of {files[1]:,})'
            if self.cancel.is_set():
                text = 'Cancelling after the current file… ' + text
            return {'text': text, 'fraction': fraction, 'left': left, 'map': self.map_id,
                    'finished': tuple(self.finished), 'notice': self.notice}


def time_left(seconds):
    if seconds is None:
        return ''
    minutes = round(seconds / 60)
    if minutes < 1:
        return 'less than a minute left'
    if minutes < 90:
        return f'about {minutes} min left'
    return f'about {minutes / 60:.1f} h left'


def map_import_summary(result):
    """Installed, already there and not installed with the reason, for the end of a map ZIP import (#1106)."""
    summary = list(result.get('notice') or [])
    if result.get('cancelled'):
        summary.append(f"Import cancelled: {result['cancelled'][0]} not imported. The maps already finished stay.")
    for category, entries in result.items():
        if category in ('cancelled', 'rejected', 'notice', 'other version'):
            continue
        label = {'preloaded': 'Cached until the server updates', 'restored': 'Restored cached map files',
                 'skipped': 'Already there'}.get(category, category.capitalize())
        names = ', '.join(entries[:3])
        more = f' and {len(entries) - 3} more' if len(entries) > 3 else ''
        summary.append(f'{label} ({len(entries)})' + (f' — {names}{more}' if entries else ''))
    # FIX(zip-version-notice) #1110: another version in the ZIP is no error: its own line, apart from real failures.
    # Depends on: MapSync putting those maps under 'other version' and the notice under 'notice'.
    other = result.get('other version') or []
    if other:
        summary.append(f'Other version in the ZIP ({len(other)}):')
        summary.extend(f'  {entry}' for entry in other[:MAP_IMPORT_REASONS_SHOWN])
        if len(other) > MAP_IMPORT_REASONS_SHOWN:
            summary.append(f'  and {len(other) - MAP_IMPORT_REASONS_SHOWN} more, listed in launcher.log')
    rejected = result.get('rejected') or []
    if rejected:
        summary.append(f'Not installed ({len(rejected)}):')
        summary.extend(f'  {entry}' for entry in rejected[:MAP_IMPORT_REASONS_SHOWN])
        if len(rejected) > MAP_IMPORT_REASONS_SHOWN:
            summary.append(f'  and {len(rejected) - MAP_IMPORT_REASONS_SHOWN} more, listed in launcher.log')
    return '\n'.join(summary)


class Desktop:
    exit_label = 'Exit Starter'  # the left menu's last entry; a Local Play window names its own (#1084)
    embedded = False

    def __init__(self, root, lobby, game_factory, *, steam_name_loader=None, server_access=None, map_sync=None,
                 name_settings_dir=None, release_server_id=None, window_settings_dir=None):
        draft = getattr(root, '_starter_play_draft', None)
        if draft is not None:
            for widget in root.winfo_children():
                widget.destroy()
            del root._starter_play_draft
        self.root, self.lobby, self.game_factory = root, lobby, game_factory
        self.embedded = getattr(root, '_phoenix_embedded', False)
        self.release_server_id = release_server_id
        self.steam_name_loader = steam_name_loader
        name_settings = Path(name_settings_dir) if name_settings_dir is not None else local_directory()
        self.skin_path = name_settings / 'starter-skin.json'
        self.skin = 'phoenix'
        self.warrior_name_path = name_settings / 'warrior-name.json'
        self.steam_name_path = name_settings / 'steam-persona.json'
        self.lobby_rules_path = name_settings / LAST_LOBBY_RULES
        self.lobby_access_path = name_settings / LAST_LOBBY_ACCESS
        self.choices_due = None  # the lobby that still has to get the player's choices back (#826)
        self.choices_code = None  # the lobby this player created, while they lead it
        self.led_lobby = False
        self.told_choices_path = name_settings / TOLD_CHOICES
        told = read_lobby_preferences(self.told_choices_path).get('told')
        # (setting, your value, the server's value or '', why), oldest first: said once, until one changes (#829).
        self.choices_told = [tuple(seen) for seen in told if isinstance(seen, list) and len(seen) == 4
                             and all(isinstance(part, str) for part in seen)] if isinstance(told, list) else []
        self.damaged_settings = [line for path in (self.lobby_rules_path, self.lobby_access_path)
                                 if (line := set_aside_damaged(path))]
        self.choices_notice = None
        self.window_settings_path = (Path(window_settings_dir) if window_settings_dir is not None
                                     else name_settings) / WINDOW_SETTINGS_FILE
        self.warrior_name = read_local_name(self.warrior_name_path) if steam_name_loader else ''
        self.steam_name = read_local_name(self.steam_name_path) if steam_name_loader else ''
        self.steam_messages = queue.Queue()
        self.steam_lookup_running = False
        self.steam_lookup_error = None
        self.steam_lookup_at = 0
        self.steam_retry_handle = None
        self.map_sync = map_sync
        self.map_archive_busy = False
        self.map_import = None  # the running or last map ZIP import (#1106)
        self.map_import_current = None
        self.map_import_shown = 0
        self.map_import_summary = ''
        self.maps_panel = None
        self.map_selection_help_path = name_settings / 'map-selection-help.json'
        self.map_selection_help_seen = self.map_selection_help_path.is_file()
        self.map_selection_help_window = None
        self.lobby_map_target = None
        self.game = None
        self.room = None
        self.lobby_start = None
        self.lobby_start_messages = queue.Queue()
        self.stop_setup_match = None
        self.result_window = None
        self.drawn_result = None
        self.pending_map = None
        self.map_inflight = None
        self.pending_mode_change = None
        self.map_retry_count = 0
        self.map_retry_at = 0
        self.watch_id = None
        self.game_status = 'idle'
        # The lobby bar while a match starts (#934): this Starter's game state, a refused start, and when each match's
        # clock starts (Start pressed here, else when this Starter first saw the match).
        self.last_game_state = None
        self.start_refusal = None
        self.match_origins = {}
        self.last_game_error = None
        self.last_preparation_error = None
        self.shown_game_error = None
        self.join_attempted_match = None
        # #934: the join running now, and the last join that failed, as a match id and (match id, player-safe text).
        self.joining_match = None
        self.join_failure = None
        self.current_panel = 'lobbies'
        self.live_targets = {}
        # FIX(play-list-refresh) #1131: one request for the Play list at a time, apart from run_async's single job.
        # Depends on: only request_live_matches and finish_live_request changing live_request_busy.
        self.live_request_busy = False
        self.live_request_again = False
        self.live_answered = False  # the server has answered since the list opened
        self.live_ping_ms = None
        self.server_online = None
        self.server_selection_status = ''
        server_label = getattr(lobby, 'announced_server_label', None) or getattr(lobby, 'hostname', 'Community server')
        self.connected_server_name = tk.StringVar(value=server_label)
        self.server_connection_text = tk.StringVar(value='Connecting…')
        self.caps = {'matchStartEnabled': False, 'gameClientReady': False}
        self.settings_wait = None  # the lobby whose saved gameplay choices wait for the settings list
        self.map_info_block, self.map_info, self.map_info_docs = None, {}, {}
        self.capabilities_loaded = False
        self.busy = False
        self.background_busy = False
        self.queued_action = None
        self.messages = queue.Queue()
        self.access_messages = queue.Queue()
        self.access_window = None
        self.settings_window = None
        self.players = []
        self.closing = False
        self.copy_reset_handle = None
        self.notice_timers = {}
        self.ui_timers = set()
        self.ignore_departed_game_notices = False
        self.last_map_notice = None
        root.title(APP_TITLE)
        # Previously distributed BAT wrappers set a legacy title after Desktop returns.
        self.brand_title_handle = root.after_idle(root.title, APP_TITLE)
        if not self.embedded:
            if not getattr(root, '_starter_window_initialized', False):
                # In-process reuse of this root (a release switch) keeps the live window where it is.
                place_starter_window(root, self.window_settings_path, self.schedule_ui)
                root._starter_window_initialized = True
            track_starter_window(root)
        root.configure(bg=self.skin_color(BG))
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.skin_style = ttk.Style(root)
        self.skin_style.theme_use('clam')
        self.configure_skin_styles()
        self.name = tk.StringVar(value=self.warrior_name or self.steam_name or (draft or {}).get('name', ''))
        self.code = tk.StringVar(value=(draft or {}).get('code', ''))
        self.map_name = tk.StringVar(value='Katabatic')
        self.status = tk.StringVar(value='Checking community service…')
        self.release_progress = tk.Label(root, bg=PANEL, fg=TEXT, font=('Segoe UI', 10),
                                         anchor='w', justify='left', wraplength=760, padx=20, pady=8)
        self.fullscreen_status = None
        self.visible_map_progress = None
        self.room_heading = tk.StringVar(value='Not in a lobby')
        self.phase = tk.StringVar(value='Create a lobby or enter a code.')
        self.preparation = tk.StringVar(value='')
        self.watch_notice(self.status)
        self.watch_notice(self.preparation)
        self.allow_spectators = tk.BooleanVar(value=True)
        self.flag_indicators = tk.BooleanVar(value=False)
        self.fall_damage = tk.BooleanVar(value=False)
        self.wait_for_all_players = tk.BooleanVar(value=False)
        self.allow_bots = tk.BooleanVar(value=False)
        self.bot_count = tk.StringVar(value='2')
        self.retail_capture_point = tk.BooleanVar(value=True)
        self.live_status = tk.StringVar(value=LOADING_MATCHES)
        side = tk.Frame(root, bg='#0d1927', width=198)
        self.sidebar = side
        if not self.embedded:
            side.pack(side='left', fill='y')
        side.pack_propagate(False)
        self.backdrop = PhoenixBackdrop(root, enabled=not self.embedded)
        self.backdrop.attach(side, .80)
        self.app_icon = art_photo(root, 'phoenix-icon.png')
        self.brand_icon_handle = root.after_idle(set_phoenix_icon, root, self.app_icon)
        self.emblem = art_photo(root, 'phoenix-emblem.png')
        if self.embedded:
            self.header_art = art_photo(root, 'phoenix-world.png')
            self.sword_art = art_photo(root, 'diamond-sword-world.png')
        self.compact_sidebar = True
        self.lobby_emblem = self.emblem.subsample(2)
        self.logo = tk.Label(side, image=self.lobby_emblem, width=self.lobby_emblem.width(),
                             height=self.lobby_emblem.height(),
                             borderwidth=0, highlightthickness=0, bg='#0d1927')
        self.logo.pack(pady=(12, 6))
        self.backdrop.logo(self.logo, self.lobby_emblem)
        self.skin_choice = tk.StringVar(root, value=self.skin)
        self.skin_selector = ttk.Menubutton(side, text='Skin · Phoenix Rising', style='Skin.TMenubutton',
                                            takefocus=True)
        self.skin_menu = tk.Menu(self.skin_selector, tearoff=False, bg='#20374a', fg=TEXT,
                                 activebackground='#31566c', activeforeground=TEXT,
                                 selectcolor=ACCENT, font=('Segoe UI', 10))
        for skin, label in SKIN_NAMES.items():
            self.skin_menu.add_radiobutton(label=label, variable=self.skin_choice, value=skin,
                                           command=lambda selected=skin: self.change_skin(selected))
        self.skin_selector.configure(menu=self.skin_menu)
        self.skin_selector.pack(fill='x', padx=14, pady=(0, 10))
        self.lobbies_nav = self.button(side, 'PLAY', lambda: self.show_panel('lobbies'), False)
        self.lobbies_nav.configure(anchor='center', bg='#237939', fg=TEXT, activebackground='#19632d',
                                   activeforeground=TEXT, font=('Segoe UI', 11, 'bold'))
        self.lobbies_nav.pack(fill='x',padx=18,pady=(0,6))
        if self.map_sync is not None:
            self.button(side, 'Maps', lambda: self.show_panel('maps'), False).pack(fill='x', padx=18, pady=(6, 0))
        self.button(side, 'About this launcher', self.show_connection_info, False).pack(
            fill='x', padx=18, pady=(6, 0))
        if server_access is not None:
            from server_access import show_setup
            self.access_button = self.button(side, 'Set up server access', lambda: show_setup(self, server_access), False)
            self.access_button.pack(fill='x', padx=18, pady=(20, 0))
        # FIX(starter-exit-entry) #1084: the classic window gets an Exit entry at the bottom of the left menu.
        # Depends on: exit_starter ending in self.close(), the same path as the window's X; packed against the bottom
        # edge so entries added later (Armor, Settings moved to the end) stay above it. The in-game Phoenix menu
        # has its own Exit, so an embedded Desktop gets none.
        self.exit_nav = None
        if not self.embedded:
            self.exit_nav = self.button(side, self.exit_label, self.exit_starter, False)
            self.exit_nav.pack(side='bottom', fill='x', padx=18, pady=(6, 14))
        version_label = self.label(side, starter_version(), 10, color=MUTED, bg='#0d1927')
        version_label.configure(padx=0, borderwidth=0, highlightthickness=0, justify='left')
        version_label.pack(side='bottom', fill='x', padx=18, pady=24)
        version_label.bind('<Configure>', lambda event: version_label.configure(wraplength=event.width))
        tk.Label(side,textvariable=self.preparation,bg='#0d1927',fg=MUTED,font=('Segoe UI',10),
                 anchor='w',justify='left',wraplength=175).pack(side='bottom',anchor='w',padx=26,pady=(0,12))
        if self.map_sync is not None:
            self.map_status = tk.StringVar(value='')
            self.watch_notice(self.map_status)
            tk.Label(side,textvariable=self.map_status,bg='#0d1927',fg=MUTED,font=('Segoe UI',10),
                     anchor='w',justify='left',wraplength=175).pack(side='bottom',anchor='w',padx=26,pady=(0,12))
            self.map_progress = ttk.Progressbar(side, mode='determinate')
        self.settings_nav = None
        if sys.platform == 'win32':
            self.settings_nav = self.button(side, 'Settings', self.show_settings, False)
            self.settings_nav.pack(fill='x', padx=18, pady=(6, 0))
        main = tk.Frame(root, bg=BG)
        self.lobby_panel=main
        main.pack(side='left', fill='both', expand=True, padx=20, pady=14)
        self.backdrop.attach(main)
        self.lobby_layout = None
        self.entry_open = True
        self.play_entry_mode = None
        self.play_resize_handle = None
        self.room_action_layout = None
        self.room_action_spacer = None
        self.play_strip = tk.Frame(main, bg=PANEL if self.embedded else BG, padx=10 if self.embedded else 1,
                                   pady=2 if self.embedded else 4)
        self.backdrop.attach(self.play_strip, .32)
        self.play_strip.pack(anchor='w')
        if self.embedded:
            self.play_strip.pack_configure(fill='x')
        self.play_title = self.label(self.play_strip, 'Play', 22 if self.embedded else 28, True,
                                     bg=PANEL if self.embedded else BG)
        self.entry_toggle = self.button(self.play_strip, 'Browse live matches', self.toggle_live_browser, False)
        self.entry_toggle.configure(pady=5)
        self.play_actions = tk.Frame(self.play_strip, bg=PANEL if self.embedded else BG)
        self.play_actions.grid(row=0, column=1, sticky='e')
        self.play_actions.bind('<Configure>', lambda _event: self.layout_play_header())

        # The scrollable dashboard remains usable in a small or high-DPI window.
        self.play_dashboard = tk.Frame(main, bg=BG)
        self.play_canvas = tk.Canvas(self.play_dashboard, bg=BG, highlightthickness=0, borderwidth=0)
        self.play_canvas.pack(side='left', fill='both', expand=True)
        self.play_scrollbar = ttk.Scrollbar(self.play_dashboard, orient='vertical', command=self.play_canvas.yview)
        self.play_canvas.configure(yscrollcommand=self.update_play_scrollbar)
        backdrop = self.play_canvas.create_image(0, 0, anchor='nw')
        self.backdrop.canvas(self.play_canvas, backdrop)
        dashboard = self.play_sections = tk.Frame(self.play_canvas, bg=BG)
        self.play_content = self.play_canvas.create_window(0, 0, anchor='nw', window=dashboard)
        dashboard.bind('<Configure>', lambda _event: self.play_canvas.configure(
            scrollregion=(0, 0, dashboard.winfo_width(), dashboard.winfo_height())))
        self.play_canvas.bind('<Configure>', self.layout_dashboard)
        self.play_dashboard.bind('<Enter>', self.bind_play_scroll)
        self.play_dashboard.bind('<Leave>', self.unbind_play_scroll)

        toolbar = self.server_toolbar = tk.Frame(dashboard, bg=PANEL, padx=12, pady=5 if self.embedded else 7)
        toolbar.grid(row=0, column=0, columnspan=2, sticky='ew', pady=(0, 9))
        self.server_picker_slot = tk.Frame(toolbar, bg=PANEL)
        self.server_picker_slot.pack(fill='x')
        self.server_display = tk.Label(self.server_picker_slot, textvariable=self.connected_server_name,
                                       font=('Segoe UI', 10, 'bold'), bg=PANEL, fg=TEXT, anchor='w')
        self.server_display.pack(side='left')
        self.server_indicator = tk.Label(toolbar, textvariable=self.server_connection_text,
                                         font=('Segoe UI', 10), bg=PANEL, fg=MUTED, anchor='w')
        self.server_indicator.pack(anchor='w', pady=(2 if self.embedded else 4, 0))

        entry = self.entry_panel = tk.Frame(dashboard, bg=PANEL, padx=12, pady=8 if self.embedded else 11)
        entry.columnconfigure(0, weight=1)
        self.label(entry, 'Player name', 11, True, bg=PANEL).grid(row=0, column=0, sticky='w')
        self.name_entry = tk.Entry(entry, textvariable=self.name, width=14, font=('Segoe UI', 11),
                                   bg='#20374a', fg=TEXT, insertbackground=TEXT, relief='flat')
        self.name_entry.grid(row=1, column=0, sticky='ew', ipady=3 if self.embedded else 5,
                             pady=(3, 6 if self.embedded else 10))
        ttk.Separator(entry, orient='horizontal').grid(row=2, column=0, sticky='ew')
        self.label(entry, 'Create lobby', 15, True, bg=PANEL).grid(
            row=3, column=0, sticky='w', pady=(5, 2) if self.embedded else (8, 4))
        self.tdm_available = False
        self.mode_row = tk.Frame(entry, bg=PANEL)
        self.mode_row.grid(row=4, column=0, sticky='ew')
        self.label(self.mode_row, 'Game mode', 10, bg=PANEL).pack(anchor='w')
        self.create_mode = tk.StringVar(value=MATCH_MODE_LABELS[CAPTURE_THE_FLAG])
        self.mode_combo = ttk.Combobox(self.mode_row, textvariable=self.create_mode, state='readonly')
        self.mode_combo.pack(fill='x', pady=(3, 5))
        self.mode_combo.bind('<<ComboboxSelected>>', lambda _event: self.render(self.room))
        self.entry_map_label = self.label(entry, 'Starting map', 10, bg=PANEL)
        self.entry_map_label.grid(row=5, column=0, sticky='w')
        self.create_map_name = tk.StringVar(value=(draft or {}).get('map', ''))
        self.entry_map = ttk.Combobox(entry, textvariable=self.create_map_name, width=16, state='disabled')
        self.entry_map.grid(row=6, column=0, sticky='ew', pady=(3, 4))
        saved_lock = read_lobby_preferences(self.lobby_access_path).get('locked') is True
        self.lock_lobby = tk.BooleanVar(value=draft.get('locked', saved_lock) if draft else saved_lock)
        self.lobby_lock = tk.Checkbutton(entry, text='Lock lobby after start', variable=self.lock_lobby,
            bg=PANEL, fg=TEXT, selectcolor='#20374a', activebackground=PANEL, activeforeground=TEXT)
        self.lobby_lock.grid(row=7, column=0, sticky='w', pady=(0, 4))
        self.lobby_create_button = self.button(entry, 'Create lobby', self.create, icon='add')
        self.lobby_create_button.grid(row=8, column=0, sticky='ew', pady=(0, 6 if self.embedded else 10))
        ttk.Separator(entry, orient='horizontal').grid(row=9, column=0, sticky='ew')
        self.label(entry, 'Join by code', 15, True, bg=PANEL).grid(
            row=10, column=0, sticky='w', pady=(5, 2) if self.embedded else (8, 4))
        self.label(entry, 'Lobby code', 10, bg=PANEL).grid(row=11, column=0, sticky='w')
        code_field = tk.Frame(entry, bg=PANEL)
        code_field.grid(row=12, column=0, sticky='ew', pady=(3, 4 if self.embedded else 7))
        self.code_entry = tk.Entry(code_field, textvariable=self.code, font=('Segoe UI', 11), bg='#20374a',
                                   fg=TEXT, insertbackground=TEXT, relief='flat', width=8)
        self.code_entry.pack(side='left', fill='both', expand=True, ipady=5)
        self.paste_code_button = self.button(code_field, 'Paste', self.paste_lobby_code, False)
        self.paste_code_button.pack(side='right', padx=(6, 0))
        self.code_entry.bind('<<Paste>>', self.paste_lobby_code)
        self.code_entry.bind('<Button-3>', self.open_lobby_code_menu)
        self.code_menu = tk.Menu(self.code_entry, tearoff=False)
        self.code_menu.add_command(label='Paste', command=self.paste_lobby_code)
        self.code_menu.add_command(label='Cut', command=lambda: self.code_entry.event_generate('<<Cut>>'))
        self.code_menu.add_command(label='Copy', command=lambda: self.code_entry.event_generate('<<Copy>>'))
        self.code_menu.add_command(label='Select All', command=lambda: self.code_entry.selection_range(0, tk.END))
        self.code_menu.add_command(label='Clear', command=lambda: self.code.set(''))
        self.join_button = self.button(entry, 'Join lobby', self.join, False)
        self.join_button.grid(row=13, column=0, sticky='ew')
        self.play_entry_fields = [(int(field.grid_info()['row']), field) for field in entry.grid_slaves()]
        self.retail_import_row = None
        self.retail_import_complete = None
        card = self.room_card = tk.Frame(main, bg=PANEL, padx=14, pady=9)
        heading = tk.Frame(card,bg=PANEL)
        heading.pack(fill='x')
        self.copy_code_button = self.button(heading,'Copy lobby code',self.copy_lobby_code,False, icon='copy')
        self.copy_code_button.configure(pady=3)
        self.copy_code_button.pack(side='right',padx=(12,0))
        if self.embedded:
            self.lobby_banner = banner = MenuArt(heading, self.header_art, height=root.winfo_pixels('.51i'))
            banner.pack(side='left', fill='x', expand=True)

            def update_title(*_):
                banner.caption(self.room_heading.get())

            self.room_heading.trace_add('write', update_title)
        else:
            tk.Label(heading, textvariable=self.room_heading, bg=PANEL, fg=TEXT, font=('Segoe UI', 17, 'bold'),
                     anchor='w').pack(side='left', fill='x', expand=True)
            tk.Label(card, textvariable=self.phase, bg=PANEL, fg=MUTED, font=('Segoe UI', 10),
                     anchor='w').pack(fill='x', pady=(2, 8))
        self.match_fields = fields = tk.Frame(card, bg=PANEL)
        fields.pack(fill='x', pady=(0, 5))
        fields.columnconfigure(0, weight=2)
        fields.columnconfigure(1, weight=1)
        maprow = tk.Frame(fields, bg=PANEL)
        maprow.grid(row=0, column=0, sticky='new', padx=(0, 10))
        self.label(maprow, 'MAP', 9, color=ACCENT, bg=PANEL).pack(anchor='w', pady=(0, 3))
        self.map_options = sorted(options(LEGACY_MAPS), key=lambda item: item['label'].casefold())
        self.map_picker_labels = {item['id']: item['label'] for item in self.map_options}
        self.map_combo = ttk.Combobox(maprow, textvariable=self.map_name, values=tuple(self.map_picker_labels.values()),
                                      width=15, state='disabled')
        self.map_combo.pack(fill='x')
        self.map_combo.bind('<<ComboboxSelected>>',lambda e:self.choose_map())
        self.lobby_map_credit = tk.StringVar()
        credit = tk.Label(maprow, textvariable=self.lobby_map_credit, bg=PANEL, fg=MUTED, font=('Segoe UI', 8),
                          anchor='w', justify='left', wraplength=240)
        credit.pack(fill='x', pady=(2, 0))
        for variable in (self.map_name, self.create_map_name):
            variable.trace_add('write', lambda *_: self.render_lobby_map_credit())
        self.rule_heading = tk.Frame(card, bg=PANEL)
        self.rule_heading.pack(fill='x', pady=(0, 5))
        self.rule_heading.columnconfigure(1, weight=1)
        self.kick_button = self.button(self.rule_heading, 'Kick selected…', self.kick_selected, False)
        self.kick_button.grid(row=0, column=2, padx=(8, 0))
        self.kick_button.grid_remove()
        self.pass_lead_button = self.button(self.rule_heading, 'Make leader…', self.pass_lead_selected, False)
        self.pass_lead_button.grid(row=0, column=1, sticky='e', padx=(8, 0))
        self.pass_lead_button.grid_remove()
        self.mutators_button = self.button(self.rule_heading, 'Lobby mutators…', self.open_mutators, False, icon='rules')
        self.mutators_button.configure(pady=3)
        self.mutators_button.grid(row=0, column=0, sticky='w')
        self.mutators_button.grid_remove()
        # In-lobby mode switch (roomModeChange hosts): the leader changes mode during setup.
        fields.columnconfigure(2, weight=1)
        self.room_mode_row = tk.Frame(fields, bg=PANEL)
        self.room_mode_row.grid(row=0, column=1, sticky='new', padx=(0, 10))
        self.label(self.room_mode_row, 'GAME MODE', 9, color=ACCENT, bg=PANEL).pack(anchor='w', pady=(0, 3))
        self.room_mode = tk.StringVar()
        self.room_mode_combo = ttk.Combobox(self.room_mode_row, textvariable=self.room_mode, width=14, state='disabled')
        self.room_mode_combo.pack(fill='x')
        self.room_mode_combo.bind('<<ComboboxSelected>>', self.choose_room_mode)
        self.room_mode_row.grid_remove()
        self.side_row = tk.Frame(fields, bg=PANEL)
        self.side_row.grid(row=0, column=2, sticky='new', padx=(0, 10))
        self.label(self.side_row, 'PHOENIX STARTING SIDE', 9, color=ACCENT, bg=PANEL).pack(anchor='w', pady=(0, 3))
        self.blue_side = tk.StringVar(value='Side A')
        self.side_combo = ttk.Combobox(self.side_row, textvariable=self.blue_side,
                                       values=('Side A', 'Side B'), width=8, state='disabled')
        self.side_combo.pack(fill='x')
        self.side_combo.bind('<<ComboboxSelected>>', self.choose_side)
        self.red_side = tk.StringVar(value='Diamond Sword starts on Side B')
        self.side_summary = tk.Label(self.rule_heading, textvariable=self.red_side, bg=PANEL, fg=MUTED,
                                     anchor='e', justify='right', wraplength=360)
        self.side_summary.grid(row=0, column=1, sticky='e')
        self.grace_row = tk.Frame(card, bg=PANEL)
        self.grace_label = self.label(self.grace_row, '', 10, True, color=ACCENT, bg=PANEL)
        self.grace_label.pack(side='left')
        self.grace_controls = tk.Frame(self.grace_row, bg=PANEL)
        self.grace_choice = ttk.Combobox(self.grace_controls, width=6, state='readonly',
                                         values=[f'{n} s' for n in CONNECT_GRACE_LIMITS])
        self.grace_choice.pack(side='left', padx=6)
        self.grace_choice.bind('<<ComboboxSelected>>', self.change_grace)
        self.start_without = self.button(self.grace_controls, 'Start without missing players',
                                         lambda: self.change_grace(start_now=True), False)
        self.start_without.pack(side='left')
        self.switch_row = tk.Frame(card, bg=PANEL)
        self.switch_button, self.switch_note = self.build_switch_row(self.switch_row)
        self.switch_panel = None  # the same row on the in-game menu's pause page
        roster_frame = self.roster_frame = tk.Frame(card,bg=PANEL)
        roster_frame.pack(fill='both', expand=True, pady=(4, 0))
        self.build_mutators_window()
        self.rosters = {}
        self.roster_labels = {}
        self.roster_empty = {}
        self.roster_players = {}
        team_frames = {}
        roster_frame.columnconfigure((0, 1), weight=1, uniform='teams')
        roster_frame.rowconfigure(0, weight=1)
        for team, label, color, col in (('blue', TEAM_NAMES['blue'], '#78b8ff', 0),
                                         ('red', TEAM_NAMES['red'], '#ff9393', 1),
                                         (None, 'Unassigned', MUTED, 0)):
            frame = team_frames[team] = tk.Frame(roster_frame, bg=PANEL)
            frame.columnconfigure(0, weight=1)
            frame.rowconfigure(1, weight=1)
            frame.grid(row=1 if team is None else 0, column=col, columnspan=2 if team is None else 1,
                       sticky='nsew', padx=(0, 3) if team == 'blue' else (3, 0) if team == 'red' else 0)
            if self.embedded and team:
                crest = self.emblem if team == 'blue' else art_photo(self.root, 'diamond-sword-emblem.png')
                heading = team_banner(frame, label, team, color, crest.subsample(5))
            else:
                heading = self.label(frame, label, 10, True, color=color, bg=PANEL)
                heading.grid(row=0, column=0, columnspan=2, sticky='w', pady=(4, 0) if self.embedded else 0)
            self.roster_labels[team] = heading
            roster = tk.Listbox(frame, bg='#0b1a29', fg=TEXT, selectbackground='#31566c',
                                font=('Segoe UI', 11), relief='flat', width=1,
                                height=(3 if self.embedded else 1) if team is None else 2, exportselection=False)
            if self.embedded:
                roster.configure(bd=0, highlightthickness=1, highlightbackground='#243142',
                                 highlightcolor=color, selectforeground=TEXT, activestyle='none')
            scroll = ttk.Scrollbar(frame, orient='vertical', command=roster.yview)
            roster.grid(row=1, column=0, columnspan=2, sticky='nsew')
            if self.embedded:
                roster.configure(yscrollcommand=lambda a, b, box=roster, bar=scroll: roster_scroll(box, bar, a, b))
                if team:
                    art = self.header_art if team == 'blue' else self.sword_art
                    self.roster_empty[team] = MenuArt(roster, art, team=team)
                    roster.bind('<Configure>', lambda e, t=team: self.position_roster_art(
                        e.widget, self.roster_empty[t]), add='+')
            else:
                roster.configure(yscrollcommand=scroll.set)
                roster.grid_configure(padx=(0, scroll.winfo_reqwidth()))
                scroll.place(in_=roster, relx=1, relheight=1, anchor='nw')
            roster.bind('<<ListboxSelect>>', lambda _event, box=roster: self.select_roster(box))
            self.rosters[team] = roster
            self.roster_players[team] = []
        for team, join_label, move_label in (
            ('blue', 'Join Phoenix', 'Move to Phoenix'), ('red', 'Join Diamond Sword', 'Move to Diamond Sword'),
        ):
            team_actions = tk.Frame(team_frames[team], bg=PANEL)
            team_actions.grid(row=2, column=0, columnspan=2, sticky='ew', pady=(5, 0))
            team_actions.columnconfigure((0, 1), weight=1, uniform='actions')
            join = self.button(team_actions, join_label, lambda selected=team: self.call_action('team', team=selected), False)
            move = self.button(team_actions, move_label, lambda selected=team: self.move(selected), False)
            for column, button in enumerate((join, move)):
                button.configure(padx=5, pady=3)
                button.grid(row=0, column=column, sticky='ew', padx=(0, 4) if column == 0 else 0)
            if team == 'blue':
                self.blue_button, self.move_blue = join, move
            else:
                self.red_button, self.move_red = join, move
        self.team_action_labels = {button: button.cget('text') for button in (
            self.blue_button, self.move_blue, self.red_button, self.move_red)}
        actions = self.room_actions = tk.Frame(main, bg=BG)
        self.show_restart_action = False
        self.show_result_action = False
        self.start_button = self.button(actions,'Start match',lambda:self.call_action('start'), icon='play')
        self.game_button = self.button(actions,'Join game',self.join_game)
        self.stop_button = self.button(actions,'Stop match',lambda:self.call_action('stop'),False, icon='stop')
        self.restart_button = self.button(actions, 'Restart match', self.restart_match, False)
        self.reset_button = self.button(actions,'New setup',lambda:self.call_action('reset'),False)
        self.leave_button = self.button(actions,'Exit lobby',self.exit_lobby,False, icon='exit')
        self.result_button = self.button(actions, 'Match results',
                                         lambda: self.show_match_result(match_result_for(self.room)), False)
        self.room_status = tk.Label(main, textvariable=self.status, bg=BG, fg=MUTED, font=('Segoe UI', 10),
                                    anchor='w', justify='left')
        main.bind('<Configure>', self.layout_play, add='+')
        self.build_play_matches()
        if self.map_sync is not None:
            self.build_maps_panel()
        self.render_live_controls()
        self.render(None)
        self.skin_binding = root.bind_all('<Map>', self.skin_widget_mapped, add='+')
        self.change_skin(saved_skin(self.skin_path), persist=False)
        self.run_async(self.lobby.capabilities, self.set_capabilities)
        self.refresh_steam_name()
        self.poll_handle=root.after(150,self.poll)
        self.refresh_handle=root.after(2000,self.refresh)
        self.live_refresh_handle=root.after(LIST_REFRESH_MS,self.live_tick)

    def build_mutators_window(self):
        window = self.mutators_window = tk.Toplevel(self.root, bg=BG, padx=22, pady=18)
        window.withdraw()
        window.title('Lobby mutators')
        window.transient(self.root)
        window.resizable(False, False)
        window.protocol('WM_DELETE_WINDOW', self.close_mutators)
        window.bind('<Escape>', lambda _event: self.close_mutators())

        header = tk.Frame(window, bg=BG)
        header.pack(fill='x', pady=(0, 14))
        if self.embedded:
            banner = MenuArt(header, self.header_art, height=self.root.winfo_pixels('.55i'))
            banner.caption('Lobby mutators')
            banner.pack(side='left', fill='x', expand=True, padx=(0, 10))
        else:
            self.label(header, 'Lobby mutators', 23, True).pack(side='left')
        self.rule_presets = ttk.Menubutton(header, text='Rule sets', style='Skin.TMenubutton')
        menu = tk.Menu(self.rule_presets, tearoff=False)
        menu.add_command(label='Save rule set…', command=self.save_rule_preset)
        menu.add_command(label='Load rule set…', command=self.load_rule_preset)
        self.rule_presets.configure(menu=menu)
        self.rule_presets.pack(side='right', anchor='n', pady=(4, 0))

        cards = tk.Frame(window, bg=BG)
        cards.pack(fill='x')
        cards.columnconfigure((0, 1), weight=1, uniform='mutators')

        def section(title, row, column):
            card = tk.Frame(cards, bg=PANEL, padx=14, pady=12)
            card.grid(row=row, column=column, sticky='nsew', padx=(0, 5) if column == 0 else (5, 0),
                      pady=(0, 10))
            card.columnconfigure(0, weight=1)
            self.label(card, title, 13, True, color=ACCENT, bg=PANEL).grid(row=0, column=0, sticky='w', pady=(0, 8))
            return card

        def checkbox(parent, row, text, variable, command):
            widget = tk.Checkbutton(parent, text=text, variable=variable, command=command,
                                    bg=PANEL, fg=TEXT, disabledforeground=MUTED, selectcolor='#20374a',
                                    activebackground=PANEL, activeforeground=TEXT, highlightbackground=PANEL,
                                    highlightcolor=ACCENT, font=('Segoe UI', 10))
            widget.grid(row=row, column=0, sticky='w', pady=1)
            return widget

        access = section('Lobby access', 0, 0)
        self.spectator_toggle = checkbox(access, 1, 'Allow spectators', self.allow_spectators, self.toggle_spectators)
        self.room_locked = tk.BooleanVar(value=False)
        self.room_lock_toggle = checkbox(access, 2, 'Lock lobby after start', self.room_locked,
                                        lambda: self.call_action('rules', locked=self.room_locked.get()))

        self.balance_row = tk.Frame(access, bg=PANEL)
        self.balance_row.grid(row=3, column=0, sticky='ew', pady=(4, 0))
        self.label(self.balance_row, 'Max team size difference', 9, bg=PANEL).pack(side='left')
        self.balance_limit = ttk.Combobox(self.balance_row, width=4, state='disabled',
                                          values=tuple(str(n) for n in range(1, 13)))
        self.balance_limit.pack(side='right')
        self.balance_limit.bind('<<ComboboxSelected>>', lambda _: self.call_action(
            'rules', teamBalanceLimit=int(self.balance_limit.get())))

        match = section('Match start and limits', 0, 1)
        self.wait_for_all_toggle = checkbox(match, 1, 'Wait for all players to load', self.wait_for_all_players,
                                           lambda: self.call_action('rules', waitForAllPlayers=self.wait_for_all_players.get()))
        self.limits_row = tk.Frame(match, bg=PANEL)
        self.limits_row.grid(row=2, column=0, sticky='ew', pady=(4, 0))
        self.limits_row.columnconfigure((0, 1), weight=1, uniform='limits')
        self.score_limit_label = self.label(self.limits_row, 'Score limit (caps)', 9, bg=PANEL)
        self.score_limit_label.grid(row=0, column=0, sticky='w', pady=(0, 3))
        self.score_limit = ttk.Combobox(self.limits_row,
            values=('Map default', 'Unlimited', *(str(value) for value in range(1, MAX_SCORE_LIMIT + 1))),
            width=11, state='disabled')
        self.score_limit.grid(row=1, column=0, sticky='ew', padx=(0, 8))
        self.label(self.limits_row, 'Time limit (min)', 9, bg=PANEL).grid(row=0, column=1, sticky='w', pady=(0, 3))
        self.match_minutes = ttk.Combobox(self.limits_row,
            values=('Map default', *(str(value) for value in range(1, MAX_MATCH_MINUTES + 1))),
            width=11, state='disabled')
        self.match_minutes.grid(row=1, column=1, sticky='ew')
        for control in (self.score_limit, self.match_minutes):
            control.bind('<<ComboboxSelected>>', self.change_match_limits)

        gameplay = section('Gameplay', 1, 0)
        self.flag_toggle = checkbox(gameplay, 1, 'Flag indicators', self.flag_indicators,
                                    lambda: self.call_action('rules', flagIndicators=self.flag_indicators.get()))
        self.fall_toggle = checkbox(gameplay, 2, 'Fall damage', self.fall_damage,
                                    lambda: self.call_action('rules', fallDamage=self.fall_damage.get()))
        self.capture_toggle = checkbox(gameplay, 3, 'Outposts', self.retail_capture_point,
                                       lambda: self.call_action('rules', retailCapturePoint=self.retail_capture_point.get()))
        bots = tk.Frame(gameplay, bg=PANEL)
        bots.grid(row=4, column=0, sticky='w', pady=(2, 0))
        self.bot_toggle = checkbox(bots, 0, 'Allow bots', self.allow_bots, self.change_bots)
        self.bot_spinner = ttk.Spinbox(bots, from_=1, to=MAX_LOBBY_BOTS, textvariable=self.bot_count,
                                       width=3, state='disabled', command=self.change_bots,
                                       style='Mutators.TSpinbox')
        self.bot_units = self.label(bots, 'Fill to (per team)', 9, bg=PANEL)
        self.bot_units.grid(row=0, column=1, padx=(8, 0))
        self.bot_spinner.grid(row=0, column=2, padx=(6, 0))

        # FIX(lobby-speed-caps) #599
        # Depends on: server capability, setup leadership and optional speedCaps in the room.
        speed = self.speed_caps_row = tk.Frame(gameplay, bg=PANEL)
        speed.grid(row=5, column=0, sticky='ew', pady=(8, 0))
        speed.columnconfigure((0, 1, 2), weight=1, uniform='speed')
        self.label(speed, 'Speed caps (km/h)', 10, True, bg=PANEL).grid(row=0, column=0, columnspan=3, sticky='w')
        self.speed_inputs = {}
        self.confirmed_speed_caps = None
        # FIX(speed-caps-lift) T3BackEndServer#1494, #1038: T3, a number or No limit per armor.
        # Depends on: boundary_controls.parse_speed_cap and speed_cap_text.
        values = SPEED_CAP_CHOICES
        for column, armor in enumerate(DEFAULT_SPEED_CAPS):
            self.label(speed, armor.title(), 9, bg=PANEL).grid(row=1, column=column, sticky='w')
            control = ttk.Combobox(speed, width=5, values=values, state='disabled', style='Mutators.TCombobox')
            control.grid(row=2, column=column, sticky='ew', padx=(0, 6))
            control.bind('<Return>', self.change_speed_caps)
            self.speed_inputs[armor] = control
        self.speed_apply = ttk.Button(speed, text='Apply', command=self.change_speed_caps,
                                      style='Mutators.TButton', width=5, state='disabled')
        self.speed_apply.grid(row=2, column=3)

        # FIX(gameplay-field) T3BackEndServer#992
        # Depends on: the host listing its settings in gameplaySettings and sending the lobby's gameplay changes.
        self.gameplay_row = tk.Frame(gameplay, bg=PANEL)
        self.gameplay_row.grid(row=6, column=0, sticky='ew', pady=(8, 0))
        self.gameplay_button = ttk.Button(self.gameplay_row, text='Gameplay settings…', state='disabled',
                                          command=self.open_gameplay_settings, style='Mutators.TButton')
        self.gameplay_button.pack(anchor='w')
        self.gameplay_dialog = None
        # The host names the sections, so a player sees what waits behind the button.
        self.gameplay_sections = tk.StringVar(value='')
        tk.Label(self.gameplay_row, textvariable=self.gameplay_sections, bg=PANEL, fg=TEXT, justify='left',
                 anchor='w', wraplength=254, font=('Segoe UI', 9)).pack(fill='x', pady=(4, 0))
        self.gameplay_text = tk.StringVar(value='')
        tk.Label(self.gameplay_row, textvariable=self.gameplay_text, bg=PANEL, fg=MUTED, justify='left',
                 anchor='w', wraplength=254, font=('Segoe UI', 9)).pack(fill='x', pady=(4, 0))

        environment = section('Map and environment', 1, 1)
        self.weather_row = tk.Frame(environment, bg=PANEL)
        self.weather_row.grid(row=1, column=0, sticky='ew')
        self.label(self.weather_row, 'Weather', 9, bg=PANEL).pack(anchor='w', pady=(0, 3))
        self.weather_choice = ttk.Combobox(self.weather_row, width=19, state='disabled')
        self.weather_choice.pack(fill='x')
        self.weather_choice.bind('<<ComboboxSelected>>', self.change_weather)

        self.stations = StationToggle(self, environment, checkbox, lobby_setup_leader)
        self.boundary_row = tk.Frame(environment, bg=PANEL)
        self.boundary_row.grid(row=3, column=0, sticky='ew', pady=(8, 0))
        self.label(self.boundary_row, 'Boundary mode', 9, bg=PANEL).pack(anchor='w', pady=(0, 3))
        self.boundary_choice = ttk.Combobox(self.boundary_row, width=25, state='disabled')
        self.boundary_choice.pack(fill='x')
        self.boundary_choice.bind('<<ComboboxSelected>>', self.change_boundary)
        self.boundary_settings = ttk.Button(self.boundary_row, text='Boundary settings…',
                                            command=self.open_boundary_settings, state='disabled',
                                            style='Mutators.TButton')
        self.boundary_settings.pack(anchor='w', pady=(6, 0))
        self.boundary_text = tk.StringVar(value='')
        tk.Label(self.boundary_row, textvariable=self.boundary_text, bg=PANEL, fg=MUTED, justify='left',
                 anchor='w', wraplength=254, font=('Segoe UI', 9)).pack(fill='x', pady=(4, 0))

        self.mutator_sections = (
            (access, (self.spectator_toggle, self.room_lock_toggle, self.balance_row)),
            (match, (self.wait_for_all_toggle, self.limits_row)),
            (gameplay, (self.flag_toggle, self.fall_toggle, self.capture_toggle, bots, self.speed_caps_row,
                        self.gameplay_row)),
            (environment, (self.weather_row, self.stations.widget, self.boundary_row)),
        )
        footer = tk.Frame(window, bg=BG)
        footer.pack(fill='x', pady=(4, 0))
        self.mutator_hint = tk.StringVar(value='')
        self.mutator_feedback = tk.StringVar(value='')
        notices = tk.Frame(footer, bg=BG)
        notices.pack(side='left', fill='x', expand=True)
        for variable in (self.mutator_hint, self.mutator_feedback):
            tk.Label(notices, textvariable=variable, bg=BG, fg=MUTED, justify='left',
                     wraplength=420, anchor='w', font=('Segoe UI', 9)).pack(fill='x')
        self.button(footer, 'Close', self.close_mutators).pack(side='right', padx=(12, 0))
        self.reset_mutators_button = self.button(footer, 'Reset to defaults', self.confirm_reset_lobby_mutators)
        self.reset_mutators_button.pack(side='right')

    def skin_color(self, color):
        return self.skin_colors(self.skin).get(color, color)

    def skin_colors(self, skin):
        if self.embedded:
            return FULLSCREEN_PHOENIX_COLORS
        return SKIN_COLORS[skin]

    def configure_skin_styles(self):
        color = self.skin_color
        style = self.skin_style
        field, selected = color('#20374a'), color('#31566c')
        style.configure('TCombobox', fieldbackground=field, background=field, foreground=TEXT,
                        arrowcolor=color(ACCENT), padding=8)
        style.map('TCombobox', fieldbackground=[('disabled', color('#192c3d')), ('readonly', field)],
                  foreground=[('disabled', color('#a9c1d4')), ('readonly', TEXT)],
                  selectbackground=[('readonly', selected)], selectforeground=[('readonly', TEXT)])
        prefix = '*TCombobox*Listbox.'
        for key, value in (('background', color('#182c3d')), ('foreground', TEXT),
                           ('selectBackground', selected), ('selectForeground', TEXT),
                           ('font', '{Segoe UI} 11')):
            self.root.option_add(prefix + key, value, 'widgetDefault')
        self.root.option_add('*TCombobox.font', '{Segoe UI} 11', 'widgetDefault')
        surface = color('#0b1a29')
        style.configure('Live.Treeview', background=surface, fieldbackground=surface, foreground=TEXT,
                        rowheight=28, font=('Segoe UI', 10))
        style.configure('Live.Treeview.Heading', background=field, foreground=TEXT,
                        font=('Segoe UI', 9, 'bold'))
        style.map('Live.Treeview', background=[('selected', selected)])
        style.configure('Skin.TMenubutton', background=surface, foreground=TEXT,
                        bordercolor=field, arrowcolor=color(ACCENT), padding=(10, 5),
                        font=('Segoe UI', 9, 'bold'))
        style.map('Skin.TMenubutton', background=[('active', field)], bordercolor=[('focus', color(ACCENT))])
        style.configure('Mutators.TButton', background=field, foreground=TEXT, padding=(10, 5),
                        bordercolor=field, font=('Segoe UI', 9, 'bold'))
        style.map('Mutators.TButton', background=[('active', selected)], foreground=[('disabled', MUTED)],
                  bordercolor=[('focus', color(ACCENT))])
        style.configure('Mutators.TCombobox', padding=(4, 3), insertcolor=TEXT)
        style.configure('Mutators.Vertical.TScrollbar', background=selected, troughcolor=surface,
                        arrowcolor=color(ACCENT), bordercolor=surface, lightcolor=selected, darkcolor=selected)
        style.map('Mutators.Vertical.TScrollbar', background=[('active', field)])
        style.configure('Mutators.TSpinbox', fieldbackground=field, background=field, foreground=TEXT,
                        arrowcolor=color(ACCENT), padding=(4, 2))
        style.map('Mutators.TSpinbox', fieldbackground=[('disabled', color('#192c3d'))],
                  foreground=[('disabled', MUTED)])
        if self.embedded:
            trim, accent = '#415165', color(ACCENT)
            style.configure('TNotebook', background=color(BG), bordercolor=color(BG), lightcolor=color(BG),
                            darkcolor=color(BG), borderwidth=0, tabmargins=(0, 0, 0, 0))
            style.configure('TNotebook.Tab', background=color(PANEL), foreground=color(MUTED),
                            bordercolor=trim, lightcolor=color(PANEL), darkcolor=color(PANEL),
                            borderwidth=0, padding=(18, 7), font=('Segoe UI', 10, 'bold'))
            style.map('TNotebook.Tab', background=[('selected', field), ('active', selected)],
                      foreground=[('selected', accent), ('active', '#fff1dd')],
                      bordercolor=[('selected', trim)])
            style.configure('TCombobox', bordercolor=trim, lightcolor=field, darkcolor=field,
                            borderwidth=1, padding=(8, 5))
            style.configure('TEntry', fieldbackground=field, foreground='#fff1dd',
                            bordercolor=trim, lightcolor=field, darkcolor=field)
            style.configure('TLabel', background=color(BG), foreground=color(MUTED))
            style.configure('Live.Treeview', bordercolor=color(PANEL), lightcolor=surface,
                            darkcolor=surface, borderwidth=0)
            style.configure('Live.Treeview.Heading', bordercolor=trim, lightcolor=field,
                            darkcolor=field, padding=(2, 5), relief='flat')  # text starts where the cells' text does
            for name in ('Vertical.TScrollbar', 'Horizontal.TScrollbar'):
                style.configure(name, background=selected, troughcolor=surface, arrowcolor=accent,
                                bordercolor=surface, lightcolor=selected, darkcolor=selected, arrowsize=11)
                style.map(name, background=[('active', trim), ('!disabled', selected)])
            style.configure('TSeparator', background=trim)

    def recolor_widget(self, widget, colors):
        keys = widget.keys()
        changes = {}
        for option in SKIN_COLOR_OPTIONS:
            if option in keys:
                value = str(widget.cget(option)).lower()
                if value in colors and colors[value] != value:
                    changes[option] = colors[value]
        if changes:
            widget.configure(**changes)

    def skin_widget_mapped(self, event):
        colors = self.skin_colors(self.skin)
        if colors and isinstance(event.widget, tk.Misc):
            self.recolor_widget(event.widget, colors)

    def change_skin(self, skin, *, persist=True):
        if skin not in SKIN_NAMES or skin == self.skin:
            return
        try:
            emblem = art_photo(self.root, skin + '-emblem.png')
            self.backdrop.set_skin(skin)
        except (OSError, tk.TclError):
            self.skin_choice.set(self.skin)
            if persist:
                self.status.set('This skin could not be loaded.')
            return
        previous, selected = self.skin_colors(self.skin), self.skin_colors(skin)
        colors = dict(selected)
        colors.update({value: selected.get(base, base) for base, value in previous.items()})
        self.skin = skin
        self.skin_choice.set(skin)
        self.skin_selector.configure(text='Skin · ' + SKIN_NAMES[skin])
        self.emblem = emblem
        self.update_lobby_emblem()
        self.configure_skin_styles()
        widgets = [self.root]
        while widgets:
            widget = widgets.pop()
            self.recolor_widget(widget, colors)
            widgets.extend(widget.winfo_children())
        if persist:
            from client_support import save
            try:
                self.skin_path.parent.mkdir(parents=True, exist_ok=True)
                save(self.skin_path, skin)
            except OSError:
                self.status.set('Skin changed. The preference could not be saved.')


    def show_lobby_controls(self, in_room):
        if self.lobby_layout == in_room:
            return
        self.lobby_layout = in_room
        if not in_room:
            self.close_mutators()
        self.set_entry_open(not in_room)
        if not in_room:
            self.open_live_list()

    def toggle_live_browser(self):
        self.set_entry_open(not self.entry_open)
        if self.entry_open:
            self.open_live_list()
        else:
            self.close_mutators()

    def set_entry_open(self, open_form):
        self.entry_open = open_form
        self.play_title.grid_remove()
        self.entry_toggle.grid_remove()
        if self.room is None:
            self.play_title.grid(row=0, column=0, sticky='w')
        else:
            self.entry_toggle.configure(text='Back to lobby' if open_form else 'Browse live matches')
            self.entry_toggle.grid(row=0, column=0, sticky='w')
        if open_form:
            self.room_card.pack_forget()
            self.room_actions.pack_forget()
            if not self.embedded:
                self.room_status.pack(side='bottom', fill='x', pady=(5, 0))
            self.play_dashboard.pack(fill='both', expand=True, after=self.play_strip, pady=(6, 0))
        else:
            self.play_dashboard.pack_forget()
            self.room_actions.pack(side='bottom', fill='x', pady=(10, 0))
            if not self.embedded:
                self.room_status.pack(side='bottom', before=self.room_actions, fill='x', pady=(5, 0))
            self.room_card.pack(fill='both', expand=True, pady=(8, 0))
        if self.retail_import_row is not None:
            if self.room is None:
                self.retail_import_row.grid()
            else:
                self.retail_import_row.grid_remove()

    def play_width(self, available):
        if self.embedded:
            return max(available, 1)
        return min(max(available - 4, 1), self.root.winfo_pixels('10.7i'))

    def layout_play_header(self, width=None):
        if self.embedded:
            self.play_strip.columnconfigure(0, weight=1, minsize=0)
            return
        available = self.lobby_panel.winfo_width() if width is None else width
        content = self.play_width(available) if self.entry_open else available
        self.play_strip.columnconfigure(0, minsize=max(0, content - self.play_actions.winfo_reqwidth() - 2))

    def set_play_entry_mode(self, mode):
        if self.play_entry_mode != mode:
            self.play_canvas.yview_moveto(0)
        self.play_entry_mode = mode
        self.layout_dashboard()

    def layout_dashboard(self, event=None):
        # Stack the sections when the visible work area cannot fit both columns.
        available = event.width if event is not None else self.play_canvas.winfo_width()
        width = self.play_width(available)
        self.play_canvas.itemconfigure(self.play_content, width=width)
        self.layout_play_header(available)
        if self.embedded:
            if self.play_entry_mode == 'create':
                self.play_title.configure(text='Create lobby')
            elif self.play_entry_mode == 'code':
                self.play_title.configure(text='Join by code')
            else:
                self.play_title.configure(text='Play')
        form_only = self.play_entry_mode in ('create', 'code')
        if form_only or (self.play_entry_mode == 'matches' and not self.embedded):
            self.play_sections.columnconfigure(0, weight=1)
            self.play_sections.columnconfigure(1, weight=0)
            self.play_sections.rowconfigure(1, weight=0)
            if self.play_entry_mode == 'matches':
                self.server_toolbar.grid()
                self.entry_panel.grid_remove()
                self.play_matches.grid(row=1, column=0, sticky='nsew', padx=0)
                return
            self.server_toolbar.grid_remove()
            self.play_matches.grid_remove()
            for row, field in self.play_entry_fields:
                show = row < 2 or (4 <= row <= 8 if self.play_entry_mode == 'create' else row >= 11)
                if show and (field is not self.mode_row or self.tdm_available):
                    field.grid()
                else:
                    field.grid_remove()
            self.entry_panel.grid(row=1, column=0, sticky='nsew', pady=0)
            if self.embedded:
                self.play_canvas.itemconfigure(self.play_content, height=0)
            return
        self.server_toolbar.grid()
        for _, field in self.play_entry_fields:
            if field is not self.mode_row or (self.tdm_available and self.room is None):
                field.grid()
        wide = width >= self.root.winfo_pixels('8.9i')
        self.play_sections.columnconfigure(0, weight=2 if wide else 1)
        self.play_sections.columnconfigure(1, weight=1 if wide else 0)
        self.play_sections.rowconfigure(1, weight=int(bool(self.embedded and wide)))
        self.play_matches.grid(row=1, column=0, sticky='nsew', padx=(0, 10 if wide else 0))
        self.entry_panel.grid(row=1 if wide else 2, column=1 if wide else 0, sticky='nsew',
                              pady=(0 if wide else 10, 0))
        if self.embedded:
            self.play_canvas.itemconfigure(self.play_content, height=0)
            self.queue_play_resize()

    def queue_play_resize(self):
        if self.embedded and self.play_resize_handle is None:
            self.play_resize_handle = self.schedule_ui(15, self.resize_embedded_dashboard)

    def resize_embedded_dashboard(self):
        self.play_resize_handle = None
        if self.play_canvas.winfo_viewable() and self.play_entry_mode not in ('create', 'code'):
            height = max(self.play_canvas.winfo_height(), self.play_sections.winfo_reqheight())
            if self.play_canvas.itemcget(self.play_content, 'height') != str(height):
                self.play_canvas.itemconfigure(self.play_content, height=height)

    def update_play_scrollbar(self, first, last):
        self.play_scrollbar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self.play_scrollbar.pack_forget()
        elif not self.play_scrollbar.winfo_manager():
            self.play_scrollbar.pack(side='right', fill='y', before=self.play_canvas)

    def bind_play_scroll(self, _event):
        if not getattr(self, 'play_scroll_binding', None):
            self.play_scroll_binding = self.root.bind('<MouseWheel>', self.scroll_play, add='+')

    def unbind_play_scroll(self, _event=None):
        if getattr(self, 'play_scroll_binding', None):
            self.root.unbind('<MouseWheel>', self.play_scroll_binding)
            self.play_scroll_binding = None

    def scroll_play(self, event):
        if (self.current_panel == 'lobbies' and self.entry_open and event.delta
                and not isinstance(event.widget, (ttk.Treeview, ttk.Combobox))):
            self.play_canvas.yview_scroll(-1 if event.delta > 0 else 1, 'units')

    def open_mutators(self):
        if not self.lobby_layout or not self.mutators_button.winfo_manager():
            return
        window = self.mutators_window
        if window.state() == 'withdrawn':
            self.mutator_feedback.set('')
            window.update_idletasks()
            width, height = window.winfo_reqwidth(), window.winfo_reqheight()
            x = max(0, self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2)
            y = max(0, self.root.winfo_rooty() + (self.root.winfo_height() - height) // 2)
            window.geometry(f'+{x}+{y}')
            window.deiconify()
        window.lift()
        window.focus_set()

    def close_mutators(self):
        if self.mutators_window.state() == 'withdrawn':
            return
        for child in self.mutators_window.winfo_children():
            if isinstance(child, tk.Toplevel):
                child.destroy()
        self.mutators_window.withdraw()
        if self.confirmed_speed_caps is not None:
            self.show_speed_caps(self.confirmed_speed_caps)

    def sync_mutators_window(self, editable):
        available = False
        for section, controls in self.mutator_sections:
            if any(control.winfo_manager() for control in controls):
                section.grid()
                available = True
            else:
                section.grid_remove()
        self.reset_mutators_button.configure(state='normal' if editable and available else 'disabled')
        if self.lobby_layout and available:
            self.mutators_button.grid()
        else:
            self.mutators_button.grid_remove()
            self.close_mutators()
        if editable:
            notice = ('Press Apply or Enter to set speed caps. Other changes apply immediately.'
                      if self.speed_caps_row.winfo_manager() else 'Changes apply immediately.')
        elif self.controls_busy:
            notice = 'Waiting for the server…'
        else:
            notice = 'The lobby leader can change mutators during setup.'
        self.mutator_hint.set(notice)

    def layout_play(self, event):
        width = event.width
        compact_sidebar = width + self.sidebar.winfo_width() < 1150
        self.resize_lobby_sidebar(compact_sidebar)
        for button, label in self.team_action_labels.items():
            button.configure(text=label if width >= 700 else ('Join team' if label.startswith('Join') else 'Move here'))
        self.room_status.configure(wraplength=max(width - 8, 1))
        self.layout_play_header(width)
        self.layout_room_actions(width)

    def layout_room_actions(self, width=None):
        if width is None:
            width = self.lobby_panel.winfo_width()
        buttons = [self.start_button, self.game_button, self.stop_button]
        if self.show_restart_action:
            buttons.append(self.restart_button)
        buttons.append(self.reset_button)
        if self.show_result_action:
            buttons.append(self.result_button)
        all_buttons = (*buttons, self.leave_button)
        wrap = sum(button.winfo_reqwidth() + 6 for button in all_buttons) + 16 > width
        key = (all_buttons, wrap)
        if key == self.room_action_layout:
            return
        self.room_action_layout = key
        for button in self.room_actions.grid_slaves():
            button.grid_forget()
        if self.room_action_spacer is not None:
            self.room_actions.columnconfigure(self.room_action_spacer, weight=0)
        for index, button in enumerate(buttons):
            row = int(wrap and index >= 3)
            button.grid(row=row, column=(index - 3 if row else index), sticky='w',
                        padx=(0, 6), pady=(4, 0) if row else 0)
        spacer = 3 if wrap else len(buttons)
        self.room_action_spacer = spacer
        self.room_actions.columnconfigure(spacer, weight=1)
        self.leave_button.grid(row=0, column=spacer+1, sticky='e')


    def resize_lobby_sidebar(self, compact):
        if compact == self.compact_sidebar:
            return
        self.compact_sidebar = compact
        self.sidebar.configure(width=198 if compact else 225)
        self.update_lobby_emblem()

    def update_lobby_emblem(self):
        emblem = self.emblem.subsample(2) if self.compact_sidebar else self.emblem
        self.lobby_emblem = emblem
        self.logo.configure(image=emblem, width=emblem.width(), height=emblem.height())
        self.backdrop.logo(self.logo, emblem)

    def label(self,parent,text,size=11,bold=False,color=TEXT,bg=BG):
        return tk.Label(parent,text=text,bg=bg,fg=color,font=('Segoe UI',size,'bold' if bold else 'normal'),anchor='w')

    def panel_heading(self, parent, text, size=27):
        if not self.embedded:
            self.label(parent, text, size, True).pack(anchor='w')
            return
        banner = MenuArt(parent, self.header_art, height=self.root.winfo_pixels('.64i'))
        banner.caption(text)
        banner.pack(fill='x', pady=(0, 8))

    def pack_page(self, panel, *, padx=32, pady=28):
        panel.pack(side='left', fill='both', expand=True, padx=18 if self.embedded else padx,
                   pady=12 if self.embedded else pady)

    def button(self, parent, text, command, primary=True, *, icon=None):
        sidebar = parent is getattr(self, 'sidebar', None)
        if getattr(self, 'embedded', False):
            return PhoenixButton(parent, text, command, primary, 'w' if sidebar else 'center', icon)
        return tk.Button(parent,text=text,command=command,bg=ACCENT if primary else '#263e52',fg=BG if primary else TEXT,
                         activebackground='#6ff0d4',relief='flat',padx=14 if sidebar else 10,
                         anchor='w' if sidebar else 'center',pady=7,font=('Segoe UI',10,'bold'))

    @property
    def controls_busy(self):
        starting = self.lobby_start
        return ((self.busy and not self.background_busy) or self.queued_action is not None
                or bool(starting and (starting.waiting or starting.cancelled.is_set())))

    def schedule_ui(self, delay, callback, *args):
        """Schedule a callback owned by this Starter window."""
        if self.closing:
            return

        def invoke():
            self.ui_timers.discard(handle)
            if not self.closing:
                callback(*args)

        handle = self.root.after_idle(invoke) if delay is None else self.root.after(delay, invoke)
        self.ui_timers.add(handle)

    def offer_desktop_shortcut(self):
        """Ask once per install to put a Phoenix Rising shortcut with the v3 icon on the desktop (#166)."""
        try:
            import starter_shortcut as shortcut
        except ImportError:
            return  # a package from before releases
        profile = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'Tribes3DirectStarter'
        try:
            desktop = shortcut.desktop_folder()
            if self.closing or not shortcut.should_offer(ROOT, profile, desktop):
                return
            pair = shortcut.channels(ROOT) != (None,)
            question = ('Create two Phoenix Rising shortcuts on your desktop?\n\n"Phoenix Rising" starts on '
                        'Stable (production servers). "Phoenix Rising (Test)" starts on Beta (test servers). '
                        'Both use this installation and leave your Stable/Beta choice in Settings as it is.'
                        if pair else 'Create a Phoenix Rising shortcut on your desktop?')
            answer = ask_yes_no('Phoenix Rising', question, parent=self.root)
            shortcut.remember(ROOT, profile, answer)
            if answer:
                shortcut.create_all(ROOT, desktop)
        except Exception as exc:  # never in the way of playing
            print('Desktop shortcut skipped:', exc)

    def show_release_progress(self, message):
        self.release_progress.configure(text=message)
        if not self.embedded and not self.release_progress.winfo_manager():
            self.release_progress.pack(side='bottom', fill='x', before=self.sidebar)

    def build_fullscreen_status(self):
        # FIX(fullscreen-lobby-report) #650
        # Depends on: phoenix_menu_panels shipping with the embedded menu on both platforms.
        from phoenix_menu_panels import build_fullscreen_status
        build_fullscreen_status(self, (PANEL, MUTED, ACCENT))

    def show_fullscreen_scene(self):
        self.current_panel = 'home'
        self.hide_inline_panels()
        for child in self.root.pack_slaves():
            if child is not self.fullscreen_status:
                child.pack_forget()

    def set_fullscreen_status_width(self, width):
        if width == self.fullscreen_status_width:
            return
        self.fullscreen_status_width = width
        for label in (self.fullscreen_server, self.fullscreen_activity):
            label.configure(wraplength=max(1, width - 24))

    def refresh_fullscreen_status(self):
        from phoenix_menu_panels import refresh_fullscreen_status
        refresh_fullscreen_status(self)

    def offer_release_switch(self, mismatch):
        """Offer once per release to switch to the client release this server runs (T3BackEndServer#190)."""
        needed = getattr(self, 'release_needed', None)
        if not needed or self.closing or getattr(self, 'release_offered', None) == needed:
            return
        self.release_offered = needed
        if not ask_yes_no('Server release', mismatch + '\n\nDownload only what that release needs and '
                          'restart Starter in it now? Your maps and settings are shared.', parent=self.root):
            return
        if self.closing or self.release_needed != needed:
            return

        from release_installs import STABLE
        from release_contract import parse_tag
        parsed = parse_tag(needed) if needed != STABLE else None
        name = f'{parsed[0]} {parsed[1]}' if parsed else 'the newest stable release'

        def install(report):
            return self.install_server_release(needed, report)

        def failed():
            self.release_offered = None

        if not self.start_release_switch(name, install, reconnect_server=self.release_server_id, failed=failed):
            self.release_offered = None
            self.show_release_progress('Starter is busy. Reconnect to retry the release switch.')

    def start_release_switch(self, name, install, *, reconnect_server=None, failed=None):
        """Install a release on a worker thread with progress at the bottom, then restart into it (#190, #154).

        ``install(report)`` returns the folder to start. False when Starter is busy and nothing started."""
        # #172: the download runs on a worker thread; it only records progress here, and this window reads it.
        state = {'done': 0, 'total': None, 'finished': False}

        def report(done, total):
            state.update(done=done, total=total)

        def work():
            try:
                return install(report), None
            except Exception as exc:
                return None, exc
            finally:
                state['finished'] = True

        def show():
            if self.closing or state['finished']:
                return
            total = state['total']
            if total is None:
                message = f'Checking which files you already have for {name}…'
            elif total == 0:
                message = f'All files for {name} are already here. Preparing it…'
            else:
                message = f'Downloading {name}: {state["done"]} of {total} files…'
            self.show_release_progress(message)
            self.schedule_ui(500, show)

        def switched(result):
            folder, error = result
            if error is None:
                self.show_release_progress(f'Starting {name}…')
                self.root.update_idletasks()
                try:
                    self.launch_switched_release(folder, reconnect_server)
                except Exception as exc:
                    error = exc
            if error is not None:
                if failed is not None:
                    failed()
                self.show_release_progress(f'Could not switch to {name}. {error}')
                return
            self.close()

        if not self.run_async(work, switched):
            return False
        self.show_release_progress(f'Preparing {name}…')
        self.schedule_ui(500, show)
        return True

    def native_releases(self):
        """Linux only: the in-game menu runs inside Proton, where only the native Starter can install a Linux
        release. It answers for the Windows installer and restarts into the release itself (ubuntu_menu)."""
        return getattr(self.embedded, 'releases', None)

    def install_server_release(self, needed, report):
        native = self.native_releases()
        if native is not None:
            return native.server_release(needed)
        from release_installs import switch_release
        return switch_release(ROOT, needed, progress=report)

    def launch_switched_release(self, folder, reconnect_server):
        if self.embedded:
            self.embedded.restart_after_exit(folder, reconnect_server)
            return
        from release_installs import launch_install
        launch_install(folder, reconnect_server=reconnect_server)

    def cancel_public_wait(self):
        # FIX(public-queue-pickup) #740: cancel when a competing action is accepted, before its worker runs.
        # Depends on: PublicCTFPanel keeping a cancellation handle until seat pickup completes.
        panel = getattr(self, 'public_panel', None)
        if panel is not None:
            panel.cancel_queue('You left the queue to join another match.')

    def run_async(self, work, success, *, background=False, joining=False):
        if self.closing:
            return False
        if self.busy and (not self.background_busy or background or self.queued_action is not None):
            return False
        if joining and not background:
            self.cancel_public_wait()
        if self.busy:
            self.queued_action = (work, success)
            self.render(self.room)
            return True
        self.busy = True
        self.background_busy = background
        if not background:
            self.render(self.room)
        def worker():
            try: self.messages.put((success,work(),None))
            except Exception as exc: self.messages.put((success,None,exc))
        threading.Thread(target=worker,daemon=True).start()
        return True

    def reset_copy_feedback(self):
        if self.copy_reset_handle is not None:
            self.root.after_cancel(self.copy_reset_handle)
            self.copy_reset_handle = None
        self.copy_code_button.configure(text='Copy lobby code')

    def copy_lobby_code(self):
        if self.room is None or self.closing:
            return
        self.reset_copy_feedback()
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.room['code'])
        except tk.TclError:
            self.status.set('Could not copy the lobby code. Please try again.')
            return
        self.copy_code_button.configure(text='Copied!')
        self.copy_reset_handle = self.root.after(2500,self.reset_copy_feedback)

    def watch_notice(self, value):
        key = str(value)

        def changed(*_args):
            handle = self.notice_timers.pop(key, None)
            if handle is not None:
                self.root.after_cancel(handle)
            if value.get() and not self.closing:
                self.notice_timers[key] = self.root.after(NOTICE_MS, expire)

        def expire():
            self.notice_timers.pop(key, None)
            busy = self.controls_busy and value is self.status
            if (value is getattr(self, 'map_status', None)
                    and getattr(self.map_sync, 'notice_active', False) is True):
                busy = True
            if busy:
                self.notice_timers[key] = self.root.after(1000, expire)
            else:
                value.set('')

        value.trace_add('write', changed)

    def poll(self):
        self.poll_handle=None
        if self.closing: return
        self.poll_lobby_start()
        try:
            name, error, retry = self.steam_messages.get_nowait()
        except queue.Empty:
            pass
        else:
            self.finish_steam_lookup(name, error, retry=retry)
        if self.map_sync is not None:
            target = getattr(self.map_sync, 'notice_target', None)
            current = not isinstance(target, tuple) or target == self.lobby_map_target
            notice = self.map_sync.status if current else ''
            progress = self.map_sync.progress if current else None
            # FIX(map-import-progress) #1106: one bar and line for the whole ZIP import, not the current map's step.
            # Depends on: map_archive_busy staying True until the import's complete() runs.
            if self.map_archive_busy and self.map_import is not None:
                snapshot = self.map_import.snapshot(self.map_sync.progress)
                left = time_left(snapshot['left'])
                notice = snapshot['text'] + (f' · {left}' if left else '')
                progress = (round(snapshot['fraction'] * 1000), 1000)
                self.render_map_import(snapshot)
            self.visible_map_progress = progress
            if (target, notice) != self.last_map_notice or progress is not None:
                self.last_map_notice = (target, notice)
                self.map_status.set(notice)
            if self.embedded and getattr(self, 'map_active', None) is not None:
                self.render_map_queue_progress()
            if progress is None:
                self.map_progress.pack_forget()
            elif not self.embedded:
                self.map_progress.configure(value=progress[0], maximum=progress[1])
                if not self.map_progress.winfo_manager():
                    self.map_progress.pack(side='bottom', fill='x', padx=26, pady=(0, 5))
        try:
            while True:
                self.access_messages.get_nowait()()
        except queue.Empty:
            pass
        completed = False
        try:
            while True:
                success,value,error = self.messages.get_nowait()
                self.busy = False
                self.background_busy = False
                completed = True
                if success is self.pending_mode_change:
                    self.pending_mode_change = None
                if error:
                    message = str(error)
                    if isinstance(error, CommunityConnectionError):
                        self.set_live_ping(None)
                        self.update_server_indicator(connected=False)
                    if self.map_inflight is not None:
                        if self.pending_map == self.map_inflight:
                            if isinstance(error, CommunityConnectionError):
                                self.map_retry_count += 1
                                self.map_retry_at = (time.monotonic() + self.map_retry_count
                                                     if self.map_retry_count < 3 else float('inf'))
                                message = ('Connection interrupted. Checking your map selection again…'
                                           if self.map_retry_count < 3 else
                                           'Map selection is unconfirmed. Choose the map again to retry.')
                            else:
                                self.pending_map = None
                        self.map_inflight = None
                    if isinstance(error, CommunityError) and error.code in ('lobby_missing', 'session_invalid'):
                        self.render(None)
                        if error.code == 'session_invalid' and message == LOBBY_REMOVED:
                            self.show_panel('live')
                            self.live_status.set(message)
                    self.status.set(message)
                    if self.mutators_window.state() != 'withdrawn':
                        self.mutator_feedback.set(message)
                    if self.browsing_live_matches():
                        self.live_status.set(str(error))
                    if (isinstance(error,CommunityError) and error.code in ('spectator_session_invalid','spectator_unavailable')
                            and self.watch_id is not None):
                        self.stop_watching()
                else:
                    success(value)
                    if self.closing:
                        return
        except queue.Empty:
            pass
        if self.queued_action is not None and not self.busy:
            work, success = self.queued_action
            self.queued_action = None
            self.run_async(work, success)
        self.flush_map_selection()
        self.flush_lobby_choices()
        if completed:
            self.render(self.room)
        if not self.game:
            self.last_game_state = None
        if self.game:
            try:
                state = self.game.snapshot()
                self.last_game_state = state
                previous_status=self.game_status
                self.game_status=state['status']
                restart = self.room.get('restart') if self.room else None
                if (isinstance(restart, dict) and restart.get('stage') in ('draining', 'starting', 'complete')
                        and state['status'] in ('starting', 'playing') and state.get('role') == 'player'
                        and state.get('matchId') == restart.get('matchId')
                        and self.game.stop_replaced_match(restart['matchId'])):
                    self.game_status = 'stopping'
                    state = dict(state, status='stopping', progress='Closing the previous match…')
                show_notice = not self.ignore_departed_game_notices or state.get('role') in ('spectator', 'public')
                if show_notice and state['status'] in ('starting','playing','stopping'):
                    self.status.set(state.get('progress') or {'starting':'Opening game…','playing':'Game connected.','stopping':'Closing game…'}[state['status']])
                    if self.watch_id is not None:
                        self.live_status.set(state.get('progress') or {'starting':'Opening spectator view…','playing':'Watching match.','stopping':'Closing spectator view…'}[state['status']])
                elif show_notice and state['error'] and state['error'] != self.last_game_error:
                    message = state['error']
                    if '[WinError 4551]' in message:
                        message = ('Windows App Control blocked a file (4551). '
                                   'Check Event Viewer for CodeIntegrity event 3077.')
                    elif self.room and self.room.get('phase') == 'ready' and state.get('role', 'player') == 'player':
                        message += ' Select Join game to retry. Check launcher.log and logs/connect-*.log for details.'
                    self.shown_game_error = message
                    self.status.set(message)
                elif show_notice and previous_status != self.game_status and state.get('progress'):
                    self.status.set(state['progress'])
                self.last_game_error = state['error']
                preparation=state.get('preparation')
                if show_notice and isinstance(preparation,dict):
                    error = preparation.get('error')
                    if not error or error != self.last_preparation_error:
                        self.preparation.set(error or preparation.get('progress') or '')
                    self.last_preparation_error = error
            except Exception as exc: self.status.set(str(exc))
        if self.room:
            self.refresh_lobby_bar()
        self.maybe_auto_join()
        if (self.map_sync is not None and self.map_sync.cleanup_requested.is_set()
                and not self.map_sync.lock.locked() and not self.busy and not self.room and self.watch_id is None
                and self.game_status in ('idle', 'stopped', 'finished', 'failed')):
            self.run_async(self.map_sync.cleanup_cached_maps, lambda _: None, background=True)
        self.render_live_controls()
        if self.current_panel == 'maps':
            self.refresh_map_states()
            self.render_map_controls()
        if not self.closing: self.poll_handle=self.root.after(150,self.poll)

    # FIX(settings-list-request) T3BackEndServer#1321
    # Depends on: community_transport marking a list that did not load with gameplaySettingsFailed.
    def take_settings(self, caps):
        """Use the settings list of a later capabilities reply, and give a waiting lobby the player's choices."""
        fresh = {key: caps[key] for key in ('gameplaySettings', 'gameplaySettingsFailed') if key in caps}
        kept = {key: value for key, value in self.caps.items() if key not in ('gameplaySettings', 'gameplaySettingsFailed')}
        if {**kept, **fresh} == self.caps:
            return
        self.caps = {**kept, **fresh}
        room = self.room
        self.render(room)
        if 'gameplaySettings' in fresh and room is not None and room['code'] == self.settings_wait:
            self.settings_wait = None
            self.want_lobby_choices(room, 'settings loaded')

    def set_capabilities(self, caps):
        self.caps = caps
        self.render_lobby_map_credit()
        self.refresh_map_columns()
        self.capabilities_loaded = True
        if self.map_sync is not None:
            self.map_sync.start(caps.get('mapFileSync'), session_version=caps.get('mapSessionSync'),
                                content_store=caps.get(CONTENT_STORE_CAPABILITY))
            if self.map_sync.session_enabled and self.maps_panel is not None:
                if self.map_index_rows is None and caps.get('maps'):
                    self.render_map_rows([
                        dict(row, state='Checking…', removable=False) for row in caps['maps']
                    ])
                self.refresh_maps()
        # Offer the connected server's release once its capabilities arrive (#181).
        from code_sets import describe, needed_code_set, running_release, server_release
        running, announced = running_release(ROOT), server_release(caps)
        needed = needed_code_set(running, announced)
        mismatch = describe(running, announced)
        if needed is not None:
            # #154: a server moves this install only within the player's chosen channel (Stable or Beta).
            import release_channel
            if not release_channel.follows(ROOT, needed):
                other = release_channel.label(release_channel.release_channel_of(needed) or 'stable')
                mismatch = (f'This server is on {other}; this Starter is on '
                            f'{release_channel.label(release_channel.chosen(ROOT))}. '
                            'Change the release channel in Settings to play here.')
                needed = None
        self.release_needed = needed
        self.status.set('Community service connected.' + (' ' + mismatch if mismatch else ''))
        self.update_server_indicator(connected=True)
        if mismatch and needed is not None:
            def offer_current_release():
                if self.release_needed == needed:
                    self.offer_release_switch(mismatch)

            self.schedule_ui(200, offer_current_release)
        self.render(self.room)
        self.render_live_controls()
        if self.room is None and caps.get('lobbyResumeEnabled') is True:
            def resumed(room):
                self.render(room)
                if room is None:
                    self.open_live_list()
                if self.current_panel == 'maps':
                    self.refresh_maps()
            self.run_async(self.lobby.resume, resumed)
        elif self.current_panel == 'maps':
            self.refresh_maps()
        elif self.current_panel == 'lobbies' or self.embedded:
            self.refresh_live_matches(background=True)

    def map_choice_id(self, label):
        for identity, choice in self.map_picker_labels.items():
            if choice == label:
                return identity
        # Earlier Starter drafts retain the catalog label, including across release switches. Labels may repeat
        # across games: an ambiguous label picks nothing rather than the wrong map.
        matches = [item['id'] for item in self.map_options if item['label'] == label]
        return matches[0] if len(matches) == 1 else None

    def choose_map(self):
        if self.room is None or self.pending_mode_change is not None:
            return
        selected = self.map_choice_id(self.map_name.get())
        if selected is None:
            self.status.set('Choose an available map.')
            return
        if self.room['phase'] != 'setup':
            return
        self.pending_map = (self.room['code'], selected)
        self.map_retry_count = 0
        self.map_retry_at = 0
        self.clear_match_messages()
        self.status.set('Applying map selection…')
        self.render(self.room)
        self.flush_map_selection()

    def flush_map_selection(self):
        if self.busy or self.closing or self.pending_map is None or time.monotonic() < self.map_retry_at:
            return
        selected = self.pending_map
        if self.room is None or self.room['code'] != selected[0] or self.room['phase'] != 'setup':
            self.pending_map = None
            return
        self.map_inflight = selected
        reconciling = self.map_retry_count > 0
        before = self.room
        def apply():
            # A lost reply does not mean the POST failed. Read back first;
            # resend only this idempotent map choice if it was not applied.
            room = self.lobby.action('state') if reconciling else None
            if room is None or room.get('map') != selected[1]:
                room = self.lobby.action('map', map=selected[1])
            if room.get('map') != selected[1]:
                raise CommunityError('The server did not confirm the selected map.')
            return room
        def applied(room):
            self.map_inflight = None
            if self.pending_map == selected:
                self.pending_map = None
                self.map_retry_count = 0
                self.map_retry_at = 0
                self.status.set('Map selected: ' + self.map_picker_labels.get(selected[1], selected[1]))
            self.render(room)
            self.want_lobby_choices(room, 'map', before)
        self.run_async(apply, applied)

    def refresh_steam_name(self, *, retry=False):
        loader = self.steam_name_loader
        if not loader or self.closing or self.warrior_name or self.steam_lookup_running:
            return
        if not retry and time.monotonic() < self.steam_lookup_at:
            return
        self.steam_lookup_running = True
        self.steam_lookup_at = time.monotonic() + 60
        results = self.steam_messages

        def worker():
            try:
                name = display_name(loader())
            except Exception as exc:
                reason = getattr(exc, 'reason', type(exc).__name__)
                logging.getLogger(__name__).warning('Steam name lookup failed (%s): %s', reason, exc)
                results.put((None, str(exc), retry))
            else:
                results.put((name, None, retry))

        # Keep the short-lived worker alive through close so subprocess.run can reap the probe.
        threading.Thread(target=worker, name='steam-persona', daemon=False).start()

    def finish_steam_lookup(self, name, error, *, retry):
        previous_notice = self.steam_name_notice()
        self.steam_lookup_running = False
        self.steam_lookup_error = error
        if error is None:
            if name != self.steam_name:
                self.steam_name = name
                try:
                    save_local_name(self.steam_name_path, name)
                except OSError as exc:
                    logging.getLogger(__name__).warning('Could not save the Steam name cache: %s', exc)
            if not self.warrior_name:
                self.name.set(name)
                if self.status.get() == previous_notice:
                    self.status.set('Steam name ready.')
            return
        if self.warrior_name:
            return
        if not self.steam_name:
            self.status.set(self.steam_name_notice())
        if not retry:
            self.steam_retry_handle = self.root.after(2500, self.retry_steam_lookup)

    def retry_steam_lookup(self):
        self.steam_retry_handle = None
        self.refresh_steam_name(retry=True)

    def steam_name_notice(self):
        message = self.steam_lookup_error or 'Looking up your Steam name.'
        return message + ' You can set a Warrior Name in Settings.'

    def player_name_for_action(self):
        if not self.steam_name_loader:
            return display_name(self.name.get().strip())
        if self.warrior_name:
            return self.warrior_name
        self.refresh_steam_name()
        if self.steam_name:
            return self.steam_name
        raise SteamIdentityError(self.steam_name_notice())

    def save_warrior_name(self, value):
        name = display_name(value).strip() if value.strip() else ''
        save_local_name(self.warrior_name_path, name)
        self.warrior_name = name
        self.name.set(name or self.steam_name)
        if name and self.status.get() == self.steam_name_notice():
            self.status.set('Warrior Name saved.')
        if self.steam_retry_handle is not None:
            self.root.after_cancel(self.steam_retry_handle)
            self.steam_retry_handle = None
        if not name:
            self.steam_lookup_at = 0
            self.refresh_steam_name()

    def clear_match_messages(self):
        if self.status.get() == self.shown_game_error:
            self.status.set('')
        if self.preparation.get() == self.last_preparation_error:
            self.preparation.set('')

    def render(self, room):
        previous, current = self.room or {}, room or {}
        if ((previous.get('code'), previous.get('map'), previous.get('phase'))
                != (current.get('code'), current.get('map'), current.get('phase'))):
            self.clear_match_messages()
        if previous.get('code') != current.get('code'):
            self.close_mutators()
            self.status.set('')
            self.preparation.set('')
            if self.map_sync is not None:
                self.last_map_notice = (getattr(self.map_sync, 'notice_target', None), self.map_sync.status)
                self.map_status.set('')
                self.visible_map_progress = None
                self.map_progress.pack_forget()
            if previous.get('code'):
                self.ignore_departed_game_notices = True
            self.reset_copy_feedback()
        # FIX(lobby-pass-lead) #1054: the lobby keeps its settings when the lead moves, also when it comes back.
        # Depends on: flush_lobby_choices putting every saved choice back only in choices_code, this player's own lobby.
        if room and not leads_lobby(room) and self.choices_code == room.get('code'):
            self.choices_code = None
        became_leader = (room and previous.get('code') == room.get('code') and leads_lobby(room)
                         and not self.led_lobby)
        self.led_lobby = bool(room) and leads_lobby(room)
        if became_leader:
            self.status.set('You are the lobby leader now.')
        self.room = room
        starting = self.lobby_start
        if starting and starting.seat and not starting.waiting and not starting.cancelled.is_set():
            match = current.get('match') or {}
            if not room or match.get('status') in ('ready', 'stopped', 'ended', 'failed'):
                self.lobby_start = starting = None
        creating = starting is not None and starting.seat is None
        self.lobby_create_button.configure(text='Cancel' if creating else 'Create lobby',
                                           command=self.cancel_lobby_start if creating else self.create)
        cancelling_match = starting is not None and starting.seat is not None
        self.leave_button.configure(text='Cancel' if cancelling_match else 'Exit lobby',
                                    command=self.cancel_lobby_start if cancelling_match else self.exit_lobby)
        if self.stop_setup_match is not None and owned_lobby_match(room) != self.stop_setup_match:
            self.stop_setup_match = None
        if previous.get('code') and room is None and self.current_panel != 'lobbies':
            self.show_panel('lobbies')
        if self.map_sync is not None and self.caps.get('mapSessionSync') == SESSION_VERSION:
            target = None
            if (room and room.get('phase') in ('setup', 'starting', 'ready')
                    and valid_sha(room.get('contentHash')) and valid_sha(room.get('manifestHash'))):
                target = (room['map'], room['contentHash'], room['manifestHash'])
            if target != self.lobby_map_target:
                self.lobby_map_target = target
                self.map_sync.prefetch(target)
        result = match_result_for(room)
        self.show_result_action = result is not None
        in_room = room is not None
        self.show_lobby_controls(in_room)
        self.copy_code_button.configure(state='normal' if in_room else 'disabled')
        phase = room['phase'] if in_room else None
        leader = in_room and any(p['id']==room['playerId'] and p['leader'] for p in room['players'])
        restart = room.get('restart') if in_room else None
        restarting = isinstance(restart, dict) and restart.get('stage') in ('countdown', 'draining', 'starting')
        can_restart = leader and self.caps.get('matchRestartEnabled') is True and phase in (
            'starting', 'ready', *FINISHED_MATCH_PHASES)
        self.show_restart_action = can_restart
        self.restart_button.configure(state='normal' if can_restart and not restarting and not self.controls_busy else 'disabled')
        self.layout_room_actions()
        setup = in_room and phase=='setup'
        if not setup or not leader or self.pending_map is not None and self.pending_map[0] != room['code']:
            self.pending_map = None
        self.allow_spectators.set(room.get('allowSpectators',True) if in_room else True)
        if in_room and self.caps.get('spectateEnabled') is True:
            self.spectator_toggle.grid()
        else:
            self.spectator_toggle.grid_remove()
        for widget in (self.name_entry, self.code_entry, self.paste_code_button,
                       self.lobby_create_button, self.join_button):
            widget.configure(state='disabled' if in_room or self.controls_busy else 'normal')
        if creating:
            self.lobby_create_button.configure(state='disabled' if starting.cancelling else 'normal')
        if self.steam_name_loader and not in_room and not self.controls_busy:
            self.name_entry.configure(state='readonly', readonlybackground=self.skin_color('#20374a'))
        if self.caps.get('privateLobbyAdmission') is True:
            self.lobby_lock.grid()
            self.lobby_lock.configure(state='disabled' if in_room or self.controls_busy else 'normal')
        else:
            self.lobby_lock.grid_remove()
        lock_active = phase in ('starting', 'ready') and room.get('locked') is True
        room_mode = room.get('matchMode', CAPTURE_THE_FLAG) if in_room else CAPTURE_THE_FLAG
        room_mode_label = MATCH_MODE_LABELS.get(room_mode, MATCH_MODE_LABELS[CAPTURE_THE_FLAG])
        title = ('Lobby  '+room['code']+'  ·  '+room_mode_label+('  ·  Locked' if lock_active else '')
                 if in_room else 'Not in a lobby')
        if self.room_heading.get() != title:
            self.room_heading.set(title)
        refusal = self.start_refusal
        if refusal is not None and (not in_room or (room.get('code'), room.get('map'), room.get('phase'))
                                    != (refusal['room'], refusal['map'], 'setup')):
            self.start_refusal = None
        if cancelling_match and (starting.waiting or starting.cancelled.is_set()):
            self.phase.set(starting.caption())
        else:
            self.phase.set(self.lobby_bar_text(room))
        available=room.get('availableMaps') if in_room else self.caps.get('maps')
        if available is None: available=options(LEGACY_MAPS)
        waiting_for_map = lobby_waiting_for_map(room)
        modes = self.caps.get('lobbyModes')
        ctf = MATCH_MODE_LABELS[CAPTURE_THE_FLAG]
        selectable = map_details.create_mode_labels(modes) if map_details else [ctf]
        self.tdm_available = bool(set(selectable) - {ctf})
        if self.create_mode.get() not in selectable:
            self.create_mode.set(next(iter(selectable), ''))
        self.mode_combo.configure(values=selectable, state='disabled' if in_room or self.controls_busy else 'readonly')
        if self.tdm_available and not in_room:
            self.mode_row.grid()
        else:
            self.mode_row.grid_remove()
        if not in_room and map_details:
            available = map_details.for_mode(available, modes, mode_code(self.create_mode.get()))
        try:
            dynamic = self.caps.get('mapFileSync') == CATALOG_VERSION
            if waiting_for_map:
                labels = {}
            elif not in_room and not selectable:
                if not creating:
                    self.lobby_create_button.configure(state='disabled')
                labels = {}
            else:
                labels = (read_server_map_options if dynamic else read_options)(available)
            if in_room and not waiting_for_map and room['map'] not in labels:
                raise ValueError('The selected map is outside the lobby catalog.')
        except ValueError:
            self.map_combo.configure(state='disabled')
            self.start_button.configure(state='disabled')
            self.game_button.configure(state='disabled')
            self.leave_button.configure(state='normal' if in_room and not self.controls_busy else 'disabled')
            if self.gameplay_dialog is not None:
                self.gameplay_dialog.window.destroy()
            self.status.set('Unsupported server map catalog. Update the community client.')
            return
        previous_label = self.create_map_name.get()
        selection = self.map_choice_id(previous_label)
        self.map_options = sorted(available, key=lambda item: item['label'].casefold())
        self.map_picker_labels = map_details.picker_labels(labels, self.caps) if map_details is not None else labels
        if selection not in labels:
            selection = self.map_choice_id(previous_label)
        if selection is not None or self.capabilities_loaded or not previous_label:
            new_label = self.map_picker_labels.get(selection, next(iter(self.map_picker_labels.values()), ''))
            if new_label != previous_label:
                self.create_map_name.set(new_label)

        choices = tuple(sorted(self.map_picker_labels.values(), key=str.casefold))
        self.entry_map.configure(values=choices, height=min(18, len(choices)),
                                 state='readonly' if choices and not in_room and not self.controls_busy
                                 and (self.tdm_available or self.caps.get('mapSessionSync') == SESSION_VERSION) else 'disabled')
        map_editable = setup and leader and choices and self.pending_mode_change is None
        self.map_combo.configure(values=choices, height=min(18, len(choices)),
                                 state='readonly' if map_editable else 'disabled')
        self.map_combo.configure(textvariable=self.map_name if in_room else self.create_map_name)
        if not in_room:
            self.map_combo.configure(state=self.entry_map.cget('state'))
        if in_room:
            if self.pending_map and self.pending_map[1] not in labels:
                self.pending_map = None
            selected = self.pending_map[1] if self.pending_map else room['map']
            self.map_name.set('' if waiting_for_map else self.map_picker_labels[selected])
        editable = setup and leader and not self.controls_busy and self.pending_map is None
        self.spectator_toggle.configure(state='normal' if editable else 'disabled')
        self.render_match_rules(room, editable)
        self.sync_mutators_window(editable)
        if leader and room.get('kickEnabled') is True:
            self.kick_button.grid()
            self.kick_button.configure(state='disabled' if self.controls_busy else 'normal')
        else:
            self.kick_button.grid_remove()
        if leader and room.get('passLeadEnabled') is True:
            self.pass_lead_button.grid()
            self.pass_lead_button.configure(state='disabled' if self.controls_busy else 'normal')
        else:
            self.pass_lead_button.grid_remove()
        self.render_grace(room, leader)
        self.render_switch(room)
        self.render_rosters(room)
        self.render_sides(room, editable)
        self.render_room_mode(room if in_room else None, editable, selectable)
        for widget in (self.blue_button,self.red_button): widget.configure(state='normal' if setup and not self.controls_busy else 'disabled')
        for widget in (self.move_blue,self.move_red): widget.configure(state='normal' if setup and leader and not self.controls_busy else 'disabled')
        can_start = (editable and not cancelling_match and self.caps.get('matchStartEnabled')
                     and match_start_wait_message(room) is None)
        self.start_button.configure(state='normal' if can_start else 'disabled')
        match_finished = result and result['matchId'] == (room.get('match') or {}).get('id')
        join_pending = in_room and (room.get('match') or {}).get('status') == 'starting'
        can_join = (in_room and phase == 'ready' and not join_pending and not restarting
                    and not match_finished and not self.controls_busy
                    and self.pending_map is None and self.caps.get('gameClientReady'))
        self.game_button.configure(state='normal' if can_join else 'disabled')
        can_stop = (leader and phase in ('starting', 'ready') and not self.controls_busy
                    and self.stop_setup_match is None and (not restarting or restart.get('replacementMatchId')))
        self.stop_button.configure(state='normal' if can_stop else 'disabled')
        self.reset_button.configure(state='normal' if leader and not restarting and phase in ('stopped','ended','failed') else 'disabled')
        can_leave = not starting.cancelling if cancelling_match else in_room and not self.controls_busy
        self.leave_button.configure(state='normal' if can_leave else 'disabled')
        # Preparation has no match endpoint or player profile. Start it as soon
        # as the service confirms support, while the player is choosing a lobby.
        if self.capabilities_loaded and self.caps.get('gameClientReady') and self.map_sync is None:
            try:
                if not self.game:self.game=self.game_factory(self.lobby)
                prepare=getattr(self.game,'prepare',None)
                if prepare:prepare()
            except Exception as exc:
                self.preparation.set('Game preparation: '+str(exc))

    def result_table(self, result):
        """Every player's line, blue first: (team, values in the order of SCOREBOARD_COLUMNS)."""
        rows = []
        for player in sorted(result['players'], key=lambda row: (row['team'], row['name'].casefold())):
            stats = player['stats']
            minutes, seconds = divmod(int(stats['flagHeldSeconds']), 60)
            rows.append((player['team'], (player['name'], team_name(player['team']),
                                          *[stats[key] for key, _, _ in SCOREBOARD_COLUMNS[2:-1]],
                                          f'{minutes}:{seconds:02d}')))
        return rows

    def result_heading(self, result):
        return self.lobby.map_label(result['map']) or result['map'], score_line(result['scores'])

    # FIX(game-drawn-results) #1179: in the in-game menu the game draws the results, so an OBS game capture records them
    # and no second window of the Starter can wait for the game.
    # Depends on: GameBoard.show() answering False once the game can't; the Classic Starter having no board.
    def show_match_result(self, result):
        if result is None:
            return
        board = getattr(self.embedded, 'board', None)
        if board is None or not self.draw_match_result(board, result):
            self.open_result_window(result)

    def draw_match_result(self, board, result):
        from phoenix_menu_panels import requested_page

        page = requested_page(self.embedded.request)
        if page == 'match':
            # In play the game draws no board. The roster page has the pause menu to draw it on.
            print('Match results open in a window: a match is running.', flush=True)
            return False
        title, score = self.result_heading(result)
        rows, size = self.result_table(result), 12
        pages = max(1, -(-len(rows) // size))
        height = min(size, len(rows))
        blank = None, (' ',) * len(SCOREBOARD_COLUMNS)
        view = self.drawn_result = [0]  # the page shown
        key = 'the match results', result['matchId']

        def close():
            if self.drawn_result is view:
                self.drawn_result = None
            if board.key == key:
                board.close()

        def turn(step):
            view[0] = (view[0] + step) % pages
            refresh(False)

        def refresh(again=True):
            if self.drawn_result is not view:
                return
            if requested_page(self.embedded.request) not in (page, None):
                return close()  # the player chose another page or joined a match
            # The vote comes first. The results return after it.
            if board.key in (None, key):
                part = rows[view[0] * size:(view[0] + 1) * size]
                part += [blank] * (height - len(part))
                turns = [('Previous', False, lambda: turn(-1)), ('Next', False, lambda: turn(1))] if pages > 1 else []
                note = score + (f' · Page {view[0] + 1} of {pages}' if pages > 1 else '')
                if not board.show(key, title, note, [*turns, ('Close', False, close)], on_escape=close, rows=part,
                                  columns=[(heading, width) for _, heading, width in SCOREBOARD_COLUMNS] if rows else ()):
                    drawn = board.answered
                    close()
                    # A game that drew them and then fell silent is busy, and a new window could wait for it (#1125).
                    if not drawn:
                        self.open_result_window(result)
                    return
            if again:
                self.schedule_ui(200, refresh)

        if board.key == key:
            board.close()
        refresh()
        return True

    def open_result_window(self, result):
        if self.result_window is not None and self.result_window.winfo_exists():
            self.result_window.destroy()
        window = self.result_window = tk.Toplevel(self.root)
        window.title('Match results')
        window.configure(bg=BG)
        window.transient(self.root)
        window.bind('<Escape>', lambda _event: window.destroy())
        content = tk.Frame(window, bg=BG, padx=20, pady=18)
        content.pack(fill='both', expand=True)
        title, score = self.result_heading(result)
        self.label(content, title, 20, True).pack(anchor='w')
        self.label(content, score, 15, True).pack(anchor='w', pady=(2, 14))
        if result['players']:
            body = tk.Frame(content, bg=PANEL)
            body.pack(fill='both', expand=True)
            keys = tuple(key for key, _, _ in SCOREBOARD_COLUMNS)
            board = ttk.Treeview(body, columns=keys, show='headings', style='Live.Treeview',
                                 height=min(12, len(result['players'])))
            for key, heading, width in SCOREBOARD_COLUMNS:
                align = 'w' if key == 'name' else 'center'
                board.heading(key, text=heading, anchor=align)
                board.column(key, width=width, minwidth=48, anchor=align)
            board.tag_configure('blue', foreground='#78b8ff')
            board.tag_configure('red', foreground='#ff9393')
            scroll = ttk.Scrollbar(body, orient='vertical', command=board.yview)
            board.configure(yscrollcommand=scroll.set)
            scroll.pack(side='right', fill='y')
            board.pack(side='left', fill='both', expand=True)
            for team, values in self.result_table(result):
                board.insert('', 'end', values=values, tags=(team,))
        self.button(content, 'Close', window.destroy, False).pack(anchor='e', pady=(12, 0))

    def create(self):
        def created(room):
            if 'locked' in options or self.lock_lobby.get():
                self.remember_lobby_access('locked', options.get('locked', True), room, creating=True)
            self.render(room)
            self.show_panel('lobbies')
            # FIX(lobby-choices-kept) #826: a host may give new lobbies its own defaults, so nothing here may depend on
            # what the new lobby holds. Depends on: remember_lobby_edit saving every confirmed change of the leader.
            if lobby_setup_leader(room) and len(room['players']) == 1:
                self.choices_code = room['code']
                self.want_lobby_choices(room, 'new lobby')
        selected = self.map_choice_id(self.create_map_name.get())
        options = {'map_id': selected} if selected and self.caps.get('mapSessionSync') == SESSION_VERSION else {}
        code = mode_code(self.create_mode.get())
        if code != CAPTURE_THE_FLAG:
            options.update(mode=code, map_id=selected)
        if self.caps.get('privateLobbyAdmission') is True:
            options['locked'] = self.lock_lobby.get()
        if self.caps.get('lobbyStartCancellation') is not True:
            return self.enter_lobby(lambda name: self.lobby.create(name, **options), success=created)
        if self.controls_busy or self.closing or self.room is not None:
            return
        start = LobbyStart(self.lobby, None)

        def request(name):
            if not start.cancelled.is_set():
                return start.lobby.request_lobby_creation(name, start.request_id, **options)

        self.enter_lobby(request, success=lambda response: created(start.lobby.accept_lobby_creation(response)),
                         dispatch=lambda work, success: self.begin_lobby_start(start, work, success))

    def lobby_start_worker(self, start, work, completed, *, cancel=False):
        def worker():
            try:
                result = work()
            except Exception as exc:
                self.lobby_start_messages.put((start, completed, None, exc, cancel))
            else:
                self.lobby_start_messages.put((start, completed, result, None, cancel))
        threading.Thread(target=worker, daemon=True).start()

    def lobby_bar_text(self, room):
        """The lobby bar from the current state alone (#934): match_start_line while a match starts, failed to
        start or stopped; match_phase_text for everything else."""
        if not room:
            return match_phase_text(room)
        match = room.get('match')
        origin = None
        if isinstance(match, dict) and isinstance(match.get('id'), str):
            origin = self.match_origins.setdefault(match['id'], time.monotonic())
        has_team = any(p.get('id') == room.get('playerId') and p.get('team') in ('blue', 'red')
                       for p in room.get('players') or ())
        match_id = match.get('id') if isinstance(match, dict) else None
        # The automatic join (maybe_auto_join) is due for this match and nothing blocks it, or it is running.
        join_pending = has_team and match_id is not None and (
            self.joining_match == match_id
            or (match_id != self.join_attempted_match and not self.auto_join_blocked()))
        failure = self.join_failure
        join_error = failure[1] if failure and failure[0] == match_id else None
        line = start_line(room, self.last_game_state, refusal=self.start_refusal, origin=origin,
                          now=time.monotonic(), has_team=has_team, join_pending=join_pending, join_error=join_error)
        return line or match_phase_text(room)

    def refresh_lobby_bar(self):
        """Tick the lobby bar between room updates, only when its text changed."""
        starting = self.lobby_start
        if starting is not None and starting.seat is not None and (starting.waiting or starting.cancelled.is_set()):
            return
        text = self.lobby_bar_text(self.room)
        if self.phase.get() != text:
            self.phase.set(text)

    def begin_lobby_start(self, start, work, completed):
        if self.lobby_start is not None:
            return
        self.cancel_public_wait()
        self.lobby_start = start
        self.start_refusal = None
        self.render(self.room)
        self.status.set('Creating lobby…' if start.seat is None else 'Starting match…')
        self.lobby_start_worker(start, work, completed)

    def cancel_lobby_start(self):
        start = self.lobby_start
        if start is None or start.cancelling:
            return
        start.cancelled.set()
        start.cancelling = True
        self.render(self.room)
        self.status.set('Cancelling…')
        self.lobby_start_worker(start, lambda: start.lobby.cancel_lobby_start(start.request_id, start.seat),
                                None, cancel=True)

    def poll_lobby_start(self):
        pending = self.lobby_start
        if pending and pending.seat and pending.waiting and not pending.cancelled.is_set():
            caption = pending.caption()
            if self.phase.get() != caption:
                self.phase.set(caption)
        while True:
            try:
                start, completed, response, error, cancel = self.lobby_start_messages.get_nowait()
            except queue.Empty:
                return
            if self.lobby_start is not start or (start.cancelled.is_set() and not cancel):
                continue
            if cancel:
                start.cancelling = False
                if error is not None:
                    self.render(self.room)
                    self.status.set(f'Cancellation is unconfirmed. Select Cancel to retry. {error}')
                    continue
                if start.seat is not None and (start.lobby.code, start.lobby.token,
                                               start.lobby.player_id) == start.seat:
                    start.lobby.code = start.lobby.token = start.lobby.player_id = None
                self.lobby_start = None
                self.render(None)
                self.show_panel('lobbies')
                self.status.set('Cancelled. Choose a server or create another lobby.')
                continue
            start.waiting = False
            if error is None:
                match = response.get('match') if isinstance(response, dict) else None
                if start.seat is not None and isinstance(match, dict) and isinstance(match.get('id'), str):
                    self.match_origins[match['id']] = start.started_at
                try:
                    completed(response)
                except CommunityError as exc:
                    error = exc
            if error is not None:
                if isinstance(error, CommunityConnectionError):
                    # A lost reply cannot tell us whether a room or match was allocated.
                    start.cancelled.set()
                    self.render(self.room)
                    self.status.set(f'{error} Select Cancel to clear the pending start.')
                    continue
                self.lobby_start = None
                if isinstance(error, CommunityError) and error.code in ('lobby_missing', 'session_invalid'):
                    start.lobby.code = start.lobby.token = start.lobby.player_id = None
                    self.render(None)
                    self.status.set(str(error))
                elif start.seat is not None and self.room and self.room.get('phase') == 'setup':
                    # A refused start shows on the lobby bar until the next start or a lobby, map or phase change.
                    self.start_refusal = {'text': str(error), 'room': self.room.get('code'),
                                          'map': self.room.get('map')}
                    if self.status.get() == 'Starting match…':
                        self.status.set('')
                    self.render(self.room)
                else:
                    self.render(self.room)
                    self.status.set(str(error))
            elif start.seat is None:
                self.lobby_start = None
                self.render(self.room)

    def paste_lobby_code(self, _event=None):
        if self.code_entry.cget('state') == 'disabled':
            return 'break'
        try:
            value = self.root.clipboard_get()
        except tk.TclError:
            value = ''
        code = normalize_lobby_code(value)
        if code is None:
            self.status.set('Clipboard does not contain a valid lobby code.')
        else:
            self.code.set(code)
            self.code_entry.icursor(tk.END)
        return 'break'

    def open_lobby_code_menu(self, event):
        if self.code_entry.cget('state') != 'disabled':
            try:
                self.code_menu.tk_popup(event.x_root, event.y_root)
            finally:
                self.code_menu.grab_release()
        return 'break'

    def join(self):
        code = normalize_lobby_code(self.code.get())
        if code is None:
            self.status.set('Enter a valid six-character lobby code.')
            return
        self.code.set(code)
        self.enter_lobby(lambda name: self.lobby.join(code,name))

    def enter_lobby(self, operation, success=None, *, dispatch=None):
        finished = success or self.render
        submit = dispatch or (lambda work, done: self.run_async(work, done, joining=True))
        if self.steam_name_loader and not self.warrior_name and not self.steam_lookup_running:
            cached_name = self.steam_name

            def enter_with_latest_name():
                try:
                    name = display_name(self.steam_name_loader())
                except (OSError, ValueError):
                    if not cached_name:
                        raise
                    name = cached_name
                return name, operation(name)

            def entered(result):
                name, room = result
                self.finish_steam_lookup(name, None, retry=False)
                finished(room)

            submit(enter_with_latest_name, entered)
            return
        try:
            name = self.player_name_for_action()
        except (ValueError, SteamIdentityError) as exc:
            self.status.set(str(exc))
            return
        submit(lambda: operation(name), finished)

    def advance_stop_setup(self):
        # Reset only the acknowledged stop's lobby and match after a terminal
        # state is read. The server still enforces its cleanup and leader checks.
        if (self.stop_setup_match is not None and not self.busy and self.queued_action is None
                and self.reset_button.cget('state') == 'normal'):
            self.call_action('reset')

    def call_action(self,operation,**data):
        if operation == 'leave':
            return self.exit_lobby()
        if operation == 'start':
            if self.pending_map is not None:
                self.status.set('Wait for the selected map to be confirmed.')
                return
            if start_wait := match_start_wait_message(self.room):
                self.status.set(start_wait)
                return
        if operation in ('rules', 'spectators'):
            self.mutator_feedback.set('')
        stop_target = owned_lobby_match(self.room) if operation == 'stop' else None
        station_room = self.room if operation == 'rules' and 'stationVehicles' in data else None
        before = self.room

        def work():
            if station_room is not None:
                self.stations.check_selection(station_room)
            # A lobby refresh can report cleanup before a queued click is sent.
            if operation == 'start' and (start_wait := match_start_wait_message(self.room)):
                raise CommunityError(start_wait)
            if stop_target is not None and owned_lobby_match(self.room) != stop_target:
                raise CommunityError('The selected match changed. Check the lobby before stopping it.')
            return self.lobby.action(operation,**data)
        messages = {
            'start': 'Starting match…', 'stop': 'Stopping match…',
            'reset': 'Setting up the lobby…',
        }
        if operation not in messages:
            def completed(room):
                if operation in ('rules', 'spectators') and lobby_setup_leader(room):
                    self.remember_lobby_edit(room, operation, data, before)
                    if 'speedCaps' in data.get('preset', data):
                        self.confirmed_speed_caps = None
                self.render(room)
                if operation == 'mode':
                    self.want_lobby_choices(room, 'mode', before)
            if operation == 'mode':
                if self.pending_mode_change is None:
                    # Keep the map choices tied to the confirmed mode through a queued request or error.
                    self.pending_mode_change = completed
                    if not self.run_async(work, completed):
                        self.pending_mode_change = None
            else:
                self.run_async(work, completed if operation in ('rules', 'spectators') else self.render)
            return

        def completed(room):
            if operation == 'stop':
                self.stop_setup_match = stop_target
            self.render(room)
            if operation == 'start':
                # The lobby bar carries the start from here (#934); clear only the text this start wrote.
                if self.status.get() == 'Starting match…':
                    self.status.set('')
            else:
                self.status.set(match_phase_text(room))
            self.advance_stop_setup()

        if operation == 'start' and self.caps.get('lobbyStartCancellation') is True:
            if self.controls_busy or self.closing or self.lobby_start is not None:
                return
            lobby = self.lobby
            start = LobbyStart(lobby, (lobby.code, lobby.token, lobby.player_id))
            self.clear_match_messages()
            self.begin_lobby_start(start, start.request_match, completed)
            return
        if self.run_async(work, completed):
            if operation == 'reset':
                self.stop_setup_match = None
            self.clear_match_messages()
            self.status.set(messages[operation])

    def exit_lobby(self, *, on_switch=None):
        if self.room is None or self.controls_busy or self.closing:
            return False
        code = self.room['code']
        game = self.game

        def leave():
            cleanup_error = None
            if game is not None:
                try:
                    state = game.snapshot()
                    if (state.get('role', 'player') == 'player'
                            and state['status'] in ('starting', 'playing', 'stopping')):
                        if on_switch is not None:
                            return 'Leave your game before switching servers.'
                        game.stop()
                except (OSError, CommunityError) as exc:
                    cleanup_error = str(exc)
                    if on_switch is not None:
                        return f'Could not verify that the game has closed. {cleanup_error}'
            try:
                self.lobby.action('leave')
                confirmed = True
            except (OSError, CommunityError) as exc:
                if on_switch is not None:
                    # The transport normally handles an acknowledged leave or a seat already gone.
                    return f'Could not leave the current lobby. {exc}'
                confirmed = getattr(exc, 'code', None) in ('lobby_missing', 'session_invalid')
            finally:
                if on_switch is None:
                    # Ordinary Exit Lobby also clears this device after an unconfirmed leave.
                    with self.lobby.lock:
                        if self.lobby.code == code:
                            self.lobby.code = self.lobby.token = self.lobby.player_id = None
            if on_switch is not None:
                return None
            message = 'Left lobby.' if confirmed else 'Lobby closed on this device. Server confirmation is unavailable.'
            return f'{message} Game cleanup: {cleanup_error}' if cleanup_error else message

        def completed(error):
            if error is None:
                self.render(None)
            on_switch(error)

        if not self.run_async(leave, completed if on_switch is not None else self.status.set):
            return False
        if on_switch is None:
            self.render(None)
            self.status.set('Closing lobby on this device…')
        return True

    def restart_match(self):
        if self.room is None or self.restart_button.cget('state') != 'normal':
            return
        match = self.room.get('match')
        if not isinstance(match, dict) or not match.get('id'):
            return
        # FIX(rematch-without-reason) T3BackEndServer#933
        # Depends on: the host's room phase naming a finished match ('stopped', 'ended', 'failed'), and the host
        # restarting a finished match at once (countdown 0). After the match is over there is nobody to warn, so
        # Restart asks nothing. "Rematch" keeps an older host that still requires a reason working.
        if self.room.get('phase') in FINISHED_MATCH_PHASES:
            self.call_action('restart', matchId=match['id'], reason=REMATCH_REASON)
            return
        reason = ask_text('Restart match',
            'Start a fresh round on the same map and teams. Enter a reason for everyone in the lobby.',
            parent=self.root)
        if reason is None:
            return
        if not reason.isprintable() or not 1 <= len(reason.strip()) <= 120:
            self.status.set('Enter a printable restart reason of 1–120 characters.')
            return
        self.call_action('restart', matchId=match['id'], reason=reason.strip())

    def move(self,team):
        player = self.selected_player()
        if player is None: self.status.set('Select a player first.');return
        self.call_action('team',team=team,playerId=player)

    def select_roster(self, selected):
        if selected.curselection():
            for box in self.rosters.values():
                if box is not selected:
                    box.selection_clear(0, tk.END)

    def selected_player(self):
        for team, box in self.rosters.items():
            indices = box.curselection()
            if indices and indices[0] < len(self.roster_players[team]):
                return self.roster_players[team][indices[0]]['id']
        return None

    def kick_selected(self):
        room = self.room or {}
        if self.controls_busy or room.get('kickEnabled') is not True:
            return
        selected = self.selected_player()
        target = next((p for p in room['players'] if p['id'] == selected and not p['leader']), None)
        if target is None:
            self.status.set('Select another player in the roster first.')
            return
        match_id = (room.get('match') or {}).get('id')
        if not ask_yes_no('Remove player',
                f"Remove {target['name']} from this lobby and match? They cannot rejoin for five minutes.",
                parent=self.root, default='no'):
            return
        current = self.room or {}
        if (current.get('code') != room['code'] or current.get('kickEnabled') is not True
                or (current.get('match') or {}).get('id') != match_id
                or not any(p['id'] == selected and not p['leader'] for p in current['players'])):
            self.status.set('The lobby changed. Select a player again.')
            return
        self.call_action('kick', playerId=selected, matchId=match_id)

    def pass_lead_selected(self):
        def target_in(room):
            if room.get('passLeadEnabled') is not True or not leads_lobby(room):
                return None
            return next((p for p in room['players'] if p['id'] == selected and not p['leader']), None)

        room = self.room or {}
        if self.controls_busy or room.get('passLeadEnabled') is not True:
            return
        selected = self.selected_player()
        target = target_in(room)
        if target is None:
            self.status.set('Select another player in the roster first.')
            return
        if not ask_yes_no('Make leader',
                          f"Make {target['name']} the lobby leader? They choose the map, teams and settings from then on. "
                          'You stay in the lobby.', parent=self.root, default='no'):
            return
        current = self.room or {}
        if current.get('code') != room['code'] or target_in(current) is None:
            self.status.set('The lobby changed. Select a player again.')
            return
        self.call_action('leader', playerId=selected)

    # FIX(switch-team-in-match) #1184: in a running match a player changes their own team. The host says when it can.
    # Depends on: the host's teamSwitch (enabled, pending, reason) on the room and its team action with a matchId; a host
    # that doesn't send it shows no button.
    def build_switch_row(self, row):
        button = self.button(row, 'Switch team', self.switch_team, False)
        button.pack(side='left')
        note = self.label(row, '', 10, color=MUTED, bg=row['bg'])
        note.configure(justify='left')
        note.pack(side='left', fill='x', expand=True, padx=(10, 0))
        note.bind('<Configure>', lambda event: note.configure(wraplength=max(event.width - 4, 1)))
        return button, note

    def team_switch(self, room=None):
        """What the match offers this player: (other side, match id, can switch now, text), or None."""
        room = room or self.room or {}
        offer, match = room.get('teamSwitch'), room.get('match') or {}
        me = next((p for p in room.get('players') or () if p['id'] == room.get('playerId')), None)
        if not isinstance(offer, dict) or me is None or me['team'] not in ('blue', 'red') or not match.get('id'):
            return None
        reason = offer.get('reason')
        ready = offer.get('enabled') is True
        text = reason[:160] if isinstance(reason, str) and reason else SWITCH_TEAM_NOTE if ready else ''
        return 'red' if me['team'] == 'blue' else 'blue', match['id'], ready, text

    def offers_team_switch(self):
        """The pause page is there while this player is in the match of their lobby."""
        return (self.game_status == 'playing' and (self.last_game_state or {}).get('role', 'player') == 'player'
                and self.watch_id is None and self.team_switch() is not None)

    def render_switch(self, room):
        offer = self.team_switch(room) if room else None
        if offer is None:
            self.switch_row.pack_forget()
        elif not self.switch_row.winfo_manager():
            self.switch_row.pack(before=self.roster_frame, fill='x', pady=(0, 4))
        rows = [(self.switch_button, self.switch_note)]
        if self.switch_panel is not None:
            rows.append(self.switch_panel)
        for button, note in rows:
            button.configure(text=f'Switch to {team_name(offer[0])}' if offer else 'Switch team',
                             state='normal' if offer and offer[2] and not self.controls_busy else 'disabled')
            note.configure(text=offer[3] if offer else '')

    def switch_team(self):
        offer = self.team_switch()
        if offer is not None and offer[2] and not self.controls_busy:
            self.call_action('team', team=offer[0], matchId=offer[1])

    def show_team_switch(self):
        window = self.info_panel('switch_window', 'Switch team')
        if window is not None:
            self.panel_heading(window, 'Switch team')
            row = tk.Frame(window, bg=BG)
            row.pack(fill='x')
            self.switch_panel = self.build_switch_row(row)
        self.render_switch(self.room)

    def change_grace(self, event=None, *, start_now=False):
        match = (self.room or {}).get('match') or {}
        if not match.get('connectGrace') or self.controls_busy:
            return
        index = self.grace_choice.current()
        if start_now or index >= 0:
            self.call_action('connect-grace', matchId=match['id'],
                             seconds=0 if start_now else CONNECT_GRACE_LIMITS[index])

    def render_grace(self, room, leader):
        grace = ((room or {}).get('match') or {}).get('connectGrace')
        self.connection_labels = {}
        if not isinstance(grace, dict) or not isinstance(grace.get('players'), dict):
            self.grace_row.pack_forget()
            return
        elapsed, limit = grace.get('elapsedSeconds'), grace.get('limitSeconds')
        if type(elapsed) is not int or type(limit) is not int or limit not in (-1, 0, *CONNECT_GRACE_LIMITS):
            self.grace_row.pack_forget()
            return
        self.connection_labels = {key: CONNECT_GRACE_STATES[value] for key, value in grace['players'].items()
                                  if isinstance(value, str) and value in CONNECT_GRACE_STATES}
        if not self.grace_row.winfo_manager():
            self.grace_row.pack(before=self.roster_frame, fill='x', pady=(0, 4))
        remaining = 'Waiting for everyone' if limit < 0 else f'{max(0, limit-elapsed)} s left'
        self.grace_label.configure(text=f'Waited {elapsed} s  ·  {remaining}')
        if leader:
            self.grace_controls.pack(side='right')
            self.grace_choice.set(f'{limit} s' if limit > 0 else 'Wait')
            self.grace_choice.configure(state='disabled' if self.controls_busy else 'readonly')
            enabled = not self.controls_busy and 'inGame' in grace['players'].values()
            self.start_without.configure(state='normal' if enabled else 'disabled')
        else:
            self.grace_controls.pack_forget()

    def render_rosters(self, room):
        selected = self.selected_player()
        self.players = room['players'] if room else []
        for team, box in self.rosters.items():
            offset = box.yview()[0]
            players = [p for p in self.players if (p['team'] or None) == team]
            self.roster_players[team] = players
            if team in self.roster_labels:
                name = TEAM_NAMES[team] if team is not None else 'Unassigned'
                self.roster_labels[team].configure(text=f'{name} ({len(players)})')
            if team is None:
                # FIX(lobby-unassigned-when-used) #1086: hosts put everyone on a team, so this list shows only while
                # somebody is in it. An older host still sends players without a team; they stay visible.
                # Depends on: the list's own frame holding nothing but its heading, box and scrollbar; the host
                # sending team None for a player without a team.
                if players:
                    box.master.grid()
                else:
                    box.master.grid_remove()
            box.delete(0, tk.END)
            for index, player in enumerate(players):
                box.insert(tk.END, ('   ' if self.embedded else '') + player['name'] + ('  • leader' if player['leader'] else '')
                           + ('  • you' if player['id'] == room['playerId'] else '')
                           + ('  · ' + self.connection_labels[player['id']] if player['id'] in self.connection_labels else ''))
                if self.embedded and player['id'] == room['playerId']:
                    box.itemconfigure(index, background='#213040', foreground='#ffcf8c')
                if player['id'] == selected:
                    box.selection_set(index)
                    box.activate(index)
            if room:
                box.yview_moveto(offset)
            if team in self.roster_empty:
                picture = self.roster_empty[team]
                picture.caption('' if players else 'Waiting for players')
                self.position_roster_art(box, picture)

    @staticmethod
    def position_roster_art(box, picture):
        # Paint only unused space. Names and selection stay on the native Listbox.
        bounds = box.bbox('end') if box.size() else None
        if box.size() and (not bounds or box.yview()[0] > 0):
            picture.place_forget()
            return
        top = bounds[1] + bounds[3] + 2 if bounds else 0
        if top and top + 16 > box.winfo_height():
            picture.place_forget()
        else:
            picture.place(y=top, relwidth=1, relheight=1, height=-top)

    def render_sides(self, room, editable):
        side = room.get('blueSide') if room else None
        if self.embedded:
            self.match_fields.columnconfigure(2, weight=int(side in ('A', 'B')))
        if side not in ('A', 'B'):
            self.side_row.grid_remove()
            self.side_summary.grid_remove()
            return
        if not self.side_row.winfo_manager():
            self.side_row.grid()
        self.side_summary.grid()
        self.blue_side.set('Side ' + side)
        self.red_side.set('Diamond Sword starts on Side A · In-game colors swap' if side == 'B'
                          else 'Diamond Sword starts on Side B')
        self.side_combo.configure(state='readonly' if editable else 'disabled')

    def render_room_mode(self, room, editable, selectable):
        """Show the lobby's mode as a selector the leader can change in setup, on hosts that allow it."""
        available = room_mode_switch_available(room, self.caps, selectable)
        if self.embedded:
            self.match_fields.columnconfigure(1, weight=int(bool(available)))
        if not available:
            self.room_mode_row.grid_remove()
            return
        self.room_mode_row.grid()
        self.room_mode.set(MATCH_MODE_LABELS.get(room.get('matchMode', CAPTURE_THE_FLAG), ''))
        self.room_mode_combo.configure(values=selectable, state='readonly' if editable else 'disabled')

    def choose_room_mode(self, _event=None):
        if not self.room_mode_combo.instate(('readonly',)) or self.room is None:
            return
        code = mode_code(self.room_mode.get())
        if code != self.room.get('matchMode', CAPTURE_THE_FLAG):
            self.call_action('mode', matchMode=code)

    def choose_side(self, _event=None):
        if self.side_combo.instate(('readonly',)):
            value = self.blue_side.get()
            if value in ('Side A', 'Side B'):
                self.call_action('rules', blueSide=value[-1])

    def auto_join_blocked(self):
        """Why the automatic join can't run, other than a request that is in flight for a moment."""
        return (self.watch_id is not None or self.game_status not in ('idle', 'stopped', 'finished', 'failed')
                or self.game_button.cget('state') != 'normal')

    def maybe_auto_join(self):
        if self.busy or self.auto_join_blocked():
            return
        room = self.room
        match = room.get('match') if room else None
        if not isinstance(match, dict) or match.get('status') != 'ready':
            return
        match_id = match.get('id')
        if not match_id or match_id == self.join_attempted_match:
            return
        if any(p['id'] == room['playerId'] and p['team'] in ('blue', 'red') for p in room['players']):
            self.join_game()

    def join_game(self):
        if self.controls_busy or self.closing: return
        if self.room is None or self.pending_map is not None:
            self.status.set('Wait for the selected map to be confirmed.');return
        if self.watch_id is not None:
            self.status.set('Stop watching the current match first.');return
        self.clear_match_messages()
        self.status.set('Checking the selected match…')
        selected_map = self.room['map']
        match = self.room.get('match')
        match_id = match.get('id') if isinstance(match, dict) else None
        self.join_failure = None
        def begin():
            try:
                if not self.game: self.game = self.game_factory(self.lobby)
                if match_id:
                    return self.game.start(expected_map=selected_map, expected_match_id=match_id)
                return self.game.start(expected_map=selected_map)
            except Exception as exc:
                # #934: the lobby bar says your own join failed and what to do (one tuple, assigned whole).
                # FIX(join-keeps-place-while-preparing) T3BackEndServer#1618: a match that ended meanwhile isn't a
                # failed join, there is nothing to retry.
                # Depends on: community_game raising MatchOver only while the player is still in the lobby, and leaving
                # the lobby opening Play, where poll() shows the reason.
                if not isinstance(exc, MatchOver):
                    self.join_failure = (match_id, str(exc))
                raise
            finally:
                self.joining_match = None
        # A second join of the same match counts from Join game; the automatic first join keeps the clock from Start.
        rejoin = match_id is not None and match_id == self.join_attempted_match
        # Set before the worker starts, which clears it when the join ends; taken back if nothing started.
        self.joining_match = match_id
        if self.run_async(begin,lambda _:self.status.set('Opening game…')):
            self.ignore_departed_game_notices = False
            self.join_attempted_match = match_id
            if rejoin:
                self.match_origins[match_id] = time.monotonic()
        else:
            self.joining_match = None

    def toggle_spectators(self):
        if self.room is not None and self.caps.get('spectateEnabled')is True:
            self.call_action('spectators',allow=self.allow_spectators.get())

    def change_weather(self, _event=None):
        index = self.weather_choice.current()
        if index in (0, 1, 2):
            self.call_action('rules', weather=(None, True, False)[index])

    def change_boundary(self, _event=None):
        room = self.room
        index = self.boundary_choice.current()
        if lobby_setup_leader(room) and room.get('boundaryOverridesEnabled') is True and index >= 0:
            self.call_action('rules', boundary=with_mode(room.get('boundary'), index))

    def open_boundary_settings(self):
        room = self.room
        if (not lobby_setup_leader(room) or room.get('boundaryOverridesEnabled') is not True
                or self.boundary_settings.instate(['disabled'])):
            return
        code = room['code']

        def apply(override):
            current = self.room
            if (lobby_setup_leader(current) and current['code'] == code
                    and current.get('boundaryOverridesEnabled') is True):
                self.call_action('rules', boundary=override)

        BoundaryDialog(self.mutators_window, room.get('boundaryDefault'), room.get('boundary'), apply)

    def open_gameplay_settings(self):
        room = self.room
        if self.caps.get('gameplaySettingsFailed'):
            def loaded(caps):
                self.take_settings(caps)
                if self.caps.get('gameplaySettingsFailed'):
                    self.show_rule_set_status('The gameplay settings could not load. Try again in a moment.')

            if not self.gameplay_button.instate(['disabled']):
                self.run_async(self.lobby.capabilities, loaded)
            return
        rows, choices = lobby_gameplay(room, self.caps)
        if not rows or not lobby_setup_leader(room) or self.gameplay_button.instate(['disabled']):
            return
        if self.gameplay_dialog is not None:
            self.gameplay_dialog.window.lift()
            return

        active = True

        def apply(changed):
            current = self.room
            if (not active or not lobby_setup_leader(current)
                    or (current['code'], current['playerId']) != (room['code'], room['playerId'])
                    or self.busy or self.controls_busy or self.pending_map is not None or self.pending_mode_change is not None
                    or lobby_gameplay(current, self.caps)[0] != rows):
                return False
            self.call_action('rules', gameplay=changed)

        def closed(event):
            nonlocal active
            if event.widget is dialog.window:
                active = False
                self.gameplay_dialog = None

        self.gameplay_dialog = dialog = GameplayDialog(self.mutators_window, rows, choices, apply, room)
        dialog.window.bind('<Destroy>', closed, add='+')

    def show_rule_set_status(self, message):
        self.mutator_feedback.set(message)
        self.status.set(message)

    def write_lobby_preferences(self, path, values):
        try:
            if values is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                save_json(path, values)
        except OSError:
            self.show_rule_set_status('The lobby changed, but its settings could not be saved on this PC.')

    # FIX(lobby-choices-kept) #826: a server can leave an access option unchanged.
    # Depends on: render using the confirmed room and lock_lobby belonging to the next lobby.
    def remember_lobby_access(self, key, requested, room, *, creating=False):
        saved = read_lobby_preferences(self.lobby_access_path)
        if not creating or saved.get(key, False) is not requested:
            saved[key] = requested
            self.write_lobby_preferences(self.lobby_access_path, saved)
            log_choice('chosen', key, requested)
        if key == 'locked':
            self.lock_lobby.set(requested)
        actual = room.get(key)
        if actual is requested:
            self.forget_told({key})
            return
        label = 'Lock lobby after start' if key == 'locked' else choice_label(key)
        now, reason = ((choice_text(key, actual), KEPT_ANOTHER) if type(actual) is bool
                       else ('Not used here', 'This server does not have this setting.'))
        seen = (key, json.dumps(requested), now, reason)
        if not creating or seen not in self.choices_told:
            self.forget_told({key})
            self.choices_told.append(seen)
            self.keep_told()
            self.show_choices_notice([(label, choice_text(key, requested), now, reason)])

    def remember_lobby_edit(self, room, operation, data, before=None):
        access_key = ('allowSpectators' if operation == 'spectators'
                      else 'locked' if 'locked' in data else None)
        if access_key is not None:
            requested = data.get('allow' if operation == 'spectators' else 'locked')
            if type(requested) is bool:
                self.remember_lobby_access(access_key, requested, room)
            return

        # FIX(lobby-choices-kept) #826: save the player's edit, even when this server kept a different value.
        # Depends on: the controls sending validated values and render still showing the confirmed reply.
        snapshot = lobby_rule_snapshot(before or room, self.caps)
        edited = data.get('preset', data)
        changed_rules = edited.get('rules', {}) if 'preset' in data else data
        confirmed_rules = snapshot.get('rules', {})
        applied = {key: edited[key] for key in (edited.keys() & snapshot.keys()) - {'rules', 'version', 'gameplay'}}
        applied.update({key: edited[key] for key in ('stationVehicles', 'blueSide') if key in edited and key in (before or room)})
        rules = {key: changed_rules[key] for key in changed_rules.keys() & confirmed_rules.keys()}
        # FIX(lobby-choices-kept) #826: choosing a literal equal to the default may leave the reply unchanged.
        # Depends on: the dialog omitting untouched defaults and the host stripping default values from its reply.
        gameplay = {}
        if 'gameplay' in edited:
            sent = edited['gameplay'] or {}
            rows = gameplay_rows(self.caps)
            then = lobby_gameplay(before, self.caps)[1] if before else {}
            for row in rows:
                key, default = row['key'], row['default']
                value = sent.get(key, default)
                explicit_default = same_choice(sent.get(key), default)
                if explicit_default or ('preset' in data and key in sent) or not same_choice(value, then.get(key, default)):
                    gameplay[key] = value
        if not (applied or rules or gameplay):
            return
        edits = {**applied, **rules, **{'gameplay.' + key: value for key, value in gameplay.items()}}
        self.forget_told(edits)
        rows, values, entries = gameplay_rows(self.caps), lobby_values(room, self.caps), []
        # An accepted edit can lose its switch in the reply. Only a setting the server doesn't have is named, as on restore.
        missing = {name: value for name, value in edits.items() if name not in values}
        _, unused = plan_choices(missing, values, rows, flags=room_has_flags(room),
                                 rules=self.caps.get('matchRulesEnabled') is True)
        for name, value in edits.items():
            log_choice('chosen', name, value)
            if name in unused:
                self.choices_told.append((name, json.dumps(value, sort_keys=True), '', unused[name]))
                entries.append((choice_label(name, rows), choice_text(name, value, rows), 'Not used here', unused[name]))
            elif name in values and not same_choice(values[name], value):
                now = choice_text(name, values[name], rows)
                self.choices_told.append((name, json.dumps(value, sort_keys=True), now, KEPT_ANOTHER))
                entries.append((choice_label(name, rows), choice_text(name, value, rows), now, KEPT_ANOTHER))
        if entries:
            self.keep_told()
        saved = read_lobby_preferences(self.lobby_rules_path)
        for group, changes in (('rules', rules), ('gameplay', gameplay)):
            if changes:
                saved[group] = {**(saved[group] if isinstance(saved.get(group), dict) else {}), **changes}
        if 'matchLimits' in applied:
            key = LIMIT_KEYS.get(room.get('matchMode', CAPTURE_THE_FLAG))
            limits = applied.pop('matchLimits')
            if key:
                saved[key] = limits
        saved.update(applied, version=1)
        self.write_lobby_preferences(self.lobby_rules_path, saved)
        self.show_choices_notice(entries)

    def keep_told(self):
        # Cover the full catalog plus ordinary lobby controls while bounding history across hosts.
        self.choices_told = self.choices_told[-1100:]
        self.write_lobby_preferences(self.told_choices_path, {'version': 1, 'told': self.choices_told})

    def forget_told(self, names, *, replies=False):
        """Something about these settings changed, so the next reason is news. ``replies``: only the server's answers."""
        still = [line for line in self.choices_told if line[0] not in names or replies and not line[2]]
        if len(still) < len(self.choices_told):
            self.choices_told = still
            self.keep_told()

    def chosen_for(self, room):
        """The player's saved choices as they count in this room's mode."""
        return saved_choices(read_lobby_preferences(self.lobby_rules_path), read_lobby_preferences(self.lobby_access_path),
                             LIMIT_KEYS.get(room.get('matchMode', CAPTURE_THE_FLAG)), LIMIT_KEYS.values())

    # FIX(lobby-choices-kept) #826: a new lobby, another map or another mode gets the player's choices back.
    # Depends on: created, the mode reply and the map reply each calling this, and poll calling flush_lobby_choices.
    def want_lobby_choices(self, room, event, previous=None):
        if not lobby_setup_leader(room):
            return
        if self.choices_due is None or self.choices_due['code'] != room['code']:
            self.choices_due = {'code': room['code'], 'event': event, 'previous': previous, 'tries': 0, 'at': 0}
        self.flush_lobby_choices()

    def flush_lobby_choices(self):
        due, room = self.choices_due, self.room
        if (due is None or self.closing or self.pending_map is not None or self.pending_mode_change is not None
                or time.monotonic() < due['at']):
            return
        if room is None or room['code'] != due['code'] or not lobby_setup_leader(room):
            self.choices_due = None
            return
        if self.busy and not self.background_busy or self.queued_action is not None:
            return  # poll asks again
        lobby, caps = self.lobby, self.caps
        rows, current, chosen = gameplay_rows(caps), lobby_values(room, caps), self.chosen_for(room)
        if due['previous'] is not None and room['code'] != self.choices_code and len(room['players']) > 1:
            # Another player may have set this lobby up: only put back what was in force before the change.
            then, before = self.chosen_for(due['previous']), lobby_values(due['previous'], caps)
            chosen = {name: value for name, value in chosen.items()
                      if name in then and name in before and same_choice(then[name], before[name])}
        elif due['event'] == 'new lobby' and 'flagIndicators' in current:
            # Unless the player chose otherwise, turn flag indicators on even when an older host
            # created the room with them off.
            chosen.setdefault('flagIndicators', DEFAULT_LOBBY_RULES['flagIndicators'])
        if caps.get('gameplaySettingsFailed'):
            # Without the list nothing says what this server takes, so these choices wait for it.
            if due['previous'] is None or room['code'] == self.choices_code or len(room['players']) == 1:
                self.settings_wait = room['code']
            chosen = {name: value for name, value in chosen.items() if not name.startswith('gameplay.')}
        todo, unused = plan_choices(chosen, current, rows, flags=room_has_flags(room),
                                    rules=caps.get('matchRulesEnabled') is True)

        def told(name, value, now, reason):
            return choice_label(name, rows), choice_text(name, value, rows), now, reason

        unavailable, self.damaged_settings = self.damaged_settings, []
        for name, reason in unused.items():
            seen = (name, json.dumps(chosen[name], sort_keys=True), '', reason)
            if seen not in self.choices_told:
                self.choices_told.append(seen)
                unavailable.append(told(name, chosen[name], choice_text(name, current[name], rows)
                                        if name in current else 'Not used here', reason))
                log_choice('unavailable', name, chosen[name])
        if unavailable:
            self.keep_told()
        if not todo:
            self.choices_due = None
            self.show_choices_notice(unavailable)
            return

        def work():
            now = self.room
            if self.lobby is not lobby or not lobby_setup_leader(now) or now['code'] != room['code']:
                raise CommunityError('The selected lobby changed. Check the lobby before changing its rules.')
            return send_choices(lobby.action, now, todo)

        def done(result):
            confirmed, refused = result
            self.confirmed_speed_caps = None
            self.render(confirmed)
            values, entries, answers, lost = lobby_values(confirmed, caps), [], [], False
            for name, value in todo.items():
                if name in values and same_choice(values[name], value):
                    log_choice('restored', name, value)
                    self.forget_told({name}, replies=True)
                    continue
                if name not in values and name not in refused:
                    continue  # The reply no longer has the setting: the map or mode has no use for it now (#1034).
                reason = refused.get(name, KEPT_ANOTHER)
                lost = lost or reason == NOT_CONFIRMED
                log_choice('not confirmed' if reason == NOT_CONFIRMED else 'refused', name, value)
                log_choice('now', name, values.get(name))
                now = choice_text(name, values[name], rows) if name in values else 'Not used here'
                seen = (name, json.dumps(value, sort_keys=True), now, reason)
                if seen in self.choices_told:
                    continue  # The server gave the same answer before.
                if reason != NOT_CONFIRMED:
                    answers.append(seen)
                entries.append(told(name, value, now, reason))
            if lost and due['tries'] < 2:  # Sending a choice twice does no harm, so ask again before giving up.
                self.choices_due = {**due, 'tries': due['tries'] + 1, 'at': time.monotonic() + CHOICES_RETRY_SECONDS}
                self.show_choices_notice(unavailable)
                return
            if answers:  # Only now does the player see them.
                self.choices_told += answers
                self.keep_told()
            self.show_choices_notice(unavailable + entries)

        if self.run_async(work, done):
            self.choices_due = None
            for name, value in todo.items():
                log_choice('sent', name, value)

    # FIX(lobby-notice-real-problems) #1034: every row is a problem with the server's answer, never a map or mode at work.
    # Depends on: plan_choices naming only what the server can't take, and done skipping a setting the reply no longer has.
    def show_choices_notice(self, entries):
        """Name each choice the server refused, didn't confirm or doesn't have, in one window; an open one is replaced and keeps
        its lines."""
        if not entries or self.closing:
            return
        notice = self.choices_notice
        if notice is not None and notice.window.winfo_exists():
            entries = [entry for entry in notice.entries if entry not in entries] + entries
            notice.window.destroy()
        parent = self.mutators_window if self.mutators_window.state() != 'withdrawn' else self.root
        self.choices_notice = ChoicesNotice(parent, entries)

    def confirm_reset_lobby_mutators(self):
        """Ask before Reset to defaults, which sits beside Close. Cancel changes nothing."""
        if self.controls_busy or self.pending_map is not None or not lobby_setup_leader(self.room):
            return
        existing = getattr(self, 'reset_confirm_window', None)
        if existing is not None and existing.winfo_exists():
            existing.lift()
            return
        window = self.reset_confirm_window = tk.Toplevel(self.mutators_window, bg=BG, padx=22, pady=18)
        window.title('Reset to defaults')
        window.transient(self.mutators_window)
        window.resizable(False, False)
        self.label(window, 'Are you sure?', 16, True).pack(anchor='w')
        detail = self.label(window, 'Every lobby mutator goes back to its default, and the mutators saved on '
                            'this PC are forgotten.', 10, color=MUTED)
        detail.configure(wraplength=360, justify='left')
        detail.pack(anchor='w', pady=(5, 14))

        def answer(reset):
            window.destroy()
            self.reset_confirm_window = None
            if reset:
                self.reset_lobby_mutators()

        buttons = tk.Frame(window, bg=BG)
        buttons.pack(fill='x')
        cancel = self.button(buttons, 'Cancel', lambda: answer(False))
        cancel.pack(side='right', padx=(12, 0))
        self.button(buttons, 'Reset', lambda: answer(True), False).pack(side='right')
        window.protocol('WM_DELETE_WINDOW', lambda: answer(False))
        window.bind('<Escape>', lambda _event: answer(False))
        window.grab_set()
        cancel.focus_set()

    def reset_lobby_mutators(self):
        room = self.room
        if self.controls_busy or self.pending_map is not None or not lobby_setup_leader(room):
            return
        preset = lobby_rule_snapshot(room, self.caps, defaults=True)
        self.confirmed_speed_caps = None
        self.choices_due = None
        access = DEFAULT_LOBBY_ACCESS
        lobby = self.lobby
        caps = self.caps
        snapshot = lobby_rule_snapshot(room, caps)
        changes = {'version': 1, **{key: value for key, value in preset.items()
                                    if key != 'rules' and value != snapshot.get(key)}}
        rules = {key: value for key, value in preset.get('rules', {}).items()
                 if value != snapshot.get('rules', {}).get(key)}
        if rules:
            changes['rules'] = rules
        lock = access.get('locked')
        spectators = access.get('allowSpectators')
        access_actions = []
        # FIX(vehicle-stations-reset-on) T3BackEndServer#918
        # Depends on: the host offering stationVehicles only where the map can run them, and defaulting them on there.
        # Reset restores the host's default, so stations offered by the host come back on.
        if lobby_station_vehicles(room) is False:
            access_actions.append(('rules', {'stationVehicles': True}))
        if (caps.get(LOBBY_LOCK_RULES_ENABLED) is True
                and type(room.get('locked')) is bool and lock != room['locked']):
            access_actions.append(('rules', {'locked': lock}))
        if (caps.get('spectateEnabled') is True and type(room.get('allowSpectators')) is bool
                and type(spectators) is bool and spectators != room['allowSpectators']):
            access_actions.append(('spectators', {'allow': spectators}))

        def apply():
            current = self.room
            if self.lobby is not lobby or not lobby_setup_leader(current) or current['code'] != room['code']:
                raise CommunityError('The selected lobby changed. Check the lobby before changing its rules.')
            if len(changes) > 1:
                current = lobby.action('rules', preset=changes)
            for operation, fields in access_actions:
                current = lobby.action(operation, **fields)
            return current

        def applied(current):
            saved = read_lobby_preferences(self.lobby_rules_path)
            mode = room.get('matchMode', CAPTURE_THE_FLAG)
            other = {key: saved[key] for code, key in LIMIT_KEYS.items()
                     if code != mode and key in saved and saved.get('version') == 1}
            if 'blueSide' in saved:  # a side is no mutator, so Reset to defaults leaves it
                other['blueSide'] = saved['blueSide']
            self.write_lobby_preferences(self.lobby_rules_path, {'version': 1, **other} if other else None)
            self.write_lobby_preferences(self.lobby_access_path, None)
            self.lock_lobby.set(False)
            log_choice('reset', 'every setting', None)
            self.render(current)

        if len(changes) > 1 or access_actions:
            self.run_async(apply, applied)
        else:
            applied(room)

    def save_rule_preset(self):
        room = self.room
        if room is None or self.rule_presets.instate(['disabled']):
            return
        # FIX(gameplay-preset-save) #773
        # Depends on: gameplaySettingsFailed marking an unavailable list while the room keeps its changes.
        if self.caps.get('gameplaySettingsFailed') and isinstance(room.get('gameplay'), dict) and room['gameplay']:
            self.show_rule_set_status('Rule set not saved. Choose "Load settings again" before saving.')
            return
        preset = lobby_rule_snapshot(room, self.caps)
        file = filedialog.asksaveasfilename(parent=self.mutators_window, title='Save lobby rule set',
                                           defaultextension='.json', filetypes=[('Lobby rule set', '*.json')])
        if file:
            try:
                save_json(Path(file), validated_match_rule_preset(preset))
                self.show_rule_set_status('Rule set saved.')
            except (OSError, ValueError) as exc:
                self.show_rule_set_status(f'Could not save rule set. {exc}')

    def load_rule_preset(self):
        room = self.room
        if room is None or self.rule_presets.instate(['disabled']):
            return
        file = filedialog.askopenfilename(parent=self.mutators_window, title='Load lobby rule set',
                                          filetypes=[('Lobby rule set', '*.json')])
        if file and self.room is not None and self.room['code'] == room['code']:
            try:
                with Path(file).open('rb') as stream:
                    preset = decode_match_rule_preset(stream.read(MAX_RULE_PRESET_BYTES + 1))
            except (OSError, ValueError) as exc:
                self.show_rule_set_status(f'Could not load rule set. {exc}')
                return
            if (self.room.get('matchMode') == TA_ARENA
                    and preset.get('matchLimits', {}).get('scoreLimit') is not None):
                self.show_rule_set_status('Arena uses rounds. Choose a rule set without a score limit.')
                return
            if 'teamBalanceLimit' in preset and self.caps.get('teamBalanceLimitEnabled') is not True:
                self.show_rule_set_status('This server does not support team balance limits.')
                return
            if 'waitForAllPlayers' in preset and self.caps.get('waitForAllPlayersEnabled') is not True:
                self.show_rule_set_status('This server does not support the wait-for-all-players rule in this rule set.')
                return
            if 'speedCaps' in preset and lobby_speed_caps(room, self.caps) is None:
                self.show_rule_set_status('This server does not support armor speed caps.')
                return
            left_out = []
            if 'gameplay' in preset:
                rows, _ = lobby_gameplay(room, self.caps)
                loaded = preset['gameplay']
                kept, left_out = supported_gameplay(loaded, rows)
                if rows:
                    preset['gameplay'] = kept
                else:
                    del preset['gameplay']
            if preset.keys() - {'version'}:
                self.call_action('rules', preset=preset)
            if left_out and self.caps.get('gameplaySettingsFailed'):
                self.show_rule_set_status('The gameplay settings could not load, so the ones in this rule set were left out.')
            elif left_out:
                names = ', '.join(key.replace('_', ' ') for key in left_out)
                self.show_rule_set_status(f'This server does not have these settings, so they were left out: {names}.')
                self.show_choices_notice([
                    (choice_label('gameplay.' + key, rows), choice_text('gameplay.' + key, loaded[key], rows),
                     'Not used here', 'This server does not take this setting or value.') for key in left_out])

    def show_speed_caps(self, caps):
        for armor, control in self.speed_inputs.items():
            control.set(speed_cap_text(caps[armor]))
        self.confirmed_speed_caps = caps

    def render_speed_caps(self, room, editable):
        caps = lobby_speed_caps(room, self.caps)
        if caps is None:
            self.confirmed_speed_caps = None
            self.speed_caps_row.grid_remove()
            return
        self.speed_caps_row.grid()
        state = 'normal' if editable else 'disabled'
        # Polling must not replace a leader's unfinished edits with the same server response.
        if caps != self.confirmed_speed_caps or not lobby_setup_leader(room):
            self.show_speed_caps(caps)
        for control in (*self.speed_inputs.values(), self.speed_apply):
            control.configure(state=state)

    def change_speed_caps(self, _event=None):
        if (self.speed_apply.instate(['disabled']) or not lobby_setup_leader(self.room)
                or lobby_speed_caps(self.room, self.caps) is None):
            return
        values = {}
        for armor, control in self.speed_inputs.items():
            value = parse_speed_cap(control.get())
            if value is not None:
                values[armor] = value
            else:
                self.show_rule_set_status(f'{armor.title()} speed: choose T3, No limit or 1–{MAX_SPEED_KMH - 1} km/h.')
                control.focus_set()
                control.selection_range(0, 'end')
                return
        self.call_action('rules', speedCaps=values)

    def render_match_rules(self, room, editable):
        self.stations.render(room, editable)
        default = room.get('weatherDefault') if room else None
        override = room.get('weather') if room else None
        if type(default) is bool and (override is None or type(override) is bool):
            self.weather_row.grid()
            default_label = 'Map default (On)' if default else 'Map default (Off)'
            self.weather_choice.configure(values=(default_label, 'On', 'Off'),
                                          state='readonly' if editable else 'disabled')
            self.weather_choice.set(default_label if override is None else 'On' if override else 'Off')
        else:
            self.weather_row.grid_remove()
        if room and 'boundaryDefault' in room:
            boundary_enabled = room.get('boundaryOverridesEnabled') is True
            boundary_editable = editable and boundary_enabled
            default = room.get('boundaryDefault')
            override = room.get('boundary') if boundary_enabled else None
            self.boundary_row.grid()
            self.boundary_choice.configure(values=mode_values(default),
                                           state='readonly' if boundary_editable else 'disabled')
            self.boundary_choice.set(mode_selection(default, override))
            self.boundary_settings.configure(state='normal' if boundary_editable else 'disabled')
            settings = {**(default or {}), **(override or {})}
            description = ('Changed: ' if override else '') + boundary_summary(settings) if settings else ''
            if not boundary_enabled:
                description = '\n'.join(filter(None, (description, 'Lobby overrides unavailable on this server.')))
            self.boundary_text.set(description)
        else:
            self.boundary_row.grid_remove()
        locked = room.get('locked') if room else None
        if self.caps.get(LOBBY_LOCK_RULES_ENABLED) is True and type(locked) is bool:
            self.room_locked.set(locked)
            self.room_lock_toggle.grid()
            self.room_lock_toggle.configure(state='normal' if editable else 'disabled')
        else:
            self.room_lock_toggle.grid_remove()
        limit = room.get('teamBalanceLimit') if room else None
        balance = self.caps.get('teamBalanceLimitEnabled') is True and type(limit) is int and 1 <= limit <= 12
        fill = self.caps.get('lobbyBotFill') is True
        self.bot_units.configure(text='Fill to (per team)' if fill else 'Total bots')
        free_choice = fill and room and not room.get('locked') and room.get('rules', {}).get('botCount', 0)
        if balance and not free_choice:
            self.balance_row.grid()
            self.balance_limit.set(str(limit))
            self.balance_limit.configure(state='readonly' if editable else 'disabled')
        else:
            self.balance_row.grid_remove()
        wait_for_all = room.get('waitForAllPlayers') if room else None
        if self.caps.get('waitForAllPlayersEnabled') is True and type(wait_for_all) is bool:
            self.wait_for_all_players.set(wait_for_all)
            self.wait_for_all_toggle.grid()
            self.wait_for_all_toggle.configure(state='normal' if editable else 'disabled')
        else:
            self.wait_for_all_toggle.grid_remove()
        match_rules = room is not None and self.caps.get('matchRulesEnabled') is True
        self.render_speed_caps(room, editable)
        settings, choices = lobby_gameplay(room, self.caps)
        # FIX(gameplay-offered) #821
        # Depends on: render_match_rules receiving each confirmed room, including leader and setup changes.
        dialog = self.gameplay_dialog
        if dialog is not None:
            if (not lobby_setup_leader(room) or settings != dialog.catalog
                    or room['code'] != dialog.room['code'] or room['playerId'] != dialog.room['playerId']):
                dialog.window.destroy()
            else:
                dialog.refresh(room, choices)
        if settings:
            self.gameplay_row.grid()
            self.gameplay_button.configure(state='normal' if editable else 'disabled')
            self.gameplay_sections.set(gameplay_sections(settings, room))
            self.gameplay_text.set(gameplay_summary(choices, settings, room))
        elif room is not None and self.caps.get('gameplaySettingsFailed'):
            self.gameplay_row.grid()
            self.gameplay_button.configure(state='normal' if editable else 'disabled')
            self.gameplay_sections.set('The gameplay settings could not load.')
            self.gameplay_text.set('This lobby keeps the ones it has.')
        else:
            self.gameplay_row.grid_remove()
        self.gameplay_button.configure(text='Load settings again' if self.caps.get('gameplaySettingsFailed')
                                       else 'Gameplay settings…')
        supports_presets = room is not None and (match_rules or balance or type(wait_for_all) is bool
                                                or self.confirmed_speed_caps is not None or bool(settings)
                                                or self.caps.get('matchLimitsEnabled') is True
                                                or room.get('boundaryOverridesEnabled') is True or type(default) is bool)
        self.rule_presets.configure(state='normal' if editable and supports_presets else 'disabled')
        if supports_presets and not self.rule_presets.winfo_manager():
            self.rule_presets.pack(side='right', anchor='n', pady=(4, 0))
        elif not supports_presets:
            self.rule_presets.pack_forget()
        self.render_match_limits(room, editable)
        if not match_rules:
            self.flag_toggle.grid_remove()
            self.fall_toggle.grid_remove()
            self.bot_toggle.master.grid_remove()
            self.capture_toggle.grid_remove()
            return
        self.bot_toggle.master.grid()
        for control, shown in ((self.flag_toggle, room_has_flags(room)), (self.capture_toggle, room_has_outposts(room))):
            control.grid() if shown else control.grid_remove()
        rules = room.get('rules', DEFAULT_LOBBY_RULES) if room else DEFAULT_LOBBY_RULES
        self.flag_indicators.set(rules['flagIndicators'])
        self.fall_damage.set(rules.get('fallDamage') is True)
        if self.caps.get('fallDamageEnabled') is True:
            if not self.fall_toggle.winfo_manager():
                self.fall_toggle.grid()
            self.fall_toggle.configure(state='normal' if editable else 'disabled')
        else:
            self.fall_toggle.grid_remove()
        count = rules['botCount']
        self.allow_bots.set(count > 0)
        if count:
            self.bot_count.set(str(count))
        self.retail_capture_point.set(rules['retailCapturePoint'])
        for control in (self.flag_toggle, self.bot_toggle):
            control.configure(state='normal' if editable else 'disabled')
        self.bot_spinner.configure(state='readonly' if editable and count else 'disabled')
        self.capture_toggle.configure(state='normal' if editable else 'disabled')

    def render_match_limits(self, room, editable):
        if room is None or self.caps.get('matchLimitsEnabled') is not True:
            self.limits_row.grid_remove()
            return
        if not self.limits_row.winfo_manager():
            self.limits_row.grid()
        unit = MODE_SCORE_UNITS.get(room.get('matchMode'), 'caps')
        self.score_limit_label.configure(text=f'Score limit ({unit})')
        limits = room.get('matchLimits', MODE_LIMITS.get(room.get('matchMode'), DEFAULT_MATCH_LIMITS))
        score, minutes = limits['scoreLimit'], limits['matchMinutes']
        score_label = 'Unlimited' if score == 0 else str(score) if score is not None else 'Map default'
        self.score_limit.set(score_label)
        self.match_minutes.set(str(minutes) if minutes is not None else 'Map default')
        self.score_limit.configure(state='readonly' if editable and room.get('matchMode') != TA_ARENA else 'disabled')
        self.match_minutes.configure(state='readonly' if editable else 'disabled')

    def change_match_limits(self, _event=None):
        score, minutes = self.score_limit.get(), self.match_minutes.get()
        if self.room and self.room.get('matchMode') == TA_ARENA:
            score = 'Map default'
        self.call_action('rules', matchLimits={
            'scoreLimit': None if score == 'Map default' else 0 if score == 'Unlimited' else int(score),
            'matchMinutes': None if minutes == 'Map default' else int(minutes),
        })

    def change_bots(self):
        self.call_action('rules',botCount=int(self.bot_count.get()) if self.allow_bots.get() else 0)

    def show_panel(self, name):
        if self.closing:
            return
        self.hide_inline_panels()
        browse = name == 'live'  # Existing local host and reconnect entry points open Play's browser.
        self.current_panel = 'lobbies' if browse else name
        self.close_mutators()
        self.lobby_panel.pack_forget()
        if self.maps_panel is not None:
            self.maps_panel.pack_forget()
        if name == 'maps':
            self.pack_page(self.maps_panel)
            self.refresh_maps()
            if not self.map_selection_help_seen:
                self.show_map_selection_help()
        else:
            if self.map_selection_help_window is not None:
                self.map_selection_help_window.destroy()
                self.map_selection_help_window = None
            self.pack_page(self.lobby_panel, padx=20, pady=14)
            if browse or self.room is not None:
                self.set_entry_open(browse or self.room is None)
            self.open_live_list()
        self.render_live_controls()

    def build_maps_panel(self):
        self.maps_panel = panel = tk.Frame(self.root, bg=BG)
        self.panel_heading(panel, 'Maps')
        search = tk.Frame(panel, bg=BG)
        search.pack(fill='x', pady=(14, 0))
        tk.Label(search, text='Search', bg=BG, fg=MUTED).pack(side='left', padx=(0, 8))
        self.map_search = tk.StringVar()
        self.map_search_entry = ttk.Entry(search, textvariable=self.map_search, width=32)
        self.map_search_entry.pack(side='left')
        self.map_search.trace_add('write', lambda *_: self.order_maps())
        table = tk.Frame(panel, bg=PANEL, padx=12, pady=12)
        table.pack(fill='both', expand=True, pady=(8, 12))
        columns = (('name', 'Map', 170), ('game', 'Game', 52), ('source', 'Source version', 104),
                   ('version', 'Server version', 112), ('store', 'Store version', 156),
                   ('server', 'Server status', 148), ('size', 'Size', 72), ('status', 'Local status', 130))
        self.map_sort = None
        self.map_columns = {}
        self.map_columns_block = self.map_listing_block = None
        self.map_store_catalog = self.map_store_columns_block = None
        self.map_store_catalog_busy = False
        self.map_listing = {}
        self.map_headings = {key:title for key,title,_ in columns}
        self.maps_table = ttk.Treeview(table, columns=tuple(self.map_headings),
                                       show='headings', style='Live.Treeview', selectmode='extended')
        for key, title, width in columns:
            self.maps_table.heading(key, text=title, command=lambda column=key: self.sort_maps(column))
            self.maps_table.column(key, width=width, minwidth=width-12)
        scrollbar = ttk.Scrollbar(table, orient='vertical', command=self.maps_table.yview)
        self.maps_table.configure(yscrollcommand=scrollbar.set)
        horizontal = ttk.Scrollbar(table, orient='horizontal', command=self.maps_table.xview)
        horizontal.grid(row=1, column=0, sticky='ew')
        self.maps_table.configure(xscrollcommand=lambda first, last: self.table_scrollbar(horizontal, first, last))
        scrollbar.grid(row=0, column=1, sticky='ns')
        self.maps_table.grid(row=0, column=0, sticky='nsew')
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self.maps_table.bind('<<TreeviewSelect>>', lambda _event: self.render_map_controls())
        self.maps_table.bind('<Control-a>', self.select_all_maps)
        self.maps_table.bind('<Control-A>', self.select_all_maps)
        self.map_tip = self.map_tip_row = None
        self.maps_table.bind('<Motion>', self.show_map_tip)
        self.maps_table.bind('<Leave>', self.hide_map_tip)
        self.maps_table.bind('<Double-1>', self.show_map_details)
        self.map_rows = {}
        self.map_queue = deque()
        self.map_active = None
        self.map_queue_total = self.map_queue_done = self.map_queue_cancelled = 0
        self.map_queue_errors = []
        self.map_index_rows = None
        self.map_index_busy = False
        self.lobby_map_catalog_busy = False
        self.lobby_map_catalog_pending = False
        self.map_state_busy = False
        self.map_state_version = None
        self.map_state_retry = None
        footer = tk.Frame(panel, bg=PANEL, padx=12, pady=8)
        if self.embedded:
            footer.pack(side='bottom', fill='x', before=table)
        else:
            footer.pack(fill='x')
        footer.grid_columnconfigure(0, weight=1)
        buttons = tk.Frame(footer, bg=PANEL)
        buttons.grid(row=0, column=0, sticky='ew')
        self.map_download = self.button(buttons, 'Download selected', self.queue_selected_maps)
        self.map_selection_help = self.button(buttons, 'ⓘ', self.show_map_selection_help, False)
        self.map_selection_help.configure(padx=8)
        self.map_remove = self.button(buttons, 'Remove download', self.remove_map_download, False)
        self.map_refresh = self.button(buttons, 'Refresh', self.refresh_maps, False)
        map_buttons = [self.map_download, self.map_selection_help, self.map_remove, self.map_refresh]
        if map_details is not None:
            self.map_details_button = self.button(buttons, 'Details', self.show_map_details, False)
            map_buttons.append(self.map_details_button)
        if self.embedded:
            self.wrap_button_row(map_buttons, float('inf'))
            buttons.bind('<Configure>', lambda event: self.wrap_button_row(map_buttons, event.width))
        else:
            for button in map_buttons:
                button.pack(side='left', padx=(0, 8))

        self.map_selection_notice = tk.StringVar()
        self.map_queue_notice = tk.StringVar()
        self.maps_notice = tk.StringVar()
        self.lobby_map_catalog_notice = tk.StringVar()
        for index, notice in enumerate((self.map_selection_notice, self.map_queue_notice, self.maps_notice,
                                        self.lobby_map_catalog_notice), 1):
            status = tk.Frame(footer, bg=PANEL)
            status.grid(row=index, column=0, sticky='ew', pady=(6, 0))
            if notice is self.map_queue_notice:
                self.map_queue_controls = tk.Frame(status, bg=PANEL)
                self.map_cancel_selected = self.button(
                    self.map_queue_controls, 'Cancel selected', self.cancel_selected_maps, False)
                self.map_cancel_all = self.button(self.map_queue_controls, 'Cancel all', self.cancel_all_maps, False)
                self.map_cancel_selected.pack(side='left', padx=(0, 8))
                self.map_cancel_all.pack(side='left')
            tk.Label(status, textvariable=notice, bg=PANEL, fg=MUTED, anchor='w', justify='left',
                     wraplength=260 if notice is self.map_queue_notice else 480).pack(
                         side='left', fill='x', expand=True)

            def update_status(*_, value=notice, row=status):
                if value.get():
                    row.grid()
                else:
                    row.grid_remove()

            notice.trace_add('write', update_status)
            update_status()

    def show_map_selection_help(self):
        if self.map_selection_help_window is not None:
            self.map_selection_help_window.lift()
            return

        window = self.map_selection_help_window = tk.Toplevel(self.root, bg=PANEL, padx=16, pady=14)
        window.title('Select several maps')
        window.transient(self.root)
        window.resizable(False, False)
        text = self.label(window, 'Ctrl-click individual maps or Shift-click to select a range. '
                                  'Then choose Download selected.', 10, bg=PANEL)
        text.configure(wraplength=365, justify='left')
        text.pack(fill='x')

        def dismiss():
            self.map_selection_help_window = None
            window.destroy()
            if not self.map_selection_help_seen:
                self.map_selection_help_seen = True
                try:
                    path = self.map_selection_help_path
                    path.parent.mkdir(parents=True, exist_ok=True)
                    save_json(path, {'dismissed': True})
                except OSError as exc:
                    logging.getLogger(__name__).warning('Could not save Maps help dismissal: %s', exc)

        self.button(window, 'Got it', dismiss).pack(anchor='e', pady=(12, 0))
        window.protocol('WM_DELETE_WINDOW', dismiss)
        window.bind('<Escape>', lambda _event: dismiss())

    def map_summary(self, map_id):
        """The host's credit and short description for a map (capabilities mapInfo), or None."""
        if map_details is None or not isinstance(map_id, str):
            return None
        block = self.caps.get('mapInfo')
        if block is not self.map_info_block:
            self.map_info_block, self.map_info = block, map_details.summaries(self.caps)
        return self.map_info.get(map_id.casefold())

    def render_lobby_map_credit(self):
        if not hasattr(self, 'lobby_map_credit'):
            return
        chosen = (self.map_name if getattr(self, 'room', None) is not None else self.create_map_name).get()
        identity = self.map_choice_id(chosen)
        entry = self.map_summary(identity)
        self.lobby_map_credit.set(entry.get('credit', '') if entry else '')

    def show_map_tip(self, event):
        row = self.maps_table.identify_row(event.y)
        text = map_details.hover_text(self.map_summary(row)) if map_details is not None and row else ''
        if row != self.map_tip_row or not text:
            self.hide_map_tip()
        if not text:
            return
        if self.map_tip is None:
            self.map_tip_row = row
            tip = self.map_tip = tk.Toplevel(self.maps_table)
            tip.wm_overrideredirect(True)
            tk.Label(tip, text=text, bg=PANEL, fg=TEXT, padx=8, pady=4, justify='left', wraplength=360,
                     font=('Segoe UI', 9)).pack()
        self.map_tip.wm_geometry(f'+{event.x_root + 16}+{event.y_root + 12}')

    def hide_map_tip(self, _event=None):
        if self.map_tip is not None:
            self.map_tip.destroy()
        self.map_tip = self.map_tip_row = None

    def show_map_details(self, event=None):
        """A read-only window with everything published about the selected map (#273)."""
        identity = self.maps_table.identify_row(event.y) if event is not None else (
            self.maps_table.focus() or next(iter(self.maps_table.selection()), ''))
        row = self.map_rows.get(identity)
        if map_details is None or row is None:
            return
        self.hide_map_tip()
        entry = self.map_summary(row['id'])
        name = self.map_columns.get(identity, {}).get('name') or row['label']
        window = tk.Toplevel(self.root, bg=BG, padx=22, pady=18)
        window.title(f'{name} details')
        window.transient(self.root)
        window.bind('<Escape>', lambda _event: window.destroy())
        self.label(window, name, 18, True).pack(anchor='w', pady=(0, 10))
        body = tk.Frame(window, bg=PANEL)
        body.pack(fill='both', expand=True)
        text = tk.Text(body, bg=PANEL, fg=TEXT, wrap='word', width=64, height=20, relief='flat', padx=10, pady=8,
                       font=('Segoe UI', 10), highlightthickness=0)
        scrollbar = ttk.Scrollbar(body, orient='vertical', command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        text.pack(side='left', fill='both', expand=True)
        text.tag_configure('heading', foreground=ACCENT, font=('Segoe UI', 10, 'bold'))

        def fill(doc=None, note=None):
            if not window.winfo_exists():
                return
            text.configure(state='normal')
            text.delete('1.0', 'end')
            for heading, value in map_details.details_sections(name, entry, doc):
                text.insert('end', heading + '\n', 'heading')
                text.insert('end', value + '\n\n')
            if note:
                text.insert('end', note, 'heading')
            text.configure(state='disabled')

        key = (row['id'].casefold(), (entry or {}).get('sha256'))
        if key in self.map_info_docs:
            fill(self.map_info_docs[key])
        elif entry and map_details.can_request(self.caps):
            fill(note='Loading the full map text…')
            results, lobby = self.access_messages, self.lobby

            def worker():
                try:
                    doc = map_details.fetch(lobby, row['id'])
                except (CommunityError, OSError, ValueError, TypeError, RecursionError):
                    results.put(lambda: fill(note='The full map text could not be loaded.'))
                    return
                def done():
                    self.map_info_docs[key] = doc
                    fill(doc)
                results.put(done)

            threading.Thread(target=worker, name='map-info', daemon=True).start()
        else:
            fill()
        self.button(window, 'Close', window.destroy, False).pack(anchor='e', pady=(12, 0))

    def select_all_maps(self, _event=None):
        self.maps_table.selection_set(self.maps_table.get_children())
        return 'break'

    def sort_maps(self, column):
        previous, descending = self.map_sort or (None, False)
        self.map_sort = column, not descending if previous == column else False
        self.order_maps()

    def refresh_map_columns(self):
        if self.maps_panel is not None and self.map_rows:
            self.render_map_rows(list(self.map_rows.values()))

    def map_row_columns(self, row):
        if map_details is None:
            return {'name': row['label'], 'game': row.get('gameTag', ''), 'source_version': '', 'version': '',
                    'store': '', 'server': ''}
        block = self.caps.get('mapListing')
        if block is not self.map_listing_block:
            self.map_listing_block, self.map_listing = block, map_details.listings(self.caps)
        listing = self.map_listing.get(row['id'].casefold()) if not row.get('store_only') else None
        columns = map_details.map_columns(row, listing)
        columns['store'], columns['server'] = map_details.store_map_columns(
            row, columns['version'], self.map_store_catalog)
        return columns

    def order_maps(self):
        column, descending = self.map_sort or ('name', False)
        query = self.map_search.get()
        def key(identity):
            if map_details is None:
                return self.map_columns[identity]['name'].casefold()
            row = self.map_rows[identity]
            if column == 'status':
                row = dict(row, state=self.map_local_status(row))
            return map_details.sort_key(column, row, self.map_columns[identity], descending)
        shown = []
        for identity in self.map_rows:
            if not self.maps_table.exists(identity):
                continue
            if not map_details or map_details.matches(query, self.map_rows[identity], self.map_columns[identity]):
                shown.append(identity)
            else:
                self.maps_table.selection_remove(identity)
                self.maps_table.detach(identity)
        for index, identity in enumerate(sorted(shown, key=key, reverse=descending)):
            self.maps_table.move(identity, '', index)
        arrow = ' \u25bc' if descending else ' \u25b2'
        for name, label in self.map_headings.items():
            self.maps_table.heading(name, text=label + arrow if self.map_sort and name == column else label)

    def queued_map_ids(self):
        identities = {row['id'] for row in self.map_queue}
        if self.map_active is not None:
            identities.add(self.map_active[0]['id'])
        return identities

    def can_queue_map(self, row):
        # Capability rows are placeholders until the verified per-map index arrives.
        return (self.map_index_rows is not None
                and not row.get('store_only')
                and row['state'] in ('Checking…', 'Not downloaded', 'Update available'))

    def render_map_controls(self):
        selected = self.maps_table.selection()
        rows = [self.map_rows[identity] for identity in selected if identity in self.map_rows]
        queued = self.queued_map_ids()
        # An explicit download verifies and reuses local files independently of the catalog scan.
        downloadable = [row for row in rows if self.can_queue_map(row)]
        new = [row for row in downloadable if row['id'] not in queued]
        checking = sum(row['state'] == 'Checking…' for row in rows)
        summary = ''
        if rows:
            summary = f'{len(rows)} selected'
            if new:
                total = sum(row['bytes'] for row in new)
                summary += f' · {len(new)} to download'
                if total:
                    summary += f' · up to {total/1024**2:,.1f} MiB'
            if checking:
                summary += f' · Checking {checking}'
            elif queued.intersection(selected):
                summary += ' · Already in queue'
            elif all(row.get('store_only') for row in rows):
                summary += ' · No verified server download'
            elif not new:
                summary += ' · No download needed'
        self.map_selection_notice.set(summary)
        enabled = self.map_sync.session_enabled
        idle_game = self.game_status in ('idle', 'stopped', 'finished', 'failed')
        removable = (len(rows) == 1 and rows[0]['removable'] and rows[0]['id'] not in queued)
        refresh_busy = self.map_index_busy or self.lobby_map_catalog_busy
        self.map_refresh.configure(state='normal' if enabled and not refresh_busy else 'disabled')
        self.map_download.configure(state='normal' if enabled and new else 'disabled')
        self.map_remove.configure(state='normal' if enabled and removable and idle_game
                                  and not self.controls_busy else 'disabled')
        self.map_cancel_selected.configure(state='normal' if queued.intersection(selected) else 'disabled')
        self.map_cancel_all.configure(state='normal' if queued else 'disabled')
        if queued:
            if not self.map_queue_controls.winfo_manager():
                self.map_queue_controls.pack(side='right', padx=(8, 0))
        else:
            self.map_queue_controls.pack_forget()
        self.render_map_queue_progress()

    def render_map_queue_progress(self):
        if self.map_active is not None:
            row, cancelled = self.map_active
            progress = self.map_sync.progress if self.map_sync.notice_target == row['id'] else None
            detail = f' · {progress[0]:,}/{progress[1]:,} files' if progress and progress[1] else ''
            action = 'Cancelling' if cancelled.is_set() else 'Downloading'
            self.update_map_local_status(row['id'])
            self.map_queue_notice.set(f'{action} {row["label"]}{detail} · '
                                      f'{self.map_queue_done}/{self.map_queue_total} maps processed')
        elif self.map_queue_total:
            failed = len(self.map_queue_errors)
            complete = self.map_queue_done - self.map_queue_cancelled - failed
            summary = f'{complete} downloaded · {self.map_queue_cancelled} cancelled · {failed} failed'
            if failed:
                summary += '\n' + self.map_queue_errors[-1]
            self.map_queue_notice.set(summary)

    def render_map_import(self, snapshot):
        """Mark the map being imported on the Maps page, and each map the import installed as Downloaded (#1106)."""
        current = snapshot['map']
        if current != self.map_import_current:
            previous, self.map_import_current = self.map_import_current, current
            for identity in (previous, current):
                if identity is not None:
                    self.update_map_local_status(identity)
        finished = set(snapshot['finished'][self.map_import_shown:])
        if finished:
            self.map_import_shown = len(snapshot['finished'])
            if finished.intersection(self.map_rows):
                self.render_map_rows([dict(item, state='Downloaded', removable=True) if identity in finished
                                      else item for identity, item in self.map_rows.items()])

    def map_local_status(self, row):
        if self.map_archive_busy and self.map_import_current is not None and row['id'] == self.map_import_current:
            return 'Importing…'
        if self.map_active is not None:
            active, cancelled = self.map_active
            if (active['id'], active.get('manifestHash')) == (row['id'], row.get('manifestHash')):
                return 'Cancelling…' if cancelled.is_set() else 'Downloading…'
        return row['state']

    def update_map_local_status(self, identity):
        if identity in self.map_rows and self.maps_table.exists(identity):
            status = self.map_local_status(self.map_rows[identity])
            if self.maps_table.set(identity, 'status') != status:
                self.maps_table.set(identity, 'status', status)
                if self.map_sort and self.map_sort[0] == 'status':
                    self.order_maps()

    def render_map_rows(self, rows):
        if map_details is not None:
            rows = map_details.store_map_rows(rows, self.map_store_catalog)
        updated = {row['id']: row for row in rows}
        block = self.caps.get('mapListing')
        catalog = self.map_store_catalog
        if updated == self.map_rows and block is self.map_columns_block and catalog == self.map_store_columns_block:
            return
        self.map_columns_block = block
        self.map_store_columns_block = catalog
        self.map_headings['store'] = f"Store ({catalog['channel']})" if catalog is not None else 'Store version'
        selected = self.maps_table.selection()
        focus = self.maps_table.focus()
        scroll = self.maps_table.yview()[0]
        # Retain prior row order for stable sorting and preserve selection on live refresh.
        order = list(dict.fromkeys((*self.maps_table.get_children(), *updated)))
        self.maps_table.delete(*(identity for identity in self.map_rows if self.maps_table.exists(identity)))
        self.map_rows = updated
        self.map_columns = {identity: self.map_row_columns(row) for identity, row in updated.items()}
        for identity in order:
            row = updated.get(identity)
            if row is None:
                continue
            size = f"{row['bytes']/1024**2:,.1f} MiB" if 'bytes' in row else ''
            columns = self.map_columns[identity]
            self.maps_table.insert('', 'end', iid=identity,
                                   values=(columns['name'], columns['game'], columns['source_version'],
                                           columns['version'], columns['store'], columns['server'], size,
                                           self.map_local_status(row)))
        self.order_maps()
        self.maps_table.selection_set(tuple(identity for identity in selected if identity in updated))
        if focus in updated:
            self.maps_table.focus(focus)
        self.maps_table.yview_moveto(scroll)
        self.render_map_controls()

    def fetch_map_rows(self, work, finished):
        results = self.access_messages

        def worker():
            try:
                rows, error = work(), None
            except (CommunityError, OSError, ValueError, TypeError, RecursionError) as exc:
                rows, error = None, str(exc)
            results.put(lambda: finished(rows, error))

        threading.Thread(target=worker, name='maps-catalog', daemon=True).start()

    def refresh_lobby_map_catalog(self):
        if self.closing or self.caps.get('mapFileSync') != CATALOG_VERSION or 'maps' not in self.caps:
            return
        if self.lobby_map_catalog_busy:
            self.lobby_map_catalog_pending = True
            return
        self.lobby_map_catalog_busy = True

        def loaded(caps, _error):
            self.lobby_map_catalog_busy = False
            maps = caps.get('maps') if caps is not None and caps.get('mapFileSync') == CATALOG_VERSION else None
            if caps is not None:
                self.take_settings(caps)
            self.lobby_map_catalog_notice.set('Could not refresh lobby maps. Try again.' if maps is None else '')
            self.render_map_controls()
            if maps is not None:
                map_caps = {key: caps.get(key) for key in
                            ('maps', 'mapInfo', 'lobbyModes', 'mapListing', 'mapListingVersion')}
                if any(self.caps.get(key) != value for key, value in map_caps.items()):
                    listing_changed = any(self.caps.get(key) != map_caps[key]
                                          for key in ('mapListing', 'mapListingVersion'))
                    self.caps = dict(self.caps, **map_caps)
                    self.render_lobby_map_credit()
                    if listing_changed:
                        self.refresh_map_columns()
                    if self.room is None or listing_changed:
                        self.render(self.room)
            if self.lobby_map_catalog_pending:
                self.lobby_map_catalog_pending = False
                self.refresh_lobby_map_catalog()

        self.fetch_map_rows(self.lobby.capabilities, loaded)

    def refresh_maps(self):
        if not self.capabilities_loaded or self.map_index_busy:
            return
        if not self.map_sync.session_enabled:
            self.maps_notice.set('Per-map downloads are unavailable on this server.')
            self.render_map_controls()
            return
        self.map_state_retry = None
        self.refresh_lobby_map_catalog()
        self.refresh_map_store_catalog()
        self.map_index_busy = True
        if not self.map_rows:
            self.maps_notice.set('Checking map catalog…')

        def loaded(rows, error):
            self.map_index_busy = False
            if error is not None:
                self.maps_notice.set('Map list may be out of date. ' + error if self.map_rows else error)
            else:
                self.maps_notice.set('')
                if rows is not self.map_index_rows:
                    self.map_index_rows = rows
                    self.map_state_version = None
                    self.render_map_rows([
                        dict(row, state=previous['state'], removable=previous['removable'])
                        if (previous := self.map_rows.get(row['id'])) is not None
                        and previous.get('manifestHash') == row['manifestHash']
                        else dict(row, state='Checking…', removable=False) for row in rows
                    ])
                self.refresh_map_states()
            self.render_map_controls()

        self.fetch_map_rows(self.map_sync.refresh_map_index, loaded)
        self.render_map_controls()

    def refresh_map_store_catalog(self):
        if (map_details is None or self.map_store_catalog_busy
                or self.caps.get(MAP_STORE_CATALOG_CAPABILITY) != MAP_STORE_CATALOG_VERSION):
            return
        self.map_store_catalog_busy = True

        def loaded(catalog, error):
            self.map_store_catalog_busy = False
            if self.closing:
                return
            if error is not None:
                previous = self.map_store_catalog
                if previous is not None:
                    catalog = dict(previous, stale=True)
            self.map_store_catalog = catalog
            self.render_map_rows(list(self.map_rows.values()))

        self.fetch_map_rows(self.map_sync.map_store_catalog, loaded)

    def refresh_map_states(self):
        index = self.map_index_rows
        version = self.map_sync.local_version
        if index is None or self.map_state_busy or self.map_state_version == version:
            return
        retry = self.map_state_retry
        if retry is not None and retry[0] is index and retry[1] == version and time.monotonic() < retry[2]:
            return
        self.map_state_busy = True
        checked = 0
        progress = f'Checking local map files ({checked}/{len(index)})…'
        error_prefix = 'Could not check downloaded maps. '
        # FIX(map-list-no-rehash) #1118: the list check no longer resolves each file, so it should usually finish
        # within a second; the progress line shows only for a check that takes longer (a first start, changed files),
        # after one second even while a single slow file holds the next row back.
        # Depends on: MapSync.local_maps checking cache files by lstat and the process digest cache.
        started = time.monotonic()
        notice = self.maps_notice.get()
        show_progress = bool(index) and (not notice or notice.startswith(error_prefix))

        def current():
            return index is self.map_index_rows and version == self.map_sync.local_version

        def show_row(row):
            nonlocal checked, progress
            if not current():
                return
            checked += 1
            shown = self.maps_notice.get()
            if show_progress and (shown == progress or ((not shown or shown.startswith(error_prefix))
                                                        and time.monotonic() - started >= 1)):
                progress = f'Checking local map files ({checked}/{len(index)})…'
                self.maps_notice.set(progress)
            identity = row['id']
            if row != self.map_rows.get(identity) and self.maps_table.exists(identity):
                self.map_rows[identity] = row
                self.update_map_local_status(identity)

        def report_row(row):
            self.access_messages.put(lambda: show_row(row))

        def reveal():
            nonlocal progress
            if not self.map_state_busy or not current():
                return
            shown = self.maps_notice.get()
            if not shown or shown.startswith(error_prefix):
                progress = f'Checking local map files ({checked}/{len(index)})…'
                self.maps_notice.set(progress)

        if show_progress:
            self.root.after(1000, reveal)

        def loaded(rows, error):
            self.map_state_busy = False
            if self.maps_notice.get() == progress:
                self.maps_notice.set('')
            if not current():
                self.refresh_map_states()
                return
            if error is not None:
                # Polling can recover from a transient error without retrying every frame.
                self.map_state_retry = (index, version, time.monotonic() + 5)
                if not self.maps_notice.get():
                    self.maps_notice.set(error_prefix + error)
                return
            self.map_state_retry = None
            self.map_state_version = version
            if self.maps_notice.get().startswith(error_prefix):
                self.maps_notice.set('')  # the earlier error is gone: this check worked
            self.render_map_rows(rows)

        self.fetch_map_rows(lambda: self.map_sync.local_maps(index, on_row=report_row), loaded)

    def queue_selected_maps(self):
        if not self.map_sync.session_enabled:
            return
        selected = set(self.maps_table.selection())
        queued = self.queued_map_ids()
        rows = [self.map_rows[identity] for identity in self.maps_table.get_children()
                if identity in selected and identity not in queued
                and self.can_queue_map(self.map_rows[identity])]
        if not rows:
            return
        if not queued:
            self.map_queue_total = self.map_queue_done = self.map_queue_cancelled = 0
            self.map_queue_errors.clear()
        self.map_queue.extend(rows)
        self.map_queue_total += len(rows)
        self.download_next_map()
        self.render_map_controls()

    def download_next_map(self):
        if self.closing or self.map_active is not None or not self.map_queue:
            return
        row = self.map_queue.popleft()
        cancelled = threading.Event()
        self.map_active = (row, cancelled)

        def check():
            if cancelled.is_set():
                raise CommunityError('Map download cancelled.')
            return False

        def download():
            return self.map_sync.sync_map(row['id'], row['contentHash'], row['manifestHash'],
                                         obsolete=check, notice_target=row['id'])

        def complete(_, error):
            self.map_active = None
            self.update_map_local_status(row['id'])
            self.map_queue_done += 1
            if error:
                if cancelled.is_set():
                    self.map_queue_cancelled += 1
                else:
                    self.map_queue_errors.append(f'{row["label"]}: {error}')
            else:
                displayed = self.map_rows.get(row['id'])
                if displayed and row['manifestHash'] == displayed.get('manifestHash'):
                    self.render_map_rows([
                        dict(item, state='Downloaded', removable=True) if item is displayed else item
                        for item in self.map_rows.values()
                    ])
            self.map_state_version = None
            self.refresh_map_states()
            if not self.map_queue and self.map_queue_done > self.map_queue_cancelled + len(self.map_queue_errors):
                self.refresh_lobby_map_catalog()
            self.download_next_map()
            self.render_map_controls()

        self.fetch_map_rows(download, complete)

    def cancel_selected_maps(self):
        self.cancel_maps(set(self.maps_table.selection()))

    def cancel_all_maps(self):
        self.cancel_maps(self.queued_map_ids())

    def cancel_maps(self, identities):
        before = len(self.map_queue)
        self.map_queue = deque(row for row in self.map_queue if row['id'] not in identities)
        cancelled = before - len(self.map_queue)
        self.map_queue_done += cancelled
        self.map_queue_cancelled += cancelled
        if self.map_active is not None and self.map_active[0]['id'] in identities:
            self.map_active[1].set()
        self.render_map_controls()

    def remove_map_download(self):
        selected = self.maps_table.selection()
        if len(selected) != 1 or self.controls_busy or self.game_status not in ('idle','stopped','finished','failed'):
            return
        identity = selected[0]
        if not self.map_rows[identity]['removable'] or identity in self.queued_map_ids():
            return
        def work():
            try:
                self.map_sync.remove_map(identity)
            except (CommunityError, OSError, ValueError) as exc:
                return str(exc)
            return None

        def complete(error):
            if error:
                self.maps_notice.set(error)
            self.map_state_version = None
            self.refresh_map_states()

        self.run_async(work, complete)

    def offer_retail_import(self, settings_dir, check, apply):
        """Offer the retail import inline without interrupting lobby setup."""
        from player_profile import remember_retail_import_prompt, retail_import_prompt_pending

        if self.retail_import_row is not None or self.closing:
            return
        try:
            if not retail_import_prompt_pending(settings_dir) or check() is None:
                return
        except (OSError, ValueError):
            return
        row = self.retail_import_row = tk.Frame(self.entry_panel, bg=PANEL)
        row.grid(row=13, column=0, sticky='ew', pady=(10, 0))
        if self.lobby_layout:
            row.grid_remove()
        actions = tk.Frame(row, bg=PANEL)
        actions.pack(fill='x')
        notice = tk.StringVar(row)
        message = tk.Label(row, textvariable=notice, bg=PANEL, fg=MUTED, justify='left', anchor='w')
        row.bind('<Configure>', lambda event: message.configure(wraplength=max(1, event.width)))
        message.pack(fill='x')

        def complete(result):
            try:
                remember_retail_import_prompt(settings_dir, 'done')
            except (OSError, ValueError):
                result += ' Starter could not save your import preference.'
            actions.destroy()
            self.retail_import_complete = None
            notice.set(result)

        self.retail_import_complete = complete

        def dismiss():
            try:
                remember_retail_import_prompt(settings_dir, 'dismissed')
            except (OSError, ValueError):
                notice.set('Starter could not save your choice. Try again.')
                return
            self.retail_import_complete = None
            row.destroy()
            self.retail_import_row = None

        def import_settings():
            if self.controls_busy or self.game_status not in ('idle', 'stopped', 'finished', 'failed'):
                notice.set('Close TRIBES 3 and wait for Starter to finish its current action.')
                return
            try:
                result = apply()
            except (OSError, ValueError) as exc:
                notice.set(str(exc))
                return
            complete(result)

        self.button(actions, 'Import retail settings', import_settings).pack(side='left')
        self.button(actions, 'Dismiss', dismiss, False).pack(side='left', padx=(8, 0))

    def offer_windows_retail_import(self, workspace):
        from player_profile import import_retail_settings, user_profile_root, windows_retail_import_offer

        try:
            root = user_profile_root()
        except (OSError, ValueError):
            return

        def apply():
            changed = import_retail_settings(root=root, workspaces=(workspace,), first_launch=True)
            return ('Retail settings imported. They apply the next time you open the game.'
                    if changed else 'Your community settings already match the saved retail settings.')

        self.offer_retail_import(root, lambda: windows_retail_import_offer(root, (workspace,)), apply)

    def hide_inline_panels(self):
        if self.embedded:
            for name in ('settings_window', 'connection_window', 'map_credits_window', 'switch_window'):
                panel = getattr(self, name, None)
                if panel is not None and panel.winfo_exists():
                    panel._phoenix_panel.pack_forget()

    # FIX(settings-panel-wheel) #550
    # Depends on: widget bindings running before TCombobox's selection binding.
    @staticmethod
    def scroll_info(canvas, event):
        delta = {4: 1, 5: -1}.get(event.num, event.delta)
        if delta:
            canvas.yview_scroll(-1 if delta > 0 else 1, 'units')
            return 'break'

    def build_inline_info_panel(self):
        shell = tk.Frame(self.root, bg=BG)
        scroll = ttk.Scrollbar(shell, orient='vertical')
        canvas = tk.Canvas(shell, bg=BG, borderwidth=0, highlightthickness=0)
        scroll.configure(command=canvas.yview)
        canvas.pack(side='left', fill='both', expand=True)
        content = tk.Frame(canvas, bg=BG, padx=18, pady=12)
        item = canvas.create_window(0, 0, window=content, anchor='nw')
        content.bind('<Configure>', lambda _event: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(item, width=event.width))
        content._phoenix_panel = shell

        def yview(first, last):
            scroll.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                scroll.pack_forget()
            elif not scroll.winfo_manager():
                scroll.pack(side='right', fill='y', before=canvas)

        def wheel(event):
            if (shell.winfo_ismapped() and str(event.widget).startswith(str(shell) + '.')
                    and not isinstance(event.widget, (ttk.Treeview, ttk.Combobox, ttk.Scrollbar))):
                return self.scroll_info(canvas, event)

        canvas.configure(yscrollcommand=yview)
        sequences = ['<MouseWheel>']
        if shell.tk.call('tk', 'windowingsystem') == 'x11':
            sequences.extend(('<Button-4>', '<Button-5>'))
        for sequence in sequences:
            self.root.bind(sequence, wheel, add='+')

        def bind_pickers(parent):
            for child in parent.winfo_children():
                if isinstance(child, ttk.Combobox):
                    # The open popdown is a separate listbox and keeps its own scrolling.
                    for sequence in sequences:
                        child.bind(sequence, lambda event: self.scroll_info(canvas, event), add='+')
                else:
                    bind_pickers(child)

        content.bind_pickers = bind_pickers
        return content

    def arrange_info_columns(self, parent, cards):
        def layout(event):
            columns = 2 if event.width >= parent.winfo_pixels('7.2i') else 1
            parent.columnconfigure(0, weight=1, uniform='info')
            parent.columnconfigure(1, weight=columns - 1, uniform='info' if columns == 2 else '')
            for index, card in enumerate(cards):
                row, column = divmod(index, columns)
                card.grid(row=row, column=column, sticky='nsew', pady=(0, 12),
                          padx=(0, 12) if columns == 2 and column == 0 else 0)

        parent.bind('<Configure>', layout)

    def info_panel(self, name, title):
        existing = getattr(self, name, None)
        if self.embedded:
            self.hide_inline_panels()
            for panel in self.root.pack_slaves():
                if panel not in (self.release_progress, self.fullscreen_status):
                    panel.pack_forget()
            window = existing if existing is not None and existing.winfo_exists() else None
            if window is None:
                window = self.build_inline_info_panel()
                setattr(self, name, window)
            window._phoenix_panel.pack(fill='both', expand=True)
            return None if window is existing else window
        if existing is not None and existing.winfo_exists():
            existing.lift()
            existing.focus_set()
            return None
        window = tk.Toplevel(self.root, bg=BG, padx=24, pady=20)
        setattr(self, name, window)
        window.title(title)
        window.transient(self.root)
        window.resizable(False, False)
        return window

    def show_settings(self):
        from player_profile import ProfileError, import_retail_settings

        window = self.info_panel('settings_window', 'Settings')
        if window is None:
            return
        profile = game = window
        if self.embedded:
            self.panel_heading(window, 'Settings')
            switch = tk.Frame(window, bg=BG)
            switch.pack(fill='x', pady=(0, 8))
            columns = tk.Frame(window, bg=BG)
            graphics = tk.Frame(window, bg=BG)
            from phoenix_menu_panels import build_tribes_display, build_tribes_profile, build_tribes_settings

            palette = BG, PANEL, MUTED
            build_tribes_settings(self, graphics, palette)

            audio = window._phoenix_tribes_audio = tk.Frame(window, bg=BG)
            build_tribes_profile(self, audio, palette, 'audio')
            voice = tk.Frame(window, bg=BG)
            build_tribes_profile(self, voice, palette, 'voice')
            audio_tabs = tk.Frame(window, bg=BG)
            categories = tk.Frame(window, bg=BG)
            display = tk.Frame(window, bg=BG)
            build_tribes_display(self, display, palette)
            sections = window._phoenix_tribes_sections = {'graphics': graphics, 'display': display}
            for name in ('hud', 'camera', 'controls', 'inheritance'):
                page = sections[name] = tk.Frame(window, bg=BG)
                build_tribes_profile(self, page, palette, name)

            def show_group(group):
                if group is not display:
                    display.cancel_preview()
                categories.pack_forget()
                audio_tabs.pack_forget()
                for page in (columns, audio, voice, *sections.values()):
                    page.pack_forget()
                if group in sections.values():
                    categories.pack(fill='x')
                elif group in (audio, voice):
                    audio_tabs.pack(fill='x')
                for page, button in tabs:
                    selected = page is group or (button.master is switch and (
                        (page is graphics and group in sections.values()) or
                        (page is audio and group is voice)))
                    button.surface = self.skin_color(ACCENT if selected else '#263e52')
                    ink = '#151310' if selected else TEXT
                    button.configure(state='normal', fg=ink, activeforeground=ink)
                group.pack(fill='x', pady=(4, 0))
                if group is not columns:
                    group.load_settings()

            tabs = []
            for bar, pages in ((switch, ((columns, 'Phoenix Settings'), (graphics, 'Tribes Settings'),
                                         (audio, 'Tribes Audio'))),
                               (audio_tabs, ((audio, 'Volume'), (voice, 'Voice chat'))),
                               (categories, ((graphics, 'Graphics'), (display, 'Display'), (sections['hud'], 'Interface'),
                                             (sections['camera'], 'Camera'), (sections['controls'], 'Controls')))):
                for page, title in pages:
                    button = self.button(bar, title, lambda page=page: show_group(page), False)
                    button.pack(side='left', padx=(0, 6))
                    tabs.append((page, button))
            # FIX(native-inheritance-menu) #550
            # Depends on: native profile exchange and the retail session clearing legacy overrides.
            controls = sections['controls']
            self.button(controls, 'Projectile inheritance', lambda: show_group(sections['inheritance']),
                        False).pack(anchor='w', before=controls.winfo_children()[0], pady=(4, 6))
            show_group(columns)
            window._phoenix_tribes_settings = graphics
            profile = tk.Frame(columns, bg=BG, padx=10, pady=8)
            game = tk.Frame(columns, bg=BG, padx=10, pady=8)
            window._phoenix_game_settings = game
            self.arrange_info_columns(columns, (profile, game))
        self.add_release_channel_setting(profile)
        picker = getattr(self, 'cluster_picker', None)
        if picker is not None:
            picker.add_local_list_setting(profile)
        if self.embedded and (Path(__file__).parent / 'player_key_backup.py').is_file():
            from release_installs import starter_profile
            self.add_player_key_setting(profile, starter_profile())
        self.add_start_menu_shortcut_setting(profile)
        if self.steam_name_loader:
            self.label(profile, 'Warrior Name', 16, True).pack(anchor='w')
            self.label(profile, 'Leave blank to use your Steam name.', color=MUTED).pack(anchor='w', pady=(4, 8))
            value = tk.StringVar(profile, value=self.warrior_name)
            entry = tk.Entry(profile, textvariable=value, font=('Segoe UI', 11), bg='#20374a',
                             fg=TEXT, insertbackground=TEXT, relief='flat')
            entry.pack(fill='x', ipady=6)
            notice = tk.StringVar(profile)

            def save_name():
                try:
                    self.save_warrior_name(value.get())
                except (OSError, ValueError) as exc:
                    notice.set(str(exc))
                    return
                value.set(self.warrior_name)
                notice.set('Name saved for your next join.' if self.warrior_name else 'Using your Steam name.')

            entry.bind('<Return>', lambda _event: save_name())
            self.button(profile, 'Save name', save_name, False).pack(anchor='w', pady=(8, 0))
            tk.Label(profile, textvariable=notice, bg=BG, fg=MUTED, font=('Segoe UI', 10),
                     justify='left', wraplength=420, anchor='w').pack(fill='x', pady=(3, 10))
            if not self.embedded:
                tk.Frame(window, bg=PANEL, height=1).pack(fill='x', pady=(0, 14))
        self.label(game, 'Game settings', 16, True).pack(anchor='w')
        description = self.label(
            game, 'Copy your retail key bindings, weapon inheritance, and other game settings. '
            'Starter backs up any community settings files it replaces.', 11, color=MUTED)
        description.configure(wraplength=420, justify='left')
        description.pack(anchor='w', fill='x' if self.embedded else 'none', pady=(8, 14))
        if self.embedded:
            description.bind('<Configure>', lambda event: description.configure(wraplength=max(1, event.width)))
        status = tk.StringVar(game, value='Close TRIBES 3 before importing.')

        def import_settings():
            if self.controls_busy or self.game_status not in ('idle', 'stopped', 'finished', 'failed'):
                status.set('Close TRIBES 3 and wait for Starter to finish its current action.')
                return
            try:
                changed = import_retail_settings()
            except (OSError, ProfileError) as exc:
                status.set(str(exc))
                return
            result = ('Retail settings imported. They apply the next time you open the game.'
                      if changed else 'Your community settings already match the saved retail settings.')
            status.set(result)
            if self.retail_import_complete is not None:
                self.retail_import_complete(result)

        if self.embedded:
            from player_profile import queue_retail_import, retail_import_queued

            def refresh_import():
                try:
                    queued = retail_import_queued()
                except (OSError, ProfileError) as exc:
                    deferred.configure(state='disabled')
                    status.set(str(exc))
                    return
                deferred.configure(text='Cancel queued import' if queued else 'Import on next launch')
                status.set('Retail import queued. Exit and relaunch Phoenix to apply it.' if queued else
                           'The game saves on exit. Import before it starts next time to keep your changes.')

            def toggle_import():
                try:
                    queue_retail_import(not retail_import_queued())
                except (OSError, ProfileError) as exc:
                    status.set(str(exc))
                    return
                refresh_import()

            deferred = self.button(game, 'Import on next launch', toggle_import)
            deferred.pack(anchor='w')
            refresh_import()
        else:
            self.button(game, 'Import settings from retail', import_settings).pack(anchor='w')
            self.button(game, 'Projectile inheritance', lambda: self.show_projectile_settings(window),
                        False).pack(anchor='w', pady=(8, 0))
        if self.map_sync is not None:
            self.add_map_archive_setting(game, status)
        tk.Label(game, textvariable=status, bg=BG, fg=MUTED, font=('Segoe UI', 10),
                 justify='left', wraplength=420, anchor='w').pack(fill='x', pady=(12, 0))
        self.add_flag_marker_percent_setting(game)
        self.add_vehicle_key_setting(game)
        self.add_network_budget_setting(game)
        self.button(game, 'About this launcher', self.show_connection_info, False).pack(
            anchor='w', pady=(12, 0))
        if self.embedded:
            window.bind_pickers(window)
        else:
            window.bind('<Escape>', lambda _event: window.destroy())

    def add_map_archive_setting(self, panel, status):
        def choose_archive():
            if self.map_archive_busy:
                status.set('A map ZIP import is already running.')
                return
            if not self.map_sync.session_enabled:
                status.set('Connect to a server that supports per-map downloads first.')
                return
            file = filedialog.askopenfilename(parent=panel, title='Install maps and sound packs from ZIP',
                                              filetypes=[('ZIP archives', '*.zip')])
            if not file:
                return
            progress = MapImportProgress()
            self.map_archive_busy = True
            self.map_import, self.map_import_current, self.map_import_shown = progress, None, 0
            self.map_import_summary = ''
            button.configure(state='disabled')
            status.set('Importing maps from the ZIP. You can close Settings, the import keeps going.')
            self.fetch_map_rows(lambda: self.map_sync.import_map_archive(file, progress), complete)
            show_progress()

        def cancel_import():
            if self.map_archive_busy and self.map_import is not None:
                self.map_import.cancel.set()
                cancel.configure(state='disabled')
                show_progress(again=False)

        def show_progress(again=True):
            """The import's line, bar and Cancel button under the button while it runs (#1106)."""
            if not box.winfo_exists():
                return
            progress = self.map_import
            if not self.map_archive_busy or progress is None:
                box.pack_forget()
                return
            snapshot = progress.snapshot(self.map_sync.progress)
            left = time_left(snapshot['left'])
            line.set((snapshot['notice'] + '\n' if snapshot['notice'] else '')
                     + snapshot['text'] + (f' · {left}' if left else ''))
            bar.configure(value=round(snapshot['fraction'] * 1000))
            cancel.configure(state='disabled' if progress.cancel.is_set() else 'normal')
            if not box.winfo_manager():
                box.pack(after=button, anchor='w', fill='x', pady=(6, 0))
            if again:
                panel.after(500, show_progress)

        def complete(result, error):
            self.map_archive_busy = False
            self.map_import_current = None
            if self.closing:
                return
            self.map_state_version = None
            self.refresh_map_states()
            self.map_import_summary = error or map_import_summary(result)
            if not button.winfo_exists():
                return
            box.pack_forget()
            button.configure(state='normal')
            status.set(self.map_import_summary)

        button = self.button(panel, 'Install maps and sound packs from ZIP', choose_archive, False)
        button.pack(anchor='w', pady=(8, 0))
        box = tk.Frame(panel, bg=BG)
        line = tk.StringVar(box)
        tk.Label(box, textvariable=line, bg=BG, fg=TEXT, font=('Segoe UI', 10), justify='left',
                 wraplength=420, anchor='w').pack(fill='x')
        bar = ttk.Progressbar(box, mode='determinate', maximum=1000)
        bar.pack(fill='x', pady=(4, 0))
        cancel = self.button(box, 'Cancel import', cancel_import, False)
        cancel.pack(anchor='w', pady=(4, 0))
        if self.map_archive_busy:  # Settings opened again while an import runs
            button.configure(state='disabled')
            show_progress()
        elif self.map_import_summary:
            status.set(self.map_import_summary)

    def add_player_key_setting(self, panel, folder):
        from player_key_backup import REQUEST

        status = tk.StringVar(panel, value='Manage your private identity before your next sign-in.')

        def schedule():
            try:
                (folder / REQUEST).touch(exist_ok=False)
            except FileExistsError:
                pass
            except OSError:
                status.set('Cannot schedule player key management. Check profile access.')
                return
            status.set('Exit and reopen Phoenix Rising to back up or restore your key.')

        self.button(panel, 'Player key', schedule, False).pack(anchor='w', pady=(8, 2))
        tk.Label(panel, textvariable=status, bg=BG, fg=MUTED, wraplength=380,
                 justify='left').pack(anchor='w', pady=(0, 6))

    def add_start_menu_shortcut_setting(self, panel):
        if sys.platform != 'win32' or self.native_releases() is not None:  # not for Linux inside Proton
            return
        from release_installs import built_as_release
        if not built_as_release(ROOT):
            return
        status = self.label(panel, '', color=MUTED)
        status.configure(wraplength=420, justify='left')

        def create():
            try:
                from starter_shortcut import create_start_menu_shortcuts
                paths = create_start_menu_shortcuts(ROOT)
            except (ImportError, OSError, RuntimeError) as error:
                status.configure(text=str(error))
            else:
                names = ', '.join(path.stem for path in paths)
                status.configure(text=f'Created Start menu shortcuts for {names}.')
            status.pack(anchor='w', pady=(4, 8))

        self.button(panel, 'Create Start menu shortcuts', create, False).pack(anchor='w', pady=(0, 10))

    def installed_release_versions(self):
        native = self.native_releases()
        if native is not None:
            return native.versions_text()
        from release_channel import versions_text
        return versions_text(ROOT)

    def install_release_channel(self, channel, report):
        native = self.native_releases()
        if native is not None:
            return native.channel(channel)
        from release_channel import switch
        return switch(ROOT, channel, progress=report)

    def follow_launch_channel(self):
        """Log which channel this launch is on, and install a shortcut's channel that is not here yet.

        A Stable or Test shortcut picks the channel for this launch only (release_channel.shortcut_folder), so
        support can ask "what happens with the Test shortcut?" and read the answer in launcher.log. A channel
        with no release here is installed with progress and started, without changing the saved choice."""
        try:
            import release_channel as rc
            shortcut = rc.launch_channel()
            channel = rc.chosen(ROOT)
            how = f'{rc.label(shortcut)} shortcut, this launch only' if shortcut else 'saved choice'
            if channel is not None:
                print(f'Starter channel: {rc.label(channel)} ({rc.server_role(channel)} servers, {how}); '
                      f'{starter_version()}')
            missing = rc.launch_request(ROOT)
        except Exception as exc:  # noqa: BLE001 - never in the way of playing
            print('Shortcut channel skipped:', exc)
            return
        if missing is None or self.closing:
            return
        name = rc.label(missing)
        if _channel_switch_blocked(self, name, parent=self.root, notify=self.show_release_progress):
            return

        def install(report):
            return self.install_shortcut_channel(missing, report)

        if not self.start_release_switch(f'the newest {name} release', install):
            _channel_switch_blocked(self, name, parent=self.root, notify=self.show_release_progress, refused=True)

    def install_shortcut_channel(self, channel, report):
        from release_channel import switch
        return switch(ROOT, channel, progress=report, save=False)

    def check_linux_release_update(self, root, window, status):
        """Look up the current Linux channel before asking the player to restart."""
        # FIX(linux-same-channel-update) T3FrontEndClient#788: keep this check in Settings to avoid startup prompts.
        # Depends on: available_update filtering for a newer release on the running channel.
        from linux_release import available_update

        def can_update():
            return (self.room is None and not self.controls_busy and not self.closing
                    and self.game_status in ('idle', 'stopped', 'finished', 'failed'))

        wait_message = 'Leave your lobby, close TRIBES 3 and wait for Starter to finish before updating.'
        if not can_update():
            status.set(wait_message)
            return

        def check():
            try:
                return available_update(root), None
            except (OSError, ValueError, RuntimeError) as error:
                return None, str(error)

        def checked(result):
            if self.closing or not window.winfo_exists():
                return
            tag, error = result
            if error is not None:
                status.set(f'Could not check for Linux Starter updates. {error}')
                return
            if tag is None:
                status.set('Your Linux Starter is up to date on this channel.')
                return
            status.set(f'Linux Starter {tag} is available.')
            if not can_update():
                status.set(wait_message)
                return
            if not ask_yes_no('Linux Starter update', f'Install {tag} and restart Starter?', parent=window):
                return
            if not can_update():
                status.set(wait_message)
                return
            if self.start_release_switch(tag, lambda report: self.install_server_release(tag, report)):
                window.destroy()
            else:
                status.set('Starter is busy. Try again in a moment.')

        if self.run_async(check, checked):
            status.set('Checking for Linux Starter updates…')
        else:
            status.set('Starter is busy. Try again in a moment.')

    def add_release_channel_setting(self, window):
        """Stable or Beta (#154): production or test servers, stable or test releases, and their content index."""
        import release_channel as rc

        current = rc.current(ROOT)
        self.label(window, 'Release channel', 16, True).pack(anchor='w')
        if current is None:
            note = self.label(window, 'This is an unreleased build, so it has no release channel. Install a '
                              'Phoenix Rising release to choose Stable or Beta.', 10, color=MUTED)
            note.configure(wraplength=420, justify='left')
            note.pack(anchor='w', pady=(4, 0))
            tk.Frame(window, bg=PANEL, height=1).pack(fill='x', pady=14)
            return
        self.label(window, f'Now: {rc.label(current)} · {starter_version()} · {rc.server_role(current)} servers',
                   11, color=ACCENT).pack(anchor='w', pady=(4, 0))
        installed = self.label(window, self.installed_release_versions(), 10, color=MUTED)
        installed.configure(wraplength=420, justify='left')
        installed.pack(anchor='w', pady=(2, 6))
        choice = tk.StringVar(window, value=current)
        description = tk.StringVar(window)
        status = tk.StringVar(window)
        row = tk.Frame(window, bg=BG)
        row.pack(anchor='w')
        switch_button = self.button(window, '', lambda: switch(), False)

        def update(*_):
            wanted = choice.get()
            description.set(rc.DESCRIPTIONS[wanted])
            if wanted == current:
                switch_button.pack_forget()
                status.set('')
            else:
                switch_button.configure(text=f'Switch to {rc.label(wanted)} and restart')
                switch_button.pack(anchor='w', pady=(8, 0), before=notice)

        def switch():
            wanted = choice.get()
            if wanted == current or self.closing:
                return
            name = rc.label(wanted)
            if _channel_switch_blocked(self, name, parent=window, notify=status.set):
                return
            status.set('')
            if not ask_yes_no(
                    'Release channel',
                    f'Switch to {name}?\n\n{rc.DESCRIPTIONS[wanted]}\n\nStarter restarts in the newest {name} '
                    'release. The first time, it downloads only the files it does not have yet; after that both '
                    'releases stay installed, and switching downloads only a newer release. Your maps, settings '
                    'and player key are shared between Stable and Beta.', parent=window):
                return

            # The confirmation runs the UI loop, so the lobby or game may have changed.
            if _channel_switch_blocked(self, name, parent=window, notify=status.set):
                return

            def install(report):
                return self.install_release_channel(wanted, report)

            if self.start_release_switch(f'the newest {name} release', install):
                window.destroy()
            else:
                _channel_switch_blocked(self, name, parent=window, notify=status.set, refused=True)

        for channel in ('stable', 'test'):
            tk.Radiobutton(row, text=rc.label(channel), value=channel, variable=choice, command=update,
                           bg=BG, fg=TEXT, selectcolor=PANEL, activebackground=BG, activeforeground=TEXT,
                           font=('Segoe UI', 11)).pack(side='left', padx=(0, 18))
        tk.Label(window, textvariable=description, bg=BG, fg=MUTED, font=('Segoe UI', 10),
                 justify='left', wraplength=420, anchor='w').pack(fill='x', pady=(4, 0))
        notice = tk.Label(window, textvariable=status, bg=BG, fg=MUTED, font=('Segoe UI', 10),
                          justify='left', wraplength=420, anchor='w')
        notice.pack(fill='x', pady=(4, 0))
        native = self.native_releases()
        linux_root = native.package if native is not None else ROOT
        if (native is not None or sys.platform.startswith('linux')) and (linux_root / 'linux-support.json').is_file():
            self.button(window, 'Check for updates',
                        lambda: self.check_linux_release_update(linux_root, window, status), False).pack(
                            anchor='w', pady=(8, 0), before=notice)
        update()
        tk.Frame(window, bg=PANEL, height=1).pack(fill='x', pady=(10, 14))

    def add_flag_marker_percent_setting(self, window):
        from player_profile import (FLAG_MARKER_MAX, FLAG_MARKER_MIN, ProfileError, load_flag_marker_percent,
                                    save_flag_marker_percent, snap_flag_marker_percent)

        tk.Frame(window, bg=PANEL, height=1).pack(fill='x', pady=14)
        size = tk.IntVar(window, value=load_flag_marker_percent())
        size_label = tk.StringVar(window, value=f'In-world flag marker size · {size.get()}%')
        tk.Label(window, textvariable=size_label, bg=BG, fg=TEXT,
                 font=('Segoe UI', 11, 'bold'), anchor='w').pack(fill='x')
        # Windows games reread the saved size every second; the Linux join fixes it at
        # launch (#491). Either way the player is told when it takes effect.
        live = sys.platform == 'win32'
        applies = ('Changes apply right away, also in a match you are playing.' if live else
                   'Changes apply when you next join a match. A match you are in keeps its size.')
        rule = ' Shown only when the lobby has Flag indicators on.'
        size_status = tk.StringVar(window, value=applies + rule)

        def save_marker_size(*_):
            # The slider holds the real percent, the same value the game reads (#491), any whole
            # number from 25 to 100; near a notch (25/50/75/100) it settles on the notch.
            try:
                selected = snap_flag_marker_percent(size.get())
            except (tk.TclError, ValueError):
                return
            if selected != size.get():
                # Tcl runs no trace while this one runs, so the notch is set once it returns; that
                # write comes back here and is saved.
                window.after_idle(lambda: size.set(selected))
                return
            size_label.set(f'In-world flag marker size · {selected}%')
            try:
                save_flag_marker_percent(selected)
            except (OSError, ProfileError) as exc:
                size_status.set(f'Could not save flag marker size. {exc}')
            else:
                size_status.set(('Saved. ' + applies + rule) if live else
                                ('Saved. Leave and rejoin the match to see the new size.' + rule))

        slider = tk.Scale(window, from_=FLAG_MARKER_MIN, to=FLAG_MARKER_MAX, resolution=1, orient='horizontal',
                          variable=size, showvalue=False, highlightthickness=0, bg=BG, fg=TEXT,
                          troughcolor=PANEL, length=260, label='25% to 100%', tickinterval=25)
        if self.embedded:
            slider.configure(troughcolor='#293949', bg='#ffb45c', activebackground='#ffcb87',
                             width=9, sliderlength=16, sliderrelief='flat', borderwidth=0, label='',
                             tickinterval=0)  # the notch row below marks 25/50/75/100
        slider.pack(anchor='w')
        if self.embedded:
            steps = tk.Frame(window, bg=BG, width=260, height=window.winfo_pixels('.4i'))
            steps.pack(anchor='w')
            for index, label in enumerate(('25%', '50%', '75%', '100%')):
                tk.Label(steps, text='|\n' + label, bg=BG, fg=MUTED, font=('Segoe UI', 9)).place(  # a notch
                    relx=index/3, anchor='nw' if index == 0 else 'ne' if index == 3 else 'n')
        size.trace_add('write', save_marker_size)
        tk.Label(window, textvariable=size_status, bg=BG, fg=MUTED, font=('Segoe UI', 10),
                 justify='left', wraplength=420, anchor='w').pack(fill='x', pady=(4, 0))

    # FIX(direct-network-budget) #802
    # Depends on: player_profile storing only supported values and Direct reporting the last accepted rate.
    def add_network_budget_setting(self, window):
        from player_profile import NETWORK_BUDGETS, ProfileError, load_network_budget, save_network_budget
        tk.Label(window, text='Connection speed', bg=BG, fg=TEXT).pack(anchor='w', pady=(8, 0))
        picker = ttk.Combobox(window, values=list(NETWORK_BUDGETS.values()), state='readonly', width=28)
        picker.set(NETWORK_BUDGETS[load_network_budget()])
        picker.pack(anchor='w')
        note = tk.StringVar(window, value=getattr(self.lobby, 'network_budget_note', '') or
                            'Applies on the next join if the host allows it. Use Automatic if play stalls.')
        tk.Label(window, textvariable=note, bg=BG, fg=MUTED, justify='left', wraplength=420).pack(anchor='w')

        def choose(_event):
            try:
                save_network_budget(list(NETWORK_BUDGETS)[picker.current()])
            except (OSError, ProfileError) as exc:
                picker.set(NETWORK_BUDGETS[load_network_budget()])
                note.set(f'Could not save the connection speed. {exc}')
            else:
                note.set('Saved for the next join. Hosts can require a higher rate.')

        picker.bind('<<ComboboxSelected>>', choose)

    def add_vehicle_key_setting(self, window, *, proton_storage=None):
        from player_profile import (ProfileError, VEHICLE_KEYS, load_vehicle_key, load_vehicle_seat_keys,
                                    save_vehicle_key, save_vehicle_seat_keys, vehicle_key_clash)

        # FIX(vehicle-key-setting) T3FrontEndClient#859: the key for getting in and out of a vehicle.
        # Depends on: client_entry reading the saved key when a match starts, so the hint says the next match.
        tk.Frame(window, bg=PANEL, height=1).pack(fill='x', pady=14)
        tk.Label(window, text='Vehicle key: get in and out', bg=BG, fg=TEXT,
                 font=('Segoe UI', 11, 'bold'), anchor='w').pack(fill='x')
        key = tk.StringVar(window, value=load_vehicle_key())
        picker = ttk.Combobox(window, textvariable=key, values=VEHICLE_KEYS, state='readonly', width=20)
        picker.pack(anchor='w', pady=(6, 0))
        hint = tk.StringVar(window)

        # FIX(vehicle-seat-keys) T3BackEndServer#1463
        # Depends on: the join script taking a snapshot of the keys for each match.
        row = tk.Frame(window, bg=BG)
        row.pack(anchor='w', pady=(6, 0))
        saved = load_vehicle_seat_keys(proton_storage)
        seats = []
        for title, name in zip(('Driver', 'Passenger'), saved):
            tk.Label(row, text=title, bg=BG, fg=TEXT, font=('Segoe UI', 10)).pack(side='left')
            seat = ttk.Combobox(row, values=VEHICLE_KEYS, state='readonly', width=15)
            seat.set(name)
            seat.pack(side='left', padx=(4, 10))
            seats.append(seat)

        def describe(prefix=''):
            text = prefix + 'Applies from the next match.'
            if key.get() in saved:
                text += f' {key.get()} takes priority for getting out. Choose another seat key.'
            conflicts = []
            for choice in dict.fromkeys((key.get(), *saved)):
                clash = vehicle_key_clash(choice, proton_storage=proton_storage)
                if clash:
                    conflicts.append(f'{choice} is also bound in the game to: {", ".join(clash)}.')
            if conflicts:
                text += ' ' + ' '.join(conflicts) + " Choose another key or change the game's binding."
            else:
                text += ' Check game defaults in Controls too.'
            hint.set(text)

        def save_seats(_event=None):
            nonlocal saved
            pair = tuple(seat.get() for seat in seats)
            try:
                if key.get() in pair and key.get() not in saved:
                    raise ProfileError('Choose a different key from the vehicle exit key.')
                save_vehicle_seat_keys(*pair, proton_storage=proton_storage)
            except (OSError, ProfileError) as exc:
                for seat, name in zip(seats, saved):
                    seat.set(name)
                describe(f'Seat keys unchanged. {exc} ')
                return
            saved = pair
            describe('Saved. ')

        for seat in seats:
            seat.bind('<<ComboboxSelected>>', save_seats)

        def save(_event=None):
            try:
                if key.get() in saved:
                    raise ProfileError('Choose a different key from the driver and passenger keys.')
                save_vehicle_key(key.get())
            except (OSError, ProfileError) as exc:
                key.set(load_vehicle_key())
                hint.set(f'Could not save the vehicle key. {exc}')
                return
            describe('Saved. ')

        picker.bind('<<ComboboxSelected>>', save)
        describe()
        tk.Label(window, textvariable=hint, bg=BG, fg=MUTED, font=('Segoe UI', 10),
                 justify='left', wraplength=420, anchor='w').pack(fill='x', pady=(4, 0))
        tk.Label(window, text='F5/F6/F7 choose a vehicle. Left Shift boosts. W/S drives forward or back. Look up or down to aim the Grav Cycle. '
                             'Seat changes require two seats and host permission. '
                             'F8, Home and Backspace only exit if selected above.',
                 bg=BG, fg=MUTED, font=('Segoe UI', 10), justify='left', wraplength=420, anchor='w').pack(fill='x')
        return picker, hint

    def show_projectile_settings(self, parent):
        from community_transport import PROJECTILE_INHERITANCE_CLASSES
        from player_profile import ProfileError, load_projectile_settings, update_projectile_settings

        window = tk.Toplevel(parent, bg=BG, padx=22, pady=18)
        window.title('Projectile inheritance')
        window.transient(parent)
        window.resizable(False, False)
        window.grab_set()
        window.bind('<Escape>', lambda _event: window.destroy())
        self.label(window, 'Projectile inheritance', 18, True).pack(anchor='w')
        self.label(window, 'Choose how much of your movement a shot carries.\nChanges apply in your next supported match.',
                   10, color=MUTED).pack(anchor='w', pady=(5, 14))
        status = tk.StringVar(window)
        try:
            settings = load_projectile_settings()
        except (OSError, ProfileError) as exc:
            tk.Label(window, text=str(exc), bg=BG, fg=TEXT, wraplength=380).pack(anchor='w')
            return

        labels = {}
        for key, path in PROJECTILE_INHERITANCE_CLASSES.items():
            name = path.split('/')[-2]
            label = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', name)
            labels[label] = key
        weapon = tk.StringVar(window)
        select = ttk.Combobox(window, textvariable=weapon, values=tuple(sorted(labels)), state='readonly', width=32)
        select.pack(anchor='w', fill='x')
        stock = tk.BooleanVar(window)
        forward, lateral = tk.IntVar(window), tk.IntVar(window)
        controls = []
        for label, value in (('Forward', forward), ('Lateral', lateral)):
            header = tk.Frame(window, bg=BG)
            header.pack(fill='x', pady=(10, 0))
            self.label(header, label, 10, color=MUTED).pack(side='left')
            readout = tk.StringVar(window)
            tk.Label(header, textvariable=readout, bg=BG, fg=TEXT,
                     font=('Segoe UI', 10)).pack(side='right')
            slider = tk.Scale(window, from_=0, to=100, resolution=1, orient='horizontal',
                              variable=value, length=280, width=20, showvalue=False,
                              troughcolor=PANEL, activebackground=ACCENT, sliderrelief='flat',
                              borderwidth=0, highlightthickness=1, highlightbackground=BG,
                              highlightcolor=ACCENT)
            slider.pack(fill='x')
            controls.append((slider, value, readout))

        def update_controls(*_):
            use_defaults = stock.get()
            for slider, value, readout in controls:
                slider.configure(state='disabled' if use_defaults else 'normal',
                                 bg=PANEL if use_defaults else MUTED)
                # A disabled slider still sits at 0, which read as a saved 0% (#541).
                readout.set(GAME_DEFAULT_READOUT if use_defaults else f'{value.get()}%')
            key = labels.get(weapon.get())
            if key is None:
                return
            shown = None if use_defaults else [forward.get(), lateral.get()]
            if shown != settings.get(key):
                status.set(UNSAVED_PROJECTILE_STATUS)
            elif status.get() == UNSAVED_PROJECTILE_STATUS:
                status.set('')

        for variable in (stock, forward, lateral):
            variable.trace_add('write', update_controls)

        def select_weapon(_event=None):
            axes = settings.get(labels[weapon.get()])
            stock.set(axes is None)
            forward_value, lateral_value = axes if axes is not None else (0, 0)
            forward.set(forward_value)
            lateral.set(lateral_value)
            status.set('')

        def save_weapon():
            key = labels[weapon.get()]
            try:
                axes = None if stock.get() else [forward.get(), lateral.get()]
                updated = update_projectile_settings(key, axes)
            except (OSError, ValueError) as exc:
                status.set(str(exc))
                return
            settings.clear()
            settings.update(updated)
            status.set(f'Saved {weapon.get()}.')

        tk.Checkbutton(window, text='Use game defaults', variable=stock,
                       bg=BG, fg=TEXT, activebackground=BG, activeforeground=TEXT,
                       selectcolor=PANEL).pack(anchor='w', pady=(8, 0))
        self.button(window, 'Save weapon setting', save_weapon).pack(anchor='w', pady=(8, 0))
        tk.Label(window, textvariable=status, bg=BG, fg=MUTED, anchor='w',
                 justify='left', wraplength=370).pack(fill='x', pady=(7, 0))
        select.bind('<<ComboboxSelected>>', select_weapon)
        select.current(0)
        select_weapon()

    @staticmethod
    def table_scrollbar(scrollbar, first, last):
        scrollbar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            scrollbar.grid_remove()
        else:
            scrollbar.grid()

    @staticmethod
    def wrap_button_row(buttons, width):
        widths = [button.winfo_reqwidth() + 6 for button in buttons]
        columns = len(widths)
        while columns > 1 and sum(max(widths[index::columns]) for index in range(columns)) > width:
            columns -= 1
        for index, button in enumerate(buttons):
            row, column = divmod(index, columns)
            button.grid(row=row, column=column, sticky='w', padx=(0, 6), pady=(0, 4))

    def layout_live_actions(self, width):
        buttons = [self.spectate_button, self.stop_watch_button]
        if self.live_join_supported():
            buttons.insert(0, self.live_join_row)
        else:
            self.live_join_row.grid_remove()
        self.wrap_button_row(buttons, width)

    def build_play_matches(self):
        panel = self.play_matches = tk.Frame(self.play_sections, bg=PANEL, padx=12, pady=10)
        header = tk.Frame(panel, bg=PANEL)
        header.pack(fill='x', pady=(0, 8))
        self.label(header, 'Lobbies and matches', 18, True, bg=PANEL).pack(side='left')
        self.live_refresh_button = self.button(header, 'Refresh matches', self.refresh_live_matches, False)
        self.live_refresh_button.pack(side='right')

        self.live_card = table = tk.Frame(panel, bg=PANEL)
        table.pack(fill='both' if self.embedded else 'x', expand=bool(self.embedded))
        columns = (('match', 'Lobby / match', 92), ('map', 'Map', 112), ('server', 'Server', 105),
                   ('ping', 'Ping', 51), ('players', 'Players', 57), ('spectators', 'Spectators', 78),
                   ('limits', 'Score / time', 104))
        self.live_list = ttk.Treeview(table, columns=tuple(key for key, _, _ in columns),
                                     show='headings', height=1 if self.embedded else 4,
                                     selectmode='browse', style='Live.Treeview')
        for key, title, width in columns:
            self.live_list.heading(key, text=title)
            self.live_list.column(key, width=width, minwidth=width // 2,
                                  anchor='w' if key in ('match', 'map', 'server', 'limits') else 'center')
        y_scroll = ttk.Scrollbar(table, orient='vertical', command=self.live_list.yview)
        x_scroll = ttk.Scrollbar(table, orient='horizontal', command=self.live_list.xview)
        self.live_list.configure(yscrollcommand=lambda first, last: self.table_scrollbar(y_scroll, first, last),
                                 xscrollcommand=lambda first, last: self.table_scrollbar(x_scroll, first, last))
        self.live_list.grid(row=0, column=0, sticky='nsew' if self.embedded else 'ew')
        y_scroll.grid(row=0, column=1, sticky='ns')
        x_scroll.grid(row=1, column=0, sticky='ew')
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self.live_selection = None
        self.live_list.bind('<<TreeviewSelect>>', self.select_live_match)

        self.live_actions = actions = tk.Frame(panel, bg=PANEL)
        actions.pack(fill='x', pady=(8, 0))
        self.live_join_row = tk.Frame(actions, bg=PANEL)
        self.live_team = ttk.Combobox(self.live_join_row, width=len(f"{team_name('red')} (12)"), state='disabled')
        self.live_team.pack(side='left', padx=(0, 5))
        self.live_team.bind('<<ComboboxSelected>>', lambda _: self.render_live_controls(), add='+')
        self.live_join_button = self.button(self.live_join_row, 'Join match', self.join_live_selected)
        self.live_join_button.pack(side='left', padx=(0, 5))
        self.live_join_tip = None
        self.live_join_button.bind('<Enter>', self.show_live_join_tip, add='+')
        self.live_join_button.bind('<Leave>', self.hide_live_join_tip, add='+')
        self.live_join_row.bind('<Unmap>', self.hide_live_join_tip)
        self.live_join_reason = tk.StringVar()
        self.spectate_button = self.button(actions, 'Spectate', self.spectate_selected, False)
        self.stop_watch_button = self.button(actions, 'Stop watching', self.stop_watching, False)
        if self.embedded:
            actions.bind('<Configure>', lambda event: self.layout_live_actions(event.width))
        else:
            self.spectate_button.pack(side='left', padx=(0, 5))
            self.stop_watch_button.pack(side='left')
        self.live_status_label = tk.Label(panel, textvariable=self.live_status, bg=PANEL, fg=MUTED,
                                         font=('Segoe UI', 10), anchor='w', justify='left', wraplength=500)
        self.live_status_label.pack(fill='x', pady=(6, 0))
        reason = tk.Label(panel, textvariable=self.live_join_reason, bg=PANEL, fg=MUTED,
                          font=('Segoe UI', 10), anchor='w', justify='left')
        self.live_join_reason.trace_add('write', lambda *_: reason.pack(fill='x', after=self.live_status_label)
                                        if self.live_join_reason.get() else reason.pack_forget())
        self.live_summary = self.label(panel, 'F7: first person · F8: chase · Left/right click: cycle · Middle click: switch view',
                                       9, color=MUTED, bg=PANEL)
        self.live_summary.configure(justify='left')
        self.live_summary.pack(fill='x', pady=(4, 8))
        def wrap_notices(event):
            width = max(140 if self.embedded else 1, event.width - 26)
            for label in (reason, self.live_status_label, self.live_summary):
                label.configure(wraplength=width)
            self.queue_play_resize()

        panel.bind('<Configure>', wrap_notices)
        ttk.Separator(panel, orient='horizontal').pack(fill='x')
        self.label(panel, 'Match roster', 15, True, bg=PANEL).pack(anchor='w', pady=(7, 2))
        self.live_roster_status = tk.StringVar(value='Select a match to see its assigned players.')
        tk.Label(panel, textvariable=self.live_roster_status, bg=PANEL, fg=MUTED,
                 font=('Segoe UI', 9), anchor='w').pack(fill='x')
        roster = tk.Frame(panel, bg=PANEL)
        roster.pack(fill='both' if self.embedded else 'x', expand=bool(self.embedded), pady=(3, 0))
        # FIX(roster-team-sections) #1134: each team has its own half: a bar in its colour, a divider, and names that
        # start below the team's heading.
        # Depends on: both columns keeping the same width, so the middle of the table is the line between the teams.
        sections = tk.Frame(roster, bg=PANEL)
        self.live_roster_bars = {}
        for column, (team, color) in enumerate((('blue', '#78b8ff'), ('red', '#ff9393'))):
            sections.columnconfigure(column, weight=1, uniform='teams')
            bar = self.live_roster_bars[team] = tk.Frame(sections, bg=color, height=3)
            bar.grid(row=0, column=column, sticky='ew', padx=(0, 1) if team == 'blue' else (1, 0))
        sections.rowconfigure(1, weight=1)
        self.live_roster_table = ttk.Treeview(sections, columns=('blue', 'red'), show='headings',
                                             height=1 if self.embedded else 3, style='Live.Treeview')
        for team in ('blue', 'red'):
            self.live_roster_table.heading(team, text=TEAM_NAMES[team], anchor='w')
            self.live_roster_table.column(team, width=145, minwidth=70, anchor='w', stretch=True)
        self.live_roster_table.grid(row=1, column=0, columnspan=2, sticky='nsew')
        self.live_roster_table.bind(
            '<Button-1>', lambda event: 'break'
            if self.live_roster_table.identify_region(event.x, event.y) == 'separator' else None)
        self.live_roster_divider = tk.Frame(sections, bg=MUTED, width=2)
        self.live_roster_divider.place(in_=self.live_roster_table, relx=.5, rely=0, relheight=1, anchor='n')
        scroll = ttk.Scrollbar(roster, orient='vertical', command=self.live_roster_table.yview)
        self.live_roster_table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        sections.pack(side='left', fill='both' if self.embedded else 'x', expand=True)

    def browsing_live_matches(self):
        return self.current_panel == 'lobbies' and self.entry_open

    def set_live_server(self, label):
        self.connected_server_name.set(label)
        self.lobby.match_server_label = label
        for row_id, target in self.live_targets.items():
            if self.live_list.exists(row_id):
                self.live_list.set(row_id, 'server', target.get('remote_label', label))

    def set_server_selection_status(self, status):
        self.server_selection_status = status
        self.update_server_indicator()

    def update_server_indicator(self, *, connected=None):
        if connected is not None:
            self.server_online = connected
        online = self.capabilities_loaded if self.server_online is None else self.server_online
        ping = self.live_ping_ms
        connection_status = (
            ('Connected · ' + (f'{ping} ms lobby ping' if ping is not None else 'Ping unavailable'))
            if online else 'Connection interrupted' if self.server_online is False else 'Connecting…')
        self.server_connection_text.set(self.server_selection_status or connection_status)

    def set_live_ping(self, ping):
        self.live_ping_ms = ping if type(ping) is int and ping >= 0 else None
        label = f'{self.live_ping_ms} ms' if self.live_ping_ms is not None else '—'
        for row_id, target in self.live_targets.items():
            if self.live_list.exists(row_id):
                remote_ping = target.get('remote_ping')
                row_label = (f'{remote_ping} ms' if remote_ping is not None else '—') if 'remote_host' in target else label
                self.live_list.set(row_id, 'ping', row_label)
        self.update_server_indicator(connected=True if self.live_ping_ms is not None else None)

    def live_join_supported(self):
        return self.caps.get('setupLobbyDiscovery') is True or self.caps.get('privateLobbyAdmission') is True

    def live_browser_supported(self):
        return self.caps.get('spectateEnabled') is True or self.live_join_supported()

    def live_team_reason(self, target):
        if not target or target.get('setup') or target.get('rejoin'):
            return ''
        team = ('auto', 'blue', 'red')[max(0, self.live_team.current())]
        return target.get('teamBlocks', {}).get(team, '')

    def render_live_controls(self):
        supported=self.caps.get('spectateEnabled')is True
        player_admission = self.live_join_supported()
        selected=self.live_list.selection()
        target=self.live_targets.get(selected[0])if selected else None
        active=self.game_status not in ('idle','stopped','finished','failed')
        can_watch=supported and target is not None and target.get('canSpectate')is True and not active and self.watch_id is None
        self.spectate_button.configure(state='normal'if can_watch and not self.controls_busy else'disabled')
        self.stop_watch_button.configure(state='normal'if self.watch_id is not None and not self.controls_busy else'disabled')
        self.live_refresh_button.configure(state='normal' if self.live_browser_supported() and not self.controls_busy else 'disabled')
        if not self.live_browser_supported() and self.capabilities_loaded:
            self.live_status.set('Live matches are unavailable on this server version.')
        if self.embedded:
            self.layout_live_actions(self.live_actions.winfo_width())
        elif not player_admission:
            self.live_join_row.pack_forget()
        elif not self.live_join_row.winfo_manager():
            self.live_join_row.pack(side='left', before=self.spectate_button)
        if not player_admission:
            self.live_join_button.configure(state='disabled')
            self.live_team.configure(state='disabled')
            return
        setup = bool(target and target.get('setup'))
        returning = bool(target and target.get('rejoin'))
        ready = bool(target and target.get('canJoin') and (setup or self.caps.get('gameClientReady'))
                     and not (active or self.watch_id or self.controls_busy or self.closing))
        action = 'Join lobby' if setup else 'Rejoin' if returning else 'Join match'
        reason = (target.get('joinReason') or self.live_team_reason(target)) if target else ''
        self.live_join_button.configure(text=action, state='normal' if ready and not reason else 'disabled')
        self.live_join_reason.set(reason)
        if (returning and not target.get('locked') and self.caps.get('lobbyBotFill')
                and not self.live_join_reason.get() and self.room
                and (self.room.get('match') or {}).get('id') == target.get('id')
                and self.room.get('rules', {}).get('botCount')):
            self.live_join_reason.set('To switch, leave the match and lobby, then pick a team here after your seat clears.')
        if not self.live_join_reason.get():
            self.hide_live_join_tip()
        counts = target.get('teamCounts', {}) if target else {}
        values = ('Auto Balance', *(f'{team_name(side)} ({counts[side]})' if side in counts else team_name(side)
                                    for side in ('blue', 'red')))
        if tuple(self.live_team['values']) != values:
            selected_team = self.live_team.current()
            self.live_team.configure(values=values)
            self.live_team.current(max(0, selected_team))
        self.live_team.configure(state='readonly' if ready and not (returning or setup) else 'disabled')

    def select_live_match(self,event):
        self.render_live_controls()
        self.render_live_roster()
        selected = self.live_list.selection()
        match_id = selected[0] if selected else None
        if match_id and self.live_status.get() == 'Select a match.':
            self.live_status.set('')
        if match_id != self.live_selection:
            self.live_selection = match_id
            if match_id:
                self.refresh_live_matches(background=True)

    def render_live_roster(self):
        from itertools import zip_longest

        selected = self.live_list.selection()
        target = self.live_targets.get(selected[0]) if selected else None
        room = self.room or {}
        match = room.get('match') or {}
        players = target.get('roster') if target else None
        if players is None and target and 'remote_host' not in target and target['id'] == match.get('id'):
            players = room['players']
        if players is not None:
            self.live_roster_status.set('Assigned players')
        elif target and target.get('setup'):
            self.live_roster_status.set('Join the lobby to see its players.')
        elif target:
            self.live_roster_status.set('Roster unavailable from this server.')
        else:
            self.live_roster_status.set('Select a match to see its assigned players.')
        children = self.live_roster_table.get_children()
        if children:
            self.live_roster_table.delete(*children)
        if players is not None:
            blue_names = [player['name'] for player in players if player['team'] == 'blue']
            red_names = [player['name'] for player in players if player['team'] == 'red']
            for blue, red in zip_longest(blue_names, red_names, fillvalue=''):
                self.live_roster_table.insert('',tk.END,values=(blue,red))

    def render_live_matches(self,matches, *, ping=None):
        selected=self.live_list.selection()
        previous=selected[0]if selected else None
        scroll=self.live_list.yview()[0]
        self.live_targets={item.get('browser_key', item['id']):item for item in matches}
        children=self.live_list.get_children()
        if children:self.live_list.delete(*children)
        for row_id, item in self.live_targets.items():
            limits = item.get('matchLimits', DEFAULT_MATCH_LIMITS)
            score, minutes = limits['scoreLimit'], limits['matchMinutes']
            mode = item.get('matchMode', CAPTURE_THE_FLAG)
            score_unit = MODE_SCORE_UNITS.get(mode, 'caps')
            score_label = 'Unlimited' if score == 0 else f'{score} {score_unit}' if score is not None else 'Default score'
            time_label = f'{minutes} min' if minutes is not None else 'Default time'
            limit_label = 'Map defaults' if limits == DEFAULT_MATCH_LIMITS else f'{score_label} / {time_label}'
            setup = item.get('setup', False)
            mode_label = MODE_SHORT_LABELS.get(mode, mode)
            spectators = '—' if setup else f"{item['spectatorCount']} / {item['spectatorCapacity']}"
            self.live_list.insert('',tk.END,iid=row_id,values=(
                f'{mode_label} · {item["id"][:6].upper()}',
                ('Locked · ' if item.get('locked') else '') + item['label'],
                item.get('remote_label', self.connected_server_name.get()), '—',
                f"{item['playerCount']} / {item['playerCapacity']}",
                spectators, item.get('stateLabel') or ('In setup' if setup else limit_label)))
        self.set_live_ping(ping)
        if previous in self.live_targets:self.live_list.selection_set(previous)
        self.live_list.yview_moveto(scroll)
        if self.watch_id is None:
            self.live_status.set('' if previous in self.live_targets else
                                 'Select a match.' if matches else
                                 'No matches are live right now.' if self.live_answered else LOADING_MATCHES)
        self.render_live_controls()
        self.render_live_roster()

    # FIX(play-list-refresh) #1131: the list keeps itself up to date while the Starter does other work.
    # Depends on: request_live_matches using its own thread and answer, never run_async, whose one job can be a long
    # map cleanup; the lobby client's lock, so the list and another request to this server never run together;
    # every way to the open list going through open_live_list, which also starts the 3-second timer again.
    def open_live_list(self):
        """The list has just opened, or the player is back at it: ask for it now."""
        if self.closing or not self.browsing_live_matches():
            return
        if not self.live_targets and self.watch_id is None:
            self.live_answered = False
            self.live_status.set(LOADING_MATCHES)
        if self.live_request_busy:
            self.live_request_again = True  # the running request can be from before this moment
        self.refresh_live_matches(background=True)
        handle = getattr(self, 'live_refresh_handle', None)
        if handle is not None:
            self.root.after_cancel(handle)
            self.live_refresh_handle = self.root.after(LIST_REFRESH_MS, self.live_tick)

    def request_live_matches(self, *, again=False):
        if self.live_request_busy:
            self.live_request_again = self.live_request_again or again
            return
        self.live_request_busy = True
        lobby = self.lobby

        def work():
            matches = ping = error = None
            try:
                matches = lobby.live_matches()
                measure = getattr(lobby, 'lobby_ping_ms', None)
                ping = measure() if measure is not None else None
            except Exception as exc:
                error = exc
            self.access_messages.put(lambda: self.finish_live_request(matches, ping, error))

        try:
            threading.Thread(target=work, name='play-list', daemon=True).start()
        except RuntimeError:
            self.live_request_busy = False  # no thread now; the timer tries again

    def finish_live_request(self, matches, ping, error):
        self.live_request_busy = False
        if self.closing:
            return
        if error is None:
            self.live_answered = True
            self.update_server_indicator(connected=True)
            self.render_live_matches(matches, ping=ping)
        else:
            if isinstance(error, CommunityConnectionError):
                self.set_live_ping(None)
                self.update_server_indicator(connected=False)
            if self.browsing_live_matches() and self.watch_id is None:
                self.live_status.set(str(error))
        if self.live_request_again:
            self.live_request_again = False
            self.refresh_live_matches(background=True)

    def refresh_live_matches(self, *, background=False):
        if self.closing or not self.live_browser_supported():return
        if not background and self.controls_busy:return
        watch_id=self.watch_id
        if watch_id is None:
            if self.browsing_live_matches() or self.embedded and background:
                self.request_live_matches(again=not background)
            return
        if self.controls_busy or background and self.busy:return
        def work():
            stopped=False
            status=self.game.snapshot()['status']if self.game else'idle'
            if status in ('idle','stopped','finished','failed'):
                if self.game:self.game.stop_spectating()
                else:self.lobby.release_spectator(watch_id)
                stopped=True
            else:self.lobby.spectator_target(watch_id)
            matches = self.lobby.live_matches()
            ping = getattr(self.lobby, 'lobby_ping_ms', None)
            return matches, stopped, ping() if ping is not None else None
        def refreshed(value):
            matches, stopped, ping = value
            if stopped and self.watch_id==watch_id:self.watch_id=None
            self.live_answered = True
            self.render_live_matches(matches, ping=ping)
        self.run_async(work,refreshed,background=background)

    def live_tick(self):
        self.live_refresh_handle=None
        if self.closing:return
        try:
            self.refresh_live_matches(background=True)
        finally:  # one failed turn never ends the timer
            interval = (15000 if self.embedded and self.watch_id is None and not self.browsing_live_matches()
                        else LIST_REFRESH_MS)
            self.live_refresh_handle=self.root.after(interval,self.live_tick)

    def show_live_join_tip(self, _event):
        if self.live_join_tip is not None or not self.live_join_reason.get():
            return
        button = self.live_join_button
        tip = self.live_join_tip = tk.Toplevel(button)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f'+{button.winfo_rootx()}+{button.winfo_rooty() + button.winfo_height() + 4}')
        tk.Label(tip, textvariable=self.live_join_reason, bg=PANEL, fg=TEXT, padx=8, pady=4).pack()

    def hide_live_join_tip(self, _event=None):
        if self.live_join_tip is not None:
            self.live_join_tip.destroy()
            self.live_join_tip = None

    def join_live_selected(self):
        if self.live_join_button.cget('state') != 'normal':
            return
        selected = self.live_list.selection()
        if not selected:
            return
        match_id = selected[0]
        target = self.live_targets.get(match_id)
        if target is None:
            return
        team = ('auto', 'blue', 'red')[max(0, self.live_team.current())] if not target.get('rejoin') else 'auto'
        self.join_live_target(target, team)

    def join_live_target(self, target, team):
        match_id = target['id']

        def joined(room):
            self.join_attempted_match = None
            self.render(room)
            self.show_panel('lobbies')

        if target.get('setup'):
            self.enter_lobby(lambda name: self.lobby.join_setup_lobby(match_id, name), success=joined)
        else:
            self.enter_lobby(lambda name: self.lobby.join_match(match_id, name, team=team), success=joined)

    def spectate_selected(self):
        if self.controls_busy or self.closing or self.watch_id is not None:return
        selected=self.live_list.selection()
        item=self.live_targets.get(selected[0])if selected else None
        if item is None or item.get('canSpectate')is not True:return
        self.spectate_live_target(item)

    def spectate_live_target(self, item):
        if self.game_status not in ('idle','stopped','finished','failed'):return
        try:
            name = self.player_name_for_action()
        except (ValueError, SteamIdentityError) as exc:
            self.live_status.set(str(exc))
            return
        def admitted(target):
            self.watch_id=target['watchId']
            self.live_status.set('Preparing spectator view…')
            def begin():
                if not self.game:self.game=self.game_factory(self.lobby)
                return self.game.start_spectating(target['watchId'])
            self.run_async(begin,lambda _:self.live_status.set('Opening spectator view…'))
        self.run_async(lambda: self.lobby.spectate(item['id'],name), admitted, joining=True)

    def stop_watching(self):
        if self.controls_busy or self.closing or self.watch_id is None:return
        watch_id=self.watch_id
        def work():
            if self.game:return self.game.stop_spectating()
            return self.lobby.release_spectator(watch_id)
        def stopped(_):
            if self.watch_id==watch_id:self.watch_id=None
            self.live_status.set('Stopped watching.');self.render_live_controls()
        self.run_async(work,stopped)

    def refresh(self):
        self.refresh_handle=None
        if self.closing: return
        requested_room = self.room
        if requested_room is not None and not self.busy:

            def update(room):
                # Cancellable start has its own worker and can replace this snapshot
                # while a background state request is still returning.
                if self.room is requested_room:
                    self.update_server_indicator(connected=True)
                    self.render(room)
                    self.advance_stop_setup()

            self.run_async(lambda: self.lobby.action('state'), update, background=True)
        if not self.closing: self.refresh_handle=self.root.after(2000,self.refresh)

    def show_connection_info(self):
        """Explain the launcher's observable behavior and give players verification links."""
        window = self.info_panel('connection_window', 'About this launcher')
        if window is None:
            return
        self.panel_heading(window, 'About this launcher', 19)
        host = getattr(self.lobby, 'hostname', '')
        port = getattr(self.lobby, 'port', '')
        if host:
            endpoint = f'{host}:{port}' if port else host
            self.label(window, 'Community server', 12, True).pack(anchor='w', pady=(14, 2))
            self.label(window, endpoint, 11, color=ACCENT).pack(anchor='w')
        sections = (
            ('Connection', 'Starter talks to the community server for lobbies and matches. '
             'Direct hosting also uses the assigned game server for gameplay and optional proximity voice.'),
            ('Game files', 'You play using your installed copy of TRIBES 3. Starter prepares a separate '
             'game session. Builds with map downloads also cache community content and verify its hashes.'),
            ('Account and files', 'Sign in through Steam as usual. Starter does not ask for your Steam or Epic '
             'password. It can save settings and logs in your Windows user profile and stage files in your chosen workspace.'),
            ('Verify it yourself', 'Review the source, inspect the launcher and game processes in Task Manager, '
             'or scan a downloaded archive with your antivirus. If your download includes a published SHA-256, '
             'compare it with the hash of your file.'),
        )
        if self.embedded:
            columns = tk.Frame(window, bg=BG)
            columns.pack(fill='x', pady=(8, 0))
            cards = [tk.Frame(columns, bg=BG) for _ in sections]
            self.arrange_info_columns(columns, cards)
        else:
            cards = [window] * len(sections)
        for card, (title, text) in zip(cards, sections):
            self.label(card, title, 12, True).pack(anchor='w', pady=(6, 2) if self.embedded else (12, 2))
            body = self.label(card, text, 11, color=MUTED)
            body.configure(wraplength=465, justify='left')
            body.pack(anchor='w', fill='x' if self.embedded else 'none')
            if self.embedded:
                body.bind('<Configure>', lambda event, label=body:
                          label.configure(wraplength=max(1, event.width)))
        self.label(window, 'Credits', 12, True).pack(anchor='w', pady=(12, 2))
        self.label(window, 'Thank you to the original map makers, editors, and community pack authors.',
                   11, color=MUTED).pack(anchor='w', pady=(0, 5))
        self.button(window, 'Browse map makers', self.show_map_credits).pack(anchor='w', pady=(0, 10))
        for text in CREDITS_STATEMENT:
            body = self.label(window, text.replace('listed below', 'in the map credits'), 11, color=MUTED)
            body.configure(wraplength=465, justify='left')
            body.pack(anchor='w', fill='x' if self.embedded else 'none', pady=(0, 6))
            if self.embedded:
                body.bind('<Configure>', lambda event, label=body:
                          label.configure(wraplength=max(1, event.width)))
        links = tk.Frame(window, bg=BG)
        links.pack(fill='x', pady=(16, 0))
        self.button(links, 'Client source', lambda: webbrowser.open(
            'https://github.com/T24085/T3FrontEndClient'), False).pack(side='left')
        self.button(links, 'Map credits', lambda: webbrowser.open(CREDITS_URL), False).pack(side='left', padx=(8, 0))
        self.button(links, 'Map credit form', lambda: webbrowser.open(MAP_CREDIT_FORM_URL), False).pack(
            side='left', padx=(8, 0))
        if not self.embedded:
            self.button(links, 'Close', window.destroy, False).pack(side='right')
            window.bind('<Escape>', lambda _event: window.destroy())
            window.focus_set()

    def show_map_credits(self):
        window = self.info_panel('map_credits_window', 'Map makers')
        if window is None:
            self.map_credits_window.refresh_credits()
            return
        self.panel_heading(window, 'Map makers', 19)
        self.label(window, 'Original studio teams', 12, True).pack(anchor='w', pady=(8, 4))
        studios = '\n'.join(f'{game} · {studio}' for game, studio in RETAIL_MAP_STUDIOS)
        tk.Label(window, text=studios, bg=BG, fg=MUTED, justify='left',
                 anchor='w', font=('Segoe UI', 10)).pack(fill='x')

        controls = tk.Frame(window, bg=BG)
        controls.pack(fill='x', pady=(12, 6))
        self.label(controls, 'Search maps, makers, or packs', 10, True).pack(side='left', padx=(0, 8))
        query = tk.StringVar(window)
        search = ttk.Entry(controls, textvariable=query)
        search.pack(side='left', fill='x', expand=True)
        status = tk.StringVar(window)
        tk.Label(window, textvariable=status, bg=BG, fg=MUTED, anchor='w').pack(fill='x', pady=(0, 4))

        frame = tk.Frame(window, bg=BG)
        frame.pack(fill='both', expand=True)
        columns = (('map', 'Map', 175), ('author', 'Original credit', 320), ('source', 'Source', 185))
        table = ttk.Treeview(frame, columns=tuple(key for key, _, _ in columns), show='headings',
                             style='Live.Treeview', height=7 if self.embedded else 10)
        for key, title, width in columns:
            table.heading(key, text=title)
            table.column(key, width=width, minwidth=110)
        scroll = ttk.Scrollbar(frame, orient='vertical', command=table.yview)
        horizontal = ttk.Scrollbar(frame, orient='horizontal', command=table.xview)
        table.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        table.grid(row=0, column=0, sticky='nsew')
        scroll.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)

        selection = tk.StringVar(window)
        detail = tk.Label(window, textvariable=selection, bg=BG, fg=MUTED, anchor='w', justify='left')
        detail.pack(fill='x', pady=(5, 0))
        detail.bind('<Configure>', lambda event: detail.configure(wraplength=max(1, event.width)))

        def show_credit(_event):
            item = table.selection()
            if item:
                name, author, source = table.item(item[0], 'values')
                selection.set(f'{name} · {author}\n{source}')
            else:
                selection.set('')

        table.bind('<<TreeviewSelect>>', show_credit)
        rows = []

        def filter_credits(*_):
            words = query.get().casefold().split()
            matches = [row for row in rows if all(word in ' '.join(row).casefold() for word in words)]
            table.delete(*table.get_children())
            for row in matches:
                table.insert('', 'end', values=row)
            table.yview_moveto(0)
            selection.set('')
            status.set(f'{len(matches)} of {len(rows)} map credits' if rows else
                       'The local credits archive is unavailable. Open the online archive below.')

        def refresh_credits():
            rows[:] = map_credit_directory(ROOT / 'CREDITS.md', self.map_options, self.caps)
            filter_credits()

        window.refresh_credits = refresh_credits
        query.trace_add('write', filter_credits)
        refresh_credits()
        actions = tk.Frame(window, bg=BG)
        actions.pack(fill='x', pady=(8, 0))
        self.button(actions, 'Online archive', lambda: webbrowser.open(CREDITS_URL), False).pack(side='left')
        self.button(actions, 'Claim or correct a credit', lambda: webbrowser.open(MAP_CREDIT_FORM_URL), False).pack(
            side='left', padx=(8, 0))
        close = self.show_connection_info if self.embedded else window.destroy
        self.button(actions, 'Back to About' if self.embedded else 'Close', close, False).pack(side='right')
        if not self.embedded:
            window.resizable(True, True)
            window.minsize(610, 420)
            window.bind('<Escape>', lambda _event: close())
        search.focus_set()


    def show_connection_info_once(self):
        """Use the persistent entry after the first-run introduction."""
        profile = Path(os.environ.get('LOCALAPPDATA') or Path.home() / '.config')
        receipt = profile / 'Tribes3CommunityStarter' / 'connection-info-v1.seen'
        if receipt.exists():
            return
        self.show_connection_info()
        window = self.connection_window

        def remember(event):
            if event.widget is not window:
                return
            try:
                receipt.parent.mkdir(parents=True, exist_ok=True)
                receipt.touch()
            except OSError:
                pass

        window.bind('<Destroy>', remember, add='+')

    def keeps_membership(self, *, keep_window=False):
        """Whether closing keeps this window's lobby place: a server handoff, or a Local Play window whose match is
        starting or ready, can resume it. Quitting the network Starter ends its membership."""
        match = self.room.get('match') if self.room is not None else None
        return bool((keep_window or getattr(self.lobby, 'local_host', False))
                    and isinstance(match, dict) and match.get('status') in ('starting', 'ready'))

    def running_activities(self):
        """What Exit would stop: a match, the player's lobby, the local host this window started (#1084).

        The local host is the window's own session (the Direct client's local_host); a Local Play window only
        connects to it, and closing that window leaves the host running."""
        found = []
        game = self.game
        if game is not None and getattr(game, 'status', None) in ('starting', 'playing', 'stopping'):
            found.append('your match')
        if self.room is not None and not self.keeps_membership():
            found.append('your lobby')
        host = getattr(self, 'local_host', None)
        thread = getattr(host, 'thread', None)
        if thread is not None and thread.is_alive():
            found.append('the local host')
        return found

    def exit_starter(self):
        """The Exit entry: asks once while something is running, then closes exactly as the window's X does."""
        if self.closing:
            return
        running = self.running_activities()
        if running:
            listed = running[0] if len(running) == 1 else ', '.join(running[:-1]) + ' and ' + running[-1]
            if not ask_yes_no(self.exit_label + '?', f'This ends {listed}. Continue?',
                              parent=self.root, default='no'):
                return
        self.close()

    def close(self, *, keep_window=False):
        if self.closing: return
        self.closing = True
        for handle in self.notice_timers.values():
            self.root.after_cancel(handle)
        self.notice_timers.clear()
        for handle in self.ui_timers:
            self.root.after_cancel(handle)
        self.ui_timers.clear()
        self.unbind_play_scroll()
        self.root._root()._unbind(('bind', 'all', '<Map>'), self.skin_binding)
        self.backdrop.close()
        if self.map_sync is not None:
            self.map_sync.cancelled.set()
        for name in ('poll_handle', 'refresh_handle', 'copy_reset_handle', 'live_refresh_handle',
                     'steam_retry_handle', 'brand_title_handle', 'brand_icon_handle'):
            handle=getattr(self,name,None)
            if handle is not None:
                self.root.after_cancel(handle)
                setattr(self,name,None)
        lobby,game,watch_id = self.lobby,self.game,self.watch_id
        start = self.lobby_start
        if start is not None:
            start.cancelled.set()
        keep_membership = self.keeps_membership(keep_window=keep_window)
        if game:
            game.stop()
        def release():
            try:
                if watch_id is not None:
                    if game:game.stop_spectating()
                    else:lobby.release_spectator(watch_id)
            except Exception:
                pass
            if not keep_membership:
                try:
                    if start is not None:
                        lobby.cancel_lobby_start(start.request_id, start.seat)
                    else:
                        lobby.action('leave')
                except Exception:
                    pass
        self.close_worker = threading.Thread(target=release,daemon=False)
        self.close_worker.start()
        save_starter_window(self.root, self.window_settings_path)
        if keep_window:
            choice = self.create_map_name.get()
            selected = self.map_choice_id(choice)
            catalog_label = next((item['label'] for item in self.map_options if item['id'] == selected), choice)
            self.root._starter_play_draft = {'name': self.name.get(), 'code': self.code.get(),
                                             'map': catalog_label, 'locked': self.lock_lobby.get()}
            self.root.quit()
        else:
            self.root.destroy()


def main(*, ssl_context=None, on_ready=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hostname')
    parser.add_argument('--port', type=int)
    parser.add_argument('--server-address')
    parser.add_argument('--game-dir')
    parser.add_argument('--workspace')
    args = parser.parse_args()
    selected_game_directory, selected_workspace = installation_options(args.game_dir, args.workspace)
    settings_path = ROOT / 'client-settings.json'
    settings = json.loads(settings_path.read_text(encoding='utf-8')) if settings_path.is_file() else {}
    hostname = args.hostname or settings.get('hostname')
    port = args.port or settings.get('port')
    server_address = args.server_address or settings.get('server_address')
    if not hostname or not port or not server_address:
        parser.error('Lobby hostname, port and server address are required.')
    policy = json.loads((CLIENT_PACKAGE/'connection-policy.json').read_text())
    lobby = CommunityClient(hostname,port,server_address,policy,ssl_context=ssl_context)
    # This Starter builds asset pack collision (asset_packs.py, #614), so it says which release it is.
    from asset_packs import starter_release
    lobby.starter_release = starter_release(CLIENT_PACKAGE)
    sys.path.insert(0,str(CLIENT_PACKAGE/'lib'))
    from client_support import discover_game
    from steam_identity import read_steam_name
    from map_sync import MapSync
    map_sync = MapSync(lobby, CLIENT_PACKAGE, selected_workspace)
    def steam_name_loader():
        return read_steam_name(discover_game(selected_game_directory),CLIENT_PACKAGE/'base-game-manifest.json')
    def game_factory(current_lobby):
        source = discover_game(selected_game_directory)
        workspace = selected_workspace
        return CommunityGame(current_lobby,CLIENT_PACKAGE,source,workspace,workspace/'desktop-control',map_sync=map_sync)
    root = tk.Tk()
    from server_access import ServerAccess
    try:
        access = ServerAccess.load(CLIENT_PACKAGE)
    except (ValueError, OSError):
        access = None
    gui = Desktop(root,lobby,game_factory,steam_name_loader=steam_name_loader,server_access=access,map_sync=map_sync)
    if on_ready is not None:
        root.update_idletasks()
        on_ready()
    gui.schedule_ui(None, gui.show_connection_info_once)
    gui.schedule_ui(None, gui.offer_windows_retail_import, selected_workspace)
    root.mainloop()


if __name__ == '__main__':
    main()
