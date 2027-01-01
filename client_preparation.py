"""One-use, identity-guarded client file preparation; never starts the game.

Preparation owns fresh session metadata and an exclusive game directory. Only
immutable bulk assets may be linked. Executable/runtime bytes are private. A joining child must
receive the descriptor digest from the successful owned preparer, verify fresh
input and output identities, and win an exclusive claim before using the files.
Profiles and match destinations deliberately do not exist during preparation.
"""
import base64
import hashlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from io import TextIOWrapper
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import time
import uuid

from bulk_asset_cache import BulkStageCache
from map_sync_contract import SOUNDS_FILE, minimap_payload, png_dimensions
from verified_file_cache import MAX_PACKAGE_FILES, identity

MAP_SOUNDS_STAGED = 'map-sounds.json'  # T3BackEndServer#657: the selected map's sounds.json, beside the session
# The one lua/ map file shape map_sync_contract.map_objective_rows accepts as a map objective.
OBJECTIVES_ROW = re.compile(r'lua/[^/]+/objectives\.lua')

CONTRACT='prepared-client-v1'
MAX_DESCRIPTOR_BYTES=16*1024*1024
MAX_PREPARED_IDENTITIES=2*MAX_PACKAGE_FILES+1
MAX_AGE_SECONDS=86400
EXECUTABLE=Path('Topaz/Binaries/Win64/TribesRivals.exe')
REL=EXECUTABLE.parent
PATCHES=((0x1a8b909,'e8621439ff'),(0x1a8b933,'e8381439ff'),
         (0x1a8b95d,'e80e1439ff'),(0x1a8b987,'e8e41339ff'))

ADDITIVE_CONTENT=('content/Community/','content/Maps/Community/')  # what a running menu game mounts for a match


def digest(path):
 with Path(path).open('rb')as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def _relative(name):
 rel=PurePosixPath(name)
 if not isinstance(name,str)or not rel.parts or rel.is_absolute()or rel.as_posix()!=name or '..'in rel.parts or ':'in name or '\\'in name:
  raise ValueError('Unsafe prepared file inventory path.')
 return Path(*rel.parts)

def _member(root,name):
 path=root/_relative(name)
 if path.is_symlink()or path.is_junction()or path.resolve(strict=True)!=path or root not in path.parents:
  raise ValueError('Prepared input or output escaped its selected root.')
 return path

def _stamps(root,names):
 if not 1<=len(names)<=MAX_PREPARED_IDENTITIES or len(set(name.casefold()for name in names))!=len(names):
  raise ValueError('Prepared inventory is empty, duplicate or oversized.')
 return {name:list(identity(_member(root,name)))for name in names}

def _check_stamps(root,records):
 if not isinstance(records,dict)or not 1<=len(records)<=MAX_PREPARED_IDENTITIES:raise ValueError('Prepared identity inventory is invalid.')
 for name,expected in records.items():
  if not isinstance(expected,list)or len(expected)!=5 or list(identity(_member(root,name)))!=expected:
   raise ValueError('Prepared files changed; prepare the client again: '+name)

@contextmanager
def _new_file(path, on_created):
    with path.open('xb') as stream:
        if on_created is not None:
            info = os.fstat(stream.fileno())
            on_created((info.st_dev, info.st_ino))
        yield stream


def _write(path,record,on_created=None):
 raw=(json.dumps(record,indent=2)+'\n').encode('utf-8')
 if len(raw)>MAX_DESCRIPTOR_BYTES:raise ValueError('Prepared descriptor exceeded its bound.')
 # Callers rename this file into place: flush and fsync first so a crash never leaves zeros (#427).
 with _new_file(path,on_created)as output:output.write(raw);output.flush();os.fsync(output.fileno())
 return hashlib.sha256(raw).hexdigest()

def _replace_record(path,record):
 _replace_owned(path,lambda temp,created:_write(temp,record,created))

def _prior_bulk(path, emit, played=None):
    """Only the reuse hint is disposable. Never repair a job or ownership receipt here.

    played, when given, takes the record's {map id: time last prepared} (menu-keeps-played-maps)."""
    try:
        record = _read_json(path)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        record = None
    if isinstance(record, dict) and isinstance(record.get('bulk'), dict):
        if played is not None and isinstance(record.get('played'), dict):
            played.update(record['played'])
        return record['bulk']
    emit(f'Invalid {path.name}. Rechecking the kept game files and rebuilding the cache.')
    return {}


def _copy_private(source,destination,on_created=None):
 """Copy mutable runtime bytes exclusively into a fresh private file."""
 with _new_file(destination,on_created)as output,source.open('rb')as stream:shutil.copyfileobj(stream,output,1024*1024)

def _plain_directory(path):
    path.mkdir(exist_ok=True)
    if path.resolve(strict=True) != path or path.is_symlink() or path.is_junction() or not path.is_dir():
        raise ValueError('Stable client directory escaped the workspace.')


def _read_json(path, limit=MAX_DESCRIPTOR_BYTES):
    if path.resolve(strict=True) != path or path.is_symlink() or not path.is_file():
        raise ValueError('Unexpected stable client record location.')
    with path.open('rb') as stream:
        raw = stream.read(limit+1)
    if len(raw) > limit:
        raise ValueError('Stable client record exceeds its bound.')
    return json.loads(raw)


RELEASES_FOLDER = 'releases'  # release_installs.RELEASES: <install>/releases/<tag>/ beside the base Client Files


def _install_identity(package):
    """(install folder, channel) for a Starter code set: the base ``Client Files`` and every
    ``releases/<tag>`` of one install, on one channel, share a single game slot (#228)."""
    from release_channel import current
    package = Path(package)
    base = package.parent.parent if package.parent.name.casefold() == RELEASES_FOLDER else package.parent
    return base, current(package) or 'unreleased'


def _installation_key(package):
    # One slot per install and channel, so updates and Stable/Beta switches reuse one exe path. Keying by the
    # release folder made a new game copy for every release (#228, a regression of #6).
    # FIX(one-game-slot-per-install) #228, #6: the base Client Files and every releases/<tag> of one install, on
    # one channel, share one game slot.
    # Depends on: release_installs' <install>/releases/<tag> layout beside Client Files; release_channel.current.
    base, channel = _install_identity(package)
    return hashlib.sha256((os.path.normcase(str(base)) + '|' + channel).encode('utf-8')).hexdigest()[:24]


def _legacy_key(package):
    return hashlib.sha256(os.path.normcase(str(package)).encode('utf-8')).hexdigest()[:24]


def _legacy_installations(package):
    """Keys the per-release-folder scheme gave this install's code sets before #228."""
    base, _ = _install_identity(package)
    folders = [base / 'Client Files']
    try:
        folders += [path for path in (base / RELEASES_FOLDER).iterdir() if path.is_dir()]
    except OSError:
        pass
    return {_legacy_key(path): path for path in folders}


def _matches_legacy_package(base, package, key):
    same_install = (package == base / 'Client Files'
                    or package.parent == base / RELEASES_FOLDER and package.name != '..')
    return same_install and _legacy_key(package) == key


def _legacy_package(base, key, workspace, lobby, game, cleanup):
    # A previous cleanup can have removed the original ownership evidence.
    try:
        receipt = _read_json(cleanup, 65536)
        package = Path(receipt['package'])
        if Path(receipt['workspace']) == workspace and _matches_legacy_package(base, package, key):
            return package
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        pass

    # The old preparer recorded the full code-set path. It can identify a slot
    # even after the corresponding releases/<tag> directory has been deleted.
    try:
        prepared = _read_json(lobby / 'prepared.json')
        package = Path(prepared['root'])
        if (prepared['contract'] == CONTRACT and prepared['workspace'] == str(workspace)
                and prepared['run'] == str(lobby) and prepared['stable_game'] == str(game)
                and _matches_legacy_package(base, package, key)):
            return package
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        pass

    # After joining, private staging also contains the generated Lua adapter.
    # Read its fixed fields as data when the corresponding lobby was removed.
    try:
        adapter = _member(game, (REL / 'ue4ss/Mods/CommunityLauncher/Scripts/main.lua').as_posix())
        with adapter.open(encoding='utf-8') as stream:
            lua = stream.read(1024 * 1024 + 1)
        if len(lua) > 1024 * 1024:
            return None
        output = re.search(r'^local OUTPUT=(".*")$', lua, re.MULTILINE)
        marker = re.search(r'assert\(loadfile\((".*?/lua/flag_markers\.lua")\)\)\(\)', lua)
        if output is None or marker is None or Path(json.loads(output[1])) != lobby / 'events.txt':
            return None
        package = Path(json.loads(marker[1])).parent.parent
        return package if _matches_legacy_package(base, package, key) else None
    except (OSError, RuntimeError, ValueError, TypeError):
        return None


