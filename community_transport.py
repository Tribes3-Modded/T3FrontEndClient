"""Development desktop client for the direct-TLS community lobby.

This client has no hosting functionality. Match endpoint delivery is accepted
only from the authenticated TLS connection and checked against the client policy.
"""
import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading

from dynamic_destination import destination,isolated_source
from community_maps import BY_ID, MAX_MAPS, valid_id, valid_label
try:
    from community_maps import CAPTURE_THE_FLAG, MATCH_MODE_LABELS, TEAM_DEATHMATCH
except ImportError:  # Legacy signed updates retain the installed map module.
    CAPTURE_THE_FLAG, TEAM_DEATHMATCH = 'ctf', 'tdm'
    MATCH_MODE_LABELS = {CAPTURE_THE_FLAG: 'Capture the Flag', TEAM_DEATHMATCH: 'Team Deathmatch',
                         'ta_arena': 'Arena (Tribes: Ascend)'}
# Match lists accept any well-formed mode code, so a server mode this client doesn't know never hides the list (M10).
LISTED_MODE = re.compile(r'[a-z][a-z0-9_]{0,15}')
# Short names and score units for the Starter's lobby lists; an unknown mode shows its code.
MODE_SHORT_LABELS = {CAPTURE_THE_FLAG: 'CTF', TEAM_DEATHMATCH: 'TDM', 'ta_arena': 'Arena'}
MODE_SCORE_UNITS = {CAPTURE_THE_FLAG: 'caps', TEAM_DEATHMATCH: 'kills', 'ta_arena': 'unused'}


def mode_code(label):
    """The mode code for a picker label; Capture the Flag when none matches."""
    return next((code for code, text in MATCH_MODE_LABELS.items() if text == label), CAPTURE_THE_FLAG)
try:
    from community_maps import validated_boundary
except ImportError:  # Starter updates replace this file but not community_maps.py; the host validates instead.
    def validated_boundary(value):
        if not isinstance(value, dict) or not value:
            raise ValueError('Invalid boundary settings.')
        return dict(value)
from map_sync_contract import CATALOG_HEADER, CATALOG_VERSION, SESSION_HEADER, SESSION_VERSION, valid_sha, MINIMAP_HEADER, MINIMAP_VERSION, SOUNDS_HEADER, SOUNDS_VERSION
from player_names import display_name
from asset_pack_contract import validated_announcement

MAX_LOBBY_BOTS = 12
PRIVATE_ADMISSION_HEADER = 'X-T3-Private-Join'
MATCH_ROSTER_HEADER = 'X-T3-Match-Rosters'
SETUP_LOBBIES_HEADER = 'X-T3-Setup-Lobbies'
OPEN_LOBBIES_ROUTE = 'open-lobbies'
PUBLIC_CTF_TEAM_COUNTS = 'teamCounts'
# The public lobby's waiting line (#982). A host that advertises capability PUBLIC_QUEUE accepts 'queue': true on
# public-join for a full round, and shows the waiting player PUBLIC_QUEUE_FIELD in its public state, with 'state' one
# of the PUBLIC_QUEUE_* values below. Older Starters never send 'queue' and keep the full-round refusal.
PUBLIC_QUEUE = 'publicQueue'
PUBLIC_QUEUE_FIELD = 'queue'
PUBLIC_QUEUE_WAITING = 'waiting'
PUBLIC_QUEUE_NEXT_MAP = 'next_map'
PUBLIC_QUEUE_OFFERED = 'offered'
PUBLIC_QUEUE_NO_SEAT = 'no_seat'
PUBLIC_QUEUE_STATES = (PUBLIC_QUEUE_WAITING, PUBLIC_QUEUE_NEXT_MAP, PUBLIC_QUEUE_OFFERED, PUBLIC_QUEUE_NO_SEAT)
WEATHER_HEADER = 'X-T3-Match-Weather'
# The Starter's release (RELEASE.json), or 'source' for a source build. A host refuses Starters below an
# asset pack's minClientVersion on maps that use packs (docs/ASSET_PACKS.md, #857); older Starters send none.
STARTER_RELEASE_HEADER = 'X-T3-Starter-Release'

DEFAULT_LOBBY_RULES = {'flagIndicators': True, 'botCount': 0, 'retailCapturePoint': True, 'fallDamage': False}
MAX_SCORE_LIMIT = 50
MAX_MATCH_MINUTES = 60
DEFAULT_MATCH_LIMITS = {'scoreLimit': None, 'matchMinutes': None}


# A zero entry leaves that armor's native movement untouched.
DEFAULT_SPEED_CAPS = {'light': 0, 'medium': 0, 'heavy': 0}
MAX_SPEED_KMH = 1000


def validated_speed_caps(value):
    if (not isinstance(value, dict) or value.keys() != DEFAULT_SPEED_CAPS.keys()
            or any(type(speed) is not int or not 0 <= speed <= MAX_SPEED_KMH for speed in value.values())):
        raise ValueError(f'Enter a whole speed from 1 to {MAX_SPEED_KMH} km/h for each class, or 0 for no cap.')
    return dict(value)


def validated_match_limits(value):
    if not isinstance(value, dict) or value.keys() != DEFAULT_MATCH_LIMITS.keys():
        raise ValueError('Invalid score or time limit settings.')
    score = value['scoreLimit']
    if score is not None and (type(score) is not int or not 0 <= score <= MAX_SCORE_LIMIT):
        raise ValueError(f'Choose a score limit from 1 to {MAX_SCORE_LIMIT}, Unlimited, or Map default.')
    minutes = value['matchMinutes']
    if minutes is not None and (type(minutes) is not int or not 1 <= minutes <= MAX_MATCH_MINUTES):
        raise ValueError(f'Choose a time limit from 1 to {MAX_MATCH_MINUTES} minutes or Map default.')
    return dict(value)


RESULT_STATS = ('kills', 'deaths', 'assists', 'captures', 'returns', 'flagGrabs', 'flagHeldSeconds')
RESULT_STAT_LIMIT = 1_000_000_000
RESULT_PLAYER_LIMIT = 64


def validated_match_result(result):
    """Accept only the scoreboard's bounded wire fields."""
    if (not isinstance(result, dict) or result.keys() != {'matchId', 'map', 'scores', 'players'}
            or not isinstance(result['matchId'], str) or not re.fullmatch('[0-9a-f]{32}', result['matchId'])
            or not valid_id(result['map'])):
        raise ValueError('Invalid match result.')
    scores, players = result['scores'], result['players']
    if (not isinstance(scores, dict) or scores.keys() != {'blue', 'red'}
            or any(type(value) is not int or not 0 <= value <= RESULT_STAT_LIMIT for value in scores.values())
            or not isinstance(players, list) or len(players) > RESULT_PLAYER_LIMIT):
        raise ValueError('Invalid match result scores.')
    for player in players:
        if (not isinstance(player, dict) or player.keys() != {'name', 'team', 'stats'}
                or player['team'] not in ('blue', 'red') or not isinstance(player['stats'], dict)
                or player['stats'].keys() != set(RESULT_STATS)):
            raise ValueError('Invalid match result player.')
        display_name(player['name'])
        for key, value in player['stats'].items():
            allowed = (int, float) if key == 'flagHeldSeconds' else (int,)
            if type(value) not in allowed or not 0 <= value <= RESULT_STAT_LIMIT:
                raise ValueError('Invalid match result statistic.')
    return result


