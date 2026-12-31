"""Map sounds: lua/<id>/sounds.json beside a map's map.json (T3BackEndServer#657, Tribes3MapTool#556).

Where a converted map's sounds are placed and how each one plays, as the source game set them: placed emitters
(or sounds heard everywhere), reverb and interior zones, the triggers that start, stop or toggle emitters, and the
cues an effect plays at a point it chooses during play (thunder, lightning hits). The file holds data only, never
audio. Every sound is named by its source id (a cue or wave object path, or a Tribes 2 audio path), which the
map's game pack resolves to its own asset (docs/SOUND_PACKS.md), so a pack can be rebuilt without re-exporting
maps. docs/MAP_SOUNDS.md describes every field.

Compatibility:

* The file is optional. A map without it is valid, and ``load_optional`` returns None for it.
* Hosts serve ``lua/<id>/*.json`` as owned map files and play nothing. A Starter that does not know the file never
  opens it, so maps with the file stay playable on every released host and Starter.
* An unknown field leaves out only its row (#1300): a row of ``emitters``, ``zones``, ``triggers``, ``cues`` or
  ``not_carried`` with a key this contract does not know, in the row or in any block inside it, is skipped and the
  rest of the file plays. A trigger naming a skipped emitter is skipped too, and unknown top-level keys are ignored.
  Finite numbers outside their bounds also skip their row (#1467). A malformed row, and a ``format`` other than 1, still refuses the whole file. ``strict=True`` (the Map Tool
  and the tests) refuses unknown fields as well, so a writer's typo is never skipped quietly.
* Test releases from test-v2026.12.25.006 up to the one carrying #1300 refuse the whole file on any unknown field, so
  the Map Tool writes a new field only once a release that reads it is on the test servers.

Shared by the host and the client (shared-contracts.json); the Map Tool writes the file to these rules.
"""
import json
import math
import re
from contextvars import ContextVar
from pathlib import Path

FORMAT = 1
FILE_NAME = 'sounds.json'
MAX_BYTES = 4 * 1024 * 1024
MAX_EMITTERS = 8192
MAX_ZONES = 512
MAX_TRIGGERS = 4096
MAX_CUES = 1024
MAX_NOT_CARRIED = 8192
MAX_CHOICES = 32
MAX_VOLUME = 64  # TA ship engines use a multiplier of 20 before attenuation.
MAX_PIECES = 64
MAX_POINTS = 256
MAX_PLANES = 2 * MAX_POINTS - 4  # the most faces a convex hull of MAX_POINTS points can have
MAX_TARGETS = 512
MAX_CM = 1e8  # 1,000 km: far beyond any map, but finite
SETS = {'T1': 'tribes1', 'T2': 'tribes2', 'TV': 'vengeance', 'TA': 'ascend', 'T3': 'tribes3', 'CW': 'custom'}
DISTANCE_MODELS = ('linear', 'logarithmic', 'inverse', 'log_reverse', 'natural_sound')
PLAY_MODES = ('continuous', 'repeat', 'once', 'event')
STARTS = ('on', 'off')
ACTIONS = ('play', 'stop', 'toggle', 'one_shot')
ZONE_KINDS = ('reverb', 'sound')
INTERIOR = ('exterior_volume', 'exterior_time_s', 'exterior_lpf', 'exterior_lpf_time_s',
            'interior_volume', 'interior_time_s', 'interior_lpf', 'interior_lpf_time_s')
SOURCE_ID = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.:/ -]{0,255}')
CLIP = re.compile(r'[a-z0-9_ .-]+(?:/[a-z0-9_ .-]+)*\.wav')
PRESET = re.compile(r'[A-Za-z0-9_]{1,40}')
TEXT = re.compile(r'[^\x00-\x1f\x7f]{1,240}')

