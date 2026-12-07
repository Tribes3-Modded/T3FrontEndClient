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
CACHE = 'server-group.json'
TEST_CACHE = 'server-group-test.json'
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


def load_group(root, cache_folder, *, channel='stable', fetch=_download):
    """The group's servers: refreshed from Cloudflare when possible, else the last good or built-in copy."""
    test_channel = channel == 'test'
    cache = pathlib.Path(cache_folder) / (TEST_CACHE if test_channel else CACHE)
    known = None
    for path in (cache, pathlib.Path(root) / server_group.PATH):
        try:
            known = server_group.load(path.read_bytes())
            break
        except (OSError, ValueError):
            continue
    url = known['refresh'] if known is not None else FALLBACK_REFRESH
    if test_channel:
        url = urljoin(url, TEST_CACHE)
    try:
        for attempt, address in enumerate(candidates(url)):
            try:
                raw = fetch(address, server_group.MAX_BYTES)
                break
            except OSError:
                if attempt == len(candidates(url)) - 1:
                    raise
        fresh = server_group.load(raw)
        if known is None or fresh['group'] == known['group']:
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
    from direct_client import CommunityError, DirectClient, validate_connection
    from direct_network import ENROLL_ROUTE
    client = client or DirectClient
    route = ENROLL_ROUTE.removeprefix('/api/')
    provisional = dict(target, format=1, access_token=secrets.token_urlsafe(32))
    with closing(client(provisional, ssl_context=ssl_context)) as candidate:
        challenge = candidate._request(route, {'playerChallenge': True}, use_lobby_token=False).get('challenge')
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
