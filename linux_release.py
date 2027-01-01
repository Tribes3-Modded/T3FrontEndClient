"""Verified, side-by-side releases for the native Linux Starter."""
import json
import os
from pathlib import Path
import tempfile

from release_channel import LAUNCH_ENV, checked, github_listing, newest_tag
from release_contract import RELEASE_FILE, asset_url, parse_tag, read_release_file, version_key
from release_installs import (
    InstallError, MAX_RECORD, OBJECTS, RELEASES, RESERVE_BYTES, _get, _installed_release_is_intact,
    install_into, store_fetch,
)

STORE = '.phoenix-linux-releases'
SELECTION = 'selection.json'
INSTALL_CHANNEL = 'linux-install-v1'
CLIENT_ID = 'linux-starter'
INSTALL_RECORD = 'linux-starter-install.json'
ENTRY = 'Start Community Starter.sh'
SUPPORT = 'linux-support.json'
PLATFORM = 'linux-x86_64-native-starter-steam-proton'
NATIVE_FILES = (ENTRY, 'ubuntu_startup.py', 'ubuntu_starter.py', 'linux_release.py',
                'Linux Python.tar.gz', 'Linux Python.sha256')
INSTALL_FILES = (*NATIVE_FILES, SUPPORT, 'package-manifest.json')
LAUNCHER = 'Start Phoenix Rising Linux.sh'  # the installer's entry, in the base install
ICON = Path('branding') / 'icons' / 'phoenix_rising_client_v3.ico'
MENU_ENTRIES = {'stable': ('phoenix-rising.desktop', 'Phoenix Rising', 'production servers'),
                'test': ('phoenix-rising-test.desktop', 'Phoenix Rising (Test)', 'test servers')}
MENU_MARKER = 'menu-entries.json'


def base_folder(root):
    root = Path(root).resolve()
    if root.parent.name == RELEASES and root.parent.parent.name == STORE:
        return root.parent.parent.parent
    return root


def installed_tag(folder):
    try:
        release = read_release_file((folder / RELEASE_FILE).read_bytes())
        support = json.loads((folder / SUPPORT).read_bytes())
        if (support.get('platform') == PLATFORM and support.get('release') == release['client']
                and all((folder / name).is_file() for name in NATIVE_FILES)):
            return release['client']
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None


def store(root):
    top = base_folder(root) / STORE
    if any(path.is_symlink() for path in (top, top / RELEASES, top / OBJECTS)):
        raise InstallError('The Linux release store cannot contain linked directories.')
    return top


def _ready(folder, tag):
    return (not folder.is_symlink() and installed_tag(folder) == tag
            and _installed_release_is_intact(folder, tag))


def _record(tag):
    return _get(asset_url(tag, INSTALL_RECORD), MAX_RECORD, github=True)


def _select(top, tag):
    with tempfile.NamedTemporaryFile(dir=top, encoding='utf-8', mode='w', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump({'format': 1, 'tag': tag}, stream)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())  # Never publish an empty selection after a crash (#427).
            stream.close()
            os.replace(temporary, top / SELECTION)
        finally:
            temporary.unlink(missing_ok=True)


def _selected_tag(top):
    try:
        data = json.loads((top / SELECTION).read_bytes())
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and data.get('format') == 1 and parse_tag(data.get('tag')):
        return data['tag']
    return None


def _candidates(base, top, channel):
    paths = [base]
    if (top / RELEASES).is_dir():
        paths.extend(path for path in (top / RELEASES).iterdir() if parse_tag(path.name))
    for path in paths:
        tag = installed_tag(path)
        if tag is None or (path != base and tag != path.name):
            continue
        parsed = parse_tag(tag)
        if parsed[0] == channel:
            yield version_key(parsed[1]), tag, path


def _newest_local(base, top, channel, *, before=None):
    for version, tag, path in sorted(_candidates(base, top, channel), reverse=True):
        if before is not None and version >= before:
            continue
        if _ready(path, tag):
            return tag, path
    return None, None


