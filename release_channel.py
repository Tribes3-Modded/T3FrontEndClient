"""The Stable/Beta switch: which environment a player's Starter belongs to (#154).

A channel decides three things together:

* **Stable** (``stable``, the default): production servers, stable releases tagged ``v…``, content index
  ``index/production.json``.
* **Beta** (``test``): test servers, test pre-releases tagged ``test-v…``, content index ``index/test.json``.

The player's choice is kept in the install's ``release-selection.json`` (``channel`` beside ``tag``), apart
from the release that runs. Beta is opt-in: a Stable install never downloads anything from the test channel.
The first switch to Beta installs only the files of the newest test release that the shared store lacks;
after that both releases stay installed and switching between them is instant, downloading only when that
channel has a newer release. Server announcements move an install only within the chosen channel: a stable
server never moves a Beta install, and a test server never moves a Stable one (``follows``). Maps, settings
and the player key are shared. A build without RELEASE.json (a source checkout) has no channel and cannot
switch.

The client never reads a content index itself: it lists maps from the server it joins, and that server
syncs from its own channel's index (T3BackEndServer content_index.py). Listing only the channel's servers is
what makes a Beta Starter get ``index/test.json`` content and a Stable one ``index/production.json``.
"""
import json
from pathlib import Path

from release_contract import CHANNELS, CLIENT_REPOSITORY, RELEASE_FILE, parse_tag, read_release_file, version_key

DEFAULT = 'stable'
LABELS = {'stable': 'Stable', 'test': 'Beta'}
ROLES = {'stable': 'production', 'test': 'test'}  # server_group roles; group_connect.ROLE matches
INDEXES = {'stable': 'index/production.json', 'test': 'index/test.json'}
DESCRIPTIONS = {
    'stable': 'Production servers and stable releases.',
    'test': 'Test servers and test releases. Beta builds are for testing and can break; '
            'you can switch back to Stable here at any time.',
}
RELEASES_API = f'https://api.github.com/repos/{CLIENT_REPOSITORY}/releases?per_page=50'
MAX_LISTING = 8 * 1024 * 1024


def checked(channel):
    if channel not in CHANNELS:
        raise ValueError(f'Release channel must be one of {", ".join(CHANNELS)}.')
    return channel


def current(root):
    """This Starter's channel from its RELEASE.json, or None for an unreleased build."""
    path = Path(root) / RELEASE_FILE
    try:
        return read_release_file(path.read_bytes())['channel'] if path.is_file() else None
    except (OSError, ValueError):
        return None


def label(channel):
    return LABELS[checked(channel)]


def server_role(channel):
    """The server_group role whose servers a Starter of this channel lists and joins."""
    return ROLES[checked(channel)]


def content_index(channel):
    """The content store index this channel's servers read (T3BackEndServer content_index.index_key)."""
    return INDEXES[checked(channel)]


def servers_for(servers, channel):
    """The server-group entries of this channel only; production and test never mix (#235)."""
    role = server_role(channel)
    return [server for server in servers if isinstance(server, dict) and server.get('role') == role]


def picker_text(channel):
    """The short line beside the server picker, for example 'Beta: test servers'."""
    if channel is None:
        return 'Unreleased build'
    return f'{label(channel)}: {server_role(channel)} servers'


def newest_tag(channel, listing):
    """The newest published release tag of a channel from GitHub's release listing (JSON), or None.

    Drafts are skipped, and a stable tag must not be a pre-release. A test release is always a pre-release, so
    GitHub's 'latest release' address never finds one; the listing does.
    """
    checked(channel)
    try:
        releases = json.loads(listing)
    except (TypeError, ValueError):
        raise ValueError('GitHub returned an unreadable release list.') from None
    if not isinstance(releases, list):
        raise ValueError('GitHub returned an unexpected release list.')
    best = None
    for release in releases:
        if not isinstance(release, dict) or release.get('draft') is not False:
            continue
        tag = release.get('tag_name')
        parsed = parse_tag(tag)
        if parsed is None or parsed[0] != channel:
            continue
        if channel == 'stable' and release.get('prerelease') is not False:
            continue
        key = version_key(parsed[1])
        if best is None or key > best[0]:
            best = (key, tag)
    return best[1] if best else None


def github_listing():
    """GitHub's list of the client's releases. Only tag names are taken from it: every file a switch installs
    is still checked against the install record of that tag's own GitHub release."""
    from release_installs import _get
    return _get(RELEASES_API, MAX_LISTING, github=True)


