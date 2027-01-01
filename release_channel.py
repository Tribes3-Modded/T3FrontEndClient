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
import os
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
PAGE_SIZE = 100
RELEASES_API = f'https://api.github.com/repos/{CLIENT_REPOSITORY}/releases?per_page={PAGE_SIZE}'
MAX_LISTING = 8 * 1024 * 1024  # one page
MAX_PAGES = 5  # 500 releases; most lookups need one page (one GitHub request)


LAUNCH_ENV = 'PHOENIX_STARTER_CHANNEL'  # a shortcut's --channel, for one launch and its restarts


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


def _releases(listing):
    try:
        releases = json.loads(listing)
    except (TypeError, ValueError):
        raise ValueError('GitHub returned an unreadable release list.') from None
    if not isinstance(releases, list):
        raise ValueError('GitHub returned an unexpected release list.')
    return releases


def newest_tag(channel, listing):
    """The newest published release tag of a channel from GitHub's release listing (JSON), or None.

    Drafts are skipped, and a stable tag must not be a pre-release. A test release is always a pre-release, so
    GitHub's 'latest release' address never finds one; the listing does.
    """
    checked(channel)
    return _newest(channel, _releases(listing))


def _newest(channel, releases):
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


def _release_page(page):
    from release_installs import _get
    url = RELEASES_API if page == 1 else f'{RELEASES_API}&page={page}'
    return _get(url, MAX_LISTING, github=True, accept_gzip=True)


def github_listing(*, keep=None, fetch_page=None):
    """Read release discovery metadata. Install records still verify every file a switch installs.

    ``keep(release)`` limits which releases count as found (Linux: those with a Linux install record).
    """
    # FIX(release-listing-pages) T3FrontEndClient#782: one fixed page lost stable after 50 test releases.
    # Depends on: GitHub listing releases newest first, and newest_tag taking the highest version it is given.
    releases, first = [], None
    for page in range(1, MAX_PAGES + 1):
        try:
            raw = (fetch_page or _release_page)(page)
            rows = _releases(raw)
        except (OSError, ValueError, RuntimeError):
            if page == 1:
                raise  # no network or no listing: the caller keeps the installed release
            break  # rate limit or a dropped later page: use the releases already read
        releases.extend(rows)
        first = raw if page == 1 else None
        found = [row for row in releases if isinstance(row, dict) and (keep is None or keep(row))]
        if len(rows) < PAGE_SIZE or all(_newest(channel, found) for channel in CHANNELS):
            break
    return first if first is not None else json.dumps(releases).encode()  # one page: GitHub's bytes as read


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
    """This launch's shortcut channel, else the channel the player chose, else the running release's channel;
    None for an unreleased build."""
    running = current(root)
    if running is None:
        return None
    if (Path(root) / 'linux-support.json').is_file():
        return running  # Linux's selected release determines its active channel.
    from release_installs import selected_channel
    try:
        return launch_channel() or selected_channel(root) or running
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
    from code_sets import running_release

    # FIX(settings-running-release) #1167
    # Depends on: the running folder's RELEASE.json identifying its exact tag independently of the saved choice.
    running = running_release(root)
    return format_versions(installed_releases(root), running['client'] if running else None)


def format_versions(installed, running_tag):
    """Show the running tag and each channel's newest installed copy. Split long summaries by channel."""
    running = parse_tag(running_tag)
    parts = []
    separator = ' / '
    for channel in CHANNELS:
        tag, _ = installed.get(channel, (None, None))
        if running and running[0] == channel:
            text = f'{running_tag} (current)'
            if tag and tag != running_tag:
                text += f' · {tag} installed'
                separator = '\n'
        else:
            text = tag or 'not installed'
        parts.append(f'{label(channel)} {text}')
    return separator.join(parts)


def _ready(root, tag, folder):
    """True when an installed release can start as it is: the base install, or a release whose files are intact
    (the base Starter refuses a damaged one, so selecting it would start the other channel instead)."""
    from release_installs import _installed_release_is_intact, base_folder
    folder = Path(folder).resolve()
    return folder == base_folder(root) or _installed_release_is_intact(folder, tag)


def _use(root, tag, folder, channel, save=True):
    from release_installs import base_folder, select
    if save:
        select(root, None if Path(folder).resolve() == base_folder(root) else tag, channel=channel)
    return folder


def newest_ready(root, channel):
    """(tag, folder) of the newest installed release of a channel that can start as it is, or None."""
    candidates = [candidate for candidate in _installed_candidates(root) if parse_tag(candidate[0])[0] == channel]
    candidates.sort(key=lambda candidate: version_key(parse_tag(candidate[0])[1]), reverse=True)
    return next((candidate for candidate in candidates if _ready(root, *candidate)), None)


def channel_argument(args):
    """Split a shortcut's ``--channel stable|test`` (or ``--channel=test``) from the other arguments.

    Returns (channel or None, the other arguments). A bad value raises ValueError."""
    args, rest, channel = list(args), [], None
    while args:
        item = args.pop(0)
        if item == '--channel':
            if not args:
                raise ValueError('--channel needs stable or test.')
            channel = checked(args.pop(0))
        elif item.startswith('--channel='):
            channel = checked(item.partition('=')[2])
        else:
            rest.append(item)
    return channel, rest


