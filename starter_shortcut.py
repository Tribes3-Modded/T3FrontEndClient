"""Offer once to put a Phoenix Rising shortcut on the desktop, with the v3 icon (T3FrontEndClient#166).

A .bat file cannot carry an icon and an unsigned launcher EXE trips antivirus, so the Starter offers a plain
Windows shortcut (.lnk) made by Windows' own shortcut service. It starts the base Starter's own Python on its
entry script, so no console window flashes, and the base Starter then starts whichever release is selected.
The answer is remembered in the player's Starter profile, so the offer appears once per install.
"""
import json
import os
import subprocess
from pathlib import Path

NAME = 'Phoenix Rising.lnk'
ICON = Path('branding') / 'icons' / 'phoenix_rising_client_v3.ico'
ENTRY = 'clan_wars_windows.pyw'
ANSWERS = 'desktop-shortcut.json'

# Windows' shortcut service, driven through PowerShell. Paths arrive as environment variables, never pasted
# into the script text, so no path can change what the script does.
SCRIPT = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:T3_LINK); "
          "$s.TargetPath = $env:T3_TARGET; $s.Arguments = $env:T3_ARGUMENTS; "
          "$s.WorkingDirectory = $env:T3_FOLDER; $s.IconLocation = $env:T3_ICON + ',0'; "
          "$s.Description = 'Phoenix Rising (TRIBES 3 community edition)'; $s.Save()")


def desktop_folder():
    """The player's desktop (OneDrive can move it; Windows' known folder wins over the profile path)."""
    try:
        import ctypes
        from ctypes import wintypes
        buffer = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buffer) == 0 and buffer.value:
            return Path(buffer.value)  # CSIDL_DESKTOPDIRECTORY
    except (AttributeError, OSError):
        pass
    return Path.home() / 'Desktop'


def _answers(profile):
    try:
        return json.loads((Path(profile) / ANSWERS).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def should_offer(root, profile, desktop):
    """Offer only from a base Starter installed from a release, once per install, when no shortcut is there."""
    from release_installs import built_as_release, is_release_copy
    root = Path(root).resolve()
    if os.name != 'nt' or is_release_copy(root) or not built_as_release(root):
        return False
    if (Path(desktop) / NAME).exists():
        return False
    return str(root).lower() not in _answers(profile)


def remember(root, profile, answer):
    answers = _answers(profile)
    answers[str(Path(root).resolve()).lower()] = bool(answer)
    Path(profile).mkdir(parents=True, exist_ok=True)
    (Path(profile) / ANSWERS).write_text(json.dumps(answers, indent=1), encoding='utf-8')


def shortcut_fields(root, desktop):
    """What the shortcut holds: this install's own Python on its entry script, with the v3 icon."""
    root = Path(root).resolve()
    return {'T3_LINK': str(Path(desktop) / NAME), 'T3_TARGET': str(root / 'python' / 'pythonw.exe'),
            'T3_ARGUMENTS': f'-B "{root / ENTRY}"', 'T3_FOLDER': str(root), 'T3_ICON': str(root / ICON)}


def create(root, desktop, *, run=subprocess.run):
    fields = shortcut_fields(root, desktop)
    if not Path(fields['T3_TARGET']).is_file() or not Path(fields['T3_ICON']).is_file():
        raise OSError('This Starter is missing its Python or icon; reinstall it from the release ZIP.')
    result = run(['powershell', '-NoProfile', '-NonInteractive', '-Command', SCRIPT],
                 env=dict(os.environ, **fields), capture_output=True, text=True, timeout=30,
                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode != 0 or not Path(fields['T3_LINK']).is_file():
        raise OSError('Windows did not create the shortcut: ' + (result.stderr or '').strip()[:300])
    return Path(fields['T3_LINK'])