TOP = {'format', 'set', 'source_game', 'emitters', 'zones', 'triggers', 'not_carried'}
TOP_OPTIONAL = {'cues'}
EMITTER_REQUIRED = {'id', 'position_cm', 'sound', 'volume', 'pitch', 'distance', 'play', 'start'}
EMITTER_OPTIONAL = {'kind', 'level', 'rotation', 'sound_class', 'high_frequency_gain', 'fade', 'attached_to',
                    'relative_cm', 'relative_rotation', 'cone', 'outside_only', 'with_weather', 'in_level'}
PLACED_ONLY = ('rotation', 'attached_to', 'relative_cm', 'relative_rotation', 'cone')
DISTANCE_KEYS = {'attenuate', 'spatial', 'model', 'inner_cm', 'outer_cm', 'lpf'}
ZONE_KEYS = {'id', 'kind', 'enabled', 'priority', 'hull'}
ZONE_OPTIONAL = {'interior', 'reverb', 'sound'}
ZONE_SOUND_KEYS = {'sound', 'volume', 'pitch', 'fade_s'}
SOUND_KINDS = ('event', 'choices', 'clip')
ROW_LISTS = ('emitters', 'zones', 'triggers', 'cues', 'not_carried')
CUE_REQUIRED = {'id', 'sound', 'volume', 'pitch', 'distance'}
CUE_OPTIONAL = {'delay'}


class MapSoundsError(ValueError):
    pass


class MapSoundsUnknownField(MapSoundsError):
    """A row names a key this contract does not know: a reader skips that row, a strict check refuses the file."""


# A skipped row is named in the log by keys the file wrote, so they are cleaned and cut: letters, digits, '_', '.'
# and '-' only, 40 characters at most, 3 keys per row, and 8 rows per log line (#1300).
UNKNOWN_KEY_CHARS = 40
UNKNOWN_KEYS_PER_ROW = 3
SKIPPED_IN_LOG = 8
CLEAN_KEY = re.compile(r'[^A-Za-z0-9_.-]')


def key_names(names):
    """The unknown keys of one row as a short, log-safe text."""
    cleaned = sorted(CLEAN_KEY.sub('?', str(name))[:UNKNOWN_KEY_CHARS] or '?' for name in names)
    shown = ', '.join(cleaned[:UNKNOWN_KEYS_PER_ROW])
    return shown + (f' (+{len(cleaned) - UNKNOWN_KEYS_PER_ROW} more)' if len(cleaned) > UNKNOWN_KEYS_PER_ROW else '')


def skipped_summary(skipped):
    """One log-safe line for a map's skipped rows: the first SKIPPED_IN_LOG notes and how many more."""
    shown = '; '.join(skipped[:SKIPPED_IN_LOG])
    return shown + (f'; +{len(skipped) - SKIPPED_IN_LOG} more' if len(skipped) > SKIPPED_IN_LOG else '')


def fail(where, what):
    raise MapSoundsError(f'{where}: {what}')


# FIX(map-sounds-number-bounds) T3BackEndServer#1467 / T3FrontEndClient#1023
# Depends on: rows() isolating each check, including concurrent map loads, and propagating skipped emitter ids.
# Defer a range failure until the complete row passes its shape and type checks. Standalone checks stay strict.
_row_bounds = ContextVar('map_sound_row_bounds', default=None)


def number(value, low, high):
    if type(value) not in (int, float):
        return False
    if low <= value <= high:
        return True
    bounds = _row_bounds.get()
    if bounds is None:
        return False
    try:
        if not math.isfinite(value):
            return False
    except OverflowError:  # A huge integer cannot be represented by the playback engine.
        return False
    if not bounds:
        bounds.append(f'number outside {low} to {high}')
    return True


def vector(value, low=-MAX_CM, high=MAX_CM):
    return isinstance(value, list) and len(value) == 3 and all(number(part, low, high) for part in value)


def span(value, low, high):
    return isinstance(value, list) and len(value) == 2 and all(number(part, low, high) for part in value) \
        and value[0] <= value[1]


def text(value, pattern=TEXT):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def source_id(value):
    """A source id: a pack lookup key, never a path. No '..' and no leading or trailing space."""
    return text(value, SOURCE_ID) and '..' not in value and value == value.strip()