def stable_lobby_path(workspace, package):
    return Path(workspace) / ('lobby-install-' + _installation_key(package))


def desktop_game_job_name(attempt):
    # A global name lets a later Starter session find the same Job across Windows logons.
    if not re.fullmatch(r'[0-9a-f]{32}', attempt):
        raise ValueError('Unexpected desktop Job attempt.')
    return 'Global\\Tribes3Starter-' + attempt


def _retain_recovery_job(name):
    from owned_native_session import C, EXT, K

    K.GetCurrentProcess.argtypes = []
    K.GetCurrentProcess.restype = C.wintypes.HANDLE
    C.set_last_error(0)
    job = K.CreateJobObjectW(None, name)
    if not job:
        return False
    fresh = C.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    limits = EXT()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (fresh and K.SetInformationJobObject(job, 9, C.byref(limits), C.sizeof(limits))
            and K.AssignProcessToJobObject(job, K.GetCurrentProcess())):
        K.CloseHandle(job)
        return False
    # The wrapper is in this Job. Windows closes its noninheritable handle when
    # the wrapper exits, and terminates any game processes still in the Job.
    return True


def _recovery_job_is_gone(name):
    from owned_native_session import C, K

    K.OpenJobObjectW.argtypes = [C.wintypes.DWORD, C.wintypes.BOOL, C.wintypes.LPCWSTR]
    K.OpenJobObjectW.restype = C.wintypes.HANDLE
    job = K.OpenJobObjectW(0x0004, False, name)  # JOB_OBJECT_QUERY
    if not job:
        return C.get_last_error() == 2  # ERROR_FILE_NOT_FOUND
    K.CloseHandle(job)
    return False


def _desktop_job_name(workspace, path):
    attempt = path.parent.parent
    control = attempt.parent
    if (path.name != 'execution.json' or path.parent.name != 'owner'
            or control.parent != workspace or control.name not in ('desktop-control','direct-desktop-control')):
        raise ValueError('Unexpected desktop Job location.')
    return desktop_game_job_name(attempt.name)

def _same_install(package, other):
    """Whether `other` is a code set of the same install as `package`: its base ``Client Files`` or any
    ``releases/<tag>``. Since #228 they all share one game slot, so any of them may have reserved it."""
    def base(path):
        path = Path(path)
        return path.parent.parent if path.parent.name.casefold() == RELEASES_FOLDER else path.parent
    return os.path.normcase(str(base(other))) == os.path.normcase(str(base(package)))


def _desktop_argv_matches(workspace, package, argv, *, any_release=False):
    if len(argv) < 4:
        return False
    # The wrapper is <code set>/python/python.exe running <code set>/client.py for this workspace.
    owner = Path(argv[0]).parent.parent if any_release else package
    if any_release and (Path(argv[0]).name.casefold() != 'python.exe' or not _same_install(package, owner)):
        return False
    return (Path(argv[0]) == owner/'python/python.exe'
            and Path(argv[3]) == owner/'client.py' and '--workspace' in argv[:-1]
            and Path(argv[argv.index('--workspace')+1]) == workspace)


def _desktop_job(workspace, package, path, *, any_release=False):
    _desktop_job_name(workspace, path)
    receipt = _read_json(path, 65536)
    owner = Path(receipt['cwd'])
    if ((owner != package if not any_release else not _same_install(package, owner))
            or not _desktop_argv_matches(workspace, owner if any_release else package, receipt['argv'])
            or receipt.get('assigned_suspended') is not True):
        raise ValueError('Unexpected desktop Job binding.')
    return receipt

def _desktop_job_empty(workspace, package, desktop, *, any_release=False):
    # #263, #261: in the shared slot (#228), a reservation left by an earlier release of this install (the
    # player stopped the game, then the Starter updated) is cleared by that release's own Job evidence
    # (any_release). A per-release legacy slot only accepts its own release's Job.
    if desktop is None or not _desktop_argv_matches(workspace, package, desktop['argv'], any_release=any_release):
        return False
    path = Path(desktop['path'])
    name = _desktop_job_name(workspace, path)
    try:
        receipt = _desktop_job(workspace, package, path, any_release=any_release)
        if receipt['pid'] == desktop['pid'] and receipt['argv'] == desktop['argv'] and _terminal_job_empty(receipt):
            return True
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        pass
    if os.name == 'nt' and desktop.get('job_name') == name:
        return _recovery_job_is_gone(name)
    return False


class StableGame:
    """A game tree whose lock is held through native Job cleanup."""

    def __init__(self, root, source, workspace):
        self.package = root
        self.workspace = workspace
        self.slot = workspace / ('game-install-' + _installation_key(root))
        self.lobby = stable_lobby_path(workspace, root)
        self.game = self.slot / 'game'
        self.ready = self.slot / 'ready.json'
        self.native = self.slot / 'native.json'
        if any(path == boundary or path in boundary.parents or boundary in path.parents
               for path in (self.slot, self.lobby) for boundary in (root, source)):
            raise ValueError('Stable client files must be outside the Starter package and original game.')

    def check_not_running(self):
        """A Starter that was closed by force can leave its game running with the lock released.
        Windows and Wine refuse write access to a running program's file, so that is the test."""
        try:
            with (self.game/EXECUTABLE).open('r+b'):
                pass
        except FileNotFoundError:
            return
        except OSError as exc:
            raise ValueError('TRIBES 3 is still running from the last session. Close it, then start '
                             'again.') from exc

    def check_idle(self):
        if not os.path.lexists(self.native):
            return
        try:
            pending = _read_json(self.native, 65536)
            run = _staged_session_path(self.workspace, pending['run'], self.package)
            if pending['argv'][0] != str(self.game/EXECUTABLE):
                raise ValueError('Unexpected pending game path.')
            # Session metadata can be missing while the stable reservation survives.
            # The desktop Job keeps independent ownership evidence for that case.
            inner_done = False
            if os.path.lexists(run):
                staged_session(self.workspace, run, package=self.package)
                inner_done = _native_job_empty(run, self.game, pending['argv'])
            if inner_done or _desktop_job_empty(self.workspace, self.package, pending.get('desktop'),
                                                any_release=True):
                self.native.unlink()
                return
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            pass
        raise ValueError('The previous game Job has no confirmed cleanup. The stable game files are still reserved.')

    def starting(self, run, argv, desktop_job=None):
        staged_session(self.workspace, run, package=self.package)
        if os.path.lexists(self.native) or argv[0] != str(self.game/EXECUTABLE):
            raise ValueError('Native game path differs from the reserved installation.')
        pending = {'run': str(run), 'argv': argv}
        if desktop_job is not None:
            receipt = _desktop_job(self.workspace, self.package, Path(desktop_job))
            if receipt['pid'] != os.getpid() or receipt['status'] != 'running':
                raise ValueError('The desktop Job does not own this client process.')
            pending['desktop'] = {'path':str(desktop_job), 'pid':receipt['pid'], 'argv':receipt['argv']}
            name = _desktop_job_name(self.workspace, Path(desktop_job))
            if os.name == 'nt' and _retain_recovery_job(name):
                pending['desktop']['job_name'] = name
        _replace_record(self.native, pending)


def _terminal_job_empty(receipt):
    return (receipt.get('assigned_suspended') is True and empty_client_job(receipt)
            and receipt['status'] in ('terminal','cancelled_by_owner_request','deadline_terminated','supervisor_error'))


