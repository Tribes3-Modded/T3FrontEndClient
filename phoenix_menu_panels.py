"""Host the community panels in an Unreal-owned borderless Windows surface."""
import ctypes as C
from ctypes import wintypes as W
import json
import os
import re
import secrets
import time
import struct
from queue import SimpleQueue
from threading import Event, Thread


PAGE_BOUNDS = {
    'play': (.235, .055, .975, .964),
    'matches': (.235, .139, .975, .964),
    'create': (.235, .151, .610, .675),
    'code': (.235, .151, .610, .565),
    'maps': (.235, .055, .975, .945),
    'about': (.235, .055, .920, .925),
    'public': (.235, .055, .975, .945),
    'roster': (.55, .07, .975, .90),
    'team': (.55, .07, .975, .45),
    'ranked': (.235, .145, .975, .945),
    'stats': (.235, .055, .975, .945),
    'armor': (.235, .570, .975, .955),
    'weapons': (.235, .570, .975, .955),
    'settings': (.235, .055, .965, .925),
}
PAGES = {'home', *PAGE_BOUNDS}
CLASSES = ('Light', 'Medium', 'Heavy')
COOKED_ARMOR_INDEX = 'Menu/TribesRecovered/Content/Paks/Phoenix-Cooked-Armor.json'
COOKED_ARMOR_INDEX_LIMIT = 256 * 1024
COOKED_MESH_PATH = re.compile(r'/Game/[A-Za-z0-9_/]+\.[A-Za-z0-9_]+')


def cooked_armor_asset_paths(entry, index):
    if isinstance(entry, str):
        paths = (entry,)
    elif not isinstance(entry, dict):
        return ()
    elif set(entry) == {'mesh', 'material'}:
        paths = (entry['mesh'], entry['material'])
    else:
        parts = entry.get('parts')
        if not isinstance(parts, list) or not 2 <= len(parts) <= 8:
            return ()
        if index.get('version') == 2:
            if set(entry) != {'parts', 'attachment', 'dye'}:
                return ()
            try:
                library = index['parts']
                records = [library[key] for key in (*parts, entry['attachment'])]
                paths = tuple(part[asset] for part in records for asset in ('mesh', 'normal', 'curvature'))
                paths += (index['dyes'][entry['dye']],)
            except (KeyError, TypeError):
                return ()
        else:
            if set(entry) - {'parts', 'attachment'}:
                return ()
            paths = (*parts, entry['attachment']) if 'attachment' in entry else tuple(parts)
    return paths if all(isinstance(path, str) and COOKED_MESH_PATH.fullmatch(path) for path in paths) else ()


def cooked_armor_suit_index(index):
    return index['suits'] if index.get('version') == 2 else index


def packaged_armor_suits(root):
    try:
        with (root / COOKED_ARMOR_INDEX).open('rb') as stream:
            raw = stream.read(COOKED_ARMOR_INDEX_LIMIT + 1)
        if len(raw) > COOKED_ARMOR_INDEX_LIMIT:
            raise ValueError('Cooked armor index exceeds its size limit.')
        index = json.loads(raw)
        if not isinstance(index, dict):
            raise ValueError('Cooked armor index must be an object.')
        records = cooked_armor_suit_index(index)
        if not isinstance(records, dict) or set(records) != set(CLASSES):
            raise ValueError('Cooked armor index must contain all three classes.')
    except FileNotFoundError:
        return frozenset()
    return frozenset((weight, key) for weight, entries in records.items()
                     if isinstance(entries, dict) for key, entry in entries.items()
                     if re.fullmatch(r'[a-z0-9-]{1,48}', key) and cooked_armor_asset_paths(entry, index))


def atomic_bytes(path, payload):
    pending = path.with_suffix('.pending')
    with pending.open('wb') as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())  # The armory slots outlive the session: never publish zeros (#427).
    pending.replace(path)


# FIX(lobby-view-summary) #351: both Unreal views consume the same public-safe caption.
# Depends on: the Starter owning lobby state and a private, per-launch panel directory.
def lobby_caption(room):
    # Never echo a name, code, server response, user text or endpoint onto a recording.
    if not isinstance(room, dict) or not isinstance(room.get('players'), list):
        return ''
    phase = room.get('phase')
    phases = {'setup': 'Lobby', 'starting': 'Starting', 'ready': 'Ready', 'finished': 'Finished'}
    label = phases.get(phase) if isinstance(phase, str) else None
    count = len(room['players'])
    if not label or not 1 <= count <= 999:
        return ''
    return f"{label}  /  {count} player{'s' if count != 1 else ''}"


def publish_lobby_caption(panel, desktop, page, now):
    caption = lobby_caption(getattr(desktop, 'room', None)) if page not in (None, 'match', 'roster') else ''
    previous = getattr(panel, '_lobby_caption', '')
    if caption == previous and (not caption or 0 <= now - panel._caption_time < 3):
        return
    # Readers expire a stalled writer. Never block menu input on a sharing violation.
    try:
        atomic_bytes(panel.request.with_name('lobby-view-v1.txt'),
                     f'{now + 7}|{caption}'.encode('ascii') if caption else b'')
    except OSError:
        return
    panel._lobby_caption, panel._caption_time = caption, now


# FIX(capture-lobby-controls) #351
# Depends on: Desktop.render and render_live_controls owning eligibility, cancellation and join dispatch.
def capture_private(desktop):
    """The game receives counts and fixed labels. All commands run on the Starter UI thread."""
    from community_transport import MODE_SHORT_LABELS, mode_code

    if desktop.closing or getattr(desktop.lobby, 'public_only', False) is True:
        return [('Lobby unavailable', None)]
    if not desktop.capabilities_loaded:
        return [('Connecting to server', None)]
    start = desktop.lobby_start
    if start is not None:
        if start.cancelling:
            return [('Cancelling', None)]
        return [('Cancel creation' if start.seat is None else 'Cancel start', desktop.cancel_lobby_start)]
    if desktop.controls_busy:
        return [('Working', None)]
    if desktop.watch_id is not None or desktop.game_status not in ('idle', 'stopped', 'finished', 'failed'):
        return [('Lobby unavailable', None)]
    rows = []

    def offer(text, button):
        if button.cget('state') == 'normal':
            rows.append((text, button.invoke))

    room = desktop.room
    if room is None:
        def next_mode():
            combo = desktop.mode_combo
            combo.current((combo.current() + 1) % len(combo['values']))
            desktop.render(None)

        def join(code):
            # Match the Starter's six-character alphabet, without filling the visible desktop field.
            if isinstance(code, str) and re.fullmatch('[a-zA-Z2-9]{6}', code):
                desktop.enter_lobby(lambda name: desktop.lobby.join(code.upper(), name))

        mode = MODE_SHORT_LABELS.get(mode_code(desktop.create_mode.get()), 'Other')
        rows.append(('Mode - ' + mode, next_mode if desktop.tdm_available else None))
        if desktop.caps.get('privateLobbyAdmission') is True:
            offer('Lock after start - ' + ('On' if desktop.lock_lobby.get() else 'Off'), desktop.lobby_lock)
        offer('Create lobby', desktop.lobby_create_button)
        if desktop.join_button.cget('state') == 'normal':
            rows.append(('Join by code', join))
        return rows

    players = room['players']
    me = next((p for p in players if p['id'] == room['playerId']), None)
    phase = {'setup': 'Setup', 'starting': 'Starting', 'ready': 'Ready', 'ended': 'Finished',
             'finished': 'Finished', 'stopped': 'Stopped', 'failed': 'Failed'}.get(room.get('phase'))
    if not me or not phase:
        return [('Lobby unavailable', None)]
    rows.append((phase + (' - Leader' if me['leader'] else ''), None))
    blue = sum(p['team'] == 'blue' for p in players)
    red = sum(p['team'] == 'red' for p in players)
    # FIX(lobby-unassigned-when-used) #1086: nobody waits for a team on hosts that place everyone.
    # Depends on: phoenix_retail_menu.lua's streamLabels listing both forms; an unlisted row hides the whole menu.
    waiting = len(players) - blue - red
    rows.append((f'Phoenix {blue} / Diamond Sword {red}' + (f' / Waiting {waiting}' if waiting else ''), None))
    if room['phase'] == 'setup':
        for team, label, button in (('blue', 'Phoenix', desktop.blue_button),
                                    ('red', 'Diamond Sword', desktop.red_button)):
            if me['team'] == team:
                rows.append(('Your team - ' + label, None))
            else:
                offer('Join ' + label, button)
        offer('Start match', desktop.start_button)
    else:
        offer('Join game', desktop.game_button)
        offer('New setup', desktop.reset_button)
        offer('Stop match', desktop.stop_button)
    copied = desktop.copy_code_button.cget('text') == 'Copied!'
    offer('Code copied' if copied else 'Copy lobby code', desktop.copy_code_button)
    offer('Exit lobby', desktop.leave_button)
    return rows


def capture_match_identity(desktop):
    # Private to Python. Replacing one anonymous row by another must change the click generation.
    return tuple((key, row['id'], row.get('remote_host'), row.get('map'), bool(row.get('setup')),
                  tuple(sorted((row.get('remote_endpoint') or {}).items())))
                 for key, row in desktop.live_targets.items())


