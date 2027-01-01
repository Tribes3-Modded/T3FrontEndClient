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
# FIX(asset-pack-t2-vehicle-roles) #1308: add bomber, hapc and mobile_base to the pack contract so T2-VEH
# packs carrying the Thundersword, Havoc and mobile base validate; no driving, guns or station menu entries.
# Depends on: docs/ASSET_PACKS.md "Role names" listing the same roles, and validate_asset_pack.SKELETAL_ROLES
# treating every VEH role as skeletal.
ROLES = {
    'generator': 'BASE', 'sensor': 'BASE', 'base_turret': 'BASE', 'sentry_turret': 'BASE',
    'inventory_station': 'BASE', 'vehicle_station': 'BASE', 'vehicle_pad': 'BASE', 'flag_stand': 'BASE',
    'flag': 'BASE', 'repair_station': 'BASE', 'repair_tool': 'BASE',
    'grav_cycle': 'VEH', 'assault_tank': 'VEH', 'scout_flier': 'VEH',
    'bomber': 'VEH', 'hapc': 'VEH', 'mobile_base': 'VEH',
}
# FIX(asset-pack-held-role) #1112: a held role (TA's repair tool) is carried by a player, never placed. It has a
# model and no gameplay part, so neither the host nor the client builds shapes or an actor for it.
# Depends on: role_gameplay returning no row for HELD_ROLES, and PLAIN_ACTOR_ROLES leaving them out.
HELD_ROLES = frozenset({'repair_tool'})
# FIX(asset-pack-neutral-team) #1112: team 255 is TA's neutral team ("anyone"). Only these roles have a neutral TA
# class; every other role, and any other team number, is refused. A neutral object takes no damage, health, power or
# team behaviour from the contract: it stands there until its behaviour is built (#1103).
# Depends on: pack_actors and station_pairs reading TEAMS, and validate_asset_pack checking team keys by role.
TEAMS = (1, 2)
NEUTRAL_TEAM = 255
NEUTRAL_ROLES = frozenset({'inventory_station', 'repair_station', 'base_turret', 'sensor'})
# Roles a map may place as unlinked plain pack actors (no retail actor carries them). Team-1/2 turrets and sensors
# stay on the retail layout path, so those two are plain actors only with the neutral team and the two paths never
# overlap (Map Tool, Dec 24). Retail TRIBES 3 has no repair station: it takes any team. TA's team inventory stations
# are pack actors with their team (Tribes3MapTool#752, #1320).
# FIX(team-station-gate) #1320: inventory_station leaves the neutral-only roles; the host's station touch serves a
# team station only to its own team while that team has power.
# Depends on: every Lua copy of asset_pack_shapes.lua PLAIN_ROLES giving inventory_station 'any'.
PLAIN_ACTOR_ROLES = frozenset({'inventory_station', 'repair_station', 'base_turret', 'sensor'})
NEUTRAL_ONLY_ACTOR_ROLES = frozenset({'base_turret', 'sensor'})
LINKED_ACTOR_ROLES = {'vehicle_station': 'vehicle_pad', 'vehicle_pad': 'vehicle_station'}
MAX_PACK_ACTORS = 64


def actor_team_allowed(role, team):
    """Whether a plain pack actor of this role may carry this team (1, 2 or the neutral 255)."""
    if type(team) is not int:
        return False
    if role in LINKED_ACTOR_ROLES:
        return team in TEAMS
    if role not in PLAIN_ACTOR_ROLES:
        return False
    if role in NEUTRAL_ONLY_ACTOR_ROLES:
        return team == NEUTRAL_TEAM
    return team in TEAMS or team == NEUTRAL_TEAM


# FIX(asset-pack-dressing-pad) #1125, Tribes3MapTool#592: a vehicle pad that no station names, marked dressing by
# the Map Tool (TA's Whiteout pad): placed with the pack's shapes, never a pair or a spawn. The mark is exact; any
# other use of dressing is refused, and an unmarked lone pad stays refused.
# Depends on: asset_pack_shapes.lua dressing_pad naming the same rule in every Lua copy.
DRESSING_ROLES = frozenset({'vehicle_pad'})


def dressing_pad(row):
    """Whether a pack actor row is a valid dressing pad (vehicle_pad, team 255, dressing true, no linked)."""
    return (row.get('dressing') is True and row.get('role') in DRESSING_ROLES and type(row.get('team')) is int
            and row['team'] == NEUTRAL_TEAM and 'linked' not in row and 'variant' not in row)


# FIX(asset-pack-model-variants) #1124: a role may carry model variants (T2's SolarPanel on generator,
# SensorMediumPulse on sensor), each with its own model, collision and team looks, and a placement names one with
# `variant`. No variant means the role's own model, as before. The pose of every packed placement is its
# source_transform (full rotation); the upright roles refuse tilt at export.
# Depends on: asset_pack_shapes.lua role_row choosing the variant's shapes, the Map Tool writing `variant` only for a
# listed id, and tools/validate_asset_pack.py checking model.variants.
MAX_VARIANTS = 8
VARIANT_ID = re.compile(r'[a-z][a-z0-9_]{0,31}')
DEFAULT_VARIANT = 'default'  # names the role's own model; never a variant id
UPRIGHT_ROLES = frozenset({'flag_stand', 'vehicle_station', 'vehicle_pad'})
UPRIGHT_TILT_DEGREES = 0.5
# The vehicle station and pad take no variant yet: station health and the pad's spawn boxes read the role's own
# shapes (network.lua station health, vehicle_pad.lua). A map that names one is refused, on old and new hosts alike.
NO_VARIANT_ACTOR_ROLES = frozenset(LINKED_ACTOR_ROLES)


def variant_id(value):
    """Whether value may name a model variant."""
    return isinstance(value, str) and VARIANT_ID.fullmatch(value) is not None and value != DEFAULT_VARIANT


def team_keys(role):
    """The team keys a role's team_materials and team_variants may use."""
    return {'1', '2', str(NEUTRAL_TEAM)} if role in NEUTRAL_ROLES else {'1', '2'}
TURRET_ROLES = frozenset({'base_turret', 'sentry_turret'})
SHAPE_KINDS = ('box', 'capsule', 'cylinder', 'sphere', 'convex')
# Shapes host and client can build at runtime today. A role with any other shape stays retail.
# FIX(asset-pack-convex-runtime) #1030: a convex hull is built at runtime from the pack's own vertices, on host and
# Starter alike, by retail's ProceduralMeshComponent (AddCollisionConvexMesh): the engine takes the hull of the same
# points with the same code on both sides. T2's Collision-N hulls are those points. Never approximated with boxes.
# Depends on: asset_pack_shapes.lua building `convex` rows with that component (collision only, never drawn); retail
# TRIBES 3 shipping /Script/ProceduralMeshComponent (the module and AddCollisionConvexMesh are in the exe, Dec 25;
# the native check on #1030 confirms it at runtime); _shape refusing a flat or oversized point set.
RUNTIME_SHAPE_KINDS = frozenset({'box', 'capsule', 'sphere', 'convex'})
# FIX(asset-pack-cylinder-carried) #859 #866
# Depends on: RUNTIME_SHAPE_KINDS leaving cylinder out (built only for CYLINDER_ROLES), and NO_RETAIL_ROLES naming
# only roles retail TRIBES 3 has no actor for (vehicle_station, vehicle_pad).
# Roles retail TRIBES 3 has no actor for: the host places a plain actor that carries only the pack's shapes
# (DeadManWalking, Dec 19, #865). With no retail collision to fall back on, a cylinder on these roles is carried
# in pack.json but not built at runtime; the role's other shapes are. Elsewhere a cylinder keeps the role retail.
NO_RETAIL_ROLES = frozenset({'vehicle_station', 'vehicle_pad'})
# FIX(asset-pack-turret-cylinder) #872
# Depends on: retail TRIBES 3 shipping /Engine/BasicShapes/Cylinder with one simple convex element, 100 cm across
# and 100 cm tall (P1 match, Dec 20), and asset_pack_shapes.lua building a cylinder from it, collision only.
# TA's turret collides through its CollisionCylinder (radius 60, height 50), so a base turret builds its cylinder
# with its boxes: TA 1:1 (DeadManWalking, Dec 20: "yes, engine cylinder"). Only the roles named here build a
# cylinder; the flag stand and flag keep a cylinder role retail until each is checked against its own retail actor.
# A sentry turret with a cylinder stays retail. TA's radar sensor collides through
# its CollisionCylinder (radius 40, height 32.5) with its boxes, as the turret does; its retail actor was measured
# on Dec 21 (#877, asset-pack-own-receiver).
CYLINDER_ROLES = frozenset({'base_turret', 'sensor'})
# FIX(asset-pack-own-receiver) #877
# Depends on: the retail radar's measured collision (BP_Objective_RadarSensor_C, local dev kit probe, Dec 21: every
# radar on host and client, early and 15 s in): ActorMesh QueryAndPhysics, object 0, BlockAll, and a hidden 192 cm
# SphereCollision, object 1, that also blocks the Pawn; no part ignores the Pawn while blocking a shot channel, so it
# has no weapon hit box. asset_pack_shapes.apply reads the row's receiver='template' only when it finds no hit box.
# A role named here takes shots on its movement copy, as its retail mesh does: one copy per shape, never a second
# copy of a hit box it doesn't have. Every other role keeps its own hit box (generator BoxCollision, turret
# CharacterMesh0) and still stays retail without one (asset-pack-weapon-receiver).
OWN_RECEIVER_ROLES = frozenset({'sensor'})
# FIX(asset-pack-flag-stand-unplaced) #872
# Depends on: asset_pack_shapes LAYOUT_ROLES (generator, radar, turret) and ACTOR_ROLES (vehicle station and pad)
# naming no flag stand, so no host or client ever puts a pack shape on a retail flag stand.
# A flag stand is a visual marker with no player collision (DeadManWalking, Dec 20: "the only obstacle should be a
# deployable or the HD with body block"). TA agrees: no component on TrCTFBase blocks, so the pack builder writes
# no gameplay.collision for it, role_gameplay returns no row, and the client never has a flag_stand role to refuse.
# Nothing places one either: retail flag stands keep their capture box and the Heavy Defense stand perk with its
# fix (flag-stand-perk-recovery, #821).
# FIX(deployed-sentry-pack) #880: accept supported light turret shapes. Unmeasured cylinders still stay retail.
# Depends on: asset_pack_shapes.deployed_sentries treating these as live deployments, never layout actors.
BUILT_TURRET_ROLES = frozenset({'base_turret', 'sentry_turret'})
DEFAULT_STYLE = 'source_game_default'
STATION_STYLE = 'ta_station_vehicles'
STYLES = (DEFAULT_STYLE, STATION_STYLE)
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