def _native_job_empty(run, game, argv):
    try:
        receipt = _read_json(run/'execution/execution.json', 65536)
        return receipt['argv'] == argv and Path(receipt['cwd']) == game and _terminal_job_empty(receipt)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def stable_session_executable(root, run, execution):
    """Resolve the executable for consumers of a running client's Job receipt."""
    root = Path(root).resolve(strict=True)
    run = staged_session(run.parent, run, package=root)
    session = _read_json(run/'session.json', 65536)
    stable = StableGame(root, Path(session['source']).resolve(strict=True), run.parent)
    executable = stable.game/EXECUTABLE
    argv = execution['argv']
    pending = _read_json(stable.native, 65536)
    if (not argv or argv[0] != str(executable) or session['argv'] != argv or Path(execution['cwd']) != stable.game
            or pending['run'] != str(run) or pending['argv'] != argv):
        raise ValueError('The running session does not own this stable executable.')
    return _member(stable.game, EXECUTABLE.as_posix())


@contextmanager
def lock_stable_game(root, source, workspace):
    root, source, workspace = (Path(value).resolve(strict=True) for value in (root, source, workspace))
    stable = StableGame(root, source, workspace)
    _plain_directory(stable.slot)
    lock = stable.slot/'game.lock'
    if os.path.lexists(lock):
        _member(stable.slot, 'game.lock')
    with lock.open('a+b') as handle:
        if lock.stat().st_size == 0:
            handle.write(b'\0')
            handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError('This Starter installation is already preparing or running the game.') from exc
        stable.check_not_running()
        stable.check_idle()
        _plain_directory(stable.game)
        retire_legacy_slots(root, workspace, keep=stable.slot)
        yield stable


def open_menu_game(root, source, workspace):
    """The kept game while the in-game menu holds its lock and its game is running from it (#394).

    The menu and classic matches share the one kept game, so there is one TribesRivals.exe path per
    install and channel. While the menu is open a match can only add its map files (stage and consume
    with additive=True): nothing is removed or rewritten under the running game. This refuses to work
    unless another holder has the lock, so it cannot be used to skip the lock when no menu is open.
    A caller that is refused prepares the match in a folder of its own, as before #394."""
    root, source, workspace = (Path(value).resolve(strict=True) for value in (root, source, workspace))
    stable = StableGame(root, source, workspace)
    lock = _member(stable.slot, 'game.lock')
    handle = _try_lock(lock)
    if handle is not None:
        handle.close()
        raise ValueError('The in-game menu is not holding the game files. Start the menu again.')
    _member(stable.slot, 'game')
    return stable


def _try_lock(path):
    """An exclusive non-blocking lock on path's first byte, or None when someone holds it."""
    handle = path.open('a+b')
    try:
        if path.stat().st_size == 0:
            handle.write(b'\0')
            handle.flush()
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError:
        handle.close()
        return None


def retire_legacy_slots(root, workspace, *, keep):
    """Remove the payload of idle per-release slots from before #228."""
    workspace = Path(workspace).resolve(strict=True)
    keep = Path(keep).resolve()
    base, _ = _install_identity(root)
    known = _legacy_installations(root)
    slots = set()
    try:
        entries = list(workspace.iterdir())
    except OSError:
        return []
    for path in entries:
        name = re.fullmatch(r'(?:game|lobby)-install-([a-f0-9]{24})', path.name)
        if name is not None:
            slots.add(name[1])
    removed = []
    for key in sorted(slots):
        slot = workspace / ('game-install-' + key)
        if slot == keep or slot.is_symlink() or slot.is_junction():
            continue
        game, ready = slot / 'game', slot / 'ready.json'
        lobby = workspace / ('lobby-install-' + key)
        cleanup = slot / 'legacy-cleanup.json'
        if not any(os.path.lexists(path) for path in (game, ready, lobby, cleanup)):
            continue
        if key not in known and _legacy_package(base, key, workspace, lobby, game, cleanup) is None:
            continue
        try:
            # A remaining lobby without its payload still uses the same lock path.
            _plain_directory(slot)
            lock = slot / 'game.lock'
            if os.path.lexists(lock):
                _member(slot, lock.name)
            handle = _try_lock(lock)
            if handle is None:
                continue
            with handle:
                package = known.get(key) or _legacy_package(base, key, workspace, lobby, game, cleanup)
                if package is None:
                    continue
                game_tree = _member(slot, game.name) if os.path.lexists(game) else None
                lobby_tree = _member(workspace, lobby.name) if os.path.lexists(lobby) else None
                ready_record = _member(slot, ready.name) if os.path.lexists(ready) else None
                if os.path.lexists(cleanup):
                    _member(slot, cleanup.name)
                marker = slot / 'native.json'
                has_marker = os.path.lexists(marker)
                if has_marker:
                    # Crash recovery can leave the marker behind after the Job finishes.
                    pending = _read_json(marker, 65536)
                    argv = pending['argv']
                    if (pending['run'] != str(lobby) or not isinstance(argv, list) or not argv
                            or argv[0] != str(game/EXECUTABLE)):
                        continue
                    if not (_native_job_empty(lobby, game, argv)
                            or _desktop_job_empty(workspace, package, pending.get('desktop'))):
                        continue
                # Keep ownership evidence until every part of the cleanup succeeds.
                _replace_record(cleanup, {
                    'package': str(package), 'workspace': str(workspace),
                })
                if has_marker:
                    marker.unlink()
                # Keep the lock file so an older Starter always contends for the same lock.
                if game_tree is not None:
                    shutil.rmtree(game_tree)
                if ready_record is not None:
                    ready_record.unlink()
                if lobby_tree is not None:
                    shutil.rmtree(lobby_tree)
                cleanup.unlink()
                removed.append(slot.name)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError):
            continue  # Best effort. A later launch retries.
    return removed


def _game_files(game):
    if game.resolve(strict=True) != game or game.is_symlink() or game.is_junction() or not game.is_dir():
        raise ValueError('Unexpected staged game directory.')
    result = {}
    for directory, directories, files in os.walk(game):
        for name in (*directories, *files):
            path = Path(directory)/name
            if path.is_symlink() or path.is_junction() or path.resolve(strict=True) != path:
                raise ValueError('Unexpected link in the staged game: '+name)
        for name in files:
            path = Path(directory)/name
            if not path.is_file():
                raise ValueError('Unexpected item in the staged game: '+name)
            result[path.relative_to(game).as_posix()] = path
    return result


STALE_REFUSED='This match uses a different revision of an open map asset. Restart Starter before joining.'
STALE_REPLACEABLE=('Topaz/Content/Community/','Topaz/Content/Maps/Community/')


class OpenAssetLocked(OSError):
    """A stale community file is still open in the menu's game; only a game restart frees it (#663)."""


_DEFAULT = object()
_SHORT_NAME = len('.tmp-') + 26  # all 16 UUID bytes in unpadded base32


# FIX(short-windows-replacement) #1170: keep the published allowance and the installed game path unchanged.
# Depends on: planning and writing both using the same limit, including a fallback's final menu destination.
def _placement(path, limit):
    """Return (UTF-16 units required, use the short name) for a Windows destination."""
    from content_paths import REPLACE_NAME, _windows_units, placed_length
    normal = placed_length(path)
    if normal <= limit:
        return normal, False
    # Only the temporary leaf can shrink. The final name may still be the longer of the two.
    shorter = max(_windows_units(str(path)), normal - REPLACE_NAME + _SHORT_NAME)
    return shorter, shorter < normal


def _link_owned(source, target):
    """Record the prepared file's identity before linking. Never adopt a later occupant of target."""
    source_id = identity(source)[:2]
    os.link(source, target)
    return source_id


def _owned_file(path, owner):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(info.st_mode) and (info.st_dev, info.st_ino) == owner


def _rollback_file(path, owner):
    """An unreadable or locked file must not hide the original failure or stop further rollback."""
    try:
        if owner is not None and _owned_file(path, owner):
            path.unlink()
    except OSError:
        pass


def _replace_link(target, source, *, path_limit=_DEFAULT):
    """The menu's fallback link must point to the same prepared file at publication."""
    def link(temporary, created):
        created(_link_owned(source, temporary))
    _replace_open(target, link, path_limit=path_limit)


