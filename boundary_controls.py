"""Lobby Advanced Rules controls for boundary mutators (#97, mutators master #46 item 10).

The lobby sends a boundary override with the ``rules`` action (``boundary={...}``, or ``None`` to
return to the map's defaults). The host merges it over the map's ``mutators.boundary`` and fixes the
result at match start (T3BackEndServer#115). Settings and per-game defaults:
T3BackEndServer docs/BOUNDARY_LAYER.md.
"""

import re
import tkinter as tk
from tkinter import ttk

from community_transport import (
    CommunityConnectionError, CommunityError, DEFAULT_LOBBY_RULES, DEFAULT_MATCH_LIMITS, DEFAULT_SPEED_CAPS,
    MAX_SPEED_KMH, validated_match_rule_preset,
)

# FIX(speed-caps-lift) T3BackEndServer#1494, #1038: a speed cap per armor is T3 (0: the game's own limits), a number
# (T3's limits lifted, the total clamped there) or No limit (MAX_SPEED_KMH: lifted, no clamp). A value saved as "Off"
# before this is 0, so it reads as T3.
# Depends on: the host's validated_speed_caps taking 0..MAX_SPEED_KMH, and movement_limits.lua treating the top as no limit.
SPEED_CAP_T3, SPEED_CAP_NO_LIMIT = 'T3', 'No limit'
SPEED_CAP_CHOICES = (SPEED_CAP_T3, SPEED_CAP_NO_LIMIT, *(str(v) for v in range(50, MAX_SPEED_KMH, 50)))


def speed_cap_text(value):
    return SPEED_CAP_T3 if value == 0 else SPEED_CAP_NO_LIMIT if value == MAX_SPEED_KMH else str(value)


def parse_speed_cap(text):
    """The cap a field's text names, or None when it names none."""
    text = text.strip()
    if text.lower() in (SPEED_CAP_T3.lower(), 'off'):
        return 0
    if text.lower() == SPEED_CAP_NO_LIMIT.lower():
        return MAX_SPEED_KMH
    if re.fullmatch(r'[0-9]{1,4}', text) and int(text) <= MAX_SPEED_KMH:
        return int(text)
    return None

try:
    from community_maps import validated_boundary
except ImportError:  # Starter updates do not replace community_maps.py; the host validates instead.
    def validated_boundary(value):
        if not isinstance(value, dict) or not value:
            raise ValueError('Invalid boundary settings.')
        return dict(value)

MODES = (('ignore', 'Ignore the boundary'), ('block', 'Block players and flag'),
         ('flag_only', 'Flag-only'), ('damage', 'Damage after grace time'))
MODE_LABEL = dict(MODES)
ON_OFF = ((True, 'On'), (False, 'Off'))

# key, label, choices as (value, text). Numbers offer common values; the field also accepts typing.
FIELDS = (
    ('mode', 'Boundary mode', MODES),
    ('warn_players', 'Warn players on crossing', ON_OFF),
    ('flag_rule', 'Flag outside', (('drop', 'Drop at the line'), ('return_after', 'Return home after a delay'),
                                   ('throw_home', 'Throw toward home'), ('none', 'Nothing'))),
    ('flag_return_delay_s', 'Flag return delay (s)', tuple((n, str(n)) for n in (1, 3, 5, 10, 15, 30, 45, 60))),
    ('flag_pickup_outside', 'Flag pickup from outside', ON_OFF),
    ('grace_s', 'Grace time before damage (s)', tuple((n, str(n)) for n in (0, 2, 4, 5, 10, 15, 30))),
    ('alert_interval_s', 'Alert interval (s)', tuple((n, str(n)) for n in (0.5, 1, 1.5, 2, 3))),
    ('damage_per_s', 'Damage per second (share of Light health)',
     tuple((n, f'{n:g}') for n in (0.025, 0.05, 0.075, 0.1, 0.25, 1))),
    ('vehicles', 'Vehicles outside', (('ignore', 'Ignore'), ('destroy', 'Destroy'))),
    ('apply_flight_ceiling', 'Apply flight ceiling', ON_OFF),
    ('apply_kill_floor', 'Apply kill floor', ON_OFF),
    # Only on a map without radar sensors or generators (community_maps.BASE_POWER_CHOICES).
    ('radar_without_sensors', 'Radar on a map without sensors',
     (('online', 'Online'), ('offline', 'Offline'), ('hidden', 'No minimap'))),
    ('power_without_generators', 'Power on a map without generators', (('powered', 'Powered'), ('unpowered', 'Unpowered'))),
    # FIX(force-field-lobby-rules) T3BackEndServer#995: every force field in the match, over each field's own map
    # rule (TA's: own team passes, shots blocked). Left on the map default, the host keeps each field's row.
    # Depends on: community_maps.FORCE_FIELD_CHOICES naming these keys and values.
    ('force_field_players', 'Who passes force fields',
     (('team', 'Own team'), ('enemy', 'The other team'), ('none', 'Nobody'), ('all', 'Everyone'))),
    ('force_field_shots', 'Shots through force fields', (('all', 'All pass'), ('none', 'None pass'))),
    # FIX(force-field-flag-block) T3BackEndServer#1001: a thrown or dropped flag at a powered field (every game: stopped).
    # Depends on: community_maps.FORCE_FIELD_CHOICES['force_field_flags'].
    ('force_field_flags', 'Flags through force fields', (('blocked', 'Stopped'), ('pass', 'Pass'))),
    # FIX(force-field-deployable-block) T3BackEndServer#1004: deploying through or into a powered field (every game:
    # refused). Depends on: community_maps.FORCE_FIELD_CHOICES['force_field_deployables'].
    ('force_field_deployables', 'Deploying through force fields', (('blocked', 'Refused'), ('pass', 'Allowed'))),
)
NUMBERS = {'flag_return_delay_s': int, 'grace_s': float, 'alert_interval_s': float, 'damage_per_s': float}


