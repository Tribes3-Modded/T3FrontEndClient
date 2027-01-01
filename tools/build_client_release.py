"""Build the Windows Starter of a versioned release (T3BackEndServer#190, #151).

    python tools/build_client_release.py --base <base.zip> --base-sha256 <sha> --channel test \\
        --version 2026.11.30.001 --source-sha <client commit> --store <content store URL> --output <new folder>

Run from an exact export of the pinned client commit (T3BackEndServer's tools/build_release.py does this).
The base archive is a verified Direct Starter. Exactly the files the existing pipelines replace come from
this checkout: the signed feed's files, packaged as the feed packages them
(tools/build_starter_update.source_payload), the files T3BackEndServer's build_direct.py replaces, the
release modules, the Direct entry script and the Phoenix Rising icons. Every other Python module the base
carries also comes from this checkout when it has the module's source (runtime_source), so no Starter code
ships at the base's older revision (#427: lib/client_support.py shipped without its crash-safe write).
The server group list comes from a pinned T3ServerGroup commit on the
branch of the release's channel. Everything else stays as the base
has it; in particular the retail maps' runtime Lua stays, so their map fingerprints keep matching servers.
Community maps are not bundled: only the retail TRIBES 3 maps (in the
player's own game install) stay declared, and every community map downloads from the server and content
store on join. Credentials and updater state in the base (the group invitation) never ship.

Outputs, all in a new folder:
    client/                   the Client Files tree a release installs as releases/<tag>/
    client-manifest.json      its content store manifest (kind client), uploaded under clients/<id>/<version>.json
    starter-install.json      the GitHub release record that pins that manifest's SHA-256
    Phoenix-Rising-Starter-Windows.zip   the full Windows install for new players (no maps): only
                              Start Phoenix Rising.bat in its root, everything else in Client Files\
    SHA256SUMS.txt
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import ExitStack
from http.client import HTTPException
from pathlib import Path, PurePosixPath
from typing import Callable, NamedTuple
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import community_maps  # noqa: E402
from release_contract import (CHANNELS, RELEASE_FILE, map_runtime_payload, parse_tag, read_release_file, release_file,
                              release_tag, version_key)  # noqa: E402
from phoenix_unreal_start import MENU_EXECUTABLE, MENU_PAK  # noqa: E402
from phoenix_retail_package import read_archive as read_retail_menu  # noqa: E402
from release_installs import INSTALL_CHANNEL, INSTALL_RECORD, MAX_FILE, safe_path  # noqa: E402
from starter_update import DIRECT_CHANNEL, UPDATE_CHANNELS, VEHICLE_FILES  # noqa: E402
from tools.match_runtime_files import RELEASE_ONLY, missing as missing_runtime  # noqa: E402
from store_address import fallback_open  # noqa: E402
from tools.build_starter_update import source_payload  # noqa: E402

CLIENT = 'Client Files/'
OPENER = 'Start Clan Wars.bat'  # the base archive's start file (older Direct Starters)
# The release's start file, from this repository (#166): the project is Phoenix Rising.
RELEASE_OPENER = 'Start Phoenix Rising.bat'
# A fixed name, so a stable release's link .../releases/latest/download/<name> never changes.
# One fixed name per channel (T3BackEndServer#221): a dev download says Dev, and stable keeps the plain name.
ARCHIVE = {'stable': 'Phoenix-Rising-Starter-Windows.zip', 'test': 'Phoenix-Rising-Starter-Windows-Dev.zip'}
LAUNCHER = 'Phoenix Rising.exe'
STORE_ID = 'windows-starter'
FROZEN = ('python/', 'runtime/', 'licenses/')  # never replaced from source
EXCLUDED = ('content/', '.starter-update/', '__pycache__/', 'menu/', 'retailmenu/', 'local-host/')
RETAIL_MENU_SOURCE = {'phoenix_retail_start.py', 'phoenix_retail_package.py', 'branding/phoenix-emblem.png',
                      *(f'branding/home-{key}.png' for key in ('play', 'maps', 'about', 'stats', 'armor', 'settings', 'exit')),
                      *(f'lua/phoenix_retail_{name}.lua' for name in ('menu', 'scenes', 'showcase', 'scene_art', 'board'))}
MENU_ONLY = {'phoenix_unreal_start.py', 'phoenix_menu_panels.py', 'native_resource_gate.py', *RETAIL_MENU_SOURCE}
MENU_FILES = {MENU_EXECUTABLE, MENU_PAK}
# Reviewed cooked inputs for Windows Dev. The retail widget is the default;
# the standalone Unreal preview can still be selected explicitly.
DEV_RETAIL_MENU_SHA256 = '6e1fd4979f388e82154550f777c826d0660c3b490cb379c5adf5227cd9e832e4'
DEV_RETAIL_MENU_BYTES = 34_709
DEV_UNREAL_MENU_SHA256 = '5c892010268a145cb9726b187b578caef8f87bc823ae10e9b3755caa5ab36577'
MENU_SUFFIXES = frozenset({'.bin', '.cur', '.dll', '.exe', '.ini', '.json', '.pak', '.txt'})
SECRETS = frozenset({'group-invitation.json', 'instance.lock', 'client-settings.json', 'server-access.json',
                     'player-identity.json', 'phoenix-rising-player-key.json', 'manage-player-key.next'})
ICONS = ('client', 'server', 'editor', 'folder')
# Modules the versioned Starter imports that older packages do not carry, and where they live in the repo.
RELEASE_FILES = {
    **{name: name for name in ('skin_studio.py', 'skin_session.py', 'skin_contract.py',
                               'skin_materials.py', 'official_skins.py', 'lua/skin_studio.lua')},
    'clan_wars_windows.pyw': 'branding/clan_wars_windows.pyw',
    'clan_wars.py': 'clan_wars.py',  # the Phoenix Rising window branding (#166)
    'starter_shortcut.py': 'starter_shortcut.py',  # the desktop shortcut with the v3 icon (#166)
    'starting_popup.py': 'starting_popup.py',  # "Starting Phoenix Rising" until the game has a window
    'branding/phoenix-starting.jpg': 'branding/phoenix-starting.jpg',  # the picture that window shows
    'starting_quips.json': 'starting_quips.json',  # the light-hearted lines under its step (#493)
    'code_sets.py': 'code_sets.py', 'release_installs.py': 'release_installs.py',
    'release_channel.py': 'release_channel.py',  # the Stable/Beta switch (#154)
    'sound_packs.py': 'sound_packs.py',  # the sound pack downloader (T3BackEndServer#117)
    'content_paths.py': 'content_paths.py',  # the shared path budget under Content (T3BackEndServer#1424)
    'map_sounds.py': 'map_sounds.py',  # the shared map sound contract the launcher checks (T3BackEndServer#657)
    # Asset pack collision (#614, T3BackEndServer#857): community_transport imports the contract.
    'asset_pack_contract.py': 'asset_pack_contract.py', 'asset_packs.py': 'asset_packs.py',
    'runtime-fixes/asset_pack_shapes.lua': 'runtime-fixes/asset_pack_shapes.lua',
    **{name: name for name in VEHICLE_FILES},  # present even when the pinned base predates stations
    **{name: name for name in RELEASE_ONLY},  # TA turret aim and recoil (#648); guarded by #660
    'release_contract.py': 'release_contract.py', 'player_identity.py': 'player_identity.py',
    'player_key_backup.py': 'player_key_backup.py',
    'starter_tls.py': 'starter_tls.py',
    'third_party/certifi/ca-bundle.crt': 'third_party/certifi/ca-bundle.crt',
    'third_party/certifi/LICENSE': 'third_party/certifi/LICENSE',
    'server_group.py': 'server_group.py',
    'store_address.py': 'store_address.py',  # the cached store address, r2.dev fallback (T3BackEndServer#277)
    'map_info.py': 'map_info.py', 'map_details.py': 'map_details.py', 'CREDITS.md': 'CREDITS.md',  # #273
    # Keep the catalog, map definitions and verifier at the same revision at either import path.
    'map_catalog.py': 'map_catalog.py',
    'community_maps.py': 'community_maps.py',
    'lib/community_maps.py': 'community_maps.py',
    'compare_map_packages.py': 'compare_map_packages.py',
    'lib/compare_map_packages.py': 'compare_map_packages.py',
    'group_connect.py': 'experimental/direct-hosting/src/group_connect.py',
    'boundary_controls.py': 'boundary_controls.py', 'match_start_line.py': 'match_start_line.py',  # #934
    'map_soundtracks.py': 'map_soundtracks.py',
    'armor_viewport.py': 'experimental/direct-hosting/src/armor_viewport.py',
    'branding/phoenix.ico': 'branding/phoenix.ico',
    # T3BackEndServer's build_direct.py replaces these in every Direct Starter (its `replaced` map).
    'lua/weather.lua': 'lua/weather.lua', 'lib/dynamic_destination.py': 'dynamic_destination.py',
    'direct_update_contract.py': 'direct_update_contract.py', 'starter_update.py': 'starter_update.py',
    'starter_update_signing.py': 'starter_update_signing.py',
    'runtime-fixes/projectile_inheritance.lua': 'runtime-fixes/projectile_inheritance.lua',
    'runtime-fixes/lift_zones.lua': 'runtime-fixes/lift_zones.lua',  # TA conduits (T3BackEndServer#376)
    'runtime-fixes/launchers.lua': 'runtime-fixes/launchers.lua',  # TA launchers (T3BackEndServer#883)
    'runtime-fixes/movement_limits.lua': 'runtime-fixes/movement_limits.lua',  # jet and fall limits (#1494)
    'runtime-fixes/vehicle_shot_log.lua': 'runtime-fixes/vehicle_shot_log.lua',  # shot lines, backend #1535
    'lua/radar_border.png': 'lua/radar_border.png',
    **{f'branding/icons/phoenix_rising_{name}_v3.ico': f'branding/icons/phoenix_rising_{name}_v3.ico'
       for name in ICONS},
}
# lib/ holds import-path copies of root modules. These keep a copy of their own in the checkout's lib/
# (client_support's ROOT is one folder further up); every other lib/ module ships from the root module.
LIB_OWN_SOURCE = frozenset({'lib/client_support.py'})
DIRECT_SOURCE = 'experimental/direct-hosting/src'
ZIP_TIME = (2026, 1, 1, 0, 0, 0)
# The server whitelist comes from its own repository, at a commit on the branch of the release's channel.
SERVER_GROUP = 'servers/server-group.json'
SERVER_GROUP_REPOSITORY = 'Tribes3-Modded/T3ServerGroup'
SERVER_GROUP_BRANCH = {'test': 'test', 'stable': 'production'}


class ReleaseError(Exception):
    pass


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def safe(name):
    path = PurePosixPath(name)
    if (not name or path.as_posix() != name or path.is_absolute() or ':' in name or '\\' in name
            or any(part in ('', '.', '..') for part in path.parts)):
        raise ReleaseError(f'Unsafe path in the base archive: {name!r}')
    return name


def include_base_client_file(name):
    path = PurePosixPath(name)
    return (not name.casefold().startswith(EXCLUDED) and name.casefold() not in MENU_ONLY
            and path.name.casefold() not in SECRETS and not any(part.startswith('.') for part in path.parts))


def read_base(path, expected_sha):
    """Verify the archive and inflate only payloads the release can retain."""
    top, client, seen, dropped = {}, {}, set(), 0
    with Path(path).open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != expected_sha:
            raise ReleaseError('The base archive does not match its pinned SHA-256.')
        source.seek(0)
        with zipfile.ZipFile(source) as bundle:
            for member in bundle.infolist():
                if member.is_dir():
                    continue
                name = safe(member.filename)
                if name.casefold() in seen:
                    raise ReleaseError(f'Duplicate path in the base archive: {name}')
                seen.add(name.casefold())
                if name.startswith(CLIENT):
                    client_name = name[len(CLIENT):]
                    if include_base_client_file(client_name):
                        client[client_name] = bundle.read(member)
                    else:
                        dropped += 1
                else:
                    top[name] = bundle.read(member)
    if not {OPENER, RELEASE_OPENER}.intersection(top) or not {'package-manifest.json', 'python/pythonw.exe'} <= client.keys():
        raise ReleaseError('The base must be a Windows Direct Starter with a launch BAT and Client Files/ with Python.')
    return top, client, dropped


def file_sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def menu_member(name, mode, size, seen):
    """Check one cooked menu file: under Menu/, an expected type and size, never profiles or logs."""
    part = PurePosixPath(name)
    if (part.parts[0] != 'Menu' or part.suffix.lower() not in MENU_SUFFIXES
            or not safe_path(name) or mode not in (0, stat.S_IFREG) or not 0 < size <= MAX_FILE
            or any(p.casefold() in {'saved', 'logs', 'crypto.json',
                                   'client-settings.json', 'connection.json', 'player-identity.json',
                                   'phoenix-rising-player-key.json'}
                   for p in part.parts[1:]) or name.casefold() in seen):
        raise ReleaseError(f'Unexpected Unreal menu member: {name}')
    seen.add(name.casefold())


def read_unreal_menu(path, expected_sha):
    """Take only the cooked menu from a pinned Windows playtest ZIP, never its launcher or profiles."""
    if expected_sha != DEV_UNREAL_MENU_SHA256:
        raise ReleaseError('The Unreal playtest ZIP must match the verified Dev menu pin in the release builder.')
    if file_sha256(path) != expected_sha:
        raise ReleaseError('The Unreal playtest ZIP does not match its pinned SHA-256.')
    files, seen = {}, set()
    with zipfile.ZipFile(path) as package:
        for member in package.infolist():
            if member.is_dir() or not member.filename.casefold().startswith('menu/'):
                continue
            name = safe(member.filename)
            menu_member(name, stat.S_IFMT(member.external_attr >> 16), member.file_size, seen)
            files[name] = package.read(member)
    if not MENU_FILES <= files.keys():
        raise ReleaseError('The playtest ZIP is missing the Windows menu executable or cooked PAK.')
    return files


def fetch_retail_menu(store, folder):
    if not store.startswith('https://'):
        raise ReleaseError('The content store must use HTTPS.')
    url = f"{store.rstrip('/')}/files/{DEV_RETAIL_MENU_SHA256}"
    request = Request(url, headers={'User-Agent': 'Phoenix-Rising-Release-Builder', 'Accept-Encoding': 'identity'})
    try:
        with fallback_open(urlopen)(request, timeout=30) as response:
            raw = response.read(DEV_RETAIL_MENU_BYTES + 1)
    except (OSError, HTTPException) as exc:
        raise ReleaseError(f'Cannot download the pinned retail Phoenix menu from {url}: {exc}') from exc
    if len(raw) != DEV_RETAIL_MENU_BYTES or sha256(raw) != DEV_RETAIL_MENU_SHA256:
        raise ReleaseError('The downloaded retail Phoenix menu does not match its pinned size and SHA-256.')
    archive = Path(folder) / 'PhoenixRetailMenu-AirArena-UE5.3.2.zip'
    archive.write_bytes(raw)
    return archive, DEV_RETAIL_MENU_SHA256


class MenuRelease(NamedTuple):
    """Reuse the cooked menu of an earlier Windows Dev release that shipped the pinned menu.
    fetch_record and fetch are the Starter's own release downloads; tests pass their own."""
    tag: str
    fetch_record: Callable = None
    fetch: Callable = None