def _replace_open(target, populate, *, path_limit=_DEFAULT):
    # The menu's game is home and the last match's map is unloaded, so its community files can be swapped.
    # Windows refuses to replace a file the game still holds open: then only a game restart frees it.
    try:
        _replace_owned(target, populate, path_limit=path_limit)
    except PermissionError as exc:
        raise OpenAssetLocked('The game still has a file from the last match open: '+target.name) from exc


def _replace_text(target, text, *, path_limit=_DEFAULT):
    """Write UTF-8 with native line endings through the handle that created the file."""
    def fill(temporary, created):
        with _new_file(temporary, created) as output, TextIOWrapper(output, encoding='utf-8') as stream:
            stream.write(text)
    _replace_owned(target, fill, path_limit=path_limit)


def _replace_owned(target, populate, *, path_limit=_DEFAULT):
    """Publish a sibling file. Its creator reports its identity as soon as creation succeeds."""
    if path_limit is _DEFAULT:
        from content_paths import WINDOWS_PATH_LIMIT
        path_limit = WINDOWS_PATH_LIMIT if os.name == 'nt' else None
    token = uuid.uuid4()
    if path_limit is not None and _placement(target, path_limit)[1]:
        name = '.tmp-' + base64.b32encode(token.bytes).decode('ascii').rstrip('=').lower()
    else:
        name = '.staging-' + token.hex
    temporary = target.with_name(name)
    owner = None

    def created(file_id):
        nonlocal owner
        owner = file_id

    try:
        populate(temporary, created)
        if not _owned_file(temporary, owner):
            raise ValueError('Temporary game file changed before replacement.')
        os.replace(temporary, target)
    except BaseException:
        _rollback_file(temporary, owner)
        raise
    # A rename between hard links to the same file may succeed without consuming the temporary link.
    if _owned_file(temporary, owner):
        temporary.unlink(missing_ok=True)


def _patched_digest(source, original_sha, patches):
    original = hashlib.sha256()
    patched = hashlib.sha256()
    with source.open('rb') as stream:
        for offset, before in sorted(patches):
            remaining = offset-stream.tell()
            if remaining < 0:
                raise ValueError('Executable patch ranges overlap.')
            while remaining:
                block = stream.read(min(remaining,1024*1024))
                if not block:
                    raise ValueError('Executable patch is outside the original file.')
                original.update(block)
                patched.update(block)
                remaining -= len(block)
            before = bytes.fromhex(before)
            if stream.read(len(before)) != before:
                raise ValueError('Unsupported prepared executable at '+hex(offset))
            original.update(before)
            patched.update(b'\x90'*len(before))
        for block in iter(lambda: stream.read(1024*1024), b''):
            original.update(block)
            patched.update(block)
    if original.hexdigest() != original_sha:
        raise ValueError('Original executable differs from the verified inventory.')
    return patched.hexdigest()


def _stage_executable(source, target, original_sha, patches, stable):
    expected = _patched_digest(source, original_sha, patches) if stable else None
    if stable and target.is_file() and target.stat().st_nlink == 1 and digest(target) == expected:
        return expected

    def populate(temporary, created=None):
        _copy_private(source, temporary, created)
        if os.path.samefile(temporary, source) or digest(temporary) != original_sha:
            raise ValueError('Private prepared executable verification failed.')
        with temporary.open('r+b') as output:
            for offset, before in patches:
                before = bytes.fromhex(before)
                output.seek(offset)
                if output.read(len(before)) != before:
                    raise ValueError('Unsupported prepared executable at '+hex(offset))
                output.seek(offset)
                output.write(b'\x90'*len(before))
        if expected is not None and digest(temporary) != expected:
            raise ValueError('Patched executable verification failed.')

    if stable:
        _replace_owned(target, populate)
    else:
        populate(target)
    return expected if stable else digest(target)


# FIX(windows-content-path-units) T3BackEndServer#1424: count both names in the actual game folder.
# Depends on: _placement using the shared UTF-16 measurement for the full path, including the user folder.
def _too_long(paths,path_limit):
 """The longest placed path of these game paths when it is over path_limit, else 0."""
 if path_limit is None:return 0
 longest=max((_placement(path,path_limit)[0] for path in paths),default=0)
 return longest if longest>path_limit else 0


# FIX(menu-keeps-played-maps) T3FrontEndClient#1121: a menu start keeps the prepared files of maps played before, so
# the first join after a Starter start doesn't link every file of its map again (minutes on Linux). A file is kept
# only when its last preparation record (hash and identity) still matches and it belongs to the newest installed version
# of its map that the record confirms (so a file an older version dropped never stays beside a newer one), and no other
# installed version has other bytes at its path. Maps are kept whole, the most recently played first, within the
# prepared inventory's file and record bounds and MAP_KEEP_LIMIT (_kept_map_files). Everything else outside this start's
# inventory is removed: unknown, changed and outdated files, sound and model packs, and every per-run file.
# Depends on: map_sync.installed_map_files; the ready record's bulk listing [sha256, identity] for every staged file and
# its played times; a join adding a map between matches replacing an older kept file (menu-stale-community-files).
MAP_KEEP_LIMIT=16*1024**3  # the map download cache's own cap: with hard links a kept file takes no extra space


def _confirmed_maps(prior,installed):
 """{map id: {name: sha256}}: the newest installed version of each map whose every file the record lists with that
 hash."""
 newest={}
 for map_id,written,files in installed:
  if files and all(isinstance(prior.get(name),list) and prior[name][:1]==[sha] for name,sha in files.items()):
   if map_id not in newest or written>newest[map_id][0]:newest[map_id]=(written,files)
 return {map_id:files for map_id,(_,files) in newest.items()}


def _played_time(played,map_id):
 """When a map was last prepared, from the ready record's played field; 0 (the oldest) when unknown."""
 value=played.get(map_id)
 return value if type(value) in (int,float) and math.isfinite(value) else 0


def _row_cost(name,row):
 # ready.json is written with indent=2, nested one level deeper: about 314 bytes a row for a real map
 return len(json.dumps({name:row},indent=2))+24


# FIX(join-record-bounded) T3FrontEndClient#1135: a join from the in-game menu adds its rows to the kept game's record, so
# many maps joined in one session went over the record's bound and the join fell back to a folder of its own. Rows are
# only a reuse hint: when the record would go over, the rows of the maps played longest ago go, whole maps at a time,
# first those of no installed map. This join's own rows and those of the map prepared last before it never go.
# Depends on: map_sync.installed_map_files naming each installed map's files; the played field written by every stable
# stage; a file without a row being checked again on its next join and removed at the next start
# (menu-keeps-played-maps).
RECORD_TARGET=MAX_DESCRIPTOR_BYTES*15//16  # the estimate per row is close, not exact: keep a margin under the bound


def _bounded_bulk(bulk,own,played,protect,workspace,overhead):
 """(bulk, [map ids whose rows went]) with bulk's estimated ready.json size under RECORD_TARGET when it can be.

 own: this join's row names, never dropped. protect: map ids whose rows are never dropped."""
 costs={name:_row_cost(name,row) for name,row in bulk.items()}
 total=overhead+sum(costs.values())
 if total<=RECORD_TARGET:return bulk,[]
 try:
  from map_sync import installed_map_files
  installed=installed_map_files(workspace)
 except Exception:  # rows are only hints: an unreadable cache never fails the join
  installed=[]
 owners={}
 for map_id,_,files in installed:
  for name in files:owners.setdefault(name,set()).add(map_id)
 groups={}
 for name in bulk:
  ids=owners.get(name,set())
  if name in own or ids&protect or not name.startswith(STALE_REPLACEABLE):continue
  for map_id in ids or (None,):groups.setdefault(map_id,[]).append(name)
 bulk,dropped=dict(bulk),[]
 for map_id in [None,*sorted((key for key in groups if key is not None),key=lambda key:(_played_time(played,key),key))]:
  if total<=RECORD_TARGET:break
  names=[name for name in groups.get(map_id,()) if name in bulk]
  if not names:continue
  for name in names:
   total-=costs[name]
   del bulk[name]
  if map_id is not None:dropped.append(map_id)
 return bulk,dropped