def validated_lobby_rules(value, *, partial=False):
    keys = DEFAULT_LOBBY_RULES.keys()
    if (not isinstance(value, dict) or not value or not value.keys() <= keys
            or not partial and not keys - {'fallDamage'} <= value.keys()):
        raise ValueError('Invalid match rules.')
    for name, selected in value.items():
        if name == 'botCount':
            if type(selected) is not int or not 0 <= selected <= MAX_LOBBY_BOTS:
                raise ValueError(f'Choose zero to {MAX_LOBBY_BOTS} bots.')
        elif type(selected) is not bool:
            raise ValueError('Use a checkbox to change this match rule.')
    return dict(value)


PROJECTILE_INHERITANCE_CLASSES = {
    'assaultrifle': '/Game/Topaz/Abilities/Weapons/AssaultRifle/BP_Projectile_Topaz_AssaultRifle.BP_Projectile_Topaz_AssaultRifle_C',
    'boltlauncher': '/Game/Topaz/Abilities/Weapons/BoltLauncher/BP_Projectile_Topaz_BoltLauncher.BP_Projectile_Topaz_BoltLauncher_C',
    'bxt1rifle': '/Game/Topaz/Abilities/Weapons/BXT1Rifle/BP_Projectile_Topaz_BXT1Rifle.BP_Projectile_Topaz_BXT1Rifle_C',
    'chaincannon': '/Game/Topaz/Abilities/Weapons/ChainCannon/BP_Projectile_Topaz_ChainCannon.BP_Projectile_Topaz_ChainCannon_C',
    'chaingun': '/Game/Topaz/Abilities/Weapons/Chaingun/BP_Projectile_Topaz_Chaingun.BP_Projectile_Topaz_Chaingun_C',
    'fusionmortar': '/Game/Topaz/Abilities/Weapons/FusionMortar/BP_Projectile_FusionMortar.BP_Projectile_FusionMortar_C',
    'gladiator': '/Game/Topaz/Abilities/Weapons/Gladiator/BP_Projectile_Gladiator.BP_Projectile_Gladiator_C',
    'grenadelauncher': '/Game/Topaz/Abilities/Weapons/GrenadeLauncher/BP_Projectile_GrenadeLauncher.BP_Projectile_GrenadeLauncher_C',
    'heavyboltlauncher': '/Game/Topaz/Abilities/Weapons/HeavyBoltLauncher/BP_Projectile_Topaz_HeavyBoltLauncher.BP_Projectile_Topaz_HeavyBoltLauncher_C',
    'heavyhonorfusor': '/Game/Topaz/Abilities/Weapons/HeavyHonorfusor/BP_Projectile_Topaz_HeavyHonorfusor.BP_Projectile_Topaz_HeavyHonorfusor_C',
    'heavyspinfusor': '/Game/Topaz/Abilities/Weapons/HeavySpinfusor/BP_Projectile_Topaz_HeavySpinfusor.BP_Projectile_Topaz_HeavySpinfusor_C',
    'heavyspinfusorxd': '/Game/Topaz/Abilities/Weapons/HeavySpinfusorXD/BP_Projectile_Topaz_HeavySpinfusorXD.BP_Projectile_Topaz_HeavySpinfusorXD_C',
    'honorfusor': '/Game/Topaz/Abilities/Weapons/Honorfusor/BP_Projectile_Topaz_Honorfusor.BP_Projectile_Topaz_Honorfusor_C',
    'jackal': '/Game/Topaz/Abilities/Weapons/Jackal/BP_Projectile_Jackal.BP_Projectile_Jackal_C',
    'lightchaingun': '/Game/Topaz/Abilities/Weapons/LightChaingun/BP_Projectile_Topaz_LightChaingun.BP_Projectile_Topaz_LightChaingun_C',
    'lighthonorfusor': '/Game/Topaz/Abilities/Weapons/LightHonorfusor/BP_Projectile_Topaz_LightHonorfusor.BP_Projectile_Topaz_LightHonorfusor_C',
    'lightspinfusor': '/Game/Topaz/Abilities/Weapons/LightSpinfusor/BP_Projectile_Topaz_LightSpinfusor.BP_Projectile_Topaz_LightSpinfusor_C',
    'lightspinfusorxd': '/Game/Topaz/Abilities/Weapons/LightSpinfusorXD/BP_Projectile_Topaz_LightSpinfusorXD.BP_Projectile_Topaz_LightSpinfusorXD_C',
    'novacolt': '/Game/Topaz/Abilities/Weapons/NovaColt/BP_Projectile_Topaz_NovaColt.BP_Projectile_Topaz_NovaColt_C',
    'phaserifle': '/Game/Topaz/Abilities/Weapons/PhaseRifle/BP_Projectile_Topaz_PhaseRifle.BP_Projectile_Topaz_PhaseRifle_C',
    'plasmagun': '/Game/Topaz/Abilities/Weapons/PlasmaGun/BP_Projectile_Topaz_PlasmaGun.BP_Projectile_Topaz_PlasmaGun_C',
    'saberlauncher': '/Game/Topaz/Abilities/Weapons/SaberLauncher/BP_Projectile_Topaz_SaberLauncher.BP_Projectile_Topaz_SaberLauncher_C',
    'sparrow': '/Game/Topaz/Abilities/Weapons/Sparrow/BP_Projectile_Topaz_Sparrow.BP_Projectile_Topaz_Sparrow_C',
    'spinfusor': '/Game/Topaz/Abilities/Weapons/Spinfusor/BP_Projectile_Topaz_Spinfusor.BP_Projectile_Topaz_Spinfusor_C',
    'spinfusorxd': '/Game/Topaz/Abilities/Weapons/SpinfusorXD/BP_Projectile_Topaz_SpinfusorXD.BP_Projectile_Topaz_SpinfusorXD_C',
    'throwingknives': '/Game/Topaz/Abilities/Weapons/ThrowingKnives/BP_Projectile_Topaz_ThrowingKnives.BP_Projectile_Topaz_ThrowingKnives_C',
    'thumper': '/Game/Topaz/Abilities/Weapons/Thumper/BP_Projectile_Topaz_Thumper.BP_Projectile_Topaz_Thumper_C',
}


def validated_projectile_settings(value):
    if not isinstance(value, dict) or not value.keys() <= PROJECTILE_INHERITANCE_CLASSES.keys():
        raise ValueError('Unknown weapon in projectile inheritance settings.')
    result = {}
    for weapon, axes in value.items():
        if (not isinstance(axes, (list, tuple)) or len(axes) != 2
                or any(type(axis) is not int or not 0 <= axis <= 100 for axis in axes)):
            raise ValueError('Use whole inheritance percentages from 0 to 100.')
        result[weapon] = list(axes)
    return result


