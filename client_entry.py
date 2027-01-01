"""Canonical packaged client entry, copied as client.py by candidate builders.

Prepared-client baseline: frozen Worldbuilding-20261102-r1/client.py,
SHA256 3baeb559c717aaad2316cdd2298e9c8e521cf373f87c358a398064dbaf8ce190.
Source manifest SHA256 740081ed79694c486fcff871b4e5ff3329100e5f7407eaf01985d3ed4c44a009.
"""
import argparse
from contextlib import ExitStack, nullcontext
import json
import math
import os
import re
from startup_progress import report as startup_progress
from startup_paths import installation_options
from pathlib import Path
import sys
import threading
import uuid
from dynamic_destination import ISOLATED_TEST_SOURCES,destination as validate_destination
from runtime_health import runtime_failure
from client_support import (ROOT, REL, engine_command_line, save,
                            verify_package, discover_game, verify_game, running_image)

MODE = '/Game/Topaz/Game/BP_TopazGameMode_CTF_Persistent_BotBackfill.BP_TopazGameMode_CTF_Persistent_BotBackfill_C'
SPECTATOR_CONTRACT = 'native-spectator-v1'

# The signed Direct release can refresh weather independently of the archive.
# A full archive can also supply the runtime and map descriptors on its own.
_SIGNED_WEATHER_MODULE = None
_SIGNED_PROJECTILE_INHERITANCE_MODULE = None


def install_projectile_runtime(template, run, settings):
    from community_transport import projectile_runtime_lua, projectile_settings_payload
    runtime = _SIGNED_PROJECTILE_INHERITANCE_MODULE
    if runtime is None:
        runtime = (ROOT/'runtime-fixes/projectile_inheritance.lua').read_text(encoding='utf-8')
    path = run/'projectile-inheritance.txt'
    definition, tick = 'local configure_weather=', '    configure_weather(gs,pc)\n'
    if template.count(definition) != 1 or template.count(tick) != 1:
        raise ValueError('The client projectile runtime cannot bind this version of the client.')
    with path.open('xb') as stream:
        stream.write(projectile_settings_payload(settings))
    return (template.replace(definition, projectile_runtime_lua(runtime, file=path.as_posix()) + definition)
            .replace(tick, tick + '    applyProjectileInheritance(gs:GetWorld(),pc)\n'))

_SIGNED_SOUNDTRACK_PLAYER = None

def weather_runtime_path(root, run, package):
    if _SIGNED_WEATHER_MODULE is not None:
        path = run / 'weather.lua'
        with path.open('xb') as output:
            output.write(_SIGNED_WEATHER_MODULE)
        return path
    if any(row['path'] == 'lua/weather.lua' for row in package['files']):
        return root / 'lua/weather.lua'
    return root / 'lua/snowblind_weather.lua'

SOUND_SETS = ('T1', 'T2', 'TV', 'TA', 'T3', 'PR', 'CW')
PACK_EVENT_ID = re.compile(r'(?:liquid|armor|weapon|explosion|powered|vehicle|flag|ui|vox|music)(\.[a-z0-9_]+){1,6}')
PACK_ASSET = re.compile(r'/Game/Community(?:/[A-Za-z0-9_-]+)+/([A-Za-z0-9_]+)(?:[.]([A-Za-z0-9_]+))?')
SOURCE_SOUND_EVENT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,255}')
MAX_SOUND_PACK = 32 * 1024**2
MAX_MAP_SOUND_WAVES = 16384


def pack_asset_path(asset):
    if not isinstance(asset, str) or len(asset) > 416 or not (name := PACK_ASSET.fullmatch(asset)):
        return None
    package, obj = name.groups()
    if obj is not None and obj != package:
        return None
    return asset if obj else f'{asset}.{package}'


def pack_controls(binding):
    limits = {'volume': (0, 4, 1), 'pitch': (0.1, 4, 1),
              'volume_jitter': (0, 1, 0), 'pitch_jitter': (0, 1, 0)}
    fields = {}
    for name, (minimum, maximum, default) in limits.items():
        value = binding.get(name, default)
        if type(value) not in (int, float) or not minimum <= value <= maximum:
            return None
        fields[name] = value
    if 'attenuation' in binding:
        if not (asset := pack_asset_path(binding['attenuation'])):
            return None
        fields['attenuation'] = asset
    return fields


def pack_event_asset(graph):
    # A match track is one persistent component. More involved graphs can be
    # cooked into a SoundCue and linked with a direct asset binding.
    for _ in range(17):
        if not isinstance(graph, dict):
            return None
        if graph.get('kind') == 'wave':
            return graph.get('asset')
        children = graph.get('children')
        if graph.get('kind') != 'looping' or not isinstance(children, list) or len(children) != 1:
            return None
        graph = children[0]
    return None


def pack_event_sound(graph):
    """Use a verified wave, looping wave or weighted wave cue."""
    if asset := pack_asset_path(pack_event_asset(graph)):
        return {'asset': asset}
    if not isinstance(graph, dict) or graph.get('kind') != 'random':
        return None
    children, properties = graph.get('children'), graph.get('properties', {})
    if not isinstance(children, list) or not 1 <= len(children) <= 32 or not isinstance(properties, dict):
        return None
    weights = properties.get('Weights', [1] * len(children))
    if (not isinstance(weights, list) or len(weights) != len(children)
            or any(type(weight) not in (int, float) or not 0 <= weight <= 1e6 for weight in weights)):
        return None
    choices = []
    for child, weight in zip(children, weights):
        if weight <= 0:
            continue
        asset = pack_asset_path(pack_event_asset(child))
        if not asset:
            return None  # Use a cooked cue binding for graphs the client cannot interpret.
        choices.append({'asset': asset, 'weight': weight})
    if choices:
        return {'choices': choices}


# FIX(pack-cue-graph-player) T3FrontEndClient#943: a pack cue plays by its own graph, as UE3 plays it: Looping runs
# its subtree again (endless or its counted passes), Delay waits a new time each pass (the first included), Random
# picks again by its weights (without replacement when the cue or the class says so), Concatenator plays in order,
# Mixer and DistanceCrossFade play together, Modulator rolls volume and pitch each pass, Attenuation fades by the
# cue's own distance model. Every value is the pack's: what a node saved, else the game's class default the pack
# carries (node_defaults); a pack without class defaults gets no plans and its cues play as before.
# Depends on: the ENV pack's node_defaults and graphs (Tribes3MapTool#773); a wave asset imported looping exactly when
# a looping node replays it with no delay or concatenator between (sound-pack-loop-semantics), here 'hold'.
CUE_PLAN_DEPTH, CUE_PLAN_NODES = 32, 512
CUE_DISTANCE_MODELS = {'ATTENUATION_Linear': 'linear', 'ATTENUATION_Logarithmic': 'log',
                       'ATTENUATION_Inverse': 'inverse', 'ATTENUATION_LogReverse': 'logreverse',
                       'ATTENUATION_NaturalSound': 'natural'}
CUE_PASS_NODES = {'oscillator', 'modulatorcontinuous'}  # played through; named, not modelled


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def pack_cue_plan(event, defaults, durations, why=None):
    """The Lua plan for one pack event's graph, or None when the pack can't play it as UE3 does; ``why`` (a set)
    collects the node kinds or reasons that left it out."""
    if not isinstance(event, dict) or not isinstance(defaults, dict):
        return None
    why = set() if why is None else why
    budget, passed = [CUE_PLAN_NODES], set()

    def value(node, kind, name):
        saved = node.get('properties') if isinstance(node.get('properties'), dict) else {}
        found = saved.get(name, (defaults.get(kind) or {}).get(name))
        return found

    def numbers(node, kind, *names):
        found = [value(node, kind, name) for name in names]
        return found if all(_number(item) for item in found) else None

    def compile_node(node, looped, depth):
        budget[0] -= 1
        if budget[0] < 0 or depth > CUE_PLAN_DEPTH:
            why.add('too_large')
            return None
        if not isinstance(node, dict):
            why.add('empty_input')
            return None
        kind = node.get('kind')
        children = node.get('children') if isinstance(node.get('children'), list) else []
        if kind == 'wave':
            asset = pack_asset_path(node.get('asset'))
            duration = durations.get(node.get('asset'))
            # FIX(pack-wave-gain-once) #943: the wave's own Volume and Pitch are on the imported SoundWave and the
            # engine applies them to every play (UE 5.3 SoundWave.cpp:2928, :2932), so the plan carries no wave volume
            # and its pitch ('tp') only times the wave, never the spawn: applied here too, they would count twice.
            # Depends on: sound-pack-wave-gain in the Map Tool's import (the pack's waves imported at their own values).
            gains = numbers(node, 'wave', 'Pitch')
            if not asset or not _number(duration) or duration <= 0 or not gains:
                why.add('wave_without_asset_or_length')
                return None
            return {'k': 'wave', 'a': asset, 'd': duration, 'tp': gains[0], 'hold': looped}
        if kind in ('concatenator', 'mixer', 'random', 'distancecrossfade'):
            # A concatenator, or a random of several choices (picked again each pass), ends a seamless loop, as the
            # Map Tool imports it (sound-pack-loop-semantics); a mixer keeps its parent's.
            ends_loop = kind == 'concatenator' or kind == 'random' and len(children) > 1
            compiled = [compile_node(child, looped and not ends_loop, depth + 1) for child in children]
            if kind == 'concatenator':
                # Each input's InputVolume, 1.0 for one none saved (UE 5.3 SoundNodeConcatenator.cpp:100-101).
                volumes = value(node, 'concatenator', 'InputVolume')
                if not isinstance(volumes, list) or len(volumes) != len(children):
                    volumes = [1.0] * len(children)
                pairs = [(child, volume) for child, volume in zip(compiled, volumes) if child and _number(volume)]
                return {'k': 'seq', 'c': [child for child, _ in pairs], 'iv': [v for _, v in pairs]} if pairs else None
            if kind == 'random':
                weights = value(node, 'random', 'Weights')
                if not isinstance(weights, list) or len(weights) != len(children):
                    return None
                pairs = [(child, weight) for child, weight in zip(compiled, weights)
                         if child and _number(weight) and weight > 0]
                if not pairs:
                    return None
                return {'k': 'rand', 'c': [child for child, _ in pairs], 'w': [weight for _, weight in pairs],
                        'norep': value(node, 'random', 'bRandomizeWithoutReplacement') is True}
            if kind == 'mixer':
                volumes = value(node, 'mixer', 'InputVolume')
                if not isinstance(volumes, list) or len(volumes) != len(children):
                    volumes = [1.0] * len(children)  # none saved: 1.0 per input (UE 5.3 SoundNodeMixer.cpp)
                pairs = [(child, volume) for child, volume in zip(compiled, volumes) if child and _number(volume)]
                return {'k': 'mix', 'c': [child for child, _ in pairs], 'iv': [v for _, v in pairs]} if pairs else None
            bands = value(node, 'distancecrossfade', 'CrossFadeInput')
            if not isinstance(bands, list) or len(bands) != len(children):
                return None
            keys = ('FadeInDistanceStart', 'FadeInDistanceEnd', 'FadeOutDistanceStart', 'FadeOutDistanceEnd', 'Volume')
            pairs = [(child, [band.get(key, 1.0 if key == 'Volume' else 0.0) for key in keys])
                     for child, band in zip(compiled, bands) if child and isinstance(band, dict)]
            pairs = [(child, band) for child, band in pairs if all(_number(item) for item in band)]
            return {'k': 'xfade', 'c': [child for child, _ in pairs], 'b': [band for _, band in pairs]} if pairs else None
        if not children:
            known = kind in CUE_PASS_NODES or kind in ('looping', 'delay', 'modulator', 'attenuation')
            why.add(f'{kind}_without_input' if known else f'node:{str(kind)[:40]}')
            return None
        if kind in CUE_PASS_NODES:
            passed.add(kind)
            return compile_node(children[0], looped, depth + 1)
        if kind == 'looping':
            child = compile_node(children[0], True, depth + 1)
            if not child:
                return None
            if value(node, 'looping', 'bLoopIndefinitely') is not False:
                return {'k': 'loop', 'n': -1, 'c': child}
            counts = numbers(node, 'looping', 'LoopCountMin', 'LoopCountMax')
            return {'k': 'loop', 'n': counts, 'c': child} if counts else None
        if kind == 'delay':
            child = compile_node(children[0], False, depth + 1)
            times = numbers(node, 'delay', 'DelayMin', 'DelayMax') or [0.0, 0.0]  # unsaved and no default: no wait
            return {'k': 'delay', 'lo': times[0], 'hi': max(times), 'c': child} if child else None
        if kind == 'modulator':
            child = compile_node(children[0], looped, depth + 1)
            ranges = numbers(node, 'modulator', 'VolumeMin', 'VolumeMax', 'PitchMin', 'PitchMax')
            return {'k': 'mod', 'v': ranges[:2], 'p': ranges[2:], 'c': child} if child and ranges else None
        if kind == 'attenuation':
            child = compile_node(children[0], looped, depth + 1)
            radii = numbers(node, 'attenuation', 'RadiusMin', 'RadiusMax')
            model = CUE_DISTANCE_MODELS.get(value(node, 'attenuation', 'DistanceAlgorithm') or 'ATTENUATION_Linear')
            db = value(node, 'attenuation', 'dBAttenuationAtMax')
            if not child or not radii or not model or (model == 'natural' and not _number(db)):
                return None
            return {'k': 'att', 'c': child, 'r': radii, 'm': model, 'db': db if _number(db) else 0,
                    'on': value(node, 'attenuation', 'bAttenuate') is not False,
                    'spatial': value(node, 'attenuation', 'bSpatialize') is not False}
        why.add(str(kind)[:40] if kind in ('looping', 'delay', 'modulator', 'attenuation') else f'node:{str(kind)[:40]}')
        return None  # a node kind this player does not know, or a node without its values: the cue keeps today's path

    root = compile_node(event.get('graph'), False, 0)
    gains = [value(event, 'cue', name) for name in ('VolumeMultiplier', 'PitchMultiplier', 'MaxConcurrentPlayCount')]
    if not root or not all(_number(item) for item in gains):
        return None
    # The cue's MaxConcurrentPlayCount, kept for cues played by events (one-shots); placed rows have no cue cap.
    # A cap below 1 counts as 1, as UE 5.3 upgrades it (SoundBase.cpp:210); TA saves only 32 and 64.
    plan = {'root': root, 'v': gains[0], 'p': gains[1], 'max': max(1, int(gains[2]))}
    if passed:
        plan['passed'] = sorted(passed)
    return plan


# FIX(ta-music-cue-gains) T3BackEndServer#657: a MUS pack's source cues keep their own mix: the cue's
# VolumeMultiplier as 'gain', and a fixed-volume modulator under a looping wave (TA's flag cues) as the choice's
# 'gain'. Only the music player reads them; any other node leaves the event to pack_event_sound as before.
# Depends on: the MUS pack's event 'properties' carrying the SoundCue's VolumeMultiplier (sound_packs.py).
def music_event_sound(event):
    """A MUS event with its source gains, or None when its graph is not waves, loops and fixed modulators."""
    def gain_of(value):
        return type(value) in (int, float) and 0 < value <= 16

    def leaf(graph):
        gain = 1.0
        for _ in range(17):
            if not isinstance(graph, dict):
                return None
            kind, children = graph.get('kind'), graph.get('children')
            if kind == 'wave':
                asset = pack_asset_path(graph.get('asset'))
                return (asset, gain) if asset else None
            if kind not in ('looping', 'modulator') or not isinstance(children, list) or len(children) != 1:
                return None
            if kind == 'modulator':
                fields = graph.get('properties', {})
                if not isinstance(fields, dict):
                    return None
                low, high = fields.get('VolumeMin', 1.0), fields.get('VolumeMax', 1.0)
                if (low != high or not gain_of(low)
                        or fields.get('PitchMin', 1.0) != 1.0 or fields.get('PitchMax', 1.0) != 1.0):
                    return None
                gain *= low
            graph = children[0]
        return None

    properties = event.get('properties', {}) if isinstance(event, dict) else None
    if not isinstance(properties, dict):
        return None
    cue_gain = properties.get('VolumeMultiplier', 1.0)
    if not gain_of(cue_gain):
        return None
    graph = event.get('graph')
    if found := leaf(graph):
        return {'asset': found[0], 'gain': cue_gain * found[1]}
    if not isinstance(graph, dict) or graph.get('kind') != 'random':
        return None
    children, weights = graph.get('children'), graph.get('properties', {}).get('Weights')
    if not isinstance(children, list) or not 1 <= len(children) <= 32:
        return None
    weights = [1] * len(children) if weights is None else weights
    if (not isinstance(weights, list) or len(weights) != len(children)
            or any(type(weight) not in (int, float) or not 0 <= weight <= 1e6 for weight in weights)):
        return None
    choices = []
    for child, weight in zip(children, weights):
        if weight <= 0:
            continue
        if not (found := leaf(child)):
            return None
        choices.append({'asset': found[0], 'weight': weight, 'gain': found[1]})
    return {'choices': choices, 'gain': cue_gain} if choices else None


