"""Verified, side-by-side releases for the native Linux Starter."""
import json
import os
from pathlib import Path
import tempfile

from release_channel import checked, github_listing, newest_tag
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


def _newest_local(base, top, channel):
    for _, tag, path in sorted(_candidates(base, top, channel), reverse=True):
        if _ready(path, tag):
            return tag, path
    return None, None


def active_folder(root):
    """Resolve the selected complete release, falling back to the bootstrap."""
    base = base_folder(root)
    top = store(base)
    tag = _selected_tag(top)
    if tag is None or tag == installed_tag(base):
        return base
    target = top / RELEASES / tag
    if _ready(target, tag):
        return target
    _, fallback = _newest_local(base, top, parse_tag(tag)[0])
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


def newest_linux_tag(channel, listing):
    """Only include releases whose Linux install record is published."""
    releases = json.loads(listing)
    if not isinstance(releases, list):
        raise InstallError('GitHub returned an unexpected Linux release list.')
    available = [
        release for release in releases if isinstance(release, dict)
        and isinstance(release.get('assets'), list)
        and any(isinstance(asset, dict) and asset.get('name') == INSTALL_RECORD
                and asset.get('state') == 'uploaded' for asset in release['assets'])
    ]
    return newest_tag(channel, json.dumps(available))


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


def switch_channel(root, channel, *, listing=github_listing, install=stage, progress=None):
    """Prepare the latest intact release of a player-selected channel."""
    checked(channel)
    base = base_folder(root)
    top = store(base)
    local_tag, local_folder = _newest_local(base, top, channel)
    try:
        tag = newest_linux_tag(channel, listing())
        if tag is None and local_folder is None:
            raise InstallError('No Linux Starter has been published for this channel yet.')
        if tag is None or (local_tag and version_key(parse_tag(tag)[1]) <= version_key(parse_tag(local_tag)[1])):
            return local_folder
        return install(base, tag, progress=progress)
    except (OSError, ValueError, InstallError):
        if local_folder is None:
            raise
        return local_folder
