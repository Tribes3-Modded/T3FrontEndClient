"""Build a signed, cumulative Community Starter index and its content-addressed files."""
import argparse
from base64 import b64decode, b64encode, b85encode
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import tokenize
import zlib


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from direct_update_contract import LINUX_INDEX
from starter_update import (ASSET_PACK_FILES, CHANNEL, DIRECT_CHANNEL, INDEX, LINUX_CHANNEL, LINUX_CHUNK_BYTES,
                            MAX_FILE, TA_MOVEMENT_FILES, UPDATE_CHANNELS, VEHICLE_FILES, decode_index, encoded, sha)


def client_entry_payload(raw, root):
    """Embed a Lua dependency without adding a new path to older updater allowlists."""
    module = root/'runtime-fixes/projectile_inheritance.lua'
    if module.resolve(strict=True) != module:
        raise ValueError('Linked source is not permitted: projectile inheritance runtime')
    marker = b'_SIGNED_PROJECTILE_INHERITANCE_MODULE = None'
    if raw.count(marker) != 1:
        raise ValueError('Missing projectile inheritance slot in the canonical client entry.')
    literal = ascii(module.read_text(encoding='utf-8')).encode('ascii')
    return raw.replace(marker, b'_SIGNED_PROJECTILE_INHERITANCE_MODULE = ' + literal)


def bundled_client_entry(raw, weather):
    # Older signed-updater bootstraps cannot add a new Lua inventory path.
    marker = b'_SIGNED_WEATHER_MODULE = None'
    if raw.count(marker) != 1 or not weather:
        raise ValueError('The canonical Starter weather runtime cannot be bundled.')
    return raw.replace(marker, b'_SIGNED_WEATHER_MODULE = ' + repr(weather).encode('ascii'), 1)


def soundtrack_entry(raw, root):
    source = root/'map_soundtracks.py'
    if source.resolve(strict=True) != source:
        raise ValueError('Linked soundtrack source is not permitted.')
    marker = b'_SIGNED_SOUNDTRACK_PLAYER = None'
    if raw.count(marker) != 1:
        raise ValueError('Missing canonical soundtrack player marker.')
    module = source.read_bytes()
    return raw.replace(marker, module + b'\n_SIGNED_SOUNDTRACK_PLAYER = soundtrack_player', 1)


def bundled_boundary_launcher(raw, root):
    source = root / 'boundary_controls.py'
    if source.resolve(strict=True) != source:
        raise ValueError('Linked source is not permitted: boundary controls')
    marker = (b'from boundary_controls import BoundaryDialog, mode_selection, mode_values, '
              b'summary as boundary_summary, with_mode')
    # FIX(gameplay-field) T3BackEndServer#992
    # Depends on: desktop_launcher.py importing these lines exactly as written here.
    gameplay = (b'from boundary_controls import GameplayDialog, gameplay_rows, gameplay_sections, gameplay_summary, '
                b'supported_gameplay')
    # FIX(lobby-choices-kept) #826
    # Depends on: desktop_launcher.py importing this line exactly as written here.
    choices = (b'from boundary_controls import KEPT_ANOTHER, NOT_CONFIRMED, ChoicesNotice, choice_label, choice_text, '
               b'plan_choices, same_choice, saved_choices, send_choices')
    # FIX(speed-caps-lift) T3BackEndServer#1494: the Speed caps field's wording comes from boundary_controls too.
    # Depends on: desktop_launcher.py importing this line exactly as written here.
    speed = b'from boundary_controls import SPEED_CAP_CHOICES, parse_speed_cap, speed_cap_text'
    if raw.count(marker) != 1 or raw.count(gameplay) != 1 or raw.count(choices) != 1 or raw.count(speed) != 1:
        raise ValueError('Missing canonical launcher boundary import.')
    # The same bundled source defines these.
    raw = raw.replace(gameplay, b'', 1).replace(choices, b'', 1).replace(speed, b'', 1)
    return raw.replace(marker, source.read_bytes() + b'\nboundary_summary = summary', 1)


