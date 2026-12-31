"""Per-Windows-user native community preferences, independent of ZIP/workspace.

No profile bytes belong in the client package. Native UserDir owns future config
and SaveGame writes. Only proven clean human community sessions may seed a new
profile; an existing profile always wins and is never reimported automatically.

Canonical baseline: Worldbuilding-20261102-r1/player_profile.py,
SHA256 a21985a96b4f58b05835fc3d9ca4f8365d6fa54a70fff64e31bc91e28c713b9a.
"""
from contextlib import contextmanager
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import uuid


class ProfileError(ValueError):
    pass


class ProfileBusy(ProfileError):
    pass


_RETAINED_LEASES = []
INI_LIMIT = 1024 * 1024
MIGRATE_FILES = ('GameUserSettings.ini', 'Input.ini', 'EnhancedInput.ini', 'Scalability.ini')
BOOTSTRAP_SECTION = '/Script/EngineSettings.GameMapsSettings'
CONFIG_DIRECTORY = 'Saved/Config/Windows'
RETAIL_INPUT_SECTION = '/Script/Valhalla.ValPlayerInput'
RETAIL_INPUT_KEYS = {'customactionkeymappings', 'savedsettingsconfig'}
RETAIL_PROMPT_FILE = 'retail-import-prompt.json'
FLAG_MARKER_SIZE_FILE = 'flag-marker-size.json'
LAST_GOOD_DIRECTORY = 'last-good'  # one verified copy per managed settings file (#427)
# The in-world flag marker size is saved as the real percent, a whole number from 25 to 100:
# {"sizePercent": 37} (#491). The slider snaps to the notches when dragged near one. Files from before held
# the slider's step (1-4); they are converted once on load.
FLAG_MARKER_MIN, FLAG_MARKER_MAX = 25, 100
FLAG_MARKER_NOTCHES = (25, 50, 75, 100)
FLAG_MARKER_SNAP = 3  # within this many percent of a notch, the slider takes the notch
DEFAULT_FLAG_MARKER_PERCENT = 100


def snap_flag_marker_percent(value):
    """The whole percent the slider settles on for ``value``: clamped to 25-100, and a notch when near one."""
    percent = min(FLAG_MARKER_MAX, max(FLAG_MARKER_MIN, int(round(float(value)))))
    notch = min(FLAG_MARKER_NOTCHES, key=lambda mark: abs(mark - percent))
    return notch if abs(notch - percent) <= FLAG_MARKER_SNAP else percent


def _flag_marker_percent_ok(value):
    return type(value) is int and FLAG_MARKER_MIN <= value <= FLAG_MARKER_MAX

# The signed builder embeds the remaining Starter skin artwork here.
STARTER_SKIN_ART = {}
RETAIL_GAME_SECTIONS = ('/Script/Valhalla.ValGameUserSettings', 'ScalabilityGroups')


WEAPON_LOADOUT_FILE = 'weapon-loadout.json'
WEAPON_SKINS = {
    'Annaberries': 'Annaberries',
    'Annaberries Deep Purple': 'Annaberries_Deep_Purple',
    'Blood Eagle': 'Blood_Eagle',
    'Glem - Red Vanguard': 'Glem_Red_Vanguard',
    'Moo Cow': 'Moo_Cow',
    'Moo Cow Full Wrap': 'Moo_Cow_Full_Wrap',
    'PandaMonium': 'PandaMonium',
    'PandaMonium - Gilded Fang': 'PandaMonium_Gilded_Fang',
    'PandaMonium - Gilded Fang - Night Finish': 'PandaMonium_Gilded_Fang_Night_Finish',
    'PandaMonium Wild': 'PandaMonium_Wild',
}
CHAMPION_WEAPON_SKINS = {
    'EmeraldDisc': ('Light Spinfusor', 'Emerald Disc', 527, 1, 1),
    'SlalomGold': ('Thumper', 'Slalom Gold', 529, 1, 446),
    'OrbitalStrike': ('Mortar Launcher', 'Orbital Strike', 531, 2, 9),
}
# Known Windows cooks from the December Thumper set. Do not trust a player's own skin.json.
THUMPER_WEAPON_SKINS = {
    'custom:donald_thumper': ('Thumper', 'Donald Thumper', 529, 1, 446),
    'custom:afterburn': ('Thumper', 'Thumper Dev Special - Afterburn', 529, 1, 446),
}
THUMPER_WEAPON_PACK = 'CustomWeaponSkins'
THUMPER_SHA256 = {
    'donald_thumper': 'dcc0b529cdbe5ae5743b55eec4dc9e6f357b477a1398963d9b28ba37ad9115af',
    'afterburn': '2380d1de31d27c0958ad41897e526406105206bf039ec25376441be736870b12',
}
WEAPON_SKIN_ITEMS = {
    **dict.fromkeys(THUMPER_WEAPON_SKINS, 446),
    **dict.fromkeys(WEAPON_SKINS.values(), 1),
    **{skin: record[4] for skin, record in CHAMPION_WEAPON_SKINS.items()},
}
# Only a verified Windows cook can be loaded into the game content namespace.
CHAMPION_WEAPON_PACK_SHA256 = {
    '10e055645ff3623d1ed5e90976a50a5ca1983bb78f2bab89bd3d19f28f5d345e',
}
CHAMPION_WEAPON_PACK = 'ChampionWeaponSkins'
WEAPON_SKIN_PACK_SHA256 = {
    164: {'61e3ad027338c1ebc46df3bf40b7286e09eff9d0e364d4707a583c22ba642023'},
    204: {
        '8a1762e9a09f48985fd7507f1a8c77da99c7e79900a5f13776c59e2fecef3582',
        '16ccef1f258f7aa4d26e3c70c5fe24d8cfeec235c40ae6fc6e2e66056200bb5d',
    },
}


def validated_weapon_loadout(value):
    """Validate the starting inventory and the independent per-weapon finishes."""
    if (not isinstance(value, dict)
            or set(value) not in ({'loadout', 'slots'}, {'loadout', 'slots', 'skin'},
                                  {'loadout', 'slots', 'skins'}, {'skins'})):
        raise ValueError('Invalid weapon loadout.')
    choice = {}
    if 'loadout' in value:
        loadout, slots = value['loadout'], value['slots']
        if (type(loadout) is not int or not 1 <= loadout < 2**31
                or not isinstance(slots, dict) or not slots or set(slots) - {'1', '2', '3'}
                or any(type(item) is not int or not 1 <= item < 2**31 for item in slots.values())):
            raise ValueError('Invalid weapon loadout.')
        choice.update(loadout=loadout, slots=dict(slots))
    if 'skins' in value:
        skins = value['skins']
        if (not isinstance(skins, dict) or not skins or len(skins) > len(set(WEAPON_SKIN_ITEMS.values()))
                or any(not isinstance(skin, str) or skin not in WEAPON_SKIN_ITEMS
                       or item != str(WEAPON_SKIN_ITEMS[skin]) for item, skin in skins.items())):
            raise ValueError('Invalid weapon skins.')
        choice['skins'] = dict(skins)
    if 'skin' in value:
        skin = value['skin']
        if not isinstance(skin, str):
            raise ValueError('Invalid weapon skin.')
        champion = CHAMPION_WEAPON_SKINS.get(skin) or THUMPER_WEAPON_SKINS.get(skin)
        required = champion[2:] if champion else (527, 1, 1)
        required_loadout, required_slot, required_item = required
        if ((champion is None and skin not in WEAPON_SKINS.values()) or
                loadout != required_loadout or slots.get(str(required_slot)) != required_item):
            required_weapon = champion[0] if champion else 'Light Spinfusor'
            raise ValueError(f'A custom skin requires the {required_weapon} in the starting loadout.')
        choice['skin'] = skin
    return choice