def text_for(key, value):
    choices = dict(next(field[2] for field in FIELDS if field[0] == key))
    return choices.get(value, f'{value:g}' if isinstance(value, float) else str(value))


def summary(settings):
    """Short description of boundary settings, e.g. 'Flag-only · warn · flag home after 5 s'."""
    if not settings:
        return "the map's own rules"
    parts = [MODE_LABEL.get(settings.get('mode'), 'Map mode')]
    if settings.get('warn_players'):
        parts.append('warn')
    rule = settings.get('flag_rule')
    if rule == 'return_after':
        parts.append(f"flag home after {settings.get('flag_return_delay_s', '?')} s")
    elif rule == 'drop':
        parts.append('flag drops at the line')
    elif rule == 'throw_home':
        parts.append('flag thrown toward home')
    if settings.get('mode') == 'damage':
        parts.append(f"{settings.get('grace_s', 0):g} s grace")
    if settings.get('vehicles') == 'destroy':
        parts.append('vehicles destroyed')
    return ' · '.join(parts)


def effective(default, override):
    merged = {**(default or {}), **(override or {})}
    return merged or None


def mode_values(default):
    """Combobox values: the map default first, then each mode."""
    return (f'Map default ({summary(default)})', *(label for _, label in MODES))


def mode_selection(default, override):
    mode = (override or {}).get('mode')
    return mode_values(default)[0] if mode is None else MODE_LABEL[mode]


def with_mode(override, index):
    """New override after choosing combobox entry ``index`` (0 is the map default mode)."""
    result = dict(override or {})
    if index == 0:
        result.pop('mode', None)
    else:
        result['mode'] = MODES[index - 1][0]
    return result or None


def parse_field(key, text, default_label):
    """Turn one dialog field into a value, or None for 'Map default'. Raises ValueError."""
    if text == default_label or not text.strip():
        return None
    choices = {label: value for value, label in next(field[2] for field in FIELDS if field[0] == key)}
    if text in choices:
        return choices[text]
    if key in NUMBERS:
        number = float(text)
        return int(number) if NUMBERS[key] is int and number.is_integer() else number
    raise ValueError(f'Choose a value for {key.replace("_", " ")}.')


def override_from_fields(values, default):
    """Build and validate the override from {key: text}. Returns a dict, or None when all are defaults."""
    override = {}
    for key, label, _ in FIELDS:
        value = parse_field(key, values.get(key, ''), default_label(key, default))
        if value is not None:
            override[key] = value
    if not override:
        return None
    merged = effective(default, override)
    validated_boundary(merged)  # The whole result must be valid, e.g. return_after needs a delay.
    # The host validates saved overrides before merging them with a map.
    if override.get('flag_rule') == 'return_after' and 'flag_return_delay_s' in merged:
        override.setdefault('flag_return_delay_s', merged['flag_return_delay_s'])
    return validated_boundary(override)


def default_label(key, default):
    if default and key in default:
        return f'Map default ({text_for(key, default[key])})'
    return 'Map default'


def _error_line(parent, before):
    """A message under the fields: a variable whose line takes no space while it is empty."""
    from desktop_launcher import ERROR_COLOR, themed_label
    error = tk.StringVar(parent)
    line = themed_label(parent, textvariable=error, color=ERROR_COLOR, wraplength=460)
    error.trace_add('write', lambda *_: line.pack(anchor='w', pady=(10, 0), before=before)
                    if error.get() else line.pack_forget())
    return error