# The first released T2-ENV pack has two exit waves with a quiet lead-in (#332).
# Pin both the compressed samples and their decoder metadata so a recook with
# the same package name does not inherit an offset measured on different audio.
T2_EXIT_START_TIMES = {
    'SW_general_water_exit': (
        '3e35c72e3fa7792997c37b5086a314faa8654dea8eb1ee3a2316d39638fc17a4',
        '7a396bb6fcc27c6eef88fb494e3765dbe663bb0fef88195419f948abf2fa4b56',
        0.060,
    ),
    'SW_general_water_exit2': (
        '67ac886b4b2fa9561275314d1ec7324aefa80c6f977157d69d8234d93ed2fffa',
        'a2784bbd70e7cbfdb7ac6d61613221ba4912c6ddea4999bf9b02e8ba9381d92c',
        0.020,
    ),
}


def apply_t2_exit_start_times(bindings, files):
    prefix = 'Community/SoundPacks/T2/ENV/Armor'
    for name, (bulk_hash, export_hash, start_time) in T2_EXIT_START_TIMES.items():
        stem = f'{prefix}/{name}'
        if (files.get(f'content/{stem}.ubulk', {}).get('sha256') != bulk_hash
                or files.get(f'content/{stem}.uexp', {}).get('sha256') != export_hash):
            continue
        asset = f'/Game/{stem}.{name}'
        for event, binding in bindings.items():
            if (event == 'liquid.water.exit' or event.startswith('liquid.water.exit.')) and binding.get('asset') == asset:
                binding['start_time'] = start_time


# TA-ENV 2026.11.29.001 lists these waves without canonical vehicle events.
# Require both identifiers from the verified descriptor. An author's binding
# (including a deliberately empty one) takes precedence over this bridge.
TA_VEHICLE_SOUNDS = {
    'ui.vehicle.request': 'AUD_UI_VehicleStation/Use_Station/SW_AUD_ENV_VehicleSpawnStation_1',
    'ui.vehicle.denied': 'AUD_UI_VehicleStation/Vehicle_Access/SW_AUD_UI_AccessVehicleStation_Denied',
    'vehicle.grav_cycle.wake': 'AUD_VEH_GravBike/Buildup/SW_AUD_VEH_GravBike_3P_BuildUp',
    'vehicle.grav_cycle.engine': 'AUD_VEH_GravBike/Engine_LP/SW_AUD_VEH_GravBike_Engine_LP_Idle',
    'vehicle.grav_cycle.engine.fast': 'AUD_VEH_GravBike/Engine_LP/SW_AUD_VEH_GravBike_Engine_LP_Fast',
    'vehicle.grav_cycle.boost': 'AUD_VEH_GravBike/Speed_Boost/SW_AUD_VEH_GravBike_3P_SpeedBoost',
    'vehicle.grav_cycle.explode': 'AUD_VEH_GravBike/Explosion/SW_AUD_VEH_GravBike_Explosion_1',
    'vehicle.assault_tank.wake': 'AUD_VEH_Beowulf/Buildup/SW_AUD_VEH_Beowulf_Engine_BuildUp_1',
    'vehicle.assault_tank.engine': 'AUD_VEH_Beowulf/Engine_LP/SW_AUD_VEH_Beowulf_Engine_Idle_LP_1',
    'vehicle.assault_tank.engine.fast': 'AUD_VEH_Beowulf/Engine_LP/SW_AUD_VEH_Beowulf_Engine_Fast_LP_1',
    'vehicle.assault_tank.boost': 'AUD_VEH_Beowulf/Speed_Boost/SW_AUD_VEH_Beowulf_SpeedBoost_1',
    'vehicle.assault_tank.explode': 'AUD_VEH_Beowulf/Vehicle_Explosion/SW_AUD_VEH_Beowulf_Explosion_1',
    'vehicle.scout_flier.wake': 'AUD_VEH_Shrike/Buildup/SW_AUD_VEH_Shrike_Engine_BuildUp_1',
    'vehicle.scout_flier.engine': 'AUD_VEH_Shrike/Engine_LP/SW_AUD_VEH_Shrike_Engine_LP_Idle',
    'vehicle.scout_flier.engine.fast': 'AUD_VEH_Shrike/Engine_LP/SW_AUD_VEH_Shrike_Engine_LP_Fast',
    'vehicle.scout_flier.boost': 'AUD_VEH_Shrike/Jet_Boost/SW_AUD_VEH_Shrike_JetBoost_4',
    'vehicle.scout_flier.explode': 'AUD_VEH_Shrike/Explosion/SW_AUD_VEH_Shrike_VehicleExplosion_1',
}


# FIX(vehicle-weapon-cues) #674
# Depends on: the source cue identities in backend docs/TA_VEHICLE_WEAPONS.md and TA-ENV's wave inventory.
# Do not turn a sustained gunner loop into one new voice per bullet.
TA_SHOT_CUES = {
    'vehicle.grav_cycle.fire': 'AUD_VEH_GravBike.Fire.A_CUE_GravBike_3P_Fire',
    'vehicle.grav_cycle.impact': 'AUD_VEH_GravBike.Impact_Explosion.A_CUE_VEH_GravBike_ImpactExplosion',
    'vehicle.scout_flier.fire': 'AUD_VEH_Shrike.Fire.A_CUE_VEH_Shrike_3P_Fire_1',
    'vehicle.scout_flier.impact': 'AUD_VEH_Shrike.Impact_Explosion.A_CUE_VEH_Shrike_ImpactExplosion',
    'vehicle.assault_tank.fire': 'AUD_VEH_Beowulf.Fire.A_CUE_VEH_Beowulf_Fire',
    'vehicle.assault_tank.impact': 'AUD_VEH_Beowulf.Projectile_Explosion.A_CUE_VEH_Beowulf_ProjectileExplosion',
    'vehicle.assault_tank.gunner.impact': 'AUD_PC_BulletImpact.Terrain.A_CUE_PC_BulletImpact_Dirt',
}


def _ta_shot_bindings(bindings, document, listed):
    assets = {pack_asset_path(path) for _, path in listed if path.startswith('/Game/Community/SoundPacks/TA/ENV/')}
    for event, name in TA_SHOT_CUES.items():
        if event in document.get('bindings', {}):
            continue
        rows = [r for r in document.get('events', ()) if isinstance(r, dict) and r.get('id') == name]
        if len(rows) != 1:
            continue
        graph = rows[0].get('graph')
        sound = pack_event_sound(graph)
        if not sound:
            continue
        nodes = graph['children'] if graph.get('kind') == 'random' else [graph]
        if any(not isinstance(node, dict) or node.get('kind') != 'wave' for node in nodes):
            continue
        if all(choice['asset'] in assets for choice in sound.get('choices', [sound])):
            bindings[event] = {'event': name}


def apply_ta_vehicle_sounds(bindings, document):
    waves = document.get('waves')
    if not isinstance(waves, list):
        return
    listed = {(w.get('object_path'), w.get('asset')) for w in waves
              if isinstance(w, dict) and isinstance(w.get('object_path'), str) and isinstance(w.get('asset'), str)}
    _ta_shot_bindings(bindings, document, listed)
    for event, suffix in TA_VEHICLE_SOUNDS.items():
        asset = '/Game/Community/SoundPacks/TA/ENV/' + suffix
        source = suffix.replace('/SW_', '/').replace('/', '.')
        if event not in document.get('bindings', {}) and (source, asset) in listed:
            bindings[event] = {'asset': pack_asset_path(asset)}


def apply_t2_vehicle_sounds(bindings, document, waves):
    """Match only the T2-ENV vehicle cues with known source, cooked name and loop mode."""
    names = {'ui.vehicle.enter': 'mount', 'ui.vehicle.exit': 'mount_dis',
             'vehicle.scout_flier.fire': 'shrike_blaster'}
    for role, source in (('grav_cycle', 'outrider'), ('assault_tank', 'tank'), ('scout_flier', 'shrike')):
        for action in ('engine', 'boost'):
            names[f'vehicle.{role}.{action}'] = f'{source}_{action}'
    for event, stem in names.items():
        if event in document.get('bindings', {}):
            continue
        asset = f'/Game/Community/SoundPacks/T2/ENV/Vehicles/SW_{stem}'
        if any(isinstance(w, dict) and w.get('object_path') == f'audio/fx/vehicles/{stem}.wav'
               and w.get('asset') == asset and isinstance(w.get('properties'), dict)
               and w['properties'].get('looping') is event.endswith('.engine') for w in waves):
            bindings[event] = {'asset': pack_asset_path(asset)}


def packaged_sounds(root, files, path, kind, *, sound_set=None, map_id=None, pack_type=None, wave_index=None,
                    reverb_index=None, cue_index=None):
    from hashlib import sha256

    row = files.get(path)
    if row is None:
        return None
    target = root / path
    size = row['bytes']
    if type(size) is not int or not 0 < size <= MAX_SOUND_PACK or target.resolve(strict=True) != target:
        raise ValueError(f'Invalid packaged sound descriptor: {path}')
    with target.open('rb') as stream:
        raw = stream.read(size + 1)
    if len(raw) != size or sha256(raw).hexdigest() != row['sha256']:
        raise ValueError(f'Sound descriptor failed package verification: {path}')
    document = json.loads(raw)
    if (not isinstance(document, dict) or type(document.get('format')) is not int
            or document['format'] != 1 or document.get('kind') != kind or document.get('set') not in SOUND_SETS
            or (sound_set is not None and sound_set != document['set'])
            or (map_id is not None and document.get('map_id') != map_id)
            or (pack_type is not None and (document.get('pack_type') != pack_type
                                           or document.get('pack') != f'{sound_set}-{pack_type}'))):
        raise ValueError(f'Invalid sound descriptor identity: {path}')
    event_rows, binding_rows = document.get('events', []), document.get('bindings', {})
    if not isinstance(event_rows, list) or not isinstance(binding_rows, dict):
        raise ValueError(f'Invalid packaged sound rows: {path}')
    events, bindings, cue_events = {}, {}, {}
    for event in event_rows:
        if not isinstance(event, dict):
            continue
        event_id = event.get('id')
        if isinstance(event_id, str) and SOURCE_SOUND_EVENT.fullmatch(event_id):
            if cue := pack_event_sound(event.get('graph')):
                events[event_id] = cue
            # As ta-music-cue-gains: the gains reach only the music-state player (cue_events), so an existing
            # music.match binding plays exactly as before.
            if pack_type == 'MUS' and (gained := music_event_sound(event)):
                cue_events[event_id] = gained
    for event_id in sorted(binding_rows):
        if not PACK_EVENT_ID.fullmatch(event_id):
            continue
        category = event_id.split('.', 1)[0]
        if ((pack_type == 'ENV' and category in ('music', 'vox'))
                or (pack_type == 'MUS' and category != 'music')):
            continue
        binding = binding_rows[event_id]
        if not isinstance(binding, dict) or len(binding.keys() & {'asset', 'assets', 'event'}) != 1:
            continue
        controls = pack_controls(binding)
        if controls is None:
            continue
        if asset := pack_asset_path(binding.get('asset')):
            bindings[event_id] = {**controls, 'asset': asset}
        elif (isinstance(binding.get('event'), str) and SOURCE_SOUND_EVENT.fullmatch(binding['event'])
              and (kind != 'pack' or binding['event'] in events)):
            bindings[event_id] = {**controls, 'event': binding['event']}
        elif isinstance(binding.get('assets'), list) and 1 <= len(binding['assets']) <= 32:
            options = [pack_asset_path(asset) for asset in binding['assets']]
            weights = binding.get('weights', [1] * len(options))
            if (isinstance(weights, list) and len(weights) == len(options)
                    and all(type(w) in (int, float) and 0 <= w <= 1e6 for w in weights)
                    and any(weights) and all(options)):
                bindings[event_id] = {**controls, 'choices': [{'asset': asset, 'weight': weight}
                                      for asset, weight in zip(options, weights) if weight > 0]}
    if kind == 'pack' and sound_set == 'TA' and pack_type == 'ENV':
        apply_ta_vehicle_sounds(bindings, document)
    if kind == 'pack' and sound_set == 'T2' and pack_type == 'ENV':
        apply_t2_exit_start_times(bindings, files)
        # The first T2-ENV release lists these sounds in its wave inventory without canonical bindings.
        waves = document.get('waves')
        if isinstance(waves, list):
            apply_t2_vehicle_sounds(bindings, document, waves)
            sounds = [('armor.jet.underwater', 'thrust_uw', True),
                      ('armor.underwater.bubbles', 'bubbletrail2', True),
                      ('armor.underwater.breath', 'breath_uw', True),
                      ('armor.underwater.breath.female', 'breath_fem_uw', True),
                      ('armor.underwater.breath.bioderm', 'breath_bio_uw', True)]
            for weight, prefix in (('light', 'light'), ('medium', 'med'), ('heavy', 'heavy')):
                for depth in ('water', 'uw', 'wade') if weight == 'light' else ('water', 'uw'):
                    for foot in ('LF', 'RF'):
                        sounds.append((f'armor.footstep.{weight}.{depth}.{foot.lower()}',
                                       f'{prefix}_{foot}_{depth}', False))
            for event, source, looping in sounds:
                asset = f'/Game/Community/SoundPacks/T2/ENV/Armor/SW_{source}'
                if event not in bindings and any(
                    isinstance(wave, dict) and wave.get('object_path') == f'audio/fx/armor/{source}.wav'
                    and wave.get('asset') == asset and isinstance(wave.get('properties'), dict)
                    and wave['properties'].get('looping') is looping
                    for wave in waves
                ):
                    bindings[event] = {'asset': pack_asset_path(asset)}
    if kind == 'pack' and not (events or bindings or cue_events):
        raise ValueError(f'Sound pack has no supported events or bindings: {path}')
    play_ambience = kind == 'map-override' and document.get('ambient_playback') == 'runtime'
    ambients = placed_sounds(document.get('ambients', [])) if play_ambience else []
    if wave_index is not None:
        wave_index.update(sound_waves(document.get('waves')))
    if reverb_index is not None and kind == 'pack' and pack_type == 'ENV':
        reverb_index.update(pack_reverb(document.get('reverb')))
    if cue_index is not None and kind == 'pack' and pack_type == 'ENV' and isinstance(document.get('node_defaults'), dict):
        durations = {row['asset']: row['properties'].get('Duration') for row in document.get('waves') or ()
                     if isinstance(row, dict) and isinstance(row.get('asset'), str)
                     and isinstance(row.get('properties'), dict)}
        for event in event_rows:
            if isinstance(event, dict) and isinstance(event.get('id'), str) and SOURCE_SOUND_EVENT.fullmatch(event['id']):
                why = set()
                if plan := pack_cue_plan(event, document['node_defaults'], durations, why):
                    cue_index[event['id']] = plan
                else:
                    cue_index.setdefault('', {})[event['id']] = ','.join(sorted(why)) or 'unplayable'  # '' = reasons
    sounds = {'events': events, 'bindings': bindings, 'ambients': ambients}
    if cue_events:
        sounds['cue_events'] = cue_events
    if kind == 'pack' and pack_type == 'MUS' and (mix := pack_music_mix(document.get('music_mix'))):
        sounds['music_mix'] = mix
    if kind == 'pack' and pack_type == 'MUS' and (stingers := pack_music_stingers(document.get('music_stingers'))):
        sounds['music_stingers'] = stingers
    return sounds


# FIX(ta-music-stingers) T3FrontEndClient#952: a MUS pack's optional music_stingers (T3BackEndServer
# validate_sound_pack; Tribes3MapTool sound_packs.music_stingers; TA's TrMapMusicInfo.m_MapStingers) names one cue
# per flag or match event. Only roles with a cue are kept, as source event ids the pack's cue_events resolve; a
# malformed table is ignored whole, so the pack plays exactly as before.
# Depends on: validate_sound_pack.STINGER_ROLE and MAX_STINGER_ROLES; music_event_sound reading the stinger cues.
STINGER_ROLE = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,63}')
MAX_STINGER_ROLES = 64


def pack_music_stingers(table):
    """{role: cue event id} of a MUS pack's music_stingers, roles without a cue left out; None when malformed."""
    roles = table.get('roles') if isinstance(table, dict) else None
    if (not isinstance(roles, dict) or not 0 < len(roles) <= MAX_STINGER_ROLES or set(table) - {'roles', 'source'}
            or not all(isinstance(role, str) and STINGER_ROLE.fullmatch(role) for role in roles)
            or not all(cue is None or (isinstance(cue, str) and SOURCE_SOUND_EVENT.fullmatch(cue))
                       for cue in roles.values())):
        return None
    return {role: cue for role, cue in sorted(roles.items()) if cue} or None