def weapon_skin_choices(choice):
    """Read new profiles and profiles saved by single-finish releases."""
    if 'skin' in choice:
        skin = choice['skin']
        return {str(WEAPON_SKIN_ITEMS[skin]): skin}
    return dict(choice.get('skins', {}))


def with_weapon_skins(choice, skins):
    """Keep the legacy representation for a previous Starter's single finish."""
    result = {key: choice[key] for key in ('loadout', 'slots') if key in choice}
    if 'skin' in choice and skins == weapon_skin_choices(choice):
        result['skin'] = choice['skin']
    elif skins:
        result['skins'] = skins
    return result


def shared_light_finish(choice):
    skin = weapon_skin_choices(choice).get('1')
    return skin if skin in WEAPON_SKINS.values() else None


def weapon_finish_snapshot(response, match_id, timestamp):
    """Keep the engine's local snapshot limited to the owned match and known finishes."""
    if (not isinstance(response, dict) or response.get('matchId') != match_id
            or not isinstance(response.get('finishes'), dict) or len(response['finishes']) > 64):
        raise ValueError('Invalid match weapon finishes.')
    lines = [str(timestamp)]
    allowed = WEAPON_SKINS.values()
    for ident, finish in response['finishes'].items():
        if (not isinstance(ident, str) or re.fullmatch(r'(?:0|[1-9][0-9]{0,9})', ident) is None
                or int(ident) >= 2**31 or not isinstance(finish, str) or finish not in allowed):
            raise ValueError('Invalid player weapon finish.')
        lines.append(f'{ident} {finish}')
    return ('\n'.join((*lines, 'end')) + '\n').encode('ascii')


def load_weapon_loadout(path):
    if path is None:
        return {}
    try:
        with Path(path).open('rb') as stream:
            raw = stream.read(1025)
        if len(raw) > 1024:
            return {}
        return validated_weapon_loadout(json.loads(raw))
    except (OSError, ValueError, RecursionError):
        return {}



def weapon_library_directories(state, default):
    directories = []
    if state is not None:
        try:
            with (state / 'weapon-library.json').open('rb') as stream:
                raw = stream.read(4097)
            data = json.loads(raw) if len(raw) <= 4096 else None
            saved = data.get('directory') if isinstance(data, dict) else None
            if isinstance(saved, str) and Path(saved).is_absolute():
                directories.append(Path(saved))
        except (OSError, ValueError, RecursionError):
            pass
        directories.append(state / 'weapon-library')
        try:
            from official_skins import official_library
            installed = official_library(state, default.parent if default else None)
            if installed is not None:
                directories.append(installed)
        except (ImportError, ValueError, OSError):
            pass  # Older Starter bundles can still use a local library.
        if (state / 'Custom Skins' / 'Weapons').is_dir():
            directories.append(state / 'Custom Skins')
    if default is not None:
        directories.append(default)
        from release_installs import InstallError, base_folder, is_release_copy
        try:
            if is_release_copy(default.parent):
                directories.append(base_folder(default.parent) / default.name)
        except (InstallError, OSError):
            # A missing base install cannot prevent opening the picker or starting a match.
            pass
    return list(dict.fromkeys(directories))


def _weapon_skin_present(skins, skin):
    return ((skins / skin / 'MI_Body.uasset').is_file()
            and (skins / skin / 'MI_Chamber.uasset').is_file())


def has_weapon_skin(directory, skin):
    if directory is None:
        return False
    if skin in THUMPER_WEAPON_SKINS:
        try:
            _verify_thumper(directory, skin)
            return True
        except (OSError, ValueError, RuntimeError):
            return False
    if skin in CHAMPION_WEAPON_SKINS:
        return bool(available_champion_weapon_skins(directory))
    return skin in WEAPON_SKINS.values() and _weapon_skin_present(directory / 'skins', skin)


def available_weapon_skins(skins):
    return {skin for skin in WEAPON_SKINS.values() if _weapon_skin_present(skins, skin)}


def _verify_champion_weapon_pack(source, destination=None):
    source = source.absolute()
    if source.resolve(strict=True) != source:
        raise ValueError('Champion skin pack is a link.')
    folders = set()
    entries = []
    total = 0
    for folder in source.iterdir():
        if (folder.name not in CHAMPION_WEAPON_SKINS or folder.resolve(strict=True) != folder
                or not folder.is_dir()):
            raise ValueError('Unexpected champion skin pack folder.')
        folders.add(folder.name)
        if not (folder / 'SK_Champion.uasset').is_file():
            raise ValueError('Champion weapon mesh is missing.')
        for file in folder.iterdir():
            if (len(entries) >= 256 or file.resolve(strict=True) != file or not file.is_file()
                    or re.fullmatch(r'[A-Za-z0-9_]+\.(uasset|uexp|ubulk)', file.name) is None):
                raise ValueError('Unexpected champion skin pack file.')
            with file.open('rb') as stream:
                data = stream.read(32 * 1024 * 1024 + 1)
            total += len(data)
            if len(data) > 32 * 1024 * 1024 or total > 150 * 1024 * 1024:
                raise ValueError('Champion skin pack exceeds its size limit.')
            relative = file.relative_to(source)
            entries.append([relative.as_posix(), hashlib.sha256(data).hexdigest()])
            if destination is not None:
                target = destination / relative
                target.parent.mkdir(exist_ok=True)
                target.write_bytes(data)
    digest = hashlib.sha256(json.dumps(sorted(entries), separators=(',', ':')).encode()).hexdigest()
    if folders != CHAMPION_WEAPON_SKINS.keys() or digest not in CHAMPION_WEAPON_PACK_SHA256:
        raise ValueError('Champion skin pack does not match a verified Windows cook.')


def available_champion_weapon_skins(directory):
    if directory is None:
        return {}
    try:
        _verify_champion_weapon_pack(directory / CHAMPION_WEAPON_PACK)
    except (OSError, ValueError, RuntimeError):
        return {}
    return CHAMPION_WEAPON_SKINS



def _verify_thumper(directory, skin, destination=None):
    # The signed library has one flat directory per skin. Also recognize the two original
    # development cooks locally. Only the exact pinned bytes can enter a game.
    if skin not in THUMPER_WEAPON_SKINS:
        raise ValueError('Unknown Thumper finish.')
    slug = skin.removeprefix('custom:')
    source = _child(directory, f'{THUMPER_WEAPON_PACK}/{slug}')
    if not source.is_dir():
        source = _child(directory, f'Weapons/{slug}/Cooked')
    if source.resolve(strict=True) != source.absolute():
        raise ValueError('Invalid Thumper cook path.')
    entries = []
    total = 0
    if destination is not None:
        (destination / slug).mkdir()
    for path in source.iterdir():
        if (len(entries) >= 20 or not path.is_file() or path.resolve(strict=True) != path.absolute()
                or not re.fullmatch(r'[A-Za-z0-9_]+\.(uasset|uexp|ubulk)', path.name)):
            raise ValueError('Unexpected Thumper file.')
        data = _read(path, 16 * 1024**2)
        total += len(data)
        if total > 64 * 1024**2:
            raise ValueError('Thumper skin exceeds size limit.')
        entries.append([path.name, hashlib.sha256(data).hexdigest()])
        if destination is not None:
            (destination / slug / path.name).write_bytes(data)
    digest = hashlib.sha256(json.dumps(sorted(entries), separators=(',', ':')).encode()).hexdigest()
    if digest != THUMPER_SHA256[slug]:
        raise ValueError('Unverified Thumper cook.')


def available_thumper_weapon_skins(directory):
    return {key: record for key, record in THUMPER_WEAPON_SKINS.items() if has_weapon_skin(directory, key)}