def _actions(parent, reset_text, dialog):
    from desktop_launcher import themed_button
    actions = tk.Frame(parent, bg=parent['bg'])
    actions.pack(fill='x', pady=(14, 0))
    themed_button(actions, reset_text, dialog.reset, False).pack(side='left')
    themed_button(actions, 'Apply', dialog.submit).pack(side='right', padx=(12, 0))
    themed_button(actions, 'Cancel', dialog.window.destroy, False).pack(side='right', padx=(12, 0))
    return actions


# FIX(starter-window-look) #811
# Depends on: desktop_launcher's themed_window, themed_label, themed_button and Mutators styles.
class BoundaryDialog:
    """Dialog with every boundary setting; each can stay on the map default."""

    def __init__(self, parent, default, override, apply):
        from desktop_launcher import MUTED, PANEL, show_over, themed_label, themed_window
        self.default, self.apply = default or {}, apply
        self.window = window = themed_window(parent, 'Boundary settings')
        window.bind('<Escape>', lambda _event: window.destroy())
        themed_label(window, 'Boundary settings', 18, bold=True).pack(anchor='w')
        themed_label(window, f"Map default: {summary(default)}", color=MUTED, wraplength=460).pack(anchor='w', pady=(2, 10))
        body = tk.Frame(window, bg=PANEL, padx=14, pady=12)
        body.pack(fill='both', expand=True)
        self.fields = {}
        for row, (key, label, choices) in enumerate(FIELDS):
            themed_label(body, label).grid(row=row, column=0, sticky='w', padx=(0, 14), pady=2)
            values = (default_label(key, self.default), *(text for _, text in choices))
            box = ttk.Combobox(body, values=values, width=30, state='normal' if key in NUMBERS else 'readonly',
                               style='Mutators.TCombobox')
            current = (override or {}).get(key)
            box.set(values[0] if current is None else text_for(key, current))
            box.grid(row=row, column=1, sticky='w', pady=2)
            self.fields[key] = box
        self.error = _error_line(window, _actions(window, 'Reset to map default', self))
        show_over(window, parent)

    def values(self):
        return {key: box.get() for key, box in self.fields.items()}

    def reset(self):
        for key, box in self.fields.items():
            box.set(default_label(key, self.default))

    def submit(self):
        try:
            override = override_from_fields(self.values(), self.default)
        except ValueError as error:
            self.error.set(str(error))
            return
        self.window.destroy()
        self.apply(override)


# Gameplay settings (T3BackEndServer#992). The host lists the settings it applies in their own request, or an older one in
# its capabilities reply; community_transport puts both into ``gameplaySettings``, and the lobby's changes travel in ``gameplay``. Nothing here names a setting, so a new one needs
# no Starter change, and an older host shows none.
# FIX(gameplay-field) T3BackEndServer#992
# Depends on: the host checking every key and value itself.
MAX_ROWS = 256
MAX_SETTINGS = 1024  # rows in the host's list


def _number(value):
    return type(value) in (int, float) and abs(value) <= 1_000_000


def _setting_value(value):
    return type(value) is bool or _number(value) or isinstance(value, str) and 0 < len(value) <= 32


def _setting_text(value, limit=80):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable()


def gameplay_rows(caps, room=None):
    """Valid setting descriptions, limited to the ones offered here when a room is supplied."""
    # FIX(vehicle-empty-timer) T3BackEndServer#1033: the empty-vehicle time is one of these rows.
    # Depends on: the host describing vehicle_empty_seconds in gameplaySettings (its gameplay_settings.py).
    rows = (caps or {}).get('gameplaySettings')
    result = []
    for row in rows[:MAX_SETTINGS] if isinstance(rows, list) else ():
        if (not isinstance(row, dict) or not _setting_text(row.get('key'), 48) or not _setting_text(row.get('label'))
                or not _setting_text(row.get('section')) or not _setting_value(row.get('default'))
                or not isinstance(row.get('choices'), list) or not 1 <= len(row['choices']) <= MAX_ROWS
                or any(not isinstance(choice, list) or len(choice) != 2 or not _setting_value(choice[0])
                       or not _setting_text(choice[1]) for choice in row['choices'])
                or any(known['key'] == row['key'] for known in result)):
            continue
        number = 'low' in row or 'high' in row
        if number and not (_number(row.get('low')) and _number(row.get('high')) and row['low'] <= row['high']
                           and type(row.get('decimals', 0)) is int and 0 <= row.get('decimals', 0) <= 6 and (row.get('unit') is None or _setting_text(row['unit'], 12))):
            continue
        applies = row.get('applies', [])
        if not isinstance(applies, list) or len(applies) > 8 or any(
                not isinstance(rule, list) or len(rule) != 3 or not _setting_text(rule[0]) or not _setting_text(rule[2])
                or not isinstance(rule[1], list) or not all(_setting_value(value) for value in rule[1]) for rule in applies):
            continue
        offered = row.get('offered', [])
        if not isinstance(offered, list) or len(offered) > 8 or any(
                not isinstance(rule, list) or len(rule) != 2 or not _setting_text(rule[0])
                or not isinstance(rule[1], list) or not all(_setting_value(value) for value in rule[1]) for rule in offered):
            continue
        result.append(row)
    return _offered(result, room) if room is not None else result