def read_release_menu(source):
    """The Menu/ tree of an earlier test release, verified like a player's install of it.

    The release's GitHub record pins its client manifest, the manifest pins every file, and the release's
    SOURCE-INFO.json must record the same pinned menu archive (DEV_UNREAL_MENU_SHA256), so the reuse path
    proves exactly the menu the ZIP path accepts. Returns (files, provenance)."""
    import release_installs as ri
    tag = source.tag
    parsed = parse_tag(tag) if isinstance(tag, str) else None
    if parsed is None or parsed[0] != 'test':
        raise ReleaseError('Reuse the Unreal menu only from an earlier test release tag.')
    try:
        record = ri.decode_record((source.fetch_record or ri.github_record)(tag), tag)
        fetch = source.fetch or ri.store_fetch
        store = record['store'].rstrip('/')
        rows = ri.validate_manifest(fetch(f'{store}/{record["manifest"]}', ri.MAX_MANIFEST), record,
                                    client_id=STORE_ID)
    except (ri.InstallError, OSError, ValueError) as exc:
        raise ReleaseError(f'Cannot verify the {tag} client release: {exc}') from exc
    by_path = {row['path']: row for row in rows}

    def read(row):
        try:
            data = fetch(f'{store}/files/{row["sha256"]}', row['bytes'])
        except (ri.InstallError, OSError) as exc:
            raise ReleaseError(f'Cannot download {row["path"]} of {tag}: {exc}') from exc
        if len(data) != row['bytes'] or sha256(data) != row['sha256']:
            raise ReleaseError(f'{row["path"]} of {tag} failed its hash check.')
        return data

    if 'SOURCE-INFO.json' not in by_path:
        raise ReleaseError(f'{tag} has no release provenance.')
    try:
        info = json.loads(read(by_path['SOURCE-INFO.json']))
    except ValueError as exc:
        raise ReleaseError(f'The {tag} release provenance is not valid JSON.') from exc
    if not isinstance(info, dict) or info.get('release') != tag:
        raise ReleaseError(f'The {tag} release provenance names another release.')
    if info.get('unreal_menu_archive_sha256') != DEV_UNREAL_MENU_SHA256:
        raise ReleaseError(f'{tag} did not ship the verified Dev menu pin in the release builder.')
    files, seen = {}, set()
    for name, row in sorted(by_path.items()):
        if name.casefold().startswith('menu/'):
            menu_member(name, 0, row['bytes'], seen)
            files[name] = read(row)
    if not MENU_FILES <= files.keys():
        raise ReleaseError(f'{tag} is missing the Windows menu executable or cooked PAK.')
    return files, {'release': tag, 'client_manifest_sha256': record['manifestSha256']}


