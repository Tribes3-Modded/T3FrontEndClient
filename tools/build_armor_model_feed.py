"""Pack qualified textured suit models for the existing Direct Starter feed."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
import lzma
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
DIRECT = ROOT / 'experimental/direct-hosting/src'
sys.path.insert(0, str(DIRECT))
from armor_viewport import decode_model

CHUNK_SIZE = 768 * 1024


def pack_suit(path):
    raw = path.read_bytes()
    model = decode_model(raw)
    if model.texture is None or model.count <= 10000:
        raise ValueError(f'Missing detailed geometry or texture: {path.name}')
    compressed = lzma.compress(raw, preset=3)
    if lzma.decompress(compressed, memlimit=32 * 1024 * 1024) != raw:
        raise ValueError(f'Invalid compressed model: {path.name}')
    return len(raw), compressed


def build(models, output, client):
    sources = json.loads((models/'native-sources.json').read_bytes())
    entries = {(weight, suit):models/f'{weight.lower()}-{suit}.t3m' for weight, suit, *_ in sources}
    if len(entries) != len(sources) or any(
        weight not in ('Light', 'Medium', 'Heavy') or not re.fullmatch(r'[a-z0-9-]{1,48}', suit)
        for weight, suit in entries
    ):
        raise ValueError('Invalid or duplicate model keys in the verified source inventory.')
    if {path.name for path in entries.values()} != {path.name for path in models.glob('*.t3m')}:
        raise ValueError('The previews do not match the verified source inventory.')
    output.mkdir(exist_ok=True)
    model_index, blobs = {}, {}
    with ProcessPoolExecutor(max_workers=4) as pool:
        for key, (size, compressed) in zip(entries, pool.map(pack_suit, entries.values())):
            chunks = []
            for offset in range(0, len(compressed), CHUNK_SIZE):
                data = compressed[offset:offset+CHUNK_SIZE]
                digest = sha256(data).hexdigest()
                target = output/f'starter-file-{digest}.bin'
                if digest not in blobs:
                    if target.exists():
                        if target.read_bytes() != data:
                            raise ValueError(f'Existing content-addressed blob differs: {digest}')
                    else:
                        with target.open('xb') as stream:
                            stream.write(data)
                    blobs[digest] = len(data)
                chunks.append((digest, len(data)))
            model_index[key] = (size, tuple(chunks))
            if len(model_index) % 50 == 0:
                print(f'{len(model_index)} / {len(entries)} models packed', flush=True)

    text = client.read_text(encoding='utf-8')
    marker = re.compile(r'^ARMOR_MODEL_BLOBS = .*$', re.MULTILINE)
    if len(marker.findall(text)) != 1:
        raise ValueError('The Direct Starter model index was not found.')
    replacement = 'ARMOR_MODEL_BLOBS = ' + repr(model_index)
    if 'def decode_model(' not in text:
        viewer = (DIRECT/'armor_viewport.py').read_text(encoding='utf-8')
        replacement = viewer.rstrip() + '\n\n' + replacement
        text = '\n'.join(line for line in text.split('\n')
                         if not line.strip().startswith('from armor_viewport import '))
    text = marker.sub(lambda _: replacement, text, count=1)
    compile(text, 'direct_client.py', 'exec')
    (output/'direct_client.py').write_text(text, encoding='utf-8', newline='\n')
    (output/'model-blobs.json').write_text(json.dumps(blobs, indent=2), encoding='utf-8')
    return len(model_index), len(blobs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('models', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--client', type=Path, default=DIRECT/'direct_client.py')
    args = parser.parse_args()
    models, blobs = build(args.models, args.output, args.client)
    print(f'Packed {models} textured models into {blobs} verified blobs.')


if __name__ == '__main__':
    main()