# Only read the literal table emitted by the Map Tool. Never run Lua during
# lobby polling. The normal Lua checks still validate shapes in both games.
_STATION_TABLE = re.compile(r'\["pack_actors"\]\s*=\s*\{')
_LAYOUT_FIELD = re.compile(r'\["layout"\]\s*=\s*\{')
_LAYOUT_TOKENS = re.compile(r'"(?:[^"\\\r\n]|\\.)*"|[{}"\r\n]|--')
_STATION_FIELD = re.compile(r'\s*\["([a-z_]+)"\]\s*=\s*')
_STATION_VALUE = re.compile(r'"[A-Za-z0-9_:-]{1,64}"|(?:255|[12])(?![.\d])|true(?![\w])|\{[-+.,eE0-9\s]{1,160}\}')


# FIX(station-pairs-nested-table) #1189: a pack actor row may carry a nested table (a placement's starting parts,
# `["parts"] = {["barrel"] = "barrel_elf"}`, #1070); one such table must never make the map lose every pack actor.
# A flat string table is read; any other nested value is skipped, string-aware, and its field ignored.
# Depends on: the Map Tool writing each row on one line with double-quoted strings; asset_pack_shapes.pack_actors
# ignoring fields it doesn't read.
MAX_ACTOR_FIELDS = 12
MAX_NESTED_BYTES = 4096
_NESTED_TOKENS = re.compile(r'"(?:[^"\\\r\n]|\\.)*"|[{}"\r\n]')
_STRING_TABLE = re.compile(r'\{\s*(?:\["[a-z_]{1,32}"\]\s*=\s*"[A-Za-z0-9_:-]{1,64}"\s*'
                           r'(?:,\s*\["[a-z_]{1,32}"\]\s*=\s*"[A-Za-z0-9_:-]{1,64}"\s*){0,7},?\s*)?\}')
_STRING_PAIR = re.compile(r'\["([a-z_]{1,32})"\]\s*=\s*"([A-Za-z0-9_:-]{1,64})"')


def _skip_table(text, start):
    """The end of the balanced table at start (string-aware, one line, at most MAX_NESTED_BYTES), or ValueError."""
    depth, limit = 0, min(len(text), start + MAX_NESTED_BYTES)
    for token in _NESTED_TOKENS.finditer(text, start, limit):
        if token.start() != start and depth == 0:
            break
        if token[0] == '{':
            depth += 1
        elif token[0] == '}':
            depth -= 1
            if depth == 0:
                return token.end()
        elif not token[0].startswith('"') or len(token[0]) == 1:
            break  # a line break or an unclosed string
    raise ValueError


def _station_fields(text, start, transform=False):
    if not text.startswith('{', start):
        raise ValueError
    at, fields, seen = start + 1, {}, set()
    for _ in range(3 if transform else MAX_ACTOR_FIELDS):
        key = _STATION_FIELD.match(text, at)
        if not key or key[1] in seen:
            raise ValueError
        seen.add(key[1])
        if key[1] == 'source_transform' and not transform:
            value, at = _station_fields(text, key.end(), True)
        elif not transform and text.startswith('{', key.end()) and not _STATION_VALUE.match(text, key.end()):
            table = _STRING_TABLE.match(text, key.end())
            at = table.end() if table else _skip_table(text, key.end())
            value = dict(_STRING_PAIR.findall(table[0])) if table else None
            if table and len(value) != table[0].count('='):
                value = None  # a group named twice
        else:
            literal = _STATION_VALUE.match(text, key.end())
            if not literal:
                raise ValueError
            at = literal.end()
            raw = literal[0]
            value = json.loads('[' + raw[1:-1] + ']' if raw.startswith('{') else raw)
        if value is not None:
            fields[key[1]] = value
        if text.startswith('}', at):
            return fields, at + 1
        if not text.startswith(',', at):
            raise ValueError
        at += 1
    raise ValueError


def station_pairs(text):
    """Recognize 1 to 8 reciprocal pairs in a generated editor layout, including asymmetric maps.

    Unlinked plain actors (stations, neutral turrets and sensors, #1112) may sit beside the pairs."""
    if not isinstance(text, str):
        return False
    editor = re.search(r'(?m)^[ \t]*editor_layout\s*=\s*\{', text)
    if not editor:
        return False
    layout = _LAYOUT_FIELD.search(text, editor.end())
    table = _STATION_TABLE.search(text)
    if (not layout or not table or table.start() < layout.end()
            or _STATION_TABLE.search(text, table.end()) or _LAYOUT_FIELD.search(text, layout.end())):
        return False
    # A stale example after the layout, a nested field or a comment isn't a station.
    # Generated metadata is a single line, with double-quoted strings.
    for start, end in ((editor.end(), layout.start()), (layout.end(), table.start())):
        depth = 0
        for token in _LAYOUT_TOKENS.finditer(text, start, end):
            if token[0] == '{':
                depth += 1
            elif token[0] == '}':
                depth -= 1
                if depth < 0:
                    return False
            elif token[0] == '"' or not token[0].startswith('"'):
                return False
        if depth:
            return False
    actors, at = {}, table.end()
    try:
        for _ in range(MAX_PACK_ACTORS):
            row, at = _station_fields(text, at)
            name, frame = row['id'], row['source_transform']
            # asset-pack-dressing-pad: an exact dressing pad is a plain actor here (not a pair); any other mark refuses.
            if 'dressing' in row and not dressing_pad(row):
                return False
            linked = row['role'] in LINKED_ACTOR_ROLES and 'dressing' not in row
            # asset-pack-model-variants: a vehicle station or pad takes no variant (NO_VARIANT_ACTOR_ROLES).
            if 'variant' in row and row['role'] in NO_VARIANT_ACTOR_ROLES:
                return False
            # FIX(asset-pack-plain-actor-skip) #1117: a bad plain actor is skipped by host and Starter, so it never
            # refuses the vehicles opt-in either; a bad station or pad, or an unknown role, still does.
            # Depends on: asset_pack_shapes.pack_actors skipping the same plain rows.
            if not isinstance(name, str) or name in actors or not (linked or row['role'] in PLAIN_ACTOR_ROLES
                                                                  or 'dressing' in row):
                return False
            if linked and (not actor_team_allowed(row['role'], row['team']) or not isinstance(row['linked'], str)
                           or not isinstance(frame, dict) or not vector(frame['position_cm'])):
                return False
            q, scale = (frame['rotation_xyzw'], frame.get('scale', [1, 1, 1])) if linked else ([0, 0, 0, 1], [1, 1, 1])
            if (not vector(q, 4, 2) or abs(math.hypot(*q)-1) > .001 or not vector(scale, 3, 1000)
                    or scale[0] <= 0 or any(abs(n-scale[0]) > .000001 for n in scale)):
                return False
            actors[name] = row
            if text.startswith('}', at):
                break
            if not text.startswith(',', at):
                return False
            at += 1
        else:
            return False
        pairs = 0
        for name, row in actors.items():
            if row['role'] not in LINKED_ACTOR_ROLES or 'dressing' in row:
                continue
            peer = actors[row['linked']]
            if (peer['linked'] != name or peer['team'] != row['team']
                    or peer['role'] != LINKED_ACTOR_ROLES[row['role']]):
                return False
            pairs += 1
    except (KeyError, TypeError, ValueError):
        return False
    return pairs > 0


def resolve(style, map_packs, source_game=None, *, objectives_text=None):
    """The pack ids a match plays with: the setting, then the map's packs, then retail (no packs)."""
    if style == STATION_STYLE:
        if tuple(map_packs) != ('TA-BASE',) or not station_pairs(objectives_text):
            raise AssetPackError('Vehicles need a TA base map with linked stations and pads.')
        return ('TA-BASE', 'TA-VEH')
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
    if value['style'] == STATION_STYLE and [row['id'] for row in rows] != ['TA-BASE', 'TA-VEH']:
        raise AssetPackError('A station override requires both TA packs.')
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


