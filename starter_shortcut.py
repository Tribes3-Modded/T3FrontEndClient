"""Offer once to put a Phoenix Rising shortcut on the desktop, with the v3 icon (T3FrontEndClient#166).

A .bat file cannot carry an icon and an unsigned launcher EXE trips antivirus, so the Starter offers a plain
Windows shortcut (.lnk) made by Windows' own shortcut service. It starts the base Starter's own Python on its
entry script, so no console window flashes, and the base Starter then starts whichever release is selected.
The answer is remembered in the player's Starter profile, so the offer appears once per install.

One install gets two shortcuts: "Phoenix Rising" passes ``--channel stable`` and "Phoenix Rising (Test)" passes
``--channel test``, so each starts its own channel's servers and release for that launch only
(release_channel.shortcut_folder); the Stable/Beta choice in Settings is not changed. Both point at
the base Starter, which every release keeps, so a later update never breaks them. A base Starter from before
the channel argument gets the single shortcut without an argument, as before.
"""
import json
import os
import stat
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

SHORTCUTS = {'stable': 'Phoenix Rising.lnk', 'test': 'Phoenix Rising (Test).lnk'}
NAME = SHORTCUTS['stable']
DESCRIPTIONS = {'stable': 'Phoenix Rising (TRIBES 3 community edition): production servers',
                'test': 'Phoenix Rising (TRIBES 3 community edition): test servers'}
ICON = Path('branding') / 'icons' / 'phoenix_rising_client_v3.ico'
FOLDER_ICON = ICON.with_name('phoenix_rising_folder_v3.ico')
ENTRY = 'clan_wars_windows.pyw'
ANSWERS = 'desktop-shortcut.json'

# Windows' shortcut service, driven through PowerShell. Paths arrive as environment variables, never pasted
# into the script text, so no path can change what the script does.
SCRIPT = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:T3_LINK); "
          "$s.TargetPath = $env:T3_TARGET; $s.Arguments = $env:T3_ARGUMENTS; "
          "$s.WorkingDirectory = $env:T3_FOLDER; $s.IconLocation = $env:T3_ICON + ',0'; "
          "$s.Description = $env:T3_DESCRIPTION; $s.Save()")


def apply_install_folder_icon(root):
    """Give the extracted Windows Starter base its v3 folder icon."""
    if os.name != 'nt':
        return False
    from release_installs import InstallError, base_folder, built_as_release
    try:
        base = base_folder(root)
    except InstallError:
        return False
    if (base.name.casefold() != 'client files' or not built_as_release(base)
            or not (base / FOLDER_ICON).is_file()):
        return False

    import ctypes
    ini = base / 'desktop.ini'
    resource = str(FOLDER_ICON)
    contents = f'[.ShellClassInfo]\r\nIconResource={resource},0\r\n'.encode('utf-16')
    if not ini.exists() and not ini.is_symlink():
        # Windows rename is atomic and refuses to replace another launcher's or the player's file.
        with TemporaryDirectory(prefix='.folder-icon-', dir=base) as scratch:
            pending = Path(scratch) / ini.name
            pending.write_bytes(contents)
            try:
                pending.rename(ini)
            except FileExistsError:
                pass
    if ini.is_symlink():
        return False
    with ini.open('rb') as stream:
        if stream.read(len(contents) + 1) != contents:
            return False

    hidden_system = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
    attributes = ini.stat().st_file_attributes
    changed = (attributes & hidden_system) != hidden_system
    if changed and not ctypes.windll.kernel32.SetFileAttributesW(
            ctypes.c_wchar_p(str(ini)), (attributes & ~stat.FILE_ATTRIBUTE_NORMAL) | hidden_system):
        raise ctypes.WinError()
    if not base.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
        if not ctypes.windll.shlwapi.PathMakeSystemFolderW(ctypes.c_wchar_p(str(base))):
            raise OSError('Windows could not enable the Starter folder icon.')
        changed = True
    # Refresh Explorer's cached icon without waiting for its window.
    if changed:
        ctypes.windll.shell32.SHChangeNotify(0x2000, 0x2005, ctypes.c_wchar_p(str(base)), None)
    return True


def _shell_folder(folder_id):
    try:
        import ctypes
        from ctypes import wintypes
        buffer = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        if ctypes.windll.shell32.SHGetFolderPathW(None, folder_id, None, 0, buffer) == 0 and buffer.value:
            return Path(buffer.value)
    except (AttributeError, OSError):
        pass
    return None