def _copy_weapon_skin_pack(source, destination):
    # Hash the exact bytes we stage. The signed source pins the entire cook inventory.
    source = source.resolve(strict=True)
    folders = set(WEAPON_SKINS.values())
    entries = []
    total = 0
    present = sorted(name for name in folders if (source / name).is_dir())
    for directory in ('', *present):
        folder = source / directory
        if folder.resolve(strict=True) != folder:
            raise ValueError('Weapon skin folder is a link.')
        for file in folder.iterdir():
            if not directory and file.name in present:
                continue
            if (len(entries) >= max(WEAPON_SKIN_PACK_SHA256) or not file.is_file() or file.resolve(strict=True) != file
                    or re.fullmatch(r'[A-Za-z0-9_]+\.(uasset|uexp|ubulk)', file.name) is None):
                raise ValueError('Unexpected weapon skin pack member.')
            with file.open('rb') as stream:
                data = stream.read(16 * 1024 * 1024 + 1)
            total += len(data)
            if len(data) > 16 * 1024 * 1024 or total > 150 * 1024 * 1024:
                raise ValueError('Weapon skin pack exceeds its size limit.')
            target = destination / directory / file.name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(data)
            entries.append([file.relative_to(source).as_posix(), hashlib.sha256(data).hexdigest()])
    digest = hashlib.sha256(json.dumps(sorted(entries), separators=(',', ':')).encode()).hexdigest()
    if digest not in WEAPON_SKIN_PACK_SHA256.get(len(entries), ()):
        raise ValueError('Weapon skin pack does not match the verified Windows cook.')


@contextmanager
def staged_weapon_skin(library, game, skin=None):
    content = game / 'Topaz/Content'
    if content.resolve(strict=True) != content:
        raise ValueError('Weapon skins require an owned game content directory.')
    parent = content / 'Community'
    parent_existed = parent.exists()
    parent.mkdir(exist_ok=True)
    if parent.resolve(strict=True) != parent:
        raise ValueError('Weapon skin namespace is a link.')
    is_champion = skin in CHAMPION_WEAPON_SKINS
    is_thumper = skin in THUMPER_WEAPON_SKINS
    target = parent / (THUMPER_WEAPON_PACK if is_thumper else
                       CHAMPION_WEAPON_PACK if is_champion else 'WeaponSkinsLocal')
    try:
        if os.path.lexists(target):
            raise ValueError('Weapon skin namespace is already occupied.')
        with TemporaryDirectory(prefix='.starter-skins-', dir=parent) as temporary:
            candidate = Path(temporary) / target.name
            candidate.mkdir()
            if is_thumper:
                _verify_thumper(Path(library), skin, candidate)
            elif is_champion:
                _verify_champion_weapon_pack(Path(library) / CHAMPION_WEAPON_PACK, candidate)
            else:
                _copy_weapon_skin_pack(Path(library) / 'skins', candidate)
            candidate.rename(target)
            try:
                yield target
            finally:
                target.rename(candidate)
    finally:
        if not parent_existed:
            try:
                parent.rmdir()
            except OSError:
                pass


def user_profile_root():
    """Use the OS known folder, without packaged-Python LOCALAPPDATA redirection."""
    if os.name != 'nt':
        return Path.home()/'.local/share/Tribes3CommunityStarter/player-settings'
    class GUID(ctypes.Structure):
        _fields_ = [('Data1', ctypes.c_uint32), ('Data2', ctypes.c_uint16),
                    ('Data3', ctypes.c_uint16), ('Data4', ctypes.c_ubyte * 8)]
    # FOLDERID_LocalAppData; KF_FLAG_NO_PACKAGE_REDIRECTION.
    folder = GUID(0xf1b32785, 0x6fba, 0x4fcf,
                  (ctypes.c_ubyte * 8)(0x9d, 0x55, 0x7b, 0x8e, 0x7f, 0x15, 0x70, 0x91))
    shell = ctypes.WinDLL('shell32', use_last_error=True)
    shell.SHGetKnownFolderPath.argtypes = (ctypes.POINTER(GUID), ctypes.c_uint32,
                                         ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p))
    shell.SHGetKnownFolderPath.restype = ctypes.c_long
    value = ctypes.c_wchar_p()
    # Wine's shell32 rejects the Windows AppContainer redirection flag.
    flags = 0 if hasattr(ctypes.WinDLL('ntdll'), 'wine_get_version') else 0x10000
    try:
        result = shell.SHGetKnownFolderPath(ctypes.byref(folder), flags, None, ctypes.byref(value))
        if result != 0:
            raise ProfileError('Windows could not locate durable player settings: ' + hex(result & 0xffffffff))
        return Path(value.value)/'Tribes3CommunityStarter/player-settings'
    finally:
        if value:
            free = ctypes.WinDLL('ole32').CoTaskMemFree
            free.argtypes = (ctypes.c_void_p,)
            free.restype = None
            free(ctypes.cast(value, ctypes.c_void_p))


def _identity(path):
    st = path.stat()
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _plain(path):
    if path.is_symlink() or path.is_junction():
        raise ProfileError('Linked player-profile input is not supported: ' + str(path))


def _child(root, relative):
    """Do not let a linked Saved/Config parent redirect profile writes."""
    root = Path(root)
    _plain(root)
    current = root
    for part in Path(relative).parts:
        if part in ('.', '..') or ':' in part:
            raise ProfileError('Unsafe player-profile path.')
        current = current/part
        if os.path.lexists(current): _plain(current)
    if root.resolve() not in current.resolve().parents:
        raise ProfileError('Player-profile path escaped its owner.')
    return current


def _read(path, limit):
    _plain(path)
    before = _identity(path)
    with path.open('rb') as stream:
        raw = stream.read(limit+1)
    if len(raw) > limit or _identity(path) != before:
        raise ProfileError('Player-profile input changed or exceeded its bound: ' + str(path))
    return raw


def _ini(raw):
    encoding = 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
    try:
        text = raw.decode(encoding)
    except UnicodeError as exc:
        raise ProfileError('Player settings have unknown text encoding.') from exc
    if '\0' in text:
        raise ProfileError('Player settings contain unexpected NUL text.')
    section = None
    rows = []
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        match = re.fullmatch(r'\[([^\]\r\n]+)\]\s*(?:;.*)?', stripped)
        if match:
            section = match[1]
            rows.append((line, section, None))
        elif not stripped or stripped.startswith((';', '#')):
            rows.append((line, section, None))
        elif '=' in line and section is not None:
            key = line.split('=', 1)[0].strip()
            if not key:
                raise ProfileError('Player settings contain an empty INI key.')
            rows.append((line, section, key))
        else:
            raise ProfileError('Player settings INI structure is unknown; original bytes retained.')
    return text, rows


def _encode_ini(text, original):
    if original.startswith(b'\xff\xfe'):
        return b'\xff\xfe' + text.encode('utf-16-le')
    if original.startswith(b'\xfe\xff'):
        return b'\xfe\xff' + text.encode('utf-16-be')
    if original.startswith(b'\xef\xbb\xbf'):
        return b'\xef\xbb\xbf' + text.encode('utf-8')
    return text.encode('utf-8')


def _sync_directory(directory):
    """POSIX publishes a rename only once its directory is synced; NTFS journals it with the file."""
    if os.name == 'nt':
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_durable(stream, raw):
    """A crash after a rename but before the data reaches the disk leaves a zero-filled file (#427)."""
    stream.write(raw)
    stream.flush()
    os.fsync(stream.fileno())


def _backup(path, root, raw):
    directory = root/'backups'
    directory.mkdir(exist_ok=True)
    _plain(directory)
    target = directory/(path.name+'.'+hashlib.sha256(raw).hexdigest()+'.bak')
    try:
        with target.open('xb') as stream:
            _write_durable(stream, raw)
    except FileExistsError:
        if _read(target, INI_LIMIT) != raw:
            raise ProfileError('Existing profile backup differs; retained: ' + str(target))
    return target