def hull_solid(points):
    """Whether 4 to MAX_CONVEX_VERTICES points enclose a volume (not a line or a plane), so the engine builds a hull.

    The same test as asset_pack_shapes.lua's hull_solid: the farthest point from the first, then from that line, then
    from that plane; the tetrahedron they make must have a volume above a millionth of the set's size cubed."""
    if (not isinstance(points, list) or not 4 <= len(points) <= MAX_CONVEX_VERTICES
            or not all(vector(point) for point in points)):
        return False
    def sub(a, b):
        return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
    def cross(a, b):
        return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
    def dot(a, b):
        return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
    first = points[0]
    far = max(points, key=lambda point: dot(sub(point, first), sub(point, first)))
    size = math.sqrt(dot(sub(far, first), sub(far, first)))
    if size <= 0:
        return False
    axis = sub(far, first)
    third = max(points, key=lambda point: dot(cross(axis, sub(point, first)), cross(axis, sub(point, first))))
    normal = cross(axis, sub(third, first))
    fourth = max(points, key=lambda point: abs(dot(normal, sub(point, first))))
    return abs(dot(normal, sub(fourth, first))) / 6 > 1e-6 * size ** 3


def _shape(shape, role=None, cylinder=False):
    """One runtime shape in source units, mesh space; None when it cannot be built at runtime.

    A cylinder is built for the roles in CYLINDER_ROLES, or when the caller asks for one (a touch area). A convex
    hull is its vertices only: they are already in mesh space, with no centre or rotation of their own."""
    if not isinstance(shape, dict):
        return None
    if shape.get('kind') == 'convex':
        points = shape.get('vertices')
        if not hull_solid(points):
            return None
        return {'kind': 'convex', 'vertices': [list(point) for point in points]}
    if shape.get('kind') not in RUNTIME_SHAPE_KINDS and not (shape.get('kind') == 'cylinder'
                                                             and (cylinder or role in CYLINDER_ROLES)):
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
    elif shape['kind'] == 'cylinder':
        # half_height runs from the centre to each flat end (docs/ASSET_PACKS.md), so it may be below the radius.
        radius, half = shape.get('radius'), shape.get('half_height')
        if not finite(radius) or not finite(half) or radius <= 0 or half <= 0:
            return None
        row['radius'], row['half_height'] = radius, half
    else:
        radius, half = shape.get('radius'), shape.get('half_height')
        if not finite(radius) or not finite(half) or radius <= 0 or half < radius:
            return None
        row['radius'], row['half_height'] = radius, half
    # FIX(generator-panel-bones) T3BackEndServer#857
    # Depends on: TA-BASE naming panel boxes with their original case, including lowercase back.
    if role == 'generator' and shape['kind'] == 'box' and shape.get('bone') in ('back', 'Front', 'Top', 'Left', 'Right'):
        row['bone'] = shape['bone']
    # FIX(vehicle-board-seat-line) T3BackEndServer#1266: a vehicle box keeps the bone it belongs to (the pack's Driver,
    # Passenger ...), so the host can trace boarding to the seat itself.
    # Depends on: asset_pack_shapes.lua world_shapes() handing the bone on; vehicle_spawn.lua keeping it per box.
    if role in VEHICLE_SEATS and shape['kind'] == 'box' and isinstance(shape.get('bone'), str) \
            and 0 < len(shape['bone']) <= 64:
        row['bone'] = shape['bone']
    return row


# FIX(vehicle-turret-turns) #944: a vehicle seat's turret limits and turn rates come from the pack's gameplay.turns rows
# (written by the Map Tool from the source game, Tribes3MapTool#729), one row a seat for the host's and the Starter's
# Lua: {seat, low, high, yaw_rate, pitch_rate}, degrees and degrees a second. A seat counts only when it has one yaw row
# that turns all the way round and one pitch row within -90..90 through 0, each at a constant speed (checked like the
# drawn model's turns, asset_packs._turn). Without one, vehicle_hover.lua turns() uses its TA_TURNS. model.seat_aim
# (the source's raw record, pitch inverted) is never read: the turns rows are already corrected.
# Depends on: vehicle_hover.lua packTurns() reading these names; role_gameplay carrying them for VEHICLE_SEATS roles.
TURN_SEAT = re.compile(r'driver|gunner:[1-9]')


def _role_seat_turns(gameplay):
    """[{seat, low, high, yaw_rate, pitch_rate}] from gameplay.turns, one per seat with a usable yaw and pitch row."""
    listed = gameplay.get('turns') if isinstance(gameplay, dict) else None
    if not isinstance(listed, list):
        return []
    seats, refused = {}, set()
    for row in listed:
        if not isinstance(row, dict) or row.get('part', 'role') != 'role':
            continue
        seat, axis, speed = row.get('seat'), row.get('axis'), row.get('speed')
        if not (isinstance(seat, str) and TURN_SEAT.fullmatch(seat)) or axis not in ('yaw', 'pitch'):
            continue
        rate = speed.get('value') if isinstance(speed, dict) and speed.get('kind') == 'constant' else None
        low, high = row.get('min'), row.get('max')
        got = seats.setdefault(seat, {})
        if not (finite(rate, 3600) and rate > 0) or f'{axis}_rate' in got:
            refused.add(seat)
        elif axis == 'yaw' and low is None and high is None:
            got['yaw_rate'] = float(rate)
        elif axis == 'pitch' and finite(low, 90) and finite(high, 90) and low <= 0 <= high:
            got.update(low=float(low), high=float(high), pitch_rate=float(rate))
        else:
            refused.add(seat)
    return [dict(seat=seat, **got) for seat, got in sorted(seats.items())
            if seat not in refused and {'yaw_rate', 'pitch_rate'} <= got.keys()]


# FIX(asset-pack-starting-parts) #1189: the shared runtime rows carry the gameplay half of a role's mounted parts
# and turns, so host and Starter read one form: per role its gameplay.turns, per part id, swap_group, parent,
# parent_socket, child_socket, offset and turn_speed. Looks (mesh, materials, animation) stay on the Starter's model
# row. Source citations are left out. A row out of shape is left out, never the role: the role keeps its collision.
# Depends on: tools/validate_asset_pack.py checking gameplay.turns and gameplay.parts before publishing (#1070);
# vehicle seat roles keeping their own turns rows (vehicle-turret-turns, #944); asset_pack_shapes reading role rows
# by named fields, so a reader that doesn't know turns or parts ignores them.
PART_NAME = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}')
MAX_ROLE_TURNS = 8
MAX_ROLE_PARTS = 16
TURN_SPEED_LIMITS = {'constant': 3600, 'approach': 100}


def _turn_speed(speed):
    """{kind, value} of a constant or approach speed in range, else None."""
    if not isinstance(speed, dict) or speed.get('kind') not in TURN_SPEED_LIMITS:
        return None
    value = speed.get('value')
    if not finite(value) or not 0 < value <= TURN_SPEED_LIMITS[speed['kind']]:
        return None
    return {'kind': speed['kind'], 'value': value}


def role_turns(gameplay):
    """A role's gameplay.turns rows as runtime rows, or [] when there are none or one is out of shape."""
    listed = gameplay.get('turns') if isinstance(gameplay, dict) else None
    if not isinstance(listed, list) or not 1 <= len(listed) <= MAX_ROLE_TURNS:
        return []
    rows, ids = [], set()
    for turn in listed:
        if not isinstance(turn, dict):
            return []
        ident, part, bone = turn.get('id'), turn.get('part', 'role'), turn.get('bone')
        axis, direction, seat = turn.get('axis'), turn.get('axis_vector'), turn.get('seat')
        if not (isinstance(ident, str) and PART_NAME.fullmatch(ident)) or ident in ids:
            return []
        if not (isinstance(part, str) and PART_NAME.fullmatch(part) and isinstance(bone, str)
                and PART_NAME.fullmatch(bone)) or axis not in ('yaw', 'pitch'):
            return []
        if not vector(direction) or abs(sum(value * value for value in direction) - 1.0) > 1e-3:
            return []
        if seat is not None and not (isinstance(seat, str) and TURN_SEAT.fullmatch(seat)):
            return []
        low, high, rest = turn.get('min'), turn.get('max'), turn.get('rest', 0)
        span = 90 if axis == 'pitch' else 180
        if axis == 'yaw' and low is None and high is None:
            if not finite(rest, 180):
                return []
        elif not (finite(low) and finite(high) and -span <= low <= high <= span):
            return []
        elif not (finite(rest) and low <= rest <= high):
            return []
        speed = None
        if turn.get('speed') is not None:
            speed = _turn_speed(turn['speed'])
            if speed is None:
                return []
        ids.add(ident)
        rows.append({'id': ident, 'part': part, 'bone': bone, 'axis': axis, 'axis_vector': list(direction),
                     'seat': seat, 'min': low, 'max': high, 'rest': rest, 'speed': speed})
    return rows


def role_parts(gameplay):
    """A role's gameplay.parts as {part id: {swap_group, parent, parent_socket, child_socket, offset, turn_speed}},
    keyed by part id like the Starter's model row; a part out of shape is left out."""
    listed = gameplay.get('parts') if isinstance(gameplay, dict) else None
    if not isinstance(listed, list):
        return {}
    parts = {}
    for part in listed[:MAX_ROLE_PARTS]:
        if not isinstance(part, dict):
            continue
        ident, parent = part.get('id'), part.get('parent')
        socket, child = part.get('parent_socket'), part.get('child_socket')
        group, offset = part.get('swap_group'), part.get('offset')
        if not (isinstance(ident, str) and PART_NAME.fullmatch(ident)) or ident == 'role' or ident in parts:
            continue
        if not (isinstance(parent, str) and PART_NAME.fullmatch(parent) and isinstance(socket, str)
                and PART_NAME.fullmatch(socket)):
            continue
        if child is not None and not (isinstance(child, str) and PART_NAME.fullmatch(child)):
            continue
        if group is not None and not (isinstance(group, str) and PART_NAME.fullmatch(group)):
            continue
        if (not isinstance(offset, dict) or not vector(offset.get('location'))
                or not vector(offset.get('rotation'), limit=360)):
            continue
        speeds = {}
        raw = part.get('turn_speed')
        if raw is not None and not isinstance(raw, dict):
            continue
        bad = False
        for turn, speed in (raw or {}).items():
            checked = _turn_speed(speed)
            if not (isinstance(turn, str) and PART_NAME.fullmatch(turn)) or checked is None:
                bad = True
                break
            speeds[turn] = checked
        if bad:
            continue
        parts[ident] = {'swap_group': group, 'parent': parent, 'parent_socket': socket, 'child_socket': child,
                        'offset': {'location': list(offset['location']), 'rotation': list(offset['rotation'])},
                        'turn_speed': speeds}
    return parts