def desktop_folder():
    """The player's desktop (OneDrive can move it; Windows' known folder wins over the profile path)."""
    return _shell_folder(0x0010) or Path.home() / 'Desktop'  # CSIDL_DESKTOPDIRECTORY


def start_menu_programs():
    """The current user's Start menu Programs folder, including redirected profiles."""
    programs = _shell_folder(0x0002)  # CSIDL_PROGRAMS
    if programs is not None:
        return programs
    appdata = Path(os.environ['APPDATA']) if os.environ.get('APPDATA') else Path.home() / 'AppData' / 'Roaming'
    return appdata / 'Microsoft' / 'Windows' / 'Start Menu' / 'Programs'


def _answers(profile):
    try:
        return json.loads((Path(profile) / ANSWERS).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def supports_channels(base):
    """True when this base Starter's entry understands --channel (the shortcuts point at the base)."""
    try:
        return b'channel_argument' in (Path(base) / ENTRY).read_bytes()
    except OSError:
        return False


def _base_with_channels(root):
    """The base install when its entry understands --channel, else None (an older or missing base)."""
    from release_installs import InstallError, base_folder
    try:
        base = base_folder(root)
    except (InstallError, OSError):
        return None
    return base if supports_channels(base) else None


def _key(root):
    """The answer key: the base install, plus '|channels' for the Stable and Test pair."""
    base = _base_with_channels(root)
    return str(base).lower() + '|channels' if base is not None else str(Path(root).resolve()).lower()


# FIX(shortcut-asked-once) T3FrontEndClient#1100: the question comes once per player. Any answer saved in the player's
# profile, from any install folder or an earlier Starter, counts, so a test kit, a new folder or an update never asks
# again; Settings keeps the shortcut buttons for later. Depends on: remember() writing to the player's profile folder
# (LOCALAPPDATA, one per Windows user); offer_desktop_shortcut calling should_offer first.
def should_offer(root, profile, desktop):
    """Offer once per player, from a Starter installed from a release, when a shortcut is missing.

    With a base Starter that understands --channel the offer is the Stable and Test pair, made from the base or
    any of its releases. An older base gets the single shortcut, offered only from the base itself."""
    from release_installs import built_as_release, is_release_copy
    root = Path(root).resolve()
    if os.name != 'nt' or not built_as_release(root) or _answers(profile):
        return False
    if _base_with_channels(root) is not None:
        names = SHORTCUTS.values()
    elif is_release_copy(root):
        return False
    else:
        names = (NAME,)
    if all((Path(desktop) / name).exists() for name in names):
        return False
    return True


def remember(root, profile, answer):
    answers = _answers(profile)
    answers[_key(Path(root).resolve())] = bool(answer)
    Path(profile).mkdir(parents=True, exist_ok=True)
    target = Path(profile) / ANSWERS
    pending = target.with_name(f'{target.name}.{os.getpid()}.tmp')
    try:
        # Temporary, fsync, then replace: a crash keeps the old answers instead of an empty file (#427).
        with pending.open('wb') as stream:
            stream.write(json.dumps(answers, indent=1).encode('utf-8'))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, target)
    finally:
        pending.unlink(missing_ok=True)


def channels(root):
    """The shortcuts to make: ('stable', 'test'), or (None,) for one plain shortcut on an older base."""
    return tuple(SHORTCUTS) if _base_with_channels(root) is not None else (None,)


def shortcut_fields(root, desktop, channel=None):
    """What a shortcut holds: the base install's own Python on its entry script, with the v3 icon."""
    base = _base_with_channels(root) if channel else None
    base = base if base is not None else Path(root).resolve()
    arguments = f'-B "{base / ENTRY}"' + (f' --channel {channel}' if channel else '')
    return {'T3_LINK': str(Path(desktop) / SHORTCUTS.get(channel, NAME)),
            'T3_TARGET': str(base / 'python' / 'pythonw.exe'), 'T3_ARGUMENTS': arguments,
            'T3_FOLDER': str(base), 'T3_ICON': str(base / ICON),
            'T3_DESCRIPTION': DESCRIPTIONS.get(channel, 'Phoenix Rising (TRIBES 3 community edition)')}