# FIX(gameplay-offered) #821: a setting that belongs to certain maps shows only there.
# Depends on: the host's 'offered' ([[lobby field, values]]) naming fields of the room it sends.
def _offered(rows, room):
    return [row for row in rows if all(any(_same((room or {}).get(field), item) for item in accepted)
                                       for field, accepted in row.get('offered', []))]


def gameplay_unused(row, room, choices, rows):
    """Why a setting does nothing in this lobby, in the host's words, or None where it counts."""
    for field, accepted, reason in row.get('applies', []):
        if field.startswith('gameplay.'):
            key = field.removeprefix('gameplay.')
            value = choices.get(key, next((other['default'] for other in rows if other['key'] == key), None))
        else:
            value = (room or {}).get(field)
        if not any(_same(value, item) for item in accepted):
            return reason
    return None


def _same(first, second):
    return (_number(first) and _number(second) or type(first) is type(second)) and first == second


def gameplay_text(row, value):
    """A value in the host's own words, e.g. 'Until destroyed' or '15 s'."""
    text = next((text for choice, text in row['choices'] if _same(choice, value)), str(value))
    return f"{text} {row['unit']}" if row.get('unit') and text == str(value) else text


def gameplay_accepts(row, value):
    if 'low' in row:
        decimals = row.get('decimals', 0)
        return (_number(value) and (decimals or type(value) is int) and row['low'] <= value <= row['high']
                and round(value, decimals) == value)
    return any(_same(choice, value) for choice, _ in row['choices'])


def supported_gameplay(choices, rows):
    """Split choices into those this host accepts and the keys it doesn't."""
    known = {row['key']: row for row in rows}
    kept = {key: value for key, value in (choices or {}).items()
            if key in known and gameplay_accepts(known[key], value)}
    return kept, sorted((choices or {}).keys() - kept.keys())


def _short_list(items):
    return items[:4] + [f'and {len(items) - 4} more'] if len(items) > 4 else items


def _station_ammo_row(row):
    return row['key'] == 'inventory_station_ammo' and any(field == 'stationAmmo' for field, _, _ in row.get('applies', ()))


def _station_ammo_off(row, room):
    return _station_ammo_row(row) and (room or {}).get('stationAmmo') is not True


def gameplay_summary(choices, rows, room=None):
    """What the leader changed, e.g. 'Changed: Empty vehicle stays: 15 s', and which settings do nothing here."""
    rows = _offered(rows, room)
    changed = []
    for row in rows:
        if row['key'] in choices:
            value = gameplay_text(row, choices[row['key']])
            if _station_ammo_off(row, room) and choices[row['key']] is True:
                value = f"{gameplay_text(row, False)} (saved {value})"
            changed.append(f"{row['label']}: {value}")
    text = 'Changed: ' + ' · '.join(_short_list(changed)) if changed else 'Every setting is on its default.'
    # Guests see the short summary, so keep the refill explanation in its first four entries.
    unused = [f"{row['label']} ({reason})" for row in sorted(rows, key=_station_ammo_row, reverse=True)
              if (reason := gameplay_unused(row, room, choices, rows))]
    return text + ('\nNot used in this lobby: ' + ' · '.join(_short_list(unused)) if unused else '')


def gameplay_sections(rows, room=None):
    """What waits behind the button, in the host's own names, e.g. 'Settings for: Vehicles'."""
    sections = list(dict.fromkeys(row['section'] for row in _offered(rows, room)))
    more = [f'and {len(sections) - 8} more'] if len(sections) > 8 else []
    return 'Settings for: ' + ', '.join(sections[:8] + more) if sections else ''


def gameplay_default(row):
    return f"Default ({gameplay_text(row, row['default'])})"


def parse_gameplay(row, text):
    """Turn a control's text into a value, or None for the default. Raises ValueError."""
    text = text.strip()
    if not text or text == gameplay_default(row):
        return None
    for value, _ in row['choices']:
        if text == gameplay_text(row, value):
            return value
    if 'low' in row:
        digits = text.removesuffix(row.get('unit') or '').strip()
        if re.fullmatch(r'-?[0-9]{1,7}(\.[0-9]{1,6})?', digits):
            value = float(digits) if '.' in digits else int(digits)
            if gameplay_accepts(row, value):
                return value
        decimals = row.get('decimals', 0)
        kind = f'number with up to {decimals} decimals' if decimals else 'whole number'
        raise ValueError(f"{row['label']}: choose a {kind} from {row['low']} to {row['high']}.")
    raise ValueError(f"Choose a value for {row['label']}.")