# FIX(asset-pack-mounted-seat-turns) T3FrontEndClient#785, T3BackEndServer#1070.
# Keep the bone targets separate from the compact seat limits read by vehicle_hover.
# Depends on: validated parent links, sibling pitch agreement and the existing seat limit format.
_LUA_WORDS = frozenset(('and break do else elseif end false for function goto if in local nil '
                        'not or repeat return then true until while').split())


def _mount_tree(rows):
    """Parent-first bones as written by the exporter. Require one connected root."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= 128:
        return {}
    parents = {}
    for bone in rows:
        if not isinstance(bone, dict):
            return {}
        name, parent = bone.get('name'), bone.get('parent')
        if not (isinstance(name, str) and PART_NAME.fullmatch(name)) or name in parents:
            return {}
        if not vector(bone.get('location')) or not vector(bone.get('rotation'), limit=360):
            return {}
        if parents and not (isinstance(parent, str) and parent in parents):
            return {}
        if not parents and parent is not None:
            return {}
        parents[name] = parent
    return parents


def _fixed_mount(gameplay):
    """Return the mounted targets and their single seat limit together, or neither."""
    listed = gameplay.get('parts')
    if not isinstance(listed, list) or not 1 <= len(listed) <= MAX_ROLE_PARTS:
        return {}
    parts, targets = role_parts(gameplay), role_turns(gameplay)
    if len(parts) != len(listed) or len(targets) not in (2, 3):
        return {}
    if any('rest' not in t or 'part' not in t for t in gameplay['turns']):
        return {}
    trees = {'role': _mount_tree(gameplay.get('skeleton'))}
    for raw in listed:
        ident = raw['id']
        part = parts[ident]
        if ident in _LUA_WORDS or not re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]*', ident):
            return {}
        if part['swap_group'] is not None or part['turn_speed']:
            return {}
        if part['parent_socket'] not in trees.get(part['parent'], {}):
            return {}
        own = _mount_tree(raw.get('skeleton'))
        if not own or (part['child_socket'] is not None and part['child_socket'] not in own):
            return {}
        trees[ident] = own

    yaw = [t for t in targets if t['axis'] == 'yaw']
    pitch = sorted((t for t in targets if t['axis'] == 'pitch'), key=lambda t: t['id'])
    if len(yaw) != 1 or not pitch:
        return {}
    mount, seat = yaw[0]['part'], yaw[0]['seat']
    if mount not in parts or seat is None or not re.fullmatch(r'driver|gunner:[1-8]', seat):
        return {}
    bones = trees[mount]
    if len({t['bone'] for t in targets}) != len(targets):
        return {}
    if any(t['part'] != mount or t['seat'] != seat or t['bone'] not in bones or t['rest'] != 0
           for t in targets):
        return {}
    first = pitch[0]
    parent = bones[first['bone']]
    for other in pitch[1:]:
        same = all(other[k] == first[k] for k in ('axis_vector', 'min', 'max', 'speed'))
        if bones[other['bone']] != parent or not same:
            return {}
    while parent is not None and parent != yaw[0]['bone']:
        parent = bones[parent]
    if parent is None:
        return {}
    # Reuse the same full-yaw, through-zero pitch and constant-speed limits as role turns.
    compact = _role_seat_turns({'turns': [dict(t, part='role') for t in (yaw[0], first)]})
    return {'turns': compact, 'mounted_turns': yaw + pitch, 'parts': parts} if compact else {}


def _vehicle_aim(gameplay):
    listed = gameplay.get('turns') if isinstance(gameplay, dict) else None
    if not isinstance(listed, list):
        return {}
    mounted = [t for t in listed if isinstance(t, dict) and t.get('part', 'role') != 'role']
    if mounted and len(mounted) == len(listed):
        try:
            return _fixed_mount(gameplay)
        except (OverflowError, TypeError):
            # Numeric overflow or non-scalar speed kind in optional, untrusted mount data.
            return {}
    # Do not combine a role turn with a mounted target or choose between competing drives.
    conflicted = {t['seat'] for t in mounted if isinstance(t.get('seat'), str)}
    compact = [t for t in _role_seat_turns(gameplay) if t['seat'] not in conflicted]
    return {'turns': compact} if compact else {}


def seat_turns(gameplay):
    """One compact row per supported seat. Detailed targets stay on the vehicle row."""
    return _vehicle_aim(gameplay).get('turns', [])


def role_gameplay(role, entry):
    """(runtime row, None) for a role whose gameplay data host and client can build, else (None, reason)."""
    if role not in ROLES:
        return None, 'unknown role'
    if role in HELD_ROLES:
        return None, 'held item, never placed'
    if role in TURRET_ROLES and role not in BUILT_TURRET_ROLES:
        return None, 'turret gameplay is not built yet'
    if not isinstance(entry, dict) or not isinstance(entry.get('gameplay'), dict):
        return None, 'no gameplay data'
    # FIX(deployed-sentry-pack) #880
    # Depends on: both readers requiring a new pack opt-in. Existing packs already carry dormant sentry shapes.
    if role == 'sentry_turret' and entry['gameplay'].get('deployed_sentry') is not True:
        return None, 'turret gameplay is not built yet'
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
    rows = [_shape(shape, role) for shape in shapes]
    if any(row is None for row in rows):
        return None, 'a collision shape cannot be built at runtime'
    row = {'source_scale': scale, 'pivot': list(pivot['translation']), 'shapes': rows}
    # FIX(asset-pack-shots-only-role) #872: a role whose TA class blocks shots but not players (the vehicle pad;
    # DeadManWalking, Dec 20: "the animated parts were likely non collision. I meant the missing base") carries
    # players False, and asset_pack_shapes builds only its weapon copy. Players stand on the map's own pad base.
    # Depends on: the Map Tool writing gameplay.blocks from TA's flags (asset-pack-class-collision); a pack without
    # it keeps both copies, as before.
    blocks = entry['gameplay'].get('blocks')
    if isinstance(blocks, dict) and blocks.get('players') is False:
        row['players'] = False
    if role in VEHICLE_SEATS:
        gameplay = entry['gameplay']
        if gameplay.get('parts'):
            row.update(_vehicle_aim(gameplay))
        else:
            turns = seat_turns(gameplay)
            if turns:
                row['turns'] = turns
    elif role in BUILT_TURRET_ROLES:
        # asset-pack-starting-parts: a base turret's own turns, as gameplay.turns writes them.
        turns = role_turns(entry['gameplay'])
        if turns:
            row['turns'] = turns
    if role in BUILT_TURRET_ROLES:
        # asset-pack-starting-parts: the role's mounted parts, gameplay fields only.
        parts = role_parts(entry['gameplay'])
        if parts:
            row['parts'] = parts
    if role in OWN_RECEIVER_ROLES:
        row['receiver'] = 'template'
    # asset-pack-model-variants: each variant's own shapes (the role's scale and pivot). A variant that can't be
    # built is left out, so a placement naming it is refused rather than given the role's shapes.
    model = entry.get('model')
    listed = model.get('variants') if isinstance(model, dict) else None
    if isinstance(listed, list) and 0 < len(listed) <= MAX_VARIANTS:
        variants = {}
        for variant in listed:
            if not isinstance(variant, dict) or not variant_id(variant.get('id')) or variant['id'] in variants:
                continue
            gameplay = variant.get('gameplay')
            shapes = gameplay.get('collision') if isinstance(gameplay, dict) else None
            if not isinstance(shapes, list) or not 1 <= len(shapes) <= MAX_SHAPES_PER_ROLE:
                continue
            if role in NO_RETAIL_ROLES:
                shapes = [shape for shape in shapes if not (isinstance(shape, dict) and shape.get('kind') == 'cylinder')]
            built = [_shape(shape, role) for shape in shapes]
            if not built or any(item is None for item in built):
                continue
            own = {'shapes': built}
            blocks = gameplay.get('blocks')
            if isinstance(blocks, dict) and blocks.get('players') is False:
                own['players'] = False
            variants[variant['id']] = own
        if variants:
            row['variants'] = variants
    return row, None


# The station-origin fleet requires this verified pair. An unrelated vehicle pack
# cannot acquire another game's hull, input mapping or socket semantics.
# TA-VEH 2026.12.31.001 (Map Tool 1fffc6ee, built by asset_pack_build.py): adds the riders' sitting clips (model.rider,
# gameplay.seats[].pose), each weapon's muzzle_socket and TA's damage effect steps; meshes, skeletons, sockets and
# collision are 2026.12.29.004's. Its pack.json bytes hash to this sha256. Earlier 2026.12.29.004 (pack.json 8b7257c4)
# added Decals/ for the weapon hit materials named in pack.json; 2026.12.26.001 (pack.json
# fd4fdf34) added model.driven, model.effects and gameplay.seats; 2026.12.21.001 first wrote each bone's bind
# equal to its time-0 transform (Map Tool #460, fbx-bind-equals-time-0).
TA_VEHICLE_PACK = ('2026.12.31.001', '1e64faaf510ec9fe8be0c9c3e44bc62dca795537b7bf2d4676962968004ed4c4')
# TA-BASE 2026.12.29.004 (Map Tool 43bdfb59, built by asset_pack_build.py from a clean checkout). Its pack.json
# bytes hash to this sha256. Published to the store without an index row; the release that carries this pin lists
# it on the test index. Earlier 2026.12.26.002 (pack.json c1978433).
# FIX(ta-base-station-repin) #872: vehicles accept only this TA-BASE.
# Depends on: the client's vehicle_assets pinning the same pack.json; the test index listing TA-BASE 2026.12.29.004
# in the release that ships this pin.
TA_STATION_PACK = ('2026.12.29.004', '6ce581ca93c8f5d4c3f6ad43f0d83652e52e13f40bc5579f45ef1c206b7f958e')
VEHICLE_SEATS = {'grav_cycle': ('Seat_Driver', 'Seat_Rear'),
                 'assault_tank': ('Seat_Driver', 'Seat_Top'), 'scout_flier': ('Seat_Driver',)}


# FIX(asset-pack-flipbooks) #1070: the player gets each played flipbook's entry end times and frame textures, and
# each played sequence's flipbooks and thread, only when the pack carries them. The runtime re-checks every field the
# validator checks: a bad flipbook, flipbook row or thread drops that row alone, never the animation or the others.
# frames[k] is a 1-based index into textures (a Lua list).
# Depends on: validate_asset_pack.check_flipbooks having checked materials[].ifl and sequences before publishing.
FLIPBOOK_NAME = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}')
FLIPBOOK_ASSET = re.compile(r'/Game/Community/AssetPacks/[A-Za-z0-9_/.-]{1,400}')
FLIPBOOK_FPS = 120
FLIPBOOK_SECONDS = 600
FLIPBOOK_PARAMETERS = 8
THREAD_PRIORITY_RANGE = (-(1 << 31), (1 << 31) - 1)
SCENERY_ERRORS = (TypeError, ValueError, AttributeError, KeyError, IndexError, ArithmeticError)


def _flipbook(row, root):
    """One material slot's flipbook for the player, or None when anything in it is out of shape."""
    try:
        ifl = row['ifl']
        fps = ifl['fps']
        if (type(row['slot']) is not int or type(fps) is not int or not 1 <= fps <= FLIPBOOK_FPS
                or ifl.get('missing_frames') or not isinstance(ifl['parameter'], list)
                or not 1 <= len(ifl['parameter']) <= FLIPBOOK_PARAMETERS
                or len(set(map(repr, ifl['parameter']))) != len(ifl['parameter'])
                or not all(isinstance(name, str) and FLIPBOOK_NAME.fullmatch(name) for name in ifl['parameter'])):
            return None
        assets = {}
        for frame in ifl['unique_frames']:
            asset = frame['asset']
            if (not isinstance(asset, str) or not FLIPBOOK_ASSET.fullmatch(asset) or '..' in asset
                    or not asset.startswith(root + '/')):
                return None
            assets[frame['texture']] = asset
        textures = list(dict.fromkeys(assets.values()))
        tick, ends, frames = 0, [], []
        for frame in ifl['frames']:
            hold = frame['duration_frames']
            if type(hold) is not int or hold < 1:
                return None
            tick += hold
            # Checked before dividing, so the end times stay small; ArithmeticError is the backstop.
            if tick > fps * FLIPBOOK_SECONDS:
                return None
            ends.append(tick / fps)
            frames.append(textures.index(assets[frame['texture']]) + 1)
        if not frames or tick != ifl['total_ticks']:
            return None
        return dict(slot=row['slot'], parameters=list(ifl['parameter']), textures=textures, ends=ends,
                    frames=frames, total=tick / fps)
    except SCENERY_ERRORS:
        return None


