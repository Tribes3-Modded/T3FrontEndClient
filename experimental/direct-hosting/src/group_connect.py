"""Connect the Starter to the server group with no coordinator (T3BackEndServer#205).

The group list (server_group, ``servers/server-group.json``) ships inside the Starter, so a new install
knows every server without any server being up; it is refreshed from the copy mirrored to Cloudflare and the
last good copy is kept. A player logs in to any listed server with their own key pair (player_identity):
the server's challenge is signed for that server only, and the server answers with this player's access
token there. GameServer01 is one test server in the list, never a requirement.
"""
import json
import os
import pathlib
import secrets
import urllib.request
from contextlib import closing
from urllib.parse import urljoin

import player_identity
import server_group
from store_address import PRIMARY, candidates

DEFAULT_SERVER = 'atl1'  # the production server the Starter joins when the player has not picked one
FALLBACK_REFRESH = PRIMARY + '/servers/server-group.json'  # r2.dev is tried next (store_address)
CACHE = 'published-server-group.json'
TEST_CACHE = 'published-server-group-test.json'
TEST_LIST = 'server-group-test.json'
LOCAL_LIST_SETTING = 'beta-local-server-list.json'
AGENT = 'T3-Community-Starter/server-group'  # r2.dev refuses Python's default User-Agent


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise OSError('Unexpected server-group redirect.')


def _download(url, limit):
    from starter_tls import StarterHTTPSHandler
    opener = urllib.request.build_opener(_NoRedirect(), StarterHTTPSHandler())
    with opener.open(urllib.request.Request(url, headers={'User-Agent': AGENT}), timeout=8) as response:
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('The server group is too large.')
    return raw


def local_list_path(profile):
    from direct_network import read_json

    try:
        setting = read_json(pathlib.Path(profile) / LOCAL_LIST_SETTING, limit=16_384)
    except (OSError, ValueError):
        return None
    path = setting.get('path') if isinstance(setting, dict) else None
    return pathlib.Path(path) if isinstance(path, str) and pathlib.Path(path).is_absolute() else None


def _read_group(path):
    with path.open('rb') as source:
        raw = source.read(server_group.MAX_BYTES + 1)
    try:
        return server_group.load(raw)
    except TypeError as exc:
        raise ValueError('Invalid server group.') from exc


def _local_test_servers(path):
    servers = channel_servers(_read_group(path)['servers'], 'test')
    if not servers:
        raise ValueError('Choose a server list that includes at least one test server.')
    return servers


def set_local_list(profile, path):
    """Save an explicit Beta list choice, or clear it to use the normal directory."""
    from direct_network import write_json

    if path is not None:
        path = pathlib.Path(path).resolve()
        _local_test_servers(path)
    write_json(pathlib.Path(profile) / LOCAL_LIST_SETTING, {'path': str(path) if path is not None else None})


def list_directory(root, cache_folder, *, channel='stable', fetch=_download):
    """Return the directory and the source notice to display in the Play picker."""
    path = local_list_path(cache_folder) if channel == 'test' else None
    if path is None:
        return _published_group(root, cache_folder, channel, fetch), ''
    try:
        return _local_test_servers(path), 'Local server list'
    except (OSError, ValueError):
        return (_published_group(root, cache_folder, channel, fetch),
                'Could not read the local server list. Using the published list.')


def load_group(root, cache_folder, *, channel='stable', fetch=_download):
    return list_directory(root, cache_folder, channel=channel, fetch=fetch)[0]


def _published_group(root, cache_folder, channel, fetch):
    """The group's servers: refreshed from Cloudflare when possible, else the last good or built-in copy."""
    test_channel = channel == 'test'
    cache = pathlib.Path(cache_folder) / (TEST_CACHE if test_channel else CACHE)
    try:
        embedded = _read_group(pathlib.Path(root) / server_group.PATH)
    except (OSError, ValueError):
        embedded = None
    known = embedded
    try:
        cached = _read_group(cache)
        if embedded is None or cached['group'] == embedded['group']:
            known = cached
    except (OSError, ValueError):
        pass
    url = embedded['refresh'] if embedded is not None else FALLBACK_REFRESH
    if test_channel:
        url = urljoin(url, TEST_LIST)
    try:
        for attempt, address in enumerate(candidates(url)):
            try:
                raw = fetch(address, server_group.MAX_BYTES)
                break
            except OSError:
                if attempt == len(candidates(url)) - 1:
                    raise
        fresh = server_group.load(raw)
        if embedded is None or fresh['group'] == embedded['group']:
            cache.parent.mkdir(parents=True, exist_ok=True)
            temporary = cache.with_name(cache.name + '.' + secrets.token_hex(6) + '.tmp')
            temporary.write_bytes(raw)
            os.replace(temporary, cache)
            return fresh['servers']
    except (OSError, ValueError):
        pass  # offline or the store is down: the last good copy is used
    if known is None:
        raise OSError('The server list is unavailable. Check your connection and try again.')
    return known['servers']


