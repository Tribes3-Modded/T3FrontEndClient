"""Release channels and the release a host announces; shared by host and client (T3BackEndServer#190).

Releases live on GitHub. A stable release is tagged ``vYYYY.MM.DD.NNN`` and cut from ``production``; a test
release is the pre-release ``test-vYYYY.MM.DD.NNN`` cut from ``test``. The backend and client releases of
one version share the tag.

A packaged host carries ``RELEASE.json`` and announces it in ``/api/capabilities`` under ``release``, for
example ``{"channel": "test", "version": "2026.11.30.001", "client": "test-v2026.11.30.001"}``. The Starter
keeps one code set per client release and runs the one the server it joins announces; a host that
announces nothing is treated as stable.
"""
import hashlib
import json
import re

CHANNELS = ('stable', 'test')
TAG_PREFIX = {'stable': 'v', 'test': 'test-v'}
RELEASE_CAPABILITY = 'release'
RELEASE_FILE = 'RELEASE.json'
RELEASE_FORMAT = 1
CLIENT_REPOSITORY = 'Tribes3-Modded/T3FrontEndClient'
HOST_REPOSITORY = 'Tribes3-Modded/T3BackEndServer'
VERSION = re.compile(r'(\d{4})\.(\d{2})\.(\d{2})\.(\d{3})')
TAG = re.compile(r'(test-v|v)(\d{4}\.\d{2}\.\d{2}\.\d{3})')
ASSET = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}')
MAX_RELEASE_FILE = 4096
MAP_RUNTIME_FILES = (
    'lua/community_maps.lua', 'lua/flag_markers.lua', 'lua/flag_projection.lua',
    'lua/geometry_runtime.lua', 'lua/jetpack_input.lua', 'lua/level_settings.lua',
    'lua/snowblind_weather.lua',
)
MAP_RUNTIME_CRLF = {'lua/level_settings.lua', 'lua/snowblind_weather.lua'}


def map_runtime_payload(read, expected, *, host=False):
    """Resolve the pinned Lua bytes shared by the versioned host and Starter."""
    if not isinstance(expected, dict) or expected.keys() != set(MAP_RUNTIME_FILES):
        raise ValueError('The shared map runtime inventory is incomplete.')
    result = {}
    for name in MAP_RUNTIME_FILES:
        source = 'host/' + name if host else name
        if not host and name == 'lua/snowblind_weather.lua':
            # The old launcher source at lua/snowblind_weather.lua remains a compatibility entry point.
            source = 'runtime-fixes/snowblind_weather_fingerprint.lua'
        raw = read(source)
        if not raw or b'\r' in raw:
            raise ValueError(f'{source} must be checked in with LF line endings.')
        if name in MAP_RUNTIME_CRLF:
            # Preserve the fingerprints of already published Starters.
            raw = raw.replace(b'\n', b'\r\n')
        if hashlib.sha256(raw).hexdigest() != expected[name]:
            raise ValueError(f'{name} differs from the pinned shared map runtime.')
        result[name] = raw
    return result


def managed_map_runtime(listing):
    """The exact shared host paths a new release may replace during apply."""
    if 'map_runtime' not in listing:
        return set()  # Older releases preserve all installed map fingerprint inputs.
    paths = listing['map_runtime']
    expected = {'host/' + name for name in MAP_RUNTIME_FILES}
    if (not isinstance(paths, list) or len(paths) != len(expected)
            or any(not isinstance(path, str) for path in paths) or set(paths) != expected
            or not expected <= {row['path'] for row in listing['files']}):
        raise ValueError('Invalid shared map runtime paths in the host release.')
    return expected


def version_key(version):
    """Sortable form of a YYYY.MM.DD.NNN version; ValueError when it is not one."""
    match = VERSION.fullmatch(version) if isinstance(version, str) else None
    if match is None:
        raise ValueError(f'Invalid release version {version!r}; expected YYYY.MM.DD.NNN.')
    return tuple(int(part) for part in match.groups())


def release_tag(channel, version):
    if channel not in CHANNELS:
        raise ValueError(f'Release channel must be one of {", ".join(CHANNELS)}.')
    version_key(version)
    return TAG_PREFIX[channel] + version


def parse_tag(tag):
    """(channel, version) for a release tag, or None when it is not one."""
    match = TAG.fullmatch(tag) if isinstance(tag, str) else None
    if match is None:
        return None
    try:
        version_key(match.group(2))
    except ValueError:
        return None
    return ('test' if match.group(1) == 'test-v' else 'stable'), match.group(2)


def _release(value):
    if (not isinstance(value, dict) or set(value) != {'channel', 'version', 'client'}
            or value['channel'] not in CHANNELS):
        raise ValueError('Invalid release.')
    version_key(value['version'])
    parsed = parse_tag(value['client'])
    if parsed is None or parsed[0] != value['channel']:
        raise ValueError('The release names a client release from another channel.')
    return {'channel': value['channel'], 'version': value['version'], 'client': value['client']}


def release_announcement(value):
    """A host's announced release as a dict, or None when absent or invalid (then the host counts as stable)."""
    try:
        return _release(value)
    except ValueError:
        return None


def read_release_file(raw):
    """Parse a host package's RELEASE.json strictly; it is written by the release step."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_RELEASE_FILE:
        raise ValueError(f'{RELEASE_FILE} is missing or too large.')
    try:
        data = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f'{RELEASE_FILE} is not valid JSON.') from exc
    if not isinstance(data, dict) or data.get('format') != RELEASE_FORMAT:
        raise ValueError(f'{RELEASE_FILE} has an unsupported format.')
    return _release({key: value for key, value in data.items() if key != 'format'})


def release_file(channel, version, client=None):
    """The bytes the release step writes as RELEASE.json."""
    release = _release({'channel': channel, 'version': version,
                        'client': client or release_tag(channel, version)})
    return (json.dumps({'format': RELEASE_FORMAT, **release}, indent=2) + '\n').encode('utf-8')


def asset_url(tag, name, repository=CLIENT_REPOSITORY):
    """Download address of one asset of a GitHub release."""
    if parse_tag(tag) is None or not isinstance(name, str) or not ASSET.fullmatch(name):
        raise ValueError('Invalid release asset.')
    return f'https://github.com/{repository}/releases/download/{tag}/{name}'


def latest_stable_url(name, repository=CLIENT_REPOSITORY):
    """GitHub's address for an asset of the newest non-pre-release, which is always the stable channel."""
    if not isinstance(name, str) or not ASSET.fullmatch(name):
        raise ValueError('Invalid release asset.')
    return f'https://github.com/{repository}/releases/latest/download/{name}'


def required_client(announcement, stable_tag=None):
    """The client release a server needs: its announced one, or the stable default when it names none."""
    release = release_announcement(announcement)
    return release['client'] if release is not None else stable_tag
