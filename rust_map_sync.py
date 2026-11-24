"""Fetch and validate the exact approved Rust map before Unreal starts."""
import http.client
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import uuid
from zipfile import BadZipFile

from community_transport import CommunityConnectionError, CommunityError, PinnedHTTPSConnection
from rust_map_package import ARCHIVE_ROUTE, MAP_ID, MAX_ARCHIVE_BYTES, SHA256, unzip_package, verify_package


def _download(lobby, fingerprint, destination):
    source = (lobby.test_source, 0) if lobby.test_source else None
    connection = PinnedHTTPSConnection(lobby.hostname, lobby.port, lobby.server_address,
                                       context=lobby.context, timeout=10, source_address=source)
    try:
        connection.request('GET', ARCHIVE_ROUTE + fingerprint, headers=lobby.request_headers())
        response = connection.getresponse()
        if response.status == 404:
            raise CommunityError('The host has no download for this Rust map version. Ask for the matching map package.')
        if response.status == 503:
            raise CommunityError('Rust map download is temporarily unavailable. Try joining again.')
        sizes = response.headers.get_all('Content-Length', [])
        if (response.status != 200 or response.getheader('Content-Type') != 'application/zip'
                or len(sizes) != 1 or not sizes[0].isascii() or not sizes[0].isdigit() or len(sizes[0]) > 9):
            raise CommunityError('The host returned an invalid Rust map download.')
        remaining = int(sizes[0])
        if not 0 < remaining <= MAX_ARCHIVE_BYTES:
            raise CommunityError('The Rust map archive exceeds the download size limit.')
        deadline = time.monotonic() + 90
        with destination.open('xb') as output:
            while remaining:
                chunk = response.read1(min(remaining, 128 * 1024))
                if not chunk or time.monotonic() > deadline:
                    raise CommunityConnectionError('The Rust map download did not finish. Try joining again.')
                output.write(chunk)
                remaining -= len(chunk)
    except (OSError, http.client.HTTPException) as exc:
        raise CommunityConnectionError('Could not download the Rust map over the lobby connection.') from exc
    finally:
        connection.close()


def map_for_match(lobby, authored, cache, map_id, fingerprint):
    if not MAP_ID.fullmatch(map_id) or not SHA256.fullmatch(fingerprint):
        raise CommunityError('The lobby returned an invalid Rust map identity.')
    versions = cache / fingerprint
    local = [authored / map_id] if authored is not None else []
    local.extend(sorted(versions.glob('package-*')))
    for candidate in local:
        try:
            verify_package(candidate, map_id=map_id, fingerprint=fingerprint)
        except (OSError, ValueError):
            continue
        return candidate
    try:
        versions.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='.download-', dir=versions) as temporary:
            staging = Path(temporary)
            archive = staging / 'map.zip'
            _download(lobby, fingerprint, archive)
            folder = staging / 'package'
            folder.mkdir()
            unzip_package(archive, folder)
            verify_package(folder, map_id=map_id, fingerprint=fingerprint)
            return folder.rename(versions / ('package-' + uuid.uuid4().hex))
    except (OSError, ValueError, BadZipFile, NotImplementedError) as exc:
        raise CommunityError('Could not verify and store the downloaded Rust map.') from exc
