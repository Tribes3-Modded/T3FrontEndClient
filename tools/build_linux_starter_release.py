"""Build a versioned Linux Starter installer from a checksum-pinned Windows ZIP."""

import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from linux_release import CLIENT_ID, INSTALL_CHANNEL, INSTALL_RECORD, PLATFORM
from release_contract import read_release_file
from release_installs import InstallError, decode_record
from tools.build_starter_update import source_payload

ENTRY = 'Start Phoenix Rising Linux.sh'
CLIENT_MANIFEST = 'linux-client-manifest.json'
ARCHIVE = {'stable': 'Phoenix-Rising-Starter-Linux.run', 'test': 'Phoenix-Rising-Starter-Linux-Dev.run'}
ZIP_TIME = (2026, 1, 1, 0, 0, 0)
LINUX_MODULES = ('linux_launcher.py', 'linux_bootstrap.pyw', 'ubuntu_startup.py',
                 'ubuntu_starter.py', 'ubuntu_join_worker.py', 'ubuntu_menu.py', 'linux_release.py',
                 'player_key_backup.py',
                 'desktop_launcher.py', 'release_channel.py', 'release_installs.py', 'starter_tls.py',
                 'store_address.py')
SHA256 = re.compile(r'[0-9a-f]{64}')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

INSTALLER = '''
import argparse
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

NAME = @INSTALL_NAME@
ENTRY = 'Start Phoenix Rising Linux.sh'

def safe(name):
    path = PurePosixPath(name)
    return (bool(path.parts) and not path.is_absolute() and path.as_posix() == name
            and '..' not in path.parts and not any(ch in name for ch in ('\\\\', ':', chr(0))))

def copy_verified(archive, name, record, target):
    digest = hashlib.sha256()
    size = 0
    output = None if target is None else target.open('xb')
    try:
        with archive.open(name) as stream:
            while chunk := stream.read(1024**2):
                digest.update(chunk)
                size += len(chunk)
                if output is not None:
                    output.write(chunk)
    finally:
        if output is not None:
            output.close()
    if (size, digest.hexdigest()) != (record['bytes'], record['sha256']):
        raise ValueError('Installer file failed verification: ' + name)
    if target is not None and name.endswith('.sh'):
        target.chmod(0o755)

def run():
    launcher, offset, expected, *arguments = sys.argv[1:]
    parser = argparse.ArgumentParser(description='Install ' + NAME)
    parser.add_argument('--destination', type=Path)
    parser.add_argument('--install-only', action='store_true')
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args(arguments)
    with open(launcher, 'rb') as stream:
        stream.seek(int(offset))
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise ValueError('The installer payload checksum failed. Download the installer again.')
    with ZipFile(launcher) as archive:
        members = archive.namelist()
        ordered = json.loads(archive.read('package-manifest.json'))['files']
        records = {row['path']: row for row in ordered}
        if (len({name.casefold() for name in members}) != len(members)
                or not all(safe(name) for name in members) or len(records) != len(ordered)
                or set(members) != records.keys() | {'package-manifest.json'}):
            raise ValueError('The installer does not match its file inventory.')
        if args.verify:
            for name, record in records.items():
                copy_verified(archive, name, record, None)
            print(f'{NAME} verified ({len(records)} files).')
            return 0

        destination = (args.destination or Path.home()/'Games'/NAME).expanduser().absolute()
        destination.parent.mkdir(parents=True, exist_ok=True)
        lockfile = destination.with_name(destination.name + '.install-lock')
        with os.fdopen(os.open(lockfile, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), 'rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if destination.exists() or destination.is_symlink():
                marker = destination/'.phoenix-rising-installer-sha256'
                if (destination.is_symlink() or not marker.is_file()
                        or marker.read_text().strip() != expected or not (destination/ENTRY).is_file()):
                    raise ValueError(f'{destination} already exists. Choose a different install directory.')
            else:
                with TemporaryDirectory(prefix='.phoenix-rising-', dir=destination.parent) as temp:
                    root = Path(temp)/'client'
                    root.mkdir()
                    for name, record in records.items():
                        target = root/name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        copy_verified(archive, name, record, target)
                    (root/'package-manifest.json').write_bytes(archive.read('package-manifest.json'))
                    (root/'.phoenix-rising-installer-sha256').write_text(expected + '\\n')
                    root.rename(destination)
    print(f'Installed {NAME} in {destination}', flush=True)
    if args.install_only:
        return 0
    return subprocess.call(['/bin/sh', str(destination/ENTRY)])

try:
    sys.exit(run())
except (OSError, ValueError, BadZipFile) as problem:
    print('Phoenix Rising installer: ' + str(problem), file=sys.stderr)
    sys.exit(1)
'''

