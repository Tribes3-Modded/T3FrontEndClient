"""Resolve signed official IDs locally and project declarative designs into owned game sessions."""
import os
import re
import threading
import time

from community_transport import CommunityError
from skin_contract import DECALS, validate_designs

MAX_PLAYERS = 64
MAX_BYTES = 96 * 1024


def _lines(player, selected, catalog):
    for design in validate_designs(selected):
        if 'official' in design:
            entry = catalog.get(design['official'])
            if not entry or entry['design']['target'] != design['target']:
                continue
            design, = validate_designs([entry['design']])
        yield '{} {} {} {} {} {} {}\n'.format(
            player, design['target'], design['base'][1:], design['accent'][1:],
            design['metallic'], design['glow'], DECALS.index(design['decal']))


def remote_snapshot(response, match, round_id, catalog):
    if (not isinstance(response, dict) or response.get('matchId') != match
            or response.get('round') != round_id or type(response.get('round')) is not type(round_id)):
        raise ValueError('Skin snapshot belongs to another match.')
    players = response.get('designs')
    if not isinstance(players, dict) or len(players) > MAX_PLAYERS:
        raise ValueError('Invalid Skin Studio snapshot.')
    lines = []
    for player, selection in players.items():
        if not isinstance(player, str) or not re.fullmatch('(?:0|[1-9][0-9]{0,9})', player) or int(player) >= 2**31:
            raise ValueError('Invalid native player ID.')
        lines.extend(_lines(player, selection, catalog))
    return lines


def write_snapshot(path, lines):
    data = (str(int(time.time())) + '\n' + ''.join(lines) + 'end\n').encode('ascii')
    if len(data) > MAX_BYTES:
        raise ValueError('Skin snapshot too large.')
    temp = path.with_suffix('.tmp')
    temp.write_bytes(data)
    os.replace(temp, path)


def _poll(stop, artifacts, lobby, state, package, match, round_id, watch_id, remote, legacy):
    from official_skins import official_designs
    from skin_studio import equipped_designs
    # A stalled HTTPS request must never expire a private design.
    output = artifacts / ('studio-remote.txt' if remote else 'studio-local.txt')
    sent, refresh = None, 0
    while not stop.is_set():
        try:
            if not (artifacts / 'studio.ready').is_file():
                stop.wait(.5)
                continue
            catalog = official_designs(state, package)
            if remote:
                selected = None
                if watch_id is None:
                    selected = [row for row in equipped_designs(state, shared=True)
                                if row['target'] not in legacy and (
                                    row['official'] in catalog and row['official'] in lobby.official_skins
                                    if 'official' in row else lobby.can_share_designs is True)]
                # A policy read can briefly fail closed. Refresh periodically even if the UI stays idle.
                publish = selected != sent or time.monotonic() >= refresh
                response = lobby.weapon_finishes(match, watch_id=watch_id, studio=True,
                                                 designs=selected if publish else None, round_id=round_id)
                lines = remote_snapshot(response, match, round_id, catalog)
                if not stop.is_set() and watch_id is None:
                    if publish:
                        sent, refresh = selected, time.monotonic() + 30
                    lobby.can_share_designs = response.get('canShareDesigns') is True
                    ids = response.get('officialSkins')
                    lobby.official_skins = tuple(ids) if (isinstance(ids, list) and len(ids) <= 128
                                                         and all(isinstance(i, str) for i in ids)) else ()
            else:
                # Every viewer needs the art. Apply the owner's grant only on the personal path.
                permitted = getattr(lobby, 'official_skins', ())
                local_catalog = {key: item for key, item in catalog.items()
                                 if not item.get('requiresGrant', False) or key in permitted}
                choices = [r for r in equipped_designs(state) if r['target'] not in legacy]
                lines = list(_lines('self', choices, local_catalog))
            if not stop.is_set():
                write_snapshot(output, lines)
        except (CommunityError, ValueError, OSError, RecursionError):
            pass  # Native projection restores stock when a snapshot expires.
        stop.wait(2 if remote else 1)


def start_studio(stop, artifacts, lobby, state, package, match, public_round, watch_id, legacy):
    round_id = None
    if public_round is not None:
        match, round_id = public_round
    remote = (getattr(lobby, 'skin_studio_supported', False) is True and isinstance(match, str)
              and re.fullmatch('[0-9a-f]{32}', match) is not None)
    for network in (False, True):
        if (network and not remote) or (not network and watch_id is not None):
            continue
        threading.Thread(target=_poll, args=(stop, artifacts, lobby, state, package, match,
                                             round_id, watch_id, network, legacy),
                         name='studio-sync' if network else 'studio-local', daemon=True).start()
