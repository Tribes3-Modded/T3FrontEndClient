"""Get private access to a regional host through an existing GameServer01 identity."""
import re
from urllib.parse import urlsplit

from community_transport import CommunityError
from direct_network import ENROLL_ROUTE, MAX_DEVICES, TOKEN, read_json, validate_endpoint, validate_group, write_json
from server_directory import master_url


def known_primary_connection(root, local, validate):
    """Resume a previously enrolled GameServer01 group device in a fresh Starter."""
    profile = root/'primary-host.json'
    if not profile.is_file():
        return None
    descriptor = read_json(profile,4096)
    if (not isinstance(descriptor,dict) or set(descriptor)!={'host_id','endpoint'}
            or not isinstance(descriptor['host_id'],str) or not re.fullmatch('[0-9a-f]{32}',descriptor['host_id'])):
        raise CommunityError('Invalid GameServer01 profile.')
    origin = urlsplit(master_url((root/'coordinator.txt').read_text(encoding='ascii').strip()))
    host = validate_endpoint(descriptor['endpoint'])
    if host['hostname'].lower()!=origin.hostname or host['https_port']!=(origin.port or 443):
        raise CommunityError('GameServer01 profile does not match the coordinator.')
    enrolled = local/'hosts'/(descriptor['host_id']+'.json')
    if not enrolled.is_file():
        return None
    device = read_json(enrolled,16384)
    if (not isinstance(device,dict) or set(device)!={'access_token','device_id'}
            or type(device['device_id']) is not int or not 1<=device['device_id']<=MAX_DEVICES):
        return None
    return validate(dict(host,format=1,access_token=device['access_token']))


def coordinator_connection(root, local, current, validate, group_connection):
    origin = urlsplit(master_url((root/'coordinator.txt').read_text(encoding='ascii').strip()))
    def is_primary(connection):
        return bool(connection and connection['hostname'].lower()==origin.hostname
                    and connection['https_port']==(origin.port or 443))
    if is_primary(current):
        return current

    group = root/'group-invitation.json'
    if group.is_file() and is_primary(validate_group(read_json(group,16384))):
        return group_connection(root,local)
    saved = local/'connection.json'
    if saved.is_file():
        connection = validate(read_json(saved,16384))
        if is_primary(connection):
            return connection
    migrated = known_primary_connection(root,local,validate)
    if migrated is not None:
        return migrated
    raise CommunityError('Open Starter with your GameServer01 invitation to use automatic host access.')


def authorize_host(row, local, *, primary, client_factory, validate):
    # Only the listed target receives the one-use ticket. The existing central
    # credential is used exclusively on the trusted GameServer01 origin.
    coordinator = client_factory(primary)
    try:
        ticket = coordinator._request('regional-ticket',{'server_id':row['server_id']},use_lobby_token=False)
    finally:
        coordinator.close()
    token = ticket.get('ticket')
    if set(ticket)!={'ticket'} or not isinstance(token,str) or not TOKEN.fullmatch(token):
        raise CommunityError('GameServer01 returned invalid regional access.')

    ports = row['private_enrollment']
    endpoint = validate_endpoint({'hostname':row['hostname'],'public_address':row['address'],
                                  'https_port':row['port'],**ports})
    # The regional enrollment route authenticates with the ticket. The
    # placeholder bearer contains no private player or coordinator credential.
    joining = client_factory(dict(endpoint,format=1,access_token='_'*43))
    try:
        receipt = joining._request(ENROLL_ROUTE.removeprefix('/api/'),{'regional_ticket':token},use_lobby_token=False)
    finally:
        joining.close()
    if (set(receipt)!={'registered','device_id','access_token'} or receipt['registered'] is not True
            or type(receipt['device_id']) is not int or not 1<=receipt['device_id']<=MAX_DEVICES
            or not isinstance(receipt['access_token'],str) or not TOKEN.fullmatch(receipt['access_token'])):
        raise CommunityError('The regional host returned an invalid enrollment receipt.')
    connection = validate(dict(endpoint,format=1,access_token=receipt['access_token']))
    write_json(local/'directory-invitations'/(row['server_id']+'.json'),connection)
    return connection