def replace_slot(raw, name, value):
    marker = name.encode('ascii')
    if raw.count(marker) != 1:
        raise ValueError('Missing canonical Starter payload slot: ' + name)
    return raw.replace(marker, marker.split(b' = ', 1)[0] + b' = ' + repr(value).encode('ascii'), 1)


def skin_art(root, names):
    artwork = {}
    for name in names:
        source = root / 'branding' / name
        if source.resolve(strict=True) != source:
            raise ValueError('Linked Starter artwork is not permitted: ' + name)
        artwork[name] = b85encode(source.read_bytes())
    return artwork


# The launcher's artwork rides in two allowlisted modules whose code rarely changes, not in desktop_launcher.py
# (#345): the launcher stays far under MAX_FILE, every installed updater already accepts both paths, and the
# Starter skips a file whose bytes and sha256 it already has, so a launcher-only update downloads only the
# launcher. Packing is deterministic (fixed order, base85, zlib level 9), so unchanged art gives the same bytes.
LAUNCHER_ART = ('phoenix-world.png', 'phoenix-icon.png', 'phoenix-emblem.png', 'blood-eagle-world.png')
ART_CARRIER = 'startup_paths.py'
ICON_CARRIER = 'startup_timing.py'
LAUNCHER_CARRIERS = (ART_CARRIER, ICON_CARRIER)
# Warn while a signed file still fits, so the next change does not find the limit first.
WARN_FRACTION = 0.9


def launcher_icon(root):
    icon = root / 'branding' / 'phoenix.ico'
    if icon.resolve(strict=True) != icon:
        raise ValueError('Linked Starter icon is not permitted.')
    return b85encode(zlib.compress(icon.read_bytes(), 9))


def with_launcher_carriers(paths):
    """A launcher update also carries its artwork modules; unchanged ones are not downloaded again."""
    return set(paths) | set(LAUNCHER_CARRIERS) if 'desktop_launcher.py' in paths else set(paths)


def with_match_runtime(paths, channel):
    """Keep station input, pack verification and the in-game adapters at the same revision."""
    dependencies = {'client.py', 'community_game.py', 'community_transport.py', 'desktop_launcher.py',
                    'map_sync.py', 'player_profile.py', 'runtime_health.py', 'lua/client.lua',
                    *TA_MOVEMENT_FILES, *ASSET_PACK_FILES, *VEHICLE_FILES}
    if channel in (DIRECT_CHANNEL, LINUX_CHANNEL):
        dependencies.add('direct_client.py')
    if channel == LINUX_CHANNEL:
        dependencies.update(('ubuntu_starter.py', 'ubuntu_join_worker.py'))
    return set(paths) | dependencies if dependencies.intersection(paths) else set(paths)


def bundled_armor_viewport(raw, root):
    direct = root / 'experimental' / 'direct-hosting'
    viewport = direct / 'src' / 'armor_viewport.py'
    models = direct / 'armor-model-blobs.json'
    if any(path.resolve(strict=True) != path for path in (viewport, models)):
        raise ValueError('Linked Starter armor sources are not permitted.')
    marker = b'from armor_viewport import ArmorViewport, decode_model, read_model'
    if raw.count(marker) != 1:
        raise ValueError('Missing canonical Starter armor viewport import.')
    raw = raw.replace(marker, viewport.read_bytes().rstrip(b'\n'), 1)
    catalog = {tuple(key.split('/', 1)): value for key, value in json.loads(models.read_bytes()).items()}
    return replace_slot(raw, 'ARMOR_MODEL_BLOBS = {}', catalog)


def signed_launcher_payload(raw, root):
    bundled = bundled_boundary_launcher(raw, root)
    if len(bundled) <= MAX_FILE:
        return bundled
    # The existing signed updater accepts at most 1 MiB. Strip comments from
    # the bundled copy while keeping source line numbers and encoding declarations.
    lines = bundled.decode('utf-8').split('\n')
    for token in tokenize.tokenize(io.BytesIO(bundled).readline):
        row, column = token.start
        if token.type == tokenize.COMMENT and row > 2:
            lines[row - 1] = lines[row - 1][:column].rstrip()
    return '\n'.join(lines).encode('utf-8')