def _scenery_flipbooks(model, played, sequences):
    """The player's flipbooks: one per material slot that a played sequence's flipbooks list.

    A list with a missing frame image isn't animated: its slot keeps entry 0."""
    wanted = {slot for name in played for slot in (_scenery_sequence(sequences[name]).get('flipbooks') or {})
              .get('slots', ())}
    mesh = model.get('mesh')
    root = '/'.join(mesh.split('/')[:6]) if isinstance(mesh, str) and FLIPBOOK_ASSET.fullmatch(mesh) else None
    out = []
    for row in model.get('materials') or ():
        if not root or not isinstance(row, dict) or 'ifl' not in row or row.get('slot') not in wanted:
            continue
        book = _flipbook(row, root)
        if book:
            out.append(book)
    return sorted(out, key=lambda row: row['slot'])


# FIX(asset-pack-part-visibility) #1086: the player gets each object's default visibility and bone, and each played
# sequence's per-keyframe values, re-checked here: a bad row drops alone, and a pack without them plays as before.
# Depends on: validate_asset_pack.check_visibility having checked them before publishing.
VISIBILITY_PARTS = 256


def _share(value):
    return finite(value, 1) and value >= 0


def _scenery_defaults(model, bones):
    """[{object, bone, vis}] for every object of model.default_visibility in shape, or []."""
    rows = model.get('default_visibility')
    if not isinstance(rows, list) or len(rows) > VISIBILITY_PARTS:
        return []
    out, seen = [], set()
    for row in rows:
        try:
            if (type(row['object']) is int and row['object'] >= 0 and row['object'] not in seen
                    and isinstance(row['bone'], str) and row['bone'] in bones and _share(row['vis'])):
                seen.add(row['object'])
                out.append(dict(object=row['object'], bone=row['bone'], vis=float(row['vis'])))
        except SCENERY_ERRORS:
            pass
    return out


def _scenery_part_values(row, objects):
    """One sequence's {cyclic, keyframes, parts=[{object, vis}]} for objects with a default, or None."""
    try:
        visibility = row['visibility']
        keyframes, cyclic, parts = visibility['keyframes'], visibility['cyclic'], visibility['parts']
        # One value per keyframe and keyframes equal to the sequence's frames bound the lists.
        if (type(keyframes) is not int or keyframes < 1 or keyframes != row.get('frames')
                or type(cyclic) is not bool or not isinstance(parts, list) or len(parts) > VISIBILITY_PARTS):
            return None
        out = []
        for part in parts:
            try:
                values = part['vis']
                if (type(part['object']) is int and objects.get(part['object']) == part['bone']
                        and part['object'] not in {have['object'] for have in out} and isinstance(values, list)
                        and len(values) == keyframes and all(_share(value) for value in values)):
                    out.append(dict(object=part['object'], vis=[float(value) for value in values]))
            except SCENERY_ERRORS:
                pass
        return dict(cyclic=cyclic, keyframes=keyframes, parts=out) if out else None
    except SCENERY_ERRORS:
        return None


def _scenery_sequence(row, objects=None):
    out = dict(name=row['name'], asset=row['asset'], length=float(row['length']), rate=float(row.get('rate', 1.0)))
    if objects:
        visibility = _scenery_part_values(row, objects)
        if visibility:
            out['visibility'] = visibility
    flipbooks, thread = row.get('flipbooks'), row.get('thread')
    try:
        slots, start = flipbooks['slots'], flipbooks['start']
        if (isinstance(slots, list) and slots and all(type(slot) is int for slot in slots)
                and type(start) in (int, float) and math.isfinite(start) and 0 <= start <= FLIPBOOK_SECONDS):
            out['flipbooks'] = dict(slots=list(slots), start=float(start))
    except SCENERY_ERRORS:
        pass
    try:
        if (type(thread['priority']) is int
                and THREAD_PRIORITY_RANGE[0] <= thread['priority'] <= THREAD_PRIORITY_RANGE[1]
                and type(thread['blend']) is bool and isinstance(thread['name'], str)
                and FLIPBOOK_NAME.fullmatch(thread['name'])):
            out['thread'] = dict(name=thread['name'], priority=thread['priority'], blend=thread['blend'])
    except SCENERY_ERRORS:
        pass
    return out


def _scenery_hold(hold):
    """A trigger's checked hold for the player: a random position, held for its seconds (#1096)."""
    if (isinstance(hold, dict) and hold.get('at') == 'random' and finite(hold.get('seconds'))
            and 0 < hold['seconds'] <= 60):
        return {'at': 'random', 'seconds': float(hold['seconds'])}
    raise AssetPackError('A trigger holds a random position for above 0 to 60 s.')


def _scenery_delay(delay):
    """A trigger's checked delay for the player, in seconds: above 0, up to 60 (T3BackEndServer#1330)."""
    if finite(delay, 60) and delay > 0:
        return delay
    raise AssetPackError('A trigger waits above 0 to 60 s before it plays.')