# FIX(music-pack-fixed-gains) T3FrontEndClient#948: a MUS pack's optional music_mix (T3BackEndServer
# validate_sound_pack, Tribes3MapTool sound_packs.music_mix) carries the source game's fixed music gains: TA's
# TrMusicManager plays every track at m_fMusicVolume (0.4), and every stinger at m_fStingerVolumeMultiplier (1.1)
# instead (MusicEvent sets the stinger's own volume to it; the 0.4 is never applied to stingers). A pack without it,
# or with a malformed one, plays exactly as before (gain 1).
# Depends on: validate_sound_pack.MAX_MUSIC_GAIN (4) and its two field names; apply_pack multiplying track_volume
# into the pack's music tracks.
MAX_MUSIC_GAIN = 4.0


def pack_music_mix(mix):
    """{'track_volume', 'stinger_volume'} from a MUS pack's music_mix, or None when it is absent or malformed."""
    if not isinstance(mix, dict) or not {'track_volume', 'stinger_volume'} <= set(mix) <= {
            'track_volume', 'stinger_volume', 'source'}:
        return None
    gains = {key: mix[key] for key in ('track_volume', 'stinger_volume')}
    if not all(type(value) in (int, float) and math.isfinite(value) and 0 < value <= MAX_MUSIC_GAIN
               for value in gains.values()):
        return None
    return {key: float(value) for key, value in gains.items()}


# FIX(zone-reverb-from-pack) T3FrontEndClient#920: an ENV pack's optional reverb table (T3BackEndServer#1333,
# Tribes3MapTool#764) gives each reverb preset its UE5 ReverbEffect numbers from the source game's files. A preset
# that is malformed is left out on its own; a table never costs the pack its sounds, and a pack without one leaves
# reverb zones skipped as before.
# Depends on: map_sounds zone reverb.preset matching a table name case-insensitively; T3BackEndServer
# validate_sound_pack.REVERB_FIELDS being these fields.
REVERB_FIELDS = ('Density', 'Diffusion', 'Gain', 'GainHF', 'DecayTime', 'DecayHFRatio', 'ReflectionsGain',
                 'ReflectionsDelay', 'LateGain', 'LateDelay', 'AirAbsorptionGainHF', 'RoomRolloffFactor')
REVERB_NAME = re.compile(r'[A-Za-z0-9]{1,32}')
MAX_REVERB_PRESETS = 64


def pack_reverb(table):
    """{casefolded preset name: ReverbEffect fields} from an ENV pack's reverb table; malformed presets left out."""
    if not isinstance(table, dict) or len(table) > MAX_REVERB_PRESETS:
        return {}
    presets = {}
    for name, effect in table.items():
        if (isinstance(name, str) and REVERB_NAME.fullmatch(name) and isinstance(effect, dict)
                and set(effect) == set(REVERB_FIELDS)
                and all(type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 100
                        for value in effect.values())):
            presets[name.casefold()] = {field: float(effect[field]) for field in REVERB_FIELDS}
    return presets


def sound_waves(rows):
    """{wave source id: asset} of a pack or map override's wave inventory, for map sounds (T3BackEndServer#657)."""
    found = {}
    if not isinstance(rows, list):
        return found
    for row in rows[:MAX_MAP_SOUND_WAVES]:
        if (isinstance(row, dict) and isinstance(row.get('object_path'), str) and len(row['object_path']) <= 256
                and (asset := pack_asset_path(row.get('asset')))):
            found[row['object_path']] = asset
    return found


def map_sound_rows(document, waves, weather_off=False):
    """(rows, skipped) for the Lua map sound player from a checked sounds.json (T3BackEndServer#657, step 2).

    Each row is a placed emitter the player can start itself: its sound resolved to pack assets (``choices``) or
    left to the pack's cue (``event``), its position, distance, volume, pitch and play rule. Rows the export also
    placed in the level (``in_level``), weather sounds under Weather Off, and emitters a trigger starts are left
    out; ``skipped`` counts every row left out, by reason, so nothing is dropped unnamed."""
    rows, skipped = [], {}

    def skip(reason):
        skipped[reason] = skipped.get(reason, 0) + 1

    for emitter in document['emitters']:
        if emitter.get('in_level'):
            skip('in_level')
            continue
        if emitter.get('with_weather') and weather_off:
            skip('weather_off')
            continue
        if emitter['start'] != 'on':
            skip('trigger')  # triggers come later in step 2
            continue
        if emitter.get('attached_to') is not None or emitter.get('cone') is not None or emitter.get('outside_only'):
            skip('not_played_yet')
            continue
        sound = emitter['sound']
        row = {'id': emitter['id'], 'volume': list(emitter['volume']), 'pitch': list(emitter['pitch'])}
        if 'event' in sound:
            if not SOURCE_SOUND_EVENT.fullmatch(sound['event']):
                skip('event_name')
                continue
            row['event'] = sound['event']
        else:
            picks = sound['choices'] if 'choices' in sound else [{'clip': sound['clip'], 'weight': 1}]
            choices = []
            for pick in picks:
                key = pick['wave'] if 'wave' in pick else 'audio/' + pick['clip']
                asset = waves.get(key)
                if asset and pick['weight'] > 0:
                    choices.append({'asset': asset, 'weight': pick['weight'],
                                    'volume': pick.get('volume', 1), 'pitch': pick.get('pitch', 1)})
            if not choices:
                skip('wave_missing')
                continue
            row['choices'] = choices
        position = emitter['position_cm']
        if position is None:
            row['everywhere'] = True
        else:
            row['x'], row['y'], row['z'] = position
        distance = emitter['distance']
        if distance is not None:
            if distance['model'] != 'linear':
                row['model'] = distance['model']
            row['inner'], row['outer'] = distance['inner_cm'], distance['outer_cm']
            if not distance['attenuate']:
                row['flat'] = True
        play = emitter['play']
        row['mode'] = play['mode']
        if play['mode'] == 'repeat':
            row['count'], row['gap'] = play['count'], list(play['gap_s'])
        rows.append(row)
    return rows, skipped


def map_sound_cues(document, waves):
    """(cues, skipped) for the Lua lightning cue player from a checked sounds.json cues[] (T3BackEndServer#1283).

    Resolves each cue's clip(s) to verified pack assets the same way map_sound_rows resolves emitters, keeping
    volume, pitch, distance and delay so Lua never reads sounds.json directly."""
    cues, skipped = {}, {}

    def skip(reason):
        skipped[reason] = skipped.get(reason, 0) + 1

    for cue in document.get('cues', ()):
        sound = cue['sound']
        if 'event' in sound:
            skip('event_not_played')
            continue
        picks = sound['choices'] if 'choices' in sound else [{'clip': sound['clip'], 'weight': 1}]
        choices = []
        for pick in picks:
            key = pick['wave'] if 'wave' in pick else 'audio/' + pick['clip']
            asset = waves.get(key)
            if asset and pick['weight'] > 0:
                choices.append({'asset': asset, 'weight': pick['weight'],
                                'volume': pick.get('volume', 1), 'pitch': pick.get('pitch', 1)})
        if not choices:
            skip('wave_missing')
            continue
        row = {'id': cue['id'], 'choices': choices,
               'volume': list(cue['volume']), 'pitch': list(cue['pitch'])}
        distance = cue.get('distance')
        if distance is not None:
            # FIX(t2-lightning-sound-distance) T3BackEndServer#1283: a cue whose distance.model is not linear keeps the
            # model name on its row, as placed sound rows do, so the lightning player can name it once.
            # Depends on: runtime-fixes/lightning_client.lua reporting MAP_SOUNDS_MODEL_LINEAR once for cue.model.
            if distance['model'] != 'linear':
                row['model'] = distance['model']
            row['inner'], row['outer'] = distance['inner_cm'], distance['outer_cm']
            if not distance['attenuate']:
                row['flat'] = True
        else:
            row['everywhere'] = True
        if 'delay' in cue:
            row['delay'] = {'speed_m_s': cue['delay']['speed_m_s'], 'horizontal': bool(cue['delay']['horizontal'])}
        cues[cue['id']] = row
    return cues, skipped


# FIX(map-sound-zones) T3FrontEndClient#901: the Starter plays a sounds.json zone's looping sound while the camera is
# inside the zone's hull. The zone of highest priority decides, its sound fades in and out over fade_s, and nothing
# keeps playing after the map. Zones are sorted here, highest priority first, so the player stops at the first hit.
# Depends on: map_sounds zones carrying hull planes and the optional sound (T3BackEndServer#1300); the zone player
# in lua/damnation_water.lua; pack waves resolved as for emitters.
# FIX(map-room-acoustics) #901: keep the eight interior fields even if a reverb preset is unavailable.
# Depends on: map_sounds.check_zone validating each setting and each diagnostic id before use.
def map_sound_zones(document, waves, reverb=None, *, omissions=None):
    """(zones, skipped) for the Lua zone player from a checked sounds.json zones[] (T3FrontEndClient#901).

    Each zone keeps its priority, its pieces as planes with a bounding box per piece and per zone, and its looping
    sound resolved to pack assets. A zone's reverb takes its numbers from ``reverb``, the ENV pack's table
    ({casefolded preset: ReverbEffect fields}); a missing preset or hull is counted in
    ``skipped`` and reported to the caller with its zone id."""
    zones, skipped = [], {}

    def skip(reason):
        skipped[reason] = skipped.get(reason, 0) + 1

    for order, zone in enumerate(document['zones']):
        if not zone['enabled']:
            skip('disabled')
            continue
        planes = zone['hull'].get('planes')
        if not planes:
            if omissions is not None:
                omissions.append(f"id={zone['id']}|reason=no_planes")
            skip('no_planes')  # docs/MAP_SOUNDS.md: a game skips a zone without planes; old exports are re-exported
            continue
        pieces = []
        for points, faces in zip(zone['hull']['pieces'], planes):
            xs, ys, zs = zip(*points)
            # 1 cm wider than the corners, as the contract allows each corner 1 cm outside its planes.
            pieces.append({'box': [min(xs) - 1, min(ys) - 1, min(zs) - 1, max(xs) + 1, max(ys) + 1, max(zs) + 1],
                           'planes': [list(face) for face in faces]})
        row = {'id': zone['id'], 'priority': zone['priority'], 'pieces': pieces,
               'box': [min(piece['box'][axis] for piece in pieces) for axis in range(3)]
               + [max(piece['box'][axis] for piece in pieces) for axis in range(3, 6)]}
        wanted = zone.get('reverb', {})
        if wanted.get('apply'):
            effect = (reverb or {}).get(str(wanted.get('preset', '')).casefold())
            if effect:
                row['reverb'] = {'effect': dict(effect), 'volume': wanted['volume'], 'fade': wanted['fade_s']}
            else:
                if omissions is not None:
                    omissions.append(f"id={zone['id']}|reason=reverb_no_preset|preset={wanted['preset']}")
                skip('reverb_no_preset')  # an older pack without the table, or a preset it does not name (#920)
        if 'interior' in zone:
            row['interior'] = dict(zone['interior'])
        sound = zone.get('sound')
        if sound is not None:
            played = {'volume': list(sound['volume']), 'pitch': list(sound['pitch']), 'fade': sound['fade_s']}
            source = sound['sound']
            if 'event' in source:
                if SOURCE_SOUND_EVENT.fullmatch(source['event']):
                    played['event'] = source['event']
                else:
                    skip('event_name')
                    played = None
            else:
                picks = source['choices'] if 'choices' in source else [{'clip': source['clip'], 'weight': 1}]
                choices = []
                for pick in picks:
                    asset = waves.get(pick['wave'] if 'wave' in pick else 'audio/' + pick['clip'])
                    if asset and pick['weight'] > 0:
                        choices.append({'asset': asset, 'weight': pick['weight'],
                                        'volume': pick.get('volume', 1), 'pitch': pick.get('pitch', 1)})
                if choices:
                    played['choices'] = choices
                else:
                    skip('wave_missing')
                    played = None
            if played:
                row['sound'] = played
        zones.append((-zone['priority'], order, row))
    # A zone without a sound still counts: inside it, a lower zone's sound is silent, as with reverb.
    return [row for _, _, row in sorted(zones, key=lambda item: item[:2])], skipped


def placed_sounds(rows):
    if not isinstance(rows, list) or len(rows) > 4096:
        raise ValueError('Invalid placed ambient sounds.')
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        xyz = row.get('position_cm')
        if (not isinstance(xyz, list) or len(xyz) != 3
                or any(type(value) not in (float, int) or not -1e9 <= value <= 1e9 for value in xyz)):
            continue
        binding = {}
        outer, inner = 3000, 0
        node = row.get('ambient')
        event = row.get('event')
        if isinstance(node, dict) and isinstance(node.get('properties', {}), dict):
            settings = node.get('properties', {})
            outer, inner = settings.get('RadiusMax_cm', outer), settings.get('RadiusMin_cm', inner)
            slots = node.get('slots', [])
            if not isinstance(slots, list) or len(slots) > 32:
                continue
            choices = []
            for slot in slots:
                if not isinstance(slot, dict):
                    continue
                asset = pack_asset_path(slot.get('asset'))
                weight = slot.get('weight', 1)
                if not asset or type(weight) not in (int, float) or not 0 < weight <= 1e6:
                    continue
                # Map Tool SoundSlots carry per-wave scales, independent of distance gain.
                controls = pack_controls({'volume': slot.get('volume_scale', 1),
                                          'pitch': slot.get('pitch_scale', 1)})
                if controls:
                    choices.append({'asset': asset, 'weight': weight,
                                    'volume': controls['volume'], 'pitch': controls['pitch']})
            if choices:
                binding['choices'] = choices
        elif isinstance(event, str) and SOURCE_SOUND_EVENT.fullmatch(event):
            binding['event'] = event
        if (binding and type(outer) in (float, int) and 0 < outer <= 50000
                and type(inner) in (float, int) and 0 <= inner < outer):
            result.append({**binding, 'x': xyz[0], 'y': xyz[1], 'z': xyz[2],
                           'radius': outer, 'inner': inner})
    return result


def pack_lua(value):
    if isinstance(value, dict):
        return '{'+','.join(f'[{pack_lua(key)}]={pack_lua(item)}' for key, item in value.items())+'}'
    if isinstance(value, list):
        return '{'+','.join(map(pack_lua, value))+'}'
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def vehicle_key_argument(value):
    """--vehicle-key: one of the keys the Starter offers (T3FrontEndClient#859)."""
    from player_profile import VEHICLE_KEYS
    if value not in VEHICLE_KEYS:
        raise argparse.ArgumentTypeError('unknown vehicle key')
    return value


# FIX(test-logging-channel) T3BackEndServer#1512: special test logging only in a test-channel Starter.
# Depends on: client.lua declaring local testLogging=false; code_sets.running_release reading RELEASE.json.
def render_test_logging(template, root=ROOT):
    from code_sets import running_release
    if (running_release(root) or {}).get('channel') == 'test':
        return template.replace('local testLogging=false\n', 'local testLogging=true\n', 1)
    return template


def render_vehicle_key(template, args, profile=None):
    """Write the player's vehicle key into the match script's 'local vehicleKey=nil' line.

    A spectator or headless run, a script without the line, or an unavailable preference keeps nil: the vehicle
    runtime then uses G, and joining never fails for it."""
    # FIX(vehicle-key-setting) T3FrontEndClient#859
    # Depends on: lua/client.lua keeping its one 'local vehicleKey=nil' line and passing it as env.vehicle_key.
    marker = 'local vehicleKey=nil'
    if args.headless or args.spectate or template.count(marker) != 1:
        return template
    key = getattr(args, 'vehicle_key', None)
    if key is None:
        try:
            from player_profile import load_vehicle_key
            key = load_vehicle_key()
        except (ImportError, OSError, ValueError):
            return template
    # FIX(vehicle-seat-keys) T3BackEndServer#1463
    # Depends on: the private vehicleEnv field in client.lua. Keep seat names out of host messages.
    seat_marker = 'vehicle_seat_keys=nil,'
    if template.count(seat_marker) == 1:
        try:
            from player_profile import load_vehicle_seat_keys, valid_vehicle_seat_keys
            pair = getattr(args, 'vehicle_seat_keys', None)
            if pair is None:
                pair = load_vehicle_seat_keys()
            if valid_vehicle_seat_keys(pair):
                seats = {'seat_driver': pair[0], 'seat_passenger': pair[1]}
                template = template.replace(seat_marker, 'vehicle_seat_keys=' + pack_lua(seats) + ',', 1)
        except (ImportError, OSError, ValueError):
            pass  # Keep the in-script defaults.
    if profile is not None and 'local vehicleBindings=nil' in template:
        # FIX(vehicle-key-setting) #859
        # Depends on: the active match profile, also under Proton. Never consult a different user.
        try:
            from player_profile import vehicle_binding_hints
            hints = vehicle_binding_hints(key, profile)
        except (ImportError, OSError, ValueError):
            pass  # A new profile uses just the game's own default mappings.
        else:
            template = template.replace('local vehicleBindings=nil', 'local vehicleBindings=' + pack_lua(hints), 1)
    # FIX(vehicle-seat-input) #859
    # Depends on: the same selected key reaching the travel and seat code on Windows and Proton.
    template = template.replace('local seatKey=nil', 'local seatKey=' + json.dumps(key, ensure_ascii=True), 1)
    return template.replace(marker, 'local vehicleKey=' + json.dumps(key, ensure_ascii=True), 1)