class GameplayDialog:
    """Every gameplay setting the host offers, by section; each can stay on its default. The host marks the detailed ones
    as advanced, and they show only when the player asks for them."""

    def __init__(self, parent, rows, choices, apply, room=None):
        from desktop_launcher import ACCENT, BG, NOTE_COLOR, PANEL, TEXT, show_over, themed_label, themed_window
        self.catalog, self.apply = rows, apply
        self.room, self.confirmed = room, choices
        self.reset_all = False
        self.notes = {}  # key -> the line that says a setting does nothing in this lobby
        self.window = window = themed_window(parent, 'Gameplay settings')
        window.bind('<Escape>', lambda _event: window.destroy())
        themed_label(window, 'Gameplay settings', 18, bold=True).pack(anchor='w', pady=(0, 8))
        self.advanced = tk.BooleanVar(window, value=False)
        self.toggle = tk.Checkbutton(window, text='Show advanced settings', variable=self.advanced, command=self.show,
                                     bg=BG, fg=TEXT, selectcolor='#20374a', activebackground=BG, activeforeground=TEXT,
                                     highlightbackground=BG, highlightcolor=ACCENT, font=('Segoe UI', 10))
        self.view = view = tk.Frame(window, bg=PANEL, padx=14, pady=12)
        view.pack(fill='both', expand=True)
        self.canvas = canvas = tk.Canvas(view, bg=PANEL, highlightthickness=0, borderwidth=0)
        self.scroll = ttk.Scrollbar(view, orient='vertical', command=canvas.yview, style='Mutators.Vertical.TScrollbar')
        canvas.configure(yscrollcommand=self.scroll.set)
        canvas.pack(side='left', fill='both', expand=True)
        self.body = body = tk.Frame(canvas, bg=PANEL)
        canvas.create_window(0, 0, window=body, anchor='nw')
        window.bind('<MouseWheel>', self.wheel)
        self.headings, self.labels, self.boxes = {}, {}, {}
        line = 0
        for section in dict.fromkeys(row['section'] for row in rows):
            heading = themed_label(body, section, 13, bold=True, color=ACCENT)
            heading.grid(row=line, column=0, columnspan=2, sticky='w', pady=(12 if line else 0, 4))
            self.headings[section] = heading
            line += 1
            for row in (row for row in rows if row['section'] == section):
                label = themed_label(body, row['label'])
                label.grid(row=line, column=0, sticky='w', padx=(0, 14), pady=2)
                values = (gameplay_default(row), *(gameplay_text(row, value) for value, _ in row['choices']))
                box = ttk.Combobox(body, values=values, width=30, state='normal' if 'low' in row else 'readonly',
                                   style='Mutators.TCombobox')
                box.set(gameplay_text(row, choices[row['key']]) if row['key'] in choices else values[0])
                box.grid(row=line, column=1, sticky='w', pady=2)
                box.bind('<MouseWheel>', self.wheel_over_field)
                self.labels[row['key']], self.boxes[row['key']] = label, box
                line += 1
                if row.get('applies'):
                    note = themed_label(body, size=9, color=NOTE_COLOR, wraplength=460)
                    note.grid(row=line, column=0, columnspan=2, sticky='w', pady=(0, 2))
                    self.notes[row['key']] = note
                    line += 1
                for event in ('<<ComboboxSelected>>', '<FocusOut>'):
                    box.bind(event, lambda _event: self.show())
        self.error = _error_line(window, _actions(window, 'Reset to defaults', self))
        # A changed advanced setting is never hidden from the leader.
        self.advanced.set(any(row.get('advanced') is True and row['key'] in choices for row in _offered(rows, room)))
        self.show()
        show_over(window, parent)

    # FIX(gameplay-offered) #821
    # Depends on: Desktop passing each confirmed room and its supported choices while the leader is editing.
    def refresh(self, room, choices):
        old, self.room = self.room or {}, room
        if choices == self.confirmed and all(
                _same(old.get(rule[0]), room.get(rule[0]))
                for row in self.catalog for kind in ('offered', 'applies') for rule in row.get(kind, ())):
            return
        # Update untouched fields only. An unfinished number may not parse yet.
        for row in self.catalog:
            key = row['key']
            if self.reset_all or _same(self.confirmed.get(key), choices.get(key)):
                continue
            before = gameplay_text(row, self.confirmed[key]) if key in self.confirmed else gameplay_default(row)
            after = gameplay_text(row, choices[key]) if key in choices else gameplay_default(row)
            if self.boxes[key].get() == before:
                self.boxes[key].set(after)
        if any(row.get('advanced') is True and row['key'] in choices and row['key'] not in self.fields
               for row in _offered(self.catalog, room)):
            self.advanced.set(True)
        self.confirmed = choices
        self.show()

    def show(self):
        self.rows = _offered(self.catalog, self.room)
        self.fields = {row['key']: self.boxes[row['key']] for row in self.rows}
        if any(row.get('advanced') is True for row in self.rows):
            self.toggle.pack(before=self.view, anchor='w', pady=(0, 6))
        else:
            self.toggle.pack_forget()
        visible = [row for row in self.rows if self.advanced.get() or row.get('advanced') is not True]
        keys = {row['key'] for row in visible}
        sections = {row['section'] for row in visible}
        for section, heading in self.headings.items():
            heading.grid() if section in sections else heading.grid_remove()
        for key, box in self.boxes.items():
            for widget in (self.labels[key], box):
                widget.grid() if key in keys else widget.grid_remove()
            if key not in keys and key in self.notes:
                self.notes[key].grid_remove()
        choices = self.values(strict=False)
        for row in self.rows:
            if row['key'] in self.notes:
                note, reason = self.notes[row['key']], gameplay_unused(row, self.room, choices, self.rows)
                # FIX(station-class-rounds-grey) #1116: keep the saved value while a rounds mode forbids swaps.
                # Depends on: the paired host's stationClassChange condition. Older hosts do not send that condition.
                if any(rule[0] == 'stationClassChange' for rule in row['applies']):
                    disabled = (self.room or {}).get('stationClassChange') is not True
                    self.fields[row['key']].state(['disabled' if disabled else '!disabled'])
                # FIX(station-ammo-choice) #1162: show Off until the lobby supports the saved choice.
                # Depends on: the host including the stationAmmo condition on this setting.
                if _station_ammo_row(row):
                    key = row['key']
                    box = self.fields[key]
                    if _station_ammo_off(row, self.room):
                        box.set(gameplay_text(row, False))
                        box.state(['disabled'])
                    elif box.instate(['disabled']):
                        saved = {} if self.reset_all else self.confirmed
                        box.set(gameplay_text(row, saved[key]) if key in saved else gameplay_default(row))
                        box.state(['!disabled'])
                note.configure(text=f'Not used in this lobby: {reason}.' if reason else '')
                hidden = row.get('advanced') is True and not self.advanced.get()
                note.grid() if reason and not hidden else note.grid_remove()
        self.body.update_idletasks()
        width, height = self.body.winfo_reqwidth(), self.body.winfo_reqheight()
        limit = max(200, self.window.winfo_screenheight() - 320)
        self.canvas.configure(width=width, height=min(height, limit), scrollregion=(0, 0, width, height))
        if height > limit:
            self.scroll.pack(side='right', fill='y')
        else:
            self.scroll.pack_forget()
            self.canvas.yview_moveto(0)

    def wheel(self, event):
        if self.scroll.winfo_manager():
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, 'units')

    def wheel_over_field(self, event):
        self.wheel(event)
        return 'break'  # Scrolling the list must not change a value.

    def reset(self):
        for row in self.catalog:
            self.boxes[row['key']].set(gameplay_default(row))
        self.reset_all = True
        self.show()

    def values(self, *, strict=True):
        """The changes in the fields. Text that is no valid value raises ValueError, or is skipped when not strict."""
        result = {}
        for row in self.rows:
            # Ignore a late selection from a list opened before the room lost refill support.
            if _station_ammo_off(row, self.room):
                key = row['key']
                if not self.reset_all and key in self.confirmed:
                    result[key] = self.confirmed[key]
                continue
            try:
                value = parse_gameplay(row, self.fields[row['key']].get())
            except ValueError:
                if strict:
                    raise
                continue
            if value is not None:
                result[row['key']] = value
        return result

    def submit(self):
        try:
            values = self.values()
        except ValueError as error:
            self.error.set(str(error))
            return
        kept = {} if self.reset_all else {key: value for key, value in self.confirmed.items() if key not in self.fields}
        if self.apply({**kept, **values}) is False:
            self.error.set('Wait for the lobby to finish updating, then try again.')
            return
        self.window.destroy()