def capture_matches(desktop, page=0):
    """Pages of six on the same browser as Play, with team selection left on Auto Balance."""
    from community_transport import MODE_SHORT_LABELS

    if desktop.closing or desktop.room is not None or desktop.lobby_start is not None:
        return [('Lobby unavailable', None)]
    if not desktop.capabilities_loaded:
        return [('Connecting to server', None)]
    if desktop.controls_busy:
        return [('Working', None)]
    if desktop.watch_id is not None or desktop.game_status not in ('idle', 'stopped', 'finished', 'failed'):
        return [('Lobby unavailable', None)]

    def select(key, target):
        if (desktop.live_targets.get(key) is target and desktop.live_list.exists(key)
                and desktop.room is None and not desktop.closing and not desktop.controls_busy):
            desktop.live_team.current(0)
            desktop.live_list.selection_set(key)
            desktop.render_live_controls()
            if desktop.live_join_button.cget('state') == 'normal':
                desktop.join_live_selected()

    rows = []
    targets = list(desktop.live_targets.items())
    offset = max(0, page) * 6
    if offset:
        rows.append(('Previous matches', None))
    for index, (key, target) in enumerate(targets[offset:offset+6], offset+1):
        count, capacity = target.get('playerCount'), target.get('playerCapacity')
        if not all(type(n) is int and 0 <= n <= 999 for n in (count, capacity)):
            continue
        setup, rejoin = target.get('setup'), target.get('rejoin')
        remote = 'remote_host' in target
        picker = getattr(desktop, 'cluster_picker', None)
        supported = (picker is not None and picker.available() if remote
                     else desktop.live_join_supported() and (setup or desktop.caps.get('gameClientReady')))
        allowed = (supported and target.get('canJoin') is True and not target.get('joinReason')
                   and (setup or rejoin or not target.get('teamBlocks', {}).get('auto')))
        title = 'Join lobby' if setup else 'Rejoin' if rejoin else 'Join match'
        verb = title if allowed else 'Closed'
        mode = MODE_SHORT_LABELS.get(target.get('matchMode', 'ctf'), 'Other')
        label = ('Remote ' if remote else '') + f'{verb} {index} - {mode} - {count} / {capacity}'
        rows.append((label, (lambda k=key, t=target: select(k, t)) if allowed else None))
    if len(targets) > offset+6:
        rows.append(('Next matches', None))
    return rows or [('No matches available', None)]

def capture_public_identity(desktop):
    """Private comparison key only. A new round may reuse every visible caption."""
    panel = getattr(desktop, 'public_panel', None)
    if panel is None:
        return ()
    state = panel.state
    options = state.get('options')
    choices = tuple(row.get('id') for row in options[:3] if isinstance(row, dict)
                    and isinstance(row.get('id'), str)) if isinstance(options, list) else ()
    return (id(panel), id(panel.lobby), id(panel.queued), id(panel.cancel_pickup),
            *(state.get(key) if type(state.get(key)) in (str, int) else None
              for key in ('id', 'round', 'phase', 'team', 'map', 'mode')), choices)


def capture_public(desktop):
    """Render public controls from the same Starter state as the desktop buttons."""
    panel = getattr(desktop, 'public_panel', None)
    if (panel is None or desktop.closing or desktop.room is not None or desktop.lobby_start is not None
            or desktop.watch_id is not None):
        return [('Public lobby unavailable', None)]
    state = panel.state
    phase = state.get('phase')
    waiting = panel.queued is not None or panel.cancel_pickup is not None
    active = desktop.game_status not in ('idle', 'stopped', 'finished', 'failed')
    public = active and getattr(desktop.game, 'role', None) == 'public'
    if active and not public:
        return [('Public lobby unavailable', None)]
    if 'leave' in panel.pending:
        return [('Leaving public match', None)]
    if 'start' in panel.pending and not waiting:
        return [('Joining public match', None)]
    phases = {'idle': 'Public lobby', 'playing': 'Match in progress', 'loading': 'Preparing public match',
              'voting': 'Voting for next round', 'traveling': 'Loading next round'}
    rows = [(phases.get(phase, 'Checking public lobby'), None)]
    players, size = state.get('players'), state.get('teamSize')
    if type(players) is int and type(size) is int and 1 <= size <= 64 and 0 <= players <= 2 * size:
        rows.append((f'Players {players} / {2 * size}', None))

    place = state.get('queue')
    if not isinstance(place, dict):
        place = {}
    position, length = place.get('position'), place.get('length')
    if waiting and type(position) is int and type(length) is int and 1 <= position <= length <= 64:
        rows.append((f'Queue position {position} / {length}', None))

    between = panel.between is not None and not active
    options, turn = state.get('options'), state.get('round')
    if (phase == 'voting' and (between or panel.queued is not None or public and desktop.game_status == 'playing')
            and (state.get('team') in ('blue', 'red') or place.get('vote') is True)
            and type(turn) is int and isinstance(options, list)):
        modes = {'ctf': ' CTF', 'tdm': ' TDM', 'ta_arena': ' Arena'}
        for index, option in enumerate(options[:3], 1):
            if not isinstance(option, dict):
                continue
            choice, votes, mode = option.get('id'), option.get('votes'), option.get('mode')
            if not isinstance(choice, str) or not choice or type(votes) is not int or not 0 <= votes <= 999:
                continue
            label = f'Option {index}' + (modes.get(mode, '') if isinstance(mode, str) else '')
            label += f' / {votes} vote' + ('' if votes == 1 else 's')
            if state.get('selected') == choice:
                label += ' Selected'

            def vote(choice=choice):
                panel.submit('vote', lambda: panel.lobby.public_vote(turn, choice))

            rows.append((label, None if 'vote' in panel.pending else vote))
    elif not waiting and phase in phases and not active and not panel.pending.intersection(('queue', 'continue')):
        auto = ('Join queue' if panel.queue_available(state) else
                'Rejoin public match' if state.get('rejoin') is True else 'Join public match')
        for team, label in (('auto', auto), ('blue', 'Join team A'), ('red', 'Join team B')):
            if panel.team_buttons[team].cget('state') != 'disabled':
                rows.append((label, lambda team=team: panel.start(team)))

    if waiting:
        rows.append(('Leave queue', panel.stop))
    elif public or between or 'continue' in panel.pending:
        rows.append(('Leave public match', panel.stop))
    return rows

def capture_server_identity(desktop):
    """Local comparison only. Never send directory entries to a view."""
    picker = getattr(desktop, 'cluster_picker', None)
    if picker is None:
        return ()
    return (id(picker), picker.connected_id, picker.open_lobby_channel,
            tuple((ident, tuple(sorted((endpoint or {}).items()))) for ident, _, endpoint in picker.choices))