RUN_HEADER = '''
#!/bin/sh
set -eu
if [ "$(uname -m)" != x86_64 ]; then
    printf '%s\\n' 'Phoenix Rising requires x86-64 Linux or Steam Deck.' >&2
    exit 1
fi
archive=$(realpath -- "$0")
temporary=$(mktemp -d)
trap 'rm -rf -- "$temporary"' EXIT
trap 'exit 1' HUP INT TERM
head -c @END@ "$archive" | tail -c @SIZE@ > "$temporary/python.tar.gz"
digest=$(sha256sum < "$temporary/python.tar.gz")
if [ "@DOLLAR@{digest%% *}" != '@RUNTIME_HASH@' ]; then
    printf '%s\\n' 'The bundled Python runtime failed verification.' >&2
    exit 1
fi
tar -xzf "$temporary/python.tar.gz" -C "$temporary"
"$temporary/python/bin/python3" -I -B - "$archive" @END@ @PAYLOAD_HASH@ "$@" <<'PHOENIX_INSTALLER'
'''

def encoded(value):
    return (json.dumps(value, indent=2) + '\n').encode('utf-8')


def verified(path, expected):
    if not SHA256.fullmatch(expected) or digest(path) != expected:
        raise ValueError(f'{path.name} does not match its pinned SHA-256.')


def source_package(windows, expected_source):
    prefix = 'Client Files/'
    with zipfile.ZipFile(windows) as base:
        names = base.namelist()
        if len({name.casefold() for name in names}) != len(names):
            raise ValueError('Duplicate path in Windows Starter.')
        manifest_name = prefix + 'package-manifest.json'
        manifest = json.loads(base.read(manifest_name))
        payload, seen = {}, set()
        for row in manifest['files']:
            name = row['path']
            member = PurePosixPath(name)
            if (not member.parts or member.is_absolute() or '..' in member.parts or member.as_posix() != name
                    or any(character in name for character in (chr(92), ':', chr(0)))
                    or name.casefold() in seen or name.startswith(('content/', '.starter-update/'))
                    or member.name.lower() in {'group-invitation.json', 'server-access.json', 'connection.json',
                                               'player-identity.json', 'phoenix-rising-player-key.json',
                                               'manage-player-key.next'}):
                raise ValueError(f'Unexpected member in Windows Starter: {name}')
            data = base.read(prefix + name)
            if (len(data), sha(data)) != (row['bytes'], row['sha256']):
                raise ValueError(f'Windows Starter member failed verification: {name}')
            seen.add(name.casefold())
            payload[name] = data
        managed = {name[len(prefix):] for name in names if name.startswith(prefix) and not name.endswith('/')}
        if managed != payload.keys() | {'package-manifest.json'}:
            raise ValueError('Windows Starter contains unlisted Client Files.')
    release = read_release_file(payload['RELEASE.json'])
    provenance = json.loads(payload['SOURCE-INFO.json'])
    if (not re.fullmatch(r'[0-9a-f]{40}', expected_source)
            or provenance['source_commits']['frontend'] != expected_source
            or provenance['release'] != release['client']):
        raise ValueError('Windows Starter does not match the pinned frontend source and release.')
    return payload, manifest, release


