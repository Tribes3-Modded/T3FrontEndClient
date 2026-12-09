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
BOUNDARY_FLAGS = ('warn_players', 'flag_pickup_outside', 'apply_flight_ceiling', 'apply_kill_floor')
BOUNDARY_NUMBERS = {  # key: (low, high, whole seconds)
    'flag_return_delay_s': (1, 60, True),
    'grace_s': (0, 60, False),
    'alert_interval_s': (0.5, 5, False),
    'damage_per_s': (0, 1, False),
}


def validated_boundary(value):
    """Validate boundary mutator settings and return a plain copy. Raises ValueError."""
    known = BOUNDARY_CHOICES.keys() | set(BOUNDARY_FLAGS) | BOUNDARY_NUMBERS.keys()
    if not isinstance(value, dict) or not value or not value.keys() <= known:
        raise ValueError('Invalid boundary settings.')
    result = {}
    for key, item in value.items():
        if key in BOUNDARY_CHOICES:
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
    MapDefinition('Stonehenge','Stonehenge','Stonehenge','Arena_Stonehenge_P'),
    MapDefinition('Snowblind','Snowblind (clear)','Snowblind','Arena_Snowblind_P'),
    MapDefinition('Rollercoaster','Rollercoaster','Rollercoaster','Arena_Rollercoaster_P'),
    MapDefinition('Damnation','Damnation','Damnation','Arena_Damnation_P','ClassicShared'),
    MapDefinition('HighOctane','High Octane','HighOctane','Arena_HighOctane_P','ClassicShared'),
    MapDefinition('Scarabrae','Scarabrae','Scarabrae','Arena_Scarabrae_P','ClassicShared'),
    MapDefinition('SnowblindBlizzard','Snowblind (weather)','Snowblind','Arena_Snowblind_Blizzard_P'),
    MapDefinition('HighOctane2026','High Octane (2026)','HighOctane','Arena_HighOctane_2026_P','ClassicShared'),
    MapDefinition('Damnation2026','Damnation (2026)','Damnation','Arena_Damnation_2026_P','ClassicShared'),
    MapDefinition('Scarabrae2026','Scarabrae (2026)','Scarabrae','Arena_Scarabrae_2026_P','ClassicShared'),
    MapDefinition('Stonehenge2026','Stonehenge (2026)','Stonehenge','Arena_Stonehenge_2026_P'),
    MapDefinition('Snowblind2026','Snowblind (clear) (2026)','Snowblind','Arena_Snowblind_2026_P'),
    MapDefinition('SnowblindBlizzard2026','Snowblind Blizzard (2026)','Snowblind','Arena_Snowblind_Blizzard_2026_P'),
    MapDefinition('Rollercoaster2026','Rollercoaster (2026)','Rollercoaster','Arena_Rollercoaster_2026_P'),
)
BY_ID={definition.id:definition for definition in DEFINITIONS}
LEGACY_MAPS=('Stonehenge','Snowblind','Rollercoaster')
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
    """Read explicit community identities while reserving retail IDs and other maps' identities."""
    if not isinstance(value, dict) or len(value) > MAX_MAPS - len(BY_ID):
        raise ValueError('Invalid custom map definitions.')
    ids = {name.casefold() for name in BY_ID}
    labels = {item.label.casefold(): name for name, item in BY_ID.items()}
    packages = {item.package.casefold(): name for name, item in BY_ID.items()}
    result = {}
    for name, row in value.items():
        builtin = BY_ID.get(name)
        if (not valid_id(name) or (name.casefold() in ids and (builtin is None or builtin.native))
                or not isinstance(row, dict)
                or set(row) != {'label', 'asset_group', 'level'} or not valid_label(row['label'])
                or labels.get(row['label'].casefold(), name) != name
                or any(not isinstance(row[key], str) or not ASSET_NAME.fullmatch(row[key])
                       for key in ('asset_group', 'level'))):
            raise ValueError('Invalid or duplicate custom map identity.')
        definition = MapDefinition(name, row['label'], row['asset_group'], row['level'])
        if packages.get(definition.package.casefold(), name) != name:
            raise ValueError('Duplicate custom level package.')
        ids.add(name.casefold())
        labels[definition.label.casefold()] = name
        packages[definition.package.casefold()] = name
        result[name] = definition
    return result


def map_ids(value, definitions=BY_ID):
    """Validate explicit identities without deriving package names from labels."""
    if (not isinstance(value,(list,tuple)) or not value
            or any(not isinstance(name,str) or name not in definitions for name in value)
            or len(set(value))!=len(value)):
        raise ValueError('Invalid explicit community map identities.')
    return tuple(value)


def declared_definitions(manifest):
    extra = custom_definitions(manifest.get('map_definitions', {}))
    definitions = {**BY_ID, **extra}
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


def options(ids, definitions=BY_ID):
    return [{'id':name,'label':definitions[name].label} for name in map_ids(ids, definitions)]


def read_options(items, *, dynamic=False):
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_MAPS:
        raise ValueError('Invalid lobby map list.')
    names, labels = set(), set()
    for row in items:
        if (not isinstance(row, dict) or set(row) != {'id', 'label'} or not valid_id(row['id'])
                or not valid_label(row['label']) or row['id'].casefold() in names or row['label'].casefold() in labels
                or (row['id'] in BY_ID and row['label'] != BY_ID[row['id']].label)
                or (not dynamic and row['id'] not in BY_ID)):
            raise ValueError('Invalid lobby map option.')
        names.add(row['id'].casefold())
        labels.add(row['label'].casefold())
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