def _kept_map_files(existing,wanted,prior,installed,played=None):
 """({name: [sha256, identity]}, {reason: count}, [map ids dropped for the limits], {map ids kept}): the prepared map files a
 non-additive start may leave in the kept game, and why each other map file goes (unknown: no record; outdated: not in
 the newest installed version of its map that the record confirms; versions: another installed version has other
 bytes at that path, so a match prepared while one runs could not replace it; changed: not the file the record names;
 limit: its map went for the limits below).

 Maps are kept whole, the most recently played first (played: {map id: time} from the ready record; a map with no
 time is the oldest). The first map that would go over a limit goes, with every map played longer ago:
 - files: this start's own files plus the kept ones leave room for one more join of MAX_PACKAGE_FILES files within
   MAX_PREPARED_IDENTITIES, the bound of the prepared inventory;
 - record: the kept files' rows take at most a quarter of MAX_DESCRIPTOR_BYTES, leaving the rest of ready.json to this
   start's files and the joins after it, whose rows add to it (about 3.8 MB for a large map);
 - bytes: MAP_KEEP_LIMIT."""
 maps=_confirmed_maps(prior,installed)
 confirmed={name:sha for files in maps.values() for name,sha in files.items()}
 at_path={}
 for _,_,files in installed:
  for name,sha in files.items():at_path.setdefault(name,set()).add(sha)
 dropped=dict.fromkeys(('unknown','outdated','versions','changed','limit'),0)
 candidates={}
 for name in sorted(existing):
  path=existing[name]
  if os.path.normcase(str(path)) in wanted or not name.startswith(STALE_REPLACEABLE):continue
  record=prior.get(name)
  if not isinstance(record,list) or len(record)!=2:
   dropped['unknown']+=1;continue
  if confirmed.get(name)!=record[0]:
   dropped['outdated']+=1;continue
  if at_path.get(name)!={record[0]}:
   dropped['versions']+=1;continue
  try:
   current=list(identity(path))
  except (OSError,ValueError):
   current=None
  if current!=record[1]:
   dropped['changed']+=1;continue
  candidates[name]=record
 played=played if isinstance(played,dict) else {}
 when=lambda map_id:_played_time(played,map_id)
 room_files=MAX_PREPARED_IDENTITIES-MAX_PACKAGE_FILES-len(wanted)
 room_record=MAX_DESCRIPTOR_BYTES//4
 kept,size,rows,record_bytes,over,held={},0,0,0,[],set()
 for map_id in sorted(maps,key=lambda map_id:(-when(map_id),map_id)):
  new=[name for name in sorted(maps[map_id]) if name in candidates and name not in kept]
  if not new:continue
  cost_bytes=sum(candidates[name][1][2] for name in new)
  cost_record=sum(_row_cost(name,candidates[name]) for name in new)
  if (over or rows+len(new)>room_files or size+cost_bytes>MAP_KEEP_LIMIT
      or record_bytes+cost_record>room_record):
   over.append(map_id);continue
  rows+=len(new);size+=cost_bytes;record_bytes+=cost_record
  held.add(map_id)
  for name in new:kept[name]=candidates[name]
 dropped['limit']=len(candidates)-len(kept)
 dropped['bytes']=size
 return kept,dropped,over,held