def retail_maps_only(manifest):
    """Declare only the retail maps (their content is the player's TRIBES 3 install)."""
    definitions = community_maps.declared_definitions(manifest)
    native = [name for name, definition in definitions.items() if definition.native]
    if not native:
        raise ReleaseError('The base declares no retail maps.')
    manifest['community_maps'] = native
    manifest['map_definitions'] = {k: v for k, v in manifest.get('map_definitions', {}).items() if k in native}
    manifest['map_runtime'] = {k: v for k, v in manifest.get('map_runtime', {}).items() if k in native}
    manifest['shared_content'] = {}
    for key in ('map_art_revisions', 'map_release'):
        if isinstance(manifest.get(key), dict):
            manifest[key] = {k: v for k, v in manifest[key].items() if k in native}
    community_maps.declared_shared_content(manifest)
    return native


class LocalHostBundle(NamedTuple):
    path: Path
    sha256: str
    backend_commit: str


def read_local_host(bundle, tag):
    """Read only the checksum-pinned Windows runtime of this exact release."""
    if not re.fullmatch(r'[0-9a-f]{40}', bundle.backend_commit):
        raise ReleaseError('Pin the backend commit for Local Play.')
    files, seen = {}, set()
    with bundle.path.open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != bundle.sha256:
            raise ReleaseError('The Local Play bundle does not match its pinned SHA-256.')
        source.seek(0)
        with zipfile.ZipFile(source) as archive:
            for row in archive.infolist():
                name = row.filename
                if (not safe_path('local-host/' + name) or name.casefold() in seen or row.is_dir()
                        or stat.S_IFMT(row.external_attr >> 16) not in (0, stat.S_IFREG)
                        or row.file_size > MAX_FILE
                        or PurePosixPath(name).name.casefold() in SECRETS | {'direct-settings.json', 'connection.json'}
                        or not (name.startswith(('host/', 'operator/')) or name in {RELEASE_FILE, 'shared-content.json'})):
                    raise ReleaseError(f'Unexpected Local Play bundle member: {name!r}')
                seen.add(name.casefold())
                files[name] = archive.read(row)
    required = {RELEASE_FILE, 'shared-content.json', 'host/base-game-manifest.json', 'host/package-manifest.json',
                'operator/direct_service.py', 'operator/local_play_service.py'}
    if not required <= files.keys() or read_release_file(files[RELEASE_FILE])['client'] != tag:
        raise ReleaseError('The Local Play bundle does not match this Windows Starter release.')
    return {'local-host/' + name: raw for name, raw in files.items()}