def keys(where, value, required, optional=frozenset()):
    if not isinstance(value, dict):
        fail(where, 'must be an object')
    missing, unknown = required - value.keys(), value.keys() - required - optional
    if unknown:  # first, so a newer row that also drops a field is skipped rather than refusing the file
        raise MapSoundsUnknownField(f'{where}: unknown ' + key_names(unknown))
    if missing:
        fail(where, 'missing ' + ', '.join(sorted(missing)))


def check_sound(where, sound):
    if isinstance(sound, dict) and sound.keys() - set(SOUND_KINDS):
        raise MapSoundsUnknownField(f'{where}: unknown sound ' + key_names(sound.keys() - set(SOUND_KINDS)))
    if not isinstance(sound, dict) or len(sound) != 1:
        fail(where, 'sound names exactly one of event, choices or clip')
    (kind, value), = sound.items()
    if kind == 'event':
        if not source_id(value):
            fail(where, 'invalid event id')
    elif kind == 'clip':
        if not text(value, CLIP) or '..' in value.split('/'):
            fail(where, 'invalid clip path')
    elif kind == 'choices':
        if not isinstance(value, list) or not 1 <= len(value) <= MAX_CHOICES:
            fail(where, f'choices needs 1 to {MAX_CHOICES} entries')
        for choice in value:
            # A choice is a TA wave (source id) or a Tribes 2 clip (lowercase path), never both.
            keys(where + ' choice', choice, {'weight', 'volume', 'pitch'}, {'wave', 'clip'})
            if ('wave' in choice) == ('clip' in choice):
                fail(where, 'a choice names exactly one of wave or clip')
            named = source_id(choice['wave']) if 'wave' in choice else (
                text(choice['clip'], CLIP) and '..' not in choice['clip'].split('/'))
            if (not named or not number(choice['weight'], 0, 1e6)
                    or not number(choice['volume'], 0, MAX_VOLUME) or not number(choice['pitch'], 0.01, 16)):
                fail(where, 'invalid choice')
        if len({'wave' in choice for choice in value}) != 1:
            fail(where, 'the choices of one sound are all waves or all clips')
        if not any(choice['weight'] > 0 for choice in value):
            fail(where, 'choices needs a positive weight')
    else:
        fail(where, 'sound names exactly one of event, choices or clip')


def check_distance(where, distance, event, everywhere=False):
    if distance is None:
        if not event and not everywhere:
            fail(where, 'only an event sound or a sound heard everywhere may leave distance null')
        return  # the event's own attenuation decides, or the sound has no position
    keys(where + ' distance', distance, DISTANCE_KEYS, {'db_at_max'})
    if (type(distance['attenuate']) is not bool or type(distance['spatial']) is not bool
            or distance['model'] not in DISTANCE_MODELS
            or not number(distance['inner_cm'], 0, MAX_CM) or not number(distance['outer_cm'], 0, MAX_CM)
            or distance['inner_cm'] > distance['outer_cm']
            or 'db_at_max' in distance and not number(distance['db_at_max'], -200, 0)):
        fail(where, 'invalid distance')
    lpf = distance['lpf']
    if lpf is not None:
        keys(where + ' lpf', lpf, {'inner_cm', 'outer_cm'})
        if not number(lpf['inner_cm'], 0, MAX_CM) or not number(lpf['outer_cm'], 0, MAX_CM) \
                or lpf['inner_cm'] > lpf['outer_cm']:
            fail(where, 'invalid lpf')


def check_play(where, play, event):
    if not isinstance(play, dict) or play.get('mode') not in PLAY_MODES:
        fail(where, 'invalid play mode')
    if play['mode'] == 'event' and not event:
        fail(where, 'only an event sound may use play mode event')
    if play['mode'] == 'repeat':
        keys(where + ' play', play, {'mode', 'count', 'gap_s'})
        if type(play['count']) is not int or not number(play['count'], -1, 10000) or play['count'] == 0 \
                or not span(play['gap_s'], 0, 3600):
            fail(where, 'invalid repeat')
    else:
        keys(where + ' play', play, {'mode'})