def stage(root,source,workspace,package,original,original_identities,verification,*,catalog,
          emit=print,cache_factory=BulkStageCache,patches=PATCHES,map_overlay=None,custom_maps=None,
          objectives_downloaded=False,stable=None,minimap=None,session_map_cache=False,sound_packs=(),
          objective_copies=False,additive=False,asset_pack_models=((),{}),replace_stale=False,path_limit=_DEFAULT,
          mount_game=None):
 """Stage the verified inventory while the caller owns any stable slot.

 mount_game is the menu destination for a separate fallback preparation. Only its path is used here.

 additive=True is for a match prepared while the in-game menu runs its game from the slot
 (open_menu_game): only the match's map files are added. Nothing is removed, the executable and the
 game's own files are not touched, and a file that is already there must have the same bytes.
 replace_stale=True (additive only) is for a menu whose last match has returned home: a community file with
 other bytes is replaced instead of refused, and one the game still holds open raises OpenAssetLocked.
 objective_copies=True keeps downloaded map objectives beside the session, as the menu's home map does."""
 if path_limit is _DEFAULT:
  from content_paths import WINDOWS_PATH_LIMIT
  path_limit=WINDOWS_PATH_LIMIT if os.name=='nt' else None
 if additive and not stable:raise ValueError('Maps can only be added to the kept game.')
 if replace_stale and not additive:raise ValueError('Only maps added to the menu\'s game replace stale files.')
 root=Path(root).resolve(strict=True);source=Path(source).resolve(strict=True);workspace=Path(workspace).resolve(strict=True)
 if workspace==source or source in workspace.parents:raise ValueError('Client workspace must be outside the original game.')
 package_path=root/'package-manifest.json'
 package_sha=digest(package_path)
 selected_inputs = [entry['path'] for entry in package['files']
                    if map_overlay is None or not entry['path'].startswith('content/')]
 if map_overlay is not None:
  selected_inputs.extend(bundled for _, bundled, _ in map_overlay if bundled is not None)
 package_ids=_stamps(root,list(dict.fromkeys([*selected_inputs,'package-manifest.json'])))
 source_ids={entry['path']:list(original_identities[entry['path']])for entry in original['files']}
 _check_stamps(source,source_ids)
 prior={}
 played={}  # {map id: time last prepared}, so a start keeps the most recently played maps first
 objective_cache=not objective_copies
 if stable:
  run,game=stable.lobby,stable.game
  if additive:
   existing={}
   if os.path.lexists(stable.ready):
    prior=_prior_bulk(stable.ready,emit,played)
    # No earlier descriptor stays valid. The record of unchanged game files does: nothing here rewrites one.
    _replace_record(stable.ready,{'bulk':prior,'played':played})
  else:
   stable.check_idle()
   existing=_game_files(game)
   if os.path.lexists(stable.ready):
    prior=_prior_bulk(stable.ready,emit,played)
    stable.ready.unlink()  # Any partial update invalidates every previous descriptor.
  previous=None
  if os.path.lexists(run):
   previous=_previous_events(staged_session(workspace,run,package=root))
   shutil.rmtree(run)
  run.mkdir()
  if previous is not None:
   (run/PREVIOUS_EVENTS).write_bytes(previous)
 else:
  run=workspace/('client-'+uuid.uuid4().hex[:12]);run.mkdir()
  game=run/'game'
  game.mkdir()
 emit('Session: '+str(run))
 cache=cache_factory(workspace/'asset-cache')
 jobs=[]
 runtimes=[]
 for item in original['files']:
  rel=_relative(item['path']);src=_member(source,item['path']);dst=game/rel
  if list(identity(src))!=source_ids[item['path']]:raise ValueError('Original changed during client preparation.')
  if additive:continue
  dst.parent.mkdir(parents=True,exist_ok=True)
  if rel!=EXECUTABLE:jobs.append((src,dst,item['sha256'],item['bytes'],source_ids[item['path']]))
 for item in package['files']:
  name=item['path']
  if name.startswith('runtime/'):
   if not additive:runtimes.append((_member(root,name),game/REL/_relative(name[len('runtime/'):]),item['sha256']))
  elif name.startswith(ADDITIVE_CONTENT if additive else 'content/') and map_overlay is None:
   jobs.append((_member(root,name),game/'Topaz/Content'/_relative(name[len('content/'):]),item['sha256'],item['bytes'],None))
 map_objectives=[]
 if minimap is not None:
  if map_overlay is None or len(catalog)!=1:raise ValueError('Minimap metadata requires a selected map session.')
  minimap=minimap_payload(next(iter(catalog)),minimap)
 image=minimap['image'] if minimap is not None else None
 # FIX(map-sounds-staged-apart) T3BackEndServer#657: the map's sounds.json is staged beside the session as
 # map-sounds.json and recorded as map_sounds, never as map objectives (the launcher takes one objectives file per
 # map). A copy that fails or differs drops only the sounds; the map still plays.
 # Depends on: map_sync.overlay listing the sounds row as lua/<id>/sounds.json (map_sync_contract.sounds_row).
 sounds_path='lua/'+next(iter(catalog))+'/'+SOUNDS_FILE if map_overlay is not None and len(catalog)==1 else None
 map_sounds=None
 if map_overlay is not None:
  for item,bundled,download in map_overlay:
   name=item['path']
   if name==sounds_path and bundled is None:
    target=run/MAP_SOUNDS_STAGED
    try:
     _copy_private(_member(workspace,download.relative_to(workspace).as_posix()),target)
     if target.stat().st_size!=item['bytes'] or digest(target)!=item['sha256']:
      raise ValueError('Map sounds changed during preparation.')
     map_sounds=item
    except (OSError, ValueError) as exc:
     target.unlink(missing_ok=True)
     emit('MAP_SOUNDS_NOT_STAGED|reason='+type(exc).__name__)
    continue
   if item==image:
    target=run/'minimap.png'
    try:
     src=_member(workspace,download.relative_to(workspace).as_posix())
     _copy_private(src,target)
     if target.stat().st_size!=item['bytes'] or digest(target)!=item['sha256']:
      raise ValueError('Minimap graphic changed during preparation.')
     with target.open('rb') as stream:png_dimensions(stream.read(33))
    except (OSError, ValueError):
     target.unlink(missing_ok=True)
     minimap['image']=None
    continue
   if name.startswith('lua/') and not OBJECTIVES_ROW.fullmatch(name):
    # Only lua/<id>/objectives.lua is a map objective: any other optional map file is left out, named once, so a
    # new one can never join the objectives list and stop the map (T3FrontEndClient#807).
    emit('MAP_FILE_NOT_STAGED|path='+name[:200])
    continue
   src=_member(root,bundled) if bundled is not None else _member(workspace,download.relative_to(workspace).as_posix())
   if name.startswith('lua/'):
    if stable and objective_cache:
     from map_sync import cache_path
     expected=cache_path(workspace,item['sha256']+'.asset',session=session_map_cache)
     if bundled is not None or src!=expected:
      raise ValueError('Prepared map objectives must use the shared download cache: '+name)
    else:
     target=run/'downloaded-objectives'/_relative(name)
     target.parent.mkdir(parents=True,exist_ok=True)
     _copy_private(src,target)
     if target.stat().st_size!=item['bytes'] or digest(target)!=item['sha256']:
      raise ValueError('Prepared map objectives differ: '+name)
    map_objectives.append(item)
    continue
   # A running menu game takes a match's map files and nothing else, as its mount step always did.
   if additive and not name.startswith(ADDITIVE_CONTENT):continue
   jobs.append((src,game/'Topaz/Content'/_relative(name[len('content/'):]),item['sha256'],item['bytes'],None))
 # FIX(menu-fallback-mount-paths) #1151: check both copies before accepting any part of a pack.
 # Depends on: RetailSession.mount_match linking only STALE_REPLACEABLE files from the fallback game.
 def destinations(paths):
  if mount_game is None or path_limit is None:return paths
  relative=(path.relative_to(game) for path in paths)
  return paths+[mount_game/name for name in relative if name.as_posix().startswith(STALE_REPLACEABLE)]

 # Downloaded sound packs (T3BackEndServer#117): cooked files beside the game content, each pack.json beside
 # the session for the sound catalog. A pack never displaces a packaged or map file.
 staged_packs=[]
 taken={os.path.normcase(str(job[1])) for job in jobs}
 # FIX(sound-pack-never-blocks-join) T3BackEndServer#1424: a downloaded sound pack whose files can't be placed (a
 # path over Windows' limit in this game folder) is left out as a whole, its pack.json too, with one line; the
 # join goes on with retail sounds. Only the sounds are lost, never the match.
 # Depends on: _placement counting the temporary name _replace_owned uses; path_limit
 # being Windows' limit on Windows; sound pack rows naming content/Community/SoundPacks/<set>/<type>/ or
 # sound-packs/<set>-<type>/pack.json (sound_packs.stage_rows).
 by_sound_pack={}
 for item,cached in sound_packs:
  name=item['path']
  found=(re.fullmatch(r'content/Community/SoundPacks/([A-Z0-9]{2})/(ENV|MUS)/.+',name)
         or re.fullmatch(r'sound-packs/([A-Z0-9]{2})-(ENV|MUS)/pack\.json',name))
  if not found:raise ValueError('Unexpected sound pack file: '+name)
  by_sound_pack.setdefault(found[1]+'-'+found[2],[]).append((item,cached))
 for pack,items in sorted(by_sound_pack.items()):
  placed=[game/'Topaz/Content'/_relative(item['path'][len('content/'):]) for item,_ in items
          if item['path'].startswith('content/')]
  if (length:=_too_long(destinations(placed),path_limit)):
   emit('SOUND_PACK_NOT_STAGED|id='+pack+'|reason=path_too_long|length='+str(length)+'|limit='+str(path_limit))
   continue
  for item,cached in items:
   name=item['path']
   src=_member(workspace,Path(cached).resolve(strict=True).relative_to(workspace).as_posix())
   if name.startswith('content/'):
    dst=game/'Topaz/Content'/_relative(name[len('content/'):])
    if os.path.normcase(str(dst)) in taken:continue
    taken.add(os.path.normcase(str(dst)))
    jobs.append((src,dst,item['sha256'],item['bytes'],None))
   else:
    target=run/_relative(name)
    target.parent.mkdir(parents=True,exist_ok=True)
    _copy_private(src,target)
    if target.stat().st_size!=item['bytes'] or digest(target)!=item['sha256']:
     raise ValueError('Prepared sound pack descriptor differs: '+name)
    staged_packs.append(dict(item))
 # Installed asset pack models (#614): cooked files beside the game content, as sound packs. The descriptor records
 # each staged pack version, and the client draws a model only when that is the announced version.
 # FIX(asset-pack-model-version-match) #614
 # Depends on: asset_packs.staged_model_rows naming only content/Community/AssetPacks/ files, and client_entry passing
 # this record's asset_pack_models to asset_packs.match_rows as staged.
 model_rows,model_versions=asset_pack_models
 staged_models,by_pack={},{}
 for item,cached in model_rows:
  parts=item['path'].split('/')
  if len(parts)<6 or parts[:3]!=['content','Community','AssetPacks']:raise ValueError('Unexpected asset pack file: '+item['path'])
  by_pack.setdefault(parts[3]+'-'+parts[4],[]).append((item,cached))
 for pack,items in sorted(by_pack.items()):
  if pack not in model_versions:continue
  planned=[]
  for item,cached in items:
   src=_member(workspace,Path(cached).resolve(strict=True).relative_to(workspace).as_posix())
   dst=game/'Topaz/Content'/_relative(item['path'][len('content/'):])
   planned.append((src,dst,item['sha256'],item['bytes'],None))
  keys={os.path.normcase(str(job[1])) for job in planned}
  if keys&taken or len(keys)!=len(planned):
   emit('ASSET_PACK_MODEL_NOT_STAGED|id='+pack+'|reason=a model file would displace another file')
   continue  # that pack draws retail; the join goes on
  # FIX(asset-pack-model-path-limit) T3BackEndServer#1424: a model pack with a path over Windows' limit in this game
  # folder draws retail, as a displaced one does; the join goes on.
  # Depends on: content_paths.placed_length; path_limit being Windows' limit on Windows.
  if (length:=_too_long(destinations([job[1] for job in planned]),path_limit)):
   emit('ASSET_PACK_MODEL_NOT_STAGED|id='+pack+'|reason=path_too_long|length='+str(length)+'|limit='+str(path_limit))
   continue
  taken|=keys
  jobs.extend(planned)
  staged_models[pack]=model_versions[pack]
  emit('ASSET_PACK_MODEL_STAGED|id='+pack+'|version='+model_versions[pack]+'|files='+str(len(planned)))
 exe=game/EXECUTABLE
 required=[*(() if additive else (exe,)),*[job[1] for job in jobs],*[job[1] for job in runtimes]]
 wanted={os.path.normcase(str(path)) for path in required}
 if len(required)!=len(wanted):raise ValueError('Game preparation inventories overlap.')
 # FIX(map-path-limit-plain-error) T3BackEndServer#1424: a map or game file that can't be placed in this game folder
 # stops the join before anything is copied, naming the file, instead of a Windows error halfway through.
 # Depends on: content_paths.placed_length; sound and model packs filtered out above (they are left out, not refused).
 checked=destinations([job[1] for job in jobs])
 if (length:=_too_long(checked,path_limit)):
  longest=max(checked,key=lambda path:_placement(path,path_limit)[0])
  name=longest.relative_to(game if longest.is_relative_to(game) else mount_game).as_posix()
  raise ValueError('A map file path is too long for Windows in this game folder ('+str(length)+' characters, limit '
                   +str(path_limit)+'): '+name)
 if stable:
  kept_maps,kept_ids={},set()
  if not additive:
   try:
    from map_sync import installed_map_files
    installed=installed_map_files(workspace)
   except (OSError,ValueError):
    installed=[]  # nothing known to be installed: nothing is kept
   kept_maps,dropped,over,kept_ids=_kept_map_files(existing,wanted,prior,installed,played)
   if over:emit('CLIENT_PREPARATION_MAPS_NOT_KEPT|limit|'+','.join(over)[:2000])
   emit('CLIENT_PREPARATION_KEPT_MAPS|'+str(len(kept_maps))+''.join('|'+reason+'='+str(count)
                                                                    for reason,count in dropped.items()))
  # Remove only unexpected files in the owned game tree, including prior per-run Lua.
  for name,path in existing.items():
   if os.path.normcase(str(path)) not in wanted and name not in kept_maps:path.unlink()
  wanted|={os.path.normcase(str(game/name)) for name in kept_maps}
 if additive:
  # The menu staged and verified this executable when it took the slot; it is running now.
  exe_sha=_patched_digest(_member(source,EXECUTABLE.as_posix()),original['executable_sha256'],patches)
 else:
  exe_sha=_stage_executable(_member(source,EXECUTABLE.as_posix()),exe,original['executable_sha256'],patches,stable)
 for src,dst,expected in runtimes:
  dst.parent.mkdir(parents=True,exist_ok=True)
  if stable and dst.is_file() and dst.stat().st_nlink==1 and digest(dst)==expected:continue
  def populate(path,created=None):
   _copy_private(src,path,created)
   if digest(path)!=expected:raise ValueError('Prepared runtime copy differs: '+str(dst))
  if stable:_replace_owned(dst,populate)
  else:populate(dst)
 def stage_bulk(job):
  src,dst,expected,size,source_identity=job
  name=dst.relative_to(game).as_posix()
  if stable and dst.is_file() and prior.get(name)==[expected,list(identity(dst))]:return True
  def populate(path,created=None):
   cache.stage(src,path,expected_sha256=expected,expected_bytes=size,expected_source_identity=source_identity,
               on_created=created)
  if additive and os.path.lexists(dst):
   if _member(game,name).is_file() and digest(dst)==expected:return True
   if not replace_stale or not name.startswith(STALE_REPLACEABLE):raise ValueError(STALE_REFUSED)
   # FIX(menu-stale-community-files) #663
   # Depends on: RetailSession.join passing replace_stale only after the last match returned home (no match running).
   _replace_open(dst,populate,path_limit=path_limit)
   return False
  if stable:
   dst.parent.mkdir(parents=True,exist_ok=True)
   _replace_owned(dst,populate,path_limit=path_limit)
  else:populate(dst)
 # Bound metadata I/O to four workers. All work finishes (including on an
 # error) before the original input/output guards can publish a descriptor.
 emit('CLIENT_PREPARATION_PROGRESS|0/'+str(len(jobs)))
 with ThreadPoolExecutor(max_workers=4,thread_name_prefix='client-file-stage')as pool:
  kept_files=0
  for done,kept in enumerate(pool.map(stage_bulk,jobs),1):
   kept_files+=bool(kept)
   if done%128==0 or done==len(jobs):emit('CLIENT_PREPARATION_PROGRESS|'+str(done)+'/'+str(len(jobs)))
 if stable:emit('CLIENT_PREPARATION_KEPT|'+str(kept_files)+'/'+str(len(jobs))+'|'+str(game))
 _check_stamps(root,package_ids);_check_stamps(source,source_ids)
 if digest(package_path)!=package_sha:raise ValueError('Package manifest changed during client preparation.')
 if additive:
  # The running game writes its own files here, so only this match's files are recorded and checked.
  output_names=sorted(job[1].relative_to(game).as_posix() for job in jobs)
 else:
  output_names=sorted(_game_files(game))
  if {os.path.normcase(str(game/name)) for name in output_names}!=wanted:
   raise ValueError('Prepared game file inventory changed.')
 # A match on a map that ships with the game adds no files to the menu's running game.
 outputs=_stamps(game,output_names) if output_names or not additive else {}
 record={'format':1,'contract':CONTRACT,'created_at':time.time(),'root':str(root),'source':str(source),'workspace':str(workspace),
         'run':str(run),'package_manifest_sha256':package_sha,'package_inputs':package_ids,'source_inputs':source_ids,
         'game_outputs':outputs,'catalog':catalog,'verification':verification,'private_executable_sha256':exe_sha,
         'bulk_stage':cache.snapshot(),'native_started':False,'profile_created':False}
 if custom_maps:record['custom_maps']=custom_maps
 if objectives_downloaded:record['map_objectives']=map_objectives
 if minimap is not None:record['map_minimap']=minimap
 if map_sounds is not None:record['map_sounds']=map_sounds
 if staged_packs:record['sound_packs']=staged_packs
 record['asset_pack_models']=staged_models
 if stable:
  record['stable_game']=str(game)
  record['generation']=uuid.uuid4().hex
  if additive:record['additive']=True
  if objectives_downloaded and objective_cache:
   record['map_objective_cache']=True
   if session_map_cache:record['map_objective_session_cache']=True
 path=run/'prepared.json'
 _replace_record(path,record)
 sha=digest(path)
 if stable:
  bulk={dst.relative_to(game).as_posix():[expected,outputs[dst.relative_to(game).as_posix()]]for _,dst,expected,_,_ in jobs}
  if additive:bulk={**prior,**bulk}
  else:bulk={**{name:[record[0],outputs[name]] for name,record in kept_maps.items()},**bulk}
  now=time.time()
  last=max(played,key=lambda map_id:_played_time(played,map_id),default=None)
  played={**{map_id:when for map_id,when in played.items() if additive or map_id in kept_ids},**dict.fromkeys(catalog,now)}
  if additive:
   own={dst.relative_to(game).as_posix() for _,dst,_,_,_ in jobs}
   overhead=len(json.dumps({'run':str(run),'bulk':{},'descriptor_sha256':sha,'played':played},indent=2))
   bulk,trimmed=_bounded_bulk(bulk,own,played,{*catalog,*([last] if last is not None else [])},workspace,overhead)
   if trimmed:
    played={map_id:when for map_id,when in played.items() if map_id not in trimmed}
    emit('CLIENT_PREPARATION_RECORD_TRIMMED|'+','.join(trimmed)[:2000])
  _replace_record(stable.ready,{'run':str(run),'bulk':bulk,'descriptor_sha256':sha,'played':played})
 emit('BULK_STAGE_SUMMARY|'+json.dumps(cache.snapshot(),separators=(',',':')))
 result={'path':str(path),'sha256':sha}
 emit('CLIENT_PREPARED|'+json.dumps(result,separators=(',',':')))
 return result