def projectile_settings_payload(value):
    settings = validated_projectile_settings(value)
    lines = ['T3PROJECTILE1']
    for weapon, (forward, lateral) in sorted(settings.items()):
        lines.append(f'{weapon}|{forward}|{lateral}')
    return ('\n'.join(lines) + '\n').encode('ascii')


def projectile_runtime_lua(runtime, *, directory=None, file=None):
    paths = ','.join(f'[{json.dumps("BlueprintGeneratedClass " + path)}]={json.dumps(key)}'
                     for key, path in PROJECTILE_INHERITANCE_CLASSES.items())
    keys = ','.join(f'[{json.dumps(key)}]=true' for key in PROJECTILE_INHERITANCE_CLASSES)
    if (directory is None) == (file is None):
        raise ValueError('Supply exactly one projectile settings source.')
    source = (',directory=' + json.dumps(directory, ensure_ascii=False) if directory is not None
              else ',file=' + json.dumps(file, ensure_ascii=False))
    return ('local applyProjectileInheritance=(function()\n'+runtime+'\nend)()('
            + '{valid=valid,report=report,scope=scope,signature=signature,classes={'+paths
            +'},keys={'+keys+'}'+source+'})\n')


MAX_RULE_PRESET_BYTES = 16384


# Optional room.kickEnabled. POST /api/kick takes code, playerId and current matchId (null in setup).
LISTED_MATCH_STATES = {'starting': 'Starting', 'restarting': 'Restarting', 'ending': 'Ending'}
LISTED_LOBBY_STATES = {'between': 'Between matches'}
LOBBY_REMOVED = 'You were removed from the lobby by the lobby owner.'


# Optional room.passLeadEnabled. POST /api/leader takes code and playerId: that player leads the lobby from then on.


# Optional private room match.connectGrace. Player keys are lobby IDs only.
CONNECT_GRACE_LIMITS = (60, 90, 120, 180, 300)
CONNECT_GRACE_STATES = {'waiting': 'Not connected yet', 'loading': 'Loading', 'inGame': 'In game'}


# FIX(gameplay-field) T3BackEndServer#992
# Depends on: the host checking keys and values itself (its gameplay_settings.py); here only the shape is known.
MAX_GAMEPLAY_SETTINGS = 1024
# The settings list has its own request (T3BackEndServer#1321). The Starter sends this header with '1', or with the
# SHA-256 of the list it has loaded; the host then leaves the list out of capabilities and offers it by SHA-256.
SETTINGS_LIST_HEADER = 'X-T3-Settings-List'
SETTINGS_LIST_CAPABILITY = 'gameplaySettingsList'
SETTINGS_LIST_ROUTE = 'gameplay-settings'
SETTINGS_LIST_BYTES = 512 * 1024
GAMEPLAY_KEY = re.compile('[a-z][a-z0-9_]{0,47}')


def validated_gameplay_choices(value):
    """Check the shape of a lobby's gameplay choices ({key: value}, None for no changes) and return a copy.

    The host's own settings list decides which keys and values exist (T3BackEndServer gameplay_settings.py), so a
    Starter can carry a setting that is newer than itself."""
    if value is None:
        return {}
    if (not isinstance(value, dict) or len(value) > MAX_GAMEPLAY_SETTINGS
            or any(not isinstance(key, str) or GAMEPLAY_KEY.fullmatch(key) is None for key in value)
            or any(type(item) is not bool and not (type(item) in (int, float) and abs(item) <= 1_000_000)
                   and not (isinstance(item, str) and 0 < len(item) <= 32 and item.isprintable())
                   for item in value.values())):
        raise ValueError('Invalid gameplay settings.')
    return dict(value)


# FIX(client-rules) T3BackEndServer#992: match settings the Starter's own in-game script reads, such as how a vehicle
# the player drives handles. {'<group>.<name>': the words it understands, () for a number or true/false}.
# Depends on: a name or word being added here in the same change as the Lua code that reads it. The Starter sends this
# list in CLIENT_RULES_HEADER, and the host refuses it only when the lobby changed a setting the Starter lacks.
CLIENT_RULES_HEADER = 'X-T3-Client-Rules'
CLIENT_RULES = {
    'vehicle.handling': ('simple', 'full'), 'vehicle.grav_cycle_turn_control': ('view', 'keys', 'both'),
    'vehicle.grav_cycle_turn_key_rate': (),
    'vehicle.scout_flier_cap_reset': (), 'vehicle.scout_flier_turn_rate_reference': (),
    'vehicle.scout_flier_empty_hover': (), 'vehicle.scout_flier_key_turn': (),
    # FIX(beowulf-drive-rules) T3BackEndServer#1221 T3FrontEndClient#774. The tank needs all its drive numbers.
    # Depends on: gameplay_settings.client_rules requiring these with Full handling in vehicle matches only.
    **{'vehicle.assault_tank_' + name: () for name in (
        'engine_torque', 'engine_damping', 'inside_track_torque', 'turn_in_place', 'gravity', 'gravity_scale',
        'boost_multiplier', 'max_speed', 'energy_pool', 'boost_use', 'energy_recharge', 'dive_multiplier',
        'mass', 'half_track', 'physics_step', 'solver_iterations',
    )},
    # FIX(beowulf-boost-threshold) T3BackEndServer#1221 T3FrontEndClient#1166: support a custom starting reserve.
    # Depends on: both drives using 15% if the host omits the rule. A different value requires this capability.
    'vehicle.assault_tank_boost_minimum': (),
    'vehicle.station_stop_speed': (), 'vehicle.station_hold_ms': (),
    # FIX(vehicle-station-permission) T3BackEndServer#991, T3FrontEndClient#751: advertise the host menu.
    # Depends on: client_rules sending this even at the default and never requiring it from older clients.
    'vehicle.station_busy_ms': (),
    'vehicle.grav_cycle_view_down': (), 'vehicle.grav_cycle_view_up': (),
    # FIX(vehicle-turret-turns) #944: a driver's turret look limits. Depends on: vehicle_hover.lua turns() reading them.
    'vehicle.driver_turret_view_down': (), 'vehicle.driver_turret_view_up': (),
    # FIX(vehicle-nose-aim) T3BackEndServer#1204: the nose follows the aim; sent in every vehicle match ('always').
    # Depends on: gameplay_settings.py's three settings; vehicle_hover.lua reading them, with none meaning off.
    'vehicle.grav_cycle_nose_follows_aim': ('on', 'off'),
    'vehicle.grav_cycle_nose_aim_limit': (), 'vehicle.grav_cycle_nose_aim_rate': (),
    'vehicle.guns': ('on', 'off'),
    # FIX(vehicle-seat-switch) T3BackEndServer#1450: whether riders may change seats; sent in every vehicle match.
    # Depends on: gameplay_settings.py marking vehicle_seat_switch 'always'; vehicle_client.lua sending seat words
    # on 'on' only.
    'vehicle.seat_switch': ('on', 'off'),
    # FIX(vehicle-takeover) T3BackEndServer#1033 [MUST STAY ACTIVE]: require paired support only when enabled.
    # Depends on: gameplay_settings.client_rules listing vehicle.takeover in the match requirements when on.
    'vehicle.takeover': ('off', 'on'),
    # FIX(player-movement-limits) T3BackEndServer#1494: the Starter sets the same jet and fall limits on its own pawn.
    # Depends on: gameplay_settings.PLAYER_MOVEMENT_SETTINGS; client.lua starting movement_limits.lua with these.
    'player.jet_speed_limit_kmh': (), 'player.fall_speed_limit_kmh': (), 'player.jet_brake': ('on', 'off'),
    'player.ski_speed_limit_kmh': (), 'player.flag_speed_limit_kmh': (), 'player.flag_air_drag': ('on', 'off'),
    # FIX(speed-caps-lift) T3BackEndServer#1494: this Starter lifts T3's own limits for an armor with a speed cap.
    # Depends on: lobby_controller requiring it whenever an armor has a cap; never sent in a match's rules.
    'player.speed_caps_lift': ('on',),
}
MAX_CLIENT_RULES = 256
CLIENT_RULE_WORD = re.compile('[a-z][a-z0-9_]{0,31}')