def check_emitter(row, index):
    where = f'emitters[{index}]'
    keys(where, row, EMITTER_REQUIRED, EMITTER_OPTIONAL)
    # A sound heard everywhere (Tribes 2 rain) has no position and no distance: it plays unspatialized.
    everywhere = row['position_cm'] is None
    if not source_id(row['id']) or not (everywhere or vector(row['position_cm'])):
        fail(where, 'invalid id or position_cm')
    if everywhere and (row['distance'] is not None or any(name in row for name in PLACED_ONLY)):
        fail(where, 'a sound heard everywhere has no distance, rotation, mover or cone')
    check_sound(where, row['sound'])
    if not span(row['volume'], 0, MAX_VOLUME) or not span(row['pitch'], 0.01, 16):
        fail(where, 'invalid volume or pitch range')
    event = isinstance(row['sound'], dict) and 'event' in row['sound']
    check_distance(where, row['distance'], event, everywhere)
    check_play(where, row['play'], event)
    if row['start'] not in STARTS:
        fail(where, 'invalid start')
    for name in ('rotation', 'relative_rotation'):
        if name in row and not vector(row[name], -360000, 360000):
            fail(where, 'invalid ' + name)
    if 'relative_cm' in row and not vector(row['relative_cm']):
        fail(where, 'invalid relative_cm')
    if ('relative_cm' in row or 'relative_rotation' in row) and 'attached_to' not in row:
        fail(where, 'a relative placement needs attached_to')
    for name in ('kind', 'level', 'sound_class', 'attached_to'):
        if name in row and not source_id(row[name]):
            fail(where, 'invalid ' + name)
    if 'high_frequency_gain' in row and not number(row['high_frequency_gain'], 0, 16):
        fail(where, 'invalid high_frequency_gain')
    for name in ('outside_only', 'with_weather'):
        if name in row and type(row[name]) is not bool:
            fail(where, 'invalid ' + name)
    # Placed in the level by the export as well (Tribes 2's mission emitters): a Starter skips the row, so no sound
    # plays twice. Only ``true``; a row the Starter plays leaves the field out.
    # FIX(map-sounds-extension-rules) #657 A row the export also places as a level actor says in_level: true, and a
    # sound heard everywhere never does, so playback skips placed rows and nothing plays twice.
    # Depends on: the Map Tool setting in_level only from the actors it placed (Tribes3MapTool#549).
    if 'in_level' in row and row['in_level'] is not True:
        fail(where, 'invalid in_level')
    if 'in_level' in row and row['position_cm'] is None:
        fail(where, 'a sound heard everywhere is never placed in the level')  # rain comes from the weather
    if 'fade' in row:
        keys(where + ' fade', row['fade'], {'in_s', 'in_volume', 'out_s', 'out_volume'})
        if not all(number(row['fade'][name], 0, 600) for name in ('in_s', 'out_s')) \
                or not all(number(row['fade'][name], 0, 16) for name in ('in_volume', 'out_volume')):
            fail(where, 'invalid fade')
    if 'cone' in row:
        cone = row['cone']
        keys(where + ' cone', cone, {'inside_degrees', 'outside_degrees', 'outside_volume', 'direction'})
        if (not number(cone['inside_degrees'], 0, 360) or not number(cone['outside_degrees'], 0, 360)
                or cone['inside_degrees'] > cone['outside_degrees'] or not number(cone['outside_volume'], 0, 1)
                or not vector(cone['direction'], -1.0001, 1.0001)):
            fail(where, 'invalid cone')