def source_payload(root, name, *, windows_revision=None):
    if name in ('direct_client.py', 'direct_network.py'):
        source = root / 'experimental/direct-hosting/src' / name
    else:
        source = root / ('client_entry.py' if name == 'client.py' else name)
    if source.resolve(strict=True) != source:
        raise ValueError('Linked source is not permitted: ' + name)
    raw = source.read_bytes()
    if name == 'client.py':
        raw = client_entry_payload(raw, root)
        weather = root / 'lua/weather.lua'
        if weather.resolve(strict=True) != weather:
            raise ValueError('Linked weather runtime source is not permitted.')
        raw = bundled_client_entry(raw, weather.read_bytes())
        raw = soundtrack_entry(raw, root)
    if name == 'desktop_launcher.py':
        raw = signed_launcher_payload(raw, root)
    if name == ART_CARRIER:
        raw = replace_slot(raw, 'LAUNCHER_ART = {}', skin_art(root, LAUNCHER_ART))
    if name == ICON_CARRIER:
        raw = replace_slot(raw, "LAUNCHER_ICON_DEFLATE = b''", launcher_icon(root))
    if name == 'player_profile.py':
        # The launcher already reads artwork from this paired update file.
        names = ('blood-eagle-emblem.png', 'blood-eagle-2-world.png', 'blood-eagle-2-emblem.png',
                 'diamond-sword-world.png', 'diamond-sword-emblem.png')
        raw = replace_slot(raw, 'STARTER_SKIN_ART = {}', skin_art(root, names))
    if name == 'direct_client.py':
        raw = bundled_armor_viewport(raw, root)
    if name == 'ubuntu_starter.py':
        marker = b'SOURCE_STARTER_REVISION = None'
        if raw.count(marker) != 1:
            raise ValueError('Missing Ubuntu launcher source revision marker.')
        raw = raw.replace(marker, f'SOURCE_STARTER_REVISION = {windows_revision}'.encode('ascii'), 1)
    return raw


BRIDGE_MARKER = b'# --- Starter bridge to versioned releases (tools/build_starter_update.py --bridge) ---'
BRIDGE_ENTRY = b'def main(root=ROOT, *, on_ready=None):'
BRIDGE_TAIL = b"if __name__=='__main__':main()"
BRIDGE_WRAPPER = b"""_starter_bridge_main = main


def main(root=ROOT, *, on_ready=None):
    try:
        import sys, types
        bridge = types.ModuleType('starter_bridge')
        bridge.__file__ = '<starter bridge: starter_bridge.py>'
        exec(compile(_STARTER_BRIDGE_SOURCE, bridge.__file__, 'exec'), bridge.__dict__)
        sys.modules['starter_bridge'] = bridge
        bridge.load_embedded(_STARTER_BRIDGE_EMBEDDED)
    except Exception:
        import traceback
        traceback.print_exc()
        return _starter_bridge_main(root, on_ready=on_ready)
    return bridge.start(root, _starter_bridge_main, on_ready=on_ready)
"""


