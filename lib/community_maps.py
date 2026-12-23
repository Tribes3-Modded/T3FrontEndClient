"""Canonical map identities; availability comes from each verified package."""
from dataclasses import dataclass
import json
from pathlib import PurePosixPath
import re


# Boundary mutators (#115, T3FrontEndClient#46 item 10). Settings and per-game defaults:
# docs/BOUNDARY_LAYER.md. A map or lobby may set any subset; unset keys keep the map's behaviour.
BOUNDARY_CHOICES = {
    'mode': ('ignore', 'block', 'flag_only', 'damage'),
    'flag_rule': ('drop', 'return_after', 'throw_home', 'none'),
    'vehicles': ('ignore', 'destroy'),
}

# Radar and power on a map without radar sensors or generators (DeadManWalking, Dec 9; Map Tool radar_power.py).
# map.json "mutators" states the facts at export: {"radar": {"sensors": N, "without_sensors"?: state},
# "power": {"generators": N, "without_generators"?: state}}, counted over both teams. A map maker may also choose
# per mode in map.json "modes" (radar_without_sensors / power_without_generators), and the lobby may override
# both, as lobby mutators carried with the boundary ones. A choice applies only when the count is 0; missing facts
# (older exports) keep the host's earlier behaviour. Highest first: lobby, the map's mode entry, the map, the
# match mode's default, then the system default: radar online, equipment powered.
RADAR_STATES = ('online', 'offline', 'hidden')  # "hidden": no minimap at all (hide_minimap)
POWER_STATES = ('powered', 'unpowered')
BASE_POWER_CHOICES = {'radar_without_sensors': RADAR_STATES, 'power_without_generators': POWER_STATES}
BASE_POWER_DEFAULTS = {'radar_without_sensors': 'online', 'power_without_generators': 'powered'}
MAX_EQUIPMENT_COUNT = 1000
# FIX(force-field-lobby-rules) #995: the lobby may override who passes every force field and whether shots pass,
# carried with the boundary mutators like the base power choices. Left out, each field keeps its own map row (TA's
# team blocker: own team passes, shots blocked; T2 fields: their own access type, shots pass), so a host or Starter
# without the setting plays as before. Shot values a host can't build on collision channels yet (only one team's
# shots, splash) are listed in docs/GAME_PRESETS.md and refused here.
# Depends on: match_roster writing the choices as matchForceFields and powered_shields.lua reading them as env.rules.
# FIX(force-field-flag-block) #1001 [MUST STAY ACTIVE]: force_field_flags, whether a thrown or dropped
# flag passes a powered field; every game's value is 'blocked'.
# Depends on: the host's powered_shields.lua reading rules.flags, and the client's lobby field offering these values.
# FIX(force-field-deployable-block) #1004 [MUST STAY ACTIVE]: force_field_deployables, whether a
# deployable may be placed through or into a powered field; every game's value is 'blocked'.
# Depends on: the host's powered_shields.lua reading rules.deployables, and the client's lobby field offering these values.
FORCE_FIELD_CHOICES = {'force_field_players': ('team', 'enemy', 'none', 'all'), 'force_field_shots': ('all', 'none'),
                       'force_field_flags': ('blocked', 'pass'), 'force_field_deployables': ('blocked', 'pass')}
# FIX(vehicle-empty-timer) #1033: vehicle_empty_seconds, how long an empty vehicle stays before it is destroyed
# (0 keeps it until it is destroyed). VEHICLE_PRESET_TA is TA's value (TrVehicle m_fTimeToReset 60), used when the
# lobby sends none; other games' rules are in docs/GAME_PRESETS.md.
# Depends on: match_roster writing vehicle_rules as matchVehicleRules and vehicle_host.lua reading empty_seconds.
VEHICLE_NUMBERS = {'vehicle_empty_seconds': (0, 600)}
VEHICLE_PRESET_TA = {'vehicle_empty_seconds': 60}
BOUNDARY_FLAGS = ('warn_players', 'flag_pickup_outside', 'apply_flight_ceiling', 'apply_kill_floor')
BOUNDARY_NUMBERS = {  # key: (low, high, whole seconds)
    'flag_return_delay_s': (1, 60, True),
    'grace_s': (0, 60, False),
    'alert_interval_s': (0.5, 5, False),
    'damage_per_s': (0, 1, False),
}