# FIX(team-names-everywhere) #1133: 'Phoenix team side' below. Depends on: blueSide being the side of Phoenix.

# What a player chose for their lobbies (#826). Every choice is kept until the player changes it, whatever this server, map or
# mode takes, and is put back wherever it works. A window names only a choice the server refused, didn't confirm or doesn't have.
# FIX(lobby-choices-kept) #826
# Depends on: desktop_launcher.lobby_values naming every setting a room takes, and every lobby control sending its change
# through Desktop.call_action, which saves it.
CHOICE_LABELS = {
    'flagIndicators': 'Flag indicators', 'botCount': 'Bots', 'retailCapturePoint': 'Outposts', 'fallDamage': 'Fall damage',
    'weather': 'Weather', 'boundary': 'Boundary', 'matchLimits': 'Score and time limit',
    'teamBalanceLimit': 'Max team size difference', 'waitForAllPlayers': 'Wait for all players to load',
    'speedCaps': 'Speed caps', 'stationVehicles': 'Vehicle stations', 'allowSpectators': 'Allow spectators',
    'blueSide': 'Phoenix team side'}
# FIX(lobby-notice-real-problems) #1034: a map or mode without one of these is no news to the player.
# Depends on: lobby_values omitting a switch the map or mode doesn't have, including ones that normally default to On.
MAP_SWITCHES = ('flagIndicators', 'retailCapturePoint', 'stationVehicles')
# For the remaining settings, a missing choice equal to its default changes nothing.
CHOICE_DEFAULTS = {
    **DEFAULT_LOBBY_RULES, 'weather': None, 'boundary': None, 'matchLimits': DEFAULT_MATCH_LIMITS, 'teamBalanceLimit': 1,
    'waitForAllPlayers': False, 'speedCaps': DEFAULT_SPEED_CAPS, 'stationVehicles': True, 'allowSpectators': True, 'blueSide': 'A'}