# FIX(linux-selected-base-fallback) T3FrontEndClient#1150: Don't start a damaged base over a working earlier copy.
# Depends on: stage keeping separate tag folders and _ready verifying a release against its local inventory.
def _earlier_copies(top, tag):
    """Look for a possible fallback without hashing payloads or promoting a staged update."""
    channel, version = parse_tag(tag)
    cutoff = version_key(version)
    try:
        folders = list((top / RELEASES).iterdir())
    except OSError:
        return
    for folder in folders:
        other = parse_tag(folder.name)
        if not other or other[0] != channel or version_key(other[1]) >= cutoff:
            continue
        try:
            if (not folder.is_symlink() and (folder / 'package-manifest.json').is_file()
                    and installed_tag(folder) == folder.name):
                yield version_key(other[1]), folder
        except OSError:
            continue


def active_folder(root):
    """Resolve the selected complete release, falling back to the bootstrap."""
    base = base_folder(root)
    top = store(base)
    tag = _selected_tag(top)
    if tag is None:
        return base
    target = top / RELEASES / tag
    # FIX(linux-base-release-repair) T3FrontEndClient#991: A verified repair can share the bootstrap's release tag.
    # Depends on: stage keeping the repair in releases/<tag> and _ready checking the inventory.
    if tag == installed_tag(base):
        if not target.is_dir():
            earlier = sorted(_earlier_copies(top, tag), reverse=True)
            if not earlier or _ready(base, tag):
                return base
            return next((path for _, path in earlier if _ready(path, path.name)), base)
        if _ready(base, tag):
            return base
    if _ready(target, tag):
        return target
    # A broken repair or missing base metadata must not promote a staged update.
    channel, version = parse_tag(tag)
    _, fallback = _newest_local(base, top, channel, before=version_key(version))
    return fallback if fallback is not None else base


def versions_text(root):
    from release_channel import label

    base = base_folder(root)
    top = store(base)
    descriptions = []
    selected = installed_tag(root)
    for channel in ('stable', 'test'):
        tag, _ = _newest_local(base, top, channel)
        description = f'{label(channel)} {tag}' if tag else f'{label(channel)} not installed'
        descriptions.append(description + (' (current)' if tag and tag == selected else ''))
    return ' / '.join(descriptions)


def has_linux_record(release):
    return (isinstance(release, dict) and isinstance(release.get('assets'), list)
            and any(isinstance(asset, dict) and asset.get('name') == INSTALL_RECORD
                    and asset.get('state') == 'uploaded' for asset in release['assets']))


def linux_listing():
    """The release listing, read until both channels have a release with a Linux install record (#782)."""
    # FIX(release-listing-pages) T3FrontEndClient#782: a stable release without a Linux record must not end the lookup.
    # Depends on: switch_channel reading this listing, and newest_linux_tag filtering with has_linux_record.
    return github_listing(keep=has_linux_record)


def newest_linux_tag(channel, listing):
    """Only include releases whose Linux install record is published."""
    releases = json.loads(listing)
    if not isinstance(releases, list):
        raise InstallError('GitHub returned an unexpected Linux release list.')
    return newest_tag(channel, json.dumps([release for release in releases if has_linux_record(release)]))


def available_update(root, *, listing=linux_listing):
    """Return a newer Linux release on the running release's channel, if one is published."""
    # FIX(linux-same-channel-update) T3FrontEndClient#788: check the running channel before offering a restart.
    # Depends on: Settings calling this lookup and installing only the verified Linux release it returns.
    current = installed_tag(root)
    if current is None:
        raise InstallError('Could not identify the installed Linux Starter release.')
    channel, version = parse_tag(current)
    latest = newest_linux_tag(channel, listing())
    if latest is None:
        raise InstallError('No Linux Starter was found for this channel in the release list.')
    if version_key(parse_tag(latest)[1]) > version_key(version):
        return latest
    return None


def stage(root, tag, *, progress=None, fetch_record=_record, fetch=store_fetch, reserve_bytes=RESERVE_BYTES):
    """Install a verified Linux release without changing the selected version."""
    base = base_folder(root)
    if installed_tag(base) is None or parse_tag(tag) is None:
        raise InstallError('A versioned Linux Starter and release tag are required.')
    top = store(base)
    target = top / RELEASES / tag
    if installed_tag(base) == tag and _ready(base, tag):
        return base
    if target.is_symlink():
        raise InstallError('The Linux release path is linked.')
    top.mkdir(mode=0o700, exist_ok=True)
    folder = install_into(top, tag, fetch_record=fetch_record, fetch=fetch, progress=progress,
                          reserve_bytes=reserve_bytes, install_channel=INSTALL_CHANNEL,
                          client_id=CLIENT_ID, seed_from=(base,), required_files=INSTALL_FILES)
    if not _ready(folder, tag):
        raise InstallError('The release has no complete native Linux Starter.')
    return folder