def client_rules_header(known):
    """The rules a Starter knows as one header value: 'vehicle.drag,vehicle.control=none|mouse'."""
    return ','.join(name + ('=' + '|'.join(words) if words else '') for name, words in sorted(known.items()))


def read_client_rules_header(values):
    """The rules a Starter says it knows. Nothing when the header is missing, repeated or malformed."""
    if not isinstance(values, (list, tuple)) or len(values) != 1 or not values[0]:
        return {}
    known = {}
    for part in values[0].split(','):
        name, marked, words = part.partition('=')
        group, dot, rule = name.partition('.')
        words = tuple(words.split('|')) if marked else ()
        if (not dot or GAMEPLAY_KEY.fullmatch(group) is None or GAMEPLAY_KEY.fullmatch(rule) is None or name in known
                or any(CLIENT_RULE_WORD.fullmatch(word) is None for word in words)
                or len(known) == MAX_CLIENT_RULES):
            return {}
        known[name] = words
    return known


def validated_client_rules(value):
    """Check a match's clientRules ({group: {name: number, true/false or one word}}) and return a copy.

    The values go into the game script, so nothing but these plain kinds may pass."""
    if (not isinstance(value, dict) or not value
            or any(not isinstance(group, str) or GAMEPLAY_KEY.fullmatch(group) is None
                   or not isinstance(rules, dict) or not rules for group, rules in value.items())
            or sum(map(len, value.values())) > MAX_CLIENT_RULES
            or any(not isinstance(name, str) or GAMEPLAY_KEY.fullmatch(name) is None
                   or type(item) is not bool and not (type(item) in (int, float) and abs(item) <= 1_000_000)
                   and not (isinstance(item, str) and CLIENT_RULE_WORD.fullmatch(item))
                   for rules in value.values() for name, item in rules.items())):
        raise ValueError('Invalid match settings for the game script.')
    return {group: dict(rules) for group, rules in value.items()}


def validated_match_rule_preset(value):
    fields = {'rules', 'matchLimits', 'weather', 'boundary', 'waitForAllPlayers', 'teamBalanceLimit', 'speedCaps', 'gameplay'}
    if (not isinstance(value, dict) or type(value.get('version')) is not int or value['version'] != 1
            or not (value.keys() & fields) or not value.keys() <= fields | {'version'}):
        raise ValueError('Invalid lobby rule set.')
    result = {'version': 1}
    if 'rules' in value:
        result['rules'] = validated_lobby_rules(value['rules'], partial=True)
    if 'speedCaps' in value:
        result['speedCaps'] = validated_speed_caps(value['speedCaps'])
    if 'matchLimits' in value:
        result['matchLimits'] = validated_match_limits(value['matchLimits'])
    if 'weather' in value:
        weather = value['weather']
        if weather is not None and type(weather) is not bool:
            raise ValueError('Choose Map default, On, or Off for weather.')
        result['weather'] = weather
    if 'boundary' in value:
        result['boundary'] = None if value['boundary'] is None else validated_boundary(value['boundary'])
    if 'gameplay' in value:
        result['gameplay'] = validated_gameplay_choices(value['gameplay'])
    if 'teamBalanceLimit' in value:
        limit = value['teamBalanceLimit']
        if type(limit) is not int or not 1 <= limit <= 12:
            raise ValueError('Choose a team balance limit from 1 to 12 players.')
        result['teamBalanceLimit'] = limit
    if 'waitForAllPlayers' in value:
        if type(value['waitForAllPlayers']) is not bool:
            raise ValueError('Use a checkbox to set whether to wait for all players.')
        result['waitForAllPlayers'] = value['waitForAllPlayers']
    return result


def decode_match_rule_preset(raw):
    if len(raw) > MAX_RULE_PRESET_BYTES:
        raise ValueError('Lobby rule set is too large.')

    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError('Lobby rule set contains duplicate settings.')
        return result

    try:
        value = json.loads(raw, object_pairs_hook=pairs)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError('Lobby rule set is not valid JSON.') from exc
    return validated_match_rule_preset(value)


class CommunityError(RuntimeError):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class CommunityConnectionError(CommunityError):
    """The connection failed; a submitted operation may already have applied."""


def starter_https_handler(context=None):
    try:
        from starter_tls import StarterHTTPSHandler
    except ModuleNotFoundError as exc:
        if exc.name != 'starter_tls':
            raise
        from urllib.request import HTTPSHandler as StarterHTTPSHandler
    return StarterHTTPSHandler(context=context)