def validated_boundary(value):
    """Validate boundary mutator settings and return a plain copy. Raises ValueError."""
    known = (BOUNDARY_CHOICES.keys() | set(BOUNDARY_FLAGS) | BOUNDARY_NUMBERS.keys() | BASE_POWER_CHOICES.keys()
             | FORCE_FIELD_CHOICES.keys() | VEHICLE_NUMBERS.keys())
    if not isinstance(value, dict) or not value or not value.keys() <= known:
        raise ValueError('Invalid boundary settings.')
    result = {}
    for key, item in value.items():
        if key in BASE_POWER_CHOICES:
            if item not in BASE_POWER_CHOICES[key]:
                raise ValueError(f'Choose a valid {key.replace("_", " ")} setting.')
        elif key in FORCE_FIELD_CHOICES:
            if item not in FORCE_FIELD_CHOICES[key]:
                raise ValueError(f'Choose a valid {key.replace("_", " ")} setting: '
                                 + ', '.join(FORCE_FIELD_CHOICES[key]) + '.')
        elif key in VEHICLE_NUMBERS:
            low, high = VEHICLE_NUMBERS[key]
            if type(item) is not int or not low <= item <= high:
                raise ValueError(f'The {key.replace("_", " ")} setting must be a whole number from {low} to {high}.')
        elif key in BOUNDARY_CHOICES:
            if item not in BOUNDARY_CHOICES[key]:
                raise ValueError(f'Choose a valid boundary {key.replace("_", " ")}.')
        elif key in BOUNDARY_FLAGS:
            if type(item) is not bool:
                raise ValueError(f'Boundary {key.replace("_", " ")} must be on or off.')
        else:
            low, high, whole = BOUNDARY_NUMBERS[key]
            if (type(item) is not int if whole else type(item) not in (int, float)) or item != item or not low <= item <= high:
                raise ValueError(f'Boundary {key.replace("_", " ")} must be between {low} and {high}.')
        result[key] = item
    if result.get('flag_rule') == 'return_after' and 'flag_return_delay_s' not in result:
        raise ValueError('Set a flag return delay for the return-after rule.')
    return result


def boundary_items(value):
    """Hashable form of validated boundary settings for frozen map definitions."""
    return None if value is None else tuple(sorted(validated_boundary(value).items()))


def _equipment_count(value):
    return type(value) is int and 0 <= value <= MAX_EQUIPMENT_COUNT


def validated_radar_power(mutators):
    """Check map.json mutators.radar and mutators.power when present (as the Map Tool does). Raises ValueError."""
    if 'radar' in mutators:
        radar = mutators['radar']
        if (not isinstance(radar, dict) or not {'sensors'} <= radar.keys() <= {'sensors', 'without_sensors'}
                or not _equipment_count(radar['sensors'])
                or radar.get('without_sensors', 'online') not in RADAR_STATES):
            raise ValueError('map.json mutators.radar needs "sensors" (0 to 1000) and an optional "without_sensors" '
                             'of ' + ', '.join(RADAR_STATES) + '.')
        if radar.get('without_sensors') == 'hidden' and radar['sensors']:
            raise ValueError("A map with radar sensors can't hide its minimap.")
    if 'power' in mutators:
        power = mutators['power']
        if (not isinstance(power, dict) or not {'generators'} <= power.keys() <= {'generators', 'without_generators'}
                or not _equipment_count(power['generators'])
                or power.get('without_generators', 'powered') not in POWER_STATES):
            raise ValueError('map.json mutators.power needs "generators" (0 to 1000) and an optional '
                             '"without_generators" of ' + ', '.join(POWER_STATES) + '.')


def validated_mode_choices(modes, mutators=None):
    """Check the radar and power settings in map.json "modes" ({code: {setting: value}}). Raises ValueError."""
    sensors = ((mutators or {}).get('radar') or {}).get('sensors', 0)
    for code, settings in (modes or {}).items():
        for key, states in BASE_POWER_CHOICES.items():
            if key in settings and settings[key] not in states:
                raise ValueError(f'map.json modes.{code}.{key} must be one of {", ".join(states)}.')
        if settings.get('radar_without_sensors') == 'hidden' and sensors:
            raise ValueError("A map with radar sensors can't hide its minimap.")


