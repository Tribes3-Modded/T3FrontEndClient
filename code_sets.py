"""Which client code set a server needs (T3BackEndServer#190).

The Starter keeps one code set per client release. Each carries ``RELEASE.json`` (release_contract) naming
its channel and tag. A server announces the client release it needs in ``/api/capabilities``; a server that
announces nothing counts as stable. This module only decides; downloading and switching code sets is the
updater's job.
"""
from pathlib import Path

from release_contract import (RELEASE_CAPABILITY, RELEASE_FILE, parse_tag, read_release_file,
                              release_announcement)

STABLE = 'stable'  # "the newest stable release", for a server that names none


def running_release(root):
    """This code set's release, or None for an unreleased build (no or unreadable RELEASE.json)."""
    path = Path(root) / RELEASE_FILE
    try:
        return read_release_file(path.read_bytes()) if path.is_file() else None
    except (OSError, ValueError):
        return None


def server_release(caps):
    """The release a server announced in its capabilities, or None (then it counts as stable)."""
    return release_announcement(caps.get(RELEASE_CAPABILITY)) if isinstance(caps, dict) else None


def needed_code_set(running, server):
    """None when this code set fits the server; else the client tag it needs, or STABLE for the newest stable."""
    if server is None:
        return None if running is None or running['channel'] == 'stable' else STABLE
    if running is not None and running['client'] == server['client']:
        return None
    return server['client']


def describe(running, server):
    """A one-line status for the player when the code set does not fit the server, else None."""
    needed = needed_code_set(running, server)
    if needed is None:
        return None
    mine = 'an unreleased build' if running is None else f'{running["channel"]} {running["version"]}'
    if needed == STABLE:
        return f'This server runs the stable release; this Starter runs {mine}.'
    channel, version = parse_tag(needed)
    return f'This server runs the {channel} release {version}; this Starter runs {mine}.'