GAMEPLAY = 'gameplay.'
same_choice = _same
NOT_CONFIRMED = 'The connection was lost, so the server did not confirm it.'
KEPT_ANOTHER = 'The server kept another value.'


def saved_choices(saved, access, limits, all_limits):
    """The saved files as {name: value}. ``limits`` is the key of this mode's limits among ``all_limits``."""
    chosen = {}
    if type(saved.get('version')) is int and saved['version'] == 1:
        for group, prefix in (('rules', ''), ('gameplay', GAMEPLAY)):
            if isinstance(saved.get(group), dict):
                chosen.update((prefix + key, value) for key, value in saved[group].items())
        chosen.update((key, value) for key, value in saved.items()
                      if key not in ('version', 'rules', 'gameplay', *all_limits))
        if saved.get(limits) is not None:
            chosen['matchLimits'] = saved[limits]
    if 'allowSpectators' in access:
        chosen['allowSpectators'] = access['allowSpectators']
    return chosen


def _choice_row(name, rows):
    return next((row for row in rows if GAMEPLAY + row['key'] == name), None)


def choice_label(name, rows=()):
    row = _choice_row(name, rows)
    return row['label'] if row else CHOICE_LABELS.get(name) or name.removeprefix(GAMEPLAY).replace('_', ' ')[:60]


def choice_text(name, value, rows=()):
    """A value as the lobby shows it."""
    row = _choice_row(name, rows)
    if row is not None:
        return gameplay_text(row, value)
    if type(value) is bool:
        return 'On' if value else 'Off'
    if name == 'boundary' and (value is None or isinstance(value, dict)):
        return summary(value) if value else 'Map default'
    if name == 'matchLimits' and isinstance(value, dict):
        score, minutes = value.get('scoreLimit'), value.get('matchMinutes')
        return (f"Score: {'Map default' if score is None else 'Unlimited' if score == 0 else score}, "
                f"time: {'Map default' if minutes is None else f'{minutes} min'}")
    if name == 'speedCaps' and isinstance(value, dict):
        return ', '.join(f"{armor.title()} {speed_cap_text(speed)}{' km/h' if 0 < speed < MAX_SPEED_KMH else ''}"
                         for armor, speed in value.items())
    if name == 'botCount' and value == 0:
        return 'Off'
    if name == 'blueSide':
        return f'Side {value}'
    return 'Map default' if value is None else str(value)[:60]


def _choice_preset(choices, gameplay=None):
    """The rule set that sends these choices. The host replaces all gameplay changes at once, so the others go along."""
    preset = {'version': 1}
    for name, value in choices.items():
        if name in DEFAULT_LOBBY_RULES:
            preset.setdefault('rules', {})[name] = value
        elif name.startswith(GAMEPLAY):
            preset.setdefault('gameplay', dict(gameplay or {}))[name.removeprefix(GAMEPLAY)] = value
        else:
            preset[name] = value
    return preset


def _choice_fits(name, value, rows):
    row = _choice_row(name, rows)
    if row is not None:
        return gameplay_accepts(row, value)
    if name in ('stationVehicles', 'allowSpectators'):
        return type(value) is bool
    if name == 'blueSide':
        return value in ('A', 'B')
    try:
        validated_match_rule_preset(_choice_preset({name: value}))
    except ValueError:
        return False
    return True