def capture_servers(desktop, page=0):
    """Use the same enrolled choices and connection workflow as the Starter dropdown."""
    picker = getattr(desktop, 'cluster_picker', None)
    if picker is None:
        return [('Server selection unavailable', None)]
    if picker.connecting:
        return [('Connecting to server', None)]
    if picker.loading:
        return [('Refreshing servers', None)]

    def available():
        public = getattr(desktop, 'public_panel', None)
        return (not picker.connecting and not picker.loading and not desktop.controls_busy
                and not (desktop.busy and picker.open_lobby_channel is None)
                and picker.available() and getattr(public, 'queued', None) is None
                and getattr(public, 'cancel_pickup', None) is None and getattr(public, 'between', None) is None)

    if not available():
        return [('Finish current activity to switch', None)]
    identity = capture_server_identity(desktop)

    def choose(index):
        # Menu clicks may arrive after a refresh or after a lobby admission.
        if capture_server_identity(desktop) == identity and available():
            picker.connect_choice(*picker.choices[index])

    rows = []
    start = 5 * min(max(0, page), max(0, len(picker.choices) - 1) // 5)
    regions = ('Primary', 'US East', 'US West', 'US Central', 'Europe', 'Japan')
    for index, (ident, _, endpoint) in enumerate(picker.choices[start:start+5], start):
        label = f'Server {index + 1}'
        details = (picker.directory_rows or {}).get(ident)
        if details and details[1] in regions:
            label += ' - ' + details[1]
        if ident == picker.connected_id:
            rows.append((label + ' - Connected', None))
        elif ident is None or endpoint is not None:
            rows.append((label, lambda index=index: choose(index)))
    if not rows:
        rows.append(('No listed servers', None))
    if start:
        rows.append(('Previous servers', None))
    if start + 5 < len(picker.choices):
        rows.append(('Next servers', None))
    rows.append(('Refresh servers', picker.refresh))
    return rows


# FIX(capture-lobby-controls) #351
# Depends on: the owned retail menu selecting stream, and the desktop polling on the same UI thread as its buttons.
class StreamPlay:
    """One menu visit. Only numbered actions and fixed presentation rows cross to the renderer."""

    TABS = ('Public', 'Lobbies', 'Private', 'Servers')
    PAGE = {'Next servers': 1, 'Previous servers': -1, 'Next matches': 1, 'Previous matches': -1}

    def __init__(self, request):
        self.state = request.with_name('stream-v1.txt')
        self.click = request.with_name('stream-action-v1.txt')
        self.tab = None
        self.offset = 0
        self.signature = self.list_key = self.token = None
        self.until = 0

    def suspend(self):
        self.token = self.signature = None
        self.until = 0
        for path in (self.click, self.state):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass  # Neither a late click nor a retired view will be accepted.

    def select(self, desktop, tab):
        self.tab, self.offset, self.list_key = tab, 0, None
        desktop.set_play_entry_mode(None)
        if tab == 'Servers':
            desktop.show_fullscreen_scene()
        else:
            desktop.show_panel({'Private': 'lobbies', 'Lobbies': 'live', 'Public': 'public'}[tab])

    def rows(self, desktop):
        room = desktop.room or {}
        if self.tab is None or self.tab == 'Lobbies' and room:
            self.select(desktop, 'Private' if room or desktop.public_panel is None else 'Public')
        private = tuple(room.get(key) for key in ('code', 'playerId', 'map', 'phase', 'matchId'))
        key = None
        if self.tab == 'Servers':
            key = capture_server_identity(desktop)
        elif self.tab == 'Lobbies':
            key = capture_match_identity(desktop)
        if key != self.list_key:
            self.list_key, self.offset = key, 0
        public = desktop.public_panel
        vote = (public is not None and public.state.get('phase') == 'voting'
                and (public.between is not None or public.queued is not None))
        rows = []
        for name in self.TABS:
            enabled = name != self.tab
            if name == 'Public' and desktop.public_panel is None:
                enabled = False
            if name in ('Private', 'Lobbies') and getattr(desktop.lobby, 'public_only', False):
                enabled = False
            title = 'Public vote' if name == 'Public' and vote and enabled else name
            rows.append((title, (lambda name=name: self.select(desktop, name)) if enabled else None))
        if self.tab == 'Servers':
            controls = capture_servers(desktop, self.offset)
        elif self.tab == 'Lobbies':
            controls = capture_matches(desktop, self.offset)
        elif self.tab == 'Public':
            controls = capture_public(desktop)
        else:
            controls = capture_private(desktop)
        for label, action in controls:
            if label in self.PAGE:
                action = lambda step=self.PAGE[label]: setattr(self, 'offset', max(0, self.offset + step))
            rows.append((label, action))
        view = []
        for label, action in rows:
            if not re.fullmatch(r'[A-Za-z0-9 /-]{1,48}', label):
                raise ValueError('Unexpected lobby control')
            kind = 'C' if label == 'Join by code' else 'A' if action else 'S'
            view.append(kind + '|' + label)
        if not 5 <= len(view) <= 12:
            raise ValueError('Unexpected lobby layout')
        match = room.get('match') or {}
        public_key = capture_public_identity(desktop) if self.tab == 'Public' else ()
        signature = (id(desktop.lobby), private, match.get('id'), public_key, key, self.offset, tuple(view))
        return signature, rows

    def take_click(self, now):
        try:
            with self.click.open('rb') as stream:
                raw = stream.read(64)
            self.click.unlink()
        except OSError:
            return None
        match = re.fullmatch(rb'([0-9a-f]{24})\|([1-9]|1[0-2])\|([a-zA-Z2-9]{6})?\n', raw)
        if match and match[1].decode('ascii') == self.token and self.until - 7 <= now < self.until:
            return int(match[2]) - 1, (match[3] or b'').decode('ascii')
        return None

    def poll(self, desktop, now):
        click = self.take_click(now)
        signature, rows = self.rows(desktop)
        if click and self.signature == signature:
            index, code = click
            if index < len(rows):
                label, action = rows[index]
                if action and bool(code) == (label == 'Join by code'):
                    # Consume the generation before callbacks. A server switch can replace the desktop.
                    self.signature = self.token = None
                    if code:
                        action(code)
                    else:
                        action()
                    if desktop.closing:
                        return
                    signature, rows = self.rows(desktop)
        if self.signature == signature and self.until - 7 <= now < self.until - 4:
            return
        if self.signature != signature or not self.until - 7 <= now < self.until:
            self.token = secrets.token_hex(12)
        self.signature = None
        body = '\n'.join(signature[-1])
        atomic_bytes(self.state, f'{now + 7}|{self.token}\n{body}\n'.encode('ascii'))
        self.until, self.signature = now + 7, signature


TAB = '\t'
INKS = {'blue': 'b', 'red': 'r'}


# FIX(game-drawn-board) T3BackEndServer#1391: what used to be a window of the Starter's own is drawn by the game, so one
# OBS game capture records it. A caller shows its window only when show() says the game can't.
# Depends on: phoenix_retail_board.lua reading board-v1.txt on the results screen and the home menu and answering within
# WAIT seconds; the panels' 100 ms poll calling poll(); every call on the UI thread.
class GameBoard:
    """One board at a time. Text and numbered buttons go to the game; only a button number comes back."""

    LIFE = 7  # seconds a board stays valid without a rewrite, so it goes away with the Starter
    WAIT = 6  # seconds the game has to draw a new board
    LOST = 12  # seconds a drawn board may go unanswered: the way home from a match takes several
    TEXT = 120

    def __init__(self, request, *, clock=time.time, emit=None, escape=lambda: 0):
        self.escape = escape  # GetAsyncKeyState for Escape while the game or a panel is in front, else 0
        self.state = request.with_name('board-v1.txt')
        self.shown = request.with_name('board-shown-v1.txt')
        self.click = request.with_name('board-click-v1.txt')
        self.clock = clock
        self.emit = emit or (lambda line: print(line, flush=True))
        self.key = None
        self.reset()

    def reset(self):
        self.token = self.body = self.written = self.refused = None
        self.until = self.asked = self.answered = 0
        self.actions = ()
        self.on_escape = self.escape_down = None

    def show(self, key, title, note, buttons, *, columns=(), rows=(), on_escape=None):
        """Draw or update the board. buttons: (text, chosen, action). False: the caller opens its own window.
        columns: (heading, width). rows: (team or None, values), as many on every page of one table."""
        now = self.clock()
        if key != self.key:
            self.close()
            self.key, self.token, self.asked = key, secrets.token_hex(12), now
        self.actions = tuple(action for _, _, action in buttons)
        self.on_escape = on_escape
        table = [f'H|{TAB.join(f"{width}:{self.plain(heading)}" for heading, width in columns)}'] if columns else []
        table += [f'R|{INKS.get(team, "-")}|{TAB.join(self.plain(value, 24) for value in values)}' for team, values in rows]
        lines = [f'T|{self.plain(title)}', f'S|{self.plain(note)}', *table,
                 *(f'B|{int(bool(chosen))}|{self.plain(text)}' for text, chosen, _ in buttons)]
        self.body = '\n'.join(lines)
        self.publish(now)
        return self.works(now)

    @classmethod
    def plain(cls, text, limit=TEXT):
        text = ' '.join(''.join(c if c.isprintable() else ' ' for c in str(text)).split()) or ' '
        return text if len(text) <= limit else text[:limit - 1] + '…'

    def works(self, now):
        if self.token is None:
            return False
        last = self.answered + self.LOST if self.answered else self.asked + self.WAIT
        if not self.refused and now > last:
            self.refused = 'no answer from the game'
            self.emit(f'The game does not show {self.key[0]}: {self.refused}.')
        return not self.refused

    def drawn(self):
        return bool(self.token and self.answered and not self.refused)

    def publish(self, now):
        if self.body == self.written and self.until - self.LIFE <= now < self.until - 4:
            return
        try:
            atomic_bytes(self.state, f'PRBOARD1\n{int(now) + self.LIFE}|{self.token}\n{self.body}\n'.encode('utf-8'))
        except OSError:
            return  # The game is reading the file. The next poll writes it again.
        self.written, self.until = self.body, int(now) + self.LIFE

    def close(self):
        if self.key is None:
            return
        self.key = None
        self.reset()
        for path in (self.state, self.click, self.shown):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass  # It expires by itself, and its token is no longer accepted.

    def take(self, path, limit):
        try:
            with path.open('rb') as stream:
                return stream.read(limit).decode('ascii')
        except (OSError, UnicodeError):
            return ''

    def poll(self):
        """Each UI tick while a board is open: read the game's answer, then a click."""
        if self.token is None:
            return
        now = self.clock()
        answer = re.fullmatch(r'(\d{1,12})\|([0-9a-f]{24})\|(?:(S)|F\|([ -~]{1,200}))\n', self.take(self.shown, 300))
        if answer and answer[2] == self.token:
            if answer[3] and abs(now - int(answer[1])) <= 3:
                self.answered, self.refused = now, None  # also when it comes late: the caller then drops its window
            elif answer[4] and not self.refused:
                self.refused = answer[4]
                self.emit(f'The game does not show {self.key[0]}: {self.refused}')
        self.publish(now)
        # FIX(game-drawn-results) #1179: Escape closes a board that asks for it. The key is read only while it is drawn.
        # Depends on: on_escape never being set for the vote, so Escape on a match's results screen stays the game's.
        if self.on_escape is not None and self.drawn():
            state = self.escape()
            was, self.escape_down = self.escape_down, bool(state & 0x8000)
            # The first read only says how the key stands: an Escape from before this board doesn't count, held or not.
            if was is False and state & 0x8001:
                self.on_escape()
                return
        click = re.fullmatch(r'([0-9a-f]{24})\|([1-9]\d?)\n', self.take(self.click, 64))
        if not click:
            return
        try:
            self.click.unlink()
        except OSError:
            return  # Still being written. Act on it once, when it can be removed.
        if click[1] == self.token and int(click[2]) <= len(self.actions):
            self.actions[int(click[2]) - 1]()


def build_fullscreen_status(desktop, palette):
    import tkinter as tk
    from tkinter import ttk

    PANEL, MUTED, ACCENT = palette
    background = desktop.skin_color(PANEL)
    desktop.fullscreen_status = footer = tk.Frame(desktop.root, bg=background)
    footer.pack(side='bottom', fill='x')
    tk.Frame(footer, bg='#334458', height=1).pack(fill='x')
    desktop.fullscreen_server = tk.Label(footer, bg=background, fg=desktop.skin_color(MUTED), padx=12, pady=4,
                                      anchor='w', justify='left', font=('Segoe UI', 10, 'bold'))
    desktop.fullscreen_server.pack(fill='x')
    desktop.fullscreen_activity = tk.Label(footer, bg=background, fg=desktop.skin_color(MUTED), padx=12, pady=2,
                                        anchor='w', justify='left', font=('Segoe UI', 10))
    desktop.skin_style.configure('Fullscreen.Horizontal.TProgressbar', background=desktop.skin_color(ACCENT),
                              troughcolor=desktop.skin_color('#0b1a29'), thickness=4)
    desktop.fullscreen_progress = ttk.Progressbar(footer, style='Fullscreen.Horizontal.TProgressbar',
                                               mode='determinate')
    # FIX(fullscreen-lobby-report) #650
    # Depends on: PanelWindow.position sizing the popup from this footer's requested height.
    # Keep progress space even when idle. A Text widget requests lines, independent of its content.
    desktop.lobby_report_panel = panel = tk.Frame(footer, bg=background, padx=10, pady=3)
    track = tk.Frame(panel, height=5, bg=background)
    track.pack(side='bottom', fill='x')
    desktop.lobby_report_progress = ttk.Progressbar(track, style='Fullscreen.Horizontal.TProgressbar')
    report = desktop.lobby_report = tk.Text(panel, height=3, width=1, wrap='word', state='disabled',
                                        bg=background, fg=desktop.skin_color(MUTED), relief='flat',
                                        highlightthickness=0, borderwidth=0, font=('Segoe UI', 10))
    scroll = ttk.Scrollbar(panel, command=report.yview)
    scroll.pack(side='right', fill='y')
    report.configure(yscrollcommand=scroll.set)
    report.tag_configure('phase', foreground=desktop.skin_color(ACCENT))
    report.pack(fill='both', expand=True)
    desktop.fullscreen_status_width = None
    desktop.fullscreen_status_values = None


def refresh_fullscreen_status(desktop):
    connection = f'{desktop.connected_server_name.get()} · {desktop.server_connection_text.get()}'
    map_notice = desktop.map_status.get() if desktop.map_sync is not None else ''
    progress = desktop.visible_map_progress
    if progress is not None and not map_notice:
        map_notice = f'Map sync · {progress[0]} / {progress[1]} files'
    map_queue = desktop.map_queue_notice.get() if getattr(desktop, 'map_active', None) is not None else ''
    in_lobby = (desktop.current_panel == 'lobbies' and desktop.room is not None and not desktop.entry_open
                and desktop.lobby_panel.winfo_manager())
    release = str(desktop.release_progress.cget('text'))
    messages = ((desktop.status.get(), desktop.preparation.get(), map_queue, map_notice, release) if in_lobby
                else (release, map_queue or map_notice, desktop.preparation.get(), desktop.status.get()))
    activity = '\n'.join(dict.fromkeys(message for message in messages if message and message not in (
        'Community service connected.', 'Checking community service…')))
    phase = desktop.phase.get() if in_lobby else None
    values = connection, activity, progress, phase
    if values == desktop.fullscreen_status_values:
        return
    desktop.fullscreen_status_values = values
    if in_lobby:
        report = desktop.lobby_report
        if not desktop.lobby_report_panel.winfo_manager():
            for widget in (desktop.fullscreen_server, desktop.fullscreen_activity, desktop.fullscreen_progress):
                widget.pack_forget()
            desktop.lobby_report_panel.pack(fill='x')
            top = '1.0'
        else:
            top = report.index('@0,0')
        report.configure(state='normal')
        report.delete('1.0', 'end')
        report.insert('end', phase, 'phase')
        report.insert('end', '\n' + connection)
        if activity:
            report.insert('end', '\n' + activity)
        report.configure(state='disabled')
        report.yview(top)
        if progress is None:
            desktop.lobby_report_progress.place_forget()
        else:
            desktop.lobby_report_progress.configure(value=progress[0], maximum=progress[1])
            desktop.lobby_report_progress.place(relwidth=1, relheight=1)
        return
    if desktop.lobby_report_panel.winfo_manager():
        desktop.lobby_report_panel.pack_forget()
        desktop.fullscreen_server.pack(fill='x')
    desktop.fullscreen_server.configure(text=connection)
    desktop.fullscreen_activity.configure(text=activity)
    if activity and not desktop.fullscreen_activity.winfo_manager():
        desktop.fullscreen_activity.pack(fill='x', after=desktop.fullscreen_server)
    elif not activity:
        desktop.fullscreen_activity.pack_forget()
    if progress is None:
        desktop.fullscreen_progress.pack_forget()
    else:
        desktop.fullscreen_progress.configure(value=progress[0], maximum=progress[1])
        if not desktop.fullscreen_progress.winfo_manager():
            desktop.fullscreen_progress.pack(fill='x', padx=12, pady=(2, 6))


def build_minimap_center(desktop, card, background, muted):
    import tkinter as tk
    from tkinter import ttk
    import player_profile

    modes = ('player', 'playfield')
    desktop.label(card, 'Minimap center', 10, True, bg=background).pack(anchor='w', pady=(0, 6))
    picker = ttk.Combobox(card, state='readonly', width=26,
                          values=('Center on player', 'Center on center of playfield'))
    picker.pack(fill='x')
    hint = tk.Label(card, bg=background, fg=muted, font=('Segoe UI', 9), anchor='w')
    hint.pack(fill='x')

    message = 'Applies now when the HUD minimap is visible.'

    def reload():
        picker.current(modes.index(player_profile.load_minimap_center()))
        hint.configure(text=message)

    def save(_event):
        try:
            player_profile.save_minimap_center(modes[picker.current()])
            hint.configure(text=message)
        except (OSError, ValueError):
            reload()
            hint.configure(text='Could not save the minimap center.')

    picker.bind('<<ComboboxSelected>>', save)
    reload()
    return picker, reload


def build_tribes_profile(desktop, panel, palette, section):
    import tkinter as tk
    from tkinter import ttk

    BG, PANEL, MUTED = palette

    toggle = ('Off', 'On')
    colors = ('White', 'Red', 'Orange', 'Yellow', 'Green', 'Blue', 'Purple')
    # A tuple of strings is a native choice list. Numeric controls use
    # (minimum step, maximum step, steps per unit, display suffix).
    percent = (0, 100, 1, '%')
    mouse, stick, aim = (2, 400, 2, ''), (20, 400, 2, ''), (10, 200, 1, '')
    groups = {
        # FIX(native-inheritance-menu) #550
        # Depends on: matching the game category and axis order in phoenix_retail_menu.lua.
        'inheritance': ('Projectile velocity inheritance', [
            (f'{weapon} · {axis}', percent)
            for weapon in ('Spinfusor', 'Bolt Launcher', 'Chaingun', 'Thumper', 'Plasma Gun', 'Honorfusor')
            for axis in ('Forward', 'Lateral')]),
        'audio': ('Game audio', [(name, percent) for name in (
            'Master', 'Sound effects', 'Music', 'Lobby music', 'VGS', 'Announcer', 'Ambience', 'Voice'
        )] + [('Play audio in background', toggle)]),
        'voice': ('Tribes voice chat', [('Voice chat', toggle), ('Push to talk', toggle)]),
        'hud': ('Interface', [
            ('Minimap', toggle), ('Ski mode indicator', toggle),
            ('Crosshair', toggle), ('Crosshair color', colors),
            ('Velocity crosshair', toggle), ('Clamp flag overlays', toggle),
            ('Damage numbers', toggle), ('Damage number color', colors),
            ('Friendly names', ('When targeted', 'When visible')), ('Ground targeter', toggle),
            ('FPS stats', toggle), ('Network stats', toggle),
            ('VGS', toggle), ('Legacy VGS', toggle),
            ('Show accuracy info', toggle), ('Crosshair shadow opacity', percent)]),
        'camera': ('Camera and display', [
            ('Field of view', (70, 120, 1, '')), ('Adjust FOV with speed', toggle),
            ('Camera movement', percent), ('Motion blur', toggle),
            ('Gamma', (19, 25, 10, '')), ('Safe frame', (90, 100, 1, '%')), ('Camera bob', toggle)]),
        'controls': ('Mouse and controller', [
            ('Invert Y axis', toggle), ('Aim down sights', ('Hold', 'Toggle')),
            ('Mouse sensitivity', mouse), ('Mouse aiming sensitivity', mouse),
            ('Controller horizontal', stick), ('Controller vertical', stick),
            ('Controller aiming X', aim), ('Controller aiming Y', aim),
            ('Auto sprint', toggle), ('Manual jetpack thrust', toggle), ('Deployable preview', toggle)]),
    }
    title, specs = groups[section]
    widths = [3] * len(specs)
    if section == 'audio':
        widths[-1] = 1  # Keep the original background audio flag.
    size = sum(widths)

    def numeric(spec):
        return isinstance(spec[0], int)

    def display(spec, step):
        return f'{step / spec[2]:g}{spec[3]}'

    def valid_step(spec, step):
        if numeric(spec):
            return spec[0] <= step <= spec[1]
        return 0 <= step < len(spec)

    def choices(spec):
        if not numeric(spec):
            return spec
        low, high, factor, _ = spec
        stride = 1 if high-low <= 20 else 5*factor
        return tuple(display(spec, step) for step in sorted({low, high, *range(high, low, -stride)}))

    desktop.label(panel, title, 16, True).pack(anchor='w', pady=(6, 8))
    grid = tk.Frame(panel, bg=BG)
    grid.pack(fill='x')
    if section == 'inheritance':
        desktop.label(panel, 'For unavailable weapons, save a value in Esc → Settings → Controls first.',
                      10, bg=BG).pack(anchor='w', before=grid, pady=(0, 6))
    if section == 'voice':
        desktop.label(panel, 'These settings do not change Phoenix proximity voice.',
                      10, bg=BG).pack(anchor='w', before=grid, pady=(0, 6))
    grid.columnconfigure((0, 1), weight=1, uniform=section)
    fields = panel.fields = []
    # FIX(hud-minimap-center) #592
    # Depends on: keeping the local choice out of the fixed-width retail profile exchange.
    if section == 'hud':
        card = tk.Frame(grid, bg=PANEL, padx=12, pady=8)
        card.grid(row=0, column=1, sticky='ew', padx=(6, 0), pady=4)
        panel.minimap_center, reload_center = build_minimap_center(desktop, card, PANEL, MUTED)
    for i, (name, spec) in enumerate(specs):
        row, col = divmod(i + int(section == 'hud' and i > 0), 2)
        card = tk.Frame(grid, bg=PANEL, padx=12, pady=8)
        card.grid(row=row, column=col, sticky='ew', padx=(0, 6) if not col else (6, 0), pady=4)
        desktop.label(card, name, 10, True, bg=PANEL).pack(anchor='w', pady=(0, 6))
        field = ttk.Combobox(card, values=choices(spec), state='disabled', width=10)
        field.pack(fill='x')
        fields.append(field)
    actions = tk.Frame(panel, bg=BG)
    actions.pack(fill='x', pady=(10, 0))
    apply = desktop.button(actions, f'Apply {section}', lambda: request(True))
    reload = desktop.button(actions, 'Reload', lambda: request(False), False)
    apply.pack(side='left', padx=(0, 6))
    reload.pack(side='left')
    apply.configure(state='disabled')
    status = panel.status = tk.StringVar(panel)
    tk.Label(panel, textvariable=status, bg=BG, fg=MUTED, anchor='w', justify='left',
             wraplength=440, font=('Segoe UI', 10)).pack(fill='x', pady=8)
    panel.pending = None

    def request(save):
        if section == 'hud' and not save:
            reload_center()
        if panel.pending:
            return
        payload = 'read'
        if save:
            parts = []
            for i, (field, (name, spec)) in enumerate(zip(fields, specs)):
                old = panel.loaded[i*3:i*3+3]
                if old.startswith('x'):
                    parts.append(old)
                    continue
                if numeric(spec):
                    value = field.get().strip().removesuffix(spec[3])
                    number = float(value)*spec[2] if re.fullmatch(r'[0-9]{1,3}(?:[.][0-9]{1,2})?', value) else -1.0
                    if not number.is_integer() or not valid_step(spec, number):
                        status.set(f'{name} needs {display(spec, spec[0])} to {display(spec, spec[1])} '
                                   f'in steps of {display(spec, 1)}.')
                        return
                    step = int(number)
                else:
                    step = field.current()
                    if not valid_step(spec, step):
                        status.set(f'Choose an option for {name}.')
                        return
                parts.append(str(step).zfill(widths[i]))
            payload = panel.loaded + ''.join(parts)
        nonce = secrets.token_hex(8)
        exchange = desktop.embedded.request.parent / 'exchange'
        command = exchange / f'{section}-request.txt'
        reply = exchange / f'{section}-reply.txt'
        try:
            atomic_bytes(command, (nonce + '|' + payload).encode('ascii'))
        except OSError:
            status.set('Cannot reach the game. Try Reload.')
            return
        for field in (*fields, apply, reload):
            field.configure(state='disabled')
        panel.pending = nonce
        status.set('Applying changes…' if save else 'Reading game settings…')

        def poll(remaining):
            try:
                with reply.open('rb') as stream:
                    answer = stream.read(len(nonce) + 1 + size + 1).decode('ascii')
            except (OSError, UnicodeError):
                answer = ''
            if not answer.startswith(nonce + '|'):
                if remaining:
                    desktop.schedule_ui(100, poll, remaining-1)
                    return
                answer = ''
                try:
                    if command.read_bytes() == (nonce + '|' + payload).encode('ascii'):
                        command.unlink()
                except OSError:
                    pass
            panel.pending = None
            reload.configure(state='normal')
            values = answer.partition('|')[2]
            parts = [values[i*3:i*3+3] for i in range(len(fields))]
            if (len(values) != size or (save and values != payload[size:]) or
                    any(part != 'x'*width and not (part.isdigit() and valid_step(spec, int(part)))
                        for part, width, (_, spec) in zip(parts, widths, specs))):
                status.set(f'Could not confirm game {section}. Reload before editing.')
                return
            panel.loaded = values
            for field, part, (_, spec) in zip(fields, parts, specs):
                if part.startswith('x'):
                    field.set('Unavailable')
                elif numeric(spec):
                    field.set(display(spec, int(part)))
                    field.configure(state='normal')
                else:
                    field.current(int(part))
                    field.configure(state='readonly')
            if values == 'x'*size:
                status.set('Settings unavailable. Try Reload from the home screen.')
                return
            apply.configure(state='normal')
            status.set(('Changes applied. ' if save else '') +
                       ('Only values reported by the game can be edited.' if 'x' in values else 'Settings loaded.'))

        desktop.schedule_ui(100, poll, 50)

    panel.load_settings = lambda: request(False)


def build_tribes_display(desktop, panel, palette):
    import tkinter as tk
    from tkinter import ttk

    BG, PANEL, MUTED = palette

    desktop.label(panel, 'Display', 16, True).pack(anchor='w', pady=(6, 8))
    modes = ('Fullscreen', 'Borderless fullscreen', 'Windowed')
    sizes = ('1024x768', '1280x720', '1280x800', '1366x768', '1600x900', '1920x1080',
             '1920x1200', '2560x1080', '2560x1440', '2560x1600', '3440x1440', '3840x2160')
    for title, options, name in (('Screen mode', modes, 'mode'), ('Resolution', sizes, 'resolution')):
        desktop.label(panel, title, 10, True).pack(anchor='w', pady=(8, 4))
        field = ttk.Combobox(panel, values=options, state='disabled')
        field.pack(fill='x')
        setattr(panel, name, field)
    mode, resolution = panel.mode, panel.resolution
    tk.Label(panel, text='Fullscreen applies in matches. The menu stays borderless so you can use its controls.',
             bg=BG, fg=MUTED, anchor='w', justify='left',
             wraplength=420, font=('Segoe UI', 9)).pack(fill='x', pady=(6, 0))
    actions = tk.Frame(panel, bg=BG)
    actions.pack(fill='x', pady=(12, 6))
    preview = desktop.button(actions, 'Preview', lambda: request('try'))
    keep = desktop.button(actions, 'Keep', lambda: request('keep'))
    undo = desktop.button(actions, 'Revert', lambda: request('undo'), False)
    reload = desktop.button(actions, 'Reload', lambda: request('read'), False)
    for button in (preview, keep, undo, reload):
        button.pack(side='left', padx=(0, 6))
    status = panel.status = tk.StringVar(panel)
    tk.Label(panel, textvariable=status, bg=BG, fg=MUTED, anchor='w', justify='left',
             wraplength=420, font=('Segoe UI', 10)).pack(fill='x', pady=8)
    panel.pending = panel.trial = panel.loaded = None

    def controls():
        editing = panel.loaded and not panel.pending and not panel.trial
        mode.configure(state='readonly' if editing else 'disabled')
        resolution.configure(state='normal' if editing and mode.current() != 1 else 'disabled')
        preview.configure(state='normal' if editing else 'disabled')
        for button in (keep, undo):
            button.configure(state='normal' if panel.trial and not panel.pending else 'disabled')
        reload.configure(state='disabled' if panel.pending or panel.trial else 'normal')

    def native_size(event=None):
        if mode.current() == 1:
            resolution.set(f'{panel.winfo_screenwidth()}x{panel.winfo_screenheight()}')
        controls()

    mode.bind('<<ComboboxSelected>>', native_size)

    def countdown(token, deadline):
        if panel.trial != token or panel.pending:
            return
        seconds = int(deadline - time.monotonic())
        if seconds <= 0:
            request('undo')
            return
        status.set(f'Keep this display? Reverting in {seconds} seconds.')
        desktop.schedule_ui(250, countdown, token, deadline)

    def request(action):
        if panel.pending:
            return
        path = getattr(desktop.embedded, 'request', None)
        if not path:
            status.set('Open the in-game menu to read display settings.')
            return
        exchange = path.parent / 'exchange'
        command, reply = exchange/'display-request.txt', exchange/'display-reply.txt'
        payload = action
        if action == 'try':
            size = re.fullmatch(r'([0-9]{3,5}) *[xX×] *([0-9]{3,5})', resolution.get().strip())
            if (not size or not 1024 <= int(size[1]) <= 16384 or not 720 <= int(size[2]) <= 16384
                    or int(size[1])*int(size[2]) > 7680*4320 or mode.current() < 0):
                status.set('Enter at least 1024x720 and no more pixels than 8K UHD.')
                return
            target = f'{mode.current()}x{int(size[1])}x{int(size[2])}'
            if target == panel.loaded:
                status.set('Already using this display setting.')
                return
            payload = f'try{int(time.time())}a{panel.loaded}a{target}'
        elif action in ('keep', 'undo'):
            if not panel.trial:
                return
            payload += panel.trial
        token = secrets.token_hex(8)
        started = time.monotonic()
        try:
            atomic_bytes(command, (token + '|' + payload).encode('ascii'))
        except OSError:
            status.set('Cannot reach the game. Unconfirmed changes will revert.')
            return
        panel.pending = token
        controls()
        status.set('Waiting for the game…')

        def poll():
            try:
                with reply.open('rb') as stream:
                    result = stream.read(64).decode('ascii')
            except (OSError, UnicodeError):
                result = ''
            if not result.startswith(token + '|') and time.monotonic() - started < 5:
                desktop.schedule_ui(100, poll)
                return
            if action in ('try', 'keep', 'undo'):
                desktop.embedded.placement = None
            panel.pending = panel.trial = None
            if action == 'try' and result == token + '|preview' + target:
                panel.trial = token
                controls()
                if panel.winfo_manager():
                    countdown(token, started + 15)
                else:
                    request('undo')
                return
            value = result.partition('|')[2]
            match = re.fullmatch(r'([012])x([0-9]{1,5})x([0-9]{1,5})', value)
            if not match or not result.startswith(token + '|') or action == 'try':
                panel.loaded = None
                status.set('Display change unconfirmed. Reload to check the current mode.')
            else:
                panel.loaded = value
                mode.current(int(match[1]))
                resolution.set(f'{match[2]}x{match[3]}')
                status.set({'keep': 'Display saved.', 'undo': 'Previous display restored.',
                            'read': 'Preview changes before saving. Unconfirmed changes revert automatically.'}[action])
            controls()

        desktop.schedule_ui(100, poll)

    panel.load_settings = lambda: request('read')
    panel.cancel_preview = lambda: request('undo')
    controls()


def build_tribes_settings(desktop, panel, palette):
    # The running game owns its profile. Use the private menu exchange,
    # never edit a live GameUserSettings.ini from the Starter.
    import tkinter as tk
    from tkinter import ttk

    BG, PANEL, MUTED = palette

    labels = ('View distance', 'Textures', 'Shadows', 'Anti-aliasing', 'Effects', 'Post processing',
              'Global illumination', 'Reflections', 'Foliage', 'Shading', 'VSync', 'Dynamic resolution')
    levels = ('Low', 'Medium', 'High', 'Epic', 'Cinematic')
    heading = tk.Frame(panel, bg=BG)
    heading.pack(fill='x', pady=(6, 4))
    desktop.label(heading, 'Game graphics', 16, True).pack(side='left')
    limits = ('Unlimited', '30', '60', '75', '90', '120', '144', '165', '180', '240', '360')
    fps = panel.game_fps = ttk.Combobox(heading, values=limits, state='disabled', width=12)
    fps.pack(side='right')
    desktop.label(heading, 'Match FPS limit', 10, True).pack(side='right', padx=8)
    scale_row = tk.Frame(panel, bg=BG)
    scale_row.pack(fill='x')
    desktop.label(scale_row, 'Quality preset', 10, True).pack(side='left', padx=(0, 8))
    preset = panel.quality_preset = ttk.Combobox(scale_row, values=levels, state='disabled', width=12)
    preset.pack(side='left')
    scales = ('Default', '50%', '60%', '66.67%', '70%', '75%', '80%', '85%', '90%', '95%', '100%')
    scale = panel.game_scale = ttk.Combobox(scale_row, values=scales, state='disabled', width=12)
    scale.pack(side='right')
    desktop.label(scale_row, 'Match render scale', 10, True).pack(side='right', padx=8)
    grid = tk.Frame(panel, bg=BG)
    grid.pack(fill='x', pady=10)
    grid.columnconfigure((0, 1), weight=1, uniform='graphics')
    inputs = []
    for index, name in enumerate(labels):
        row, col = divmod(index, 2)
        card = tk.Frame(grid, bg=PANEL, padx=12, pady=8)
        card.grid(row=row, column=col, sticky='ew', padx=(0, 6) if not col else (6, 0), pady=4)
        desktop.label(card, name, 10, True, bg=PANEL).pack(anchor='w', pady=(0, 6))
        choice = ttk.Combobox(card, values=levels if index < 10 else ('Off', 'On'),
                              state='disabled', width=10)
        choice.pack(fill='x')
        inputs.append(choice)
    status = tk.StringVar(panel)
    panel.fields, panel.status = inputs, status

    # Presets only edit the visible quality groups. The game still validates
    # and saves the entire selection on Apply, including older protocols.
    def show_preset(event=None):
        selected = {field.get() for field in inputs[:10] if field.instate(['readonly'])}
        preset.set(selected.pop() if len(selected) == 1 else 'Custom')

    def choose_preset(event):
        level = preset.current()
        if level >= 0 and preset.instate(['readonly']):
            for field in inputs[:10]:
                if field.instate(['readonly']):
                    field.current(level)

    preset.bind('<<ComboboxSelected>>', choose_preset)
    for field in inputs[:10]:
        field.bind('<<ComboboxSelected>>', show_preset)

    actions = tk.Frame(panel, bg=BG)
    actions.pack(fill='x')
    apply = desktop.button(actions, 'Apply graphics', lambda: request(True))
    reload = desktop.button(actions, 'Reload', lambda: request(False), False)
    apply.pack(side='left', padx=(0, 6))
    reload.pack(side='left')
    tk.Label(panel, textvariable=status, bg=BG, fg=MUTED, anchor='w', justify='left',
             wraplength=440, font=('Segoe UI', 10)).pack(fill='x', pady=8)
    panel.pending = None
    panel.loaded = ''
    apply.configure(state='disabled')

    def request(save, version=4):
        if panel.pending:
            return
        path = getattr(desktop.embedded, 'request', None)
        nonce = secrets.token_hex(8)
        payload = 'read' if version == 1 else f'read{version}'
        pattern = r'[0-4]{6}(?:[0-4x]{4}[01x]{2}(?:(?:[0-9]{3}|xxx)(?:0[0-9]{4}|10000|xxxxx)?)?)?'
        if save:
            payload = ''.join('x' if old == 'x' else str(field.current())
                              for old, field in zip(panel.loaded, inputs))
            if len(panel.loaded) >= 15:
                limit = fps.get().strip()
                if panel.loaded[12:15] == 'xxx':
                    payload += 'xxx'
                elif limit == 'Unlimited':
                    payload += '000'
                elif re.fullmatch('[0-9]{1,3}', limit):
                    payload += limit.zfill(3)
                else:
                    status.set('Enter a whole FPS limit from 0 to 999. Zero means Unlimited.')
                    return
            if len(panel.loaded) == 20:
                if panel.loaded[15:] == 'xxxxx':
                    payload += 'xxxxx'
                elif scale.get().strip() == 'Default':
                    payload += '00000'
                else:
                    percent = scale.get().strip().removesuffix('%')
                    if not re.fullmatch(r'[0-9]{1,3}(?:[.][0-9]{1,2})?', percent):
                        status.set('Enter a render scale of 50–100% with up to two decimal places.')
                        return
                    value = round(float(percent) * 100)
                    if not 5000 <= value <= 10000 and value != int(panel.loaded[15:]):
                        status.set('Choose Default or enter a render scale of 50–100%.')
                        return
                    payload += f'{value:05d}'
            if not re.fullmatch(pattern, payload) or len(payload) != len(panel.loaded):
                return
        fps.configure(state='disabled')
        scale.configure(state='disabled')
        preset.configure(state='disabled')
        for field in inputs:
            field.configure(state='disabled')
        apply.configure(state='disabled')
        if not path:
            status.set('Open the in-game menu to read TRIBES graphics settings.')
            return
        exchange = path.parent / 'exchange'
        command = exchange / 'graphics-request.txt'
        reply = exchange / 'graphics-reply.txt'
        try:
            atomic_bytes(command, (nonce + '|' + payload).encode('ascii'))
        except OSError:
            status.set('Cannot reach the game. Try Reload.')
            return
        status.set('Applying graphics…' if save else 'Reading game settings…')
        reload.configure(state='disabled')
        panel.pending = nonce

        def poll(remaining):
            try:
                with reply.open('rb') as stream:
                    answer = stream.read(64).decode('ascii')
            except (OSError, UnicodeError):
                answer = ''
            if not answer.startswith(nonce + '|'):
                if remaining:
                    desktop.schedule_ui(100, poll, remaining-1)
                    return
                try:
                    command.unlink(missing_ok=True)
                except OSError:
                    pass
                answer = ''
            panel.pending = None
            reload.configure(state='normal')
            values = answer.partition('|')[2]
            if not save and version > 1 and values == 'error':
                request(False, version - 1)
                return
            if not re.fullmatch(pattern, values) or (save and values != payload):
                status.set('Could not confirm game graphics. Try Reload from the home screen.')
                return
            panel.loaded = values
            if len(values) == 20 and values[15:] != 'xxxxx':
                value = int(values[15:])
                label = f'{value / 100:g}%' if value else 'Default'
                scale.configure(values=scales if label in scales else (*scales, label), state='normal')
                scale.set(label)
            else:
                scale.set('Unavailable')
            if len(values) >= 15 and values[12:15] != 'xxx':
                limit = str(int(values[12:15])) if values[12:15] != '000' else 'Unlimited'
                fps.configure(values=limits if limit in limits else (*limits, limit), state='normal')
                fps.set(limit)
            else:
                fps.set('Unavailable')
            for field, value in zip(inputs, values.ljust(len(inputs), 'x')):
                if value == 'x':
                    field.set('Unavailable')
                else:
                    field.current(int(value))
                    field.configure(state='readonly')
            apply.configure(state='normal')
            preset.configure(state='readonly')
            show_preset()
            status.set('Graphics applied.' if save else 'Current game settings loaded.')

        desktop.schedule_ui(100, poll, 50)

    panel.load_settings = lambda: request(False)


def panel_rectangle(page, width, height, requested_height=None, *, footer_height=0):
    if page == 'home':
        x = round(.235 * width)
        foot = round(.977 * height)
        available = round(.975 * width) - x
        span = min(available, max(min(530, round(.20 * width)), min(330, round(.59 * height))))
        return x, max(0, foot - footer_height), span, min(foot, footer_height)

    left, top, right, bottom = PAGE_BOUNDS[page]
    x, y = round(left * width), round(top * height)
    edge, foot = round(right * width), round(bottom * height)
    compact = width < 1120 or height < 700
    if page in ('create', 'code'):
        edge = max(edge, min(round(.975 * width), x + min(480, round(.80 * height))))
    if width > 2.15 * height:
        edge = min(edge, x + round(1.72 * height))
    if footer_height:
        foot = min(round(.974 * height), foot + footer_height)
    if requested_height is not None:
        if page in ('armor', 'weapons'):
            if footer_height:
                y = round((.12 if compact else .22) * height)
            elif compact:
                y = round(.21 * height)
            y = max(y, foot - requested_height)
        else:
            foot = min(foot, y + requested_height)
    return x, y, max(1, edge - x), max(1, foot - y)


def model_bytes(model):
    if model.texture is None:
        return struct.pack('<4sI', b'T3M1', model.count) + bytes(model.vertices)
    return (struct.pack('<4sIHH', b'T3M2', model.count, model.width, model.height)
            + bytes(model.vertices) + model.texture)

GWL_EXSTYLE = -20
GWLP_HWNDPARENT = -8
GWLP_WNDPROC = -4
WM_ACTIVATE = 0x0006
WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000
SW_HIDE = 0
GA_ROOTOWNER = 3
# Post the change to the surface's thread, show it, and leave focus alone.
SWP_SHOW_FRAME = 0x4000 | 0x0040 | 0x0020 | 0x0010 | 0x0200  # also keep the owner's Z order


# Linux (Steam Proton): a click on the panels must not take focus from the fullscreen game. Each focus move
# between the two windows makes the desktop check that the game still answers, and a busy desktop then
# reports "not responding" (GNOME, Dec 11). PHOENIX_PANEL_ACTIVATES=1 restores the Windows behaviour.
PANEL_ACTIVATES_ENV = 'PHOENIX_PANEL_ACTIVATES'
TEXT_ENTRY_CLASSES = frozenset(('Entry', 'TEntry', 'Spinbox', 'TSpinbox', 'Text', 'TCombobox'))


def under_wine():
    try:
        return hasattr(C.WinDLL('ntdll'), 'wine_get_version')
    except (AttributeError, OSError):
        return False


def game_keeps_focus(environ=None, *, wine=None):
    environ = os.environ if environ is None else environ
    return (under_wine() if wine is None else wine) and environ.get(PANEL_ACTIVATES_ENV) != '1'


def takes_typing(widget):
    """True for a control the player types into, as it stands now (a read-only choice list does not count)."""
    try:
        return widget.winfo_class() in TEXT_ENTRY_CLASSES and str(widget.cget('state')) == 'normal'
    except Exception:  # noqa: BLE001 - a destroyed widget or a menu's name string is not a text field
        return False


class PanelWindow:
    keeps_focus = False  # Linux: the game stays the active window (game_keeps_focus)
    typing = False       # ...except while the player types in a text field
    guards = ()
    game_pid = None
    surface_lost = False
    focus_sent = True  # No marker in a fresh session means active.
    placement_dpi = None
    retry_delay = 0.0
    retry_after = 0.0
    retail_session = None
    board = None  # GameBoard, in the in-game menu only

    def __init__(self, request, stopped, cooked_suits):
        self.request = request
        self.status_file = request.with_name('panel-status.txt')
        self.stopped = stopped
        self.hwnd = None
        self.parent = None
        self.restart = None
        self.releases = None  # Linux: the native Starter installs releases (ubuntu_menu.ProtonMenu)
        self.page = None
        self.placement = None
        self.published = {}
        self.armory = request.parent / 'armory'
        self.cooked_suits = cooked_suits
        self.moves = SimpleQueue()
        self.positioner = Thread(target=self.move_surface, name='Phoenix panel positioning')
        self.user = C.WinDLL('user32', use_last_error=True)
        self.enum_callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        signature = {
            'EnumWindows': (W.BOOL, self.enum_callback, W.LPARAM),
            'IsWindow': (W.BOOL, W.HWND),
            'IsIconic': (W.BOOL, W.HWND),
            'GetAsyncKeyState': (C.c_short, C.c_int),
            'IsWindowVisible': (W.BOOL, W.HWND),
            'GetWindowThreadProcessId': (W.DWORD, W.HWND, C.POINTER(W.DWORD)),
            'GetClassNameW': (C.c_int, W.HWND, W.LPWSTR, C.c_int),
            'GetWindowRect': (W.BOOL, W.HWND, C.POINTER(W.RECT)),
            'GetClientRect': (W.BOOL, W.HWND, C.POINTER(W.RECT)),
            'ClientToScreen': (W.BOOL, W.HWND, C.POINTER(W.POINT)),
            'GetForegroundWindow': (W.HWND,),
            'GetAncestor': (W.HWND, W.HWND, W.UINT),
            'GetDpiForWindow': (W.UINT, W.HWND),
            'GetWindowDpiAwarenessContext': (W.HANDLE, W.HWND),
            'GetThreadDpiAwarenessContext': (W.HANDLE,),
            'SetThreadDpiAwarenessContext': (W.HANDLE, W.HANDLE),
            'GetParent': (W.HWND, W.HWND),
            'GetWindowLongW': (W.LONG, W.HWND, C.c_int),
            'SetWindowLongW': (W.LONG, W.HWND, C.c_int, W.LONG),
            'SetWindowLongPtrW': (W.LPARAM, W.HWND, C.c_int, W.LPARAM),
            'ShowWindowAsync': (W.BOOL, W.HWND, C.c_int),
            'PostMessageW': (W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM),
            'SetWindowPos': (W.BOOL, W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT),
            'CallWindowProcW': (W.LPARAM, C.c_void_p, W.HWND, W.UINT, W.WPARAM, W.LPARAM),
            'SetForegroundWindow': (W.BOOL, W.HWND),
        }
        for name, (result, *parameters) in signature.items():
            function = getattr(self.user, name)
            function.restype = result
            function.argtypes = parameters

    def menu_window(self, pid):
        windows = []

        @self.enum_callback
        def visit(hwnd, _):
            owner = W.DWORD()
            self.user.GetWindowThreadProcessId(hwnd, C.byref(owner))
            if owner.value == pid and self.user.IsWindowVisible(hwnd):
                class_name = C.create_unicode_buffer(64)
                self.user.GetClassNameW(hwnd, class_name, len(class_name))
                if class_name.value == 'UnrealWindow':
                    windows.append(hwnd)
                    return False
            return True

        self.user.EnumWindows(visit, 0)
        return windows[0] if windows else None

    def embed(self, root, parent):
        root.overrideredirect(True)
        root.attributes('-alpha', .93)
        bounds = W.RECT()
        if self.user.GetClientRect(parent, C.byref(bounds)) and bounds.right and bounds.bottom:
            natural = float(root.tk.call('tk', 'scaling'))
            limit = max(1.0, min(bounds.right / 960, bounds.bottom / 620) * (96 / 72))
            root.tk.call('tk', 'scaling', min(natural, limit))
        root.geometry('1x1+50000+50000')
        root.update_idletasks()
        hwnd = self.user.GetParent(root.winfo_id())
        if not hwnd:
            raise OSError('The community panel window was not created.')
        # DXGI's fullscreen swap chain can paint over HWND children. An owned surface
        # composites above the game without a title bar, taskbar button or Alt+Tab entry.
        self.keeps_focus = game_keeps_focus()
        style = self.user.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style = (style & ~(WS_EX_APPWINDOW | WS_EX_NOACTIVATE)) | WS_EX_TOOLWINDOW
        self.user.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE if self.keeps_focus else style)
        self.user.SetWindowLongPtrW(hwnd, GWLP_HWNDPARENT, parent)
        if self.user.GetParent(hwnd) != parent:
            raise OSError('The community panel could not attach to the fullscreen launcher.')
        self.hwnd = hwnd
        self.parent = parent
        self.placement = None
        self.typing = False
        self.user.ShowWindowAsync(hwnd, SW_HIDE)
        if self.keeps_focus and self.guard_activation(hwnd):
            root.bind_all('<ButtonPress-1>', self.clicked, add='+')
            print('Community panels: the game keeps focus; a text field takes it while you type.', flush=True)
        elif self.keeps_focus:
            # The panels still open; a click gives them focus, as before this guard existed.
            self.keeps_focus = False
            self.user.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
            print('Community panels: could not keep the game focused; a click gives the panels focus.', flush=True)
        root._phoenix_embedded = self

    def guard_activation(self, hwnd):
        """Answer a click's "activate this window?" with no, unless the player is typing in the panel.

        Wine activates a clicked window whatever its style says, so the panel's own window procedure
        has to refuse. Everything else goes to Tk's procedure unchanged."""
        previous = None

        @C.WINFUNCTYPE(W.LPARAM, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        def guarded(window, message, wparam, lparam):
            if message == WM_MOUSEACTIVATE and not self.typing:
                return MA_NOACTIVATE
            if message == WM_ACTIVATE and not wparam & 0xFFFF:
                self.typing = False  # the player clicked the game: poll() puts the style back
            return self.user.CallWindowProcW(previous, window, message, wparam, lparam)

        self.guards = (*self.guards, guarded)  # the window calls it for as long as it lives
        previous = self.user.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, C.cast(guarded, C.c_void_p).value)
        return bool(previous)

    # FIX(menu-focus-recovery) #593: a borderless game stays visible while another app has focus.
    # Depends on: the owned Unreal window, Tk popups and the retail menu-focus.txt handoff.
    def in_foreground(self):
        active = self.user.GetForegroundWindow()
        if not active:
            return False
        ours = (self.parent, self.hwnd)
        if active in ours or self.user.GetAncestor(active, GA_ROOTOWNER) in ours:
            return True
        # Tk dropdowns and some modal dialogs have their own top-level window.
        thread = self.user.GetWindowThreadProcessId(active, None)
        return bool(thread and thread == self.user.GetWindowThreadProcessId(self.hwnd, None))

    def publish_focus(self, active):
        if self.retail_session is None or self.focus_sent == active:
            return
        # A paused game may miss the inactive tick. A distinct return token still resets Slate.
        value = f'active:{time.monotonic_ns()}'.encode('ascii') if active else b'inactive'
        try:
            atomic_bytes(self.request.with_name('menu-focus.txt'), value)
        except OSError:
            self.focus_sent = None  # File temporarily busy. Retry on the next poll.
        else:
            self.focus_sent = active

    def hide_surface(self):
        self.typing = False
        self.placement = None
        if self.user.IsWindowVisible(self.hwnd):
            self.moves.put((self.hwnd, None, None))

    def clicked(self, event):
        if self.page in (None, 'match') or not self.in_foreground():
            return
        wanted = takes_typing(event.widget)
        if wanted and not self.typing:
            self.take_keys(event.widget)
        elif not wanted and self.typing:
            self.return_keys()

    def take_keys(self, widget):
        """Make the panel the active window so the keyboard reaches a text field."""
        if not self.keeps_focus or not self.in_foreground():
            return
        self.typing = True
        self.allow_activation(True)
        widget.focus_force()

    def return_keys(self):
        self.typing = False
        self.allow_activation(False)
        if self.in_foreground():
            self.user.SetForegroundWindow(self.parent)

    def allow_activation(self, allowed):
        style = self.user.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        wanted = style & ~WS_EX_NOACTIVATE if allowed else style | WS_EX_NOACTIVATE
        if wanted != style:
            self.user.SetWindowLongW(self.hwnd, GWL_EXSTYLE, wanted)

    def move_surface(self):
        # SetWindowPos can synchronously re-enter Tk if called from a Tk callback.
        while (move := self.moves.get()) is not None:
            hwnd, placement, context = move
            # A new request can supersede a queued move even at identical dimensions.
            if hwnd != self.hwnd or placement is not self.placement or not self.user.IsWindow(hwnd):
                continue
            if (placement is None or self.stopped.is_set() or not self.in_foreground()
                    or not self.user.IsWindowVisible(self.parent) or self.user.IsIconic(self.parent)
                    or self.user.GetParent(hwnd) != self.parent
                    or self.retail_session is not None and requested_page(self.request) in (None, 'match', 'stream')):
                self.user.ShowWindowAsync(hwnd, SW_HIDE)
                continue
            # The owner can be replaced with a different DPI context after Tk starts.
            # Use the measuring thread's context carried by this particular move.
            if context:
                self.user.SetThreadDpiAwarenessContext(context)
            if not self.user.SetWindowPos(hwnd, None, *placement, SWP_SHOW_FRAME):
                print(f'Could not position the community panel: {C.WinError(C.get_last_error())}', flush=True)

    def restart_after_exit(self, folder, reconnect_server):
        if not self.user.PostMessageW(self.parent, 0x0010, 0, 0):  # WM_CLOSE
            raise C.WinError(C.get_last_error())
        self.restart = folder, reconnect_server

    def publish_model(self, slot, key, name, model):
        if slot not in (*CLASSES, 'inspect') or not key or len(key) > 120:
            raise ValueError('Invalid Unreal armory selection.')
        previous = self.published.get(slot)
        if previous is not None and previous[:2] == (key, model is not None):
            return
        self.armory.mkdir(exist_ok=True)
        # The marker is published last. Distinct filenames keep a reader on the
        # previous geometry if a selection changes while it is loading.
        model_name = f'{slot}-{1 if previous is not None and previous[2] == slot + "-0.t3m" else 0}.t3m'
        if model is not None:
            atomic_bytes(self.armory / model_name, model_bytes(model))
        else:
            model_name = ''
        document = {'key': key, 'name': name[:120], 'model': model_name}
        atomic_bytes(self.armory / (slot + '.json'), json.dumps(document).encode('utf-8'))
        self.published[slot] = key, model is not None, model_name

    def armory_view(self, page):
        self.armory.mkdir(exist_ok=True)
        atomic_bytes(self.armory / 'view.txt', page.encode('ascii'))

    def position(self, desktop, parent, page):
        rect = W.RECT()
        origin = W.POINT()
        if (not self.user.IsWindowVisible(parent) or self.user.IsIconic(parent)
                or not self.user.GetClientRect(parent, C.byref(rect)) or rect.right <= 1 or rect.bottom <= 1
                or not self.user.ClientToScreen(parent, C.byref(origin))):
            self.hide_surface()
            return
        footer = desktop.fullscreen_status
        desktop.refresh_fullscreen_status()
        footer_height = footer.winfo_reqheight()
        if page == 'home':
            requested_height = None
        else:
            requested_height = self.panel_height(desktop, page)
            if requested_height is not None:
                requested_height += footer_height
        if page in ('create', 'code') and desktop.room is not None and not desktop.entry_open:
            page = 'matches'
        x, y, width, height = panel_rectangle(page, rect.right, rect.bottom, requested_height,
                                               footer_height=footer_height)
        desktop.set_fullscreen_status_width(width)
        placement = origin.x + x, origin.y + y, width, height
        # FIX(panel-dpi-alignment) #597
        # Depends on: Tk measures the game and owned popup in the same screen coordinates.
        context = self.user.GetThreadDpiAwarenessContext() or self.user.GetWindowDpiAwarenessContext(parent)
        dpi = self.user.GetDpiForWindow(parent), context
        now = time.monotonic()
        if placement == self.placement and dpi == self.placement_dpi and self.user.IsWindowVisible(self.hwnd):
            # Windows can move or resize the borderless popup independently of the game.
            # Read the actual edges, tolerating fractional DPI rounding.
            actual = W.RECT()
            if not self.user.GetWindowRect(self.hwnd, C.byref(actual)):
                return
            left, top, w, h = placement
            if max(abs(actual.left - left), abs(actual.top - top),
                   abs(actual.right - (left + w)), abs(actual.bottom - (top + h))) <= 1:
                self.retry_after = self.retry_delay = 0.0
                return
            # Allow an asynchronous move to settle. Back off if the OS constrains it.
            if now < self.retry_after:
                return
            self.retry_delay = min(2.0, max(.2, self.retry_delay * 2))
        else:
            self.retry_delay = .2
        self.retry_after = now + self.retry_delay
        self.placement, self.placement_dpi = placement, dpi
        self.moves.put((self.hwnd, placement, context))

    def panel_height(self, desktop, page):
        if page in ('armor', 'weapons'):
            desktop.armor_panel.fit_tab()
            return desktop.armor_panel.panel.winfo_reqheight() + 24
        if page in ('create', 'code') and (desktop.room is None or desktop.entry_open):
            return desktop.play_strip.winfo_reqheight() + desktop.play_sections.winfo_reqheight() + 46
        if page == 'team':
            return desktop.switch_window.winfo_reqheight()
        if page in ('about', 'settings'):
            panel = desktop.connection_window if page == 'about' else desktop.settings_window
            credits = getattr(desktop, 'map_credits_window', None)
            if page == 'about' and credits is not None and credits._phoenix_panel.winfo_manager():
                panel = credits
            if panel is not None:
                return panel.winfo_reqheight()
        if page == 'ranked' and desktop.pug_panel is not None and not desktop.pug_panel.roster.winfo_manager():
            return desktop.pug_panel.panel.winfo_reqheight() + 24
        return None

    def refresh_owner(self):
        # A mode change can hide or replace the Unreal window. Only
        # rediscover a visible Unreal window from the owned game process.
        parent = self.parent
        if self.user.IsIconic(parent):
            self.placement = None
            return False
        if not self.user.IsWindowVisible(parent):
            self.placement = None
            parent = self.menu_window(self.game_pid)
            if not parent or self.user.IsIconic(parent):
                return False
        if self.user.GetParent(self.hwnd) != parent:
            self.user.SetWindowLongPtrW(self.hwnd, GWLP_HWNDPARENT, parent)
            if self.user.GetParent(self.hwnd) != parent:
                return False
            self.placement = None
        self.parent = parent
        return True

    def escape_state(self):
        return self.user.GetAsyncKeyState(0x1B) & 0xFFFF if self.in_foreground() else 0

    def start(self, desktop, navigate, parent):
        desktop.build_fullscreen_status()
        if not getattr(self, 'parent', None):
            self.parent = parent

        stream = None
        self.streaming = False
        if self.retail_session is not None:
            self.board = GameBoard(self.request, escape=self.escape_state)

        def update_page():
            nonlocal stream
            page = requested_page(self.request)
            publish_lobby_caption(self, desktop, page, int(time.time()))
            self.streaming = page == 'stream' and self.retail_session is not None
            if self.board is not None:
                self.board.poll()
            if stream and not self.streaming:
                if stream.token:
                    stream.suspend()
                if page not in (None, 'match', 'roster'):
                    stream = None
            if page == 'stream' and not self.streaming:
                return
            # FIX(public-mode-vote) #981
            # Depends on: the retail pause menu being the top route. Recheck the seat on every UI tick.
            if page == 'roster':
                public = getattr(desktop, 'public_panel', None)
                if self.retail_session is None or public is None or not public.live_roster():
                    # FIX(switch-team-in-match) #1184: the pause menu of a lobby match shows the team switch there.
                    # Depends on: the game asking for the roster page on every pause menu and for the match page after
                    # it; Desktop.offers_team_switch.
                    page = ('team' if self.retail_session is not None and desktop.offers_team_switch() is True
                            else 'match')
            if page in (None, 'match'):
                if self.retail_session is not None:
                    # A missing request while Lua replaces the file is not a menu return.
                    if page == 'match':
                        self.page = page
                    # Windows can restore an owned popup with its owner during a match.
                    self.hide_surface()
                    self.publish_focus(False)
                return
            if self.game_pid is not None:
                if not self.user.IsWindow(self.hwnd):
                    self.surface_lost = True
                    desktop.close()
                    return
                if not self.refresh_owner() or not self.in_foreground():
                    if stream and stream.token:
                        stream.suspend()
                    self.hide_surface()
                    self.publish_focus(False)
                    return
                self.publish_focus(True)
            elif not self.user.IsWindow(self.parent):
                desktop.close()
                return
            if self.streaming:
                self.hide_surface()
                self.page = page
                if getattr(self.retail_session, 'travelling', False) is True or desktop.closing:
                    if stream and stream.token:
                        stream.suspend()
                    return
                if stream is None:
                    stream = StreamPlay(self.request)
                try:
                    stream.poll(desktop, int(time.time()))
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    stream.suspend()  # The view stays unavailable until a new complete state is ready.
                return
            if self.board is not None and self.board.drawn():
                # The panel is a window above the game and would cover the board. It returns to the chosen page after it.
                self.hide_surface()
                return
            if self.keeps_focus and not self.typing:
                self.allow_activation(False)
            if page is not None:
                if page == 'home':
                    desktop.show_fullscreen_scene()
                elif page == 'team':
                    if page != self.page:
                        desktop.show_team_switch()
                elif page != self.page:
                    if page in ('matches', 'create', 'code'):
                        desktop.set_play_entry_mode(page)
                        navigate(desktop, 'play')
                        if desktop.room is None:
                            desktop.set_entry_open(True)
                            if page == 'code':
                                desktop.code_entry.focus_set()
                                self.take_keys(desktop.code_entry)  # Linux: the player asked to type a code
                    else:
                        desktop.set_play_entry_mode(None)
                        navigate(desktop, 'public' if page == 'roster' else page)
                self.position(desktop, self.parent, page)
                self.page = page

        def poll():
            if self.stopped.is_set():
                if stream:
                    stream.suspend()
                desktop.close()
                return
            # A transient Tk error while changing displays must not stop the
            # next menu request. Desktop stops scheduling once it closes.
            try:
                update_page()
            finally:
                desktop.schedule_ui(100, poll)

        poll()
        atomic_bytes(self.status_file, b'')