def radar_power_items(mutators):
    """Hashable form of a map's radar and power facts for frozen map definitions, or None when it states none."""
    validated_radar_power(mutators)
    items = tuple((kind, tuple(sorted(mutators[kind].items()))) for kind in ('power', 'radar') if kind in mutators)
    return items or None


def force_field_choices(lobby=None):
    """The lobby's force field rules for one match: {'players': ..., 'shots': ..., 'flags': ...}, only the keys chosen.

    An empty result keeps every field's own map row (no override)."""
    lobby = lobby or {}
    return {key.removeprefix('force_field_'): lobby[key] for key, states in FORCE_FIELD_CHOICES.items()
            if lobby.get(key) in states}


def vehicle_rules(lobby=None):
    """The vehicle rules for one match: {'empty_seconds': n}. A setting the lobby leaves out takes the TA preset."""
    lobby = lobby or {}
    return {key.removeprefix('vehicle_'): lobby.get(key, VEHICLE_PRESET_TA[key]) for key in VEHICLE_NUMBERS}


def base_power_choices(radar_power, lobby=None, mode=None, mode_default=None):
    """The radar and power choices for one match: {key: state} for each key a choice applies to.

    ``radar_power`` is a definition's radar_power items, ``lobby`` the lobby's mutators, ``mode`` the map's
    settings for the running mode and ``mode_default`` the match mode's own defaults. A key is left out, keeping the
    host's earlier behaviour, when the map states no facts for it and nothing above the map chose, or when the map
    has the equipment (the host then applies a choice only where its own count is 0)."""
    facts = {kind: dict(rows) for kind, rows in (radar_power or ())}
    counts = {'radar_without_sensors': ('radar', 'sensors', 'without_sensors'),
              'power_without_generators': ('power', 'generators', 'without_generators')}
    result = {}
    for key, (kind, count, own) in counts.items():
        fact = facts.get(kind)
        for source in (lobby or {}, mode or {}):
            if source.get(key) in BASE_POWER_CHOICES[key]:
                result[key] = source[key]
                break
        else:
            if fact is None or fact[count]:
                continue
            result[key] = fact.get(own) or (mode_default or {}).get(key) or BASE_POWER_DEFAULTS[key]
        if fact is not None and fact[count]:
            del result[key]
    return result



@dataclass(frozen=True)
class MapDefinition:
    id: str
    label: str
    asset_group: str
    level: str
    shared_group: str | None = None
    native: bool = False
    weather: bool = True
    boundary: tuple | None = None  # map default boundary mutators, sorted (key, value) pairs (#115)
    radar_power: tuple | None = None  # map.json mutators.radar / mutators.power facts (radar_power_items)

    @property
    def package(self):
        return ('/Game/Maps/Active/' if self.native else '/Game/Maps/Community/')+self.asset_group+'/'+self.level


