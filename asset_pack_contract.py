"""Asset pack contract (docs/ASSET_PACKS.md), shared byte for byte by the host and the Starter.

shared-contracts.json pins this file in T3BackEndServer and T3FrontEndClient. Both sides read a map's
``asset_packs`` with ``requested`` and turn a verified ``pack.json`` into the runtime rows that
``runtime-fixes/asset_pack_shapes.lua`` builds collision from, with ``runtime_rows``. Because both use the
same code on the same bytes, the host and every client build the same shapes (#857).

Nothing here downloads or trusts a file: callers pass a pack.json whose SHA-256 they have already checked.
"""
import json
import math
import re

FORMAT = 1
KIND = 'asset-pack'
SETS = ('T1', 'T2', 'TV', 'TA')
PACK_TYPES = ('BASE', 'VEH')
SOURCE_GAMES = {'T1': 'tribes1', 'T2': 'tribes2', 'TV': 'vengeance', 'TA': 'ascend'}
PACK_ID = re.compile(r'(T1|T2|TV|TA)-(BASE|VEH)')
VERSION = re.compile(r'\d{4}\.\d{2}\.\d{2}\.\d{3}')
SHA256 = re.compile(r'[0-9a-f]{64}')
# The role table in docs/ASSET_PACKS.md, "Role names". New roles are added there first.
ROLES = {
    'generator': 'BASE', 'sensor': 'BASE', 'base_turret': 'BASE', 'sentry_turret': 'BASE',
    'inventory_station': 'BASE', 'vehicle_station': 'BASE', 'vehicle_pad': 'BASE', 'flag_stand': 'BASE',
    'flag': 'BASE', 'grav_cycle': 'VEH', 'assault_tank': 'VEH', 'scout_flier': 'VEH',
}
TURRET_ROLES = frozenset({'base_turret', 'sentry_turret'})
SHAPE_KINDS = ('box', 'capsule', 'cylinder', 'sphere', 'convex')
# Shapes host and client can build at runtime today. A role with any other shape stays retail.
RUNTIME_SHAPE_KINDS = frozenset({'box', 'capsule', 'sphere'})
# FIX(asset-pack-cylinder-carried) #859 #866
# Depends on: RUNTIME_SHAPE_KINDS leaving cylinder out (no runtime cylinder build yet), and NO_RETAIL_ROLES naming
# only roles retail TRIBES 3 has no actor for (vehicle_station, vehicle_pad).
# Roles retail TRIBES 3 has no actor for: the host places a plain actor that carries only the pack's shapes
# (DeadManWalking, Dec 19, #865). With no retail collision to fall back on, a cylinder on these roles is carried
# in pack.json but not built at runtime; the role's other shapes are. Elsewhere a cylinder keeps the role retail.
NO_RETAIL_ROLES = frozenset({'vehicle_station', 'vehicle_pad'})
# The one value of asset_style today ("The style setting").
STYLES = ('source_game_default',)
DEFAULT_STYLE = 'source_game_default'
# "How a map names its packs": a map with no asset_packs defaults to <SET>-BASE, but not yet.
# FIX(asset-pack-opt-in-only) #857
# Depends on: the Map Tool writing asset_packs only on a map that opts in (DMW_Blueshift_TA in step 1).
# Switched off until DeadManWalking rolls packs out to existing maps: publishing a pack changes no map that
# does not name it (docs/ASSET_PACKS.md, "How a map names its packs").
DEFAULT_FROM_SOURCE_GAME = False
MAX_PACKS_PER_MAP = 4
MAX_SHAPES_PER_ROLE = 64
MAX_CONVEX_VERTICES = 256
LIMIT_UNITS = 1e6
MIN_UNITS_PER_METRE = 0.1
MAX_UNITS_PER_METRE = 100.0
MAX_PACK_BYTES = 4 * 1024 * 1024
# objectives.lua fields, read without running the file (the Starter reads sound_set the same way).
_PACKS_FIELD = re.compile(r'(?m)^[ \t,{]*asset_packs[ \t]*=[ \t]*\{([^{}]{0,400})\}')
_UNITS_FIELD = re.compile(r'(?m)^[ \t,{]*source_units_per_metre[ \t]*=[ \t]*([0-9]+(?:\.[0-9]+)?)\b')
_LUA_STRING = re.compile(r'"([A-Z0-9-]{1,16})"')


class AssetPackError(ValueError):
    pass


def finite(value, limit=LIMIT_UNITS):
    return type(value) in (int, float) and math.isfinite(value) and abs(value) <= limit


def vector(value, size=3, limit=LIMIT_UNITS):
    return isinstance(value, list) and len(value) == size and all(finite(part, limit) for part in value)