def _atomic(path, raw):
    """Write a temporary, flush and fsync it, then replace: a crash leaves the old file or the new one."""
    temp = path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temp.open('xb') as stream:
            _write_durable(stream, raw)
    except BaseException:
        temp.unlink(missing_ok=True)  # The old file was never touched.
        raise
    try:
        os.replace(temp, path)
    except BaseException:
        # Keep the exactly named owned temporary if publication failed.
        raise ProfileError('Player-settings update could not be published; retained: '+str(temp))
    _sync_directory(path.parent)


def _damage(raw):
    """Why an owned INI cannot be parsed, or None when it can."""
    try:
        _ini(raw)
    except ProfileError as exc:
        return str(exc)
    return None


def _managed_damage(raw):
    """A managed settings file that exists but is empty, zero-filled or unparsable (#427)."""
    if not raw.strip():
        return 'The file is empty.'
    return _damage(raw)


# Unreal writes one line break when a game INI has no overrides (#434).
# The Starter's Engine.ini still needs its bootstrap keys.
_GAME_DEFAULTS = (b'\r\n', b'\n')


def _game_ini_damage(raw):
    return None if raw in _GAME_DEFAULTS else _managed_damage(raw)


def _game_ini_good(raw):
    return _game_ini_damage(raw) is None


def _ini_good(raw):
    return _managed_damage(raw) is None


def _json_good(raw):
    from community_transport import validated_projectile_settings
    try:
        validated_projectile_settings(json.loads(raw))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return False
    return True


def _last_good(root, name):
    return _child(root, f'{LAST_GOOD_DIRECTORY}/{name}')