DEFINITIONS=(
    MapDefinition('Torment','Torment','Torment','Arena_Torment_P',native=True),
    MapDefinition('DangerousCrossing','Dangerous Crossing','DangerousCrossing','Arena_DangerousCrossing_P',native=True),
    MapDefinition('Drydock','Drydock','Drydock','Arena_Drydock_P',native=True),
    MapDefinition('Katabatic','Katabatic','Katabatic','Arena_Katabatic_P',native=True),
    MapDefinition('Wavemist','Wavemist','Wavemist','Arena_Wavemist_P',native=True),
    MapDefinition('Hollow','Hollow','Hollow','Arena_Hollow_P',native=True),
    MapDefinition('Raindance','Raindance','Raindance','Arena_Raindance_P',native=True),
    MapDefinition('Moonrise','Moonrise','Moonrise','Arena_Moonrise_P',native=True),
)
BY_ID={definition.id:definition for definition in DEFINITIONS}
# FIX(retired-bundled-maps) #978: maps the host once bundled and no longer ships (DeadManWalking, Dec 22: "remove
# the old maps and their special cases": the 2026 editions, then the classic community maps). Installed host packages still declare them and list their files, so the
# host keeps each one's identity, and nothing else, only to read those packages: host start and the release build
# mark it retired, the map merge drops its rows and strips its files, and it never reaches a catalog, lobby or
# rotation. A store copy of the same id the package declares keeps that identity, as when the host bundled it.
# The table is read only through retired_identities(). It can go once no server's package-manifest.json declares
# these ids (every host on a map-free package, #978).
# Depends on: portable_maps.merge_map_manifests dropping a retired map's rows by asset_group, level and shared_group;
# host_content_sync.retire_package_maps stripping them from the release's host base.
_RETIRED_IDENTITIES=tuple((
    MapDefinition('HighOctane2026','High Octane (2026)','HighOctane','Arena_HighOctane_2026_P','ClassicShared'),
    MapDefinition('Damnation2026','Damnation (2026)','Damnation','Arena_Damnation_2026_P','ClassicShared'),
    MapDefinition('Scarabrae2026','Scarabrae (2026)','Scarabrae','Arena_Scarabrae_2026_P','ClassicShared'),
    MapDefinition('Stonehenge2026','Stonehenge (2026)','Stonehenge','Arena_Stonehenge_2026_P'),
    MapDefinition('Snowblind2026','Snowblind (clear) (2026)','Snowblind','Arena_Snowblind_2026_P'),
    MapDefinition('SnowblindBlizzard2026','Snowblind Blizzard (2026)','Snowblind','Arena_Snowblind_Blizzard_2026_P'),
    MapDefinition('Rollercoaster2026','Rollercoaster (2026)','Rollercoaster','Arena_Rollercoaster_2026_P'),
    MapDefinition('Stonehenge','Stonehenge','Stonehenge','Arena_Stonehenge_P'),
    MapDefinition('Snowblind','Snowblind (clear)','Snowblind','Arena_Snowblind_P'),
    MapDefinition('Rollercoaster','Rollercoaster','Rollercoaster','Arena_Rollercoaster_P'),
    MapDefinition('Damnation','Damnation','Damnation','Arena_Damnation_P','ClassicShared'),
    MapDefinition('HighOctane','High Octane','HighOctane','Arena_HighOctane_P','ClassicShared'),
    MapDefinition('Scarabrae','Scarabrae','Scarabrae','Arena_Scarabrae_P','ClassicShared'),
    MapDefinition('SnowblindBlizzard','Snowblind (weather)','Snowblind','Arena_Snowblind_Blizzard_P'),
))


def retired_identities():
    """{id: MapDefinition} of the maps the host once bundled and has retired (#978). Only for reading an installed
    package that still declares them, so the map merge can drop their rows and strip their files: none of them has a
    factory, adapter, layout, label or catalog entry."""
    return {definition.id: definition for definition in _RETIRED_IDENTITIES}


# The catalog of a package manifest that names no community_maps: every bundled map, which is the retail set (#978).
LEGACY_MAPS=tuple(definition.id for definition in DEFINITIONS)
MAP_ID = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,39}')
ASSET_NAME = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,63}')
MAX_MAPS = 128


def valid_id(value):
    return isinstance(value, str) and MAP_ID.fullmatch(value) is not None


CAPTURE_THE_FLAG = 'ctf'
TEAM_DEATHMATCH = 'tdm'
TA_ARENA = 'ta_arena'
MATCH_MODE_LABELS = {CAPTURE_THE_FLAG: 'Capture the Flag', TEAM_DEATHMATCH: 'Team Deathmatch',
                     TA_ARENA: 'Arena (Tribes: Ascend)'}
# A rounds mode (TA Arena) sets the native score goal to ROUNDS_GOAL_BASE plus what its HUD shows: far above any kill
# score, so native kill scoring can never end the match, and the client HUD reads it back in place of the native
# "N Kills to Win." (M10). The team scores are then each team's respawns left, as in TA. Host and client must agree.
#   before round 1:  base + rounds to win                          -> "2 Rounds to Win."
#   from round 1:    base + rounds to win + 100*team 1 rounds won + 10000*team 2 rounds won + 1000000*round
#                    + 1000000000 while the round is live (TA's 10:00 round clock runs from "Fight!")
#                                                                 -> "Round 2 | Rounds 1-0 | First to 2"
# Rounds to win and rounds won are 0-99 (rounds to win from 1) and the round 1-999; the goal stays under 2^31.
ROUNDS_GOAL_BASE = 1000000
ROUNDS_GOAL_LIVE = 1000000000