def _default_starter_context():
    # The shared transport also runs in hosts and old packages without the Starter trust bundle.
    try:
        from starter_tls import default_context
    except ModuleNotFoundError as exc:
        if exc.name != 'starter_tls':
            raise
        return ssl.create_default_context()
    return default_context()


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connect to the configured IP while validating TLS against its DNS name."""
    def __init__(self, hostname, port, address, *, context, timeout=10, source_address=None):
        super().__init__(hostname, port, timeout=timeout, context=context, source_address=source_address)
        self.pinned_address = address

    def connect(self):
        try:
            self._connect_with_context(self._context)
        except ssl.SSLCertVerificationError:
            factory = getattr(self._context, 'starter_public_fallback', None)
            fallback = factory() if factory is not None else None
            if fallback is None:
                raise
            self._connect_with_context(fallback)

    def _connect_with_context(self, context):
        sock = socket.create_connection((self.pinned_address, self.port), self.timeout, self.source_address)
        try:
            self.sock = context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


def read_server_map_options(items):
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_MAPS:
        raise ValueError('Invalid lobby map list.')
    labels, ids = {}, set()  # IDs are unique; labels may repeat across games
    for item in items:
        if not isinstance(item, dict) or set(item) != {'id', 'label'}:
            raise ValueError('Invalid lobby map option.')
        name, label = item['id'], item['label']
        if not valid_id(name) or name.casefold() in ids or not valid_label(label):
            raise ValueError('Invalid or duplicate server map option.')
        ids.add(name.casefold())
        labels[name] = label
    return labels


class CommunityClient:
    def __init__(self, hostname, port, server_address, policy, *, ssl_context=None, test_source=None):
        test_source=isolated_source(test_source)
        if not isinstance(hostname, str) or not re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9.-]{0,251}[a-zA-Z0-9])?', hostname):
            raise ValueError('Invalid lobby DNS name.')
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('Invalid lobby port.')
        address = ipaddress.IPv4Address(server_address)
        if test_source is None:
            if not self.accepts_server_address(address):
                raise ValueError(self.address_error)
        elif str(address) != '127.0.0.1':
            raise ValueError('Invalid isolated test connection.')
        self.hostname = hostname.lower()
        self.port = port
        self.server_address = str(address)
        self.authority = self.hostname + ':' + str(port)
        self.origin = 'https://' + self.authority
        self.policy = policy
        self.test_source = test_source
        self.context = ssl_context if ssl_context is not None else _default_starter_context()
        if self.context.verify_mode != ssl.CERT_REQUIRED or not self.context.check_hostname:
            raise ValueError('TLS certificate and hostname validation are required.')
        self.code = None
        self.token = None
        self.player_id = None
        self._watch_tokens = {}
        self.server_maps = None
        # Set by the Starter to its release version (or 'source') once it can build asset pack gameplay data.
        self.starter_release = None
        self.lock = threading.RLock()

    address_error = 'Lobby server must use Tailscale IPv4.'

    @staticmethod
    def accepts_server_address(address):
        return address in ipaddress.ip_network('100.64.0.0/10')

    # FIX(map-sounds-delivery) #657 The sounds header asks for map manifests that carry 'sounds' (and the minimap).
    # Depends on: map_sync accepting the 'sounds' row in a map manifest.
    def request_headers(self):
        return {'Host': self.authority, 'Accept': 'application/json',
                CATALOG_HEADER: str(CATALOG_VERSION), 'X-T3-Map-Labels': '1', PRIVATE_ADMISSION_HEADER: '1',
                MATCH_ROSTER_HEADER: '1', SETUP_LOBBIES_HEADER: '1',
                SESSION_HEADER: str(SESSION_VERSION), MINIMAP_HEADER: MINIMAP_VERSION, SOUNDS_HEADER: SOUNDS_VERSION,
                WEATHER_HEADER: '1',
                SETTINGS_LIST_HEADER: self.settings_list[0] if self.settings_list else '1',
                **({CLIENT_RULES_HEADER: client_rules_header(CLIENT_RULES)} if CLIENT_RULES else {}),
                **({STARTER_RELEASE_HEADER: self.starter_release} if self.starter_release else {})}

    def _request(self, path, data=None, *, spectator_token=None, use_lobby_token=True, lobby_token=None, on_sent=None):
        headers = self.request_headers()
        method, body = 'GET', None
        if data is not None:
            method = 'POST'
            body = json.dumps(data, ensure_ascii=True).encode('utf-8')
            limit = 8192 if path == 'weapon-finishes' and data.get('studio') is True else 16384 if path == 'rules' else 4096
            if len(body) > limit:
                raise CommunityError('Request is too large.')
            headers.update({'Content-Type':'application/json', 'Origin':self.origin})
            if lobby_token is not None:
                headers['X-Lobby-Token'] = lobby_token
            elif self.token and use_lobby_token:
                headers['X-Lobby-Token'] = self.token
            if spectator_token is not None:
                headers['X-Spectator-Token']=spectator_token
        source = (self.test_source, 0) if self.test_source else None
        # Starting revalidates the whole roster before allocating a match.
        # Give that bounded operation longer than ordinary lobby requests.
        timeout = 30 if path == 'start' else .75 if path == 'vehicle-fire' else 10
        conn = PinnedHTTPSConnection(self.hostname, self.port, self.server_address, context=self.context,
                                     timeout=timeout, source_address=source)
        try:
            conn.request(method, '/api/' + path, body=body, headers=headers)
            if on_sent is not None:
                on_sent()
            response = conn.getresponse()
            studio = (path in ('weapon-finishes', 'spectator-weapon-finishes')
                      and isinstance(data, dict) and data.get('studio') is True)
            limit = (512 * 1024 if studio else SETTINGS_LIST_BYTES if path == SETTINGS_LIST_ROUTE and data is None
                     else 65536)
            raw = response.read(limit + 1)
            if len(raw) > limit or response.getheader('Content-Type', '').split(';', 1)[0] != 'application/json':
                raise CommunityError('Invalid lobby response.')
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise CommunityError('Invalid lobby response.')
            if response.status != 200:
                code = value.get('code')
                if code not in ('lobby_missing', 'session_invalid','spectator_session_invalid',
                                'spectator_unavailable','spectator_forbidden','spectator_conflict','spectator_capacity',
                                'lobby_locked','lobby_team_balance'): code = None
                raise CommunityError(str(value.get('error', 'Lobby request failed.'))[:256], code=code)
            room = value.get('room')
            if isinstance(room, dict) and 'matchLimits' in room:
                validated_match_limits(room['matchLimits'])
            if isinstance(room, dict) and 'speedCaps' in room:
                validated_speed_caps(room['speedCaps'])
            if isinstance(room, dict) and 'stationVehicles' in room and type(room['stationVehicles']) is not bool:
                raise CommunityError('Invalid vehicle station setting.')
            return value
        except CommunityError:
            raise
        except (OSError, http.client.HTTPException) as exc:
            raise CommunityConnectionError('Could not securely contact the community lobby.') from exc
        except ValueError as exc:
            raise CommunityError('Invalid lobby response.') from exc
        finally:
            conn.close()

    def capabilities(self):
        with self.lock:
            caps = self._request('capabilities')
            try:
                self.server_maps = (read_server_map_options(caps['maps'])
                                    if caps.get('mapFileSync') == CATALOG_VERSION else None)
            except (ValueError, KeyError) as exc:
                raise CommunityError('Invalid server map catalog.') from exc
            self._add_settings_list(caps)
            return caps

    # FIX(settings-list-request) T3BackEndServer#1321: a list that can't load never stops a login.
    # Depends on: the host naming the same SHA-256 in capabilities and in the list's own reply.
    settings_list = None  # (SHA-256, rows) of the list this server last sent

    def _add_settings_list(self, caps):
        """Put the settings list into ``caps`` where an older host sends it, or mark that it could not load."""
        offer = caps.get(SETTINGS_LIST_CAPABILITY)
        if offer is None:
            self.settings_list = None
            return
        wanted = offer.get('sha256') if isinstance(offer, dict) else None
        if self.settings_list is None or self.settings_list[0] != wanted:
            self.settings_list = None
            try:
                value = self._request(SETTINGS_LIST_ROUTE)
            except CommunityError:
                value = {}
            if (isinstance(wanted, str) and re.fullmatch('[0-9a-f]{64}', wanted) and value.get('format') == 1
                    and value.get('sha256') == wanted and isinstance(value.get('settings'), list)):
                self.settings_list = wanted, value['settings']
        if self.settings_list is None:
            caps['gameplaySettingsFailed'] = True
        else:
            caps['gameplaySettings'] = self.settings_list[1]

    def map_label(self, name):
        if not isinstance(name, str):
            return None
        if self.server_maps is not None:
            return self.server_maps.get(name)
        return BY_ID[name].label if name in BY_ID else None

    @staticmethod
    def _create_payload(name, *, locked=None, map_id=None, mode=None):
        data = {'name': name}
        if locked is not None:
            if type(locked) is not bool:
                raise CommunityError('Choose whether to lock the lobby.')
            data['locked'] = locked
        if map_id is not None:
            data['map'] = map_id
        if mode is not None:
            if not isinstance(mode, str) or mode not in MATCH_MODE_LABELS:
                raise CommunityError('Choose an available match mode.')
            data['mode'] = mode
        return data

    def create(self, name, *, locked=None, map_id=None, mode=None):
        with self.lock:
            if self.code is not None:
                try:
                    return self.action('state')
                except CommunityError as exc:
                    if exc.code not in ('lobby_missing', 'session_invalid'):
                        raise
            data = self._create_payload(name, locked=locked, map_id=map_id, mode=mode)
            return self._remember(self._request('create', data))

    def request_lobby_creation(self, name, request_id, **options):
        # A cancelled or stale response must never install a lobby session.
        data = self._create_payload(name, **options)
        return self._request('create', dict(data, createRequestId=request_id), use_lobby_token=False)

    def accept_lobby_creation(self, response):
        return self._remember(response)

    def request_match_start(self, request_id, seat, *, on_sent=None):
        code, token, player_id = seat
        if not code or not token or not player_id:
            raise CommunityError('No valid lobby action is available.')
        result = self._request('start', {'code': code, 'startRequestId': request_id}, lobby_token=token,
                               on_sent=on_sent)
        return self._action_room(result, code, player_id)

    def cancel_lobby_start(self, request_id, seat=None):
        # Use an independent connection and the original seat. The request
        # being cancelled may still be waiting for a network response.
        if seat is None:
            result = self._request('cancel-create', {'createRequestId': request_id}, use_lobby_token=False)
            if result.get('cancelled') is True:
                return
        else:
            code, token, _ = seat
            if not code or not token:
                raise CommunityError('No valid lobby action is available.')
            try:
                result = self._request('leave', {'code': code, 'cancelStart': request_id}, lobby_token=token)
            except CommunityError as exc:
                if exc.code in ('lobby_missing', 'session_invalid'):
                    return
                raise
            if result.get('left') is True:
                return
        raise CommunityError('Invalid lobby cancellation response.')

    def join(self, code, name):
        with self.lock:
            if self.code is not None and self.code != code:
                try:
                    self.action('state')
                except CommunityError as exc:
                    if exc.code not in ('lobby_missing', 'session_invalid'):
                        raise
                else:
                    raise CommunityError('Leave lobby '+self.code+' before joining another lobby.')
            return self._remember(self._request('join', {'code':code, 'name':name}))

    def join_match(self, match_id, name, *, team='auto'):
        if (not isinstance(match_id, str) or re.fullmatch('[0-9a-f]{32}', match_id) is None
                or team not in ('auto', 'blue', 'red')):
            raise CommunityError('Select a live match and a valid team.')
        with self.lock:
            response = self._request('join-match', {'matchId':match_id, 'name':name, 'team':team},
                                     use_lobby_token=False)
            room = response.get('room')
            match = room.get('match') if isinstance(room, dict) else None
            if not isinstance(match, dict) or match.get('id') != match_id:
                raise CommunityError('The selected match was replaced. Refresh and try again.')
            return self._remember(response)

    def join_setup_lobby(self, lobby_id, name):
        if not isinstance(lobby_id, str) or re.fullmatch('[0-9a-f]{32}', lobby_id) is None:
            raise CommunityError('Select an open setup lobby.')
        with self.lock:
            response = self._request('join-lobby', {'lobbyId': lobby_id, 'name': name}, use_lobby_token=False)
            if response.get('lobbyId') != lobby_id:
                raise CommunityError('The selected lobby changed. Refresh Play and try again.')
            return self._remember(response)

    def resume(self):
        """Recover only this freshly verified device's existing membership."""
        with self.lock:
            response = self._request('resume', {})
            if response.get('room') is None and set(response) == {'room'}:
                self.code = self.token = self.player_id = None
                return None
            return self._remember(response)

    def _remember(self, response):
        room, token = response.get('room'), response.get('token')
        if (not isinstance(room, dict) or not isinstance(room.get('code'), str)
                or not re.fullmatch(r'[A-Z2-9]{6}', room['code'])
                or not isinstance(room.get('playerId'), str)
                or not isinstance(token, str) or not token.isascii() or not 16 <= len(token) <= 128):
            raise CommunityError('Invalid lobby session response.')
        self.code, self.token, self.player_id = room['code'], token, room['playerId']
        return room

    def action(self, operation, **data):
        with self.lock:
            if self.code is None or operation not in ('state', 'team', 'map', 'mode', 'start', 'stop', 'restart', 'reset', 'leave','spectators','rules','connect-grace','kick','leader'):
                raise CommunityError('No valid lobby action is available.')
            if 'code' in data:
                raise CommunityError('Invalid lobby action.')
            if 'stationVehicles' in data and (operation != 'rules' or len(data) != 1
                                              or type(data['stationVehicles']) is not bool):
                raise CommunityError('Choose whether to enable vehicle stations.')
            payload = {'code': self.code, **data}
            try:
                try:
                    result = self._request(operation, payload)
                except CommunityConnectionError:
                    if operation != 'leave':
                        raise
                    # A retry authenticates the same seat. If the first call
                    # already removed it, the server confirms it is now gone.
                    result = self._request(operation, payload)
            except CommunityError as exc:
                if exc.code in ('lobby_missing', 'session_invalid'):
                    self.code = self.token = self.player_id = None
                    if operation == 'leave':
                        return None
                raise
            if operation == 'leave':
                if result.get('left') is not True:
                    raise CommunityError('Invalid leave response.')
                self.code = self.token = self.player_id = None
                return None
            return self._action_room(result, self.code, self.player_id)

    @staticmethod
    def _action_room(result, code, player_id):
        room = result.get('room')
        if not isinstance(room, dict) or room.get('code') != code or room.get('playerId') != player_id:
            raise CommunityError('Lobby response does not match this session.')
        return room

    def match_endpoint(self):
        """Read a fresh server state and validate its allocated game endpoint."""
        return self.match_target()['endpoint']

    def match_target(self):
        """Require a fresh endpoint and the selected map's content fingerprint."""
        with self.lock:
            room = self.action('state')
            match = room.get('match')
            if room.get('phase') != 'ready' or not isinstance(match,dict) or match.get('status') != 'ready':
                raise CommunityError('The match is not ready yet.')
            return self._validated_target(match,room.get('map'))

    def projectile_settings(self, match_id, settings):
        with self.lock:
            response = self._request('projectile-settings', {
                'code': self.code, 'matchId': match_id, 'settings': validated_projectile_settings(settings),
            })
            return self._projectile_reply(response, match_id)

    @staticmethod
    def _projectile_reply(response, match_id):
        if response.get('matchId') != match_id:
            raise CommunityError('The projectile settings belong to another match.')
        try:
            return validated_projectile_settings(response.get('settings'))
        except ValueError as exc:
            raise CommunityError('Invalid projectile settings returned by the host.') from exc

    def _validated_target(self,match,name,*,spectator=False):
        if not isinstance(match,dict):raise CommunityError('Invalid match response.')
        if match.get('map', name) != name:
            raise CommunityError('The allocated match does not match the selected map.')
        fingerprint,match_id=match.get('contentHash'),match.get('id')
        pattern=r'[0-9a-f]{32}' if spectator else r'[A-Za-z0-9_-]{1,64}'
        if not isinstance(match_id,str) or not re.fullmatch(pattern,match_id):
            raise CommunityError('The server did not provide a valid match identity.')
        if self.map_label(name) is None and self.server_maps is not None and isinstance(name,str):
            # The host added this map after this Starter read its catalog (atl1, Dec 4): read it again
            # once, as the live match list does, instead of failing every retry until a restart.
            self.capabilities()
        if self.map_label(name) is None or not isinstance(fingerprint,str) or not re.fullmatch(r'[0-9a-f]{64}',fingerprint):
            raise CommunityError('The server did not provide a valid map version.')
        if spectator and match.get('role')!='spectator':
            raise CommunityError('The server did not provide an observer admission.')
        address,port=match.get('address'),match.get('port')
        if not isinstance(address,str) or type(port)is not int:
            raise CommunityError('The match endpoint is unavailable.')
        try:endpoint=destination(address+':'+str(port),self.policy,test_source=self.test_source)
        except ValueError as exc:raise CommunityError('The match endpoint is not approved by this client.')from exc
        target={'endpoint':endpoint,'map':name,'contentHash':fingerprint,'matchId':match_id}
        if 'manifestHash' in match:
            if not valid_sha(match['manifestHash']):
                raise CommunityError('The server sent an invalid map manifest hash.')
            target['manifestHash'] = match['manifestHash']
        if 'flagIndicators' in match:
            if type(match['flagIndicators']) is not bool:
                raise CommunityError('Invalid flag indicator policy.')
            target['flagIndicators'] = match['flagIndicators']
        if not spectator and 'speedCaps' in match:
            try:
                target['speedCaps'] = validated_speed_caps(match['speedCaps'])
            except ValueError as exc:
                raise CommunityError('Invalid match speed caps.') from exc
        if not spectator and 'clientRules' in match:
            # A bad value refuses the match: dropping it would make this player and the host disagree (#992).
            try:
                target['clientRules'] = validated_client_rules(match['clientRules'])
            except ValueError as exc:
                raise CommunityError('Invalid match settings for the game script.') from exc
        if not spectator and 'projectileSettings' in match:
            if type(match['projectileSettings']) is not bool:
                raise CommunityError('Invalid projectile settings capability.')
            target['projectileSettings'] = match['projectileSettings']
        if 'weather' in match:
            if type(match['weather']) is not bool:
                raise CommunityError('Invalid match weather policy.')
            target['weather'] = match['weather']
        if 'assetPacks' in match:
            # The exact pack.json files this match plays with (docs/ASSET_PACKS.md, #857).
            try:
                target['assetPacks'] = validated_announcement(match['assetPacks'])
            except ValueError as exc:
                raise CommunityError('Invalid match asset packs.') from exc
        if 'minimapVisibility' in match:
            if match['minimapVisibility'] not in ('hidden', 'hidden_if_sensorless'):
                raise CommunityError('Invalid match minimap policy.')
            target['minimapVisibility'] = match['minimapVisibility']
        if 'boundaryWall' in match:
            if type(match['boundaryWall']) is not bool:
                raise CommunityError('Invalid boundary wall policy.')
            target['boundaryWall'] = match['boundaryWall']
        if match.get('boundary') is not None:
            try:
                target['boundary'] = validated_boundary(match['boundary'])
            except ValueError as exc:
                raise CommunityError('Invalid match boundary settings.') from exc
        if spectator:target['role']='spectator'
        return target

    def live_matches(self, *, open_only=False):
        route = OPEN_LOBBIES_ROUTE if open_only else 'matches'
        with self.lock:
            value=self._request(route,use_lobby_token=False)
            matches=value.get('matches')
            if not isinstance(matches,list):raise CommunityError('Invalid live match list.')
            rosters = value.get('matchRosters', {})
            if not isinstance(rosters, dict):
                raise CommunityError('Invalid live match rosters.')
            modes = value.get('matchModes', {})
            if not isinstance(modes, dict) or any(not isinstance(mode, str) or LISTED_MODE.fullmatch(mode) is None
                                                  for mode in modes.values()):
                raise CommunityError('Invalid live match modes.')
            limits = value.get('matchLimits', {})
            if not isinstance(limits, dict):
                raise CommunityError('Invalid live match limits.')
            seen=set();result=[]
            fields={'id','map','label','playerCount','playerCapacity','spectatorCount','spectatorCapacity','canSpectate'}
            admission_fields = {'locked', 'canJoin', 'rejoin', 'joinReason', 'teamCounts'}
            for item in matches:
                if (not isinstance(item, dict) or not fields <= item.keys() <= fields | admission_fields | {'contentHash', 'manifestHash'}
                        or not isinstance(item['id'], str)
                        or any(key in item and not valid_sha(item[key]) for key in ('contentHash', 'manifestHash'))
                        or re.fullmatch('[0-9a-f]{32}',item['id'])is None or item['id']in seen
                        or not valid_id(item['map']) or not valid_label(item['label'])
                        or type(item['canSpectate'])is not bool
                        or any(type(item[k])is not int or item[k]<0 for k in
                               ('playerCount','playerCapacity','spectatorCount','spectatorCapacity'))
                        or item['playerCount']>item['playerCapacity']):
                    raise CommunityError('Invalid live match list.')
                if admission_fields & item.keys():
                    counts = item.get('teamCounts')
                    if (not admission_fields <= item.keys()
                            or any(type(item[key]) is not bool for key in ('locked', 'canJoin', 'rejoin'))
                            or not isinstance(item['joinReason'], str) or len(item['joinReason']) > 160
                            or item['canJoin'] == bool(item['joinReason'])
                            or not isinstance(counts, dict) or set(counts) != {'blue', 'red'}
                            or any(type(value) is not int or not 0 <= value <= 12 for value in counts.values())
                            or sum(counts.values()) != item['playerCount']):
                        raise CommunityError('Invalid player admission details.')
                seen.add(item['id']);result.append(dict(item))
            blocks = value.get('matchTeamBlocks', {})
            if not isinstance(blocks, dict) or not blocks.keys() <= seen:
                raise CommunityError('Invalid live team choices.')
            if not rosters.keys() <= seen:
                raise CommunityError('Invalid live match rosters.')
            if not limits.keys() <= seen:
                raise CommunityError('Invalid live match limits.')
            if not modes.keys() <= seen:
                raise CommunityError('Invalid live match modes.')
            for item in result:
                if item['id'] in blocks:
                    reasons = blocks[item['id']]
                    if (not isinstance(reasons, dict) or not reasons.keys() <= {'auto', 'blue', 'red'}
                            or any(not isinstance(reason, str) or not 1 <= len(reason) <= 160
                                   or not reason.isprintable() for reason in reasons.values())):
                        raise CommunityError('Invalid live team choices.')
                    item['teamBlocks'] = dict(reasons)
                if item['id'] in modes:
                    item['matchMode'] = modes[item['id']]
                roster = rosters.get(item['id'])
                if item['id'] in rosters:
                    if (not isinstance(roster, list) or len(roster) != item['playerCount']
                            or len(roster) > 24 or any(not isinstance(row, dict) or set(row) != {'name', 'team'}
                            or row['team'] not in ('blue', 'red') for row in roster)):
                        raise CommunityError('Invalid live match roster.')
                    try:
                        item['roster'] = [dict(row, name=display_name(row['name'])) for row in roster]
                    except ValueError as exc:
                        raise CommunityError('Invalid live match display name.') from exc
                if item['id'] in limits:
                    try:
                        item['matchLimits'] = validated_match_limits(limits[item['id']])
                    except ValueError as exc:
                        raise CommunityError(str(exc)) from exc
            lobbies = value.get('lobbies', [])
            if not isinstance(lobbies, list) or len(lobbies) > 128:
                raise CommunityError('Invalid setup lobby list.')
            setup_fields = {'id', 'map', 'label', 'matchMode', 'playerCount', 'playerCapacity', 'canJoin', 'joinReason'}
            for item in lobbies:
                if (not isinstance(item, dict) or item.keys() != setup_fields
                        or not isinstance(item['id'], str) or re.fullmatch('[0-9a-f]{32}', item['id']) is None
                        or item['id'] in seen or not valid_id(item['map']) or not valid_label(item['label'])
                        or not isinstance(item['matchMode'], str) or LISTED_MODE.fullmatch(item['matchMode']) is None
                        or type(item['playerCount']) is not int or type(item['playerCapacity']) is not int
                        or not 1 <= item['playerCount'] <= item['playerCapacity'] <= 24
                        or type(item['canJoin']) is not bool or not isinstance(item['joinReason'], str)
                        or len(item['joinReason']) > 160 or item['canJoin'] == bool(item['joinReason'])):
                    raise CommunityError('Invalid setup lobby list.')
                seen.add(item['id'])
                result.append(dict(item, setup=True, canSpectate=False))
            # FIX(lobby-browser-state) T3FrontEndClient#1054: say when a listed match or lobby is between two states.
            # Depends on: the optional matchStates and lobbyStates of the server, by listed id. A server without them
            # and a state this Starter doesn't know show the row as before.
            for name, known in (('matchStates', LISTED_MATCH_STATES), ('lobbyStates', LISTED_LOBBY_STATES)):
                states = value.get(name, {})
                if not isinstance(states, dict):
                    raise CommunityError('Invalid live match states.')
                for item in result:
                    state = states.get(item['id'])
                    if isinstance(state, str) and state in known and bool(item.get('setup')) == (name == 'lobbyStates'):
                        item['stateLabel'] = known[state]
            # FIX(lobby-always-listed) T3BackEndServer#1534: the server says when a match's details are out of date.
            # Depends on: matchDetailsStale beside the lists; a server without it shows the rows as before.
            if value.get('matchDetailsStale') is True:
                for item in result:
                    if not item.get('setup'):
                        item.setdefault('stateLabel', 'Updating')
            # A host can change its catalog between the handshake and the live match list.
            # Refresh only after validating the response shape, counts and roster fields.
            def catalog_matches():
                return all(self.map_label(item['map']) == item['label'] for item in result)

            if not catalog_matches():
                if self.server_maps is not None:
                    self.capabilities()
                if not catalog_matches():
                    raise CommunityError('Invalid live match list.')
            # _request's existing 64 KiB wire bound limits the whole projection.
            return result

    def _watch_response(self,value,*,expected_watch_id=None):
        watch=value.get('watch')
        if not isinstance(watch,dict) or set(watch)!={'watchId','token','match'}:
            raise CommunityError('Invalid observer session response.')
        watch_id,token=watch['watchId'],watch['token']
        if (not isinstance(watch_id,str) or re.fullmatch('[A-Za-z0-9_-]{16,64}',watch_id)is None
                or not isinstance(token,str) or not token.isascii() or not 32<=len(token)<=128
                or (expected_watch_id is not None and (watch_id!=expected_watch_id or token!=self._watch_tokens.get(watch_id)))):
            raise CommunityError('Invalid observer session response.')
        match=watch['match']
        target=self._validated_target(match,match.get('map')if isinstance(match,dict)else None,spectator=True)
        target['watchId']=watch_id
        return watch_id,token,target

    def spectate(self,match_id,name):
        with self.lock:
            if self._watch_tokens:raise CommunityError('Stop watching the current match first.')
            value=self._request('spectate',{'matchId':match_id,'name':name},use_lobby_token=False)
            watch_id,token,target=self._watch_response(value)
            if target['matchId']!=match_id:raise CommunityError('Observer admission belongs to another match.')
            self._watch_tokens[watch_id]=token
            return target

    def spectator_target(self,watch_id):
        with self.lock:
            token=self._watch_tokens.get(watch_id)
            if token is None:raise CommunityError('No observer session is available.','spectator_session_invalid')
            try:
                value=self._request('spectator-state',{'watchId':watch_id},spectator_token=token,use_lobby_token=False)
            except CommunityError as exc:
                if exc.code=='spectator_session_invalid':self._watch_tokens.pop(watch_id,None)
                raise
            return self._watch_response(value,expected_watch_id=watch_id)[2]

    def release_spectator(self,watch_id):
        with self.lock:
            token=self._watch_tokens.get(watch_id)
            if token is None:return False
            try:
                value=self._request('spectator-release',{'watchId':watch_id},spectator_token=token,use_lobby_token=False)
            except CommunityError as exc:
                if exc.code=='spectator_session_invalid':self._watch_tokens.pop(watch_id,None)
                raise
            if value.get('released')is not True or value.get('watchId')!=watch_id:
                raise CommunityError('Invalid observer release response.')
            self._watch_tokens.pop(watch_id,None)
            return True