def apply_weapon_loadout(template, choice):
    from player_profile import (CHAMPION_WEAPON_SKINS, THUMPER_WEAPON_SKINS, shared_light_finish,
                                validated_weapon_loadout, weapon_skin_choices)

    choice = validated_weapon_loadout(choice)
    skins = weapon_skin_choices(choice)
    overlays = [skin for skin in skins.values() if skin in CHAMPION_WEAPON_SKINS or skin in THUMPER_WEAPON_SKINS]
    bindings = (
        ('choice', 'weapon loadout', {key: choice[key] for key in ('loadout', 'slots')} if 'slots' in choice else None),
        ('starterWeaponSkinChoice', 'weapon skin', shared_light_finish(choice)),
        ('starterChampionSkinChoices', 'champion weapon skins', overlays),
    )
    for name, label, value in bindings:
        if value:
            marker = f'local {name} = nil -- Starter {label}'
            if template.count(marker) != 1:
                raise ValueError(f'This build cannot apply the Starter {label}.')
            template = template.replace(marker, f'local {name} = ' + pack_lua(value))
    return template


# FIX(sound-packs-only-the-maps-set) T3BackEndServer#1424: only the sound set the session's map asks for is placed.
# A downloaded pack of another set (TA-ENV once fetched for a TA map) is never copied for a T2 or retail map, so it
# can't stop that join. No map, no downloaded sounds: retail.
# Depends on: sound_packs.requested_set reading the map's objectives as map_sync does before the download; map_overlay
# rows (item, bundled, download) with lua/<id>/objectives.lua checked against their sha256.
def map_sound_sets(root, map_overlay):
    """The source sound sets the session's maps ask for (sound_packs.requested_set), sorted; () without a map."""
    import hashlib
    from sound_packs import requested_set
    sets = set()
    for item, bundled, download in map_overlay or ():
        if not re.fullmatch(r'lua/[^/]+/objectives\.lua', item.get('path', '')):
            continue
        try:
            raw = (Path(root) / bundled if bundled is not None else Path(download)).read_bytes()
        except (OSError, TypeError):
            continue
        if hashlib.sha256(raw).hexdigest() == item.get('sha256') and (found := requested_set(raw)):
            sets.add(found)
    return tuple(sorted(sets))


def installed_sound_packs(workspace, package, sound_sets=()):
    """Verified sound packs the Starter downloaded for its channel (T3BackEndServer#117), of these sets only; none on
    any problem."""
    if not sound_sets:
        return []
    try:
        from sound_packs import SoundPackCache, index_channel, stage_rows
        rows, versions = stage_rows(SoundPackCache(workspace, index_channel(ROOT)), sound_sets,
                                    bundled={row['path'] for row in package['files']})
    except Exception as exc:  # noqa: BLE001 - a pack problem only means retail T3 sounds
        print(f'Installed sound packs unavailable. {exc}', flush=True)
        return []
    for pack_id, version in sorted(versions.items()):
        print(f'SOUND_PACK_STAGED|id={pack_id}|version={version}', flush=True)
    return rows


def installed_asset_pack_models(workspace):
    """Installed asset pack models to stage (#614): (rows, {pack id: version}); none on any problem."""
    try:
        from asset_packs import staged_model_rows
        return staged_model_rows(workspace)
    except Exception as exc:  # noqa: BLE001 - a model problem only means the retail look
        print(f'Installed asset pack models unavailable. {exc}', flush=True)
        return [], {}


def staged_asset_pack_models(prepared):
    """{pack id: version} the prepared game holds; {} for anything else, so nothing unstaged is drawn."""
    staged = prepared.get('asset_pack_models') if isinstance(prepared, dict) else None
    if not isinstance(staged, dict):
        return {}
    return {key: value for key, value in staged.items() if isinstance(key, str) and isinstance(value, str)}


def verified_sound_packs(root, files, definitions, downloaded=None, downloaded_root=None, wave_index=None):
    """Packaged sound packs, plus packs the Starter downloaded (rows under ``downloaded_root``).

    With ``wave_index`` (a dict), each ENV pack's waves fill ``wave_index[set]`` and each map override's fill
    ``wave_index['map:' + id]`` ({source id: asset}), kept out of the Lua catalog. Each ENV pack's reverb table fills
    ``wave_index['reverb:' + set]`` ({casefolded preset: ReverbEffect fields}) and its cue plans
    ``wave_index['cues:' + set]`` ({event id: pack_cue_plan}, and under '' {event id: why it has no plan})."""
    downloaded = {row['path']: row for row in downloaded or ()
                  if isinstance(row, dict) and isinstance(row.get('path'), str)}

    def optional(path, kind, **identity):
        try:
            if path in downloaded and path not in files:
                return packaged_sounds(downloaded_root, downloaded, path, kind, **identity)
            return packaged_sounds(root, files, path, kind, **identity)
        except (OSError, ValueError, RecursionError, TypeError, KeyError) as exc:
            print(f'Optional sound pack descriptor unavailable. {exc}')
            return None

    packs, overrides = {}, {}
    for name in SOUND_SETS:
        paths = {kind: f'sound-packs/{name}-{kind}/pack.json' for kind in ('ENV', 'MUS')}
        if any(path in files or path in downloaded for path in paths.values()):
            packs[name] = {kind: pack for kind, path in paths.items()
                           if (pack := optional(path, 'pack', sound_set=name, pack_type=kind,
                                                **({'wave_index': wave_index.setdefault(name, {}),
                                                    'reverb_index': wave_index.setdefault('reverb:' + name, {}),
                                                    'cue_index': wave_index.setdefault('cues:' + name, {})}
                                                   if wave_index is not None and kind == 'ENV' else {})))}
        elif pack := optional(f'sound-packs/{name}/pack.json', 'pack', sound_set=name,
                              **({'wave_index': wave_index.setdefault(name, {})} if wave_index is not None else {})):
            packs[name] = {'ENV': pack, 'MUS': pack}
    for definition in definitions:
        key = definition.id
        row = {}
        if override := optional(f'sound-packs/maps/{key}/override.json', 'map-override', map_id=key,
                                **({'wave_index': wave_index.setdefault('map:' + key, {})}
                                   if wave_index is not None else {})):
            row['override'] = override
        overrides[key] = row
    return {'packs': packs, 'maps': overrides}


ASSET_PACK_RUNTIME_FAILURE = ("This map's asset pack collision could not be built on your client, so the game "
                              "was stopped rather than play against different collision from the server.")


def asset_pack_announcement(value):
    """The --asset-packs announcement (JSON from the Starter), validated, or None."""
    if value is None:
        return None
    from asset_pack_contract import AssetPackError, validated_announcement
    try:
        return validated_announcement(json.loads(value))
    except (ValueError, RecursionError, AssetPackError) as exc:
        raise ValueError('The Starter passed an invalid asset pack announcement.') from exc


def write_launcher_script(binary, template):
    # FIX(short-windows-replacement) #1170: never reopen a temporary name to write launcher text.
    # Depends on: _replace_text writing native newlines through the same exclusively created file.
    from client_preparation import _replace_text

    mod = binary / 'ue4ss/Mods/CommunityLauncher/Scripts/main.lua'
    mod.parent.mkdir(parents=True, exist_ok=True)
    if mod.parent.resolve(strict=True) != mod.parent or mod.parent.is_junction():
        raise ValueError('The client launcher scripts directory escaped its game tree.')
    _replace_text(mod, template)
    _replace_text(mod.parents[2] / 'mods.txt', 'CommunityLauncher : 1\n')


def write_map_definitions(root, run, definitions, selected, package, *, public=False, objectives=None,
                          weather_off=False, objectives_cache=None, minimap=None, objectives_session_cache=False,
                          sound_packs=None, minimap_visibility=None, asset_packs=None, workspace=None,
                          asset_pack_models=None, map_sounds=None):
    """Extend the map catalog with descriptors verified during map preparation.

    ``asset_packs`` is the match's validated asset pack announcement (#614): the selected map then gets the
    pack's runtime rows as ``asset_pack_gameplay`` (and ``asset_pack_models`` for a matching model), built
    from the pack.json files the Starter verified into ``workspace``. ``asset_pack_models`` ({pack id: version})
    is what the prepared game holds; a model is drawn only for that version. Without it nothing changes."""
    from hashlib import sha256
    from community_maps import BY_ID, lua_map_definitions
    from map_sync import cache_path
    from map_sync_contract import map_objective_rows, minimap_payload, png_dimensions

    if public:
        generated = run / 'public-maps.lua'
        bundled = root / 'lua/community_maps.lua'
        lines = [f'local maps=assert(loadfile({json.dumps(bundled.as_posix(), ensure_ascii=False)}))()']
        for key in sorted(definitions):
            definition = definitions[key]
            if key in BY_ID and definition.package == BY_ID[key].package:
                continue
            world = f'{definition.package}.{definition.level}:'
            lines.append(f'maps[{json.dumps(key)}]={{name={json.dumps(key)},package={json.dumps(definition.package)},'
                         f'world={json.dumps(world)},native=true,'
                         'native_world_settings_class="/Script/Valhalla.ValWorldSettings"}')
        generated.write_text('\n'.join([*lines, 'return maps', '']), encoding='utf-8')
    else:
        generated = lua_map_definitions(root, run, selected)

    selected_maps = tuple(definitions.values()) if public else (() if selected is None else (selected,))
    files = {row['path']: row for row in package['files']}
    downloaded = map_objective_rows(objectives, definitions) if objectives is not None else {}
    adapters = []
    selected_objectives = None
    for definition in selected_maps:
        name = f'lua/{definition.id}/objectives.lua'
        if definition.native:
            continue
        row = downloaded.get(name)
        source_root = run / 'downloaded-objectives'
        if objectives is None:
            row = files.get(name)  # Older full archives bundled verified objectives here.
            source_root = root
        if row is None:
            continue
        path = (cache_path(objectives_cache, row['sha256'] + '.asset', session=objectives_session_cache)
                if objectives_cache is not None else source_root / name)
        if path.resolve(strict=True) != path or path.is_symlink() or not 0 < row['bytes'] <= 256 * 1024:
            raise ValueError(f'Invalid map-local objectives file: {name}')
        with path.open('rb') as stream:
            raw = stream.read(row['bytes'] + 1)
        if len(raw) != row['bytes'] or sha256(raw).hexdigest() != row['sha256']:
            raise ValueError(f'Map-local objectives failed package verification: {name}')
        source = path
        if selected is not None and definition.id == selected.id:
            selected_objectives = raw
        # Public CTF can rotate through the catalog after the process starts.
        if not (public and objectives_cache is not None):
            source = run / 'map-descriptors' / definition.id / 'objectives.lua'
            source.parent.mkdir(parents=True, exist_ok=True)
            with source.open('xb') as output:
                output.write(raw)
        adapters.append((definition.id, source))

    # FIX(map-sounds-public-join) #904: a public join plays its own map's staged sounds.json like a private match. Rows
    # go on that map only; a map the match rotates to keeps today's sounds until each catalog map's file is fetched.
    # Depends on: community_game passing --expected-map for a prepared public join; client_preparation staging the
    # single session map's sounds.json (map-sounds-staged-apart); the player starting a map's rows when its world loads.
    # The selected map's ENV tables ride in waves too (reverb:<set>), so Damnation's water finds T2's own numbers.
    waves = {} if selected is not None else None
    sound_catalog = verified_sound_packs(root, files, selected_maps, sound_packs, run, wave_index=waves)
    for name, kinds in sorted(sound_catalog['packs'].items()):
        print(f'SOUND_SET_AVAILABLE|set={name}|packs={",".join(sorted(kinds))}', flush=True)
    authored = {map_id for map_id, _ in adapters}
    calls = [f'apply_pack({json.dumps(map_id)}, {{}})' for map_id in sound_catalog['maps']
             if map_id not in authored]
    calls.extend(f'load_weather({json.dumps(map_id)}, {json.dumps(source.as_posix(), ensure_ascii=False)})'
                 for map_id, source in adapters)
    if asset_packs is not None:
        calls[:0] = _asset_pack_calls(selected, public, selected_objectives, asset_packs, workspace,
                                      asset_pack_models)
    if weather_off:
        if selected is None or public:
            raise ValueError('The weather override requires a verified private match map.')
        calls.append(f'assert(maps[{json.dumps(selected.id)}]).weather_off=true')
    if minimap_visibility is not None:
        if selected is None or public:
            raise ValueError('The minimap override requires a verified private match map.')
        sensorless = 'row.radars_per_team==0'
        if minimap_visibility == 'hidden':
            sensorless += ' or row.radars_per_team==nil'
        calls.append(f'do local row=assert(maps[{json.dumps(selected.id)}]); '
                     f'if {sensorless} then row.match_hide_minimap=true end end')
    if map_sounds is not None and waves is not None:
        calls.extend(_map_sound_calls(selected.id, run, map_sounds, waves, weather_off))
    if selected is not None:
        calls.extend(_underwater_reverb_calls(selected.id, waves))
    if minimap is not None and selected is not None:
        entry = minimap_payload(selected.id, minimap)
        settings = entry['settings'].copy()
        settings.pop('image', None)
        image = entry['image']
        if image is not None:
            path = run / 'minimap.png'
            try:
                if path.resolve(strict=True) != path or path.is_symlink() or path.is_junction():
                    raise ValueError('Minimap graphic escaped the prepared session.')
                with path.open('rb') as stream:
                    raw = stream.read(image['bytes'] + 1)
                if len(raw) != image['bytes'] or sha256(raw).hexdigest() != image['sha256']:
                    raise ValueError('Minimap graphic no longer matches the prepared session.')
                png_dimensions(raw[:33])
                settings['image_file'] = path.as_posix()
            except (OSError, ValueError):
                pass  # The selected map can still use its live map capture.
        if 'image_file' not in settings:
            settings.pop('image_bounds', None)
        calls.append(f'maps[{json.dumps(selected.id)}].minimap={_minimap_lua(settings)}')
    if not calls:
        return generated
    result = run / 'catalog-weather.lua'
    result.write_text(f'local maps=assert(loadfile({json.dumps(generated.as_posix(), ensure_ascii=False)}))()\n'
                      + 'local sound_catalog='+pack_lua(sound_catalog)+'\n'
                      + _MAP_WEATHER_LUA + '\n'.join([*calls, 'return maps', '']), encoding='utf-8')
    return result


def _underwater_reverb_calls(map_id, waves):
    """The Lua line giving a T2 map T2-ENV's UNDERWATER numbers for its built-in underwater room, when the pack has them."""
    # FIX(zone-reverb-from-pack) T3FrontEndClient#920: a T2 map's built-in underwater room takes T2-ENV's UNDERWATER
    # numbers when the pack carries its reverb table; without one the room keeps today's numbers.
    # Depends on: lua/damnation_water.lua underwater_room reading row.underwater_reverb.
    underwater = (waves or {}).get('reverb:T2', {}).get('underwater')
    if not underwater:
        return []
    return [f'do local row=maps[{json.dumps(map_id)}]; if row and row.sound_set=="T2" then row.underwater_reverb={pack_lua(underwater)} end end']