def _remember_good(root, name, raw, good):
    """Keep ONE verified copy per settings file, replaced atomically only after a clean parse (#427)."""
    if not raw or not good(raw):
        return
    path = _last_good(root, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    _plain(path.parent)
    try:
        if _read(path, INI_LIMIT) == raw:
            return
    except (OSError, ProfileError):
        pass  # A missing or unreadable copy is replaced below.
    _atomic(path, raw)


def _good_copy(root, name, good):
    try:
        raw = _read(_last_good(root, name), INI_LIMIT)
    except (OSError, ProfileError):
        return None
    return raw if raw and good(raw) else None


def _recover(path, root, raw, reason, good, fallback):
    """Return the last good copy of an unreadable file, or None for the caller's fallback.

    One quarantine copy per file (backups/<name>.damaged, overwritten) keeps the bad bytes for diagnosis;
    nothing accumulates across starts."""
    directory = root/'backups'
    directory.mkdir(parents=True, exist_ok=True)
    _plain(directory)
    quarantine = directory/(path.name+'.damaged')
    _atomic(quarantine, raw)
    restored = _good_copy(root, path.name, good)
    action = 'Restored the last good copy.' if restored is not None else fallback
    print(f'Player settings repair: {path.name} was unreadable ({reason.rstrip(".")}). {action} '
          f'The damaged bytes are kept at {quarantine}.', flush=True)
    return restored


# FIX(hud-minimap-center) #592
# Depends on: the menu and match worker sharing the same private player profile.
def minimap_center_path():
    return _child(user_profile_root(), 'minimap-center.txt')


def load_minimap_center():
    try:
        return 'playfield' if _read(minimap_center_path(), 16) == b'playfield' else 'player'
    except (OSError, ValueError):
        return 'player'


def save_minimap_center(mode):
    if mode not in ('player', 'playfield'):
        raise ProfileError('Choose a minimap center.')
    path = minimap_center_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic(path, mode.encode('ascii'))


def flag_marker_size_path():
    """The saved marker size file; the game rereads it during a match (#491)."""
    return _child(user_profile_root(), FLAG_MARKER_SIZE_FILE)


def load_flag_marker_percent():
    """The local player's flag marker size in percent: a whole number from 25 to 100.

    A file from before #491 held the slider's step (1-4); it is converted to the percent once and written
    back, so the game's live reread and every later start read the same value."""
    try:
        value = json.loads(_read(_child(user_profile_root(), FLAG_MARKER_SIZE_FILE), 64))
    except (OSError, ValueError):
        return DEFAULT_FLAG_MARKER_PERCENT
    if isinstance(value, dict) and _flag_marker_percent_ok(value.get('sizePercent')):
        return value['sizePercent']
    if type(value) is int and 1 <= value <= 4:  # the old step
        percent = value * 25
        try:
            save_flag_marker_percent(percent)
        except (OSError, ProfileError):
            pass  # read as the percent this time; the next load tries the conversion again
        return percent
    return DEFAULT_FLAG_MARKER_PERCENT


def save_flag_marker_percent(percent):
    if not _flag_marker_percent_ok(percent):
        raise ProfileError('Choose a flag marker size from 25% to 100%.')
    profile = user_profile_root()
    path = _child(profile, FLAG_MARKER_SIZE_FILE)
    profile.mkdir(parents=True, exist_ok=True)
    _atomic(path, json.dumps({'sizePercent': percent}).encode('ascii'))


# FIX(vehicle-key-setting) T3FrontEndClient#859
# Depends on: client_entry writing the saved key into lua/client.lua's 'local vehicleKey=nil' line, which the vehicle
# runtime reads as env.vehicle_key, and the Linux handoff passing the same key as --vehicle-key.
# The key for getting in and out of a vehicle, saved as an Unreal key name: {"key": "G"}. Keys the vehicle drive uses
# itself and F5-F7 (they pick a vehicle) cannot be chosen.
VEHICLE_KEY_FILE = 'vehicle-key.json'
DEFAULT_VEHICLE_KEY = 'G'
VEHICLE_DRIVE_KEYS = frozenset(('W', 'A', 'S', 'D', 'SpaceBar', 'LeftControl', 'RightControl', 'LeftShift', 'Left',
                                'Right', 'LeftMouseButton', 'RightMouseButton', 'Escape', 'Enter'))
VEHICLE_KEYS = tuple(key for key in (
    *(chr(code) for code in range(ord('A'), ord('Z') + 1)),
    'Zero', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine',
    *(f'F{number}' for number in range(1, 13) if number not in (5, 6, 7)),
    'Home', 'End', 'Insert', 'Delete', 'PageUp', 'PageDown', 'BackSpace', 'Tab', 'CapsLock', 'LeftAlt', 'RightAlt',
    'MiddleMouseButton', 'ThumbMouseButton', 'ThumbMouseButton2') if key not in VEHICLE_DRIVE_KEYS)


# FIX(direct-network-budget) #802
# Depends on: only explicit choices in the local profile reaching the authenticated Direct grant.
NETWORK_BUDGETS = {0: 'Automatic (host default)', 750000: '750 KB/s', 500000: '500 KB/s'}


def load_network_budget():
    try:
        rate = json.loads(_read(_child(user_profile_root(), 'connection-rate.json'), 64))
    except (OSError, ValueError, ProfileError):
        return 0
    return rate if type(rate) is int and rate in NETWORK_BUDGETS else 0


def save_network_budget(rate):
    if type(rate) is not int or rate not in NETWORK_BUDGETS:
        raise ProfileError('Choose a connection speed from the list.')
    root = user_profile_root()
    root.mkdir(parents=True, exist_ok=True)
    _atomic(_child(root, 'connection-rate.json'), str(rate).encode('ascii'))


# FIX(vehicle-seat-keys) T3BackEndServer#1463
# Depends on: the same VEHICLE_KEYS allowlist for Settings, worker requests and the join arguments.
DEFAULT_SEAT_KEYS = ('F1', 'F2')
SEAT_KEYS_FILE = 'vehicle-seat-keys.json'


def valid_vehicle_seat_keys(value):
    return (isinstance(value, (list, tuple)) and len(value) == 2 and value[0] != value[1]
            and all(key in VEHICLE_KEYS for key in value))


def _seat_key_root(proton_storage=None):
    # The classic Linux launcher and its Proton menu share this private folder.
    # Keep Windows on its existing known folder and leave the game profile alone.
    shared = proton_storage or os.environ.get('PHOENIX_STARTER_PROFILE')
    if shared and Path(shared).is_absolute():
        return Path(shared)
    return user_profile_root()


def load_vehicle_seat_keys(proton_storage=None):
    """Driver first, then passenger. Older profiles use the original defaults."""
    try:
        value = json.loads(_read(_child(_seat_key_root(proton_storage), SEAT_KEYS_FILE), 128))
    except (OSError, ValueError, ProfileError):
        return DEFAULT_SEAT_KEYS
    return tuple(value) if valid_vehicle_seat_keys(value) else DEFAULT_SEAT_KEYS


def save_vehicle_seat_keys(driver, passenger, *, proton_storage=None):
    pair = driver, passenger
    if not valid_vehicle_seat_keys(pair):
        raise ProfileError('Choose a different key for each seat.')
    root = _seat_key_root(proton_storage)
    root.mkdir(parents=True, exist_ok=True)
    _atomic(_child(root, SEAT_KEYS_FILE), json.dumps(pair).encode('ascii'))


def vehicle_key_path():
    return _child(user_profile_root(), VEHICLE_KEY_FILE)


def load_vehicle_key():
    """The local player's vehicle key; a missing, unreadable or unknown file gives the default, G."""
    try:
        value = json.loads(_read(vehicle_key_path(), 64))
    except (OSError, ValueError):
        return DEFAULT_VEHICLE_KEY
    key = value.get('key') if isinstance(value, dict) else None
    return key if key in VEHICLE_KEYS else DEFAULT_VEHICLE_KEY


def save_vehicle_key(key):
    if key not in VEHICLE_KEYS:
        raise ProfileError('Choose a vehicle key from the list.')
    profile = user_profile_root()
    path = _child(profile, VEHICLE_KEY_FILE)
    profile.mkdir(parents=True, exist_ok=True)
    _atomic(path, json.dumps({'key': key}).encode('ascii'))


def _mapping_action_and_key(value):
    """(action, key) from one mapping value: '(Ski,LeftShift)' or '(ActionName="Ski",Key=LeftShift,...)'."""
    value = value.strip()
    if not (value.startswith('(') and value.endswith(')')):
        return None
    parts = [part.strip() for part in value[1:-1].split(',')]
    named = dict(part.split('=', 1) for part in parts if '=' in part)
    if named:
        named = {name.strip().lower(): text.strip().strip('"') for name, text in named.items()}
        action = named.get('actionname') or named.get('axisname') or named.get('action') or named.get('name')
        key = named.get('key')
    elif len(parts) >= 2:
        action, key = parts[0].strip('"'), parts[1].strip('"')
    else:
        return None
    return (action, key) if action and key else None


# FIX(vehicle-key-setting) #859
# Depends on: the Windows game profile, or the one community profile in the Proton handoff prefix.
def _vehicle_input_root(proton_storage):
    users = _child(proton_storage, 'compatdata/pfx/drive_c/users')
    profiles = []
    for user in users.iterdir():
        if user.is_symlink() or user.is_junction() or not user.is_dir():
            continue
        root = _child(user, 'AppData/Local/Tribes3CommunityStarter/player-settings')
        if root.is_dir():
            profiles.append(root)
            if len(profiles) > 1:
                break
    if len(profiles) != 1:
        raise ProfileError('Choose one community profile.')
    return profiles[0]


def vehicle_key_clash(key, profile=None, *, proton_storage=None):
    """Read saved input arrays without changing any bindings. Packaged defaults may be absent."""
    try:
        if proton_storage is not None:
            root = _vehicle_input_root(proton_storage)
        else:
            root = user_profile_root() if profile is None else Path(profile)
        return _vehicle_mappings(key, _child(root, 'profile'))[0]
    except (OSError, ValueError):
        return []


def vehicle_binding_hints(key, profile):
    """Overlay the selected key's local remaps on the game's reflected input settings."""
    actions, changed = _vehicle_mappings(key, profile)
    # Pass no binding list, values or arbitrary profile strings into the match script.
    names = sorted(name for name in changed if re.fullmatch(r'[a-z0-9_ .-]{1,80}', name))
    return {'shared': bool(actions), 'remapped': {name: True for name in names[:512]}}


def _vehicle_mappings(key, profile):
    _, rows = _ini(_read(_child(profile, f'{CONFIG_DIRECTORY}/Input.ini'), INI_LIMIT))
    # FIX(vehicle-key-setting) #859
    # Depends on: Unreal's per-array clear and remove directives. A removal names the whole
    # record, including modifiers, so it cannot remove another shortcut with the same key.
    custom = 'customactionkeymappings'
    mappings = {custom: {}, 'actionmappings': {}, 'axismappings': {}}
    for line, section, name in rows:
        if not name:
            continue
        kind = name[1:] if name[0] in '+.-!' else name
        kind = kind.lower()
        if kind not in mappings:
            continue
        owner = RETAIL_INPUT_SECTION if kind == custom else '/Script/Engine.InputSettings'
        if (section or '').lower() != owner.lower():
            continue
        values = mappings[kind]
        value = line.split('=', 1)[1].strip()
        if name.startswith('!'):
            values.clear()
        elif name.startswith('-'):
            values.pop(value, None)
        else:
            binding = _mapping_action_and_key(value)
            if binding:
                values[value] = binding

    # Keep every alternate key for an action. A custom action replaces the engine
    # entries for that name only, leaving unrelated actions and axes visible.
    changed = {action.casefold() for action, _ in mappings[custom].values()}
    actions = {}
    for kind, values in mappings.items():
        for action, bound in values.values():
            if kind == 'actionmappings' and action.casefold() in changed:
                continue
            if bound.casefold() == str(key).casefold():
                actions.setdefault(action.casefold(), action)
    return list(actions.values()), changed


def load_projectile_settings():
    from community_transport import validated_projectile_settings
    path = _child(user_profile_root(), 'projectile-inheritance.json')
    try:
        with path.open('rb') as stream:
            raw = stream.read(4097)
    except FileNotFoundError:
        return {}
    if len(raw) > 4096:
        raise ProfileError('Saved projectile settings exceeded their size limit.')
    root = user_profile_root()
    try:
        settings = validated_projectile_settings(json.loads(raw))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        # An empty or zero-filled file must not block every match join (#427). This read holds no lock, so
        # it never rewrites the file: the next saved change replaces it under the projectile lock.
        restored = _recover(path, root, raw, str(exc) or 'invalid JSON', _json_good,
                            'Projectile inheritance uses the server defaults until you save it again.')
        return {} if restored is None else validated_projectile_settings(json.loads(restored))
    _remember_good(root, path.name, raw, _json_good)
    return settings


def update_projectile_settings(weapon, axes):
    from community_transport import PROJECTILE_INHERITANCE_CLASSES, validated_projectile_settings

    if weapon not in PROJECTILE_INHERITANCE_CLASSES:
        raise ValueError('Unknown weapon in projectile inheritance settings.')
    profile = user_profile_root()
    handle = _acquire_profile_lock(profile, projectile=True)
    try:
        settings = load_projectile_settings()
        if axes is None:
            settings.pop(weapon, None)
        else:
            settings[weapon] = axes
        settings = validated_projectile_settings(settings)
        raw = json.dumps(settings, sort_keys=True).encode('ascii')
        _atomic(_child(profile, 'projectile-inheritance.json'), raw)
        _remember_good(profile, 'projectile-inheritance.json', raw, _json_good)
        return settings
    finally:
        _unlock_profile(handle)


def _valid_bootstrap_map(map_name):
    if map_name == '/Game/Maps/Active/Drydock/Arena_Drydock_P':
        return True
    from community_maps import BY_ID
    return isinstance(map_name, str) and (any(map_name == row.package for row in BY_ID.values()) or
           re.fullmatch(r'/Game/Maps/Community/[A-Za-z][A-Za-z0-9_]{0,63}/[A-Za-z][A-Za-z0-9_]{0,63}', map_name) is not None)


def update_bootstrap(profile, control, mode, *, map_name='/Game/Maps/Active/Drydock/Arena_Drydock_P'):
    """Preserve all other raw INI lines; change only these three owned keys."""
    if not isinstance(mode, str) or '\n' in mode or '\r' in mode:
        raise ProfileError('Invalid community bootstrap mode.')
    if not _valid_bootstrap_map(map_name):
        raise ProfileError('Invalid community bootstrap map.')
    path = _child(profile, 'Saved/Config/Windows/Engine.ini')
    path.parent.mkdir(parents=True, exist_ok=True)
    _plain(path.parent)
    exists = path.exists()
    raw = _read(path, INI_LIMIT) if exists else b''
    damage = _managed_damage(raw) if exists else None
    source = raw
    if damage is not None:
        # A crash can zero-fill this file, and it outlives a reinstall (#427). Restore the last good copy;
        # without one, rebuild only the three keys the Starter owns.
        source = _recover(path, control, raw, damage, _ini_good,
                          'Engine.ini was rebuilt with the Starter settings only.') or b''
    text, rows = _ini(source)
    newline = '\r\n' if '\r\n' in text else '\n'
    owned = {'gamedefaultmap', 'globaldefaultgamemode', 'localmapoptions'}
    inserted = False
    output = []
    values = ('GameDefaultMap='+map_name,
              'GlobalDefaultGameMode='+mode, 'LocalMapOptions=?game='+mode)
    for line, section, key in rows:
        if section is not None and section.casefold() == BOOTSTRAP_SECTION.casefold():
            if key is None and line.strip().startswith('[') and not inserted:
                output.append(line)
                output.extend(value+newline for value in values)
                inserted = True
                continue
            if key is not None and key.lstrip('+-!.').casefold() in owned:
                continue
        output.append(line)
    if not inserted:
        if output and not output[-1].endswith(('\n', '\r')):
            output.append(newline)
        output.append('['+BOOTSTRAP_SECTION+']'+newline)
        output.extend(value+newline for value in values)
    updated = _encode_ini(''.join(output), source)
    if updated != raw:
        if path.exists() and _read(path, INI_LIMIT) != raw:
            raise ProfileError('Engine preferences changed during bootstrap merge; original retained.')
        _atomic(path, updated)
    _remember_good(control, path.name, updated, _ini_good)


def retail_slate_override(profile):
    """Apply the UE 5.3 widget workaround while the caller owns the profile lease."""
    path = _child(profile, 'Saved/Config/Windows/Engine.ini')
    original = _read(path, INI_LIMIT)
    text, _ = _ini(original)
    newline = '\r\n' if '\r\n' in text else '\n'
    separator = '' if not text or text.endswith(('\r', '\n')) else newline
    override = newline.join(('[SystemSettings]', 'Slate.EnableGlobalInvalidation=0', ''))
    updated = _encode_ini(text + separator + override, original)
    _atomic(path, updated)

    def restore():
        raw = _read(path, INI_LIMIT)
        if raw == updated:
            _atomic(path, original)
            return
        # Keep settings written by the game while it was running. A file the game left unreadable is
        # repaired by update_bootstrap at the next start.
        if _damage(raw) is not None:
            return
        current, _ = _ini(raw)
        start = current.rfind(override)
        if start != -1:
            _atomic(path, _encode_ini(current[:start] + current[start + len(override):], raw))

    return restore


def _json(path, limit):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result: raise ProfileError('Duplicate owned JSON key: '+key)
            result[key] = value
        return result
    value = json.loads(_read(path, limit).decode('utf-8'), object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ProfileError('Expected an owned JSON record: '+str(path))
    return value


def _clean_execution(record):
    active = record.get('job_active_processes_after_cleanup', record.get('job_active_processes_at_parent_exit'))
    return (record.get('status') == 'terminal' and type(record.get('exit_code')) is int and record['exit_code'] == 0
            and type(active) is int and active == 0
            and record.get('assigned_suspended') is True
            and type(record.get('job_total_processes')) is int and record['job_total_processes'] >= 1)


def _trusted_profile(workspace, receipt):
    """Require the desktop controller's clean original-Job receipt and bindings."""
    execution = _json(receipt/'owner/execution.json', 65536)
    argv = execution.get('argv')
    if (not _clean_execution(execution) or not isinstance(argv, list) or any(not isinstance(v, str) for v in argv)
            or any(v.partition('=')[0] in ('--headless', '--test-source', '--seconds') for v in argv)):
        return None
    scripts = [Path(v) for v in argv if Path(v).name == 'client.py']
    if len(scripts) != 1 or not scripts[0].is_absolute():
        return None
    package = scripts[0].parent.resolve(strict=True)
    if Path(execution['cwd']).resolve(strict=True) != package:
        return None
    manifest = _json(package/'package-manifest.json', 2*1024*1024)
    if manifest.get('capabilities') != ['join-only']:
        return None
    files = manifest.get('files')
    if not isinstance(files, list) or len(files) > 10000 or any(not isinstance(x, dict) for x in files):
        return None
    member = [x for x in files if x.get('path') == 'client.py']
    if len(member) != 1 or hashlib.sha256(_read(scripts[0], INI_LIMIT)).hexdigest() != member[0].get('sha256'):
        return None
    log = _read(receipt/'owner/stdout.log', INI_LIMIT).decode('utf-8')
    sessions = [Path(line[9:]).resolve(strict=True) for line in log.splitlines() if line.startswith('Session: ')]
    if len(sessions) != 1 or sessions[0].parent != workspace or re.fullmatch('client-[0-9a-f]{12}', sessions[0].name) is None:
        return None
    run = sessions[0]
    session = _json(run/'session.json', 65536)
    native = session.get('argv', [])
    profile = run/'profile'
    if (session.get('capability') != 'join-only' or '-UserDir='+str(profile) not in native
            or any(v in native for v in ('-nullrhi', '-unattended'))):
        return None
    native_execution = _json(run/'execution/execution.json', 65536)
    if not _clean_execution(native_execution) or native_execution.get('argv') != native:
        return None
    _plain(profile)
    settings = _child(profile, 'Saved/Config/Windows/GameUserSettings.ini')
    if not settings.is_file():
        return None
    raw = _read(settings, INI_LIMIT)
    _, rows = _ini(raw)
    if not any(section and section.casefold() in ('/script/valhalla.valgameusersettings', '/script/engine.gameusersettings') for _, section, _ in rows):
        return None
    # The original owner publishes its terminal receipt after game cleanup.
    # Rank that receipt, not preference mtime (which later tools may touch).
    return {'profile': profile, 'receipt': receipt,
            'terminal_receipt_mtime_ns': (receipt/'owner/execution.json').stat().st_mtime_ns}


def migration_candidate(workspaces):
    candidates = []
    for value in dict.fromkeys(str(Path(p).resolve()) for p in workspaces):
        workspace = Path(value)
        control = workspace/'desktop-control'
        if not control.is_dir():
            continue
        _plain(control)
        receipts = list(control.iterdir())
        if len(receipts) > 256:
            raise ProfileError('Community profile history exceeds256 receipts; no preferences were replaced.')
        for receipt in receipts:
            if not receipt.is_dir() or re.fullmatch('[0-9a-f]{32}', receipt.name) is None:
                continue
            try:
                found = _trusted_profile(workspace, receipt)
            except (OSError, ValueError, TypeError, KeyError, UnicodeError):
                found = None  # Unresolved/foreign receipt is never authority to migrate.
            if found is not None:
                candidates.append(found)
    if not candidates:
        return None
    latest = max(c['terminal_receipt_mtime_ns'] for c in candidates)
    selected = [c for c in candidates if c['terminal_receipt_mtime_ns'] == latest]
    if len(selected) != 1:
        raise ProfileError('Latest clean player-profile receipt is ambiguous; no preferences were replaced.')
    return selected[0]


def _initialize_profile(root, workspaces):
    profile = root/'profile'
    if os.path.lexists(profile):
        _plain(profile)
        return profile
    chosen = migration_candidate(tuple(workspaces) + (root.parent/'sessions',))
    temp = root/('profile-initializing-'+uuid.uuid4().hex)
    directory = temp/CONFIG_DIRECTORY
    directory.mkdir(parents=True)
    if chosen:
        migrated = []
        for name in MIGRATE_FILES:
            source = _child(chosen['profile'], f'{CONFIG_DIRECTORY}/{name}')
            if source.exists():
                raw = _read(source, INI_LIMIT)
                damage = _damage(raw)
                if damage is not None:
                    # The old session file stays where it is; a new profile must not fail on it forever.
                    print(f'Player settings repair: {name} in the old profile was unreadable '
                          f'({damage.rstrip(".")}), so it was not copied.', flush=True)
                    continue
                with (directory/name).open('xb') as stream:
                    _write_durable(stream, raw)
                migrated.append(name)
        with (temp/'community-migration.json').open('xb') as stream:
            _write_durable(stream, json.dumps({
                'source_profile': str(chosen['profile']), 'receipt': str(chosen['receipt']), 'files': migrated,
            }).encode('utf-8'))
    if os.path.lexists(profile):
        raise ProfileError('A durable profile appeared during initialization; retained both paths.')
    os.rename(temp, profile)
    return profile


def _acquire_profile_lock(root, *, projectile=False):
    root.mkdir(parents=True, exist_ok=True)
    _plain(root)
    lock = _child(root, 'projectile-settings.lock' if projectile else 'profile.lock')
    handle = lock.open('a+b')
    try:
        os.set_inheritable(handle.fileno(), False)
        if os.fstat(handle.fileno()).st_size == 0:
            handle.write(b'\0')
            handle.flush()
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) or getattr(exc, 'winerror', None) in (33, 36):
            if projectile:
                raise ProfileBusy('Another Starter is saving projectile settings. Try again.') from exc
            raise ProfileBusy('Your community game is already using its saved settings. Close it and try again.') from exc
        raise ProfileError('The player-settings lock is unavailable: '+str(exc)) from exc
    return handle


def _unlock_profile(handle):
    if os.name == 'nt':
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    handle.close()


def _sections(raw):
    text, rows = _ini(raw)
    sections = [('', '', [])]
    for line, section, key in rows:
        if key is None and line.lstrip().startswith('['):
            sections.append((section.casefold(), line, []))
        else:
            sections[-1][2].append((line, key))
    return text, sections


def _merge_retail_ini(name, retail, current):
    retail_text, retail_sections = _sections(retail)
    input_file = name == 'Input.ini'
    owned = {item.casefold() for item in ((RETAIL_INPUT_SECTION,) if input_file else RETAIL_GAME_SECTIONS)}
    if name in ('EnhancedInput.ini', 'Scalability.ini'):
        # Dedicated game files, unlike the shared Input and GameUserSettings files.
        owned = {section for section, _, _ in retail_sections if section}
    updates = {}
    for section, header, rows in retail_sections:
        if section in owned:
            selected = ([(line, key) for line, key in rows
                         if key and key.lstrip('+-!.').casefold() in RETAIL_INPUT_KEYS] if input_file else rows)
            if any(key is not None for _, key in selected):
                update = updates.setdefault(section, (header, []))
                update[1].extend(selected)
    if not updates:
        return None

    text, community_sections = _sections(current or b'')
    ending_source = text or retail_text
    newline = '\r\n' if '\r\n' in ending_source else '\n'
    imported_keys = {key.lstrip('+-!.').casefold() for _, rows in updates.values()
                     for _, key in rows if key is not None}
    output = []
    applied = set()

    def append_imported(section, existing_header=''):
        header, rows = updates[section]
        if output and not output[-1].endswith(('\r', '\n')):
            output.append(newline)
        output.append((existing_header or header).rstrip('\r\n') + newline)
        output.extend(line.rstrip('\r\n') + newline for line, _ in rows)
        applied.add(section)

    for section, header, rows in community_sections:
        if section not in updates:
            if header:
                output.append(header)
            output.extend(line for line, _ in rows)
        elif input_file:
            if section in applied:
                output.append(header)
            else:
                append_imported(section, header)
            output.extend(line for line, key in rows
                          if key is None or key.lstrip('+-!.').casefold() not in imported_keys)
        elif section not in applied:
            append_imported(section)
    for section in updates:
        if section not in applied:
            append_imported(section)
    updated = _encode_ini(''.join(output), retail if current is None else current)
    if len(updated) > INI_LIMIT:
        raise ProfileError('The imported settings file is too large.')
    return updated


def _require_closed_game():
    from client_support import running_image
    try:
        active = running_image('TribesRivals.exe')
    except (OSError, subprocess.SubprocessError) as exc:
        raise ProfileError('Could not check whether the game is closed. Try again.') from exc
    if active:
        raise ProfileBusy('Close TRIBES 3 before importing retail settings.')


def _read_existing(path):
    try:
        return _read(path, INI_LIMIT)
    except FileNotFoundError:
        return None


def _import_request():
    return _child(user_profile_root(), 'retail-import.next')


def retail_import_queued():
    return _read_existing(_import_request()) == b'import-v1'


def queue_retail_import(enabled):
    path = _import_request()
    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic(path, b'import-v1')
    else:
        path.unlink(missing_ok=True)


def apply_queued_retail_import(*, workspaces=()):
    """Claim once before startup. Never replay a failed import over later edits."""
    if not retail_import_queued():
        return
    _require_closed_game()
    try:
        _import_request().unlink()
    except FileNotFoundError:
        return  # Another startup already claimed the request.
    return import_retail_settings(workspaces=workspaces)


def retail_import_prompt_pending(settings_dir):
    path = _child(settings_dir, RETAIL_PROMPT_FILE)
    try:
        value = json.loads(_read(path, 256))
    except FileNotFoundError:
        return True
    except (ValueError, RecursionError):
        return True  # An unreadable answer only asks again; the next answer replaces it.
    return value == {'retailImportPrompt': 'pending'}


def remember_retail_import_prompt(settings_dir, state):
    if state not in ('dismissed', 'done'):
        raise ValueError('Invalid retail import prompt state.')
    path = _child(settings_dir, RETAIL_PROMPT_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic(path, json.dumps({'retailImportPrompt': state}).encode('utf-8'))


def _profile_has_game_settings(profile):
    for name in MIGRATE_FILES:
        raw = _read_existing(_child(profile, f'{CONFIG_DIRECTORY}/{name}'))
        if raw is not None and _damage(raw) is None and any(key is not None for _, _, key in _ini(raw)[1]):
            return True
    return False


def community_has_saved_settings(root, workspaces=()):
    profile = _child(root, 'profile')
    if profile.exists():
        return _profile_has_game_settings(profile)
    return migration_candidate(tuple(workspaces) + (root.parent/'sessions',)) is not None


def _retail_sources(local_app_data, *, seed_names=None):
    sources = {}
    for name in ('Input.ini', 'GameUserSettings.ini', 'EnhancedInput.ini', 'Scalability.ini'):
        if seed_names is not None and name not in seed_names:
            continue
        try:
            path = _child(local_app_data, f'Topaz/{CONFIG_DIRECTORY}/{name}')
            raw = _read_existing(path)
            if raw is not None and _merge_retail_ini(name, raw, None) is not None:
                sources[name] = (path, raw)
        except (OSError, ProfileError):
            if seed_names is None:
                raise
            print(f'Retail {name} unavailable. Keeping game defaults.', flush=True)
    return sources


def retail_settings_modified(local_app_data):
    sources = _retail_sources(local_app_data)
    if not sources:
        return None
    return max(path.stat().st_mtime for path, _ in sources.values())


def windows_retail_import_offer(root, workspaces=()):
    modified = retail_settings_modified(root.parents[1])
    if modified is None or community_has_saved_settings(root, workspaces):
        return None
    _require_closed_game()
    return modified


def import_retail_settings(*, root=None, workspaces=(), retail_local_app_data=None, first_launch=False,
                           _session=None):
    """Import under the profile lock. Startup may only seed missing or blank files after recovery."""
    default_root = root is None
    root = Path(root) if root is not None else user_profile_root()
    seed_names = None
    if _session is not None:
        if _session.handle is None or _session.root != root or first_launch:
            raise ProfileError('Automatic import requires the active profile lock.')
        seed_names = {name for name in MIGRATE_FILES
                      if _read_existing(_child(_session.profile, f'{CONFIG_DIRECTORY}/{name}'))
                      in (None, *_GAME_DEFAULTS)}
        if not seed_names:
            return ()
    else:
        _require_closed_game()
    if retail_local_app_data is None and (default_root or (_session and _session.default_root)):
        retail_local_app_data = os.environ.get('T3_RETAIL_LOCAL_APP_DATA') or None
    local_app_data = Path(retail_local_app_data) if retail_local_app_data is not None else root.parents[1]
    sources = _retail_sources(local_app_data, seed_names=seed_names)
    if not sources:
        if _session is not None:
            return ()  # Unreal writes its own defaults on exit.
        raise ProfileError('No saved retail settings found. Open TRIBES 3 from Steam and save your settings first.')
    if _session is not None:
        _require_closed_game()
    handle = None if _session is not None else _acquire_profile_lock(root)
    try:
        if first_launch and community_has_saved_settings(root, workspaces):
            raise ProfileError('Your community settings are already in use. Import manually from Settings if you want to replace them.')
        profile = _initialize_profile(root, workspaces)
        if first_launch and _profile_has_game_settings(profile):
            raise ProfileError('Your community settings are already in use. Import manually from Settings if you want to replace them.')
        changes = []
        for name, (source, retail) in sources.items():
            path = _child(profile, f'{CONFIG_DIRECTORY}/{name}')
            current = _read_existing(path)
            if _session is not None and current not in (None, *_GAME_DEFAULTS):
                continue
            # A damaged community file is backed up below and replaced by the retail settings.
            base = None if current in _GAME_DEFAULTS or (current is not None and _damage(current)) else current
            updated = _merge_retail_ini(name, retail, base)
            if updated != current:
                changes.append((path, current, updated))
        if not changes:
            return ()
        for path, current, _ in changes:
            path.parent.mkdir(parents=True, exist_ok=True)
            if current is not None:
                _backup(path, root, current)
        _require_closed_game()
        if (any(_read_existing(source) != raw for source, raw in sources.values())
                or any(_read_existing(path) != current for path, current, _ in changes)):
            raise ProfileError('Settings changed during import. Close the game and try again.')

        published = []
        try:
            for path, current, updated in changes:
                _atomic(path, updated)
                published.append((path, current, updated))
        except Exception:
            try:
                for path, current, updated in reversed(published):
                    if _read_existing(path) != updated:
                        raise ProfileError('A settings file changed during rollback.')
                    if current is None:
                        path.unlink()
                    else:
                        _atomic(path, current)
            except (OSError, ProfileError) as exc:
                raise ProfileError(f'Import could not be rolled back. Original settings are in {root / "backups"}.') from exc
            raise
        return tuple(path.name for path, _, _ in changes)
    finally:
        if handle is not None:
            _unlock_profile(handle)


class ProfileSession:
    def __init__(self, *, mode, workspaces=(), diagnostic=False, root=None, source_game=None, package_root=None,
                 bootstrap_map='/Game/Maps/Active/Drydock/Arena_Drydock_P'):
        if type(diagnostic) is not bool or not isinstance(workspaces, (tuple, list)) or len(workspaces) > 8:
            raise ProfileError('Invalid player-profile session options.')
        self.mode, self.workspaces, self.diagnostic = mode, tuple(workspaces), diagnostic
        if not _valid_bootstrap_map(bootstrap_map):
            raise ProfileError('Invalid community bootstrap map.')
        self.bootstrap_map = bootstrap_map
        self.default_root = root is None
        self.root = (Path(root) if root is not None else user_profile_root()).resolve()
        for boundary in tuple(workspaces) + tuple(p for p in (source_game, package_root) if p is not None):
            original = Path(boundary).resolve()
            if self.root == original or original in self.root.parents:
                raise ProfileError('Durable player settings must stay outside the game, package and workspaces.')
        self.profile = self.root/'profile'
        self.handle = None
        self.fullscreen_default = True
        self.native_started = False
        self.cleanup_confirmed = False

    def __enter__(self):
        if self.diagnostic:
            return self
        self.handle = _acquire_profile_lock(self.root)
        try:
            self._prepare()
        except BaseException:
            self._release()
            raise
        return self

    def _prepare(self):
        _initialize_profile(self.root, self.workspaces)
        for name in MIGRATE_FILES:
            path = _child(self.profile, f'{CONFIG_DIRECTORY}/{name}')
            if not path.exists():
                continue
            raw = _read(path, INI_LIMIT)
            damage = _game_ini_damage(raw)
            if damage is None:
                _remember_good(self.root, name, raw, _game_ini_good)
            else:
                # The game owns these files. Restore the player's last good copy (graphics, keybinds); with
                # none, remove the file and the game writes its defaults again (#427).
                restored = _recover(path, self.root, raw, damage, _game_ini_good,
                                    'The game writes its defaults for this file.')
                if _read(path, INI_LIMIT) != raw:
                    raise ProfileError('Game settings changed during repair; original retained.')
                if restored is not None:
                    _atomic(path, restored)
                    raw = restored
                else:
                    path.unlink()
                    _sync_directory(path.parent)
                    continue
            if name == 'GameUserSettings.ini':
                self.fullscreen_default = raw in _GAME_DEFAULTS
        for name in import_retail_settings(root=self.root, workspaces=self.workspaces, _session=self):
            raw = _read(_child(self.profile, f'{CONFIG_DIRECTORY}/{name}'), INI_LIMIT)
            _remember_good(self.root, name, raw, _game_ini_good)
            if name == 'GameUserSettings.ini':
                self.fullscreen_default = False
        update_bootstrap(self.profile, self.root, self.mode, map_name=self.bootstrap_map)

    def directory(self, run):
        if not self.diagnostic:
            return self.profile
        profile = Path(run)/'profile'
        profile.mkdir()
        update_bootstrap(profile, profile, self.mode, map_name=self.bootstrap_map)
        return profile

    def starting_native(self):
        self.native_started = True

    def confirm_cleanup(self, result):
        if not isinstance(result, dict):
            raise ProfileError('Native cleanup record is unavailable; profile lease retained.')
        active = result.get('job_active_processes_after_cleanup', result.get('job_active_processes_at_parent_exit'))
        self.cleanup_confirmed = type(active) is int and active == 0
        if not self.cleanup_confirmed:
            raise ProfileError('Game cleanup is unconfirmed; the saved-settings lease remains retained.')

    def _release(self):
        if self.handle is not None:
            try:
                _unlock_profile(self.handle)
            except OSError as exc:
                self._retain()
                raise ProfileError('Player-settings lease cleanup failed; ownership retained.') from exc
            self.handle = None

    def _retain(self):
        if not any(lease is self for lease in _RETAINED_LEASES):
            _RETAINED_LEASES.append(self)

    def __exit__(self, kind, value, traceback):
        if self.native_started and not self.cleanup_confirmed and not self.diagnostic:
            self._retain()
            return False
        self._release()
        return False