def bridged_direct_client(previous, root):
    """The published direct_client.py with starter_bridge appended and its main wrapped (#179).

    Works on the bytes old Starters already run, so nothing else about them changes. The old updater cannot
    add files, so the bridge and the two release modules it needs travel inside this one as source text.
    """
    from starter_bridge import EMBEDDED_ORDER
    if BRIDGE_MARKER in previous or previous.count(BRIDGE_ENTRY) != 1:
        raise ValueError('The published direct_client.py is already bridged or has no known entry point.')
    sources = {}
    for name in ('starter_bridge', *EMBEDDED_ORDER):
        source = root / (name + '.py')
        if source.resolve(strict=True) != source:
            raise ValueError('Linked source is not permitted: ' + name)
        sources[name] = source.read_text(encoding='utf-8')
        if name == 'starter_tls':
            roots = root / 'third_party' / 'certifi' / 'ca-bundle.crt'
            if roots.resolve(strict=True) != roots:
                raise ValueError('Linked trust bundle is not permitted.')
            marker = 'EMBEDDED_ROOTS = None'
            if sources[name].count(marker) != 1:
                raise ValueError('Missing canonical Starter trust bundle slot.')
            license_path = roots.with_name('LICENSE')
            if license_path.resolve(strict=True) != license_path:
                raise ValueError('Linked CA license is not permitted.')
            license_notice = '\n'.join('# ' + line for line in license_path.read_text(encoding='ascii').splitlines())
            sources[name] = sources[name].replace(marker, 'EMBEDDED_ROOTS = ' + repr(roots.read_text(encoding='ascii')), 1)
            sources[name] = license_notice + '\n' + sources[name]
        compile(sources[name], name + '.py', 'exec')
    embedded = {name: sources[name] for name in EMBEDDED_ORDER}
    block = b'\n'.join((
        BRIDGE_MARKER,
        b'_STARTER_BRIDGE_SOURCE = ' + ascii(sources['starter_bridge']).encode('ascii'),
        b'_STARTER_BRIDGE_EMBEDDED = ' + ascii(embedded).encode('ascii'),
        BRIDGE_WRAPPER))
    body = previous.rstrip(b'\r\n')
    tail = b''
    if body.endswith(BRIDGE_TAIL):  # keep "run as a script" last, so it runs the wrapped main
        body, tail = body[:-len(BRIDGE_TAIL)].rstrip(b'\r\n'), b'\n\n' + BRIDGE_TAIL + b'\n'
    return body + b'\n\n\n' + block + tail


def bridge_payloads(previous, folder, root):
    """{name: bytes} for a bridge revision: every published file unchanged except direct_client.py."""
    result = {}
    for name, row in previous['files'].items():
        raw = (Path(folder) / ('starter-file-' + row['sha256'] + '.bin')).read_bytes()
        if (len(raw), sha(raw)) != (row['bytes'], row['sha256']):
            raise ValueError('A published Starter file does not match the previous index: ' + name)
        result[name] = bridged_direct_client(raw, root) if name == 'direct_client.py' else raw
    if 'direct_client.py' not in result:
        raise ValueError('The previous index does not manage direct_client.py.')
    return result