def _scenery_animation(entry):
    """The client player's part of a station or pad's model.animation (#889, T3FrontEndClient#638), or None.

    Animation is art: anything missing or malformed leaves the static model, never the vehicles off."""
    # FIX(asset-pack-scenery-animation) #889: the station and pad play TA's own sequences for every viewer.
    # Depends on: validate_asset_pack.check_animation having checked model.animation before publishing.
    try:
        animation = entry['model']['animation']
        rest = animation['states']['rest']
        sequences = {row['name']: row for row in animation['sequences']}
        # FIX(asset-pack-trigger-reverse) #1070: direction and resume reach the client player only when the pack
        # carries them, so a pack without them plays exactly as before.
        # Depends on: validate_asset_pack.check_animation having checked both before publishing.
        triggers = [dict(event=row['event'], play=row['play'],
                         **{key: row[key] for key in ('spin', 'direction', 'resume') if key in row},
                         **({'hold': _scenery_hold(row['hold'])} if 'hold' in row else {}),
                         # FIX(asset-pack-trigger-delay) T3BackEndServer#1330: delay reaches the client player only
                         # when the row has it, so a row without it is passed on exactly as before.
                         # Depends on: validate_asset_pack.check_animation having checked delay before publishing.
                         **({'delay': _scenery_delay(row['delay'])} if 'delay' in row else {}))
                    for row in animation['triggers']]
        if any(row.get('direction', 'forward') not in ('forward', 'reverse')
               or type(row.get('resume', False)) is not bool for row in triggers):
            raise AssetPackError('A trigger plays forward or reverse, and resume is true or false.')
        played = {rest, *(row['play'] for row in triggers)}
        out = dict(bones=list(animation['bones']), rest=rest, rest_pose=sequences[rest]['poses']['first'],
                   sequences=[dict(name=name, asset=sequences[name]['asset'], length=float(sequences[name]['length']),
                                   rate=float(sequences[name].get('rate', 1.0))) for name in sorted(played)],
                   triggers=triggers,
                   spins=[dict(bone=row['bone'], axis=list(row['axis']), degrees_per_second=row['degrees_per_second'],
                               spin_up=row['spin_up'], spin_down=row['spin_down'])
                          for row in animation.get('controls', ()) if row.get('kind') == 'spin'])
        if any(row['event'] in ('use_enter', 'use_leave') for row in triggers):
            # TA's own touch cylinder starts and ends a station's use; the host builds no collision from it.
            use = next(shape for shape in entry['gameplay']['collision'] if shape.get('kind') == 'cylinder')
            out['use'] = dict(centre=list(use['centre']), radius=use['radius'], half_height=use['half_height'])
        if (len(out['rest_pose']) != len(out['bones']) or not all(vector(row) for row in out['rest_pose'])
                or not all(vector(row['axis']) for row in out['spins'])):
            return None
        lua_value(out)
        try:
            defaults = _scenery_defaults(entry['model'], {bone for bone in out['bones'] if isinstance(bone, str)})
            objects = {row['object']: row['bone'] for row in defaults}
            timed = [_scenery_sequence(sequences[name], objects) for name in sorted(played)]
            flipbooks = _scenery_flipbooks(entry['model'], played, sequences)
            extra = dict(sequences=timed, **({'flipbooks': flipbooks} if flipbooks else {}))
            if defaults:
                extra['parts'] = defaults
                cutoff = animation.get('visibility_cutoff')
                extra['visibility_cutoff'] = (float(cutoff['value']) if isinstance(cutoff, dict)
                                              and _share(cutoff.get('value')) and cutoff['value'] < 1 else 0.0)
                jump = animation.get('visibility_jump')
                if isinstance(jump, dict) and _share(jump.get('value')) and jump['value'] < 1:
                    extra['visibility_jump'] = float(jump['value'])
            # FIX(asset-pack-scenery-loop) #1083: a rest the source loops for as long as the object exists (T2's
            # cyclic Power) reaches the player as loop, only when the pack says so.
            # Depends on: validate_asset_pack.check_animation checking states.loop and refusing to reverse it.
            if animation['states'].get('loop') is True:
                extra['loop'] = True
            # FIX(asset-pack-hold) #1096: a rest held at its first frame reaches the player only when the pack says so;
            # a bad one drops only itself.
            # Depends on: validate_asset_pack.check_animation refusing a held rest that loops or has a rate.
            rest_hold = animation['states'].get('hold')
            if (isinstance(rest_hold, dict) and rest_hold.get('at') == 'first' and 'loop' not in extra
                    and 'rate' not in animation):
                extra['rest_hold'] = 'first'
            lua_value(extra)
            out.update(extra)
        except SCENERY_ERRORS + (AssetPackError,):
            pass
        return out
    except (TypeError, ValueError, AttributeError, KeyError, StopIteration, AssetPackError):
        return None


# FIX(vehicle-rider-seat) T3BackEndServer#1288, #1121: each seat's place in the model's own space (source units): the
# seat bone's chain from the skeleton's root in reference pose, then the socket, then the pack's seat offset (TA's
# SeatOffset, in the socket's frame), with whether the source draws the rider there (TA's bSeatVisible). The host parks
# the rider's body on the hull's own capsule at this place, so every Starter draws it on the seat.
# Depends on: gameplay.skeleton rows in reference pose naming their parent (validate_asset_pack.check_tree); Unreal's
# FRotator and FQuat conventions, as asset_pack_shapes.lua rotator_quat, quat_mul and rotate; vehicle_model.lua
# seatPlace() turning the place onto the capsule as spawnVisual() hangs the model there.
def _rotator_quat(r):
    half = math.radians(.5)
    sp, cp = math.sin(r[0]*half), math.cos(r[0]*half)
    sy, cy = math.sin(r[1]*half), math.cos(r[1]*half)
    sr, cr = math.sin(r[2]*half), math.cos(r[2]*half)
    return (cr*sp*sy-sr*cp*cy, -cr*sp*cy-sr*cp*sy, cr*cp*sy-sr*sp*cy, cr*cp*cy+sr*sp*sy)


def _quat_mul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw*bx+ax*bw+ay*bz-az*by, aw*by-ax*bz+ay*bw+az*bx, aw*bz+ax*by-ay*bx+az*bw, aw*bw-ax*bx-ay*by-az*bz)


def _rotate(q, v):
    x, y, z, w = q
    tx, ty, tz = 2*(y*v[2]-z*v[1]), 2*(z*v[0]-x*v[2]), 2*(x*v[1]-y*v[0])
    return (v[0]+w*tx+(y*tz-z*ty), v[1]+w*ty+(z*tx-x*tz), v[2]+w*tz+(x*ty-y*tx))


def _quat_rotator(q):
    """Unreal's FQuat::Rotator: (pitch, yaw, roll) in degrees."""
    x, y, z, w = q
    singularity = z*x-w*y
    yaw = math.degrees(math.atan2(2*(w*z+x*y), 1-2*(y*y+z*z)))
    if singularity < -0.4999995:
        return (-90.0, yaw, (-yaw-2*math.degrees(math.atan2(x, w))+180) % 360-180)
    if singularity > 0.4999995:
        return (90.0, yaw, (yaw-2*math.degrees(math.atan2(x, w))+180) % 360-180)
    return (math.degrees(math.asin(2*singularity)), yaw,
            math.degrees(math.atan2(-2*(w*x+y*z), 1-2*(x*x+y*y))))


def _seat_place(gameplay, socket, row):
    """{location, rotation} of one seat in model space, or ValueError."""
    bones = {bone['name']: bone for bone in gameplay['skeleton']}
    chain, name = [], socket['bone']
    while name is not None:
        if name in (bone['name'] for bone in chain) or len(chain) > 64:
            raise ValueError('The seat bone has no root.')
        chain.append(bones[name])
        name = bones[name]['parent']
    frames = [*reversed(chain), socket]
    offset = row.get('offset', [0.0, 0.0, 0.0]) if row else [0.0, 0.0, 0.0]
    if not vector(offset) or not all(vector(f['location']) and vector(f['rotation'], limit=360) for f in frames):
        raise ValueError('A seat frame is not a vector.')
    # Innermost first: the offset in the socket's frame, then out through each parent to the model.
    point, turn = tuple(float(n) for n in offset), (0.0, 0.0, 0.0, 1.0)
    for frame in reversed(frames):
        q = _rotator_quat(frame['rotation'])
        point = tuple(a+b for a, b in zip(_rotate(q, point), frame['location']))
        turn = _quat_mul(q, turn)
    return dict(location=[round(n, 4) for n in point], rotation=[round(n, 4) for n in _quat_rotator(turn)])


# FIX(vehicle-rider-pose) T3BackEndServer#1452 #1121: a seat whose pack row carries sitting clips in the format the
# runtime reads (Tribes3MapTool#886, pose.format 'milf-rider-1') and that the source draws gets a rider block: where
# the rider's mesh origin goes, in model space (the seat bone's chain in reference pose, then pose.place.offset in the
# bone's frame; never the socket's own offset or turn, which lifts the Grav Cycle's rear rider about 3.4 m), the clips
# to play and the checks the body must pass first (model.rider: the player bones' rest places and the clips' scale).
# Anything else, or anything out of shape, gives None: the seat stays as today, place and pose both.
# Depends on: the same gameplay.skeleton fold as _seat_place; Tribes3MapTool's asset_pack_rider.py writing pose.place
# {on: bone, origin: mesh, offset}, sets[] with clips[] {asset, at.flat, when} and model.rider {format, cm_per_unit,
# faces, rest[{bone, position}]}.
RIDER_FORMAT = 'milf-rider-1'
# FIX(vehicle-rider-facing) T3BackEndServer#1452: the clips are on the player mesh, which faces +Y (model.rider.faces;
# Tribes3MapTool rider_pose.py TO_PLAYER turns the source's +X clip 90 degrees of yaw onto it). The mesh goes on the
# seat bone turned back by that yaw in the bone's own frame, so the rider's front is the bone's +X (the hull's nose)
# on a tilted seat too. Without it every rider sat turned 90 degrees to the right (.005, DeadManWalking, Jan 1).
# Depends on: _rider_check() accepting faces '+Y' only; vehicle_model.lua riderCapsule() taking the rider rotation as
# the mesh's and removing the character's own base mesh turn.
RIDER_FACES = {'+Y': (0.0, -90.0, 0.0)}