def check_zone(row, index):
    where = f'zones[{index}]'
    keys(where, row, ZONE_KEYS, ZONE_OPTIONAL)
    if not source_id(row['id']) or row['kind'] not in ZONE_KINDS or type(row['enabled']) is not bool \
            or not number(row['priority'], -1e6, 1e6):
        fail(where, 'invalid id, kind, enabled or priority')
    keys(where + ' hull', row['hull'], {'pieces'}, {'planes'})
    pieces = row['hull']['pieces']
    if not isinstance(pieces, list) or not 1 <= len(pieces) <= MAX_PIECES or any(
            not isinstance(piece, list) or not 4 <= len(piece) <= MAX_POINTS or not all(map(vector, piece))
            for piece in pieces):
        fail(where, f'hull needs 1 to {MAX_PIECES} pieces of 4 to {MAX_POINTS} points')
    if 'planes' in row['hull']:
        # Each piece's outward planes [nx, ny, nz, d] (n.p <= d inside): the inside test the game runs.
        planes = row['hull']['planes']
        if not isinstance(planes, list) or len(planes) != len(pieces) or any(
                not isinstance(piece, list) or not 4 <= len(piece) <= MAX_PLANES or not all(map(plane, piece))
                for piece in planes):
            fail(where, f'hull planes need one list of 4 to {MAX_PLANES} unit planes per piece')
        # The planes are the piece's own: every corner is inside them, within 1 cm, or the zone could never match.
        for piece, faces in zip(pieces, planes):
            if any(nx * x + ny * y + nz * z > d + 1 for x, y, z in piece for nx, ny, nz, d in faces):
                fail(where, 'hull planes leave out a corner of their piece')
    # FIX(map-sounds-zone-sound) #1300 A zone may carry a looping sound heard only inside its hull; a sound zone
    # needs no reverb, a reverb zone may add a sound.
    # Depends on: playback testing the hull's planes for the camera (T3FrontEndClient#901), as for reverb.
    if 'reverb' in row:
        reverb = row['reverb']
        keys(where + ' reverb', reverb, {'apply', 'preset', 'volume', 'fade_s'})
        if type(reverb['apply']) is not bool or not text(reverb['preset'], PRESET) \
                or not number(reverb['volume'], 0, 16) or not number(reverb['fade_s'], 0, 600):
            fail(where, 'invalid reverb')
    elif row['kind'] == 'reverb':
        fail(where, 'a reverb zone needs reverb')
    if 'sound' in row:
        sound = row['sound']
        keys(where + ' sound', sound, ZONE_SOUND_KEYS)
        check_sound(where + ' sound', sound['sound'])
        if not span(sound['volume'], 0, MAX_VOLUME) or not span(sound['pitch'], 0.01, 16) \
                or not number(sound['fade_s'], 0, 600):
            fail(where, 'invalid zone sound')
    elif row['kind'] == 'sound':
        fail(where, 'a sound zone needs sound')
    if 'interior' in row:
        keys(where + ' interior', row['interior'], set(INTERIOR))
        if not all(number(row['interior'][name], 0, 600) for name in INTERIOR):
            fail(where, 'invalid interior')


def plane(value):
    return (isinstance(value, list) and len(value) == 4 and all(number(part, -1.0001, 1.0001) for part in value[:3])
            and number(value[3], -MAX_CM, MAX_CM)
            and abs(math.sqrt(value[0] ** 2 + value[1] ** 2 + value[2] ** 2) - 1) <= 1e-3)


def check_cue(row, index):
    """A sound an effect plays at a point it chooses during play (Tribes 2 thunder and lightning hits)."""
    where = f'cues[{index}]'
    keys(where, row, CUE_REQUIRED, CUE_OPTIONAL)
    if not source_id(row['id']):
        fail(where, 'invalid id')
    check_sound(where, row['sound'])
    if not span(row['volume'], 0, MAX_VOLUME) or not span(row['pitch'], 0.01, 16):
        fail(where, 'invalid volume or pitch range')
    check_distance(where, row['distance'], True)  # null: unspatialized at the chosen point
    if 'delay' in row:
        keys(where + ' delay', row['delay'], {'speed_m_s', 'horizontal'})
        if not number(row['delay']['speed_m_s'], 1, 1e6) or type(row['delay']['horizontal']) is not bool:
            fail(where, 'invalid delay')