# FIX(local-play-options) #1085: start options open the classic Starter straight into Local Play, for that one launch.
# Depends on: clan_wars_windows.pyw carrying the request in LOCAL_PLAY_ENV (and the classic switch), the bat passing
# its options on, and direct_client.take_local_play_request taking it once.
LOCAL_PLAY_ENV = 'PHOENIX_LOCAL_PLAY'
LOCAL_PLAY_MODES = {'ctf': 'ctf', 'capture the flag': 'ctf', 'tdm': 'tdm', 'team deathmatch': 'tdm',
                    'arena': 'ta_arena', 'ta_arena': 'ta_arena', 'arena (tribes: ascend)': 'ta_arena'}
LOCAL_PLAY_VALUES = ('--map', '--mode', '--bots', '--score')
MAX_LOCAL_PLAY_BOTS = 12  # the lobby's own limit (community_transport.MAX_LOBBY_BOTS)
MAX_LOCAL_PLAY_SCORE = 50  # the lobby's own limit (community_transport.MAX_SCORE_LIMIT); 0 means unlimited


def local_play_argument(args):
    """Split ``--local-play`` and its options (``--map``, ``--mode``, ``--bots``, ``--score``, ``--start``).

    Returns (request or None, the other arguments). The request is a dict with map (id or name, or None for the
    host's default), mode (a mode code), bots and score (or None to leave the lobby's setting) and start. Every wrong value
    raises ValueError with a message for the player."""
    args, rest, found, flags = list(args), [], {}, set()
    while args:
        item = args.pop(0)
        name, equals, value = item.partition('=')
        if name in LOCAL_PLAY_VALUES:
            if not equals:
                if not args or args[0].startswith('--'):
                    raise ValueError(f'{name} needs a value.')
                value = args.pop(0)
            if name in found:
                raise ValueError(f'{name} is given twice.')
            found[name] = value.strip()
        elif item in ('--local-play', '--start'):
            flags.add(item)
        else:
            rest.append(item)
    if '--local-play' not in flags:
        extra = sorted(set(found) | (flags - {'--local-play'}))
        if extra:
            raise ValueError(f'{extra[0]} works only with --local-play.')
        return None, rest
    game_map = found.get('--map')
    if game_map is not None and not 1 <= len(game_map) <= 200:
        raise ValueError('--map needs a map id or name.')
    mode_text = found.get('--mode', 'ctf')
    mode = LOCAL_PLAY_MODES.get(mode_text.casefold())
    if mode is None:
        raise ValueError(f'--mode {mode_text} is not a match mode. Use ctf, tdm or arena.')
    bots = found.get('--bots')
    if bots is not None:
        if not bots.isdigit() or not 0 <= int(bots) <= MAX_LOCAL_PLAY_BOTS:
            raise ValueError(f'--bots needs a number from 0 to {MAX_LOCAL_PLAY_BOTS}.')
        bots = int(bots)
    score = found.get('--score')
    if score is not None:
        if mode == 'ta_arena':
            raise ValueError('--score does not apply to Arena, which is won by rounds.')
        if not score.isdigit() or not 0 <= int(score) <= MAX_LOCAL_PLAY_SCORE:
            raise ValueError(f'--score needs a number from 1 to {MAX_LOCAL_PLAY_SCORE}, or 0 for no limit.')
        score = int(score)
    return {'map': game_map, 'mode': mode, 'bots': bots, 'score': score, 'start': '--start' in flags}, rest


def launch_channel():
    """The channel a shortcut chose for this launch (``--channel``), or None. It is never saved."""
    channel = os.environ.get(LAUNCH_ENV)
    return channel if channel in CHANNELS else None


def shortcut_folder(root, channel):
    """A shortcut's ``--channel``, for this launch only: the folder of that channel's newest intact release.

    The channel goes to this launch and its restarts in ``LAUNCH_ENV`` (``chosen`` reads it first), and the
    saved Stable/Beta choice is left alone, so a launch without the argument behaves as before. None means
    the channel has no release here yet: the saved release starts and installs it with progress, still
    without saving it (the Starter window's ``follow_launch_channel``). A build without RELEASE.json has no
    channel: None, and nothing changes."""
    checked(channel)
    if current(root) is None:
        return None
    os.environ[LAUNCH_ENV] = channel
    local = newest_ready(root, channel)
    return None if local is None else Path(local[1])


def launch_request(root):
    """The shortcut's channel when this Starter runs another one and must install it first, else None."""
    channel = launch_channel()
    return None if current(root) in (None, channel) else channel


def switch(root, channel, *, listing=github_listing, switch_release=None, progress=None, save=True):
    """Choose a channel and return the folder of its newest release to start.

    Install or repair the published release when it is newer than the usable local copy. If the listing
    or download fails, use the newest intact installed release in the chosen channel. Save the choice
    once a release is ready. The Settings choice also ends a shortcut's launch-only channel. ``save=False``
    (a shortcut's channel that was not installed) installs without changing the saved choice.
    """
    if save:
        os.environ.pop(LAUNCH_ENV, None)
    if switch_release is None:
        from release_installs import switch_release
    local = newest_ready(root, checked(channel))
    try:
        needed = needed_release(channel, listing=listing)
    except (OSError, ValueError):
        if local is None:
            raise
        return _use(root, *local, channel, save)
    published = parse_tag(needed)
    if local is not None and published and version_key(parse_tag(local[0])[1]) >= version_key(published[1]):
        return _use(root, *local, channel, save)
    try:
        folder = switch_release(root, needed, progress=progress)  # also repairs a damaged install
    except Exception:
        if local is None:
            raise
        return _use(root, *local, channel, save)
    if save:
        from release_installs import select, selected
        select(root, selected(root), channel=channel)
    return folder