def _rider_clip(raw):
    """One clip as the runtime plays it, or None."""
    if not isinstance(raw, dict):
        return None
    asset, at = raw.get('asset'), raw.get('at')
    flat = at.get('flat') if isinstance(at, dict) else None
    if (not isinstance(asset, str) or not asset.startswith('/Game/') or '.' in asset or len(asset) > 256
            or type(flat) not in (int, float) or not 0 <= flat <= 60):
        return None
    when = raw.get('when')
    if when is not None and not isinstance(when, dict):
        return None
    return dict(asset=asset, at=float(flat), **({'when': dict(when)} if when else {}))


def _rider_sets(pose):
    """pose.sets as [{armor, team, clips}] (armor 2 = heavy, team 0/1 as the source's; None = any), or None."""
    out = []
    for row in pose.get('sets') if isinstance(pose.get('sets'), list) else ():
        if not isinstance(row, dict):
            return None
        armor, team = row.get('armor_type'), row.get('team_type')
        if armor not in (None, 0, 1, 2) or team not in (None, 0, 1) or type(armor) is bool or type(team) is bool:
            return None
        clips = [_rider_clip(clip) for clip in row.get('clips') or ()]
        if not clips or None in clips or not any('when' not in clip for clip in clips):
            return None
        out.append(dict(armor=armor, team=team, clips=clips))
    return out or None


def _rider_check(model):
    """model.rider's checks: {scale, rest: [{bone, position}]}, or None."""
    rider = model.get('rider') if isinstance(model, dict) else None
    if not isinstance(rider, dict) or rider.get('format') != RIDER_FORMAT or rider.get('faces') != '+Y':
        return None
    scale, rest = rider.get('cm_per_unit'), rider.get('rest')
    if type(scale) not in (int, float) or not 0 < scale < 100 or not isinstance(rest, list) or not 3 <= len(rest) <= 64:
        return None
    bones = []
    for row in rest:
        if (not isinstance(row, dict) or not isinstance(row.get('bone'), str) or not row['bone'].isidentifier()
                or not vector(row.get('position'))):
            return None
        bones.append(dict(bone=row['bone'], position=[float(n) for n in row['position']]))
    return dict(scale=float(scale), rest=bones)


def _rider(gameplay, model, socket, row):
    """The seat's rider block {location, rotation, sets, check} in model space, or None (the seat stays as today)."""
    pose = row.get('pose') if isinstance(row, dict) else None
    if not (isinstance(pose, dict) and pose.get('format') == RIDER_FORMAT and row.get('visible') is True):
        return None
    place, sets, check = pose.get('place'), _rider_sets(pose), _rider_check(model)
    if (not isinstance(place, dict) or place.get('on') != 'bone' or place.get('origin') != 'mesh'
            or not vector(place.get('offset')) or sets is None or check is None):
        return None
    # The bone itself as the socket: no offset, no turn of its own.
    at = _seat_place(gameplay, dict(bone=socket['bone'], location=[0.0, 0.0, 0.0], rotation=[0.0, 0.0, 0.0]),
                     dict(offset=place['offset']))
    # vehicle-rider-facing: the mesh's turn is the bone's, then the mesh's facing undone in the bone's frame (+Y, the
    # only facing _rider_check() accepts).
    turn = _quat_mul(_rotator_quat(at['rotation']), _rotator_quat(RIDER_FACES['+Y']))
    rotation = [round(n, 4) + 0.0 for n in _quat_rotator(turn)]
    return dict(location=at['location'], rotation=rotation, sets=sets, check=check)

def _seat_rows(gameplay):
    """gameplay.seats keyed by socket: {visible, offset} as the pack gives them; a bad row is left out."""
    found = {}
    for row in gameplay.get('seats') or () if isinstance(gameplay.get('seats'), list) else ():
        if (isinstance(row, dict) and isinstance(row.get('socket'), str) and type(row.get('visible')) is bool
                and vector(row.get('offset', [0.0, 0.0, 0.0])) and row['socket'] not in found):
            found[row['socket']] = row
    return found


# FIX(vehicle-pad-fleet) T3FrontEndClient#258, T3FrontEndClient#785, T3BackEndServer#1070.
# Depends on: verified BASE and VEH descriptors, pad_origin spawns, connected skeletons and gameplay.seats.
# The published station-origin pair above keeps its exact pin and layout. Never borrow its mounts or seat offsets.
PAD_FLEET = frozenset({'T2-BASE', 'T2-VEH'})


def vehicle_session(announcement):
    """Whether the exact Direct target needs the vehicle preparation and private action relay."""
    ids = tuple(row['id'] for row in (announcement or {}).get('packs', ()))
    return 'TA-VEH' in ids or (len(ids) == 2 and set(ids) == PAD_FLEET)


def _bounds(points):
    limits = [(min(axis), max(axis)) for axis in zip(*points)]
    return ([.5 * (a + b) for a, b in limits], [.5 * (b - a) for a, b in limits])


def _flight_box(hull, scale):
    # The mobile sweep and its replicated projectile queries use the same oriented boxes. Bound each
    # convex piece separately, not the entire craft. Source +X forward becomes flight-body +Y forward.
    centre, half = _bounds(hull['vertices'])
    if not vector(centre, limit=10000 / scale) or not vector(half, limit=10000 / scale) or min(half) <= 0:
        raise ValueError('Invalid vehicle bounds.')
    return dict(kind='box', centre=[-centre[1], centre[0], centre[2]],
                half_extent=[half[1], half[0], half[2]], rotation=[0, 0, 0])


def _pad_touch(station):
    # Touch is a proximity test only. Leave the station's actual convex collision unchanged.
    points = [v for hull in station['shapes'] for v in hull['vertices']]
    centre, half = _bounds(points)
    radius = max(math.hypot(x - centre[0], y - centre[1]) for x, y, _ in points)
    return dict(kind='cylinder', centre=centre, radius=radius, half_height=half[2], rotation=[0, 0, 0])


def _fleet_spec(entry, role, root, scale):
    model = entry['model']
    paints = sorted(model['materials'], key=lambda p: p['slot'])
    if (model.get('mesh_kind') != 'skeletal' or not 1 <= len(paints) <= 256
            or any(type(p['slot']) is not int or p['slot'] != i for i, p in enumerate(paints))
            or not finite(scale, limit=1000) or scale <= 0):
        raise ValueError('Invalid fleet model.')
    spec = dict(role=role, mesh=model['mesh'], scale=scale, paints=[p['instance'] for p in paints])
    for path in [spec['mesh'], *spec['paints']]:
        if not re.fullmatch(re.escape(root) + r'/[A-Za-z0-9_]+/[A-Za-z0-9_]+', path):
            raise ValueError('Foreign fleet asset.')
    return spec


def _fleet_clip(entry, root):
    result = _scenery_animation(entry)
    if result and all(isinstance(clip['asset'], str) and
                      re.fullmatch(re.escape(root) + r'/[A-Za-z0-9_]+/[A-Za-z0-9_]+', clip['asset'])
                      for clip in result['sequences']):
        return result


def _pad_choice(entry, role, spec, spawn):
    gameplay = entry['gameplay']
    seats = _seat_rows(gameplay)
    # The writer matches socket names case-insensitively, keeping each model's original spelling.
    sockets = {s['name'].casefold(): s for s in entry['model']['sockets']}
    keys = VEHICLE_SEATS[role][:1] if role == 'grav_cycle' else VEHICLE_SEATS[role]
    if (not _mount_tree(gameplay['skeleton']) or len(sockets) != len(entry['model']['sockets'])
            or len(seats) != len(gameplay['seats']) or len(seats) != len(keys)):
        raise ValueError('Ambiguous fleet seat.')
    places = {}
    for n, key in enumerate(keys):
        socket = sockets[f'mount{n}']
        name = socket['name']
        # The shared rider protocol names the slot. The actual socket and place come from this model.
        places[key] = dict(name=key, bone='Driver' if n == 0 else 'Passenger', socket=name,
                           location=socket['location'], rotation=socket['rotation'],
                           place=_seat_place(gameplay, socket, seats[name]), visible=seats[name]['visible'])
    rotation = spawn['rotation']
    if (not vector(spawn['location']) or not vector(rotation, limit=360) or rotation[0] != 0
            or (rotation[2] != 0 and rotation != [0, 0, 180])):
        raise ValueError('Invalid pad spawn.')
    # Earlier pad_origin exports put the documented half-turn in the last component.
    return dict(spec=spec, seats=places, eye=_seat_place(gameplay, sockets['eye'], None),
                offset=spawn['location'], yaw=rotation[1] or rotation[2])


