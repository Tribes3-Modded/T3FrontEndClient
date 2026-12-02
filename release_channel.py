"""The Stable/Beta switch: which environment a player's Starter belongs to (#154).

A channel decides three things together:

* **Stable** (``stable``, the default): production servers, stable releases tagged ``v…``, content index
  ``index/production.json``.
* **Beta** (``test``): test servers, test pre-releases tagged ``test-v…``, content index ``index/test.json``.

The running release (its ``RELEASE.json``) is the channel. Switching installs only the missing files of the
newest release of the other channel beside this one (release_installs) and restarts into it, and the base
Starter keeps starting that release, so the choice survives restarts. Maps, settings and the player key are
shared, as they are for every side-by-side release. A build without RELEASE.json (a source checkout) has no
channel and cannot switch.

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
    """What release_installs.switch_release needs for a channel: STABLE (GitHub's newest stable release)
    or the newest test tag."""
    from release_installs import STABLE
    if checked(channel) == 'stable':
        return STABLE
    tag = newest_tag(channel, listing())
    if tag is None:
        raise ValueError('There is no Beta release to switch to yet.')
    return tag


def switch(root, channel, *, listing=github_listing, switch_release=None, progress=None):
    """Install (only what is missing) and select the newest release of a channel; the folder to start.

    When that release is the base install itself (for example a Beta kit's base after a trip to Stable), the
    selection is cleared and the base is started, so nothing is installed twice.
    """
    from release_installs import base_folder, select
    if switch_release is None:
        from release_installs import switch_release
    needed = needed_release(channel, listing=listing)
    if parse_tag(needed) is not None:
        base = base_folder(root)
        try:
            base_release = read_release_file((base / RELEASE_FILE).read_bytes())
        except (OSError, ValueError):
            base_release = None
        if base_release is not None and base_release['client'] == needed:
            select(root, None)
            return base
    return switch_release(root, needed, progress=progress)