def _map_sound_calls(map_id, run, row, waves, weather_off):
    """Lua lines giving the selected map its sounds.json rows; any problem drops only the sounds, named once."""
    # FIX(map-sounds-play-guarded) T3BackEndServer#657: a staged sounds.json that is changed, refused by the shared
    # contract or unreadable leaves the map with today's sounds and is named once; it never stops the join.
    # Depends on: client_preparation staging it as map-sounds.json (map-sounds-staged-apart); map_sounds.load
    # raising only MapSoundsError. A file with no playable row returns no line, so the override's ambients stay.
    from hashlib import sha256
    from client_preparation import MAP_SOUNDS_STAGED
    from map_sync_contract import sounds_row

    from map_sounds import MapSoundsError, load as load_map_sounds, skipped_summary

    try:
        row = sounds_row(map_id, row)
        path = run / MAP_SOUNDS_STAGED
        if path.resolve(strict=True) != path or path.is_symlink():
            raise ValueError('escaped')
        with path.open('rb') as stream:
            raw = stream.read(row['bytes'] + 1)
        if len(raw) != row['bytes'] or sha256(raw).hexdigest() != row['sha256']:
            raise ValueError('changed')
        unknown = []
        document = load_map_sounds(raw, skipped=unknown)
        pack = waves.get(document['set'], {})
        wave_map = {**pack, **waves.get('map:' + map_id, {})}
        rows, skipped = map_sound_rows(document, wave_map, weather_off)
        cues, cue_skipped = map_sound_cues(document, wave_map)
        omissions = []
        zones, zone_skipped = map_sound_zones(document, wave_map, waves.get('reverb:' + document['set']),
                                              omissions=omissions)
    except (OSError, ValueError, MapSoundsError) as exc:
        print(f'MAP_SOUNDS_SKIPPED|map={map_id}|reason={type(exc).__name__}', flush=True)
        return []
    # FIX(map-sounds-skip-unknown-row) T3BackEndServer#1300: a row with a field this Starter does not know is left out
    # and named once; the rest of the map's sounds play.
    # Depends on: map_sounds.load leaving out only that row and listing it in skipped.
    if unknown:
        print(f'MAP_SOUNDS_UNKNOWN_ROWS|map={map_id}|count={len(unknown)}|rows={skipped_summary(unknown)}', flush=True)
    summary = ','.join(f'{reason}={count}' for reason, count in sorted(skipped.items()))
    lines = []
    target = json.dumps(map_id)
    if rows:
        print(f'MAP_SOUNDS_ROWS|map={map_id}|played={len(rows)}|left_out={summary or "none"}', flush=True)
        # sounds.json replaces the override's runtime ambients, so no placed sound plays twice.
        lines.append(f'do local row=maps[{target}]; if row then row.map_sounds={pack_lua(rows)}; '
                     f'row.ambient_sounds=nil end end')
        # As pack-cue-graph-player: only the plans this map's cue rows name go to Lua, and one line names every cue
        # row left to today's path and every node played through unmodelled, with its count.
        plans = waves.get('cues:' + document['set'], {})
        reasons = plans.get('', {})
        cue_rows = [row['event'] for row in rows if 'event' in row]
        used = {event: plans[event] for event in cue_rows if event and event in plans}
        if plans and cue_rows:
            unplayed, passed = {}, {}
            for event in cue_rows:
                if event not in used:
                    reason = reasons.get(event, 'not_in_pack')
                    unplayed[reason] = unplayed.get(reason, 0) + 1
                for kind in (used.get(event) or {}).get('passed', ()):
                    passed[kind] = passed.get(kind, 0) + 1
            print(f'MAP_SOUND_CUE_PLANS|map={map_id}|rows={len(cue_rows)}|cues={len(used)}'
                  f'|not_played={",".join(f"{k}={v}" for k, v in sorted(unplayed.items())) or "none"}'
                  f'|not_modelled={",".join(f"{k}={v}" for k, v in sorted(passed.items())) or "none"}', flush=True)
        if used:
            lines.append(f'do local row=maps[{target}]; if row then row.map_sound_plans={pack_lua(used)} end end')
    else:
        # Nothing the Starter can play (every row left out, a missing pack for instance): keep today's sounds.
        print(f'MAP_SOUNDS_SKIPPED|map={map_id}|reason=no_rows|left_out={summary or "none"}', flush=True)
    for detail in omissions:
        print(f'MAP_SOUND_ZONE_DETAIL|map={map_id}|{detail}', flush=True)
    if any('sound' in zone or 'reverb' in zone or 'interior' in zone for zone in zones):
        zone_summary = ','.join(f'{reason}={count}' for reason, count in sorted(zone_skipped.items()))
        print(f'MAP_SOUND_ZONES|map={map_id}|zones={len(zones)}|with_sound={sum("sound" in z for z in zones)}'
              f'|with_reverb={sum("reverb" in z for z in zones)}|left_out={zone_summary or "none"}', flush=True)
        lines.append(f'do local row=maps[{target}]; if row then row.map_zones={pack_lua(zones)} end end')
    elif document['zones']:
        zone_summary = ','.join(f'{reason}={count}' for reason, count in sorted(zone_skipped.items()))
        print(f'MAP_SOUND_ZONES|map={map_id}|zones={len(document["zones"])}|with_sound=0'
              f'|left_out={zone_summary or "none"}', flush=True)
    if cues:
        cue_summary = ','.join(f'{reason}={count}' for reason, count in sorted(cue_skipped.items()))
        print(f'MAP_SOUND_CUES|map={map_id}|cues={len(cues)}|left_out={cue_summary or "none"}', flush=True)
        lines.append(f'do local row=maps[{target}]; if row then row.lightning_cues={pack_lua(cues)} end end')
    return lines


def _asset_pack_calls(selected, public, objectives, announcement, workspace, staged=None):
    """Lua lines giving the selected map its asset pack rows; ValueError refuses the join (#614)."""
    # FIX(asset-pack-client-collision) #614
    # Depends on: asset_packs.match_rows building asset_pack_contract.runtime_rows from the pack.json bytes the
    # host announced, and lua/client.lua building them with runtime-fixes/asset_pack_shapes.lua.
    from asset_pack_contract import lua_value
    from asset_packs import AssetPackRefused, match_rows

    if selected is None or public or workspace is None:
        raise ValueError('Asset packs need a verified private match map.')
    if objectives is None:
        raise ValueError('This map uses asset packs, but its objectives were not verified. Update the map.')
    if not (ROOT / 'runtime-fixes/asset_pack_shapes.lua').is_file():
        raise ValueError('Update the community client to join this map: its asset pack runtime is missing.')
    try:
        rows = match_rows(announcement, objectives.decode('utf-8'), workspace,
                          emit=lambda line: print(line, flush=True), staged=staged if staged is not None else {})
    except UnicodeDecodeError as exc:
        raise ValueError('This map uses asset packs, but its objectives are not text.') from exc
    except AssetPackRefused as exc:
        raise ValueError(str(exc)) from exc
    key = json.dumps(selected.id)
    return [f'assert(maps[{key}]).asset_pack_gameplay={lua_value(rows["gameplay"])}',
            f'assert(maps[{key}]).asset_pack_models={lua_value(rows["models"])}']


def _minimap_lua(value):
    """Write the strictly validated framing data as a Lua table literal."""
    if isinstance(value, dict):
        return '{' + ','.join(f'[{json.dumps(key)}]={_minimap_lua(item)}' for key, item in value.items()) + '}'
    if isinstance(value, list):
        return '{' + ','.join(_minimap_lua(item) for item in value) + '}'
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