def server_group_list(repo, sha, channel, *, branch_check=True):
    """The server group list from a T3ServerGroup clone at a pinned commit, read from git objects.

    A test release takes it from T3ServerGroup's test branch and a stable one from production, so production
    Starters only trust servers whose admission an admin signed off.
    """
    import server_group
    if not re.fullmatch(r'[0-9a-f]{40}', sha or ''):
        raise ReleaseError('Pin the full T3ServerGroup commit SHA.')

    def git(*args):
        result = subprocess.run(['git', '-C', str(repo), *args], capture_output=True)
        if result.returncode:
            raise ReleaseError(f'git {" ".join(args)} failed: {result.stderr.decode(errors="replace").strip()}')
        return result.stdout

    if branch_check:
        branch = SERVER_GROUP_BRANCH[channel]
        git('fetch', '--quiet', 'origin', branch)
        if subprocess.run(['git', '-C', str(repo), 'merge-base', '--is-ancestor', sha, f'origin/{branch}']).returncode:
            raise ReleaseError(f'{sha[:7]} is not on T3ServerGroup {branch}; {channel} releases take the list from {branch}.')
    raw = git('show', f'{sha}:{SERVER_GROUP}')
    server_group.load(raw)  # the same validation every host and Starter runs
    return raw


def runtime_source(name):
    """The checkout path a Python module of the base ships from, or None when the checkout has no source."""
    if not name.endswith(('.py', '.pyw')) or name.startswith(FROZEN):
        return None
    path = PurePosixPath(name)
    if path.parts[0] == 'lib' and len(path.parts) == 2 and name not in LIB_OWN_SOURCE:
        candidates = (path.name,)
    else:
        candidates = (name, f'{DIRECT_SOURCE}/{name}') if len(path.parts) == 1 else (name,)
    for candidate in candidates:
        source = ROOT / candidate
        if source.is_file() and source.resolve() == source:
            return candidate
    return None