# FIX(lobby-notice-real-problems) #1034: only a choice this server can't take gets a reason. One that the map or mode has no use
# for stays saved and is left out of both answers.
# Depends on: ``current`` (desktop_launcher.lobby_values) leaving out what the map or mode doesn't have, and ``rows`` being the
# server's full list, so a row that is missing there is missing on the server.
def plan_choices(chosen, current, rows, *, flags=True, rules=True):
    """Split the choices for a room whose settings are ``current`` into ({name: value} to send, {name: why the server can't}).

    ``flags``: the mode is played with flags. ``rules``: the server takes lobby rules at all."""
    todo, unused = {}, {}
    for name, value in chosen.items():
        if name in current:
            if not _choice_fits(name, value, rows):
                unused[name] = 'This server does not take this value any more.'
            elif not _same(value, current[name]):
                todo[name] = value
        elif name in MAP_SWITCHES:
            if value is not False and not rules and name != 'stationVehicles':  # An unavailable feature is already off.
                unused[name] = 'This server does not have this setting.'
        elif name in CHOICE_DEFAULTS and _same(value, CHOICE_DEFAULTS[name]):
            continue
        elif name.startswith(GAMEPLAY):
            if _choice_row(name, rows) is None:
                unused[name] = 'This server does not have this setting.'
        elif name not in CHOICE_LABELS:
            unused[name] = 'This Starter does not have this setting.'
        elif name == 'boundary':
            if flags:
                unused[name] = 'This server does not take boundary changes.'
        elif name != 'weather':
            unused[name] = 'This server does not have this setting.'
    return todo, unused


def send_choices(act, room, todo):
    """Send the choices and return (the last confirmed room, {name: why the server refused it}).

    They go together. When the server refuses, each half goes on its own, so one refusal costs one setting."""
    refused, lost = {}, False

    def send(names, operation, **data):
        nonlocal room, lost
        if lost:
            refused.update(dict.fromkeys(names, NOT_CONFIRMED))
            return
        try:
            room = act(operation, **data)
        except CommunityConnectionError:
            lost = True
            refused.update(dict.fromkeys(names, NOT_CONFIRMED))
        except CommunityError as error:
            if error.code in ('lobby_missing', 'session_invalid'):
                raise
            if len(names) == 1:
                refused[names[0]] = str(error)
                return
            middle = len(names) // 2
            together(names[:middle])
            together(names[middle:])

    def together(names):
        send(names, 'rules', preset=_choice_preset({name: todo[name] for name in names}, room.get('gameplay')))

    alone = [name for name in todo if name in ('stationVehicles', 'blueSide', 'allowSpectators')]
    if grouped := [name for name in todo if name not in alone]:
        together(grouped)
    for name in alone:
        if name == 'allowSpectators':
            send([name], 'spectators', allow=todo[name])
        else:
            send([name], 'rules', **{name: todo[name]})
    return room, refused


class ChoicesNotice:
    """The window that names each choice that isn't in use: the setting, the old value, the new value and why."""

    def __init__(self, parent, entries):
        from desktop_launcher import ACCENT, MUTED, PANEL, show_over, themed_button, themed_label, themed_window
        self.entries = entries
        self.window = window = themed_window(parent, 'Lobby settings changed')
        themed_label(window, 'Some of your lobby settings are not in use', 16, bold=True).pack(anchor='w')
        themed_label(window, 'Your choices stay saved and come back where they can be used.', color=MUTED).pack(
            anchor='w', pady=(4, 12))
        view = tk.Frame(window, bg=PANEL, padx=14, pady=12)
        view.pack(fill='both', expand=True)
        canvas = tk.Canvas(view, bg=PANEL, highlightthickness=0, borderwidth=0)
        scroll = ttk.Scrollbar(view, orient='vertical', command=canvas.yview, style='Mutators.Vertical.TScrollbar')
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side='left', fill='both', expand=True)
        body = tk.Frame(canvas, bg=PANEL)
        canvas.create_window(0, 0, window=body, anchor='nw')
        for column, title in enumerate(('Setting', 'You chose', 'Now', 'Why')):
            themed_label(body, title, bold=True, color=ACCENT).grid(row=0, column=column, sticky='w', padx=(0, 18), pady=(0, 6))
        for line, entry in enumerate(entries, 1):
            for column, text in enumerate(entry):
                themed_label(body, text, wraplength=(170, 170, 170, 260)[column]).grid(
                    row=line, column=column, sticky='nw', padx=(0, 18), pady=3)
        body.update_idletasks()
        width, height = body.winfo_reqwidth(), body.winfo_reqheight()
        limit = max(200, window.winfo_screenheight() - 360)
        canvas.configure(width=width, height=min(height, limit), scrollregion=(0, 0, width, height))
        if height > limit:
            scroll.pack(side='right', fill='y')
            window.bind('<MouseWheel>', lambda event: canvas.yview_scroll(-1 if event.delta > 0 else 1, 'units'))
        themed_button(window, 'OK', window.destroy).pack(anchor='e', pady=(14, 0))
        window.bind('<Escape>', lambda _event: window.destroy())
        show_over(window, parent)