_MAP_WEATHER_LUA = """
local function music_route(music)
 if music==nil then return end
 assert(type(music)=='table','map_music_contract')
 for key in pairs(music) do
  assert(key=='track' or key=='playlist' or key=='first','map_music_contract')
 end
 if music.track~=nil then
  assert(type(music.track)=='string' and music.playlist==nil and music.first==nil,'map_music_contract')
  assert(#music.track<=256 and music.track:match('^[A-Za-z0-9][A-Za-z0-9_.-]*$'),'map_music_contract')
  local legacy=music.track:match('^[a-z0-9][a-z0-9-]*$') and (music.track:gsub('-','_')) or nil
  return legacy, music.track
 end
 local first=music.first
 assert(music.playlist=='t1' and type(first)=='number' and first%1==0 and first>=1 and first<=10,
        'map_music_contract')
 local playlist='playlist_t1_'..string.format('%d',first)
 return playlist,playlist
end

-- FIX(vehicle-weapon-audio) #674
-- Depends on: the weapon field naming an event in the selected ENV pack. Try authored bindings in
-- the current layer before the source cue, preserving map overrides above all pack defaults.
local function pack_candidates(layers, event, variation, source)
 if not event then return end
 local candidates, seen={}, {}
 local function add(asset, spec)
  if asset and not seen[asset] then
   candidates[#candidates+1]={asset=asset,volume=spec.volume or 1,pitch=spec.pitch or 1,
    volume_jitter=spec.volume_jitter,pitch_jitter=spec.pitch_jitter,attenuation=spec.attenuation,
    start_time=spec.start_time}
   seen[asset]=true
  end
 end
 local function add_sound(sound, spec)
  if not sound then return end
  if not sound.choices then add(sound.asset,spec);return end
  local total=0
  for _,choice in ipairs(sound.choices) do total=total+choice.weight end
  local pick=math.random()*total
  for _,choice in ipairs(sound.choices) do
   pick=pick-choice.weight
   if pick<=0 then add(choice.asset,spec);break end
  end
  for _,choice in ipairs(sound.choices) do add(choice.asset,spec) end
 end
 local function add_binding(layer, key, fallback)
  if not key then return end
  local binding=layer.bindings[key]
  if not binding then add_sound(layer.events[key],{});return end
  if binding.event then
   add_sound(layer.events[binding.event] or (fallback and fallback.events[binding.event]),binding)
  else
   add_sound(binding,binding)
  end
 end
 for _,layer in ipairs(layers) do
  add_binding(layer[1],variation,layer[2])
  add_binding(layer[1],event,layer[2])
  if source and event:match('^vehicle%.') then add_sound(layer[1].events[source],{}) end
 end
 if #candidates>0 then return candidates end
end

-- TA map music (Tribes3MapTool#564): TrMapMusicInfo's cues, played by score intensity. Source cue ids are looked up
-- in the selected MUS pack, then the map override. Returns the checked block, or nil and why. Unknown names at any
-- level (keys, battle levels, intensity rules and scores, fade names, stinger sides) are ignored and named, never
-- refused, so later data leaves this Starter as it is; only a wrong type or an out-of-range value refuses the block.
local MUSIC_CUE_ROLES={flag=true,death=true,won=true,lost=true,ambient=true}
local MUSIC_INTENSITY_BY={goal_fraction=true}
local MUSIC_INTENSITY_SCORE={own=true,leading=true}
local function music_cues_contract(cues,named)
 if type(cues)~='table' then return nil,'not_a_table' end
 local function cue(value) return type(value)=='string' and #value<=256 and value:match('^[A-Za-z0-9_][A-Za-z0-9_.-]*$')~=nil end
 local function number(value,low,high) return type(value)=='number' and value==value and value>=low and value<=high end
 local kept={}
 for key,value in pairs(cues) do
  if key=='battle' then
   if type(value)~='table' then return nil,'battle' end
   kept.battle={}
   for level,id in pairs(value) do
    if level~='low' and level~='medium' and level~='high' then named[#named+1]='battle.'..tostring(level)
    elseif not cue(id) then return nil,'battle.'..level
    else kept.battle[level]=id end
   end
  elseif MUSIC_CUE_ROLES[key] then
   if not cue(value) then return nil,key end
   kept[key]=value
  elseif key=='stingers' then
   if type(value)~='table' then return nil,'stingers' end
   kept.stingers={}
   for role,id in pairs(value) do
    if type(role)~='string' or not role:match('^[A-Za-z][A-Za-z0-9_]*$') then return nil,'stingers.role' end
    if type(id)=='table' then
     local sides={}
     for side,sided in pairs(id) do
      if side~='friendly' and side~='enemy' then named[#named+1]='stingers.'..role..'.'..tostring(side)
      elseif not cue(sided) then return nil,'stingers.'..role
      else sides[side]=sided end
     end
     kept.stingers[role]=sides
    elseif not cue(id) then return nil,'stingers.'..role
    else kept.stingers[role]=id end
   end
  elseif key=='intensity' then
   if type(value)~='table' then return nil,'intensity' end
   local score=value.score==nil and 'own' or value.score
   if type(value.by)~='string' or type(score)~='string' then return nil,'intensity' end
   for name in pairs(value) do
    if name~='by' and name~='score' and name~='medium' and name~='high' then named[#named+1]='intensity.'..tostring(name) end
   end
   if not MUSIC_INTENSITY_BY[value.by] then
    named[#named+1]='intensity.by='..tostring(value.by)  -- an unknown rule stays on low
   elseif not MUSIC_INTENSITY_SCORE[score] then
    named[#named+1]='intensity.score='..tostring(score)  -- the same: no intensity, so low
   else
    if not number(value.medium,0,1) or not number(value.high,0,1) or value.medium>value.high then
     return nil,'intensity'
    end
    kept.intensity={by=value.by,score=score,medium=value.medium,high=value.high}
   end
  elseif key=='fade_s' then
   if type(value)~='table' then return nil,'fade_s' end
   kept.fade_s={}
   for name,seconds in pairs(value) do
    if name~='out' and name~='in' and name~='flag' then named[#named+1]='fade_s.'..tostring(name)
    elseif not number(seconds,0,30) then return nil,'fade_s'
    else kept.fade_s[name]=seconds end
   end
  elseif key=='volume' or key=='stinger_volume' then
   if not number(value,0,16) then return nil,key end
   kept[key]=value
  else
   named[#named+1]=tostring(key)
  end
 end
 return kept
end

local function apply_pack(id, authored)
 local map=sound_catalog.maps[id]
 local row=maps[id]
 if not map or not row then return end
 -- FIX(map-fields-forward-compatible) Tribes3MapTool#564: objectives' top-level keys are read by name and
 -- unknown ones ignored, so new map data (music_cues, weather_camera) leaves an older Starter as it was; only
 -- music itself refuses keys it does not know.
 -- Depends on: music_route accepting only track, playlist and first.
 local route,track=music_route(authored.music)
 local name=authored.sound_set
 local selected=(type(name)=='string' and sound_catalog.packs[name]) or {}
 local environmental,music=selected.ENV,selected.MUS
 row.sound_set=environmental and name or nil
 if not environmental and not music then
  local requested='none'
  if name~=nil then requested=type(name)=='string' and name:match('^[A-Z0-9][A-Z0-9]$') or 'invalid' end
  print('SOUND_SET_FALLBACK|map='..id..'|requested='..requested..'|used=retail_T3')
 end
 local override=map.override
 local function layers_for(pack)
  local layers={}
  if override then layers[#layers+1]={override,pack} end
  if pack then layers[#layers+1]={pack} end
  return layers
 end
 local environmental_layers=layers_for(environmental)
 if #environmental_layers>0 then
  row.resolve_sound=function(event, variation, source) return pack_candidates(environmental_layers,event,variation,source) end
 end
 -- TA-ENV may not be published yet. A verified, already staged T2-ENV
 -- can supply vehicle audio only. Leave the map's other sound layers alone.
 local backup=name=='TA' and not environmental and row.asset_pack_gameplay
              and row.asset_pack_gameplay.vehicles and sound_catalog.packs.T2
 if backup and backup.ENV then
  local fallback={{backup.ENV}}
  row.resolve_vehicle_sound=function(event)
   if type(event)~='string' or not (event:match('^vehicle%.') or event:match('^ui%.vehicle%.')) then return end
   return pack_candidates(environmental_layers,event) or pack_candidates(fallback,event)
  end
 end
 row.ambient_sounds=override and override.ambients
 row.music_route=route
 -- FIX(music-cues-only-silence-music) Tribes3MapTool#564: a bad music_cues block silences only this map's music;
 -- it is checked here, after the pack is chosen, and never raises into apply_weather's fallback.
 -- Depends on: apply_pack running after the map's other objectives fields; music_cues_contract never raising.
 row.music_cues=nil
 if authored.music_cues~=nil then
  local named={}
  local ok,kept,why=pcall(music_cues_contract,authored.music_cues,named)
  if not ok then kept,why=nil,'error' end
  row.music_cues=kept
  if not kept then print('MUSIC_CUES_SKIPPED|map='..id..'|reason='..tostring(why)) end
  if kept and #named>0 then table.sort(named);print('MUSIC_CUES_IGNORED|map='..id..'|keys='..table.concat(named,',')) end
 end
 row.music_candidates=pack_candidates(layers_for(music),'music.match',track ~= 'music.match' and track)
 -- FIX(music-pack-fixed-gains) T3FrontEndClient#948: the selected MUS pack's track_volume (TA's 0.4) scales every
 -- music track it plays, as TA's CreateNewTrack does; no music_mix leaves the gain at exactly 1.
 -- Depends on: packaged_sounds keeping only a checked music_mix on a MUS pack.
 local track_gain=music and music.music_mix and music.music_mix.track_volume or 1
 for _,candidate in ipairs(row.music_candidates or {}) do candidate.volume=candidate.volume*track_gain end
 -- FIX(ta-music-cues-play) T3BackEndServer#657: each music state the map names (TrMapMusicInfo's cues) is looked
 -- up by its source id in the map override, then the selected MUS pack, with the cue's own gains. A cue neither
 -- holds is named once and that state stays silent; the map's other states still play.
 -- Depends on: music_event_sound keeping the cue and modulator gains in the layer's cue_events; music_cues_contract
 -- checking the block.
 row.music_cue_sounds=nil
 if row.music_cues and (music or override) then
  local found,missing={},{}
  local function resolve(role,cue)
   local sound=(override and override.cue_events and override.cue_events[cue])
    or (music and music.cue_events and music.cue_events[cue])
   if not sound then missing[#missing+1]=cue;return end
   local gain,options=sound.gain or 1,{}
   if sound.choices then
    for _,choice in ipairs(sound.choices) do
     options[#options+1]={asset=choice.asset,weight=choice.weight,volume=gain*(choice.gain or 1)*track_gain}
    end
   else
    options[1]={asset=sound.asset,weight=1,volume=gain*track_gain}
   end
   found[role]=options
  end
  for level,cue in pairs(row.music_cues.battle or {}) do resolve('battle.'..level,cue) end
  for _,role in ipairs({'flag','death','won','lost','ambient'}) do
   if row.music_cues[role] then resolve(role,row.music_cues[role]) end
  end
  if #missing>0 then table.sort(missing);print('MUSIC_CUES_MISSING|map='..id..'|cues='..table.concat(missing,',')) end
  if next(found) then row.music_cue_sounds=found end
 end
 -- FIX(ta-music-stingers) T3FrontEndClient#952: each stinger role of the selected MUS pack's table plays its cue,
 -- looked up like the music states (map override, then the pack), at the cue's own gains times the pack's
 -- stinger_volume. TA sets a stinger's volume to m_fStingerVolumeMultiplier alone, so track_volume never applies.
 -- A pack without the table leaves row.music_stinger_sounds nil and the match plays as before.
 -- Depends on: packaged_sounds keeping only a checked music_stingers and music_mix on a MUS pack.
 row.music_stinger_sounds=nil
 if music and music.music_stingers then
  local stinger_gain=music.music_mix and music.music_mix.stinger_volume or 1
  local found,missing={},{}
  for role,cue in pairs(music.music_stingers) do
   local sound=(override and override.cue_events and override.cue_events[cue])
    or (music.cue_events and music.cue_events[cue])
   if sound then
    local gain,options=(sound.gain or 1)*stinger_gain,{}
    if sound.choices then
     for _,choice in ipairs(sound.choices) do
      options[#options+1]={asset=choice.asset,weight=choice.weight,volume=gain*(choice.gain or 1)}
     end
    else
     options[1]={asset=sound.asset,weight=1,volume=gain}
    end
    found[role]=options
   else
    missing[#missing+1]=cue
   end
  end
  if #missing>0 then table.sort(missing);print('MUSIC_STINGERS_MISSING|map='..id..'|cues='..table.concat(missing,',')) end
  if next(found) then row.music_stinger_sounds=found end
 end
end

-- FIX(t2-minimap-turrets) #327, Tribes3MapTool#57: the turret count comes from the map's own layout.
-- Depends on: turrets_per_team in the map data, never the map id or name.
local function apply_turret_count(row,layout)
 local count=type(layout)=='table' and layout.turrets_per_team
 if type(count)=='number' and count%1==0 and count>=1 and count<=10 then row.turrets_per_team=count end
end

-- FIX(client-field-row-isolated) #764, T3BackEndServer#1014: a field row that fails these checks is left out on its own, with
-- one line naming the map, the row and the reason; the map's other fields are still mirrored and coloured. Halves
-- go up to FIELD_HALF_LIMIT_CM, and pitch and roll are taken, as the host takes them.
-- Depends on: the host's objective_layouts.lua accepting the same rows (FIELD_HALF_LIMIT_CM, pitch_degrees and
-- roll_degrees within 360), so a row the host plays is never left out here.
-- T3_FORCE_FIELD_HALF_LIMIT_CM 3500
local FIELD_HALF_LIMIT_CM=3500
local function apply_force_fields(row,layout,id)
 if type(layout)~='table' or type(layout.power_groups)~='table' then return end
 local gates=layout.powered_shields
 if type(gates)~='table' or #gates==0 or #gates>32 then return end
 local function in_range(value,minimum,maximum)
  return type(value)=='number' and value>=minimum and value<=maximum
 end
 local modes={team=true,all=true,enemy=true,none=true}
 for index in pairs(gates) do
  if math.type(index)~='integer' or index<1 or index>#gates then return end
 end
 local function problem(gate)
  if type(gate)~='table' or (gate.team~=1 and gate.team~=2 and gate.team~=0)
      or type(gate.power_group)~='string' or layout.power_groups[gate.power_group]==nil then return 'identity' end
  if not in_range(gate.yaw_degrees,-360,360)
      or (gate.pitch_degrees~=nil and not in_range(gate.pitch_degrees,-360,360))
      or (gate.roll_degrees~=nil and not in_range(gate.roll_degrees,-360,360)) then return 'rotation' end
  if gate.passable~=nil and modes[gate.passable]~=true then return 'passable' end
  -- FIX(neutral-field-depth) #963: Only independently powered barriers may belong to neither side.
  -- Depends on: the map's power group and the collision depth used by client.lua.
  if gate.team==0 then
   local group=layout.power_groups[gate.power_group]
   if type(group)~='table' or group.team~=0 or group.mode~='always_on' or gate.passable==nil
      or (gate.on_power_loss~=nil and gate.on_power_loss~='drop') then return 'identity' end
   if not in_range(gate.half_depth_cm,0,1000) or gate.half_depth_cm==0 then return 'extent' end
  end
  local point,half=gate.position_cm,gate.half_size_cm
  if type(point)~='table' or #point~=3 or not in_range(point[1],-2e6,2e6) or not in_range(point[2],-2e6,2e6)
      or not in_range(point[3],-2e6,2e6) then return 'position' end
  if type(half)~='table' or #half~=2 or not in_range(half[1],0,FIELD_HALF_LIMIT_CM) or half[1]==0
      or not in_range(half[2],0,FIELD_HALF_LIMIT_CM) or half[2]==0 then return 'extent' end
 end
 local kept,has_access_type={},false
 for index=1,#gates do
  local gate=gates[index]
  local reason=problem(gate)
  if reason then
   print(('FORCE_FIELD_ROW_SKIPPED|map=%s|row=%d|reason=%s'):format(tostring(id),index,reason))
  else
   kept[#kept+1]=gate
   has_access_type=has_access_type or gate.passable~=nil
  end
 end
 if has_access_type then
  row.force_fields=kept
  -- The host's own rows, kept apart from a source-game style's force_fields: client.lua mirrors who may pass.
  row.shield_access=kept
 end
end

local function apply_weather(id,path)
 local row=assert(maps[id],'weather_catalog_map_missing')
 local env={assert=assert,type=type,ipairs=ipairs,pairs=pairs,setmetatable=setmetatable,
            string={format=string.format}}
 local adapter, metadata=assert(loadfile(path,'t',env))()
 if type(adapter)=='function' and type(metadata)=='table' then adapter=metadata end
 if type(adapter)~='table' then return end
 -- Map Tool equipment layouts bind to a world identity, including for author-named maps.
 local editor=adapter.editor_layout
 local own_editor=type(editor)=='table' and editor.format==1 and editor.map_id==id
     and editor.package==row.package and editor.world==row.world
 if own_editor then
  apply_turret_count(row,editor.layout)
  apply_force_fields(row,editor.layout,id)
 end
 -- A Map Tool export keeps its layout in editor_layout and its sound set, liquids, music and weather at the top
 -- level (Quagmire T2 v004, Dec 2: without this the draft lost its T2 sounds and splashes). Decide it from the data,
 -- never from the id: the author-key ids (DMW_Katabatic_T2, Dec 9) failed the old DraftT2NNN check and lost their
 -- emergency lighting and turret counts (#577). A bare editor_layout wrapper is unwrapped the same way.
 -- FIX(t2-lighting-from-map-data) #577, #137: a Map Tool export is found from its editor_layout naming this
 -- map's id, package and world, so T2 emergency lighting and turret counts survive any map rename.
 -- Depends on: no client code keyed on map ids or names (test_map_id_gates.py); the Map Tool writing
 -- editor_layout with map_id, package and world; lua/client.lua configure_draft_interior_lighting.
 local draft,export
 if own_editor then
  if adapter.format==1 and adapter.map_id==id then
   draft,export,adapter=adapter,true,editor
  elseif adapter.format==nil and adapter.descriptor==nil then
   export,adapter=true,editor
  end
 end
 local authored,layout=adapter.descriptor
 if type(authored)=='function' then
  authored=authored({name=id,package=row.package,world=row.world})
  assert(type(authored)=='table' and authored.name==id and authored.package==row.package
         and authored.world==row.world,'weather_catalog_map_identity')
  layout=authored.base_layout
 elseif adapter.format==1 and (adapter.ambient_fill~=nil or adapter.music~=nil or adapter.music_cues~=nil or adapter.sound_set~=nil or adapter.weather~=nil
     or adapter.weather_drawn~=nil or adapter.weather_camera~=nil or adapter.lightning~=nil or draft~=nil or adapter.liquids~=nil or adapter.lift_zones~=nil or adapter.launchers~=nil or adapter.velocity_zones~=nil or adapter.force_fields~=nil or adapter.emergency_lighting~=nil or adapter.hide_minimap~=nil
     or (type(adapter.layout)=='table' and (adapter.layout.radars_per_team~=nil
         or (export and (adapter.layout.turrets_per_team~=nil or adapter.layout.powered_interiors~=nil))))) then
  assert(adapter.map_id==id and adapter.package==row.package and adapter.world==row.world,
         'weather_catalog_map_identity')
  authored=adapter
  layout=authored.layout
 else return end
 if draft then
  for _,key in ipairs({'sound_set','liquids','liquid_profile_packs','music','music_cues','lift_zones','launchers','velocity_zones',
                   'force_field_source','force_fields','force_field_types','weather','weather_drawn','weather_camera','lightning','emergency_lighting','ambient_fill',
                   'hide_minimap'}) do
   if authored[key]==nil then authored[key]=draft[key] end
  end
 end
 local radars
 if type(layout)=='table' then radars=layout.radars_per_team end
 assert(radars==nil or (type(radars)=='number' and radars%1==0 and radars>=0 and radars<=10),'radar_catalog_count_required')
 local hide=authored.hide_minimap
 assert(hide==nil or hide==false or (hide==true and radars==0),'radar_catalog_hide_requires_no_radars')
 row.radars_per_team=radars
 row.hide_minimap=hide
 -- Only a Map Tool export's layout sets the client turret count and interior circuits; retail and hand-built
 -- adapters keep their own.
 if export and type(layout)=='table' then
  apply_turret_count(row,layout)
 end
 -- FIX(map-cooked-visuals) #738: only a verified descriptor can request lighting changes.
 -- Depends on: verified objectives loaded for the selected catalog map.
 row.ambient_fill=authored.ambient_fill
 if authored.weather~=nil then
  assert(authored.weather==false or type(authored.weather)=='table','weather_catalog_config_required')
  row.weather=authored.weather or nil
  row.weather_authored=true
 end
 -- Weather the map draws itself, under its own name (lua/weather.lua checks it in game). A map may have this,
 -- the weather above, or both.
 row.weather_drawn=authored.weather_drawn
 -- FIX(ta-camera-weather) #786: TA's camera weather and weather zones reach the game; lua/weather.lua checks them.
 -- Depends on: the Map Tool export writing weather_camera at the top level of a format 1 export.
 row.weather_camera=authored.weather_camera
 if authored.liquids~=nil then
  if type(authored.liquids)=='table' then
   row.liquids=authored.liquids
   row.liquid_profile_packs=authored.liquid_profile_packs
  else
   print('Map objectives ignored invalid liquids for '..id)
  end
 end
 -- TA conduits (T3BackEndServer#376): runtime-fixes/lift_zones.lua validates the rows in game.
 if type(authored.lift_zones)=='table' then row.lift_zones=authored.lift_zones end
 -- TA launchers (T3BackEndServer#883): runtime-fixes/launchers.lua validates the rows in game.
 if type(authored.launchers)=='table' then row.launchers=authored.launchers end
 -- FIX(ta-velocity-zones) T3BackEndServer#1009: velocity zones ride beside the launchers, validated in game by the
 -- same module. Depends on: lua/client.lua passing row.velocity_zones to runtime-fixes/launchers.lua.
 if type(authored.velocity_zones)=='table' then row.velocity_zones=authored.velocity_zones end
 -- FIX(t2-lightning-client) T3BackEndServer#1283: T2 lightning storms validated in game by lightning_client.lua.
 -- Depends on: runtime-fixes/lightning_client.lua validating row.lightning in game.
 if type(authored.lightning)=='table' then row.lightning=authored.lightning end
 -- Source-game force-field styles (T3BackEndServer#338): client.lua checks each row before drawing it.
 if type(authored.force_field_source)=='string' and type(authored.force_fields)=='table' then
  row.force_field_source=authored.force_field_source
  row.force_fields=authored.force_fields
  -- FIX(force-field-graph-kind) T3BackEndServer#1246: how each field type is drawn, copied from its style pack.
  -- Depends on: the Map Tool export writing force_field_types beside force_fields; client.lua checking each entry.
  if type(authored.force_field_types)=='table' then row.force_field_types=authored.force_field_types end
 end
 if authored.emergency_lighting~=nil then
  assert(type(authored.emergency_lighting)=='boolean','emergency_lighting_setting_required')
  row.emergency_lighting=authored.emergency_lighting
 end
 -- Asset pack collision (#614) is placed from the export's own base-kit entries, as on the host.
 -- FIX(asset-pack-plain-only-map) Tribes3MapTool#586: keep plain stations when the export has no legacy entries.
 -- Depends on: the export carrying plain actors in editor_layout.layout.pack_actors.
 if export and type(layout)=='table' and row.asset_pack_gameplay~=nil
     and (layout.entries==nil or type(layout.entries)=='table') then
  row.asset_pack_layout=layout.entries or {}
  -- Plain pack actors (TA vehicle station and pad, T3BackEndServer#865), built here as on the host.
  row.asset_pack_actors=layout.pack_actors
  -- FIX(flag-stand-pack-model) T3BackEndServer#881: each team's source-game stand pose, drawn by lua/client.lua.
  -- Depends on: the Map Tool export writing editor_layout flag_stands ({id, team, source_transform}).
  if type(layout.flag_stands)=='table' then row.asset_pack_flag_stands=layout.flag_stands end
 end
 if export and type(layout)=='table' and layout.powered_interiors~=nil then
  row.interior_power={interiors=layout.powered_interiors,groups=layout.power_groups,entries=layout.entries}
 end
 apply_pack(id,authored)
 return true
end
local function load_weather(id,path)
 local ok,applied=pcall(apply_weather,id,path)
 if not ok then print('Map objectives could not configure client options for '..id..': '..tostring(applied)) end
 if not ok or not applied then apply_pack(id,{}) end
end
"""