def select(root, folder):
    """Commit the choice only after the target release has been verified."""
    base = base_folder(root)
    top = store(base)
    folder = Path(folder).resolve()
    tag = installed_tag(folder)
    if tag is None or (folder != base and folder != top / RELEASES / tag) or not _ready(folder, tag):
        raise InstallError('The selected Linux Starter is not a complete installed release.')
    top.mkdir(mode=0o700, exist_ok=True)
    _select(top, tag)


def switch_channel(root, channel, *, listing=linux_listing, install=stage, progress=None, strict=False):
    """Prepare the latest intact release of a player-selected channel."""
    checked(channel)
    base = base_folder(root)
    top = store(base)
    local_tag, local_folder = _newest_local(base, top, channel)
    try:
        tag = newest_linux_tag(channel, listing())
        if tag is None and (strict or local_folder is None):
            raise InstallError('No Linux Starter has been published for this channel yet.')
        if tag is None or (local_tag and version_key(parse_tag(tag)[1]) <= version_key(parse_tag(local_tag)[1])):
            return local_folder
        return install(base, tag, progress=progress)
    except (OSError, ValueError, InstallError):
        if strict or local_folder is None:
            raise
        return local_folder


def shortcut_folder(root, channel):
    """A menu entry's ``--channel``, for this launch only: that channel's newest intact release, or None.

    Nothing is selected, so a launch without the argument starts the saved release as before. The channel is
    passed on in ``LAUNCH_ENV`` so the Starter can log it. None when the channel has no release here yet:
    the saved release starts, and Settings installs the other channel."""
    checked(channel)
    base = base_folder(root)
    if installed_tag(base) is None:
        return None  # not a versioned install: nothing to choose
    _, folder = _newest_local(base, store(base), channel)
    if folder is not None:
        os.environ[LAUNCH_ENV] = channel
    return folder


def _exec_argument(text):
    """Quote one argument for a desktop entry's Exec key (freedesktop Desktop Entry spec)."""
    if not text or any(ch in text for ch in '\n\r\t'):
        raise ValueError('The install path cannot be used in a desktop entry.')
    quoted = '"' + ''.join('\\' + ch if ch in '"`$\\' else ch for ch in text) + '"'
    return quoted.replace('\\', '\\\\').replace('%', '%%')  # then escaped again as a string value


def menu_entries(root):
    """{file name: text} for the two application menu entries, both pointing at this base install."""
    base = base_folder(root)
    launcher = _exec_argument(str(base / LAUNCHER))
    icon = base / ICON
    entries = {}
    for channel, (name, title, servers) in MENU_ENTRIES.items():
        lines = ['[Desktop Entry]', 'Type=Application', 'Version=1.0', f'Name={title}',
                 f'Comment=TRIBES 3 community edition: {servers}',
                 f'Exec=/bin/sh {launcher} --channel {channel}', 'Terminal=false', 'Categories=Game;']
        if icon.is_file() and not any(ch in str(icon) for ch in '\n\r'):
            lines.insert(5, f'Icon={icon}')
        entries[name] = '\n'.join(lines) + '\n'
    return entries


def write_menu_entries(root, applications=None):
    """Add "Phoenix Rising" and "Phoenix Rising (Test)" to the desktop's application menu, once per install.

    Only missing entries are written, and the install remembers that it did this, so an entry the player
    deleted stays deleted. Returns the files written."""
    base = base_folder(root)
    if installed_tag(base) is None or not (base / LAUNCHER).is_file():
        return []
    top = store(base)
    if (top / MENU_MARKER).exists():
        return []
    if applications is None:
        data = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share')
        applications = data / 'applications'
    applications = Path(applications)
    applications.mkdir(parents=True, exist_ok=True)
    written = []
    for name, text in menu_entries(base).items():
        path = applications / name
        if not path.exists() and not path.is_symlink():
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), 'w', encoding='utf-8') as stream:
                stream.write(text)
            written.append(path)
    top.mkdir(mode=0o700, exist_ok=True)
    record = {'format': 1, 'written': [path.name for path in written]}
    (top / MENU_MARKER).write_text(json.dumps(record) + '\n', encoding='utf-8')
    return written
