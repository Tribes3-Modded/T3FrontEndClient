"""Build Direct Starter soundtrack blobs and embed their pins in client.py."""
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from map_soundtracks import source_tracks

CHUNK_BYTES = 768 * 1024


def build(directory, output, client_source):
    """Stage content-addressed media without changing the r12 updater inventory."""
    pins = {}
    assets = {}
    output.mkdir(parents=True, exist_ok=True)
    for name, path in source_tracks(directory).items():
        raw = path.read_bytes()
        chunks = []
        for offset in range(0, len(raw), CHUNK_BYTES):
            chunk = raw[offset:offset + CHUNK_BYTES]
            pin = sha256(chunk).hexdigest()
            assets[pin] = len(chunk)
            chunks.append((pin, len(chunk)))
            (output / f'starter-file-{pin}.bin').write_bytes(chunk)
        pins[name] = (sha256(raw).hexdigest(), tuple(chunks))

    module = (ROOT / 'map_soundtracks.py').read_text(encoding='utf-8')
    anchor = '_SIGNED_SOUNDTRACK_PLAYER = None'
    if client_source.count(anchor) != 1 or module.count('REMOTE_TRACKS = {}') != 1:
        raise ValueError('Missing soundtrack composition marker.')
    module = module.replace('REMOTE_TRACKS = {}', 'REMOTE_TRACKS = ' + repr(pins))
    client = client_source.replace(anchor, module + '\n_SIGNED_SOUNDTRACK_PLAYER = soundtrack_player', 1)
    compile(client, 'client.py', 'exec')
    (output / 'track-blobs.json').write_text(json.dumps(assets, sort_keys=True), encoding='ascii')
    return client.encode('utf-8'), assets