def endpoint(server):
    """A server-group entry as the Starter's connection endpoint."""
    from direct_network import validate_endpoint
    first, last = server.get('udp_ports', [1024, 1024])
    return validate_endpoint({'hostname': server['hostname'], 'https_port': server['https_port'],
                              'public_address': server['address'], 'first_udp_port': first, 'last_udp_port': last})


def server_rows(servers):
    """{server_id: (name, region, endpoint, accepts players)} like the old coordinator listing."""
    rows = {}
    for server in servers:
        try:
            label = server['name'] + (' (test)' if server['role'] == 'test' and 'test' not in server['name'] else '')
            rows[server['server_id']] = (label, server['region'], endpoint(server), 'udp_ports' in server)
        except (KeyError, ValueError):
            continue
    return rows


def connect_listed(target, seed, *, ssl_context=None, client=None):
    """Log in to one listed server with the player's key; returns its connection settings."""
    return _login(target, seed, ssl_context, client)


def connect_unlisted(link, root, profile, *, ssl_context=None, client=None):
    """Dev only. Resolve once and retain normal HTTPS certificate validation."""
    import re
    import socket
    from code_sets import running_release
    from direct_client import UnlistedConnection
    from direct_network import validate_endpoint, valid_public_address

    release = running_release(root)
    if not release or release['channel'] != 'test':
        raise ValueError('Direct join requires a Dev Starter.')
    match = re.fullmatch(r'phoenix-test://([A-Za-z0-9.-]{1,253}):([1-9][0-9]{0,4})/([a-f0-9]{32})', link.strip())
    if not match or int(match[2]) > 65535 or any(
            not re.fullmatch('[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?', part)
            for part in match[1].split('.')):
        raise ValueError('Paste the complete Dev link including port and Host ID.')
    host, port = match[1].lower(), int(match[2])
    address = valid_public_address(socket.gethostbyname(host))
    target = validate_endpoint(dict(hostname=host, https_port=port, public_address=address,
                                    first_udp_port=1024, last_udp_port=1024))
    probe = dict(hostId=match[3], client=release['client'])
    connection = _login(target, player_seed(profile), ssl_context, client, probe=probe, release=release)
    return UnlistedConnection(connection)


def _login(target, seed, ssl_context, client, *, probe=None, release=None):
    from direct_client import CommunityError, DirectClient, validate_connection
    from direct_network import ENROLL_ROUTE
    client = client or DirectClient
    route = ENROLL_ROUTE.removeprefix('/api/')
    provisional = dict(target, format=1, access_token=secrets.token_urlsafe(32))
    with closing(client(provisional, ssl_context=ssl_context)) as candidate:
        body = {'directJoin': probe} if probe else {'playerChallenge': True}
        reply = candidate._request(route, body, use_lobby_token=False)
        challenge = reply.get('challenge')
        if probe:
            from direct_network import MATCH_SLOT_LIMIT, validate_endpoint
            offer = reply.get('directJoin')
            if (not isinstance(offer, dict) or offer.get('hostId') != probe['hostId']
                    or offer.get('release') != release or offer.get('address') != target['public_address']):
                raise CommunityError('The Dev host identity, address or release did not match.')
            target = validate_endpoint(dict(target, first_udp_port=offer.get('firstPort'),
                                             last_udp_port=offer.get('lastPort')))
            if target['last_udp_port'] - target['first_udp_port'] >= MATCH_SLOT_LIMIT:
                raise CommunityError('The Dev host announced too many match ports.')
        authority = f'{target["hostname"].lower()}:{target["https_port"]}'
        try:
            request = player_identity.login_request(seed, authority, challenge)
        except ValueError as exc:
            raise CommunityError('The server sent an invalid login challenge.') from exc
        reply = candidate._request(route, request, use_lobby_token=False)
    if reply.get('registered') is not True or not isinstance(reply.get('access_token'), str):
        raise CommunityError('The server did not accept this player.')
    try:
        return validate_connection(dict(target, format=1, access_token=reply['access_token']))
    except ValueError as exc:
        raise CommunityError('The server returned an invalid credential.') from exc


def player_seed(local):
    """This player's key, made once in their Starter profile folder."""
    return player_identity.load_or_create(local)


ROLE = {'stable': 'production', 'test': 'test'}  # the servers each Starter channel belongs with


def channel_servers(servers, channel='stable'):
    """The servers a Starter of this channel belongs with: a test (dev) Starter only test servers, a stable
    Starter only production servers. Environments stay separate (DeadManWalking, Nov 30)."""
    role = ROLE.get(channel, 'production')
    return [s for s in servers if s.get('role') == role]


def login_order(servers, channel='stable', *, reconnect_server=None):
    """Try the server selected before a release switch, then the usual defaults for this channel."""
    return sorted(channel_servers(servers, channel),
                  key=lambda s: (s.get('server_id') != reconnect_server, s.get('id') != DEFAULT_SERVER))


def default_server(servers, channel='stable'):
    order = login_order(servers, channel)
    return order[0] if order else None