def compose(base_top, base_client, channel, version, source_sha, base_sha, server_group, *, unreal_menu=None, local_host=None,
            retail_menu=None, dropped_from_base=0):
    """{Client Files path: bytes} for the release, and a report of where each file came from."""
    tag = release_tag(channel, version)
    files = {name: raw for name, raw in base_client.items() if include_base_client_file(name)}
    report = {'dropped': dropped_from_base + len(base_client) - len(files),
              'added': sum(name not in files for name in RELEASE_FILES)}
    replaced = set()
    for name in sorted(UPDATE_CHANNELS[DIRECT_CHANNEL][1]):
        if name in files:
            files[name] = source_payload(ROOT, name)
            replaced.add(name)
    for name, source in RELEASE_FILES.items():
        files[name] = source_payload(ROOT, source) if name in VEHICLE_FILES else (ROOT / source).read_bytes()
        replaced.add(name)
    # Every other Python module of the base: the checkout's revision, never the base's (#427).
    for name in sorted(set(files) - replaced):
        source = runtime_source(name)
        if source is not None:
            files[name] = (ROOT / source).read_bytes()
    contract = json.loads((ROOT / 'shared-contracts.json').read_bytes())
    try:
        files.update(map_runtime_payload(lambda name: (ROOT / name).read_bytes(), contract.get('map_runtime')))
    except ValueError as exc:
        raise ReleaseError(str(exc)) from exc
    group_raw, group_sha = server_group
    files[SERVER_GROUP] = group_raw
    if local_host is not None:
        if 'python/python.exe' not in files:
            raise ReleaseError('Local Play needs the console Python executable in the pinned Windows Starter base.')
        files.update(read_local_host(local_host, tag))
    menu_sha = menu_source = None
    if unreal_menu is not None:
        if channel != 'test':
            raise ReleaseError('The Unreal front end is enabled for Windows test releases only.')
        if isinstance(unreal_menu, MenuRelease):
            menu, menu_source = read_release_menu(unreal_menu)
            menu_sha = DEV_UNREAL_MENU_SHA256  # proven by the earlier release's provenance
        else:
            archive, menu_sha = unreal_menu
            menu = read_unreal_menu(archive, menu_sha)
        files.update(menu)
    retail_menu_sha = None
    if retail_menu is not None:  # stable and test releases both carry the in-game menu
        archive, retail_menu_sha = retail_menu
        try:
            files.update(read_retail_menu(archive, retail_menu_sha))
        except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
            raise ReleaseError(f'Invalid retail Phoenix menu package: {exc}') from exc
        for name in RETAIL_MENU_SOURCE:
            files[name] = (ROOT / name).read_bytes()
    if unreal_menu is not None or retail_menu is not None:
        files['phoenix_unreal_start.py'] = (ROOT / 'phoenix_unreal_start.py').read_bytes()
        files['phoenix_menu_panels.py'] = (ROOT / 'phoenix_menu_panels.py').read_bytes()
        files['native_resource_gate.py'] = (ROOT / 'native_resource_gate.py').read_bytes()
        files['owned_native_session.py'] = (ROOT / 'owned_native_session.py').read_bytes()
    for name, raw in files.items():
        if name.endswith(('.py', '.pyw')):
            compile(raw, name, 'exec')
    files[RELEASE_FILE] = release_file(channel, version)
    files['SOURCE-INFO.json'] = (json.dumps({'format': 2, 'release': tag, 'source_commits': {'frontend': source_sha},
                                             'server_group': {'repository': SERVER_GROUP_REPOSITORY, 'commit': group_sha},
                                             'base_archive_sha256': base_sha,
                                             **({'unreal_menu_archive_sha256': menu_sha} if menu_sha else {}),
                                             **({'unreal_menu_from_release': menu_source} if menu_source else {}),
                                             **({'retail_menu_archive_sha256': retail_menu_sha} if retail_menu_sha else {}),
                                             **({'local_play': {'backend_commit': local_host.backend_commit,
                                                                'bundle_sha256': local_host.sha256}}
                                                if local_host is not None else {}),
                                             'frozen_inputs': 'python/, runtime/ and licenses/ from the base'},
                                            indent=2) + '\n').encode()
    manifest = json.loads(base_client['package-manifest.json'])
    native = retail_maps_only(manifest)
    manifest.update(build_id=f'Phoenix-Rising-Starter-{tag}', release_id=tag, revision_id=tag,
                    source_commits={'frontend': source_sha}, release=json.loads(files[RELEASE_FILE]))
    files.pop('package-manifest.json')
    manifest['files'] = [{'path': name, 'bytes': len(raw), 'sha256': sha256(raw)} for name, raw in sorted(files.items())]
    files['package-manifest.json'] = (json.dumps(manifest, indent=2) + '\n').encode()
    report['unchanged_from_base'] = sum(base_client.get(name) == raw for name, raw in files.items())
    report['from_source_or_new'] = len(files) - report['unchanged_from_base']
    report['retail_maps'] = native
    return files, report


