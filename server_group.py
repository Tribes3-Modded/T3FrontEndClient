"""The server group: our whitelisted servers, kept in git and mirrored to Cloudflare (#205).

``servers/server-group.json`` lists every server in the group with its address, ports, role and identity
key id. ``udp_ports`` ([first, last]) is given for servers that accept players directly. It changes only through reviewed pull requests, ships inside every Starter release (so a new
install knows the group without any server being up), and is mirrored to the content store so Starters can
refresh it. A server's role sets the release channel it runs: production servers run stable, test servers
run test. There is no master server: the list is a file, and each server answers for itself.
"""
import ipaddress
import json
import re
import urllib.parse

FORMAT = 1
PATH = 'servers/server-group.json'
ROLES = {'production': 'stable', 'test': 'test'}
ID = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?')
HOST = re.compile(r'[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?')
SERVER_ID = re.compile(r'[0-9a-f]{64}')
TEXT = re.compile(r'[^\x00-\x1f\x7f]{1,64}')
MAX_BYTES = 256 * 1024
MAX_SERVERS = 256
FIELDS = {'id', 'name', 'region', 'role', 'hostname', 'address', 'https_port', 'server_id'}


def channel(server):
    """The release channel a server runs, from its role."""
    return ROLES[server['role']]


def validate(doc):
    """The group's servers after checking every field; ValueError when anything is off."""
    if (not isinstance(doc, dict) or set(doc) != {'format', 'group', 'refresh', 'servers'} or doc['format'] != FORMAT
            or not isinstance(doc['group'], str) or not ID.fullmatch(doc['group'])
            or not isinstance(doc['servers'], list) or not 1 <= len(doc['servers']) <= MAX_SERVERS):
        raise ValueError('Invalid server group.')
    refresh = urllib.parse.urlsplit(doc['refresh']) if isinstance(doc['refresh'], str) else None
    if (refresh is None or refresh.scheme != 'https' or not refresh.hostname or refresh.query or refresh.fragment
            or refresh.username or refresh.password):
        raise ValueError('The server group refresh address must be a plain https address.')
    seen = {key: set() for key in ('id', 'hostname', 'server_id')}
    for server in doc['servers']:
        if not isinstance(server, dict) or not FIELDS <= set(server) <= FIELDS | {'udp_ports'}:
            raise ValueError('Invalid server entry.')
        ports = server.get('udp_ports', [1024, 1024])
        if (not isinstance(ports, list) or len(ports) != 2 or not all(type(p) is int for p in ports)
                or not 1024 <= ports[0] <= ports[1] <= 65535):
            raise ValueError(f'{server.get("id")!r}: udp_ports must be [first, last] between 1024 and 65535.')
        if (not isinstance(server['id'], str) or not ID.fullmatch(server['id'])
                or not all(isinstance(server[key], str) and TEXT.fullmatch(server[key]) for key in ('name', 'region'))
                or server['role'] not in ROLES
                or not isinstance(server['hostname'], str) or not HOST.fullmatch(server['hostname'])
                or type(server['https_port']) is not int or not 1 <= server['https_port'] <= 65535
                or not isinstance(server['server_id'], str) or not SERVER_ID.fullmatch(server['server_id'])):
            raise ValueError(f'Invalid server entry: {server.get("id")!r}')
        try:
            address = ipaddress.IPv4Address(server['address'])
        except (ipaddress.AddressValueError, TypeError) as exc:
            raise ValueError(f'{server["id"]}: address must be an IPv4 address.') from exc
        if not address.is_global:
            raise ValueError(f'{server["id"]}: address must be a public IPv4 address.')
        for key in seen:
            if server[key] in seen[key]:
                raise ValueError(f'Duplicate {key} in the server group: {server[key]}')
            seen[key].add(server[key])
    return doc['servers']


def load(raw):
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_BYTES:
        raise ValueError('The server group is missing or too large.')
    doc = json.loads(raw)
    validate(doc)
    return doc