def requested(objectives_text):
    """(pack ids, source units per metre) a map's objectives.lua names; ((), None) when it names none."""
    if not isinstance(objectives_text, str):
        raise AssetPackError('objectives.lua must be text.')
    found = _PACKS_FIELD.findall(objectives_text)
    if not found:
        return (), None
    if len(found) != 1:
        raise AssetPackError('objectives.lua names asset_packs more than once.')
    body = found[0]
    ids = tuple(_LUA_STRING.findall(body))
    if _LUA_STRING.sub('', body).replace(',', '').strip():
        raise AssetPackError('asset_packs must be a list of quoted pack ids.')
    if not ids or len(ids) > MAX_PACKS_PER_MAP or len(set(ids)) != len(ids):
        raise AssetPackError(f'asset_packs must name 1 to {MAX_PACKS_PER_MAP} different packs.')
    for ident in ids:
        if not PACK_ID.fullmatch(ident):
            raise AssetPackError(f'Unknown asset pack id {ident}.')
    if sum(PACK_ID.fullmatch(ident)[2] == 'BASE' for ident in ids) > 1:
        raise AssetPackError('A map names at most one base pack.')
    units = _UNITS_FIELD.findall(objectives_text)
    if len(units) != 1:
        raise AssetPackError('A map that names asset_packs needs one source_units_per_metre.')
    value = float(units[0])
    if not MIN_UNITS_PER_METRE <= value <= MAX_UNITS_PER_METRE:
        raise AssetPackError('source_units_per_metre is out of range.')
    return ids, value


def resolve(style, map_packs, source_game=None):
    """The pack ids a match plays with: the setting, then the map's packs, then retail (no packs)."""
    if style not in (None, *STYLES):
        return ()
    if map_packs:
        return tuple(map_packs)
    if DEFAULT_FROM_SOURCE_GAME:
        for tag, game in SOURCE_GAMES.items():
            if game == source_game:
                return (f'{tag}-BASE',)
    return ()


def validated_announcement(value):
    """The host's per-match asset pack announcement: {style, packs: [{id, version, sha256, bytes}]}."""
    if not isinstance(value, dict) or value.keys() != {'style', 'packs'} or value['style'] not in STYLES:
        raise AssetPackError('Invalid asset pack announcement.')
    packs = value['packs']
    if not isinstance(packs, list) or not 1 <= len(packs) <= MAX_PACKS_PER_MAP:
        raise AssetPackError('Invalid asset pack announcement.')
    rows = []
    for row in packs:
        if (not isinstance(row, dict) or row.keys() != {'id', 'version', 'sha256', 'bytes'}
                or not isinstance(row['id'], str) or not PACK_ID.fullmatch(row['id'])
                or not isinstance(row['version'], str) or not VERSION.fullmatch(row['version'])
                or not isinstance(row['sha256'], str) or not SHA256.fullmatch(row['sha256'])
                or type(row['bytes']) is not int or not 0 < row['bytes'] <= MAX_PACK_BYTES):
            raise AssetPackError('Invalid asset pack announcement.')
        rows.append(dict(row))
    if len({row['id'] for row in rows}) != len(rows):
        raise AssetPackError('Invalid asset pack announcement.')
    return {'style': value['style'], 'packs': rows}