def content_manifest(package_inventory, package_manifest, release, source_sha, created):
    # The updater must verify the inventory itself as well as everything listed in it.
    datetime.strptime(created, '%Y-%m-%dT%H:%M:%SZ')
    files = sorted([*package_inventory,
                    {'path': 'package-manifest.json', 'bytes': len(package_manifest),
                     'sha256': sha(package_manifest)}], key=lambda row: row['path'])
    return encoded({
        'format': 1, 'kind': 'client', 'id': CLIENT_ID, 'version': release['version'],
        'source_sha': source_sha, 'created': created,
        'total_bytes': sum(row['bytes'] for row in files), 'files': files,
    })


def build(windows, windows_sha256, runtime_path, runtime_sha256, source_sha, output, *, created=None, store=None):
    if store is not None and created is None:
        raise ValueError('The Linux install record needs the release creation time.')
    verified(windows, windows_sha256)
    verified(runtime_path, runtime_sha256)
    payload, manifest, release = source_package(windows, source_sha)
    payload = {name: data for name, data in payload.items() if not name.startswith(('Menu/', 'local-host/'))}
    tag = release['client']
    runtime = runtime_path.read_bytes()
    # Keep the Linux updater and the shared launcher modules it calls at the same revision.
    for name in ('direct_client.py', *LINUX_MODULES):
        payload[name] = source_payload(ROOT, name)
    payload['Start Community Starter.sh'] = (ROOT / 'branding/phoenix-rising-linux-runtime.sh').read_bytes()
    payload[ENTRY] = (
        '#!/bin/sh\nset -eu\nroot=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
        'exec /bin/sh "$root/Start Community Starter.sh" --ubuntu-native "$@"\n').encode()
    payload['Linux Python.tar.gz'] = runtime
    payload['Linux Python.sha256'] = (runtime_sha256 + '\n').encode()
    payload['linux-support.json'] = encoded({
        'platform': PLATFORM, 'release': tag, 'frontend_source_commit': source_sha,
        'gameplay_qualified': False, 'updates': 'Linux updates use GitHub release records',
        'windows_archive_sha256': windows_sha256, 'portable_runtime_sha256': runtime_sha256,
    })
    payload['README-FIRST-LINUX.txt'] = (
        f'Phoenix Rising Linux Starter {tag}\n\n'
        'Open Start Phoenix Rising Linux.sh. In Steam Setup, copy the launch option. In Steam, '
        'enable Proton under TRIBES 3: Rivals > Properties > Compatibility. Paste the entire line '
        'into Properties > General > Launch Options, including %command%. Return to Starter to join.\n\n'
        'Stable lists production servers. Beta lists test servers. Use Settings to switch channels '
        'once a verified Linux release is available. Keep the same Steam launch option. '
        'Community maps download when needed.\n\n'
        'A release that carries the in-game menu opens in it once the launch option from Steam Setup is saved in '
        'Steam. Steam starts TRIBES 3 for the menu, so keep Steam signed in. If the menu '
        'cannot open, this launcher opens instead and says why. To keep this launcher, start with '
        'PHOENIX_STARTER_CLASSIC=1.\n\n'
        'In the in-game menu the game keeps keyboard focus while you click in the panels; click a text '
        'field to type in it. If your desktop says the game is not responding, choose Wait: the menu '
        'comes back by itself. It happens most while you share or record your screen. On GNOME you can '
        'raise the limit with: gsettings set org.gnome.mutter check-alive-timeout 60000\n\n'
        'Three switches go in front of the Steam launch option, for comparing: PHOENIX_PANEL_ACTIVATES=1 '
        'lets a click give the panels focus, as on Windows. PHOENIX_MENU_BORDERLESS=1 runs the menu in '
        'a borderless window the size of the screen (not yet tried in game). PHOENIX_MENU_OWN_FOLDER=1 '
        'gives the menu a game folder of its own on every start, as before 2026.12.11; use it if matches '
        'will not start from the menu.\n').encode()
    manifest.update(platform=PLATFORM, build_id=f'Phoenix-Rising-Starter-Linux-{tag}',
                    qualification='linux-installer-candidate')
    for key in list(manifest):
        if key.startswith(('starter_update_', 'linux_starter_update_')):
            del manifest[key]
    manifest['files'] = [{'path': name, 'bytes': len(raw), 'sha256': sha(raw)}
                         for name, raw in sorted(payload.items())]
    payload['package-manifest.json'] = encoded(manifest)
    update_inventory = None
    install_record = None
    if created is not None:
        update_inventory = content_manifest(manifest['files'], payload['package-manifest.json'],
                                            release, source_sha, created)
    if store is not None:
        issued = datetime.strptime(created, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
        install_record = encoded({
            'channel': INSTALL_CHANNEL, 'tag': tag, 'store': store.rstrip('/'),
            'manifest': f'clients/{CLIENT_ID}/{release["version"]}.json',
            'manifestSha256': sha(update_inventory), 'issued': int(issued.timestamp()),
        })
        decode_record(install_record, tag, now=int(issued.timestamp()), install_channel=INSTALL_CHANNEL)
    binary = io.BytesIO()
    with zipfile.ZipFile(binary, 'w', zipfile.ZIP_DEFLATED, compresslevel=5) as archive:
        for name, raw in sorted(payload.items()):
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.create_system = 3
            info.external_attr = (0o100755 if name.endswith('.sh') else 0o100644) << 16
            compression = zipfile.ZIP_STORED if name.endswith('.tar.gz') else zipfile.ZIP_DEFLATED
            archive.writestr(info, raw, compress_type=compression, compresslevel=5)
    zipped = binary.getvalue()
    header = RUN_HEADER.lstrip('\n') + INSTALLER + '\nPHOENIX_INSTALLER\nexit $?\n'
    header = header.replace('@INSTALL_NAME@', repr(f'Phoenix Rising Linux {tag}'))
    header = header.replace('@DOLLAR@', '$').replace('@SIZE@', str(len(runtime)))
    header = header.replace('@RUNTIME_HASH@', runtime_sha256).replace('@PAYLOAD_HASH@', sha(zipped))
    end = '{:012d}'.format(len(header.encode()) + len(runtime) + (12 - len('@END@')) * header.count('@END@'))
    header = header.replace('@END@', end).encode('utf-8')
    assert len(header) + len(runtime) == int(end)
    output.mkdir(parents=True, exist_ok=True)
    artifact = output / ARCHIVE[release['channel']]
    with artifact.open('xb') as stream:
        stream.write(header)
        stream.write(runtime)
        stream.write(zipped)
    hash_value = digest(artifact)
    artifact.with_suffix('.run.sha256').write_bytes(f'{hash_value}  {artifact.name}\n'.encode('ascii'))
    if update_inventory is not None:
        (output / CLIENT_MANIFEST).write_bytes(update_inventory)
    if install_record is not None:
        (output / INSTALL_RECORD).write_bytes(install_record)
    return artifact


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--windows-zip', type=Path, required=True)
    parser.add_argument('--windows-sha256', required=True)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--runtime-sha256', required=True)
    parser.add_argument('--frontend-sha', required=True, help='Full frontend commit from the release build plan')
    parser.add_argument('--output', type=Path, required=True, help='Output directory')
    parser.add_argument('--created', help='Release plan UTC timestamp, to also write the Linux content manifest')
    parser.add_argument('--store', help='HTTPS store URL, to also write the Linux install record')
    args = parser.parse_args()
    try:
        artifact = build(args.windows_zip, args.windows_sha256, args.runtime, args.runtime_sha256,
                         args.frontend_sha, args.output, created=args.created, store=args.store)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, InstallError) as exc:
        parser.exit(1, f'Linux Starter build failed: {exc}\n')
    print(artifact)


if __name__ == '__main__':
    main()