def compile_launcher(output, icon):
    """The launcher EXE with the Phoenix Rising icon, or None where no C# compiler is installed."""
    windows = Path(os.environ.get('WINDIR', r'C:\Windows'))
    compiler = windows / 'Microsoft.NET' / 'Framework64' / 'v4.0.30319' / 'csc.exe'
    if not compiler.is_file():
        return None
    with tempfile.TemporaryDirectory() as folder:
        icon_path = Path(folder) / 'phoenix.ico'
        icon_path.write_bytes(icon)
        target = Path(folder) / LAUNCHER
        result = subprocess.run([str(compiler), '/nologo', '/target:winexe', f'/win32icon:{icon_path}',
                                 f'/out:{target}', str(ROOT / 'branding' / 'ClanWarsLauncher.cs')],
                                capture_output=True, text=True)
        if result.returncode or not target.is_file():
            raise ReleaseError('The launcher did not compile: ' + (result.stdout + result.stderr).strip()[:500])
        return target.read_bytes()


def write_zip(path, members):
    with zipfile.ZipFile(path, 'x', zipfile.ZIP_DEFLATED, compresslevel=9, allowZip64=True) as bundle:
        for name in sorted(members):
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, members[name])


def build(base, base_sha, channel, version, source_sha, store, output, server_group, *, now=None, launcher=None,
          unreal_menu=None, local_host=None, retail_menu=None):
    """server_group: (list bytes, T3ServerGroup commit) from server_group_list.
    launcher: a function returning the icon launcher EXE (compile_launcher), or None to ship without it.
    An unsigned new EXE trips antivirus on players' PCs, so releases leave it out until it can be signed."""
    version_key(version)
    if channel not in CHANNELS or not store.startswith('https://'):
        raise ReleaseError('Give a release channel and the https content store address.')
    tag = release_tag(channel, version)
    output = Path(output)
    if output.exists():
        raise FileExistsError(f'Release output already exists: {output}')
    top, client, dropped = read_base(base, base_sha)
    files, report = compose(top, client, channel, version, source_sha, base_sha, server_group,
                            unreal_menu=unreal_menu, local_host=local_host, retail_menu=retail_menu,
                            dropped_from_base=dropped)
    # FIX(release-match-runtime-files) #660: every runtime file the match Lua loads is in the release.
    # Depends on: tools/match_runtime_files.required finding each load in lua/client.lua and the files it loads.
    absent = missing_runtime(files)
    if absent:
        raise ReleaseError('The release lacks match runtime files: ' + ', '.join(absent))
    output.mkdir(parents=True, exist_ok=False)
    tree = output / 'client'
    for name, raw in files.items():
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_bytes(raw)
    stamp = time.gmtime(time.time() if now is None else now)
    rows = [{'path': name, 'bytes': len(raw), 'sha256': sha256(raw)} for name, raw in sorted(files.items())]
    manifest = {'format': 1, 'kind': 'client', 'id': STORE_ID, 'version': version, 'source_sha': source_sha,
                'created': time.strftime('%Y-%m-%dT%H:%M:%SZ', stamp),
                'total_bytes': sum(row['bytes'] for row in rows), 'files': rows}
    manifest_raw = (json.dumps(manifest, indent=1) + '\n').encode()
    (output / 'client-manifest.json').write_bytes(manifest_raw)
    record = {'channel': INSTALL_CHANNEL, 'tag': tag, 'store': store.rstrip('/'),
              'manifest': f'clients/{STORE_ID}/{version}.json', 'manifestSha256': sha256(manifest_raw),
              'issued': int(time.time() if now is None else now)}
    (output / INSTALL_RECORD).write_bytes((json.dumps(record, sort_keys=True, separators=(',', ':')) + '\n').encode())
    members = {CLIENT + name: raw for name, raw in files.items()}
    members[RELEASE_OPENER] = (ROOT / 'branding' / RELEASE_OPENER).read_bytes()
    exe = launcher(output, files['branding/icons/phoenix_rising_client_v3.ico']) if launcher else None
    if exe is not None:
        members[LAUNCHER] = exe
    archive = output / ARCHIVE[channel]  # root: only the opener; everything else in Client Files/
    write_zip(archive, members)
    sums = ''.join(f'{file_sha256(output / name)}  {name}\n'
                   for name in (archive.name, INSTALL_RECORD, 'client-manifest.json'))
    # Bytes with \n endings: text mode on Windows writes \r\n, which Linux sha256sum -c can't read
    # (T3BackEndServer#216).
    (output / 'SHA256SUMS.txt').write_bytes(sums.encode('ascii'))
    report.update(tag=tag, files=len(files), bytes=manifest['total_bytes'], zip_bytes=archive.stat().st_size,
                  launcher=exe is not None)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--base-sha256', required=True)
    parser.add_argument('--channel', choices=CHANNELS, required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--source-sha', required=True, help='the client commit this tree was exported from')
    parser.add_argument('--store', required=True, help='the content store address (https)')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--server-group-repo', type=Path, required=True, help='a T3ServerGroup clone')
    parser.add_argument('--server-group-sha', required=True, help='the T3ServerGroup commit to take the list from')
    parser.add_argument('--launcher-exe', action='store_true',
                        help='also compile the icon launcher EXE (unsigned: antivirus may flag it)')
    parser.add_argument('--unreal-menu-archive', type=Path,
                        default=os.environ.get('PHOENIX_STARTER_UNREAL_ARCHIVE'),
                        help='approved Windows Unreal playtest ZIP for the test release')
    parser.add_argument('--unreal-menu-sha256', default=os.environ.get('PHOENIX_STARTER_UNREAL_SHA256'),
                        help='SHA-256 of that exact playtest ZIP')
    parser.add_argument('--unreal-menu-from-release', default=os.environ.get('PHOENIX_STARTER_UNREAL_FROM_RELEASE'),
                        help='reuse the unchanged cooked menu of this earlier test release (e.g. test-v2026.12.06.007); '
                             'its provenance must record the pinned menu archive')
    parser.add_argument('--retail-menu-archive', type=Path, default=os.environ.get('PHOENIX_STARTER_RETAIL_ARCHIVE'))
    parser.add_argument('--retail-menu-sha256', default=os.environ.get('PHOENIX_STARTER_RETAIL_SHA256'))
    parser.add_argument('--local-host-bundle', type=Path, help='Windows Local Play bundle built by the release publisher')
    parser.add_argument('--local-host-sha256', help='SHA-256 of that exact bundle')
    parser.add_argument('--local-host-source-sha', help='the backend commit used to build the bundle')
    args = parser.parse_args(argv)
    local_host = None
    local_inputs = (args.local_host_bundle, args.local_host_sha256, args.local_host_source_sha)
    if any(local_inputs):
        if not all(local_inputs):
            parser.error('Supply the Local Play bundle, SHA-256 and backend source commit together.')
        local_host = LocalHostBundle(args.local_host_bundle, args.local_host_sha256, args.local_host_source_sha)
    if bool(args.unreal_menu_archive) != bool(args.unreal_menu_sha256):
        parser.error('Supply both the Unreal playtest ZIP and its SHA-256.')
    if args.unreal_menu_archive and args.unreal_menu_from_release:
        parser.error('Give either the Unreal playtest ZIP or an earlier release to reuse the menu from, not both.')
    if (args.unreal_menu_archive or args.unreal_menu_from_release) and args.channel != 'test':
        parser.error('The Unreal playtest ZIP can only be included in a Windows test release.')
    if bool(args.retail_menu_archive) != bool(args.retail_menu_sha256):
        parser.error('Supply both the retail Phoenix menu ZIP and its SHA-256.')
    retail_menu = (args.retail_menu_archive, args.retail_menu_sha256.lower()) if args.retail_menu_archive else None
    if args.unreal_menu_from_release:
        unreal_menu = MenuRelease(args.unreal_menu_from_release)
    elif args.unreal_menu_archive:
        unreal_menu = (args.unreal_menu_archive, args.unreal_menu_sha256.lower())
    else:
        unreal_menu = None
    group = (server_group_list(args.server_group_repo, args.server_group_sha, args.channel), args.server_group_sha)
    with ExitStack() as scratch:
        # Every release, stable or test, ships the pinned in-game menu; without it the build stops.
        if retail_menu is None and unreal_menu is None:
            folder = scratch.enter_context(tempfile.TemporaryDirectory(prefix='phoenix-retail-menu-'))
            retail_menu = fetch_retail_menu(args.store, folder)
        report = build(args.base, args.base_sha256, args.channel, args.version, args.source_sha, args.store, args.output,
                       group, launcher=compile_launcher if args.launcher_exe else None, unreal_menu=unreal_menu,
                       local_host=local_host, retail_menu=retail_menu)
    print(json.dumps(report, indent=1))


if __name__ == '__main__':
    main()