def rounds_goal(rounds_to_win, wins=(0, 0), round_number=0, live=False):
    """The native goal for a rounds mode: what runtime-fixes/ta_arena.lua sets and lua/client.lua reads."""
    if not 1 <= rounds_to_win <= 99 or not all(0 <= won <= 99 for won in wins) or not 0 <= round_number <= 999:
        raise ValueError('Rounds goal fields are out of range.')
    if not round_number:
        if live:
            raise ValueError('A round is live only from round 1.')
        return ROUNDS_GOAL_BASE + rounds_to_win
    return (ROUNDS_GOAL_BASE + rounds_to_win + 100 * wins[0] + 10000 * wins[1] + 1000000 * round_number
            + (ROUNDS_GOAL_LIVE if live else 0))


def read_rounds_goal(goal):
    """(rounds to win, (team 1 won, team 2 won), round, live) from a native goal, or None for an ordinary goal."""
    if type(goal) is not int or goal <= ROUNDS_GOAL_BASE:
        return None
    value = goal - ROUNDS_GOAL_BASE
    if value <= 1000:
        return value, (0, 0), 0, False
    live = value >= ROUNDS_GOAL_LIVE
    if live:
        value -= ROUNDS_GOAL_LIVE
    round_number, rest = divmod(value, 1000000)
    team2, rest = divmod(rest, 10000)
    team1, rounds = divmod(rest, 100)
    if not 1 <= round_number <= 999 or not 1 <= rounds <= 99:
        return None
    return rounds, (team1, team2), round_number, live


def valid_label(value):
    return isinstance(value, str) and 1 <= len(value) <= 64 and value == value.strip() and value.isprintable()


def custom_definitions(value):
    """Read explicit community identities while reserving retail IDs and other maps' identities.

    A map's identity is its ID and level package. Labels may repeat: a TA "Dangerous Crossing" sits next to the retail
    one, and the Starter tells them apart by game and ID."""
    # BY_ID also contains retired editions and may overlap these definitions.
    # Bound the input here and the actual published selection in map_ids.
    if not isinstance(value, dict) or len(value) > MAX_MAPS:
        raise ValueError('Invalid custom map definitions.')
    known = {**BY_ID, **retired_identities()}
    ids = {name.casefold() for name in known}
    packages = {item.package.casefold(): name for name, item in known.items()}
    result = {}
    for name, row in value.items():
        builtin = known.get(name)
        if (not valid_id(name) or (name.casefold() in ids and (builtin is None or builtin.native))
                or not isinstance(row, dict)
                or set(row) != {'label', 'asset_group', 'level'} or not valid_label(row['label'])
                or any(not isinstance(row[key], str) or not ASSET_NAME.fullmatch(row[key])
                       for key in ('asset_group', 'level'))):
            raise ValueError('Invalid or duplicate custom map identity.')
        definition = MapDefinition(name, row['label'], row['asset_group'], row['level'])
        if packages.get(definition.package.casefold(), name) != name:
            raise ValueError('Duplicate custom level package.')
        ids.add(name.casefold())
        packages[definition.package.casefold()] = name
        result[name] = definition
    return result


def map_ids(value, definitions=BY_ID):
    """Validate explicit identities without deriving package names from labels."""
    if (not isinstance(value,(list,tuple)) or not 1 <= len(value) <= MAX_MAPS
            or any(not isinstance(name,str) or name not in definitions for name in value)
            or len(set(value))!=len(value)):
        raise ValueError('Invalid explicit community map identities.')
    return tuple(value)


def declared_definitions(manifest):
    extra = custom_definitions(manifest.get('map_definitions', {}))
    definitions = {**BY_ID, **retired_identities(), **extra}  # a retired id resolves only to be retired
    maps = map_ids(manifest.get('community_maps', LEGACY_MAPS), definitions)
    if not extra.keys() <= set(maps):
        raise ValueError('Custom map definition is outside the published catalog.')
    return {name: definitions[name] for name in maps}