def check_trigger(row, index, emitters, skipped=frozenset()):
    where = f'triggers[{index}]'
    keys(where, row, {'id', 'on', 'action', 'targets'})
    if not source_id(row['id']) or row['action'] not in ACTIONS:
        fail(where, 'invalid id or action')
    on = row['on']
    event = on.get('event') if isinstance(on, dict) else None
    if event == 'level_loaded':
        keys(where + ' on', on, {'event'})
    elif event == 'generator':
        keys(where + ' on', on, {'event', 'generator', 'state'})
        if not source_id(on['generator']) or on['state'] not in STARTS:
            fail(where, 'invalid generator event')
    elif event == 'sequence':
        keys(where + ' on', on, {'event', 'sequence', 'time_s'})
        if not source_id(on['sequence']) or not number(on['time_s'], 0, 86400):
            fail(where, 'invalid sequence event')
    else:
        fail(where, 'on.event must be level_loaded, generator or sequence')
    targets = row['targets']
    if not isinstance(targets, list) or not 1 <= len(targets) <= MAX_TARGETS:
        fail(where, f'targets needs 1 to {MAX_TARGETS} entries')
    for target in targets:
        if row['action'] == 'one_shot':
            keys(where + ' target', target, {'sound'}, {'position_cm', 'emitter'})
            check_sound(where, target['sound'])
            if ('position_cm' in target) == ('emitter' in target):
                fail(where, 'a one-shot plays at exactly one of position_cm or emitter')
            if 'position_cm' in target and not vector(target['position_cm']):
                fail(where, 'invalid one-shot position')
            if 'emitter' in target and source_id(target['emitter']) and target['emitter'] in skipped:
                raise MapSoundsUnknownField(f'{where}: names a skipped emitter')
            if 'emitter' in target and (not source_id(target['emitter']) or target['emitter'] not in emitters):
                fail(where, 'one-shot names an unknown emitter')
        elif source_id(target) and target in skipped and target not in emitters:
            raise MapSoundsUnknownField(f'{where}: names a skipped emitter')
        elif not source_id(target) or target not in emitters:  # an object or list target is refused, not hashed
            fail(where, 'targets name an unknown emitter')