def _pad_fleet(docs, rows):
    try:
        base = docs['T2-BASE'][2]
        hulls = docs['T2-VEH'][2]
        spawn = base['roles']['vehicle_pad']['gameplay']['spawn']
        offsets = {v['vehicle']: v for v in spawn['vehicles']}
        if (spawn['relative_to']['value'] != 'pad_origin' or set(offsets) != set(VEHICLE_SEATS)
                or len(offsets) != len(spawn['vehicles'])):
            raise ValueError('Incomplete pad choices.')
        choices, scenery = [], {}
        touch = _pad_touch(rows['roles']['vehicle_station'])
        for role in (*VEHICLE_SEATS, 'vehicle_station', 'vehicle_pad'):
            row = rows['roles'][role]
            document = hulls if role in VEHICLE_SEATS else base
            root = '/Game/Community/AssetPacks/' + document['pack'].replace('-', '/')
            if row['pack'] != document['pack'] or document.get('asset_root') != root:
                raise ValueError('Wrong fleet owner.')
            entry = document['roles'][role]
            spec = _fleet_spec(entry, role, root, row['source_scale'] * rows['cm_per_unit'])
            spec['pack'] = row['pack']
            if role not in VEHICLE_SEATS:
                if role == 'vehicle_station':
                    entry = dict(entry, gameplay=dict(entry['gameplay'], collision=[touch]))
                animation = _fleet_clip(entry, root)
                if animation:
                    spec['animation'] = animation
                scenery[role] = spec
                continue
            spec['forward_x'] = True
            choice = _pad_choice(entry, role, spec, offsets[role])
            row['forward_x'] = True
            row['driver_only'] = len(choice['seats']) == 1
            row['shapes'] = [_flight_box(hull, spec['scale']) for hull in row['shapes']]
            if role == 'scout_flier':
                bores = _vehicle_bores(entry['gameplay'])
                if bores:
                    row['bores'] = bores
            choices.append(choice)
        # The writer may include scenery or future hulls which the pad never offers.
        for role, row in list(rows['roles'].items()):
            if row['pack'] == hulls['pack'] and role not in VEHICLE_SEATS:
                del rows['roles'][role]
                rows['retail'][role] = 'no pad spawn'
        station = rows['roles']['vehicle_station']
        rows['vehicles'] = dict(choices=choices, scenery=scenery, rule_cm=1.92, pack=hulls['pack'], sha256=docs[hulls['pack']][1],
                                touch=dict(source_scale=station['source_scale'], pivot=station['pivot'], shapes=[touch]))
        lua_value(rows['vehicles'])
    except (TypeError, ValueError, AttributeError, KeyError, ArithmeticError, IndexError) as exc:
        raise AssetPackError('The pad fleet needs matching station, pad, hull, seat and Eye data.') from exc


def _vehicle_bores(gameplay):
    """Fold two fixed driver barrels into X-forward model space, in launch order.

    The launch record has no weapon selector. Never reinterpret a second
    weapon, a movable turret or a swappable part as an alternating barrel.
    """
    try:
        muzzles, parts = gameplay['muzzles'], role_parts(gameplay)
        if (not isinstance(muzzles, list) or len(muzzles) != 2 or gameplay.get('turns')
                or not _mount_tree(gameplay['skeleton']) or len(parts) != len(gameplay['parts'])
                or len({m['part'] for m in muzzles}) != len(muzzles)):
            return []
        raw = {p['id']: p for p in gameplay['parts']}
        bores = []
        for muzzle in muzzles:
            part, child = parts[muzzle['part']], raw[muzzle['part']]
            if (muzzle['seat'] != 'driver' or type(muzzle['weapon']) is not int or muzzle['weapon'] != 0
                    or part['parent'] != 'role' or part['swap_group'] or part['turn_speed']
                    or not _mount_tree(child['skeleton']) or not child.get('fires')):
                return []
            def socket(name):
                return dict(bone=name, location=[0, 0, 0], rotation=[0, 0, 0])

            # Same as vehicle_nozzles.mount: parent * offset * inverse(child) * muzzle.
            parent = _seat_place(gameplay, socket(part['parent_socket']), None)
            tip = _seat_place(child, muzzle, None)
            point, turn = tip['location'], _rotator_quat(tip['rotation'])
            if part['child_socket']:
                origin = _seat_place(child, socket(part['child_socket']), None)
                x, y, z, w = _rotator_quat(origin['rotation'])
                inverse = (-x, -y, -z, w)
                point = _rotate(inverse, [a-b for a, b in zip(point, origin['location'])])
                turn = _quat_mul(inverse, turn)
            for frame in (part['offset'], parent):
                q = _rotator_quat(frame['rotation'])
                point = [a+b for a, b in zip(_rotate(q, point), frame['location'])]
                turn = _quat_mul(q, turn)
            if not vector(point):
                return []
            bores.append(dict(location=point, direction=list(_rotate(turn, (1, 0, 0)))))
        return bores
    except (KeyError, TypeError, AttributeError, ValueError, ArithmeticError):
        return []


def _vehicle_options(packs, rows):
    docs = {i: (v, sha, d) for i, v, sha, d in packs}
    if len(packs) == 2 and docs.keys() == PAD_FLEET:
        return _pad_fleet(docs, rows)
    if docs.get('TA-VEH', ())[:2] != TA_VEHICLE_PACK:
        return
    if docs.get('TA-BASE', ())[:2] != TA_STATION_PACK:
        raise AssetPackError('TA-VEH needs the matching TA-BASE station and pad.')
    try:
        options = []
        scenery = {}
        station = docs['TA-BASE'][2]['roles']['vehicle_station']['gameplay']['spawn']
        offsets = {v['vehicle']: v['location'] for v in station['vehicles']}
        for role in (*VEHICLE_SEATS, 'vehicle_station', 'vehicle_pad'):
            ident = 'TA-VEH' if role in VEHICLE_SEATS else 'TA-BASE'
            row = rows['roles'][role]
            if row['pack'] != ident:
                raise AssetPackError('Another asset pack owns a required vehicle role.')
            model = docs[ident][2]['roles'][role]['model']
            paints = sorted(model['materials'], key=lambda item: item['slot'])
            spec = dict(role=role, mesh=model['mesh'], scale=row['source_scale'] * rows['cm_per_unit'],
                        paints=[item['instance'] for item in paints])
            if role not in VEHICLE_SEATS:
                animation = _scenery_animation(docs[ident][2]['roles'][role])
                if animation is not None:
                    spec['animation'] = animation
                scenery[role] = spec
                continue
            sockets = {v['name']: v for v in model['sockets']}
            gameplay = docs[ident][2]['roles'][role]['gameplay']
            # vehicle-rider-seat: a seat the pack doesn't describe is hidden, with no offset (#1121): no rider is drawn
            # standing through a vehicle until the pack says where and whether the source draws one.
            described = _seat_rows(gameplay)
            seats = {name: {'name': name, 'bone': sockets[name]['bone'],
                            'location': sockets[name]['location'], 'rotation': sockets[name]['rotation'],
                            'place': _seat_place(gameplay, sockets[name], described.get(name)),
                            'visible': described.get(name, {}).get('visible', False)}
                     for name in VEHICLE_SEATS[role]}
            # vehicle-rider-pose (#1452): a seat with clips the runtime reads also says where its rider sits.
            for name, seat in seats.items():
                rider = _rider(gameplay, model, sockets[name], described.get(name))
                if rider is not None:
                    seat['rider'] = rider
            options.append(dict(spec=spec, seats=seats, offset=offsets[role]))
        # FIX(vehicle-station-touch) #991: TA's own touch cylinder of the station starts its use (TrVehicleStation's
        # Touch): the host's one user and the Starter's stop and menu read the same shape. Nothing collides with it.
        # Depends on: vehicle_runtime.lua placing it with the station role's source_scale and pivot (world_shapes).
        use = next(shape for shape in docs['TA-BASE'][2]['roles']['vehicle_station']['gameplay']['collision']
                   if isinstance(shape, dict) and shape.get('kind') == 'cylinder')
        touch = _shape(use, cylinder=True)
        if touch is None:
            raise ValueError('The station has no usable touch cylinder.')
        station_row = rows['roles']['vehicle_station']
        rows['vehicles'] = dict(choices=options, scenery=scenery,
                                touch=dict(source_scale=station_row['source_scale'], pivot=list(station_row['pivot']),
                                           shapes=[touch]))
    except (TypeError, ValueError, AttributeError, KeyError, StopIteration) as exc:
        raise AssetPackError('The TA vehicle and station data are incomplete.') from exc


# FIX(generator-panel-events) T3BackEndServer#857, T3FrontEndClient#641
# Depends on: source citations in a versioned generator model and the five named panel boxes.
def panel_response(document, entry):
    """Optional metadata. Never derive a response from a total health reading or a game name."""
    try:
        data = entry['model']['panel_response']
        numbers = ('source_health', 'max_morph_damage', 'spread_divisor', 'restore_speed', 'shield_fraction')
        if set(data) != {*numbers, 'source_sha256', 'citations'}:
            return None
        refs = data['citations']
        if (set(refs) != {'hit', 'repair', 'all', 'threshold', 'curve'}
                or not all(isinstance(v, str) and 0 < len(v.strip()) <= 512 for v in refs.values())):
            return None
        sha = data['source_sha256']
        if not SHA256.fullmatch(sha) or not any(src['sha256'] == sha for src in document['sources']):
            return None
        if not all(finite(data[k]) and data[k] > 0 for k in numbers[:-1]):
            return None
        if not finite(data['shield_fraction'], 1) or data['shield_fraction'] <= 0:
            return None
        bones = {s.get('bone') for s in entry['gameplay']['collision'] if s['kind'] == 'box'}
        if not {'Top', 'Front', 'back', 'Left', 'Right'} <= bones:
            return None
        return {key: data[key] for key in numbers}
    except (AttributeError, KeyError, OverflowError, TypeError):
        return None


def runtime_rows(packs, units_per_metre):
    """Runtime data for one map: {cm_per_unit, packs, roles, retail}.

    ``packs`` is a list of (pack id, version, sha256, document) in the map's order. The first pack that
    carries a role wins. Roles a pack lacks, or carries but cannot be built, are listed in ``retail`` with
    the reason, so that role stays fully retail for everyone ("Fallback")."""
    if not finite(units_per_metre) or not MIN_UNITS_PER_METRE <= units_per_metre <= MAX_UNITS_PER_METRE:
        raise AssetPackError('source_units_per_metre is out of range.')
    packs = tuple(packs)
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
            if role == 'generator' and (response := panel_response(document, entries[role])):
                roles[role]['panel_response'] = response
    rows = {'cm_per_unit': 100.0 / units_per_metre, 'packs': listed, 'roles': roles, 'retail': retail}
    _vehicle_options(packs, rows)
    return rows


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