def requested_page(path):
    try:
        with path.open('rb') as stream:
            data = stream.read(32)
        page = data.decode('ascii').removesuffix('\n')
    except (OSError, UnicodeError):
        return None
    return page if data.endswith(b'\n') and (page in PAGES or page in ('match', 'stream')) else None


def run_fullscreen_panels(run, command, root, environment, artifact, *, menu_workdir=None, retail_session=None,
                          releases=None):
    """Run an owned Unreal menu while Tk processes the live panels.

    ``releases`` is given only by the Linux Starter, whose menu runs inside Proton: the Starter desktop asks
    it for a release switch, and it is told to restart instead of the Windows release launcher."""
    if menu_workdir is None:
        menu_workdir = root / 'Menu'
    stopped = Event()
    outcome = []
    request = artifact / 'panel-page.txt'
    owner = artifact / 'native' if retail_session is not None else artifact
    result_path = owner / 'execution.json'

    def supervise():
        try:
            outcome.append(run(command, menu_workdir, environment, owner))
        except Exception as error:
            outcome.append(error)
        finally:
            stopped.set()

    panels = PanelWindow(request, stopped, packaged_armor_suits(root))
    panels.retail_session = retail_session
    if retail_session is not None:
        try:
            request.with_name('menu-focus.txt').unlink(missing_ok=True)
        except OSError:
            panels.focus_sent = None  # Replace a stale marker once the exchange is writable.
    panels.releases = releases
    worker = Thread(target=supervise, name='Phoenix menu supervisor')
    panels.positioner.start()
    worker.start()
    try:
        while not stopped.wait(.10):
            if requested_page(request) is None:
                continue
            try:
                record = json.loads(result_path.read_bytes())
                pid = record['pid']
            except (KeyError, OSError, ValueError):
                continue
            parent = panels.menu_window(pid)
            if parent is not None:
                panels.parent = parent
                panels.game_pid = pid
                panels.surface_lost = False
                atomic_bytes(panels.status_file, 'Connecting to the community server…'.encode('utf-8'))
                try:
                    from direct_client import main
                    panels.user.SetThreadDpiAwarenessContext(panels.user.GetWindowDpiAwarenessContext(parent))
                    main(root, embedded=(panels, parent))
                except Exception as error:
                    print(f'Fullscreen community panels failed: {error}', flush=True)
                # A connection error or release restart can close the panels first.
                if not stopped.is_set() and panels.restart is None:
                    failed_page = requested_page(request)
                    atomic_bytes(panels.status_file,
                                 b'Community controls closed. Return home and select a menu to reconnect.')
                    # A replacement game window can open on the same page. Let
                    # menu_window rediscover it using the owned process ID.
                    while (not stopped.wait(.15) and not panels.surface_lost
                           and panels.user.IsWindow(panels.parent or parent)
                           and requested_page(request) in (None, failed_page)):
                        pass
                    panels.page = panels.placement = None
                if panels.restart is not None:
                    break
    finally:
        worker.join()
        panels.moves.put(None)
        panels.positioner.join()
    result = outcome[0]
    if isinstance(result, Exception):
        raise result
    if panels.restart is not None and result['status'] == 'terminal' and result['exit_code'] == 0:
        folder, server = panels.restart
        if releases is not None:
            releases.restart(folder, reconnect_server=server)
        elif retail_session is not None:
            # FIX(retail-switch-after-cleanup) #1036: the retail caller still owns the Windows game.
            # Depends on: phoenix_retail_start launching only after profile cleanup and gate release.
            return dict(result, starter_restart=panels.restart)
        else:
            from release_installs import launch_install
            launch_install(folder, reconnect_server=server)
    return result