def load_pack(data):
    """Parse pack.json bytes that the caller has already checked by SHA-256."""
    if not isinstance(data, (bytes, bytearray)) or not 0 < len(data) <= MAX_PACK_BYTES:
        raise AssetPackError('pack.json is missing or too large.')

    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise AssetPackError('Duplicate key in pack.json.')
        return result
    try:
        document = json.loads(data, object_pairs_hook=unique, parse_constant=_no_constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AssetPackError('pack.json is not valid JSON.') from error
    if not isinstance(document, dict):
        raise AssetPackError('pack.json must hold an object.')
    return document


def _no_constant(name):
    raise AssetPackError(f'pack.json may not contain {name}.')


def identity(document):
    """(pack id, version) after the identity checks every reader makes; an unknown format is a missing pack."""
    if document.get('format') != FORMAT or document.get('kind') != KIND:
        raise AssetPackError('Unknown asset pack format.')
    ident, version = document.get('pack'), document.get('version')
    match = PACK_ID.fullmatch(ident) if isinstance(ident, str) else None
    if (match is None or document.get('set') != match[1] or document.get('pack_type') != match[2]
            or document.get('source_game') != SOURCE_GAMES[match[1]]
            or not isinstance(version, str) or not VERSION.fullmatch(version)):
        raise AssetPackError('pack.json identity does not match its pack id.')
    return ident, version


def _shape(shape):
    """One runtime shape in source units, mesh space; None when it cannot be built at runtime."""
    if not isinstance(shape, dict) or shape.get('kind') not in RUNTIME_SHAPE_KINDS:
        return None
    rotation = shape.get('rotation', [0, 0, 0])
    if not vector(shape.get('centre')) or not vector(rotation, limit=360):
        return None
    row = {'kind': shape['kind'], 'centre': list(shape['centre']), 'rotation': list(rotation)}
    if shape['kind'] == 'box':
        extent = shape.get('half_extent')
        if not vector(extent) or min(extent) <= 0:
            return None
        row['half_extent'] = list(extent)
    elif shape['kind'] == 'sphere':
        if not finite(shape.get('radius')) or shape['radius'] <= 0:
            return None
        row['radius'] = shape['radius']
    else:
        radius, half = shape.get('radius'), shape.get('half_height')
        if not finite(radius) or not finite(half) or radius <= 0 or half < radius:
            return None
        row['radius'], row['half_height'] = radius, half
    return row


def role_gameplay(role, entry):
    """(runtime row, None) for a role whose gameplay data host and client can build, else (None, reason)."""
    if role not in ROLES:
        return None, 'unknown role'
    if role in TURRET_ROLES:
        return None, 'turret gameplay is not built yet'
    if not isinstance(entry, dict) or not isinstance(entry.get('gameplay'), dict):
        return None, 'no gameplay data'
    scale = entry.get('source_scale')
    pivot = entry.get('pivot')
    if not finite(scale) or scale <= 0:
        return None, 'no source_scale'
    if not isinstance(pivot, dict) or not vector(pivot.get('translation')):
        return None, 'no pivot translation'
    shapes = entry['gameplay'].get('collision')
    if not isinstance(shapes, list) or not 1 <= len(shapes) <= MAX_SHAPES_PER_ROLE:
        return None, 'no collision shapes'
    if role in NO_RETAIL_ROLES:
        shapes = [shape for shape in shapes if not (isinstance(shape, dict) and shape.get('kind') == 'cylinder')]
        if not shapes:
            return None, 'no collision shapes'
    rows = [_shape(shape) for shape in shapes]
    if any(row is None for row in rows):
        return None, 'a collision shape cannot be built at runtime'
    return {'source_scale': scale, 'pivot': list(pivot['translation']), 'shapes': rows}, None


def runtime_rows(packs, units_per_metre):
    """Runtime data for one map: {cm_per_unit, packs, roles, retail}.

    ``packs`` is a list of (pack id, version, sha256, document) in the map's order. The first pack that
    carries a role wins. Roles a pack lacks, or carries but cannot be built, are listed in ``retail`` with
    the reason, so that role stays fully retail for everyone ("Fallback")."""
    if not finite(units_per_metre) or not MIN_UNITS_PER_METRE <= units_per_metre <= MAX_UNITS_PER_METRE:
        raise AssetPackError('source_units_per_metre is out of range.')
    roles, retail, listed = {}, {}, []
    for ident, version, sha, document in packs:
        if (ident, version) != identity(document) or not isinstance(sha, str) or not SHA256.fullmatch(sha):
            raise AssetPackError(f'{ident} does not match its announced version or hash.')
        listed.append({'id': ident, 'version': version, 'sha256': sha})
        entries = document.get('roles')
        if not isinstance(entries, dict):
            raise AssetPackError(f'{ident} has no roles.')
        for role in sorted(entries):
            if role in roles or ROLES.get(role) != PACK_ID.fullmatch(ident)[2]:
                continue
            row, reason = role_gameplay(role, entries[role])
            if row is None:
                retail[role] = reason
                continue
            retail.pop(role, None)
            roles[role] = dict(row, pack=ident)
    return {'cm_per_unit': 100.0 / units_per_metre, 'packs': listed, 'roles': roles, 'retail': retail}


def lua_value(value):
    """A deterministic Lua literal for runtime rows (strings, finite numbers, booleans, lists, dicts)."""
    if value is None:
        return 'nil'
    if value is True or value is False:
        return 'true' if value else 'false'
    if type(value) is int:
        return str(value)
    if type(value) is float:
        if not math.isfinite(value):
            raise AssetPackError('Runtime rows hold only finite numbers.')
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=True)
    if isinstance(value, list):
        return '{' + ','.join(lua_value(item) for item in value) + '}'
    if isinstance(value, dict):
        parts = []
        for key in sorted(value):
            if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key):
                raise AssetPackError('Runtime row keys must be plain names.')
            parts.append(f'{key}={lua_value(value[key])}')
        return '{' + ','.join(parts) + '}'
    raise AssetPackError(f'Cannot write {type(value).__name__} to Lua.')