def main(argv=None, *, retail_join=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--endpoint')
    parser.add_argument('--prepare-only', action='store_true')
    # The in-game menu is running its game from the kept game folder: add this match's maps and change nothing else.
    parser.add_argument('--menu-open', action='store_true', help=argparse.SUPPRESS)
    # The menu is home with no match running: --prepare-only --menu-open may replace stale community files (#672).
    parser.add_argument('--between-matches', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--prepared')
    parser.add_argument('--prepared-sha256')
    parser.add_argument('--map-revision', help=argparse.SUPPRESS)
    parser.add_argument('--expected-map')
    parser.add_argument('--expected-content-hash')
    parser.add_argument('--spectate', action='store_true')
    parser.add_argument('--public-session', action='store_true')
    parser.add_argument('--show-flag-indicators', action='store_true')
    parser.add_argument('--flag-marker-percent', type=int, choices=range(25, 101), help=argparse.SUPPRESS)
    parser.add_argument('--vehicle-key', type=vehicle_key_argument, help=argparse.SUPPRESS)
    parser.add_argument('--vehicle-seat-keys', nargs=2, type=vehicle_key_argument, help=argparse.SUPPRESS)
    parser.add_argument('--match-network-rate', type=int, choices=(500000, 750000), help=argparse.SUPPRESS)
    parser.add_argument('--match-server-label', help=argparse.SUPPRESS)
    parser.add_argument('--projectile-inheritance', help=argparse.SUPPRESS)
    parser.add_argument('--speed-caps', help=argparse.SUPPRESS)
    parser.add_argument('--client-rules', help=argparse.SUPPRESS)
    parser.add_argument('--weapon-loadout', help=argparse.SUPPRESS)
    parser.add_argument('--weapon-library', type=Path, action='append', default=[], help=argparse.SUPPRESS)
    parser.add_argument('--champion-weapon-library', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--thumper-weapon-library', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--weapon-finish-match', help=argparse.SUPPRESS)
    parser.add_argument('--studio-library', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--world-library', type=Path, action='append', default=[], help=argparse.SUPPRESS)
    parser.add_argument('--no-weather', action='store_true')
    parser.add_argument('--boundary-wall', choices=('block', 'ignore'))
    parser.add_argument('--no-boundary-warning', action='store_true')
    parser.add_argument('--minimap-visibility', choices=('hidden', 'hidden_if_sensorless'), help=argparse.SUPPRESS)
    parser.add_argument('--asset-packs', help=argparse.SUPPRESS)
    parser.add_argument('--match-id')
    parser.add_argument('--watch-id')
    parser.add_argument('--test-source', choices=ISOLATED_TEST_SOURCES, help=argparse.SUPPRESS)
    parser.add_argument('--game-dir')
    parser.add_argument('--workspace')
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--rehash', action='store_true')
    parser.add_argument('--headless', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--seconds', type=float, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.weapon_loadout is not None:
        from player_profile import validated_weapon_loadout
        if args.spectate or args.prepare_only or args.check:
            raise ValueError('A weapon loadout requires a player match.')
        args.weapon_loadout = validated_weapon_loadout(json.loads(args.weapon_loadout))
    from player_profile import CHAMPION_WEAPON_SKINS, THUMPER_WEAPON_SKINS, shared_light_finish, weapon_skin_choices
    loadout = args.weapon_loadout or {}
    champion = any(skin in CHAMPION_WEAPON_SKINS for skin in weapon_skin_choices(loadout).values())
    has_legacy_skin = shared_light_finish(loadout) is not None
    thumper = weapon_skin_choices(loadout).get('446') in THUMPER_WEAPON_SKINS
    if thumper != (args.thumper_weapon_library is not None):
        raise ValueError('A Thumper finish requires its selected library.')
    if champion != (args.champion_weapon_library is not None):
        raise ValueError('A champion finish requires a selected champion weapon library.')
    args.weapon_finishes = None
    args.studio_artifacts = None
    if args.weapon_finish_match is not None or args.studio_library is not None:
        execution = str(retail_join.artifacts / 'owner/execution.json') if retail_join is not None else os.environ.get('T3_CLIENT_DESKTOP_EXECUTION')
        if (args.prepare_only or args.check or not execution
                or args.weapon_finish_match is not None and (
                    re.fullmatch('[0-9a-f]{32}', args.weapon_finish_match) is None
                    or args.spectate and args.weapon_finish_match != args.match_id)):
            raise ValueError('Shared weapon finishes require an owned match.')
        owner = Path(execution).resolve()
        if owner.name != 'execution.json' or owner.parent.name != 'owner' or not owner.parent.parent.is_dir():
            raise ValueError('Shared weapon finishes require the owned match directory.')
        if args.weapon_finish_match is not None:
            args.weapon_finishes = owner.parent.parent/'weapon-finishes.txt'
        if args.studio_library is not None:
            args.studio_artifacts = owner.parent.parent
    if (has_legacy_skin and not args.weapon_library
            or args.weapon_library and not has_legacy_skin and args.weapon_finishes is None
            or len(args.weapon_library) > 4):
        raise ValueError('A weapon skin requires a selected local weapon library.')
    if args.world_library and (len(args.world_library) > 6 or not (args.weapon_library or champion or thumper)):
        raise ValueError('World materials require a selected weapon skin library.')
    projectile_settings = {}
    if args.projectile_inheritance is not None:
        from community_transport import validated_projectile_settings
        if args.spectate or args.prepare_only or args.check:
            raise ValueError('Projectile settings require an admitted player match.')
        projectile_settings = validated_projectile_settings(json.loads(args.projectile_inheritance))
    if args.speed_caps is not None:
        from community_transport import validated_speed_caps
        if args.spectate or args.prepare_only or args.check or args.public_session or not args.expected_map:
            raise ValueError('Speed caps require a verified private player match.')
        args.speed_caps = validated_speed_caps(json.loads(args.speed_caps))
    if args.client_rules is not None:
        from community_transport import validated_client_rules
        if args.spectate or args.prepare_only or args.check or args.public_session or not args.expected_map:
            raise ValueError('Match settings for the game script require a verified private player match.')
        args.client_rules = validated_client_rules(json.loads(args.client_rules))
    if args.no_weather and (args.public_session or not args.expected_map):
        raise ValueError('The weather override requires a verified private match map.')
    if args.public_session and (args.spectate or args.prepare_only or args.check or not args.expected_map):
        raise ValueError('The public lobby requires an admitted match and its verified map.')
    if args.spectate:
        if (args.prepare_only or args.check or args.expected_map is None or args.expected_content_hash is None
                or not re.fullmatch('[0-9a-f]{32}', args.match_id or '')
                or not re.fullmatch('[A-Za-z0-9_-]{16,64}', args.watch_id or '')):
            raise ValueError('Spectating requires the exact admitted match, watcher and map fingerprint.')
    elif args.match_id is not None or args.watch_id is not None:
        raise ValueError('Watcher identity is only valid for a spectator session.')
    args.game_dir, selected_workspace = installation_options(args.game_dir, args.workspace)
    from startup_timing import StartupTiming
    startup = StartupTiming()
    if bool(args.prepared) != bool(args.prepared_sha256):
        raise ValueError('Prepared client requires its exact descriptor and digest.')
    if args.menu_open and not args.prepare_only:
        raise ValueError('Only a preparation can be told that the in-game menu is open.')
    if args.prepare_only and (args.prepared or args.endpoint or args.check):
        raise ValueError('File preparation cannot join a match.')
    if args.map_revision is not None and not args.prepare_only:
        raise ValueError('A map revision must go through owned file preparation.')
    if not args.prepare_only and not args.endpoint:
        raise ValueError('The lobby must provide the selected match endpoint.')
    if args.game_dir is None:
        source = discover_game(None)
    else:
        source = discover_game(args.game_dir)
    workspace = selected_workspace
    if workspace == source or source in workspace.parents:
        raise ValueError('Session workspace must be outside the original game folder.')
    workspace.mkdir(parents=True, exist_ok=True)
    from verified_file_cache import enable_bulk_receipts
    if not args.prepared and not args.rehash:
        enable_bulk_receipts(ROOT, workspace)
    if ((args.expected_map is None) != (args.expected_content_hash is None)):
        raise ValueError('The lobby must provide both the selected map and content fingerprint.')
    if args.expected_content_hash is not None and not re.fullmatch('[0-9a-f]{64}',args.expected_content_hash):
        raise ValueError('Invalid expected map content fingerprint.')
    from client_preparation import lock_stable_game, open_menu_game
    # One kept game for the menu and for classic matches (#394). The menu holds its lock while its game runs
    # from it, so a match prepared or joined from the menu only adds its maps to that running game. A menu that
    # runs a folder of its own (stable is None there) leaves the kept game to the match, as before #394.
    shared = getattr(retail_join, 'stable', None)
    menu_open = args.menu_open or shared is not None
    if args.menu_open:
        try:
            shared = open_menu_game(ROOT, source, workspace)
        except (OSError, ValueError) as exc:
            menu_fallback(exc)
    with (nullcontext(shared) if args.check or menu_open else lock_stable_game(ROOT, source, workspace)) as stable:
        return prepare_or_join(args, source, workspace, startup, stable, projectile_settings=projectile_settings,
                               retail_join=retail_join, menu_open=menu_open)


def menu_fallback(reason):
    # The Starter copies this line into its own log (community_game).
    print('CLIENT_MENU_FALLBACK|This match is prepared in a folder of its own, not inside the open menu\'s game: '
          + ' '.join(str(reason).split()), flush=True)


def apply_match_weapon_choices(template, args, game, resources):
    from player_profile import (CHAMPION_WEAPON_SKINS, THUMPER_WEAPON_SKINS, available_weapon_skins, shared_light_finish,
                                staged_weapon_skin, weapon_skin_choices, with_weapon_skins)

    loadout = getattr(args, 'weapon_loadout', None) or {}
    shared_finishes = getattr(args, 'weapon_finishes', None)
    skins = weapon_skin_choices(loadout)
    champions = {item: skin for item, skin in skins.items() if skin in CHAMPION_WEAPON_SKINS}
    if champions:
        try:
            resources.enter_context(staged_weapon_skin(args.champion_weapon_library, game,
                                                       next(iter(champions.values()))))
        except (OSError, ValueError) as exc:
            for item in champions:
                skins.pop(item)
            print(f'Champion skin pack unavailable. Using stock finishes for its weapons. {exc}', flush=True)
    if skins.get('446') in THUMPER_WEAPON_SKINS:
        try:
            resources.enter_context(staged_weapon_skin(args.thumper_weapon_library, game, skins['446']))
        except (OSError, ValueError, RuntimeError) as exc:
            skins.pop('446')
            print(f'Thumper finish unavailable. Using stock. {exc}', flush=True)
    skin = shared_light_finish(loadout)
    installed = set()
    if skin or shared_finishes is not None:
        for library in args.weapon_library:
            try:
                mounted = resources.enter_context(staged_weapon_skin(library, game))
            except (OSError, ValueError) as exc:
                print(f'Weapon skin library unavailable. {exc}', flush=True)
                continue
            installed = available_weapon_skins(mounted)
            break
    if skin and skin not in installed:
        skins.pop('1')
        print('Selected weapon skin unavailable. Using the stock finish.', flush=True)
    loadout = with_weapon_skins(loadout, skins)
    if shared_finishes is not None:
        marker = 'local sharedFinishes = nil -- Starter shared weapon finishes'
        status = b'stock'
        if installed and template.count(marker) == 1:
            config = {'path': shared_finishes.as_posix(), 'allowed': dict.fromkeys(sorted(installed), True)}
            template = template.replace(marker, 'local sharedFinishes = ' + pack_lua(config))
            applied = shared_light_finish(loadout)
            status = f'verified:{applied}'.encode('ascii') if applied in installed else b'verified'
        try:
            signal = shared_finishes.with_suffix('.status.tmp')
            signal.write_bytes(status)
            signal.replace(shared_finishes.with_suffix('.status'))
        except OSError:
            pass  # Cosmetic sharing remains optional for the owned game process.
    # FIX(world-weapon-skin-alignment) #588
    # Depends on: Enable third-person finishes only after the pinned world cook is mounted.
    marker = 'local worldSkinsAvailable = false -- Starter world materials'
    if (skins or shared_finishes is not None and installed) and template.count(marker) == 1:
        from skin_materials import staged_world
        for source in getattr(args, 'world_library', ()):
            try:
                resources.enter_context(staged_world(source, game))
            except (ValueError, OSError, RuntimeError):
                continue  # Missing or outdated world materials leave the original finishes intact.
            template = template.replace(marker, 'local worldSkinsAvailable = true')
            break
    if getattr(args, 'studio_artifacts', None) is not None:
        from skin_materials import staged_studio
        marker = 'local studioConfig = nil -- Starter Skin Studio'
        runtime = ROOT / 'lua/skin_studio.lua'
        if template.count(marker) == 1 and runtime.is_file():
            try:
                resources.enter_context(staged_studio(args.studio_library, game))
                config = {'runtime': runtime.as_posix(), 'directory': args.studio_artifacts.as_posix()}
                (args.studio_artifacts/'studio.ready').write_bytes(b'1')
                template = template.replace(marker, 'local studioConfig = ' + pack_lua(config))
            except (ValueError, OSError):
                print('Skin Studio materials unavailable. Keeping existing finishes.', flush=True)
    return apply_weapon_loadout(template, loadout) if loadout else template


# FIX(prepare-between-matches-stale) #672: allow --prepare-only --menu-open --between-matches (passed by
# community_game.prepare only when RetailSession.idle_between_matches() is True) to replace stale community files
# in place without falling back to a full second folder. Live joins from another process still refuse.
# Depends on: community_game.prepare passing --between-matches only while no match is running.
def between_matches(retail_join, args=None):
    """True for the menu's own join while its game is home with no match running (#663),
    or for a --prepare-only --menu-open subprocess explicitly started while between matches (#672)."""
    check = getattr(retail_join, 'between_matches', None)
    if check is not None and check():
        return True
    return bool(args is not None and getattr(args, 'prepare_only', False)
                and getattr(args, 'menu_open', False) and getattr(args, 'between_matches', False))


def prepare_or_join(args, source, workspace, startup, stable, *, projectile_settings, retail_join=None,
                    menu_open=False):
    from client_preparation import CONTRACT, OpenAssetLocked, stage, consume

    if args.prepared:
        if args.rehash or args.check:
            raise ValueError('A prepared join cannot change verification policy.')
        startup_progress('checking_prepared')
        with startup.phase('prepared-validation'):
            prepared=consume(ROOT,source,workspace,args.prepared,args.prepared_sha256,
                             expected_map=args.expected_map,expected_content_hash=args.expected_content_hash,stable=stable,
                             additive=menu_open)
        package=json.loads((ROOT/'package-manifest.json').read_text())
    else:
        startup_progress('verifying_package')
        with startup.phase('package-verification'):
            from map_sync import has_session_revision
            session_map_cache = has_session_revision(workspace, args.map_revision)
            if session_map_cache:
                from verified_file_cache import verify_package as verify_client_package
                package = verify_client_package(ROOT, skip_cooked=True)
            else:
                package = verify_package()
        startup_progress('verifying_game')
        with startup.phase('original-verification'):
            manifest,identities,verification=verify_game(source,workspace,args.rehash)
        from map_catalog import verified_catalog
        map_overlay, custom_maps, objectives_downloaded, minimap = None, None, False, None
        with startup.phase('map-verification'):
            if args.map_revision is None:
                catalog = verified_catalog(ROOT)
            else:
                from map_sync import load_overlay
                (map_overlay, catalog, custom_maps, objectives_downloaded, minimap) = load_overlay(
                    workspace, args.map_revision, package, with_minimap=True)
        if args.expected_map is not None and catalog.get(args.expected_map)!=args.expected_content_hash:
            raise ValueError('Your map files do not match this match. Update the community client.')
        if args.check:
            print(json.dumps(dict(build=package['build_id'],game=str(source),verification=verification,capability='join-only'),indent=2))
            return
        startup_progress('staging_game')
        with startup.phase('client-preparation'):
            def staged(slot, additive):
                asset_pack_models=installed_asset_pack_models(workspace)
                announcement = asset_pack_announcement(args.asset_packs)
                # FIX(menu-vehicle-toggle-same-bytes) #663: an installed TA-VEH is staged with or without vehicles, so
                # it always goes through the same model plan.
                # Depends on: vehicle_assets.compatible_models mounting every pinned cook as published whatever the
                # setting.
                # FIX(asset-pack-fleet-fallback) #613
                # Depends on: matching the fleet checked by map_sync and verified again at the final mount.
                if ({'TA-BASE', 'TA-VEH'} & set(asset_pack_models[1]) or
                        (announcement and any(row['id'] in ('TA-VEH', 'T2-VEH') for row in announcement['packs']))):
                    from vehicle_assets import compatible_models
                    asset_pack_models = compatible_models(announcement, workspace, asset_pack_models)
                # FIX(menu-fallback-mount-paths) #1151: a retry still links into the running menu's longer folder.
                # Depends on: --menu-open naming the kept game even when opening its lock failed before staging.
                mount_game = None
                if menu_open and slot is None:
                    from client_preparation import StableGame
                    mount_game = stable.game if stable is not None else StableGame(ROOT, source, workspace).game
                return stage(ROOT,source,workspace,package,manifest,identities,verification,catalog=catalog,map_overlay=map_overlay,
                             custom_maps=custom_maps, objectives_downloaded=objectives_downloaded, stable=slot, minimap=minimap,
                             session_map_cache=session_map_cache, emit=lambda line:print(line,flush=True),
                             sound_packs=installed_sound_packs(workspace, package,
                                                               map_sound_sets(ROOT, map_overlay)),
                             additive=additive, mount_game=mount_game,
                             asset_pack_models=asset_pack_models,
                             # FIX(menu-stale-community-files) #663
                             # Depends on: RetailSession.between_matches, true only with no match running.
                             replace_stale=additive and between_matches(retail_join, args))
            if menu_open and stable is not None:
                # Anything unexpected while adding maps to the menu's running game must not cost the player the
                # match: prepare a folder of its own, which the menu links the maps from, as before #394.
                try:
                    descriptor=staged(stable, True)
                except OpenAssetLocked:
                    raise  # a folder of its own links the same files: only a game restart frees them (#663)
                except Exception as exc:
                    menu_fallback(exc)
                    descriptor=staged(None, False)
            else:
                descriptor=staged(stable, False)  # the kept game, or a folder of its own when main() fell back
        if args.prepare_only:return
        prepared=consume(ROOT,source,workspace,descriptor['path'],descriptor['sha256'],
                         expected_map=args.expected_map,expected_content_hash=args.expected_content_hash,stable=stable,
                         additive=menu_open)
    verification=prepared['verification'];run=Path(prepared['run']);game=Path(prepared.get('stable_game', run/'game'))
    private_executable_sha256=prepared['private_executable_sha256']
    contract=package.get('startup_contract')
    if contract not in (None,'verified-child-map-v1',CONTRACT):
        raise ValueError('Unsupported client startup contract.')
    if contract in ('verified-child-map-v1',CONTRACT) and args.expected_map is None:
        raise ValueError('The lobby must provide the selected map and content fingerprint.')
    if args.spectate and package.get('spectator_contract') != SPECTATOR_CONTRACT:
        raise ValueError('This client does not support the native spectator contract. Update the community client.')
    policy=json.loads((ROOT/'connection-policy.json').read_text(encoding='utf-8'))
    destination=validate_destination(args.endpoint,policy,test_source=args.test_source)
    if retail_join is not None:
        if not args.prepared or args.headless or args.test_source:
            raise ValueError('The retail home requires a prepared Windows match.')
        retail_join.mount_match(game, prepared['game_outputs'])
        game = retail_join.game
    if not running_image('steam.exe'):
        raise RuntimeError('Start Steam and sign in first.')
    from local_http_proxy import loopback_http_failure_preflight
    loopback_http_failure_preflight()
    from player_profile import ProfileSession, load_flag_marker_percent
    from client_bootstrap import apply as bootstrap_runtime, map_name as bootstrap_map
    from community_maps import BY_ID, custom_definitions
    definitions = {**BY_ID, **custom_definitions(package.get('map_definitions', {})),
                   **custom_definitions(prepared.get('custom_maps', {}))}
    bootstrap_contract = package.get('client_bootstrap_contract')
    bootstrap_id = 'Drydock' if args.public_session else args.expected_map
    selected_bootstrap = bootstrap_map(bootstrap_contract, bootstrap_id, definitions=definitions)
    template = bootstrap_runtime((ROOT / 'lua/client.lua').read_text(encoding='utf-8'), bootstrap_contract,
                                 bootstrap_id, definitions=definitions)
    if projectile_settings:
        template = install_projectile_runtime(template, run, projectile_settings)
    map_definitions = write_map_definitions(ROOT, run, definitions, definitions.get(args.expected_map),
                                            package, public=args.public_session,
                                            objectives=prepared.get('map_objectives'), weather_off=args.no_weather,
                                            objectives_cache=workspace if prepared.get('map_objective_cache') else None,
                                            objectives_session_cache=prepared.get('map_objective_session_cache') is True,
                                            minimap=prepared.get('map_minimap'),
                                            map_sounds=prepared.get('map_sounds'),
                                            sound_packs=prepared.get('sound_packs'), minimap_visibility=args.minimap_visibility,
                                            asset_packs=asset_pack_announcement(args.asset_packs), workspace=workspace,
                                            asset_pack_models=staged_asset_pack_models(prepared))
    diagnostic_profile = bool(args.headless or args.test_source or args.seconds is not None)
    with (nullcontext(retail_join) if retail_join is not None else
          ProfileSession(mode=MODE, workspaces=(workspace, source.parent / 'TRIBES3 Client Sessions'),
                         diagnostic=diagnostic_profile, source_game=source, package_root=ROOT,
                         bootstrap_map=selected_bootstrap)) as player_profile, ExitStack() as resources:
        if args.asset_packs:
            announcement = asset_pack_announcement(args.asset_packs)
            if announcement and any(row['id'] in ('TA-VEH', 'T2-VEH') for row in announcement['packs']):
                from vehicle_assets import staged as staged_vehicles
                resources.enter_context(staged_vehicles(announcement, workspace, game,
                                                       prepared=staged_asset_pack_models(prepared)))
        template = apply_match_weapon_choices(template, args, game, resources)
        print('Joining TRIBES 3 Community Server at ' + destination, flush=True)
        print('Session: ' + str(run), flush=True)
        print('CLIENT_PREPARATION_CONSUMED|fileCopyBytes=0|bulkHashBytes=0', flush=True)
        binary=game/REL
        exe=binary/'TribesRivals.exe'
        profile = player_profile.directory(run)
        argv = [str(exe), 'Topaz', '-RallyHereEnv=Retail', '-EpicApp=TribesGameClientLive',
                '-storefront=Steam', '-NoEAC', '-NoEACLogin', '-offline',
                '-abslog=' + str(run / 'game.log'), '-UserDir=' + str(profile), '-nobots',
                '-httpproxy=127.0.0.1:1', '-DefaultPlatformService=NULL', '-nosteam',
                '-noSteamV2', '-noeos', '-Port=0', '-REAResearchScope=' + uuid.uuid4().hex]
        # FIX(direct-network-budget) #802
        # Depends on: the accepted match rate. Override Engine.Player for this process only, preserving Engine.ini.
        rate = getattr(args, 'match_network_rate', None)
        if rate and retail_join is None and not args.spectate:
            argv.append(f'-ini:Engine:[/Script/Engine.Player]:ConfiguredInternetSpeed={rate},ConfiguredLanSpeed={rate}')
        if args.test_source:
            argv.append('-MULTIHOME=' + args.test_source)
        argv += ['-nullrhi', '-nosound', '-unattended'] if args.headless else ['-d3d11'] + (['-fullscreen'] if player_profile.fullscreen_default else [])
        if args.spectate and (any(not (ROOT/name).is_file()for name in ('lua/spectator_client.lua','lua/spectator_materials.lua'))
                or any('@@' + tag + '@@' not in template for tag in
                       ('SPECTATOR_ROLE', 'SPECTATOR_RUNTIME', 'SPECTATOR_MATERIAL_RUNTIME', 'MATCH_LEASE', 'WATCH_ID'))):
            raise ValueError('The spectator runtime is incomplete. Update the community client.')
        if '@@DAMNATION_WATER@@' in template:
            water_runtime = ROOT / 'lua/damnation_water.lua'
            if not water_runtime.is_file():
                raise ValueError('The Damnation water runtime is incomplete. Update the community client.')
            template = template.replace('@@DAMNATION_WATER@@', json.dumps(water_runtime.as_posix(), ensure_ascii=False))
        if '@@ASSET_PACK_SHAPES@@' in template:
            # Asset pack collision (#614); write_map_definitions already refused a pack match without it.
            shapes_runtime = ROOT / 'runtime-fixes/asset_pack_shapes.lua'
            template = template.replace('@@ASSET_PACK_SHAPES@@', json.dumps(shapes_runtime.as_posix(), ensure_ascii=False)
                                        if shapes_runtime.is_file() else 'nil')
        if '@@LIFT_ZONES@@' in template:
            # TA conduits (T3BackEndServer#376). A package without the shared module plays without them.
            lift_runtime = ROOT / 'runtime-fixes/lift_zones.lua'
            template = template.replace('@@LIFT_ZONES@@', json.dumps(lift_runtime.as_posix(), ensure_ascii=False)
                                        if lift_runtime.is_file() and not args.spectate else 'nil')
        if '@@LAUNCHERS@@' in template:
            # TA launchers (T3BackEndServer#883). A package without the shared module plays without them.
            launcher_runtime = ROOT / 'runtime-fixes/launchers.lua'
            template = template.replace('@@LAUNCHERS@@', json.dumps(launcher_runtime.as_posix(), ensure_ascii=False)
                                        if launcher_runtime.is_file() and not args.spectate else 'nil')
        if '@@MOVEMENT_LIMITS@@' in template:
            # FIX(player-movement-limits) T3BackEndServer#1494: the lobby's jet and fall limits on the player's own pawn.
            # Depends on: the shared module shipping in runtime-fixes; a match that changes a limit refuses a Starter
            # without it (CLIENT_RULES), so 'nil' here only means a spectator or a lobby on the game's own values.
            limits_runtime = ROOT / 'runtime-fixes/movement_limits.lua'
            template = template.replace('@@MOVEMENT_LIMITS@@', json.dumps(limits_runtime.as_posix(), ensure_ascii=False)
                                        if limits_runtime.is_file() and not args.spectate else 'nil')
        if '@@LIGHTNING_CLIENT@@' in template:
            # T2 lightning storms (T3BackEndServer#1283); players and spectators alike.
            lightning_runtime = ROOT / 'runtime-fixes/lightning_client.lua'
            template = template.replace('@@LIGHTNING_CLIENT@@', json.dumps(lightning_runtime.as_posix(), ensure_ascii=False)
                                        if lightning_runtime.is_file() else 'nil')
        template = template.replace('@@SHOW_FLAG_INDICATORS@@', 'true' if args.show_flag_indicators else 'false')
        # FIX(hud-minimap-center) #592
        # Depends on: both prepared and retail joins rendering this private match script.
        if not args.headless and 'local minimapCenterFile=nil' in template:
            from player_profile import minimap_center_path
            try:
                path_literal = json.dumps(minimap_center_path().as_posix(), ensure_ascii=False)
            except (OSError, ValueError):
                path_literal = 'nil'  # An unavailable preference must never prevent joining.
            template = template.replace('local minimapCenterFile=nil', 'local minimapCenterFile=' + path_literal, 1)
        template = render_vehicle_key(template, args, profile)
        template = render_test_logging(template)
        server_label = getattr(args, 'match_server_label', None)
        if (not args.headless and isinstance(server_label, str) and server_label.strip()
                and len(server_label) <= 160 and server_label.isprintable()):
            label_literal = json.dumps(server_label.strip(), ensure_ascii=False)
            template = template.replace('local matchServerLabel=nil\n', f'local matchServerLabel={label_literal}\n', 1)
        if args.show_flag_indicators:
            default_size = 'local markerScale=1.0\n'
            size = (args.flag_marker_percent or load_flag_marker_percent()) / 100
            template = template.replace(default_size, f'local markerScale={size}\n', 1)
            if not args.flag_marker_percent:
                # Follow the saved size during the match too (#491). A size passed on the
                # command line (the Linux join worker) stays fixed for the match.
                from player_profile import flag_marker_size_path
                size_file = 'local markerSizeFile=nil\n'
                assert template.count(size_file) == 1, 'flag marker size file switch missing'
                live = json.dumps(flag_marker_size_path().as_posix(), ensure_ascii=False)
                template = template.replace(size_file, f'local markerSizeFile={live}\n', 1)
        if args.speed_caps and any(args.speed_caps.values()):
            marker = 'local speedCaps=nil'
            if template.count(marker) != 1:
                raise ValueError('Update the community client to play with armor speed caps.')
            template = template.replace(marker, 'local speedCaps=' + pack_lua(args.speed_caps))
            # FIX(speed-caps-lift) T3BackEndServer#1494: the same caps lift T3's own limits for their armor.
            # Depends on: lua/client.lua keeping its one 'local playerSpeedCaps=nil' line.
            marker = 'local playerSpeedCaps=nil'
            if template.count(marker) != 1:
                raise ValueError('Update the community client to play with armor speed caps.')
            template = template.replace(marker, 'local playerSpeedCaps=' + pack_lua(args.speed_caps))
        # FIX(client-rules) T3BackEndServer#992
        # Depends on: lua/client.lua keeping its one 'local clientRules=nil' line.
        if args.client_rules:
            marker = 'local clientRules=nil'
            if template.count(marker) != 1:
                raise ValueError("Update the community client to play with this match's settings.")
            template = template.replace(marker, 'local clientRules=' + pack_lua(args.client_rules))
            # FIX(player-movement-limits) T3BackEndServer#1494: the same match rules' 'player' group, for the jet and
            # fall limits on the player's own pawn. Depends on: lua/client.lua keeping its one 'local playerRules=nil'.
            if isinstance(args.client_rules.get('player'), dict):
                marker = 'local playerRules=nil'
                if template.count(marker) != 1:
                    raise ValueError("Update the community client to play with this match's settings.")
                template = template.replace(marker, 'local playerRules=' + pack_lua(args.client_rules['player']))
        if args.boundary_wall is not None:
            marker = 'local blockPerimeter=nil'
            assert template.count(marker) == 1, 'boundary wall switch missing'
            template = template.replace(marker, 'local blockPerimeter=' + ('true' if args.boundary_wall == 'block' else 'false'))
        if args.no_boundary_warning:
            # The lobby turned boundary warnings off for this match (#96).
            switch_on = 'local missionBoundaryWarnings=true' + chr(10)
            switch_off = 'local missionBoundaryWarnings=false' + chr(10)
            assert template.count(switch_on) == 1, 'boundary warning switch missing'
            template = template.replace(switch_on, switch_off)
        template = template.replace('@@GAME_CONTENT@@', json.dumps((game / 'Topaz/Content').as_posix(), ensure_ascii=False))
        settings_path = profile / 'Saved/Config/Windows/GameUserSettings.ini'
        template = template.replace('@@MUSIC_SETTINGS@@', json.dumps(settings_path.as_posix(), ensure_ascii=False))
        if '@@MAP_SOUNDTRACK@@' in template:
            enabled = not args.headless and not args.spectate
            soundtrack = '{routes={}}' if enabled else 'nil'
            soundtrack_player = _SIGNED_SOUNDTRACK_PLAYER
            if soundtrack_player is None and any(row['path']=='map_soundtracks.py' for row in package['files']):
                from map_soundtracks import soundtrack_player
            if soundtrack_player is not None:
                routes = resources.enter_context(soundtrack_player(
                    ROOT, run, package, enabled=enabled, workspace=workspace))
                if routes:
                    keys = ','.join(f'[{json.dumps(name)}]=true' for name in routes)
                    session = json.dumps(run.as_posix(), ensure_ascii=False)
                    soundtrack = f'{{directory={session},routes={{{keys}}}}}'
            template = template.replace('@@MAP_SOUNDTRACK@@', soundtrack)
        weather_module = weather_runtime_path(ROOT, run, package)
        if retail_join is not None:
            template = (template.replace('local joined=false', 'local joined=true', 1)
                        .replace('local externalTravel=false', 'local externalTravel=true', 1))
        expected = retail_join.expected if retail_join is not None else engine_command_line(argv[2:])
        for key, value in dict(EXPECTED=expected, OUTPUT=(run / 'events.txt').as_posix(), DESTINATION=destination, FLAG_MARKERS=(ROOT / 'lua/flag_markers.lua').as_posix(), FLAG_PROJECTION=(ROOT / 'lua/flag_projection.lua').as_posix(), JETPACK_INPUT=(ROOT / 'lua/jetpack_input.lua').as_posix(), GEOMETRY=(ROOT/'lua/geometry_runtime.lua').as_posix(), LEVEL_SETTINGS=(ROOT/'lua/level_settings.lua').as_posix(), MAP_DEFINITIONS=map_definitions.as_posix(), SNOWBLIND_WEATHER=weather_module.as_posix(), SPECTATOR_ROLE='spectator' if args.spectate else 'player', SPECTATOR_RUNTIME=(ROOT/'lua/spectator_client.lua').as_posix(), SPECTATOR_MATERIAL_RUNTIME=(ROOT/'lua/spectator_materials.lua').as_posix(), MATCH_LEASE=args.match_id or '', WATCH_ID=args.watch_id or '').items():
            template = template.replace('@@' + key + '@@', json.dumps(value, ensure_ascii=False))
        if '@@' in template:
            raise RuntimeError('Incomplete client runtime template.')
        if retail_join is not None:
            return retail_join.travel(destination, template, run, spectate=args.spectate)
        write_launcher_script(binary, template)
        save(run / 'session.json', dict(build=package['build_id'], capability='join-only',
                                       role='spectator' if args.spectate else 'player', match_id=args.match_id, watch_id=args.watch_id,
                                       destination=destination, source=str(source), verification=verification,
                                       argv=argv, private_executable_sha256=private_executable_sha256))
        startup_progress('launching_game')
        stopped = threading.Event()
        def monitor():
            path = run / 'events.txt'
            while not stopped.wait(1):
                try:
                    if not path.is_file():
                        continue
                    data = path.read_text(errors='replace') if path.stat().st_size <= 1048576 else 'RUNTIME_ERROR|Output bound'
                    failure = runtime_failure(data.splitlines())
                    if failure:
                        if failure.startswith('RUNTIME_ERROR|asset_pack_'):
                            # The pack collision could not be built here, so this client must not play (#614).
                            print('Unable to join: ' + ASSET_PACK_RUNTIME_FAILURE, flush=True)
                        if not (run / 'cancel.json').exists():
                            save(run / 'cancel.json', dict(cancel=True, reason='Client adapter stopped; see events.txt'))
                        return
                except OSError:
                    continue
        watcher = threading.Thread(target=monitor, daemon=True)
        watcher.start()
        from owned_native_session import run_owned_job
        try:
            if 'stable_game' in prepared:
                stable.starting(run, argv, os.environ.get('T3_CLIENT_DESKTOP_EXECUTION'))
            player_profile.starting_native()
            result = run_owned_job(argv, game, dict(os.environ, SteamAppId='2687970', SteamGameId='2687970'), run / 'execution', budget=args.seconds, cancellation_path=run / 'cancel.json')
            player_profile.confirm_cleanup(result)
            if 'stable_game' in prepared:
                stable.check_idle()
        finally:
            stopped.set()
            watcher.join(timeout=2)
        print('Client session ended: ' + result['status'], flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        print('Unable to join: ' + str(exc), file=sys.stderr)
        sys.exit(1)