# Each match recreates the kept client's session folder, which held the last match's events (#538).
PREVIOUS_EVENTS='events-prev.txt'
PREVIOUS_EVENTS_LIMIT=1048576


def _previous_events(run):
    """The finished match's client events, kept across the next preparation: the last 1 MiB of a regular file."""
    path=run/'events.txt'
    if path.is_symlink() or path.is_junction() or not path.is_file():
        return None
    with path.open('rb') as stream:
        size=os.fstat(stream.fileno()).st_size
        stream.seek(max(0,size-PREVIOUS_EVENTS_LIMIT))
        return stream.read(PREVIOUS_EVENTS_LIMIT)


def _staged_session_path(workspace, path, package):
    run = Path(path)
    legacy = re.fullmatch(r'client-[0-9a-f]{12}', run.name)
    lobby = package is not None and run == stable_lobby_path(workspace, package)
    if run.parent != workspace or not (legacy or lobby):
        raise ValueError('Unexpected staged client session.')
    return run


def staged_session(workspace, path, *, package=None):
    """Accept only an immediate, real client session directory."""
    workspace = Path(workspace).resolve(strict=True)
    run = _staged_session_path(workspace, path, package)
    if run.is_symlink() or run.is_junction() or run.resolve(strict=True) != run or not run.is_dir():
        raise ValueError('Unexpected staged client session.')
    return run