def declared_maps(manifest):
    return tuple(declared_definitions(manifest))


def declared_shared_content(manifest, definitions=None):
    """Parse explicit shared asset ownership once at the manifest boundary."""
    maps=declared_definitions(manifest) if definitions is None else definitions
    groups=manifest.get('shared_content',{})
    if not isinstance(groups,dict):raise ValueError('Shared content ownership must be an object.')
    result={}
    for prefix,owners in groups.items():
        if not isinstance(prefix,str):raise ValueError('Shared content prefix must be a string.')
        path=PurePosixPath(prefix)
        if (len(path.parts)!=3 or path.parts[:2]!=('content','Community')
                or path.as_posix()+'/'!=prefix or ':'in prefix or'\\'in prefix
                or path.parts[-1]in('.','..')):
            raise ValueError('Shared content prefix must name one community asset group.')
        selected=map_ids(owners,maps)
        result[prefix]=selected
    return result


def declared_map_shared(manifest, definitions=None):
    """{map id: frozenset of shared paths} for maps whose host lists the shared files they use (``_map_shared``).

    A host builds it from each map's own pack lists, so a map owns only the shared files its export uses instead
    of everything under its shared prefixes (GameServer01, Dec 9: one TA map was offered all 937 MiB of
    AscendMeshTextures). Maps it does not name keep prefix ownership; client manifests never carry it."""
    maps=declared_definitions(manifest) if definitions is None else definitions
    listed=manifest.get('_map_shared',{})
    if not isinstance(listed,dict):raise ValueError('Map shared files must be an object.')
    result={}
    for name,paths in listed.items():
        if name not in maps or not isinstance(paths,list) or any(not isinstance(path,str) for path in paths):
            raise ValueError('Invalid map shared files: '+str(name))
        result[name]=frozenset(paths)
    return result


def shared_owners(path, shared, map_shared):
    """Maps that own ``path`` through shared_content: by prefix, narrowed to maps whose shared list names it. A file
    no narrowed claimant lists stays with every prefix claimant, so nothing listed becomes unowned."""
    claimed=[name for prefix,names in shared.items() if path.startswith(prefix) for name in names]
    narrowed=[name for name in claimed if name not in map_shared or path in map_shared[name]]
    return list(dict.fromkeys(narrowed or claimed))


def options(ids, definitions=BY_ID):
    return [{'id':name,'label':definitions[name].label} for name in map_ids(ids, definitions)]


def read_options(items, *, dynamic=False):
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_MAPS:
        raise ValueError('Invalid lobby map list.')
    names = set()  # IDs are unique; labels may repeat across games
    for row in items:
        if (not isinstance(row, dict) or set(row) != {'id', 'label'} or not valid_id(row['id'])
                or not valid_label(row['label']) or row['id'].casefold() in names
                or (row['id'] in BY_ID and row['label'] != BY_ID[row['id']].label)
                or (not dynamic and row['id'] not in BY_ID)):
            raise ValueError('Invalid lobby map option.')
        names.add(row['id'].casefold())
    return {row['id']: row['label'] for row in items}


def lua_map_definitions(root, run, selected):
    """Select the verified map's world, including a replacement for a legacy community map."""
    bundled = root / 'lua/community_maps.lua'
    if selected is None:
        return bundled
    builtin = BY_ID.get(selected.id)
    if builtin is not None and selected.package == builtin.package:
        return bundled
    if builtin is not None and builtin.native:
        raise ValueError('Cannot replace a retail map definition.')
    quote = lambda value: json.dumps(value, ensure_ascii=False)
    key = quote(selected.id)
    world = selected.package + '.' + selected.level + ':'
    generated = run / 'catalog-map.lua'
    guard = f'assert(maps[{key}]==nil,"duplicate_catalog_map")\n' if builtin is None else ''
    with generated.open('x', encoding='utf-8', newline='\n') as stream:
        stream.write(f'local maps=assert(loadfile({quote(bundled.as_posix())}))()\n'
                     + guard
                     + f'maps[{key}]={{name={key},package={quote(selected.package)},world={quote(world)},'
                     'native=true,native_world_settings_class="/Script/Valhalla.ValWorldSettings"}\n'
                     'return maps\n')
    return generated