def validate(doc, strict=False, skipped=None):
    """Return doc after checking every rule; raise MapSoundsError otherwise.

    A row with an unknown field or out-of-bounds number is left out and described in ``skipped`` (a list, when
    given); with ``strict`` it refuses the file instead.
    """
    # FIX(map-sounds-skip-unknown-row) #1300 An unknown field leaves out only its row, so a newer Map Tool's file
    # never silences a whole map on an older Starter or host again.
    # Depends on: keys() and check_sound raising MapSoundsUnknownField for an unknown key before any other check.
    if not isinstance(doc, dict) or type(doc.get('format')) is not int or doc['format'] != FORMAT:
        raise MapSoundsError('Map sounds need "format": 1.')
    if strict:
        keys('map sounds', doc, TOP, TOP_OPTIONAL)
    else:
        missing = TOP - doc.keys()
        if missing:
            fail('map sounds', 'missing ' + ', '.join(sorted(missing)))
    if not isinstance(doc['set'], str) or doc['set'] not in SETS or SETS[doc['set']] != doc['source_game']:
        fail('map sounds', 'set and source_game do not match')
    for name, cap in (('emitters', MAX_EMITTERS), ('zones', MAX_ZONES), ('triggers', MAX_TRIGGERS),
                      ('not_carried', MAX_NOT_CARRIED)):
        if not isinstance(doc[name], list) or len(doc[name]) > cap:
            fail('map sounds', f'{name} must be a list of at most {cap}')
    if 'cues' in doc and (not isinstance(doc['cues'], list) or len(doc['cues']) > MAX_CUES):
        fail('map sounds', f'cues must be a list of at most {MAX_CUES}')
    notes = [] if skipped is None else skipped
    left_out = {name: [] for name in ROW_LISTS}

    def rows(name, check):
        kept = []
        for index, row in enumerate(doc.get(name) or ()):
            bounds = []
            token = _row_bounds.set(None if strict else bounds)
            try:
                check(row, index)
            except MapSoundsUnknownField as error:
                if strict:
                    raise
                notes.append(str(error))
            else:
                if not bounds:
                    kept.append(row)
                    continue
                notes.append(f'{name}[{index}]: {bounds[0]}')
            finally:
                _row_bounds.reset(token)
            left_out[name].append(row)
        return kept

    emitters = rows('emitters', check_emitter)
    ids = set()
    for index, row in enumerate(emitters):
        if row['id'] in ids:
            fail(f'emitters[{index}]', 'duplicate id')
        ids.add(row['id'])
    skipped_ids = {row.get('id') for row in left_out['emitters'] if isinstance(row, dict)
                   and isinstance(row.get('id'), str) and source_id(row['id'])} - ids
    zones = rows('zones', check_zone)
    zone_ids = set()
    for index, row in enumerate(zones):
        if row['id'] in zone_ids:
            fail(f'zones[{index}]', 'duplicate id')
        zone_ids.add(row['id'])
    triggers = rows('triggers', lambda row, index: check_trigger(row, index, ids, skipped_ids))
    trigger_ids = set()
    for index, row in enumerate(triggers):
        if row['id'] in trigger_ids:
            fail(f'triggers[{index}]', 'duplicate id')
        trigger_ids.add(row['id'])
    cues = rows('cues', check_cue) if 'cues' in doc else None
    cue_ids = set()
    for index, row in enumerate(cues or ()):
        if row['id'] in cue_ids:
            fail(f'cues[{index}]', 'duplicate id')
        cue_ids.add(row['id'])

    def check_note(row, index):
        keys(f'not_carried[{index}]', row, {'object', 'property', 'reason'})
        if not all(text(row[name]) for name in ('object', 'property', 'reason')):
            fail(f'not_carried[{index}]', 'invalid text')

    not_carried = rows('not_carried', check_note)
    if not any(left_out.values()) and (strict or not doc.keys() - TOP - TOP_OPTIONAL):
        return doc
    result = {name: doc[name] for name in TOP | TOP_OPTIONAL if name in doc}
    result.update(emitters=emitters, zones=zones, triggers=triggers, not_carried=not_carried)
    if cues is not None:
        result['cues'] = cues
    return result


# FIX(map-sounds-refuse-by-name) #657 A malformed file raises MapSoundsError only: huge integers, deep nesting and
# object or list trigger targets are refused by name, never crash the caller.
# Depends on: number() comparing bounds before math.isfinite, and source_id() before any set membership test.
def load(raw, strict=False, skipped=None):
    """Parse and validate the bytes of a sounds.json (see ``validate`` for ``strict`` and ``skipped``)."""
    if not isinstance(raw, (bytes, bytearray)) or not raw or len(raw) > MAX_BYTES:
        raise MapSoundsError('Map sounds are empty or larger than 4 MiB.')

    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise MapSoundsError('Duplicate key in map sounds.')
        return result

    def constant(name):
        raise MapSoundsError(f'Map sounds contain {name}.')
    try:
        doc = json.loads(bytes(raw).decode('utf-8'), object_pairs_hook=pairs, parse_constant=constant)
    except MapSoundsError:
        raise
    except ValueError as exc:  # bad UTF-8, bad JSON, and integers past Python's digit limit (a plain ValueError)
        raise MapSoundsError('Map sounds are not valid UTF-8 JSON.') from exc
    except RecursionError as exc:  # deeply nested arrays well under the size limit
        raise MapSoundsError('Map sounds are nested too deeply.') from exc
    return validate(doc, strict, skipped)


def map_path(map_id):
    """The file's path inside a map package."""
    return f'lua/{map_id}/{FILE_NAME}'


# FIX(map-sounds-optional) #657
# Depends on: hosts serving lua/<id>/*.json as owned map files (portable_maps.owned_path) and Starters ignoring
# lua files they do not read, so a map with or without sounds.json loads on every released host and Starter.
def load_optional(folder):
    """The validated sounds of a map folder (``lua/<id>``), or None when the map has no sounds.json."""
    path = Path(folder) / FILE_NAME
    if not path.is_file():
        return None
    return load(path.read_bytes())