def needed_release(channel, *, listing=github_listing):
    """The newest release tag of a channel on GitHub, for release_installs.switch_release.

    Stable falls back to STABLE (GitHub's newest stable release) when the listing names none."""
    from release_installs import STABLE
    tag = newest_tag(checked(channel), listing())
    if tag is None:
        if channel == 'stable':
            return STABLE
        raise ValueError('There is no Beta release to switch to yet.')
    return tag


def chosen(root):
    """The channel the player chose, else the running release's channel; None for an unreleased build."""
    running = current(root)
    if running is None:
        return None
    if (Path(root) / 'linux-support.json').is_file():
        return running  # Linux's selected release determines its active channel.
    from release_installs import selected_channel
    try:
        return selected_channel(root) or running
    except Exception:  # noqa: BLE001 - a damaged install still has the running channel
        return running


def release_channel_of(needed):
    """The channel of what release_installs.switch_release is asked for (STABLE or a tag)."""
    from release_installs import STABLE
    if needed == STABLE:
        return 'stable'
    parsed = parse_tag(needed)
    return parsed[0] if parsed else None


def follows(root, needed):
    """True when a server's release may move this install: only within the player's chosen channel."""
    channel = chosen(root)
    return channel is None or release_channel_of(needed) == channel


def _installed_candidates(root):
    from release_installs import base_folder, installed
    candidates = []
    try:
        candidates.extend(installed(root).items())
        base = base_folder(root)
        release = read_release_file((base / RELEASE_FILE).read_bytes())
        candidates.append((release['client'], base))
    except (OSError, ValueError, RuntimeError):
        pass
    return candidates


def installed_releases(root):
    """{channel: (tag, folder)}: the newest installed release of each channel, the base install included."""
    found = {}
    for tag, folder in _installed_candidates(root):
        parsed = parse_tag(tag)
        if parsed is None:
            continue
        channel, version = parsed
        if channel not in found or version_key(version) > version_key(parse_tag(found[channel][0])[1]):
            found[channel] = (tag, folder)
    return found


def versions_text(root):
    """Both channels for Settings, for example 'Stable v2026.12.02.002 (current) / Beta not installed'."""
    have, mine = installed_releases(root), current(root)
    parts = []
    for channel in CHANNELS:
        tag = have.get(channel, (None,))[0]
        text = f'{label(channel)} {tag}' if tag else f'{label(channel)} not installed'
        parts.append(text + (' (current)' if channel == mine else ''))
    return ' / '.join(parts)


def _ready(root, tag, folder):
    """True when an installed release can start as it is: the base install, or a release whose files are intact
    (the base Starter refuses a damaged one, so selecting it would start the other channel instead)."""
    from release_installs import _installed_release_is_intact, base_folder
    folder = Path(folder).resolve()
    return folder == base_folder(root) or _installed_release_is_intact(folder, tag)


def _use(root, tag, folder, channel):
    from release_installs import base_folder, select
    select(root, None if Path(folder).resolve() == base_folder(root) else tag, channel=channel)
    return folder


def switch(root, channel, *, listing=github_listing, switch_release=None, progress=None):
    """Choose a channel and return the folder of its newest release to start.

    Install or repair the published release when it is newer than the usable local copy. If the listing
    or download fails, use the newest intact installed release in the chosen channel. Save the choice
    once a release is ready.
    """
    if switch_release is None:
        from release_installs import switch_release
    checked(channel)
    candidates = [candidate for candidate in _installed_candidates(root) if parse_tag(candidate[0])[0] == channel]
    candidates.sort(key=lambda candidate: version_key(parse_tag(candidate[0])[1]), reverse=True)
    local = next((candidate for candidate in candidates if _ready(root, *candidate)), None)
    try:
        needed = needed_release(channel, listing=listing)
    except (OSError, ValueError):
        if local is None:
            raise
        return _use(root, *local, channel)
    published = parse_tag(needed)
    if local is not None and published and version_key(parse_tag(local[0])[1]) >= version_key(published[1]):
        return _use(root, *local, channel)
    try:
        folder = switch_release(root, needed, progress=progress)  # also repairs a damaged install
    except Exception:
        if local is None:
            raise
        return _use(root, *local, channel)
    from release_installs import select, selected
    select(root, selected(root), channel=channel)
    return folder