def add_payload(name, raw, files, payloads, *, channel, log=print):
    if not 0 < len(raw) <= MAX_FILE:
        raise ValueError(f'Unsupported Starter update file size: {name} is {len(raw):,} bytes '
                         f'(signed files are 1 to {MAX_FILE:,} bytes).')
    if len(raw) > WARN_FRACTION * MAX_FILE:
        log(f'warning: {name} is {len(raw):,} bytes, {len(raw) / MAX_FILE:.0%} of the {MAX_FILE:,}-byte signed '
            f'file limit; move embedded data out before it grows further.')
    if name.endswith(('.py', '.pyw')):
        compile(raw, name, 'exec')
    digest = sha(raw)
    files[name] = {'bytes': len(raw), 'sha256': digest}
    pieces = [raw]
    if channel == LINUX_CHANNEL and len(raw) > LINUX_CHUNK_BYTES:
        pieces = [raw[start:start + LINUX_CHUNK_BYTES] for start in range(0, len(raw), LINUX_CHUNK_BYTES)]
        files[name]['chunks'] = [sha(part) for part in pieces]
    for part in pieces:
        payloads['starter-file-' + sha(part) + '.bin'] = part


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--certificate', help='Current user signing certificate thumbprint')
    parser.add_argument('--unsigned', action='store_true',
                        help='Write the files and the unsigned index payload for checking; not publishable')
    parser.add_argument('--bridge', type=Path, metavar='FOLDER',
                        help='Build the bridge to versioned releases (#179) from the published files in FOLDER '
                             '(starter-file-<sha256>.bin of --previous); only direct_client.py changes')
    parser.add_argument('--channel', choices=UPDATE_CHANNELS, default=CHANNEL)
    parser.add_argument('--previous', type=Path, help='Last published signed index')
    parser.add_argument('--windows-index', type=Path, help='Paired signed Windows Direct index for a Linux update')
    parser.add_argument('files', nargs='*', help='Client package paths to add to the managed inventory')
    args = parser.parse_args()
    if bool(args.certificate) == args.unsigned:
        parser.error('Give --certificate to sign, or --unsigned to build files for checking only.')
    if args.bridge is not None and (args.channel != DIRECT_CHANNEL or args.previous is None or args.files):
        parser.error('--bridge needs --channel ' + DIRECT_CHANNEL + ', --previous and no file names.')
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        raise ValueError('Keep update artifacts outside the source checkout.')
    if subprocess.check_output(['git', '-c', 'safe.directory=' + ROOT.as_posix(), '-C', str(ROOT),
                                'status', '--porcelain']).strip():
        raise ValueError('Commit the client source before building a signed update.')
    linux = args.channel == LINUX_CHANNEL
    if linux and (args.previous is None or args.windows_index is None):
        parser.error('Linux updates require the previous Linux index and the paired Windows Direct index.')
    if not linux and args.windows_index is not None:
        parser.error('The paired Windows index is used only with the Linux channel.')
    windows_revision = (decode_index(args.windows_index.read_bytes(), channel=DIRECT_CHANNEL)['revision']
                        if linux else None)
    paths = set(args.files)
    revision = 1
    if args.previous:
        raw = args.previous.read_bytes()
        envelope = json.loads(raw)
        # The publisher can renew a previously signed index after it expires.
        issued = json.loads(b64decode(envelope['payload'], validate=True))['issued']
        previous = decode_index(raw, channel=args.channel, now=issued)
        paths.update(previous['files'])
        revision = previous['revision'] + 1
    paths = with_launcher_carriers(with_match_runtime(paths, args.channel))
    if not paths or not paths <= UPDATE_CHANNELS[args.channel][1]:
        raise ValueError('Select existing supported Starter package files.')
    files, payloads = {}, {}
    bridged = bridge_payloads(previous, args.bridge, ROOT) if args.bridge is not None else None
    for name in sorted(bridged if bridged is not None else paths):
        raw = bridged[name] if bridged is not None else source_payload(ROOT, name, windows_revision=windows_revision)
        add_payload(name, raw, files, payloads, channel=args.channel)
    now = int(time.time())
    payload = encoded({'channel': args.channel, 'revision': revision, 'issued': now, 'expires': now + 90 * 86400,
                       'files': files})
    if args.unsigned:
        output.mkdir(parents=True, exist_ok=False)
        for name, raw in payloads.items():
            (output / name).write_bytes(raw)
        (output / 'unsigned-payload.json').write_bytes(payload)
        print(f'Unsigned Starter revision {revision} with {len(files)} managed file(s): for checking only.', flush=True)
        return
    with tempfile.TemporaryDirectory() as directory:
        unsigned = Path(directory) / 'payload.json'
        signature = Path(directory) / 'signature.bin'
        unsigned.write_bytes(payload)
        subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', '-File',
                        str(ROOT / 'tools/sign_starter_update.ps1'), '-Thumbprint', args.certificate,
                        '-Payload', str(unsigned), '-Signature', str(signature)], check=True)
        index = encoded({'payload': b64encode(payload).decode(), 'signature': b64encode(signature.read_bytes()).decode()})
    assert decode_index(index, channel=args.channel)['revision'] == revision
    output.mkdir(parents=True, exist_ok=False)
    for name, raw in payloads.items():
        (output / name).write_bytes(raw)
    (output / (LINUX_INDEX if linux else INDEX)).write_bytes(index)
    print(f'Signed Starter revision {revision} with {len(files)} managed file(s).', flush=True)


if __name__ == '__main__':
    main()