def remove_staged_game(workspace, run):
    """Reclaim the owned payload after callers confirm that it is inactive."""
    run = staged_session(workspace, run)
    game = run / 'game'
    if game.is_symlink() or game.is_junction():
        raise ValueError('The staged game directory is a link.')
    deadline = time.monotonic() + 5
    while game.exists():
        if game.resolve(strict=True) != game or not game.is_dir():
            raise ValueError('The staged game escaped its session directory.')
        try:
            shutil.rmtree(game)
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            # Never change attributes on files that can be hardlinked to Steam.
            time.sleep(.25)
    (run / 'minimap.png').unlink(missing_ok=True)
    (run / MAP_SOUNDS_STAGED).unlink(missing_ok=True)


def _folder_bytes(folder):
    """(bytes in files, bytes only this folder holds). A file linked from elsewhere frees nothing."""
    total = own = 0
    for directory, _, files in os.walk(folder):
        for name in files:
            try:
                info = os.lstat(os.path.join(directory, name))
            except OSError:
                continue
            total += info.st_size
            if info.st_nlink == 1:
                own += info.st_size
    return total, own


def gigabytes(count):
    return f'{count / 1e9:.1f} GB' if count >= 5e7 else f'{count / 1e6:.0f} MB'


def remove_per_run_games(workspace, emit=print):
    """Reclaim the games that earlier Starters staged once per menu start (client-<id>/game, #394).

    Only the in-game menu staged that way, and every menu holds the native resource gate while its game
    runs. The caller holds that gate, so none of these is in use. A folder with a session record belongs
    to a classic match and is left for tools/cleanup_client_sessions.py. Each removal is logged with its
    size. Returns the number removed."""
    workspace = Path(workspace).resolve(strict=True)
    removed = freed = 0
    try:
        runs = sorted(path for path in workspace.iterdir() if re.fullmatch(r'client-[0-9a-f]{12}', path.name))
    except OSError:
        return 0
    for run in runs:
        try:
            game = run/'game'
            if not os.path.lexists(game) or os.path.lexists(run/'session.json'):
                continue
            staged_session(workspace, run)
            if game.is_symlink() or game.is_junction():
                continue
            total, own = _folder_bytes(game)
            remove_staged_game(workspace, run)
            removed += 1
            freed += own
            emit(f'Removed an old menu game folder: {game} ({gigabytes(total)} of files, {gigabytes(own)} freed'
                 + ('; the rest is shared with other folders).' if own < total else ').'))
        except (OSError, ValueError) as exc:
            # One locked folder ends this pass, so a start never waits on more than one. The next start retries.
            emit(f'CLIENT_STORAGE_CLEANUP_DEFERRED|{exc}')
            break
    if removed:
        emit(f'Removed {removed} old menu game folder(s) in all; {gigabytes(freed)} freed.')
    return removed


def logged_stage(lines):
    """Return the one explicit run announced by an owned launch or preparer.

    A CLIENT_MENU_FALLBACK line withdraws every session announced before it: the menu stage announced the
    open menu's folder, gave up, and the run then prepares (and announces) a folder of its own."""
    # FIX(menu-fallback-one-session) #649
    # Depends on: client_entry.menu_fallback printing CLIENT_MENU_FALLBACK| before the fallback stage announces
    # its own Session: line, and every fallback going through menu_fallback.
    runs = set()
    for line in lines:
        if line.startswith('CLIENT_MENU_FALLBACK|'):
            runs.clear()
        elif line.startswith('Session: '):
            runs.add(line[len('Session: '):])
    if len(runs) > 1:
        raise ValueError('The client Job reported more than one session.')
    return Path(runs.pop()) if runs else None


def empty_client_job(result):
    active = result.get('job_active_processes_after_cleanup', result.get('job_active_processes_at_parent_exit'))
    return type(active) is int and active == 0


def consume(root,source,workspace,descriptor,expected_sha,*,expected_map=None,expected_content_hash=None,clock=time.time,stable=None,
            additive=False):
 """Freshly validate a completed stage and claim it once before profile/native use.

 additive=True also accepts a preparation that added a match's maps to the menu's running game, and
 checks those files alone. Without it such a preparation is refused: its game inventory was not checked."""
 root=Path(root).resolve(strict=True);source=Path(source).resolve(strict=True);workspace=Path(workspace).resolve(strict=True)
 path=Path(descriptor).absolute()
 if path.name!='prepared.json':
  raise ValueError('Unexpected prepared client descriptor path.')
 staged_session(workspace,path.parent,package=root)
 if path.resolve(strict=True)!=path or path.is_symlink()or path.is_junction():raise ValueError('Prepared client descriptor escaped its owner.')
 before=identity(path)
 with path.open('rb')as stream:raw=stream.read(MAX_DESCRIPTOR_BYTES+1)
 if (not isinstance(expected_sha,str)or re.fullmatch('[0-9a-f]{64}',expected_sha)is None or len(raw)>MAX_DESCRIPTOR_BYTES
     or identity(path)!=before or hashlib.sha256(raw).hexdigest()!=expected_sha):raise ValueError('Prepared descriptor changed after preparation.')
 record=json.loads(raw)
 if not isinstance(record,dict)or record.get('format')!=1 or record.get('contract')!=CONTRACT:raise ValueError('Unknown prepared client contract.')
 if any(record.get(key)!=str(value)for key,value in (('root',root),('source',source),('workspace',workspace),('run',path.parent))):
  raise ValueError('Prepared client belongs to a different installation or package.')
 created=record.get('created_at')
 if type(created)not in(int,float)or not 0<=clock()-created<MAX_AGE_SECONDS:raise ValueError('Prepared client expired; prepare it again.')
 if record.get('native_started')is not False or record.get('profile_created')is not False:raise ValueError('Preparation must not start a native game or profile.')
 package_path=root/'package-manifest.json'
 if digest(package_path)!=record['package_manifest_sha256']:raise ValueError('Client was updated after preparation.')
 _check_stamps(root,record['package_inputs']);_check_stamps(source,record['source_inputs'])
 if 'stable_game' in record:
  ready=_read_json(stable.ready) if stable is not None and stable.ready.is_file() else {}
  if (stable is None or record['stable_game']!=str(stable.game) or ready.get('run')!=str(path.parent)
      or (path.parent==stable.lobby and ready.get('descriptor_sha256')!=expected_sha)):
   raise ValueError('Prepared stable game was replaced; prepare the client again.')
  game=stable.game
 else:game=path.parent/'game'
 added=record.get('additive') is True
 if added and not (additive and 'stable_game' in record):
  raise ValueError('This match was prepared for the open in-game menu; prepare it again.')
 # A match on a map that ships with the game adds no files to the menu's running game.
 if record['game_outputs'] or not added:_check_stamps(game,record['game_outputs'])
 if not added:
  actual=set(_game_files(game))
  if actual!=set(record['game_outputs']):raise ValueError('Prepared game file inventory changed.')
 if expected_map is not None and record['catalog'].get(expected_map)!=expected_content_hash:
  raise ValueError('Your map files do not match this match. Update the community client.')
 # Winning the exclusive file is the capability transfer. Any failed join after
 # this point leaves the stage spent; a future join creates a new preparation.
 _write(path.parent/'claimed.json',{'descriptor_sha256':expected_sha,'claim':uuid.uuid4().hex,'claimed_at':clock()})
 return record