def create(root, desktop, *, channel=None, run=subprocess.run):
    """Make (or replace) one shortcut; ``channel`` is 'stable', 'test' or None for no argument."""
    if channel is not None and channel not in SHORTCUTS:
        raise ValueError('Invalid release channel.')
    fields = shortcut_fields(root, desktop, channel)
    if not Path(fields['T3_TARGET']).is_file() or not Path(fields['T3_ICON']).is_file():
        raise OSError('This Starter is missing its Python or icon; reinstall it from the release ZIP.')
    result = run(['powershell', '-NoProfile', '-NonInteractive', '-Command', SCRIPT],
                 env=dict(os.environ, **fields), capture_output=True, text=True, timeout=30,
                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode != 0 or not Path(fields['T3_LINK']).is_file():
        raise OSError('Windows did not create the shortcut: ' + (result.stderr or '').strip()[:300])
    return Path(fields['T3_LINK'])


def create_all(root, desktop, *, run=subprocess.run):
    """The Stable and Test shortcuts (an earlier plain "Phoenix Rising" shortcut gains --channel stable)."""
    return [create(root, desktop, channel=channel, run=run) for channel in channels(root)]


def create_start_menu_shortcuts(root, *, programs=None, run=subprocess.run):
    """Create branded Start menu entries that keep launching the base Starter after an update."""
    from release_installs import base_folder, built_as_release
    if os.name != 'nt' or not built_as_release(root):
        raise OSError('Install the Windows Starter release to create Start menu shortcuts.')
    base = base_folder(root)
    destination = (Path(programs) if programs is not None else start_menu_programs()) / 'Phoenix Rising'
    destination.mkdir(parents=True, exist_ok=True)
    try:
        return create_all(base, destination, run=run)
    except subprocess.TimeoutExpired as error:
        raise OSError('Windows did not finish creating the Start menu shortcuts. Try again.') from error


def ranked_command(root, server=None):
    """Build the local command with the protocol URL as one trailing argument."""
    from server_group import SERVER_ID

    root = Path(root).resolve()
    python = root / 'python' / 'pythonw.exe'
    script = root / 'starter_shortcut.py'
    if not all(item.is_file() for item in (python, script, root / ENTRY)):
        raise ValueError('Enable this from an installed Windows Starter.')
    if server is not None and not SERVER_ID.fullmatch(server):
        raise ValueError('Choose a community server first.')
    return f'"{python}" -B "{script}" --discord-ranked' + (f' {server}' if server else '') + ' "%1"'


def enable_ranked_links(root, server=None):
    import winreg

    command = ranked_command(root, server)
    scheme = r'Software\Classes\phoenixranked'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, scheme) as key:
        winreg.SetValueEx(key, '', 0, winreg.REG_SZ, 'URL:Phoenix Rising Ranked')
        winreg.SetValueEx(key, 'URL Protocol', 0, winreg.REG_SZ, '')
        with winreg.CreateKey(key, r'shell\open\command') as action:
            winreg.SetValueEx(action, '', 0, winreg.REG_SZ, command)


# FIX(ranked-shortcut-handoff) #888 [MUST STAY ACTIVE]
# Depends on: the registered Windows shortcut passing the complete invitation.
def start_ranked(root, args):
    import runpy
    from release_installs import RECONNECT_SERVER_ENV, STARTER_PAGE_ENV

    import re
    ticket = None
    if args and args[-1].startswith('phoenixranked:'):
        match = re.fullmatch(r'phoenixranked://open(?:/([a-f0-9]{48}))?/?', args[-1])
        if not match:
            raise ValueError('Invalid Ranked invitation.')
        ticket = match.group(1)
        args = args[:-1]
    if len(args) not in (1, 2) or args[0] != '--discord-ranked':
        raise ValueError('Invalid Ranked shortcut.')
    server = args[1] if len(args) == 2 else None
    ranked_command(root, server)
    if server:
        os.environ[RECONNECT_SERVER_ENV] = server
    if ticket:
        os.environ['PHOENIX_RANKED_INVITE'] = ticket
    os.environ[STARTER_PAGE_ENV] = 'ranked'
    os.chdir(root)
    runpy.run_path(str(root / ENTRY), run_name='__main__')


if __name__ == '__main__':
    import sys
    start_ranked(Path(__file__).resolve().parent, sys.argv[1:])
