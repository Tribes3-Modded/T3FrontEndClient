"""Package an existing UE 5.3.2 cook for a Windows test Starter build."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from phoenix_retail_package import LINEUP, MANIFEST, WIDGET, asset_name, verify  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--widget', type=Path, required=True, help='Cooked ZIP with PhoenixMenu loose files')
    parser.add_argument('--lineup', type=Path, required=True, help='Retail armor lineup Lua generated for this cook')
    parser.add_argument('--map', required=True, help='Map ID in the test store catalog')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()

    with ZipFile(args.widget) as cooked:
        names = cooked.namelist()
        if len(set(names)) != len(names) or not all(asset_name(name) and name != LINEUP for name in names):
            raise ValueError('The widget cook must contain only loose PhoenixMenu assets.')
        assets = {name: cooked.read(name) for name in names}
    assets[LINEUP] = args.lineup.read_bytes()
    payload = {'format': 1, 'engine': '5.3.2', 'widget': WIDGET, 'menuMap': args.map,
               'files': [{'path': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
                         for name, data in sorted(assets.items())]}
    raw = (json.dumps(payload, indent=2) + '\n').encode()
    verify(raw, lambda name, _: assets[name])
    with ZipFile(args.output, 'x', ZIP_DEFLATED) as output:
        for name, data in sorted({MANIFEST: raw, **assets}.items()):
            output.writestr(name, data)
    with args.output.open('rb') as stream:
        print(hashlib.file_digest(stream, 'sha256').hexdigest())


if __name__ == '__main__':
    main()
